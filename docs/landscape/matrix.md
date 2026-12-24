# Comparison matrix

Written 2026-12-06, revised 2026-12-11; Exograph's set-2 rows revised 2026-12-18. Exograph against the nine tools looked at in
this landscape (Basic Memory, mcp-memory-service, Graphiti, Cognee, Krimto, PipesHub,
codebase-memory-mcp, Sourcebot and Zoekt), with Sourcegraph listed as not run, and the
plain agent the evaluation uses as its baseline. Further candidates (Mem0, Letta, Zep, the
OpenMemory projects, native assistants, vector retrieval and an agent with a shell) are in
[eligibility.md](eligibility.md); none of them has been scored.

## How this page was made, and how to check it

- **Probes.** On 2026-12-03 each tool was installed and tried by an AI agent working to
  a written brief. Before this revision three probe reports (codebase-memory-mcp, Cognee,
  mcp-memory-service) had some findings checked against their saved output; the pages
  record no other check by hand. The probes' transcripts and notes are not
  published.
- **Scores.** Between 2026-12-04 and 2026-12-06 each tool was scored on comparison set
  2 (`../EVAL.md`) through the adapters in `eval/compare/`. The result files are in
  `eval/compare/results/`, and every score and token figure on this page can be
  recomputed from them with no model and no network:
  `python3 eval/compare/report.py eval/compare/results/2026-12-06 --check`. Recomputed
  on 2026-12-11: every figure below came out as printed here. On 2026-12-18 Exograph
  alone was run again, after its tool descriptions were shortened (contract row 97);
  its rows are in `eval/compare/results/2026-12-18/` and recompute with the same command
  on that folder. Nothing of the other tools changed, so their rows stand.
- **Statements about the other tools.** On 2026-12-11 an AI agent checked each
  statement about a named project against that project's own public material (README,
  documentation, source, licence, changelog) at the version or commit named. A statement
  that material supports is given as documented behaviour, with its link on the tool's
  page under `tools/`. A statement that only an unpublished probe supported was removed
  or reduced to the scores. A few probe measurements in which Exograph comes off worse
  are kept and marked as such.
- **Corrections.** A project's maintainers know their tool better than a one-day probe
  does. Corrections are welcome through this repository's issue tracker and will be
  made with the date.

## 1. What each tool is

Licence, release and date are from each project's repository, read on 2026-12-03.
"Needs a model key" and "Telemetry" are what the project's own material says; the
links are on each tool's page.

| Tool | What it is | Version looked at | Licence | Runs as | Needs a model key | Telemetry, as documented |
|---|---|---|---|---|---|---|
| **Exograph** | Memory server over Markdown vaults in git, with the code and its history beside them | Capability cells: the tree of commit `c6fca0a`. Set 2: commit `6bc1419` (2026-12-18); earlier, the build of pull request #10 (commit not recorded by the run) | Apache-2.0 | One Rust binary; MCP over stdio, or HTTP with credentials (preview) | No; no model and no embeddings inside | None in the source; the only network use is `git fetch`. Not traced on the wire |
| [Basic Memory](tools/basic-memory.md) | Markdown notes as memory over MCP, with semantic search | 1.0.0 | AGPL-3.0 | Python package, MCP over stdio | No | Cloud promotion and cloud sign-in events, sent unless `BASIC_MEMORY_NO_PROMOS=1` is set |
| [mcp-memory-service](tools/mcp-memory-service.md) | One memory store shared by agents, with semantic search | 13.2.1 | Apache-2.0 | Python package; MCP over stdio or HTTP, REST, dashboard | No; a local embedding model | Not documented. It advertises itself on the local network by default (`MCP_MDNS_ENABLED`) |
| [Graphiti](tools/graphiti.md) | Temporal knowledge graph built by a model from text episodes | graphiti-core 0.32.1, MCP server 1.1.5 | Apache-2.0 | Python library with reference MCP and REST servers, a graph database and an embedder | Yes: OpenAI by default for inference and embedding | On by default (PostHog); `GRAPHITI_TELEMETRY_ENABLED=false` turns it off |
| [Cognee](tools/cognee.md) | Knowledge graph and code graph with users and tenants | 1.6.11 | Apache-2.0 | API server and an MCP server | No for ingestion and retrieval in the Docker image; yes for generated answers | On unless `TELEMETRY_DISABLED` is set |
| [Krimto](tools/krimto.md) | Team memory: Markdown facts in git with user, team and org scopes | 0.2.46 (probe), 0.2.47 (set 2) | Apache-2.0 | Node server (`npx`) and git; MCP over stdio or HTTP | No | Off by default |
| [PipesHub](tools/pipeshub.md) | Workplace search over documents and connectors, with a code graph | 1.3.0 | Apache-2.0, with an enterprise licence for `ee` folders | Docker Compose: the application with a graph database, a vector store, MongoDB and Redis | Yes: an LLM and an embedding model | On by default at `main` on 2026-12-03; `TELEMETRY_COLLECTION_FLAG` turns it off |
| [codebase-memory-mcp](tools/codebase-memory-mcp.md) | Local code index with one decision document per project | 0.12.1 | MIT | One native binary, MCP over stdio; an optional browser UI on `127.0.0.1:9749` | No | None, per its README |
| [Sourcebot](tools/sourcebot.md) | Code search over many repositories, with an MCP server | v4.17.4 run; v6.1.3 was the latest | MIT licence file; from v6.0.0 a deployment must be registered and activated, and from v5.0.0 MCP is under the enterprise licence | Docker Compose; MCP over HTTP | No | v6: disabled only when the licence includes it. v4.17.4: not checked against its documentation |
| [Zoekt](tools/zoekt.md) | Trigram code search engine | image `ghcr.io/sourcegraph/zoekt:latest`; source at `d3b208e` in the probe | Apache-2.0 | One Docker image or Go commands; web UI and JSON API | No | Not checked |
| Sourcegraph | Code intelligence platform | not run | The public repository is a snapshot under its enterprise licence; development moved to a private repository | Hosted or self-hosted product | n/a | n/a |
| Plain agent (baseline) | The same model with grep, file reads, directory listings, read-only git and a folder of notes | `Baseline` in `eval/compare/systems.py` | n/a | Four tools, no shell | No | n/a |

Sourcegraph was **not run**: the README of
[sourcegraph-public-snapshot](https://github.com/sourcegraph/sourcegraph-public-snapshot)
says development "transitioned to a private monorepo", and the current product was
not tried. Zoekt, the open engine underneath, stands in for its search.

### How each tool was run on set 2

One place for what a reader needs to judge the comparison. The scoring agent was the
same for every system: one agent loop (`eval/compare/agent.py`), `claude-opus-5-5` at
low effort, 24 turns at most, every tool result cut to 12,000 characters. Each result
file records the model and the effort.

| System | Version run | Latest release when checked (2026-12-03) | Model and embedder the tool itself used | Adapter and seeder (in `eval/compare/`) | Rows, by date |
|---|---|---|---|---|---|
| Exograph | Commit `6bc1419`, with the shorter tool descriptions. The 2026-12-06 run was the build of pull request #10 and did not record its commit | n/a | None | `ExographV2` in `systems.py`; `seed2.py` | 199 of 2026-12-18, on the run directory and questions of 2026-12-06 |
| Plain agent | `Baseline` in `systems.py`: `list_dir`, `grep`, `read_file`, read-only `git`. No shell | n/a | None | The same file | Four partial runs, 2026-12-04 to 2026-12-05 |
| Cognee | 1.6.11; `cognee-mcp` image `main-f63e43e` | v1.6.11 (2026-11-26) | Claude Haiku for extraction and for its answers, per the run notes; not in the committed files | `system_cognee2.py`, `seed_cognee2.py` | 150 rebuilt from the log of a run that stopped, 49 from a second run, both 2026-12-06 |
| PipesHub | 1.3.0 | v1.3.0 (2026-11-22) | `claude-haiku-5-5` for indexing; `all-MiniLM-L6-v2` embeddings, local | `system_pipeshub2.py`, `pipeshub2/` | 199 of 2026-12-06 |
| Basic Memory | 1.0.0 | v1.0.0 (2026-10-29) | No LLM; `bge-small-en-v1.5` embeddings, local | `system_basic_memory.py`, `seed_basic_memory.py` | 199 of 2026-12-06 |
| Krimto | 0.2.47 from npm (its health check reports 0.2.46) | No GitHub release; npm 0.2.47 | None | `system_krimto.py`. Its seeder is not committed | 142 of 2026-12-06, 57 of 2026-12-04 |
| mcp-memory-service | 13.2.1 | v13.2.1 (2026-12-03) | No LLM; `all-MiniLM-L6-v2` embeddings, local | `system_mms.py`, `seed2_mms.py` | 199 of 2026-12-06 |
| Sourcebot | v4.17.4 (released 2026-05-30) | **v6.1.3 (2026-11-30)** | None | `system_sourcebot.py` | 199 of 2026-12-06 |
| Graphiti | graphiti-core 0.32.1, reference MCP server 1.1.5 | mcp-v1.1.5 (2026-11-24) | Claude Haiku for extraction; `nomic-embed-text` embeddings, local, in place of its OpenAI default | `system_graphiti.py`, `seed_graphiti.py` | 199 of 2026-12-06 |
| codebase-memory-mcp | 0.12.1 | v0.12.1 (2026-10-16) | No LLM | `system_cbm.py`. Nothing was seeded | 142 of 2026-12-06, 57 of 2026-12-04 |
| Zoekt | The image as pulled on 2026-12-06 | No releases | None | `system_zoekt.py`: **an adapter written for this evaluation**, since Zoekt has no MCP server | 199 of 2026-12-06 |

What follows from that table:

- **One tool was not run at its latest version.** Sourcebot v6 answers nothing until
  the deployment is registered and activated, and from v5.0.0 MCP is under its
  enterprise licence (`tools/sourcebot.md`), so the newest release whose MCP server
  ran without either, v4.17.4, was used. It is six months older than v6.1.3.
- **Three tools indexed with a smaller model than the scoring agent.** Cognee,
  PipesHub and Graphiti were given Claude Haiku for their own extraction, and Cognee
  for its own answers, while the agent asking the questions was `claude-opus-5-5`. A
  stronger model inside those tools might score higher. Their own model tokens are not
  in the result files and not in any figure below.
- **Graphiti ran with a local embedder** in place of its OpenAI default.
- **Not every file is one run of one question set.** The plain agent's file is four
  partial runs. Krimto's and codebase-memory-mcp's each keep 57 rows from the
  64-question sample of 2026-12-04. Cognee's holds 150 rows rebuilt from a run log,
  with no cached-token count. Sixteen code and history rows each of the plain agent and
  of codebase-memory-mcp were asked as `alice`, the asker's name before the set changed
  it to `amara`; neither system uses the asker's identity. Eleven kept
  codebase-memory-mcp rows were asked in an earlier wording of the writer questions; it
  scores 0 on all eleven. Every file holds the same 199 question ids and the same
  expected answers. `eval/compare/results/2026-12-06/README.md` gives the rows.
- **The commit of the 2026-12-06 Exograph run is not recorded.** `exograph2.json` was
  written 41 seconds before pull request #10 was merged as `e1e8259`; that does not show
  which commit the binary was built from, or when. The 2026-12-18 runs record theirs
  (`eval/compare/results/2026-12-18/README.md`).
- **One run per question.** No variance was measured. A single question can flip
  between runs.
- **Exograph's contract and the question set were designed by the same project**, and
  fixes were found on this set before the runs ("Set-up handicaps" below).
- **Comparison set 3**, the harder set, has not been seeded or run (`../EVAL.md`).

### What each tool does

For Exograph, the cells are what its tests and set 2 measure. For the other tools, a
cell says what the project's own material documents, with the link on the tool's page,
or what set 2 scored, or **not compared** where only an unpublished probe spoke to it.
A cell is not a claim that a tool cannot do something its documentation does not
mention.

| Tool | Indexes code | Git history | Who wrote it; person or agent | Read-set | Supersession and time | Scopes and access |
|---|---|---|---|---|---|---|
| **Exograph** | Yes: text, symbols, references and callers in 10 languages, matched by import and name, not by a compiler | Yes: log, blame, pickaxe, any file at any commit; 34/34 on set 2 | Yes, every line, with the identity chain ("agent for person"); from start-up flags over stdio (trusted local, not proved), from the credential over HTTP. Kind and owner questions 16/16 | Yes: each write records what the writer was served first; 10/10 | Yes: `[supersedes]` naming the replaced line, `@effective` dates, current by default, as-of on request; 44/44 | A vault per org, team, person and agent; refusals checked as each identity (54/54 with `access2.py`). Hosted mode is untested in a real deployment. Over stdio the identity is a flag and the files are readable on disk |
| Basic Memory | Not documented; no repository was given to it on set 2 (0 of 71 code and history questions) | Not documented | Set 2: 35/38, from the writer and chain the seeder wrote into each note | Set 2: 0/10; the seeder had nowhere to record one | Set 2: 44/44, with closed `@effective` intervals written by the seeder | The local version is one user's files; shared team workspaces are its cloud product. On set 2 the adapter gave each asker only the folders it may read |
| mcp-memory-service | Ingests documents (PDF, Word, text, Markdown, JSON, CSV), not source files | Not documented | The agent id is, in its source's words, "an authorship attribution signal, not an authentication or authorization credential"; the caller supplies it | Set 2: 0/10 | Semantic deduplication is on by default and refuses a new memory more than 0.85 similar to one stored in the last 24 hours; a `supersede` mode stores it and marks the old one superseded. Set 2, seeded with deduplication off: 42/44 | HTTP needs a credential unless anonymous access is switched on, as the README's quick start for agent pipelines does. OAuth scopes can be limited to a store, which set 2 used |
| Graphiti | Not documented | Not documented | Set 2: 4/38 | Set 2: 0/10 | Its README: each fact "has a validity window: when it became true, and when (if ever) it was superseded", worked out by its model. Set 2: 22/44 | Its README: the reference servers "have no authentication, no authorization", and "Any caller can read, change, or delete data in any `group_id`"; it describes them as reference implementations, not production deployments. On set 2 the adapter chose the groups each asker may read |
| Cognee | A code graph searched with `code_search`; set 2 code group 24/37 | Not documented; set 2: 0/34 | Set 2: 35/38, from the writer and chain the seeder wrote into each text | Set 2: 0/10 | Set 2: 40/44 | Its README: the API "defaults to multi-tenant mode and every `/api/v1` call requires an authenticated user"; the MCP server's default direct mode uses the library with local databases |
| Krimto | Not documented | Its own notes are committed to git by the server in batches | One author field, set by the server from the caller's key. Set 2: 13/38 | Set 2: 0/10 | A `supersede` tool; set 2: 41/44 | Its README: "an API server enforces who can read and write each scope (`user` / `team` / `org`)". Set 2 access: 29/36. Sync over a shared git remote was not tried |
| PipesHub | A code graph; set 2 code group 21/37 | Set 2: 0/34 for repositories pushed from disk | Set 2: 26/38 | Set 2: 0/10 | Set 2: 41/44, with `Date:` and `Supersedes:` lines written by the seeder | Its README: "Every tool call is filtered by the asking user's permissions". Set 2 access: 27/36 |
| codebase-memory-mcp | Yes; its cross-repository mode links service calls (HTTP, gRPC, GraphQL, tRPC, async, channel). Set 2 code and code-cross-repo: 21/21 | Set 2: 6/34 | Nothing was seeded: it keeps one decision document per project | n/a | n/a | No identities documented |
| Sourcebot (v4.17.4) | Yes: set 2 code and code-cross-repo 21/21 | Yes: set 2 history 34/34 | n/a: stores nothing | n/a | n/a | One key was used for every asker on set 2 |
| Zoekt | Text and regular-expression search with symbol ranking; set 2 code and code-cross-repo 21/21 | Set 2: 1/34 | n/a | n/a | n/a | None |
| Plain agent | grep and file reads; 37/37 | `git log`, `git blame`, `git show`; 33/34 | From the notes' git commits (one per write, by its writer) and the organisation file; 38/38 | 0/10: no record of reads exists for it to find | From commit dates; 43/44 | None: it can read every note, and it is not told the access rules; 29/36 |

What no other tool scored on: what a writer had read (0 of 10 for every other system).
What others do as well or better than Exograph:

- **Access control from a credential.** Krimto, Cognee over its API and PipesHub all
  document it and were run with it on; mcp-memory-service was run with OAuth scopes
  for each store.
- **Code indexing speed.** In the probes, whose output is not published,
  codebase-memory-mcp indexed the eight repositories in about 6 s and Zoekt in about
  2 s, against Exograph's 24 s, which also covers 9,554 commits of history.
- **Semantic search**, which Exograph does not have and Basic Memory,
  mcp-memory-service, Graphiti, Cognee and PipesHub document.
- **Tokens.** The plain agent, Zoekt and Krimto all cost less per exact answer (below).

Rebuilding from the source of truth is a standing check for Exograph (`../EVAL.md`:
delete the index, rebuild, identical answers). For the other tools it was tried only in
the probes and is not compared here.

## 2. Performance on comparison set 2

Set 2: an invented organisation of 12 people, 6 agents and 4 teams, 529 writes over a
year with no date in any text, and 199 questions in sixteen classes over it and the
eight public repositories. Answers are scored by exact match with no model as judge.
"Input tokens" counts every input token of the scoring agent, cached reads included
(as `agent.py` counts them), divided by the number of exact answers.

Classes are grouped as follows:

| Group | Classes | Questions |
|---|---|---|
| Access | access-person, access-delegated, access-autonomous | 36 |
| Authorship | authorship, chain, kind, owner | 38 |
| Read-set | read-set | 10 |
| Time | as-of, current, supersession | 44 |
| History | history, history-past-state | 34 |
| Code | code, code-cross-repo, fact-code (tickets about real symbols, so half memory) | 37 |

### Totals, full set (199)

From `eval/compare/results/2026-12-06/`, except the first Exograph row, which is from
`eval/compare/results/2026-12-18/`. Tool calls, output tokens and seconds are the
scoring agent's, summed over the 199 questions; seconds include the tool's own time to
answer.

| System | Result file | Exact of 199 | Input tokens per exact answer | Tool calls | Output tokens | Seconds |
|---|---|---|---|---|---|---|
| **Exograph** | `2026-12-18/exograph2.json` | **199** | 20,562 | 423 | 90,963 | 1,448 |
| Exograph, 2026-12-06 build | `exograph2.json` | 198 | 21,869 | 416 | 90,067 | 1,433 |
| Plain agent | `baseline.json` | 180 | 7,011 | 468 | 79,213 | 1,362 |
| Cognee | `cognee2.json` | 127 | 42,590 | 656 | 99,129 | 4,082 |
| PipesHub | `pipeshub2.json` | 115 | 115,146 | 590 | 97,277 | 1,824 |
| Basic Memory | `basic-memory.json` | 115 | 62,328 | 649 | 98,633 | 1,863 |
| Krimto | `krimto.json` | 83 | 21,465 | 476 | 73,411 | 1,441 |
| mcp-memory-service | `mms.json` | 83 | 98,108 | 1,010 | 140,377 | 2,293 |
| Sourcebot | `sourcebot.json` | 75 | 51,061 | 390 | 67,871 | 1,278 |
| Graphiti | `graphiti.json` | 51 | 200,275 | 623 | 114,350 | 5,396 |
| codebase-memory-mcp | `cbm.json` | 47 | 101,004 | 425 | 68,352 | 1,308 |
| Zoekt | `zoekt.json` | 42 | 12,818 | 199 | 40,918 | 803 |
| Sourcegraph | not run | | | | | |

The 2026-12-18 row is the build with the shorter tool descriptions. Run beside it the
same evening, the build before them (`2026-12-18/exograph2-main.json`) also scored 199
of 199, at 22,450 input tokens per exact answer: the shorter descriptions cost 8.4% fewer
tokens per exact answer and no accuracy. Both runs used the questions and the run
directory of 2026-12-06.

On 2026-12-06, Exograph's earlier full run of the day (`exograph2-wave3.json`) scored 199 of 199
at 21,663 input tokens per exact answer (4,311,031 in all). The later build missed
g041, a chain question about a line a person wrote directly: the model answered
NOT_AVAILABLE, which the question's wording allowed. The chain questions have since
been reworded (`../EVAL.md`); two chain-only runs on the reworded set scored 10 of 10
each (`exograph2-chain-reworded-run1.json`, `-run2.json`). The other tools were run on
the earlier wording.

Set-up time, CPU and each tool's own model use were recorded in run notes that are not
published, and are left out of this page.

### By question group, full set (199)

Each cell: exact answers, then input tokens per exact answer (n/a when none was exact).

| System | Access (36) | Authorship, chain, kind, owner (38) | Read-set (10) | As-of, current, supersession (44) | History (34) | Code (37) | **Total (199)** | Input tokens in all |
|---|---|---|---|---|---|---|---|---|
| **Exograph** | 36 · 27.1k | 38 · 13.9k | 10 · 22.4k | 44 · 14.9k | 34 · 23.3k | 37 · 24.7k | **199 · 20.6k** | 4.09M (2.44M cached) |
| Exograph, 2026-12-06 build | 36 · 26.8k | 37 · 15.5k | 10 · 27.1k | 44 · 16.1k | 34 · 24.8k | 37 · 26.3k | 198 · 21.9k | 4.33M (2.60M cached) |
| Plain agent | 29 · 7.1k | 38 · 7.8k | 0 · n/a | 43 · 9.3k | 33 · 3.1k | 37 · 4.2k | **180 · 7.0k** | 1.26M (0.75M cached) |
| Cognee | 28 · 13.2k | 35 · 13.3k | 0 · n/a | 40 · 12.3k | 0 · n/a | 24 · 77.6k | **127 · 42.6k** | 5.41M (cached not known for 150 rows) |
| PipesHub | 27 · 61.5k | 26 · 74.8k | 0 · n/a | 41 · 43.7k | 0 · n/a | 21 · 173.3k | **115 · 115.1k** | 13.24M (9.70M cached) |
| Basic Memory | 36 · 39.3k | 35 · 35.7k | 0 · n/a | 44 · 30.8k | 0 · n/a | 0 · n/a | **115 · 62.3k** | 7.17M (5.29M cached) |
| Krimto | 29 · 10.8k | 13 · 45.0k | 0 · n/a | 41 · 10.4k | 0 · n/a | 0 · n/a | **83 · 21.5k** | 1.78M (1.11M cached) |
| mcp-memory-service | 28 · 38.5k | 13 · 163.7k | 0 · n/a | 42 · 34.1k | 0 · n/a | 0 · n/a | **83 · 98.1k** | 8.14M (6.19M cached) |
| Sourcebot | 18 · 22.4k | 0 · n/a | 0 · n/a | 2 · 257.1k | 34 · 51.7k | 21 · 30.3k | **75 · 51.1k** | 3.83M (2.55M cached) |
| Graphiti | 24 · 83.8k | 4 · 864.3k | 0 · n/a | 22 · 99.9k | 0 · n/a | 1 · 1.35M | **51 · 200.3k** | 10.21M (6.82M cached) |
| codebase-memory-mcp | 18 · 48.4k | 0 · n/a | 0 · n/a | 2 · 509.9k | 6 · 180.1k | 21 · 38.6k | **47 · 101.0k** | 4.75M (3.10M cached) |
| Zoekt | 18 · 4.9k | 0 · n/a | 0 · n/a | 2 · 62.0k | 1 · 105.7k | 21 · 4.6k | **42 · 12.8k** | 0.54M (0.25M cached) |

Cognee's first full run stopped at g096 when the API credit of the evaluation ran out.
Its 150 answered rows were rebuilt from the run log, which records input tokens but not
cached reads; the other 49 questions were run after the top-up. No question was asked
twice. Both logs are beside the result file.

### Abstentions

Twenty questions expect NOT_AVAILABLE: 18 refusals in the access classes (6 in each)
and 2 as-of questions about a time before anything was recorded. A tool with no
organisational memory answers NOT_AVAILABLE to everything it cannot find, so it scores
all twenty without enforcing anything. That is in favour of the code-only tools:

| System | Exact | Of which abstentions on these 20 | Real answers | Input tokens per real answer |
|---|---|---|---|---|
| Sourcebot | 75 | 20 | 55 | 69,628 |
| codebase-memory-mcp | 47 | 20 | 27 | 175,822 |
| Zoekt | 42 | 20 | 22 | 24,470 |

For the memory tools a NOT_AVAILABLE on a refusal can be enforcement or a miss; the
access cells above do not tell the two apart. All seven access questions the plain
agent missed expected NOT_AVAILABLE, and it answered each with the fact.

### Set-up handicaps

How each tool was seeded and asked, and which way each choice pushes its score. The
adapters and seeders are in `eval/compare/` and can be read; the rest is from the run
notes, which are not published. None of this is a statement about what a tool could
score with an adapter written by its own maintainers.

| System | Against it | In its favour |
|---|---|---|
| Exograph | None recorded | The question classes are the ones Exograph was built for, and its contract and the set were designed by the same project. Several fixes before the full runs were found by failing questions of this very set (answer-key fixes, a reworded g125, the history-merge fix), so some tuning to the set is likely |
| Plain agent | No record of reads exists for it to find (read-set 0/10 is structural). It is given every note and is not told the access rules. It has no shell | Its notes folder is a git repository with one commit per write, by its writer, on its date, plus the organisation file: authorship and time come free from git |
| Cognee | Read-sets dropped. Acting-for not representable: a delegated question is asked with the agent's key alone. No git history was given to it, so history scores 0. It indexed and answered with Claude Haiku | Each write's text carries its note title, path, date, writer and chain, and the roster is in the org dataset (parity with the plain agent's notes and commits). Supersession is stated in the text and quotes the replaced entry, which Exograph does not do. The adapter sends `code_search` as the `recall` it is defined as, so that askers who do not own the code dataset can search it. Its own model calls while answering are not counted |
| PipesHub | Read-sets have no place. Owner and kind only in the service account's description (owner 1/8). Acting-for: the agent asks alone. No git history: the repositories were pushed from disk. All eight repositories were pushed by one user. It indexed with Claude Haiku and a small local embedding model | Each document starts with `Date:` and `Chain:` lines, and a replacing write gets a `Supersedes:` line. Document dates set to the event date. Its own model use at indexing is not counted |
| Basic Memory | Read-sets not recorded. No repository was mounted, so the 71 code and history questions are a forced 0 | Access is enforced by the deployment, not the tool: each asker's server mounts only the projects its chain may read, so access is perfect by construction. Writer and chain written into each observation's text. Supersession as closed `@effective` intervals, so old values survive. The roster planted as notes |
| Krimto | No code tools, so the 71 code and history questions are a forced 0. Delegated writes attributed to the person, because the agent could not write that scope. Agents are plain users; kind and owner only as team membership (owner 0/8, chain 0/10) | Real dates, through a faked server clock (as for mcp-memory-service) |
| mcp-memory-service | No delegation: a `for` question runs with the agent's own token. Exact text is unique across the whole database by design, so 8 writes collided and one question was lost. Chain beyond the writer, read-set, kind and owners not stored. No code tools: 71 questions a forced 0 | Each store's access enforced by OAuth scopes computed by the harness. Dates given through a faked clock. Semantic deduplication turned off for seeding |
| Graphiti | Its reference server has no users or access control. No code or git tools: 71 questions a forced 0. Supersession decided by its own model, not by the explicit links the writes carry. Provenance only as free text, reachable through one tool. It extracted with Claude Haiku, and the local `nomic-embed-text` embedder stands in for its OpenAI default | Access is enforced by the adapter, which picks the groups each asker may read; the access classes measure that mapping, not Graphiti |
| Sourcebot | Ran v4.17.4, not v6.1.3, the latest (see "How each tool was run"). No organisational memory. Repositories named after their remotes | 20 NOT_AVAILABLE abstentions score (see above) |
| codebase-memory-mcp | No organisational memory seeded: it keeps one decision document per project, with no author. Sixteen rows asked under the earlier asker name, eleven in an earlier wording | 20 NOT_AVAILABLE abstentions score (see above) |
| Zoekt | No MCP server: one search tool through an adapter written for this evaluation, with a description summarising its query language. No history and no memory | 20 NOT_AVAILABLE abstentions score (see above) |

Common to every other tool: read-sets, chains beyond the writer, and acting-for at
question time (a delegated question is asked with the agent's key alone) could not be
expressed through the adapters, so read-set and part of the access and chain classes
are structural zeros. Where a tool scored on chain (Cognee 10/10, PipesHub and Basic
Memory 7/10), the chain was written into the text of each write by the seeder.

### What each tool could answer at best, and what it did

Written before the full runs; the result follows each.

- **Graphiti**'s reference server authenticates no caller, so the access classes
  measure the adapter's mapping, and it has no code tools, so the code and history
  questions should be a forced 0. Result: 51, with 1 of 71 code and history questions;
  time 22/44.
- **Sourcebot** has no memory and no write tools: at most the code and history
  questions. Result: every code, code-cross-repo, history and history-past-state
  question (55), and no fact-code question, which needs the tickets.
- **Zoekt** has no MCP server, no history tools and no memory: at most the 21 code and
  code-cross-repo questions. Result: all 21, plus 1 history-past-state question.
- **Cognee and PipesHub** were rebuilt for the full run, with the note title, date and
  chain in each write. Cognee went from 22 of 64 (34%) on the sample to 127 of 199
  (64%); PipesHub from 25 of 64 (39%) to 115 of 199 (58%).
- **Sourcegraph** was not run.

### History: the 64-question sample of 2026-12-04

The same stratified sample (four per class, default seed) for every system, before the
full runs. Cognee and PipesHub were then set up with less in each write. The four
tools' files are in `eval/compare/results/2026-12-04/`.

| Group | Exograph* | Plain agent* | Krimto | codebase-memory-mcp | Cognee | PipesHub |
|---|---|---|---|---|---|---|
| Access (12) | 12 · 22.9k | 9 · 9.0k | 9 · 8.7k | 6 · 49.5k (abstentions) | 5 · 29.7k | 9 · 88.5k |
| Authorship, chain, kind, owner (16) | 16 · 14.8k | 16 · 7.7k | 5 · 52.8k | 0 · n/a | 0 · n/a | 2 · 561.8k |
| Read-set (4) | 4 · 28.9k | 0 · n/a | 0 · n/a | 0 · n/a | 0 · n/a | 0 · n/a |
| As-of, current, supersession (12) | 12 · 15.3k | 12 · 10.8k | 11 · 8.9k | 1 · 288.7k | 8 · 32.8k | 6 · 147.5k |
| History (8) | 8 · 37.6k | 7 · 3.6k | 0 · n/a | 3 · 113.0k | 0 · n/a | 1 · 1,011k |
| Code (12) | 12 · 24.8k | 12 · 4.3k | 0 · n/a | 8 · 29.1k | 9 · 83.5k | 7 · 180.0k |
| **Total (64)** | **64 · 22.0k** | **56 · 8.1k** | **25 · 23.3k** | **18 · 86.8k** | **22 · 94.0k** | **25 · 211.1k** |

\* Not run on the sample separately: the rows of `exograph2-wave3.json` and
`baseline.json` kept to the 64 sample ids (`report.py --sample 64`). The December
review's 62/64 for Exograph was an earlier build whose result file is not committed.

## Reading the two tables together

- **Exograph answers every class, and is the only system to score on read-sets.** It
  scores 199 of 199. The plain agent scores 180; the next best tool is Cognee at 127,
  then PipesHub and Basic Memory at 115. Against the plain agent it is ahead on
  read-set (10 against 0) and access (36 against 29), one question each on time and
  history, and level on authorship and code.
- **Most of the lead over the plain agent is structural.** The plain agent misses 19
  questions, and Exograph none. Of the 19, 10 are read-set
  questions for which the plain agent's data holds no record, and 7 are access
  questions on which it is handed every file and not told the rules.
- **No other tool scored on both memory and history.** The memory tools score 0 on
  history. On code, Cognee scores 24 and PipesHub 21; Graphiti 1; the others 0. The
  code tools score 0 on authorship, read-set and time, apart from abstentions. For
  Basic Memory, Krimto, mcp-memory-service and Graphiti the 71 code and history
  questions are a forced 0: nothing in the set-up gave them code.
- **It is not cheap.** 2.93 times the plain agent's input tokens per exact answer (3.12
  before the shorter descriptions), and six to eight times on code and history, where
  grep and git answer in one or two calls. Among the other tools only Zoekt (12.8k, on
  code alone, 42 exact) costs less; Krimto (21.5k, 83 exact) costs about the same, and
  the rest cost about two to ten times as much as Exograph.
- **The gap is partly in what the adapters could store**, not only in how the tools
  answer: none was given a place for reads, chains or acting-for, and the time classes
  depend on how well dates could be pushed into each tool.
- **Three tools spend model tokens that are not counted here.** Cognee, PipesHub and
  Graphiti call a model of their own when indexing, and Cognee when answering.
- **Scale is untested on both sides.** Eight repositories and 529 writes. Exograph's
  index has not been run on a large organisation, and neither have the others here.
