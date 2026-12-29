# Why can't we reuse the sign-off?

Both approvals are still on the page. One write log is gone. In the
[kitchen drill](../../eval/integrity/README.md#which-kitchen-decisions-still-stand),
delivery needs either vote, so the other approval still has supporting evidence.
Restart needs both. Its owner should check the lost log before asking anyone
to vote again.

Run the example from the repository root with Python 3.11+ and the portable
binary. The tests create disposable homes, receipts and vaults, remove the
log, compare the two rules and put the log back.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 -I -B examples/approval-explanation/test_explain.py -v
```

Set `EXOGRAPH_BINARY` to use another build. The explanation itself needs only
Python and this checkout.

## Check one decision

Use a trusted operator and a stopped, local schema-2 copy. The operator must
be allowed to inspect the entire shared `org` vault, its author records and
logs. The [integrity helper](../../eval/integrity/check.py) scans that vault
to determine which write reached a line. It never needs a private vault.
Keep the inputs and results private. Use only evidence the intended reader can
see in one authorized view. Never combine readers' answers.

1. Retain the original detailed, single-line `note_append` receipt for each
   vote. The drill uses one decision per `org` note named `<action>.md`,
   for example `delivery.md`. Actions start with a lowercase letter and use
   lowercase letters, digits and hyphens. Use a person's direct, stated
   `decision` with the exact words “Approve the delivery.” or “Deny the
   delivery.”, substituting the action. Use a full observation day
   (`YYYY-MM-DD`) without an effective-date qualifier. A year or month
   alone leaves validity unknown.
2. At review time, protect each receipt **together with** the proposal
   digest it concerned. The vote text alone cannot identify a revision.
   Use the [decision-policy proposal](../decision-policy/README.md#verify-the-reviewer)
   for a routed case. Use its `proposal`, which includes the choice and
   rationale, never its earlier `snapshot`. For the synthetic kitchen example
   below the value is `evaluate.digest({"action": "delivery", "revision": 1})`.
   If the binding was lost, use `null` for that vote's digest.
3. Have the policy owner provide the current directory for `org` and the required
   assignments independently of the surviving votes. For the synthetic example,
   set `POLICY=examples/approval-explanation/kitchen.json` to use the
   [kitchen directory](kitchen.json) in the decision-policy format.
   The sample below uses a stricter two-vote rule for delivery to illustrate
   the hold. The original kitchen drill uses `any` for delivery.
   Keep every required slot even when its receipt is
   missing. Both receipts below are placeholders. Left as `null`, they
   produce two `missing_receipt` checks on a complete read. For the lost-log
   example, fill in **both** original receipt objects, including the one
   whose log is now gone. Use one or two slots, `any` or `all`, canonical reviewer names
   or registered aliases, the required roles and the first UTC day each
   assignment is no longer valid. Two roles with the same owner cannot
   establish two independent votes.

```json
{
  "action": "delivery",
  "rule": "all",
  "slots": [
    {
      "reviewer": "person:alice", "role": "dispatch", "expires": "2099-01-01",
      "proposal": "d393657acc8a12dbaa5d2cda2c818a95c410955a0700fbf08f535efb24e1683f",
      "receipt": null
    },
    {
      "reviewer": "person:bob", "role": "safety", "expires": "2099-01-01",
      "proposal": "d393657acc8a12dbaa5d2cda2c818a95c410955a0700fbf08f535efb24e1683f",
      "receipt": null
    }
  ]
}
```

4. Obtain a fresh, complete detailed `read` of the note as the reader.
   Stop writers before reading and leave them stopped through the check.
   If the index is missing or was restored, have the operator rebuild it
   separately with `exograph sync --root "$ROOT" --no-fetch` before the read.
   Confirm the current proposal independently and supply its 64 lowercase
   hex digits as `CURRENT`. Never copy them from an incoming sign-off.
   Use a private location outside the root for the files.

```sh
exograph call --root "$ROOT" --as person:alice read \
  '{"vault":"org","note":"delivery.md","verbosity":"detailed"}' > "$READ"
python3 -I -B examples/approval-explanation/explain.py \
  --root "$ROOT" --read "$READ" --trusted-policy "$POLICY" \
  --record "$RECORD" --expected "$CURRENT" --on "$(date -u +%F)"
```

## Read the report

Read the overall `condition` and `next` first. The `checks` follow the slot
order and cite the current line number when identifiable. For example, if
both votes are required and the second log is lost, the report looks like this.

```json
{
  "reason": "missing_second_vote",
  "condition": "Both votes are required. Only one can be verified.",
  "next": "Follow the check for the other vote.",
  "checks": [
    {
      "reason": "approval",
      "condition": "The approval matches the receipt, role and proposal.",
      "next": "Confirm the proposal and authority through the normal approval process.",
      "line": 12
    },
    {
      "reason": "missing_write",
      "condition": "No unique logged write matches this line and receipt.",
      "next": "Ask the operator to compare this write log with the backup.",
      "line": 13
    }
  ]
}
```

- `missing_authorship` means the name on the line survived without its
  author record. Check that file instead. After any repair, rebuild, read
  again and repeat the check.
- `wrong_note`, `wrong_action`, `changed_proposal` and `expired_authority`
  point to different checks of the note, wording, revision and assignment.
  For an invalid input, check the file or argument named in `next`.
- A visible empty note can have missing receipts. If a receipt names a
  line absent from the read, `missing_line` asks you to compare the two.
- `supported` or `valid_alternative` describes the evidence only.
  `explicit_denial` requires an actual matching refusal on every path to
  approval. Under `any`, one person holding both roles can rule out both
  paths only if the refusal verifies for each role. Conflicting votes by
  that person require review. A missing vote counts neither way. An incomplete or unreadable
  view gives `unavailable` without exposing names or receipt contents.

Exit 0 means a report was produced, including a hold or unavailable result.
Invalid command syntax exits 2. **Never use this as an authorization gate.**
The command only reads files and prints an explanation. It cannot authenticate
a local identity, prove human consent, verify the honesty or freshness of the
files, establish authority at signing time or detect coordinated edits. Check
those separately, including [live reviewer eligibility](../decision-policy/README.md#verify-the-reviewer)
where applicable. A route or agent credential cannot replace a person's vote.
This example assumes one current vote per person. Resolve competing records,
other vote formats and other vaults separately.
