# How a decision changed: the scrubber's comparison

**Evaluation question (#417).** What did we believe then, and when did we learn otherwise?

The case is the late correction of [`eval/time_axes`](../../../eval/time_axes/README.md)
(#396): a refund limit of 50 euros from 2 February 2026, raised to 80 from the 16th on a
call on the 13th, and written down only on 10 March. Its question `known-feb-20`, "On 20
February, which refund limit did the notes give for that day?", has no tool that answers
it: `as_of: 2026-02-20` gives 80, which nobody had written by then.

On `26e55b409` the Atlas at 20 February lists one refund-limit line of the note, the 80
euro one (and the courier line, which is not about the limit). The 50 euro line is
filtered out of that day, so no pair is shown, and nothing says that the line shown carries
a stamp later than the day in view. `comparison.e2e.test.tsx` fails there at its first
step: there is no Compare button.

```sh
cd ui && npm test -- src/timeline
```

## What it shows

**Compare**, in the scrubber, opens the selected note's changes as a sheet over the map. A
change is a line and one of the lines in its `superseded_by`. Each side has its words (those
that differ are marked), its author, what it cites, and three dates that are never merged:

| Row     | From                                                              | When it is missing                                                |
| ------- | ----------------------------------------------------------------- | ----------------------------------------------------------------- |
| Applies | `valid`, as the Atlas reads `as_of`: from inclusive, to exclusive | "Unknown: the line has no effective date and no date it was said" |
| Said    | `date`, the observation date                                      | "Unknown: no date on the line"                                    |
| Stamp   | `written`, the stamp's day                                        | "None: when the line was written down is unknown"                 |

A line whose stamp is after the start of its range is marked **Backdated**, with the days
between. On the scrubber's day each side says whether it applies, and whether its stamp is
of that day or before, or after it. When a side applies on a day before its stamp, the sheet
says that the view of that day is what is now recorded as applying then, not what had been
written. A line with no stamp gets no such claim either way. The buttons under the summary
move the scrubber, through its own `onChange`, to the days the pair names.

The range shown is the one the server gave, and the same one the day is held against. A
range that ends on or before its start holds no day: the line never applied, and no start
is claimed for it. A stamp that is a month or a year is held against a day only when the
whole of it is before or after that day; otherwise the sheet says that it does not tell.

A selected line that is part of no change is shown alone, with the same rows.

## What it does not claim

It reads today's vault. A line edited or removed since is not there, and `valid.to` and
`superseded_by` are today's. A stamp is what a line says about when it was written down: a
typed stamp proves nothing about when a file reached the vault, so the sheet calls it a
stamp and never says that a line "was written" on or by a day. It never says what the
notes said on a day, only where the stamps of today's lines fall against it. A query for
what could have been known is specified, not built, in
[`docs/decisions/2026-12-23-knowledge-at-time.md`](../../../docs/decisions/2026-12-23-knowledge-at-time.md)
(#397).

## The address

`/atlas?vault=…&folder=…&note=…&line=…&compare=<before id>..<after id>&source=<path>&as_of=…`

- `compare` is `open` until an action names a pair. Opening a source, stepping to another
  change and choosing the note's change write both line ids. A replacement in another note
  is written as `<before id>..<after id>@<its note>`, since a line id is unique only within
  a note.
- `source` is the selection contract's (`design/second-mind/SELECTION.md`): the path of the
  open source in the note's vault. A citation that names its source by title is written
  as cited, and replaced by the path once `read` has answered, in the same history entry.
  An open source that no citation on show is known to name, as after a reload when its
  title is not in its first lines, is shown under the pair, with any failure to read it.
- The comparison writes these two parameters and leaves every other one as it is. The Atlas
  keeps both (`src/atlas/url.ts`). When the vault, the note or the line changes, `compare`
  goes back to `open` and `source` is dropped; with no note selected the comparison is
  closed.
- Escape closes the open source, then the comparison, before the Atlas lets go of the line.
  Focus returns to the citation the source was opened from.

## Limits

- The before side is a line of the selected note. A replacement in another note of the same
  vault is read from there; a line that replaces a line of another note is not paired from
  its own note.
- A note longer than one `read` (2,000 lines) is compared over what was read, and the sheet
  says so.
- While the sheet is open the map and its panels are inert. Close it to choose another note
  or line; the next and previous change are in the sheet.
