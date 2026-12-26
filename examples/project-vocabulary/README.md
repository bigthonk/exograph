# Project vocabulary

Support says "grey seat". The engineers wrote "seat hold". A search for one does not
find the other. This opt-in example lets a person record that once, with the source it
came from. Any client that can read the project can then use it.

The lookup asks [decision-recall](../decision-recall/) your question as you wrote it.
Then it asks again with recorded terms put in, and keeps the two results apart. Nothing
it returns is an answer: `current_answer` is always null, and every line is a candidate
to open and check.

## Try it

You need Python 3.11 or later, Git and the portable build. From the repository root:

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
example=examples/project-vocabulary
root=$(mktemp -d)
cp -R "$example/development/." "$root/"
"$EXOGRAPH" sync --root "$root" --no-fetch
python3 "$example/vocabulary.py" --binary "$EXOGRAPH" --root "$root" \
  --as agent:deck --for person:noor --project booking "grey seat expires"
```

`candidates` is empty, because no line holds those words. `assisted` has the rule about
the seat hold, the words that were searched for and the term that led there.

## Record a term once

A term is one line in any note of the project's directory. Save it with `note_append`,
from any client that may write there:

```json
{"vault": "org", "note": "booking/support-words.md", "title": "Support words",
 "observations": [{"category": "fact", "provenance": "stated",
  "text": "Term: \"parked seat\" can mean \"seat hold\"",
  "sources": [{"title": "Support calls 2026-10-02"}]}]}
```

The words on the left are what people say. Those on the right are what the notes say.
Each side takes up to 80 characters. The source is a note under `sources/` that shows
somebody using the words. For a new note leave out `expected_checksum`. To add to a note,
give its checksum. Your assistant can make the call if you ask it to.

That is all. Another person's client, or yours tomorrow, runs the same lookup and finds the
term. There is no list to copy and nothing is cached.

To take a term back, replace its line. The line id is in every answer that shows the term:

```json
{"vault": "org", "note": "booking/support-words.md", "expected_checksum": "<checksum>",
 "observations": [{"category": "supersedes", "provenance": "stated",
  "text": "Term: \"parked seat\" is retired [[Support words#^<line id>]]",
  "sources": [{"title": "Support calls 2026-10-02"}]}]}
```

To correct it, write `can mean "..."` in place of `is retired`.

## What a term does

| Case | What happens |
|---|---|
| The question's own words find lines | They stay in `candidates`, unchanged and first |
| One term, several meanings | Every meaning is tried. The term and the answer say `ambiguous` |
| Same words in two projects | A term leads only to lines of its own vault and exact directory, or to a line that replaced one of them |
| Replaced, retired or past its end date | Shown under `terms` as `ended`, with the line that replaced it. Not used |
| Starts later | `not yet in force`. Not used |
| Another line contradicts it, or retires these words without naming a line | `disputed`, with that line. Not used |
| Marked `inferred` or `hunch` | `not stated`. An assistant's guess is not used |
| No source the reader can open | `no cited origin`. Not used |
| In a vault the reader cannot see | Not used, and not mentioned |
| No term for the words | `terms` is empty |

A term works in one direction. If engineers also search for what support wrote, record a
second line. Words match whole and in any letter case, but not in another form: "grey
seats" is a different term. Capitals count only where they make initials: decision-recall
looks for the initials of "BTA", not of "bta". A term line is never a candidate itself,
unless it replaced an ordinary line. A line that says more than the term, such as "on the
second floor only", is no term and stays an ordinary line.

Two notes can hold the same term line with the same line id. A line that contradicts one
of them should name the note by its path, `[[booking/support-words.md#^<line id>]]`. By a
title the lookup cannot tell which is meant, and sets both aside.

## Limits

- One scan serves the question and all rewrites, so a lookup makes the calls of one
  decision-recall search: at most 12, of 50 lines each.
- At most 8 rewrites, with up to 3 terms replaced in each. Past that `withheld` says why,
  and only the question's own candidates are given.
- At most 5 candidates, 5 assisted candidates and 12 terms, and 32 KiB printed. `omitted`
  counts what this lookup left out. The question's own candidates are the last to go.
- decision-recall gives five lines a search and does not say when there were more. If any
  search gave five, `more_possible` is true.
- An incomplete scan gives an error and no candidates, as in decision-recall. Narrow it
  with `--project`.
- decision-recall needs every word of a question on one line, and that holds after a term
  is put in. Two or three words work better than a sentence.

## Measurements

```sh
python3 "$example/test_vocabulary.py"
python3 "$example/evaluate.py" --binary "$EXOGRAPH"
python3 "$example/evaluate.py" --binary "$EXOGRAPH" --set heldout
python3 "$example/evaluate.py" --binary "$EXOGRAPH" --set paraphrase
```

Three methods get the same question and directory. **words** is `search` in mode `words`
without its partial matches. **finder** is decision-recall. Both run on a copy without the
vocabulary notes, which is the project before anyone recorded a term. **assisted** is this
lookup, scored on `candidates` followed by `assisted`.

"By term" counts the lines found in the first five only because of a term. The rest of
R@5 is unaided. "Wrong 1st" is a first line other than the expected one. "FP" is any line
for a question that has no answer. "Read" is the mean size of the answers from the
server in bytes, and "Printed" that of what the finder or the lookup prints. Times are from one run of a debug
build on Linux and will differ.

The run stops if the lookup's `candidates` are not exactly those of the finder, if a
recorded term holds a case id, an expected line or its line id, or if any part of an answer
names a private vault.

### Held-out questions

| Class | Method | R@1 | R@5 | By term | Wrong 1st | FP | Empty | Read | Calls | Printed | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| synonym | words | 0/24 | 0/24 | - | 0 | 0 | 24 | 194 | 1.0 | - | 3.4 |
| synonym | finder | 0/24 | 0/24 | - | 0 | 0 | 24 | 8598 | 1.0 | 68 | 5.1 |
| synonym | assisted | 13/24 | 13/24 | 13 | 0 | 0 | 11 | 15476 | 1.0 | 1183 | 9.1 |
| acronym | words | 0/4 | 0/4 | - | 0 | 0 | 4 | 358 | 1.0 | - | 2.9 |
| acronym | finder | 4/4 | 4/4 | - | 0 | 0 | 0 | 8361 | 1.0 | 709 | 4.9 |
| acronym | assisted | 4/4 | 4/4 | 0 | 0 | 0 | 0 | 14734 | 1.0 | 851 | 7.4 |
| rename | words | 0/3 | 2/3 | - | 2 | 0 | 1 | 686 | 1.0 | - | 2.5 |
| rename | finder | 2/3 | 2/3 | - | 0 | 0 | 1 | 9057 | 1.0 | 627 | 5.4 |
| rename | assisted | 2/3 | 2/3 | 0 | 0 | 0 | 1 | 17020 | 1.0 | 1029 | 7.8 |
| exact | words | 6/6 | 6/6 | - | 0 | 0 | 0 | 726 | 1.0 | - | 3.9 |
| exact | finder | 6/6 | 6/6 | - | 0 | 0 | 0 | 8843 | 1.0 | 657 | 4.4 |
| exact | assisted | 6/6 | 6/6 | 0 | 0 | 0 | 0 | 16188 | 1.0 | 799 | 9.1 |
| distractor | words | 2/5 | 2/5 | - | 0 | 0 | 3 | 388 | 1.0 | - | 2.4 |
| distractor | finder | 2/5 | 2/5 | - | 0 | 0 | 3 | 8532 | 1.0 | 306 | 4.1 |
| distractor | assisted | 4/5 | 5/5 | 3 | 1 | 0 | 0 | 15072 | 1.0 | 1801 | 7.3 |
| unavailable | words | - | - | - | 0 | 0 | 9 | 100 | 1.0 | - | 2.4 |
| unavailable | finder | - | - | - | 0 | 0 | 9 | 8772 | 1.0 | 68 | 4.1 |
| unavailable | assisted | - | - | 0 | 0 | 1 | 8 | 15911 | 1.0 | 706 | 8.0 |

The recorded terms found 13 of 24 decisions asked for in another team's words. Without
them neither method found any. Every exact hit stayed first. The 11 misses:

| Why | Questions |
|---|---|
| Nobody recorded a term for these words | 7 |
| A term was used, and another word of the question is not on the line | 3 |
| The only term had been retired | 1 |

**The script's gate fails, and exits with 1.** It asks for no more wrong first lines and
no more false positives than the finder. The lookup has one of each, both from "statement",
which people there use for three things. In billing it has two meanings, and the line of the
wrong one comes first, with both marked `ambiguous`. In mobile the one recorded meaning is
not the one asked for, and nothing in the answer can tell the reader that. So a common word
makes a poor term, and an assisted line needs a look at the words it was searched by.
The scores hold the lookup to the meaning I had in mind. Somebody who used the word in the
recorded sense would have been served.

It also reads about twice as much as the finder on this set, because the scan covers the
vocabulary notes too.

How far to trust these numbers: the lookup, notes and vocabulary were committed in
`cd0ca75b8`, the questions in `f6ffe29bd`, and the first run came after. No question or term
has changed since. One check of the script was narrowed before that run: it had refused
questions that consist of a term alone. Fixes from review came after the first run. The
same questions then gave the same results, except for times and printed bytes. But one author wrote both the terms and the
questions, in that order and knowing the terms, for an invented company. The set shows what the lookup does with
terms that exist and with terms that do not. It does not show how often real colleagues
will have recorded the word somebody asks with.

### The questions of #874

The [paraphrase set](../../eval/paraphrase/) that decision-recall was measured on has no
recorded terms, and none were written for it, because its notes and questions are kept out
of development. So the lookup gives the finder's answers, for the same calls and bytes:

| Class | Method | R@1 | R@5 | By term | Wrong 1st | FP | Empty | Read | Calls | Printed | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| synonym | words | 0/6 | 0/6 | - | 0 | 0 | 6 | 276 | 1.0 | - | 4.8 |
| synonym | finder | 0/6 | 0/6 | - | 0 | 0 | 6 | 13421 | 2.0 | 68 | 7.4 |
| synonym | assisted | 0/6 | 0/6 | 0 | 0 | 0 | 6 | 13421 | 2.0 | 210 | 10.4 |
| acronym | words | 0/6 | 0/6 | - | 0 | 0 | 6 | 380 | 1.0 | - | 2.3 |
| acronym | finder | 6/6 | 6/6 | - | 0 | 0 | 0 | 13421 | 2.0 | 653 | 7.7 |
| acronym | assisted | 6/6 | 6/6 | 0 | 0 | 0 | 0 | 13421 | 2.0 | 795 | 8.3 |
| rename | words | 1/6 | 2/6 | - | 2 | 0 | 3 | 363 | 1.0 | - | 1.8 |
| rename | finder | 1/6 | 1/6 | - | 2 | 0 | 3 | 13421 | 2.0 | 335 | 7.0 |
| rename | assisted | 1/6 | 1/6 | 0 | 2 | 0 | 3 | 13421 | 2.0 | 477 | 7.1 |
| exact | words | 6/6 | 6/6 | - | 0 | 0 | 0 | 248 | 1.0 | - | 1.5 |
| exact | finder | 6/6 | 6/6 | - | 0 | 0 | 0 | 13421 | 2.0 | 595 | 7.0 |
| exact | assisted | 6/6 | 6/6 | 0 | 0 | 0 | 0 | 13421 | 2.0 | 737 | 7.9 |
| distractor | words | 4/6 | 5/6 | - | 2 | 0 | 0 | 462 | 1.0 | - | 2.1 |
| distractor | finder | 4/6 | 5/6 | - | 2 | 0 | 0 | 13421 | 2.0 | 778 | 8.0 |
| distractor | assisted | 4/6 | 5/6 | 0 | 2 | 0 | 0 | 13421 | 2.0 | 920 | 7.8 |
| unavailable | words | - | - | - | 0 | 0 | 4 | 226 | 1.0 | - | 1.8 |
| unavailable | finder | - | - | - | 0 | 0 | 4 | 13421 | 2.0 | 68 | 7.8 |
| unavailable | assisted | - | - | 0 | 0 | 0 | 4 | 13421 | 2.0 | 210 | 7.2 |

All 12 misses in the first five have no recorded term: 6 synonyms, 5 renames and 1
distractor. The six synonyms of that issue stay unfound until somebody records their words.

### Development questions

The lookup found 4 of 5 synonyms against 0 for the others, kept both exact lines first and
had no wrong first line or false positive. These questions shaped the code, so they
support no claim.

**Keep this opt-in.** It is worth using where a team keeps its terms, for a second look when
a search comes back empty.
