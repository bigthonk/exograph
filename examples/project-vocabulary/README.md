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
| Another line contradicts it, or retires these words without naming a line | `disputed`. Not used |
| Marked `inferred` or `hunch` | `not stated`. An assistant's guess is not used |
| No source the reader can open | `no cited origin`. Not used |
| In a vault the reader cannot see | Not used, and not mentioned |
| No term for the words | `terms` is empty |

A term works in one direction. If engineers also search for what support wrote, record a
second line. Words match whole and in any letter case, but not in another form: "grey
seats" is a different term. A term line is never a candidate itself, unless it replaced an
ordinary line.

## Limits

- One scan serves the question and all rewrites, so a lookup makes the calls of one
  decision-recall search: at most 12, of 50 lines each.
- At most 8 rewrites, with up to 3 terms replaced in each. Past that `withheld` says why,
  and only the question's own candidates are given.
- At most 5 candidates, 5 assisted candidates and 12 terms, and 32 KiB printed. `omitted`
  counts what did not fit. The question's own candidates are the last to go.
- An incomplete scan gives an error and no candidates, as in decision-recall. Narrow it
  with `--project`.
- decision-recall needs every word of a question on one line, and that holds after a term
  is put in. Two or three words work better than a sentence.
