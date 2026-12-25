# How many sources are behind five reports?

The lift question in [the continuity evaluation](../../eval/continuity/README.md)
asks how many origins support a claim about Quay Street. Counting the five
direct citations gives the wrong answer. Follow the Scout bulletin to the
Digest and the Digest to the operator's notice. The evening paper also
cites that notice. Four paths end at the notice and one at Priya's field
visit. That makes **two visible recorded origins**.

## Replay offline

From the repository root with Python 3.9 or later, run the following commands.
No server, model, key or network is needed.

```sh
python3 examples/source-lineage/lineage.py --replay --vault org --note claims.md --line-id 41dd9bed37a1
python3 examples/source-lineage/lineage.py --replay --vault org --note claims.md --line-id 41dd9bed37a1 --json
python3 examples/source-lineage/lineage.py --garden --vault org --note watering.md --line-id 58c5a310473c
python3 -m unittest discover -s examples/source-lineage -v
```

| Note | Line ID | Expected result |
| --- | --- | --- |
| claims.md | `95dc972e5f14` | Three paths to the notice, one origin |
| claims.md | `41dd9bed37a1` | Five paths to two origins |
| claims.md | `0491b7b99873` | One visible visit, a cycle and an unresolved citation, incomplete |
| review.md | `202c8133b040` | Endorses only the first claim, one origin |

[record.py](record.py) adapts the scenario into synthetic Markdown. It
makes the reporting chain explicit with `src:` on hand-written derived
notes. Exograph indexes these links, although `note_append` only accepts
source notes under `sources/` as `src:` targets. The original evaluation's
prose and scoring labels are never inputs to the walk. [lift.jsonl](lift.jsonl)
holds the resulting public tool calls, one array of tool, arguments and
structured reply per line. A replay has one fixed reader and no fallback.

The separate `--garden` replay uses [garden.jsonl](garden.jsonl), recorded
as Bob from the synthetic [Garden walk](../why/README.md). One source is
cited and two versions were served. To capture a fresh run, add `--garden`
to the recording command below and omit the pipe to `diff`. The server's
stamp date and write ID can change. Use the new line ID from the first
reply when replaying a replacement recording.

## Inspect a real observation

Use a stable, synced root and copy the exact vault, note path and line ID
from the observation. Local stdio accepts the caller's asserted identity
and repeated `--for` flags. The server applies visibility. Keep reports within
the same audience.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
python3 examples/source-lineage/lineage.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:alex --vault org --note "$NOTE" --line-id "$ID"
```

The inspector calls only [read and links](../../docs/CONTRACT.md) through
the [why example](../why/why.py). It opens no vault files or logs. It
takes outgoing `src` relations, resolved code anchors and explicit
`endorses` pointers. The last follow the reviewed line and are labeled
separately. Mentions, contradictions and replacements imply no support.
A note-level citation of a derived report can continue only if there is
one observation. A line pointer must select one exact observation.

- **Origin count** groups terminal source documents by vault and path,
  code by repository and path, and whole-commit anchors by repository
  and commit ID.
  Checksums and pinned commits distinguish versions within a group.
  Different spans or markers within one document count once. JSON retains
  the exact locations on each path. Two authors or identical wording
  alone say nothing about common origin.
- **Served** lists visible evidence edges by observation and writer.
  A writer may have seen several versions. A note citation resolves to
  today's target and cannot identify which version the writer used.
- **Incomplete** (exit 1) preserves paths that did resolve and identifies
  gaps. A missing or ambiguous observation, unresolved citation, cut
  observation or links reply, inconsistent target, failed continuation,
  cycle or exhausted budget
  prevents a complete result. Even aliases can cause a mismatch because
  relation edges omit titles. Each path stops after eight hops. The whole
  walk allows 128 visits including repeats. Each distinct target gets
  one read of up to 2,000 lines. Terminal inputs need only a location
  and checksum, so we request one line and ignore cuts to its text.
  Citations and served records each get four pages of 50 edges per
  observation. A failed page leaves earlier pages available.
  Server startup or protocol errors can instead give a diagnostic and exit 1.
- **Complete** (exit 0) covers only explicit records visible in this view.
  A source document can itself paraphrase another without a recorded link.
  Separate calls share no snapshot. These records cannot establish truth,
  independence, the relevance of every citation or what an agent used.

## Verify with the portable binary

With `EXOGRAPH` set as above, the tests also reproduce the fixture and
compare a restricted reader's entire report with the allowed subset of
the Garden walk, including two served versions. Tests simulate code pins,
pagination, response reordering, aliases, overflow and incomplete replies
by editing copies of the fixtures in memory. No model trial is involved.

```sh
python3 examples/source-lineage/record.py --binary "$EXOGRAPH" | diff - examples/source-lineage/lift.jsonl
python3 -m unittest discover -s examples/source-lineage -v
```
