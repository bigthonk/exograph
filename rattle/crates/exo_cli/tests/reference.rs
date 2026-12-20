//! The command line against the reference binary, byte for byte. Cargo only: this
//! file is outside `src/`, so the Rattle build never sees it, and it may start
//! programs. Every test passes without doing anything when the reference binary
//! (`<repository>/target/release/exograph`) has not been built.
//!
//! Each binary is copied to the same path inside a sandbox and run there in turn with
//! the same arguments, an empty environment, a home of its own and nothing on `PATH`.
//! What is compared: standard output, standard error, the exit code, and every file
//! under the sandbox afterwards.

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

fn reference() -> Option<PathBuf> {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../target/release/exograph");
    if path.is_file() {
        Some(path)
    } else {
        eprintln!("skipped: no reference binary at {}", path.display());
        None
    }
}

fn ours() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_exograph-skeleton"))
}

/// One thing to do in a sandbox before or between the runs.
enum Step<'a> {
    Dir(&'a str),
    File(&'a str, &'a str),
    /// The arguments; `{S}` stands for the sandbox.
    Run(&'a [&'a str]),
    /// The same, with this on standard input.
    RunWith(&'a [&'a str], &'a str),
}

struct Scenario<'a> {
    name: &'a str,
    user: &'a str,
    steps: Vec<Step<'a>>,
}

fn files_under(dir: &Path, base: &Path, out: &mut Vec<(String, Vec<u8>)>) {
    let mut entries: Vec<PathBuf> = std::fs::read_dir(dir).unwrap().map(|e| e.unwrap().path()).collect();
    entries.sort();
    for path in entries {
        let name = path.strip_prefix(base).unwrap().display().to_string();
        if name == "x" {
            continue;
        }
        if path.is_dir() {
            out.push((format!("{name}/"), Vec::new()));
            files_under(&path, base, out);
        } else {
            out.push((name, std::fs::read(&path).unwrap()));
        }
    }
}

/// Everything one binary did in the scenario, as text.
fn play(binary: &Path, sandbox: &Path, scenario: &Scenario<'_>) -> String {
    let _ = std::fs::remove_dir_all(sandbox);
    for dir in ["home", "x", "work", "emptybin"] {
        std::fs::create_dir_all(sandbox.join(dir)).unwrap();
    }
    let exe = sandbox.join("x/exograph");
    std::fs::copy(binary, &exe).unwrap();
    let shown = sandbox.display().to_string();
    let mut log = String::new();
    for step in &scenario.steps {
        let (args, input) = match step {
            Step::Dir(dir) => {
                std::fs::create_dir_all(sandbox.join(dir)).unwrap();
                continue;
            }
            Step::File(path, text) => {
                std::fs::write(sandbox.join(path), text).unwrap();
                continue;
            }
            Step::Run(args) => (*args, ""),
            Step::RunWith(args, input) => (*args, *input),
        };
        let args: Vec<String> = args.iter().map(|a| a.replace("{S}", &shown)).collect();
        let mut child = Command::new(&exe)
            .args(&args)
            .current_dir(sandbox.join("work"))
            .env_clear()
            .env("HOME", sandbox.join("home"))
            .env("PATH", sandbox.join("emptybin"))
            .env("USER", scenario.user)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        {
            use std::io::Write;
            let mut stdin = child.stdin.take().unwrap();
            let _ = stdin.write_all(input.as_bytes());
        }
        let output = child.wait_with_output().unwrap();
        log.push_str(&format!(
            "$ exograph {}\nexit: {:?}\n--- stdout\n{}--- stderr\n{}",
            args.join(" "),
            output.status.code(),
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        ));
    }
    let mut files = Vec::new();
    files_under(sandbox, sandbox, &mut files);
    for (name, bytes) in files {
        log.push_str(&format!("=== {name}\n{}", String::from_utf8_lossy(&bytes)));
    }
    log
}

/// Plays every scenario with both binaries; the number that were compared.
fn compare(group: &str, scenarios: &[Scenario<'_>]) -> usize {
    let Some(reference) = reference() else {
        return 0;
    };
    let sandbox = std::env::temp_dir().join(format!("exo_cli-ref-{}-{group}", std::process::id()));
    let sandbox = {
        std::fs::create_dir_all(&sandbox).unwrap();
        std::fs::canonicalize(&sandbox).unwrap()
    };
    for scenario in scenarios {
        let expected = play(&reference, &sandbox, scenario);
        let found = play(&ours(), &sandbox, scenario);
        assert_eq!(found, expected, "{}", scenario.name);
    }
    let _ = std::fs::remove_dir_all(&sandbox);
    scenarios.len()
}

fn one<'a>(args: &'a [&'a str]) -> Scenario<'a> {
    Scenario { name: "", user: "dan", steps: vec![Step::Run(args)] }
}

#[test]
fn help_version_and_usage_errors() {
    let cases: Vec<&[&str]> = vec![
        &["--help"],
        &["-h"],
        &["help"],
        &["--version"],
        &["-V"],
        &[],
        &["index"],
        &["credential"],
        &["credential", "mint"],
        &["credential", "--help"],
        &["credential", "issue", "--root", "/r"],
        &["credential", "revoke", "--root", "/r"],
        &["credential", "revoke", "--root", "/r", "a", "b"],
        &["credential", "list", "--root", "/r", "--expires", "1h"],
        &["serve", "--root"],
        &["serve", "--root", "/r", "--no-fetch"],
        &["serve", "--root", "/r", "extra"],
        &["serve", "--root", "/r", "--verbose"],
        &["serve", "--root", "/r", "--as", "person:a", "--agent", "x"],
        &["serve", "--root", "/r", "--for", "person:a"],
        &["serve", "--root", "/r", "--allowed-host", "a.example"],
        &["serve", "--root", "/r", "--allow-remote"],
        &["serve", "--root", "/r", "--http", "127.0.0.1:1", "--as", "person:a"],
        &["serve", "--root=/r", "--http=0.0.0.0:80", "--allow-remote=1"],
        &["sync", "--root", "/r", "--as", "person:a"],
        &["sync", "--root", "/r", "--no-fetch=1"],
        &["sync", "--root", "/r", "--no-clients"],
        &["sync", "--help"],
        &["call", "--root", "/r"],
        &["call", "--root", "/r", "a", "{}", "c"],
        &["call", "--root", "/r", "--repo", "x", "status"],
        &["call", "--root", "/r", "--http", "x", "status"],
        &["init", "--root", "/r", "--client", "vim"],
        &["init", "--root", "/r", "--client", "cursor", "--no-clients"],
        &["init", "--root", "/r", "--no-clients=yes"],
        &["init", "--root", "/r", "--as", "person:a"],
        &["init", "--root", "/r", "extra"],
        &["init", "--name"],
        // Not a root: the same message, and for `call` the same error body.
        &["serve", "--root", "{S}/work/none"],
        &["credential", "list", "--root", "{S}/work/none"],
        &["credential", "revoke", "--root", "{S}/work/none", "0123456789ab"],
        &["credential", "issue", "--root", "{S}/work/none", "--as", "person:a", "--expires", "1h"],
        &["call", "--root", "{S}/work/none", "status"],
        &["call", "--root", "{S}/work/none", "nosuch", "[]"],
        // Arguments that are not JSON: `serde_json`'s words.
        &["call", "--root", "/r", "status", "{"],
        &["call", "--root", "/r", "status", "{\"a\":1,}"],
        &["call", "--root", "/r", "status", "nul"],
        &["call", "--root", "/r", "status", "[1 2]"],
        &["call", "--root", "/r", "status", "\"\\x\""],
        &["call", "--root", "/r", "status", "{} x"],
        &["call", "--root", "/r", "status", ""],
        &["call", "--root", "/r", "status", "01"],
        &["call", "--root", "/r", "status", "1e999"],
    ];
    let scenarios: Vec<Scenario<'_>> = cases.iter().map(|args| one(args)).collect();
    let compared = compare("usage", &scenarios);
    assert!(compared == 0 || compared == cases.len());
}

const INIT: &[&str] = &["init", "--root", "r", "--no-clients"];
const TWO_REPOS: &[&str] =
    &["init", "--root", "r", "--repo", "https://github.com/a/b.git", "--repo", "https://github.com/c/d.git", "--no-clients"];

#[test]
fn init_writes_the_same_files_and_says_the_same() {
    let scenarios = vec![
        Scenario { name: "plain", user: "dan", steps: vec![Step::Run(INIT)] },
        Scenario { name: "every client, none installed", user: "dan", steps: vec![Step::Run(&["init", "--root", "r"])] },
        Scenario {
            name: "name and organisation",
            user: "dan",
            steps: vec![Step::Run(&["init", "--root", "{S}/work/r", "--name", "alice", "--org", "acme", "--no-clients"])],
        },
        Scenario { name: "a bad name", user: "dan", steps: vec![Step::Run(&["init", "--root", "r", "--name", "Not A Name", "--no-clients"])] },
        Scenario {
            name: "repositories, then again",
            user: "dan",
            steps: vec![
                Step::Run(&["init", "--root", "r", "--name", "alice", "--repo", "https://github.com/a/b.git", "--repo", "git@github.com:c/d.git", "--no-clients"]),
                Step::Run(INIT),
                Step::Run(&["init", "--root", "r", "--org", "x", "--no-clients"]),
                Step::Run(&["init", "--root", "r", "--name", "bob", "--no-clients"]),
                Step::Run(&["init", "--root", "r", "--name", "alice"]),
            ],
        },
        Scenario { name: "a client named and missing", user: "dan", steps: vec![Step::Run(&["init", "--root", "r", "--client", "cursor"])] },
        Scenario {
            name: "four clients named",
            user: "dan",
            steps: vec![Step::Run(&["init", "--root", "r", "--client", "cursor", "--client", "codex", "--client", "claude-code", "--client", "claude-desktop"])],
        },
        Scenario {
            name: "cursor, twice",
            user: "dan",
            steps: vec![Step::Dir("home/.cursor"), Step::Run(&["init", "--root", "r"]), Step::Run(&["init", "--root", "r", "--client", "cursor"])],
        },
        Scenario {
            name: "cursor with a config",
            user: "dan",
            steps: vec![
                Step::Dir("home/.cursor"),
                Step::File("home/.cursor/mcp.json", "{\"a\": 1, \"mcpServers\": {\"z\": {\"command\": \"q\"}}, \"b\": [1,2.50,{\"k\":null}]}\n"),
                Step::Run(&["init", "--root", "r"]),
            ],
        },
        Scenario {
            name: "cursor with numbers and escapes",
            user: "dan",
            steps: vec![
                Step::Dir("home/.cursor"),
                Step::File("home/.cursor/mcp.json", "{\"a\":\"\u{e9}\\u00e9\\ud83d\\ude00\\u0007\\/\",\"n\":[1.0,-0,1E5,0.1e-7,-12,18446744073709551615],\"e\":{},\"l\":[]}"),
                Step::Run(&["init", "--root", "r"]),
            ],
        },
        Scenario {
            name: "cursor: a list",
            user: "dan",
            steps: vec![Step::Dir("home/.cursor"), Step::File("home/.cursor/mcp.json", "[1]\n"), Step::Run(&["init", "--root", "r"])],
        },
        Scenario {
            name: "cursor: mcpServers is a number",
            user: "dan",
            steps: vec![Step::Dir("home/.cursor"), Step::File("home/.cursor/mcp.json", "{\"mcpServers\": 3}\n"), Step::Run(&["init", "--root", "r"])],
        },
        Scenario {
            name: "cursor: not JSON",
            user: "dan",
            steps: vec![Step::Dir("home/.cursor"), Step::File("home/.cursor/mcp.json", "{\"mcpServers\": {\n"), Step::Run(&["init", "--root", "r"])],
        },
        Scenario {
            name: "cursor: white space",
            user: "dan",
            steps: vec![Step::Dir("home/.cursor"), Step::File("home/.cursor/mcp.json", "   \n"), Step::Run(&["init", "--root", "r"])],
        },
        Scenario {
            name: "cursor: there already",
            user: "dan",
            steps: vec![
                Step::Dir("home/.cursor"),
                Step::File("home/.cursor/mcp.json", "{\"mcpServers\": {\"exograph\": {}}}\n"),
                Step::Run(&["init", "--root", "r"]),
            ],
        },
        Scenario {
            name: "claude desktop, both places, a root with a space",
            user: "dan",
            steps: vec![
                Step::Dir("home/Library/Application Support/Claude"),
                Step::Dir("home/.config/Claude"),
                Step::Run(&["init", "--root", "r with space", "--client", "claude-desktop"]),
            ],
        },
        Scenario { name: "the default root", user: "dan", steps: vec![Step::Run(&["init", "--no-clients"])] },
        Scenario { name: "no login name", user: "", steps: vec![Step::Run(INIT)] },
        Scenario { name: "a login name with a space", user: "Dan C.", steps: vec![Step::Run(INIT)] },
        Scenario {
            name: "a schema 1 file",
            user: "dan",
            steps: vec![Step::Dir("work/r"), Step::File("work/r/exograph.toml", "schema = 1\n"), Step::Run(INIT)],
        },
        Scenario {
            name: "two people",
            user: "dan",
            steps: vec![
                Step::Dir("work/r"),
                Step::File("work/r/exograph.toml", "schema = 2\norganisation = \"o\"\n[people.a]\n[people.b]\n"),
                Step::Run(INIT),
            ],
        },
        Scenario {
            name: "no person",
            user: "dan",
            steps: vec![Step::Dir("work/r"), Step::File("work/r/exograph.toml", "schema = 2\norganisation = \"o\"\n"), Step::Run(INIT)],
        },
        Scenario {
            name: "a person with no agents, and cursor",
            user: "dan",
            steps: vec![
                Step::Dir("work/r"),
                Step::File("work/r/exograph.toml", "schema = 2\norganisation = \"o\"\n[people.a]\n"),
                Step::Dir("home/.cursor"),
                Step::Run(&["init", "--root", "r"]),
            ],
        },
        Scenario {
            name: "a local path that is no repository",
            user: "dan",
            steps: vec![Step::Dir("work/g"), Step::Run(&["init", "--root", "r", "--repo", "g", "--no-clients"])],
        },
        Scenario { name: "a path that is not there", user: "dan", steps: vec![Step::Run(&["init", "--root", "r", "--repo", "nowhere", "--no-clients"])] },
    ];
    let compared = compare("init", &scenarios);
    assert!(compared == 0 || compared == scenarios.len());
}

const TEAM_ROOT: &str = "schema = 2\norganisation = \"o\"\n[people.a]\nteams=[\"t\"]\n[agents.bot]\nowner=\"team:t\"\nkind=\"ai\"\nmodel=\"m1\"\nharness=\"h 1\"\n[[repo]]\nurl=\"https://h/x/y.git\"\nrefs=[\"main\",\"dev\"]\n";

#[test]
fn call_status_and_its_errors() {
    let after_init: Vec<&[&str]> = vec![
        &["call", "--root", "r", "status"],
        &["call", "--root", "r", "--as", "agent:cursor", "--for", "person:dan", "status"],
        &["call", "--root", "r", "--as", "agent:cursor", "--for", "person:dan", "status", "{\"verbosity\":\"detailed\"}"],
        &["call", "--root", "r", "--agent", "cursor", "status", "{\"verbosity\":\"detailed\"}"],
        &["call", "--root", "r", "--as", "person:dan", "status", "{\"verbosity\":\"detailed\"}"],
        &["call", "--root", "r", "--as", "person:nobody", "status"],
        &["call", "--root", "r", "--as", "agent:cursor", "--for", "person:nobody", "status"],
        &["call", "--root", "r", "--agent", "ghost", "status"],
        &["call", "--root", "r", "--as", "nonsense", "status"],
        &["call", "--root", "r", "status", "{\"repo\":[\"a/b\"]}"],
        &["call", "--root", "r", "status", "{\"repo\":[\"*\"]}"],
        &["call", "--root", "r", "status", "{\"repo\":[]}"],
        &["call", "--root", "r", "status", "{\"nope\":1}"],
        &["call", "--root", "r", "status", "{\"verbosity\":\"loud\"}"],
        &["call", "--root", "r", "status", "[]"],
        &["call", "--root", "r", "status", "3"],
        &["call", "--root", "r", "nosuch", "[]"],
        &["call", "--root", "r", "nosuch"],
    ];
    let with_repos: Vec<&[&str]> = vec![
        &["call", "--root", "r", "status"],
        &["call", "--root", "r", "status", "{\"verbosity\":\"detailed\"}"],
        &["call", "--root", "r", "status", "{\"repo\":[\"github.com/a/*\"]}"],
        &["call", "--root", "r", "status", "{\"repo\":[\"github.com/c/d\",\"*/*/b\"],\"verbosity\":\"detailed\"}"],
        &["call", "--root", "r", "status", "{\"repo\":[\"github.com/x/y\"]}"],
        &["call", "--root", "r", "status", "{\"repo\":[\"nomatch/*\"]}"],
    ];
    let mut scenarios = Vec::new();
    let mut steps = vec![Step::Run(INIT)];
    for args in &after_init {
        steps.push(Step::Run(args));
    }
    scenarios.push(Scenario { name: "a new root", user: "dan", steps });
    let mut steps = vec![Step::Run(TWO_REPOS)];
    for args in &with_repos {
        steps.push(Step::Run(args));
    }
    scenarios.push(Scenario { name: "two repositories, not indexed", user: "dan", steps });
    scenarios.push(Scenario {
        name: "a team's agent with a pinned model",
        user: "dan",
        steps: vec![
            Step::Dir("work/r"),
            Step::File("work/r/exograph.toml", TEAM_ROOT),
            Step::Run(&["call", "--root", "r", "--as", "agent:bot", "--for", "person:a", "status", "{\"verbosity\":\"detailed\"}"]),
            Step::Run(&["call", "--root", "r", "--as", "agent:bot", "status", "{\"verbosity\":\"detailed\"}"]),
            Step::Run(&["call", "--root", "r", "--as", "person:a", "status", "{\"repo\":[\"h/x/y\"]}"]),
        ],
    });
    let compared = compare("status", &scenarios);
    assert!(compared == 0 || compared == scenarios.len());
}

#[test]
fn credential_and_serve_refusals() {
    let scenarios = vec![
        Scenario {
            name: "credentials",
            user: "dan",
            steps: vec![
                Step::Run(INIT),
                Step::Run(&["credential", "list", "--root", "r"]),
                Step::Run(&["credential", "revoke", "--root", "r", "0123456789ab"]),
                Step::Run(&["credential", "revoke", "--root", "r", "nonsense"]),
                Step::Run(&["credential", "issue", "--root", "r", "--as", "person:nobody"]),
                Step::Run(&["credential", "issue", "--root", "r", "--as", "person:dan", "--expires", "5x"]),
                Step::Run(&["credential", "issue", "--root", "r", "--as", "person:dan", "--expires", "99999d"]),
            ],
        },
        Scenario {
            name: "serve",
            user: "dan",
            steps: vec![
                Step::Run(INIT),
                Step::Run(&["serve", "--root", "r", "--http", "10.0.0.1:1"]),
                Step::Run(&["serve", "--root", "r", "--http", "nonsense"]),
                Step::Run(&["serve", "--root", "r", "--http", "127.0.0.1:0", "--allowed-host", "http://x/"]),
                Step::Run(&["serve", "--root", "r", "--as", "person:nobody"]),
            ],
        },
    ];
    let compared = compare("refusals", &scenarios);
    assert!(compared == 0 || compared == scenarios.len());
}

/// A stdio session with both binaries: the answers are the same lines (in any order), but for the
/// role (the reference indexes, so it is the `indexer`; this build is a `reader`).
#[test]
fn a_stdio_session_gives_the_same_answers() {
    let Some(reference) = reference() else {
        return;
    };
    let input = concat!(
        "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-06-18\",\"capabilities\":{},\"clientInfo\":{\"name\":\"t\",\"version\":\"1\"}}}\n",
        "{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\"}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"tools/call\",\"params\":{\"name\":\"status\",\"arguments\":{\"verbosity\":\"detailed\"}}}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":4,\"method\":\"tools/call\",\"params\":{\"name\":\"status\",\"arguments\":{\"nope\":1}}}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":5,\"method\":\"tools/call\",\"params\":{\"name\":\"nosuch\",\"arguments\":{}}}\n",
        "{\"jsonrpc\":\"2.0\",\"id\":6,\"method\":\"ping\"}\n",
    );
    let scenario = Scenario {
        name: "session",
        user: "dan",
        steps: vec![
            Step::Run(INIT),
            Step::RunWith(&["serve", "--root", "r", "--as", "agent:cursor", "--for", "person:dan"], input),
        ],
    };
    let sandbox = std::env::temp_dir().join(format!("exo_cli-ref-{}-stdio", std::process::id()));
    std::fs::create_dir_all(&sandbox).unwrap();
    let sandbox = std::fs::canonicalize(&sandbox).unwrap();
    // Only what the session said: the reference also leaves an index behind.
    let said = |binary: &Path| -> String {
        let all = play(binary, &sandbox, &scenario);
        let from = all.find("$ exograph serve").unwrap();
        let to = all.find("--- stderr\nexograph: serving").unwrap();
        let text = all[from..to]
            .replace("\\\"role\\\":\\\"indexer\\\"", "\\\"role\\\":\\\"reader\\\"")
            .replace("\"role\":\"indexer\"", "\"role\":\"reader\"");
        // The reference answers a ping while a tool call is still running, so its
        // lines can come in another order; this build answers in the order asked.
        let mut lines: Vec<&str> = text.lines().collect();
        lines.sort();
        lines.join("\n")
    };
    let expected = said(&reference);
    let found = said(&ours());
    assert!(expected.contains("\"id\":6"), "{expected}");
    assert_eq!(found, expected);
    let _ = std::fs::remove_dir_all(&sandbox);
}
