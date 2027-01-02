"""Run the bloodcg correctness benchmark end to end.

    python3 -I bench/run_bench.py

Builds the binary, regenerates the synthetic corpus, indexes every corpus into a
scratch directory, scores each index against independent ground truth, and
writes bench/results.json. Nothing under src/, package.blood or vendor/ is
written; vendor paths are only ever passed as arguments and read.
"""

import argparse
import collections
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bloodindex as bx          # noqa: E402
import gen_corpus                # noqa: E402
import metrics as mx             # noqa: E402
import scan_decls as sd          # noqa: E402

PROJECT = os.path.dirname(HERE)
SIBLING = os.path.dirname(PROJECT)

REAL_CORPORA = [
    ("vendor/blood/pkg", os.path.join(PROJECT, "vendor/blood/pkg")),
    ("vendor/blood/std", os.path.join(PROJECT, "vendor/blood/std")),
    ("bloodline-http", os.path.join(SIBLING, "bloodline-blood-http-framework")),
]


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode("utf-8", "replace")


def build_binary(out):
    rc, txt = run(["blood", "build", "-o", out], cwd=PROJECT)
    if rc != 0:
        raise SystemExit("blood build failed:\n" + txt)
    return txt.strip().splitlines()[-1] if txt.strip() else "ok"


def index_corpus(binary, corpus_dir, workdir, tag):
    os.makedirs(workdir, exist_ok=True)
    out = os.path.join(workdir, tag + ".index.bin")
    if os.path.exists(out):
        os.remove(out)
    rc, txt = run([binary, "index", corpus_dir, out], cwd=workdir)
    if rc != 0:
        raise SystemExit("index failed for %s:\n%s" % (corpus_dir, txt))
    return out


def enclosing_spans(scan_by_file):
    out = {}
    for rel, r in scan_by_file.items():
        spans = [(d["body"], d["end"], d["name"]) for d in r["decls"]
                 if d["body"] is not None and d["end"] is not None]
        if spans:
            out[rel] = spans
    return out


def decls_with_ns(scan_by_file):
    """Every declaration, each carrying the namespace in effect where it was written.

    A declaration before a file's first `namespace` statement has no namespace, and it is left
    that way: Blood's `namespace` is positional, so a `pub shareable service std.sys.Clock` written
    above `namespace std.sys;` is already fully qualified by hand, and prefixing the file namespace
    onto its members invents FQNs that no declaration has.
    """
    out = []
    for rel, r in scan_by_file.items():
        for d in r["decls"]:
            out.append(dict(d))
    return out


def locals_of(scan_by_file):
    out = []
    for r in scan_by_file.values():
        out.extend(r["locals"])
    return out


# ---------------------------------------------------------------------------

def bench_synthetic(binary, workdir, results):
    corpus = os.path.join(HERE, "corpus")
    gen_corpus.generate(corpus)
    idx = index_corpus(binary, corpus, workdir, "synthetic")
    ctx = mx.open_ctx(idx, corpus, workdir)

    man = json.load(open(os.path.join(corpus, "manifest.json")))
    files = {f["path"] for f in man["files"]}
    gt_symbols = [s for s in man["symbols"] if s["expect"] and s["gap"] is None]
    gap_symbols = [s for s in man["symbols"] if s["gap"] is not None]
    scope = {"gt_symbols": gt_symbols, "gt_sites": man["sites"], "files": files}

    scan = {r["path"]: r for r in sd.walk_corpus(corpus, want_sites=False)}
    decls = decls_with_ns(scan)

    res = {
        "corpus": "synthetic",
        "files": len(man["files"]),
        "index": {
            "files": ctx.ix.n_files, "symbols": ctx.ix.n_syms,
            "names": ctx.ix.n_names, "snames": ctx.ix.n_snames,
            "sites": ctx.ix.n_sites, "edges": ctx.ix.n_edges,
            "bytes": ctx.ix.image_len,
            "layout_mismatches": ctx.ix.verify_layout(),
            "csr_problems": ctx.ix.csr_checks(),
        },
        "gt_symbols": len(gt_symbols),
        "gt_gap_symbols": len(gap_symbols),
        "symbol_name_kind": mx.symbol_name_kind(ctx, scope),
        "symbol_span": mx.symbol_span(ctx, scope),
        "edge_calls": mx.edge_calls(ctx, scope),
        "attribution": mx.attribution(ctx, enclosing_spans(scan)),
        "span_validity": mx.span_validity(ctx, files),
        "name_coverage": mx.name_coverage(ctx, decls, files),
        "name_integrity": mx.name_integrity(ctx, decls, files),
        "local_leakage": mx.local_leakage(ctx, locals_of(scan), files),
        "fqn_round_trip": mx.fqn_round_trip(ctx, decls, files),
        "fqn_collisions": mx.fqn_collisions(ctx, decls, files),
        "known_gaps": {
            "declared": man["gaps"],
            "symbols": [{"file": s["file"], "name": s["name"], "gap": s["gap"]}
                        for s in gap_symbols],
        },
    }
    # oracle self-check: the independent scan must agree with the manifest
    res["oracle_selfcheck"] = oracle_selfcheck(man, scan)
    ctx.close()
    results["synthetic"] = res
    return res


def oracle_selfcheck(man, scan):
    gt = collections.Counter()
    for s in man["symbols"]:
        gt[(s["file"], s["name"], s["kind"])] += 1
    sc = collections.Counter()
    for rel, r in scan.items():
        for d in r["decls"]:
            sc[(rel, d["name"], d["kind"])] += 1
    return {"gt": sum(gt.values()), "scan": sum(sc.values()),
            "agree": sum((gt & sc).values()),
            "gt_only": sorted(gt - sc)[:10], "scan_only": sorted(sc - gt)[:10]}


def bench_real(binary, workdir, results, name, corpus):
    if not os.path.isdir(corpus):
        results[name] = {"corpus": name, "skipped": "not present: " + corpus}
        return results[name]
    t0 = time.time()
    idx = index_corpus(binary, corpus, workdir, name.replace("/", "_"))
    t_index = time.time() - t0
    ctx = mx.open_ctx(idx, corpus, workdir)

    t0 = time.time()
    scan_all = {r["path"]: r for r in sd.walk_corpus(corpus, want_sites=False)}
    t_scan = time.time() - t0
    indexed = set(ctx.abs_of_rel)
    scan = {k: v for k, v in scan_all.items() if k in indexed}
    skipped = sorted(set(scan_all) - indexed)
    decls = decls_with_ns(scan)

    res = {
        "corpus": name,
        "path": corpus,
        "seconds_index": round(t_index, 1),
        "seconds_scan": round(t_scan, 1),
        "index": {
            "files": ctx.ix.n_files, "symbols": ctx.ix.n_syms,
            "names": ctx.ix.n_names, "snames": ctx.ix.n_snames,
            "sites": ctx.ix.n_sites, "edges": ctx.ix.n_edges,
            "bytes": ctx.ix.image_len,
            "layout_mismatches": ctx.ix.verify_layout(),
            "csr_problems": ctx.ix.csr_checks(),
        },
        "file_coverage": {
            "indexed": len(indexed),
            "oracle_walked": len(scan_all),
            "not_indexed": len(skipped),
            "examples_not_indexed": skipped[:10],
        },
        "oracle": {"files": len(scan), "declarations": len(decls),
                   "locals": len(locals_of(scan))},
        "span_validity": mx.span_validity(ctx),
        "name_coverage": mx.name_coverage(ctx, decls),
        "name_integrity": mx.name_integrity(ctx, decls),
        "local_leakage": mx.local_leakage(ctx, locals_of(scan)),
        "attribution": mx.attribution(ctx, enclosing_spans(scan)),
        "fqn_round_trip": mx.fqn_round_trip(ctx, decls),
        "fqn_collisions": mx.fqn_collisions(ctx, decls),
    }
    ctx.close()
    results[name] = res
    return res


def pct(v):
    return "n/a" if v is None else "%.1f%%" % (100.0 * v)


def fmt_prf(d):
    return "%s / %s / %s (tp=%d pred=%d gt=%d)" % (
        pct(d["precision"]), pct(d["recall"]), pct(d["f1"]),
        d["tp"], d["pred"], d["gt"])


def print_table(results):
    print()
    print("=" * 78)
    print("BLOODCG CORRECTNESS BASELINE")
    print("=" * 78)
    for key in ["synthetic"] + [n for n, _ in REAL_CORPORA]:
        r = results.get(key)
        if r is None:
            continue
        if "skipped" in r:
            print("\n## %s -- SKIPPED (%s)" % (key, r["skipped"]))
            continue
        ix = r["index"]
        print("\n## %s" % key)
        print("  index: files=%d symbols=%d names=%d sites=%d edges=%d bytes=%d"
              % (ix["files"], ix["symbols"], ix["names"], ix["sites"],
                 ix["edges"], ix["bytes"]))
        if ix["layout_mismatches"]:
            print("  LAYOUT MISMATCHES: %s" % ix["layout_mismatches"])
        if ix["csr_problems"]:
            print("  CSR PROBLEMS: %s" % ix["csr_problems"])
        if "oracle" in r:
            print("  oracle: files=%d declarations=%d locals=%d"
                  % (r["oracle"]["files"], r["oracle"]["declarations"],
                     r["oracle"]["locals"]))
        fcov = r.get("file_coverage")
        if fcov and fcov["not_indexed"]:
            print("  file coverage: indexed=%d oracle_walked=%d not_indexed=%d "
                  "e.g. %s" % (fcov["indexed"], fcov["oracle_walked"],
                               fcov["not_indexed"],
                               fcov["examples_not_indexed"][:3]))
        for label, k in (("symbol P/R/F1 (name+kind+file)", "symbol_name_kind"),
                         ("symbol P/R/F1 (span IoU>=0.5)", "symbol_span"),
                         ("calls-edge P/R/F1", "edge_calls")):
            if k in r:
                print("  %-34s %s" % (label, fmt_prf(r[k])))
                if "strict" in r[k]:
                    print("  %-34s %s" % ("  (verbatim name, strict)",
                                          fmt_prf(r[k]["strict"])))
        if "edge_calls" in r and r["edge_calls"]["by_tier"]:
            print("  calls edges by tier: %s" % json.dumps(r["edge_calls"]["by_tier"]))
            for m in r["edge_calls"].get("missed_gt", [])[:15]:
                print("      missed %-24s off=%-5d callee=%-16s member=%-5s %s"
                      % (m["file"], m["off"], m["callee"], m["member"],
                         m["note"] or ""))
        a = r.get("attribution")
        if a:
            print("  attribution: in-body sites=%d -> enclosing=%d other_sym=%d "
                  "file=%d accuracy=%s"
                  % (a["in_body_sites"], a["to_enclosing"], a["to_other_symbol"],
                     a["to_file"], pct(a["accuracy"])))
        sv = r.get("span_validity")
        if sv:
            print("  span validity: %d/%d valid (%s) empty_names=%d reasons=%s"
                  % (sv["valid"], sv["symbols"], pct(sv["validity"]),
                     sv["empty_names"], json.dumps(sv["reasons"])))
            if sv.get("notes"):
                print("  span notes (informational): %s"
                      % json.dumps(sv["notes"]))
        nc = r.get("name_coverage")
        if nc:
            print("  name coverage (same file): %d/%d (%s); global %d/%d (%s); "
                  "missing distinct=%d total=%d"
                  % (nc["same_file_covered"], nc["declarations"],
                     pct(nc["same_file_coverage"]), nc["global_covered"],
                     nc["declarations"], pct(nc["global_coverage"]),
                     nc["missing_distinct"], nc["missing_total"]))
            if "strict" in nc:
                print("  name coverage verbatim (strict): same file %d/%d (%s); "
                      "global %d/%d (%s)"
                      % (nc["strict"]["same_file_covered"], nc["declarations"],
                         pct(nc["strict"]["same_file_coverage"]),
                         nc["strict"]["global_covered"], nc["declarations"],
                         pct(nc["strict"]["global_coverage"])))
            for m in nc["missing"][:12]:
                print("      missing %-40s x%-5d %s"
                      % (m["name"], m["count"], m["example_file"]))
        ni = r.get("name_integrity")
        if ni:
            print("  name integrity: exact=%d qualified=%d truncated=%d "
                  "missing=%d other=%d of %d (%s exact, %s exact-or-qualified)"
                  % (ni["exact"], ni.get("qualified", 0), ni["truncated"],
                     ni["missing"], ni["other"], ni["declarations"],
                     pct(ni["exact_rate"]),
                     pct(ni.get("exact_or_qualified_rate"))))
            for p in ni.get("qualified_pairs", [])[:12]:
                print("      qualified %-34s -> %-28s x%-5d %s"
                      % (p["declared"], repr(p["stored"]), p["count"],
                         p["example_file"]))
            for p in ni["truncated_pairs"][:12]:
                print("      truncated %-34s -> %-20s x%-5d %s"
                      % (p["declared"], repr(p["stored"]), p["count"],
                         p["example_file"]))
            for p in ni["other_pairs"][:6]:
                print("      renamed   %-34s -> %-20s x%-5d %s"
                      % (p["declared"], repr(p["stored"]), p["count"],
                         p["example_file"]))
            print("      affected final segments: %s"
                  % ", ".join("%s x%d" % (a["segment"], a["count"])
                              for a in ni["affected_last_segments"][:25]))
        ll = r.get("local_leakage")
        if ll:
            print("  local leakage: %d of %d locals indexed as symbols (%s)"
                  % (ll["indexed_as_symbols"], ll["locals"], pct(ll["leak_rate"])))
        fq = r.get("fqn_round_trip")
        if fq:
            print("  FQN round-trip: %d/%d (%s), missing distinct=%d"
                  % (fq["queryable"], fq["fqns"], pct(fq["round_trip"]),
                     fq["missing_distinct"]))
            for m in fq["missing"][:8]:
                print("      unqueryable %-52s x%-4d %s"
                      % (m["fqn"], m["count"], m["example_file"]))
        fc = r.get("fqn_collisions")
        if fc:
            print("  FQN collisions: %d stored names hold %d distinct FQNs "
                  "(%d dotted names hold %d)"
                  % (fc["colliding_stored_names"], fc["fqns_in_collisions"],
                     fc["colliding_dotted_names"], fc["fqns_in_dotted_collisions"]))
            for w in fc["worst"][:5]:
                print("      %-40s <- %d FQNs %s"
                      % (w["stored"], w["distinct_fqns"], w["examples"][:2]))
            for u in fc.get("unrepresented", [])[:10]:
                print("      no own symbol: %-34s x%-5d %s"
                      % (u["name"], u["count"], u["example_file"]))
        if "oracle_selfcheck" in r:
            print("  oracle self-check: %s" % json.dumps(r["oracle_selfcheck"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", default="/tmp/bloodcg-bench-bin")
    ap.add_argument("--work", default="/tmp/bloodcg-bench-work")
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--only", default=None,
                    help="comma list of: synthetic," + ",".join(n for n, _ in REAL_CORPORA))
    ap.add_argument("--out", default=os.path.join(HERE, "results.json"))
    args = ap.parse_args()

    if not args.no_build:
        print(build_binary(args.bin))
    if not os.path.exists(args.bin):
        raise SystemExit("binary missing: " + args.bin)

    os.makedirs(args.work, exist_ok=True)
    only = set(args.only.split(",")) if args.only else None
    results = {"binary": args.bin, "work": args.work}

    if only is None or "synthetic" in only:
        bench_synthetic(args.bin, args.work, results)
    for name, _lang in REAL_CORPORA:
        if only is None or name in only:
            bench_real(args.bin, args.work, results, name, _lang)

    with open(args.out, "w") as fh:
        json.dump(results, fh, indent=1, sort_keys=True)
    print_table(results)
    print("\nwrote %s" % args.out)


if __name__ == "__main__":
    main()
