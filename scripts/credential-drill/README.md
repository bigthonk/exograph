# Hosted credential rotation drill

Rehearse rotating one short-lived hosted Exograph client credential without
interrupting peer clients. The drill always runs on a fresh disposable root and
a loopback `exograph serve --http 127.0.0.1:0` server with an isolated `HOME`.
It never connects to a real service and never prints tokens or private canaries.

Requires Python 3.9+, `git`, and the release `exograph` binary (0.2.0 or later).
No third-party Python packages and no model calls are used.

Only a trusted release executable run directly is supported: `--binary` (or
`$EXOGRAPH`) must name the `exograph` program itself, not a wrapper script or
launcher around it. See [Limitations](#limitations).

## Run the drill

From the repository root:

```sh
python3 scripts/credential-drill/drill.py
```

By default, `--binary` checks `$EXOGRAPH`, `exograph` on `PATH`,
`~/.local/bin/exograph` (the default `install.sh` target, which non-login SSH
shells may omit from `PATH`), and local builds under `rattle/rust/target/`.
Pass `--binary` explicitly to test a specific build:

```sh
python3 scripts/credential-drill/drill.py --binary ~/.local/bin/exograph --expires 1h
```

| Option | Default | Meaning |
|---|---|---|
| `--binary PATH` | auto-resolved | Executable `exograph` binary to rehearse |
| `--expires DURATION` | `1h` | Short-lived credential duration (`30s`–`3650d`, e.g. `5m`, `1h`, `24h`) |
| `--timeout SECONDS` | `10` | Per-request HTTP timeout (up to `300`); `note_append` writes always get at least `40` seconds because writes may wait up to 30 seconds for the root's write lock (`docs/CONTRACT.md` §7.4) |
| `--index-wait SECONDS` | `30` | Max wait per indexed lookup during baseline, cross-client, and post-revocation checks (up to `300`); each search request is capped to the remaining deadline |

There are intentionally no `--url`, `--root`, or `--token` options: the drill
refuses any flag that tries to target a live host or pass a raw credential.

## How this fits the existing hosted workflow

Use this drill alongside the [self-hosted quickstart](../../docs/GUIDE.md#self-hosted-quickstart),
[`examples/hosted-team/`](../../examples/hosted-team/README.md), and
[`examples/hosted-smoke/`](../../examples/hosted-smoke/README.md):

1. **Before rotating a client credential in production**, run this drill against
   the same `exograph` release binary you deploy on the host. Confirm `verdict`
   is `pass`, `server_version` (from authenticated MCP `status`, not just
   `exograph --version`) matches the expected release, and `cleanup.temp_removed`
   is `true`.
2. **When rotating on the real host**, mirror the exact overlap order rehearsed
   here:
   1. Issue the replacement credential with `--expires` while the previous one
      is still live, so that both work during the overlap. Keep the issuance
      output out of the terminal and out of logs: it holds the token. Write
      only the token into a staged `0600` file in the destination directory,
      `fsync` it, and publish it atomically to a new destination path without
      overwriting an existing file. Delete the raw issuance output only after
      that has succeeded; if it fails, keep the output in a private `0600`
      file so that the credential's `id` can still be read and revoked. This
      drill does not run or test these host steps.
   2. Verify the replacement client over authenticated MCP `status`
      (`{"verbosity": "detailed"}`): check `server.identity_trust == "credential"`,
      `server.version`, `server.chain`, `author.owners`, `server.vaults`, and
      `server.write_vaults` (confirming team visibility and that private
      `person/*` vaults stay out of reach).
   3. Perform a real cross-client lookup (replacement writes to the shared team
      vault; a peer client searches and reads the exact line ID and author).
   4. Only after steps 2–3 pass, retire the previous credential:
      ```sh
      exograph credential revoke --root <root> <old_id>
      exograph credential list --root <root>
      ```
   5. Confirm the old credential (including any still-open session) returns HTTP
      `401` while peer clients remain uninterrupted on their existing sessions
      and can still open fresh sessions.
3. For a remote deployment behind a TLS reverse proxy, follow up with
   [`examples/hosted-smoke/smoke.py`](../../examples/hosted-smoke/README.md)
   to verify TLS, `Host` enforcement, and `Mcp-Session-Id` forwarding across
   your proxy.

## What the drill verifies

The drill creates a synthetic schema-2 root (`organisation = "drill"`,
`person:dana`, `person:omar`, `agent:builder` and `agent:reviewer` owned by
`team:engineering` with `ceiling = ["org", "team"]`) and runs eight ordered
phases:

| Phase | What it checks |
|---|---|
| `setup` | Creates a `0700` temp workspace and `0600` config; issues baseline credentials via `exograph credential issue --expires` (verifying token-to-ID binding, requested chain, `state == "live"`, strict future RFC 3339 expiry, `0700` `credentials/` dir and `0600` regular root metadata file `<= 64 KiB` without raw tokens, and no secret/suffix leaks in diagnostics); stores every token in an inode- and exact-byte SHA-256-bound `0600` temp file; starts loopback `exograph serve --http`; verifies unauthenticated `/mcp` returns a complete Exograph `401` Bearer refusal before sending any token |
| `baseline` | Seeds a private canary in `person/dana` (confirmed indexed by `person:dana`); opens MCP sessions for `builder_old` and `reviewer`; verifies consistent `server.version`, writes to `team/engineering`, and confirms `reviewer` finds and reads the line |
| `issue_replacement` | Issues `builder_new` via `exograph credential issue --expires`; verifies ID uniqueness across every role, strict future RFC 3339 expiry, and that `exograph credential list` has no duplicate IDs, matches issuance metadata, has consistent state/expiry/revoked fields, and reports `builder_old`, `builder_new`, and `reviewer` as `live` without leaking tokens |
| `verify_replacement` | Opens a fresh session for `builder_new` before retiring `builder_old`; checks complete `status(verbosity="detailed")` for `server.version`, `identity_trust`, chain, `author.owners`, and vault scope; reads the pre-rotation team note; verifies complete `person/dana` `not_found` refusals disclose no private canary and match a nonexistent note, and that unscoped and explicitly vault-scoped searches return 0 hits; the unscoped search must list exactly the vaults the client can read (a vault outside that set is a `boundary_breach`, a readable vault left out is `search_scope_incomplete`, which is missing data) and the search scoped to `person/dana` must list none; verifies `builder_new` gets HTTP `404` on `builder_old`'s and `reviewer`'s session IDs; confirms `builder_old` is still active during overlap |
| `cross_client_lookup` | `builder_new` appends an observation to `team/engineering`; `reviewer` (on its existing session) searches (verifying every returned hit belongs to `team/engineering` and that the matched `line_id` lives in the expected note with matching author) and reads the exact line ID, checksum, text hash, and author/owner; `reviewer` replies and `builder_new` performs the same search, note-path, author, checksum, and text-hash verification in reverse |
| `revoke_previous` | Runs only if every prior phase passed. Confirms `builder_old`, `builder_new`, `reviewer` and `seed_owner` all have sufficient remaining lifetime both before and after an immediate open-session ping of `builder_old` (if any of them is within 5 seconds of expiry, nothing is revoked), keeps that session open, runs `exograph credential revoke` (validating strict RFC 3339 `revoked` timestamp), and checks `exograph credential list` reports `builder_old` `revoked` while `builder_new`, `reviewer`, and `seed_owner` remain cleanly `live` |
| `verify_post_revocation` | Verifies the inode- and exact-byte SHA-256-bound `builder_old` token file is unchanged, then sends a request on `builder_old`'s still-open session and a fresh `initialize` — both must get a complete Exograph `401` Bearer refusal before natural expiry without restarting the server (an HTTP `200` counts as "still accepted" only when it is a complete, well-formed answer; a partial or malformed one is missing data); confirms `reviewer` stays on the same `Mcp-Session-Id`, preserves private boundaries, and appends a post-revocation observation; opens distinct fresh independent sessions for both `builder_new` and `reviewer`, closes them cleanly, and re-verifies both original sessions still answer; repeats the private boundary check for `builder_new`; confirms `builder_new` reads both the historical `builder_old` line (author preserved) and `reviewer`'s new observation; last of all, after both fresh sessions are closed, requires `reviewer`'s original session to answer once more |
| `cleanup` | Always runs in `finally:` (including on exceptions and `SIGINT`/`SIGTERM`/`SIGHUP`): refreshes and validates final on-disk credential states without suppressing contradictions or security failures (a revocation the drill confirmed is held against the final listing even when a later phase was inconclusive), runs a final live ping on `builder_old` before closing sessions when the drill failed pre-revocation, closes live sessions only if the spawned server is still alive, stops the server (`SIGTERM` then `SIGKILL` fallback), independently performs non-blocking shreds of original single-link `0600` token files through a descriptor of the directory they were created in (never overwriting substituted, hard-linked, or non-regular targets, never touching a directory that was put in that directory's place, and flagging incomplete cleanup if any external hard link retains the token), removes the temp workspace, and verifies nothing remains |

## Exit codes, missing data vs. negative results, and recovery

Standard output is one JSON report (`schema: "exograph-credential-drill/1"`);
standard error prints one progress line per phase. Normal reports include
`credentials` (IDs, chains, states, RFC 3339 `expires`, and `expires_in_seconds`
— never tokens), `phases`, `recovery`, and `cleanup`. Exceptional early-exit
reports (`invalid_arguments` on bad CLI flags, or `secret_leak_detected` if the
output safety guard ever blocks a report) use the same top-level keys with
sanitized empty `credentials: {}` and `phases: []`, plus a `failure` object.

| Exit | Verdict | `outcome_class` | Meaning |
|---|---|---|---|
| `0` | `pass` | `verified` | Full rotation verified and disposable workspace removed |
| `1` | `fail` | `negative` | Complete, trustworthy evidence disproved an invariant (e.g. `replacement_refused`, `wrong_owner`, `wrong_identity`, `boundary_breach`, `old_session_still_open`, `reviewer_interrupted`, `contradictory_credential_state`, `contradictory_final_state`) |
| `2` | `invalid_arguments` | `negative` | Bad or disallowed CLI flag |
| `3` | `inconclusive` | `missing_data` | Missing, incomplete, or unavailable data (e.g. missing binary, missing `server.version`, `stale_index` timeout, `partial`/`cut`/`truncated` or non-boolean completeness flags on status/read/search/error/401 responses, missing required fields, unreadable credential file skipped by `credential list`, token file tampering, server exit/shutdown timeout, transport timeout, unexpected internal error) |
| `130` | `inconclusive` | `missing_data` | Interrupted by `SIGINT`, `SIGTERM`, or `SIGHUP` |

Missing or incomplete data is never treated as a pass and never triggers
revocation of the previous credential. Confirmed security failures (such as a
detected secret leak or access-boundary breach) take precedence over earlier
missing-data outcomes. Every HTTP answer received by an agent client is
scanned for registered private canaries and tokens before its shape or
completeness is checked, and so is every decoded tool result, including members
such as `_meta`; a disclosure in a partial or malformed answer is still a
`boundary_breach`. A `401` counts as a refusal only with the release's own
challenge, one `WWW-Authenticate: Bearer` header and nothing after the scheme;
any other challenge is missing data. If the final credential listing
contradicts a revocation the drill had confirmed, the verdict is `fail`
(`contradictory_final_state`) and `recovery.previous_credential_retired` is
`null`: the report then gives no assurance that the credential was retired.
When a cleanup check fails, `recovery.steps` names what was left behind (a
token file and its inode, the server's pid, or the temporary path) and what to
do about each. Recovery advice recommends
retiring an unverified replacement only when a fresh final listing and a final
authenticated check of the previous session both confirm it is still live and
unexpired, and always instructs operators to verify live continuity on the real
host first. Before printing, an output guard scans the serialized report and
stderr lines for token patterns and registered secret canaries and withholds
the report if any match is ever detected.

## Limitations

- **Disposable loopback server only.** The drill does not test TLS certificates,
  reverse-proxy `Host`/`Authorization`/`Mcp-Session-Id` forwarding, proxy
  response caching, or external secret managers. Use `examples/hosted-smoke/smoke.py`
  for live proxy verification.
- **Local loopback trust model, release binary only.** The drill starts
  `--binary` itself, takes the loopback address from the first serving line
  in that process's output, and stops sending requests once it sees that
  process exit. It does not check that the listening socket is owned by that process,
  so a wrapper that prints an address before or instead of its child's, or
  another local process on that port, is not detected. Run the trusted release
  executable directly; wrappers and launchers are unsupported and untested.
  Loopback HTTP on a shared host still relies on OS isolation of the local
  machine.
- **No real-service rotation.** By design the drill never modifies a real root,
  real credentials, or production config. Disposable IDs in recovery text are
  placeholders for real IDs from `exograph credential list --root <root>`.
- **Expiry check verifies future RFC 3339 timestamps, not wall-clock expiration.**
  The drill checks that `--expires` yields valid future RFC 3339 timestamps
  consistent between issuance and listing and reports remaining lifetimes,
  rather than sleeping until a credential naturally expires.
- **Single-host, low-concurrency rehearsal.** It does not stress rate limits
  (`429`), session caps, or concurrent multi-writer contention.
- **Credential exchange (`/credential/exchange`) is not rehearsed here.** Only
  operator-issued credentials (`exograph credential issue` / `list` / `revoke`)
  are exercised.

## Tests

```sh
python3 scripts/credential-drill/drill_test.py -v
```

The colocated suite runs the real `exograph` binary in isolated temporary
homes. It covers these cases and no others:

- **Pass:** a full rotation through the command line, all eight phases.
- **Replacement:** refused with `401`; an incomplete `401`; wrong agent owner;
  wrong identity chain; reported `revoked` at issuance; expired during the last
  ping of the previous session, with no revoke run.
- **Previous credential after revocation:** still-open session accepted; token
  file contents swapped; revoke and list timestamps that disagree; refusals
  with a malformed challenge; a `200` that is partial, lacks its text or has
  text that differs; a final listing that shows it live again after a lookup
  timeout.
- **Reviewer:** its credential revoked by mistake; a fresh session given the
  same session id; its original session dropped when the fresh reviewer
  session, or the fresh builder session, is closed.
- **Access boundary:** a ceiling widened to `person`; the canary in a team
  search answer, in a `not_found` refusal, in `_meta`, in a partial answer and
  beside the JSON-RPC result; an unscoped search that lists no vault, too few
  vaults or a foreign vault; a private read served to the replacement after
  revocation.
- **Missing data:** a partial tool error on `status`; `status` without
  `server.version`; a credential metadata file over 64 KiB; a search that
  never becomes ready.
- **Credential metadata:** the file replaced by a symbolic link, which is a
  negative result.
- **Token files:** an appended byte; a hard link to the token; an unrelated
  file linked at the token's path; a FIFO at the token's path; the token
  directory replaced by a symbolic link to a directory with same-name files.
- **Cleanup and recovery:** the server killed before verification; a secret in
  the output of the final listing after an inconclusive phase; an exception in
  the middle of a phase; a retained hard link, with the step that finds it; the
  remediation text for a server that did not stop and a workspace that was not
  removed (text only, no such run).
- **Command line:** `--url`, `--root` and `--token` refused; invalid
  `--expires`, `--timeout` and `--index-wait` values.
- **Timestamps:** strict RFC 3339 parsing.

Every drill that the suite runs inside the test process also asserts that no
token, token suffix or private canary appears in the report or on standard
error; the run through the command line asserts that no token pattern appears
in its output.

Not covered by a test: interrupts (`SIGINT`, `SIGTERM`, `SIGHUP`), a server
that will not stop, a missing binary, a credential file that
`credential list` skips, duplicate credential ids, and non-boolean
completeness flags. The code handles each, but nothing here proves it.
