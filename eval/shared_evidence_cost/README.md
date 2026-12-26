# Bounding repeated evidence reads across many related decision checks

When an organization checks dozens or hundreds of decisions that all cite a small set of
common policies and source records, reading each shared reference again for every decision
multiplies MCP calls and payload bytes linearly (`O(N * K)`). This package provides an
importable, request-local batch reader (`RequestBatchReader`) that bounds repeated visible
reads to unique references within a compatible snapshot (`O(U)`), plus a benchmark and test
suite against real portable Exograph MCP sessions.

No global cache is used. No paid model calls, network access, credentials, or private data
are required.

## Quick start

Build the portable Rust rewrite binary (`rattle/rust/`) and run the colocated tests and
benchmark from the repository root:

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/shared_evidence_cost/test_shared_evidence_cost.py --unit-only
python3 eval/shared_evidence_cost/test_shared_evidence_cost.py
python3 eval/shared_evidence_cost/run.py --binary rattle/rust/target/debug/exograph --sizes 1 10 100
```

`run.py` also accepts `--out report.json` and `--revision "$(git rev-parse --short HEAD)"`.
If `--binary` is omitted, it checks `EXOGRAPH_BINARY`, then
`rattle/rust/target/release/exograph`, then `rattle/rust/target/debug/exograph`. Every run
creates isolated temporary roots and removes them on exit.

## Using `RequestBatchReader` from an existing workflow

`RequestBatchReader` consumes any MCP client implementing `call(tool, args) -> (ok, body, seconds)`
(such as `eval/mcp.py`'s `mcp.Server` or `InstrumentedMcpSession`). Create one reader per
request using a `with` block; closing it clears all request-local entries and refuses
further reads.

```python
from eval.shared_evidence_cost import (
    DecisionCheckSpec,
    EvidenceRef,
    InstrumentedMcpSession,
    RequestBatchReader,
    ScopeSpec,
    evaluate_decision,
)

with InstrumentedMcpSession("rattle/rust/target/release/exograph", root, ["--as", "person:alice"]) as session:
    with RequestBatchReader(
        session,
        scope=ScopeSpec(vaults=("org", "team/alpha")),
        effective_date="2026-03-15",
        verify_revision="status",  # or "snapshot" for a single immutable request snapshot
        expected_chain=["person:alice"],
    ) as reader:
        # Direct reference reads deduplicate identical visible MCP reads within the snapshot:
        first = reader.read_ref(EvidenceRef(vault="org", note="policies/shared-pool-policy.md"))
        second = reader.read_ref(EvidenceRef(vault="org", note="policies/shared-pool-policy.md"))
        assert first.visible and not first.from_cache
        assert second.visible and second.from_cache

        # Or evaluate a batch of DecisionCheckSpec items:
        outcomes = [evaluate_decision(reader, spec) for spec in specs]
```

### Snapshot compatibility and invalidation

Reuse is strictly bounded to one `SnapshotContext` on a single `RequestBatchReader` instance:

| Axis | Source | What triggers invalidation |
|---|---|---|
| `identity` | Live MCP `status` (`server.chain`, `server.vaults`, `server.write_vaults`, `server.identity_trust`) | Caller chain, readable/writable vault reach, or identity trust changes; `expected_chain` mismatch raises `PermissionError` |
| `scope` | Caller `ScopeSpec` (`vaults`, `kinds`, `repos`) | Narrowing or widening allowed vaults, kinds, or repositories (never widens beyond `identity.readable_vaults`) |
| `effective_date` | Caller ISO `YYYY-MM-DD` date | Changing the temporal evaluation / `as_of` date |
| `revision` | Live MCP `status` (`vault` counts + `repos[].indexed`), optional caller `revision` token, local `note_append`, and per-note `loc.checksum` | External `note_append` (detected on `status` probe), repo head change, caller `revision` update, local write, or observed checksum drift on the same `(vault, note)` |

Any change on any axis clears the request-local cache immediately (`cached_count == 0`).
Returned dicts are deep-copied so caller mutations cannot corrupt cached entries.

### Access boundaries and `missing_data` vs `negative`

- **Only visible, complete reads are cached.** Any failed read (`not_found`, `refused`,
  `ambiguous`), out-of-scope target, `truncated: true`, `cut: true`, or checksum mismatch
  is never cached.
- **Access boundaries are preserved.** A vault outside the caller's readable vaults returns
  `not_found` from Exograph and produces the exact same `missing_data` outcome (`confidence: "none"`,
  `reasons: ["missing_evidence"]`) as a nonexistent source note, without disclosing existence
  or leaking cached entries from another user. When `ScopeSpec.vaults` narrows visibility
  below the caller's readable vaults, `superseded_by` citations from out-of-scope vaults are
  also excluded.
- **`missing_data` is distinct from `negative`.**
  - `supported`: all required evidence is visible, resolved, active on `effective_date`, and
    neither superseded nor contradicted. Confidence derives from the weakest provenance
    (`#stated` -> `high`, `#inferred` or drifted anchor -> `medium`, `#hunch` / unstamped -> `low`).
  - `negative`: all required evidence is visible and affirmatively rules out the decision
    (`superseded`, `contradicted`, `expired`, `withdrawn`, or `not_yet_effective` on
    `effective_date`), with confidence derived from the visible evidence.
  - `missing_data`: at least one required decision/evidence reference is unavailable,
    inaccessible, truncated/cut, undated, or has an unresolved `src:` link (`confidence: "none"`).

## Verification and measured results

Measured with the portable Rust rewrite (`exograph 0.2.0`, built from commit `248b74f23`
with `cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph`) on isolated
synthetic `harbor-ops` roots where each decision cites 4 shared evidence references (2 shared
policy notes + 2 shared source logs, with mixed provenance, a contradicted rule, a missing
source, and a `team/alpha`-restricted policy note).

### 1. Fan-in workload (`1`, `10`, `100` decisions)

| Decisions (`N`) | Separate calls | Batch (`snapshot`) calls | Batch (`status`) calls | Separate payload bytes | Batch (`snapshot`) bytes | Batch (`status`) bytes | Semantic equivalence |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 6 | 6 (0.00%) | 7 (+16.67%) | 10,948 | 10,948 (0.00%) | 11,625 (+6.18%) | exact match |
| 10 | 51 | 17 (-66.67%) | 27 (-47.06%) | 101,366 | 22,799 (-77.51%) | 29,589 (-70.81%) | exact match |
| 100 | 501 | 116 (-76.85%) | 216 (-56.89%) | 1,007,551 | 129,127 (-87.18%) | 197,227 (-80.43%) | exact match |

At `N = 100`, separate reads issue 500 `read` calls (100 decision notes + 390 visible shared
evidence reads + 10 missing-source reads). Both batch modes reduce `read` calls to 115
(`-77.0%`): 100 unique decision notes + **5 unique visible shared evidence notes** + 10
uncached missing-source reads (385 cache hits). Shared visible evidence reads stay bounded
at 5 as `N` scales 10x from 10 to 100.

### 2. Mid-batch correction (`N = 20`, live `note_append` after decision 10)

An independent `person:alice` session appends a `[supersedes]` observation (`@effective:2026-03-10`)
to `org/policies/shared-pool-policy.md` between decision 10 and decision 11 while both the
separate and `status`-verified batch sessions remain open on the same root:

- **Separate reads**: 101 calls, 220,169 payload bytes.
- **Batch (`status`-verified)**: 49 calls (`-51.49%`), 56,851 payload bytes (`-74.18%`),
  1 `revision` invalidation triggered on decision 11.
- **Semantic equivalence**: exact match on all 20 decisions (`D-001`..`D-010`: `supported/high`;
  `D-011`..`D-020`: `negative/high` with `evidence_superseded` and the new superseding
  `line_id`).
- **Temporal check**: re-evaluating `D-001` on `2026-02-15` (before `2026-03-10`) returns
  `supported`, then switching to `2026-03-15` invalidates on `effective_date` and returns
  `negative`.

### 3. Two distinct readers (`N = 10`, Alice in `team/alpha`, Bob in `team/beta`)

| Reader | Separate calls | Batch (`snapshot`) calls | Separate bytes | Batch (`snapshot`) bytes | `D-009` (`team/alpha`) | `D-008` (missing) | `D-005` (contradicted) | Equiv |
|---|---:|---:|---:|---:|---|---|---|---|
| `person:alice` | 51 | 17 (-66.67%) | 101,366 | 22,799 (-77.51%) | `supported` / `high` | `missing_data` / `none` | `negative` / `high` | exact match |
| `person:bob` | 51 | 17 (-66.67%) | 100,523 | 21,956 (-78.16%) | `missing_data` / `none` | `missing_data` / `none` | `negative` / `high` | exact match |

Bob runs immediately after Alice on the same root and receives zero `team/alpha` citations,
checksums, or cached payloads.

### 4. Invalidation matrix and no-global-cache check

All verified live against the portable binary:
- Two sequential `RequestBatchReader` instances on the same session share nothing (`from_cache=False` on the second reader).
- Live invalidation verified on `identity` (team membership revoked in `exograph.toml` on reconnect + cross-user switch + `expected_chain` fail-closed), `scope` (narrowing vaults to `("org",)`), `effective_date` (`2026-03-15` -> `2026-07-01` expiry), and `revision` (explicit caller revision token + live `note_append` mid-batch).

## Limitations

1. **No vault-wide content hash in `status`.** Exograph's `status` tool reports vault
   observation/note/defect/drift counts and repository commit SHAs, not a Merkle hash over
   all note bytes. Append-only `note_append` observation corrections increment `vault.lines`
   and are caught automatically in `verify_revision="status"` mode, and checksum mismatches
   observed across reads of the same note invalidate the cache; however, an out-of-band
   in-place file edit that preserves line counts (or a relation-only append) during an open
   batch will not be detected by `status` alone unless the caller supplies an updated
   `revision` token or starts a new batch.
2. **Per-check `status` overhead at tiny fan-in.** At `N = 1`, `verify_revision="status"`
   adds one extra `status` call (`7` calls vs `6` separate calls). Use `verify_revision="snapshot"`
   for single checks or caller-bounded immutable snapshots, and `verify_revision="status"`
   when checking multiple related decisions while external writers may append corrections.
3. **Stdio identity pinning.** A single local stdio `exograph serve` process fixes caller
   identity and team membership at process startup (`follow.rs` reloads `[[repo]]` only on
   stdio; hosted HTTP sessions re-check credentials and `exograph.toml` per request). Never
   share a `RequestBatchReader` across different users or sessions.
4. **MCP write-log `served` provenance.** Exograph records served locations per MCP session
   from real tool calls. Binding one `RequestBatchReader` to one MCP session preserves
   `served` provenance because any cached hit was already served to that same session on its
   initial miss; sharing cached reads across separate sessions would break `served` records
   and is intentionally disallowed.
5. **Uncached misses and partial reads.** Missing, inaccessible (`not_found`), `truncated`,
   and `cut` responses are deliberately never cached, so workloads dominated by missing or
   inaccessible references will not deduplicate those calls.
6. **Transport and billing scope.** Measurements cover local portable MCP stdio sessions on
   synthetic public fixtures (JSON-RPC tool call counts and UTF-8 argument/response payload
   bytes). Network latency, hosted HTTP/TLS overhead, and LLM token billing are not
   measured here.
