# Graphiti

Looked at on 2026-12-03 (probe) and scored on 2026-12-06. `graphiti-core` 0.32.1 and
the reference MCP server 1.1.5, from the repository at commit [`736cc2a`][repo]. Apache-2.0.
About 33,300 stars on 2026-12-03. Revised 2026-12-11: every statement below is from the
project's own repository at that commit, read on that date, or from the committed
result file. Findings that rested only on the unpublished probe were removed;
`../README.md` says how these pages were made.

## What its own material says

- **What it is.** Graphiti "is a framework for building and querying temporal context
  graphs for AI agents." Each fact "has a validity window: when it became true, and when (if ever)
  it was superseded", and everything traces back to episodes, "the raw data that
  produced it" ([README][readme]).
- **It is a library, and the service is the user's to build.** "You supply the graph
  database, LLM, and embedder, and you build the service around it: ingestion, tenancy,
  access control, and operations" ([README][readme]).
- **The MCP and REST servers are reference implementations.** The README, under
  "Reference MCP and REST servers": "These servers are not production deployments."
  "The reference servers have no authentication, no authorization, and no
  prompt-injection protection. These omissions are intentional. Do not expose the
  reference servers to an untrusted network." And: "The servers do not authenticate
  callers. Any caller can read, change, or delete data in any `group_id`." The security
  policy puts reports about these limits out of scope ([README][readme],
  [`SECURITY.md`][security], [MCP server README][mcp]).
- **For production** it names two routes: the library inside a service that supplies
  "authentication, authorization, tenant isolation, and input controls", or Zep, the
  company's product built on Graphiti ([README][readme]).
- **A model is in the write path.** "Graphiti defaults to OpenAI for LLM inference and
  embedding"; Anthropic, Gemini, Groq and OpenAI-compatible endpoints are supported
  ([README][readme]).
- **Telemetry is on unless turned off.** "Telemetry is **opt-out**"; it uses PostHog
  and records an anonymous identifier, system information and the Graphiti version.
  `GRAPHITI_TELEMETRY_ENABLED=false` turns it off ([README][readme]).

## Set 2

`eval/compare/results/2026-12-06/graphiti.json`, one run of 199 questions on
2026-12-06: **51 exact**, 200,275 input tokens per exact answer.

| Group | Exact |
|---|---|
| Access | 24 of 36 (person 11/12, delegated 5/12, autonomous 8/12) |
| Authorship, chain, kind, owner | 4 of 38 |
| Read-set | 0 of 10 |
| As-of, current, supersession | 22 of 44 (as-of 9/16, current 9/16, supersession 4/12) |
| History and code | 1 of 71 |

How it was set up (`eval/compare/system_graphiti.py`, `seed_graphiti.py`): the
reference MCP server with FalkorDB. Each of the 529 writes was one episode, with its
date as the reference time, its writer and chain in the source description, and its
vault as the `group_id`. Three things in that set-up bear on the score:

- **The model was Claude Haiku**, smaller than the model that asked the questions, and
  the embedder was a local `nomic-embed-text` in place of the OpenAI default. A
  stronger model or the default embedder might score higher.
- **Access was the adapter's doing.** Graphiti's documented model is that the
  application chooses the groups for a caller, so the adapter did: the access scores
  measure that mapping, not Graphiti.
- **Supersession was left to its model.** The writes carry explicit links to what they
  replace; Graphiti works out validity from the text, and the seeder gave it no other
  way.

It has no code or git tools, so 71 questions are a forced 0. Its own model tokens for
seeding are not in the result file.

## Not tried

The REST server, Neo4j and the embedded database options, communities, the published
image, out-of-order writes, a larger model, the default embedder, and any real data
size.

## What it means for Exograph

Graphiti has the fullest model of time of the tools looked at: a fact is closed with
the dates it held, not deleted. Exograph's architecture borrows that idea and takes the
dates from the writer, where Graphiti takes them from a model. Graphiti says plainly
that identity, access control and tenancy belong to the service built around it.
Exograph is such a service, so the two are not alternatives for the same job.

[repo]: https://github.com/getzep/graphiti/tree/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2
[readme]: https://github.com/getzep/graphiti/blob/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2/README.md
[security]: https://github.com/getzep/graphiti/blob/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2/SECURITY.md
[mcp]: https://github.com/getzep/graphiti/blob/736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2/mcp_server/README.md
