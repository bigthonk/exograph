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
cargo build --locked
python3 eval/restore/run.py --binary target/debug/exograph
```

Alice's private trial note and the shared recipe are committed by the
fixture owner. Scout, acting for Alice in one local MCP session, reads both
and a line pinned to the first of two commits. Scout writes a decision in
`org/timing.md`. Local Exograph leaves it untracked. The shared write log
counts one redacted note. The matching read entry lives in Alice's vault
([contract §§5.2, 7.5 and 7.7](../../docs/CONTRACT.md)).

The drill stops the server, refreshes the index offline, records answers via
one-shot calls and copies the files. It removes its original root and local
upstream before rebuilding each destination. A successful run prints three
controls and `PASS`. A mismatch exits nonzero.

| Restore input | Expected result after `sync --no-fetch` |
| --- | --- |
| Config, mirrors and fresh vault clones | The recipe survives. Reading the decision returns `not_found`. |
| Full copy minus Scout's shared session log | The text and exact author survive. The write ID and all served evidence links are gone. |
| Full copy minus Scout's private read log | The shared write ID survives. Alice loses just the private evidence link. |
| Full copy | File modes, bytes and tool answers match. Alice sees all three links. Bob sees only the recipe and code, and gets `not_found` for Alice's note. The pin still reads 12 minutes even though HEAD says 15. |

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
   exograph call --root "$CHECK" --as person:alice read "{\"anchor\":\"$PIN\"}"
   exograph call --root "$CHECK" --as person:alice read '{"vault":"person/alice","note":"trial.md","verbosity":"detailed"}'
   exograph call --root "$CHECK" --as person:alice read '{"vault":"org","note":"sources/recipe.md"}'
   exograph call --root "$CHECK" --as person:bob read '{"vault":"org","note":"timing.md","verbosity":"detailed"}'
   exograph call --root "$CHECK" --as person:bob links '{"vault":"org","note":"timing.md","kind":["evidence"],"direction":"out"}'
   exograph call --root "$CHECK" --as person:bob read '{"vault":"person/alice","note":"trial.md"}'
   ```

   Alice should see all three evidence links and be able to read each target.
   Bob should see the same decision, with only the recipe and code as evidence.
   Only the last command should fail with `not_found`. Check the complete author
   (including ID, chain, owners and trust), write ID, checksums, evidence
   targets and pinned text before resuming writes. If anything differs, keep
   the backup intact and repeat into another empty directory.
