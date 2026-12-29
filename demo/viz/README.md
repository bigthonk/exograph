# The live atlas

A local web page that draws an Exograph root as one picture, as one lens sees it, and
shows each tool call as light moving through it. Claude Code sessions, the page's own
query bar and scripted sessions all show on it.

Python standard library and hand-written Canvas 2D only. Nothing is vendored.

The page is the atlas: islands for vaults, coloured regions for folders, a disc for
each written note, a mark for each line, and the raw sources in a strip along the bottom
called the Record. The map, the note plate, the detail panel, both themes, search, the
Record (closed and open), the flows of live calls with their ticker and log, replays,
the tour's four beats, the Compare view of two lenses, `shots.py` and `record.py` are
all this one page.

## Run it

```
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
demo/setup --fresh          # seeds demo/.root and writes demo/as-*/.mcp.json through the tap
demo/viz/run --open         # http://127.0.0.1:7787/ as person:amara
```

If 7787 is taken, `run` says so and picks a free port. Then, in another terminal:

```
cd demo/as-amara
claude --mcp-config .mcp.json --strict-mcp-config --allowedTools "mcp__exograph__*" --tools ""
```

and ask about Heron. `--tools ""` matters: without it Claude Code keeps its own file and
shell tools and can read `demo/.root` directly. Each tool call the session makes reached
the page 20 to 76 ms after the call in one measured run (the event stream, SSE).

Stop the page (Ctrl-C) and quit Claude Code before `demo/setup --fresh`; setup refuses
while a server runs on the root. If the root is deleted under it anyway, the server stops
by itself rather than serve a stale index.

`demo/viz/run --root demo/.root-full/exo-root-v2` draws eval set 2 after
`demo/setup --fresh --full`. The Claude Code folders point at `demo/.root` only, so on
that root the page's own query bar is the way to ask.

A lens sees a session's caller, arguments and places only when the session's chain
shares an identity with it. As `person:amara` you watch Amara's assistant at work. As
`person:dario` the same calls are grey ripples with no caller and no places, because no
tool would tell Dario more. `demo/viz/run --operator` shows every caller to every lens
(places still filtered by access), for the person running the demo, who sees every
terminal anyway.

The page has no authentication. It binds 127.0.0.1 only, checks Host and Origin, and
shows whatever the chosen lens may read. It keeps at most 32 event streams open (the
33rd gets 503), and closes a stream that falls 2,000 messages behind. Do not put it on
a network, a tunnel or a shared machine.

## What you see

![The tour's four beats, two readers side by side; in beat 3 Amara's assistant reads, then writes a line](../media/viz.gif)

- **An island** is a vault. A vault the lens may not read is a hatched island with a
  lock and no counts: the page gets nothing about it from the server. A sealed island
  is drawn as a small token of one size per kind of vault, whatever it holds. One limit,
  stated plainly: the map is laid out from the whole root, and places are the same in
  every lens, so the room kept for each kind of vault follows the largest vault of that
  kind, sealed or not. While the server runs, a write into a sealed vault changes
  nothing a lens is served (`check.py` compares the bytes). After a restart the map is
  laid out afresh and places may shift slightly; a lens can tell from that only that
  something, somewhere it cannot read, changed size.
- **A coloured region** is a top folder of a vault; a dashed border inside it is a
  sub-folder, named in small capitals at its own cluster of discs. **A disc** is a
  written note, sized by its lines (a note with no lines yet is a hollow disc). **A
  mark** is a line. Where the discs of a folder are packed too close for their titles,
  the titles of the discs at the rim stand round the pack, each on a hairline to its own
  disc, on the folder's clear ground or in the sea beside it; focus a folder and more of
  them are written. A title that begins with its sub-folder's name is written without it.
  - Shape says who wrote it: circle = a person, diamond = an AI, hexagon = an AI acting
    for a person.
  - Fill says how sure: solid = `#stated`, ring with a core = `#inferred`, dashed ring =
    `#hunch`. A struck mark is superseded; bracket corners mean it is anchored to code.
- **A harbour** is an identity, on the coast of its own island. **A reef** is a code
  repository; a tick on it is a file the lens's notes point at.
- **The Record**, along the bottom, is every raw source the lens reads, oldest to
  newest; sources have no place on the map. Click its heading or press `s` to open it:
  240 px, one row per folder of sources, each oldest to newest. A source's cell wears
  the colour of the folder of the map it feeds most (a band for each, where it feeds
  several; grey when nothing cites it), and the open Record names those colours in its
  heading. Selecting a line draws threads from it to the sources it rests on; each
  thread says what it is where it ends: `RESTS ON` (a source the line cites), `HAD READ`
  (what its writer had read) or `ANCHORED TO` (code), and the legend lists the strokes.
- **Click a note** for its plate: every line called out beside its mark. **Click a line**
  for its card: author and chain, provenance, dates, the lines it replaced, and what its
  writer had read (only what this lens may see).

### Search

Type in the ask box. Matching happens in the page, at once, over the lines the lens
already holds: nothing is sent anywhere. The map goes to its night state (600 ms),
matching lines turn gold with a glow on their notes, each folder and island with answers
says how many of its lines match in gold words by its name ("7 lines match"; a ringed
numeral is only ever an answer's rank), and the nine best answers carry badges 1 to 9,
set on the rim of their note, clear of its title. The
results card takes the place of the contents: one sentence with the counts, "Where the
answers live" as one bar per folder (click a bar to search within it), then the answers
with the matched words marked. The cells of the Record behind the answers turn gold.

- Facets: `by:<identity>`, `prov:stated|inferred|hunch`, `cat:<category>`,
  `in:<folder or vault>`, `is:human|ai|mixed|superseded|anchored`. The legend's items and
  the category chips are buttons for them. A query of facets alone lists what they select.
- `↑` `↓` step through the answers and the map follows; `1` to `9` or a click flies to
  an answer: the plate opens on its note with the line selected, the other answers stay
  gold, and the panel lists "Lines that match" first. `Esc` goes back one step: answer,
  results, cleared.
- **Enter asks the server**: a real `search` through `/api/query` as the lens, drawn as
  a flow in gold from the lens's own harbour; the list then takes the server's order.
  `?q=` in the URL never calls the server.

### Live calls

- A call is drawn from the caller's harbour: an arc to each note it was served, 60 ms
  apart, the lines it was served lit for about 9 s, the top five with their rank, and a
  comet back. What was asked stands in a bubble at the caller. Sources it was served
  light in the Record.
- Colour says whose call it is: `--signal` (cyan by night, teal on paper) for a session,
  gold for this page's own search.
- A call brings the night in over 600 ms; it lifts 10 s after the last call, over
  1,200 ms, and any call made meanwhile (a status, a search with no hits) keeps it, so
  a burst of calls is one night and never a flicker.
- In a beat of the tour each pane says once, docked under its lens chip, what it asked,
  what it was served (with the first line, in the words that pane's lens already
  holds) and what the server refused, in the server's words. On the live map outside
  the tour, what was asked stands in a bubble at the caller.
- While the ask box is empty and idle it mirrors a session's search for 2.5 s, in
  italics, with `<identity> is asking` under it.
- **The ticker** (top right) is the latest call in one line: the tool and its target,
  what came back as counts, the time. Click it or press `l` for the log of the last 50
  calls. The log holds places and counts, never line text.
- A write grows the new line in its note and draws white threads to what its writer had
  read, which is the evidence the server recorded. A new note takes a free place on its
  own folder's ground and a new folder gets ground of its own, in a vault of one folder
  as well; no note that was there moves, though a folder's border may. When a vault has
  no such place left the note takes the nearest free one and may stand on a sister
  folder's ground until the next start, which lays the whole map out afresh (so a
  restart moves things: the same folders, other places).
- A refused chain breaks red between the caller and the identity it claimed to act for,
  with the server's words. A read of a vault sealed to the caller stops on that
  island's coast with a cross. A call the lens may not see into is one grey ring.
- `history` on code a line is anchored to shows the tie; it is dashed orange with
  "changed since written" when the symbol has commits since, and the commits stack at
  the file.

### Compare

Press `m`, or pick "Compare two lenses side by side" at the foot of the lens menu, to
see the memory as two readers at once (`?lens=person:amara&lens2=person:elif`).

- Two panes share one camera and one layout: the same island is in the same place in
  both, so a difference is a difference in what the reader may see, never in where
  things are. Each pane has its own Record.
- `m` opens the second pane as the next lens of the roster after yours (as
  `person:amara`, that is `person:dario`); click a pane's chip to choose another.
- Every island the two read differently says so in a pill under its name, in the
  short names of the two readers: `only amara reads this`, `amara reads it` (on an
  island hatched and locked in this pane), and `sealed to both`. In two panes the land
  is fitted to the pane and every name is set inside the margin round it. On a map of
  more than twelve islands only the islands that differ are tagged.
- The bar across the top states both counts and how many vaults differ. Type in its ask
  box and each pane lights its own answers; the bar then says how many lines answer
  each reader, with a key to the gold marks, the numbered ranks and the counts in words. Enter asks the server once per lens.
- Click the lens chip of a pane to change that pane's lens. Selecting a note or a line
  selects the same thing in the other pane, where that reader may see it. "One lens",
  or `m` again, goes back.

### The tour

The **Tour** button at the top right (shown when the root has a tour), or `?tour=1`,
puts a card of four buttons on the page, one per beat of `tour.json` (keys `1` to `4`).
A root that was not seeded by the demo has no tour: the button is absent there, and
`?tour=1` says so in a line at the top of the page. A beat sets its lenses (two panes when it compares two people), flies to
its camera and makes its calls for real, read-only, through `/api/query` as the beat's
identities; what comes back is drawn as flows. Nothing is called until a beat is
picked. "End the tour" returns to the map.

### Keys

`/` or Ctrl-K the ask box · `Enter` ask the server (after `↑` `↓`: fly to that answer) ·
`↑` `↓` and `1` to `9` answers · `Esc` one step back · `0` or `Home` the whole memory · `+` `−`
zoom · arrows pan · `[` `]` previous or next · `PgUp` `PgDn` page a plate · `c` what
colour means · `s` the Record · `l` the call log · `m` Compare · `t` paper or dusk ·
`?` the list. In the tour, `1` to `4` play a beat.

## URL modes

| URL | What it does |
|---|---|
| `?lens=person:amara>agent:amara-assistant` | the left pane's lens (a chain, caller last) |
| `&lens2=person:elif` | Compare: a second pane with this lens, on the same camera (key `m`) |
| `?tour=1` | the tour: a button per beat, played live |
| `?theme=paper` or `dusk` | the palette; `paper` unless chosen. Key `t`, or the half-moon button on the title card, toggles it and the choice is kept (the `?` button beside it lists the keys) |
| `?focus=org` or a folder's name | fits a vault or a folder and opens its card |
| `?note=org\|projects/heron.md` | opens a note's plate: every line called out beside its mark. `note=auto` picks the most important note |
| `&line=<line_id>` | selects a line of that note: its layers, what it rests on, threads to its sources on the Record. `line=auto` picks the first |
| `?color=kind`, `author` or `certainty` | what a mark's colour means (key `c`) |
| `?cam=x,y,k` | an exact camera |
| `?chrome=0` | the map, its labels and the Record only |
| `?q=heron` | the search state, matched in the page; never calls the server. Facets work: `?q=cat:risk by:person:amara` |
| `&hit=1` | with `q`: flies to answer 1 |
| `?rail=open` | the Record open, one row per folder of sources |
| `?still=1` | draws once and opens no event stream until the first key or pointer input; any of `focus`, `note`, `q`, `at`, `check`, `lens2` does the same |
| `?beat=2&at=11.5` | a beat of `tour.json`: its lenses (two panes when the beat is split, each with its own Record), its camera, and its calls, made for real through `/api/query` as the beat's identities. With `at` every call is made first and each flow is given its scripted start, so the clock is frozen at 11.5 s of the beat. Without `at` the beat plays once in real time. The page never writes: beat 3 replays how the risk line was written, from its evidence edges |
| `?replay=<session>&at=1.6` | plays a recorded tap session from its event file: its calls 1.8 s apart (2.5 s after a write), the first at 0.3 s |
| `?check=1` | draws once and sets the title to `viz:ok nodes=N territories=T outside=0 overlaps=0 unlabeled=0 labels=L unnamed=0 astray=0 thin=0 terrain=Xms frame=Yms … panes=P cut=0` (`unnamed` counts islands in the frame with no name, `astray` vault names that rest on another island's land, `thin` folders of eight notes or more with fewer than three of them titled); with `q` it adds `hits= folders= search=Xms badges=`, with a beat or a replay `calls= refused= lit=`, and with a beat `nav=` (the tour's own buttons) and `key=` (the entries of its key to the marks); times read 0 under Chrome's virtual clock. Labels a plate or a callout covers are not drawn, so `unnamed` is only asserted at rest |
| `?motion=0` | reduced motion (also under `prefers-reduced-motion`) |
| `?record=1&fps=15&beats=1,2,3,4` | for `record.py`: steps a fixed clock through the beats, posts each frame to the server (which accepts them only when started with `--record`), and sets the title to `viz:recorded` |
| `?stress=40` | timing only: tiles the loaded graph that many times in the page (ids suffixed `~n`), here 360 islands, 400 notes and 1,120 lines |
| `?bench=1` | draws 120 frames, zooming to eight times toward the largest folder and panning back, then sets the title to `viz:bench p50= p95= max= script50= script95= …`. Needs real time, so not `--virtual-time-budget`; `shots.py` runs it. `&debug=1` adds the time of each step of the frame |
| `?perf=1` | the same as `?stress=107&bench=1` |
| `?debug=1` | adds the home zoom of each pane and the camera to the `check` title |

In Compare the `check` title adds `tags=` (islands tagged in words) and `differ=` (vaults
sealed to one lens and not the other); with `tour=1` it adds `beats=`. Every title ends
with `cut=`, the number of labels that leave the canvas.

`?beat=`, `?replay=` and `?at=` give the same picture every time, because flows are pure
functions of the clock.

### Screenshots

```
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --hide-scrollbars \
  --user-data-dir="$(mktemp -d)" --window-size=1600,1000 --virtual-time-budget=6000 \
  --screenshot=beat2.png 'http://127.0.0.1:7787/?beat=2&at=11.5'
```

(On Linux the program is `google-chrome` or `chromium`. A fresh `--user-data-dir` keeps
the shot apart from a Chrome that is already open. The window size is not the page
size: headless Chrome keeps about 87 px of a 1600x1000 window for itself, so the page
is 1600x913; `shots.py` adds that back.)

- `--virtual-time-budget` needs a frozen page (`?at=`, `?still=1`, `?q=`, `?note=`,
  `?focus=` or `?check=1`): a live page keeps its event stream open, and Chrome then
  never finishes. `?beat=` and `?replay=` are frozen only with `&at=`.
- `?beat=…&at=` without the budget gives a page with no flows, because the shot is taken
  before the beat's calls return.
- A live page (no `?at=`) can be shot without the budget; it shows the page as it is
  when loading ends, with no flows.

## Files

| File | Role |
|---|---|
| `run` | entry point: starts `server.py` on `demo/.root` |
| `server.py` | HTTP server, child pool (one `exograph serve` per lens), SSE, deltas after writes |
| `tap.py` | stdio pass-through in front of `exograph serve`; writes one event per call |
| `graph.py` | builds a lens's graph from `status`, `search`, `links` and `map` |
| `atlas.py` | names things, from paths alone: sources, titles and dates, folders as territories and districts, what each says about itself |
| `layout.py` | deterministic layout of the union of all lenses: a vault is an island, a folder a territory, a note a disc that holds its lines |
| `roster.py` | reads the people, agents and teams of `exograph.toml` |
| `mcp.py`, `events.py` | MCP stdio client; event writer and parsing of results |
| `act.py` | scripted session through the tap (a stand-in for Claude Code) |
| `record.py` | records the tour as frames, MP4 and GIF |
| `check.py` | self-test |
| `shots.py` | takes the acceptance screenshots with headless Chrome and prints the page's own counts |
| `tour.json` | the four beats: lenses, camera, timing, captions |
| `fields.json` | every response field the page reads; checked against the binary |
| `static/` | `index.html`, `viz.css` (the theme tokens), `model.js` (the graph as the page holds it), `terrain.js` (coasts and borders), `render.js` (the map, its labels and the note plate), `strip.js` (the Record), `panel.js` (the detail cards), `viz.js` (state, URL, keys), `search.js` (the query parser, ranking and the results card), `flow.js` (live calls as flows: arcs, lit lines, writes, refusals) |

## The tap and its events

`demo/setup` writes `.mcp.json` files that run

```
python3 demo/viz/tap.py --events demo/.root/viz/events -- <exograph> serve --root ... --as ... --for ...
```

The tap passes bytes through unchanged in both directions; `check.py` compares a session
byte for byte with and without it. It writes one JSON object per line to
`<events>/<session>.jsonl`. The directory is 0700 and the files 0600. Events hold
locations, never line text:

```
{"v":1,"session":"4a69455fac87","seq":3,"t":"2026-12-07T02:47:31.122Z","source":"tap",
 "chain":["person:amara","agent:amara-assistant"],"type":"call","tool":"search",
 "args":{...},"ms":2.1,"ok":true,"error":null,
 "touched":[{"k":"line","vault":"org","note":"projects/heron.md","line_id":"7cc022c6c642","rank":0},...],
 "n_touched":7,"write":null}
```

- `type` is `start`, `hello`, `call`, `end`, or `start_failed` (the server refused the
  chain; `message` holds its stderr line).
- `args` strings are cut to 200 characters, and the whole object to 2 KB. A
  `note_append`'s `observations[].text` and `.unsourced` are replaced by their length,
  `{"chars": 109}`.
- `touched` holds at most 300 entries; `k` is `line`, `note`, `code` or `commit`.
- For a write, `write` holds the vault, note, new line ids and what the server says it
  served.

Before sending, the server filters each event for each page's lens. When the lens
shares an identity with the caller's chain, the page gets the caller, the arguments and
the places touched, less those the lens may not read. Otherwise it gets the tool, the
time and whether it worked; no caller, arguments or places. A write to a vault the lens
may read keeps its caller and new line ids, because the new line, with its author, is
readable through `search` anyway.

After a write, each cached lens that may read the vault re-reads only that note
(`read` and `links`), in parallel, and sends the page a delta. The 5 s poll of
`status` covers writes made outside the tap, and runs only for lenses a page is
watching.

## Self-test

```
python3 demo/viz/check.py                  # 78 checks with Chrome, copies demo/.root first
python3 demo/viz/check.py --no-chrome      # without the headless page checks
python3 demo/viz/check.py --require-chrome # fail, not skip, without Chrome (CI)
```

It checks:

- that `demo/setup --fresh` respects a held indexer lease and allows a released
  lease, for both portable and original servers, in a disposable demo folder
- the roster, against `exograph.toml`;
- each lens's counts, against `status`, and the union against the files on disk;
- the beats' edges: supersession, evidence counts from `beats.json`, the anchor and its
  drift;
- that Elif's graph and SSE stream hold nothing she may not read;
- the naming rules of `atlas.py`: a title and a date from a file name, what a source
  is, folders into territories and districts (on a made-up vault that meets every
  rule), importance, what a territory and a source say about themselves (on a made-up
  lens), and that two lenses that read a vault are told the same about it;
- the layout: two builds give identical bytes and the same territory names and hues;
  a shared node has one place in every lens; written notes and lines inside their
  vault's slot; no source has a place; minimum spacing between lines and between
  notes; a note's footprint holds the lines it reserves room for; no node moved by an
  added line, note or folder; 1,000 notes placed within a second;
- that a vault sealed to a lens adds no territory, district, source or id to its
  graph, and that its sources are ranked 0 to n-1;
- the tap: byte-identical output, events, and a refused chain;
- a flow and a live write over SSE;
- a live write: the delta, its evidence edges, the event files holding no line text,
  and the note re-read in place equal to a full rebuild;
- the hardening (Host, Origin and `Sec-Fetch-Site` on every `/api/` path, body type,
  size and a negative length; no `innerHTML` or its like in `static/`);
- `fields.json` against real responses and against the response types of
  `docs/CONTRACT.md`, parsed by `demo/tour`'s parser. One gap is declared in
  `fields.json`: `note_append`'s result carries `vault`, and the contract's
  `AppendResult` does not name it yet;
- every call the server made during the run (logged by `mcp.py` when
  `EXOGRAPH_VIZ_ARGLOG` is set) against `docs/contract/tools-v2.json`;
- that cells of one kind share one size, so a sealed cell does not show how much it
  holds;
- the palette's contrast in each of the three palettes (`paper`, `dusk` and the lit
  state `night`): WCAG 4.5:1 for text and 3:1 for marks, against the sea and against
  every territory fill and footprint they are drawn on, and each folder's ink against
  its own fill;
- with Chrome, a headless render: the page counts the same nodes and territories as
  `/api/graph`, and its own title says that no note lies outside its territory's
  outline, no two labels overlap and every territory is named, in a 1600x900 window
  in `paper` and a 1280x800 window in `dusk`; at both sizes every island carries its
  name and no vault's name rests on another island (and the same in both panes of
  Compare, with and without a search); a beat carries its own way round the tour and a
  key to its marks;
- with Chrome, three frozen states: `?q=heron` lights answers in three or more folders
  with nine badges and no two labels meeting, and adds no event to the server's event
  files; `?beat=1&at=7.4` makes the beat's four calls through the server as its two
  lenses, one of them the refused chain, in two panes; `?replay=` of the write session
  recorded earlier in the run plays its calls back and lights what the first was served;
- with Chrome, Compare: `?lens=person:amara&lens2=person:elif` draws two panes, tags
  every vault one of them cannot read, counts the vaults that differ as the two graphs
  do, and neither overlaps nor cuts a label; `?tour=1` offers every beat of `tour.json`
  and makes no call until one is picked; `?stress=4` tiles the graph four times with
  every note still inside its territory.

`shots.py` takes the acceptance pictures and prints that title:

```
python3 demo/viz/shots.py --out /tmp/viz-shots                     # the Larkspur set, 1600x1000
python3 demo/viz/shots.py --out /tmp/viz-shots --size 1280x800 --suffix -1280
```

The Larkspur set is L01 to L13: home in both themes, a vault, a note, a superseded line,
an anchored line, the search, an answer, the four beats, Compare (and Compare with a
search), and the graph forty and four hundred times over. After the pictures it runs `?bench=1` and
`?stress=40&bench=1` in real time, over the DevTools protocol, and prints their titles.

`--set brain --root <a personal root> --out <a folder outside this repository>` takes
the same kinds of picture of a personal root. Its states are picked by rule
(`note=auto`, `line=auto`), and it refuses an `--out` inside the repository. Its flow
picture replays a session: `--session-as <agent> --session-for <person>` records one
first (a real search and a read, through `tap.py`, on the temporary copy of the root),
or `--replay <session>` with `--url` names one a running server already holds.

## Record the tour

```
python3 demo/viz/record.py --out /tmp/viz-rec            # 15 fps, the GIF too (--gif-fps)
```

It copies the root, starts the server in record mode and opens `?record=1` in headless
Chrome. The page steps a fixed clock through the four beats (11, 13, 17 and 11 s) and
posts each frame, composed on one canvas: the beat's title and caption, a lens chip and
the latest call over each pane, the panes, a small legend, and each pane's Record. The
calls are real. In beat 3 the page asks the server to run step 3c of the scenario
(`act.py --beat3`, a real `note_append` through the tap, on the copy), waits for the
delta, and grows the new line with threads to what its writer had read. It writes the
frames, then `tour.mp4` and `tour.gif` if ffmpeg is on PATH. The film opens on the map
by day for 2.2 s, night falls once over 1.2 s (map and cards together), and it is held
to the end. The frame is 1280x720 (`--size`) and the GIF keeps that width
(`--gif-width`), so its words are the size they were drawn. Measured on an M4 Max: 832
frames in 11 s; MP4 2.2 MB; GIF 1280x720, 832 frames at 15 a second, 55.5 s, 4.5 MB
(a palette of 192 colours). The copy of the root and Chrome's profile are removed from
`--out` when it is done.
[`../media/viz.gif`](../media/viz.gif) is that GIF.

## Numbers

Historical measurements with the original Rust binary on an Apple M4 Max and headless Chrome

- Larkspur root (22 notes, 36 lines, 91 edges): union built in about 110 ms; layout
  3 ms.
- A made-up vault of 1,000 written notes and 2,400 lines (`check.py`): layout 60 ms.
  No two lines closer than the minimum gap on either.
- Eval set 2 root from `demo/setup --fresh --full` (90 notes, 529 lines, 759 edges):
  not measured again since the layout and the reader of the graph changed. Before, the
  union took 2.16 s and the layout 59 ms. The reader paged through every line of text
  of every note; it now stops at the notes and lines `status` counts.
- `?bench=1` (four warm-up frames, then 120 frames of zoom and pan, each one a full
  redraw read back from the canvas, 1600x1000, device pixel ratio 1, headless Chrome
  with software rasterising, 2026-12-09): Larkspur p50 2.9 to 3.5 ms, p95 5.4 to
  5.9 ms. `?stress=40&bench=1` (360 islands, 400 notes, 1,120 lines), six runs: p50 8.3
  to 10.5 ms, p95 14.0 to 17.0 ms, the slowest single frame 23 to 32 ms; the page's own
  script is 2.8 ms and 6.8 ms of that. The 16.7 ms target is met at p95 in four of the
  six runs and missed by 0.3 ms in two: it is at the target, not safely under it. A
  personal root of some 170 written notes and about two thousand lines: p50 5.8 ms, p95 14.4 ms, the
  slowest frame 22 ms (three runs); the names of the next zoom steps are laid out
  while the map rests, not in the frame that needs them. What bought it: every coast, border and hatch is a
  hairline (a stroke wider than a pixel costs several times as much to rasterise), far
  islands are drawn from thinned outlines built a few per frame, and a map of more than
  60 islands names at home only the islands with clear sea beside them, with no badges
  and no leaders; the rest are named as the map is drawn in.
- When a hand moves the map and full frames are slow (the page's own drawing over 14 ms
  three frames running, or three frames in a row more than 24 ms apart though each was
  asked for in time), the page redraws the last full frame moved and scaled, never for
  more than 200 ms without a full one, and draws a crisp one 130 ms after the hand
  rests. On the personal root above, a wheel turned at 60 events a second for 3.3 s
  (1600x1000, Chrome with a GPU, device pixel ratio 1 and 2, driven over DevTools in
  real time, 2026-12-09) is drawn in full every frame: no frame reused, 16.7 ms between
  frames at p50 and p95, the slowest 33 ms. Without a GPU at ratio 2 it holds 30 to 48
  frames a second, and `?stress=40` and `?stress=400` still reuse a frame for a fifth
  to two fifths of a long zoom.
- `?stress=400` (3,600 islands, 4,000 notes, 11,200 lines) loads and draws in about
  3 s (terrain 0.7 s, labels 18 ms). It is not smooth: p50 56 ms, p95 118 ms a frame.
  At home an island is about 20 px across and the map is an even texture with no names
  at all; folders and notes are named once it is zoomed to (`shots.py`: `L13b`, `L13c`).
- After a write, `links` lists the new line's evidence about 2.5 to 3 s later; the
  page's delta arrives then (2.9 s in `check.py`), with its evidence edges.
- Search in the page, Larkspur (28 lines): 1.4 ms from the query to the drawn results
  card. On a larger root of about two thousand lines: 3 ms for a common word, 5 ms for
  a letter that matches every line; a frame of the map with the search lit takes 6 to
  10 ms to draw, and the page holds 60 frames a second while the badges breathe (182
  frames in 3 s, the longest 16.8 ms; headless Chrome driven over DevTools in real time,
  1600 px wide, device pixel ratio 1).
- A call made through the tap shows on the page 0.07 s after `act.py` starts
  (`check.py`); the ticker and the first arc are on screen within a second.
- The earlier 74-check suite took 13 to 18 s, 3 to 4.5 s of which was waiting for that write
  and about 2 s for the two restarts of the sealed-write check.
