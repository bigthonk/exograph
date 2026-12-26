# Follow one decision back to its evidence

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
