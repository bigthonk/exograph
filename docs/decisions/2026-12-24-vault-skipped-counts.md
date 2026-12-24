# Counting the entries a vault walk skips

- Date: 2026-12-24
- Status: in effect from merge, contract sections 0 and 3.2 and row 107

Section 0 says a path that is not UTF-8 is skipped and counted in `status`.
The [decision on note names](2026-12-23-names-a-note-can-have.md) left this
open for vaults. On both rewrites a non-UTF-8 name or a link whose
name did not start with a dot added one to a separate count in the vault
index. That count never reached the caller.

## Decision

- Add that count to `vault.skipped.unreadable` in `status`, for each vault the
  caller reads. Give no names or targets. The local `sync` report totals the
  same counts over all vaults it indexed. An entry in the parent directory
  of a vault is outside this count.
- As for a backslash, count a non-UTF-8 name on a regular `.md` file or a
  directory once. The suffix and the leading dot of a directory can be
  checked as bytes. Skip dot-directories and their contents without a count.
  A leading dot on a file is ordinary. Other regular files and special files
  such as sockets are outside the set of notes.
- Count each symbolic link the walk encounters once, including a dangling
  link. A link of any name could stand for a directory. Never consult its
  target to decide whether to count it.
- Keep the two numbers separate in the index. Version 3 of the vault stamp
  distinguishes links, directories (even empty ones) and raw names. A
  version 2 index can have different counts because the old walk skipped
  dot-prefixed links with UTF-8 names silently and counted every non-UTF-8 name before it
  checked for a dot-directory or a note suffix.
- The [frozen original](2026-12-23-freeze-the-original.md) keeps its old
  behaviour. No tool gains a field or an argument.
