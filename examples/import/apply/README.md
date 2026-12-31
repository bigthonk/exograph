# Copy a Markdown collection into a vault

A prototype for one question: can this feel useful with my own material today? It takes
the plan of `examples/import/plan`, says what a copy would do, and copies when you ask.
It is an example, not an `exograph` command.

```sh
cargo build --locked --manifest-path examples/import/Cargo.toml --examples

# 1. Plan: which files, and where they would go. `notebook` is a name you choose.
examples/import/plan ~/notebook ~/exograph/vaults/person/alex notebook > plan.json

# 2. Preview: a report, and nothing written.
examples/import/target/debug/examples/import-apply plan.json ~/notebook ~/exograph/vaults/person/alex

# 3. Copy.
examples/import/target/debug/examples/import-apply plan.json ~/notebook ~/exograph/vaults/person/alex --copy
```

Then ask your assistant, in a new session, about something your notes say. Whoever can
read the vault can read the copies, so choose the vault with that in mind.

## What it does

- **It copies; it never syncs.** Notes land in `sources/<name>/`, byte for byte, where
  Exograph treats them as immutable. The originals are only read. Nothing flows back,
  and a later edit of an original does not reach the vault.
- **It replaces nothing.** A file with other content at the place is refused,
  and so is a name that differs from a neighbour's only in letter case, or in how Unicode
  spells the same letter.
- **It takes only a copy for a copy.** A note already in the vault that has a second name
  on the disk (a hard link) is refused: it may be the original itself, and an edit under
  the other name would change it. The one second name it allows is a
  `.import-<random>.tmp` beside the note, which a killed run leaves; it knows that one by
  the form of the name.
- **It writes nothing to the originals.** On Linux a mount can give a directory a second
  path. The import stops when the collection, or something mounted in it, is the vault, is
  in it, or holds it, and when that cannot be told. It also puts nothing on another mount
  than the vault itself, and takes nothing there for a copy, so `sources/` cannot be a
  disk of its own.
- **It copies what was planned.** A file is compared with its checksum in the plan
  before it is accepted, and again when it is copied. A file that changed or went away since
  is refused. A file added since is not in the plan and not in the report: plan again.
- **One refusal stops the whole copy.** Every file is checked before the first is
  written. With `--skip-refused` the other files are copied and the report lists the
  refused ones.
- **Running it again is safe.** Files already there with the same content are left alone,
  so a second run changes nothing, and a run that was stopped is finished by the same
  command. There are never duplicates. A run that was killed can leave one file named
  `.import-<random>.tmp`. Exograph does not read it, and you can delete it; the program
  does not, because nothing proves whose it is.
- **It looks again before it finishes.** An original that changes during the copy, or a
  file that appears in its way, stops it. The notes copied before that are whole and stay.
  Plan again if a file changed, and run the command again to go on.
- **It keeps a manifest of each import**, `sources/<name>/import-<checksum>.json`: every
  note with its size and checksum, and no time or path of your machine. The name is the
  checksum of the content, so the same import has the same manifest, an edited one is
  noticed and stops the import, and none is ever rewritten. A note that a manifest lists
  is refused when the plan has another version of it, even if the copy was deleted.
- **It does not commit.** The copies are new files in the vault's git repository.

To bring in a new version of a note you already imported, plan under another name, such
as `notebook-2027-01`. Both versions are then in the vault.

The exit status is 0 when every file was acceptable, 1 when some were refused, and 2 when
the input could not be used or a copy stopped part way.

## What the report covers

Refused files; files the plan left out, by reason; links that lead to no note; notes that
share a title; and what only Obsidian does. All of a note's text is kept. What changes is
what the text does:

| In Obsidian | In Exograph |
|---|---|
| `[[note]]`, `[text](note.md)` | Searchable text. Links inside sources are not in the graph of links; the report lists the targets no note answers to |
| `[[folder/note]]` | The note's path now starts with `sources/<name>/`; the report gives it |
| `![[note]]`, `![[picture.png]]` | Not shown in place. Pictures and other attachments are not copied |
| `[[note#heading]]`, `[[note#^block]]` | Only the note is found |
| `aliases:` | A note is not found by its aliases |
| `%%comment%%` | **Not hidden**: search finds it, and so does whoever can read the vault |
| Dataview, Tasks, Bases and search blocks, Templater | Not run. Their results are not in the note, so they are not in the copy |
| `key:: value`, callouts | Plain text |
| `.canvas`, `.base`, `.obsidian/` | Not copied |

This is the preview of the fixture that `examples/import/fixture.py` makes, shortened:

```text
PREVIEW: nothing was written.
Place in the vault: sources/notes/
     3 to copy
     1 already there with the same content
     2 refused
     5 left out by the plan

== Refused ==
No note in the vault is ever replaced.
  - new.md: the vault already has a file there with other content, and sources never change; to keep both, plan under another name
  - route.md: its name differs only in letter case or Unicode form from another (sources/notes/route.md conflicts with sources/notes/Route.md); rename one of them and plan again

== Left out ==
Exograph would not read these, so they are not copied.
Directories whose name starts with a dot, with all that is in them (1):
  - .cache
...

== Links that need care ==
The text is copied as it is. These links lead to no note, or not where they did.
The file is not copied (1):
  - field/東京.md:5 map.png -> map.png

== Next ==
Settle the refused files and plan again, or add --skip-refused to copy the others.
```

The report names files, line numbers and link targets, and leaves out the rest of a note's
text. It scans line by line and is not a Markdown parser: a link over two lines is missed,
and text written like a link is taken for one.

## Limits

Linux and macOS, on a file system with hard links. The vault must exist, and neither
directory may be named through a symbolic link. A file system that shows files of
another as its own, such as a network share, bindfs or an overlay, cannot be told from a
separate one, so do not use one that shows the vault as the collection, or the reverse.

## Tests

```sh
cargo build --locked --manifest-path examples/import/Cargo.toml --examples
cargo build --locked --manifest-path Cargo.toml -p exograph
cargo test --locked --manifest-path examples/import/Cargo.toml
python3 eval/import_apply.py
```

They use invented notes in temporary directories. `eval/import_apply.py` asks the question
the example answers: a new MCP session is asked when a sluice was repaired, finds nothing
before the import, and finds the paragraph after it.
