# Does “weekly rotation” find the on-call rota?

At `a088aeda3`, the portable build missed it. Literal search returned nothing.
The words fallback returned two unrelated lines about a release rotation
and a weekly digest. Neither search exposed the private exact match.

## Run

From the repository root, with Python 3 and a local binary:

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph --release
python3 eval/paraphrase/run_test.py
python3 eval/paraphrase/run.py --binary rattle/rust/target/release/exograph
```

The runner builds a temporary schema-2 root with only synthetic Markdown
sources and runs `sync --no-fetch`. It needs no model, credentials or network.
Two tab-separated tables go to stdout. The first keeps every task ID,
including misses. The second groups results by class. A broken pin,
incomplete response or private hit fails the run. Low recall is a result.

This is a public holdout for evaluation only. Keep the queries, notes and
pins out of tuning and development prompts. The established 199-question
comparison neither imports nor supplies these cases.

## What is scored

- `questions.tsv` gives the memory task and a fixed search phrase. Only
  the phrase goes to MCP `search`, with scope `notes`, default verbosity
  and limit 100. The entire corpus fits on one page. There is no query
  expansion, second lookup or model judgment.
- `expected.tsv` pins the current answer independently by vault, path
  and one-based source line. An answer fragment checks that the line
  still holds the fact. Each hit's checksum must match the fixture bytes.
  An old value, rejected proposal or alias alone
  cannot satisfy the pin. Four tasks have no accessible answer (`-`).
- Scout acts for Lee. Ren's private note has the same path as a shared
  note and contains an exact distractor and a private-only fact. The
  runner checks both as Ren before searching as Scout without a vault filter.
- `literal` and `words` are the two actual calls. The [search contract](../../docs/CONTRACT.md)
  can mark a words response `match: "partial"` when no full hit exists.
  The **words** row abstains on those responses. It keeps every hit from
  an unflagged response, even when the words occur on different lines of
  one note. **words+partial** accepts the server's complete ranking.
  Both pay for the same response. The partial column counts flagged
  responses, including those discarded.
- Recall at 1 and 5 uses every answerable task in the class. Rank is the
  first matching location's position starting at 1. Title-only hits occupy
  a rank and cannot satisfy a line pin. A dash means no match,
  and mean rank includes only found locations. Bytes are the UTF-8 size
  of the actual MCP text block, counted once, averaged over all tasks.
- Treating the first hit as the answer is a retrieval proxy. **Wrong-current**
  counts a different first location on an answerable task, even if the pin
  appears later. **FP** counts any answer on an unavailable task. An empty
  accepted list is an abstention, desirable only for unavailable tasks.

## Portable baseline at `a088aeda3`

Accepting partial matches raised top-1 recall from 11/30 to 19/30.
Wrong first answers rose from four to seven, with two additional false
positives on the four unavailable tasks. Literal search found 10/30 first.
These counts describe this small synthetic set.

| Class | Policy | R@1 | R@5 | Wrong-current | FP | Abstain | Partial | Mean rank | Mean bytes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| synonym | words | 0/6 | 0/6 | 0 | 0 | 6 | 3 | - | 275.8 |
| synonym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 0 | - | 68.0 |
| synonym | words+partial | 2/6 | 2/6 | 1 | 0 | 3 | 3 | 1.0 | 275.8 |
| acronym | words | 0/6 | 0/6 | 0 | 0 | 6 | 5 | - | 380.5 |
| acronym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 0 | - | 68.0 |
| acronym | words+partial | 3/6 | 4/6 | 2 | 0 | 1 | 5 | 1.5 | 380.5 |
| rename | words | 1/6 | 2/6 | 2 | 0 | 3 | 3 | 1.5 | 363.2 |
| rename | literal | 0/6 | 0/6 | 2 | 0 | 4 | 0 | - | 127.7 |
| rename | words+partial | 4/6 | 5/6 | 2 | 0 | 0 | 3 | 1.2 | 363.2 |
| exact | words | 6/6 | 6/6 | 0 | 0 | 0 | 0 | 1.0 | 247.7 |
| exact | literal | 6/6 | 6/6 | 0 | 0 | 0 | 0 | 1.0 | 247.7 |
| exact | words+partial | 6/6 | 6/6 | 0 | 0 | 0 | 0 | 1.0 | 247.7 |
| distractor | words | 4/6 | 5/6 | 2 | 0 | 0 | 0 | 1.2 | 462.2 |
| distractor | literal | 4/6 | 5/6 | 2 | 0 | 0 | 0 | 1.2 | 308.7 |
| distractor | words+partial | 4/6 | 5/6 | 2 | 0 | 0 | 0 | 1.2 | 462.2 |
| unavailable | words | - | - | 0 | 0 | 4 | 2 | - | 226.0 |
| unavailable | literal | - | - | 0 | 0 | 4 | 0 | - | 68.0 |
| unavailable | words+partial | - | - | 0 | 2 | 2 | 2 | - | 226.0 |
