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
   `VaultId::name` got a contract for this (`None` only for `org`).
2. **Decide on every view.** `Gate::new(parts, reach)` keeps the reach's read list and
   the parts (`result.read ≡ reach.read`, `result.parts ≡ parts`). `Gate` carries the
   ghost field `seen ≡ specs.opens read parts`: the decision kept for each vault of the
   index is `admits read` of that vault's id string. Each method that lets anything out
   says that what it returns belongs to a vault the reach reads:
   - `vaults`, `vault`, `vault_of`: every `VVault` returned is `Visible` (its row
     exists, and `admits read` of its id string is true);
   - `notes`, `note_at`, `target`, `incoming`: every `VNote` is `NoteSeen` (its row exists and
     its vault is `Visible`); `incoming`'s relations point at the note and sit in a
     `NoteSeen` note;
   - `obs`, `rels`, `links`, `obs_at`: every row has `note ≡ note.id` for a
     `NoteSeen` note;
   - `author`: the author row's vault is the vault of a `NoteSeen` note;
   - `write`, `write_at`: every `VWrite` is `WriteSeen`; `reads`: every row belongs to a
     `WriteSeen` write;
   - `authors`, `is_oversize`: only for a `Visible` vault;
   - `vault_name`, `path`, `title`, `write_id`: the empty string, or a string of a
     `Visible` vault / `NoteSeen` note / `WriteSeen` write;
   - `loc`, `line_loc`: a `NoteSeen` note, and the place's vault text is admitted;
     `served`: the place's vault text is admitted (it need not be in the index).

   The shared string table cannot be read by id from outside: a string leaves only as a
   column of a row of a visible vault. Views made for one gate give nothing more through
   another, because every method checks the decision again.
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
   `Strings` value carries `str_ok`. `Strings::get(id)` is `specs.str_at`.

Write ⊆ read, and "a reach never grows along a delegation chain", are proved in
`exo_access_rt` (its NOTES, points 2 and 3); this crate uses only the read list.

Planted bugs were refused: `notes` without its visibility check, `author` without its
same-vault check, and `vaults` testing only the bounds each left goals.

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
  `get_parts`, both clauses of `round_trip`, and `admit_at`. Everything else is the
  default tactic and the loop invariants in `proofs/Invariants.antt`.

## Open goals and what is not claimed

No goal is open. What the contracts leave unsaid:

- **`Index::seal` is not ported.** The twin's `decode` ends with every rule of
  `Index::seal` (rows sorted, cross-row pointers in range and of the same vault), which
  this crate does not check. `decode_parts` is the twin's decoder up to that point and
  refuses exactly what it refuses; `BadRows` does not exist here. The gate does not rely
  on those rules: every pointer it follows is checked for range and for the same vault,
  and the contracts above hold for any parts.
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
- `decode_parts` returns `Parts`, not a sealed `Index`.
- The magic is read as one little-endian word (`MAGIC_WORD`). The file's length is
  summed without `checked_*`: on the 64-bit target the sum cannot overflow, and the
  proof shows it.
- `Strings::from_parts` checks the last end after the loop, not before it. It accepts
  and refuses the same tables.

## Differential tests

`src/tests.rt` builds an index with the Rust twin (`exo_write` writes the reference's
fixture vaults; `exo_notes` loads, seals and encodes them) and checks:

- the twin's file decodes to its parts and encodes back byte for byte, and through
  `round_trip`; every string, `find` and `lower_bound` agree with the twin's table;
- damaged files (cut short, one byte longer, every header byte flipped, body bytes
  flipped three ways; each also resealed, so that the checksums pass and the counts,
  string table and flags are what is checked) are refused with the twin's error. Where
  the twin refuses only by a rule of `Index::seal` (`BadRows`), this crate accepts, and
  the parts it decodes encode back to the same bytes;
- fixed string tables, good and bad (an end inside a character, ends that go back, a
  repeat, out of order, not UTF-8), are accepted or refused by `from_parts` as the
  twin's rules say, and `get`, `opt`, `find` and `lower_bound` answer as expected;
- `decide` agrees with the twin's for 9 chains, refused ones included, and every vault
  name;
- for each chain, both gates show the same vaults, notes, paths, titles, places, lines,
  authors, writes, read-sets, `served` places, relations, targets, `incoming`, `obs_at`,
  a vault's `authors`, `write_at` and `is_oversize`;
- a refused chain sees nothing.

There are 6 tests. The fixture has no oversize note, so `is_oversize` is compared only
where both answer `false`.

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
| Code (`src/*.rt` without tests) | 1,803 |
| Tests (`src/tests.rt`, `src/tests/fixture.rt`) | 807 |
| Specs (`specs/*.antt`) | 431 |
| Proofs (`proofs/*.antt`) | 812 |

`bazel build` of the crate took 16 s after a small edit, and `bazel test
//rt/crates/exo_notes_gate:exo_notes_gate_rt_test` 34 to 66 s after edits; `.dev`
checks take about 20 to 40 s.
