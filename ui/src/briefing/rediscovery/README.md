# The daily memory

Is there something of the past worth my time today, also when nobody wrote anything? The
card offers at most one older line of a project a day. It says what the line is, why it
matters today, when it is from and what it cites. On a day without a good one it draws
nothing.

It only reads (`read` and `links` of single lines, `graph` for titles), after the briefing
has read the project. The briefing shows the card in the
[discovery panel](../discover/README.md).

## Use it

```tsx
import { RediscoveryCard, RediscoverySettings } from './rediscovery';

<RediscoveryCard
  api={useApi()}
  viewer={session.caller.actor}
  readable={session.vaults.read}
  loaded={project.loaded}
  error={project.error}
  exclusions={{ folders: ['people'], words: ['salary'] }}
  onOpen={(pick, to) => {}}
  onMapStep={(step) => {}}
/>;
```

`loaded` and `error` are what `useProject` gives, and may be undefined. Pass both: when the
project cannot be read again, `loaded` is still the old reading, and `error` makes the card
ask whether its line may still be shown. `exclusions`, `onOpen` and
`onMapStep` are optional. `example/Example.tsx` is this in full, type-checked and tested.

What the page that mounts it has to do:

- Put `<RediscoverySettings viewer vault />` where it is always reachable. The card shows
  the same settings, but on a day without a memory there is no card.
- Call `forgetRediscovery(viewer)` where the briefing's own Forget is, and name the
  entries `exograph.briefing.rediscovery:…` in section 8.9 of `docs/ui/DESIGN.md`.
- Pass `notesToRead(state, scope, today)` in `loadProject`'s `first`, so that a reading
  with a budget always has the note of the day's line. Without it the line can be missing
  for that reading; another one never takes its place.
- Mount it only on the present. In a view of an earlier day it would compare that day's
  notes with today.

`useRediscovery(input)` is the same without the drawing, and `MapStep.location` is an Atlas
address, for a page that moves the real map instead.

## Which line

`candidates.ts` asks two things of every line that was read.

**Can it be offered?** Only if all of this holds:

- it says something, is `#stated`, and is no question or contradiction;
- it applies today, and no line replaces it, now or from a later day on;
- no contradiction among the notes that were read disputes it, unless it is over or
  replaced today; one that opens on a later day counts already;
- every date it gives is at least 30 days old: when it was said, written down and began to
  apply. An old fact written down this week is news and not a memory;
- a source it cites can be opened, or code it cites is unchanged. If any code it cites has
  changed or is gone, it is left to Stale evidence;
- nothing excludes it.

**Is there a reason to see it today?** The strongest decides, and the card gives up to three:

| Reason                   | Holds when                                                                        |
| ------------------------ | --------------------------------------------------------------------------------- |
| Back from snooze         | the person snoozed it and the week is over                                        |
| On this day              | it was said (else written down) on this day of an earlier year; can be turned off |
| Ends soon                | its own end is at most 14 days ahead                                              |
| Endorsed lately          | a line of the last 14 days endorses it                                            |
| Linked from recent work  | a line of the last 14 days in another note links to its note                      |
| Its source came up again | a line of the last 14 days cites the same source                                  |
| Still in effect          | it is a decision that has applied for 90 days or more                             |

A line without a reason is not offered. Among lines with equal reasons a hash of the day,
the person and the project decides, so every tab and every refresh comes to the same one.

29 February is kept on 29 February in a leap year, and on the 28th in any other, which the
card says. A date that is only a month or a year has no anniversary.

## One a day

The day is the reader's: it changes at their midnight while the page is open, and with
their time zone. Once a line was shown it is the line of that day for that person and
project, whatever is read later, and also after Forget while the page is open. When two
tabs show one in the same moment, both settle on the same of the two. It does not return
for 30 days. If it is dismissed, snoozed, excluded or cannot be shown any more, the rest of
the day stays empty.

Before a line is shown, `check.ts` reads it again with the access the person has at that
moment, together with the recent lines its reasons rest on and the paths of what each
cites. What the card says comes from those answers. The titles are asked for last, and
exclusions are applied to them: with words excluded, a title nobody can tell excludes the
line. That is about six calls for a line with one recent line behind it.

A line that is refused, edited, moved to another line number, replaced or excluded by now
is not shown, nor is one the server gives no answer about. It is looked at again whenever
the page comes back to the front, and when the project is read again or cannot be. During
that second look, what was on the screen stays until the answer is there.

## What the browser keeps

`localStorage`, in entries that begin with `exograph.briefing.rediscovery:` and the
signed-in identity: the line of each of the last 30 days, and what was snoozed, dismissed
or left out. These are vault ids,
note paths, line ids and days. No words of a note, no title and no reason. Dismissals and
exclusions hold for the vault, the line of the day for the project. Lines of older days are
forgotten, for all projects, the next time the card is on a page. A line's id changes
with its words, so an edited line that was dismissed can be offered again.

Every choice is an entry of its own, and a tab writes only the entries it changes. So two
tabs never write over each other's exclusion or opt-out. Undo takes back only the choice
it belongs to, and nothing once that was changed: each entry has a random mark, new each
time it is written. The example page uses an identity
no server gives, and touches nothing the app keeps.

## What it cannot tell

- It chooses from what the briefing read: notes beyond its budget are not considered, and
  a contradiction in a note that was not read is not seen.
- Notes carry no mark for sensitive content. What is sensitive has to be excluded by note,
  folder, category or word. Words are matched as text, in any case and without accents or the
  vowel marks of Arabic, Hebrew and Syriac, in the language they are given in.
- The path of an excluded note can be in the words of another note's line that links to it.
  Only what a line cites is held against the exclusions, not what it mentions.
- Titles come from the server's index. A note renamed a moment ago can still have its old
  one there.
- Recent work is known by the day in a line's stamp. A line without one is no reason.
- An endorsement by a title that two notes share counts for neither. Two lines that cite
  one source, one by its title and one by its path, are not seen to share it.
- Whether a memory was useful is not measured, and the choice does not learn from it.
- The small map places the notes with the Atlas's layout for this vault alone. The Atlas
  may draw them elsewhere, next to other vaults or grouped by folder.

## Check it

```sh
cd ui
npx vitest run src/briefing/rediscovery   # rules, state, the look before showing, the card
npm run dev                               # then open /src/briefing/rediscovery/example/
```

The example takes `?day=2027-02-28` as today. The tests and the example run over
`fixture/lantern.json`, what a real server answered for the invented notes in
`fixture/root`. To see that a server still answers so, from the repository root:

```sh
python3 ui/src/briefing/rediscovery/fixture/capture.py --binary <exograph> --check
```

`eval/rediscovery.md` has the questions this answers, and `example/Example.test.tsx` the
first of them: the briefing alone has nothing to say on a day without changes, and the card
has.
