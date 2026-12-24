# OpenMemory: eligibility for the comparison

Read on 2026-12-24 for issue #570. **Eligible, at a pinned commit of a discontinued
project. Not scored yet:** no question of set 2 has been asked through it, so there is no
result here. The adapter, the seeder and their tests are in `eval/compare/`
(`system_openmemory.py`, `seed_openmemory.py`, `test_system_openmemory.py`).

Every statement about a project below comes from its own repository at the commit or tag
linked, or from its package or image registry, read on that date.

## Which OpenMemory

Three projects carry the name. This page and the adapter are about the first.

| Name | What it is | State | Here |
|---|---|---|---|
| **OpenMemory in [`mem0ai/mem0`][src], folder `openmemory/`** | Mem0's self-hosted memory server for MCP clients, with a dashboard | [Removed from the repository][removal] on 2026-07-29 after a sunsetting notice; [archived copy][archive] | The candidate |
| [`mem0ai/openmemory`][newrepo] | Today a command-line tool that carries coding sessions between Claude Code, Codex and OpenCode. The archived server sits in it as a folder | Active, MIT | Not a memory server; out of scope |
| [`CaviraOSS/OpenMemory`][cavira] | An unrelated memory engine in TypeScript by another author, [renamed LongMemory][cavira-log]; V2.1.5 of 2026-12-22 | Active, Apache-2.0 | Not covered. A candidate of its own, untested |

## OpenMemory is not Mem0, and not independent of it

**Shared.** OpenMemory was written by Mem0's team in Mem0's repository, under the same
Apache-2.0 licence. It has no memory engine of its own: [every write goes through the
`mem0ai` library][memory-py], which embeds the text, optionally has a model extract facts
from it, and stores it in a vector store, Qdrant by default.

**Different.**

| | OpenMemory | Mem0 |
|---|---|---|
| What it is | An application around the library | The library (`mem0ai`), a [self-hosted server][mem0-server] (`server/`) and a hosted platform |
| MCP | [Five tools][mcp-py] served by the application itself | A [hosted MCP server][mem0-llms] that needs a platform key |
| Storage beside the vectors | SQLite: users, client apps, memory states, categories, an access log | The library keeps a history database; the server uses PostgreSQL |
| Accounts | None. The [URL names the user][mcp-http] and the client app | The server has logins and API keys, on by default |
| Search over MCP | [The ten nearest vectors][mcp-search], read straight from the vector store, past the library's own search | The library's `search` |
| Models it calls | The library's, and [an OpenAI call for each new memory][categories] to categorise it, tried up to three times, whatever model is configured | The library's |
| `mem0ai` version | 1.x only (below) | Current: 2.2.1 |

**So the two must not be counted as two independent systems.** A score for OpenMemory is a
score for Mem0 1.x's storage behind a different, smaller tool surface. A table that shows
both should say so, and neither score stands for the other: OpenMemory's search does not
use Mem0's, and its library is a major version behind.

## Version

- **Source:** `openmemory/api` at commit [`540d23d`][src] of `mem0ai/mem0`, 2026-07-29, the
  parent of the commit that removed it. OpenMemory never had a version number or a release
  of its own. The `api/` folder of the archived copy is the same, file for file.
- **`mem0ai` 1.0.11, the last 1.x release.** The requirements ask for
  [`mem0ai>=0.1.92`][requirements], which now installs 2.x, and OpenMemory's read tools do
  not work with it: they call the vector store's search with `limit`, which
  [2.0.0 renamed `top_k`][qdrant2], and `get_all` with `user_id`, which
  [2.0.0 refuses][getall2].
- **`mcp` 1.29.0.** `mcp[cli]>=1.25.4` now installs 2.x, which no longer has the
  `mcp.server.fastmcp` module that the server imports at start.
- **The published image is not used.** `mem0/openmemory-mcp` on Docker Hub has one tag,
  `latest`, of 2025-06-17. That is before the [Streamable HTTP endpoint][http-commit] the
  adapter uses and the [`infer` parameter][infer-commit] that lets a client store text
  without a model.

## Licence

Apache-2.0: run and described here, and none of its code is copied.

## Access

- **MCP** over Streamable HTTP at `/mcp/<client>/http/<user>`, or over the older SSE
  transport. The tools are `add_memories`, `search_memory`, `list_memories`,
  `delete_memories` and `delete_all_memories`. There is no tool to change a memory.
- **REST** under `/api/v1/`. The adapter uses it for the configuration and to count what is
  stored, never for an answer.
- **Failures come back as ordinary text**: a tool that fails answers `Error ...` without
  MCP's error flag. The adapter turns that into an error, so that an outage cannot be read
  as "no memories".

## Preparing a run

It needs Python 3.12 and git, no Docker, no key and no account. The commands
make two folders, `om-src` and `om-venv`; keep them outside this repository.

```sh
git clone --filter=blob:none https://github.com/mem0ai/mem0 om-src
git -C om-src checkout 540d23d610fcdc9a1f8795875c013af67d35ae93
python3.12 -m venv om-venv
om-venv/bin/pip install --upgrade pip
om-venv/bin/pip install --uploaded-prior-to 2026-07-29T00:00:00Z \
  -r om-src/openmemory/api/requirements.txt \
  mem0ai==1.0.11 mcp==1.29.0 fastembed==0.8.0 qdrant-client==1.18.0
```

`--uploaded-prior-to` gives every package not pinned here the version it had when the code
was removed; it needs a pip of 2026.

The run directory holds `org.json` (a copy of `eval/compare/sets/set2-org.json`),
`questions.json` (a copy of `eval/compare/results/2026-12-06/questions.json`, the wording of the
published full set-2 comparisons) and a `settings.json` with the two absolute paths:

```json
{"om_python": "<folder>/om-venv/bin/python", "om_source": "<folder>/om-src/openmemory/api"}
```

```sh
python3 eval/compare/seed_openmemory.py <run dir>
```

The seeder and the adapter refuse to start, and say what is missing, when the source is not
that commit's or one of the four pinned packages has another version. The adapter also refuses
a question when nothing is seeded, when the homes belong to another `org.json`, when a home is
not byte for byte as it was seeded (its server log aside, which is not used), or when the
server does not read back what was written.

`run.py` goes on after such a refusal: it calls no model for the question and records it as a
`harness_error` with the reason, scored 0, unless the question has a saved answer, which stays.
**Such a row is not a score of OpenMemory.** A run over part of the questions keeps the rows of
earlier runs, so a file can hold both kinds. Ask one question first, and look for
`harness_error` in the `stop` fields before using a result.

The tests need none of this. To run them against the real server as well, name it:

```sh
python3 eval/compare/test_system_openmemory.py
OPENMEMORY_PYTHON=<folder>/om-venv/bin/python OPENMEMORY_SOURCE=<folder>/om-src/openmemory/api \
  python3 eval/compare/test_system_openmemory.py RealServer
```

## Isolation and reset

- **State.** Everything the server stores is in its home: a SQLite file and Qdrant's
  embedded store. Seeding makes one home per distinct set of vaults an asker may read, 20
  for set 2.
- **Between questions.** Each question gets a new server on a copy of its home, on a
  loopback port, and the copy is deleted when the question ends. The seeded homes are not
  written to, and no question sees a trace of another: OpenMemory logs each read, so a
  shared store would not stay the same.
- **Full reset.** `seed_openmemory.py <run dir> --reset` deletes `<run dir>/openmemory/`
  and builds it again. The embedding model stays, in `<run dir>/openmemory-models/`.
- **Personal memory and credentials.** The server's environment is built from nothing: no
  variable of the caller reaches it, `.env` files are not read, and Mem0's telemetry is off.
- **Limit.** The server is an ordinary process, not a container: it could reach the network
  and the files of the user who runs it. Its two known outside calls are cut off: the
  embedding model is read from disk with the hub offline, and OpenAI's address points at
  this machine.

## Supported tasks

What the setup gives an agent for each group of set 2, by construction. These are not
scores.

| Questions | Number | Supported? |
|---|---|---|
| Current value, as-of, supersession | 44 | Yes. The date, and what an entry replaces, are in the memory's text; OpenMemory records neither |
| Authorship, chain | 22 | Yes, from the text. The client name is OpenMemory's own mark of the writer, and only `list_memories` shows it |
| Kind, owner | 16 | Yes, from one memory per person and agent |
| Access | 36 | Only by the setup. OpenMemory has no accounts, so each asker gets a server that holds only what its chain may read, as for Basic Memory. Right answers here say nothing about OpenMemory |
| Read-set | 10 | No. There is nowhere to record what a writer had read |
| Code, code across repositories, history | 55 | No. OpenMemory does not index code and is given none |
| Facts about code (`fact-code`) | 16 | No. The ticket is in the memories, the file that defines the symbol is not |

Things to know when reading a score:

- **`list_memories` cannot list a home.** Mem0 1.0.11 returns 100 memories at most, a home
  of set 2 holds 406 to 459 (and one holds none), and the harness cuts any tool result to
  12,000 characters. In practice the agent has `search_memory`, which returns ten.
- **Memories are stored as written** (`infer: false`). With OpenMemory's default a model
  would rewrite them into facts, which costs money and may drop the writer or the date. A
  run with it would be a different configuration.
- **Local embeddings:** `bge-small-en-v1.5`, the model Basic Memory was run with, in place
  of OpenAI's `text-embedding-3-small`.
- **`created_at` is the day of seeding.** No tool lets a client set it.

## Cost

| Part | Estimate |
|---|---|
| Software, embeddings, seeding | $0. No paid API is called; the embedding model runs locally. 922 writes for set 2, a few minutes on a busy machine |
| The scoring agent, one run of the 199 questions | About $12 to $14, **an estimate and not a measurement** |
| OpenMemory's own model calls, as set up here | None. Its request to categorise each memory is answered by a stub in the seeder with "no categories"; no MCP tool shows categories |
| OpenMemory with its defaults | Unknown. At least three paid OpenAI requests per memory: fact extraction, embedding and categorisation. And one embedding per search |

The estimate takes the token counts of the two committed runs closest in kind, Basic Memory
and mcp-memory-service (`eval/compare/results/2026-12-06/`), at the [list price][prices] of
Claude Opus 5.5 on 2026-12-24: $0.20 per million tokens read from the cache, $20 per million
output tokens, and $5 per million for all other input, as if all of it were written to the
cache. It needs approval before it is spent.

Starting the server for a question takes about five seconds and is not part of the
question's own time.

## What has been checked

- The offline tests: the seeder, the adapter and the scoring of a small fixture through
  `run.py`, with a stand-in for the server and a scripted agent in place of the model.
- The same fixture against the real server at the versions above, with the same scores.
- Seeding all of set 2 on the real server: 20 homes, and every home answers both tools.

Not checked: any question of set 2 with a model, the dashboard, other vector stores, and
OpenMemory with its default models.

[src]: https://github.com/mem0ai/mem0/tree/540d23d610fcdc9a1f8795875c013af67d35ae93/openmemory
[removal]: https://github.com/mem0ai/mem0/pull/6530
[archive]: https://github.com/mem0ai/openmemory/tree/2df78cc48e5f688a771fee5b39899325accc2450/openmemory-archive
[newrepo]: https://github.com/mem0ai/openmemory/blob/2df78cc48e5f688a771fee5b39899325accc2450/README.md
[cavira]: https://github.com/CaviraOSS/LongMemory/tree/V2.1.5
[cavira-log]: https://github.com/CaviraOSS/LongMemory/blob/V2.1.5/CHANGELOG.md
[memory-py]: https://github.com/mem0ai/mem0/blob/540d23d610fcdc9a1f8795875c013af67d35ae93/openmemory/api/app/utils/memory.py
[mcp-py]: https://github.com/mem0ai/mem0/blob/540d23d610fcdc9a1f8795875c013af67d35ae93/openmemory/api/app/mcp_server.py
[mcp-http]: https://github.com/mem0ai/mem0/blob/540d23d610fcdc9a1f8795875c013af67d35ae93/openmemory/api/app/mcp_server.py#L496
[mcp-search]: https://github.com/mem0ai/mem0/blob/540d23d610fcdc9a1f8795875c013af67d35ae93/openmemory/api/app/mcp_server.py#L149-L224
[categories]: https://github.com/mem0ai/mem0/blob/540d23d610fcdc9a1f8795875c013af67d35ae93/openmemory/api/app/utils/categorization.py
[requirements]: https://github.com/mem0ai/mem0/blob/540d23d610fcdc9a1f8795875c013af67d35ae93/openmemory/api/requirements.txt
[mem0-server]: https://github.com/mem0ai/mem0/blob/540d23d610fcdc9a1f8795875c013af67d35ae93/server/README.md
[mem0-llms]: https://github.com/mem0ai/mem0/blob/540d23d610fcdc9a1f8795875c013af67d35ae93/docs/llms.txt#L416-L419
[qdrant2]: https://github.com/mem0ai/mem0/blob/v2.0.0/mem0/vector_stores/qdrant.py#L374
[getall2]: https://github.com/mem0ai/mem0/blob/v2.0.0/mem0/memory/main.py#L1041
[http-commit]: https://github.com/mem0ai/mem0/commit/13c7f84eecd3e42bcef5471b3f88b5cf1acdcaae
[infer-commit]: https://github.com/mem0ai/mem0/commit/924ac00c52616f41acae3ec6817fc9f33966534d
[prices]: https://platform.claude.com/docs/en/about-claude/pricing
