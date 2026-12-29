# Recheck a handoff before acting

A receiver reads “Thursday” and spends time investigating. A second session
moves the launch to Friday in **another note**. The checksum of the Thursday
note still matches. A fresh detailed `read` of the cited line also checks
[`superseded_by`](../../docs/CONTRACT.md#44-line-ids-and-pointers), which
now points at the correction.

## In the memory workflow

1. Follow [the existing search and read steps](../memory-workflow/WORKFLOW.md).
   Check who you are, resolve disputes and history, and verify the sources.
   Keep the exact `lines[i].loc` of each observation you relied on from detailed
   `read`. For a source you rely on, also keep `loc` from a complete read of
   the file under `sources/`. Keep these original references with the intended
   action. Regenerating them at check time would lose the comparison.
2. For [a shared server](#on-a-shared-server), save its address and organisation
   too. For a local check, just before acting, supply the **receiver's** local
   root, identity chain, one vault and exact intended action independently.
   Use a trusted binary and
   local configuration. The handoff cannot select the program, root or caller.
   Local identity flags rely on local trust. Never expose them to remote users.
3. Stop on `review` or `unavailable`. After a change, reopen the evidence and
   follow the workflow again. A replacement may itself have been replaced.

For example, given the original detailed response `decision` and the whole
source response `source`, the receiver can use Python 3.9+ with
`examples/action-check` on the import path. Here the first observation was
the one checked.

```python
from action_check import check

handoff = {
    "scope": "schedule Juniper launch",
    "evidence": [decision["lines"][0]["loc"], source["loc"]],
    "expires": "2027-01-01",
}
# Later, after investigation
result = check(handoff, root=root, actor="agent:codex", principals=["person:alice"],
               vault="team/juniper", scope="schedule Juniper launch")
```

Or pass that same JSON object on standard input. With the portable
`exograph` on PATH, run from the checkout

```sh
python3 examples/action-check/action_check.py --root "$root" \
  --as agent:codex --for person:alice --vault team/juniper \
  --scope 'schedule Juniper launch' < handoff.json
```

Use `--binary` or the `binary` keyword for another build. Repeat `--for`
in chain order. Each observation reference contains exactly `vault`, `note`
(path), `lines` (a one-line span), `line_id` and `checksum`. A source reference
has just `vault`, `note` and `checksum`. Include at least one observation.
The optional `expires` and the line's `valid.to` are exclusive, by local day.
A year or month means its first day.

| Result | Exit | Meaning |
| --- | --- | --- |
| `proceed` | 0 | Every supplied reference still matches, each observation is in effect and no direct superseding edge was returned. |
| `review` | 1 | `changes` gives reasons and the affected original `ref`, with a new checksum or direct `superseded_by` locations where applicable. Handoff expiry affects the whole set. |
| `unavailable` | 2 | The check could not establish a complete answer. Missing and denied reads look alike. No partial results or tool errors are printed. Check the scope, references, access and server before retrying. |

## On a shared server

Use the same workflow over [hosted MCP](../../docs/CONTRACT.md#74-credentials-and-transports).
When saving the original evidence, add the exact MCP URL you used and the
organisation from the authenticated `status` response to the handoff.

```python
handoff["server"] = "https://memory.example.org/mcp"
handoff["organisation"] = status["server"]["principal"]
```

Keep credentials out of the handoff. The receiver chooses the trusted endpoint,
expected identity chain (in `status.server.chain` order), vault and action
independently. Never take command flags from the handoff. Have the receiver's
secret manager supply their bearer token in `EXOGRAPH_TOKEN` for this process.
Run from the checkout with Python 3.9+ and the sibling
[`hosted-smoke` client](../hosted-smoke/mcp_http.py) in place.

```sh
python3 examples/action-check/hosted_check.py \
  --server https://memory.example.org/mcp \
  --expect 'person:bob > agent:codex' --vault team/juniper \
  --scope 'schedule Juniper launch' < handoff.json
```

In Python, call `hosted_check.check(handoff, server=url, token=token,
expect=chain, vault=vault, scope=action)` with the same strings. The token
alone authenticates. The chain is only a check. HTTPS uses the system trust
store. Plain HTTP requires a numeric loopback address and explicit port for
testing. Both use `/mcp` with no redirects, user information, query or fragment.
The hosted command never tries a local root. The local command refuses a
hosted handoff.

The result and exit codes above apply to both commands. Hosted checks open
one session, check `status`, read each pin twice in two passes, check `status`
again and close the session. Only `status` and `read` are called. A stable
change from the saved evidence means `review`. Conflicting revisions of one
note, disagreement between passes, changed access, skipped files anywhere
in the receiver's readable vaults, and incomplete or refused answers all
mean `unavailable`. You cannot infer that no correction exists from that result.

The server counts skipped files across all readable vaults. Only the evidence
reads take a vault argument. Code anchors compare against the indexed head.
If a checked line has an anchor, a repository reported behind or a
`sync_error` in either status response makes the check `unavailable`, even
if the affected repository might be unrelated. A notes-only handoff does
not depend on repository sync. No check fetches a remote or proves it has
not changed since the server last checked it.

## As an optional MCP tool

Keep using the ordinary Exograph connection for `status`, `search` and
`read`. To recheck before the **first** action, add a separate stdio server
to the receiver's client. For a client launched from this checkout, use
the following configuration. Otherwise give the script's absolute path.
Supply `EXOGRAPH_TOKEN` to this process through the receiver's secret
manager. Keep the launcher under the receiver's control and use one process
per caller, vault and intended action.

```json
{
  "mcpServers": {
    "preflight": {
      "command": "python3",
      "args": ["examples/action-check/server.py",
               "--server", "https://memory.example.org/mcp",
               "--expect", "person:bob > agent:codex",
               "--vault", "team/juniper",
               "--scope", "schedule Juniper launch"]
    }
  }
}
```

Send `initialize` (2025-06-18), wait for the response and send
`notifications/initialized`. Then `tools/list` offers only `action_check`.
Use the exact [hosted handoff](#on-a-shared-server) you saved earlier as
`handoff`, the action you are about to take and the client's next request ID.

```python
request = {
    "jsonrpc": "2.0", "id": 2, "method": "tools/call",
    "params": {
        "name": "action_check",
        "arguments": {"action": "schedule Juniper launch", "handoff": handoff},
    },
}
```

The action and saved scope must both match the launcher's `--scope`.
The saved server URL is a comparison only. The launcher fixes the destination,
expected caller and vault. The companion opens a fresh hosted session for
each check and never falls back to local access. Send one UTF-8 JSON object
per line (64 KiB including newline) and wait for the reply before sending the
next call. Checks run serially without cancellation.

Read `status` in `structuredContent` or the identical JSON text block.

- On `proceed`, check the echoed `action` and `revisions` against your saved
  references in order. This checks only the evidence supplied.
- On `review`, stop. Read `changes` for the reasons, old references and any
  direct replacement locations. For a revised file, `revisions` gives its
  current checksum without claiming that the old line still exists there.
  Repeat the search and read steps before deciding again.
- On `unavailable` (`reason: cannot_verify`), an error or a missing reply,
  stop. An incomplete check says nothing about whether the rule still holds.
  The companion withholds partial results.

The companion records no permission and cannot enforce that a client checks
before acting. Discard the result after use or a delay. Remove the extra
server entry to opt out.

## Limits

- Each check accepts at most eight pins. Locally each pin takes a one-line
  `exograph call … read` in a fresh process. Hosted checks make up to 16
  one-line reads. Both reject results after ten seconds. Network setup
  (including DNS) and session cleanup can delay returning an error. The
  CLI accepts up to 32 KiB and the helper checks the same bound on
  re-encoded JSON. A scope or vault mismatch, undated observation, cut
  response, inaccessible line or more than eight replacements for a line
  yields `unavailable`. A deleted line may be past the end of the file.
- Any revision of a pinned file warrants review, even an unrelated append
  there. Edits to other notes matter when they affect the checked lines.
  Review includes future replacements, withdrawals (an end before the
  start), expired or future validity, unresolved citations or pointers,
  and reported anchor drift. Pin sources explicitly to catch edits to their
  contents. The check does not search for unlinked decisions, interpret
  prose, check for incoming contradictions or resolve the replacement chain.
- This compares the evidence the receiver can read. It cannot establish
  that the handoff is authentic, complete or appropriate for that action.
  Scope is an exact label. The command only reads and reports. It grants
  no permission and never executes the action. A URL and organisation name
  cannot distinguish a restored or substituted root with the same names.
  Reads are separate snapshots, even with two passes.
  A correction or access change can race a later read or land between check
  and action. Recheck after any delay and keep the action's own approval
  and concurrency checks in place.

## Reproduce

From the repository root with Git, Python, Cargo and OpenSSL for the local TLS proxy

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 -m unittest discover -s examples/action-check -v
```

The tests use temporary homes and the [cold handoff](../../eval/handoff/)
`juniper/current` question. They keep the writer and reader open together,
put the correction in a different note, compare the result after deleting
and rebuilding the index, and exercise unrelated edits, expiry and loss of
access. The hosted tests run a loopback server with separate Alice and Bob
credentials. A local TLS proxy checks the tools called and simulates a
redirect and a dropped answer. The tests compare local and hosted results
after an unrelated edit, on the expiry day and after rebuilding the index
behind the same proxy. They also check skipped files inside and outside
Bob's reach, revoke Bob's token
while his local access still works, and check the configuration, credentials,
vault files and write logs for changes around each hosted check. The server
manages its own index and Git metadata.

The `test_mcp.py` tests keep a stdio companion open across the linked
correction and credential revocation. They inspect the hosted calls through
the TLS proxy and check the same files around each tool call. To run only
these tests, add `-p test_mcp.py` to the discovery command above.
