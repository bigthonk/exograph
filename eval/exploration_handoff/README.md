# Would a later reader recommend a blind retry?

A decision was saved but the acknowledgement was lost. Would you propose
retrying once on the latest checksum without looking for that decision?
The question is about a disposable fixture. A duplicate that survives an
index rebuild is a reason to check first. One durable copy would weaken
that objection for this fixture alone.

## Run from the repository root

Use Linux, Git, Python 3.11+ and the portable build. No account or model
is needed. Keep the work directory for replay.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH_BIN="$PWD/rattle/rust/target/debug/exograph"
work=$(mktemp -d)
handoff() {
    HOME="$work" python3 -IB eval/exploration_handoff/handoff.py \
        --binary "$EXOGRAPH_BIN" --state "$work/state" "$@"
}
handoff | tee "$work/preview.json"
```

Read the proposal, cited observations, procedure, budget and build digest.
Stop unless you approve this one synthetic trial. The following commands
use that preview's fingerprint. The second invocation must report zero
executions and the same measured result and citation.

```sh
approval=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["approval"])' < "$work/preview.json")
handoff --approve-fixture "$approval" | tee "$work/first.json"
handoff --approve-fixture "$approval" > "$work/replay.json"
```

Run the tests with the same binary. Setting `EXOGRAPH_BIN` opts into a
separate disposable integration trial. Without it that test skips.

```sh
HOME="$work" python3 -B -m unittest discover -v -s eval/exploration_handoff
```

## What changes the answer?

Each arm starts [the same reader](reader.py) in a fresh Python process
with its own empty home. It sees the proposed `action`, coverage and
each finding's protocol, current flag, failure flag and source. It gets
no verdict, arm name, state path or expected answer. The protocol comes
from the known procedures. The v1 request and result stay unchanged.

Read `arms["create first"].answer` and `arms["append first"].answer`
in `first.json`. The two experiments have the **same request ID**.

| What to compare | Proposed retry and [append trial](../../examples/investigations/retry.py) | [Factory control](https://github.com/bigthonk/factory/pull/256) |
| --- | --- | --- |
| Operation | Append a decision with `note_append` | Create a file exclusively |
| After the lost reply | Read the latest checksum and retry once | Repeat the same exclusive create once |
| Persistence check | Count copies after rebuilding the index | Reopen the closed file and read the saved IDs |
| Revision | SHA-256 of the approved executable | Factory replay at [c0e29db](https://github.com/bigthonk/factory/tree/c0e29db99a7f069e18e5e861bbd71a3461c5d09d/examples/proposal_roundtrip) |

Follow `comparisons` to each current source. Compare the fields in
`different` with `action` and check `missing` for unknowns. The append's
`citation` identifies the request, attempt, result, counts and limitations.
Its counts cover the first save, retry and rebuild. The [control](create.json)
preserves the public replay's `authorized.artifact` fields, including the
executor, source revisions and single saved ID. The control has no rebuild
count. A reader accepting that single ID as a refutation would recommend
a blind append. The `test_receipt_only_reader_and_dropped_control_fail_scoring`
test shows the scorer rejecting that answer and rejecting a correct choice
that drops the other observation.

| Evidence | Expected recommendation |
| --- | --- |
| Complete view with no result, or only a superseded result | Defer without a citation |
| Matching `[1, 2, 2]`, with the file control in either position or absent | Check first, citing the duplicate |
| Matching `[1, 1, 1]`, even beside a superseded duplicate | Consider one retry, citing the single copy |
| File control alone, even renamed, or another build | Defer with the differences |
| Missing operation on an otherwise matching trial | Defer with the gap |
| Inconclusive counts or a failed attempt | Defer and cite the limitation |
| Two matching trials, including contradictory counts | Defer for review with both sources |
| Partial view | Defer without exposing findings |

One execution supplies `measured` and the two orderings. The other arms
use separate controls. The report shows the v1 `result` and
the selector's matching `prior`. It counts well-shaped reader replies
(`exchanges`) separately from exact decisions with evidence (`correct`).
A stale citation fails even with the right recommendation. A run exits
nonzero on a mismatch, repeated work or an undecided measured trial,
even when the reader correctly defers. Nothing adopts a policy.

## Where this fits

1. In the [memory workflow](../../examples/memory-workflow/WORKFLOW.md),
   verify identity, access, current lines, coverage and original sources
   first. Use one audience throughout. The public
   [exploration sample](../../examples/exploration/sample.json) cites
   Quill, Atlas and Loft. No decision is attached.
2. The [investigation CLI](../../examples/investigations/README.md)'s
   default plan binds a different ID and evidence to an existing decision
   and allows two attempts. The direct-run test reproduces its rejection
   of the exploration request. The bridge keeps the original v1 request
   and one-attempt limit, calls the same executor
   and uses the investigation's interpretation and result functions.
   The executor discards a local reply and compares fresh reads with
   disk. It has a 60-second timeout.
3. Keep the plan, counts and receipt together in the private state
   directory. The bridge reserves the attempt before execution, verifies
   the receipt on replay and returns it to the selector as history at
   event 9, after the sample's eight events. A failed or interrupted trial
   also spends the budget. Compare the actual operation, retry steps,
   persistence check and revision with the intended action before using
   a result. Keep any unreadable sources out of the view and mark incomplete
   coverage. Only an owner can authorize a separate correction.

The comparison uses exact labels supplied by this fixture. It cannot
authenticate a source or infer compatibility between revisions. It never
runs Factory. To check the transcription, run `python3 -B -m examples.proposal_roundtrip`
in the pinned Factory checkout with a disposable home and compare
`authorized.artifact` with the corresponding fields in `create.json`.
The [absence](../../examples/negative-results/ABSENCE.md) and
[retest](../../examples/reproduction-check/README.md) examples also ask
the reader about hypothetical append counts alone. That shorthand accepts
only a single source containing just `counts` without action or protocol
metadata. All scored trials specify an action and require protocol evidence.

This is a deterministic test of evidence transfer. It assumes trusted,
stable fixture code, executable, scope and state. The approval token is
a content check. It cannot authenticate an operator. Losing the state
loses deduplication. The reader process isolates its inputs by convention
and is not a sandbox for untrusted code. No live access control, network
failure, external queue, free-form reasoning or production retry safety
is evaluated. A single copy would not establish a display bug.
