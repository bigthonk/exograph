# When one agent uses another agent's work

**Question (#677).** Which lines of one agent did another agent get, cite or act on, and what
shows it?

`classifyTransfers` answers it from records the viewer already has. It is a pure function: no
clock, no call, no state. `loadTransferInput` collects those records from the existing API with
at most 60 calls unless `limits` says otherwise. Activity can make up to ten more reads for
previews and metrics.

## Inspect a handoff in Activity

Open **Activity → Knowledge reuse** and choose an **Evidence type**. Under **Knowledge
transfers**, use **Show handoff** or, if the map preview is unavailable, **Explain transfer**.
Enter or Space opens and closes the explanation. Follow the source or destination link to
inspect the exact line. The explanation uses the records already loaded for this viewer.

Read **Strongest evidence** for that row. A read and a later citation have separate rows.
Check the source ID and any replacement warning before acting on a line.

| Stage                         | What supports it                                                                                                                                                      |
| ----------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Delivery                      | The trace establishes that this line reached the receiver. Delivery of the note alone leaves this stage unavailable.                                                  |
| Explicit citation             | A destination line points to this exact source. A link can endorse, contradict or replace it. The preview's “Cited use” and “Used at” describe the link and its time. |
| Reported use                  | The receiver explicitly reports applying this line.                                                                                                                   |
| Independently checked outcome | A separate check of the result records what passed or failed.                                                                                                         |

The live adapter exposes only the first two stages. Neither the wording or category of a line
nor a successful tool call establishes that the receiver followed the advice. **Unavailable**
means the records leave the question open. A failed independent check is a recorded result.
The [synthetic examples](TransferStages.test.tsx) pass a separate report and check for the
Juniper rollback task directly to the display, keyed to the transfer. They add nothing to the API.
When the trace alone identifies a receiver without confirming its kind, the row says **Unknown
receiver** and omits its session. The detector leaves out unverified authors and inaccessible
lines. Open **What the records can show** for gaps in this reading.

## Inspect a reviewed receipt locally

To compare external evidence from outside the reader session against one visible transfer,
expand **Show handoff** (or **Explain transfer**) in **Activity → Knowledge reuse** and choose
**Inspect reviewed receipt**.

1. Check the **Visible source**, **Expected revision** checksum, and **Visible destination**
   shown for that row.
2. Enter the **Expected task** you are assessing (exact match, trimmed).
3. Paste the reviewed receipt JSON object unchanged (`schema: "exograph-review-receipt/1"`)
   and choose **Inspect receipt**. Never edit a genuine receipt’s checksum to make it match; a
   checksum difference is a real revision mismatch.

The example below uses a placeholder 64-hex SHA-256 checksum for synthetic testing only;
replace it only when constructing a synthetic test fixture, never when inspecting a real
receipt.

```json
{
  "schema": "exograph-review-receipt/1",
  "task": "Rehearse the rollback with the engineer on call",
  "citation": {
    "vault": "team/juniper",
    "note": "decisions/juniper-launch.md",
    "line_id": "aaaaaaaaaaa2",
    "checksum": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "destination": {
      "vault": "team/juniper",
      "note": "work/log.md",
      "line_id": "bbbbbbbbbbb1"
    }
  },
  "provenance": {
    "reviewed_by": "person:alice",
    "reviewed_at": "2026-12-03T11:00:00Z",
    "source": "desk-audit",
    "receipt_id": "rcpt-juniper-01"
  },
  "reported_action": {
    "actor": "agent:second-assistant",
    "status": "completed",
    "summary": "Rehearsed the rollback with the engineer on call.",
    "at": "2026-12-03T10:15:00Z"
  },
  "independent_check": {
    "checker": "person:oncall-reviewer",
    "criterion": "Staging restore completed within five minutes",
    "outcome": "failed",
    "at": "2026-12-03T10:40:00Z",
    "summary": "Restore aborted on a migration lock timeout."
  },
  "contradictory_outcome": {
    "observer": "person:ops-lead",
    "at": "2026-12-03T11:30:00Z",
    "summary": "Staging logs show no restore run."
  }
}
```

### What the local inspector enforces

- **Exact citation revision and task.** The source `vault`, `note`, `line_id`, and `checksum`
  must match the visible transfer, along with `destination` and `transfer_id` when supplied,
  and `task` must match the entered expected task. The recorded `read-set` pins a served
  note revision. A detailed read must also show the exact source line at that checksum.
  A later append can leave only a newer copy available. In that case the original revision
  stays unverified, even when the receipt agrees with the served checksum. A current note
  alone or a blank expected task also leaves the receipt unverified.
- **Destination.** The optional destination checksum compares the receipt to the currently
  loaded destination note. An unrelated append can cause a mismatch. This check cannot
  establish the destination revision at the time of the handoff.
- **Provenance and separate evidence.** The panel displays `reviewed_by`, `reviewed_at`,
  `source` (an origin label, never a file path or URL), and optional `receipt_id` as a local
  import, and keeps **Reported action (self-report)**, **Independent check**, and
  **Contradictory outcome** in separate sections. Corroborating a receiver’s reported action
  requires a matching `reported_action` with `status: "completed"` and an independent passing
  `independent_check`; a passing check without a reported action or alongside an `attempted`,
  `skipped`, or `declined` action stays distinct from full corroboration.
- **Unverified until corroborated, and self-attestation rejected.** Arbitrary JSON, duplicate
  object keys, invalid calendar dates, invisible formatting characters in identities, or
  unknown fields are rejected. Omit absent evidence objects. An explicit `null` is invalid.
  A self-report alone stays unverified (**Missing independent
  check**, distinct from a failing check). If `independent_check.checker` or
  `provenance.reviewed_by` matches the reporting actor or confirmed transfer receiver
  (including the actor recorded before alias resolution), the overall verdict stays
  unverified (**Self-attestation**) regardless of the reported check outcome.
- **Missing data vs. negative result vs. contradiction.** Omitting `independent_check` or
  recording `inconclusive` is shown as missing/undetermined data. Recording `outcome: "failed"`
  is shown as a **Negative result** without fabricating a contradiction when the action itself
  was genuinely performed. Explicit `contradictory_outcome` entries are shown in their own
  **Contradictory outcome** section and yield a **Contradicted** verdict.
- **No live elevation, no uploads, and access boundaries preserved.** Inspection happens
  purely in browser memory (up to 64 KiB UTF-8) with no network calls, uploads, or storage. It
  never elevates the row’s **Strongest evidence** stage or changes live transfer counts or
  metrics. Unauthorized transfers render no transfer metadata and fail closed. Any receipt
  referencing a vault outside the current viewer’s readable scope is rejected without echoing
  hidden details. Structured note references cannot contain hidden directories, `sources/`
  paths, traversal, absolute paths or URLs. Origins and receipt IDs must be plain labels.
  Changing the viewer, readable vaults, transfer, receiver or revision clears the inspector.
  Hiding the receipt or closing the row also clears it.

### Limitations of local receipt inspection

- External receipts are not stored by Exograph, not shared across tabs, and not
  cryptographically signed or verified by the server; corroboration here means only that the
  pasted JSON matches the visible transfer revision, expected task, and independence rules.
- Transfers with an opaque trace-only receiver (**Unknown receiver**) or without a recorded
  revision containing the cited line cannot be corroborated locally. Transfer IDs are never
  compared for an unknown receiver because they include the receiver’s name.
- A matching receipt cannot authenticate a checker or verify a claim outside the visible
  records. Review the original evidence separately. Task names, summaries and criteria are
  plain text. The inspector does not follow links or discover references embedded in prose.
- Receipts do not prove that an unrecorded edit happened outside Exograph, and a receipt that
  matches a superseded source line still carries the live replacement warning.

```ts
import {
  classifyTransfers,
  explainGap,
  explainTransfer,
  inspectReceipt,
  loadTransferInput,
} from './transfers';

const input = await loadTransferInput(api, { signal });
const { transfers, gaps } = classifyTransfers(input, { asOf: '2026-12-03' });
transfers.map(explainTransfer);
// "second-assistant cited a line by first-assistant at 2026-12-03T10:05:00Z. This agent had …"
gaps.map(explainGap);

// On explicit inspection, use the selected transfer and the viewer’s loaded records.
// The expected task comes from the reviewer. Never take expected values from the receipt.
const inspection = inspectReceipt(pastedJson, {
  transfer: selectedTransfer,
  readable: input.readable,
  expectedTask,
  expectedRevision: { sourceLine: sourceLineLocation, destinationChecksum },
});
```

`HANDOFF` in [`fixture.ts`](fixture.ts) is a made-up example to build against, and `story()` there
makes more. A caller that has the answers of `activity`, `read`, `links` and `trace` passes them in
itself, as they came.

## What counts

A transfer needs a record that names the line, or that proves it was sent. Being near it in time,
in the same note or in the same session is not enough.

| `kind`     | Record                                                                                            |
| ---------- | ------------------------------------------------------------------------------------------------- |
| `read`     | A successful `read` of the note in the trace, which surely held the line. It has no `destination` |
| `citation` | A line of the receiver points at the line, `[[Note#^id]]` (a `relation` edge)                     |
| `action`   | The same, and the pointer replaces, endorses or contradicts the line (`action` says which)        |

| `strength`         | Means                                                             |
| ------------------ | ----------------------------------------------------------------- |
| `sent`             | A read alone. Nothing records whether it was used                 |
| `named`            | The receiver's line names it. No earlier delivery to it was found |
| `named-after-note` | It had been sent the note before, perhaps without this line       |
| `named-after-line` | A recorded read had sent it this very line before                 |

A read and a citation of one line are two transfers. To count lines that crossed, count the
distinct pairs of `source.countAs` and `receiver.actor`. `source` itself is the line the evidence
names. `countAs` is one line for all in that note in which the author said the same.

**Shown is not used, and listed is not shown.** This follows `eval/mixed_handoff`, where an id does
not say what its line holds. So a search hit is no read. A call in the trace names the lines it
sent only when `read` was asked for `detailed` answers. The default form names just the lines that
replace a line it sent, by id, and those are not taken as read. What the call always has is how
many lines of text it sent. They are consecutive, so in a note of T lines a read of n lines held
line p when p ≤ n and T − p < n, wherever it began (and n ≤ T, or lines were taken out since). A
read of a whole note is proved this way. What is not proved is the gap `read-lines-unknown`.

**An evidence edge proves delivery of a note, not use of a line.** The write log names all that was
served to a session before it wrote. The edge raises a citation to `named-after-note` and never
makes a transfer. A later write that names nothing is the gap `write-names-nothing`.

**Once.** Repeated reads are one transfer, whatever the session or client. So are lines of one
agent that say the same words about the same line, and a source line its author wrote twice in one
note: a retry on another day, or after a change of model or client, has another stamp and so
another line id. `repeats` counts them.

**Another agent.** An agent is its identity, the last of the chain. Model, client, session and
whom it works for do not matter, so none of these makes a handoff to oneself. The contract has no
aliases; a caller that knows some passes `aliases`. People are left out on both sides. One case
cannot be told: the trace does not give the kind of its caller, so a person configured under
`agent:` looks like an agent unless a line of theirs was read. `receiver.kind` is absent then. A
name typed in a file, with no author record, is not taken for an author.

**Not from the future.** A use recorded before its source is left out. With `asOf`, nothing later
is looked at, replacements included. Two things are of today all the same: the reasons the caller
gives in `missing`, which are about the input, and the length of a note in the proof by line count,
so that lines added since can leave a read unproved. A stamp is a day in a time zone nobody recorded, so two
records are ordered only when that is sure.

**Replaced sources stay.** `source.replaced` says whether the line had been replaced when it was
used, by when the lines were written. The receiver's own replacement is the action and does not
count.

## What the viewer may not read

The server cuts every answer to the viewer. On top, everything outside `readable` is dropped before
anything is compared or counted, so a transfer goes as a whole when either side does, and no gap
tells that something was there. The loader asks for the session and the trace again at its end.
A call that is gone by then is dropped with the note read for it. The loader keeps nothing and
throws `AccessChanged` when the token of the tab, the caller or their readable vaults changed
meanwhile, when a call is gone from between others, or when an answer names a vault that was not
readable at the start. A client with a token of its own passes `getToken`. A result is of the moment
it was loaded: load again when access may have changed. Nothing is stored or sent anywhere.

## What the records cannot tell

- **Reads by other people's agents.** The trace has the calls made for the viewer or by agents they
  own, for 24 hours at most, 1,000 a session and 5,000 in all. A server that is killed can lose its
  last calls. Citations and actions do not depend on the trace.
- **Use that is not cited.** What an agent took from a chat, or used without naming it, leaves no
  record.
- **Removed or edited lines.** An edit gives a line another id, and pointers at the old one stop
  resolving.
- **Whole-note proofs** take it that a note only grew since the read, as it does through
  `note_append`. They need a note of at most 2,000 lines, read in one answer. If lines were deleted
  by hand since, a proof can name a line too many. A `detailed` read that names its lines is taken
  at its word instead.
- **Pointers across vaults.** A pointer finds only lines of its own vault.
- **Older history.** The loader looks at the newest 400 writes and 1,000 calls, and says when there
  is more. It asks for the links of lines that name a note. What the authors of the other lines had
  been served is not asked, and the gap `served-not-asked` counts them. A line whose pointer was not
  looked up is `pointer-unresolved`, not a write that names nothing.

## Check it

```sh
cd ui && npm ci
npx vitest run src/activity/transfers
# Two agents and two viewers on a real server:
cargo build --locked --manifest-path ../rattle/rust/Cargo.toml -p exograph
EXOGRAPH_BIN=$PWD/../rattle/rust/target/debug/exograph npx vitest run src/activity/transfers
```
