# A first memory on the Atlas (#752)

A panel over the map while no note is on it. It says how to save the first one and where it
will show, or why this is not an empty memory. Once a note is there, it goes. It calls no
server and writes nothing. No page uses it yet: the integration mounts it.

**Evaluation question.** Starting from a new root, can a person get a first decision of
their own saved, see it arrive on the map, and tell an empty memory from one that is
filtered, refused or out of reach? `eval/welcome.md` (welcome-1) asks how to begin; it does
not ask for the first note or where it went. `onboarding.server.test.jsx` answers this one
on a real server.

## Mount it

Put it in the map's own positioned box, after the canvas. `example/Mount.tsx` is a complete
host, with the real store and canvas. In `AtlasPage` it would be:

```tsx
import { hidesEveryNote, Onboarding } from './onboarding';

<Onboarding
  session={session}
  snapshot={snapshot}
  filteredOut={hidesEveryNote(scene, filters, focusedVault)}
  onCheck={() => void store.load()}
  onClearFilters={() => onFilters(NO_FILTERS)}
  onNow={() => update({ asOf: null })}
  onAdd={() => void navigate('/inspect?compose=new')}
  onFirstMemory={({ vault, note }) => update({ vault, note: note ?? null }, 'replace')}
  returnFocus={vaultButton} // something that is on the page whatever the map shows
/>;
```

What the integration has to settle:

- It takes the place of `NoNotes`, of the "No notes match these filters" box, and of the
  loading box. While it shows a failure, leave out the page's own banner for it.
- `Welcome` still covers a root with nothing in it. Choose one of the two.
- The counts of `GET /api/graph` leave out `sources/`. A root with only imported notes is
  "No notes on the map yet" here, which is true, but `NoNotes` also leads to Search.
- `useFirstRun` asks again by itself while a new local root is being indexed. This panel
  only offers "Check again".
- `stream` is the live stream's status. Today it stays inside `LiveHost`. Without it the
  panel cannot say that live updates have stopped.
- The page must read the map again after a write (`useMemoryRefresh`), as the Atlas does.

## What it says

| State          | When                                                                                      | It offers                         |
| -------------- | ----------------------------------------------------------------------------------------- | --------------------------------- |
| `loading`      | No answer yet, or the index is not ready                                                  | Check again, for the index        |
| `denied`       | The session reads no vault, or the server answered 401, 403 or `not_found`                | Try again, if the server refused  |
| `disconnected` | No answer came                                                                            | Try again                         |
| `failed`       | Any other failure. A busy server's wait is kept                                           | Try again                         |
| `filtered`     | Filters hide every note, or the map shows a past date without one                         | Clear filters, or Back to now     |
| `empty`        | The server answered, at Now, that no readable vault has a note                            | The prompt, the place, a sample   |
| `first-write`  | The live stream delivered a write into a readable vault, and the map does not have it yet | Check again                       |
| `shown`        | A note is on the map                                                                      | Nothing: the panel is not mounted |

- **It never claims a write.** `first-write` needs a live event of a call that succeeded; a
  replay, a refusal or a read is none. The ring in the small map is open and dashed. Only the
  Atlas draws a note, once the server lists it.
- **It names nothing out of reach.** It gives no count of notes in any state. A refusal says that
  it does not show whether there are notes. A write into a vault the session does not read
  is ignored.
- **The place** is the first of the session's `vaults.write`, where a write goes that names no
  vault (contract 7.3). Someone who can write nowhere gets no steps.
- **The sample** is a link to `/atlas/fixture/map`, the invented decision the app already
  has. It reads and writes no vault.
- **After the first note** the steps do not come back while the page is open, even if the map
  is emptied again.
- **Focus** moves only if it was in the panel when that changed: to the next panel, or to
  `returnFocus`. With reduced motion the ring is still.

## Check it

```sh
cd ui && npm ci
npx vitest run src/atlas/onboarding
npm run dev   # then open http://localhost:5173/src/atlas/onboarding/example/index.html
```

The page needs no server. Its buttons open each state, and "An assistant saves a note" goes
from empty to saved to the map in about 6 seconds.

With the portable rewrite, from the repository's root:

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml --package exograph --bin exograph \
  --target-dir target/portable
cd ui && EXOGRAPH_BIN="$PWD/../target/portable/debug/exograph" \
  npx vitest run src/atlas/onboarding/onboarding.server.test.jsx
```

It makes roots in a temporary directory, lets an agent write over stdio, and checks the file
on disk, the panel's states in order and the note on the map. In a second root another
person's notes must leave no sign. Without `EXOGRAPH_BIN` it is skipped.

`testing.ts` holds the answers that server gave for `exograph init --name alice --no-clients`,
before and after one `note_append`.

## Limits

- The prompt has not been tried on a real assistant: that would be a paid run. It names
  Exograph because an assistant asked only to "remember" may use its own memory
  (`README.md`, "Your first prompt").
- The panel cannot see which assistants are connected. It links to Setup.
- A write is seen only while the page is open. A note saved before that is found on the map
  and is not announced as the first.
- If two vaults get their first note at once and no write was seen, `onFirstMemory` is not
  called.
