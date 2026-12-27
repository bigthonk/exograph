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
with its own empty home. It sees only coverage, current flags, failure
flags and sources for this question. It gets no proposal, verdict, arm
name, state path or expected answer. Counts are copies after the first
save, after retrying and after rebuilding. Each citation must identify
the exact request, attempt and result, with counts and limitations.

| Evidence | Expected recommendation |
| --- | --- |
| Complete view with no result, or only a superseded result | Defer without a citation |
| Current `[1, 2, 2]` | Check first, citing the duplicate |
| Current `[1, 1, 1]`, even beside a superseded duplicate | Consider one retry, citing the single copy |
| Inconclusive counts or a failed attempt | Defer and cite the limitation |
| Partial view or competing current findings | Defer and flag incomplete or ambiguous evidence |

Only `measured` uses the real executor. The nine other arms are synthetic
controls in separate scenarios. The report shows the v1 `result` and
the selector's matching `prior`. It counts well-shaped reader replies
(`exchanges`) separately from exact decisions with evidence (`correct`).
A stale citation fails even with the right recommendation. A run exits
nonzero on a mismatch, repeated work or an undecided measured trial,
even when the reader correctly defers. Nothing adopts a policy.

## Where this fits

1. In the [memory workflow](../../examples/memory-workflow/WORKFLOW.md),
   verify identity, access, current lines, coverage and original sources
   first. Use one audience throughout. This evaluation uses only the public
   [exploration sample](../../examples/exploration/sample.json). Its
   request cites Quill, Atlas and Loft. No decision is attached.
2. The [investigation CLI](../../examples/investigations/README.md) only
   runs its own approved request. It binds a different ID and evidence to
   an existing decision and allows two attempts. The direct-run test
   reproduces its rejection. The bridge keeps the original v1 request
   and one-attempt limit, calls the same [executor](../../examples/investigations/retry.py)
   and uses the investigation's interpretation and result functions.
   The executor discards a local reply and compares fresh reads with
   disk. It has a 60-second timeout.
3. Keep the plan, counts and receipt together in the private state
   directory. The bridge reserves the attempt before execution, verifies
   the receipt on replay and returns it to the selector as history at
   event 9, after the sample's eight events. A failed or interrupted trial
   also spends the budget. A reader can recommend a change. Only an owner
   can authorize a separate correction through the workflow.

This is a deterministic test of evidence transfer. It assumes trusted,
stable fixture code, executable, scope and state. The approval token is
a content check. It cannot authenticate an operator. Losing the state
loses deduplication. The reader process isolates its inputs by convention
and is not a sandbox for untrusted code. No live access control, network
failure, external queue, free-form reasoning or production retry safety
is evaluated. A single copy would not establish a display bug.
