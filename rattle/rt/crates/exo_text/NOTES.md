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
| `current` | plain Rattle | `#[total]`, the `CURRENT` file round trip, its canonical form, and the run file digits and their order |
| `found` | plain Rattle | `#[total]`, how the index combines `And` and `Or` |
| `digits` | plain Rattle | `#[total]`, the regex reader's repetition counts exactly |
| `trigram` | plain Rattle | no overflow or bad index; the readers (`terms`, `is_well_formed`, `accepts`, …) `#[total]` |
| `plan` | plain Rattle | no overflow or bad index; the parser's steps and `query_words` `#[total]` |
| `rank` | plain Rattle | every function `#[total]`, no NaN precondition left on the scores |
| `store` | plain Rattle | no overflow or bad index, `Stack`'s shadow per run, the run file name and its order |
| `index` | plain Rattle | no overflow or bad index |

Every module is plain Rattle. Only the tests are in the Rust dialect: each module's
tests are in `src/<module>_tests.rt` (where a failed assertion panics), and
`differential.rt` compares the crate with the twin.

`paging`, `current`, `found` and `digits` are the pure parts of `rank`, `store`, `index`
and `plan`, split out earlier so that they could carry contracts. `store` re-exports
`encode_current`, `parse_current` and the `CURRENT` constants, and every module keeps
the twin's public interface. One field became `pub(crate)`, for the tests only:
`Run::source`, whose read counters a test checks.

`trigram` keeps its query type and re-exports the key functions, which live in the
plain `keys` module. The crate is confined. A module-level `#![unconfined]` is rejected
in a plain crate, so every function in `store` and `index` that touches the file system
carries `#[unconfined]`. So does every test in `differential.rt`, because it calls the
twin crate, which is unconfined.

## What is proved

Specs are in `specs/` (`Ids`, `Run`, `Text`, `Store`, `Found`, `Digits`), loop invariants
and measures in `proofs/Invariants.antt`, lemmas in `proofs/Ids.antt`, `proofs/Run.antt`,
`proofs/Names.antt` and `proofs/Current.antt`, and the hand-written answers in
`proofs/Lib.antt`.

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
  `current_bytes first next`. `parse_current`'s `canonical`: when it returns
  `Some (f, n)`, then `f ≤ n` and the input is exactly `current_bytes f n`. So each live
  range has one `CURRENT` file, and no other 32 bytes are taken for one. The step it
  needs, `little_endian (length bs) (of_little_endian bs) ≡ bs` for bytes, is private
  in the library, so `proofs/Current.antt` proves it again (`le-back`, 15 lines).
- **Run file names sort as numbers do**: `run_file_digits` and `run_file_name` have an
  `order` clause: for every `m < 2^64` above `n`, the name of `n` is smaller as bytes
  (`bytes_lt`) than the name of `m`. `run_file_name` is exactly `run_name n`, the twenty
  digits and `.run`. `proofs/Names.antt` proves the order one decimal place at a time:
  a generic step (a smaller digit decides, an equal one passes to the rest) and, at each
  of the twenty places, the two facts about remainders that `omega` gets for a literal
  divisor.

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

### The modules ported to plain Rattle in this round

`trigram`, `plan`, `rank`, `store` and `index` were in the Rust dialect, where only
memory safety is checked. They are plain now: every overflow, index, cast and float
obligation is discharged, and so is every drop. What that took, beyond `Drop` derives
and moving the tests out:

- `rank`: the scores are computed on `MaybeNan<f64>`, whose operators have no NaN
  precondition (`f64`'s have one per operation). A result that is not NaN has the bits
  that `f64` arithmetic gives, and `FloatCast` from the integers rounds to nearest, as
  Rust's `as` does, so the scores are bit-for-bit the twin's (the differential tests
  compare `Debug` output). `plain` turns a `MaybeNan` back into `f64` through its bits.
  `corpus_of`'s inner loop stops at `term_lines.len()`, which is `terms`. The place
  counter in `rank` saturates instead of wrapping; it counts one file's lines, so it
  never gets there. Every function in `rank` is `#[total]`, with measures in
  `proofs/Invariants.antt`.
- `plan`: the parser moves through `advance`, which stops at the end of the pattern.
  Every caller has just seen a character there, so the guard never fires; without it
  each `pos += 1` would need a "`pos` is inside the pattern" fact across calls. A group
  saves `depth` before reading its inside and restores it after; reading a group whole
  leaves the depth as it found it, so this is the old `+= 1` / `-= 1`. `query_words`
  walks `char_indices` instead of adding up `len_utf8`. `peek`, `advance`, `bump`, `eat`
  and `number` have contracts on `pos`, which give the measures that make `class`,
  `repetition` and `escape` `#[total]`.
- `store`: `Source` requires `Drop`. `Stack::new`'s loop keeps a shadow per run (loop
  invariant); `lookup`'s loop also stops at the end of `shadows`, which is the end of
  `runs`. `RunDir::run_count` saturates at zero; `first ≤ next` always holds (it is what
  `parse_current` checks, and `push` and `merge` keep it), but a type invariant would be
  needed to say so. `MemSource`'s read counters (public, for the tests) wrap, as the
  twin's `+=` does in a release build; a debug build of the twin panics there instead.
- `index`: nothing beyond `Drop` derives.
- `trigram`: the readers are `#[total]` with sizes `80 - depth`. The constructors
  (`literal`, `and`, `or`, `limited`) and anything that builds a query (`plan`'s parser,
  `needs_query`, `index`'s evaluation) are not, because the derived `Ord`/`PartialEq`
  of a recursive enum, which `BTreeSet<TrigramQuery>` and `sort_by` call, give no
  `total_if` facts.

Each of these steps keeps the twin's results: the 66 tests ported from the twin and the
16 differential tests pass, including `plain_ports_agree`, which aims at what changed
(scores with counts near `u32::MAX` and line totals near `u64::MAX`, `round4` on every
edge float, 2,000 `CURRENT` files with any numbers (three in four with a valid checksum,
the rest with one bit flipped), 2,000 pairs of run file names compared with the twin's
and in byte order, and the regex reader on
unclosed groups, nesting past the depth limit and broken `\p{`).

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
(66 ported from the twin, 16 differential against it), but a test only samples inputs.

- **The planner never under-selects**: a plan never demands a trigram that a matching
  line lacks (the index may over-select candidates but never under-select). This is the
  property the design rests on, because `verify` makes the final decision. It is not
  proved. Stated over a semantics `holds q F` ("the folded text `F` has every trigram the
  query demands"), it needs, in order:
  1. `holds` itself. `TrigramQuery` is recursive, so its logic type is a ring
     (`trigram-TrigramQuery`, `-list`, `-list-cons`, `-list-view`); a spec can recurse
     over it (`abbrev mutual`, as in `tests/prover/derives/rings`), and every loop over
     `parts` then needs invariants that go between the `Vec`'s list and the ring's list
     (`-list-view`, `-list-view-back`).
  2. `accepts_at`: `holds q F → result ≡ true`. Its depth limit only answers `true`, so
     this is the direction that holds. `str::contains` has a contract (`IsFirstMatch`).
  3. `and` and `or` through their `BTreeSet`, with their flattening and `from_set`
     (an empty set gives `All`, a single member is returned unwrapped). For `and`: the
     flattened set holds the given parts that are neither `All` nor an `And`, and the
     members of each given `And` (from `BTreeSet::insert`'s `Alters`: "the stored key
     stays"); when every given part holds, every element of the set holds, and so does
     `All`, the one element, or the `And` of them. For `or`: a given `All` returns `All`.
     Otherwise, when some given part holds, either it is not an `Or` or one of its
     members holds (possibly an `All` inside it); that query has an element of the
     flattened set equal to it by the derived `Ord`, and the result is that one element
     or an `Or` containing it. Carrying `holds` across that equality needs the derived
     `PartialEq`/`Ord` of `TrigramQuery` to mean `≡` (or `holds` to respect them). The
     derive specs (`library/core/specs/Derive.antt`) give an equivalence
     (`IsPartialEquivalence`), not `≡`, and I found no lemma that a derived equality
     over fields with lawful equality is `≡`.
  4. `literal`: each window `[f i, f (i+1), f (i+2)]` of the folded characters, as
     UTF-8, lies in any text whose folded form contains the folded literal. `fold_str`
     needs a contract first (`encode_all (map fold_char (chars text))`); today
     `fold_char` has one only on ASCII, and `fold_str` none.
  5. `limited`: the kept parts are parts of the original `And` (or the result is `All`).
  6. `plan` for `Literal` and `Words` from 2–5, and `needs_query` from a matching
     semantics for `Needs`. `Regex` mode needs a semantics of the regex syntax the
     reader accepts, which is a project of its own.
  The tests that check it are `a_planned_requirement_accepts_a_text_built_to_match`
  (texts from a small generator) and
  `literal_plans_accept_every_text_that_contains_the_literal`. `noise_is_read_without_panic`
  checks only that plans of random patterns are well formed and within the term limit.
  The differential tests check agreement with the twin, not acceptance:
  `queries_and_plans_agree` compares `plan`, `expressions`, `regex_query`, `literal`,
  `accepts` and `limited`; `combined_queries_and_needs_agree` compares query trees,
  `accepts`, `limited` and `needs_query`; `plain_ports_agree` compares `regex_query`.
- **`index`**: a tombstoned document never comes back, and a merge keeps the latest
  posting. `found` gives the combination step of `eval`; the lookups and the recursion
  are not proved.
- **`rank`**: the order is total and stable. Paging is proved (`paging::page`); the
  scores have no functional contract (they are floating point, now free of NaN
  preconditions).
- **`store`**: `Stack`'s shadowing as a whole, `RunDir`'s rename protocol, and the section
  limit. `first ≤ next` in `RunDir` is kept by the code but not stated as a type
  invariant.
- **The run round trip needs `Fits`**: `parse_run`'s `round_trip` asks that the numbers
  of the run fit their types. `encode_run`'s `encodes` gives that, so the composition is
  closed, but a `RunData` built in a spec with ids past `2^64` is outside it.
- **`merge_runs`'s meaning**: later runs win per key and tombstones remove postings.
- **`verify`'s functions as a whole**: `terms_matching`, `match_by_line` and `verify`
  are generic over the matcher traits. Their loops have invariants, but there is no
  functional contract yet.
- **Totality of the query builders**: see `trigram` above.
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
  so a crate cannot cite it. `proofs/Current.antt` proves it again (`le-back`) for
  `parse_current`'s `canonical` clause.
- The derived `PartialEq`, `Eq` and `Ord` of a type give laws (an equivalence, a total
  order) but no lemma that their equality is `≡` when the fields' equalities are. That
  is step 3 of the planner property above.
- The derived `Ord` and `PartialEq` of a recursive enum give no `total_if` facts, so a
  function that puts `TrigramQuery` in a `BTreeSet` or sorts it cannot be `#[total]`.
- No other gap was hit. The `bytes_lt` helper in `run` compares byte strings by hand,
  so its loop invariant is local to this crate.

## Sizes

| Part | Lines (`wc -l`) |
|---|---|
| Code (`src/*.rt` but the tests), all plain Rattle | 3,939 |
| Tests (`*_tests.rt`, `differential.rt`) | 3,697 |
| Specs (`specs/*.antt`) | 355 |
| Proofs (`proofs/*.antt`) | 3,536 (of which about 1,400 are the `parse_run` answers) |

A full proved build and test (`bazel test //rt/crates/exo_text/...`) took 64 s (from a clean output base) on
the build machine with a warm disk cache for the dependencies.

## Checking

From `rattle/`:

```
bazel run //rt/crates/exo_text:exo_text_rt.dev        # quick recheck of what changed
bazel test //rt/crates/exo_text/...                   # full proved build and all tests
```
