# exograph (native): `exograph_rt`

The `exograph` program written again in plain Rattle, with contracts, AnTT specs and
proofs (issue #10). Bazel target and crate name `exograph_rt`
(`//rt/crates/exograph:exograph_rt`), so that it can sit beside the Rust twin
`//rust/crates/exograph:exograph`.

The twin's whole `main` is `exo_cli::run_process(exo_tools::Source::new())`: `exo_cli`
skips the program name, turns the arguments into text, parses them, runs the command and
gives the exit code. This crate does startup, the top of the dispatch and the exit codes
of what it answers itself in proved `.rt`, and hands every command to
`//rust/crates/exo_cli` with `//rust/crates/exo_tools` plugged into its seam, as the twin
does. It depends on the `//rust/crates` crates only, never on another stream's `rt` crate.

| Module | Holds | Contracts |
|---|---|---|
| `main.rt` | `main`: reads `std::env::args_os()`, calls `shell::run`, gives `ExitCode::from(code)` as the twin does | `#[unconfined]` (it does IO), proved free of undefined behaviour |
| `startup.rt` | `program_args`, `text_args`, `Plan`, `plan` | `#[total]`; `program_args` gives `drop 1 argv`; `text_args` gives the arguments themselves or one that is not UTF-8; `plan` composes them with `route` |
| `dispatch.rt` | `Word`, `Problem`, `Answer`, `Route`, `route`, `route_reads_two_words` | `#[total]`; `route` returns its twin `specs.route` (`specs/Exograph.antt`), the table at the top of `exo_cli::parse_args` |
| `exit.rt` | `EXIT_OK`, `EXIT_FAILED`, `EXIT_USAGE`, `answer_exit` | `#[total]`; the exit code of each answer, tied to its twin `specs.answer_exit` |
| `shell.rt` | printing the answers (`--version`, `--help`, usage errors) and `delegate`, which calls `exo_cli::run_main` | `#[unconfined]`, no functional contract; differential-tested |
| `tests.rt` | unit tests, and differential tests against `exo_cli` (Rust dialect) | proved safe, run by `rattle_test` |

## What is proved

`bazel build //rt/crates/exograph:exograph_rt` proves every function: no undefined
behaviour anywhere, `#[total]` where marked, and these contracts. No `proved = False`,
no `unproved` module, no axiom, no goal answered by hand: the default tactic (`auto`
with `append-nil` and `append_assoc`) and one loop invariant close every goal.

1. **Startup is total and keeps the arguments.** `program_args(argv)` ensures
   `result ≡ drop 1 argv`: the arguments after the program name, nothing for an empty
   `argv`. `text_args(args)` ensures `Ok texts → texts ≡ args` (each argument as text,
   byte for byte, in order) and `Err bad → ¬ IsUtf8 bad`. Its loop invariant
   (`proofs/Invariants.antt`) is "what is converted, then what is left, is what came
   in".
2. **Argument dispatch is total, and is the table of `exo_cli::parse_args`.**
   `route(args)` ensures `result ≡ specs.route args.now`. The twin says: no word is
   `NoCommand`; `--version`/`-V` is `Version`; `--help`/`-h`/`help` is `Help`; `init`,
   `serve`, `sync`, `call` run; `credential` needs `issue`/`revoke`/`list` (which run)
   or `--help`/`-h` (help), else `CredentialNeedsSub`/`UnknownCredential`; any other
   first word is `UnknownCommand`. The words are written in the twin as the UTF-8 bytes
   that `==` on `&str` compares (`text_eq`).
3. **Startup and dispatch together.** `plan(argv)` is what `main` runs. It ensures
   `NotText bad → ¬ IsUtf8 bad` and `Routed texts r → (texts ≡ drop 1 argv) × (r ≡
   specs.route texts)`: every `argv` gets exactly one plan, and it is the route of the
   arguments after the program name.
4. **Dispatch reads at most two words.** `route_reads_two_words(first, second)` does
   nothing when it runs; its contract is the theorem `∀ more, specs.route (first ∷
   second ∷ more) ≡ specs.route [first, second]`, so everything after the first two
   words is read by `exo_cli` alone.
5. **The exit codes of what this crate answers.** `answer_exit(answer, written)` ensures
   `result ≡ specs.answer_exit answer written`, and the two clauses that say it in
   terms of the constants: a usage error is `EXIT_USAGE` (2) whatever was written; help
   and version are `EXIT_OK` (0) when their text was written and flushed, else
   `EXIT_FAILED` (1). These are `exo_cli`'s codes for the same command lines
   (`exo_cli/src/run.rs`); `the_exit_codes_are_exo_clis` checks the constants, and the
   differential tests check every code.

### What the twins trust

The twins say what this crate's code does; that they say what `exo_cli` does is checked
by tests, not proved, because `exo_cli` is a Rust-dialect crate with no contracts:

- `specs.route` against `exo_cli::parse_args`: `the_dispatch_is_exo_clis` runs both on
  every command line of up to three words from 24 words (14,425 lines): the same
  version/help answers, the same usage messages, and a command `exo_cli` parses as the
  one routed (or as help, for `--help` among its flags, or refuses it for its flags,
  never with the table's messages).
- What is printed: `what_is_answered_here_is_printed_as_exo_cli_prints_it` (every
  answered line of up to two words: standard output, standard error and exit code
  against `exo_cli::run_main`), `a_failed_write_is_answered_as_exo_cli_answers_it`
  (a full standard output, and one that fails to flush),
  `an_argument_that_is_not_text_is_a_usage_error_as_in_exo_cli`.

### Planted bugs

Each of these left an open goal in `bazel run //rt/crates/exograph:exograph_rt.dev`, so
the contracts are not vacuous: `route` without `-V`; `credential list` routed as
`revoke`; `credentials` for `credential`; help that was not written exiting 0;
`program_args` dropping the last argument instead of the first; `text_args` keeping an
argument twice; `route_reads_two_words` stated for one word (false for `credential`);
and `plan`'s clause with the program name kept. Changing the version text or dropping
the `{:?}` from the unknown-command message failed both differential tests (6 cases of
`exograph_rt_vs_rust` and 3 in-process tests).

## The binary against the twin

`bazel test //rt/crates/exograph:exograph_rt_vs_rust` builds both binaries and runs them
on the same 26 cases (BUILD.bazel, `_CASES`): no arguments, every answered word, usage
errors with text that `Debug` escapes, arguments that are not UTF-8, a closed and a full
standard output, bad flags, a missing root, the default root, and, in a fresh root,
`init` twice, `credential list`/`revoke`, four `call`s, two `sync`s and a whole stdio
MCP session (`initialize`, `tools/list`, three `tools/call`s, `ping`). Each binary is
copied to the same path and run with an empty environment, so standard output, standard
error and every exit code are compared byte for byte; the test also pins the exit codes
that both give. A Rattle program cannot start another (Rattle's `GUIDE.md`, "What is
missing"), so a `genrule` runs the binaries and writes a report, and `file_test` (from
`@bazel_tools`, since this module has no `rules_shell` and Bazel 9 has no native
`sh_test`) checks it.

`rattle_test`'s `test_deps` name `//rust/crates/<twin>` in the other streams; here the
twin is a binary, which no test can link, so the in-process differential tests call
`exo_cli` (already a dependency), and the binary test above runs the twin itself.

## Open goals and what is not claimed

No goal is open. What the contracts leave unsaid:

- **The commands.** `init`, `serve`, `sync`, `call` and `credential ...` run in
  `exo_cli` and `exo_tools`, Rust-dialect crates with no functional contracts. Their
  exit codes are whatever `exo_cli::run_main` returns, passed to `ExitCode::from`
  unchanged, as in the twin. `exo_cli` parses the whole line again (it exposes only
  `run_main` as an entry point, not its `run`), so for a routed line the dispatch is
  done twice, to the same answer.
- **`main` and `shell`.** They do IO, so they are `#[unconfined]` and cannot be total or
  have an `ensures` (`GUIDE.md`, "Contracts"). Their text is compared with `exo_cli`'s
  by the tests.
- **That the messages are `exo_cli`'s.** `shell::usage_message` writes the four
  messages of the table with `format!("{:?}")`, as `parse_args` does; the tests compare
  them, no contract states them.

## Library gaps

- No process can be started from Rattle, so the binary-against-binary test is a
  `genrule` and a `file_test`, outside Rattle.
- `std::io::Write`'s methods have no functional contracts, so "help exits 0 exactly when
  its text was written" is proved of `answer_exit` given `written`, not of the write.
- A Rust-dialect crate is unconfined, so nothing that calls `exo_cli` can be `#[total]`;
  the native crate keeps those calls in `shell.rt` and `main.rt`.
