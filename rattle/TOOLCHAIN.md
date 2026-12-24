# Building and testing these crates with Rattle

**Status on 2026-12-22.** On a native x86-64 Linux builder with AVX2, with the compiler
bootstrapped from source, `bazel build //...` and `bazel test //...` pass from this folder:
every crate of both rewrites builds proved, and every test target passes (section 6).
Four dialect crates (exo_config, exo_graph, exo_notes, exo_syntax) leave their test
modules unproved (`unproved_tests`, section 5); no native crate does.
The Docker route of sections 1 and 2 was written for a Mac and has not been run end to
end. The commands come from Rattle's own docs, which are cited for each step.

Rattle runs only on x86-64 Linux with AVX2 (Rattle `README.md`, "Limitations" and
"Getting started"). On this Mac that means a Docker container that QEMU emulates.

**Where things are.** This folder is one Bazel module (`MODULE.bazel`, `.bazelrc`,
`.bazelversion`), and every `bazel` command below runs here. The Rust-dialect crates are
under `rust/crates/`, so their labels are `//rust/crates/NAME`. Their cargo workspace is
`rust/Cargo.toml`. Run its checks from `rust/` with the release pinned in the repository's
`rust-toolchain.toml`, the same one CI uses for the root workspace.

```sh
cd rattle/rust
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
```

Clippy respects existing crate-level exceptions, such as `collapsible_if` in `exo_cli`.
Prefer plain match arms as in [the conventions](CONVENTIONS.md). When Clippy reports
`collapsible_match`, a simple guard can work if the fallback arm has the same effect
as the old branch. Check such changes with the proved build and tests in section 5.

The native `.rt` crates go under
`rt/crates/` as `//rt/crates/NAME`, built only by Bazel (`rt/crates/README.md`).

## 1. How the toolchain is built here

The files are in `toolchain/`:

- `toolchain/Dockerfile` builds the image `rattle-builder`: Ubuntu 24.04 for
  `linux/amd64`, with build-essential, git, python3, Bazelisk installed as `bazel`, and
  rustup with no toolchain (AnTT's `rust-toolchain.toml` picks the nightly).
- `toolchain/bootstrap.sh [CHECKOUT]` (the default checkout is
  `/Users/dancarroll/Documents/github/rattle`):
  1. builds the image;
  2. creates the Docker volume `rattle-src` and copies the checkout into it at `/src`,
     leaving out `.git`. This gives `/src/rattle`, `/src/antt` and `/src/x86-model`. The
     checkout on the host is mounted read-only and is never written to;
  3. starts the detached container `rattle-bootstrap`, which runs
     `rustup target add x86_64-unknown-linux-musl` in `/src/antt` and then Rattle's
     `./bootstrap.sh` in `/src/rattle`. It prints `exit=N` when it ends.

Docker Desktop has to have **"Use Rosetta for x86_64/amd64 emulation" turned off**, so that
QEMU does the emulation: Rosetta for Linux has no AVX2, and Rattle needs AVX2. Rattle's
README asks for 32 GiB of memory to bootstrap and 16 GiB for proofs, so give Docker
Desktop that much.

How long it takes: Rattle's README says four to six hours on 12 native cores. Under QEMU
here, **stage 1 alone took about 7.5 hours**, and the later stages, in which the
compiler rebuilds itself four times, also run under emulation.

- Progress: `docker logs --tail 20 rattle-bootstrap`. Rattle's README says a healthy run
  can be silent for an hour, and that it prints a harmless note that some functions
  aren't compiled.
- Done: the log ends in `exit=0`.
- **The compiler ends up inside the volume `rattle-src`, at `/src/rattle/build/rattle`.**
  Rattle's `//:bootstrapped` target copies `build/rattle` (Rattle `BUILD.bazel`), so
  Bazel finds it there.

To rebuild after editing Rattle's compiler, Rattle's README gives
`./bootstrap.sh build/rattle`, which takes about 45 minutes natively.

## 2. A shell for building this workspace

`MODULE.bazel` finds Rattle at `../../rattle/rattle`, relative to this folder. So the
container needs this folder at `.../exograph/rattle`, with Rattle's checkout at
`.../rattle` beside it. Untested:

```sh
docker run -it --rm --platform linux/amd64 \
  -v rattle-src:/src \
  -v /Users/dancarroll/Documents/github/exograph/rattle:/host/exo:ro \
  rattle-builder bash -c '
    mkdir -p /github/exograph/rattle && ln -s /src /github/rattle &&
    tar -C /host/exo --exclude=./rust/target -cf - . | tar -C /github/exograph/rattle -xf - &&
    cd /github/exograph/rattle && exec bash'
```

This works on a copy, so Bazel's `bazel-*` links and `MODULE.bazel.lock` stay inside
the container. To bring in edits from the Mac, copy again. The first Bazel command
downloads Bazel 9.3.1 (`.bazelversion`, copied from Rattle as its `docs/REFERENCE.md`
says), rules_rust and the Rust nightly, so the container needs network access.

In the commands below, `$EXO` is `/github/exograph/rattle` and `$RATTLE` is
`/src/rattle`.

## 3. Check that Bazel can load and analyse the BUILD files

This is what Rattle does for its own outside module (`tests/outside/MODULE.bazel`):

```sh
cd $EXO && bazel build --nobuild //rust/crates/...
```

This catches errors in labels, attributes, `load` paths or `MODULE.bazel` without
compiling anything. If rules_rust complains about toolchains, see "Unknowns" below.

## 4. Unproved builds first, leaf crates first

Building is proved by default. Bring the code up without proofs first (Rattle
`README.md`, "Building without proofs"; `docs/REFERENCE.md`, `rattle build --unproved`).

**Libraries, through Bazel.** A library rule's `code` output group holds its interfaces
and objects without its proofs (Rattle `bazel/rules.bzl`, `_library_impl`). The README
uses the same flag for the standard library. Build in this order, which follows the
dependencies (each line needs only the lines above it):

```sh
cd $EXO
for c in exo_hash exo_inflate exo_json exo_diff exo_graph exo_http exo_regex exo_text exo_syntax \
         exo_sha512 exo_x25519 exo_hkdf exo_chacha exo_bignum exo_rsa exo_ecdsa \
         exo_der exo_x509 exo_trust exo_tls exo_smart \
         exo_access exo_vault exo_git exo_pack exo_fetch \
         exo_write exo_code exo_mcp \
         exo_config exo_notes exo_history exo_search \
         exo_cli exo_tools; do
  bazel build --output_groups=code //rust/crates/$c || break
done
```

Start with `exo_hash`. The audit found nothing in it that Rattle should refuse.

**The whole program, without Bazel.** `rattle build --unproved` compiles crates from
source and links them. Its form is `build NAME=ROOT[,DEPENDENCY]...`, and the standard
library comes in as `.rti` interfaces (Rattle `compiler/cli/src/arguments.rt`, `USAGE`;
README example). Run it from Rattle's folder, as the README does:

```sh
cd $RATTLE
bazel build --output_groups=code //library/{core,os,access,heap,global,alloc,std}
EXO=/github/exograph/rattle
build/rattle build --unproved --crate-name exograph --output /tmp/exograph \
    --library-crates core,os,access,heap,global,alloc,std \
    $(for c in core os access heap global alloc std; do echo $c=bazel-bin/library/$c/$c.rti; done) \
    exo_diff=$EXO/rust/crates/exo_diff/src/lib.rs,core,std \
    exo_graph=$EXO/rust/crates/exo_graph/src/lib.rs,core,std \
    exo_hash=$EXO/rust/crates/exo_hash/src/lib.rs,core,std \
    exo_http=$EXO/rust/crates/exo_http/src/lib.rs,core,std \
    exo_inflate=$EXO/rust/crates/exo_inflate/src/lib.rs,core,std \
    exo_json=$EXO/rust/crates/exo_json/src/lib.rs,core,std \
    exo_regex=$EXO/rust/crates/exo_regex/src/lib.rs,core,std \
    exo_syntax=$EXO/rust/crates/exo_syntax/src/lib.rs,core,std \
    exo_text=$EXO/rust/crates/exo_text/src/lib.rs,core,std \
    exo_access=$EXO/rust/crates/exo_access/src/lib.rs,core,std,exo_hash \
    exo_git=$EXO/rust/crates/exo_git/src/lib.rs,core,std,exo_hash,exo_inflate \
    exo_vault=$EXO/rust/crates/exo_vault/src/lib.rs,core,std,exo_hash \
    exo_sha512=$EXO/rust/crates/exo_sha512/src/lib.rs,core,std \
    exo_x25519=$EXO/rust/crates/exo_x25519/src/lib.rs,core,std \
    exo_hkdf=$EXO/rust/crates/exo_hkdf/src/lib.rs,core,std,exo_hash \
    exo_chacha=$EXO/rust/crates/exo_chacha/src/lib.rs,core,std,exo_hash \
    exo_bignum=$EXO/rust/crates/exo_bignum/src/lib.rs,core,std \
    exo_rsa=$EXO/rust/crates/exo_rsa/src/lib.rs,core,std,exo_bignum,exo_hash,exo_sha512 \
    exo_ecdsa=$EXO/rust/crates/exo_ecdsa/src/lib.rs,core,std,exo_bignum \
    exo_der=$EXO/rust/crates/exo_der/src/lib.rs,core,std \
    exo_x509=$EXO/rust/crates/exo_x509/src/lib.rs,core,std,exo_der,exo_ecdsa,exo_hash,exo_rsa,exo_sha512 \
    exo_trust=$EXO/rust/crates/exo_trust/src/lib.rs,core,std,exo_x509 \
    exo_tls=$EXO/rust/crates/exo_tls/src/lib.rs,core,std,exo_chacha,exo_ecdsa,exo_hash,exo_hkdf,exo_trust,exo_x25519,exo_x509 \
    exo_smart=$EXO/rust/crates/exo_smart/src/lib.rs,core,std,exo_tls \
    exo_pack=$EXO/rust/crates/exo_pack/src/lib.rs,core,std,exo_git,exo_hash,exo_inflate \
    exo_fetch=$EXO/rust/crates/exo_fetch/src/lib.rs,core,std,exo_git,exo_pack,exo_smart \
    exo_code=$EXO/rust/crates/exo_code/src/lib.rs,core,std,exo_git,exo_graph,exo_syntax \
    exo_mcp=$EXO/rust/crates/exo_mcp/src/lib.rs,core,std,exo_access,exo_http,exo_json,exo_regex \
    exo_write=$EXO/rust/crates/exo_write/src/lib.rs,core,std,exo_access,exo_hash,exo_json,exo_vault \
    exo_config=$EXO/rust/crates/exo_config/src/lib.rs,core,std,exo_access,exo_write \
    exo_history=$EXO/rust/crates/exo_history/src/lib.rs,core,std,exo_code,exo_diff,exo_git,exo_json,exo_syntax,exo_text \
    exo_notes=$EXO/rust/crates/exo_notes/src/lib.rs,core,std,exo_access,exo_hash,exo_text,exo_vault,exo_write \
    exo_search=$EXO/rust/crates/exo_search/src/lib.rs,core,std,exo_code,exo_git,exo_graph,exo_regex,exo_text \
    exo_cli=$EXO/rust/crates/exo_cli/src/lib.rs,core,std,exo_access,exo_config,exo_http,exo_json,exo_mcp,exo_write \
    exo_tools=$EXO/rust/crates/exo_tools/src/lib.rs,core,std,exo_access,exo_cli,exo_code,exo_config,exo_diff,exo_fetch,exo_git,exo_graph,exo_hash,exo_history,exo_json,exo_mcp,exo_notes,exo_regex,exo_search,exo_smart,exo_syntax,exo_text,exo_trust,exo_vault,exo_write \
    exograph=$EXO/rust/crates/exograph/src/main.rs,core,std,exo_cli,exo_tools
/tmp/exograph --version
```

The skeleton is the same command with `--crate-name exograph_skeleton`, the last two
crates left out, and
`exograph_skeleton=$EXO/rust/crates/exo_cli/skeleton/src/main.rs,core,std,exo_cli`.
Add `--incremental` to rebuild each time you press Enter, or `--watch` to rebuild
whenever a file changes. Rattle makes no guarantees for unproved builds: even safe code
can corrupt memory.

## 5. Proved builds and tests

A proved library's build also compiles and proves its `#[test]` functions (Rattle
`tests/runner/README.md`, "Tests are proved"). `bazel build` proves. Each crate's
`rattle_test` (`NAME_test`) runs the tests, one process per test:

```sh
cd $EXO
bazel build //rust/crates/exo_hash && bazel test //rust/crates/exo_hash:exo_hash_test
bazel build //rust/crates/exo_inflate && bazel test //rust/crates/exo_inflate:exo_inflate_test
# ... then the rest in the order of section 4, and finally:
bazel build //rust/crates/exograph && bazel test //rust/crates/...
```

While working on one crate, `bazel run //rust/crates/exo_hash:exo_hash.dev` rechecks only what
changed, and `exo_hash.tests.dev` does the same for its tests (Rattle `docs/REFERENCE.md`).

If proofs block the bring-up:

- **Run a crate's tests without proofs:** add `proved = False` to its `rattle_library`
  and to its `rattle_test`. Every crate above it then has to be unproved too, since a
  proved crate can't depend on an unproved one (`docs/REFERENCE.md`).
- **Prove the library but not a heavy test module:** add `unproved_tests = ["tests"]`
  (a nested module is written `a-b`) to the library, and `proved = False` to its
  `rattle_test` (`tests/runner/README.md`).
- There is **no `rattle test` command**. The CLI's steps are `build`, `interface`,
  `test-list` and the like, and only the Bazel `rattle_test` rule runs tests.

## 6. The native crates, and both rewrites together

The native crates in `rt/crates/` build only with Bazel. Each folder's library is
`NAME_rt` and its tests are `NAME_rt_test` (`rt/crates/README.md`). `exograph` is a
program, so its `exograph_rt` is a `rattle_binary`:

```sh
cd $EXO
python3 rt/check.py                    # every native crate keeps the rules (below)
bazel build //rt/crates/...            # proves every native crate, tests included
bazel test //rt/crates/...             # runs them, differential tests against the twins included
bazel build //rt/crates/exo_hash:exo_hash_rt && bazel test //rt/crates/exo_hash:exo_hash_rt_test
bazel run //rt/crates/exo_hash:exo_hash_rt.dev   # rechecks what changed while editing; no verdict
bazel build //... && bazel test //...  # both rewrites
python3 rt/check.py --bazel bazel      # the rules, then a build and a test of every native crate by label
```

`rt/check.py` needs only Python 3. It fails a crate that turns proving off (`unproved`,
`unproved_tests`, or any `proved` but a literal `True`), lacks a `rattle_test` of its
library (or binary) or its root file, has a root in the Rust dialect, depends on
anything but Rattle and the native crates outside its `test_deps`, keeps anything but
`.antt` in `proofs/` or `lemmas/`, or has a `NOTES.md` with no section on open goals (a
heading `## Open`, `## Open goals ...` or `## Not proved ...`). It also fails a
`BUILD.bazel` that is more than rule calls and constants, such as one that calls a
macro, since a macro could hide a setting; a folder of `rt/crates/` with no
`BUILD.bazel`; and any `.rs` file under `rt/`. `--table` prints the size table of
`COMPARISON.md`, and `--missing` lists the dialect crates that have no native crate yet.
Its own tests are `python3 rt/check_test.py`. With `--bazel`, startup options go in the
command and the options of `build` and `test` in `--bazel-flags`, as in
`python3 rt/check.py --bazel 'bazel --output_base=OUT' --bazel-flags=--disk_cache=CACHE`.

A build of `//...` leaves more than 13 GB in Bazel's output base. Where that is too much,
build and test the packages in parts with one `--disk_cache`, and delete the output base
between them.

A Rattle checkout that is not at `../../rattle/rattle` can be named on the command line
with `--override_module=rattle=/path/to/rattle/rattle`, after the verb.

## 7. Recording a run for a release candidate

A sentence such as "everything builds proved" does not say which sources it is about.
`toolchain/proof_report.py` runs the proved build and the tests of section 6 and writes a
report that does (`toolchain/REPORT.md`):

```sh
cd $EXO
python3 toolchain/proof_report.py run --out REPORT.json   # rt/check.py, then bazel test //...
python3 toolchain/proof_report.py show REPORT.json
```

The report names the commits of Exograph and Rattle, the digest of the compiler, Bazel's
version and the machine's architecture. It lists every target of the module with its
outcome, the failed ones and the ones that never ran included, and the crates and test
modules whose proving is off. It says whether the proved build ran or only the checker
(`NAME.dev`, with `--mode checker`). A run that is interrupted or killed leaves a report
that says so, and only a finished run that proved and passed everything, on committed
sources, prints `ALL CLEAR`. `--bazel` and `--bazel-flags` are as for `rt/check.py`.

What cargo builds and tests is not in the report: ordinary CI answers for that, and a
release candidate needs both. `toolchain/runs/` has a complete run and an interrupted one,
and `python3 toolchain/proof_report_test.py` runs the tool's own tests.

## What changed in this workspace for Rattle (2026-12-19)

- Tests that only cargo can run (they start `git`, use `env!("CARGO_MANIFEST_DIR")`, or
  read this repository) are now cargo integration tests, which Rattle never reads, since
  its rules take only `src/**`: `exo_git/tests/git.rs`, `exo_history/tests/git.rs`,
  `exo_code/tests/repo.rs`, `exo_search/tests/repo.rs` and `exo_write/tests/gitinit.rs`.
  `exo_cli/tests/reference.rs` already was one. Nothing in `src/` uses
  `std::process::Command` or `env!` any more.
- `const_eval = True` is set on exo_cli, exo_config, exo_git, exo_http, exo_json, exo_mcp,
  exo_tools and exo_write.
- Every crate has a `rattle_test`. The exception is the skeleton binary, which has no
  tests.
- `exograph_skeleton` is now its own package, `rust/crates/exo_cli/skeleton/`.
- `proofs/.gitkeep` is removed from every crate. Rattle's `_check_proofs_folder` fails a
  package whose `proofs/` holds anything but `.antt` files, and Bazel's glob matches
  dotfiles.
- `.bazelversion`, `.bazelrc`, and a rules_rust toolchain in `MODULE.bazel` were added.

## What changed for the split into `rust/` and `rt/` (2026-12-21, issue #10)

- The crates, `Cargo.toml` and `Cargo.lock` moved from this folder to `rust/`, so the
  labels are `//rust/crates/...`. The native `.rt` crates go in `rt/crates/`.
- `exo_mcp/tests/contract.rs` is a new cargo-only integration test. It fails if it cannot
  read `docs/contract/tools-v2.json`, where the unit test it replaces passed when it found
  no file. `exograph/tests/reference.rs`, added with the indexer (issue #8), is the other
  cargo-only test that the list above lacks. It and `exo_cli/tests/reference.rs` read
  `fixtures/compat/` since issue #347, through the crate `rust/compat/`, which has no
  `BUILD.bazel`: only cargo builds it.

## Unknowns until the compiler exists

- **The rules_rust block in `MODULE.bazel` and `.bazelrc`.** Rattle builds AnTT with
  rules_rust. Its MODULE.bazel says that "rules_rust reads only the root module's
  settings, so another root picks the compiler itself", so this module repeats Rattle's
  nightly and flags. Rattle's `tests/outside` doesn't, but it only runs `--nobuild`. If
  this block clashes, delete it, and the `channel=nightly` line of `.bazelrc`, to match
  `tests/outside` exactly.
- **Whether exo_json needs `const_eval`.** Its `static NULL: Value` calls nothing, but its
  type holds std types. It is set to be safe, and it costs only build parallelism. The
  other seven crates call std `const fn`s (`AtomicU32::new`, `Duration::from_secs`) in a
  constant or static, which Rattle's `docs/REFERENCE.md` says needs `const_eval`.
- **Proof budgets.** exo_syntax has about 32,600 library lines. REFERENCE.md warns that
  very large crates come close to AnTT's step limit. If it fails, split it by language
  or mark it `proved = False`. exo_tools and the crates above it then have to be
  unproved too.
- **Loopback sockets in the sandbox.** The tests of exo_cli, exo_http, exo_mcp,
  exo_smart and exo_tools open loopback sockets, and their `rattle_test`s carry the tag
  `needs_loopback`, as Rattle's do. So do the native `exo_cli_rt_test`,
  `exo_http_rt_test`, `exo_mcp_rt_test`, `exo_smart_rt_test` and `exo_tools_rt_test`. `.bazelrc` turns the sandbox's network off, as
  Rattle's does. If those tests fail for that reason, run them with
  `--sandbox_default_allow_network=true`.
- **exo_write's module named `core`.** In a `.rs` root, `core` is also a name for `std`.
  Whether a crate module called `core` shadows it as it does in rustc is unknown. If it
  doesn't, rename the module.
- **Test sizes.** Most are `medium`, exo_hash and exograph are `small`, and exo_syntax and
  exo_search are `large`. These are guesses, since nobody has measured how fast Rattle's
  dev builds run tests.
- **Behaviour that cargo can't show.** Rattle's Unicode tables are version 17, and this
  rustc's are 18. `f64::ln` may differ from Rust's in the last bit. The dialect's
  `HashMap::new()` has a fixed seed.
- **The unproved CLI command.** Whether `build` takes several crates from source in one
  call, as above, or needs each library's `.rti` built first, is read from its usage
  text and has not been tried.
