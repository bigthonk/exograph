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

`folder` and `live` stay the Atlas's own and are kept. `folder` is dropped when the
vault changes, as the Atlas does now.

The deepest field set gives the level:

```
overview  >  note  >  decision  >  line  >  source
```

A field without the ones above it is ignored: a `line` needs its `note`, and a `source`
needs the `line` that cites it, so there is always somewhere to return to. An address with
only `note` works as it does today.

These are not selection and stay out of the address: hover, the camera, which technical
details are open, and a draft correction.

## 2. What a decision is

A decision is a set of lines joined by `superseded_by`, when the first of them has the
category `decision`. Its id is the id of that first line. A correction appends a line and
leaves the first one as it was, so a link to a decision still works after it changes and
opens on what holds now. A link with `line` stays on that line, even once it is replaced.

Each view works these out from the lines it has loaded, and stores none of them:

| Word | Rule |
|---|---|
| current | Started by the chosen day, not replaced by a line that had started by then, not past its own end |
| replaced | Replaced by a line that had started by the chosen day |
| unconfirmed | `#inferred` or `#hunch`, with no endorsement written by a person |
| beside the decision | Another line of the same note. The page says "Also in this note" and never "because": nothing in the data says that the line explains the decision |

Two lines can both be current, when both replace the same one and neither replaces the
other. Show both.

## 3. Actions

| Action | Keyboard | Selection afterwards | Focus |
|---|---|---|---|
| Choose a decision | `Enter` on it | `decision`, with `line` and `source` cleared | The panel, if it covers the item. Otherwise stays |
| Choose a line | `Enter` on it | `line`, with `source` cleared | The same |
| Open a source | `Enter` on it | `source` | The same |
| Go up one level | `Escape`, or the panel's Back button | The deepest field is cleared | The item that opened the level just left |
| Return to the overview | The Overview button | `note`, `decision`, `line` and `source` cleared. `vault`, `folder` and `as_of` stay | The decision just left |
| Change the day | The date control | `as_of` | Stays |
| Correction written | `Cmd+Enter` or Append | `line` is the new line, in the same decision | The panel's heading, which is the new line: the draft's own controls are gone |

- Every action that changes the selection adds one history entry. The browser's Back
  restores the state before it and moves focus by the same rule as going up.
- `Escape` closes an open menu, dialog or draft first, and the selection afterwards.
- Choosing what is already chosen does nothing.
- Going up from a source or a line does not move the map or scroll the list.
- If the item that should take focus is gone, focus goes to the heading of the surface.

## 4. When the address names something the page cannot show

| Case | The page |
|---|---|
| A note, decision or line that no answer holds | Says "That is not in a vault you can read." and shows the nearest level above that it can. It says the same whether the item is missing or out of reach |
| A line that has not started on the chosen day | Keeps the selection, says from which day the line holds, and offers Return to now |
| A cited source that does not resolve | The citation shows the title and "This source is not available". It cannot be opened |
| A `source` that the line does not cite | Ignored: the line's evidence is shown |

## 5. Check it

[`check/selection.test.mjs`](check/selection.test.mjs) runs the rules of sections 1 to 3
over answers captured from a real server. `README.md` has the command.
