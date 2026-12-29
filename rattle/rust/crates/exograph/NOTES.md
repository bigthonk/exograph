# exograph

The program: `exo_cli`'s command line with `exo_tools` plugged into its seam.
`cargo run -p exograph -- serve --root <dir> --as person:<name>` is a complete MCP
server over stdio; `serve --http`, `call`, `status`, `init`, `credential ...` are
`exo_cli`'s, unchanged.

## What is wired to what

Rattle runs `exo_cli::run_process(exo_tools::Source::new())`. The Cargo binary
calls `with_git` and `with_vault_git` on the source before `run_process_with`.
`Source` is an `exo_cli::ToolSource`; it opens one `exo_tools::Tools` per session and
answers `sync` through the seam's `ToolSource::sync` (`exo_cli/src/tools.rs`), which
`exo_cli`'s `Command::Sync` arm calls after opening the root. The report is printed as
the reference prints it (sorted keys, indented; exit 0 when `ok`, else 1). Checked
against the reference binary for a missing root, a directory without `exograph.toml`,
an unknown `--repo`, an unfetched repository, a bad flag and a real run: standard
output, standard error and exit code are the same (`gaps_work/harness/cli_sync.sh`).

## The two mains

The optional [Codex workflow check](../../../../examples/memory-workflow/clients/codex.md)
is a Cargo-only client integration in `cargo/workflow.rs`. It starts the client
CLI and a fresh stdio server, which require process support. It reuses
`exo_cli::Launch` and leaves `init`, the common help and the v2 tools unchanged.
The [offline question](../../../../eval/codex_workflow/README.md) runs as a Cargo
integration test.

| | Built by | `Runner` | `Shutdown` | git in hosted vaults | Fetch |
|---|---|---|---|---|---|
| `src/main.rs` | Rattle (`BUILD.bazel`) | `NoRunner` | `NoSignals` | none | In-process HTTP(S) |
| `cargo/main.rs` | Cargo | `exo_platform::Programs` | `exo_platform::StopSignals` | `exo_platform::vault_git` | `exo_platform::SystemGit` |

Rattle's std can start no process, and has a `Signals` that Rust's std lacks, so no one
file can do both. `exo_platform` (`rattle/rust/platform/`, cargo only) holds the parts
that need more than the dialect, and the second `main` is all that names it. With it
`init` registers Claude Code and Codex with their own commands and `ui --open` gives
the browser a private redirect page. Both builds print the sign-in link.
`exograph repo add` looks at a local repository with the system's git
(`Programs::git`, `exo_platform::local_git`) and asks a remote as a sync would fetch
from it; the Rattle build cannot add a path and asks a remote over http and https
only (difference 18 of `../exo_cli/NOTES.md`). `tests/repo_command.rs` runs the
Cargo program with the system's git.
SIGTERM and SIGINT in the Cargo product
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

## Fetching

In the Cargo binary, both `sync` and the indexer use Git 2.30 or newer on
`PATH` for local paths, `file://`, SSH (including `git@host:path`) and smart HTTP(S).
This allowlist excludes `git://` and third-party remote helpers. Use full
SHA-1 repositories with UTF-8 ref names. Configure SSH and credential helpers
as for a noninteractive Git client. Dumb HTTP servers that supply loose objects
or several packs are outside the adapter's single-pack protocol. Leave
`fetch.uriProtocols` unset, since packfile URIs can also produce several packs.
The adapter in `../../platform/src/fetch.rs` passes through the reference's environment allowlist, including
`GIT_SSH_COMMAND` and the agent socket. It disables prompts and hooks, bounds the
wait for Git and reports failures without copying helper output into the index.
The transfer limit is `EXOGRAPH_GIT_TIMEOUT_SECONDS` (default 3600), with a
120-second ceiling for listing refs. `sync --no-fetch` needs no Git executable.

Rattle cannot start a process. The Bazel build keeps the
in-process HTTP(S) transport with system trust roots and URL credentials only.
Other URLs get a note when indexing an existing mirror, or a missing-mirror
error. Both builds use the same rules for selecting refs and publishing mirrors
(`exo_fetch/NOTES.md`).

## Deliberate differences

- **Inspector build instructions.** Both `exograph ui` and `serve --http <addr> --ui`
  serve the API. Without embedded assets the page gives the build command for this
  workspace. The [Inspector decision](../../../../docs/decisions/2026-12-23-brain-inspector-rewrite.md)
  describes how to build with the frontend in `ui/` and how the review inbox uses the
  same current index as MCP.

`fixtures/compat/differences.json` lists this and the differences the other crates'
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

## Tests

`tests/git.rs` exercises the Cargo binary on Unix against local repositories,
an SSH command serving Git locally and a private HTTPS upstream using a Git
credential helper. The HTTPS fixture needs Python 3 and OpenSSL. It creates a
temporary certificate and reuses the smart HTTP fixture's Git backend.

`cargo test -p exograph`: that `exo_tools::Source` satisfies the seam's trait, and
(`tests/reference.rs`, cargo only) that the program does what the original did, as
recorded in `fixtures/compat/`: command lines, `sync`, stdio and HTTP sessions, and
calls of the eight tools. `../../compat/` (the crate `exo_compat`) records those
fixtures, and `fixtures/compat/README.md` says how. `tests/platform.rs` (cargo only)
runs the program with a `claude` and a `codex` of its own on `PATH` (added, there
already, failing, not startable), and stops HTTP servers with SIGTERM and SIGINT, idle
and with a write in flight. It checks hosted UI opt-in alongside MCP and uses a fake
opener to test local browser opt-in, fallback and redirect cleanup.
It also checks what a hosted server commits: on its timer,
once more at a signal, after a failure and past a stale git lock. The seam itself is tested in `exo_cli`
(`sync_goes_through_the_seam`), `sync` in `exo_tools`.

## Standard library

`std::process::ExitCode` is in Rattle's library. Only Cargo sees `std::process::Command`.
