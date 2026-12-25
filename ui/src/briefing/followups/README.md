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

Run `npm test -- src/briefing/followups` from `ui/`. The examples use the synthetic
Harbor capture and the briefing question from `eval/current/cases.json`.
