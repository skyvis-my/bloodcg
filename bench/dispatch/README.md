# Dynamic dispatch benchmark

See [independent flow analysis](FLOW.md) for the latest runtime and end-to-end comparisons.

## Historical competitor rerun

Run the commands below, then run `python3 bench/dispatch/peer.py "$work/bloodcg"` with CodeGraph 1.6.0 on PATH and `node bench/dispatch/mcp.cjs "$work/bloodcg"`. The current peer script runs the independent analyzer directly on a temporary copy of fixture.ts. The earlier figures below used the compiler-assisted analyzer. It compares enclosing caller names for the three run implementations, including indirect calls. BloodCG candidates recovered 10 of 10 with no extras. CodeGraph callers run --json recovered 2 with one extra. This small fixture measures name-level recovery, not implementation identity or repository-wide accuracy.

On the same 53 VS Code tests, TypeScript getResolvedSignature matched 392/392 with 392 predictions. BloodCG matched 392/392 with 401 predictions, down from 531 after narrowing const receivers constructed with a known class. Nine predictions were unobserved. The 4,500-site analysis reused the native indexes and matched 816/816 bodies and 128/128 contracts. Single runs took 1.059, 1.917 and 23.387 seconds respectively in table order. Native indexing costs are unchanged by the companion. The earlier measurements below are historical.

## Rerun

Native call-site retention increased from 620 to 4,500 of 4,500 sampled member locations, including all 944 with local TypeScript method evidence. The parameter-shadowing fixture no longer points to the decoy. The controlled bind experiment retains the same site with and without the unrelated expression. Unknown call spellings now have a site bucket, which increases index size.

| Repository | Typed sites before → after | Matching body candidate | Matching signature only | Index MB before → after | Median native build |
|---|---:|---:|---:|---:|---:|
| Excalidraw | 20 → 210 | 210/210 | 0/0 | 2.30 → 3.35 | 290 ms |
| Playwright | 34 → 153 | 136/136 | 17/17 | 4.85 → 6.99 | 558 ms |
| VS Code | 130 → 581 | 470/470 | 111/111 | 74.86 → 96.54 | 7.93 s |

The optional analyzer consumes file paths and sampled source offsets. Target information is used only during scoring. It matched at least one body for each of 816 body-bearing cases and a signature for all 128 signature-only cases. Both the analyzer and the static reference use TypeScript 5.9.3, so this is a consistency check. Native confirmed-edge counts on this sample remain zero by design. Compiler time is separate from native indexing. See the repository JSON files for single-run analysis timings and candidate counts.

On the executed fixture, the candidate sets matched all 26 observed polymorphic pairs and the single concrete receiver. The two direct controls still resolve through the native index. The regression also exercises mutable aliases, unconstrained keys and truncation. The native direct-import comparison retained all 248,774 expected targets.

**Instrumented repository tests.** All 53 VS Code LinkedList and Map tests passed in a temporary esbuild bundle under Mocha. The harness records method identity immediately before simple receiver calls, using a weak map of the two source modules' prototype methods. It compares unique test call offset and target file/line pairs with candidates for those same four files. All 392 observed pairs were among 531 candidates. The 139 additional candidates were not observed in this run. The harness does not establish that they are impossible. It samples simple receiver expressions, reads the method before invocation, and does not instrument every indirect call in VS Code.

## Original baseline

The earlier 248,774-call benchmark selected bare calls through named imports. This benchmark measures a different population. It compares static member-call evidence in three repositories with a separate executed TypeScript fixture. No application source was changed.

## Executed targets

Node 25.9.0 ran the typed fixture with three receiver implementations. Each method returns a distinct tag. A scored pair is a call location and a target actually observed at that location. The scorer checks every call edge inside the marked return expression, including sites anchored at the property token. One optional invocation with no receiver has no target and contributes no pair.

| Expression family | Observed pairs | Correct edges | Wrong edges | Sites retained |
|---|---:|---:|---:|---:|
| Virtual this and interface calls | 5 | 0 | 0 | 2/2 |
| Computed and literal bracket access | 6 | 0 | 0 | 0/2 |
| Optional method | 3 | 0 | 0 | 1/1 |
| call, apply, bound function | 9 | 0 | 0 | 0/3 |
| Function parameter | 3 | 0 | 1 | 1/1 |
| Single known receiver | 1 | 0 | 0 | 1/1 |
| Direct function controls | 2 | 2 | 0 | 2/2 |

The nine polymorphic sites produced 26 distinct runtime pairs. BloodCG missed all 26. Its sole prediction was a same-file function named callback that never ran. The CLI reproduced this with callees invoke and reported the target as resolved. This is a controlled fixture, not an estimate of the distribution of dispatch behavior in production.

## Repository sample

The rebuilt binary produced byte-identical indexes to the previous run at the commits in results.json. TypeScript 5.9.3 parsed indexed TS-family roots with Bundler resolution, allowJs, noLib and no ambient type packages. Each repository contributed 1,500 simple non-optional identifier.method or this.method calls selected by deterministic hash rank before querying the checker. The checker looks up member declarations on each receiver type or union constituent. Only non-static local method declarations and signatures qualify. A declaration is evidence about a receiver contract. It cannot establish which override ran. No repository application code ran.

| Repository | Eligible population | Sample with local method | At least one body | Site retained | Target edge |
|---|---:|---:|---:|---:|---:|
| Excalidraw | 23,712 | 210 | 210 | 20 | 0 |
| Playwright | 63,383 | 153 | 136 | 34 | 0 |
| VS Code | 945,589 | 581 | 470 | 130 | 0 |

Only 184 of 944 eligible typed sites were present (19.5%). All 184 occurred in files flagged for dynamic features. None of the other 686 typed calls in unflagged files was retained. The other 3,556 sampled calls lacked qualifying declaration evidence and are outside that denominator. Across all 4,500 sampled calls, 620 sites were retained and zero had edges. Equal-sized samples do not weight repositories by size.

## Original recommendations and regression criteria

1. **Stop false callback edges.** In src/build.blood around lines 816–824 the same-file branch runs before parameter shadow checks. Resolve lexical bindings first. A parameter should suppress the decoy even before argument propagation is implemented. Require zero wrong edges and keep both direct controls.
2. **Keep site evidence independently of file flags.** The member branch at lines 807–810 abstains and lines 865–867 filter unresolved sites. Adding an unrelated bind expression changed an identical worker.work() site from absent to present (retention.txt). Require identical locations and uncertainty across both runs. Store receiver range, key form, optionality and reason. Measure the additional bytes on all three indexes.
3. **Resolve receiver types conservatively.** Start with local construction and this, distinguish base declarations from runtime overrides, then handle narrowing and interface implementations. Of 944 typed calls, 333 used this. Only 195 had a unique indexed simple name matching a candidate file and line. VS Code had up to 1,853 distinct indexed declaration locations for dispose. Never promote a global name match to proof. The file/line check can undercount decorated or multiline declarations.
4. **Propagate small sets of possible targets.** Follow callback arguments, literal keys, immutable aliases, bind, call and apply. Expose candidates separately from confirmed edges, cap expansion, and keep an unknown case for mutation or unconstrained keys. Track observed-pair coverage alongside candidate count and false confirmed targets. Runtime observations are a lower bound.
5. **Expand runtime validation.** Instrument representative repository tests in an isolated environment before drawing production conclusions. Add mixed receivers, overloads, reassignment, null short-circuiting and negative controls for similarly named unrelated classes.

## Reproduction

Use the pinned checkouts and scratch indexes from ../real/README.md, with the same absolute roots for paths and indexes. The oracle uses the TypeScript package installed there. Run from the project root.

```sh
export NODE_PATH="$work/tools/node_modules"
for repo in excalidraw playwright vscode; do
  node --max-old-space-size=11000 bench/dispatch/oracle.cjs "$work/$repo.paths.json" "$work/$repo.dispatch.json"
done
python3 bench/dispatch/score.py "$work/bloodcg" "$work"
python3 bench/dispatch/retention.py "$work/bloodcg"
```

The scorer writes results.json beside the script. The retention experiment prints the two rows recorded in retention.txt.

## Reproduce the rerun

Install the locked dependencies with `npm ci --prefix tools/dispatch --ignore-scripts`. Build and measure fresh indexes as in the real benchmark. Generate the same sample with the commands above. Run these checks from the project root, with VSCODE set to the pinned VS Code checkout.

```sh
export NODE_PATH="$PWD/tools/dispatch/node_modules"
python3 bench/dispatch/runtime.py "$work/bloodcg"
for repo in excalidraw playwright vscode; do
  node --max-old-space-size=12000 bench/dispatch/candidates.cjs "$work" "$repo"
done
node bench/dispatch/live.cjs "$VSCODE"
```

[Native baseline](baseline.json) · [Native rerun](results.json) · [Executed fixture](runtime.json) · [Instrumented tests](live.json)
