# Third-party notices

The benchmark harness (`bench/`), the indexer sources (`src/`), the site builder (`site/`) and the
checker (`tools/`) are this repository's own code. Two upstream projects are build inputs. Neither is
redistributed here as source; what reaches the published page from them is listed per project.

## [anomalyco/blood-web](https://github.com/anomalyco/blood-web) — MIT

Pinned at commit `3f1b2592314d5529a44578bd515bc5dcc8f164f1`.

Ships: `js/blood-dom.js`, minified into `assets/blood-dom.<hash>.js` (39,338 B) — the island runtime
that fetches `page.wasm` and resumes the server-rendered DOM. The rest of that repository
(`pkg/web_build`, the site builder's own dependencies) is used at build time only.

## [anomalyco/blood](https://github.com/anomalyco/blood) — MIT

Used through the pinned toolchain `blood 0.0.29 (#c8e66b85)`, which compiles `site/app` to
`page.wasm` and `site/builder` to the site-build binary. The compiler itself is not published here.
`page.wasm` (442,821 B) contains compiled code from `site/app` plus the standard-library and web-runtime
support the compiler links in, so it carries this notice as a work that includes Blood sources.

Both projects are MIT licensed, Copyright (c) 2026 Anomaly:

```
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Measured against, not shipped

`codegraph 1.6.0` ([colbymchenry/codegraph](https://github.com/colbymchenry/codegraph)) is a competing
tool that was run on the same corpora through its MCP `codegraph_explore` tool. No code from it is
included, linked or redistributed in this repository; it appears only in the results tables.
