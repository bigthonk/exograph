# Zoekt

Looked at on 2026-12-03 (probe) and scored on 2026-12-06. Image
`ghcr.io/sourcegraph/zoekt:latest`; the source was at commit [`d3b208e`][repo] on the
probe date. Apache-2.0. About 2,100 stars on 2026-12-03, and no tagged release. This is
the open search engine under Sourcegraph, which was not run. Revised 2026-12-11: the
statements about what Zoekt is are from its own README at that commit; the measurements
are from the probe, whose output is not published, and are marked. `../README.md` says
how these pages were made.

## What its own material says

- **What it is.** "Zoekt is a text search engine intended for use with source code."
  It "supports fast substring and regexp matching on source code, with a rich query
  language that includes boolean operators", and ranks "using a combination of
  code-related signals like whether the match is on a symbol" ([README][readme]).
- **How it is used.** Through commands that index repositories and search them, or
  through an index server and web server "which support syncing repositories from a
  code host and searching them through a web UI or API" ([README][readme]). The README
  describes no MCP server.

## Set 2

`eval/compare/results/2026-12-06/zoekt.json`, one run of 199 questions on 2026-12-06:
**42 exact**, 12,818 input tokens per exact answer.

| Group | Exact |
|---|---|
| Access | 18 of 36, all of them NOT_AVAILABLE where that is the expected answer |
| Authorship, chain, kind, owner | 0 of 38 |
| Read-set | 0 of 10 |
| As-of, current, supersession | 2 of 44, both NOT_AVAILABLE |
| History | 1 of 34 |
| Code | 21 of 37 (code 15/15, code-cross-repo 6/6, fact-code 0/16) |

How it was set up (`eval/compare/system_zoekt.py`): **the adapter was written for this
evaluation**, because Zoekt has no MCP server. It exposes the web server's
`POST /api/search` as one tool, passes the query through unchanged, and lays out the
reply as `<repo>/<path>:<line>: text` in Zoekt's own ranking order. The tool's
description summarises Zoekt's query language. A different adapter could score
differently. One shard per repository, default branch, with ctags symbols.

It answered every code and code-cross-repo question, at the lowest cost of any system:
2,665 input tokens per answer on code and 2,506 across repositories, against the plain
agent's 2,879 and 5,317 and Exograph's 15,605 and 13,988 (from the rows of the result
files). It stores no memory and was given no history tools, so 20 of its 42 points are
abstentions (`../matrix.md`, "Abstentions").

## Seen only in the probe

The probe's output is not published, so these cannot be checked here. They are kept
because Exograph comes off worse in the first.

| What | Measured |
|---|---|
| Index wall time, all eight repositories, one branch each | 2 s |
| Index size on disk | 76 MB |

These are not like-for-like with Exograph's figures in `docs/EVAL.md` (about 24 s for a
full rebuild): Exograph's index also holds references and the history of 9,554 commits,
and Zoekt's holds neither.

## Not tried

Multiple branches, incremental indexing, ranking quality, and any corpus larger than
the eight repositories.

## What it means for Exograph

Zoekt is the speed, size and token reference for text search over code. It does not
set out to index history or to hold memory, and Exograph does not set out to beat it at
text search.

[repo]: https://github.com/sourcegraph/zoekt/tree/d3b208e5cdb0eb319522b29b777a8bd14905731d
[readme]: https://github.com/sourcegraph/zoekt/blob/d3b208e5cdb0eb319522b29b777a8bd14905731d/README.md
