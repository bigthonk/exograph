# Mem0 eligibility for comparison set 2

Checked 2026-12-24 for [#570](https://github.com/bigthonk/exograph/issues/570).
**Eligible for the memory track. Scored run untested.** The harness can seed
and query the local library without a service account. No accuracy or ranking
is claimed from the offline fixtures.

| Item | Configuration |
|---|---|
| Project | [mem0ai/mem0 at v2.2.1](https://github.com/mem0ai/mem0/tree/94c3fe9f238f3dbf29c9ce98643bd71eb13077cd), Python [mem0ai 2.2.1](https://pypi.org/project/mem0ai/2.2.1/), [Apache-2.0](https://github.com/mem0ai/mem0/blob/v2.2.1/LICENSE). The watchlist's TypeScript tag is a separate release. |
| Access | Embedded [`Memory`](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/main.py), [local Qdrant](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/vector_stores/qdrant.py) and SQLite history. Public package and model downloads at setup. No Mem0, OpenAI or model hub key required. |
| Inclusion | Repeatable local storage and filtered search over synthetic notes. Exclude managed Mem0 and LLM extraction from this configuration because they change the access, cost or stored corpus. |
| Isolation and reset | One private run directory per seed, one SDK process per question, sequential use. Stop the runner and discard the run directory after saving results. A new run starts without prior memory. |
| Supported | `current`, `as-of`, `authorship`, `chain`, `kind`, `owner`, `supersession`, `access-person`, `access-autonomous`, `access-delegated`. The agent must interpret retrieved evidence. |
| Unsupported | `read-set` (no session reads recorded), `code`, `code-cross-repo`, `fact-code`, `history`, `history-past-state` (no repositories or Git tool). Retain these IDs and report them separately. |
| Cost estimate | Setup and retrieval each cost $0 in provider fees. Local compute, storage and download costs are unknown. The common answering agent is separately billable and requires spend approval. |

## Which OpenMemory?

Mem0's [OpenMemory application](https://github.com/mem0ai/mem0/blob/553e2751126b240632967339723260fa30421615/openmemory/README.md)
used a [Mem0 client](https://github.com/mem0ai/mem0/blob/553e2751126b240632967339723260fa30421615/openmemory/api/app/utils/memory.py).
Its maintainers announced its sunset and [removed it from the monorepo](https://github.com/mem0ai/mem0/commit/ea2ee0758635a9230bd60855c3fe339170f6cd18).
That application's tools and access controls would need separate evaluation.
Counting it again as an independent memory backend would duplicate Mem0.
The unrelated [CaviraOSS/OpenMemory](https://github.com/CaviraOSS/OpenMemory)
project, now [LongMemory](https://github.com/CaviraOSS/LongMemory), is also outside this row.
Both are untested here.

## Reproduce the local configuration

From the repository root on Linux with Python 3.12 and venv support, use a
fresh temporary directory. Only installation and `--prepare-models` require
network access. The latter downloads pinned public snapshots of
[BGE small English v1.5](https://huggingface.co/Qdrant/bge-small-en-v1.5-onnx-Q/tree/aa8f8b060edb00e03bfdd08813a2949946c8ba55)
and [BM25](https://huggingface.co/Qdrant/bm25/tree/22b8d2af71a76161e18dd432d2cee0eefa66e412).

```sh
run=$(mktemp -d)
cp eval/compare/sets/set2-org.json "$run/org.json"
cp eval/compare/results/2026-12-06/questions.json "$run/questions.json"  # the wording of the published full set-2 comparisons
python3 -m venv "$run/venv"
py="$run/venv/bin/python"
"$py" -m pip install mem0ai==2.2.1 qdrant-client==1.21.0 fastembed==0.10.0 \
  huggingface-hub==0.36.2 onnxruntime==1.32.0 numpy==2.5.5 tokenizers==0.23.3
"$py" -m pip freeze > "$run/packages.txt"
"$py" eval/compare/seed_mem0.py "$run" --prepare-models
"$py" eval/compare/seed_mem0.py "$run"
```

The seeder refuses to reuse `mem0/`, even after a failed seed. To reset just
the index, stop all processes using the run and remove only `"$run/mem0"`
before repeating the last command. This clears the SDK home, vectors, history
and seed summary. The `mem0-models/` cache contains public files. Use a fresh
run directory for a new comparison so partial reruns cannot mix results.

The SDK process starts with a dedicated home, an environment without inherited
API keys, [telemetry disabled](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/memory/telemetry.py)
and an offline model cache. Its unused LLM client gets a placeholder key and
a disabled endpoint. Leave optional spaCy out of this environment to prevent
[automatic model downloads](https://github.com/mem0ai/mem0/blob/v2.2.1/mem0/utils/spacy_models.py).
Warnings about missing spaCy are expected. The SDK uses the original text for
BM25 and skips spaCy entity extraction.

## What the agent sees

Each of 529 events goes through `Memory.add(infer=False)` once, in order.
Eighteen roster records go in the org vault. Event metadata carries the
fixture date, vault, note, title, category, writer, chain, event ID and explicit
replacement link where present. Only event text is embedded for a note,
so titles, dates and writers are returned as metadata. All versions remain
searchable. The harness omits answer fields, generated slots and read sets.
Recording this metadata
does not demonstrate native provenance tracking or temporal reasoning.

The adapter caps its only tool, `search_memory(query)`, at ten hits per call
without pagination. The harness computes the allowed vaults with
[reach.py](../../../eval/compare/reach.py)
from the question's `as` and `for`, applies those filters inside Mem0 and checks
the returned metadata. An empty reach yields no hits. This tests application
enforcement. The SDK receives a fixed synthetic user ID. It never authenticates
the asker or gets a path to a personal memory store.

Run the offline tests with `python3 eval/compare/test_system_mem0.py`.
They use standard-library stubs and the committed questions and scoring rules.
For an approved comparison, use the harness system name `mem0`, the same
question file, answering model, effort, prompt, identities and turn budget as
the other set 2 systems. Only the answering process needs the harness's
Anthropic credential. **After spend approval only**, run
`"$py" eval/compare/run.py "$run" mem0` with the same virtual environment
as the seeder. The worker inherits the runner's Python interpreter. This
command bills all 199 questions to keep IDs aligned. Report the unsupported
classes alongside the total and break out the supported classes separately.
Each question's worker compares a digest of all stored records and vectors with
the one of the seeding, and refuses a store that was changed.
Preserve `packages.txt`, `mem0/seed-summary.json` (pins, that digest,
input digest, counts and seed time), prompts, tool definitions, raw results
and failures. The runner excludes worker startup from timed agent calls.
Record startup as unknown unless measured separately.

For planning, the [earlier Basic Memory run](../../../eval/compare/results/2026-12-06/basic-memory.json)
used about 7.17 million input tokens including 5.29 million cached, and 99
thousand output tokens across 199 questions. Use the approved model's rates
for a rough budget and account for cache writes separately. Actual Mem0
answering tokens and dollar cost remain unknown.
