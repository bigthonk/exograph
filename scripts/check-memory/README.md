# Has my memory lost who wrote it, and from what?

`exograph status` can look healthy after an author record, a write log or a read record is
gone. [`eval/integrity`](../../eval/integrity/README.md) measures that. `check_memory.py`
runs that evaluation's checker on your own local root and says what is missing, what cannot
be told, and what to do next. It reads files, changes none and repairs nothing.

It needs Python 3.10 or later and this repository, since the checker stays in `eval/`. It
does not need the `exograph` program, a network or a model.

## Run it

Stop every server, sync and editor that uses the root first. Then, from the repository root:

```sh
python3 scripts/check-memory/check_memory.py "$ROOT"
```

`$ROOT` is the folder that holds `exograph.toml` and `vaults/`.

| Exit code | Verdict | Meaning |
| --- | --- | --- |
| 0 | `CLEAN` | No loss found. This is not proof that nothing was lost: see [below](#what-it-cannot-see) |
| 1 | `DAMAGED` | An author record or a write is named by the logs that are left, or a record or log file by an inventory, and it is not there |
| 2 | none | The command was not used correctly, and nothing was checked |
| 3 | `UNVERIFIABLE` | No verdict. The first line of the output says why |

Only 0 is a clean result. A root is unverifiable, never clean and never damaged, when:

- **something could not be read.** A file or folder of a vault is unreadable, or a link
  stands where a record, a log or a vault should be, or a folder in `vaults/` has no vault's
  name. Nothing else is judged then, because a record that cannot be read would look like a
  lost one;
- **the root changed** while it was checked;
- **there is nothing to check**: no line, author record or log, and no inventory to compare
  with. That is right for a new root and wrong for a restored one. An inventory can show that
  there never was more, and then the result is `CLEAN`;
- **the files cannot tell** a loss from something harmless, such as a line edited by hand.

If a root has both a certain loss and something that cannot be told, it is `DAMAGED`, and
both are listed.

## What it prints

| Record | A loss is | Named by |
| --- | --- | --- |
| Author record: who wrote a line, for whom and with which client | certain if a log entry that names its vault has that author, otherwise it cannot be told | the 8-digit author id, with the number of writes and lines that name it |
| Write record: which write a line came from | certain if a read record names the write, or the order of the vault's writes has a gap. It cannot be told if the log has unfamiliar lines, if a gap is among entries that do not name their vault, or if all that is left is a signed line | the write id, or its place in the order |
| Read record: which private notes the writer had read | never certain: the write may have been interrupted | the write id, with how many notes it left out and how many are named |

Each kind of finding comes with its next step. In short: keep writers stopped, copy the
named file back from a backup, never replace a log that has lines of its own, and never type
a lost record from the name on a line. If no copy exists, leave it missing.

The output holds no text of a note. Names of notes are withheld too, because a path often
says what a note is about. `--paths` adds them. What is always printed are vault names (so
the names of people, teams and agents), ids and counts. `--json` prints the same report with
every finding; the text shows ten of a kind. Its `next_steps` holds the step for each kind
of finding and, under `unchecked`, the one for places that could not be checked.

**Access.** The command shows nothing that the account running it cannot read already, and
it does not ask Exograph who may read a vault. It looks at every vault of the root, private
ones included, and a finding can say which person's vault holds a read record of a shared
write. So run it as the account that runs Exograph, not as another user of the memory, and
treat the output like the most private vault. If a vault is closed to that account, the
answer is `UNVERIFIABLE`. Do not work around that with more rights than Exograph has.

## Before and after a restore

This adds a check to the [restore recipe](../../eval/restore/README.md#recover-a-stopped-local-root).

1. With every writer stopped and before you copy the root, check it. A copy of a damaged
   root is a damaged copy.

   ```sh
   python3 scripts/check-memory/check_memory.py "$ROOT"
   ```

2. Save an inventory next to the backup. It lists the path, size and checksum of every
   file, so keep it as private as the backup. This is the baseline.

   ```sh
   python3 eval/integrity/check.py "$ROOT" --save "$INVENTORY"
   ```

3. After the restore, and before anything writes, compare.

   ```sh
   python3 scripts/check-memory/check_memory.py "$DEST" --previous "$INVENTORY"
   ```

4. On 1 or 3, follow the next steps in the output, rebuild with
   `exograph sync --root "$DEST" --no-fetch` and check again. Write only after 0, or once
   you have decided to accept what is missing.

Comparing makes sense for a fresh copy. In a root that has been in use since, each note of the
inventory that was edited is reported as changed, and the exit code is 3 if nothing is
missing. Notes added since are not compared, and logs may have grown.

## What it cannot see

**Without a baseline**, the files show no trace of these, and the answer can be 0. These are
the known cases, and there may be others:

- the last writes in a vault's order together with the notes they wrote, when no read
  record names them and no later write of their sessions is left. A write of any session
  that is left after them in that order leaves a gap, and the gap is reported;
- a whole vault, when no read record elsewhere names its writes and no later write of its
  sessions is left. If a write that is left had read a note there and left it out, that
  write is reported with fewer read records than the notes it left out. That shows that
  something is gone, and not which vault;
- an author record that no log entry or signed line names;
- a deleted note, or a line deleted from one: its write record looks like that of a write
  that was interrupted;
- a lost read record of a write whose lines were edited out of the note since;
- the last writes in a vault's order, once new writes have used their numbers again, if no
  read record, signed line or later write of their sessions is left.

**With a baseline**, less stays unseen. Not detectable by comparing with the inventory:
anything that was already gone when the inventory was saved. The files themselves are still
checked, so such a loss is reported if they show it. What they never show is listed when
this is run without `--previous`: it is the list above. An inventory says which file
changed, not what was in it.

**Either way:**

- Older notes are not damage. Lines without a stamp or an author id, version 1 author
  records and entries without an order are counted as `never recorded`. The author of such
  a line is not known, and a clean result does not change that.
- Notes over 8 MiB and links among the notes are counted and not looked at. Exograph does not
  index them either.
- Records and logs are taken at their word. A careful forgery is not found.
- Git history, code mirrors, the index and `exograph.toml` are not checked.
- A change during the check is noticed by the names, sizes and times of the files. That is a
  safety net. It does not replace stopping every writer.

The [evaluation](../../eval/integrity/README.md#what-can-be-detected) has the full list of
what each finding can and cannot mean.

## Test it

```sh
python3 scripts/check-memory/check_memory_test.py
```

This needs no binary. The next command runs the damage matrix of `eval/integrity` with a
real Exograph. The command is run on each damaged and each recovered copy, with and without
an inventory, and every byte, mode and modification time of the copy is compared before and
after.

```sh
cargo build --release --locked
python3 scripts/check-memory/matrix.py
```

Both use invented notes in a temporary folder. CI does not run them.
