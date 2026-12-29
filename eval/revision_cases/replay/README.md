# Privacy-scoped replay export and review-yield benchmark

Can we compare decision-investigation strategies using actual review outcomes
without leaking future evidence or treating missing reviews as negatives?
The [impact evaluation](../../impact/README.md) measures graph reachability.
This directory owns a local, explicitly invoked exporter and an offline
review-yield benchmark that consumes only the authorized service operations
(`GET /api/session`, `GET /api/cases`, `GET /api/cases/reviews`) independently
of the UI. Python 3.9+, standard library only. No model calls, training jobs,
cloud services, or production service changes.

## Run the end-to-end synthetic fixture and tests

From the repository root, build the portable binary and run the two-client
service fixture and test suite in isolated temporary homes:

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/revision_cases/replay/fixture.py --binary rattle/rust/target/debug/exograph
python3 scripts/example-tests/run.py --binary rattle/rust/target/debug/exograph eval/revision_cases/replay
```

To save the 0600 exported synthetic replay bundles to a disposable directory
(for offline replay or external scorer runs):

```sh
work=$(mktemp -d)
python3 eval/revision_cases/replay/fixture.py \
  --binary rattle/rust/target/debug/exograph --export-dir "$work/exports"
python3 eval/revision_cases/replay/benchmark.py --budget 3 --synthetic \
  --input "$work/exports/fair.replay.json" \
  --input "$work/exports/harbor.replay.json" \
  --input "$work/exports/library.replay.json" \
  --input "$work/exports/orchard.replay.json"
rm -rf "$work"
```

## Export privacy-scoped cases from a live service

Export is off by default and runs only when explicitly invoked through
[export.py](export.py). It never reads `.revision-cases/` or `vaults/` on disk;
it talks strictly to the service HTTP API.

### 1. Explicit export authorization

Create a regular (non-symlink, <= 4096 bytes) export authorization JSON file
separately from vault read and case read grants:

```json
{
  "version": 1,
  "allow_export": true,
  "project": "fair",
  "scope": "org",
  "authorized_exporters": ["person:bea"],
  "retention_seconds": 3600,
  "expires_at": "2026-12-30T00:00:00Z"
}
```

At export time [export.py](export.py) enforces all of the following before
fetching and **rechecks them again after fetching every page and review
history** before writing anything:

- The authorization file is a regular file with exact closed v1 keys,
  `allow_export: true`, finite `retention_seconds` (`1..=31536000`), and an
  unexpired RFC3339 UTC `expires_at`.
- `GET /api/session` authenticates the caller with `identity_trust: "credential"`
  (unless `--allow-local` is explicitly passed for local testing), confirms the
  exact canonical caller chain is in `authorized_exporters`, and confirms
  `scope` is still in `vaults.read`.
- Every page of `GET /api/cases` and `GET /api/cases?event=<id>` is consumed
  from `cursor=null` through `more=false` with matching `project`, `scope`, and
  `reader`, followed by `GET /api/cases/reviews?event=<id>`.
- After fetching, the exporter re-reads the authorization file, re-verifies
  `GET /api/session`, and probes `GET /api/cases?limit=1`. Any change or
  revocation aborts the export and writes no output file.

### 2. Run preview and confirmed export

Keep bearer tokens and optional reproducible salts in owner-only (`0600`) files
(or pass the token via `--token-env`):

```sh
# Dry-run preview (writes nothing):
python3 eval/revision_cases/replay/export.py \
  --url "http://127.0.0.1:8080" \
  --auth-file /path/to/export-auth.json \
  --token-file /path/to/exporter.token

# Explicit confirmed write (atomic 0600 JSON output):
python3 eval/revision_cases/replay/export.py \
  --url "http://127.0.0.1:8080" \
  --auth-file /path/to/export-auth.json \
  --token-file /path/to/exporter.token \
  --out /path/to/fair.replay.json \
  --confirm-export
```

Pass `--salt-file /path/to/study.salt` (`0600`, >= 16 bytes) only when you need
deterministic opaque identifiers across repeated exports of the same project;
otherwise a fresh 32-byte CSPRNG key is generated in memory and never written
to disk.

### 3. What is included and what is excluded

| Included (`exograph-replay-v1`) | Excluded and rejected |
| --- | --- |
| Project-scoped keyed HMAC-SHA256 opaque IDs (`proj_*`, `scope_*`, `src_*`, `case_*`, `cand_*`, `node_*`, `doc_*`, `rev_*`) | Raw note text, observation prose, prompts, transcripts |
| Immutable pre-correction typed graph metadata (`mentions`, `src`, `served`, `line` vs `note` targets, observation dates, effective `[from, to)` intervals, completeness flags) | Personal identifiers (`person:*`, `agent:*`, `team:*`), caller chains, usernames |
| Separate `outcomes` section with per-candidate status (`verified_revise`, `verified_retain`, `unverified_*`, `uncertain`, `disputed`, `missing`), provenance, amendment counts, and coverage totals | Filesystem paths, vault names, note paths (`*.md`), line IDs, note checksums, bearer tokens, hidden-vault records |

Every export runs `verify_export_privacy` before returning or writing, rejecting
forbidden keys, sensitive path/identity/token patterns, and any raw note path,
checksum, handle, event ID, reviewer chain, or token collected from the service.

### 4. Retention, deletion, and revoked access

- **Bounded retention:** `export_metadata.expires_at` is set to the earliest of
  the authorization file's `expires_at`, `exported_at + retention_seconds`, and
  the earliest `expires_at` of any exported case. An export never extends a
  case's retention lifetime.
- **Deletion:** Exports are local `0600` files owned by the operator. Delete
  expired bundles, temporary directories, and any private `--salt-file` when
  the retention window ends or when underlying notes or cases are purged:
  `rm -f /path/to/*.replay.json /path/to/study.salt`.
- **Revoked access:**
  - Before or during export: removing the caller from `authorized_exporters`,
    setting `allow_export: false`, expiring the authorization file, removing
    the caller from `revision-cases.json` `readers`, removing the caller's
    vault membership in `exograph.toml`, or revoking the caller's credential
    causes [export.py](export.py) to abort with a non-zero exit and write
    nothing.
  - After export: the server cannot recall a file already written to local
    disk. If a caller's access is revoked or underlying records are deleted,
    the operator holding the local replay bundle must delete that bundle (and
    re-export only if still authorized under the new scope).

## Leakage controls and evaluation splits

[benchmark.py](benchmark.py) validates every bundle before splitting or scoring
and exits non-zero on any `LeakageError`:

- **Pre-correction vs. outcomes separation:** Closed schemas reject extra keys
  (such as `verdict`, `reviews`, `inspected`, `later`, or `post_change`) inside
  `pre_correction`.
- **No post-change links or outcome-encoding IDs:** Only `mentions`, `src`, and
  `served` edges are allowed in `pre_correction`; path hops must originate at
  the candidate node and terminate at the prior source document; `case_id` and
  `candidate_id` must match strict opaque hex patterns; `before_through < commit_order`;
  candidate `observed` dates cannot follow `timeline.recorded_at`; review
  `recorded_at` cannot precede `timeline.recorded_at`.
- **Missing, uncertain, disputed, unverified, and incomplete cases:** Never
  treated as negatives (`retain`). Every such case is preserved in
  `review_coverage` and listed under `exclusions` with exact reasons
  (`incomplete_capture`, `paths_truncated`, `missing_reviews`,
  `uncertain_reviews`, `disputed_reviews`, `unverified_reviews`). Only complete,
  exhaustively independently reviewed cases enter yield scoring.
- **Forward-in-time disjoint splitting:** Cases are grouped by both
  `project_id` and `source_lineage_id` so neither a shared project nor a shared
  source lineage (nor any shared `node_id` or `doc_id`) can cross train/eval.
  `max(train.recorded_at) < min(eval.recorded_at)` is strictly enforced.
- **Sample sufficiency:** Single-project datasets, datasets without a valid
  disjoint forward split, small samples (< 20 eval cases, < 2 eval projects, or
  < 10 eval verified revisions), and constructed synthetic fixtures are labeled
  `sample_sufficiency.label = "insufficient"` with explicit reasons and a
  disclaimer.

## Synthetic fixture results (budget K = 3)

[fixture.py](fixture.py) runs four isolated synthetic projects through the real
portable service with two credentialed clients (`person:alex` and `person:bea`)
plus a denied outsider (`person:cora` with a hidden vault twin), including a
backdated later edit + index rebuild on `orchard` and an incomplete-review case
(`verified_revise`, `disputed`, `uncertain`, and inspected-only `missing`) on
`library`.

- **Split:** 4 scorable train cases across 2 earlier projects (`fair`,
  `harbor`) -> 3 scorable eval cases across 2 strictly later projects
  (`library`, `orchard`), with 2 excluded cases (`library` incomplete review +
  `orchard` unreviewed post-review edit), 81 total candidates across 9 exported
  cases (62 independently verified, 1 disputed, 1 uncertain, 17 missing).
- **Strategy comparison at budget K = 3 (8 verified revisions in 3 eval cases, 9 inspections used):**

| Strategy | Verified revisions found @3 | Misses @3 | Recall @3 | Precision @3 |
| --- | --- | --- | --- | --- |
| `typed_traversal` | 6 / 8 | 2 | 0.750 | 0.667 |
| `heuristic` | 8 / 8 | 0 | 1.000 | 0.889 |
| `non_neural_ranker` | 8 / 8 | 0 | 1.000 | 0.889 |

**Interpretation limit:** `sample_sufficiency` is `insufficient`
(`small_eval_case_count`, `small_verified_revision_count`,
`constructed_synthetic_data`). These numbers come from a small hand-constructed
synthetic fixture designed to verify privacy scoping, leakage rejection,
coverage accounting, and budget-matched scoring. They **do not** imply
real-world accuracy or review-yield gains.

## Plugging in a future GNN scorer

[benchmark.py](benchmark.py) accepts any external scorer via
`--external-scorer NAME=COMMAND` using a leak-proof stdin/stdout JSON contract:

1. **Input on stdin (`exograph-scorer-input-v1`):**
   - `train`: list of `{case_index, pre_correction, labels}` where `labels` maps
     each `candidate_id` to `"revise"` or `"retain"`.
   - `eval`: list of `{case_index, pre_correction}` with **no** `outcomes`,
     `labels`, `case_id`, `project_id`, or `timeline` fields. Each candidate's
     typed heterogeneous graph (`node_id`, `doc_id`, `prior_node`, directed
     `paths` with `edge_kind`, `from_kind`, `to_kind`, and pre-correction
     `observed`/`valid` metadata) is provided directly inside `pre_correction`.
2. **Output on stdout (`exograph-scorer-output-v1`):**
   ```json
   {
     "format": "exograph-scorer-output-v1",
     "version": 1,
     "scores": [
       {"case_index": 0, "candidates": {"cand_0123456789abcdef": 0.91}}
     ]
   }
   ```
   Every `eval` `case_index` and every `candidate_id` must be present with a
   finite numeric score (higher = inspect sooner; ties break deterministically
   by ascending `candidate_id`).

### Example commands

Generate synthetic replay bundles and plug in a future GNN scorer alongside the
three built-in baselines under the same inspection budget (`K = 3`):

```sh
work=$(mktemp -d)
python3 eval/revision_cases/replay/fixture.py \
  --binary rattle/rust/target/debug/exograph --export-dir "$work/exports"

python3 eval/revision_cases/replay/benchmark.py \
  --budget 3 --synthetic \
  --input "$work/exports/fair.replay.json" \
  --input "$work/exports/harbor.replay.json" \
  --input "$work/exports/library.replay.json" \
  --input "$work/exports/orchard.replay.json" \
  --external-scorer "gnn=python3 /path/to/your_gnn_scorer.py --seed 0"
```

Minimal external scorer skeleton (reads `exograph-scorer-input-v1` from stdin,
trains only on `train`, scores `eval` from `pre_correction` alone, and writes
`exograph-scorer-output-v1` to stdout):

```python
import json, sys

payload = json.load(sys.stdin)
assert payload["format"] == "exograph-scorer-input-v1"
# Train a GNN on payload["train"] (pre_correction graphs + binary labels) here.
scores = []
for item in payload["eval"]:
    cand_scores = {
        c["candidate_id"]: float(len(c["paths"]))
        for c in item["pre_correction"]["candidates"]
    }
    scores.append({"case_index": item["case_index"], "candidates": cand_scores})
json.dump({"format": "exograph-scorer-output-v1", "version": 1, "scores": scores}, sys.stdout)
```
