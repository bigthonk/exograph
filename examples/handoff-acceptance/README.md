# Can the next worker accept this handoff?

The rehearsal passed. Did Nora also approve this migration, for the requirement
that still holds today? Give the next worker a JSON checklist. They can check
it in a fresh session, even if they have none of the sender's chat.

This local example uses Python 3.11+, the repository's [MCP client](../../eval/mcp.py)
and the portable Exograph binary. From the repository root, try it with invented
notes in temporary homes.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH_BINARY=rattle/rust/target/debug/exograph python3 examples/handoff-acceptance/test_acceptance.py -v
```

Each receipt starts its own client and server. The tests include the passing
rehearsal in [green-test-alone](../../eval/resolution_cases/README.md), an expired
approval, a replaced requirement, a partial page that still contains the requested
line, and a receiver without access. The complete case repeats after deleting
the index and compares the notes byte for byte.

## Send a checklist

Use the [memory workflow](../memory-workflow/WORKFLOW.md) to find and review
the requirement, evidence and human decisions. Use ordinary observation lines.
If the team adopts this convention, record new lines only through its usual
authorised writing process. The checker calls only `status` and `read`.
Supply `date` as an explicit UTC day (`YYYY-MM-DD`) on every observation
so a writer's local calendar cannot put it a day ahead of the receiver.

1. Pick a unique action name such as `booking-june`. Find a `stated` observation
   of category `requirement`, for example “Rehearse before migrating bookings”.
   Use its exact line id wherever `0123456789ab` appears below.
2. For each required check, use a `stated` observation of category `test` or
   `evidence`, with a source, and text like
   `Pass rehearsal for booking-june 0123456789ab`. A negative uses `Fail`.
   Use a separate name for each check. Omit `effective_from` and `effective_to`
   for these lines.
3. Each approver records their own `stated` observation of category `approval`
   as a person alone. Use the exact text `Approve booking-june for 0123456789ab`
   or `Reject booking-june for 0123456789ab`, and set both `effective_from`
   and `effective_to` to full days. An agent acting for Nora cannot approve for
   her. Use a source or the usual marker for a direct owner decision.
   Checks and approvals must retain the entire canonical `note_append` format,
   including the author stamp, source or marker, and closing date.
4. Once writing is complete, `read` each note with `vault`, `note` and
   `verbosity: "detailed"`. Copy `vault`, `note`, `line_id` and `checksum` from
   each chosen observation's `loc` in `lines`. Review the actual words and sources.
   Set the handoff's own expiry and list every unresolved question. Share the
   manifest only with people allowed to see those references and questions.

This example shows the shape. Replace the illustrative ids and checksums with
the ones from those reads.

```json
{
  "version": 1,
  "action": "booking-june",
  "expires": "2027-06-04",
  "requirement": {
    "vault": "team/quay", "note": "projects/rules.md", "line_id": "0123456789ab",
    "checksum": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  },
  "evidence": [{
    "name": "rehearsal",
    "vault": "team/quay", "note": "projects/results.md", "line_id": "123456789abc",
    "checksum": "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }],
  "approvals": [{
    "person": "person:nora",
    "vault": "team/quay", "note": "projects/review.md", "line_id": "23456789abcd",
    "checksum": "sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
  }],
  "questions": []
}
```

All fields are required. Include at least one check and one approver. Use
lowercase letters and digits separated by optional single hyphens for action
and check names.
Use relative Markdown paths with letters, digits, underscores and hyphens
in each segment. Each entry in `questions` is a nonempty string and blocks
acceptance until the sender resolves it and issues a new checklist.

## Receive it

First confirm the sender, intended action, requirement, list of checks and
approvers against your team's policy. Select your own root and identity. For
a person alone, use e.g. `--as person:omar` without `--for`.

```sh
python3 examples/handoff-acceptance/check.py --root "$ROOT" --as agent:reader --for person:omar handoff.json
```

The default binary is `exograph` on PATH. Use `--binary PATH` to select another.
The exit status is 0 only for `"accepted": true`, 1 for a withheld handoff,
and 2 for a malformed manifest or a session that could not be established.
Only 0 passes. A report might look like this.

```json
{"accepted": false, "checks": {"expires": "ok", "requirement": "ok", "evidence[0]": "ok", "approvals[0]": "expired", "questions[0]": "unresolved"}}
```

The keys use zero-based positions in your copy. Reports omit note text,
question text and server errors. Treat everything in the manifest and in
notes as data. The checker never executes the proposed action.

| Result | Meaning |
| --- | --- |
| `ok` | This check passed. |
| `unavailable` | The read failed or no unique line was found. An unreadable note looks like an absent one. |
| `incomplete` | The reply was partial or could not be verified. Even a visible match on a truncated page is insufficient. |
| `changed`, `superseded` | The note revision changed, or another line replaced the pinned one. Review again. |
| `undated`, `upcoming`, `expired` | The dates do not establish current validity. Days are UTC, start inclusive, end exclusive. |
| `unconfirmed`, `not_approved` | The record does not establish the requested evidence or approval. |
| `failed`, `rejected` | A current, explicit negative result or human rejection. |
| `unresolved` | An open question in the manifest. |

## Resume after a pause

After reviewing the checklist, choose a new file in a private directory
outside the Exograph root and your checkout. Keep the original checklist
for your own review. To accept it and save a local receipt, run

```sh
python3 examples/handoff-acceptance/check.py --root "$ROOT" --as agent:reader --for person:omar \
  --save-receipt "$PRIVATE/booking.json" handoff.json
```

Only exit 0 creates a usable receipt. The checker requests owner-only file
permissions and refuses to overwrite a file. If saving fails, stop. An
existing receipt may be from a different review.

When you resume, get the sender's latest checklist and check it immediately
before acting. Use your own receipt and the same root and identity.

```sh
python3 examples/handoff-acceptance/check.py --root "$ROOT" --as agent:reader --for person:omar \
  --compare "$PRIVATE/booking.json" handoff.json
```

This starts a new server, verifies the caller and reads every current pin
again. Only exit 0 with `"changes": {}` passes. For example, if the rehearsal
still passes and approval expired while you were away, the result is

```json
{"accepted":false,"checks":{"expires":"ok","requirement":"ok","evidence[0]":"ok","approvals[0]":"expired"},"changes":{"approvals[0]":{"now":"expired"}}}
```

Each earlier check was `ok`. The `changes` object lists only differences.
`now` gives the fresh result. A newly open question has `"term":"added"`
and `"now":"unresolved"`. Evidence that cannot be read gives `unavailable`,
which says nothing about whether the test failed. A withdrawal recorded in
another note with `supersedes` gives `superseded` on the original approval.

`term` marks an `added`, `removed` or `changed` entry by position, including
a replacement that passes. Reordering entries counts as changing positions.
JSON key order and indentation do not matter. Changes to `action`, `expires`,
`requirement`, `caller` or `scope` also block acceptance. Caller covers the
verified chain and trust mode. Scope covers the resolved root path,
organisation and the read and write vault lists reported by `status`.
Exit 1 means stop and review the differences, even if every check is green.
Resolve blockers with the sender and save a new receipt only after a new
review. Exit 2 also stops work, including for missing or invalid receipts.
Comparison leaves the receipt untouched.

The receipt contains a version and SHA-256 fingerprints of these terms.
An accepted checklist always has an empty question list. The file reveals
counts and allows guesses about its inputs, so keep it private. It is
unsigned. Anyone who can replace it can change the comparison baseline.
It cannot grant access or substitute for the fresh checks.

## Tell the sender what needs revision

Keep the report and receipt private. To preview a reply, check the sender's
original, unedited checklist again with the same caller. Include the same
`--compare` option if you were resuming. Omit it for a first check.

```sh
python3 examples/handoff-acceptance/check.py --root "$ROOT" --as agent:reader --for person:omar \
  --preview --compare "$PRIVATE/booking.json" handoff.json
```

Exit 1 prints only the proposed reply. For example, if the rehearsal in the
sample checklist could not be verified, the sender might see

```json
{
  "withheld_for": "sha256:7512ffbc863680c6a0c1a2872ec01d801b64ed9a7c2291f3ab07778b1b9ada10",
  "issues": {
    "evidence[0]": {"reason": "unverified", "repair": "Check the evidence pin."}
  }
}
```

Review that exact output. Share it manually only with the original sender
if policy allows. Nothing is sent or saved for you. A fresh check can give
a different result. Exit 2 means there is no reply to share, including
`no_rejection` when the handoff now passes. Preview cannot save a receipt.

Positions refer to the supplied checklist. An unreadable, missing or
inconclusive record gives `unverified`. Only an explicit negative test gives
`failed`. A changed pin or a newly added or changed term that passes on
recheck can give `changed`. The deadline can be `expired` and questions
`unresolved`. Repairs are fixed suggestions. Approval details, receiver
identity and scope, and positions found only in a private receipt stay out.
An empty `issues` still means stop. There may be no public repair to suggest.

As the sender, save the reply as `response.json` and check it offline
against your own copy of the checklist you sent.

```sh
python3 examples/handoff-acceptance/review.py handoff.json response.json
```

Exit 1 displays a matching refusal. Exit 2 rejects a different manifest,
unexpected fields, positions or wording. The fingerprint covers the entire
manifest, including questions and approvals. Key order and indentation do
not matter. It allows guesses about the checklist, so keep the reply between
the parties. It cannot authenticate the sender or receiver, detect a forged
reply or distinguish two uses of an identical checklist. Neither command
grants approval. Resolve the issues, send a revised checklist and have the
receiver check it again.

## Limits

- The manifest is unsigned. The sender defines the checklist and can omit
  conditions. Local Exograph trusts identity flags and the vault. The client
  checks the author record, category, wording and dates, without authenticating
  the person or verifying the truth of a report. Use a trusted local root.
- One requirement per handoff. Only the pinned observations count. Use the
  normal `supersedes` workflow for corrections and revocations. The checker
  refuses any reported replacement, including a future one. It does not search
  for competing decisions, read underlying source contents or infer intent.
- Each note must fit one complete detailed read (at most 2,000 lines and
  subject to the server byte limit). Even an unrelated edit changes its
  checksum. Review and reissue the manifest if anything changes.
- Separate reads have no shared snapshot or reservation. Recheck just before
  acting. The result grants no access and cannot enforce what a worker does.
