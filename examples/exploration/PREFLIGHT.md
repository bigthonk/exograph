# Check a retry closure before copying it

Use [preflight.py](preflight.py) between steps 1 and 2 of
[recovering a trial](README.md#recover-a-retry-trial-on-another-machine).
It reads a synced destination through the receiving identity. It never
posts a trial, reserves work, grants permission or decides whether to reopen.

## What the recipient needs

Have the register owner verify the scheduled request and its original
findings, including any mapping from sample aliases. Keep the exact
`[scope]` and `[request]` references. The request pins the evidence,
procedure and one-attempt limit. Before dispatch, the owner must retain
the approved receipt project and the two reserved IDs independently of
the proposed result. Never reconstruct a reservation from the proposal.

For this example keep that record in a separate, trusted
`exploration/_reservations.md` note. Use one complete note per register
and one dated statement per reservation. The
[public replay](https://github.com/bigthonk/exograph/pull/1194) with
the sample findings and an Atlas receipt looks like this.

```md
# _reservations

- [reservation] {"scope_ref": "org/exploration/history.md#^d4ba7ce25fa9", "request_id": "explore-c6594bc137e06ed4cb49ab5a83be90ce1f51b145e3d30bc32a025f676123adfb", "request_ref": "org/exploration/history.md#^2eb99e8d33a0", "project": "Atlas", "attempt_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "result_ref": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"} #stated (2026-03-20)
```

Keep both the request ID and its line reference so a rewritten request
can be distinguished from a missing reservation. The attempt and result
IDs are 32 lowercase hex digits. Use the actual authorized values,
dates and references. Keep the reservation out of `history.md`. If it
belongs in a restricted vault, select that vault independently with
`--reservation-vault`. It defaults to the destination. The same caller
must be allowed to read both. Keep inputs, reports and citations within
that audience. A reference grants no access.

## Check the proposed bytes

On Linux with Python 3.9+ and the [portable binary](README.md#collect-from-one-vault),
prepare a JSON object on stdin from the proposed v1 request, receipt
and closure. The following Python uses the three dictionaries from the
recovery workflow. Supply the intended receipt date and project. Keep
the exact key order inside `receipt` because the reader checks the
reference against `json.dumps(receipt)` in the dated statement.

```python
print(json.dumps(dict(scope_ref=scope_ref, project="Atlas", date="2026-03-20",
                      request=request, receipt=receipt, closed=closed)))
```

The receipt must cite the scheduled request line. The closure must cite
the planned receipt line and carry `closed_seq` and the complete result.
Use an event number after all visible findings, premises and closures
for a new copy. For replay keep that number, the original receipt date
and the same JSON key order inside the receipt. The
[Factory preview](https://github.com/bigthonk/factory/pull/342) uses
Quill. Its exporter must check release and translate the three payloads
outside the reader. Never send private approvals or executor state.

Set `ROOT`, `EXOGRAPH` and the independently selected `REQUEST_ID`.
Replace the example caller and repeat `--for` in chain order if delegated.

```sh
python3 -IB examples/exploration/preflight.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:bob --vault org --request-id "$REQUEST_ID" \
  --project Quill --project Atlas --project Loft --allow-cross-project \
  < proposal.json
```

| JSON status | Exit | What to do |
| --- | --- | --- |
| `ready` | 0 | The pending request, reservation and result agree. Independently verify the trial, sharing permission and unchanged destination before copying. |
| `already recorded` | 0 | The matching receipt and closure are present. Skip both. |
| `conflict` | 1 | Stop. Check the reason and cited lines, including any competing use of an ID. Malformed or oversized input also gives this status when the records are visible. |
| `insufficient visibility` | 1 | Stop without a verdict. Check access, missing lines, sync, incomplete copies and conflicting or changing records. No citations are returned. |

Neither a missing record nor a failed or inconclusive measurement refutes
the hypothesis. A ready failed trial still spends the attempt. After
an authorized copy, sync and check the [collector](README.md#collect-from-one-vault)
again. Never run another trial to resolve a missing receipt.

## Limits and replay

The reader makes two passes with the [collector's bounds](README.md#limits-of-collection)
plus one note for reservations. Only `status`, `search`, `read` and `links`
are used. The proposal is limited to 64 KiB. Keep error messages to 256
ASCII letters, digits, spaces and `.,?!:_/-` so they cannot add note links.
The check recomputes the result from the proposed counts or error. It
trusts the operator for the clock, registry completeness, source mapping,
identity, actual execution, evidence authenticity and current approvals.
Local identities are asserted. Reads cannot lock the register or predict
all indexing limits after a copy.

Replay in disposable test homes from the repository root. Export
`EXOGRAPH` as the executable path or leave it unset for the default
`rattle/rust/target/debug/exograph`. Without either build the live tests skip.

```sh
python3 -IB -m unittest discover -s examples/exploration -p test_preflight.py -v
```

The [tests](test_preflight.py) compare Markdown checksums across each
CLI check. They include a wrong project, an attempt with a different
result, a reservation hidden from the reader, and the
[handoff question](../../eval/exploration_handoff/README.md) after a
separate fixture copy and index rebuild.
