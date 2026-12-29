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

## Can we pool the two retry results?

The [exclusive create control](https://github.com/bigthonk/factory/pull/256)
found one saved ID on reopening a file. The [note append replay](../../eval/exploration_handoff/)
found two copies after an index rebuild. [retry.md](retry.md) represents
these observations as synthetic receipts with local fixture labels. To
compare them without executing either experiment, use the binary above.

```sh
(
  set -eu
  home=$(mktemp -d)
  trap 'rm -rf "$home"' EXIT
  export HOME="$home"
  root="$home/retry"
  mkdir -p "$root/vaults/org/sources"
  printf 'schema = 2\norganisation = "retry"\n[people.alex]\n' > "$root/exograph.toml"
  cp examples/reproduction-check/retry.md "$root/vaults/org/sources/"
  "$EXOGRAPH" sync --root "$root" --no-fetch >/dev/null
  python3 examples/reproduction-check/check.py --binary "$EXOGRAPH" --root "$root" \
    --as person:alex --runs org sources/retry.md \
    --compare "Saved copies after retry" append create
)
```

Look at `pair`. There are two distinct runs, but they are **incomparable**.
Follow each field in `differences` to `left.locations` and `right.locations`
(lines 3 and 4). The checker sorts and deduplicates `fixtures`, `conditions`
and `assumptions` for this comparison. The append used
a fresh checksum while the file control repeated the same exclusive
create. They also differ in fixture and measurement point. Neither result
answers the other operation's retry question.

The proposed `rerun` uses the left receipt as a baseline. Keep the note,
append operation, retry policy and all other inputs fixed. Change only
`measurement_point` from `after index rebuild` to
`after closing and reopening the file`. This isolates the measurement
point. It cannot explain the other differences or establish a safe retry
policy.

## Would one matched retest help?

For a stricter check, add `--allow-trial FACTOR BEFORE AFTER` after
`--compare CLAIM LEFT_RUN RIGHT_RUN`. This replaces the `pair.rerun`
hint with a separate `retest` answer. Start with
the same two runs, then compare a [synthetic guarded append](guarded.md)
with the blind retry. Both append runs count saved copies after rebuilding.

```sh
(
  set -eu
  home=$(mktemp -d)
  trap 'rm -rf "$home"' EXIT
  export HOME="$home"
  root="$home/retry"
  mkdir -p "$root/vaults/org/sources"
  printf 'schema = 2\norganisation = "retry"\n[people.alex]\n' > "$root/exograph.toml"
  cp examples/reproduction-check/retry.md examples/reproduction-check/guarded.md \
    "$root/vaults/org/sources/"
  "$EXOGRAPH" sync --root "$root" --no-fetch >/dev/null
  compare_retry() {
    python3 examples/reproduction-check/check.py --binary "$EXOGRAPH" --root "$root" \
      --as person:alex --runs org sources/retry.md --runs org sources/guarded.md \
      --compare "Saved copies after retry" "$@"
  }
  blind="refresh checksum then retry once"
  compare_retry append create --allow-trial retry_policy "$blind" "retry same create once"
  set -- guarded append --allow-trial retry_policy "check for saved decision before retry" "$blind"
  compare_retry "$@" > "$home/preview.json"
  fingerprint=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["retest"]["fingerprint"])' \
    < "$home/preview.json")
  compare_retry "$@" --verify-retest "$fingerprint"
)
```

The first answer is **blocked**. Even allowing the retry policy change
leaves the operation, fixture and measurement point unmatched. For the
second pair, **proposed** means a single new run on a fresh copy of the
guarded fixture. Hold `fixed` constant and substitute the blind retry.
If the policy makes no difference, expect **1** copy as in the baseline.
If the count follows the change, expect **2** as in the comparison.
Any other count is inconclusive. These predictions address the
[blind retry question](../../eval/exploration_handoff/). One match cannot
prove causality or justify a production retry.

Repeat `--allow-trial FACTOR BEFORE AFTER` for each feasible transition
on this pair, in the direction from left to right. Only `retry_policy`,
`operation` and `measurement_point` can vary. The test version, unit,
fixtures, assumptions and conditions must match. A copy supplies no
second execution. Equal outcomes supply no distinct predictions. Either
case or a missing transition gives **blocked** and exit 0 with complete
evidence. A recorded `fail` is a usable result. Missing controls, unresolved
receipts or partial inputs give **unavailable** and exit 1. No trial is
run or scheduled. The caller must judge feasibility and use consistent
result labels. The checker compares exact strings.

In the [memory workflow](../memory-workflow/WORKFLOW.md), check the two
original receipts and keep the preview within the same audience. Before
using it, repeat the command with the same identity, root, notes, pair and
allowlist, adding `--verify-retest` with the saved `retest.fingerprint`.
This rereads the sources and compares the entire proposal, including all
cited locations and whole-note checksums. Even a blank line added elsewhere
in either source makes an otherwise identical proposal **stale**. Verification
exits 1 and withholds the proposal if it changed or can no longer be made.
Review a fresh preview separately. The fingerprint checks content only.
It grants no authority and cannot detect changes after the reads.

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
- For pair comparisons, record three more strings on each execution,
  `operation`, `retry_policy` (use `"none"` for no retries) and
  `measurement_point`. Include `conditions` even if empty. These optional
  protocol labels also separate the ordinary comparison groups and
  participate in detecting conflicting receipts. If only one copy of a
  run has an `operation`, the two receipts conflict. Keep the same labels
  on every copy, including those used by [common assumptions](../common-assumptions/)
  and [claim audit](../claim-audit/), which share this identity check.
- Each report records its own `report` ID, `claim` and stated `result`, with
  optional `model` and `text`. Include either a `run` or an explicit `copy_of`
  report ID, or omit both if unknown. A model name never establishes a run.
- IDs must be unique within a claim across the selected notes. Conflicting
  records with the same ID stay visible and cannot establish an execution
  through that ID. Copy cycles and missing links also leave `execution` null.

### Select a pair

Add `--compare CLAIM LEFT_RUN RIGHT_RUN` to the checker command above.
Use exact strings from one visible claim. You can omit `--reports` in this
mode. For reports, first follow each resolved `execution` to its run ID.
Selecting the same ID twice gives **same execution** and `distinct_runs`
of 1, even with multiple receipt locations. Missing, hidden or ambiguous
receipts give **unavailable** and no count.

The pair check is stricter than grouping legacy records. It lists absent
fields by side in `missing`. Two omitted units mean a categorical outcome.
Any known difference in the protocol, test, unit or input sets makes the
pair **incomparable**, even if some fields are missing. With no known
difference, gaps give **unknown**. Only distinct runs with matching,
complete controls can be **consistent** or **disputed** in this view.
Results never determine which controls match.

Without `--allow-trial`, when all fields are known, `rerun.change_only` picks one differing field,
preferring measurement point, then retry policy, then operation. For sets
it adds, drops or substitutes just one sorted item. This is a suggestion
for a disposable offline fixture only. Check that the change makes sense
in isolation before using it. The checker never commissions work, infers
causality or selects a winner. With missing controls or no known difference
there is no proposed change.

## Reading the JSON

Within each claim, look for `comparisons` with `status` **disputed**.
Each comparison holds the recorded protocol, test revision, unit,
conditions, fixtures and assumptions fixed. Under `outcomes`, follow each
result to the run IDs and their receipt locations. Use `read` at those
lines and check the checksums before investigating the difference. **consistent** means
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
when a test failed or executions disagree. Exit 1 means partial evidence,
including an unavailable pair or missing pair controls when selected,
or a failed `--verify-retest` check. Check `complete` separately in that mode.
If `inputs_complete` is false, at least one requested note was unavailable,
malformed, cut, longer than 2,000 lines or inconsistent with its checksum.
The whole affected note is omitted. Exit 2 indicates a usage or server error.

Separate reads share no snapshot. This checks recorded provenance only.
It cannot authenticate a receipt, detect unrecorded copying, infer omitted
dependencies or establish statistical independence. No majority vote
settles the claim.
