# exo_vault (native): `exo_vault_rt`

`rattle/rust/crates/exo_vault` written again in plain Rattle, with contracts, AnTT specs
and proofs (issue #10). The Bazel target and crate are both named `exo_vault_rt`
(`//rt/crates/exo_vault:exo_vault_rt`), so that the tests can link the Rust twin
`//rust/crates/exo_vault` beside it. The modules, public names and behaviour match the
twin's. The differences are listed below.

| Module | Holds | Contracts |
|---|---|---|
| `model.rt` | `Provenance`, `Layer`, `Fragment`, `Anchor`, `CodeLoc`, `Stamp`, `Pointer`, `Observation`, `ParsedNote` | none (data) |
| `date.rt` | `NoteDate`, the civil-day arithmetic | any date `parse` returns is valid; ranges of `days_from_civil`, `civil_from_days`, `first` |
| `ids.rt` | `Oid`, lowercase hex | `hex_encode`, `hex_decode`, `hex_val`, `is_lower_hex` each equal their spec in `specs/Hex.antt` |
| `text.rt` | line counting and splitting, character helpers | `count_lines` equals `specs/Lines.antt`; bounds of `find_bytes`, `has_at`, `next_char` |
| `word.rt` | the `\w` table, as a binary search | none |
| `scan.rt` | the hand-written token matchers | every returned offset is inside the text, and after where the scan started |
| `frontmatter.rt` | the YAML subset | `parse` uses at most the lines it gets; the quoted-scalar readers stay inside their text and move forward |
| `anchor.rt` | `code://` reader and writer, `LineAnchors` | `parse`: the commit is 7 to 64 bytes long, and a fragment comes with a non-empty path |
| `parse.rt` | lines, notes, rendering | totality |
| `differential.rt`, `*/tests.rt`, `*_tests.rt`, `testkit.rt` | tests (Rust dialect, `#![dialect(Rust)]`) | none |

## What is proved

`bazel build //rt/crates/exo_vault:exo_vault_rt` proves every function `#[total]`: no
panic, no overflow, no index out of bounds, no division by zero, and it ends. The only
exceptions are the three `#[unconfined]` wrappers described below. That includes the
`Display` and `Debug` impls of `Provenance`, `NoteDate` and `Oid`. It also proves the
contracts listed in this section. The crate uses no `proved = False`, no `unproved`
module and no axiom.

1. **Totality of the whole reader.** Every `while` and `loop` has an invariant and a
   measure in `proofs/Invariants.antt`. A `for` loop over a range or a slice ends
   because its iterator is finite, and it has an invariant there when a goal inside it
   needs one. So every scanner, the frontmatter reader, the anchor reader
   (`parse`, `LineAnchors`, `Fragments`), `read_line` and `read_text` end on any input
   and never index out of bounds. That holds for arbitrary bytes, which
   `from_utf8_lossy` turns into text.
2. **Lines.** `count_lines(bytes) ≡ specs.count_lines bytes`, and it is at most the
   number of bytes. The spec gives one line per `\n` plus one for a last line that no
   `\n` ends, and none for empty content.
3. **Hex.** `hex_encode ≡ specs.hex`, `hex_decode ≡ specs.unhex`, `hex_val ≡ specs.val`
   and `is_lower_hex ≡ specs.is_lower_hex`. `proofs/Hex.antt` proves the round trip both
   ways on the specs: `unhex (hex b) ≡ Some b` for bytes `b`, and `unhex t ≡ Some b →
   hex b ≡ t`. Because each function equals its spec, `hex_decode(&hex_encode(b)) ==
   Some(b)` holds, and `hex_decode` accepts only what `hex_encode` writes.
4. **Dates.** `NoteDate::parse` returns only valid dates: a year below 10,000, a month
   of 1 to 12, a day of 1 to 31, and no day without a month (`specs.valid_date`).
   `civil_from_days` returns a month of 1 to 12 and a day of 1 to 31 for any day count
   within 2^47 of the epoch, which covers every `i64` Unix time divided by 86,400.
   `days_from_civil` stays within 2^29 days for a year within 2^20 of 0 and a month
   and day of at most 1,000, which are its `requires`. So `start_unix`, `end_unix` and
   `day_after` cannot overflow, even for a `NoteDate` built by hand with out-of-range
   fields, and neither can `from_unix`, through the 2^47-day range of
   `civil_from_days`.
5. **Anchors.** An anchor that `anchor::parse` returns has a commit 7 to 64 bytes
   long, and it has a fragment only if its path is not empty. That the commit's bytes
   are lowercase hex digits is open (see open goal 7).
6. **Offsets.** Every scanner in `scan.rt` and `frontmatter.rt` that returns an offset
   is proved to return one inside its text, and the loops that call them always move
   forward.

The proved contracts are not vacuous. Three bugs were planted, and each one left goals:
accepting month 13 in `NoteDate::parse`, accepting `g` in `hex_val`, and dropping the
last line in `count_lines` when no `\n` came before it.

## The `exo_hash` boundary

`exo_hash` is a Rust-dialect crate (`.rs` root), so its functions carry no contract and
are unconfined. Anything that calls them must be `#[unconfined]` too. The crate keeps
that to three thin wrappers:

- `parse::parse_line` calls `parse::read_line` (total), then fills in `line_id` with
  `exo_hash::line_id`.
- `parse::parse_text` calls `parse::read_text` (total), then fills in the SHA-256
  checksum and each observation's line id.
- `parse_note` runs `from_utf8_lossy`, then `parse_text`.

Everything else, including all the parsing those wrappers do, is total. Hex is needed
for `Oid` and for link targets. The crate has its own copy of the hex functions (`ids.rt`), so
the hex round trip can be proved, which it could not be through `exo_hash`.

## Deliberate differences from the twin

Each one is behaviour-preserving, and the differential tests check that.

- **Local hex** in `ids.rt` instead of `exo_hash::{hex_encode, hex_decode,
  is_lower_hex}`, for the reason above.
- **`read_line` / `read_text`** are total readers that leave `line_id` and `checksum`
  empty. `parse_line` / `parse_text` are the twin's functions.
- **`Frontmatter::empty()`** and **`ParsedLine::empty()`** stand in for the twin's
  `Default`. `empty()` carries the contract `lines ≡ 0`, which the proof of
  `frontmatter::parse` uses.
- **`NoteDate::end_unix`** computes `days_from_civil(y, m, d) + 1` instead of going
  through `civil_from_days`. The two are inverses on the dates involved, and
  `differential.rt` checks the inverse on a grid of about 4,000 day counts, and
  compares every `end_unix` with the twin's.
- **`text::next_char`** returns a character and the offset after it, and refuses an
  offset that would not move forward or would leave the text. Neither refusal can
  happen, because a character is one to four bytes. The quoted-scalar readers use it
  so their loops can be shown to move forward. `numeric_escape` steps by it, which is
  the twin's `at + 1` since a hex digit is one byte.
- **`frontmatter::flow_list`** ends each item with `if pos <= item_start { pos =
  item_start + 1 }`. This never changes anything, because every item reads at least
  one byte, but the proof cannot see that without a contract tying `body.get(pos..)`
  to character boundaries.
- **Saturating and checked arithmetic** stands in where the twin relied on lengths
  being small: `scan::byte_at` uses `saturating_add`, `anchor::number` uses checked
  arithmetic, and `text::indent_of` uses `saturating_sub`. On every input these give
  the twin's values.
- **No `.to_string()` on `&str`**: it uses `String::from`. Rattle's blanket
  `ToString` goes through `Display`, whose totality is a goal of its own (see the
  library gaps).
- **`reads_as_another_type`** compares words with `eq_ignore_ascii_case` instead of
  allocating `to_ascii_lowercase()`.
- **`==` on enums** (`LineKind`, `Layer`) became `match`. Derived `PartialEq` leaves
  `eq-ends` / `eq-allowed` goals in total code.
- **Test helpers** carry `#[unconfined]` because they call the unconfined wrappers.
  The two loops over day counts in the date tests first assert the contracts' input
  ranges. Every value in those tests is well inside them.

## Open goals

These are not stated as contracts. The differential tests check each one against the
twin.

1. **Scanner ≡ pattern.** The twin's matchers are hand-written versions of the
   reference's regexes, and so are these. No contract says "this matches the
   pattern", because no spec of the patterns exists to state it against.
2. **`LineAnchors::at(pos) ≡ parse(&line[pos..])`.** The amortized reader is checked
   against `parse` by `differential::anchors_read_and_write_the_same` at every offset
   of a generated grid, and by the twin's `line_cost_tests`. It is not proved.
3. **Write/read round trips**: `anchor::format_*` then `parse`, and
   `frontmatter::write_scalar` then `frontmatter::parse`. Both are covered by
   generated differential and property tests. A proof would need a spec of the YAML
   subset and of percent-encoding.
4. **Line spans in a fragment** (`Fragment::Lines(first, last)` has `1 ≤ first ≤
   last`). This holds in the code, but stating it needs an enum constructor inside a
   contract. No crate or library contract to copy the form from turned up, so it is
   left out.
5. **`split_lines(text).len() ≡ count_lines`** (the twin's property 9). It is a
   unit test here (`text::tests::split_lines_matches_the_line_count`).
6. **`days_from_civil ∘ civil_from_days ≡ id`.** Only the ranges are proved. The
   inverse is checked on about 4,000 day counts.
7. **The commit's digits.** `commit_marker` counts only lowercase hex bytes, so the
   commit `parse` returns is lowercase hex, but the contract states only its length.
8. **Checksum and line ids.** These come from unconfined `exo_hash`. That they are the
   SHA-256 of the bytes and the `line_id` of the line text holds by construction in
   the wrappers, and is not a contract.

## Library gaps met

- **`ToString` for `&str` goes through `Display`.** That leaves `fmt-total_if` goals
  in total code. `String::from(&str)` has no such goal.
  (Search: `rg "fn to_string" library/std/src/string.rt`.)
- **A `.rs` crate gives no contracts**, so `exo_hash` cannot be called from total
  code. Hex was copied; SHA-256 was not.
- **No pattern for enum constructors in `ensures`.** No crate or library contract to
  copy turned up (`rg "ensures.*-make-"` over `library/` and `rt/crates/` found
  nothing), so `Fragment::Lines` facts are not stated.
- **`String::from_utf8_lossy` returns `CowStr`**, so `parse_note` calls `.as_ref()`.
- **`body.get(pos..)` and character boundaries.** The `str` contracts say what `get`
  gives, but a loop cannot easily carry "this offset is a character boundary". That is
  why `next_char` re-checks its result and `flow_list` has its guard.

## Tests

`bazel test //rt/crates/exo_vault:exo_vault_rt_test` runs 111 tests:

- **The twin's 103 tests**, ported. Each `#[test]` also carries `#[unconfined]`.
  `parse_note_impl` becomes `parse_note`, and `Default` becomes `empty()`.
- **8 differential tests** (`src/differential.rt`) compare the `Debug` output of this
  crate and of the twin `exo_vault::` on the same inputs:
  - the fixture vault, as notes and as lines, under four repository sets;
  - 1,500 generated lines per repository set, built from 64 pieces;
  - 300 generated notes, under the same four repository sets;
  - mutated fixture bytes, under the same four repository sets;
  - an anchor grid with `LineAnchors` at every offset, plus the anchor writers;
  - 1,000 random frontmatter blocks, plus `write_scalar`;
  - dates (parse, text, `first_day`/`day_after`/`start_unix`/`end_unix`, odd field
    values, the civil round trip, `from_unix`);
  - ids, `count_lines`, `split_lines`, `file_stem`, `Layer::of_path`, and observation
    and relation rendering.

## Size and build

| | Lines |
|---|---|
| Code (`src/*.rt` without the tests; it includes the 792-range `\w` table) | 4,078 |
| Contract clauses (`requires` / `ensures`) in that code | 78 |
| Specs (`specs/*.antt`) | 105 |
| Proofs (`proofs/*.antt`: invariants 300, hex lemmas 91, ruleset 15) | 406 |
| Tests (ported tests and `differential.rt`, which is 440) | 4,283 |

The first build compiles and proves `core`, `alloc` and `std`, and that is most of its
time. It took about 47 minutes on a loaded shared machine. After that, from `rattle/`:

- `bazel build //rt/crates/exo_vault:exo_vault_rt` takes about 35 s.
- `bazel test //rt/crates/exo_vault:exo_vault_rt_test` takes about 42 s, with 3 s
  running the tests.
