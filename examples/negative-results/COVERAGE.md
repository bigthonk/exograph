# Do several inspections add up to "nothing happened"?

A long investigation rarely has one inspection. Three people each check an
hour, and the decision needs all three hours. The [single-report check](ABSENCE.md)
wants each report to match the whole window, so it answers `unknown` whether
the three hours meet or leave a second between them. `inspection_coverage.py`
reads the reports together and says which part of the interval they cover.

Use it where you would use the single-report check: after the
[source review step](../memory-workflow/WORKFLOW.md) and after
[looking up experiments](README.md), under the same identity. List every
report of the investigation, including one you cannot open. The helper only
reads. It never writes to the experiment ledger and does not authorize a retry.

## Try it

Use the temporary `root`, `work` and `EXOGRAPH_BINARY` from the
[offline setup](README.md#try-it-offline). From the repository root, write
three synthetic reports, one for each hour, and ask about all three hours.

```sh
same='"population":"retry-17 on shard a","finding":"durable duplicate","method":"ledger scan after rebuild"'
report() {
  printf '%s\n' '# Inspection' \
    "{$same,\"start\":\"$2\",\"end\":\"$3\",\"status\":\"complete\",\"pages\":1,\"read\":[1]}" \
    "{$same,\"start\":\"$2\",\"end\":\"$3\",\"observation\":\"absent\"}" \
    > "$root/vaults/team/maps/sources/$1.md"
}
covered() {
  HOME="$work" "$EXOGRAPH_BINARY" sync --root "$root" --no-fetch > /dev/null
  HOME="$work" python3 examples/negative-results/inspection_coverage.py --root "$root" --as "$1" \
    --population 'retry-17 on shard a' --finding 'durable duplicate' \
    --method 'ledger scan after rebuild' \
    --start 2026-03-19T10:00:00Z --end 2026-03-19T13:00:00Z \
    --source team/maps sources/scan-10.md --source team/maps sources/scan-11.md \
    --source team/maps sources/scan-12.md
}
report scan-10 2026-03-19T10:00:00Z 2026-03-19T11:00:00Z
report scan-11 2026-03-19T11:00:00Z 2026-03-19T12:00:00Z
report scan-12 2026-03-19T12:00:00Z 2026-03-19T13:00:00Z
covered person:jonas
```

The answer is `supported`, with one `covered` window from 10:00 to 13:00 and
nothing under `uncovered`. Each window starts where the one before ended.
Now suppose the second scan started a second late.

```sh
report scan-11 2026-03-19T11:00:01Z 2026-03-19T12:00:00Z
covered person:tomas
```

Tomas sees `unknown`. `uncovered` names the window from `11:00:00Z` to
`11:00:01Z` with `"seconds": 1`. All three reports still count, and no
report says what happened in that second. Close the gap again, then let a
receipt arrive late with an event time inside the second hour.

```sh
report scan-11 2026-03-19T11:00:00Z 2026-03-19T12:00:00Z
printf '%s\n' "{\"population\":\"retry-17 on shard a\",\"finding\":\"durable duplicate\",\"at\":\"2026-03-19T11:40:00Z\"}" \
  >> "$root/vaults/team/maps/sources/scan-12.md"
covered person:tomas
```

The answer is `contradicted`. `conflicts` cites line 4 of `scan-12.md` and
names `scan-11.md` under `inside`: that report covered 11:40 and saw nothing.
The coverage is still complete. Stop relying on the absence.

## What a report is

One inspection per Markdown file under `sources/`, headed `# Inspection`,
with one JSON object per nonblank line. Times are UTC to the second. A
window includes its start and excludes its end, so `11:00:00Z` may end one
window and start the next. A report has three kinds of line.

| Line | Fields, exactly |
| --- | --- |
| Coverage record | `population`, `finding`, `method`, `start`, `end`, `status`, `pages`, `read` |
| Negative observation | `population`, `finding`, `method`, `start`, `end`, `"observation": "absent"` |
| Positive observation | `population`, `finding`, `at` |

`status`, `pages` and `read` mean what they mean in the
[single-report format](ABSENCE.md#what-the-answer-covers). That format has
a `scope` and no `method`, so each helper reads the other's reports as
malformed. Name the population, finding and method the same way in every
report and in the question. They are compared as exact text.

## What the answer covers

A report **counts** when it holds exactly one complete coverage record and
exactly one negative observation for the same window, its population, finding
and method equal the question, and its window reaches into the interval. Only
the part inside the interval counts. Two short inspections at the ends of an
interval cover those two windows and nothing between them.

| In the answer | Meaning |
| --- | --- |
| `covered`, `uncovered` | The interval split into windows that some counted report covers and windows that none does, with the length of each gap in seconds |
| `overlaps` | Windows that more than one counted report covers, with those reports. A second report of a covered window closes no gap. Equal checksums are copies of one report |
| `conflicts` | Each positive observation inside the interval, and under `inside` the counted reports whose window holds that instant |
| `reports` | Every listed source in order, with `use` and `reason`, and its stated `window` when it has exactly one |
| `citations` | The `vault`, `note`, whole-file `checksum`, inclusive `lines` and `kind` of each line the answer rests on or sets aside |

- **Supported** needs every second of the interval covered, no positive
  observation and nothing missing. The command exits 0 only then.
- **Contradicted** needs one positive observation for the population and
  finding inside the interval, in any listed report that was read whole. The
  method and window of that report do not matter, and neither do gaps
  elsewhere. An event at the end of the interval is outside it.
- **Unknown** is everything else. The command exits 1 for unknown and
  contradicted, with the answer on standard output. Invalid arguments exit 2.
  A session that cannot start exits 1 with no answer.

A report with `use` set to `excluded` adds no coverage. It may be about
another population, finding or method, lie outside the interval, record a
`timeout`, a `restricted` scan or a missing page, lack its one negative
observation, or name more than one window. If other reports cover its
window, the answer can still be `supported`.

Missing data is different, because it could hold a positive observation.
A source with `use` set to `unavailable` was absent, not readable by this
identity, or did not fit one complete `read` (2,000 lines and the server
byte limit). The first two cases give the same answer. A report with a
`malformed line` has a line that is none of the three kinds. Either keeps
the answer at `unknown` however much the other reports cover.

## Withdrawn inspections

Record the measurement that rests on a report in the experiment ledger, and
withdraw it there, as the [README](README.md#withdraw-one-measurement)
describes. Cite the report in the measurement's `sources`. This helper reads
that ledger in the report's own vault through `lookup` and changes nothing.

| Ledger of the report's vault | Coverage | Positive observations |
| --- | --- | --- |
| No current measurement cites it, or none has a current withdrawal | counts | count |
| Every current measurement that cites it is `invalidated`, and was recorded at the checksum read now (`withdrawn`) | excluded | excluded, cited as `withdrawn event` |
| Any other current withdrawal (`withdrawal not settled`) | excluded | count |
| The ledger cannot be read or decoded, one of its lines does not match its line ID, or no ledger is served while `status` counts a skipped file (`withdrawals could not be checked`) | excluded | count |

Nothing in a `withdrawn` report counts, a malformed line included. A
withdrawn hour is a gap until another complete inspection covers it. A
withdrawal reaches every report its measurement cites, so record one
measurement for each inspection. Superseded measurements and superseded
reviews are history, as they are for `lookup`. `withdrawals` gives the
measurement, its assessment, its pinned revision and the review line IDs.

The server skips a note over 8 MiB and a symbolic link, and answers for
them as for an absent note. A vault without a ledger therefore counts only
while `status` reports no skipped file in the vaults this identity reads.

The ledger knows a report by its path. A copy of a withdrawn report under
another name counts again, so list a report only when it records an
inspection of its own.

## Limitations

- The helper trusts the supplied source list and the recorded inspections.
  It cannot detect an omitted report, prove that a scan saw what it claims,
  judge whether two methods are equivalent or tell whether a withdrawal was
  justified. It says nothing about time outside the interval.
- It reads withdrawals only from `experiments/negative-results.md` in the
  vault that holds the report. A report nobody recorded there cannot be
  withdrawn. Remove it from the list and say so in the decision.
- Each report is one read. The ledger and the revisions of the sources it
  cites are further reads. Avoid concurrent edits, sync after importing
  evidence and run the command again before relying on an earlier answer.
- Use a trusted local machine and keep the output within the readers'
  permissions. The answer names the listed sources. For a source this
  identity cannot read it gives no checksum, window or line.

Run the example tests with `python3 -m unittest discover -s examples/negative-results -v`.
