# Which refund limit did the record support on 20 February?

Harbor wrote down a change on 10 March that applied from 16 February.
Compare **today's evidence** for 20 February with **the lines stamped through
20 February** for that same day. The first gives €80 and the second €50.

## Try it offline

Use Python 3.11+ on a POSIX system and the portable Rust rewrite. Run from the
repository root. The [time axes evaluation](../../eval/time_axes/README.md)
creates a corrected copy of its invented vault in a new directory.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
python3 eval/time_axes/run.py --binary "$EXOGRAPH" --keep target/harbor
python3 examples/recorded-history/history.py --binary "$EXOGRAPH" \
  --root target/harbor/root --as person:alice --vault team/harbor \
  --note decisions/harbor-refunds.md --effective 2026-02-20 \
  --recorded-through 2026-02-20 "refund limit"
python3 examples/recorded-history/test_history.py -v
```

Repeat the question with a different cutoff. Both dates are required, in
`YYYY-MM-DD`. The write cutoff includes the entire local day on the stamp.

| Effective day | Recorded through | `current_evidence` | `recorded` |
| --- | --- | --- | --- |
| Feb 20 | Feb 20 | €80 | €50, line `0ca6a6b41913` |
| Feb 20 | Mar 9 | €80 | €50, still open |
| Feb 20 | Mar 10 | €80 | €80, line `c850201323f6` |
| Feb 15 | Mar 10 | €50 | €50, ends Feb 16 |

## When could the record first support a correction?

Take the 12 digits after `#^` in a decision's `id` from the first command.
Keep the same vault, note, query and effective day. Give both ends of the
window of write cutoffs. For Harbor's €80 line, run

```sh
python3 examples/recorded-history/history.py --binary "$EXOGRAPH" \
  --root target/harbor/root --as person:alice --vault team/harbor \
  --note decisions/harbor-refunds.md --effective 2026-02-20 \
  --recorded-from 2026-02-20 --recorded-through 2026-03-15 \
  --trace-line c850201323f6 "refund limit"
```

The record first supports €80 **after the end of 9 March and by the end
of 10 March**. It applied from 16 February. The opening view for 20 February
still gives €50. For today's retrospective answer use the original command
without `--recorded-from` and `--trace-line`.

The trace uses the approval rules below. It rebuilds both endpoints and
each distinct write day of the related observations between them, including
reviews in other notes. Read `points` in order. Each point gives the answer
for the same effective day, whether the selected line alone is supported
(`supported`), and the citations. Follow `endorsed_by` to the approval in
`reviews`. At a later cutoff, find that approval's `replaced_by` IDs in
the same point. A pure withdrawal appears in `reviews`. One that also
replaces a choice appears with the decisions, for example in `current`
if it sets a new limit. Check the note, line number, quote, `written`
and effective range together.

| Trace state | What the day-end records establish |
| --- | --- |
| `first_supported` | The first qualifying cutoff falls in `(first.after, first.through]`. |
| `by_start` | Already supported at the opening cutoff (`first.through`). The earlier boundary is untested, so `first.after` is null. |
| `not_supported` | The line was found, but no day-end view in the window supported it as the sole answer. |
| `unknown` | Check `reason`. Missing lines, sources, dates or access, incomplete reads and unresolved disputes can prevent a conclusion. |

For a harder replay, run the following tests with the same `EXOGRAPH`.
They use private temporary copies of Harbor.

```sh
python3 examples/recorded-history/test_history.py -v -k trace
```

In the delayed case the €80 line is inferred on 10 March. A stated human
endorsement in `reviews.md` line 2 first supports it on 12 March. Line 3
withdraws that endorsement on 15 March. Both window endpoints give €50.
In the same-day cases, all lines stamped that day enter together.
`same_day_order_unknown` means nothing establishes their order. Even a
negative day-end result cannot rule out brief support within a day.

Only surviving stamped observations and explicit review pointers establish
these bounds. Source file availability is checked today. The trace cannot
date a source import, verify a passage or code, or establish what an assistant
actually received. Use a small, quiet vault. Each cutoff starts a fresh
offline server. To vary the effective day instead, use the comparison below.

## Which handoffs need another look?

Add `--handoffs` to the trace and pipe in a JSON array. Pick receipts for
the **same decision and effective day**. Copy each cited decision's full
`id` from the handoff. This example uses the corrected Harbor copy above.

```sh
printf '%s\n' '[
  {"at":"2026-03-09", "cite":"team/harbor:decisions/harbor-refunds.md#^0ca6a6b41913"},
  {"at":"2026-03-10T17:00:00", "cite":"team/harbor:decisions/harbor-refunds.md#^0ca6a6b41913"},
  {"at":"2026-03-11", "cite":"team/harbor:decisions/harbor-refunds.md#^c850201323f6"}
]' | python3 examples/recorded-history/history.py --binary "$EXOGRAPH" \
  --root target/harbor/root --as person:alice --vault team/harbor \
  --note decisions/harbor-refunds.md --effective 2026-02-20 \
  --recorded-from 2026-02-20 --recorded-through 2026-03-15 \
  --trace-line c850201323f6 --handoffs "refund limit"
```

Read `handoffs` by `receipt` number, starting at 1 in input order.

- `unaffected` includes receipt 1. Its citation and the sole recorded
  answer both match the opening answer.
- `indeterminate` includes receipt 2. A write on that day could come
  before or after the handoff, even at 17:00. The join sets aside every
  related write day, even if its day-end answer stayed the same.
- `affected` includes receipt 3. Review a handoff when the sole answer
  changed from the opening check (`changed_answer`) or when the receipt
  cites a different decision from the one supported then (`citation_mismatch`).
  The comparison uses exact line IDs. It cannot tell whether different
  wording means the same thing.

For a temporary change run
`python3 examples/recorded-history/test_history.py -v -k handoffs`.
In the delayed replay both checks give €50. The 11 and 18 March handoffs
cite €50 and are unaffected. The 13 March handoff citing €80 and the
14 March handoff still citing €50 both need review. Follow `transition.day`
to the 12 March point's endorsement and `next_transition.day` to the
15 March withdrawal. Both change days are indeterminate. A transition
gives the adjacent day-end answers, with null for a missing or disputed
choice. A null transition means no such change in that direction within
the window. On a write day look up the receipt's own `day` in `points`.

Use exactly `at` and `cite`. Convert times to the stamps' local calendar
first (`YYYY-MM-DD` or `YYYY-MM-DDTHH:MM:SS`, no offset). The window
starts **after** the opening day and includes the closing day. Times
outside it, malformed rows, unavailable traces, missing or disputed
answers at either the opening or the handoff, and citations absent from
the corresponding day-end decision groups leave the receipt indeterminate.
Check `reason` before drawing conclusions. The join never fetches receipt
references or prints unmatched citations. Supply a UTF-8 JSON array
up to 1 MiB with unique keys. An empty array asks about no handoffs.
Only supplied receipts are checked. They prove neither delivery nor
execution, and cannot establish what anyone saw.

## Did an approval run out?

Add `--compare-effective` to the same command. For example, the workshop
in the [resolution cases](../../eval/resolution_cases/README.md) has an
explanation for a noisy press. Nora approved it until the July service.
Keep the record fixed at 14 April and move the effective day by one day.

```sh
python3 examples/recorded-history/history.py --binary "$EXOGRAPH" \
  --root eval/resolution_cases/root --as person:nora --vault org \
  --note projects/machines.md --effective 2026-06-30 \
  --recorded-through 2026-04-14 --compare-effective 2026-07-01 "press hums"
```

`before.current` gives the belt explanation. On 1 July the same line is
in `after.unconfirmed`. The team should check the cause before relying on it.
`change.lost[0].approvals` gives Nora's exact line and its exclusive end.
There is no recorded alternative here.

The second effective day must be later. Both views use the same inclusive
write cutoff unless you also give `--compare-recorded-through YYYY-MM-DD`.
For example, add `--compare-effective 2026-02-21 --compare-recorded-through 2026-03-10`
to the Harbor command to include the late correction only on the second side.
Changing both dates can show the effect of new information as well as time
passing. A second cutoff earlier than the first is allowed. If it removes
the old approval from view, its disappearance alone cannot prove expiry.
The comparison prints only the two projected views.

Read `change.state` first.

- `support_lost` means at least one previously supported inference lost
  its last active human approval. Match each `lost[].id` to `before.current`.
  Each approval cites its end and any effective `[supersedes]` withdrawal
  in `withdrawals`. An expired approval needs no new write.
- `restored` names the choice in `after.current` that the inference directly
  replaced and that applies again. A null value means no such unique
  predecessor was established. Check the second view for a different choice,
  a dispute or uncertainty. A dispute can lose one supported alternative
  without either side having been the sole answer.
- `review: required` lists open `actions` to reconsider before proceeding.
  Use the [decision record convention](../decision-record/CONVENTION.md)
  and write a `[next]` line pointing at the choice, even across notes in the
  same vault. For example, when approval for an €80 limit ends and €50
  applies again, review an open €75 refund linked to the €80 line.
  Only stated or human-endorsed steps active on the second day count.
  A supported replacement closes the step. Record a new linked `[next]`
  for new work. `no_linked_action` covers only these explicit links.
  An undated or unconfirmed step can leave review `unknown`. So can an
  active, supported objection to a step, its completion or the approval of
  that completion. Known open steps stay listed even when other reads are
  incomplete. Check `actions_complete` for gaps in linked work or its
  citations. A partial citation carries `citation_incomplete: true`.
- `no_support_lost` means no such loss between the endpoints. Other
  changes and lapses followed by renewal can still have occurred.
  `unknown` withholds the comparison when a view cannot be reconstructed.
  A known approval end can still be reported when the remaining lines are
  unconfirmed, indirect or due to start later. None settles the new choice.

In comparison and trace modes, a replacement displaces a choice when stated or
endorsed by a human. An unsupported replacement can still point back to a
single predecessor. A stated `[endorsed]` line counts only with a human
author and only while it applies. A withdrawal must point at that approval.
If the withdrawal also replaces a choice, it remains in the decision history.
An objection to an approval or withdrawal can leave the choice disputed.
An empty or reversed withdrawal range makes the answer incomplete.
When more than one supported choice survives, the result is disputed.
The command cannot infer a withdrawal, a dependency or completion from prose.
Use a query specific to the decision. Outside these two modes, the
single-day resolver still withholds an answer for an unconfirmed replacement.

## Read the answer

Each side has its own `state`. In a `current` answer, read the quote and line ID
in `current[0]`. Check `written` beside `from` and the exclusive `to`. A
`disputed` answer keeps the alternatives. `previous` gives only history.
For `unknown`, read `reason` and withhold judgment even if lines are listed.
The program prints JSON including uncertainty on success. Invalid arguments
exit with status 2.

Give words from an observation in one exact derived note path. Use words from
the earlier line. Searching for “80 euros” alone gives no February match,
since only the March correction uses those words. The
[current-answer resolver](../current-answer/README.md) follows replacements,
objections and endorsements within the vault, even across notes and changes
of wording. Its matching rules, provenance checks and limits apply. A source
reference cites what the observation says. The command does not verify the
passage, interpret withdrawals in prose or check code drift.
`leads_only` means there were partial matches. The command omits these leads.
Try words from a single observation.

**What this can establish** is which surviving observations carry qualifying
write days and which of them support a decision. It assumes the stamps are
accurate, including the hand-written ones in Harbor. It cannot prove the
contents of an earlier vault, when a line first arrived, what anyone saw or
what they knew. It does not implement the [proposal for verified UTC
instants](../../docs/decisions/2026-12-23-knowledge-at-time.md).

- `missing_write_day` means a match, a review of relevant evidence or its
  target lacks a full write day. No observation, source or file date fills it in.
- `same_day_order_unknown` flags multiple related observations stamped on
  the same day. There is no within-day cutoff or last-writer tie break.
- `missing_or_edited_target` flags a review whose target cannot be resolved
  in today's evidence.
- `missing_or_edited_history` withholds the historical result if a review
  lacks its target or logged text has disappeared. Either can signal an edit.
  This check is conservative across the selected vault. An unrelated broken
  review or an abandoned write can also block an answer. Unlogged edits,
  moves and deletions can go undetected. No deleted text is recovered.
- `incomplete_evidence` warns about missing provenance, an unresolved
  source or a line with neither source nor code anchor.
- `code_not_checked` means the command found a code anchor. Both views
  preserve the citation and omit `drift` and `has_source` because the
  offline copies contain no repositories.
- An inaccessible or absent note gives `not_found`. Incomplete reads,
  damaged files or failed checks give `unknown`. None establishes absence
  of a decision. For `server_unavailable`, check the binary, configuration
  and caller chain. The server can refuse to start for an unknown identity.

## What runs

Use a trusted local launcher and binary, as for `exograph serve`. Repeat
`--for` for earlier identities in chain order. The command first checks
`status` for the chain under today's configuration in a private temporary
root. It reads only the selected permitted vault. If repositories are configured,
it uses `repo remove` on a scratch config and checks that only the repository
list changed, so the servers have nothing to fetch. Use `[[repo]]` tables.
The portable CLI refuses to edit nonempty inline repository arrays. Each
repository command and server session has a two-minute time limit.

The command stages Markdown and author records, with no source indexes,
credentials or Git directories. It checks write logs for missing rows locally.
The first server copy supplies today's answer and the parsed observation
locations and stamps. In a separate copy, excluded rows become blank lines.
A fresh index recomputes every link and validity range before the same
resolver answers again. Historical citations retain physical line numbers
in the surviving files and omit synthetic checksums. Titles, author records,
permissions and source availability reflect the present.

Use small, quiescent roots. The command checks inputs again before returning,
without locking writers. Concurrent changes that revert between reads can
escape detection. It refuses a symbolic link as the root or during the vault
walk, invalid UTF-8, files over 8 MiB, more than 64 subdirectories in a path,
and snapshots over 1,000 files or 32 MiB. Each derived note must fit in 20 reads of up to 400 lines
each, even when unrelated to the question. The 200-observation limit applies
separately to each decision resolution, step check and comparison citation.
Private scratch directories under `/tmp` are removed on
normal exit. The tests compare source bytes, entries and change times around
each invocation, even with the temporary directory environment set to the
source root.
