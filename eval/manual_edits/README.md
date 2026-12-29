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
binds that location to the caller and resolved root path. Both runs check access and search again.
A changed note or a newly captured passage invalidates the selection. Discard
old output and rerun before acting, since separate calls cannot lock a snapshot.
The tool never syncs or appends. **Do not submit the draft to note_append.**
The locator tells you where to check the paste. For evidence, verify an immutable
copy under `sources/` and follow the workflow below. A new stamp identifies the
reviewer who writes the observation. The original paste remains unattributed.

### Export one cited proposal

**Can a fresh session find the missing marigold paragraph after a separate,
approved capture?** A plain preview lacks a citation the
[memory workflow](../../examples/memory-workflow/README.md) can check.
For export, supply the exact path of an immutable source in the same vault
and a unique message number. For example, the recovery test supplies
`sources/excerpts.md` containing this line among other messages.

```text
m2 The marigold stall opens at dawn.
```

Use an existing message or preserve an excerpt separately under an unused
source path and sync as below. A copy only establishes what the paste said.
The fixture's plain `sources/stall.md` has no message numbers. Never pass a
line number off as a message number. If you cannot provide a stable citation,
stop at the plain preview.

Supply `--source` and `--at` together only on a preview or export.
Giving them during a scan returns `invalid_source`.
Repeat the preview with the scan token and the citation. Check the proposed
wording, the paste and the source. Both locations include the vault, path,
inclusive line numbers and checksum. Use the resulting `export` value in the
second command. Keep both outputs private.

```sh
python3 eval/manual_edits/recover.py --binary rattle/rust/target/debug/exograph \
  --root myroot --as person:alex --vault org --note stall.md \
  --preview TOKEN --source sources/excerpts.md --at m2
python3 eval/manual_edits/recover.py --binary rattle/rust/target/debug/exograph \
  --root myroot --as person:alex --vault org --note stall.md \
  --export EXPORT_TOKEN --source sources/excerpts.md --at m2
```

Export checks access, both versions, the exact message and duplicate coverage
again. Pass the returned `draft` to the identified workflow client's
[`remember`](../../examples/memory-workflow/replay.py) in the same memory.
It proposes a `stated` fact in the original note. Both `asked` and `share`
are false. Show the writer, destination, exact line and citation and ask for
fresh consent to save and, for a shared vault, to share. Only that separate
client may apply those choices and append. The saved line cites the path and
message and carries the new writer's stamp. The paste locator and
`original_author: unknown` stay in the draft. The date defaults to today.

The tokens check for changes and convey no permission. The workflow client
checks the quote and destination itself but does not enforce the draft's
checksums. Re-export immediately before capture and discard the draft and
any consent if anything changed. A concurrent edit can still race the handoff.
After a write, sync and scan again. A captured match withholds a new export.

For manual capture, the same fields work with the
[terminal client](../../examples/capture/README.md). Here is the public
example. Check the shared destination and message before typing `yes`.
Keep private text out of shell history and process listings. Never evaluate
draft text as shell commands or replay an old command to retry a write.

```sh
python3 examples/capture/capture.py --binary rattle/rust/target/debug/exograph \
  --root myroot --as person:alex --vault org --note stall.md --category fact \
  --source sources/excerpts.md --at m2 -- 'The marigold stall opens at dawn.'
```

Both cited preview and export require a writable vault and plain text of
at most 2,000 characters. Plain preview only needs read access. Recovery
trims outer ASCII spaces on each line and joins wrapped lines with one space.
The source message must equal that text after its `m<number>` and one space.
Missing or ambiguous markers and mismatches return `invalid_source`.
Controls, wiki links, code anchors and observation metadata such as stamps
or citations can give `unsupported_text`. The server checks the actual append.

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
The recovery tests use isolated temporary homes and compare every file in the root
before and after each recovery invocation. They exercise a later-page citation,
changed text, denied reads, skipped files and incomplete responses. The export
test simulates consent in a separate workflow client, then opens a fresh session,
searches for the passage, verifies the exact line ID, writer and cited message
and checks that a repeat adds nothing.
