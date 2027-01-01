"""Recall of bloodcg against a parsed ground truth.

`task_bench.py` compares byte cost, which only means something if both tools answer
the same question. grep answers a textual one: every line where the identifier
occurs, including comments, string literals, object keys and property names.
bloodcg answers a structural one: references that resolve to an indexed symbol.

This measures the gap directly. `bench/occs.js` parses the corpus with the
TypeScript compiler and classifies every occurrence of each seed by syntactic
role, marking occurrences that a local declaration shadows. The ones that really
do reference the symbol -- calls, value references, type references, JSX tags,
import and export references, none of them shadowed -- are the ground truth.
bloodcg's `--kinds all` answer is then scored against it: a true reference counts
as found when a bloodcg site lands within three lines of it in the same file,
which is the same window the read model charges for.

Usage:
    TS_DIR=/tmp/tsparse python3 bench/recall_bench.py --bin BIN --index IDX \\
        --corpus DIR [--seeds 8] [--out FILE]
"""

import argparse
import collections
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from task_bench import pick_seeds, resolve  # noqa: E402

BUDGET_TOKENS = 1024
ROW_LIMIT = 500
MAX_PAGES = 400
WINDOW = 3

REF_ROLES = {"call", "value-ref", "type-ref", "jsx-tag", "import-ref",
             "export-ref"}

LEGEND_RE = re.compile(r"^f(\d+)=(.*)$", re.M)
DIR_RE = re.compile(r"^d=(.*)$", re.M)
CURSOR_RE = re.compile(r"(?:^|\s)cursor=(\S+)")
TOTAL_RE = re.compile(r"(?:^|\s)total=(\d+)")
# `from=` carries the reference site, optionally behind the enclosing symbol's name;
# `to=` is the target's declaration span and is not a reference.
SITE_RE = re.compile(r"(?:from|at)=(?:[^\s@]*@)?f(\d+):(\d+)")
TAG_RE = re.compile(r"^p\d+ ")


def bloodcg_sites(binary, index, corpus, name, kinds="all"):
    """Every site of a complete answer, as (path, line)."""
    cur, seen, pages, nbytes, total = "", set(), 0, 0, None
    sites = []
    while pages < MAX_PAGES:
        argv = [binary, "callers", name, "--index", index, "--limit",
                str(ROW_LIMIT), "--budget", str(BUDGET_TOKENS), "--kinds", kinds]
        if cur:
            argv += ["--cursor", cur]
        out = subprocess.run(argv, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL).stdout.decode("latin-1",
                                                                      "replace")
        pages += 1
        nbytes += len(out)
        head, _, body = out.partition("\n---\n")
        m = DIR_RE.search(head)
        pre = m.group(1) if m else ""
        legend = {k: resolve(v, pre, corpus) for k, v in LEGEND_RE.findall(head)}
        for ln in body.splitlines():
            ln = TAG_RE.sub("", ln)
            for k, off in SITE_RE.findall(ln):
                p = legend.get(k)
                if p:
                    sites.append((p, int(off)))
        t = TOTAL_RE.search(head)
        if t:
            total = int(t.group(1))
        c = CURSOR_RE.search(head)
        if not c or c.group(1) in seen:
            break
        seen.add(c.group(1))
        cur = c.group(1)
    lines = collections.defaultdict(list)
    for p, off in sites:
        try:
            with open(p, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        lines[p].append(data.count(b"\n", 0, min(off, len(data))) + 1)
    return {"sites": sites, "lines": lines, "pages": pages, "bytes": nbytes,
            "total": total}


def parsed_occurrences(corpus, names):
    env = dict(os.environ)
    argv = ["node", os.path.join(HERE, "occs.js"), corpus] + list(names)
    r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       env=env)
    if r.returncode != 0:
        sys.stderr.write(r.stderr.decode("latin-1", "replace"))
        raise SystemExit("occs.js failed")
    return json.loads(r.stdout.decode("utf-8", "replace"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--seeds", type=int, default=8)
    ap.add_argument("--out", default="/tmp/recall-bench.json")
    args = ap.parse_args()

    seeds = pick_seeds(args.corpus, args.seeds)
    names = [s[0] for s in seeds]
    print("corpus: %s" % args.corpus)
    print("seeds:  %s" % ", ".join(names))
    occ = parsed_occurrences(args.corpus, names)

    rows = []
    tot_true = tot_found = tot_hits = tot_rows = 0
    tot_bg = tot_grep = 0
    missed_roles = collections.Counter()
    for nm, freq, decl, kind in seeds:
        o = occ.get(nm, [])
        true_refs = [x for x in o
                     if x["role"] in REF_ROLES and not x["shadowed"]]
        bg = bloodcg_sites(args.bin, args.index, args.corpus, nm)
        found = 0
        for x in true_refs:
            ls = bg["lines"].get(x["file"])
            if ls and any(abs(x["line"] - l) <= WINDOW for l in ls):
                found += 1
            else:
                missed_roles[x["role"]] += 1
        hits = len(o)
        rows.append({"name": nm, "kind": kind, "occurrences": hits,
                     "true_refs": len(true_refs), "found": found,
                     "bg_rows": bg["total"] or 0, "bg_bytes": bg["bytes"],
                     "bg_pages": bg["pages"],
                     "roles": dict(collections.Counter(x["role"] for x in o))})
        tot_true += len(true_refs)
        tot_found += found
        tot_hits += hits
        tot_rows += bg["total"] or 0
        tot_bg += bg["bytes"]

    print()
    print("  %-22s %6s %8s %8s %7s %7s %7s" %
          ("seed", "occ", "true ref", "found", "recall", "bg rows", "bg B"))
    for r in rows:
        rec = 100.0 * r["found"] / max(1, r["true_refs"])
        print("  %-22s %6d %8d %8d %6.0f%% %7d %7d" %
              (r["name"], r["occurrences"], r["true_refs"], r["found"], rec,
               r["bg_rows"], r["bg_bytes"]))
    print("  %-22s %6d %8d %8d %6.0f%% %7d %7d" %
          ("TOTAL", tot_hits, tot_true, tot_found,
           100.0 * tot_found / max(1, tot_true), tot_rows, tot_bg))
    print()
    print("  missed true references by role: %s"
          % (dict(missed_roles.most_common()) or "none"))
    print("  bloodcg answered with %d rows; the parser found %d textual "
          "occurrences, %d of them true references"
          % (tot_rows, tot_hits, tot_true))
    res = {"corpus": args.corpus, "rows": rows, "true_refs": tot_true,
           "found": tot_found, "occurrences": tot_hits, "bg_rows": tot_rows,
           "bg_bytes": tot_bg,
           "missed_roles": dict(missed_roles)}
    with open(args.out, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    print("wrote %s" % args.out)


if __name__ == "__main__":
    main()
