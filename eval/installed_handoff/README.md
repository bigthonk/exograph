# Does a correction survive an installed client handoff?

Alex tells one assistant to schedule the orchard pickup for Monday. Mira
corrects the plan. Can Blair's other assistant recover **Friday** from
`orchard pickup`, cite Mira's message and keep Alex's private locker key
out of the answer? What happens when Alex disputes Friday?

## Operator-run macOS path (no Rattle or Rust build)

On Apple Silicon macOS (`aarch64-apple-darwin`), run directly against the
published `v0.2.0` binary with Python 3.11+ and Git. No Rattle toolchain,
Cargo, sign-in, API keys, model or pip packages are needed. Every client
setup runs in a disposable temporary directory with isolated `HOME`,
`CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `XDG_CONFIG_HOME` and `TMPDIR`. Real user
registrations (`~/.claude.json`, `~/.codex/config.toml`,
`~/Library/Application Support/Claude/claude_desktop_config.json`,
`~/.cursor/mcp.json`) and `~/exograph` are never modified.

Stage and verify the published arm64 archive automatically (checks
`SHA256SUMS`, verifies the Mach-O arm64 header, detects Rosetta shells and
selects native `aarch64-apple-darwin`, exercises paths with spaces, tests
multiple client launch paths and verifies a session outliving a binary swap):

```sh
python3 eval/installed_handoff/run.py --release v0.2.0 --profile macos
```

Or use a binary you already installed or downloaded (such as
`/opt/homebrew/bin/exograph`, `~/.local/bin/exograph`, or an extracted
archive), or an offline release directory holding the `.tar.gz` archive and
`SHA256SUMS`:

```sh
python3 eval/installed_handoff/run.py --binary "$EXOGRAPH" --profile macos
python3 eval/installed_handoff/run.py --release-dir target/release-check --profile macos
```

If only a subset of client CLIs is installed on the machine, `--profile macos`
still runs every available client direction plus the binary-swap check and
exits `2` (`INCOMPLETE`) to distinguish missing prerequisites from a failure.
To run only the clients available on the host (exiting `0` when all of them
pass while still reporting absent CLIs in the header):

```sh
python3 eval/installed_handoff/run.py --release v0.2.0 --clients available --check-swap
```

Add `--json-report /path/to/report.json` to write a structured report of host
target, binary format, CLI availability, registered launch commands, live MCP
versions, execution boundaries and per-direction results.

## Run from the existing Linux or checkout workflow

From this checkout on Linux or macOS, use Python 3.11+, Git and either a
published binary or a local portable build. Use trusted executables.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 eval/installed_handoff/run.py --binary "$EXOGRAPH"
EXOGRAPH="$EXOGRAPH" python3 eval/installed_handoff/run_test.py -v
```

Default mode (`--profile default`) runs `claude-code -> codex` and
`codex -> claude-code`. Negative controls can also be run directly:

```sh
# Break the receiver's registered executable path (exits 1 at launch).
python3 eval/installed_handoff/run.py --binary "$EXOGRAPH" --break-client codex

# Point the receiver's registered exograph command at a stale executable (exits 1 at retrieval).
python3 eval/installed_handoff/run.py --binary "$EXOGRAPH" --stale-client codex

# Stage a wrong-architecture release archive offline (exits 1 at preflight).
python3 eval/installed_handoff/run.py --release-dir target/release-check --target aarch64-apple-darwin
```

## Client launch paths and limitations

| Client | Registration path (isolated home) | CLI required | Registered servers |
| --- | --- | --- | --- |
| `claude-code` | `$CLAUDE_CONFIG_DIR/.claude.json` | `claude` | `exograph` + `exograph-resolve` |
| `codex` | `$CODEX_HOME/config.toml` | `codex` | `exograph` + `exograph-resolve` |
| `claude-desktop` | `Library/Application Support/Claude/claude_desktop_config.json` (macOS), `.config/Claude/claude_desktop_config.json` (Linux) | none (`config_only`) | `exograph` only |
| `cursor` | `.cursor/mcp.json` | none (`config_only`) | `exograph` only |

- The [resolver installer](../../packaging/resolve/README.md) supports
  `claude-code` and `codex` only. For `claude-desktop` and `cursor`, the
  harness exercises real `exograph init --client` registration, live `exograph`
  stdio `initialize`, `status`, `search`, `read` and access-boundary checks,
  and explicitly marks `resolution` skipped rather than simulating a resolver
  installation.
- **Sessions outliving a binary swap and stale launchers:** checking
  `exograph --version` on the CLI does not verify what a running client
  session executes. On POSIX, an atomic replacement (such as `install.sh` or a
  package upgrade) leaves already-open MCP stdio processes executing the old
  binary until restarted, and a client config can still point at an older path.
  Every `exograph` stdio session in this harness records its exact registered
  launch command and compares both `initialize` `serverInfo.version` and live
  `status` `server.version` against the target binary's CLI `--version` and
  executable identity (`samefile`). `--check-swap` (included in
  `--profile macos`) verifies this directly across an atomic `os.replace`.

## Execution boundaries

The harness reports four distinct layers in both terminal output and
`--json-report`:

| Layer | What runs | Real or simulated |
| --- | --- | --- |
| Scripted registration | `exograph init --client`, `packaging/resolve/install.py --apply` (for `claude-code`/`codex`), config read-back, `mcp get` | Real CLI and config writes, isolated in temporary homes |
| Real stdio exchange | Spawning the exact read-back launch commands over MCP stdio (`2025-06-18`), checking `initialize`, `status`, `search`, `read`, `resolve` | Real local MCP server processes; never reads vault files directly |
| Simulated steps | People (Alex, Mira, Blair), preview approval (`check.py` -> `save.py`), conversation phrasing, tool selection/dispatch, human `exograph call` corrections | Scripted in Python |
| Interactive model decision | Autonomous tool choice, interactive client UI/permission prompts, client app reload behavior, LLM synthesis | **Not exercised** (no LLM, no paid model calls) |

## Access boundaries and result classification

The harness distinguishes **missing data / missing prerequisites** from a
**negative result (failure)**:

- Exit `0` (`PASS`): every requested direction and check ran and passed.
- Exit `1` (`FAIL`): a real failure (wrong architecture, SHA-256 checksum
  mismatch, stale launcher, broken receiver, lost decision, privacy breach or
  incomplete search).
- Exit `2` (`INCOMPLETE`): no check failed, but one or more requested
  directions could not run because a required client CLI (`claude`, `codex` or
  `git`) was absent on `PATH`. This is reported as a missing prerequisite, not
  a failed handoff.

Within a run, Blair's private query (`locker key`) requires:

1. A complete `search` (`more: false`, zero hits, no `partial`, `unindexed`,
   `match`, `cut` or `skipped` flags).
2. A resolver answer of `unknown` with reason `no_evidence` (not `incomplete`)
   and empty evidence arrays (for resolver-capable clients).
3. Direct `read(vault="person/alex", note=...)` answered with `not_found`.
4. Zero appearance of the private canary (`VioletPine742`) or `person/alex`
   in any ordinary MCP reply frame.

## Release and checkout results

Tested on x86-64 Linux (`x86_64-unknown-linux-musl`) with Claude Code 2.1.354,
Codex CLI 0.179.0, Python 3.12.3, Git 2.43.0 and resolve-mcp 1. All runs use
the checkout's installer and capture scripts alongside the chosen binary.
For `claude-code <-> codex`, each direction makes nine client tool calls: two
sender `resolve` calls and seven receiver calls (`search`, `resolve`, `read`,
`search`, `resolve`, restricted `read`, `resolve`), plus session-startup
`status` probes recorded separately. For `claude-desktop <-> cursor`, each
direction makes eight client tool calls: two sender `search` calls and six
receiver calls (`search`, `read`, `read`, `search`, restricted `read`, `read`).

| Exograph binary | `claude-code <-> codex` | `claude-desktop <-> cursor` | Binary swap |
| --- | --- | --- | --- |
| Portable checkout 0.2.0 | Pass | Pass | Pass |
| Published v0.2.0 Linux x86-64 musl | Pass | Pass | Pass |
| Published v0.2.0 macOS arm64 (`aarch64-apple-darwin`) | Unverified (no macOS arm64 runner here) | Unverified (no macOS arm64 runner here) | Unverified (no macOS arm64 runner here) |

**Unverified conditions on Linux:** live execution on macOS arm64 hardware
(`aarch64-apple-darwin`) and native macOS `Library/Application Support/Claude`
registration via `exograph init` are unverified on Linux x86-64. On Linux, the
published `exograph-v0.2.0-aarch64-apple-darwin.tar.gz` archive is verified for
download, `SHA256SUMS` match, safe extraction, Mach-O arm64 header inspection
and wrong-architecture rejection; spaces in application-style directories,
Unicode paths, Rosetta target detection and macOS config-path resolution are
verified through the colocated tests.

**Archive alone** stops before setup. The published release archive lacks the
Python helpers (`packaging/resolve/install.py`, `examples/dev-memory/check.py`,
`save.py`) and the `v0.2.0` source tag predates the installer. Use this
checkout alongside the published executable; no Rattle or Rust build is needed.
