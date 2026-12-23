# A manifest for backups of a local root

A proposal, for issue 419. [`recover.py`](recover.py) writes and reads exactly this, so
that it can be tried. Nothing in `docs/CONTRACT.md` changes. A command of Exograph, a
supported file format, or a field in `status` would each need the owner's decision. They
are listed at the end.

## A backup is a folder

```
<backup>/                 mode 0700, made by `backup`, which refuses a path that exists
├── manifest.json         what was copied, what was left out, and what the files said
├── root/                 exograph.toml, vaults/ and mirrors/, and nothing else
└── recoveries.jsonl      one line for each measured recovery. Absent until there is one
```

A folder with no `manifest.json` is not a backup. The manifest is written last, with a
rename, and only after the root was read a second time and found unchanged. An
interrupted copy, or a copy of a root that was being written to, has none.

## `manifest.json`

One JSON object. Paths are relative to the root, `/`-separated, as in the contract. The
example is cut short: `...` stands for what was left out, and the fixture's 99 files are
down to four.

```json
{
 "format": "exograph-backup-manifest/0",
 "created": "2026-12-23T08:02:02Z",
 "dirs": { "vaults": "0775", "vaults/org": "0700", "vaults/org/.exograph/writes/2026-12": "0700" },
 "files": {
  "exograph.toml": { "bytes": 181, "mode": "0664", "sha256": "dec93dc2..." },
  "vaults/org/timing.md": { "bytes": 213, "mode": "0600", "sha256": "..." },
  "vaults/org/.exograph/writes/2026-12/9a5198e3ee33.jsonl": { "bytes": 1640, "mode": "0600", "sha256": "..." },
  "vaults/org/.git/HEAD": { "bytes": 23, "mode": "0664", "sha256": "..." }
 },
 "links": {},
 "skipped": [],
 "excluded": {
  "credentials": { "entries": 1, "why": "hosted credential state: ..." },
  "index": { "why": "derived from the files. ..." },
  ".lock": { "why": "the write lock of this root. ..." },
  "scratch.txt": { "why": "not part of a root as the contract lays it out. ..." }
 },
 "cautions": [],
 "git": {
  "vaults/org/.git": {
   "head": "2c8192a031efd55f8a2fd77dab81e5cc25374aac", "branch": "refs/heads/master",
   "refs": { "refs/heads/master": "2c8192a031efd55f8a2fd77dab81e5cc25374aac" }, "whole": true,
   "uncommitted": { "notes": 3, "sources": 0, "author_records": 3, "write_logs": 4, "other": 0,
                    "ignored": 0, "deleted": 0 }
  },
  "mirrors/example.test/kitchen/timer.git": {
   "head": "95bdd7e62982bfca1fb7f433e0af145e925da39d", "branch": "refs/heads/master",
   "refs": { "refs/heads/master": "95bdd7e62982bfca1fb7f433e0af145e925da39d" }, "whole": true
  }
 },
 "provenance": { "verdict": "NO LOSS FOUND", "missing": [], "unexplained": [],
                 "vaults": { "org": { "lines": 7, "author_records": 3, "write_entries": 5, "...": 0 } } }
}
```

| Field | Holds |
|---|---|
| `format` | The name and version of this format. `0` is the prototype's |
| `created` | When the manifest was written, RFC 3339 in UTC |
| `dirs` | Every folder that was copied, with its permission bits. Empty folders too: git needs some |
| `files` | Every file that was copied: size, SHA-256 of its bytes, permission bits |
| `links` | Every symbolic link, with its target as text. A link is copied as a link and never followed. The target is kept as it was written, so an absolute one names a path of the machine it was made on |
| `skipped` | Sockets, pipes and devices that were found and not copied |
| `excluded` | Every other name at the top of the root, with the reason. For `credentials`, the number of entries and no name |
| `cautions` | A shallow or partial clone, links in a vault, or a link where a vault would be: the copy holds what was there, and that may be less than a reader expects. `verify` and `restore` repeat them |
| `git` | For each git directory in the copy: head, branch, refs, and whether `git fsck` found the history whole: every object there and readable. For a vault, what the working tree holds that no commit does, by kind: `uncommitted`. If git could not say, it is `null` and `unknown` has git's first line. Where the history is not whole, `error` has git's first line about it, without the folder it was read in. A ref holds the id of what it names, which for an annotated tag is the tag and not its commit |
| `provenance` | The report of `eval/integrity/check.py` on the copy, without its instructions: verdict, counts for each vault, and what is missing or unexplained |

Rules a reader of the manifest holds it to, before creating anything from it:

- The first part of every path is `exograph.toml`, `vaults` or `mirrors`. No part is
  empty, `.` or `..`. Every path's folder is itself in `dirs`. No path is listed twice.
- A link is below `vaults/`, is not a folder of vaults, and is not inside a git
  directory. Git is asked only about folders in `dirs`.
- Permission bits are the lower nine. No set-user-id bit is restored.
- `exograph.toml` is in `files`.

**The id of a backup is the SHA-256 of the bytes of `manifest.json`.** `backup` prints it.
Kept somewhere else, it shows later that the manifest is the one that was made. Each
receipt names the id of the manifest it measured.

What the manifest does not have: the time of each file (the copy keeps it, the manifest
does not vouch for it), owners, ACLs and extended attributes.

### How it relates to the inventory of #405

`check.py --save` writes an inventory: path, size, SHA-256 and line count of every file
of every vault outside `.git`. The manifest lists those files too, with the same size and
SHA-256, and adds what the inventory leaves out: each vault's `.git`, `exograph.toml`,
the mirrors, permissions, links, and what was excluded. `baseline.py` shows why that
matters: without `vaults/org/.git` the inventory finds nothing. The manifest has no line
counts. The inventory uses them to describe a change, and `status --root` describes a
changed log by whether it only grew.

The checker itself is used as it is. Its findings are stored in the manifest, compared at
every later step, and printed with its own recovery instructions.

## What each step may claim

| Claim | Needs |
|---|---|
| Created | The files copied, the root read again and equal to the manifest |
| Archive verified | Every file of the manifest read from the backup with its size and SHA-256, no other name there, git finding each history as the manifest has it, and the provenance check finding what the manifest has |
| Recovery verified | The archive verified, a root built from it in an empty folder and equal to the manifest, an offline `exograph sync` that succeeds, the answers described in the README, and the root still equal to the manifest afterwards |

Only the last one writes a receipt.

## `recoveries.jsonl`

One JSON object on each line, appended after a measured recovery passed. Nothing else
writes this file. A recovery that failed writes no line.

```json
{"format": "exograph-recovery-receipt/0",
 "manifest": "1b057303361fcab352ed65ee6aee39ada1a12d847d680b1dc19caa03e3e73d95",
 "measured": "2026-12-23T08:02:14Z", "kind": "restore", "files": 99,
 "measured_facts": {"exograph": "exograph 0.1.0", "repos": 1, "heads": 1, "unreadable": 0,
                    "identities": 2, "notes": 4, "notes_in_all": 4, "calls": 18, "reads": 7,
                    "compared": 7, "not_served": 1, "lines": 15, "write_ids": 11, "recorded_authors": 11,
                    "evidence_links": 9},
 "compared_with": "2026-12-23T08:02:13Z", "answers_compared": 18,
 "answers": {"person:alice status {}": "<sha256 of the answer>"}}
```

| Field | Holds |
|---|---|
| `manifest` | The id of the manifest that was restored. A receipt counts for that manifest only |
| `measured` | When the recovery was measured |
| `kind` | `rehearsal` for a folder that was removed again, `restore` for one that was kept |
| `measured_facts` | What was counted: the version Exograph reports, mirrors indexed and refs at the manifest's commit, people asked, notes asked about out of how many, reads served and how many of them compared with their file, reads refused to a person who does not read the vault, and what the answers held |
| `answers` | For each call, the SHA-256 of its answer as JSON with sorted keys. An error is kept as its code. Of `status`, only `vault` and the `agent`, `chain`, `principal`, `role`, `vaults` and `write_vaults` of `server` are kept: the rest may differ from day to day |
| `compared_with` | The time of the first measured recovery of this manifest, whose answers this one equalled. `null` on the first |

The calls are `status`, and for each of the newest notes a detailed `read` and the outgoing
evidence `links`, as each `[people]` entry of the config. "Newest" is by the times in
the write logs, then by vault and path, so it depends on the files alone.

A receipt has no name of a machine, a user or a path. The keys of `answers` do hold vault
names and note paths, and the file sits beside a copy of every note: protect it as the
backup. `--receipts FILE` writes it somewhere else, for a backup on a disk that cannot be
written to. That file may not lie inside a root, the
destination or the backup, and a file that holds something else is not added to. The backup's own file is read as well,
so the first measured recovery stays the one all later ones are compared with, and a
line that both files hold counts once.

`status` shows a last verified recovery only from a line of this format that names the
manifest's id and its number of files. Lines of another manifest, or lines that do not
parse, are counted and said to say nothing about this backup.

## Decisions for the owner

None of these is made here. The prototype works without them.

1. **Commands.** Should Exograph have `backup`, `verify` and `restore`, or should this
   stay a script beside it? A command changes the CLI. In the rewrite it would be a new
   crate under `rattle/rust/`, and the original stays frozen.
2. **The format.** If the manifest is to be supported, its name, its version and its
   rules belong in the contract, with a decision note. `exograph-backup-manifest/0` is a
   placeholder.
3. **Where the last verified recovery is shown.** A field in `status` changes a frozen
   answer. The prototype shows it only in its own `status`. The rule it proposes for any
   place: show a time only from a receipt of a measured recovery, name the backup, and
   say what is newer than it. A recovery that failed leaves no receipt, so `status` goes
   on showing the last one that passed. Whether a failed attempt should be shown beside
   it is part of this decision.
4. **Credentials.** The prototype never copies `credentials/` and has no switch for it.
   Losing revocations is safe: a restored root knows no token, so none is accepted. A
   hosted root may still want its credentials back. If so, it should be a separate,
   explicit export, not part of this backup.
5. **A lock.** `backup` detects a writer by reading twice. Taking `<root>/.lock` for the
   length of the copy would stop one, and would be the first time anything but a write
   takes that lock. It would also write to the root, which this prototype never does.
6. **Joining.** A damaged root and its backup may each hold log lines the other lacks.
   Logs are append-only, so one rule is safe: where the backup's log is the beginning of
   the root's, keep the root's, and the other way round. Where neither begins the other,
   a person has to decide, and no tool should pick. Whether Exograph should build such
   a joined root, in a third empty folder, is open. `eval/integrity` says to keep both
   files until then.
7. **One file or a folder.** A folder is easy to verify and to rehearse failures on. A
   single archive file travels better, keeps permissions on any disk, and could be
   encrypted. The manifest already makes permissions independent of the disk: `restore`
   sets them from the manifest. Encryption is not designed here.
8. **Which answers.** The sample is the newest 25 notes for each person. A root with
   many people makes many calls. Asking through one MCP session for each person, and
   asking as agents, would be the product's version of this.
