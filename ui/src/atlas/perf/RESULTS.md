# Atlas benchmark results

Written by `write-report.mjs` from `results.json`; `README.md` says what each number means and how to run it again. Times are in milliseconds, as p50 / p95 unless a column says otherwise. With fewer than 20 samples the p95 is the slowest sample.

- Revision of the checkout the benchmark ran from: `67d45f171b8895231c6c13faa7d60deeef3fc06a`
- Server: `exograph 0.1.0`, the binary the run was given (sha256 `d9712ceed2c2aaca`, built 2026-12-23T09:21:56.729Z); it serves this checkout's build of the UI. The binary does not name the revision it was built from.
- Browser: Chromium 161.0.8219.4 (headless), 1440x900
- Machine: AMD EPYC 9R14, 64 cores, 246 GB memory, linux 7.0.0 x64
- Load average when the run began: 16.5, 24.9, 32.9. Other work on the machine slows every number here.
- Run: 2026-12-23T09:22:06.889Z. A page load is timed on 5 cold samples (a new server process and a new browser profile each) and 10 warm samples (the same server and profile, reloaded). Other measures say how many samples they have; a figure that stands alone was measured once.
- Roots: 1,000 notes, 10,000 notes. The opt-in root of 100,000 notes (`--with-100k`) was not part of this run
- The page keeps at most 2,000 notes in memory (`MEMORY_CAP`)

## Regressions

The spec's budgets are stated for 1,000 notes; larger roots are held to the same figures here, because the page holds at most 2,000 notes whatever the root's size. A measure counts as grown when its p95 is more than 2 times, and 100 ms over, the smallest root's.

### Over a budget of the design spec (section 12)

- 1,000 notes. Browser frame interval while moving (0.70 to 1.20: titles and edges): p95 50 ms, over the budget of 17 ms.
- 1,000 notes. Browser frame interval while moving (above 1.20: glyphs): p95 50 ms, over the budget of 17 ms.
- 10,000 notes. A note's link, opened cold, until its panel shows: p95 3,463 ms, over the budget of 3,000 ms.
- 10,000 notes. Browser frame interval while moving (0.35 to 0.70: discs): p95 67 ms, over the budget of 17 ms.
- 10,000 notes. Browser frame interval while moving (0.70 to 1.20: titles and edges): p95 33 ms, over the budget of 17 ms.

### Slower on a larger root than on the smallest

- 10,000 notes. note link opened cold: note panel shown: p95 3,463 ms, 6.3 times the 546 ms at 1,000 notes.
- 10,000 notes. note link opened warm: note panel shown: p95 3,205 ms, 6.3 times the 510 ms at 1,000 notes.
- 10,000 notes. first focus of the largest vault (measured once): 2,432 ms, 20.4 times the 119 ms at 1,000 notes.
- 10,000 notes. one page of a listing: p95 239 ms, 7.3 times the 33 ms at 1,000 notes.
- 10,000 notes. the overview: p95 248 ms, 7.2 times the 34 ms at 1,000 notes.
- 10,000 notes. a vault listed up to the cap: p95 2,649 ms, 20.7 times the 128 ms at 1,000 notes.
- 10,000 notes. first page of a listing after a write (measured once): 628 ms, 9.8 times the 64 ms at 1,000 notes.
- 10,000 notes. note link reloaded by persistent pages: p95 3,422 ms, 6.2 times the 550 ms at 1,000 notes.
- 10,000 notes. prototype opened cold: first notes drawn: p95 599 ms, 4.7 times the 127 ms at 1,000 notes.
- 10,000 notes. prototype opened cold: all notes drawn: p95 2,826 ms, 14.1 times the 200 ms at 1,000 notes.

No older run was given to compare with (`write-report.mjs --baseline <results.json>`): this is the first.

## Visible truncation

What the page leaves out or leaves old, and what it says about it.

- 1,000 notes, a note's link open: the page holds 900 of 1,000 notes. It says: "900 of 1,000 notes loaded"
- 1,000 notes, one new write: 4.8 seconds later the open page still read "team/platform, 600 notes"; after a reload it read "team/platform, 601 notes". The page does not look for changes.
- 10,000 notes, a note's link open: the page holds 2,000 of 10,000 notes, and 6 folders of the focused vault are named in the tree as not loaded. It says: "2,000 of 10,000 notes loaded" "team/platform has 6,000 notes; 2,000 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search." "8,000 notes are not drawn, to keep the map fast. Focus a vault to draw its notes."
- 10,000 notes: a link to `services/note-000001.md`, past the first 2,000 notes of its vault by path, opened no note panel. The page held 2,000 notes and the note was not among them; nothing on the page says the link's note is missing.
- 10,000 notes, after switching scope to a second vault with the first still in view: "team/payments has 2,000 notes; 0 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search."
- 10,000 notes, one new write: 8.8 seconds later the open page still read "team/platform, 6,000 notes"; after a reload it read "team/platform, 6,001 notes". The page does not look for changes.
- 10,000 notes, pages reloading while an assistant writes every 400 ms: 15 of 15 loads ended without the vault's listing (200 notes held; The server refused this an indexed head moved since this cursor was issued; make the call again without cursor cursor_expired Try again).
- 10,000 notes, the prototype under the same stream of writes: 5 of 5 loads stopped listing after starting again 8 times and kept the 200 notes they had, marked as possibly out of date.
- 10,000 notes, the prototype on the same vault says: "team/platform: 2,000 of 6,000 notes shown. The map keeps at most 2,000 notes; the folders not loaded are named in the list."

## Bottlenecks

Where the time goes, from the tables below.

- **Every answer of `/api/graph` costs the server time in proportion to the whole root, not to what it returns.** A page of at most 200 notes, and the overview, which returns no notes: 29 ms a page and 24 ms for the overview at 1,000 notes; 235 ms a page and 226 ms for the overview at 10,000 notes (p50). The overview checks no cursor and costs as much as a page, so the cost is in what every answer does before it is made, not in paging: `answer` in `rattle/rust/crates/exo_tools/src/graph.rs` brings the notes up to date with the files, takes a snapshot of the index and builds the reader's gate, whatever is asked. This benchmark does not profile the server, so it cannot say which of those it is; issue 407 is the backend baseline.
- **Opening a note's link is waiting for those answers,** the overview and then the vault's pages one after another, until the panel shows: 112 of 539 ms (21%) over 4 requests at 1,000 notes; 2,578 of 3,086 ms (84%) over 11 requests at 10,000 notes (p50, cold; only the requests answered before the panel showed).
- **The production map draws a vault only when its whole listing has arrived,** because its layout would move every note with each page. The prototype draws the first page's notes when they arrive. From the vaults being named as text to the first frame that drew notes of the vault, on the engine's clock in both pages: 39 ms against 100 ms at 1,000 notes; 259 ms against 2,406 ms at 10,000 notes (p50, cold; prototype first). The two pages are not compared from the navigation, because the prototype has no app shell to load.
- **A write slows the next readers for a while:** at 1,000 notes the first page after a write took 64 ms against 29 ms before, and answers were as quick as before 4,508 ms after the write; at 10,000 notes the first page after a write took 628 ms against 235 ms before, and answers were as quick as before 5,601 ms after the write.
- **Any write to any readable vault expires every listing in flight.** With an assistant writing to `person/ada`, a vault the pages were not listing: at 1,000 notes 9 complete, 6 restarted of 15 loads (without the writer: 15 complete); at 10,000 notes 15 failed of 15 loads (without the writer: 15 complete). The page lists again once and then gives up. A listing that takes longer than the time between two writes cannot finish, in production or in the prototype: the cursor's scope is every readable note.
- **The production layout places notes by rank,** so a note that sorts early moves the notes after it: at 1,000 notes one new note moved 104 of 600 drawn notes in the production layout (0 of 602 in the open prototype page, 5 in the prototype's layout after a reload), and drawing page by page would have moved 399 of 600 (prototype: 0); at 10,000 notes one new note moved 864 of 1,999 drawn notes in the production layout (0 of 1,999 in the open prototype page, 2 in the prototype's layout after a reload), and drawing page by page would have moved 1,793 of 2,000 (prototype: 0).
- **The engine's frame clock stops before the browser draws.** One frame with titles and edges, the camera on the middle of the island: with 600 of 600 held notes in view on a 1,000-note root, 1.2 ms on the engine's clock and 63 ms once the browser has drawn it; with 1,632 of 2,000 held notes in view on a 10,000-note root, 2.7 ms on the engine's clock and 203 ms once the browser has drawn it. The frame probe (`?perf`) therefore reads far under what such a frame costs; the intervals between the browser's own frames, in the frame table, hold the drawing too. This browser draws in software, so a machine with a GPU will draw faster.

## Seeded roots

Synthetic, the same for a given size (`seed-plan.ts`): four vaults, nine top folders in the largest, four lines to a note, every line sourced.

| Notes  | Lines  | Largest vault        | Files  | Vault bytes | Index bytes | Files written | Indexed (`sync`) |
| ------ | ------ | -------------------- | ------ | ----------- | ----------- | ------------- | ---------------- |
| 1,000  | 4,000  | team/platform, 600   | 1,048  | 565 KiB     | 605 KiB     | 28 ms         | 80 ms            |
| 10,000 | 40,000 | team/platform, 6,000 | 10,048 | 5.5 MiB     | 5.8 MiB     | 199 ms        | 670 ms           |

## Opening the Atlas

The fit view: every vault as an island, no notes asked for.

| Notes  | State | Shell painted | Vaults listed as text | Map drawn |
| ------ | ----- | ------------- | --------------------- | --------- |
| 1,000  | cold  | 389 / 395     | 422 / 435             | 414 / 427 |
| 1,000  | warm  | 345 / 346     | 380 / 382             | 374 / 377 |
| 10,000 | cold  | 386 / 387     | 626 / 640             | 619 / 633 |
| 10,000 | warm  | 344 / 359     | 579 / 595             | 575 / 591 |

A link to a note (`/atlas?vault=…&note=…`): the vault's notes are listed, the map flies to the note, its panel opens. With the note framed the map then lists the other vaults in view, until it settles; the requests and bytes are those of the whole load, as the median of the samples with their range when they differ.

| Notes  | State | Vaults listed as text | Note panel shown | Of that, waiting for `/api/graph` (requests) | Map settled   | Requests in all | Transferred in all           | Notes held |
| ------ | ----- | --------------------- | ---------------- | -------------------------------------------- | ------------- | --------------- | ---------------------------- | ---------- |
| 1,000  | cold  | 428 / 431             | 539 / 546        | 112 / 112 (4)                                | 729 / 746     | 7 (7 to 8)      | 1.0 MiB (1.0 MiB to 1.1 MiB) | 900        |
| 1,000  | warm  | 397 / 410             | 496 / 510        | 110 / 112 (4)                                | 660 / 691     | 7 (7 to 8)      | 1.0 MiB (1.0 MiB to 1.1 MiB) | 900        |
| 10,000 | cold  | 625 / 628             | 3,086 / 3,463    | 2,578 / 2,955 (11)                           | 3,028 / 3,406 | 11              | 2.3 MiB                      | 2,000      |
| 10,000 | warm  | 660 / 773             | 3,093 / 3,205    | 2,572 / 2,590 (11)                           | 3,044 / 3,161 | 11              | 2.3 MiB                      | 2,000      |

## Repeated scope switches

From the fit view, the largest vault's row in the tree is focused, then the second largest's, and so on in turn. A switch is timed from the input to the end of the first frame that drew the new focus and came after the last answer; the camera's flight to the vault goes on after that frame and is not timed. A first focus lists the vault and is measured once. A repeated switch asks for nothing, so it is the cost of one update of the map; where the cap left a vault no room, the switch to it shows its island and no notes.

| Notes  | First focus, largest vault | First focus, second vault | Repeated switch | Switches | Most requests in a repeat | Notes held by the page |
| ------ | -------------------------- | ------------------------- | --------------- | -------- | ------------------------- | ---------------------- |
| 1,000  | 119 (3 requests)           | 46 (1 request)            | 1.5 / 1.7       | 20       | 0                         | 800                    |
| 10,000 | 2,432 (10 requests)        | 264 (1 request)           | 1.6 / 13        | 20       | 0                         | 2,000                  |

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
| 1,000  | fit view, below 0.35: islands  | 0.16 | 1,000      | 0.2 / 0.3      | 17 / 17        | 17      |
| 1,000  | 0.35 to 0.70: discs            | 0.50 | 1,000      | 0.8 / 1.1      | 17 / 17        | 50      |
| 1,000  | 0.70 to 1.20: titles and edges | 0.97 | 1,000      | 1.2 / 1.4      | 17 / 50        | 67      |
| 1,000  | above 1.20: glyphs             | 1.52 | 1,000      | 1.2 / 1.4      | 17 / 50        | 67      |
| 10,000 | fit view, below 0.35: islands  | 0.15 | 2,000      | 0.1 / 0.2      | 17 / 17        | 33      |
| 10,000 | 0.35 to 0.70: discs            | 0.57 | 2,000      | 1.9 / 2.9      | 17 / 67        | 117     |
| 10,000 | 0.70 to 1.20: titles and edges | 1.12 | 2,000      | 2.1 / 2.9      | 17 / 33        | 100     |
| 10,000 | above 1.20: glyphs             | 1.75 | 2,000      | 2.0 / 2.4      | 17 / 17        | 67      |

## One new write

An assistant's persistent MCP session appends one new note to the largest vault while a page is open on it. The write column has two samples (two notes); the listing columns have 5 listings from the benchmark's own process; the other columns were measured once. The prototype's columns are read from its open page: when the map held the new note, and how far the notes it had already drawn moved.

| Notes  | The write | One page of the listing, before | The vault listed up to the cap, before | First page after the write | As quick as before again after | Open page shows the write unasked | Reload until the note panel | Prototype shows it after (2 s poll) | Prototype: notes moved in the open page |
| ------ | --------- | ------------------------------- | -------------------------------------- | -------------------------- | ------------------------------ | --------------------------------- | --------------------------- | ----------------------------------- | --------------------------------------- |
| 1,000  | 8.0 / 8.3 | 29 / 33                         | 112 / 128 (3 pages)                    | 64                         | 4,508 ms                       | no                                | 531                         | 1,428 ms                            | 0 of 602 (p95 0.0, most 0.0 px)         |
| 10,000 | 74 / 74   | 235 / 239                       | 2,591 / 2,649 (10 pages)               | 628                        | 5,601 ms                       | no                                | 3,294                       | 6,631 ms                            | 0 of 1,999 (p95 0.0, most 0.0 px)       |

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
| 1,000  | readers only    | production                | 15    | 15 complete             | 537 / 550                 | 746 / 822       | 8 / 9                     |
| 1,000  | with the writer | production                | 15    | 9 complete, 6 restarted | 687 / 931                 | 1,052 / 1,420   | 9 / 13                    |
| 1,000  | with the writer | prototype, one page alone | 5     | 2 complete, 3 restarted | first notes 174 / 205     | 573 / 640       | started again 1 / 1 times |
| 10,000 | readers only    | production                | 15    | 15 complete             | 3,386 / 3,422             | 3,324 / 3,359   | 11 / 11                   |
| 10,000 | with the writer | production                | 15    | 15 failed               | n/a                       | 4,585 / 5,333   | 9 / 9                     |
| 10,000 | with the writer | prototype, one page alone | 5     | 5 stale                 | first notes 1,237 / 1,345 | 11,716 / 12,026 | started again 8 / 8 times |

| Notes  | Writes | Refused | Write time | Slowest |
| ------ | ------ | ------- | ---------- | ------- |
| 1,000  | 43     | 0       | 2.6 / 2.9  | 3.7     |
| 10,000 | 253    | 0       | 15 / 18    | 24      |

## Rendering profile

Read-only: the production functions, called in a browser on the largest vault's real listing (up to three times the cap, to show what lifting it would cost), with nothing else on the page and the camera on the middle of the island. Each figure is the mean, in milliseconds, of a stage's runs after one unmeasured run; it is run again until its runs have taken 40 ms together. Beside each frame is the number of notes it drew. “Planned and painted” stops the clock when the frame's script ends, as the engine's own clock does, and the browser is then made to finish the drawing off the clock, so no run pays for another's. “Drawn by the browser” reads one pixel back before the clock stops, which makes the browser finish drawing on the clock.

Root of 1,000 notes; `team/platform`, 600 notes listed in 3 pages (35 / 36 ms a page).

| Stage                                                                     | 600 notes       |
| ------------------------------------------------------------------------- | --------------- |
| islands laid out (buildWorld)                                             | 0.1             |
| scene built, production layout (buildScene)                               | 1.8             |
| scene built, prototype stable layout                                      | 1.8             |
| tree rows, every folder open (treeRows)                                   | 0.2             |
| frame planned at 0.2 (islands only)                                       | 0.0 (0 drawn)   |
| frame planned and painted at 0.2 (islands only)                           | 0.1 (0 drawn)   |
| frame planned, painted and drawn by the browser at 0.2 (islands only)     | 1.1 (0 drawn)   |
| frame planned at 0.35 (discs)                                             | 0.2 (600 drawn) |
| frame planned and painted at 0.35 (discs)                                 | 0.4 (600 drawn) |
| frame planned, painted and drawn by the browser at 0.35 (discs)           | 6.3 (600 drawn) |
| frame planned at 0.7 (titles and edges)                                   | 0.7 (600 drawn) |
| frame planned and painted at 0.7 (titles and edges)                       | 1.2 (600 drawn) |
| frame planned, painted and drawn by the browser at 0.7 (titles and edges) | 63 (600 drawn)  |
| frame planned at 1.21 (glyphs)                                            | 0.8 (519 drawn) |
| frame planned and painted at 1.21 (glyphs)                                | 1.6 (519 drawn) |
| frame planned, painted and drawn by the browser at 1.21 (glyphs)          | 132 (519 drawn) |

Root of 10,000 notes; `team/platform`, 6,000 notes listed in 30 pages (240 / 245 ms a page).

| Stage                                                                     | 1,000 notes       | 2,000 notes       | 6,000 notes         |
| ------------------------------------------------------------------------- | ----------------- | ----------------- | ------------------- |
| islands laid out (buildWorld)                                             | 0.1               | 0.1               | 0.1                 |
| scene built, production layout (buildScene)                               | 2.5               | 4.8               | 18                  |
| scene built, prototype stable layout                                      | 7.0               | 8.9               | 24                  |
| tree rows, every folder open (treeRows)                                   | 0.3               | 0.5               | 2.3                 |
| frame planned at 0.2 (islands only)                                       | 0.0 (0 drawn)     | 0.0 (0 drawn)     | 0.0 (0 drawn)       |
| frame planned and painted at 0.2 (islands only)                           | 0.1 (0 drawn)     | 0.1 (0 drawn)     | 0.1 (0 drawn)       |
| frame planned, painted and drawn by the browser at 0.2 (islands only)     | 2.0 (0 drawn)     | 2.0 (0 drawn)     | 2.1 (0 drawn)       |
| frame planned at 0.35 (discs)                                             | 0.2 (1,000 drawn) | 0.4 (2,000 drawn) | 1.0 (5,453 drawn)   |
| frame planned and painted at 0.35 (discs)                                 | 0.6 (1,000 drawn) | 1.1 (2,000 drawn) | 3.2 (5,453 drawn)   |
| frame planned, painted and drawn by the browser at 0.35 (discs)           | 8.4 (1,000 drawn) | 19 (2,000 drawn)  | 54 (5,453 drawn)    |
| frame planned at 0.7 (titles and edges)                                   | 1.0 (957 drawn)   | 1.5 (1,632 drawn) | 3.0 (2,032 drawn)   |
| frame planned and painted at 0.7 (titles and edges)                       | 1.6 (957 drawn)   | 2.7 (1,632 drawn) | 6.4 (2,032 drawn)   |
| frame planned, painted and drawn by the browser at 0.7 (titles and edges) | 60 (957 drawn)    | 203 (1,632 drawn) | 1,026 (2,032 drawn) |
| frame planned at 1.21 (glyphs)                                            | 0.9 (664 drawn)   | 0.9 (695 drawn)   | 2.1 (695 drawn)     |
| frame planned and painted at 1.21 (glyphs)                                | 2.1 (664 drawn)   | 2.2 (695 drawn)   | 5.2 (695 drawn)     |
| frame planned, painted and drawn by the browser at 1.21 (glyphs)          | 81 (664 drawn)    | 253 (695 drawn)   | 703 (695 drawn)     |

## The progressive prototype

The isolated page of `progressive/`, opened on the largest vault of the same root and the same server. Its times from the navigation are not comparable with the production page's: it has no app shell to load. The two “after the text” columns are comparable: from the vaults being named as text to the first frame that drew notes of the vault, on the engine's clock, in the prototype and in the production page opened on a note's link (which draws a vault only when its listing is whole).

| Notes  | State | Vaults listed as text | First notes drawn | All notes drawn | First notes, after the text | Production: first notes, after the text | Requests | Notes held | Text rows in the document |
| ------ | ----- | --------------------- | ----------------- | --------------- | --------------------------- | --------------------------------------- | -------- | ---------- | ------------------------- |
| 1,000  | cold  | 87 / 90               | 126 / 127         | 193 / 200       | 39 / 40                     | 100 / 115                               | 4        | 600        | 41 of 614                 |
| 1,000  | warm  | 64 / 73               | 95 / 104          | 161 / 170       | 30 / 33                     | 93 / 99                                 | 4        | 600        | 41 of 614                 |
| 10,000 | cold  | 320 / 338             | 582 / 599         | 2,803 / 2,826   | 259 / 262                   | 2,406 / 2,778                           | 11       | 2,000      | 41 of 2,014               |
| 10,000 | warm  | 279 / 306             | 522 / 554         | 2,718 / 2,791   | 246 / 251                   | 2,386 / 2,419                           | 11       | 2,000      | 41 of 2,014               |
