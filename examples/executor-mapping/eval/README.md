# Evaluation question — executor-to-receiving project mapping

## Question

> When executor aliases (`Quill`, `Atlas`, `Loft`) are handed off across
> differently named receiving registers (`Peak` vs `Ash`), which aliases and
> destination are backed by an active, unambiguous, human-approved mapping in
> the caller's visible Exograph records — without disclosing inaccessible
> project metadata or granting access/execution permission?

## Before this change

The existing exploration collector (`examples/exploration/collect.py`) and
handoff reader (`eval/exploration_handoff/`) verify findings, receipts, and
closures within a single register, and the two-register exercise in
`bigthonk/factory#354` relied on a manual reviewer to establish whether
`Quill` corresponds to `Peak` or `Ash`. No read-only Exograph verifier
existed to:

1. Check an explicitly approved scoped-project mapping (`principal`, `vault`,
   `project`) against both the executor and receiving registration records
   (`exploration/history.md` and `exploration/<Project>.md`) and the proposed
   handoff;
2. Reject many-to-one/one-to-many aliases, expired intervals, revoked
   approvals, cross-mapping mixes, and exchanged destinations; or
3. Report per-alias support while preserving vault access boundaries and
   separating mapping evidence from access rights and execution permission.

## After this change

Run the deterministic, offline synthetic evaluation from the repository root
with the portable Exograph binary (no model calls, no private data, isolated
temporary homes):

```sh
python3 -I -B examples/executor-mapping/replay.py --binary "$EXOGRAPH"
python3 -B -Werror -m unittest discover -s examples/executor-mapping -v
```

Measured outcomes:

- **Two differently named registers (`Peak` and `Ash`)**: both verify
  independently (`verified`, exit 0) with exact per-alias citations,
  `"grants_access": false`, and `"authorized": false`, and return identical
  reports after deleting and rebuilding the Exograph index.
- **Same-name / matching-measurement control (`team/twin`)**: rejected
  (`endpoint_mismatch`, `destination_mismatch`, exit 1) despite identical
  project names and finding measurements.
- **Exchanged destination (`Peak -> Delta` and `Peak -> Ash`)**: rejected
  (`destination_mismatch`, exit 1) while reporting `supported_aliases`
  separately.
- **Revoked mapping (`a1` superseded in `team/peak`)**: rejected (`revoked`,
  exit 1) while accurately reporting `supported_aliases: ["b1", "c1"]` and
  `rejected_aliases: ["a1"]`.
- **Restricted reader (`person:alex` without `team/ash` access)**: returns
  `unknown` (`incomplete`, exit 2) with zero `read`/`links`/`search` calls to
  `team/ash` and zero inaccessible metadata (`team/ash`, `Ash`, `Elm`, `Pine`,
  or Ash request/mapping IDs) in stdout or stderr.
