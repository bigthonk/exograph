# Follow decisions back to their evidence

Who wrote “Water the beds before eight”? What did they cite, what else did
the server show their session, and which line later replaced the decision?
This is the [Garden walk question](../../eval/evidence_scope/README.md)
for one known line. The inspector prints the recorded text and fields.
It never generates a reason for the decision.

## Try it

Run from the repository root with Python 3.9+, Git and the portable rewrite.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
python3 examples/why/demo.py --binary "$EXOGRAPH"
python3 examples/why/demo.py --binary "$EXOGRAPH" --as person:bob --markdown
python3 examples/why/demo.py --binary "$EXOGRAPH" --then-and-now
python3 -m unittest discover -s examples/why -v
```

Each demo creates a fresh temporary root. Scout acts for Alice, sees two
versions of the garden walk and a private note about water balloons, and
cites the walk at `m1`. Bob supersedes the decision in `schedule.md`.
The demo passes the line ID returned by `note_append` to the inspector.
The stamp date can change the ID between runs. Both readers see both
checksums of the walk. Only Alice sees the private location, even though
its path within her vault is the same. The live tests check both formats
and both views against checksums computed from the fixture texts.
Without `EXOGRAPH`, only the simulated response tests run.

## Inspect an existing answer

Copy the exact vault, path and 12-digit line ID from the answer's note
location. Omit the `#^` prefix. For example, with the
[rota fixture](../../eval/current/root) copied to a local root and synced,
inspect the original Monday rule.

```sh
python3 examples/why/why.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:alex --vault org --note operations.md --line-id 7218b20424db
```

Add `--markdown` for Markdown on stdout. Use the same `--as` and repeated
`--for` flags as local `exograph serve`. Each invocation starts a new stdio
session via [eval/mcp.py](../../eval/mcp.py). Local identities are asserted
by the caller. The server determines visibility. Share a report only with
readers who can see the same data.

Paths containing nonprinting characters, double quotes or backslashes
appear as JSON strings after the vault name. Decode those strings before
passing the path to `--note`.

## Compare two recorded positions

Keep the first line's flags and add `--compare VAULT NOTE LINE_ID` for
the second. For example, in the [Alder dispute](../../eval/disagreement/README.md),
Reed says 09:00 and Wren says 10:00. Do they cite the same message?
Run from the repository root with `EXOGRAPH` set as above.

```sh
work=$(mktemp -d)
PYTHONPATH=eval/disagreement python3 -c 'from fixtures import seed
from pathlib import Path
import sys
seed(Path(sys.argv[1]))' "$work"
"$EXOGRAPH" sync --root "$work" --no-fetch
python3 examples/why/why.py --binary "$EXOGRAPH" --root "$work" \
  --as person:dee --vault org --note reed.md --line-id ef2f9be4a739 \
  --compare org wren.md aba751323ff6
```

Both cite Radio. Only Reed cites `@m1`, and only Wren cites `@m2`.
Neither line has a record of a served revision. Both claims stay visible.
Swapping the two references gives the same report. A and B follow vault,
path and line ID order, regardless of date or author.

- The report quotes each original line and direct incoming `[reason]`
  lines. It compares citations on the selected lines and on their
  `stated` reasons. Those reasons remain unverified. Guesses appear
  separately and contribute no premises. Inspect replacements separately.
- A code target includes the repository, path and exact symbol or line
  range, if any. The inspector opens each pin at its own commit. It shows
  shared commits and differing sets of commits. With one pin on each side
  of a changed file or span, it also shows the line diff. A whole commit
  has no file diff. No head or successor is substituted.
- A note target includes the vault, path and cited place. Titles resolve
  today. Only checksums served to that particular write at the same vault
  and path enter the comparison. Position writes are compared with
  position writes and stated reasons with stated reasons. Each write
  keeps its own set of checksums. If only a reason on one side and a
  position on the other have known versions, the report labels that
  comparison. Missing histories stay unknown. A served version cannot
  establish which text the writer used.
- **First visible divergence** follows sorted code targets, then note
  targets. It can be a unique citation or a different set of revisions.
  When the visible inputs match, compare the stated reason records and
  then the position lines. This checks literal records, including stamps
  and pointers. It cannot establish why people differ or whether they agree.
- Both reads use one caller. An unavailable position looks the same
  whether missing or restricted. A partial report can exit successfully.
  A readable line can have no citations. Failed reads and exceeded
  limits leave gaps instead. A shared pin can still be visible when
  uniqueness is unknown. A reason visible on only one side leaves the
  other motive open.

Use `--markdown` for either mode. Run `--then-and-now` separately to
inspect current targets or a saved copy. Each position allows 20 incoming
line mentions, 20 citations across the position and stated reasons, and
20 served versions per citation. The read and diff limits below apply.

### Which assumption do two different choices share?

Follow the [memory workflow](../memory-workflow/WORKFLOW.md) to check the
reader, acting chain and replacements. Copy the two exact observation
locations from detailed reads on a stable, synced root. Keep the same
caller and add `--trace-calls N` to the comparison.

```sh
python3 examples/why/why.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:bob --vault org --note "$NOTE_A" --line-id "$ID_A" \
  --compare org "$NOTE_B" "$ID_B" --trace-calls 64 --markdown
```

For an offline example, run this [lift question](../../eval/continuity/README.md)
with the portable binary set above.

```sh
python3 -B -m unittest discover -s examples/why -p test_trace.py -v
```

The stop moves and a porter is sent. The direct citations differ. In
[the fixture](test_trace.py), the Digest and the Paper both relay the
lift closure. Scout repeats the Digest. **Evidence paths** finds one
shared current source in 15 calls and keeps these two shortest routes.

```text
Bus diversion -> Digest -> sources/notice.md
Staffing      -> Paper  -> sources/notice.md
```

The report quotes each intermediate line, marking excerpts over 240
characters. Open the reported vault paths and line IDs and compare the checksums.
Check the premise itself before acting. A common citation cannot show
whether the writers agreed, relied on the evidence or checked it independently.

- The walk starts at each selected line and its direct stated reasons.
  It follows explicit `src:` citations through whole derived notes with
  one `#stated` observation. As in [source lineage](../source-lineage/),
  these intermediate links require hand-written Markdown. `note_append`
  accepts only primary sources under `sources/`. Mentions, guesses,
  replacements and uncited items served to a session add no paths.
- **Shared current source** requires the same vault, path, cited place
  and checksum today. **Possible copy** flags identical document bytes
  at different locations. A shared title alone means nothing.
  **Shared served revision** compares only checksums served to the writes
  that cite that source. A later revision visible on just one path stays
  separate. A missing history stays unknown. No citation pins an old note,
  and no historical chain is reconstructed. **Shared code pin** requires
  the same code target and full commit. Check changes with `--then-and-now`.
- One budget of 1–512 `read` and `links` calls covers the entire comparison,
  including failed calls and continuation pages. The handshake is separate.
  Direct inspections come first, then A's walk and B's. Each walk expands
  a report once, shortest routes first, breaking ties by the sequence of
  displayed steps. Each intermediate allows 20 citations and the same
  limits on versions and reads as above. Cited notes must fit in one
  complete detailed read of up to 2,000 lines.
- **Unresolved** leaves other matches open, even on exit 0. A cycle,
  missing origin, ambiguous report, cut, changed or unavailable target, or exhausted
  budget can leave only part of the graph visible. Paths are shortest
  among those inspected. A complete negative covers only this reader's
  visible records under these rules. Calls share no snapshot. Recheck
  after syncing and keep the report within the reader's audience.

## Compare the evidence before changing a decision

Add `--then-and-now` to the same command. The original report stays first.
Use the extra sections when reviewing a proposed fix against a synced root.
For example, the Garden walk demo above keeps a copy of the first version.
The comparison shows the two checksums and the changed lines.

```text
- L3 m1 Water the beds before nine.
+ L3 m1 Water the beds before eight.
```

The other served version matches today's text. The writer cited `@m1`.
Neither checksum tells us which version informed that choice.

- For each current `src` target, compare only versions served to this write
  at that exact vault and path. A copied observation in another note has
  its own history, even with the same line ID. Other served locations
  remain in the original list. Titles can resolve differently over time.
- The server has no read-by-checksum for old notes. If an exact copy
  survives in the same vault, add `--revision archive/walk.md` for its
  vault-relative path. Repeat for other copies. Avoid shadowing a source
  title under `sources/`. The inspector reads copies through the same
  session and uses only complete text whose SHA-256 matches a served
  version. It never saves versions. Unavailable history, a failed read and
  no visible served version all leave a gap. Only matching text earns
  “Unchanged”. The diff covers the whole note, even outside a cited marker.
- For a code pin, compare the same file, line numbers or qualified symbol
  at the pinned commit and the indexed head in the drift record. These
  are committed versions. Uncommitted changes are invisible. The diff
  compares whole lines, which can include more than the symbol bytes used
  for drift. A missing name can mean a rename or deletion. The report
  shows the available pin without guessing a successor. Whole-commit
  pins report tree drift only, since `read` gives a first-parent patch.
- Check the original quote and any direct pointers under
  [the decision-record convention](../decision-record/CONVENTION.md).
  A linked `[rejected]` line records a rejection. A `[reason]` must point
  at this observation. Even a stated reason needs verification. No
  returned reason leaves the rationale open. There is no inference from
  matching words, a missing option or a source edit. Inspect linked
  lines and replacements separately for their own evidence.

To try the [webhook question](../../eval/drift_review.md), run the
following from the repository root. Repeat in a fresh directory with
`--revision renamed` on **sample.py** to see the missing symbol.

```sh
work=$(mktemp -d)
python3 examples/drift-review/sample.py "$work/root" --binary "$EXOGRAPH" --revision doubled
python3 examples/why/why.py --binary "$EXOGRAPH" --root "$work/root" \
  --as person:ines --vault org --note retries.md --line-id 36cd3fcafaac --then-and-now
```

The comparison takes up to 20 source targets, 20 versions per target,
20 copy paths, 20 code pins and 20 direct line mentions. Each source or
code span must fit in one reply of up to 2,000 lines. A whole commit
needs only its location, even if the server cuts its patch. Each diff or pinned
excerpt shows at most 20 lines of 240 characters each, with shortening
marked. Line numbers refer to the respective originals. A report can
succeed with unavailable comparisons. Read the status of each one.

## Reading the report

- **Observation** quotes the line and gives its author, chain from principal
  to actor, observation date, stamp date and provenance. An implicit author
  comes from the note. Missing dates and provenance remain unknown.
- **Explicit citations** lists the line's `src:` references, including
  unresolved ones, and code anchors with their drift and comparison basis
  (symbol, lines or whole file). A stated reason for
  omitting a source appears here too. Resolved source locations come from
  outgoing `src` relations and show current checksums. Their order need
  not match the titles. If fewer targets than resolved titles come back,
  the report flags this. Several names can mean one note, and a source
  can disappear between calls. The tools do not give a snapshot across calls.
- **Superseded by** gives the replacement locations returned by `read`.
  Use their IDs to inspect them in turn.
- **Served to the writer’s session** lists outgoing `evidence` locations
  returned to this caller. Serving can include a concise search hit.
  A note checksum identifies the whole version even for a partial read.
  “Source changed” means the checksum differs from the current citation
  target at the same vault and path. A citation alone pins no historical
  version. Neither list establishes what the writer used. An empty list
  leaves that history unknown.

The inspector only calls [`read` and `links`](../../docs/CONTRACT.md)
and never opens a vault or log. It scans the note in spans of 100 lines
to detect duplicate IDs, then follows one-hop outgoing links in pages of
50. Comparison mode requests incoming relations separately. If that scan
fails, the original report remains and the rationale is marked incomplete.
Each scan has a 20-page limit. For the original report, a missing or
inaccessible observation,
duplicate ID, cut answer, inconsistent location, failed continuation or
exhausted page budget produces a diagnostic on stderr and exit 1, with
no partial report. Retry against a stable root if the note changed.
