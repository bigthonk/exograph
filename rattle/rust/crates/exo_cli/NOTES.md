# exo_cli

The `exograph` command line: a library with everything in it, and `skeleton/src/main.rs`, the
skeleton binary `exograph-skeleton` (the library with `NoTools`). The complete program,
binary `exograph`, is the crate `exograph`. Ported from the reference's `src/main.rs` and `src/mcp/clients.rs`, with the
duties `exo_mcp` leaves to the binary (`fit_answer` from `src/mcp/support.rs`,
`without_root_paths` from `src/mcp/mod.rs`, the serve functions of `src/mcp/server.rs`
and `src/mcp/http.rs`) and `status` (`src/mcp/tools/status.rs`) for a root that has no
index. Depends on `exo_access`, `exo_config`, `exo_hash`, `exo_http`, `exo_json`,
`exo_mcp`, `exo_vault` and `exo_write`. Std only.

## State

`BUILD.bazel`
declares the `rattle_library` (all of `src/`) and its `rattle_test`; the `rattle_binary`
`exograph_skeleton` is its own package, `skeleton/` (`skeleton/src/main.rs`, which cargo
builds as the `exograph-skeleton` binary), because every rule in a package takes that
package's `src/`, `specs/` and `proofs/` (Rattle's `docs/REFERENCE.md`, "A crate"). The
library has `const_eval = True` for its `Duration` constant and its test static. `specs/` is empty and `proofs/` has no files.

| Command | Today |
|---|---|
| `--help`, `--version`, every usage error | the reference's bytes and exit codes, with the demo help changes in difference 17 |
| `demo` | The complete program replays a handoff in a private temporary root. The skeleton lacks the tools and reports an error. See difference 17. |
| `init` | as the reference; `claude` and `codex` are started through the `Runner` it is given (see "Starting a program") |
| `credential issue`, `revoke`, `list` | as the reference, through `exo_access` |
| `serve` (stdio) | a full MCP session through `exo_mcp`; `status` answered, seven tools refused as not built |
| `serve --http` | the same over `exo_http` and `exo_mcp`'s `Hosted`, with credentials |
| `ui` | person on loopback, private link and optional Cargo browser opener |
| `serve --http ... --ui` | hosted Brain Inspector alongside MCP, sharing authentication and session limits |
| `call` | the same validation and tools as a session; prints the answer or the error body |
| `sync` | parsed exactly; opens the root, then asks `ToolSource::sync`; a source that answers `None` (`NoTools`) gets `refused`, "not built into this exograph binary yet" |

See the [Brain Inspector decision](../../../../docs/decisions/2026-12-23-brain-inspector-rewrite.md)
for the Cargo asset feature, the API-only build and the event store.
Opening a browser requires both the default Cargo feature `browser` and an opener
from `Runner`. Rattle builds and the Cargo skeleton print the link without writing
a redirect page or launching another program.

## The seam for the tools crate

`exo_mcp` asks an `exo_mcp::Tools` to run a validated call. Every session here gives it a
`tools::SessionTools<S>`, which does the binary's duties around a `ToolSet`:

```rust
pub trait ToolSet: Send + 'static {
    fn call(&mut self, name: &str, args: &Map, caller: Option<&Caller>,
            context: &CallContext<'_>, session: &SessionInfo<'_>) -> Option<ToolResult>;
    fn session_id(&self) -> Option<&str> { None }    // write log and live activity
    fn role(&self) -> &'static str { "reader" }      // "indexer" when the process indexes
}
pub trait ToolSource: Send + Sync + 'static {
    type Set: ToolSet;
    fn open(&self, root_dir: &Path, config: &Config) -> Self::Set;   // one per session
    fn sync(&self, root_dir: &Path, config: &Config, fetch: bool, repo: Option<&str>)
        -> Option<Result<SyncDone, ToolError>> { None }               // `exograph sync`
    fn start_serving(&self, root_dir: &Path, config: &Config, follow: &Arc<Follow>) {} // `serve` starts
    fn stop_serving(&self) {}                                         // `serve` is over
    fn remote_refs(&self, url: &str, names: &[&str])
        -> Option<Result<RemoteRefs, String>> { None }                // `exograph repo add`
}
pub struct RemoteRefs { pub has: Vec<bool>, pub default_branch: Option<String> }
pub struct SyncDone { pub report: Value, pub notes: Vec<String> }
pub struct SessionInfo<'a> { pub root_dir: &'a Path, pub config: &'a Config,
                             pub config_error: Option<&'a str> }
```

- `Some(answer)`: the set's answer. `SessionTools` sorts its keys, cuts it to 256 KiB
  (`fit::fit_answer`), refuses it as `invalid_argument` on `arguments` when it is still
  over, and takes the root's path out of an error (`<root>`).
- `None` for `status`: this crate's `status::run`, with the set's `role`.
- `None` for any other tool: `tools::not_built(name)`, which is
  `{"error":{"code":"refused","message":"the <name> tool is not built into this exograph binary yet: this build answers status and nothing else","not_built":true,"tool":"<name>"}}`.

`sync`: `Some(Ok(done))` prints each of `done.notes` as `exograph: <note>` on standard
error, then `done.report` with sorted keys, indented, and exits 0 when its `ok` is
`true`, else 1; `Some(Err(e))` prints `exograph: <message>` and exits 1; `None` is the
refusal above.

`start_serving` and `stop_serving` bracket a server, stdio or HTTP: `serve_stdio` calls
`start_serving` before it opens its session (so the `serving <dir> as <role>` line and
`status` see the role the source took) and `stop_serving` when the input ends;
`HttpServer::run` calls them when it starts to serve and when it is over. `call` calls
neither. The crate `exo_tools` takes the indexer lease and runs its indexer thread
there. `a_server_starts_the_sources_background_work_first_and_stops_it_last` tests the
order.

**Following `exograph.toml`** (`follow.rs`, issue #329, contract row 104; the
reference's `Root::refresh_repos`). A server makes one `Follow` when it starts and
hands it to `start_serving` and to every session (`SessionTools::following`).
`Follow::new` reads the file and keeps its text as the one the server started from,
when that text lists the repositories of the config it was handed. Before
each tool call a session asks `Follow::refresh`, and the source's indexer asks at each
of its ticks: the file is read again, and when its text changed, parses, and a second
read `CONFIG_SETTLE` (50 ms) later finds the same text, its `[[repo]]` list is in force
for the whole process. The file is read through `exo_config`'s `Config::read`, which
refuses what is not a regular file (a pipe would block the server), and
`Follow::refresh_from` is `refresh` with the reads and the pause handed in
(`ConfigText`), for tests of what happens between the two reads; that `refresh`
itself takes the pause is `refresh_waits_for_a_changed_file_to_settle`, which times
it over a real file and has an editor finish the file within it. Only that list
follows. What belongs to the process (the poller's pace, the limits of the index) stays
as it was when the server started, and so does the identity of a stdio session, with
the people and agents it was checked against. A session of an HTTP server has those
from the file as it was when the session was opened (`CliHost::open` loads the config
then), not from the start of the server, and the request that opens or uses it is
checked against the file as it is at that request. A file that cannot be read or does not parse changes nothing, and
`Looked::refused` says why on one line: at most 500 characters, without the lines of
the file a TOML error quotes, and with `<root>` for the root's path
(`follow::one_line`). A stdio session hands that to the set as
`SessionInfo::config_error`, and `status` shows it as `server.config_error`; a session
of an HTTP server does not, because that server reads the whole file again for every
request and refuses the request while it is bad (`503`, "internal: the server's config
cannot be read"). The API of `exograph ui` adds the same one-line reason to that message:
its one person started the server. A hosted server says it in its log alone. `Looked::current` is false while the file is bad or in the middle of
a change, which is what keeps a process from indexing by a list it could not confirm
(`exo_tools`' NOTES.md, "The indexer").

`NoTools` answers `None` to everything and is what `skeleton/src/main.rs` runs with. The crate
that implements the eight tools writes a `ToolSource` and a `main` of its own:

```rust
fn main() -> std::process::ExitCode { exo_cli::run_process(its_crate::Source::new()) }
```

Nothing in this crate changes. `run_process_with(Platform { tools, runner, shutdown })`
also takes the two other seams below. `a_tools_crate_plugs_in_through_the_seam` tests it.

Over stdio calls run one at a time on the reading thread, so the end of input is seen
after the last answer.

## `status` without an index

`server` (version `0.1.0`, schema 1, role, organisation, the caller's agent, chain and
trust, the vaults it reads and writes), `totals` and, at `detailed`, `author`
(`exo_write::authors::session_author`) are worked out in full. Nothing here reads an
index, so each configured repository is "configured, not indexed yet" (one entry per
tracked ref, `lag_seconds: null`, counted as behind) and the vault counts are 0. On a root
nobody has synced that is the reference's answer byte for byte; on a root the reference
has indexed it is not, and the tools crate answers `status` itself through the seam.

## Signals and the end of the process: what Rattle's std has

- `std::process::exit(i32)`, `ExitCode` with `From<u8>`, and `Termination for ExitCode`
  exist. `main` returns an `ExitCode`: 0, 1 (a command failed) or 2 (usage).
- `std::signal::{Signal, Signals}` exists **in Rattle only** (Rust's std has nothing):
  `Signals::new(&[Signal::Terminate, Signal::Interrupt])` blocks those signals for good
  and must be called before the program starts any thread; `wait()` blocks for the next
  one; `close()`. It is a `signalfd`.
- Because Rust's std has no such thing and the conventions allow no `cfg`, this crate
  cannot name it and still build under cargo. The seam is `serve::Shutdown`:

  ```rust
  pub trait Shutdown: Send + 'static {
      fn listen(&mut self) -> Result<()> { Ok(()) }
      fn wait(&mut self) -> Option<String>;
      fn exit(&self) {}
  }
  ```

  The stdio server and the HTTP launchers (`serve_http`, `serve --http` and `ui`) call
  `listen` once before serving. Each gives `wait` a thread. When it returns a
  name, the server logs `<name>: stopping`. Over HTTP, `Hosted::shutdown` refuses
  new requests, waits up to 35 s for calls in flight and ends the accept loop.
  The server exits with code 0. The program cargo builds has `exo_platform::StopSignals` here, and stops as the
  reference does but for difference 13. `NoSignals` returns `None`: the default disposition of SIGTERM and
  SIGINT then ends the process on the spot, without that grace. A Rattle binary would
  get the reference's behaviour with a `main` that makes the `Signals` first:

  ```rust
  struct Stop(std::signal::Signals);
  impl exo_cli::Shutdown for Stop {
      fn wait(&mut self) -> Option<String> {
          match self.0.wait() {
              Ok(std::signal::Signal::Interrupt) => Some("SIGINT".to_string()),
              Ok(_) => Some("SIGTERM".to_string()),
              Err(_) => None,
          }
      }
  }
  ```

- Over stdio the end of input is the ordinary end, and a stop acts like it: the input
  reads as ended from then on (`StoppableInput`), and the message being handled gets up to
  35 s. A thread that waits for input cannot be interrupted, so then the waiting thread
  stops the background work and calls `Shutdown::exit`. After the 35 s
  `ToolSource::end_writes` closes the writes first. The native twin (`rt/crates/exo_cli`)
  has no such stop.
- No panic hook is installed (the reference prints `exograph: thread ... panicked`):
  Rattle's `panic::set_hook` takes a boxed closure, which the conventions steer away
  from, and nothing here is meant to panic.

## Starting a program

Rattle's std has no `process::Command`; cargo's has. `init` registers Claude Desktop and Cursor by
editing their JSON file, which needs none. Claude Code and Codex are registered by
running `claude mcp add ...` and `codex mcp add ...` (after `codex mcp get`, difference
15); that goes through

```rust
pub type BrowserOpener = fn(&Path) -> std::io::Result<()>;

pub trait Runner {
    fn run(&mut self, program: &Path, args: &[OsString]) -> Result<RunOutput, String>;
    fn browser_opener(&self) -> Option<BrowserOpener> { None }
    fn git(&mut self, dir: Option<&Path>, args: &[&str]) -> Result<Vec<u8>, String> { Err(NO_RUNNER) }
}
```

The program cargo builds gives it `exo_platform::Programs` (`std::process::Command`, no
input) and registers both
(`crates/exograph/tests/platform.rs`). A Rattle build has `NoRunner`, which answers "this
build of exograph cannot start another program". `init` then prints, as the reference does for any registration that failed,
`not registered: could not run <path>: ...` with the line to add by hand, and exits 1.
So with `NoRunner`, `exograph init` on a machine that has `claude` or `codex` on `PATH`
makes the root, registers the JSON clients, and exits 1 for the one it could not start;
`--no-clients` or `--client cursor` avoids that. The arguments (`command_args`) and the reading of
the command's answers (`command_outcome`, "already exists" included, and
`codex_outcome`) are pure functions and are tested.

For `ui --open`, the launcher prints the sign-in link first. It gives the opener
only the path of a private redirect page so the link stays out of process arguments.
`Programs` starts the opener and waits for it on a separate thread. The page stays
available until shutdown unless the opener fails at startup (difference 16).

`exograph repo add` looks at a local repository with the system's git, through
`Runner::git`: whether git takes the directory for a repository, its origin as git
would fetch from it, and the branch it is on. `Programs` runs it as `exo_platform`
runs git for a vault (an environment of its own, no hooks, no prompt, a time limit, and
no repository above the directory), and in `/` when no directory is given, where only
the user's and the system's configuration count. With `NoRunner` a path cannot be
added (difference 18).

## Other duties from exo_mcp's NOTES.md

| Duty | Here |
|---|---|
| cut a successful answer to 256 KiB | `fit::fit_answer`, a port; applied in `SessionTools::call` |
| take the root's path out of errors | `tools::public_error`; `Host::public_text` for log lines |
| read `exograph.toml` for each HTTP request | `CliHost::org` calls `Config::load` |
| the tools of a new HTTP session | `CliHost::open`: the config as it is then; a config that cannot be read gives a session whose calls answer `internal` with the reason |
| remove expired exchanged credentials | at start, then every ten minutes (`PRUNE_EVERY`) on a thread that ends with the server |
| free file descriptors for the session caps | measured on hosted startup with the same bounded file-open probe as the reference |
| signals | the `Shutdown` seam above |
| stdio: fatal handshake is exit 1, end of input exit 0 | `serve_stdio` |

## Layout

About 8,600 lines without tests, where the conventions ask for about 1,000. It splits
into three crates, the first two without IO but for what the last column says:

| Would-be crate | Modules | Lines | IO |
|---|---|---|---|
| arguments and clients | `args`, `clients` | 1,153 | `clients`: the JSON config files, at the edge |
| answers | `fit`, `status`, `tools` | 1,119 | `tools::root_texts` resolves one path |
| program | `api`, `demo`, `events`, `follow`, `init`, `repo`, `serve`, `run`, `lib`, `main` | about 6,300 | everything (`follow` reads `exograph.toml`, sleeps and holds a lock) |

## Public API

```
parse_args(&[String], default_root) -> Result<Command, String>     USAGE     utf8_args
Command::{Demo, Serve, ServeHttp, Ui, Sync, Call, CredentialIssue, CredentialRevoke, CredentialList, Init,
          RepoAdd, RepoRemove, RepoList, Version, Help}
Who { agent, as_, for_ }
clients::{Client, Launch::{serve, shell_line, json_entry}, shell_quote, Env, find_on_path, stable_exe,
          Outcome, Runner (run, git), BrowserOpener, RunOutput, NoRunner, installed, register, command_args, command_outcome,
          codex_outcome, server_entry, existing_outcome,
          json_config_place, json_config_path, add_server(old text, launch) -> Result<Option<new text>, String>,
          write_replacing, json_error_text}
init::{InitOptions, InitEnv, InitReport{text, failed}, init, open_root -> OpenRoot{dir, config},
       new_person, existing_person}
fit::{fit_answer(&mut Value, cap) -> bool, fit_or_size, ANSWER_MAX_BYTES}
status::{status, run, Session, expand_repos, repo_glob_match, readable_vaults, writable_vaults, VERSION}
repo::{add_repo(root, value, refs, id, cwd, tools, runner) -> Added{repo, notes}, remove_repo, repo_json, list_json,
       ADDED, NO_REMOTES}
tools::{ToolSet, ToolSource (remote_refs -> RemoteRefs{has, default_branch}), SyncDone, SessionInfo, NoTools,
        SessionTools, not_built, tool_error,
        root_texts, without_root, public_error}
follow::{Follow::{new, refresh, refresh_from}, ConfigText, Looked{changes, refused, current},
         RepoChanges{changed, removed}, one_line, CONFIG_SETTLE, CONFIG_ERROR_MAX_CHARS}
serve::{serve_stdio, serve_http, HttpServer::{bind, local_addr, stopper, run}, HttpStopper::stop,
        CliHost, Log, StderrLog, Shutdown, NoSignals, bind_addresses, allowed_hosts, now_unix, Prefixed}
run::{run_main(args, default_root, platform, stdin, &mut out, &mut err) -> u8,
      run_process(tools), run_process_with(platform), Platform, Failure, caller_of, credential_json,
      EXIT_OK, EXIT_FAILED, EXIT_USAGE}
```

`run_main` takes its streams, so the whole program runs inside a test.

## Agreement with the reference

`tests/reference.rs` plays the groups `usage`, `init`, `status` and `credential` of
`fixtures/compat/` (its `README.md`) with the skeleton binary: each command line runs in
a sandbox (an empty environment, a home of its own), and standard output, standard
error, the exit code and what is left in the sandbox (files, directories, links, and
which of them only their owner may read) have to be what the original did. It is
outside `src/`, so only cargo builds it. It does not need the original, and a missing
fixture fails it. The places that differ are marked there with a number of the next
section.

The stdio and HTTP sessions, and these groups again, are played with the complete program
in `crates/exograph/tests/reference.rs`: like the reference, it serves as the `indexer`,
which the skeleton never is.

## Deliberate differences

1. **With `NoTools` (the skeleton binary), the role is `reader`.** The reference's
   `serve` takes the indexer lease and says `serving <dir> as indexer`; the skeleton
   indexes nothing, and no `index/` directory appears under the root. The binary
   `exograph` takes the lease (`exo_tools`), and its stdio session is compared with the
   reference's, role included, in `crates/exograph/tests/reference.rs`.
2. **Answers come in the order asked.** The reference answers a `ping` while a tool call
   is running; here one line is answered before the next is read. Same lines.
3. **The handshake failure text** is `exo_mcp`'s (its NOTES.md, difference 5).
4. **With `NoTools` (the skeleton binary), seven tools and `sync` are refused as not
   built**, with the bodies above. The binary `exograph` of the crate `exograph` has
   them all.
5. **In a Rattle build `claude` and `codex` are not started** (`NoRunner`), and
   SIGTERM and SIGINT end a server on the spot (`NoSignals`). The Cargo program
   registers both clients and handles signals over stdio as described above and
   over HTTP as difference 13 describes.
6. **Claude Desktop's directory** is chosen by `std::env::consts::OS == "macos"` at run
   time where the reference uses `cfg!(target_os = "macos")`: the same directory on each
   system, without a `cfg`.
7. **A client's JSON config with the same key twice**: `exo_json` keeps the first
   position and the last value; the reference's own reader keeps both entries. A number
   is written back as `exo_json` prints it, which is `serde_json`'s form (compared for
   `1.0`, `-0`, `1E5`, `0.1e-7`, `18446744073709551615`).
8. **A credential file that is not JSON** is reported by `credential list` in
   `exo_access`'s words (`expected an object`), not `serde_json`'s
   (`expected value at line 1 column 1`). That text comes from `exo_access`.
9. **`status` on an indexed root** has no index to read (see above).
10. **No panic hook**. Vault commits in hosted mode are the tool
    source's (`ToolSource::start_hosting`, `stop_hosting`; `exo_tools/NOTES.md`,
    "Hosted commits").
11. Text that is not JSON (`call`'s arguments, a client's config) is refused when
    `exo_json` refuses it; the message is `serde_json`'s words from
    `exo_mcp::serde_text::error_text`, and `exo_json`'s own only if that has none.
12. `write_replacing` removes its temporary file also when writing it failed.
13. **While an HTTP server stops** (cargo's build), a new connection is answered `503`,
    where the reference has closed its listener and the connection is refused. A call
    whose body is read but which is not counted yet when the stop begins is refused with
    `503`, where the reference counts it and runs it. The MCP transport waits for
    the final response write. The Inspector checks the stopping flag before serving
    a page. Its API guard spans the handler through response construction. Exit can
    race the connection writing the response.
14. **An HTTP server that cannot bind its address** leaves the vaults as they are. The
    reference starts committing before it binds, so it commits what was uncommitted and
    then fails.
15. **`init` and a client that has a server named `exograph`.** The reference runs
    `codex mcp add`, which replaces the entry without asking (seen with Codex 0.179.0).
    Here `codex mcp get exograph --json` is asked first, and only its "No MCP server
    named" leads to `mcp add`; any other failure registers nothing and exits 1. For
    every client an entry with the same command and arguments is `already registered`,
    but for one that is turned off in Codex. Any other is left as it is, and the report
    says what it runs (never its environment) and how to replace it, where the reference
    says only `already has a server named exograph`. Such a client does not count as
    registered.
    Claude Code's own `mcp add` refuses the name; its entry is then read from
    `.claude.json`, in `CLAUDE_CONFIG_DIR` or the home directory. When a client has the server, the report
    gives the README's first prompt, which names Exograph (`init::FIRST_PROMPT`,
    `tests/first_prompt.rs`), where the reference ends with "ask it to remember
    something": Claude Code took that for its own memory.
16. **Browser handoff.** The reference keeps the redirect until shutdown even
    when the opener cannot start. It never waits for the opener. The Cargo product
    removes the page and points to the printed link on a spawn error or a nonzero
    exit in the first five seconds. A signal or later exit can simply mean the
    browser closed, so the page stays until shutdown. This adapter uses `open` on
    macOS and `xdg-open` on other Unix systems. The reference also supports Windows.
    With `NoRunner`, the Rattle build and Cargo skeleton print the link and skip
    the browser handoff even when given `--open`.
17. **The offline demo (#469).** The reference tag predates the command. The
    demo entry and clarified default root are recorded in `fixtures/compat/usage.json`.
    The complete program in both builds writes through `note_append`, which
    initializes the vault with `exo_write::GitSkeleton`. With no Git executable
    the demo still works, where the later original would fail. The tool-less
    skeleton reports the missing tool and removes its temporary root.
    The command itself is checked by `exograph/tests/demo.rs`. A tool panic
    runs cleanup in Cargo builds that unwind. Rattle aborts on a panic,
    which can leave the temporary vault behind.
18. **`exograph repo add`, `remove` and `list` (#352).** The reference tag has no such
    command and answers `unknown command "repo"`; the original has it since its #503.
    The help lines are recorded in `fixtures/compat/usage.json`, and the comment that
    `init` writes above the `[[repo]]` tables, which names the command now, is marked
    wherever a fixture shows a new `exograph.toml`. `--ref` or `--id` given to another
    command is answered `--ref does not apply to ...`, as the original answers now,
    where the tag says `unknown option`. The command is the original's:
    `repo.rs` is its `add_repo`, `source` and `look_at_refs`, and `exo_config::edit`
    its change of the file, with the same entry on standard output and the same notes
    and refusals on standard error. Against the original on `main` it differs in what
    this program has no way to do alike:
    - A remote is asked as the next sync will fetch from it (`ToolSource::remote_refs`),
      not by `git ls-remote`. The reason that follows `does not answer` is therefore
      this program's own, where the original repeats what git wrote.
    - Whether a remote has a ref, one given with `--ref` or the default `HEAD`, is
      decided as the fetch decides it
      (`exo_tools::remote::names_ref`: the full name, or the name under `refs/`,
      `refs/tags/`, `refs/heads/` or `refs/remotes/`). The original takes any ref that
      ends with `/<name>`, as `git ls-remote` matches a pattern, so it is silent about
      `--ref x` when the remote has only `refs/heads/a/x`, which no sync would index.
      Here that is said: `<url> has no ref x now`. The branch a checkout is on is asked
      about by its full name under the same rule, where the original takes that name
      alone; they part only for an origin that has no branch `<name>` and has a
      branch, a tag or another ref under `refs/` or `refs/remotes/` literally named
      `refs/heads/<name>`.
    - With `NoRunner` (the Rattle build, and the skeleton) there is no git to look at a
      directory with: a path, or a `file://` URL of this machine, is refused with
      `git: this build of exograph cannot start another program`. The Rattle build asks a remote over http and https in process
      and says of any other URL that `this build of exograph asks a remote over http
      and https only`; with `NoTools` (the skeleton) no remote is asked (`this build of
      exograph asks no remote`). Either is a note after `does not answer now`, and the
      URL is added. `remove` and `list` are complete in every build.
    `repo_tests.rs` has the original's unit tests with git and the remote played by
    fakes; `exograph/tests/repo_command.rs` runs the program with the system's git,
    as the original's `tests/repo_command.rs` does, its first test with three servers
    running while the file changes (difference 19).
19. **A running server follows the `[[repo]]` list of `exograph.toml`** (#329; "The
    seam for the tools crate"). The reference does since its PR 339, which is after
    the tag: the tag serves the list it started with until it is restarted, and its
    `status` has no `server.config_error`. Only the list follows, here as there; which
    config a session has the rest from is said under "The seam for the tools crate"
    (a stdio session from the start of the server, a hosted one from when it was
    opened, which is older than this change: `exo_tools`' difference 12). Against the
    reference as it is on `main` one thing of the following itself differs in this
    crate: the reference is handed the text of the file it parsed, and a server here is handed the parsed file and reads the text a moment
    later (`Follow::new`). It keeps that text as its starting text when it lists the
    repositories of the config it was handed, and then every look compares texts, the
    first one too (`a_server_knows_the_text_it_started_from`). When the file changed
    in that moment to other repositories, or cannot be read, the server knows no
    text: its first look takes a file that lists the repositories it started with
    for the file it started with at one read, and an edit that is taken back to the
    starting text between the two reads of that first look is looked at once more, a
    call or a tick later (`the_first_look_knows_the_file_the_server_started_with`).
    Both cases are in the native build's
    `differential_two_reads_of_a_changed_file_match_the_twin`, which runs both
    builds. What differs in the indexer is `exo_tools`' difference 12.
    `exograph/tests/follow.rs` runs the reference's scenarios against the program,
    `exograph/tests/repo_command.rs` changes the file with `exograph repo add` and
    `remove` under three running servers, and `tests/follow_pipe.rs` has the config
    that is a pipe.

## std APIs

`env::{args_os, var_os, home_dir, temp_dir, current_dir, current_exe, split_paths, consts::OS}`,
`fs::{read_to_string, canonicalize, metadata, rename, remove_file,
create_dir_all, remove_dir_all, write, File::create,
File::set_permissions}`, `path::{Path, PathBuf, absolute}` (through `exo_write`),
`io::{Read, Write, stdin, stdout, stderr}`, `net::{SocketAddr, ToSocketAddrs for &str}`,
`thread::spawn` and `JoinHandle::join`, `sync::{Arc, Mutex, Condvar::wait_timeout}`,
`time::{SystemTime, UNIX_EPOCH, Instant, Duration}`, `process::ExitCode`. Each was found
in Rattle's library. The tests also use `net::TcpStream` and `sync::mpsc`.
The Cargo browser opener uses `process::Command` in `exo_platform`.

Recursion: the three walks of `fit` recurse over a JSON value and stop at depth 128
(`fit::MAX_DEPTH`). The live activity recorder's `Found::walk` also descends through
nested results with a depth bound. No `unsafe` or `dyn`. Conditional compilation selects tests, embedded assets,
the Cargo browser adapter and unwind handling. Server threads share state with `Arc`.

## Workarounds for sibling crates

None was needed. One thing to know: `exo_access` words a broken credential file
differently from the reference (difference 8).

## Properties to prove first

1. **`parse_args` is total**: it returns for every argument list and never panics; every
   index is below `args.len()`.
2. **The exit code is 0, 1 or 2**, and 2 exactly when `parse_args` or `utf8_args`
   failed; then nothing was written to standard output and no file was touched.
3. **`add_server` only adds**: for `add_server(Some(t), l) = Ok(Some(u))`, `u` parses,
   every key and value of `t` is in `u` in its order, and `u` has
   `mcpServers.exograph == l.json_entry()`; `add_server(Some(u), l) = Ok(None)`.
4. **`shell_quote` round-trips**: a POSIX shell reads `shell_quote(w)` back as `w`.
5. **`fit_answer` never grows an answer beyond its marks and never touches a location**:
   every string under a key of `LOCATION_KEYS` is unchanged, every list keeps a prefix
   of its items and at least one, and if it returns with the answer over the cap then no
   content string is longer than 256 bytes and no list has two items.
6. **`SessionTools::call` serves at most 256 KiB**: `Ok(v)` implies
   `to_vec(v).len() <= ANSWER_MAX_BYTES` and `v` is sorted.
7. **No error names the root**: for every error out of `SessionTools::call`, the message
   does not contain the root's directory.
8. **`init` on an existing root writes nothing under it.**
