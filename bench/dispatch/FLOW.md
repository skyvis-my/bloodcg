# Independent flow analysis

The opt-in analyzer uses the TypeScript 5.9.3 parser. It does not use the binder, type checker or compiler-derived edges. BloodCG supplies the file manifest. Each requested file is an entry point. Abstract values represent functions with their lexical environments, strings, classes and allocated objects. A store maps lexical bindings and fields to possible values. A single receiver permits a strong update. A write through multiple receivers joins possible values. Calls pass abstract arguments and return values. An if statement forks the store, then merges both paths. A loop approximates zero or one iteration. Prototype lookup follows simple named base classes.

This is a bounded JS/TS subset. It does not implement full TypeScript inference, package resolution, all re-exports, destructuring, decorators, proxies, general asynchronous scheduling, exceptions, or loop fixed points. Function arguments to unknown APIs may be treated as invoked. Synthetic entry into a function may see different values from a real call. Limits include six call levels, 50,000 work units per entry file, 32 callees per invocation and 64 values per union. Results are speculative and can omit reachable targets. No speculative edges enter the native confirmed graph.

## Runtime evidence

[Expanded run](expanded.json) records unique site and implementation pairs identified by receiver method identity. The harness runs four VS Code suites (LinkedList, Map, PrefixTree and Buffer) and two small custom tests using Playwright ManualPromise and Excalidraw BinaryHeap. Each custom test exercises the actual checked-out class. These tests are not the full application suites. Only simple identifier receivers in the test files are observed. Prototype registration excludes unregistered functions, and reading the method before invocation can affect getters. Identity is scored by implementation file and line. This workload mostly has one observed target per site. Unobserved candidates are not necessarily errors.

[CodeGraph comparison](flow-peer.json) uses a separate polymorphic fixture. Its expected set is derived from executed return tags. Both tools start with the same source and build their own indexes. BloodCG runs the flow CLI over the fixture, then filters for calls to methods named run. CodeGraph runs init and callers run --json. The unit of comparison is the enclosing caller name, not overload identity. This is a small stress test, not a repository performance ranking.

## Reproduction

Use the three pinned checkouts in [the real benchmark](../real/README.md), with the generated paths and sample files from [the dispatch harness](README.md). Set work to that scratch directory and the uppercase variables to checkout paths. Use Node 25.9.0, CodeGraph 1.6.0 and the locked dependencies. Run from the project root.

```sh
npm ci --prefix tools/dispatch --ignore-scripts
npm ci --prefix bench/peers --ignore-scripts
export NODE_PATH="$PWD/bench/peers/node_modules"
node bench/dispatch/flow-test.cjs "$work/bloodcg"
python3 bench/dispatch/peer.py "$work/bloodcg"
node bench/dispatch/live.cjs "$VSCODE" "$PLAYWRIGHT" "$EXCALIDRAW"
python3 bench/dispatch/e2e.py "$work/bloodcg" "$work" typescript morph companion flow
```

## Static comparison

When the caller already has a source manifest, `node tools/dispatch/dispatch.cjs --flow-manifest REQUEST.json` runs the same flow analyzer directly and writes one JSON record per site. The request contains absolute `files` and a `requests` array of objects with a zero-based `file` index and optional UTF-8 byte `offsets`. Run `e2e.py` with `flow-manifest` to time this path on the same input as the compiler workers. The existing `flow` benchmark includes building the native index from a checkout.

Each worker receives paths and byte offsets only. There are 1,500 sampled locations per repository. The timed operation starts before a fresh native index or compiler program and ends after reading JSON results. Checkout, sampling, reference scoring and test execution are excluded. Each tool runs once per repository. Machine load, filesystem cache and memory pressure affect the timings. ts-morph 29.1.1 wraps a TypeScript program. Its worker uses that program's resolved signatures, so it is not an independent semantic oracle. The companion uses the TypeScript checker and expands possible targets. Flow only parses requested files and dependencies as needed after native indexing.

The reference set consists of 816 locations with local method bodies from the earlier TypeScript property lookup. A hit requires at least one candidate matching the reference file and line. This is compiler agreement, not accuracy. It favors compiler-backed implementations and gives no penalty for excess candidates. The remaining locations have no body reference and are excluded from this score. Raw results are in e2e-REPOSITORY-ENGINE.json.

| Engine | Excalidraw | Playwright | VS Code | Total agreement |
|---|---:|---:|---:|---:|
| Independent flow | 163/210 in 1.625s | 81/136 in 2.309s | 212/470 in 47.046s | 456 / 816 |
| TypeScript 5.9.3 | 210/210 in 1.892s | 136/136 in 4.003s | 452/470 in 69.413s | 798 / 816 |
| ts-morph (TS 6.0.3) | 210/210 in 1.775s | 136/136 in 4.966s | 452/470 in 43.555s | 798 / 816 |
| Compiler-assisted BloodCG | 210/210 in 2.118s | 136/136 in 3.446s | 470/470 in 45.624s | 816 / 816 |

All 103 runtime tests passed. Independent flow covered 506/506 observed pairs with 506 predictions at those sites. TypeScript covered 503 with 503 predictions. The compiler-assisted analyzer covered 506 with 515 predictions. The CodeGraph fixture recovered 2/10 caller names with one extra in 425.80 ms. Flow recovered 10/10 with no extras in 118.17 ms and matched 29 executed site-target pairs including controls.
