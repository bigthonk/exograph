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
show that. `anchor unchanged` says only that the bytes are those of the commit the line
pinned. When a change was made and then reverted, the bytes can again be those of a line
written before the change, and the panel shows `anchor unchanged` beside a rule the code
may never have followed.

## What a row can say

- **Replaced.** The `superseded` mark, the day (`Replaced on 2026-03-10.`), and the lines
  that replace it under **Replacement**, each with its note, vault, words and its own dates.
  The day is the one the server set as the line's end. For a line with an end of its own it
  is the earliest start among the replacements that were read.
  When a replacement was replaced too, its row says so: open it to follow the chain.
- **Replaced later.** A replacement that starts after today is listed, and the line is not
  marked: it holds until then. The day comes from the replacement's own record where that
  was read. When it could not be read and the line has an end of its own, the replacement
  counts as started.
- **Not replaced.** `No newer line replaces it, among the notes you can read.` The server
  lists only replacements in vaults you read.
- **Not known.** The note could not be read, the line is not where the index placed it,
  the answer was cut short, or the server shortened the line's record. The row says which,
  and says neither that nothing replaces the line nor that it is current. A shortened
  record that shows a replacement that has started still says that the line was replaced.
  It names the day only where the server set it as the line's end: of a shortened list, the
  earliest replacement may be missing.
- **Not checked yet.** Past the first eight rows, **Check this line** asks.
- **A replacement that cannot be read.** The row says that one is recorded. It shows no
  name, no words and no link of it. When a replacement that was shown can no longer be
  read, the next reading takes it off the page.
- **The code.** One sentence when what the line cited changed, is gone, could not be
  compared, or when the line was replaced. It names what the server compared: the symbol,
  the cited lines, or the whole file. Only the file is compared for an anchor to a file, and
  for a symbol the server could not parse. The row then says so, also when the file is
  unchanged, and when the file changed it says that the symbol may be as it was. A line
  that cites the place more than once gets one row. All its anchors that can be why it is
  listed count: those that point at the symbol and, for a line the server lists as citing
  its lines, those to the file or to lines that have moved. When their results differ the
  row shows no chip and says that the comparisons differ. When no anchor tells, the row says
  that the comparison is not known.

The sentences about dates are the Inspector's (`standing` in `../../provenance`), so both
views say the same of one line. All rows count from one day: the reader's, or the next one
where a line the server dated in any row shows that its day is ahead. The day is taken from
the clock again for all rows whenever one of them reads.

## Limits

- Only the panel of a symbol asks. The lines linked to a file, a directory or a repository
  are listed as before.
- One `read` for each row, eight rows at once, and one for each of the first three lines
  that replace a row's line. A row is read again when the memory changes, and its last
  answer stays until the new one arrives. The new one then replaces it whole, also when it
  is a failure. A change that comes while a row is being read is not lost: when no row is
  reading any more, the schedule the views share is asked for one more reading, and it keeps
  the gap between readings, a wait the server asked for, and a hidden page. When reading the line itself failed, the row
  waits for **Try again**, which reads the whole row again. When the server refused a
  read and asked for time, the schedule is told at once. Until that time is over, or an hour
  at the most, no view on the page reads again by itself, and no row asks for a line that
  replaces another. Such a row still shows a replacement that the read of its own line gave
  with it: one in the same note, when the whole note was read. Of any other it says that
  the line was not asked for and how long the wait still is, and **Try again** works once
  the wait is over. The server's message is shown only in the row whose read was refused.
  Nothing of it is kept, only the time: the wait lasts over a sign-in in the same tab, and
  what the server answered one person is not shown to the next. No failed read hides the
  definition, its text or the references.
- The part of a row that asks is fetched when a symbol with linked lines is first shown, so
  that the map does not carry it (`RowStanding.tsx`). If it cannot be fetched, each row says
  so, and that it is not known whether a newer line replaces its line. It still says how the
  code compares. The rest of the panel does not wait for it.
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
