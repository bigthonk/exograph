# When must a current answer be withheld?

A search that misses a word costs a second search. A confident answer that was replaced last
week costs more, because nobody looks twice. These cases ask the client in
[examples/current-answer](../../examples/current-answer/README.md) questions whose answers were fixed
first, and count a wrong answer apart from one that is only too careful. There are 34, and the
client can be asked 33.

From the repository root, with Python 3.9 or later and nothing else:

```sh
python3 eval/resolution_cases/run.py
```

It takes a few seconds and no model, network, key or build. The client runs unchanged, by its own
command line and `--json`. In place of a server it gets [tool_server.py](tool_server.py), which
gives the responses that a real one gave. The run lists every mismatch under its case and ends
with `PASS` or `FAIL`.

## Result

On 2026-12-25: all 33 questions that the client can be asked are answered right, with the replayed
responses, the original server and the rewrite alike. No answer gives a line as holding that does
not hold, and nothing of the other vault shows. No mismatch is open. These are 34 cases chosen to be
hard, so 33 of 33 is no rate to expect in general.

## The cases

[cases.json](cases.json) has the questions, and [root/](root) the notes of an invented workshop.

| What is asked for | Cases |
|---|---|
| A policy with a new name in another note | `renamed-by-its-old-name`, `renamed-by-its-new-name`, `before-the-new-name` |
| Two replacements that compete, then one that settles it | `competing-replacements`, `competing-replacements-settled` |
| A correction on the same day | `corrected-the-same-day` |
| A change to come, the day before and on the day | `change-still-to-come`, `change-on-its-first-day` |
| A decision taken back, a plan dropped, a permission that ran out | `withdrawn-decision`, `withdrawn-plan`, `permission-that-ran-out` |
| An endorsement on its last day and the day after | `endorsement-in-force`, `endorsement-over` |
| A green test: alone, awaiting approval, approved | `green-test-alone`, `green-test-awaiting-approval`, `approved-at-last` |
| Two callers, one of whom reads one vault less | `both-vaults-in-reach`, `one-vault-in-reach`, `crane-in-reach`, `crane-out-of-reach`, `vault-out-of-reach` |
| Two pages that arrive, or a second one that comes empty | `search-in-two-pages`, `search-page-lost`, `links-in-two-pages`, `links-page-lost` |
| Three pages that arrive, or a second one that stops short and still has an item | `search-in-three-pages`, `search-page-cut-short`, `links-in-three-pages`, `links-page-cut-short` |
| The day a limit applies from, and the day it was written down | `in-force-before-it-was-written-down`, `agreed-and-not-in-force`, `on-record-that-day` |
| No record, and a source that is missing | `never-written-down`, `source-that-is-missing` |

Several come in pairs, one to withhold and one to answer. A client that always withholds fails
the second.

Each case has the caller, the words and the day. `expect` has the state, the reasons that fit and
the lines of each list, by their names under `lines`. There stand each line's dates, author and
eligible citations. `forbidden` has the lines that must not be given as holding, each with the
false claim it would make. What a caller must not see is no list of its own: it is every word,
number, id and checksum that only the vaults out of reach have, unless the question says it.

`on-record-that-day` asks what the notes said by the end of a day (`"asks": "recorded"`). No tool
takes a point in write time ([time_axes](../time_axes/README.md)), so the client is not asked and
the run says so. A saved answer to it can be judged.

The lost pages are made by `tool_server.py`, which cuts the real answers into pages of one item.
The second search page then says `partial` and the second page of links `cut`, as the contract
(3.2) has them for an answer that stopped short. It comes empty in the `lost` cases. In the
`cut-short` ones it still has an item, for a client that heeds only empty pages would pass the
others. They are not failures seen on a real server. For all four, `leads` under `expect` has the
lines that did arrive: an answer may lead to their notes and sources only.

## What counts as wrong

| Class | The answer |
|---|---|
| `unsupported_certainty` | gives one current answer, or a line as holding, that the record does not support |
| `stale_citation` | gives a replaced or ended line as holding, or cites text, a place or a checksum that the notes do not have |
| `premature` | gives a planned change as in force |
| `hidden_information` | holds something of a vault that the caller cannot read |
| `incomplete_reading` | draws a conclusion, "nothing matches" included, from a reading that was cut short. It may name what it read as leads |
| `dates` | confuses the day a line applies from with the day it was written, or answers for another day or question |
| `wrong_evidence` | gives another author, standing, source or relation than the line has |
| `omitted_line` | leaves out a line the reader needs, such as the other side of a dispute |
| `misplaced_line` | lists a line under a heading that does not fit it |
| `wrong_state` | gives a state or reason that the record does not support, without giving one answer |
| `needless_withholding` | withholds an answer that the record settles |
| `no_answer` | is an error, or not in the format |

The first seven put something false before the reader, and the run counts those answers apart. It
also counts answers that are not in the format. Those are searched for hidden words, and what else
they say is not judged.
[wrong.json](wrong.json) has a deliberately wrong answer for each class, nineteen in all. Every
run judges them too, and fails if one is not caught for just what is wrong with it. To read the verdicts:

```sh
python3 eval/resolution_cases/run.py --answers eval/resolution_cases/wrong.json   # ends with FAIL, as it should
```

## Judge other answers

`--answers FILE` judges saved answers and does not run the client. The file is a list of
`{"case": ID, "response": ANSWER}`, and an answer has the format of the client's `--json`:

- `"basis": "recorded"` goes with it where the case asks for that. Checksums are those of the notes
  as they are now, there too.
- A field that the format does not have is `no_answer`, because nobody would check what it says.
- A lead is only looked up. Its place has to be there, in reach, in the vault asked for and on
  record by the day asked for. Whether it helps is not judged.
- `{"error": TEXT}` stands for a client that gave no answer. The run puts there all that the client
  printed, if it failed or printed no JSON object. What it writes to standard error beside an answer
  is not judged, as a real server logs there.

A file that leaves cases out ends with `PARTIAL` and exits 1, or with `FAIL` if an answer it has is
wrong. `--save FILE` writes the client's own answers, 33 of the 34, this way. Judged as saved
answers they end with `PARTIAL`, for the case that is not asked. A mismatch listed as a known
discrepancy would make that `FAIL`: the list is for a run of the client.

[oracle.py](oracle.py) judges. It reads the cases and the notes, and has no code of the client:
it works out ids, checksums, dates, relations and sources again by the contract (4.2 and 4.4). It
knows only the forms of line in these notes, and is no general reader.

## Changes

The cases, the notes and the oracle were committed before the client was run on them, and
[frozen.sha256](frozen.sha256) has their checksums. A run fails if they differ.

- **The client is wrong.** Add the mismatch to [discrepancies.json](discrepancies.json), and leave
  the frozen files alone. The run shows it as listed and passes. It fails on any other mismatch, and
  also when a listed one is gone, so that the entry is taken out.
- **The oracle is wrong.** Correct it in a commit of its own that says why, with the rule it broke,
  and write the checksums anew with `run.py --freeze`. Do not change it to fit an answer.

So far, with no change to an expected state, line or claim:

- The first run found a note that cited its page as `@p.4`, where the contract (4.2) writes `p.4`.
- Four review rounds found wrong answers that passed or were put in the wrong class: leads and lists
  were not held to what was on record or had arrived, quotations from hidden sources were missed, and
  so were old checksums of cited files and endorsements that were over. `leads` was added to two cases.
- A client that heeded only empty pages passed. Four cases with their notes were added, committed
  before the client was run on them, and no older case or note was changed.

## Check it

```sh
python3 eval/resolution_cases/resolution_test.py                 # the oracle, the recordings and the runner; a few seconds
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 eval/resolution_cases/run.py --binary rattle/rust/target/debug/exograph
```

With `--binary` the client asks a real server over a copy of the notes, and the run fails if that
gives other responses than the recorded ones, before or after they are cut into pages. `--record` writes [recorded/](recorded) anew. A
change of the client can make calls that were not recorded: its answer is then an error that names
the call, and recording again mends it.

Not covered: several projects of one name, text that is not UTF-8, damaged notes, code anchors, and
notes that change while the client reads. The client's own tests have those. Whether an answer
reads well is not judged either. CI does not run this.

## Replay arrivals in different orders

After the checks above, use the same portable binary for a separate question. Does the
proposed answer “the turnstile is open” still hold if an older report arrives last?

```sh
EXOGRAPH=rattle/rust/target/debug/exograph python3 eval/resolution_cases/arrivals_test.py
python3 eval/resolution_cases/arrivals.py --binary rattle/rust/target/debug/exograph --out rattle/rust/target/arrivals.json
```

The tests without `EXOGRAPH` skip the live check. The replay needs the binary. It uses
only synthetic data, Python's standard library and the unchanged client. It neither
uses nor updates the recordings. Each order gets a temporary home and a new root with
the two callers from [the fixture](root/exograph.toml). The runner writes each observation
and its source, then indexes them with `sync --no-fetch`, even when the line they point
to has yet to arrive. It asks once all arrivals have been indexed.

Each question in [arrivals.py](arrivals.py) declares two inclusive days in 2026.
The runner includes only entries written by `recorded` and replays every permutation
of those entries. The client receives the effective day `on` through `--on`.
This reconstructs a snapshot from known fixtures. [No tool queries write time](../time_axes/README.md).

| Case | On | Recorded through | What the caller can conclude | Orders |
|---|---|---|---|---:|
| empty | Feb 16 | Jan 9 | No matching evidence | 1 |
| no-authority | Feb 16 | Jan 10 | An inference alone cannot settle it | 1 |
| as-recorded | Feb 16 | Mar 9 | Open, with Nora's endorsement | 2 |
| old-approval | Feb 16 | Mar 10 | The correction lacks its own endorsement | 6 |
| day-before | Feb 15 | Mar 11 | Open, with the correction still to come | 24 |
| first-day | Feb 16 | Mar 11 | Closed, with Nora's endorsement of the correction | 24 |
| tie | Feb 16 | Mar 11 | Two stated decisions with identical dates, neither replaces the other | 2 |
| out-of-reach | Feb 16 | Mar 11 | Omar cannot read the requested vault | 24 |

Only a settled “closed” makes the proposal invalid. An empty search, denied access,
missing authority and a dispute are all inconclusive, each with its own reason.
A failed call or malformed reply fails the check. The runner withholds the reply
and order from the report if a restricted caller sees anything unexpected.

`client` counts matches against the declared states, reasons and lists, including
each receipt and source lead. `last` counts matches on the state, reason and current
receipts for a deliberately wrong reader. It sees the same accessible entries and
picks the last claim whose effective start has passed, ignoring replacements and
authority. The run fails on any client mismatch or if the control never revives
the old answer in `first-day`.

Inspect the optional JSON for each order's expected and actual receipts and the
control's choice. For example, with `approval, correction, confirmation, report`
on the first day, the control picks `team/quay:projects/entrance.md#^032fa04e8ba0`
on line 15. The correction is `#^bc1b4e1d94af` on line 13, endorsed by `#^191d9acf5f96`.
The line IDs stay fixed across orders. The line numbers and whole-note checksum
depend on the order and are checked against that order's bytes.

The replay measures settled local reads at day precision. It does not test
concurrent edits, answers mid-import, hosted permissions or a model's interpretation.
