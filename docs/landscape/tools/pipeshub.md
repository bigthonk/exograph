# PipesHub

Looked at on 2026-12-03 (probe) and scored on 2026-12-03, 2026-12-04 and 2026-12-06.
Image `pipeshubai/pipeshub-ai:1.3.0` with the v1.3.0 compose file. Apache-2.0, with an
enterprise licence for `ee` folders. About 4,200 stars on 2026-12-03; v1.3.0 was
released on 2026-11-22. Revised 2026-12-11: every statement below is from the project's
own README at the tag [`v1.3.0`][readme] or its repository at commit
[`f906f28`][main] (`main` on 2026-12-03, ahead of that release), read on 2026-12-11, or
from the committed result files. Findings that rested only on the unpublished probe
were removed; `../README.md` says how these pages were made.

**With Cognee, one of the two tools nearest to `docs/VISION.md`.** The watchlist's
first reading, that PipesHub has no code understanding, was wrong.

## What its own material says

- **What it is.** Permission-aware search and cited answers across workplace tools,
  for people and for agents through MCP. "Every tool call is filtered by the asking
  user's permissions, and every answer cites the blocks it came from"
  ([README, v1.3.0][readme]).
- **What it runs on.** "Data sits in a knowledge graph (Neo4j by default, or
  ArangoDB), a vector store (Qdrant), and MongoDB", with Redis as the cache. The models
  are the user's: an embedding model, local by default, and an LLM
  ([README, v1.3.0][readme]).
- **It has a code graph.** The README at `main` reports a code-graph accuracy test run
  by the PipesHub team ([README at `main`][main-readme]).
- **What is in the enterprise edition.** "PipesHub is open source and complete on its
  own. Enterprise Edition adds what larger organizations need": multi-tenancy, single
  sign-on, SCIM provisioning, collaborative chat, group permissions, audit logs, usage
  and billing, and agent and app governance. "A few features live in `ee` folders
  under the PipesHub Enterprise License"; running that code in production needs a
  licence key ([README at `main`][main-readme]). The v1.3.0 README does not have this
  section.
- **Telemetry is on unless turned off, at `main`.** `TELEMETRY_COLLECTION_FLAG` is the
  "Master switch for telemetry"; unset, it falls back to `TELEMETRY_DEFAULT_ENABLED =
  true` ([`telemetry/flag.ts`][flag], [`edition.ts`][edition]). Not checked at v1.3.0.

## Set 2

`eval/compare/results/2026-12-06/pipeshub2.json`, one run of 199 questions on
2026-12-06: **115 exact**, 115,146 input tokens per exact answer.

| Group | Exact |
|---|---|
| Access | 27 of 36 (person 11/12, delegated 4/12, autonomous 12/12) |
| Authorship, chain, kind, owner | 26 of 38 (authorship 11/12, chain 7/10, kind 7/8, owner 1/8) |
| Read-set | 0 of 10 |
| As-of, current, supersession | 41 of 44 |
| History | 0 of 34 |
| Code | 21 of 37 (code 15/15, code-cross-repo 5/6, fact-code 1/16) |

How it was set up (`eval/compare/system_pipeshub2.py`, `eval/compare/pipeshub2/`): its
built-in MCP endpoint, a person asking with a personal access token and an agent with
its service account's token. What in that set-up bears on the score:

- **Its own model was `claude-haiku-5-5`** with a small local embedding model
  (`all-MiniLM-L6-v2`), smaller than the model that asked the questions. Its model use
  at indexing is not in the result file.
- **In its favour:** each document starts with `Date:` and `Chain:` lines, a replacing
  write gets a `Supersedes:` line, and document dates were set to the event date.
- **Against it:** read-sets had no place. An agent's owner and kind were only in its
  service account's description. A delegated question was asked as the agent alone.
  The repositories were pushed from disk by one user and no code-host connector was
  used, so nothing in the set-up gave it history.

The cost per answer is the highest of the memory tools after Graphiti, about five times
Exograph's.

On the 64-question sample of 2026-12-04, with less in each write, it scored 25 of 64
(`eval/compare/results/2026-12-04/pipeshub2.json`). On the first set of 22 questions it
scored 14 of 22 (`eval/compare/results/2026-12-03/pipeshub.json`; `../hands-on.md`).

## Not tried

Cloud connectors and the permissions they mirror, SSO, multi-tenancy, the OAuth flow
for MCP, a larger model or embedder, and any size beyond set 2.

## What it means for Exograph

PipesHub enforces who may see what from a credential and has a code graph, under
Apache-2.0. Its centre is documents from workplace tools, with code added; Exograph's
is notes and code in git. On set 2 it answered most access and time questions and
every plain code question, and none on history or read-sets. It is a stack of data
services where Exograph is one binary and a folder. Audit logs and group permissions
are in its enterprise edition; Exograph keeps access control and audit in its
Apache-2.0 core (`docs/decisions/2026-12-05-access-audit-sso-stay-open.md`).

[readme]: https://github.com/pipeshub-ai/pipeshub-ai/blob/v1.3.0/README.md
[main]: https://github.com/pipeshub-ai/pipeshub-ai/tree/f906f28c887db6fd939586efa9a153b3d414989e
[main-readme]: https://github.com/pipeshub-ai/pipeshub-ai/blob/f906f28c887db6fd939586efa9a153b3d414989e/README.md
[flag]: https://github.com/pipeshub-ai/pipeshub-ai/blob/f906f28c887db6fd939586efa9a153b3d414989e/backend/nodejs/apps/src/libs/services/telemetry/flag.ts
[edition]: https://github.com/pipeshub-ai/pipeshub-ai/blob/f906f28c887db6fd939586efa9a153b3d414989e/backend/nodejs/apps/src/edition.ts
