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
50. Each tool has a 20-page limit. A missing or inaccessible observation,
duplicate ID, cut answer, inconsistent location, failed continuation or
exhausted page budget produces a diagnostic on stderr and exit 1, with
no partial report. Retry against a stable root if the note changed.
