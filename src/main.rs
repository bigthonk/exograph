//! The `exograph` command line. It only parses arguments and prints; the work is in the
//! library.
//!
//! ```text
//! exograph serve --root <dir> [--as <identity> [--for <identity>]... | --agent <name>]
//! exograph serve --root <dir> --http <addr> [--allow-remote] [--allowed-host <name>]...
//! exograph credential issue --root <dir> --as <identity> [--for <identity>]... [--expires <duration>]
//! exograph credential revoke --root <dir> <id>
//! exograph credential list --root <dir>
//! exograph sync  --root <dir> [--no-fetch] [--repo <id>]
//! exograph call  --root <dir> [--as <identity> [--for <identity>]... | --agent <name>] <tool> ['<json arguments>']
//! exograph --version
//! ```

#![forbid(unsafe_code)]

use std::io::Write;
use std::path::PathBuf;
use std::process::ExitCode;

use exograph::access::{Caller, caller_from_agent_flag, caller_from_flags, credential};
use exograph::error::{Error, Result};
use exograph::mcp;
use exograph::store::{Lease, Root, SyncOptions, SyncReport, sync_all};
use exograph::util::{format_rfc3339, now_unix};
use serde_json::{Value, json};

const USAGE: &str = "\
exograph: an MCP-first, code-aware memory engine

Usage:
  exograph serve --root <dir> [--as <identity> [--for <identity>]... | --agent <name>]
      Serve the eight tools to one MCP client over stdio.
  exograph serve --root <dir> --http <addr> [--allow-remote] [--allowed-host <name>]...
      Preview. Serve the eight tools over streamable HTTP at http://<addr>/mcp. Every request
      carries Authorization: Bearer <token>, and the token alone says who is calling.
      Only a loopback address is served unless --allow-remote is given; TLS must then
      be terminated in front of the server. A request's Host must be localhost,
      127.0.0.1, [::1], the bound address, or a name given with --allowed-host
      (name for any port, name:port for one; repeat the flag for more), with or
      without --allow-remote; behind a proxy, pass its public name. A request with an
      Origin header is refused. Writes are committed to each vault's git every
      [hosted] commit_seconds (default 30).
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
  exograph call --root <dir> [--as <identity> [--for <identity>]... | --agent <name>] <tool> ['<json arguments>']
      Run one tool and print its JSON result.
  exograph --version
  exograph --help

<dir> is a root: a directory with an exograph.toml (docs/CONTRACT.md, sections 1 and 7).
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
    Version,
    Help,
}

/// Parses the arguments after the program name. The error is a message for the user.
fn parse_args(args: &[String]) -> std::result::Result<Command, String> {
    let Some((first, rest)) = args.split_first() else {
        return Err("no command given".to_string());
    };
    // `credential issue` is parsed as the command `credential-issue`.
    let (command, rest) = match first.as_str() {
        "--version" | "-V" => return Ok(Command::Version),
        "--help" | "-h" | "help" => return Ok(Command::Help),
        "serve" | "sync" | "call" => (first.clone(), rest),
        "credential" => match rest.split_first() {
            Some((sub, rest)) if matches!(sub.as_str(), "issue" | "revoke" | "list") => {
                (format!("credential-{sub}"), rest)
            }
            Some((sub, _)) if sub == "--help" || sub == "-h" => return Ok(Command::Help),
            Some((sub, _)) => return Err(format!("unknown credential command {sub:?}")),
            None => return Err("`credential` needs issue, revoke or list".to_string()),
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
    let mut expires: Option<String> = None;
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
                allowed(&["serve", "call", "credential-issue"])?;
                who.as_ = Some(value("--as")?);
            }
            "--for" => {
                allowed(&["serve", "call", "credential-issue"])?;
                who.for_.push(value("--for")?);
            }
            "--repo" => {
                allowed(&["sync"])?;
                repo = Some(value("--repo")?);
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
            _ if command == "credential-revoke"
                && !arg.starts_with('-')
                && positional.is_empty() =>
            {
                positional.push(arg.clone());
            }
            _ if arg.starts_with('-') => return Err(format!("unknown option {arg:?}")),
            _ => return Err(format!("unexpected argument {arg:?}")),
        }
    }
    let shown = command.replace('-', " ");
    let root = root.ok_or_else(|| format!("`{shown}` needs --root <dir>"))?;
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
            }),
            None => Ok(Command::Serve { root, who }),
        },
        "sync" => Ok(Command::Sync { root, fetch, repo }),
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

fn run(command: Command) -> std::result::Result<ExitCode, Failure> {
    match command {
        Command::Version => {
            print_out(&format!("exograph {}\n", env!("CARGO_PKG_VERSION")))?;
            Ok(ExitCode::SUCCESS)
        }
        Command::Help => {
            print_out(USAGE)?;
            Ok(ExitCode::SUCCESS)
        }
        Command::Serve { root, who } => {
            let root = Root::open(root)?;
            let caller = who.caller(&root)?;
            mcp::serve(root, caller)?;
            Ok(ExitCode::SUCCESS)
        }
        Command::ServeHttp {
            root,
            addr,
            allow_remote,
            allowed_hosts,
        } => {
            let root = Root::open(root)?;
            mcp::serve_http(root, &addr, allow_remote, &allowed_hosts)?;
            Ok(ExitCode::SUCCESS)
        }
        Command::CredentialIssue { root, who, expires } => {
            let root = Root::open(root)?;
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
            let root = Root::open(root)?;
            let revoked = credential::revoke(&root, &id, now_unix())?;
            print_json(&credential_json(&revoked, "revoked"))?;
            Ok(ExitCode::SUCCESS)
        }
        Command::CredentialList { root } => {
            let root = Root::open(root)?;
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
            let root = Root::open(root)?;
            let lease = Lease::try_acquire(&root)?.ok_or_else(|| {
                Error::refused(
                    "another exograph process is indexing this root; it holds index/lease.lock",
                )
            })?;
            let report = sync_all(&root, &lease, &SyncOptions { fetch, repo })?;
            print_json(&report_json(&report))?;
            Ok(if report.ok() {
                ExitCode::SUCCESS
            } else {
                ExitCode::FAILURE
            })
        }
        Command::Call {
            root,
            who,
            tool,
            args,
        } => {
            let args: Value = serde_json::from_str(&args)
                .map_err(|e| Error::invalid("arguments", format!("not valid JSON: {e}")))?;
            let root = Root::open(root)?;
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
    let command = match utf8_args(std::env::args_os().skip(1)).and_then(|args| parse_args(&args)) {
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
        parse_args(&args.iter().map(|s| s.to_string()).collect::<Vec<_>>())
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
    fn serve_over_http() {
        assert_eq!(
            parse(&["serve", "--root", "/r", "--http", "127.0.0.1:8080"]),
            Ok(Command::ServeHttp {
                root: "/r".into(),
                addr: "127.0.0.1:8080".into(),
                allow_remote: false,
                allowed_hosts: vec![],
            })
        );
        assert_eq!(
            parse(&["serve", "--root=/r", "--http=0.0.0.0:80", "--allow-remote"]),
            Ok(Command::ServeHttp {
                root: "/r".into(),
                addr: "0.0.0.0:80".into(),
                allow_remote: true,
                allowed_hosts: vec![],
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
