# Did my local append land?

Use `exograph reconcile-append` in the distributed Cargo binary around the
[existing read, approve, append and verify workflow](../../../../../examples/memory-workflow/WORKFLOW.md).
It answers the [interrupted write question](../../../../../eval/interrupted_writes/)
for **one append of 1 to 50 observations on an existing local note**.
Keep the observations together in their approved order throughout recovery.
The command cannot send or retry a write.
Use it only with permission for local recovery. Check the active launch
and compare the initial status as described in that workflow. A refusal,
a tool error or a hosted session is never a reason to switch to local access.

1. Verify your local identity and access as usual. Search for duplicates, read the
   full current note, and get approval. Keep the exact proposed `note_append`
   arguments in a private file outside the root. Include the explicit vault, path
   and original checksum. For example, substitute the checksum from your read
   for `CHECKSUM` here.

   ```json
   {
     "vault": "person/alice",
     "note": "projects/bridge.md",
     "expected_checksum": "CHECKSUM",
     "observations": [
       {"category": "decision", "text": "Use oak", "provenance": "stated",
        "unsourced": "Synthetic design review"},
       {"category": "rule", "text": "Keep dry", "provenance": "stated",
        "unsourced": "Synthetic design review"},
       {"category": "decision", "text": "Inspect tomorrow", "provenance": "stated",
        "unsourced": "Synthetic design review"}
     ]
   }
   ```

2. Before sending, capture a baseline. Use your own private directory and a
   fresh filename per request. Use the same root and caller flags as the writer.

   ```sh
   exograph reconcile-append capture "$private/before" \
     --root "$root" --as agent:codex --for person:alice < "$private/request.json"
   ```

   Wait for `{"status":"captured"}` and exit 0. Then send the approved request
   once through your usual client. Verify a successful reply as usual.
   For a local stdio client, pass `--harness 'NAME VERSION'` immediately after
   the filename in **both** commands, using the original session's reported
   harness from detailed `status.author`. Omit it for `exograph call`. A configured
   harness takes precedence as usual.

3. If the reply is lost, a fresh process can check with the original inputs.

   ```sh
   exograph reconcile-append check "$private/before" \
     --root "$root" --as agent:codex --for person:alice < "$private/request.json"
   ```

| JSON `status` | What you can conclude |
| --- | --- |
| `matched` | One new write matches every observation, including the words, evidence, dates and full author. Verify its `write_id` and each line in the target. Do not repeat any part of it. |
| `unchanged` | The original checksum and all prior line and write IDs still agree. The request could still be in flight. Keep the original checksum and review before deciding what to do. |
| `unresolved` | Stop for review. This exits 1, with a reason on stderr. Missing data, lost access, unknown attribution, changed history and competing matches cannot establish a result. |

For a batch, `matched` returns one `write_id` and a `written` array of
`{"line": number, "line_id": string}` entries in request order, just like the
append receipt. Read back each line with detailed verbosity. For a single
observation, `line` and `line_id` remain at the top level.

An invalid command line prints usage and exits 2. If capture fails after
creating a file (for example, the disk filled up), discard that file. Use
a fresh filename for the next capture. Never treat a failed capture as a
baseline or send the request after it.

The baseline is created once with mode 0600 outside the root. It stores only
a count and two digests covering the executable, root and configuration
paths and filesystem identities, principal, caller and vault scope, author,
request and ordered prior line and write IDs. Replacing the executable or
configuration can therefore require manual review. Keep both files private
and remove them when finished. The digests check consistency and assume
trusted local files. The command rechecks local access on every invocation.
It does not authenticate to a hosted service.

The comparison needs an uncut detailed read (up to 2,000 lines and the
tool's JSON size limit) and append-only history. Request JSON is limited
to 256 KiB. Creation, relations and per-call `model`
are unsupported. Capture does not validate whether a write would succeed.

An earlier identical batch can have the same line IDs. Only a distinct
new write ID covering exactly the ordered batch qualifies. Partial, reordered,
split or competing batches require review. The batch must be the first new
write against the captured revision. Later unrelated observation appends are
fine, but changes elsewhere in the note can prevent verification. The original
single-observation check still searches all new lines for a unique match.

Another session with the same author can send an
identical request, and manual edits or restores can break attribution.
The command identifies what the tools show now. It cannot prove delivery
of a particular network request or recover a deleted write.
