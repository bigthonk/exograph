# Who could be compared: the candidates and their eligibility

<!-- Written by eval/compare/candidates.py from eval/compare/candidates.json. Edit that file. -->

Read on 2026-12-24 from each project's own repository, documentation and package, linked
under each candidate. This page extends the eleven systems of [matrix.md](matrix.md) and
scores nothing itself.

- **Included**: an adapter is in `eval/compare/`.
- **Eligible**: it could be run under the rules below, and no adapter exists yet.
- **Excluded**: it cannot be run under them, for the reason given.
- **Untested** means that nobody here has run it on the questions. It says nothing about how
  well the tool works.

To be eligible, a candidate must be available without a sales contact or a hosted account
that would hold the corpus, run at a version that can be named, start each run from a state
that can be put back, and be told apart from what is already scored. Costs are estimates
for the 199 questions of set 2 with `claude-opus-5-5` at low effort, at the list prices of
2026-12-24 (`eval/compare/prices.json`), from the token counts of the committed runs.

## The table

| Candidate | Kind | Version | Licence | Tasks it can support | Estimated cost of the questions | Decision | Status |
|---|---|---|---|---|---|---|---|
| Plain agent with a shell | Plain agent | this repository: `system_shell.py`, `sandbox.py`; bash and git of the host, recorded in the result file | Apache-2.0 (this repository) | All but read-set | 4 to 6 USD (the plain agent's run cost 3.78 to 4.29) | **Included** | Adapter ready, not scored |
| Vector retrieval | Retrieval baseline | this repository: `system_vector.py`; fastembed 0.10.0, `bge-small-en-v1.5` | Apache-2.0 (this repository, fastembed); MIT (the model) | All but read-set and git history | 10 to 15 USD (from the runs of mcp-memory-service and Basic Memory). Embedding is local and free | **Included** | Adapter ready, not scored |
| Mem0, open source | Memory tool | `mem0ai` 2.2.1 (2026-09-25) | Apache-2.0 | Memory questions. No code, history or read-set | 10 to 15 USD for the questions. Set-up is free with `infer=False`; with its default, a model reads every write and the cost is unknown | **Eligible** | Untested |
| LongMemory, formerly OpenMemory, by CaviraOSS | Memory tool | `longmemory` 2.1.5 (2026-12-22) | Apache-2.0 | Memory questions. Its code graph was not looked at | Unknown; no model key is needed, but without an embedding provider it matches hashed words and not meaning | **Eligible** | Untested |
| Letta Code | Agent with its own memory | `@letta-ai/letta-code` 0.34.119 (2026-12-24) | Apache-2.0 | Memory questions, and code and history through its own tools | Unknown: the agent writes its memory with a model, so set-up costs tokens too | **Eligible** | Untested |
| Claude Code project memory | Native assistant | Claude Code 2.1.354 | Proprietary (Anthropic's Commercial Terms) | All but read-set | 15 to 30 USD, a guess: its own system prompt and tools are sent with every turn | **Eligible** | Untested |
| Mem0 Platform | Memory tool | hosted, no version to pin | Commercial service | As Mem0 | Unknown | **Excluded** | Untested |
| OpenMemory, by Mem0 | Memory tool | the `openmemory/` folder of the Mem0 repository, removed on 2026-07-29 (commit `ea2ee07`) | Apache-2.0 | As Mem0 | Not applicable | **Excluded** | Untested |
| Letta server, V1 | Agent with its own memory | 0.16.8 (2026-05-14) | Apache-2.0 | Memory questions | Not applicable | **Excluded** | Untested |
| Zep | Memory tool | hosted, no version to pin | Commercial service; the public repository (Apache-2.0) holds examples | Memory questions | A free plan with 10,000 credits a month, then from 125 USD a month; the credits a run needs are unknown | **Excluded** | Untested |
| Codex memories | Native assistant | Codex 0.180.0 (2026-12-23); source read at `c38deaa` | Apache-2.0 (the client) | Memory questions, and code and history through its shell | Unknown | **Excluded** | Untested |

## Access, reset and reasons

### Plain agent with a shell

- **Included.** Coding agents usually have a shell, and the plain agent of the published runs has none.
- **Access:** None: every note is readable and the agent is not told the rules, as for the plain agent without a shell. The operating system confines each command to a copy of the workspace, with no network.
- **Reset:** Automatic. The copy of the workspace is made per run and the scratch folder per question; both are deleted.
- **Sources:** [eval/compare/system_shell.py](../../eval/compare/system_shell.py)

### Vector retrieval

- **Included.** Chunks, one embedding each and the nearest few returned: the conventional way to give a model documents, and none of the systems scored so far is only that.
- **Access:** A metadata filter in the adapter: a search sees the vaults the asker may read. The access questions measure that filter.
- **Reset:** Delete `<run dir>/vector/` and run the seeder again. Nothing is written while questions are asked.
- **Sources:** [eval/compare/system_vector.py](../../eval/compare/system_vector.py), <https://github.com/qdrant/fastembed>, <https://huggingface.co/BAAI/bge-small-en-v1.5>

### Mem0, open source

- **Eligible.** A widely used memory layer that runs without a key when it stores what it is given. Telemetry is on unless `MEM0_TELEMETRY=False`.
- **Access:** None of its own: a search is scoped by the ids and metadata filters the caller passes, so an adapter would enforce access.
- **Reset:** `Memory.reset()`, or delete its Qdrant folder and history file.
- **Sources:** <https://github.com/mem0ai/mem0/tree/v2.2.1>

### LongMemory, formerly OpenMemory, by CaviraOSS

- **Eligible.** Another project than Mem0's OpenMemory, with the same former name. Rewritten and renamed weeks ago, with three releases in December, so its adapter waits for a version that stands still.
- **Access:** Its README: project, tenant, user, team, role and agent scopes are enforced.
- **Reset:** Delete its SQLite file.
- **Sources:** <https://github.com/CaviraOSS/LongMemory/releases/tag/V2.1.5>, <https://github.com/CaviraOSS/LongMemory/blob/7355fc103eefca0058aaddae7d1cd53da1f15b87/docs/embeddings.md>

### Letta Code

- **Eligible.** It is an agent and not a store: it brings its own loop and rewrites its own memory, so it belongs to the track of the native assistants. Several releases a day.
- **Access:** Memory belongs to an agent. No rule between people was found in its README.
- **Reset:** A new agent with a new memory folder; not tried.
- **Sources:** <https://github.com/letta-ai/letta-code>

### Claude Code project memory

- **Eligible.** The same model and effort can be set, the memory folder is documented and can be placed anywhere, and nothing of the user's own configuration needs to be read.
- **Access:** None: memory is Markdown files on one machine, so an adapter would give each asker only the notes it may read. Needs an API key.
- **Reset:** A new `CLAUDE_CONFIG_DIR` and project folder for each question.
- **Sources:** <https://code.claude.com/docs/en/memory>, <https://github.com/anthropics/claude-code/blob/main/LICENSE.md>

### Mem0 Platform

- **Excluded.** The same project's hosted product. It needs an account, cannot be pinned, and would count Mem0 twice.
- **Access:** Account and API key.
- **Reset:** Through its API; not tried.
- **Sources:** <https://docs.mem0.ai/platform/overview>

### OpenMemory, by Mem0

- **Excluded.** A server and interface over Mem0's own store, no longer maintained. Mem0 stands for it.
- **Access:** One local user.
- **Reset:** Not applicable.
- **Sources:** <https://github.com/mem0ai/mem0/commit/ea2ee0758635a9230bd60855c3fe339170f6cd18>

### Letta server, V1

- **Excluded.** Retired. Its README calls it "the retired Letta V1 API server" and sends active projects to Letta Code.
- **Access:** Not looked at.
- **Reset:** Not applicable.
- **Sources:** <https://github.com/letta-ai/letta/blob/8816d3a8516893bfdc0fa14bfb1235226012e295/README.md>

### Zep

- **Excluded.** It needs an account and would send the corpus to a service. Its self-hosted Community Edition is "deprecated and no longer supported". Graphiti, the open engine underneath, is already scored.
- **Access:** Account and API key.
- **Reset:** Through its API; not tried.
- **Sources:** <https://www.getzep.com/pricing/>, <https://help.getzep.com/faq>, <https://github.com/getzep/zep>

### Codex memories

- **Excluded.** Its memory cannot be planted reproducibly: it is written by a model, in the background, from interactive sessions that have been idle for hours (6 by default) and at most two per start, and the files are generated. The feature is off by default. It would also change the scoring model, which every other row holds constant.
- **Access:** One user's `CODEX_HOME`. Needs an OpenAI account or key.
- **Reset:** A new `CODEX_HOME`.
- **Sources:** <https://github.com/openai/codex/blob/c38deaad741577294d6fc4769532ec6c3d07dc79/codex-rs/memories/README.md>, <https://github.com/openai/codex/blob/c38deaad741577294d6fc4769532ec6c3d07dc79/codex-rs/config/src/types.rs>

## What cannot be held constant

The question set, the expected answers, the scoring, the model, its effort, the limit of 24
turns and the 12,000 characters shown of a tool result are the same for every system that
`eval/compare/agent.py` drives. These differ, and a table that puts the tracks side by side
has to say so:

- **Native assistants bring their own loop**: their system prompt, tools, turn limit and
  handling of long results are not those of `agent.py`. A difference in score or tokens is
  that of the whole assistant, not of its memory.
- **Access is not one thing.** Exograph, Krimto, PipesHub, Cognee and mcp-memory-service
  enforce it themselves; for Basic Memory, Graphiti and the vector baseline the adapter does,
  so the access questions measure the adapter; the plain agents have none.
- **Models inside a tool.** What a tool spends on a model of its own is not in the token
  counts. `candidates.json` names the scored tools that do so.
- **Retained state.** The included configurations write nothing while questions are asked, so
  no question can teach the next one. A tool that learns from its own sessions would have to
  be put back before every question.
