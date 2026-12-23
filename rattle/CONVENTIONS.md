# Conventions for the Rattle sources

Exograph is being written again in Rattle (github.com/anthropics/rattle), on the `rattle`
branch, under this folder. The Rust implementation at the repository root stays as it is
and is the behavioural reference.

## Where things are

- Rattle's checkout: `/Users/dancarroll/Documents/github/rattle` (language in `rattle/`,
  proof assistant in `antt/`, skills in `skills/`).
- Read once: `rattle/docs/GUIDE.md`, `rattle/tests/dialect/README.md`, `skills/rattle/SKILL.md`.
- The Rust reference: `../src`, `../tests`, `../docs/contract/`, `../docs/CONTRACT.md`.
- The crates: `rust/crates/NAME`, Bazel label `//rust/crates/NAME`. `rust/platform` is
  built by cargo only. This folder is the
  Bazel module; the cargo workspace is `rust/Cargo.toml`. The native `.rt` crates go in
  `rt/crates/NAME` (`//rt/crates/NAME`, no cargo), as `rt/crates/README.md` says.

## How a crate is written

Rattle only compiles on x86-64 Linux, and its compiler takes hours to bootstrap. Until a
builder exists, every crate is written so that two toolchains accept it:

1. **Rattle's Rust dialect.** Sources are `.rs` files, which Rattle reads as the Rust
   dialect (overflow and bad indices panic, types drop as in Rust). No contracts yet.
2. **cargo, as the local check.** `cd rattle/rust && cargo test -p CRATE` must pass on
   this machine. This is the only compiler feedback available today, so use it constantly.

The crates in `rust/crates/` stay in the Rust dialect. Contracts and proofs go in the
native rewrite instead: a crate in `rt/crates/NAME`, written in `.rt` with its `specs/`
and `proofs/` filled in (`rt/crates/README.md`).

## Rules

- **std only.** No dependencies outside this workspace, no `build.rs`, no procedural
  macros. Built-in derives (`Debug`, `Clone`, `Copy`, `PartialEq`, `Eq`, `PartialOrd`,
  `Ord`, `Hash`, `Default`) are fine.
- **The Cargo-only platform crate.** `rust/platform/` (`exo_platform`) is the one
  exception to "std only": what the program cargo builds must do and Rattle's std cannot,
  such as starting a program or waiting for a signal. It fills a seam that a dialect
  crate defines (`exo_cli`'s `Runner` and `Shutdown`, `exo_tools`' `VaultGit`), whose default keeps the Rattle
  build working. It has no `BUILD.bazel`, only `rust/crates/exograph/cargo/main.rs` names
  it, and a crate from crates.io it uses is recorded in `../docs/DEPENDENCIES.md`.
- **No `unsafe`.** The workspace forbids it.
- **A panic aborts the process in Rattle.** There is no unwinding. Library code returns
  `Result` or `Option` for every failure an input can cause; never `unwrap`, `expect`,
  index or slice on data that came from outside without a check first. Arithmetic on
  untrusted sizes uses `checked_*`.
- **Check each std API you use exists in Rattle.** Search
  `/Users/dancarroll/Documents/github/rattle/rattle/library/` with a search that follows
  symbolic links, e.g. `grep -RnE 'fn NAME\b' library/{core,alloc,std}/src library/third_party`.
  Most files under `library/{core,alloc,std}/src` are links into
  `library/third_party/rust/{core,alloc,std}/src` (and a few into other
  `library/third_party/*/`), which `grep -r` and `rg` without `-L` silently skip; that is
  how `Vec::resize`, `copy_from_slice` and a dozen others were wrongly noted as missing.
  Search for `fn NAME`, not `u32::NAME`: number methods are written once in macros over
  `$T`, and the dialect's own versions live in `lang/rust/`. The library lacks rarer
  methods, cannot start a process, and has no `mmap`. If something is missing, write it
  yourself or pick another API, and list it in your crate's `NOTES.md` with the search
  you ran.
- **Write for later proof.** Prefer `for` loops, plain `match` arms, indices and `&mut`
  over long iterator chains, closures that capture `&mut`, `dyn`, `Cell`/`RefCell` and
  match guards. Small functions with one job. No recursion without an explicit depth
  limit (a stack overflow kills the process).
- **Small crates.** A build reproves a whole crate after any edit, so keep a crate near
  a thousand lines of code where a clean split exists; say in `NOTES.md` where it should
  be split if it grows past that.
- **Not in Rattle:** `static mut`, `union`, `repr(packed)`, `asm!`, `core::arch`,
  `include_bytes!`, `cfg` other than `cfg(test)` in files that will carry contracts.
- **Tests** are `#[test]` functions in the crate (Rattle runs them too, and every proved
  build compiles and proves them). Port the Rust reference's unit tests for the code you
  port, and add cases for hostile input. A test that only cargo can run (it starts a
  process, uses `env!("CARGO_...")`, or reads files outside the crate) goes in a cargo
  integration test, `rust/crates/X/tests/NAME.rs`: Rattle's rules read only `src/**`. If it
  needs private items, gate its module with `#[cfg(all(test, panic = "unwind"))]` (Rattle
  fixes `panic = "abort"`), with a comment saying why.
- **BUILD.bazel** has the crate's `rattle_library` (or `rattle_binary`) and a
  `rattle_test`, and its `deps` match `Cargo.toml`. Add `const_eval = True` when a
  `const` or `static`, in tests too, calls a library function (`AtomicU32::new`,
  `Duration::from_secs`) or uses `thread_local!`. `env!` sees only the rule's
  `crate_env`. `proofs/` and `lemmas/` may hold only `.antt` files (Rattle's
  `bazel/rules.bzl` fails the package otherwise, so no `.gitkeep` there). TOOLCHAIN.md
  says how to build and test.
- **Same behaviour as the Rust reference** wherever one exists: same accepted inputs,
  same outputs byte for byte, same error cases. Note every deliberate difference.

## Working alongside other agents

- Touch only your own crate's folder. Do not edit `rattle/rust/Cargo.toml`, other
  crates, or anything outside `rattle/`.
- Do not commit, push, or change branches.
- Never stop processes by name or pattern: no `pkill`, `killall`, or `kill` fed from
  `pgrep`. A pattern such as `cat` matches every path under `/Applications/`, and on
  2026-12-19 exactly that closed the user's editors and Docker and destroyed a
  five-hour build. Stop only a process you started, by the PID you recorded when you
  started it, and give long commands a timeout instead of killing them afterwards.
- Each crate has a `NOTES.md`: what is done, what is not, the public API in brief, std
  APIs that Rattle lacks, and the properties worth proving first.
