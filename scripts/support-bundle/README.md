# Share a diagnostic report after a failed handoff

Follow [Check one assistant](../../docs/support/setup.md) through step 2.
In a private terminal, use the absolute executable and root paths from
that client's launch entry and the same agent and person. Stop if you
can't establish the root or delegation. For one local assistant acting
for one person, run this from the checkout with Python 3.9+ on Linux or
macOS and the trusted portable Exograph binary.

```sh
python3 scripts/support-bundle/report.py --binary "$exe" --root "$root" \
  --as "agent:$agent" --for "person:$person" --save support.json
```

The command prints the entire JSON report to stdout first. Review the
counts, permissions and versions before sharing. Even these can identify
a small deployment. Type `save` and press Return to save those exact bytes
in a new owner-only file in a trusted private directory. Return alone or
end of input cancels. Omit `--save support.json` for preview only. Nothing
is uploaded. Keep the command itself, logs, client settings, credentials,
raw status and the memory private.

## What the checks tell you

`local-call` describes the probe. It runs only `--version` and a one-shot
`call … status '{}'` (ten seconds each). It does not contact a running
client or hosted server, start an indexer, sync, attempt a write or retry
as someone else. Local identity assumes a trusted host. Never substitute
a local identity for hosted credentials. The live client's transport,
registration, role, selected root and success of any particular write
remain unknown. Compare its own status privately as in step 3 of the guide.

| Report | Next check |
| --- | --- |
| `unavailable` | No answer. Check the executable, permissions and timeout. |
| `config` | Check the root and schema-2 configuration locally. |
| `refused`, `invalid_argument` or `mismatch` | Verify the chain and delegation with the owner. A mismatch means the reported caller or trust differs. |
| `not_indexed` | Check the indexer's state and whether the client uses the intended build. |
| `internal`, `error` or `malformed` | Other failure or unusable reply. Inspect only in private. |
| `partial` | Some status fields were missing, invalid or cut. Don't infer absence. |
| `ok` | The status probe returned the expected caller and complete selected fields. Check the counts and permissions below. |

- `null` means unknown. A zero or `false` is a measured result. The CLI
  and status versions are checked separately. Only numeric three-part
  releases appear. A failed version probe can leave `cli_version` unknown
  even with a working status call.
- Each random ID in `access.read` or `access.write` represents one vault.
  The same ID in both means both permissions. IDs change every run.
  `private_writable` and `private_default` check policy for this person's
  own vault. If either is false, check the agent's ceiling and intended
  destination with the owner before proceeding.
- `notes`, `lines`, `defects`, `drifted`, `rejected_authors` and skipped
  `oversize` and `unreadable` counts cover the caller's readable vaults.
  Zero visible notes can't establish that other vaults are empty.
  `repos` and `behind` count repositories. A backlog can include unindexed
  refs or a failed sync. Zero behind doesn't establish remote freshness.
  See the [status contract](../../docs/CONTRACT.md#32-response-shapes).
- Exit 0 means a report was printed, including when a check failed or
  you cancelled saving. Bad arguments exit 2. Output and save failures
  exit nonzero. An existing destination is never replaced.

## Offline test

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
EXOGRAPH="$PWD/rattle/rust/target/debug/exograph" python3 scripts/support-bundle/report_test.py -v
```

The tests exercise the [session status question](../../eval/session.py)
on a temporary copy of the [public fixture](../../eval/current/root).
They also inject private markers into synthetic replies and failures.
Without `EXOGRAPH` the real-binary test is skipped.
