# Watchlist

Drafted 2026-12-03, before anything was installed or run. The nine tools marked **yes**
were then tried; their pages are under `tools/` and the comparison is `matrix.md`.
`README.md` says how these pages were made.

**What was checked.** Licence, stars, last push and latest release come from the GitHub
API on 2026-12-03 (dates are UTC). Where GitHub could not classify a licence, the licence
file was read. **What was not checked.** The "what it says it is" column is each
project's own description or a search-result summary of it. No documentation or code was
read, so every capability below is a claim.

Hands-on column: **yes** is the proposed set for the first review, **desk** means read
the documentation only, **no** means tracked for news.

## Shared and organisational memory

The closest group to `docs/VISION.md`.

| Tool | What it says it is | Licence | Latest release | Last push | Stars | Hands-on |
|---|---|---|---|---|---|---|
| [Krimto](https://github.com/krimto-labs/krimto) | Team memory for coding agents: Markdown in git, user, team and org levels, one MCP server across assistants | Apache-2.0 | none | 2026-06-02 | 7 | yes |
| [mcp-memory-service](https://github.com/doobidoo/mcp-memory-service) | Self-hosted memory backend for agent pipelines: REST and MCP, knowledge graph, OAuth | Apache-2.0 | v13.2.1, 2026-12-03 | 2026-12-03 | 2,181 | yes |
| [Agent-Memory-OS](https://github.com/yamantaka520/Agent-Memory-OS) | Local-first memory for agent teams: private, team and project access lists, federated sync, MCP | Apache-2.0 | v1.10.1, 2026-09-22 | 2026-10-01 | 10 | desk |
| [Recall](https://github.com/RecallWorks/Recall) | Self-hosted MCP memory for several agents, with claims and locks | MIT | v0.5.1, 2026-04-30 | 2026-06-16 | 8 | no |
| [memctl](https://github.com/memctl/memctl) | Shared memory for coding agents, scoped to project and organisation | Apache-2.0 | v0.1.0, 2026-02-28 | archived | 15 | no |

## Agent memory, built for one user or one application

The well-adopted memory layers. Whether any handles many authors and shared scopes is
the question for desk research.

| Tool | What it says it is | Licence | Latest release | Last push | Stars | Hands-on |
|---|---|---|---|---|---|---|
| [Graphiti](https://github.com/getzep/graphiti) | Real-time knowledge graphs for agents; facts are invalidated, not deleted | Apache-2.0 | mcp-v1.1.5, 2026-11-24 | 2026-12-04 | 33,288 | yes |
| [Cognee](https://github.com/topoteretes/cognee) | Memory platform for agents | Apache-2.0 | v1.6.11, 2026-11-26 | 2026-12-03 | 33,829 | yes |
| [Basic Memory](https://github.com/basicmachines-co/basic-memory) | Markdown notes as memory over MCP. Exograph reads its note conventions | AGPL-3.0 (run only, copy nothing) | v1.0.0, 2026-10-29 | 2026-12-03 | 4,827 | yes |
| [Mem0](https://github.com/mem0ai/mem0) | Drop-in memory layer for agents and applications | Apache-2.0 | ts-v3.3.1, 2026-09-25 | 2026-11-27 | 70,015 | desk |
| [claude-mem](https://github.com/thedotmack/claude-mem) | Captures what a coding agent does in a session and feeds it to later sessions | Apache-2.0 | v17.2.1, 2026-12-03 | 2026-12-03 | 121,605 | desk |
| [MemPalace](https://github.com/MemPalace/mempalace) | Memory system; publishes its own benchmark results | MIT | v3.12.0, 2026-11-12 | 2026-12-01 | 60,808 | desk |
| [GBrain](https://github.com/garrytan/gbrain) | One person's opinionated agent brain | MIT | v0.60.794.0, 2026-12-02 | 2026-12-04 | 33,857 | desk |
| [Supermemory](https://github.com/supermemoryai/supermemory) | Memory and context engine with an API | MIT | server-v0.0.9, 2026-10-12 | 2026-12-03 | 32,053 | no |
| [MemOS](https://github.com/MemTensor/MemOS) | Memory operating system for LLM agents | Apache-2.0 | v2.0.36, 2026-11-09 | 2026-12-03 | 12,572 | no |
| [Letta](https://github.com/letta-ai/letta) | Platform for stateful agents; runs the agent, not only its memory | Apache-2.0 | 0.16.8, 2026-05-14 | 2026-10-18 | 25,639 | no |

## Code understanding for agents

| Tool | What it says it is | Licence | Latest release | Last push | Stars | Hands-on |
|---|---|---|---|---|---|---|
| [codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp) | Local code intelligence: code, docs and infrastructure in one persistent graph, single binary | MIT | v0.12.1, 2026-10-16 | 2026-12-03 | 49,565 | yes |
| [Sourcebot](https://github.com/sourcebot-dev/sourcebot) | Self-hosted code search across many repositories for people and agents, with an MCP server | MIT licence file. Its changelog: from v5.0.0 MCP is under its enterprise licence, and from v6.0.0 a deployment must be registered and activated (see `tools/sourcebot.md`) | v6.1.3, 2026-11-30 | 2026-11-30 | 4,050 | yes |
| [GitNexus](https://github.com/abhigyanpatwari/GitNexus) | Code intelligence engine with no server | PolyForm Noncommercial 1.0.0 (a noncommercial licence: described here, not run) | v1.6.12, 2026-09-12 | 2026-12-03 | 49,049 | desk |
| [Serena](https://github.com/oraios/serena) | MCP toolkit for semantic code retrieval and editing through language servers | GPL-3.0-or-later for the application, MIT for SolidLSP (run only, copy nothing) | v2.1.0, 2026-10-19 | 2026-11-27 | 31,942 | desk |
| [cocoindex-code](https://github.com/cocoindex-io/cocoindex-code) | Embedded code search CLI and MCP server, syntax-based | Apache-2.0 | v0.2.44, 2026-11-25 | 2026-11-25 | 3,006 | desk |
| [Zoekt](https://github.com/sourcegraph/zoekt) | Trigram code search engine. A design source for Exograph's text index | Apache-2.0 | none | 2026-12-02 | 2,112 | yes |
| [Aider](https://github.com/Aider-AI/aider) | Terminal pair programmer; its repository map is a ranking idea Exograph borrows | Apache-2.0 | v0.86.0, 2025-08-09 | 2026-05-22 | 50,357 | no |
| [Open Aware](https://github.com/qodo-ai/open-aware) | Code research agent across repositories; private code needs the paid product | MIT | none | 2025-10-29 | 502 | no |

A Rust tool named knot, said to link dependencies across repositories, turned up in
search. Its repository was not found, so it is not listed.

## Company context through connectors

Permission-aware search over workplace tools. They answer "who may see what" and do not
claim code understanding.

| Tool | What it says it is | Licence | Latest release | Last push | Stars | Hands-on |
|---|---|---|---|---|---|---|
| [PipesHub](https://github.com/pipeshub-ai/pipeshub-ai) | Context layer for agents and enterprise search; permission-aware, cited answers | Apache-2.0 | v1.3.0, 2026-11-22 | 2026-12-04 | 4,182 | yes |
| [Onyx](https://github.com/onyx-dot-app/onyx) | AI platform with connectors, chat and agents | MIT outside the `ee` directories, which carry an enterprise licence | v5.2.0, 2026-12-03 | 2026-12-04 | 33,647 | desk |
| [Omni](https://github.com/getomnico/omni) | Self-hosted company agent; says it keeps each source's permissions | Apache-2.0 | v0.1.29, 2026-11-10 | 2026-11-27 | 836 | desk |
| [Halofy](https://github.com/halofyai/halofy) | Access and governance layer for agents: identity, policy, provenance | AGPL-3.0 (run only, copy nothing) | none | 2026-11-17 | 318 | desk |
| [Verity](https://github.com/RunAlphaLoop/verity) | Permission-aware shared context for enterprise agents | Apache-2.0 | none | 2026-12-01 | 7 | no |
| [Sylph](https://github.com/getnao/sylph) | Template repository for a company brain | No licence GitHub can detect | none | 2026-05-21 | 224 | no |
| [Scout](https://github.com/Privy/scout) | Company brain | Apache-2.0 | none | 2026-08-05 | 0 | no |

## Closed products, tracked for direction

Desk research only. Everything here is from search-result summaries and is unverified.

| Product | Why it matters | Not yet checked |
|---|---|---|
| GitHub Copilot Memory | Reported as memory scoped to a repository, shared by everyone with access, each fact citing code. The nearest thing found to shared memory tied to code | Current retention rule; what the 2026-10-28 "GitHub intelligence" announcement adds |
| Claude Code | Shared instructions travel in the repository; automatic memory is local to a machine | Whether organisation-wide memory sync has shipped; one third-party page says so |
| Sourcegraph MCP | Search across repositories, commits and diffs for agents. The public repository has been a snapshot since 2024, when development moved to a private one | Current tool list |
| Cursor, Windsurf, Devin | Team memory or knowledge features | Not researched at all |

## A first reading, before any research

**Superseded on 2026-12-03 by the hands-on results in `hands-on.md` and `tools/`.** Two
parts of it were wrong: PipesHub does have a code graph, and Cognee, which this reading
did not mention, has both access control and a code graph. It is kept as a record; one
phrase judging a project's adoption was removed on 2026-12-11.


From descriptions alone, nothing on this list claims all of: code understanding, git
history, shared memory with many authors, and access control. The pieces exist apart.
Krimto has the memory shape (Markdown in git, user to team to org) with no code
understanding. codebase-memory-mcp has code and wide adoption with
no stated sharing model. PipesHub and Onyx have permissions with no code understanding.
The nearest whole is Copilot Memory, which is closed and tied to one forge. This is a
reading of descriptions, and the first review exists to test it.

## Proposed hands-on set

Nine, plus the plain grep-and-read agent as the baseline: Krimto, mcp-memory-service,
Graphiti, Cognee, Basic Memory, codebase-memory-mcp, Sourcebot, PipesHub and Zoekt.
Sourcegraph was asked for on 2026-12-03; Zoekt is the part of it that is still open.
`hands-on.md` says how each is driven and gives the test plan.
