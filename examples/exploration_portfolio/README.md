# Which proposals could use the same measurement?

The [evaluation question](eval/README.md) gives three current questions
and five credits. Counting copies after a retry and checking an ID after
restart use different readings from the same storage replay. The rename
question also substitutes an instrumented writer, but requires an index
replay. Reusing the storage result there would be a mistake.

Run from the repository root with Python 3.9 or later. The first command
widens the proposer's sample limits to admit all three questions.

```sh
sed -e 's/"per_topic": 1/"per_topic": 2/' -e 's/"minutes": 10/"minutes": 17/' examples/exploration/sample.json |
  python3 -IB examples/exploration/explore.py |
  python3 -IB examples/exploration_portfolio/portfolio.py --budget 5 examples/exploration_portfolio/eval/allowed.json
python3 -B -m unittest discover -s examples/exploration_portfolio -v
```

| Credits | Portfolio | Independent selection |
| ---: | --- | --- |
| 5 | Storage and index, 3 questions for 5 | Storage twice, 2 questions for 4 |
| 2 | Storage, 2 questions for 2 | Storage, 1 question for 2 |
| 1 | None | None |

The one-credit display check predicts two rows under both hypotheses.
A covered question has distinct predictions to compare **if** someone
later measures the proposed outcome. It remains open. Nothing is
reserved, executed, adopted or written to memory.

## Use with current requests

1. Follow the [exploration workflow](../exploration/README.md#use-it-between-tasks).
   Check identity, history, scope and sources first. Pipe the complete
   JSON output of `collect.py` or `explore.py` to `portfolio.py` as above.
   Use one reader and one authorized cohort throughout. Keep both files
   and the report within that audience. The collector enforces scope
   through the server. This offline comparison cannot authenticate inputs
   or detect missing history.
2. Prepare a local file like [allowed.json](eval/allowed.json). For each
   current `request.id`, list **only** expressly permitted experiments
   keyed by local name. Use `{}` for no permission. Entries for absent
   requests are ignored. The v1 ID binds the test and evidence references.
   It does not bind the reader, access grant or current revision. Recheck
   those yourself on each use. Never combine files across readers.
3. Read `questions` to find the original request and citations by test ID.
   Inspect each proposed measurement's readings, named options and
   predictions. Look up the full operation and authorization in your file.
   Check `remaining`, `excluded` and `rejected_overlaps` before deciding
   whether to investigate. Each rejected pair lists the two
   `[test ID, option name]` references and every mismatched field.
   Review cost, feasibility, registration and approvals separately before
   scheduling anything. A shared replay needs its own approved procedure.

## Specify each option

Like the [single replay comparison](../common-assumptions/README.md#which-test-would-tell-the-causes-apart),
this example takes explicit substitutions, prices and predictions.
For exploration requests, use the following local fields.

| Field | Meaning |
| --- | --- |
| `operation` | Immutable procedure ID including run order, measured outputs and controls |
| `replace` | Nonempty map from original input IDs to replacement IDs |
| `premises` | Nonempty map of all fixed assumptions, fixtures, versions and scope relevant to reuse |
| `authorization` | Opaque ID for the exact grant including audience, purpose and permitted reuse. Never put a credential here. |
| `cost` | Positive integer in the same units as the nonnegative integer budget |
| `predict` | Map each of the two exact request hypotheses to its predicted reading for that question |

Use nonblank strings up to 256 characters without surrounding whitespace.
Only exact matches of the first four fields can share. Map order and
local option names do not matter. Matches must agree on price,
and aliases for one question must agree on predictions. The example
trusts your procedure IDs and assumes a single replay yields all the
specified readings. Verify controls and predictions in advance. It
cannot infer hidden dependencies, validate those assumptions or handle
probabilities, adaptive tests or repeated trials.

## How selection works

Both plans maximize the number of distinct questions with a distinguishing
reading, then minimize cost, then measurement count. Ties use sorted
test IDs and option names. The planner keeps the best plan for each set
of covered questions after each possible measurement. With the current
three test IDs that takes at most eight sets. `per_question` uses the
same algorithm and credits but prices each question separately. Neither
plan can recover candidates removed by the upstream policy. Its minutes
and topic caps govern discovery separately from this replay budget.

- Exit 0 means complete inputs, even when the budget covers nothing.
- Exit 1 means incomplete inputs. Incomplete upstream coverage suppresses
  both plans. A missing permission entry or missing prediction excludes
  that choice and marks the comparison incomplete. Other choices are
  provisional. No missing record, exclusion or empty plan refutes a
  hypothesis.
- Exit 2 indicates invalid input, including conflicting prices, duplicate
  JSON keys, more than 32 options across current requests or either
  UTF-8 JSON input over 256 KiB.
