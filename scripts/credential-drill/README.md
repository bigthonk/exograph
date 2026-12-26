# Hosted credential rotation drill

Rehearse rotating one short-lived hosted Exograph client credential without
interrupting peer clients. The drill always runs on a fresh disposable root and
a loopback `exograph serve --http 127.0.0.1:0` server with an isolated `HOME`.
It never connects to a real service and never prints tokens or private canaries.

Requires Python 3.9+, `git`, and the release `exograph` binary (0.2.0 or later).
No third-party Python packages and no model calls are used.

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
   1. Issue the replacement credential with `--expires`, persist only the token
      into a private `0600` file (or secret manager) before removing the JSON
      response file, and print only an allowlist of non-secret metadata:
      ```sh
      (
        set -eu
        umask 077
        token_file="/run/secrets/exograph-builder-new.token"   # replace with your private 0600 path
        tmp=$(mktemp)
        trap 'rm -f "$tmp"' EXIT
        exograph credential issue --root <root> --as agent:<name> --for person:<owner> --expires <duration> > "$tmp"
        python3 - "$tmp" "$token_file" <<'PY'
      import json, os, sys
      with open(sys.argv[1], "r", encoding="utf-8") as f:
          data = json.load(f)
      fd = os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
      with os.fdopen(fd, "w", encoding="ascii") as out:
          out.write(data["token"] + "\n")
      safe = {k: data.get(k) for k in ("id", "ref", "chain", "state", "created", "expires")}
      print(json.dumps(safe, indent=2))
      PY
      )
      ```
   2. Verify the replacement client over authenticated MCP `status`
      (`{"verbosity": "detailed"}`): check `server.identity_trust == "credential"`,
      `server.chain`, `author.owners`, `server.vaults`, and `server.write_vaults`
      (confirming team visibility and that private `person/*` vaults stay out of
      reach).
   3. Perform a real cross-client lookup (replacement writes to the shared team
      vault; a peer client searches and reads the exact line ID and author).
   4. Only after steps 2–3 pass, retire the previous credential:
      ```sh
      exograph credential revoke --root <root> <old_id>
      exograph credential list --root <root>
      ```
   5. Confirm the old credential (including any still-open session) returns HTTP
      `401` while peer clients remain uninterrupted on their existing sessions.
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
| `setup` | Creates a `0700` temp workspace and `0600` config; issues baseline credentials via `exograph credential issue --expires` (verifying token-to-ID binding, requested chain, strict future RFC 3339 expiry, and `0600` root metadata without raw tokens); stores every token in an inode- and SHA-256-bound `0600` temp file; starts loopback `exograph serve --http`; verifies unauthenticated `/mcp` returns Exograph's `401` before sending any token |
| `baseline` | Seeds a private canary in `person/dana` (confirmed indexed by `person:dana`); opens MCP sessions for `builder_old` and `reviewer`; verifies `builder_old` writes to `team/engineering` and `reviewer` finds and reads it |
| `issue_replacement` | Issues `builder_new` via `exograph credential issue --expires`; verifies ID uniqueness across every role, strict future RFC 3339 expiry, and that `exograph credential list` has no duplicate IDs, matches issuance metadata, and reports `builder_old`, `builder_new`, and `reviewer` as `live` without leaking tokens |
| `verify_replacement` | Opens a fresh session for `builder_new` before retiring `builder_old`; checks complete `status(verbosity="detailed")` for `identity_trust`, chain, `author.owners`, and vault scope; reads the pre-rotation team note; verifies complete `person/dana` `not_found` refusals match a nonexistent note and that both unscoped and explicitly vault-scoped searches return 0 hits and well-formed `vaults` excluding `person/dana`; verifies `builder_new` gets HTTP `404` on `builder_old`'s and `reviewer`'s session IDs; confirms `builder_old` is still active during overlap |
| `cross_client_lookup` | `builder_new` appends an observation to `team/engineering`; `reviewer` (on its existing session) searches (verifying every returned hit's vault and exact target note path) and reads the exact line ID, checksum, text hash, and author/owner; `reviewer` replies and `builder_new` performs the same search, note-path, checksum, text-hash, and author verification in reverse |
| `revoke_previous` | Runs only if every prior phase passed. Confirms `builder_old` is still unexpired and its open session still answers immediately before revocation, keeps that session open, runs `exograph credential revoke` (validating strict RFC 3339 `revoked` timestamp), and checks `exograph credential list` reports `builder_old` `revoked` while `builder_new`, `reviewer`, and `seed_owner` remain `live` |
| `verify_post_revocation` | Verifies the inode- and SHA-256-bound `builder_old` token file is unchanged, then sends a request on `builder_old`'s still-open session and a fresh `initialize` — both must get Exograph's `401` before natural expiry without restarting the server; confirms `reviewer` stays on the same `Mcp-Session-Id`, preserves private boundaries, and appends a post-revocation observation; confirms `builder_new` reads both the historical `builder_old` line (author preserved) and `reviewer`'s new observation |
| `cleanup` | Always runs in `finally:` (including on exceptions and `SIGINT`/`SIGTERM`/`SIGHUP`): refreshes and validates final on-disk credential states without suppressing contradictions or security failures, closes live sessions only if the spawned server is still alive, stops the server (`SIGTERM` then `SIGKILL` fallback), independently shreds original single-link `0600` token files (never overwriting substituted or hard-linked targets), removes the temp workspace, and verifies nothing remains |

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
| `1` | `fail` | `negative` | Complete, trustworthy evidence disproved an invariant (e.g. `replacement_refused`, `wrong_owner`, `wrong_identity`, `boundary_breach`, `old_session_still_open`, `reviewer_interrupted`, `contradictory_final_state`) |
| `2` | `invalid_arguments` | `negative` | Bad or disallowed CLI flag |
| `3` | `inconclusive` | `missing_data` | Missing, incomplete, or unavailable data (e.g. missing binary, `stale_index` timeout, `partial`/`cut`/`truncated` status, read, search, or error response, missing required fields, unreadable credential file skipped by `credential list`, token file tampering, server exit/shutdown timeout, transport timeout, unexpected internal error) |
| `130` | `inconclusive` | `missing_data` | Interrupted by `SIGINT`, `SIGTERM`, or `SIGHUP` |

Missing or incomplete data is never treated as a pass and never triggers
revocation of the previous credential. Before printing, an output guard scans
the serialized report and stderr lines for token patterns and registered secret
canaries and withholds the report if any match is ever detected.

## Limitations

- **Disposable loopback server only.** The drill does not test TLS certificates,
  reverse-proxy `Host`/`Authorization`/`Mcp-Session-Id` forwarding, proxy
  response caching, or external secret managers. Use `examples/hosted-smoke/smoke.py`
  for live proxy verification.
- **Local loopback trust model.** The drill binds HTTP requests to the spawned
  `exograph serve --http` child process and refuses requests once that child's
  exit is observed, but loopback HTTP on a shared host still relies on OS
  isolation of the local machine.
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

The colocated suite exercises the real `exograph` binary in isolated temporary
homes across: successful rotation and revocation, replacement refused (HTTP 401),
wrong agent owner, wrong identity chain, still-open old session detection,
token-file substitution detection, malformed revocation responses, unaffected
reviewer interruption detection, private access boundary breaches (widened
ceiling, mixed-vault search disclosure, wrong note path), missing-data vs.
negative-result classification (incomplete `status`, incomplete `not_found`
error body, malformed `vaults`, unreadable credential file, stale index,
missing binary), strict RFC 3339 and expiry validation, `0600`/`0700` token
file modes and hard-link shred protection, secret canary absence, cleanup on
mid-drill exceptions and server shutdown timeouts, between-phase interrupts,
peer duplicate-ID and inactive-old-credential recovery safety, unsuppressed
cleanup stderr secret leaks, contradictory final cleanup state detection, and
CLI rejection of real-service or oversized flags.
