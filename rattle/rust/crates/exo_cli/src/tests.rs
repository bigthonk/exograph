//! Tests of the command line. Nothing here touches the real home directory: every
//! root and every home is a new directory under the system's temporary directory.
//!
//! The comparisons with the reference binary are in `tests/reference.rs`, which only
//! cargo builds.

use std::ffi::OsString;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Arc, Mutex};

use exo_access::{Chain, DirStore, OsRandom, credential};
use exo_json::{Map, Value};

use crate::args::{Command, USAGE, Who, parse_args, utf8_args};
use crate::clients::{
    self, Client, Env, Launch, NoRunner, Outcome, RunOutput, Runner, add_server, shell_quote,
};
use crate::fit::{ANSWER_MAX_BYTES, fit_answer};
use crate::init::{InitEnv, InitOptions, init, open_root};
use crate::run::{EXIT_FAILED, EXIT_OK, EXIT_USAGE, Platform, run_main};
use crate::serve::{HttpServer, Log, NoSignals, Shutdown, serve_stdio};
use crate::status::VERSION;
use crate::tools::{NoTools, SessionInfo, ToolSet, ToolSource};

static NEXT: AtomicU32 = AtomicU32::new(0);

/// A new empty directory.
pub(crate) fn temp_dir(what: &str) -> PathBuf {
    let n = NEXT.fetch_add(1, Ordering::SeqCst);
    let dir = std::env::temp_dir().join(format!("exo_cli-{}-{n}-{what}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::canonicalize(&dir).unwrap()
}

fn parse(args: &[&str]) -> Result<Command, String> {
    parse_with(args, None)
}

fn parse_with(args: &[&str], default_root: Option<&str>) -> Result<Command, String> {
    let mut owned = Vec::new();
    for arg in args {
        owned.push(arg.to_string());
    }
    parse_args(&owned, default_root.map(PathBuf::from))
}

fn who(agent: Option<&str>, as_: Option<&str>, for_: &[&str]) -> Who {
    let mut list = Vec::new();
    for one in for_ {
        list.push(one.to_string());
    }
    Who {
        agent: agent.map(str::to_string),
        as_: as_.map(str::to_string),
        for_: list,
    }
}

// ---------------------------------------------------------------------------
// Arguments
// ---------------------------------------------------------------------------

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
    assert_eq!(
        parse(&["credential", "list"]),
        Err("`credential list` needs --root <dir>: no home directory was found, and EXOGRAPH_ROOT is not set".to_string())
    );
}

#[test]
fn commands_parse_as_the_reference_parses_them() {
    let cases: Vec<(Vec<&str>, Command)> = vec![
        (vec!["--version"], Command::Version),
        (vec!["-V"], Command::Version),
        (vec!["--help"], Command::Help),
        (vec!["demo", "-h"], Command::Help),
        (
            vec!["demo"],
            Command::Demo {
                same_client: false,
                without_correction: false,
                json: false,
            },
        ),
        (
            vec!["demo", "--json", "--without-correction", "--same-client"],
            Command::Demo {
                same_client: true,
                without_correction: true,
                json: true,
            },
        ),
        (vec!["-h"], Command::Help),
        (vec!["help"], Command::Help),
        (vec!["sync", "--help"], Command::Help),
        (vec!["credential", "--help"], Command::Help),
        (vec!["credential", "-h"], Command::Help),
        (
            vec!["serve", "--root", "/r", "--help", "--bogus"],
            Command::Help,
        ),
        (
            vec![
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
            ],
            Command::Init {
                root: "/r".into(),
                name: Some("alice".into()),
                org: Some("acme".into()),
                repos: vec![".".into(), "git@github.com:a/b.git".into()],
                clients: vec!["cursor".into(), "claude-code".into()],
                no_clients: false,
            },
        ),
        (
            vec!["init", "--root", "/r", "--no-clients"],
            Command::Init {
                root: "/r".into(),
                name: None,
                org: None,
                repos: vec![],
                clients: vec![],
                no_clients: true,
            },
        ),
        (
            vec!["serve", "--root", "/r", "--agent", "claude-code"],
            Command::Serve {
                root: "/r".into(),
                who: who(Some("claude-code"), None, &[]),
            },
        ),
        (
            vec![
                "ui",
                "--root=/r",
                "--port=0",
                "--as",
                "person:alice",
                "--open",
            ],
            Command::Ui {
                root: "/r".into(),
                port: Some(0),
                as_: Some("person:alice".into()),
                open: true,
            },
        ),
        (
            vec!["serve", "--root=/r", "--http=localhost:4747", "--ui"],
            Command::ServeHttp {
                root: "/r".into(),
                addr: "localhost:4747".into(),
                allow_remote: false,
                allowed_hosts: vec![],
                ui: true,
            },
        ),
        (
            vec!["serve", "--root=/r"],
            Command::Serve {
                root: "/r".into(),
                who: Who::default(),
            },
        ),
        (
            vec![
                "serve",
                "--root",
                "/r",
                "--as",
                "agent:juno",
                "--for",
                "person:alice",
                "--for=agent:x",
            ],
            Command::Serve {
                root: "/r".into(),
                who: who(None, Some("agent:juno"), &["person:alice", "agent:x"]),
            },
        ),
        (
            vec!["serve", "--root", "/r", "--http", "127.0.0.1:8080"],
            Command::ServeHttp {
                root: "/r".into(),
                addr: "127.0.0.1:8080".into(),
                allow_remote: false,
                allowed_hosts: vec![],
                ui: false,
            },
        ),
        (
            vec![
                "serve",
                "--root=/r",
                "--http=0.0.0.0:80",
                "--allow-remote",
                "--allowed-host",
                "a.example",
                "--allowed-host=b.example:8443",
            ],
            Command::ServeHttp {
                root: "/r".into(),
                addr: "0.0.0.0:80".into(),
                allow_remote: true,
                allowed_hosts: vec!["a.example".into(), "b.example:8443".into()],
                ui: false,
            },
        ),
        (
            vec![
                "credential",
                "issue",
                "--root",
                "/r",
                "--as",
                "agent:bot",
                "--for",
                "person:a",
                "--expires",
                "30d",
            ],
            Command::CredentialIssue {
                root: "/r".into(),
                who: who(None, Some("agent:bot"), &["person:a"]),
                expires: Some("30d".into()),
            },
        ),
        (
            vec!["credential", "revoke", "--root", "/r", "0123456789ab"],
            Command::CredentialRevoke {
                root: "/r".into(),
                id: "0123456789ab".into(),
            },
        ),
        (
            vec!["credential", "list", "--root", "/r"],
            Command::CredentialList { root: "/r".into() },
        ),
        (
            vec!["sync", "--root", "/r"],
            Command::Sync {
                root: "/r".into(),
                fetch: true,
                repo: None,
            },
        ),
        (
            vec![
                "sync",
                "--root",
                "/r",
                "--no-fetch",
                "--repo",
                "github.com/a/b",
            ],
            Command::Sync {
                root: "/r".into(),
                fetch: false,
                repo: Some("github.com/a/b".into()),
            },
        ),
        (
            vec!["call", "--root", "/r", "status"],
            Command::Call {
                root: "/r".into(),
                who: Who::default(),
                tool: "status".into(),
                args: "{}".into(),
            },
        ),
        (
            vec![
                "call",
                "--root",
                "/r",
                "--agent",
                "x",
                "search",
                "{\"query\":\"--root\"}",
            ],
            Command::Call {
                root: "/r".into(),
                who: who(Some("x"), None, &[]),
                tool: "search".into(),
                args: "{\"query\":\"--root\"}".into(),
            },
        ),
        (
            vec!["call", "status", "--root", "/r", "--", "{}"],
            Command::Call {
                root: "/r".into(),
                who: Who::default(),
                tool: "status".into(),
                args: "{}".into(),
            },
        ),
        (
            vec!["call", "--root", "/r", "read", "--weird"],
            Command::Call {
                root: "/r".into(),
                who: Who::default(),
                tool: "read".into(),
                args: "--weird".into(),
            },
        ),
        (
            vec!["call", "--root", "/r", "--", "--tool"],
            Command::Call {
                root: "/r".into(),
                who: Who::default(),
                tool: "--tool".into(),
                args: "{}".into(),
            },
        ),
    ];
    for (args, expected) in cases {
        assert_eq!(parse(&args), Ok(expected), "{args:?}");
    }
}

#[test]
fn usage_errors_have_the_reference_text() {
    let cases: Vec<(Vec<&str>, &str)> = vec![
        (vec![], "no command given"),
        (
            vec!["demo", "--root", "real"],
            "unexpected demo argument \"--root\"",
        ),
        (vec!["index"], "unknown command \"index\""),
        (
            vec!["credential"],
            "`credential` needs issue, revoke or list",
        ),
        (
            vec!["credential", "mint"],
            "unknown credential command \"mint\"",
        ),
        (
            vec!["serve"],
            "`serve` needs --root <dir>: no home directory was found, and EXOGRAPH_ROOT is not set",
        ),
        (vec!["serve", "--root"], "--root needs a value"),
        (
            vec!["serve", "--root", "/r", "--no-fetch"],
            "--no-fetch does not apply to `serve`",
        ),
        (
            vec!["serve", "--root", "/r", "extra"],
            "unexpected argument \"extra\"",
        ),
        (
            vec!["serve", "--root", "/r", "--verbose"],
            "unknown option \"--verbose\"",
        ),
        (
            vec!["serve", "--root", "/r", "--verbose=1"],
            "unknown option \"--verbose=1\"",
        ),
        (vec!["serve", "--root", "/r", "-x"], "unknown option \"-x\""),
        (
            vec!["serve", "--root", "/r", "--as", "person:a", "--agent", "x"],
            "give --as or --agent, not both",
        ),
        (
            vec!["serve", "--root", "/r", "--for", "person:a"],
            "--for needs --as",
        ),
        (
            vec!["ui", "--root=/r", "--port=65536"],
            "--port takes a port number, not \"65536\"",
        ),
        (
            vec!["ui", "--root=/r", "--open=yes"],
            "--open takes no value",
        ),
        (
            vec!["ui", "--root=/r", "--agent", "bot"],
            "--agent does not apply to `ui`",
        ),
        (
            vec!["serve", "--root=/r", "--ui"],
            "--ui needs --http; to serve the UI to yourself, run `exograph ui`",
        ),
        (
            vec!["serve", "--root", "/r", "--allowed-host", "a.example"],
            "--allowed-host needs --http",
        ),
        (
            vec!["serve", "--root", "/r", "--allow-remote"],
            "--allow-remote needs --http",
        ),
        (
            vec!["serve", "--root", "/r", "--allow-remote=1", "--http", "x"],
            "--allow-remote takes no value",
        ),
        (
            vec![
                "serve",
                "--root",
                "/r",
                "--http",
                "127.0.0.1:1",
                "--agent",
                "a",
            ],
            "--http takes no --as, --for or --agent: over HTTP each credential names the caller",
        ),
        (
            vec!["sync", "--root", "/r", "--as", "person:a"],
            "--as does not apply to `sync`",
        ),
        (
            vec!["sync", "--root", "/r", "--agent", "x"],
            "--agent does not apply to `sync`",
        ),
        (
            vec!["sync", "--root", "/r", "--no-fetch=1"],
            "--no-fetch takes no value",
        ),
        (
            vec!["sync", "--root", "/r", "--no-clients"],
            "--no-clients does not apply to `sync`",
        ),
        (
            vec!["sync", "--root", "/r", "--name", "x"],
            "--name does not apply to `sync`",
        ),
        (
            vec!["sync", "--root", "/r", "--org", "x"],
            "--org does not apply to `sync`",
        ),
        (
            vec!["sync", "--root", "/r", "--client", "x"],
            "--client does not apply to `sync`",
        ),
        (vec!["call", "--root", "/r"], "`call` needs a tool name"),
        (
            vec!["call", "--root", "/r", "a", "{}", "c"],
            "unexpected argument \"c\"",
        ),
        (
            vec!["call", "--root", "/r", "--repo", "x", "status"],
            "--repo does not apply to `call`",
        ),
        (
            vec!["call", "--root", "/r", "--http", "x", "status"],
            "--http does not apply to `call`",
        ),
        (
            vec!["call", "--root", "/r", "--bogus", "status"],
            "unknown option \"--bogus\"",
        ),
        (
            vec!["init", "--root", "/r", "--client", "vim"],
            "unknown client \"vim\"; the clients are claude-code, claude-desktop, cursor, codex",
        ),
        (
            vec!["init", "--root", "/r", "--client", "cursor", "--no-clients"],
            "give --client or --no-clients, not both",
        ),
        (
            vec!["init", "--root", "/r", "--no-clients=yes"],
            "--no-clients takes no value",
        ),
        (
            vec!["init", "--root", "/r", "--as", "person:a"],
            "--as does not apply to `init`",
        ),
        (
            vec!["init", "--root", "/r", "extra"],
            "unexpected argument \"extra\"",
        ),
        (vec!["init", "--name"], "--name needs a value"),
        (
            vec!["credential", "issue", "--root", "/r"],
            "`credential issue` needs --as <identity>",
        ),
        (
            vec!["credential", "issue", "--root", "/r", "--agent", "x"],
            "--agent does not apply to `credential-issue`",
        ),
        (
            vec!["credential", "revoke", "--root", "/r"],
            "`credential revoke` needs the credential's id",
        ),
        (
            vec!["credential", "revoke", "--root", "/r", "a", "b"],
            "unexpected argument \"b\"",
        ),
        (
            vec!["credential", "revoke"],
            "`credential revoke` needs --root <dir>: no home directory was found, and EXOGRAPH_ROOT is not set",
        ),
        (
            vec!["credential", "list", "--root", "/r", "--expires", "1h"],
            "--expires does not apply to `credential-list`",
        ),
    ];
    for (args, expected) in cases {
        assert_eq!(parse(&args), Err(expected.to_string()), "{args:?}");
    }
}

#[test]
fn no_argument_list_makes_the_parser_panic() {
    let words = [
        "init",
        "serve",
        "sync",
        "call",
        "credential",
        "issue",
        "revoke",
        "list",
        "--root",
        "--as",
        "--for",
        "--agent",
        "--http",
        "--",
        "--x=",
        "=",
        "--=",
        "-h",
        "x",
        "{}",
        "--client",
        "cursor",
        "--no-clients",
        "--repo",
    ];
    let mut seed = 12345u32;
    for _ in 0..4000 {
        let mut args = Vec::new();
        seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
        let n = (seed >> 24) % 6;
        for _ in 0..n {
            seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
            args.push(words[((seed >> 16) as usize) % words.len()].to_string());
        }
        let _ = parse_args(&args, None);
        let _ = parse_args(&args, Some(PathBuf::from("/d")));
    }
}

#[test]
fn arguments_are_utf8_or_a_usage_error() {
    let ok = utf8_args(vec!["serve".into(), "--root".into(), "/r".into()]).unwrap();
    assert_eq!(ok, vec!["serve", "--root", "/r"]);
}

// ---------------------------------------------------------------------------
// The whole program, in process
// ---------------------------------------------------------------------------

struct Ran {
    code: u8,
    out: String,
    err: String,
}

fn platform() -> Platform<NoTools, NoRunner, NoSignals> {
    Platform {
        tools: NoTools,
        runner: NoRunner,
        shutdown: NoSignals,
    }
}

fn run_with_input(args: &[&str], input: &[u8]) -> Ran {
    let mut owned = Vec::new();
    for arg in args {
        owned.push(std::ffi::OsString::from(arg));
    }
    let mut out = Vec::new();
    let mut err = Vec::new();
    let code = run_main(owned, None, platform(), input, &mut out, &mut err);
    Ran {
        code,
        out: String::from_utf8(out).unwrap(),
        err: String::from_utf8(err).unwrap(),
    }
}

fn run(args: &[&str]) -> Ran {
    run_with_input(args, b"")
}

#[test]
fn help_and_version() {
    for flag in ["--help", "-h", "help"] {
        let ran = run(&[flag]);
        assert_eq!(
            (ran.code, ran.out.as_str(), ran.err.as_str()),
            (EXIT_OK, USAGE, "")
        );
    }
    let ran = run(&["--version"]);
    assert_eq!(
        (ran.code, ran.out.as_str(), ran.err.as_str()),
        (EXIT_OK, format!("exograph {VERSION}\n").as_str(), "")
    );
    // The usage text names every command and ends with a line end.
    assert!(USAGE.starts_with("exograph: an MCP-first, code-aware memory engine\n\nUsage:\n"));
    assert!(USAGE.ends_with("--agent <name> means --as agent:<name>.\n"));
    assert_eq!(USAGE.lines().count(), 73);
    assert_eq!(USAGE.len(), 5157);
}

#[test]
fn the_skeleton_cannot_write_the_demo() {
    let ran = run(&["demo"]);
    assert_eq!(ran.code, EXIT_FAILED);
    assert_eq!(ran.out, "");
    assert_eq!(
        ran.err,
        "exograph: the note_append tool is not built into this exograph binary yet: this build answers status and nothing else\n"
    );
}

#[test]
fn a_usage_error_prints_the_message_and_the_usage_and_exits_2() {
    let ran = run(&["index"]);
    assert_eq!(ran.code, EXIT_USAGE);
    assert_eq!(ran.out, "");
    assert_eq!(
        ran.err,
        format!("exograph: unknown command \"index\"\n\n{USAGE}")
    );
    let ran = run(&[]);
    assert_eq!(
        (ran.code, ran.err),
        (EXIT_USAGE, format!("exograph: no command given\n\n{USAGE}"))
    );
}

#[test]
fn a_directory_that_is_no_root_is_answered_with_how_to_make_one() {
    let dir = temp_dir("noroot");
    let shown = dir.display().to_string();
    for args in [
        vec!["serve", "--root", &shown],
        vec!["credential", "list", "--root", &shown],
        vec!["sync", "--root", &shown],
    ] {
        let ran = run(&args);
        assert_eq!(ran.code, EXIT_FAILED);
        assert_eq!(ran.out, "");
        assert_eq!(
            ran.err,
            format!(
                "exograph: config: {shown} has no exograph.toml: run `exograph init` to make a root there, or give --root <dir>\n"
            )
        );
    }
    // `call` prints the error body as well, as an MCP client would get it.
    let ran = run(&["call", "--root", &shown, "status"]);
    assert_eq!(ran.code, EXIT_FAILED);
    assert_eq!(
        ran.out,
        format!(
            "{{\n  \"error\": {{\n    \"code\": \"internal\",\n    \"message\": \"config: {shown} has no exograph.toml: run `exograph init` to make a root there, or give --root <dir>\"\n  }}\n}}\n"
        )
    );
    let ran = run(&["call", "--root", &shown, "status", "{"]);
    assert_eq!(
        ran.err,
        "exograph: arguments: not valid JSON: EOF while parsing an object at line 1 column 1\n"
    );
    assert!(ran.out.contains("\"field\": \"arguments\""), "{}", ran.out);
}

// ---------------------------------------------------------------------------
// init
// ---------------------------------------------------------------------------

/// An environment with a home of its own, no `PATH`, and the login name `dan`.
fn init_env(home: &Path) -> InitEnv {
    InitEnv {
        clients: Some(Env {
            home: home.to_path_buf(),
            path: None,
            claude_dir: None,
        }),
        exe: PathBuf::from("/opt/bin/exograph"),
        cwd: home.to_path_buf(),
        login: Some("dan".to_string()),
    }
}

fn options(root: &Path) -> InitOptions {
    InitOptions {
        root: root.to_path_buf(),
        ..InitOptions::default()
    }
}

/// The config the reference's `init --root <dir>` writes for the login name `dan`.
const DAN_CONFIG: &str =
    "# Written by `exograph init`. The file is yours to edit: docs/CONTRACT.md,
# section 7.1, has every key.
schema       = 2
organisation = \"dan\"

# You. Your private notes are in vaults/person/dan.
[people.dan]

# One agent per AI client, owned by you. A client connects as its agent
# acting for you: --as agent:<name> --for person:dan.
[agents.claude-code]
owner = \"person:dan\"

[agents.claude-desktop]
owner = \"person:dan\"

[agents.cursor]
owner = \"person:dan\"

[agents.codex]
owner = \"person:dan\"

# Code to index. `exograph repo add` adds a repository; a running server
# fetches it, or run `exograph sync`. Private repositories need the same
# ssh key or credential helper that `git clone` uses.
# [[repo]]
# url  = \"https://github.com/BurntSushi/memchr.git\"
# refs = [\"HEAD\"]
";

fn files_under(dir: &Path) -> Vec<String> {
    let mut found = Vec::new();
    let mut pending = vec![dir.to_path_buf()];
    while let Some(next) = pending.pop() {
        for entry in std::fs::read_dir(&next).unwrap() {
            let path = entry.unwrap().path();
            if path.is_dir() {
                pending.push(path);
            } else {
                found.push(path.strip_prefix(dir).unwrap().display().to_string());
            }
        }
    }
    found.sort();
    found
}

#[test]
fn init_makes_a_root_with_one_file_and_says_how_to_connect() {
    let home = temp_dir("home");
    let root = home.join("root");
    let report = init(&options(&root), &init_env(&home), &mut NoRunner).unwrap();
    assert!(!report.failed);
    let shown = root.display();
    assert_eq!(
        report.text,
        format!(
            "Made a root at {shown}, with you as person:dan.\n\nClients:\n  Claude Code     not installed\n  Claude Desktop  not installed\n  Cursor          not installed\n  Codex           not installed\n\nNo client was registered. A client connects by running this, with its own agent\n(claude-code, claude-desktop, cursor, codex) after --as:\n  /opt/bin/exograph serve --root {shown} --as agent:claude-code --for person:dan\n"
        )
    );
    assert_eq!(files_under(&root), vec!["exograph.toml"]);
    assert_eq!(
        std::fs::read_to_string(root.join("exograph.toml")).unwrap(),
        DAN_CONFIG
    );
    assert_eq!(files_under(&home), vec!["root/exograph.toml"]);

    // Run again, it leaves the file as it is.
    let mut again = options(&root);
    again.no_clients = true;
    let report = init(&again, &init_env(&home), &mut NoRunner).unwrap();
    assert!(report.text.starts_with(&format!("Using the root at {shown} as person:dan; its exograph.toml is unchanged.\n\nNo client was registered.")));
    assert_eq!(
        std::fs::read_to_string(root.join("exograph.toml")).unwrap(),
        DAN_CONFIG
    );

    // `--org` and `--repo` only shape a new root.
    let mut shaped = options(&root);
    shaped.org = Some("acme".to_string());
    let refused = init(&shaped, &init_env(&home), &mut NoRunner).unwrap_err();
    assert_eq!(refused.code(), "refused");
    assert_eq!(
        refused.to_string(),
        format!(
            "{shown}/exograph.toml exists already, and --org and --repo only shape a new root: edit the file instead"
        )
    );
    let mut other = options(&root);
    other.name = Some("bob".to_string());
    assert_eq!(
        init(&other, &init_env(&home), &mut NoRunner)
            .unwrap_err()
            .to_string(),
        format!("name: {shown}/exograph.toml has no [people.bob]")
    );
}

#[test]
fn init_names_and_repositories() {
    let home = temp_dir("home");
    let mut bad = options(&home.join("a"));
    bad.name = Some("Not A Name".to_string());
    assert_eq!(
        init(&bad, &init_env(&home), &mut NoRunner)
            .unwrap_err()
            .to_string(),
        "name: \"Not A Name\" is not a name: a lowercase letter or digit, then letters, digits or '-'"
    );
    let mut env = init_env(&home);
    env.login = None;
    assert_eq!(
        init(&options(&home.join("a")), &env, &mut NoRunner)
            .unwrap_err()
            .to_string(),
        "name: no name could be made from your login name; give --name <name>"
    );
    assert!(!home.join("a").exists());

    let root = home.join("b");
    let mut with_repos = options(&root);
    with_repos.name = Some("alice".to_string());
    with_repos.org = Some("acme".to_string());
    with_repos.repos = vec![
        "https://github.com/a/b.git".to_string(),
        "git@github.com:c/d.git".to_string(),
    ];
    with_repos.no_clients = true;
    let report = init(&with_repos, &init_env(&home), &mut NoRunner).unwrap();
    assert!(report.text.starts_with(&format!(
        "Made a root at {}, with you as person:alice.\n\nNo client",
        root.display()
    )));
    assert!(report.text.ends_with(
        "A running server clones and indexes the 2 repositories in the background; `exograph sync` does it now.\n"
    ));
    let opened = open_root(&root).unwrap();
    assert_eq!(opened.config.principal, "acme");
    assert_eq!(opened.config.repos.len(), 2);
    assert_eq!(opened.config.repos[1].id, "github.com/c/d");
}

/// A runner that records what it was asked to run and answers as it was told.
struct Recorder {
    ran: Vec<(PathBuf, Vec<OsString>)>,
    answer: Result<RunOutput, String>,
}

impl Runner for Recorder {
    fn run(&mut self, program: &Path, args: &[OsString]) -> Result<RunOutput, String> {
        self.ran.push((program.to_path_buf(), args.to_vec()));
        self.answer.clone()
    }
}

#[test]
fn init_registers_with_the_clients_of_a_home_of_its_own() {
    let home = temp_dir("home");
    let bin = home.join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    std::fs::write(bin.join("claude"), "").unwrap();
    std::fs::create_dir_all(home.join(".cursor")).unwrap();
    std::fs::write(
        home.join(".cursor/mcp.json"),
        "{\"z\": 1, \"mcpServers\": {\"other\": {\"command\": \"q\"}}}\n",
    )
    .unwrap();
    let root = home.join("root");
    let env = InitEnv {
        clients: Some(Env {
            home: home.clone(),
            path: Some(bin.clone().into_os_string()),
            claude_dir: None,
        }),
        exe: PathBuf::from("/opt/bin/exograph"),
        cwd: home.clone(),
        login: Some("dan".to_string()),
    };
    let mut runner = Recorder {
        ran: Vec::new(),
        answer: Ok(RunOutput {
            success: true,
            ..RunOutput::default()
        }),
    };
    let report = init(&options(&root), &env, &mut runner).unwrap();
    let shown = root.display().to_string();
    let cursor = home.join(".cursor/mcp.json");
    assert_eq!(
        report.text,
        format!(
            "Made a root at {shown}, with you as person:dan.\n\nClients:\n  Claude Code     registered (user scope)\n  Claude Desktop  not installed\n  Cursor          registered ({})\n  Codex           not installed\n\nRestart a client to load the server, then tell it something, naming Exograph:\n  Remember in Exograph: Kestrel launches on Thursday 2027-06-03.\n",
            cursor.display()
        )
    );
    assert!(!report.failed);
    assert_eq!(runner.ran.len(), 1);
    assert_eq!(runner.ran[0].0, bin.join("claude"));
    assert_eq!(
        runner.ran[0].1,
        vec![
            "mcp",
            "add",
            "--scope",
            "user",
            "exograph",
            "--",
            "/opt/bin/exograph",
            "serve",
            "--root",
            shown.as_str(),
            "--as",
            "agent:claude-code",
            "--for",
            "person:dan"
        ]
    );
    assert_eq!(
        std::fs::read_to_string(&cursor).unwrap(),
        format!(
            "{{\n  \"z\": 1,\n  \"mcpServers\": {{\n    \"other\": {{\n      \"command\": \"q\"\n    }},\n    \"exograph\": {{\n      \"command\": \"/opt/bin/exograph\",\n      \"args\": [\n        \"serve\",\n        \"--root\",\n        \"{shown}\",\n        \"--as\",\n        \"agent:cursor\",\n        \"--for\",\n        \"person:dan\"\n      ]\n    }}\n  }}\n}}\n"
        )
    );
    assert!(!home.join(".cursor/mcp.json.exograph-tmp").exists());

    // Again: Cursor has the server already, and a client named but missing fails.
    let mut named = options(&root);
    named.clients = vec![
        "cursor".to_string(),
        "codex".to_string(),
        "claude-code".to_string(),
    ];
    let mut cannot = NoRunner;
    let report = init(&named, &env, &mut cannot).unwrap();
    assert!(report.failed);
    assert_eq!(
        report.text,
        format!(
            "Using the root at {shown} as person:dan; its exograph.toml is unchanged.\n\nClients:\n  Cursor          already registered ({})\n  Codex           not found on this machine\n  Claude Code     not registered: could not run {}: this build of exograph cannot start another program\n      To add it by hand, have it run: /opt/bin/exograph serve --root {shown} --as agent:claude-code --for person:dan\n\nRestart a client to load the server, then tell it something, naming Exograph:\n  Remember in Exograph: Kestrel launches on Thursday 2027-06-03.\n",
            cursor.display(),
            bin.join("claude").display()
        )
    );
}

#[test]
fn what_a_clients_command_says_decides_the_outcome() {
    let said = |success: bool, out: &str, err: &str| RunOutput {
        success,
        stdout: out.as_bytes().to_vec(),
        stderr: err.as_bytes().to_vec(),
    };
    assert_eq!(
        clients::command_outcome("claude", &said(true, "", ""), "user scope"),
        Outcome::Registered("user scope".into())
    );
    assert_eq!(
        clients::command_outcome(
            "claude",
            &said(
                false,
                "",
                " MCP server exograph Already Exists in user config\n"
            ),
            "user scope"
        ),
        Outcome::AlreadyThere("user scope".into())
    );
    assert_eq!(
        clients::command_outcome(
            "codex",
            &said(false, "already exists\n", ""),
            "~/.codex/config.toml"
        ),
        Outcome::AlreadyThere("~/.codex/config.toml".into())
    );
    assert_eq!(
        clients::command_outcome(
            "codex",
            &said(false, "ignored", " no such subcommand \n"),
            "x"
        ),
        Outcome::Failed("`codex mcp add` failed: no such subcommand".into())
    );
}

/// Answers each run with the next of `answers`, and records the arguments.
struct Script {
    ran: Vec<Vec<OsString>>,
    answers: Vec<RunOutput>,
}

impl Runner for Script {
    fn run(&mut self, _program: &Path, args: &[OsString]) -> Result<RunOutput, String> {
        self.ran.push(args.to_vec());
        Ok(self.answers.remove(0))
    }
}

/// What `codex mcp get exograph --json` of 0.179.0 prints, cut to what differs.
fn codex_entry(enabled: bool, transport: &str) -> RunOutput {
    let doc =
        format!("{{\"name\": \"exograph\", \"enabled\": {enabled}, \"transport\": {transport}}}\n");
    RunOutput {
        success: true,
        stdout: doc.into_bytes(),
        stderr: b"WARNING: something\n".to_vec(),
    }
}

fn refused(words: &str) -> RunOutput {
    RunOutput {
        success: false,
        stdout: Vec::new(),
        stderr: words.as_bytes().to_vec(),
    }
}

#[test]
fn codex_is_asked_before_it_is_told() {
    let home = temp_dir("codex");
    std::fs::write(home.join("codex"), "").unwrap();
    let env = Env {
        home: home.clone(),
        path: Some(home.clone().into_os_string()),
        claude_dir: None,
    };
    let launch = Launch::serve(Path::new("/opt/exograph"), Path::new("/r"), "codex", "dan");
    let get = vec!["mcp", "get", "exograph", "--json"];
    let at = || "~/.codex/config.toml".to_string();
    let run = |answers: Vec<RunOutput>| {
        let mut runner = Script {
            ran: Vec::new(),
            answers,
        };
        let outcome = clients::register(Client::Codex, &launch, &env, &mut runner);
        assert_eq!(runner.ran[0], get);
        (outcome, runner.ran.len())
    };
    let other = |what: &str| {
        let text = format!(
            "{what}\n      To replace it, run `codex mcp remove exograph`, then run `exograph init` again with the same --root and --name, without --repo or --org."
        );
        (Outcome::Different(at(), text), 1)
    };

    // None there: it is added.
    let added = RunOutput {
        success: true,
        ..RunOutput::default()
    };
    assert_eq!(
        run(vec![
            refused("WARNING: x\nError: No MCP server named 'exograph' found.\n"),
            added
        ]),
        (Outcome::Registered(at()), 2)
    );
    // Taken between the two answers.
    assert_eq!(
        run(vec![
            refused("Error: No MCP server named 'exograph' found."),
            refused("exograph already exists")
        ]),
        (other("What it runs could not be read.").0, 2)
    );
    // The same server, also with an environment of its own.
    let same = r#"{"type": "stdio", "command": "/opt/exograph", "args": ["serve", "--root", "/r", "--as", "agent:codex", "--for", "person:dan"], "env": {"A": "b"}}"#;
    assert_eq!(
        run(vec![codex_entry(true, same)]),
        (Outcome::AlreadyThere(at()), 1)
    );
    // Any other is left, and said without its environment.
    assert_eq!(
        run(vec![codex_entry(false, same)]),
        other(
            "It is turned off. It runs: /opt/exograph serve --root /r --as agent:codex --for person:dan"
        )
    );
    assert_eq!(
        run(vec![codex_entry(
            true,
            r#"{"type": "stdio", "command": "/old", "args": ["serve", "--root", "/a b"], "env": {"A": "secret"}}"#
        )]),
        other("It runs: /old serve --root '/a b'")
    );
    assert_eq!(
        run(vec![codex_entry(
            true,
            r#"{"type": "streamable_http", "url": "https://h/mcp"}"#
        )]),
        other("It connects to: https://h/mcp")
    );
    assert_eq!(
        run(vec![codex_entry(
            true,
            r#"{"command": "/old", "args": [1]}"#
        )]),
        other("What it runs could not be read.")
    );
    let odd = RunOutput {
        success: true,
        stdout: b"exograph\n  enabled: true\n".to_vec(),
        stderr: Vec::new(),
    };
    assert_eq!(run(vec![odd]), other("What it runs could not be read."));
    // An answer that says neither adds nothing.
    assert_eq!(
        run(vec![refused("error: unrecognized subcommand 'get'")]),
        (
            Outcome::Failed("`codex mcp get` failed: error: unrecognized subcommand 'get'".into()),
            1
        )
    );
}

#[test]
fn a_server_in_a_json_config_is_compared_and_left() {
    let home = temp_dir("others");
    std::fs::write(home.join("claude"), "").unwrap();
    std::fs::create_dir_all(home.join(".cursor")).unwrap();
    let mut env = Env {
        home: home.clone(),
        path: Some(home.clone().into_os_string()),
        claude_dir: None,
    };
    let launch = Launch::serve(Path::new("/opt/exograph"), Path::new("/r"), "cursor", "dan");
    let same = "{\"mcpServers\": {\"exograph\": {\"command\": \"/opt/exograph\", \"args\": [\"serve\", \"--root\", \"/r\", \"--as\", \"agent:cursor\", \"--for\", \"person:dan\"]}}}";
    let old = "{\"mcpServers\": {\"exograph\": {\"command\": \"/old\"}}}";
    let cursor = home.join(".cursor/mcp.json");
    let shown = cursor.display().to_string();
    let in_file = |what: &str| {
        let text = format!(
            "{what}\n      To replace it, remove `exograph` from `mcpServers` in that file, then run `exograph init` again with the same --root and --name, without --repo or --org."
        );
        Outcome::Different(shown.clone(), text)
    };
    for (text, expected) in [
        (same, Outcome::AlreadyThere(shown.clone())),
        (old, in_file("It runs: /old")),
        (
            "{\"mcpServers\": {\"exograph\": {}}}",
            in_file("What it runs could not be read."),
        ),
    ] {
        std::fs::write(&cursor, text).unwrap();
        assert_eq!(
            clients::register(Client::Cursor, &launch, &env, &mut NoRunner),
            expected
        );
        assert_eq!(std::fs::read_to_string(&cursor).unwrap(), text);
    }

    // Claude Code refuses the name itself; its own file says what is there.
    let claude = |env: &Env| {
        let mut runner = Script {
            ran: Vec::new(),
            answers: vec![refused(
                "MCP server exograph already exists in user config\n",
            )],
        };
        clients::register(Client::ClaudeCode, &launch, env, &mut runner)
    };
    let at_user = |what: &str| {
        let text = format!(
            "{what}\n      To replace it, run `claude mcp remove --scope user exograph`, then run `exograph init` again with the same --root and --name, without --repo or --org."
        );
        Outcome::Different("user scope".to_string(), text)
    };
    assert_eq!(claude(&env), at_user("What it runs could not be read."));
    std::fs::write(home.join(".claude.json"), old).unwrap();
    assert_eq!(claude(&env), at_user("It runs: /old"));
    let dir = home.join("elsewhere");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join(".claude.json"), same).unwrap();
    env.claude_dir = Some(dir);
    assert_eq!(claude(&env), Outcome::AlreadyThere("user scope".into()));
}

#[test]
fn a_client_with_another_server_is_not_told_to_restart() {
    let home = temp_dir("only-other");
    std::fs::create_dir_all(home.join(".cursor")).unwrap();
    std::fs::write(
        home.join(".cursor/mcp.json"),
        "{\"mcpServers\": {\"exograph\": {\"command\": \"/old\"}}}",
    )
    .unwrap();
    let env = InitEnv {
        clients: Some(Env {
            home: home.clone(),
            path: None,
            claude_dir: None,
        }),
        exe: PathBuf::from("/opt/bin/exograph"),
        cwd: home.clone(),
        login: Some("dan".to_string()),
    };
    let report = init(&options(&home.join("root")), &env, &mut NoRunner).unwrap();
    let line = format!(
        "  Cursor          already has a server named exograph, left as it is ({})\n      It runs: /old\n      To replace it, remove",
        home.join(".cursor/mcp.json").display()
    );
    assert!(report.text.contains(&line), "{}", report.text);
    assert!(
        report.text.contains("\nNo client was registered. "),
        "{}",
        report.text
    );
    assert!(!report.failed);
}

#[test]
fn the_launch_line_and_its_quoting() {
    let launch = Launch::serve(
        Path::new("/opt/my apps/exograph"),
        Path::new("/home/a/it's"),
        "cursor",
        "alice",
    );
    assert_eq!(
        launch.shell_line(),
        "'/opt/my apps/exograph' serve --root '/home/a/it'\\''s' --as agent:cursor --for person:alice"
    );
    for (word, quoted) in [
        ("", "''"),
        ("a-b_c./:=@%+,9", "a-b_c./:=@%+,9"),
        ("a b", "'a b'"),
        ("$x", "'$x'"),
        ("é", "'é'"),
        ("'", "''\\'''"),
    ] {
        assert_eq!(shell_quote(word), quoted);
    }
    assert_eq!(Client::parse("codex"), Some(Client::Codex));
    assert_eq!(Client::parse("Codex"), None);
    let home = Path::new("/h");
    assert_eq!(
        clients::json_config_place(Client::ClaudeDesktop, home, "macos")
            .unwrap()
            .0,
        Path::new("/h/Library/Application Support/Claude")
    );
    assert_eq!(
        clients::json_config_place(Client::ClaudeDesktop, home, "linux")
            .unwrap()
            .0,
        Path::new("/h/.config/Claude")
    );
    assert_eq!(
        clients::json_config_place(Client::Cursor, home, "linux").unwrap(),
        (PathBuf::from("/h/.cursor"), "mcp.json")
    );
    assert!(clients::json_config_place(Client::Codex, home, "linux").is_none());
}

#[test]
fn a_clients_json_config_gets_the_server_and_keeps_the_rest() {
    let launch = Launch::serve(Path::new("/x/exograph"), Path::new("/r"), "cursor", "a");
    let entry = "\"exograph\": {\n      \"command\": \"/x/exograph\",\n      \"args\": [\n        \"serve\",\n        \"--root\",\n        \"/r\",\n        \"--as\",\n        \"agent:cursor\",\n        \"--for\",\n        \"person:a\"\n      ]\n    }";
    let empty = format!("{{\n  \"mcpServers\": {{\n    {entry}\n  }}\n}}\n");
    assert_eq!(add_server(None, &launch).unwrap().unwrap(), empty);
    assert_eq!(add_server(Some(" \n\t"), &launch).unwrap().unwrap(), empty);
    assert_eq!(add_server(Some("{}"), &launch).unwrap().unwrap(), empty);
    assert_eq!(
        add_server(
            Some("{\"b\":[1,2.50,{\"k\":null}],\"mcpServers\":{},\"a\":true}"),
            &launch
        )
        .unwrap()
        .unwrap(),
        format!(
            "{{\n  \"b\": [\n    1,\n    2.5,\n    {{\n      \"k\": null\n    }}\n  ],\n  \"mcpServers\": {{\n    {entry}\n  }},\n  \"a\": true\n}}\n"
        )
    );
    assert_eq!(
        add_server(Some("{\"mcpServers\":{\"exograph\":{}}}"), &launch),
        Ok(None)
    );
    assert_eq!(
        add_server(Some("[1]"), &launch),
        Err("the file does not hold a JSON object".to_string())
    );
    assert_eq!(
        add_server(Some("{\"mcpServers\":3}"), &launch),
        Err("mcpServers is not a JSON object".to_string())
    );
    assert_eq!(
        add_server(Some("{\"mcpServers\": {"), &launch),
        Err("not valid JSON: EOF while parsing an object at line 1 column 16".to_string())
    );
    // The result is read back as the same thing, and adding twice changes nothing.
    let once = add_server(Some("{\"k\":\"\\u00e9\\n\"}"), &launch)
        .unwrap()
        .unwrap();
    assert_eq!(add_server(Some(&once), &launch), Ok(None));
}

// ---------------------------------------------------------------------------
// The cut of an answer
// ---------------------------------------------------------------------------

fn size(value: &Value) -> usize {
    exo_json::to_vec(value).len()
}

fn object(fields: Vec<(&str, Value)>) -> Value {
    let mut map = Map::new();
    for (key, value) in fields {
        map.insert(key, value);
    }
    let mut value = Value::Object(map);
    value.sort_all_keys();
    value
}

#[test]
fn an_answer_within_the_cap_is_left_alone() {
    let mut answer = object(vec![
        ("text", Value::from("x".repeat(1000))),
        ("items", Value::Array(vec![Value::from(1u64)])),
    ]);
    let before = answer.clone();
    assert!(!fit_answer(&mut answer, ANSWER_MAX_BYTES));
    assert_eq!(answer, before);
}

#[test]
fn long_content_is_shortened_and_marked() {
    let line = |n: usize| {
        object(vec![
            ("path", Value::from("p".repeat(300))),
            ("text", Value::from("é".repeat(n))),
        ])
    };
    let mut answer = object(vec![(
        "results",
        Value::Array(vec![line(100_000), line(50), line(90_000)]),
    )]);
    assert!(fit_answer(&mut answer, 4096));
    assert!(size(&answer) <= 4096, "{}", size(&answer));
    let results = answer.get("results").unwrap().as_array().unwrap();
    assert_eq!(results.len(), 3);
    assert_eq!(results[0].get("cut"), Some(&Value::Bool(true)));
    assert_eq!(results[1].get("cut"), None);
    assert_eq!(results[1].get("text").unwrap().as_str().unwrap().len(), 100);
    // Locations are never touched, and both long texts end at the same length.
    assert_eq!(results[0].get("path").unwrap().as_str().unwrap().len(), 300);
    let kept = results[0].get("text").unwrap().as_str().unwrap().len();
    assert_eq!(
        results[2].get("text").unwrap().as_str().unwrap().len(),
        kept
    );
    assert!(kept >= 256);
    assert_eq!(answer.get("cut"), None);
}

#[test]
fn a_long_list_loses_its_tail() {
    let mut items = Vec::new();
    for i in 0..2000u64 {
        items.push(object(vec![
            ("path", Value::from(format!("src/file-{i}.rs"))),
            ("line", Value::from(i)),
        ]));
    }
    let mut answer = object(vec![
        ("results", Value::Array(items)),
        (
            "short",
            Value::Array(vec![Value::from(1u64), Value::from(2u64)]),
        ),
    ]);
    assert!(fit_answer(&mut answer, 10_000));
    assert!(size(&answer) <= 10_000);
    assert_eq!(answer.get("cut"), Some(&Value::Bool(true)));
    let left = answer.get("results").unwrap().as_array().unwrap();
    assert!(left.len() > 100 && left.len() < 2000, "{}", left.len());
    assert_eq!(left[0].get("path").unwrap().as_str(), Some("src/file-0.rs"));
    assert_eq!(answer.get("short").unwrap().as_array().unwrap().len(), 2);
    // The keys are still in order.
    let mut sorted = answer.clone();
    sorted.sort_all_keys();
    assert_eq!(exo_json::to_string(&sorted), exo_json::to_string(&answer));
}

#[test]
fn the_last_guard_cuts_other_strings_and_nested_lists() {
    let mut children = Vec::new();
    for i in 0..500u64 {
        children.push(object(vec![
            ("node", Value::from(format!("n{i}"))),
            ("title", Value::from("t".repeat(200))),
        ]));
    }
    let mut answer = object(vec![(
        "tree",
        object(vec![
            ("children", Value::Array(children)),
            ("summary", Value::from("s".repeat(50_000))),
        ]),
    )]);
    assert!(fit_answer(&mut answer, 20_000));
    assert!(size(&answer) <= 20_000, "{}", size(&answer));
    assert_eq!(answer.get("cut"), Some(&Value::Bool(true)));
    let tree = answer.get("tree").unwrap();
    assert_eq!(tree.get("cut"), Some(&Value::Bool(true)));
    assert_eq!(tree.get("summary").unwrap().as_str().unwrap().len(), 256);

    // What cannot be cut is left over the cap for the caller to refuse.
    let mut stuck = object(vec![("path", Value::from("p".repeat(5000)))]);
    assert!(!fit_answer(&mut stuck, 1000));
    assert!(size(&stuck) > 1000);
    // Nothing panics on values that are not objects, or are nested deep.
    let mut deep = Value::from("x".repeat(3000));
    for _ in 0..300 {
        deep = Value::Array(vec![deep, Value::Null]);
    }
    let _ = fit_answer(&mut deep, 100);
    let mut plain = Value::from("x".repeat(3000));
    assert!(!fit_answer(&mut plain, 100));
}

// ---------------------------------------------------------------------------
// The tools and the stdio server
// ---------------------------------------------------------------------------

/// A root made by `init` for `dan`, with the given `--repo` values.
pub(crate) fn new_root(repos: &[&str]) -> PathBuf {
    let home = temp_dir("root");
    let root = home.join("root");
    let mut wanted = options(&root);
    wanted.no_clients = true;
    for repo in repos {
        wanted.repos.push(repo.to_string());
    }
    init(&wanted, &init_env(&home), &mut NoRunner).unwrap();
    root
}

fn json(text: &str) -> Value {
    exo_json::parse(text).unwrap()
}

/// `{version}` stands for [`VERSION`].
const DAN_STATUS: &str = "{\n  \"repos\": [],\n  \"server\": {\n    \"agent\": \"claude-code\",\n    \"chain\": [\n      \"person:dan\",\n      \"agent:claude-code\"\n    ],\n    \"identity_trust\": \"local\",\n    \"principal\": \"dan\",\n    \"role\": \"reader\",\n    \"schema\": 1,\n    \"vaults\": [\n      \"agent/claude-code\",\n      \"agent/claude-desktop\",\n      \"agent/codex\",\n      \"agent/cursor\",\n      \"org\",\n      \"person/dan\"\n    ],\n    \"version\": \"{version}\",\n    \"write_vaults\": [\n      \"person/dan\",\n      \"org\"\n    ]\n  },\n  \"totals\": {\n    \"behind\": 0,\n    \"max_lag_seconds\": 0,\n    \"repos\": 0\n  },\n  \"vault\": {\n    \"defects\": 0,\n    \"drifted\": 0,\n    \"lines\": 0,\n    \"notes\": 0,\n    \"rejected_authors\": 0,\n    \"skipped\": {\n      \"oversize\": 0,\n      \"unreadable\": 0\n    }\n  }\n}\n";

fn dan_status() -> String {
    DAN_STATUS.replace("{version}", VERSION)
}

#[test]
fn call_status_prints_what_the_reference_prints() {
    let root = new_root(&[]);
    let shown = root.display().to_string();
    // The text below is the reference binary's output for the same root and flags.
    let ran = run(&[
        "call",
        "--root",
        &shown,
        "--as",
        "agent:claude-code",
        "--for",
        "person:dan",
        "status",
    ]);
    assert_eq!((ran.code, ran.err.as_str()), (EXIT_OK, ""));
    assert_eq!(ran.out, dan_status());

    let ran = run(&[
        "call",
        "--root",
        &shown,
        "--as",
        "agent:claude-code",
        "--for",
        "person:dan",
        "status",
        "{\"verbosity\":\"detailed\"}",
    ]);
    let detailed = json(&ran.out);
    let author = detailed.get("author").unwrap();
    assert_eq!(
        author.get("actor").unwrap().as_str(),
        Some("agent:claude-code")
    );
    assert_eq!(author.get("id").unwrap().as_str(), Some("1fbf4c9d"));
    assert_eq!(author.get("kind").unwrap().as_str(), Some("ai"));
    assert_eq!(author.get("origin").unwrap().as_str(), Some("record"));

    // No caller: nothing is reached, and no author.
    let ran = run(&[
        "call",
        "--root",
        &shown,
        "status",
        "{\"verbosity\":\"detailed\"}",
    ]);
    let bare = json(&ran.out);
    assert_eq!(bare.get("author"), None);
    assert_eq!(
        bare.pointer("/server/vaults")
            .unwrap()
            .as_array()
            .unwrap()
            .len(),
        0
    );
    assert_eq!(bare.pointer("/server/agent"), None);
    assert_eq!(files_under(&root), vec!["exograph.toml"]);
}

#[test]
fn status_lists_the_repositories_that_are_not_indexed() {
    let root = new_root(&["https://github.com/c/d.git", "https://github.com/a/b.git"]);
    let shown = root.display().to_string();
    let ran = run(&["call", "--root", &shown, "status"]);
    let all = json(&ran.out);
    assert_eq!(
        exo_json::to_string(all.get("repos").unwrap()),
        "[{\"lag_seconds\":null,\"ref\":\"HEAD\",\"repo\":\"github.com/a/b\"},{\"lag_seconds\":null,\"ref\":\"HEAD\",\"repo\":\"github.com/c/d\"}]"
    );
    assert_eq!(
        exo_json::to_string(all.get("totals").unwrap()),
        "{\"behind\":2,\"max_lag_seconds\":0,\"repos\":2}"
    );
    let ran = run(&[
        "call",
        "--root",
        &shown,
        "status",
        "{\"repo\":[\"github.com/c/*\"]}",
    ]);
    let one = json(&ran.out);
    assert_eq!(one.get("repos").unwrap().as_array().unwrap().len(), 1);
    assert_eq!(
        exo_json::to_string(one.get("totals").unwrap()),
        "{\"behind\":2,\"max_lag_seconds\":0,\"repos\":2}"
    );
    let ran = run(&[
        "call",
        "--root",
        &shown,
        "status",
        "{\"repo\":[\"github.com/x/y\"]}",
    ]);
    assert_eq!(
        (ran.code, ran.err.as_str()),
        (
            EXIT_FAILED,
            "exograph: no such repository: github.com/x/y\n"
        )
    );
    assert_eq!(
        ran.out,
        "{\n  \"error\": {\n    \"code\": \"not_found\",\n    \"message\": \"no such repository: github.com/x/y\"\n  }\n}\n"
    );
    assert!(crate::status::repo_glob_match("a/*/c", "a/b/c"));
    assert!(crate::status::repo_glob_match("*h*/b*", "github.com/b"));
    assert!(!crate::status::repo_glob_match("a/*", "a/b/c"));
    assert!(!crate::status::repo_glob_match("a/b", "a/c"));
}

#[test]
fn call_checks_the_name_the_shape_and_the_arguments() {
    let root = new_root(&[]);
    let shown = root.display().to_string();
    let cases: Vec<(Vec<&str>, &str)> = vec![
        (
            vec!["nosuch"],
            "exograph: tool: no tool named \"nosuch\"; the tools are search, read, symbol, map, history, links, note_append, status\n",
        ),
        (
            vec!["nosuch", "[]"],
            "exograph: tool: no tool named \"nosuch\"; the tools are search, read, symbol, map, history, links, note_append, status\n",
        ),
        (
            vec!["status", "[]"],
            "exograph: arguments: tool arguments must be a JSON object\n",
        ),
        (
            vec!["status", "3"],
            "exograph: arguments: tool arguments must be a JSON object\n",
        ),
        (
            vec!["search", "{\"query\":\"x\"}"],
            "exograph: the search tool is not built into this exograph binary yet: this build answers status and nothing else\n",
        ),
    ];
    for (args, expected) in cases {
        let mut all = vec!["call", "--root", shown.as_str()];
        for arg in &args {
            all.push(arg);
        }
        let ran = run(&all);
        assert_eq!(
            (ran.code, ran.err.as_str()),
            (EXIT_FAILED, expected),
            "{args:?}"
        );
        assert!(
            ran.out.starts_with("{\n  \"error\": {\n    \"code\": \""),
            "{}",
            ran.out
        );
    }
    let ran = run(&[
        "call",
        "--root",
        &shown,
        "note_append",
        "{\"note\":\"a\",\"observations\":[{\"category\":\"fact\",\"text\":\"t\",\"provenance\":\"inferred\"}]}",
    ]);
    let body = json(&ran.out);
    if body.pointer("/error/not_built").is_some() {
        assert_eq!(
            body.pointer("/error/code").unwrap().as_str(),
            Some("refused")
        );
        assert_eq!(
            body.pointer("/error/tool").unwrap().as_str(),
            Some("note_append")
        );
    } else {
        // The schema refused the arguments before the tool was reached.
        assert_eq!(
            body.pointer("/error/code").unwrap().as_str(),
            Some("invalid_argument")
        );
    }
    let ran = run(&["call", "--root", &shown, "--as", "person:nobody", "status"]);
    assert_eq!(ran.code, EXIT_FAILED);
    assert!(
        ran.err
            .starts_with("exograph: cannot start as person:nobody: "),
        "{}",
        ran.err
    );
    let ran = run(&["sync", "--root", &shown]);
    assert_eq!((ran.code, ran.out.as_str()), (EXIT_FAILED, ""));
    assert_eq!(
        ran.err,
        format!("exograph: {}\n", crate::run::SYNC_NOT_BUILT)
    );
}

/// A tool set that answers `read` itself and says it is the indexer: what the crate
/// that implements the tools plugs in.
struct OneTool;

impl ToolSet for OneTool {
    fn call(
        &mut self,
        name: &str,
        _args: &Map,
        _caller: Option<&exo_access::Caller>,
        _context: &exo_mcp::CallContext<'_>,
        session: &SessionInfo<'_>,
    ) -> Option<exo_mcp::ToolResult> {
        match name {
            "read" => Some(Ok(object(vec![
                ("text", Value::from("x".repeat(400_000))),
                ("b", Value::from(session.config.principal.as_str())),
                ("a", Value::from(1u64)),
            ]))),
            "history" => Some(Err(exo_mcp::ToolError::not_found(&format!(
                "no file at {}/vaults/org/x.md",
                session.root_dir.display()
            )))),
            _ => None,
        }
    }

    fn role(&self) -> &'static str {
        "indexer"
    }
}

struct OneSource;

impl ToolSource for OneSource {
    type Set = OneTool;

    fn open(&self, _root_dir: &Path, _config: &exo_config::Config) -> OneTool {
        OneTool
    }

    /// `--repo a/b` succeeds, `--repo bad/x` reports a failed repository, any other
    /// repository stops the run; `fetch` adds a note.
    fn sync(
        &self,
        root_dir: &Path,
        _config: &exo_config::Config,
        fetch: bool,
        repo: Option<&str>,
    ) -> Option<Result<crate::SyncDone, exo_mcp::ToolError>> {
        let ok = match repo {
            Some("a/b") => true,
            Some("bad/x") => false,
            Some(other) => {
                return Some(Err(exo_mcp::ToolError::not_found(&format!(
                    "no such repository: {other}"
                ))));
            }
            None => return None,
        };
        let mut notes = Vec::new();
        if fetch {
            notes.push("no fetching here".to_string());
        }
        let report = object(vec![
            ("z", Value::from(root_dir.is_absolute())),
            ("ok", Value::Bool(ok)),
        ]);
        Some(Ok(crate::SyncDone { report, notes }))
    }
}

fn run_one_source(args: &[&str]) -> Ran {
    let mut owned = Vec::new();
    for arg in args {
        owned.push(std::ffi::OsString::from(arg));
    }
    let mut out = Vec::new();
    let mut err = Vec::new();
    let platform = Platform {
        tools: OneSource,
        runner: NoRunner,
        shutdown: NoSignals,
    };
    let code = run_main(owned, None, platform, &b""[..], &mut out, &mut err);
    Ran {
        code,
        out: String::from_utf8(out).unwrap(),
        err: String::from_utf8(err).unwrap(),
    }
}

#[test]
fn sync_goes_through_the_seam() {
    let root = new_root(&[]);
    let shown = root.display().to_string();
    let ran = run_one_source(&["sync", "--root", &shown, "--no-fetch", "--repo", "a/b"]);
    assert_eq!(
        (ran.code, ran.out.as_str(), ran.err.as_str()),
        (EXIT_OK, "{\n  \"ok\": true,\n  \"z\": true\n}\n", "")
    );
    let ran = run_one_source(&["sync", "--root", &shown, "--repo", "bad/x"]);
    assert_eq!(
        (ran.code, ran.err.as_str()),
        (EXIT_FAILED, "exograph: no fetching here\n")
    );
    assert!(ran.out.contains("\"ok\": false"), "{}", ran.out);
    let ran = run_one_source(&["sync", "--root", &shown, "--repo", "c/d"]);
    assert_eq!(
        (ran.code, ran.out.as_str(), ran.err.as_str()),
        (EXIT_FAILED, "", "exograph: no such repository: c/d\n")
    );
    // A source that answers `None` is refused as not built, as `NoTools` is.
    let ran = run_one_source(&["sync", "--root", &shown]);
    assert_eq!(
        (ran.code, ran.err),
        (
            EXIT_FAILED,
            format!("exograph: {}\n", crate::run::SYNC_NOT_BUILT)
        )
    );
    // A root that cannot be opened fails before the seam is asked.
    let ran = run_one_source(&["sync", "--root", "/no/such/root/anywhere", "--repo", "a/b"]);
    assert_eq!((ran.code, ran.out.as_str()), (EXIT_FAILED, ""));
    assert!(!ran.err.contains("no fetching"), "{}", ran.err);
}

fn lines(output: &[u8]) -> Vec<Value> {
    let mut out = Vec::new();
    for line in String::from_utf8(output.to_vec()).unwrap().lines() {
        out.push(json(line));
    }
    out
}

const INITIALIZE: &str = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-06-18\",\"capabilities\":{},\"clientInfo\":{\"name\":\"test-client\",\"version\":\"1.2\"}}}";
const INITIALIZED: &str = "{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}";

fn call_line(id: u32, tool: &str, arguments: &str) -> String {
    format!(
        "{{\"jsonrpc\":\"2.0\",\"id\":{id},\"method\":\"tools/call\",\"params\":{{\"name\":\"{tool}\",\"arguments\":{arguments}}}}}"
    )
}

#[test]
fn a_stdio_session_through_the_command() {
    let root = new_root(&[]);
    let shown = root.display().to_string();
    let input = format!(
        "{INITIALIZE}\n{INITIALIZED}\n{}\n{}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\"}",
        call_line(3, "status", "{}"),
    );
    let ran = run_with_input(
        &[
            "serve",
            "--root",
            &shown,
            "--as",
            "agent:claude-code",
            "--for",
            "person:dan",
        ],
        input.as_bytes(),
    );
    assert_eq!(ran.code, EXIT_OK);
    assert_eq!(ran.err, format!("exograph: serving {shown} as reader\n"));
    let answers = lines(ran.out.as_bytes());
    assert_eq!(answers.len(), 3);
    assert_eq!(
        answers[0]
            .pointer("/result/serverInfo/name")
            .unwrap()
            .as_str(),
        Some("exograph")
    );
    assert_eq!(
        answers[0]
            .pointer("/result/serverInfo/version")
            .unwrap()
            .as_str(),
        Some(VERSION)
    );
    assert_eq!(
        answers[0]
            .pointer("/result/protocolVersion")
            .unwrap()
            .as_str(),
        Some("2025-06-18")
    );
    assert_eq!(
        answers[1]
            .pointer("/result/tools")
            .unwrap()
            .as_array()
            .unwrap()
            .len(),
        8
    );
    let body = answers[2].pointer("/result/structuredContent").unwrap();
    assert_eq!(
        format!("{}\n", exo_json::to_string_pretty(body)),
        dan_status()
    );
}

#[test]
fn a_stdio_session_in_process() {
    let root = new_root(&[]);
    let opened = open_root(&root).unwrap();
    let caller =
        exo_access::caller_from_flags(&opened.config.org, "agent:claude-code", Some("person:dan"))
            .unwrap();
    let input = format!(
        "{INITIALIZE}\n{INITIALIZED}\n{}\n{}\n{}\n{}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\"}",
        call_line(3, "status", "{\"verbosity\":\"detailed\"}"),
        call_line(4, "links", "{\"note\":\"a\"}"),
        call_line(5, "status", "{\"nope\":1}"),
    );
    let mut output = Vec::new();
    let mut log = Vec::new();
    serve_stdio(
        &opened.dir,
        opened.config.clone(),
        Some(caller),
        Arc::new(NoTools),
        input.as_bytes(),
        &mut output,
        &mut log,
        NoSignals,
    )
    .unwrap();
    assert_eq!(
        String::from_utf8(log).unwrap(),
        format!("exograph: serving {} as reader\n", root.display())
    );
    let answers = lines(&output);
    assert_eq!(answers.len(), 5);
    assert_eq!(answers[0].get("id").unwrap().as_i64(), Some(1));
    assert_eq!(
        answers[0]
            .pointer("/result/serverInfo/name")
            .unwrap()
            .as_str(),
        Some("exograph")
    );

    let tools = answers[1]
        .pointer("/result/tools")
        .unwrap()
        .as_array()
        .unwrap();
    let mut names = Vec::new();
    for tool in tools {
        names.push(tool.get("name").unwrap().as_str().unwrap().to_string());
    }
    assert_eq!(
        names,
        vec![
            "search",
            "read",
            "symbol",
            "map",
            "history",
            "links",
            "note_append",
            "status"
        ]
    );

    // `status` is answered for real: the same body `exograph call` prints, with the
    // author of this session, whose harness is the client's name and version.
    let status = &answers[2];
    assert_eq!(
        status.pointer("/result/isError").unwrap().as_bool(),
        Some(false)
    );
    let body = status.pointer("/result/structuredContent").unwrap();
    let mut concise = body.clone();
    concise.as_object_mut().unwrap().remove("author");
    assert_eq!(
        format!("{}\n", exo_json::to_string_pretty(&concise)),
        dan_status()
    );
    assert_eq!(
        body.pointer("/author/harness").unwrap().as_str(),
        Some("test-client 1.2")
    );
    assert_eq!(
        body.pointer("/author/harness_trust").unwrap().as_str(),
        Some("client-reported")
    );
    assert_eq!(
        status
            .pointer("/result/content/0/text")
            .unwrap()
            .as_str()
            .unwrap(),
        exo_json::to_string(body)
    );

    // The other seven are refused as not built, in the error body of the contract.
    let links = &answers[3];
    assert_eq!(
        links.pointer("/result/isError").unwrap().as_bool(),
        Some(true)
    );
    assert_eq!(
        exo_json::to_string(links.pointer("/result/structuredContent").unwrap()),
        "{\"error\":{\"code\":\"refused\",\"message\":\"the links tool is not built into this exograph binary yet: this build answers status and nothing else\",\"not_built\":true,\"tool\":\"links\"}}"
    );
    let invalid = &answers[4];
    assert_eq!(
        invalid
            .pointer("/result/structuredContent/error/code")
            .unwrap()
            .as_str(),
        Some("invalid_argument")
    );
}

/// A source that writes down when it is opened, started and stopped, and whose sets
/// are the indexer while it is started.
#[derive(Clone, Default)]
struct HookSource {
    events: Arc<Mutex<Vec<&'static str>>>,
}

impl HookSource {
    fn note(&self, event: &'static str) {
        self.events.lock().unwrap().push(event);
    }

    fn events(&self) -> Vec<&'static str> {
        self.events.lock().unwrap().clone()
    }
}

struct HookSet {
    indexer: bool,
}

impl ToolSet for HookSet {
    fn call(
        &mut self,
        _name: &str,
        _args: &Map,
        _caller: Option<&exo_access::Caller>,
        _context: &exo_mcp::CallContext<'_>,
        _session: &SessionInfo<'_>,
    ) -> Option<exo_mcp::ToolResult> {
        None
    }

    fn role(&self) -> &'static str {
        if self.indexer { "indexer" } else { "reader" }
    }
}

impl ToolSource for HookSource {
    type Set = HookSet;

    fn open(&self, _root_dir: &Path, _config: &exo_config::Config) -> HookSet {
        self.note("open");
        let mut running = false;
        for event in self.events() {
            match event {
                "start" => running = true,
                "stop" => running = false,
                _ => {}
            }
        }
        HookSet { indexer: running }
    }

    fn start_serving(
        &self,
        _root_dir: &Path,
        _config: &exo_config::Config,
        _follow: &Arc<crate::Follow>,
    ) {
        self.note("start");
    }

    fn stop_serving(&self) {
        self.note("stop");
    }

    fn end_writes(&self, _root_dir: &Path, _config: &exo_config::Config) {
        self.note("end writes");
    }
}

/// Stops a server as soon as it starts.
struct StopAtOnce;

impl Shutdown for StopAtOnce {
    fn wait(&mut self) -> Option<String> {
        Some("SIGTERM".to_string())
    }
}

#[test]
fn a_server_starts_the_sources_background_work_first_and_stops_it_last() {
    let root = new_root(&[]);
    let opened = open_root(&root).unwrap();
    let shown = root.display().to_string();

    // stdio: started before the session opens, so the session knows its role.
    let source = HookSource::default();
    let input = format!(
        "{INITIALIZE}\n{INITIALIZED}\n{}\n",
        call_line(2, "status", "{}")
    );
    let mut output = Vec::new();
    let mut log = Vec::new();
    serve_stdio(
        &opened.dir,
        opened.config.clone(),
        None,
        Arc::new(source.clone()),
        input.as_bytes(),
        &mut output,
        &mut log,
        NoSignals,
    )
    .unwrap();
    assert_eq!(source.events(), vec!["start", "open", "stop"]);
    assert_eq!(
        String::from_utf8(log).unwrap(),
        format!("exograph: serving {shown} as indexer\n")
    );
    let answers = lines(&output);
    assert_eq!(
        answers[1]
            .pointer("/result/structuredContent/server/role")
            .unwrap()
            .as_str(),
        Some("indexer")
    );

    // A one-shot `call` never starts it.
    let source = HookSource::default();
    let platform = Platform {
        tools: source.clone(),
        runner: NoRunner,
        shutdown: NoSignals,
    };
    let mut out = Vec::new();
    let mut err = Vec::new();
    let args = vec![
        std::ffi::OsString::from("call"),
        "--root".into(),
        shown.clone().into(),
        "status".into(),
    ];
    assert_eq!(
        run_main(args, None, platform, &b""[..], &mut out, &mut err),
        EXIT_OK
    );
    assert_eq!(source.events(), vec!["open"]);
    assert!(
        String::from_utf8(out)
            .unwrap()
            .contains("\"role\": \"reader\"")
    );

    // HTTP: started when it starts to serve, stopped when it is over.
    let source = HookSource::default();
    let log = Lines::default();
    let server = HttpServer::bind(
        &opened.dir,
        &opened.config,
        "127.0.0.1:0",
        false,
        &[],
        source.clone(),
        log.clone(),
    )
    .unwrap();
    assert_eq!(
        source.events(),
        Vec::<&str>::new(),
        "nothing starts before it serves"
    );
    server.run(StopAtOnce);
    let events = source.events();
    assert_eq!(events.first(), Some(&"start"));
    assert_eq!(events.last(), Some(&"stop"));
    let said = log.0.lock().unwrap().clone();
    assert!(
        said[0].starts_with(&format!(
            "serving {shown} as indexer over HTTP at http://127.0.0.1:"
        )),
        "{said:?}"
    );
}

/// Input that stays open: a read blocks until the test sends something, or drops it.
struct OpenInput(std::sync::mpsc::Receiver<Vec<u8>>);

impl Read for OpenInput {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let Ok(bytes) = self.0.recv() else {
            return Ok(0);
        };
        buf[..bytes.len()].copy_from_slice(&bytes);
        Ok(bytes.len())
    }
}

/// Stops a server when the test says so, and tells it when the process would end.
struct StopWhenTold {
    told: std::sync::mpsc::Receiver<()>,
    ended: std::sync::mpsc::Sender<()>,
}

impl Shutdown for StopWhenTold {
    fn wait(&mut self) -> Option<String> {
        self.told.recv().ok().map(|()| "SIGTERM".to_string())
    }

    fn exit(&self) {
        let _ = self.ended.send(());
    }
}

/// A server that waits for input is ended by the thread that was told to stop. One that
/// handles a message finishes it, reads no more, and returns.
#[test]
fn a_stop_ends_a_stdio_server_that_waits_for_input_and_one_that_works() {
    let root = new_root(&[]);
    let opened = open_root(&root).unwrap();
    let patience = std::time::Duration::from_secs(20);
    for busy in [false, true] {
        let (say, input) = std::sync::mpsc::channel();
        let (tell, told) = std::sync::mpsc::channel();
        let (ended, exits) = std::sync::mpsc::channel();
        let (answer, answers) = std::sync::mpsc::channel();
        let (go, wait) = std::sync::mpsc::channel::<()>();
        let source = HookSource::default();
        let (dir, config, tools) = (
            opened.dir.clone(),
            opened.config.clone(),
            Arc::new(source.clone()),
        );
        let serving = std::thread::spawn(move || {
            let mut output = HeldOutput {
                answer,
                wait,
                hold: busy,
            };
            serve_stdio(
                &dir,
                config,
                None,
                tools,
                OpenInput(input),
                &mut output,
                &mut Vec::new(),
                StopWhenTold { told, ended },
            )
        });
        say.send(format!("{INITIALIZE}\n").into_bytes()).unwrap();
        answers.recv_timeout(patience).unwrap();
        if !busy {
            // Until the server waits for the next message.
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
        tell.send(()).unwrap();
        if busy {
            assert!(
                exits
                    .recv_timeout(std::time::Duration::from_millis(100))
                    .is_err(),
                "it still works"
            );
            go.send(()).unwrap();
            // Its next read finds the stop, or, if that came late, the end of the input.
            drop(say);
            serving.join().unwrap().unwrap();
            assert!(exits.try_recv().is_err(), "it ends by returning");
        } else {
            exits.recv_timeout(patience).unwrap();
            drop(say);
            serving.join().unwrap().unwrap();
        }
        assert_eq!(source.events()[..3], ["start", "open", "stop"], "{busy}");
    }
}

/// After the grace what the server still does is left behind: writes are closed, then the
/// background work ends, then the process.
#[test]
fn a_stdio_server_whose_work_outlasts_the_grace_is_ended_all_the_same() {
    let root = new_root(&[]);
    let opened = open_root(&root).unwrap();
    let patience = std::time::Duration::from_secs(20);
    let (say, input) = std::sync::mpsc::channel();
    let (tell, told) = std::sync::mpsc::channel();
    let (ended, exits) = std::sync::mpsc::channel();
    let (answer, answers) = std::sync::mpsc::channel();
    let (go, wait) = std::sync::mpsc::channel::<()>();
    let source = HookSource::default();
    let tools = Arc::new(source.clone());
    let (dir, config) = (opened.dir.clone(), opened.config.clone());
    let serving = std::thread::spawn(move || {
        let mut output = HeldOutput {
            answer,
            wait,
            hold: true,
        };
        let grace = std::time::Duration::from_millis(20);
        crate::serve::serve_stdio_within(
            &dir,
            config,
            None,
            tools,
            OpenInput(input),
            &mut output,
            &mut Vec::new(),
            StopWhenTold { told, ended },
            grace,
        )
    });
    say.send(format!("{INITIALIZE}\n").into_bytes()).unwrap();
    answers.recv_timeout(patience).unwrap();
    tell.send(()).unwrap();
    exits.recv_timeout(patience).unwrap();
    assert_eq!(source.events(), ["start", "open", "end writes", "stop"]);
    go.send(()).unwrap();
    serving.join().unwrap().unwrap();
}

/// The input may close, or a message that outlasted the grace be done, while the thread
/// that stops the server still ends the background work: the server must not return, and
/// so end the process, before that is done.
#[test]
fn a_stdio_server_that_is_over_during_a_stop_waits_for_the_stop() {
    /// Its background work takes until the test lets it end.
    struct Slow {
        inner: HookSource,
        stopping: Mutex<std::sync::mpsc::Sender<()>>,
        go: Mutex<std::sync::mpsc::Receiver<()>>,
    }
    impl ToolSource for Slow {
        type Set = HookSet;

        fn open(&self, root_dir: &Path, config: &exo_config::Config) -> HookSet {
            self.inner.open(root_dir, config)
        }

        fn stop_serving(&self) {
            // The server's own thread finds the work ended already.
            if self.stopping.lock().unwrap().send(()).is_ok()
                && self.inner.events().last() == Some(&"open")
            {
                let _ = self.go.lock().unwrap().recv();
                self.inner.stop_serving();
            }
        }
    }
    let root = new_root(&[]);
    let opened = open_root(&root).unwrap();
    let patience = std::time::Duration::from_secs(20);
    for busy in [false, true] {
        let (say, input) = std::sync::mpsc::channel();
        let (tell, told) = std::sync::mpsc::channel();
        let (ended, exits) = std::sync::mpsc::channel();
        let (answer, answers) = std::sync::mpsc::channel();
        let (held, wait) = std::sync::mpsc::channel::<()>();
        let (stops, stopping) = std::sync::mpsc::channel();
        let (go, gone) = std::sync::mpsc::channel();
        let source = Arc::new(Slow {
            inner: HookSource::default(),
            stopping: Mutex::new(stops),
            go: Mutex::new(gone),
        });
        let (dir, config) = (opened.dir.clone(), opened.config.clone());
        let serving = std::thread::spawn(move || {
            let mut output = HeldOutput {
                answer,
                wait,
                hold: busy,
            };
            let grace = if busy {
                std::time::Duration::from_millis(20)
            } else {
                patience
            };
            crate::serve::serve_stdio_within(
                &dir,
                config,
                None,
                source,
                OpenInput(input),
                &mut output,
                &mut Vec::new(),
                StopWhenTold { told, ended },
                grace,
            )
        });
        say.send(format!("{INITIALIZE}\n").into_bytes()).unwrap();
        answers.recv_timeout(patience).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(100));
        tell.send(()).unwrap();
        stopping.recv_timeout(patience).unwrap();
        if busy {
            held.send(()).unwrap();
        }
        drop(say);
        std::thread::sleep(std::time::Duration::from_millis(100));
        assert!(!serving.is_finished(), "the background work has not ended");
        go.send(()).unwrap();
        serving.join().unwrap().unwrap();
        exits.recv_timeout(patience).unwrap();
    }
}

/// Output whose first line, once passed on, is held back until the test lets it go.
struct HeldOutput {
    answer: std::sync::mpsc::Sender<()>,
    wait: std::sync::mpsc::Receiver<()>,
    hold: bool,
}

impl Write for HeldOutput {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        let _ = self.answer.send(());
        if self.hold {
            let _ = self.wait.recv();
        }
        Ok(bytes.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

#[test]
fn a_tools_crate_plugs_in_through_the_seam() {
    let root = new_root(&[]);
    let opened = open_root(&root).unwrap();
    let input = format!(
        "{INITIALIZE}\n{INITIALIZED}\n{}\n{}\n{}\n{}\n",
        call_line(2, "read", "{\"note\":\"a\"}"),
        call_line(3, "status", "{}"),
        call_line(4, "history", "{\"repo\":\"a/b\",\"path\":\"x\"}"),
        call_line(5, "map", "{}"),
    );
    let mut output = Vec::new();
    let mut log = Vec::new();
    serve_stdio(
        &opened.dir,
        opened.config.clone(),
        None,
        Arc::new(OneSource),
        input.as_bytes(),
        &mut output,
        &mut log,
        NoSignals,
    )
    .unwrap();
    assert_eq!(
        String::from_utf8(log).unwrap(),
        format!("exograph: serving {} as indexer\n", root.display())
    );
    let answers = lines(&output);
    assert_eq!(answers.len(), 5);
    // The set's own answer, sorted and cut to 256 KiB by this crate.
    let read = answers[1].pointer("/result/structuredContent").unwrap();
    assert_eq!(read.get("cut"), Some(&Value::Bool(true)));
    assert_eq!(read.get("b").unwrap().as_str(), Some("dan"));
    assert!(size(read) <= ANSWER_MAX_BYTES);
    assert!(size(read) > ANSWER_MAX_BYTES - 64);
    let keys: Vec<&str> = read.as_object().unwrap().keys().collect();
    assert_eq!(keys, vec!["a", "b", "cut", "text"]);
    // `status` falls through to this crate, with the set's role.
    assert_eq!(
        answers[2]
            .pointer("/result/structuredContent/server/role")
            .unwrap()
            .as_str(),
        Some("indexer")
    );
    // An error does not say where the root is.
    let failed = answers[3]
        .pointer("/result/structuredContent/error")
        .unwrap();
    if failed.get("code").unwrap().as_str() == Some("not_found") {
        assert_eq!(
            failed.get("message").unwrap().as_str(),
            Some("no file at <root>/vaults/org/x.md")
        );
    }
    assert_eq!(
        answers[4].pointer("/result/structuredContent/error/not_built"),
        Some(&Value::Bool(true))
    );
}

#[test]
fn a_client_that_opens_with_a_notification_ends_the_session() {
    let root = new_root(&[]);
    let shown = root.display().to_string();
    let ran = run_with_input(
        &["serve", "--root", &shown],
        format!("{INITIALIZED}\n").as_bytes(),
    );
    assert_eq!((ran.code, ran.out.as_str()), (EXIT_FAILED, ""));
    assert_eq!(
        ran.err,
        format!(
            "exograph: serving {shown} as reader\nexograph: internal: the MCP handshake failed: expect initialized request, but received the notification \"notifications/initialized\"\n"
        )
    );
    // The end of input before anything was said is the ordinary end.
    let ran = run_with_input(&["serve", "--root", &shown], b"");
    assert_eq!((ran.code, ran.out.as_str()), (EXIT_OK, ""));
    let ran = run_with_input(&["serve", "--root", &shown, "--agent", "ghost"], b"");
    assert_eq!(ran.code, EXIT_FAILED);
    assert!(
        ran.err
            .starts_with("exograph: cannot start as agent:ghost: "),
        "{}",
        ran.err
    );
}

// ---------------------------------------------------------------------------
// Credentials and the HTTP server
// ---------------------------------------------------------------------------

#[test]
fn credentials_are_issued_listed_and_revoked() {
    let root = new_root(&[]);
    let shown = root.display().to_string();
    let ran = run(&["credential", "list", "--root", &shown]);
    assert_eq!(
        (ran.code, ran.out.as_str(), ran.err.as_str()),
        (EXIT_OK, "[]\n", "")
    );

    let ran = run(&[
        "credential",
        "issue",
        "--root",
        &shown,
        "--as",
        "agent:cursor",
        "--for",
        "person:dan",
        "--expires",
        "1h",
    ]);
    assert_eq!(ran.code, EXIT_OK);
    assert_eq!(
        ran.err,
        "exograph: the token is shown once; the root keeps only its SHA-256\n"
    );
    let issued = json(&ran.out);
    let keys: Vec<&str> = issued.as_object().unwrap().keys().collect();
    assert_eq!(
        keys,
        vec![
            "chain", "created", "expires", "id", "parent", "ref", "revoked", "state", "token"
        ]
    );
    let id = issued.get("id").unwrap().as_str().unwrap().to_string();
    let token = issued.get("token").unwrap().as_str().unwrap();
    assert_eq!(id.len(), 12);
    assert!(
        token.starts_with(&format!("exg_{id}_")) && token.len() == 81,
        "{token}"
    );
    assert_eq!(
        exo_json::to_string(issued.get("chain").unwrap()),
        "[\"person:dan\",\"agent:cursor\"]"
    );
    assert_eq!(issued.get("state").unwrap().as_str(), Some("live"));
    assert!(issued.get("revoked").unwrap().is_null() && issued.get("parent").unwrap().is_null());
    assert!(
        issued
            .get("expires")
            .unwrap()
            .as_str()
            .unwrap()
            .ends_with('Z')
    );
    // The file does not hold the token.
    let stored =
        std::fs::read_to_string(root.join("credentials").join(format!("{id}.json"))).unwrap();
    assert!(!stored.contains(token) && !stored.contains(&token[17..]));

    let ran = run(&["credential", "list", "--root", &shown]);
    let listed = json(&ran.out);
    assert_eq!(listed.as_array().unwrap().len(), 1);
    assert_eq!(listed.pointer("/0/id").unwrap().as_str(), Some(id.as_str()));
    assert_eq!(listed.pointer("/0/token"), None);

    let ran = run(&["credential", "revoke", "--root", &shown, &id]);
    assert_eq!(ran.code, EXIT_OK);
    let revoked = json(&ran.out);
    assert_eq!(revoked.get("state").unwrap().as_str(), Some("revoked"));
    assert!(revoked.get("revoked").unwrap().is_string());

    let cases: Vec<(Vec<&str>, &str)> = vec![
        (
            vec!["credential", "revoke", "--root", &shown, "0123456789ab"],
            "exograph: no credential \"0123456789ab\"\n",
        ),
        (
            vec![
                "credential",
                "issue",
                "--root",
                &shown,
                "--as",
                "person:dan",
                "--expires",
                "5x",
            ],
            "exograph: expires: ",
        ),
        (
            vec![
                "credential",
                "issue",
                "--root",
                &shown,
                "--as",
                "person:nobody",
            ],
            "exograph: cannot start as person:nobody: ",
        ),
    ];
    for (args, start) in cases {
        let ran = run(&args);
        assert_eq!((ran.code, ran.out.as_str()), (EXIT_FAILED, ""), "{args:?}");
        assert!(ran.err.starts_with(start), "{args:?}: {}", ran.err);
    }
}

#[derive(Clone, Default)]
struct Lines(Arc<Mutex<Vec<String>>>);

impl Log for Lines {
    fn line(&self, text: &str) {
        self.0.lock().unwrap().push(text.to_string());
    }
}

/// What the test's "signal" is: the server stops when the test says so.
struct WhenTold(std::sync::mpsc::Receiver<()>);

impl Shutdown for WhenTold {
    fn wait(&mut self) -> Option<String> {
        match self.0.recv() {
            Ok(()) => Some("SIGTERM".to_string()),
            Err(_) => None,
        }
    }
}

struct Reply {
    status: u16,
    head: String,
    body: String,
}

impl Reply {
    fn header(&self, name: &str) -> Option<String> {
        for line in self.head.lines() {
            if let Some((key, value)) = line.split_once(':') {
                if key.eq_ignore_ascii_case(name) {
                    return Some(value.trim().to_string());
                }
            }
        }
        None
    }

    /// The JSON-RPC message of the answer: the body, or the `data:` of its one event.
    fn message(&self) -> Value {
        for line in self.body.lines() {
            if let Some(data) = line.strip_prefix("data:") {
                if data.trim().starts_with('{') {
                    return json(data.trim());
                }
            }
        }
        let start = self.body.find('{').unwrap();
        let end = self.body.rfind('}').unwrap();
        json(&self.body[start..=end])
    }
}

fn http(addr: std::net::SocketAddr, method: &str, headers: &[(&str, &str)], body: &str) -> Reply {
    let mut stream = std::net::TcpStream::connect(addr).unwrap();
    stream
        .set_read_timeout(Some(std::time::Duration::from_secs(20)))
        .unwrap();
    let mut request = format!("{method} /mcp HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n");
    for (name, value) in headers {
        request.push_str(&format!("{name}: {value}\r\n"));
    }
    if method == "POST" {
        request.push_str(&format!("Content-Length: {}\r\n", body.len()));
    }
    request.push_str("\r\n");
    request.push_str(body);
    stream.write_all(request.as_bytes()).unwrap();
    let mut bytes = Vec::new();
    let _ = stream.read_to_end(&mut bytes);
    let text = String::from_utf8_lossy(&bytes).into_owned();
    let (head, body) = match text.split_once("\r\n\r\n") {
        Some((head, body)) => (head.to_string(), body.to_string()),
        None => (text.clone(), String::new()),
    };
    let status = head.split(' ').nth(1).unwrap_or("0").parse().unwrap_or(0);
    Reply { status, head, body }
}

#[test]
fn an_http_session_on_loopback_with_a_credential() {
    let root = new_root(&[]);
    let opened = open_root(&root).unwrap();
    let issued = credential::issue(
        &mut DirStore::new(&opened.dir),
        &mut OsRandom,
        &opened.config.org,
        Chain::parse("person:dan > agent:claude-code").unwrap(),
        None,
        crate::serve::now_unix(),
    )
    .unwrap();
    let log = Lines::default();
    let server = HttpServer::bind(
        &opened.dir,
        &opened.config,
        "127.0.0.1:0",
        false,
        &[],
        NoTools,
        log.clone(),
    )
    .unwrap();
    let addr = server.local_addr();
    assert!(addr.ip().is_loopback() && addr.port() != 0);
    let (tell, told) = std::sync::mpsc::channel();
    let serving = std::thread::spawn(move || server.run(WhenTold(told)));

    let auth = format!("Bearer {}", issued.token);
    let common = [
        ("Authorization", auth.as_str()),
        ("Accept", "application/json, text/event-stream"),
        ("Content-Type", "application/json"),
    ];
    // Without a token, and with a wrong one, nothing is served.
    let refused = http(addr, "POST", &common[1..], INITIALIZE);
    assert_eq!(refused.status, 401, "{}", refused.head);
    let wrong = format!("Bearer exg_{}_{}", issued.credential.id, "0".repeat(64));
    let refused = http(
        addr,
        "POST",
        &[("Authorization", wrong.as_str()), common[1], common[2]],
        INITIALIZE,
    );
    assert_eq!(refused.status, 401, "{}", refused.head);

    let opened_session = http(addr, "POST", &common, INITIALIZE);
    assert_eq!(
        opened_session.status, 200,
        "{}\n{}",
        opened_session.head, opened_session.body
    );
    assert_eq!(
        opened_session
            .message()
            .pointer("/result/serverInfo/name")
            .unwrap()
            .as_str(),
        Some("exograph")
    );
    let session = opened_session.header("mcp-session-id").unwrap();
    let mut with_session = common.to_vec();
    with_session.push(("Mcp-Session-Id", session.as_str()));
    assert_eq!(http(addr, "POST", &with_session, INITIALIZED).status, 202);

    let listed = http(
        addr,
        "POST",
        &with_session,
        "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\"}",
    );
    assert_eq!(listed.status, 200);
    assert_eq!(
        listed
            .message()
            .pointer("/result/tools")
            .unwrap()
            .as_array()
            .unwrap()
            .len(),
        8
    );

    let status = http(
        addr,
        "POST",
        &with_session,
        &call_line(3, "status", "{\"verbosity\":\"detailed\"}"),
    );
    assert_eq!(status.status, 200, "{}", status.body);
    let message = status.message();
    let body = message.pointer("/result/structuredContent").unwrap();
    assert_eq!(
        body.pointer("/server/principal").unwrap().as_str(),
        Some("dan")
    );
    assert_eq!(
        body.pointer("/server/agent").unwrap().as_str(),
        Some("claude-code")
    );
    assert_eq!(
        body.pointer("/server/identity_trust").unwrap().as_str(),
        Some("credential")
    );
    assert_eq!(
        exo_json::to_string(body.pointer("/server/write_vaults").unwrap()),
        "[\"person/dan\",\"org\"]"
    );
    assert_eq!(
        body.pointer("/author/identity_trust").unwrap().as_str(),
        Some("credential")
    );

    let search = http(
        addr,
        "POST",
        &with_session,
        &call_line(4, "search", "{\"query\":\"x\"}"),
    );
    let message = search.message();
    assert_eq!(
        message.pointer("/result/isError").unwrap().as_bool(),
        Some(true)
    );
    assert_eq!(
        message.pointer("/result/structuredContent/error/not_built"),
        Some(&Value::Bool(true))
    );

    // A revoked credential is refused from the next request on.
    credential::revoke(
        &mut DirStore::new(&opened.dir),
        &issued.credential.id,
        crate::serve::now_unix(),
    )
    .unwrap();
    let after = http(addr, "POST", &with_session, &call_line(5, "status", "{}"));
    assert_eq!(after.status, 401, "{}", after.head);

    tell.send(()).unwrap();
    serving.join().unwrap();
    assert!(
        std::net::TcpStream::connect(addr).is_err()
            || http(addr, "POST", &common, INITIALIZE).status != 200
    );
    let lines = log.0.lock().unwrap().clone();
    assert_eq!(
        lines[0],
        format!(
            "serving {} as reader over HTTP at http://{addr}/mcp",
            root.display()
        )
    );
    assert!(
        lines.contains(&"SIGTERM: stopping".to_string()),
        "{lines:?}"
    );
    for line in &lines {
        assert!(!line.contains(&issued.token), "{line}");
    }
}

#[test]
fn what_cannot_be_served_over_http_is_refused_before_anything_is_bound() {
    let root = new_root(&[]);
    let opened = open_root(&root).unwrap();
    let bind = |addr: &str, remote: bool, hosts: &[&str]| -> String {
        let mut allowed = Vec::new();
        for host in hosts {
            allowed.push(host.to_string());
        }
        match HttpServer::bind(
            &opened.dir,
            &opened.config,
            addr,
            remote,
            &allowed,
            NoTools,
            Lines::default(),
        ) {
            Ok(_) => "bound".to_string(),
            Err(e) => format!("{}: {e}", e.code()),
        }
    };
    assert_eq!(
        bind("10.0.0.1:1", false, &[]),
        "refused: 10.0.0.1:1 is not a loopback address; pass --allow-remote to serve on it, and terminate TLS in front of the server"
    );
    assert!(
        bind("nonsense", false, &[])
            .starts_with("invalid_argument: http: \"nonsense\" is not an address: ")
    );
    assert_eq!(
        bind("127.0.0.1:0", false, &["http://x/"]),
        "invalid_argument: allowed-host: \"http://x/\" is not a host name, IP address or host:port"
    );
    assert_eq!(
        bind(
            "127.0.0.1:0",
            false,
            &["a.example", "b.example:8443", "[::1]:1"]
        ),
        "bound"
    );
}
