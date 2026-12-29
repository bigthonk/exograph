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

## Which decisions rested on the withdrawn reading?

Four [dated decisions](eval/incident.md) surround the withdrawal. `hold`
followed the chamber result a day before it. `derate` followed the lab's
conclusion a day after it. `inspect` only names the chamber log. `resume`
came after the lab's fresh probe. Name the days of the incident and
replay the log.

```sh
for day in 01 02 03 04 05; do
  python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" \
    --tip lab --compare alarm --as-of 2026-03-$day \
    --incident 2026-03-01 2026-03-$day
done
```

| March 2026 | `incident.review` | `last_reliance` | Other entries |
| --- | --- | --- | --- |
| 1 | empty, `no withdrawal recorded` | none | none |
| 2 | `hold`, dated before the withdrawal | `hold` | none |
| 3 | `hold`, `derate` | `derate` | `inspect` is a mention |
| 4 | `hold`, `derate` | `derate` | `restoration` cites `job-11` |
| 5 | `hold`, `derate` | `derate` | `resume` has an independent replacement |

The withdrawal on 2 March puts `hold` on the list a day late. `derate`
is the last decision on record that rested on `job-8` before the probe
arrived. `resume` cites the same lab report one day after the probe, so
it is not listed. Each entry is a question for a reviewer. The log shows
what a decision cited. It does not show what anyone did. To look only
between the withdrawal and the probe, pass
`--incident 2026-03-02 2026-03-04`. `hold` and `resume` then move to
`outside_interval`. [The labels](eval/incident.json) score all five days.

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

### Review decisions around a withdrawal

After a late withdrawal, add `--incident FROM THROUGH` to the dated
comparison. Both days are inclusive and yours to choose. Start before
the withdrawal if the fault began earlier.

```sh
python3 -B examples/claim-audit/audit.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:alex --tip org sources/reports.md lab \
  --compare org sources/reports.md alarm --claims org sources/reports.md \
  --decisions org sources/choices.md --runs org sources/runs.md \
  --history org sources/incident.md --as-of 2026-03-05 \
  --incident 2026-03-01 2026-03-05
```

1. In the [evidence history](eval/incident.md), add one row for each
   decision and run it cited. Give `on`, the `decision` as
   `[vault, note, id]` and the `run`. A decision keeps one day in all
   its rows. Count these rows in `events`. A withdrawal can still name
   only the premise or a run that one of the two reports cited.
2. With `--decisions`, select the logs those rows point to and any other
   log that may hold a decision on the claim.
3. Read `incident.affected`. Each `target` is a withdrawn run ID, or the
   premise triple when the premise cites no run. `withdrawal` is the
   history row with its reason. `restoration` is the first observation
   by either report, on or after that day, that cites a passing run not
   withdrawn by `--as-of`. Null means the log holds none by then. It
   says nothing about runs cited earlier, so read `support` too. No
   event reinstates a withdrawn run. `last_reliance` names the explicit
   reliance with the latest day, or all of them on that day. It can be
   dated after `restoration` when the decision's own ancestry never
   picked up the new run.
4. Read `incident.decisions` from oldest to newest. Each entry cites the
   dated rows in `citations`, the decision in `record` and, in `via`,
   the citation of the target nearest the decision. Reports are tried
   from the decision back. On one report the dated observations come
   first, latest first, then the record's own run. A citation that
   shows the reliance comes before an unplaced one, which appears only
   under `unknown`.
   `incident.review` repeats the explicit reliance entries by day,
   decision and target. Reopen every source before acting.

| `reliance` | What the records show |
| --- | --- |
| explicit reliance | The ancestry under the decision's `derived_from` cites the target, and holds no placed pass that survives |
| independent replacement | The ancestry cites the target and also a placed, passing run under another ID that is not withdrawn by `--as-of`. `replaced_by` cites it |
| mention | A dated row names the run. The complete ancestry does not cite it in time for the decision |
| unknown | The decision or an older link is unavailable, a day contradicts a derivation, or only an unplaced observation cites the target |

The ancestry is every record from the decision back to the origin.
Claim records carry no date, so a run cited in one counts from the
first day. Every record under a dated decision must already have stood,
with its run, when the decision was made. The audit cannot check that.
It does use it. A record stood by the earliest day of any dated
decision made from it, inside your interval or not. The two compared
reports and everything above them stood on the first day of the
history, as its coverage rule requires.

An observation that the history dates on a compared report reaches
only records made after it. One dated after the day by which the next
record towards the decision stood is left out. Of the rest, an
observation is placed only when the decision reaches that report through
dated decisions alone, and its day is before the decision's day and
each of theirs. An observation on one of those days is not placed,
because the log has no order within a day. Nor is one behind a claim
record or behind a decision that the history does not date by
`--as-of`. Nothing shows when such a link took the report up. An
unplaced observation replaces nothing and leaves its run `unknown`.
There is one exception. On the decision's own day, on the report the
decision was derived from, an observation supports an explicit reliance
when one of the decision's own dated rows names the run.

A day can contradict a derivation. A decision is dated after a decision
made from it, or after the first day although a compared report was
made from it. Each decision with such a day at or anywhere under it
gets the gap `day contradicts a derivation`. Nothing is placed for
it, the exception included, and every target that its claim records do
not cite is `unknown`. `timing` places the decision's day
`before withdrawal`, on the `withdrawal day` or `after withdrawal`.

A walk that stops at 128 records is not read alone. The review walks
every dated decision and every decision on this claim in a selected
log. A day goes on along each link that any of these walks shows, and
a day that contradicts a derivation counts for every decision that
leads to it over those links. The entry keeps its `record limit` gap.
Behind the stop, a link that none of these walks reaches orders
nothing. That can only matter when the walk of a dated decision stops,
and then the result is partial.

| `incident.status` | Meaning |
| --- | --- |
| review | Complete. At least one explicit reliance in the interval |
| no reliance recorded | Complete. A target is withdrawn and no record in the interval rests on it |
| no withdrawal recorded | Complete. Nothing was withdrawn through `--as-of` |
| partial | Exit 1. The list may be short. Check `gaps` |
| unknown | Exit 1. `support` is unknown, `gap` says why and `review` is null |

Only the three complete answers are negative or positive results.
`gaps` names what is missing behind a partial one.

- `incident outside the dated record`. `unknown_intervals` lists the
  days before or after the declared coverage and the days after
  `--as-of`. The audit says nothing about them.
- `incomplete decision basis`. An entry has its own `gaps`: a record or
  source out of reach, an unresolved receipt, an observation that is
  not placed before the decision, a day that contradicts a derivation,
  or a dated row that does not lead to a decision on this claim. A row
  of `outside_interval` can have `gaps` too.
- `unavailable decision log` or `no decision log selected`.
- `decision log outside selection`. `unselected_logs` lists each log
  that a dated row names, on any day, and `--decisions` leaves out. The
  audit does not open it, so it may hold more decisions.
- `undated decision`. `undated` lists each decision on this claim in a
  selected log that has no dated row, when its ancestry cites a target,
  cannot be followed or holds a day that contradicts a derivation.
  Without a day it is neither inside nor outside the interval. A
  decision whose only rows are dated after `--as-of`
  counts as not made yet. It is listed here all the same if a compared
  report, or a decision dated by then, was made from it.

Decisions dated in the log but outside your interval appear in
`outside_interval` by day, pointer and cited runs. The audit does not
judge them. Once something is withdrawn it still opens each one,
because a decision made from a record shows that the record stood by
that day. The row's `gaps` say when this failed: the decision could not
be followed to its origin, the row does not lead to a decision on this
claim, or a day at or under it contradicts a derivation. Such a
decision may belong inside the interval or order the records
differently. The result is then partial.

The review knows a decision only by a dated row or by `derived_from` in
a selected log. Any other tie between a decision and a run leaves no
trace here. A dated row may point at a decision the reader cannot open.
The output then repeats the pointer from the row and leaves `record`
null. The audit trusts the rows and their days as it trusts the rest of
the history. An ancestry does not prove that the decision turned on that
run, and another run ID does not prove an independent test. Nothing
here shows whether a decision was carried out, reversed or reviewed
since.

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
means `partial`. With `--incident` that includes a partial or unknown
incident review. Check `gaps` even if visible transitions remain. The walk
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
