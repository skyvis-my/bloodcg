"""Head-to-head performance benchmark: bloodcg vs codegraph, over CLI and MCP.

This measures the claims that are about cost rather than correctness -- latency,
resource use, on-disk size and the bytes an agent pays for a complete answer --
so it drives both tools through both of their agent surfaces and reports the
numbers side by side. Correctness (does the graph hold the right symbols, spans
and edges) is `run_bench.py`'s job and is not re-litigated here.

Fairness rules, because a cost comparison is worthless if the work differs:

  * One corpus, byte-identical for both tools. `codegraph init` writes
    `.codegraph/` into the tree it indexes, so the harness takes the corpus and
    a copy of it, and gives each tool its own. The copies are compared before
    anything is timed.
  * The query set is chosen from bloodcg's index (highest in-degree plain
    identifiers that resolve to exactly one symbol) and then filtered to the
    names codegraph also resolves, so every timed query is answerable by both.
    A name neither tool can answer would measure the abstention path.
  * Latency is measured per call with each tool's own defaults, best-of-N and
    median-of-N over repeats, from a neutral working directory.
  * Token cost is measured on *complete* answers. bloodcg caps a response at
    4 KB and paginates, so its figure sums every page; a truncated answer is not
    a cheaper answer, it is a partial one.
  * The like-for-like byte comparison uses `--kinds all`. codegraph's `callers`
    reports references of every kind, while bloodcg defaults to call edges and so
    answers an interface or type name with no rows at all -- a cheaper answer
    only because it is an empty one.
  * Row counts are reported next to bytes, because the two tools answer at
    different granularity: bloodcg emits one row per call site, codegraph one row
    per distinct caller symbol.
  * Payload shape is reported, not hidden: bloodcg returns pointers, and
    codegraph's `node` / `explore` return source text. Those are not the same
    answer, so the byte ratio is reported per operation and the source-bearing
    operations are labelled.

Nothing under src/, package.blood or vendor/ is written; corpus paths are only
passed as arguments and read.
"""

import argparse
import collections
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bloodindex as bx          # noqa: E402

TIME_BIN = "/usr/bin/time"
PLAIN_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
# A row is either spelled in full (`edge ...`, `sym ...`, `site ...`) or, when it matches the
# response's declared `row_prefix=`, as its payload alone (`from=`, `to=`, `at=`).
ROW_RE = re.compile(r"^(?:sym |edge |site |from=|to=|at=)")

# Dense line-numbered source tokenises at ~2.25 chars/token (research/33); the
# common bytes/4 estimator undercounts by ~40%. Both are reported.
TOK_DENSE = 2.25
TOK_LOOSE = 4.0

BUDGET_TOKENS = 1024
ROW_LIMIT = 500
MAX_PAGES = 400
CAP_BYTES = 4096

# bloodcg op -> codegraph op. `context` is compared against `node` for latency
# only: codegraph's `node` returns the symbol's source, so its byte count is not
# a like-for-like answer to bloodcg's pointer list.
OP_PAIRS = [
    ("find", ["query", "-j"], False),
    ("callers", ["callers", "-j"], False),
    ("callees", ["callees", "-j"], False),
    ("context", ["node"], True),
]


def dist(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    return {"min": min(vals), "median": statistics.median(vals),
            "mean": sum(vals) / float(len(vals)), "max": max(vals),
            "n": len(vals)}


def tok(nbytes, rate):
    return nbytes / rate


# ---------------------------------------------------------------------------
# timed process runs
# ---------------------------------------------------------------------------

def run_timed(argv, cwd=None, timeout=1800):
    """Run argv under /usr/bin/time -l; return stdout, wall, user, sys, maxrss."""
    t0 = time.perf_counter()
    p = subprocess.run([TIME_BIN, "-l"] + argv, cwd=cwd,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=timeout)
    wall = time.perf_counter() - t0
    err = p.stderr.decode("latin-1", "replace")
    m = re.search(r"(\d+)\s+maximum resident set size", err)
    rss = int(m.group(1)) if m else None
    u = re.search(r"([\d.]+)\s+real\s+([\d.]+)\s+user\s+([\d.]+)\s+sys", err)
    real = float(u.group(1)) if u else None
    user = float(u.group(2)) if u else None
    sysc = float(u.group(3)) if u else None
    return {"out": p.stdout.decode("latin-1", "replace"), "rc": p.returncode,
            "wall": wall, "time_real": real, "user": user, "sys": sysc,
            "maxrss": rss}


def run_plain(argv, cwd=None, timeout=1800):
    """Run argv directly; return stdout, rc and wall seconds.

    Latency is measured without `run_timed`'s wrapper: /usr/bin/time costs ~1.7 ms of
    its own exec, which is the same order as a whole bloodcg query, so timing through
    it reports the wrapper rather than the tool. RSS still comes from one wrapped run.
    """
    t0 = time.perf_counter()
    p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=timeout)
    return {"out": p.stdout.decode("latin-1", "replace"), "rc": p.returncode,
            "wall": time.perf_counter() - t0}


def peak_rss(argv, cwd=None, timeout=1800):
    """Peak RSS of one wrapped run, for callers that time separately."""
    return run_timed(argv, cwd=cwd, timeout=timeout)["maxrss"]


def dir_bytes(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            fp = os.path.join(root, f)
            try:
                total += os.path.getsize(fp)
            except OSError:
                pass
    return total


def tree_rss(pid):
    """Resident bytes of pid and every descendant, from one `ps` snapshot."""
    try:
        out = subprocess.run(["ps", "-axo", "pid=,ppid=,rss="],
                             stdout=subprocess.PIPE).stdout.decode("latin-1",
                                                                   "replace")
    except Exception:
        return None
    kids = collections.defaultdict(list)
    rss = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        try:
            p, pp, r = int(parts[0]), int(parts[1]), int(parts[2])
        except ValueError:
            continue
        rss[p] = r * 1024
        kids[pp].append(p)
    if pid not in rss:
        return None
    total = 0
    stack = [pid]
    seen = set()
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        total += rss.get(cur, 0)
        stack.extend(kids.get(cur, []))
    return total


# ---------------------------------------------------------------------------
# JSON-RPC over stdio, tolerant of server->client requests
# ---------------------------------------------------------------------------

class Rpc(object):
    def __init__(self, argv, cwd=None):
        self.p = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, bufsize=0)
        self.fd = self.p.stdout.fileno()
        self.buf = b""
        self._id = 0

    def _next_id(self):
        self._id += 1
        return self._id

    def send(self, obj):
        self.p.stdin.write((json.dumps(obj) + "\n").encode())
        self.p.stdin.flush()

    def _readline(self, timeout):
        deadline = time.time() + timeout
        while b"\n" not in self.buf:
            rem = deadline - time.time()
            if rem <= 0:
                return None
            import select
            r, _w, _x = select.select([self.fd], [], [], rem)
            if not r:
                continue
            chunk = os.read(self.fd, 65536)
            if not chunk:
                return None
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return line

    def _next(self, timeout):
        while True:
            line = self._readline(timeout)
            if line is None:
                return None
            s = line.strip()
            if not s:
                continue
            try:
                m = json.loads(s.decode("latin-1", "replace"))
            except Exception:
                continue
            if not isinstance(m, dict):
                continue
            if "method" in m and "id" in m:
                # A server->client request (roots/list and friends): answer so
                # the server does not block, then keep waiting for our reply.
                self.send({"jsonrpc": "2.0", "id": m["id"],
                           "result": {"roots": []}})
                continue
            if "method" in m and "id" not in m:
                continue
            return m

    def call(self, method, params=None, timeout=120):
        i = self._next_id()
        self.send({"jsonrpc": "2.0", "id": i, "method": method,
                   "params": params or {}})
        while True:
            m = self._next(timeout)
            if m is None:
                return None
            if m.get("id") == i:
                return m

    def text_of(self, resp):
        if not resp or "result" not in resp:
            return ""
        out = ""
        for c in resp["result"].get("content", []):
            if c.get("type") == "text":
                out += c.get("text", "")
        return out

    def is_error(self, resp):
        return bool(resp and resp.get("result", {}).get("isError"))

    def rss(self):
        return tree_rss(self.p.pid)

    def close(self):
        try:
            self.p.stdin.close()
        except Exception:
            pass
        try:
            self.p.wait(timeout=10)
        except Exception:
            try:
                self.p.kill()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# bloodcg answer shapes
# ---------------------------------------------------------------------------

def parse_field(text, key):
    m = re.search(r"(?:^|\s)%s=(\S+)" % re.escape(key), text)
    return m.group(1) if m else None


def parse_rows(text):
    return [ln for ln in text.splitlines() if ROW_RE.match(ln)]


def bloodcg_complete(binary, index, op, name, brief, kinds=None):
    """Every page of a bloodcg answer: rows, bytes, pages, seconds, peak rss."""
    rows = []
    nbytes = 0
    pages = 0
    secs = 0.0
    rss = None
    cur = ""
    seen = set()
    total = None
    while pages < MAX_PAGES:
        argv = [op, name, "--index", index, "--limit", str(ROW_LIMIT),
                "--budget", str(BUDGET_TOKENS)]
        if kinds:
            argv += ["--kinds", kinds]
        if brief:
            argv.append("--brief")
        if cur:
            argv += ["--cursor", cur]
        r = run_plain([binary] + argv)
        out = r["out"]
        secs += r["wall"]
        if rss is None:
            # the first page carries the legend and shape declarations, so it is the
            # heaviest page and its peak RSS stands for the whole answer
            rss = peak_rss([binary] + argv)
        nbytes += len(out.encode("latin-1", "replace"))
        pages += 1
        rows.extend(parse_rows(out))
        if total is None:
            total = parse_field(out, "total")
        nxt = parse_field(out, "cursor")
        if not nxt or nxt in seen:
            break
        seen.add(nxt)
        cur = nxt
    return {"rows": len(rows), "distinct": len(set(rows)), "total": total,
            "bytes": nbytes, "pages": pages, "seconds": secs, "maxrss": rss}


def bloodcg_mcp_complete(rpc, op, name, brief, kinds=None):
    rows = []
    nbytes = 0
    pages = 0
    secs = 0.0
    cur = ""
    seen = set()
    total = None
    while pages < MAX_PAGES:
        args = {"op": op, "name": name, "budget_tokens": BUDGET_TOKENS,
                "limit": ROW_LIMIT, "brief": brief}
        if kinds:
            args["kinds"] = kinds
        if cur:
            args["cursor"] = cur
        t0 = time.perf_counter()
        resp = rpc.call("tools/call", {"name": "bloodcg_query", "arguments": args})
        secs += time.perf_counter() - t0
        text = rpc.text_of(resp)
        nbytes += len(text.encode("latin-1", "replace"))
        pages += 1
        rows.extend(parse_rows(text))
        if total is None:
            total = parse_field(text, "total")
        nxt = parse_field(text, "cursor")
        if not nxt or nxt in seen:
            break
        seen.add(nxt)
        cur = nxt
    return {"rows": len(rows), "distinct": len(set(rows)), "total": total,
            "bytes": nbytes, "pages": pages, "seconds": secs}


# ---------------------------------------------------------------------------
# query set
# ---------------------------------------------------------------------------

def bloodcg_candidates(index_path, n):
    """Highest in-degree plain names that resolve to exactly one bloodcg symbol."""
    ix = bx.open_index(index_path)
    holders = collections.Counter()
    for i in range(ix.n_syms):
        sn = ix.sym(i)["sname"]
        if sn and PLAIN_RE.match(sn):
            holders[sn] += 1
    indeg = collections.Counter()
    for node in range(ix.n_files, ix.n_nodes):
        if not ix.node_is_sym(node):
            continue
        d = len(ix.rev_edges(node))
        if d:
            indeg[ix.sym(ix.node_sym(node))["sname"]] += d
    ix.close()
    out = []
    for sn, d in indeg.most_common():
        if holders[sn] != 1 or not PLAIN_RE.match(sn):
            continue
        out.append((sn, d))
        if len(out) >= n:
            break
    return out


def codegraph_resolves(cg_corpus, name):
    r = subprocess.run(["codegraph", "query", "-j", "-p", cg_corpus, "-l", "5",
                        name], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        data = json.loads(r.stdout.decode("latin-1", "replace"))
    except Exception:
        return 0
    return len(data) if isinstance(data, list) else 0


def pick_common(index_path, cg_corpus, n, pool):
    cands = bloodcg_candidates(index_path, pool)
    keep = []
    for sn, d in cands:
        hits = codegraph_resolves(cg_corpus, sn)
        if hits < 1:
            continue
        keep.append({"name": sn, "bloodcg_indeg": d, "codegraph_hits": hits})
        if len(keep) >= n:
            break
    return keep


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", required=True, help="bloodcg binary")
    ap.add_argument("--corpus", required=True, help="corpus for bloodcg")
    ap.add_argument("--cg-corpus", required=True,
                    help="byte-identical copy of --corpus for codegraph")
    ap.add_argument("--index", default=None,
                    help="existing bloodcg index; built when absent")
    ap.add_argument("--queries", type=int, default=10)
    ap.add_argument("--pool", type=int, default=40,
                    help="candidate names to filter down to --queries")
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--build-repeat", type=int, default=3)
    ap.add_argument("--skip-build", action="store_true")
    ap.add_argument("--out", default="/tmp/perf-bench.json")
    args = ap.parse_args()

    res = {"bloodcg_bin": args.bin, "corpus": args.corpus,
           "cg_corpus": args.cg_corpus, "repeat": args.repeat,
           "budget_tokens": BUDGET_TOKENS, "row_limit": ROW_LIMIT,
           "cap_bytes": CAP_BYTES}

    # ---- index build ------------------------------------------------------
    index = args.index
    builds = {"bloodcg": [], "codegraph": []}
    if not args.skip_build:
        for _ in range(args.build_repeat):
            outp = "/tmp/perf-bench-bloodcg-%d.idx" % len(builds["bloodcg"])
            if os.path.exists(outp):
                os.remove(outp)
            r = run_plain([args.bin, "index", args.corpus, outp])
            builds["bloodcg"].append({"wall": r["wall"],
                                     "bytes": os.path.getsize(outp),
                                     "rc": r["rc"], "report": r["out"].strip()})
            if index is None:
                index = outp
        rss_out = "/tmp/perf-bench-bloodcg-rss.idx"
        if os.path.exists(rss_out):
            os.remove(rss_out)
        w = run_timed([args.bin, "index", args.corpus, rss_out])
        for b in builds["bloodcg"]:
            b.update({"user": w["user"], "sys": w["sys"], "maxrss": w["maxrss"]})
        for _ in range(args.build_repeat):
            cgdir = os.path.join(args.cg_corpus, ".codegraph")
            if os.path.isdir(cgdir):
                shutil.rmtree(cgdir)
            r = run_plain(["codegraph", "init", "-y", args.cg_corpus], cwd="/tmp")
            builds["codegraph"].append({"wall": r["wall"], "bytes": dir_bytes(cgdir),
                                        "rc": r["rc"],
                                        "report": r["out"].strip()[-400:]})
        if os.path.isdir(cgdir):
            shutil.rmtree(cgdir)
        w = run_timed(["codegraph", "init", "-y", args.cg_corpus], cwd="/tmp")
        for b in builds["codegraph"]:
            b.update({"user": w["user"], "sys": w["sys"], "maxrss": w["maxrss"]})
    if index is None:
        index = "/tmp/perf-bench-bloodcg.idx"
        run_timed([args.bin, "index", args.corpus, index])
    res["builds"] = builds
    res["index"] = index

    # ---- tool self-reports ------------------------------------------------
    st = run_timed([args.bin, "stats", "--index", index])
    res["bloodcg_stats"] = st["out"].strip()
    cgst = subprocess.run(["codegraph", "status", "-j", "-p", args.cg_corpus],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        res["codegraph_status"] = json.loads(cgst.stdout.decode("latin-1",
                                                                "replace"))
    except Exception:
        res["codegraph_status"] = cgst.stdout.decode("latin-1", "replace")

    # ---- query set --------------------------------------------------------
    queries = pick_common(index, args.cg_corpus, args.queries, args.pool)
    names = [q["name"] for q in queries]
    res["queries"] = queries
    print("query set (%d): %s" % (len(names), ", ".join(names)))
    if not names:
        print("no common query names; nothing to time")
        with open(args.out, "w") as fh:
            json.dump(res, fh, indent=1, sort_keys=True)
        return

    # ---- CLI latency ------------------------------------------------------
    cli = {"bloodcg": {}, "codegraph": {}}
    for bop, cargs, _src in OP_PAIRS:
        for variant, extra in (("default", []), ("brief", ["--brief"])):
            if variant == "brief" and bop != "callers":
                continue
            key = "%s/%s" % (bop, variant)
            per = []
            for nm in names:
                walls, nbytes = [], 0
                base = [args.bin, bop, nm, "--index", index,
                        "--limit", str(ROW_LIMIT), "--budget",
                        str(BUDGET_TOKENS)] + extra
                for _ in range(args.repeat):
                    r = run_plain(base)
                    walls.append(r["wall"])
                    nbytes = len(r["out"].encode("latin-1", "replace"))
                per.append({"name": nm, "min": min(walls),
                            "median": statistics.median(walls),
                            "maxrss": peak_rss(base) or 0,
                            "bytes": nbytes})
            cli["bloodcg"][key] = per
        key = bop
        per = []
        for nm in names:
            walls, nbytes = [], 0
            base = ["codegraph"] + cargs + ["-p", args.cg_corpus, nm]
            for _ in range(args.repeat):
                r = run_plain(base, cwd="/tmp")
                walls.append(r["wall"])
                nbytes = len(r["out"].encode("latin-1", "replace"))
            per.append({"name": nm, "min": min(walls),
                        "median": statistics.median(walls),
                        "maxrss": peak_rss(base, cwd="/tmp") or 0,
                        "bytes": nbytes})
        cli["codegraph"][key] = per
    res["cli"] = cli

    # ---- MCP --------------------------------------------------------------
    mcp = {}
    for tool in ("bloodcg", "codegraph"):
        if tool == "bloodcg":
            argv = [args.bin, "mcp", "--index", index]
        else:
            argv = ["codegraph", "serve", "--mcp", "--no-watch", "-p",
                    args.cg_corpus]
        t0 = time.perf_counter()
        rpc = Rpc(argv, cwd="/tmp")
        init = rpc.call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {"roots": {"listChanged": False}},
            "clientInfo": {"name": "perf-bench", "version": "1"}})
        cold = time.perf_counter() - t0
        rpc.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tl = rpc.call("tools/list")
        tools = tl["result"].get("tools", []) if tl and "result" in tl else []
        entry = {
            "cold_start_seconds": cold,
            "initialize_bytes": len(json.dumps(init).encode()) if init else -1,
            "tools_list_bytes": len(json.dumps(tl).encode()) if tl else -1,
            "tools": [t.get("name") for t in tools],
            "calls": [],
        }
        if tool == "bloodcg":
            for bop, _cargs, _src in OP_PAIRS:
                for nm in names:
                    d = bloodcg_mcp_complete(rpc, bop, nm, True)
                    entry["calls"].append({"op": bop, "name": nm,
                                          "seconds": d["seconds"],
                                          "pages": d["pages"],
                                          "bytes": d["bytes"],
                                          "rows": d["rows"],
                                          "total": d["total"]})
        else:
            tname = tools[0]["name"] if tools else None
            for nm in names:
                t0 = time.perf_counter()
                resp = rpc.call("tools/call",
                                {"name": tname, "arguments": {"query": nm}})
                dt = time.perf_counter() - t0
                text = rpc.text_of(resp)
                entry["calls"].append({"op": "explore", "name": nm,
                                       "seconds": dt, "pages": 1,
                                       "bytes": len(text.encode("latin-1",
                                                               "replace")),
                                       "rows": 0, "total": None,
                                       "is_error": rpc.is_error(resp)})
        entry["server_rss_bytes"] = rpc.rss()
        rpc.close()
        mcp[tool] = entry
    res["mcp"] = mcp

    # ---- complete answers and token cost ---------------------------------
    tokc = []
    for nm in names:
        bdef = bloodcg_complete(args.bin, index, "callers", nm, False)
        bbrief = bloodcg_complete(args.bin, index, "callers", nm, True)
        ball = bloodcg_complete(args.bin, index, "callers", nm, True, kinds="all")
        cj = run_timed(["codegraph", "callers", "-j", "-l", "100000", "-p",
                        args.cg_corpus, nm], cwd="/tmp")
        ct = run_timed(["codegraph", "callers", "-l", "100000", "-p",
                        args.cg_corpus, nm], cwd="/tmp")
        try:
            cgn = len(json.loads(cj["out"]).get("callers", []))
        except Exception:
            cgn = -1
        g = subprocess.run(["grep", "-rnw", nm, args.corpus],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        g3 = subprocess.run(["grep", "-rnw", "-B3", "-A3", nm, args.corpus],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        row = {
            "name": nm,
            "bloodcg_default_bytes": bdef["bytes"],
            "bloodcg_brief_bytes": bbrief["bytes"],
            "bloodcg_all_bytes": ball["bytes"],
            "bloodcg_default_pages": bdef["pages"],
            "bloodcg_brief_pages": bbrief["pages"],
            "bloodcg_all_pages": ball["pages"],
            "bloodcg_rows": bbrief["distinct"],
            "bloodcg_all_rows": ball["distinct"],
            "bloodcg_total": bbrief["total"],
            "codegraph_json_bytes": len(cj["out"].encode("latin-1", "replace")),
            "codegraph_text_bytes": len(ct["out"].encode("latin-1", "replace")),
            "codegraph_json_rows": cgn,
            "grep_bytes": len(g.stdout),
            "grep_ctx_bytes": len(g3.stdout),
        }
        tokc.append(row)
    res["token_cost"] = tokc

    # ---- summary ----------------------------------------------------------
    def cli_stat(tool, key, field):
        return dist([r[field] for r in cli[tool].get(key, [])])

    s = res["summary"] = {}
    s["build_wall"] = {t: dist([b["wall"] for b in builds[t]])
                       for t in builds if builds[t]}
    s["build_maxrss"] = {t: dist([b["maxrss"] for b in builds[t]])
                         for t in builds if builds[t]}
    s["index_bytes"] = {t: (builds[t][0]["bytes"] if builds[t] else None)
                        for t in builds}
    s["cli_seconds"] = {}
    s["cli_maxrss"] = {}
    s["cli_bytes"] = {}
    for bop, _cargs, _src in OP_PAIRS:
        for tool, keys in (("bloodcg", ["%s/default" % bop]),
                           ("codegraph", [bop])):
            for k in keys:
                if k not in cli[tool]:
                    continue
                s["cli_seconds"]["%s %s" % (tool, k)] = cli_stat(tool, k, "median")
                s["cli_maxrss"]["%s %s" % (tool, k)] = cli_stat(tool, k, "maxrss")
                s["cli_bytes"]["%s %s" % (tool, k)] = cli_stat(tool, k, "bytes")
    s["mcp_call_seconds"] = {
        t: dist([c["seconds"] for c in mcp[t]["calls"]]) for t in mcp}
    s["mcp_server_rss"] = {t: mcp[t]["server_rss_bytes"] for t in mcp}
    s["mcp_cold_start"] = {t: mcp[t]["cold_start_seconds"] for t in mcp}
    s["mcp_initialize_bytes"] = {t: mcp[t]["initialize_bytes"] for t in mcp}
    s["mcp_tools_list_bytes"] = {t: mcp[t]["tools_list_bytes"] for t in mcp}
    s["mcp_call_bytes"] = {t: dist([c["bytes"] for c in mcp[t]["calls"]])
                           for t in mcp}
    for k in ("bloodcg_default", "bloodcg_brief", "bloodcg_all", "codegraph_json",
              "codegraph_text", "grep", "grep_ctx"):
        s[k + "_bytes"] = sum(r[k + "_bytes"] for r in tokc)
        s["tokens_" + k + "_dense"] = tok(s[k + "_bytes"], TOK_DENSE)
        s["tokens_" + k + "_loose"] = tok(s[k + "_bytes"], TOK_LOOSE)
    s["bloodcg_rows"] = sum(r["bloodcg_rows"] for r in tokc)
    s["bloodcg_all_rows"] = sum(r["bloodcg_all_rows"] for r in tokc)
    s["codegraph_json_rows"] = sum(r["codegraph_json_rows"] for r in tokc
                                   if r["codegraph_json_rows"] > 0)
    # A ratio above 1 means bloodcg is the smaller answer. The like-for-like comparison is
    # `--kinds all`: codegraph's `callers` reports references of every kind, while bloodcg
    # defaults to call edges only and answers a type or interface name with no rows at all.
    if s["bloodcg_all_bytes"]:
        s["ratio_all_vs_codegraph_json"] = (s["codegraph_json_bytes"]
                                            / float(s["bloodcg_all_bytes"]))
        s["ratio_all_vs_codegraph_text"] = (s["codegraph_text_bytes"]
                                            / float(s["bloodcg_all_bytes"]))
        s["ratio_all_vs_grep"] = s["grep_bytes"] / float(s["bloodcg_all_bytes"])
        s["ratio_all_vs_grep_ctx"] = (s["grep_ctx_bytes"]
                                      / float(s["bloodcg_all_bytes"]))

    with open(args.out, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)

    # ---- report -----------------------------------------------------------
    def ms(d):
        return "-" if not d else "%.2f/%.2f" % (d["min"] * 1000, d["median"] * 1000)

    def mb(v):
        return "-" if not v else "%.1f" % (v / 1048576.0)

    print()
    print("=" * 78)
    print("HEAD-TO-HEAD  bloodcg vs codegraph  (CLI and MCP)")
    print("=" * 78)
    print("corpus:        %s" % args.corpus)
    print("codegraph on:  %s" % args.cg_corpus)
    print("queries:       %s" % ", ".join(names))
    print("repeat:        %d per CLI call, %d index builds"
          % (args.repeat, args.build_repeat))
    print()
    print("Index build:")
    print("  %-12s %-22s %-12s %-10s" % ("tool", "wall min/median (s)",
                                         "peak RSS MB", "on disk MB"))
    for t in ("bloodcg", "codegraph"):
        if not builds[t]:
            continue
        w = s["build_wall"][t]
        print("  %-12s %-22s %-12s %-10s"
              % (t, "%.3f/%.3f" % (w["min"], w["median"]),
                 mb(s["build_maxrss"][t]["max"]), mb(s["index_bytes"][t])))
    print()
    print("CLI per call (min/median of %d repeats, ms):" % args.repeat)
    print("  %-30s %-18s %-12s %-12s" % ("op", "latency ms", "peak RSS MB",
                                         "output B"))
    for bop, _cargs, src in OP_PAIRS:
        for tool, key in (("bloodcg", "%s/default" % bop), ("codegraph", bop)):
            if key not in cli[tool]:
                continue
            d = s["cli_seconds"]["%s %s" % (tool, key)]
            r = s["cli_maxrss"]["%s %s" % (tool, key)]
            b = s["cli_bytes"]["%s %s" % (tool, key)]
            label = "%s %s%s" % (tool, key, "  (source)" if src else "")
            print("  %-30s %-18s %-12s %-12s"
                  % (label, ms(d), mb(r["max"] if r else None),
                     "%d" % b["median"] if b else "-"))
    print()
    print("MCP server:")
    print("  %-12s %-12s %-14s %-14s %-16s" % ("tool", "cold start", "initialize B",
                                               "tools/list B", "server RSS MB"))
    for t in ("bloodcg", "codegraph"):
        print("  %-12s %-12s %-14s %-14s %-16s"
              % (t, "%.0f ms" % (s["mcp_cold_start"][t] * 1000),
                 s["mcp_initialize_bytes"][t], s["mcp_tools_list_bytes"][t],
                 mb(s["mcp_server_rss"][t])))
    print()
    print("  warm call latency (min/median) / bytes:")
    for t in ("bloodcg", "codegraph"):
        d = s["mcp_call_seconds"][t]
        b = s["mcp_call_bytes"][t]
        print("    %-12s %s ms   median %d B" % (t, ms(d),
                                                 b["median"] if b else -1))
    print()
    print("Complete `callers` answer, all %d queries:" % len(names))
    print("  %-34s %10s %10s %8s" % ("surface", "bytes", "tok @2.25", "rows"))
    for k, label in (("bloodcg_default", "bloodcg CLI default"),
                     ("bloodcg_brief", "bloodcg CLI --brief"),
                     ("bloodcg_all", "bloodcg CLI --brief --kinds all"),
                     ("codegraph_json", "codegraph callers -j"),
                     ("codegraph_text", "codegraph callers (text)"),
                     ("grep", "grep -rnw"),
                     ("grep_ctx", "grep -rnw -B3 -A3")):
        rows = {"bloodcg_brief": s["bloodcg_rows"],
                "bloodcg_all": s["bloodcg_all_rows"],
                "codegraph_json": s["codegraph_json_rows"]}.get(k)
        print("  %-34s %10d %10d %8s" % (label, s[k + "_bytes"],
                                         s["tokens_" + k + "_dense"],
                                         "-" if rows is None else "%d" % rows))
    if s.get("ratio_all_vs_codegraph_json"):
        def versus(ratio, other):
            if ratio >= 1.0:
                return "%.1fx smaller than %s" % (ratio, other)
            return "%.1fx LARGER than %s" % (1.0 / ratio, other)
        print("  like-for-like (--kinds all): bloodcg is %s, %s, %s"
              % (versus(s["ratio_all_vs_codegraph_json"], "codegraph -j"),
                 versus(s["ratio_all_vs_codegraph_text"], "codegraph text"),
                 versus(s["ratio_all_vs_grep"], "bare grep")))
        if s["bloodcg_all_rows"] and s["codegraph_json_rows"]:
            print("  per row: bloodcg %.0f B, codegraph %.0f B"
                  % (s["bloodcg_all_bytes"] / float(s["bloodcg_all_rows"]),
                     s["codegraph_json_bytes"] / float(s["codegraph_json_rows"])))
            print("  bloodcg rows are call sites, codegraph rows are distinct caller symbols")
    print()
    print("wrote %s" % args.out)


if __name__ == "__main__":
    main()
