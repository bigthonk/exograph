# Atlas benchmark results

Written by `write-report.mjs` from `results.json`; `README.md` says what each number means and how to run it again. Times are in milliseconds, as p50 / p95 unless a column says otherwise. With fewer than 20 samples the p95 is the slowest sample.

- Revision of the checkout the benchmark ran from: `374b0059f8750b383fb083a73bc8701332f26f27`
- Server: `exograph 0.1.0`, the binary the run was given (sha256 `1a699432ed942fc1`, built 2026-12-23T10:36:10.182Z); the page it serves is the build in this checkout's `ui/dist`. Neither the binary nor that build names the revision it was made from.
- Browser: Chromium 161.0.8219.4 (headless), 1440x900
- Machine: AMD EPYC 9R14, 64 cores, 246 GB memory, linux 7.0.0 x64
- Load average when the run began: 4.7, 4.4, 6.2. Other work on the machine slows every number here.
- Run: 2026-12-23T10:36:24.877Z. A page load is timed on 5 cold samples (a new server process and a new browser profile each) and 10 warm samples (the same server and profile, reloaded). Other measures say how many samples they have; a figure that stands alone was measured once.
- Roots: 1,000 notes, 10,000 notes. The opt-in root of 100,000 notes (`--with-100k`) was not part of this run
- The page keeps at most 2,000 notes in memory (`MEMORY_CAP`)

## Regressions

The spec's budgets are stated for 1,000 notes; larger roots are held to the same figures here, because the page holds at most 2,000 notes whatever the root's size. A measure counts as grown when its p95 is more than 2 times, and 100 ms over, the smallest root's.

### Over a budget of the design spec (section 12)

- 1,000 notes. A frame of the map while the camera moves (0.70 to 1.20: titles and edges): p95 58 ms, over the budget of 17 ms.
- 1,000 notes. A frame of the map while the camera moves (above 1.20: glyphs): p95 54 ms, over the budget of 17 ms.
- 10,000 notes. A note's link, opened cold, until its panel shows: p95 3,458 ms, over the 3,000 ms the spec gives the fit view. The spec has no budget for a link; this report holds it to that one.
- 10,000 notes. A frame of the map while the camera moves (as far out as the fit, below 0.35: islands): p95 32 ms, over the budget of 17 ms.
- 10,000 notes. A frame of the map while the camera moves (0.35 to 0.70: discs): p95 102 ms, over the budget of 17 ms.
- 10,000 notes. A frame of the map while the camera moves (0.70 to 1.20: titles and edges): p95 96 ms, over the budget of 17 ms.
- 10,000 notes. A frame of the map while the camera moves (above 1.20: glyphs): p95 79 ms, over the budget of 17 ms.

### Slower on a larger root than on the smallest

- 10,000 notes. note link opened cold: note panel shown: p95 3,458 ms, 6.5 times the 530 ms at 1,000 notes.
- 10,000 notes. note link opened warm: note panel shown: p95 3,173 ms, 6.3 times the 504 ms at 1,000 notes.
- 10,000 notes. first focus of the largest vault (measured once): 2,392 ms, 17.3 times the 138 ms at 1,000 notes.
- 10,000 notes. one page of a listing: p95 232 ms, 7.2 times the 32 ms at 1,000 notes.
- 10,000 notes. the overview: p95 239 ms, 7.1 times the 34 ms at 1,000 notes.
- 10,000 notes. a vault listed up to the cap: p95 2,575 ms, 20.5 times the 125 ms at 1,000 notes.
- 10,000 notes. first page of a listing after a write (measured once): 612 ms, 9.9 times the 62 ms at 1,000 notes.
- 10,000 notes. note link reloaded by persistent pages: p95 3,267 ms, 6.0 times the 547 ms at 1,000 notes.
- 10,000 notes. note link opened cold: first notes painted: p95 3,594 ms, 5.8 times the 618 ms at 1,000 notes.
- 10,000 notes. prototype opened cold: first notes painted: p95 1,134 ms, 4.9 times the 232 ms at 1,000 notes.
- 10,000 notes. prototype opened cold: whole listing held: p95 2,668 ms, 14.1 times the 190 ms at 1,000 notes.

No older run was given to compare with (`write-report.mjs --baseline <results.json>`): this is the first.

## Visible truncation

What the page leaves out or leaves old, and what it says about it.

- 1,000 notes, a note's link open: the page holds 900 of 1,000 notes. It says: "900 of 1,000 notes loaded"
- 1,000 notes, one new write: 4.9 seconds later the open page still read "team/platform, 600 notes"; after a reload it read "team/platform, 601 notes". The page does not look for changes.
- 10,000 notes, a note's link open: the page holds 2,000 of 10,000 notes, and 6 folders of the focused vault are named in the tree as not loaded. It says: "2,000 of 10,000 notes loaded" "team/platform has 6,000 notes; 2,000 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search." "8,000 notes are not drawn, to keep the map fast. Focus a vault to draw its notes."
- 10,000 notes: a link to `services/note-000001.md`, past the first 2,000 notes of its vault by path, opened no note panel. The page held 2,000 notes and the note was not among them; nothing on the page says the link's note is missing.
- 10,000 notes, after switching scope to a second vault with the first still in view: "team/payments has 2,000 notes; 0 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search."
- 10,000 notes, one new write: 5.2 seconds later the open page still read "team/platform, 6,000 notes"; after a reload it read "team/platform, 6,001 notes". The page does not look for changes.
- 10,000 notes, pages reloading while an assistant writes every 400 ms: 15 of 15 loads ended without the vault's listing (200 notes held; The server refused this an indexed head moved since this cursor was issued; make the call again without cursor cursor_expired Try again).
- 10,000 notes, the prototype under the same stream of writes: 5 of 5 loads stopped listing after starting again 8 times and kept the 200 notes they had, marked as possibly out of date.
- 10,000 notes, the prototype on the same vault says: "team/platform: 2,000 of 6,000 notes shown. The map keeps at most 2,000 notes; the folders not loaded are named in the list."

## Bottlenecks

Where the time goes, from the tables below.

- **Every answer of `/api/graph` costs the server time in proportion to the whole root, not to what it returns.** A page of at most 200 notes, and the overview, which returns no notes: 28 ms a page and 24 ms for the overview at 1,000 notes; 230 ms a page and 222 ms for the overview at 10,000 notes (p50). The overview, which checks no cursor, costs as much as a page. Both start alike (`answer` in `rattle/rust/crates/exo_tools/src/graph.rs` brings the notes up to date with the files, takes a snapshot of the index and builds the reader's gate), and each then walks the whole root in its own way: the overview counts every readable note, a page digests every readable note for its cursor and scans its vault. This benchmark does not profile the server, so it cannot say which of these the time is in; issue 407 is the backend baseline.
- **Opening a note's link is waiting for those answers,** the overview and then the vault's pages one after another, until the panel shows: 106 of 526 ms (20%) over 4 requests at 1,000 notes; 2,557 of 3,069 ms (83%) over 11 requests at 10,000 notes (p50, cold; only the requests answered before the panel showed).
- **The production map draws a vault only when its whole listing has arrived,** because its layout would move every note with each page. The prototype puts the first page's notes on the map when they arrive, and paints them once its camera is close enough to draw discs (it flies to the vault, then zooms in). From the vaults being named as text to the first frame that painted a note's disc, in both pages: 145 ms against 196 ms at 1,000 notes (its listing was already whole, so this shows a shorter flight and not progressive drawing); 824 ms against 2,583 ms at 10,000 notes (its listing was whole 1,530 ms later) (p50, cold; prototype first). The two pages are not compared from the navigation, because the prototype has no app shell to load.
- **A write slows the next readers for a while:** at 1,000 notes the first page after a write took 62 ms against 28 ms before, and answers were as quick as before 4,643 ms after the write; at 10,000 notes the first page after a write took 612 ms against 230 ms before, and answers were as quick as before 2,045 ms after the write.
- **Any write to any readable vault expires every listing in flight.** With an assistant writing to `person/ada`, a vault the pages were not listing: at 1,000 notes 5 complete, 10 restarted of 15 loads (without the writer: 15 complete); at 10,000 notes 15 failed of 15 loads (without the writer: 15 complete). The page lists again once and then gives up. A listing that takes longer than the time between two writes cannot finish, in production or in the prototype: the cursor's scope is every readable note.
- **The production layout places notes by rank,** so a note that sorts early moves the notes after it: at 1,000 notes one new note moved 104 of 600 drawn notes in the production layout (0 of 603 in the open prototype page, 5 in the prototype's layout after a reload), and drawing page by page would have moved 399 of the 400 drawn before the last page (prototype: 0); at 10,000 notes one new note moved 864 of 1,999 drawn notes in the production layout (0 of 1,999 in the open prototype page, 2 in the prototype's layout after a reload), and drawing page by page would have moved 1,793 of the 1,800 drawn before the last page (prototype: 0).
- **The engine's frame clock stops before the browser draws.** One frame with titles and edges, the camera on the middle of the island: with 600 of 600 held notes in view on a 1,000-note root, 1.2 ms on the engine's clock and 62 ms once the browser has drawn it; with 1,632 of 2,000 held notes in view on a 10,000-note root, 2.5 ms on the engine's clock and 201 ms once the browser has drawn it. The frame probe (`?perf`) therefore reads far under what such a frame costs; the frame table's times to the browser's next frame hold the drawing too. The engine goes by the same clock when it decides whether to move its last picture instead of painting while the camera moves (it does after a frame whose script took more than 8 ms): in the drives of the frame table it painted 2,138 of 2,138 frames afresh. This browser draws in software, so a machine with a GPU will draw faster.

## Seeded roots

Synthetic, the same for a given size (`seed-plan.ts`): four vaults with notes and the assistant's own empty one, nine top folders in the largest, four lines to a note, every line sourced.

| Notes  | Lines  | Largest vault        | Files  | Vault bytes | Index bytes | Files written | Indexed (`sync`) |
| ------ | ------ | -------------------- | ------ | ----------- | ----------- | ------------- | ---------------- |
| 1,000  | 4,000  | team/platform, 600   | 1,048  | 565 KiB     | 605 KiB     | 26 ms         | 77 ms            |
| 10,000 | 40,000 | team/platform, 6,000 | 10,048 | 5.5 MiB     | 5.8 MiB     | 202 ms        | 659 ms           |

## Opening the Atlas

The fit view: every vault as an island, no notes asked for.

| Notes  | State | Shell painted | Vaults listed as text | Map drawn |
| ------ | ----- | ------------- | --------------------- | --------- |
| 1,000  | cold  | 381 / 383     | 419 / 419             | 412 / 412 |
| 1,000  | warm  | 345 / 346     | 380 / 383             | 375 / 378 |
| 10,000 | cold  | 379 / 386     | 624 / 625             | 617 / 619 |
| 10,000 | warm  | 346 / 347     | 565 / 582             | 561 / 578 |

“Map drawn” is the end of the script of the first frame the map painted with the vaults, the engine's clock. The two columns before it are times after the browser's paint, a later clock, so it can read lower than they do.

A link to a note (`/atlas?vault=…&note=…`): the vault's notes are listed, the map flies to the note, its panel opens. With the note framed the map then lists the other vaults in view, until it settles; the requests and bytes are those of the whole load, as the median of the samples with their range when they differ. “Note panel shown” is a time after the browser's paint; “Map settled” is the end of a frame's script, an earlier clock, so on a root where nothing else is listed it can read lower than the panel.

| Notes  | State | Vaults listed as text | Note panel shown | Of that, waiting for `/api/graph` (requests) | Map settled   | Requests in all | Transferred in all           | Notes held |
| ------ | ----- | --------------------- | ---------------- | -------------------------------------------- | ------------- | --------------- | ---------------------------- | ---------- |
| 1,000  | cold  | 418 / 422             | 526 / 530        | 106 / 108 (4)                                | 720 / 726     | 7 (7 to 8)      | 1.0 MiB (1.0 MiB to 1.1 MiB) | 900        |
| 1,000  | warm  | 394 / 402             | 491 / 504        | 105 / 110 (4)                                | 663 / 694     | 7 (7 to 8)      | 1.0 MiB (1.0 MiB to 1.1 MiB) | 900        |
| 10,000 | cold  | 620 / 627             | 3,069 / 3,458    | 2,557 / 2,952 (11)                           | 3,010 / 3,401 | 11              | 2.3 MiB                      | 2,000      |
| 10,000 | warm  | 739 / 760             | 3,151 / 3,173    | 2,540 / 2,552 (11)                           | 3,099 / 3,118 | 11              | 2.3 MiB                      | 2,000      |

## Repeated scope switches

From the fit view, the largest vault's row in the tree is focused, then the second largest's, and so on in turn. A switch is timed from the input to the first frame that planned and painted the new focus and came after the last answer. Two clocks are given: the start of the browser's next frame after that one, by when its picture was made, which is what the spec's 100 ms "to the next paint" is held against; and the end of the frame's script, the engine's own clock. The camera's flight to the vault goes on after that frame and is not timed. A first focus lists the vault and is measured once. A repeated switch asks for nothing, so it is the cost of one update of the map; where the cap left a vault no room, the switch to it shows its island and no notes.

| Notes  | First focus, largest vault | First focus, second vault | Repeated switch | Repeated switch, engine's clock | Switches | Most requests in a repeat | Notes held by the page at the end |
| ------ | -------------------------- | ------------------------- | --------------- | ------------------------------- | -------- | ------------------------- | --------------------------------- |
| 1,000  | 138 (3 requests)           | 57 (1 request)            | 7.7 / 15        | 1.6 / 1.7                       | 20       | 0                         | 800                               |
| 10,000 | 2,392 (10 requests)        | 279 (1 request)           | 20 / 28         | 9.0 / 12                        | 20       | 0                         | 2,000                             |

What the page said after the switches, in the tree and in its notices:

- 1,000 notes, the row of `team/platform`: "team/platform, 600 notes"
- 1,000 notes, the row of `team/payments`: "team/payments, 200 notes"
- 10,000 notes, the row of `team/platform`: "team/platform, 6,000 notes"
- 10,000 notes, the row of `team/payments`: "team/payments, 2,000 notes"
- 10,000 notes, a notice: "team/platform has 6,000 notes; 2,000 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search."
- 10,000 notes, a notice: "team/payments has 2,000 notes; 0 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search."
- 10,000 notes, a notice: "8,000 notes are not drawn, to keep the map fast. Focus a vault to draw its notes."

## Frames while the camera moves

Dragging and zooming at each level of detail. Each level starts from the fit view, wheeled to a zoom that leaves room inside the level (the first level stays as far out as the camera goes, or at 0.20 on a small world). The camera is dragged there and back, then zoomed in by a factor of 1.62 and back out with a wheel step on every frame, so that a slow frame delays the next; the run fails if the zoom leaves the level. The Zoom column gives the zooms it went between, and the next the most discs one frame painted. The engine's clock is the production probe (`?perf`): the time the frame's script took. A frame's whole cost is taken from its start to the start of the browser's next frame, which holds the drawing too, for every frame the engine ran in the drive (browser frames in which the map did nothing are not counted) and for those it planned and painted; the number of frames is in brackets. The engine moves its last picture instead of painting only after a frame whose script took more than 8 ms; where no frame did, the two columns hold the same frames. The budget is 16.7 ms on every frame the engine ran, and a p95 within 1 ms of it is not listed as over. The drag is driven from outside the page, about one step in three frames.

| Notes  | Level                                      | Zoom         | Notes held | Most discs in a frame | Engine's clock | A frame, to the next (frames) | A painted frame, to the next (frames) | Longest |
| ------ | ------------------------------------------ | ------------ | ---------- | --------------------- | -------------- | ----------------------------- | ------------------------------------- | ------- |
| 1,000  | as far out as the fit, below 0.35: islands | 0.16 to 0.26 | 1,000      | 0                     | 0.1 / 0.2      | 17 / 17 (264)                 | 17 / 17 (264)                         | 24      |
| 1,000  | 0.35 to 0.70: discs                        | 0.40 to 0.64 | 1,000      | 754                   | 0.8 / 1.0      | 17 / 17 (272)                 | 17 / 17 (272)                         | 17      |
| 1,000  | 0.70 to 1.20: titles and edges             | 0.72 to 1.17 | 1,000      | 482                   | 1.2 / 1.5      | 52 / 58 (269)                 | 52 / 58 (269)                         | 59      |
| 1,000  | above 1.20: glyphs                         | 1.30 to 2.11 | 1,000      | 198                   | 1.2 / 1.6      | 50 / 54 (264)                 | 50 / 54 (264)                         | 56      |
| 10,000 | as far out as the fit, below 0.35: islands | 0.15 to 0.24 | 2,000      | 0                     | 0.1 / 0.2      | 17 / 32 (274)                 | 17 / 32 (274)                         | 49      |
| 10,000 | 0.35 to 0.70: discs                        | 0.40 to 0.65 | 2,000      | 1,562                 | 1.8 / 2.1      | 57 / 102 (265)                | 57 / 102 (265)                        | 111     |
| 10,000 | 0.70 to 1.20: titles and edges             | 0.72 to 1.17 | 2,000      | 621                   | 2.2 / 2.8      | 69 / 96 (266)                 | 69 / 96 (266)                         | 135     |
| 10,000 | above 1.20: glyphs                         | 1.30 to 2.11 | 2,000      | 199                   | 1.9 / 2.4      | 32 / 79 (264)                 | 32 / 79 (264)                         | 81      |

## One new write

An assistant's persistent MCP session appends one new note to the largest vault while a page is open on it. The write column has two samples (two notes); the listing columns have 5 listings from the benchmark's own process; the other columns were measured once. The prototype's columns are read from its open page: when the map held the new note, and how far the notes it had already drawn moved.

| Notes  | The write | One page of the listing, before | The vault listed up to the cap, before    | First page after the write | As quick as before again after | Open page shows the write unasked | Reload until the note panel | Prototype shows it after (2 s poll) | Prototype: notes moved in the open page |
| ------ | --------- | ------------------------------- | ----------------------------------------- | -------------------------- | ------------------------------ | --------------------------------- | --------------------------- | ----------------------------------- | --------------------------------------- |
| 1,000  | 7.9 / 8.3 | 28 / 32                         | 109 / 125 (the overview and 3 pages)      | 62                         | 4,643 ms                       | no                                | 524                         | 1,413 ms                            | 0 of 603 (p95 0.0, most 0.0 px)         |
| 10,000 | 69 / 73   | 230 / 232                       | 2,532 / 2,575 (the overview and 10 pages) | 612                        | 2,045 ms                       | no                                | 3,148                       | 6,590 ms                            | 0 of 1,999 (p95 0.0, most 0.0 px)       |

Where the notes that were drawn before the write are once it is drawn: how many moved more than half a pixel, and how far. These two columns are computed from the server's listings before and after the write with each page's own layout code, not read from a page: the production page shows a write only after a reload, and a reloaded prototype starts with no memory of where its notes were. Each row is one write. The note that sorts last went to the vault's last folder. What the production layout moves for such a note depends on where its one new place falls: in another folder's part of the island it moves the folders after that one, as a note that sorts last in an earlier folder does.

| Notes  | The new note              | Production layout, after a reload       | Prototype layout, after a reload    |
| ------ | ------------------------- | --------------------------------------- | ----------------------------------- |
| 1,000  | sorts first in its folder | 104 of 600 (p95 215, most 387 px)       | 5 of 600 (p95 0.0, most 224 px)     |
| 1,000  | sorts last in the vault   | 0 of 601 (p95 0.1, most 0.1 px)         | 0 of 601 (p95 0.0, most 0.0 px)     |
| 10,000 | sorts first in its folder | 864 of 1,999 (p95 1,088, most 1,181 px) | 2 of 1,999 (p95 0.0, most 41 px)    |
| 10,000 | sorts last in the vault   | not drawn: the note is past the cap     | not drawn: the note is past the cap |

What drawing the listing page by page does to notes already drawn, in each layout, from the listing's own pages (the production page does not draw page by page; this is why). The notes of the last page are not counted: nothing came after them.

| Notes  | Layout     | Pages | Notes moved at least once, of those drawn before the last page | The page that moved the most              |
| ------ | ---------- | ----- | -------------------------------------------------------------- | ----------------------------------------- |
| 1,000  | production | 3     | 399 of 400                                                     | 396 of 400 (p95 724, most 907 px)         |
| 1,000  | prototype  | 3     | 0 of 400                                                       | 0 of 200 (p95 0.0, most 0.0 px)           |
| 10,000 | production | 10    | 1,793 of 1,800                                                 | 1,793 of 1,800 (p95 1,674, most 1,893 px) |
| 10,000 | prototype  | 10    | 0 of 1,800                                                     | 0 of 200 (p95 0.0, most 0.0 px)           |

The stable layout's limit: a folder that outgrows the room kept for it is laid out again, and its island with it. The benchmark writes to the folder nearest that point until it is past it. Computed from the listings before and after with the prototype's layout code, as a page left open (with its memory of where its notes were).

- 1,000 notes: `people` had 36 notes and room for 45; one more note takes it to room for 64. Once written, 472 of 602 (p95 198, most 392 px) of the notes drawn before were somewhere else.
- 10,000 notes: `research` had 180 notes and room for 256; 25 more notes take it to room for 362. Once written, 1,994 of 2,000 (p95 1,004, most 2,803 px) of the notes drawn before were somewhere else.

## Persistent clients and concurrent edits

3 pages stay open on a note of the largest vault and reload it 5 times each, all at once; then again while an assistant's persistent session writes a new note to another vault every 400 ms. The prototype's row is not the same condition: one prototype page, loaded 5 times after the production pages have finished, alone, under the same stream of writes. A load is complete when the vault was listed in one pass, restarted when the page listed it again from the start, failed when the page said the listing was refused, and stale when the prototype stopped listing and kept what it had.

| Notes  | Phase           | Page                      | Loads | Outcomes                 | Note panel shown          | Settled         | Graph requests per load   |
| ------ | --------------- | ------------------------- | ----- | ------------------------ | ------------------------- | --------------- | ------------------------- |
| 1,000  | readers only    | production                | 15    | 15 complete              | 531 / 547                 | 729 / 807       | 8 / 9                     |
| 1,000  | with the writer | production                | 15    | 5 complete, 10 restarted | 853 / 986                 | 1,121 / 1,394   | 11 / 13                   |
| 1,000  | with the writer | prototype, one page alone | 5     | 5 restarted              | first notes 240 / 269     | 605 / 624       | started again 1 / 1 times |
| 10,000 | readers only    | production                | 15    | 15 complete              | 3,220 / 3,267             | 3,174 / 3,213   | 11 / 11                   |
| 10,000 | with the writer | production                | 15    | 15 failed                | n/a                       | 5,957 / 6,740   | 9 / 9                     |
| 10,000 | with the writer | prototype, one page alone | 5     | 5 stale                  | first notes 1,456 / 1,463 | 11,272 / 11,389 | started again 8 / 8 times |

| Notes  | Writes | Refused | Write time | Slowest |
| ------ | ------ | ------- | ---------- | ------- |
| 1,000  | 45     | 0       | 2.5 / 2.8  | 2.9     |
| 10,000 | 241    | 0       | 14 / 15    | 17      |

## Rendering profile

Read-only: the production functions, called in a browser on the largest vault's real listing (up to three times the cap, to show what lifting it would cost), with nothing else on the page and the camera on the middle of the island. Each figure is the mean, in milliseconds, of a stage's runs after one unmeasured run; it is run at least three times, and again until its runs have taken 40 ms together. Beside each frame is the number of notes it drew. “Planned and painted” stops the clock when the frame's script ends, as the engine's own clock does, and the browser is then made to finish the drawing off the clock, so no run pays for another's. “Drawn by the browser” reads one pixel back before the clock stops, which makes the browser finish drawing on the clock.

Root of 1,000 notes; `team/platform`, 600 notes listed in 3 pages (29 / 34 ms a page).

| Stage                                                                     | 600 notes       |
| ------------------------------------------------------------------------- | --------------- |
| islands laid out (buildWorld)                                             | 0.1             |
| scene built, production layout (buildScene)                               | 1.6             |
| scene built, prototype stable layout                                      | 1.8             |
| tree rows, every folder open (treeRows)                                   | 0.2             |
| frame planned at 0.2 (islands only)                                       | 0.0 (0 drawn)   |
| frame planned and painted at 0.2 (islands only)                           | 0.1 (0 drawn)   |
| frame planned, painted and drawn by the browser at 0.2 (islands only)     | 1.1 (0 drawn)   |
| frame planned at 0.35 (discs)                                             | 0.2 (600 drawn) |
| frame planned and painted at 0.35 (discs)                                 | 0.4 (600 drawn) |
| frame planned, painted and drawn by the browser at 0.35 (discs)           | 6.2 (600 drawn) |
| frame planned at 0.7 (titles and edges)                                   | 0.7 (600 drawn) |
| frame planned and painted at 0.7 (titles and edges)                       | 1.2 (600 drawn) |
| frame planned, painted and drawn by the browser at 0.7 (titles and edges) | 62 (600 drawn)  |
| frame planned at 1.21 (glyphs)                                            | 0.7 (519 drawn) |
| frame planned and painted at 1.21 (glyphs)                                | 1.6 (519 drawn) |
| frame planned, painted and drawn by the browser at 1.21 (glyphs)          | 131 (519 drawn) |

Root of 10,000 notes; `team/platform`, 6,000 notes listed in 30 pages (233 / 236 ms a page).

| Stage                                                                     | 1,000 notes       | 2,000 notes       | 6,000 notes         |
| ------------------------------------------------------------------------- | ----------------- | ----------------- | ------------------- |
| islands laid out (buildWorld)                                             | 0.1               | 0.1               | 0.1                 |
| scene built, production layout (buildScene)                               | 2.3               | 5.2               | 15                  |
| scene built, prototype stable layout                                      | 7.0               | 8.6               | 24                  |
| tree rows, every folder open (treeRows)                                   | 0.3               | 0.5               | 2.0                 |
| frame planned at 0.2 (islands only)                                       | 0.0 (0 drawn)     | 0.0 (0 drawn)     | 0.0 (0 drawn)       |
| frame planned and painted at 0.2 (islands only)                           | 0.1 (0 drawn)     | 0.1 (0 drawn)     | 0.1 (0 drawn)       |
| frame planned, painted and drawn by the browser at 0.2 (islands only)     | 2.0 (0 drawn)     | 2.0 (0 drawn)     | 2.0 (0 drawn)       |
| frame planned at 0.35 (discs)                                             | 0.2 (1,000 drawn) | 0.4 (2,000 drawn) | 1.1 (5,453 drawn)   |
| frame planned and painted at 0.35 (discs)                                 | 0.6 (1,000 drawn) | 0.9 (2,000 drawn) | 2.7 (5,453 drawn)   |
| frame planned, painted and drawn by the browser at 0.35 (discs)           | 8.5 (1,000 drawn) | 17 (2,000 drawn)  | 52 (5,453 drawn)    |
| frame planned at 0.7 (titles and edges)                                   | 1.0 (957 drawn)   | 1.5 (1,632 drawn) | 3.3 (2,032 drawn)   |
| frame planned and painted at 0.7 (titles and edges)                       | 1.5 (957 drawn)   | 2.5 (1,632 drawn) | 6.0 (2,032 drawn)   |
| frame planned, painted and drawn by the browser at 0.7 (titles and edges) | 60 (957 drawn)    | 201 (1,632 drawn) | 1,050 (2,032 drawn) |
| frame planned at 1.21 (glyphs)                                            | 0.9 (664 drawn)   | 0.9 (695 drawn)   | 2.3 (695 drawn)     |
| frame planned and painted at 1.21 (glyphs)                                | 1.9 (664 drawn)   | 2.2 (695 drawn)   | 4.9 (695 drawn)     |
| frame planned, painted and drawn by the browser at 1.21 (glyphs)          | 78 (664 drawn)    | 250 (695 drawn)   | 712 (695 drawn)     |

## The progressive prototype

The isolated page of `progressive/`, opened on the largest vault of the same root and the same server. Its times from the navigation are not comparable with the production page's: it has no app shell to load. “First notes held” is when the page first had notes, which its text list names from then on. “First notes painted” ends with the first frame that painted a note's disc, with the number of discs in that frame: the prototype flies to the vault and then zooms in until discs are drawn, so on a large island this comes well after the notes arrived. The two “after the text” columns are comparable: from the vaults being named as text to the first frame that painted a note's disc, in the prototype and in the production page opened on a note's link (which puts a vault on the map only when its listing is whole).

| Notes  | State | Vaults listed as text | First notes held | First notes painted (discs)      | Whole listing held | First notes painted, after the text | Production: first notes painted, after the text | Requests | Notes held | Text rows in the document |
| ------ | ----- | --------------------- | ---------------- | -------------------------------- | ------------------ | ----------------------------------- | ----------------------------------------------- | -------- | ---------- | ------------------------- |
| 1,000  | cold  | 84 / 85               | 119 / 119        | 229 / 232 (600)                  | 181 / 190          | 145 / 149                           | 196 / 196                                       | 4        | 600        | 41 of 614                 |
| 1,000  | warm  | 63 / 65               | 90 / 94          | 209 / 211 (600)                  | 158 / 160          | 146 / 148                           | 180 / 195                                       | 4        | 600        | 41 of 614                 |
| 10,000 | cold  | 305 / 305             | 552 / 554        | 1,128 / 1,134 (391 (390 to 396)) | 2,658 / 2,668      | 824 / 828                           | 2,583 / 2,978                                   | 11       | 2,000      | 41 of 2,014               |
| 10,000 | warm  | 263 / 271             | 499 / 505        | 1,081 / 1,093 (391 (389 to 397)) | 2,613 / 2,641      | 814 / 831                           | 2,519 / 2,549                                   | 11       | 2,000      | 41 of 2,014               |
