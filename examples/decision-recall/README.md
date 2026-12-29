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
- Try `Lark blue badges` in Slate. The old line says Lark, its successor
  says Heron and the last says Swift accepts blue badges. Without a project,
  `Lark badges` finds Ivory's direct match first and Slate's chain second.
  `Oriole sells` still finds the ferry rule before Sable takes effect in 2099.

## What gets ranked

Each query starts a fresh scan of visible note lines using regex `.` with
detailed results. The server applies access and the optional directory filter
before the finder sees any text. It skips titles and removes observation
stamps, provenance tags, source markers, validity dates and line pointers
before matching. It leaves plain source text intact. A project for alias
purposes is one vault and one exact parent directory. An alias declaration
occupies a whole claim and works in either direction. The finder never
caches vocabulary. It skips expired declarations and those with replacement
links unless all the links are within budget and visibly start in the future.

The order is direct phrase, direct all words, the same two matches via a
replacement, one recorded alias, one initialism, words split across a
replacement and finally same-note context. Tokens are case-folded runs of
letters, digits or underscores. Initials must be consecutive and two to six
letters long. Short forms in notes must be uppercase. In a query, lowercase
initials need at least three letters and another query word. An alias or
initialism requires every other word on the same line.

### Where #874 lost a hit

In [Slate](fixture/vaults/org/slate/rules.md), strict words finds line 14
for `Lark blue badges`. [Notes search](../../rattle/rust/crates/exo_notes/src/search.rs)
checks for all words across a note, then can return lines holding only
some of them. #874 required a complete match on one claim **before**
looking at replacements. Line 12 lacks blue and badges. Lines 13 and 14
lack Lark. The chain never started.

Now a partial match can start a walk. All missing words must occur on the
destination. Of the explicit `superseded_by` links, ignore those whose
targets visibly start in the future. Follow only a single remaining link
in the same vault and parent directory. The source and `replaces` give
the path and only the destination is ranked. A line with a future start
cannot match or take over early. Use the local day, the server's
`valid.from` (falling back to `written`) and exclusive `valid.to`
([contract §4.4](../../docs/CONTRACT.md#44-line-ids-and-pointers)).
An expired destination drops out.

The finder also keeps some of the lexical context that strict words can
return. When a direct match already holds every token, another line in
that same note holding at least half the distinct tokens can fill a spare
slot. It must have no remaining replacement link, future start or expired validity period.
Its reason names the matching words and direct hit. It cannot lead, supply
an alias or establish a rename. For example, `Swift badges` in Slate
finds Swift first, followed by an unrelated Larkspur line sharing the
word badges. `ambiguous` means more than one candidate, including context.
Python callers such as [project vocabulary](../project-vocabulary/) can use
`find(search, question, include_context=False)` to omit those extra lines
before counting candidates. Check the evidence even for a single result.

Deduplicate by final location. For equal evidence prefer the shorter path.
Break ties between locations by vault, path and line. Return the first five
with checksums and line IDs where available. Plain source lines have line
numbers instead of IDs.

Limits are 16 query words in 256 bytes, 12 calls of 50 hits (including titles),
1 MiB of accepted MCP text payload per query, 4,096 characters per input line,
32 alias pairs per project, 80 characters per alias side and eight replacement
edges per path. Check up to eight successor dates per step and follow at
most one link. The client checks the byte
budget after receiving each page. No walk makes another call.

Incomplete pages, changes to the vault list or a note's checksum and
exhausted scan budgets raise `Incomplete` and withhold all results. After
a complete scan a cycle, fork, depth or fan-out limit, or a missing,
undated or out-of-project successor invalidates that path alone. An alias
declaration supplies vocabulary only, so a path into a started declaration
also stops as incomplete. Even a single shared word can start such a path.
The finder marks
independently supported results with `incomplete: true` at the top level.
If none remain it raises `Incomplete` and the CLI exits with an error.
The comparison refuses to score incomplete coverage. Paging assumes a
stable root. Narrow large searches with `--project`. If that excludes a
successor, even a future one, the finder cannot verify its date and treats
the path as incomplete.

## Measurements

The [development cases](cases.tsv) are independent of
[#393](../../eval/paraphrase/). The finder, fixtures and gate were frozen at
`d67d38115` before aggregate scoring. The tables show the replay at
`a29885d0e` after review. That revision preserves independent hits beside
broken chains and excludes importing #874 from the timer. The scores,
bytes and call counts were identical to the first run. Replays at
`c681cd635` and `2699e58e9` after checking dates before forks and alias
selection also preserved these results. Both gates passed with the same
scores, bytes and call counts at `a0d77afa9` with context on by default.
To run the comparison with the
unmodified [#874 finder](https://github.com/bigthonk/exograph/pull/874)
from a clone with that history, use the portable binary above and a fresh
test home.

```sh
mkdir -p target/review
git show c49f3686a:examples/decision-recall/recall.py > target/review/finder874.py
(
  export PYTHONPATH="$PWD/target/review" HOME="$(mktemp -d)" GIT_CONFIG_NOSYSTEM=1
  python3 examples/decision-recall/compare.py --binary "$EXOGRAPH" --with-874
  python3 examples/decision-recall/compare.py --binary "$EXOGRAPH" --with-874 --holdout
)
```

One Linux run on the debug portable binary from `c42d6ea9d`.
Literal is substring search. Strict words discards responses marked
`match: partial` as in #393. Recall checks the pinned vault, path and line.
Wrong first counts nonempty results with a different first location on
answerable questions. FP counts any result on unavailable questions.
Abstention means an empty list. The last three columns are per-question
means for MCP text payload bytes (UTF-8 counted once), search calls and
elapsed milliseconds including local ranking, excluding setup and handshake.
Timing varies. The harness passes only the question and optional development
directory to retrieval. It keeps labels and pins for scoring.

The original gate checks vocabulary gain against strict words. The rename
gate requires top-five rename recall to beat #874 and at least match words.
Against each baseline, every exact and acronym hit must survive at its
cutoff (first and top five) and no class may gain wrong first hits or false
positives.

### Development

| Class | Method | R@1 | R@5 | Wrong first | FP | Abstain | Bytes | Calls | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| exact | literal | 4/4 | 4/4 | 0 | 0 | 0 | 358 | 1.0 | 2.02 |
| exact | words | 4/4 | 4/4 | 0 | 0 | 0 | 528 | 1.0 | 1.68 |
| exact | #874 | 3/4 | 3/4 | 1 | 0 | 0 | 5504 | 1.0 | 2.78 |
| exact | finder | 4/4 | 4/4 | 0 | 0 | 0 | 5504 | 1.0 | 2.99 |
| synonym | literal | 0/1 | 0/1 | 0 | 0 | 1 | 68 | 1.0 | 1.00 |
| synonym | words | 0/1 | 0/1 | 0 | 0 | 1 | 356 | 1.0 | 1.70 |
| synonym | #874 | 1/1 | 1/1 | 0 | 0 | 0 | 6869 | 1.0 | 3.06 |
| synonym | finder | 1/1 | 1/1 | 0 | 0 | 0 | 6869 | 1.0 | 3.11 |
| acronym | literal | 0/2 | 0/2 | 0 | 0 | 2 | 68 | 1.0 | 0.98 |
| acronym | words | 0/2 | 0/2 | 0 | 0 | 2 | 352 | 1.0 | 1.65 |
| acronym | #874 | 2/2 | 2/2 | 0 | 0 | 0 | 4913 | 1.0 | 2.73 |
| acronym | finder | 2/2 | 2/2 | 0 | 0 | 0 | 4913 | 1.0 | 2.54 |
| rename | literal | 0/3 | 0/3 | 1 | 0 | 2 | 211 | 1.0 | 1.05 |
| rename | words | 1/3 | 3/3 | 2 | 0 | 0 | 1337 | 1.0 | 1.80 |
| rename | #874 | 1/3 | 1/3 | 0 | 0 | 2 | 7062 | 1.0 | 3.59 |
| rename | finder | 3/3 | 3/3 | 0 | 0 | 0 | 7062 | 1.0 | 3.40 |
| unavailable | literal | - | - | 0 | 0 | 6 | 68 | 1.0 | 1.83 |
| unavailable | words | - | - | 0 | 1 | 5 | 277 | 1.0 | 1.79 |
| unavailable | #874 | - | - | 0 | 1 | 5 | 6313 | 1.0 | 3.43 |
| unavailable | finder | - | - | 0 | 0 | 6 | 6313 | 1.0 | 3.10 |

### Holdout

| Class | Method | R@1 | R@5 | Wrong first | FP | Abstain | Bytes | Calls | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| synonym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 68 | 1.0 | 1.30 |
| synonym | words | 0/6 | 0/6 | 0 | 0 | 6 | 276 | 1.0 | 1.77 |
| synonym | #874 | 0/6 | 0/6 | 0 | 0 | 6 | 13421 | 2.0 | 7.24 |
| synonym | finder | 0/6 | 0/6 | 0 | 0 | 6 | 13421 | 2.0 | 8.64 |
| acronym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 68 | 1.0 | 0.99 |
| acronym | words | 0/6 | 0/6 | 0 | 0 | 6 | 380 | 1.0 | 1.57 |
| acronym | #874 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.74 |
| acronym | finder | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.95 |
| rename | literal | 0/6 | 0/6 | 2 | 0 | 4 | 128 | 1.0 | 0.98 |
| rename | words | 1/6 | 2/6 | 2 | 0 | 3 | 363 | 1.0 | 1.48 |
| rename | #874 | 1/6 | 1/6 | 2 | 0 | 3 | 13421 | 2.0 | 6.76 |
| rename | finder | 1/6 | 2/6 | 2 | 0 | 3 | 13421 | 2.0 | 6.95 |
| exact | literal | 6/6 | 6/6 | 0 | 0 | 0 | 248 | 1.0 | 0.93 |
| exact | words | 6/6 | 6/6 | 0 | 0 | 0 | 248 | 1.0 | 1.15 |
| exact | #874 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.70 |
| exact | finder | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.44 |
| distractor | literal | 4/6 | 5/6 | 2 | 0 | 0 | 309 | 1.0 | 1.16 |
| distractor | words | 4/6 | 5/6 | 2 | 0 | 0 | 462 | 1.0 | 1.42 |
| distractor | #874 | 4/6 | 5/6 | 2 | 0 | 0 | 13421 | 2.0 | 6.55 |
| distractor | finder | 4/6 | 5/6 | 2 | 0 | 0 | 13421 | 2.0 | 7.13 |
| unavailable | literal | - | - | 0 | 0 | 4 | 68 | 1.0 | 0.86 |
| unavailable | words | - | - | 0 | 0 | 4 | 226 | 1.0 | 1.36 |
| unavailable | #874 | - | - | 0 | 0 | 4 | 13421 | 2.0 | 6.37 |
| unavailable | finder | - | - | 0 | 0 | 4 | 13421 | 2.0 | 6.27 |

**Both gates passed. Keep this experimental.** The finder restored top-five
rename recall from 1/6 to 2/6, level with strict words. Only one rename was
first. All six exact and six acronym hits stayed first. Wrong first hits
stayed at four and unavailable false positives at zero. Synonyms stayed
at 0/6. A pinned line counts even as same-note context. Rerunning the
[same questions without that context](../project-vocabulary/README.md#the-questions-of-874)
brings top-five rename recall back to 1/6. The aggregate scores do not tell
us why four renames missed even with context. The scan still costs two calls and 13,421
bytes per question, the same as #874 and considerably more than strict
words. These results support an opt-in trial only.
