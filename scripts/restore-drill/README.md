# Rehearse a backup before restoring

Use these scripts between steps 2 and 3 of [the restore exercise](../../eval/restore/README.md).
Run `preflight.py` first on an explicitly supplied extracted backup to check
for missing authority logs, inconsistent revisions, incomplete file copies and
absent capture metadata before trusting its contents. Then run `drill.py` once
per observation and reader to verify whether the selected reader can still
recover a particular observation, its author, write ID and supporting evidence.
Neither script takes a destination or starts a server.

If both copies have accepted writes since the restore,
[compare their write histories](COMPARE.md) before reconciling them.

## Preflight before rehearsal

Operators often receive extracted archives without proof that hosted writers
had stopped. `drill.py` checks only the sampled observation and assumes a
stopped copy; an interrupted append, torn write log, partially copied author
ledger or uncommitted hosted write elsewhere in the root can go unnoticed.

On Linux, use Python 3.10+, Git and the trusted portable Exograph binary from
the same revision as the original. Set `BACKUP` to the extracted copy and, if
available, `CAPTURE` to a capture metadata JSON file kept outside the backup.
Use real paths without symlinks or `..`.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 -I scripts/restore-drill/preflight.py "$BACKUP" \
  --binary rattle/rust/target/debug/exograph --as person:alice --capture "$CAPTURE"
```

Omit `--capture` when no capture attestation accompanied the archive. Pass
`--mode hosted` to require a clean working tree or `--mode local` to allow
uncommitted local files. A conflict with the capture mode is a mismatch.
The default `--mode auto` uses `capture.mode` when provided and
otherwise treats roots with credential-backed writes, `identity_trust: credential`
records or `Exograph-Write:` commits as hosted.

### Capture metadata

Have the operator record these values at the source while writers are stopped
and protect the file separately. Use the SHA-256 of the original
`exograph.toml`, the Git HEAD of each expected vault and, if available, the
configured mirror refs. A JSON `null` means a present vault with no first
commit. Omit vaults that never existed. Recreating the file from the received
archive cannot establish what was lost or whether the writer stopped.

```json
{
  "version": 1,
  "mode": "hosted",
  "writer_stopped": true,
  "captured_at": "2026-12-26T12:00:00Z",
  "config_sha256": "sha256:<64 lowercase hex>",
  "vault_heads": {
    "org": "<40 or 64 lowercase hex>",
    "person/alice": null
  },
  "mirror_heads": {
    "example.test/kitchen/timer": {
      "refs/heads/main": "<40 lowercase hex>"
    }
  }
}
```

`version`, `mode`, `writer_stopped`, `captured_at` and `config_sha256` are
required. `vault_heads` and `mirror_heads` are optional. Unknown fields and
duplicate keys are rejected. A configuration-only capture file without `vault_heads` cannot
independently establish the expected vault inventory, so preflight reports
`capture_metadata: "unverifiable"` and `rehearsal_ready: false` until
`vault_heads` attests the expected vaults. A reachable vault might never have
been created, so an absent directory without inventory makes completeness
unverifiable. A missing vault listed in the inventory makes it incomplete.
In `mirror_heads`, `"HEAD"` is also accepted for a ready mirror. Vault Git
checks support SHA-1 and SHA-256. Exograph's mirror reader requires SHA-1.

### What preflight checks and how to read the JSON

Preflight first reads only `exograph.toml` through `exograph call --as ... status`
to determine the caller's read reach (`server.vaults`), then copies only
`exograph.toml`, `mirrors/` and the vaults inside that reach into a private
`/tmp/restore-preflight-*` directory. While staging Git repositories, it rejects
unsafe repository-local configuration (`include`, `includeIf`, `filter`,
`worktree`, hooks, monitors and external helpers) and writes a minimal
allowlisted Git config with `filemode = false` in the staged copy. It never
opens vaults outside the caller's reach and never reads `credentials/` or the
disposable `index/`. It reuses `exograph sync --no-fetch`,
`exograph call status`, `exograph call read` and `git fsck` / `git diff --cached`
/ `git status` / `git log` / `git cat-file` / `git merge-base` on the private
copy. It checks the recorded checksums of both visible and redacted note reads
against disk, write logs and Git history. An unknown checksum for a note that
has since changed is unverifiable. A missing pin and an unreachable commit
are counted separately.

As in [the write log contract](../../docs/CONTRACT.md#52-write-log), two
merged clones can repeat order numbers. Duplicate write IDs are still an
error. If a retry landed, the check disregards the superseded attempt and
its read evidence. A final write that never reached disk still fails.

The copied Git index is checked for staged changes. Preflight then builds a
fresh index with `git read-tree` so flags such as `skip-worktree` cannot hide
missing files. Each `Exograph-Write` trailer must have a write log entry.
Each credential-backed write must have a trailer in the vault's HEAD history,
even if a later operator committed its files by hand. Local writes can predate
hosting and need no trailer.

The JSON omits paths, names, IDs, note text and raw diagnostics, and reports
**consistency** and **completeness** separately:

| Field | Values | Meaning |
| --- | --- | --- |
| `completeness` | `complete`, `incomplete`, `unverifiable` | Whether the expected files, visible authority logs, author records, mirrors and configured refs are present and pass file checks. The disposable `index/` may be absent. An intact mirror from the wrong revision can be complete but inconsistent with a logged pin. |
| `consistency` | `consistent`, `inconsistent`, `unverifiable` | Whether write-log checksum chains, cross-vault read logs, Git integrity, hosted commits, mirror pins and capture metadata agree as one quiescent snapshot. Never `consistent` when `capture_metadata` is `absent`, `unstopped` or `unverifiable`. |
| `capture_metadata` | `attested`, `absent`, `unstopped`, `mismatch`, `unverifiable` | Whether a valid `writer_stopped: true` attestation matched the backup (`attested`), was not supplied (`absent`), reported `writer_stopped: false` (`unstopped`), disagreed with mode, config or heads (`mismatch`), or omitted `vault_heads` or named out-of-reach vaults (`unverifiable`). |
| `disposable_index` | `absent`, `present` | Whether `index/` existed in the extracted backup. Always ignored during rebuild. |
| `rehearsal_ready` | `true`, `false` | `true` only when `completeness` is `complete`, `consistency` is `consistent` and `capture_metadata` is `attested`. |

Under `checks`, `authority_logs`, `revisions` and `file_copies` break findings
down by cause, and `counts` gives non-identifying tallies. Missing visibility
stays distinct from a negative result: for example, if a shared write logs
`redacted` reads whose writer can reach a vault outside the caller's `--as`
scope, or if a mirror is absent so pinned commits cannot be queried, those
checks report `unverifiable` rather than `missing` or `inconsistent`.

Exit codes match `drill.py`: exit 0 means `rehearsal_ready` is `true`; exit 1
means review the report before trusting or rehearsing the backup; exit 2 means
preflight could not run safely or validate inputs; exit 130 means it handled an
interrupt (SIGINT, SIGTERM or SIGHUP) and produced no report.

## Save a baseline for rehearsal

During step 1, save the JSON from the detailed `read` and outgoing evidence
`links` calls in step 4 as `note.json` and `links.json` in a private directory
outside the root and backup. Use the same local person for both. These files
can contain private text. Keep the baseline as securely as the backup.

For the exercise's single observation in `org/timing.md`, run this in that
directory (uses jq). For a longer note pass a narrow `lines` range or
`"max_lines":2000` to `read`, then select the right element of `lines`.
Stop if jq exits nonzero. Check for a cut answer or a further page.
Choose an observation with a recorded author (`origin: "record"`) and a write
ID. The drill needs both to compare with the restored answer.
Select at least one evidence link. Check the original answers first.
The baseline cannot detect evidence that was already lost.

```sh
umask 077
jq -e --slurpfile links links.json '
  select(.truncated == false and .cut != true)
  | $links[0] as $page
  | select($page.more == false and $page.cut != true and all($page.edges[]; .cut != true))
  | .lines[0] as $line
  | select($line.cut != true and $line.author.origin == "record" and $line.write_id)
  | $line | {loc, author, write_id,
      evidence: [$page.edges[] | select(.kind == "evidence" and .from == $line.loc) | .to]}
  | select(.evidence | length > 0)
' note.json > expected.json
```

The four fields are the full observation location (including checksum, line
number and ID), recorded author, write ID and a list of expected target
locations. Keep only the evidence you want checked. For paged links, include
the selected `to` objects from all pages. A note target needs its vault, path
(`note`) and checksum. A code target needs the repository, path, full commit
and any line span or symbol. A commit alone checks the diff. Use a separate
baseline for Bob, whose results omit Alice's private evidence.

For each note target, compare the `to.checksum` from `links` with the current
`loc.checksum` from `read` on that vault and note in the original. Save those
answers privately. The link records the version seen by the writer. If the
note has since been edited, a perfect copy will report `changed` too. Use the
original answers to tell a pre-existing change from a restore problem.

## Run from the checkout

On Linux, use Python 3.10+ and the trusted portable Exograph binary from
the same revision as the original. Set `BACKUP` to the stopped copy and
`EXPECTED` to your private `expected.json`. Keep both the baseline and the
executable outside the backup. Use real paths without symlinks or `..`.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 -I scripts/restore-drill/drill.py "$BACKUP" \
  --binary rattle/rust/target/debug/exograph --as person:alice --expect "$EXPECTED"
```

The drill copies only `exograph.toml`, `vaults/` and `mirrors/`, including hidden
and untracked files, into a new private directory under `/tmp`. Allow space
for that copy and a fresh index. It ignores the old index, locks and hosted
credentials. With a fresh home and an isolated environment it runs
`sync --no-fetch`, then one-shot `status`, `read` and `links` calls as the selected
person. No Git credentials, network, model or running upstream are needed.

## Interpret the JSON

The report uses the order of your evidence list and omits paths, names, IDs,
text and raw diagnostics. Each item checks the **link** from this line and
the **target** independently. A surviving link can point to a lost Git object.
A readable source can have lost the log tying it to the write.

| Result | Meaning |
| --- | --- |
| `retained` | The expected value matched. For the rebuild, sync succeeded offline with no missing refs or skipped vault files. |
| `changed` | The note or note target was readable at the expected path with a different checksum. This alone cannot date the change. |
| `missing` | The expected value was absent or different. For example, a visible target returned `not_found` after a successful rebuild of that part, or a complete links answer omitted the expected edge. |
| `unverifiable` | The check couldn't establish the answer. Examples include a vault outside the reader's reach, an unavailable mirror, a truncated read or a missing observation needed to check authorship. After an incomplete vault rebuild, absent links and mismatched author or write records also get this result. |

Exit 0 means every selected check passed. Exit 1 means review the report.
Exit 2 means the drill could not run safely or complete the calls. Check
paths, permissions, free space, JSON, local identity and binary version.
Exit 130 means the drill handled an interrupt and produced no report.
Each command has a ten-minute timeout. Keep the backup intact on any
failure. A missing or unverifiable result cannot establish that the original
never had a note or supporting evidence. For example, a commit outside the
tracked refs can still be on disk even though the binary returns `not_found`.
The drill checks what the selected reader can recover through the tools.

## Limits

- Run as a trusted operator on a trusted, self-contained schema-2 backup.
  Keep the extracted backup tree stable throughout. No nested mounts,
  bind aliases, linked worktrees or external object stores. Both scripts reject
  symlinks, multiply linked files, special files, device changes, `.git`
  files and Git `commondir` or object alternate files in the staged inputs
  (and `preflight.py` also rejects non-directory or symlinked `index/`,
  `config.worktree`, `.git/worktrees` and unsafe repository-local Git config
  directives such as `include`, `includeIf`, `filter` or `worktree`). Staged
  Git checks run with `core.fileMode=false`, so file-mode changes are not
  compared. They cannot detect concurrent replacements or same-device bind
  mounts. Check config and remotes for embedded secrets before taking the
  backup.
- Preflight cannot prove that writers were stopped from file contents or
  timestamps alone. Without a valid `writer_stopped: true` capture metadata
  file that includes `vault_heads`, `consistency` is at best `unverifiable`
  even when `completeness` is `complete` and all timestamps match. An empty
  `vaults/` directory with no `vault_heads` inventory is also `unverifiable`.
- Readiness covers the selected view and the evidence available in that copy.
  Preflight trusts the capture operator. It cannot authenticate the attestation,
  spot an omitted untracked file with no log or baseline, or identify an older
  intact backup as stale. Without `mirror_heads` it checks configured refs and
  logged pins but cannot compare original mirror tips. Keep the independent
  observation baseline for rehearsal. Notes over 8 MiB are unverifiable.
  Log files over 64 MiB fail the framing check. Verification requires
  schema-2 write entries with `before` and `after` checksums (`before` can
  be null for creation). A legacy entry without `after` fails this check
  even if the reader could recover some lines from it.
- Local `--as` selects a view and does not authenticate a user. The operator
  already has filesystem access to all vaults. Do not expose either command as
  a service. `preflight.py` stages and inspects only vaults inside that
  person's read reach (`server.vaults`), evaluates redacted read-log reach
  under the backup's `exograph.toml`, and never reads `credentials/`. When a
  writer could reach vaults outside the caller's scope (or when capture
  metadata names out-of-scope vaults), those checks remain `unverifiable`
  rather than crossing the access boundary. In `drill.py`, the rebuild checks
  the whole root while tool calls stay scoped to the selected person.
- `drill.py` checks selected locations, including the pinned revision, through
  the binary. It does not certify every object, detect extra links, compare file
  modes or check the original mirror heads. Continue the manual comparisons
  in step 4 before resuming writes. The drill compares a note target by its
  whole-file checksum even when the text is truncated. Code and commit reads
  can exceed the tool limits of 2,000 lines or 256 KiB of response JSON.
- Both scripts clean up on normal exit, errors and ordinary interrupts
  (SIGINT, SIGTERM and SIGHUP unless already ignored). Once cleanup starts,
  they ignore these signals until they exit.
  A crash or forced kill can leave a sensitive `restore-preflight-*` or
  `restore-drill-*` directory in `/tmp`. Inspect your own leftover copy before
  removing it.

## Test with invented data

```sh
python3 -IB scripts/restore-drill/preflight_test.py --binary rattle/rust/target/debug/exograph
python3 -IB scripts/restore-drill/drill_test.py --binary rattle/rust/target/debug/exograph
```

The tests use Git, synthetic hosted and local roots, and the
[public fixture](../../eval/restore/run.py) in isolated homes. They compare
bytes and metadata of the original, backup and an existing directory before and
after each run, including interrupted appends, partially copied author ledgers,
absent disposable indexes, access-boundary isolation and signal cleanup.
