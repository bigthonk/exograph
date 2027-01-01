# Does a hosted reader still see the correction after a binary swap?

Run this alongside the [local release drill](../launch_upgrade/README.md)
and [installed handoff](../installed_handoff/README.md). After verifying
the release archives, unpack both in separate staging directories and
point this check at their executables. It needs this checkout, Python
3.9+, Git and permission to bind a loopback socket. Use trusted binaries.
The drill runs offline, installs nothing and accepts no existing root.

```sh
# From the checkout, with both executables already on disk
old=target/0.1.0/exograph-v0.1.0-x86_64-unknown-linux-musl/exograph
new=target/0.2.0/exograph-v0.2.0-x86_64-unknown-linux-musl/exograph
python3 eval/hosted_upgrade/run.py --old "$new" --new "$new"
python3 eval/hosted_upgrade/run.py --old "$old" --new "$new"
python3 eval/hosted_upgrade/run.py --interrupt --old "$old" --new "$old"
python3 eval/hosted_upgrade/run.py --interrupt --old "$new" --new "$new"
python3 eval/hosted_upgrade/run.py --interrupt --old "$old" --new "$new"
python3 eval/hosted_upgrade/run.py --stale-rollback --old "$old" --new "$old"
python3 eval/hosted_upgrade/run.py --stale-rollback --old "$new" --new "$new"
python3 eval/hosted_upgrade/run.py --stale-rollback --old "$old" --new "$new"
EXOGRAPH="$new" python3 eval/hosted_upgrade/run_test.py -v
```

Only exit 0 and `PASS` mean the drill saw every expected outcome, including
the pause on an older snapshot in `--stale-rollback` mode. `CONTROL` means
both binaries report the same version. Only `UPGRADE` exercises a
version change. Exit 1 means the drill failed, including any inconclusive
read or failed restore. Exit 2 covers missing arguments or executables.
Exit 3 means the pair is outside this fixture's release matrix or a complete
MCP tool list lacks `status`, `read`, `search` or `note_append`. This is
`UNSUPPORTED`. A failed discovery request, partial list or missing evidence
from an advertised tool fails the drill. The matrix covers
0.1.0, 0.2.0 and 0.3.0 as controls and accepts upgrades in release order. Extend
`VERSIONS` in release order when checking another release.

The 0.1.0 and 0.2.0 controls and the upgrade between them passed with the published Linux x86-64
musl binaries, including a restore with the old release in each run.
Run all three `--interrupt` commands for your pair to compare recovery
with and without a version change. The live tests use one executable
to inject faults independently of a version change.

## The stopped upgrade

1. The [hosted identity fixture](../hosted_identity/README.md) creates
   a private temporary root, home and local Git upstream. The old binary
   issues four one-hour credentials. Over MCP, the builder gives
   quartzqueue five retries. Alice's assistant reads that decision and
   supersedes it with a limit of two, citing message `m2` of *Retry review*.
   It also saves a private locker note at the same path in Alice's vault.
2. Read the baseline, stop the service cleanly and copy the stopped root,
   including hidden files, index and credential state, inside the private
   temporary directory. Start the replacement on the original root.
3. After the replacement stops, even if its comparison failed, restore
   the backup to a different root and start the old binary there. A
   successful recovery cannot turn a failed upgrade into a pass.

Each start opens fresh sessions with the original credentials. Authenticated
`status` must report the expected server version, chains and read/write
vaults. Readers reconnect over TCP within those sessions before the
comparison. The assistant and team reviewer must find both lines and agree
on the exact note, IDs, authors, credential trust, replacement links and
resolved citation. They open the citation by title and check the source
path, checksum and full passage. Search ranking can change.

The assistant must still read and find the canary. The builder, reviewer
and Dana must each get the same `not_found` as for a nonexistent vault
and a complete search with zero hits. Dana also gets these checks for the team
decision. A missing hits list, partial search, unreadable file or transport
error fails. The live tests alter replies and remove a source from the
stopped upgraded root to check the verdicts and independence of recovery.
Without `EXOGRAPH` only the input and discovery tests run.

## Lose the acknowledgement

Add `--interrupt` to the same command to test the overlap with
[hosted restart](../hosted_restart/README.md). The assistant saves its
private note before correcting the team decision. A private socket pair
forwards the correction once. The harness checks and retains the complete
successful upstream receipt for comparison, then closes the connection
without sending the writer a byte. The writer sees a disconnect and the
outcome is **unknown**. The old service stops without another tool call.

The drill preserves the stopped original and a separate backup, then starts
the replacement on a copy of the original. The team reviewer opens the
known path in a fresh session. The drill compares the line and write IDs,
checksum, text, author, link and citation with the accepted correction.
The harness never sends the intercepted receipt to a reader. No write is
retried, even on an empty search or an incomplete read. Either leaves
the drill without enough evidence to pass. Dana's view must also have
zero notes and lines, with no hidden write ID, line ID or checksum in
replies or headers.

The drill stops the replacement, deletes its copy's `index/`, runs
`sync --no-fetch` with the replacement binary and repeats the hosted checks.
Even if the upgrade fails, it starts the old binary on a separate restore.
At each stopped checkpoint (original, replacement, rebuilt, rollback),
`note 1 log 1` means one copy of the correction across Markdown files and
one matching write log entry. The drill checks its credential reference,
author, write ID and before/after checksums. A log entry alone cannot establish
that a write landed. Both same-version controls and the cross-version
run gave these counts at all four checkpoints on Linux x86-64 musl.

## Roll back past an acknowledged correction

Run the three `--stale-rollback` commands above separately from `--interrupt`.
This time the writer gets the reply. The drill stops and backs up the old
service **before** the correction, restarts it on the original root and
records the correction there. The assistant and reviewer must agree on the
corrected decision and its source. The harness keeps their verified detailed
read in memory alongside the original read. This receipt includes the vault,
path, checksums, line and write IDs, authors, replacement links and citation.
Neither disposable copy supplies the receipt.

Start the replacement on a copy of the corrected root, the old release on a
separate restore of the backup, then the replacement again on its newer copy.
At each start, after authenticated `status`, the reviewer reads the known
team path once before any search. The drill sends no repair writes. Expect
these lines among the results of the upgrade run:

```text
replacement matches receipt
rollback status OK 0.1.0
rollback PAUSE historical decision, acknowledged correction missing
rollback restricted reader PAUSE denied
recovery matches receipt
PASS
```

The historical answer is valid for the snapshot. **Pause any action based
on it.** Only an exact match to the newer observation and source verifies
recovery. Changed authority, an unavailable read or incomplete search fails
the drill. The restricted reader's denial is expected from the fixture's
known access rules. Its `not_found` must match an absent vault and its
complete search must be empty. A missing answer never counts as an empty
search or evidence that a decision was withdrawn.

The receipt lasts one run and covers one observed decision. It cannot detect
a correction nobody observed or establish the newest state of another
service. The servers may maintain their own indexes and logs during startup
and shutdown.

## Limits

This is an operator-run test of one stopped service at a time. It does
not cover concurrent versions, a crash during a write, power loss, TLS, client software,
production data, post-upgrade writes or credential rotation. The temporary
copies include synthetic credential records and are removed on normal exit.
Restoring real credential state can undo revocations. This is no procedure
for restoring a production service. No model or external service is used.
