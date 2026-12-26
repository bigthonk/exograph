# Which decisions need another look?

Mara chose a 30-second wait between webhook retries. Does the client
still do that? Start at the project root, with no note names. The review
lists the decisions to check and puts the code they cite beside the code
at the indexed head.

## Try it offline

From the repository root, with Python 3.9+, Git 2.29+ and Cargo, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
work=$(mktemp -d)
python3 examples/drift-review/sample.py "$work/edit"
python3 examples/drift-review/review.py --root "$work/edit" --as person:ines

python3 examples/drift-review/sample.py "$work/rename" --revision renamed
python3 examples/drift-review/review.py --root "$work/rename" --as person:ines
```

The sample uses the [seven-commit history](../../demo/decision/) and a
[second note](delivery.md) with several pins. Each sample needs a new
directory. It seeds a local mirror and runs `sync --no-fetch`. After the
build, no network, credentials, model or running server is needed. Both
scripts take `--binary PATH` for another build.

| Group | At `doubled` (default) | At `renamed` |
| --- | --- | --- |
| Changed | The runbook's lines shifted. In `retries.md:13`, the fixed wait at lines 6–7 became exponential backoff at lines 12–14. | The runbook's lines still differ. |
| Missing (`gone`) | None | The original name `retry_delay` is missing. A rename and a deletion can look the same. |
| Unresolved | One repository is unknown and one commit is missing. | Both pins still lack a comparison. |

Drift asks for review. Even a docstring edit can trigger it. A line
pin compares the same line numbers, which may now hold unrelated text.
A symbol pin follows the same qualified name in the same file. Check
the comparison basis. If parsing fails or a file is too large, a symbol
or line comparison can fall back to the whole file (`blob`). An unrelated
edit can then trigger review. The review never guesses a successor.
An unresolved pin can still have a readable current location.

## Look for a move

Add `--find-moves` to the same review command. Try the two samples below
with the temporary directory from above.

```sh
python3 examples/drift-review/sample.py "$work/shift" --revision shifted
python3 examples/drift-review/review.py --root "$work/shift" --as person:ines --find-moves
python3 examples/drift-review/sample.py "$work/move" --revision moved
python3 examples/drift-review/review.py --root "$work/move" --as person:ines --find-moves --json
```

At `shifted`, the runbook's lines 6–7 reappear at lines 12–13. At
`moved`, the module description survives in `delivery.py`. The function
changed both name and body, so the review finds no match for it.
The original anchor, drift group and replacement links stay as they
were. Only a person can decide what to cite next.

For each drifted pin the client asks `history log` for the first-parent
changes from the pin to the indexed head shown in the row. It uses
`read` at that exact head for the surviving paths in those changes.
All calls use the same root and identity. The extra `moves` field in
JSON gives a status, a reason and up to five candidates in path order.

| Status | What to check |
| --- | --- |
| `candidate` | One identical file, span of whole lines or symbol with the same qualified name and text. Common lines can coincide. Copies outside the changed paths are invisible. |
| `uncertain` | Several matches could be copies, or a symbol with the same name has different text. Check the diff against the pin. |
| `no_match` | No such match in the changed files. This cannot prove deletion. Edited line and file pins, renamed symbols and symbols missing from the parser's outline can be missed. |
| `unavailable` | The pin or comparison is unavailable. This includes whole commits, blank pins, shallow or disconnected history, unreadable files and exceeded scan limits. |

The scan requires a complete interval of at most 50 commits, at most
24 surviving changed paths and complete text within 2,000 lines per
read. Check each row's status separately from the page's `incomplete`
flag. Each candidate gives the new location and a diff against
`pinned.loc`'s revision, with line numbers relative to the compared
excerpts. Identical text has an empty diff. Diffs stop at 20 lines
and 200 characters per line and flag any shortening.

Run `python3 examples/drift-review/test_moves.py` for the offline
comparison with the ordinary review, including copies and a depth-one clone.

## Record a correction separately

If you agree with Theo after inspecting the change at `doubled`, read
[his correction](../../demo/decision/correction.json), then append it
to the disposable sample with the existing write tool.

```sh
bin=rattle/rust/target/debug/exograph
"$bin" call --root "$work/edit" --as person:theo note_append "$(cat demo/decision/correction.json)"
"$bin" sync --root "$work/edit" --no-fetch
python3 examples/drift-review/review.py --root "$work/edit" --as person:ines --path retries.md
```

The original decision stays in the review with the same drift and a
new `superseded by` citation to line 14. Only an explicit replacement
adds that link. On your own root, use the decision's vault, note and
checksum from `--json`, write the reason and evidence, and point a
`supersedes` observation at `[[Note Title#^line_id]]`. Check the
[replacement dates](../../docs/CONTRACT.md#44-line-ids-and-pointers)
before deciding what holds today.

## Review your own indexed root

```sh
python3 examples/drift-review/review.py --root myroot --as person:alex --limit 10 --json
```

- The client makes one detailed notes `search` for `code://` in
  `[decision]` lines across the caller's readable vaults. Use `--vault`
  and `--path` (a note path or glob) to narrow the project. Each
  parsed anchor with drift other than `none` gets a row. The counts
  are anchors, so a decision may appear more than once.
- By default the only other calls are `read` with the exact anchor and, where
  possible, the same target at the head from that drift response.
  File pins show file contents and whole-commit pins show commit diffs.
  The client never syncs, fetches or writes. JSON includes full note
  locations, author records, dates, replacement links and code excerpts.
  Terminal output escapes control characters and doubles backslashes.
  Use JSON for the original strings.
- One invocation scans one page of up to 20 decision hits by default
  (`--limit` accepts 1–50). `INCOMPLETE` gives the reasons. If `more`
  is true and a cursor is available, repeat with the same options and
  `--cursor` followed by that value, even if all groups are empty. Later
  pages omit earlier hits. Start again if the project changes during review.
- A page shows at most 50 drifted anchors and 40 lines per code excerpt.
  A cut search or anchor limit can omit entries within a page. The client
  withholds the next cursor in that case. It lists affected note locations
  it received under `inspect`, even when no drift row survived the cut.
  Retry with fewer hits or a narrower scope before advancing.
  If a single decision still exceeds
  the budget at `--limit 1`, inspect the cited note directly. To move
  past it, repeat that page with `--allow-skip`. This returns the next
  cursor while still marking the omitted details as incomplete. Leave
  the flag off when following the cursor.

Run the [evaluation](../../eval/drift_review.md), including paging,
explicit correction and a clean index rebuild, with
`python3 examples/drift-review/test_review.py`.
