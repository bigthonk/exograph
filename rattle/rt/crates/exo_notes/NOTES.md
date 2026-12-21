# exo_notes_rt

The first native Rattle slice of `exo_notes` (issue #10, the exo_notes stream): the parts
of the twin `../../../rust/crates/exo_notes/` that every other part stands on, written in
plain Rattle with contracts, AnTT specs and proofs. The twin stays the reference. The
`exo_notes_rt_test` target runs this crate's tests next to it, and the differential tests
check that the two give the same answers.

## What is here

| File | Holds | The twin's |
|---|---|---|
| `src/codes.rt` | the one-byte codes of the index: `ReadKind`, `Layer`, `Provenance`, `AuthorKind`, `Trust`, `IdentityTrust`, `AuthorOrigin`, each with `*_code` and `*_of`, and `read_kind_name` | `codec.rs` (`*_code`/`*_of`), `rows.rs` (`ReadKind`), the enums of `exo_vault`, `exo_write`, `exo_access` |
| `src/bytes.rt` | little-endian `u32`/`u64` written and read, FNV-1a 64 | `codec.rs` (`put_*`, `get_*`), `exo_text::run::fnv1a` |
| `src/strings.rt` | `Strings`, the string table: `from_sorted`, `from_parts`, `get`, `opt`, `lower_bound`, `find`; `bytes_lt` (`str`'s order) and `bytes_eq` | `strings.rs` |
| `src/header.rt` | the index file's header (`encode_header`, `decode_header`, `file_len`), its string section (`encode_strings`, `decode_strings`), and `decode_prefix`: the first stage of `codec::decode`, with its checks in the same order and the same errors | `codec.rs` |
| `src/drift.rt` | `DriftState` and `DriftBasis` and their names, `line_span`, `symbol_bytes` | `drift.rs` |
| `src/tests.rt` | the twin's tests of these parts, ported | `tests/` |
| `src/differential.rt` | the same inputs through both crates | none |

Text is bytes here (`&[u8]`, `Vec<u8>`), not `str`/`String`: the byte order of UTF-8
text is `str`'s order, and the contracts speak of byte lists. The enums mirror the
twin's dependency enums with the same variants and codes, so that this crate depends
only on Rattle's `std`. The twin crates (`exo_access`, `exo_notes`, `exo_text`,
`exo_write`) are `test_deps` only. No access check is ported yet, so nothing here
calls `exo_access`. The visibility gate belongs to the exo_access stream.

## What is proved

Every function is `#[total]`: it ends, and no index, slice, cast or arithmetic step can
panic. The proofs show that each one is in bounds. Beyond that, the contracts say:

- **Codes.** `*_code` is the variant's model and `*_of` is its inverse on codes that
  name a variant, with the twin's fallbacks (`codes.below`, `codes.or_zero`,
  `codes.zero_or_below` in `specs/Codes.antt`). `*_of (*_code x) ≡ x` follows from the two contracts (it is not stated as its own
  clause).
- **Bytes.** `put_u32`/`put_u64` append exactly `bytes.le N v`, and each reads back:
  `bytes.get_le N out.new (length out.old) ≡ Some v` (round trip). `get_u32`/`get_u64`
  are `bytes.get_le`. `fnv1a` is `bytes.fnv` (a left fold of the FNV-1a step modulo
  2^64), and `fnv1a_more` continues from any state.
- **String table.** A `Strings` carries the ghost invariant `table.Table text ends`, so
  it holds for every value of the type. Fewer than 2^32 − 1 strings and at most
  2^32 − 1 bytes, each end within the text and not before the one before it, the last
  at the end of the text, and the strings strictly ascending under `table.lex_lt`
  (proved a strict order in `proofs/Order.antt`: transitive, irreflexive, asymmetric).
  `bytes_lt` is `table.lex_lt`, `bytes_eq` is equality, `get` is `table.at` (the empty
  string for an id that names none). `opt` is `None` exactly for `NONE` and otherwise
  `table.at`. `lower_bound` is the partition point: every string below it sorts before
  `s`, and none at or above it does. `find` returns an id only if its string is `s`, and
  `None` only if no string is `s`. `from_parts` returns its own two parts when it
  returns a table.
- **Header.** `file_len` is `header.file_len`, which cannot overflow. `encode_header`
  is `header.encode`, and `decode_header` is `header.decode`, which is the twin's
  sequence of checks as a spec (short, magic, version, header checksum, length, body
  checksum). **Round trip:** whenever the counts promise the body's length,
  `header.decode (encode_header counts body ++ body) ≡ Ok (head counts (fnv body))`
  (`proofs/Header.antt`, with `fnv-bound`: FNV-1a stays below 2^64).
- **Drift.** `symbol_bytes` returns `drift.symbol` (the first span with that name,
  clipped to the content), and returns `None` exactly when no span has the name.
  `line_span` returns at most `last − first + 1` lines.

## Tests

`bazel test //rt/crates/exo_notes:exo_notes_rt_test` runs 18 tests. The ported twin
tests (string tables, refused tables, `from_parts` checks, byte order, line and symbol
spans, names, integers with the FNV-1a vectors, refused headers) run alongside these
differential tests against `//rust/crates/exo_notes`:

- `fnv1a` against `exo_text::run::fnv1a`, `fnv1a_more` against `exo_text::run::fnv1a_more`
  from states other than the basis, and `put_u32`/`put_u64` against `to_le_bytes`.
- Indexes that the twin builds (`exo_notes::build::build` over vaults with person and org
  notes, sources and anchors, then `codec::encode`) are read alike. Their header is
  written again byte for byte from the decoded counts, and their string section from
  the decoded table.
- Every truncation of those files, one byte more, and every byte flipped by `^1` and
  `^128` are refused with the same error as the twin's `decode`. When the native prefix
  accepts, the twin either accepts with the same strings or refuses in the row arrays
  (`BadFlag`/`BadRows`), which this crate does not read. Whenever the native prefix
  accepts, its counts are the file's header words (read byte by byte in the test), and
  its table equals the twin's `Strings::from_parts` of the file's ends and text. When both accept, the native
  header's body checksum is the body's, and its eleven counts are the sizes of what the
  twin read (strings, text bytes and each row array).
- Crafted string sections (bad UTF-8, ends out of order, past the text, inside a
  character, strings not ascending) are refused alike.
- `from_sorted`, `get`, `opt` (every id up to past the end, and `NONE`), `find` and
  `lower_bound` agree with the twin's `Strings` over a set of tables and queries. The
  same goes for `from_parts`, both on those tables' parts and on crafted cases, and the
  tables compare equal in text, ends and every string whenever both sides accept.
- Every code `0..=255` decodes alike for every enum, and each decoded value encodes to
  the same code on both sides.
- `line_span` and `symbol_bytes` agree with the twin's. The spans include ones inside the
  content, past it, backwards, and running over its end (clipped).

## Open goals

These are not claimed. Each one is either a stronger contract that is not proved yet or
a part not ported yet. No goal is closed by weakening a contract.

1. **The row arrays and `seal`.** `rows.rs` (`Tables`, `Index`, `Index::seal` and every
   rule of the rows) and the rest of `codec::decode`/`encode` are not ported, so neither
   is a whole-index round trip `decode (encode i) ≡ Ok i` or "a decoded index is sealed".
   `decode_prefix` stops where the twin starts reading rows.
2. **The string section's round trip.** `encode_strings` and `decode_strings` have no
   functional contract. The differential test checks the round trip on the twin's files.
   The proof would be `decode_strings` of a written section giving the same table.
3. **UTF-8 in the table invariant.** `from_parts` checks `core::str::from_utf8` and that
   every end falls on a character boundary, but `table.Table` does not record either.
   `core::str::from_utf8` already ensures `specs.utf8.IsUtf8`, so this means adding it
   (and the boundary rule) to `Table` and proving that `new` and `from_sorted` keep it.
4. **What `from_parts` accepts.** It returns `Some` only with its own parts (proved),
   but "it returns `Some` whenever `Table text ends` holds and the text is UTF-8" is not
   stated. The same goes for `from_sorted`: there is no contract that its table's
   strings are the input strings.
5. **`line_span`'s contents.** Only its length bound is proved. A functional spec
   (split on `\n`, drop the last empty line, skip `first − 1`, take `last − first + 1`)
   is the next step. The differential test covers the cases the twin tests.
6. **Not ported yet:** `build`/`World` (and "World after edits = build anew", order
   independence), the gate (exo_access stream), the queries (`names`, `lines`, `read`,
   `links`, `citing`, `readset`, `out`, `error`, `glob`), text and search, and `load`
   (IO).

## Rattle notes

- The checkout's `MODULE.bazel` points at Rattle with a relative path that does not
  resolve from a git worktree. Builds here passed
  `--override_module=rattle=<local Rattle checkout>`.
- Generated goal names follow the source. A test function needs its loops in a form
  whose bounds the checker can see (lengths in locals, both sides of an index in the
  loop test, `assert!` of a size bound before a cast).
- No library gap blocked this slice. The proofs needed only `native.List` (`take`, `drop`,
  `get_elem?`, `length-append`, `take-length`), `Rattle.core.specs.Lemmas.Unsafe.Elements`
  (`drop_next`, `take_next`, `at_bound`), `std.List.append_assoc`, `std.Path` and
  `omega`/`grind`. Lemmas this crate had to prove itself and that would fit a library:
  `lex_lt` is a strict order (`proofs/Order.antt`), `value (le n v) ≡ v` for
  `v < 256^n`, and a fold modulo 2^64 stays below 2^64 (`fnv-small`).
