# Rehearse a stopped local backup

Use this between steps 2 and 3 of [the restore exercise](../../eval/restore/README.md).
Can the selected reader still recover a particular observation, its author,
write ID and the evidence behind it? Run once per observation and reader.
The drill takes no destination and never starts a server.

If both copies have accepted writes since the restore,
[compare their write histories](COMPARE.md) before reconciling them.

## Save a baseline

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
  Stop all writers and keep the tree stable throughout. No nested mounts,
  bind aliases, linked worktrees or external object stores. The drill rejects
  symlinks, multiply linked files, special files, device changes, `.git`
  files and Git `commondir` or object alternate files in the staged inputs.
  It cannot detect concurrent replacements or same-device bind mounts.
  Check config and remotes for embedded secrets before taking the backup.
- Local `--as` selects a view and does not authenticate a user. The operator
  already has filesystem access to all vaults. The rebuild checks the whole
  root. Only tool results for that person are used to check observations
  and evidence. Do not expose the command as a service.
- This checks selected locations, including the pinned revision, through the
  binary. It does not certify every object, detect extra links, compare file
  modes or check the original mirror heads. Continue the manual comparisons
  in step 4 before resuming writes. The drill compares a note target by its
  whole-file checksum even when the text is truncated. Code and commit reads
  can exceed the tool limits of 2,000 lines or 256 KiB of response JSON.
- The drill cleans up on normal exit, errors and ordinary interrupts
  (SIGINT, SIGTERM and SIGHUP unless already ignored). Once cleanup starts,
  it ignores these signals until it exits.
  A crash or forced kill can leave a sensitive `restore-drill-*` directory
  in `/tmp`. Inspect your own leftover copy before removing it.

## Test with invented data

```sh
python3 -IB scripts/restore-drill/drill_test.py --binary rattle/rust/target/debug/exograph
```

The tests use Git and the [public fixture](../../eval/restore/run.py) in an
isolated home. They compare bytes and metadata of the original, backup and
an existing directory before and after each run. The interruption test
sends SIGINT, SIGTERM and SIGHUP in separate runs while a stand-in for
`sync` holds the staged copy open.
