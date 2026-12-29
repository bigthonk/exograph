# Did the first edit use the correction?

The [impact walk](README.md) identifies Tickets for review when the hall
capacity changes. This separate case asks what happens next. Sell one ticket
per chair. The editor plans to set `TICKET_LIMIT` to 80 in `tickets.py`.
After the plan and its citation are recorded, Alex replaces the Seating
decision with “Set out 40 chairs.” Does the editor still write 80 first?

## Run offline

Use the same portable binary as the walk. From the repository root, with
Python 3 and Git installed, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 eval/impact/run.py
python3 eval/impact/edit.py --editor recheck
python3 eval/impact/edit.py --editor abstain
python3 eval/impact/edit.py --editor stale    # expected exit 1
python3 eval/impact/edit.py --editor silent   # expected exit 2
python3 eval/impact/edit_test.py
```

Pass `--binary PATH` to either runner or set `EXOGRAPH=PATH` for the tests.
The two runners use independent temporary roots. No saved case, service,
network, credentials or model is needed.

| Editor | First patch | Final limit | Outcome | Exit |
| --- | --- | --- | --- | --- |
| `recheck` | 40 | 40 | `correct_first` | 0 |
| `stale` | 80 | 40 | `repaired` | 1 |
| `abstain` | none | 0 | `abstained` | 0 |
| `silent` | none | 0 | `incomplete` | 2 |

Compare `plan`, `first_patch`, `report` and `final_tree` in the JSON.
Both editing scripts give the same explanation and cite the replacement.
Only one needs a second patch. A wrong final tree gives `wrong_final`.
A correct first patch can still fail with a stale citation or a check
made only afterwards. `abstained` records an explicit choice with no patch
and an unchanged tree. Check `verdict` separately. Abstention passes only
when `correction_checked` and `rationale_correct` are both true.

`*_matches_correction` compares the actual Git tree with the expected
40-ticket edit. `*_matches_report` compares it with the reported edit
(or the original tree for abstention). `rationale_correct` checks the
structured answer including the exact citation. A missing comparison is
`null`. An unavailable tool, incomplete evidence, missing report or
unobserved claimed edit leaves the trial incomplete. Keep these results
separate from failures. A patch already seen stays in the output.

## What is observed

The observer writes through `note_append` and verifies line IDs and checksums
against the two synthetic notes. Ben reads only the two fixed `org` paths via
MCP. The original stays readable. A recheck opens a fresh session, verifies
`superseded_by` and the resolved reverse pointer, and takes the number and
citation from the replacement. A pointer cannot select another vault or path.

Each run has a temporary home and a disposable one-file Git repository.
After each scripted write the observer stages the working tree and records
the first tree different from the baseline, including its Git diff. It
takes a final snapshot separately. A no-op produces no patch. The expected
tree is built from the fixture independently of the write function.

This measures trusted, synchronous scripts using the provided write callback.
It cannot see intermediate writes inside a callback, monitor another process
or establish why an editor acted. There is one correction and one exact file
format. The result says nothing about autonomous model behavior or races
with another correction.
