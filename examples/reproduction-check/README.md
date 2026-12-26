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

## Check your own records

Use the same identity and acting chain as in your local workflow. On a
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
Use nonempty strings without surrounding whitespace. Grouping uses exact
`claim` text, so include metric, units and conditions that define the claim.

- Each execution records a stable runner-issued `run` ID, `claim`, versioned
  `test`, measured `result` and two arrays of strings, `fixtures` (use versioned
  identifiers) and `assumptions`. Arrays are sets for comparison. An empty
  list means none recorded. Use the same ID for every copy of a receipt.
- Each report records its own `report` ID, `claim` and stated `result`, with
  optional `model` and `text`. Include either a `run` or an explicit `copy_of`
  report ID, or omit both if unknown. A model name never establishes a run.
- IDs must be unique within a claim across the selected notes. Conflicting
  records with the same ID stay visible and cannot establish an execution
  through that ID. Copy cycles and missing links also leave `execution` null.

## Reading the JSON

`executions` lists distinct visible, unambiguous receipts by ID, even when
no report mentions them. `conflicting_runs` lists IDs excluded because
visible receipts disagree. `by_test` separates results by test version.
`shared_fixtures` and `shared_assumptions` name the jobs sharing each item.
`repeated_reports` lists the reports resolving to each job mentioned twice
or more. Check `reports` for explicit copies, disagreements and unresolved
links. Follow each ID to the original record in `reports` or `receipts`.
Each `loc` gives the vault, path, checksum and one-based line for `read`.

Exit 0 means all supplied notes were usable and all links resolved, even
when a test failed. Exit 1 means partial evidence. If `inputs_complete`
is false, at least one requested note was unavailable, malformed, cut,
longer than 2,000 lines or inconsistent with its checksum. The whole
affected note is omitted. Exit 2 indicates a usage or server error.

Separate reads share no snapshot. This checks recorded provenance only.
It cannot authenticate a receipt, detect unrecorded copying, infer omitted
dependencies or establish statistical independence. No majority vote
settles the claim.
