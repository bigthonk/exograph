# Can we rely on seeing no duplicate?

The [blind retry evaluation](../../eval/exploration_handoff/) asks whether
to consider retrying a write after losing its acknowledgement. One reason
to consider a retry would be a check that found no durable duplicate in a
particular trial. An empty search cannot establish that.

At the [source review step](../memory-workflow/WORKFLOW.md), decide which
reports must cover the question. After [looking up experiments](README.md),
use `absence.py` to check those reports under the same identity. Include
every required report, even one you cannot open. The helper reads sources
directly through local Exograph stdio. It makes no changes to the experiment
ledger and does not authorize a retry.

This check wants each report to match the whole window. When several
inspections each cover a part of it, use the [coverage check](COVERAGE.md).

## Try it

Use the temporary `root`, `work` and `EXOGRAPH_BINARY` from the
[offline setup](README.md#try-it-offline). From the repository root, put
this synthetic inspection in the team vault and read it as Jonas.

```sh
report="$root/vaults/team/maps/sources/retry.md"
printf '%s\n' '# Inspection' \
  '{"scope":"retry-17","finding":"duplicate","start":"2026-03-19T10:00:00Z","end":"2026-03-19T11:00:00Z","status":"complete","pages":2,"read":[1,2]}' \
  '{"scope":"retry-17","finding":"duplicate","start":"2026-03-19T10:00:00Z","end":"2026-03-19T11:00:00Z","observation":"absent"}' > "$report"
HOME="$work" "$EXOGRAPH_BINARY" sync --root "$root" --no-fetch
check_duplicate() {
  HOME="$work" python3 examples/negative-results/absence.py --root "$root" --as "$1" \
    --scope retry-17 --finding duplicate --source team/maps sources/retry.md \
    --start 2026-03-19T10:00:00Z --end 2026-03-19T11:00:00Z
}
check_duplicate person:jonas
```

The answer is `supported`. Follow the citations to the coverage on line 2
and the explicit check on line 3. Each gives the `vault`, path in `note`,
whole-file `checksum` and inclusive range in `lines`. Now a receipt arrives
late. Its event time falls inside the original window.

```sh
printf '%s\n' '{"scope":"retry-17","finding":"duplicate","at":"2026-03-19T10:40:00Z"}' >> "$report"
HOME="$work" "$EXOGRAPH_BINARY" sync --root "$root" --no-fetch
check_duplicate person:tomas
```

Tomas sees `contradicted` and the event on line 4 alongside the earlier
check, all at the new checksum. Stop relying on the absence. Check for
the saved decision before retrying.

## What the answer covers

Repeat `--source VAULT NOTE` for each required source. Use one inspection
per Markdown file under `sources/`, headed `# Inspection`, with one JSON
object per nonblank line with exactly the fields shown above.
Use a unique scope for the trial, including the system, population and
conditions being checked. Times are
UTC to the second, with the start included and the end excluded.

- **Supported** requires exactly one complete coverage record and one
  explicit `absent` observation in **each** report. Both must match the
  scope, finding and window exactly. `pages` is the positive number of
  expected pages. `read` must list each page from 1 through that total
  once. A single unpaged inspection uses `1` and `[1]`.
- **Contradicted** needs only one matching event in a readable report.
  This takes precedence even if another report is missing or a scan
  timed out. Events outside the window or for other findings or scopes
  do not count.
- **Unknown** means there is a gap and no visible counterexample. Examples
  include `status` of `timeout` or `restricted`, missing pages, malformed
  records, mismatched checks and zero events without an explicit check.
  Missing and inaccessible sources look alike. A report that does not
  fit one complete `read` (at most 2,000 lines and the server byte limit)
  supplies no evidence, even for events in the returned prefix. Check
  the JSON `status` even on exit 0. Invalid command syntax or failure to
  start a verified session stops the command. A source read error within
  a session counts as an unavailable report.

The helper trusts the supplied source list and recorded inspection. It
cannot detect an omitted source, prove a monitor worked or establish what
happened outside the chosen window. Use a trusted local machine, keep
output within the readers' permissions and sync after importing evidence.
Reads across reports are separate calls. Avoid concurrent edits and rerun
before relying on a past answer.

Run the example tests with `python3 -m unittest discover -s examples/negative-results -v`.
