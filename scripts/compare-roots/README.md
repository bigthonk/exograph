# Do two roots hold the same decision and sources?

Two people each have an Exograph root. Before they exchange anything, they want to know
which decisions and sources both already have, which were corrected differently, and which
only look alike. Each of them takes a snapshot of their own root, and one command compares
the two files on one machine. It is read-only: no root is changed, no record is merged and
nothing is sent.

Try it on two invented roots, `office` and `van`. The van's root began as a copy of the
office's, and then each went its own way. It needs Python 3.9 or later and nothing else:

```sh
cd scripts/compare-roots
python3 compare.py example/office.json example/van.json --map example/map.json
```

```
left   office, read as person:mira
right  van, read as person:jonas
Two separate roots. This compares records and merges none.

team/depot = team/depot
  lines
    shared     projects/cold-store.md:9 ^c23575fa3a3a  =  projects/cold-store.md:9 ^c23575fa3a3a
               one write, held by both roots
               both cite the same evidence
    divergent  projects/cold-store.md:8 ^785338297b38  =  projects/cold-store.md:8 ^785338297b38
               one write, held by both roots
               only the left snapshot shows it replaced by projects/cold-store.md:10 ^9a3a981f1705
               only the right snapshot shows it replaced by projects/cold-store.md:10 ^c2c234ba3bde
               both cite the same evidence
    lookalike  projects/cold-store.md:11 ^f9c9f47807a8  =  projects/cold-store.md:11 ^581da25e1650
               each root recorded it in a write of its own
               the dates differ
               both cite the same evidence
    unresolved projects/routes.md:8 ^cd7621f35402  =  projects/winter-routes.md:8 ^cd7621f35402
               the right root has no write record for it
               both cite the same evidence
  notes
    divergent  projects/cold-store.md  =  projects/cold-store.md
               one write, held by both roots
               same path, other bytes, 2 lines in both, 3 only left, 2 only right
    lookalike  projects/radio.md  =  projects/radio.md
               each root recorded it in a write of its own
               same path, other bytes, 0 lines in both, 1 only left, 1 only right
    unresolved projects/routes.md  =  projects/winter-routes.md
               the right root has no write record for it
               other path, same bytes, 1 lines in both, 0 only left, 0 only right
  documents
    shared     sources/survey.md  =  sources/survey.md
               the same bytes
    shared     sources/kickoff.md  =  sources/kickoff.md
               the same bytes
  only in the left snapshot: 3 lines, 0 notes
  only in the right snapshot: 2 lines, 0 notes

team/night = team/night
  not compared, see what is missing below

What is only in one snapshot was not seen in the other. That does not say it was deleted, or that it never existed there.
INCOMPLETE:
  right  team/night is not open to this reader, or there is no such vault
lines      1 shared, 1 divergent, 1 lookalike, 1 unresolved
notes      0 shared, 1 divergent, 1 lookalike, 1 unresolved
documents  2 shared, 0 divergent, 0 lookalike, 0 unresolved
```

## On your own roots

**1. Each reader takes a snapshot of their own root**, as themselves. It needs the
[`exograph` binary](../../docs/GUIDE.md#install) and a checkout of this repository.

```sh
python3 scripts/compare-roots/snapshot.py --root ~/exograph --as person:mira \
  --name office --vault team/depot --under projects --out office.json
```

`--as` and `--for` are those of [`exograph call`](../../docs/CONTRACT.md#74-credentials-and-transports).
`--name` is what you call this root: Exograph gives roots no id, so the snapshot cannot know
one. `--under` keeps one folder or note of each vault, with the documents its lines cite. A
later line elsewhere in the vault is then counted and not named, and the line it is about
cannot be compared for certain. Leave `--under` out for the whole vault.

**2. Say what answers to what**, in a map you write by hand. Nothing is paired because its
name is the same, vault ids included.

```json
{
  "format": "exograph-root-map/1",
  "left": "office",
  "right": "van",
  "vaults": [{"left": "team/depot", "right": "team/depot"}],
  "notes": [{"left": {"vault": "team/depot", "note": "projects/routes.md"},
             "right": {"vault": "team/depot", "note": "projects/winter-routes.md"}}]
}
```

Start with `"notes": []`. A vault or note is paired once. Add a pair only when you know that
the two are one note, for example because one of you renamed it.

**3. Compare.** `--json` prints the report as data, and `--one-sided` also lists the lines
and notes that only one snapshot holds. Without it they are only counted.

```sh
python3 scripts/compare-roots/compare.py office.json van.json --map map.json
```

| Exit code | Meaning |
|---|---|
| 0 | Compared, with no known gap. The classes do not change the code |
| 1 | Compared, and something could not be seen. `INCOMPLETE` lists what |
| 2 | Not compared: a file or an argument is wrong |

`snapshot.py` ends with 0, or with 2 when it wrote nothing.

## What the classes mean

| Class | A line | A note | A cited document |
|---|---|---|---|
| `shared` | One record, with the same later lines and the same sources in both | One note, the same bytes | The same bytes, whatever the path |
| `divergent` | One record that was replaced, disputed or endorsed differently, or whose sources now differ | One note, other bytes | |
| `lookalike` | The same words, each recorded by a write of its own | The same path, bytes or a line in common, each written separately | |
| `unresolved` | The files cannot tell | The files cannot tell | The same path, other bytes |

Two lines are **one record** when their bytes are equal and either

- both roots name the same write for them. A write's id starts with 12 random hex digits,
  so an equal id means a common origin. It does not say who copied from whom; or
- your map pairs their notes, each note holds the line once, and at most one of the two still
  has a write id. A map cannot make one record of two writes, or one note of two in which
  every line has another write. It is taken at its word otherwise: a line typed to the byte in
  both notes, same author and day included, counts as one once a rename has cost it its id.
  A line that was matched by its write id stays with that match.

A line that is part of no such record has a row with every line of the other root that says
the same, also with one that is part of a record: `lookalike` when both have a write id and
the ids differ, `unresolved` otherwise. A further line in either root takes none of these
rows away. Two lines that each belong to a record have no row together, unless they are that
record. Paths, line numbers, author ids and the 12-digit line ids are never enough. Lines are
compared by their whole SHA-256.

The rest follows from that:

- **A renamed note is unresolved until you map it.** Exograph finds a line's write by the
  note's path, so a rename by hand loses it. Notes written by hand never had one.
- **`lookalike` means two records, not two witnesses.** One person may have retyped what the
  other wrote. Look at the evidence line: when both cite the same document, they agree on
  one source and are not two.
- **The same correction made twice is two corrections.** If each root replaced a line in a
  write of its own, the line is divergent, even when both wrote the same words. When a write
  id is missing, equal corrections are counted: two here and one there is a difference, though
  not which of the two is the extra one. That doubt is about those equal corrections only. A
  correction that only one root has is still named as only there. The row then says that
  some later lines are the same on both sides. It says that of the later lines as a whole only
  when it lists none of them as differing.
- **A row speaks of one line and the lines that point at it.** When both roots replaced a line
  with the same correction and only one root has corrected that since, the first line is
  `shared` and the correction is `divergent`. Follow the replacements to the last one.
- **The same words** means equal text and category, with stamp, tag, dates and sources set
  aside. A different tag or date is named. A paraphrase is not found. One row can hold lines
  that are equal to the byte beside lines that differ in such marks. Equal line ids show
  which are equal.
- **Code is compared as cited**: repository, path and commit. It is not opened.

## What it cannot see

A reader is never told that a closed vault exists, so a snapshot can only say what was open
to it. The report keeps these apart:

- **Not seen** is all it says of what one snapshot has and the other lacks. That is no proof
  of a deletion. The note may be under a folder that `--under` left out, or in a vault that
  was not asked for.
- **Not open** is a vault in the map that the reader could not open. The server answers the
  same when there is no such vault. It is not compared, and nothing in it is counted.
- **Skipped** files, which the server could not read, may hold the correction that one side
  seems to lack. A difference that rests only on what such a snapshot lacks is `unresolved`.
  With skipped files, `shared` holds for what was read.
- **Later lines that are not shown** are outside `--under`, or name the line by its id and do
  not resolve. The line they are about is `unresolved`, unless another difference is certain.
- **A pointer that does not resolve**, such as a correction of a line that was edited by hand
  since, makes its line `unresolved`, also when it resolves in neither root. So does a
  correction, objection or endorsement that names no line. The line it was meant for may still
  be there, and is not marked.
- **A citation that does not open** makes its line `unresolved`, also when it opens to neither
  reader: the record is the same, and its evidence is not known to be.

All but the first are listed under `INCOMPLETE`, with exit code 1. So are a vault that only the
map or only a snapshot has, and a mapped note that its snapshot lacks. A line that was merely
not seen on the other side is an ordinary result, with exit code 0.

It says nothing about which side is right or which line holds today. When two sources of a
vault share a title, the server opens one of them and does not say so, and that one is
compared. Only observation lines and what they cite are compared, not a note's other text,
beyond whether its bytes are equal.

## Who may see the files

- **A snapshot holds no note text**, but it does hold paths, categories, dates, code
  locations, write ids and digests of everything it kept. A digest lets its holder test a
  guess at a line. Give it only to someone who may read those notes, and use `--under` to
  keep it small. It is written for its owner only (0600), never over another file.
- **A report shows both readers' locations.** Show it only to people who may see both. It
  cites every line, note and document that it gives a class, and every later line that makes
  a difference. So a note can be named for one line in it that looks like one of the other
  side. What has no counterpart is only counted, unless you ask with `--one-sided`. The text
  form has no checksums. `--json` gives those of the notes and documents it names, since
  they are part of a citation. Neither has write ids, or more of a line's digest than the 12
  digits of its line id. Those let its holder test a guess too.
- **Neither is signed.** A snapshot is as good as the person who made it.
- `--as` proves nothing on a local root: whoever runs it can read the files anyway. Hosted
  roots are not supported.

`snapshot.py` only runs `exograph call` with `status`, `search`, `read` and `links`. That
starts no server, fetches no repository and leaves the root as it was, its index and
modification times included. The root must use config schema 2:
[schema 1 was withdrawn](../../docs/decisions/2026-12-11-schema-1-withdrawn.md).

Let nobody write to the root meanwhile. Every call is a process of its own, so a snapshot of a
root that changes can mix two states. `snapshot.py` reads everything twice and writes nothing
when the readings differ. That catches an edit that stays, not one that is undone in time.

## Tests

```sh
python3 scripts/compare-roots/compare_roots_test.py
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 scripts/compare-roots/compare_roots_test.py
```

The first runs offline on the example and on 4000 random histories of a copied root. For each
history it works out, apart from the script, which pairs of lines with the same words must
have a row and of which class, and holds the report to exactly those rows: none missing and
none more. Two lines that each belong to a record of both roots need no row together. The last
also asks real roots in temporary folders, made by [example_roots.py](example_roots.py) or
written by the binary. CI runs neither. The evaluation question is [eval/compare-roots.md](../../eval/compare-roots.md).
