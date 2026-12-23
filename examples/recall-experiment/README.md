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
most 200 terms with four wordings each, in 64 KiB.

## What the client does

1. It searches for the question as asked. **Without `--glossary` that is all**: the same
   one call, and the server's answer as it came.
2. It looks for the glossary's terms in the question, as whole words in any case (a term
   in capitals, such as `IT`, only in capitals). Names are left as written: `kestrel-api`,
   `KESTREL_URL`, `src/kestrel.rs`, and anything in quotes or backticks.
3. It asks again with the terms replaced, at most eight times, changing only `query`. The
   identity, vaults, path and dates stay those of the question, so an expansion looks
   nowhere the question did not.
4. It answers with five hits (`--limit`): first the full matches of the question as asked,
   in the server's order; then the full matches of each other wording in turn; then
   partial matches, by the share of the words they hold. As in the server's own `words`
   search, a full match is a line or title of a note that holds every word.

Each search made is listed under `searches` with what it replaced, and a hit found in
other words says so in `via`. When full matches of the question fill the answer, nothing
more is searched, and `not_searched` lists what was left. When a term has several
meanings the client does not choose: it shows the hits of each.

## What it finds, and what it costs

```sh
python3 examples/recall-experiment/run.py --binary <exograph> --each
python3 examples/recall-experiment/recall_test.py --binary <exograph>
```

Every question is asked three ways, five hits each: `words` is today's default search
with its partial matches, `literal` is the query as one string, `aliases` is this client.
*First* and *top five* count the pinned line. *Wrong first* means that something was
found and the first hit is not the pinned line. *False answer* means that something was
found though no note the caller may read answers the question. *Bytes* is the mean size
of what the client hands on, and *ms* the median time of a question on a small local
root. These are places found by search, with no model reading them.

### The practice set

The 25 questions in [practice/](practice/), with the glossary beside them. The same hand
wrote the questions, the notes and the glossary, so this shows what the client does and
**not** how much it would help you.

| class | way | first | top five | wrong first | false answer | abstained | calls | bytes | ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| exact | words | 4/4 | 4/4 | 0 | 0 | 0 | 1.0 | 448 | 0.24 |
| exact | literal | 3/4 | 3/4 | 0 | 0 | 1 | 1.0 | 264 | 0.18 |
| exact | aliases | 4/4 | 4/4 | 0 | 0 | 0 | 1.0 | 499 | 0.25 |
| renamed | words | 1/4 | 3/4 | 2 | 0 | 1 | 1.0 | 708 | 0.29 |
| renamed | literal | 0/4 | 0/4 | 0 | 0 | 4 | 1.0 | 81 | 0.17 |
| renamed | aliases | 2/4 | 4/4 | 2 | 0 | 0 | 1.8 | 904 | 0.55 |
| synonym | words | 0/3 | 0/3 | 1 | 0 | 2 | 1.0 | 163 | 0.25 |
| synonym | literal | 0/3 | 0/3 | 0 | 0 | 3 | 1.0 | 81 | 0.16 |
| synonym | aliases | 2/3 | 3/3 | 1 | 0 | 0 | 2.0 | 619 | 0.56 |
| acronym | words | 1/3 | 1/3 | 0 | 0 | 2 | 1.0 | 176 | 0.27 |
| acronym | literal | 0/3 | 0/3 | 0 | 0 | 3 | 1.0 | 81 | 0.16 |
| acronym | aliases | 3/3 | 3/3 | 0 | 0 | 0 | 2.0 | 542 | 0.56 |
| ambiguous | words | 1/4 | 1/4 | 1 | 0 | 2 | 1.0 | 460 | 0.24 |
| ambiguous | literal | 0/4 | 0/4 | 1 | 0 | 3 | 1.0 | 389 | 0.17 |
| ambiguous | aliases | 2/4 | 3/4 | 2 | 0 | 0 | 2.5 | 1288 | 0.72 |
| unlisted | words | 0/2 | 0/2 | 0 | 0 | 2 | 1.0 | 81 | 0.26 |
| unlisted | literal | 0/2 | 0/2 | 0 | 0 | 2 | 1.0 | 81 | 0.16 |
| unlisted | aliases | 0/2 | 0/2 | 0 | 0 | 2 | 1.0 | 129 | 0.28 |
| unavailable | words | - | - | 0 | 2 | 3 | 1.0 | 368 | 0.27 |
| unavailable | literal | - | - | 0 | 0 | 5 | 1.0 | 81 | 0.17 |
| unavailable | aliases | - | - | 0 | 3 | 2 | 1.6 | 651 | 0.58 |
| all | words | 7/20 | 9/20 | 4 | 2 | 12 | 1.0 | 379 | 0.26 |
| all | literal | 3/20 | 3/20 | 1 | 0 | 21 | 1.0 | 160 | 0.17 |
| all | aliases | 13/20 | 17/20 | 5 | 3 | 4 | 1.7 | 710 | 0.55 |

What the glossary did not mend, or made worse:

- `mercury` is a project's old name and also a metal. Five lines about the metal match in
  full and fill the answer; the project is not looked for. `not_searched` says so.
- "undo a release" and "money back" still find nothing: nobody wrote those pairs down.
- "PTO carryover" had no answer and found nothing. It now finds the line on booking annual
  leave, which does not answer it either.
- "weekly rotation" has the right line second. Credential rotation, which runs weekly, is a
  full match of the words asked and stays first.

The runner also fails unless, for every question: the client without a glossary makes the
same call and gives the same answer; the full matches of the words asked keep their
places; every hit is from a vault the caller may read; and the answers are the same after
the index is rebuilt, and again after the vaults that the caller may not read are deleted.
