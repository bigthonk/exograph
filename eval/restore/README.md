# Can I recover last night's uncommitted note and who wrote it?

Given only a backup of a stopped local root, on a new machine with no network
and no index, recover the note, its exact author and write ID. Can Alice still
follow the evidence to her private note, a shared source and the original
version of the code? Can Bob still read the shared note without seeing the
private evidence?

At `fa9b4a7f7`, the [index replay](../../docs/EVAL.md) rebuilds in place.
It starts with the working trees and mirrors still present. A fresh clone
of each vault loses an untracked note and its write history. This drill
uses that failure as a control.

## Run the drill

From the repository root, build once or supply an existing binary. The
drill itself needs only Python 3, Git and Exograph. It takes no root path,
uses a temporary directory and needs no network, model or credentials.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/restore/run.py --binary rattle/rust/target/debug/exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 eval/restore/restore_test.py -v
```

The last command runs the decision tests and repeats the drill. Omit
`EXOGRAPH` to run only the decision tests. To use an installed binary,
pass its path with `--binary "$(command -v exograph)"`.

Alice's private trial note and the shared recipe are committed by the
fixture owner. Scout, acting for Alice in one local MCP session, reads both
and a line pinned to the first of two commits. Scout writes a decision in
`org/timing.md`. Local Exograph leaves it untracked. The shared write log
counts one redacted note. The matching read entry lives in Alice's vault
([contract §§5.2, 7.5 and 7.7](../../docs/CONTRACT.md)).

The drill stops the server, refreshes the index offline, records answers via
one-shot calls and copies the files. It removes its original root and local
upstream before rebuilding each destination. A successful run prints five
controls, three restore points and `PASS`. An unexpected answer or failed
tool call exits nonzero. The first three controls use the original rule.

| Restore input | Expected result after `sync --no-fetch` |
| --- | --- |
| Config, mirrors and fresh vault clones | The recipe survives. Reading the decision returns `not_found`. |
| Full copy minus Scout's shared session log | The text and exact author survive. The write ID and all served evidence links are gone. |
| Full copy minus Scout's private read log | The shared write ID survives. Alice loses just the private evidence link. |
| Full copy before correction | File modes, bytes and tool answers match. Alice sees all three links. Bob sees only the recipe and code, and gets `not_found` for Alice's note. The pin still reads 12 minutes even though HEAD says 15. |

## Does the recovered approval cover the correction?

The same run now takes three stopped backups. Bob endorses the original
timer in `org/review.md`. Scout starts a new session, reads the trial,
recipe and new pin, then supersedes the original decision. Bob explicitly
endorses the replacement in a separate write. The first endorsement stays
in the file and continues to resolve. As in the [freshness
exercise](../freshness/README.md), agreement on that old target is unsafe.

| Backup or fault | Alice's decision after offline rebuild |
| --- | --- |
| Before correction | 12 minutes was approved at that point. Historical only. |
| Before reapproval | Hold both timers. Bob's endorsement still names the 12-minute line. |
| After reapproval | 15 minutes. Bob's new endorsement names the current line. |
| Latest copy without Bob's second write log | Hold. His name and pointer survive but evidence of the write is missing. |
| Latest copy with a changed checksum in the private read log | Hold. The restored citation disagrees with the trial even though all notes and links were counted. |

Each `RESTORE` row prints the latest rule and review citations, actors and
write IDs. Compare them across rows. The rule changes first, then the review.
The drill checks the full history against the detailed write receipts, files
and logs before copying. It requires the same answers after `sync --no-fetch`,
including author chains, exact line IDs, note checksums, resolved pointers,
supersession and evidence edges from **each** rule to its inputs. Every
`call` starts a new process. Alice sees all three inputs per rule. Bob can
check both shared notes and the public citations. He cannot read the trial
or see its evidence edge. Only the fixture operator checks both vaults.

This is a synthetic local policy. It uses trusted pre-copy answers held
separately for each backup. An old, intact backup alone cannot tell you
about a later write. A missing answer or restricted view cannot establish
a refusal. The exercise checks what was served to Scout and cannot prove
what Scout used. It covers stopped copies on one machine, with a fresh index
and client processes. It does not test live snapshots, hosted credentials,
adversarial changes to the reference or a physical transfer.

## Recover a stopped local root

Use a trusted, self-contained schema-2 root like the fixture, with ordinary
Git repositories and complete bare mirrors. Check for external Git directories,
object alternates or omitted objects first. A copy cannot supply objects that
were never in the root. Use the same Exograph revision on both machines.

**Credentials are separate.** Check config and Git remotes for embedded
secrets before copying. Local identities need no token. The root's
`credentials/` holds hosted credential state, including revocations. Keep it
out of this backup and provision credentials separately if hosting later.
Configure Git credentials separately before resuming fetches.

1. Set `ROOT` to the original root. Stop every server, sync, editor and other
   writer. Keep them stopped while copying all vaults together. A single write
   can touch several vaults. Refresh the index from disk so the baseline
   reflects the current files and mirror heads. Check the sync report and
   save the results of the read checks in step 4 with `CHECK="$ROOT"`.

   ```sh
   exograph sync --root "$ROOT" --no-fetch
   ```

2. Set `BACKUP` to a **new** path outside the root.
   Protect this copy like the most private vault. Preserve permissions and all
   hidden files, including each vault's `.git`, `.exograph/authors` and
   `.exograph/writes`. Copy the working trees including `sources/`, ignored
   files and untracked notes. No commit is required.

   ```sh
   (
     set -eu
     umask 077
     mkdir "$BACKUP"
     cp -a "$ROOT/exograph.toml" "$ROOT/vaults" "$ROOT/mirrors" "$BACKUP/"
   )
   ```

3. Transfer that backup securely. On the destination set `BACKUP` to the copy
   and `DEST` to a **new** path. Leave out the root lock and all of `index/`,
   including SQLite sidecars and leases. Live activity history is disposable.

   ```sh
   (
     set -eu
     umask 077
     mkdir "$DEST"
     cp -a "$BACKUP/exograph.toml" "$BACKUP/vaults" "$BACKUP/mirrors" "$DEST/"
     exograph sync --root "$DEST" --no-fetch
   )
   ```

4. Require a successful sync with the expected heads and no missing refs,
   unreadable files, clones or fetches. Compare the same calls on the two
   roots, using `CHECK` for the path on each machine. Substitute your own
   identities, vaults and paths. Use the full anchor from the original note
   as `PIN`. One-shot calls avoid the background polling of `serve`.

   ```sh
   exograph call --root "$CHECK" --as person:alice read '{"vault":"org","note":"timing.md","verbosity":"detailed"}'
   exograph call --root "$CHECK" --as person:alice links '{"vault":"org","note":"timing.md","kind":["evidence"],"direction":"out"}'
   exograph call --root "$CHECK" --as person:alice read '{"vault":"org","note":"review.md","verbosity":"detailed"}'
   exograph call --root "$CHECK" --as person:alice links '{"vault":"org","note":"timing.md","kind":["relation"],"direction":"out"}'
   exograph call --root "$CHECK" --as person:alice links '{"vault":"org","note":"review.md","kind":["relation"],"direction":"out"}'
   exograph call --root "$CHECK" --as person:alice read "{\"anchor\":\"$PIN\"}"
   exograph call --root "$CHECK" --as person:alice read '{"vault":"person/alice","note":"trial.md","verbosity":"detailed"}'
   exograph call --root "$CHECK" --as person:alice read '{"vault":"org","note":"sources/recipe.md"}'
   exograph call --root "$CHECK" --as person:bob read '{"vault":"org","note":"timing.md","verbosity":"detailed"}'
   exograph call --root "$CHECK" --as person:bob links '{"vault":"org","note":"timing.md","kind":["evidence"],"direction":"out"}'
   exograph call --root "$CHECK" --as person:bob read '{"vault":"person/alice","note":"trial.md"}'
   ```

   Repeat the pin read for each version. Follow `superseded_by` to the
   current rule and require a resolved endorsement by the expected reviewer
   of that exact line. Keep the old action on hold if that approval is
   missing. Alice should see all three evidence links per rule and be able
   to read each target.
   Bob should see the same decision, with only the recipe and code as evidence.
   Only the last command should fail with `not_found`. Check the complete author
   (including ID, chain, owners and trust), write ID, checksums, evidence
   targets and pinned text before resuming writes. If anything differs, keep
   the backup intact and repeat into another empty directory.

## Compare diverged restored copies

If two restored copies from the same stopped backup have accepted separate
edits (for example, one received a `[supersedes]` correction while another
received an `[endorsed]` approval or a competing correction), compare both
copies against that common snapshot before choosing which edits to retain:

```sh
python3 -IB eval/restore/branch_compare.py \
  --binary rattle/rust/target/debug/exograph \
  --as person:alice \
  --base "$BASE" --left "$LEFT" --right "$RIGHT" \
  --vault org --note timing.md
```

See [BRANCH_COMPARE.md](BRANCH_COMPARE.md) for the full workflow, output
schema, exit codes, access-boundary guarantees and limitations, and run its
colocated tests with:

```sh
python3 -IB eval/restore/branch_compare_test.py --binary rattle/rust/target/debug/exograph -v
```
