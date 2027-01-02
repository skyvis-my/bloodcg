"""Correctness metrics for a bloodcg index, scored against independent ground truth.

Ground truth never comes from the code under test. It comes from:
  * bench/corpus/manifest.json  -- emitted by construction by gen_corpus.py
  * bench/scan_decls.py         -- an independent regex/brace-matching scan

Every metric reports raw counts alongside the ratio so a reader can see the
denominator.
"""

import collections
import os

import bloodindex as bx
import scan_decls as sd

E_CALLS = 0
KIND = bx.KIND


# Kinds whose body is a brace-delimited block. Everything else (const, let, type
# aliases) carries an initialiser or no body at all, so body@ is not a brace.
BLOCK_KINDS = frozenset(["fn", "method", "class", "iface", "enum", "struct",
                         "trait", "impl", "test", "prop", "service", "layer",
                         "bundle"])


def name_matches(stored, declared):
    """True when a stored name is the declared name, optionally namespace-qualified.

    Blood declarations are qualified with their file namespace
    (``synth.basic.Point`` for a declared ``Point``), so verbatim equality is
    only the right test for JS/TS.
    """
    return stored == declared or stored.endswith("." + declared)


def fqn_of(d):
    """The fully-qualified name a declaration resolves to.

    Blood lets a declaration be written already qualified, so only prefix the
    file namespace when the declared name does not already carry it.
    """
    ns = d.get("ns")
    name = d["name"]
    if not ns or name == ns or name.startswith(ns + "."):
        return name
    return ns + "." + name


def prf(tp, n_pred, n_gt):
    p = tp / n_pred if n_pred else None
    r = tp / n_gt if n_gt else None
    if p is None or r is None or (p + r) == 0:
        f = None
    else:
        f = 2 * p * r / (p + r)
    return {"tp": tp, "pred": n_pred, "gt": n_gt, "precision": p, "recall": r,
            "f1": f}


class Ctx(object):
    def __init__(self, index_path, root, cwd):
        self.ix = bx.open_index(index_path)
        self.root = root
        self.cwd = cwd
        self.abs_of_rel = {}
        self.rel_of_file = []
        for f in range(self.ix.n_files):
            p = self.ix.file_path(f)
            ap = p if os.path.isabs(p) else os.path.normpath(os.path.join(cwd, p))
            rel = os.path.relpath(ap, root)
            self.rel_of_file.append(rel)
            self.abs_of_rel[rel] = ap
        self._raw = {}
        self._masked = {}

    def raw(self, rel):
        if rel not in self._raw:
            with open(self.abs_of_rel[rel], "rb") as fh:
                self._raw[rel] = fh.read()
        return self._raw[rel]

    def masked(self, rel):
        if rel not in self._masked:
            self._masked[rel] = sd.mask(self.raw(rel), sd.lang_of(rel))[0].decode("latin-1")
        return self._masked[rel]

    def close(self):
        self.ix.close()


def open_ctx(index_path, root, cwd):
    return Ctx(index_path, root, cwd)


# ---------------------------------------------------------------------------
# index views
# ---------------------------------------------------------------------------

def index_symbols(ctx):
    ix = ctx.ix
    for i in range(ix.n_syms):
        s = ix.sym(i)
        s["rel"] = ctx.rel_of_file[s["file"]]
        yield s


def symbols_by_file(ctx):
    out = collections.defaultdict(list)
    for s in index_symbols(ctx):
        out[s["rel"]].append(s)
    return out


def predicted_edges(ctx, kinds=None):
    ix = ctx.ix
    out = []
    for node in range(ix.n_nodes):
        for k in ix.fwd_edges(node):
            tgt, site, meta = ix.edge(k, "fwd")
            kind = ix.edge_meta_kind(meta)
            if kinds is not None and kind not in kinds:
                continue
            sf = ix.site_file[site]
            sm = ix.site_meta[site]
            out.append({
                "src": node, "tgt": tgt, "site": int(site),
                "file": ctx.rel_of_file[sf], "off": ix.site_off[site],
                "kind": kind, "via": ix.edge_meta_via(meta),
                "site_kind": ix.site_kind(sm), "tier": ix.site_tier(sm),
                "site_via": ix.site_via(sm),
            })
    return out


# ---------------------------------------------------------------------------
# symbols
# ---------------------------------------------------------------------------

def symbol_name_kind(ctx, scope=None):
    """Precision/recall/F1 on (file, name, kind).

    The top-level numbers accept a stored name that is the ground-truth name
    plus its file namespace, which is the Blood contract. ``strict`` keeps the
    verbatim comparison so the pre-qualification baseline stays comparable.
    """
    gt = collections.defaultdict(list)
    n_gt = 0
    for s in scope["gt_symbols"]:
        if scope["files"] is not None and s["file"] not in scope["files"]:
            continue
        gt[(s["file"], s["kind"])].append(s["name"])
        n_gt += 1
    pred = collections.defaultdict(list)
    n_pred = 0
    for s in index_symbols(ctx):
        if scope["files"] is not None and s["rel"] not in scope["files"]:
            continue
        pred[(s["rel"], s["kind_tag"])].append(s["name"])
        n_pred += 1

    tp_strict = 0
    tp_qual = 0
    for key in set(list(gt) + list(pred)):
        g = list(gt.get(key, ()))
        p = list(pred.get(key, ()))
        tp_strict += sum((collections.Counter(g) & collections.Counter(p)).values())
        used = set()
        for exact in (True, False):
            for name in p:
                for gi, gname in enumerate(g):
                    if gi in used:
                        continue
                    is_exact = name == gname
                    if is_exact != exact:
                        continue
                    if not is_exact and not name_matches(name, gname):
                        continue
                    used.add(gi)
                    tp_qual += 1
                    break
    out = prf(tp_qual, n_pred, n_gt)
    out["strict"] = prf(tp_strict, n_pred, n_gt)
    return out


def _iou(a0, a1, b0, b1):
    lo, hi = max(a0, b0), min(a1, b1)
    if hi <= lo:
        return 0.0
    inter = hi - lo
    union = (a1 - a0) + (b1 - b0) - inter
    return inter / union if union > 0 else 0.0


def symbol_span(ctx, scope, thresh=0.5):
    """Precision/recall/F1 by span overlap, greedy best-IoU one-to-one."""
    gt_by_file = collections.defaultdict(list)
    for s in scope["gt_symbols"]:
        gt_by_file[s["file"]].append(s)
    pred_by_file = collections.defaultdict(list)
    for s in index_symbols(ctx):
        if scope["files"] is not None and s["rel"] not in scope["files"]:
            continue
        pred_by_file[s["rel"]].append(s)

    tp = 0
    n_gt = 0
    n_pred = 0
    for rel in set(list(gt_by_file) + list(pred_by_file)):
        gts = gt_by_file.get(rel, [])
        preds = pred_by_file.get(rel, [])
        n_gt += len(gts)
        n_pred += len(preds)
        cand = []
        for gi, g in enumerate(gts):
            for pi, p in enumerate(preds):
                v = _iou(p["start"], p["end"], g["start"], g["end"])
                if v >= thresh:
                    cand.append((v, gi, pi))
        cand.sort(reverse=True)
        used_g, used_p = set(), set()
        for _v, gi, pi in cand:
            if gi in used_g or pi in used_p:
                continue
            used_g.add(gi)
            used_p.add(pi)
            tp += 1
    return prf(tp, n_pred, n_gt)


# ---------------------------------------------------------------------------
# edges
# ---------------------------------------------------------------------------

def edge_calls(ctx, scope):
    """calls-edge precision/recall/F1 plus a per-tier breakdown."""
    gt = {}
    for s in scope["gt_sites"]:
        if s["verdict"] != "edge" or s["kind"] != "calls":
            continue
        gt[(s["file"], s["off"])] = s
    dontcare = {(s["file"], s["off"]) for s in scope["gt_sites"]
                if s["verdict"] == "dontcare"}

    preds = predicted_edges(ctx, kinds=(E_CALLS,))
    matched = 0
    tiers = collections.Counter()
    tier_hit = collections.Counter()
    unmatched = []
    hit_keys = set()
    for e in preds:
        key = (e["file"], e["off"])
        if key in dontcare:
            continue
        t = bx.TIER.get(e["tier"], "?")
        tiers[t] += 1
        g = gt.get(key)
        if g is None:
            unmatched.append(e)
            continue
        callee = g["callee"]
        want = callee.rsplit(".", 1)[-1]
        tgt = e["tgt"]
        if not ctx.ix.node_is_sym(tgt):
            unmatched.append(e)
            continue
        sym = ctx.ix.sym(ctx.ix.node_sym(tgt))
        if sym["sname"] != want:
            unmatched.append(e)
            continue
        matched += 1
        tier_hit[t] += 1
        hit_keys.add(key)

    n_pred = sum(tiers.values())
    out = prf(matched, n_pred, len(gt))
    out["by_tier"] = {t: {"pred": tiers[t], "matched_gt": tier_hit[t]}
                      for t in sorted(tiers)}
    out["unmatched_examples"] = [
        {"file": e["file"], "off": e["off"], "tier": bx.TIER.get(e["tier"], "?"),
         "via": bx.VIA.get(e["via"], "?")} for e in unmatched[:15]]
    out["missed_gt"] = [
        {"file": g["file"], "off": g["off"], "callee": g["callee"],
         "enclosing": g["enclosing"], "member": g["member"], "note": g["note"]}
        for k, g in sorted(gt.items()) if k not in hit_keys]
    return out


# ---------------------------------------------------------------------------
# attribution
# ---------------------------------------------------------------------------

def attribution(ctx, enclosing_by_file):
    """Fraction of in-body call sites attributed to the enclosing function."""
    n_in_body = 0
    n_to_enclosing = 0
    n_to_other_sym = 0
    n_to_file = 0
    examples = []
    ix = ctx.ix
    for e in predicted_edges(ctx):
        spans = enclosing_by_file.get(e["file"])
        if not spans:
            continue
        best = None
        for (bs, be, name) in spans:
            if bs < e["off"] < be and (best is None or (be - bs) < (best[1] - best[0])):
                best = (bs, be, name)
        if best is None:
            continue
        n_in_body += 1
        if not ix.node_is_sym(e["src"]):
            n_to_file += 1
            if len(examples) < 10:
                examples.append({"file": e["file"], "off": e["off"],
                                 "enclosing": best[2], "src": "file"})
            continue
        sym = ix.sym(ix.node_sym(e["src"]))
        if ctx.rel_of_file[sym["file"]] == e["file"] and name_matches(sym["name"], best[2]):
            n_to_enclosing += 1
        else:
            n_to_other_sym += 1
            if len(examples) < 10:
                examples.append({"file": e["file"], "off": e["off"],
                                 "enclosing": best[2], "src": sym["name"]})
    return {"in_body_sites": n_in_body, "to_enclosing": n_to_enclosing,
            "to_other_symbol": n_to_other_sym, "to_file": n_to_file,
            "accuracy": (n_to_enclosing / n_in_body) if n_in_body else None,
            "examples": examples}


# ---------------------------------------------------------------------------
# span validity
# ---------------------------------------------------------------------------

def span_validity(ctx, files=None):
    n = 0
    ok = 0
    bad = collections.Counter()
    notes = collections.Counter()
    examples = []
    empty_names = 0
    empty_snames = 0
    for s in index_symbols(ctx):
        rel = s["rel"]
        if files is not None and rel not in files:
            continue
        n += 1
        if not s["name"]:
            empty_names += 1
        if not s["sname"]:
            empty_snames += 1
        try:
            raw = ctx.raw(rel)
            masked = ctx.masked(rel)
        except (IOError, OSError, KeyError):
            bad["unreadable_file"] += 1
            continue
        reasons = []
        if not (s["start"] < s["end"] <= len(raw)):
            reasons.append("range_out_of_order_or_past_eof")
        elif s["body"] != s["end"]:
            if not (s["start"] <= s["body"] < s["end"]):
                reasons.append("body_outside_span")
            elif s["kind_tag"] in BLOCK_KINDS:
                if raw[s["body"]:s["body"] + 1] != b"{":
                    reasons.append("body_not_a_brace")
                elif sd._skip_group(masked, s["body"]) != s["end"]:
                    reasons.append("body_does_not_bracket_match")
        # Names are compared as UTF-8 bytes: a Blood test name may carry multi-byte characters,
        # and a latin-1 view of the span would never contain them.
        span = raw[s["start"]:s["end"]]
        if s["sname"] and s["sname"].encode("utf-8", "surrogatepass") not in span:
            reasons.append("sname_not_inside_span")
        # A namespace-qualified name is assembled from file context and is not
        # expected to appear verbatim inside the declaration's own span.
        if (s["name"] and s["name"] != s["sname"]
                and s["name"].encode("utf-8", "surrogatepass") not in span):
            notes["fqn_not_inside_span"] += 1
        if reasons:
            for r in reasons:
                bad[r] += 1
            if len(examples) < 15:
                examples.append({"file": rel, "name": s["name"],
                                 "sname": s["sname"],
                                 "kind": s["kind_tag"], "start": s["start"],
                                 "body": s["body"], "end": s["end"],
                                 "why": reasons})
        else:
            ok += 1
    return {"symbols": n, "valid": ok, "invalid": n - ok,
            "validity": (ok / n) if n else None,
            "empty_names": empty_names, "empty_snames": empty_snames,
            "reasons": dict(bad), "notes": dict(notes), "examples": examples}


# ---------------------------------------------------------------------------
# name coverage
# ---------------------------------------------------------------------------

def _suffixes(name):
    """Every dot-suffix of a stored name, i.e. every declared name it satisfies."""
    out = {name}
    i = name.find(".")
    while i >= 0:
        out.add(name[i + 1:])
        i = name.find(".", i + 1)
    return out


def name_coverage(ctx, decls, files=None):
    """Every name the independent scan declares must appear in the index.

    Same-file coverage is the strict form: the index must hold a symbol with
    that declared name in that exact file. Global coverage only asks whether
    the name exists anywhere, which a truncated name can satisfy by accident.
    A stored name qualifies when it is the declared name plus its file
    namespace; ``strict`` keeps the verbatim comparison.
    """
    by_file = symbols_by_file(ctx)
    per_file_names = {}
    strict_per_file = {}
    for rel, syms in by_file.items():
        acc = set()
        strict = set()
        for s in syms:
            acc |= _suffixes(s["name"])
            strict.add(s["name"])
        per_file_names[rel] = acc
        strict_per_file[rel] = strict
    global_names = set()
    strict_global = set()
    for rel in per_file_names:
        global_names |= per_file_names[rel]
        strict_global |= strict_per_file[rel]

    n = 0
    same_file_ok = 0
    global_ok = 0
    strict_same = 0
    strict_global_ok = 0
    missing = collections.Counter()
    missing_ex = {}
    for d in decls:
        if files is not None and d["file"] not in files:
            continue
        n += 1
        declared = d["name"]
        if declared in strict_global:
            strict_global_ok += 1
        if declared in strict_per_file.get(d["file"], ()):
            strict_same += 1
        if declared in global_names:
            global_ok += 1
        if declared in per_file_names.get(d["file"], ()):
            same_file_ok += 1
        else:
            missing[declared] += 1
            missing_ex.setdefault(declared, d["file"])
    return {
        "declarations": n,
        "same_file_covered": same_file_ok,
        "same_file_coverage": (same_file_ok / n) if n else None,
        "global_covered": global_ok,
        "global_coverage": (global_ok / n) if n else None,
        "strict": {
            "same_file_covered": strict_same,
            "same_file_coverage": (strict_same / n) if n else None,
            "global_covered": strict_global_ok,
            "global_coverage": (strict_global_ok / n) if n else None,
        },
        "missing_distinct": len(missing),
        "missing_total": sum(missing.values()),
        "missing": [{"name": k, "count": v, "example_file": missing_ex[k]}
                    for k, v in missing.most_common(60)],
    }


def name_integrity(ctx, decls, files=None):
    """For each oracle declaration, what name did the index actually store?

    Classifies every declaration as exact / qualified / truncated / missing /
    other. Truncated means the stored name is a strict dot-prefix of the
    declared name (or empty) -- the general form of the `get` defect.
    Qualified means the stored name is the declared name plus its file
    namespace, which is the intended Blood form and not a defect.
    """
    by_file = symbols_by_file(ctx)
    counts = collections.Counter()
    trunc = collections.Counter()
    trunc_ex = {}
    qual = collections.Counter()
    qual_ex = {}
    other = collections.Counter()
    other_ex = {}
    seg = collections.Counter()
    seg_ex = {}
    for d in decls:
        if files is not None and d["file"] not in files:
            continue
        best = None
        for s in by_file.get(d["file"], ()):
            if s["start"] <= d["name_off"] < s["end"]:
                if best is None or (s["end"] - s["start"]) < (best["end"] - best["start"]):
                    best = s
        if best is None:
            counts["missing"] += 1
            last = d["name"].rsplit(".", 1)[-1]
            seg[last] += 1
            seg_ex.setdefault(last, d["file"])
            continue
        stored = best["name"]
        declared = d["name"]
        if stored == declared:
            counts["exact"] += 1
            continue
        if stored.endswith("." + declared):
            counts["qualified"] += 1
            qual[(declared, stored)] += 1
            qual_ex.setdefault((declared, stored), d["file"])
            continue
        last = declared.rsplit(".", 1)[-1]
        seg[last] += 1
        seg_ex.setdefault(last, d["file"])
        if stored == "" or declared.startswith(stored + "."):
            counts["truncated"] += 1
            trunc[(declared, stored)] += 1
            trunc_ex.setdefault((declared, stored), d["file"])
        else:
            counts["other"] += 1
            other[(declared, stored)] += 1
            other_ex.setdefault((declared, stored), d["file"])
    n = sum(counts.values())
    good = counts["exact"] + counts["qualified"]
    return {
        "declarations": n,
        "exact": counts["exact"],
        "qualified": counts["qualified"],
        "truncated": counts["truncated"],
        "missing": counts["missing"],
        "other": counts["other"],
        "exact_rate": (counts["exact"] / n) if n else None,
        "exact_or_qualified_rate": (good / n) if n else None,
        "truncated_distinct": len(trunc),
        "truncated_pairs": [{"declared": k[0], "stored": k[1], "count": v,
                             "example_file": trunc_ex[k]}
                            for k, v in trunc.most_common(40)],
        "qualified_distinct": len(qual),
        "qualified_pairs": [{"declared": k[0], "stored": k[1], "count": v,
                             "example_file": qual_ex[k]}
                            for k, v in qual.most_common(20)],
        "other_pairs": [{"declared": k[0], "stored": k[1], "count": v,
                         "example_file": other_ex[k]}
                        for k, v in other.most_common(20)],
        "affected_last_segments": [
            {"segment": k, "count": v, "example_file": seg_ex[k]}
            for k, v in seg.most_common(40)],
    }


# ---------------------------------------------------------------------------
# local leakage
# ---------------------------------------------------------------------------

def local_leakage(ctx, locals_, files=None):
    """Locals the index wrongly recorded as declarations.

    A local leaks when the index holds a symbol whose own header contains the
    binding's name offset, so the binding itself became a symbol. A local whose
    name merely matches an *enclosing* symbol (``let run = ..`` inside
    ``pub fn Tape.run(..)``) is not a leak: that symbol was declared earlier and
    its body is where the local lives.
    """
    by_file = symbols_by_file(ctx)
    n_locals = 0
    leaked = 0
    examples = []
    for l in locals_:
        if files is not None and l["file"] not in files:
            continue
        n_locals += 1
        for s in by_file.get(l["file"], ()):
            if name_matches(s["name"], l["name"]) and s["start"] <= l["off"] < s["body"]:
                leaked += 1
                if len(examples) < 15:
                    examples.append({"file": l["file"], "name": l["name"],
                                     "off": l["off"], "sym_start": s["start"],
                                     "kind": s["kind_tag"]})
                break
    return {"locals": n_locals, "indexed_as_symbols": leaked,
            "leak_rate": (leaked / n_locals) if n_locals else None,
            "examples": examples}


# ---------------------------------------------------------------------------
# FQN
# ---------------------------------------------------------------------------

def fqn_round_trip(ctx, decls, files=None):
    n = 0
    ok = 0
    miss = collections.Counter()
    miss_ex = {}
    for d in decls:
        if files is not None and d["file"] not in files:
            continue
        ns = d.get("ns")
        if not ns:
            continue
        fqn = fqn_of(d)
        n += 1
        if ctx.ix.resolve_targets(fqn):
            ok += 1
        else:
            miss[fqn] += 1
            miss_ex.setdefault(fqn, d["file"])
    return {"fqns": n, "queryable": ok,
            "round_trip": (ok / n) if n else None,
            "missing_distinct": len(miss),
            "missing": [{"fqn": k, "count": v, "example_file": miss_ex[k]}
                        for k, v in miss.most_common(40)]}


def fqn_collisions(ctx, decls, files=None):
    """Distinct full FQNs that land on one stored name.

    A declaration with no symbol of its own resolves to whatever encloses it;
    that is a coverage gap, so it is counted as ``unrepresented`` rather than
    folded into the collision set.
    """
    by_file = symbols_by_file(ctx)
    stored_of = collections.defaultdict(set)
    unrep = collections.Counter()
    unrep_ex = {}
    for d in decls:
        if files is not None and d["file"] not in files:
            continue
        ns = d.get("ns")
        if not ns:
            continue
        fqn = fqn_of(d)
        best = None
        for s in by_file.get(d["file"], ()):
            if s["start"] <= d["name_off"] < s["end"]:
                if best is None or (s["end"] - s["start"]) < (best["end"] - best["start"]):
                    best = s
        if best is None:
            continue
        # A stored `sname` is the last segment of a qualified declaration name, but a `test`/`prop`
        # name is stored verbatim and may itself contain dots (`Config.from_url accepts ..`,
        # `a sole HTTP/1.0 field ..`). Accept either form; anything else is a different declaration.
        if best["sname"] != d["name"] and best["sname"] != d["name"].rsplit(".", 1)[-1]:
            unrep[d["name"]] += 1
            unrep_ex.setdefault(d["name"], d["file"])
            continue
        stored_of[best["name"]].add(fqn)
    colliding = {k: v for k, v in stored_of.items() if len(v) > 1}
    dotted = {k: v for k, v in colliding.items() if "." in k}
    return {
        "stored_names_seen": len(stored_of),
        "colliding_stored_names": len(colliding),
        "fqns_in_collisions": sum(len(v) for v in colliding.values()),
        "colliding_dotted_names": len(dotted),
        "fqns_in_dotted_collisions": sum(len(v) for v in dotted.values()),
        "unrepresented_distinct": len(unrep),
        "unrepresented_total": sum(unrep.values()),
        "unrepresented": [{"name": k, "count": v, "example_file": unrep_ex[k]}
                          for k, v in unrep.most_common(20)],
        "worst": sorted(
            ({"stored": k, "distinct_fqns": len(v),
              "examples": sorted(v)[:4]} for k, v in colliding.items()),
            key=lambda r: -r["distinct_fqns"])[:10],
    }
