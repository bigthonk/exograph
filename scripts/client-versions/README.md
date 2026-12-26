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

- **Read-only:** never terminates an app or server, never edits client configurations,
  never runs `exograph init`, `sync`, or writes to any memory root.
- **Explicit paths and authorized probes only — no scanning:** reads only the documented
  config file for each client (or explicit `--*-config` overrides), inspects only explicit
  PIDs (`--pid`), and contacts only explicit URLs (`--ui-url`, `--http-url`, or opted-in
  `--probe-configured-remotes`). Never scans filesystems, process tables, or network ports.
- **No credential disclosure:** bearer tokens are passed only by environment variable name
  (`--http-token-env`, `--ui-token-env`) or private file (`--http-token-file`,
  `--ui-token-file`), never as command-line values. Config `env` and `headers` values, URL
  userinfo/queries/fragments, and token shapes are stripped before output.
- **Opaque root identity:** local roots are reported by a deterministic SHA-256 digest
  (`root:<16-hex>`) of their canonical real path, so symlinked paths to the same memory
  match while distinct roots (even with the same `organisation` name) do not — without
  exposing raw filesystem paths.
- **Honest live observation:** a fresh CLI `exograph --version` invocation checks the file
  on disk only; it **cannot** establish the version of an already-running stdio client.
  Unobserved configured instances are explicitly flagged `unobservable_instance` (exit `3`)
  with client-specific manual fallback instructions.

Standard library only (Python 3.9+).

## Quick start

```sh
python3 scripts/client-versions/check_clients.py \
  --intended-release 0.2.0 \
  --intended-root "$HOME/exograph"
```

With authorized UI and HTTP probes, explicit server PIDs, and manual `status` captures
from stdio clients:

```sh
python3 scripts/client-versions/check_clients.py \
  --intended-release 0.2.0 \
  --intended-root "$HOME/exograph" \
  --binary "$HOME/.local/bin/exograph" \
  --ui-url http://127.0.0.1:4747 \
  --ui-token-env EXOGRAPH_UI_TOKEN \
  --http-url https://memory.example.org/mcp \
  --http-token-env EXOGRAPH_HTTP_TOKEN \
  --pid claude-code=12345 \
  --live-status claude-code=/tmp/claude-status.json \
  --json
```

### Exit codes

| Exit | Meaning |
|---|---|
| `0` | All active targets verified clean: live observations match intended release and root |
| `1` | One or more concrete mismatches, stale processes, source builds, wrong roots, missing binaries, or inaccessible/unauthorized remotes |
| `2` | Invalid CLI usage or unreadable explicit input file |
| `3` | No concrete mismatch found, but at least one configured instance is `unobservable_instance` and requires manual verification |

### What is reported per target

For each of **Claude Code**, **Claude Desktop**, **Cursor**, **Codex**, **UI** and
**HTTP**, the report separates:

1. **Intended release** (`--intended-release`)
2. **Installed version** (on-disk binary version, origin, digest, and `PATH` shadowing)
3. **Configured command** (sanitized launch command or endpoint URL, plus on-disk version
   of a local configured command, explicitly marked *disk only, not live*)
4. **Observed live MCP / UI server version** (only populated by an authorized live HTTP
   `initialize` + `status` probe, live UI `/api/session` + `/api/status` probe, or an
   operator-captured live client `status` tool response)
5. **Transport** (`stdio`, `streamable-http`, `sse`, `http-ui`, or `none`)
6. **Opaque root identity** (`root:<16-hex>` for canonical local paths, or
   `remote-status:<16-hex>` when only remote `status` is observable — noting that `status`
   omits the server's local filesystem path)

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
client is flagged `unobservable_instance`:

1. **Claude Code:** In the running session, call Exograph's `status` tool with `{}` (or
   inspect `/mcp`). Verify `server.version`, `server.role` and `server.chain` (expected
   `["person:<you>", "agent:claude-code"]`).
2. **Claude Desktop:** In an open chat, ask Claude Desktop to call Exograph's `status`
   tool with `{}`. Verify `server.version` and `server.chain`. Note that closing the
   window does not always stop the MCP child; use full Quit (`Cmd+Q` on macOS or Quit from
   the app menu).
3. **Cursor:** Check Cursor's MCP settings panel to confirm `exograph` is enabled and
   connected, then ask Cursor to call `status` with `{}` and verify `server.version` and
   `server.chain`.
4. **Codex:** In an active Codex session, ask Codex to call `status` with `{}`. Note that
   `codex mcp get exograph` inspects saved configuration only, not a running session.
5. **Optional capture verification:** Save a client's read-only `status` JSON response
   (keeping private notes/credentials out of shared logs) and pass
   `--live-status <client>=<file>` to `check_clients.py` to verify version parity
   automatically alongside config, binary, and root checks.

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
- Which binary path each client is configured to run (e.g., `~/.local/bin/exograph`,
  Homebrew, `~/.cargo/bin/exograph`, or a checkout source build under `target/`).
- Whether `PATH` shadowing exists (`path_shadowing` flag).

### 2. Backup (including any separate legacy root)

Exograph does **not** auto-commit local vaults to Git, so a Git remote is not a backup of
local notes.

1. Gracefully quit each assistant app and stop any running `exograph ui` or
   `exograph serve --http` server before copying, so no write or SQLite transaction is in
   flight.
2. Back up your primary memory root into a new private directory (`0700`), rejecting
   unexpected symlinks first (the same safety check used in the 0.2.0 release notes):

   ```sh
   (
   set -eu
   memory="$HOME/exograph"
   [ ! -e "$memory" ] || memory="$(cd -P "$memory" && pwd -P)"
   links="$(
     [ -e "$memory" ] || exit 0
     cd "$memory" || exit 1
     [ ! -L exograph.toml ] || [ -f exograph.toml ] || echo ./exograph.toml
     for d in . ./credentials ./index ./mirrors ./vaults ./vaults/person ./vaults/team ./vaults/agent; do
       if [ "$d" = . ] || [ -L "$d" ]; then
         [ -d "$d" ] || echo "$d"
         find -H "$d" -type l ! -path ./exograph.toml ! -path ./credentials ! -path ./index ! -path ./mirrors \
           ! -path ./vaults ! -path ./vaults/person ! -path ./vaults/team ! -path ./vaults/agent || exit 1
       fi
     done
   )"
   if [ -n "$links" ]; then
     printf '%s\n' "Nothing was copied. Unexpected symlinks in $memory:" "$links" >&2
     exit 1
   fi
   backup="$(mktemp -d "$HOME/exograph-backup-before-upgrade.XXXXXX")"
   chmod 700 "$backup"
   cp -RLp "$memory" "$backup/memory"
   echo "Backed up primary root to $backup/memory"
   )
   ```

3. **Separate legacy root:** If you maintain a separate legacy root (for example,
   `$HOME/exograph-legacy` pinned to `0.1.0` while active clients use `$HOME/exograph`, or
   a root you plan to retire), run the same read-only backup loop for that directory too
   into its own private backup folder (for example `$HOME/exograph-legacy-backup.XXXXXX`).
   Keep its `exograph.toml` and `vaults/` untouched until post-upgrade verification passes.

### 3. Install the intended release

Install the release binary without editing clients automatically:

- Release installer:
  ```sh
  curl -fsSL https://github.com/bigthonk/exograph/releases/download/v0.2.0/install.sh | sh
  ```
- Or Homebrew:
  ```sh
  brew update && brew upgrade bigthonk/tap/exograph
  ```
- **Avoid `cargo install exograph` for 0.2.0:** crates.io still serves `0.1.0`, and
  `~/.cargo/bin/exograph` can shadow `~/.local/bin/exograph` on `PATH`.

Check the on-disk binary (`~/.local/bin/exograph --version`) and review whether any client
still points to a hardcoded old path, a checkout source build, or the separate legacy
root. If a client config must change, edit it deliberately using that client's documented
procedure (see [docs/GUIDE.md](../../docs/GUIDE.md#check-the-clients)); never let a
diagnostic tool edit client configs for you.

### 4. Restart clients and servers (manual, graceful)

Because `install.sh` atomically renames the new executable over the old path, any process
started before the install keeps executing the old unlinked inode until restarted.

Restart each surface **manually** (never force-kill an app):

1. **Claude Code:** exit running sessions and start a fresh session.
2. **Claude Desktop:** fully quit the application (`Cmd+Q` / Quit menu) and reopen it.
3. **Cursor:** reload MCP servers in Cursor settings or fully quit and reopen Cursor.
4. **Codex:** end active Codex sessions and start a new session.
5. **UI (`exograph ui`):** stop the running local UI process cleanly (`Ctrl-C` / `SIGTERM`)
   and restart with the new binary and intended `--root`.
6. **Hosted HTTP (`exograph serve --http`):** send `SIGTERM` so in-flight tool calls
   finish within their grace window, then start the service with the new binary and
   intended `--root` (and `--ui` if serving the web UI). Keep bearer tokens in private
   secret stores or environment variables, never in shell history or logs.

### 5. Reindex

`0.1.0` (SQLite index under `<root>/index/index.db` with `index/lease.lock`) and `0.2.0`
(rewrite index under `<root>/index/rattle-v1/` with `index/rattle-v1/sync.lock`) store
their indexes separately inside the same root.

- Notes in `0.2.0` are searchable immediately.
- Code repositories are indexed automatically by the first `0.2.0` server that acquires
  `index/rattle-v1/sync.lock`, or you can reindex explicitly before starting assistants:
  ```sh
  exograph sync --root "$HOME/exograph"
  ```
  (Add `--no-fetch` to reindex existing local mirrors offline.)
- Leave any legacy `index/index.db` in place until rollback is no longer needed; `0.2.0`
  does not overwrite it.
- Do **not** run `0.2.0` against a separate legacy root unless you intend to migrate it;
  keep the legacy root isolated if it remains pinned to `0.1.0`.

### 6. Verification

Run `check_clients.py` against the intended release and intended root, supplying explicit
URLs/token env vars for UI and HTTP and (optionally) explicit PIDs and live `status`
captures from stdio clients:

```sh
python3 scripts/client-versions/check_clients.py \
  --intended-release 0.2.0 \
  --intended-root "$HOME/exograph" \
  --binary "$HOME/.local/bin/exograph" \
  --ui-url http://127.0.0.1:4747 \
  --ui-token-env EXOGRAPH_UI_TOKEN \
  --http-url https://memory.example.org/mcp \
  --http-token-env EXOGRAPH_HTTP_TOKEN
```

Confirm:
- `Installed binary` matches `--intended-release`, is a `release_install` (not
  `source_build`), and has no `path_shadowing`.
- Every active client shows:
  - `Configured cmd` pointing to the intended binary (not a source build or old path)
  - `Root identity` matching `Intended root` (not the separate legacy root)
  - `Observed live` equal to `--intended-release` (via live probe for UI/HTTP, or via the
    [manual fallback](#manual-fallback-for-clients-without-introspection) / `--live-status`
    for stdio clients)
  - No `stale_process`, `version_mismatch`, `root_mismatch`, or `inaccessible_remote` flags
- In each client's live `status` output, check that `totals.behind` drops to `0` once
  reindexing completes and no repository reports an unexpected `sync_error`.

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
   ```
3. Confirm `~/.local/bin/exograph --version` reports `exograph 0.1.0`. If any client still
   points to a different binary path (such as Homebrew), update it manually.
4. Refresh the `0.1.0` SQLite index over the notes written since the upgrade:
   ```sh
   ~/.local/bin/exograph sync --root "$HOME/exograph" --no-fetch
   ```
5. Restart your assistants and HTTP server, then verify rollback with:
   ```sh
   python3 scripts/client-versions/check_clients.py \
     --intended-release 0.1.0 \
     --intended-root "$HOME/exograph" \
     --binary "$HOME/.local/bin/exograph"
   ```

#### Option B: Restore the pre-upgrade snapshot or switch back to a separate legacy root

Use this if you want the exact pre-upgrade root state (this discards any notes written to
the upgraded root after the backup) or if you kept a separate legacy root untouched.

1. Gracefully quit all assistants and stop all Exograph servers.
2. Reinstall `0.1.0` as in Option A.
3. Either:
   - **Restore snapshot:** move the upgraded root aside (for example,
     `mv "$HOME/exograph" "$HOME/exograph-failed-0.2.0"`), then copy the private backup
     back into place with `cp -RLp "$backup/memory" "$HOME/exograph"`, **or**
   - **Switch back to the separate legacy root:** leave the upgraded root aside for
     inspection and manually point each client's `--root` (and hosted server `--root`)
     back to the separate legacy root (for example, `$HOME/exograph-legacy`).
4. Restart your assistants and HTTP server, then verify with `check_clients.py` targeting
   `--intended-release 0.1.0` and `--intended-root "$HOME/exograph-legacy"` (or the
   restored root) so every client's opaque `root_identity` confirms it is back on the
   expected root and `0.1.0` binary.

---

## Testing

Run the local test suite (unit tests, failure-mode demonstrations, credential redaction
checks, and disposable-home installed-release smoke tests):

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
