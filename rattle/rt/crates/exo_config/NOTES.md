# exo_config_rt

Native Rattle rewrite of `//rust/crates/exo_config` (issue #10): a TOML 1.1 reader,
typed `exograph.toml` validation, and the text `exograph init` writes. The Bazel
target and crate name are `exo_config_rt`, so the differential tests can link the
Rust twin `//rust/crates/exo_config` beside it.

Dependencies: `//rust/crates/exo_access` and `//rust/crates/exo_write`. The
differential tests use `test_deps` on `//rust/crates/exo_config`. Nothing depends
on another stream's `rt` crate.

## What is proved

`bazel build //rt/crates/exo_config:exo_config_rt` proves the library theorem and
the tests theorem. No goal uses `proved = False`.

- **Totality of the TOML layer.** The crate is `#![total]`. `parse_toml`
  (`document::parse`), the lexer, the event parser, the string and scalar
  decoders, and the datetime reader end, do no IO, and discharge every index,
  slice, cast and overflow. Loops have invariants and measures in
  `proofs/Invariants.antt`. Recursion of `on_array`, `on_inline_table` and
  `value` uses the size `4294967296 - depth`.
- **Nesting is bounded.** `DEPTH_LIMIT` is 80 (`specs.depth_limit`). A successful
  `Builder::on_array` or `Builder::on_inline_table` has `depth ≤ 80`:
  `ensures bounded { (item : _) → result ≡ Ok item → depth ≤ 80 }`. The event
  parser refuses an array or inline table past that depth, and a dotted key past
  that length, before the builder sees it.
- **Defaults are deterministic.** `defaulted` is total and
  `result ≡ elim value [ Some found ↦ found | None ↦ fallback ]`. `Config::parse`
  applies it to `max_text_bytes` (2_097_152), `poll_seconds` (90) and
  `commit_seconds` (30) when the key is absent. The same `Option` and fallback
  always give the same `u64`.
- **Agreement with the twin** is checked, not proved: `src/differential.rt`
  compares both layers on the 507-case corpus, the defaults, hostile mutations,
  nesting 0, 1, 79, 80, 81, 82 and 200, `toml_string`, and repository ids.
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

`Config` and `AgentConfig` do not derive `PartialEq` or `Eq`: `AuthorKind` comes
from the dialect crate `exo_write`, whose equality is the dialect's loose one.
Tests compare a dump instead.

## Open goals

- `document::parse` has no `ensures` that the returned table is nested at most
  80 deep. The builder refuses a deeper array or inline table, and the contract
  above is on those two functions. A depth function on the `Table` model is not
  written, so the bound is not stated on the finished table.
- The event parser's depth checks (`open`, `simple_key`) have no `ensures` that
  names `DEPTH_LIMIT`. They return `Err` past the limit, and
  `differential_nesting_limit` checks the depths 0 through 200 against the twin.
- `Config::parse` is partial, so it has no `ensures` of its own. The defaults
  contract is on `defaulted`, and `differential_defaults` checks the three fields
  of a successful parse against the constants and against the twin.

## Library gaps

- A string constant longer than 65,536 scalars has no proof
  (`compiler/proving/proof-terms/src/callees/statics.rt`). The corpus is 150,726
  scalars, so `src/cases.rt` stores it in four chunks and `cases` joins them.
- `format!`, `Display` and `Debug` are not proved total, so the functions that
  use them are `#[partial]`.
- `BTreeMap::clone` is not usable for a recursive `Entry` under `#![total]`.

## Verification

From `rattle/`:

```
/home/ubuntu/.cache/prove-slot.sh bazel --output_base=$HOME/.cache/bz-exo_config_rt --host_jvm_args=-Xmx2g build --override_module=rattle=/home/ubuntu/rattle/rattle --disk_cache=/home/ubuntu/.cache/bazel-disk-cache --local_resources=cpu=4 --local_resources=memory=8192 //rt/crates/exo_config:exo_config_rt
/home/ubuntu/.cache/prove-slot.sh bazel --output_base=$HOME/.cache/bz-exo_config_rt --host_jvm_args=-Xmx2g test --override_module=rattle=/home/ubuntu/rattle/rattle --disk_cache=/home/ubuntu/.cache/bazel-disk-cache --local_resources=cpu=4 --local_resources=memory=8192 --nocache_test_results //rt/crates/exo_config:exo_config_rt_test
```

The proved build completed successfully. The test run passed: 46 passed, 0 failed.
