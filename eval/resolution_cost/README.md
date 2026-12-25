# How much context do corrections and disputes cost?

A decision was corrected 1, 10 or 100 times, each time in other words. Then an assistant is
asked for how many days finished exports are kept, who says so, and whether that is settled.
This counts what it has to be shown for a right answer, and how much of that could be left out.
It runs a real binary over MCP stdio on generated notes, with no model, network or key.

[context_cost](../context_cost/README.md) measures one handoff. This is about long histories.

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/resolution_cost/run.py --binary rattle/rust/target/release/exograph \
  --revision "$(git rev-parse --short HEAD)" --out target/resolution.json
python3 eval/resolution_cost/report.py target/resolution.json   # prints the tables again
python3 eval/resolution_cost/run_test.py                        # needs no binary
```

It needs Python 3.9 or later and nothing else. A run takes about a minute. All but the timing is the
same for the same binary. [results.md](results.md) has every table, written from
[results.json](results.json).

## Result

Bytes in the model's context when it can answer, the tool definitions (12,718) included.
Every route gave the same state and the same citations. Only whole notes do not tell on whose behalf a
line was written.

| History | raw, line by line | raw, whole notes | current-answer JSON | compact projection |
| --- | --- | --- | --- | --- |
| settled, 1 | 37,874 | 22,943 | 20,134 | 13,570 |
| settled, 10 | 54,111 | 26,921 | 33,633 | 13,583 |
| settled, 100 | 222,049 | 68,659 | 169,332 | 13,575 |
| disputed, 1 | 40,489 | 24,871 | 21,445 | 14,179 |
| disputed, 10 | 56,724 | 28,848 | 34,944 | 14,192 |
| disputed, 100 | 224,677 | 70,591 | 170,645 | 14,186 |
| unconfirmed, 1 | 40,885 | 25,052 | 21,599 | 14,999 |
| unconfirmed, 10 | 57,122 | 29,030 | 35,098 | 15,051 |
| unconfirmed, 100 | 225,075 | 70,774 | 170,799 | 15,561 |

- **The current-answer JSON is short only for a short history.** From 10 corrections on it costs
  more than reading the whole note, because it lists every line that ever held.
- **A short form of it stays almost the same size** from 1 to 100 corrections. Only the leads of an
  unconfirmed history add to it.
- **That moves work, it does not remove it.** For 100 corrections the client makes about 450 calls and the
  server returns 1.1 MB, for a result of less than 3 kB. The shortest raw route needs 7 to 9 calls. The command
  takes about 0.8 seconds, and that route 0.07.

The largest costs that can go with the same verified answer, for 100 corrections:

| Avoidable cost, in bytes | settled, 100 | disputed, 100 | unconfirmed, 100 |
| --- | --- | --- | --- |
| raw: line by line, not whole notes | 153,390 | 154,086 | 154,301 |
| JSON: settled history | 103,583 | 103,583 | 103,584 |
| JSON: indentation | 46,601 | 46,989 | 47,040 |
| JSON: leads | 5,134 | 5,134 | 0 |
| JSON: fields | 481 | 795 | 4,656 |

The first is the whole difference between the two raw routes: one more search, both of them detailed, and
a read for each line. The steps on the JSON are taken in the order of
[project.py](project.py) and add up. A client that only runs the local command
needs no tool definitions of Exograph either, which is 12,718 bytes less than the tables say.

**Tokens were not measured.** `results.md` has estimates, bytes divided by four, under a heading of
their own, and `measured_tokens` is `null`. The tokens measured so far are those of the paid runs
([token gate](../../docs/EVAL.md#token-gate)), which this neither reads nor changes.

## The histories

| History | What is at its end | Right answer |
|---|---|---|
| settled | the last correction, stated | `current`: that line |
| disputed | another assistant contradicts the last correction | `disputed`: both lines, and neither chosen |
| unconfirmed | another assistant inferred a replacement that nobody confirmed | `unknown`: the two lines between which it is open |

[histories.py](histories.py) writes the files and the answer key, and takes nothing from a tool's
answer. The question, its words `exports kept`, the reader and the day are the same for
all. Only the first of five wordings holds these words. It returns at every seventh correction and never
in the last, so a search alone does not find the answer. Around the history are ten other decisions
in the same note, 24 notes about other things, four of which hold both words on different lines, and
a private vault with another answer that this reader may not see.

## The routes

| Route | What the model does |
|---|---|
| raw, line by line | The recipe of [eval/current](../current/README.md): `search` with and without the date, `read` of each line that matches or replaces one, then `links` of the last lines |
| raw, whole notes | A concise `search`, `read` of each note with a hit, then `links` of the last lines |
| current-answer JSON | Runs [current_answer.py](../../examples/current-answer/README.md) with `--json` |
| compact projection | Pipes that into `project.py` |

The raw routes are fixed rules, not a model's choices. They ask for the links of the last lines
only, so they would miss an objection to an earlier line that nobody settled. The client asks for those too.

## What can be left out, and what cannot

`project.py` works on the finished JSON. It never shortens a list: a line is shown, or counted under `omitted`.

- Left out: settled earlier lines; leads, unless the state is `unknown`; indentation; empty fields;
  and what the id or the line's own text already says. Nothing else in the short form says these, which go
  too: the checksums of the source files and of the leads, which line replaced an earlier one, and the
  exact text of a copy that differs only in the space at its end.
- Always kept: the state, its reason and the day; every line that holds, is unconfirmed, undated or
  still to come; an earlier line that only an unconfirmed one replaced, or that a shown line contradicts;
  the last lines when nothing holds; and for each its text, place, checksum, writer and on whose behalf, dates and
  sources, with a plain `"has_source": false` where there is none.

A question about the history itself needs the full JSON. The offline tests also try these rules on
the 89 recorded questions of the client, which reach all its states.

**Two shortcuts show why a list may not be cut.** One keeps only the first claim of the JSON. The
other looks at only the first two links of the last line and ignores `more: true`. On a settled history both are right. On a
disputed one both give a single answer, with a good citation. The check against the key refuses them, and they count as no saving.

## What is counted

- **Definitions**: the `tools` array as the server sends it, all eight tools, charged to every route.
- **Calls**: the name and arguments of each tool call, or the command, as compact JSON. The
  command is written with `$EXOGRAPH` and `$ROOT` for the paths.
- **Results**: the text block of each answer, or what the command prints. The MCP result carries the
  same JSON again as `structuredContent`; that copy is not counted.
- **Final context**: the sum of these three.
- **Server work**: every call that reached the server and the bytes it returned, whoever made the call.
- **Time**: for a raw route, from starting the server to its last answer. For the other two, the whole
  command as printed in `results.json`, with starting Python and the pipe. The part inside tool
  calls is given too. These two make the same calls, so that is measured once for both, in a run of its own. Routes are timed one at a time. The client is asked without
  its 7 seconds between two passes (`--settle 0`), which are its default.

Not counted: the definition of the shell tool that runs the command, the question, a client's own
prompt, JSON-RPC framing, and what the model writes. A client that sends its context again on every
turn pays for earlier results each time, so many calls cost more there than these tables show.

## When it fails

`run.py` removes the file named by `--out` first. It exits 1 and writes no report when

- [judge.py](judge.py), which sees only what the model was given, finds another day, state or reason than the key,
  takes a line that somebody only inferred for one that was stated, misses or mistakes the place, id, checksum, text,
  dates, writer, endorsements or any source of a line, finds one line in two lists, or finds that two answers do not fit together;
- a step of the projection loses any of that;
- the index is deleted and rebuilt, and the tool definitions, a call or an answer to one differs in a byte;
- a timed run gives the model anything else than the checked one, or its calls differ. Of a timed command only
  what it prints is seen, not its calls;
- the command prints anything else than what was counted;
- the tool list or an answer is not what the contract says;
- an answer names or shows anything of the private vault, or its own reader cannot find the line in it;
- the config or a file in the vaults was changed, added or removed;
- a shortcut no longer looks right on a settled history, or no longer gives one side of the dispute with a faultless
  citation.

`report.py` refuses to compare routes whose answers were not verified. `--revision` is copied into the
report and not checked: the binary does not know its commit.

These are generated notes, one question and one history per note. The numbers compare routes on them and
do not predict what a model does. Reading whole notes is cheap here because the history is in one note
that holds little else. No run with a model was made.
