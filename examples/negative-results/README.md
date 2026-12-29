# Should we repeat this experiment?

The Maps team tried caching tiles. The median fell from 100 ms to 98 ms.
Someone else wants to run the same benchmark. What exactly did the team rule
out? Does the answer still apply after a model upgrade?

If the decision depends on something **not happening**, use the
[read-only inspection check](ABSENCE.md) to distinguish a measured absence
from a gap in the record.
When several inspections each cover part of the time, the
[coverage check](COVERAGE.md) finds the windows that none of them covers.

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

## Withdraw one measurement

Suppose a calibration check shows the clock stopped during the first run.
At the end of the workflow, import the report in the **same vault** and
check that it identifies the faulty run. For the offline example, run

```sh
printf '%s\n' '# Calibration' 'The clock stopped during the 98 ms run.' \
  > "$root/vaults/team/maps/sources/calibration.md"
"$EXOGRAPH_BINARY" sync --root "$root" --no-fetch
```

Save this as `$work/correction.json`. Copy the original measurement's
`line_id` from `lookup` in place of `PASTE_LINE_ID`. The ID must identify
exactly one current measurement. Include a trial label in `result` when
recording otherwise identical runs, since identical lines share an ID.

```json
{
  "line_id": "PASTE_LINE_ID",
  "verdict": "withdraw",
  "reason": "The clock stopped during this run",
  "sources": ["sources/calibration.md"]
}
```

Review the original run, author, correction and cited revision in the
preview. Only after approval, use its confirmation for the same input.
Then have the next investigator look up the original proposal again.

```sh
python3 "$example" preview --root "$root" --as person:jonas --vault team/maps < "$work/correction.json"
python3 "$example" save --root "$root" --as person:jonas --vault team/maps \
  --confirm PASTE_CONFIRMATION < "$work/correction.json"
python3 "$example" lookup --root "$root" --as person:tomas --vault team/maps < "$work/proposal.json"
```

The original run remains visible with `assessment` set to `invalidated`.
`corrections` gives the reason, evidence, author and line ID of each review.
Retrying a current correction as the same writer with the same evidence
reports the existing correction ID and writes nothing. If a later note
supersedes that correction, it stays in the history with `superseded` set
to `true`. Only current reviews affect the assessment. To reissue a
superseded correction, preview and confirm it again. The note checksum in
the new review gives it a distinct line ID even on the same day.

If the calibration report changes, sync and read the revised report.
Lookup shows `unknown` until the evidence can be verified. If the same
reason and verdict still hold, preview the **same correction JSON** as
the same writer. Check both the new citations and the `[supersedes]`
pointer to your earlier review. Confirming appends both lines together.
The earlier review stays visible with its original checksums. This only
refreshes your own matching correction. Other writers, verdicts, reasons
or source paths need separate review.

The helper appends a cited `[contradiction]` pointing at the measurement.
To contest a withdrawal, follow the same steps with `"verdict": "uphold"`,
your reason and evidence, targeting the **original run**. This adds an
`[endorsed]` line. Both reviews remain visible. Only this helper's
`experiment-review-v1` convention in this note contributes to the assessment.
General notes search can still find the original claim. Use `lookup` before
relying on it.

## Reading the answer

Check `assessment` before using the historical `outcome`.

- `invalidated` requires an unopposed withdrawal by the original human
  writer. Both lines must have a write ID and recorded authorship with the
  same person acting alone. Other runs keep their own assessments.
- `disputed` means the withdrawal lacks the original writer's authority,
  or both verdicts appear. Order and vote counts never break a tie. Review
  the evidence with the writers or record a fresh run.
- `unknown` includes ambiguous review targets and unavailable evidence
  for current reviews or the run. A current correction's `verified` flag checks the
  resolved pointer and current citations against the saved checksums.
  A changed or inaccessible report cannot restore a refutation.
- With no withdrawal and available evidence, compare the premises and
  read the outcome as before.

| Recorded outcome | Meaning for an exact retry |
| --- | --- |
| `refuted` | The writer says the test ruled out the stated hypothesis under those conditions. Requires at least the stated minimum. |
| `failed` | The run failed, for example the harness timed out after zero trials. Record the failure in `result`. The hypothesis stays open. |
| `inconclusive` | Evidence was insufficient or conflicting. The hypothesis stays open even if the sample met the minimum. |

The writer chooses the outcome. The helper checks the sample threshold and
shows `sufficient_sample` for the proposal. It cannot judge statistical power,
verify the measurement against the report or settle conflicting runs. Review
each returned run. An `unknown` status means no matching record was available.
An `unknown` assessment means the helper could not verify that run or its reviews.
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
  The helper reads that note in full and skips superseded runs. Each
  `[experiment-v1]` observation is a writer's `#stated` account. It carries
  searchable JSON and ordinary source citations. Lookup compares all premise
  values exactly, including sample size and minimum. Key and source order
  do not matter.
- Cite 1–20 distinct `sources/…md` paths with simple names in that vault.
  Observation text including checksums and any pointer must fit 2,000
  characters. This is for small ledgers. The helper checks indexed
  whole-file checksums, even for a change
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
both reports and another writer's objection leaves the cause disputed.
The `Handoff` tests in [test_results.py](test_results.py) withdraw one of
two measurements, retry the correction, refresh revised evidence and
check conflicting reviews, hidden evidence and recovery after an index rebuild.
