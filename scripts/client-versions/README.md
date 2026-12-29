# Verify which binary and memory each Exograph client uses

An Exograph upgrade can succeed on disk while a long-lived assistant, web UI, or hosted
HTTP server continues running the previous binary or accessing another memory root.
`check_clients.py` provides read-only operational diagnosis across all six surfaces:

- **Claude Code** (`claude-code`)
- **Claude Desktop** (`claude-desktop`)
- **Cursor** (`cursor`)
- **Codex** (`codex`)
- **UI** (`ui`, Brain Inspector)
- **HTTP** (`http`, Streamable HTTP MCP)

This complements [issue #887](https://github.com/bigthonk/exograph/issues/887) (checking
that two assistants share an intended project scope) and
[issue #884](https://github.com/bigthonk/exograph/issues/884) (verifying that a
correction survives an installed cross-client handoff) by verifying *which binary* and
*which memory root* each client and server actually uses.

## Safety guarantees

- **Read-only diagnosis:** makes no intentional changes to notes, indexed data, or client
  configurations; never terminates an app or server, never edits client files, and never
  runs `exograph init` or `sync`. (Note: if you invoke Exograph's own `status` tool
  manually against a legacy `0.1.0` SQLite index, SQLite may create `-wal` and `-shm`
  files beside `index.db`, as noted in [docs/support/setup.md](../../docs/support/setup.md).)
- **No execution of untrusted configured binaries by default:** without `--binary`, only
  the default release install path (`$EXOGRAPH_INSTALL_DIR/exograph` or
  `~/.local/bin/exograph`) is inspected; a binary found only on `PATH` is never executed
  implicitly without passing `--binary <path>`. Configured client executables are executed
  only when they match the authorized binary's exact inode unless `--allow-exec-configured`
  is passed, and disabled entries are never executed or probed.
- **Explicit paths and authorized probes only — no scanning:** reads only the documented
  config file for each client (or explicit `--*-config` overrides, exiting `2` if an
  explicit override file is missing or unreadable), inspects only explicit PIDs (`--pid`),
  and contacts only explicit URLs (`--ui-url`, `--http-url`, or opted-in
  `--probe-configured-remotes` with per-client authorization via `--client-token-env`,
  `--client-token-file`, or `--allow-unauthenticated-probe`). Never scans filesystems,
  process tables, or network ports.
- **No credential disclosure or arbitrary env-var exfiltration:** bearer tokens are passed
  only by environment variable name (`--http-token-env`, `--ui-token-env`,
  `--client-token-env`) or private file (`--*-token-file`), never as command-line values.
  Config-supplied `bearer_token_env_var` names are **never** read automatically. URLs with
  userinfo or query parameters and non-loopback plaintext `http://` authenticated probes
  are refused (`insecure_transport`). Config `env` and `headers` values, `env(1)` wrapper
  assignments, URL credentials/queries/fragments/token segments, and untrusted remote
  fields are stripped or strictly allowlist-validated before output. A command line
  (`configured_command`, of a config or of a `--pid`) is printed from what is known to be
  safe and not by removing what looks unsafe: the program, the subcommand, the flags this
  tool reads (`--root`, `--http`, `--port`, `--as`, `--for`, `--agent`, `--ui`) with a
  value of the form that flag takes, and the `env` options and variables it reads
  (`EXOGRAPH_ROOT`, `PATH`, `HOME`). Every other argument is shown as `[omitted]`, name
  and value: a flag this tool does not know, the word after it, a positional word, an
  assignment, a program word that is not a plain path. `[omitted]` therefore says "not
  read by this tool" and not "a secret was found here".
- **Opaque root identity & strict live-root verification:** local roots are reported by a
  deterministic SHA-256 digest (`root:<16-hex>`) of their canonical real path. Configured
  root identity (`configured_root_identity`) and independently observed live root identity
  (`observed_live_root_identity`) are kept strictly separate. Because Exograph's `status`
  tool omits local filesystem paths, a live `status` check alone cannot certify the live
  root (`unobservable_live_root`, exit `3`); pass `--pid <target>=<pid>` on Linux to read
  the running process's actual `--root` and launch environment. A process root and an
  endpoint's version stay two separate observations until something binds them: the root
  is reported as verified only when the probe saw that PID hold the server end of every
  connection an answer arrived on (`pairing_trust: connection_bound`). A PID that merely
  listens on the probed address is `listener_suggested`, and a PID given next to a pasted
  capture is `operator_asserted`; both end with exit `3` (`unbound_live_evidence`). Pass
  `--redact-paths` to replace local paths in `configured_command` with opaque placeholders
  for sharing reports.
- **Honest binary provenance:** path-based classification (`heuristic_release_path`,
  `source_build`, `cargo_install`, `custom_path`) is a heuristic only — a locally compiled
  binary copied into `~/.local/bin/exograph` cannot be distinguished by path alone. Pass
  `--expected-sha256 <hex>` to verify cryptographic provenance against a trusted release
  digest.
- **Honest live observation:** a fresh CLI `exograph --version` invocation checks the file
  on disk only; it **cannot** establish the version of an already-running stdio client.
  Similarly, probing a remote URL from this tool opens a new connection and cannot prove
  which backend serves an already-open client session. Unobserved configured instances are
  explicitly flagged (`unobservable_instance` / `unobservable_live_root`, exit `3`) with
  client-specific manual fallback instructions.

Standard library only (Python 3.9+).

## Quick start

```sh
python3 scripts/client-versions/check_clients.py \
  --intended-release 0.2.0 \
  --intended-root "$HOME/exograph"
```

With authorized loopback UI and HTTP probes, explicit server PIDs, and release SHA-256
verification (exit `0` on Linux when each PID is seen holding the probe's own connections
and shares the checker's network and mount namespaces and filesystem root):

```sh
python3 scripts/client-versions/check_clients.py \
  --intended-release 0.2.0 \
  --intended-root "$HOME/exograph" \
  --binary "$HOME/.local/bin/exograph" \
  --expected-sha256 "<SHA256_OF_RELEASE_BINARY>" \
  --ui-url http://127.0.0.1:4747 \
  --ui-token-env EXOGRAPH_UI_TOKEN \
  --pid ui=12340 \
  --http-url http://127.0.0.1:8080/mcp \
  --http-token-env EXOGRAPH_HTTP_TOKEN \
  --pid http=12341 \
  --redact-paths \
  --json
```

For a hosted HTTPS endpoint behind a TLS reverse proxy (such as
`--http-url https://memory.example.org/mcp`), a local PID cannot be positively correlated
to the public hostname, so live root correlation is reported as `unobservable_live_root`
(exit `3`). Similarly, for stdio assistant clients (`claude-code`, `claude-desktop`,
`cursor`, `codex`), passing `--pid` and `--live-status` validates both independently and
flags mismatches (`exit 1`, including a capture whose `server.chain` differs from the
PID's `--as`/`--for` flags), while marking their pairing `operator_asserted`
(`uncorrelated_stdio_evidence`, exit `3`) because an external read-only tool cannot bind
a pasted capture to a private stdio pipe. The same holds for `--pid ui=<pid>` or
`--pid http=<pid>` next to a `--live-status` capture and no URL: the capture may come
from a server on another root (`unbound_live_evidence`, exit `3`).

On loopback the probe sends all its requests over one connection for as long as the server
keeps it open, and records every further connection with its own peer. Answers that arrive
over several connections, or from several addresses, are not taken for one responder's
unless the supplied PID held each of those connections.

### Exit codes

| Exit | Meaning |
|---|---|
| `0` | Every active target is clean, and its live version and live root are bound to one running process (see [step 6](#6-verification) for where that is attainable) |
| `1` | One or more concrete mismatches, stale processes, conflicting evidence, wrong chains, source builds, wrong roots, non-executable binaries, or incomplete/inaccessible/unauthorized probes |
| `2` | Invalid CLI usage or missing/unreadable explicit input file |
| `3` | No concrete mismatch found, but at least one configured instance has an unobservable live version, live root or unexecuted binary version, or its evidence is not bound to one instance (manual check required) |

### What is reported per target

For each of **Claude Code**, **Claude Desktop**, **Cursor**, **Codex**, **UI** and
**HTTP**, the report separates:

1. **Intended release** (`--intended-release`)
2. **Installed version** (on-disk binary version, path heuristic, digest, optional
   `--expected-sha256` verification, and `PATH` shadowing)
3. **Configured command** (sanitized launch command or endpoint URL, plus on-disk version
   of a local configured command, explicitly marked *disk only, not live*)
4. **Observed live MCP / UI server version** (only populated by an authorized live HTTP
   `initialize` + `status` probe, live UI `/api/session` + `/api/status` probe, or an
   operator-captured live client `status` tool response; endpoint probes for client configs
   are reported separately as `observed_endpoint_version`)
5. **Transport** (`stdio`, `streamable-http`, `sse`, `http-ui`, or `none`)
6. **Opaque root identity** (separating `configured_root_identity` from
   `observed_live_root_identity` and `remote_status_fingerprint`, where `status` alone
   cannot prove the server's local filesystem path)

### Explicit config paths (no scanning)

| Target | Default explicit path | Override flag |
|---|---|---|
| Claude Code | `$CLAUDE_CONFIG_DIR/.claude.json` or `~/.claude.json` | `--claude-code-config` |
| Claude Desktop (macOS) | `~/Library/Application Support/Claude/claude_desktop_config.json` | `--claude-desktop-config` |
| Claude Desktop (Linux) | `~/.config/Claude/claude_desktop_config.json` | `--claude-desktop-config` |
| Cursor | `~/.cursor/mcp.json` | `--cursor-config` |
| Codex | `$CODEX_HOME/config.toml` or `~/.codex/config.toml` | `--codex-config` |
| UI | Explicit `--ui-url` / `--pid ui=<pid>` / `--live-status ui=<file>` only | `--ui-url` |
| HTTP | Explicit `--http-url` / `--pid http=<pid>` / `--live-status http=<file>` only | `--http-url` |

## Manual fallback for clients without introspection

Stdio MCP servers run as private child processes of each assistant app. Neither this tool
nor a fresh `exograph --version` shell command can read their private stdio pipes. When a
client is flagged `unobservable_instance` or `unobservable_live_root`:

1. **Claude Code:** In the running session, call Exograph's `status` tool with `{}` (or
   inspect `/mcp`). Verify `server.version`, `server.role` and `server.chain` (expected
   `["person:<you>", "agent:claude-code"]`).
2. **Claude Desktop:** In an open chat, ask Claude Desktop to call Exograph's `status`
   tool with `{}`. Verify `server.version` and `server.chain`. Closing a window does not
   always stop the MCP child; use full Quit (`Cmd+Q` on macOS or Quit from the app menu).
3. **Cursor:** Check Cursor's MCP settings panel to confirm `exograph` is enabled and
   connected, then ask Cursor to call `status` with `{}` and verify `server.version` and
   `server.chain`.
4. **Codex:** In an active Codex session, ask Codex to call `status` with `{}`. Note that
   `codex mcp get exograph` inspects saved configuration only, not a running session.
5. **Combining version and root evidence:** Save a client's read-only `status` JSON
   response (keeping private notes/credentials out of shared logs) and pass
   `--live-status <client>=<file>` together with `--pid <client>=<pid>` (on Linux). The
   tool then checks the capture's version and chain, the root and executable of that
   process, and that the two do not contradict each other. It cannot show that the capture
   came from that process, so the result is exit `3` with `pairing_trust:
   operator_asserted`, never exit `0`. Two checks remain yours:
   - The PID is the client's own child. `ps -o pid,ppid,args -p <pid>` prints its parent;
     `ps -o pid,args -p <ppid>` should name the assistant app.
   - The capture was taken in that client's running session after its last restart, not
     copied from another session or machine.

---

## Upgrade, backup, restart, reindex, verification and rollback sequence

This operational sequence assumes you are upgrading (for example, from `0.1.0` to `0.2.0`)
and want zero data loss, clear separation from any legacy root, and proof that every
connected client actually moved to the intended release and memory. **Never let an
automated script kill an app, edit client configs silently, or print credentials.**

### 1. Pre-upgrade read-only baseline

Inventory every client and server before touching any binary or root:

```sh
python3 scripts/client-versions/check_clients.py \
  --intended-release 0.1.0 \
  --intended-root "$HOME/exograph" \
  --redact-paths
```

Record:
- The opaque `Intended root` ID (and check whether any client points at a different root,
  such as a separate legacy root like `~/exograph-legacy`).
- Which binary path each client is configured to run (for example `~/.local/bin/exograph`,
  Homebrew, `~/.cargo/bin/exograph`, or a checkout source build under `target/`).
- Whether `PATH` shadowing exists (`path_shadowing` flag).

### 2. Backup (including any separate legacy root)

Exograph does **not** auto-commit local vaults to Git, so a Git remote is not a backup of
local notes.

1. Gracefully quit each assistant app and stop any running `exograph ui` or
   `exograph serve --http` server before copying, so no write or SQLite transaction is in
   flight.
2. Back up your primary memory root into a new private directory (`0700`), rejecting
   unexpected symlinks first (the same safety check used in the 0.2.0 release notes). Every
   step uses explicit `|| exit 1` guards (so it behaves identically under both `bash` and
   POSIX `sh`, without relying on `errexit` inside a conditional):

   ```sh
   BACKUP_DIR="$(
     MEMORY_DIR="$HOME/exograph"
     [ -d "$MEMORY_DIR" ] || exit 1
     MEMORY_DIR="$(cd -P "$MEMORY_DIR" && pwd -P)" || exit 1
     LINKS="$(
       cd "$MEMORY_DIR" || exit 1
       [ ! -L exograph.toml ] || [ -f exograph.toml ] || echo ./exograph.toml
       for d in . ./credentials ./index ./mirrors ./vaults ./vaults/person ./vaults/team ./vaults/agent; do
         if [ "$d" = . ] || [ -L "$d" ]; then
           [ -d "$d" ] || echo "$d"
           find -H "$d" -type l ! -path ./exograph.toml ! -path ./credentials ! -path ./index ! -path ./mirrors \
             ! -path ./vaults ! -path ./vaults/person ! -path ./vaults/team ! -path ./vaults/agent || exit 1
         fi
       done
     )" || exit 1
     if [ -n "$LINKS" ]; then
       printf '%s\n' "Nothing was copied. Unexpected symlinks in $MEMORY_DIR:" "$LINKS" >&2
       exit 1
     fi
     out="$(mktemp -d "$HOME/exograph-backup-before-upgrade.XXXXXX")" || exit 1
     chmod 700 "$out" || exit 1
     cp -RLp "$MEMORY_DIR" "$out/memory" || exit 1
     test -f "$out/memory/exograph.toml" || exit 1
     printf '%s\n' "$out"
   )"
   if [ -n "$BACKUP_DIR" ] && [ -f "$BACKUP_DIR/memory/exograph.toml" ]; then
     printf 'Backed up primary root to %s/memory\n' "$BACKUP_DIR"
   else
     printf 'Backup failed; nothing was verified.\n' >&2
     false
   fi
   ```

   Record the printed `$BACKUP_DIR` value somewhere private before continuing.

3. **Separate legacy root:** If you maintain a separate legacy root (for example,
   `$HOME/exograph-legacy` pinned to `0.1.0` while active clients use `$HOME/exograph`, or
   a root you plan to retire), run the same symlink check and copy into its own private
   backup folder (for example `LEGACY_BACKUP_DIR="$(mktemp -d "$HOME/exograph-legacy-backup.XXXXXX")"`).
   Keep its `exograph.toml` and `vaults/` untouched until post-upgrade verification passes.

### 3. Install the intended release

Install the release binary without editing clients automatically:

- Release installer:
  ```sh
  curl -fsSL https://github.com/bigthonk/exograph/releases/download/v0.2.0/install.sh | sh
  EXO_NEW="$HOME/.local/bin/exograph"
  ```
- Or Homebrew:
  ```sh
  brew update && brew upgrade bigthonk/tap/exograph
  EXO_NEW="$(brew --prefix)/bin/exograph"
  ```
- **Avoid `cargo install exograph` for 0.2.0:** crates.io still serves `0.1.0`, and
  `~/.cargo/bin/exograph` can shadow `~/.local/bin/exograph` on `PATH`.

Verify the explicit executable path directly (not bare `exograph`, which may be shadowed):

```sh
"$EXO_NEW" --version
```

Review whether any client still points to a hardcoded old path, a checkout source build, or
the separate legacy root. If a client config must change, edit it deliberately using that
client's documented procedure (see [docs/GUIDE.md](../../docs/GUIDE.md#check-the-clients));
never let a diagnostic tool edit client configs for you.

### 4. Restart clients and servers (manual, graceful)

Because `install.sh` atomically renames the new executable over the old path, any process
started before the install keeps executing the old unlinked inode until restarted.

Restart each surface **manually** (never force-kill an app):

1. **Claude Code:** exit running sessions and start a fresh session.
2. **Claude Desktop:** fully quit the application (`Cmd+Q` / Quit menu) and reopen it.
3. **Cursor:** reload MCP servers in Cursor settings or fully quit and reopen Cursor.
4. **Codex:** end active Codex sessions and start a new session.
5. **UI (`"$EXO_NEW" ui --root "$HOME/exograph"`):** stop the running local UI process
   cleanly (`Ctrl-C` / `SIGTERM`) and restart with `"$EXO_NEW"` and the intended `--root`.
6. **Hosted HTTP (`"$EXO_NEW" serve --root ... --http ...`):** send `SIGTERM` so in-flight
   tool calls finish within their grace window, then start the service with `"$EXO_NEW"`
   and the intended `--root` (and `--ui` if serving the web UI). Keep bearer tokens in
   private secret stores or environment variables, never in shell history or logs.

### 5. Reindex

`0.1.0` (SQLite index under `<root>/index/index.db` with `index/lease.lock`) and `0.2.0`
(rewrite index under `<root>/index/rattle-v1/` with `index/rattle-v1/sync.lock`) store
their indexes separately inside the same root.

- Notes in `0.2.0` are searchable immediately.
- Code repositories are indexed automatically by the first `0.2.0` server that acquires
  `index/rattle-v1/sync.lock`, or you can reindex explicitly before starting assistants
  using the verified absolute executable path:
  ```sh
  "$EXO_NEW" sync --root "$HOME/exograph"
  ```
  (Add `--no-fetch` to reindex existing local mirrors offline.)
- Leave any legacy `index/index.db` in place until rollback is no longer needed; `0.2.0`
  does not overwrite it.
- Do **not** run `0.2.0` against a separate legacy root unless you intend to migrate it;
  keep the legacy root isolated if it remains pinned to `0.1.0`.

### 6. Verification

`check_clients.py` cannot confirm every root in one run. What it can bind depends on how
each surface is reached, so step 6 is three runs, each with its own best attainable exit:

| Case | What the tool binds | Best exit | Manual check that remains |
|---|---|---|---|
| `local`: UI or HTTP on loopback, checked on the same Linux host with `--ui-url`/`--http-url` and `--pid` | each answer's connection to the PID, and so the live version to the process root | `0` | none |
| `hosted`: an HTTPS endpoint reached through a proxy or from another machine | the endpoint's version only; no local process can be tied to a public name | `3` | run the `local` case on the server host, then confirm the proxy forwards to that listener |
| `stdio`: Claude Code, Claude Desktop, Cursor, Codex | nothing; the capture's version and the PID's root are checked separately | `3` | confirm the PID is the client's child and the capture is from that session |

Exit `1` in any case is a concrete finding and is never a pairing question. On macOS and
other hosts without `/proc`, the `local` case also ends with exit `3`.

**Local services (exit `0` attainable).** On the host that runs `exograph ui` or
`exograph serve --http`, with `UI_PID` and `HTTP_PID` set to the PIDs of the two servers
you started in step 4:

```sh
python3 scripts/client-versions/check_clients.py \
  --intended-release 0.2.0 \
  --intended-root "$HOME/exograph" \
  --binary "$EXO_NEW" \
  --ui-url http://127.0.0.1:4747 \
  --ui-token-env EXOGRAPH_UI_TOKEN \
  --pid ui="$UI_PID" \
  --http-url http://127.0.0.1:8080/mcp \
  --http-token-env EXOGRAPH_HTTP_TOKEN \
  --pid http="$HTTP_PID"
```

Exit `0` needs `root_identity_verified_live: true` and `pairing_trust: connection_bound`
for both targets, and no assistant config in that home (an active stdio client keeps the
run at `3`, see below). `unbound_live_evidence` with `listener_suggested` means the PID
listens on that address but was not seen answering: another process shares the listener,
or it was replaced during the run. Give the PID of the process that answers and run again.

**Hosted HTTP (exit `3` at best).** From outside, only the endpoint's version is observable:

```sh
python3 scripts/client-versions/check_clients.py \
  --intended-release 0.2.0 \
  --intended-root "$HOME/exograph" \
  --binary "$EXO_NEW" \
  --http-url https://memory.example.org/mcp \
  --http-token-env EXOGRAPH_HTTP_TOKEN
```

Expect `Observed live` equal to `--intended-release` and the flag
`unobservable_live_root`. If the endpoint closed a connection and the probe had to
reconnect, `unbound_live_evidence` stands next to it: nothing shows that one responder
gave every answer. Both are expected here, and the exit is `3` either way. To confirm the
root, run the local case on the server host against the loopback address the server binds,
and check by hand that the proxy in front of it forwards the public name to that address.
Adding `--pid http=<pid>` to a run against the public name does not help: it stays
`unobservable_live_root`.

**Stdio assistants (exit `3` at best).** For each client, save its `status` answer as in
the [manual fallback](#manual-fallback-for-clients-without-introspection) and pass it with
the PID of its `exograph serve` child (here `STATUS_JSON` is the saved file and `SERVE_PID`
that PID):

```sh
python3 scripts/client-versions/check_clients.py \
  --intended-release 0.2.0 \
  --intended-root "$HOME/exograph" \
  --binary "$EXO_NEW" \
  --live-status claude-code="$STATUS_JSON" \
  --pid claude-code="$SERVE_PID"
```

Expect `Observed live` equal to `--intended-release`, `Configured root` and `Observed root`
equal to `Intended root` (shown as `live unverified`), and no flag beyond
`uncorrelated_stdio_evidence`. Then do the two manual checks of the fallback's item 5. A
client you did not capture stays `unobservable_instance`.

In every run, also confirm:
- `Installed binary` matches `--intended-release`, is executable, has no `source_build` or
  `path_shadowing` flags (and matches `--expected-sha256` if supplied).
- `Configured cmd` of every client points to `"$EXO_NEW"` (not a source build or old path).
- Zero `stale_process`, `version_mismatch`, `conflicting_live_evidence`,
  `identity_mismatch`, `root_mismatch`, `probe_incomplete`, or `inaccessible_remote` flags.
- In each client's live `status` output, `totals.behind` drops to `0` once reindexing
  completes and no repository reports an unexpected `sync_error`.

### 7. Rollback (including a separate legacy root)

Choose the rollback path that matches whether you want to preserve notes written after the
upgrade:

#### Option A: Keep notes written under 0.2.0 (in-place binary rollback)

`0.1.0` reads notes written by `0.2.0`, and `0.2.0` left `index/index.db` untouched.

1. Gracefully quit all assistants and stop `exograph ui` and `exograph serve --http`.
   (Note: `0.1.0` has no web UI.)
2. Reinstall `0.1.0`:
   ```sh
   # If installed via Homebrew (tap only carries the latest version):
   # brew uninstall exograph
   curl -fsSL https://github.com/bigthonk/exograph/releases/download/v0.1.0/install.sh | sh
   EXO_OLD="$HOME/.local/bin/exograph"
   ```
3. Confirm `"$EXO_OLD" --version` reports `exograph 0.1.0`. If any client still points to a
   different binary path (such as Homebrew), update it manually.
4. Refresh the `0.1.0` SQLite index over the notes written since the upgrade using the
   verified `0.1.0` executable path:
   ```sh
   "$EXO_OLD" sync --root "$HOME/exograph" --no-fetch
   ```
5. Restart your assistants and HTTP server, then verify rollback with:
   ```sh
   python3 scripts/client-versions/check_clients.py \
     --intended-release 0.1.0 \
     --intended-root "$HOME/exograph" \
     --binary "$EXO_OLD"
   ```
   This run reads disk and config only, so it ends with exit `3`. Add the evidence of
   [step 6](#6-verification) for each surface; its table says which exit each can reach.

#### Option B: Restore the pre-upgrade snapshot or switch back to a separate legacy root

Use this if you want the exact pre-upgrade root state (this discards any notes written to
the upgraded root after the backup) or if you kept a separate legacy root untouched.

1. Gracefully quit all assistants and stop all Exograph servers.
2. Reinstall `0.1.0` as in Option A and confirm `"$EXO_OLD" --version` says `exograph 0.1.0`.
3. Either:
   - **Restore snapshot:** set `BACKUP_DIR` explicitly to the private backup folder printed
     in Step 2. Every step is `&&`-chained so that a missing backup or an already-existing
     destination stops before moving anything:
     ```sh
     BACKUP_DIR="$HOME/exograph-backup-before-upgrade.<replace-with-your-dir>"
     FAILED_DIR="$HOME/exograph-failed-0.2.0"
     test -f "$BACKUP_DIR/memory/exograph.toml" && \
       test ! -e "$FAILED_DIR" && \
       mv "$HOME/exograph" "$FAILED_DIR" && \
       cp -RLp "$BACKUP_DIR/memory" "$HOME/exograph" && \
       test -f "$HOME/exograph/exograph.toml"
     ```
   - **Switch back to the separate legacy root:** leave the upgraded root aside for
     inspection and manually point each client's `--root` (and hosted server `--root`)
     back to the separate legacy root (for example, `$HOME/exograph-legacy`).
4. Restart your assistants and HTTP server, then verify with `check_clients.py` targeting
   `--intended-release 0.1.0`, `--binary "$EXO_OLD"`, and `--intended-root "$HOME/exograph-legacy"`
   (or the restored root) so every client's opaque `configured_root_identity` shows the
   expected root and `0.1.0` binary. As in [step 6](#6-verification), a live root is
   confirmed only for a local service with `--pid`; for stdio clients the manual checks remain.

---

## Testing

Issue [#920](https://github.com/bigthonk/exograph/issues/920) scopes this change to
read-only operational upgrade verification under `scripts/client-versions/` with no
changes to Exograph's memory/retrieval engine and explicitly specifies no paid model calls
or `eval/` benchmark changes. Correctness is verified by the deterministic local and
disposable-home smoke suite below:

```sh
python3 scripts/client-versions/check_clients_test.py
```

To require the real-binary `install.sh` + `exograph init` + live `serve --http` + live
`ui` + live `serve` stdio smoke test (instead of skipping if no `exograph` binary is
built/installed):

```sh
EXOGRAPH_SMOKE_BIN=/path/to/exograph \
  python3 scripts/client-versions/check_clients_test.py --require-real-binary
```
