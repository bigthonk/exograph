# Did both clients make this write?

After [rehearsing a backup](README.md), two clients may have resumed writing
on different copies. A matching note checksum or line ID can hide two appends.
Use this preview before deciding what to retain. It never replays a write,
joins roots or recommends a deletion.

## Collect two answers

Repeat steps 2–4 of the [restore exercise](../../eval/restore/README.md)
for **each** stopped root. Keep both originals and backups intact. Work on
new, disposable destinations. Check the offline rebuilds for skipped files
and the reader's `status` results for rejected authors. Resolve failures first.
Use the same trusted binary revision, reader, vault and note for both calls.
Only compare copies of the same collection that you have permission to read
together. Local `--as` selects a view and does not authenticate anyone.

From the checkout, set `EXOGRAPH` to the portable binary, `LEFT` and `RIGHT`
to those disposable destinations and `PRIVATE` to a **new** directory outside
all roots. This example uses Bob's view of the shared decision. Stop on a
failed call. The answers contain the entire note and may contain private data.

```sh
(
  set -eu
  umask 077
  mkdir "$PRIVATE"
  query='{"vault":"org","note":"timing.md","verbosity":"detailed","max_lines":2000}'
  "$EXOGRAPH" call --root "$LEFT" --as person:bob read "$query" > "$PRIVATE/left.json"
  "$EXOGRAPH" call --root "$RIGHT" --as person:bob read "$query" > "$PRIVATE/right.json"
  python3 -IB scripts/restore-drill/compare.py "$PRIVATE/left.json" "$PRIVATE/right.json"
)
```

Use Python 3.10+ on Linux. Only the two explicit, stable, ordinary JSON files
are inputs. Use paths without symlinks, hard links or `..`. The comparison
never opens roots, follows evidence links, contacts a service or reads the
write logs. Keep the preview private too. It omits text, paths, identities
and IDs, but reveals counts, positions and relationships.

## Read the preview

`matching_lines` lists repeated observation bodies by line number in each
export, including repeats within one copy. The [line ID](../../docs/CONTRACT.md#44-line-ids-and-pointers)
covers the rendered observation including its stamp. The preview checks each
ID against its line and compares the full normalized body. Two observations
with the same prose but different stamps can have different IDs.

`preview` gives one row per recorded write ID, with all its surviving line
numbers in `left` and `right`. An occurrence without a usable ID gets its own
row. Use the numbers to look up the detailed records in the two answers.

| Classification | Manual review |
| --- | --- |
| `shared_history` | The write ID, recorded author and ordered observation bodies agree. Check the common backup to confirm where they diverged. |
| `independent_attempt` | Each side has a different, unshared write with at least one matching line. Keep both receipts and check whether a retry was intentional. |
| `one_sided` | A write appears on only one side. Any matching lines opposite belong to shared history. Check the other copy and baseline for edits or loss. |
| `conflicting_attribution` | A write ID has inconsistent authors or surviving batches, or the same body has incompatible recorded authors. Inspect the records before trusting either attribution. |
| `incomplete_lineage` | An ID or recorded author needed for comparison is unavailable. Recover a fuller copy before drawing conclusions. |

For example, a shared line 12 followed by identical independent appends at
line 13 produces one shared row and **two** independent rows, one for each
side. If either new log is lost, the matching text cannot settle the question.

Exit 0 means every reported write is shared. Exit 1 means inspect the preview.
Exit 2 with `{"error": "incomplete_lineage"}` means no comparison was possible.
Examples include an inaccessible or missing note, a partial or empty answer,
a different vault or note, and unsafe inputs. A failed read says nothing about
whether a write ever existed.

## Limits and test

- Use unmodified, whole-note detailed answers with observations. The script
  checks locations and file checksums, rejects cut or truncated results, and
  limits each export to 1 MiB. It trusts the caller to select distinct copies,
  verify reader access and supply authentic, complete tool output.
- Only visible, indexed observations count. Edits, missing logs, ID collisions
  or an incomplete rebuild can obscure history. A shared ID is evidence of
  common history. It cannot prove ancestry, date the split or establish intent.
  Distinct writes can still repeat a single underlying report. Check sources
  separately within each reader's access using the restore exercise.
- Run the disposable test from the checkout. It restores the public fixture
  twice, makes matching appends and checks the original, backup, restored
  copies and exports for changes during comparison.

```sh
python3 -IB scripts/restore-drill/compare_test.py --binary "$EXOGRAPH"
```
