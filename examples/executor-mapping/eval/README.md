# Evaluation question — executor-to-receiving project mapping

## Scope note (CONTRIBUTING.md evaluation rule)

GitHub issue `bigthonk/exograph#1380` explicitly scopes this work to a
standalone read-only verifier under `examples/executor-mapping/` with no edits
to root `eval/`, shared schemas, installers, or unrelated directories. Per the
standalone example convention used in `examples/exploration_portfolio/eval/`
and `examples/claim-audit/eval/`, this colocated evaluation note records
the question, the pre-change baseline behavior on `main`, and the measured
post-change results.

## Question

> When executor aliases (`Quill`, `Atlas`, `Loft`) are handed off across
> differently named receiving registers (`Peak` vs `Ash`), which aliases and
> destination are backed by an active, unambiguous, human-approved mapping in
> the caller's visible Exograph records — without disclosing inaccessible
> project metadata or granting access/execution permission?

## Baseline on `main` (before this change)

On `main`, the existing exploration tools operate on one register at a time and
have no executor-to-receiving project-identity mapping verifier:

```sh
python3 -I examples/exploration/explore.py < examples/exploration/sample.json
python3 -B examples/exploration/collect.py --help
```

Measured baseline behavior on `main`:
- `examples/exploration/explore.py` emits single-register proposals referencing
  only the local register's project names (`Quill`, `Atlas`, `Loft`) with no
  cross-register mapping or destination verification.
- `examples/exploration/collect.py` accepts a single `--vault` and `--project`
  list with no `--mapping`, `--handoff`, issuer, validity-interval, or
  destination-correspondence options.
- `eval/exploration_handoff/reader.py` compares execution protocols without
  project-identity mappings.

None of the existing tools can establish whether executor alias `Quill` maps to
receiving project `Peak` or `Ash` (the two-register gap noted in
`bigthonk/factory#354` and `bigthonk/exograph#1380`), reject an exchanged
destination, detect a revoked alias mapping, or check scoped project mappings
across access boundaries.

## Measured results after this change

Run the deterministic, offline synthetic evaluation from the repository root
with the portable Exograph binary (no model calls, no private data, isolated
UTC temporary homes):

```sh
python3 -I -B examples/executor-mapping/replay.py --binary "$EXOGRAPH"
python3 -B -Werror -m unittest discover -s examples/executor-mapping -v
```

Measured outcomes with Exograph 0.2.0:

- **Two differently named registers (`Peak` and `Ash`)**: both verify
  independently (`verified`, exit 0) with exact per-alias citations,
  `"grants_access": false`, and `"authorized": false`, and return identical
  reports after deleting and rebuilding the Exograph index.
- **Same-name / matching-measurement control (`team/twin`)**: rejected
  (`endpoint_mismatch`, `destination_mismatch`, exit 1) despite identical
  project names and finding measurements.
- **Cross-mapping hybrid & active same-ID conflict**: combining approvals
  across two notes with the same `mapping_id` is rejected
  (`evidence_mismatch`, exit 1) via the canonical `spec` digest and single
  approval-record requirement; adding an independently valid active conflicting
  approval with the same `mapping_id` in another note rejects an otherwise
  valid single-note mapping solely via the same-vault active-approval search
  (while expired historical approvals with the same `mapping_id` do not
  conflict).
- **Exchanged destination (`Peak -> Delta` and `Peak -> Ash`)**: rejected
  (`destination_mismatch`, exit 1) while reporting `supported_aliases`
  separately.
- **Revoked mapping (`a1` superseded in `team/peak`)**: rejected (`revoked`,
  exit 1) while reporting `supported_aliases: ["b1", "c1"]` and
  `rejected_aliases: ["a1"]`.
- **Restricted reader (`person:alex` without `team/ash` access)**: returns
  `unknown` (`incomplete`, exit 2) with zero `read`/`links`/`search` calls to
  `team/ash` and zero inaccessible metadata (`team/ash`, `Ash`, `Elm`, `Pine`,
  or Ash request/mapping IDs) in stdout or stderr.
