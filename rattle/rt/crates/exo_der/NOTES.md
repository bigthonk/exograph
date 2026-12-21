# exo_der_rt

The native Rattle rewrite of `//rust/crates/exo_der` (issue #10): a strict DER reader
(ITU-T X.690) for the certificate checks of the in-process git transport, written in plain
Rattle (`.rt`) with contracts, AnTT specs and proofs. Its crate and Bazel target are
`exo_der_rt`, so that its differential tests can link the Rust twin beside it.

## What is proved

`bazel build //rt/crates/exo_der:exo_der_rt` proves all of the following. No goal is left
open, no contract was weakened to close one, and nothing uses `proved = False`,
`unproved` or an axiom.

- **Totality, for every function.** The crate is `#![total]`: no function panics, every
  loop ends (each `while` has a measure in `proofs/Invariants.antt`), and plain Rattle
  makes every `+`, `*`, `-`, cast, index and slice a proof obligation, so nothing
  overflows and **nothing reads out of bounds** on any input. The `i64` result of `time`
  is proved to fit too.
- **`Reader` keeps its position in bounds.** `Reader` has the invariant
  `pos ≤ length bytes` (a ghost field), which every method keeps.
- **`Reader::read` is exactly `specs.read`.** On success the result's tag, contents and
  whole encoding, and the bytes left after it, are those that `specs.read` gives of the
  unread bytes; on failure `specs.read` refuses them. `specs.read` (in `specs/Lib.antt`)
  is the DER rule written as a function on lists: one-byte tags under 31, the short form
  under 128, one to four length bytes with no leading zero and a length of 128 or more,
  and contents that fit in what is left. The reader's bytes never change.
- **Canonical form: what `read` accepts is what `encode` writes.** `read`'s `canonical`
  clause says `t.raw ≡ specs.encode t.tag t.value`: a value that the reader accepts has
  exactly one encoding, the one `encode` writes. It also says that the unread bytes were
  `t.raw` and then the bytes still unread after it (the spec theorem `canonical` in
  `proofs/RoundTrip.antt`).
- **Round trip: `encode` then `read` gives the value back.** `encode` (new here; the Rust
  twin has no writer) is proved equal to `specs.encode` and refuses exactly what is not
  `specs.Encodable` (a tag number of 31, or 2^32 or more bytes). Its `round_trip` clause
  says that for any bytes `rest`, `specs.read (out ++ rest) ≡ Some (tag, value, out, rest)`
  (spec theorem `decodes`). With `canonical`, `read` and `encode` are inverse bijections
  between DER values and the pairs `(tag, contents)` that `Encodable` allows.
- **`expect`, `optional`, `finish`, `peek_tag`, `is_empty`** each have a functional
  contract in terms of `specs.read`, `specs.expect` and `specs.first`. `optional` leaves
  the reader unchanged when the tag differs.
- **The decoders of contents** match their specs, both on success and on failure:
  `unsigned_integer` (`specs.unsigned_integer`), `small_unsigned` (`specs.small_unsigned`:
  the big-endian value of the magnitude, and at most 8 bytes, so it fits a `u64`),
  `boolean`, `bit_string_bytes`, `bit_string_flags` (the unused low bits of the last byte
  are clear, through the code's own mask) and `oid` (`specs.arcs_ok`: no arc starts with
  0x80, and the last byte ends an arc).

## Not proved

- **Where the reader stands after an error.** The `err` clauses of `read`, `expect`,
  `optional` and `long_length` say that the bytes are unchanged and that the spec refuses
  them, but not where `pos` is. As in the twin, each byte read before the error is
  consumed; the differential tests check this against the twin by reading on after every
  error (see Tests).

- **`time` has no functional contract.** It is proved total and free of overflow, and the
  differential tests check it against the twin on every UTCTime date from 00 to 99 (months
  00 to 13, days 00 to 32, at midnight and at a clock that moves with the date, past the
  top of each field), leap-year edges with the clock at its edges, and 100,000 random
  strings. A calendar spec
  (Howard Hinnant's `days_from_civil` in AnTT) would be the next step.
- **The tag constants** have no contract beyond their values; `context_constructed` and
  `context_primitive` are checked against the twin for every byte.
- **The differential tests are proved safe only.** They call the twin, whose crate root is
  a `.rs` file and so is unconfined, so `src/differential.rt` is in the Rust dialect and its
  functions are `#[partial]` and `#[unconfined]`: their counters check at run time.

## Deliberate differences from the twin

All of these give the same results on the same inputs; the differential tests check it.

- `read` compares the length with what is left (`len > bytes.len() - value_start`) where
  the twin adds with `checked_add`. The long length is `len * 256 + b` where the twin has
  `checked_mul(256)` and `|`: the length has at most four bytes, so neither can overflow.
- `first - 0x80` for the twin's `first & 0x7f`, and `>= 0x80` / `< 0x80` for its
  `& 0x80 != 0` / `== 0`, on bytes that are known to be at least 0x80 or are any byte.
- `time` reads two digits at a time and computes the date in `u64`, shifted by 400 years
  (865,565 days) so that nothing is negative until the last subtraction. The twin's `era`
  is one less than this one's `y / 400`, and `yoe` is the same.
- The reader's state after an error is the twin's: each byte read before the error is
  consumed. Neither reader shows its position, so the differential tests check it by what
  the readers do next: after every error, and after every `expect` and `optional`, both
  read on to the end, comparing `is_empty`, `peek_tag`, `finish` and each read.
- New: `encode`, for the round trip. Missing: `Tlv` derives only `Clone` and `Copy`
  (the twin's also derives `Debug`, `PartialEq`, `Eq`), `Reader` is `Clone + Copy` (the
  twin's is `Clone + Debug`), and `DerError` has no `Display` or `Error` impl. Nothing in
  this crate needs them, and its users depend on the Rust twin.

## Tests

`bazel test //rt/crates/exo_der:exo_der_rt_test` runs:

- `src/tests.rt`: the twin's 10 unit tests, ported case for case (with `assert!`, since a
  confined crate's `assert_eq!` shows no values), and one for `encode`. They are in plain
  Rattle and proved.
- `src/differential.rt`: the same inputs through this crate and through
  `//rust/crates/exo_der` (`test_deps`), comparing every result and every error, and
  reading on to the end after each one, so that the readers' positions are compared too:
  - every byte string of up to two bytes, and every three-byte string whose last byte is
    00, 01, 7F, 80 or FF, through `read` (to the end of the input), `expect`, `optional`
    and every decoder of contents;
  - each long-form count from 0 to 5 with lengths at and around each boundary, the
    contents one short, exact and one over, through `read`, `expect` and `optional`;
  - `encode`'s output for every tag and lengths up to 2^24, read back by the twin;
  - 200,000 pseudo-random strings (fixed seed) biased to DER's edge bytes;
  - times, as above; the tag constants and context tags.

## Proof layout

- `specs/Lib.antt`: the twins of the functions (`read`, `header`, `long_length`,
  `contents`, `expect`, `encode`, `encode_length`, `Encodable`, the decoders), and
  `Bytes` (every element below 256) and `cap` (256 ^ k, by clauses).
- `proofs/Invariants.antt`: the loops of `long_length`, `small_unsigned`, `oid` and
  `encode`.
- `proofs/Lemmas.antt`: list and number lemmas for the default tactic (`be-snoc`,
  `take-snoc`, `cap-*`, `get-drop`, `get-or-of`) and the steps of `read`'s proof
  (`two-bytes`, `header-short`, `header-long`, `read-step`).
- `proofs/RoundTrip.antt`: the spec theorems `decodes` and `canonical`, by cases on the
  length form.
- `proofs/Lib.antt`: the default tactic, and the three answers that it leaves: `read`'s
  `ok` and `canonical` clauses and `encode`'s `round_trip` clause.

## Library gaps and surprises

- `#[unconfined]` does not cancel a crate's `#![total]`: an unconfined test still had to
  end and not overflow until it was also `#[partial]`. Putting the differential tests in
  the Rust dialect (`#![dialect(Rust)]` in a `.rt` file) made their arithmetic checked at
  run time instead.
- No lemma for `get_elem? (drop p l) i ≡ get_elem? l (p + i)` (Rattle's `at_drop` is only
  for index 0), or from `get_elem? l i ≡ some x` to `get_or l i d ≡ x`; both are in
  `proofs/Lemmas.antt` (`get-drop`, `get-or-of`). Searched with
  `grep -RnE -A2 '^ *((abbrev|unfoldable) )?pub [^ ]*(drop|get_or)' antt/lib/native/src rattle/library/core/specs`.
- A loop keeps only what its invariant says, so `long_length`'s invariant repeats the
  bounds on `count` that the code checked before the loop.
- Proving `read` needed a hand-written answer (about 60 lines in `proofs/Lib.antt`): the
  default tactic does not split the `if` that picks the short or the long form, and the
  slice ranges come back as `drop start (take end bytes)`, which `read-step` turns into the
  spec's `take len (drop start bytes)`.

## Build

From `rattle/`: `bazel build //rt/crates/exo_der:exo_der_rt` proves the crate,
`bazel test //rt/crates/exo_der:exo_der_rt_test` runs the tests, and
`bazel run //rt/crates/exo_der:exo_der_rt.dev` (and `exo_der_rt.tests.dev`) rechecks only
what changed.
