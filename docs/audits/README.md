# Audits

This folder holds the Rust release audit of Exograph: the specification it follows, the
findings of each run, and what is needed to run it again.

The audit answers one question for an owner who does not read Rust: which defects that
the compiler and the default lints cannot see are in the code that will be released?
A green `cargo fmt` and `cargo clippy` do not answer it. The specification says why.

Commit ids in these files (the audited commits, the fixes, `git log` commands) name
commits of the private history the project was developed in. The public repository
starts from one fresh commit of the tree, so those ids are not in it; each file says
what was found and fixed without them.

## Layout

| Path | What it is |
|---|---|
| `rust-audit-spec.md` | The specification, saved as it was given. Four tiers: P0 blocks the release, P1 to P3 follow. It also holds the eight rules every pass follows. |
| `YYYY-MM-pN-findings.md` | The findings of one run of one tier, for example `2026-12-p0-findings.md`. One file per tier per run. A later run of the same tier gets a new file; the old one stays. |
| `YYYY-MM-pN-evidence/` | What that run's findings rest on: the tool versions, the raw counts, and one table per check with every hit classified. |
| `YYYY-MM-pN-fixes.md` | What the fixes of that run closed, how each fix was checked, and what stays open, for example `2026-12-p0-fixes.md`. The owner's decisions behind them are in `../decisions/`. |
| `run-p0.sh` | The mechanical checks of tier P0. It runs the commands and writes raw output and counts; it decides nothing. |
| `run-p1.sh` | The same for tier P1. |
| `tools/` | Small helpers the scripts use: `clippy_hits.py` (clippy's JSON to one line per hit), `src_grep.py` (search the tracked sources, tagging each hit as product code or test code), and for P1 `async_context.py` (the function each hit is in, and whether it runs on the async runtime) and `serde_items.py` (each type that derives `Deserialize`, and whether it refuses unknown fields). |
| `reproducers/YYYY-MM-pN/` | Reproducers that cannot be a Rust test: shell scripts that kill a process, run a second process beside the server, or scan git history. |
| `../../tests/audit_pN_*.rs` | Reproducers and hostile-input tests that are Rust tests. Cargo requires them to live in `tests/`. |
| `proposed/` | Lint settings the audit proposes. They are **not applied**: nothing in `Cargo.toml` or at the repository root refers to them. |

## Tier P1

Tier P1 (correctness under load and over time: rows 1.1 to 1.13 of the specification)
follows the same layout. Its files, as they are added:

- `2026-12-p1-findings.md`, the findings, and `2026-12-p1-evidence/`, the classified
  hits, counts and tool versions they rest on;
- `reproducers/2026-12-p1/`, the reproducers that cannot be a Rust test, and
  `../../tests/audit_p1_*.rs`, those that can;
- `harness/`, separate Cargo packages for the work that needs code of its own, such as
  fuzz targets and property tests (rows 1.9 and 1.10). Each has its own `[workspace]`
  table and lock file and depends on the crate by path, so the product's `Cargo.toml`
  and `Cargo.lock` do not change;
- `run-p1.sh`, the mechanical commands of the P1 rows. It needs `CARGO_TARGET_DIR` set
  outside the repository, runs cargo offline, and additionally uses `cargo-mutants`,
  `cargo-nextest`, `cargo-fuzz` and a nightly toolchain:

```sh
cargo install --locked cargo-mutants cargo-nextest cargo-fuzz
rustup toolchain install nightly --profile minimal
CARGO_TARGET_DIR=/path/outside/the/repository/target \
  docs/audits/run-p1.sh /path/outside/the/repository/p1-out
```

Besides `versions.txt`, `counts.tsv` and one raw file per command, it writes a
`README.txt` that names each file. Rows 1.6, 1.9 and 1.10 have no mechanical command in
the specification; for them the script only records whether the pieces they need exist.

## What counts as a finding

The specification's rules 4 and 5, as they are applied here:

- A **finding** has a reproducer that was run on a named commit: a failing test, a
  script, or an exact command. It shows the defect through a surface that an attacker
  or a file actually reaches (a tool call, a file in a vault, a repository's content,
  filesystem state), not by calling an internal function directly.
- A finding stays a finding only if a fresh reviewer, who sees the claim and the
  reproducer and nothing else, fails to refute it.
- Anything believed but not reproduced is a **hypothesis**. Hypotheses are listed
  separately and are not counted as findings.
- Every hit of a check's commands is classified as one of three things: an
  **input-reachable defect**, an **internal invariant** (it cannot be reached with a bad
  value, and the table names the code that guarantees that), or **not applicable**.
- Each run records its denominators: hits classified, findings raised, reproduced,
  refuted.

## The reproducer tests

Each file `tests/audit_pN_<tag>.rs` belongs to one check. Inside it:

- An ordinary `#[test]` is a hostile case the code handles correctly. It passes, and it
  runs with the normal suite.
- A test marked `#[ignore = "audit P0 finding <id>: ..."]` asserts the correct behaviour
  and therefore **fails** on the audited commit. It is the reproducer of that finding.
  It is ignored so that `cargo test` stays green until the finding is fixed. When the
  fix lands, the `#[ignore]` line is removed and the test must pass.
- A test marked `#[ignore = "audit P0 evidence, slow: ..."]` passes but takes too long
  for the normal suite.

Run the reproducers of one check:

```sh
cargo test --locked --test audit_p0_<tag> -- --ignored
```

A script under `reproducers/` takes the path of the binary as its first argument, works
in a temporary directory, exits 1 when the defect reproduces and 0 when it does not.

## Running a tier again

```sh
# From the repository root, on the commit to audit. The output directory must be
# outside the repository: the history scans can print secrets.
docs/audits/run-p0.sh /path/outside/the/repository/p0-out
```

The script needs `cargo` with clippy, `git` and `python3`. It uses four more tools when
they are installed and reports `MISSING` otherwise:

```sh
cargo install --locked cargo-deny cargo-audit
brew install gitleaks trufflehog      # or the releases of those two projects
```

It writes `versions.txt` (the commit and every tool version), `counts.tsv` (one raw
count per command) and one raw output file per command. To see what changed since an
earlier run, compare `counts.tsv` with the one in that run's evidence folder.

The script only gathers. A run of the tier then goes check by check: classify every
hit, write a reproducer for every defect, have each finding challenged by a reviewer
who has not seen the reasoning, and write the findings file. Fixes are a separate step,
decided by the owner, and each fix is validated as rule 8 of the specification says:
the reproducer passes, the whole suite passes, and the recorded answers are unchanged
or each change is explained.

## What the audit does not change

A pass adds files under `docs/audits/` and `tests/audit_*.rs`. It does not change
product code, the lint settings, or the dependency list.
