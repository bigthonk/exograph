# exo_write_rt

Native Rattle port of `rattle/rust/crates/exo_write` (issue #10). Vault write path:
atomic file writes, the write log, author records, and path confinement. The Bazel
target and crate name are `exo_write_rt`.

The crate depends on `//rust/crates/exo_access`, `exo_hash`, `exo_json` and
`exo_vault`. Differential tests link `//rust/crates/exo_write` through `test_deps`.
The twin does not depend on `exo_text`.

The folder is `exo_write` and the Bazel target is `exo_write_rt`, so the proved
build is `bazel build //rt/crates/exo_write:exo_write_rt`.

## Layout

Every source file is the twin's file renamed to `.rt` with `#![dialect(Rust)]`,
as `rattle/CONVENTIONS.md` plans. Nothing in this crate is plain Rattle. The
dialect keeps overflow and bad indices as panics, and the functions stay
unconfined, so none is `#[total]`. Contracts sit on `check_note_path` and
`insert_block`. The differential tests compile this crate and the twin separately
and call both. They catch a dialect or contract edit that changes an answer.
They do not compare two independent implementations.

## Done

- Same public API as the Rust twin.
- Twin unit tests ported as `#[test]` functions, including crash, hostile, lock,
  log, author and property tests.
- Differential tests compare path checks, `insert_block`, temporary names,
  validators, `new_note_head`, `write_atomically` on disk, a leftover temporary,
  a failed write, a successful append, and a refused escape path with the twin.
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
  `.md`. So an accepted path is relative, has no `..`, `.` or empty segment, and
  names a `.md` file.
- `insert_block`: the offset is within the original, the result is longer by the
  inserted length, and `specs.one_run` holds. Bytes before the offset and after
  the original offset are unchanged. The last conjunct reconstructs the result
  from that prefix, the slice at the offset, and that suffix. It follows from
  the prefix and suffix facts.

## Open goals

- The inserted slice equals the rendered heading and lines. `one_run` names the
  slice by its place and length. `String::push_str` does ensure the appended
  text, so the fact can be stated. Proving it needs a loop invariant over the
  section scan and over `lines`, which is not written. The differential
  `insert_block` test compares the bytes with the twin.
- Writes of a note are atomic, and a reader of the note sees no partial note.
  `write_atomically` creates a temporary file, writes every byte, calls
  `sync_all`, and only then `rename`s onto the note. That order is in the body.
  It is not a proved contract: `std::fs::rename` is `#[unconfined]` and states
  only `panics_only_if`, and `File::rename` states `IsRename` (the syscall), not
  POSIX replacement. `File::sync_all` has no durability `ensures`. Dialect
  dependencies are unconfined, so the caller cannot carry an IO log.
- The write log is not atomic. `writelog` appends in place with `write_all`. A
  cut-short append can leave a torn line. The next append ends that fragment,
  and readers count it as damaged and skip it
  (`a_line_cut_short_is_ended_before_the_next_entry_and_counted_as_damaged`).
- The log entry and the note rename are two steps. A crash between them can
  leave a log line whose note was not renamed
  (`a_write_abandoned_after_its_log_line_leaves_the_note_whole_and_the_log_ahead`).
  The note itself stays whole.
- After a successful `write_atomically`, a crash keeps the new bytes. That needs
  a durability contract on `sync_all` and on the directory flush.
- `locate` keeps the resolved file inside the vault and refuses a symbolic link
  on the way. `canonicalize` and `symlink_metadata` have no contracts that name
  the resolved path. The hostile tests cover links.
- An accepted path has no control or invisible character and no backslash, is
  not under `sources/`, and is not under a hidden directory, including
  look-alike spellings. The character loop and the skeleton checks have no
  contract that names those refusals. The path tests refuse them, and the
  differential corpus compares those refusals with the twin, including
  look-alike `sources` and hidden names and invisible characters.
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
  `grep -n ensures rattle/rust/crates/exo_access/src/*.rs rattle/rust/crates/exo_hash/src/*.rs rattle/rust/crates/exo_json/src/*.rs rattle/rust/crates/exo_vault/src/*.rs`
  finds none.

## Verification

From `rattle/`, with `--override_module=rattle=/home/ubuntu/rattle/rattle`,
output base `$HOME/.cache/bz-exo_write_rt`, and the shared disk cache:

- `bazel run //rt/crates/exo_write:exo_write_rt.dev` — trial passes
- `bazel run //rt/crates/exo_write:exo_write_rt.tests.dev` — trial passes
- `bazel build //rt/crates/exo_write:exo_write_rt` — proved, 40.4 s
- `bazel test //rt/crates/exo_write:exo_write_rt_test` — 109 passed, 0 failed, 59.4 s

## Size

13,199 lines of `.rt`, 52 lines of specs, 129 lines of proofs.
