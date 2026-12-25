# exo_cli (native): `exo_cli_rt`

The `exograph` command line of `rattle/rust/crates/exo_cli`, written again in Rattle
(issue #10). Bazel target and crate name `exo_cli_rt` (`//rt/crates/exo_cli:exo_cli_rt`),
so the differential tests can link the Rust twin `//rust/crates/exo_cli` beside it.
The command shell is written in the native crates `exo_access_rt`, `exo_config_rt`,
`exo_http_rt`, `exo_json_rt`, `exo_mcp_rt` and `exo_write_rt`; the Rust dialect is left
only in the tests, where `twin_values.rt` converts values to and from the twin's types
for the differential tests (see "The tool seam").

| Module | Holds | Proof |
|---|---|---|
| `args.rt` | usage text, `Who`, `Command`, `parse_args`, `utf8_args`, `quote_debug`, and the message helpers | plain Rattle; every function `#[total]`; `parse_args` ensures `specs.Parses`; `quote_debug` ensures `specs.quote_debug` |
| `escaped.rt` | the `Debug` escape ranges and `debug_escaped` | plain Rattle; every function `#[total]`; `debug_escaped` ensures `specs.debug_escaped` |
| `clients.rt` | `Client`, `shell_quote`, `add_server`, `serve_args`, `add_by_command`, `command_args`, `command_outcome`, the failure texts, and the client registration that talks to the file system | `Client::{name,label,parse}`, `shell_quote`, `Launch::{serve,shell_line,json_entry}`, `serve_args`, `add_by_command`, `command_args`, `words_of`, `command_outcome`, `entry_launch`, `entry_text`, `json_config_place`, `command_failed`, `could_not`, `refused_at`, `get_failed`, `other_server`, `codex_outcome`, `server_entry`, `existing_outcome`, `refused_json` and `add_server` and `json_error_text` are `#[total]`; the functions that look at the process, the file system or other programs are `#[unconfined]` |
| `serde_text.rt` | the `serde_json` words for text that is not JSON | plain Rattle; every function `#[total]`; the scan only reads its input |
| `fit.rt` | `fit_answer`, `fit_or_size`, and the 256 KiB cap | plain Rattle; every function `#[total]`; walks stop at depth 128; `fit_or_size` ensures `specs.FitsCap` on `Ok` |
| `exit.rt` | `EXIT_OK`, `EXIT_FAILED`, `EXIT_USAGE`, `command_exit`, `exit_code`, `after_command` | plain Rattle; every function `#[total]`; `exit_code` ensures 2 exactly when the command line could not be read |
| `init_plan.rt` | `RootStep`, `root_step`, `choose_person`, `people_names`, `selected_clients`, `ClientRow`, `rows_fail`, `InitReport`, `report`, and the messages of `init` | plain Rattle; every function `#[total]`; `root_step` is `Make` exactly when the root has no `exograph.toml`; `choose_person` ensures `specs.choose_person`; `report` ensures its text `≡ specs.report_text` and `failed ≡ specs.rows_fail`; `people_names` and the messages ensure their specs |
| `status_plan.rt` | `VERSION`, `INDEX_SCHEMA`, `segment_match`, `segments`, `repo_glob_match`, `has_star`, `expand_repos`, `write_vault_order`, `RepoRefs`, `CallerFacts`, `ServerFacts`, `AuthorFacts`, `author_json`, `status_json`, `status_args`, `no_such_repository`, `readable_order`, `refused_means_no_author` | plain Rattle; every function `#[total]`; `segment_match`'s loops keep every index in bounds |
| `seam.rt` | `ROOT_MARK`, `LOG_PREFIX`, `trim_separators`, `root_order`, `replace_root`, `without_root`, `take_line`, `log_line`, `serving_line`, `not_built_message`, `too_big_message`, `not_an_address`, `names_no_address`, `not_loopback`, `not_a_host`, `NO_ADDRESS`, `answered_here`, and the other messages and log lines of the servers | plain Rattle; every function `#[total]`; the trim and the sort keep their cursors in bounds; every text ensures its spec |
| `run_plan.rt` | `SYNC_NOT_BUILT`, `TOKEN_SHOWN_ONCE`, `NO_CALLER`, `NOT_AN_OBJECT`, `CallerFlags`, `joined_for`, `caller_flags`, `CredentialFacts`, `credential_json`, `with_token`, `expires_at`, `refuses_arguments`, `person_identity`, and the lines `run.rt` prints | plain Rattle; every function `#[total]`; `caller_flags` ensures that `--as` wins with the `--for` identities joined as `join(" > ")` joins them, `--agent` counts only without it, and with neither flag the result is `Nobody`; `joined_for` ensures `specs.joined_for`; `refuses_arguments` ensures `known ∧ ¬ is_object`; `credential_json`, `with_token` and the lines ensure their specs |
| `init.rt`, `run.rt`, `serve.rt`, `status.rt`, `tools.rt` | the IO of `init`, dispatch, the servers, `status`, the tool seam | plain Rattle; the functions that touch the process, the file system, the clock or the network are `#[unconfined]` |
| `twin_values.rt` | `value_to_rt`, `value_from_rt`, `map_to_rt`, `map_from_rt`, `caller_to_rt`, `caller_from_rt`, `tool_error_to_rt`, `tool_error_from_rt`, `request_id_to_rt` | `#![dialect(Rust)]`, `#[cfg(test)]`, every function `#[unconfined]`; only the tests call it |
| `tests.rt` | the twin's tests | Rust dialect, each test `#[unconfined]` |
| `differential.rt` | parser, `run_main`, `add_server`, `fit_answer`, `init` on an existing root, the repository globs, `status`, `without_root`, `root_texts`, the log writer, the server refusals, `caller_of` and `credential_json` compared with `//rust/crates/exo_cli` | Rust dialect, each test `#[unconfined]` |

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
   (byte 45), and false for the empty argument. `kept_as_positional` ensures
   `result ≡ specs.kept_as_positional command.now arg.now have_positional`. The spec
   says when an unrecognised argument is kept: `call` keeps an argument that does not
   start with `--`, and every argument after the first positional; `credential-revoke`
   keeps one argument that does not start with `-`; every other command keeps none.
   `parse_args` asks `kept_as_positional` before it refuses. When the argument is not
   kept and `looks_like_option` is true, it returns `Err(unknown_option_message(arg))`.
   That message is `"unknown option "` followed by `quote_debug` of the whole argument,
   so `--verbose=1` is quoted as `"--verbose=1"`. The same argument always produces the
   same text. The proof of `kept_as_positional` is in `proofs/Lib.antt`.
   `call --root /r -x` is kept as the tool name, as in the twin; `serve --root /r -x`
   is refused. `parse_args` ensures `specs.Parses args.now default_root result`, and
   `Parses` is `result ≡ specs.parse_args args default_root`. The reference parser in
   `specs/Parse.antt` refuses an unknown flag with `unknown_option`, so the proved
   equality is the unknown-flag rule. `quote_debug` ensures
   `result ≡ specs.quote_debug text.now`.
3. **The differential corpus matches the Rust twin.** `differential_parser_matches_the_rust_twin`
   parses 71 argument lists, each with and without the default root `/home/a/exograph`,
   and requires the same `Ok` command or the same error text as `exo_cli::parse_args`.
   The lists include control characters, a combining mark, `init` flags, `--allowed-host`,
   flags that take no value, `--for` without `--as`, and `--as` with `--agent`.
   `differential_utf8_args_match_the_rust_twin` compares `utf8_args` on valid and invalid
   bytes. `differential_output_matches_the_rust_twin` runs usage and error command lines
   through both `run_main` functions. `differential_command_output_matches_the_rust_twin`
   runs `init --no-clients`, `call status`, `credential list` and `sync` on a fresh root
   in each crate, replaces that root's path with `<root>`, and requires the same exit
   code and streams. `bazel test //rt/crates/exo_cli:exo_cli_rt_test` passed: 64 passed,
   0 failed. `quote_debug_writes_the_twin_escapes` pins the quoted text for `"`, `\`,
   tab, newline, return, `\0`, ESC, a combining mark, U+E0001, an emoji and `é`.
   `debug_escaped_matches_is_escaped_for_every_scalar` checks every Unicode scalar:
   `debug_escaped` equals `std::char::is_escaped`, and `quote_debug` of that character
   equals its `Debug` text.
4. **`add_server` returns for every input.** `add_server`, `refused_json`,
   `Launch::json_entry` and every function in `serde_text` are `#[total]`. The scan's
   loops keep the cursor inside the input and move it forward, or close a container.
   `proofs/Invariants.antt` holds those invariants. A refused document is reported in
   the `serde_json` words when the scan finds the fault, and otherwise in
   `exo_json_rt`'s own words. `differential_add_server_and_serde_words_match_the_twin`
   compares that scan with `exo_mcp::serde_text::error_text`, and compares `add_server`
   with the twin, on refused text, empty text, a non-object, a bad `mcpServers`, an
   existing server, and a document with other keys. The scan comparison also covers a
   fault after a newline, an unpaired surrogate, a control character, a trailing comma,
   and 128 unclosed brackets.
5. **`fit_answer` returns for every answer.** Every function in `fit.rt` is `#[total]`.
   The three walks recurse with a size of `128 - depth` and stop at depth 128. Loop
   invariants keep each index inside its map, list, or key list, keep the binary search
   ordered, and keep the shortening rounds and the list rounds inside their bounds.
   `fit_or_size` cuts at 256 KiB and returns the size when the answer is still over;
   item 12 states the cap as a contract.
   `differential_fit_answer_matches_the_twin` cuts the same
   JSON with this crate and with the twin and requires the same cut flag and the same
   printed text. The corpus includes equal lists, a 300-byte content string of escapes
   that the cut shortens, a negative number, and a float with an exponent beside that
   string. The short-answer test checks that the cap equals
   `exo_mcp::error::ANSWER_MAX_BYTES`. The ported tests cover a short answer, long
   content, a long list, the last guard, a location that cannot be cut, and a value
   nested 300 deep. The short answer also carries a negative number and a float across
   the seam.
6. **The exit code is 0, 1, or 2, and 2 exactly when the command line could not be
   read.** `command_exit`, `exit_code`, and `after_command` are `#[total]`.
   `command_exit(failed)` is 1 when `failed` is true and 0 otherwise.
   `exit_code(parse_failed, command_failed)` is 2 when `parse_failed` is true, and
   otherwise `command_exit(command_failed)`. `after_command(code)` is 0 when `code` is
   0 and 1 otherwise. `run_main` returns `exit_code(true, false)` when `utf8_args` or
   `parse_args` fails, and otherwise `exit_code(false, …)` of whether the command
   failed. `run` returns `command_exit` for `init` and `sync`, and `EXIT_OK` for every
   other success. `the_exit_code_is_0_1_or_2` checks the four flag pairs, a help line,
   an unknown command, a missing root, and an argument that is not UTF-8. Those
   usage errors write nothing to standard output. The ported tests and
   `differential_output_matches_the_rust_twin` still compare the code with the twin.
7. **`init` writes an `exograph.toml` only under a root that has none.** The decisions
   of `init` are in `init_plan.rt`, and every function there is `#[total]`.
   `root_step(config_exists, org_given, repo_count)` ensures that the step is `Make`
   when `config_exists` is false (`init` passes `Path::exists`, which is also false when
   the file cannot be looked at, as in the twin), `Refuse` when it is true and `--org`
   or a `--repo` was given, and `Keep` otherwise. `init` calls
   `exo_config_rt::write_config` only in the `Make` arm, and returns the refusal in
   the `Refuse` arm before it opens the root. `choose_person` ensures `result ≡
   specs.choose_person people name login`: `--name` when the root lists it, else
   `NotListed`; without `--name`, the root's only person, else the login's person when
   the root lists it, else `Unclear`. `selected_clients` ensures that `--no-clients`
   selects none, and that no `--client` selects the four clients in the order Claude
   Code, Claude Desktop, Cursor, Codex. `report` builds the whole text `init` prints,
   and ensures `result.text ≡ specs.report_text …` (item 12) and
   `result.failed ≡ specs.rows_fail named rows`: an `init` that returns a
   report has `failed` true exactly when a registration failed, or a client named with
   `--client` is not on this machine. An `init` that returns an error exits 1 too.
   `proofs/Init.antt` proves the search loop of `rows_fail` against that spec.
   `init_on_an_existing_root_writes_nothing_under_it` runs `init` six ways on a root
   that has two people and a note (kept, `--name bob`, `--client`, an unknown `--name`,
   `--org`, `--repo`) with Cursor installed, and requires the same directories, files,
   bytes and modification times under the root, and the same modification time of the
   root itself, after each run. `differential_command_output_matches_the_rust_twin` runs
   `init` five times again on the root it made, beside the twin, and requires the same
   code and streams. Each of those runs has `--no-clients`, because without it both
   crates would look at the clients of the machine that runs the test. The first `init`
   and the kept run must exit 0, and the kept run must print `Using the root at <root>
   as person:alice`. The client rows are compared with the twin through the twin's text,
   copied into the ported tests. The twin has no test of an existing root picked by the
   login name or of the `say which person` error;
   `init_asks_which_person_when_the_root_does_not_say` and `the_decisions_of_init` write
   those expectations from `init.rs`'s format strings.
8. **The matching and the answer of `status` return for every input.** The matching, the
   ordering and the whole answer are in `status_plan.rt`, and every function there is
   `#[total]`. `status` and `run` in `status.rt` stay unconfined: they read `Config`,
   the access rules and the session's author. `segment_match`,
   `segments`, `keep` and `push_segment` are exo_history_rt's copy of exo_search_rt's
   matcher: a row of flags per pattern prefix instead of the twin's backtracking, so it
   needs no measure. `proofs/Invariants.antt` keeps its indexes in bounds.
   `expand_repos` sorts with `sort_unstable` and removes repeats with `dedup`, and
   returns the first entry without a `*` that selects nothing. `write_vault_order` puts
   the default vault first when the caller may write there. `status_json` and
   `author_json` build the answer with `exo_json_rt`, in the twin's member order, and
   `status.rt` returns it. `status_args` reads `repo` and `verbosity` from the call's
   arguments. `status.rt` keeps what
   reads `Config`, the access rules (`reach`, `default_write_vault`) and `exo_write_rt`'s
   `session_author`. `differential_repo_globs_match_the_twin` compares `repo_glob_match`
   with the twin's on 30 patterns and 26 ids (stars at each end, `**`, `.` and empty
   segments, non-ASCII, brackets) and requires both answers to occur.
   `differential_segment_match_is_the_twins_on_every_short_word` compares every pattern
   over `a`, `b` and `*` up to 4 bytes with every id over `a` and `b` up to 5 bytes (121
   by 63, with 1,931 matches), where the twin's backtracking matters.
   `the_write_vaults_put_the_default_first` checks `write_vault_order` with and without
   the default, and with several other vaults. `differential_status_matches_the_twin`
   compares `expand_repos` and the printed `status` with the twin on eight `repo` lists,
   each in five sessions (a reader without a caller, with and without `verbosity:
   detailed`; a reader with a caller, with and without it; an indexer with a caller and
   it), on a config whose fourth repository tracks two refs: 35 answers and 5
   `not_found` refusals. It then compares `status::run` with the twin's on nine argument
   maps (a `repo` list with items that are not strings, a `repo` that is not a list, an
   unknown repository, `verbosity` that is not `detailed` or not a string, and an extra
   member). A planted bug (a `*` that matches only the empty run) failed the glob
   differential and the ported status test.
9. **The texts of the tool seam and of the servers return for every input.** `seam.rt`
   holds them, and every function there is `#[total]`. `root_order` trims the `/` and
   `\` at the end of each place, keeps a text longer than one byte once, and orders the
   texts longest first with equal lengths in their order (the twin's insertion sort,
   with invariants that keep both cursors in bounds). `root_texts` in `tools.rt` only
   asks the file system for the resolved place. `without_root` replaces each root in
   turn by `<root>`, from the left and without overlaps, through `str::split`, as the
   twin's `str::replace`. `take_line` is the line buffer of `Prefixed`, which still
   writes each whole line as soon as it ends. `log_line`, `serving_line`,
   `not_built_message`, `too_big_message` and the refusals of `--http` and
   `--allowed-host` (`not_an_address`, `names_no_address`, `not_loopback`, `not_a_host`)
   build their text with `push_str`, quoting a value with `quote_debug` where the twin
   writes `{:?}`. `differential_without_root_matches_the_twin` compares 13 texts with 10
   root lists (overlaps, `<root>` inside a root, an empty root, a replacement that makes
   the next root's text). `differential_root_texts_match_the_twin` compares `root_texts`
   on a directory, a longer link to it, trailing separators, `/`, a relative path and a
   missing place. `differential_prefixed_lines_match_the_twin` feeds both writers the
   same bytes in chunks of 1, 2, 3, 7 and 64.
   `differential_server_refusals_match_the_twin` compares `bind_addresses` on eight
   addresses with and without `--allow-remote`, and `allowed_hosts` on seven values,
   comparing the parsed hosts too; no name is looked up.
   `differential_stdio_log_matches_the_twin` runs a stdio session that ends at once in
   each crate and compares the log, which starts with `serving_line`.
   `differential_prefixed_write_errors_match_the_twin` gives both writers a sink that
   fails on the second line, and compares the errors and the bytes written.
   `differential_seam_messages_match_the_twin` compares the `not_built` error body with
   the twin's, `too_big_message` with the twin's `format!` copied into the test (the
   twin writes it inside `SessionTools::call`), and `log_line`.
   `the_root_texts_are_trimmed_kept_once_and_longest_first` pins ties. A `without_root`
   that put the root back, and a sort that swapped equal lengths, each failed a test.
   Each text also equals a spec (item 12); these tests tie the specs to the twin.
10. **Which flags name the caller is decided in one total function, and `--as` wins.**
   `run_plan.rt` holds the decisions and texts of `run.rt`, and every function there is
   `#[total]`. `caller_flags` ensures: with `--as a`, the result is
   `As(a, specs.joined_for for_)`; without `--as`, `Agent(name)` for `--agent name`,
   and `Nobody` when neither flag is given. `joined_for` ensures `result ≡
   specs.joined_for for_`, which is `[String]::join(" > ")` written as a fold
   (`specs/Run.antt`): `None` for no identity, else the first, then ` > ` and each
   other one. It is one `split_first` loop whose invariant is the fold of what is left;
   the default tactic proves it. The join it replaced wrote ` > ` only after a
   non-empty part, so `--for "" --for x` gave `x` where the twin gives ` > x`; a
   `joined_for` with that bug back fails the build. `the_run_lines_are_the_twins`
   compares `joined_for` with `join(" > ")` on five lists with empty identities, and
   `differential_caller_of_matches_the_twin` refuses `--for "" --for person:alice` in
   both crates. `caller_of` in `run.rt` matches on that result and only asks
   `exo_access_rt` whether the chain may act. `credential_json` builds what `exograph credential`
   prints with `exo_json_rt`, in the twin's member order (`id`, `ref`, `chain`,
   `state`, `created`, `expires`, `revoked`, `parent`); `run.rt` writes the times as
   RFC 3339 text first, because the clock format is `exo_access_rt`'s, and prints the
   value. `with_token` adds the token to `credential issue`'s
   answer. `expires_at` is `checked_add`, so an `--expires` past the last second a clock
   holds is refused. The usage error, the error, `skipped` and output-failure lines,
   `--version`, `cannot start as`, and the `--expires` and `call` argument refusals are
   built with `push_str`; `run.rt` no longer calls `format!`. `credential_json` and
   `with_token` equal specs (item 12).
   `differential_caller_of_matches_the_twin` compares `caller_of` with the twin's on 14
   flag sets on one root (7 callers, with the same chain and trust; 6 refusals, with the
   same code and text; and no caller). `differential_credential_json_matches_the_twin`
   issues a credential that never expires and one that expires into a real store,
   revokes the second, exchanges a third for one that names its parent, and compares
   the printed JSON of each, in the states `live`, `revoked` and `expired`, and the
   `issue` answer with its token.
   `the_run_lines_are_the_twins` compares each line with the twin's `format!`, copied
   into the test, on four texts, and checks `expires_at` at `i64::MAX`. A
   `caller_flags` that let `--agent` win failed its contract, and with the contract
   removed failed the `caller_of` differential; a `credential_json` that swapped
   `expires` and `revoked` failed the differential and the ported credential test.
11. **Outside the tests, no module builds a message with `format!` any more.** The last messages of
   `init.rt` (`no_root_message`, `not_a_name`, `NO_LOGIN_NAME`, `not_listed`,
   `say_which_person`, `give_another_name`, `exists_already`, `may_not_act`), of
   `serve.rt` (`schemas_unreadable`, `service_stopped`, `listen_on`, `removed_line`,
   `http_serving_line`, `stopping_line`), of `status.rt` (`no_such_repository`) and of
   the client registration (`command_failed`, `could_not`, `refused_at`, `get_failed`, `other_server`) are `#[total]`
   builders in `init_plan.rt`, `seam.rt`, `status_plan.rt` and `clients.rt`. The
   unconfined modules pass them text: a path as `display()` writes it, an error as
   its `message()` or `to_string()` writes it, an address as `Display` writes it. `not_a_name` quotes with
   `quote_debug` where the twin writes `{:?}`, and `removed_line` writes the count with
   `push_decimal`. `serve_args` builds the `serve --root … --as agent:… --for person:…`
   arguments, so `Launch::serve`, `shell_line`, `command_args`, `command_outcome` and
   `json_config_place`, which do no IO, are `#[total]` now. `person_identity` sits
   beside `agent_identity` in `run_plan.rt`. `the_shell_messages_are_the_twins`
   compares each builder with the twin's `format!`, copied into the test, on six texts
   with quotes, escapes, a newline and non-ASCII, in pairs, and `removed_line` on five
   counts up to `usize::MAX`. The ported tests cover `command_outcome` and
   `json_config_place`. A planted `may_not_act` with one space less failed the new
   test. A planted `serve_args` that put `--for` before `--as` failed six tests. A
   planted out-of-bounds index in `command_outcome` failed the build.
   The small decisions left in the command modules moved too. `add_by_command` is the table of
   the clients registered by a command of their own (the command, the words of
   `mcp add`, where the client keeps the server), which `register` and `installed`
   read. `refuses_arguments` ensures that `call` refuses its arguments exactly when the
   tool is known and they are not an object. `answered_here` says that this crate
   answers only `status` when the tool set does not, `refused_means_no_author` reads
   `session_author`'s `refused` as no author, and `readable_order` sorts the readable
   vaults. `CURRENT_DIRECTORY`, `FIND_THIS_PROGRAM` and `NO_ADDRESS` hold the last
   literal messages. `differential_client_registration_matches_the_twin` compares
   `Launch::serve`, `shell_line` and `command_args` with the twin's own functions on
   48 launches, `command_outcome` on 14 answers and one that is not UTF-8,
   `codex_outcome` and `existing_outcome` on 33 entries each (the server `init` would
   register, others, and JSON that is no entry), the first prompt at the end of the report,
   and `json_config_place` for each client on four systems, and checks the decisions.
   A planted `refuses_arguments` that refused every non-object failed its contract.
   Each text also equals a spec (item 12); these tests tie the specs to the twin. The
   sentences on what another server runs (`entry_text`, `It is turned off. `) have no
   spec, only the comparison. `differential_init_with_clients_matches_the_twin` runs
   both `init`s with scripted answers of `claude` and `codex` and with client files, and
   compares the report, the exit decision, the commands run and Cursor's file.
   `refuses_arguments` ensures its answer.

12. **Every message, the `init` report and the credential JSON equal a spec, and a
   session serves at most 256 KiB.**
   - `specs/Texts.antt` writes each text as the twin's format string with its arguments
     put in, and the builders ensure `result ≡ specs.NAME args`. That covers `run.rt`'s
     lines (`cannot_start`, `agent_identity`, `person_identity`, `usage_error`,
     `error_line`, `skipped_line`, `output_failed_line`, `version_line`, `too_far`,
     `not_json`), `init`'s messages and `people_names`, every text in `seam.rt`,
     `no_such_repository`, and the client texts (`command_failed`, `could_not`,
     `refused_at`, `get_failed`, `other_server`). The sentences on what another server
     runs have none (item 11).
   - The counts in `too_big_message`, `removed_line` and the report are
     `Rattle.core.specs.Numbers.Decimal.of_natural`. `push_usize` is proved against it,
     with one hand answer in `proofs/Lib.antt` (`decimal_push`, from core's
     `last_digit`), and `push_decimal` now calls it.
   - `usage_error` takes the usage text as an argument, because a spec cannot name a
     `&str` constant of its own crate. `run.rt` passes `USAGE`.
   - `report` ensures `result.text ≡ specs.report_text made root person named rows
     connect repos`. That is the head line, the `Clients:` heading when there are rows,
     one line per row (`row_text`), the restart or connect lines by `any_server`, and
     the repositories line. The pieces are small total functions that return from each
     branch. `rows_text` and `has_any_server` are `split_first` loops whose invariants
     the default tactic proves.
   - `credential_json` ensures `result ≡ specs.credential_json c state`
     (`specs/Credential.antt`): an object, `map_of` the eight keys in the twin's order
     and their values, with `null` for a missing time or parent. `with_token` ensures
     that an object gains `token` by `exo_json_rt`'s `inserted`.
   - `fit_or_size` ensures that on `Ok` the answer's compact JSON (`exo_json_rt`'s
     `Shows`) is at most 262144 bytes long (`specs.FitsCap`). On `Err`, it gives the
     length. `Shows` pins one text for an answer without floats, so there the
     contract is the cap on what the server prints. A float's text is only bounded
     by `exo_json_rt`'s `float_max`, so with floats the contract says less: some
     printing fits. The code measures `to_vec`'s real output in both cases. `tools::served` is total: it sorts the keys, cuts, and refuses what is
     still over. It ensures `FitsCap` of every answer it returns, and
     `SessionTools::call` returns through it.
   - Planted bugs that failed the build: a message with one space more
     (`names_no_address`), `not installed` with two spaces, `revoked` and `parent`
     swapped, and a cap of `ANSWER_MAX_BYTES + 1`.

## Open goals

The stream asked for the properties above. The twin's NOTES also lists these,
which this crate does not state as contracts:

- A usage error writes nothing to standard output and touches no file. `exit_code`
  proves the code. `run_main` is unconfined, so the output and the file claim are
  checked by the ported tests and by the differential output test, not by a contract.
- `add_server` only adds keys. `add_server`, `Launch::json_entry` and the serde scan
  are `#[total]`, so the merge returns for every input. The structural claim is not a
  contract. `add_server` returns the text `exo_json_rt::to_string_pretty` prints, and
  `exo_json_rt` records `parse(to_string(v)) == Ok(v)` as an open goal: float printing
  and string unescaping have no specs that would close it. Without that round trip, a
  contract cannot say that the printed text parses back to the old keys plus
  `mcpServers.exograph`. The ported test `a_clients_json_config_gets_the_server_and_keeps_the_rest`
  checks the pretty text, the serde error words, and that a second add returns
  `Ok(None)`.
- `shell_quote` round-trips through a POSIX shell. `shell_quote` is `#[total]`; the
  round-trip is the ported test `the_launch_line_and_its_quoting`.
- `fit_answer` never grows an answer past its marks and never touches a location.
  `fit_answer` is `#[total]`, so the cut returns for every answer. The structural claim
  is not a contract: `exo_json_rt` has no spec that a shortened string, a list prefix,
  or an unchanged location can be stated against. The ported tests and
  `differential_fit_answer_matches_the_twin` check the twin's cuts.
- No error names the root. `without_root` is `#[total]`; that its result names no
  root is not a contract (a root such as `root`, from `--root root`, overlaps the
  mark itself), and the differential test compares it with the twin's.
- `selected_clients` with `--client` keeps the names given, in order, and drops the
  unknown ones. That is a test, not a contract. The contracts cover the `--no-clients`
  and the all-clients cases, and `failed`.
- `init` on an existing root writes nothing under it. `root_step` proves the decision,
  and `init` writes the config only in the `Make` arm. `init` is unconfined, so the
  claim about the whole command (that `open_root`, `Config::load` and the client
  registration write nothing under the root) is the ported test
  `init_on_an_existing_root_writes_nothing_under_it`, not a contract. Rattle cannot
  state it yet: a function's limit (`limited_to`) bans kinds of operation (system calls,
  panics, spawns), not writes to some paths, and reading the config is a system call
  too. A home inside
  the root would put a client's config under it; the twin does the same.
- `repo_glob_match` equals the twin's matcher. `status_plan.rt` proves that the
  matcher returns, not what it answers. exo_search_rt proves the same `segment_match`
  against a spec (`seg_match`), with about 400 lines of proof that this crate does
  not copy; the differential corpus compares the answers instead.
- `status`'s answer is the twin's. `status_json` is `#[total]`, so it returns; its
  members and their order are checked by `differential_status_matches_the_twin` and
  the ported status test, not by a contract. `status` and `run` in `status.rt` are
  unconfined, so that the whole command returns is shown by those tests, not proved.
- `caller_of` is unconfined: that it refuses every chain `exo_access_rt` refuses
  is the differential test; `caller_flags` proves which flags it reads and the chain
  text it hands on.
- The matcher is now in three crates (exo_search_rt, exo_history_rt, and here). A
  shared glob crate would bring exo_search_rt's proof against `seg_match` along.

`parse_args` and `quote_debug` are proved against the specs named above. The
differential corpus and the ported tests still compare the command and the error
text with the twin. The serde scan in `serde_text.rt` is a third copy, beside
`rust/crates/exo_mcp` and `exo_mcp_rt`. `json_error_text` is
`#[total]`: when the scan finds no fault it falls back to `parser_words`, the words
for `exo_json_rt`'s own error.

## The command modules are plain Rattle

`init.rt`, `run.rt`, `serve.rt`, `status.rt` and `tools.rt` call only native crates:
`exo_access_rt`, `exo_config_rt`, `exo_http_rt`, `exo_json_rt`, `exo_mcp_rt` and
`exo_write_rt`. The functions that touch the process, the file system, the clock or
the network, or call an unconfined function of those crates, are `#[unconfined]`.
The parser, `add_server`, the serde scan, `fit_answer`, the exit-code decision, the
decisions, report and messages of `init`, the matching, answer and refusal of
`status`, the texts of the tool seam and the servers, and the caller decision,
credential JSON and lines of `run.rt` are `#[total]`.

A plain module asks a little more than the dialect did:

- A type parameter held in a struct needs a `Drop` bound, so `ToolSet`, `ToolSource`,
  `Log` and `Shutdown` have a `Drop` supertrait, and the stream parameters of
  `serve_stdio`, `Prefixed` and `run_main` are `Read + Drop` or `Write + Drop`.
  `Runner` stays without one; `Platform` bounds it with `+ Drop`.
- A struct holding `Hosted<CliHost<S, L>>` says `where CliHost<S, L>: Host`
  (`HttpServer`, `HttpStopper`); without it the bound was "not in scope".
- `OpenRoot`, `InitOptions`, `InitEnv`, `Platform`, `Prefixed`, `CliHost`, `Over`,
  `HttpStopper`, `SyncDone`, `NoTools` and `SessionTools` derive `Drop`. `HttpServer`
  and `Failure` have a written `Drop` with no body, because the derived one would drop
  an `exo_http_rt::Server` or an `io::Error`, whose drops are not total: the fields
  still drop, and a pattern may name them. `HttpServer::run` destructures every field.
- Rattle's `Mutex::lock` returns the guard, and the library has no `Condvar`, so the
  HTTP prune timer polls a `Mutex<bool>` every `OVER_POLL` (50 ms), as `exo_mcp_rt`'s
  HTTP transport polls with its 10 ms `POLL`.

`Debug` stays off `OpenRoot`, `Session`, `SessionInfo`, `Failure` and `SyncDone`:
they hold a `Config`, a `Caller`, a `ToolError` or a `Value`, whose derived `Debug`
is not known to be total. `InitOptions`, `InitEnv`, `InitReport`, `StderrLog`,
`NoSignals` and `NoTools` keep the twin's `Debug`. `InitReport` lives in
`init_plan.rt` and is re-exported from the crate root.

`args` also exports `quote_debug`, `looks_like_option`, `unknown_option_message`,
`unexpected_argument_message` and `kept_as_positional`, which the twin keeps private.
The contracts and the pin test name them.

## The tool seam

`ToolSet`, `ToolSource`, `SessionInfo` and `SyncDone` (`tools.rt`) are written in the
native types: arguments and answers are `exo_json_rt` values, the caller is
`exo_access_rt`'s, the config `exo_config_rt`'s, and the call context and errors
`exo_mcp_rt`'s. A tools crate implements the seam without naming a Rust-dialect
crate; `exo_tools_rt::Source` does.

The servers are `exo_mcp_rt`'s, so nothing crosses at the seam:

- `init::load_config` reads `exograph.toml` with `exo_config_rt` and returns it in an
  `Arc`, since `exo_config_rt::Config` has no `Clone`. `OpenRoot::config`, every stdio
  and HTTP session and `SessionTools` share it.
- `SessionTools` implements `exo_mcp_rt::Tools`. Its `call` hands the set the native
  arguments, caller, client and request id, sorts the answer's keys, and cuts it with
  `fit_or_size`.
- `run.rt`'s `call` runs `exo_mcp_rt::session::run_tool`, and `sync` prints the native
  report.
- `twin_values.rt` keeps the conversions between the twin's values and the native
  ones for the differential tests, and is built only with them. `exo_tools_rt` holds
  its own copies (`exo_tools_rt::twin`), with the `internal` error it gives when the
  twin's parser refuses a native caller's chain.

`the_seam_hands_the_set_the_call_in_native_types` checks what a set receives over
stdio: the arguments and what the caller gave, a credential's caller (two steps, trust
and credential, written out by hand), the client and protocol of
`initialize`, a number and a string request id, and the config's principal.
`the_seam_conversions_keep_every_field` converts callers (with and without a
credential), an error with members and request ids both ways. `OneTool`, `HookSet` and
the other test sets implement the native seam.
`session_tools_sort_cut_and_hide_the_root` calls `SessionTools::call` below the
server: an unsorted answer that is not cut comes back sorted at two depths, a long
one is cut to just under 256 KiB, and an error says `<root>`. A `call` without
`sort_all_keys` failed it; `exo_mcp_rt` sorts the server's answer again, so its JSON
cannot show the order, and adding `"cut"` sorts the top object anyway. `differential_public_error_matches_the_twin` compares
`public_error` with the twin's on string, number, list and object members; a
`public_error` that kept string members as they were failed it.

### Following `exograph.toml`

`follow.rt` is the twin's `follow.rs` (issue #329; the twin's NOTES.md, "The seam for
the tools crate", has the account): one `Follow` per server, shared by its sessions
and, through `ToolSource::start_serving`, by the source's indexer. `SessionTools::run`
asks it before each call and hands the set the list in force and, over stdio, why the
file on disk is not (`SessionInfo::config_error`, which `status` shows as
`server.config_error`). A stdio session keeps the rest of its starting config.
Over HTTP, `CliHost::open` takes the config that admitted the opening request.
At each later call, `refresh_access` takes the people, agents and organisation
from that request's credential check (#744). It moves them together because
`Org` has no `Clone`. The session keeps its other settings and the same tool set.

What changes and what a reason says is total: `changes` (which ids a new list adds,
changes or drops), `one_line` (the first line of a reason and what follows it, without
the lines of the file a TOML error quotes, at most 500 characters) and the comparisons
of two lists, written out because `RepoConfig` has no derived equality here. Reading
the file, the pause before the second read and the lock are not.

`exo_config_rt`'s `Config` has no `Clone`, and a session holds its config in an `Arc`.
So `Follow::refresh_config` builds a config with the new list (`with_repos`, the
organisation built again from the same people and agents) and puts that in the
session's `Arc`. Should the organisation not build, the call is answered with that
error; the config it was built from parsed, so it built before.

`differential_follow_matches_the_twin` gives both a file on disk that goes through good
and bad states (the same text again, texts that do not parse, a file that cannot be
read, lists that add, change, drop and reorder repositories) and compares what each
`refresh` finds and the list it leaves. A file on disk holds still between the two
reads of one look, so `differential_two_reads_of_a_changed_file_match_the_twin` hands
both `refresh_from` the reads themselves (`ConfigText`): a text that changes between
them, one that is taken back to the file in force, one that goes away, a bad file put
right, a file that was already refused, and the first look of a server, both of one
that knows the text it started from (`Follow::new` reads the file of a root that is
there, in both builds, and keeps the text when it lists the repositories of the
config handed over) and of one that knows only its repositories (a root that is not
there, an absent directory inside one the test made, or a file with other
repositories); it compares what each look finds, the
list it leaves and how many reads it made. Those looks hand in no pause, so
`refresh_waits_for_a_changed_file_to_settle_in_both_builds` times the `refresh` of
each build over a real file that changed (`CONFIG_SETTLE`, 50 ms in both, or longer)
and has an editor write a valid beginning of the file before the first read and the
rest 5 ms later: neither build takes the beginning for the list (tried up to ten
times, for a machine that holds the editor up for longer than the pause; a try in
which the editor was done before the look began, so that the look found the file in
force and took no pause, is not counted).
`differential_one_line_matches_the_twin` and
`differential_repo_changes_match_the_twin` compare the two total parts on their own
inputs, and `a_followed_config_keeps_everything_but_its_repositories` checks
`with_repos`. `differential_status_matches_the_twin` has sessions that were told a
reason. In `tests.rt`,
`an_open_http_session_follows_the_repositories_of_the_config_as_the_twins_does` runs
this build's `HttpServer` and the twin's, each on a root of its own with no tools,
through the same calls of a session that is open while the file gains a repository,
is half a table (503, and the reason in the log) and is the first file again; the
answers and the logs of the two are the same. A planted `CliHost::open` whose
sessions do not follow failed it, and nothing else.

## Differences from the Rust twin

Behaviour is the twin's unless listed here. The differential tests and the ported
tests check it.

- Only the Rust dialect has the Brain Inspector (#350). The native parser has
  neither `ui` nor `serve --http ... --ui`. Shared server cases require the
  twin's `ui` flag to be false. In-process tests substitute the native usage
  text only for a complete copy of the twin's usage suffix. The
  [executable comparison](../exograph/NOTES.md#the-binary-against-the-twin)
  checks both Inspector hunks, the demo entry and the clarified default root.
- The scripted `demo` command is part of the distributed Rust rewrite (#469).
  Native Rattle keeps the underlying tools and has no demo command.
- `exograph repo add`, `remove` and `list` are part of the distributed Rust rewrite
  (#352), as the original has them since its #503. Native Rattle has no such command:
  `repo` is an unknown command here, as at the reference tag, and the flags `--ref`
  and `--id` are unknown options, where the twin says that they do not apply to the
  command they were given to. The seam has neither `Runner::git` nor
  `ToolSource::remote_refs`, which only that command uses. `exograph.toml` is edited
  by hand, as the comment that the native `init` writes says (`exo_config_rt`'s
  NOTES.md). `differential_repo_is_the_twins_alone` pins the native answers and the
  twin's: `repo list`, `repo add .` and `repo remove a/b`, which the twin parses as
  its three commands, the usage errors, the three ways to ask `repo` for help and
  the two flags, written apart and as `--ref=x`. The executable comparison pins the
  help lines.
- `ROOT_ENV` is the string `"EXOGRAPH_ROOT"`, written in `args.rt`, so the parser does
  not call `exo_config`. The twin reads `exo_config::init::ROOT_ENV`, which holds the
  same name.
- Parser messages are built with `push_str`, not `format!`, because `format!` is not
  known to be total. `quote_debug` writes the same escapes as the twin's `Debug` for a
  string: `\0`, `\t`, `\n`, `\r`, `\"`, `\\`, and `\u{…}` for a control or for a
  non-ASCII character that `char::is_escaped` names.
- No module outside the tests calls `format!`. The messages of `init`, the servers, `status` and the
  client registration are built with `push_str` in total functions, where the twin
  uses `format!`.
- `run.rt` prints the twin's lines through `run_plan.rt`'s `push_str` builders, and
  `credential_json` builds an `exo_json_rt` value, where the twin uses `format!` and
  `exo_json` directly.
- `init`'s report is built with `push_str` in `init_plan::report`. Each client's label
  is written out padded to 15 columns, which is what the twin's `{:<15}` prints for the
  four labels, and the repository count is printed by a total `push_decimal`. The
  ported tests and the unit test `the_decisions_of_init` compare the text.
- `fit.rt` copies a map key with `String::clone`, not `to_string`, because `Display` is
  not accepted inside a `#[total]` function. After the character walk it truncates only
  when the index is a character boundary. The walk is the twin's, and 0 is a boundary,
  so the cut matches the twin.
- The HTTP prune timer wakes every 50 ms to see whether the server stopped, where the
  twin waits on a `Condvar`. A stop is noticed at most 50 ms later.
- The skeleton binary `exograph-skeleton` is not part of this crate. The twin builds it
  from `skeleton/`, a separate package.

## The process and IO edge

`add_server` does no IO. It parses with `exo_json_rt`, inserts one key, and prints.
The functions that touch the process are the ones that read or write a client's
config, look up a command, or start another program: `Env`, `find_on_path`,
`stable_exe`, `installed`, `register`, `register_by_command`, `json_config_path`,
`register_in_json`, `write_replacing` and `write_beside`. `Launch::serve`,
`json_error_text`, `fit_answer` and `exit_code` do no IO and are `#[total]`. Nothing in
`init_plan.rt`, `status_plan.rt`, `seam.rt` or `run_plan.rt` does IO.

`init.rt` keeps what reads or writes: whether `exograph.toml` exists, `write_config`,
`open_root`, the access check `caller_from_flags`, and the client registration.
`status.rt` reads the config, the access rules and the session's author. `tools.rt`
keeps the session over `exo_mcp_rt`'s `Tools` and `canonicalize`. `serve.rt` keeps
the transports, the threads, the clock, name lookup and the writes. `run.rt` keeps
`run_main`, `run_process`, the arguments and streams of the process, `open_root`, the
clock, the credential store, the access check and its time format, the tool session,
and the tool source's `sync`. Every message the commands give is built by a plain
`#[total]` function. What is left in the unconfined functions is IO, the calls into
the unconfined functions of the native crates, the field and key names those crates'
error and value builders take (`"name"`, `"arguments"`, `"not_built"`), a few fixed
words such as the credential states `live` and `revoked`, the default role `reader`,
the code `internal` and `SERVER_NAME`, and small reads of values, such as whether
sync's report has `ok: true`.

## Library gaps

- `format!` and `Display` are not accepted inside a `#[total]` function. Search:
  the `.dev` check refused `format!` in `args.rt` until the messages used `push_str`.
- A plain-Rattle module cannot name a type from a crate whose root is `.rs`, and cannot
  use `==` on that crate's types. The tests are the dialect for that reason.
- A plain struct that holds `Hosted<T>` must repeat `where T: Host`.
- There is no `Condvar`; a wait polls a `Mutex` and sleeps.
- `Ok(())` cannot be written in a clause; this crate's parser contracts do not need it.
- In a loop invariant a reference is written `.now`; in a measure the reference stands
  for what it points to, with no `.now`.
- The empty list in a spec is `[]` from the prelude.

## Size and build

| | Lines |
|---|---|
| Code (`src/*.rt` without tests) | 5,700 |
| Tests (`tests.rt`, `differential.rt` and `twin_values.rt`) | 3,733 |
| Specs (`specs/*.antt`) | 2,110 |
| Proofs (`proofs/*.antt`) | 10,999 |

The crate is over the conventions' thousand lines. The clean split is the total parser
(`args`, `Client`, `shell_quote`) and the command shell.

From `rattle/`, with a private output base, the shared disk cache, and
`--override_module=rattle=/home/ubuntu/rattle/rattle`:

- `bazel build //rt/crates/exo_cli:exo_cli_rt` completed successfully in 19.1 s, with
  Rattle's library already in the disk cache.
- `bazel test //rt/crates/exo_cli:exo_cli_rt_test` passed: 64 passed, 0 failed.
- `bazel run //rt/crates/exo_cli:exo_cli_rt.dev` and `exo_cli_rt.tests.dev` each printed
  `exo_cli_rt passes its trial.`
