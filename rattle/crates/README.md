# The native Rattle rewrite

Crates written in plain Rattle (`.rt`) with contracts, their AnTT specs and proofs
(issue #10, phases 2 and 3). They sit beside the Rust-dialect crates in `../../crates/`
and are built only by Rattle: there is no `Cargo.toml` here, because cargo cannot read
`.rt` with contracts.

## Adding a crate

A crate is a folder `rattle/crates/NAME/`, and Bazel finds it as `//rattle/crates/NAME`
with no change to any shared file: `rattle/MODULE.bazel` already holds both trees.

```
rattle/crates/NAME/
  BUILD.bazel     rattle_library (root src/lib.rt by default), or rattle_binary for a
                  program (root src/main.rt), and rattle_test
  NOTES.md        what is proved, open goals and why (a `## Open goals` section, "None." if
                  there are none), library gaps with the search run
  src/*.rt        the code, contracts and #[test] functions
  specs/*.antt    the AnTT twins of the functions that contracts use
  proofs/*.antt   loop invariants and measures (Invariants.antt), answers to open goals (Lib.antt)
```

A minimal `BUILD.bazel`. The library is `NAME_rt`, so that its differential tests can link
the Rust-dialect twin `//crates/NAME` beside it through `test_deps`:

```starlark
load("@rattle//bazel:rules.bzl", "rattle_library", "rattle_test")

rattle_library(
    name = "NAME_rt",
    deps = ["@rattle//library/std"],
    test_deps = ["//crates/NAME"],
    visibility = ["//visibility:public"],
)

rattle_test(
    name = "NAME_rt_test",
    size = "small",
    crate = ":NAME_rt",
)
```

From `rattle/`: `bazel build //rattle/crates/NAME:NAME_rt` proves the crate,
`bazel test //rattle/crates/NAME:NAME_rt_test` runs its tests, and
`bazel run //rattle/crates/NAME:NAME_rt.dev` rechecks only what changed (TOOLCHAIN.md,
section 6). `python3 rattle/check.py` checks the rules below for every crate, and
`rattle/COMPARISON.md` has a row for each one.

## Rules

- `../../CONVENTIONS.md` applies, except that sources are `.rt` and carry contracts.
- Touch only your own crate's folder.
- A library or program depends on native crates only (`//rattle/crates/...`). The dialect
  crates are the twins, and only tests link them, through `test_deps`.
- `proofs/` may hold only `.antt` files (Rattle's rules fail the package otherwise), so
  no `.gitkeep` there.
- No `.rs` files under `rattle/`, fixtures included: the repository's audit
  (`tests/audit_p0_10.rs`) reads every tracked `.rs` file. Name a Rust text fixture
  `.rs.txt`.
- No goal is closed by weakening a contract or with `proved = False`. If a property
  cannot be proved, `NOTES.md` names the open goal and why.
