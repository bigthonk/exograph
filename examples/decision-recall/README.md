# Decision recall

Use this opt-in example to find and safely order decision candidates in a
reader-visible project. The finder makes an explicit `select` or `abstain`
first-choice decision, explains why that choice won or why it abstained, and
returns competing candidates separately. `current_answer` is always null.
Check the cited line, its provenance, dates and conflicts before relying on it.
The finder leaves normal search and the [current-answer example](../current-answer/)
unchanged.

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
python3 "$example/recall.py" --binary "$EXOGRAPH" --root "$root" \
  --as agent:quill --for person:ira "Amber kiln glaze checks"
python3 "$example/recall.py" --binary "$EXOGRAPH" --root "$root" \
  --as agent:quill --for person:ira "photo proof refunds"
python3 "$example/test_recall.py"
python3 "$example/compare.py" --binary "$EXOGRAPH"
```

The copy is disposable. For an already indexed local root, run only
`recall.py` with your own root, identity and optional vault-relative directory.
Use trusted local identity flags as you would for `exograph serve`. The finder
only calls read-only MCP tools (`search`, plus bounded `links` and frontmatter
`read` when competing notes exist) over stdio. No model or network service is
needed.

- On October 10 Cobalt required photo proof. On October 16 a different session
  recorded `Alias: "image receipt" = "photo proof"` in `cobalt/language.md`.
  The query finds the decision in `cobalt/rules.md` with the alias as evidence.
  Ochre's conflicting photo policy cannot borrow Cobalt's alias.
- Try `Amber kiln glaze checks` without `--project`. `alpha/notes.md` mentions
  Amber in passing, while `amber/rules.md` holds Amber's actual policy. Visible
  project fit selects `amber/rules.md` first and places `alpha/notes.md` in
  `competing`.
- Try `shipping crates slats` in `amber`, `dock gate locks` in `cedar`,
  `Kestrel kiln vents` in `cedar`, and `harbor customs seal` without `--project`.
  Current status (`#stated` decision/supersedes over `#hunch` proposal,
  `#inferred` note, or raw `sources/`) and supporting relations (human
  endorsement and resolved `src:` citations over ungrounded defects) move the
  decision ahead of distractors while keeping competing candidates visible.
- Try `BTA approval` or `photo proof refunds` without `--project`. Both
  projects hold equally supported `#stated` decisions. Instead of breaking the
  tie alphabetically, the finder abstains (`decision: "abstain"`,
  `first_choice.reason: "tied_evidence"`, `first: null`) and returns both in
  `competing`. Narrowing to `--project cobalt` or `--project ochre` selects one.
  `BTA holiday approval` is private to Zoe and yields a clean negative result
  (`outcome: "no_match"`, `missing_data: false`) for this reader.
- Try `Lantern shifts` in `cedar`. An active `[contradiction]` disputes the
  decision, so the finder abstains (`first_choice.reason: "disputed"`) and
  surfaces both lines in `competing`.
- Try `Dune permits` in Cobalt and `Lark blue badges` in Slate. Active
  same-project replacement chains resolve to the current destination with
  earlier lines in `replaces`. `Oriole sells` still selects the ferry rule
  before Sable takes effect in 2099 and notes the scheduled replacement date in
  `first_choice.signals.status.scheduled_replacements`.

## Using this from the existing workflow

A worker or script invoking `recall.py` should inspect fields in this order:

1. Check the process exit code first. A non-zero exit means **missing or
   incomplete data** (or an invalid query/path), never a negative result.
2. Read `outcome` and `missing_data`:
   - `"selected"` (`decision: "select"`, `missing_data: false`): `first` holds
     the top candidate and `first_choice` explains its signals and which
     dimension(s) beat `competing` (if any). Inspect `competing` when
     `ambiguous` is true and verify `first` with `read` or
     `examples/current-answer/` before acting.
   - `"abstained"` (`decision: "abstain"`, `missing_data: false`): `first` is
     `null`. Read `first_choice.reason` (`"tied_evidence"`, `"disputed"`, or
     `"non_current_status"`), inspect `competing`, or re-run with `--project`.
   - `"no_match"` (`decision: "abstain"`, `missing_data: false`): complete
     visible scan found no active matching decision (`first: null`,
     `competing: []`, `candidates: []`). This is a **negative result**.
   - `"incomplete"` (`decision: "abstain"`, `missing_data: true`,
     `incomplete: true`): the scan completed, but a broken replacement path or
     unverified external contradiction prevented full verification. `first` is
     `null` and independently supported hits appear in `competing`.
3. `candidates` holds up to five ordered candidates (`[first, *competing]` when
   selected, or `competing` when abstained) for top-five recall consumers.
   `current_answer` is always `null`.

## What gets ranked and when it abstains

Each query starts a fresh scan of visible note lines using regex `.` with
detailed results. The server applies access and the optional directory filter
before the finder sees any text. It skips titles and removes observation
stamps, provenance tags, source markers, validity dates and line pointers
before matching. It leaves plain source text intact. A project for alias
purposes is one vault and one exact parent directory. An alias declaration
occupies a whole claim and works in either direction. The finder never caches
vocabulary. It skips expired declarations and those with replacement links
unless all the links are within budget and visibly start in the future.

### Matching and replacement walks

The lexical tiers are direct phrase, direct all words, the same two matches via
a replacement chain, one recorded alias, one initialism, words split across a
replacement chain, and finally same-note context. Tokens are case-folded runs
of letters, digits or underscores. Initials must be consecutive and two to six
letters long. Short forms in notes must be uppercase. In a query, lowercase
initials need at least three letters and another query word. An alias or
initialism requires every other word on the same line.

When a query includes a note's own project-specific or note-specific path token
(excluding generic structural names and directories shared by all visible
notes), the note can match the remaining non-empty query terms while recording
those `project_terms` in its match reason. A query containing only path or
title words never matches.

Of explicit `superseded_by` links, those whose targets visibly start in the
future (`valid.from` or `written` after the local day) are ignored for today's
walk and recorded as `scheduled_replacements` on the surviving line. Follow
only a single remaining link in the same vault and parent directory. An expired
destination (`valid.to <= today`) drops out. Same-note context fills spare
slots only when a direct match holds every token in that note and cannot lead.

### Explicit reranking and abstention

When multiple non-context candidates compete (or a line pointer target is
ambiguous across notes), the finder makes bounded read-only `links` calls
(`relation`, `anchor`, `evidence`) and concise frontmatter `read` calls (lines
1–20 for non-source notes) on up to six contending notes. Single-candidate and
no-match queries make zero extra calls.

Candidates are ranked deterministically on visible signals (never answer
labels):

1. **Real match over same-note context.** Same-note fragments never lead.
2. **Current status (`authority_bucket`).** Active, non-disputed `#stated` (or
   human-endorsed `#inferred`) observations rank ahead of unendorsed
   `#inferred`, untagged observations, informal categories (`note`, `context`,
   `background`, `history`), and heuristic archive/legacy paths; those rank
   ahead of uncited raw `sources/` lines; and those rank ahead of disputed
   lines, explicitly non-current notes (frontmatter `status`/`type` or
   note-level `supersedes`/`replaces` relations), raw `sources/` lines directly
   cited by a competing candidate, tentative categories (`proposal`, `draft`,
   `question`), `#hunch` lines, and retired/review-only lines (`rejected`,
   `deprecated`, `contradiction`, `endorsed`).
3. **Visible project fit.** Specific path/title/project tokens matching query
   terms rank first, followed by query terms matched via active note-level
   relations.
4. **Evidence grounding and match tier.** Grounded observations (resolved
   `src:`, intact `code://` anchors with `drift: "none"`, recorded write-log
   evidence, or owner fiat) outrank observations with missing or broken/drifted
   evidence, followed by match strength tier (direct, replacement chain, alias,
   initials, split replacement).
5. **Supporting relations and category authority.** Active human endorsements
   (started, non-expired, non-superseded), any active endorsements, normative
   categories (`decision`, `rule`, `supersedes`, `policy`) over factual
   categories, external citations/anchors/write evidence over owner fiat,
   active note-level supporting relations, fine match rank, and shorter
   replacement chain.

The finder **abstains** (`decision: "abstain"`, `first: null`) instead of
guessing when:

- Coverage is incomplete (`outcome: "incomplete"`, `missing_data: true`),
- The top candidate is actively contradicted (`reason: "disputed"`),
- No candidate has settled current status (only disputed, explicitly
  non-current, tentative, `#hunch`, or retired/review lines matched;
  `reason: "non_current_status"`), or
- Two or more top candidates tie on the entire ranking tuple
  (`reason: "tied_evidence"`).

### Limits, access boundaries and missing data

Limits are 16 query words in 256 bytes, 24 MCP calls total (`PAGE = 50` hits
or edges per call), 1 MiB of accepted MCP text payload per query, 4,096
characters per input line, 32 alias pairs per project, 80 characters per alias
side, eight replacement edges per path, up to eight successor dates checked per
step, and up to six competing notes inspected via `links`/`read`.

Every response is checked against the contract shape checker, `cut`, `vaults`
consistency, and note checksum stability. Private vaults never leak into
vocabulary, endorsements, contradictions, note relations, or competing
candidates. Incomplete pages, budget exhaustion, vault-list or checksum
changes, and broken paths with no surviving independent candidate raise
`Incomplete` so missing data is never mistaken for a negative result.

### Known limitations

- **Experimental status.** The first-decision safety gate passes on development
  but fails on holdout (see Measurements below): abstaining on tied evidence
  cut holdout distractor wrong-first hits from 2 to 1 (total wrong first from 4
  to 3) while also abstaining on 1 distractor hit that alphabetical order had
  previously put first. Rename wrong-first stayed at 2 with zero extra
  `links`/`read` calls, indicating single-candidate wrong-first hits where no
  visible competing decision was retrieved to rerank against.
- **Uninspected titles on single-candidate queries.** To keep exact, acronym
  and unavailable queries at zero extra calls, frontmatter `title` is read only
  when competing candidates exist. A note whose path omits its project name can
  be missed if its line also omits that name.
- **Scoped `--project` verification.** Narrowing with `--project` keeps scans
  small, but if an external note outside that directory supersedes or
  contradicts a candidate, the finder cannot verify its dates and marks
  coverage incomplete.
- **Stable root assumption.** Multi-page scans and enrichment assume the root
  does not change mid-query; detected changes fail closed with `Incomplete`.
- **Not a full authority resolver.** `current_answer` stays `null`; use
  `examples/current-answer/` when you need full temporal/authority resolution.

## Measurements

The [development cases](cases.tsv) are independent of
[#393](../../eval/paraphrase/). Rules, fixtures, tests and gates were frozen at
`1cce91653` before aggregate holdout scoring. A code-audit follow-up at
`15a9bca7d` stopped shared directories from counting as project-specific tokens
and kept lone legacy-named paths from abstaining without explicit status; the
replay at `15a9bca7d` produced identical non-timing metrics on both suites.

To reproduce the four-way comparison with unmodified
[#874](https://github.com/bigthonk/exograph/pull/874) (`c49f3686a`) and
[#911](https://github.com/bigthonk/exograph/pull/911) (`24766bd6f`) from a
clone with that history, use the portable binary above and a fresh test home:

```sh
mkdir -p target/review
git show c49f3686a:examples/decision-recall/recall.py > target/review/finder874.py
git show 24766bd6f:examples/decision-recall/recall.py > target/review/finder911.py
(
  export PYTHONPATH="$PWD/target/review" HOME="$(mktemp -d)" GIT_CONFIG_NOSYSTEM=1
  trap 'rm -rf "$HOME"' EXIT
  python3 examples/decision-recall/compare.py --binary "$EXOGRAPH" --with-874 --with-911
  python3 examples/decision-recall/compare.py --binary "$EXOGRAPH" --with-874 --with-911 --holdout
)
```

Measured on Linux (Python 3.12, Git 2.43) using the debug portable binary built
from `cd89b7ee9`. `R@1` is correct first (`first` selected and matching the
pinned location). `R@5` is top-five recall across returned candidates
(`candidates[:5]`). `Wrong first` counts selected first choices that do not
match the pin on answerable questions. `FP` counts any returned candidate
(including `competing`) on unavailable questions. `Abstain` counts queries with
`first: null`. The last three columns are per-question means for MCP text
payload bytes (UTF-8 counted once), MCP tool calls, and elapsed milliseconds
including local ranking, excluding setup and handshake. The harness never
passes answer labels or pins to retrieval.

Three gates run: the original vocabulary `Recall gate` against strict words,
the `Rename gate` against strict words and `#874`, and the
`First-decision safety gate` requiring strictly fewer total wrong-first hits
than strict words and `#911` without losing correct first hits in any class,
losing exact/acronym hits, losing rename top-five coverage, or adding wrong
first hits or false positives.

### Development

| Class | Method | R@1 | R@5 | Wrong first | FP | Abstain | Bytes | Calls | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| exact | literal | 4/4 | 4/4 | 0 | 0 | 0 | 358 | 1.0 | 2.31 |
| exact | words | 4/4 | 4/4 | 0 | 0 | 0 | 528 | 1.0 | 1.78 |
| exact | #874 | 3/4 | 3/4 | 1 | 0 | 0 | 5504 | 1.0 | 2.70 |
| exact | #911 | 4/4 | 4/4 | 0 | 0 | 0 | 5504 | 1.0 | 2.67 |
| exact | finder | 4/4 | 4/4 | 0 | 0 | 0 | 5504 | 1.0 | 2.83 |
| synonym | literal | 0/1 | 0/1 | 0 | 0 | 1 | 68 | 1.0 | 1.18 |
| synonym | words | 0/1 | 0/1 | 0 | 0 | 1 | 356 | 1.0 | 2.20 |
| synonym | #874 | 1/1 | 1/1 | 0 | 0 | 0 | 6869 | 1.0 | 3.08 |
| synonym | #911 | 1/1 | 1/1 | 0 | 0 | 0 | 6869 | 1.0 | 3.13 |
| synonym | finder | 1/1 | 1/1 | 0 | 0 | 0 | 6869 | 1.0 | 3.16 |
| acronym | literal | 0/2 | 0/2 | 0 | 0 | 2 | 68 | 1.0 | 1.15 |
| acronym | words | 0/2 | 0/2 | 0 | 0 | 2 | 352 | 1.0 | 2.02 |
| acronym | #874 | 2/2 | 2/2 | 0 | 0 | 0 | 4913 | 1.0 | 2.53 |
| acronym | #911 | 2/2 | 2/2 | 0 | 0 | 0 | 4913 | 1.0 | 2.50 |
| acronym | finder | 2/2 | 2/2 | 0 | 0 | 0 | 4913 | 1.0 | 2.59 |
| rename | literal | 0/4 | 0/4 | 2 | 0 | 2 | 236 | 1.0 | 1.23 |
| rename | words | 1/4 | 4/4 | 3 | 0 | 0 | 1250 | 1.0 | 2.01 |
| rename | #874 | 1/4 | 1/4 | 1 | 0 | 2 | 7350 | 1.0 | 3.16 |
| rename | #911 | 3/4 | 4/4 | 1 | 0 | 0 | 7350 | 1.0 | 3.16 |
| rename | finder | 4/4 | 4/4 | 0 | 0 | 0 | 8294 | 2.0 | 4.68 |
| distractor | literal | 0/5 | 1/5 | 2 | 0 | 3 | 250 | 1.0 | 1.30 |
| distractor | words | 1/5 | 5/5 | 4 | 0 | 0 | 597 | 1.0 | 1.82 |
| distractor | #874 | 0/5 | 4/5 | 5 | 0 | 0 | 21452 | 1.0 | 7.05 |
| distractor | #911 | 0/5 | 4/5 | 5 | 0 | 0 | 21452 | 1.0 | 7.05 |
| distractor | finder | 4/5 | 5/5 | 0 | 0 | 1 | 23920 | 4.8 | 12.22 |
| unavailable | literal | - | - | 0 | 0 | 6 | 68 | 1.0 | 1.18 |
| unavailable | words | - | - | 0 | 1 | 5 | 277 | 1.0 | 1.97 |
| unavailable | #874 | - | - | 0 | 1 | 5 | 6313 | 1.0 | 2.87 |
| unavailable | #911 | - | - | 0 | 0 | 6 | 6313 | 1.0 | 2.87 |
| unavailable | finder | - | - | 0 | 0 | 6 | 6313 | 1.0 | 2.92 |

Development gates: **Recall gate PASS**, **Rename gate PASS**,
**First-decision safety gate PASS**. Wrong first dropped from 6 (`#911`) and 7
(`words`) to 0, while correct first rose from 10 to 15 (with 1 safe abstention
on the genuinely tied cross-project case).

### Holdout

| Class | Method | R@1 | R@5 | Wrong first | FP | Abstain | Bytes | Calls | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| synonym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 68 | 1.0 | 0.93 |
| synonym | words | 0/6 | 0/6 | 0 | 0 | 6 | 276 | 1.0 | 1.26 |
| synonym | #874 | 0/6 | 0/6 | 0 | 0 | 6 | 13421 | 2.0 | 5.85 |
| synonym | #911 | 0/6 | 0/6 | 0 | 0 | 6 | 13421 | 2.0 | 5.90 |
| synonym | finder | 0/6 | 0/6 | 0 | 0 | 6 | 13421 | 2.0 | 6.01 |
| acronym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 68 | 1.0 | 0.77 |
| acronym | words | 0/6 | 0/6 | 0 | 0 | 6 | 380 | 1.0 | 1.30 |
| acronym | #874 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 5.79 |
| acronym | #911 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 5.85 |
| acronym | finder | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 5.91 |
| rename | literal | 0/6 | 0/6 | 2 | 0 | 4 | 128 | 1.0 | 0.79 |
| rename | words | 1/6 | 2/6 | 2 | 0 | 3 | 363 | 1.0 | 1.19 |
| rename | #874 | 1/6 | 1/6 | 2 | 0 | 3 | 13421 | 2.0 | 5.82 |
| rename | #911 | 1/6 | 2/6 | 2 | 0 | 3 | 13421 | 2.0 | 5.84 |
| rename | finder | 1/6 | 2/6 | 2 | 0 | 3 | 13421 | 2.0 | 5.91 |
| exact | literal | 6/6 | 6/6 | 0 | 0 | 0 | 248 | 1.0 | 0.86 |
| exact | words | 6/6 | 6/6 | 0 | 0 | 0 | 248 | 1.0 | 1.06 |
| exact | #874 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 5.90 |
| exact | #911 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 5.89 |
| exact | finder | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.10 |
| distractor | literal | 4/6 | 5/6 | 2 | 0 | 0 | 309 | 1.0 | 0.87 |
| distractor | words | 4/6 | 5/6 | 2 | 0 | 0 | 462 | 1.0 | 1.16 |
| distractor | #874 | 4/6 | 5/6 | 2 | 0 | 0 | 13421 | 2.0 | 5.82 |
| distractor | #911 | 4/6 | 5/6 | 2 | 0 | 0 | 13421 | 2.0 | 5.86 |
| distractor | finder | 3/6 | 5/6 | 1 | 0 | 2 | 13444 | 2.3 | 6.24 |
| unavailable | literal | - | - | 0 | 0 | 4 | 68 | 1.0 | 0.89 |
| unavailable | words | - | - | 0 | 0 | 4 | 226 | 1.0 | 1.32 |
| unavailable | #874 | - | - | 0 | 0 | 4 | 13421 | 2.0 | 5.93 |
| unavailable | #911 | - | - | 0 | 0 | 4 | 13421 | 2.0 | 5.96 |
| unavailable | finder | - | - | 0 | 0 | 4 | 13421 | 2.0 | 6.07 |

Holdout gates: **Recall gate PASS**, **Rename gate PASS**,
**First-decision safety gate FAIL. Keep this experimental.** Exact (6/6),
acronym (6/6), rename top-five coverage (2/6), and unavailable abstentions
(4/4, 0 FP) all stayed intact at unchanged call and byte cost (2.0 calls,
13,421 bytes). Total wrong first fell from 4 to 3 (`distractor` wrong first
dropped from 2 to 1 at 2.3 calls / 13,444 bytes mean), while safe abstention
also turned 1 previously-correct-first distractor hit into an abstention
(`R@1` 3/6, `R@5` 5/6). Rename wrong first stayed at 2 with 2.0 calls (no
competing visible candidate triggered enrichment).
