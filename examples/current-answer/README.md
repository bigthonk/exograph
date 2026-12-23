# Which decision holds now?

The support rota used to change hands on Tuesday. The line that replaced it says "Handover
is every Thursday morning" and never mentions the rota. Search for `support rota` and the
first hit is Tuesday. This client answers Thursday, and shows both lines with their sources.

Try it on recorded responses. It needs Python 3.9 or later and nothing else:

```sh
python3 examples/current-answer/current_answer.py --replay "support rota" --on 2026-12-10
```

Ask your own root:

```sh
python3 examples/current-answer/current_answer.py --root <root> --as person:<you> "support rota"
```

`--project <title or path>` answers from one note, `--vault` from one vault, `--on` for
another day, and `--json` prints every field. The binary is `exograph` on PATH, or
`--binary`. Give words the recorded line would hold, not a sentence.

## What the answer means

| State | Means |
|---|---|
| `current` | One line holds on that day. |
| `disputed` | More than one line holds: one contradicts another, or they match and neither replaces the other. All are shown, and the client picks none. |
| `previous` | Nothing holds on that day, but something did. |
| `unknown` | The record does not settle it. `reason` says why: nothing matches, only an inference matches, a line has no date, several projects share the name, or there was too much to read. |

An `unknown` answer can still list lines it found, so read `state` first. Each line comes
with its exact text, vault, file, line number, note checksum, author and dates. Its
evidence is a cited source, code, or a plain `NO SOURCE` or `SOURCE NOT FOUND`. Lines that
start later are listed as upcoming, and inferences that nobody endorsed as unconfirmed.

## How it works

The client calls `search`, `read` and `links` as they are. It never writes.

1. Search the notes twice: without a date, for every wording there ever was, and with
   `as_of`, for what the server says holds that day.
2. Keep the lines that, with their note's title, hold every word. A `words` search also
   returns lines holding only one of the words when the note holds them all. Those become leads.
3. Read each line exactly. Follow what replaces it and what it replaces, to the end, and
   anything that contradicts a line that holds.
4. Sort by date. A line stops holding on the day a replacement starts, not the day the
   replacement was written. A stated line counts. An inference counts once a person has
   endorsed it. An objection stops counting once the line it objects to is replaced.
5. Check that the calls agree: note checksums, the line id against the quote, and the
   dated search against the dates read. If they do not, ask again, then stop with an error.

A dated search alone is not enough. It finds nothing for `support rota`, because the
replacement uses other words. For `dogs office` it still gives a replaced line, because
that line carries its own later `@effective` end date.

## Limits

- It does not understand text. Two matching lines that could both be true are reported as
  `disputed`. Narrow the words, or name the project.
- It finds a contradiction only when a line says `[contradiction]` and points at the other,
  or when both lines match your words.
- To settle a dispute, write one `[supersedes]` line that points at both.
- `--on` defaults to today on this machine, as the dates `exograph serve` stamps do.

## Fixture and checks

`fixture/` is an invented organisation with hand-dated notes. `cases.json` holds 34
questions with the expected lines, and `responses.json` what a real server answered.

```sh
python3 examples/current-answer/test_current_answer.py                                      # offline
python3 examples/current-answer/record.py --binary target/release/exograph --check          # a real server
python3 examples/current-answer/baseline.py                                                 # the first hit alone
```

Taking the first hit as the answer is right on 10 of the 34, and on 14 with a dated search.
The cases were chosen to be hard for it, so these are not rates to expect in general.
