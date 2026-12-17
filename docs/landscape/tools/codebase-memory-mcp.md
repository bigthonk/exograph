# codebase-memory-mcp

Looked at on 2026-12-03 (probe) and scored on 2026-12-04 and 2026-12-06. Version
0.12.1, the checksum-verified release binary for Linux arm64, in a container with no
network. MIT. About 49,600 stars on 2026-12-03; v0.12.1 was released on 2026-10-16.
Revised 2026-12-11: every statement below is from the project's own README at the tag
[`v0.12.1`][readme] or its repository at commit [`037ef42`][main] (`main` on
2026-12-04), read on 2026-12-11, or from the committed result files. Findings that
rested only on the unpublished probe were removed, except two measurements in which
Exograph comes off worse, which are marked. `../README.md` says how these pages were
made.

## What its own material says

- **What it is.** A local code index in one native binary, served over MCP, that
  "runs **100% locally and collects no telemetry**" ([README, v0.12.1][readme]).
- **It links services across repositories.** The `cross-repo-intelligence` mode is
  described as "Link services across indexed projects", with edges for HTTP, gRPC,
  GraphQL, tRPC, async and channel calls ([README, v0.12.1][readme]).
- **Its memory is one decision record per project.** "`manage_adr` persists
  architectural decisions across sessions"; the document "is stored with the index",
  and saving "changes the indexed decision document, not a file in your repository".
  `update` replaces the whole document. `delete_project` is "Remove a project and all
  its graph data" ([README, v0.12.1][readme], [README at `main`][main-readme]).
- **Sharing is a snapshot of the index.** "`.codebase-memory/graph.db.zst` is a
  zstd-compressed snapshot of the knowledge graph that lives next to your source",
  written only when asked for ([README, v0.12.1][readme]).
- **It has a browser UI on loopback.** For an MCP session, `--ui=true --port=9749`
  enables it at `http://127.0.0.1:9749` ([README, v0.12.1][readme]). The security notes
  list "CORS locked to localhost — graph UI only accessible from localhost origins"
  ([`SECURITY.md` at `main`][security]). On set 2 the UI was turned off.

## Set 2

`eval/compare/results/2026-12-06/cbm.json`: **47 exact**, 101,004 input tokens per
exact answer. 142 rows are of 2026-12-06 and 57 are kept from the 64-question sample of
2026-12-04. Sixteen of the kept rows were asked under the asker's earlier name, which
the tool does not use, and eleven in an earlier wording of the writer questions, on
which it scores 0 (`eval/compare/results/2026-12-06/README.md`).

| Group | Exact |
|---|---|
| Access | 18 of 36, all of them NOT_AVAILABLE where that is the expected answer |
| Authorship, chain, kind, owner | 0 of 38 |
| Read-set | 0 of 10 |
| As-of, current, supersession | 2 of 44, both NOT_AVAILABLE |
| History | 6 of 34 (history 2/29, history-past-state 4/5) |
| Code | 21 of 37 (code 15/15, code-cross-repo 6/6, fact-code 0/16) |

How it was set up (`eval/compare/system_cbm.py`): one container holding the eight
repositories and the index of all eight, built once in full mode; a fresh MCP server
for each question; the index-changing tools hidden and `manage_adr` read-only. **No
organisational memory was seeded**: one authorless document per project is not a place
for 529 writes by 18 writers. So every organisational question is unanswerable, and 20
of its 47 points are abstentions (`../matrix.md`, "Abstentions"). Its 27 real answers
cost 175,822 input tokens each.

It answered every code and code-cross-repo question.

## Seen only in the probe

The probe's output is not published, so these cannot be checked here. They are kept
because Exograph comes off worse in both.

- It indexed the eight repositories in about 6 s, against Exograph's 24 s, which also
  covers the history of 9,554 commits.
- Text search, symbols and callers answered in 0.01 to 0.03 s.

## Not tried

The npm and PyPI wrappers, other index modes, the file watcher, importing the shared
snapshot on another clone, the browser UI, and anything larger than this corpus.

## What it means for Exograph

This is the most widely adopted tool on the code side and it is quick. It is a code
index, and does not set out to be a memory for many writers: it has no authors, no
scopes and no place for what people and agents know. On the 21 code and
code-cross-repo questions of set 2 both tools answered all, at similar cost: 15,870
input tokens per answer on code and 19,651 across repositories for codebase-memory-mcp,
against Exograph's 15,605 and 13,988 (from the rows of the two result files). Exograph's
reason to exist is the memory beside the code, not a better code index.

[readme]: https://github.com/DeusData/codebase-memory-mcp/blob/v0.12.1/README.md
[main]: https://github.com/DeusData/codebase-memory-mcp/tree/037ef42bdbb906c0beb5fe47ad2f1a28aa59cd40
[main-readme]: https://github.com/DeusData/codebase-memory-mcp/blob/037ef42bdbb906c0beb5fe47ad2f1a28aa59cd40/README.md
[security]: https://github.com/DeusData/codebase-memory-mcp/blob/037ef42bdbb906c0beb5fe47ad2f1a28aa59cd40/SECURITY.md
