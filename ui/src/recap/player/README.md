# Recap player

Plays a night's additions to the memory in at most 15 seconds (issue 673): the map as it
was, the changes burst by burst, and the map as it is now, with the same in words below.

**Evaluation question.** What changed overnight, in what order, and by whom, when there
were hundreds of changes? `eval/` asks its questions of the tools, and no tool changes
here, so the question is held by the tests of this folder.

The Briefing shows it: [`../morning`](../morning/README.md) loads the changes of a night
(issue 672) and hands them over (issue 695).

## Use it

```tsx
import { RecapPlayer, type RecapChange, type RecapGraph } from '../recap/player';

const changes: RecapChange[] = [
  {
    kind: 'note',
    id: 'w1',
    at: '2026-12-25T01:10:00Z',
    contributor: 'agent:scout',
    place: { id: 'person/alice/tides.md', x: 120, y: 40, title: 'Tide table' },
  },
  {
    kind: 'edge',
    id: 'e1',
    at: '2026-12-25T01:12:00Z',
    from: { id: 'person/alice/tides.md', x: 120, y: 40, title: 'Tide table' },
    to: null, // a note the viewer may not see
  },
];

<RecapPlayer changes={changes} graph={graph} />;
```

- It needs `ThemeProvider` above it, as every view has: colours and the motion choice come
  from there.
- `graph` is the map around the changes. Today's graph will do: a note or an edge that a
  change adds is kept back until that change plays. An edge is recognised by its id, so
  use one id in both lists. A note is recognised by the id of its place.
- Keep `changes` and `graph` the same arrays between renders (`useMemo`), or the plan is
  worked out again. Playback goes on as long as the changes have the same ids and times.
- `RecapClock` is the clock alone, for another player: `play`, `pause`, `seek`, `restart`
  and `setSpeed`, read with `useSyncExternalStore`.

## What it does

- **Bursts.** Writes less than a minute apart always play together. The rest of the night
  is cut into at most eight bursts, at its longest pauses first. A burst with more changes
  gets more time. A short night plays for less than 15 seconds.
- **Links** are drawn along their curve, and a ring opens where they land. A line or a link
  written before its note was waits for the note, while the words keep it at its own time.
- **The camera** shows the whole recap from the first frame to the last and never moves.
- **Colour** is one ink on one paper, `--fg` on `--surface`.
- **Reduced motion.** It opens on the outcome. Playing, the arrow keys and the buttons go
  from one whole burst to the next, and nothing travels.
- **Keys on the slider.** Left and Right move half a second, Page Up and Page Down a burst,
  Home and End to either end. Nothing plays until it is asked to.
- It reads its props and nothing else. It calls no tool and publishes no live event.

## Limits

- It shows additions. A removal, a rename or a correction is not a kind of change here.
- A `null` place, or one without usable coordinates, means that the change is counted and
  neither drawn nor named. A link needs both of its ends. The counts include such changes,
  so leave out a change whose very existence the viewer may not know of.
- `at` has to be an exact instant, with `Z` or an offset. A day alone gives no time: such
  a change plays with the one before it, and the words say how many there are.
- The order is the caller's. A change that is earlier than the one before it is not moved.
- A frame moves the clock by at most 100 ms, so a hidden tab waits, and a page slower than
  ten frames a second takes longer than 15 seconds.

## Try it

```sh
cd ui && npm ci && npm run dev
```

Open <http://localhost:5173/src/recap/player/demo/index.html>. The demo needs no server. It
has nights of 0, 1, 300 and 1,000 changes, 1,000 in one instant, and missing ends, all
invented (`fixture.ts`).

```sh
cd ui && npm test -- src/recap
```
