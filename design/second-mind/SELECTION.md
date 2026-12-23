# Selection contract

What is selected in the second mind, how the address holds it, and what each action does
to it. The map, the decision list and the evidence panel share it, so a person can change
view without losing their place. It is for the owners of the Atlas (#372) and of the
evidence panel (#373).

It adds two address parameters to the Atlas's own and changes none of the six it has
(`docs/ui/DESIGN.md`, section 2). It needs no new route or tool. The code is
[`lib/selection.mjs`](lib/selection.mjs) and [`lib/decisions.mjs`](lib/decisions.mjs):
pure functions over the types in `ui/src/api/generated.ts`, for a team to copy or port.

## 1. The state

| Field | Address | Holds |
|---|---|---|
| `vault` | `vault` | As today |
| `note` | `note` | As today |
| `decision` | `decision`, **new** | The line id of the decision's first line |
| `line` | `line` | As today: the line whose evidence is open |
| `source` | `source`, **new** | The path of the source open in the panel, in the same vault |
| `asOf` | `as_of` | As today: absent means now |

`folder` and `live` stay the Atlas's own and are kept, `folder` only while the vault stays
the same. A parameter that is none of these eight is kept too, which the Atlas does not do
today.

The way down is `overview > decision > line > source`. A note that holds no decision, or
several, can be chosen with `note` alone and then stands in the decision's place. Going up
from either leads to the overview.

Reading the address and showing it are two steps:

1. `readSelection` takes each field as written, as the Atlas does. An address of the
   Atlas's six parameters reads and writes exactly as it does today.
2. `show` keeps the part the loaded data can show, and works out the level. The page draws
   that part, and every action starts from it. The address stays as it is until the next
   action. An address with only a `note` shows the note's decision when it holds one.

These are not selection and stay out of the address: hover, the camera, which technical
details are open, and a draft correction.

## 2. What a decision is

A decision is a set of lines joined by `superseded_by` that began from a line of the
category `decision`. Its id is the id of that first line. A correction appends a line and
leaves the first one as it was, so a link to a decision still works after it changes and
opens on what holds now. A link with `line` stays on that line, even once it is replaced.

A replacement can be in another note than the line it replaces. The decision can then be
addressed from either note, and going up from a line leads to the note it began in. Load
the notes that a line's `superseded_by` and its `supersedes` pointers name, or the decision
looks shorter than it is.

What replaced what gives the order of the lines. The dates do not: a correction can carry
an earlier date than the line it replaces. A line replaced along with a decision, a reason
say, is not part of it. A line that replaces two decisions makes them one, and the id of
either opens it; its own id is the first by note path, then by place in the note. Should
two notes hold a line with the same id, the decision that began in the address's note is
meant: two decisions are the same only when vault, first note and id are. So a decision
opened from another of its notes is shown, and linked to from then on, under the note it
began in, and an action that chooses one names that note. A line keeps its own note in the
address. If the decision's id would lead to another decision from there, the address holds
the id of another line it began from. `nameIn` gives that id. A view that offers a line
beside a decision passes it with the choice, since only the view knows both.

If an address names a line and a decision that is not the line's, the line's own decision
is shown.

Load a note's lines whole and work out the chosen day from them. `read` takes no `as_of`
for a note, and dropping the lines that do not hold on the day would drop the first line,
and the decision's id with it.

Each view works these out from the lines it has loaded, and stores none of them. "The day"
is the date the server resolves `as_of` to, or today's date:

| Word | Rule |
|---|---|
| current | Started by the day, not replaced by it, and not past its own end. A line the server gives no `valid` range has always held |
| replaced | A line that replaces it had started by the day, even if this one had not: a correction can carry an earlier date. Until that line's note is loaded, the end the server gives this line stands in for its start |
| not yet | Starts after the day, and is not replaced by it |
| ended | Past its own end, with nothing in its place |
| unconfirmed | `#inferred` or `#hunch`, with no endorsement by a person that holds on the day. An endorsement counts when it names this line's id and this line's note: an id is unique only within a note. It can be in another note: ask `links` with `direction: "in"` for the line, as the Inspector does |
| beside the decision | Another line of the same note. The page says "Also in this note" and never "because": nothing in the data says that the line explains the decision |

Two lines can both be current, when both replace the same one and neither replaces the
other. Show both.

## 3. Actions

| Action | Keyboard | Selection afterwards | Focus |
|---|---|---|---|
| Choose a decision | `Enter` on it | `decision`, with `line` and `source` cleared | The panel's heading if the panel covers the item. Otherwise stays |
| Choose a line | `Enter` on it | `line`, with `source` cleared | The same |
| Open a source | `Enter` on it | `source` | The same |
| Go up | `Escape`, or the panel's Back button | One level up the path of section 1 | The item that opened the level just left |
| Return to the overview | The Overview button | `note`, `decision`, `line` and `source` cleared. `vault`, `folder` and `as_of` stay | The decision just left |
| Change the day | The date control | `as_of` | Stays |
| Correction written | `Cmd+Enter` or Append | `line` is the new line, in the same decision | The panel's heading, always: the draft's own controls are gone |

- Every action that changes the selection adds one history entry. The browser's Back
  restores the state before it. When that is up the path from where the person was, focus
  goes to the item that opened the level they left. Otherwise it follows the panel's rule.
- `Escape` closes an open menu, dialog or draft first, and the selection afterwards.
- Choosing what is already chosen changes nothing and moves focus to the panel's heading:
  the short way in for the keyboard when the panel stands beside the surface.
- Until the index catches up, a line just written is not in the answer of `read`. The view
  keeps it among its loaded lines from the answer of `note_append`, and adds it to
  `superseded_by` of the line it replaces, as the server will (`docs/ui/DESIGN.md`, section
  8.4). The selection and the decision then hold it at once.
- Going up from a source or a line does not move the map or scroll the list.
- If the item that should take focus is gone, focus goes to the heading of the surface.

## 4. When the address names something the page cannot show

| Case | The page |
|---|---|
| A vault, note, decision or line that is not in the data | Says "That is not in a vault you can read." and shows the nearest level above that it can. It says the same whether the item is missing or out of reach |
| A note with no `vault`, at a path that several vaults hold | Shows the overview and asks which one is meant (`docs/ui/DESIGN.md`, section 9). The answer adds `vault` to the address and keeps the rest of it (`searchInVault`) |
| A `decision` that means two in its note, as when both began elsewhere from lines with one id | Shows the note, with its decisions to choose from. A `line` in the address stays open. Its own decision is above it, as always; a line that is part of none has the note above it |
| A line that has not started on the chosen day | Keeps the selection and gives the start the line states, `valid.from`: "Starts on 20 Dec 2026, after the day shown". That is not its observation date, and no promise that it will hold: a line that starts earlier can have replaced it. On an earlier day it offers Return to now |
| An `as_of` the server refuses | Shows the server's words and keeps the last good day (`docs/ui/DESIGN.md`, section 8.1). The view gives `show` and `standingOf` that day. With no good day before it the page is at Now: `asOf` is `null` and `standingOf` gets today's date. The view puts the day it shows in the address in place of the refused one, in the same history entry, so Back and a reload show it again |
| A cited source that does not resolve | The citation shows its title and "This source is not available". It cannot be opened |
| A `source` that the line does not cite | Shows the line's evidence and says nothing |

A citation names its source by title or path, within the line's vault. The view turns it
into the path that `source` holds, from the vault's `sources` in `GET /api/graph`.

## 5. Check it

[`check/selection.test.mjs`](check/selection.test.mjs) runs the rules of sections 1 to 4
over answers captured from a real server, and compares the address with the Atlas's own
`url.ts`. Moving focus, and what the page says, are the view's part: the prototypes' checks
cover them. `README.md` has the command.
