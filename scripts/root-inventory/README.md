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

## Does a Codex profile still point to the approved memory?

Alongside the [Codex workflow](../../examples/memory-workflow/clients/codex.md#choose-one-policy),
record the directory identities **at approval**, before any switch.
The managed block binds a project, launch and policy but cannot tell you
the device and inode the owner approved. If those are already in doubt,
stop and review with the owner. Never reconstruct consent from today's
registration or use this report to authorize a write.

After the owner chooses `ask` or `private` and verifies the project with
`codex-workflow check`, quit the clients and servers. Export that profile's
registration and unedited `AGENTS.md` privately. Use the **original** profile
directory for `--profile` (only its directory identity is read). Choose one
authorized person vault, one client number and the independently confirmed
root number in the inventory snapshot. For example, if client 1 uses a
link to approved root 1, in a fresh private folder outside the inputs:

```sh
umask 077
python3 -IB scripts/root-inventory/inventory.py --snapshot --vault person/alice \
  --root "$OLD" --root "$ALIAS" --client "$BACKUP/config.toml" > "$BACKUP/initial.json"
python3 -IB scripts/root-inventory/consent.py --vault person/alice \
  --inventory "$BACKUP/initial.json" --client 1 --profile "$PROFILE" \
  --workflow "$BACKUP/AGENTS.md" --capture 1 > "$BACKUP/approved.json"
```

Keep the baseline only on exit 0. It holds the capture ID and private,
linkable fingerprints of the vault, root, profile and policy including
the binding. Keep it separate from backups you might clone or replace.
For a later audit, quit clients again, take **fresh** exports and a new
snapshot, and repeat for each profile with its own baseline. Select the
client by its number in the new snapshot, even if the order changed.

```sh
umask 077
python3 -IB scripts/root-inventory/inventory.py --snapshot --vault person/alice \
  --root "$OLD" --root "$ROOT" --root "$ALIAS" --client "$EXPORTS/config.toml" \
  > "$EXPORTS/current.json"
python3 -IB scripts/root-inventory/consent.py --vault person/alice \
  --inventory "$EXPORTS/current.json" --client 1 --profile "$PROFILE" \
  --workflow "$EXPORTS/AGENTS.md" --approved "$BACKUP/approved.json"
```

- `roots` lists the client's current aliases by number. `memory: different`
  means a distinct directory, even for a byte-for-byte clone reached by
  the same link. A copied profile can independently show `profile: different`
  with the same label and policy. A changed managed body gives
  `workflow: different`. Unrelated profile prose is ignored.
- Exit 0 on comparison means all three matched. Exit 1 means review,
  including a known difference. `workflow: absent` means a readable export
  without a managed block. `unknown` includes missing inputs, an edited or
  unsupported block, unavailable identity or reuse of the initial snapshot.
  The client's `no_named_entry` and `unselected` retain their meanings above.
  Exit 2 means invalid invocation.
- Supply trusted, correctly paired exports from the same machine. Use only
  snapshots you may read in full. As above, reused identities and remounts
  can mislead. Log availability is independent of directory identity.
  The comparison reads the selected files and the checkout's workflow
  template. It never runs a launcher, probes a server, follows paths from
  an export or changes a profile. It cannot authenticate the baseline,
  check a changed caller or executable, establish prompt visibility or
  detect a store replaced in place. Keep using the workflow's scope checks.
  After a deliberate switch, review the new destination and consent with
  the owner before taking a new baseline.

## Preview one write with the vault owner

To check an attempt from `old.new_only`, take the **after** snapshot above
with `--with-notes` and run the comparison again. Keep the same baseline.
Use fresh private files outside all roots. For example, if the comparison
now reports attempt 3 for old root 1 and the intended destination is root 2,
run the following with both roots still offline.

```sh
umask 077
python3 -IB scripts/root-inventory/inventory.py --snapshot --with-notes --vault org \
  --root "$OLD" --root "$ROOT" --root "$ALIAS" > "$BACKUP/review.json"
python3 -IB scripts/root-inventory/inventory.py --vault org \
  --compare "$BACKUP/before.json" "$BACKUP/review.json" --old 1 --current 2
python3 -IB scripts/root-inventory/inventory.py --vault org \
  --preview "$BACKUP/review.json" --old 1 --current 2 --attempt 3 \
  --root "$OLD" --root "$ROOT" --plan "$BACKUP/plan-3.json"
```

Only opt in if you may read **all derived notes and author records** in
the selected vault in each supplied root. The new snapshot (version 2)
adds a digest of these files and logged lines and order. Preview takes
exactly two live paths, old then current. It matches their directory
identities to two distinct groups in that snapshot and checks both
histories and digests again. It can check any one attempt by position,
even a shared one. It cannot establish when a client switched.

Repeat `--preview` for each selected attempt with a fresh plan filename.
Once the old write and its provenance check out, `items` reports one result
per logged observation, in write order. Here the destination contains
the first two lines, but another note reverses the first. The third
line has no literal match.

```json
{
  "state": "contradicted",
  "items": [
    {"representation": "present", "review": ["destination_supersedes"]},
    {"representation": "present", "review": []},
    {"representation": "absent", "review": []}
  ],
  "plan": false
}
```

`representation` compares destination observations literally. A copy can
be `present` **and** reversed. `absent` means no literal match was observed.
`different_attribution` means the words match but the full line differs.
Check the whole write's `state` even when an item's `review` list is empty.
Never split a write or replay a line just because its text is absent.

Read `source_supersedes` or `destination_supersedes` as a warning to inspect
the replacement with the owner. The [line format](../../docs/CONTRACT.md#44-line-ids-and-pointers)
uses the same pointer for a replacement and a withdrawal without replacement.
The preview cannot tell which was intended. A `source_contradiction` or
`destination_contradiction` calls for review even if neither side withdrew
the decision. Keep the originals and follow the pointers privately.

| `state` | What was observed |
|---|---|
| `missing` | All verified observations are absent, none is a review line and all recovery checks passed. Only this result creates a plan. |
| `interrupted` | The old note still has the before checksum and none of the logged lines. A later rollback can look the same. |
| `present`, `partial` | All or some exact observation lines already appear in destination notes, even without copied logs. |
| `different_attribution` | A claim matches but the complete line differs, for example by author, date, provenance or citation. |
| `contradicted` | A supersession or contradiction in either root touches the selected branch. This takes precedence even over a copy. |
| `possible_conflict` | The destination has a different decision at the same path, or the whole write is absent and includes a review line. Check the review target manually even when the pointer is intact and the predecessor is present. |
| `incomplete_provenance` | The author, stamp, provenance or evidence is missing or unsupported. |
| `unknown`, `drift` | A check was inconclusive or the capture no longer matches. Check the media, aliases and histories before taking a fresh snapshot. |

Review lines are `endorsed`, `supersedes` (also spelled `superseded`) and
`contradiction`. For example, a missing endorsement of a copied decision
can yield `possible_conflict` with an empty `review` list. The ID matches,
but the preview cannot tell whether the title still resolves to that note.
A missing predecessor instead gives `unknown`. Incomplete or ambiguous
lineage takes precedence over a reversal, which takes precedence over a copy.

`incomplete_provenance`, `unknown` and `drift` return exit 1. Other rows
return 0. Invalid arguments, a metadata-only snapshot or failure to create
a plan return 2. Check for
`"plan": true` on stdout before looking at a file. Use a new absolute
filename each time. The script creates it exclusively with mode 0600.
The plan contains **private note text**, including the original stamps,
source references and line IDs, write metadata, destination path and its
observed checksum (`null` for an absent file). Keep it with the private
snapshot. Review each citation and the destination with the owner. Discard
the plan and repeat the check if anything changes. There is no apply step.
This tool never merges roots, writes to a vault or calls a server.

The preview is deliberately narrow.

- It requires the old note's checksum to trace back to the write through
  unambiguous logged checksums and every line to survive outside frontmatter
  and code fences. An absent source file, ambiguous retry, mixed relation
  write or missing destination file with logged history can withhold a plan.
- It supports canonical observation lines and simple server-written version
  1 and 2 author records. It checks the author ID against the record, a matching
  stamp and provenance, and a source citation, full code pin or explicit
  owner-fiat explanation. Citation dates may specify a year, month or day.
  It neither opens nor verifies citation targets.
  It omits read sets, credentials and client settings from the plan.
- It checks explicit review pointers by ID across the selected vault's
  derived notes, regardless of title or clock order. It follows the source
  line back to earlier decisions and checks incoming reviews on both sides,
  including withdrawals of endorsements and competing replacements of a
  common predecessor. Correcting a reversal never revives earlier advice.
  It also checks reviews of destination lines with the same literal claim.
  It cannot verify title resolution, infer intent from prose, detect all
  paraphrases or recover history lost from both the logs and the notes.
- `duplicate_line_id` flags repeated observations within either vault or
  conflicting bytes for the same ID. `duplicate_write_id` flags different
  logged writes sharing an ID. `incomplete_lineage` includes missing
  predecessors, missing pointers and relevant logged lines no longer in
  the expected file. These yield `unknown`. A logged correction alone cannot
  establish a reversal. Duplicate IDs anywhere in the selected vault pair,
  unreadable log payloads or a correction without a target identifiable in
  either root flag every item for review, even an exact copy.
  A relation-only append includes its relation text in the log. Empty or
  missing `lines` leave the history incomplete. Markdown checkboxes in a
  note are outside the observation grammar and do not count as duplicates.
  Missing review lines never get a plan, even with matching predecessor IDs.
- The file and link restrictions below apply. Each note or author file is
  limited to 16 MiB. Memory grows with the selected vault contents.

## Limits

By default only the schema-2 [write log](../../docs/CONTRACT.md#52-write-log) under
`vaults/<vault>/.exograph/writes/YYYY-MM/<session>.jsonl` is used. Directory
listings check exact spelling. Only `--with-notes` and `--preview` read
derived notes and authors. No mode reads indexes, credentials or other
vaults. Export and log JSON may itself contain secrets and note lines.
The parser skips cross-vault read records. It does not
validate the full command, config, log payload or note contents. A session
ID inconsistent with the log filename makes the history unknown. A log entry can
precede an interrupted write. Manual edits, lost logs, reads and clock skew
can all mislead. Neither matching histories nor a zero establishes that
the notes match or that a store is unused.

Use trusted, stationary local trees and trusted parent directories. Verify
each chosen root link's destination yourself. Below the root, directory
and file opens refuse symlinks and device changes. Input files must be
regular and singly linked. No nested mounts, bind mounts, concurrent
changes or hostile filesystems. An export or individual log line is limited
to 16 MiB. Memory grows with distinct attempts and comparisons grow with the
square of the number of groups.

## Verify offline

```sh
python3 -IB scripts/root-inventory/test_inventory.py
python3 -IB scripts/root-inventory/test_consent.py
EXOGRAPH_TEST_BINARY=rattle/rust/target/debug/exograph python3 -IB scripts/root-inventory/test_inventory.py
EXOGRAPH_TEST_BINARY=rattle/rust/target/debug/exograph python3 -IB scripts/root-inventory/test_consent.py
```

The binary runs include a real local write and both managed policies with
the offline Codex double from [codex-workflow-1](../../eval/codex_workflow/README.md).
Tests use disposable homes. `Consent.test_switch_with_unchanged_registration`
checks the directory change and verifies that neither profile nor store
changed during inspection. `Inventory.test_upgrade_clients` exercises the
[upgrade client question](../../eval/launch_upgrade/README.md#what-it-checks)
with preserved settings that still point at different roots.
`Inventory.test_stranded_after_switch` checks the same question after new
writes on both sides with unchanged registrations. `Inventory.test_preview_stranded_write`
checks the upgrade question about losing or doubling a note with an alias,
an interrupted append, a copy, changed attribution and a later correction.
It checks both directory trees for changes.
`Inventory.test_preview_divergent_approval_and_withdrawal` forks a shared
history, then checks a source approval against a withdrawal on another
branch, a copied report and a log-only attempt. No plan is created.
