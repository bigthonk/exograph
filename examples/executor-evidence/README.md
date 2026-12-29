# Check a Factory retry from a fresh process

Would you retry a note append after losing its reply? The
[handoff reader](../../eval/exploration_handoff/README.md) answers from
counts before retry, after retry and after rebuilding. This example lets
it check an external measurement after the writer's home is gone. It needs
Python 3.11+ on Linux. It runs offline without Factory or a running server.

## Replay the public measurements

From the Exograph repository root, run this in a subshell. Only use the
trust flag for the reviewed synthetic inputs here or after the checks below.

```sh
(
set -eu
umask 077
example=examples/executor-evidence
fixtures="$example/fixtures"
work=$(mktemp -d)
export HOME="$work"
for arm in retry read_first; do
    python3 -IB "$example/verify.py" --trust-result --fixture "$arm" \
        < "$fixtures/comparison.json" > "$work/$arm.json"
    python3 -I -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["view"]))' \
        < "$work/$arm.json" | python3 -IB eval/exploration_handoff/reader.py
done
install -m 600 "$fixtures/2aee84df28ca4126a44fdf317c4acc34.json" "$work/measurement.json"
python3 -IB "$example/verify.py" --trust-result --fixture retry \
    --evidence "$work/measurement.json" < "$fixtures/receipt.json"
python3 -B -m unittest discover -s "$example" -v
rm "$work/retry.json" "$work/read_first.json" "$work/measurement.json"
rmdir "$work"
)
```

| Input | Verified counts | What reaches the reader |
| --- | --- | --- |
| Refreshed checksum, second append submitted | 1, 2, 2 | Check first, citing the duplicate |
| Read first, original decision already present | 1, 1, 1 | Defer. The control has a separate source and no retry finding |
| Separate export of another submitted retry | 1, 2, 2 | Check first, citing that export's own IDs |
| Missing, denied, inconsistent or wrong operation | Unknown | Defer on incomplete coverage, without a citation |

Only a **submitted** retry with verified counts of 1, 1, 1 refutes duplication
in this fixture. That case is simulated in the tests. The measured file
control saved one ID by exclusive create. It cannot answer a question about
`note_append`, even though it shares the request ID.

## Bring a result to the existing workflow

1. Follow the [workflow](../memory-workflow/WORKFLOW.md) identity, reach,
   currency and coverage checks. Independently confirm the trusted producer,
   original request, selected fixture, attempt and release for this recipient.
   Recheck access to Quill, Atlas and Loft and to the raw evidence on every
   read. A reference confers no access. If any check is unavailable, withhold
   the inputs. Keep the result, evidence and output inside the same audience.
2. Supply the trusted JSON bytes on stdin. For a
   [Factory #275](https://github.com/bigthonk/factory/pull/275) comparison
   select one arm, or pass its single measured row. The journal is inline.
   For a [Factory #399](https://github.com/bigthonk/factory/pull/399) export,
   supply the independently retained receipt and pass the already resolved
   private file as `--evidence`. This export covers submitted retries only.
   Use a stable, owner-only directory and regular file without links.
   No path, executable or authority comes from JSON.
3. Inspect `status` and `source`. The command exits 1 on `unknown`. Its
   incomplete `view` still tells the reader to defer. Only `verified` has a
   v1 `result` and a current finding. A complete view names the proposed
   retry as its `action`. The finding's `protocol` is the verified scope
   under the reader's names: operation, retry policy, `measurement_point`
   for the durability boundary and `revision` for the implementation
   revision. The reader compares the four labels exactly and defers on a
   difference or a gap. Use the view for this single current
   trial only. If there is a dispute or incomplete history, defer and
   review all the evidence together. No state, work or policy is created.

For Python, put this trusted example directory on the import path. The same
checks apply to `verify`. Pass a caller-selected path for an export and omit
`evidence` for the inline form.

```python
from verify import verify

checked = verify(receipt_bytes, fixture="retry", trusted=authorized_and_current,
                 evidence=local_file)
view = checked["view"]
```

## What the citation means

The [fixtures](fixtures/) came from separate synthetic runs of the installed
Exograph 0.2.0 with Factory at `c92f3661` (comparison) and `1b498f9b`
(receipt and evidence). Both use the [exploration sample](../exploration/sample.json)
request, its three r1 sources and one 60-second attempt within six minutes.
The two appends are steps of one attempt. The retry and read-first profiles
have different revisions, policies and independent histories.

The verifier checks the exact operation, profile, limits, target
`org/retry.md`, setup and whole attributed decision lines. It reconstructs
the fixed header from the setup stamp, verifies each prefix checksum, line
number, distinct write ID and available [line ID](../../docs/CONTRACT.md#44-line-ids-and-pointers),
then matches the rebuilt checksum to the final bytes. Setup is excluded
from counts. Identical decisions can share a line ID. The export also binds
the full request, header, attempt, reference and file digest to the receipt.
The inline form lacks reservation IDs. Its local citation uses the first
decision write ID for `attempt_id` and SHA-256 of the selected verified row
(sorted compact JSON) for `result_ref`. These handles only identify the
recording. Keep the original with it.

Trust the producer for what was executed, the lost reply, the physical
readbacks, the rebuild and the pairing of evidence with the reservation.
The report preserves checksums and journal lines, without independent
snapshots of every stage. Replacing both receipt and evidence can fool a
reader. The verifier accepts only these fixed English 0.2.0 shapes up to
32 KiB each. It cannot authenticate an operator, enforce live grants,
detect concurrent changes, count attempts across runs or establish crash
durability, hosted behavior or production retry safety.
