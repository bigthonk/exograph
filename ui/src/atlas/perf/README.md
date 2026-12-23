# Atlas performance: benchmark, rendering profile and progressive prototype

Issue 423 asks whether a year of memory makes the app unusable. This directory answers
with measurements of the real server and the real page on seeded roots, and with an
isolated prototype of the changes the measurements point to. Nothing here is part of the
app, of its build or of `npm run check`'s browser suites; the unit tests beside the
modules run with `npm test`.

- [`RESULTS.md`](RESULTS.md) is the report: cold and warm p50 and p95 with the size and
  the revision, 1,000 against 10,000 notes, regressions, visible truncation and
  bottlenecks. It is written from [`results.json`](results.json).
- `bench.mjs` measures. `write-report.mjs` turns its results into the report.
- `progressive/` is the prototype and the read-only rendering profile, on a page of
  their own.

## Running it

```sh
cd ui
npm ci
npm run build
cargo build --manifest-path ../rattle/rust/Cargo.toml --locked --release -p exograph --features ui
node src/atlas/perf/bench.mjs --binary ../rattle/rust/target/release/exograph --out src/atlas/perf/results.json
node src/atlas/perf/write-report.mjs
```

The benchmark needs the Chromium that `npx playwright install chromium` fetches. It
writes its roots under `TMPDIR`, removes them afterwards, and takes about a quarter of
an hour for the two default sizes.

| Option               | Meaning                                                                   |
| -------------------- | ------------------------------------------------------------------------- |
| `--binary <path>`    | The `exograph` to measure, built with `--features ui` (or `EXOGRAPH_BIN`) |
| `--sizes 1000,10000` | Notes in each root                                                        |
| `--with-100k`        | Also a root of 100,000 notes; much slower                                 |
| `--samples 5`        | Cold samples of each timing                                               |
| `--warm 10`          | Warm samples of each timing                                               |
| `--clients 3`        | Persistent pages in the concurrent scenario                               |
| `--write-every 400`  | Milliseconds between the assistant's writes in that scenario              |
| `--only open,link`   | Run only these scenarios                                                  |
| `--out <file>`       | Where the results go (default `target/atlas-perf/results.json`)           |
| `--headed`           | Show the browser                                                          |

`write-report.mjs --baseline <older results.json>` adds what got slower than an older
run; `--check` fails when `RESULTS.md` is not what `results.json` gives.

## What is measured

The root is synthetic and the same for a given size (`seed-plan.ts`): one organisation,
one person and their assistant, four vaults holding 10, 10, 20 and 60 percent of the
notes (the page also lists the assistant's own vault, which is empty), nine top folders
in each, four sourced and dated lines to a note. The files are
written to disk and indexed by `exograph sync`; the server is the real `exograph ui`,
the page is the production build it embeds, and the browser is headless Chromium at
1440 by 900.

- **Cold** is a new server process and a new browser profile. **Warm** is the same
  server and profile, reloaded.
- **p50 and p95** are by nearest rank (`stats.ts`), so each is a sample that was
  measured; with fewer than 20 samples the p95 is the slowest.
- A **frame** counts when the engine planned and painted it. While the camera moves the
  engine may only move its last picture (it keeps one after a frame that took more than
  8 ms to plan and paint, and drops it when the page hands it new inputs); such a frame
  draws nothing new and ends no timing here. The benchmark's page script (`probe` in
  `bench.mjs`) tells the two apart by watching the arrays of the engine's own probe
  (`?perf`) as the engine fills them, and counts the discs a frame painted by counting
  the disc-sized circles put on a path. Which frame ends a timing is decided by
  `frames.ts`, which has its own tests. The script changes nothing the page draws. Its
  cost: a counter for each arc put on a path; two wrapped `push` calls (one of them on
  painted frames only) and one callback in the browser's next frame for each frame of
  the engine; an observer of
  every change of the document's elements, which looks up four selectors each time; a
  listener of clicks and focus; and a larger buffer of resource timings.
- A timing that ends when the map **settles** ends with the first such frame at or after
  the last thing the step brought: an answer of `/api/graph`, or a change of the count of
  notes the page holds. Times are from the navigation, or from the input.
- **First notes painted** ends with the first frame that painted a note's disc. Holding
  notes is not enough: below a zoom of 0.35 the map draws islands only.
- A **scope switch** ends with the first painted frame that drew what the switch handed
  to the map (the engine's probe counts the updates each frame has drawn) and that came
  after the last answer. It is given on two clocks: when the browser's next frame ran
  (the clock is read inside that frame), which the spec's "100 ms to the next paint" is
  held against, and the end of the frame's script. The camera's flight to the vault goes
  on after that frame.
- **A frame of the map while the camera moves** is taken from the frame's start to when
  the browser's next frame ran. That holds the script, the browser's drawing, and
  whatever else the page did between the two frames (its own render when the engine
  reports a new zoom, for one); the benchmark does not tell these apart. Only the
  frames the engine ran while the camera was driven are counted: not its frames at rest
  after each leg, and not the browser's frames in which the map did nothing. The zoom
  is driven from inside the page with a wheel step on every frame, so a slow frame
  delays the next; the drag is driven from outside it, about one step in three frames,
  and the report gives the two apart.
- The **revision** in the report is that of the checkout the benchmark ran from. The
  binary names its version, not its revision, so the report also gives its digest and
  build time, and says whether the page it serves is the build in the checkout's
  `ui/dist`. Neither proves what they were built from: build both from the commit you
  mean to measure.
- A page load has `--samples` cold and `--warm` warm samples. A few measures are taken
  once in a run (a first focus, the first page after a write, when an open page shows a
  write); the report says which.

| Scenario     | What it does                                                                                                                           |
| ------------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| `open`       | Opens `/atlas`: the shell, the vaults as text in the tree, the fit view drawn                                                          |
| `link`       | Opens a link to a note of the largest vault: its panel shown, the map settled, the requests; then a link to a note past the memory cap |
| `switch`     | Focuses the largest vault's row in the tree, then the second largest's, again and again                                                |
| `frames`     | Pans and zooms inside each level of detail: the engine's own frame clock, and each of its frames to the browser's next                 |
| `profile`    | The read-only rendering profile (below)                                                                                                |
| `prototype`  | Opens the prototype on the same vault                                                                                                  |
| `write`      | New notes written by an assistant's persistent MCP session: the write, the listing before and after, the open page, both layouts       |
| `concurrent` | Persistent pages reloading at once, without and with an assistant writing a note to another vault every 400 ms                         |

The scenarios that write run last: for some seconds after a write the server answers
more slowly, which the `write` scenario measures.

## The rendering profile

`progressive/Profile.tsx` (`?profile=<vault>` on the prototype's page) lists one vault
through the typed client and times the production functions on its answers, changing
none of them: the islands (`buildWorld`), the scene (`buildScene`), the tree's rows
(`treeRows`), a frame planned (`planFrame`) and painted (`drawFrame`) at each level of
detail, and the same frame once the browser has drawn it. It does so at half the memory
cap, at the cap, and at up to three times the cap.

## The prototype

`progressive/` is a page of its own, built and served only by the benchmark; the app
does not import it. It draws with the production canvas, frame planner and painter,
untouched, and changes three things around them:

- **Progressive detail** (`loader.ts`). A vault is drawn from the first page of its
  listing, and every folder has its sector and its name before any of its notes has
  arrived. A listing the server ends with `cursor_expired` starts again behind what is
  shown; a vault that keeps changing keeps what it has and says its notes may be out of
  date. The page looks for changes on a timer, with one request while nothing has
  changed and a vault of more than one page is held, and merges what it finds into what
  is shown. After a `429` or `503` every request of the page waits for as long as the
  answer asked, those already queued for their turn too, and the status line says
  until when. A vault whose listing failed is not tried again by the timer: it waits
  for the person, as in production, and a look the person asks for is never dropped.
- **Stable layout** (`stable-layout.ts`). A note's place comes from its own path and its
  folder's capacity, not from its rank, so pages arriving and notes being written move
  no note that is drawn. A reload gives one arrangement for one set of notes.
- **A text view that stays** (`text-rows.ts`, `TextView.tsx`). Vaults, folders and notes
  are a list beside the map from the overview on; it is never replaced by a spinner, it
  holds the row being read where it is while rows arrive above it, and only the rows in
  view are in the document.

To look at it by hand, serve it as the benchmark does:

```sh
node --input-type=module -e "
import { buildPrototype, servePrototype } from './src/atlas/perf/harness.mjs';
const dir = '../target/atlas-perf/prototype';
const served = await servePrototype(dir, await buildPrototype(dir));
served.use('http://127.0.0.1:<the port exograph ui printed>');
console.log(served.origin + '/?vault=<a vault>#token=<the token exograph ui printed>');
"
```

Its limits, which a production change would have to settle:

- A folder that outgrows its capacity (a quarter to three quarters more than its notes)
  is laid out again, and with it the island; a new top folder does the same. Most notes
  drawn then move, in an open page too: the report gives the figure for one such write.
- It keeps the memory cap, so it truncates as production does, and says so.
- Its way to learn that something changed is the oldest cursor it keeps, asked again,
  which costs the server a page. A vault that fits one page leaves no cursor. While a
  larger vault is held, its cursor vouches for the small vaults listed after it was
  issued; one listed before it is listed once more. With no larger vault held, every
  look lists the small vaults again. A revision of each vault in the overview would say
  the same for less.
- What its timer costs under a stream of writes is not measured: the concurrent scenario
  runs the prototype with the timer off. Each look then finds its cursor expired and
  reads the overview and every held vault again.
- A folder gets room for at least eight notes, while the island's ground is sized for
  the vault's notes. A vault of many small top folders (200 notes in 200 folders, say)
  therefore has far more places than its ground was sized for, and its discs are drawn
  closer than their own width. The seeded root, with nine top folders to a vault, shows
  little of this: the places of its most crowded vault (6,000 notes) are 20 px apart
  where the production layout's are 22, still wider than a disc. A test in
  `stable-layout.test.ts` holds the crowded case.
- It has no filters, time scrubber, note panel or tree; its list stands in for the tree.

## What a production change would take

The report's bottleneck section gives the numbers. In the order they matter:

1. **The server's cost for each answer of `/api/graph` grows with the root** (issue 407
   is the backend baseline). The page cannot fix this; it decides how every other number
   here scales.
2. **A write to any readable vault expires every listing in flight**, because the
   cursor's scope is every readable note. A listing that takes longer than the gap
   between two writes cannot finish, whatever the page does. A scope of the listed vault,
   or a cursor that names the last path listed, would let it.
3. **Drawing a vault as its pages arrive needs a layout that does not move notes**, which
   is what `stable-layout.ts` shows. The production layout and the focus view belong to
   issue 372; this prototype changes neither, and a production change should be agreed
   there first.
4. **The open page does not look for changes.** The prototype's refresh shows what that
   needs from the server: a cheap way to ask whether a vault has changed.
5. **The engine's frame probe stops before the browser draws**, so it cannot see the cost
   of titles and edges. Measure frame intervals as `bench.mjs` does.
6. **A link to a note the memory cap leaves out opens nothing and says nothing.** The
   page could list the note's folder, as its filter already can.

## Limits of these numbers

One machine, with other work running on it; the report states the load. The browser
draws in software and the server is on the loopback interface, so drawing is slower and
the network faster than a person's laptop would have them. The root's shape is one of
many a year of memory could have: few large vaults, short notes. It has no code anchors,
no repositories and no superseded lines, so the server's drift checks and the map's
reefs and time scrubber cost nothing here; a root with them will be slower. Compare runs
made on the same machine, and read the ratios between sizes before the absolute figures.

`atlas-perf.mjs` is the older frame measurement against a stand-in server with invented
notes; it also takes screenshots of the Atlas, and is kept for that.
