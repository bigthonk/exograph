# Bounding repeated evidence reads across many related decision checks

When an organization checks dozens or hundreds of decisions that all cite a small set of
common policies and source records, reading each shared reference again for every decision
multiplies MCP calls and payload bytes linearly (`O(N * K)`). This package provides an
importable, request-local batch reader (`RequestBatchReader`) and a benchmark against real
portable Exograph MCP sessions. On a stable session, each compatible snapshot requires
`O(U)` reads for `U` unique, visible, cacheable references. Missing or partial responses
and tokenless transports require fresh reads.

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
creates isolated temporary roots and isolated temporary `HOME`/XDG test homes for `sync`
and `serve` subprocesses, and removes them on exit.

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
    evaluate_batch,
)

with InstrumentedMcpSession("rattle/rust/target/release/exograph", root, ["--as", "person:alice"]) as session:
    # Option 1: evaluate a batch of DecisionCheckSpec items directly (preserves
    # compatible per-spec scopes across consecutive decisions):
    outcomes, stats = evaluate_batch(
        session,
        specs,
        scope=ScopeSpec(vaults=("org", "team/alpha")),
        effective_date="2026-03-15",
        verify_revision="status",  # or "snapshot" for a single immutable request snapshot
        expected_chain=["person:alice"],
    )

    # Option 2: direct reference reads within one request-local reader:
    with RequestBatchReader(
        session,
        scope=ScopeSpec(vaults=("org", "team/alpha")),
        effective_date="2026-03-15",
        verify_revision="snapshot",
        expected_chain=["person:alice"],
    ) as reader:
        first = reader.read_ref(EvidenceRef(vault="org", note="policies/shared-pool-policy.md"))
        second = reader.read_ref(EvidenceRef(vault="org", note="policies/shared-pool-policy.md"))
        assert first.visible and not first.from_cache
        assert second.visible and second.from_cache
```

Standalone `evaluate_decision(reader, spec)` restores the caller's scope, revision
and effective date on exit. Use `evaluate_batch()` when many decisions
share the same narrowed scope.
`RequestBatchReader` is strictly read-only; if your workflow writes via the underlying MCP
session (`session.call("note_append", ...)`), call `reader.invalidate(reason="revision")`
or use `verify_revision="status"`.

### Snapshot compatibility and invalidation

Reuse is strictly bounded to one `SnapshotContext` on a single `RequestBatchReader` instance:

| Axis | Source | What triggers invalidation |
|---|---|---|
| `identity` | Live MCP `status` (`server.chain`, `server.principal`, `server.vaults`, `server.write_vaults`, `server.identity_trust`) + transport `session_token` | Caller chain, principal, readable/writable vault reach, identity trust, or bound session token changes; `expected_chain` mismatch, cut/failed `status`, or transport swap during a call clears cache and blocks reads until `refresh_snapshot()` reauthenticates. Clients without a stable `session_token` (or process PID) bypass caching and verify `status` on every read |
| `scope` | Caller `ScopeSpec` (`vaults`, `kinds`, `repos`) | Narrowing or widening allowed vaults, kinds, or repositories (never widens beyond `identity.readable_vaults`) |
| `effective_date` | Caller ISO `YYYY-MM-DD` date | Changing the temporal evaluation / `as_of` date |
| `revision` | Live MCP `status` (`vault` counts + `repos[].indexed`), optional caller `revision` token, explicit `invalidate()`, and per-note `loc.checksum` | External `note_append` (detected on `status` probe), repo head change, caller `revision` update, explicit invalidation, or observed checksum drift on the same `(vault, note)` |

Calling `update_context()`, `refresh_snapshot()`, or `invalidate()` clears all cached
entries immediately (`cached_count == 0`) whenever an axis changes. External changes are
detected when observed via a `status` probe or a live read: if checksum drift is detected
during a live `read_ref()`, all prior entries are cleared, `status` is re-probed, and only
the newly validated response is stored (`cached_count == 1`). In `verify_revision="status"`
mode, standalone `read_ref()` calls probe `status` automatically before reusing cached
entries, even with `probe_status=False`. After reading a decision and its evidence,
`evaluate_decision()` checks `status` and the cache generation. It retries if the revision,
identity or checksum changed mid-decision. Per-spec `scope` can only narrow (never widen) the caller's
active scope and is restored on exit. Returned dicts are deep-copied and sanitized to strip
nested out-of-scope locations before caching and returning. A failed probe leaves caller
defaults unchanged and blocks reads until successful verification. If retries run out,
the reader raises `RuntimeError` for an unstable decision. A persistent superseder checksum
mismatch yields `missing_data` only after consecutive identical results on a stable snapshot.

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
- **Qualify paths in narrowed scopes.** If a narrowed scope permits one readable vault,
  the reader supplies it for an unqualified path. If it permits several but excludes others,
  pass an explicit `vault`. Otherwise the reader returns `unavailable` without asking the
  server to resolve the path across excluded vaults.
- **`missing_data` is distinct from `negative`.**
  - `supported`: all required evidence is visible, resolved, active on `effective_date`, and
    neither superseded nor contradicted. Confidence derives from the weakest provenance
    (`#stated` -> `high`, `#inferred` or drifted anchor -> `medium`, `#hunch` / unstamped -> `low`).
  - `negative`: all required evidence is visible and affirmatively rules out the decision
    (`superseded`, `contradicted`, `expired`, `withdrawn`, or `not_yet_effective` on
    `effective_date`), with confidence derived from the weakest provenance across the
    decision, evidence, and ruling (superseding or contradicting) observations.
  - `missing_data` covers unavailable, inaccessible or incomplete required references,
    undated decision, evidence or superseding observations, and unresolved sources on
    required or ruling observations (`confidence: "none"`). Only dated contradictions
    active on the requested date can rule against a decision. Undated contradictions
    are ignored.

## Verification and measured results

Measured with the portable Rust rewrite (`exograph 0.2.0`, built from `origin/main` commit
`248b74f23` with `cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph`;
identical call and payload byte counts verified on both debug and release builds) on
isolated synthetic `harbor-ops` roots. Each decision cites 4 evidence references drawn from
a small shared pool: by default 2 shared policy notes and 2 shared source logs, with mixed
workloads (`N >= 10`) substituting a missing source log on slot 8 (`D-008`, etc.) and a
`team/alpha`-restricted policy note on slot 9 (`D-009`, etc., yielding 3 policy notes and
1 source log), plus mixed provenance (`#stated`, `#inferred`, `#hunch`) and a contradicted
rule on slot 5 (`D-005`, etc.).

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
- **Batch (`status`-verified)**: 51 calls (`-49.50%`), 58,677 payload bytes (`-73.35%`),
  1 `revision` invalidation triggered on decision 11 (including its automatic retry check).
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
   share a `RequestBatchReader` across different users or sessions. Tokenless clients
   confirm identity with consecutive status probes before a read and recheck it before
   returning the response. This catches observable identity changes. A transport that
   silently switches users and switches back between probes cannot be verified through
   `status` alone. Use a dedicated session with a stable token for such environments.
4. **MCP write-log `served` provenance.** Exograph records served locations per MCP session
   from real tool calls. Binding one `RequestBatchReader` to one MCP session preserves
   `served` provenance because any cached hit was already served to that same session on its
   initial miss; sharing cached reads across separate sessions would break `served` records
   and is intentionally disallowed.
5. **Uncached misses and partial reads.** Missing, inaccessible (`not_found`), `truncated`,
   and `cut` responses are deliberately never cached, so workloads dominated by missing or
   inaccessible references will not deduplicate those calls.
6. **Canonical note paths and same-note contradictions.** `EvidenceRef(kind="note")`
   intentionally accepts canonical vault-relative `.md` paths rather than free-form note
   titles so cache keys stay unambiguous across vaults. `evaluate_decision()` inspects
   server-resolved `superseded_by` (which includes cross-note `[supersedes]`) and same-note
   `[contradiction]` lines targeting the note and `line_id`; discovering cross-note
   `[contradiction]` lines would require an additional `links(kind=["relation"])` query per
   note and is outside `read`-only batching.
7. **Transport and billing scope.** Measurements cover local portable MCP stdio sessions on
   synthetic public fixtures: tool call counts plus normalized payload bytes (compact UTF-8
   JSON of `tools/call` arguments plus UTF-8 bytes of returned `content[0]["text"]`,
   excluding JSON-RPC framing and whitespace). Network latency, hosted HTTP/TLS overhead,
   and LLM token billing are not measured here.
