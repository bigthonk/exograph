# exo_config_rt

Native Rattle rewrite of `//crates/exo_config` (issue #10): a TOML 1.1 reader,
typed `exograph.toml` validation, and the text `exograph init` writes. The Bazel
target and crate name are `exo_config_rt`, so the differential tests can link the
Rust twin `//crates/exo_config` beside it.

Dependencies: the native `//rattle/crates/exo_access:exo_access_rt` and
`//rattle/crates/exo_write:exo_write_rt`, which bring `exo_json_rt`, `exo_hash_rt` and
`exo_vault_rt`. No Rust crate is a dependency of the library. The differential tests
use `test_deps` on `//crates/exo_config` and the Rust crates its arguments need.

The crate is 6,999 lines of code (unit tests inside source files counted as code)
besides the tests in `src/tests.rt` (1,319), the differential tests (998) and the
corpus (1,287). The specs are 832 lines and the proofs 5,552. A later
split that keeps each piece near a thousand lines is the TOML reader (`lexer`,
`strings`, `scalar`, `datetime`, `events`, `document`, `value`, `error`) apart from
the typed config (`raw`, `plain`, `config`, `init`).

## What is proved

`bazel build //rattle/crates/exo_config:exo_config_rt` proves the library theorem and
the tests theorem. No goal uses `proved = False`.

- **Totality.** The crate is `#![total]`, and 233 of its 239 functions outside
  the tests are total: they end, do no IO, and discharge every index, slice, cast
  and overflow. The six `#[partial]` ones do IO (see "Not total"). Loops have
  invariants and measures in `proofs/Invariants.antt`. Recursion of `on_array` and
  `on_inline_table` uses the size `4294967296 - depth`; `descend_path` and
  `descend_inline` recurse on the length of the path; the readers of the value
  tree (`check_value`, `value_within`, `Clone`, `Debug`) on `specs.size_value`.
- **The depth of the finished table, proved in the builder.** `parse_toml`
  (`document::parse`) ensures
  `result ≡ Ok table → specs.TableWithin specs.table_depth_limit table`: no path
  from the root down to a value passes more than 6,640 tables and arrays, the
  root included. There is no check after the builder. `Builder::document`
  ensures `TableShape 0 root`, and `root_within` (`proofs/Shape.antt`) shows every
  table of shape 0 is within 6,640. The section below has the count and the
  contracts that carry it.
- **The nesting of the events, and no depth guard in the builder.**
  `parse_events` ensures `specs.EventsNest events`: no prefix of the events
  leaves more than 80 arrays and inline tables open (`open_after`, `NestBounded`
  in `specs/Lib.antt`). Apart from `push`, `plain`, `open` and `close`, every
  method of the event parser keeps `specs.Nested events depth`: its `depth`
  counter is the count the events leave open, at most 80, and every prefix was
  within 80. `push` and `plain` move the
  count by the event's step and leave `depth` alone; `open` and `close` push their
  event and move `depth` to match. `Parser::open` refuses before it pushes the
  81st. The builder requires `EventsNest`. `Builder::next` ensures that reading
  an event moves `open_at events at` by that event's step and leaves it at most
  80 (`proofs/Nest.antt`). `on_array` and `on_inline_table` require
  `depth + 1 ≤ open_at events at ≤ 80`, which makes `depth < 80` a theorem, so
  they have no depth check. Their loops keep `depth + 1 ≤ open_at`, and they
  return with `depth ≤ open_at`. `on_key` leaves `open_at` as it found it.
- **The shape of keys, from the parser to the builder.** `parse_events` ensures
  `specs.KeysClosed events`: past white space, every `KeySep` is followed by a
  `SimpleKey`, and the events do not end waiting for one (`KeysFrom`,
  `waiting_after`, `waits_after` and `KeyComes` in `specs/Lib.antt`). Every
  `&mut self` method of the event parser keeps it: `push` and `plain` keep
  `KeysFrom false` when what they push may come where it does and move the
  waiting flag by its step (`proofs/Keys.antt`), `simple_key` ends the wait,
  `key_sep` and `key_after_dot` start and end it, and the rest keep
  `KeysClosed`. The builder carries it as the ghost field `Builder::keys`.
  `more_key` ensures (`dot_next`) that a `KeySep` comes next, past white space
  (`solid_from`), and `Builder::next` names the kind of the event it read
  (`kind_at`). `on_key`'s loop keeps "a dot comes next, or a key is awaited",
  so the event it reads is a key, a dot or white space; its other arm is
  `unreachable!()` and proved so (`proofs/Keys.antt`). The loop also keeps that
  `current` or `last` holds a key, and `close_key` ensures (`closed`) that
  `last` is empty after it only if both were, so the `None` arm after the loop is
  `unreachable!()` too.
- **Defaults, on the functions that apply them.** `default_max_text_bytes`,
  `default_poll_seconds` and `default_commit_seconds` each ensure
  `result ≡ elim value [ Some found ↦ found | None ↦ specs.default_… ]`. A present
  key keeps its value. An absent key yields 2_097_152, 90 or 30.
- **Defaults of a configuration, missing or empty tables.** `Config::from_table`
  ensures that, when it succeeds, `max_text_bytes ≡ 2097152` when the root's
  `index` table is unset, `poll_seconds ≡ 90` when `fetch` is, and
  `commit_seconds ≡ 30` when `hosted` is. `specs.TableUnset name` holds when every
  entry with that key holds an empty table, so a missing table and `[index]` with
  no keys both count. It rests on `read_one_u64`, which ensures
  `specs.ItemEmpty item → result ≡ Ok None`, and `read_config`, which ensures each
  setting stays `None` while its table is unset. The loop invariant is in
  `proofs/Invariants.antt`; `raw-read_config-loop-key-preserved` in
  `proofs/Lib.antt` shows that the arm for `"index"`, `"fetch"` or `"hosted"` reads
  `None` from an unset table.
- **The value of each setting, set or not.** `Config::parse` ensures
  (`settings`) that `config.max_text_bytes` is
  `or_default (table_setting index_key max_text_bytes_key config.document.1)
  default_max_text_bytes`, and the same for `poll_seconds` under `[fetch]` and
  `commit_seconds` under `[hosted]`. `table_setting` (`specs/Lib.antt`) folds over
  the root's entries as `read_config` does: the last `index` entry's struct, whose
  value is the number under its `max_text_bytes` key, or its first element when
  it is written as an array; a missing or empty struct gives none, and then the
  default. The number is `specs.natural_of radix digits`: an optional `+`, or `-`
  for `-0` only, and then at least one digit of the radix, read as
  `char::to_digit` reads them. `Integer::to_natural` (`src/value.rt`) reads it
  digit by digit with `checked_mul`/`checked_add`, in place of `toml`'s
  `i64::from_str_radix` and then `u64::from_str_radix`. It ensures both ways:
  `Some v → natural_of radix digits ≡ Some v` (`value`), and a number that
  `natural_of` gives below 2^64 is read (`complete`); `proofs/Digits.antt` shows
  that a `checked_mul` or `checked_add` that overflows part way means the whole
  number is past `u64::MAX` (`digits_ge`). `natural_of` is none for a radix
  outside 2–36. `read_unsigned` ensures `Ok v → item_natural item ≡ Some v` and
  `v ≤ max`, and that an item whose number is at most `max` is read;
  `read_u64` the same for `u64::MAX`. `read_one_u64` ensures
  `Ok r → r ≡ item_setting field item`, and `read_config` ensures each raw
  setting is `table_setting` of the root. Their loops carry the fold over the
  entries still to read (`last_of … whole ≡ last_of … value left`) and that the
  iterator counts them, so the loop ends with every entry read. Besides
  `proofs/Digits.antt`, the only hand answer is `read_config`'s loop step (`proofs/Lib.antt`, `step_setting`,
  `skip_cond`, `hit_cond`, `other_key`): each arm's key is one literal, which is
  or is not the setting's key. `differential_integer_settings` compares the value
  or the refusal with the twin for 48 integer texts (every radix, signs, `_`,
  the `i64` and `u64` limits and one past them, `i128`/`u128` sizes, and
  non-integers) in the three tables, the array form and `schema`.
- **`Config::parse`, about the table it read.** `Config` carries
  `document: Seen<Table>`, which takes no space and holds nothing at run time.
  `from_table` sets it to the table it read (`ensures source`). The field is
  public like the others, so only a `Config` from `parse` or `from_table` is known
  to hold its source table. `Config::parse`
  ensures (`read`) that `config.document.1` is within `TABLE_DEPTH_LIMIT`, that
  an unset `[index]`, `[fetch]` or `[hosted]` in it gives the default, and that
  `config.principal` is the string under its `organisation` key
  (`specs.TableString`). It also ensures (`named`) that the key is there:
  `table_string organisation_key config.document.1 ≡ Some config.principal`,
  the string under the root's `organisation` key, read by a fold over the
  root's entries like `table_setting`. `read_string` ensures `found` (`item_string item ≡ Some
  text`) and `read_config`'s loop carries the fold (`settings`).
  The `TableString` fact is carried by `read_string` (`ensures
  string`), a fifth part of `read_config`'s loop invariant, `single_line`
  (`ensures given`), and `proofs/Read.antt`. Two clauses are about the output
  only: `specs.SingleLine config.principal` (no line feed, from `single_line`'s `line`
  contract and `str::contains`) and `specs.IdsUnique config.repos`: each
  repository's id differs, by `text_eq`, from every id before it. The repo loop of
  `from_table` keeps `IdsUnique` of the list so far; the inner loop that checks the
  new id keeps "fresh among those left → fresh among all", and `unique_snoc`
  (`proofs/Repos.antt`) adds the new repo at the end.
- **A subset of TOML, tied to its table (`Parses`).** The subset is lines
  `key = 'text'` and a line feed: a bare key (`A`–`Z`, `a`–`z`, `0`–`9`, `-`,
  `_`, at least one byte) and a literal string of printable ASCII other than `'`
  (`FlatLine`, `FlatOk`, `render` in `specs/Lib.antt`). `specs.Parses text table`
  says: when `text ≡ render lines`, `table_find name table` (`BTreeMap::get` on
  the root's entries) is the string of the last line with that key, and nothing
  for a key no line has (`FlatTable`, `flat_find`). `document::parse_tokens`, the
  part of `parse_toml` after the lexer, ensures (`flat`)
  `specs.Lexes input.now tokens.now → result ≡ Ok table → specs.Parses input.now table`:
  when the tokens are those of the lines (`flat_tokens`), an `Ok` table holds what
  the lines say. It is auto-proved from two layers, the event parser and the
  builder. Before them, `lex` ensures (`flat`) `specs.Lexes input.now result`, so
  `parse_toml` itself ensures (`parses`)
  `result ≡ Ok table → specs.Parses input.now table`, with no premise. The three
  parts are below.
  - *The lexer.* `next_token`, the body of `lex`'s loop, says which token starts
    at `at` when the bytes from `at` are a key and a space (`key`), a space and
    `=` or `'` (`space_equals`, `space_quote`), `=` (`equals`), a literal string
    and a line feed (`literal`), or a line feed (`newline`), and that the token
    starts at `at` and ends after it, within the bytes (`moves`). That rests on
    `starts_with` (`prefix`), `byte_at` (`got`), `starts_a_token` (`bare`,
    `space`), `literal_string_end` (`closed`) and loop invariants for the
    white-space, comment and atom scans. `lex`'s loop keeps "the tokens are the
    first `i` of `flat_tokens lines 0` and `at` is where token `i` starts";
    `lex_step` (`proofs/Lex.antt`) splits `i` into line `d` and token `j` of it,
    `i = 6 d + j`, and turns `next_token`'s clauses into "the token is token
    `i`". The text of lines does not start with a byte order mark (`no_bom`),
    and the loop ends at token `6 n`, the end (`start_below`). The hand answers
    are in `proofs/Lex.antt`.
  - *The event parser.* `parse_events` ensures (`flat`) that the tokens of lines
    give the events of lines (`flat_events`), span for span. `Parser::document`'s
    loop keeps "at `6 d`, `d ≤ length lines`, the events of the first `d` lines
    pushed"; `rest_of_expression`, `key_value_from`, `opt_dot_keys`,
    `opt_whitespace`, `value`, `on_scalar` and `ws_comment_newline` each say what
    they push and how far they read on a line's tokens (`TokensAfterKey`,
    `events_after_key`), and `next`, `next_if`, `push`, `plain`, `simple_key`,
    `key_val_sep` and `newline` what one step does. The hand answers are in
    `proofs/Tokens.antt`; `next_if`'s `taken_space`/`taken_equals` use that the
    derived `==` on `TokenKind` computes on constructors.
  - *The builder.* `Builder::document` ensures (`flat`) that, on the events of
    lines over their text, an `Ok` root holds the lines' strings. Its loop keeps
    `LinesDone` (the lines before the place are in the current table, and there is
    no header); `key_value` (the key-value arm of the loop) ensures the table after
    a line is the one before with the line's string under its key (`find_text`).
    That rests on `on_key`, `close_key`, `value`, `on_scalar`, `decode_scalar`,
    `decode_literal_string`, `decode_key`, `raw`, `slice` and `capture_key_value`
    naming what they read (`slice_of`, `literal_text`), and on `lookup-inserted`
    for the `BTreeMap`. The hand answers are in `proofs/Flat.antt`.
  Plants: `newline` pushing a `Whitespace` event and `key_val_sep` pushing
  `span.before()` were each refused (`pushed`), and so was `key_value` claiming
  `at + 5`. In the lexer, `=` giving a `Comma` (`equals`), the end token at
  `Span::new(0, at)` (`lex`'s `flat`) and `literal_string_end` returning `at + 2`
  after the quote were each refused. `lines_of_the_flat_subset` (`src/tests.rt`)
  runs the whole reader on such lines, and the lexer test of the same name checks
  their tokens.
- **The subset is accepted (`accepts`), and a repeated key refused (`distinct`).**
  `specs.KeysDistinct lines` says no line has the key of a line before it.
  `parse_toml` ensures (`accepts`) that lines of the subset with distinct keys give
  an `Ok` table, and (`distinct`) that lines whose text gives `Ok` have distinct
  keys, so a repeated key is an error. With `parses`, an `Ok` on the subset is the
  table of the lines, and lines with distinct keys always give it. `parse_tokens`
  ensures the same on the lines' tokens; `parse_toml` adds `lex`'s `flat`.
  - *The event parser.* `parse_events` ensures (`accepts`) that the tokens of
    lines over their text give `Ok`. `Parser::document`'s loop adds "the input is
    the one it started with and `key_depth` is 0", and `rest_of_expression`,
    `key_value_from`, `opt_dot_keys`, `value`, `ws_comment_newline`,
    `simple_key` and `newline` each say that they return `Ok` on a line's tokens
    (`accepts`; `simple_key` when `key_depth` is 0) and keep the input (`same`).
    `key_depth` is kept (`same` on `next`, `next_if`, `push`, `plain`,
    `opt_whitespace`, `on_scalar` and the others), except that `simple_key`
    raises it and `key_val_sep`'s `reset` sets it to 0, so a line ends at 0. The
    line feed is byte 10, so `newline`'s lone-CR check passes (`newline_byte`).
    The eleven error returns of the loop are answered in `proofs/Accept.antt`.
  - *The builder.* `Builder::document` ensures (`accepts`) that the events of
    lines with distinct keys give an `Ok` root and (`distinct`) that an `Ok` root
    means distinct keys. The decoders say they accept a line's bytes
    (`is_literal_char`'s `text`, `is_unquoted_char`'s `bare`, and `accepts` on
    `between`, `decode_literal_string`, `decode_unquoted_key`, `decode_key`,
    `decode_scalar`, `on_scalar`, `value`, `close_key`, `on_key`, `descend_path`,
    `finish_table`, `key_value`). `capture_key_value` ensures `accepts` (a key the
    table has not got is stored) and `fresh` (an `Ok` means the table had not got
    the key), and `key_value` lifts `fresh` to the line's key. The loop keeps
    "line `d` before the place has a key no line before it has" (with `LinesDone`,
    the table before line `d` holds the keys of its first `d` lines). `key_line`
    (`proofs/Flat.antt`) unpacks a line at the place; the error returns are
    answered in `proofs/Accept.antt`.
  Plants: `parse_toml`'s `accepts` without `KeysDistinct` was refused,
  `capture_key_value` checking an empty key instead of the line's key was refused
  (`accepts` and `fresh`), and `newline` refusing a line feed instead of a lone
  carriage return was refused. `lines_of_the_flat_subset` checks that a repeated
  key is refused at its line.
- **Agreement with the twin** is checked, not proved. `src/differential.rt`
  compares the TOML dump (integers by radix and digits, floats by their stored
  text, plus spans, `of_tables`, and the table flags) and a full typed dump
  (repos, people, agents, ceilings, legacy, teams, `org`, and `write_config`)
  on the 507-case corpus, the defaults, hostile mutations of four seeds, and
  nesting depths 0, 1, 79, 80, 81, 82 and 200. Nesting is checked for arrays,
  inline tables, dotted keys and table headers on their own, and for
  combinations: dotted keys inside nested inline tables, a header with a dotted
  key and nested arrays, and an array-of-tables header. When `check_plain`
  refuses a document, the dump still includes the tree `document::parse`
  returned. The tests also compare `toml_string` and repository ids.
  `differential_depth_bound` checks the deepest document the builder can make
  (below), and `differential_defaults` checks the three settings tables absent,
  empty and set, in all 27 combinations.
  `empty_settings_tables` in `src/tests.rt` checks the empty tables on their own.
  `bazel test //rattle/crates/exo_config:exo_config_rt_test` passed, 59 tests.

`Value`, `Item`, `Array`, `Entry` and `Table` recur through `BTreeMap`, so they
have hand-written `Drop`, `Clone`, `Debug` and `Default`, and models in
`specs/Lib.antt`. `Table::clone` clones each entry on its own: `BTreeMap::clone`
asks that every `Entry` end, and a recursive entry ends only below the table's
size. The clone loop keeps the suffix invariant in `proofs/Invariants.antt`.
`Debug` is written the same way: each part of the tree is written by a direct
`fmt::Debug::fmt` call, which the checker measures by size. Going through
`debug_struct().field`, `Vec`'s `Debug` or `BTreeMap`'s `Debug` asks that `fmt`
end for every value of the type, not just smaller ones. The text is what the
derived impls write for `{:?}`. Under `{:#?}` these types keep their own frame on
one line, and only their leaf parts (`Span`, `Integer`, the scalar tuples) are laid
out over lines.

## What the depth limit bounds

`DEPTH_LIMIT` is 80. The event parser refuses an array or an inline table once
its own depth passes 80 (`Parser::open`). A key is refused in two steps, the
same way as the twin. `Parser::simple_key` lets a key reach 81 segments and
refuses the 82nd, with "cannot recurse further; max recursion depth met".
`Builder::on_key` then refuses a key whose path already holds 80 segments, which
is an 81-segment key, with "recursion limit". A key of 80 segments is accepted.
`key_depth` resets at every `=`.
The 81-segment refusal of `on_key` is the twin's: `toml` refuses the same key,
and the differential tests check it. `Builder::on_array` and
`Builder::on_inline_table` have no depth check: `parse_events`' nesting contract
proves their `depth` is below 80 (above).

The finished table can be deeper than 80, because these limits add up. The
most a path from the root can pass, counting tables and arrays and the root, is

    1 + 2 × 80 + 79 + 80 × 80 = 6,640.

- A header has at most 80 segments. Each segment steps into a table, or into an
  array of tables and its last table, which is two levels. Arrays of tables
  only come from headers, so every one sits within 80 segments of the root, and
  so does every table a header makes.
- A dotted key in the body of a header has at most 79 segments before its last.
  It can step through tables and arrays of tables that headers made, but those
  are within the first 80 segments. Past them it only makes or meets the
  implicit tables of dotted keys, one level each. Together a header and a key
  pass at most 80 segments of two levels and 79 of one: 1 + 160 + 79 = 240
  levels before the value.
- Headers and dotted keys never step into a value: an inline table refuses
  them, an array that is not of tables refuses them, and the implicit tables of
  a dotted key inside an inline table are marked inline.
- The events nest at most 80 arrays and inline tables in a value
  (`Parser::open`). An array is one level. An inline table is one level, and a
  dotted key in it adds at most 79 implicit tables. So a value is at most
  80 × 80 = 6,400 levels deep.

The builder proves the count. `specs/Lib.antt` gives each table a shape:

- `TableShape p t` says `t` is the table of a header or dotted key `p` segments
  from the root (`p ≤ 159`, 80 header segments of two levels and 79 key
  segments). Each entry's value fits its slot (`SlotShape`): a table that is
  not inline has shape `p + 1`; an inline table must not be implicit and is
  within `value_limit` (6,400); an array of tables is only allowed where
  `p + 1 ≤ 80`, and each of its tables has shape `p + 1`; any other array is
  within 6,400.
- `value_budget d = 80 × (80 - d)` is what a value read at nesting `d` may use.
  `Builder::value`, `on_array` and `on_inline_table` ensure their item is
  `ItemWritten n` for every `n ≥ value_budget depth`. `insert_inline` and
  `descend_inline` keep an inline table within its budget as dotted keys add
  implicit tables to it.
- `descend_path` ensures that the table it lends at the end of `path` has shape
  `p + length path`, and that the table it was called on keeps shape `p` once
  that one does (the prophecy of the `&mut` result). `put_table`,
  `push_array_table`, `take_implicit`, `finish_table`, `start_table` and
  `capture_key_value` each keep the root at shape 0 and the current table at the
  shape of its header. The loop invariant of `Builder::document` carries both.
- `shape_budget p = 6401 + (159 - p) + (80 - p)` bounds a table of shape `p`, so
  a table of shape 0 is within 6,640 (`root_within`).

`deepest_doc(80)` in `src/differential.rt` builds a document with exactly that
depth: headers `[[h]]` to `[[h. … .h]]`, then an 80-segment dotted key holding 80
inline tables, each with an 80-segment dotted key. `differential_depth_bound`
checks that both crates accept it with the same tree, that the native tree is
exactly 6,640 deep by `table_within`, and that one more inline table, one more
key segment or one more header segment is refused by both. `value_within` and
`table_within` are total checkers that ensure `result ≡ true → ValueWithin` (or
`TableWithin`). `parse` no longer calls them; the tests use them to measure what
the builder made, and `depth_check_counts_tables_and_arrays` checks them on
hand-built trees at 6,640 and 6,641 levels.

## Not total

Six functions do IO and stay `#[partial]` and `#[unconfined]`: `Config::load`
and `Config::read` (read the file) and, in `init`, `default_root` and `login_name`
(read the environment), `repo_url` (canonicalises a path and looks for `.git`) and
`write_config` (writes the file). Each but `read` passes what it read to a total
function: `Config::parse`, `default_root_from`, `name_from_login`, and the path
checks; `read` gives the text back as it is. `read_failed`, which words a failed
read with the path, is total: it joins the texts with `push_str`, since nothing
states that `format!` of a path's lossy text succeeds. The unit tests, the
differential tests and `cases::cases` are `#[partial]` too.

`Config::read` opens `exograph.toml` without waiting (`O_NONBLOCK`, 2048 on Linux
for x86-64 and aarch64, through `OpenOptionsExt::custom_flags`; mips, sparc, alpha
and parisc number it otherwise, and a program built for one would wait at a pipe)
and refuses what is not a regular file, as the twin does (its NOTES.md, difference
8): a server reads the file again while it runs, and a named pipe put in its place
would hold every session. It has no contract. `differential_read` compares it and
`load` with the twin on a file, a missing file, a directory and bytes that are not
UTF-8. A native test cannot make a pipe (it cannot start `mkfifo`), so the pipe is
tested on the program: the case `config-is-a-pipe` of
`//rattle/crates/exograph:exograph_rt_vs_rust` runs the native `exograph` and the twin's
on a root whose `exograph.toml` is a named pipe, under `timeout`, and requires each
to say `it is not a regular file` and exit 1, for `credential list`, `call`, `sync`
and `serve`. The twin's `tests/read.rs` calls `Config::read` and `Config::load` on
such a root under cargo.

What a refused `[[repo]]` table is called follows the twin too: an `id` the owner
wrote, else `[[repo]] table N of the file`, and never the URL or an id made from
it. An id the owner wrote is shown as written when it is usable, also where they
wrote an scp-like URL there (`git@h:x/y` passes for an id; a URL with `://` has an
empty segment and does not). `table_name`, `table_id`, `bad_table` and `unusable_id`
are total; `N` is the number of entries read so far plus one, since every table
before it left one.
That none of these messages holds the URL is tested (`differential_repo_tables`,
and the cases in `repository_ids_from_urls`), not proved. It is a claim about what
`Config::parse` says of a table's id and its refs. A message that begins
`exograph.toml: TOML parse error` still shows the line it is about, URL and all, as
in the twin: a fault of syntax, and a key or a value that the tables do not take
(a `url` that is a list, a misspelt key in an inline table). The unit tests hold
three such documents with the original's whole message, and the differential test
compares them with the twin. `from_table` still proves the
ids unique: `proofs/Repos.antt` takes the id from `table_id`'s `Ok`.

`Config` and `AgentConfig` do not derive `Clone`: `Org` and `Identity` from
`exo_access_rt` have none. `Config::write_config` therefore builds the org again
from the tables and returns `Result`; it fails only for tables `Config::parse`
would have refused. `Config` does not derive `PartialEq`, `Eq` or `Debug`:
`AuthorKind` comes from the dialect crate `exo_write_rt`, whose equality is the
dialect's loose one. Tests compare a dump instead.

`Value`, `Item`, `Array`, `Entry` and `Table` do not implement `PartialEq`,
which the twin derives. They recurse through `BTreeMap`, and a written
`PartialEq` owes `eq` and the equality laws. The differential tests compare a
dump of the values, including spans and the table flags.

## Differences from the twin

- There is no `edit` module. The twin's changes an `exograph.toml` that exists, for
  `exograph repo add` and `remove` (#352), and a native program has no such command
  (`exo_cli_rt`'s NOTES.md). So the comment that `NewRoot::config_text` writes above
  the `[[repo]]` tables is the reference tag's, which says to add a table, where the
  twin's names the command. `differential_new_root_text` requires the two texts to
  be equal but for those two lines.
- `Integer::to_natural`, `to_i64`, `to_u64`, `to_i128` and `to_u128` return `None` when
  `radix` is outside 2–36. The twin calls `from_str_radix`, which panics there.
  `Integer`'s fields are public, so a caller can build such a value. A panic
  aborts in Rattle, so the native functions return `None`. Every integer the
  parser builds has a radix from 2 to 36.
- `Config::write_config` returns `Result<exo_write_rt::Config>` (above). The twin
  clones the org and cannot fail.
- `Config` and `AgentConfig` are not `Clone` (above).
- `Debug` of the value types writes the derived text for `{:?}`. Under `{:#?}` the
  frames of `Value`, `Item`, `Array`, `Entry` and `Table` stay on one line.
- `render_literal` writes a literal whose bytes are all ASCII control characters
  as `\xNN`. That is not `escape_debug`, which writes `\t`, `\r`, `\0` and
  `\u{…}`. The only control literal the parser names is a newline, and that is
  rendered as `newline` before this branch, so the errors this crate renders
  match the twin.

## Open goals

No goal uses `proved = False`. These are things the contracts do not say:

- **`natural_of` is `from_str_radix` by reading, not by proof.** The library's
  `from_str_radix` has no contract, so nothing proves that `to_natural` gives what
  `toml` gives. `to_natural_is_from_str_radix` (`src/tests.rt`) compares them on
  47 texts in every radix from 2 to 36, and `differential_integer_settings` compares
  the settings with the twin.
- **When a setting is accepted is not stated above the readers.** `read_unsigned`
  and `read_u64` say that a number in range is read, but `read_one_u64`,
  `read_config` and `Config::parse` say only what a configuration they return
  holds, not that a file with good settings is returned. `schema` goes through
  the same reader; no contract of `Config::parse` names it beyond `schema = 2`
  being required.
- **`Parses`, `accepts` and `distinct` cover only the subset.** They say nothing of
  text outside `key = 'text'` lines (tables, dotted keys, other values, other
  strings, comments, white space other than the one space on each side of `=`).
  The differential tests compare every table with the twin's on the corpus.

## Library gaps

- A string constant longer than 65,536 scalars has no proof. Search:
  `compiler/proving/proof-terms/src/callees/statics.rt` returns
  `so long a string, constant or static` when `plan.is_too_large`, and
  `compiler/proving/proof-terms/tests/unsupported/data/src/statics.rt` states
  the limit as 65,536 scalars. The corpus is 150,726 scalars, so `src/cases.rt`
  stores it in four chunks and `cases` joins them.
- The generic `Debug` builders cannot carry recursion. Search:
  `library/std/src/fmt/builders.rt`. `DebugStruct::field`, `DebugTuple::field`
  and `DebugMap::entry` are `total_if` the field type's `fmt` ends for every
  argument (the goal reads `(x : RefValue Array) (f : …) → … size x < limit`), and
  `DebugMap::entries` is `#[partial]`. So the value types write each part with a
  direct `fmt` call.
- `BTreeMap::clone` is not usable for a recursive `Entry` under `#![total]`.
  Search: the generated clone contract for `BTreeMap` has no `total_if` that
  bounds each entry's size, so `#![total]` asks that every `Entry` clone ends.
  After the recursive size limit that obligation is false. `Table::clone`
  clones entries one by one instead.

## Verification

From `rattle/`:

```
/home/ubuntu/.cache/prove-slot.sh bazel --output_base=$HOME/.cache/bz-exo_config_rt --host_jvm_args=-Xmx2g build --override_module=rattle=/home/ubuntu/rattle/rattle --disk_cache=/home/ubuntu/.cache/bazel-disk-cache --experimental_disk_cache_gc_max_size=100G --local_resources=cpu=4 --local_resources=memory=8192 //rattle/crates/exo_config:exo_config_rt
/home/ubuntu/.cache/prove-slot.sh bazel --output_base=$HOME/.cache/bz-exo_config_rt --host_jvm_args=-Xmx2g test --override_module=rattle=/home/ubuntu/rattle/rattle --disk_cache=/home/ubuntu/.cache/bazel-disk-cache --experimental_disk_cache_gc_max_size=100G --local_resources=cpu=4 --local_resources=memory=8192 --nocache_test_results //rattle/crates/exo_config:exo_config_rt_test
```

The proved build completed successfully. The test run passed: 55 passed, 0 failed.
