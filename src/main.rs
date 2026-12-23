//! The `exograph` command line. It only parses arguments and prints; the work is in the
//! library.
//!
//! ```text
//! exograph demo  [--same-client] [--without-correction] [--json]
//! exograph init  [--root <dir>] [--name <name>] [--org <name>] [--repo <url or path>]... [--client <name>]... [--no-clients]
//! exograph serve --root <dir> [--as <identity> [--for <identity>]... | --agent <name>]
//! exograph serve --root <dir> --http <addr> [--allow-remote] [--allowed-host <name>]... [--ui]
//! exograph ui    [--root <dir>] [--as person:<name>] [--port <port>] [--open]
//! exograph credential issue --root <dir> --as <identity> [--for <identity>]... [--expires <duration>]
//! exograph credential revoke --root <dir> <id>
//! exograph credential list --root <dir>
//! exograph sync  --root <dir> [--no-fetch] [--repo <id>]
//! exograph repo add --root <dir> <url or path> [--ref <ref>]... [--id <id>]
//! exograph repo remove --root <dir> <id>
//! exograph repo list --root <dir>
//! exograph call  --root <dir> [--as <identity> [--for <identity>]... | --agent <name>] <tool> ['<json arguments>']
//! exograph --version
//! ```
//!
//! Commands that take `--root` default to `$EXOGRAPH_ROOT`, or `~/exograph` when
//! that is unset. The demo always creates its own temporary root.

#![forbid(unsafe_code)]

mod demo;

use std::io::Write;
use std::path::PathBuf;
use std::process::ExitCode;

use exograph::access::{Caller, caller_from_agent_flag, caller_from_flags, credential};
use exograph::error::{Error, Result};
use exograph::mcp;
use exograph::mcp::clients::{self, Client, Launch, Outcome};
use exograph::store::config::RepoConfig;
use exograph::store::edit::{add_repo, remove_repo, shown_id, shown_url};
use exograph::store::init::{self as root_init, NewRoot};
use exograph::store::{Lease, Root, SyncOptions, SyncReport, sync_all};
use exograph::util::{format_rfc3339, now_unix};
use serde_json::{Value, json};

const USAGE: &str = "\
exograph: an MCP-first, code-aware memory engine

Usage:
  exograph demo [--same-client] [--without-correction] [--json]
      Replay a launch decision offline with simulated clients in a temporary root.
      Use a new session of the same client, omit the correction or print the JSON replay.
  exograph init [--root <dir>] [--name <name>] [--org <name>] [--repo <url or path>]...
                [--client <name>]... [--no-clients]
      Make a root, then register it with the MCP clients on this machine. The root
      has you as its one person (--name, else your login name), an organisation
      (--org, else your name), an agent for each client, and the repositories given
      with --repo: a clone URL, or the path of a local repository, such as `.`.
      Clients: claude-code, claude-desktop, cursor, codex. Without --client, every one
      that is installed; --no-clients registers none. Run again on an existing root,
      it leaves exograph.toml as it is and registers the clients only.
  exograph serve --root <dir> [--as <identity> [--for <identity>]... | --agent <name>]
      Serve the eight tools to one MCP client over stdio.
  exograph serve --root <dir> --http <addr> [--allow-remote] [--allowed-host <name>]... [--ui]
      Preview. Serve the eight tools over streamable HTTP at http://<addr>/mcp. Every request
      carries Authorization: Bearer <token>, and the token alone says who is calling.
      Only a loopback address is served unless --allow-remote is given; TLS must then
      be terminated in front of the server. A request's Host must be localhost,
      127.0.0.1, [::1], the bound address, or a name given with --allowed-host
      (name for any port, name:port for one; repeat the flag for more), with or
      without --allow-remote; behind a proxy, pass its public name. A request with an
      Origin header is refused, except as --ui allows. Writes are committed to each
      vault's git every [hosted] commit_seconds (default 30). --ui also serves the web
      UI: its pages at http://<addr>/ hold no data and need no token, and its API at
      /api/* takes the bearer token of each person's own credential, as /mcp does, and
      accepts an Origin only when it is this server itself.
  exograph ui [--root <dir>] [--as person:<name>] [--port <port>] [--open]
      Preview. Serve the web UI to one person on this machine, at http://127.0.0.1:<port>/
      (4747 by default, or a free port when it is taken; --port 0 picks one). It acts
      as --as, else as the root's one person or the one named like your login. It
      prints a link with a token made at start; only that link opens the UI. --open
      opens it in your browser.
  exograph credential issue --root <dir> --as <identity> [--for <identity>]... [--expires <duration>]
      Issue a credential for the chain and print its token, once. The duration is
      like 90s, 45m, 12h or 30d; without one the credential does not expire.
  exograph credential revoke --root <dir> <id>
      Revoke a credential, and with it every credential exchanged from it.
  exograph credential list --root <dir>
      List the credentials, without tokens.
  exograph sync --root <dir> [--no-fetch] [--repo <id>]
      Fetch the configured repositories and bring the index up to date.
      Prints a JSON report. --no-fetch indexes what the mirrors already hold.
  exograph repo add [--root <dir>] <url or path> [--ref <ref>]... [--id <id>]
      Add a repository to exograph.toml, and print its entry. Running servers take it
      up without a restart, within seconds or after the sync they are in; with none
      running, run `exograph sync`.
      Give a clone URL, or the path of a local repository, such as `.`: its origin is
      tracked when that is a remote that answers, and otherwise the local repository
      itself. Standard error says which, and why. Without --ref: the default branch,
      and the branch a checkout is on when its origin has it. --id names the
      repository when the id made from the URL is taken or does not suit.
  exograph repo remove [--root <dir>] <id>
      Take a repository out of exograph.toml, with the comments inside its table.
      Its index goes, its mirror stays.
  exograph repo list [--root <dir>]
      Print the repositories of exograph.toml. The `status` tool says how far each is.
  exograph call --root <dir> [--as <identity> [--for <identity>]... | --agent <name>] <tool> ['<json arguments>']
      Run one tool and print its JSON result.
  exograph --version
  exograph --help

<dir> is a root: a directory with an exograph.toml (docs/CONTRACT.md, sections 1 and 7).
Commands with --root default to $EXOGRAPH_ROOT, or ~/exograph when that is unset.
--as names who is calling: person:<name> or agent:<name>. --for names who the work is
for, and is given once for each earlier identity of the chain, in order:
  --as agent:review-bot --for person:alice --for agent:alice-assistant
A --for value may also hold several identities, 'person:alice > agent:alice-assistant'.
The server refuses to start when the chain may not act (docs/CONTRACT.md, section 7.3).
--agent <name> means --as agent:<name>.
";

/// Who the command runs as, as the flags give it.
#[derive(Debug, Default, PartialEq)]
struct Who {
    /// `--agent <name>`: `--as agent:<name>` (contract 7.4, row 30).
    agent: Option<String>,
    /// `--as <identity>`.
    as_: Option<String>,
    /// `--for <identity>`, once per identity before `--as`, in chain order. A value may
    /// also be a whole chain, `a > b`.
    for_: Vec<String>,
}

impl Who {
    #[cfg(test)]
    fn agent(name: &str) -> Who {
        Who {
            agent: Some(name.to_string()),
            ..Who::default()
        }
    }

    /// The caller these flags name, checked against the config.
    ///
    /// `--as` (with `--for`) must give a chain that may act: anything else is an error,
    /// and the server does not start. `--agent <name>` is `--as agent:<name>` and is
    /// checked the same way.
    fn caller(&self, root: &Root) -> Result<Option<Caller>> {
        if let Some(as_) = &self.as_ {
            let for_ = (!self.for_.is_empty()).then(|| self.for_.join(" > "));
            return caller_from_flags(&root.config, as_, for_.as_deref())
                .map(Some)
                .map_err(|e| Error::refused(format!("cannot start as {as_}: {e}")));
        }
        match &self.agent {
            None => Ok(None),
            Some(name) => caller_from_agent_flag(&root.config, name)
                .map(Some)
                .map_err(|e| Error::refused(format!("cannot start as agent:{name}: {e}"))),
        }
    }
}

/// A parsed command line.
#[derive(Debug, PartialEq)]
enum Command {
    Demo(demo::Options),
    Serve {
        root: PathBuf,
        who: Who,
    },
    Sync {
        root: PathBuf,
        fetch: bool,
        repo: Option<String>,
    },
    Call {
        root: PathBuf,
        who: Who,
        tool: String,
        args: String,
    },
    ServeHttp {
        root: PathBuf,
        addr: String,
        allow_remote: bool,
        allowed_hosts: Vec<String>,
        /// `--ui`: also serve the web UI and its API.
        ui: bool,
    },
    Ui {
        root: PathBuf,
        /// `--as`: the person; without it, the root's one person.
        as_: Option<String>,
        /// `--port`.
        port: Option<u16>,
        /// `--open`.
        open: bool,
    },
    RepoAdd {
        root: PathBuf,
        /// A clone URL or a local path.
        source: String,
        /// `--ref`, in order; empty for the default ones.
        refs: Vec<String>,
        /// `--id`.
        id: Option<String>,
    },
    RepoRemove {
        root: PathBuf,
        id: String,
    },
    RepoList {
        root: PathBuf,
    },
    CredentialIssue {
        root: PathBuf,
        who: Who,
        expires: Option<String>,
    },
    CredentialRevoke {
        root: PathBuf,
        id: String,
    },
    CredentialList {
        root: PathBuf,
    },
    Init {
        root: PathBuf,
        /// `--name`: the person, on a new root the one person.
        name: Option<String>,
        /// `--org`: the organisation of a new root.
        org: Option<String>,
        /// `--repo`, each a clone URL or a local path, for a new root.
        repos: Vec<String>,
        /// `--client`, in order; empty for every installed client.
        clients: Vec<String>,
        /// `--no-clients`.
        no_clients: bool,
    },
    Version,
    Help,
}

/// Parses the arguments after the program name. A command without `--root` gets
/// `default_root`. The error is a message for the user.
fn parse_args(
    args: &[String],
    default_root: Option<PathBuf>,
) -> std::result::Result<Command, String> {
    let Some((first, rest)) = args.split_first() else {
        return Err("no command given".to_string());
    };
    // `credential issue` is parsed as the command `credential-issue`.
    let (command, rest) = match first.as_str() {
        "--version" | "-V" => return Ok(Command::Version),
        "--help" | "-h" | "help" => return Ok(Command::Help),
        "demo" => {
            // No root, identity, client registration or repository options apply.
            let mut options = demo::Options::default();
            for arg in rest {
                match arg.as_str() {
                    "--same-client" => options.same_client = true,
                    "--without-correction" => options.without_correction = true,
                    "--json" => options.json = true,
                    "--help" | "-h" => return Ok(Command::Help),
                    _ => return Err(format!("unexpected demo argument {arg:?}")),
                }
            }
            return Ok(Command::Demo(options));
        }
        "init" | "serve" | "sync" | "call" | "ui" => (first.clone(), rest),
        "credential" => match rest.split_first() {
            Some((sub, rest)) if matches!(sub.as_str(), "issue" | "revoke" | "list") => {
                (format!("credential-{sub}"), rest)
            }
            Some((sub, _)) if sub == "--help" || sub == "-h" => return Ok(Command::Help),
            Some((sub, _)) => return Err(format!("unknown credential command {sub:?}")),
            None => return Err("`credential` needs issue, revoke or list".to_string()),
        },
        "repo" => match rest.split_first() {
            Some((sub, rest)) if matches!(sub.as_str(), "add" | "remove" | "list") => {
                (format!("repo-{sub}"), rest)
            }
            Some((sub, _)) if sub == "--help" || sub == "-h" => return Ok(Command::Help),
            Some((sub, _)) => return Err(format!("unknown repo command {sub:?}")),
            None => return Err("`repo` needs add, remove or list".to_string()),
        },
        other => return Err(format!("unknown command {other:?}")),
    };
    let command = &command;

    let mut root: Option<PathBuf> = None;
    let mut who = Who::default();
    let mut repo: Option<String> = None;
    let mut fetch = true;
    let mut http: Option<String> = None;
    let mut allow_remote = false;
    let mut allowed_hosts: Vec<String> = Vec::new();
    let mut ui = false;
    let mut port: Option<u16> = None;
    let mut open = false;
    let mut expires: Option<String> = None;
    let mut name: Option<String> = None;
    let mut org: Option<String> = None;
    let mut init_repos: Vec<String> = Vec::new();
    let mut clients: Vec<String> = Vec::new();
    let mut no_clients = false;
    let mut refs: Vec<String> = Vec::new();
    let mut id: Option<String> = None;
    let mut positional: Vec<String> = Vec::new();
    let mut it = rest.iter();
    while let Some(arg) = it.next() {
        // `--name value` and `--name=value` are both accepted.
        let (flag, inline) = match arg.split_once('=') {
            Some((flag, value)) if flag.starts_with("--") => (flag, Some(value.to_string())),
            _ => (arg.as_str(), None),
        };
        let mut value = |name: &str| -> std::result::Result<String, String> {
            match &inline {
                Some(v) => Ok(v.clone()),
                None => it
                    .next()
                    .cloned()
                    .ok_or_else(|| format!("{name} needs a value")),
            }
        };
        let allowed = |flags: &[&str]| -> std::result::Result<(), String> {
            if flags.contains(&command.as_str()) {
                Ok(())
            } else {
                Err(format!("{flag} does not apply to `{command}`"))
            }
        };
        match flag {
            "--root" => root = Some(PathBuf::from(value("--root")?)),
            "--agent" => {
                allowed(&["serve", "call"])?;
                who.agent = Some(value("--agent")?);
            }
            "--as" => {
                allowed(&["serve", "call", "credential-issue", "ui"])?;
                who.as_ = Some(value("--as")?);
            }
            "--for" => {
                allowed(&["serve", "call", "credential-issue"])?;
                who.for_.push(value("--for")?);
            }
            "--repo" if command == "init" => init_repos.push(value("--repo")?),
            "--repo" => {
                allowed(&["sync"])?;
                repo = Some(value("--repo")?);
            }
            "--ref" => {
                allowed(&["repo-add"])?;
                refs.push(value("--ref")?);
            }
            "--id" => {
                allowed(&["repo-add"])?;
                id = Some(value("--id")?);
            }
            "--name" => {
                allowed(&["init"])?;
                name = Some(value("--name")?);
            }
            "--org" => {
                allowed(&["init"])?;
                org = Some(value("--org")?);
            }
            "--client" => {
                allowed(&["init"])?;
                let client = value("--client")?;
                if Client::parse(&client).is_none() {
                    let known: Vec<&str> = Client::ALL.iter().map(|c| c.name()).collect();
                    return Err(format!(
                        "unknown client {client:?}; the clients are {}",
                        known.join(", ")
                    ));
                }
                if !clients.contains(&client) {
                    clients.push(client);
                }
            }
            "--no-clients" => {
                allowed(&["init"])?;
                if inline.is_some() {
                    return Err("--no-clients takes no value".to_string());
                }
                no_clients = true;
            }
            "--http" => {
                allowed(&["serve"])?;
                http = Some(value("--http")?);
            }
            "--allow-remote" => {
                allowed(&["serve"])?;
                if inline.is_some() {
                    return Err("--allow-remote takes no value".to_string());
                }
                allow_remote = true;
            }
            "--allowed-host" => {
                allowed(&["serve"])?;
                allowed_hosts.push(value("--allowed-host")?);
            }
            "--ui" => {
                allowed(&["serve"])?;
                if inline.is_some() {
                    return Err("--ui takes no value".to_string());
                }
                ui = true;
            }
            "--port" => {
                allowed(&["ui"])?;
                let text = value("--port")?;
                port = Some(
                    text.parse::<u16>()
                        .map_err(|_| format!("--port takes a port number, not {text:?}"))?,
                );
            }
            "--open" => {
                allowed(&["ui"])?;
                if inline.is_some() {
                    return Err("--open takes no value".to_string());
                }
                open = true;
            }
            "--expires" => {
                allowed(&["credential-issue"])?;
                expires = Some(value("--expires")?);
            }
            "--no-fetch" => {
                allowed(&["sync"])?;
                if inline.is_some() {
                    return Err("--no-fetch takes no value".to_string());
                }
                fetch = false;
            }
            "--help" | "-h" => return Ok(Command::Help),
            // A JSON argument may start with anything but is never a flag we know; a
            // lone "--" ends the flags.
            "--" => positional.extend(it.by_ref().cloned()),
            _ if command == "call" && (!arg.starts_with("--") || !positional.is_empty()) => {
                positional.push(arg.clone());
            }
            _ if matches!(
                command.as_str(),
                "credential-revoke" | "repo-add" | "repo-remove"
            ) && !arg.starts_with('-')
                && positional.is_empty() =>
            {
                positional.push(arg.clone());
            }
            _ if arg.starts_with('-') => return Err(format!("unknown option {arg:?}")),
            _ => return Err(format!("unexpected argument {arg:?}")),
        }
    }
    let shown = command.replace('-', " ");
    let root = root.or(default_root).ok_or_else(|| {
        format!(
            "`{shown}` needs --root <dir>: no home directory was found, and {} is not set",
            root_init::ROOT_ENV
        )
    })?;
    if no_clients && !clients.is_empty() {
        return Err("give --client or --no-clients, not both".to_string());
    }
    if who.agent.is_some() && who.as_.is_some() {
        return Err("give --as or --agent, not both".to_string());
    }
    if !who.for_.is_empty() && who.as_.is_none() {
        return Err("--for needs --as".to_string());
    }
    if allow_remote && http.is_none() {
        return Err("--allow-remote needs --http".to_string());
    }
    if !allowed_hosts.is_empty() && http.is_none() {
        return Err("--allowed-host needs --http".to_string());
    }
    if ui && http.is_none() {
        return Err(
            "--ui needs --http; to serve the UI to yourself, run `exograph ui`".to_string(),
        );
    }
    match command.as_str() {
        "serve" => match http {
            Some(_) if who != Who::default() => Err(
                "--http takes no --as, --for or --agent: over HTTP each credential names the caller"
                    .to_string(),
            ),
            Some(addr) => Ok(Command::ServeHttp {
                root,
                addr,
                allow_remote,
                allowed_hosts,
                ui,
            }),
            None => Ok(Command::Serve { root, who }),
        },
        "ui" => Ok(Command::Ui {
            root,
            as_: who.as_,
            port,
            open,
        }),
        "sync" => Ok(Command::Sync { root, fetch, repo }),
        "init" => Ok(Command::Init {
            root,
            name,
            org,
            repos: init_repos,
            clients,
            no_clients,
        }),
        "credential-issue" => {
            if who.as_.is_none() {
                return Err("`credential issue` needs --as <identity>".to_string());
            }
            Ok(Command::CredentialIssue { root, who, expires })
        }
        "credential-revoke" => match positional.pop() {
            Some(id) => Ok(Command::CredentialRevoke { root, id }),
            None => Err("`credential revoke` needs the credential's id".to_string()),
        },
        "credential-list" => Ok(Command::CredentialList { root }),
        "repo-add" => match positional.pop() {
            Some(source) => Ok(Command::RepoAdd {
                root,
                source,
                refs,
                id,
            }),
            None => Err("`repo add` needs a clone URL or a path, such as `.`".to_string()),
        },
        "repo-remove" => match positional.pop() {
            Some(id) => Ok(Command::RepoRemove { root, id }),
            None => Err("`repo remove` needs the repository's id".to_string()),
        },
        "repo-list" => Ok(Command::RepoList { root }),
        _ => {
            let mut positional = positional.into_iter();
            let tool = positional
                .next()
                .ok_or_else(|| "`call` needs a tool name".to_string())?;
            let args = positional.next().unwrap_or_else(|| "{}".to_string());
            if let Some(extra) = positional.next() {
                return Err(format!("unexpected argument {extra:?}"));
            }
            Ok(Command::Call {
                root,
                who,
                tool,
                args,
            })
        }
    }
}

/// The JSON that `exograph sync` prints.
fn report_json(report: &SyncReport) -> Value {
    let repos: Vec<Value> = report
        .repos
        .iter()
        .map(|r| {
            let refs: Vec<Value> = r
                .refs
                .iter()
                .map(|f| {
                    json!({
                        "ref": f.ref_name,
                        "old_head": f.old_head.map(|o| o.to_hex()),
                        "new_head": f.new_head.to_hex(),
                        "moved": f.moved(),
                        "files": f.files,
                    })
                })
                .collect();
            json!({
                "repo": r.repo_id,
                "cloned": r.cloned,
                "fetched": r.fetched,
                "refs": refs,
                "missing_refs": r.missing_refs,
                "new_blobs": r.new_blobs,
                "removed_blobs": r.removed_blobs,
                "skipped": {
                    "binary": r.skipped_binary,
                    "oversize": r.skipped_oversize,
                    "not_utf8": r.skipped_not_utf8,
                },
                "error": r.error,
            })
        })
        .collect();
    let v = &report.vault;
    let mut out = json!({
        "ok": report.ok(),
        "repos": repos,
        "vault": { "notes": v.notes, "lines": v.lines, "defects": v.defects, "drifted": v.drifted,
                   "skipped": { "oversize": v.oversize, "unreadable": v.unreadable } },
    });
    if let Some(error) = &report.catalog_error {
        // The catalog, and with it the vault index, could not be written.
        out["catalog_error"] = json!(error);
    }
    out
}

/// A repository as `exograph repo` prints it.
fn repo_json(repo: &RepoConfig) -> Value {
    json!({"id": shown_id(repo), "url": shown_url(&repo.url), "refs": repo.refs})
}

/// A credential as `exograph credential` prints it. Never the token.
fn credential_json(c: &credential::Credential, state: &str) -> Value {
    json!({
        "id": c.id,
        "ref": c.log_ref(),
        "chain": c.chain.to_strings(),
        "state": state,
        "created": format_rfc3339(c.created),
        "expires": c.expires.map(format_rfc3339),
        "revoked": c.revoked.map(format_rfc3339),
        "parent": c.parent,
    })
}

/// Why a command failed: the command itself, or writing its output.
enum Failure {
    Command(Error),
    /// Standard output could not be written, most often because whatever read it has
    /// gone (a closed pipe). What the command did, it did.
    Output(std::io::Error),
}

impl From<Error> for Failure {
    fn from(e: Error) -> Failure {
        Failure::Command(e)
    }
}

/// Writes `text` to standard output: every print of the command line goes through here.
/// `print!` and `println!` panic when the write fails; this hands the error back.
fn print_out(text: &str) -> std::result::Result<(), Failure> {
    let mut out = std::io::stdout().lock();
    out.write_all(text.as_bytes())
        .and_then(|()| out.flush())
        .map_err(Failure::Output)
}

/// Writes `text` to standard error, if it can: every message of the command line goes
/// through here. `eprint!` and `eprintln!` panic when the write fails, as they do when
/// standard error is a pipe whose reader has gone (`exograph ... 2>&1 | head -c 1`). A
/// message that cannot be written is dropped; it changes neither what the command did
/// nor its exit status.
fn print_err(text: &str) {
    let _ = std::io::stderr().lock().write_all(text.as_bytes());
}

fn print_json(value: &Value) -> std::result::Result<(), Failure> {
    match serde_json::to_string_pretty(value) {
        Ok(text) => print_out(&format!("{text}\n")),
        Err(e) => {
            print_err(&format!("exograph: could not print the result: {e}\n"));
            Ok(())
        }
    }
}

/// Opens the root at `dir`. A directory without an `exograph.toml` is answered with
/// how to make one.
fn open_root(dir: PathBuf) -> Result<Root> {
    if !dir.join("exograph.toml").exists() {
        return Err(Error::config(format!(
            "{} has no exograph.toml: run `exograph init` to make a root there, or give --root <dir>",
            dir.display()
        )));
    }
    Root::open(dir)
}

/// The person a new root is made for: `--name`, else a name made from the login name.
fn new_person(name: Option<String>) -> Result<String> {
    match name {
        Some(name) if exograph::store::config::is_agent_name(&name) => Ok(name),
        Some(name) => Err(Error::invalid(
            "name",
            format!(
                "{name:?} is not a name: a lowercase letter or digit, then letters, digits or '-'"
            ),
        )),
        None => root_init::login_name()
            .as_deref()
            .and_then(root_init::name_from_login)
            .ok_or_else(|| {
                Error::invalid(
                    "name",
                    "no name could be made from your login name; give --name <name>",
                )
            }),
    }
}

/// The person an existing root is used as: `--name`, else its one person, else the
/// person named after the login name.
/// `flag` is how the command names a person, for the error that asks for one.
fn existing_person(root: &Root, name: Option<String>, flag: &str) -> Result<String> {
    let people = &root.config.people;
    if let Some(name) = name {
        return if people.contains_key(&name) {
            Ok(name)
        } else {
            Err(Error::invalid(
                "name",
                format!("{} has no [people.{name}]", root.config_path().display()),
            ))
        };
    }
    if people.len() == 1 {
        return Ok(people.keys().next().cloned().unwrap_or_default());
    }
    if let Some(login) = root_init::login_name()
        .as_deref()
        .and_then(root_init::name_from_login)
        .filter(|n| people.contains_key(n))
    {
        return Ok(login);
    }
    let names: Vec<&str> = people.keys().map(String::as_str).collect();
    Err(Error::invalid(
        "name",
        format!(
            "say which person you are with {flag}: {} names {}",
            root.config_path().display(),
            if names.is_empty() {
                "no person".to_string()
            } else {
                names.join(", ")
            }
        ),
    ))
}

/// `exograph init`. Prints what it did; fails when a client named with `--client`
/// could not be registered.
fn init(
    root_dir: PathBuf,
    name: Option<String>,
    org: Option<String>,
    repos: Vec<String>,
    clients: Vec<String>,
    no_clients: bool,
) -> std::result::Result<ExitCode, Failure> {
    let made = !root_dir.join("exograph.toml").exists();
    let mut person = None;
    if made {
        let name = new_person(name.clone())?;
        let cwd = std::env::current_dir().map_err(|e| Error::io("current directory", e))?;
        let repos = repos
            .iter()
            .map(|r| root_init::repo_url(r, &cwd))
            .collect::<Result<Vec<_>>>()?;
        let text = NewRoot {
            organisation: org.unwrap_or_else(|| name.clone()),
            person: name.clone(),
            agents: Client::ALL.iter().map(|c| c.name().to_string()).collect(),
            repos,
        }
        .config_text()
        .map_err(|e| Error::invalid("name", format!("{e}; give another --name")))?;
        root_init::write_config(&root_dir, &text)?;
        person = Some(name);
    } else if org.is_some() || !repos.is_empty() {
        return Err(Error::refused(format!(
            "{} exists already, and --org and --repo only shape a new root: edit the file instead",
            root_dir.join("exograph.toml").display()
        ))
        .into());
    }
    let root = open_root(root_dir)?;
    let person = match person {
        Some(p) => p,
        None => existing_person(&root, name, "--name")?,
    };

    let mut out = if made {
        format!(
            "Made a root at {}, with you as person:{person}.
",
            root.dir().display()
        )
    } else {
        format!(
            "Using the root at {} as person:{person}; its exograph.toml is unchanged.
",
            root.dir().display()
        )
    };
    let named = !clients.is_empty();
    let selected: Vec<Client> = if no_clients {
        Vec::new()
    } else if named {
        clients.iter().filter_map(|c| Client::parse(c)).collect()
    } else {
        Client::ALL.to_vec()
    };
    let env = clients::Env::from_process();
    let current = std::env::current_exe().map_err(|e| Error::io("find this program", e))?;
    let exe = clients::stable_exe(&current, env.as_ref().and_then(|e| e.path.as_deref()));
    let mut failed = false;
    let mut registered = 0;
    if !selected.is_empty() {
        out.push_str("\nClients:\n");
    }
    for client in selected {
        let agent = client.name();
        let launch = Launch::serve(&exe, root.dir(), agent, &person);
        let outcome = match env.as_ref().filter(|env| clients::installed(client, env)) {
            None => Outcome::NotFound,
            Some(env) => match caller_from_flags(
                &root.config,
                &format!("agent:{agent}"),
                Some(&format!("person:{person}")),
            ) {
                Err(e) => Outcome::Failed(format!(
                    "exograph.toml does not let agent:{agent} act for person:{person} ({e}); add\n      [agents.{agent}]\n      owner = \"person:{person}\""
                )),
                Ok(_) => clients::register(client, &launch, env),
            },
        };
        let label = client.label();
        let line = match &outcome {
            Outcome::Registered(at) => {
                registered += 1;
                format!("registered ({at})")
            }
            Outcome::AlreadyThere(at) => {
                registered += 1;
                format!("already has a server named exograph, left as it is ({at})")
            }
            Outcome::NotFound if named => {
                failed = true;
                "not found on this machine".to_string()
            }
            Outcome::NotFound => "not installed".to_string(),
            Outcome::Failed(why) => {
                failed = true;
                format!(
                    "not registered: {why}\n      To add it by hand, have it run: {}",
                    launch.shell_line()
                )
            }
        };
        out.push_str(&format!("  {label:<15} {line}\n"));
    }
    if registered > 0 {
        out.push_str("\nRestart a client to load the server, then ask it to remember something.\n");
    } else {
        let agents: Vec<&str> = Client::ALL.iter().map(|c| c.name()).collect();
        out.push_str(&format!(
            "\nNo client was registered. A client connects by running this, with its own agent\n({}) after --as:\n  {}\n",
            agents.join(", "),
            Launch::serve(&exe, root.dir(), Client::ClaudeCode.name(), &person).shell_line()
        ));
    }
    let repos = root.config.repos.len();
    if made && repos > 0 {
        out.push_str(&format!(
            "A running server clones and indexes the {repos} repositor{} in the background; `exograph sync` does it now.\n",
            if repos == 1 { "y" } else { "ies" }
        ));
    }
    print_out(&out)?;
    Ok(if failed {
        ExitCode::FAILURE
    } else {
        ExitCode::SUCCESS
    })
}

fn run(command: Command) -> std::result::Result<ExitCode, Failure> {
    match command {
        Command::Demo(options) => demo::run(options),
        Command::Init {
            root,
            name,
            org,
            repos,
            clients,
            no_clients,
        } => init(root, name, org, repos, clients, no_clients),
        Command::Version => {
            print_out(&format!("exograph {}\n", env!("CARGO_PKG_VERSION")))?;
            Ok(ExitCode::SUCCESS)
        }
        Command::Help => {
            print_out(USAGE)?;
            Ok(ExitCode::SUCCESS)
        }
        Command::Serve { root, who } => {
            let root = open_root(root)?;
            let caller = who.caller(&root)?;
            mcp::serve(root, caller)?;
            Ok(ExitCode::SUCCESS)
        }
        Command::ServeHttp {
            root,
            addr,
            allow_remote,
            allowed_hosts,
            ui,
        } => {
            let root = open_root(root)?;
            mcp::serve_http(root, &addr, allow_remote, &allowed_hosts, ui)?;
            Ok(ExitCode::SUCCESS)
        }
        Command::Ui {
            root,
            as_,
            port,
            open,
        } => {
            let root = open_root(root)?;
            let as_ = match as_ {
                Some(as_) => as_,
                None => format!(
                    "person:{}",
                    existing_person(&root, None, "--as person:<name>")?
                ),
            };
            let caller = caller_from_flags(&root.config, &as_, None)
                .map_err(|e| Error::refused(format!("cannot start as {as_}: {e}")))?;
            mcp::serve_ui(root, caller, &mcp::UiOptions { port, open })?;
            Ok(ExitCode::SUCCESS)
        }
        Command::CredentialIssue { root, who, expires } => {
            let root = open_root(root)?;
            let now = now_unix();
            let expires = expires
                .map(|text| {
                    credential::parse_duration(&text).and_then(|secs| {
                        now.checked_add(secs).ok_or_else(|| {
                            Error::invalid("expires", format!("{text:?} is too far away"))
                        })
                    })
                })
                .transpose()?;
            let caller = who
                .caller(&root)?
                .ok_or_else(|| Error::invalid("as", "--as names no caller"))?;
            let issued = credential::issue(&root, caller.chain, expires, now)?;
            let mut out = credential_json(&issued.credential, "live");
            out["token"] = json!(issued.token);
            print_json(&out)?;
            print_err("exograph: the token is shown once; the root keeps only its SHA-256\n");
            Ok(ExitCode::SUCCESS)
        }
        Command::CredentialRevoke { root, id } => {
            let root = open_root(root)?;
            let revoked = credential::revoke(&root, &id, now_unix())?;
            print_json(&credential_json(&revoked, "revoked"))?;
            Ok(ExitCode::SUCCESS)
        }
        Command::CredentialList { root } => {
            let root = open_root(root)?;
            let listing = credential::list_all(root.dir())?;
            for skipped in &listing.unreadable {
                print_err(&format!("exograph: skipped: {skipped}\n"));
            }
            let all = listing.credentials;
            let now = now_unix();
            let listed: Vec<Value> = all
                .iter()
                .map(|c| credential_json(c, credential::state(&all, c, now)))
                .collect();
            print_json(&json!(listed))?;
            Ok(ExitCode::SUCCESS)
        }
        Command::Sync { root, fetch, repo } => {
            let root = open_root(root)?;
            let lease = Lease::try_acquire(&root)?.ok_or_else(|| {
                Error::refused(format!(
                    "another exograph process is indexing this root (it holds \
                     index/lease.lock), so nothing was synced here. If that is a running \
                     server, there is no need to: it takes up a change of exograph.toml within \
                     seconds, or after the sync it is in, and asks the remotes every {} \
                     seconds, and the `status` tool says how far each repository is (one of \
                     release 0.1.0 must be restarted to see the file). If it is another \
                     `exograph sync`, run this again when that has ended",
                    root.config.poll_seconds
                ))
            })?;
            let report = sync_all(&root, &lease, &SyncOptions { fetch, repo })?;
            print_json(&report_json(&report))?;
            Ok(if report.ok() {
                ExitCode::SUCCESS
            } else {
                ExitCode::FAILURE
            })
        }
        Command::RepoAdd {
            root,
            source,
            refs,
            id,
        } => {
            let root = open_root(root)?;
            let cwd =
                std::env::current_dir().map_err(|e| Error::io("find the current directory", e))?;
            let added = add_repo(&root, &source, &refs, id.as_deref(), &cwd)?;
            for note in &added.notes {
                print_err(&format!("exograph: {note}\n"));
            }
            print_json(&repo_json(&added.repo))?;
            print_err(
                "exograph: added to exograph.toml. Running servers take it up within seconds, \
                 or after the sync they are in (one of release 0.1.0 must be restarted first), \
                 and their `status` tool says how far it is. With none running, run `exograph \
                 sync`\n",
            );
            Ok(ExitCode::SUCCESS)
        }
        Command::RepoRemove { root, id } => {
            let root = open_root(root)?;
            print_json(&repo_json(&remove_repo(&root, &id)?))?;
            Ok(ExitCode::SUCCESS)
        }
        Command::RepoList { root } => {
            let root = open_root(root)?;
            let repos: Vec<Value> = root.config.repos.iter().map(repo_json).collect();
            print_json(&json!({ "repos": repos }))?;
            Ok(ExitCode::SUCCESS)
        }
        Command::Call {
            root,
            who,
            tool,
            args,
        } => {
            let args: Value = serde_json::from_str(&args)
                .map_err(|e| Error::invalid("arguments", format!("not valid JSON: {e}")))?;
            let root = open_root(root)?;
            let caller = who.caller(&root)?;
            let mut ctx = mcp::Ctx::open_as(root, caller, false)?;
            let result = mcp::call_tool(&mut ctx, &tool, &args)
                .map_err(|e| mcp::without_root_paths(&ctx.root, e))?;
            print_json(&result)?;
            Ok(ExitCode::SUCCESS)
        }
    }
}

/// The arguments as text. `std::env::args` panics on an argument that is not valid
/// UTF-8 (`--expires $'1\xff'`); such an argument is a usage error instead.
fn utf8_args(
    args: impl Iterator<Item = std::ffi::OsString>,
) -> std::result::Result<Vec<String>, String> {
    args.map(|arg| {
        arg.into_string()
            .map_err(|arg| format!("{:?} is not valid UTF-8", arg.to_string_lossy()))
    })
    .collect()
}

fn main() -> ExitCode {
    mcp::install_panic_hook();
    let command = match utf8_args(std::env::args_os().skip(1))
        .and_then(|args| parse_args(&args, root_init::default_root()))
    {
        Ok(command) => command,
        Err(message) => {
            print_err(&format!("exograph: {message}\n\n{USAGE}"));
            return ExitCode::from(2);
        }
    };
    let is_call = matches!(command, Command::Call { .. });
    match run(command) {
        Ok(code) => code,
        Err(Failure::Command(e)) => {
            if is_call {
                // A failed tool call prints the same body an MCP client would get. When
                // that fails too, the message below still says what went wrong.
                let _ = print_json(&e.to_json());
            }
            print_err(&format!("exograph: {e}\n"));
            ExitCode::FAILURE
        }
        Err(Failure::Output(e)) => {
            print_err(&format!("exograph: could not write the output: {e}\n"));
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse(args: &[&str]) -> std::result::Result<Command, String> {
        parse_with(args, None)
    }

    fn parse_with(
        args: &[&str],
        default_root: Option<&str>,
    ) -> std::result::Result<Command, String> {
        parse_args(
            &args.iter().map(|s| s.to_string()).collect::<Vec<_>>(),
            default_root.map(PathBuf::from),
        )
    }

    #[test]
    fn without_root_a_command_uses_the_default_root() {
        assert_eq!(
            parse_with(&["sync"], Some("/home/a/exograph")),
            Ok(Command::Sync {
                root: "/home/a/exograph".into(),
                fetch: true,
                repo: None
            })
        );
        assert_eq!(
            parse_with(&["sync", "--root", "/r"], Some("/home/a/exograph")),
            Ok(Command::Sync {
                root: "/r".into(),
                fetch: true,
                repo: None
            })
        );
        let no_home = parse(&["credential", "list"]).unwrap_err();
        assert!(no_home.contains("--root") && no_home.contains("EXOGRAPH_ROOT"));
    }

    #[test]
    fn init() {
        assert_eq!(
            parse_with(&["init"], Some("/d")),
            Ok(Command::Init {
                root: "/d".into(),
                name: None,
                org: None,
                repos: vec![],
                clients: vec![],
                no_clients: false,
            })
        );
        assert_eq!(
            parse(&[
                "init",
                "--root",
                "/r",
                "--name",
                "alice",
                "--org=acme",
                "--repo",
                ".",
                "--repo",
                "git@github.com:a/b.git",
                "--client",
                "cursor",
                "--client",
                "claude-code",
                "--client",
                "cursor",
            ]),
            Ok(Command::Init {
                root: "/r".into(),
                name: Some("alice".into()),
                org: Some("acme".into()),
                repos: vec![".".into(), "git@github.com:a/b.git".into()],
                clients: vec!["cursor".into(), "claude-code".into()],
                no_clients: false,
            })
        );
        assert_eq!(
            parse(&["init", "--root", "/r", "--no-clients"]),
            Ok(Command::Init {
                root: "/r".into(),
                name: None,
                org: None,
                repos: vec![],
                clients: vec![],
                no_clients: true,
            })
        );
        assert!(
            parse(&["init", "--root", "/r", "--client", "vim"])
                .unwrap_err()
                .contains("claude-code, claude-desktop, cursor, codex")
        );
        assert!(parse(&["init", "--root", "/r", "--client", "cursor", "--no-clients"]).is_err());
        assert!(parse(&["init", "--root", "/r", "--no-clients=yes"]).is_err());
        assert!(parse(&["init", "--root", "/r", "--as", "person:a"]).is_err());
        assert!(parse(&["init", "--root", "/r", "extra"]).is_err());
        for flag in ["--name", "--org", "--client"] {
            assert!(
                parse(&["sync", "--root", "/r", flag, "x"]).is_err(),
                "{flag}"
            );
        }
        assert!(parse(&["sync", "--root", "/r", "--no-clients"]).is_err());
    }

    #[test]
    fn version_and_help() {
        assert_eq!(parse(&["--version"]), Ok(Command::Version));
        assert_eq!(parse(&["-V"]), Ok(Command::Version));
        assert_eq!(parse(&["--help"]), Ok(Command::Help));
        assert_eq!(parse(&["sync", "--help"]), Ok(Command::Help));
        assert!(parse(&[]).is_err());
        assert!(parse(&["index"]).unwrap_err().contains("unknown command"));
    }

    #[test]
    fn serve() {
        assert_eq!(
            parse(&["serve", "--root", "/r", "--agent", "claude-code"]),
            Ok(Command::Serve {
                root: "/r".into(),
                who: Who::agent("claude-code")
            })
        );
        assert_eq!(
            parse(&["serve", "--root=/r"]),
            Ok(Command::Serve {
                root: "/r".into(),
                who: Who::default()
            })
        );
        assert!(parse(&["serve"]).unwrap_err().contains("--root"));
        assert!(
            parse(&["serve", "--root"])
                .unwrap_err()
                .contains("needs a value")
        );
        assert!(parse(&["serve", "--root", "/r", "--no-fetch"]).is_err());
        assert!(parse(&["serve", "--root", "/r", "extra"]).is_err());
        assert!(parse(&["serve", "--root", "/r", "--verbose"]).is_err());
    }

    #[test]
    fn serve_as_an_identity_for_another() {
        assert_eq!(
            parse(&[
                "serve",
                "--root",
                "/r",
                "--as",
                "agent:alice-assistant",
                "--for=person:alice"
            ]),
            Ok(Command::Serve {
                root: "/r".into(),
                who: Who {
                    agent: None,
                    as_: Some("agent:alice-assistant".into()),
                    for_: vec!["person:alice".into()],
                }
            })
        );
        assert!(
            parse(&["serve", "--root", "/r", "--as", "person:a", "--agent", "x"])
                .unwrap_err()
                .contains("not both")
        );
        assert!(
            parse(&["serve", "--root", "/r", "--for", "person:a"])
                .unwrap_err()
                .contains("needs --as")
        );
        assert!(parse(&["sync", "--root", "/r", "--as", "person:a"]).is_err());
    }

    /// `--as` refuses to start a server for a chain that may not act, and `--agent` is
    /// checked the same way, as `--as agent:<name>`.
    #[test]
    fn the_caller_of_the_flags_is_checked_against_the_config() {
        let tmp = tempfile::tempdir().unwrap();
        let v2 = tmp.path().join("v2");
        std::fs::create_dir_all(&v2).unwrap();
        std::fs::write(
            v2.join("exograph.toml"),
            "schema = 2\norganisation = \"larkspur\"\n[people.alice]\nteams = [\"platform\"]\n[people.bob]\n[agents.juno]\nowner = \"team:platform\"\nteams = [\"platform\"]\n[agents.review-bot]\nowner = \"team:platform\"\n",
        )
        .unwrap();
        let root = Root::open(&v2).unwrap();
        let who = |as_: &str, for_: Option<&str>| Who {
            agent: None,
            as_: Some(as_.into()),
            for_: for_.into_iter().map(str::to_string).collect(),
        };
        let caller = who("agent:juno", Some("person:alice"))
            .caller(&root)
            .unwrap()
            .unwrap();
        assert_eq!(caller.chain.to_string(), "person:alice > agent:juno");
        let err = who("agent:juno", Some("person:bob"))
            .caller(&root)
            .unwrap_err();
        assert_eq!(err.code(), "refused");
        assert!(
            err.to_string().contains("cannot start as agent:juno"),
            "{err}"
        );
        assert!(who("juno", None).caller(&root).is_err());
        // A longer chain: --for once per earlier identity, in order, or one chain.
        let three = "person:alice > agent:juno > agent:review-bot";
        let repeated = Who {
            agent: None,
            as_: Some("agent:review-bot".into()),
            for_: vec!["person:alice".into(), "agent:juno".into()],
        };
        assert_eq!(
            repeated.caller(&root).unwrap().unwrap().chain.to_string(),
            three
        );
        let whole = who("agent:review-bot", Some("person:alice > agent:juno"));
        assert_eq!(
            whole.caller(&root).unwrap().unwrap().chain.to_string(),
            three
        );
        // No flag at all: a session without a caller, which is not an error.
        assert!(Who::default().caller(&root).unwrap().is_none());
        assert!(Who::agent("ghost").caller(&root).is_err());
        assert!(Who::agent("Not A Name").caller(&root).is_err());
        assert_eq!(
            Who::agent("juno")
                .caller(&root)
                .unwrap()
                .unwrap()
                .chain
                .to_string(),
            "agent:juno"
        );
    }

    #[test]
    fn the_web_ui() {
        assert_eq!(
            parse(&["serve", "--root", "/r", "--http", "127.0.0.1:8080", "--ui"]),
            Ok(Command::ServeHttp {
                root: "/r".into(),
                addr: "127.0.0.1:8080".into(),
                allow_remote: false,
                allowed_hosts: vec![],
                ui: true,
            })
        );
        assert!(
            parse(&["serve", "--root", "/r", "--ui"])
                .unwrap_err()
                .contains("needs --http")
        );
        assert!(parse(&["serve", "--root", "/r", "--http", "127.0.0.1:1", "--ui=yes"]).is_err());
        assert_eq!(
            parse(&["ui", "--root", "/r"]),
            Ok(Command::Ui {
                root: "/r".into(),
                as_: None,
                port: None,
                open: false,
            })
        );
        assert_eq!(
            parse(&[
                "ui",
                "--root=/r",
                "--as",
                "person:alice",
                "--port=0",
                "--open"
            ]),
            Ok(Command::Ui {
                root: "/r".into(),
                as_: Some("person:alice".into()),
                port: Some(0),
                open: true,
            })
        );
        assert_eq!(
            parse_with(&["ui"], Some("/srv/exograph")),
            Ok(Command::Ui {
                root: "/srv/exograph".into(),
                as_: None,
                port: None,
                open: false,
            })
        );
        for bad in [
            &["ui", "--root", "/r", "--port", "http"][..],
            &["ui", "--root", "/r", "--port", "70000"],
            &["ui", "--root", "/r", "--open=1"],
            &["ui", "--root", "/r", "--agent", "juno"],
            &[
                "ui",
                "--root",
                "/r",
                "--as",
                "agent:juno",
                "--for",
                "person:alice",
            ],
            &["ui", "--root", "/r", "--http", "127.0.0.1:1"],
            &["ui", "--root", "/r", "--allow-remote"],
            &["ui", "--root", "/r", "extra"],
            &["serve", "--root", "/r", "--port", "1"],
            &["serve", "--root", "/r", "--open"],
            &["call", "--root", "/r", "--ui", "status"],
        ] {
            assert!(parse(bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn serve_over_http() {
        assert_eq!(
            parse(&["serve", "--root", "/r", "--http", "127.0.0.1:8080"]),
            Ok(Command::ServeHttp {
                root: "/r".into(),
                addr: "127.0.0.1:8080".into(),
                allow_remote: false,
                allowed_hosts: vec![],
                ui: false,
            })
        );
        assert_eq!(
            parse(&["serve", "--root=/r", "--http=0.0.0.0:80", "--allow-remote"]),
            Ok(Command::ServeHttp {
                root: "/r".into(),
                addr: "0.0.0.0:80".into(),
                allow_remote: true,
                allowed_hosts: vec![],
                ui: false,
            })
        );
        // --allowed-host is repeatable, in both forms, and needs --http.
        assert_eq!(
            parse(&[
                "serve",
                "--root=/r",
                "--http=0.0.0.0:80",
                "--allow-remote",
                "--allowed-host",
                "memory.example.org",
                "--allowed-host=memory.example.org:8443",
            ]),
            Ok(Command::ServeHttp {
                root: "/r".into(),
                addr: "0.0.0.0:80".into(),
                allow_remote: true,
                allowed_hosts: vec![
                    "memory.example.org".into(),
                    "memory.example.org:8443".into()
                ],
                ui: false,
            })
        );
        assert!(
            parse(&["serve", "--root", "/r", "--allowed-host", "a.example"])
                .unwrap_err()
                .contains("needs --http")
        );
        assert!(
            parse(&[
                "call",
                "--root",
                "/r",
                "--allowed-host",
                "a.example",
                "status"
            ])
            .is_err()
        );
        assert!(
            parse(&["serve", "--root", "/r", "--allow-remote"])
                .unwrap_err()
                .contains("needs --http")
        );
        // Over HTTP the credential names the caller, never a flag.
        for who in [["--as", "person:a"], ["--agent", "a"]] {
            let mut args = vec!["serve", "--root", "/r", "--http", "127.0.0.1:1"];
            args.extend(who);
            assert!(parse(&args).unwrap_err().contains("credential"), "{args:?}");
        }
        assert!(parse(&["call", "--root", "/r", "--http", "x", "status"]).is_err());
    }

    #[test]
    fn credential_commands() {
        assert_eq!(
            parse(&[
                "credential",
                "issue",
                "--root",
                "/r",
                "--as",
                "agent:juno",
                "--for",
                "person:alice",
                "--expires",
                "12h"
            ]),
            Ok(Command::CredentialIssue {
                root: "/r".into(),
                who: Who {
                    agent: None,
                    as_: Some("agent:juno".into()),
                    for_: vec!["person:alice".into()],
                },
                expires: Some("12h".into())
            })
        );
        assert!(
            parse(&["credential", "issue", "--root", "/r"])
                .unwrap_err()
                .contains("--as")
        );
        assert_eq!(
            parse(&["credential", "revoke", "--root", "/r", "0123456789ab"]),
            Ok(Command::CredentialRevoke {
                root: "/r".into(),
                id: "0123456789ab".into()
            })
        );
        assert!(parse(&["credential", "revoke", "--root", "/r"]).is_err());
        assert!(parse(&["credential", "revoke", "--root", "/r", "a", "b"]).is_err());
        assert_eq!(
            parse(&["credential", "list", "--root", "/r"]),
            Ok(Command::CredentialList { root: "/r".into() })
        );
        assert!(parse(&["credential", "list", "--root", "/r", "--expires", "1h"]).is_err());
        assert!(parse(&["credential"]).is_err());
        assert!(parse(&["credential", "mint"]).is_err());
    }

    #[test]
    fn sync() {
        assert_eq!(
            parse(&["sync", "--root", "/r"]),
            Ok(Command::Sync {
                root: "/r".into(),
                fetch: true,
                repo: None
            })
        );
        assert_eq!(
            parse(&[
                "sync",
                "--no-fetch",
                "--repo",
                "github.com/acme/payments",
                "--root",
                "/r"
            ]),
            Ok(Command::Sync {
                root: "/r".into(),
                fetch: false,
                repo: Some("github.com/acme/payments".into())
            })
        );
        assert!(parse(&["sync", "--root", "/r", "--agent", "x"]).is_err());
        assert!(parse(&["sync", "--root", "/r", "--no-fetch=1"]).is_err());
    }

    #[test]
    fn repo() {
        assert_eq!(
            parse(&[
                "repo",
                "add",
                ".",
                "--ref",
                "HEAD",
                "--ref=dev",
                "--id",
                "a/b",
                "--root",
                "/r"
            ]),
            Ok(Command::RepoAdd {
                root: "/r".into(),
                source: ".".into(),
                refs: vec!["HEAD".into(), "dev".into()],
                id: Some("a/b".into()),
            })
        );
        assert_eq!(
            parse_with(&["repo", "remove", "a/b"], Some("/d")),
            Ok(Command::RepoRemove {
                root: "/d".into(),
                id: "a/b".into()
            })
        );
        assert_eq!(
            parse_with(&["repo", "list"], Some("/d")),
            Ok(Command::RepoList { root: "/d".into() })
        );
        for bad in [
            &["repo"][..],
            &["repo", "rename"],
            &["repo", "add", "--root", "/r"],
            &["repo", "add", "a", "b", "--root", "/r"],
            &["repo", "remove", "--root", "/r"],
            &["repo", "remove", "a", "--ref", "x", "--root", "/r"],
            &["repo", "list", "a", "--root", "/r"],
            &["sync", "--ref", "x", "--root", "/r"],
        ] {
            assert!(parse(bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn call() {
        assert_eq!(
            parse(&["call", "--root", "/r", "status"]),
            Ok(Command::Call {
                root: "/r".into(),
                who: Who::default(),
                tool: "status".into(),
                args: "{}".into()
            })
        );
        assert_eq!(
            parse(&[
                "call",
                "--root",
                "/r",
                "--agent",
                "a",
                "search",
                "{\"query\": \"x=1\"}"
            ]),
            Ok(Command::Call {
                root: "/r".into(),
                who: Who::agent("a"),
                tool: "search".into(),
                args: "{\"query\": \"x=1\"}".into()
            })
        );
        // Flags may follow the tool name, and "--" ends them.
        assert_eq!(
            parse(&["call", "status", "--root", "/r", "--", "{}"]),
            Ok(Command::Call {
                root: "/r".into(),
                who: Who::default(),
                tool: "status".into(),
                args: "{}".into()
            })
        );
        assert!(
            parse(&["call", "--root", "/r"])
                .unwrap_err()
                .contains("tool name")
        );
        assert!(parse(&["call", "--root", "/r", "a", "{}", "c"]).is_err());
        assert!(parse(&["call", "--root", "/r", "--repo", "x", "status"]).is_err());
    }

    #[test]
    fn the_sync_report_is_plain_json() {
        let report = SyncReport {
            repos: vec![exograph::store::RepoSync {
                repo_id: "example.test/a/b".into(),
                error: Some("git: clone failed".into()),
                ..Default::default()
            }],
            vault: exograph::vault::VaultStats {
                notes: 3,
                ..Default::default()
            },
            catalog_error: None,
        };
        let j = report_json(&report);
        assert_eq!(j["ok"], false);
        assert_eq!(j["repos"][0]["repo"], "example.test/a/b");
        assert_eq!(j["repos"][0]["error"], "git: clone failed");
        assert_eq!(j["repos"][0]["skipped"]["binary"], 0);
        assert_eq!(j["vault"]["notes"], 3);
        assert_eq!(j["vault"]["drifted"], 0);
    }

    #[cfg(unix)]
    #[test]
    fn an_argument_that_is_not_utf8_is_a_usage_error() {
        use std::ffi::OsString;
        use std::os::unix::ffi::OsStringExt;
        let args = |list: Vec<Vec<u8>>| list.into_iter().map(OsString::from_vec);
        assert_eq!(
            utf8_args(args(vec![b"--expires".to_vec(), "30\u{65e5}".into()])),
            Ok(vec!["--expires".to_string(), "30\u{65e5}".to_string()])
        );
        let message =
            utf8_args(args(vec![b"--expires".to_vec(), b"1\xff".to_vec()])).expect_err("not UTF-8");
        assert!(message.contains("is not valid UTF-8"), "{message}");
    }
}
