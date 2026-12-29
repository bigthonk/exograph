# Which disagreement calls for a measurement?

Reed thinks a gauge reads low and would use South berth. Wren thinks
the channel is shallow and would divert. An independent sounding could
change the choice. A disagreement about acceptable risk or a missing
signature needs a person.

From the repository root on Linux with Python 3.9+, Git and Cargo, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH="${CARGO_TARGET_DIR:-$PWD/rattle/rust/target}/debug/exograph"
python3 -IB examples/disagreement-gaps/walkthrough.py --binary "$EXOGRAPH"
python3 -IB examples/disagreement-gaps/test_derive.py -v
```

The [walkthrough](walkthrough.py) creates synthetic notes in a temporary
home, syncs without fetching and reads [the two positions](south.json).
Both cite reports in Logs. Reed predicts 310–330 cm and Wren predicts
275–295 cm. The rule requires at least 300 cm. The first read returns
one candidate, `measurable: Is the depth at South berth on 2026-04-03 at least 300 cm?`
A recorded `no` moves that question to `resolved` on the
next read. Neither forecast becomes an observation.

## From a disputed answer to gap priority

1. Start from [decision policy](../decision-policy/README.md#from-a-disputed-result).
   Check the original dispute, evidence, roles and other requirements
   in one authorized view. Copy its undecided case into `case`. Use two
   claims, each with a different author and proposed action (`option`),
   under one explicit scope. Here each claim directly cites one or more
   current, dated, standalone `#stated` lines in the `[report]` category.
   Use full vault, path and line ID as each observation key and the
   complete Markdown line as its value. Cite every observation. For
   inherited evidence, corrections or additional positions, go back to
   policy review. Do not drop a participant to fit the example.
2. Supply a list of 1–16 reports as in [south.json](south.json).
   Repeat the exact case scope, a short place and time using ASCII
   letters, digits, spaces, dots and hyphens. For a judgement or missing
   permission use just `{"kind":"policy","scope":"South berth on 2026-04-03"}`
   or use `approval` in place of `policy`. These stay with a person.
   Human-only policy classes also cannot produce experiments.
3. For a physical check choose `depth` or `width`, a positive integer
   `minimum_cm` and an inclusive forecast range in nonnegative whole
   centimetres for **each claim ID**. Supply the decision rule separately
   in `if_yes` and `if_no` and the user priority from 1 to 100. Set
   `reviewed` to true only after checking the classification, predictions,
   evidence, action mapping and scope. A range spanning the threshold,
   two predictions on the same side or identical conditional actions
   give `inconclusive`. Opposing predictions must support the corresponding
   proposed actions. No text is mined for predictions.
4. For a new premise, set `decision` to JSON `null`. Review the generated
   wording in `drafts`. This makes no claim about existing answers.
   Check for an existing question first. If needed, use a separate approved
   write to record the exact wording including `measurable: ` as a dated
   `[question]` and link the `[decision]` to it using the
   [gap convention](../gap-priority/README.md#local-note-convention-and-limits).
   Sync and supply the full decision reference. The example requires
   one matching question on that decision's paths. Keep the reference
   on later runs so answers and corrections are followed.
5. Run the reader on the stable local root. For delegated calls repeat
   `--for` in chain order. For the sample commands below, keep the
   `EXOGRAPH` setting from above and create a fresh temporary root.
   The walkthrough removes its own copy on exit.

```sh
ROOT=$(mktemp -d) &&
python3 -IB -c '
import sys
from pathlib import Path
sys.path.insert(0, "examples/disagreement-gaps")
import walkthrough
root = Path(sys.argv[1])
walkthrough.seed(root)
walkthrough.demo.sync(sys.argv[2], root)
' "$ROOT" "$EXOGRAPH"
```

After the setup succeeds, use the same shell for both reads. Remove
that temporary directory when finished.

```sh
python3 -IB examples/disagreement-gaps/derive.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:reader --policy examples/decision-policy/policy.json \
  < examples/disagreement-gaps/south.json
```

Review each candidate together with `case` and `locations`. They hold
both positions, their evidence and the exact checked spans and checksums.
The candidate retains the measurement, forecast ranges, question reference,
decision path and possible actions under each answer. Copy its four
`choice` values as separate arguments to the gap reader, once per decision.

```sh
python3 -IB examples/gap-priority/priority.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:reader \
  --choice 10 'org:choices.md#^8b6d1f574f5a' South divert
```

For the top question, [review a blocking inspection](../gap-priority/README.md#review-a-blocking-inspection)
separately. Check the question reference and every affected decision
against that ranking. The walkthrough has no execution receipts. The
integration test adds synthetic receipts and checks a reviewed proposal
with budget 2. Nothing here runs a test on the berth, grants clearance,
selects a winner or writes to your vault.

## Reading the result

- Exit 0 covers the selected inputs. Only a `missing` question that can
  still change the decision enters `candidates`. Other open checks may
  leave more than one action possible. A dispute over an answer or an
  already failed requirement can put a check in `blocked`. Look in
  `resolved` for an explicit yes or no and its replacement history.
  Identical reports count once. Conflicting mappings for one generated
  question require another review.
- Exit 1 gives `coverage: incomplete` and `candidates: null` with no partial
  evidence. This includes invalid, stale, ambiguous, inaccessible,
  unreviewed or truncated inputs and policy holds. Exit 2 is CLI usage.
  Use at most 64 KiB on stdin. The gap reader's limits apply separately
  to source checks and decision paths. Two passes must agree. There is
  no atomic snapshot.
- Use a trusted machine, caller-supplied local identity and trusted project
  policy. Only `status`, detailed `read` and `links` go to Exograph. The
  command checks visible quotes and policy routing. It cannot verify who
  prepared the packet, whether a forecast follows from a quote or whether
  other records are hidden. Keep inputs and output within the audience
  allowed to see the whole case. Never combine views to complete a report.
