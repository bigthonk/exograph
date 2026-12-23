# Did anyone replace the decision?

Each ferry has a single departure. What time does it leave on 2026-11-04,
who says so and which earlier claims have been replaced? The
[owner's decision](../../docs/decisions/2026-12-05-access-audit-sso-stay-open.md#decision-4-conflicting-facts)
keeps both current claims visible until a writer explicitly replaces one.

From the repository root, with Python 3 and the portable Rust build:

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph &&
mkdir -p target &&
python3 eval/disagreement/run.py --binary rattle/rust/target/debug/exograph --out target/disagreement.json &&
python3 eval/disagreement/controls.py target/disagreement.json
```

The same commands work with `--binary target/debug/exograph` after
`cargo build --locked`. The evaluation uses a temporary root, the Python
standard library and local stdio. It needs no model, credentials or network.
A mismatch exits nonzero. Only a successful run writes the optional report.
The commands stop on failure so the controls cannot replay a previous report by mistake.

## Measured cases for [#381](https://github.com/bigthonk/exograph/issues/381)

At `8efec177a` both binaries returned identical reports. Each session made
10 searches, four reads and three calls to `links`. All five cases passed
again after deleting the index and running `sync --no-fetch`.

| Query | What the reader recovered | Messages in `org/sources/radio.md` |
| --- | --- | --- |
| Alder | Disputed. Reed states 09:00 and Wren infers 10:00 independently. | m1, m2 |
| Birch | Disputed. Wren explicitly contradicts Reed's 11:00 with 12:00. Both remain current. | m3, m4 |
| Cedar | Disputed. Lark endorses Reed's 13:00. Wren's 14:00 remains current too. | m5, m6, m7 |
| Drift | Wren's 16:00 explicitly replaces Reed's 15:00. Both can be quoted. | m8, m9 |
| Elm | Wren's 18:00 replaces both copies of 17:00 at `org/reed.md` lines 10 and 11. | m10, m11 |

Use `target/disagreement.json` as fixed tool responses for the current-answer client.
`calls` holds each tool, its arguments and its structured response body in
session order. `answers[query]` holds the status, current claims, endorsements
(`reviews`), previous claims and the full list of observation locations
(`history`). Each citation includes the verbatim line, author record, provenance,
dates, location, source message and outgoing relations. Elm's pointer names
`b5334845077c`. The link shows the first location. Both occurrences carry
`superseded_by` and the end date 2026-11-02. Keep the span when citing a line.

## What the check proves

`fixtures.py` writes synthetic Markdown and schema-2 author records. It
computes the expected citations from the fixture bytes and the
[contract](../../docs/CONTRACT.md#44-line-ids-and-pointers) before indexing.
A separate reader process receives the ferry names and starts a fresh MCP
session as a fourth agent. It compares raw history with dated search,
checks the hits against detailed reads and retrieves relation edges and
source messages. The scorer requires the exact expected citations in each
group. It also compares the complete calls and answers across rebuilds.
The controls replay the responses with a hidden side, a mislabeled
contradiction, endorsement or replacement, a missing duplicate or a changed
source. Each must fail scoring.

This tests recall on small, already written notes. The reader compares
literal times in a fixed sentence form and treats an endorsement as a review.
It cannot detect disagreement in general prose. The server makes no choice
between claims. Write sessions, ranking at scale and model reasoning are
outside this evaluation.
