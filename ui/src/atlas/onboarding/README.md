# A first memory on the Atlas (#752)

A panel over the map while no note is on it. It says how to save the first one and where it
will show, or why this is not an empty memory. Once a note is there, it goes. It calls no
server and writes nothing. `../AtlasPage.tsx` mounts it (#766).

**Evaluation question.** Starting from a new root, can a person get a first decision of
their own saved, see it arrive on the map, and tell an empty memory from one that is
filtered, refused or out of reach? It is welcome-2 of `eval/welcome.md`; welcome-1 asks how to
begin. `onboarding.server.test.jsx` and `../../../e2e/first-five-minutes/` answer it on a real
server.

## Where it is mounted

In `AtlasPage`, in the map's own positioned box, after the canvas. `example/Mount.tsx` is a
smaller host, with the real store and canvas.

- **`Welcome` comes first** on a memory with nothing in it. **Open Atlas** leads to this panel.
  A link with a vault, Live or a date in it goes to the panel at once.
- **The steps are for a new memory alone**: the server has counted no note, source or
  unreadable file (`noteless` in `code/repositories.ts`). With any of those, or while the count
  is not known, the smaller box `NoNotes` stays, which leads to Search and leaves the
  repositories in reach. It also takes over when something is counted that stays off the map
  for 3 seconds, such as an imported source, unless the write of a first note was seen.
- **With repositories** (`exograph init --repo .`, #809) there is no `Welcome`, and the panel is
  there at once (`besideMap`). From 1,100 px on it stands beside the map, which is fitted to the
  room that is left, so that the code can be explored from it. In a narrower window it lies at
  the foot of the map, and the list of repositories stays in reach.
- **The bars around the map give it their room** until the first note is on the map: the
  toolbar, the search field, the vault bar, the dates and the line under the heading, which
  have nothing to act on yet. So **Copy prompt** and the prompt are in sight without scrolling
  from 1280×650 up and on phones from 360×640 (#810). The vaults, the repositories and the
  filters stay in reach. A bar that has had the focus stays, unless the welcome page took
  its place. They also stay with Live firing on, which is turned off there, under a filter, on a past
  date and with a link to a note. Open code and any other memory have them as ever.
- **Filters** have this panel on every memory, without the steps, and also when the map is
  empty anyway. A **past date** has it on a new memory.
- **A live write** is a first note only in a memory that was seen as new. In any other the
  panel never tells of one, nor is it selected.
- **A failure** with no note on the map is told here and not in the page's banner. The banner
  stays for an index that cannot answer yet, which has the server's own words, and while code
  is open over the map, where this panel is out of sight.
- **The first note** is selected once it is drawn, if the live stream told of its write, unless
  the person has gone to something else meanwhile, also when they came back, or their filters hide it. Below 768 px it is
  not, because its panel would cover the map.
- **The map can have the note before its event**, when it is read in between: on **Check again**,
  or as the person comes back to the window. On a real server the event is some 30 ms behind the
  note. The panel then goes without `first-write`, since nothing is waited for, and says which
  vault the note is in. If the event comes within 20 seconds, and it is of the only note on the map,
  that note is named and selected as above (#854). A count does not say which note it counted: one
  that is replaced in the same vault before it was ever listed, with no event of its own, cannot be
  told from the one listed.
- **The focus** goes to the page's heading when the panel goes with the focus in it.
- **Not passed**: `stream`, the live stream's status, which stays inside `LiveHost`. So the
  panel cannot say that live updates have stopped.

`../first-memory.test.tsx` checks this on the page, and
[`e2e/first-five-minutes/`](../../../e2e/first-five-minutes/README.md) in a browser on a real
server.

## What it says

| State          | When                                                                                      | It offers                         |
| -------------- | ----------------------------------------------------------------------------------------- | --------------------------------- |
| `loading`      | No answer yet, or the index is not ready                                                  | Check again, for the index        |
| `denied`       | The session reads no vault, or the server answered 401, 403 or `not_found`                | Try again, if the server refused  |
| `disconnected` | No answer came                                                                            | Try again                         |
| `failed`       | Any other failure. A busy server's wait is kept                                           | Try again                         |
| `filtered`     | Filters hide every note or are on over an empty map, or a past date has none              | Clear filters, or Back to now     |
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
- **The steps are numbered "1 of 3"** and so on, and what does not fit fades out at the
  panel's lower edge, so a low window does not look complete. The fade lies over the padding
  at the end, and `scroll-padding` keeps a control that gets the focus out of it.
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
- A write made while the live stream is still opening is history to it, and brings no event. The
  note is told of by its vault alone.
