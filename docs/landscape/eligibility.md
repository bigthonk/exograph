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
| Mem0, open source | Memory tool | `mem0ai` 2.2.1 (2026-09-25) | Apache-2.0 | Memory questions. No code, history or read-set | 10 to 15 USD for the questions. Set-up is free with `infer=False`; with its default, a model reads every write and the cost is unknown | **Included** | Adapter ready, not scored |
| OpenMemory, by Mem0 | Memory tool | the `openmemory/` folder of the Mem0 repository at `540d23d` (2026-07-29), the last commit before it was removed | Apache-2.0 | As Mem0 | 12 to 14 USD for the questions. Set-up is free as it is set up here; with its defaults at least three paid OpenAI requests for each memory | **Included** | Adapter ready, not scored |
| Letta V1 server 0.16.8 (retired), archival memory | Memory tool | 0.16.8 (2026-05-14), the last release; its archival memory only | Apache-2.0 | Memory questions. No code, history or read-set | 4 to 21 USD for the questions (from the runs of four memory tools). Set-up is free with a local embedding model | **Included** | Adapter ready, not scored |
| LongMemory, formerly OpenMemory, by CaviraOSS | Memory tool | `longmemory` 2.1.5 (2026-12-22) | Apache-2.0 | Memory questions. Its code graph was not looked at | Unknown; no model key is needed, but without an embedding provider it matches hashed words and not meaning | **Eligible** | Untested |
| Letta Code | Agent with its own memory | `@letta-ai/letta-code` 0.34.119 (2026-12-24) | Apache-2.0 | Memory questions, and code and history through its own tools | Unknown: the agent writes its memory with a model, so set-up costs tokens too | **Eligible** | Untested |
| Claude Code project memory: `CLAUDE.md` | Native assistant | Claude Code 2.1.354 | Proprietary (Anthropic's Commercial Terms) | 87 of the 199 questions as planned on its page: current facts, code and history. Its file would hold no writers, dates or access rules | 6 to 9 USD, without its own system prompt and tools, whose size is unknown | **Eligible** | Untested |
| Codex project instructions: `AGENTS.md` | Native assistant | Codex 0.179.0 | Apache-2.0 (the client) | 87 of the 199 questions as planned on its page: current facts, code and history. Its file would hold no writers, dates or access rules | 12 to 17 USD, without its own system prompt and tools, whose size is unknown | **Eligible** | Untested |
| Mem0 Platform | Memory tool | hosted, no version to pin | Commercial service | As Mem0 | Unknown | **Excluded** | Untested |
| Zep | Memory tool | hosted (REST API v4), no version to pin | Commercial service; the public repository (Apache-2.0) holds examples | Memory questions but kind, owner and read-set. No code or history | A free plan with 10,000 credits a month, then from 125 USD a month. The 529 writes would take about 529 credits; the scoring model comes on top | **Excluded** | Untested (an adapter is there, checked offline only) |
| Claude Code auto memory | Native assistant | Claude Code 2.1.354 | Proprietary (Anthropic's Commercial Terms) | 87 of the 199 questions as planned on its page: current facts, code and history. Its file would hold no writers, dates or access rules | As with `CLAUDE.md`, and about 2.40 USD and unknown background work to have it write the memory | **Excluded** | Untested |
| Claude.ai Projects | Native assistant | hosted, no version to pin | Proprietary (consumer terms) | 16 current facts in principle; no code or history | No charge on a free plan; usage unknown | **Excluded** | Untested |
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

- **Included.** A widely used memory layer that runs without a key when it stores what it is given. Telemetry is on unless `MEM0_TELEMETRY=False`.
- **Access:** None of its own: a search is filtered by what the caller passes. The adapter passes the vaults the asker may read, so a refusal shows the adapter's rule and not Mem0's.
- **Reset:** Delete its folder in the run directory and seed again.
- **Sources:** [eval/compare/system_mem0.py](../../eval/compare/system_mem0.py), [docs/landscape/tools/mem0-eligibility.md](tools/mem0-eligibility.md), <https://github.com/mem0ai/mem0/tree/v2.2.1>

### OpenMemory, by Mem0

- **Included.** Discontinued, and a server over Mem0's own library, so it counts with Mem0 as one backend and not as an independent system. It runs only with old versions of its dependencies, which the adapter pins (`mem0ai` 1.0.11).
- **Access:** None of its own: the address names the user. Each asker gets a server whose store holds only what it may read, so a refusal shows the set-up and not OpenMemory's rule.
- **Reset:** `seed_openmemory.py --reset`; each question gets a throwaway copy of its store.
- **Sources:** [eval/compare/system_openmemory.py](../../eval/compare/system_openmemory.py), [docs/landscape/tools/openmemory-eligibility.md](tools/openmemory-eligibility.md), <https://github.com/mem0ai/mem0/commit/ea2ee0758635a9230bd60855c3fe339170f6cd18>

### Letta V1 server 0.16.8 (retired), archival memory

- **Included.** Retired: its README calls it "the retired Letta V1 API server" and sends active projects to Letta Code. Its archival memory can still be searched directly by the same agent as every other tool, without calling Letta's language model, so a result is one of a retired product and has to say so. Its search does use an embedding model, which can run locally.
- **Access:** None of its own between people: one password opens the server. The adapter gives each set of vaults an agent and archive of its own, so a refusal shows the set-up and not a rule of Letta's.
- **Reset:** `seed_letta.py --reset` deletes the agents and archives of the run and no others. Nothing is written while questions are asked.
- **Sources:** [eval/compare/system_letta.py](../../eval/compare/system_letta.py), [docs/landscape/tools/letta-eligibility.md](tools/letta-eligibility.md), <https://github.com/letta-ai/letta/blob/8816d3a8516893bfdc0fa14bfb1235226012e295/README.md>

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

### Claude Code project memory: `CLAUDE.md`

- **Eligible.** The same model and effort can be set, and the file is written by us, so its content is known. To be run only once its isolation has been checked.
- **Access:** None of its own: the file is given to whoever opens the project, so an adapter would write only what each asker may read. Needs an API key.
- **Reset:** A new profile (`CLAUDE_CONFIG_DIR`) and project folder for each question; not tried.
- **Sources:** [docs/landscape/tools/native-assistants-eligibility.md](tools/native-assistants-eligibility.md), <https://code.claude.com/docs/en/memory>, <https://github.com/anthropics/claude-code/blob/main/LICENSE.md>

### Codex project instructions: `AGENTS.md`

- **Eligible.** As for `CLAUDE.md`. It would also change the scoring model, which every other row holds constant, so it can only stand in a track of its own.
- **Access:** As Claude Code's `CLAUDE.md`. Needs an OpenAI key.
- **Reset:** A new `CODEX_HOME` and project folder for each question; not tried.
- **Sources:** [docs/landscape/tools/native-assistants-eligibility.md](tools/native-assistants-eligibility.md), <https://github.com/openai/codex/blob/rust-v0.179.0/LICENSE>

### Mem0 Platform

- **Excluded.** The same project's hosted product. It needs an account, cannot be pinned, and would count Mem0 twice.
- **Access:** Account and API key.
- **Reset:** Through its API; not tried.
- **Sources:** <https://docs.mem0.ai/platform/overview>

### Zep

- **Excluded.** Its terms (2.3(i)) forbid benchmarking for publication without prior written consent, which nobody here has. It also needs an account and would send the corpus to a service, and its self-hosted Community Edition is "deprecated and no longer supported". Graphiti, the open engine underneath, is already scored and is the same family.
- **Access:** Account and API key.
- **Reset:** Its seeder deletes the graphs of a run; not tried against the service.
- **Sources:** [eval/compare/system_zep.py](../../eval/compare/system_zep.py), [docs/landscape/tools/zep-eligibility.md](tools/zep-eligibility.md), <https://www.getzep.com/legal/terms/>, <https://www.getzep.com/pricing/>, <https://help.getzep.com/faq>, <https://github.com/getzep/zep>

### Claude Code auto memory

- **Excluded.** Deferred. The assistant writes this memory itself, and that it writes, reloads and can be put back as it was has not been shown. It is the same client as the row for `CLAUDE.md`, not a second system.
- **Access:** None of its own: the file is given to whoever opens the project, so an adapter would write only what each asker may read. Needs an API key.
- **Reset:** A new profile (`CLAUDE_CONFIG_DIR`) and project folder for each question; not tried.
- **Sources:** [docs/landscape/tools/native-assistants-eligibility.md](tools/native-assistants-eligibility.md), <https://code.claude.com/docs/en/memory>, <https://github.com/anthropics/claude-code/blob/main/LICENSE.md>

### Claude.ai Projects

- **Excluded.** The state of a hosted project cannot be restored between questions, and it needs a personal account.
- **Access:** A personal account.
- **Reset:** No verified way to put a hosted project back.
- **Sources:** [docs/landscape/tools/native-assistants-eligibility.md](tools/native-assistants-eligibility.md), <https://support.claude.com/en/articles/9517075-what-are-projects>

### Codex memories

- **Excluded.** Its memory cannot be planted reproducibly: it is written by a model, in the background, from interactive sessions that have been idle for hours (6 by default) and at most two per start, and the files are generated. The feature is off by default. It would also change the scoring model, which every other row holds constant. It is the same client as the row for `AGENTS.md`.
- **Access:** One user's `CODEX_HOME`. Needs an OpenAI account or key.
- **Reset:** A new `CODEX_HOME`.
- **Sources:** [docs/landscape/tools/native-assistants-eligibility.md](tools/native-assistants-eligibility.md), <https://github.com/openai/codex/blob/c38deaad741577294d6fc4769532ec6c3d07dc79/codex-rs/memories/README.md>, <https://github.com/openai/codex/blob/c38deaad741577294d6fc4769532ec6c3d07dc79/codex-rs/config/src/types.rs>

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
- **Retained state.** The included configurations keep nothing from one question to the next:
  the shell's scratch folder is deleted with the question, and the index is only read. A tool that learns from its own sessions would have to
  be put back before every question.
