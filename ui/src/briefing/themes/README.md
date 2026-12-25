# Themes and gaps

What does a project keep coming back to, and where is its evidence thin for what it asks?
`ThemesPanel` shows both over one reading of a project. It calls no server and writes to no
vault. The briefing shows it in the [discovery panel](../discover/README.md).

## Use it

```tsx
import { ThemesPanel, type Checklist } from './themes';

const RELEASE: Checklist[] = [
  {
    name: 'Release',
    items: [
      { id: 'restore', text: 'Restore from a backup tested' },
      { id: 'licences', text: 'Licences of new dependencies checked', sources: 1 },
    ],
  },
];

<ThemesPanel
  loaded={loaded} // from useProject or loadProject (../load.ts), read as this viewer
  viewer={{ actor: session.caller.actor, readable: session.vaults.read }}
  day={today}
  checklists={RELEASE} // optional; keep the array between renders
/>;
```

It needs a router around it, for its links to the Inspector. `findThemes(loaded, { day })`
and `findGaps(loaded, { day, checklists })` give the same findings without React.

The briefing's "Forget what this browser keeps" has to call `forgetChoices(actor)` as well:
what is dismissed and excluded here has a key of its own.

## The questions it answers

- **themes-1.** Which topic came up again on separate days, from separate sources, and in
  which lines?
- **themes-2.** Does a loop that writes the same line every night stay out of it?
- **themes-3.** For each goal, open question and checklist item: is there nothing about it,
  only evidence that no longer holds, or too few sources?
- **themes-4.** After a reading that was cut short, does it say "cannot tell" instead of
  "missing"?

No view answered them before. The tests in this folder ask them over the invented notes of
`testing.ts`.

## Themes

A topic is a word, or two adjacent words. English plurals count as the singular, by their
ending. Function words, numbers and ids are no topics, nor are the names of the people
who wrote lines and the project's own name. It is a theme when it is on **three separate
days, each with a source of its own**:

- Lines that share two thirds of all their words count once, by the earliest of them that has the topic. All
  numbers are one word for this. So copies and templated logs count once.
- A cited source counts once, on the day of its first line about the topic. Copies of one
  day that have the topic each count what they cite. A repeat on a later day counts nothing.
- A person's line without a source counts for its day. One that cites a source that was not
  found counts once for that source.
- What an agent wrote down as a person's own words (`#stated`, with
  `(unsourced - owner fiat, <where>)`) counts once for each `<where>`.
- Everything else one agent wrote without a source that was found counts once, whatever
  the day or session: a loop opens a new session for every run, so a session proves nothing.

The day is the one the line gives for itself, else the day it was written down. A line that
names no day is not counted, and the panel says how many there are. Topics found mostly in
the same lines are shown as one theme.

## Gaps

Evidence is held only against what somebody wrote down as wanted: a `[goal]` line, a
`[question]` line that is still open, or an item of a checklist the caller passes. A line is
about one of these when it has all of its one or two words, at least half of more, or a
pointer to its line.

| Finding          | When                                                                                                               |
| ---------------- | ------------------------------------------------------------------------------------------------------------------ |
| Missing material | No line is about it, and every note was read                                                                       |
| Stale evidence   | No line counts, and at least one that would was replaced or ended, or cites something that changed or is not there |
| Too few sources  | The lines that count have fewer separate sources than needed (2 by default)                                        |
| Cannot tell yet  | No line is about it, and not every note was read to its end                                                        |

A line counts when it is in effect and cites a source that was found or code that has not
changed, or is a person's own statement with the marker for where it was made
(`(unsourced - owner fiat, <where>)`). Without that marker the Review inbox calls the line a
defect too. A hunch never counts, nor does a line that was replaced before it applied. A
line that cites a source and code counts for both. One person is one source, however often
they said it and whoever wrote it down.

## What the browser keeps

Under `exograph.briefing.themes` in `localStorage`, per identity and vault: excluded topics,
dismissed themes with the day something new was last said, and dismissed gaps with their
finding. **Excluded and dismissed topics are words from the notes**, unlike the rest of the
briefing's memory, which is references only. Excluding takes every line with the topic out of the themes and never
quotes it. A dismissed theme comes back when a line of a later day says something of it that no earlier
line had said. A dismissed gap comes back when its finding changes.

## Limits

- It counts words. "Limit" can be a refund limit in one line and a rate limit in the next.
  Two names for one thing are two topics.
- "The limit is 50", "is 80" and "is 100" count once, also when a person said each. They are
  listed under the lines written again and again.
- The function words are English. In another language, a word in more than half of 30 or more
  lines is left out and named. Scripts without spaces between words are not split.
- A person who is only mentioned in a line cannot be told from any other word: exclude the
  name.
- The names of agents are words like any other and can be a topic: exclude the name.
- A line that only points at a question counts for it, but the card of the gap names just
  the words it looked for.
- Only the project's notes are read. What only a source says, and no line cites, is not seen.
- A title and a path name one source when the file name reads like the title. Two sources of
  one name count once.
- "Enough sources" does not say that a question is answered or that the sources agree.
- `day` leaves out later lines, and what they replace holds again. It does not bring back
  what a note said before an edit: for an earlier day, read the notes `as_of` it. In a
  folder, a question replaced by a line of another folder counts as closed from the day that
  line applies, also when it was written later: the reading does not hold that line.
- Everything is worked out in the browser when the reading arrives. On a busy server
  with Node 24, invented projects of 1,500 lines took about 0.3 seconds and of 6,000 lines
  0.5 to 3 seconds: the more topics recur, the longer.

## Check it

```sh
cd ui && npm test -- src/briefing/themes    # a few seconds; no server, no network
```
