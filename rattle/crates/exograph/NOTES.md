# exograph

The program: `exo_cli`'s command line with `exo_tools` plugged into its seam.
`cargo run -p exograph -- serve --root <dir> --as person:<name>` is a complete MCP
server over stdio; `serve --http`, `call`, `status`, `init`, `credential ...` are
`exo_cli`'s, unchanged.

## What is wired to what

`src/main.rs` is the whole crate: `exo_cli::run_process(exo_tools::Source::new())`.
`Source` is an `exo_cli::ToolSource`; it opens one `exo_tools::Tools` per session and
answers `sync` through the seam's `ToolSource::sync` (`exo_cli/src/tools.rs`), which
`exo_cli`'s `Command::Sync` arm calls after opening the root. The report is printed as
the reference prints it (sorted keys, indented; exit 0 when `ok`, else 1). Checked
against the reference binary for a missing root, a directory without `exograph.toml`,
an unknown `--repo`, an unfetched repository, a bad flag and a real run: standard
output, standard error and exit code are the same (`gaps_work/harness/cli_sync.sh`).

## The binaries

This crate builds the one binary named `exograph` (the complete program). `exo_cli`'s
own skeleton (no tools; `status` only) is now the binary `exograph-skeleton`, kept
because `exo_cli/tests/reference.rs` compares it with the reference; no two targets of
the workspace share a name, and cargo gives no output-collision warning. Bazel:
`//crates/exograph:exograph` and `//crates/exo_cli:exograph_skeleton`.

## Deliberate differences

- **`sync` does not fetch.** Rattle starts no process and this workspace has no git
  transport. `sync` indexes each mirror as it is on disk; with fetching asked for
  (the default) it says so on standard error and goes on, so that `exograph sync`
  after a `git fetch` in the mirrors does what a user expects. A repository without a
  mirror is reported as the reference reports it under `--no-fetch`. So this binary
  cannot build a fresh evaluation root: `eval/setup_root.py --binary <this binary>`
  needs `--mirrors` with a root that the reference binary built (`docs/EVAL.md`,
  "How to run"). Issue #7 tracks clone and fetch.

## Not done

- No background indexer: `serve` is always a `reader`. Run `sync` to index.
- `BUILD.bazel` was written by analogy with the sibling crates and has not been built
  with Bazel.

## Tests

`cargo test -p exograph`: that `exo_tools::Source` satisfies the seam's trait. The
seam itself is tested in `exo_cli` (`sync_goes_through_the_seam`), `sync` in
`exo_tools`.

## Standard library

`std::process::ExitCode`: in Rattle's library.
