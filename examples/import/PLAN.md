# Preview a Markdown collection

From a checkout, build the example once, then give it a collection directory, a
vault directory and a name for the collection in that vault.

```sh
cargo build --locked --manifest-path examples/import/Cargo.toml --examples
examples/import/plan notes myroot/vaults/person/alex research
```

For example, `notes/trips/log.md` maps to `sources/research/trips/log.md` in the
vault. Use two existing, separate directories without symbolic links in their
paths. An empty directory works for a new vault. The name must be one visible
directory name of at most 255 UTF-8 bytes. The planner reads files directly.
It creates no files, takes no lock and runs no sync. Use stable trees while it
runs. Check the inputs again before copying anything.

## Reading the JSON

[Sample plan](sample.json) shows version 1. Each entry in `files` is a note
the loader would index on a clean copy. It gives the relative source and
destination paths, byte size, SHA-256 of the original bytes and one status.

| Status | Meaning |
| --- | --- |
| `copy` | No conflicting entry found. |
| `identical` | The destination already has these bytes. |
| `changed` | The destination has different bytes. |
| `case_collision` | Two spellings conflict in the proposed paths or the vault, possibly at a parent directory. |
| `blocked` | An incompatible or unreadable entry, such as a symlink, is in the way. |

A case collision takes precedence. On a blocked or colliding path with a known
exact destination, `existing` reports `changed`, `identical` or `blocked`.
The reason gives the first spelling conflict and any obstruction encountered.
The planner checks Unicode decomposition, case variants and whether a missing
spelling resolves on disk. It cannot test write permissions or predict every
filesystem rule.

`ignored` lists exclusions with reasons. Only regular files ending in exactly
`.md` and at most 8 MiB count. A dot file can qualify. Hidden directories and
symlinks are reported once without descending into them. An `unreadable_entry`
marks a partial directory listing by its parent path (`.` for the root). An
incomplete vault listing blocks candidates below it. If either supplied root
cannot be listed at all, planning fails instead of reporting an empty tree.
A non-UTF-8 name has a lossy display path and the exact relative bytes in
`source_hex`. Non-UTF-8
*contents* are searchable with replacement characters, as in the vault.

`ambiguous_titles` conservatively groups paths with equal lowercased titles, including
existing notes and all candidates, even ones with conflicts. The loader takes
the frontmatter title, first heading or filename stem. A lookup tries paths
and exact titles before falling back to a case-insensitive title. Even `A`
and `a` are grouped, though each exact spelling resolves uniquely. Use a full
path to disambiguate. These warnings do not prevent indexing.

Only paths and metadata appear in the plan. Treat it as private because names
and hashes can identify notes. A successful exit means the inventory ran,
including when it found conflicts. On error, discard the output.

## Reproduce the sample and check it against the loader

Use a new directory for the synthetic fixture. The evaluation uses Python 3 and
the server's public sync, search and read commands.

```sh
cargo build --locked --manifest-path Cargo.toml -p exograph
cargo build --locked --manifest-path examples/import/Cargo.toml --examples
cargo test --locked --manifest-path examples/import/Cargo.toml --example import
python3 examples/import/fixture.py target/collection-example
examples/import/plan target/collection-example/collection target/collection-example/vault notes
python3 eval/import_plan.py
```

The evaluation snapshots both trees, compares the JSON to the sample, then
checks a separate, unfiltered copy against the paths and checksums indexed by
`exograph sync --no-fetch`. It checks a paragraph hit and repeats the checks
after deleting the disposable index.
