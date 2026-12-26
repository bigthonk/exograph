# Decision recall

Use this opt-in example to find lines worth reading in a small project. Each
candidate gives the text, the reason it matched and the source location.
`current_answer` is always null. Check the cited line, its provenance, dates and
conflicts before relying on it. The finder leaves normal search and the
[current-answer example](../current-answer/) unchanged.

## Try it locally

From the repository root with Python 3.11+, Git and the portable Rust build, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
example=examples/decision-recall
root=$(mktemp -d)
cp -R "$example/fixture/." "$root/"
"$EXOGRAPH" sync --root "$root" --no-fetch
python3 "$example/recall.py" --binary "$EXOGRAPH" --root "$root" \
  --as agent:quill --for person:ira --project cobalt "image receipt refunds"
python3 "$example/test_recall.py"
python3 "$example/compare.py" --binary "$EXOGRAPH"
```

The copy is disposable. For an already indexed local root, run only
`recall.py` with your own root, identity and optional vault-relative directory.
Use trusted local identity flags as you would for `exograph serve`. The finder
only calls MCP `search` over stdio. No model or network service is needed.

- On October 10 Cobalt required photo proof. On October 16 a different session
  recorded `Alias: "image receipt" = "photo proof"` in `cobalt/language.md`.
  The query finds the decision in `cobalt/rules.md` with the alias as evidence.
  Ochre's conflicting photo policy cannot borrow Cobalt's alias.
- Try `BTA approval` without `--project`. Both baggage travel allowance and
  biological transfer authorization appear, with `ambiguous` set. Narrowing
  to `cobalt` or `ochre` selects one project. `BTA holiday approval` is private
  to Zoe and yields no candidates for this reader.
- Try `Dune permits` in Cobalt. The old name leads through Pumice's rename to
  its correction (one firing). `replaces` lists the earlier locations in
  traversal order. Ochre still has an unrelated Dune.

## What gets ranked

Each query starts a fresh scan of visible note lines using regex `.` with
detailed results. The server applies access and the optional directory filter
before the finder sees any text. It skips titles and removes observation
stamps, provenance tags, source markers, validity dates and line pointers
before matching. It leaves plain source text intact. A project for alias
purposes is one vault and one exact parent directory. An alias declaration
occupies a whole claim and works in either direction. The finder skips
superseded declarations and never caches vocabulary.

The order is contiguous phrase, all words, one recorded alias, then one
initialism. Tokens are case-folded runs of letters, digits or underscores.
Initials must be consecutive and two to six letters long. Short forms in
notes must be uppercase. In a query, lowercase initials need at least three
letters and another query word. All remaining words must be present on the
same line. Incidental initials and matching words on unrelated lines can
still give wrong candidates.

Follow only explicit, unique `superseded_by` links within the scan. Deduplicate
by the final location. For equally good matches to that location, prefer
the shorter chain. Break ties between locations by vault, path and line. Return up to five
candidates with checksums and line IDs where available. Plain source lines
have line numbers instead of IDs. A single hit also needs review.

Limits are 16 query words in 256 bytes, 12 calls of 50 hits (including titles),
4,096 characters per input line, 32 alias pairs per project and eight replacement
edges. Each alias side takes at most 80 characters. Incomplete pages, changes
in the reported vault list or a note's checksum, a fork, a missing replacement
or exhausted work budget stop the search without returning tentative results.
A scan across pages assumes a stable root. Narrow large searches with
`--project`.

## Measurements

The [development questions](cases.tsv) and fixture are independent of
[#393](../../eval/paraphrase/). The finder and comparison were frozen at
`f012303c0` before running the untouched holdout. The tables show that first
run. The report now excludes distractors from the vocabulary gain check.
Review fixes addressed metadata, tied evidence for the same location and
unexpected partial responses. Replaying both sets after those fixes gave
identical results except for timings. Reproduce the aggregate holdout run with

```sh
python3 examples/decision-recall/compare.py --binary "$EXOGRAPH" --holdout
```

One local Linux run used the debug portable binary from `b30ef679c`.
Literal is substring search. Strict words discards responses marked
`match: partial` as in #393. Recall checks the pinned vault, path and line.
Wrong first counts nonempty results with a different first location on
answerable questions. FP counts any result on unavailable questions.
Abstention means an empty list. The last three columns are per-question
means for MCP text payload bytes (UTF-8 counted once), search calls and
elapsed milliseconds including local ranking, excluding setup and handshake.
Timing varies. The harness passes only the question and optional development
directory to retrieval. It keeps labels and pins for scoring.

### Development

| Class | Method | R@1 | R@5 | Wrong first | FP | Abstain | Bytes | Calls | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| exact | literal | 2/2 | 2/2 | 0 | 0 | 0 | 313 | 1.0 | 1.58 |
| exact | words | 2/2 | 2/2 | 0 | 0 | 0 | 530 | 1.0 | 1.18 |
| exact | finder | 2/2 | 2/2 | 0 | 0 | 0 | 6869 | 1.0 | 2.89 |
| synonym | literal | 0/1 | 0/1 | 0 | 0 | 1 | 68 | 1.0 | 0.74 |
| synonym | words | 0/1 | 0/1 | 0 | 0 | 1 | 356 | 1.0 | 1.16 |
| synonym | finder | 1/1 | 1/1 | 0 | 0 | 0 | 6869 | 1.0 | 2.64 |
| acronym | literal | 0/2 | 0/2 | 0 | 0 | 2 | 68 | 1.0 | 0.70 |
| acronym | words | 0/2 | 0/2 | 0 | 0 | 2 | 352 | 1.0 | 1.13 |
| acronym | finder | 2/2 | 2/2 | 0 | 0 | 0 | 4913 | 1.0 | 2.10 |
| rename | literal | 0/1 | 0/1 | 1 | 0 | 0 | 498 | 1.0 | 0.88 |
| rename | words | 0/1 | 1/1 | 1 | 0 | 0 | 1177 | 1.0 | 1.26 |
| rename | finder | 1/1 | 1/1 | 0 | 0 | 0 | 6869 | 1.0 | 2.71 |
| unavailable | literal | - | - | 0 | 0 | 4 | 68 | 1.0 | 0.71 |
| unavailable | words | - | - | 0 | 0 | 4 | 139 | 1.0 | 1.05 |
| unavailable | finder | - | - | 0 | 0 | 4 | 5891 | 1.0 | 2.33 |

### Holdout

| Class | Method | R@1 | R@5 | Wrong first | FP | Abstain | Bytes | Calls | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| synonym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 68 | 1.0 | 0.97 |
| synonym | words | 0/6 | 0/6 | 0 | 0 | 6 | 276 | 1.0 | 1.31 |
| synonym | finder | 0/6 | 0/6 | 0 | 0 | 6 | 13421 | 2.0 | 6.14 |
| acronym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 68 | 1.0 | 0.78 |
| acronym | words | 0/6 | 0/6 | 0 | 0 | 6 | 380 | 1.0 | 1.36 |
| acronym | finder | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.12 |
| rename | literal | 0/6 | 0/6 | 2 | 0 | 4 | 128 | 1.0 | 0.78 |
| rename | words | 1/6 | 2/6 | 2 | 0 | 3 | 363 | 1.0 | 1.21 |
| rename | finder | 1/6 | 1/6 | 2 | 0 | 3 | 13421 | 2.0 | 5.98 |
| exact | literal | 6/6 | 6/6 | 0 | 0 | 0 | 248 | 1.0 | 0.84 |
| exact | words | 6/6 | 6/6 | 0 | 0 | 0 | 248 | 1.0 | 1.03 |
| exact | finder | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 5.93 |
| distractor | literal | 4/6 | 5/6 | 2 | 0 | 0 | 309 | 1.0 | 0.85 |
| distractor | words | 4/6 | 5/6 | 2 | 0 | 0 | 462 | 1.0 | 1.13 |
| distractor | finder | 4/6 | 5/6 | 2 | 0 | 0 | 13421 | 2.0 | 6.04 |
| unavailable | literal | - | - | 0 | 0 | 4 | 68 | 1.0 | 0.79 |
| unavailable | words | - | - | 0 | 0 | 4 | 226 | 1.0 | 1.27 |
| unavailable | finder | - | - | 0 | 0 | 4 | 13421 | 2.0 | 6.01 |

**Keep this experimental.** The recall gate passes. Across synonyms,
acronyms and renames, top-five recall rose from 2/18 with strict words to
7/18. Every exact hit stayed first, wrong first hits stayed at four overall
and unavailable false positives stayed at zero. All the gain came from
acronyms. Synonyms remained at 0/6 and rename recall at five fell from 2/6
to 1/6. The finder needs recorded vocabulary or links to bridge changes it
cannot infer from initials. It also reads 13,421 bytes per holdout question
in two calls, considerably more than strict words. These results support a
local trial where those records exist. They do not justify enabling a scan
by default.
