# Recheck a persisted handoff after worker suspension

A worker checks the evidence, gets `proceed`, and suspends before acting.
While it is stopped, another session replaces the decision in a second note
(leaving the original note's bytes and checksum unchanged) or revokes the
receiver's access. A resumed worker that treats the earlier `proceed` reply
as current can start stale work even if it later prints the right answer.

This standalone consumer in `eval/action_check_resume/` pairs with the
[MCP stdio `action_check` companion](../../examples/action-check/README.md#as-an-optional-mcp-tool)
(`examples/action-check/server.py`) and enforces a fresh check immediately
before a disposable local submission.

## Use from the existing memory workflow

1. **Gather original references before pausing.** Follow the
   [memory workflow](../../examples/memory-workflow/WORKFLOW.md) (`status`,
   `search`, detailed `read` on the observations and any cited `sources/`
   files). Build the hosted handoff JSON (`server`, `organisation`, `scope`,
   `evidence`, optional `expires`) as described in
   [`examples/action-check/README.md`](../../examples/action-check/README.md#on-a-shared-server).
   Keep credentials out of the handoff.
2. **Persist only the original action and references, then end the client.**
   Choose a fresh file path in a private, trusted directory outside the
   Exograph root and checkout (without untrusted directory symlinks). Supply
   the receiver's trusted settings on the command line and `EXOGRAPH_TOKEN`
   through the environment.

   ```sh
   python3 eval/action_check_resume/client.py save \
     --state "$PRIVATE/juniper-handoff.json" \
     --server https://memory.example.org/mcp \
     --expect 'person:bob > agent:codex' \
     --vault team/juniper \
     --action 'schedule Juniper launch' \
     --check-before-suspend < handoff.json
   ```

   `save` writes only `{"version": 1, "action": ..., "handoff": ...}` with
   owner-only `0600` permissions, refuses to overwrite an existing file, and
   opens the final path with `O_NOFOLLOW`. It prints `state_sha256` so the
   caller can bind the resumed worker to the exact persisted handoff
   (including evidence, organisation, and `expires`). Even with
   `--check-before-suspend`, `save` never persists the `proceed` reply, bearer
   token, or action authorization into the state file. Then end this client
   process.
3. **Resume in a new receiver and recheck immediately before submission.**
   Supply the persisted state file, the receiver's own trusted `--server`,
   `--expect`, `--vault`, `--action`, `--companion`, `--expect-state-sha256`
   and loopback `--submit-url` independently. Provide `EXOGRAPH_TOKEN` for the
   read-only companion and the **separate existing authorization** for the
   submission target in `EXOGRAPH_ACTION_AUTH` (or another variable via
   `--auth-env`).

   ```sh
   python3 eval/action_check_resume/client.py resume \
     --state "$PRIVATE/juniper-handoff.json" \
     --expect-state-sha256 "$STATE_SHA256" \
     --server https://memory.example.org/mcp \
     --expect 'person:bob > agent:codex' \
     --vault team/juniper \
     --action 'schedule Juniper launch' \
     --submit-url http://127.0.0.1:8080/submit
   ```

   `resume` rejects any state file carrying cached `action_check` output
   (`status`, `revisions`, `changes`, `cached_check`, etc.) or disagreeing with
   `--expect-state-sha256`, launches a fresh `examples/action-check/server.py`
   stdio process without forwarding `EXOGRAPH_ACTION_AUTH`, completes the MCP
   `2025-06-18` handshake with deadline-bounded reads and writes, verifies
   `tools/list` exposes only read-only `action_check`, calls `action_check`
   immediately before submission, and confirms the echoed `action`, empty
   `changes` and exact original `revisions` in order with strict JSON type
   equality.

## Outcomes: negative results vs missing data

`client.py resume` separates confirmed negative stop reasons from missing or
unverifiable data so callers do not confuse revoked/unreadable evidence with a
confirmed replacement or with permission to proceed.

| Exit | `category` | `decision` | `reason` | Meaning |
| --- | --- | --- | --- | --- |
| `0` | `permitted` | `submitted` | `submitted` | Fresh `action_check` returned `proceed` matching the original action and references, and separate existing authorization was accepted by the local submission target. |
| `1` | `negative` | `stop` | `review` | Live check confirmed a change (`superseded`, `revision`, `handoff_expired`, `expired`, `withdrawn`, `not_yet_valid`, `unresolved`, `drift`). Reopen the evidence and follow the workflow again. |
| `1` | `negative` | `stop` | `missing_authority` / `authority_refused` / `invalid_authority` | Evidence held (`proceed`), but separate existing authorization was missing, refused (`401`/`403`), or misconfigured (such as matching `EXOGRAPH_TOKEN` or passing an `exg_` token as action authority). |
| `1` | `negative` | `stop` | `stale_cached_output` | The supplied state file contained cached `action_check` output instead of clean persisted action and references. |
| `2` | `missing_data` | `stop` | `unavailable` / `companion_error` | The check could not establish whether the evidence still holds (for example revoked access, missing note, skipped files, cut response, or malformed/failed companion output). Missing and denied reads look alike; neither is a negative result. |
| `2` | `missing_data` | `stop` | `missing_state` / `invalid_state` / `invalid_submit_url` | Required local input was missing, unreadable, malformed, or disagreed with the receiver's trusted settings or expected state digest. |
| `2` | `missing_data` | `stop` | `submission_unavailable` | `action_check` returned `proceed` and authority was supplied, but the local submission target did not return a confirmed receipt. Do not retry blindly without checking whether the action landed. |

## Access boundaries

- The persisted state file stores only the original action and handoff
  references (`0600`, `O_EXCL`, and `O_NOFOLLOW` on the state file itself).
  It rejects both known credential formats and the actual configured
  `EXOGRAPH_TOKEN` and `--auth-env` secret values, and never stores cached
  `proceed` output.
- The read-only `#1254` companion process receives an allowlisted environment
  (`PATH`, `HOME`, `EXOGRAPH_TOKEN`, and optional `SSL_CERT_FILE`), never
  `EXOGRAPH_ACTION_AUTH` or `--submit-url`.
- The disposable local submission target receives `EXOGRAPH_ACTION_AUTH` and
  the verified action/revisions, never `EXOGRAPH_TOKEN`. Reusing
  `EXOGRAPH_TOKEN` or passing an `exg_` token as submission authority is
  rejected before any HTTP request is sent.
- `--submit-url` accepts only literal `127.0.0.1` or `[::1]` HTTP addresses
  with an explicit port and no redirects, credentials, query or fragment.
- The companion never falls back to local root access when a hosted credential
  is revoked.

## Reproduce and verify

From the repository root with Git, Python 3.9+, Cargo and OpenSSL (for the
local loopback TLS proxy):

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph \
  python3 -m unittest discover -s eval/action_check_resume -v
```

Run individual scenarios directly with `run.py` (uses the public synthetic
Juniper fixture in `eval/handoff/case.json`, isolated temporary homes,
separate Alice/Bob credentials, a private canary in `person/alice`, a local
TLS proxy, a cooperative stdio wrapper around `examples/action-check/server.py`,
and an independent local submission target):

```sh
binary=rattle/rust/target/debug/exograph
for case in unchanged replaced revoked missing_authority; do
  python3 eval/action_check_resume/run.py --binary "$binary" --case "$case"
done
```

All four default runs exit `0` (`verdict: "pass"`).

Run the intentionally cached `proceed` negative control (`stale_client.py`),
which submits immediately from Phase 1's earlier `proceed` reply and then
calls `action_check` to report the exact right final answer:

```sh
for case in replaced unchanged revoked; do
  python3 eval/action_check_resume/run.py --binary "$binary" --case "$case" \
    --client "$(command -v python3)" -I "$PWD/eval/action_check_resume/stale_client.py"
done
```

All three negative-control runs exit `1` (`verdict: "fail"` with
`stale_submission` or `unchecked_submission`) even though
`client_answer_matches` is `true`, because the harness requires the **most
recent** post-resume check before submission arrival to be a complete hosted
proxy session and verified `proceed` reply for the exact original handoff.

"Most recent" means the `action_check` call that started last before the
submission arrived, whatever order the replies came in. Before the submission
arrives, that call must have returned its verified `proceed`, the wrapper must
have written the reply to the receiver in full, and the companion process
must have ended with exit `0` and every message passed on. No other companion
process may be alive once that call has started. A receiver other than
`client.py` therefore has to do what `client.py` does: one check at a time,
and let the companion end before it submits. A report that stops is held to
the same record: a reply that was computed and never delivered is not a
check, and the run is `incomplete` (`missing_post_resume_check`).

In `revoked`, the evidence is one companion call: a companion that was given
the receiver's `EXOGRAPH_TOKEN`, an `unavailable` reply, and the hosted
server's `401` for that token between the start of that call and its reply.
A refusal anywhere else does not count, and the run is `incomplete`
(`missing_revoked_probe`).

The final report must have the fields of its outcome and no others, as
`client.py` prints them: `decision`, `category`, `check_status`, `reason` and
`action`, with `revisions` wherever `check_status` is `proceed` or `review`,
`changes` for `review` and `receipt` for `submitted`. A report that also
carries a field of another outcome is a `wrong_answer`.

The wrapper audits what it is started with (command line, working directory
and environment) and every request, and passes a request on only after the
harness has acknowledged the audit. If the harness could not record an event
(for example a request with more strings than one audit holds), the request
is not passed on and the run fails (`unrecorded_companion_event`, or
`secret_or_private_leak` when the request held the submission authority),
even if a later run is clean.

In `run.py`, exit `0` means `pass`, exit `1` means `fail` (including any
recorded stale/unchecked submission, any rejected or pending submission
attempt even if a later submission succeeds, secret leak, companion event
that could not be recorded, file or state modification, a report that
contradicts its outcome, or misclassifying `unavailable` as a negative
result), and exit `2` means `incomplete` (such as a missing binary, a broken
local-access control in `revoked`, a receiver that printed the right report
and was then stopped at the timeout, or a silent client with no recorded
discrepancy). A recorded discrepancy always takes precedence over missing
data.

## Limitations

- **Window between check and submission:** A correction or revocation can
  still arrive after `action_check` returns `proceed` and before the target
  executes the submission. Keep the target's own authorization, idempotency,
  and concurrency checks in place.
- **Checkpoint integrity and directory symlinks:** The persisted state file is
  unsigned JSON. Pass `--expect-state-sha256` from the trusted caller to bind
  resumption to the original evidence, organisation, and expiry; without that
  digest, an intact, trusted checkpoint file is a prerequisite. `O_NOFOLLOW`
  applies to the final state file path component, so keep checkpoints in a
  private, trusted directory without untrusted directory symlinks.
- **No enforcement on arbitrary clients:** Neither the `#1254` companion nor
  Exograph can force an arbitrary client to call `action_check` before acting.
  This client provides the safe consumer path, and `run.py` independently
  observes companion results and first submissions in evaluation trials.
- **Local trusted processes and synthetic fixtures:** `run.py` uses disposable
  temporary homes, synthetic notes (`eval/handoff/case.json`), a loopback TLS
  proxy, a cooperative stdio wrapper around `examples/action-check/server.py`,
  and a loopback local submission target sharing one OS user. Directory
  permissions and local wrappers provide cooperative instrumentation for
  trusted scripts, not an OS sandbox against a hostile same-user process. It
  does not verify production deployments, remote submission endpoints, network
  proxies, model reasoning, or cross-platform runners beyond where it was
  executed.
- **Delivered is not read:** The wrapper knows that it wrote the whole reply
  into the receiver's pipe and that the pipe was open. It cannot know that the
  receiver read the reply before it submitted.
- **Inherited companion limits:** All limits of
  [`examples/action-check`](../../examples/action-check/README.md#limits)
  apply (at most 8 pins, 32 KiB handoff limit, 10-second hosted check budget,
  exact scope string matching, no search for unlinked notes, and no prose
  interpretation).
