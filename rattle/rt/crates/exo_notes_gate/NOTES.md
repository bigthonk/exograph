# exo_notes gate (native): `exo_notes_gate_rt`

The index codec and the visibility gate of `rattle/rust/crates/exo_notes`, written again
in plain Rattle with contracts, AnTT specs and proofs (issue #10). Bazel target and crate
name `exo_notes_gate_rt` (`//rt/crates/exo_notes_gate:exo_notes_gate_rt`). It depends on
`exo_access_rt` for `Reach` and `VaultId`. Its tests link the Rust twins
`//rust/crates/exo_notes`, `exo_write` and `exo_access`, and compare answers with them.

| Module | Holds | Contracts |
|---|---|---|
| `fnv.rt` | `fnv1a`, the checksum of the file | `result ≡ specs.fnv bytes` |
| `rows.rt` | the nine row types, `Parts` (the string table and every table of rows) | `Parts` keeps every table under `2^32` rows |
| `strings.rt` | `Strings`, the string table: one UTF-8 text and where each string ends | `Strings` carries `str_ok text ends`; `from_parts`, `get`, `bytes_lt`, `bytes_eq` have functional contracts |
| `codec.rt` | `encode_parts`, `decode_parts`, `round_trip`, the readers and writers of every row | each is tied to its twin in `specs/Lib.antt` |
| `gate.rt` | `decide`, `Gate` and its views `VVault`, `VNote`, `VWrite`, `NoteLoc` | every method that returns rows, strings or places |
| `tests.rt` | differential tests (Rust dialect) | proved safe and run by `rattle_test` |

## What is proved

`bazel build //rt/crates/exo_notes_gate:exo_notes_gate_rt` proves every function free of
undefined behaviour, and the contracts below. No `proved = False`, no `unproved` module,
no axiom.

1. **The decision** (`decide(reach, v)`). `decide(reach, vault)` is
   `specs.admits reach.read vault`: true exactly when some vault id in the reach's read
   list spells `vault` (`org`, or `<kind>/<name>`; spec `vault_text`). The read list is
   `exo_access_rt`'s, whose contract is the twin of contract 7.3 (that crate's NOTES).
   `VaultId::name` got a contract for this (`None` only for `org`, and otherwise the
   name): `id_text`, and so `decide`, cannot be proved without it, and no other
   accessor of `VaultId` gives the name with a contract. It is this PR's only change
   to `exo_access_rt`.
2. **Decide on every view.** `Gate::new(parts, reach)` keeps the reach's read list and
   the parts (`result.read ≡ reach.read`, `result.parts ≡ parts`); `Gate::refused(parts)`,
   the gate of a refused chain, has an empty read list. `Gate` carries the
   ghost field `seen ≡ specs.opens read parts`: the decision kept for each vault of the
   index is `admits read` of that vault's id string. Each method that lets anything out
   says what it returns, and that it belongs to a vault the reach reads:
   - `vaults`, `vault`, `vault_of`: every `VVault` returned is `Visible` (its row
     exists, and `admits read` of its id string is true);
   - `notes`, `note_at`: every `VNote` is a note of the vault asked about (`NoteOf`),
     which is `Visible`; `target`, `incoming`: every `VNote` is `NoteSeen` (its row
     exists and its vault is `Visible`);
   - `obs`, `rels`, `links`, `obs_at`, `incoming`, `authors`, `author`, `reads`: every
     row returned is a row of its table in the index (`In`), and belongs to the
     `NoteSeen` note (`note ≡ note.id`; `incoming`'s point at the note and sit in a
     `NoteSeen` note), the `Visible` vault (`authors`, and `author`'s vault is the
     note's), or the `WriteSeen` write (`reads`);
   - `write`, `write_at`: every `VWrite` is `WriteSeen`; `is_oversize` is true only for
     a `Visible` vault;
   - `vault_name`, `path`, `title`, `write_id`: the empty string, or exactly the string of
     that column of the row (`string parts r.name`, `r.path`, `r.title`, `r.id`), whose
     vault is `Visible`;
   - `loc`, `line_loc`: the note is `NoteSeen`, and the place is that note's: its vault
     text is the string of its vault's row (and admitted), its path the string of its
     path, its checksum `sha256:` and the hex of its row's checksum (`sum_text`);
   - `served`: the place comes from a row of the index's read-sets (`In`) of a
     `WriteSeen` write, its vault text is admitted, and its vault, path and checksum are
     the strings of that row's columns (the checksum is empty when the row has no pin,
     whose string is then empty too).

   The shared string table cannot be read by id from outside: a string leaves only as a
   column of a row of a visible vault, or of a read-set row of a visible write that names
   a note of an admitted vault. Views made for one gate give nothing more through another,
   because every method checks the decision again.
3. **The index codec round trip.** `encode_parts(p)` is `specs.file p`, byte for byte
   (header, both checksums, body). `decode_parts(bytes)` is `specs.decode bytes`, both
   on success (the parts' `shape`: the string table's text and ends, and every row list)
   and on every refusal (the same `DecodeError`). The lemma `round-trip`
   (`proofs/Trip.antt`) proves `decode (file p) ≡ Ok (shape p)` for parts whose numbers
   fit their widths (`Fits`), whose tables fit the header (`Sizes`) and whose string
   table is well formed (`str_ok`). `round_trip(p)` encodes and decodes, and its
   contract is the theorem with no hypothesis left: decoding never fails, and gives
   back the same string table and rows. `Fits` comes from the types of the fields,
   `Sizes` from the invariant of `Parts` and `Strings`, and `str_ok` from the invariant
   of `Strings`.
4. **The string table.** `Strings::from_parts(text, ends)` returns `Some` with exactly
   these parts when `specs.str_ok text ends` holds, and `None` exactly when it does not:
   the text is UTF-8 (`is_utf8`, which the library proves equal to `IsUtf8`), every end
   is at a character boundary and not before the one before it, the strings are strictly
   ascending, the last end is the end of the text, and both fit 32-bit counts. Every
   `Strings` value carries `str_ok`. `Strings::get(id)` is `specs.str_at`; `opt(id)` is
   `Some` of it, or `None` only where it is empty.

Write ⊆ read, and "a reach never grows along a delegation chain", are proved in
`exo_access_rt` (its NOTES, points 2 and 3); this crate uses only the read list.

Planted bugs were refused: `notes` without its visibility check, `author` without its
same-vault check, `vaults` testing only the bounds, `path` returning the title, and
`served` not checking the write's vault each left goals.

## How the proof is built

- Every reader is a function from what is left of the bytes to a value and what is left
  after (`Read A`, `then`, `word`, `byte`, `flag`, `sum32`, `many`). Each reader in code
  has three clauses: `same` (the bytes do not change), `ok` (the twin gives the value and
  the new position) and `err` (the twin gives the same error). That form proved almost
  by itself. `decode_parts` is split into `get_header`, `get_strings` and `get_parts`,
  so that no goal follows more than about a dozen reads.
- `word`, `le4`, `le8` and `sum32` are `unfoldable`, not `abbrev`: a tactic sees inside
  them only when told to. Unfolded, `grind` splits a 32-byte checksum, or a
  little-endian word, byte by byte and gives up. The bridging lemmas `le4-bytes`,
  `le8-bytes`, `sum32-chunk` and `word-short` are in the default tactic.
- The round trip is proved in the specs alone: per row (`<row>-flat`, `<row>-rt`), per list
  (`many-rt`, `each-length`), for the header, the string table and the whole file. The
  row lemmas are generated from the field tables, as are the row readers and writers.
- `++` is left-associative in AnTT, so the row lemmas state their bytes nested to the
  right, and `append_assoc` brings each encoder to that form.
- `joined_again` (`of_little_endian (little_endian n v) ≡ v`) is copied from std's
  `Addresses` proofs, where it is private.
- Hand answers in `proofs/Lib.antt`: the `u32`, `u64`, `checksum` and `chunk` readers'
  `ok` clauses (from `take`'s contract), the `Parts` invariant at the end of
  `get_parts`, both clauses of `round_trip`, `admit_at`, and `served`'s return.
- The gate's loops are index loops (`while i < len`), not `for` over a slice, so that
  each row they return is known to be at an index of its table (`In`). Everything else is the
  default tactic and the loop invariants in `proofs/Invariants.antt`.

## Open goals and what is not claimed

No goal is open. What the contracts leave unsaid:

- **`Index::seal` is not ported.** The twin's `decode` ends with every rule of
  `Index::seal` (rows sorted, cross-row pointers in range and of the same vault), which
  this crate does not check. `decode_parts` is the twin's decoder up to that point and
  refuses exactly what it refuses; `BadRows` does not exist here. The gate does not rely
  on those rules: every pointer from one row to another that it follows is checked for
  range and for the same vault, `served` reads strings only of read-set rows of writes
  it shows, and the contracts above hold for any parts.
- **What a view shows of its own vault is not claimed complete.** The contracts say that
  nothing of an unread vault leaks. They do not say that `notes` lists every note of the
  vault, or that `obs` gives every line. The differential tests compare that with the
  twin.
- **Not ported from the twin's gate:** the snapshot (`bind`, note bytes, the word index
  and `word_candidates`), `repo_ids`, `links_into`, `code_reads`, `served_to`, `counts`
  and `author_by_id`. They use the index's sorted lookups (`links_into`,
  `reads_with_target`, `obs_of_write`) that this crate does not build. Ported, each
  would follow the pattern of `incoming`.
- **`lower_bound` and `find`** have no functional contract; they are differential-tested.
- **Order.** The views give rows in storage order. That is the twin's order for a
  sealed index; no contract says so.

## Differences from the Rust twin

- Strings are bytes (`&[u8]`), not `&str`: the gate compares them with vault ids byte
  for byte. Only the codec needs them to be UTF-8.
- Views are values (`VVault { v }`, `VNote { id }`, `VWrite { w }`) passed to the gate's
  methods, not borrows that carry the gate. Every method checks the decision again.
- `served` gives a place only for a row of the index's read-sets, of a write whose vault
  the caller reads. The twin serves any row it is handed. `ReadRow` has public fields,
  so a made-up row could name any string by id. The tests check that on every row of
  the index this gate serves what the twin serves, for the writes it shows.
- The gate's views are scans of the tables, not the twin's sorted lookups
  (`notes_of_vault`, `rels_to`, `write_at`, `oversize_of_vault`). They give the same rows
  in the same order on a sealed index; the tests compare them.
- `decode_parts` returns `Parts`, not a sealed `Index`.
- The magic is read as one little-endian word (`MAGIC_WORD`). The file's length is
  summed without `checked_*`: on the 64-bit target the sum cannot overflow, and the
  proof shows it.
- `Strings::from_parts` checks the last end after the loop, not before it. It accepts
  and refuses the same tables.

## Differential tests

`src/tests.rt` builds an index with the Rust twin (`exo_write` writes the reference's
fixture vaults, and one sparse note over the size limit; `exo_notes` loads, seals and
encodes them) and checks:

- the twin's file decodes to its parts, every column of every row of the nine tables
  equal to the twin's, and encodes back byte for byte, also through `round_trip`; every
  string (`get` and `opt`), `find` and `lower_bound` agree with the twin's table;
- damaged files are refused with the twin's error: every truncation, one byte longer,
  every header byte flipped, body bytes flipped three ways, and pseudo-random junk alone
  and after the file's magic and version. Each (of at least a header's length) is also
  resealed, so that the checksums
  pass and the counts, string table and flags are what is checked. Where the twin
  refuses only by a rule of `Index::seal` (`BadRows`), this crate accepts, and the parts
  it decodes encode back to the same bytes;
- fixed string tables, good and bad (an end inside a character, ends that go back, a
  repeat, out of order, not UTF-8), are accepted or refused by `from_parts`, and `get`,
  `opt`, `find` and `lower_bound` answer as expected. This is a port of the twin's own
  `strings.rs` tests; it does not call the twin;
- `decide` agrees with the twin's for 11 chains (two of them refused) and 14 names;
- for each chain, both gates show the same vaults (`vault` by name too), notes,
  `note_at` (present and missing paths), paths, titles, places (`line_loc` with and
  without a line id), every column of every line, relation, link, author row (`author`,
  a vault's `authors`) and read-set row, writes (`write`, `write_at` for present and
  missing ids), `served` places, targets (by vault and path), `incoming` (the pointing
  note by vault and path, and every column of the relation), `obs_at` (every column, for
  every line of the note and past them), and `is_oversize` (true for the oversize note);
- each line's author and write, and each relation's target, moved to every row of the
  index (rows of other vaults among them), one past the end, and "none": both gates
  follow the same pointers, so the range and same-vault checks are tested on rows a
  sealed index never holds;
- views made for every place of the index, handed to each chain's gate, give nothing
  unless the twin's decision shows the vault: names, notes, paths, places, lines,
  relations, links, authors, writes, read-sets, lookups by path and by write id;
- a made-up read-set row, naming any string and any vault, is not served;
- a refused chain sees nothing (`Gate::refused`; the twin gets `Reach::default()`).

There are 7 tests.

## Library gaps met

- Ghost fields are not fields of the spec record: a lemma about `Parts` takes the
  invariant's facts as hypotheses (`Sizes`, `str_ok`), and a goal finds them in
  `known.ranges.<x>-invariant`.
- `open` and `as` are reserved words in AnTT expressions. A struct field named `open`
  cannot be named in a ghost field.
- `joined_again` is private in std; a public `of_little_endian (little_endian n v) ≡ v`
  would save copying it.
- A let-bound iterator over `&str` constants in a Rust-dialect test fails in codegen
  ("codegen interfaces don't describe core::str::RefStr"). Inline it in the `for`, or
  collect it to a `Vec`.

## Size and build

| | Lines |
|---|---|
| Code (`src/*.rt` without tests) | 1,940 |
| Tests (`src/tests.rt`, `src/tests/fixture.rt`) | 1,109 |
| Specs (`specs/*.antt`) | 446 |
| Proofs (`proofs/*.antt`) | 838 |

`bazel build` of the crate took 16 s after a small edit, and `bazel test
//rt/crates/exo_notes_gate:exo_notes_gate_rt_test` 34 to 119 s after edits; `.dev`
checks take about 20 to 40 s.

The crate is over the conventions' thousand lines. The clean split is the codec
(`fnv`, `rows`, `strings`, `codec`, with `specs` up to the decision and
`proofs/Trip.antt`) and the gate (`gate`, depending on the codec crate for `Parts`),
if proofs grow slow or the gate gains the twin's remaining views.
