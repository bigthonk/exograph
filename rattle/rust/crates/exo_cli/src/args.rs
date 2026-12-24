//! The command line: the usage text and the parser. A port of `parse_args` in the
//! reference's `src/main.rs`; every message is the reference's.

use std::ffi::OsString;
use std::path::PathBuf;

use crate::clients::Client;

/// What `exograph --help` prints, and what follows a usage error.
pub const USAGE: &str = "\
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
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Who {
    /// `--agent <name>`: `--as agent:<name>` (contract 7.4, row 30).
    pub agent: Option<String>,
    /// `--as <identity>`.
    pub as_: Option<String>,
    /// `--for <identity>`, once per identity before `--as`, in chain order. A value may
    /// also be a whole chain, `a > b`.
    pub for_: Vec<String>,
}

impl Who {
    /// True when no flag named a caller.
    pub fn is_empty(&self) -> bool {
        self.agent.is_none() && self.as_.is_none() && self.for_.is_empty()
    }
}

/// A parsed command line.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Command {
    Demo {
        same_client: bool,
        without_correction: bool,
        json: bool,
    },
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
        ui: bool,
    },
    Ui {
        root: PathBuf,
        as_: Option<String>,
        port: Option<u16>,
        open: bool,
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
    RepoAdd {
        root: PathBuf,
        /// A clone URL, or the path of a local repository.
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

/// The value of a flag: what follows `=`, else the next argument.
fn value_of(
    name: &str,
    inline: &Option<String>,
    args: &[String],
    at: &mut usize,
) -> Result<String, String> {
    match inline {
        Some(value) => Ok(value.clone()),
        None => match args.get(*at) {
            Some(next) => {
                *at = at.saturating_add(1);
                Ok(next.clone())
            }
            None => Err(format!("{name} needs a value")),
        },
    }
}

/// `Ok` when `command` is one of `commands`; else the flag does not apply.
fn allowed(flag: &str, command: &str, commands: &[&str]) -> Result<(), String> {
    for one in commands {
        if *one == command {
            return Ok(());
        }
    }
    Err(format!("{flag} does not apply to `{command}`"))
}

/// A flag that is only a switch was written `--flag=value`.
fn no_value(flag: &str, inline: &Option<String>) -> Result<(), String> {
    match inline {
        Some(_) => Err(format!("{flag} takes no value")),
        None => Ok(()),
    }
}

fn client_names() -> String {
    let mut names = String::new();
    for (i, client) in Client::ALL.iter().enumerate() {
        if i > 0 {
            names.push_str(", ");
        }
        names.push_str(client.name());
    }
    names
}

/// Parses the arguments after the program name. A command without `--root` gets
/// `default_root`. The error is a message for the user.
pub fn parse_args(args: &[String], default_root: Option<PathBuf>) -> Result<Command, String> {
    let first = match args.first() {
        Some(first) => first.as_str(),
        None => return Err("no command given".to_string()),
    };
    // `credential issue` is parsed as the command `credential-issue`, and `repo add` as
    // `repo-add`.
    let mut start = 1usize;
    let command: String = match first {
        "--version" | "-V" => return Ok(Command::Version),
        "--help" | "-h" | "help" => return Ok(Command::Help),
        "demo" => {
            // A demo never uses the caller's root, credentials or client settings.
            let mut same_client = false;
            let mut without_correction = false;
            let mut json = false;
            for arg in args.iter().skip(1) {
                match arg.as_str() {
                    "--same-client" => same_client = true,
                    "--without-correction" => without_correction = true,
                    "--json" => json = true,
                    "--help" | "-h" => return Ok(Command::Help),
                    _ => return Err(format!("unexpected demo argument {arg:?}")),
                }
            }
            return Ok(Command::Demo {
                same_client,
                without_correction,
                json,
            });
        }
        "init" | "serve" | "sync" | "call" | "ui" => first.to_string(),
        "credential" => match args.get(1) {
            Some(sub) => match sub.as_str() {
                "issue" | "revoke" | "list" => {
                    start = 2;
                    format!("credential-{sub}")
                }
                "--help" | "-h" => return Ok(Command::Help),
                _ => return Err(format!("unknown credential command {sub:?}")),
            },
            None => return Err("`credential` needs issue, revoke or list".to_string()),
        },
        "repo" => match args.get(1) {
            Some(sub) => match sub.as_str() {
                "add" | "remove" | "list" => {
                    start = 2;
                    format!("repo-{sub}")
                }
                "--help" | "-h" => return Ok(Command::Help),
                _ => return Err(format!("unknown repo command {sub:?}")),
            },
            None => return Err("`repo` needs add, remove or list".to_string()),
        },
        other => return Err(format!("unknown command {other:?}")),
    };
    let command = command.as_str();

    let mut root: Option<PathBuf> = None;
    let mut who = Who::default();
    let mut repo: Option<String> = None;
    let mut fetch = true;
    let mut http: Option<String> = None;
    let mut allow_remote = false;
    let mut ui = false;
    let mut open = false;
    let mut port = None;
    let mut allowed_hosts: Vec<String> = Vec::new();
    let mut expires: Option<String> = None;
    let mut name: Option<String> = None;
    let mut org: Option<String> = None;
    let mut init_repos: Vec<String> = Vec::new();
    let mut clients: Vec<String> = Vec::new();
    let mut no_clients = false;
    let mut refs: Vec<String> = Vec::new();
    let mut id: Option<String> = None;
    let mut positional: Vec<String> = Vec::new();

    let mut at = start;
    while at < args.len() {
        let arg = args[at].as_str();
        at = at.saturating_add(1);
        // `--name value` and `--name=value` are both accepted.
        let mut flag = arg;
        let mut inline: Option<String> = None;
        if let Some((before, after)) = arg.split_once('=') {
            if before.starts_with("--") {
                flag = before;
                inline = Some(after.to_string());
            }
        }
        match flag {
            "--root" => root = Some(PathBuf::from(value_of("--root", &inline, args, &mut at)?)),
            "--agent" => {
                allowed(flag, command, &["serve", "call"])?;
                who.agent = Some(value_of("--agent", &inline, args, &mut at)?);
            }
            "--as" => {
                allowed(flag, command, &["serve", "call", "credential-issue", "ui"])?;
                who.as_ = Some(value_of("--as", &inline, args, &mut at)?);
            }
            "--for" => {
                allowed(flag, command, &["serve", "call", "credential-issue"])?;
                who.for_.push(value_of("--for", &inline, args, &mut at)?);
            }
            "--repo" => {
                if command == "init" {
                    init_repos.push(value_of("--repo", &inline, args, &mut at)?);
                } else {
                    allowed(flag, command, &["sync"])?;
                    repo = Some(value_of("--repo", &inline, args, &mut at)?);
                }
            }
            "--ref" => {
                allowed(flag, command, &["repo-add"])?;
                refs.push(value_of("--ref", &inline, args, &mut at)?);
            }
            "--id" => {
                allowed(flag, command, &["repo-add"])?;
                id = Some(value_of("--id", &inline, args, &mut at)?);
            }
            "--name" => {
                allowed(flag, command, &["init"])?;
                name = Some(value_of("--name", &inline, args, &mut at)?);
            }
            "--org" => {
                allowed(flag, command, &["init"])?;
                org = Some(value_of("--org", &inline, args, &mut at)?);
            }
            "--client" => {
                allowed(flag, command, &["init"])?;
                let client = value_of("--client", &inline, args, &mut at)?;
                if Client::parse(&client).is_none() {
                    return Err(format!(
                        "unknown client {client:?}; the clients are {}",
                        client_names()
                    ));
                }
                if !clients.contains(&client) {
                    clients.push(client);
                }
            }
            "--no-clients" => {
                allowed(flag, command, &["init"])?;
                no_value("--no-clients", &inline)?;
                no_clients = true;
            }
            "--ui" => {
                allowed(flag, command, &["serve"])?;
                no_value(flag, &inline)?;
                ui = true;
            }
            "--open" => {
                allowed(flag, command, &["ui"])?;
                no_value(flag, &inline)?;
                open = true;
            }
            "--port" => {
                allowed(flag, command, &["ui"])?;
                let text = value_of(flag, &inline, args, &mut at)?;
                port = Some(
                    text.parse::<u16>()
                        .map_err(|_| format!("--port takes a port number, not {text:?}"))?,
                );
            }
            "--http" => {
                allowed(flag, command, &["serve"])?;
                http = Some(value_of("--http", &inline, args, &mut at)?);
            }
            "--allow-remote" => {
                allowed(flag, command, &["serve"])?;
                no_value("--allow-remote", &inline)?;
                allow_remote = true;
            }
            "--allowed-host" => {
                allowed(flag, command, &["serve"])?;
                allowed_hosts.push(value_of("--allowed-host", &inline, args, &mut at)?);
            }
            "--expires" => {
                allowed(flag, command, &["credential-issue"])?;
                expires = Some(value_of("--expires", &inline, args, &mut at)?);
            }
            "--no-fetch" => {
                allowed(flag, command, &["sync"])?;
                no_value("--no-fetch", &inline)?;
                fetch = false;
            }
            "--help" | "-h" => return Ok(Command::Help),
            // A JSON argument may start with anything but is never a flag we know; a
            // lone "--" ends the flags.
            "--" => {
                while at < args.len() {
                    positional.push(args[at].clone());
                    at = at.saturating_add(1);
                }
            }
            _ => {
                if (command == "call" && (!arg.starts_with("--") || !positional.is_empty()))
                    || (matches!(command, "credential-revoke" | "repo-add" | "repo-remove")
                        && !arg.starts_with('-')
                        && positional.is_empty())
                {
                    positional.push(arg.to_string());
                } else if arg.starts_with('-') {
                    return Err(format!("unknown option {arg:?}"));
                } else {
                    return Err(format!("unexpected argument {arg:?}"));
                }
            }
        }
    }

    let root = match root {
        Some(root) => root,
        None => match default_root {
            Some(root) => root,
            None => {
                let shown = command.replace('-', " ");
                return Err(format!(
                    "`{shown}` needs --root <dir>: no home directory was found, and {} is not set",
                    exo_config::init::ROOT_ENV
                ));
            }
        },
    };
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
    match command {
        "ui" => Ok(Command::Ui {
            root,
            as_: who.as_,
            port,
            open,
        }),
        "serve" => match http {
            Some(addr) => {
                if !who.is_empty() {
                    return Err(
                        "--http takes no --as, --for or --agent: over HTTP each credential names the caller".to_string()
                    );
                }
                Ok(Command::ServeHttp {
                    root,
                    addr,
                    allow_remote,
                    allowed_hosts,
                    ui,
                })
            }
            None => Ok(Command::Serve { root, who }),
        },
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
            if positional.is_empty() {
                return Err("`call` needs a tool name".to_string());
            }
            if let Some(extra) = positional.get(2) {
                return Err(format!("unexpected argument {extra:?}"));
            }
            let tool = positional[0].clone();
            let args = match positional.get(1) {
                Some(args) => args.clone(),
                None => "{}".to_string(),
            };
            Ok(Command::Call {
                root,
                who,
                tool,
                args,
            })
        }
    }
}

/// The arguments as text. An argument that is not valid UTF-8 (`--expires $'1\xff'`)
/// is a usage error.
pub fn utf8_args(args: Vec<OsString>) -> Result<Vec<String>, String> {
    let mut out = Vec::with_capacity(args.len());
    for arg in args {
        match arg.into_string() {
            Ok(text) => out.push(text),
            Err(arg) => return Err(format!("{:?} is not valid UTF-8", arg.to_string_lossy())),
        }
    }
    Ok(out)
}
