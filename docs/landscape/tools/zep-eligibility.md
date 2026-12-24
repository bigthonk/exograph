# Zep Cloud eligibility for set 2

**Untested as of 2026-12-24.** Only the offline adapter tests have run.
[Zep's terms, §2.3(i)](https://www.getzep.com/legal/terms/) require prior written
consent for benchmarking for public or third-party disclosure. The internal
evaluation exception doesn't cover this public comparison. Keep Zep out of the
scored table pending that consent, a disposable project and spend approval.

| Field | Configuration reviewed on 2026-12-24 |
|---|---|
| Project and version | Zep Cloud [shared Context Graphs](https://help.getzep.com/v4/create-graph), REST API v4. The adapter uses Python's standard library. [zep-cloud 4.2.0](https://github.com/getzep/zep-python/tree/eb828804cdde21cb6c1b2353167237796e65df35) is the reference client. The hosted build and internal models are unknown and cannot be pinned here. |
| Licence and access | Commercial service under the terms above, with a project API key. The [client licence](https://github.com/getzep/zep-python/blob/v4.2.0/LICENSE) is Apache-2.0. [getzep/zep](https://github.com/getzep/zep/tree/5e9f35d7c7dcc7eb1d92f180d9296f39a8c64de8) distributes examples and integrations. Self-serve access is cloud only. Enterprise offers private deployment options. This profile excludes those and legacy Community Edition. |
| Isolation and reset | One fresh project per run, one new graph per vault, no Zep users or threads. Run `seed_zep.py RUN_DIR --reset` to delete the run's graphs and wait for completion. Retire the project and revoke the key afterwards. |
| Supported tasks | Search for current and past facts, supersession, authorship and chains. Access tests exercise the adapter's policy. No read-set, kind or owner lookup, code, git history or combined fact/code tools. Keep all 199 questions in the denominator and report unsupported tasks separately. |
| Setup estimate | [Published pricing](https://www.getzep.com/pricing/) charges one credit per started 350 bytes per episode. The 529 synthetic text episodes each fit in one unit even counting the JSON request body. Estimate 529 credits, about $1.32 at the Flex top-up rate of $25 per 10,000. Free includes 10,000 credits/month subject to limits. Flex starts at $125/month with automatic top-ups. |
| Query estimate | Zep lists retrieval and storage at zero credits. The separate scoring model costs money. Its tokens and cost are unknown until a run. No webhooks or connectors in this setup. |

## Relationship to Graphiti

Zep [uses Graphiti](https://github.com/getzep/zep/blob/5e9f35d7c7dcc7eb1d92f180d9296f39a8c64de8/README.md).
Count the two configurations in one backend family. The existing
[Graphiti result](graphiti.md) used `graphiti-core` 0.32.1, reference MCP server
1.1.5, FalkorDB, Haiku and local embeddings. This adapter tests managed extraction
and retrieval through Zep's [episode](https://help.getzep.com/v4/sdk-reference/graph/search-episodes)
and [edge](https://help.getzep.com/v4/sdk-reference/graph/search-edges) search endpoints.
Each tool returns up to five hits per readable vault in service order. The common
agent truncates results after 12,000 characters, so it may miss later vaults.

Both seeders use the same event text, writer and chain description and reference
time. Only Graphiti also receives the note title as the episode name. Neither
supplies read-sets or explicit supersession links. Here
[`reach.py`](../../../eval/compare/reach.py) selects graphs for the question's
`as` and `for`, including agent ceilings. The Graphiti adapter uses `as` alone.
Report this difference alongside access scores. A successful denial here measures
the application's choice of graphs. It cannot establish Zep's native permissions.

## Reproduction

Run `python3 eval/compare/test_system_zep.py` from the repository root with
Python 3.9 or later. It uses fake HTTP and model replies, exercises the committed
set 2 fixtures and calls the common scorer. This costs nothing and needs no keys.

Only after written consent and spend approval, provision an empty project with
no personal data, connectors or custom graph rules. Supply its key in
`EVAL_ZEP_API_KEY` and point `EVAL_ENV_FILE` at a private file containing only
the scoring account's `ANTHROPIC_API_KEY` assignment. Keep both outside the
repository. Use the original [published questions](../../../eval/compare/results/2026-12-06/questions.json)
for parity with Graphiti. The tracked set has the same IDs and answers with ten
chain prompts reworded.

```sh
run_dir=$(mktemp -d)
export EVAL_ZEP_APPROVED=1
python3 eval/compare/seed_zep.py "$run_dir" &&
  EVAL_MODEL=claude-opus-5-5 EVAL_EFFORT=low python3 eval/compare/run.py "$run_dir" zep \
    --questions eval/compare/results/2026-12-06/questions.json
python3 eval/compare/seed_zep.py "$run_dir" --reset &&
  unset EVAL_ZEP_API_KEY EVAL_ZEP_APPROVED
```

The credit estimate assumes one uninterrupted seed. A failed request can stop
seeding. Reset before trying again in a fresh run, and budget for repeated writes.
The seeder reads only `eval/compare/sets/set2-org.json`. It waits for each
[episode](https://help.getzep.com/v4/sdk-reference/graph/episode/add) to finish
indexing before sending the next. The common agent keeps its 24-turn budget
and starts fresh for each question. Keep the revision, prompt, questions, setup
time, billing records, failures and `results/zep.json` together. Keep the signed
`zep-state.json` private and use the same key through cleanup. Never reuse a run
directory or run seed, query and reset concurrently.

After an interruption, retry reset, including after a partial seed. It checks for
an outstanding creation by exact run-specific name and tracks asynchronous
[deletions](https://help.getzep.com/v4/sdk-reference/graph/delete) with the
[task API](https://help.getzep.com/v4/sdk-reference/task/get). A repeated delete
that returns HTTP 404 counts as absence without a task to poll. A lost creation
reply with no matching graph leaves reset unresolved, even if creation never
reached the service. Retry or retire the disposable project. Verify the project
is empty in the dashboard before retiring it, particularly if a response was lost.
If the key or state was lost, clean up the disposable project there. Graph deletion
alone gives no assurance about provider logs or backups.
