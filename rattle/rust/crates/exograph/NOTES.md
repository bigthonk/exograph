# exograph

The program: `exo_cli`'s command line with `exo_tools` plugged into its seam.
`cargo run -p exograph -- serve --root <dir> --as person:<name>` is a complete MCP
server over stdio; `serve --http`, `call`, `status`, `init`, `credential ...` are
`exo_cli`'s, unchanged.

## What is wired to what

The whole crate is a `main`: `exo_cli::run_process(exo_tools::Source::new())`, and for
cargo the same with the platform's seams filled in (below).
`Source` is an `exo_cli::ToolSource`; it opens one `exo_tools::Tools` per session and
answers `sync` through the seam's `ToolSource::sync` (`exo_cli/src/tools.rs`), which
`exo_cli`'s `Command::Sync` arm calls after opening the root. The report is printed as
the reference prints it (sorted keys, indented; exit 0 when `ok`, else 1). Checked
against the reference binary for a missing root, a directory without `exograph.toml`,
an unknown `--repo`, an unfetched repository, a bad flag and a real run: standard
output, standard error and exit code are the same (`gaps_work/harness/cli_sync.sh`).

## The two mains

| | Built by | `Runner` | `Shutdown` | git in hosted vaults |
|---|---|---|---|---|
| `src/main.rs` | Rattle (`BUILD.bazel`) | `NoRunner` | `NoSignals` | none: not committed |
| `cargo/main.rs` | cargo: the product | `exo_platform::Programs` | `exo_platform::StopSignals` | `exo_platform::vault_git` |

Rattle's std can start no process, and has a `Signals` that Rust's std lacks, so no one
file can do both. `exo_platform` (`rattle/rust/platform/`, cargo only) holds the parts
that need more than the dialect, and the second `main` is all that names it. With it
`init` registers Claude Code and Codex with their own commands, and SIGTERM and SIGINT
stop an HTTP server as they stop the reference's: `SIGTERM: stopping`, no new requests,
up to 35 seconds for the calls in flight, exit code 0. What still differs in that stop is
difference 13 of `../exo_cli/NOTES.md`. cargo compiles `src/main.rs` as
the test target `rattle_main`, so a change that breaks it fails `cargo test` too.

## The binaries

This crate builds the one binary named `exograph` (the complete program). `exo_cli`'s
own skeleton (no tools; `status` only) is now the binary `exograph-skeleton`, kept
because `exo_cli/tests/reference.rs` compares it with what the reference did; no two targets of
the workspace share a name, and cargo gives no output-collision warning. Bazel:
`//rust/crates/exograph:exograph` and `//rust/crates/exo_cli/skeleton:exograph_skeleton`.

## Deliberate differences

- **`sync` fetches over https and http only.** Rattle starts no process, so git is
  not run: `sync` clones a missing mirror and fetches the others in process
  (`exo_fetch` over `exo_smart` and `exo_tls`, servers checked against the system
  trust store), leaving the refs and objects `git clone --bare` and `git fetch --prune`
  leave. A repository at another URL (a local path, ssh) is indexed as its mirror is on
  disk, with a note on standard error, or reported as having no mirror if it has
  none. Credentials come from the URL only (no credential helpers).
- **Inspector build instructions.** Both `exograph ui` and `serve --http <addr> --ui`
  serve the API. Without embedded assets the page gives the build command for this
  workspace. The [Inspector decision](../../../../docs/decisions/2026-12-23-brain-inspector-rewrite.md)
  describes how to build with the frontend in `ui/` and how the review inbox uses the
  same current index as MCP.

`fixtures/compat/differences.json` lists these and the differences the other crates'
notes number.

## The indexer

`serve` (stdio and HTTP) takes the indexer lease of the root when no other process
holds it (`index/rattle-v1/sync.lock`) and then says `serving <dir> as indexer`, and
`status` reports `server.role` `indexer`; otherwise it serves as a `reader` and asks for
the lease again at every tick. The indexer syncs every repository once, then every
`[fetch] poll_seconds` asks each remote for its tracked refs and syncs those that are
behind, retries failing repositories with a growing pause, and indexes the vaults when
their files change. `status` fills `lag_seconds` from what the checks and fetches saw.
`exograph sync` is refused while a server holds the lease, as the reference's is. See
`exo_tools/NOTES.md`, "The indexer".

## The commit in the binary

With the feature `revision`, `cargo/main.rs` writes `exograph-revision=<commit>;` into the
program, from `EXOGRAPH_REVISION` at build time; without a full commit id there the build
fails. On Linux it also writes `exograph-libc=<musl or gnu>;`, which the header of a static
program does not say. No command prints them, so the output stays the reference's.
`ui/scripts/parity.mjs` reads them from the file (`docs/ui/PARITY.md`). Off by default, and Bazel builds without it.
`tests/revision.rs` checks it: `EXOGRAPH_REVISION=$(git rev-parse HEAD) cargo test -p
exograph --features revision`.

## Not done

- `BUILD.bazel` was written by analogy with the sibling crates and has not been built
  with Bazel.

## Tests

`cargo test -p exograph`: that `exo_tools::Source` satisfies the seam's trait, and
(`tests/reference.rs`, cargo only) that the program does what the original did, as
recorded in `fixtures/compat/`: command lines, `sync`, stdio and HTTP sessions, and
calls of the eight tools. `../../compat/` (the crate `exo_compat`) records those
fixtures, and `fixtures/compat/README.md` says how. `tests/platform.rs` (cargo only)
runs the program with a `claude` and a `codex` of its own on `PATH` (added, there
already, failing, not startable), and stops HTTP servers with SIGTERM and SIGINT, idle
and with a write in flight. It also checks what a hosted server commits: on its timer,
once more at a signal, after a failure and past a stale git lock. The seam itself is tested in `exo_cli`
(`sync_goes_through_the_seam`), `sync` in `exo_tools`.

## Standard library

`std::process::ExitCode`: in Rattle's library.
