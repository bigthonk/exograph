# Where did the relay hunch become a fact?

Three reports repeat a guess about a relay. In [the reports](eval/reports.md),
the brief still says “could trip” on line 4. The digest says “trips” on
line 5. The bulletin repeats the digest. **Ask about the change from
brief to digest**, even if the bulletin is the report you started with.

## Try it offline

From the repository root with Python 3.9+, Git and Cargo, run

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip bulletin
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip bench
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip shutdown
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip notice --as person:bob
python3 -B -m unittest discover -s examples/claim-audit -v
```

Each demo syncs synthetic notes in a temporary home with fetching disabled.
Bob's command exits 1. The tests compare his entire answer before and after
removing the inaccessible intermediate, and check both readers again after
deleting and rebuilding the index. No model or credentials are needed.

| Tip | Expected result for Alex |
| --- | --- |
| bulletin, summary | Review the digest's hunch → confirmed and the summary's inferred → confirmed, respectively |
| bench, cautious | A chamber test passed, then a report lowered certainty |
| reused, failed | Review a reused receipt and a failed test presented as confirmation |
| shutdown, after-choice | Alex authorized a shutdown. Review the later claim that this proved the threshold |
| notice | Review analysis → notice. Bob can only see the notice on this path |
| brief, unlinked | No increase on the first path. No derivation recorded on the second |

[The labels](test_audit.py) score the exact pair on each of these eleven
paths. Six upgrades found, no extra flags and zero false alarms on five
negative controls. The tests also adapt the explicit line pointer and
answer from the [mixed handoff](../../eval/mixed_handoff/README.md)
`guess-became-fact` trace. The reader failed `guess_kept` there. The
audit points from the recorded hunch to the reader's “confirmed”.

## Where did the two handoffs diverge?

Run the same demo with a second report.

```sh
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip bulletin --compare dissent
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip bench --compare field
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip summary --compare notice --as person:bob
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip loop-a --compare loop-b
```

The bulletin and dissent both trace to the **same hunch** in the brief
([reports, line 4](eval/reports.md)). The digest asserts certainty on
line 5. On the other path, dispatch copies the brief on line 16, then
counter suggests a different explanation on line 17. Read on through
the correction on line 18 before quoting the dissent. Neither path
records a test. In the second example the two separate paths cite
different rigs and results ([runs, lines 3 and 5](eval/runs.md)).
The last two commands exit 1. Bob cannot trace the notice further, and
the loop has no reliable order. [Six labelled pairs](eval/pairs.json)
check the common premise and both first differences against the sources.

## Did the withdrawal change the disagreement?

The lab says the relay tripped. The field team thinks only the alarm
tripped. Both used a chamber reading from `bench`, copied in `cautious`.
The chamber team later discovered it had logged the alarm channel.
Replay [the four days](eval/withdrawals.json) around the withdrawal and
the lab's new measurement.

```sh
for day in 01 02 03 04; do
  python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" \
    --tip lab --compare alarm --as-of 2026-03-$day
done
```

| March 2026 | `support.status` | What remains |
| --- | --- | --- |
| 1 | disputed | Both interpretations rely on the same reading, `job-8` |
| 2 | unsupported | Withdrawing `bench` takes `job-8` out of both paths |
| 3 | unsupported | Circulating the same receipt again changes nothing |
| 4 | independently supported | Only the lab has a separate passing run, `job-11` |

The original paths, first differences and `last_common` stay in the
comparison. Read `support.premise` to find the earlier assertion under
that last copy. Reopen `withdrawals` for the reason and `observations`
for later words and receipts. Check `support.left` and `support.right`
for each team's status and `independent_runs`. The original `shared_runs`
records common citations. Only `support.shared_runs` filters them to
surviving passes and includes later citations.

## From the memory workflow

1. Follow the [workflow](../memory-workflow/WORKFLOW.md) to check identity,
   scope, replacements and source text. Pick a report and a single
   proposition, including its conditions. Keep the reader and acting chain
   fixed on a stable, synced root.
2. Use Markdown source notes under `sources/` in the formats below.
   These are local conventions for an explicit handoff log. If adapting
   existing reports, preserve their wording and only record derivations
   they actually identify. Exograph's `stated` means someone said it.
   Use `confirmed` only for an explicit assertion of certainty.
3. Select each allowed vault and path explicitly. Repeat `--claims`,
   `--decisions`, `--runs` and parent `--for` flags as needed. Only select
   decision logs whose human authority you checked and runner records you
   trust. Set `--tip` to the vault, path and ID of the report to review.

```sh
python3 -B examples/claim-audit/audit.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:alex --tip org sources/reports.md after-choice \
  --claims org sources/reports.md --decisions org sources/choices.md \
  --runs org sources/runs.md
```

4. Read `path` from oldest to newest. Each candidate gives the two
   assertions, their certainty, vault, path, one-based line and checksum,
   plus a question for a reviewer. Reopen the sources with `read` and ask
   for the evidence before acting. The audit never edits a claim.

To compare two reports about the same proposition, add
`--compare VAULT NOTE ID` and include its sources in the same selection.

```sh
python3 -B examples/claim-audit/audit.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:alex --tip org sources/reports.md bulletin \
  --compare org sources/reports.md dissent \
  --claims org sources/reports.md --runs org sources/runs.md
```

Read `left` (tip) and `right` (comparison) as two single audits.
`last_common` is the nearest assertion both paths reach by vault, note
and ID. After that assertion, each `first_difference` cites the previous
assertion and the first change in certainty, explicit inference or
correction, or run cited only on that path. With separate roots the
scan starts at each root, so the first measurement can have a null
`before`. A null difference on a complete walk means no such change
was recorded. Check the receipt and the rest of each path before
drawing conclusions. A failed test still counts as distinct evidence.

| Comparison status | What the walk established |
| --- | --- |
| shared premise | Both reports descend from the same assertion or one repeats the other |
| shared measurement | Separate report paths cite the same execution |
| no common origin | Complete paths share neither assertion nor execution in the selected records |
| different claims | Claim keys differ, so no comparison was made |
| partial | Check both sets of gaps. Missing answers are unknown |

`shared_runs` lists run IDs cited on both paths for the same claim.
Count each once even if each single audit marks its own first use as
new. On partial walks, visible links can still establish a common
premise and show changes after it. Treat all evidence as provisional.
Without a visible join, or with a cycle, the comparison leaves the
differences blank. No status establishes consensus or independence.

### Check support on a particular day

Select two competing assertions yourself. Add one trusted
[evidence history](eval/history.md) for that pair and an inclusive day.

```sh
python3 -B examples/claim-audit/audit.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:alex --tip org sources/reports.md lab \
  --compare org sources/reports.md alarm --claims org sources/reports.md \
  --runs org sources/runs.md --history org sources/history.md --as-of 2026-03-04
```

1. Use the heading `# Evidence history`. In the first JSON row, give
   both `tips` in either order and one `premise` on both paths. Use
   `[vault, note, id]` for all three. Name the original assertion that
   supplied the evidence, even when a later report copies it.
2. Declare an unbroken interval from `from` through `through`, inclusive,
   and the total number of following rows in `events`. Use full calendar
   dates. Both reports, their ancestors and their cited runs must already
   exist at the start. Include any outstanding withdrawals on the first
   day. Only extend coverage after checking the record for gaps.
3. For a withdrawal, give `on`, `reason` and `withdraw`. The target is
   the premise triple or a run ID cited by that day. Withdrawing the
   premise also withdraws its own run everywhere. Withdrawing that run
   also removes the premise. A withdrawal wins a same-day tie and stays
   in force. For each later observation give `on`, the exact `report`
   tip, original `text` and `run`. Never assign a new ID to a copy.

A run counts once if it has a matching, unambiguous `pass` and survives
withdrawal. It counts as independent here only if cited on one side.
This assumes the test actually supports that interpretation. Check its
conditions and result yourself. A surviving shared pass or a common
premise without a run leaves the two interpretations disputed. Read
the original certainty in `support.premise`. If both sides have separate
passes the pair is also disputed. No pass or remaining premise means unsupported.
The audit cannot infer opposition, causality or test independence from words.

Outside the declared interval, with incomplete paths, an invalid or
unavailable history, or an unresolved receipt needed by that day, expect
`partial` (exit 1), `support.status` of `unknown` and null sides. Inspect
`support.gap`. The audit checks event fields and withdrawal targets across
the whole interval. It resolves later observations against execution
receipts only as their days arrive. The count can catch a dropped row.
The audit trusts the dates, coverage declaration and stable IDs.
It cannot detect an omitted
event with a matching count, authenticate a withdrawal or reconstruct
past vault contents or permissions. It applies the dated events to two
fixed reports visible to the reader today.

## What counts

Use the exact first heading shown in each fixture, then one JSON object
per nonblank line. Use nonempty strings without surrounding whitespace.

- [Claims](eval/reports.md) have an `id` unique in the note, exact `claim`
  key, `text` and `certainty` in increasing order of strength (`hunch`,
  `inferred`, `confirmed`). A noninitial report specifies `derived_from`
  as `[vault, note, id]`. Only this pointer and a matching claim extend
  the path. Equal wording, later dates and other reports in the same
  note establish no link.
- On a derived claim, record `"change":"inference"` for an explicit new
  interpretation or `"change":"correction"` when the report corrects
  its predecessor. Keep the original and the corrected wording. The
  audit cannot infer a reversal from prose alone. Without these labels,
  a paraphrase at unchanged certainty with no new run counts as a copy.
- [Decisions](eval/choices.md) have `id`, `claim`, `text`, `derived_from`
  and `decided_by` naming a person. Choosing to act on a hunch leaves
  the hunch in place. Compare the next assertion with the last assertion
  before the decision.
- A claim can cite a `run` from the [execution notes](eval/runs.md)
  used by [reproduction-check](../reproduction-check/). Keep a stable
  runner ID per execution within the claim across all selected notes.
  A matching, unambiguous `pass` first cited at the upgrade counts as
  visible verification. Repeating an earlier run, citing a non-pass or
  just copying text provides no new support at that step.

## Coverage and limits

Exit 0 means a complete comparison or `review` or `no candidates` on a single path. Exit 1
means `partial`. Check `gaps` even if visible transitions remain. The walk
stops at an unresolved pointer, cycle or 128 records. A malformed, cut,
truncated, unavailable or checksum-mismatched note is omitted whole.
Each note read requests up to 2,000 lines. A missing or conflicting
receipt or an incomplete set of selected execution notes leaves verification
unresolved. A gap earlier in the path can also prevent deciding whether
a passing receipt is new (`unknown prior use`). In both cases a visible
increase still gets a review question. Exit 2 indicates a usage or server
error.

The [stdio client](../why/) calls only `read` under the asserted identity.
Use it on a trusted machine. The server enforces access and the audit
has no fallback identity. Keep output within that reader's audience.
Even a public pointer or quote can disclose sensitive details.
Separate reads have no shared snapshot. The audit cannot authenticate
records, prove independence or truth, discover unrecorded copying or
rule out evidence elsewhere. A flag is a question about what is visible.
