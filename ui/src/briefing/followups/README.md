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
const onDismiss = (item: Followup) =>
  save([...kept, ...keepFollowup(days, item, 'dismissed', kept)]);

// With every later reading of the project.
<FollowupRefresh
  project={project}
  asOf={day}
  recorded={today}
  kept={kept}
  onReopen={({ records }) => save(kept.filter((_, at) => !records.includes(at)))}
  onDismiss={({ records }) =>
    save(kept.map((one, at) => (records.includes(at) ? { ...one, disposition: 'dismissed' } : one)))
  }
/>;
```

`keepFollowup` gives the records to add, as ids: of the question, of an answer and of the
endorsements of that answer that hold, and none of their words. Set aside, a follow-up
gives one record for each answer it shows as holding, and none while it shows no one
answer: open, in conflict, or with a replacement to check. A question, a proposal, a goal,
an objection and an endorsement are no answers, whoever stated them, and are never set
aside as one. Dismissed, it gives one record for every line it shows and, with the
host's records as the last argument, one for every answer that was set aside for its
question before. So a dismissal covers an answer that the follow-up now shows as
withdrawn, or no longer shows.

`refreshFollowups({ project, asOf, recorded, kept })` returns one result for each question
and answer, in the order first given, for a presentation of your own. Records of the same
two lines are read as one, with every endorsement that any of them names, so their order
changes nothing. `records` holds their places in `kept`: use it to change them all, as
above. Nothing else of a record comes back: a result and the callbacks carry the lines
that were read now, with their words as the notes have them, and no reference that only
a record held.

| Status         | Means                                                                                                                                                     |
| -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `answered`     | The cited answer holds on the day, and it is stated or a person's endorsement of it holds.                                                                |
| `replaced`     | The cited answer was replaced, and the one line that holds in its place is stated or endorsed. It may answer otherwise, or take the answer back: read it. |
| `unresolved`   | The reading shows that no one approved answer holds. `reason` says why.                                                                                   |
| `inaccessible` | A line that the answer depends on could not be read or checked. No finding.                                                                               |
| `dismissed`    | A record says the person dismissed it. Nothing was read for it.                                                                                           |

The rule for approval is the one of `examples/current-answer`. A `#stated` line counts by
itself. Any other line counts once a person endorsed it: an `[endorsed]` line with
`#stated`, written by an author whose `kind` is `human`, that points at that very line, has
a day of its own, has started by `asOf`, and has neither ended nor been replaced. An
endorsement counts for the lines it points at. It does not pass to a line that replaces
one of them, so a correction that nobody endorsed is `unresolved`
(`unapproved-replacement`) and never an answer.

An endorsement without a day of its own confirms nothing. A replacement without one starts
on the day it was written down, so it does not reach back to an earlier day.

The other reasons of `unresolved`:

- `replacement-approval-withdrawn`: the line that replaced the answer was endorsed, and
  every endorsement of it ended or was replaced.
- `competing-replacements`: several lines replace the answer and hold, and none replaces
  the others. Each of them may be approved. Their approval is not weighed, and the card
  says "Replacements compete".
- `ended`: the answer stopped holding and nothing holds in its place.
- `approval-withdrawn`: the answer holds, and every endorsement of it ended or was replaced.
- `no-approval`: the answer holds, and the reading has no endorsement of it for the day.
- `not-an-answer`: the line that holds is a question, a proposal, a goal, an objection or
  an endorsement.

The result carries each line with what is shown of it, and the card links each to the
Inspector: the replacement, the line that took an endorsement back, and a line that ended
by its own date.

`inaccessible` keeps missing data apart from a finding. Its reasons:

- `question`, `answer`: the line is not among the lines the reading has whole for the day.
- `replacement`: a line the server names as replacing the answer, or a line that replaced
  it, is outside the reading, was shortened, belongs to another reading of its note, or
  has a stamp of a month or year that is not over.
- `question-replacement`: the same of a line that replaces the question. It may answer the
  question otherwise, so an answer that holds with its endorsement is not confirmed.
- `approval`: an endorsement that a record names, or a line that may be one, cannot be read
  or placed: it is not in the reading, came without its text, or has a stamp of a month
  that is not over. Or its pointer is in doubt: the server did not resolve it, or another
  note of the same title holds a line with that id, has a line whose id cannot be told, or
  was not read to its end (the reading has a note gap or a shortened answer for it). In a
  project of one folder a pointer that names its note by the title alone is in doubt, too:
  a note of that title may lie outside the folder, and the server means the first note of
  the title in path order that holds the line. A pointer with the path of the note
  (`[[projects/entrance#^id]]`, with or without `.md`) names one note, and is certain there.
  A line that is surely none on the day does not count here: one written down or starting
  later, one by an agent, one that is not stated.
- `incomplete`: no approval was found, and not every line of the vault was read whole.
  The reading has a note or listing gap, the project is one folder, or a line that is on
  record for the day was shortened, came without its id or its text, or stands in the text
  of a note with no observation for it. An endorsement can be in any note of the vault,
  and nothing on the endorsed line names it.

What was found is never taken back by that: an answer with an endorsement that holds is
`answered` in an incomplete reading too, and a replacement that was read is shown. The
card offers Reopen and Dismiss on every result but `answered`.

A line that the server shortened in any part (the line, its place, its author, its days or
a pointer; contract 3.2) may lack a member that was left out. So no finding rests on one,
and nothing is read from what it lacks: only a stamp or date after `recorded`, or a start
after `asOf`, rules such a line out. That much is read of every line the reading knows by
its id, with or without its text, so a line that was written down later changes nothing
about an earlier record, however little of it was read.

Whether the reading is whole is judged from the reading itself: its gaps, its lines, and
the text of its notes. Text that reads as an observation (`- [category] words`, outside
frontmatter and fenced code) and has no line of the reading at its number counts as a
line that was not read, unless its own stamp or date puts it later. The loader leaves out
an observation without line numbers and reports no gap for it, and this is how such a
line is still seen. What the server returned neither as a line nor as text cannot be
seen, and neither can a note that the listing does not name.

A record with `disposition: 'dismissed'` comes back as `dismissed`, with nothing of the
notes, and it takes every other record of the same question and answer with it, whichever
came first. Only the host changes
a record. Reopen and Dismiss are requests, as in `Followups`: the host stores the change,
moves the focus when a card leaves, and asks before any write.

Lines are known by their ids, so an edit elsewhere in the note changes nothing: another
checksum, other line numbers, a new proposal that names the answer. An edit of a kept line
itself gives it another id (contract 4.4), and a record that needs that line then reads as
`inaccessible`.

Limits:

- Only the supplied reading is looked at, for one vault. So in a project of one folder a
  lost approval reads as `incomplete` and not as `unresolved`. So does one in a note whose
  text has an observation outside what the server gave as lines: for example a note read
  from a later line on, where fenced code cannot be told from text. The server names no
  replacement that the viewer may not read, so such an answer still reads as holding.
- In a project of one folder an answer whose only endorsement names the note by its title
  reads as `inaccessible` (`approval`) and not as `answered`, whether or not another note
  has that title: the notes outside the folder are not in the reading. An endorsement
  with the path of the note is counted.
- Each question and answer is judged by itself. A question with two kept answers gets two
  results, and nothing here combines them or looks for a dispute between them. An objection
  (`[contradiction]`) is not read either. `buildFollowups` shows positions that disagree
  when the adapter supplies them.
- A line stamped after `recorded`, or one that starts after `asOf`, does not count yet. A
  replacement or endorsement like that changes nothing, and a question or answer like that
  reads as `inaccessible`. Days are whole days. A stamp of a month or year counts once
  that period is over by `recorded`. Until then an endorsement with such a stamp cannot be
  placed (`approval`), and neither can a replacement (`replacement`).
- The API has no write time to ask for and keeps no past permissions. `recorded` filters
  by the stamps of the lines read now.
- The host keeps the records. Clear them when the viewer changes, as for `work`. A record
  whose question cannot be read has no card, only a count: drop it by its
  `reason: 'question'` if it should go.

Run `npm test -- src/briefing/followups` from `ui/`. The examples use the synthetic
Harbor capture, the briefing question from `eval/current/cases.json`, and the turnstile of
`eval/resolution_cases/arrivals.py` as a real server answered for it
([fixture/capture.py](fixture/capture.py) rewrites or checks `fixture/turnstile.json`).
