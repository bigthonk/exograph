# Check a backup against an acknowledged receipt window

A valid archive checksum confirms that the archive bytes survived intact.
The backup may still lack recent acknowledged decisions, their authorship,
write IDs, line references or supporting evidence.

Use this offline comparator alongside [the restore exercise](../../eval/restore/README.md)
and [the single-observation restore drill](../restore-drill/README.md). Where the
restore drill checks one pinned observation in depth, this script checks an
entire pre-backup receipt window across vaults against a backup cutoff and
reports coverage counts and the oldest unrecovered receipt.

## Prepare a private receipt inventory

During normal writes or step 1 of [the restore exercise](../../eval/restore/README.md),
record each acknowledged `note_append` response (`vault`, `note`, `write_id`,
`author`, `written`, and optionally `checksum` and `before_checksum`), the UTC
timestamp `acknowledged_at` when the write was acknowledged, and any essential
outgoing `evidence` targets captured from `links` (the same target shape used by
`scripts/restore-drill/README.md`). Keep the inventory in a private directory
outside both the live root and the backup (`umask 077`).

This example abbreviates checksums and commits with `...`. Use complete
values from your own acknowledgements and evidence.

```json
{
  "cutoff": "2026-12-20T12:00:00Z",
  "receipts": [
    {
      "acknowledged_at": "2026-12-20T11:45:00Z",
      "vault": "org",
      "note": "timing.md",
      "write_id": "8c41d2e09a7b.1",
      "author": {
        "id": "015ee0e9",
        "kind": "ai",
        "actor": "agent:scout",
        "chain": ["person:alice", "agent:scout"],
        "owners": {"agent:scout": "person:alice"},
        "identity_trust": "local",
        "origin": "record"
      },
      "written": [
        {"line": 10, "line_id": "a1b2c3d4e5f6"}
      ],
      "before_checksum": null,
      "checksum": "sha256:0000000000000000000000000000000000000000000000000000000000000000",
      "evidence": [
        {"vault": "org", "note": "sources/recipe.md", "checksum": "sha256:..."},
        {"vault": "person/alice", "note": "trial.md", "checksum": "sha256:..."},
        {"repo": "example.test/kitchen/timer", "path": "timer.py", "commit": "...", "lines": [1, 1]}
      ]
    }
  ]
}
```

### Capture one receipt

Use the writer's authorized view and request `"verbosity": "detailed"` on
`note_append`. In a fresh private directory save the exact tool arguments
(including explicit vault and note path) as `request.json` and the complete
acknowledgement as `append.json`. Before any other edit, save a detailed `read` of the written
note as `note.json` (use `"max_lines": 2000` or a range covering all written
observations). Save the whole note's outgoing `links` response as `links.json`
with `"kind": ["evidence"]` and `"direction": "out"`. Use a single uncut page
(`"limit": 200` if needed). These files contain private text. Keep them local.

Copy [receipt.jq](receipt.jq) here. Set the acknowledgement time from your
write record. With jq 1.6 or later, run this for an evidence-backed write.

```sh
umask 077
jq -e -s --arg ack "2026-12-20T11:45:00Z" --slurpfile note note.json \
  --slurpfile request request.json --slurpfile links links.json -f receipt.jq append.json > receipt-0.json
```

For an explicitly evidence-free write, the writer's served set must be empty.

```sh
umask 077
jq -e -s --arg ack "2026-12-20T11:45:00Z" --slurpfile note note.json \
  --slurpfile request request.json --argjson links null -f receipt.jq append.json > receipt-1.json
```

**Stop on any failure.** Check that there is one receipt per acknowledged
observation write. The filter identifies relation lines from the detailed
acknowledgement, checks every observation against the read and compares each
line's evidence with the writer's full `served` set. A missing private read
log or a narrower view can make that comparison fail. Never use empty
output as a receipt or share the writer's private inventory with other readers.

For a long note, request a line range covering all the written observations
within the 2,000-line limit. If that still requires multiple reads, assemble
the inventory separately from the complete set of ranges at the same checksum.
Do the same for paginated links, escaped anchor names, concise acknowledgements
or a different authorized view. Account for
every written observation using the original request and acknowledgement.
Check the complete set of expected targets against an independent record of
the session's served locations, restricted to that reader's authorized view.
A links export alone cannot establish completeness. If the baseline is
unavailable, treat coverage as unknown. The comparator can only check the
receipts and targets supplied to it.

### Assemble the inventory

Combine the receipts into `inventory.json` with the backup's RFC 3339
`cutoff` timestamp (for example, the time writers stopped before step 2 of the
restore exercise). Use explicit offsets and at most nine fractional digits.
For two acknowledged writes, check that each file contains exactly one receipt.

```sh
umask 077
jq -n -e --arg cutoff "2026-12-20T12:00:00Z" \
  --slurpfile first receipt-0.json --slurpfile second receipt-1.json '
  select(($first | length) == 1 and ($second | length) == 1)
  | {cutoff: $cutoff, receipts: ($first + $second)}
' > inventory.json
```

Each receipt requires `evidence` (`[]` only for explicitly evidence-free
writes). The two note checksums are optional.

- The filter records `before_checksum: null` for creation or the request's
  `expected_checksum` for an append. Preserve this field when assembling
  receipts manually. Without it, a truncated new note can look absent and
  identical lines from earlier writes may leave the result unverifiable.
- A matching post-write `checksum` can disambiguate identical lines in an
  intact snapshot. Later appends may change it without invalidating earlier
  observations.
- Keep per-caller inventories separate when readers have different vault reach
  (for example, Alice's inventory includes cross-vault evidence in
  `person/alice`; Bob's inventory includes only vaults Bob can read).

## Run from the checkout

On Linux, use Python 3.10+ and the trusted portable Exograph binary from the
same revision as the original. Point `BACKUP` at either a stopped backup or an
isolated restored root, and `INVENTORY` at your private `inventory.json`. Keep
both the inventory and the executable outside the backup. Use real paths
without symlinks or `..`.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 -I scripts/backup-coverage/coverage.py "$BACKUP" \
  --binary rattle/rust/target/debug/exograph \
  --as person:alice \
  --inventory "$INVENTORY"
```

Pass `--for <identity>` (repeatable, in chain order) when checking through a
delegated local agent chain such as `--as agent:scout --for person:alice`.

The comparator leaves both inputs untouched. It copies only `exograph.toml`,
`vaults/` and `mirrors/` into a new private `0700` directory under `/tmp`,
ignoring any existing `index/`, `credentials/` or `.lock` files. With a fresh
home and isolated environment it runs `sync --no-fetch`, then one-shot `status`,
`read` and `links` calls as the selected caller. No Git credentials, network,
model calls or running upstream are needed.

## Interpret the JSON

The report keeps receipts in the exact order of your inventory (`index: 0..N-1`)
and omits all note prose, paths, vault names, repository names, author IDs,
write IDs, line IDs, checksums and raw tool diagnostics. Use `index` to map
findings and `oldest_unrecovered` back to your private inventory.

### Receipt statuses

| Status | Meaning |
| --- | --- |
| `covered` | `acknowledged_at <= cutoff`, the vault is in the caller's reach, and the note, all expected `(line, line_id)` references, full recorded author, write ID and every listed evidence link and target matched. |
| `after_cutoff` | `acknowledged_at > cutoff`. Expected to fall outside this backup's recovery window; not queried against the backup and not counted as unrecovered. |
| `absent` | The vault rebuilt successfully and the in-window write is missing. The note may be missing, match the exact pre-write state or end before any observation from this write appears. An earlier write can still have the same `line_id`. |
| `rewritten` | `acknowledged_at <= cutoff` and the note exists with altered content where the write belongs (an expected `line_id` is gone while its line position holds different non-structural content, or `before_checksum` was `null` and a different file exists at that path). |
| `partial` | `acknowledged_at <= cutoff` and part of the write survived without in-place content rewrite, but one or more required pieces failed: missing/implicit author record, missing write ID, missing or changed essential evidence (including dropped cross-vault read logs), relocated line number, or only a subset of a multi-line write present. |
| `unverifiable` | Missing data or access boundaries prevented a reliable verdict (for example, a vault outside the caller's reach, a missing mirror for code evidence, an incomplete vault rebuild with skipped unreadable/oversize files, or a truncated/cut read). Never treated as `absent` or `covered`. |

### Counts and `oldest_unrecovered`

An incomplete rebuild prevents a clean exit. It can leave a missing target
unverifiable even when a full read of another note directly shows a rewrite.
If the write's lines are unverifiable, the receipt stays `unverifiable`.
A changed or missing evidence target appears only in its checks and does
not affect `unrecovered` or `oldest_unrecovered` for that receipt.

- `counts.total == counts.in_window + counts.after_cutoff`
- `counts.in_window == counts.covered + counts.absent + counts.partial + counts.rewritten + counts.unverifiable`
- `counts.unrecovered == counts.absent + counts.partial + counts.rewritten` (confirmed negative results only; `unverifiable` is tracked separately so missing data is never misreported as a confirmed loss)
- `oldest_unrecovered` is `null` when `counts.unrecovered == 0`; otherwise it names `{"index", "acknowledged_at", "status"}` for the earliest unrecovered receipt by UTC `acknowledged_at` (tie-broken by lowest `index`).

### Exit codes

| Exit | Meaning |
| --- | --- |
| `0` | Offline rebuild succeeded (`rebuild == "retained"`), at least one in-window receipt was checked, and every in-window receipt is `covered` (`unrecovered == 0` and `unverifiable == 0`). Later `after_cutoff` writes do not fail exit `0`. |
| `1` | Report written to stdout; review needed (incomplete rebuild, zero in-window receipts, or any `unrecovered` or `unverifiable` receipt). |
| `2` | Could not run safely or validate inputs (bad arguments, unsafe path, malformed inventory, invalid config, refused caller identity, or tool error/timeout). No report is printed. |
| `130` | Interrupted by `SIGINT`, `SIGTERM` or `SIGHUP` before cleanup started, after removing the temporary copy. No report is printed. Once cleanup starts, those signals are ignored until exit, so an interrupt during cleanup finishes removal and exits with the check's normal status and report. |

## Limits

- Run as a trusted operator on a trusted, self-contained schema-2 backup or
  isolated restored root on Linux. Stop all writers and keep inputs stable
  throughout. No nested mounts, bind aliases, linked worktrees or external Git
  object stores. Staging rejects symlinks, hardlinks, special files, device
  changes, `.git` files, `commondir` and object alternates. It cannot detect
  concurrent replacements or same-device bind mounts.
- Local `--as` / `--for` selects a read view and does not authenticate a user;
  the operator already has filesystem access to all vaults. Do not expose this
  command as a service. Only tool answers for the selected caller are used, so
  receipts or cross-vault evidence in vaults outside that caller's reach report
  `unverifiable` rather than leaking existence or reporting `missing`.
- Checks acknowledged observation lines returned by `read(..., verbosity: "detailed")`
  and outgoing `evidence` edges from `links`. Pure relation lines do not carry
  per-line authorship, write IDs or evidence edges in `read`/`links` and should
  be omitted from `written`.
- Within each note, one surviving line can match only one receipt. Recorded
  write IDs take priority. Without a write ID, a matching post-write checksum
  or an uncontested exact position can establish that the text survived.
  Ambiguous duplicate claims and unowned text found only at a different
  position are `unverifiable`. When a surviving observation moves into the place of a
  deleted one in a multiline write, the write is `partial`.
- An evidence note edited after the write but before the backup will report
  `changed` (causing `partial`); compare with pre-backup note checksums as in
  `scripts/restore-drill/README.md` to distinguish a pre-existing edit from a
  backup defect.
- Code and commit reads are bounded by Exograph's 2,000-line and 256 KiB tool
  limits; a truncated or cut read becomes `unverifiable`.
- On normal exit, errors and ordinary interrupts (`SIGINT`, `SIGTERM`, `SIGHUP`
  unless already ignored), the private copy under `/tmp` is removed before
  exiting. Once cleanup starts, those signals are ignored until exit, so a
  signal arriving during final cleanup completes removal and exits with the
  check's normal status and report. A forced kill (`SIGKILL`) or crash can
  leave a `backup-coverage-*` directory under `/tmp`; inspect and remove any
  leftover copy yourself.

## Test with invented data

```sh
python3 -IB scripts/backup-coverage/coverage_test.py --binary rattle/rust/target/debug/exograph -v
```

The tests use jq 1.6+, Git and the [public restore fixture](../../eval/restore/run.py) in
isolated temporary homes with synthetic data only. They verify input
preservation (bytes, modes, inodes, mtimes, ctimes), omission of private prose
and identifiers, access boundaries, and all coverage classifications and counts.
