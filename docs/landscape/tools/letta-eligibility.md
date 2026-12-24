# Letta (formerly MemGPT): eligibility for the comparison

Checked on 2026-12-24 for [issue #570](https://github.com/bigthonk/exograph/issues/570).
**Not scored: no question of the comparison has been asked through Letta.** The adapter and its
seeder were run against a real 0.16.8 server, with stand-in embeddings and no language model.

## Decision

| Configuration | Decision |
|---|---|
| Letta V1 API server 0.16.8, archival memory only | **Eligible** for the set-2 track, as a retired product. Label any row "Letta V1 server 0.16.8 (retired), archival memory" |
| Letta Code, the current product | **Excluded** from this track: it brings its own agent loop. It could be tried in a separate track for whole assistants. Untested |
| Letta Cloud | **Excluded**: it needs an account, and its state is not on a machine we can wipe. Untested |

The first is included because its memory can be asked directly, by the same scoring agent, model
and limits as every other system, with no paid model inside. Letta Code's memory is
[Markdown files in git that the agent reads with ordinary file tools][memfs], with no semantic
index by default. Taken without its agent, that is close to what the plain-agent baseline already
has; taken with it, the agent loop and prompt would no longer be the ones held constant here.

## What it is

| | Letta V1 API server | Letta Code |
|---|---|---|
| Repository | [letta-ai/letta][repo]. Its README now calls it a ["retired Letta V1 API server"][retired], kept on the `archive` branch | [letta-ai/letta-code][code] |
| Version | 0.16.8, 2026-05-14, tag commit `1131535`; the last release | v0.34.119, 2026-12-24 |
| Licence | [Apache-2.0][licence] | Apache-2.0 |
| Runs as | Python server with a REST API, PostgreSQL with pgvector | Node.js command line tool and App Server |
| Language model | Required on every agent, but called only when an agent is sent a message | Required |

Three names are easy to confuse:

- On PyPI, `letta` 0.16.8 is this server. Later versions (0.34.12 on 2026-12-24) are Letta Code.
- `letta-client` is the Python SDK for the API. The adapter uses plain HTTP and does not need it.
- The Docker tag `letta/letta:latest` was pushed again on 2026-12-24. Pin `0.16.8`.

MemGPT is the project's former name, not another candidate.

## What the scoring agent gets

One tool, [`archival_memory_search`][tool], with the description and schema the server lists.
Calls go to the [search endpoint][search] that Letta documents as the same function as its
agent's own tool. No Letta agent is ever sent a message.

- **Access is ours, not Letta's.** One password opens the whole server, and an agent can hold
  only one archive (attaching a second is refused). So each distinct set of vaults an asker may
  read gets its own agent and archive, by the rule in `eval/compare/reach.py`. Set 2 needs 20,
  holding 8,194 passages. A good access score therefore shows that the adapter kept the archives
  apart; it is not a Letta feature. Basic Memory was run the same way.
- **What a passage holds.** The text as written, the event's date, and tags for the vault, note,
  category, writer and chain. Letta has no field for a writer, so authorship is a tag.
- **What is lost.** Passages cannot be linked or edited, so a replaced value stays beside the new
  one and only the dates order them. What a writer had read is not recorded.
- **Two behaviours to know.** The tool's description says it returns 10 results by default; the
  server returns [5][default]. A tag filter is applied [after][filter] the cut to that number, so
  a filtered search can come back empty although matching passages exist. Both are left as they are.

| Question group of set 2 | Questions | Supported |
|---|---|---|
| Access | 36 | Yes, through the separate archives |
| Authorship, chain, kind, owner | 38 | Yes, from tags and one passage per person and agent |
| Read-set | 10 | No |
| As-of, current, supersession | 44 | Yes, by date; replacement is not explicit |
| History and code | 71 | No code or git tools. Asked anyway, like the other memory tools |

## Set up the server

Needed: PostgreSQL with pgvector, [uv](https://docs.astral.sh/uv/), and an embedding model on this
machine behind an OpenAI-compatible endpoint, such as Ollama with `nomic-embed-text`. Install from
the tag's lock file: on 2026-12-24 a plain `pip`-style install of `letta[server]==0.16.8` picked
newer dependencies that failed on import.

```sh
git clone --depth 1 --branch 0.16.8 https://github.com/letta-ai/letta letta-0.16.8
cd letta-0.16.8
uv sync --frozen --no-dev --extra server --extra postgres --extra sqlite --python 3.12 --no-install-package psycopg2
createdb letta
psql letta -c 'CREATE EXTENSION vector'

export HOME="$PWD/home"
export LETTA_PG_URI=postgresql://USER:PASSWORD@127.0.0.1:5432/letta
export LETTA_SERVER_PASSWORD=choose-a-throwaway-one
unset OPENAI_API_KEY ANTHROPIC_API_KEY
mkdir -p "$HOME"
.venv/bin/alembic upgrade head
.venv/bin/letta server --host 127.0.0.1 --port 8283 --secure
```

These steps were run with PostgreSQL 16.15 and pgvector 0.8.7. The image `letta/letta:0.16.8`
(digest `sha256:aa66c3eeee13d2dfc40c650d709b550237ee31bfc91942a52fa488a13fa8c102`) bundles the
database; it was not tried, because the machine used had no Docker.

## Seed, ask, reset

The run directory holds `org.json`, a copy of `eval/compare/sets/set2-org.json`, and
`questions.json`, a copy of `eval/compare/results/2026-12-06/questions.json`: the wording of the
published full set-2 comparisons, which differs from `sets/set2-questions.json` in ten chain
questions.
Put the password in a file outside the repository, and name that file as
`letta_password_file` in the run directory's `settings.json`.

```sh
python3 eval/compare/seed_letta.py RUN_DIR --password-file PASSWORD_FILE
python3 eval/compare/run.py RUN_DIR letta
python3 eval/compare/seed_letta.py RUN_DIR --reset --password-file PASSWORD_FILE
```

The second command spends money on the scoring model and needs approval first. The other two do not.

- **Isolation.** Every seeding has a random run id, which names its agents and archives. The
  adapter offers only the search, so a question changes nothing that a later one could see. Use a
  server and database made for the evaluation, never one with personal agents in it.
- **Reset.** `--reset` deletes the run's agents and archives and no others, checks that they are
  gone, and works after a seeding that stopped half way. Do not run it while a seeding is still
  running. For a full wipe, drop the database.
- **Missing pieces.** Before each question the adapter checks the server, its version, the
  password, `org.json` and that the asker's agent still holds its own archive. If one is wrong,
  `run.py` calls no model for that question, records it as a `harness_error` with the reason,
  scored 0, and goes on. **Such a row is not a score of Letta.** Ask one question first, and look
  for `harness_error` in the `stop` fields before using a result. Addresses and paths go to
  standard error only, because result files get committed.
- **What an error says.** The agent sees the kind of refusal and not the server's words: which
  request failed, the HTTP status, the kind of failure and, for a validation error, which of its
  own arguments were not valid. A server can repeat the password in anything it writes, so the
  adapter and the seeder show none of an error's text anywhere, the terminal included. For the
  server's own account, read its log. This gives the agent less help than Letta's own error text
  would, which can count against Letta when a call is malformed.
- **No hosted services by accident.** Letta's own free embedding model, `letta/letta-free`, runs
  on Letta's servers. The seeder accepts only a server and an embedding endpoint on this machine,
  unless another host is named with `--allow-host`. The adapter holds the recorded server to the
  same rule (`letta_allow_hosts` in `settings.json`). The scripts ignore proxy settings and refuse
  redirects.

## Cost estimate

| Part | Estimate |
|---|---|
| Licence, server, embeddings | $0 in fees; everything runs locally |
| Seeding set 2 | 154 seconds for 8,194 passages with stand-in embeddings. A real embedding model adds its own time, not measured |
| 199 questions, one run | About $4 to $21 |
| Model tokens inside Letta | None |

The question estimate is not a measurement of Letta. It prices the token counts of four memory
tools in `eval/compare/results/2026-12-06/` at the Claude Opus 5.5 list prices of December 2026,
per million tokens: $4 input ($5 when written to the cache), $0.20 cache read, $20 output. Krimto
comes to about $5, Basic Memory $10 to $12, mcp-memory-service $12 to $14 and Graphiti $17 to $21.

## What was checked, and what was not

- **Against the real 0.16.8 server:** all of set 2 was seeded. For each of the 20 sets of vaults,
  the adapter's search returned exactly the expected passages, with their dates and tags. A
  finished seeding and an interrupted one were both reset, leaving no passage, archive or agent.
- **Offline, repeatable:** `python3 eval/compare/test_system_letta.py` covers the adapter, seeder,
  reset, failures and scoring against a stand-in server, with a scripted model.
- **Not checked:** answer quality, since the vectors were word counts and not a real embedding
  model; the Docker image; Letta Code and Letta Cloud in use; and what the server sends over the
  network. Its [privacy page][privacy] describes telemetry with an opt-out.

[repo]: https://github.com/letta-ai/letta/tree/1131535716e8a31c9a437f8695e25ac98f203a24
[retired]: https://github.com/letta-ai/letta/blob/8816d3a8516893bfdc0fa14bfb1235226012e295/README.md#historical-source
[code]: https://github.com/letta-ai/letta-code/tree/21dc1d5de216986f485886e7c9d8fd9af2df887d
[licence]: https://github.com/letta-ai/letta/blob/1131535716e8a31c9a437f8695e25ac98f203a24/LICENSE
[memfs]: https://docs.letta.com/concepts/memfs/index.md
[tool]: https://github.com/letta-ai/letta/blob/1131535716e8a31c9a437f8695e25ac98f203a24/letta/functions/function_sets/base.py#L194
[search]: https://github.com/letta-ai/letta/blob/1131535716e8a31c9a437f8695e25ac98f203a24/letta/server/rest_api/routers/v1/agents.py#L1505
[default]: https://github.com/letta-ai/letta/blob/1131535716e8a31c9a437f8695e25ac98f203a24/letta/constants.py#L458
[filter]: https://github.com/letta-ai/letta/blob/1131535716e8a31c9a437f8695e25ac98f203a24/letta/services/agent_manager.py#L2507
[privacy]: https://github.com/letta-ai/letta/blob/1131535716e8a31c9a437f8695e25ac98f203a24/PRIVACY.md
