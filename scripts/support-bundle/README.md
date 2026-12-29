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

## Compare two approved reports

When one interface works and another fails, repeat the check above for
each local launch entry. Use its own verified arguments and save each
preview separately. Compare only files their owners approved for this
purpose. Keep both inputs private. The command accepts regular JSON files
up to 1 MiB each and refuses symlinks.

```sh
python3 scripts/support-bundle/compare.py left.json right.json --save comparison.json
```

A one-shot probe can't tell you whether MCP worked. If you witnessed
an interrupted MCP status attempt, you can use just this two-field report
for that side instead. Type it into a new private file after checking
the transport in the client. Use `mcp-http` for streamable HTTP.

```json
{"transport":"mcp-stdio","status":"interrupted"}
```

This records only the interruption. Never paste a transcript, raw status
or credentials, or relabel a CLI result as MCP. The comparison makes no
calls, checks no credentials and can't authenticate either report.

- `protocol` compares the transport recorded in each report. Two probes
  from `report.py` always show `local-call`, even if the live clients use
  different transports. The negotiated MCP version remains unknown.
  `status` compares the observed outcomes above.
  For example, `ok` next to `interrupted` shows which attempt got a
  complete reply. Whether the second server was reachable remains unknown.
- Each row shows both values and `same`, `different` or `unobserved`.
  Even two missing values give `unobserved`. A `null` on one side leaves
  the other observation intact. A zero or `false` still counts.
  Check CLI and server releases separately.
- `identity_matches` summarizes the chain and trust check made by
  `report.py`. The comparison infers success from the presence of access
  data, even in a partial report. Only `mismatch` gives `false`. The
  comparison cannot repeat the check or identify the same caller.
  Compare readable and writable vault counts and the two private-vault
  checks even when releases agree. Equal counts can hide different
  scopes. The comparison discards random labels and note totals.
- `same_root` stays `null` unless you independently verified both local
  launch paths as in step 1 of the guide and supply them in report order
  with `--verified-local-roots "$left_root" "$right_root"`. Keep this
  command private too. The check compares filesystem identity of the two
  absolute directories now. Each `exograph.toml` must resolve to a regular
  file. Both checks follow symlinks. Missing evidence or an
  HTTP report leaves the result unknown. This can't establish what a
  running client loaded or bind a report to a path.

Review the exact preview for sensitive differences before typing `save`.
The same cancellation, private file and preview-only options apply as
above. Differences and missing observations still exit 0. Argument,
input or output errors exit nonzero. Share only the approved result.

## Offline test

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
EXOGRAPH="$PWD/rattle/rust/target/debug/exograph" \
  python3 -m unittest discover -s scripts/support-bundle -p '*_test.py' -v
```

The tests exercise the [session status question](../../eval/session.py)
on a temporary copy of the [public fixture](../../eval/current/root).
They also inject private markers into synthetic replies and failures.
Without `EXOGRAPH` the real-binary tests are skipped.
