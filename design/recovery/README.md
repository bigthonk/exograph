# If my laptop dies, does my memory survive?

Only a recovery that was tried can say. A backup that was made, and never restored, shows
that a copy ran. This folder is a prototype of the path from one to the other for a local
root: a checklist, a backup with a manifest, a verification of the backup, and a guided
restore into an empty folder that ends by asking a real Exograph.

It is design work for issue 419. Nothing here is built into the product: no command, no
tool, no file format and no answer of Exograph changes, and `src/` and `rattle/` are
untouched. The prototype never writes into a root that exists. What would have to change
in the product is listed for the owner in [`MANIFEST.md`](MANIFEST.md).

| File | Holds |
|---|---|
| [`recover.py`](recover.py) | The prototype: `checklist`, `backup`, `verify`, `rehearse`, `restore`, `status` |
| [`MANIFEST.md`](MANIFEST.md) | The proposed manifest and receipt, and the decisions they need |
| [`baseline.py`](baseline.py) | What is open without the prototype, measured with a real binary |
| [`run.py`](run.py) | The drill: lose the root, recover it, then rehearse each failure |
| [`recover_test.py`](recover_test.py) | 32 cases that need git and no binary |

It builds on two evaluations. [`eval/restore`](../../eval/restore/README.md) (#382) showed
that a full copy of a stopped root restores the uncommitted note, its author and its
evidence, and wrote the recipe down. [`eval/integrity`](../../eval/integrity/README.md)
(#405) showed that a root can lose provenance records without any answer saying so, and
wrote a checker. The drill here restores the root of both, and the prototype runs that
checker at every step.

## What is open without it

`baseline.py` measures the first three of these at `319bef661`, with the recipe and the
checker as they are. Each of the three must hold for the script to pass. The fourth is
the absence of any such record in the recipe, and nothing measures an absence.

| Question | Without the prototype |
|---|---|
| Does a copy of the root's folder leave credentials behind? | No. `credentials/` and `index/` are in it, and nothing says so. The recipe avoids this only by naming three paths to copy |
| Would I notice that a vault's git history did not come back? | No. Every answer of Alice and Bob, `status`, the checker and its inventory are the same without `vaults/org/.git` |
| What if the destination already holds files? | They stay. The restored root serves a note the backup never had. The recipe avoids this only by its `mkdir` |
| When was a recovery last shown to work? | Nothing records it |

## Run it

Python 3.11, git and a built Exograph. Everything is synthetic and stays in a temporary
directory. No network, model or credential is used.

```sh
cargo build --release --locked
python3 design/recovery/baseline.py        # the three open questions
python3 design/recovery/run.py             # the drill, a few seconds
python3 design/recovery/recover_test.py    # no binary needed
```

The same with the portable build. `--fixture-binary` lets another build write the fixture,
as in `eval/integrity`:

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 design/recovery/run.py --binary rattle/rust/target/release/exograph
python3 design/recovery/run.py --fixture-binary target/release/exograph \
  --binary rattle/rust/target/release/exograph
```

CI does not run these.

## The path

Five commands, in this order. Each prints what it has shown and what it has not, and the
next step. `--json` before the command prints the same report as JSON.

```sh
R=design/recovery/recover.py
python3 $R checklist "$ROOT"                          # 1. before: nothing is written anywhere
python3 $R backup "$ROOT" "$BACKUP"                   # 2. CREATED, NOT VERIFIED
python3 $R verify "$BACKUP" --id "$ID"                # 3. ARCHIVE VERIFIED
python3 $R rehearse "$BACKUP" --binary "$EXOGRAPH"    # 4. RECOVERY VERIFIED, in a folder that is removed
python3 $R status "$BACKUP" --root "$ROOT"            #    the last verified recovery, and what is newer
# The laptop dies. On the new machine, with the backup and the same Exograph:
python3 $R restore "$BACKUP" "$DEST" --binary "$EXOGRAPH" --id "$ID"   # 5. for keeps
```

1. **`checklist`** reads the root and runs no program in it. It lists what is for the
   owner to do: stop every writer, choose a new folder on a disk that can be unplugged,
   keep the same Exograph, and have another way to issue credentials. It then says what
   it read: the people and vaults, how much there is to copy, anything that would stop a
   backup, what the provenance check finds, and what is left out.
2. **`backup`** copies `exograph.toml`, `vaults/` and `mirrors/` into a new folder of mode
   0700 and describes the copy. It then reads the root a second time and compares it with
   that description. Only if nothing changed in between does it write the description as
   `manifest.json` beside the copy, and a folder without one is not a backup. It prints the backup id, the SHA-256 of the
   manifest, to write down somewhere else.
3. **`verify`** reads every file of the backup and compares names, sizes and SHA-256 with
   the manifest. It asks git whether each history is whole, and runs the provenance check
   again. Whole means that `git fsck` read every object and missed none. An old commit
   that is there and whose form git dislikes, as in some public repositories, is no damage. Run it after the disk was unplugged and plugged in again, and
   whenever the backup has been moved.
4. **`rehearse`** restores into a temporary folder (below `TMPDIR`, which needs room for
   the whole root, mirrors included), runs `exograph sync --no-fetch` there,
   asks about the newest notes as each person of the config, writes a receipt, and
   removes the folder. Do it while the laptop still works: later recoveries are compared
   with its answers.
5. **`restore`** does the same into a folder that stays. The folder must be new or empty.
   Without `--binary` it restores and compares the files, says `RESTORED, NOT MEASURED`,
   and leaves no receipt. With it, the program and the place for the receipt are tried
   before a file is written, so a restore does not end unrecorded.

A measured recovery checks that:

- every file of the restored root has the bytes, the name and the permissions of the
  manifest, that nothing else is there, and that this is still so after Exograph ran;
- git finds each history whole, with the heads and refs of the manifest;
- the provenance check finds what it found when the backup was made;
- the offline sync succeeds, reaches for no network, tells of every repository of the
  config, misses no tracked ref, and has indexed each ref at the commit the manifest has
  for it. A ref that the manifest does not have is a failure;
- there is a person to ask as, and each gets an answer from `status`, which also says
  which vaults that person reads: `org` and the person's own at the least (contract 7.3);
- for the 25 newest notes (`--notes`, at least 1), a detailed `read` and the evidence
  `links` answer each person who reads the note's vault, and the text of a note that came
  whole is that of its file. Any error fails the recovery, but for a note that the index
  does not hold, as far as the sync says it left files out. If the root has notes, at
  least one text must have been compared. A root with no note is measured by `status`
  alone;
- a person who does not read a vault is answered `not_found` for its notes, as for a
  note that does not exist. Anything else fails the recovery;
- from the second measured recovery on, each answer equals that of the first. Of
  `status`, only what the files decide is compared: the vaults a person reads and writes,
  and the counts of the vault. Its version and its lag may differ from day to day.

## What a backup holds, and what git has to do with it

A local Exograph never commits (contract 7.7). It creates a vault with `git init` and
from then on writes files: the note, the author record under `.exograph/authors/` and the
log under `.exograph/writes/`. All three are in the working tree and in no commit, until
the owner commits them. So `git clone`, `git push` and `git bundle` carry none of last
night's notes, and none of the records that say who wrote them. `eval/restore` shows that
failure as its first control.

The backup is therefore a copy of files, not of commits. It takes the working tree as it
is, with untracked and ignored files, and the vault's `.git` as files too: the commits,
the staging area, the reflogs and the hooks come back as they were. `backup` then says, for
each vault, what is in no commit:

```
Git, as the copy has it:
  mirrors/example.test/kitchen/timer.git: a whole mirror with 1 ref. Code at a pinned commit is read from here, offline.
  vaults/org: at commit 2c8192a031ef.
    In no commit: 3 notes, 3 author records, 4 write logs. A clone or a push would not carry them. This copy does, as files.
  vaults/person/alice: at commit 3f23064c757f.
    In no commit: 2 write logs. A clone or a push would not carry them. This copy does, as files.
```

Git is asked these questions on the copy, and is never run in the root that is backed
up. It runs with no configuration of the user or the machine, no hooks and no optional
writes. After a restore the same files are uncommitted as before: nothing is committed
for the owner.

| At the top of the root | In a backup | Why |
|---|---|---|
| `exograph.toml` | yes | The people, agents and repositories. It holds no secret, and `backup` checks that |
| `vaults/` | yes, every file | Notes, sources, author records, write logs, and each vault's own `.git` |
| `mirrors/` | yes, every file | A pinned commit may be gone from its remote, and a restore has no network |
| `credentials/` | never | Hashes of hosted tokens and their revocations (7.4). The manifest has the number of entries, not their names. Issue credentials again |
| `index/` | never | Derived. `exograph sync --no-fetch` builds it again |
| `.lock` | never | A restored root makes its own |
| anything else | never, and named | Not part of a root. The manifest lists the name |

This selective restore leaves out `.exograph-root-id`, so the restored root gets a new identity.

**Credentials are never exported, and there is no switch for it.** `backup` also refuses a
root in which a password or a token sits where a copy would carry it: in a URL of
`exograph.toml`, in the `config` of a git directory, in a hook or in what else git keeps
beside its objects, as `extraheader`, as a setting of git whose name says password, token
or secret, or in a `.git-credentials` file. It names the file and the line and never
prints the value. The search knows these forms and no others: a secret in another form,
in a hook or in a config, is copied. A name alone before the `@` of an http URL may be a user name
or a token. Only the owner can tell, so it is refused until `--user-names-ok` says it is
a name. Notes are copied as they are: a secret typed into a note is in the backup.

`backup` also refuses a root that a copy could not stand for: a vault whose `.git` is a
file pointing elsewhere, a git directory that borrows objects (`alternates`), a link
inside a vault's `.git`, which git reads through, and a link at `vaults`, `mirrors`, a
folder of vaults or anywhere under `mirrors/`, which Exograph reads through. A link inside a vault is copied as a link. Exograph does not follow those.
Nor does it take a link for a vault: one at `vaults/org` or `vaults/person/<name>` is
copied as a link and named, and what it points to is not in the backup.

## Three claims that are kept apart

| | `backup` | `verify` | `rehearse`, or `restore --binary` |
|---|---|---|---|
| Prints | `CREATED, NOT VERIFIED` | `ARCHIVE VERIFIED` | `RECOVERY VERIFIED` |
| Shows | The files were copied, and the root did not change meanwhile | The backup still is what was made, to the byte | A root built from the backup alone answers, offline: each sampled note with the text of its file, and from the second recovery on with the answers of the first. Lines, write ids, authors from records and evidence links are counted and shown, and compared from the second recovery on. `run.py` compares them with the original root's |
| Does not show | That the copy can be read back | That a root can be built from it | Anything about writes made after the backup |
| Leaves | `manifest.json` | nothing | one line in `recoveries.jsonl` |

`status` shows the **last verified recovery** only from such a line, and only when the line
names this very manifest by its id:

```
Last verified recovery: 2026-12-23T08:02:14Z (restore), 2 measured recoveries in all.
  exograph 0.1.0 rebuilt the index offline: 1 mirror, 1 indexed at the commit the manifest has, 0 unreadable notes.
  18 calls as 2 people about the 4 newest of 4 notes: 7 served, 7 of them whole and with the text of the file, 1 refused to a person who does not read the vault.
  15 lines served: 11 with a write id, 11 with an author from a record, and 9 evidence links.
```

A backup that was created, verified, or restored without a binary shows this instead, and
`status` exits 1:

```
Last verified recovery: none. No recovery of this backup has been measured.
  Creating the backup, verifying it and restoring it without asking Exograph do not count.
```

`status` also compares the size of every file with the manifest, without reading the
files. If the backup has changed since a recovery was measured, it says
`THE BACKUP HAS CHANGED` and no longer vouches for it. With `--root` it reads the living
root and says what is new, grown or changed since the backup, which no recovery covers,
and which author records or logs are in the backup and no longer in the root.

A backup of a root that had already lost something is still made, since it may be the
best copy there is. The loss is in the manifest, and every later step repeats it under
`AS IT WAS`: a restore brings back what was there, and no more.

## The failure rehearsal

`run.py` does each of these on the synthetic root. No root and no destination that
existed is written to in any of them: the drill compares every byte, mode and modification time of
the folder before and after. Only a backup's own folder gains its receipts.

| Failure | What happens |
|---|---|
| A write log is gone from the backup | `verify` exits 1 and names the file as a missing write log. From the logs that are left it names the two write ids the file held. `restore` writes nothing. `status` says the backup has changed, whatever was measured before |
| A write log was gone from the root before the backup | `backup` says `INCOMPLETE` and names the writes, when the logs that are left still show them: here a later write names the lost ones before it. `verify` passes, as a faithful copy of an incomplete root. The restored root answers as the damaged one did. The newest log leaves less of a trace (`REVIEW`), and gone with its note it leaves none, as `eval/integrity` measures. Only an earlier backup shows that loss: `status BACKUP --root ROOT` names a log the backup has and the root lacks |
| The destination holds a root | Refused, exit 2: `is not empty` |
| The destination holds one file | Refused, the same way |
| The destination is inside a root, or inside the backup | Refused |
| A vault's `.git` is gone from the backup | `verify` names the files of it: the first 40 as text, all of them with `--json` |
| A token is in a repository URL | No backup is made. The line is named and the token is not printed |
| The root is written to during the copy | No manifest is written (`recover_test.py`) |
| Exograph answers otherwise than at the rehearsal, fetches, misses a ref or a repository, indexes another commit, changes a file, answers a read with an error, serves a note to a person who does not read its vault, or leaves every note unread | `RECOVERY NOT VERIFIED`, and no receipt (`recover_test.py`, with a stand-in for the binary) |
| A manifest names a path outside the destination | Refused before anything is created (`recover_test.py`) |

An empty folder that exists is accepted as a destination. A restore that stops halfway
with an error or from the keyboard, or whose files do not match afterwards, leaves a
folder without `exograph.toml`, which is not a root. One that is killed or loses power
while it reads the files back can leave the config in a folder that was never compared:
a restored folder counts only once `restore` has said `RESTORED` or `RECOVERY VERIFIED`.

## Limits

- **A prototype in Python.** POSIX only. It reads each file up to three times, and
  `git fsck` on a large mirror takes minutes.
- **It detects a writer, it does not stop one.** `backup` takes no lock. A file that
  changed between the two readings stops the backup. A write that came and went between
  them would not be seen. Stopping the writers stays on the checklist.
- **A disk that keeps no permission bits.** `backup` sets what the disk lets it and
  keeps the root's modes in the manifest; `verify` counts the entries that differ and
  does not fail for them, and a restore sets the manifest's. Where the copy's modes are
  not the root's, git is told not to compare them, so a committed file is not counted as
  changed. This is tested with stand-ins that refuse every `chmod` or show every file as
  a program, not on such a disk.
- **Another owner.** Files come back with the owner of whoever restores. A backup disk
  that keeps owners needs the same user on the new machine, or a `chown`, to be read at
  all. Git is asked with the folder named outright, so its check of who owns a
  repository does not get in the way (tried with a copy owned by another user).
- **The first measured recovery sets the baseline.** It compares note text with the
  files and counts the rest: a build that served no write id at all would pass, and
  later recoveries would be compared with that. Read the numbers of the rehearsal.
- **Notes that are not UTF-8** are served with a mark in place of what is not, and are
  compared in that form: the file decoded with Python's `replace`, which equalled what
  both builds served for the one note tried by hand. Their bytes are compared in full
  like every file's. A file whose name is not UTF-8 is no note to Exograph. It is copied
  and compared, and not asked about.
- **What is preserved:** bytes, names, permission bits, links and file times. Owners,
  ACLs, extended attributes, hard links and the times of folders are not. On a file
  system that folds case or changes the form of names, the restore fails its comparison
  instead of going on.
- **Git is asked with the repository's own configuration only.** What the user's global
  configuration would ignore or filter is counted as it lies on disk, so the numbers under
  "in no commit" can differ from what `git status` prints for the owner. The files
  copied are the same either way.
- **The manifest guards against accident, not against an attacker.** Whoever can change
  the backup can change the manifest in it. The id that was written down elsewhere shows
  that the manifest is the one that was made, and nothing more.
- **Reading back needs the disk.** `verify` right after `backup` may be answered from
  memory. Unplug the disk first.
- **The answers are a sample.** The 25 newest notes, as each person of the config. Agents
  are not asked. A receipt keeps a SHA-256 of each answer and not the answer, so a
  difference names the call and not what changed. Every file is compared in full, and by
  contract rule 3 the answers follow from the files and the version.
- **Another Exograph may answer otherwise.** Then the comparison with the rehearsal
  fails, which is the point of it, and the files are still verified. The version is in
  the receipt, but two builds of one version are not told apart.
- **A mirror that was short when it was backed up is not carried.** A repository of the
  config that was never cloned, or a tracked ref that its mirror lacks, fails every
  measured recovery of that backup, though the restore is faithful. The backup cannot
  know it: only Exograph says which refs it wants. Sync the root before the backup.
- **Notes that the index leaves out are counted, not refused.** A root that had an
  unreadable or oversize note has one after the restore. As many sampled notes as the sync
  says it left out may go unserved.
- **The receipts travel with the backup.** A copy of the backup shows the recovery that
  was measured from the original. With `--receipts FILE` a new receipt goes to that file,
  and the backup's own receipts are still read. The file may not lie in a root, in the
  destination or in the backup, and may hold nothing but receipts: a restore from a disk
  that can no longer be written to is compared with the rehearsal on it. `status` checks sizes and does not read the files, so
  run `verify` on a copy.
- **A rehearsal holds every note in the clear** in the temporary directory, in a folder
  of mode 0700, until it is removed.
- **No joining.** `eval/integrity` left open what to do when a damaged root and its
  backup each hold log lines the other lacks. A restore here never merges: it builds the
  backup's root in an empty folder, and `status --root` names what differs. Joining the
  two is a decision in [`MANIFEST.md`](MANIFEST.md), not something this prototype does.
- **Schema 2, local roots.** Hosted roots commit by themselves and have credentials to
  issue again. That path is not rehearsed here.
