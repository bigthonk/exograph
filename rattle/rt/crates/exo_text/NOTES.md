# exo_text_rt

The native Rattle rewrite of `//rust/crates/exo_text` (issue #10). The twin crate stays the
reference: `src/differential.rt` runs both on the same inputs and compares the results.

## Layout

| Module | Written in | What the build checks |
|---|---|---|
| `ids` | plain Rattle | totality, no overflow or bad index, and the contracts below |
| `run` | plain Rattle | every function `#[total]`, and the list and run round trips below |
| `fold` | plain Rattle | `#[total]`, and the fold on ASCII |
| `keys` | plain Rattle | `#[total]`, the key layout and its round trip |
| `verify` | plain Rattle | `#[total]` where the function is not generic, `count_lines` exactly |
| `paging` | plain Rattle | `#[total]`, `rank::page` exactly |
| `current` | plain Rattle | `#[total]`, the `CURRENT` file round trip and the run file digits |
| `found` | plain Rattle | `#[total]`, how the index combines `And` and `Or` |
| `digits` | plain Rattle | `#[total]`, the regex reader's repetition counts exactly |
| `trigram`, `plan`, `rank`, `store`, `index` | Rust dialect (`#![dialect(Rust)]` in `.rt`) | memory safety only |

`paging`, `current`, `found` and `digits` are the pure parts of `rank`, `store`, `index`
and `plan`, split out so that they can carry contracts. The Rust-dialect modules call
them (`store` re-exports `encode_current`, `parse_current` and the `CURRENT` constants)
and keep the same public interface.

`trigram` keeps its query type and re-exports the key functions, which now live in the
plain `keys` module. The crate root is plain, so the crate is confined. A module-level
`#![unconfined]` is rejected there, so every function in `store` and `index` that touches
the file system carries `#[unconfined]`. So does every test in `differential.rt`,
because it calls the twin crate, which is unconfined.

## What is proved

Specs are in `specs/` (`Ids`, `Run`, `Text`, `Store`, `Found`, `Digits`), loop invariants
and measures in `proofs/Invariants.antt`, lemmas in `proofs/Ids.antt` and
`proofs/Run.antt`, and the hand-written answers in `proofs/Lib.antt`.

### The round trips

- **Id lists**: `get_ids`'s `round_trip`: for ascending ids below `2^64`,
  `get_ids (id_list xs) ≡ Ok xs`. With `put_ids` (which appends exactly `id_list ids`)
  this is `get_ids (put_ids ids) ≡ Ok ids`.
- **Runs**: `encode_run`'s `encodes`: when it returns `Ok b`, then `b` is
  `run_bytes data` (`specs/Run.antt`, the file format byte for byte) and `data` is
  `Valid` (the rules written at the fields of `RunData`) and `Fits` (its numbers fit
  their types). `parse_run`'s `round_trip`: the bytes `run_bytes d` of a `Valid`, `Fits`
  run decode to `Ok d`. Together: whatever `encode_run` writes, `parse_run` reads back
  as the same run. `encode_run`'s `complete`: every `Valid` run is encoded.
- **`CURRENT` files**: `parse_current (encode_current first next) ≡ Some (first, next)`
  for `first ≤ next` (`round_trip`), with `encode_current` giving exactly
  `current_bytes first next`.

### `ids`

- `fnv1a_more`, `fnv1a`: the result is `fnv` of the bytes, the FNV-1a twin.
- `put_varint`: appends exactly `varint value` (LEB128).
- `get_varint`:
  - `reads`: the result matches `rd`, the twin of the decoding loop: `Ok (v, pos + n)` when
    the twin reads `v` in `n` bytes, an error otherwise.
  - `round_trip`: for every `v < 2^64`, bytes starting `varint v ++ rest` at `pos` give
    `Ok (v, pos + length (varint v))`.
  - `canonical`: when it returns `Ok (v, next)`, then `pos < next ≤ length bytes` and the
    bytes between are exactly `varint v`. Overlong spellings (such as `[0x80, 0x00]`) and
    values past 64 bits are rejected, so each value has one spelling.
- `is_ascending`: the result is `ascending ids` (strictly ascending).
- `put_ids`: appends exactly `id_list ids` (first id, then each gap minus one, as varints).
- `get_ids`: `canonical`: when it returns `Ok xs`, `xs` is ascending and `id_list xs` is
  exactly the input bytes. So a section decodes to one list only, and only from its own
  spelling. `round_trip`: above.
- `intersect`, `union`, `difference`, `is_subset`: the result is `inter`, `uni`, `diff`
  and `subset` of the inputs. These twins (`specs/Ids.antt`) are the merges the code
  does, written by structural recursion on the first list; they hold for any input, and
  for ascending inputs they are the intersection, union, difference and inclusion.

### `run`

- `bytes_lt`: the twin `bytes_lt` (first difference decides, a prefix is smaller).
- `u32_at`, `u64_at`: `le_at`, the little-endian number at a place or `None` past the
  end. `header_u64`: `Ok v` when `le_at` gives `v`.
- `encode_header`: exactly `header_bytes header`. `parse_header`: `round_trip`, the bytes
  `header_bytes h ++ rest` of a header whose fields fit read back as `h`.
- `layout`: when the file length the header implies (112 header bytes, 16 bytes per
  table entry, and the section lengths) is below `2^64`, the places of every section,
  each as a sum of the header's fields.
- `section`: inside the bytes, exactly `take len (drop at bytes)`.
- `parse_id_section`, `parse_postings`: `round_trip`, the `id_list` of an ascending list
  with the right count and checksum (a non-empty list, for postings) gives that list.
- `Table::ends`, `starts`, `key`, `postings_range` (`of_entries`): on the table and keys
  of a list of entries, what the table says for entry `i`: the ends and starts of its key
  and postings, the key itself, and where its postings lie.
- `Table::parse`: `round_trip`, the table and keys of entries whose keys ascend and whose
  postings are not empty are accepted, and the table returned holds those entries.
- `check_data`: `valid` (`Ok` means `Valid data`) and `complete` (`Valid data` means `Ok`).
- `encode_run`, `parse_run`: above.
- All 30 functions are `#[total]`, including `merge_runs`, `Table::find` and
  `RunBuilder`. (`Table::len`'s contract only says it returns the stored `count` field.
  It does not say that this is the number of keys `parse` checked.)

### The plain halves of the Rust-dialect modules

- `paging::page` (`rank::page`): the page is exactly `take limit (drop offset items)` and
  the flag is `offset + limit < length items`, for every offset and limit up to
  `usize::MAX`. So pages of a positive limit laid end to end give every hit once, in
  order.
- `current::encode_current`, `parse_current`: above. `run_file_digits`: the twenty ASCII
  digits `decimal 20 (10^19) n` of `n`, most significant first, so the length is 20.
- `found::and_found`, `or_found` (`index`'s `eval`): `None` (narrows nothing) is the unit
  of `And` and absorbs `Or`; two lists meet in `inter` and join in `uni`.
- `digits::decimal_digit`: `Some (c - 48)` exactly for `'0'..='9'`. `read_number`: the
  twin `number`, the longest run of digits at `pos` read with the code's saturation at
  `u32::MAX`, and `pos < end ≤ length chars` when it returns `Some (value, end)`.

### `fold`, `keys`, `verify`

- `fold_char`: for `c < 128`, the result is `fold_ascii c` (ASCII lower case) and is
  below 128 again.
- `tri_key`: the result is `a * 2^42 + b * 2^21 + c`. `key_chars`: for three scalar
  values, `key_chars (tri_key a b c)` is `Some [a, b, c]`.
- `count_lines`: the result is `count_lines bytes` in the spec: the newlines, plus one
  when the text does not end with a newline.
- `split_lines`, `lines_at`, `term_bit`, `saturating_u32`: `#[total]`.

No contract was weakened to close a goal and no answer uses `proved = False`. Several
loop invariants are `⊤`: the entry and key loops of `merge_runs`, and `match_by_line`'s
last loop (`loop-n`, the scan of `term_lines`). Those loops need nothing beyond what their
own bounds give for totality, so the invariants say nothing about the data the loops walk.

The answers for `parse_run` in `proofs/Lib.antt` repeat one chain of steps (the header,
the layout, each section) in each of its twenty goals, because every goal sees a
different record of facts. They are long but uniform. Splitting `parse_run` into
helpers with their own contracts would shorten them.

## Open goals

These are properties the build does not check yet. The tests run each of these paths
(66 ported from the twin, 15 differential against it), but a test only samples inputs.
For the planner's main property, the tests are `a_planned_requirement_accepts_a_text_built_to_match`
(texts from a small generator) and `noise_is_read_without_panic`. The latter checks only
that plans are well formed and stay under the term limit.

- **The rest of the Rust-dialect modules** (`trigram`, `plan`, `rank`, `store`, `index`,
  about 3,900 lines). Only memory safety is checked there; the pure parts listed above
  now have contracts. Porting the rest to plain Rattle means discharging every overflow
  and index obligation in about 170 functions. As far as I checked, the library is not
  what blocks it: `BTreeMap`, `BTreeSet`, `f64` and `std::fs` all have contracts there.
  Most important, in order:
  - `plan`: a plan never demands a trigram that a matching line lacks (the index may
    over-select candidates but never under-select). This is the property the whole design
    rests on, because `verify` makes the final decision.
  - `index`: a tombstoned document never comes back, and a merge keeps the latest posting.
    `found` gives the combination step of `eval`; the lookups and the recursion are not
    proved.
  - `rank`: the order is total and stable. Paging is proved (`paging::page`); the scores
    are floating point and have no contract.
  - `store`: `Stack`'s shadowing, `RunDir`'s rename protocol, and the section limit.
- **`parse_current` is canonical**: that only `current_bytes first next` reads as
  `(first, next)`. It needs `little_endian 8 (of_little_endian xs) ≡ xs` for a list of
  eight bytes, which the library proves but does not export (see the library gaps).
- **Run file names sort as numbers do**: `run_file_digits` is proved to be the twenty
  digits; that `n < m` makes the digits of `n` smaller as bytes is not proved.
- **The run round trip needs `Fits`**: `parse_run`'s `round_trip` asks that the numbers
  of the run fit their types. `encode_run`'s `encodes` gives that, so the composition is
  closed, but a `RunData` built in a spec with ids past `2^64` is outside it.
- **`merge_runs`'s meaning**: later runs win per key and tombstones remove postings.
- **`verify`'s functions as a whole**: `terms_matching`, `match_by_line` and `verify`
  are generic over the matcher traits. Their loops have invariants, but there is no
  functional contract yet.
- **The fold beyond ASCII**: see the first library gap below.

## Rattle library gaps

- `char::to_lowercase` and `char::to_uppercase` (`library/core/src/char/unicode.rt`)
  promise only their ASCII case: `self < 0x80 → result ≡ [ to_ascii_lowercase self ]`,
  and `to_ascii_uppercase` for the other. Nothing is said about the rest of Unicode, so `fold_char`'s contract stops at ASCII too. Found by
  reading every `ensures` on `char` case functions in `library/core/src/char/`.
- The twin writes `f64::total_cmp` out by hand, because the library once lacked it. The
  library now has it with a contract (`library/core/src/num/float_values.rt`), so
  `rank::total_cmp` calls it. The differential test `total_orders_agree` compares it
  with the twin's hand-written order on signed zeros, NaNs of both signs, infinities,
  subnormals and 20,000 random bit patterns. The ported test
  `the_total_order_is_the_standard_one` compares it with the bit-level definition.
- `little_endian (length bytes) (of_little_endian bytes) ≡ bytes` for a list of bytes is
  proved twice in the library (`split_again` in `library/core/proofs/Values/Bits.antt`,
  `back` in `library/core/proofs/Numbers/Integers/Moving.antt`), but neither is `pub`,
  so a crate cannot cite it. That is what stopped `parse_current`'s `canonical` clause.
- No other gap was hit. The `bytes_lt` helper in `run` compares byte strings by hand,
  so its loop invariant is local to this crate.

## Sizes

| Part | Lines (`wc -l`) |
|---|---|
| Plain code (`lib`, `ids`, `run`, `fold`, `keys`, `verify`, `paging`, `current`, `found`, `digits`) | 1,675 |
| Rust-dialect code (`trigram`, `plan`, `rank`, `store`, `index`, with their ported tests) | 3,902 |
| Tests (`*_tests.rt`, `differential.rt`) | 1,831 |
| Specs (`specs/*.antt`) | 346 |
| Proofs (`proofs/*.antt`) | 3,132 (of which about 1,400 are the `parse_run` answers) |

A full proved build and test (`bazel test //rt/crates/exo_text/...`) took 59 s on the
build machine with a warm disk cache for the dependencies.

## Checking

From `rattle/`:

```
bazel run //rt/crates/exo_text:exo_text_rt.dev        # quick recheck of what changed
bazel test //rt/crates/exo_text/...                   # full proved build and all tests
```
