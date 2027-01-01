---
name: bloodcg
description: Answer structural questions about a TypeScript/JavaScript repo from a local pre-built code graph instead of grep. Use when a task needs definitions, callers, callees, call chains, blast radius, or every reference of a symbol. Requires a `bloodcg` binary and a `.bloodcg/index.bin` built for the current tree.
---

# bloodcg

Local code-graph index. One binary, no server, no daemon, no language server. Index once, then get
**pointer rows** — symbol, file, byte offset, edge kind, resolution tier — never matching text.

> **Not compiler-verified.** Edges are lexer-derived and name/FQN-matched. Every response says so on
> its own line. Treat a `callers` answer as a strong hint about a call graph, not as a type-checked
> fact. Use it to decide *what to read*, then read it.

## When to use it, and when not to

| Need | Use |
|---|---|
| Where is `X` defined | `bloodcg def X` |
| Who calls `X` | `bloodcg callers X` |
| What `X` calls | `bloodcg callees X` |
| Both directions at once | `bloodcg context X` |
| One direction, chosen at query time | `bloodcg refs X --direction callers\|callees` |
| Names matching a prefix | `bloodcg names --prefix foo` |
| Is the index healthy / how big | `bloodcg stats` |
| A string literal, comment, log message, config key | **`grep`** — bloodcg does not index text |
| A file you already know the path of | read the file |
| A symbol the index has never seen | re-index first: files added after indexing are invisible |

## The three habits that matter

**1. Always pass a budget.** Responses are capped at `min(4096, 4*budget)` bytes — or at the mandatory
envelope, when that is larger. The point of bloodcg is a bounded answer, so ask for what you need and
let it paginate.

```
bloodcg callers parse --budget 300 --brief
```

**2. Read the counters before the rows.** Every answer carries its truncation state. Ignoring it is how
an agent reports one page as the whole answer. The shape to look for:

```
total=6 returned=2 truncated=true remaining=4 cursor=4:2
```

`truncated=true` means **the answer is not complete** — continue with `--cursor 0:50` or raise
`--limit`, or accept that you are sampling. `stale=true stale_files=N` means N files changed since
the index was built, so edges touching them may be wrong: re-run `bloodcg index .`.

**3. Reach for `--brief` after the first call.** A full response leads with a constant preamble — the
not-compiler-verified note, the position encoding, the index size, the re-index hint — plus per-page
debug counters. `--brief` drops those and keeps the truncation line. **It drops the note and the
re-index hint, so this skill has to carry them, and this section does.**

## What an answer looks like

Real output, `bloodcg callers parse --limit 2`, run against an index of zod:

```
bloodcg callers parse
note: edges are lexer-derived and name/FQN-matched; NOT compiler-verified
position_encoding: byte_offset (offsets into the exact hashed bytes)
index: 528 files / 4750 symbols / 8274 edges
edge_kinds=calls
total=6 returned=2 truncated=true remaining=4 cursor=4:2
page_rows=2 body_rows=4
files_touched=2 rehashed=2 stale=false stale_files=0
scope: files added after indexing are invisible; re-run bloodcg index
edges_of_other_kinds=4 (not shown; pass kinds=all to include them)
returned_counts=result_rows
unresolved_sites=849 shown=2
row_prefix=edge calls tier=resolved via=same-file-unique  (omitted by identical rows)
d=/abs/path/to/zod/packages/zod/src/
f0=v4/core/parse.ts
---
from=_encode@f0:8905 to=parse@f0:1445..1517
from=_decode@f0:9429 to=parse@f0:1445..1517
```

Read it in this order:

1. `truncated=true remaining=4 cursor=4:2` — the answer is incomplete. Continue or widen.
2. `edges_of_other_kinds=4 (not shown)` — non-call edges exist; `--kinds all` includes them.
3. `unresolved_sites=849` — call sites with no matching declaration. Normal, not "unused".
4. `d=` then `fN=` build the paths; a row is `from=<sym>@<file>:<offset>` and
   `to=<sym>@<file>:<start>..<end>`. **Offsets are byte offsets, not line numbers** — read a window
   around them rather than counting lines.
5. `via=` records how the edge resolved (`same-file-unique`, `member-abstain`, …) and `tier=` is
   `resolved`, `name-matched`, `possible` or `dynamic`. A `site` row with no `from=` is a call site
   whose caller was not resolved.

A miss is explicit and tells you what to do instead:

```
not found: isString
index has 4750 symbols in 528 files; nothing declares that name
try: bloodcg find <exact-simple-name>  |  grep -rn 'isString' .
```

`--kinds calls` is the default; `all` widens to `value_ref`, `type_ref`, `import_binding`, `reexport`.

## MCP

`bloodcg mcp --index .bloodcg/index.bin` serves stdio MCP with **one listed tool** and three
unlisted aliases:

- `bloodcg_query` — `{op, name, budget_tokens, limit?, cursor?, kinds?, brief?}`.
  `op` is `find|def|callers|callees|context`. **`budget_tokens` is required**, 1..1024.
  `refs`, `names` and `stats` are CLI-only.
- `bloodcg_find` / `bloodcg_callers` / `bloodcg_callees` — same object minus `op`; `budget_tokens`
  optional, defaults to 1000.

One listed tool is deliberate: a permissive schema plus narrow aliases costs the agent a fraction of
the fixed context of several large tools.

## Failure modes

| Symptom | Meaning | Action |
|---|---|---|
| `no usable index at …` | never indexed, or path wrong | `bloodcg index .` |
| `index footer seal mismatch; refusing to answer` | index corrupted/truncated (with `--verify-full`) | rebuild |
| `budget_too_small` | next row exceeds the budget | raise `--budget`, don't conclude "no results" |
| `ambiguous:` line | several declarations match the name | disambiguate by file, or `bloodcg def` each candidate |
| `unresolved_sites=N` | N call sites had no matching declaration | expected for dynamic/imported/external calls; do not read as "unused" |
| A symbol you know exists is missing | added after indexing, or a lexer blind spot | `bloodcg index .`, then fall back to `grep` |

Known lexer blind spots: JSX element usage, decorators, and template-literal interpolations are not
reliably resolved. When one of those is the answer you need, verify with `grep` before you rely on it.
