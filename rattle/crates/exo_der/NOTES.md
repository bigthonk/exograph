# exo_der_rt

The native Rattle rewrite of `//crates/exo_der` (issue #10): a strict DER reader
(ITU-T X.690) for the certificate checks of the in-process git transport, written in plain
Rattle (`.rt`) with contracts, AnTT specs and proofs. Its crate and Bazel target are
`exo_der_rt`, so that its differential tests can link the Rust twin beside it.

This follow-up keeps the crate total and adds the two contracts that PR 35 left open: a
functional contract for `time`, and the reader position after an error. Signatures are
unchanged.

## What is proved

`bazel build //rattle/crates/exo_der:exo_der_rt` proves all of the following. No goal is left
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
- **Where the reader stands after an error.** The `err` clauses of `read`, `expect`,
  `optional` and `long_length` now say where `pos` is: the bytes left are
  `specs.read_left`, `specs.expect_left`, `specs.optional_left` and `specs.long_left` of
  the unread bytes. Each byte read before the error is consumed, as in the twin. A high
  tag number consumes the tag; a missing length byte leaves nothing; a leading zero in a
  long length consumes only that zero; a length that does not fit consumes the header;
  `expect` of the wrong tag still consumes the value; `optional` of a different tag
  consumes nothing. `byte`'s `err` clause already said the reader is unchanged.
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
  between DER values and the pairs `(tag, contents)` that `Encodable` allows. The unit
  test `encode_then_read_gives_the_value_back` reads `encode`'s output with `Reader`.
- **`expect`, `optional`, `finish`, `peek_tag`, `is_empty`** each have a functional
  contract in terms of `specs.read`, `specs.expect` and `specs.first`. `optional` leaves
  the reader unchanged when the tag differs.
- **The decoders of contents** match their specs, both on success and on failure:
  `unsigned_integer` (`specs.unsigned_integer`), `small_unsigned` (`specs.small_unsigned`:
  the big-endian value of the magnitude, and at most 8 bytes, so it fits a `u64`),
  `boolean`, `bit_string_bytes`, `bit_string_flags` (the unused low bits of the last byte
  are clear, through the code's own mask) and `oid` (`specs.arcs_ok`: no arc starts with
  0x80, and the last byte ends an arc).
- **`time` is exactly `specs.time`.** On success the `i64` is the Unix second that
  `specs.time` gives; on failure `specs.time` refuses the input. `specs.time` is the
  RFC 5280 4.1.2.5 form of X.690 UTCTime and GeneralizedTime: tag 0x17 with 13 bytes
  `YYMMDDHHMMSSZ` (years 50 to 99 are 19xx, 00 to 49 are 20xx) or tag 0x18 with 15 bytes
  `YYYYMMDDHHMMSSZ`; seconds present; last byte `Z`; no fractions, no offsets, no leap
  seconds; month 1 to 12; day in range for the month, with the Gregorian leap-year rule;
  hour 0 to 23, minute 0 to 59, second 0 to 59. The Unix second is Hinnant's
  `days_from_civil` of that date, times 86400, plus the clock. Helpers `digit`,
  `two_digits`, `clock`, `is_leap`, `days_in_month` and `shifted_days` match their specs
  too. Because `specs.time` follows the crate's own arithmetic, `proofs/Time.antt` pins it
  to Unix seconds worked out separately (Python's `calendar.timegm`), each closed by
  `refl`: UTCTime `700101000000Z` is 0, `491231235959Z` is 2524607999 and `500101000000Z`
  is -631152000; GeneralizedTime on the first of every month of 2001 (a common year) and
  2000 (a leap year), 1 March and the last second of 28 February in 1900 and 2100 (century
  years that are not leap years), `20000229120000Z`, years 1 and 9999, and year 0
  (`00000101000000Z`, -62167219200: 366 days before year 1, since 0 is divisible by 400).
  `19000229000000Z` and a 13-byte value under the GeneralizedTime tag are refused.
- **The day count is the Gregorian calendar's, for every date.** Fixed points check only
  the dates listed, so `proofs/Calendar.antt` ties `shifted_days` to the calendar itself.
  `days_in_month` and `is_leap` are the textbook rules as written in specs/;
  `common-months` and `leap-months` spot-check the month lengths of 2023 and 2024, and
  `leap-years` spot-checks the leap rule (1900 and 2100 are not leap years, 0, 2000 and
  2400 are). `february` restates February's length. Then, for every year: `next-day` (the
  next day is one day later), `next-month` (the first of each month after January is one
  day after day `days_in_month` of the month before; one lemma per month, `jan-feb` to
  `nov-dec`) and `new-year` (1 January is one day after 31 December of the year before).
  `feb-mar` is where the leap rule meets Hinnant's eras of 400 years. The closed form is a
  theorem: `day_number` counts the days from 0000-01-01 one year at a time
  (`days_before_year`: 366 for a leap year, 365 for the others) and one month at a time
  (`days_before_month`), with no eras, and `closed-form` proves `shifted_days year month
  day ≡ 146037 + day_number year month day` for every year, every month from 1 to 12 and
  every day from 1. With `epoch-number` (1970-01-01 is day 719528), `since-epoch` gives
  `shifted_days` less 865565 as the signed number of days since 1970-01-01
  (`days_since_epoch`), and `unix-closed-form` gives `unix_seconds` as `day_number ×
  86400` plus the time of day, less 62167219200 (= 719528 × 86400). A leap rule without
  the century exception, planted in `specs.is_leap`, fails `feb-mar`; a 365/366 swap in
  `days_before_year`, a wrong epoch number or a wrong offset fails `year-start`,
  `epoch-number`, `closed-form` or `unix-closed-form`.

## Not proved

- **The tag constants** have no contract beyond their values; `context_constructed` and
  `context_primitive` are checked against the twin for every byte.
- **RFC 5280's choice of form by year** (UTCTime through 2049, GeneralizedTime from 2050)
  is a rule of the certificate, not of this parser. The twin accepts either form at any
  year, and so does `specs.time`. `exo_x509` is where that choice would be stated.
  Likewise GeneralizedTime year `0000` is accepted, by the twin and by `specs.time`.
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
  read on to the end, comparing `is_empty`, `peek_tag`, `finish` and each read. The
  contracts now also state that position.
- New: `encode`, for the round trip. Missing: `Tlv` derives only `Clone` and `Copy`
  (the twin's also derives `Debug`, `PartialEq`, `Eq`), `Reader` is `Clone + Copy` (the
  twin's is `Clone + Debug`), and `DerError` has no `Display` or `Error` impl. Nothing in
  this crate needs them, and its users depend on the Rust twin.

## Tests

`bazel test //rattle/crates/exo_der:exo_der_rt_test` runs:

- `src/tests.rt`: the twin's 10 unit tests, ported case for case (with `assert!`, since a
  confined crate's `assert_eq!` shows no values), one for `encode`, and one that reads
  `encode`'s output back with `Reader`. They are in plain Rattle and proved.
- `src/differential.rt`: the same inputs through this crate and through
  `//crates/exo_der` (`test_deps`), comparing every result and every error, and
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
  `contents`, `expect`, `encode`, `encode_length`, `Encodable`, the decoders, `time` and
  the calendar), the bytes left after a failed read (`read_left`, `long_left`,
  `expect_left`, `optional_left`), and `Bytes` (every element below 256) and `cap`
  (256 ^ k, by clauses).
- `proofs/Invariants.antt`: the loops of `long_length`, `small_unsigned`, `oid` and
  `encode`.
- `proofs/Lemmas.antt`: list and number lemmas for the default tactic (`be-snoc`,
  `take-snoc`, `cap-*`, `get-drop`, `get-or-of`) and the steps of `read`'s proof
  (`two-bytes`, `header-short`, `header-long`, `read-step`).
- `proofs/RoundTrip.antt`: the spec theorems `decodes` and `canonical`, by cases on the
  length form.
- `proofs/Calendar.antt`: the Gregorian month lengths and leap rule, the successor and
  rollover lemmas of `shifted_days` (`next-day`, `next-month` and the month lemmas,
  `new-year`, `epoch-day`), and the closed form: the count (`days_before_year`,
  `days_before_month`, `day_number`, `days_since_epoch`), `epoch-number`, `day-offset`,
  `month-start` (by cases on the month), `year-days`, `year-start` (by induction on the
  year), `closed-form`, `since-epoch` and `unix-closed-form`.
- `proofs/Time.antt`: fixed points of `specs.time` (the epoch, the UTCTime pivot, the first
  of every month in a common and a leap year, February's end in century years, years 0, 1
  and 9999), closed by `refl`.
- `proofs/Position.antt`: a leading zero in a long length makes `specs.long_length` refuse
  and `specs.long_left` drop only that byte.
- `proofs/Lib.antt`: the default tactic, and the answers that it leaves: `read`'s
  `ok` and `canonical` clauses, `encode`'s `round_trip` clause, and `long_length`'s
  leading-zero `err` clause.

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
- AnTT sees a declaration only if it stands above the use, so `after_long_of`,
  `utc_time_of` and `generalized_of` are written before the functions that call them.
- A leading zero in a long length of three or four bytes can leave one or two unread
  length bytes. `long3` and `long4` return those bytes; treating every short list as
  empty made the leading-zero proof fail.

## Build

From `rattle/`: `bazel build //rattle/crates/exo_der:exo_der_rt` proves the crate,
`bazel test //rattle/crates/exo_der:exo_der_rt_test` runs the tests, and
`bazel run //rattle/crates/exo_der:exo_der_rt.dev` (and `exo_der_rt.tests.dev`) rechecks only
what changed.
