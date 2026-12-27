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

## Preview a missing paragraph

Before copying or writing anything, run [recover.py](recover.py) from the repository
root with the portable build below. Use your own configured person, one exact vault
and the path of the note that contains the paste. As with `exograph call --as`, this
is for a trusted local operator with access to the root.

```sh
python3 eval/manual_edits/recover.py --binary rattle/rust/target/debug/exograph \
  --root myroot --as person:alex --vault org --note stall.md
```

The JSON lists line spans without printing the note, its path or any author.
For the fixture, the one passage at `[6, 6]` has `search` set to `missing` and
`evidence` set to `none`. The title, the source copy and the pasted bullet on
line 10 cannot establish a recorded write. To review **only** that passage, repeat
the command with its `preview` value. The output now contains private text.

```sh
python3 eval/manual_edits/recover.py --binary rattle/rust/target/debug/exograph \
  --root myroot --as person:alex --vault org --note stall.md --preview TOKEN
```

The draft quotes the passage, marks the original author `unknown` and locates
the paste by vault, path, inclusive lines and whole-note checksum. The token
binds that location to the caller. Both runs check access and search again.
A changed note or a newly captured passage invalidates the selection. Discard
old output and rerun before acting, since separate calls cannot lock a snapshot.
The tool never syncs or appends. **Do not submit the draft to note_append.**
The locator tells you where to check the paste. For evidence, verify an immutable
copy under `sources/` and follow the workflow below. A new stamp identifies the
reviewer who writes the observation. The original paste remains unattributed.

### What the check can establish

- Detailed `read` supplies contiguous plain lines. Between initial `---` and a
  closing `---` or `...`, the scanner skips individual lines for the lowercase
  Exograph fields `title`, `type`, `author`, `derived` and `created`, even when
  indented. It keeps prose labels such as `Note:` and `Summary:`. Custom fields
  and wrapped values may also appear as candidates. It skips fenced blocks,
  indented code and lines starting with common
  heading, list, quote or table markers. It is a heuristic for prose and does
  not parse nested Markdown. A complete empty list means no eligible paragraphs.
- A paged `.` regex search of `scope: ["notes"]` in this vault keeps paragraph
  text out of command arguments. `indexed` requires hits at the actual lines.
  Only `missing` passages with `none` for evidence get tokens.
- `captured` means a matching canonical observation anywhere in that vault with
  provenance, a recorded author, a write ID and a resolved citation, undrifted
  anchor or explicit owner reason. An exact cited match with missing records
  or unresolved evidence is `unverified` and also withheld. The comparison
  collapses whitespace and preserves case. It misses paraphrases and noncanonical
  token order. It cannot prove a citation supports a claim or that a past
  observation is still current.
- Exit 1 with `unavailable` means the requested data could not be read or
  validated, including denied access. On `stale`, discard the token and scan
  again. If a fresh scan still reports `stale`, check for concurrent edits
  and refresh the index separately with `exograph sync --root myroot --no-fetch`.
  `incomplete_read`, `incomplete_status` or `incomplete_search` withhold all
  drafts. Limits include 2,000 note lines, 100 pages of 100 hits, 30 seconds per
  call, response cuts and partial results. Skipped files or rejected author
  records in **any** vault visible to the caller also stop the check because
  `status` aggregates them. Treat errors as unknown coverage.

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
python3 eval/manual_edits/recover_test.py --binary rattle/rust/target/debug/exograph
```

The check uses MCP over stdio and offline sync. It verifies file bytes, exact
hits, attribution, counts and pointers, then deletes the temporary index and
checks the answers again in a fresh session. No model or API key is needed.
The recovery tests use isolated temporary homes, compare every file in the root
before and after each invocation, and exercise a later-page citation, changed
text, denied reads, skipped files and incomplete responses.
