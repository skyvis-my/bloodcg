"""Agent-surface benchmark: drive bloodcg through the CLI and through MCP stdio.

The token claim is measured as *bytes to deliver a complete answer*, not bytes of
one response. A truncated answer is not a cheaper answer, it is a partial one, so
every bloodcg figure here paginates to exhaustion and counts every page. The grep
baselines are likewise what an agent would actually pay:

  bare      `grep -rnw NAME` -- a pointer list, the same shape bloodcg returns
  ctx3      `grep -rnw -B3 -A3 NAME` -- the minimum context to read a hit
  open      every distinct file a bare grep hit, whole -- what reading costs

For one fixed query set this measures, per surface:

  * latency -- CLI wall time including process spawn, MCP warm-call latency
  * resource use -- per-invocation peak RSS (CLI) and resident RSS (MCP server)
  * response bytes and estimated tokens
  * round trips needed to deliver the complete answer

and checks the output contract an agent depends on: a response envelope on every
page, the 4 KB cap, resumable pagination that delivers exactly `total` rows,
announced truncation, fast not-found, announced ambiguity, no degenerate stored
names, and byte-identical rows between the CLI and MCP surfaces.

Nothing under src/, package.blood or vendor/ is written; vendor paths are only
passed as arguments and read.
"""

import argparse
import collections
import json
import os
import re
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bloodindex as bx          # noqa: E402

# Dense line-numbered source tokenises at ~2.25 chars/token (research/33); the
# common bytes/4 estimator undercounts by ~40%. Both are reported.
TOK_DENSE = 2.25
TOK_LOOSE = 4.0

CAP_BYTES = 4096
BUDGET_TOKENS = 1024
ROW_LIMIT = 500
MAX_PAGES = 400

# A row is either spelled in full (`edge ...`, `sym ...`, `site ...`) or, when it matches a
# shape the response declared, as its payload alone (`from=`, `to=`, `at=`) for the dominant
# `row_prefix=` or as a `pN` tag against `row_prefixN=`.
ROW_RE = re.compile(r"^(?:sym |edge |site |from=|to=|at=|p\d+ )")
# `returned_counts=result_rows`: `total` and `returned` count result rows only. The unresolved
# `site ` rows are supplementary and cap-limited, so they are counted and compared separately --
# otherwise a complete answer looks short by exactly the number of site rows that fit the budget.
SUPPLEMENTARY_RE = re.compile(r"^site ")
PLAIN_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
SHAPE_DECL_RE = re.compile(r"^row_prefix(\d*)=(.*)$", re.M)
TAG_RE = re.compile(r"^p(\d+) ")


def shapes_resolve(text):
    """Every row resolves to a shape its own page declared.

    A row that resolves to nothing has silently dropped its kind, tier and via, so it is not
    an answer any more -- it is a pointer with no provenance. This catches an empty shape
    dictionary being read as "the row conforms to the dominant shape".
    """
    head, _, body = text.partition("\n---\n")
    declared = {int(m.group(1) or 1) for m in SHAPE_DECL_RE.finditer(head)}
    for ln in body.splitlines():
        if not ROW_RE.match(ln) or ln.startswith(("sym ", "site ", "edge ")):
            continue
        tag = TAG_RE.match(ln)
        if tag:
            if int(tag.group(1)) not in declared:
                return False
        elif 1 not in declared:
            return False
    return True


def tok(nbytes, rate):
    return nbytes / rate


def dist(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    return {"min": min(vals), "median": statistics.median(vals),
            "mean": sum(vals) / len(vals), "max": max(vals), "n": len(vals)}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def run_cli(binary, argv, timeout=120):
    """Run one CLI invocation under /usr/bin/time -l; return out, secs, maxrss."""
    t0 = time.perf_counter()
    p = subprocess.run(["/usr/bin/time", "-l", binary] + argv,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=timeout)
    dt = time.perf_counter() - t0
    err = p.stderr.decode("latin-1", "replace")
    m = re.search(r"(\d+)\s+maximum resident set size", err)
    rss = int(m.group(1)) if m else None
    return p.stdout.decode("latin-1", "replace"), dt, rss, p.returncode


def run_cli_plain(binary, argv, timeout=120):
    """Run one CLI invocation directly; return out, secs, rc.

    /usr/bin/time costs ~1.7 ms of its own exec, which is the same order as a whole
    bloodcg query, so page latency is timed without it and RSS comes from a single
    wrapped run instead.
    """
    t0 = time.perf_counter()
    p = subprocess.run([binary] + argv, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=timeout)
    return p.stdout.decode("latin-1", "replace"), time.perf_counter() - t0, p.returncode


def parse_rows(text):
    return [ln for ln in text.splitlines() if ROW_RE.match(ln)]


def parse_result_rows(text):
    return [ln for ln in parse_rows(text) if not SUPPLEMENTARY_RE.match(ln)]


def parse_field(text, key):
    m = re.search(r"(?:^|\s)%s=(\S+)" % re.escape(key), text)
    return m.group(1) if m else None


def paginate_cli(binary, index, op, name, brief, limit=ROW_LIMIT,
                 budget=BUDGET_TOKENS, max_pages=MAX_PAGES):
    """Deliver the complete answer over as many pages as it takes."""
    rows = []
    result_rows = []
    supp_rows = []
    shown_ok = True
    shape_ok = True
    pages = []
    cur = ""
    total = None
    last_remaining = None
    env_ok = True
    trunc_ok = True
    cycle = False
    seen = set()
    nbytes = 0
    page_bytes = []
    secs = 0.0
    rss = None
    while len(pages) < max_pages:
        argv = [op, name, "--index", index, "--limit", str(limit),
                "--budget", str(budget)]
        if brief:
            argv.append("--brief")
        if cur:
            argv += ["--cursor", cur]
        out, dt, _rc = run_cli_plain(binary, argv)
        secs += dt
        if rss is None:
            # the first page carries the legend and shape declarations, so it is the
            # heaviest page and its peak RSS stands for the whole answer
            rss = run_cli(binary, argv)[2]
        nb = len(out.encode("latin-1", "replace"))
        nbytes += nb
        page_bytes.append(nb)
        pages.append(dt)
        rows.extend(parse_rows(out))
        result_rows.extend(parse_result_rows(out))
        supp = [ln for ln in parse_rows(out) if SUPPLEMENTARY_RE.match(ln)]
        supp_rows.extend(supp)
        if not shapes_resolve(out):
            shape_ok = False
        shown = parse_field(out, "shown")
        if shown is None:
            if supp:
                shown_ok = False
        elif int(shown) != len(supp):
            shown_ok = False
        if total is None:
            total = parse_field(out, "total")
        rem = parse_field(out, "remaining")
        if rem is None:
            env_ok = False
        else:
            last_remaining = rem
        got = parse_field(out, "returned")
        trunc = parse_field(out, "truncated")
        nxt = parse_field(out, "cursor")
        if trunc == "true":
            if not nxt:
                trunc_ok = False
        elif trunc != "false":
            trunc_ok = False
        if not nxt:
            break
        if nxt in seen:
            cycle = True
            break
        seen.add(nxt)
        cur = nxt
        if got is not None and rem is not None and rem == "0":
            break
    return {"pages": len(pages), "rows": len(rows), "row_list": rows,
            "distinct": len(set(rows)), "total": total,
            "result_list": result_rows, "result_distinct": len(set(result_rows)),
            "supp_list": supp_rows, "supp_distinct": len(set(supp_rows)),
            "shown_ok": shown_ok, "shape_ok": shape_ok,
            "last_remaining": last_remaining, "envelope": env_ok,
            "truncation_announced": trunc_ok, "cycle": cycle,
            "capped": len(pages) >= max_pages, "bytes": nbytes,
            "page_bytes": page_bytes, "seconds": secs,
            "page_seconds": pages, "maxrss": rss}


# ---------------------------------------------------------------------------
# MCP
# ---------------------------------------------------------------------------

class Mcp(object):
    def __init__(self, binary, index):
        self.p = subprocess.Popen([binary, "mcp", "--index", index],
                                  stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL)
        self._id = 0
        self._send({"jsonrpc": "2.0", "id": self._next(),
                    "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05",
                               "capabilities": {},
                               "clientInfo": {"name": "agent-bench",
                                              "version": "1"}}})
        self._read()
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _next(self):
        self._id += 1
        return self._id

    def _send(self, obj):
        self.p.stdin.write((json.dumps(obj) + "\n").encode())
        self.p.stdin.flush()

    def _read(self):
        line = self.p.stdout.readline()
        if not line:
            return None
        return json.loads(line.decode("latin-1", "replace"))

    def list_tools(self):
        i = self._next()
        self._send({"jsonrpc": "2.0", "id": i, "method": "tools/list"})
        return self._read()

    def call(self, tool, arguments):
        i = self._next()
        t0 = time.perf_counter()
        self._send({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments}})
        resp = self._read()
        dt = time.perf_counter() - t0
        text = ""
        if resp and "result" in resp:
            for c in resp["result"].get("content", []):
                if c.get("type") == "text":
                    text += c.get("text", "")
        is_err = bool(resp and resp.get("result", {}).get("isError"))
        return text, dt, is_err, resp

    def rss(self):
        try:
            out = subprocess.run(["ps", "-o", "rss=", "-p", str(self.p.pid)],
                                 stdout=subprocess.PIPE).stdout.decode().strip()
            return int(out) * 1024 if out else None
        except Exception:
            return None

    def close(self):
        try:
            self.p.stdin.close()
        except Exception:
            pass
        try:
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()


def paginate_mcp(mcp, op, name, brief, limit=ROW_LIMIT,
                 budget=BUDGET_TOKENS, max_pages=MAX_PAGES):
    rows = []
    result_rows = []
    supp_rows = []
    shown_ok = True
    shape_ok = True
    pages = []
    cur = ""
    total = None
    last_remaining = None
    env_ok = True
    trunc_ok = True
    cycle = False
    seen = set()
    nbytes = 0
    page_bytes = []
    is_err = False
    while len(pages) < max_pages:
        args = {"op": op, "name": name, "budget_tokens": budget,
                "limit": limit, "brief": brief}
        if cur:
            args["cursor"] = cur
        text, dt, err, _raw = mcp.call("bloodcg_query", args)
        is_err = is_err or err
        nb = len(text.encode("latin-1", "replace"))
        nbytes += nb
        page_bytes.append(nb)
        pages.append(dt)
        rows.extend(parse_rows(text))
        result_rows.extend(parse_result_rows(text))
        supp = [ln for ln in parse_rows(text) if SUPPLEMENTARY_RE.match(ln)]
        supp_rows.extend(supp)
        if not shapes_resolve(text):
            shape_ok = False
        shown = parse_field(text, "shown")
        if shown is None:
            if supp:
                shown_ok = False
        elif int(shown) != len(supp):
            shown_ok = False
        if total is None:
            total = parse_field(text, "total")
        rem = parse_field(text, "remaining")
        if rem is None:
            env_ok = False
        else:
            last_remaining = rem
        trunc = parse_field(text, "truncated")
        nxt = parse_field(text, "cursor")
        if trunc == "true":
            if not nxt:
                trunc_ok = False
        elif trunc != "false":
            trunc_ok = False
        if not nxt:
            break
        if nxt in seen:
            cycle = True
            break
        seen.add(nxt)
        cur = nxt
        if rem == "0":
            break
    return {"pages": len(pages), "rows": len(rows), "row_list": rows,
            "distinct": len(set(rows)), "total": total,
            "result_list": result_rows, "result_distinct": len(set(result_rows)),
            "supp_list": supp_rows, "supp_distinct": len(set(supp_rows)),
            "shown_ok": shown_ok, "shape_ok": shape_ok,
            "last_remaining": last_remaining, "envelope": env_ok,
            "truncation_announced": trunc_ok, "cycle": cycle,
            "capped": len(pages) >= max_pages, "bytes": nbytes,
            "page_bytes": page_bytes, "page_seconds": pages,
            "is_error": is_err}


# ---------------------------------------------------------------------------
# query set
# ---------------------------------------------------------------------------

def pick_names(index_path, n):
    """The n most-called names that the tool can answer without abstaining.

    In-degree is the worst case for `callers`. Names carried by more than one
    symbol row are skipped: the tool abstains on them by design (it materialises
    only resolved edges), so querying them measures the abstention, not the
    graph. Non-identifier names are skipped for the same reason.
    """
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
    best = []
    for sn, d in indeg.most_common():
        if holders[sn] != 1 or not PLAIN_RE.match(sn):
            continue
        best.append((sn, d))
        if len(best) >= n:
            break
    return best


def ambiguous_name(index_path):
    """The plain name carried by the most symbol rows, for the abstention check."""
    ix = bx.open_index(index_path)
    holders = collections.Counter()
    for i in range(ix.n_syms):
        sn = ix.sym(i)["sname"]
        if sn and PLAIN_RE.match(sn):
            holders[sn] += 1
    ix.close()
    if not holders:
        return None, 0
    sn, c = holders.most_common(1)[0]
    return sn, c


def self_edge_name(index_path):
    """A symbol whose own edge list contains an edge back to itself."""
    ix = bx.open_index(index_path)
    found = None
    for node in range(ix.n_files, ix.n_nodes):
        fwd = set()
        for k in ix.fwd_edges(node):
            other, site, _meta = ix.edge(k, "fwd")
            fwd.add((other, int(site)))
        if not fwd:
            continue
        for k in ix.rev_edges(node):
            other, site, _meta = ix.edge(k, "rev")
            if (other, int(site)) in fwd:
                if ix.node_is_sym(node):
                    found = ix.sym(ix.node_sym(node))["sname"]
                break
        if found:
            break
    ix.close()
    return found


# ---------------------------------------------------------------------------
# grep baselines
# ---------------------------------------------------------------------------

def grep_run(corpus, name, context=0):
    argv = ["grep", "-rnw"]
    if context:
        argv += ["-B%d" % context, "-A%d" % context]
    argv += [name, corpus]
    t0 = time.perf_counter()
    p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return len(p.stdout), time.perf_counter() - t0


def grep_open_bytes(corpus, name):
    """Bytes an agent pays to read every distinct file a bare grep hit."""
    t0 = time.perf_counter()
    p = subprocess.run(["grep", "-rlw", name, corpus],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    dt = time.perf_counter() - t0
    total = 0
    files = 0
    for line in p.stdout.decode("latin-1", "replace").splitlines():
        if not line:
            continue
        files += 1
        try:
            total += os.path.getsize(line)
        except OSError:
            pass
    return total, files, dt


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--queries", type=int, default=10)
    ap.add_argument("--out", default="/tmp/agent-bench.json")
    args = ap.parse_args()

    names = pick_names(args.index, args.queries)
    print("query set (name, incoming edges): %s" % names)

    res = {"binary": args.bin, "index": args.index, "corpus": args.corpus,
           "budget_tokens": BUDGET_TOKENS, "row_limit": ROW_LIMIT,
           "queries": [{"name": n, "indeg": d} for n, d in names]}

    # ---- MCP: complete delivery, warm, default and brief ----
    mcp = Mcp(args.bin, args.index)
    tl = mcp.list_tools()
    tl_bytes = len(json.dumps(tl).encode()) if tl else 0
    tools = []
    if tl and "result" in tl:
        tools = tl["result"].get("tools", [])
    listed = [t.get("name") for t in tools]

    mcp_def, mcp_brief = [], []
    for name, _d in names:
        mcp_def.append(dict(paginate_mcp(mcp, "callers", name, False),
                            name=name))
        mcp_brief.append(dict(paginate_mcp(mcp, "callers", name, True),
                              name=name))
    server_rss = mcp.rss()

    amb_name, amb_holders = ambiguous_name(args.index)
    amb = None
    if amb_name:
        text, dt, err, _raw = mcp.call("bloodcg_query",
                                       {"op": "callers", "name": amb_name,
                                        "budget_tokens": BUDGET_TOKENS,
                                        "limit": ROW_LIMIT})
        amb = {"name": amb_name, "holders": amb_holders, "seconds": dt,
               "is_error": err, "announced": "ambiguous:" in text,
               "bytes": len(text.encode("latin-1", "replace"))}

    nf_text, nf_dt, nf_err, _raw = mcp.call(
        "bloodcg_query", {"op": "callers", "name": "zzz_no_such_symbol_zzz",
                          "budget_tokens": BUDGET_TOKENS, "limit": ROW_LIMIT})
    notfound = {"seconds": nf_dt, "is_error": nf_err,
                "envelope": parse_field(nf_text, "total") is not None,
                "said_not_found": "not found:" in nf_text,
                "bytes": len(nf_text.encode("latin-1", "replace"))}

    mcp.close()
    res["mcp"] = {"tools_listed": listed, "tools_list_bytes": tl_bytes,
                  "server_rss": server_rss, "default": mcp_def,
                  "brief": mcp_brief, "ambiguous": amb, "not_found": notfound}

    # ---- CLI: complete delivery, default and brief ----
    cli_def, cli_brief = [], []
    for name, _d in names:
        cli_def.append(dict(paginate_cli(args.bin, args.index, "callers",
                                         name, False), name=name))
        cli_brief.append(dict(paginate_cli(args.bin, args.index, "callers",
                                           name, True), name=name))
    res["cli"] = {"default": cli_def, "brief": cli_brief}

    # ---- token cost vs grep, on complete answers ----
    tok_rows = []
    for i, (name, _d) in enumerate(names):
        g0, gt0 = grep_run(args.corpus, name, 0)
        g3, gt3 = grep_run(args.corpus, name, 3)
        opened, nfiles, got = grep_open_bytes(args.corpus, name)
        tok_rows.append({
            "name": name,
            "bloodcg_default_bytes": cli_def[i]["bytes"],
            "bloodcg_brief_bytes": cli_brief[i]["bytes"],
            "bloodcg_default_pages": cli_def[i]["pages"],
            "bloodcg_brief_pages": cli_brief[i]["pages"],
            "grep_bytes": g0, "grep_ctx_bytes": g3, "grep_open_bytes": opened,
            "grep_open_files": nfiles,
            "grep_seconds": round(gt0, 3),
            "grep_ctx_seconds": round(gt3, 3),
            "grep_open_seconds": round(got, 3),
        })
    res["token_cost"] = tok_rows

    # ---- contract checks ----
    checks = []

    def check(label, ok, detail):
        checks.append({"check": label, "ok": bool(ok), "detail": detail})

    # 4 KB cap, every page of every complete delivery, both surfaces, both modes
    over = []
    worst = 0
    npages = 0
    for label, group in (("mcp/default", mcp_def), ("mcp/brief", mcp_brief),
                         ("cli/default", cli_def), ("cli/brief", cli_brief)):
        for r in group:
            for nb in r["page_bytes"]:
                npages += 1
                worst = max(worst, nb)
                if nb > CAP_BYTES:
                    over.append("%s %s %dB" % (label, r["name"], nb))
    check("4KB cap holds on every page", not over,
          "%d pages, worst %dB%s" % (npages, worst,
                                     ("; over: %s" % over[:2]) if over else ""))

    # envelope on every page
    bad_env = [r["name"] for r in mcp_def + mcp_brief + cli_def + cli_brief
               if not r["envelope"]]
    check("envelope on every page", not bad_env,
          "missing on %s" % bad_env[:3])

    # truncation always announced with a cursor
    bad_tr = [r["name"] for r in mcp_def + mcp_brief + cli_def + cli_brief
              if not r["truncation_announced"]]
    check("truncation always announced", not bad_tr,
          "unannounced on %s" % bad_tr[:3])

    # complete delivery: result rows delivered == total, no cycle, no page cap
    def complete(rows, label):
        bad = [(r["name"], r["total"], r["result_distinct"], r["pages"])
               for r in rows
               if r["total"] is None or int(r["total"]) != r["result_distinct"]
               or r["cycle"] or r["capped"]]
        check("%s delivers exactly total" % label, not bad,
              "bad %s" % bad[:2] if bad else
              "%d answers, %d rows" % (len(rows),
                                       sum(r["result_distinct"] for r in rows)))

    complete(mcp_def, "mcp/default")
    complete(mcp_brief, "mcp/brief")
    complete(cli_def, "cli/default")
    complete(cli_brief, "cli/brief")

    # last page residual is zero
    bad_rem = [r["name"] for r in mcp_def + mcp_brief + cli_def + cli_brief
               if r["last_remaining"] != "0"]
    check("last page remaining == 0", not bad_rem,
          "non-zero on %s" % bad_rem[:3])

    # CLI and MCP deliver the same rows
    diff = []
    for i, (name, _d) in enumerate(names):
        a = sorted(cli_def[i]["row_list"])
        b = sorted(mcp_def[i]["row_list"])
        if a != b:
            diff.append(name)
    check("cli/mcp deliver identical rows", not diff,
          "differ on %s" % diff[:3])

    # brief only removes preamble: identical result rows, identical total. The supplementary
    # site section is not compared -- a smaller envelope legitimately leaves room for more of it,
    # and each page announces how many it showed.
    bd = []
    for i, (name, _d) in enumerate(names):
        if sorted(cli_def[i]["result_list"]) != sorted(cli_brief[i]["result_list"]):
            bd.append(name)
        if cli_def[i]["total"] != cli_brief[i]["total"]:
            bd.append(name + "/total")
    check("brief changes no result row and no total", not bd,
          "differ on %s" % bd[:3])

    # the supplementary section is announced exactly: shown= equals the site rows delivered
    bad_shown = [r["name"] for r in mcp_def + mcp_brief + cli_def + cli_brief
                 if not r["shown_ok"]]
    check("unresolved shown= matches rows delivered", not bad_shown,
          "bad on %s" % bad_shown[:3])

    # every row still names its kind/tier/via, either spelled out or via a declared shape
    bad_shape = [r["name"] for r in mcp_def + mcp_brief + cli_def + cli_brief
                 if not r["shape_ok"]]
    check("every row resolves to a declared shape", not bad_shape,
          "unresolvable on %s" % bad_shape[:3])

    # not found is fast and enveloped
    check("not-found enveloped and fast",
          notfound["envelope"] and notfound["said_not_found"]
          and not notfound["is_error"] and notfound["seconds"] < 0.050,
          "%.2f ms, %dB" % (notfound["seconds"] * 1000, notfound["bytes"]))

    # ambiguity is announced rather than silently answered
    if amb:
        check("ambiguity announced, not guessed",
              amb["announced"] and not amb["is_error"],
              "%s: %d holders, %.2f ms"
              % (amb["name"], amb["holders"], amb["seconds"] * 1000))
    else:
        check("ambiguity announced, not guessed", False, "no ambiguous name")

    # one listed tool keeps the ambient cost low
    check("one listed tool", listed == ["bloodcg_query"],
          "listed=%s tools/list=%dB" % (listed, tl_bytes))

    # self-edge pagination, the case where a naive dedup loses rows
    se = self_edge_name(args.index)
    if se:
        pg = paginate_cli(args.bin, args.index, "context", se, False)
        check("context self-edge delivers total (%s)" % se,
              pg["total"] is not None and int(pg["total"]) == pg["result_distinct"]
              and not pg["cycle"] and not pg["capped"],
              "total=%s distinct=%d pages=%d"
              % (pg["total"], pg["result_distinct"], pg["pages"]))
    else:
        check("context self-edge case present", False, "no self-edge found")

    ix = bx.open_index(args.index)
    degenerate = []
    for i in range(ix.n_syms):
        s = ix.sym(i)
        if s["name"].endswith("."):
            degenerate.append((os.path.basename(ix.file_path(s["file"])),
                               s["name"], s["kind_tag"]))
    n_syms = ix.n_syms
    ix.close()
    check("no namespace-only stored names", not degenerate,
          "%d degenerate of %d symbols, e.g. %s"
          % (len(degenerate), n_syms, degenerate[:3]))

    res["checks"] = checks

    # ---- summary ----
    def tot(rows, key):
        return sum(r[key] for r in rows)

    cli_page_secs = [s for r in cli_def + cli_brief for s in r["page_seconds"]]
    mcp_page_secs = [s for r in mcp_def + mcp_brief for s in r["page_seconds"]]
    cli_rss = [r["maxrss"] for r in cli_def + cli_brief]

    s = res["summary"] = {
        "cli_call_seconds": dist(cli_page_secs),
        "mcp_call_seconds": dist(mcp_page_secs),
        "cli_maxrss_bytes": dist(cli_rss),
        "mcp_server_rss_bytes": server_rss,
        "bloodcg_default_bytes": tot(cli_def, "bytes"),
        "bloodcg_brief_bytes": tot(cli_brief, "bytes"),
        "bloodcg_default_pages": tot(cli_def, "pages"),
        "bloodcg_brief_pages": tot(cli_brief, "pages"),
        "grep_bytes": sum(r["grep_bytes"] for r in tok_rows),
        "grep_ctx_bytes": sum(r["grep_ctx_bytes"] for r in tok_rows),
        "grep_open_bytes": sum(r["grep_open_bytes"] for r in tok_rows),
        "ambient_tools_list_bytes": tl_bytes,
    }
    for k in ("bloodcg_default", "bloodcg_brief", "grep", "grep_ctx",
              "grep_open", "ambient_tools_list"):
        s["tokens_" + k + "_dense"] = tok(s[k + "_bytes"], TOK_DENSE)
        s["tokens_" + k + "_loose"] = tok(s[k + "_bytes"], TOK_LOOSE)
    s["ratio_brief_vs_grep"] = (s["grep_bytes"] / s["bloodcg_brief_bytes"]
                                if s["bloodcg_brief_bytes"] else None)
    s["ratio_brief_vs_grep_ctx"] = (s["grep_ctx_bytes"] / s["bloodcg_brief_bytes"]
                                    if s["bloodcg_brief_bytes"] else None)
    s["ratio_brief_vs_grep_open"] = (s["grep_open_bytes"] / s["bloodcg_brief_bytes"]
                                     if s["bloodcg_brief_bytes"] else None)

    with open(args.out, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)

    # ---- report ----
    print()
    print("=" * 78)
    print("AGENT-SURFACE BENCHMARK  (complete answers, %d queries)" % len(names))
    print("=" * 78)
    print("index: %s" % args.index)
    print("budget: %d tokens, limit %d rows, cap %d B"
          % (BUDGET_TOKENS, ROW_LIMIT, CAP_BYTES))
    print("queries: %s" % ", ".join(n for n, _ in names))
    print()
    print("Complete delivery per query:")
    print("  %-26s %7s %7s %7s %7s %7s %7s"
          % ("name", "def B", "brief B", "pages", "grep B", "ctx B", "open B"))
    for r in tok_rows:
        print("  %-26s %7d %7d %7d %7d %7d %7d"
              % (r["name"], r["bloodcg_default_bytes"],
                 r["bloodcg_brief_bytes"], r["bloodcg_brief_pages"],
                 r["grep_bytes"], r["grep_ctx_bytes"], r["grep_open_bytes"]))
    print()
    print("Latency per call:")
    for label, d in (("CLI (incl. spawn)", s["cli_call_seconds"]),
                     ("MCP (warm)", s["mcp_call_seconds"])):
        if d:
            print("  %-18s min %.2f  median %.2f  max %.2f ms  (n=%d)"
                  % (label, d["min"] * 1000, d["median"] * 1000,
                     d["max"] * 1000, d["n"]))
    print()
    print("Resource use:")
    if s["cli_maxrss_bytes"]:
        d = s["cli_maxrss_bytes"]
        print("  CLI peak RSS       min %.1f  median %.1f  max %.1f MB  (n=%d)"
              % (d["min"] / 1048576.0, d["median"] / 1048576.0,
                 d["max"] / 1048576.0, d["n"]))
    if server_rss:
        print("  MCP server RSS     %.1f MB resident" % (server_rss / 1048576.0))
    print("  index on disk      %.1f MB"
          % (os.path.getsize(args.index) / 1048576.0))
    print()
    print("Tokens to answer all %d queries (complete answers):" % len(names))
    print("  %-34s %12d B  ~%9d tok @2.25  ~%9d tok @4.0"
          % ("bloodcg default", s["bloodcg_default_bytes"],
             s["tokens_bloodcg_default_dense"],
             s["tokens_bloodcg_default_loose"]))
    print("  %-34s %12d B  ~%9d tok @2.25  ~%9d tok @4.0"
          % ("bloodcg --brief", s["bloodcg_brief_bytes"],
             s["tokens_bloodcg_brief_dense"], s["tokens_bloodcg_brief_loose"]))
    print("  %-34s %12d B  ~%9d tok @2.25  ~%9d tok @4.0"
          % ("grep -rnw (pointer list)", s["grep_bytes"],
             s["tokens_grep_dense"], s["tokens_grep_loose"]))
    print("  %-34s %12d B  ~%9d tok @2.25  ~%9d tok @4.0"
          % ("grep -rnw -B3 -A3", s["grep_ctx_bytes"],
             s["tokens_grep_ctx_dense"], s["tokens_grep_ctx_loose"]))
    print("  %-34s %12d B  ~%9d tok @2.25  ~%9d tok @4.0"
          % ("read every file grep hit", s["grep_open_bytes"],
             s["tokens_grep_open_dense"], s["tokens_grep_open_loose"]))
    print("  %-34s %12d B  ~%9d tok @2.25  (once per session)"
          % ("MCP tools/list", s["ambient_tools_list_bytes"],
             s["tokens_ambient_tools_list_dense"]))
    if s["ratio_brief_vs_grep"]:
        print("  ratio brief vs grep: %.1fx bare, %.1fx with context, %.1fx reading files"
              % (s["ratio_brief_vs_grep"], s["ratio_brief_vs_grep_ctx"],
                 s["ratio_brief_vs_grep_open"]))
    print()
    print("Checks:")
    for c in checks:
        print("  %s  %-46s %s" % ("PASS" if c["ok"] else "FAIL",
                                  c["check"], c["detail"]))
    print()
    print("wrote %s" % args.out)


if __name__ == "__main__":
    main()
