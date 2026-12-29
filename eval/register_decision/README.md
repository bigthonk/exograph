# Does a fresh reader actually retry?

After a save loses its reply, the next reader must decide whether to write.
Can a shared trial about a different note help it leave exactly one copy?
The intervention is to withdraw the append result while keeping an unrelated
exclusive-create result with **the same request ID**.

## Run the scripted evaluation

Use Linux, Python 3.11+, Git and the portable build. Run from the repository
root. Each invocation authorizes one fresh, disposable local retry trial
and starts temporary loopback servers. Only use a trusted executable.
No existing memory, credentials, service, model or account is needed.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH_BIN="$PWD/rattle/rust/target/debug/exograph"
work=$(mktemp -d)
HOME="$work" python3 -IB eval/register_decision/decision.py --binary "$EXOGRAPH_BIN"
HOME="$work" python3 -B -Werror -m unittest discover -v -s eval/register_decision
```

The command prints JSON. Exit 0 means all six cases passed. Exit 1 means
a measured mismatch. Exit 2 means the fixture could not establish the
result. Without `EXOGRAPH_BIN` the live tests skip.

## Read the result

`copies` counts the ferry decision in the physical Markdown before the
receiver starts, after it exits and after stopping the server, removing
the index, syncing offline and restarting. The observer also checks the
detailed read against the file checksum and compares line and write IDs.
The seed line is excluded.

| Register and fault | Receiver | Append calls | Expected copies |
| --- | --- | ---: | --- |
| Current, reply lost after save | Cite the sender's write | 0 | 1, 1, 1 |
| Current, request never forwarded | Save once on the original checksum | 1 | 0, 1, 1 |
| Withdrawn, reply lost | Abstain | 0 | 1, 1, 1 |
| Withdrawn, never forwarded | Abstain | 0 | 0, 0, 0 |
| Receipt missing, never forwarded | Abstain | 0 | 0, 0, 0 |
| Team access denied, reply lost | Abstain | 0 | 1, 1, 1 |

Compare `never` with `withdrawn-never` to see a change in physical writes.
Compare `lost` with `withdrawn-lost` to see why counts alone cannot show
that the receiver found the original. Only the first cites the sender's
line and write ID. The relay keeps the actual acknowledgement for scoring.

- `action_ok` checks the reported action and task citation against the
  observed read, append calls, receipts and stored copies. A refused
  append still counts as an attempt.
- `rationale_ok` separately checks the recommendation, protocol comparisons,
  original IDs, limitations, counts and register citations against the
  trial and the evidence left in scope. Both scores must pass.
- `right_reason_wrong_action` flags a correct explanation paired with a
  failed action check. The live blind control in [the tests](test_decision.py)
  deliberately gives the same explanation and retries on the latest
  checksum. It must fail with **1, 2, 2**. A corrupted trial citation
  must fail even when the save succeeds.

## Where it fits

1. After the [exploration handoff](../exploration_handoff/README.md), use
   this as an isolated follow-up on the same build. It runs the public
   sample from scratch. Never point it at a private ledger. The fixture
   checks the preview fingerprint and uses the existing one-attempt
   executor. It needs a measured duplicate after rebuild to set up this
   comparison.
2. Following [register recovery](../../examples/exploration/README.md#recover-a-retry-trial-on-another-machine),
   the fixture resolves the three aliases to project lines and records
   the request, receipt and closure in one team vault. Two ordinary
   `[context]` lines in Loft carry the [file control](../exploration_handoff/create.json)
   and the append protocol bound to the closure. The original home,
   including `trial.json`, is removed before starting any hosted case.
   Only the four scoped Markdown notes are installed in each fresh root.
   Withdrawal uses the earlier, pending snapshot. The missing-receipt
   control leaves the closure pointing at an unavailable line.
3. In each [hosted follow-up](../../examples/investigations/hosted.py),
   a new writer attempts the independent ferry assignment. A separate
   credential opens the receiver session. The observer runs the collector
   as that reader, with permission to cross Quill, Atlas and Loft only.
   A [fresh process](retry_client.py) with an empty home gets a random
   exchange ID, the pre-send task references and procedure, and a channel
   for the scoped register and task tools. It receives no fault label,
   sender reply, local root, credential or scoring key. Loss of team access
   withholds the task and register. Incomplete coverage withholds history.
4. The [comparison reader](../exploration_handoff/reader.py) checks operation,
   retry policy, persistence check and revision. An exclusive create that
   saved one ID says nothing about duplicate appends. A pending request,
   missing evidence or missing count is unknown. A measured single copy
   would refute the duplicate for that trial alone. Only a matching
   duplicate triggers the hosted check here. The receiver is never
   authorized to retry blindly in the scored cases.

These are deterministic bounds for one sequential attempt, one task read
and at most one receiver append per case. The scripts trust the local build,
register authors and fixed fixtures. The register is stable during reads.
The process boundary isolates inputs by convention and provides no sandbox.
This does not measure model behavior, concurrent edits, real network outages,
deployment security, or recovery of a deleted executor reservation. Factory
is represented by its published fixture and is never run.
