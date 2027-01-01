# bloodcg — benchmark results site

Marketing-and-method page for **bloodcg**, a code-graph query tool for coding agents,
built from one session's measured benchmark results. Served by GitHub Pages from
`docs/` on the default branch.

- Live page: https://skyvis-my.github.io/bloodcg/
- Dataset the page cites: [`docs/data/results.json`](docs/data/results.json)
- Harness that produced it: [`bench/`](bench/)

## Layout

```
docs/index.html        the page; single file, no JavaScript, no external assets
docs/data/results.json every number on the page, machine-readable
bench/task_bench.py    mixed agent workload, cost + scope + pointer verification
bench/recall_bench.py  recall against a parsed ground truth
bench/occs.js          TypeScript-API occurrence classifier
bench/agent_bench.py   CLI/MCP surface, latency, RSS, output-contract checks
bench/perf_bench.py    query + build performance vs codegraph
bench/bloodindex.py    binary index format reader
```

## Editing

The page hard-codes its tables and charts; `docs/data/results.json` is the reference
copy. If you change one, change the other.

Bar widths are percentages of an axis maximum stated in each chart's header
(80×, 25%, 100%). Recompute `width` whenever a value changes: `width = value / axis_max`.
Token figures are derived as `bytes / 2.25`, not measured.

## What this page may not claim

Six constraints are enforced in the page's own "What these numbers do not say"
section, and they bind any edit:

1. Edges are lexer-derived and name/FQN-matched, **not compiler-verified**. Never imply
   correctness the type-checker would give, and never claim bloodcg replaces `grep` for
   plain-text search.
2. A large Blood-language corpus exited 1 on pointer
   verification with an undiagnosed failure. **No measurement of any kind from that run may
   appear** — not index size, build time, bytes, rows, nor file or line counts. Refer to it only
   as an excluded, unverified run.
3. Recall is measured against a *syntactic* ground truth from the TypeScript parser, not
   a type-checker. Say which, every time recall is quoted.
4. Every figure comes from one macOS arm64 machine in one session.
5. `cf-saas`, `edgecms` and `edgecms-saas` have unestablished provenance — describe them
   generically, never by organisation, remote or URL, and do not publish their raw
   per-seed output.
6. No invented testimonials, no customer logos, no claims beyond the tables, and no
   "up to *N*×" headline that hides the per-corpus range.

## Local preview

```sh
python3 -m http.server --directory docs
```

Or open `docs/index.html` directly — it fetches nothing, so `file://` works.

## Publishing

GitHub Pages, `docs/` on the default branch:

```sh
gh api -X POST repos/skyvis-my/bloodcg/pages -f 'source[branch]=main' -f 'source[path]=docs'
```
