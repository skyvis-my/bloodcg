# bloodcg — benchmark results site

Marketing-and-method page for **bloodcg**, a code-graph query tool for coding agents, built from one
session's measured benchmark results. Also carries the source, so the "Get started" instructions on the
page actually work. Served by GitHub Pages from `docs/` on the default branch.

- Live page: https://skyvis-my.github.io/bloodcg/
- Dataset the page cites: [`docs/data/results.json`](docs/data/results.json)
- Harness that produced it: [`bench/`](bench/)
- Agent skill: [`skills/bloodcg/SKILL.md`](skills/bloodcg/SKILL.md)

## Layout

```
docs/index.html             the page; single file, no JavaScript, no external assets
docs/data/results.json      every number on the page, machine-readable
src/*.blood                 the tool itself (Blood), so `blood build` works from a clone
package.blood, package.lock pinned manifests (deps from anomalyco/blood at a recorded commit)
skills/bloodcg/SKILL.md     instructions for a coding agent using bloodcg in its own repo
bench/task_bench.py         mixed agent workload, cost + scope + pointer verification
bench/recall_bench.py       recall against a parsed ground truth
bench/occs.js               TypeScript-API occurrence classifier
bench/agent_bench.py        CLI/MCP surface, latency, RSS, output-contract checks
bench/perf_bench.py         query + build performance vs codegraph
bench/bloodindex.py         binary index format reader
```

## Editing

The page hard-codes its tables and charts; `docs/data/results.json` is the reference copy. If you change
one, change the other.

Bar widths are percentages of an axis maximum stated in each chart's header (60×, 15%, 100%). Recompute
`width` whenever a value changes: `width = value / axis_max`. Each chart's `role="img"` aria-label must
carry the same values, since the checker reads `Axis: 0–N` from the markup next to it. Token figures are
derived as `bytes / 2.25`, not measured.

## What this page may not claim

Eight constraints are enforced in the page's own "What these numbers do not say" section, and they bind
any edit:

1. Edges are lexer-derived and name/FQN-matched, **not compiler-verified**. Never imply correctness the
   type-checker would give, and never claim bloodcg replaces `grep` for plain-text search.
2. A large Blood-language corpus exited 1 on pointer verification with an undiagnosed failure. **No
   measurement of any kind from that run may appear** — not index size, build time, bytes, rows, nor
   file or line counts. Refer to it only as an excluded, unverified run.
3. Three further corpora have unestablished provenance and are **withheld in full, not relabelled**.
   Do not reintroduce them by name, by opaque ID, or by aggregate, and never describe them as private —
   provenance is unestablished, which is a different claim.
4. Two corpora is a small sample that disagrees with itself (bloodcg beats codegraph 6.8× on zod and
   loses 2.2× on excalidraw). Never generalise to "TypeScript codebases".
5. No language model ran in any measurement. These are bytes-to-answer, not agent task outcomes. Never
   present a byte ratio as an end-to-end result.
6. Recall is measured against a *syntactic* ground truth from the TypeScript parser, not a type-checker.
   Say which, every time recall is quoted.
7. Every figure comes from one macOS arm64 machine in one session.
8. No invented testimonials, no customer logos, no claims beyond the tables, and no "up to *N*×"
   headline that hides the per-corpus range. Quotients of two published cells (the latency/RSS ratio
   columns) must be labelled as derived, not measured.

The two published corpora, `zod` and `excalidraw`, name public open-source projects, which is why their
numbers are publishable at all.

## Local preview

```sh
python3 -m http.server --directory docs
```

Or open `docs/index.html` directly — it fetches nothing, so `file://` works.

## Publishing

GitHub Pages, `docs/` on the default branch:

```sh
gh api -X POST repos/skyvis-my/bloodcg/pages -f 'source[branch]=main' -f 'source[path]=/docs'
```

## Open question

The repo has **no license file**. Upstream `anomalyco/blood` is MIT and every dependency here comes from
it, so MIT is the likely match, but licensing the project is its owner's decision and a published license
grant is hard to retract. Nothing here should add one unasked.
