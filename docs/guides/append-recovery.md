# Did my append land?

**Lost the reply to `note_append`? Pause writes.** Retrying with a newer
checksum can save a second copy. For an existing note, choose the path
that matches the original save.

- [Local, with a baseline captured before sending](#local-with-a-baseline)
- [Older binary or no baseline](#older-binary-or-no-baseline)
- [Hosted session](#hosted-session)

## What to keep

Follow the [memory workflow](../../examples/memory-workflow/WORKFLOW.md).
Verify access, search for duplicates, read the whole note in detail and get
approval. Save these records privately before sending.

- The exact approved arguments, including vault, note path and the original
  `loc.checksum` as `expected_checksum`.
- The complete read with each observation's `loc.line_id` and `write_id`
  in order. Identical lines can share a line ID across writes.
- Detailed `status` with the author and caller chain, plus the preceding
  receipt from that session, if available, including checksum and write ID.

## Local with a baseline

With permission for local recovery, verify the
[original launch and access](../../examples/memory-workflow/WORKFLOW.md#if-the-connection-closes-mid-task)
before capture and again after interruption. Stop on any doubt. Use the
original absolute paths (`writer` and `root`). Here Alice uses `exograph call`.
For an agent, replace **every** `--as person:alice` with its original flags,
for example `--as agent:codex --for person:alice`. Keep the approved target.

```sh
"$writer" reconcile-append --help
"$writer" call --root "$root" --as person:alice status '{"verbosity":"detailed"}'
```

Require help listing `capture` and `check`, regardless of version. Match
local trust, principal, chain and grants to the original session.
For a [stdio writer](../../examples/memory-workflow/README.md#prepare-one-save-for-recovery),
add `--harness 'NAME VERSION'` immediately after the filename in both
`check` and `capture`, using the original detailed `status.author.harness`.

**After a lost reply**, use the original private directory, baseline
and request unchanged. This command never appends.

```sh
"$writer" reconcile-append check "$private/before" \
  --root "$root" --as person:alice < "$private/request.json"
```

Use the same detailed read before sending and to verify a match.

```sh
"$writer" call --root "$root" --as person:alice read \
  '{"vault":"person/alice","note":"notes/rota.md","verbosity":"detailed","max_lines":2000}'
```

[Interpret the result](#what-the-evidence-supports). Keep the baseline
and request while delivery is uncertain, including after `unchanged`.
Remove the private files only once the attempt is settled.

The workflow example handles **one observation**.
The [CLI](../../rattle/rust/crates/exograph/cargo/reconcile.md) accepts
1–50 without relations or a per-call model. It needs an uncut read within
2,000 lines and the tool size limit. A batch must follow the original
revision immediately, in order under one new `write_id`. Never replay part.

<details>
<summary>Prepare a future save before sending it</summary>

Save the approved arguments as `$private/request.json`
in a fresh owner-only directory outside the root. Replace `CHECKSUM` with
the full checksum from the detailed read above.

```json
{"vault":"person/alice","note":"notes/rota.md","expected_checksum":"CHECKSUM",
 "observations":[{"category":"decision","text":"Review the rota on Fridays",
                  "provenance":"stated","unsourced":"Synthetic rota review"}]}
```

Capture creates a new private file and leaves the note unchanged.

```sh
"$writer" reconcile-append capture "$private/before" \
  --root "$root" --as person:alice < "$private/request.json"
```

Only after `{"status":"captured"}` and exit 0, send the approved request
once through the original client. Stop on failed capture or a definite
refusal, including `stale_checksum`.

</details>

## Older binary or no baseline

If help fails or lacks the command, stop the prepared local save.
Without a pre-send baseline, use manual inspection. Even if the original
checksum still matches, a fresh capture records what you see **now**.

If the write might already have landed, verify access and repeat the
detailed read above in the original scope. On `not_indexed`, a one-shot
read cannot build the missing index. If the server stopped, restart the
verified server with permission. Try the read again after indexing.
If still unavailable, stop with delivery unknown. A text-only read lacks
write IDs. Without prior IDs you can describe a visible line but cannot
tell whether it is new. Ask the user to review it.

## Hosted session

Reconnect to the same service with your own credential. Before reading or
accepting a handoff, check `status` for `server.identity_trust: credential`,
the expected chain and the vault in `server.vaults` and `server.write_vaults`.
Never switch to local flags, another identity or a broader scope.

Use hosted `read` with the original vault and note, `verbosity: "detailed"`
and `max_lines: 2000`. Require the correct target, `truncated: false` and
no `cut` or `next`. Compare with the [saved revision and IDs](#what-to-keep)
using the table below. **Pause even if unchanged** because a write can
still be in flight. Verify one new match and stop on duplicates.

The [hosted example](../../examples/investigations/README.md#lose-a-real-http-reply)
also checks the sender's last acknowledged write ID. With no intervening
writes in that session, look for the same prefix and the next number,
for example `8c41d2e09a7b.3` then `8c41d2e09a7b.4`. Without that evidence,
report a verified match as present but leave the sender's delivery
unverified. The example's controlled retry on the original checksum
tests a request dropped before forwarding. A lost reply cannot establish that.

## What the evidence supports

For all three paths, verify that **every** saved line ID and write ID
still appears in the same position in the complete detailed read. Compare
all subsequent observations. Only local `check` returns the statuses below.

| Result | What to do |
| --- | --- |
| Original checksum and ordered IDs unchanged (`unchanged`, exit 0) | No new write is visible yet. One may still be in flight. Keep the original revision and pause. |
| One matching new write (`matched`, exit 0) | Read back every line of the write in detail. Verify text, category, evidence, dates, provenance, full author and both IDs for each. Report it as present. Do not repeat it. |
| Two new matches, altered prior history or no clear match on a changed revision (`unresolved`, exit 1) | Stop for review. Never pick the newest duplicate or assume failure. |

Record the verified vault, note, current checksum and `write_id`, plus
each line number and `line_id` (every `written` entry for a batch).
Another session with the same author could have sent an identical request.
Check for corrections before acting on the decision.

Failed checks, missing IDs, `not_found`, lost access, partial reads or
hand edits leave delivery **unknown**. Resolve uncertainty with the user
before any later save and repeat the search, read and approval steps.

<details>
<summary>Test the three paths with synthetic notes</summary>

From the repository root with Cargo's default target directory, run the
temporary-root tests. Expect all three local results, zero sends by the
simulated unsupported writer, and abstention on lost access or ambiguous
duplicates in the hosted example.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
writer="$PWD/rattle/rust/target/debug/exograph"
cargo test --manifest-path rattle/rust/Cargo.toml --locked -p exograph --test reconcile_append
EXOGRAPH_BINARY="$writer" python3 -B examples/memory-workflow/recovery_test.py
EXOGRAPH_BIN="$writer" python3 -B examples/investigations/test_hosted.py
```

For the manual test, set `older` to the absolute path of the original
0.1.0 binary. This creates a disposable [rota note](../GUIDE.md#writing-as-a-person)
and indexes it. Expect an unknown command (exit 2), Alice's local identity
and a detailed read matching the creation receipt's checksum and write ID.

```sh
(
  set -eu
  home=$(mktemp -d)
  trap 'rm -rf "$home"' EXIT
  export HOME="$home"
  root="$home/memory"
  "$older" init --root "$root" --name alice --no-clients
  "$older" call --root "$root" --as person:alice note_append \
    '{"vault":"person/alice","note":"notes/rota.md","title":"Rota",
      "observations":[{"category":"fact","text":"Handoff is Monday",
                       "provenance":"stated","unsourced":"Synthetic rota"}]}'
  "$older" sync --root "$root" --no-fetch
  rc=0
  "$older" reconcile-append --help || rc=$?
  test "$rc" -eq 2
  "$older" call --root "$root" --as person:alice status '{"verbosity":"detailed"}'
  "$older" call --root "$root" --as person:alice read \
    '{"vault":"person/alice","note":"notes/rota.md","verbosity":"detailed","max_lines":2000}'
)
```

</details>
