# Read a direct replay result without inheriting permission to act

The [gap-priority exporter](../gap-priority/README.md#export-a-reviewed-inspection)
emits a portable v1 request for the South depth survey (`gap_direct_replay`).
The [retry-only importer](../investigations/README.md#import-the-exploration-sample)
rejects that request. This read-only consumer lets a fresh reader verify a
disposable v1 result (or a matching Factory artifact) after the executor's
private state is discarded, without modifying vaults, granting clearance, or
commissioning work.

## Replay the comparison offline

From the repository root on Linux with Python 3.9+, Git, and Cargo, build the
portable binary and run the comparison demo and colocated tests:

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH="${CARGO_TARGET_DIR:-$PWD/rattle/rust/target}/debug/exograph"
python3 -IB examples/direct-replay-result/walkthrough.py --binary "$EXOGRAPH"
python3 -B -m unittest discover -s examples/direct-replay-result -v
```

The [walkthrough](walkthrough.py) exports a real `#1308` request in a temporary home,
writes disposable v1 results and raw reading files inside a separate simulated
executor directory (alongside a private ledger), copies only the portable
handoff files out, deletes the executor directory completely, and runs
[consume.py](consume.py) in a fresh reader subprocess as `person:pilot` with
its own isolated `HOME`. No account, remote, model, or Factory checkout is
required.

The [South replay evaluation](../../eval/south_replay/README.md) asks the
same question of this reader and of the retry importer. The importer fails it.

| Case | East, West, Tank | Claimed | Exit / Status | Classification | Berth recommendation | Safety clearance |
| --- | --- | --- | --- | --- | --- | --- |
| Complete `yes` (`both_pass`) | pass, pass, pass | `supported` | `0` / `settled` | `decisive_support` (`is_negative_result: false`) | `South` (cited) | Still open (`Birch` or `neither`) |
| Complete `no` (`both_fail`) | fail, fail, pass | `refuted` | `0` / `settled` | `decisive_refutation` (`is_negative_result: true`) | `divert` (cited) | Still open (`Birch` or `neither`) |
| Failed tank control | pass, pass, fail | `inconclusive` | `0` / `open` | `open_observation` (`failed_control`, `is_negative_result: false`) | None (`South` or `divert`) | Still open |
| Stale decision | pass, pass, pass | `supported` | `1` / `stale` | Withheld (`stale_pin`) | Withheld (`null`) | — |
| Missing width + depth pass | pass, pass, pass | `supported` | `0` / `settled` | `decisive_support` (depth only; width still missing) | None (`South` or `divert`; blocked by width) | Still open |
| Missing width + depth fail | fail, fail, pass | `refuted` | `0` / `settled` | `decisive_refutation` (`is_negative_result: true`) | `divert` (width still listed as missing) | Still open |
| Mismatched claimed result | fail, fail, pass | `supported` | `1` / `mismatch` | Rejected (`claimed_result_mismatch`) | Withheld (`null`) | — |

In every case `authorization` reports `measurement_only: true`,
`decision_change_authorized: false`, `operational_clearance_granted: false`,
`work_commissioned: false`, `approval_changed: false`, and
`vault_modified: false`.

## Use it from the existing workflow

1. Follow the [memory workflow](../memory-workflow/WORKFLOW.md) to verify
   identity, scope, current lines, sources, and authority.
2. Export the reviewed direct-replay request with
   [gap-priority](../gap-priority/README.md#export-a-reviewed-inspection) and
   keep the exact exported `request.json` bytes within the same audience.
3. Receive the v1 result (`result.json`) and its raw reading artifact inside a
   local regular directory (`--evidence-dir`), without symlinks. The consumer
   never reads an executor ledger and never accepts an untrusted artifact
   without the caller's own `--request`.
4. Run `consume.py` in a fresh reader process on the synced local root using
   the caller's `--as` (and `--for` in chain order for acting parents) and the
   selected `--choice` arguments. Supply every decision pinned in
   `request.decision_refs` **together with** any operational or Safety clearance
   decisions you need checked (such as `Sail Birch` below); if only the
   measurement decision is supplied, `approval_coverage.status` reports
   `measurement_decisions_only` so omitted approvals are never mistaken for
   cleared ones:

```sh
python3 -IB examples/direct-replay-result/consume.py \
  --binary "$EXOGRAPH" \
  --root "$ROOT" \
  --as person:pilot \
  --request "$HANDOFF/request.json" \
  --result "$HANDOFF/result.json" \
  --evidence-dir "$HANDOFF/evidence" \
  --choice 10 'org:choices.md#^af50a56044bb' South divert \
  --choice 9 'org:choices.md#^0181e616415c' Birch neither \
  --choice 1 'org:choices.md#^92c182c562a1' print print
```

5. Optionally pass `--disagreement <packet.json> --policy <policy.json>` (the
   [disagreement-gaps](../disagreement-gaps/) format, such as `south.json`) to
   run `derive.derive()` in the same two-pass reader, reconcile its observed
   revisions against the main graph and request pins, bind the derived
   measurement to the consumed request's question, decision, and actions, and
   include the supplied participant claims (with verified observation
   references and checked decision bindings) under
   `retained_disagreement.positions`. As in
   [disagreement-gaps](../disagreement-gaps/README.md#reading-the-result), this
   checks quoted `[report]` lines, policy routing, and forecast consistency; it
   cannot authenticate that a named participant authored or endorsed the
   supplied `claims.*.text` strings.
6. Inspect the JSON output before proposing any human action:
   - **`measurement`**: recomputed classification (`decisive_support`,
     `decisive_refutation`, `open_observation`, or `missing_data`), exact
     `readings` (`east`, `west`, `tank`), verified `inputs` (replaced failed
     runs and `"unchanged"` controls), `is_negative_result`, and both
     `result_limitations` and `evidence_limitations` (plus their combined
     `limitations` list).
   - **`recommendations`**: cited before/after outcomes per pinned decision,
     whether the measurement changes the proposed route, any
     `open_other_premises` / `blocked_by_other_premises`,
     `citations.resolved_premises` naming every other premise of that
     decision with an answer in force (its `state`, the effective
     `answer_ref` after any correction and the `checksum` of the note it was
     read at, joined in `answer_pin`), so two reports that differ only in a
     width answer never carry the same citations, and
     `caller_supplied_action_mapping` showing the caller's `--choice ALL_YES
     ANY_NO` labels alongside `verified_by_request: false` (since `#1308`
     requests pin decision references, not action labels) and per-decision
     `verified_by_disagreement_packet` (`true` only for a decision actually
     matched by a bound `--disagreement` packet).
   - **`retained_disagreement`**: both competing hypotheses from the request
     (with `implied_actions` computed via `priority.rank()` while preserving
     other live premises), the pinned original failed and control receipts, any
     live vault `[contradiction]` lines (`live_disputes`), and optional
     supplied participant claims with verified observation references.
   - **`other_missing_premises`**: remaining unmeasured `measurable: ` checks
     (such as missing width).
   - **`outstanding_human_reviews`** and **`approval_coverage`**: all remaining
     open non-`measurable: ` questions across the selected choices (such as
     `"Did Safety clear South berth?"`), preserved regardless of whether
     current action labels differ, with `requires_human_review: true`,
     `cleared_by_measurement: false`, and `affects_selected_decision` showing
     whether the question can still change a selected choice, plus explicit
     disclosure of which decisions were inspected via `--choice`.
   - **`authorization`**: confirms that a verified depth measurement is not
     permission to change a decision or authorize sailing. Any note write or
     operational clearance remains a separate human-approved step.

## Consuming a matching Factory artifact (optional)

This consumer does not require Factory (`bigthonk/factory`). When a matching
Factory direct-replay export (`bigthonk/factory#463`,
`integrations/exograph/direct_replay_export`) is available locally, its
exported evidence file (`<32-hex>.json`) and separate receipt (`status:
"exported"`, `result_ref`, `sha256`, `approval_sha256`) can be passed directly
alongside your own `#1308` `request.json`:

```sh
python3 -IB examples/direct-replay-result/consume.py \
  --binary "$EXOGRAPH" \
  --root "$ROOT" \
  --as person:pilot \
  --request "$HANDOFF/request.json" \
  --evidence-dir "$FACTORY_EVIDENCE_DIR" \
  --factory-receipt "$FACTORY_RECEIPT" \
  --choice 10 'org:choices.md#^af50a56044bb' South divert \
  --choice 9 'org:choices.md#^0181e616415c' Birch neither
```

- When Factory also returned a v1 `result.json` (for a `supported` or `refuted`
  complete match), pass `--result "$FACTORY_RESULT"` as well so the claimed
  outcome and `result_refs` are cross-checked against the recomputed reading.
- When Factory returned `status: "open"` (split readings or failed tank
  control, where Factory omits the v1 result envelope), omit `--result` and
  supply `--factory-receipt` plus `--evidence-dir`.
- In Factory mode, `--factory-receipt` is **required** whenever `result_ref`
  uses the 32-hex Factory format (omitting the receipt is rejected with
  `factory_receipt_required`). `consume.py` checks canonical artifact bytes,
  receipt `sha256` equality, required `scope` bounds (`human_approved: true`,
  `disposable: true`, `max_attempts`, `max_cost`), and complete
  `east`/`west`/`tank` readings (incomplete Factory observations are rejected
  as `invalid_result`). Keep the receipt and artifact in trusted private
  storage under the same audience; this consumer cannot reconstruct Factory's
  private `Approval` object or authenticate the dispatcher.

## Missing data vs. negative results and exit codes

- **Negative result (`is_negative_result: true`)**: ONLY when all required runs
  and unchanged controls are present, every control passed, the exact canonical
  reading matches a `"refuted"` entry in `request.outcome_rules`, and the
  claimed result (if provided) agrees.
- **Missing data (`classification: "missing_data"`, `is_negative_result: false`)**:
  in disposable v1 mode, an absent or `null` reading paired with an
  `inconclusive` or `failed` result (with non-empty `limitations`), or an empty
  `failed` execution, always recomputes `recomputed_outcome: "inconclusive"`
  and `open_reason: "missing_readings"` from the readings alone (preserving
  the executor's `claimed_outcome` and `executor_reported_failure` separately),
  leaves the question open (`status: "open"`, exit `0`), and never refutes a
  hypothesis. Claimed/recomputed mismatches take precedence: claiming
  `supported` or `refuted` on missing data, or claiming `failed` on complete
  readings, is rejected as `mismatch` (exit `1`). Factory artifacts require
  complete readings and reject missing runs as `invalid_result`.
- **Open observation (`classification: "open_observation"`, `is_negative_result: false`)**:
  a failed control (`failed_control`), split/mixed failed runs
  (`conflicting_observations`), or a live `[contradiction]` on the question in
  the vault (`live_dispute`). Leaves the question open (`status: "open"`, exit `0`).
- **Exit `0`**: complete two-pass vault verification (`status: "settled"` or
  `status: "open"`).
- **Exit `1`**: incomplete coverage or rejected input (`status: "stale"` for
  drifted note checksums, effective decision supersession, or any effective
  dated answer on the pinned question—even if disputed; `status: "mismatch"`
  when claimed outcome disagrees with recomputed readings; `status: "invalid_result"`
  or `"invalid_request"` for malformed/tampered inputs or a missing Factory
  receipt; or opaque `status: "incomplete"` / `reason: "unavailable"` when the
  vault is inaccessible, cut, truncated, or changed between passes).
- **Exit `2`**: CLI usage error.

## Access boundaries and limitations

- All vault reads use one-shot `exograph call` (`status`, `read`, `links` only)
  under the caller's asserted identity in two identical passes. Nothing writes
  to the vault, starts an indexer, or runs an executor.
- Vault authorization is checked before disclosing result mismatches or pin
  details. An absent note and an unauthorized private-vault note return the
  same opaque `unavailable` refusal.
- Local JSON files (`--request`, `--result`, `--factory-receipt`,
  `--disagreement`, `--policy`) and `--evidence-dir` entries are opened
  descriptor-by-descriptor with `O_NOFOLLOW | O_NONBLOCK`, regular-file
  checks, strict JSON parsing (rejecting duplicate keys, `NaN`/`Infinity`, and
  overflowing non-finite numeric literals), and a 64 KiB cap.
- Trust boundaries: this consumer trusts the local machine, asserted identity,
  the caller's retained `#1308` request, the caller-supplied `--choice` action
  labels (the `#1308` request pins decision references without action labels,
  so `recommendations[].caller_supplied_action_mapping.verified_by_request` is
  always `false` and only `--disagreement` cross-checks the action mapping),
  and the channel delivering the raw readings. Content digests verify
  integrity between the result and raw readings, not who performed the
  physical measurement. Two separate read passes do not form an atomic
  database transaction. Only `gap_direct_replay` requests with `max_attempts: 1`
  are supported; indirect substitutions, re-running experiments, and recording
  decisions stay outside this tool.
