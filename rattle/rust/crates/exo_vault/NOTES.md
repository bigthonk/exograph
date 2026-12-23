# exo_vault

The note format of an Exograph vault, as pure functions of text: the line grammar and
note parser, the frontmatter reader, `code://` anchors, and the canonical form of written
lines. A port of `src/vault/{parse,frontmatter,anchor}.rs` and of what they need from
`src/vault/mod.rs`, `src/util.rs`, `src/mcp/types.rs` and `src/text/mod.rs`.

## Done

- `parse.rs`: `split`/`classify` lines (frontmatter, fenced code, text), headings, titles,
  `parse_line`, `parse_note`, `parse_text`, and the printer: `render_observation`,
  `render_relation`.
- `scan.rs`: the seven `regex` patterns of the reference's `parse.rs`, matched by hand
  (stamp, unsourced marker, `@effective`, closing date, wiki-link, what follows a
  citation, relation line). Each function quotes the pattern it replaces.
- `word.rs`: the `regex` crate's `\w` (Unicode 16.0.0, from `regex-syntax` 0.8.12's
  `PERL_WORD`), which two of those patterns need for `\b`.
- `frontmatter.rs`: the whole reader (plain, quoted, wrapped and block scalars, both
  list forms, skipped nested forms) and `write_scalar`.
- `anchor.rs`: `parse`, `format_parts`, `format_code`, `format_commit`, `format_loc`,
  `format_anchor`, `Fragment::{as_text, from_text}`, and `LineAnchors`, the linear
  reader of a line's anchors.
- `date.rs`: `NoteDate` with its calendar arithmetic. `ids.rs`: `Oid`. `text.rs`:
  `count_lines`, `split_lines`. `model.rs`: `ParsedNote`, `Observation`, `Pointer`,
  `Stamp`, `Anchor`, `Fragment`, `Layer`, `Provenance`, `CodeLoc`.
- SHA-256, hex, `line_id` and `line_body` come from `exo_hash`; there is no copy here.
- 103 tests, `cargo test -p exo_vault` with no warnings. Ported: every unit test of the
  reference's `parse.rs` (38, and 4 of the 5 of its `line_cost` module), `anchor.rs`
  (11) and `frontmatter.rs` (11), the `NoteDate` and `Oid` tests of `util.rs`, and from
  `tests/vault.rs` the parts of `observation_rows`, `pointer_rows`, `anchor_rows` and the
  fixture counts that the parser alone decides, over the 12 notes of `fixtures/vault/`
  copied into `fixture_tests.rs`. Added: hostile input for every module, and
  `property_tests.rs` (see the properties below).
- **Checked against the real reference, outside the crate.** A scratch program linked
  both the Rust reference (`exograph::vault::parse_note`, `parse_anchor`,
  `anchor::format_parts`, `Fragment`) and this crate, and compared their `Debug` output
  on: every file of the audit's fuzz corpus (`docs/audits/harness/2026-12-p1-fuzz/`,
  all five targets) and of `fixtures/vault/`, whole and line by line, under three sets
  of repository ids and both layers; 300,000 generated notes built from token pieces
  (the reference's own generator's pieces plus Unicode word-boundary cases); 200,000
  byte-level mutations of those files, including bytes that are not UTF-8. 578,555
  checks, 0 differences. It is not in the tree (it needs the reference and its
  dependencies); rebuild it from this description when the reader changes.
- `path.rs`: which paths and names inside a vault are a note's (the text part of the
  reference's `Env::note_file`, contract row 107), for the walk and for the lookup.

## Not done

- Not compiled by Rattle (no builder yet); no contracts; `specs/` and `proofs/` empty.
- Out of scope, as briefed: `append.rs`, `writelog.rs`, `query.rs`, `index.rs`,
  `authors.rs`, `drift.rs`, `summary.rs`, and anything that touches files, SQLite or git.
- From `util.rs`, not ported: `today_local`, `format_rfc3339`/`parse_rfc3339`,
  `WhenDate`, author ids, `Oid`'s `FromStr`/serde/SQL impls, `split_oids`/`join_oids`.
  `src/error.rs`: nothing of it is needed, since nothing here can fail with an error.
- Not ported tests: `the_fuzz_corpus_reads_the_same_as_before` (it unpacks a `.tar.xz`
  with `tar` and `tempfile`; the corpus was used in the check above instead) and the
  `format_rfc3339` lines of `note_dates` (replaced by the Unix times themselves).
- The frontmatter's values other than `title`, `type` and `author` (lists, block
  scalars) could not be compared with the running reference, whose `frontmatter` module
  is private; they are covered by its ported unit tests only.

## Public API

```
parse_note(path: &str, bytes: &[u8], repo_ids: &[&str]) -> ParsedNote
parse_anchor(text: &str, repo_ids: &[&str]) -> Option<Anchor>
PARSER_SET = "vault/4"

parse::  parse_line(line_no: u32, line: &str, repo_ids) -> ParsedLine { observation, pointers, anchors }
         parse_text(path, text, bytes, repo_ids) -> (ParsedNote, frontmatter lines)
         classify(lines) -> (Frontmatter, Vec<LineKind>)      LineKind::{Front, Fence, Text}
         heading_of(line) -> Option<(level, text)>   title_of(..)   file_stem(path)
         REVIEW_CATEGORIES   canonical_category(category) -> &str
         RenderObservation { category, effective, text, provenance, agent, author_id,
                             today, sources, unsourced, date }
         render_observation(&RenderObservation) -> String     render_relation(type_, target) -> String
anchor:: SCHEME   parse(text, repo_ids) -> Option<Anchor>
         format_parts(repo, path, Option<&Fragment>, commit: &str) -> String
         format_code(repo, path, Option<&Fragment>, &Oid)   format_commit(repo, &Oid)
         format_loc(&CodeLoc)   format_anchor(&Anchor)
         LineAnchors::new(line, repo_ids)   .at(pos) -> Option<Anchor>
         Fragment::as_text(&self) -> String   Fragment::from_text(&str) -> Fragment
frontmatter:: parse(lines: &[&str]) -> Frontmatter { values: BTreeMap<String, Value>, lines }
         Frontmatter::text(key) -> Option<String>   Value::{Scalar, List, Null, Other}
         write_scalar(value) -> String
date::   NoteDate { year, month, day }  parse, Display, first_day, day_after,
         start_unix, end_unix, from_unix;  days_from_civil, civil_from_days
ids::    Oid  from_bytes, from_hex, as_bytes, to_hex, Display, Debug
text::   count_lines(bytes) -> u64   split_lines(text) -> Vec<&str>
model::  ParsedNote, Observation, Pointer, Stamp, Anchor, Fragment, Layer, Provenance, CodeLoc
```

For the append path: `parse_text` returns the frontmatter's line count (where a note's
body starts), `classify` and `heading_of` find the section to append under,
`render_observation`/`render_relation` write the lines, `exo_hash::line_id` gives their
ids, `frontmatter::write_scalar` writes a new note's header, and `parse_line` reads a
rendered line back to validate it. What the reference keeps `pub(crate)` for `append.rs`
is `pub` here, since that code will be another crate.

## Differences from the Rust reference

Behaviour: none found (see the check above). In the code:

- **No `regex`.** The patterns are hand-written in `scan.rs`. Three points where a
  simpler matcher would differ from the patterns, kept and tested: a date before `\b`
  gives a part back (`@effective:2026-06-10x` is `2026-06`); `\b` is the Unicode one
  (`@m4²` ends at a boundary, `@m4` followed by a combining mark does not), hence
  `word.rs`; matches of the unsourced marker do not overlap.
- **Where the reference would panic, this returns `None`.** `LineAnchors::at(pos)` with
  a `pos` that is past the line or inside a character (the reference slices
  `line[pos..]`). No caller does this.
- **`String::from_utf8_lossy` on the masked line** is kept as in the reference; the
  masked bytes are always UTF-8 (spans start and end between characters), so it never
  replaces anything.
- `decode_bytes` took a closure that recorded each `#`; here `decode_with_hashes` returns
  them, so no closure captures `&mut`.
- `Oid` has no `FromStr`, serde or SQL impls. `CodeLoc` and `Provenance` are plain types
  without serde; `Provenance::parse` stands in for deserialising.
- `NoteDate::from_unix` is the same; the private `from_days` stays private.
- Unicode data is each toolchain's own: `char::is_alphanumeric` (provenance tags, glued
  anchors, `src:` prefixes), `char::is_whitespace` (trimming, anchor tokens),
  `char::is_control` (`write_scalar`). The reference uses rustc 1.100's tables; that
  Rattle's `core` agrees with them for every character is **not checked**. `\w` does not
  have this risk: its table is in the crate.
- `write_scalar` asks `value.parse::<f64>()` whether a scalar reads as a number, as the
  reference does. That Rattle's float parser accepts exactly what Rust's does (`inf`,
  `nan`, `1e5`, `.5`, `+1`) is **not checked**; a difference would change which scalars
  are quoted, not what reads back.

## std APIs: what Rattle lacks, what was avoided

Much of Rattle's `core` and `std` is under `library/third_party/rust/{core,alloc,std}/src`
(`Iterator::enumerate` is there), reached from `library/{core,alloc,std}/src` by symbolic
links, so both were searched.

Found only under `third_party/rust`, and used: `char::{is_whitespace, is_control,
to_digit, from_u32, len_utf8, encode_utf8}`, `String::from_utf8_lossy`, `<[T]>::to_vec`,
`Iterator::enumerate`, `i64::div_euclid`, `Option::copied`.

Avoided because the reference's use does not suit a proof. Every API in this list exists
in Rattle's library (checked with `grep -R` on 2026-12-19; for example `LazyLock`
`library/std/src/sync/lazy_lock.rt:11`, `split_whitespace` `core/src/str/split.rt:38`,
`binary_search_by_key` `core/src/slice/search.rt:43`, `Option::{is_some_and, is_none_or,
filter, get_or_insert_with}` in `core/src/option.rt`, `bool::{then, then_some}`
`core/src/num.rt`, closure and `[char; N]` patterns `core/src/str/pattern.rt:164, 231`,
`from_str_radix` `core/src/str/parse/radix.rt`, `copy_from_slice`, `as_chunks`, and
`fmt::Write for String` `std/src/fmt.rt:271`):

- `LazyLock`, and of course `regex`: no statics, no patterns.
- `Iterator::{rposition, peekable, take_while, filter_map, max_by_key, any, all, last,
  zip}` and `match_indices`/`rmatch_indices` chains: index loops (`rposition` and
  `peekable` exist under `third_party`; the others were not looked for once the loops
  were written).
- `str::split_whitespace` + `join`: a loop in `Frontmatter::text`.
- `slice::binary_search_by_key`: a binary search written out, in `word.rs` and
  `anchor.rs`.
- `Option::{is_some_and, is_none_or, filter, get_or_insert_with, then, then_some}`:
  `match`. (`is_some_and` exists under `third_party`.)
- `str::find` with a closure or `char::is_whitespace` as the pattern, and
  `starts_with([..])` with an array of chars: `text::find_whitespace` and byte tests.
- `u32::from_str_radix` and `str::parse::<u32>`/`<u16>`: digits are accumulated with
  `checked_mul`/`checked_add`.
- `slice::copy_from_slice`, `as_chunks`: index loops.
- `write!` into a `String` (`std::fmt::Write`) for hex: digits pushed from a table.
  `format!` is used in `NoteDate` and the renderers, as in the reference.
- `let ... else`, `if let` chains and match guards: plain `match` and nested `if`.
  (`cargo clippy` therefore reports `collapsible_if`, `manual_map` and
  `needless_range_loop`, 13 in all, and nothing else; they are left as written.)
- Test-only: `std::time::Instant` (found in `std/src/time/instant.rt`) for the cost
  test; `process::Command` and `tempfile` are why the corpus test is not ported.

## Size, and where to split

6,665 lines: 3,592 of tests and 3,073 of code (180 of them the `\w` table).
That is three times the target, so the modules are written to become crates, each
depending only on those above it:

1. `exo_note_model`: `model.rs`, `date.rs`, `ids.rs`, `text.rs` (about 550 lines). No
   logic that can go wrong beyond the calendar.
2. `exo_frontmatter`: `frontmatter.rs` (630). Needs only `text::{char_at, indent_of}`.
3. `exo_anchor`: `anchor.rs` (660). Needs `model::{Anchor, Fragment, CodeLoc}`, `Oid`.
   The server uses it without the note parser.
4. `exo_vault`: `scan.rs`, `word.rs`, `parse.rs` (1,170). `word.rs` belongs with
   whichever crate ends up owning Unicode tables (`exo_regex` or `exo_text`), if its
   `\w` is the same table; `Oid` belongs with the git crate (`exo_hash`'s notes say so
   too).

The split needs `rattle/rust/Cargo.toml`'s member list only through `crates/*`, so it is a
matter of moving files; nothing is `pub(crate)` across those four boundaries except
`text::{char_at, char_before, find_bytes, has_at, find_whitespace, indent_of}`, which
would become `pub`.

## Properties worth proving first

Each is sampled today by a test in `property_tests.rs` or named below.

1. **No panic, total.** `parse_note`, `parse_line`, `anchor::parse`, `LineAnchors::at`,
   `frontmatter::parse`, `write_scalar`, `NoteDate::parse` for every input. The
   invariants: every offset the scanners hold is at most the text's length and at a
   character boundary (they only step over ASCII bytes or whole `char`s); spans are in
   order and apart; `Fragments::utf8_from` has one more entry than the decoded bytes.
   (`hostile_notes_never_panic`, `random_bytes_never_panic`.)
2. **A line id is a function of the body.** `parse_line(n, l, r).observation.line_id ≡
   exo_hash::line_id(l) ≡ hex(sha256(line_body l))[..12]`, for every `n` and `r`; so two
   lines with the same body have the same id. (`a_line_id_is_a_function_of_the_body`.)
3. **A parsed anchor never escapes its repository path.** For `parse t r ≡ Some a`:
   `a.raw` is a prefix of `t`; `a.repo` is not empty; neither `a.repo` nor `a.path` has
   an empty segment (no leading `/`, no `//`, no trailing `/`); `a.repo_known → a.repo ∈
   r`, else `a.repo` has at most three segments; a fragment implies a path; a line span
   has `1 ≤ first ≤ last`; `a.commit` is 7 to 64 lowercase hex digits. `..` segments are
   *not* excluded by the format: the reference keeps them, and whoever resolves a path
   in a repository must treat it as a name in a git tree, never as a file-system path.
   State that as the contract of the resolver. (`parsed_anchors_stay_inside_their_repository`.)
4. **Anchor round trip.** `parse(format_parts(repo, path, f, c), [repo]) ≡ Some { repo,
   path, f, c, raw: the text }` when `repo` and `path` have no empty segment, `c` is a
   commit, and `f` is a non-empty symbol or a span with `1 ≤ first ≤ last`; and
   `format_anchor(a)` reads back as `a`'s parts. (`format_and_parse_round_trip`.)
5. **`LineAnchors` is `parse`.** `LineAnchors::new(l, r).at(p) ≡ parse(l[p..], r)` for
   increasing `p`: the linear reader is an optimisation with the plain one as its spec,
   and `parse_line` equals the quadratic reading of the line. (`line_cost_tests`.)
6. **Parse/print round trip.** For a `RenderObservation o` whose text holds no token
   and whose names fit the stamp and citation grammar,
   `parse_line(n, render_observation(o), r)` gives `o`'s category, effective period,
   provenance, stamp, sources with their positions, unsourced place and date, and
   nothing else; `render_relation(t, x)` reads back as one pointer of type `t` to `x`.
   The precondition on the text is what `append` validates, so this is the statement
   that ties the two crates. (`a_rendered_observation_reads_back`.)
7. **Scanners equal their patterns.** Each function of `scan.rs` against a
   specification of its pattern in `specs/` (leftmost, non-overlapping, greedy with
   backtracking). The differential check above is the evidence today.
8. **Frontmatter round trip.** `parse(["---", "k: " ++ write_scalar(v), "---"]).values[k]
   ≡ Scalar v` for a non-empty `v` with no line break outside what `write_scalar`
   escapes. (`scalars_are_written_so_that_they_read_back`.)
9. **Lines.** `length (split_lines t) ≡ count_lines (bytes t)`, and
   `ParsedNote.lines ≡ count_lines bytes`.
10. **Cost.** `parse_line` is linear in the line for a fixed number of repository ids,
    apart from the copies of symbol names it returns. Not a contract Rattle can state
    yet; the timing test stands in.
