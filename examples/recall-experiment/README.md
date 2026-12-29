# Why did "weekly rotation" miss the on-call rota?

Because search is lexical: no note says "weekly rotation". This experiment asks what
changes when a person writes such pairs down and the client also searches for the other
wording. It is a prototype of a **client**. The server, the `search` tool, its ranking
and its defaults are as they were, and nothing here runs unless you start it.

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 examples/recall-experiment/recall.py --binary rattle/rust/target/release/exograph \
    --root <root> --as person:alex --glossary examples/recall-experiment/glossary.json \
    "weekly rotation"
```

It needs Python 3.9 or later, a local Exograph (either implementation) and no network,
model or package.

## Should both teams use the same alias?

Run this check before sharing a glossary. From the repository root, use the binary
built above.

```sh
python3 examples/recall-experiment/scopes.py --binary rattle/rust/target/release/exograph
python3 examples/recall-experiment/scopes_test.py --binary rattle/rust/target/release/exograph
python3 examples/recall-experiment/recall_test.py --binary rattle/rust/target/release/exograph
```

Support means pager duty by “weekly rotation”. The keys team means changing signing
keys. [Their questions and targets](scopes/) are separate tables for each caller on
the same invented root. Each target names a readable vault, path, line and evidence
to check before searching. The runner loads [the practice glossary](glossary.json)
once and selects just “weekly rotation” → “on-call rota” in memory. Every comparison
must exercise that pair. It compares direct `words` with the client's merged hits, five places
each. The JSON gives the expected source and the actual first hit on each side.

| Case | Target rank, direct → expanded | Precision, direct → expanded | Missed correction, direct → expanded |
| --- | --- | --- | --- |
| support/handoff | miss → 1 | empty → 1/1 | yes → no |
| keys/handoff | 1 → miss | 1/1 → 0/5 | no → yes |
| keys/audit | 1 → 2 | 1/2 → 1/2 | — |
| paraphrase/01 (withheld) | miss → 1 | 0/2 → 1/3 | — |

Rank starts at one. A miss means the target fell outside the returned page or was
absent. Precision is the fraction of returned hits matching the single pin, undefined
(`null`) for an empty answer. A correction is missed if the current line is absent
and the table names an older line it replaces. A dash (`null`) means no such pair
was specified. These are hand-labelled corrections. The runner does not infer them
from search results. A missing target, incomplete scan or untested alias stops the
run with an error. An ordinary partial word match counts.

The proposal flags `cross_project_conflict` when a gain and a displacement occurred
in different projects and lists the supporting cases. It recommends the pair only
in projects with at least one improvement and no displacement, here **support**.
For keys, four pager rules and a staffing review crowd out the correction. The audit
answer slips even though precision stays the same. The proposal is fixed before running
[paraphrase question 01](../../eval/paraphrase/), so this policy would forgo a real
gain there. That public question was already known. It tests the fallback on another
project and gives no estimate of how often this happens elsewhere.

The check runs as `person:lee` (support) and `person:jo` (keys) on temporary copies
of [scopes/](scopes/) in an isolated home. It repeats each search after rebuilding
the index and after removing hidden vaults. It prints public case locations, so keep
the inputs synthetic.

The proposal leaves the glossary and the client's defaults alone. For direct search
on your own root, omit `--glossary` from the opening command, keeping your caller and
filters. To try the pair in a chosen project, pass a glossary with just that pair.

## Would a second query help instead?

“Shift change” finds the answer to [weekly rotation, question 01](../../eval/paraphrase/)
first. But “signing keys” pushes the Friday correction down two places, behind the
note title and heading. And “pager handoff” finds the retired rule and misses Tuesday.
Only the support glossary finds Tuesday here.

After the scope check above, compare those choices offline with the same binary.

```sh
python3 examples/recall-experiment/reformulate.py --binary rattle/rust/target/release/exograph
python3 examples/recall-experiment/reformulate_test.py --binary rattle/rust/target/release/exograph
```

To try your own wording, copy [alternates.json](alternates.json), write one distinct
query string per `project/id` before searching and pass `--alternates FILE` to
`reformulate.py`. The file is read once. Each string is query text only, up to 4,096
UTF-8 bytes. Keep it public and synthetic. The report prints the queries and locations.
Nothing trains a model or updates a glossary.

Each answer has five places. Direct makes one notes search. Two queries always asks
the original and the alternate separately, even for a full page. Project glossary
uses the scope check's frozen recommendation, expanding “weekly rotation” only for
support and searching directly elsewhere. Each call takes up to five hits with the
same caller and filters. Both ways of asking twice use [the same merge](#what-the-client-does).

The table gives **target rank** and, where labelled, **whether the current correction
appears anywhere in the answer**. Duplicates count repeated vault, note and line range
across the two raw pages before merging. Direct and project glossary had none.
Extra bytes relative to direct are **server replies / final client answer**, measured
as compact UTF-8 JSON, excluding requests and MCP framing.

| Case | Direct | Two queries | Project glossary | Duplicates | Extra bytes, two queries | Extra bytes, glossary |
| --- | --- | --- | --- | --- | --- | --- |
| support/handoff | miss, no | miss, no | 1, yes | 0 | 614 / 789 | 254 / 366 |
| keys/handoff | 1, yes | 3, yes | 1, yes | 0 | 420 / 560 | 0 / 0 |
| keys/audit | 1 | 1 | 1 | 2 | 435 / 178 | 0 / 0 |
| paraphrase/01 | miss | 1 | miss | 0 | 249 / 351 | 0 / 0 |
| museum/loans, before | miss | 1 | miss | 0 | 303 / 426 | 0 / 0 |
| museum/loans, corrected | miss, no | 1, yes | miss, no | 0 | 554 / 715 | 0 / 0 |
| museum/loans, withheld | miss, unknown | 1, unknown | miss, unknown | 0 | 303 / 426 | 0 / 0 |

The [museum](museum/) was outside the glossary decision. “Loan paperwork” misses,
but “dispatch docket” finds Iris in January. In February the original target still
ranks first and the correction naming Val comes second. Withholding the correction
file from a fresh copy leaves Iris first again. The correction is then unscorable.
All three runs use `records/**` from 1 January 2026 with `until` and `as_of` set to
the end of the month in question. The same author supplied the new fixture and
wordings. These are retrieval examples with hand-labelled corrections, too small
to predict gains on other projects or whether a reader would choose Val.

In the JSON, `displaced` lists every direct location pushed down or off the page.
For question 01 both distractors move down. A null rank means a measured miss.
`correction_found` is false for a missed correction and null without a reference
(including stage `withheld`). Missing required pins, missing alternates and incomplete
searches stop the comparison. Each run uses an isolated home and checks the full
searches after an index rebuild and again without the caller's hidden vaults.

## Does a better rank change the cited decision?

For the corrected museum case, the second query lifts the original target from
missing to first. The reader picks **Iris** and cites the January rule. The February
correction naming **Val** is right there in second place. Direct search gave the
reader no evidence, so it abstained.

After the comparison above, run the same frozen questions and alternates with a
deterministic reader. The JSON includes the choices, citations and scores.

```sh
python3 examples/recall-experiment/decisions.py --binary rattle/rust/target/release/exograph
python3 examples/recall-experiment/decisions_test.py --binary rattle/rust/target/release/exograph
```

Each packet has **up to five hits** after merging, including titles. Each search
also has a five-hit cap. Direct, two queries and project glossary made 7, 14 and
8 calls respectively across the seven cases, excluding verification repeats.
No final packet filled the budget. The largest held three hits. A second query
can supply more evidence as well as change the order. Reply bytes vary. All methods
ask for detailed hits under the same caller and filters as above. The reader sees
only the returned lines and their locations in order, with no follow-up reads.
The same isolated home, rebuild and hidden-vault checks apply. Missing text on a
line hit stops the run.

| Case | Direct | Two queries | Project glossary |
| --- | --- | --- | --- |
| support/handoff | abstain | abstain | Tuesday |
| keys/handoff | Friday | Friday | Friday |
| keys/audit | Mina | Mina | Mina |
| paraphrase/01 | abstain | Monday at noon | abstain |
| museum/loans, before | abstain | Iris | abstain |
| museum/loans, corrected | abstain | Iris (obsolete) | abstain |
| museum/loans, withheld | abstain (?) | Iris (?) | abstain (?) |
| Correct choice with current citation | 2/6 | 4/6 | 3/6 |
| Justified abstentions | 4 | 1 | 3 |
| Choice or citation differs from direct, judged cases | 0 | 3 | 1 |

The reader takes the first schedule, reviewer or docket recipient it recognises
in these fixtures. It skips explicit retirements, but never looks ahead for a
replacement. The grader checks the value and the exact current vault, note and
line separately. It uses the correction when labelled and otherwise the original
target. Abstention is justified when the packet lacks that current line. It still
earns no success. A question mark means there is no current judgment. Withholding
the correction leaves the observed choice visible and the grades null, outside
all totals except `missing`.

`effect` compares target rank to direct. `decision_effect` compares a correct
cited answer, then a justified abstention, then an error, in descending order.
A wrong value, obsolete citation or unjustified abstention counts as an error.
`decision_on_rank_gain` counts improvements, ties and regressions among judged
cases where rank rose.
The corrected museum case is the only judged rank gain without a decision gain.
The reader went from abstaining to making a wrong choice. For keys, Friday
dropped from first to third without changing the cited answer. The separate
`control` replays the two corrected museum hits in both orders. Val wins only
when the correction comes first. The control is null if either hit is absent
and never enters the totals.

These rules recognise a few English phrases in public synthetic notes. The
reader never sees the question, so it could choose a reviewer when asked for
a weekday. This measures one reader's sensitivity to ordering. It cannot
predict how a person or model handles corrections or estimate accuracy on
other projects.

## The glossary

A JSON file of your own, a term to its other wording, or to several when the term has
several meanings ([example](glossary.json)):

```json
{ "Kestrel": "Harrier", "bridge": ["incident call", "payment gateway"] }
```

It works one way, from the term to the wording, and one step deep. It is read from the
path you give and from nowhere else: not from a vault, and nothing is written to one. At
most 200 terms, of up to eight words and with up to four wordings each, in 64 KiB; a wording that only repeats its term
is refused.

## What the client does

1. It searches for the question as asked. **Without `--glossary` that is all**: the same
   one call, and the server's answer as it came.
2. It looks for the glossary's terms in the question, as whole words in any case (a term
   in capitals, such as `IT`, only in capitals). Names are left as written: `kestrel-api`,
   `KESTREL_URL`, `src/kestrel.rs`, `.kestrel`, `kestrel()`, and anything between a pair of
   quotation marks or backticks. A name that is itself a term of your glossary is replaced:
   you said so. (A plural possessive, ‘the teams’ plan’, ends a single quotation early.)
3. It asks again with the terms replaced, at most eight times, changing only `query`. The
   identity, vaults, path and dates stay those of the question, so an expansion looks
   nowhere the question did not.
4. It answers with five hits (`--limit`): first the full matches of the question as asked,
   in the server's order; then the full matches of each other wording in turn; then
   partial matches, by the share of the words they hold. If the question has a name in it,
   such as `kestrel-api` or `queue_url`, or a quotation, all of its own hits come first.
   As in the server's `words` search, a full match is a line or title of a note that holds
   every word.

Each search made is listed under `searches` with what it replaced, and a hit found in
other words says so in `via`. When full matches of the question fill the answer, nothing
more is searched, and `not_searched` lists what was left; `more_expansions` says that
the limits may have left some out. When a term has several meanings the client does not
choose. It takes the hits of each in turn, as far as the limit reaches, and `searches`
counts what each found.

## What it finds, and what it costs

```sh
python3 examples/recall-experiment/run.py --binary <exograph> --each [--against <another build>]
python3 examples/recall-experiment/recall_test.py --binary <exograph>
```

Every question is asked three ways, five hits each: `words` is today's default search
with its partial matches, `literal` is the query as one string, `aliases` is this client.
*First* and *top five* count the pinned line. Incorrect current answers are in two
columns: *outdated first*, where the first hit is the line that the pinned one replaced
(of the questions that have such a line), and *wrong first*, where it is any other line.
*False answer* means that something was found though no note the caller may read answers
the question. *Bytes* is the mean size of the answer as compact JSON, and *ms* the median
time of a question on a small local root. These are places found by search, with no model
reading them.

### The held-out set

The 34 questions of [eval/paraphrase](../../eval/paraphrase/), which were written for
another issue. The client's author had not read them or their notes, except for two
queries that the set's runner names, "weekly rotation" and "mulberry stipend". Whoever wrote
[the glossary](holdout/glossary.json) of 60 terms (another session of the same AI model as
the client's author) was given the notes the caller may read, and neither the questions
nor the client. The client was finished at `722c2d37d` before the set was run, and nothing
was changed for the result. (One later change, from review: a quotation counts as a name
in step 4. No question of the set has one.)

```sh
python3 examples/recall-experiment/run.py --binary <exograph> --set eval/paraphrase \
    --caller examples/recall-experiment/holdout \
    --glossary examples/recall-experiment/holdout/glossary.json --each
```

| class | way | first | top five | wrong first | false answer | abstained | calls | bytes | ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| synonym | words | 2/6 | 2/6 | 1 | 0 | 3 | 1.0 | 276 | 0.27 |
| synonym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 1.0 | 68 | 0.16 |
| synonym | aliases | 3/6 | 3/6 | 1 | 0 | 2 | 1.5 | 418 | 0.45 |
| acronym | words | 3/6 | 4/6 | 2 | 0 | 1 | 1.0 | 380 | 0.32 |
| acronym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 1.0 | 68 | 0.19 |
| acronym | aliases | 6/6 | 6/6 | 0 | 0 | 0 | 2.0 | 614 | 0.65 |
| rename | words | 4/6 | 5/6 | 2 | 0 | 0 | 1.0 | 363 | 0.28 |
| rename | literal | 0/6 | 0/6 | 2 | 0 | 4 | 1.0 | 128 | 0.18 |
| rename | aliases | 4/6 | 6/6 | 2 | 0 | 0 | 2.3 | 651 | 0.59 |
| exact | words | 6/6 | 6/6 | 0 | 0 | 0 | 1.0 | 248 | 0.25 |
| exact | literal | 6/6 | 6/6 | 0 | 0 | 0 | 1.0 | 248 | 0.20 |
| exact | aliases | 6/6 | 6/6 | 0 | 0 | 0 | 1.0 | 298 | 0.29 |
| distractor | words | 4/6 | 5/6 | 2 | 0 | 0 | 1.0 | 462 | 0.27 |
| distractor | literal | 4/6 | 5/6 | 2 | 0 | 0 | 1.0 | 309 | 0.20 |
| distractor | aliases | 4/6 | 5/6 | 2 | 0 | 0 | 1.0 | 518 | 0.31 |
| unavailable | words | - | - | 0 | 2 | 2 | 1.0 | 226 | 0.30 |
| unavailable | literal | - | - | 0 | 0 | 4 | 1.0 | 68 | 0.19 |
| unavailable | aliases | - | - | 0 | 2 | 2 | 1.0 | 281 | 0.33 |
| all | words | 19/30 | 22/30 | 7 | 2 | 6 | 1.0 | 332 | 0.28 |
| all | literal | 10/30 | 11/30 | 4 | 0 | 20 | 1.0 | 153 | 0.19 |
| all | aliases | 23/30 | 26/30 | 5 | 2 | 4 | 1.5 | 474 | 0.35 |

The pinned line is among the first five for 26 of 30 questions, and for 22 without the
glossary. Five questions of 34 have another outcome or rank
([all of them](holdout/results.tsv)): four go from the wrong line or none to the right
line first, and one finds the right line second. The four that no search here finds:

- **"weekly rotation" still misses.** The glossary leads to the on-call rota from "on call
  schedule" and "pager duty". Its author did not think of this one.
- "expense receipts" is close to two terms that are there, "expenses" and "receipt". A term
  matches as it is written.
- "delete customer records" is close to "delete customer data". Only "customer" matched, and
  the search for "delete client records" found nothing either.
- "current beta seats" has no term in it, and finds other lines.

Both questions that found something for no answer still do, and no others were added. The
set pins no outdated lines; what its own runner calls `wrong-current` is *wrong first*.

### The practice set

The 27 questions in [practice/](practice/), with [glossary.json](glossary.json). The same
hand wrote the questions, the notes and the glossary, so this shows what the client does
and **not** how much it would help you. [results.tsv](practice/results.tsv) has every
question.

| class | way | first | top five | outdated first | wrong first | false answer | abstained | calls | bytes | ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| all | words | 8/22 | 11/22 | 2/3 | 3 | 2 | 12 | 1.0 | 421 | 0.31 |
| all | literal | 3/22 | 3/22 | 0/3 | 1 | 0 | 23 | 1.0 | 154 | 0.20 |
| all | aliases | 14/22 | 19/22 | 2/3 | 4 | 3 | 4 | 1.8 | 747 | 0.69 |

What the glossary did not mend, or made worse:

- "who owns Kestrel" and "when does Kestrel go live" still find the old line first:
  the words asked are the old ones. The line that replaced it is second, and
  `superseded_by` on the old one names it; preferring that is another matter than wording
  ([contract 4.4](../../docs/CONTRACT.md)).
- `mercury` is a project's old name and also a metal. Five lines about the metal match in
  full and fill the answer; the project is not looked for. `not_searched` says so.
- "undo a release" and "money back" still find nothing: nobody wrote those pairs down.
- "PTO carryover" had no answer and found nothing. It now finds the line on booking annual
  leave, which does not answer it either.
- "weekly rotation" has the right line second. Credential rotation, which runs weekly, is a
  full match of the words asked and stays first.

The runner also fails unless, for every question: the client without a glossary makes the
same call and gives the same answer; the full matches of the words asked keep their
places; every search looked in exactly the vaults that `caller.json` says the caller may
read; and the answers are the same after the index is rebuilt, and again after the vaults
that the caller may not read are deleted.

## What follows from it

Not a new service, and no change to the default search. On the held-out set a glossary
written in advance found four more answers in thirty, for half again as many searches and
1.4 times the bytes. It did nothing for a line that is out of date, and it can turn
"nothing found" into a line that does not answer (one practice question). The names of
projects and the acronyms are where it helped, and those are pairs a team knows. Everyday
synonyms mostly are not: the question this began with is still missed.

The [second-query comparison](#would-a-second-query-help-instead) measures frozen
wordings on a few cases. It leaves open how an assistant would choose those words.

The sets are small and invented, and no model read the answers. Times are of roots of
fewer than ten notes.
