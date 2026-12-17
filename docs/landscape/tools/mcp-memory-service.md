# mcp-memory-service

Looked at on 2026-12-03 (probe) and scored on 2026-12-06. Version 13.2.1 from PyPI with
the `[sqlite]` extra. Apache-2.0. About 2,200 stars on 2026-12-03, and released that
day. Revised 2026-12-11: every statement below is from the project's own repository at
commit [`0e489fb`][repo] (its `pyproject.toml` says 13.2.1), read on that date, or from
the committed result file. Findings that rested only on the unpublished probe were
removed; `../README.md` says how these pages were made.

## What its own material says

- **What it is.** The README calls it "Persistent Shared Memory for AI Agent
  Pipelines": one self-hosted service with a REST API, MCP, OAuth, a CLI and a
  dashboard, in which "Memory is shared across all agents and runs" ([README][readme]).
- **The agent id is a label.** The README: "`X-Agent-ID` header — auto-tag memories by
  agent identity for scoped retrieval". The source is explicit about what that is:
  "The `X-Agent-ID` header is an **authorship attribution** signal, not an
  authentication or authorization credential: it only names who wrote a memory and
  grants no permission whatsoever" ([`utils/agent_context.py`][agent]). The caller
  supplies it, by header, by argument or by the `MCP_AGENT_ID` variable.
- **Authentication is separate, and off in the quick start for pipelines.** The
  OAuth guide's API-key example sets `MCP_ALLOW_ANONYMOUS_ACCESS=false`, commented
  "Require authentication" ([`docs/oauth-setup.md`][oauth]). The README's quick start
  for agent pipelines starts the server with `MCP_ALLOW_ANONYMOUS_ACCESS=true`
  ([README][readme]), and the changelog says anonymous users then get "full `read
  write` scope" ([historic changelog][changelog], entry for #621). So in that mode
  every caller that can reach the port may read and change every memory, whatever agent
  id it sends. That is the documented behaviour of an unauthenticated mode, not a
  defect.
- **OAuth scopes can be limited to a store.** OAuth 2.1 with dynamic client
  registration; scopes `read`, `write` and `admin`, and `offline_access` for refresh
  tokens ([`docs/oauth-setup.md`][oauth]). A
  "parameterized `read:<store>`/`write:<store>` scope grants just that store"
  ([`web/oauth/middleware.py`][mw]). The guide describes API-key authentication as
  suited to "single-user deployments".
- **Exact text is unique across stores.** "`content_hash` is unique across stores, so a
  conflict with another store is refused. The message says only that the content
  exists in another store: store names are often tenant or project names, and a
  store-scoped credential must not learn them" ([`storage/mixins/store.py`][store]).
- **A changed fact is refused by default.** Semantic deduplication "is on by default
  and rejects a new memory that is more than 0.85 similar to one stored in the last 24
  hours". Of an update that hits the rule: "The update is refused, so the old fact is
  the only one left to find." `MCP_SEMANTIC_DEDUP_MODE=supersede` "stores a match ...
  and marks the old memory superseded, instead of refusing the write"; "The default
  mode is still `reject`" ([`docs/BENCHMARKS.md`][bench]). The same page gives the
  reason for the rule: it keeps an agent that stores the same observation every session
  from filling the database with copies.
- **It ingests documents, not source code.** The supported formats are PDF, Word,
  PowerPoint, Excel, plain text, Markdown, JSON and CSV
  ([`ingestion/registry.py`][registry]).
- **It advertises itself on the local network by default.** `MCP_MDNS_ENABLED`
  defaults to `true` ([configuration guide][config]).
- **Its onboarding guide gives agents steps to follow.** The guide tool lists, under
  "On session start (REQUIRED)", a call to `memory_bootstrap_profile` with the words
  "follow returned rules" ([`server_impl.py`][impl]).

## Set 2

`eval/compare/results/2026-12-06/mms.json`, one run of 199 questions on 2026-12-06:
**83 exact**, 98,108 input tokens per exact answer.

| Group | Exact |
|---|---|
| Access | 28 of 36 (person 12/12, delegated 5/12, autonomous 11/12) |
| Authorship, chain, kind, owner | 13 of 38 (authorship 11/12, chain 0/10, kind 2/8, owner 0/8) |
| Read-set | 0 of 10 |
| As-of, current, supersession | 42 of 44 |
| History and code | 0 of 71 |

How it was set up (`eval/compare/system_mms.py`, `seed2_mms.py`): the HTTP server with
OAuth on, one store per vault, one OAuth client per identity with `read:<store>` scopes
for the stores it may read. Semantic deduplication was turned off for seeding, and
dates were given through a faked clock. The tool has no code tools, so the 71 code and
history questions are a forced 0. It has no way to say an agent acts for a person, so
a delegated question ran with the agent's own token. Because exact text is unique
across stores, 8 of the 529 writes collided and one question was lost, per the run
notes.

## Not tried

Other transports and backends, the dashboard, the optional contradiction model,
consolidation, `as_of` queries, and restoring from backups.

## What it means for Exograph

This is an actively maintained open-source memory shared by many agents, and its own
documentation draws the two lines that matter to Exograph. Who wrote something has to
come from a credential if anything is to rest on it; a label the caller supplies is
attribution only, as the project says. And a fact that changes must be stored as a
change: a similarity rule that protects against duplicates will, by default, refuse the
update too.

[repo]: https://github.com/doobidoo/mcp-memory-service/tree/0e489fb041cfe83887fb9f4229a652fe4b095d98
[readme]: https://github.com/doobidoo/mcp-memory-service/blob/0e489fb041cfe83887fb9f4229a652fe4b095d98/README.md
[agent]: https://github.com/doobidoo/mcp-memory-service/blob/0e489fb041cfe83887fb9f4229a652fe4b095d98/src/mcp_memory_service/utils/agent_context.py
[oauth]: https://github.com/doobidoo/mcp-memory-service/blob/0e489fb041cfe83887fb9f4229a652fe4b095d98/docs/oauth-setup.md
[changelog]: https://github.com/doobidoo/mcp-memory-service/blob/0e489fb041cfe83887fb9f4229a652fe4b095d98/docs/archive/CHANGELOG-HISTORIC.md
[mw]: https://github.com/doobidoo/mcp-memory-service/blob/0e489fb041cfe83887fb9f4229a652fe4b095d98/src/mcp_memory_service/web/oauth/middleware.py
[store]: https://github.com/doobidoo/mcp-memory-service/blob/0e489fb041cfe83887fb9f4229a652fe4b095d98/src/mcp_memory_service/storage/mixins/store.py
[bench]: https://github.com/doobidoo/mcp-memory-service/blob/0e489fb041cfe83887fb9f4229a652fe4b095d98/docs/BENCHMARKS.md
[registry]: https://github.com/doobidoo/mcp-memory-service/blob/0e489fb041cfe83887fb9f4229a652fe4b095d98/src/mcp_memory_service/ingestion/registry.py
[config]: https://github.com/doobidoo/mcp-memory-service/blob/0e489fb041cfe83887fb9f4229a652fe4b095d98/docs/mastery/configuration-guide.md
[impl]: https://github.com/doobidoo/mcp-memory-service/blob/0e489fb041cfe83887fb9f4229a652fe4b095d98/src/mcp_memory_service/server_impl.py
