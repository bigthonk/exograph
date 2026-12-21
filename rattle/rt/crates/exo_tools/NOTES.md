# exo_tools_rt

Native Rattle rewrite of `//rust/crates/exo_tools` (issue #10), the handlers of the
eight MCP tools: `search`, `read`, `symbol`, `map`, `history`, `links`, `note_append`
and `status`. The crate is named `exo_tools_rt` so the differential tests can link
the Rust-dialect twin beside it.

## What is native and what stays in the twin

The twin is 16,272 lines. Most of them read the index and the vault: `store`, `sync`,
`indexer`, `remote`, `drift`, `localtime`, and the bodies of `search`, `read`,
`symbol`, `map`, `history` and `links` that walk git objects and index rows. Issue #10
leaves that IO layer in the Rust-dialect crates, so it is not ported here.

This crate is the part of every handler that touches no IO. A call goes through
three stages (`src/lib.rt`):

1. `handle` (total and confined). It runs the tool's input schema (`schema.rt`, over
   the contract's schemas in `catalog.rt`), then the rules a schema cannot state
   (`rules.rt`), then the checks each tool makes on its arguments alone (`request.rt`).
   It returns a typed `Request` or the twin's error, with the same code, message and
   field.
2. `Executor::execute`. This reads the index: the IO shell, and the only part of a
   call left in the Rust dialect, as issue #10 allows. It takes and returns
   `exo_json_rt` values and returns `exo_mcp_rt::error::ToolError`. The trait method
   has no annotation; an impl that does IO marks its method `#[unconfined]` and
   `#[partial]`. In the tests the impl wraps the twin's `Tools::run`.
3. `fit::finish` (total). It cuts the answer to the contract's cap and prints it.

Also native, because they are pure and shared by the tools:

- cursors and base64url (`cursor.rt`),
- pages (`page.rt`),
- the plan of a search: which scopes a filter rules out (`plan.rt`),
- the error answer (`error.rt`).

JSON is held in an arena, `doc::Doc`: a `Vec` of nodes that refer to their children
by index. It is not a recursive type, so it is `Drop` and every walk over it is a
depth-bounded recursion with a size. The end of `lib.rt` converts between the arena
and `exo_json_rt` values (`from_value`, `from_map`, `to_value`), and reads a cursor
with `exo_json_rt::parse_bytes` and `exo_hash_rt::sha256_hex_prefix`. These are total
too.

## Dependencies

The library depends on the native `exo_json_rt`, `exo_hash_rt` and `exo_mcp_rt`, and
on no Rust-dialect crate. The twins `//rust/crates/exo_json`, `exo_mcp`, `exo_cli`,
`exo_config`, `exo_tools` and the rest are `test_deps` only: they are the references
of the differential tests, and the executor the tests plug in.

`exo_mcp_rt`'s crate root is `#![dialect(Rust)]`. Its `error.rt` module is plain and
`#[total]`, but a confined caller in another crate sees every one of its functions,
`Drop` included, as one that "may do any IO". This crate therefore uses
`exo_mcp_rt::error::ToolError` only as a type:
- `to_mcp` builds one with a struct literal;
- `run` takes the executor's error apart into its fields, so that it is never dropped
  in confined code;
- `error::mcp_text` prints those fields as `exo_mcp_rt`'s `to_json` prints them,
  with the same cut, over `exo_json_rt`.

`catalog.rt` is generated from `docs/contract/tools-v2.json`, with its `$ref`s
inlined. Each regex `pattern` of the contract is matched by hand in
`schema::matches`, and `schema::pattern_text` holds its source text. The test
`the_catalog_is_the_contract` prints the native catalog back as JSON Schema and
compares it, tool by tool, with `exo_mcp::Catalog::contract()`, annotations removed.
That test fails if the contract file changes without the catalog.

## Proved

`bazel build //rt/crates/exo_tools:exo_tools_rt` checks every contract. The crate is
`#![total]`, and nothing uses `proved = False`. There is no `#[unconfined]` or
`#[partial]` in the library. Every function, `run` included, is shown by the checker
to end and never panic, and to do no IO, with every index, cast and arithmetic step in
range. `run` calls the `Executor` trait method, so it is total relative to the impl
it is given; an impl that reads the index is the caller's, and it is `#[unconfined]`.

### Every tool handler is total

`handle` and everything it calls are total and confined: `schema::walk`,
`rules::check`, `request::request`, and the per-tool builders `read`, `symbol`, `map`,
`history`, `links`, `search` and `note_append`. On every input they end, do not
panic, and do no IO. The same holds for `fit::finish`, the cursor encoder and checker,
`page`, `plan`, and `ToolError::to_text`.

The recursions have sizes in `proofs/Invariants.antt`:

- the schema walk is mutually recursive, with measure `2*(33-depth)+1` for `walk`
  and `2*(33-depth)` for `walk_array` and `walk_object`. The helpers have
  `requires { depth ≤ 32 }`. `walk` returns an `internal` error past depth 32,
  because a helper at depth 32 calls it at 33;
- the arena walks (`write_at`, `len_at`, `copy_at`, `sort_all`, and the cut's
  `longest_list`, `string_lens` and `shorten`) stop at `MAX_DEPTH` = 128.

### Validation rejects malformed arguments before any side effect

- `handle` is confined, so it cannot do IO. An argument is refused before anything
  has been read or written.
- `run` reaches `Executor::execute` only with the `Request` that `handle` returned.
- Request types hold their argument ranges as struct invariants (`ghost` fields), so
  no request outside these ranges can be built, even inside this crate:
  - `Page`: `1 ≤ limit ≤ 200`
  - `Span`: `1 ≤ first ≤ last`
  - `ReadRequest`: `1 ≤ max_lines ≤ 2000`
  - `SymbolRequest` and `LinksRequest`: `1 ≤ depth ≤ 5`
  - `MapRequest`: `200 ≤ budget_tokens ≤ 20000`

  A planted bug (a limit of 201 allowed) failed the contract check.
- The executor still gets the validated arguments as an `exo_json_rt::Map`, because
  the twin's executor reads them. Only the typed `Request` carries the proved ranges.

### Output size is bounded

- `fit::finish`:
  `ensures bounded { (text : List ℕ) → result ≡ Ok text → length text ≤ 262144 }`.
  An answer that leaves stage 3 is at most `ANSWER_MAX_BYTES` bytes of JSON. One that
  cannot be cut that far is the twin's `invalid_argument` on `arguments`.
- `ToolError::to_text`: `ensures bounded { length result ≤ 262144 }`. This is the
  error answer, cut as `exo_mcp::ToolError::to_json` cuts it.
- `error::capped`: `ensures bounded { length result ≤ 262144 }`. It passes an error
  answer through, or swaps one over the cap for a fixed `internal` error.
- `run`, which is what leaves the crate, returns JSON text and not a value:
  `ensures answer { (text : List ℕ) → result ≡ Some (Ok text) → length text ≤ 262144 }`
  and the same for `Some (Err text)`. An answer is `finish`'s text. A refusal is
  `to_text`'s. An executor error is printed by `error::mcp_text`, which ensures the
  same bound.
- `error::mcp_text`: `ensures bounded { length result ≤ 262144 }`.

### Smaller contracts

- `page`: `result.0 ≡ take limit (drop offset items)` and
  `result.1 ≡ ltb (offset + limit) (length items)`.
- `base64url_decode`: `None` for empty input, and for input whose length is 1 mod 4.
- `sextet_of`: `Some s` only for `s < 64`.
- `pow10`: `1 ≤ result`.
- `schema::walk_array` and `walk_object` require `depth ≤ 32`. Every call
  establishes this.

## Tests

`bazel test //rt/crates/exo_tools:exo_tools_rt_test` runs 19 tests.

Unit tests (`src/tests.rt`):

- doc printing against `exo_json`;
- float integers and rounding;
- base64url against the twin's encoder;
- a cursor the reference made;
- cursor scope checks;
- the heads digest against the twin's;
- pages against the twin's `support::page`;
- schema defaults and messages;
- the request each tool builds, including `links` trimming `/` from `path` as the
  twin does;
- search plans;
- the answer cut.

Differential tests (`src/differential.rt`), with test_deps on `//rust/crates/exo_tools`,
`exo_cli`, `exo_config`, `exo_git`, `exo_history`, `exo_json`, `exo_mcp` and
`exo_text`. The corpus is held in the twin's `exo_json` values. `src/tests.rt` moves
values and errors across the executor seam to and from `exo_json_rt` and `exo_mcp_rt`
through their JSON text, which both JSON crates print alike. The tests are:

- **Corpus.** It starts from 19 valid calls across the eight tools. For 48 member
  names (the schema's names and others), each member of each call is removed, then
  set to each of 84 hostile or borderline values and to 40 values at and just past
  the contract's limits. The limit values are:
  - path globs of 64 and 65 segments, some padded with empty and `.` segments;
  - strings at and past each `maxLength`;
  - arrays at and past each `maxItems`, including 51 observations, 51 relations,
    21 sources, and an observation text of 2,001 characters;
  - queries of 64 and 65 words, 65 case spellings of one word, and short Unicode
    and control strings.

  Nine more calls cover the `links` symbol refusals, `links` paths, and search plans
  with non-date `When` arguments. Another 28 try the word rules by mode, by case,
  and in history pickaxe. Then 6,000 random two-member changes are added. That makes
  about 119,000 calls.
- **`validation_agrees_with_exo_mcp_on_the_corpus`.** The native schema walk and rules
  against `exo_mcp`'s `validate_arguments` and `rules::check`. It compares the
  validated arguments or the error JSON, and requires more than 1,000 calls accepted
  and more than 1,000 refused. It also requires each of these refusals at least once:
  the 65-segment path glob, `maxLength`, `maxItems`, a repeated item, an enum, and a
  pattern.
- **`every_call_answers_as_the_twin_answers`.** It compares `crate::run`, whose executor
  is the twin, with the twin's pipeline (`exo_mcp` validation, then `Tools::run`) on
  a root on disk with two configured, unfetched repositories. Answers or errors must
  print alike. `status` answers name the session, so they are compared by their keys.
  `note_append` calls that pass validation are skipped, because they write and their
  answer holds a random id. The twin's executor reads each request again, so `run`
  alone would hide a refusal that `handle` missed. The test therefore also compares
  `handle`'s own verdict with the twin's. A refusal must print as the twin's. If
  `handle` accepts a call, the twin's executor may refuse an argument only with one
  of the checks listed under Open as executor-side (`EXECUTOR_CHECKS`). For each
  `search` call the twin answers, the native
  `plan::plan` is run, with dates judged by `exo_history`'s `WhenDate::parse` as the
  twin judges them. Its skipped scopes must equal the `skipped` list of the twin's
  answer. The test requires:
  - more than 5,000 calls compared;
  - more than 300 calls for each of the eight tools;
  - more than 150 plans compared (198 now);
  - at least 3 refusals by `handle` of repository kinds for a symbol subject;
  - more than 50 request-stage refusals by `handle`;
  - at least one executor-side argument refusal;
  - at least one word-rule refusal (too many words, or an empty query) by `handle`.
- **`note_append_refuses_as_the_twin_refuses`.** It covers those refusals.
- **`the_answer_cut_agrees_with_exo_cli`.** `fit::fit_or_size` against `exo_cli`'s
  fit, and `fit::finish` against what the twin's `Tools::run` makes of the same
  answer. That is either the cut text or the twin's refusal of an answer that cannot
  be cut far enough, and one case must be refused.
- **`an_executor_error_prints_as_exo_mcp_prints_it`.** `error::mcp_text` against the
  twin's `ToolError::to_json` on executor-style errors: `checksum`, `index`, and
  `candidates` and `reason` past the cap, where the cut shortens texts and drops
  candidates from the end. Changing the size step of that drop failed it.
- **`an_error_answer_prints_as_exo_mcp_prints_it`.** `ToolError::to_text` against
  `exo_mcp`'s `to_json`. It runs on every native refusal in the corpus, and on
  messages and fields past the cap with escapes and with `é`, `€` and `😀` (two,
  three and four bytes) at the cut. It also checks `capped` leaves each answer as it
  is.
- **`the_word_rules_agree_with_exo_text_at_their_bounds`.** It compares `handle`'s
  query verdict with `exo_text`'s `Pattern::expressions` in all three modes. Each
  query sits at a bound, so its verdict turns on one character:
  - 63 words plus two spellings that Rust folds together or apart, such as final
    sigma, `İ`, `ǅ`/`Ǆ`/`ǆ`, the Ohm and Kelvin signs, and `ẞ`;
  - 65 words joined by one candidate break, either C0, DEL, C1, U+0085, U+00A0,
    U+1680, U+2028, U+3000 or tab, or by a non-break (U+200B, U+FEFF, U+00AD);
  - a query made only of breaks.

  The test also asserts the verdict Rust gives for each case, so it cannot pass if
  both sides are wrong in the same way. Dropping C1 from the native word breaks
  failed it.
- **`the_catalog_is_the_contract`.** See above.

A one-character change to one rules message failed both corpus tests, so the corpus
reaches the rules.

## Open

- **Not proved: that the executor's answer is correct.** The executor is the twin's
  IO layer, so the answers to calls past validation are only tested, through the
  twin. The test root's repositories are unfetched, so those answers come mostly
  from the twin's handling of a repository with no index. Their content is not
  compared on real indexes; the twin's own tests cover that.
- **The executor is the only code that may do IO, panic or loop.** An impl that reads
  the index marks its method `#[unconfined]` and `#[partial]`. `run` is total for
  every impl that returns, and its text is bounded either way.
- **The search plan has no functional contract.** It is compared with the twin only
  on the 198 corpus calls that the twin answers, because the twin's `Plan` is
  private.
- **Left to the executor, as in the twin's call order:**
  - checks that need a regex engine, an anchor or vault parser, or a date
    classifier: the validity of a `regex` query, the parse of an anchor string, and
    the parse of the dates `since`, `until` and `as_of`, which requests carry as text;
  - argument checks that the twin makes only after reading the config or the index,
    or that need a regex engine. The corpus reaches these argument refusals of the
    executor:
    - a cursor, checked against the heads;
    - `symbol` outline's path (glob or directory), checked after the config expands
      `repo`;
    - `map`'s `ref` without one repository, checked after the config parses `node`;
    - a query's regex, which `exo_search` compiles.

    Moving one of these into `handle` would change which error wins when a call has
    two faults.
  - every check that needs the index.

  The twin's query rules come from `exo_text`'s `Pattern::expressions`, applied
  before anything is opened. They are pure, so `handle` applies them in the same
  order, for `search` and for `history` op pickaxe:
  1. at most 4,096 bytes;
  2. in `words` mode, at most 64 different words, folded to lower case unless the
     search is case-sensitive;
  3. not empty.

  Word breaks and case folding use Rattle std's `char::is_whitespace` and
  `str::to_lowercase`. The tests compare them with Rust's at the characters
  listed under `the_word_rules_agree_with_exo_text_at_their_bounds`. Agreement on
  every other character depends on Rattle's Unicode tables. It is not proved here,
  and it is tested only where a verdict depends on it.

  The native crate does not depend on another stream's rt crate (`exo_regex_rt`), and
  `exo_regex` is Rust-dialect.
- **`to_text` difference from the twin.** If a body is still over the cap after its
  message and field are cut, `to_text` returns a fixed `internal` error. Only a code
  of about 256 KiB could cause that, and every code is a constant. The twin would
  return the oversized body.
- **No functional contracts** for:
  - the schema walk against the JSON Schema semantics;
  - the rules;
  - the plan;
  - the base64url round trip, which is a test.

  These have totality proofs plus the differential tests.

## Library gaps

Found while writing the crate, by searching Rattle's guide, `errors.md` and the std
sources for each failing goal:

- A trait method cannot be `#[partial]` unless it is `final`. The `Executor` method has
  no annotation, and each impl that does IO marks its own method `#[unconfined]` and
  `#[partial]`.
- A crate whose root is `#![dialect(Rust)]` (`exo_mcp_rt`) is unconfined to its
  callers, even in a plain `#[total]` module: calling its functions and dropping its
  values "may do any IO". See Dependencies for how this crate works around it.
- `for (k, v) in map.iter()` over an `exo_json_rt::Map` leaves a `loop-key-finite`
  goal (`MapIter`'s `remaining.at_most`). An index loop over `Map::entry(i)` does
  not, so the conversions use that.
- A hand-written loop over `char::escape_debug` leaves a `loop-c-finite` goal.
  `format!("{:?}", s)` passes, so the `symbol` kind message uses it.
- `while` loops need a hand-written invariant and measure. Every loop here is a `for`
  over a range or an iterator, with runtime guards, `get` in place of indexing, and
  saturating arithmetic. Sorting uses std's `sort_unstable`, and pages use
  `Vec::split_off` and `truncate`, whose take/drop contracts prove `page`.
- This crate has its own arena, printer and escaper, and hand matchers for the
  contract's 11 patterns. They were written when `exo_json` and `exo_regex` were
  Rust-dialect only. Moving stages 1 and 3 onto `exo_json_rt` values and
  `exo_regex_rt` is possible now, but it is not done here: this change moves only the
  dependencies at the crate's edges.
