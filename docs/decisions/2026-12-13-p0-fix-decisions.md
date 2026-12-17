# Four decisions that let the P0 pre-release fixes go ahead

- Date: 2026-12-13
- Decided by: the owner, choosing from options put to him after the P0 audit
  (`docs/audits/2026-12-p0-findings.md`, "Decisions only the owner can make")
- Status: in effect

## Decision

The owner chose the audit's "before the first release" fixes as the next work, and
took these four decisions so those fixes could go ahead:

1. **A local process that changes files under the root while the server runs is
   outside the threat model of the first release.** The check-then-open races W-1 and
   R-2 are not fixed now; their reproducers stay ignored. Fixes still refuse what vault
   content can reach: a link or a non-regular file where a note, an author record or a
   vault directory should be. `SECURITY.md` lists this under known limits. The
   structural path module (audit H-10, option 0.2 A) is scheduled after the release.
2. **The project may depend on `subtle`** for comparing token digests (audit H-15).
   Its licence, BSD-3-Clause, is added to the `deny.toml` allow-list and recorded in
   `docs/DEPENDENCIES.md`.
3. **The release profile sets `overflow-checks = true`.** An arithmetic wrap becomes a
   panic, which the server catches per tool call and answers `internal`, instead of a
   silently wrong number.
4. **Git subprocesses run with a cleared environment** and an explicit allow-list of
   variables that operators need for fetch credentials, proxies and certificates. The
   list lives in one constant in `src/git/` and is described in `docs/ASSUMPTIONS.md`.

## Contract changes made by the fixes

The contract is frozen, so these edits made by the fixes are recorded here. The owner
chose the audit's pre-release fixes; these edits are what keeps the contract true after
them.

- **3.3 and 4.1 (audit H-22).** `note_append` refuses a note path with a file or
  directory name that starts with `-`, with code `refused`. Such a name invites a later
  `rm *` or `git add *` in the vault to read it as an option.
- **5.2 and decisions row 73 (audit D-4).** The rule that picks which of several log
  entries with the same `note` and `before` was a write now follows the checksum chain.
  An entry whose `after` the note was later found in rules out the others. Before, the
  last entry in log order won, so a write that failed after logging could take the
  credit from one that landed.
- **7.7 and decisions row 77 (audit D-9).** The hosted commit leaves out the server's
  own temporary files (`.<name>.<session or author>-<16 hex>.tmp`), so a killed
  writer's leftover never enters a vault's history.

Smaller behaviour changes that the contract already allowed are recorded in
`docs/ASSUMPTIONS.md`, each under a "Changed 2026-12-13" line.

## Behaviour changes accepted

The fixes change some behaviour the contract left open: git's environment, refused
roots and mirrors, author-record links, vault repair, `status` during an upgrade,
fetch failures, and non-UTF-8 arguments. They are listed in
`docs/audits/2026-12-p0-fixes.md`. The owner was shown that list on 2026-12-13 and
answered "that all seems fine".

## Still open

Not decided by this note: publishing a fresh history (audit 0.1), R-4 (what a refused
credential exchange says), W-4 (read lines in other vaults' logs), U-3 (the read set in
each log line), adding cap-std or rustix, and which address the published commits carry.
The hosted-mode items G-1, W-2 and D-5 are scheduled for before hosted mode leaves
preview, not for the first release.
