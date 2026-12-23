# What could Harbor have known before the correction?

**Proposal for review, #397.** The [version 2 contract](../CONTRACT.md) stays frozen.
This note and its [oracle](../../eval/knowledge_at.py) propose semantics only.
No tool argument, response field or storage change is approved.

On 20 February, Harbor's decision note gave a refund limit of **€50**. On 10 March a
postmortem recorded a change to **€80**, discussed on 13 February and effective
from 16 February. Both answers describe 20 February. The difference is which
writes we allow as evidence. This is the unmet `known-feb-20` question in
[#396's evaluation](../../eval/time_axes/README.md).

## Proposed question

For a validity day **D**, which observations recorded through **K** applied on D?
“Known” here covers the specified decision record, excluding what a reader
might infer separately from meeting transcripts. It makes no claim
about who saw a note, what someone remembered or who held access then. D and K
are independent. A February record can describe a rule due to start in April.

1. **Check access now** for the caller's entire chain (contract §7.3), including
   on every later page. A specific note outside reach gives `not_found`. Search
   omits unreadable vaults. Exclude their claims, pointers and effects on validity,
   counts and uncertainty before considering time. A past grant cannot restore
   access. A current grant permits the same history as for any current reader.
2. **Reconstruct the record through K.** Use only landed writes with recording
   time ≤ K, using the verified log entry's UTC `time` (§5.2) for a server write.
   Resolve abandoned writes and retries before selecting by time. A UTC date includes
   its entire day. An instant includes the named UTC second and every write in
   that second. Use vault order to replay ties within a vault. Do not compare
   order counters across vaults. Reject partial cutoffs, local times and fractions
   in this proposal. The observation date, local `written` stamp, file timestamps,
   git commit time and source dates cannot substitute for the recording instant.
3. **Recompute validity and pointers** within that record, including superseders
   whose words miss the query. Apply §§4.2 and 4.4. Start at the effective start
   or else the observation date. Use an explicit exclusive end if present, else
   the earliest closing start among the included superseders, else leave it
   open. For closure only, a superseder without a start falls back to its stamp
   date, as today. A later write cannot shorten a range or appear in `superseded_by` before
   its recording time. Do not return today's checksum, text or links as a historical
   snapshot. Filtering today's hits by stamp would already have lost the €50 line.
4. **Select for D**, a full calendar day, with start ≤ D < end (or no end). Keep
   the existing first-day convention for month/year validity dates. A missing
   start supplies no affirmative answer. Apply matching last. Independent
   conflicting claims can both survive.

A withdrawal without replacement closes its target like a superseder. It supplies
no new limit and does not revive an earlier one. Keep the withdrawal as evidence
once recorded. A contradiction by itself leaves both claims for review. Version 2
has no distinct withdrawal operation. The oracle explicitly identifies one invented
withdrawal by id, without inferring intent from free text.

## Where the answer stops

- An import without trustworthy recording evidence is **unknown**, even with a
  typed stamp. A day alone is insufficient for the recording instant. A future
  import receipt could prove when the vault acquired the
  line, never when it was first known elsewhere. If a matching claim or any
  relevant superseder has unknown recording time, withhold the answer for that
  topic. An unrelated undated import does not affect it.
- **No applicable claim** requires complete evidence and an empty selection.
  **Unsupported** means the requested operation or reconstruction is unavailable.
  Neither an incomplete search nor missing history establishes an empty answer.
- The current log and surviving files do not in general prove a complete history
  through edits, deletions, moves, merged clones or ambiguous duplicate lines.
  Do not reconstruct removed content from a stray log entry. A trusted baseline,
  detectable gaps, reliable clock and ordering evidence, a representation for
  withdrawals and a way to report uncertainty need decisions before any new
  argument. Replaying historical permissions is outside this proposal.

## Compare with the current tools

Run from the repository root with Python's standard library and a local binary.

```sh
cargo build --locked
python3 eval/time_axes/run.py --binary target/debug/exograph
python3 eval/knowledge_at.py --binary target/debug/exograph
```

The second check reuses the [Harbor files and line ids](../../eval/time_axes/case.json).
It stipulates recording instants of 2 February at 09:00 UTC and 10 March at
12:00 UTC for the €50 and €80 lines. The synthetic files alone lack this proof.
All dates are in 2026. The table compares proposed claim ids with actual
`search` hits for “refund limit” using `as_of` D, after the correction is on disk.

| D | K (UTC) | Proposed | Version 2 |
| --- | --- | --- | --- |
| Feb 20 | Feb 20 | `0ca6a6b41913` (€50) | `c850201323f6` (€80) |
| Feb 20 | Mar 10 11:59:59 | `0ca6a6b41913` | `c850201323f6` |
| Feb 20 | Mar 10 12:00:00 | `c850201323f6` | `c850201323f6` |
| Feb 15 | Mar 10 | `0ca6a6b41913`, ends Feb 16 | same id and pointer to €80 |

With `until` Feb 20 both ids match on observation date. A note `read` with
`as_of` fails with `invalid_argument`. For “courier”, `as_of` Feb 20 returns
`f746d9d115f5` despite unknown recording time.

The check then appends withdrawal `3d7a6deb4883`, recorded on 15 March at
10:00 UTC and effective from 18 February. For Feb 20, K = Mar 14 still gives
€80, K = Mar 15 gives no limit. Version 2 now finds no limit on Feb 20 and
finds the withdrawal by “Withdraw”. Finally Alice loses team access. In a new
session even a Feb 17 search, previously returning €80, searches no Harbor
vault, and a direct read gives `not_found`.

The oracle covers one append-only note, unique ids, whole-day effective starts
and known review targets. The UTC times and withdrawal designation exist only
in the exercise. Passing these checks reproduces the gap in today's tools.
