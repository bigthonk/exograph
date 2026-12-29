# exo_regex

Regular expressions for the server's text search, in place of the `regex` crate
(1.13.2, with regex-syntax 0.8.12 and regex-automata 0.4.19, in the Rust reference).
Same syntax, same matches, same error text; a Pike VM instead of the `regex` crate's
several engines.

## What the server needs from `regex`

Found by reading `src/text/{mod,verify,oracle,plan,fold}.rs` and grepping `src/` and
`tests/` for `regex`.

| Where | What it calls |
|---|---|
| `src/text/mod.rs` `Pattern::regexes` | `regex::escape(&str)`; `RegexBuilder::new(src).case_insensitive(!case_sensitive).multi_line(true).build()`; the error's `Display` goes into `invalid_argument` ("not a valid regular expression: {e}"); `Regex::as_str()` in a test |
| `src/text/verify.rs` | `is_match(&str)` on single lines; `find_at(text, at)` over a whole text with `m.start()`; `Regex: Clone + Debug` |
| `src/text/oracle.rs`, `src/history/{search,diff}.rs` | `is_match(&str)` on lines |
| `src/mcp/schema.rs` | `Regex::new(pattern)` (no flags), `is_match(&str)`, `Clone`, the error's `Display`; a pattern is a search unless anchored |
| `src/text/mod.rs` test | `find(text).unwrap().start()` |
| `src/text/fold.rs` tests | `(?i)\x{..}` on single characters, `\p{Changes_When_Casemapped}`, a `(?i)` class of every cased character |

- Always `&str` in, never bytes. Never captures, replace, split, sets or `shortest_match`.
- Flags set by the server: `case_insensitive` (the default search is case-insensitive)
  and `multi_line`. Unicode mode is always on unless a user writes `(?-u)`.
- The syntax is whatever a user writes in `search` with `mode: "regex"` or in
  `history` `pickaxe`: the contract (`docs/CONTRACT.md`, `tools-v2.json`) says only
  "regex: matched line by line", so the promise is the `regex` crate's syntax as it is.
  The reference's tests use `\s \d \w \b`, classes, `(?i)`, `(?x)`, `\x63`, `\u{63}`,
  `[[:alpha:]]`, `\b{start}`/`\b{end}`, `(?P<name>..)`, `(?-u:\x65)`, the Kelvin sign
  under case folding, and a list of malformed patterns that must be refused.
- The search planner (`src/text/plan.rs`) does **not** use the regex parser: it reads
  the pattern text itself and gives up on what it does not know. It needs nothing from
  this crate. `parse` and `lower` are public all the same, and a planner written on
  `lower` could require more (it would see through `\x63`, `(?x)` and `[[:alpha:]]`).
- The schema patterns of `tools-v2.json` (11 of them) are anchored ASCII classes with
  counted repetitions up to `{64}`.

## Done

- `parse.rs`: the regex-syntax 0.8 parser, ported construct by construct (including how
  spaces are skipped under `x`), to the public tree in `ast.rs`. No recursion: open
  groups and open classes are on explicit stacks.
- `hir.rs`: flags applied (`i m s U u R`), classes resolved to sets, `^ $ \b` resolved to
  one of 18 assertions. Public as `Hir` / `Lowered`.
- `class.rs`: sets of code points as sorted ranges; union, intersection, difference,
  symmetric difference, negation, simple case folding.
- `unicode.rs` + `tables.rs`: `\d \s \w`, `\b`, `\p{..}` for every general category
  and script, `Alphabetic`, `Lowercase`, `Uppercase`, `White_Space`, `Any`, `ASCII`,
  `Assigned`; simple case folding. Unicode 16.0.0, the reference's version.
- `compile.rs`: Thompson construction, the same shapes as regex-automata (in
  particular `(e+)?` for `e*` when `e` can match the empty string, which decides
  `(|a)*`).
- `vm.rs`: Pike VM, leftmost-first, at most one thread per instruction, so
  `O(instructions × text)` time and `O(instructions)` memory. No captures. Skips ahead
  by first byte when no thread is alive.
- `error.rs`: the `regex` crate's error text, with the pattern and the carets.
- Limits (`Config`): pattern 65,536 bytes, nesting 250 (the `regex` crate's default,
  counted the same way), program 20,000 instructions. All are errors.
- 37 tests, `cargo test -p exo_regex` clean, `cargo clippy --all-targets` clean (seven
  style lints are allowed in `lib.rs` because the conventions ask for that style).

## Not done

- Not compiled by Rattle; no contracts, `specs/` and `proofs/` are empty.
- Capture groups in results, replace, split, regex sets, `bytes::Regex`: the server
  uses none.
- The Unicode properties listed under "Differences".
- No literal prefilter beyond the first byte and no DFA. See "Speed".

## Public API

```
pub struct Regex;                      // Clone, Debug
  Regex::new(pattern: &str) -> Result<Regex, Error>
  Regex::with_config(pattern: &str, config: &Config) -> Result<Regex, Error>
  as_str(&self) -> &str
  program_len(&self) -> usize
  is_match(&self, text: &str) -> bool
  find<'h>(&self, text: &'h str) -> Option<Match<'h>>
  find_at<'h>(&self, text: &'h str, start: usize) -> Option<Match<'h>>
  find_iter<'r, 'h>(&'r self, text: &'h str) -> Matches<'r, 'h>   // Iterator<Item = Match<'h>>
  is_match_with(&self, &mut Scratch, text) / find_at_with(&self, &mut Scratch, text, start)
pub struct Match<'h>;                  // start() end() range() len() is_empty() as_str()
pub struct Scratch;                    // reusable working memory: Scratch::new()
pub struct RegexBuilder;               // new(pattern), case_insensitive, multi_line,
                                       // dot_matches_new_line, swap_greed, ignore_whitespace,
                                       // unicode, crlf, nest_limit, program_limit,
                                       // pattern_limit, build()
pub struct Config { case_insensitive, multi_line, dot_matches_new_line, swap_greed, unicode,
                    crlf, ignore_whitespace, nest_limit, pattern_limit, program_limit }
pub fn escape(text: &str) -> String
pub struct Error;                      // kind() span() message(); Display as the regex crate
pub enum ErrorKind { .. }

pub fn parse(pattern) / parse_with(pattern, &Config) -> Result<Ast, Error>
pub mod ast { Ast, Literal, Span, Group, Repetition, ClassBracketed, ClassSetNode, .. }
pub fn lower(pattern) / lower_with(pattern, &Config) -> Result<Lowered, Error>
pub struct Lowered { hir: Hir, classes: Vec<ClassSet> }
pub enum Hir { Empty, Char(char), Class(usize), Look(Look), Repeat{..}, Capture{..},
               Concat(Vec<Hir>), Alt(Vec<Hir>) }
pub struct ClassSet;                   // ranges() contains() union() intersect() negate() ..
pub fn case_fold_partners(c: char) -> Vec<char>
pub fn is_word / is_word_ascii / is_alphabetic / is_alphanumeric / is_whitespace (c) -> bool
pub fn general_category(c: char) -> &'static str
pub fn is_meta_character / is_escapeable_character (c) -> bool
pub const UNICODE_VERSION, MAX_CODE_POINT, DEFAULT_{NEST,PATTERN,PROGRAM}_LIMIT
```

`find_at` on a `start` past the end or inside a character returns `None`; the `regex`
crate panics on the first.

## Differences from the `regex` crate

Checked by `tools/differential` (see below): on every pattern both accept, the matches
are the same. The differences are in what is accepted.

1. **Unicode properties without a table.** `\p{..}` knows general categories, scripts
   and four boolean properties. These are `Unicode property not found` here and work
   there: the other boolean properties (`Emoji`, `Cased`, `Changes_When_Casemapped`,
   `XID_Start`, about 60 in all), `Script_Extensions` (`scx=`), `Age`, and the three
   segmentation properties (`gcb=`, `wb=`, `sb=`). 678 of 4,834 name forms tried.
   `src/text/fold.rs` uses `\p{Changes_When_Casemapped}` in one test: port that test
   with `case_fold_partners` instead.
2. **Size limits.** The `regex` crate limits the compiled NFA to 10 MiB; this crate
   limits instructions to 20,000. `a{20001}` compiles there and not here; `\w{1000}`
   and `(\w+\s+){500}` compile here and not there (a Unicode class costs one
   instruction here and a UTF-8 automaton there). The text of that one error differs:
   "Compiled regex exceeds size limit of 20000 instructions."
3. **Pattern length.** Over 65,536 bytes is `PatternTooLong`; no such limit there. The
   server refuses queries over 4,096 bytes before either engine sees them.
4. **`(?-u:\xC3\xA9)`.** Two byte escapes that together are valid UTF-8 are accepted
   there; here each byte over `\x7F` under `(?-u)` is "pattern can match invalid UTF-8".
5. **Group names** may hold letters and digits of Unicode 16 here; there, of the
   standard library's Unicode version (they differ on 17,505 code points with this
   toolchain).
6. **Nest limit errors** are reported at the place the limit is passed, while reading;
   there, after a pattern has parsed. A pattern with a syntax error beyond its 250th
   level gets the nest limit error here. The limit itself is the same (tested at
   249/250/251 for groups, classes, class operators, repetitions and alternations).
7. No captures, so no `captures`, `replace` and so on; `Regex::new` otherwise takes the
   same patterns.

Not differences, though they may look like ones: `$` does not match before a final
`\n` without `m`; `\d \s \w \b` are Unicode's; `(?i)` is simple case folding (`K` and
the Kelvin sign, `s` and `ſ`, but not `i` and `ı`, nor `ß` and `ss`); an empty class
`[a&&b]` compiles and matches nothing; `\<` and `\>` are word boundaries.

## How the tests were made

- `src/tests/cases.rs` (generated): 1,585 pattern/text/matches rows and 95 error
  texts, computed by the `regex` crate with `tools/differential` (`mktable cases|errors|hays
  patterns.txt`). The patterns are `tools/differential/patterns.txt`: every construct
  of the syntax, the reference's test patterns, the schema patterns. Each valid
  pattern is run with no flags and with the server's flags (`i`, `m`).
- `tools/differential` `random`: random expressions and random noise against the
  `regex` crate: 234,972 patterns compiled by both, 166,480 refused by both with the
  same text but for the size limit, 6,007,800 texts with equal `find_iter`,
  `is_match` and `find_at` at every offset. No difference.
- `tools/differential` `unicode`: every class by name over all 1,112,064 scalar
  values, the folding of every character, and the nest limit.
- `tools/unicode_tables` writes `src/tables.rs` from regex-syntax's tables
  (`cargo run --release -- <regex-syntax>/src/unicode_tables > src/tables.rs`); the
  output is reproduced byte for byte.
- The tools are Cargo projects of their own, outside the workspace, and need the
  `regex` crates; nothing in the build depends on them. Delete the folder if that is
  unwelcome: the tables and the cases are checked in.
- By hand: the reference's own tests (`patterns_compile_per_mode`, the line rules of
  `verify.rs`, `match_message`, the audit tests' pattern lists, the schema patterns),
  pathological patterns on 20,000 characters, limits, hostile input, the API.

## Speed

These historical timings used the original search source. The benchmark now uses
`exo_search/src/hits.rs` and fixed examples, so its times are not directly comparable.

A Pike VM is slower than the `regex` crate's lazy DFA. On 1 MiB of Rust source, line
by line as `verify.rs` does (release build): `price` 1.7 ms against 0.8 ms; `fn\s+\w+\(`
1.8 against 1.0; `[a-z]+_[a-z]+_[a-z]+` 12 against 1.4; `.*x.*y.*z` 23 against 1.4. Over
the whole text with `find_at` the `regex` crate's literal search is 10 to 30 times
faster. If search gets slow, the first thing to add is a literal prefilter for
`Literal` and `Words` mode (an escaped literal is a substring search plus folding).
`is_match_with` and `find_at_with` avoid an allocation per call: use them per line.

## Stack

Parsing does not recurse. Lowering and compiling recurse once per level of nesting, at
most 250 levels. Measured need for the deepest patterns: 403 KiB in a debug build, 67 KiB
in a release build.

## std APIs

All used APIs were found in Rattle's library: `char::{from_u32, len_utf8, to_digit,
is_ascii*}`, `u8::to_ascii_lowercase`, `str::{chars, as_bytes, len, get, ends_with,
contains}`, `Vec::{push, pop, get, get_mut, last, last_mut, first, clear, truncate,
resize, extend_from_slice, to_vec, with_capacity}`, `slice::sort_unstable`,
`String::{push, push_str, pop, as_str}`, `Option::{take, copied}`, `u32::{checked_*,
wrapping_*, saturating_sub, min, max}`, `mem::{swap, replace}`, `fmt::Display`,
`std::error::Error`, `Iterator` (implemented for `Matches`). Not checked beyond a grep
for the name: `matches!`, `format!` with inline arguments, `sort_unstable` on tuples
(the loose order of the dialect), `str::get` with a `Range<usize>`.

Written here instead of taken from std: UTF-8 decoding forwards and backwards
(`vm.rs`), binary search (`class.rs`, `unicode.rs`), `str::lines` (`error.rs`), and
`char::is_alphabetic`/`is_alphanumeric`/`is_whitespace` (from the tables, so that the
answer does not depend on the library's Unicode version). The tests use `std::time`.

## Size and where to split

3,589 lines of code in nine files (4,321 with comments), 1,225 lines of tables, 3,227
lines of tests of which 1,722 are generated. Over the thousand-line guide; the clean
cuts, in order:

1. `exo_unicode`: `tables.rs`, `unicode.rs`, `class.rs` (1,850 lines, 1,225 of them
   data). `exo_text` needs the same folding for the trigram index.
2. `exo_regex_syntax`: `ast.rs`, `parse.rs`, `error.rs` (2,170 lines). What a planner
   depends on.
3. `exo_regex`: `hir.rs`, `compile.rs`, `vm.rs`, `lib.rs` (1,530 lines).

## Properties worth proving first

1. **No panic, bounded work in the matcher** (`vm::search`): every index is in range,
   and each of at most `len + 1` steps does `O(instructions)` work because a thread
   list holds each instruction at most once (`Threads::insert` only after
   `!contains`). This is the linear-time guarantee and it is a loop invariant, not a
   semantic fact.
2. **Offsets**: a match `(start, end)` has `start <= end <= text.len()` and both on
   character boundaries, given a valid `&str`. Callers slice with them.
3. **`ClassSet` invariant**: after every operation the ranges are sorted, disjoint and
   not adjacent; and `contains` agrees with the set-theoretic definition of union,
   intersection, difference and negation. Small, self-contained, and everything
   above leans on it.
4. **The parser terminates without recursion and its trees are bounded**: every node
   has height at most `nest_limit`, which is what makes the recursion in `hir.rs` and
   `compile.rs` safe; and the program has at most `program_limit` instructions.
5. **Table well-formedness**: the partitions start at 0 and are strictly increasing;
   case folding is symmetric and transitive (tested by enumeration today).
6. **`escape`**: `Regex::new(&escape(s))` succeeds and matches exactly `s`. This is
   what `Literal` and `Words` search rest on.
7. Further off: the VM against a declarative semantics of `Hir` (leftmost-first), which
   needs a specification of backtracking order. The differential tests stand in for
   it until then.
