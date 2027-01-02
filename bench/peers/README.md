# BloodCG peer benchmark · 2 January 2027

## Latest five-run comparison

Current results.json reports 6.62 ms for BloodCG and 246.50 ms for CodeGraph 1.6.0 on the 100-file fixture. Both recovered 192/192 caller pairs with zero extras. The nine module tools each matched 192/192 imports. These construction timings exclude dispatch analysis and query time. See ../dispatch/peer.json for the separate dynamic caller comparison.

## Historical rerun after resolver and module graph changes

BloodCG recovered all 192 function pairs and all 192 import pairs for both absolute and dot roots. No extra pairs. CodeGraph returned the same function pairs. The new absolute-root index is 37,406 bytes, up from 28,002 bytes. It includes the recovered calls and bindings plus a sealed MOD1 module section. The five build times were 7.07, 7.42, 11.15, 7.32 and 9.48 ms. The two runs were separate and do not establish a speedup.

| Tool | Median ms | Measured result |
|---|---:|---|
| BloodCG | 7.42 | 192 calls, 192 imports |
| CodeGraph | 296.26 | 192 calls |
| @vercel/nft | 74.67 | 192 imports |
| dependency-cruiser | 240.59 | 192 imports |
| dependency-tree | 213.97 | 192 imports |
| dpdm | 94.55 | 192 imports |
| esbuild | 54.21 | 192 imports |
| madge | 205.70 | 192 imports |
| skott | 458.88 | 192 imports |
| ts-morph | 175.01 | 192 imports |
| typescript | 149.21 | 192 imports |

The compiler oracle checks four JS emit specifiers against TypeScript NodeNext resolution. The regression fixture covers renamed re-exports, a conflicting export, three root spellings, a cycle, forward and reverse traversal, missing and ambiguous dependencies, and paged CLI/MCP agreement. The benchmark measures construction only. Graph export, caller verification and MCP tests are outside the timed region.

Run from the project root after installing the locked dependencies in bench/peers or copying the oracle to the scratch peers directory.

```sh
python3 bench/peers/regression.py "$work/bloodcg"
node "$work/peers/typescript-oracle.mjs" "$work/bloodcg"
```

## Original baseline (baseline.json)

Five shuffled fresh-process runs per tool on macOS arm64, Node 25.9.0, Blood 0.0.30 #76630ce8. Each run writes a fresh flat fixture outside the timed region. Each of 100 JS files defines one function. Function i imports and calls i+1 directly and i+7 under a local alias when present. Each import therefore has one corresponding call. Input is static ESM, with no cycles, real-world package layout, dynamic dispatch or type-only imports.

| Symbol index | Median build | Direct callers | Renamed callers | Extra pairs |
|---|---:|---:|---:|---:|
| BloodCG absolute root | 10.00 ms | 99/99 | 0/93 | 0 |
| BloodCG dot root | untimed | 0/99 | 0/93 | 0 |
| [CodeGraph](https://github.com/colbymchenry/codegraph) 1.6.0 | 294.33 ms | 99/99 | 93/93 | 0 |

Queried all 100 targets after the first build, outside timing. Compared unique function-name pairs, excluding CodeGraph file references. Each target has at most two callers. BloodCG reports 198 total edges with an absolute root, including non-call edges. Rebuilding with dot retains 100 symbols but reports zero edges. A separate two-file run also reproduced the root difference. These times include startup and index persistence. The faster index omits work and cannot support an equivalent-speed claim.

## Module graphs

Nine tools returned the exact 100 files by count and 192 directed import pairs with zero extras in all five trials. Node startup, library load, traversal and normalized JSON output are timed together. The adapters use different APIs and perform different amounts of work. No disk index required. The TypeScript APIs share compiler lineage. This is a relevance shortlist covering agent queries, dependency analysis, build graphs and compiler resolution, without a popularity ranking.

| Peer | Version | Median ms | Experiment to bring to BloodCG |
|---|---|---:|---|
| [esbuild](https://github.com/evanw/esbuild) | 0.28.2 | 58.37 | Export a machine-readable file adjacency list to test resolution separately from calls. |
| [Node File Trace](https://github.com/vercel/nft) | 1.11.23 | 81.82 | Retain parent and resolution reason. Test conditional exports with separate import and require targets. |
| [dpdm](https://github.com/acrazing/dpdm) | 5.0.0 | 91.34 | Preserve request, resolved ID and import kind. Test a cycle closed by a dynamic import. |
| [TypeScript](https://github.com/microsoft/TypeScript) | 5.9.3 | 151.46 | Use compiler resolution as an oracle for .js specifiers targeting .ts sources. |
| [ts-morph](https://github.com/dsherret/ts-morph) | 29.1.1 | 182.50 | Compare local bindings with exported declarations through a renamed re-export. |
| [dependency-tree](https://github.com/dependents/node-dependency-tree) | 12.0.1 | 215.31 | Report unresolved requests separately from intentionally excluded external packages. |
| [Madge](https://github.com/pahen/madge) | 8.0.0 | 221.06 | Check reverse file dependencies even when no function call exists. |
| [dependency-cruiser](https://github.com/sverweij/dependency-cruiser) | 17.4.3 | 237.92 | Run a forbidden dependency rule over exported file edges, including a side-effect-only import. |
| [Skott](https://github.com/antoine-coulon/skott) | 0.35.12 | 460.80 | Return a bounded cycle witness for a three-file loop with an unrelated branch. |

## Original recommendations

1. Canonicalize the root once before walking. src/main.blood lines 123–127 pass the argument through. src/index.blood lines 141–167 prepend slashes when rebuilding a specifier, while src/build.blood lines 504–507 look it up against walked paths. Require identical caller pairs for dot, absolute and nested relative roots. Compare pairs independently of the alias fix.
2. Preserve both names and their spans. src/extract.blood lines 744–747 replace the original name on encountering an alias. Resolve the exported name in the target and bind the local spelling at the call site in src/build.blood. Require all 93 renamed pairs and keep all 99 direct pairs. Add a negative control where the target also exports an unrelated function with the alias spelling.
3. Add unresolved counts by reason and a bounded example to CLI and MCP. A missing module, excluded package and ambiguous re-export should yield distinct reasons. Require identical counts across pagination and enforce the existing byte budget.
4. Add file graph export before traversal features. Compare exact source-target pairs against the fixture oracle, then add barrel, cycle and mixed JS/TS fixtures. Measure again on real repositories before choosing a performance target.

Twenty Qoder CLI Efficient review scopes covered resolution and query behavior for each peer. Seven scopes were rerun after package documentation became available. reviews.json records the accepted runs. Suggestions are hypotheses except where measured. A proposed missing directory fallback was discarded because src/build.blood already includes /index.js. The original review preceded implementation.

## Reproduce from the project root

Use codegraph 1.6.0 on PATH and the toolchain above.

```sh
work=$(mktemp -d)
blood build -o "$work/bloodcg"
cp -R bench/peers "$work/peers"
cd "$work/peers"
npm ci --ignore-scripts
python3 run.py "$work/bloodcg"
python3 score.py
```

The lockfile pins the nine JS packages. TypeScript 5.9.3 was selected because the installed Skott parser failed to load with TypeScript 7.1.2. results.json retains individual timings, graph differences and all caller responses after normalization. Timing varies with machine load and OS caches.

## Cold indexes with GitNexus and CodeGraph

The [benchmark report](https://skyvis-my.github.io/bloodcg/benchmark-report.html) includes a separate macOS run against GitNexus 1.6.12 and CodeGraph 1.6.7. It records wall time, peak RSS reported by macOS `time -l`, and logical index-directory bytes after exit. Each tool runs in a fresh copy in five shuffled trials per corpus. The commands include process startup and index writes. Checkout duplication and fixture creation are outside the timer, and filesystem caches are allowed to stay warm. These tools use their own file selection and persist different graph data, so the timing and resource comparisons carry no accuracy equivalence.

Run these from the BloodCG root on macOS with Blood 0.0.30, Git, Node 26.15.1, and npm:

```sh
work=$(mktemp -d)
blood build -o "$work/bloodcg"
npm install --prefix "$work" gitnexus@1.6.12 @colbymchenry/codegraph@1.6.7
git init "$work/excalidraw"
git -C "$work/excalidraw" fetch --depth 1 https://github.com/excalidraw/excalidraw 65d0ecd9010eb5aaba3e504ca7c5bf851e36489e
git -C "$work/excalidraw" checkout --detach FETCH_HEAD
python3 bench/peers/cold_index.py "$work/bloodcg" "$work/node_modules/.bin/codegraph" "$work/node_modules/.bin/gitnexus" "$work/excalidraw" > "$work/results.json"
```

[Published trials](https://skyvis-my.github.io/bloodcg/cold-index-results.json)

## Real repository comparison

The [real repository report](https://skyvis-my.github.io/bloodcg/real-repository-benchmarks.html) compares BloodCG with Codebase Memory MCP 0.13.0, CodeGraph 1.6.7 and GitNexus 1.6.12. It retains a third cold index for each repository and tool and queries a deterministic sample of 20 targets per repository. The TypeScript 5.9.3 oracle labels cross-file bare calls through named relative imports and unused named imports. Unverified extra files remain separate from the explicit controls.

Use a scratch directory on macOS and the exact revisions in the published [resource data](https://skyvis-my.github.io/bloodcg/real-index-resources.json). Create clean checkouts named `excalidraw`, `playwright`, and `zod`. The timed stage uses each indexer's default file selection for the chosen mode. Codebase Memory MCP runs in fast mode without semantic indexing, in a fresh isolated cache. Close other Codebase Memory MCP sessions first, since it permits only one active cache root per account.

```sh
work=$(mktemp -d)
blood build -o "$work/bloodcg"
npm install --prefix "$work" typescript@5.9.3 gitnexus@1.6.12 @colbymchenry/codegraph@1.6.7
gh release download v0.13.0 -R DeusData/codebase-memory-mcp -D "$work" \
  -p checksums.txt -p codebase-memory-mcp-darwin-arm64.tar.gz
(cd "$work" && awk '$2 == "codebase-memory-mcp-darwin-arm64.tar.gz"' checksums.txt | shasum -a 256 -c && tar -xzf codebase-memory-mcp-darwin-arm64.tar.gz)

# Set checkouts to the directory containing the three clean pinned checkouts.
python3 bench/peers/real_index.py "$work/run" "$work/bloodcg" \
  "$work/node_modules/.bin/codegraph" "$work/node_modules/.bin/gitnexus" \
  "$work/codebase-memory-mcp" "$checkouts/excalidraw" "$checkouts/playwright" "$checkouts/zod"
for repo in excalidraw playwright zod; do
  NODE_PATH="$work/node_modules" node bench/peers/caller_oracle.cjs \
    "$checkouts/$repo" > "$work/$repo-oracle.json"
done
python3 bench/peers/score_callers.py "$work/run" "$work" "$work/bloodcg" \
  "$work/node_modules/.bin/codegraph" "$work/node_modules/.bin/gitnexus" \
  "$work/codebase-memory-mcp" excalidraw playwright zod
```

The runner preserves stdout and stderr outside the indexed checkouts. Resource measurements sample resident memory with `ps`. The detached Codebase Memory MCP daemon and worker are included by executable path, so use a dedicated binary copy. The cold-run CPU measurement from `time -l` does not cover that daemon tree and is omitted for this tool. The accuracy runner records elapsed CLI time and raw stdout size for each target.

## Persistent MCP comparison

The [homepage benchmark section](https://skyvis-my.github.io/bloodcg/#benchmarks) compares both Codebase Memory MCP modes using the same checkouts and caller targets as the real-repository study. With the prerequisites and variables above, run:

```sh
python3 bench/peers/warm_graph.py "$work/cbm-modes" "$work/codebase-memory-mcp" \
  docs/real-caller-score.json "$checkouts/excalidraw" "$checkouts/playwright" "$checkouts/zod"
python3 bench/peers/warm_peers.py "$work/run" docs/real-caller-score.json "$work/peer-warm.json" \
  "$work/bloodcg" "$work/node_modules/@colbymchenry/codegraph-darwin-arm64/bin/codegraph" \
  "$work/node_modules/.bin/gitnexus"
```

Each Codebase Memory MCP mode builds three times per repository in distinct caches. The timer starts after connecting to a fresh daemon and ends when the fresh index job responds. The runner accounts for frontend and daemon CPU with Darwin process counters and samples the index worker’s CPU while it lives. It converts Mach ticks to seconds with the host timebase. The worker sample can miss work between its last sample and exit. The native CodeGraph launcher keeps the warm MCP server in the measured process, and direct mode disables its detached daemon.

For warm lookups, each tool receives an untimed pass followed by three measured passes of the same 20 symbols. BloodCG follows result cursors within the timed lookup. The response byte count includes JSON-RPC framing apart from the newline. These are persistent transport measurements, separate from the prior one-shot CLI times.

[Codebase Memory MCP mode trials](https://skyvis-my.github.io/bloodcg/cbm-mode-results.json) · [Peer MCP trials](https://skyvis-my.github.io/bloodcg/warm-mcp-results.json)

## Re-index without test files

This comparison removes tracked files matching the study's test/spec directory and filename pattern before any indexer sees the checkout. It recomputes the compiler oracle and keeps the surviving targets from the original sample. This cohort retains the same 96 non-test caller-file pairs as the earlier oracle. It differs from excluding test paths after querying a graph built from the full checkout.

With the same binaries, checkouts, and variables as the real-repository study:

```sh
python3 bench/peers/without_tests.py "$work/no-tests" \
  "$checkouts/excalidraw" "$checkouts/playwright" "$checkouts/zod"
python3 bench/peers/real_index.py --trials 1 "$work/clean-index" "$work/bloodcg" \
  "$work/node_modules/.bin/codegraph" "$work/node_modules/.bin/gitnexus" \
  "$work/codebase-memory-mcp" "$work/no-tests/excalidraw" "$work/no-tests/playwright" "$work/no-tests/zod"
for repo in excalidraw playwright zod; do
  NODE_PATH="$work/node_modules" node bench/peers/caller_oracle.cjs \
    "$work/no-tests/$repo" > "$work/$repo-oracle.json"
done
python3 bench/peers/score_callers.py --trial 0 --targets docs/real-caller-score.json \
  "$work/clean-index" "$work" "$work/bloodcg" "$work/node_modules/.bin/codegraph" \
  "$work/node_modules/.bin/gitnexus" "$work/codebase-memory-mcp" excalidraw playwright zod
python3 bench/peers/warm_graph.py --trials 1 "$work/clean-cbm" "$work/codebase-memory-mcp" \
  "$work/clean-index/caller-score.json" "$work/no-tests/excalidraw" \
  "$work/no-tests/playwright" "$work/no-tests/zod"
python3 bench/peers/warm_peers.py --trial 0 "$work/clean-index" \
  "$work/clean-index/caller-score.json" "$work/no-test-warm.json" "$work/bloodcg" \
  "$work/node_modules/@colbymchenry/codegraph-darwin-arm64/bin/codegraph" \
  "$work/node_modules/.bin/gitnexus"
python3 bench/peers/score_callers.py --trial 0 --all-targets --only-bloodcg \
  --output "$work/bloodcg-audit.json" "$work/clean-index" "$work" "$work/bloodcg" \
  "$work/node_modules/.bin/codegraph" "$work/node_modules/.bin/gitnexus" \
  "$work/codebase-memory-mcp" excalidraw playwright zod
```

The no-test index resource data uses a single fresh build per tool and repository. The Codebase Memory MCP persistent-session runner records its fast and full modes separately. The broader BloodCG-only audit scores every eligible target name on the filtered checkouts. Its caller-file counts do not measure individual call sites, dynamic dispatch, or overall precision.

The corrected scorer matches a BloodCG row's explicit destination for multi-definition queries and uses the response focus for single-definition queries. The old scorer dropped pages without a focus, which made same-name declarations and overloads appear to miss callers. Run `python3 -m unittest discover -s bench/peers -p test_score_callers.py` for regression coverage of both response shapes.

To reproduce the Playwright cause check, build a scratch copy of BloodCG with only the two exclusion branches for `/build/` and `/third_party/` removed from `is_excluded`. Index the same filtered Playwright tree with that scratch binary and rerun the BloodCG-only audit on that index. The production rules and released binary are unchanged.

## Rerun after the path-selection fix

Build BloodCG from the current source and repeat the full and test-free real-repository runs with `real_index.py --only-bloodcg`, `score_callers.py --only-bloodcg`, and `warm_peers.py --only-bloodcg`. Use three index runs for the full checkouts and one for the test-free set, matching the homepage methodology. Use the published caller-score files with `--targets` to hold the samples fixed. For the wider audit, use `--all-targets --trial 0` on the rebuilt test-free indexes. The [path-fix rerun data](https://skyvis-my.github.io/bloodcg/path-filter-results.json) records the new BloodCG results separately from the earlier peer runs.
