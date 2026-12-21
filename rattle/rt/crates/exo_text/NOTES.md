# exo_text_rt

The native Rattle rewrite of `//rust/crates/exo_text` (issue #10). The twin crate stays the
reference: `src/differential.rt` runs both on the same inputs and compares the results.

## Layout

| Module | Written in | What the build checks |
|---|---|---|
| `ids` | plain Rattle | totality, no overflow or bad index, and the contracts below |
| `run` | plain Rattle | every function `#[total]`: no panic, overflow or bad index, always returns |
| `fold` | plain Rattle | `#[total]`, and the fold on ASCII |
| `keys` | plain Rattle | `#[total]`, the key layout and its round trip |
| `verify` | plain Rattle | `#[total]` where the function is not generic, `count_lines` exactly |
| `trigram`, `plan`, `rank`, `store`, `index` | Rust dialect (`#![dialect(Rust)]` in `.rt`) | memory safety only |

`trigram` keeps its query type and re-exports the key functions, which now live in the
plain `keys` module. The crate root is plain, so the crate is confined. A module-level
`#![unconfined]` is rejected there, so every function in `store` and `index` that touches
the file system carries `#[unconfined]`. So does every test in `differential.rt`,
because it calls the twin crate, which is unconfined.

## What is proved

Specs are in `specs/Ids.antt` and `specs/Text.antt`, loop invariants and measures in
`proofs/Invariants.antt`, lemmas in `proofs/Ids.antt` and the hand-written answers in
`proofs/Lib.antt`.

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
  spelling.
- `intersect`, `union`, `difference`, `is_subset`: `#[total]`.
- `run`: all 30 functions `#[total]`, including `parse_header`, `layout`, `parse_run`,
  `encode_run`, `merge_runs`, `Table::find` and `RunBuilder`. (`Table::len`'s contract
  only says it returns the stored `count` field. It does not say that this is the number
  of keys `parse` checked.)
- `fold_char`: for `c < 128`, the result is `fold_ascii c` (ASCII lower case) and is
  below 128 again.
- `tri_key`: the result is `a * 2^42 + b * 2^21 + c`. `key_chars`: for three scalar
  values, `key_chars (tri_key a b c)` is `Some [a, b, c]`.
- `count_lines`: the result is `count_lines bytes` in the spec: the newlines, plus one
  when the text does not end with a newline.
- `split_lines`, `lines_at`, `term_bit`, `saturating_u32`: `#[total]`.

No contract was weakened to close a goal and no answer uses `proved = False`. Several
loop invariants are `⊤`: those of `check_data`, the entry and key loops of `merge_runs`,
and `match_by_line`'s last loop (`loop-n`, the scan of `term_lines`). Those loops need
nothing beyond what their own bounds give for totality, so the invariants say nothing
about the data the loops walk.

## Open goals

These are properties the build does not check yet. The tests run each of these paths
(66 ported from the twin, 14 differential against it), but a test only samples inputs.
For the planner's main property, the tests are `a_planned_requirement_accepts_a_text_built_to_match`
(texts from a small generator) and `noise_is_read_without_panic`. The latter checks only
that plans are well formed and stay under the term limit.

- **The Rust-dialect modules** (`trigram`, `plan`, `rank`, `store`, `index`, about 3,980
  lines). Only memory safety is checked. Porting them to plain Rattle means discharging
  every overflow and index obligation in about 175 functions. That is the next step for
  this crate. As far as I checked, the library is not what blocks it: `BTreeMap`,
  `BTreeSet`, `f64` and `std::fs` all have contracts there. Most important, in order:
  - `plan`: a plan never demands a trigram that a matching line lacks (the index may
    over-select candidates but never under-select). This is the property the whole design
    rests on, because `verify` makes the final decision.
  - `index`: a tombstoned document never comes back, and a merge keeps the latest posting.
  - `rank`: the order is total and stable, and paging returns every hit exactly once.
- **Round trips of whole lists and runs**: `get_ids (put_ids ids) ≡ Ok ids` for ascending
  ids below `2^64` (the per-varint `round_trip` and the `get_ids` `canonical` clause are
  the halves). `parse_run (encode_run run) ≡ Ok run` for a valid run.
- **What the set operations compute**: they are proved total, but not that `intersect`,
  `union` and `difference` return the ascending intersection, union and difference of
  ascending inputs, or that `is_subset` decides inclusion. The loop invariants in
  `proofs/Invariants.antt` are only the bounds that totality needs.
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
- No other gap was hit. The `bytes_lt` helper in `run` compares byte strings by hand,
  so its loop invariant is local to this crate.

## Sizes

| Part | Lines |
|---|---|
| Plain code (`lib`, `ids`, `run`, `fold`, `keys`, `verify`) | 1,357 |
| Rust-dialect code (`trigram`, `plan`, `rank`, `store`, `index`, with their ported tests) | 3,978 |
| Tests (`*_tests.rt`, `differential.rt`) | 1,772 |
| Specs (`specs/*.antt`) | 98 |
| Proofs (`proofs/*.antt`) | 474 |

## Checking

From `rattle/`:

```
bazel run //rt/crates/exo_text:exo_text_rt.dev        # quick recheck of what changed
bazel test //rt/crates/exo_text/...                   # full proved build and all tests
```
