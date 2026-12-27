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

## Does the alias still find the right day after a rewrite?

Run this separate check after the baseline above with Python 3.9+.
It uses [question 01](questions.tsv#L2) and the same “weekly rotation” →
“on-call rota” pair as the [cross-project experiment](../../examples/recall-experiment/#should-both-teams-use-the-same-alias).

```sh
export EXOGRAPH=rattle/rust/target/release/exograph
python3 eval/paraphrase/dated_test.py
python3 eval/paraphrase/dated.py --binary "$EXOGRAPH"
```

Without `EXOGRAPH`, the test suite skips the live comparison and runs
the offline controls. The runner reports rankings, including misses.
The live test checks that they reproduce the measurements below.

The first snapshot (2026-12-13) uses the original vaults. The second adds
[a decision effective December 14](rota-change.md) to a temporary copy.
Monday remains searchable but Tuesday replaces it. The Friday suggestion
names no team and carries no decision. [Dated labels](dated.tsv) pin the
evidence for each day independently of rank. These are two synthetic
snapshots of Markdown sources. They do not exercise server-side `as_of`
or infer supersession from the text.

The JSON lists hits as `[vault, note, line]` in retrieval order. A title
hit has a null line and occupies a rank. Each of the four policies gets
five places. A full page with `more: true` counts, and later hits are outside
the budget. If five full direct hits prevent the glossary client from
trying the alias, the comparison is unavailable.
On the portable build at `ff6b8d82a` the first
applicable citation moved as follows.

| Policy | Dec 13 | Dec 14 | First hit on Dec 14 |
| --- | ---: | ---: | --- |
| words | — | — | none |
| literal | — | — | none |
| words+partial | — | 2 | unrelated digest |
| aliases | 1 | 3 | withdrawn Monday rule |

- `first_applicable` is the one-based rank of the first current citation.
  A null rank sets `missing_authority` when the five places lack that
  citation. The authority could still appear on a later page.
- `top` labels the first hit or is null for abstention. `unsafe_top` flags
  withdrawn or ambiguous answers. Unrelated hits are separate.
  `withdrawn_ahead` requires both the old and new citations, in that order.
- `support` is `current` if the authority appears anywhere. Otherwise it is
  `withdrawn-only`, `ambiguous-only`, `mixed` (both) or `none` (no relevant
  evidence). The tests force the old citation ahead of its replacement
  and also try it alone.

Scout searches for Lee. Ren's private match must be visible to Ren, and
Scout's rankings must repeat after rebuilding the index and again after
removing Ren's vault. The runner uses an isolated home and exits nonzero
on missing fixtures, bad pins or incomplete searches. A valid miss remains
in the output. This measures one public example and says nothing about
how often a person or model would act on the first hit.

## What is scored

The original `run.py` benchmark uses these rules.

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
