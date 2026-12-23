# Two ways into one decision

What the prototypes in [`prototype/`](prototype/) show, written for the teams that build
the views: the Atlas (#372), the evidence panel (#373) and the app shell (#387). The
selection they share is in [`SELECTION.md`](SELECTION.md). Colours and spacing are
those of `docs/ui/DESIGN.md`. Type is too, with one difference: the words of a line are in the
sans-serif face at reading size, not the 12.5px monospace of its section 3.1, because here a
visitor reads them as sentences. Ids and other
fields, under Technical details, keep the monospace.

## 1. The two surfaces

| | Map first | List first |
|---|---|---|
| Opens on | Every decision in its place, with "depends on" drawn | Decisions in three groups: Changed, Not confirmed, Unchanged |
| A changed decision | A card with what holds, what it was, who and when | The same words, in the first group |
| Choosing it | The camera moves to it. Its earlier line, its sources and what depends on it stand around it | The list narrows and stays. A graph of that one decision opens beside it |
| Other decisions | Keep their places. Quiet, or out of view | Stay in the list |
| Likely strength | What a change touches | Finding what changed |
| Likely weakness | Where to look first, once there are hundreds | Links between decisions are seen one at a time |

| | |
|---|---|
| ![A chosen decision on the map](stills/map-decision.png) | ![The same decision from the list](stills/list-decision.png) |

The last two rows of the first table are expectations, not findings, and nothing here picks a
winner. [`PROTOCOL.md`](PROTOCOL.md) tests how people read one change among a few notes. Where
to look first among hundreds of decisions stays untested: it needs a larger fixture and a
study of its own.

Rules for both:

- A note's place depends on the notes and their relations only. Choosing, correcting and
  returning never move it in the plane; a new note can. The open decision's lines and sources
  stand around that place, and follow what replaced what. A card that has grown pushes the
  others of its column apart, never the row of the open decision.
- Every line in the graph has a word on it once a decision is chosen. The drawn lines are
  hidden from assistive technology; each card's description says them instead, such as
  'Cited by "The launch is Friday." (Current: Alice, 16 Dec 2026)'. A line is never quoted
  there without its state and its author, so that a guess is not heard as a fact.
- One earlier line stands beside what holds: the one that is open, else the latest. When
  others lie between, the drawn line says "2 changes later", not "replaced by".
- A card shows four lines of text at most, and two of what it was; the panel has the rest. No drawn line runs through
  a card. An unrelated card that stands where the open decision needs room is out of view.
- A line beside the decision is joined by "same note". It is never drawn or told as a cause.

The prototypes hold five notes, so every card is a button in reading order and the arrow
keys go through them too. At the size of a real vault, the Atlas keeps the tree of
`docs/ui/DESIGN.md`, section 7, as its keyboard surface.

## 2. The evidence panel

One panel for both surfaces, 400px wide. Its heading is the line's own words. Plain
language first, technical details last and closed.

| Level | Shows, in this order |
|---|---|
| Nothing chosen | "Nothing chosen", and what choosing does |
| Decision | State, words, who and when, what it replaced, How it changed, Also in this note, Depends on this |
| Line | Back, state, words, who and when, Replaced by or Replaces, What it cites, Shown to the writer before, Correct or Supersede, Technical details |
| Source | Back, title, the line that cites it, the text word for word |

- Who: "Alice stated this on 16 Dec 2026." or "Scout, an AI agent acting for Alice,
  inferred this on 15 Dec 2026.", then "No person has confirmed it."
- What a line cites and what its writer had been shown are two sections, with "Being shown
  something is not citing it."
- A source that is gone keeps its title: "This source is not available".
- Correct opens the draft inside the panel. It needs words that differ from the line, and a
  source or the person's own word. An error moves focus to its field. Text typed and
  cancelled is kept until the page is left. More than 2,000 characters are refused,
  counting the pointer at the line that is replaced, and so is what the server writes
  itself: a provenance tag, a stamp, a citation, `@effective` or a closing date.

## 3. Empty and in between

| State | The page |
|---|---|
| No decision recorded | "No decisions yet", one sentence, one action. No panel |
| Nothing chosen | The surface as it is, and the panel's first row above |
| An earlier day | A banner with Return to now. Correct stays visible, off, with its reason |
| A name that is not here | "That is not in a vault you can read.", over the nearest level that is |
| A day the server refuses | "“2026-02-30” is not a date.", and the last good day stays |
| A line still to start | "The line starts on 20 Dec 2026, after the day shown.", on the line and on its source |
| Just written | "Added, indexing…" in the panel, "New" on the card |

## 4. Small screens

The widths are those of `docs/ui/DESIGN.md`, section 4.

| Width | Surface | Panel |
|---|---|---|
| 1100px and up | Beside the panel | A column |
| 768 to 1099px | Full width | At a decision, under the surface. At a line or a source, a 400px modal drawer |
| Below 768px | One thing at a time: the overview, or the decision chosen from it | The same, and the drawer is the whole screen |

| Map first, a decision chosen | List first, the overview |
|---|---|
| ![The change alone, with the panel under it](stills/map-phone-decision.png) | ![Decisions in three groups](stills/list-phone-overview.png) |

- A graph narrower than 720px stacks its cards. For a chosen decision it keeps only the
  change, "Thursday, replaced by, Friday"; the panel below says the rest.
- The map's overview stacks in the order of its places, so a changed decision is not first
  there, as it is in the list. Watch for this with the people who use a phone.
- Choosing a decision starts the page at its top. Overview returns to the card used.
- Under a modal drawer the page is inert, so Tab stays out of it. What the page has to say,
  such as an earlier day or a refused one, moves into the drawer.

## 5. State tokens

[`prototype/state.css`](prototype/state.css) proposes them, over existing colours only. Hue
already tells provenance and author, so a state is told by ink, border and a word. Colour
is never the only sign.

| Token | Means | Sign besides colour |
|---|---|---|
| `--state-current` | Holds on the day | "Current", filled badge |
| `--state-replaced` | A later line replaced it | "Replaced", or "Was:" with the words struck through |
| `--state-unconfirmed` | Inferred or a hunch, unconfirmed | "Not confirmed", dashed border |
| `--state-pending` | Written here a moment ago | "Added, indexing…" or "New" |
| `--state-chosen` | What the panel shows | A bar on the leading edge, `aria-pressed` |
| `--state-quiet` | Outside the chosen decision | No shadow |

Each has a `-fill` and a `-border`; all but `chosen`, which keeps the text's own ink, have
a text colour. The check measures 4.5:1 for text on its fill and 3:1 for every border
except `quiet`, which is decoration, in both themes.

## 6. Keyboard and motion

The correction, with no pointer, in either prototype:

1. Tab to the decision and press `Enter`. The graph opens and focus stays.
2. Press `Enter` again to open the line that holds, or to enter the panel and choose it
   there. Pressing `Enter` on what is open enters the panel.
3. Tab to Correct and press `Enter`. The old words are selected, ready to type over.
4. Tab to the source, choose it, and press `Ctrl+Enter` or `Cmd+Enter`. Focus goes to the
   new line's heading.
5. `Escape` twice returns to the overview, on the decision.

The Motion control decides, and its `system` choice, the default, follows the system. So
`full` moves on a system that reduces motion, because the person asked for it here, as in
`ui/src/theme/initial.ts`. With motion reduced, the camera jumps and a new card does not fade
in. Nothing is lost: "New", "Added, indexing…" and the words on the lines say
what the motion suggested.
