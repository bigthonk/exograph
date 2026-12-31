//! The commands: what `main` does once the arguments are parsed. A port of `run` and
//! `main` in the reference's `src/main.rs`.
//!
//! Nothing here panics on what a user can type, and every failure ends as a message
//! on standard error and an exit code: 2 for a command line that cannot be read (with
//! the usage after it), 1 for a command that failed, 0 otherwise.

use std::ffi::OsString;
use std::io::{Read, Write};
use std::path::Path;

use exo_access::{
    Caller, DirStore, Error, OsRandom, caller_from_agent_flag, caller_from_flags, credential,
};
use exo_access::{Credential, format_rfc3339};
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::jsonrpc::RequestId;
use exo_mcp::{CallContext, ToolError};

use crate::args::{Command, USAGE, Who, parse_args, utf8_args};
use crate::clients::Runner;
use crate::init::{InitEnv, InitOptions, OpenRoot, init, open_root};
use crate::serve::{HttpServer, Shutdown, StderrLog, contract_catalog, now_unix, serve_stdio};
use crate::status::VERSION;
use crate::tools::{SessionTools, ToolSource, tool_error};

/// The exit code of a command that worked.
pub const EXIT_OK: u8 = 0;
/// The exit code of a command that failed.
pub const EXIT_FAILED: u8 = 1;
/// The exit code of a command line that could not be read.
pub const EXIT_USAGE: u8 = 2;

/// What the program is built with: the tools, how another program is started, and what
/// stops a server. `src/main.rs` gives [`crate::NoTools`], [`crate::NoRunner`] and
/// [`crate::NoSignals`].
pub struct Platform<S: ToolSource, R: Runner, D: Shutdown> {
    pub tools: S,
    pub runner: R,
    pub shutdown: D,
}

/// Why a command failed: the command itself, or writing its output.
#[derive(Debug)]
pub enum Failure {
    /// The error, with the code and the text the reference gives it.
    Command(ToolError),
    /// Standard output could not be written, most often because whatever read it has
    /// gone (a closed pipe). What the command did, it did.
    Output(std::io::Error),
}

impl From<Error> for Failure {
    fn from(e: Error) -> Failure {
        Failure::Command(tool_error(&e))
    }
}

impl From<ToolError> for Failure {
    fn from(e: ToolError) -> Failure {
        Failure::Command(e)
    }
}

fn print_out<O: Write>(out: &mut O, text: &str) -> Result<(), Failure> {
    if let Err(e) = out.write_all(text.as_bytes()) {
        return Err(Failure::Output(e));
    }
    match out.flush() {
        Ok(()) => Ok(()),
        Err(e) => Err(Failure::Output(e)),
    }
}

/// A message that cannot be written is dropped; it changes neither what the command
/// did nor its exit code.
fn print_err<E: Write>(err: &mut E, text: &str) {
    let _ = err.write_all(text.as_bytes());
    let _ = err.flush();
}

/// A value as the reference prints one: keys sorted, two spaces, a line end.
fn print_json<O: Write>(out: &mut O, value: &Value) -> Result<(), Failure> {
    let mut sorted = value.clone();
    sorted.sort_all_keys();
    let mut text = exo_json::to_string_pretty(&sorted);
    text.push('\n');
    print_out(out, &text)
}

/// The caller the flags name, checked against the config.
///
/// `--as` (with `--for`) must give a chain that may act: anything else is `refused`,
/// and the server does not start. `--agent <name>` is `--as agent:<name>`.
pub fn caller_of(who: &Who, root: &OpenRoot) -> Result<Option<Caller>, Error> {
    if let Some(as_) = &who.as_ {
        let for_ = if who.for_.is_empty() {
            None
        } else {
            Some(who.for_.join(" > "))
        };
        return match caller_from_flags(&root.config.org, as_, for_.as_deref()) {
            Ok(caller) => Ok(Some(caller)),
            Err(e) => Err(Error::refused(format!("cannot start as {as_}: {e}"))),
        };
    }
    match &who.agent {
        None => Ok(None),
        Some(name) => match caller_from_agent_flag(&root.config.org, name) {
            Ok(caller) => Ok(Some(caller)),
            Err(e) => Err(Error::refused(format!("cannot start as agent:{name}: {e}"))),
        },
    }
}

fn time_or_null(time: Option<i64>) -> Value {
    match time {
        Some(time) => Value::String(format_rfc3339(time)),
        None => Value::Null,
    }
}

/// A credential as `exograph credential` prints it. Never the token.
pub fn credential_json(c: &Credential, state: &str) -> Value {
    let mut chain = Vec::new();
    for identity in c.chain.to_strings() {
        chain.push(Value::String(identity));
    }
    let parent = match &c.parent {
        Some(parent) => Value::String(parent.clone()),
        None => Value::Null,
    };
    ObjectBuilder::new()
        .field("id", c.id.as_str())
        .field("ref", c.log_ref())
        .field("chain", Value::Array(chain))
        .field("state", state)
        .field("created", format_rfc3339(c.created))
        .field("expires", time_or_null(c.expires))
        .field("revoked", time_or_null(c.revoked))
        .field("parent", parent)
        .build()
}

/// What `exograph sync` answers in a build that has no indexer.
pub const SYNC_NOT_BUILT: &str = "`exograph sync` is not built into this exograph binary yet: nothing in this build fetches or indexes a repository";

/// `exograph call`: one tool, through the same validation and the same tools as a
/// server session.
fn call<S: ToolSource>(
    root: &OpenRoot,
    caller: Option<Caller>,
    tool: &str,
    args: Value,
    source: &S,
) -> Result<Value, Failure> {
    let catalog = contract_catalog()?;
    let known = catalog.find(tool).is_some();
    let set = source.open(&root.dir, &root.config);
    let mut tools = SessionTools::new(catalog, &root.dir, root.config.clone(), set);
    let empty = Map::new();
    let given = match &args {
        Value::Object(given) => given,
        _ => {
            if known {
                return Err(Failure::Command(ToolError::invalid(
                    "arguments",
                    "tool arguments must be a JSON object",
                )));
            }
            // The unknown name is answered first, as the reference answers it.
            &empty
        }
    };
    let id = RequestId::Number(0);
    let context = CallContext {
        given,
        client: None,
        protocol_version: None,
        request_id: &id,
    };
    match exo_mcp::session::run_tool(&mut tools, tool, given, caller.as_ref(), &context) {
        Ok(answer) => Ok(answer),
        Err(e) => Err(Failure::Command(e)),
    }
}

fn run<S: ToolSource, R: Runner, D: Shutdown, I: Read, O: Write, E: Write>(
    command: Command,
    platform: Platform<S, R, D>,
    stdin: I,
    out: &mut O,
    err: &mut E,
) -> Result<u8, Failure> {
    let mut platform = platform;
    match command {
        Command::Demo {
            same_client,
            without_correction,
            json,
        } => {
            let replay = crate::demo::replay(&platform.tools, same_client, without_correction)?;
            if json {
                print_json(out, &replay)?;
            } else {
                print_out(out, &crate::demo::story(&replay)?)?;
            }
            Ok(EXIT_OK)
        }
        Command::Init {
            root,
            name,
            org,
            repos,
            clients,
            no_clients,
        } => {
            let env = InitEnv::from_process()?;
            let options = InitOptions {
                root,
                name,
                org,
                repos,
                clients,
                no_clients,
            };
            let report = init(&options, &env, &mut platform.runner)?;
            print_out(out, &report.text)?;
            Ok(if report.failed { EXIT_FAILED } else { EXIT_OK })
        }
        Command::Version => {
            print_out(out, &format!("exograph {VERSION}\n"))?;
            Ok(EXIT_OK)
        }
        Command::Help => {
            print_out(out, USAGE)?;
            Ok(EXIT_OK)
        }
        Command::Serve { root, who } => {
            let root = open_root(&root)?;
            let caller = caller_of(&who, &root)?;
            serve_stdio(
                &root.dir,
                root.config,
                caller,
                std::sync::Arc::new(platform.tools),
                stdin,
                out,
                err,
                platform.shutdown,
            )?;
            Ok(EXIT_OK)
        }
        Command::Ui {
            root,
            as_,
            port,
            open,
        } => {
            let root = open_root(&root)?;
            let identity = match as_ {
                Some(name) => name,
                None => format!(
                    "person:{}",
                    crate::init::select_person(
                        &root,
                        None,
                        || {
                            exo_config::init::login_name()
                                .as_deref()
                                .and_then(exo_config::init::name_from_login)
                        },
                        "--as person:<name>"
                    )?
                ),
            };
            let caller = caller_from_flags(&root.config.org, &identity, None)
                .map_err(|e| Error::refused(format!("cannot start as {identity}: {e}")))?;
            crate::api::local::serve(root, caller, port, open, platform)?;
            Ok(EXIT_OK)
        }
        Command::ServeHttp {
            root,
            addr,
            allow_remote,
            allowed_hosts,
            ui,
        } => {
            let root = open_root(&root)?;
            let mut shutdown = platform.shutdown;
            shutdown.listen()?;
            let server = HttpServer::bind(
                &root.dir,
                &root.config,
                &addr,
                allow_remote,
                &allowed_hosts,
                platform.tools,
                StderrLog,
            )?;
            server.run_with_ui(shutdown, ui);
            Ok(EXIT_OK)
        }
        Command::CredentialIssue { root, who, expires } => {
            let root = open_root(&root)?;
            let now = now_unix();
            let expires = match expires {
                None => None,
                Some(text) => {
                    let seconds = credential::parse_duration(&text)?;
                    match now.checked_add(seconds) {
                        Some(at) => Some(at),
                        None => {
                            return Err(Error::invalid(
                                "expires",
                                format!("{text:?} is too far away"),
                            )
                            .into());
                        }
                    }
                }
            };
            let caller = match caller_of(&who, &root)? {
                Some(caller) => caller,
                None => return Err(Error::invalid("as", "--as names no caller".to_string()).into()),
            };
            let mut store = DirStore::new(&root.dir);
            let mut random = OsRandom;
            let issued = credential::issue(
                &mut store,
                &mut random,
                &root.config.org,
                caller.chain,
                expires,
                now,
            )?;
            let mut shown = credential_json(&issued.credential, "live");
            if let Some(map) = shown.as_object_mut() {
                map.insert("token", Value::String(issued.token.clone()));
            }
            print_json(out, &shown)?;
            print_err(
                err,
                "exograph: the token is shown once; the root keeps only its SHA-256\n",
            );
            Ok(EXIT_OK)
        }
        Command::CredentialRevoke { root, id } => {
            let root = open_root(&root)?;
            let mut store = DirStore::new(&root.dir);
            let revoked = credential::revoke(&mut store, &id, now_unix())?;
            print_json(out, &credential_json(&revoked, "revoked"))?;
            Ok(EXIT_OK)
        }
        Command::CredentialList { root } => {
            let root = open_root(&root)?;
            let listing = credential::list_all(&DirStore::new(&root.dir))?;
            for skipped in &listing.unreadable {
                print_err(err, &format!("exograph: skipped: {skipped}\n"));
            }
            let all = listing.credentials;
            let now = now_unix();
            let mut listed = Vec::with_capacity(all.len());
            for one in &all {
                listed.push(credential_json(one, credential::state(&all, one, now)));
            }
            print_json(out, &Value::Array(listed))?;
            Ok(EXIT_OK)
        }
        Command::Sync { root, fetch, repo } => {
            let root = open_root(&root)?;
            let done = match platform
                .tools
                .sync(&root.dir, &root.config, fetch, repo.as_deref())
            {
                Some(Ok(done)) => done,
                Some(Err(e)) => return Err(Failure::Command(e)),
                None => {
                    return Err(Failure::Command(
                        ToolError::refused(SYNC_NOT_BUILT).with("not_built", Value::Bool(true)),
                    ));
                }
            };
            for note in &done.notes {
                print_err(err, &format!("exograph: {note}\n"));
            }
            print_json(out, &done.report)?;
            let ok = match done.report.get("ok") {
                Some(Value::Bool(ok)) => *ok,
                _ => false,
            };
            Ok(if ok { EXIT_OK } else { EXIT_FAILED })
        }
        Command::RepoAdd {
            root,
            source,
            refs,
            id,
        } => {
            let root = open_root(&root)?;
            let cwd = match std::env::current_dir() {
                Ok(cwd) => cwd,
                Err(e) => return Err(Error::io("find the current directory".to_string(), e).into()),
            };
            let added = crate::repo::add_repo(
                &root,
                &source,
                &refs,
                id.as_deref(),
                &cwd,
                &platform.tools,
                &mut platform.runner,
            )?;
            for note in &added.notes {
                print_err(err, &format!("exograph: {note}\n"));
            }
            print_json(out, &crate::repo::repo_json(&added.repo))?;
            print_err(err, &format!("exograph: {}\n", crate::repo::ADDED));
            Ok(EXIT_OK)
        }
        Command::RepoRemove { root, id } => {
            let root = open_root(&root)?;
            print_json(
                out,
                &crate::repo::repo_json(&crate::repo::remove_repo(&root, &id)?),
            )?;
            Ok(EXIT_OK)
        }
        Command::RepoList { root } => {
            let root = open_root(&root)?;
            print_json(out, &crate::repo::list_json(&root.config))?;
            Ok(EXIT_OK)
        }
        Command::Call {
            root,
            who,
            tool,
            args,
        } => {
            let args = match exo_json::parse(&args) {
                Ok(args) => args,
                Err(e) => {
                    return Err(Error::invalid(
                        "arguments",
                        format!(
                            "not valid JSON: {}",
                            crate::clients::json_error_text(&args, &e)
                        ),
                    )
                    .into());
                }
            };
            let root = open_root(&root)?;
            let caller = caller_of(&who, &root)?;
            let answer = call(&root, caller, &tool, args, &platform.tools)?;
            print_json(out, &answer)?;
            Ok(EXIT_OK)
        }
    }
}

/// The whole program over the streams given: parses `args` (those after the program
/// name), runs the command, prints, and gives the exit code. `default_root` is the
/// root of a command without `--root`.
pub fn run_main<S: ToolSource, R: Runner, D: Shutdown, I: Read, O: Write, E: Write>(
    args: Vec<OsString>,
    default_root: Option<std::path::PathBuf>,
    platform: Platform<S, R, D>,
    stdin: I,
    out: &mut O,
    err: &mut E,
) -> u8 {
    let parsed = match utf8_args(args) {
        Ok(args) => parse_args(&args, default_root),
        Err(message) => Err(message),
    };
    let command = match parsed {
        Ok(command) => command,
        Err(message) => {
            print_err(err, &format!("exograph: {message}\n\n{USAGE}"));
            return EXIT_USAGE;
        }
    };
    let is_call = matches!(command, Command::Call { .. });
    match run(command, platform, stdin, out, err) {
        Ok(code) => code,
        Err(Failure::Command(e)) => {
            if is_call {
                // A failed tool call prints the same body an MCP client would get. When
                // that fails too, the message below still says what went wrong.
                let _ = print_json(out, &e.to_json());
            }
            print_err(err, &format!("exograph: {}\n", e.message));
            EXIT_FAILED
        }
        Err(Failure::Output(e)) => {
            print_err(err, &format!("exograph: could not write the output: {e}\n"));
            EXIT_FAILED
        }
    }
}

/// [`run_main`] over the process's own arguments and streams.
pub fn run_process_with<S: ToolSource, R: Runner, D: Shutdown>(
    platform: Platform<S, R, D>,
) -> std::process::ExitCode {
    let mut args: Vec<OsString> = Vec::new();
    let mut first = true;
    for arg in std::env::args_os() {
        if first {
            first = false;
        } else {
            args.push(arg);
        }
    }
    let stdin = std::io::stdin();
    let mut out = std::io::stdout();
    let mut err = std::io::stderr();
    let code = run_main(
        args,
        exo_config::init::default_root(),
        platform,
        stdin,
        &mut out,
        &mut err,
    );
    std::process::ExitCode::from(code)
}

/// The `exograph` program with `tools` behind it, and nothing that starts another
/// program or waits for a signal. This is all a `main` has to call.
pub fn run_process<S: ToolSource>(tools: S) -> std::process::ExitCode {
    run_process_with(Platform {
        tools,
        runner: crate::clients::NoRunner,
        shutdown: crate::serve::NoSignals,
    })
}

/// Whether `dir` holds an `exograph.toml`.
pub fn is_root(dir: &Path) -> bool {
    dir.join(exo_config::FILE_NAME).exists()
}
