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
EXOGRAPH="$new" python3 eval/hosted_upgrade/run_test.py -v
```

Only exit 0 and `PASS` mean all three starts passed. `CONTROL` means
both binaries report the same version. Only `UPGRADE` exercises a
version change. Exit 1 means the drill failed, including any inconclusive
read or failed restore. Exit 2 covers missing arguments or executables.
Exit 3 means the pair is outside this fixture's release matrix. It covers
0.1.0 and 0.2.0 as controls and 0.1.0 to 0.2.0 as an upgrade. Extend
`VERSIONS` in release order when checking another release.

Both controls and the upgrade passed with the published Linux x86-64
musl binaries, including a restore with the old release in each run.
Run the two-path command above to verify your own pair. The live tests
use one executable to inject faults independently of a version change.

## What counts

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
Without `EXOGRAPH` only the input tests run.

## Limits

This is an operator-run test of one stopped service at a time. It does
not cover concurrent versions, in-flight requests, TLS, client software,
production data, post-upgrade writes or credential rotation. The temporary
copies include synthetic credential records and are removed on normal exit.
Restoring real credential state can undo revocations. This is no procedure
for restoring a production service. No model or external service is used.
