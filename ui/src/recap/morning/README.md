# The morning recap

"While you were away", at the top of the Briefing: what the viewer's whole memory gained
since the last recap they marked as seen, how much of it was read, a replay on the map, and
the way from each change to its source (issue 695).

**Evaluation question.** briefing-5 of [`eval/briefing`](../../../../eval/briefing/README.md):
after a night of agent work, does the first page show what changed, by whom, and how much of
it was read?

```tsx
import { MorningRecap, useMorning } from '../recap/morning';

const morning = useMorning();
// The page goes by `morning.session`: its vaults are those the viewer may read now.
<MorningRecap morning={morning} />;
```

It needs the session, the router and `ThemeProvider` above it, as every view has. The hook
and the card are apart so that the page can move between its states without a new reading.

## How it is put together

| File               | What it holds                                                                                                                                                              |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `read.ts`          | One reading: [`../window`](../window/README.md) for what changed, and the titles, lines and places from the same answers, as [`../player`](../player/README.md) takes them |
| `seen.ts`          | The last recap marked as seen, in `localStorage`                                                                                                                           |
| `useMorning.ts`    | The viewer's access as it is now, and the reading that goes with it                                                                                                        |
| `MorningRecap.tsx` | The card                                                                                                                                                                   |
| `slot.ts`          | `DiscoveryCard`, the type of an optional card under the recap. The page shows it when it is asked for: the discovery panel, or `<BriefingPage discovery={Card} />`                        |
| `testing.ts`       | An invented night, for tests only                                                                                                                                          |

- **The map** is the Atlas's own layout of the same listings, with the relations between
  notes. Citations and code anchors are drawn only where they are new.
- **Order.** A line plays at its write. A new note or connection has no recorded time or
  author, and is given none: it plays with the first agent write to its note, or last.
- **Late writes**, indexed after the last recap though made before it, are listed apart.
  They are not in the counts or the replay.

## What moves the start of the next recap

Only "Mark as seen". Opening the page, watching, leaving in the middle of the replay and a
reload change nothing, so no part of a night is lost. The replay itself starts from the
beginning again: how far it had played is not kept.

A reading that is not whole cannot be marked. When a tab with an older recap marks it after
another tab marked a later one, the later one stays.

`exograph.recap:<viewer>` holds the `Visit` of the window reader: the time, the readable
vaults, note paths, the ends and names of links, and the write ids of the last day. No note
text, no title and no token. "Forget the last recap", and the Briefing's own Forget, remove
it. As with the rest of the Briefing's memory, the browser keeps it per origin: two roots
served in turn on one port to the same identity share it, and then notes of the other root
look new when the vault ids are the same.

The entry grows with the memory. A browser gives an origin about 5 million characters.
When it refuses the entry, the mark holds for as long as the page and the card says so.

## Access

The page asks `GET /api/session` again whenever the memory may have changed (a write in the
live stream, the window coming back to the front). A replay starts only once the server has
answered that the access is still the same.

When the readable vaults changed, everything read before leaves the page at once, and it
reads again from the same start. It also leaves when a new reading finds the change itself,
and when the server now names another viewer for this tab. Until such a moment a page that
is left open keeps what it shows, as every view does. A credential that is refused signs the
tab out.

## Try it

```sh
cd ui && npm ci && npm test -- src/recap src/briefing     # no server and no network
npm run e2e -- briefing.e2e.ts                            # a real server and browser
```

The journey is `ui/e2e/briefing.e2e.ts`: an evening's recap is marked as seen, two agents
write through the real server, and the browser's clock moves on by ten hours.
