# Discovery

Is there something older that bears on what we just wrote down? The panel joins five parts
of the briefing: links between far notes (`../bridges`), the journey over their evidence
(`../../atlas/discovery`), the daily memory (`../rediscovery`), open questions with a later
line (`../followups`), and themes and gaps (`../themes`). It shows at most one older line a
day. The rest stands behind a button and is worked out when a person opens it.

It only reads: `session`, `graph`, `links` and `read`, as the person who is signed in. Nothing it
suggests is saved in a vault. The briefing
mounts it behind a button (`../DailyDiscovery.tsx`).

## Use it

```tsx
import { DiscoverPanel } from './discover';

<DiscoverPanel
  api={useApi()}
  viewer={session.caller.actor}
  readable={session.vaults.read}
  loaded={project.loaded}
  error={project.error}
  cutoff={asOf}
  exclusions={{ folders: ['people'], words: ['salary'] }}
/>;
```

`example/Example.tsx` is this in full, type-checked and tested.

- `loaded` and `error` are what `useProject` gives. Pass both. When the project cannot be
  read again, `loaded` is the old reading and `error` makes the panel look again at what it
  shows. With a 401, 403 or 404 it shows nothing. The panel also asks the server for the
  session itself when it opens, when the page comes back to the front, and when `loaded` or
  `error` changes, or a call is refused. If the vault is not in it, or it is refused, the
  panel shows nothing until a later answer has the vault again. From a refused call, also one
  of the reading itself, until the session has answered nothing of the panel can be seen, and
  no part of it goes on: no line is spent on a day unseen.
- `cutoff` is the day of a view of an earlier day. Leave it out for the present. A later day
  counts as today, and text that is no day draws nothing.
- `exclusions` is what must never be offered or quoted, besides what the person left out.
- `checklists` goes to Themes and gaps. Keep the array between renders.
- `onReview(connection)` is called when a person asks to act on a connection. Without it
  the recent line opens in the Inspector. The panel never writes the link itself.

What the page that mounts it has to do:

- Call `forgetDiscoveries(viewer)` where the briefing's own Forget is, and name the entries
  `exograph.briefing.rediscovery:…` and those of `../themes` in section 8.9 of
  `docs/ui/DESIGN.md`. The panel has no storage of its own.
- Pass `notesToRead(state, scope, today)` of `../rediscovery` in `loadProject`'s `first`, as
  that README says.
- Mount the panel once. It has the daily memory and Themes and gaps in it.

## The one line of a day

The panel looks for a connection first, and the daily memory takes its turn when there is
none. Both use the store of the daily memory, so they share the line of the day, the 30 days
a line rests, Snooze, Dismiss, what was left out, and the switch that turns both off. The
line stays the same after a refresh and in every tab. If it is dismissed, snoozed or left
out, nothing takes its place that day.

A connection is a line written in the last 14 days and an older one of another note, with a
route between them that the notes hold: both lines cite the same source, or the recent line
names a note that leads on to the older one. `connection.ts` offers it only if all of this
holds:

- both lines are stated, in effect, not replaced, not disputed and not left out. The older
  one meets the daily memory's rules for an old line;
- `rankBridges` gives the route at least 4 points. A source with more than three neighbours
  is no route at all, and a chain through a note that leads to a third one falls short.
  Shared words alone are never enough;
- the notes have no direct link, and the lines do not say the same thing;
- the vault's list and the note's links came whole. Otherwise nobody can say that there is no
  direct link;
- each link is held by a line that holds itself: the older line cites the source, and not
  only another line of its note;
- where the first link of a chain names a line of the note between, that very line leads on;
- just before it is shown, the lines and all links of the three notes are read again. The
  lines are still there and still meet the rules, no contradiction points at them, the route
  is still there, and no direct link has come. A line found to be disputed is not offered as
  the daily memory either, nor is a copy of it, and also when the rest of a list of links
  could not be had.

If a call fails or is refused, there is no connection. The panel looks again when the page
comes back to the front, when the project is read again and when it cannot be. Until that
answer is there, what was on the screen stays, unless a choice or the access rules it out.

## Behind the button

**Follow-ups** pairs an open question with a later line only when that line replaces the
question or names it by its id (`[[Fog#^f9931cc35f96]]`). Neither proves an answer, so it is
called a possible one. A line that copies of a note repeat counts once, by a copy that still
holds if there is one. If an open
contradiction disputes that line, both are shown as a conflict. A dispute that is over is
history and hides nothing. Review opens the question in the Inspector. Resume opens the form
for a line that replaces it, and the person writes and saves that line. In a view of an
earlier day it opens the Inspector. A dismissed question comes back when another line speaks
to it, and not when one is gone or a note with the same line is added.

**Themes and gaps** is the part of `../themes`. It can list the same question for another
reason: how many separate sources speak to it.

What a person left out in one part counts in all of them: notes, folders, and the topics
excluded in Themes and gaps. A line that cites an excluded source is left out with it. A
citation can give a title, so the panel asks the server which file that is, and leaves the
line out where the server cannot say. Lines that were left out are not counted, and the panel
says so and calls nothing "missing".

## A view of an earlier day

With a `cutoff`, the graph is asked for as of that day and lines written later are left out.
There is no daily memory, and nothing becomes the line of today. Notes are read as they are
now: a line that was edited or deleted since cannot be shown as it was, and one that was
replaced or disputed since is not offered.

## What it cannot tell

- In a view of an earlier day, a link from a line without a known day counts as a link of that
  day. It can make a shared source look too popular and so hide a good connection. It never
  adds one, and shows nothing from after that day.
- It chooses from what the briefing read. A contradiction in a note that was not read is not
  seen.
- A contradiction written since the reading is seen in the links the search for a connection
  goes through. On a day without a recent line there is no such search, and the daily memory
  knows only the disputes the briefing read.
- Two notes of one title are told apart by the project's list of notes and the vault's. While
  the vault's is not there, one outside the project is not known.
- The words of a line that is shown can link to a note that was left out, and name it. What a
  line cites is held against the exclusions, not what it mentions, as in the daily memory.
- Links are followed within one vault. In one of more than 2000 notes, or with too many links
  for `../bridges`, no connection is looked for.
- It starts from the five notes with the newest lines, and looks again at three pairs at most.
- Whether the older line applies is the person's to say. The card says so.
- The small map places the notes of this vault alone. The Atlas may draw them elsewhere.

## Check it

```sh
cd ui
npx vitest run src/briefing/discover   # the search, the follow-ups, the panel
npm run dev                            # then open /src/briefing/discover/example/
```

The example takes `?cutoff=2026-12-07`, `?quiet` (no connection, so the daily memory) and
`?exclude=quays`. Tests and example run over `fixture/tern.json`, what a real server answered
for the invented notes in `fixture/root`. To see that a server still answers so, from the
repository root:

```sh
python3 ui/src/briefing/discover/fixture/capture.py --binary <exograph> --check
```

`eval/discover.md` has the questions this answers.
