//! Issue 34's acceptance criteria, checked on the built binary through the web UI's API
//! (`/api/*`) as the page calls it. `docs/ui/ACCEPTANCE.md` maps every criterion to its
//! tests; the browser journeys are in `ui/e2e/`, and these are the ones `cargo test`
//! runs in CI.
//!
//! - **Disposable index.** A person's write through the API and an agent's through
//!   MCP, then `rm -rf index/` and a new `exograph ui`: the vault files are untouched,
//!   and every answer the page reads (read, links, search, map, graph, review) is the
//!   same as before.
//! - **Human provenance.** That write is on disk as one `#stated` line, stamped with an
//!   author record of kind `human` for the person, with the UI's harness.
//! - **A hidden vault is a missing vault.** For a person who cannot read a vault, every
//!   API route answers a question about it exactly as it answers the same question
//!   about a vault that does not exist, and no answer names it or its notes.
//! - **The UI's write rule on the server** (design spec 8.4 and 18): `/api/note_append`
//!   refuses another provenance than `stated`, and any caller that is not one person,
//!   and writes nothing when it refuses.

mod review_actions;

use std::collections::BTreeMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use serde_json::{Value, json};

/// Never fall back to a binary compiled by the test harness.
fn binary() -> std::ffi::OsString {
    let path = std::env::var_os("EXOGRAPH_UI_TEST_BIN")
        .expect("Set EXOGRAPH_UI_TEST_BIN to the installed binary");
    assert!(
        Path::new(&path).is_absolute(),
        "EXOGRAPH_UI_TEST_BIN requires an absolute path"
    );
    path
}

fn sync(root: &Path) {
    let out = output(
        Command::new(binary())
            .args(["sync", "--no-fetch", "--root"])
            .arg(root),
    );
    assert!(out.status.success(), "{out:?}");
}

/// How long a server may take to start or to answer.
const ANSWER: Duration = Duration::from_secs(60);

const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]
teams = ["finance"]

[agents.alice-assistant]
owner = "person:alice"
"#;

/// Words only alice's vaults hold: bob is never shown one.
const ALICE_ONLY: [&str; 4] = [
    "person/alice",
    "team/platform",
    "kestrelquill",
    "Platform runbook",
];

fn write(root: &Path, vault: &str, path: &str, body: &str) {
    let file = root.join("vaults").join(vault).join(path);
    std::fs::create_dir_all(file.parent().unwrap()).unwrap();
    std::fs::write(file, body).unwrap();
}

fn note(title: &str, lines: &[&str]) -> String {
    format!(
        "---\ntitle: {title}\n---\n# {title}\n\n## Observations\n\n{}\n",
        lines.join("\n")
    )
}

/// The root: org (both read), person/alice and team/platform (alice only), person/bob.
fn root() -> (tempfile::TempDir, PathBuf) {
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path().join("root");
    std::fs::create_dir(&dir).unwrap();
    std::fs::write(dir.join("exograph.toml"), ORG).unwrap();
    write(
        &dir,
        "org",
        "sources/release-notes.md",
        "---\ntitle: Release notes\n---\n# Release notes\n\nDeploys move to Thursday.\n",
    );
    write(
        &dir,
        "org",
        "deploys.md",
        &note(
            "Deploy policy",
            &["- [rule] Deploys happen on Thursday #stated src:[[Release notes]] (2026-12-01)"],
        ),
    );
    write(
        &dir,
        "person/alice",
        "vendors.md",
        &note(
            "Alice vendors",
            &[
                "- [fact] The kestrelquill contract renews in March #stated (unsourced - call) (2026-12-04)",
            ],
        ),
    );
    write(
        &dir,
        "team/platform",
        "runbooks/restart.md",
        &note(
            "Platform runbook",
            &[
                "- [rule] Restart the kestrelquill cache first #stated (unsourced - oncall) (2026-12-04)",
            ],
        ),
    );
    write(
        &dir,
        "person/bob",
        "diary.md",
        &note(
            "Bob diary",
            &["- [fact] Bob reviews exports on Friday #stated (unsourced - standup) (2026-12-03)"],
        ),
    );
    sync(&dir);
    (tmp, dir)
}

// ---------------------------------------------------------------------------
// The servers, and a raw HTTP client
// ---------------------------------------------------------------------------

struct Server {
    child: Child,
    addr: String,
    token: Option<String>,
    /// The server's standard error, line by line.
    log: Receiver<String>,
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// Starts `exograph <args> --root <root>` and waits for a log line `ready` accepts.
fn start(
    args: &[&str],
    root: &Path,
    ready: impl Fn(&str) -> Option<(String, Option<String>)>,
) -> Server {
    let mut child = Command::new(binary())
        .args(&args[..1])
        .arg("--root")
        .arg(root)
        .args(&args[1..])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .expect("start exograph");
    let (tx, rx) = channel();
    let err = child.stderr.take().unwrap();
    std::thread::spawn(move || {
        for line in BufReader::new(err).lines() {
            let Ok(line) = line else { break };
            let _ = tx.send(line);
        }
    });
    // Held from here on, so that a panic below still stops the server (Drop).
    let mut server = Server {
        child,
        addr: String::new(),
        token: None,
        log: rx,
    };
    let deadline = Instant::now() + ANSWER;
    loop {
        let line = server
            .log
            .recv_timeout(deadline.saturating_duration_since(Instant::now()))
            .expect("the server says where it listens");
        if let Some((addr, token)) = ready(&line) {
            server.addr = addr;
            server.token = token;
            return server;
        }
    }
}

/// `exograph ui --as <person> --port 0`, and the token of the link it printed.
fn local(root: &Path, person: &str) -> Server {
    start(&["ui", "--as", person, "--port", "0"], root, |line| {
        let link = line.split("open this link to use the UI: ").nth(1)?;
        let (base, token) = link.trim().split_once("/#token=")?;
        Some((
            base.trim_start_matches("http://").to_string(),
            Some(token.to_string()),
        ))
    })
}

/// `exograph serve --http 127.0.0.1:0 --ui`.
fn hosted(root: &Path) -> Server {
    start(&["serve", "--http", "127.0.0.1:0", "--ui"], root, |line| {
        let rest = line.split(" over HTTP at http://").nth(1)?;
        Some((rest.trim_end_matches("/mcp").to_string(), None))
    })
}

impl Server {
    /// One request on a connection of its own: the status and the body.
    fn send(&self, method: &str, path: &str, token: &str, body: &str) -> (u16, String) {
        self.request(method, path, token, body, None)
    }

    fn request(
        &self,
        method: &str,
        path: &str,
        token: &str,
        body: &str,
        session: Option<&str>,
    ) -> (u16, String) {
        let extra = session
            .map(|s| format!("Exograph-Session: {s}\r\n"))
            .unwrap_or_default();
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let head = format!(
            "{method} {path} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\n\
             Authorization: Bearer {token}\r\nContent-Type: application/json\r\n\
             Content-Length: {}\r\n{extra}\r\n",
            self.addr,
            body.len()
        );
        stream.write_all(head.as_bytes()).unwrap();
        stream.write_all(body.as_bytes()).unwrap();
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let status: u16 = line.split(' ').nth(1).unwrap().parse().unwrap();
        let mut chunked = false;
        let mut length = None;
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let Some((name, value)) = line.trim_end().split_once(':') else {
                break;
            };
            let (name, value) = (name.to_ascii_lowercase(), value.trim());
            if name == "transfer-encoding" && value.eq_ignore_ascii_case("chunked") {
                chunked = true;
            }
            if name == "content-length" {
                length = Some(value.parse::<usize>().unwrap());
            }
        }
        // Bytes first, decoded once: a character may be split across two chunks.
        let mut bytes = Vec::new();
        if chunked {
            loop {
                line.clear();
                if reader.read_line(&mut line).unwrap() == 0 {
                    break;
                }
                let size = usize::from_str_radix(line.trim(), 16).unwrap();
                if size == 0 {
                    break;
                }
                let mut chunk = vec![0u8; size + 2];
                reader.read_exact(&mut chunk).unwrap();
                bytes.extend_from_slice(&chunk[..size]);
            }
        } else if let Some(length) = length {
            bytes = vec![0u8; length];
            reader.read_exact(&mut bytes).unwrap();
        } else {
            reader.read_to_end(&mut bytes).unwrap();
        }
        let body = String::from_utf8(bytes).unwrap();
        (status, body)
    }

    fn token(&self) -> &str {
        self.token.as_deref().expect("exograph ui's token")
    }

    /// `POST /api/<tool>` as the page sends it: the status and the JSON answer.
    fn api(&self, token: &str, tool: &str, args: &Value) -> (u16, Value) {
        let (status, body) = self.send("POST", &format!("/api/{tool}"), token, &args.to_string());
        (status, serde_json::from_str(&body).unwrap_or(Value::Null))
    }

    /// `GET /api/<route>?<query>`.
    fn get(&self, token: &str, route: &str, query: &str) -> (u16, Value) {
        let path = if query.is_empty() {
            format!("/api/{route}")
        } else {
            format!("/api/{route}?{query}")
        };
        let (status, body) = self.send("GET", &path, token, "");
        (status, serde_json::from_str(&body).unwrap_or(Value::Null))
    }
}

/// Runs a command of the binary to its end, failing the test if it takes longer than
/// [`ANSWER`] (the child is killed), so a hung command does not hang `cargo test`.
fn output(command: &mut Command) -> std::process::Output {
    let mut child = command
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut stdout = child.stdout.take().unwrap();
    let mut stderr = child.stderr.take().unwrap();
    let out = std::thread::spawn(move || {
        let mut buf = Vec::new();
        stdout.read_to_end(&mut buf).unwrap();
        buf
    });
    let err = std::thread::spawn(move || {
        let mut buf = Vec::new();
        stderr.read_to_end(&mut buf).unwrap();
        buf
    });
    let deadline = Instant::now() + ANSWER;
    let status = loop {
        if let Some(status) = child.try_wait().unwrap() {
            break status;
        }
        if Instant::now() > deadline {
            child.kill().unwrap();
            child.wait().unwrap();
            panic!("{command:?} did not finish within {ANSWER:?}");
        }
        std::thread::sleep(Duration::from_millis(20));
    };
    std::process::Output {
        status,
        stdout: out.join().unwrap(),
        stderr: err.join().unwrap(),
    }
}

/// `exograph credential issue --as <as_> [--for <for_>]`: the issued token.
fn issue(root: &Path, as_: &str, for_: Option<&str>) -> String {
    let mut command = Command::new(binary());
    command
        .args(["credential", "issue", "--root"])
        .arg(root)
        .args(["--as", as_]);
    if let Some(for_) = for_ {
        command.args(["--for", for_]);
    }
    let out = output(&mut command);
    assert!(out.status.success(), "{out:?}");
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    issued["token"].as_str().unwrap().to_string()
}

/// Every file under `vaults/`, with its bytes.
fn vault_files(root: &Path) -> BTreeMap<PathBuf, Vec<u8>> {
    fn walk(dir: &Path, base: &Path, out: &mut BTreeMap<PathBuf, Vec<u8>>) {
        for entry in std::fs::read_dir(dir).unwrap() {
            let path = entry.unwrap().path();
            if path.is_dir() {
                walk(&path, base, out);
            } else {
                out.insert(
                    path.strip_prefix(base).unwrap().to_path_buf(),
                    std::fs::read(&path).unwrap(),
                );
            }
        }
    }
    let mut out = BTreeMap::new();
    let base = root.join("vaults");
    walk(&base, &base, &mut out);
    out
}

/// Polls until `check` holds, or fails after a minute with `what`.
fn eventually(what: &str, mut check: impl FnMut() -> bool) {
    let deadline = Instant::now() + ANSWER;
    while !check() {
        assert!(Instant::now() < deadline, "{what}");
        std::thread::sleep(Duration::from_millis(200));
    }
}

// ---------------------------------------------------------------------------
// The disposable index, and human provenance on disk
// ---------------------------------------------------------------------------

/// What the page reads, answer by answer, as `token` on `server`.
fn page_reads(server: &Server, token: &str) -> BTreeMap<String, Value> {
    // Each answer must be a 200, so two identical errors never pass for the same memory.
    fn ok(what: &str, (status, body): (u16, Value)) -> Value {
        assert_eq!(status, 200, "{what}: {body}");
        body
    }
    let mut out = BTreeMap::new();
    for (vault, note) in [
        ("org", "deploys.md"),
        ("person/alice", "vendors.md"),
        ("person/alice", "agent-notes.md"),
        ("team/platform", "runbooks/restart.md"),
    ] {
        let args = json!({"vault": vault, "note": note, "verbosity": "detailed"});
        let what = format!("read {vault}/{note}");
        out.insert(what.clone(), ok(&what, server.api(token, "read", &args)));
        let args = json!({"vault": vault, "note": note, "direction": "both"});
        let what = format!("links {vault}/{note}");
        out.insert(what.clone(), ok(&what, server.api(token, "links", &args)));
    }
    for query in ["Thursday", "Hotfixes", "friendly", "kestrelquill"] {
        let args = json!({"query": query, "verbosity": "detailed"});
        let what = format!("search {query}");
        out.insert(what.clone(), ok(&what, server.api(token, "search", &args)));
    }
    let map = server.api(token, "map", &json!({"verbosity": "detailed"}));
    out.insert("map".into(), ok("map", map));
    out.insert("graph".into(), ok("graph", server.get(token, "graph", "")));
    for vault in ["org", "person%2Falice", "team%2Fplatform"] {
        let what = format!("graph {vault}");
        let answer = server.get(token, "graph", &format!("vault={vault}"));
        out.insert(what.clone(), ok(&what, answer));
    }
    out.insert(
        "review".into(),
        ok("review", server.get(token, "review", "")),
    );
    out
}

fn search_finds(server: &Server, token: &str, query: &str, text: &str) -> bool {
    let args = json!({"query": query, "verbosity": "detailed"});
    server
        .api(token, "search", &args)
        .1
        .to_string()
        .contains(text)
}

fn notes_indexed(server: &Server, token: &str) -> Option<u64> {
    let (status, body) = server.api(token, "status", &json!({"verbosity": "detailed"}));
    (status == 200)
        .then(|| body["vault"]["notes"].as_u64())
        .flatten()
}

/// Both the session and the write must name the exact program under test.
fn check_status(ui: &Server, token: &str) -> String {
    let version = output(Command::new(binary()).arg("--version"));
    assert!(version.status.success());
    let printed = String::from_utf8(version.stdout).unwrap();
    let version = printed.trim().strip_prefix("exograph ").unwrap();
    assert!(!version.is_empty() && !version.contains(char::is_whitespace));
    let (status, info) = ui.api(token, "status", &json!({"verbosity": "detailed"}));
    assert_eq!(status, 200);
    assert_eq!(info["server"]["version"], version);
    let harness = format!("exograph-ui {version}");
    assert_eq!(info["author"]["harness"], harness);

    harness
}

#[test]
fn a_ui_write_and_an_agent_write_survive_deleting_the_index() {
    let (_tmp, root) = root();
    let ui = local(&root, "person:alice");
    let token = ui.token().to_string();

    let harness = check_status(&ui, &token);

    // A person's write through the API, as the composer sends it.
    let (status, read) = ui.api(
        &token,
        "read",
        &json!({"vault": "org", "note": "deploys.md"}),
    );
    assert_eq!(status, 200, "{read}");
    let before_write = std::fs::read_to_string(root.join("vaults/org/deploys.md")).unwrap();
    let (status, appended) = ui.api(
        &token,
        "note_append",
        &json!({"vault": "org", "note": "deploys.md",
                "expected_checksum": read["loc"]["checksum"],
                "observations": [{"category": "rule", "text": "Hotfixes may ship any day",
                                  "provenance": "stated", "unsourced": "ops review"}]}),
    );
    assert_eq!(status, 200, "{appended}");
    assert_eq!(appended["author"]["harness"], harness);

    // On disk: one new line, #stated, stamped with alice's human author record.
    let after_write = std::fs::read_to_string(root.join("vaults/org/deploys.md")).unwrap();
    let added: Vec<&str> = after_write
        .lines()
        .filter(|l| !before_write.lines().any(|b| b == *l))
        .collect();
    assert_eq!(added.len(), 1, "{after_write}");
    let line = added[0];
    assert!(
        line.starts_with("- [rule] Hotfixes may ship any day #stated (by:alice@"),
        "{line}"
    );
    let id = &line[line.find("(by:alice@").unwrap() + 10..][..8];
    let record =
        std::fs::read_to_string(root.join(format!("vaults/org/.exograph/authors/{id}.md")))
            .unwrap();
    for field in [
        "kind: human",
        "actor: person:alice",
        "chain: person:alice",
        "identity_trust: local",
        &format!("harness: {harness}\n"),
    ] {
        assert!(record.contains(field), "{field} in {record}");
    }
    assert!(!record.contains("model:"), "{record}");

    // An agent's write through MCP (`exograph call` runs the same tools).
    let out = output(
        Command::new(binary())
            .args(["call", "--root"])
            .arg(&root)
            .args([
                "--as",
                "agent:alice-assistant",
                "--for",
                "person:alice",
                "note_append",
            ])
            .arg(
                json!({"vault": "person/alice", "note": "agent-notes.md", "title": "Agent notes",
                   "observations": [{"category": "fact", "text": "The vendor call was friendly",
                                     "provenance": "hunch", "unsourced": "a call"}]})
                .to_string(),
            ),
    );
    assert!(out.status.success(), "{out:?}");

    eventually("both writes are indexed", || {
        search_finds(&ui, &token, "Hotfixes", "Hotfixes may ship any day")
            && search_finds(&ui, &token, "friendly", "The vendor call was friendly")
    });
    let notes = notes_indexed(&ui, &token).unwrap();
    let before = page_reads(&ui, &token);
    let files = vault_files(&root);
    drop(ui);

    // Delete the whole index; a new server rebuilds it.
    std::fs::remove_dir_all(root.join("index")).unwrap();
    let ui = local(&root, "person:alice");
    let token = ui.token().to_string();
    eventually("the rebuilt index answers", || {
        notes_indexed(&ui, &token) == Some(notes)
            && search_finds(&ui, &token, "Hotfixes", "Hotfixes may ship any day")
            && search_finds(&ui, &token, "friendly", "The vendor call was friendly")
    });
    assert_eq!(vault_files(&root), files, "the vault files are untouched");
    let after = page_reads(&ui, &token);
    for (what, answer) in &before {
        assert_eq!(after.get(what), Some(answer), "{what}");
    }
}

// ---------------------------------------------------------------------------
// A hidden vault is a missing vault
// ---------------------------------------------------------------------------

/// The answer with the vault named in the question written as `X`, so that a question
/// about a hidden vault and one about a missing vault can be compared.
fn masked(answer: &(u16, Value), vault: &str) -> (u16, String) {
    (answer.0, answer.1.to_string().replace(vault, "X"))
}

#[test]
fn over_every_api_route_a_vault_bob_cannot_read_answers_as_one_that_does_not_exist() {
    let (_tmp, root) = root();
    let server = hosted(&root);
    let bob = issue(&root, "person:bob", None);
    let alice = issue(&root, "person:alice", None);

    let hidden = "person/alice";
    let missing = "person/nobody";
    let questions = |vault: &str| -> Vec<(u16, Value)> {
        let enc = vault.replace('/', "%2F");
        vec![
            server.api(&bob, "read", &json!({"vault": vault, "note": "vendors.md"})),
            server.api(
                &bob,
                "links",
                &json!({"vault": vault, "note": "vendors.md"}),
            ),
            server.api(
                &bob,
                "search",
                &json!({"query": "kestrelquill", "vault": [vault]}),
            ),
            server.api(
                &bob,
                "note_append",
                &json!({"vault": vault, "note": "x.md", "title": "X",
                        "observations": [{"category": "fact", "text": "x", "provenance": "stated",
                                          "unsourced": "x"}]}),
            ),
            server.get(&bob, "graph", &format!("vault={enc}")),
            server.get(&bob, "graph", &format!("vault={enc}&folder=runbooks")),
            server.get(&bob, "activity", &format!("vault={enc}")),
        ]
    };
    let files = vault_files(&root);
    let about_hidden = questions(hidden);
    let about_missing = questions(missing);
    for (h, m) in about_hidden.iter().zip(&about_missing) {
        assert_eq!(masked(h, hidden), masked(m, missing));
    }
    // The last three ask for views of the vault itself.
    for (status, answer) in &about_hidden[about_hidden.len() - 3..] {
        assert_eq!(*status, 404, "{answer}");
        assert_eq!(answer["error"]["code"], "not_found", "{answer}");
    }
    // Nor is a folder that is there: alice is served it.
    let runbooks = "vault=team%2Fplatform&folder=runbooks";
    let refused = server.get(&bob, "graph", runbooks);
    assert_eq!(refused.0, 404, "{}", refused.1);
    assert_eq!(
        masked(&refused, "team/platform"),
        masked(
            &server.get(&bob, "graph", "vault=team%2Fnowhere&folder=runbooks"),
            "team/nowhere"
        )
    );
    let (status, answer) = server.get(&alice, "graph", runbooks);
    assert_eq!(status, 200, "{answer}");
    assert!(
        answer.to_string().contains("runbooks/restart.md"),
        "{answer}"
    );
    assert_eq!(vault_files(&root), files, "no refused write left anything");

    // Questions that name no vault: nothing of alice's comes back.
    let mut answers = vec![
        server.get(&bob, "session", ""),
        server.get(&bob, "graph", ""),
        server.get(&bob, "review", ""),
        server.get(&bob, "trace", ""),
        server.api(&bob, "map", &json!({"verbosity": "detailed"})),
        server.api(&bob, "status", &json!({"verbosity": "detailed"})),
    ];
    for query in ["kestrelquill", "Platform runbook", "cache", "contract"] {
        answers.push(server.api(&bob, "search", &json!({"query": query})));
    }
    for (status, answer) in &answers {
        assert_eq!(*status, 200, "{answer}");
        for word in ALICE_ONLY {
            assert!(!answer.to_string().contains(word), "{word} in {answer}");
        }
    }
    // The same questions show alice her own vaults: the check above is not vacuous.
    let (_, graph) = server.get(&alice, "graph", "");
    assert!(graph.to_string().contains("team/platform"), "{graph}");
    let (_, found) = server.api(&alice, "search", &json!({"query": "kestrelquill"}));
    let hits = found["hits"].as_array().expect("hits");
    assert!(
        hits.iter().any(|hit| hit["loc"]["vault"] == "person/alice"),
        "{found}"
    );
}

// ---------------------------------------------------------------------------
// The UI's write rule, on the server
// ---------------------------------------------------------------------------

#[test]
fn the_api_refuses_a_write_that_is_not_a_persons_stated_line() {
    let (_tmp, root) = root();
    let files = vault_files(&root);
    let ui = local(&root, "person:alice");
    let guess = json!({"vault": "person/alice", "note": "guess.md", "title": "Guess",
                       "observations": [{"category": "fact", "text": "A guess",
                                         "provenance": "inferred", "unsourced": "nowhere"}]});
    let (status, answer) = ui.api(ui.token(), "note_append", &guess);
    assert_eq!(status, 400, "{answer}");
    assert_eq!(answer["error"]["code"], "invalid_argument");
    assert!(
        answer.to_string().contains("observations[0].provenance"),
        "{answer}"
    );
    drop(ui);

    let server = hosted(&root);
    // An agent for alice: a chain MCP lets write in her vault, which the UI's rule refuses.
    let agent = issue(&root, "agent:alice-assistant", Some("person:alice"));
    let mut stated = guess.clone();
    stated["observations"][0]["provenance"] = json!("stated");
    let (status, answer) = server.api(&agent, "note_append", &stated);
    assert_eq!(status, 403, "{answer}");
    assert_eq!(answer["error"]["code"], "refused");
    assert!(
        answer["error"]["message"]
            .as_str()
            .unwrap_or_default()
            .contains("the UI writes only as a person"),
        "{answer}"
    );
    assert_eq!(vault_files(&root), files, "nothing was written");
}
