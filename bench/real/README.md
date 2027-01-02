# BloodCG on three TypeScript repositories

Measured on macOS arm64, Node 25.9.0, TypeScript 5.9.3. Whole-checkout indexes include JavaScript. The TS column counts indexed TS-family source files passed to the compiler. Medians use three fresh CLI builds per repository and five fresh CLI invocations per first page. These are filesystem-cache-inclusive runs. Absolute path lengths affect index and page sizes.

## Recovery of the last 200 scored calls

The latest run uses the same three commits and fresh TypeScript 5.9.3 compiler output. [Before](before-200.json) and [after](results.json) include individual timings and grouped results. The comparator checks source file identity, byte offset, target file and target simple name. Run it with the two scratch directories to verify identical expected calls and detect newly lost or incorrect targets.

| Repository | Before | After | Recovered | Build median | Index MB |
|---|---:|---:|---:|---:|---:|
| Excalidraw | 5,953 | 5,972 / 5,972 | 19 | 290.17 ms | 2.30 |
| Playwright | 4,665 | 4,672 / 4,672 | 7 | 558.62 ms | 4.85 |
| VS Code | 237,956 | 238,130 / 238,130 | 174 | 7,879.70 ms | 74.86 |

| Repository | Graph first | Middle | Last ten | Diagnostics | Callers of assert |
|---|---:|---:|---:|---:|---:|
| Excalidraw | 2.58 ms | 2.24 ms | 2.25 ms | 2.56 ms | 2.42 ms |
| Playwright | 2.29 ms | 2.33 ms | 2.17 ms | 2.52 ms | 2.89 ms |
| VS Code | 2.63 ms | 2.46 ms | 2.41 ms | 7.99 ms | 3.80 ms |

The comparator confirmed 200 recovered calls, zero lost calls and zero wrong targets across 248,774 locations. All 187,126 scored module pairs were present. The CLI pagination check verified all 190,891 graph rows against the stored records.

The resolver now handles directory-only specifiers and TypeScript namespace forwarding. The scanner carries template state across lines, distinguishes contextual keywords from declarations, and handles Markdown backticks in JSX prose. JSX detection remains heuristic. The fixture covers escaped interpolation, UTF-8 byte offsets, CRLF and calls after markup. The prior binary found one of its seven calls.

These results cover a fixed subset of calls. No claim is made about overall precision, same-name declarations in one file, or dynamic dispatch. The module oracle only enumerates relative requests beginning with ./ or ../. Directory-only imports have separate call and fixture coverage. Build medians rose slightly on all three repositories.

## Previous rerun after the scope, extraction and graph changes

The same three commits and cached TypeScript 5.9.3 oracle outputs were used. The scorer checks the complete indexed path ordering before reusing numeric file IDs. See [original results](baseline.json) and [previous results](before-200.json).

| Source | Median build | Index MB | Correct call targets | Wrong | Missing | Relative file pairs |
|---|---:|---:|---:|---:|---:|---:|
| Excalidraw | 283 ms | 2.37 | 5,953 / 5,972 | 0 | 19 | 3,131 / 3,131 |
| Playwright | 536 ms | 4.85 | 4,665 / 4,672 | 0 | 7 | 3,178 / 3,178 |
| VS Code | 7.81 s | 74.91 | 237,956 / 238,130 | 0 | 174 | 180,817 / 180,817 |

| Source | Graph first | Middle | Last ten | Diagnostics | Callers of assert |
|---|---:|---:|---:|---:|---:|
| Excalidraw | 2.65 ms | 2.15 ms | 2.19 ms | 2.53 ms | 2.41 ms |
| Playwright | 2.89 ms | 2.47 ms | 2.42 ms | 3.12 ms | 3.16 ms |
| VS Code | 2.54 ms | 2.55 ms | 2.31 ms | 7.79 ms | 3.88 ms |

The resolver follows explicit local exports, aliases and multiline re-exports. Bare imports take precedence over unrelated methods, with a guard for simple parameter shadowing. The scanner now handles anonymous class bases, class field callbacks, decorator factory calls and more generic and template calls. This is still a lexer. Destructured parameters, nested lexical scopes and dynamic dispatch need compiler-level verification. The synthetic manifest now records two existing decorator factory calls previously omitted from its expected sites. The source fixture stayed identical.

Of the 200 remaining misses, 197 lack a site at the expected byte offset, one has a site without a target and two lack the expected declaration. Symbol totals changed as the scanner stopped treating expressions as declarations. This oracle does not establish declaration precision or coverage for the full repositories.

The sealed MOD2 section stores unique directed pairs in first-seen order and a separate diagnostic array. A cursor seeks to the pair by row number. All 190,879 rendered rows matched the packed records across consecutive pages. This includes JavaScript and additional edge kinds outside the relative TS oracle. Old MOD1 first pages matched the original binary on all three indexes. Rebuild to get direct cursor reads. The timing runs were separate, so small differences may be noise.

## Original baseline

| Pinned source | TS / indexed files | Build | Index MB | Graph | Diagnostics | Callers of assert |
|---|---:|---:|---:|---:|---:|---:|
| [Excalidraw](https://github.com/excalidraw/excalidraw/tree/65d0ecd9010eb5aaba3e504ca7c5bf851e36489e) | 814 / 844 | 303 ms | 2.40 | 3.81 ms | 3.14 ms | 2.81 ms |
| [Playwright](https://github.com/microsoft/playwright/tree/3190f0199405ed336b1b60598e0d419ce9e75e69) | 1,375 / 1,564 | 604 ms | 4.90 | 3.70 ms | 3.20 ms | 3.30 ms |
| [VS Code](https://github.com/microsoft/vscode/tree/c4648a5720ccc97447ee1d12966883571e9cb047) | 15,470 / 15,565 | 8.14 s | 77.60 | 40.36 ms | 10.41 ms | 3.74 ms |

| Source | Relative file pairs found | Calls with correct target | Wrong target | No call edge including absent symbol |
|---|---:|---:|---:|---:|
| Excalidraw | 3,103 / 3,131 | 5,389 / 5,972 | 25 | 558 |
| Playwright | 3,173 / 3,178 | 4,573 / 4,672 | 13 | 86 |
| VS Code | 180,788 / 180,817 | 221,930 / 238,130 | 4,036 | 12,164 |

## What the comparison means

The compiler uses a common ESNext/Bundler program with allowJs, JSX, no default library and no ambient type packages. This isolates relative imports without installing repository dependencies or running project code. It does not reproduce every project's tsconfig. The oracle starts from indexed TS files, so whole-file omissions are outside the score. Among static relative import/export statements, 2,742 unresolved or out-of-index requests are excluded. File pairs are deduplicated and direction-sensitive. Extra graph pairs are not scored because the index also includes other import forms.

Calls are bare identifier calls through relative named imports whose compiler alias resolves to an indexed function declaration or a variable initialized with an arrow or function expression. Match by source file and UTF-8 byte offset, target file and simple name. This does not distinguish same-name declarations within a target file. Methods, default imports, external dependencies and runtime dispatch are outside the denominator. These figures measure recovery on eligible cases, not overall precision. VS Code contributes about 96% of the calls. Only 713 calls used renamed syntax, of which 707 matched.

## Findings from the original run

1. **Fix incorrect high-confidence bindings.** All 4,074 wrong targets were in the caller's file. The three-file probe shows a class method overriding a bare imported call. See src/build.blood lines 758–767 and Excalidraw packages/element/src/Scene.ts lines 27, 182 and 212. Separate lexical bindings from member names, respect parameter shadowing, and keep receiver calls separate. Require the bare pick to resolve to lib.ts while this.pick remains distinct. VS Code's mock alone accounts for 1,790 wrong targets. The probe establishes one cause, not the cause of every wrong target.
2. **Recover omitted calls before adding more resolution heuristics.** Of 12,806 misses where a matching target symbol exists and no call edge matched, 10,612 have no site at the expected offset, 174 have a non-call site, and 2,020 have a call site without a matching target. Instrument token classification, offset generation and site filtering separately. Start at Excalidraw Collab.tsx line 436 and VS Code byokProvider.spec.ts line 142. Keep UTF-8, CRLF and nested-call controls. Two more calls lacked the target symbol entirely.
3. **Parse re-exports across lines.** 48 of 72 statements behind missing file pairs were re-exports. Multiple statements may reference one pair. src/extract.blood line 864 requires from on the opening line. Track balanced braces through the module string and handle export type star. The probe reproduces the multiline loss. Playwright packages/isomorphic/trace/trace.ts line 17 covers the type-star case.
4. **Make the graph cursor skip work.** VS Code returned 20 of 181,919 pairs in 40.36 ms. src/query.blood lines 1366–1448 collect and format rows before applying the cursor. Store deduplicated file adjacency at build time and render only the requested page. Benchmark first, middle and final pages and require identical concatenated rows. Track index growth alongside time.

## Reproduction

Use clean checkouts at the linked revisions. Keep scratch output outside them. From the BloodCG root, with EXCALIDRAW, PLAYWRIGHT and VSCODE set to their paths, run the following.

```sh
work=$(mktemp -d)
blood build -o "$work/bloodcg"
npm install --prefix "$work/tools" --ignore-scripts typescript@5.9.3
python3 bench/real/measure.py "$work/bloodcg" "$work" "$EXCALIDRAW" "$PLAYWRIGHT" "$VSCODE"
NODE_PATH="$work/tools/node_modules" python3 bench/real/check.py "$work"/*.timing.json
python3 bench/real/probe.py "$work/bloodcg"
python3 bench/real/regression.py "$work/bloodcg"
python3 bench/real/recovery.py "$work/bloodcg"
python3 bench/real/pages.py "$work/bloodcg" "$work"/*.bin
```

The compiler process has a 10 GB heap allowance. The cached scoring option reuses the paths and oracle JSON in the same scratch directory. Results include raw timings, diagnostic headers, category breakdowns and example misses.

For two runs on identical paths, use `python3 bench/real/compare.py "$previous_work" "$work"`.
