# Atlas benchmark results

Written by `write-report.mjs` from `results.json`; `README.md` says what each number means and how to run it again. Times are in milliseconds, as p50 / p95 unless a column says otherwise. With fewer than 20 samples the p95 is the slowest sample.

- Revision of the checkout the benchmark ran from: `4d78bd745060e51287ceb4e95d0190e0015c351b`
- Server: `exograph 0.1.0`, the binary the run was given (sha256 `bbd5b44207f09720`, built 2026-12-23T08:55:41.708Z); it serves this checkout's build of the UI. The binary does not name the revision it was built from.
- Browser: Chromium 161.0.8219.4 (headless), 1440x900
- Machine: AMD EPYC 9R14, 64 cores, 246 GB memory, linux 7.0.0 x64
- Load average when the run began: 10.5, 29.9, 41.7. Other work on the machine slows every number here.
- Run: 2026-12-23T09:05:53.190Z. A page load is timed on 5 cold samples (a new server process and a new browser profile each) and 10 warm samples (the same server and profile, reloaded). Other measures say how many samples they have; a figure that stands alone was measured once.
- Roots: 1,000 notes, 10,000 notes. The opt-in root of 100,000 notes (`--with-100k`) was not part of this run
- The page keeps at most 2,000 notes in memory (`MEMORY_CAP`)

## Regressions

The spec's budgets are stated for 1,000 notes; larger roots are held to the same figures here, because the page holds at most 2,000 notes whatever the root's size. A measure counts as grown when its p95 is more than 2 times, and 100 ms over, the smallest root's.

### Over a budget of the design spec (section 12)

- 1,000 notes. Browser frame interval while moving (0.70 to 1.20: titles and edges): p95 50 ms, over the budget of 17 ms.
- 1,000 notes. Browser frame interval while moving (above 1.20: glyphs): p95 50 ms, over the budget of 17 ms.
- 10,000 notes. A note's link, opened cold, until its panel shows: p95 3,125 ms, over the budget of 3,000 ms.
- 10,000 notes. Browser frame interval while moving (0.35 to 0.70: discs): p95 67 ms, over the budget of 17 ms.
- 10,000 notes. Browser frame interval while moving (0.70 to 1.20: titles and edges): p95 33 ms, over the budget of 17 ms.

### Slower on a larger root than on the smallest

- 10,000 notes. note link opened cold: note panel shown: p95 3,125 ms, 5.8 times the 541 ms at 1,000 notes.
- 10,000 notes. note link opened warm: note panel shown: p95 3,186 ms, 6.2 times the 514 ms at 1,000 notes.
- 10,000 notes. first focus of the largest vault (measured once): 2,447 ms, 21.7 times the 113 ms at 1,000 notes.
- 10,000 notes. one page of a listing: p95 242 ms, 7.2 times the 34 ms at 1,000 notes.
- 10,000 notes. the overview: p95 249 ms, 7.2 times the 35 ms at 1,000 notes.
- 10,000 notes. a vault listed up to the cap: p95 2,670 ms, 19.9 times the 134 ms at 1,000 notes.
- 10,000 notes. first page of a listing after a write (measured once): 632 ms, 9.8 times the 64 ms at 1,000 notes.
- 10,000 notes. note link reloaded by persistent pages: p95 3,374 ms, 6.2 times the 543 ms at 1,000 notes.
- 10,000 notes. prototype opened cold: first notes drawn: p95 708 ms, 5.7 times the 125 ms at 1,000 notes.
- 10,000 notes. prototype opened cold: all notes drawn: p95 3,621 ms, 18.9 times the 192 ms at 1,000 notes.

No older run was given to compare with (`write-report.mjs --baseline <results.json>`): this is the first.

## Visible truncation

What the page leaves out or leaves old, and what it says about it.

- 1,000 notes, a note's link open: the page holds 900 of 1,000 notes. It says: "900 of 1,000 notes loaded"
- 1,000 notes, one new write: 4.8 seconds later the open page still read "team/platform, 600 notes"; after a reload it read "team/platform, 601 notes". The page does not look for changes.
- 10,000 notes, a note's link open: the page holds 2,000 of 10,000 notes, and 6 folders of the focused vault are named in the tree as not loaded. It says: "2,000 of 10,000 notes loaded" "team/platform has 6,000 notes; 2,000 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search." "8,000 notes are not drawn, to keep the map fast. Focus a vault to draw its notes."
- 10,000 notes: a link to `services/note-000001.md`, past the first 2,000 notes of its vault by path, opened no note panel. The page held 2,000 notes and the note was not among them; nothing on the page says the link's note is missing.
- 10,000 notes, after switching scope to a second vault with the first still in view: "team/payments has 2,000 notes; 0 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search."
- 10,000 notes, one new write: 7.4 seconds later the open page still read "team/platform, 6,000 notes"; after a reload it read "team/platform, 6,001 notes". The page does not look for changes.
- 10,000 notes, pages reloading while an assistant writes every 400 ms: 15 of 15 loads ended without the vault's listing (200 notes held; The server refused this an indexed head moved since this cursor was issued; make the call again without cursor cursor_expired Try again).
- 10,000 notes, the prototype under the same stream of writes: 5 of 5 loads stopped listing after starting again 8 times and kept the 200 notes they had, marked as possibly out of date.
- 10,000 notes, the prototype on the same vault says: "team/platform: 2,000 of 6,000 notes shown. The map keeps at most 2,000 notes; the folders not loaded are named in the list."

## Bottlenecks

Where the time goes, from the tables below.

- **Every answer of `/api/graph` costs the server time in proportion to the whole root, not to what it returns.** A page of at most 200 notes, and the overview, which returns no notes: 30 ms a page and 25 ms for the overview at 1,000 notes; 239 ms a page and 233 ms for the overview at 10,000 notes (p50). The overview checks no cursor and costs as much as a page, so the cost is in what every answer does before it is made, not in paging: `answer` in `rattle/rust/crates/exo_tools/src/graph.rs` brings the notes up to date with the files, takes a snapshot of the index and builds the reader's gate, whatever is asked. This benchmark does not profile the server, so it cannot say which of those it is; issue 407 is the backend baseline.
- **Opening a note's link is waiting for those answers,** the overview and then the vault's pages one after another, until the panel shows: 110 of 533 ms (21%) over 4 requests at 1,000 notes; 2,573 of 3,078 ms (84%) over 11 requests at 10,000 notes (p50, cold; only the requests answered before the panel showed).
- **The production map draws a vault only when its whole listing has arrived,** because its layout would move every note with each page. The prototype draws the first page's notes when they arrive. From the vaults being named as text to the first frame that drew notes of the vault, on the engine's clock in both pages: 37 ms against 104 ms at 1,000 notes; 281 ms against 2,398 ms at 10,000 notes (p50, cold; prototype first). The two pages are not compared from the navigation, because the prototype has no app shell to load.
- **A write slows the next readers for a while:** at 1,000 notes the first page after a write took 64 ms against 30 ms before, and answers were as quick as before 4,515 ms after the write; at 10,000 notes the first page after a write took 632 ms against 239 ms before, and answers were as quick as before 4,234 ms after the write.
- **Any write to any readable vault expires every listing in flight.** With an assistant writing to `person/ada`, a vault the pages were not listing: at 1,000 notes 7 complete, 8 restarted of 15 loads (without the writer: 15 complete); at 10,000 notes 15 failed of 15 loads (without the writer: 15 complete). The page lists again once and then gives up. A listing that takes longer than the time between two writes cannot finish, in production or in the prototype: the cursor's scope is every readable note.
- **The production layout places notes by rank,** so a note that sorts early moves the notes after it: at 1,000 notes one new note moved 104 of 600 drawn notes in the production layout (0 of 602 in the open prototype page, 5 in the prototype's layout after a reload), and drawing page by page would have moved 399 of 600 (prototype: 0); at 10,000 notes one new note moved 864 of 1,999 drawn notes in the production layout (0 of 1,999 in the open prototype page, 2 in the prototype's layout after a reload), and drawing page by page would have moved 1,793 of 2,000 (prototype: 0).
- **The engine's frame clock stops before the browser draws.** One frame with titles and edges, the camera on the middle of the island: with 600 of 600 held notes in view on a 1,000-note root, 1.3 ms on the engine's clock and 63 ms once the browser has drawn it; with 1,632 of 2,000 held notes in view on a 10,000-note root, 2.7 ms on the engine's clock and 202 ms once the browser has drawn it. The frame probe (`?perf`) therefore reads far under what such a frame costs; the intervals between the browser's own frames, in the frame table, hold the drawing too. This browser draws in software, so a machine with a GPU will draw faster.

## Seeded roots

Synthetic, the same for a given size (`seed-plan.ts`): four vaults, nine top folders in the largest, four lines to a note, every line sourced.

| Notes  | Lines  | Largest vault        | Files  | Vault bytes | Index bytes | Files written | Indexed (`sync`) |
| ------ | ------ | -------------------- | ------ | ----------- | ----------- | ------------- | ---------------- |
| 1,000  | 4,000  | team/platform, 600   | 1,048  | 565 KiB     | 605 KiB     | 31 ms         | 76 ms            |
| 10,000 | 40,000 | team/platform, 6,000 | 10,048 | 5.5 MiB     | 5.8 MiB     | 214 ms        | 675 ms           |

## Opening the Atlas

The fit view: every vault as an island, no notes asked for.

| Notes  | State | Shell painted | Vaults listed as text | Map drawn |
| ------ | ----- | ------------- | --------------------- | --------- |
| 1,000  | cold  | 382 / 383     | 420 / 422             | 413 / 415 |
| 1,000  | warm  | 345 / 346     | 380 / 382             | 375 / 377 |
| 10,000 | cold  | 382 / 387     | 625 / 625             | 619 / 619 |
| 10,000 | warm  | 344 / 350     | 580 / 586             | 576 / 582 |

A link to a note (`/atlas?vault=…&note=…`): the vault's notes are listed, the map flies to the note, its panel opens. With the note framed the map then lists the other vaults in view, until it settles; the requests and bytes are those of the whole load, as the median of the samples with their range when they differ.

| Notes  | State | Vaults listed as text | Note panel shown | Of that, waiting for `/api/graph` (requests) | Map settled   | Requests in all | Transferred in all           | Notes held |
| ------ | ----- | --------------------- | ---------------- | -------------------------------------------- | ------------- | --------------- | ---------------------------- | ---------- |
| 1,000  | cold  | 415 / 418             | 533 / 541        | 110 / 114 (4)                                | 724 / 730     | 7               | 1.0 MiB                      | 900        |
| 1,000  | warm  | 396 / 413             | 494 / 514        | 108 / 112 (4)                                | 667 / 685     | 7 (7 to 8)      | 1.0 MiB (1.0 MiB to 1.1 MiB) | 900        |
| 10,000 | cold  | 622 / 631             | 3,078 / 3,125    | 2,573 / 2,604 (11)                           | 3,019 / 3,060 | 11              | 2.3 MiB                      | 2,000      |
| 10,000 | warm  | 672 / 688             | 3,129 / 3,186    | 2,608 / 2,643 (11)                           | 3,076 / 3,137 | 11              | 2.3 MiB                      | 2,000      |

## Repeated scope switches

From the fit view, the largest vault's row in the tree is focused, then the second largest's, and so on in turn. A switch is timed from the input to the end of the first frame that drew the new focus and came after the last answer; the camera's flight to the vault goes on after that frame and is not timed. A first focus lists the vault and is measured once. A repeated switch asks for nothing, so it is the cost of one update of the map; where the cap left a vault no room, the switch to it shows its island and no notes.

| Notes  | First focus, largest vault | First focus, second vault | Repeated switch | Switches | Most requests in a repeat | Notes held by the page |
| ------ | -------------------------- | ------------------------- | --------------- | -------- | ------------------------- | ---------------------- |
| 1,000  | 113 (3 requests)           | 61 (1 request)            | 1.5 / 1.6       | 20       | 0                         | 800                    |
| 10,000 | 2,447 (10 requests)        | 264 (1 request)           | 1.8 / 16        | 20       | 0                         | 2,000                  |

What the page said after the switches, in the tree and in its notices:

- 1,000 notes, the row of `team/platform`: "team/platform, 600 notes"
- 1,000 notes, the row of `team/payments`: "team/payments, 200 notes"
- 10,000 notes, the row of `team/platform`: "team/platform, 6,000 notes"
- 10,000 notes, the row of `team/payments`: "team/payments, 2,000 notes"
- 10,000 notes, a notice: "team/platform has 6,000 notes; 2,000 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search."
- 10,000 notes, a notice: "team/payments has 2,000 notes; 0 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search."
- 10,000 notes, a notice: "8,000 notes are not drawn, to keep the map fast. Focus a vault to draw its notes."

## Frames while the camera moves

Dragging and wheel-zooming at each level of detail. The engine's clock is the production probe (`?perf`): the time the frame's script took. The interval is the time between two of the browser's own frames while the camera was driven, which also holds the drawing; the budget is 16.7 ms. Each level is reached by wheel steps from where the link left the camera, so its zoom is not the same on every root; the column says what it was.

| Notes  | Level                          | Zoom | Notes held | Engine's clock | Frame interval | Longest |
| ------ | ------------------------------ | ---- | ---------- | -------------- | -------------- | ------- |
| 1,000  | fit view, below 0.35: islands  | 0.16 | 1,000      | 0.1 / 0.2      | 17 / 17        | 17      |
| 1,000  | 0.35 to 0.70: discs            | 0.50 | 1,000      | 0.7 / 1.1      | 17 / 17        | 50      |
| 1,000  | 0.70 to 1.20: titles and edges | 0.97 | 1,000      | 1.2 / 1.4      | 17 / 50        | 67      |
| 1,000  | above 1.20: glyphs             | 1.52 | 1,000      | 1.1 / 1.2      | 17 / 50        | 50      |
| 10,000 | fit view, below 0.35: islands  | 0.15 | 2,000      | 0.1 / 0.2      | 17 / 17        | 33      |
| 10,000 | 0.35 to 0.70: discs            | 0.57 | 2,000      | 2.0 / 2.7      | 17 / 67        | 117     |
| 10,000 | 0.70 to 1.20: titles and edges | 1.12 | 2,000      | 2.1 / 3.0      | 17 / 33        | 117     |
| 10,000 | above 1.20: glyphs             | 1.75 | 2,000      | 2.2 / 3.0      | 17 / 17        | 100     |

## One new write

An assistant's persistent MCP session appends one new note to the largest vault while a page is open on it. The write column has two samples (two notes); the listing columns have 5 listings from the benchmark's own process; the other columns were measured once. The prototype's columns are read from its open page: when the map held the new note, and how far the notes it had already drawn moved.

| Notes  | The write | One page of the listing, before | The vault listed up to the cap, before | First page after the write | As quick as before again after | Open page shows the write unasked | Reload until the note panel | Prototype shows it after (2 s poll) | Prototype: notes moved in the open page |
| ------ | --------- | ------------------------------- | -------------------------------------- | -------------------------- | ------------------------------ | --------------------------------- | --------------------------- | ----------------------------------- | --------------------------------------- |
| 1,000  | 7.9 / 8.4 | 30 / 34                         | 118 / 134 (3 pages)                    | 64                         | 4,515 ms                       | no                                | 541                         | 1,427 ms                            | 0 of 602 (p95 0.0, most 0.0 px)         |
| 10,000 | 76 / 77   | 239 / 242                       | 2,625 / 2,670 (10 pages)               | 632                        | 4,234 ms                       | no                                | 3,288                       | 6,549 ms                            | 0 of 1,999 (p95 0.0, most 0.0 px)       |

Where the notes that were drawn before the write are once it is drawn: how many moved more than half a pixel, and how far. These two columns are computed from the server's listings before and after the write with each page's own layout code, not read from a page: the production page shows a write only after a reload, and a reloaded prototype starts with no memory of where its notes were.

| Notes  | The new note              | Production layout, after a reload       | Prototype layout, after a reload    |
| ------ | ------------------------- | --------------------------------------- | ----------------------------------- |
| 1,000  | sorts first in its folder | 104 of 600 (p95 215, most 387 px)       | 5 of 600 (p95 0.0, most 224 px)     |
| 1,000  | sorts last in the vault   | 0 of 601 (p95 0.1, most 0.1 px)         | 0 of 601 (p95 0.0, most 0.0 px)     |
| 10,000 | sorts first in its folder | 864 of 1,999 (p95 1,088, most 1,181 px) | 2 of 1,999 (p95 0.0, most 41 px)    |
| 10,000 | sorts last in the vault   | not drawn: the note is past the cap     | not drawn: the note is past the cap |

What drawing the listing page by page does to notes already drawn, in each layout, from the listing's own pages (the production page does not draw page by page; this is why).

| Notes  | Layout     | Pages | Notes moved at least once | The page that moved the most              |
| ------ | ---------- | ----- | ------------------------- | ----------------------------------------- |
| 1,000  | production | 3     | 399 of 600                | 396 of 400 (p95 724, most 907 px)         |
| 1,000  | prototype  | 3     | 0 of 600                  | 0 of 200 (p95 0.0, most 0.0 px)           |
| 10,000 | production | 10    | 1,793 of 2,000            | 1,793 of 1,800 (p95 1,674, most 1,893 px) |
| 10,000 | prototype  | 10    | 0 of 2,000                | 0 of 200 (p95 0.0, most 0.0 px)           |

## Persistent clients and concurrent edits

3 pages stay open on a note of the largest vault and reload it 5 times each, all at once; then again while an assistant's persistent session writes a new note to another vault every 400 ms. The prototype's row is not the same condition: one prototype page, loaded 5 times after the production pages have finished, alone, under the same stream of writes. A load is complete when the vault was listed in one pass, restarted when the page listed it again from the start, failed when the page said the listing was refused, and stale when the prototype stopped listing and kept what it had.

| Notes  | Phase           | Page                      | Loads | Outcomes                | Note panel shown          | Settled         | Graph requests per load   |
| ------ | --------------- | ------------------------- | ----- | ----------------------- | ------------------------- | --------------- | ------------------------- |
| 1,000  | readers only    | production                | 15    | 15 complete             | 522 / 543                 | 704 / 761       | 8 / 9                     |
| 1,000  | with the writer | production                | 15    | 7 complete, 8 restarted | 839 / 956                 | 1,087 / 1,323   | 10 / 13                   |
| 1,000  | with the writer | prototype, one page alone | 5     | 5 restarted             | first notes 160 / 163     | 542 / 609       | started again 1 / 1 times |
| 10,000 | readers only    | production                | 15    | 15 complete             | 3,299 / 3,374             | 3,252 / 3,317   | 11 / 11                   |
| 10,000 | with the writer | production                | 15    | 15 failed               | n/a                       | 4,335 / 5,154   | 9 / 9                     |
| 10,000 | with the writer | prototype, one page alone | 5     | 5 stale                 | first notes 1,226 / 1,310 | 11,243 / 12,320 | started again 8 / 8 times |

| Notes  | Writes | Refused | Write time | Slowest |
| ------ | ------ | ------- | ---------- | ------- |
| 1,000  | 44     | 0       | 2.5 / 2.9  | 3.0     |
| 10,000 | 245    | 0       | 14 / 18    | 21      |

## Rendering profile

Read-only: the production functions, called in a browser on the largest vault's real listing (up to three times the cap, to show what lifting it would cost), with nothing else on the page and the camera on the middle of the island. Each figure is the mean, in milliseconds, of a stage's runs after one unmeasured run; it is run again until its runs have taken 40 ms together. Beside each frame is the number of notes it drew. “Planned and painted” stops the clock when the frame's script ends, as the engine's own clock does, and the browser is then made to finish the drawing off the clock, so no run pays for another's. “Drawn by the browser” reads one pixel back before the clock stops, which makes the browser finish drawing on the clock.

Root of 1,000 notes; `team/platform`, 600 notes listed in 3 pages (32 / 33 ms a page).

| Stage                                                                     | 600 notes       |
| ------------------------------------------------------------------------- | --------------- |
| islands laid out (buildWorld)                                             | 0.1             |
| scene built, production layout (buildScene)                               | 1.5             |
| scene built, prototype stable layout                                      | 1.8             |
| tree rows, every folder open (treeRows)                                   | 0.2             |
| frame planned at 0.2 (islands only)                                       | 0.0 (0 drawn)   |
| frame planned and painted at 0.2 (islands only)                           | 0.1 (0 drawn)   |
| frame planned, painted and drawn by the browser at 0.2 (islands only)     | 1.1 (0 drawn)   |
| frame planned at 0.35 (discs)                                             | 0.1 (600 drawn) |
| frame planned and painted at 0.35 (discs)                                 | 0.4 (600 drawn) |
| frame planned, painted and drawn by the browser at 0.35 (discs)           | 6.3 (600 drawn) |
| frame planned at 0.7 (titles and edges)                                   | 0.7 (600 drawn) |
| frame planned and painted at 0.7 (titles and edges)                       | 1.3 (600 drawn) |
| frame planned, painted and drawn by the browser at 0.7 (titles and edges) | 63 (600 drawn)  |
| frame planned at 1.21 (glyphs)                                            | 0.7 (519 drawn) |
| frame planned and painted at 1.21 (glyphs)                                | 1.7 (519 drawn) |
| frame planned, painted and drawn by the browser at 1.21 (glyphs)          | 132 (519 drawn) |

Root of 10,000 notes; `team/platform`, 6,000 notes listed in 30 pages (246 / 268 ms a page).

| Stage                                                                     | 1,000 notes       | 2,000 notes       | 6,000 notes         |
| ------------------------------------------------------------------------- | ----------------- | ----------------- | ------------------- |
| islands laid out (buildWorld)                                             | 0.1               | 0.1               | 0.1                 |
| scene built, production layout (buildScene)                               | 2.3               | 5.4               | 18                  |
| scene built, prototype stable layout                                      | 6.6               | 8.9               | 26                  |
| tree rows, every folder open (treeRows)                                   | 0.3               | 0.6               | 2.4                 |
| frame planned at 0.2 (islands only)                                       | 0.0 (0 drawn)     | 0.0 (0 drawn)     | 0.0 (0 drawn)       |
| frame planned and painted at 0.2 (islands only)                           | 0.1 (0 drawn)     | 0.1 (0 drawn)     | 0.1 (0 drawn)       |
| frame planned, painted and drawn by the browser at 0.2 (islands only)     | 2.1 (0 drawn)     | 2.1 (0 drawn)     | 2.1 (0 drawn)       |
| frame planned at 0.35 (discs)                                             | 0.2 (1,000 drawn) | 0.4 (2,000 drawn) | 1.2 (5,453 drawn)   |
| frame planned and painted at 0.35 (discs)                                 | 0.6 (1,000 drawn) | 1.1 (2,000 drawn) | 3.1 (5,453 drawn)   |
| frame planned, painted and drawn by the browser at 0.35 (discs)           | 9.4 (1,000 drawn) | 17 (2,000 drawn)  | 58 (5,453 drawn)    |
| frame planned at 0.7 (titles and edges)                                   | 1.0 (957 drawn)   | 1.5 (1,632 drawn) | 3.2 (2,032 drawn)   |
| frame planned and painted at 0.7 (titles and edges)                       | 1.7 (957 drawn)   | 2.7 (1,632 drawn) | 6.0 (2,032 drawn)   |
| frame planned, painted and drawn by the browser at 0.7 (titles and edges) | 61 (957 drawn)    | 202 (1,632 drawn) | 1,008 (2,032 drawn) |
| frame planned at 1.21 (glyphs)                                            | 0.9 (664 drawn)   | 0.9 (695 drawn)   | 2.2 (695 drawn)     |
| frame planned and painted at 1.21 (glyphs)                                | 2.0 (664 drawn)   | 2.2 (695 drawn)   | 5.2 (695 drawn)     |
| frame planned, painted and drawn by the browser at 1.21 (glyphs)          | 79 (664 drawn)    | 252 (695 drawn)   | 711 (695 drawn)     |

## The progressive prototype

The isolated page of `progressive/`, opened on the largest vault of the same root and the same server. Its times from the navigation are not comparable with the production page's: it has no app shell to load. The two “after the text” columns are comparable: from the vaults being named as text to the first frame that drew notes of the vault, on the engine's clock, in the prototype and in the production page opened on a note's link (which draws a vault only when its listing is whole).

| Notes  | State | Vaults listed as text | First notes drawn | All notes drawn | First notes, after the text | Production: first notes, after the text | Requests | Notes held | Text rows in the document |
| ------ | ----- | --------------------- | ----------------- | --------------- | --------------------------- | --------------------------------------- | -------- | ---------- | ------------------------- |
| 1,000  | cold  | 85 / 86               | 122 / 125         | 188 / 192       | 37 / 40                     | 104 / 115                               | 4        | 600        | 41 of 614                 |
| 1,000  | warm  | 65 / 92               | 96 / 129          | 160 / 221       | 30 / 37                     | 94 / 97                                 | 4        | 600        | 41 of 614                 |
| 10,000 | cold  | 354 / 421             | 633 / 708         | 3,389 / 3,621   | 281 / 287                   | 2,398 / 2,429                           | 11       | 2,000      | 41 of 2,014               |
| 10,000 | warm  | 279 / 340             | 525 / 634         | 2,777 / 3,020   | 247 / 295                   | 2,436 / 2,476                           | 11       | 2,000      | 41 of 2,014               |
