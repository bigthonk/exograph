# exo_config_rt

Native Rattle rewrite of `//rust/crates/exo_config` (issue #10): a TOML 1.1 reader,
typed `exograph.toml` validation, and the text `exograph init` writes. The Bazel
target and crate name are `exo_config_rt`, so the differential tests can link the
Rust twin `//rust/crates/exo_config` beside it.

Dependencies: `//rust/crates/exo_access` and `//rust/crates/exo_write`. The
differential tests use `test_deps` on `//rust/crates/exo_config`. Nothing depends
on another stream's `rt` crate.

The crate is 5,916 lines of code besides the tests, the corpus and the
proofs. A later split that keeps each piece near a thousand lines is the TOML
reader (`lexer`, `strings`, `scalar`, `datetime`, `events`, `document`, `value`,
`error`) apart from the typed config (`raw`, `plain`, `config`, `init`).

## What is proved

`bazel build //rt/crates/exo_config:exo_config_rt` proves the library theorem and
the tests theorem. No goal uses `proved = False`.

- **Totality of the TOML layer.** The crate is `#![total]`. `parse_toml`
  (`document::parse`), the lexer, the event parser, the string and scalar
  decoders, and the datetime reader end, do no IO, and discharge every index,
  slice, cast and overflow. Loops have invariants and measures in
  `proofs/Invariants.antt`. Recursion of `on_array` and `on_inline_table` uses
  the size `4294967296 - depth`. `value` calls those two and is not itself
  recursive.
- **The depth of the finished table.** `parse_toml` ensures
  `result ≡ Ok table → specs.TableWithin specs.table_depth_limit table`: no path
  from the root down to a value passes more than 6,640 tables and arrays, the
  root included. `TableWithin`, `ArrayWithin`, `ValueWithin`, `ItemsWithin` and
  `EntriesWithin` (`specs/Lib.antt`) say it on the models. The section below
  explains the number and how the proof gets it.
- **Defaults, on the functions that apply them.** `default_max_text_bytes`,
  `default_poll_seconds` and `default_commit_seconds` are total. Each ensures
  `result ≡ elim value [ Some found ↦ found | None ↦ specs.default_… ]`, and the
  body passes the matching `DEFAULT_*` constant to `unwrap_or`. A present key
  keeps its value. An absent key yields 2_097_152, 90 or 30.
- **Defaults of a configuration.** `Config::parse` parses the text and calls
  `Config::from_table(text, &table)`. That function ensures that, when it
  succeeds, a root with no `index` key gives `max_text_bytes ≡ 2097152`, no
  `fetch` key gives `poll_seconds ≡ 90`, and no `hosted` key gives
  `commit_seconds ≡ 30` (`specs.TableLacks`, with the key bytes in
  `specs.index_key`, `fetch_key` and `hosted_key`). It rests on `read_config`,
  which ensures that each of the three settings stays `None` while the root
  lacks the key of its table. The loop invariant in `proofs/Invariants.antt`
  carries that, and `raw-read_config-loop-key-preserved` in `proofs/Lib.antt`
  shows that the arm for `"index"`, `"fetch"` or `"hosted"` is never taken for a
  key the root lacks. `from_table` and `read_config` are `#[partial]`, so these
  hold whenever they return.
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
  `bazel test //rt/crates/exo_config:exo_config_rt_test` passed, 48 tests.

`Value`, `Item`, `Array`, `Entry` and `Table` recur through `BTreeMap`, so they
have hand-written `Drop`, `Clone`, `Debug` and `Default`, and models in
`specs/Lib.antt`. `Table::clone` clones each entry on its own: `BTreeMap::clone`
asks that every `Entry` end, and a recursive entry ends only below the table's
size. The clone loop keeps the suffix invariant in `proofs/Invariants.antt`.

## What the depth limit bounds

`DEPTH_LIMIT` is 80. The event parser refuses an array or an inline table once
its own depth passes 80 (`Parser::open`). A key is refused in two steps, the
same way as the twin. `Parser::simple_key` lets a key reach 81 segments and
refuses the 82nd, with "cannot recurse further; max recursion depth met".
`Builder::on_key` then refuses a key whose path already holds 80 segments, which
is an 81-segment key, with "recursion limit". A key of 80 segments is accepted.
`key_depth` resets at every `=`.
`Builder::on_array` and `Builder::on_inline_table` return `Err` when their
`depth` argument is greater than 80. A successful call is therefore entered with
`depth ≤ 80`, and the next recursive call uses `depth + 1`. That is the bound
the measure `4294967296 - depth` relies on.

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

`deepest_doc(80)` in `src/differential.rt` builds a document with exactly that
depth: headers `[[h]]` to `[[h. … .h]]`, then an 80-segment dotted key holding 80
inline tables, each with an 80-segment dotted key.

`parse` proves the bound with a final check. After the builder is done,
`table_within(&root, TABLE_DEPTH_LIMIT)` walks the tree, and `parse` returns
`Err` ("recursion limit") if it answers `false`. `value_within` and
`table_within` are total and ensure `result ≡ true → specs.ValueWithin limit
value.now` (or `TableWithin`). They recurse on `specs.size_value`, and their loop
invariants are in `proofs/Invariants.antt`. The count above shows the check never
refuses a document the builder finished, so `parse` accepts what the twin
accepts. That count is an argument and a test, not a proof (see Open goals).
`differential_depth_bound` checks that both crates accept `deepest_doc(80)` with
the same tree, that the native tree is exactly 6,640 deep, and that one more
inline table, one more key segment or one more header segment is refused by
both. `depth_check_counts_tables_and_arrays` in `src/tests.rt` checks the walk on
hand-built tables and arrays at 6,640 and 6,641 levels, and on wide tables whose
last entry is the deep one.

The bound is proved on the result, and not inside the builder, because the
builder works through `&mut` references deep into the tree (`descend_path`,
`descend_inline`, `finish_table`). A proof in the builder would need contracts
on each of those that say how the depth of the whole table changes, through the
prophecy of every reborrow and `BTreeMap::get_mut` (`specs.btree.Lends`). The
check costs one walk of the tree, and its recursion is at most 6,640 deep.

## Not total

These stay `#[partial]` because they call a `.rs`-rooted crate, do IO, or use
`format!`, `Display` or `Debug`, which the library does not prove total:

- `Config::parse`, `Config::from_table`, `Config::load`, `read_config`,
  `toml_refusal`, `declared_schema`, and the other
  typed-config functions that call `exo_access` or `exo_write`.
- `init` functions that read the environment or write a file.
- `TomlError::render`, `Datetime` and `DatetimeError` `Display`, and the `Debug`
  impls of the value types.
- `plain::check_plain` and the readers that print a datetime with `Display`.
- The unit tests, the differential tests, and `cases::cases`.

`Config` and `AgentConfig` do not derive `PartialEq` or `Eq`: `AuthorKind` comes
from the dialect crate `exo_write`, whose equality is the dialect's loose one.
They also do not derive `Debug`. `Config` holds `Org` and a `BTreeMap` of
`AuthorKind`, and the earlier port found that `BTreeMap` `Debug` was not proved
total. Tests compare a dump instead.

`Value`, `Item`, `Array`, `Entry` and `Table` do not implement `PartialEq`,
which the twin derives. They recurse through `BTreeMap`, and a written
`PartialEq` owes `eq` and the equality laws. The differential tests compare a
dump of the values, including spans and the table flags.

## Differences from the twin

- `Integer::to_i64`, `to_u64`, `to_i128` and `to_u128` return `None` when
  `radix` is outside 2–36. The twin calls `from_str_radix`, which panics there.
  `Integer`'s fields are public, so a caller can build such a value. A panic
  aborts in Rattle, so the native functions return `None`. Every integer the
  parser builds has a radix from 2 to 36.
- `render_literal` writes a literal whose bytes are all ASCII control characters
  as `\xNN`. That is not `escape_debug`, which writes `\t`, `\r`, `\0` and
  `\u{…}`. The only control literal the parser names is a newline, and that is
  rendered as `newline` before this branch, so the errors this crate renders
  match the twin.

## Open goals

- **That the depth check never fires is argued, not proved.** `parse_toml`'s
  depth contract is proved. The proof that the builder never builds a table
  deeper than 6,640, and so that the check never refuses a document the twin
  accepts, is the count in "What the depth limit bounds" and the tests that
  reach it exactly. A proof would put a depth contract on `descend_path`,
  `descend_inline`, `finish_table`, `start_table` and the recursive value
  readers, stated through the prophecies of their `&mut` results.
- `Config::parse` itself has no `ensures`. The text is parsed inside it, and a
  clause cannot name the table `document::parse` returns. The defaults contract
  is on `Config::from_table`, which `Config::parse` calls with that table. It
  covers a missing `[index]`, `[fetch]` or `[hosted]` table. An `[index]` table
  without `max_text_bytes` (and the same for the others) also gives the default,
  through `read_one_u64`, but no contract says so. `differential_defaults` checks
  both cases against the constants and the twin.

## Library gaps

- A string constant longer than 65,536 scalars has no proof. Search:
  `compiler/proving/proof-terms/src/callees/statics.rt` returns
  `so long a string, constant or static` when `plan.is_too_large`, and
  `compiler/proving/proof-terms/tests/unsupported/data/src/statics.rt` states
  the limit as 65,536 scalars. The corpus is 150,726 scalars, so `src/cases.rt`
  stores it in four chunks and `cases` joins them.
- `format!`, `Display` and `Debug` are not proved total. Search: the `Display`
  and `Debug` impls this crate calls (`Datetime`, `TomlError::render`, value
  `Debug`) have no total contract in `library/core` or `library/std` that the
  prover accepts, and the checker rejected `format!` of those impls as partial.
  The functions that use them are `#[partial]`.
- `BTreeMap::clone` is not usable for a recursive `Entry` under `#![total]`.
  Search: the generated clone contract for `BTreeMap` has no `total_if` that
  bounds each entry's size, so `#![total]` asks that every `Entry` clone ends.
  After the recursive size limit that obligation is false. `Table::clone`
  clones entries one by one instead.

## Verification

From `rattle/`:

```
/home/ubuntu/.cache/prove-slot.sh bazel --output_base=$HOME/.cache/bz-exo_config_rt --host_jvm_args=-Xmx2g build --override_module=rattle=/home/ubuntu/rattle/rattle --disk_cache=/home/ubuntu/.cache/bazel-disk-cache --local_resources=cpu=4 --local_resources=memory=8192 //rt/crates/exo_config:exo_config_rt
/home/ubuntu/.cache/prove-slot.sh bazel --output_base=$HOME/.cache/bz-exo_config_rt --host_jvm_args=-Xmx2g test --override_module=rattle=/home/ubuntu/rattle/rattle --disk_cache=/home/ubuntu/.cache/bazel-disk-cache --local_resources=cpu=4 --local_resources=memory=8192 --nocache_test_results //rt/crates/exo_config:exo_config_rt_test
```

The proved build completed successfully. The test run passed: 48 passed, 0 failed.
