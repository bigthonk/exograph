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

| Row      | From                                                              | When it is missing                                                |
| -------- | ----------------------------------------------------------------- | ----------------------------------------------------------------- |
| Applies  | `valid`, as the Atlas reads `as_of`: from inclusive, to exclusive | "Unknown: the line has no effective date and no observation date" |
| Observed | `date`, the observation date: when it was said or true            | "Unknown: no observation date on the line"                        |
| Stamp    | `written`, the stamp's date                                       | "None: when the line was written down is unknown"                 |

A line whose stamp is after the start of its range is marked **Backdated**, with the days
between when both are written as days. On the scrubber's day each side says whether it
applies, and whether its stamp is of that day or before, or after it. When a side applies
on a day before its stamp, the sheet says that the view of that day is what is now recorded
as applying then, not what had been written. A line with no stamp gets no such claim either
way. The buttons under the summary move the scrubber, through its own `onChange`, to the
days the pair names.

The range shown is the one the server gave, and the same one the day is held against. A
start or an end written as a month or a year stands for its first day, as validity dates
do everywhere. An explicit `@effective` end takes precedence over a replacement's start,
even if the dates on the line itself form an empty range. An explicitly empty range
never applied.

When a replacement sets the end, a line replaced before it would start never applied.
A line replaced on its first day was current only that day, as the Inspector says.
The scrubber excludes that line because `as_of` excludes the end date. It shows the
replacement if the replacement's own dates include that day.

A stamp that is a month or a year is held against a day only when the whole of it is
on or before that day, or the whole of it is after. Otherwise the sheet says that
it does not tell.

Words are marked on lines of up to 300 words whose text was read (marks of punctuation are
compared and not counted as words, up to 600 words and runs of punctuation together); otherwise both
lines are shown whole and the sheet says that nothing is marked.

A selected line that is part of no change is shown alone, with the same rows.

## Check the evidence for a decision (#1130)

In the Atlas, select the decision line, set the scrubber to the day you want to
review and open **Compare**. Under **Evidence** on each card, **Stamped by**
includes that day. **Stamped later** separates later citations even if their
effective dates are earlier. **Timing unknown** holds missing stamps and stamps
too coarse to tell. Empty groups are omitted. Move the scrubber or use a date
button to change the cutoff. **Now** returns to the line's own citations.

The stamp belongs to the line carrying the citation. An endorsement has its own
stamp and effective range. Tab to the original source and press Enter to read
the opening passage, then Escape to close it. On an endorsement, open the
numbered line in the Inspector or follow its source and use the message, page
or date shown alongside the name. The Inspector keeps the chosen day.

This comparison checks the first 20 incoming relations per line for direct
`endorses` pointers in the same vault. It does not infer support from shared
words, a replacement or material served to the author. A partial page or a
shortened answer is labelled. Use **Retry endorsements** after a failed request
to check the links and supporting lines again. Unavailable or changed lines
cannot be dated here. Only records visible to you now can appear. Missing evidence tells us
neither what a person saw nor whether they took reasonable care.

### Check same-day order (#1330)

In **Compare**, look above the cards for **Same-day order** when two or more
lines share a full stamp date. **Now** compares the two decision lines
alone. Choose a day to include endorsements. The
heading gives the shared stamp, even when it falls after your cutoff.
Tab to a line in the explanation and press Enter to inspect it on the chosen
day. Use Back to return.

Follow the references to see which line comes first. A replacement refers to
the line it supersedes. An endorsement of that earlier line leaves its order
relative to the replacement unknown, even when all three stamps match.
An endorsement pointing directly at the replacement identifies that version.
One endorsement may name both lines. The list order tells you nothing about
which reviewer acted first, when a line reached the vault or what anyone saw.
Only the references verified for these cards are compared. A vote with
a complete pointer list can rule out a second target even when other votes
are missing. When a second pointer could name that target but the reference
cannot be confirmed, it stays **unverified**. A shortened or changed
reference between the two decision lines can prevent checking their order.
The comparison says so and keeps independently verified votes visible.
Look under **Evidence** for details and retry failed checks there. A month, year,
observation date or effective date cannot establish a shared stamp day.

The keyboard test adds two endorsements to a temporary copy of the
[Harbor exercise](../../../eval/time_axes/README.md). The endorsement of
the €50 decision applies from 16 February but is stamped 10 March. It belongs
under **Stamped later** on 20 February and **Stamped by** on 10 March.
The other carries the same stamp and points directly at the €80 replacement.
To check this by keyboard at 360 pixels in local and hosted modes, run from
the repository root with the UI dependencies and Playwright Chromium installed.

```sh
ui/scripts/check-web.sh checks
EXOGRAPH_BIN="$PWD/target/portable/$(rustc --print host-tuple)/debug/exograph" \
  node ui/src/timeline/comparison-keyboard.mjs
```

## What it does not claim

It reads today's vault. A line edited since is shown as it reads today, a line removed
since is not there, and `valid.to` and
`superseded_by` are today's. A stamp is what a line says about when it was written down: a
typed stamp proves nothing about when a file reached the vault, so the sheet calls it a
stamp and never says that a line "was written" on or by a day. It never says what the
notes said on a day, only where the stamps of today's lines fall against it. A query for
what could have been known is specified, not built, in
[`docs/decisions/2026-12-23-knowledge-at-time.md`](../../../docs/decisions/2026-12-23-knowledge-at-time.md)
(#397).

## The address

`/atlas?vault=…&folder=…&note=…&line=…&compare=<before id>..<after id>&source=<path>&as_of=…`

- `compare` is `open` until a pair is named: the sheet then shows the change of the
  selected line, else of the decision in view (the selection contract's `decision`, the id
  of its first line), else the note's first. A line or a decision in view that is part of
  no change is shown alone. Opening a source, stepping to another change and choosing the
  note's change write both line ids. The Atlas keeps `decision` while the note and the
  line stay, so a change of day, or closing the sheet and opening it again, starts from
  the same decision. The decision in view is also written to `compare` at once, by its
  line id alone (`compare=<line id>`), in the same history entry. A line named alone
  stands for its change, or for itself when it is part of none. A replacement in another note is written as `<before id>..<after id>@<its note>`,
  since a line id is unique only within a note. A pair that is not among the note's
  changes is said to be missing: no other change is shown under its name.
- `source` is the selection contract's (`design/second-mind/SELECTION.md`): the path of the
  open source in the note's vault. A citation that names its source by title is written
  as cited, and replaced by the path once `read` has answered, in the same history entry.
  Which citation holds the open source is asked of the server, with a `read` of one line for
  each name cited on the sides shown: a title rebuilt from a source's first lines is not
  taken for it. The answers are kept for the note as it was read, and only while a source
  is open, and a source is read anew each time it is opened. A source that neither side
  cites is not shown, and its name stays in the address as written.
- Which citation a source was opened from (the side and its place in the list) is kept in
  the history entry's state, not in the address: it only says where the focus returns
  when two citations name the same source. An entry the Atlas writes with the same source
  open (a change of day) is given it again. An address opened without it takes the first.
- The comparison's own writes set these two parameters and leave every other one as it is.
  A change of day goes through the scrubber, which writes the address as the Atlas does on
  any of its own actions (`src/atlas/url.ts`), keeping the parameters the Atlas reads.
- When the vault, the note or the line changes, `compare` goes back to `open` and `source`
  is dropped; with no note selected the comparison is closed.
- Opened from the scrubber's button, the sheet takes the focus at its heading. Escape closes
  the open source, then the comparison, before the Atlas lets go of the line. Focus returns
  to the citation the source was opened from, and then to the button, also when the
  browser's Back closes them. The focus is not taken out of a field of the scrubber: its
  date field asks for the date typed there when it is left.

## Limits

- The before side is a line of the selected note. A replacement in another note of the same
  vault is read from there, and its card says which note that is. All such replacements of
  the note are read when the comparison opens, so that today, as the server's stamps give
  it, is the same for each of the note's changes. A line that replaces a line of another
  note is not paired from its own note: the sheet names that note, where the pair is shown.
  What a selected line replaces is read from its own `supersedes` pointers. Which note a
  pointer names is asked of the server, as for a citation, and never matched to a title
  here: a note can be named as another is titled. While the server has not answered, or
  cannot be asked, the sheet says neither "this note" nor "another". A line of this note
  that was not read, or that lost its details, is said to be so.
- A line marked as replaced by a line the server gives no id is said to be replaced, with
  no pair to show.
- A note longer than one `read` (2,000 lines) is compared over what was read, and the sheet
  says so: a change whose earlier line is further down is not listed. A replacement
  further down, of a line that was read, is read from its own lines.
- A saved view (`src/saved-views`) is of the map: it holds no comparison, and opening one
  closes the sheet.
- While the sheet is open the map and its panels are inert. Close it to choose another note
  or line; the next and previous change are in the sheet.
