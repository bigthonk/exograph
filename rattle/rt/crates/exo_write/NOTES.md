# exo_write_rt

Native Rattle port of `rattle/rust/crates/exo_write` (issue #10). Vault write path:
atomic file writes, the write log, author records, and path confinement. The Bazel
target and crate name are `exo_write_rt`.

The crate depends on `//rust/crates/exo_access`, `exo_hash`, `exo_json` and
`exo_vault`. Differential tests link `//rust/crates/exo_write` through `test_deps`.
The twin does not depend on `exo_text`.

The folder is `exo_write` and the Bazel target is `exo_write_rt`, so the proved
build is `bazel build //rt/crates/exo_write:exo_write_rt`.

## Done

- Same public API as the Rust twin.
- Twin unit tests ported as `#[test]` functions, including crash, hostile, lock,
  log, author and property tests.
- Differential tests compare path checks, `insert_block`, temporary names,
  validators, `new_note_head`, `write_atomically` on disk, a successful append,
  and a refused escape path with the twin.
- `check_note_path` keeps the twin's checks and adds whole-path checks that the
  segment loop already implies (`../`, `./`, a leading `-`, `/../`, `/./`, `//`,
  `/-`, and a trailing `.md`). Accepted and refused paths, and the error text,
  stay the same as the twin. The extra checks let the contract name those facts
  without reconstructing `split('/')`.

## Proved

`bazel build //rt/crates/exo_write:exo_write_rt` exits 0. No goal is closed with
`proved = False`.

- Memory safety of the crate, including the tests.
- `check_note_path`: an `Ok` result means `specs.confined_note_path`. The path is
  non-empty, at most 1024 bytes, does not start with `/` or `-`, does not start
  with `../` or `./`, contains none of `/../`, `/./`, `//` or `/-`, and ends with
  `.md`. So an accepted path is relative, stays inside the vault as text, and
  names a `.md` file.
- `insert_block`: the offset is within the original, the result is longer by the
  inserted length, and `specs.one_run` holds: bytes before the offset and after
  the original offset are unchanged. No existing byte of the note is rewritten.

## Open goals

- Writes are atomic, and no partial state is visible. `write_atomically` creates
  a temporary file, writes every byte, calls `sync_all`, and only then
  `rename`s onto the note. That order is in the body. It is not a proved
  contract: `std::fs::rename` is `#[unconfined]` and states only `panics_only_if`,
  and `File::rename` states `IsRename` (the syscall), not POSIX replacement.
  `File::sync_all` has `panics_only_if` and no durability `ensures`. Dialect
  dependencies are unconfined, so the caller cannot carry an IO log. The crash
  test `a_temporary_file_never_renamed_is_removed_by_the_next_write_of_that_note`
  and the differential `write_atomically` test check that a leftover temporary
  does not change the note, and that a finished write leaves the new bytes and
  no `.tmp`.
- After a successful `write_atomically`, a crash keeps the new bytes. That needs
  a durability contract on `sync_all` and on the directory flush.
- `locate` keeps the resolved file inside the vault and refuses a symbolic link
  on the way. `canonicalize` and `symlink_metadata` have no contracts that name
  the resolved path. The hostile tests cover links.
- An accepted path is not under `sources/` and not under a hidden directory,
  including look-alike spellings. Those checks call `looks_like_sources` and
  `looks_hidden`, whose skeleton tables have no contract. The path tests and the
  differential corpus refuse `sources/x.md`, `Sources/x.md` and `.hidden/x.md`.
- Totality of functions that call `exo_access`, `exo_hash`, `exo_json` or
  `exo_vault`. Those crates have `.rs` roots, so their functions are unconfined
  and callers cannot be `#[total]`.
- The native crate matches the twin on every input. The differential tests check
  the corpus listed above. They are tests, not a theorem.

## Library gaps

- `std::fs::rename` has no atomicity contract. Search:
  `library/std/src/fs/rename.rt`: the public function is `#[unconfined]` with
  `panics_only_if` only; `File::rename` ensures `specs.paths.IsRename`.
- `File::sync_all` has no durability contract. Search:
  `library/std/src/fs/control.rt`: `sync_all` is `#[unconfined]` and
  `#[never_panics]`, with no `ensures`.
- `str::split` yields an iterator (`specs.split.searching`). Search:
  `library/core/src/str/split.rt`. The contract names whole-path prefixes and
  `contains` facts instead of the segment list.
- Dialect dependencies export no functional contracts. Search:
  `grep -n ensures rattle/rust/crates/exo_write/src/*.rs` finds none.

## Verification

From `rattle/`, with `--override_module=rattle=/home/ubuntu/rattle/rattle`,
output base `$HOME/.cache/bz-exo_write_rt`, and the shared disk cache:

- `bazel run //rt/crates/exo_write:exo_write_rt.dev` — trial passes
- `bazel run //rt/crates/exo_write:exo_write_rt.tests.dev` — trial passes
- `bazel build //rt/crates/exo_write:exo_write_rt` — proved, 42.6 s
- `bazel test //rt/crates/exo_write:exo_write_rt_test` — 107 passed, 0 failed

## Size

13,096 lines of `.rt`, 49 lines of specs, 111 lines of proofs.
