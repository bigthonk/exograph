# Corrections that point at no line

- Date: 2026-12-25
- Decided by: the pull request that fixes issue #663 ("A correction that points at no
  line is accepted without a warning, and the old decision stays current"), filed by the
  integration checker; open to review there
- Status: in effect from that merge; contract sections 3.1, 3.2 and 4.4, and row 109

## Why

An assistant finds a decision in the vault `org` and writes the correction without
`vault`. The line goes to the person's private vault, where `[[Launch#^<line id>]]`
finds nothing. The answer looked like any other, so the assistant reported the decision
as corrected, while everybody else still read the old one as current. A mistyped line id
ended the same way.

## Decision

1. **The answer to `note_append` lists such lines under `unresolved`**, at both
   verbosities, while the writer still knows what it meant. Each entry has the number of
   the written line, the relation it was meant to have, and the pointer.
2. **It says where the line is, when the caller may read it there.** `elsewhere` names
   the notes that hold a line with that id, the first five by vault and path. A line
   that only an unreadable vault holds is answered for as one that is nowhere, so the
   member tells nobody of a vault they cannot read.
3. **The same rule as `read`.** An entry is there exactly when `read` gives the pointer as
   `resolved: false`. A supersedes, endorsed or contradiction line without any
   `[[Note Title#^<line id>]]` reviews nothing either, and has an entry without a pointer.
4. **The line is still written.** Refusing it was the other way. The contract accepts the
   line today, a pointer may name a line that a later write or a `git pull` brings, and a
   client that sends one now would start to fail.
5. **A write that landed never fails for this.** When the written lines cannot be read
   back, the member is left out.
6. **What a pointer finds does not change.** It still finds only lines of its own vault,
   and one that finds none is no edge.
7. **The original does not change** (`2026-12-23-freeze-the-original.md`). The difference
   is `exo_tools/19` in `fixtures/compat/differences.json`. The tool descriptions in
   `docs/contract/tools-v2.json` stay too: the original serves that same file.

Not part of this: a list of unresolved pointers on the Review page, for lines that were
written before or whose target changed later.

## Where to change it

`unresolved` in `rattle/rust/crates/exo_tools/src/note_append.rs` and
`rattle/rt/crates/exo_tools/src/tools/note_append.rt` makes the entries, and
`Gate::holders_of` of `exo_notes` and `exo_notes_gate_rt` finds the notes that hold a
line. `eval/mcp.py` checks the shape.
