# Recheck a handoff before acting

A receiver reads “Thursday” and spends time investigating. A second session
moves the launch to Friday in **another note**. The checksum of the Thursday
note still matches. A fresh detailed `read` of the cited line also checks
[`superseded_by`](../../docs/CONTRACT.md#44-line-ids-and-pointers), which
now points at the correction.

## In the memory workflow

1. Follow [the existing search and read steps](../memory-workflow/WORKFLOW.md).
   Check who you are, resolve disputes and history, and verify the sources.
   Keep the exact `lines[i].loc` of each observation you relied on from detailed
   `read`. For a source you rely on, also keep `loc` from a complete read of
   the file under `sources/`. Keep these original references with the intended
   action. Regenerating them at check time would lose the comparison.
2. Just before acting, supply the **receiver's** local root, identity chain,
   one vault and exact intended action independently. Use a trusted binary and
   local configuration. The handoff cannot select the program, root or caller.
   Local identity flags rely on local trust. Never expose them to remote users.
3. Stop on `review` or `unavailable`. After a change, reopen the evidence and
   follow the workflow again. A replacement may itself have been replaced.

For example, given the original detailed response `decision` and the whole
source response `source`, the receiver can use Python 3.9+ with
`examples/action-check` on the import path. Here the first observation was
the one checked.

```python
from action_check import check

handoff = {
    "scope": "schedule Juniper launch",
    "evidence": [decision["lines"][0]["loc"], source["loc"]],
    "expires": "2027-01-01",
}
# Later, after investigation
result = check(handoff, root=root, actor="agent:codex", principals=["person:alice"],
               vault="team/juniper", scope="schedule Juniper launch")
```

Or pass that same JSON object on standard input. With the portable
`exograph` on PATH, run from the checkout

```sh
python3 examples/action-check/action_check.py --root "$root" \
  --as agent:codex --for person:alice --vault team/juniper \
  --scope 'schedule Juniper launch' < handoff.json
```

Use `--binary` or the `binary` keyword for another build. Repeat `--for`
in chain order. Each observation reference contains exactly `vault`, `note`
(path), `lines` (a one-line span), `line_id` and `checksum`. A source reference
has just `vault`, `note` and `checksum`. Include at least one observation.
The optional `expires` and the line's `valid.to` are exclusive, by local day.
A year or month means its first day.

| Result | Exit | Meaning |
| --- | --- | --- |
| `proceed` | 0 | Every supplied reference still matches, each observation is in effect and no direct superseding edge was returned. |
| `review` | 1 | `changes` gives reasons and the affected original `ref`, with a new checksum or direct `superseded_by` locations where applicable. Handoff expiry affects the whole set. |
| `unavailable` | 2 | The check could not establish a complete answer. Missing and denied reads look alike. No partial results or tool errors are printed. Check the scope, references, access and server before retrying. |

## Limits

- Each check makes at most eight one-line `exograph call … read` requests,
  each in a fresh process with a shared ten-second timeout budget. The
  CLI accepts up to 32 KiB and the helper checks the same bound on
  re-encoded JSON. A scope or vault mismatch, undated observation, cut
  response, inaccessible line or more than eight replacements for a line
  yields `unavailable`. A deleted line may be past the end of the file.
- Any revision of a pinned file warrants review, even an unrelated append
  there. Edits to other notes matter when they affect the checked lines.
  Review includes future replacements, withdrawals (an end before the
  start), expired or future validity, unresolved citations or pointers,
  and reported anchor drift. Pin sources explicitly to catch edits to their
  contents. The check does not search for unlinked decisions, interpret
  prose, check for incoming contradictions or resolve the replacement chain.
- This compares the evidence the receiver can read. It cannot establish
  that the handoff is authentic, complete or appropriate for that action.
  Scope is an exact label. The command only reads and reports. It grants
  no permission and never executes the action. Reads are separate snapshots.
  A correction or access change can race a later read or land between check
  and action. Recheck after any delay and keep the action's own approval
  and concurrency checks in place.

## Reproduce

From the repository root with Git, Python and Cargo

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 examples/action-check/test_action_check.py -v
```

The tests use temporary homes and the [cold handoff](../../eval/handoff/)
`juniper/current` question. They keep the writer and reader open together,
put the correction in a different note, compare the result after deleting
and rebuilding the index, and exercise unrelated edits, expiry and loss of
access. Only fixture setup and the test writer change the synthetic root.
