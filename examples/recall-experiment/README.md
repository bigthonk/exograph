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

An assistant can also ask a second time in its own words, with no glossary at all. That
was not measured here, and would be the thing to compare with before building any of this
into a client.

The sets are small and invented, and no model read the answers. Times are of roots of
fewer than ten notes.
