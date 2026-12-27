# Which clients still use the old memory?

Run this before changing a registration or setting aside a root in the
[local upgrade recipe](../../eval/launch_upgrade/recipe.md). Quit clients
and servers first. Use the private copies of the client settings from step 1,
or export the launch entries yourself. Keep a private list of their order.
Include the **original paths** that the entries mention, even when one path
is a link. The backup copy of a root has a different directory identity.

From the checkout with Python 3.11+ on Linux or macOS, for example:

```sh
python3 -IB scripts/root-inventory/inventory.py --vault org \
  --root "$ROOT" --root "$OLD" --root "$ALIAS" \
  --client "$BACKUP/clients/mcp.json" --client "$BACKUP/clients/config.toml" \
  --client "$EXPORTS/viewer.json"
```

Use absolute local root paths. Select **one vault you may inspect in every
root** per run (`org`, `team/platform`, `person/alice` or `agent/scout`, for
example). Repeat separately for other authorized vaults. Only compare data
you are authorized to compare. This is a local filesystem operator's tool.
It does not authenticate a caller or enforce the server's grants. Never run
it as a service or with elevated privileges.

## Client exports

Each `--client` names one file. Supply the JSON `mcpServers.exograph` entry
in its settings file (Claude Code, Claude Desktop, Cursor), Codex's
`[mcp_servers.exograph]` in a `.toml` file, or a JSON export of a single
launcher. The last form also works for a custom registration name or a
second UI. For example, with an invented path:

```json
{"command":"exograph","args":["ui","--root","/example/old"]}
```

A JSON entry can wrap the launcher in `transport` as in Codex's JSON output.
The executable's basename must be `exograph`. The first argument must be
`serve`, `ui` or `call`. One `--root DIR` or `--root=DIR` takes precedence
over the entry's `env.EXOGRAPH_ROOT`. The script never executes an entry,
contacts a server, reads the current environment for a default root, or
opens a path from an export. It matches paths by spelling, ignoring redundant
separators and `.`. It rejects relative paths, `..` and leading `//`.

## Read the JSON report

Root and client numbers each start at 1 in command-line order. For example,
`"roots": [1, 3], "clients": [2]` means the first and third roots have
the same normalized path or the same device and inode. The second export
points to that group.
The client list shows configured targets only. It cannot tell you which
programs are running, whether they can connect, who wrote a note or which
other configurations exist.

- For each group, `writes` counts distinct logged attempts and
  `last_logged_utc` is their latest recorded UTC time. An `observed` group
  with zero writes has a readable log tree and no observed write entries.
  `unavailable` means the root could not be opened, as with disconnected
  media. `unknown` means the selected log tree was missing, unsafe, unreadable
  or outside the supported format. Both withhold counts and comparisons
  (`null`). A configured target can still match a disconnected path.
- `comparisons` uses the first root number of each group. `shared_writes`,
  `left_only` and `right_only` count matching and one-sided attempts using
  write ID, time, author ID, note path and before/after checksums together.
  `shared_notes` counts paths in both histories. A path can coincide by
  chance. `divergent_notes` counts paths where each side has an after-checksum
  absent on the other side for that path. A clone with extra attempts on
  just one side shows a one-sided difference. These are leads for manual
  review. Keep every original and check each affected vault with its owner.
- `unmatched` lists exports without an assignment. `unselected` means the
  literal target wasn't supplied. Verify it privately before adding it.
  `no_named_entry` means a recognized server table lacks the exact name
  `exograph`. Other names and project overrides need separate exports.
  A settings file with no top-level server table or standalone launcher
  yields `unknown`, even when it contains project settings. This also
  covers missing or malformed files, disabled entries, wrappers, implicit
  defaults and remote connections.
- Exit 0 means all requested checks yielded observations or a known absent
  named entry. Differences alone do not change the exit code. Exit 1 means
  some evidence is unavailable. Exit 2 means invalid invocation.
  Share results only with readers entitled to all inputs. Counts, associations
  and exact timestamps can themselves be sensitive. Keep exports private.

## Check for writes left behind after a switch

If you are switching directories during the upgrade, keep both originals.
After step 1, once both directories exist and before switching clients, take
a baseline. Use a fresh private folder outside the roots. Include every
authorized alias that an export might mention, plus a stable path to each
directory even if a link will move.

```sh
umask 077
python3 -IB scripts/root-inventory/inventory.py --snapshot --vault org \
  --root "$OLD" --root "$ROOT" --root "$ALIAS" \
  > "$BACKUP/before.json"
```

After step 3 and some client use, quit clients and servers again. Take **fresh**
client exports into a separate private folder. Capture the same directories
and compare the two files in chronological order.

```sh
umask 077
python3 -IB scripts/root-inventory/inventory.py --snapshot --vault org \
  --root "$OLD" --root "$ROOT" --root "$ALIAS" \
  --client "$EXPORTS/mcp.json" --client "$EXPORTS/config.toml" \
  > "$BACKUP/after.json"
python3 -IB scripts/root-inventory/inventory.py --vault org \
  --compare "$BACKUP/before.json" "$BACKUP/after.json" --old 1 --current 2
```

Only supply snapshots you may compare in full. Comparison opens just the two
files. Choose the old and intended root by their **after** numbers, repeating
the comparison for other pairs. The script matches each directory to its
`before_roots` by device and inode even if arguments or links changed.
`relation` is `alias` for a single directory (both sides describe the same
group), `distinct` for separate directories including identical clones, and
`unknown` if either directory could not be opened.

- `old.new_only` identifies attempts seen only in the old directory after
  the switch and absent from **both** histories before it. For example,
  `[3]` means the third distinct attempt in that group's after snapshot.
  To locate it privately, use the **unchanged logs from that capture**.
  Even an append in an earlier file can shift these positions. Count from 1
  in sorted month and filename order, then line order, skipping read records
  and repeated identities. The `attempts` array holds the corresponding
  fingerprints. `current.new_only` does the same in the opposite direction.
- `missing_from_peer` lists attempts now unique to this side that the other
  side held before. Check for lost or moved logs. Attempts already exclusive
  to this side are omitted. An empty list means no such difference was seen.
  Both lists are `null` if any required history is missing, including a
  directory with no matching baseline (`before_state: unmatched`). This
  also applies when the after directory is unavailable. Matching its old
  path alone would risk confusing two devices.
- For distinct directories, `old.clients` lists the **after** exports still
  configured for the old group. Check `unmatched` too. A disconnected path
  can match literally. With no after exports, `clients` is `null`. The
  comparison checks only the selected histories and after registrations.
  Exit 1 preserves partial results. Exit 2 rejects invalid input, including
  unreadable files, the same capture twice or a different vault.

Keep snapshots private. Each is limited to 16 MiB and contains linkable
SHA-256 fingerprints of the vault, directories and write identities defined
above. These can reveal guesses and are unauthenticated. Use unedited files
from the same machine with stable filesystem identities. Reused inodes,
remounts or reversed inputs can mislead. A newly observed attempt may be an
import. A registration cannot tell you which client made it, and a client
may have kept its former target after a settings change. Review both roots
with their owner before any recovery. The script copies no notes.

## Limits

Only the schema-2 [write log](../../docs/CONTRACT.md#52-write-log) under
`vaults/<vault>/.exograph/writes/YYYY-MM/<session>.jsonl` is used. Directory
listings check exact spelling. Note files, indexes, credentials and other
vaults are never opened for content. Export and log JSON may itself contain
secrets and note lines. The parser decodes records in memory and uses only
launch and write metadata. It skips cross-vault read records. It does not
validate the full command, config, log payload or note contents. A session
ID inconsistent with the log filename makes the history unknown. A log entry can
precede an interrupted write. Manual edits, lost logs, reads and clock skew
can all mislead. Neither matching histories nor a zero establishes that
the notes match or that a store is unused.

Use trusted, stationary local trees and trusted parent directories. Verify
each chosen root link's destination yourself. Below the root, directory
and log opens refuse symlinks and device changes. Exports and logs must be
regular, singly linked files. No nested mounts, bind mounts, concurrent
changes or hostile filesystems. An export or individual log line is limited
to 16 MiB. Memory grows with distinct attempts and comparisons grow with the
square of the number of groups.

## Verify offline

```sh
python3 -IB scripts/root-inventory/test_inventory.py
EXOGRAPH_TEST_BINARY=rattle/rust/target/debug/exograph python3 -IB scripts/root-inventory/test_inventory.py
```

The second command includes a real local write with a built binary. Tests
use disposable homes. `Inventory.test_upgrade_clients` exercises the
[upgrade client question](../../eval/launch_upgrade/README.md#what-it-checks)
with preserved settings that still point at different roots.
`Inventory.test_stranded_after_switch` checks the same question after new
writes on both sides with unchanged registrations.
