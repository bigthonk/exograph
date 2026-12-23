# The names a note's file can have

- Date: 2026-12-23
- Decided by: the pull request that fixes the fault below, reported by the integration
  checker; open to review there
- Status: in effect from that merge; contract row 107

## Why

A vault held `n.md` and a file named `m\copy.md`, which is one name on Linux and macOS.
In the rewrite and its native twin, `search` gave a hit in both. `read` and `links`
answered `not_found` for `m\copy.md`, because the lookup refuses a path with a backslash,
while the walk that builds the index took every file whose name ends in `.md`. The caller
got a hit that nothing opens.

Holding the walk against the lookup over a table of names found a second case. A call's
note name lost the white space around it before it was looked for. So ` pair.md`, a file
whose name starts with a space, was found by `search`, and `read` answered `not_found`
for it, or, when the vault also had `pair.md`, answered with that other note and said
nothing.

The contract said that a path is `/`-separated, relative and UTF-8, and nothing of a
backslash or of white space.

## Decision

1. **A vault path has no backslash.** A file or folder with one in its name is not
   indexed or served. The write path and the lookup refused such a path already, in the
   original too. A line cannot cite such a file under `sources/` either, and the title
   of one is free for another note. A backslash separates names on Windows and in tools
   that come from there, so one note path would mean two different files on two machines
   that share a vault through git.
2. **It is counted, not dropped silently** (outside dot-directories, where nothing is a
   note): in `vault.skipped.unreadable` of `status`, and in the report of `exograph
   sync`, with the other notes and folders that the server leaves out. A folder is
   counted once, whatever it holds, as one that cannot be listed is. A file that would
   not be a note under any name is not counted. `status` gives a number for `oversize`
   and `unreadable` and no names, and that stays so. As for a note over the size limit,
   the answer to `read` and `links` says why: `not_found` for a name with a backslash
   says that such files are not served and where they are counted. It says so for every
   such name, whether there is a file or not.
3. **White space is part of a name.** `read` and `links` look for the name as it was
   given, first, and without the white space around it when that finds nothing. A name
   that `search` answered with means that file. A name typed with a space too many still
   finds its note, unless what was typed, white space included, already means one: by
   path, with or without `.md`, or by title, case ignored last, as for any name. "Finds"
   includes a note over the size limit: the answer is then that it is too large, not
   another note.
4. **Every other name stays as it was:** control characters, invisible characters, a
   leading `-` or dot, names that Windows reserves, and long names are found, opened and
   counted as notes. The write path refuses more names than the lookup does, as before:
   what it does not make, it may still read.
5. **One rule in one place.** `exo_vault::path` holds it, and the walk and the lookup
   both ask it, in the rewrite and in its native twin, where it is proved to be the rule
   its specification states. A test writes a table of names and every ASCII character to
   a disk and holds the walk, the rule and the write path against each other.
6. **The first line of the stored index's stamp changes** (`exo_tools vault stamp 2`). An
   index that an earlier build wrote can hold such a note, and its stamp would still
   describe the same files. Until the next sync a session builds the index in memory.
7. **The original does not change** (`2026-12-23-freeze-the-original.md`). Its `search`
   leaves the note with the backslash out without a mark and `status` counts it as a note;
   and it opens `pair.md` for ` pair.md`. The compatibility fixtures record both, marked
   `exo_tools/14` and `exo_tools/15`.

No tool's arguments change and no member is new.

## Not changed

A file or folder whose name is not UTF-8, and a symbolic link, are left out as before and
are counted inside the index only (`docs/ASSUMPTIONS.md`, "Counts the contract has no
field for"). No tool gives a hit in them. Section 0 of the contract says that a path that
is not UTF-8 is counted in `status`; that holds for the files of a repository, and for a
vault it is still open.

## Where to change it

`rattle/rust/crates/exo_vault/src/path.rs` and `rattle/rt/crates/exo_vault/src/path.rt`
hold the rule. The walk is `walk_from` in `exo_write`'s `fsio`, and the lookup is
`names.rs` of `exo_notes` and `names.rt` of `exo_notes_gate`.
