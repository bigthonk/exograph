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
   such as `kestrel-api` or `queue_url`, all of its own hits come first. As in the
   server's `words` search, a full match is a line or title of a note that holds every
   word.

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

### The practice set

The 27 questions in [practice/](practice/), with the glossary beside them. The same hand
wrote the questions, the notes and the glossary, so this shows what the client does and
**not** how much it would help you. [results.tsv](practice/results.tsv) has every question.

| class | way | first | top five | outdated first | wrong first | false answer | abstained | calls | bytes | ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| exact | words | 5/5 | 5/5 | - | 0 | 0 | 0 | 1.0 | 432 | 0.25 |
| exact | literal | 3/5 | 3/5 | - | 0 | 0 | 2 | 1.0 | 228 | 0.18 |
| exact | aliases | 5/5 | 5/5 | - | 0 | 0 | 0 | 1.4 | 649 | 0.27 |
| renamed | words | 1/5 | 4/5 | 2/3 | 1 | 0 | 1 | 1.0 | 762 | 0.32 |
| renamed | literal | 0/5 | 0/5 | 0/3 | 0 | 0 | 5 | 1.0 | 81 | 0.19 |
| renamed | aliases | 2/5 | 5/5 | 2/3 | 1 | 0 | 0 | 1.8 | 956 | 0.64 |
| synonym | words | 0/3 | 0/3 | - | 1 | 0 | 2 | 1.0 | 163 | 0.28 |
| synonym | literal | 0/3 | 0/3 | - | 0 | 0 | 3 | 1.0 | 81 | 0.19 |
| synonym | aliases | 2/3 | 3/3 | - | 1 | 0 | 0 | 2.0 | 619 | 0.63 |
| acronym | words | 1/3 | 1/3 | - | 0 | 0 | 2 | 1.0 | 176 | 0.28 |
| acronym | literal | 0/3 | 0/3 | - | 0 | 0 | 3 | 1.0 | 81 | 0.17 |
| acronym | aliases | 3/3 | 3/3 | - | 0 | 0 | 0 | 2.0 | 542 | 0.62 |
| ambiguous | words | 1/4 | 1/4 | - | 1 | 0 | 2 | 1.0 | 460 | 0.24 |
| ambiguous | literal | 0/4 | 0/4 | - | 1 | 0 | 3 | 1.0 | 389 | 0.17 |
| ambiguous | aliases | 2/4 | 3/4 | - | 2 | 0 | 0 | 2.5 | 1288 | 0.74 |
| unlisted | words | 0/2 | 0/2 | - | 0 | 0 | 2 | 1.0 | 81 | 0.27 |
| unlisted | literal | 0/2 | 0/2 | - | 0 | 0 | 2 | 1.0 | 81 | 0.17 |
| unlisted | aliases | 0/2 | 0/2 | - | 0 | 0 | 2 | 1.0 | 129 | 0.29 |
| unavailable | words | - | - | - | 0 | 2 | 3 | 1.0 | 477 | 0.28 |
| unavailable | literal | - | - | - | 0 | 0 | 5 | 1.0 | 81 | 0.18 |
| unavailable | aliases | - | - | - | 0 | 3 | 2 | 1.6 | 651 | 0.61 |
| all | words | 8/22 | 11/22 | 2/3 | 3 | 2 | 12 | 1.0 | 421 | 0.28 |
| all | literal | 3/22 | 3/22 | 0/3 | 1 | 0 | 23 | 1.0 | 154 | 0.18 |
| all | aliases | 14/22 | 19/22 | 2/3 | 4 | 3 | 4 | 1.8 | 747 | 0.62 |

What the glossary did not mend, or made worse:

- "who owns Kestrel" and "when does Kestrel go live" still find the old line first. More
  of the words asked are in it. The line that replaced it is second, and `superseded_by` on the
  old one names it; preferring that is another matter than wording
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
