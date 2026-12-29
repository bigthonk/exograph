# Does an existing reading settle the retry question?

The [exploration sample](../exploration/sample.json) proposes a trial.
A writer lost the acknowledgement for a decision, refreshed the checksum
and retried once. Were there two durable copies? The [portfolio option](eval/allowed.json)
prices a new test at five credits. Reading [job 17](eval/current.md)
costs one assumed credit and shows a duplicate after the index rebuild.
That settles this premise for a single writer in the specified fixture.

## Replay the four cases

Run the [evaluation question](eval/question.txt) from the repository root
on Linux with Python 3.11+ and the portable binary. The setup uses a
disposable home and public synthetic sources.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 -IB -m unittest discover -s examples/read-before-trial -v
(
  set -eu
  export HOME=$(mktemp -d)
  root="$HOME/lab"
  example=examples/read-before-trial
  mkdir -p "$root/vaults/org/sources"
  printf '%s\n' 'schema = 2' 'organisation = "lab"' '[people.bob]' > "$root/exograph.toml"
  cp "$example"/eval/*.md "$root/vaults/org/sources/"
  "$EXOGRAPH" sync --root "$root" --no-fetch >/dev/null
  python3 -IB examples/exploration/explore.py < examples/exploration/sample.json > "$HOME/questions.json"
  compare_retry() {
    python3 -IB "$example/compare.py" --binary "$EXOGRAPH" --root "$root" --as person:bob \
      --test retry_after_ack_loss --option count --allowed "$example/eval/allowed.json" \
      --since 2026-03-01 --read-cost 1 "$@" < "$HOME/questions.json"
  }
  compare_retry --runs org sources/current.md
  compare_retry --runs org sources/stale.md --reports org sources/copies.md
  compare_retry --runs org sources/other.md
  compare_retry --runs org sources/current.md --runs org sources/control.md
)
```

| Selected sources | Recommendation | Reads | Trial launches |
| --- | --- | ---: | ---: |
| Current job 17 | Reuse, citing line 3 | 1 | 0 |
| February job 16 plus the bench report and its copy | Keep trial eligible, stale | 2 | 0 |
| Job 18 with concurrent writers | Keep trial eligible, different population | 1 | 0 |
| Jobs 17 and 19 with opposite results | Keep trial eligible, conflicting measurements | 2 | 0 |

These extend the [blind retry question](../../eval/exploration_handoff/)
to the point before approval. The [tests](test_compare.py) check the actual
subprocess calls and the JSON for each case. They also check the answer
after an index rebuild. No trial runs, decisions change or savings accrue
in this comparison.

## Before handing off a proposal

1. At [step 3 of exploration](../exploration/README.md#use-it-between-tasks),
   keep the complete JSON report from `collect.py` or `explore.py` on stdin.
   Choose one current `--test` and one named `--option` from the
   [portfolio permissions file](../exploration_portfolio/README.md#specify-each-option).
   The option must predict the registered symptom for the first hypothesis
   and its alternative for the second. A display check that predicts two
   rows either way cannot qualify. The example handles categorical v1
   investigation requests, including restart and rename. The separate
   gap-priority yes/no replay design has a different format.
2. Recheck identity, history, permissions and scope for the receiving
   worker. Use the same audience for the report, option and all sources.
   Choose a trusted local binary and stable synced root. Set `--as` and
   repeat `--for` in acting order. Local identities are asserted. Exograph
   enforces their reach on each one-shot `read` through the
   [gap-priority reader](../gap-priority/priority.py). No fallback identity,
   file scan or automatic discovery. The command trusts the upstream files.
   Keep them and the output private to that audience.
3. Select the original runner notes with `--runs VAULT NOTE`. Include
   contrary evidence, any relevant `--reports VAULT NOTE` and all their
   origins. Choose `--since YYYY-MM-DD` as the first acceptable measurement
   date, through today inclusive (local clock). Review the check against
   your actual freshness policy, including withdrawals, before relying on it.
4. Inspect `measurements` and open the cited vault, note and one-based line
   at the returned checksum. A settled outcome supports or refutes only
   the first hypothesis in this fixture. Check separate authorization,
   safety and budget before considering any remaining trial. A proposal
   can stay eligible without permission to run it.

### Match a receipt to a question

Use [reproduction-check receipts and reports](../reproduction-check/README.md#check-your-own-records).
This example uses the following naming conventions within those formats.
See [the current receipt](eval/current.md) and [the copy chain](eval/copies.md).

- Copy the exact question into `claim` and the registered test ID into
  `test`. Use an immutable runner ID of the form `YYYY-MM-DD/job`, dated
  by the original execution. Preserve that entire ID across copies.
  A report can trace a result to its receipt but cannot establish one.
- Match the option’s `operation`, its single `premises.fixture` in
  `fixtures`, and its `premises.retry_policy` and `premises.measurement_point`
  in the corresponding receipt fields. Use `none` for no retry.
  List every remaining premise, including the required population, as
  `key=value` in `conditions`. Record every substitution from `replace`
  as `old=new` in `assumptions`. Keys cannot contain `=`. Arrays compare
  as sets. Missing condition keys or competing values for a key withhold
  the assessment. Use the exact predicted result labels and omit `unit`.
- All current matching measurements must agree. A `timeout`, `failed` or
  `inconclusive` result supplies no measurement and cannot overturn one.
  Other unrecognized labels on current matching receipts make the check
  incomplete. Multiple copies count once.
  Distinct runner IDs identify separate executions by assumption. The
  tool cannot verify independence, omitted controls, withdrawal history,
  receipt authenticity or whether the selected set is exhaustive.
  Separate reads have no atomic snapshot.

### Interpret the comparison

`reads` counts attempted source calls, including failed calls. Each distinct
vault and path per source type costs `--read-cost` credits (integer from 0
through one billion). `cost.reads` prices the entire check, including the
search for conflicts. Compare it with the option’s positive `cost.trial`
in the same units. These are estimates for one standalone trial. They
exclude setup, human review and any shared portfolio costs. A tie or
higher price still reports a settled premise without recommending a
cheaper read.

- Exit 0 gives `settled` or `open`. A complete empty source, stale receipt,
  mismatch, inconclusive reading or dispute alone leaves the outcome null.
  Only an explicit matching alternative such as [job 19](eval/control.md)
  can give `refuted`.
- Exit 1 gives `incomplete`. Missing and denied reads look alike. A cut,
  malformed source, unresolved copy, conflicting ID, missing protocol
  field or report disagreeing with its receipt can also withhold the
  assessment. An unavailable proposal stops before reading any receipts.
- Exit 2 covers invalid arguments or inputs. Each local JSON input is
  limited to 256 KiB. Select up to eight source references total, with at
  least one execution note. Each read allows 2,000 lines and ten seconds.
  More than 128 records across the notes gives incomplete coverage.
