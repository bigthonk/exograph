# Verify executor-to-receiving project mappings

When an executor trial cites project aliases (`Quill`, `Atlas`, `Loft`), a
receiving register may use different project names (`River`, `Peak`, `Delta`
or `Elm`, `Pine`, `Ash`). Similar project names or matching measurements
cannot prove whether `Quill` corresponds to `Peak`, `Ash`, or an unrelated
register that happens to share the name `Quill`.

This standalone read-only verifier checks an explicitly approved mapping
between scoped project identifiers (`principal`, `vault`, `project`) against
both the proposed handoff and current visible Exograph registration records.
It reports mapping evidence separately from access rights and execution
permission, and never writes notes or creates grants. See
[eval/README.md](eval/README.md) for the colocated evaluation question and
before-and-after rationale.

## Replay the synthetic scenarios

Run from the repository root on Linux with Python 3.10+ and the portable
`exograph` binary (either on `PATH`, built at
`rattle/rust/target/debug/exograph`, or passed via `EXOGRAPH`). Each run uses
only public synthetic fixtures in an isolated UTC temporary home (including
all child `exograph` processes).

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
python3 -I -B examples/executor-mapping/replay.py --binary "$EXOGRAPH"
python3 -B -Werror -m unittest discover -s examples/executor-mapping -v
```

`replay.py` builds one disposable Exograph root with two differently named
receiving registers (`team/peak` and `team/ash`) alongside the executor
register (`team/executor`) and replays five checks:

| Scenario | Caller | Exit | Status | What it shows |
| --- | --- | ---: | --- | --- |
| Peak register (`Quill -> Peak`) | `person:carol` | 0 | `verified` | All three aliases (`a1`, `b1`, `c1`) and destination `Peak` verified with citations. |
| Ash register (`Quill -> Ash`) | `person:carol` | 0 | `verified` | All three aliases and destination `Ash` verified independently of Peak. |
| Exchanged destination (`Peak -> Delta`) | `person:carol` | 1 | `rejected` | `destination_mismatch` rejected even though all three aliases are valid. |
| Restricted reader on Ash | `person:alex` | 2 | `unknown` | Missing access yields `incomplete` coverage without disclosing `team/ash`, `Ash`, `Elm`, `Pine`, or Ash request metadata. |
| Revoked `a1` mapping (`Quill -> Peak`) | `person:carol` | 1 | `rejected` | `a1` is rejected (`revoked`) while `supported_aliases` reports `["b1", "c1"]`. |

## Use it from the existing workflow

1. Follow the [memory workflow](../memory-workflow/WORKFLOW.md) to confirm
   your Exograph root, caller chain, readable vaults and current lines. Keep
   inputs and reports inside the audience authorized for the inspected vaults.
2. Keep existing registration records in the
   [exploration register convention](../exploration/README.md#collect-from-one-vault):
   - `<vault>/exploration/history.md` starts with `# history` and a single
     `- [scope] <P1> <P2> ... #stated (YYYY-MM-DD)` entry naming the register's
     exact project set. The receiving register also holds the scheduled
     `- [request] {...} #stated (YYYY-MM-DD)` entry cited by the handoff, with
     a unique request ID across the register's history.
   - Each project note `<vault>/exploration/<Project>.md` starts with
     `# <Project>`, a single `- [project] <Project> #stated (YYYY-MM-DD)`
     marker, and its `[finding]` observations. Every physical entry in a
     register note must appear in detailed `read` lines, and unsuperseded
     register lines must have open-ended `valid == {"from": date}`.
3. Have a human issuer record all alias approvals for one `mapping_id` in a
   single readable approval note via `note_append` with `category: "approval"`,
   `provenance: "stated"`, explicit UTC `date`, full-day `@effective[from,to)`
   (`from` inclusive, `to` exclusive), and a resolved `src:[[...]]` source
   note in the same vault. Each approval commits to `mapping_id`, the
   canonical SHA-256 `spec` digest of the complete mapping specification
   (`mapping_id`, `issuer`, `allowed_operation`, `valid_from`, `valid_to`,
   `destination`, and all alias endpoint pairs), both scoped project
   identifiers, the allowed operation, and the cited source's `sha256:...`
   digest:

   ```text
   Map mapping map-peak-v1 spec sha256:<64hex> alias a1 from city:team/executor:Quill to city:team/peak:Peak for trial_closure citing sha256:<64hex>
   Map mapping map-peak-v1 spec sha256:<64hex> alias b1 from city:team/executor:Atlas to city:team/peak:River for trial_closure citing sha256:<64hex>
   ```

   All visible approvals for a mapping must reside in one approval note and
   checksum, commit to the same `spec` digest, and have no other active
   (non-superseded, currently effective on the verification date) approval with
   the same `mapping_id` in that vault. Expired or future-dated historical
   approvals with the same `mapping_id` do not conflict with an active record.
   An AI agent acting with `--for` cannot author a mapping approval. Record
   approvals and run verification with UTC calendar dates (strictly no future
   `written` or observation dates relative to UTC today). To revoke a mapping,
   append a `supersedes` observation in the same vault pointing at the approval
   line ID (`[[<Title>#^<line_id>]]`).
4. Prepare `handoff.json` with scoped project identifiers and exact line
   references (`vault/path.md#^line_id`) for the scheduled request and cited
   findings, and prepare `mapping.json` with each approval entry's note
   `checksum`, `line_id`, and cited source `source_id` digest. Then run
   `verify.py` with your own `--root`, `--binary`, `--as` and optional
   `--for` flags:

   ```sh
   python3 -I -B examples/executor-mapping/verify.py \
     --binary "$EXOGRAPH" \
     --root "$ROOT" \
     --as person:carol \
     --handoff handoff.json \
     --mapping mapping.json
   ```

   For a delegated read-only check, pass `--as agent:reviewer --for person:carol`.

## Input shapes

Both JSON files are bounded to 64 KiB, require UTF-8 with unique keys and no
non-finite numbers, and use `version: 1`. Every alias in `--mapping` must
correspond to `--handoff`; unreferenced mapping entries do not pass unchecked.

- **Handoff (`--handoff`)**: `version`, `operation`, `request_id`, `test_id`,
  `executor` (`principal`, `vault`, `projects`), `receiving` (`principal`,
  `vault`, `projects`, `request_ref`, `destination`), and `aliases` (each
  with `alias`, scoped `executor_project`, `executor_finding_ref`, scoped
  `receiving_project`, `receiving_finding_ref`).
- **Mapping (`--mapping`)**: `version`, `mapping_id`, `issuer` (`person:...`),
  `allowed_operation`, `valid_from`, `valid_to` (ISO `YYYY-MM-DD`, `from < to`),
  `destination` (`alias`, scoped `executor_project`, scoped `receiving_project`),
  and `aliases` (each with `alias`, scoped `executor_project`, scoped
  `receiving_project`, and `evidence`: `vault`, `note`, `line_id`, `checksum`,
  `source_id`).

Each scoped project identifier is `{"principal": ..., "vault": ..., "project": ...}`.

## Output and exit codes

The JSON report always separates three top-level sections:

- `mapping_evidence`: per-alias verification status, `supported_aliases`,
  `rejected_aliases`, `unknown_aliases`, `destination`, visible citations, and
  verified register summaries. On `destination_mismatch`, the mapping's
  unverified target is labeled `claimed_receiving_project` and any verified
  Exograph approval target is reported separately as
  `evidenced_receiving_project`. A supported alias carries `is_destination`
  only when the complete `spec` digest was checked. `request_id` is printed
  only when the receiving register is `verified`, which means its scheduled
  `[request]` entry holds exactly this id and test id. `test_id` and
  `proposed_operation` are printed only when both registers are `verified`.
  Ids from the handoff that no record confirms are never repeated.
- `access_rights`: the caller's read-only session visibility from `status`
  (`principal`, `caller_chain`, `identity_trust`, `readable_vaults`,
  `writable_vaults`) with `"grants_access": false`.
- `execution_permission`: always `"authorized": false` and
  `"grant_created": false`. `"allowed_operation"` is populated only when
  `status` is `"verified"` and is `null` otherwise.

| Status | Coverage | Exit | Meaning |
| --- | --- | ---: | --- |
| `verified` | `complete` | 0 | Both endpoints, register records, destination, active interval, issuer, operation, complete mapping `spec` digest, single approval record, and cited evidence (including complete source digest verification) checked out across two identical read passes. |
| `rejected` | `complete` | 1 | A definitive negative result on visible records: `ambiguous_alias` (many-to-one, one-to-many, or duplicate), `expired`, `not_yet_valid`, `interval_mismatch`, `revoked`, `destination_mismatch`, `operation_mismatch`, `issuer_mismatch`, `endpoint_mismatch`, `unmapped_alias`, `checksum_mismatch`, `source_mismatch`, `evidence_mismatch`, or `register_mismatch`. |
| `unknown` | `incomplete` | 2 | Missing (including absent `[scope]` or `[project]` markers, and a cited finding that a verified register does not hold, which is reported before any rejection of the same alias such as `operation_mismatch`, `endpoint_mismatch`, `unmapped_alias` or `ambiguous_alias`), inaccessible, disputed (`contradicts`, always taking precedence over rejections such as `supersedes`, checksum drift, operation mismatch, or endpoint mismatch on visible aliases), truncated, cut, skipped, inconsistent, unstable, or invalid input/session data. Never treated as a negative result and never passes. |

Visibility requires BOTH `principal == status.server.principal` AND
`vault in status.server.vaults`. Effective visibility is computed per joined
handoff/mapping alias BEFORE conflict grouping and full-request comparisons.
When any endpoint or evidence entry is outside the caller's visible scope, the
verifier does not probe that vault, excludes inaccessible rows from conflict
grouping, full-request set checks, and complete `spec` digest comparisons
(while still enforcing per-alias request membership and shared `spec` digest
consistency on every visible row), omits unverified mapping/request metadata,
and emits only `{"alias": "...", "status": "unknown", "reason": "unavailable"}`.

Only the complete `spec` digest commits the approvals to a destination. When
it cannot be checked because a row is outside the caller's view, no
destination is reported as `supported`: `destination` is
`{"status": "unknown", "reason": "unavailable"}`, the same answer as for a
destination the caller cannot see, and no alias carries `is_destination`.
Visible pairs are still reported as `supported` on their own approvals, and a
definite negative on visible input (for example two submitted destinations
that disagree, or a rejected destination alias) is still reported as
`rejected`.

## Limitations

- **No grant or execution authority.** Passing verification establishes only
  cited project-name mapping evidence in this reader's view. Obtain vault
  access, sharing grants, and execution authorization separately.
- **Local identity trust.** Local `exograph serve` trusts `--as` and `--for`
  flags. Run only against a trusted local root and binary.
- **Single-root scope and intra-vault links.** Both registers must live under
  the connected Exograph root's `principal`. Supersession (`[supersedes]`),
  disputes (`[contradiction]`), and conflicting `mapping_id` searches operate
  within the approval vault; a revocation or conflicting note written in a
  different vault, or a deleted note with no trace, cannot be detected.
- **UTC dates.** Exograph `note_append` stamps `written` using the server's
  local calendar date, while this verifier enforces strict `<= today` against
  UTC today with no grace window. Run the server in UTC (or wait for UTC
  rollover) when writing and verifying approvals on the same day.
- **No cross-call atomic snapshot.** The verifier runs two complete read passes
  and compares the entire `status` response (including `server`, `vault`
  counts/defects/skipped, `repos`, and `totals`), every inspected note's
  checksum, detailed observation metadata (`lines`), top-level `superseded`
  summary, and relation edge list, every verified source checksum, and the
  reconciled mapping-ID vault search result. Any change, truncation, `cut`
  flag, inconsistent top-level `superseded` summary, inconsistent `by`
  attribution, missing/unknown relation name, out-of-traversal relation edge,
  or missing/stale relation locator fails closed as `unknown`. Still recheck
  immediately before acting.
- **Server answers are checked against each other, not proved complete.**
  Every `search` hit and `links` edge that comes back is held against the
  notes that were read. What the server leaves out is not found: an active
  approval for the same `mapping_id` that `search` does not return, or a
  `contradicts` relation that `links` does not return while `read` still
  shows its pointer. For a search hit outside the pinned approvals, the
  validity interval is taken from the hit's metadata and not compared with
  the `@effective` text of the line. Register entries that the mapping does
  not use (`[receipt]`, `[closed]`, `[premise]`, `[endorsed]`,
  `[supersedes]`) get metadata, date and validity checks, not the full body
  validation of the exploration collector. A cited finding is looked up only
  in a register that verified; in a register that is itself rejected the
  answer stays `rejected`.
- **No transitive or inferred mappings.** Every alias must be explicitly
  approved in one-to-one correspondence under one `spec` digest and approval
  note. The verifier checks exact canonical wording and digests, not free-form
  source prose.
- **Unverified conditions.** Hosted multi-writer servers, concurrent remote
  syncs, live external executors, and cross-organisation federation are outside
  the scope of this local verifier.
