# Revisit unfinished work

Mount inside the app router with the viewer's current `Loaded` project. For a custom
presentation, `buildFollowups({ project, asOf, work })` returns the same review items.

```tsx
import { Followups, type Unfinished } from './followups';

const work: Unfinished[] = [
  {
    original: question, // e.g. an Item from digest.groups.question
    kind: 'question',
    answers: [{ ref: laterDecision, position: 'deputy', resolves: true }],
  },
];

<Followups
  project={project}
  asOf="2026-04-12"
  work={work}
  onReview={showComparison}
  onDismiss={hideSuggestion}
  onResume={openTask}
/>;
```

The adapter supplies one entry per explicitly unfinished line and related observations
by vault, note path and line id. Use only relationships known on the selected day.
A paused proposal or unfinished decision needs an explicit marker from the caller.
The API has no general answer relation. Use the same `position` for equivalent answers
and different values only for mutually exclusive alternatives. Set `resolves` only for
an explicit resolution. A replacement alone can also be a withdrawal.

The component looks up both sides in the supplied reading. Refresh it on access changes
and clear it while switching viewers. Pass whole readable notes, including replacements
outside the digest window. Only in-project replacements can be checked. Unverified
replacements and withdrawn answers are shown for context only. A note or listing gap
marks the reading incomplete. The comparison requires exact write days and a strictly
later stamp. A replaced original with no comparable answers is omitted, including
when the only answer was written the same day. A replacement dated to a month or
year can rule out an answer once that period ends. Observation months and years
start on their first day. The comparison skips repeated
questions and simple variations in case, whitespace or trailing punctuation. Missing
evidence, a drifted or unresolved anchor, or an inference limits the answer to a candidate.
An explicit owner statement counts as evidence and carries a notice that it has no
external citation.

Inspector links use valid time, opening each line at the start of its validity when
known. If a backdated replacement leaves no valid day, the link explicitly opens
the line in the current note without the Inspector's date filter. This leaves the
historical view. A later correction can affect that link and its `currentNoteOnly`
flag even before the cutoff reaches the correction's write date. Its words, dates
and identity stay out of the comparison. Write dates are checked separately here. Source
availability and anchor drift reflect the supplied reading. The API cannot reconstruct
deleted text or past permissions. Callbacks receive only the displayed comparison.
They request review, dismissal or resumption. Any write requires separate confirmation
in the host. This module keeps no note data in storage and makes no requests.

## Read a set-aside answer again

`buildFollowups` compares for one day and leaves out whatever was written down after it. So
a follow-up that looked answered stays that way when a correction is written down later
for a day that has passed. `refreshFollowups` reads such a follow-up again: for the same
day (`asOf`), from what is on record by the day of the reading (`recorded`). Without
`recorded` it reads what was written down by `asOf`, as `buildFollowups` does.

```tsx
import { FollowupRefresh, keepFollowup, type Followup, type Kept } from './followups';

// `kept` is the host's to store. Add to it where the host sets a follow-up aside, and in
// the onDismiss it passes to <Followups>.
const days = { project, asOf: day, recorded: today };
const setAside = (item: Followup) => save([...kept, ...keepFollowup(days, item)]);
const onDismiss = (item: Followup) => save([...kept, ...keepFollowup(days, item, 'dismissed')]);

// With every later reading of the project.
<FollowupRefresh
  project={project}
  asOf={day}
  recorded={today}
  kept={kept}
  onReopen={({ kept: one }) => save(kept.filter((other) => other !== one))}
  onDismiss={({ kept: one }) =>
    save(kept.map((other) => (other === one ? { ...one, disposition: 'dismissed' } : other)))
  }
/>;
```

`keepFollowup` gives one record for each answer the follow-up shows as holding: the ids of
the question, of that answer and of the endorsements of it that hold, and none of their
words. A follow-up without such an answer gives none, so the host's own list of
dismissals still covers it. `refreshFollowups({ project, asOf, recorded, kept })` returns
one result for each record, in the same order, for a presentation of your own.

| Status         | Means                                                                                                                                                     |
| -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `answered`     | The cited answer holds on the day, and it is stated or a person's endorsement of it holds.                                                                |
| `replaced`     | The cited answer was replaced, and the one line that holds in its place is stated or endorsed. It may answer otherwise, or take the answer back: read it. |
| `unresolved`   | The reading shows that no approved answer holds. `reason` says why.                                                                                       |
| `inaccessible` | A line that the answer depends on could not be read or checked. No finding.                                                                               |
| `dismissed`    | The record says the person dismissed it. Nothing was read for it.                                                                                         |

The rule for approval is the one of `examples/current-answer`. A `#stated` line counts by
itself. Any other line counts once a person endorsed it: an `[endorsed]` line with
`#stated`, written by an author whose `kind` is `human`, that points at that very line, has
a day of its own, has started by `asOf`, and has neither ended nor been replaced. An
endorsement counts for the lines it points at. It does not pass to a line that replaces
one of them, so a correction that nobody endorsed is `unresolved`
(`unapproved-replacement`) and never an answer.

The other reasons of `unresolved` are `competing-replacements` (several lines replace the
answer and none replaces the others), `ended` (it stopped holding and nothing holds in its
place), `approval-withdrawn` (it holds, and every endorsement of it ended or was replaced)
and `no-approval` (it holds without one). The result carries each line with what is
shown of it, and the card links each to the Inspector: the replacement, the line that
took an endorsement back, and a line that ended by its own date.

`inaccessible` keeps missing data apart from a finding. Its reasons:

- `question`, `answer`: the line is not among the lines the reading has for the day.
- `replacement`: a line the server names as replacing one of them is outside the reading,
  was cut, belongs to another reading of its note, or has a stamp of a month or year that
  is not over.
- `approval`: an endorsement that the record names, or that may be one, cannot be read or
  placed, or two notes of one title hold the line it names.
- `incomplete`: no approval was found, and not every note of the vault was read. The
  reading has a note or listing gap, or the project is one folder. An endorsement can be
  in any note of the vault, and nothing on the endorsed line names it.

What was found is never taken back by that: an answer with an endorsement that holds is
`answered` in an incomplete reading too, and a replacement that was read is shown. The
card offers Reopen and Dismiss on every result but `answered`.

A record with `disposition: 'dismissed'` comes back as `dismissed`, with nothing of the
notes, and so does any other record of the same question and answer. Only the host changes
a record. Reopen and Dismiss are requests, as in `Followups`: the host stores the change,
moves the focus when a card leaves, and asks before any write.

Lines are known by their ids, so an edit elsewhere in the note changes nothing: another
checksum, other line numbers, a new proposal that names the answer. An edit of a kept line
itself gives it another id (contract 4.4), and a record that needs that line then reads as
`inaccessible`.

Limits:

- Only the supplied reading is looked at, for one vault. So in a project of one folder a
  lost approval reads as `incomplete` and not as `unresolved`. The server names no
  replacement that the viewer may not read, so such an answer still reads as holding.
- Each record is judged by itself. A question with two kept answers gets two results, and
  nothing here combines them or looks for a dispute between them. An objection
  (`[contradiction]`) is not read either. `buildFollowups` shows positions that disagree
  when the adapter supplies them.
- A line stamped after `recorded`, or one that starts after `asOf`, does not count yet. A
  replacement or endorsement like that changes nothing, and a question or answer like that
  reads as `inaccessible`. Days are whole days. An endorsement that starts in a month or
  year without a day cannot be placed (`approval`).
- The API has no write time to ask for and keeps no past permissions. `recorded` filters
  by the stamps of the lines read now.
- The host keeps the records. Clear them when the viewer changes, as for `work`. A record
  whose question cannot be read has no card, only a count: drop it by its
  `reason: 'question'` if it should go.

Run `npm test -- src/briefing/followups` from `ui/`. The examples use the synthetic
Harbor capture, the briefing question from `eval/current/cases.json`, and the turnstile of
`eval/resolution_cases/arrivals.py` as a real server answered for it
([fixture/capture.py](fixture/capture.py) rewrites or checks `fixture/turnstile.json`).
