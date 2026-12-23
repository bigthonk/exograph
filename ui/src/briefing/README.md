# Briefing

What needs my attention since my last visit? For one project (a vault, or one folder of
it) the page lists:

- **Changes**: decisions and replacements that were written down, or started or stopped
  applying, since the last visit. Each says which: written down late, new, in effect from
  today, or starting later.
- **Unreviewed inferences**: `#inferred` and `#hunch` lines nobody endorsed or replaced.
- **Open questions**: `[question]` and `[contradiction]` lines that no line has replaced.
- **Stale evidence**: lines whose code anchor drifted, or whose cited source is missing.

Above them are the pins, where the person left off, and a Coverage box that says how much
was read. The evaluation is `eval/briefing/README.md`.

It only reads: `GET /api/graph`, `read` and `GET /api/review`. Endorsing or correcting an
item is done where the item leads, in the Inspector or the Review inbox.

## For the shell (#387)

The view is exported and not registered: `src/app/` belongs to the shell. To register it,
in `src/app/features.ts`:

```ts
import { briefing } from '../briefing';

export const FEATURES: readonly Feature[] = [
  briefing,
  atlas,
  search,
  inspector,
  activity,
  review,
  status,
  setup,
];
```

and, to make it Home, `export const HOME = briefing.path;`. Nothing else is needed: the
chord is `g b` (unused today), the palette command is `briefing.open`, and with no query
the page opens the project it showed last, or asks which. `home.test.tsx` runs the whole
app with exactly these two changes.

A link to a briefing is `briefingHref(scope, since)` from `scope.ts`:
`/briefing?vault=<id>&folder=<path>&since=<YYYY-MM-DD>`.

## Two times, kept apart

`time.ts` decides what a line is to a window of days from two of its three dates:
`written` (the stamp: when it was recorded) and `valid` (when it applies). Write time
decides first, so a line written in the window that started to apply before it is "added
late" and never "new". A line with no stamp, whose effective range does not touch the
window either, is not guessed at: it is counted under "cannot be placed in time".

## What it reads, and what it leaves out

`load.ts` lists the project's notes, reads them whole, and reads the two review queues. It
does not use `search` with `since`: that selects by the date a line gives for itself and
would miss the late correction. Reading has budgets (60 notes, pinned and decision-bearing
ones first; 2,000 listed notes; 2,000 lines of a note; 1,000 items of a queue). Whatever a
budget, a failed call or a shortened answer left out becomes a `Gap`. A gap marks the
groups it can shorten as incomplete, the Coverage box lists it, and "Read every note"
lifts the note budget. A group that may be short never says it is empty.

`gaps.ts` also holds what no reading can tell with the API as it is (`LIMITS`): write time
is a day and nothing selects by it; a deleted line leaves no trace; the review queue has no
project filter; an edited source is not detected; nothing but a folder marks a project.

## What the browser keeps

There is no server route for per-person state, so `memory.ts` keeps it in `localStorage`
under `exograph.briefing`, per signed-in identity: the day of the last visit to each
project, the last project shown, pins, seen marks and the last item opened. These are
references only (vault ids, note paths, line ids, days). No text of a note and no token
is stored, and "Forget what this browser keeps" removes it. It does not follow the person
to another browser. A line's id changes when its words change, so a pin or a seen mark on
an edited line lapses, and the page says so for a pin.

The visit day moves on only after a complete reading with no `since` in the address, so a
partial briefing is offered again in full.

## Files

| File                                               | What it holds                                  |
| -------------------------------------------------- | ---------------------------------------------- |
| `index.ts`                                         | The `Feature`                                  |
| `BriefingPage.tsx`, `ItemCard.tsx`, `Coverage.tsx` | The page                                       |
| `scope.ts`, `links.ts`                             | The project, its address, and the links onward |
| `time.ts`                                          | Write time against effective time              |
| `load.ts`, `useProject.ts`                         | Reading a project, with budgets and gaps       |
| `digest.ts`                                        | The four groups, pins and the unplaced lines   |
| `memory.ts`                                        | What the browser keeps                         |
| `gaps.ts`                                          | The words for gaps and limits                  |
| `testing.ts`, `fixture/harbor.json`                | The captured server answers, for tests only    |
