# The code view, and which linked lines still stand

The Atlas shows an indexed repository as tiles, one level at a time, with the details of the
place beside them (`CodeView.tsx`, `CodeDetails.tsx`, design spec 8.1). This note covers one
part of the details of a symbol: what **Linked notes** says of each note line that links to
the symbol, after the code or the note has changed.

## Use it

Nothing is switched on. Open a symbol the way you already do:

1. On the Atlas, choose a repository under **Repositories** and go down its tiles to a file
   and a symbol, or type a name in **Find code**. A search for notes that finds none
   offers the symbol too.
2. Read **Linked notes** in the panel beside the tiles. Each row is one note line with a
   `code://` anchor to this symbol, or to lines of it.
3. Follow the link of a row to the line in the Inspector, or the link under **Replacement**
   to the line that replaced it. The Inspector shows the whole chain of replacements.

Under the words of each line the panel says two things, and keeps them apart.

| It says                                                  | From                                                            | It means                                                                                          |
| -------------------------------------------------------- | --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| Whether a newer line replaces this one, and a link to it | `read` of the note line at `detailed`: `superseded_by`, `valid` | What the notes say now. `superseded` marks a line that was replaced by today.                     |
| How the code compares with the version the line cited    | `drift` of the anchor, as `links` gave it                       | The bytes are the same, or they are not. `anchor unchanged` is not a check of what the code does. |

A link shows that a line refers to the code. No sentence in the panel says that the code
does what a line asks, did so once, or stopped doing so: nothing the server answers can
show that. A commit that is reverted leaves the code as an older line cited it, and the
panel then says `anchor unchanged` beside a rule that was never put in place.

## What a row can say

- **Replaced.** The `superseded` mark, the day (`Replaced on 2026-03-10.`), and the lines
  that replace it under **Replacement**, each with its note, vault, words and its own dates.
  When a replacement was replaced too, its row says so: open it to follow the chain.
- **Replaced later.** A replacement dated after today is listed, and the line is not
  marked: it holds until then.
- **Not replaced.** `No newer line replaces it, among the notes you can read.` The server
  lists only replacements in vaults you read.
- **Not known.** The note could not be read, the line is not where the index placed it,
  the answer was cut short, or the server shortened the line's record. The row says which,
  and never says that nothing replaces the line.
- **Not checked yet.** Past the first eight rows, **Check this line** asks.
- **A replacement that cannot be read.** The row says that one is recorded. It shows no
  name, no words and no link of it.
- **The code.** One sentence when the cited code changed, is gone, could not be compared,
  or when the line was replaced. When `links` did not give the line's anchor, the row says
  that the comparison was not listed.

The sentences about dates are the Inspector's (`standing` in `../../provenance`), so both
views say the same of one line.

## Limits

- Only the panel of a symbol asks. The lines linked to a file, a directory or a repository
  are listed as before.
- One `read` for each row, eight rows at once, and one for each of the first three lines
  that replace a row's line. The rows read again when the memory changes. A failed read has
  **Try again**, and never hides the definition, its text or the references.
- Only direct replacements are read. The panel does not follow a chain to its end.
- A line is found by its vault, note and line id. Two notes of one path in two vaults are
  two rows, and every link carries the vault.
- Anchors into another repository are left out, also when it has the same path and symbol
  name. Inside one file, two definitions of one name both list an anchor that names them:
  the panel does not tell which of them the anchor means.
- The view asks `links` for 200 anchors of a file. When there are more, the panel says so,
  and the rows shown are a part.
- A pointer to a line in another vault does not resolve (contract 4.4), so the old line is
  shown as not replaced. That is what the server holds, not a finding about the other
  vault.
- The code and its links are shown as they are now, whatever day the map shows.
- Whether code follows a rule is not answered here. Read the code, or run its tests.

## Check it

From `ui/`:

```sh
npm test -- src/atlas/code
```

`standing.test.tsx` renders the three cases of issue 1374 in one panel, on invented notes:
an unchanged symbol whose rule was corrected, a rule that stands over code that changed,
and a replacement the reader cannot open. `test-server.ts` is the fake index and vault.
