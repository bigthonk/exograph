# Check a worker's hosted access before connecting it

A read-only adapter may still hold a credential that can write. The
[hosted smoke check](../../examples/hosted-smoke/README.md) can check connectivity
without writing. Its `pass_read_only` describes the check it ran. The `reader`
role in `status` describes the index lease. Neither limits the credential.

Use Python 3.9+ from this checkout. In a private folder outside the repository,
write the intended access to `policy.json`. Get it from the approved worker setup,
independently of what the server reports. For example, this worker must read one
team vault and must have **no** write access anywhere.

```json
{
  "organisation": "smoke",
  "chain": ["person:ben", "agent:smoke-reader"],
  "required_reads": ["team/smoke"],
  "allowed_writes": []
}
```

All four fields are required. The organisation and ordered chain must match
exactly. List exact vault IDs once per list. Extra reads are outside this check.
`allowed_writes` is an upper bound across **all** vaults, including personal and
organisation vaults. Listing a vault there permits write access without requiring it.

From the repository root, use the same trusted HTTPS endpoint, credential
reference and adapter intent as the worker. Set `POLICY` to the private file's
path. Use `env:WORKER_TOKEN` for an already populated variable or `file:PATH`
for a regular file readable only by its owner (mode 600). Never put a token on
the command line, in the policy or in a support request.

```sh
python3 -B scripts/access-audit/audit.py --policy "$POLICY" --adapter read-only \
  --url https://memory.example.org/mcp --token env:WORKER_TOKEN
```

For a private CA, add `--ca-file PATH`. The command reuses the smoke client's
TLS checks, token handling and direct connection. It follows no redirects.
It checks for Exograph's refusal of an anonymous ping before sending the
credential, opens a fresh MCP session, calls only `status`, closes the session
and checks closure with a ping. The service can record activity as usual.
No policy names go over the wire. No note is read or written.

## Read the JSON and exit code

The report uses **one-based positions** in `required_reads` for `missing_reads`
and `writable_reads`. For the example, `writable_reads: [1]` means the server
says the credential can write the team vault. `write_count` counts all reported
write vaults. `unexpected_writes` counts those outside the allowlist. Names,
URLs, paths, tokens, sessions and raw errors stay out of the report. Treat
`null` as unknown. An empty list or zero is a measured result.

| Exit | Result | What to do |
| --- | --- | --- |
| 0 | `match` | Check warnings. Even explicitly permitted writes trigger a warning for a read-only adapter. |
| 1 | `mismatch` | Stop. Check the organisation and chain, missing reads and unexpected writes with the owner. Reach is withheld for a different identity. |
| 2 | `invalid_input` | Check arguments, policy, HTTPS URL, CA and private credential reference. |
| 3 | `unverified` | Stop. Check for interruption, transport errors, authentication and session cleanup. Retry with a complete credential-backed status. A refused token may be expired, revoked or unknown. |

`--adapter read-only` or `--adapter read-write` records declared intent.
`adapter_enforcement` stays unverified. The command cannot see which settings
a worker loaded, prove a write would succeed or guarantee future permissions.
Only an authenticated `identity_trust: credential` response counts. A local
`exograph call` self-report cannot verify the hosted worker. An unavailable
write list never establishes read-only access.

[Version 2](../../docs/CONTRACT.md#73-who-reaches-what) grants team reads and
writes together. For a strict no-write policy, keep a write-capable credential
away from the worker and review the vault boundary with the owner. An absent
read says nothing about whether that vault exists. This check covers vault
access only, not indexed code or repository isolation.

## Reproduce offline

With Git and OpenSSL installed, run these commands from the repository root.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 -B scripts/access-audit/test_audit.py -v
```

Set `EXOGRAPH_BINARY` for another build. The tests use isolated homes, the
disposable hosted smoke service and its loopback TLS proxy. They also pass
a real local status through the proxy and simulate incomplete replies.
