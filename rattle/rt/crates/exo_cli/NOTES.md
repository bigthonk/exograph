# exo_cli (native): `exo_cli_rt`

The `exograph` command line of `rattle/rust/crates/exo_cli`, written again in Rattle
(issue #10). Bazel target and crate name `exo_cli_rt` (`//rt/crates/exo_cli:exo_cli_rt`),
so the differential tests can link the Rust twin `//rust/crates/exo_cli` beside it.
Dependencies stay on the Rust-dialect crates: `exo_access`, `exo_config`, `exo_http`,
`exo_json`, `exo_mcp` and `exo_write`. No other stream's `rt` crate is used.

| Module | Holds | Proof |
|---|---|---|
| `args.rt` | usage text, `Who`, `Command`, `parse_args`, `utf8_args`, and the message helpers | plain Rattle; every function `#[total]` |
| `clients.rt` | `Client`, `shell_quote`, and the client registration that talks to the file system | `Client::{name,label,parse}` and `shell_quote` are `#[total]`; the rest is `#[unconfined]` |
| `fit.rt`, `init.rt`, `run.rt`, `serve.rt`, `status.rt`, `tools.rt` | answer fitting, `init`, dispatch, the servers, `status`, the tool seam | `#![dialect(Rust)]`, every function `#[unconfined]` |
| `tests.rt` | the twin's 30 tests | Rust dialect, each test `#[unconfined]` |
| `differential.rt` | parser and `run_main` compared with `//rust/crates/exo_cli` | Rust dialect, each test `#[unconfined]` |

## What is proved

`bazel build //rt/crates/exo_cli:exo_cli_rt` checks the crate. No `proved = False`, no
`unproved` module, no axiom.

1. **Argument parsing is total.** `parse_args`, `utf8_args`, `looks_like_option`,
   `unknown_option_message`, `unexpected_argument_message`, `quote_debug`, `value_of`,
   `Who::is_empty`, `Client::{name,label,parse}` and `shell_quote` are `#[total]`: each
   returns for every input, with no panic, no out-of-bounds index, and no IO. Loop
   invariants in `proofs/Invariants.antt` keep every index inside its slice. `value_of`
   ensures that the cursor `at` only moves forward, by at most one, and stays within
   `args` when it started there.
2. **An unknown flag is rejected deterministically.** `looks_like_option` ensures
   `result ≡ specs.looks_like_option arg.now`: true exactly when the first byte is `-`
   (byte 45), and false for the empty argument. When `parse_args` meets an argument that
   is not a flag it knows, and that argument looks like an option, it returns
   `Err(unknown_option_message(arg))`. That message is `"unknown option "` followed by
   `quote_debug` of the flag alone, so the same flag always produces the same text.
   Both functions are `#[total]`, so the refusal does not depend on anything else.
3. **The differential corpus matches the Rust twin.** `differential_parser_matches_the_rust_twin`
   parses 42 argument lists, each with and without the default root `/home/a/exograph`,
   and requires the same `Ok` command or the same error text as `exo_cli::parse_args`.
   `differential_output_matches_the_rust_twin` runs 14 command lines through both
   `run_main` functions with empty input and requires the same exit code, standard
   output and standard error. `bazel test //rt/crates/exo_cli:exo_cli_rt_test` passed
   both, and the twin's 30 tests: 32 passed, 0 failed.

## Open goals

The stream asked for the three properties above. The twin's NOTES also lists these,
which this crate does not state as contracts:

- The exit code is 0, 1 or 2, and 2 exactly when `parse_args` or `utf8_args` failed.
  `run_main` is unconfined, so that claim is checked by the ported tests and by the
  differential output test, not by a contract.
- `add_server` only adds keys.
- `shell_quote` round-trips through a POSIX shell. `shell_quote` is `#[total]`; the
  round-trip is the ported test `the_launch_line_and_its_quoting`.
- `fit_answer` never grows an answer past its marks and never touches a location.
- `SessionTools::call` serves at most 256 KiB, and no error names the root.
- `init` on an existing root writes nothing under it.

`parse_args` itself has no `ensures` that names the returned command. The command and
the error text are compared with the twin on the corpus, and the ported tests
`commands_parse_as_the_reference_parses_them`, `usage_errors_have_the_reference_text`
and `no_argument_list_makes_the_parser_panic` cover the twin's cases.

## Why the command modules are the Rust dialect

A confined plain-Rattle function cannot call a crate whose root is a `.rs` file.
`exo_access`, `exo_config`, `exo_http`, `exo_json`, `exo_mcp` and `exo_write` are such
crates, and `serve`, `init`, `call`, `sync` and the credential commands all call them.
Plain Rattle also rejected `Hosted<CliHost<S, L>>` ("no bound in scope") and `==` on
those crates' types. Those modules are therefore `#![dialect(Rust)]`, and every
function in them is `#[unconfined]`. The parser, which is the part this stream proves
total, stays plain Rattle.

Derived `Debug` of `Config`, `Value`, `Caller` and `ToolError` may do IO, so those
derives are not on this crate's types. A derived `Drop` of a dialect type may panic,
so `Failure`, `CliHost`, `HttpServer`, `HttpStopper`, `SyncDone` and `SessionTools`
have a written `Drop` with no body: the fields still drop, and a pattern may name them.
`HttpServer::run` destructures every field. `run_main` matches `&failure`.

## Differences from the Rust twin

Behaviour is the twin's unless listed here. The differential tests and the ported
tests check it.

- `ROOT_ENV` is the string `"EXOGRAPH_ROOT"`, written in `args.rt`, so the parser does
  not call `exo_config`. The twin reads `exo_config::init::ROOT_ENV`, which holds the
  same name.
- Parser messages are built with `push_str`, not `format!`, because `format!` is not
  known to be total. `quote_debug` writes Rust `Debug` for `"`, `\`, newline, return
  and tab, and writes every other character as itself. The corpus and the twin's tests
  use those characters, and the messages matched.
- `format!` remains in the unconfined client-registration code, as in the twin.
- The skeleton binary `exograph-skeleton` is not part of this crate. The twin builds it
  from `skeleton/`, a separate package.

## Library gaps

- `format!` and `Display` are not accepted inside a `#[total]` function. Search:
  the `.dev` check refused `format!` in `args.rt` until the messages used `push_str`.
- A plain-Rattle module cannot name a type from a crate whose root is `.rs`, and cannot
  use `==` on that crate's types. The command modules are the dialect for that reason.
- A dialect trait bound cannot say `Drop`.
- `Ok(())` cannot be written in a clause; this crate's parser contracts do not need it.
- In a loop invariant a reference is written `.now`; in a measure the reference stands
  for what it points to, with no `.now`.
- The empty list in a spec is `[]` from the prelude.

## Size and build

| | Lines |
|---|---|
| Code (`src/*.rt` without tests) | 3,372 |
| Tests (`tests.rt` and `differential.rt`) | 1,678 |
| Specs (`specs/*.antt`) | 9 |
| Proofs (`proofs/*.antt`) | 72 |

The crate is over the conventions' thousand lines. The clean split is the total parser
(`args`, `Client`, `shell_quote`) and the command shell that calls the dialect crates.

From `rattle/`, with a private output base, the shared disk cache, and
`--override_module=rattle=/home/ubuntu/rattle/rattle`:

- `bazel build //rt/crates/exo_cli:exo_cli_rt` completed successfully in 56.8 s, with
  Rattle's library already in the disk cache.
- `bazel test //rt/crates/exo_cli:exo_cli_rt_test` passed in 25.3 s (the test itself
  0.5 s): 32 passed, 0 failed.
- `bazel run //rt/crates/exo_cli:exo_cli_rt.dev` and `exo_cli_rt.tests.dev` each printed
  `exo_cli_rt passes its trial.`
