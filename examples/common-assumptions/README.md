# Why did payroll and watering both fail?

The payroll test reads a day fixture. The watering test reads a generated
calendar. Follow the calendar build back one more step and both tests
depend on `day-v1`. Both passing controls use `day-v2`. Check the missing
hour in the old fixture before blaming the runner that all four used.

## Try the two readers

From the repository root with Python 3.9+, Git and Cargo, run

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 -B examples/common-assumptions/demo.py --binary "$EXOGRAPH" --as person:alex
python3 -B examples/common-assumptions/demo.py --binary "$EXOGRAPH" --as person:bob
python3 -B -m unittest discover -s examples/common-assumptions -v
```

Each demo uses a temporary home, the [synthetic notes](eval/) and
`sync --no-fetch`. No model or account is needed. Bob's command exits 1.
The tests check both answers again after deleting and rebuilding the
index. They also remove the bridge and compare the entire restricted
answer. The [continuity lift question](../../eval/continuity/README.md)
checks how the same reader counts copied reports.

| Reader | Ranked candidates in order | Edges visited | Status |
| --- | --- | --- | --- |
| Alex | day-v1, clocks agree, runner-v2 | 23 of 32 | shared inputs |
| Bob | day-v1, runner-v2 | 19 of 32 | partial |

Alex can follow two environment checks through a private note. Bob's
answer leaves the missing evidence open. A missing receipt, a failed
read and a budget cut can all hide an alternative explanation.

## From the memory workflow

1. In the [memory workflow](../memory-workflow/WORKFLOW.md), check identity,
   scope and replacements. Find the source notes with `search` and `read`.
   Pick distinct failures and comparable successful controls before looking
   at the ranking. Use trusted runner records for all executions, including
   the producers of generated inputs.
2. Use the [reproduction checker's](../reproduction-check/) Markdown
   execution and report formats. In this example the root results must be
   `fail` and `pass` respectively. Use run IDs unique across the selected
   notes, including across claims. Keep the same ID for repeated receipts.
   Exact versioned labels identify dependencies across projects. In
   `fixtures`, reserve `output:ID` for the output of another recorded run.
   For instance, `output:calendar` in [runs.md](eval/runs.md) leads to the
   `calendar` receipt. Ordinary fixtures, tests and assumptions are terminal.
3. On a stable, synced root, keep the same identity and acting chain.
   Repeat `--for` for parents as needed. Repeat `--runs` and optional
   `--reports` for the vaults and notes in scope. Only the named failed
   and control IDs count toward the ranking. Other executions can explain
   their dependencies.

```sh
python3 -B examples/common-assumptions/discover.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:alex \
  --runs org sources/runs.md --runs person/alex sources/bridge.md \
  --reports org sources/reports.md --failed pay --failed garden \
  --control pay-ok --control garden-ok --limit 32
```

4. Inspect `attempts` for repeated reports, conflicting accounts and
   coverage gaps. Each `paths` entry gives one shortest visible path from
   that run. Each step names the consuming run, input kind and label, and
   the receipt's vault, path, checksum and one-based line for `read`.
   Follow shared `output` candidates to the same producer. Two distinct
   executions can reuse a result. Neither establishes independent evidence
   for that result. Review `evidence_needed` with a person. The command
   never dispatches work, runs experiments or writes conclusions.

## Which test would tell the causes apart?

Alex finds that both failures use the old day **and** depend on an
assumption that two clocks agree. A missing hour in the day and a clock
that skips an hour could look the same. Switching to a ready-made clean
environment addresses both at once. Two passes there would still leave
the question open.

Try these [predictions](eval/replays.json) in the disposable demo.

```sh
python3 -B examples/common-assumptions/demo.py --binary "$EXOGRAPH" --as person:alex --budget 2
python3 -B examples/common-assumptions/demo.py --binary "$EXOGRAPH" --as person:alex --budget 1
python3 -B examples/common-assumptions/demo.py --binary "$EXOGRAPH" --as person:bob --budget 2
```

| Allowed replay | Cost | Day explanation predicts | Clock explanation predicts |
| --- | ---: | --- | --- |
| Clean environment | 1 | Both pass | Both pass |
| Substitute day-v2, keep the clocks | 2 | Both pass | Both fail |

Both explanations predict that `pay-ok` and `garden-ok` still pass.
At budget 2 Alex gets a **proposed** day-only replay. Apply a substitution
wherever the failed checks use the input, including the stub and calendar
builds. Keep other inputs fixed. Repeat the controls unchanged. Compare
the entire result with each prediction. A missing check, a changed control
or a mixed result here leaves the question open. A match can distinguish
these predictions without proving a cause.

To use the sample predictions on the synced example root, repeat step 3
with `--budget 2 < examples/common-assumptions/eval/replays.json` appended
to the command. For your own comparison, substitute your prediction file
and keep the same reader, notes and run IDs as in discovery. The planner
reads one local JSON object from standard input (up to 64 KiB). Keep
your predictions within the reader's audience. This option returns the
design in place of the ranking, using the same scoped reads. The edge
limit and the replay budget are independent.

- Give two distinct `causes` short keys. Copy the exact `kind` and `name`
  from discovery. Both must have a path from every selected failure.
- List up to 32 named replays in `allowed`. Use positive integer `cost`s
  in a common unit and a nonnegative budget. In `replace`, map one or both
  cause keys to new labels. Only these substitutions are considered.
  A changed input on a control path disqualifies a replay.
- Under `predict`, for **each** cause give `pass` or `fail` for every
  failure and control ID. Both predictions must preserve every control
  and differ on at least one failed run. The first eligible replay wins
  by cost, then fewer substitutions, then replay name.

Exit 0 gives the proposal with both sets of cited paths, control receipts,
predictions and distinguishing run IDs. Inspect `excluded` for the reasons
earlier options lost. Exit 1 means **unresolved** when no allowed test
qualifies (Alex at 1), or **incomplete** for discovery gaps (Bob),
missing paths or missing predictions that could affect the choice.
Exit 2 indicates a malformed request or server error.

Costs, feasibility and predictions come from the analyst. Check them
and the full dependency list before acting. The paths show one shortest
route each and can miss other uses. This comparison considers one replay
at a time and deterministic predictions only. It never schedules or
performs a replay.

## Does a proposed retest change the shared input?

Someone offers to rerun payroll and watering with a different worker.
Would that tell a bad day fixture from a clock fault? Compare these two
proposals at the same cost.

```sh
python3 -B examples/common-assumptions/demo.py --binary "$EXOGRAPH" --review-retest < examples/common-assumptions/eval/worker.json
python3 -B examples/common-assumptions/demo.py --binary "$EXOGRAPH" --review-retest < examples/common-assumptions/eval/swap.json
```

| Change | Cost | Bad day predicts | Clock fault predicts | `distinguish_on` |
| --- | ---: | --- | --- | --- |
| New worker, same day | 2 | Both fail | Both fail | `[]` |
| Substitute `day-v2` only | 2 | Both pass | Both fail | `["garden", "pay"]` |
| Same substitution without the citation | 2 | Both pass | Both fail | `null` |

Repeat step 3 with `--review-retest < proposal.json` to review one
proposal alongside the original ranking. Keep the same identity, acting
chain, notes and run selection. Use [swap.json](eval/swap.json) as a
template for the local JSON object (up to 64 KiB).

1. Copy the candidate's `kind` and `name` into `premise`. For `citation`
   copy the last step's entire `loc` from one affected failure's path.
   The reviewer matches it against fresh discovery. It never opens a
   location from the proposal.
2. Give a positive integer `cost`. Select one `change`, either a new
   `worker` label or a `replace` label of the same input kind. A worker
   change leaves every recorded input fixed. A substitution must replace
   every use of that input and rebuild dependent outputs. Check
   `unchanged_controls` against the original successful runs. A control
   using the replaced input would move too and invalidates the comparison.
3. For a substitution, give the run ID of a passing use of the new input
   as `support`. Here `pay-ok` used `day-v2` without relying on `day-v1`.
   The review walks that receipt with the edges left after discovery.
   A report or copy cannot stand in for a receipt. Reusing a failed
   execution, relying on the old input even indirectly, or following
   a cycle makes the support circular.
4. Under `predict`, give `pass` or `fail` for every selected run under
   both the `premise` and an `alternative` explanation. Keep both sets of
   control predictions passing. Only contrasts on affected failures
   count, and only when the implicated input changes.

Check `retest.status`, `flags` and `gaps`. Exit 0 means a complete
review. An empty `distinguish_on` list means the proposal does not
distinguish the explanations. Remove the citation and the list becomes
`null` with status `incomplete` and exit 1. Stale citations, missing
predictions, circular support and unknown dependency coverage also
leave the question open. Exit 2 indicates invalid input or a server error.

Keep the proposal and output within the reader's audience. The review
uses only recorded dependencies. A separate passing use cannot verify
that the replacement is correct or rule out hidden dependencies. Check
the predictions and feasibility with a person. No retest is scheduled,
run or saved, and the cost is never charged.

## Who may publish the corrected calendar?

Wren says the builder can publish after a passing replay. A separate
rule requires an independent reviewer. Even if the day swap fixes both
failures, who can approve publication? Try the [claims](eval/positions.md)
and [rule](eval/publication.md) with the same replay budget.

```sh
python3 -B examples/common-assumptions/demo.py --binary "$EXOGRAPH" --as person:alex --budget 2 --publication
python3 -B examples/common-assumptions/demo.py --binary "$EXOGRAPH" --as person:alex --budget 1 --publication
python3 -B examples/common-assumptions/demo.py --binary "$EXOGRAPH" --as person:bob --budget 2 --publication
```

At 2 Alex gets the day swap. At 1 both explanations predict the same
result for the only affordable replay. Both answers keep all three
positions under `disagreement.propositions`. Bob sees the two public
claims. His evidence is incomplete.

For step 3 on a synced example root, use the same reader and scope
for receipts, reports and propositions.

```sh
python3 -B examples/common-assumptions/discover.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:alex \
  --runs org sources/runs.md --runs person/alex sources/bridge.md \
  --reports org sources/reports.md --failed pay --failed garden \
  --control pay-ok --control garden-ok --limit 32 \
  --propositions org sources/positions.md \
  --propositions person/alex sources/publication.md \
  --budget 2 < examples/common-assumptions/eval/replays.json
```

Repeat `--propositions VAULT NOTE` for the sources you selected with the
same reader. Start each note with `# Propositions`. Give one JSON object
per nonblank line with a `claim` and the fields below. Use nonempty strings
without surrounding whitespace. Include dissent even when everyone
predicts the same outcome.

| Other fields | Classification | Example |
| --- | --- | --- |
| `prediction` | Observable prediction | Reed points to the `day` predictions. |
| `question` | Policy condition | Who qualifies as an independent reviewer? |
| Both | Unresolved mixture | Wren points to `clock` and asks who may approve. |

Use the exact cause key in `prediction` to refer to that column of the
replay file. Check that its predictions match the claim. The reader
classifies the supplied fields and cannot interpret prose or verify
the rule's authority. Each position includes its source location for
`read`. Check replacements and take open questions to the
[reviewer workflow](../decision-policy/README.md#from-a-disputed-result).
Neither a proposal nor a passing test authorizes execution or publication.

The top-level `status` describes the replay alone. Propositions cannot
change its inputs, cost or budget. Check `disagreement.status` separately.
`open` means an authority question remains. `predictions only` means no
question was supplied in the selected notes. An unavailable, empty,
invalid or incomplete note (including an unknown cause key) is omitted
whole and gives `incomplete`. This also returns exit 1 even if the replay
is `proposed`. A missing rule gives no evidence for or against permission.

## How to interpret the ranking

A candidate needs at least two distinct failed receipts. The first sort
key is how many selected controls use it **or might use it**. Missing
control evidence stays in `unknown_controls`. Ties favor fewer confirmed
control uses, more failed uses, shorter total paths, then kind and name.
This measures rarity within this comparison only. A passing use weakens
a simple explanation but cannot rule out an interaction. No graph path
establishes causation.

The walk visits failures in ID order, then controls in ID order. Each
breadth-first search expands each producer once. Tests come first, then
sorted distinct fixtures (including outputs), then sorted distinct
assumptions. The single edge limit (1–128, default 128) counts even
unresolved links, repeats from different roots and edges closing a cycle.
It covers the upstream search. Reading and indexing notes and resolving
report copies happen separately. Use small ledgers.

With neither `--budget` nor `--review-retest`, discovery uses these exit codes.

- Exit 0 means `shared inputs` or `none recorded` in this selection.
- Exit 1 means `partial`. Inspect `gaps` even if there are candidates.
  Missing controls, insufficient distinct failures, unresolved or conflicting
  references, unexpected root outcomes, cycles and an exhausted search
  can leave the comparison incomplete. Unavailable, malformed, cut or
  checksum-mismatched notes are omitted whole. Each note gets one read
  of up to 2,000 lines.
- Exit 2 signals a usage or server error.

The [local client](../why/) calls only `read` under the asserted identity.
The server enforces reach. The reader never opens vault files directly or
treats record labels as paths. Keep output within that reader's audience.
Public records can themselves disclose sensitive names. Local identities
require a trusted machine. Separate reads have no shared snapshot. A
missing dependency in an otherwise valid receipt, forged IDs, undisclosed
copying and a poor choice of controls can all distort the answer.
