# Could my notes look intact after I lost the records of who wrote them?

Yes. Take a complete copy of a local root, delete an author record, a write log or one
cross-vault read line, and rebuild the index. The text of the notes is the same, and
`status` gives the same answer, with `rejected_authors: 0` and `unreadable: 0`. The
loader takes an absent file for one that never existed (`load_root` in
[`load.rs`](../../rattle/rust/crates/exo_notes/src/load.rs)).

`check.py` reads the files themselves and says what they show is gone. It is a prototype
in this folder. The eight tools and the file formats are unchanged.

## Run it

```sh
cargo build --release --locked
python3 eval/integrity/run.py          # the controls, about ten seconds
python3 eval/integrity/check_test.py   # the checker alone, no binary needed
```

`run.py` starts from the complete copy of [`eval/restore`](../restore/README.md) (#382).
It adds a second session by Scout, a session by Bob and a note in the older forms, then
damages one fresh copy at a time. For Alice and Bob it takes `status`, detailed `read` and
evidence `links` on three notes. On the complete copy it checks the text, counts, authors,
write ids and evidence. On a damaged copy every answer must differ from those in exactly
the expected way. It then runs the checker, copies the lost file back and requires the
original answers again.

The portable build cannot clone the fixture's local repository yet. Let the reference
build write the fixture and the portable one do the rest:

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/integrity/run.py --fixture-binary target/release/exograph \
  --binary rattle/rust/target/release/exograph
```

## Can the next shift hand the ovens over to Bob?

Both `run.py` commands above include this question. The kitchen requires direct approval by
`person:bob` in `org/handover.md`. Each copy gets fresh reads as Alice and Bob.
Even after Bob's author file disappears, both still see his name on the approval
and `actor: person:bob`. After his log disappears, even `origin: record` survives.
Neither answer alone clears the handover.

The drill keeps the original detailed `note_append` receipt in memory to identify
the exact approval. For each reader, `check.approval_review` compares the detailed
`read` with the restored org files. It checks the line and stamp, the author
record's hash and direct human identity, and the write credited to that occurrence
of the line. The receipt cannot replace either file.

| Restored copy | Choice and review |
| --- | --- |
| Complete, or missing only Scout's record, log or a private read line | Hand over. The review list is empty |
| Missing Bob's author record or his write log | Withhold. `HOLD` names the visible note, line id, affected record or write and recovery steps |
| Missing both the handover note and its log | Withhold. `unavailable` gives no record details |

The three older facts stay visible in every case. A hold says the approval cannot
be verified. It says nothing about refusal or misconduct. Follow the
[recovery steps](#check-a-restored-root) below, then repeat the read and the
comparison. The drill does this for every copy. If verification remains impossible,
keep the choice on hold and seek fresh approval.

This is a synthetic client policy for a single-line decision in the shared vault.
It assumes a trusted receipt and a stopped copy. It cannot discover arbitrary
approvals, authenticate a local identity or detect coordinated edits to the inputs.
It checks only a decision the reader can see and never consults private evidence.
The separate whole-root inventory is for the operator alone. Running `check.py`
by itself checks file integrity and makes no decision about approvals.

## Which kitchen decisions still stand?

Both [run commands](#run-it) also print four `PROJECT` rows. The drill saves a
second snapshot with six shared decisions. It rebuilds a complete copy and three
separate copies missing Bob's author record, one of his session logs or both.
Alice and Bob each read every decision again after each loss and repair. The
numbers beside each outcome count verified approvals and denials, in that order.

| Decision | Required sign-offs | Complete | Log gone | Record gone, with or without log |
| --- | --- | --- | --- | --- |
| Delivery | Either | Approved 2/0 | Approved 1/0 | Approved 1/0 |
| Restart | Both | Approved 2/0 | Hold 1/0 | Hold 1/0 |
| Extension | Both | Denied 1/1 | Denied 0/1 | Denied 0/1 |
| Overtime | Either | Denied 0/2 | Hold 0/1 | Hold 0/1 |
| Inspection | Either | Approved 1/1 | Approved 1/1 | Hold 0/1 |
| Cleanup | Alice alone | Approved 1/0 | Approved 1/0 | Approved 1/0 |

Alice's approval suffices for delivery. Restart needs Bob's too. Alice's refusal
rules out the extension, but she cannot rule out overtime alone. Bob signed the
inspection in a separate session, so that approval survives loss of the first log
and still depends on the same author record.

The drill keeps the required reviewers in `run.POLICY` even if a receipt is lost.
For each reviewer, `check.decision_review` runs `approval_review` on the reader's
detailed answer and that person's receipt. The statement must match the decision
exactly. For example, `org/restart.md` accepts only `Approve the restart.` and
`Deny the restart.` as votes.
Missing, hidden or unverifiable evidence contributes neither vote. A denial
requires enough verified refusals to rule out every way to approve. Otherwise
an unresolved choice stays on hold. After [recovery](#check-a-restored-root),
repeat the reads and checks before acting.

This example assumes one trusted receipt per vote, one current vote per person
and one known decision per org note. It does not interpret free text, reconcile
conflicting votes or grant access. Only verified counts and outcomes appear in
the project rows. Keep receipts and the operator's inventory private.

## Does yesterday's approval let the kitchen act today?

Both [run commands](#run-it) print `AUTHORITY` rows for the complete project.
Alice and Bob each read the decisions. The drill keeps those reads and receipts
fixed and varies the evidence of kitchen membership for the next UTC day.
Each row reports how many approvals still verify and whether the action can proceed.

| Decision and evidence on the action date | Verified approvals | `fixed-at-adoption` | `current-member` |
| --- | ---: | --- | --- |
| Cleanup, member | 1 | Permitted | Permitted |
| Cleanup, only yesterday's membership available | 1 | Permitted | Hold |
| Cleanup, membership explicitly revoked | 1 | Permitted | Revoked |
| Delivery, one revoked and the other unknown | 2 | Permitted | Hold |
| Delivery, one revoked and the other a member | 2 | Permitted | Permitted |
| Restart, the same two people but both required | 2 | Permitted | Revoked |

To repeat the check, use the same inputs as `decision_review` and supply a
policy, a Python `datetime.date` and the role evidence visible to this reader.
For example, in `run.authority`, with `day` set to the action date, use

```python
history, permission = check.authority_review(
    root, reads["delivery"], "delivery", *POLICY["delivery"], receipts["delivery"],
    policy="current-member", action_date=day,
    membership={(ALICE, day): "revoked", (BOB, day): "member"})
```

Here `history` is `("approved", 2, 0)` and `permission` is `"permitted"`.
Both policies require verified votes written by the end of that UTC day.
The cutoff uses the credited write log. It cannot reconstruct an earlier
version of a changed note. The named reviewers are assumed eligible at adoption.
Only `current-member` checks their role again, and only when the reader was
served the full shared note. Membership alone cannot supply a missing vote.
Explicit revocation closes a named reviewer's path even if their receipt is
missing. A verified refusal closes its own path under either policy. Enough
refusals give `denied`. If revocations close the remaining paths, permission
is `revoked` and the refusal count stays unchanged.

The role map is a trusted daily snapshot for one synthetic role. Omit entries
the reader cannot see. An absent, differently dated or unrecognized status
leaves that path unresolved. On `hold`, seek fresh evidence and repeat the
check. Act only on `permitted`. The drill never queries a directory, infers
membership from vault access or changes permissions. It cannot authenticate
the snapshot or distinguish changes within a day.

## What each loss looks like

| Removed | `status` | Detailed `read` and `links` | `check.py` |
| --- | --- | --- | --- |
| Nothing | baseline | baseline | No loss found |
| Scout's author record | same | Three lines turn from `record` to `implicit`. Scout stays the author, but that it acted for Alice, its owner and its client are gone, with three write ids and their evidence | 1 record missing, named by 3 writes and 3 lines |
| Bob's author record | same | Bob becomes implicit. The write id and recipe link disappear | 1 record missing, named by 1 write and 1 line |
| One session's write log | same | Authors stay. Two write ids and their evidence are gone | At least 2 writes missing, by number and id. 2 lines without an entry |
| One cross-vault read line | same | Alice loses one link to her private note. Bob's answers do not change | Unexplained: 0 of 1 left-out notes named for that write |
| The newest write log | same | Authors stay. Bob's write id and its link to the recipe are gone | Unexplained: 1 line without an entry |
| The newest write log and its note | one note and one line fewer | `not_found` | Nothing. The inventory names both files |

## What can be detected

**Named by the logs that are left, but not there.** The verdict is `INCOMPLETE`.

| Not there | Evidence | Count given |
| --- | --- | --- |
| Author record | A write entry that names this vault has an author id with no record. The server writes the record first | Writes and lines that name it |
| Write entries | A read line in another vault names a write that is not logged. Or the vault's `order` has a gap, and every entry with an `order` names the vault. In both cases the vault's log has no unfamiliar line | A lower bound: the larger of the two |

**Seen, but there may be nothing to recover.** The verdict is `REVIEW`.

| Seen | Or else |
| --- | --- |
| An entry with a line in its note counts more left-out notes (`redacted`) than read lines name. The checker gives both numbers | The write was interrupted before the read line, or the note's vault was already gone |
| A line stamped with an author id that no write entry holds, or whose record is absent when no entry names it | Someone edited or pasted the line |
| An absent author record or a gap in the `order`, when the entries are older and do not name their vault | The log was copied from another vault |
| A line without an entry, in which a code anchor touches a stamp or a link with a stamp. The checker does not decide which stamp counts | Someone edited the line |
| Read lines in several vaults for the same place of one write. The checker names the vaults and the places, and cannot tell which line is right | A log was copied to a vault where it replaced nothing |
| A number missing from a session. Sessions number their writes across vaults | The server skipped a number after a failed write |
| A record or log line that is not as a server writes it, a write logged twice, or an entry in the folder of another vault than it names | An append was cut short and lost no write, or someone reformatted the file |
| More log than Exograph reads: about 512 MiB of entries in a vault, or 128 MiB of read lines in all, by the size it counts them as | Nothing is lost on disk, but the index leaves out the rest |

One lost write can show up in more than one of these. A read line can name a lost write
while a gap stays uncertain because older entries do not name their vault. If the vault's
log has no unfamiliar line, the write is then missing and the gap unexplained.

**Only an earlier inventory or a backup shows these.**

- The end of a log together with the notes it wrote, or a whole vault, when nothing left
  refers to them.
- An author record that no entry or stamp names.
- A read line lost for a write whose lines have since been edited out of the note.
- A gap at the end of a vault's log once writing has resumed. The next write takes one more
  than the highest number left, so it uses a lost number again. A read line or a stamped
  line of the lost write may still show it.

An inventory names the files that changed, not what was in them. Only a backup can say
whether a line without an entry was ever logged, which evidence a lost entry held, or
which vault a lost read line was in. Even a backup may have been taken too early or too
late to hold it.

Nor does the checker see every copied log. An entry that names no vault, copied together
with its author record, looks like an older form and like a write that never landed.

The checker is stricter than the server, which also reads some forms it never writes.
Those come up for review, and nothing they name is called missing. A log line in the form
and place in which a server writes it is taken at its word. The checker does not test
whether a server would have accepted its text, so a log edited by hand with care can name
a record that never was. `status` also rejects a record that has the id of an author configured in
`exograph.toml` but other fields. The checker does not read that file, so look at both.

## Older notes are not damaged notes

These forms are counted under `older form, not a loss` and never change the verdict:

- a line with no stamp, or a stamp with no author id;
- a version 1 author record, which has no chain, owners or identity trust;
- a write entry with no `order`. Gaps are looked for only among entries that have one.

An entry with no `redacted` count is not expected to have read lines. A write that was
logged but has no line in its note, as after an interruption, is not a loss either. A
note over 8 MiB is not indexed, so its lines are not looked at.

## Check a restored root

To check your own root, use [`scripts/check-memory`](../../scripts/check-memory/README.md).
It runs this checker, has separate exit codes for damaged and unverifiable roots, and
withholds note paths by default. The steps below use the checker directly.

The checker needs Python 3.10 and a stopped schema-2 root. It opens files for reading only.
Its output and the inventory hold vault names, note paths and write ids, but no note
text. Protect them like the most private vault.

1. Before copying, with every writer stopped, record what is there. `--save` takes a new
   file outside the root and creates it readable by its owner only. Fix or understand any
   finding first: an inventory of an incomplete root cannot show what was already lost.

   ```sh
   python3 eval/integrity/check.py "$ROOT" --save "$INVENTORY"
   ```

2. After restoring, before anything writes, compare.

   ```sh
   python3 eval/integrity/check.py "$DEST" --previous "$INVENTORY"
   ```

   Exit code 0 means no loss was found, 1 means something is missing or unexplained, and
   2 means the root could not be checked. A log may have grown since the inventory. A
   record or log that is not at its path counts as missing, even if someone moved it. Any
   other change is up for review, with the number of lines before and now: it may be an
   edit that lost nothing.

3. For each finding, follow the instruction printed under it. In every case:
   - Keep all writers stopped until the root is recovered or you accept the loss.
   - Keep a copy of what is here, then copy the named file back from a backup. Do not
     replace a log that has lines the backup's lacks: they may be the only trace of a later
     write. Keep both files. Joining them is left to #419.
   - If there is no backup, the vault's own git may hold a record that was committed once:
     `git -C "$DEST/vaults/org" log --all -- .exograph/authors/ID.md` finds the commit.
     Local mode commits nothing by itself.
   - Rebuild with `exograph sync --root "$DEST" --no-fetch` and check again.

4. **If no copy exists, leave it missing.** Do not type a record from the name on a
   stamp, or an entry from the lines of a note. `(by:scout@…)` does not say whom Scout
   acted for. The checker prints the id and stops there. Exograph marks such an author
   `origin: "implicit"`.

The inventory is this evaluation's own file, a JSON object of paths with sizes,
checksums and line counts. Compare with the version of `check.py` that saved it. A supported manifest and guided recovery are #419. Showing
any of this in `status` would change the frozen contract and needs a decision.
