# exo_config_rt

Native Rattle rewrite of `//rust/crates/exo_config` (issue #10): a TOML 1.1 reader,
typed `exograph.toml` validation, and the text `exograph init` writes. The Bazel
target and crate name are `exo_config_rt`, so the differential tests can link the
Rust twin `//rust/crates/exo_config` beside it.

Dependencies: `//rust/crates/exo_access` and `//rust/crates/exo_write`. The
differential tests use `test_deps` on `//rust/crates/exo_config`. Nothing depends
on another stream's `rt` crate.

The crate is about 5,800 lines of code besides the tests, the corpus and the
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
- **Defaults, on the functions that apply them.** `default_max_text_bytes`,
  `default_poll_seconds` and `default_commit_seconds` are total. Each ensures
  `result ≡ elim value [ Some found ↦ found | None ↦ specs.default_… ]`, and the
  body passes the matching `DEFAULT_*` constant to `unwrap_or`. A present key
  keeps its value. An absent key yields 2_097_152, 90 or 30. `Config::parse`
  calls these three functions.
- **Agreement with the twin** is checked, not proved. `src/differential.rt`
  compares the TOML dump (integers by radix and digits, floats by their stored
  text, plus spans, `of_tables`, and the table flags) and a full typed dump
  (repos, people, agents, ceilings, legacy, teams, `org`, and `write_config`)
  on the 507-case corpus, the defaults, hostile mutations of four seeds, and
  nesting depths 0, 1, 79, 80, 81, 82 and 200 for arrays, inline tables, dotted
  keys and table headers. It also compares `toml_string` and repository ids.
  `bazel test //rt/crates/exo_config:exo_config_rt_test` passed, 46 tests.

`Value`, `Item`, `Array`, `Entry` and `Table` recur through `BTreeMap`, so they
have hand-written `Drop`, `Clone`, `Debug` and `Default`, and models in
`specs/Lib.antt`. `Table::clone` clones each entry on its own: `BTreeMap::clone`
asks that every `Entry` end, and a recursive entry ends only below the table's
size. The clone loop keeps the suffix invariant in `proofs/Invariants.antt`.

## Not total

These stay `#[partial]` because they call a `.rs`-rooted crate, do IO, or use
`format!`, `Display` or `Debug`, which the library does not prove total:

- `Config::parse`, `Config::load`, `read_raw`, `declared_schema`, and the other
  typed-config functions that call `exo_access` or `exo_write`.
- `init` functions that read the environment or write a file.
- `TomlError::render`, `Datetime` and `DatetimeError` `Display`, and the `Debug`
  impls of the value types.
- `plain::check_plain` and the readers that print a datetime with `Display`.
- The unit tests, the differential tests, and `cases::cases`.

`Config::parse` is also `#[unconfined]`, so it cannot carry an `ensures`.

`Config` and `AgentConfig` do not derive `PartialEq` or `Eq`: `AuthorKind` comes
from the dialect crate `exo_write`, whose equality is the dialect's loose one.
They also do not derive `Debug`. `Config` holds `Org` and a `BTreeMap` of
`AuthorKind`, and the earlier port found that `BTreeMap` `Debug` was not proved
total. Tests compare a dump instead.

`Value`, `Item`, `Array`, `Entry` and `Table` do not implement `PartialEq`,
which the twin derives. They recurse through `BTreeMap`, and a written
`PartialEq` owes `eq` and the equality laws. The differential tests compare a
dump of the values, including spans and the table flags.

## Open goals

- **Parsing is bounded, and that bound is not proved.** `DEPTH_LIMIT` is 80.
  `Builder::on_array` and `Builder::on_inline_table` return `Err` when `depth`
  is greater than 80, and the event parser refuses an array, an inline table, a
  dotted key or a table header past that limit. There is no depth function on
  `TableM`, and `parse_toml` has no `ensures` that a returned table is nested at
  most 80 deep.
  A contract that only repeats `depth ≤ 80` on a successful call would restate
  the `if` and would not say how deep the value is, so none is written.
  `differential_nesting_limit` checks those depths against the twin.
- `Config::parse` has no `ensures` that an absent key yields the default. It is
  unconfined. The defaults contracts are on the three functions it calls, and
  `differential_defaults` checks the three fields of a successful parse against
  the constants and against the twin.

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

The proved build completed successfully. The test run passed: 46 passed, 0 failed.
