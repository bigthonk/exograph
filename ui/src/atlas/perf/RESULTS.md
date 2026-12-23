# Atlas benchmark results

Written by `write-report.mjs` from `results.json`; `README.md` says what each number means and how to run it again. Times are in milliseconds, as p50 / p95 unless a column says otherwise. With fewer than 20 samples the p95 is the slowest sample.

- Revision: `3257c971a6ded7fd19ed2b13f574bc1f23a05b69`
- Server: `exograph 0.1.0`, release build with the UI embedded
- Browser: Chromium 161.0.8219.4 (headless), 1440x900
- Machine: AMD EPYC 9R14, 64 cores, 246 GB memory, linux 7.0.0 x64
- Load average when the run began: 45.2, 77.2, 90.7. Other work was running on the machine; it slows every number here.
- Run: 2026-12-23T08:24:23.417Z; 5 cold samples (a new server process and a new browser profile each) and 10 warm samples (the same server and profile, reloaded) per timing
- The page keeps at most 2,000 notes in memory (`MEMORY_CAP`)

## Regressions

The spec's budgets are stated for 1,000 notes; larger roots are held to the same figures here, because the page holds at most 2,000 notes whatever the root's size. A measure counts as grown when its p95 is more than 2 times, and 100 ms over, the smallest root's.

### Over a budget of the design spec (section 12)

- 1,000 notes. Browser frame interval while moving (0.70 to 1.20: titles and edges): p95 50 ms, over the budget of 17 ms.
- 1,000 notes. Browser frame interval while moving (above 1.20: glyphs): p95 50 ms, over the budget of 17 ms.
- 10,000 notes. A note's link, opened cold, until its panel shows: p95 4,089 ms, over the budget of 3,000 ms.
- 10,000 notes. Browser frame interval while moving (0.35 to 0.70: discs): p95 67 ms, over the budget of 17 ms.
- 10,000 notes. Browser frame interval while moving (0.70 to 1.20: titles and edges): p95 33 ms, over the budget of 17 ms.

### Slower on a larger root than on the smallest

- 10,000 notes. note link opened cold: note panel shown: p95 4,089 ms, 7.5 times the 544 ms at 1,000 notes.
- 10,000 notes. note link opened warm: note panel shown: p95 3,325 ms, 6.4 times the 521 ms at 1,000 notes.
- 10,000 notes. one page of a listing: p95 263 ms, 7.6 times the 35 ms at 1,000 notes.
- 10,000 notes. a vault listed up to the cap: p95 2,793 ms, 19.9 times the 140 ms at 1,000 notes.
- 10,000 notes. note link reloaded by persistent pages: p95 3,555 ms, 5.3 times the 675 ms at 1,000 notes.
- 10,000 notes. prototype opened cold: first notes drawn: p95 605 ms, 3.3 times the 182 ms at 1,000 notes.
- 10,000 notes. prototype opened cold: all notes drawn: p95 3,220 ms, 10.2 times the 317 ms at 1,000 notes.

No older run was given to compare with (`write-report.mjs --baseline <results.json>`): this is the first.

## Visible truncation

What the page leaves out or leaves old, and what it says about it.

- 1,000 notes, one new write: three seconds later the open page still read "team/platform, 600 notes"; after a reload it read "team/platform, 601 notes". The page does not look for changes.
- 10,000 notes, a note's link open: the page holds 2,000 of 10,000 notes, and 6 folders of the focused vault are named in the tree as not loaded. It says: "2,000 of 10,000 notes loaded" "team/platform has 6,000 notes; 2,000 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search." "8,000 notes are not drawn, to keep the map fast. Focus a vault to draw its notes."
- 10,000 notes: a link to `services/note-000001.md`, past the first 2,000 notes of its vault by path, opened no note panel. The page held 2,000 notes and the note was not among them; nothing on the page says the link's note is missing.
- 10,000 notes, after switching scope to a second vault with the first still in view: "team/payments has 2,000 notes; 0 are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search."
- 10,000 notes, one new write: three seconds later the open page still read "team/platform, 6,000 notes"; after a reload it read "team/platform, 6,001 notes". The page does not look for changes.
- 10,000 notes, pages reloading while an assistant writes every 400 ms: 15 of 15 loads ended without the vault's listing (200 notes held; The server refused this an indexed head moved since this cursor was issued; make the call again without cursorcursor_expired Try again).
- 10,000 notes, the prototype under the same writes: 5 of 5 loads gave up listing after 9 restarts and kept the 200 notes they had, marked as possibly out of date.
- 10,000 notes, the prototype on the same vault says: "team/platform: 2,000 of 6,000 notes shown. The map keeps at most 2,000 notes; the folders not loaded are named in the list."

## Bottlenecks

Where the time goes, from the tables below.

- **Every answer of `/api/graph` costs the server time in proportion to the whole root, not to what it returns.** A page of at most 200 notes, and the overview, which returns no notes: 29 ms a page and 25 ms for the overview at 1,000 notes; 245 ms a page and 240 ms for the overview at 10,000 notes (p50). This benchmark does not profile the server (issue 407 is the backend baseline). One cause can be read in the code: the cursor of every page is checked against a digest of every readable note (`index_heads` in `rattle/rust/crates/exo_tools/src/graph.rs`).
- **Opening a note's link is mostly waiting for those answers,** one after another: 218 of 538 ms (41%) over 8 requests at 1,000 notes; 3,337 of 3,929 ms (85%) over 11 requests at 10,000 notes.
- **The production map draws a vault only when its whole listing has arrived,** because its layout would move every note with each page. The prototype draws the first page's notes when they arrive: 158 ms against 538 ms at 1,000 notes; 602 ms against 3,929 ms at 10,000 notes (p50, cold).
- **A write slows the next readers for a while:** at 1,000 notes the first page after a write took 65 ms against 29 ms before, and answers were as quick as before 3,809 ms after the write; at 10,000 notes the first page after a write took 644 ms against 245 ms before, and answers were as quick as before 4,213 ms after the write.
- **Any write to any readable vault expires every listing in flight.** With an assistant writing to `person/ada`, a vault the pages were not listing: at 1,000 notes 8 complete, 7 restarted of 15 loads (without the writer: 15 complete); at 10,000 notes 15 failed of 15 loads (without the writer: 15 complete). The page lists again once and then gives up. A listing that takes longer than the time between two writes cannot finish, in production or in the prototype: the cursor's scope is every readable note.
- **The production layout places notes by rank,** so a note that sorts early moves the notes after it: at 1,000 notes one new note moved 104 of 600 drawn notes in the production layout (0 in the open prototype, 5 after its reload), and drawing page by page would have moved 399 of 600 (prototype: 0); at 10,000 notes one new note moved 864 of 1,999 drawn notes in the production layout (0 in the open prototype, 2 after its reload), and drawing page by page would have moved 1,793 of 2,000 (prototype: 0).
- **The engine's frame clock stops before the browser draws.** One frame with titles and edges, the camera on the middle of the island: with 600 of 600 held notes in view on a 1,000-note root, 1.4 ms on the engine's clock and 65 ms once the browser has drawn it; with 1,632 of 2,000 held notes in view on a 10,000-note root, 2.4 ms on the engine's clock and 202 ms once the browser has drawn it. The frame probe (`?perf`) therefore reads far under what such a frame costs; the intervals between the browser's own frames, in the frame table, hold the drawing too. This browser draws in software, so a machine with a GPU will draw faster.

## Seeded roots

Synthetic, the same for a given size (`seed-plan.ts`): four vaults, nine top folders in the largest, four lines to a note, every line sourced.

| Notes  | Lines  | Largest vault        | Files  | Vault bytes | Index bytes | Files written | Indexed (`sync`) |
| ------ | ------ | -------------------- | ------ | ----------- | ----------- | ------------- | ---------------- |
| 1,000  | 4,000  | team/platform, 600   | 1,048  | 565 KiB     | 605 KiB     | 32 ms         | 75 ms            |
| 10,000 | 40,000 | team/platform, 6,000 | 10,048 | 5.5 MiB     | 5.8 MiB     | 256 ms        | 741 ms           |

## Opening the Atlas

The fit view: every vault as an island, no notes asked for.

| Notes  | State | Shell painted | Vaults listed as text | Map drawn |
| ------ | ----- | ------------- | --------------------- | --------- |
| 1,000  | cold  | 382 / 384     | 417 / 420             | 409 / 413 |
| 1,000  | warm  | 345 / 346     | 368 / 383             | 362 / 377 |
| 10,000 | cold  | 396 / 407     | 636 / 685             | 630 / 677 |
| 10,000 | warm  | 345 / 363     | 595 / 615             | 590 / 610 |

A link to a note (`/atlas?vault=…&note=…`): the vault's notes are listed, the map flies to the note, its panel opens.

| Notes  | State | Vaults listed as text | Note panel shown | Map settled   | Waiting for `/api/graph` | Requests | Transferred | Notes held |
| ------ | ----- | --------------------- | ---------------- | ------------- | ------------------------ | -------- | ----------- | ---------- |
| 1,000  | cold  | 420 / 432             | 538 / 544        | 723 / 731     | 218 / 227                | 8        | 1.1 MiB     | 1,000      |
| 1,000  | warm  | 393 / 412             | 504 / 521        | 681 / 706     | 203 / 251                | 7        | 1.0 MiB     | 1,000      |
| 10,000 | cold  | 675 / 728             | 3,929 / 4,089    | 3,853 / 4,010 | 3,337 / 3,483            | 11       | 2.3 MiB     | 2,000      |
| 10,000 | warm  | 623 / 704             | 3,189 / 3,325    | 3,126 / 3,252 | 2,648 / 2,773            | 11       | 2.3 MiB     | 2,000      |

## Repeated scope switches

From the fit view, the largest vault's row in the tree is focused, then the second largest's, and so on in turn. A switch ends with the first frame after the last answer.

| Notes  | First focus, largest vault | First focus, second vault | Repeated switch | Switches | Most requests in a repeat |
| ------ | -------------------------- | ------------------------- | --------------- | -------- | ------------------------- |
| 1,000  | 141 (3 requests)           | 65 (1 request)            | 1.8 / 2.3       | 20       | 0                         |
| 10,000 | 2,480 (10 requests)        | 271 (1 request)           | 1.8 / 13        | 20       | 0                         |

## Frames while the camera moves

Dragging and wheel-zooming at each level of detail. The engine's clock is the production probe (`?perf`): the time the frame's script took. The interval is the time between two of the browser's own frames while the camera was driven, which also holds the drawing; the budget is 16.7 ms.

| Notes  | Level                          | Zoom | Notes held | Engine's clock | Frame interval | Longest |
| ------ | ------------------------------ | ---- | ---------- | -------------- | -------------- | ------- |
| 1,000  | fit view, below 0.35: islands  | 0.16 | 1,000      | 0.2 / 0.3      | 17 / 17        | 17      |
| 1,000  | 0.35 to 0.70: discs            | 0.50 | 1,000      | 0.9 / 1.4      | 17 / 17        | 50      |
| 1,000  | 0.70 to 1.20: titles and edges | 0.97 | 1,000      | 1.3 / 1.5      | 17 / 50        | 67      |
| 1,000  | above 1.20: glyphs             | 1.52 | 1,000      | 1.3 / 1.5      | 17 / 50        | 67      |
| 10,000 | fit view, below 0.35: islands  | 0.15 | 2,000      | 0.2 / 0.3      | 17 / 17        | 33      |
| 10,000 | 0.35 to 0.70: discs            | 0.57 | 2,000      | 1.9 / 2.8      | 17 / 67        | 117     |
| 10,000 | 0.70 to 1.20: titles and edges | 1.12 | 2,000      | 2.0 / 2.5      | 17 / 33        | 100     |
| 10,000 | above 1.20: glyphs             | 1.75 | 2,000      | 1.9 / 2.2      | 17 / 17        | 67      |

## One new write

An assistant's persistent MCP session appends one new note to the largest vault while a page is open on it.

| Notes  | The write | One page of the listing, before | The vault listed up to the cap, before | First page after the write | As quick as before again after | Open page shows the write unasked | Reload until the note panel | Prototype shows it after (2 s poll) |
| ------ | --------- | ------------------------------- | -------------------------------------- | -------------------------- | ------------------------------ | --------------------------------- | --------------------------- | ----------------------------------- |
| 1,000  | 8.6 / 9.3 | 29 / 35                         | 114 / 140 (3 pages)                    | 65                         | 3,809 ms                       | no                                | 605                         | 1,386 ms                            |
| 10,000 | 74 / 81   | 245 / 263                       | 2,721 / 2,793 (10 pages)               | 644                        | 4,213 ms                       | no                                | 3,356                       | 6,727 ms                            |

Where the notes that were drawn before the write are once it is drawn: how many moved more than half a pixel, and how far. The production page shows a write only after a reload.

| Notes  | The new note              | Production, after its reload            | Prototype, page left open         | Prototype, after a reload         |
| ------ | ------------------------- | --------------------------------------- | --------------------------------- | --------------------------------- |
| 1,000  | sorts first in its folder | 104 of 600 (p95 215, most 387 px)       | 0 of 600 (p95 0.0, most 0.0 px)   | 5 of 600 (p95 0.0, most 224 px)   |
| 1,000  | sorts last in the vault   | 0 of 601 (p95 0.1, most 0.1 px)         | 0 of 601 (p95 0.0, most 0.0 px)   | 0 of 601 (p95 0.0, most 0.0 px)   |
| 10,000 | sorts first in its folder | 864 of 1,999 (p95 1,088, most 1,181 px) | 0 of 1,999 (p95 0.0, most 0.0 px) | 2 of 1,999 (p95 0.0, most 41 px)  |
| 10,000 | sorts last in the vault   | 0 of 2,000 (p95 0.0, most 0.0 px)       | 0 of 2,000 (p95 0.0, most 0.0 px) | 0 of 2,000 (p95 0.0, most 0.0 px) |

What drawing the listing page by page does to notes already drawn, in each layout, from the listing's own pages (the production page does not draw page by page; this is why).

| Notes  | Layout     | Pages | Notes moved at least once | The page that moved the most              |
| ------ | ---------- | ----- | ------------------------- | ----------------------------------------- |
| 1,000  | production | 3     | 399 of 600                | 396 of 400 (p95 724, most 907 px)         |
| 1,000  | prototype  | 3     | 0 of 600                  | 0 of 200 (p95 0.0, most 0.0 px)           |
| 10,000 | production | 10    | 1,793 of 2,000            | 1,793 of 1,800 (p95 1,674, most 1,893 px) |
| 10,000 | prototype  | 10    | 0 of 2,000                | 0 of 200 (p95 0.0, most 0.0 px)           |

## Persistent clients and concurrent edits

3 pages stay open on a note of the largest vault and reload it 5 times each, all at once; then again while an assistant's persistent session writes a new note to another vault every 400 ms. A load is complete when the vault was listed in one pass, restarted when the page listed it a second time, failed when the page said the listing was refused, and stale when the prototype stopped listing and kept what it had.

| Notes  | Phase           | Page       | Loads | Outcomes                | Note panel shown          | Settled         | Graph requests per load |
| ------ | --------------- | ---------- | ----- | ----------------------- | ------------------------- | --------------- | ----------------------- |
| 1,000  | readers only    | production | 15    | 15 complete             | 562 / 675                 | 771 / 982       | 8 / 9                   |
| 1,000  | with the writer | production | 15    | 8 complete, 7 restarted | 824 / 982                 | 1,224 / 1,445   | 9 / 13                  |
| 1,000  | with the writer | prototype  | 5     | 3 complete, 2 restarted | first notes 213 / 277     | 574 / 671       | 0 / 1 restarts          |
| 10,000 | readers only    | production | 15    | 15 complete             | 3,408 / 3,555             | 3,337 / 3,481   | 11 / 11                 |
| 10,000 | with the writer | production | 15    | 15 failed               | n/a                       | 4,741 / 5,104   | 9 / 9                   |
| 10,000 | with the writer | prototype  | 5     | 5 stale                 | first notes 1,372 / 1,554 | 11,884 / 12,980 | 9 / 9 restarts          |

| Notes  | Writes | Refused | Write time | Slowest |
| ------ | ------ | ------- | ---------- | ------- |
| 1,000  | 45     | 0       | 3.2 / 5.1  | 9.7     |
| 10,000 | 260    | 0       | 16 / 21    | 38      |

## Rendering profile

Read-only: the production functions, called in a browser on the largest vault's real listing (up to three times the cap, to show what lifting it would cost), with nothing else on the page and the camera on the middle of the island. Each figure is the mean, in milliseconds, of the runs that fit in 40 ms after one unmeasured run. Beside each frame is the number of notes it drew. “Drawn by the browser” reads one pixel back after the frame, which makes the browser finish drawing before the clock stops.

Root of 1,000 notes; `team/platform`, 600 notes listed in 3 pages (36 / 45 ms a page).

| Stage                                                                     | 600 notes       |
| ------------------------------------------------------------------------- | --------------- |
| islands laid out (buildWorld)                                             | 0.1             |
| scene built, production layout (buildScene)                               | 1.9             |
| scene built, prototype stable layout                                      | 1.8             |
| tree rows, every folder open (treeRows)                                   | 0.2             |
| frame planned at 0.2 (islands only)                                       | 0.0 (0 drawn)   |
| frame planned and painted at 0.2 (islands only)                           | 1.3 (0 drawn)   |
| frame planned, painted and drawn by the browser at 0.2 (islands only)     | 1.2 (0 drawn)   |
| frame planned at 0.35 (discs)                                             | 0.2 (600 drawn) |
| frame planned and painted at 0.35 (discs)                                 | 0.5 (600 drawn) |
| frame planned, painted and drawn by the browser at 0.35 (discs)           | 7.0 (600 drawn) |
| frame planned at 0.7 (titles and edges)                                   | 0.8 (600 drawn) |
| frame planned and painted at 0.7 (titles and edges)                       | 1.4 (600 drawn) |
| frame planned, painted and drawn by the browser at 0.7 (titles and edges) | 65 (600 drawn)  |
| frame planned at 1.21 (glyphs)                                            | 0.8 (519 drawn) |
| frame planned and painted at 1.21 (glyphs)                                | 1.7 (519 drawn) |
| frame planned, painted and drawn by the browser at 1.21 (glyphs)          | 138 (519 drawn) |

Root of 10,000 notes; `team/platform`, 6,000 notes listed in 30 pages (236 / 241 ms a page).

| Stage                                                                     | 1,000 notes       | 2,000 notes       | 6,000 notes         |
| ------------------------------------------------------------------------- | ----------------- | ----------------- | ------------------- |
| islands laid out (buildWorld)                                             | 0.1               | 0.1               | 0.1                 |
| scene built, production layout (buildScene)                               | 2.4               | 5.1               | 16                  |
| scene built, prototype stable layout                                      | 6.8               | 8.5               | 21                  |
| tree rows, every folder open (treeRows)                                   | 0.3               | 0.5               | 2.1                 |
| frame planned at 0.2 (islands only)                                       | 0.0 (0 drawn)     | 0.0 (0 drawn)     | 0.0 (0 drawn)       |
| frame planned and painted at 0.2 (islands only)                           | 2.0 (0 drawn)     | 2.0 (0 drawn)     | 2.0 (0 drawn)       |
| frame planned, painted and drawn by the browser at 0.2 (islands only)     | 2.0 (0 drawn)     | 2.0 (0 drawn)     | 2.1 (0 drawn)       |
| frame planned at 0.35 (discs)                                             | 0.2 (1,000 drawn) | 0.4 (2,000 drawn) | 1.1 (5,453 drawn)   |
| frame planned and painted at 0.35 (discs)                                 | 0.6 (1,000 drawn) | 1.1 (2,000 drawn) | 3.0 (5,453 drawn)   |
| frame planned, painted and drawn by the browser at 0.35 (discs)           | 8.6 (1,000 drawn) | 17 (2,000 drawn)  | 54 (5,453 drawn)    |
| frame planned at 0.7 (titles and edges)                                   | 1.0 (957 drawn)   | 1.5 (1,632 drawn) | 3.1 (2,032 drawn)   |
| frame planned and painted at 0.7 (titles and edges)                       | 1.5 (957 drawn)   | 2.4 (1,632 drawn) | 4.9 (2,032 drawn)   |
| frame planned, painted and drawn by the browser at 0.7 (titles and edges) | 60 (957 drawn)    | 202 (1,632 drawn) | 1,043 (2,032 drawn) |
| frame planned at 1.21 (glyphs)                                            | 0.9 (664 drawn)   | 0.9 (695 drawn)   | 2.3 (695 drawn)     |
| frame planned and painted at 1.21 (glyphs)                                | 82 (664 drawn)    | 1.8 (695 drawn)   | 4.1 (695 drawn)     |
| frame planned, painted and drawn by the browser at 1.21 (glyphs)          | 78 (664 drawn)    | 252 (695 drawn)   | 705 (695 drawn)     |

## The progressive prototype

The isolated page of `progressive/`, opened on the largest vault of the same root and the same server. The last timing column is the production page on the same vault, from the link table above, for comparison: it shows a vault only when its listing is whole.

| Notes  | State | Vaults listed as text | First notes drawn | All notes drawn | Production: note panel shown | Requests | Notes held | Text rows in the document |
| ------ | ----- | --------------------- | ----------------- | --------------- | ---------------------------- | -------- | ---------- | ------------------------- |
| 1,000  | cold  | 116 / 140             | 158 / 182         | 304 / 317       | 538 / 544                    | 5        | 600        | 41 of 614                 |
| 1,000  | warm  | 80 / 95               | 113 / 127         | 223 / 238       | 504 / 521                    | 5        | 600        | 41 of 614                 |
| 10,000 | cold  | 336 / 339             | 602 / 605         | 3,211 / 3,220   | 3,929 / 4,089                | 12       | 2,000      | 41 of 2,014               |
| 10,000 | warm  | 284 / 291             | 536 / 544         | 2,743 / 2,751   | 3,189 / 3,325                | 12       | 2,000      | 41 of 2,014               |
