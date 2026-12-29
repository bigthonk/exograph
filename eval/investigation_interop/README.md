# Does the returned result answer the original question?

Exograph (`#915`, `examples/investigations/`) and Factory (`bigthonk/factory#110`,
`integrations/exograph/investigations/`) share a JSON v1 request and result envelope.
Matching field names alone do not prove that a returned result actually supports or refutes
the requested conclusion: an envelope can belong to another request, omit its receipt,
run a different test, miss the experimental fault, invert the hypotheses, repeat an attempt,
or present missing data as a negative result.

This directory is a standalone, read-only conformance suite for the documented v1 exchange.
The conformance suite, CLI checks, and export adapters use only the Python 3.9+ standard
library and public synthetic vectors independent of both implementations. They never execute
a test named in untrusted input.

## Run it

From the repository root:

```sh
# 1. Self-contained fixture conformance (no external repo or Exograph binary needed)
python3 -B eval/investigation_interop/run.py suite --with-compat
python3 -B -m unittest discover -v -s eval/investigation_interop

# 2. Validate local request, result, and receipt files directly
python3 -B eval/investigation_interop/run.py check \
  --request eval/investigation_interop/fixtures/valid_retry/request.json \
  --result eval/investigation_interop/fixtures/valid_retry/attempt1_result.json \
  --receipt eval/investigation_interop/fixtures/valid_retry/attempt1_receipt.json \
  --result eval/investigation_interop/fixtures/valid_retry/attempt2_result.json \
  --receipt eval/investigation_interop/fixtures/valid_retry/attempt2_receipt.json \
  --expected-test-digest aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --allowed-scope team/dock

# Negative example (exits 1 with request_id_mismatch and receipt_request_mismatch)
python3 -B eval/investigation_interop/run.py check \
  --request eval/investigation_interop/fixtures/invalid_swapped_id/request.json \
  --result eval/investigation_interop/fixtures/invalid_swapped_id/result.json \
  --receipt eval/investigation_interop/fixtures/invalid_swapped_id/receipt.json

# 3. Print the v1 compatibility summary between Exograph #915 and Factory #110
python3 -B eval/investigation_interop/run.py compat
```

### Optional local export adapters (read-only)

To check real exports produced locally by either side without importing or executing their
code:

```sh
# Exograph #915 export (request.json, result.json, and private state ledger)
# Producer vault is fixed to team/dock and checked against --allowed-scope before reading the ledger.
python3 -B eval/investigation_interop/run.py adapt --format exograph \
  --request WORK/request.json \
  --result WORK/result.json \
  --ledger "WORK/state/$REQUEST_ID" \
  --allowed-scope team/dock

# Factory #110 export directory (result.json + evidence/<sha256>.json)
# --request is required so an export cannot certify itself without the caller's original request.
python3 -B eval/investigation_interop/run.py adapt --format factory \
  --export-dir OUT \
  --request WORK/request.json \
  --allowed-scope sample/export
```

### Optional isolated end-to-end check (labeled separately)

Fixture conformance (`"mode": "fixture_conformance"`) and end-to-end execution
(`"mode": "end_to_end_execution"`) are always reported under separate labels. To run the
local `examples/investigations/` cycle against a freshly built portable Exograph binary in
an isolated temporary `HOME` and verify its exported files through the Exograph adapter
(requires Python 3.11+ on Linux, Git, and Cargo, matching `examples/investigations/README.md`):

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 -B eval/investigation_interop/run.py e2e-exograph \
  --binary rattle/rust/target/debug/exograph
```

## What is checked

| Check | What fails conformance |
| --- | --- |
| **Strict JSON & v1 schema** | Duplicate JSON keys, `NaN`/`Infinity`, boolean/float type confusion (`version: true`, `1.0`), missing/extra fields, invalid `test_id` or path-like references |
| **Identifiers & correlation** | Swapped `request_id` on the outer envelope or inside the supporting receipt, malformed `attempt_id`, or attempt numbers out of range |
| **Attempt & retry chain** | Duplicate `attempt_id`, reused receipt ref, missing earlier attempts when starting at attempt `> 1`, broken `previous_ref`, exceeding `max_attempts`, or retrying after a conclusive outcome |
| **Supporting receipt presence** | Empty `result_refs`, missing receipt, mismatched receipt ref, or tampered bytes against a `sha256:` reference |
| **Hypothesis mapping & outcome rules** | Reversed/altered `hypotheses`, mismatched `target_hypothesis`, altered `outcome_rules`, unknown rule observations for `retry_after_ack_loss`, or claimed `outcome` disagreeing with `outcome_rules[recomputed_observation]` |
| **Condition & evidence recomputation** | Claiming `supported` or `refuted` when the fault precondition was not observed (e.g., `ack_kept` / `ack_lost: false`), when counts are incomplete/inconsistent (`[1, 2, 1]`), or when execution failed |
| **Changed test** | Different `test_id`, mismatched `test_digest` or `source_digests`, or a test digest/variant that changes between retry attempts |
| **Access boundaries** | Symlinks or path traversal when reading local files, path separators in `result_refs`, or receipts outside `--allowed-scope` |

## Missing data vs. a negative result

Every conforming result carries an explicit classification in `hypothesis_mapping`:

- **`decisive_refutation`** (`is_negative_result: true`): only when `outcome == "refuted"`
  is backed by a verified observation (such as `single_save`) mapped to `"refuted"` by the
  request's own `outcome_rules`.
- **`decisive_support`** (`is_negative_result: false`): `outcome == "supported"` backed by
  a verified observation mapped to `"supported"`.
- **`missing_data`** (`is_negative_result: false`): `outcome` is `"inconclusive"` or
  `"failed"` with non-empty `limitations`. Missing, inconsistent, unmapped, or aborted runs
  never count as a negative result and never refute a hypothesis.

`decision_change_authorized` is always `false`: passing conformance verifies evidence and
never changes an adopted decision without human review.

## Using this from the existing workflow

1. Start from the [memory workflow](../../examples/memory-workflow/WORKFLOW.md) and the
   [investigation example](../../examples/investigations/README.md) to confirm competing
   claims, scope, and human approval before commissioning an experiment.
2. When an executor returns a v1 result, check it before proposing any decision update.
   For the local records example, run `adapt --format exograph` between `run` (or `retry`)
   and `accept`, using the latest result and the same private state directory. For Factory,
   use `adapt --format factory` on the returned export. Use `check` for standalone receipts,
   in attempt order, with one result and one receipt per attempt.
3. Pass `--allowed-scope` matching the vault or project the reader is permitted to inspect,
   and pass `--request` with the caller's original approved request file (never rely solely
   on a request embedded inside an untrusted export).
4. Stop on a nonzero exit or `conformant: false`. A rejected exchange has no usable
   observation or hypothesis mapping. Resolve the finding or request a fresh export.
   For a conforming `missing_data` result, treat the question as still open (or authorize a
   bounded retry within `max_attempts`). It gives no negative conclusion.
5. If conformance reports `decisive_support` or `decisive_refutation`, present both the
   original competing claims and the verified observation to a person for explicit review
   and a separate `supersedes` write if they decide to change the adopted choice.

### Direct Python checks

From the repository root, the following checks the same standalone retry as the CLI example.

```python
from pathlib import Path
from eval.investigation_interop import AttemptRecord, check_exchange, load_json_file, parse_standalone_receipt
from eval.investigation_interop.schema import MAX_RECEIPT_BYTES, read_safe_file

root = Path("eval/investigation_interop/fixtures/valid_retry")
request, _ = load_json_file(root / "request.json")
scopes = {"team/dock"}
history = []
for number in (1, 2):
    result, _ = load_json_file(root / f"attempt{number}_result.json")
    raw = read_safe_file(root / f"attempt{number}_receipt.json", limit=MAX_RECEIPT_BYTES)
    receipt = parse_standalone_receipt(raw, result["result_refs"][0], allowed_scopes=scopes)
    history.append(AttemptRecord(result, receipt))
report = check_exchange(request, history, expected_test_digest="a" * 64, allowed_scopes=scopes)
assert report["conformant"], report["findings"]
print(report["hypothesis_mapping"]["evidence_class"])
```

For exported files, use `adapt_exograph_export` or `adapt_factory_export` from the same
package and inspect `["report"]`. Catch `ValueError` for unreadable or malformed inputs.
Keep the original bytes when passing parsed receipts to `check_exchange`. Constructing
an opaque standalone receipt without bytes checks the supplied fields only. It cannot
establish what an earlier file contained. A digest, ledger or sealed export always
requires the original bytes. Omitting the scope allowlist disables scope filtering.

## Disposition of [#1099](https://github.com/bigthonk/exograph/pull/1099) round 5

| Finding | Rule enforced by the checker |
| --- | --- |
| 1. Conflicting or stale Exograph rows | Every receipt must use the same ledger bytes. Supply all rows in order through the latest one. Every earlier row must be accepted. Mixing receipt formats is rejected. |
| 2. Factory retries | Each seal must validate against the project, queue item, request and test settings, including timeout. The approval digest and ID must stay fixed. This also rejects a replacement approval with identical content but a new ID. |
| 3. Scope and disclosure | Check the scope in the original evidence as well as the supplied receipt. A denial returns one redacted placeholder. Any failed integrity check withholds observations for the entire exchange. |
| 4. Opaque receipts | Decode the original bytes again and compare fields with exact types, including nested lists and flags. Apply the same field checks to direct objects. |
| 5. Malformed delivery status | A delivered event needs a string status. Arrays and objects yield `invalid_receipt` even for failed runs. |
| 6. Ledger errors | `cycle()` in [investigate.py](../../examples/investigations/investigate.py) writes only `Attempt interrupted.` or `Local test failed or timed out.` with null counts. Completed attempts have a null error. |
| 7. Opaque record IDs | `assess()` accepts nonblank IDs including an escaped `\u0000`. The local ledger path permits this in `evidence_refs` only. Generic validation, scope and receipt handle restrictions remain in force. |
| 8. Mixed controls | The spoofed ledger vector lacks only its bytes. The tests restore them as a positive control. Negative reads, boolean delivery numbers, missing records, digest changes and source changes are tested separately. |

## Compatibility summary (#915 vs. factory#110)

Both implementations share the exact 9-field v1 request, 6-field v1 result, `<request_id>:<n>`
attempt numbering, `retry_after_ack_loss` test ID, and `{"duplicate_save": "supported",
"single_save": "refuted"}` outcome rules, treating `hypotheses[0]` as the primary hypothesis
by convention.

Six divergences prevent direct cross-consumption without an adapter (also available via
`run.py compat`):

1. **`result_refs` resolution:** `#915` emits a random 32-hex handle resolved only inside
   its private local state ledger, whereas `factory#110` emits `sha256:<64-hex>` resolved
   inside `export/evidence/<hex>.json`.
2. **Supporting evidence schema:** `#915` stores `[first, after_retry, rebuilt]` counts and
   an error string in its ledger; `factory#110` seals an event trace (including `ack: lost`),
   saved records, approval digest, `previous` link, and source digests.
3. **Limitations text:** `#915` uses plain sentences; `factory#110` prefixes fixed codes
   such as `no_observation:`.
4. **Writer variant selection:** `#915` always runs blind retry on a fresh checksum;
   `factory#110` selects a policy-controlled `subject` (`reconcile`, `append_again`,
   `ack_kept`, `stalled`). The v1 request itself does not carry a `subject` field.
5. **Implicit hypothesis target:** the v1 request has no explicit `target_hypothesis` field,
   so receipts must preserve the exact ordered `hypotheses` array to prevent silent inversion.
6. **Reference array and length limits:** `#915` accepts arbitrary non-empty opaque
   `evidence_refs` strings with no item-count or 256-character cap. The checker limits
   local envelope files to 64 KiB and never opens those IDs as paths. In contrast, `factory#110` caps
   `decision_refs`, `evidence_refs`, `hypotheses`, and `outcome_rules` at 32 entries and
   individual refs at 256 characters.

## Limitations

- This suite checks local JSON files and synthetic or exported receipts; it does not connect
  to a live Exograph server, network transport, or Factory dispatcher.
- Content digests prove internal consistency between a result and its receipt, not who
  produced the export. Receive exports over a trusted channel.
- The Exograph adapter covers the `#915` local records workflow only. Imported exploration
  requests use a different ledger with additional approval fields. The local ledger
  records counts without a raw event trace, and the adapter
  cannot independently recompute `request.id` (which hashes the live scoped snapshot and
  executable binary) or verify live snapshot/binary freshness from the exported JSON files
  alone; verifying the discarded-reply precondition for `#915` still depends on trusting the
  local binary/executor.
- Standalone `check --receipt-dir` looks up `<hex>.json` for a `sha256:<hex>` reference on
  content-addressed standalone receipts (which omit `receipt_ref` so the file hash matches
  `result_refs[0]`). Use `adapt --format factory` for Factory's sealed
  `evidence/<sha256>.json` layout.
- Only `retry_after_ack_loss` has built-in count and trace decoders; other test IDs use the
  generic `conditions` receipt kind (`preconditions_met`, `evidence_complete`,
  `observed_condition`).
