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
| `--timeout SECONDS` | `10` | Per-request HTTP timeout (up to `300`) |
| `--index-wait SECONDS` | `30` | Max wait for index visibility during cross-client lookup (up to `300`) |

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
   1. Issue the replacement credential with `--expires`:
      ```sh
      exograph credential issue --root <root> --as agent:<name> --for person:<owner> --expires <duration>
      ```
      Write the returned token straight into a private `0600` file or secret
      manager; never print it into logs or chat.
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
| `setup` | Creates a `0700` temp workspace and `0600` config; issues baseline credentials via `exograph credential issue --expires`; stores every token in a `0600` temp file; starts loopback `exograph serve --http`; verifies unauthenticated `/mcp` returns Exograph's `401` before sending any token |
| `baseline` | Seeds a private canary in `person/dana` (confirmed indexed by `person:dana`); opens MCP sessions for `builder_old` and `reviewer`; verifies `builder_old` writes to `team/engineering` and `reviewer` finds and reads it |
| `issue_replacement` | Issues `builder_new` via `exograph credential issue --expires`; verifies a distinct ID, valid expiry timestamp, and that `exograph credential list` reports both old and new credentials `live` without leaking tokens |
| `verify_replacement` | Opens a fresh session for `builder_new` before retiring `builder_old`; checks `status(verbosity="detailed")` for `identity_trust`, chain, `author.owners`, and vault scope; reads the pre-rotation team note; verifies `person/dana` returns `not_found` indistinguishable from a nonexistent note and 0 search hits; verifies `builder_new` gets HTTP `404` on `builder_old`'s and `reviewer`'s session IDs; confirms `builder_old` is still active during overlap |
| `cross_client_lookup` | `builder_new` appends an observation to `team/engineering`; `reviewer` (on its existing session) searches and reads the exact line ID, checksum, and author/owner; `reviewer` replies and `builder_new` searches and reads it back |
| `revoke_previous` | Runs only if every prior phase passed. Keeps `builder_old`'s MCP session open, runs `exograph credential revoke`, and checks `exograph credential list` reports `builder_old` `revoked` while `builder_new`, `reviewer`, and `seed_owner` remain `live` |
| `verify_post_revocation` | Sends a request on `builder_old`'s still-open session and a fresh `initialize` — both must get Exograph's `401` without restarting the server; confirms `reviewer` stays on the same `Mcp-Session-Id`, preserves private boundaries, and appends a post-revocation observation; confirms `builder_new` reads both the historical `builder_old` line and `reviewer`'s new observation |
| `cleanup` | Always runs in `finally:` (including on exceptions and signals): closes remaining sessions, stops the server cleanly with `SIGTERM`, shreds and unlinks every `0600` token file, removes the temp workspace, and verifies nothing remains |

## Exit codes, missing data vs. negative results, and recovery

Standard output is one JSON report (`schema: "exograph-credential-drill/1"`);
standard error prints one progress line per phase. Every report includes
`credentials` (IDs, chains, states, RFC 3339 `expires`, and `expires_in_seconds`
— never tokens) and `recovery` (whether `previous_credential_retired` is `true`,
`false`, or `null`, plus explicit operator steps on any failure).

| Exit | Verdict | `outcome_class` | Meaning |
|---|---|---|---|
| `0` | `pass` | `verified` | Full rotation verified and disposable workspace removed |
| `1` | `fail` | `negative` | Complete, trustworthy evidence disproved an invariant (e.g. `replacement_refused`, `wrong_owner`, `wrong_identity`, `boundary_breach`, `old_session_still_open`, `reviewer_interrupted`) |
| `2` | `invalid_arguments` | `negative` | Bad or disallowed CLI flag |
| `3` | `inconclusive` | `missing_data` | Missing, incomplete, or unavailable data (e.g. missing binary, `stale_index` timeout, `partial`/`cut`/`truncated` response, unreadable credential file skipped by `credential list`, transport timeout, unexpected internal error) |
| `130` | `inconclusive` | `missing_data` | Interrupted by `SIGINT` or `SIGTERM` |

Missing or incomplete data is never treated as a pass and never triggers
revocation of the previous credential. Before printing, an output guard scans
the serialized report and stderr lines for token patterns and registered secret
canaries and withholds the report if any match is ever detected.

## Limitations

- **Disposable loopback server only.** The drill does not test TLS certificates,
  reverse-proxy `Host`/`Authorization`/`Mcp-Session-Id` forwarding, proxy
  response caching, or external secret managers. Use `examples/hosted-smoke/smoke.py`
  for live proxy verification.
- **No real-service rotation.** By design the drill never modifies a real root,
  real credentials, or production config.
- **Short-lived expiry check is structural, not wall-clock expiration.** The
  drill verifies that `--expires` produces valid future RFC 3339 expiry
  timestamps and reports remaining lifetimes, rather than sleeping until a
  credential naturally expires.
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
unaffected reviewer interruption detection, private access boundary breaches,
missing-data vs. negative-result classification, `0600`/`0700` token file modes,
secret canary absence, cleanup on mid-drill exceptions, and CLI rejection of
real-service flags.
