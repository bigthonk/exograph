# Should we repeat this experiment?

The Maps team tried caching tiles. The median fell from 100 ms to 98 ms.
Someone else wants to run the same benchmark. What exactly did the team rule
out? Does the answer still apply after a model upgrade?

If the decision depends on something **not happening**, use the
[read-only inspection check](ABSENCE.md) to distinguish a measured absence
from a gap in the record.

Use this example at the start and end of the [memory workflow](../memory-workflow/WORKFLOW.md).
`results.py` uses the existing local stdio tools and a single derived note in an explicitly
chosen vault. Each invocation starts a fresh session. There is no chat history,
separate database or model call.

## Try it offline

Use Python 3.9+ and the portable Exograph binary. From the repository root,
these commands create an isolated, synthetic example. For an existing root,
skip the setup, use your own identity and choose a vault shared with the intended
readers. Put the report in that vault through your normal source import first.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH_BINARY="$PWD/rattle/rust/target/debug/exograph"
work=$(mktemp -d)
root="$work/root"
mkdir -p "$root/vaults/team/maps/sources"
printf '%s\n' 'schema = 2' 'organisation = "fernway"' \
  '[people.jonas]' 'teams = ["maps"]' '[people.tomas]' 'teams = ["maps"]' \
  > "$root/exograph.toml"
printf '%s\n' '# Bench' 'Finch 1.0, cold cache, quay-v1, 50 trials.' \
  'Median 98 ms versus 100 ms. The target was a 20% drop.' \
  > "$root/vaults/team/maps/sources/bench.md"
"$EXOGRAPH_BINARY" sync --root "$root" --no-fetch
example=examples/negative-results/results.py
```

Save this JSON as `$work/run.json`. Use short, single-line strings. Include
the exact model version and every condition that could affect the result.
`sample` counts completed trials. Choose a positive `minimum` before the run.

```json
{
  "hypothesis": "Caching tiles cuts median latency by 20%",
  "model": "Finch 1.0",
  "conditions": {"cache": "cold", "dataset": "quay-v1"},
  "sample": 50,
  "minimum": 40,
  "sources": ["sources/bench.md"],
  "outcome": "refuted",
  "result": "98 ms versus 100 ms baseline"
}
```

1. Check the report yourself. Preview the observation and its destination.
   Preview writes no notes. Review the root, actor, vault, data and citations.
2. Only if you approve, replace `PASTE_CONFIRMATION` with the printed
   `confirmation` value. A change to any part of the write, including the
   destination checksum or a cited revision, requires another preview.

```sh
python3 "$example" preview --root "$root" --as person:jonas --vault team/maps < "$work/run.json"
python3 "$example" save --root "$root" --as person:jonas --vault team/maps \
  --confirm PASTE_CONFIRMATION < "$work/run.json"
```

3. Save returns the vault, note and line ID. In another session, compare a
   proposed run. Omit `result` and `outcome`, and use the planned sample size.

```sh
python3 -c 'import json, sys
p = json.load(sys.stdin)
del p["result"], p["outcome"]
print(json.dumps(p))' < "$work/run.json" > "$work/proposal.json"
python3 "$example" lookup --root "$root" --as person:tomas --vault team/maps < "$work/proposal.json"
sed 's/Finch 1.0/Finch 1.1/' "$work/proposal.json" |
  python3 "$example" lookup --root "$root" --as person:tomas --vault team/maps
```

The first lookup reports `previously refuted under these premises` and the
measurement. The second reports `new question`, with both model versions in
`changed` and the unchanged conditions in `matched`. A different source set
or a new checksum at the same path also opens a new question. Record the
new run separately. The original measurement stays with its original premises.

## Reading the answer

| Recorded outcome | Meaning for an exact retry |
| --- | --- |
| `refuted` | The writer says the test ruled out the stated hypothesis under those conditions. Requires at least the stated minimum. |
| `failed` | The run failed, for example the harness timed out after zero trials. Record the failure in `result`. The hypothesis stays open. |
| `inconclusive` | Evidence was insufficient or conflicting. The hypothesis stays open even if the sample met the minimum. |

The writer chooses the outcome. The helper checks the sample threshold and
shows `sufficient_sample` for the proposal. It cannot judge statistical power,
verify the measurement against the report or settle conflicting runs. Review
each returned run. An `unknown` status means no matching record was available.
An `unknown` assessment means evidence for that run was unavailable.
Neither is evidence against the hypothesis. A tool error stops the command.

## Scope and limitations

- The helper checks identity through `status` and uses `read` within one vault.
  It uses the [dev-memory client](../dev-memory/memory.py), so the reported
  harness is `exograph-dev-memory 1`. It takes no settings from that example.
  Only `save` calls `note_append`. Local identities assume a [trusted machine](../team/README.md#local-identities-assume-a-trusted-machine).
  Everyone who can read that vault can read the result and cited paths.
  Keep sensitive inputs, previews and output private. Confirmation guards
  against mistakes. Anyone able to act as the writer can compute it.
- Use ordinary notes search for discovery. Look for the hypothesis in
  `experiments/negative-results.md`, then use its exact wording in `lookup`.
  The helper reads that note in full and skips superseded lines. Each
  `[experiment-v1]` observation is a writer's `#stated` account. It carries
  searchable JSON and ordinary source citations. Lookup compares all premise
  values exactly, including sample size and minimum. Key and source order
  do not matter.
- Cite 1–20 distinct `sources/…md` paths with simple names in that vault.
  The JSON including checksums must fit 2,000 characters. This is for small
  ledgers. The helper checks indexed whole-file checksums, even for a change
  outside the measurement. Sync after importing or correcting sources.
  Prefer separate paths for new revisions. A source read and a result append
  are separate calls, so avoid concurrent edits. On interruption, look up
  the result before trying another write.

## Verify

```sh
python3 -m unittest discover -s examples/negative-results -v
```

The tests use temporary homes and the binary above (or `exograph` on PATH).
They include the [continuity crash question](../../eval/continuity/timeline.py#L52).
Jonas saw a crash with the store off on just one phone. The reader recovers
both reports and the dispute stays open. The benchmark tests also delete
and rebuild the index and compare the answers.
