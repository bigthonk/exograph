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

With `--export-dir`, the fixture saves an owner-only bundle for each project
through the live exporter. Revocation probes use a separate service root
whose data never enters the saved bundles or benchmark. To replay the saved
bundles locally, run

```sh
work=$(mktemp -d)
python3 eval/revision_cases/replay/fixture.py \
  --binary rattle/rust/target/debug/exograph --export-dir "$work/exports"
python3 eval/revision_cases/replay/benchmark.py --budget 3 \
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

### 1. Explicit export authorization and trust boundary

Create a regular (non-symlink, <= 4096 bytes) local export authorization JSON
file separately from vault read and case read grants:

```json
{
  "version": 1,
  "allow_export": true,
  "project": "fair",
  "scope": "org",
  "authorized_exporters": ["person:bea"],
  "retention_seconds": 3600,
  "expires_at": "<RFC3339_UTC_FUTURE_EXPIRY>"
}
```

Generate a 1-hour future UTC timestamp with Python's standard library:

```sh
python3 -c 'from datetime import datetime, timedelta, timezone; print((datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))'
```

**Trust boundary:** Because this tool makes no production service changes, the
live service enforces credentialed identity, `revision-cases.json` `readers`,
and current vault read access, while `--auth-file` + `--confirm-export`
provides **operator-attested local opt-in, scope binding, and revocation
checks** for cooperating operators. A standalone client cannot enforce a
separate server-side administrative boundary against a caller who already holds
a `readers` credential on the service; independent server-side export
authorization requires a future service-side `exporters` grant.

At export time [export.py](export.py) enforces all of the following before
fetching, validates every service response against closed `cases-v1.json`
schemas and field domains, and **rechecks authorization, live scope, case
availability, review-history stability, and expiry again immediately before
atomic `os.replace` commitment**:

- The authorization file is a regular file with exact closed v1 keys,
  `allow_export: true`, finite `retention_seconds` (`1..=31536000`), and an
  unexpired RFC3339 UTC `expires_at`.
- `GET /api/session` authenticates the caller with `identity_trust: "credential"`
  (unless `--allow-local` is explicitly passed for local testing), confirms the
  exact canonical caller chain is in `authorized_exporters`, and confirms
  `scope` is still in `vaults.read`.
- Every page of `GET /api/cases` and `GET /api/cases?event=<id>` is validated
  against closed `cases-v1.json` schemas and pagination/completeness invariants
  from `cursor=null` through `more=false`, reconciled between list summary and
  detail boundaries, checked for closed value domains (`reason == "decision"`,
  valid ISO dates, non-inverted intervals, connected pre-change paths
  originating at each candidate and terminating at the prior revision, no
  correction line or sibling correction-write note revision in pre-change
  graphs), and verified so every individual revision (`prior`, `correction`,
  candidates, path hops, and review evidence) belongs strictly to
  `vault == scope` before pseudonymization. Validation errors report field
  categories only and never echo rejected service prose.
- Review histories (`GET /api/cases/reviews?event=<id>`) validate closed
  schemas, matching `event` IDs, unique review IDs, strict linear per-actor
  amendment chains, in-scope evidence bound consistently to complete revision
  occurrences across graph and evidence, and per-commit historical
  `independently_verified` proofs (requiring a credentialed `person:` verifier
  with a caller chain disjoint from the verified reviewer, rooted acyclically
  in an eligible `human` or `agent_reported` judgment). Organization-config
  delegation checks (`may_act_for` in `exograph.toml`) remain enforced by the
  live service (`reviews.rs`). If an original verified reviewer later amends
  their judgment, the export succeeds cleanly while marking the obsolete
  verification `verification_active: false` so it never counts as an active
  verified label.
- After flushing and syncing the owner-only temporary file, the exporter checks
  the session and lists all cases again. It reads each review history, then
  lists all cases once more to catch changes during those reads. It checks the
  local grant and UTC clock after the last request, just before `os.replace`.
  Failed requests, changes to access, case membership, boundaries, store
  completeness or reviews, and a shorter **effective expiry** abort the save
  and remove the temporary file.
- The earliest deadline seen wins. For example, cutting service retention from
  an hour to ten minutes aborts a pending one-hour export. If the local grant
  expires in two minutes, both service deadlines still permit that two-minute
  export. A later service extension never lengthens the pending export.
- These reads do not form an atomic server snapshot. A review can change
  after its own check while other requests are in flight. Access or retention
  can also change after the last relevant response and before the rename.
  Closing those windows requires service support.

### 2. Run preview and confirmed export

Keep bearer tokens and the study salt in owner-only (`0600`) files (or pass the
token via `--token-env`). When exporting multiple bundles to be combined in one
multi-project benchmark study, pass the **same private `--salt-file`** to each
export so `export_metadata.identity_namespace` matches and project, lineage,
and graph-entity disjointness can be enforced across bundles:

```sh
# Dry-run preview (writes nothing):
python3 eval/revision_cases/replay/export.py \
  --url "http://127.0.0.1:8080" \
  --auth-file /path/to/export-auth.json \
  --token-file /path/to/exporter.token \
  --salt-file /path/to/study.salt

# Explicit confirmed write (atomic 0600 JSON output):
python3 eval/revision_cases/replay/export.py \
  --url "http://127.0.0.1:8080" \
  --auth-file /path/to/export-auth.json \
  --token-file /path/to/exporter.token \
  --salt-file /path/to/study.salt \
  --out /path/to/fair.replay.json \
  --confirm-export
```

Omitting `--salt-file` generates a fresh 32-byte CSPRNG salt in memory for a
single isolated export; [benchmark.py](benchmark.py) refuses to combine bundles
with differing `identity_namespace` values. The exporter keys
`export_policy_digest` with the same study salt so the grant fingerprint
cannot link exports across salts. The raw grant digest stays local.

### 3. What is included and what is excluded

| Included (`exograph-replay-v1`) | Excluded and rejected |
| --- | --- |
| Keyed HMAC-SHA256 opaque IDs (`proj_*`, `scope_*`, `src_*`, `csrc_*`, `crev_*`, `case_*`, `cand_*`, `node_*`, `doc_*`, `drev_*`, `rev_*`) and non-secret `identity_namespace` (`ns_*`) | Raw note text, observation prose, prompts, transcripts |
| Strictly separated `pre_correction` typed graph metadata (`mentions`, `src`, `served`, `line` vs `note` targets, exact note-version continuity via `drev_*`, project-independent revision identity via `crev_*`, pre-change `observed`/`valid`) | Personal identifiers (`person:*`, `agent:*`, `team:*`), caller chains, usernames |
| Separate `timeline`, `delivery`, and `outcomes` sections (per-candidate status, provenance, same-candidate verification links, amendment counts, coverage totals, and `synthetic` provenance flag) | Filesystem paths, vault names, note paths (`*.md`), line IDs, note checksums, bearer tokens, hidden-vault records |

Every export runs `verify_export_privacy` before returning or writing, rejecting
forbidden keys, sensitive path/identity/token patterns, and any raw note path,
checksum, handle, event ID, reviewer chain, or token collected from the service.

### 4. Retention, deletion, and revoked access

- **Bounded retention:** `export_metadata.expires_at` is set conservatively to
  the earliest of the authorization file's `expires_at`,
  `export_start + retention_seconds`, and the earliest `expires_at` of any
  exported case. An export never extends a case's retention lifetime. The
  [benchmark.py](benchmark.py) CLI always enforces `expires_at > now` against
  the live UTC clock at startup, before every external scorer invocation, and
  before committing any `--out` report.
- **Deletion:** Replay bundles and benchmark reports written via
  `benchmark.py --out` are atomic owner-only (`0600`) files (refusing symlinks).
  Delete expired bundles, derived benchmark reports, temporary directories, and
  any private `--salt-file` when the retention window ends or when underlying
  notes or cases are purged:
  `rm -f /path/to/*.replay.json /path/to/*report*.json /path/to/study.salt`.
- **Revoked access:**
  - Before or during export (including during the write stage and after final
    network rechecks, right before `os.replace`): removing the caller from
    `authorized_exporters`, setting `allow_export: false`, expiring the
    authorization file, removing the caller from `revision-cases.json`
    `readers`, removing the caller's vault membership in `exograph.toml`,
    purging an exported case, introducing a store gap, or revoking the caller's
    credential causes [export.py](export.py) to abort with a non-zero exit and
    commit nothing. Review amendments observed during the sequential per-event
    recheck also abort export (subject to the sequential multi-event
    observation window described above).
  - After export: the server cannot recall a file already written to local
    disk. If a caller's access is revoked or underlying records are deleted,
    the operator holding the local replay bundle must delete that bundle (and
    re-export only if still authorized under the new scope).

## Leakage controls and evaluation splits

[benchmark.py](benchmark.py) validates every bundle before splitting or scoring
and exits non-zero on any `LeakageError`:

- **Pre-correction vs. timeline, delivery, and outcomes separation:** Only
  `pre_correction` (`prior_node` and `candidates`) is exposed to predictors.
  Correction-derived metadata (`timeline.correction_node_id`,
  `timeline.correction_doc_rev_id`, `timeline.correction_content_rev_id`,
  `timeline.correction_observed`,
  `timeline.correction_valid`), delivery/completeness metadata (`delivery`),
  and `outcomes` never enter predictors.
- **Strict graph & temporal validation:** Only `mentions`, `src`, and `served`
  edges are allowed; every hop must originate from a `line` revision, chain
  through exact target line or note revisions (`doc_rev_id`), bind every node
  consistently to `(kind, doc_id, doc_rev_id, content_rev_id)`, exclude the
  correction line and any sibling line from the correction write's note
  revision (`correction_doc_rev_id`), and terminate at the exact prior revision.
  `before_through < commit_order`; candidate and correction `observed` dates
  cannot follow `timeline.recorded_at`; corrections and reviews cannot exceed
  `exported_at`; `latest_review_recorded_at` must equal the exact maximum
  review timestamp (or `null` when `review_count == 0`); `independently_verified`
  chains must be acyclic, rooted in an eligible original credentialed judgment
  on the same candidate, with reconciled evidence metadata; `history_length`
  must equal `sum(1 + amendment_count)`; `delivery.incomplete_reasons` and
  `store_incomplete_reasons` are restricted to the cases-v1 enums; coverage
  counters enforce exact JSON `int`/`bool` types.
- **Missing, uncertain, disputed, unverified, and incomplete cases:** Never
  treated as negatives (`retain`). Every such case is preserved in
  `review_coverage` (`verified_revise`, `verified_retain`, `unverified`,
  `uncertain`, `disputed`, `missing`) and listed under `exclusions` with exact
  reasons (`incomplete_capture`, `response_cut`, `graph_limit`, `path_limit`,
  `paths_truncated`, `missing_reviews`,
  `uncertain_reviews`, `disputed_reviews`, `unverified_reviews`). Store gaps
  (`store_complete: false`) propagate into `dataset` and `sample_sufficiency`.
  Only complete, exhaustively independently reviewed cases enter yield scoring.
- **Forward-in-time disjoint splitting (including label availability):**
  Both split modes require a shared `identity_namespace` and group all cases
  before excluding any from scoring. An unreviewed case can still link two
  projects. When one project’s correction becomes another project’s prior
  revision, identical content gives both the same keyed revision ID. The
  benchmark uses the correction ID only for validation and grouping. It links cases
  by `project_id`, `source_lineage_id`, `content_lineage_id`, `candidate_id`,
  and all graph `node_id`/`doc_id`/`doc_rev_id`/`content_rev_id` values
  (including intermediate hops and corrections). It rejects duplicate split
  IDs and enforces both
  `max(train.recorded_at) < min(eval.recorded_at)` AND
  `max(train.latest_review_recorded_at) < min(eval.recorded_at)`.
- **Sample sufficiency:** Single-project datasets, datasets without a valid
  disjoint forward split, datasets with `store_complete: false`, small samples
  (< 20 eval cases, < 2 eval projects, or < 10 eval verified revisions), and
  any dataset whose bundle carries `export_metadata.synthetic: true` are
  labeled `sample_sufficiency.label = "insufficient"` with explicit reasons and
  a disclaimer.

## Synthetic fixture results (budget K = 3)

[fixture.py](fixture.py) runs four isolated synthetic projects through the real
portable service with two credentialed clients (`person:alex` and `person:bea`)
plus a denied outsider (`person:cora` with a hidden vault twin), verifying
exact pre-edit vs. post-rebuild export equality on `orchard` across a backdated
later edit and index rebuild, and preserving an incomplete-review case
(`verified_revise`, `disputed`, `uncertain`, and inspected-only `missing`) on
`library`.

- **Split:** 4 scorable train cases across 2 earlier projects (`fair`,
  `harbor`) -> 3 scorable eval cases across 2 strictly later projects
  (`library`, `orchard`), with 2 excluded cases (`library` incomplete review +
  `orchard` unreviewed post-review edit), 81 total candidates across 9 exported
  cases (62 independently verified: 19 revise + 43 retain; 0 unverified;
  1 disputed; 1 uncertain; 17 missing).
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
`--external-scorer NAME=COMMAND` using a per-eval-case stdin/stdout JSON
contract invoked strictly in chronological `eval` order.

**Payload separation vs. sandboxing:** Each invocation's stdin payload contains
only `train` and a single `eval_case` (`pre_correction` alone—no other eval
graphs, delivery metadata, correction metadata, timelines, or eval outcomes).
This provides **payload separation for a trusted local scorer**, not OS process
or filesystem sandboxing (the subprocess inherits the caller's environment and
working directory). To evaluate an untrusted scorer without shared filesystem
state, wrap `COMMAND` in an OS container or sandbox.

1. **Input on stdin (`exograph-scorer-input-v1`):**
   - `train`: list of `{case_index, pre_correction, labels}` where `labels` maps
     each `candidate_id` to `"revise"` or `"retain"`.
   - `eval_case`: `{"pre_correction": {"prior_node": ..., "candidates": [...]}}`
     for the single evaluation case being scored. Each candidate carries its
     pre-change `node_id`, `doc_id`, `doc_rev_id`, `content_rev_id`,
     `observed`, `valid`, and directed typed `paths`.
2. **Output on stdout (`exograph-scorer-output-v1`):**
   ```json
   {
     "format": "exograph-scorer-output-v1",
     "version": 1,
     "candidates": {"cand_0123456789abcdef": 0.91}
   }
   ```
   Every `candidate_id` in `eval_case.pre_correction.candidates` must be present
   with a finite numeric score (higher = inspect sooner; ties break
   deterministically by ascending `candidate_id`).

### Example commands

Generate synthetic replay bundles and plug in a future GNN scorer alongside the
three built-in baselines under the same inspection budget (`K = 3`):

```sh
work=$(mktemp -d)
python3 eval/revision_cases/replay/fixture.py \
  --binary rattle/rust/target/debug/exograph --export-dir "$work/exports"

python3 eval/revision_cases/replay/benchmark.py \
  --budget 3 \
  --input "$work/exports/fair.replay.json" \
  --input "$work/exports/harbor.replay.json" \
  --input "$work/exports/library.replay.json" \
  --input "$work/exports/orchard.replay.json" \
  --external-scorer "gnn=python3 /path/to/your_gnn_scorer.py --seed 0"
```

Minimal external scorer skeleton (reads `exograph-scorer-input-v1` from stdin,
trains only on `train`, scores the single `eval_case` from `pre_correction`
alone, and writes `exograph-scorer-output-v1` to stdout):

```python
import json, sys

payload = json.load(sys.stdin)
assert payload["format"] == "exograph-scorer-input-v1"
# Train a GNN on payload["train"] (pre_correction graphs + binary labels) here.
pre = payload["eval_case"]["pre_correction"]
cand_scores = {
    c["candidate_id"]: float(len(c["paths"]))
    for c in pre["candidates"]
}
json.dump({"format": "exograph-scorer-output-v1", "version": 1, "candidates": cand_scores}, sys.stdout)
```
