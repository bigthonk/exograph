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
original absolute paths (`writer` and `root`) and exact `--as` and `--for`
flags. Here Alice uses `exograph call`.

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

[Interpret the result](#what-the-evidence-supports) and remove private
files when finished. The [CLI](../../rattle/rust/crates/exograph/cargo/reconcile.md)
needs an uncut read within 2,000 lines and the tool size limit. It supports
1–50 observations without relations or a per-call model. For a batch, verify
all `written` entries in order under one new `write_id` immediately after the
original revision. Never replay part of a batch.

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

Capture the baseline in a new file. This only reads the note.

```sh
"$writer" reconcile-append capture "$private/before" \
  --root "$root" --as person:alice < "$private/request.json"
```

Only after `{"status":"captured"}` and exit 0, send the approved request
once through the original client. Stop on failed capture or a definite
refusal, including `stale_checksum`.

</details>

## Older binary or no baseline

If help fails or lacks the command, stop the prepared local save. Upgrading
or capturing now cannot recover a missing baseline.

If the write might already have landed, verify access and repeat the
detailed read above in the original scope. On `not_indexed`, wait for
indexing and try the read again. A text-only read lacks the write IDs.
Compare with any saved history. Without prior IDs you can describe a
visible line but cannot tell whether it is new. Ask the user to review it.

## Hosted session

Reconnect to the same service with your own credential. Before accepting
a handoff, check `status` for `server.identity_trust: credential`, the expected
chain and the vault in `server.vaults` and `server.write_vaults`. Never
switch to local flags, another identity or a broader scope after an error or denial.
Use hosted `read` with the original vault and note and `verbosity: "detailed"`.

The [hosted example](../../examples/investigations/README.md#lose-a-real-http-reply)
also checks the sender's last acknowledged write ID. With no intervening
writes in that session, expect the same prefix and the next number
(`8c41d2e09a7b.3` then `8c41d2e09a7b.4`). Without that evidence, leave
delivery unverified. In the example's unchanged case, the sender has
stopped and the relay dropped the request before forwarding it. The
receiver saves once on the original checksum under its own identity.

## What the evidence supports

Compare the saved history with the start of the complete detailed read.
The statuses below are from local `check`.

| Result | What to do |
| --- | --- |
| Original checksum and ordered IDs unchanged (`unchanged`, exit 0) | No new write is visible yet. One may still be in flight. Keep the original revision and pause. |
| One matching new write (`matched`, exit 0) | Read back the exact line. Verify text, category, evidence, dates, provenance, full author and both IDs. Report it as present. Do not repeat it. |
| Two new matches, altered prior history or no clear match on a changed revision (`unresolved`, exit 1) | Stop for review. Never pick the newest duplicate or assume failure. |

Record the verified vault, note, current checksum, line number, `line_id`
and `write_id`. Another session with the same author could have sent an
identical request. Check for corrections before acting on the decision.

Failed checks, missing IDs, `not_found`, lost access, partial reads or
hand edits leave delivery **unknown**. Resolve uncertainty with the user
before any later save and repeat the search, read and approval steps.

<details>
<summary>Test the three paths with synthetic notes</summary>

From the repository root, set `writer` to the absolute path of the current
portable Cargo binary. These tests use temporary roots. Expect all three
local results above, zero sends by the unsupported writer, and abstention
on lost access or ambiguous duplicates in the hosted example.

```sh
cargo test --manifest-path rattle/rust/Cargo.toml --locked -p exograph --test reconcile_append
EXOGRAPH_BINARY="$writer" python3 -B examples/memory-workflow/recovery_test.py
EXOGRAPH_BIN="$writer" python3 -B examples/investigations/test_hosted.py
```

</details>
