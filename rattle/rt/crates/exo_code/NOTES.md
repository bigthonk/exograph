# exo_code_rt

Native Rattle port of `rattle/rust/crates/exo_code` (issue #10). The Bazel target and
crate name are `exo_code_rt`.

Dependencies: `//rust/crates/exo_git`, `//rust/crates/exo_graph`, `//rust/crates/exo_syntax`.
Differential tests link `//rust/crates/exo_code` through `test_deps`.

## Proved

`bazel build //rt/crates/exo_code:exo_code_rt` proves the crate. No goal is left open,
no contract was weakened to close one, and nothing uses `proved = False`.

- Memory safety of the native modules, including the tests crate.
- Detection is total: `detect_lang`, `shebang_lang`, `basename`, `extension_lang`, and
  the helpers they call. `next_word` returns `Some (start, end)` only when
  `from ≤ start < end ≤ length`. A shebang interpreter is at most 256 bytes.
- Classification is total. `is_binary` is true exactly when `specs.has_nul_in` finds a
  zero byte in the first 8000 bytes. `classify` returns `Oversize` above the limit and
  `Binary` when that scan finds a NUL. `count_lines` is 0 on empty input and at most
  one more than the byte length.
- The codec reader stays inside its slice. A successful `varint`, `u32`, `text`,
  `kind`, `flag`, or `link` advances the position. `encode_record` writes at least the
  32-byte header.
- The payload row loops in `Reader::syms`, `refs`, `deps`, and `apis` are `#[total]`.
  Each successful row advances the reader, and the loop measure is the bytes still
  unread. Those readers return native rows, whose drop is total. `decode_record`
  converts them to `exo_graph` rows and stays `#[unconfined]` because dropping those
  rows may do IO.
- `decode_record` refuses a short header with `Length`. A successful key is at most 64
  bytes, and each row list is no longer than the input.
- `package_key`, `is_proto_path`, and `segments` are total.

## Open goals

- Totality of every function that calls `exo_git`, `exo_graph`, or `exo_syntax`. Those
  crate roots are `.rs` files, so their functions are unconfined and the callers cannot
  be `#[total]`. That includes `analyze`, `recipe`, `ManifestKind::of_path`, the index
  pipeline, the repository edge, the cache directory, and `decode_record`.
- Agreement with the Rust twin is checked by the differential tests, not by a theorem
  that names both implementations. The twin has no contracts to cite.
- `analyze` records `meta.size` as the input length. The rest of extraction depends on
  `exo_syntax`, which has no contract.

## Deliberate differences from the twin

- Interface `local_id` values use `u32::try_from` and stop if the count does not fit,
  where the twin writes `as u32`. On every input the tests use, the counts fit.
- `next_word` starts the word at `start + 1` after the skip loop. The skip has already
  stopped on a byte that is not white space, so the word is the same as the twin's.
- `Record` derives `Drop` and `Clone` only. The twin also derives comparisons, which
  the dialect's loose equality does not meet for plain Rattle.
- `Listing` does not derive `Debug`, because `Listed` has no `Debug`.
- Dialect modules (`index`, `report`, `store`, `repo`, `xedge`, tests) stay in
  `#![dialect(Rust)]` so they can call the twin crates and use dialect equality.

## Tests

`bazel test //rt/crates/exo_code:exo_code_rt_test` runs the twin's unit tests: detection,
classification, extraction, the codec, the in-memory pipeline, the cache directory, and
the cross-repository edges. The round-trip test covers `sample_records`, including the
odd record with ids out of order, an unlisted kind, an empty kind, and `u32::MAX` links.
The codec test reseals damaged payloads, so the reader behind the header sees hostile
counts, lengths, and varints. Four differential tests compare detection and
classification, analyze and the codec (including resealed hostile payloads and a cross
decode), `package_key`, and a small pipeline whose encoded graphs match.

## Build

From `rattle/`:

```
bazel build //rt/crates/exo_code:exo_code_rt
bazel test //rt/crates/exo_code:exo_code_rt_test
bazel run //rt/crates/exo_code:exo_code_rt.dev
bazel run //rt/crates/exo_code:exo_code_rt.tests.dev
```

The proved build of this crate took 8 seconds on a warm output base. The test target
passed, 35 tests.
