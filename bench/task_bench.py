"""Task-driven agent workload: multi-step chains, not independent queries.

`agent_bench.py` and `perf_bench.py` both measure one question shape -- a complete
`callers` answer for a fixed list of names. An agent does not ask one question. It
asks a chain, where step N+1 is chosen from the answer to step N, and it has to read
source before it can act on what it learned.

Two things this adds:

  * chains -- locate, impact, trace, neighbourhood, rename-safety and a deliberate
    miss, each a sequence of calls whose later steps depend on earlier answers.
  * a read model -- bloodcg returns pointers and never text, so its response is only
    half the cost. Every task also charges the bytes an agent must read from disk to
    act: the exact span for a definition, three lines either side of a call site.
    Two grep agents are charged for the same questions. The *sharp* one runs
    `grep -rnw` and then `sed`s three lines either side of each hit, merging
    overlapping windows, which is the best a grep agent can do and reads no more
    source than bloodcg implies. The *whole-file* one uses `grep -B3 -A3` and opens
    files when it has no span, which is what most agents actually do.

Seeds come from the corpus text, not from any index: declared names ranked by how
often the identifier occurs in the source. That keeps the workload independent of
the tool under test -- a name bloodcg happens to index well gets no advantage, and a
name it cannot see is a real result rather than a filtered one.

Nothing under `src/`, `package.blood` or `vendor/` is written; corpora are read only.
"""

import argparse
import collections
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from perf_bench import Rpc  # noqa: E402

BUDGET_TOKENS = 1024
ROW_LIMIT = 500
MAX_PAGES = 400
TOK_DENSE = 2.25
TOK_LOOSE = 4.0

SRC_GLOBS = ["*.ts", "*.tsx", "*.js", "*.jsx", "*.mjs", "*.cjs", "*.blood"]

DECL_RES = [
    ("callable", re.compile(r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+"
                            r"([A-Za-z_$][A-Za-z0-9_$]*)", re.M)),
    ("callable", re.compile(r"^(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+"
                            r"([A-Za-z_$][A-Za-z0-9_$]*)", re.M)),
    ("type", re.compile(r"^(?:export\s+)?(?:declare\s+)?interface\s+"
                        r"([A-Za-z_$][A-Za-z0-9_$]*)", re.M)),
    ("type", re.compile(r"^(?:export\s+)?(?:declare\s+)?type\s+"
                        r"([A-Za-z_$][A-Za-z0-9_$]*)\s*[=<]", re.M)),
    ("type", re.compile(r"^(?:export\s+)?(?:declare\s+)?enum\s+"
                        r"([A-Za-z_$][A-Za-z0-9_$]*)", re.M)),
    ("value", re.compile(r"^(?:export\s+)?(?:declare\s+)?const\s+"
                         r"([A-Za-z_$][A-Za-z0-9_$]*)\s*[:=]", re.M)),
]

# Blood spells its declarations differently, and applying the JS shapes to a Blood file
# finds almost nothing. These are kept apart so neither corpus is seeded with the other's
# grammar.
BLOOD_DECL_RES = [
    ("callable", re.compile(r"^(?:pub\s+)?(?:priv\s+)?fn\s+"
                            r"([A-Za-z_][A-Za-z0-9_]*)", re.M)),
    ("type", re.compile(r"^(?:pub\s+)?(?:linear\s+)?(?:struct|enum|trait|impl)\s+"
                        r"([A-Za-z_][A-Za-z0-9_]*)", re.M)),
    ("value", re.compile(r"^(?:pub\s+)?(?:const|let)\s+"
                         r"([A-Za-z_][A-Za-z0-9_]*)\s*[:=]", re.M)),
]
IDENT_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
KEYWORDS = {
    "this", "self", "true", "false", "null", "undefined", "void", "return", "const",
    "let", "var", "function", "class", "interface", "type", "enum", "import",
    "export", "default", "async", "await", "new", "typeof", "instanceof", "for",
    "while", "switch", "case", "break", "continue", "throw", "try", "catch",
    "finally", "extends", "implements", "public", "private", "protected", "static",
    "readonly", "string", "number", "boolean", "object", "any", "unknown", "never",
    "from", "as", "in", "of", "if", "else", "do", "with", "yield", "super",
}

LEGEND_RE = re.compile(r"^f(\d+)=(.*)$", re.M)
DIR_RE = re.compile(r"^d=(.*)$", re.M)
CURSOR_RE = re.compile(r"(?:^|\s)cursor=(\S+)")
TOTAL_RE = re.compile(r"(?:^|\s)total=(\d+)")
SYM_RE = re.compile(r"^sym \S+ (\S+)\s+f(\d+):(\d+)\.\.(\d+)")
# `from=` carries the reference site, optionally behind the enclosing symbol's name;
# `to=` is the target's declaration span and is never a site.
EDGE_SITE_RE = re.compile(r"(?:from|at)=(?:[^\s@]*@)?f(\d+):(\d+)")

EDGE_NAME_RE = re.compile(r"(?:from|to)=([A-Za-z_$][A-Za-z0-9_$]*)@f(\d+):(\d+)\.\.(\d+)")
SHAPE_RE = re.compile(r"^row_prefix(\d*)=(.*)$", re.M)
TAG_RE = re.compile(r"^p(\d+) ")

# A site offset is the start of the statement that references the symbol, not the
# identifier itself, so verification looks this far ahead for the name.
SITE_WINDOW = 256


# ---------------------------------------------------------------------------
# seeds, from the corpus text alone
# ---------------------------------------------------------------------------

def source_files(corpus):
    out = []
    for root, dirs, files in os.walk(corpus):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules")]
        for f in files:
            if any(f.endswith(g[1:]) for g in SRC_GLOBS):
                out.append(os.path.join(root, f))
    return sorted(out)


def pick_seeds(corpus, n):
    """Module-scope declared names, ranked by how often the identifier occurs.

    Declarations must start at column 0, which in JS/TS means module scope rather than
    a local, a parameter or an object property. A name must also carry some shape --
    an uppercase letter, an underscore, or eight or more characters -- because an agent
    asks about `subscriptionRow`, not about `data`. Generic words are what make a grep
    baseline meaningless: `grep -rnw data` matches a third of the repository and no
    agent would run it.
    """
    files = source_files(corpus)
    declared = collections.Counter()
    kind_of = {}
    freq = collections.Counter()
    for fp in files:
        try:
            with open(fp, "r", encoding="utf-8", errors="replace") as fh:
                txt = fh.read()
        except OSError:
            continue
        for kind, rx in (BLOOD_DECL_RES if fp.endswith(".blood") else DECL_RES):
            for m in rx.finditer(txt):
                nm = m.group(1)
                if len(nm) >= 4 and nm not in KEYWORDS:
                    declared[nm] += 1
                    kind_of.setdefault(nm, kind)
        for m in IDENT_RE.finditer(txt):
            freq[m.group(0)] += 1

    def shaped(nm):
        return (any(c.isupper() for c in nm) or "_" in nm or len(nm) >= 8)

    ranked = sorted((k for k in declared if shaped(k)),
                    key=lambda k: (-freq.get(k, 0), k))
    return [(nm, freq.get(nm, 0), declared[nm], kind_of.get(nm, "?"))
            for nm in ranked[:n]]


# ---------------------------------------------------------------------------
# response parsing
# ---------------------------------------------------------------------------

def resolve(v, pre, corpus):
    """Turn a legend entry into a path on disk.

    bloodcg stores paths relative to the root it was given, which may itself be
    relative to the working directory, so a legend entry can already carry the root.
    Joining blindly with the corpus root doubles it.
    """
    if v.startswith("/"):
        return v
    cands = []
    if pre:
        cands.append(pre + v)
    cands.append(os.path.join(corpus, v))
    cands.append(v)
    cands.append(os.path.join(os.path.dirname(corpus.rstrip("/")), v))
    for c in cands:
        if os.path.exists(c):
            return c
    return cands[0]


def parse_page(text, corpus, focus=""):
    """Resolve one page into names, site offsets and symbol spans on disk."""
    head, _, body = text.partition("\n---\n")
    pre = ""
    m = DIR_RE.search(head)
    if m:
        pre = m.group(1)
    legend = {}
    for k, v in LEGEND_RE.findall(head):
        legend[k] = resolve(v, pre, corpus)
    names, sites, spans = [], [], []
    checks = []
    for ln in body.splitlines():
        ln = TAG_RE.sub("", ln)
        sm = SYM_RE.match(ln)
        if sm:
            p = legend.get(sm.group(2))
            if p:
                spans.append((p, int(sm.group(3)), int(sm.group(4))))
                names.append(sm.group(1))
                checks.append(("span", p, int(sm.group(3)), int(sm.group(4)),
                               (sm.group(1),)))
            continue
        row_names = tuple(nm for nm, _k, _s, _e in EDGE_NAME_RE.findall(ln))
        for k, off in EDGE_SITE_RE.findall(ln):
            p = legend.get(k)
            if p:
                sites.append((p, int(off)))
                # a site offset is the statement that references the focus, so the
                # focus name is what has to be there when the row names only its source
                checks.append(("site", p, int(off), int(off) + SITE_WINDOW,
                               row_names or (focus,)))
        for nm, k, s, e in EDGE_NAME_RE.findall(ln):
            p = legend.get(k)
            if p:
                spans.append((p, int(s), int(e)))
                names.append(nm)
                checks.append(("span", p, int(s), int(e), (nm,)))
    cur = CURSOR_RE.search(head)
    tot = TOTAL_RE.search(head)
    return {
        "names": names, "sites": sites, "spans": spans, "checks": checks,
        "cursor": cur.group(1) if cur else None,
        "total": int(tot.group(1)) if tot else None,
    }


def window_bytes(path, off, before=3, after=3):
    """Bytes an agent reads to see a call site: three lines either side."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return 0
    if off > len(data):
        return 0
    lo = data.rfind(b"\n", 0, max(0, off))
    for _ in range(before):
        if lo <= 0:
            lo = 0
            break
        lo = data.rfind(b"\n", 0, lo)
    lo = 0 if lo < 0 else lo + 1
    hi = data.find(b"\n", off)
    if hi < 0:
        hi = len(data)
    for _ in range(after):
        nxt = data.find(b"\n", hi + 1)
        if nxt < 0:
            hi = len(data)
            break
        hi = nxt
    return max(0, hi - lo)


def span_bytes(path, start, end):
    try:
        with open(path, "rb") as fh:
            fh.seek(start)
            return len(fh.read(max(0, end - start)))
    except OSError:
        return 0


def file_bytes(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def grep_hits(out):
    """(path, line) for every hit in `grep -rn` output."""
    hits = []
    for ln in out.splitlines():
        p, _, rest = ln.partition(":")
        num, _, _ = rest.partition(":")
        if num.isdigit():
            hits.append((p, int(num)))
    return hits


def window_lines_bytes(hits, before=3, after=3):
    """Bytes a sharp grep agent reads: three lines either side of each hit.

    Windows that overlap or touch are merged, so no byte is charged twice. This is
    the same read discipline bloodcg's offsets allow, applied to grep line numbers.
    """
    by = collections.defaultdict(list)
    for p, n in hits:
        by[p].append(n)
    total = 0
    for p, nums in by.items():
        try:
            with open(p, "rb") as fh:
                lines = fh.read().split(b"\n")
        except OSError:
            continue
        nums.sort()
        spans = []
        for n in nums:
            lo, hi = max(1, n - before), n + after
            if spans and lo <= spans[-1][1] + 1:
                spans[-1][1] = max(spans[-1][1], hi)
            else:
                spans.append([lo, hi])
        for lo, hi in spans:
            for l in lines[lo - 1:hi]:
                total += len(l) + 1
    return total


def sharp_grep(corpus, name, first_only=False):
    """The strongest grep agent: bare `grep -rnw`, then `sed` a window per hit.

    `first_only` mirrors bloodcg reading a single definition span, so the two
    models are charged for the same amount of source. Returns (bytes, hits), where
    hits is the full match count for the scope comparison.
    """
    out = grep(corpus, name)
    hits = grep_hits(out)
    n = len(hits)
    if first_only:
        hits = hits[:1]
    return len(out.encode("latin-1", "replace")) + window_lines_bytes(hits), n


# ---------------------------------------------------------------------------
# bloodcg over MCP
# ---------------------------------------------------------------------------

class Bloodcg(object):
    def __init__(self, binary, index, corpus, verify=True):
        self.corpus = corpus
        self.verify = verify
        self.rpc = Rpc([binary, "mcp", "--index", index])
        self.rpc.call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {"roots": {"listChanged": False}},
            "clientInfo": {"name": "task-bench", "version": "1"}})
        self.rpc.send({"jsonrpc": "2.0",
                       "method": "notifications/initialized"})
        self.calls = 0
        self.seconds = 0.0
        self.spans_checked = 0
        self.spans_ok = 0
        self.sites_checked = 0
        self.sites_ok = 0
        self.failures = []
        self._files = {}

    def _read(self, path, start, end):
        if path not in self._files:
            try:
                with open(path, "rb") as fh:
                    self._files[path] = fh.read()
            except OSError:
                self._files[path] = b""
        return self._files[path][start:end]

    def _check(self, checks):
        for kind, path, start, end, names in checks:
            if not names:
                continue
            data = self._read(path, start, end)
            # bloodcg stores qualified names (`std.Option`) while the source spells
            # the simple one, so the last segment is what has to be present
            hit = any(n.rsplit(".", 1)[-1].encode("latin-1", "replace") in data
                      for n in names if n)
            if kind == "span":
                self.spans_checked += 1
                self.spans_ok += 1 if hit else 0
            else:
                self.sites_checked += 1
                self.sites_ok += 1 if hit else 0
            if not hit and len(self.failures) < 8:
                self.failures.append((kind, path, start, end, names))

    def ask(self, op, name, kinds=None, brief=False):
        """One logical question, paginated to exhaustion."""
        pages, nbytes, rows = 0, 0, 0
        names, sites, spans = [], [], []
        cur, seen, total = "", set(), None
        t0 = time.perf_counter()
        while pages < MAX_PAGES:
            args = {"op": op, "name": name, "budget_tokens": BUDGET_TOKENS,
                    "limit": ROW_LIMIT, "brief": brief}
            if kinds:
                args["kinds"] = kinds
            if cur:
                args["cursor"] = cur
            resp = self.rpc.call("tools/call",
                                 {"name": "bloodcg_query", "arguments": args})
            self.calls += 1
            text = self.rpc.text_of(resp)
            nbytes += len(text.encode("latin-1", "replace"))
            pg = parse_page(text, self.corpus, name)
            pages += 1
            names.extend(pg["names"])
            sites.extend(pg["sites"])
            spans.extend(pg["spans"])
            if self.verify:
                self._check(pg["checks"])
            if total is None:
                total = pg["total"]
            if not pg["cursor"] or pg["cursor"] in seen:
                break
            seen.add(pg["cursor"])
            cur = pg["cursor"]
        self.seconds += time.perf_counter() - t0
        return {"pages": pages, "bytes": nbytes, "total": total,
                "names": names, "sites": sites, "spans": spans}

    def rss(self):
        return self.rpc.rss()

    def close(self):
        self.rpc.close()


# ---------------------------------------------------------------------------
# the grep agent
# ---------------------------------------------------------------------------

def grep(corpus, name, ctx=False):
    argv = ["grep", "-rnw"]
    if ctx:
        argv += ["-B3", "-A3"]
    for g in SRC_GLOBS:
        argv += ["--include=" + g]
    argv += ["--exclude-dir=node_modules", "--exclude-dir=.git", name, corpus]
    r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return r.stdout.decode("latin-1", "replace")


def grep_hit_files(out, corpus, k):
    seen, out_files = [], []
    for ln in out.splitlines():
        fp = ln.split(":", 1)[0]
        if fp and fp not in seen:
            seen.append(fp)
            out_files.append(fp)
        if len(out_files) >= k:
            break
    return out_files


# ---------------------------------------------------------------------------
# codegraph
# ---------------------------------------------------------------------------

class Codegraph(object):
    def __init__(self, corpus):
        self.corpus = corpus
        if not os.path.isdir(os.path.join(corpus, ".codegraph")):
            subprocess.run(["codegraph", "init", "-y", corpus], cwd="/tmp",
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.rpc = Rpc(["codegraph", "serve", "--mcp", "--no-watch", "-p", corpus],
                       cwd="/tmp")
        self.rpc.call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {"roots": {"listChanged": False}},
            "clientInfo": {"name": "task-bench", "version": "1"}})
        self.rpc.send({"jsonrpc": "2.0",
                       "method": "notifications/initialized"})
        tl = self.rpc.call("tools/list")
        tools = tl["result"].get("tools", []) if tl and "result" in tl else []
        self.tool = tools[0]["name"] if tools else None
        self.calls = 0
        self.seconds = 0.0

    def explore(self, name):
        """One `codegraph_explore` call. It returns verbatim source, so its bytes
        already include what bloodcg charges separately as reads."""
        t0 = time.perf_counter()
        resp = self.rpc.call("tools/call", {
            "name": self.tool,
            "arguments": {"query": name, "projectPath": self.corpus}})
        self.calls += 1
        self.seconds += time.perf_counter() - t0
        return self.rpc.text_of(resp)

    def mentions(self, text, focus):
        """How many times an answer names the focus.

        codegraph answers with no row count and no completeness signal, so bytes
        alone cannot say whether a smaller answer is a cheaper one or a narrower
        one. Counting the name is the only scope measure its output supports.
        """
        return len(re.findall(r"\b%s\b" % re.escape(focus), text))

    def cli(self, op, name):
        argv = ["codegraph", op, "-j", "-p", self.corpus, name]
        r = subprocess.run(argv, stdout=subprocess.PIPE, cwd="/tmp",
                           stderr=subprocess.DEVNULL)
        return r.stdout.decode("latin-1", "replace")

    def rss(self):
        return self.rpc.rss()

    def close(self):
        self.rpc.close()


# ---------------------------------------------------------------------------
# tasks
# ---------------------------------------------------------------------------

def dedupe(seq):
    seen, out = set(), []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def cg_ask(cg, query, focus):
    """(bytes, mentions) for one codegraph explore, or zeros without codegraph."""
    if not cg:
        return 0, 0
    text = cg.explore(query)
    return len(text.encode("latin-1", "replace")), cg.mentions(text, focus)


def run_tasks(bg, cg, corpus, seeds):
    """Every task returns bloodcg and grep costs for the same question."""
    tasks = []
    for seed, freq, decl, kind in seeds:
        # Both sharp-grep variants are the same search, so pay for it once per seed.
        sharp_all, hits = sharp_grep(corpus, seed)
        sharp_one, _ = sharp_grep(corpus, seed, first_only=True)

        # ---- locate: find, then read the definition ------------------------
        r = bg.ask("find", seed)
        spans = dedupe(r["spans"])
        bg_read = sum(span_bytes(p, s, e) for p, s, e in spans[:1])
        g = grep(corpus, seed)
        gfiles = grep_hit_files(g, corpus, 1)
        cg_b, cg_h = cg_ask(cg, seed, seed)
        tasks.append({
            "task": "locate", "seed": seed, "freq": freq, "kind": kind,
            "bg_calls": r["pages"], "bg_bytes": r["bytes"],
            "bg_read": bg_read, "bg_rows": r["total"] or 0,
            "grep_bytes": len(g.encode("latin-1", "replace")),
            "grep_read": sum(file_bytes(f) for f in gfiles),
            "sharp": sharp_one, "hits": hits,
            "cg_bytes": cg_b, "cg_hits": cg_h,
        })

        # ---- impact: call edges only, which is bloodcg's default scope ------
        r = bg.ask("callers", seed)
        sites = dedupe(r["sites"])
        g = grep(corpus, seed, ctx=True)
        cg_b, cg_h = cg_ask(cg, "callers of " + seed, seed)
        tasks.append({
            "task": "impact", "seed": seed, "freq": freq, "kind": kind,
            "bg_calls": r["pages"], "bg_bytes": r["bytes"],
            "bg_read": sum(window_bytes(p, o) for p, o in sites),
            "bg_rows": r["total"] or 0,
            "grep_bytes": len(g.encode("latin-1", "replace")), "grep_read": 0,
            "sharp": sharp_all, "hits": hits,
            "cg_bytes": cg_b, "cg_hits": cg_h,
        })

        # ---- refs: every reference of every kind, the scope grep answers ----
        r = bg.ask("callers", seed, kinds="all")
        sites = dedupe(r["sites"])
        g = grep(corpus, seed)
        cg_b, cg_h = cg_ask(cg, "references to " + seed, seed)
        tasks.append({
            "task": "refs", "seed": seed, "freq": freq, "kind": kind,
            "bg_calls": r["pages"], "bg_bytes": r["bytes"],
            "bg_read": sum(window_bytes(p, o) for p, o in sites),
            "bg_rows": r["total"] or 0,
            "grep_bytes": len(g.encode("latin-1", "replace")), "grep_read": 0,
            "sharp": sharp_all, "hits": hits,
            "cg_bytes": cg_b, "cg_hits": cg_h,
        })

        # ---- trace: follow the call chain three hops ------------------------
        # The grep agent is handed bloodcg's own hop names, so it pays only for
        # finding and reading them, never for working out what the callees are.
        hop, calls, nbytes, read, hops, chain = seed, 0, 0, 0, 0, []
        for _ in range(3):
            r = bg.ask("callees", hop)
            calls += r["pages"]
            nbytes += r["bytes"]
            spans = dedupe(r["spans"])
            if not spans:
                break
            read += span_bytes(*spans[0])
            nxt = r["names"][0] if r["names"] else None
            if not nxt or nxt == hop:
                break
            chain.append(nxt)
            hop = nxt
            hops += 1
        gbytes, gread, gsharp, ghits = 0, 0, 0, 0
        for nm in [seed] + chain:
            g = grep(corpus, nm)
            gbytes += len(g.encode("latin-1", "replace"))
            fs = grep_hit_files(g, corpus, 1)
            if fs:
                gread += file_bytes(fs[0])
            sb, sh = sharp_grep(corpus, nm, first_only=True)
            gsharp += sb
            ghits += sh
        cg_b, cg_h = cg_ask(cg, "callees of " + seed, seed)
        tasks.append({
            "task": "trace", "seed": seed, "freq": freq, "kind": kind,
            "bg_calls": calls, "bg_bytes": nbytes, "bg_read": read,
            "bg_rows": hops, "grep_bytes": gbytes, "grep_read": gread,
            "sharp": gsharp, "hits": ghits,
            "cg_bytes": cg_b, "cg_hits": cg_h,
        })

        # ---- neighbourhood: both directions in one answer --------------------
        r = bg.ask("context", seed)
        sites = dedupe(r["sites"])
        g = grep(corpus, seed, ctx=True)
        cg_b, cg_h = cg_ask(cg, seed, seed)
        tasks.append({
            "task": "neighbourhood", "seed": seed, "freq": freq, "kind": kind,
            "bg_calls": r["pages"], "bg_bytes": r["bytes"],
            "bg_read": sum(window_bytes(p, o) for p, o in sites),
            "bg_rows": r["total"] or 0,
            "grep_bytes": len(g.encode("latin-1", "replace")), "grep_read": 0,
            "sharp": sharp_all, "hits": hits,
            "cg_bytes": cg_b, "cg_hits": cg_h,
        })

        # ---- miss: a name that is not there ---------------------------------
        bad = seed + "Zq"
        r = bg.ask("find", bad)
        g = grep(corpus, bad)
        cg_b, cg_h = cg_ask(cg, bad, bad)
        tasks.append({
            "task": "miss", "seed": bad, "freq": 0, "kind": kind,
            "bg_calls": r["pages"], "bg_bytes": r["bytes"], "bg_read": 0,
            "bg_rows": r["total"] or 0,
            "grep_bytes": len(g.encode("latin-1", "replace")), "grep_read": 0,
            "sharp": len(g.encode("latin-1", "replace")), "hits": 0,
            "cg_bytes": cg_b, "cg_hits": cg_h,
        })
    return tasks


def summarise(tasks, label):
    by = collections.OrderedDict()
    for t in tasks:
        by.setdefault(t["task"], []).append(t)
    print("  %-14s %6s %9s %9s %9s %10s %10s %10s %9s" %
          ("task", "calls", "bg resp", "bg read", "bg total",
           "sharp grep", "grep+file", "cg expl", ""))
    for k, rows in by.items():
        resp = sum(r["bg_bytes"] for r in rows)
        read = sum(r["bg_read"] for r in rows)
        gout = sum(r["grep_bytes"] for r in rows)
        gread = sum(r["grep_read"] for r in rows)
        cgout = sum(r["cg_bytes"] for r in rows)
        sharp = sum(r["sharp"] for r in rows)
        print("  %-14s %6d %9d %9d %9d %10d %10d %10d" %
              (k, sum(r["bg_calls"] for r in rows), resp, read, resp + read,
               sharp, gout + gread, cgout))
    tot_bg = sum(r["bg_bytes"] + r["bg_read"] for r in tasks)
    tot_grep = sum(r["grep_bytes"] + r["grep_read"] for r in tasks)
    tot_sharp = sum(r["sharp"] for r in tasks)
    tot_cg = sum(r["cg_bytes"] for r in tasks)
    print("  %-14s %6s %9d %9d %9d %10d %10d %10d" %
          ("TOTAL", "", sum(r["bg_bytes"] for r in tasks),
           sum(r["bg_read"] for r in tasks), tot_bg, tot_sharp, tot_grep, tot_cg))
    print()

    kinds = collections.OrderedDict()
    for t in tasks:
        kinds.setdefault(t["kind"], []).append(t)
    print("  by seed kind:")
    for k, rows in kinds.items():
        b = sum(r["bg_bytes"] + r["bg_read"] for r in rows)
        g = sum(r["grep_bytes"] + r["grep_read"] for r in rows)
        c = sum(r["cg_bytes"] for r in rows)
        print("    %-9s %2d tasks  bloodcg %8d B   grep %9d B   codegraph %8d B"
              % (k, len(rows), b, g, c))

    loc = [t for t in tasks if t["task"] == "locate"]
    hit = sum(1 for t in loc if t["bg_rows"])
    print()
    print("  coverage: bloodcg resolved %d of %d seeds (%s)"
          % (hit, len(loc), ", ".join(t["seed"] for t in loc if not t["bg_rows"])
             or "none missed"))
    refs = [t for t in tasks if t["task"] == "refs"]
    rows = sum(t["bg_rows"] for t in refs)
    hits = sum(t["hits"] for t in refs)
    print("  scope: full-scope refs answered with %d bloodcg rows against %d "
          "grep hits (%.0f%%)" % (rows, hits, 100.0 * rows / max(1, hits)))
    cg_mentions = sum(t["cg_hits"] for t in refs)
    print("  scope: codegraph's refs answer names the focus %d times against the "
          "same %d grep hits (%.0f%%)"
          % (cg_mentions, hits, 100.0 * cg_mentions / max(1, hits)))
    print("  %s: bloodcg %d B (%.0f tok @2.25) vs sharp grep %d B (%.0f tok)"
          % (label, tot_bg, tot_bg / TOK_DENSE, tot_sharp,
             tot_sharp / TOK_DENSE))
    if tot_bg:
        print("  ratio sharp-grep/bloodcg = %.1fx   "
              "grep+whole-file/bloodcg = %.1fx"
              % (tot_sharp / float(tot_bg), tot_grep / float(tot_bg)))
    if tot_cg:
        print("  codegraph explore (source included) = %d B, %.1fx bloodcg's "
              "response+read" % (tot_cg, tot_cg / float(tot_bg)))
    return {"bloodcg_total": tot_bg, "grep_total": tot_grep,
            "sharp_total": tot_sharp,
            "codegraph_total": tot_cg,
            "bloodcg_response": sum(r["bg_bytes"] for r in tasks),
            "bloodcg_read": sum(r["bg_read"] for r in tasks),
            "calls": sum(r["bg_calls"] for r in tasks),
            "refs_rows": rows, "refs_hits": hits,
            "codegraph_refs_mentions": cg_mentions,
            "seeds_resolved": hit, "seed_count": len(loc)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--cg-corpus")
    ap.add_argument("--seeds", type=int, default=8)
    ap.add_argument("--out", default="/tmp/task-bench.json")
    args = ap.parse_args()

    seeds = pick_seeds(args.corpus, args.seeds)
    print("corpus:  %s" % args.corpus)
    print("seeds (%d, from corpus text, ranked by identifier frequency):"
          % len(seeds))
    for nm, freq, decl, kind in seeds:
        print("  %-32s %-9s occurrences=%-6d declarations=%d"
              % (nm, kind, freq, decl))

    bg = Bloodcg(args.bin, args.index, args.corpus)
    cg = Codegraph(args.cg_corpus) if args.cg_corpus else None
    t0 = time.perf_counter()
    tasks = run_tasks(bg, cg, args.corpus, seeds)
    wall = time.perf_counter() - t0

    print()
    print("=" * 78)
    print("TASK WORKLOAD  %s" % os.path.basename(args.corpus.rstrip("/")))
    print("=" * 78)
    res = summarise(tasks, "all tasks")
    print()
    print("  bloodcg MCP: %d calls, %.2f s in-call (%.2f ms/call), server RSS "
          "%.1f MB" % (bg.calls, bg.seconds,
                       1000.0 * bg.seconds / max(1, bg.calls),
                       (bg.rss() or 0) / 1048576.0))
    if cg:
        print("  codegraph MCP: %d calls, %.2f s in-call (%.2f ms/call), server "
              "RSS %.1f MB" % (cg.calls, cg.seconds,
                               1000.0 * cg.seconds / max(1, cg.calls),
                               (cg.rss() or 0) / 1048576.0))
    print("  pointer verification: spans %d/%d contain their symbol, sites "
          "%d/%d reference it within %d B"
          % (bg.spans_ok, bg.spans_checked, bg.sites_ok, bg.sites_checked,
             SITE_WINDOW))
    for kind, path, start, end, names in bg.failures:
        print("    MISS %s %s:%d..%d names=%s" % (kind, path, start, end, names))
    print("  wall %.2f s" % wall)

    res["tasks"] = tasks
    res["seeds"] = [{"name": n, "freq": f, "decl": d, "kind": k}
                    for n, f, d, k in seeds]
    res["bloodcg_calls"] = bg.calls
    res["bloodcg_seconds"] = bg.seconds
    res["bloodcg_rss"] = bg.rss()
    res["spans_checked"] = bg.spans_checked
    res["spans_ok"] = bg.spans_ok
    res["sites_checked"] = bg.sites_checked
    res["sites_ok"] = bg.sites_ok
    if cg:
        res["codegraph_calls"] = cg.calls
        res["codegraph_seconds"] = cg.seconds
        res["codegraph_rss"] = cg.rss()
    with open(args.out, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    print("wrote %s" % args.out)
    bg.close()
    if cg:
        cg.close()
    # a pointer that does not resolve is a failed run, not a footnote
    if bg.spans_ok != bg.spans_checked or bg.sites_ok != bg.sites_checked:
        print("FAILED: pointer verification")
        sys.exit(1)


if __name__ == "__main__":
    main()
