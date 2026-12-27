# How many times did the routing test actually run?

Five reports discuss the claim that accessible routes avoid steps.
[Source lineage](../source-lineage/) can trace them to a common document.
This example looks inside experiment records for separate executions.

| Report | Evidence available to Alex |
| --- | --- |
| bench | Job 17 passed version 1. |
| digest | A different model copied bench. Both describe job 17. |
| rerun | Job 18 also passed version 1. The same model reported both executions. |
| dissent | Job 19 failed version 2. The report identifies stairs on Pier Lane. |
| rumour | The reported pass has no visible receipt. Its independence is unknown. |

All three jobs used the same two fixtures and assumed that the kerb survey
was current. Only the first two assumed daylight. A second execution can
reproduce a result while carrying forward the same mistake.

## Try both readers

From the repository root with Python 3.9 or later and the portable binary,
run the following commands. The demo creates a temporary home and a synthetic
root, syncs without fetching, then calls the checker. No model or keys needed.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
python3 examples/reproduction-check/routes.py --binary "$EXOGRAPH" --as person:alex
python3 examples/reproduction-check/routes.py --binary "$EXOGRAPH" --as person:bob
python3 -m unittest discover -s examples/reproduction-check -v
```

Both demo commands return **1** because rumour remains unresolved. Bob can
read the dissent, but the last receipt is in Alex's vault. Bob sees two
executions and two unresolved reports. The tests compare the whole answer
for a hidden receipt with that for an absent one. They also adapt the
[continuity evaluation's lift question](../../eval/continuity/README.md)
using explicit copy links. Three reports trace to one observation, then
five to two.

## Which rerun needs investigation?

Include [another execution](rerun.md) and [three more reports](copies.md).

```sh
python3 examples/reproduction-check/routes.py --binary "$EXOGRAPH" --as person:alex --conflict
python3 examples/reproduction-check/routes.py --binary "$EXOGRAPH" --as person:bob --conflict
```

Alex should investigate **routes-v1**. Jobs 17 and 18 passed, but job 20
failed with the same fixtures and assumptions. Four reports trace to job
17 alone. Neither these copies nor the second pass settles the dispute.
Job 19 failed a different test revision and stands alone.

Bob sees two consistent passes on v1. The public reports of failures are
still readable, but neither receipt is available to him. Both commands
exit 1 because evidence is missing. The tests also adapt the
[Cedar departure question](../../eval/disagreement/README.md) to two
readings of one timetable. An endorsement leaves both times in dispute.

## Check your own records

Use the same identity and acting chain as in the
[memory workflow](../memory-workflow/WORKFLOW.md). On a
stable, synced root, take the vault and path of each source note from
`search` or `read`. Repeat `--runs`, `--reports` and `--for` as needed.
Select only trusted runner output for `--runs`.

```sh
python3 examples/reproduction-check/check.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:alex --runs org sources/runs.md --reports org sources/reports.md
```

The checker uses [why](../why/)'s local stdio connection and only calls
`read`. The server enforces reach for the asserted identity. The checker
opens no vault files, follows no paths from records and has no fallback
identity. Keep its output within that reader's audience. A public report
can itself reveal private information, so only include shareable details.

Use ordinary Markdown source notes under `sources/` like [runs.md](runs.md)
and [reports.md](reports.md). This convention belongs to the example.
Start with the exact heading shown, then one JSON object per nonblank line.
Use nonempty strings without surrounding whitespace. Use the same exact
`claim` for the same metric and subject.

- Each execution records a stable runner-issued `run` ID, `claim`, versioned
  `test`, measured `result` and two arrays of strings, `fixtures` (use versioned
  identifiers) and `assumptions`. Arrays are sets for comparison. An empty
  list means none recorded. Use the same ID for every copy of a receipt.
- For measurements with units or additional conditions, include a `unit`
  string and a `conditions` array of strings as applicable, for example
  `"unit":"ms","conditions":["cold cache","offline"]`. Omit the unit for
  categorical outcomes such as pass and fail. An omitted field compares
  only with another omission. Older records that put these details in
  the claim still require identical claim text.
- Each report records its own `report` ID, `claim` and stated `result`, with
  optional `model` and `text`. Include either a `run` or an explicit `copy_of`
  report ID, or omit both if unknown. A model name never establishes a run.
- IDs must be unique within a claim across the selected notes. Conflicting
  records with the same ID stay visible and cannot establish an execution
  through that ID. Copy cycles and missing links also leave `execution` null.

## Reading the JSON

Within each claim, look for `comparisons` with `status` **disputed**.
Each comparison holds the test revision, unit, conditions, fixtures and
assumptions fixed. Under `outcomes`, follow each result to the run IDs
and their receipt locations. Use `read` at those lines and check the
checksums before investigating the difference. **consistent** means
multiple visible executions agreed. **single** means only one execution
in that comparison. With no usable receipts, the list is empty.

Comparisons use exact result strings. There is no unit conversion,
numeric tolerance or inference about omitted conditions. Agree on units
and rounding before recording a measurement. Check `complete` separately.
Even a consistent group can be missing a contrary result.

`executions` lists distinct visible, unambiguous receipts by ID, even when
no report mentions them. `conflicting_runs` lists IDs excluded because
receipts for the same ID disagree. `by_test` is a coarse index by test
version and can mix units and conditions.
`shared_fixtures` and `shared_assumptions` name the jobs sharing each item.
`repeated_reports` lists the reports resolving to each job mentioned twice
or more. Check `reports` for explicit copies, disagreements and unresolved
links. Follow each ID to the original record in `reports` or `receipts`.
Each `loc` gives the vault, path, checksum and one-based line for `read`.

Exit 0 means all supplied notes were usable and all links resolved, even
when a test failed or executions disagree. Exit 1 means partial evidence.
If `inputs_complete` is false, at least one requested note was unavailable,
malformed, cut, longer than 2,000 lines or inconsistent with its checksum.
The whole affected note is omitted. Exit 2 indicates a usage or server error.

Separate reads share no snapshot. This checks recorded provenance only.
It cannot authenticate a receipt, detect unrecorded copying, infer omitted
dependencies or establish statistical independence. No majority vote
settles the claim.
