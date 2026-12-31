# exograph (native): `exograph_rt`

The `exograph` program written again in plain Rattle, with contracts, AnTT specs and
proofs (issue #10). Bazel target and crate name `exograph_rt`
(`//rattle/crates/exograph:exograph_rt`), so that it can sit beside the Rust twin
`//crates/exograph:exograph`.

The twin's whole `main` is `exo_cli::run_process(exo_tools::Source::new())`: `exo_cli`
skips the program name, turns the arguments into text, parses them, runs the command and
gives the exit code. This crate does startup, the top of the dispatch and the exit codes
of what it answers itself in proved `.rt`, and hands every command to the native
`exo_cli_rt` (`//rattle/crates/exo_cli`) with `exo_tools_rt::Source` plugged into its seam,
as the twin hands them to `exo_cli` with `exo_tools`.

## Dependencies

| Dependency | For |
|---|---|
| `//rattle/crates/exo_cli:exo_cli_rt` | the commands (`run_main`, `Platform`, `NoRunner`, `NoSignals`), the version and the usage text |
| `//rattle/crates/exo_config:exo_config_rt` | the root of a command without `--root` (`init::default_root`) |
| `//rattle/crates/exo_tools:exo_tools_rt` | the eight tools, the index and `sync` (`Source`) |

The crate names no Rust-dialect crate. `exo_cli_rt`'s tool seam is written in the
native types (`exo_json_rt`, `exo_access_rt`, `exo_config_rt`, `exo_mcp_rt`), and
`exo_tools_rt::Source` implements it with the native tools. No crate the program links
is a Rust-dialect twin.
The dialect `exo_cli`, `exo_config` and `exo_tools` are `test_deps`: the tests' twin is
the Rust binary's `main`, `exo_cli::run_main` with `exo_tools::Source`.

| Module | Holds | Contracts |
|---|---|---|
| `main.rt` | `main`: reads `std::env::args_os()`, calls `shell::run`, gives `ExitCode::from(code)` as the twin does | `#[unconfined]` (it does IO), proved free of undefined behaviour |
| `startup.rt` | `program_args`, `text_args`, `Plan`, `plan` | `#[total]`; `program_args` gives `drop 1 argv`; `text_args` gives the arguments themselves when all are UTF-8, else the first that is not; `plan` composes them with `route` |
| `dispatch.rt` | `Word`, `Problem`, `Answer`, `Route`, `route`, `route_reads_two_words` | `#[total]`; `route` returns its twin `specs.route` (`specs/Exograph.antt`), the table at the top of `exo_cli::parse_args` |
| `exit.rt` | `EXIT_OK`, `EXIT_FAILED`, `EXIT_USAGE`, `answer_exit` | `#[total]`; the exit code of each answer, tied to its twin `specs.answer_exit` |
| `shell.rt` | `run` (the program over given streams), printing the answers (`--version`, `--help`, usage errors), and `delegate`, which calls `exo_cli_rt::run_main` with `exo_tools_rt::Source` | `#[unconfined]`; `run` and `answer_with` have contracts on their exit codes; what they print is differential-tested |
| `tests.rt` | unit tests, and differential tests against `exo_cli` (Rust dialect) | proved safe, run by `rattle_test` |

## What is proved

`bazel build //rattle/crates/exograph:exograph_rt` proves every function: no undefined
behaviour anywhere, `#[total]` where marked, and these contracts. No `proved = False`,
no `unproved` module, no axiom, no goal answered by hand: the default tactic (`auto`
with `append-nil`, `append_assoc` and two lemmas by induction in `proofs/Facts.antt`,
`all_utf8-snoc` and `all_utf8-middle`) and one loop invariant close every goal.

1. **Startup is total and keeps the arguments.** `program_args(argv)` ensures
   `result ≡ drop 1 argv`: the arguments after the program name, nothing for an empty
   `argv`. `text_args(args)` ensures `Ok texts → texts ≡ args × AllUtf8 args` (each
   argument as text, byte for byte, in order, and every one UTF-8) and `Err bad →
   FirstNotUtf8 args bad` (`args ≡ before ++ bad ∷ after` with every argument of
   `before` UTF-8 and `bad` not). Between them the two clauses decide the result: `Ok`
   exactly when every argument is UTF-8, and otherwise the first that is not, as
   `exo_cli::utf8_args` reports it. Its loop invariant (`proofs/Invariants.antt`) is
   "what is converted, then what is left, is what came in, and what is converted is
   UTF-8"; `String::as_bytes`'s contract gives the UTF-8 of each converted argument.
2. **Argument dispatch is total, and is the table of `exo_cli::parse_args`.**
   `route(args)` ensures `result ≡ specs.route args.now`. The twin says: no word is
   `NoCommand`; `--version`/`-V` is `Version`; `--help`/`-h`/`help` is `Help`; `init`,
   `serve`, `sync`, `call` run; `credential` needs `issue`/`revoke`/`list` (which run)
   or `--help`/`-h` (help), else `CredentialNeedsSub`/`UnknownCredential`; any other
   first word is `UnknownCommand`. The words are written in the twin as the UTF-8 bytes
   that `==` on `&str` compares (`text_eq`).
3. **Startup and dispatch together.** `plan(argv)` is what `main` runs (through
   `shell::run`). It ensures `NotText bad → FirstNotUtf8 (drop 1 argv) bad` and
   `Routed texts r → (texts ≡ drop 1 argv) × AllUtf8 texts × (r ≡ specs.route texts)`:
   every `argv` gets exactly one plan, `Routed` exactly when the arguments after the
   program name are all UTF-8, and then it is their route.
4. **Dispatch reads at most two words.** `route_reads_two_words(first, second)` does
   nothing when it runs; its contract is the theorem `∀ more, specs.route (first ∷
   second ∷ more) ≡ specs.route [first, second]`, so everything after the first two
   words is read by `exo_cli_rt` alone.
5. **The exit codes of what this crate answers.** `answer_exit(answer, written)` ensures
   `result ≡ specs.answer_exit answer written`, and the two clauses that say it in
   terms of the constants: a usage error is `EXIT_USAGE` (2) whatever was written; help
   and version are `EXIT_OK` (0) when their text was written and flushed, else
   `EXIT_FAILED` (1). These are `exo_cli`'s codes for the same command lines
   (`exo_cli/src/run.rs`); `the_exit_codes_are_exo_clis` checks the constants, and the
   differential tests check every code.
6. **The exit codes of the program.** `shell::run(argv, out, err)`, the whole program
   but `main`'s `ExitCode::from`, ensures: when an argument after the program name is
   not UTF-8, 2 (`not_text`); when the first words are a usage error of the table, 2
   (`refused`, whether or not the arguments are UTF-8); and when they are all UTF-8 and
   ask for help or the version, 0 or 1 (`printed`). `answer_with` ensures the same of
   each answer (2 for a usage error, else 0 or 1). These need nothing of `Write`, which
   has no functional contracts; which of 0 and 1 is `answer_exit`'s `written`.

### What the twins trust

The twins say what this crate's code does; that they say what `exo_cli` does is checked
by tests, not proved, because `exo_cli` is a Rust-dialect crate with no contracts:

- `specs.route` against `exo_cli::parse_args`: `the_dispatch_is_exo_clis` runs both on
  every command line of up to three words from 24 words (14,425 lines): the same
  version/help answers, the same usage messages, and a command `exo_cli` parses as the
  one routed (or as help, when `--help`, `-h` or `--help=...` follows the command's
  words, or refuses it for its flags, never with the table's messages).
- What is printed: `what_is_answered_here_is_printed_as_exo_cli_prints_it` (every
  answered line of up to two words: standard output, standard error and exit code
  against `exo_cli::run_main`), `a_failed_write_is_answered_as_exo_cli_answers_it`
  (a full standard output, and one that fails to flush),
  `an_argument_that_is_not_text_is_a_usage_error_as_in_exo_cli`.
- What the commands print: `commands_are_handed_to_exo_cli_rt_with_the_tools` (six
  lines that fail before a root is open) and
  `the_tools_answer_through_exo_cli_rt_as_through_exo_cli` (`init`, two `sync`s, four
  `call`s and `credential list` in a new root). Each runs this crate's program, which
  is `exo_cli_rt` with `exo_tools_rt::Source`, against `exo_cli::run_main` with
  `exo_tools::Source`, the Rust binary's whole `main`. `exo_tools` answers `status`
  itself, with its own role, so these never reach the set's `role`;
  `the_role_and_the_serving_hooks_are_handed_on` checks `role`, `start_serving` and
  `stop_serving` through both seams (a reader, the indexer while serving, a reader
  after).

### Planted bugs

Each of these left an open goal in `bazel run //rattle/crates/exograph:exograph_rt.dev`, so
the contracts are not vacuous: `route` without `-V`; `credential list` routed as
`revoke`; `credentials` for `credential`; help that was not written exiting 0;
`program_args` dropping the last argument instead of the first; `text_args` keeping an
argument twice; `route_reads_two_words` stated for one word (false for `credential`);
`plan`'s clause with the program name kept; `shell::run` exiting 0 for an argument
that is not UTF-8; `answer_with` exiting 1 for a usage error, or 2 for help that was not
written; `text_args` reporting a UTF-8 argument as bad, or skipping a bad one; and `plan`
reporting a made-up argument. Changing the version text or dropping
the `{:?}` from the unknown-command message failed both differential tests (6 cases of
`exograph_rt_vs_rust` and 3 in-process tests). In `exo_tools_rt::Source`, a `sync`
that added a note of its own failed `the_tools_answer_through_exo_cli_rt_as_through_exo_cli`
and the `sync` case of `exograph_rt_vs_rust`; a `role` that always said `reader` failed
`the_role_and_the_serving_hooks_are_handed_on`; and dropping the caller there (or in
what was then `exo_cli_rt`'s `call_set`) failed the `stdio-session` case of `exograph_rt_vs_rust`.

## The binary against the twin

Only the Rust dialect has the scripted demo (#469), the Brain Inspector
(#350) and `exograph repo add`, `remove` and `list` (#352). Its help introduces
`demo`, adds `[--ui]` to the HTTP command, describes hosted and local use and
has the three `repo` commands after `sync`. It also clarifies which commands use
a default root. The test pins all five complete diff hunks, their positions
and the output stream for each affected case. An extra line, a missing
option or a changed diagnostic fails the comparison. In-process tests
translate only the complete usage suffix, keeping all preceding bytes
and the exit code.

`bazel test //rattle/crates/exograph:exograph_rt_vs_rust` builds both binaries and runs them
on the same 30 cases (BUILD.bazel, `_CASES`): no arguments, every answered word, usage
errors with text that `Debug` escapes, arguments that are not UTF-8, a closed and a full
standard output, `--help`/`-h` among a command's flags, bad flags, a missing root, the
default root, and, in a fresh root, `init` twice (once as `--root=r`), `credential
list`/`revoke`/`issue` without `--as`, five `call`s (one after `--`), three `sync`s (one into an `index/` that is there; what
is under the index is listed with its modes at the end of that case and of the other) and a
whole stdio MCP session (`initialize`, `tools/list`, three `tools/call`s, `ping`). In the
last case the root's `exograph.toml` is a named pipe (`mkfifo`), and `credential list`,
`call`, `sync` and `serve` must each refuse it at once: the four run under `timeout`, so a program
that waited at the pipe would exit 124 where 1 is required, and the report holds what each
program said (`read r/exograph.toml: it is not a regular file`), since both also exit 1
for other reasons (with no pipe made, each would say that there is no such file). Each
binary is copied to the same path and run with an empty environment, so standard output,
standard error and every exit code are compared byte for byte; the test also pins the
exit codes that both give. In the three cases that close standard output or send it to
`/dev/full`, nothing reaches the capture, so only standard error and the codes are
compared there. The genrule's report is a build output, so it is rerun when either
binary changes, and the test rereads it. A Rattle program cannot start another (Rattle's `GUIDE.md`, "What is
missing"), so a `genrule` runs the binaries and writes a report, and `file_test` (from
`@bazel_tools`, since this module has no `rules_shell` and Bazel 9 has no native
`sh_test`) checks it.

`rattle_test`'s `test_deps` name `//crates/<twin>` in the other streams; here the
twin is a binary, which no test can link, so the in-process differential tests call
`exo_cli` (already a dependency), and the binary test above runs the twin itself.

## Open goals and what is not claimed

No goal is open. What the contracts leave unsaid:

- **The commands.** `init`, `serve`, `sync`, `call` and `credential ...` run in
  `exo_cli_rt` and `exo_tools_rt::Source`.
  `exo_cli_rt`'s `run_main` is unconfined (it does the process's IO; its library names
  no Rust-dialect crate) and has no contract on what it prints, though the messages and
  JSON it builds equal specs in `exo_cli_rt`; `Source` and the tools under it have
  no functional contracts. Their exit codes are whatever `exo_cli_rt::run_main`
  returns, passed to `ExitCode::from` unchanged, as in the twin. `exo_cli_rt` parses
  the whole line again (`run_main` is its entry point, and its `run` takes a parsed
  `Command`), so for a routed line the dispatch is done twice, to the same answer.
- **The seam.** That `exo_cli_rt` and `exo_tools_rt::Source` hand each call on
  unchanged is tested, not proved: by the three command tests in `src/tests.rt`,
  `exograph_rt_vs_rust` (`sync`s, `call`s and a stdio session), and the two crates'
  own tests.
- **`main`, and what `shell` prints.** They do IO, so they are `#[unconfined]` and
  cannot be total. An unconfined `main` cannot have an `ensures` (`GUIDE.md`,
  "Contracts"), so the program's exit-code contract is on `shell::run`, which `main`
  passes to `ExitCode::from` unchanged. What `shell` prints has no contract; it is
  compared with `exo_cli`'s by the tests.
- **That the messages are `exo_cli`'s.** `shell::usage_message` writes the four
  messages of the table with `format!("{:?}")`, as `parse_args` does; the tests compare
  them, no contract states them.

## Library gaps

- No process can be started from Rattle, so the binary-against-binary test is a
  `genrule` and a `file_test`, outside Rattle.
- `std::io::Write`'s methods have no functional contracts, so "help exits 0 exactly when
  its text was written" is proved of `answer_exit` given `written`, not of the write.
- Code that does IO is unconfined, so nothing that runs a command can be `#[total]`:
  `exo_cli_rt::run_main` is unconfined, and so are `shell.rt` and `main.rt`, which call
  it.
