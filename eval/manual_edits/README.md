# Will a pasted paragraph show up in search?

**Yes under `sources/`.** Elsewhere in a vault, `read` still returns the paragraph,
but notes search matches titles and observation lines. **Hand edits are unsupported.**
Exograph cannot tell who pasted a line.

The runner copies the same [Markdown](fixture/stall.md) to two paths in a temporary
vault. Here is every match for `marigold` before the edit. Line numbers start at 1.

| Where | What detailed `read` returns | Search hit | Author |
| --- | --- | --- | --- |
| `sources/stall.md` 6, 10, 11 | Plain text, even the two `- [fact]` bullets | All three | None |
| `stall.md` 6 | The same paragraph | No | None |
| `stall.md` 10 | Pasted fact with no provenance or evidence | Yes | `agent:scout`, implicit |
| `stall.md` 11 | Fact with provenance and an unsourced reason | Yes | `agent:scout`, implicit |
| [`review.md`](fixture/review.md) 1 | Endorsement of both facts | Yes | `agent:unknown`, implicit |

A search for `kiosk` finds both copies by title, without a line span or author.
It also finds the literal `title: Kiosk hours` on line 2 of the source alone.

The unstamped facts [inherit `author: scout`](../../docs/CONTRACT.md#42-lines)
from the note. The review has no frontmatter author. None of these lines has
a write ID. `status` counts three notes, three observations and one defect.
The missing provenance and evidence on line 10 account for that defect.
A missing stamp alone does not.

Changing **dawn** to **noon** on derived line 10 changes its content-based line ID.
Search now finds `dawn` only in the source and `noon` only on derived line 10.
On the review, `read` reports `resolved: false` for the opening time. The closing
time still resolves. The defect count stays at one.

## Bring in Markdown and record a fact

1. Keep the original. [Copy the Markdown](../../docs/GUIDE.md#bringing-existing-notes-in)
   into `sources/` in the intended vault under an unused name, then run
   `exograph sync --root myroot --no-fetch`. Treat the copy as immutable.
2. Check the source with `read`. Alex confirms **dawn** and
   [writes as a person](../../docs/GUIDE.md#writing-as-a-person) with
   `exograph call --root myroot --as person:alex note_append` and the JSON
   below as one argument. This example uses the shared `org` vault. For an
   existing derived note, substitute its current `read.loc.checksum`.

```json
{
  "vault": "org",
  "note": "stall.md",
  "expected_checksum": "<checksum of stall.md>",
  "observations": [{
    "category": "fact",
    "text": "The marigold stall opens at dawn.",
    "provenance": "stated",
    "sources": [{"title": "sources/stall.md"}]
  }]
}
```

For a new derived note, supply `title` instead of `expected_checksum`. After
the CLI write, run `exograph sync --root myroot --no-fetch` again to refresh
the index. In this example the append adds line 12 with `author.origin` set to `record`, a write ID
and a resolved citation. Search finds the new fact alongside the old one.
The earlier bytes, implicit credit, defect and broken pointer remain. A reviewer
can cite the new line ID in a fresh endorsement.

A plain `fact` leaves both opening times on record without marking either as
replaced. To mark **noon** as replaced, use category `supersedes` instead and
include a [pointer](../../docs/CONTRACT.md#44-line-ids-and-pointers) in the text
using the **current** ID of line 10, such as `[[stall.md#^<line id>]]`.

## Run the check

From the repository root with Python 3.9+ and the portable Rust build, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 eval/manual_edits/run.py --binary rattle/rust/target/debug/exograph
```

The check uses MCP over stdio and offline sync. It verifies file bytes, exact
hits, attribution, counts and pointers, then deletes the temporary index and
checks the answers again in a fresh session. No model or API key is needed.
