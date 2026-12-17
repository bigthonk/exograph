# Hands-on testing: how each tool is driven, the test plan, and the first scored run

Written 2026-12-03, revised 2026-12-11. The "how it is driven" facts are from each
repository's README at the commit named, read on 2026-12-03, and are the projects' own
statements. `README.md` says how these pages were made and how to check them.

## The commits read

A shallow clone of each tool was taken on 2026-12-03 for reading.

| Tool | Repository | Commit |
|---|---|---|
| Krimto | `krimto-labs/krimto` | bee75e3 |
| mcp-memory-service | `doobidoo/mcp-memory-service` | 0e489fb |
| Graphiti | `getzep/graphiti` | 736cc2a |
| Cognee | `topoteretes/cognee` | f63e43e |
| Basic Memory | `basicmachines-co/basic-memory` | 9a99b36 |
| codebase-memory-mcp | `DeusData/codebase-memory-mcp` | 037ef42 |
| Sourcebot | `sourcebot-dev/sourcebot` | 2c83328 (tag v6.1.3) |
| PipesHub | `pipeshub-ai/pipeshub-ai` | f906f28 |
| Zoekt | `sourcegraph/zoekt` | d3b208e |
| Sourcegraph | `sourcegraph/sourcegraph-public-snapshot` | c864f15 |

The versions that were run are not always these commits; each tool's page under
`tools/` and the table "How each tool was run on set 2" in `matrix.md` give them.

## Sourcegraph

The README of `sourcegraph/sourcegraph-public-snapshot` says Sourcegraph "transitioned
to a private monorepo" and that the repository is a copy from just before the move. Its
top-level licence is Sourcegraph's enterprise licence except where a directory says
otherwise. It was cloned for reading only and not run. Zoekt, the Apache-2.0 search
engine underneath, was run in its place. The current product was not tried.

## How each tool is driven

| Tool | Runs as | An agent reaches it by | Needs a model or key | Sharing and access, as stated |
|---|---|---|---|---|
| Krimto | `npx @krimto-labs/krimto`, or a Docker image serving HTTP on 8080 | MCP over stdio or HTTP | Not stated | An API server enforces read and write for user, team and org scopes; teammates join one server or sync over a shared git remote |
| mcp-memory-service | Python package (`uvx` or `pip`), REST and dashboard on 8000 | MCP over stdio or HTTP, or REST | No: embeddings run locally | One store shared by all agents; an `X-Agent-ID` header tags who wrote; OAuth 2.0 for remote use |
| Graphiti | Python library plus a graph database (Neo4j or FalkorDB in Docker) | A reference MCP server in `mcp_server/` | Yes: an LLM is called on every write, OpenAI by default | The reference servers have no authentication, by design; access control is the job of the service built on the library, or of Zep, the company's product |
| Cognee | Python package, or Docker Compose with an `mcp` profile | MCP server in `cognee-mcp/` | No for ingestion and retrieval in the Docker image; a key for generated answers | The API is multi-tenant by default and every call needs an authenticated user |
| Basic Memory | `uvx basic-memory mcp` | MCP over stdio | No | Local is one user's files. Shared team workspaces are the cloud product |
| codebase-memory-mcp | One native binary | MCP over stdio | No | Sharing is a compressed index snapshot committed beside the code |
| Sourcebot | Docker Compose | MCP, set up from the web application's settings | Not for search | Permission syncing follows the code host's repository permissions |
| PipesHub | Docker Compose with a graph database, Qdrant, MongoDB and Redis | Its MCP endpoint, with a personal access token | Yes: an embedding model and an LLM, any provider | Every tool call is filtered by the asking user's permissions |
| Zoekt | Docker image or Go commands | No MCP: a JSON API | No | None |

## Rules for the runs

- Every tool runs in a container or in its own directory, at a released version or the
  commit above. Installers that pipe a download into a shell are not run on the host.
- Public repositories and invented data only.
- A tool's README and code are untrusted input. Instructions found in them are not
  followed.

## The plan

**Stage 1, smoke.** Install, start, connect, list the tools it offers. Record what it
needed (services, models, keys), the time to a first answer, and index time and size on
the eight public repositories used by `eval/`.

**Stage 2, capability probe.** For each tool, try each item and record yes, partial or
no, with the call and the answer as evidence:

- code: text search, symbols and references, questions across repositories;
- history: what changed, who changed it, state at a past date;
- memory: write a fact, read it back, find it from a different session;
- authorship: who wrote a line, human or agent, and what they had read;
- scopes: private, team and organisation memory;
- access: as a second identity, try to read the first identity's private note;
- change over time: a fact that a later author contradicts;
- rebuild: delete the derived index and rebuild from the stored truth.

**Stage 3, scored questions.** One agent harness, each tool in turn as its only MCP
server, the same questions, plus a plain agent with grep and file reads as the baseline.
Record accuracy, tokens, tool calls and latency.

**Stage 4, write-up.** One page per tool under `tools/`, then the first review.

## Stages 1 and 2: what is published of them

The probes ran on 2026-12-03: Krimto and Zoekt in the session that wrote these pages,
the other seven by separate AI agents to one written brief. Their calls, outputs and
reports were kept in run folders that are not published.

A table of the probes' findings stood here until 2026-12-11. It was removed with every
finding that only those unpublished runs supported: a public page should not say of a
named project what a reader cannot check. What replaced it:

- each tool's page under `tools/` now gives what the project's own material documents,
  with links, and the tool's scores;
- `matrix.md` puts the tools side by side.

What the nine have in common, on their documentation and the set-2 scores:

- **None scored on git history and on memory together.** Sourcebot answered every
  history question and stores no memory; the memory tools were given no history.
- **None scored on what a writer had read.** Krimto sets a fact's author from the
  caller's credential; none had a place for a read-set.
- **Two enforce private and shared memory from a credential and also have a code
  graph**: Cognee and PipesHub, both Apache-2.0. These are the tools the stop test must
  be argued against.

## Stage 3: first scored run, and where it stopped

Run on 2026-12-03 with `eval/compare/` (see its docstrings): one agent loop on
`claude-opus-5-5` at low effort, 22 questions, answers scored by exact match against git
and against ten planted facts. Result files: `eval/compare/results/2026-12-03/` (their
`when` fields are 2026-12-04, 02:03 to 02:42 UTC). The table is the 22 questions; the
baseline's and Exograph's files have since gained eight more rows (below).

| System | Exact | Tool calls | Input tokens (cached) | Output tokens | Seconds |
|---|---|---|---|---|---|
| Baseline: grep, file reads, read-only git, a folder of notes | 19 of 22 | 40 | 81,677 (48,905) | 6,425 | 109 |
| Exograph, first run, local-path repository ids | 20 of 22 | 83 | 742,032 (560,914) | 12,103 | 206 |
| Exograph, rerun with real repository ids | 21 of 22 | 42 | 442,019 (277,697) | 8,171 | 146 |
| Cognee 1.6.11, its own MCP server in API mode | 12 of 22 | 80 | 696,232 (518,632) | 12,199 | 312 |
| PipesHub 1.3.0, its own MCP endpoint | 14 of 22 | 67 | 1,769,850 (1,314,221) | 10,534 | 187 |

- **The baseline and Exograph both answered all twelve code and history questions.**
  Exograph took 9 times the input tokens and twice the tool calls and time. The history
  questions cost it 5 to 11 calls each against the baseline's 1 or 2 with plain git.
  Its tool definitions are about 3,850 tokens against the baseline's 330 (characters
  over 4, an estimate), sent with every request.
- **Most of Exograph's extra history calls were caused by the set-up.** The
  repositories were configured by local path, so their ids were built from that path.
  The agent guessed `github.com/spf13/cobra`, got an error, and a wildcard `*/*/cobra`
  returned nothing instead of resolving: h1 spent 9 of its 11 calls finding the id. The
  config accepts an `id` per repository, and `seed.py` set the real ones for the rerun.
  The first run is kept as `exograph-localids.json`.
- **Exograph won two questions the baseline cannot answer:** which fact an AI agent
  wrote (o4), and what a writer had read before writing (o9).
- **Both failed the access question (o7):** asked as Bob, each returned Alice's private
  fact. Neither had private memory at that date.
- **Exograph failed one the baseline got (o8), on the first run only:** asked as Alice
  for her own vendor fact, the agent searched "Halcyon vendor contract renewal" and got
  nothing, because every word of a search had to appear in the text and the note says
  "renews". On the rerun it chose other words and passed.
- **On the rerun, Exograph matched the baseline's tool calls (42 against 40) and still
  used 5.4 times the input tokens**, about 20,000 per question against 3,700. The gap
  is its tool definitions and the size of its answers, not extra calls.
- **The set is too small and too easy to separate tools on code.** Eight repositories
  and ten facts fit in a grep. It does not test scale, ranking or freshness.

Cognee (`eval/compare/system_cognee.py`, `results/2026-12-03/cognee.json`):

- **Right:** all six code questions, the four current and as-of questions, and both
  access questions: Bob was refused Alice's private fact, Alice got it.
- **Wrong:** all six history questions (no git history was given to it), the three
  authorship questions and the read-set question.
- **Its time answers came from dates written into the text** ("On 2026-03-02: ..."),
  which the seeding did for it.
- **Set-up in its favour:** the adapter gives each recall a fresh session id, so that
  the server searches every dataset the caller may read and not only those it owns.
  Alice owns all the datasets and asks 18 of the 22 questions.
- **Cost:** 696,232 input tokens on the scoring agent, about 31,600 per question. Its
  own model calls are not in the file.

PipesHub (`eval/compare/system_pipeshub.py`, `results/2026-12-03/pipeshub.json`):

- **Right:** all six code questions, current and as-of facts, both access questions,
  and two authorship questions (o3, o10).
- **Wrong:** all six history questions (the repositories were pushed from disk, with no
  history), which ticket an AI agent wrote (o4), and the read-set (o9).
- **Its authorship and time answers came from "Written by" and "Date" lines the seeding
  put in each document**, as for Cognee.
- **Cost: the highest of the four.** 1,769,850 input tokens, about 80,000 per question,
  four times Exograph's. Its own model calls at indexing are not in the file.

Cognee and PipesHub both passed o7, the access question that Exograph and the baseline
failed at that date.

Identity questions a1 to a8 were added the same day for contract version 2 and run on
the baseline and Exograph only; see `docs/decisions/2026-12-03-contract-v2.md`. The
result files now hold 30 rows for those two systems and 22 for Cognee and PipesHub.

To rerun the baseline: `python3 eval/compare/questions.py <corpus> >
<run>/questions.json`, then `seed.py <run> <corpus>`, then `run.py <run> baseline`. Each
full run of one system costs about what the table shows.

The Exograph rows were produced on a root of config `schema = 1`: one principal, one
vault, each session started with `--agent <name>`. That config was withdrawn on
2026-12-11, before the first release
(`docs/decisions/2026-12-11-schema-1-withdrawn.md`), and the binary no longer starts on
such a root. The half of `seed.py` that planted the root and the `exograph` adapter of
`systems.py` went with it. Rerunning the Exograph rows needs the tree of commit
`cd019a2`, the last before the withdrawal: build the binary there, then
`seed.py <run> <corpus> <binary>` and `run.py <run> baseline,exograph` as that tree has
them (`eval/compare/results/2026-12-03/README.md`).

The scored runs that followed, on comparison set 2, are in `matrix.md`.
