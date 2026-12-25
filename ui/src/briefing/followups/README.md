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
outside the digest window. A gap is shown as incomplete. The comparison requires exact
write days and a strictly later stamp. It skips repeated questions and simple variations
in case, whitespace or trailing punctuation. An uncited or inferred answer stays a
candidate. A withdrawn answer is shown for context only.

Inspector links use valid time, opening the original and withdrawn evidence at the
start of their validity when known. Write dates are checked separately here. Source
availability and anchor drift reflect the supplied reading. The API cannot reconstruct
deleted text or past permissions. Callbacks receive only the displayed comparison.
They request review, dismissal or resumption. Any write requires separate confirmation
in the host. This module keeps no note data in storage and makes no requests.

Run `npm test -- src/briefing/followups` from `ui/`. The examples use the synthetic
Harbor capture and the briefing question from `eval/current/cases.json`.
