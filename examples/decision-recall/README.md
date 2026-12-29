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
`read` on candidate notes) over stdio. No model or network service is needed.

- On October 10 Cobalt required photo proof. On October 16 a different session
  recorded `Alias: "image receipt" = "photo proof"` in `cobalt/language.md`.
  The query finds the decision in `cobalt/rules.md` with the alias as evidence.
  Ochre's conflicting photo policy cannot borrow Cobalt's alias.
- Try `Amber kiln glaze checks` without `--project`. `alpha/notes.md` mentions
  Amber in passing, while `amber/rules.md` holds Amber's actual policy. Visible
  project fit selects `amber/rules.md` first and places `alpha/notes.md` in
  `competing`.
- Try `shipping crates slats` and `kiln shelves firebrick` in `amber`,
  `dock gate locks` and `Kestrel kiln vents` in `cedar`, and
  `harbor customs seal` without `--project`. Current status (`#stated`
  decision/supersedes over `#hunch` proposal, `status: archived` note,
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
- Try `Lantern shifts` or `overnight` in `cedar`. An active `[contradiction]`
  disputes the decision, so the finder abstains (`first_choice.reason: "disputed"`).
  `Lantern shifts` matches both lines, so both are candidates. `overnight`
  matches only the decision: the contradicting line is then listed in
  `first_choice.dispute_evidence` and is not a candidate.
- Try `visitor lanyards front desk` in `ivory`. Two decisions hold all four
  words. One holds `visitor lanyards` and `front desk` as written, the other
  holds the words apart. The longer run of the query selects the first and
  keeps the other in `competing`. `visitor desk` stands side by side in
  neither line, so that query still abstains with `tied_evidence`.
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
     For `"disputed"`, `first_choice.disputed_by` holds the locations of the
     contradicting lines and `first_choice.dispute_evidence` their text.
   - `"no_match"` (`decision: "abstain"`, `missing_data: false`): complete
     visible scan found no active matching decision (`first: null`,
     `competing: []`, `candidates: []`). This is a **negative result**.
   - `"incomplete"` (`decision: "abstain"`, `missing_data: true`,
     `incomplete: true`): the scan completed, but a broken replacement path,
     an unverified external contradiction or note-level supersession (of a
     candidate's note, of the note that declares its alias, or of a note that
     contradicts it), or a dispute that `search` resolved and `links` did not
     return prevented full verification. `first` is `null` and independently
     supported hits appear in `competing`.
3. `candidates` holds up to five ordered candidates (`[first, *competing]` when
   selected, or equal to `competing` when abstained) for top-five recall
   consumers. Every candidate matched the query. A line that only contradicts
   the leading candidate is dispute evidence (`first_choice.disputed_by` and
   `first_choice.dispute_evidence`) and never appears in `candidates` or
   `competing`. `current_answer` is always `null`.

## What gets ranked and when it abstains

Each query starts a fresh scan of visible note lines using regex `.` with
detailed results. The server applies access and the optional directory filter
before the finder sees any text. Detailed observation hits missing `line`
metadata are rejected as incomplete. The finder skips titles and removes
observation stamps, provenance tags, source markers, validity dates and line
pointers before matching. It leaves plain source text intact. A project for
alias purposes is one vault and one exact parent directory. An alias
declaration occupies a whole claim and works in either direction. The finder
never caches vocabulary. It skips expired declarations and those with
replacement links unless all the links are within budget and visibly start in
the future.

### Matching and replacement walks

The lexical tiers are direct phrase, direct all words, the same two matches via
a replacement chain, one recorded alias, one initialism, words split across a
replacement chain, and finally same-note context. Two lines that both hold all
words are ordered by the longest run of consecutive query words that each holds
as a phrase (`signals.match_run`); the phrase tier is the run of the whole
query. This is the last lexical step, after status, project fit and supporting
relations, and an equal run stays a tie. Tokens are case-folded runs
of letters, digits or underscores. Initials must be consecutive and two to six
letters long. Short forms in notes must be uppercase. In a query, lowercase
initials need at least three letters and another query word. An alias or
initialism requires every other word on the same line. Visible project fit
uses path, stem, and frontmatter `title`/`project` tokens only to rerank
competing candidates (subtracting tokens shared by all competing notes); it
does not invent new lexical matches.

Of explicit `superseded_by` links, those whose targets visibly start in the
future (`valid.from` or `written` after the local day) are ignored for today's
walk and recorded as `scheduled_replacements` on the surviving line. Follow
only a single remaining link in the same vault and parent directory. An expired
destination (`valid.to <= today`) drops out. Same-note context fills spare
slots only when a direct match holds every token in that note and cannot lead.

### Explicit reranking and abstention

For every non-context candidate note (up to six unique notes), the finder
makes bounded read-only `links` calls (`relation`, `anchor`, `evidence`) and
concise frontmatter `read` calls (paging in 20-line chunks up to 100 lines for
non-source notes, handling plain and quoted YAML comments, and failing closed
as `Incomplete` on unterminated or unsupported frontmatter syntax). Unsupported
syntax includes anything YAML does not read as a plain or quoted top-level key:
a flow mapping (`{title: Kiln, status: archived}`), a tagged or anchored key
(`!!str status: archived`), a merge key (`<<`) and a sequence entry. A read
that ends before a line the scan returned for that note is `Incomplete` too.
No-match queries make zero extra calls. Server-resolved `links` edges are
authoritative for endorsements, contradictions, and note-level
`supersedes`/`replaces`/`deprecates` relations on inspected notes. They can add
a dispute, and they cannot silently remove one: when the scan resolved a
contradiction of a candidate and `links` does not return it, coverage is
incomplete. Endorsements from archived, draft, or non-current review notes
receive no credit, and only explicitly positive note relations (such as
`part_of`, `depends_on`, `governs`, `implements`, `supports`, `validates`)
count as supporting note relations. A contradiction from a note with archived
or other non-current frontmatter, or from a note that a current note
supersedes, is no active dispute. A path that only looks old (`legacy/`,
`drafts/`) does not retire a contradiction.

An alias declared in a retired note (non-current frontmatter or path, or
superseded by a current note) is no vocabulary. The finder ranks again without
it, so the same alias declared in a note that still stands, or another kind of
match on the same line, is still found, and a source cited only by a dropped
candidate is not demoted. When the note that replaces an alias note is outside
the scan, the alias candidate is kept and coverage is incomplete.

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
   cited by a competing candidate, missing observation metadata, tentative
   categories (`proposal`, `draft`, `question`), `#hunch` lines, and
   retired/review-only lines (`rejected`, `deprecated`, `contradiction`,
   `endorsed`).
3. **Visible project fit.** Specific path/title/project tokens matching query
   terms rank first, followed by query terms matched via active note-level
   relations.
4. **Evidence grounding and match tier.** Grounded observations with no broken
   evidence (resolved `src:`, intact `code://` anchors with `drift: "none"`,
   recorded write-log evidence, or owner fiat) outrank observations with
   missing, unresolved, or drifted (`changed`, `gone`, `unresolved`) evidence,
   followed by match strength tier (direct, replacement chain, alias, initials,
   split replacement).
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
  non-current, tentative, `#hunch`, missing-metadata, or retired/review lines
  matched; `reason: "non_current_status"`), or
- Two or more top candidates tie on the entire ranking tuple
  (`reason: "tied_evidence"`).

### Limits, access boundaries and missing data

Limits are 16 query words in 256 bytes, 24 MCP calls total (`PAGE = 50` hits
or edges per call), 1 MiB of accepted MCP text payload per query, 4,096
characters per input line, 100 frontmatter lines per note read, 32 alias pairs
per project, 80 characters per alias side, eight replacement edges per path,
up to eight successor dates checked per step, and up to six candidate notes
inspected via `links`/`read`.

Every response is checked against the contract shape checker, `cut`, `vaults`
consistency, and note checksum stability across all `search`, `links` (including
newly encountered external endpoints), and `read` calls. Private vaults never
leak into vocabulary, endorsements, contradictions, note relations, or
competing candidates. Incomplete pages, budget exhaustion, vault-list or
checksum changes, and broken paths with no surviving independent candidate
raise `Incomplete` so missing data is never mistaken for a negative result.

### Known limitations

- **Experimental status.** The first-decision safety gate passes on development
  but fails on holdout (see Measurements below): on holdout, `distractor`
  wrong-first fell from 2 to 1 (total wrong first from 4 to 3) and abstentions
  rose from 0 to 2, while `distractor` R@1 moved from 4/6 to 3/6 (`R@5` stayed
  5/6) and `rename` wrong-first stayed at 2. Aggregate holdout totals alone
  cannot establish which individual question transitions or abstention reasons
  caused those counts.
- **Uninspected titles on non-matching notes.** Frontmatter `title` is read
  only for notes that already produced a candidate hit (not every note in the
  vault). A note whose path omits its project name can still be missed if its
  observation lines also omit that name.
- **Scoped `--project` verification.** Narrowing with `--project` keeps scans
  small, but if an external note outside that directory supersedes or
  contradicts a candidate, or supersedes the note that declares its alias or
  the note that contradicts it, the finder cannot verify its dates and marks
  coverage incomplete.
- **Ties inside one project.** Two lines that hold the same run of the query
  and are equal in status, project fit and support stay tied, also when they
  are in one note and `--project` cannot narrow further. The run counts every
  word, including words such as `the`.
- **Deferred from the adjudication.** A `superseded_by` target given by line
  range without a line id fails closed as incomplete instead of resolving
  (S2). A detailed hit with missing or empty `text` ends in a non-zero exit
  that the CLI words as a server error, not as missing data (S3). No portable
  test shows an active `supported_by` relation breaking a tie (S6). An
  archived-only alias query makes its `links`/`read` calls before it reports
  `no_match`, so "zero extra calls" holds only for scans without any candidate
  (N1). The exit codes of `--enforce-gates` have no automated test (N2).
- **Stable root assumption.** Multi-page scans and enrichment assume the root
  does not change mid-query; detected changes fail closed with `Incomplete`.
- **Extra calls for candidate verification.** Verifying frontmatter status and
  external disputes/supersession adds bounded `links` and frontmatter `read`
  calls on candidate notes (typically +2 calls per inspected non-source note or
  +1 for a source note, plus bounded checks on separate endorsing, alias,
  replacing, or positively-linked notes; 0 extra calls on no-match queries,
  including holdout `synonym` and `unavailable`; mean 3.0–5.0 calls on
  answerable development classes and 2.5–3.0 on holdout classes with returned
  candidates).
- **Not a full authority resolver.** `current_answer` stays `null`; use
  `examples/current-answer/` when you need full temporal/authority resolution.

## Measurements

The [development cases](cases.tsv) are independent of
[#393](../../eval/paraphrase/). This change is a fix to existing candidate
ranking behavior in `examples/decision-recall/` (under the `CONTRIBUTING.md`
evaluation-rule exception for behavior fixes backed by failing regression
tests; aggregate holdout totals do not claim an individual recovered holdout
question). Rules, fixtures, tests and gates were frozen at `1cce91653` before
aggregate holdout scoring. Follow-up fixes at `15a9bca7d` and after independent
review hardened shared-directory tokens, candidate and supporting-note status
checks, external dispute/supersession enrichment, bounded frontmatter parsing
and paging, unresolved anchor penalties, nested checksum checks, and
per-question safety gating; all holdout score counts (`R@1`, `R@5`, wrong
first, FP, abstain) remained identical on replay, with 0 extra calls on
no-match classes (`synonym`, `unavailable`) and +0.5 to +1.0 calls (+35 to +69
bytes) on holdout classes that returned candidates.

To reproduce the five-way comparison with unmodified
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
  python3 examples/decision-recall/compare.py --binary "$EXOGRAPH" --with-874 --with-911 --enforce-gates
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
than strict words and `#911` (labeled `words baseline only` when `--with-911`
is omitted) without losing any previously correct first answer, introducing any
new wrong first hit, losing any rename top-five hit, losing any exact/acronym
hit, or adding any unavailable false positive (all checked per question).

### Development

| Class | Method | R@1 | R@5 | Wrong first | FP | Abstain | Bytes | Calls | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| exact | literal | 4/4 | 4/4 | 0 | 0 | 0 | 358 | 1.0 | 1.97 |
| exact | words | 4/4 | 4/4 | 0 | 0 | 0 | 528 | 1.0 | 2.02 |
| exact | #874 | 3/4 | 3/4 | 1 | 0 | 0 | 5504 | 1.0 | 3.20 |
| exact | #911 | 4/4 | 4/4 | 0 | 0 | 0 | 5504 | 1.0 | 3.22 |
| exact | finder | 4/4 | 4/4 | 0 | 0 | 0 | 7644 | 3.0 | 6.19 |
| synonym | literal | 0/1 | 0/1 | 0 | 0 | 1 | 68 | 1.0 | 2.00 |
| synonym | words | 0/1 | 0/1 | 0 | 0 | 1 | 356 | 1.0 | 2.34 |
| synonym | #874 | 1/1 | 1/1 | 0 | 0 | 0 | 6869 | 1.0 | 3.64 |
| synonym | #911 | 1/1 | 1/1 | 0 | 0 | 0 | 6869 | 1.0 | 3.27 |
| synonym | finder | 1/1 | 1/1 | 0 | 0 | 0 | 9855 | 5.0 | 8.63 |
| acronym | literal | 0/2 | 0/2 | 0 | 0 | 2 | 68 | 1.0 | 1.24 |
| acronym | words | 0/2 | 0/2 | 0 | 0 | 2 | 352 | 1.0 | 2.15 |
| acronym | #874 | 2/2 | 2/2 | 0 | 0 | 0 | 4913 | 1.0 | 2.70 |
| acronym | #911 | 2/2 | 2/2 | 0 | 0 | 0 | 4913 | 1.0 | 2.70 |
| acronym | finder | 2/2 | 2/2 | 0 | 0 | 0 | 6542 | 3.0 | 5.48 |
| rename | literal | 0/4 | 0/4 | 2 | 0 | 2 | 236 | 1.0 | 1.40 |
| rename | words | 1/4 | 4/4 | 3 | 0 | 0 | 1250 | 1.0 | 2.28 |
| rename | #874 | 1/4 | 1/4 | 1 | 0 | 2 | 7350 | 1.0 | 3.51 |
| rename | #911 | 3/4 | 4/4 | 1 | 0 | 0 | 7350 | 1.0 | 3.47 |
| rename | finder | 4/4 | 4/4 | 0 | 0 | 0 | 10491 | 3.5 | 7.74 |
| distractor | literal | 1/5 | 2/5 | 2 | 0 | 2 | 299 | 1.0 | 1.37 |
| distractor | words | 0/5 | 5/5 | 5 | 0 | 0 | 696 | 1.0 | 1.98 |
| distractor | #874 | 0/5 | 5/5 | 5 | 0 | 0 | 17255 | 1.0 | 5.98 |
| distractor | #911 | 0/5 | 5/5 | 5 | 0 | 0 | 17255 | 1.0 | 5.99 |
| distractor | finder | 5/5 | 5/5 | 0 | 0 | 0 | 19475 | 4.8 | 11.58 |
| unavailable | literal | - | - | 0 | 0 | 6 | 68 | 1.0 | 1.28 |
| unavailable | words | - | - | 0 | 1 | 5 | 277 | 1.0 | 2.14 |
| unavailable | #874 | - | - | 0 | 1 | 5 | 6313 | 1.0 | 3.01 |
| unavailable | #911 | - | - | 0 | 0 | 6 | 6313 | 1.0 | 3.06 |
| unavailable | finder | - | - | 0 | 0 | 6 | 6313 | 1.0 | 3.08 |

Development gates: **Recall gate PASS**, **Rename gate PASS**,
**First-decision safety gate PASS**. Wrong first dropped from 6 (`#911`) and 8
(`words`) to 0, while correct first rose from 10 (`#911`) and 5 (`words`) to 16.
Tied cross-project queries (`photo proof refunds`, `BTA approval`), active
disputes (`Lantern shifts`, `overnight`), and future replacements are verified
separately in `test_recall.py`.

### Holdout

| Class | Method | R@1 | R@5 | Wrong first | FP | Abstain | Bytes | Calls | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| synonym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 68 | 1.0 | 1.86 |
| synonym | words | 0/6 | 0/6 | 0 | 0 | 6 | 276 | 1.0 | 1.55 |
| synonym | #874 | 0/6 | 0/6 | 0 | 0 | 6 | 13421 | 2.0 | 6.11 |
| synonym | #911 | 0/6 | 0/6 | 0 | 0 | 6 | 13421 | 2.0 | 6.25 |
| synonym | finder | 0/6 | 0/6 | 0 | 0 | 6 | 13421 | 2.0 | 6.47 |
| acronym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 68 | 1.0 | 0.84 |
| acronym | words | 0/6 | 0/6 | 0 | 0 | 6 | 380 | 1.0 | 1.41 |
| acronym | #874 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.29 |
| acronym | #911 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.20 |
| acronym | finder | 6/6 | 6/6 | 0 | 0 | 0 | 13490 | 3.0 | 7.17 |
| rename | literal | 0/6 | 0/6 | 2 | 0 | 4 | 128 | 1.0 | 0.87 |
| rename | words | 1/6 | 2/6 | 2 | 0 | 3 | 363 | 1.0 | 1.28 |
| rename | #874 | 1/6 | 1/6 | 2 | 0 | 3 | 13421 | 2.0 | 6.00 |
| rename | #911 | 1/6 | 2/6 | 2 | 0 | 3 | 13421 | 2.0 | 6.13 |
| rename | finder | 1/6 | 2/6 | 2 | 0 | 3 | 13456 | 2.5 | 6.46 |
| exact | literal | 6/6 | 6/6 | 0 | 0 | 0 | 248 | 1.0 | 0.95 |
| exact | words | 6/6 | 6/6 | 0 | 0 | 0 | 248 | 1.0 | 1.13 |
| exact | #874 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.12 |
| exact | #911 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.18 |
| exact | finder | 6/6 | 6/6 | 0 | 0 | 0 | 13490 | 3.0 | 7.13 |
| distractor | literal | 4/6 | 5/6 | 2 | 0 | 0 | 309 | 1.0 | 1.07 |
| distractor | words | 4/6 | 5/6 | 2 | 0 | 0 | 462 | 1.0 | 1.37 |
| distractor | #874 | 4/6 | 5/6 | 2 | 0 | 0 | 13421 | 2.0 | 6.06 |
| distractor | #911 | 4/6 | 5/6 | 2 | 0 | 0 | 13421 | 2.0 | 6.25 |
| distractor | finder | 3/6 | 5/6 | 1 | 0 | 2 | 13490 | 3.0 | 7.28 |
| unavailable | literal | - | - | 0 | 0 | 4 | 68 | 1.0 | 0.80 |
| unavailable | words | - | - | 0 | 0 | 4 | 226 | 1.0 | 1.31 |
| unavailable | #874 | - | - | 0 | 0 | 4 | 13421 | 2.0 | 5.88 |
| unavailable | #911 | - | - | 0 | 0 | 4 | 13421 | 2.0 | 5.98 |
| unavailable | finder | - | - | 0 | 0 | 4 | 13421 | 2.0 | 6.03 |

Holdout gates: **Recall gate PASS**, **Rename gate PASS**,
**First-decision safety gate FAIL. Keep this experimental.** Exact (6/6),
acronym (6/6), rename top-five coverage (2/6), and unavailable abstentions
(4/4, 0 FP) all stayed intact. Total wrong first fell from 4 to 3 (`distractor`
wrong first moved from 2 to 1 and `distractor` abstentions from 0 to 2), while
`distractor` R@1 moved from 4/6 to 3/6 (`R@5` stayed 5/6) and `rename` wrong
first stayed at 2. Aggregate holdout counts alone cannot establish individual
per-question transitions or which abstention reasons fired.
