# Portable Rust and native Rattle

The root Cargo workspace and the native implementation use [Rattle](https://github.com/anthropics/rattle). Rattle is a language with a Rust dialect and a proof assistant, AnTT. A proved
Rattle build compiles a crate and proves it, memory safety included, and Bazel drives
those builds. The two rewrites sit side by side in one Bazel module:

- **`crates/`: the Rust-dialect rewrite.** 36 crates of plain `.rs` files, std only,
  with no contracts. Each builds and runs its tests both with Rattle, through Bazel, and
  with ordinary `cargo` (workspace `Cargo.toml`). Rattle proves them free of
  undefined behaviour. Overflow and bad indices still panic, as in Rust.
- **`rattle/`: the native rewrite.** Crates in plain Rattle (`.rt`) with contracts, AnTT
  specs (`specs/*.antt`) and proofs (`proofs/*.antt`), as in Rattle's `examples/exprc`.
  Only Bazel builds them. Each is the twin of a crate in `crates/` (and
  `exo_notes_gate` a second one for part of `exo_notes`), is checked against it by
  differential tests, and proves totality and functional properties that its `NOTES.md`
  lists, along with its open goals. The native program and libraries link only native
  crates; the dialect ones appear in their tests, as the twins.

The original SQLite implementation is archived at `legacy-rust-final`
([decision](decisions/2026-12-23-freeze-the-original.md)). What it does is recorded in
[`fixtures/compat/`](../fixtures/compat/README.md), and the tests of `crates/` compare
the rewrite with that.

[`rattle/COMPARISON.md`](../rattle/COMPARISON.md) puts the archived Rust, the dialect rewrite and
the native rewrite side by side for `exo_hash` and `exo_graph`. It also covers what each
version guarantees, sizes and build times, what every native crate proves and leaves
open, and the weak spots the work found.

What is in git:

- `MODULE.bazel`, `.bazelversion` and `.bazelrc`: the Bazel module,
  which finds the Rattle compiler in a checkout of Rattle beside this repository.
- `rattle/TOOLCHAIN.md`: how to bootstrap the compiler and build and test both rewrites,
  and what is still unknown.
- `rattle/toolchain/proof_report.py`: records one run of the proved build as a report
  that names the revisions of Exograph and Rattle and every target's outcome
  (`rattle/toolchain/REPORT.md`).
- `rattle/CONVENTIONS.md`: the rules the crates are written to.
- `crates/`: each crate has a `BUILD.bazel` that declares a `rattle_library`
  or, for the two programs, a `rattle_binary`, and a `rattle_test` that runs the crate's
  `#[test]` functions. Some set `const_eval = True`, and four leave their test modules
  unproved with `unproved_tests`.
- `rattle/crates/`: one folder per native crate, named after its twin. The crate is
  `NAME_rt` (a library, or a binary for `exograph`), so that its differential tests can
  link the twin beside it.
  `rattle/crates/README.md` says how a crate is added. `python3 rattle/check.py`
  checks that none turns proving off or links a dialect crate outside its tests, and that
  each NOTES.md has a section on open goals.
- The theorems and other build outputs are not committed: Bazel writes them under its
  output directory, reached through the `bazel-*` links.

Before the workspace move, on a native x86-64 Linux machine, with the compiler bootstrapped
from source, the unproved builds of `TOOLCHAIN.md` pass, `/tmp/exograph --version`
prints `exograph 0.1.0`, and `bazel build //...` and `bazel test //...` pass: every crate
of both rewrites builds proved (four dialect crates leave their test modules unproved, as
above), and every test target passes.
