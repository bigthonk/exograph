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

On `main`, the existing single-vault collector (`examples/exploration/collect.py`)
verifies one register at a time (`--vault <vault> --project ...`), and the
handoff reader (`eval/exploration_handoff/reader.py`) compares execution
protocols without project-identity mappings. Running `examples/exploration/collect.py`
independently on two differently named registers (`River`/`Peak`/`Delta` and
`Elm`/`Pine`/`Ash`, as in `bigthonk/factory#354`) returns `coverage: "complete"`
for both registers while providing no mechanism to verify whether `Quill`
corresponds to `Peak` or `Ash`, reject an exchanged destination, detect a
revoked alias mapping, or check scoped project mappings across access
boundaries. That gap is the motivating problem stated in issue #1380.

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
- **Cross-mapping hybrid with same `mapping_id`**: rejected
  (`evidence_mismatch`, exit 1) via the canonical `spec` digest, single
  approval-record requirement, and same-vault active-approval search.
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
