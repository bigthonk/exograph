# Cognee

Looked at on 2026-12-03 (probe) and scored on 2026-12-03, 2026-12-04 and 2026-12-06.
Images `cognee/cognee:1.6.11` and `cognee/cognee-mcp:main-f63e43e`. Apache-2.0. About
33,800 stars on 2026-12-03; 1.6.11 was released on 2026-11-26. Revised 2026-12-11: every
statement below is from the project's own repository at commit [`f63e43e`][repo] (its
`pyproject.toml` says 1.6.11), read on that date, or from the committed result files.
Findings that rested only on the unpublished probes were removed; `../README.md` says
how these pages were made.

**Cognee scored highest of the nine tools on set 2**, and with PipesHub it is the tool
the stop test in `../README.md` has to be argued against.

## What its own material says

- **Users and tenants are enforced by the API by default.** Of the single-user
  setting `ENABLE_BACKEND_ACCESS_CONTROL=false`: "without it the API defaults to
  multi-tenant mode and every `/api/v1` call requires an authenticated user". For a
  deployment beyond a local demo the README points to its permissions guide
  ([README][readme]).
- **The MCP server has three connection modes.** Direct mode, the default, "directly
  imports and uses the cognee library with local databases". API mode "connects to an
  already running Cognee FastAPI server via HTTP requests", with an `API_TOKEN` that
  is "required if API has authentication enabled" ([MCP README][mcp]). So the API's
  access control reaches an agent through API mode, which is how set 2 ran it.
- **It has a code graph.** `code_search` lets a caller "inspect indexed symbols,
  dependencies, architecture, and change impact" ([MCP README][mcp]).
- **A model key is optional for storing and finding.** The image "ships with the
  GLiNER runtime baked in, so text ingestion and retrieval work in Docker without an
  LLM key"; a key is for "generated answers" ([README][readme]).
- **Telemetry is on unless turned off.** `send_telemetry` returns at once when
  `TELEMETRY_DISABLED` is set. Otherwise, its docstring says, every event carries an
  anonymous id, a persistent machine id, the user id, the tenant id, and a
  "pseudonymous ID derived from the full LLM API key when configured", sent "without
  sending the key or visible key fragments" ([`cognee/shared/utils.py`][utils],
  [`.env.template`][env]).

## Set 2

`eval/compare/results/2026-12-06/cognee2.json`: **127 exact**, 42,590 input tokens per
exact answer. The first run stopped at g096 when the API credit of the evaluation ran
out; its 150 answered rows were rebuilt from the run log, and the other 49 questions
were run afterwards. Both logs are beside the result file.

| Group | Exact |
|---|---|
| Access | 28 of 36 (person 11/12, delegated 5/12, autonomous 12/12) |
| Authorship, chain, kind, owner | 35 of 38 (authorship 11/12, chain 10/10, kind 7/8, owner 7/8) |
| Read-set | 0 of 10 |
| As-of, current, supersession | 40 of 44 |
| History | 0 of 34 |
| Code | 24 of 37 (code 12/15, code-cross-repo 4/6, fact-code 8/16) |

How it was set up (`eval/compare/system_cognee2.py`, `seed_cognee2.py`): the API server
with access control on, one tenant, a role per team and a dataset per vault; its MCP
server in API mode with the asking identity's key. What in that set-up bears on the
score:

- **Its own model was Claude Haiku**, smaller than the model that asked the questions.
  Its model calls for seeding and for answering are not in the result file.
- **In its favour:** each write's text carries its note title, path, date, writer and
  chain, and the roster is in the org dataset. Supersession is stated in the text and
  quotes the replaced entry. The adapter gives every `recall` a fresh session id and
  sends `code_search` as the `recall` it is defined as, so that askers who do not own
  a dataset can search it.
- **Against it:** read-sets were dropped. A delegated question was asked with the
  agent's key alone, since there is no way to act for someone. No git history was given
  to it.

On the 64-question sample of 2026-12-04, with less in each write, it scored 22 of 64
(`eval/compare/results/2026-12-04/cognee2.json`). On the first set of 22 questions it
scored 12 of 22 (`eval/compare/results/2026-12-03/cognee.json`; `../hands-on.md`).

## Not tried

A larger model inside Cognee, temporal search, session memory, Cognee Cloud, and any
size beyond set 2.

## What it means for Exograph

Cognee already has, in open source and under Apache-2.0, two things the vision asks
for: tenants, roles and users enforced by the server, and a code graph. On set 2 it
answered most access, authorship and time questions once the facts were written into
the text. Where Exograph differs is in what it is built on: the truth is a vault of
Markdown a person can read, no model is in the write path, git history is indexed, and
who wrote a line and what they had read are recorded by the server and returned in
answers. Whether those differences are worth a separate project is what the scored
questions are for.

[repo]: https://github.com/topoteretes/cognee/tree/f63e43e4bc7df671ed3ca32a3dc4cdec616fb805
[readme]: https://github.com/topoteretes/cognee/blob/f63e43e4bc7df671ed3ca32a3dc4cdec616fb805/README.md
[mcp]: https://github.com/topoteretes/cognee/blob/f63e43e4bc7df671ed3ca32a3dc4cdec616fb805/cognee-mcp/README.md
[utils]: https://github.com/topoteretes/cognee/blob/f63e43e4bc7df671ed3ca32a3dc4cdec616fb805/cognee/shared/utils.py
[env]: https://github.com/topoteretes/cognee/blob/f63e43e4bc7df671ed3ca32a3dc4cdec616fb805/.env.template
