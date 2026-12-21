# exo_syntax_rt

The native Rattle port of `exo_syntax` (`../../../rust/crates/exo_syntax`, the
Rust-dialect twin): `.rt` sources with contracts, AnTT twins in `specs/`, invariants
and answers in `proofs/`. Issue #10, the exo_syntax stream. The Bazel target and crate
name is `exo_syntax_rt`, so that its tests link the twin `//rust/crates/exo_syntax`
beside it.

Status (2026-12-21): the pure core (limits, text helpers, routes, gRPC names,
signatures, kinds) and, since the first follow-up, the rows (`Sym`, `Ref`, `Api`,
`Extracted`, `Error`), `out.rs` (`Out`: scopes, caps, docs, row order), `extract`,
`extract_capped` and the Python scanner are ported, and since the second follow-up
`brace.rs` (what the languages with brackets share) and the Go scanner, since the third
the Java scanner, since the fourth the C# scanner, since the fifth the C scanner,
since the sixth the C++ scanner, since the seventh the Ruby scanner, since the eighth
the Rust scanner, since the ninth `iface` (OpenAPI documents and `.proto` files),
with the JSON reader of `npm.rs` and the line helpers of `pypi.rs`, since the tenth
the manifest readers (`manifest`, `Dep`: `Cargo.toml` with its TOML reader,
`package.json`, `go.mod`, `pyproject.toml`, `requirements*.txt`, `setup.cfg`,
`pom.xml`, `*.csproj`, `Gemfile`, `*.gemspec`) and `Error`'s `Display`, and since the
eleventh the JavaScript, TypeScript and TSX scanners: the whole of the twin's library
is ported, and every language of the twin is extracted. `bazel build
//rt/crates/exo_syntax:exo_syntax_rt` proves every function, with no `proved = False`,
no `unproved` module and no axiom, and `bazel test
//rt/crates/exo_syntax:exo_syntax_rt_test` passes 61 tests, 51 of them differential.

## Public API

```rust
pub fn extract(language: &str, source: &[u8]) -> Result<Extracted, Error>;
pub fn extract_capped(language: &str, source: &[u8], max_syms: usize, max_refs: usize)
    -> Result<Extracted, Error>;
pub struct Extracted { syms: Vec<Sym>, refs: Vec<Ref>, apis: Vec<Api>, partial: bool }
pub struct Sym { .. }   pub struct Ref { .. }   pub struct Api { .. }   // the twin's fields
pub enum Error { UnknownLanguage, Unsupported(&'static str), NotUtf8, TooLarge,
                 NestsTooDeep, LongLines }
pub const LANGUAGES: [&str; 11];   // the reference's parser names
pub const SUPPORTED: [&str; 11];   // all eleven of LANGUAGES, as in the twin
pub const MAX_NAME_BYTES, MAX_QNAME_BYTES, MAX_SYMS_PER_FILE, MAX_REFS_PER_FILE;
pub fn nests_too_deep(src: &[u8]) -> bool;
pub fn has_very_long_lines(src: &[u8]) -> bool;
pub fn signature_text(raw: &str) -> String;
pub fn normalized_route(raw: &str) -> Option<String>;
pub fn route_is_specific(route: &str) -> bool;
pub fn routes_match(a: &str, b: &str) -> bool;
pub fn grpc_method(literal: &str) -> bool;
pub fn manifest_kind(path: &str) -> Option<&'static str>;
pub fn manifest(path: &str, source: &[u8]) -> Result<Vec<Dep>, Error>;
pub struct Dep { .. }   // the twin's fields
pub const MAX_DEPS_PER_FILE, MAX_FIELD_BYTES, MAX_MANIFEST_NESTING;
pub fn iface(path: &str, bytes: &[u8]) -> (Vec<Api>, Vec<Ref>);
pub enum SymKind { .. }   // as_str, is_container
pub enum RefKind { .. }   // as_str
pub const MAX_PARSE_BYTES, MAX_NESTING, MAX_LINE_BYTES, MAX_MEAN_LINE_BYTES,
          MEAN_LINE_MIN_BYTES, MAX_SIGNATURE_BYTES;
```

Each has the twin's name, signature and behaviour, and `Error` implements `Display`
with the twin's texts. Crate-internal helpers ported with
them: `text.rt` (`at`, `sub`, `char_len`, `ws_len`, `lower`, `eq_ignore_case`,
`is_name_byte`, `is_name_start`, `count_le`, `trim`, and for the scanners `string_of`,
`push_bytes`, `push_compact`, `string_literal`, `replace_interpolations`), `route.rt`
(`http_method`, `normalize_route`, `is_grpc_method`, `is_client_call`,
`is_router_name`), `signature.rt` (`signature_of`), and for `iface` `npm.rt` (the JSON
reader: `read`, `last`, and `key_order` with `key_line` for the twin's `Index`),
`pypi.rt` (`lines_of`, `trim_start`, `find`, `contains`, and `find_byte` for the
manifest readers) and
`manifest.rt` (`base_name`, `hex_digit`, `push_code`).

| File | Holds | Twin |
|---|---|---|
| `src/lib.rt` | the limits, `nests_too_deep`, `has_very_long_lines` | `lib.rs` |
| `src/text.rt` | bytes, white space, case, names, binary search, `trim` | `text.rs` |
| `src/signature.rt` | `signature_text` | `text.rs` (`signature_of`) |
| `src/route.rt` | routes, HTTP methods, gRPC names | `route.rs` |
| `src/model.rt` | `SymKind`, `RefKind` | `model.rs` |
| `src/manifest.rt` | `manifest_kind`, `manifest`, the TOML reader, `Cargo.toml`, and `hex_digit` and `push_code` for the JSON reader | `manifest.rs` |
| `src/model.rt` | also the rows `Sym`, `Ref`, `Api`, `Dep`, `Extracted`, `Error` and its `Display` | `model.rs` |
| `src/out.rt` | `Out`: scopes, qualified names, docs, caps, the order of the rows | `out.rs` |
| `src/py_lex.rt` | the Python lexer: tokens, logical lines, comments | `py_lex.rs` |
| `src/py_scan.rt` | the Python scanner: blocks, definitions, extents, docs | `py_scan.rs` |
| `src/py_stmt.rt` | Python statements: imports, calls, annotations, f-strings, routes | `py_stmt.rs` |
| `src/brace.rt` | the brace languages' token, bracket pairing, comments, `Toks` lookups | `brace.rs` |
| `src/go_lex.rt` | the Go lexer: tokens, comments, the statement ends at line ends | `go_lex.rs` |
| `src/go_scan.rt` | the Go scanner: frames per bracket, declarations, the type reader | `go_scan.rs` |
| `src/java_lex.rt` | the Java lexer: tokens, comments, text blocks | `java_lex.rs` |
| `src/java_scan.rt` | the Java scanner: frames, members and statements, the type reader, routes | `java_scan.rs` |
| `src/cs_lex.rt` | the C# lexer: tokens, interpolated and raw strings, preprocessor lines | `cs_lex.rs` |
| `src/cs_scan.rt` | the C# scanner: frames, members, statements, patterns, the type reader | `cs_scan.rs` |
| `src/c_lex.rt` | the C lexer (and C++'s, with raw strings): tokens, preprocessor lines | `c_lex.rs` |
| `src/c_scan.rt` | the C scanner: frames, roles, specifiers and declarators, casts | `c_scan.rs` |
| `src/cpp_scan.rt` | the C++ scanner: names with scopes and template arguments, classes, templates, lambdas | `cpp_scan.rs` |
| `src/rb_lex.rt` | Ruby's lexer without state: names, operators, symbols, numbers, `%` literals, here documents | `rb_lex.rs` |
| `src/rb_scan.rt` | the Ruby scanner: one pass over the bytes with a stack of frames | `rb_scan.rs` |
| `src/rust_lex.rt` | the Rust lexer: nested comments, raw and byte strings, characters against lifetimes | `rust_lex.rs` |
| `src/rust_scan.rt` | the Rust scanner: frames per bracket, postfix chains, calls, attributes, macros, routes | `rust_scan.rs` |
| `src/rust_type.rt` | Rust paths, types and patterns, read ahead | `rust_type.rs` |
| `src/rust_item.rt` | Rust declarations: functions, data, traits, modules, `impl`, `use` | `rust_item.rs` |
| `src/iface.rt` | `iface`: OpenAPI in block YAML and in JSON, `.proto` services and imports | `iface.rs` |
| `src/npm.rt` | the JSON reader: members three levels deep, where each key stands; `package.json` | `npm.rs` |
| `src/pypi.rt` | lines, `trim_start`, byte search; PEP 508, `requirements*.txt`, `setup.cfg`, `pyproject.toml` | `pypi.rs` |
| `src/gomod.rt` | `go.mod` | `gomod.rs` |
| `src/xmlman.rt` | a flat XML reader; `pom.xml`, `*.csproj` | `xmlman.rs` |
| `src/gem.rt` | `Gemfile`, `*.gemspec` | `gem.rs` |
| `src/js_lex.rt` | the JavaScript lexer: regular expressions, templates, JSX, type parameters in TSX | `js_lex.rs` |
| `src/js_scan.rt` | the JavaScript scanner: frames, statements, expressions read by `value_end`, imports, classes, routes | `js_scan.rs` |
| `src/ts_scan.rt` | the TypeScript type reader and declarations, and the look ahead's memo | `ts_scan.rs` |
| `src/tests.rt` | the twin's cases, and differential tests of the core | `src/tests/*.rs` |
| `src/scan_tests.rt` | differential tests of `extract` (Rust dialect) | |
| `src/iface_tests.rt` | differential tests of `iface` (Rust dialect) | |
| `src/manifest_tests.rt` | differential tests of `manifest` (Rust dialect) | |
| `src/cases.rt` | every string literal of fifteen of the twin's test files (Rust dialect) | |
| `src/manifest_cases.rt` | every string literal of the twin's two manifest test files (Rust dialect) | |
| `src/fixtures/*.py`, `*.go`, `*.java`, `*.cs`, `*.c`, `*.h`, `*.cpp`, `*.hpp`, `*.rb`, `*.rs.txt`, `*.js`, `*.ts`, `*.tsx` | the twin's six Python, two Go, three Java, six C#, four C, four C++, four Ruby, five Rust, three JavaScript, three TypeScript and two TSX fixtures | `src/tests/fixtures` |
| `specs/*.antt` | the twins that contracts name, one file per source file | |
| `proofs/Invariants.antt` | the loop invariants, measures and recursion sizes | |
| `proofs/Lib.antt` | the default tactic, 7 lemmas, 4 answers | |

## What is proved

### The rows and the Python scanner

Every function of `out.rt`, `py_lex.rt`, `py_scan.rt`, `py_stmt.rt`, `extract` and
`extract_capped`, and the helpers they call, is `#[total]`: for any input it ends,
never panics, never indexes out of bounds, never overflows and never casts a number
that does not fit. That is the scanner's claim of bounded scanning:

- Every loop has a measure (`proofs/Invariants.antt`) that is a distance to a bound
  fixed when the loop starts: the input's length (`limit - i` in the lexer), a token
  range (`to - p`), the number of lines, comments or blocks, or the length of a list
  that only shrinks (`while let Some(_) = stack.pop()`). Each turn makes it smaller, so
  every loop stops, after at most that many turns.
- The one recursion, into the replacement fields of an f-string (`expression`,
  `string`, `fields`), is bounded by `MAX_FSTRING_DEPTH` (4): `fields` asks for a depth
  below it, `nested` gives a scanner one level deeper, and the sizes
  `3 * (5 - depth) + 2`, `+ 1` and `+ 0` go down on each of the three calls.
- The lexer's main loop moves forward on every turn (`forward`, whose `ensures` is
  `i < result`), so it takes at most one turn per byte.
- `close_of`, `find_op`, `find_word`, `header_colon` and `argument_end` have contracts:
  the result is at most the bound, and not before the start. The callers' measures
  rest on them.

### The Go scanner and `brace.rt`

Every function of `brace.rt`, `go_lex.rt` and `go_scan.rt` is `#[total]` as well, by
the same means:

- The lexer's main loop goes to `forward(i, next)`, one turn per byte at most; its
  inner loops (names, quoted and raw strings, numbers, comments) measure the bytes left.
- The scanner's main loop (`run`) goes forward on every token, and leaves a frame
  only by popping it (`step`, measure: the number of frames). Every inner loop walks a
  token range up to a closer that `mate_of` found (`close - p`), which `mate_of`'s
  `ensures` keeps within the token list. `entry_end` has a contract (the result is at
  most `close`, and not before `p`), on which every loop of the form
  `p = entry_end(p, ..) + 1` rests.
- The type reader recurses: `ty`, `signature`, `parameters`, `type_arguments`,
  `fields`, `field` and `interface` call each other, as do `type_end` and
  `bracket_shape`. Each passes on `depth + 1` and only after checking
  `depth ≤ MAX_DEPTH` (40), so the sizes `8 * (41 - depth) + k` (and
  `2 * (41 - depth) + k` for the second pair) go down on every call; `fields` calls
  `field` at the same depth with a size one smaller.
- `brace.rt`'s lookups answer "no" or the end past the last token, so no index is out
  of bounds; `mate_of` and `after_group` promise a result past `i`, which is what the
  callers' measures need.

The Go scanner is the first to take the paths of `Out` that Python does not: a method's
receiver is a virtual scope (`push_virtual_scope`), a handler named in a route
registration is looked up at the end (`Handler::Named`), and `enclose_refs` moves the
references of a signature into its function. The differential tests compare them.

`brace.rt` is ported whole; each of its lookups is compared through a scanner that
uses it: the Java scanner compares `is_close`, and the JavaScript and TypeScript
scanners `trailing_comment`.

### The Java scanner

Every function of `java_lex.rt` and `java_scan.rt` is `#[total]` as well:

- The lexer's main loop goes to `forward(i, next)`; names, strings, text blocks and
  comments measure the bytes left. Numbers are read by `go_lex::number`, as in the twin.
- The scanner's main loop (`run`) may stand still on a token while `step` clears
  `at_start` (a member or statement may start here, then not): the twin counts such
  turns and steps on after two. The measure is `3 * (n - i) + 2 - stalled`, with the
  invariant `stalled ≤ 2`; a turn that moves forward resets `stalled`, and one that
  does not adds one to it.
- The lists the loop keeps shrink or are walked once: `end_scopes` pops `ends`,
  `close_frames` pops `frames`, and `skip_from` moves `skip_at` along `skips`, which
  `skip` keeps in order with `Vec::insert` (measure: `length skips - skip_at`).
- The look-ahead functions have contracts that the loops stepping from one result to
  the next rest on: `ty` and `type_list` give a result not before the start,
  `type_args` a `Some` past it, and `after_annotations` one not before the start
  (`p ≤ result`) and, when it moved, at most one past the last token
  (`p < result → result ≤ n + 1`). Where a loop needs more, it brings the token count in with
  a guard (below). `larger(a, b)` (at least both) keeps a result from going back.
- The type reader recurses: `ty` and `type_args` call each other with `depth + 1`, and
  only below `MAX_DEPTH` (40), so the sizes `2 * (41 - depth) + 1` and `2 * (41 - depth)`
  go down on every call.
- `brace.rt`'s lookups gained `ensures` that the Java scanner's loops need: `kind` is
  `NO_KIND` past the end, and a `true` from `is_punct`, `is_open`, `is_close`,
  `is_ident`, `is_word`, `is_semi` or `is_pair` means the token is in the list;
  `after_group` is at most one past the last token.

### The C# scanner

Every function of `cs_lex.rt` and `cs_scan.rt` is `#[total]` as well:

- The lexer keeps a stack of modes (the text of an interpolated string, or a hole in
  it). Its main loop goes forward on every turn: a string that is not closed may end
  at a line end without reading it, and then the same turn reads the line end. The
  text of a string, raw strings, verbatim strings and runs of `{` or `"` (`run_of`:
  at least one, no more than are left) measure the bytes left.
- The scanner is built as the Java one: the same stall counter in `run`, the same
  lists that shrink or are walked once (`ends`, `frames`, `skips`, and `bodies`, kept
  in order with `Vec::insert`), and `directives_before`, `toks_before` and `begin`
  walk the preprocessor lines and tokens by binary search or once.
- The type reader's recursion is not bounded by its depth: `ty_with`, `core` and
  `type_args` pass on `depth + 1`, but `emit_core` starts again at depth 0 for the type
  arguments it records. Every call goes to a later token, or at the same token to a
  function lower in the order `ty`, `ty_with`, `core`, `emit_core`, `type_args`; so the
  sizes `8 * (usize::MAX - p) + rank` (ranks 6, 5, 4, 3, 2) go down on every call. The
  contracts this rests on: `ty` and `ty_strict` never go back, `type_args` and
  `generic_at` give a `Some` past their start, and the loops that call `ty` keep their
  token past the start (`p < e`).
- `brace.rt` gained `run_until`: the run of comments before a token that start before
  a byte (a C# declaration may start at the `#if` before its attributes).

### The C scanner

Every function of `c_lex.rt` and `c_scan.rt` is `#[total]` as well:

- The lexer's main loop goes to `forward(i, next)`. Every other loop (comments with
  their continued lines, preprocessor lines, raw strings, quoted literals, numbers)
  measures the bytes left. `lex_cpp`, C++'s lexer with raw strings, is here as well;
  the C++ scanner reads its tokens.
- The scanner's main loop takes one token a turn. `leave_scopes` and `close` pop their
  lists. The look ahead's loops count their steps to the twin's bounds (256 specifiers
  or pointers, 64 suffixes or parameters, 64 names and calls after a function's
  parameters, 4 extra names before a declarator's name, 8 attributes after `struct`,
  16 casts in a chain, 4,096 tokens in `signed_cast`), or walk forward to a limit. The declaration
  loop moves on by at least a token on every turn that goes on (`declarator`'s end is
  past its start, or the loop stops).
- The look ahead recurses: `specifiers` reads a type written with a macro
  (`mark_type`, `type_class`), which read specifiers and declarators again;
  `declarator` reads parameter lists (`params`, `params_ok`), which read specifiers.
  The twin bounds it by the depth (`MAX_DEPTH`, 40), which this port keeps. The proof
  uses positions: every call goes to a later token, or at the same token to a
  function lower in the order `mark_type`/`type_class` (rank 7), `declarator` (6),
  `declarator_in` (5), `params` (4), `params_in`/`params_ok` (3), `specifiers` (2); so
  the sizes `8 * (usize::MAX - p) + rank` go down on every call. The contracts this
  rests on: `specifiers` ends at or past its start, `skip_value` never goes back, and
  `tag` ends past its keyword.

### The C++ scanner

Every function of `cpp_scan.rt` is `#[total]` as well (it reads the tokens of
`c_lex.rt`'s `lex_cpp`):

- The main loop takes one token a turn; `leave_scopes` and `close` pop their lists. The
  look ahead's loops count their steps to the twin's bounds (256 template arguments,
  specifiers, pointers, bases or initialisers; 64 parts of a name, suffixes,
  parameters or `catch` handlers; 16 casts in a chain, words after a function's
  parameters or parts after `decltype(x)`; 512 tokens before a class's body; 1,024 or
  4,096 tokens in a group), or walk forward to a limit. The declaration loop moves on by at least a token on every turn that
  goes on.
- The look ahead recurses through seventeen functions: names with their template
  arguments (`path`, `mark_targs`, `tparams`), specifiers and the classes in them
  (`specifiers`, `tag`, `bases`), declarators and parameter lists (`declarator`,
  `declarator_in`, `func_suffix`, `params`, `params_in`, `params_ok`,
  `params_ok_in`), `requires` clauses (`constraint`, `requires_expr`) and types
  without a name (`mark_type`, `type_class`). As in the C scanner, every call goes to a
  later token, or at the same token to a lower rank: `mark_type` and `type_class` 7,
  `declarator` 6, `declarator_in` 5, `params` and `params_ok` 4, `func_suffix`,
  `params_in` and `params_ok_in` 3, `specifiers` and `constraint` 2, `tag`, `bases`,
  `mark_targs`, `tparams` and `requires_expr` 1, `path` 0; so the sizes
  `8 * (usize::MAX - p) + rank` go down on every call. The contracts this rests on:
  `targs_end` gives a `Some` past its `<` and before the limit, `targ_end`,
  `skip_value` and `skip_to_semi` never go back, `specifiers` ends at or past its
  start, `tag` past its keyword, `requires_expr` not before its `requires`, and a new
  declarator ends where it starts.

### The Ruby scanner

Every function of `rb_lex.rt` and `rb_scan.rt` is `#[total]` as well. Nothing recurses:
the twin reads Ruby in one pass over the bytes, with one stack of frames, and so does
the port.

- The main loop (`run`) keeps its place in a local that goes to `forward(i, pos)` after
  every turn, so it takes at most one turn per byte; the twin's own rule (a turn that
  reads nothing steps over a byte) is that same `forward`. Frames stop at `MAX_FRAMES`
  (10,000), as in the twin.
- Every other loop walks forward over the bytes to the end of the source (names,
  numbers, symbols, character literals, `%` literals, strings and their escapes, here
  documents and their words, comments, `=begin` blocks, the blanks after a name, a
  method's name and the names of `alias` and `undef`), or back down the frame stack or
  a line. A loop that pops frames or pending rows through a method that takes
  `&mut self` (`finish`, `pop_cmds`, `close_lost`, `end_kw`, `end_pending`) is also cut
  at the number of entries it started with: each turn pops one, so the cut never comes
  first.
- The contracts these rest on: `plus(i, k)` (the twin's `i + k`, saturating) is
  `i + k` when that fits and `usize::MAX` otherwise; `symbol_char` gives at most 4, and
  more than 0 only inside the source; `after_blanks` never goes back.

### The Rust scanner

Every function of `rust_lex.rt`, `rust_scan.rt`, `rust_type.rt` and `rust_item.rt` is
`#[total]` as well:

- The lexer's main loop moves forward on every turn (`forward`); its other loops walk
  forward over the bytes to the end of the source. The scanner's main loop (`run`)
  takes one token or more a turn; leaving groups pops the frame stack, and a loop that
  pops through `&mut self` (`run`'s last loop, `step`'s, `forget_refs`) is also cut at
  the number of entries it started with, which each turn lowers by one. Every other
  loop walks forward over the tokens to a group's end or to the end of the tokens,
  back to the first token, or counts to the twin's bound (6 modifiers or tokens, 8 calls of a
  route chain).
- The look ahead recurses in two groups. Types: `type_at`, `type_atom`, `type_list`,
  `array_type`, `type_path`, `bracketed_type_path`, `return_type`, `generic_args`,
  `expr_path`, `attribute` and `simple_calls` (an array's length or a constant
  argument reads its calls, which may hold a turbofish, so the twin's depth starts
  again at 0 there). Patterns: `pattern`, `pattern_path`, `pattern_list` and
  `pattern_fields`. In each group every call goes to a later token, or at the same
  token to a lower rank (`type_at` 2, `type_atom` 1, the rest 0; `pattern` 2,
  `pattern_path` 1, the lists 0), so the sizes `8 * (usize::MAX - p) + rank` go down on
  every call. The twin's `MAX_DEPTH` (48) is kept, and so are its rows; the proof does
  not use it.
- The contracts these rest on: `type_at`, `type_atom`, `type_path`,
  `bracketed_type_path`, `return_type`, `generic_args`, `skip_angles`, `type_prefix`,
  `pattern` and `default_argument` never go back; `expr_path` and `pattern_path` end
  past their start; `attribute` gives a `Some` past its `#`; `after_group` never goes
  back and ends past an opener; `argument_end` stays within its group.

### `iface` and the JSON reader

Every function of `iface.rt`, `npm.rt` and `pypi.rt` is `#[total]` too:

- `iface` reads YAML a line at a time (`lines_of` and two loops over the lines), JSON
  with `read`, and proto with a lexer and one loop over its tokens; nothing recurses.
  The proto lexer's loop moves forward on every turn: a word and a comment start past
  their first byte, and a string's content past its quote, so their inner loops
  (`start < i`, `i-initial ≤ i`, `content ≤ i`) leave the outer loop's index past where
  it was; so does a plain run in a JSON string (`string`'s inner loop).
- `read`'s main loop moves past a byte on every turn or returns, as the twin's does;
  the proof does not show that. It counts its turns and gives up after one more than
  the text has bytes, which is never reached, so the rows are the twin's. The twin's
  `MAX_JSON_DEPTH` (127 open brackets) is kept; the proof does not use it either.
- The contracts these rest on: `hex4` gives `Some` only with four bytes at `i` (and a
  value under 65,536); `hex_digit` a value under 16; `last` an index inside the list;
  `find_from` an index inside the text; `digits_end` never goes back. `key_line`'s
  binary search keeps `lo ≤ hi ≤ len`.
- Not claimed: that `key_order` sorts, or that `key_line` finds the first use at or
  after `from` (the differential tests check the lines).

### The manifest readers

Every function of `manifest.rt`, `npm.rt`, `pypi.rt`, `gomod.rt`, `xmlman.rt` and
`gem.rt` is `#[total]`, and nothing in them recurses:

- The line readers (`requirements`, `setup_cfg`, `go_mod`, `gemfile`, `gemspec`) walk
  forward over lines and bytes; `go_mod`'s inner loop keeps `pos ≤ end ≤ len`, so the
  next line starts past the last. `leading_strings` takes at most 8 strings and
  `attributes` at most 64 pairs, the twin's caps, which are their measures.
- The TOML reader's loops around calls that move it (`run`, `skip_inline`, `keys`,
  `string`, `array`) count their turns and give up after one more than the text has
  bytes. Each turn moves past a byte or ends the loop, as in the twin, so the cut-off
  is never reached; the proof does not show that. So does the XML reader's loop
  (`events`). `MAX_MANIFEST_NESTING`, `MAX_KEY_PARTS`, `MAX_EVENTS`, `MAX_STACK` and
  `MAX_BLOCKS` are kept as the twin keeps them; the proof uses none of them but
  `MAX_KEY_PARTS`, whose 8 is the measure of `emit`'s loop.
- `skip`'s inner loop over a comment keeps `i-initial ≤ i`, so the loop around it moves
  forward; the run of keys of one dependency in `cargo` keeps `k ≤ end`, and that of
  one package in `npm` keeps `k ≤ run < len`.
- Not claimed: which rows come out, that the order is sorted, or that the caps are
  kept (the differential tests check them).

### The JavaScript, TypeScript and TSX scanners

Every function of `js_lex.rt`, `js_scan.rt` and `ts_scan.rt` is `#[total]` as well. One
scanner reads the three languages (`scan(out, jsx, ts)`: JavaScript with JSX,
TypeScript, and TSX), as the twin's does.

- The lexer's main loop goes to `forward(i, next)` after every turn, so it takes at
  most one turn per byte; it keeps a stack of what it is inside (code, a template's
  text, a tag, a JSX element's children, angles) and does not recurse. Its other
  loops walk forward over the bytes to the end of the source or to a bound below it.
- The scanner's main loop (`run`) goes to `forward(i, next)` after each token. Leaving
  groups (`step`) pops a frame a turn and is also cut at the number of frames it
  started with; the scope ends and the pending bodies and return types are lists that
  each turn pops. `settle_references` walks up a reference's enclosing symbols at most
  as many steps as there are symbols. Every other loop walks forward over the tokens
  to a bound (a group's end, the limit `value_end` was given, the end of the tokens),
  or back to the first byte of a name, or binary-searches a sorted list.
- `statement`, `ts_statement` and `export` recurse (`declare` and `export` read the
  declaration after them with `statement`). `statement` (rank 2) calls `ts_statement`
  and `export` (rank 1) at the same token, and they call `statement` only at a later
  token, so the sizes `4 * (usize::MAX - i) + rank` go down on every call.
- The TypeScript type reader recurses through seventeen functions (`ty`, `conditional`,
  `simple`, `postfix`, `primary`, `primary_inner`, `named`, `type_args`,
  `type_params`, `params`, `try_params`, `tuple`, `object_type`, `type_member`,
  `signature_tail`, `try_signature_tail`, `try_type`). The twin bounds it with a depth
  field that `ty` and `primary` raise below `MAX_TYPE_DEPTH` (64); here the depth is an
  argument `d`, raised by the same two, and every other call goes at the same depth to
  a function of a lower rank (`conditional` 20, `primary_inner` 19, `named` 18,
  `simple` 17, `postfix` 16, `object_type` 15, `type_member` 14, `try_signature_tail`
  13, `signature_tail` 12, `tuple` 11, `type_args` 10, `type_params` 9, `try_params` 8,
  `params` 7, `try_type` 6, `primary` 5, `ty` 4), so the sizes `32 * (64 - d) + rank`
  go down on every call. The reader's loops measure against `usize::MAX`, which needs
  nothing about the tokens after an `&mut self` call.
- The contracts these rest on: `ty`, `conditional`, `simple`, `postfix`, `primary`,
  `primary_inner`, `named`, `type_args`, `type_params` and `import_type` never go back;
  `fail(at)` gives `at`; `after_string` never goes back; `larger` is at least both its
  arguments; and `forward(i, next)` is past `i`.

### Not claimed, for any scanner

A bound linear in the input. The Python scanner calls `find_op` from each statement,
so a line of many statements is read more than once, as in the twin; the bracket
scanners look ahead from member and statement starts over tokens the main loop reads
again. Nor is any claim made about which rows come out: that is what the differential
tests check, since an exact twin of a scanner in AnTT would be a second scanner.

### The core

Every function in `src/` but the tests is `#[total]`: it ends and never panics, so
every index is in bounds, no arithmetic overflows and every cast fits, for any input.
On top of that, these contracts state exactly what a function returns, as an AnTT
twin of the twin's algorithm:

- `nests_too_deep`: `result ≡ specs.nests 0 0 src` (`specs/Limits.antt`), the bracket
  and angle counts with ℕ's `-` for `saturating_sub`. The specs name the crate's
  constants (`types.MAX_NESTING` and the others), so a changed limit changes the spec. Both counts stay at most
  `MAX_NESTING` before each step, which the loop invariant carries, so `+ 1` needs no
  saturation; the twin's `saturating_add` never saturates either.
- `has_very_long_lines`: `result ≡ specs.long_lines src`: the scan of line lengths,
  the last line without `\n`, and the mean test written as the twin writes it.
- `routes_match` and `route_is_specific`: in terms of `specs.segments`, which is
  `str::split('/')` as a recursive definition (`specs/Route.antt`, `split_from`):
  `result ≡ all_match (segments a) (segments b)` and
  `result ≡ any_specific (segments route)`. The code splits as the twin does and
  compares the lists.
- `manifest_kind`: `specs.manifest_kind path`, the twin's ten rules over
  `base_name path` and `dir_name path`, each defined from the index after the last `/`
  (`specs/Manifest.antt`).
- `SymKind::as_str`, `SymKind::is_container`, `RefKind::as_str`: one clause per
  variant (`specs/SymKinds.antt`, `specs/RefKinds.antt`).
- `grpc_method` and `is_grpc_method`: `result ≡ specs.is_grpc_method literal`, the
  twin's steps as a chain of definitions: a leading `/`, the first `/` after it
  (`find2`), the last `.` of the service (`last_from`), every part of
  `split_from '.' package` an identifier (`is_ident`), and a capital first letter on
  the service and the method.
- `http_method`: the first of the eight methods that `eq_ignore_case` matches, in the
  twin's order.
- `find_byte` (`find2`, the first index of either byte) and `last_index_of`
  (`last_from`, the last index), `split` (`split_from`), `after_scheme` (what follows
  `http://` or `https://` in either case) and `has_blank_or_control` (`any_blank`: some
  index starts white space, a C0 control, DEL or a C1 control).
- `eq_ignore_case`, `ws_len` (Unicode `White_Space` by its UTF-8 bytes), `char_len`,
  `lower`, `is_name_byte`, `is_name_start`, `at`, `sub`: exact twins in
  `specs/Text.antt`.
- `count_le`: given `Sorted values`, the result `r` is at most `length values`, every
  value before `r` is at most `x`, and every value from `r` on is above `x`. That is
  the whole specification of a binary search; its invariant's preservation is the one
  goal answered by hand at length (`proofs/Lib.antt`).
- `signature_text`: at most 403 bytes (400, then `…`).
- `normalize_route`: a returned route starts with `/` (so it is not empty).

Each exact contract was checked against a planted bug: changing `"pom"` in
`manifest_kind`, a byte in `next_angles`, one disjunct of `segments_match`, a kind's
text, a kind's `is_container`, one byte of `find_byte` and the method's capital in
`is_grpc_method`, the C1 range of `blank_at` and the scheme of `after_scheme` each
made the build refuse that function. A planted bug in
`normalize_segment`, which has no exact contract, failed `same_texts_as_the_twin`.

## Open goals and properties not stated

No goal is open: the build proves every contract that is written. What follows is not
claimed:

- `normalized_route`, `normalize_route`: only totality and the leading `/`; its steps
  `after_scheme`, `find_byte` and `has_blank_or_control` have exact contracts, but
  `trim` and `normalize_segment` do not. The rest of the twin's doc comment (no query
  or fragment, every parameter written `{}`, no empty segment, no trailing slash) is
  not stated. An exact twin of `normalize_segment` needs fuel, since its inner loop
  skips a bracketed group, so the next turn's input is no sub-term of the list.
- `signature_text`: the length bound only. That the text has no white space but single
  spaces and no line end holds only for UTF-8 input, and the proof needs UTF-8 lemmas
  that relate a lead byte to its continuation bytes; not attempted.
- `trim`: totality only.
- `normalized_route` and `signature_text` turn bytes into a `String` with
  `String::from_utf8`, falling back to empty text as the twin's `string_of` does. That
  the fallback never happens for `&str` input is true but not proved.

## Deliberate differences from the twin

None in behaviour: like the twin, this crate extracts all eleven languages (`SUPPORTED`
is `LANGUAGES`, which the tests check, so `Error::Unsupported` no longer comes). The
differential tests check the rest. In the code of the scanners:

- Offsets that the twin casts with `as u32` go through `out::u32_of`, which gives
  `u32::MAX` for a number that does not fit. Contents over `MAX_PARSE_BYTES` (4 MiB)
  are refused before any scan, so it never saturates.
- Token offsets the twin writes as `i + 1`, `i + 2` or `p = end + 1` are
  `saturating_add` where the prover cannot see that the sum fits: they are token or
  byte indices, far below `usize::MAX`, so the sums are the twin's. A loop that the twin
  advances by `p += 1` after jumping to a bracket's mate advances by `saturating_add(1)`.
- The lexer reads bytes with `at` (0 past the end), where the twin indexes below its
  `limit`; both read the same bytes. After each step the main loop goes to
  `forward(i, next)`, which is `next` unless that does not move forward; every step
  returns an offset past `i`, so it is always `next`.
- Token kinds are `u8` constants (`py_lex::NAME`, ...) instead of an enum: comparing two
  values of a derived `PartialEq` of the crate's own enum leaves a goal that the
  derived impl ends (see the notes below). For the same reason `Out` compares
  `SymKind`, `ScopeKind` and `RefKind` by `match` (`is_function`, `ref_rank`).
- `Py` is read only: the twin's scanner holds `&mut Out` and the decorators read so
  far; here the rows (`out`) and the decorators (`decorated`) are arguments of the
  functions that change them. `After`'s variants are tuples instead of structs.
- `Out` keeps the api rows' notes as two lists (`api_starts`, `api_named`) instead of
  one list of pairs, and `finish` takes the struct apart and works on the parts.
- `resolve_virtual_parents` sorts pairs `(qname, id)` instead of ids with a closure that
  reads the symbols; the order is the same (`String`'s is the bytes', as `str`'s). Its
  binary search compares bytes (`bytes_below`).
- `is_client_verb`, `is_client_word` and `is_router_name` test their words with a chain
  of `||` instead of a loop over a constant array of `&str`; `is_client_call` keeps the
  parts as two lists of offsets.
- Small guards that the twin does not need, each of which never fires: `call` and
  `splat_first` also ask `first >= 2` before `first - 2`, `route_decorator` asks
  `open >= 2` before `open - 2` (the twin's caller passes `from >= 1`, so `open >= 2`),
  and `fields` stops its field at an unclosed quote instead of stepping past `to`.
- The Go scanner owns the `Out` while it runs (`go_scan::scan` takes it and gives it
  back) where the twin holds `&mut Out`. Its frame kinds are `u8` constants, like the
  token kinds, and `top` returns a copy of the innermost frame that `set_top` writes
  back, where the twin hands out `&mut Frame`. `step` and `run` pop frames directly,
  so that the measure (the number of frames) is plain.
- The type reader's depth checks are written where the recursion needs them, each
  without a change in behaviour: `bracket_shape` answers `None` at once from
  `MAX_DEPTH` on (its entries' `type_end` would be `None` there), `type_arguments` and
  `type_parameters` return at once past it (their `ty` would read nothing), and
  `signature` and `field` skip the calls that would read nothing.
- More small guards that never fire: `first_argument` asks `b > 0` before
  `comment_between(b - 1, ..)` (an argument's end is past its start), `length_calls`
  asks `q > 0` before `q - 1`, and `function` writes `p.max(1) - 1` as an `if`. Counts
  of type names in a `Shape` saturate where the twin adds.
- The Java scanner owns the `Out` as the Go scanner does. Its frame kinds and its
  `Head` are `u8` constants, and the twin's pair `head: (u32, Head)` is two fields
  (`head_at`, `head`). `go_lex::number` is `pub(crate)`, since the Java lexer shares it.
- Its loops bring the token count `n` into the loop with a guard that never fires
  (`q < n &&`, `if q >= n { break }`) where the twin's loop reads it only through the
  `Toks` lookups: an invariant may name only what the loop uses, and the lookups'
  `ensures` speak of the token list, which an `&mut self` call in the loop makes
  opaque. A look-ahead result is passed through `larger(p, ..)` where the twin knows
  it is not before `p`; and `run` advances past a skipped range with
  `forward(i, to)`, which is `to`, since every range ends past its start.
- `import` builds the path without its trailing dots and then adds `.*`, where the
  twin pops the dots off the `String`. `ty` and `creation` step past the last name
  with `saturating_add(1)`.
- The C# lexer's modes are one struct (`text`, then the fields of a text or of a hole)
  instead of an enum with two variants. A string that ends at a line end returns
  where it started, and the same turn of the main loop reads that line end, where the
  twin reads it on its next turn; the mode under a string is never a string, so the
  next turn would do the same. A preprocessor line steps over its `#` before the loop
  to the line end (the `#` is no line end).
- The C# scanner follows the Java port's patterns (frames and heads as `u8`
  constants, `top`/`set_top`, guards on `n`, `larger`, `forward(i, to)` in `run`), and
  its `Mode` is three `u8` constants. `partition_point` with a closure is a binary
  search of its own (`directives_before`, `toks_before`); `begin`'s run of comments is
  `Toks::run_until`. `ty_with` keeps the fields of the `Core` it read and builds the
  one it records with `first: p` (which `core` always gives), so that the size of
  `emit_core` is plain; `emit_core` also asks that the `<` of the arguments stands
  after the name, which it always does. A local function's `where` clauses are read
  while `e < limit` as well. The twin's loop ends there too: every opener inside the
  frame gets a mate no later than the frame's closer, so `after_group` of the
  parameters is at most the limit, and the token at the limit is a closer or the end,
  never a `where` (with brackets that do not pair, too:
  `class C { void M() { int F(int x } } ) where T : A` ends in the twin). The first
  `where` is stepped over before the loop to the clause's end. `after_string` returns
  `forward(i, q)`, which is `q`.
- The C scanner's frame kinds are `u8` constants as well (`K_NONE` for "no frame
  popped" in `close`), `top` returns a copy of the frame, and a role's flags are kept
  with `& FLAGS` (the twin's `& !ROLE`). The look ahead's depth is set back with
  `self.depth = saved` where the twin takes one off: every call in between leaves it
  as it found it, so both give the same. Some of the twin's `match` arms are functions
  of their own (`control` for `statement`'s keywords, `lone_type_declares` for
  `declaration`'s first test, `casts_before` for `cast`'s last one, `continued` for
  `define`'s escaped line end). `after_group` is read before the `&mut self` calls in
  `declaration`'s trailing loop, `tag` and `declarator_in`'s suffix loop, where the
  twin reads it after them; they do not change the tokens. `params_in` returns at
  once for an opener past the tokens (the twin's loop does not start there), and
  `params_ok` refuses one (as `is_closed` does). The loops over a preprocessor line's
  bytes test `p < text.len()` where the twin reads `at` (0 past the end, which none of
  them looks for), and `condition` steps over a name's first byte, or a number's,
  before the loop (it is a name byte). `client_url`'s `k == 0` guard and
  `signed_cast`'s `end > 0` never decide anything (`k` is past the `(`, and `end` past
  a token).
- The C++ scanner follows the C port (frame kinds as `u8` constants, `top` copies,
  `self.depth = saved`, `after_group` read before `&mut self` calls). Parts of the
  twin's functions are functions of their own: `decl_declares` (the tests in
  `declaration` before "It is a declaration", `false` where the twin returns),
  `decltype_call` (`decltype(x)::name(a)` in `ident`), `casts_before`, `continued`, and
  `scopes_to_dots` for the twin's `replace("::", ".")`. The twin's
  `tmpl: Option<(usize, u32, usize)>` is read into three locals, `kind == SymKind::Var`
  is a flag set with the kind, `params_memo.get` is an index after a length test, a
  `Def` in `defs` is copied out, changed and written back, and `text.insert(0, '~')`
  builds a new string. Guards that never fire: a path ends past its first token, so
  `specifiers`, `tag`, `bases`, `declarator_in` and `constraint` take its end only when
  it is past its start; `tag` keeps where the name starts instead of reading the
  path's `start` (the same token); `declaration` goes on to the next declarator only
  past the turn's first token (`k >= from`); `statement` asks `i < n` before `control`
  (a keyword is a token); and `declarator_in` takes `limit` when `func_suffix` gives
  less than its start, which it does only when it starts past the limit, and then it
  gives the limit.
- The Ruby scanner owns the `Out` as the others do, and its frames are `Copy`: where
  the twin keeps the name of a call (`full`, a `String`) in a frame, the port keeps
  where its parts are (`N_NAME`: the name; `N_DOTTED`: the receiver, compacted, `.`
  and the name) and builds the same text where the twin reads it (`full_text`). A
  receiver too long to be a row is a flag here, where the twin makes its `full` the
  text `?` and then tests the text; so `method` also takes a receiver that compacts to
  `?` (in `..\u{2028} ?.f`, a Unicode space and then `?`) as too long and drops the
  call, as the twin does (`same_rows_as_the_twin_on_unicode_space_before_a_receiver`).
  The
  twin's `&mut Frame` from `last_mut` is a copy that is written back; `kind_at` and
  `frame_at` read a frame below the top, which is always there (they give a top-level
  frame otherwise). The main loop sets the twin's `pos` from its own place at the top
  of each turn, where the twin's `pos` already is. Sums with offsets saturate
  (`plus`), `+= 1` on `u32` counts saturates (a literal's depth, `here_open`, a call's
  argument count, the scopes of `class A::B`, the depth of `def (expr)`, the names that
  `method_names` counts), and the twin's `as u32` is `u32_of`; none
  of them saturates within `MAX_PARSE_BYTES`. `symbol_char` keeps only the low byte of
  a character's code, which is all the twin's test reads: the low byte of
  `(code << 6) | (b & 0x3F)` is `((code & 3) << 6) | (b & 0x3F)`, so no shift loses
  bits. Loops over bytes test `p < len` where the twin reads `at` (0 past the end,
  which none of them looks for). `first_arg` reads the literal once, by `match`, where
  the twin borrows it twice; the rows are the same. Guards that never fire:
  `method_names` stops when its place passes the end or does not move, `class_head`
  stops when a name byte gives an empty name, and `see_comment` writes the frame back
  only when it is still there.
- The Rust scanner owns the `Out` too. Its frames are `Copy`, and the twin's `Shape`,
  `Last` and `Arm` are `u8` constants; the frame's callee (a `String` in the twin) is
  kept in `callees`, a list beside the frames that `push_frame` and `pop_frame` grow
  and shrink with them. `top` gives a copy of the frame on top (opening one when there
  is none, as the twin's does) and `set_top` writes it back; `code_ident` writes the
  frame a declaration stood in back by its index. The lexer's tokens are `brace.rt`'s,
  with `LIFETIME` added, and so is the pairing of brackets (the twin's is the same
  function). `routing_methods` gives the tokens of each method's name and its
  handler's last name (`NO_TOKEN` for none), found from the right; `first_argument`
  reads them backwards where the twin reverses its list. `whole_path_last` gives a
  token where the twin gives its text. `ExprPath` is taken apart where it is read.
  Sums with offsets saturate (`plus`), `+= 1` on `u32` counts saturates (a path's
  segments, the look ahead's depth, `skip_angles`'s depth, `impl_type_name`'s
  prefixes), and the twin's `as u32` is `u32_of`; none of them saturates within
  `MAX_PARSE_BYTES`. The twin's `for _ in 0..6` is a counted `while`. `generic_args`,
  `type_list`, `array_type`, `pattern_path`, `pattern_list` and `pattern_fields`
  return at once for a token past the end, where the twin reads nothing (and
  `generic_args` and `pattern_path` give the twin's `i + 1`). Guards that never fire:
  `doc_for` stops when an attribute's `[` does not stand before its `]`;
  `qualified_path` when `generic_args` does not end past its `<`; `type_path` returns
  its start when a name was read but `after` is not past it; `pattern` steps one token
  when `skip_angles` does not end past a `<`; `simple_calls` steps one token when the
  group after a macro or a call's `(` is not past the name; and `closure` stops at
  `q <= p` where the twin stops at `q == p` (`q` is never less). The loops over a
  path's segments stop when the next would pass its last one, where the twin steps
  past it and then stops.
- The JavaScript scanner owns the `Out` as the others do. Its frames are `Copy`, and the
  twin's `FrameKind`, `BodyKind` and the lexer's `Mode` are `u8` constants; `top` gives
  a copy of the innermost frame (a top-level frame when there is none, where the twin's
  pushes one) and `set_top` writes it back, pushing when the stack is empty, so a
  field set on the twin's fresh frame is kept the same way; `set_operand` and
  `set_at_start` are the twin's `self.top().operand = true` and `.at_start = ..`. The
  twin's `Value` is a `Copy` enum. The type reader's depth is the argument `d` where
  the twin keeps a field that `ty` and `primary` raise and lower around their call;
  every call between leaves the field as it found it, so both see the same depth at
  each call, and the memo's results (which do not record the depth) are the same.
  The memo is the twin's open-addressed table, with `(p as u64) & 0xffff_ffff` written
  as a remainder and its index guarded. `step`'s loop that leaves groups is also cut
  at the number of frames it started with, and `settle_references`' walk up the
  parents at the number of symbols; each turn pops a frame or moves to an earlier
  symbol, so the cuts never come first. The twin's `x.max(1) - 1` and `x.max(2) - 2`
  are `less1` and `less2`, its `as u32` is `u32_of`, and sums with token offsets
  saturate where the twin adds. Jumps that the twin takes to a token it found ahead
  go to `forward(q, next)` (the token itself, which is always past `q`).
  `signature_tail` reads `after_group` before the `&mut self` call to `params` where
  the twin reads it after (the tokens do not change). Guards that never fire:
  `statement` and `export` return at once when they do not start at a word (they
  always do); `import_type` gives at least its start (`after_group` of the `(` it has
  seen is past it); `ts_statement` reads the declaration after `declare` only past
  its own token; and `Memo::get` and `put` check the index of `vals` beside that of
  `keys` (the two have one length).

- `iface` keeps indexes where the twin keeps slices: `lines_of` gives each line's byte
  span, `last` and `distinct` give indexes into the members, the proto reader keeps
  the token of the package and of the open service, and its tokens' kind is a `u8`
  constant. `yaml_key` gives a copy of the key and whether nothing follows the colon,
  the twin the text after it, of which its callers only ask that. `KeyUse` holds
  `usize` offsets and the key order is a `Vec<usize>` (the twin: `u32`), since a cast
  from `u32` to `usize` is a goal; the twin's `Index` is that order with the text and
  the uses passed along (`key_order`, `key_line`), and its `partition_point` is
  written out as the same binary search. `hex4` reads four digits at once (the twin
  stops at the first that is not one; the string is refused either way), the pair of
  surrogates is joined by `(first - 0xD800) * 1024 + (second - 0xDC00)` (the twin's
  `<< 10` and `|`, the same number), and `push_code` asks `char::from_u32`, which
  refuses exactly the codes the twin's `str::from_utf8` of their encoding refuses.
  `trim_end` saturates where the twin subtracts and adds lengths that fit; the proto
  lexer saturates `i + 2` past an escape or a comment and `end + 1` past a string,
  where the twin adds. `is_object` is a `match` where the twin compares `Shape`s with
  the derived `==`. Offsets go
  through `u32_of`, which saturates where the twin's `as u32` would wrap: only past
  4 GiB of content, which `iface` does not refuse. Guards that never fire: `read`'s
  turn count, the index checks in `distinct`, `later_first` and `openapi_json`, and
  `hex_char`'s branch for a value past 15 (the twin indexes a table).

- The manifest readers keep indexes where the twin keeps references: `cargo`'s
  `Keyed` holds an entry's index (the twin the entry too), `cargo` and `pyproject`
  read a string or a line through `text_at`, `line_of` and `last_line_at`, which give
  nothing (or line 0 or 1) for an index past the end, and `string_at` gives an index.
  `go_mod`'s words and `lines_of`'s lines are spans; `leading_strings` gives copies.
  The TOML reader's loops that only scan bytes copy `src`, `i` and `line` into locals
  and write them back; `cut` and `close` pop where the twin truncates; `string` pushes
  the quote as code 34 or 39 (every caller is at a `"` or a `'`) where the twin casts
  it; offsets the twin adds with `+ 1`, `+ 3` or `+ len` are `saturating_add`.
  `keyed_order` compares at most 8 parts of two paths, where the twin goes on until
  both have run out: a dependency's name stands at index 3 at most, so both have by
  index 4. `npm`'s order is a `Vec<usize>` (the twin: `u32`). `unescape` calls
  `replace_all` once for each entity, where the twin loops over the five pairs;
  `Coordinates` are made by `coordinates(line)` (the twin derives `Default`), the open
  `PackageReference` is a struct, `OpenRef` (the twin: a tuple), and `close_to` pops
  where the twin truncates. `gemspec` takes its three markers from `marker(k)` (the
  twin loops over an array). Guards that never fire: the turn counts, the index checks
  of `text_at`, `last_line_at` and `cargo` (an entry's index, a name's part), and
  `cargo`'s step to `k + 1` should the keys of a dependency not include its first
  (they do: an entry is the same dependency as itself).

### The core

None in behaviour; the differential tests check it. In the code:

- `nests_too_deep` uses `+ 1` and an explicit `if depth > 0` instead of
  `saturating_add`/`saturating_sub` (see above). `normalize_segment` writes the
  twin's `saturating_add` on its `u32` depth as `if depth < u32::MAX`.
- `last_index_of` walks forward and keeps the last match; the twin walks back. The
  package's dotted parts are split first and then checked, where the twin checks each
  as it finds it; both stop at the first part that is no identifier.
- `route_is_specific` and `routes_match` build `Vec<Vec<u8>>` segments instead of
  `Vec<&[u8]>`, so the loop invariant of `split` is one list equation.
- `signature_text` checks that the separating space and the next character fit
  before pushing the space; the twin pushes the space, checks, and drops trailing
  spaces when cut. Both give the same bytes, since a space is only ever followed by a
  character or by the cut.
- `manifest_kind` finds the last `/` walking forward and keeping the last one; the twin
  walks back from the end. Its `ends_with`/`starts_with` are small functions over
  `same_bytes`, so their contracts are this crate's own.
- `trim` writes the twin's `for len in 1..=3` as three `if`s.

## Not ported

None of the twin's library: the JavaScript, TypeScript and TSX scanners were the last
of it.

The twin's own NOTES.md ("Where to split") would split the crate into
`exo_syntax_core` (`model`, `text`, `route`, `out`), one crate per language and
`exo_manifest`. Issue #10's streams kept each port in its own crate's folder, so this
crate grew in place; now that the ports are done the split is still the right one (a
proved build and test run reproves the whole crate after any edit: about 500 s for
the 36,267 lines of code here, with the standard library cached).

## Differential tests

`src/scan_tests.rt` compares `extract` and `extract_capped` with the twin's on the same
inputs: every field of every `sym`, `ref` and `api` row, `partial`, or the error. Every
input is read as a file of every ported language (C, C++, C#, Go, Java, JavaScript,
Python, Ruby, Rust, TSX and TypeScript), about 4,240,000 comparisons and 132.2 million
rows in all. A planted bug (an all-capitals name
made a `var`) failed three of them; another (a Go `const` made a `var`) failed five; a
third (a Java interface's constant made a field) failed five; a fourth (a C# enum
member made a field) failed four; a fifth (a C enumerator made a field) failed six; a
sixth (a C++ enumerator made a field) failed seven; a seventh (a Ruby `attr_reader`
field made a variable) failed seven; an eighth (a Rust struct's field made a
variable) failed ten; a ninth (a TypeScript enum member made a field) failed
thirteen; a tenth (taking out the Ruby fix for a receiver that compacts to `?`)
failed three, the JavaScript and TypeScript soup, the test of a Unicode space before a
receiver and the fuzz of all eleven languages.

- `same_rows_as_the_twin_on_its_fixtures_and_cases`, `..._on_the_middle_cases` and
  `..._on_the_later_cases` (the first third of the cases, the second and the third, so
  that each test stays within the harness's 60 s): the twin's six Python, two Go,
  three Java, six C#, four C, four C++, four Ruby, five Rust, three JavaScript, three
  TypeScript and two TSX fixtures (copied to
  `src/fixtures/`), each also with seven pairs of low caps; and each of the 4,470
  string literals of the twin's `python.rs`, `odd.rs`, `followup.rs`, `iface.rs`,
  `mod.rs`, `go.rs`, `java.rs`, `cs.rs`, `c.rs`, `cpp.rs`, `rb.rs`, `rust.rs`, `js.rs`,
  `ts.rs` and `tsx.rs` (sources, names and expected rows alike, in `src/cases.rt`,
  written by a script with a small Rust lexer; byte strings are left out), alone,
  between two definitions and inside a decorated method (Python), and between two
  functions and inside a method on a receiver (Go), and between two classes and inside
  an annotated method (Java, and C# with a doc comment and an attribute), and between
  two functions and inside a function with a doc comment (C), and after a namespace
  and inside a documented method of a class template with a base (C++), and after a
  `require` and a class and inside a method of a documented class with a superclass
  in a module (Ruby), and after a `use` and a struct and inside a documented method of
  a generic `impl` in a module (Rust), and after an import and a function and inside a
  decorated method of a documented class with a superclass (JavaScript), and after a
  type import and an interface and inside a method of a generic class that implements
  an interface in a namespace (TypeScript).
- `same_rows_as_the_twin_at_the_name_and_signature_caps`: names of 199 to 202 bytes in
  every place a name is a row (functions, classes, fields, methods, calls, imports,
  aliases, client URLs, routes), signatures whose collapsed text runs from just under to
  just over the 400-byte cut with one- to four-byte characters at the cut, and classes
  nested until their qualified names reach and pass 1,000 bytes; and the same in Go
  (imports and aliases, a struct, its field, a constant, a method on a receiver, calls,
  a route and a client URL, and signatures of functions and interface methods around
  the cut with one- to four-byte characters at it); and the same in Java (a package,
  imports, a class with a route prefix, its superclass, a constant, a field, a nested
  interface, a method with a route, calls, `new`, a client URL; type parameters,
  parameters of methods, constructors and records around the cut; classes nested past
  1,000 bytes of qualified name); and the same in C# (usings and aliases, a
  file-scoped namespace, a class and its base, a constant, a field, a property, a
  method with a route, calls, `new`, a client URL; type parameters and parameters of
  methods, constructors and records around the cut; nested classes); and the same in
  C (an include, macros with and without parameters, a struct and its field, an
  enumerator, a typedef, a variable, a function, calls with `.` and `->`, a client
  URL; parameters of functions and macros and a variable's value around the cut;
  structs nested past 1,000 bytes of qualified name); and the same in C++ (an include,
  a namespace, a class with a templated base, a field, a documented method and its
  qualified definition, a scoped enum and its enumerator, an alias, calls with `.`,
  `->`, `::` and template arguments, a client URL; parameters of methods and
  templates, a constructor's initialisers and a variable's value around the cut;
  namespaces and classes nested past 1,000 bytes of qualified name); and the same in
  Ruby (`require` and `require_relative`, a module, a documented class with a
  superclass and an `include`, an `attr_reader` field, a constant, a method, a
  one-line singleton method, calls alone, on a receiver and on a scoped constant, a
  client URL and a route; a superclass, a method's parameters, a one-line method's
  and a constant's value around the cut; modules and classes nested past 1,000 bytes
  of qualified name, and a `class A::B::...` path as long); and the same in Rust (a
  `use`, a module, a documented struct and its field, an enum's variant, a trait and
  its method, an `impl` with a constant and a method, calls of a name, a method, a
  path and a macro, a client URL, an axum route, a route attribute and a gRPC method
  name; a function's
  parameters, a tuple struct's fields, a constant's value and a function's bounds
  around the cut; modules nested past 1,000 bytes of qualified name).
- `same_rows_as_the_twin_at_the_javascript_and_typescript_caps`: the same caps in
  JavaScript and TypeScript, in a test of its own: names of 199 to 202 bytes in imports
  (default and renamed), a function, a class, its superclass, a field, a method, a
  static field with a type, calls alone and on `this`, an arrow bound to a name, an
  export list, an interface with a field and a method, a generic alias of a dotted
  type, an enum and its member, a namespace, a route, a client URL and
  `exports.name`; parameters of a function, a method, an arrow and an interface
  method, a superclass call and type parameters around the 400-byte cut, with one- to
  four-byte characters and white space at it; and namespaces and classes nested
  until their qualified names pass 1,000 bytes, and a dotted namespace name as long.
- `same_rows_as_the_twin_on_deep_and_wide_go`: the twin's own hostile Go inputs (3,000
  nested `[]*`, 2,000 nested structs, 1,500 nested brackets after a name, 5,000
  parameters, and a line of 3,000 calls that both refuse), and every kind of type
  (slice, pointer, map, channel, function, struct, interface, generic, qualified
  generic) nested 34 to 47 deep, around the type reader's `MAX_DEPTH` (40), in every
  place a type is read, with each input checked to be read and not refused.
- `same_rows_as_the_twin_on_deep_and_wide_java`: the twin's own hostile Java inputs
  (14 openers, from `(` to `new Object() { void m() {`, repeated 1,500 times, which is
  read, and 3,000 times, which may pass the bracket limit and then is refused by both;
  5,000 fields and 5,000 parameters), and six kinds of generic type (with wildcards,
  annotations, qualified names, arrays and several arguments) nested 34 to 47 deep,
  around `MAX_DEPTH` (40), in every place a type is read: bounds, `extends` and
  `implements`, fields, results, parameters and varargs, `throws`, locals, casts, `new`,
  `instanceof`, explicit type arguments and `catch`.
- `same_rows_as_the_twin_on_deep_and_wide_c_sharp`: the twin's own hostile C# inputs
  (25 openers, from `(` to `$"{$"`, `delegate*<`, `#if A` and `a?.`, repeated 1,500 and
  3,000 times: 47 of these 50 are read (the test asks for at least 47), and the
  other three are refused by both, as over the bracket limit; 5,000 fields and 5,000
  parameters), and seven kinds of
  type (generic, with two arguments, qualified and nullable, arrays, tuples, function
  pointers, `global::`) nested 34 to 47 deep, around `MAX_DEPTH` (40), in every place a
  type is read (bases, constraints, fields, properties, results, parameters, locals,
  casts, `new`, `is`, `as`, `typeof`, type arguments of a call, `catch`), each checked
  to be read and not refused.
- `same_rows_as_the_twin_on_deep_and_wide_c`: the twin's own hostile C inputs (25
  openers, from `(` to `int (*`, `typedef int (*(`, `({ `, `_Generic(x, T: ` and a
  string, repeated 1,500 and 3,000 times: 45 of these 50 are read (the test asks for
  at least 45), and the other five are refused by both, as over the bracket limit;
  the twin's 5,000 fields, macros and variables with casts; and 5,000 parameters, not
  in the twin's test), and
  six kinds of declarator (pointers, pointers to functions and to arrays, plain
  parentheses, `__cdecl`, `const` pointers to variadic functions) nested 34 to 47
  deep, around the look ahead's `MAX_DEPTH` (40), in every place one is read
  (declarations, typedefs, fields, parameters and parameters of parameters, casts,
  `sizeof`, compound literals), and parameter lists nested as deep, each checked to be
  read and not refused.
- `same_rows_as_the_twin_on_deep_and_wide_cpp`: the twin's own hostile C++ inputs (79
  openers, from `(` and `a<a<` to `template <class T, class U = a<`, `[&](int a) {
  return `, `requires (T a) {`, `R"(` and `noexcept(`, repeated 3,000 times with a
  line break after every tenth: 76 of them are read (the test asks for at least 76),
  and the other three are refused by both, as over the bracket limit; the twin's class
  of 3,000 fields and methods; its 400 nested template arguments, 4,000 comparisons and
  1,500 nested lambdas, as it writes them on one line, which both refuse as too long,
  and again with line breaks), and seven
  kinds of declarator (pointers, references to arrays, pointers to functions and to
  members, plain parentheses, `const` pointers to variadic functions, `noexcept`
  functions) nested 34 to 47 deep, around the look ahead's `MAX_DEPTH` (40), in every
  place one is read (declarations, aliases, fields, parameters and parameters of
  parameters, casts, `sizeof`, `static_cast`), and template arguments and parameter
  lists nested as deep, each checked to be read and not refused.
- `same_rows_as_the_twin_on_deep_and_wide_ruby`: the twin's own hostile Ruby inputs (58
  openers, from `(` and `foo do` to `"#{`, `<<~A` with an interpolation, two here
  documents on a line, `->(a = `, `class << self`, `?a ` and `end `, repeated 3,000 times
  with a line break after every tenth: 54 of them are read (the test asks for at least
  54), and the other four are refused by both, as over the nesting limit (`def f(a = (`
  by its brackets; `class << self`, `<<A, <<B` and `puts <<X` by the count of `<`
  that `nests_too_deep` keeps beside them); its class of
  5,000 constants, one-line methods and fields, and its 2,000 pairs of here documents
  with interpolations), and four constructs that `end` closes (`begin`, `if`, a `do`
  block, `def`) nested 9,998 to 10,002 deep, around the scanner's frame cap
  (`MAX_FRAMES`, 10,000), each checked to be read and not refused.
- `same_rows_as_the_twin_on_deep_and_wide_rust`: the twin's own hostile Rust inputs
  (`deep_nesting_does_not_overflow_the_stack`: 16 kinds of nesting as deep as content
  is read at all, one opener a line, from parentheses, calls, blocks, generics and
  slices to patterns, macros, `match` arms, closures, `use` lists, `else if` chains,
  `impl` blocks and generic bounds, and 2,000 nested modules; and the 300 nested
  modules of its other checks); six kinds of type (generic, tuple, array, function
  pointer, boxed closure, qualified generic) nested 8 to 52 deep, so that each crosses
  the look ahead's `MAX_DEPTH` (48; a level of generic arguments counts two or three
  towards it), with a type named at every level, in every place a type is read
  (parameters, results, locals, turbofish, casts, fields, aliases, `impl`, bounds);
  and six kinds of pattern (tuple, slice, tuple struct, struct, reference, `Some`)
  nested 40 to 52 deep, with a struct pattern at every level, in every place one is
  read (parameters, `let`, `match` arms, `if let`, closures); each checked to be read
  and not refused.
- `same_rows_as_the_twin_on_deep_and_wide_javascript`: the twin's own hostile JavaScript
  inputs (`deep_nesting_and_long_lists_are_bounded`) and more of their kind: 30
  openers, from `[`, `(`, `{a:` and `` `${ `` to `<A b={`, `class A { m() { return class B
  extends`, `a =>`, `x ? `, `a?.(`, `<>{`, `import(` and `require(`, repeated 3,000 times
  with a line break after every thirtieth: 29 of them are read (the test asks for at
  least 28), and the other is refused by both; 5,000
  declarators, 4,000 arrows in a row, a class of 3,000 documented methods, static
  fields and private fields, and 3,000 lines of imports, routes and `exports`; and
  JSX elements nested 1,500 deep, alone and in attributes, expressions and
  templates.
- `same_rows_as_the_twin_on_deep_and_wide_typescript`: the twin's own hostile
  TypeScript and TSX inputs (`deep_types_and_long_lists_are_bounded`,
  `deep_elements_and_odd_input_are_read_through`): ten kinds of type (generic,
  parenthesised, tuple, object, function, conditional, `keyof`, arrays of generics,
  template literal, mapped) nested 1,000 deep with a declaration after them; the same
  kinds nested 28 to 35 deep, around the reader's `MAX_TYPE_DEPTH` (64, two levels for
  most kinds), and `keyof`, `readonly`, `unique` and `keyof readonly` (one level each)
  nested 60 to 67 deep, around the cap in `primary`, in every place a type is read (an
  alias, type parameters and their bounds, `extends` of an interface and a class,
  `implements`, fields, methods, parameters, results, defaults of type parameters,
  type arguments of a call, `as`, `satisfies`, a field's type and an arrow's); eight
  openers that never close, 3,000 deep, after a value and after `type`; a union of
  20,000 members, an interface of 5,000 methods, 4,000 comparisons that each might
  open type arguments, and a declared namespace with an enum of 3,000 members; and
  seven TSX openers nested 1,500 deep.
- `same_rows_as_the_twin_on_every_prefix_of_the_fixtures` and eight more
  (`..._of_the_go_and_java_fixtures`, `..._of_the_middle_fixtures` (C#),
  `..._of_the_c_fixtures`, `..._of_the_cpp_fixtures`, `..._of_the_later_fixtures`
  (C++ and Ruby), `..._of_the_rust_fixtures`, `..._of_the_javascript_fixtures` and
  `..._of_the_typescript_fixtures`), split by cost so that each test stays within the
  harness's 60 s (the slowest takes about 33 s on the build host): every prefix and
  every suffix of each fixture (every fifth for those over 4,000 bytes), each read as
  all eleven languages.
- `same_rows_as_the_twin_on_cut_and_spliced_fixtures` and five more
  (`..._middle_fixtures`, `..._c_fixtures`, `..._later_fixtures`, `..._rust_fixtures`
  and `..._javascript_fixtures`): 300 random cuts, repeats and insertions of token
  soup (of the fixture's language) per fixture.
- `same_rows_as_the_twin_on_token_soup`: 6,000 random sequences, of 0 to 79 pieces
  each, drawn from 96 pieces of Python and of what breaks it (unclosed strings and brackets, f-strings with conversions and
  formats, decorators with routes, `\r`, form feeds, a byte order mark, U+2028), and
  6,000 from 110 pieces of Go (generics, conversions, composite literals, type
  switches, routes with methods, raw strings, unclosed comments), and 6,000 from 146
  pieces of Java (annotations with routes, generics and wildcards, lambdas, method
  references, anonymous classes, text blocks, records, enums with bodies, `catch`
  unions), and 6,000 from 179 pieces of C# (interpolated, verbatim and raw strings,
  preprocessor lines, attributes with routes, patterns, `switch` expressions, queries,
  tuples, pointers, properties, operators, constraints), and 6,000 from 185 pieces of
  C (preprocessor lines with continuations, specifiers and attributes, declarators
  with pointers to functions, old-style definitions, `extern "C"`, casts and compound
  literals, `sizeof`, `_Generic`, statement expressions, labels, prefixed strings and
  characters, client calls), and 6,000 from 217 pieces of C++ (namespaces, templates
  and their parameters, classes with bases and access labels, constructors with
  initialisers, operators, `requires` and concepts, attributes, lambdas, `new` and
  `delete`, the named casts, structured bindings, raw strings and user-defined
  literals, pointers to members), and 6,000 from 238 pieces of Ruby (definitions of
  every kind, `class << self`, one-line methods, `attr_*`, `include`, keywords as
  modifiers, blocks with `do` and braces, lambdas, symbols, character literals, strings
  with interpolations, `%` literals, regular expressions, here documents, `=begin`
  blocks, `__END__`, routes and client calls, and the commands that blanks decide:
  `foo -1`, `foo [1]`, `foo *a`, `foo /x/`, `foo ?a`), and 6,000 from 248 pieces of
  Rust (every kind of declaration and its modifiers, generics with bounds, defaults
  and `where`, attributes with routes, inner attributes, `use` lists, `match` arms and
  guards, closures, labels, turbofish and qualified paths, struct literals, casts
  before `<<` and `<=`, macros and `macro_rules!`, axum routes and client calls,
  lifetimes, raw, byte and C strings, bad escapes, nested comments), a tenth of them
  with random low caps.
- `same_rows_as_the_twin_on_javascript_and_typescript_soup`: 6,000 random sequences
  from 201 pieces of JavaScript and JSX (imports and exports of every form, `require`,
  classes with private and static members and blocks, generators, arrows, optional
  chains, regular expressions against division, templates with holes, tags,
  fragments, spreads and expressions in JSX, decorators, routes and client calls,
  unclosed comments, a shebang, U+2028), 6,000 from 84 pieces of TypeScript
  (interfaces, aliases, enums, namespaces, `declare`, `abstract`, modifiers, every
  kind of type, type parameters and arguments, `as`, `satisfies`, assertions,
  signatures without bodies, decorators with routes, type imports, `export =`), and
  6,000 of both together read as TSX; a tenth of them with random low caps. Read as
  Ruby, one of them (with `await \u{2028} ?.foo.bar(baz)` in it) showed the Ruby port's
  one difference from its twin, now fixed (see the next test).
- `same_rows_as_the_twin_on_unicode_space_before_a_receiver`: that soup, the input it
  came down to (`..\u{2028} ?.f`), the earlier note's `await   ?.foo.bar(baz)` (ASCII
  spaces, where the U+2028 was lost; both sides agree on it), and fifteen places a
  receiver can start (after `..`, `...`, `await`, `=`, `.`, `::`, `(`, a word or
  nothing) with each of fourteen Unicode spaces and four characters next to them
  (U+FEFF, U+200B, U+180E, U+2060) in it.
- `same_rows_as_the_twin_on_a_fuzz_of_all_eleven_languages`: 50,000 inputs. Half mix
  0 to 69 pieces drawn from all ten soups' lists, from Unicode spaces, controls and
  characters of one to four bytes, and from short tokens; the other half are 0 to 39
  short tokens of all the languages (`?`, `.`, `..`, `?.`, `&.`, `::`, brackets, quotes,
  `#{`, `${`, `/*`, keywords, names, Unicode spaces). About a quarter of either kind get
  one to four random byte edits (an insertion, a deletion or an overwrite), so some are
  not UTF-8. Each is read as the eleven languages, and a tenth again as one of them
  with random low caps. With the Ruby fix taken out it fails at once, read as Ruby,
  on a U+1680 at the end of a line and then `?.module` on the next.
- `same_errors_as_the_twin_at_the_limits`: text that is not UTF-8, nesting and lines at
  and over the limits, contents of 4 MiB and one byte more, and language names: all
  eleven are ported and agree (`SUPPORTED` and the tests' list are `LANGUAGES`), and
  any other name is unknown to both.

The tests in `src/tests.rt` cover the core:

`BUILD.bazel` gives the library `test_deps = ["//rust/crates/exo_syntax"]`, and
`src/tests.rt` calls the twin as `exo_syntax::…`. The twin's root is a `.rs` file, so
its functions are unconfined and the tests that call them are `#[unconfined]`.

- `same_limits_as_the_twin`: 3,000 pseudo-random byte strings of up to 64 bytes over 48
  bytes that the functions treat specially (brackets, `/`, `{`, `}`, `%`, white space,
  bytes of two- and three-byte white space, `0x7F`), plus contents of up to 90,000
  bytes (up to 9,000 repetitions of a piece) made to sit at the nesting and line
  limits, and contents of 4,095 to 4,097 bytes with lines of 199 to 201 bytes, for the
  mean.
- `same_limits_as_the_twin` also compares one line of 4,095 to 4,097 bytes with no
  line end, `\n`, `\r\n` and `\n\n` after it (alone and after a `\r\n` line), and 20
  or 21 lines of 199 to 201 bytes with and without a trailing line end.
- `same_texts_as_the_twin`: every pair of 40 hand-picked texts (1,600 pairs), 4,000
  random byte pairs (those that are UTF-8), 4,000 pairs of texts made of whole
  characters and words (`/`, `{}`, `%`, `?`, `#`, two-, three- and four-byte
  characters, `http://`, ...), so that every pair is compared, and 2,000 routes built
  from segments so that pairs often match; each pair through `normalized_route`,
  `route_is_specific`, `routes_match`, `grpc_method`, `signature_text` and
  `manifest_kind`.
- `same_manifest_kinds_as_the_twin`: 34 paths (each rule, upper case, empty parts,
  trailing `/`, a `requirements` directory higher up) and 4,000 paths joined from
  manifest words, `/`, `-`, `_` and `.txt`.
- `same_long_signatures_as_the_twin`: texts of 99 to 402 repetitions of seven pieces
  (ASCII, two-byte, three-byte white space, line ends, `…`, a four-byte character,
  and one between ASCII), around the 400-byte cut.
- `same_kinds_as_the_twin`: every `SymKind` and `RefKind` (text, `is_container`), every
  limit constant, and the derived orders: `RefKind`'s against the byte order of the
  twin's texts, `SymKind`'s against the order of declaration. The twin's own `Ord` and
  `PartialEq` are impls of the Rust dialect, which a plain test cannot call.

`src/iface_tests.rt` compares `iface` with the twin's: every field of every `api` and
`ref` row of the same file name and content, about 515,000 inputs and 400,000 rows in
all. Planted bugs: a `paths:` key with a comment after it read as the paths table, and an
`rpc` in a nested block of a service made a row, planted together, failed five of its
six tests (the first three on the YAML rows, the next two on the proto ones); a JSON
depth limit of 128 and `\n` in a key written as `\u000a` (so its line is not found),
planted together, failed `..._at_the_limits` and `..._damaged_documents`; `\t` in a key
written as `\u0009` failed three.
A fifth, `key_line` finding a use that starts at `from`, failed none, and cannot: `from`
is always the byte after a key's closing quote, where no key starts.

- `same_rows_as_the_twin_on_interface_documents`: 90 documents (the twin's `iface`
  tests, and YAML with CRLF, comments after `paths:`, `---`, quoted keys, colons inside
  keys, odd and tabbed indentation, Unicode white space, lone `\r`, URLs and blanks in
  paths; JSON with `paths` written with an escape (so its line is not found, and
  `"paths"` stands only as a value; keys with `\\`, `\"`, `\t`, `\f`, `\r`, `\n` and
  `\u000C`, one a line, so that a wrong `quoted` changes a line (white space at a
  key's ends is trimmed from the route); `\b` and the other control characters make
  no route, so those escapes of `quoted` cannot change a row), numbers at and
  past `f64`'s range, 19 and 30 digits, leading zeros, every escape, lone and paired
  surrogates, control bytes, duplicate keys and tables, a top-level array, a byte order
  mark, trailing bytes; proto with `public` and `weak` imports, escapes in strings,
  nested services and messages, comments that hide or open braces, a package without
  `;`), each under 23 file names (each extension in other cases, `package.json`
  anywhere and in capitals, names with no or an empty extension, a directory named like a file), and
  content that is not UTF-8.
- `same_rows_as_the_twin_on_every_prefix`: every prefix, at each character, of every
  document, as YAML, JSON and proto.
- `same_rows_as_the_twin_on_damaged_documents`: 1,000 damaged copies of each (the
  twin's `damage` from `tests/odd.rs`, with JSON escapes, `: `, an indent and `1e999`
  among the splices), as each kind.
- `same_rows_as_the_twin_on_generated_documents`: 40,000 rounds of a generated JSON
  document (a version key, a `paths` object of paths with objects of methods and
  other members in any order, keys (paths and methods too) with escapes, `paths`
  itself now and then, atoms of which one in thirty is one
  the JSON library refuses), a YAML one (a version line, `paths:` with path and
  method keys at one indentation each, comments, `---`, quoted keys, lines at the
  wrong depth, CRLF, Unicode white space) and a proto one (`syntax`, a package, imports, services with
  rpcs and option blocks, noise); every fourth round also damaged, as each kind.
- `same_rows_as_the_twin_on_cases_and_fixtures`: each of the 4,470 string literals of
  `cases.rt` and each fixture of the scanner tests, as each kind.
- `same_rows_as_the_twin_at_the_limits`: JSON nested 1, 2, 120 and 124 to 129 brackets
  deep, around the reader's limit of 127 (the arrays also 100,000 deep), in a member beside `paths`
  and under a path, and objects up to 200 deep under a method; 20,000 paths in YAML, 5,000 (with repeats) in JSON, 20,000 rpcs and 20,000 imports in a
  proto file; and package, service, import and path names around the 200-byte cap.

`src/manifest_tests.rt` compares `manifest` and `manifest_kind` with the twin's: every
field of every `dep` row of the same path and content, about 383,000 inputs and
742,000 rows in all (`manifest` gives no error, in either crate; `Error`'s texts are
compared variant by variant). Planted bugs: `:test` no longer a development group in a
`Gemfile` failed five of its six tests; the TOML escape `\e` read as code 26 failed two
(`..._damaged_manifests`, `..._generated_manifests`); a `//` at the start of a `go.mod`
line no longer a comment failed `..._generated_manifests`; `&apos;` unescaped to a
backquote failed none until pieces with entities joined the generated XML, then
`..._generated_manifests`; a Maven `<optional>` ignored failed four; a `package.json`
package whose key is not found in the text (it has escapes) put on line 1 instead of
its section's failed `..._generated_manifests`.

- `same_rows_as_the_twin_on_manifest_cases`: each of the 222 string literals of the
  twin's `manifest.rs` and `manifest_more.rs` (manifests, names and expected rows
  alike, in `src/manifest_cases.rt`, written by the script of `cases.rt`), under the
  ten kinds' names and 24 more (under directories, the scopes a requirements file's
  name gives, names that are no manifest); text that is not UTF-8, a byte order mark,
  and a requirements file at `MAX_PARSE_BYTES` and just past it; and the text of every
  `Error`.
- `same_rows_as_the_twin_on_every_prefix`: every prefix, at each character, of every
  case, as each kind.
- `same_rows_as_the_twin_on_damaged_manifests`: 200 damaged copies (the `damage` of
  `iface_tests.rt`) of each case of 16 bytes or more, as each kind.
- `same_rows_as_the_twin_on_generated_manifests`: 4,000 rounds of a manifest of each of
  the nine line formats (requirements under a runtime and a dev name), made of 1 to 30
  pieces from 16 to 52 per format (headers, keys, dotted keys, inline tables, strings
  of every TOML kind, PEP 508 lines, `require` blocks, tags, attributes, comments, CDATA
  and entities, `group ... do` blocks, `spec.` lines), filled with names and versions
  from lists of 29 and 22 that carry quotes, entities, `#`, `=`, Unicode and empty
  text; and of a `package.json` (the four sections, duplicate keys, nested values, keys
  written with `\u` and `\/` escapes), a `pom.xml` (coordinates, a parent,
  dependencies with their fields in any order and some left out, CDATA, entities,
  noise) and a `*.csproj` (a package id and version, references with `Include` or
  `Update`, the version as an attribute or a child); every eighth round also damaged,
  as each kind. Each ecosystem gives at least 3,500 `requires` rows.
- `same_rows_as_the_twin_on_cases_and_fixtures`: each of the 4,470 string literals of
  `cases.rt` and each fixture of the scanner tests, as each kind.
- `same_rows_as_the_twin_at_the_limits`: one row under, at and past `MAX_DEPS_PER_FILE`
  in seven readers; names and versions of one to three byte characters around
  `MAX_FIELD_BYTES` in five; arrays, inline tables, JSON arrays and objects, XML
  elements, `Gemfile` blocks and dotted keys nested around `MAX_MANIFEST_NESTING`, the
  JSON reader's 127, the XML stack's 64 and `MAX_BLOCKS`, and 5,000 deep; 63 to 200
  attributes around `MAX_ATTRIBUTES`; XML of more tags than `MAX_EVENTS` reads.

The root Rust has counterparts of most of these functions (`src/syntax/walk.rs`:
`nests_too_deep`, `has_very_long_lines`, the signature text; `src/syntax/iface.rs`:
the route functions and the gRPC test; `src/syntax/manifest.rs`: the manifest kind).
The tests here compare only the dialect twin: the root crate is built by cargo alone,
so a `rattle_test` cannot link it. The twin's own tests carry the root's cases and the
rows the root stored for its fixtures, so the chain is root, then twin, then this
crate.

## Library gaps and Rattle notes

Found while porting the scanners:

- `==` on a value of the crate's own enum with a derived `PartialEq` (or `cmp` with a
  derived `Ord`) leaves the goals `eq-ends` and `eq-allowed`: that the derived impl
  ends and does not panic. `Option<u32>`'s and `str`'s need no such proof. A `match`
  avoids them.
- `open` is a keyword of AnTT: a parameter named `open` cannot be named in a clause
  (`call`'s parameter is `paren`, and `cpp_scan`'s `targs_end` takes `lt` and names it
  `open` inside), nor bound by a size (`c_scan`'s sizes call it `o`). `now.open` in an
  invariant is fine.
- `∨` is not in scope in a clause (it joins cofibrations); `a ≤ c → r ≤ c` says what
  `r ≤ c ∨ c < a` would (`targ_end`).
- `rattle_test` gives each test 60 s (`run_tests.sh`); a differential test that grows
  with the number of ported languages is split (`prefixes_and_suffixes` in nine,
  `cut_and_splice` in six, `fixtures_and_cases` in three), by the cost of its inputs:
  a fixture's prefixes and suffixes cost about the square of its length.
- `nests_too_deep` counts `<` and `>` beside the brackets, so a source with many `<<`
  (3,000 enum members `= i << 1`) is refused by both as nested too deep; a wide test
  that must be read avoids them.
- A recursion bounded by a depth can carry the depth as an argument instead of a
  field (`ts_scan.rt`): its size is then a plain function of the argument
  (`32 * (64 - d) + rank`), with no fact about `self` to keep across `&mut self`
  calls.
- A loop whose body calls an `&mut self` method can measure against `usize::MAX`
  (`usize::MAX - q`) when the method's `ensures` says its result is not before its
  start: that needs no fact about the token list, which the call forgets.
- Two `impl` blocks of one type in one module number their records
  (`rust_scan-impl-Rs-a-2-comment_between`); the Rust scanner keeps one `impl` block a
  module, so the names stay put. An `impl` in another module of the crate is fine
  (`rust_type.rt`, `rust_item.rt`).
- A slice field of `self` is a reference in a measure: `length now.self.src.now`, where
  a `Vec` field is `length now.self.toks`.
- A helper's result is opaque to a measure unless an `ensures` says what it is: the
  Ruby port's `plus` (a saturating sum) states both cases, `i + k` when it fits and
  `usize::MAX` otherwise, and omega then proves every loop that steps by it.
- A `for` over a slice that a call returns (`for &b in sub(text, 0, open)`) asks for
  `loop-b-measure` once the function has a record in `Invariants.antt`;
  `length now.b-iterator` answers it.
- The default tactic (`proofs/Lib.antt`) proved every goal of the scanners once each
  loop had a measure; most invariants are `⊤`. What it needed beyond that: the bounds
  that a measure rests on (`now.lo ≤ now.hi`, `now.from ≤ now.p`), `x-initial ≤ x` for an
  inner loop that moves the outer loop's index, and `ensures` on helpers whose results
  feed a measure (`close_of`, `find_op`, `n`).
- A recursion whose depth is not bounded can still be sized by the token position:
  `8 * (usize::MAX - p) + rank` goes down on a call to a later token (the subtraction
  is no lower than 0 since `p` is a `usize`), or to a lower rank at the same token. A
  size may name the field of a struct argument (`c.first`), so the caller builds that
  struct with the field it can show.
- A label named `args` clashes with the record's `args` field (the tool renames it
  `args-1`); the loops are labelled `'arguments` instead.
- In a `requires` of an `&mut self` method, `self` is `self.old` (`self.now` is an
  error: the value has the fields `old` and `new`).
- After an `&mut self` call, what a lookup's `ensures` said about the token list is
  lost, so `after_group(j)` after such a call no longer is past `j`; reading it before
  the call keeps it (`c_scan`'s `declarator_in`, `tag`, `declaration`).
- A local that the code never reads is not in a loop's record: a measure on it fails
  with "has no field".
- A cast from `u32` to `usize` is a goal (`value < address_space target`); `iface`
  keeps its offsets as `usize`. `char::from_u32`, `str::parse::<f64>`, `f64::is_infinite`
  and `sort_by` with a closure over a `#[total]` comparison are total as they are.
- A `for` that takes a `Vec` by value (`for api in found`) needs only `⊤` in its record.
- `requires` is a keyword in a `.rt` file, so no local or function is named so (the
  manifest readers' `needs`, `go_mod`'s `require_row`). A loop's label names a field of
  its record, so a label may not be a reserved word of AnTT either: `'package` and
  `'open` are `'own` and `'lparen`.
- A `u8` that a call returns, cast `as u32`, leaves the goal that it is below `2^32`;
  the TOML reader writes the quote's code instead (`quote_code`).
- A measure on the length of a `&mut Vec` argument that a loop pops is
  `length now.stack` (`close_to`).
- `--test_arg` on the `rattle_test` goes to its runner, whose first argument is the time
  limit, so every test fails with status 125. To run some tests, build the test target
  and run `exo_syntax_rt_test_harness <id>` with an id from
  `exo_syntax_rt.tests.test-list` (exit 50 is a pass, 132 a failed assertion).
- `include_str!` reads files only inside the crate's folder, so the twin's fixtures
  are copied to `src/fixtures/`; the Rust ones as `.rs.txt`, since no `.rs` file
  belongs under `rt/` (`rt/check.py`). A `.rt` test module in the Rust dialect
  (`#![dialect(Rust)]`) checks its own arithmetic at run time, which keeps the test
  code free of goals; it calls the crate's confined functions directly.

Found with the core:

The functions use only `String::from_utf8`, `String::new`, `push_str`, `as_bytes`,
`as_str`, `Vec::new`, `push`, `pop`, `last`, `len`, `is_empty`, `as_slice`, slice
indexing and range slicing, each of which has a contract that the default tactic
reads. Nothing needed was missing (searched with `grep -RnE 'fn NAME\b'` over
`library/{core,alloc,std}/src` with links followed). Notes for the other streams:

- A variant named `Type` (in both `SymKind` and `RefKind`) is a reserved word in
  AnTT: a spec writes it `«Type»`, in the import and in each clause. So is
  `package`, which is why `is_grpc_method`'s local is `pkg`.
- The default tactic `(with_elements, elements, lengths, drop_next,
  drop_of_length-le, append-nil, append_assoc)`, with three one-line lemmas on
  `opt_add` for `find_byte`, proved every loop over `for &x in xs`
  from an invariant on `x-iterator`, and every index loop whose invariant is stated on
  `drop i xs`. Hand answers were only needed where a quantified fact has to be
  instantiated (`Sorted` in `count_le`) or a lemma needs induction (a length mismatch
  makes `eq_ignore_case`, `same_bytes` and `all_match` false).
- A range slice `&xs[a..b]` is specified as `drop a (take b xs)` (core's
  `specs.slice.between`); a twin written as `take (b - a) (drop a xs)` does not close
  by the default tactic, so `specs.sub` uses the library's form.
- In a loop's measure a `&mut v` is just `now.v`; in its invariant, `now.v.old`.

## Sizes

| | Lines |
|---|---|
| Code (`src/*.rt` but tests) | 36,267 |
| of which the first scanner follow-up (`out`, `py_*`, rows, helpers, `extract`) | 2,849 |
| of which the second (`brace`, `go_lex`, `go_scan`) | 2,557 |
| of which the third (`java_lex`, `java_scan`, and `ensures` in `brace`) | 2,215 |
| of which the fourth (`cs_lex`, `cs_scan`, and `run_until` in `brace`) | 3,802 |
| of which the fifth (`c_lex`, `c_scan`, and `extract`'s dispatch) | 2,763 |
| of which the sixth (`cpp_scan`, and `extract`'s dispatch) | 4,681 |
| of which the seventh (`rb_lex`, `rb_scan`, and `extract`'s dispatch) | 3,496 |
| of which the eighth (`rust_lex`, `rust_scan`, `rust_type`, `rust_item`, and `extract`'s dispatch) | 3,605 |
| of which the ninth (`iface`, `npm`, `pypi`, and helpers in `manifest`) | 1,418 |
| of which the tenth (`manifest`, `Dep`, the TOML reader, `npm`, `pypi`, `gomod`, `xmlman`, `gem`) | 2,616 |
| of which the eleventh (`js_lex`, `js_scan`, `ts_scan`, and `extract`'s dispatch) | 5,202 |
| Tests (`tests.rt`, `scan_tests.rt`, `iface_tests.rt`, `manifest_tests.rt`, `cases.rt`, `manifest_cases.rt`) | 9,418 |
| Specs (`specs/*.antt`) | 372 |
| Proofs (`proofs/*.antt`) | 3,749 |

A proved build and test run of the crate takes about 500 s once the Rattle standard
library is in the cache (the test binary alone about 430 s), and `exo_syntax_rt.dev`
about 10 s.
