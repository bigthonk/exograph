# Does a correction survive an installed client handoff?

Alex tells one assistant to schedule the orchard pickup for Monday. Mira
corrects the plan. Can Blair's other assistant recover **Friday** from
`orchard pickup`, cite Mira's message and keep Alex's private locker key
out of the answer? What happens when Alex disputes Friday?

## Operator-run macOS path (no Rattle or Rust build)

On Apple Silicon macOS (`aarch64-apple-darwin`), run directly against the
published `v0.2.0` binary with Python 3.11+ and Git. No Rattle toolchain,
Cargo, sign-in, API keys, model or pip packages are needed. Every preflight
probe and client setup runs inside disposable temporary directories with
isolated `HOME`, `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `XDG_CONFIG_HOME`,
`TMPDIR` and working directory. Real user registrations (`~/.claude.json`,
`~/.codex/config.toml`,
`~/Library/Application Support/Claude/claude_desktop_config.json`,
`~/.cursor/mcp.json`) and `~/exograph` are never modified.

The command below stages the published arm64 archive and verifies
`SHA256SUMS` over HTTPS. It checks the Mach-O arm64 header and release
version, limits the compressed and expanded archive sizes, member count
and executable size, and selects the native target under Rosetta.
It exercises paths with spaces, multiple client launch paths and a
session that stays open through an atomic replacement.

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

The profile selects the test matrix. The host selects the release target, so a
Linux run of this profile still uses a Linux executable. Use only trusted
release directories and HTTPS mirrors. The checksum verifies the archive
against the supplied manifest. It cannot authenticate an untrusted mirror.

If only a subset of client CLIs is installed on the machine, `--profile macos`
still runs every available client direction plus the binary-swap check and
exits `2` (`INCOMPLETE`) to distinguish absent prerequisites from a failure.
To run only the clients available on the host (exiting `0` when all of them
pass while still reporting absent CLIs in the header; broken CLIs on `PATH`
still exit `1`):

```sh
python3 eval/installed_handoff/run.py --release v0.2.0 --clients available --check-swap
```

Add `--json-report /path/to/report.json` to write a structured report of host
target, binary format, CLI availability, registered launch commands, live MCP
versions, execution boundaries and per-direction results. Keep reports and
terminal logs private. They include local paths and may include CLI diagnostics.
For mixed pairs, `sender_resolver_exercised` and `receiver_resolver_exercised`
show which side called the resolver.

## Run from the existing Linux or checkout workflow

From this checkout on Linux or macOS, use Python 3.11+, Git and either a
published binary or a local portable build. Use trusted executables.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 eval/installed_handoff/run.py --binary "$EXOGRAPH"
EXOGRAPH="$EXOGRAPH" python3 eval/installed_handoff/run_test.py -v
```

The full regression suite needs both client CLIs on an absolute `PATH`.
Default mode (`--profile default`) runs `claude-code -> codex` and
`codex -> claude-code`. Negative controls can also be run directly:

```sh
# Break the resolver path (exit 1 at resolver launch for Codex or Claude Code).
python3 eval/installed_handoff/run.py --binary "$EXOGRAPH" --break-client codex

# Break the Exograph path (exit 1 at retrieval for Cursor or Claude Desktop).
python3 eval/installed_handoff/run.py --binary "$EXOGRAPH" --clients claude-desktop,cursor --break-client cursor

# Point the receiver's registered exograph command at a stale executable (exits 1 at retrieval).
python3 eval/installed_handoff/run.py --binary "$EXOGRAPH" --stale-client codex

# Stage a wrong-architecture release archive offline (exits 1 at preflight).
# On Linux x86-64:
python3 eval/installed_handoff/run.py --release-dir target/release-check --target aarch64-apple-darwin
# On Apple Silicon macOS (aarch64-apple-darwin):
python3 eval/installed_handoff/run.py --release-dir target/release-check --target x86_64-unknown-linux-musl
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
  stdio `initialize`, `status`, `search`, `read` (verifying the correction's
  `src:[[title]] @id` line and resolving the cited title via `read`) and
  access-boundary checks, while explicitly marking `exograph-resolve`
  resolution skipped/unverified.
- **Sessions outliving a binary swap and stale launchers:** checking
  `exograph --version` on the CLI does not verify what a running client
  session executes. On POSIX, an atomic replacement (such as `install.sh` or a
  package upgrade) leaves already-open MCP stdio processes executing the old
  binary until restarted, and a client config can still point at an older path.
  Every `exograph` stdio session in this harness records its exact registered
  launch command and compares both `initialize` `serverInfo.version` and live
  `status` `server.version` (plus caller chain) against the target binary's
  CLI `--version` and a snapshot of the executable’s device, inode, size
  and modification time. `--check-swap`
  (included in `--profile macos`) tests an atomic `os.replace` while an MCP
  stdio session stays open:
  - By default (single binary), the atomic replacement and continued stdio
    exchange are real while the pre-swap version label (`0.1.0-pre-swap`) is a
    **simulated version proxy** wrapping the target binary (reported as
    `version_source: "simulated_version_proxy"`).
  - Pass `--pre-swap-binary /path/to/older-exograph` to test two genuinely
    different native executables (reported as `version_source: "genuine_binary"`).
    The older build must support this registration, status and MCP protocol.
    The harness copies both executables into temporary storage for the swap.
    Only the staged path is replaced.

## Execution boundaries

The harness reports four distinct layers in both terminal output and
`--json-report`:

| Layer | What runs | Real or simulated |
| --- | --- | --- |
| Scripted registration | `exograph init --client`, `packaging/resolve/install.py --apply` (for `claude-code`/`codex`), config read-back, `mcp get` | Real CLI and config writes, isolated in temporary homes |
| Real stdio exchange | Spawning the exact read-back launch commands over MCP stdio (`2025-06-18`), checking `initialize`, `status`, `search`, `read`, `resolve`, and atomic binary-swap session survival | Real local MCP server processes; never reads vault files directly |
| Simulated steps | People (Alex, Mira, Blair), preview approval (`check.py` -> `save.py`), conversation phrasing, tool selection/dispatch, human `exograph call` corrections, and the default single-binary pre-swap version proxy | Scripted in Python |
| Interactive model decision | Autonomous tool choice, interactive client UI/permission prompts, client app reload behavior, LLM synthesis | **Not exercised** (no LLM, no paid model calls) |

## Access boundaries and result classification

The harness distinguishes **missing data / absent prerequisites** from a
**negative result (failure)**:

- Exit `0` (`PASS`): every requested direction and check ran and passed.
- Exit `1` (`FAIL`): a real failure (wrong architecture, SHA-256 checksum
  mismatch, release version mismatch, broken client or `git` installation on
  `PATH`, stale launcher, broken receiver, lost decision, privacy breach or
  incomplete search). An invalid command line also exits `1`, after the usage
  text and before any check runs: no source, an unknown option or value, or
  options that conflict. `--help` exits `0`.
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
   in any ordinary MCP reply frame (and zero appearance of the canary even in
   the restricted-read error reply).

## Release and checkout results

The latest x86-64 Linux checks used Codex CLI 0.179.0, Python 3.12.3,
Git 2.43.0 and resolve-mcp 1. A local fixture handled Claude Code's
`--version`, `mcp add` and `mcp get` commands. Both servers ran over real
stdio. The last check with Claude Code 2.1.354 used an earlier revision.
The operator commands above use the CLIs on your PATH. All runs use the
checkout's installer and capture scripts alongside the chosen binary.
For `claude-code <-> codex`, each direction makes nine client tool calls: two
sender `resolve` calls and seven receiver calls (`search`, `resolve`, `read`,
`search`, `resolve`, restricted `read`, `resolve`), plus session-startup
`status` probes recorded separately. For `claude-desktop <-> cursor`, each
direction makes eight client tool calls: two sender `search` calls and six
receiver calls (`search`, `read`, `read`, `search`, restricted `read`, `read`).

| Exograph binary | `claude-code <-> codex` | `claude-desktop <-> cursor` | Binary swap |
| --- | --- | --- | --- |
| Portable checkout 0.2.0 | Pass (Claude Code registration fixture) | Pass | Pass (simulated pre-swap version proxy) |
| Published v0.2.0 Linux x86-64 musl | Pass (Claude Code registration fixture) | Pass | Pass (simulated pre-swap version proxy) |
| Published v0.2.0 macOS arm64 (`aarch64-apple-darwin`) | Unverified (no macOS arm64 runner here) | Unverified (no macOS arm64 runner here) | Unverified (no macOS arm64 runner here) |

The two-release control also passed on x86-64 Linux with the published
v0.1.0 and v0.2.0 executables. The already-open session still returned
`0.1.0` after replacement. The CLI and fresh session both returned `0.2.0`.

```sh
python3 eval/installed_handoff/run.py --binary "$EXOGRAPH" \
  --clients claude-desktop,cursor --pre-swap-binary "$OLD_EXOGRAPH"
```

Set `OLD_EXOGRAPH` to a trusted older native binary with a different version
to include this check in the regression suite. Without it the suite skips
the two-release case and still runs the simulated version control.

```sh
EXOGRAPH="$EXOGRAPH" OLD_EXOGRAPH="$OLD_EXOGRAPH" python3 eval/installed_handoff/run_test.py -v
```

**Unverified conditions on Linux:** live execution on macOS arm64 hardware
(`aarch64-apple-darwin`) and native macOS `Library/Application Support/Claude`
registration via `exograph init` are unverified on Linux x86-64. On Linux, the
published `exograph-v0.2.0-aarch64-apple-darwin.tar.gz` archive is verified for
download, `SHA256SUMS` match, safe extraction, native Mach-O arm64 header
inspection and wrong-architecture rejection; spaces in application-style
directories, Unicode paths, Rosetta target/interpreter detection and macOS
config-path resolution are verified through the colocated tests.

**Archive alone** stops before setup. The published release archive lacks the
Python helpers (`packaging/resolve/install.py`, `examples/dev-memory/check.py`,
`save.py`) and the `v0.2.0` source tag predates the installer. Use this
checkout alongside the published executable; no Rattle or Rust build is needed.
