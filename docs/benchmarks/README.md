# BloodCG vs SpannerCG 0.1.19

30 of 30 ranked repositories attempted sequentially. 20 completed every comparison.

Cohort: non-archived GitHub repositories with primary language TypeScript, ordered by stars. The saved ranking fixes the cohort. The results identify each resolved HEAD.

Host: Darwin 27.3.0, arm64. Both tools ran locally without a remote Spanner backend. SpannerCG used no SCIP artifact. Indexers retained their default file-selection rules.

One timing per stage. Both sync commands discover the edit. The fixture retargets one import, then renames its exported declaration. Each BloodCG result must match an independent clean rebuild byte for byte. SpannerCG must report the expected fixture binding. BloodCG sync timings assume the extraction cache has been seeded. Cache bytes and seed time are recorded separately. Explicit patch bytes exclude filesystem copy traffic.

The benchmark excludes checkout expansion above 512 MiB and stops timed stages at the configured timeout or below 128 MiB free space. Missing comparisons are shown and omitted from ratios. The patch writer avoids rewriting identical ranges after global relinking. Dependency resolution still covers the full graph.

| Rank | Repository | Status | Cold BloodCG / SpannerCG | Import sync BloodCG / SpannerCG | Declaration sync BloodCG / SpannerCG |
|---:|---|---|---:|---:|---:|
| 1 | morluto/rea | SpannerCG cold build · stage hit time or free-space limit | — | — | — |
| 2 | freeCodeCamp/freeCodeCamp | Complete | 0.284 / 3.177 s | 0.176 / 0.991 s | 0.170 / 1.904 s |
| 3 | openclaw/openclaw | download · expanded checkout exceeds 512 MiB limit | — | — | — |
| 4 | nilbuild/developer-roadmap | Complete | 0.030 / 0.566 s | 0.018 / 0.433 s | 0.017 / 0.446 s |
| 5 | deepseek-ai/deepseek-harness | SpannerCG cold build · stage hit time or free-space limit | — | — | — |
| 6 | stablyai/orca | bloodcg cold build · stage hit time or free-space limit | — | — | — |
| 7 | firecrawl/firecrawl | Complete | 0.231 / 5.544 s | 0.094 / 0.462 s | 0.103 / 0.968 s |
| 8 | n8n-io/n8n | SpannerCG cold build · stage hit time or free-space limit | — | — | — |
| 9 | vuejs/vue | Complete | 0.092 / 1.384 s | 0.060 / 0.287 s | 0.059 / 0.414 s |
| 10 | microsoft/vscode | SpannerCG cold build · stage hit time or free-space limit | — | — | — |
| 11 | anthropics/claude-code | Complete | 0.297 / 2.568 s | 0.402 / 0.646 s | 1.252 / 1.306 s |
| 12 | iptv-org/iptv | Complete | 0.022 / 0.740 s | 0.025 / 0.378 s | 0.017 / 0.377 s |
| 13 | garrytan/gstack | Complete | 1.902 / 25.374 s | 1.693 / 1.083 s | 0.565 / 3.851 s |
| 14 | yangshun/tech-interview-handbook | Complete | 0.064 / 0.833 s | 0.045 / 0.304 s | 0.044 / 0.375 s |
| 15 | excalidraw/excalidraw | Complete | 0.352 / 4.219 s | 0.137 / 0.393 s | 0.125 / 1.030 s |
| 16 | shadcn-ui/ui | Complete | 0.834 / 5.432 s | 0.557 / 0.675 s | 0.498 / 1.836 s |
| 17 | earendil-works/pi | Complete | 2.900 / 34.526 s | 2.573 / 2.219 s | 1.306 / 8.945 s |
| 18 | TauricResearch/TradingAgents | Complete | 0.129 / 2.694 s | 0.047 / 0.396 s | 0.033 / 0.484 s |
| 19 | paperclipai/paperclip | SpannerCG cold build · stage hit time or free-space limit | — | — | — |
| 20 | immich-app/immich | Complete | 0.373 / 9.848 s | 0.619 / 0.854 s | 0.167 / 2.129 s |
| 21 | thedotmack/claude-mem | Complete | 3.788 / 39.260 s | 2.274 / 2.833 s | 2.185 / 7.560 s |
| 22 | pingdotgg/t3code | SpannerCG cold build · stage hit time or free-space limit | — | — | — |
| 23 | heygen-com/hyperframes | Complete | 15.829 / 42.551 s | 3.603 / 2.331 s | 6.038 / 17.178 s |
| 24 | supabase/supabase | download · expanded checkout exceeds 512 MiB limit | — | — | — |
| 25 | nexu-io/open-design | SpannerCG cold build · stage hit time or free-space limit | — | — | — |
| 26 | google-gemini/gemini-cli | Complete | 0.883 / 8.290 s | 0.893 / 0.632 s | 0.339 / 1.761 s |
| 27 | microsoft/playwright | Complete | 0.832 / 9.673 s | 0.811 / 0.963 s | 0.292 / 4.313 s |
| 28 | angular/angular | Complete | 1.685 / 24.735 s | 5.777 / 1.801 s | 1.052 / 7.788 s |
| 29 | OpenCut-app/editor | Complete | 0.020 / 0.634 s | 0.020 / 0.358 s | 0.018 / 0.378 s |
| 30 | ant-design/ant-design | Complete | 0.456 / 3.927 s | 0.320 / 0.505 s | 0.325 / 1.380 s |

Median paired disk ratio: 30.26× for the live index alone, 6.17× with the BloodCG fact cache. Compared with the baseline image size, the writer explicitly patched a median of 12.1% after the import edit and 96.8% after the declaration edit.

## SpannerCG cold-build retries

Seven cold builds that hit the original time or free-space limit were rerun sequentially on the same pinned commits and fixture. The retries used local SpannerCG 0.1.19, a 420-second cold-build timeout and a 1 GiB free-space guard. All seven completed. The original paired-update medians are unchanged.

| Repository | Retry wall time | Peak RSS | Index size |
|---|---:|---:|---:|
| morluto/rea | 42.33 s | 4.66 GiB | 0.914 GB |
| deepseek-ai/deepseek-harness | 76.45 s | 4.18 GiB | 1.117 GB |
| n8n-io/n8n | 166.47 s | 6.16 GiB | 2.444 GB |
| microsoft/vscode | 136.18 s | 6.84 GiB | 2.354 GB |
| paperclipai/paperclip | 108.31 s | 5.86 GiB | 1.999 GB |
| pingdotgg/t3code | 402.64 s | 5.86 GiB | 2.559 GB |
| nexu-io/open-design | 233.73 s | 4.49 GiB | 0.623 GB |

[Raw retry data](spannercg-cold-retries.json) · [Runner](../../bench/spannercg_cold_retries.py)
