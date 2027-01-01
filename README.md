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
docs/                       the published page, copied verbatim from site/target/site-dist
site/app/*.blood            the five animated islands, compiled into one page.wasm
site/builder/*.blood        the static DOM, generated from docs/data/results.json
site/styles.css             the page's stylesheet
site/build.sh               the whole build (pins blood-web @ 3f1b259, toolchain 0.0.29)
site/verify.mjs             headless-Chrome proof: islands resume, poses settle, no overflow, no stray fetches
tools/check_site.py         static checker: claim scope, dataset cross-check, forbidden tokens, module size
tools/text_diff.py          prose word counts, so the page does not drift back into an essay
NOTICE.md                   third-party notices for the two upstream MIT projects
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

Nothing in `docs/` is hand-written — it is the build output, published as it lands. Edit `site/` instead:

```sh
cd site && ./build.sh                     # -> site/target/site-dist/
python3 -I ../tools/check_site.py --page target/site-dist/index.html   # static proof
bun verify.mjs                            # headless Chrome: 3 widths × 2 motions
rsync -a --delete target/site-dist/ ../docs/
```

Every number originates in `docs/data/results.json`, which the builder reads twice over: once for the
static tables and once to seed the islands, so an island cannot be handed a figure the page does not also
print. If you change a figure, change only the JSON and rebuild.

Two rules the build enforces structurally rather than by review: every claim atom carries its `%` scope
marker next to its number, and each exhibit animates one clamped pose so a drawn rail equals value ÷ axis.
Bar widths, dot counts and revealed digits all derive from that pose — there is no hand-set width to get
wrong.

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

Served, not `file://`: the islands fetch `page.wasm` and `data/results.json`. With JavaScript or wasm
unavailable, the page still reads complete — every island is server-rendered with its final figures and
the animation only replays them.

## Publishing

GitHub Pages builds from `docs/` on the default branch, so a merge to `main` is what publishes:

```sh
gh api repos/skyvis-my/bloodcg/pages    # status: built, source main:/docs
```

## Open question

The repo has **no license file**. Upstream `anomalyco/blood` is MIT and every dependency here comes from
it, so MIT is the likely match, but licensing the project is its owner's decision and a published license
grant is hard to retract. Nothing here should add one unasked.
