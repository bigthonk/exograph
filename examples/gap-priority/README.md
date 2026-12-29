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
   command ranks only questions linked to your selected choices. For a
   measurable first question, [review one test](#review-a-blocking-inspection). Take any
   investigation, approval, or recording step separately. Run again
   after the evidence changes.

## Review a blocking inspection

Two readings at South show insufficient depth. Is the gauge model biased,
or is the channel shallow? Choosing a berth has priority 10. Permission
to sail still rests with Safety. Try both limits in a temporary home.

```sh
python3 -IB examples/gap-priority/demo.py --binary "$EXOGRAPH" --budget 2
python3 -IB examples/gap-priority/demo.py --binary "$EXOGRAPH" --budget 1
```

At cost 1 a spare of the same model predicts two failures either way.
At cost 2 an independent survey could distinguish the alternatives.
The [review](eval/review.json) maps each **full** prediction to a possible
answer. Follow the matching key in `candidate.protocol.predict` to
`candidate.effects` for each cited decision.

| East | West | Reference tank | Interpretation | Berth action |
| --- | --- | --- | --- | --- |
| pass | pass | pass | yes, the original gauge read low | South |
| fail | fail | pass | no, the channel is shallow | divert |
| Missing, mixed or unexpected readings | | | unresolved | both remain possible |

The demo then adds a synthetic yes. A fresh reader sees only South for
the berth. The remaining clearance question gets `human review` at
either budget. The demo never runs the inspection.

To use this after step 3, give a factual yes/no question the literal
prefix `measurable: ` when recording it. Leave permission requests and
value judgments unmarked. A review alone cannot opt them in. For example,
the inspection demo adds this line to Checks.

```md
- [question] measurable: Does South meet the depth threshold? #stated (unsourced - owner fiat, ferry log) (2026-04-01)
```

On a synced root with the inspection demo's notes and
[receipts](eval/inspection.md) in `org` at `sources/inspection.md`, run

```sh
python3 -IB examples/gap-priority/priority.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:reader \
  --choice 10 'org:choices.md#^af50a56044bb' South divert \
  --choice 9 'org:choices.md#^0181e616415c' Birch neither \
  --budget 2 < examples/gap-priority/eval/review.json
```

- Review one mapping within the reader's audience. Copy the top
  `question_ref` from `ranked[0].ref` and all distinct `decision_refs`
  from its effects. Bind a single same-vault execution note with its
  path and current `read` checksum. List at least two failed runs and
  one passing control. The [shared input checker](../common-assumptions/)
  must find both named causes on every failure within 128 edges.
- Use the checker's `causes` and `allowed` format. Name the alternatives
  `yes` and `no` according to the answers they imply. Specify only
  permitted substitutions, positive integer costs and predictions for
  every run. Set `reviewed` to true after checking that mapping. The
  [selector](../common-assumptions/protocol.py) considers up to 32 tests,
  cheapest first, then fewest changes, then name. It protects controls
  and rejects identical predictions. Supply a nonnegative budget in
  those cost units and at most 64 KiB of JSON on stdin.
- Only `proposal.status: proposed` gives a candidate. Review the cited
  paths, substitutions and control receipts before deciding whether to
  investigate. No lower question substitutes for the top one. No affected
  decision gives `no impact`, a dispute or unmarked question gives
  `human review`, and no eligible test gives `unresolved`. These are
  complete assessments (exit 0). Unreviewed or stale mappings, missing
  receipts and material gaps in predictions give `incomplete` with a null
  candidate and exit 1. The ranking can still be complete. If the ranking
  itself fails, no proposal field is returned. Invalid input exits 2.

The same identity and two passes cover both ranking and receipt reads.
The marker, review, predicted outcomes, costs and completeness of the
dependency list are human assertions. The example cannot authenticate
reviewers, detect a mislabeled judgment or prove either explanation.
The candidate is for discussion only. No dispatch, result handling,
decision changes or automatic permission follow from it.

## Export a reviewed inspection

After checking the proposal above, repeat the same command with
`--export-request`. Use the same reader, acting parents, choices, budget
and reviewed mapping. The command repeats both reads on the synced root.
It never accepts a saved candidate as evidence of current access.

```sh
python3 -IB examples/gap-priority/priority.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:reader \
  --choice 10 'org:choices.md#^af50a56044bb' South divert \
  --choice 9 'org:choices.md#^0181e616415c' Birch neither \
  --budget 2 --export-request < examples/gap-priority/eval/review.json
```

Exit 0 prints just the [v1 request](https://github.com/bigthonk/exograph/issues/915).
Keep it within the same audience. Check the revisions and procedure again
before sharing. The request contains data only. The command creates no work,
approval or result. The [local importer](../investigations/#import-the-exploration-sample)
accepts only the published retry sample and rejects this inspection.
No executor is assumed to support `gap_direct_replay`.

- `question` gives the measurement and instructions. Its last line is JSON
  with the selected intervention, replacements by hypothesis, failed runs,
  unchanged controls, cost and budget ceiling in the reviewer's units.
  `max_attempts` is one. A separate operator must check and enforce both
  bounds. A depth result cannot clear a sailing.
- `hypotheses` holds two JSON strings, yes then no, naming each cause and
  its full prediction. Each `outcome_rules` key is one complete run-to-result
  object encoded with Python's `json.dumps(value, sort_keys=True, separators=(",", ":"))`.
  Only an exact match supports or refutes the **first** hypothesis.
  Missing, extra or conflicting readings and failed controls leave it open.
- `decision_refs` pin the selected decision lines. `evidence_refs` pin the
  question line and each failed or control receipt (`#L` and its line number).
  Each reference ends in `@sha256:` and the whole note's digest. Even an
  unrelated edit in that note changes the revision. The ID hashes the other
  eight fields using the same JSON encoding. Reordering choices, review
  lists or object keys leaves the request unchanged.

Exit 1 prints a reason on stderr and no request. Missing or inaccessible
evidence and stale reviews can all give `incomplete`. Clearance remains
with a person. Identical predictions cannot supply two outcome rules.
Only direct substitutions are supported. Changing an upstream input or
substituting an output needs a separate producer protocol. Nothing falls
back to another test if the chosen one cannot be exported. Invalid CLI
arguments or malformed reviews exit 2.

The export follows the [Factory v1 parser](https://github.com/bigthonk/factory/blob/abee1fec82703ed3291e06c45ba3edeb677eab83/integrations/exograph/investigations/request.py)
limits of 100 characters per observation key, 1,000 per question or
hypothesis, 32 references per list, 256 characters per reference and
64 KiB per file. It refuses oversized values without truncation.
To include that parser in the tests above, set `FACTORY_ROOT` to a
trusted checkout of Factory at that revision. The ordinary tests pin the
digest of the exact bytes Factory accepted, use the local exploration
history reader and check the retry importer's refusal.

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

Without `--budget`, exit 0 gives complete coverage of the selected checks. An empty `ranked`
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
