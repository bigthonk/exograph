# Compare diverged branches of a restored memory

After [recovering a stopped local root](README.md#recover-a-stopped-local-root),
two restored copies can diverge further: one copy may record a correction
(`[supersedes]`) while another records an endorsement (`[endorsed]`), a
contradiction (`[contradiction]`), an independent addition, or a competing
correction on the same common line. Copying whichever file is newer can erase
the disagreement or silently apply an old endorsement to a different revision.

`eval/restore/branch_compare.py` compares two stopped copies (`--left` and
`--right`) against an explicit common snapshot (`--base`) for a named vault and
note, plus any same-vault notes with resolved incoming review relations
(`endorses`, `supersedes`, `contradicts`) targeting that note (such as
`org/review.md` endorsing `org/timing.md`). It consumes only Exograph's offline
CLI (`sync --no-fetch` and one-shot `call` for `status`, `read`, and `links`)
on disposable staged copies under `/tmp` (staging source files with mode `0400`
while building a fresh `index/` inside the temporary copy). It never modifies
`--base`, `--left`, or `--right`, never replays or merges writes, and never
recommends applying an endorsement to a different revision.

## Use from the restore workflow

Use this command after step 2 of [the restore exercise](README.md#recover-a-stopped-local-root)
when you hold the common stopped backup (`BASE`) and two stopped restored
copies (`LEFT` and `RIGHT`) that may have accepted separate edits. Keep all
three copies stopped and intact. For quick two-export previewing of
duplicate-looking writes without staging roots, see
[`scripts/restore-drill/COMPARE.md`](../../scripts/restore-drill/COMPARE.md).

On Linux with Python 3.10+ and the trusted portable Exograph binary from the
same revision as the copies, write the report into a **new** private directory
outside all roots:

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
(
  set -eu
  umask 077
  mkdir "$PRIVATE"
  python3 -IB eval/restore/branch_compare.py \
    --binary rattle/rust/target/debug/exograph \
    --as person:alice \
    --base "$BASE" \
    --left "$LEFT" \
    --right "$RIGHT" \
    --vault org \
    --note timing.md > "$PRIVATE/branch-report.json"
)
```

Use real paths without symlinks, hard links, or `..`, and do not nest any input
directory inside another. Keep `branch-report.json` private: it contains
authorized note lines, locations, authors, write IDs, and reader-visible
evidence targets. Never share Alice's report with Bob.

## Read the JSON report and exit codes

| Exit | `status` | Meaning |
| --- | --- | --- |
| `0` | `no_divergence` | Ancestor verified, offline rebuilds clean, write lineage complete, and no one-sided changes, conflicts, or non-observation text differences exist between the two copies. |
| `1` | `review_required` | Ancestor verified and lineage complete, with at least one item in `conflicts`, `one_sided_changes`, or `non_observation_changes`. Inspect `proposed_reviews` before deciding what to retain. |
| `2` | `withheld` | Conclusions are withheld (`conclusions_withheld: true`). Inspect `withheld_reasons` (and `incomplete_lineage` when access is permitted). Never treat exit 2 as "no divergence". |
| `130` | *(none)* | Interrupted by `SIGINT`, `SIGTERM`, or `SIGHUP`; temporary staged copies were cleaned up. |

When `conclusions_withheld` is `false`, the report partitions findings into:

- `shared_occurrences`: verified observations present on both copies, labeled
  `common_snapshot` (verified in `--base`, `--left`, and `--right`) or
  `post_base_shared_write` (identical post-base `write_id`, single consistent
  author, ordered batch, resolved review relations, and visible evidence on
  both copies). Per-branch contextual metadata (`text`, `anchors`, `pointers`,
  `unresolved_pointers`, `sources`, `superseded_by`, `valid`, and
  `anchor_status`) is stored under `locations.left` and `locations.right` (and
  omitted at top level with `branch_metadata_differs: true` when branches have
  different mirror heads, raw trailing whitespace, or resolution state).
- `one_sided_changes`: post-base changes appearing on only one branch
  (`addition`, `correction`, `endorsement`, `contradiction`) that do not
  conflict with the other branch. If a one-sided correction replaces a line
  that already has a shared endorsement, `existing_predecessor_endorsements`
  lists that endorsement and sets
  `apply_existing_endorsements_to_new_revision: false`.
- `conflicts`:
  - Conflicts on a verified common predecessor: `competing_corrections`,
    `correction_vs_endorsement`, `correction_vs_contradiction`,
    `endorsement_vs_contradiction`, `competing_contradictions`.
  - `independent_duplicate_write`: identical observation text written
    independently on both branches under distinct `write_id`s.
  - `conflicting_attribution`: incompatible authors, surviving batch lines,
    cross-note `write_id` reuse, asymmetric relation resolution, or visible
    evidence differences under a shared `write_id`, or incompatible recorded
    authors on identical text. A one-sided line whose review relation points
    at a line of a write with more than one recorded author, or with lines in
    more than one note, is listed here too and never as an ordinary one-sided
    change; an endorsement among them keeps its pin in the conflict.
  - A line that is the same on both copies, in a write that has one author
    and the same lines on both copies, stays a common predecessor when that
    write is listed as `conflicting_attribution` for another reason (for
    example another line of the write whose pointer resolves on one copy
    only). Conflicts on such a line are listed beside the attribution
    conflict.
- `non_observation_changes`: post-base non-observation text, whitespace,
  placement, shared-write ordering, or byte differences on any compared note
  (including newly created related notes) so differing files are never
  reported as `no_divergence`.
- `proposed_reviews`: unified review list carrying full recorded provenance
  (`author`, `provenance`, `write_id`, `category`, `pointers`, `anchors`,
  `sources`, `superseded_by`), reader-visible `evidence`, and
  `never_retarget_endorsement: true`. Every resolved endorsement involving the
  subject note (incoming or outgoing) across every conflict and one-sided
  review is pinned strictly to its exact cited `line_id` and `write_id`
  (`endorsed_revision_line_id`, `endorsed_revision_write_id`,
  `applies_only_to_endorsed_revision: true`). An endorsement that cites
  several lines has one pin per cited line, also in a conflict that concerns
  only one of those lines; a correction that replaces several lines brings
  the shared endorsements of its other lines into such a conflict. When a
  base endorsement loses
  resolution on both branches, its historical base pin is retained with
  `origin: "common_snapshot"` and `historical_base_resolution: true`.
  When both branches carry an identical conflict entry or endorsement pin in
  every non-branch field, it is represented once with `"branch": "both"`.

Reversing `--left` and `--right` preserves conflict membership, conflict kinds,
ordering, withholding reason sets, and all source checksums, flipping only the
`"left"` / `"right"` branch labels. Two details still follow the order of
the inputs; see [Limitations](#limitations).

## Access boundaries

1. Before touching any vault directory, `branch_compare.py` stages only
   `exograph.toml` from each copy and runs `exograph call --as <person> status`
   to determine the caller's read reach (`server.vaults`).
2. If the caller is refused or `--vault` is outside `server.vaults` in any
   copy, the script immediately returns `status: "withheld"` with
   `withheld_reasons: ["access_denied"]` and a fixed message, without opening
   that vault or disclosing whether any note exists.
3. Only `exograph.toml`, `mirrors/`, and vaults inside `server.vaults` are
   copied into the private `/tmp/exograph-branch-compare-*` workspace. Vaults
   outside the caller's reach, `credentials/`, and disposable `index/`
   directories are never opened or copied.
4. Evidence links come exclusively from `exograph call --as <person> links`
   and stay scoped to the caller (for example, Bob sees only `org/sources/recipe.md`
   and pinned code, never `person/alice/trial.md`).

Local `--as` selects a view and does not authenticate a user; the operator
already holds filesystem access to the backups. Do not expose this script as a
service.

## Missing data vs negative result

| Condition | Result | Why it is distinct from a negative result |
| --- | --- | --- |
| Both copies match `base` (or share identical post-base writes) with clean rebuilds and complete lineage | `no_divergence` (exit 0) | Verified clean negative result. |
| `--base` omitted or missing | `withheld`: `missing_ancestor` (exit 2) | No explicit common snapshot was supplied. |
| `base` observations, byte prefix, base write batches, or reader-visible base evidence are not preserved in both copies, or `base` has no observations | `withheld`: `unverified_ancestor` (exit 2) | Common ancestry could not be proved; conclusions are withheld. |
| Caller refused or `--vault` outside `server.vaults` | `withheld`: `access_denied` (exit 2) | Access boundary enforced without revealing existence. |
| Target note returns `not_found` in an accessible vault after a clean rebuild | `withheld`: `missing_target_note` (exit 2) | Missing note in one or more copies; distinct from `access_denied` and `no_divergence`. |
| Offline `sync --no-fetch` reports errors, missing refs, skipped files, or rejected authors | `withheld`: `incomplete_rebuild` (exit 2) | Incomplete rebuild cannot prove absence of notes, relations, or conflicts. |
| Any observation in a note that was read lacks a valid `write_id` or recorded `author`: the named note, a note with review relations to it, or a note its own review relations point to | `withheld`: `incomplete_lineage` (exit 2) | Missing write log or unlogged edit prevents verifying shared vs independent history. |
| Any `read` or `links` response is `cut` or exceeds safe page/size caps | `withheld`: `truncated_or_cut` (exit 2) | Partial tool output cannot support a complete comparison. |
| Code anchor shows `drift: "unresolved"` | `anchor_status: "unresolved"` on the occurrence | Missing mirror or commit data is distinct from `drift: "none"`. |
| Occurrence has `evidence: []` or fewer targets | `evidence_visibility: "scoped_to_reader"` | Reflects only evidence visible to this reader in recovered logs; never proves no private source was read. |

## Limitations

- Operates on stopped, self-contained local schema-2 copies on one filesystem
  device on Linux using the same Exograph binary revision. Keep all three input
  trees stable throughout with no nested mounts, bind aliases, linked Git
  worktrees, or external object stores. Staging rejects symlinks, hard links,
  special files, device changes, linked Git worktrees, Git alternates, and
  nested mounts visible in Linux `/proc/self/mountinfo` (including same-device
  bind mounts), failing closed (`invalid_input`) if `/proc/self/mountinfo` is
  unreadable or empty; it cannot detect concurrent filesystem replacements
  during staging.
- Does not modify, merge, or replay writes, and does not perform hosted
  rollback or root-wide vault inventory checks.
- Scope is the named `--vault`/`--note` plus all observations in same-vault
  notes with resolved incoming review relations (`endorses`, `supersedes`,
  `contradicts`), and ancestor/lineage verification of same-vault notes
  referenced by outgoing review relations from the named note. In such an
  outgoing target note every line must have a write log and a recorded author,
  but a logged line added there on one copy is not listed as a change: compare
  that note by name to see it. Review relations that start in a discovered
  related note are followed when they end in a note already read (that note
  itself, the named note, another discovered note or an outgoing target
  note), so competing corrections inside `org/review.md` are the same
  conflict whether `review.md` or `timing.md` is named. Review relations from
  discovered related notes to other notes are not
  traversed. Edits in unrelated notes, or cross-note pointers that failed to
  resolve in Exograph, are outside scope (unresolved pointers on the target
  note and discovered related notes are reported under `unresolved_pointers`).
- Two details of a report follow the order of `--left` and `--right`. When
  both copies carry a post-base write under one reused `write_id` with
  different lines, `duplicate_body_across_writes` on that
  `conflicting_attribution` conflict is worked out from the left copy's lines
  only. And `incomplete_lineage` entries that differ only in their branch are
  listed `left` before `right`. Conflict membership and the withholding
  reasons are the same in both orders.
- For a *base* observation, missing or altered reader-visible evidence logs are
  detected against `--base`. For a *post-base* observation, a lost private read
  log cannot be detected without a separate baseline from the branch that made
  the write.
- Temporary workspaces under `/tmp/exograph-branch-compare-*` are removed on
  normal exit, errors, and handled signals; a hard kill (`SIGKILL`) can leave a
  temporary directory that the operator should inspect and remove.

## Run the colocated tests

The test suite uses only synthetic fixtures from `eval/restore/run.py` in
isolated temporary homes and checks source checksums, access boundaries,
ancestor verification, missing-data withholding, and input reversal symmetry:

```sh
python3 -IB eval/restore/branch_compare_test.py --binary rattle/rust/target/debug/exograph -v
```

Omit `--binary` (and leave `EXOGRAPH` unset) to run only the pure helper tests.
