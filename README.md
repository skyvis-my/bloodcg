<img src="assets/icon.svg" width="64" height="64" alt="">

# BloodCG

A local code-graph indexer and MCP query tool.

[Project site](https://skyvis-my.github.io/bloodcg/) · [SpannerCG benchmark](https://skyvis-my.github.io/bloodcg/benchmarks/) · [Agent skill](skills/bloodcg/SKILL.md)

Build the CLI with Blood 0.0.30.

```sh
blood build -o ./bloodcg
./bloodcg index .
```

The project landing page is generated from `site/` and served from `docs/`. The top-30 benchmark lives in `docs/benchmarks/`.

## Updating an index

```sh
bloodcg index "$PWD"
bloodcg sync "$PWD" src/main.ts
```

Pass every changed path relative to the indexed root, including additions, removals and changes to ignore or resolution configuration. Use the same root spelling and index path as the original build. The CLI prints `mode=incremental` when it can keep the existing graph, or `mode=rebuild` when it needs to refresh it.

The graph-sidecar path handles a single existing source file. For edits that replace or delete existing bytes, pass `--before PATH` with a copy of the previous file kept outside the indexed root. BloodCG verifies that copy against the index before comparing declarations and call sites. In JavaScript and TypeScript files with no imports, BloodCG can add, remove, or retarget resolved bare calls to top-level functions in the same file while preserving declaration spans and the other indexed references. An appended top-level call and a call inserted into existing padding are supported.

Incremental updates write a checksummed `.meta` sidecar beside the sealed index. Keep the two files together when copying the current index. BloodCG applies file metadata and call changes only to the graph they were written for. A full rebuild folds the changes into the index and clears the sidecar. The sidecar holds up to 256 file and call records combined.

For declaration or import changes, enable the extraction cache and let `sync` discover edits:

```sh
bloodcg index "$PWD" --keep-facts
bloodcg sync "$PWD"
```

BloodCG rescans files whose content changed and reuses validated declaration and call-site facts for unchanged files. It still resolves the complete graph so changes to exports, aliases, or import configuration propagate to dependents. During publication it compares the rebuilt image with a staged copy of the previous index and patches only differing ranges. `mode=relink` reports cache hits, misses, and explicitly patched bytes. On copy-on-write filesystems the staging copy can share unchanged data blocks. The opt-in `.facts` directory can be discarded without losing the index. Keep the index and its cache outside the source tree when benchmarking both tools.

New builds write compact v3 indexes. Current readers also support v2 indexes. The v3 format narrows graph IDs according to each column's range and derives edge tags from site metadata.

## Module queries

Rebuild older indexes with `bloodcg index .` to enable the module graph. Keep the working directory stable when indexing relative paths.

```sh
bloodcg graph                         # direct file edges, source and target separated by a tab
bloodcg deps src/main.ts              # transitive dependencies in breadth-first order
bloodcg dependents src/lib.ts         # reverse traversal
bloodcg cycle src/main.ts             # shortest cycle through this file, repeating the start
bloodcg diagnostics --limit 10        # counts plus source path and byte offset per binding
```

Use an exact indexed path or a unique suffix. Pass the returned decimal offset to `--cursor` for the next page. The same operations are available through MCP `bloodcg_query`. Set `name` to the file path, or `*` for graph and diagnostics, and provide `budget_tokens`.

Diagnostics distinguish missing relative modules, external or unmapped bare requests, unresolved bindings and ambiguous re-exports. Counts cover the whole index. A bare package may be intentionally outside the indexed tree. These are static lexer results. Dynamic dispatch, computed imports and compiler configuration can change the runtime graph. The page budget limits output. New indexes store deduplicated file pairs and diagnostics separately. Graph pages seek directly to their first pair. Transitive queries build traversal lists from the stored pairs. Older MOD1 indexes remain readable, with the original scan cost until rebuilt.

See [benchmark methodology and results](bench/peers/README.md).

## Possible dispatch targets

Build a fresh index, then run the optional TypeScript analyzer from the same working directory. It reads the index file list and current source on disk. Reindex after edits. Use trusted local indexes.

```sh
npm ci --prefix tools/dispatch --omit=dev --ignore-scripts
bloodcg index .
node tools/dispatch/dispatch.cjs .bloodcg/index.bin src/example.ts
```

Pass one or more indexed JS or TS files. Each JSON line describes a call by file, UTF-8 byte offset, line and expression. The analyzer reports candidate implementations in `possible` and signatures without bodies in `contracts`. Both are separate from native calls. Check `reasons`, `optional`, `unknown` and `truncated` before drawing conclusions. Each list is capped at 32. An empty list cannot establish that a call is dead.

This companion command uses TypeScript with a common Bundler configuration, without default libraries or automatic ambient types. It does not execute the indexed project. Explicit heritage is indexed across the program. Implicit structural matching stays local. Callback propagation also follows named imports of exported functions. Mutable aliases can follow the last direct assignment in the same block and remain marked unknown. Reassignment, runtime mutation, untyped external values, complex scopes and dynamic keys limit coverage. Native CLI and MCP queries retain their existing confirmed-edge format. See the [dispatch benchmark](bench/dispatch/README.md).

For a separate read-only MCP server, start `node tools/dispatch/mcp.cjs .bloodcg/index.bin` from the indexing directory. Call `dispatch` with `file` and a UTF-8 byte `offset` at the beginning of the call expression. Each request rebuilds the TypeScript program. Use the batch CLI for large scans. The reader loads the file table and paths directly from the index, leaving graph data on disk.

### Independent JS/TS flow analysis (experimental)

Run `node tools/dispatch/dispatch.cjs --flow .bloodcg/index.bin src/main.ts src/lib.ts` after indexing. This opt-in path uses TypeScript to parse syntax. Its own evaluator follows lexical bindings, relative named imports, calls, returns, receiver classes, aliases and writes. It never asks the TypeScript checker for targets. Include the caller file to propagate actual arguments into a callee. JSON lines contain possible targets with file and line information. An absent row or empty set means the analysis has no evidence. All rows remain marked unknown because evaluation is bounded. The default command and MCP still use the compiler-assisted implementation.

See the [evaluation and limitations](bench/dispatch/FLOW.md).

## Maintaining the project site

Build the landing page from its pinned Blood web workspace with `cd site && ./build.sh`. Copy its output to `docs/` with `rsync -a --delete --exclude /benchmarks/ target/site-dist/ ../docs/` from `site/`. Update the benchmark publication independently in `docs/benchmarks/`.
