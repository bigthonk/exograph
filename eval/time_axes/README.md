# When a decision applied, and when somebody wrote it down

Can I ask both what applied in February and what we knew in February? **The first, yes. The
second, no**: no tool takes a point in write time. This evaluation pins both halves, so that
nobody takes the answer to one question for the answer to the other.

```sh
cargo build --release
python3 eval/time_axes/run.py                # about a second; no model, no network, no key
python3 eval/time_axes/run.py --keep DIR     # leaves its two roots in DIR, a new directory
python3 eval/time_axes/time_axes_test.py     # checks the evaluation itself, no binary needed
```

A run ends with `PASS` or `FAIL`, and `FAIL` exits 1. `--binary` names another build, such as
`rattle/rust/target/release/exograph`. CI does not run it.

## The late correction

An invented team sets a refund limit of 50 euros on 2 February 2026. On a call on the 13th
it raises the limit to 80 from the 16th. Nobody writes that down until 10 March:

```
- [supersedes] @effective:2026-02-16 The Harbor refund limit is 80 euros; replaces [[Harbor refunds#^0ca6a6b41913]] #stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)
```

| Date | Here | In an answer (`detailed`) | Set by | What selects by it |
|---|---|---|---|---|
| Observation date: when it was said or true | 13 February | `date` | `date` of `note_append`, by default today | `since`, `until` |
| Effective range: when it applies | from 16 February | `valid.from`, `valid.to` | `effective_from`, `effective_to`; without them it starts at the observation date and ends where a superseding line starts | `as_of` |
| Write time: when it was recorded | 10 March | `written`, a day | the server's clock, never the caller | **nothing**, where the line has an observation date |

On a line with no observation date, `since` and `until` use the stamp instead.
`written` is the server's local day. The exact time, in UTC, is in the write log (contract
5.2) under the line's `write_id`; no tool returns it.

## The answers

The same questions before and after the correction. `case.json` has the line ids and
each call's query and dates; `run.py` adds `mode: literal`, `scope: [notes]`, the vault and the
verbosity.

| Question | Call | Before | After |
|---|---|---|---|
| Which limit applied on 20 January? | `as_of` | no results | no results |
| Which limit applied on 10 February? | `as_of` | 50 | 50 |
| Which limit applied on 14 February, after the call and before the change? | `as_of` | 50 | 50 |
| Which limit applied on 20 February? | `as_of` | 50 | **80** |
| What had been said about the limit by 14 February? | `until` | 50 | 50 and 80 |
| What has been said about the limit since 10 February? | `since` | no results | 80 |
| What is on record about the boxes for 5 February? (the stamp's day) | `since`, `until` | the supplier | the supplier |
| What was on record about the boxes by 4 February? | `until` | no results | no results |
| Who supplies the boxes, whatever the date? | no date | the supplier | the supplier |
| Who supplied the boxes on 20 February? (the line has no date) | `as_of` | no results | no results |
| On 20 February, which limit did the notes give for that day? | **unsupported** | 50 | 50 |
| What was written about the limit since 1 March? | **unsupported** | nothing | 80 |

For the two unsupported questions, the table gives the right answers. No call asks either
question, and the nearest ones answer another:

- `as_of: 2026-02-20` then gives 80, which nobody had written by that day.
- `until: 2026-02-20` then gives both lines, because the call was on the 13th.
- `since: 2026-03-01` gives nothing, before or after: the correction was written in March
  but its observation date is in February.

The run fails if one of these calls ever becomes the right answer both before and after, as
that means the case is out of date.

## Unsupported is not the same as no results

| What comes back | What it means |
|---|---|
| `hits: []` and no `skipped`, `unindexed` or `partial` | For a question about effective dates, no results: no matching line is valid on that day. It does not say that nothing was recorded. The supplier's line exists, but has neither an effective range nor an observation date, so no `as_of` finds it |
| `hits: []` with `skipped: [{scope: notes, filter: as_of}]` | Not asked: `as_of` was a ref or a commit, which says nothing about a note |
| `invalid_argument` on `as_of` | Not supported: `read` of a note with `as_of`. No tool serves an earlier version of a note |
| Hits or `hits: []`, for a question about write time | **Not supported, and no warning.** The call answered a question about effective or observation dates. After the correction, `since: 2026-03-01` is empty although the 80 euro line was written in March. The client has to say that the question is unsupported |

## A historical answer can point at a later line

After the correction, `as_of: 2026-02-10` still gives the 50 euro line, but now with
`superseded_by` naming the line written on 10 March, and `valid.to` of 16 February. `as_of`
chooses lines by their range as the vault stands now, as last indexed. It does not hide what was learned
since. The run checks the pointer at both verbosities, and `valid.to` at `detailed`.

## Dated examples for the timeline and the briefing

`lines` in `case.json` gives each line's dates and pointers before and after the correction,
as `read` returns them at `detailed`. `--keep DIR` leaves the corrected vault in `DIR/root`
and, in `DIR/note_append`, one in which the server wrote the correction today.

- **Timeline (#417).** `first` and `late` are the before and after pair. Show 80 as in force
  from 16 February and as written on 10 March. A view at 20 February is what is now
  recorded as applying then, not what the team believed.
- **Briefing (#415).** `late` is an observation added late, not a change that starts today.
  A `since` later than 13 February does not find it, so a digest built on `since` has to say that it can miss late
  records. The web UI's `GET /api/activity` does filter by write time, but lists only what
  agents wrote through the server, so not this line, which a person wrote
  (`docs/decisions/2026-12-21-api-activity.md`; not run here).
- **Unknown stays unknown.** `unstamped` has no `written`, and `undated` has no `valid`. Do
  not fill either from another date.

`written` lets a client leave out lines written after a day, but that is not what the notes
said on that day: a line edited or deleted since is gone, a line with no stamp cannot be
placed, and `valid.to` and `superseded_by` come from today's vault. #397 is about that.

## How it is checked

The committed answers do not come from the server. `expected.py` works them out from the
dates on the lines, and `time_axes_test.py` compares the two. `run.py` asks a server four
times: before the correction, after it is added to the file, after the index is deleted and
rebuilt, and in a copy where `note_append` writes it. In that copy the stamp must be today's,
the write log must hold the time, and every answer must be the same.

The February and March stamps are typed into the fixture, since a server only stamps today.
Not covered: partial dates, an `@effective` end, several corrections of one line, a correction that starts before
the line it replaces, a correction with no date of its own, and the web UI's own routes.

`contract-wording.md` proposes wording for the next contract review.
