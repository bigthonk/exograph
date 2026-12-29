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
permission, and never writes notes or creates grants.

## Replay the synthetic scenarios

Run from the repository root on Linux with Python 3.10+ and the portable
`exograph` binary (either on `PATH`, built at
`rattle/rust/target/debug/exograph`, or passed via `EXOGRAPH`). Each run uses
only public synthetic fixtures in an isolated temporary home.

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
| Restricted reader on Ash | `person:alex` | 2 | `unknown` | Missing access yields `incomplete` coverage without disclosing `team/ash`, `Ash`, `Elm`, or `Pine`. |
| Revoked `a1` mapping (`Quill -> Peak`) | `person:carol` | 1 | `rejected` | `a1` is rejected (`revoked`) while `supported_aliases` reports `["b1", "c1"]`. |

## Use it from the existing workflow

1. Follow the [memory workflow](../memory-workflow/WORKFLOW.md) to confirm
   your Exograph root, caller chain, readable vaults and current lines. Keep
   inputs and reports inside the audience authorized for the inspected vaults.
2. Keep existing registration records in the
   [exploration register convention](../exploration/README.md#collect-from-one-vault):
   - `<vault>/exploration/history.md` starts with `# history` and a
     `- [scope] <P1> <P2> ... #stated (YYYY-MM-DD)` entry naming the register's
     exact project set. The receiving register also holds the scheduled
     `- [request] {...} #stated (YYYY-MM-DD)` entry cited by the handoff.
   - Each project note `<vault>/exploration/<Project>.md` starts with
     `# <Project>`, a `- [project] <Project> #stated (YYYY-MM-DD)` marker, and
     its `[finding]` observations.
3. Have a human issuer record one `note_append` observation per alias in a
   readable vault with `category: "approval"`, `provenance: "stated"`,
   explicit UTC `date`, full-day `@effective[from,to)` (`from` inclusive, `to`
   exclusive), and a resolved `src:[[...]]` source note in the same vault.
   Use the exact canonical statement format:

   ```text
   Map alias a1 from city:team/executor:Quill to city:team/peak:Peak for trial_closure as destination
   Map alias b1 from city:team/executor:Atlas to city:team/peak:River for trial_closure
   ```

   Omit `as destination` on non-destination aliases. An AI agent acting with
   `--for` cannot author a mapping approval. To revoke a mapping, append a
   `supersedes` observation in the same vault pointing at the approval line ID
   (`[[<Title>#^<line_id>]]`).
4. Pin the proposed handoff (`handoff.json`) and approved mapping
   (`mapping.json`) with exact note checksums, line IDs, and source checksums,
   then run `verify.py` with your own `--root`, `--binary`, `--as` and
   optional `--for` flags:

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
non-finite numbers, and use `version: 1`.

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
  verified register summaries.
- `access_rights`: the caller's read-only session visibility from `status`
  (`principal`, `caller_chain`, `identity_trust`, `readable_vaults`,
  `writable_vaults`) with `"grants_access": false`.
- `execution_permission`: always `"authorized": false` and
  `"grant_created": false`.

| Status | Coverage | Exit | Meaning |
| --- | --- | ---: | --- |
| `verified` | `complete` | 0 | Both endpoints, register records, destination, active interval, issuer, operation and cited evidence checked out across two identical read passes. |
| `rejected` | `complete` | 1 | A definitive negative result on visible records: `ambiguous_alias` (many-to-one, one-to-many, or duplicate), `expired`, `not_yet_valid`, `interval_mismatch`, `revoked`, `destination_mismatch`, `operation_mismatch`, `issuer_mismatch`, `endpoint_mismatch`, `unmapped_alias`, `checksum_mismatch`, `source_mismatch`, `evidence_mismatch`, or `register_mismatch`. |
| `unknown` | `incomplete` | 2 | Missing, inaccessible, disputed (`contradicts`), truncated, cut, skipped, unstable, or invalid input/session data. Never treated as a negative result and never passes. |

When an endpoint or evidence vault is outside the caller's `readable_vaults`,
the verifier does not probe that vault and emits only
`{"alias": "...", "status": "unknown", "reason": "unavailable"}` without
echoing inaccessible vaults, project names, note paths, checksums, or refs.

## Limitations

- **No grant or execution authority.** Passing verification establishes only
  cited project-name mapping evidence in this reader's view. Obtain vault
  access, sharing grants, and execution authorization separately.
- **Local identity trust.** Local `exograph serve` trusts `--as` and `--for`
  flags. Run only against a trusted local root and binary.
- **Single-root scope and intra-vault links.** Both registers must live under
  the connected Exograph root's `principal`. Supersession (`[supersedes]`) and
  disputes (`[contradiction]`) are discovered via Exograph `links` in the same
  vault as the cited observation; a revocation written in another vault or a
  deleted note with no trace cannot be detected.
- **No cross-call atomic snapshot.** The verifier runs two complete read passes
  and fails closed (`unknown`) if any status, note checksum, source checksum, or
  relation edge changes between them, or if any reply is truncated, cut, or
  reports skipped files. Still recheck immediately before acting.
- **No transitive or inferred mappings.** Every alias must be explicitly
  approved in one-to-one correspondence. The verifier checks exact canonical
  wording and checksums, not free-form source prose.
- **Unverified conditions.** Hosted multi-writer servers, concurrent remote
  syncs, live external executors, and cross-organisation federation are outside
  the scope of this local verifier.
