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
damages one fresh copy at a time. For Alice and Bob it compares `status`, detailed
`read` and evidence `links` on three notes with the exact answers expected, runs the
checker, copies the lost file back and requires the original answers again.

The portable build cannot clone the fixture's local repository yet. Let the reference
build write the fixture and the portable one do the rest:

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/integrity/run.py --fixture-binary target/release/exograph \
  --binary rattle/rust/target/release/exograph
```

## What each loss looks like

| Removed | `status` | Detailed `read` and `links` | `check.py` |
| --- | --- | --- | --- |
| Nothing | baseline | baseline | No loss found |
| Scout's author record | same | Three lines turn from `record` to `implicit`. Scout stays the author, but that it acted for Alice, its owner and its client are gone, with three write ids and their evidence | 1 record missing, named by 3 writes and 3 lines |
| One session's write log | same | Authors stay. Two write ids and their evidence are gone | At least 2 writes missing, by number and id. 2 lines without an entry |
| One cross-vault read line | same | Alice loses one link to her private note. Bob's answers do not change | Unexplained: 0 of 1 left-out notes named for that write |
| The newest write log | same | Authors stay. Bob's write id and its link to the recipe are gone | Unexplained: 1 line without an entry |
| The newest write log and its note | one note and one line fewer | `not_found` | Nothing. The inventory names both files |

## What can be detected

**Proved by the files that are left.** The verdict is `INCOMPLETE`.

| Not there | Evidence | Count given |
| --- | --- | --- |
| Author record | A write entry names an author id with no record. The server writes the record first | Writes and lines that name it |
| Write entries | A gap in the vault's `order`, or a read line in another vault for a write that is not logged, in a log with no unfamiliar line | A lower bound: the larger of the two |

**Seen, but there may be nothing to recover.** The verdict is `REVIEW`.

| Seen | Or else |
| --- | --- |
| An entry with a line in its note counts more left-out notes (`redacted`) than read lines name. The checker gives both numbers | The write was interrupted before the read line, or the note's vault was already gone |
| A line stamped with an author id that no write entry holds, or whose record is absent when no entry names it | Someone edited or pasted the line |
| A number missing from a session. Sessions number their writes across vaults | The server skipped a number after a failed write |
| A record or log line that is not as a server writes it | An append was cut short and lost no write, or someone reformatted the file |

One lost write can show up in more than one of these.

**Only an earlier inventory or a backup shows these.**

- The end of a log together with the notes it wrote, or a whole vault that nothing left
  refers to.
- An author record that no entry or stamp names.
- Whether a line without an entry was logged once or typed by hand.
- Which evidence a lost entry held, and which vault a lost read line was in.
- A read line lost for a write whose lines have since been edited out of the note.
- The end of a vault's log once writing has resumed. The next write takes one more than
  the highest number left, so it uses a lost number again and leaves no gap.

The checker is stricter than the server, which also reads some forms it never writes.
Those come up for review and prove nothing. It cannot see through a forged record or
entry. `status` also rejects a record whose id belongs to someone in `exograph.toml`,
which the checker does not look at, so read both.

## Older notes are not damaged notes

These forms are counted under `older form, not a loss` and never change the verdict:

- a line with no stamp, or a stamp with no author id;
- a version 1 author record, which has no chain, owners or identity trust;
- a write entry with no `order`. Gaps are looked for only among entries that have one.

An entry with no `redacted` count is not expected to have read lines. A write that was
logged but has no line in its note, as after an interruption, is not a loss either. A
note over 8 MiB is not indexed, so its lines are not looked at.

## Check a restored root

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
   record or log that is absent or changed in any other way counts as missing. A note or
   other file that differs is only up for review, since people edit those.

3. For each finding, follow the instruction printed under it. In every case:
   - Keep all writers stopped until the root is recovered or you accept the loss.
   - Copy the named file back from a backup, unless the one here is newer. If the vault's
     own git ever committed a record,
     `git -C "$DEST/vaults/org" log --all -- .exograph/authors/ID.md` finds the commit.
     Local mode commits nothing by itself.
   - Rebuild with `exograph sync --root "$DEST" --no-fetch` and check again.

4. **If no copy exists, leave it missing.** Do not type a record from the name on a
   stamp, or an entry from the lines of a note. `(by:scout@…)` does not say whom Scout
   acted for. The checker prints the id and stops there. Exograph marks such an author
   `origin: "implicit"`.

The inventory is this evaluation's own file, a JSON object of paths with sizes,
checksums and line counts. A supported manifest and guided recovery are #419. Showing
any of this in `status` would change the frozen contract and needs a decision.
