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
Only an authenticated `identity_trust: credential` response counts. The
`server.agent` name must match the last actor in the chain. A local
`exograph call` self-report cannot verify the hosted worker. An unavailable
write list never establishes read-only access.

[Version 2](../../docs/CONTRACT.md#73-who-reaches-what) grants team reads and
writes together. For a strict no-write policy, keep a write-capable credential
away from the worker and review the vault boundary with the owner. An absent
read says nothing about whether that vault exists. This check covers vault
access only, not indexed code or repository isolation.

## Compare two reviews

For periodic checks, add `--save-observation` to each live audit. Set `REVIEWS`
to a private directory you control outside the checkout (mode 700). Use a
fresh filename each time. These commands assume a POSIX filesystem with
hard links and owner permissions.

```sh
python3 -B scripts/access-audit/audit.py --policy "$POLICY" --adapter read-only \
  --url https://memory.example.org/mcp --token env:WORKER_TOKEN \
  --save-observation "$REVIEWS/before.json"
```

Check the exit code and require `observation_saved: true`. Even a policy
mismatch can provide evidence when the identity matches and both reach
lists are complete. Wrong identity, failed status or unsuccessful session
cleanup cannot. An existing file is never replaced. A successful save means
the file was published without a durability guarantee after power loss.
If you see `observation_cleanup_failed` (exit 3), the new file exists but
its temporary name may still be in the private directory. Check both.
If a check fails, stop and investigate. Never substitute a stale file for
a failed review.

At the next review repeat the command with the then-approved policy and
adapter intent, saving to `"$REVIEWS/after.json"`. Compare in time order.
This step takes no live options, uses no credential and makes no requests.

```sh
python3 -B scripts/access-audit/audit.py \
  --compare "$REVIEWS/before.json" "$REVIEWS/after.json"
```

The usual report describes **after**. The additional `drift` object separates
what the service reported from what the policies permit. Positions start at 1.

| Field in `drift` | Meaning |
| --- | --- |
| `new_writes`, `removed_writes` | Counts of vaults gained and lost across the full write lists, even if the total stayed the same. |
| `new_allowed_writes`, `new_writes_outside_policy` | Positions of gains in the new allowlist and count of gains outside it. |
| `new_writable_reads` | Positions of gains in write access among the new required reads. |
| `lost_required_reads`, `lost_current_reads` | Reads actually lost, by position in the old and new required lists respectively. A new requirement that was always missing counts as missing, never as a loss. |
| `added_reads`, `removed_reads` | Counts across the full read lists. |
| `policy_changes` | Only changed fields. For each list, `added` gives new positions and `removed` gives old positions. A change of declared adapter sets `adapter_intent` to true. |

For example, widening the allowlist alone changes `policy_changes` and leaves
`new_writes` at zero. A new grant there still increments `new_writes`.
Exit 1 means **any** reach or policy change, or a continuing mismatch.
Exit 0 requires unchanged reach and policy and a match. Check warnings as
usual. Exit 2 means invalid arguments and has no `drift` field.
Exit 3 with `drift: null` means no comparison. Check both files, the
exact HTTPS URL, organisation and ordered chain. The command refuses files
with the same capture ID. Keep shared entries in each policy list in their original
relative order, even when adding or removing entries. The comparison uses
sets of vault IDs for server reach and ignores server list order and default
write selection.

**Keep the observations private.** They contain the URL, identity, policy
and exact vault names in clear text. They omit tokens, sessions and raw
responses. Only compare your own trusted, unedited captures. Both files
are loaded in memory without a size limit. The command
checks file ownership, private file permissions and evidence shape, and rejects
a symlink as the observation file. You must secure the directory yourself.
The command cannot detect forgery by the owner, establish time order,
detect a service replaced behind the same URL, or say why a subject's
reach changed. A replacement credential for the same chain can be compared.
Keep files within the original review audience and delete them when done.

## Reproduce offline

With Git and OpenSSL installed, run these commands from the repository root.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 -B scripts/access-audit/test_audit.py -v
```

Set `EXOGRAPH_BINARY` for another build. The tests use isolated homes, the
disposable hosted smoke service and its loopback TLS proxy. They also pass
a real local status through the proxy and simulate incomplete replies.
They change the delegated agent's ceiling and the person's team between
reviews, edit policy alone and check that failed reviews withhold drift.
