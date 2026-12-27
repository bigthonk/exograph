# Which gap could change a decision?

Birch has a Dispatch endorsement. The other ferry has lost its endorsement.
Did Safety clear South berth? A pass would let Birch sail. A failure would
rule out both ferries. Twelve reports raise a second question about the
timetable's blue footer. Either way, the printer will print it.

## Try two fresh readers

From the checkout on Linux with Python 3.9+, Git and Cargo, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH="${CARGO_TARGET_DIR:-$PWD/rattle/rust/target}/debug/exograph"
python3 -IB examples/gap-priority/demo.py --binary "$EXOGRAPH"
python3 -B -m unittest discover -s examples/gap-priority -v
```

The [demo](demo.py) prepares synthetic notes in a temporary home, runs
`sync --no-fetch`, starts a reader, adds Safety's answer, syncs and starts
a different reader. No account, remote or model is needed.

| Reader | First question | Second question | Possible sailing outcomes |
| --- | --- | --- | --- |
| Before | South clearance (priority 9, one affected choice) | Footer (zero affected) | Birch or neither |
| After | Footer | — | Birch |

The tests also take the South inspection from the visible Safety log in
the [Kestrel evaluation](../../eval/reasoning_gate/README.md). The absent
and restricted cases give identical reports. A failed inspection leaves
only `neither`. These cases fix the Dispatch history and berth assignments.
The test translates the visible inspection into an answer. The ranker
itself does no natural language extraction.

## Use it between tasks

1. Follow the [memory workflow](../memory-workflow/WORKFLOW.md) to check
   identity, scope, current lines, sources and authority. Select up to 16
   distinct current decisions in one vault. Use only records that follow
   the convention below. Get priorities and the two possible actions for
   each choice from the person making it. Keep these inputs and the
   report within that audience.
2. On the same stable, synced local root use the caller's `--as` and
   repeat `--for` in chain order for acting parents. Use the full path and
   12-digit line ID from detailed `read`. For example, on a root with
   the demo notes, run

```sh
python3 -IB examples/gap-priority/priority.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:reader \
  --choice 9 'org:choices.md#^0181e616415c' Birch neither \
  --choice 1 'org:choices.md#^92c182c562a1' print print
```

3. Inspect `ranked` from the top. Each `effects` entry gives the decision,
   its user priority, one shortest visible path and the possible actions
   under each answer. Check the other requirements under `choices` and
   inspect `resolved` and any dispute or replacement references with
   `read`. A missing answer leaves both possibilities open. A recorded
   no can rule one out. Never treat a possible outcome as permission.
4. Review the questions alongside the [exploration proposals](../exploration/).
   Recurrence can suggest a new inquiry even without a decision. This
   command ranks only questions linked to your selected choices. Take any
   investigation, approval, or recording step separately. Run again
   after the evidence changes.

## How the ranking works

Each `--choice` takes a priority (1–100, higher first), decision reference,
action if **all** its checks pass and action if **any** fails. Use the same
label twice when the result makes no difference. Labels compare literally.
The command holds known answers fixed and varies one open question at a
time. If another check is open, yes can still leave both actions possible.
If another check has failed, both answers lead to the failure action.

A question scores the **highest priority of any choice it could change**,
then the number of such distinct choices, then its reference in ascending
order. No change scores zero. Twelve paths from one choice count at most
once. Shared checks use the same vault, path and original question ID.
Copies must point back to that line. Identical wording elsewhere is a
different check.

## Local note convention and limits

Use dated, `#stated` observations with ordinary [line pointers](../../docs/CONTRACT.md#44-line-ids-and-pointers).
For example, the question and its later answer in `checks.md` are

```md
# Checks

- [question] Did Safety clear South berth? #stated (unsourced - owner fiat, ferry log) (2026-04-01)
- [supersedes] yes [[Checks#^63e68caf2922]] #stated (unsourced - owner fiat, ferry log) (2026-04-02)
```

- A `[decision]` or `[report]` names its requirements with outgoing
  `[[Title#^line_id]]` mentions. Every pointer must resolve. A nested
  decision contributes its checks. Only explicitly selected choices
  contribute priority. Use these lines only for conjunctions. Ordinary
  mentions elsewhere need not mean dependence.
- A `[question]` is a leaf. Its answer is a same-note `[supersedes]` line
  saying exactly `yes` or `no` and pointing to it. A correction points to
  the previous answer. Use full dates, effective on the local day shown.
  Future answers wait until their date. A visible contradiction on the
  question or any followed answer keeps it disputed, even if the objection
  was later withdrawn. Reconcile disputes manually. Branching replacements,
  replaced decisions or reports, and direct objections to decisions or
  reports require review before ranking.
- This small example handles directly stated records. Use the unsourced
  marker only for actual direct statements. It does not follow citations,
  anchors, custom effective periods, aliases or whole-note references.
  It trusts the selected logs and assumptions. It cannot authenticate an
  author, detect entirely invisible relationships or infer unstated rules.

Exit 0 gives complete coverage of the selected checks. An empty `ranked`
list then means no open question in that selection. Exit 1 gives
`coverage: incomplete` with `ranked: null` and no partial data. This can
mean missing or denied access, skipped inputs in any readable vault,
invalid choices, unsupported records, ambiguous lines, unresolved links,
cycles, cuts, changed results or exhausted limits. Exit 2 is CLI usage.

The [decision watch helpers](../decision-watch/watch.py) read through
one-shot `status`, detailed `read` and `links` calls under one asserted
local identity. Use a trusted machine. Nothing is scheduled or written.
Two passes must agree, but separate calls have no atomic snapshot.
Each pass allows `--limit` distinct lines (1–64, default 64), 256 returned
edges including incoming mentions and repeat visits from opposite ends,
eight pages of 100 relations per expanded line, and 2,000 lines per note.
Each call has a ten-second timeout.
