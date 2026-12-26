//! The web UI's API (`/api/*`) enforces vault access exactly as MCP does.
//!
//! Over the organisation of audit P0, check 0.4 (ten vaults, people in teams, agents
//! acting for people, a sealed vault of a suspended agent and one of a person who
//! left), with the built binary:
//!
//! - `exograph serve --http --ui`: for each of six callers, with that caller's own
//!   credential, every tool is called over MCP (`/mcp`) and over the API
//!   (`/api/<tool>`), touching every vault: the two answers are the same JSON, and a
//!   refusal is the same error with the HTTP status of its code. A write is accepted or
//!   refused alike in every vault (the UI writing only for a person chain of one, design
//!   spec 8.4), and a refused one leaves nothing behind.
//!   `GET /api/session` names exactly the vaults contract 7.3 gives each caller.
//!   Removing team membership changes the next read, search and session response.
//!   Multibyte successes and errors keep the same byte limits as the tools.
//! - Write sessions (design spec 8.4): for each caller, a session it opens is its own
//!   until it ends, and any other credential gets `404`, as for an id never opened. A
//!   composer's reads and its `note_append` in one session are what the write records,
//!   apart from what the credential's API session served; the write ends the session,
//!   a refused or stale one does not. A line's write sessions and MCP sessions share
//!   one cap. The answers are the types `docs/contract/api-v1.json` names.
//! - `exograph ui`: the API answers what `exograph::mcp::call_tool` answers for the
//!   person the server was started as (identity `local`), and nothing for anyone else.
//! - The transport: no token or a wrong one is `401`; another origin or a foreign host
//!   is `403` before any tool runs; headers that name a user are ignored; `/mcp` keeps
//!   refusing every `Origin`; the UI's pages are served without a token and carry their
//!   security headers; without `--ui` nothing of this is served.

mod ui_binary;

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::access::{Caller, Chain};
use exograph::git::testkit::TestRepo;
use exograph::mcp::api::status_of;
use exograph::mcp::{Ctx, TOOL_NAMES, call_tool};
use exograph::store::testkit::TestRoot;
use exograph::store::{SyncOptions, sync_all};
use serde_json::{Value, json};
use ui_api_schema::{Contract, refs};

mod ui_api_schema;

/// How long a test waits for a server to start or to answer.
const ANSWER: Duration = Duration::from_secs(60);

const REPO: &str = "example.test/acme/payments";

/// alice is in team platform, bob in team finance, carol in no team. `narrow` acts for
/// alice and reaches only vaults of kind `person`. `orphan`'s owner, dave, has left and
/// the agent is in no team, so it is suspended (contract 7.1).
const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]
teams = ["finance"]

[people.carol]

[agents.alice-assistant]
owner = "person:alice"

[agents.narrow]
owner = "person:alice"
ceiling = ["person"]

[agents.juno]
owner = "team:platform"
teams = ["platform"]

[agents.ledger-bot]
owner = "team:finance"
teams = ["finance"]

[agents.bob-assistant]
owner = "person:bob"

[agents.orphan]
owner = "person:dave"
"#;

/// One note per vault: the vault, the note's path, and a word only that note holds.
const NOTES: [(&str, &str, &str); 10] = [
    ("org", "handbook.md", "orgword"),
    ("team/platform", "oncall.md", "teamword"),
    ("team/finance", "ledger.md", "financeword"),
    ("person/alice", "vendor.md", "aliceword"),
    ("person/bob", "diary.md", "bobword"),
    ("person/carol", "carol.md", "carolword"),
    ("person/dave", "left.md", "daveword"),
    ("agent/juno", "plan.md", "junoword"),
    ("agent/ledger-bot", "books.md", "ledgerword"),
    ("agent/orphan", "sealed.md", "orphanword"),
];

/// A caller: its chain, and the vaults contract 7.3 says it reads and writes to.
struct Who {
    chain: &'static str,
    reads: &'static [&'static str],
    writes: &'static [&'static str],
}

const BOB_READS: &[&str] = &[
    "agent/bob-assistant",
    "agent/ledger-bot",
    "org",
    "person/bob",
    "team/finance",
];

const CALLERS: [Who; 6] = [
    Who {
        chain: "person:carol",
        reads: &["org", "person/carol"],
        writes: &["person/carol", "org"],
    },
    Who {
        chain: "person:bob",
        reads: BOB_READS,
        writes: &["person/bob", "org", "team/finance"],
    },
    Who {
        chain: "person:alice",
        reads: &[
            "agent/alice-assistant",
            "agent/juno",
            "agent/narrow",
            "org",
            "person/alice",
            "team/platform",
        ],
        writes: &["person/alice", "org", "team/platform"],
    },
    Who {
        chain: "agent:juno",
        reads: &["agent/juno", "org", "team/platform"],
        writes: &["agent/juno", "org", "team/platform"],
    },
    Who {
        chain: "person:alice > agent:narrow",
        reads: &["person/alice"],
        writes: &["person/alice"],
    },
    Who {
        chain: "person:bob > agent:ledger-bot",
        reads: BOB_READS,
        writes: &["person/bob", "org", "team/finance"],
    },
];

struct Org {
    _tmp: tempfile::TempDir,
    t: TestRoot,
    commit: String,
    sync_window: std::ops::RangeInclusive<i64>,
}

fn write_file(t: &TestRoot, vault: &str, path: &str, body: &str) {
    let file = t.root.dir().join("vaults").join(vault).join(path);
    std::fs::create_dir_all(file.parent().unwrap()).unwrap();
    std::fs::write(&file, body).unwrap();
}

/// The root, with its repository mirrored and every vault indexed.
fn org() -> Org {
    org_with_files(&[])
}

fn org_with_files(extra: &[(&str, &str)]) -> Org {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    for &(path, content) in extra {
        repo.write(path, content);
    }
    repo.write("src/lib.rs", "pub fn price() -> u32 {\n    1\n}\n");
    let commit = repo.commit("Add price").to_hex();
    let config = format!(
        "{ORG}\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"HEAD\"]\n",
        repo.url()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    for (vault, path, word) in NOTES {
        let body = format!(
            "---\ntitle: Title {word}\n---\n# Title {word}\n\n## Observations\n\n\
             - [fact] The {word} rule cites code://{REPO}/src/lib.rs#L1@{commit} #stated\n\n\
             ## Relations\n\n- relates_to [[handbook]]\n"
        );
        write_file(&t, vault, path, &body);
    }
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
    drop(lease);
    let now = || {
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64
    };
    let start = now();
    ui_binary::sync_candidate(t.root.dir());
    let sync_window = start..=now();
    Org {
        _tmp: tmp,
        sync_window,
        t,
        commit,
    }
}

/// The reads every caller makes, touching every vault.
fn reads() -> Vec<(&'static str, Value)> {
    let mut out = vec![
        ("search", json!({"query": "rule", "verbosity": "detailed"})),
        (
            "search",
            json!({"query": "rule", "vault": ["*"], "group_by": "author"}),
        ),
        ("map", json!({})),
        ("map", json!({"verbosity": "detailed"})),
        ("status", json!({"verbosity": "detailed"})),
        ("symbol", json!({"op": "definitions", "name": "price"})),
        ("history", json!({"op": "log", "repo": [REPO]})),
        (
            "links",
            json!({"repo": REPO, "direction": "in", "verbosity": "detailed"}),
        ),
    ];
    for (vault, path, word) in NOTES {
        out.push(("search", json!({"query": word, "verbosity": "detailed"})));
        out.push(("search", json!({"query": word, "vault": [vault]})));
        out.push((
            "read",
            json!({"vault": vault, "note": path, "verbosity": "detailed"}),
        ));
        out.push(("read", json!({"note": path})));
        out.push((
            "links",
            json!({"vault": vault, "note": path, "direction": "both"}),
        ));
    }
    out
}

/// An answer as both routes are compared: `status`'s `author` is how the session's
/// writes would be attributed, and names the client (`harness`), which differs between
/// an MCP client and the UI by design; it is compared on its own.
fn comparable(tool: &str, answer: &Value) -> Value {
    let mut answer = answer.clone();
    if tool == "status"
        && let Some(map) = answer.as_object_mut()
    {
        map.remove("author");
        // What the server's poller and the clock change between two calls: when a
        // remote was last asked and how far behind it is. Who is served, the vaults and
        // the counts stay compared.
        if let Some(repos) = map.get_mut("repos").and_then(Value::as_array_mut) {
            for repo in repos.iter_mut().filter_map(Value::as_object_mut) {
                for field in ["lag_seconds", "checked_at", "remote"] {
                    repo.remove(field);
                }
            }
        }
        if let Some(totals) = map.get_mut("totals").and_then(Value::as_object_mut) {
            totals.remove("behind");
            totals.remove("max_lag_seconds");
        }
    }
    answer
}

// ---------------------------------------------------------------------------
// The servers and a raw HTTP client
// ---------------------------------------------------------------------------

struct Server {
    child: Child,
    addr: String,
    /// `exograph ui`: the token of the link it printed.
    token: Option<String>,
    /// The server's standard error, line by line.
    log: Receiver<String>,
}

struct Answer {
    status: u16,
    headers: Vec<(String, String)>,
    session: Option<String>,
    body: String,
}

impl Answer {
    fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(n, _)| n == name)
            .map(|(_, v)| v.as_str())
    }

    fn json(&self) -> Value {
        serde_json::from_str(&self.body)
            .unwrap_or_else(|e| panic!("not JSON ({e}): {} {}", self.status, self.body))
    }
}

/// The version of the program under test: the one `EXOGRAPH_UI_TEST_BIN` says it is, or
/// the original's.
fn version() -> String {
    let Some(binary) = std::env::var_os("EXOGRAPH_UI_TEST_BIN") else {
        return env!("CARGO_PKG_VERSION").to_string();
    };
    let out = Command::new(binary).arg("--version").output().unwrap();
    assert!(out.status.success(), "{out:?}");
    let said = String::from_utf8(out.stdout).unwrap();
    said.strip_prefix("exograph ")
        .and_then(|rest| rest.strip_suffix('\n'))
        .filter(|v| !v.is_empty() && !v.contains(char::is_whitespace))
        .unwrap_or_else(|| panic!("--version says {said:?}"))
        .to_string()
}

fn spawn(args: &[&str], root: &Path) -> (Child, Receiver<String>) {
    let mut child = Command::new(ui_binary::binary())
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
    // The server's log is read to its end, so the server never waits on a full pipe.
    std::thread::spawn(move || {
        for line in BufReader::new(err).lines() {
            let Ok(line) = line else { break };
            let _ = tx.send(line);
        }
    });
    (child, rx)
}

impl Server {
    /// `exograph serve --http 127.0.0.1:0`, with `--ui` when `ui`.
    fn hosted(root: &Path, ui: bool) -> Server {
        let mut args = vec!["serve", "--http", "127.0.0.1:0"];
        if ui {
            args.push("--ui");
        }
        let (child, rx) = spawn(&args, root);
        // Held from here on, so that a panic below still stops the server.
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
            if let Some(rest) = line.split(" over HTTP at http://").nth(1) {
                server.addr = rest.trim_end_matches("/mcp").to_string();
                return server;
            }
        }
    }

    /// `exograph ui --as <person> --port 0`.
    fn local(root: &Path, person: &str) -> Server {
        let (child, rx) = spawn(&["ui", "--as", person, "--port", "0"], root);
        // Held from here on, so that a panic below still stops the server.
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
                .expect("exograph ui prints its link");
            if let Some(link) = line.split("open this link to use the UI: ").nth(1) {
                let (base, token) = link.trim().split_once("/#token=").unwrap();
                server.addr = base.trim_start_matches("http://").to_string();
                server.token = Some(token.to_string());
                return server;
            }
        }
    }

    /// One request on a connection of its own, with `Host` the server's address unless
    /// `headers` names another.
    fn start_request(
        &self,
        method: &str,
        path: &str,
        headers: &[(&str, &str)],
        body: &str,
    ) -> TcpStream {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let mut head = format!("{method} {path} HTTP/1.1\r\n");
        if !headers.iter().any(|(n, _)| n.eq_ignore_ascii_case("host")) {
            head.push_str(&format!("Host: {}\r\n", self.addr));
        }
        head.push_str(&format!(
            "Connection: close\r\nContent-Length: {}\r\n",
            body.len()
        ));
        for (name, value) in headers {
            head.push_str(&format!("{name}: {value}\r\n"));
        }
        head.push_str("\r\n");
        stream.write_all(head.as_bytes()).unwrap();
        stream.write_all(body.as_bytes()).unwrap();
        stream
    }

    /// With `until`, reading a chunked answer stops once the body so far satisfies it.
    fn send(
        &self,
        method: &str,
        path: &str,
        headers: &[(&str, &str)],
        body: &str,
        until: Option<&dyn Fn(&str) -> bool>,
    ) -> Answer {
        let stream = self.start_request(method, path, headers, body);
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let status: u16 = line.split(' ').nth(1).unwrap().parse().unwrap();
        let mut headers = Vec::new();
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let Some((name, value)) = line.trim_end().split_once(':') else {
                break;
            };
            headers.push((name.to_ascii_lowercase(), value.trim().to_string()));
        }
        let header = |name: &str| {
            headers
                .iter()
                .find(|(n, _)| n == name)
                .map(|(_, v)| v.clone())
        };
        let mut body = String::new();
        if method == "HEAD" {
            // An answer to HEAD has no body, whatever its Content-Length says: whatever
            // comes before the server closes the connection is kept, for a test to see.
            let _ = reader.read_to_string(&mut body);
        } else if header("transfer-encoding").is_some_and(|v| v.eq_ignore_ascii_case("chunked")) {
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
                body.push_str(std::str::from_utf8(&chunk[..size]).unwrap());
                if until.is_some_and(|done| done(&body)) {
                    break;
                }
            }
        } else if let Some(length) = header("content-length") {
            let mut bytes = vec![0u8; length.parse().unwrap()];
            reader.read_exact(&mut bytes).unwrap();
            body = String::from_utf8(bytes).unwrap();
        } else {
            reader.read_to_string(&mut body).unwrap();
        }
        Answer {
            status,
            session: header("mcp-session-id"),
            headers,
            body,
        }
    }

    /// A call of the API with `token`, and `extra` headers.
    fn api(&self, token: &str, tool: &str, args: &Value, extra: &[(&str, &str)]) -> Answer {
        let auth = format!("Bearer {token}");
        let mut headers = vec![
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
        ];
        headers.extend_from_slice(extra);
        self.send(
            "POST",
            &format!("/api/{tool}"),
            &headers,
            &args.to_string(),
            None,
        )
    }

    /// `POST /api/session/new` with `token`, as the UI's client sends it.
    fn open_write(&self, token: &str) -> Answer {
        let auth = format!("Bearer {token}");
        self.send(
            "POST",
            "/api/session/new",
            &[
                ("Authorization", &auth),
                ("Content-Type", "application/json"),
            ],
            "{}",
            None,
        )
    }

    /// The id of a write session `token` opens.
    fn opened(&self, token: &str) -> String {
        let answer = self.open_write(token);
        assert_eq!(answer.status, 200, "{}", answer.body);
        answer.json()["session"].as_str().unwrap().to_string()
    }

    /// `DELETE /api/session/<id>` with `token`.
    fn close_write(&self, token: &str, id: &str) -> Answer {
        let auth = format!("Bearer {token}");
        self.send(
            "DELETE",
            &format!("/api/session/{id}"),
            &[("Authorization", &auth)],
            "",
            None,
        )
    }

    fn session(&self, token: &str) -> Answer {
        let auth = format!("Bearer {token}");
        self.send("GET", "/api/session", &[("Authorization", &auth)], "", None)
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// The JSON-RPC message with `id` in an event stream's `data:` lines.
fn message_with_id(body: &str, id: u64) -> Option<Value> {
    body.lines()
        .filter_map(|l| l.strip_prefix("data:"))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id))
}

/// An MCP client of the hosted server: a token and its session.
struct Mcp<'a> {
    server: &'a Server,
    token: String,
    session: Option<String>,
    next_id: u64,
}

impl<'a> Mcp<'a> {
    fn open(server: &'a Server, token: &str) -> Mcp<'a> {
        let mut client = Mcp {
            server,
            token: token.to_string(),
            session: None,
            next_id: 1,
        };
        let (status, _) = client.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "parity-check", "version": "1"}}),
        );
        assert_eq!(status, 200);
        let (status, _) = client.post(
            &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            None,
        );
        assert_eq!(status, 202);
        client
    }

    fn post(&mut self, message: &Value, id: Option<u64>) -> (u16, Option<Value>) {
        let auth = format!("Bearer {}", self.token);
        let session = self.session.clone();
        let mut headers = vec![
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
            ("Accept", "application/json, text/event-stream"),
        ];
        if let Some(session) = &session {
            headers.push(("Mcp-Session-Id", session));
            headers.push(("MCP-Protocol-Version", "2025-06-18"));
        }
        let done = move |body: &str| id.is_some_and(|id| message_with_id(body, id).is_some());
        let answer = self
            .server
            .send("POST", "/mcp", &headers, &message.to_string(), Some(&done));
        if self.session.is_none() {
            self.session = answer.session.clone();
        }
        (
            answer.status,
            id.and_then(|id| message_with_id(&answer.body, id)),
        )
    }

    fn request(&mut self, method: &str, params: Value) -> (u16, Option<Value>) {
        let id = self.next_id;
        self.next_id += 1;
        self.post(
            &json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}),
            Some(id),
        )
    }

    /// `tools/call`: whether it failed, and its `structuredContent`.
    fn call(&mut self, tool: &str, arguments: &Value) -> (bool, Value) {
        match self.request("tools/call", json!({"name": tool, "arguments": arguments})) {
            (200, Some(message)) => {
                let result = &message["result"];
                (
                    result["isError"] == true,
                    result["structuredContent"].clone(),
                )
            }
            (status, message) => panic!("tools/call {tool}: HTTP {status}, {message:?}"),
        }
    }
}

/// `exograph credential issue --as <chain's actor> --for ...`: the token.
fn issue(root: &Path, chain: &str) -> String {
    let identities: Vec<&str> = chain.split(" > ").collect();
    let (actor, before) = identities.split_last().unwrap();
    let mut args = vec![
        "credential",
        "issue",
        "--root",
        root.to_str().unwrap(),
        "--as",
        actor,
    ];
    for earlier in before {
        args.extend(["--for", earlier]);
    }
    let out = Command::new(ui_binary::binary())
        .args(&args)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let printed: Value = serde_json::from_slice(&out.stdout).unwrap();
    printed["token"].as_str().unwrap().to_string()
}

fn strings(value: &Value) -> Vec<String> {
    value
        .as_array()
        .unwrap_or_else(|| panic!("not a list: {value}"))
        .iter()
        .map(|v| v.as_str().unwrap().to_string())
        .collect()
}

/// Whether a chain is one person, the only caller the UI writes for.
fn is_person(chain: &str) -> bool {
    chain.starts_with("person:") && !chain.contains(" > ")
}

/// One observation a write test appends, cited by a code anchor so any caller may.
fn one_line(commit: &str, word: &str) -> Value {
    json!([{
        "category": "fact",
        "text": format!("The {word} check cites code://{REPO}/src/lib.rs#L1@{commit}"),
        "provenance": "stated",
    }])
}

// ---------------------------------------------------------------------------
// Hosted: /api against /mcp, caller by caller
// ---------------------------------------------------------------------------

#[test]
fn over_http_every_tool_answers_the_api_as_it_answers_mcp_for_every_caller() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    for who in &CALLERS {
        let token = issue(&root, who.chain);
        let mut mcp = Mcp::open(&server, &token);

        // The session names the caller and exactly the vaults 7.3 gives it.
        let session = server.session(&token);
        assert_eq!(session.status, 200, "{}: {}", who.chain, session.body);
        let session = session.json();
        assert_eq!(session["mode"], "hosted");
        assert_eq!(session["caller"]["identity_trust"], "credential");
        let chain: Vec<String> = who.chain.split(" > ").map(str::to_string).collect();
        assert_eq!(strings(&session["caller"]["chain"]), chain, "{}", who.chain);
        assert_eq!(
            strings(&session["vaults"]["read"]),
            who.reads,
            "{}",
            who.chain
        );
        assert_eq!(
            strings(&session["vaults"]["write"]),
            who.writes,
            "{}",
            who.chain
        );

        // The words the API served this caller: every one of its vaults' words, or the
        // comparison above would hold for answers that serve nothing.
        let mut served: Vec<&str> = Vec::new();
        for (tool, args) in reads() {
            let what = format!("{} {tool} {args}", who.chain);
            let (failed, over_mcp) = mcp.call(tool, &args);
            let over_api = server.api(&token, tool, &args, &[]);
            let body = over_api.json();
            assert_eq!(
                comparable(tool, &body),
                comparable(tool, &over_mcp),
                "{what}"
            );
            if failed {
                let code = over_mcp["error"]["code"].as_str().unwrap();
                assert_eq!(over_api.status, status_of(code).as_u16(), "{what}");
            } else {
                assert_eq!(over_api.status, 200, "{what}");
            }
            // Nothing of a vault outside the caller's reach is in either answer.
            let text = body.to_string();
            for (vault, _, word) in NOTES {
                if !who.reads.contains(&vault) {
                    assert!(!text.contains(word), "{what}: holds {word} of {vault}");
                } else if text.contains(word) && !served.contains(&word) {
                    served.push(word);
                }
            }
        }
        let mut expected: Vec<&str> = NOTES
            .iter()
            .filter(|(vault, _, _)| who.reads.contains(vault))
            .map(|(_, _, word)| *word)
            .collect();
        expected.sort_unstable();
        served.sort_unstable();
        assert_eq!(served, expected, "{}: the words served", who.chain);

        // `status`'s author, compared apart: the same caller, its own client.
        let (_, over_mcp) = mcp.call("status", &json!({"verbosity": "detailed"}));
        let over_api = server
            .api(&token, "status", &json!({"verbosity": "detailed"}), &[])
            .json();
        for field in ["actor", "chain", "kind", "identity_trust", "owners"] {
            assert_eq!(
                over_api["author"][field], over_mcp["author"][field],
                "{} {field}",
                who.chain
            );
        }
        assert_eq!(
            over_api["author"]["harness"],
            format!("exograph-ui {}", version()),
            "{}",
            who.chain
        );
    }
}

#[test]
fn over_http_a_write_is_accepted_or_refused_alike_in_every_vault() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    for (c, who) in CALLERS.iter().enumerate() {
        let token = issue(&root, who.chain);
        let mut mcp = Mcp::open(&server, &token);
        for (v, (vault, _, _)) in NOTES.iter().enumerate() {
            let what = format!("{} writing to {vault}", who.chain);
            let args = |route: &str| {
                json!({
                    "vault": vault,
                    "note": format!("{route}-{c}-{v}.md"),
                    "title": format!("Written over {route} {c} {v}"),
                    "observations": one_line(&o.commit, route),
                })
            };
            let (mcp_failed, over_mcp) = mcp.call("note_append", &args("mcp"));
            let over_api = server.api(&token, "note_append", &args("api"), &[]);
            let body = over_api.json();
            let file = root
                .join("vaults")
                .join(vault)
                .join(format!("api-{c}-{v}.md"));
            let may = who.writes.contains(vault);
            assert_eq!(!mcp_failed, may, "{what} over MCP: {over_mcp}");
            // The UI writes only as a person, a chain of one (design spec 8.4): an agent,
            // or a person through an agent, is refused in every vault and writes nothing.
            if !is_person(who.chain) {
                assert_eq!(over_api.status, 403, "{what}: {body}");
                assert_eq!(body["error"]["code"], "refused", "{what}");
                assert!(!file.exists(), "{what}: a refused write left {file:?}");
                continue;
            }
            if may {
                assert_eq!(over_api.status, 200, "{what}: {body}");
                for field in ["actor", "chain", "kind", "identity_trust"] {
                    assert_eq!(
                        body["author"][field], over_mcp["author"][field],
                        "{what}: {field}"
                    );
                }
                assert_eq!(body["vault"], *vault, "{what}");
                assert!(file.is_file(), "{what}: the note was not written");
            } else {
                assert_eq!(
                    body["error"]["code"], over_mcp["error"]["code"],
                    "{what}: {body} against {over_mcp}"
                );
                let code = body["error"]["code"].as_str().unwrap();
                assert_eq!(over_api.status, status_of(code).as_u16(), "{what}");
                assert!(!file.exists(), "{what}: a refused write left {file:?}");
            }
        }
    }
}

#[test]
fn a_hosted_session_loses_team_access_on_the_next_request() {
    let o = org();
    let root = o.t.root.dir();
    let token = issue(root, "person:alice");
    let server = Server::hosted(root, true);
    let args = json!({"note":"oncall.md","vault":"team/platform"});
    let before = server.api(&token, "read", &args, &[]);
    assert_eq!(before.status, 200, "{}", before.body);
    assert!(before.json()["text"].as_str().unwrap().contains("teamword"));
    let search = || {
        let query = json!({"query":"teamword","scope":["notes"]});
        let answer = server.api(&token, "search", &query, &[]);
        assert_eq!(answer.status, 200, "{}", answer.body);
        answer.json()
    };
    assert_eq!(search()["hits"][0]["loc"]["vault"], "team/platform");

    let path = root.join("exograph.toml");
    let config = std::fs::read_to_string(&path).unwrap();
    let changed = config.replacen(
        "[people.alice]\nteams = [\"platform\"]",
        "[people.alice]",
        1,
    );
    std::fs::write(path, changed).unwrap();

    let after = server.api(&token, "read", &args, &[]);
    assert_eq!(after.status, 404, "{}", after.body);
    assert_eq!(after.json()["error"]["code"], "not_found");
    assert_eq!(search()["hits"], json!([]));
    let session = server.session(&token);
    assert_eq!(session.status, 200);
    let vaults = &session.json()["vaults"];
    assert_eq!(
        strings(&vaults["read"]),
        [
            "agent/alice-assistant",
            "agent/narrow",
            "org",
            "person/alice"
        ]
    );
    assert_eq!(strings(&vaults["write"]), ["person/alice", "org"]);
}

#[test]
fn api_success_and_error_bodies_keep_the_byte_budget_with_multibyte_text() {
    use exograph::error::ERROR_TEXT_KEEPS;
    use exograph::mcp::support::ANSWER_MAX_BYTES;

    // Fewer characters than the cap, more bytes. Both answers have to shorten
    // the text without breaking UTF-8 or losing the rest of the envelope.
    let long = "é".repeat(ANSWER_MAX_BYTES * 3 / 4);
    let note = format!("# Large\n\n{long}\n");
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path(), ORG);
    write_file(&t, "person/alice", "large.md", &note);
    let report = sync_all(&t.root, &t.lease(), &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
    ui_binary::sync_candidate(tmp.path());

    let caller = Caller::local(Chain::parse("person:alice").unwrap());
    let mut ctx = Ctx::open_as(t.root.clone(), Some(caller), false).unwrap();
    let args = json!({"note":"large.md"});
    let expected = call_tool(&mut ctx, "read", &args).unwrap();
    assert_eq!(expected["cut"], true);

    let token = issue(tmp.path(), "person:alice");
    let server = Server::hosted(tmp.path(), true);
    let read = server.api(&token, "read", &args, &[]);
    assert_eq!(read.status, 200);
    assert!(read.body.len() <= ANSWER_MAX_BYTES);
    assert_eq!(read.json(), expected);

    // The extra ASCII byte puts the error's byte limit inside an é.
    let args = json!({"observations":[{"provenance":format!("x{long}")}]});
    let refused = server.api(&token, "note_append", &args, &[]);
    assert_eq!(refused.status, 400);
    assert!(refused.body.len() <= ANSWER_MAX_BYTES);
    let error = &refused.json()["error"];
    assert_eq!(error["code"], "invalid_argument");
    assert_eq!(error["field"], "observations[0].provenance");
    let prefix = "observations[0].provenance: is \"x";
    let kept = "é".repeat((ERROR_TEXT_KEEPS - prefix.len()) / "é".len());
    assert_eq!(error["message"], format!("{prefix}{kept}..."));
}

#[test]
fn a_person_writing_through_the_ui_is_a_human_author_with_the_uis_harness() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    let token = issue(&root, "person:carol");
    let args = json!({"note": "mine.md", "title": "Mine", "observations": one_line(&o.commit, "human"),
                      "verbosity": "detailed"});
    let answer = server.api(&token, "note_append", &args, &[]);
    assert_eq!(answer.status, 200, "{}", answer.body);
    let body = answer.json();
    assert_eq!(body["vault"], "person/carol");
    assert_eq!(body["author"]["kind"], "human");
    assert_eq!(body["author"]["actor"], "person:carol");
    assert_eq!(body["author"]["identity_trust"], "credential");
    assert_eq!(
        body["author"]["harness"],
        format!("exograph-ui {}", version())
    );
    let text = strings(&body["text"]).join("\n");
    assert!(text.contains("#stated"), "{text}");
}

// ---------------------------------------------------------------------------
// Hosted: write sessions
// ---------------------------------------------------------------------------

/// Fails unless `answer` is the `404` of a write session this credential cannot use.
fn assert_no_session(answer: &Answer, what: &str) {
    assert_eq!(answer.status, 404, "{what}: {}", answer.body);
    let body = answer.json();
    assert_eq!(body["error"]["code"], "not_found", "{what}");
    assert!(
        body["error"]["message"]
            .as_str()
            .unwrap()
            .starts_with("no write session with that id is open for this credential"),
        "{what}: {body}"
    );
}

/// The notes in a detailed write's `served`, as `vault/path`.
fn served_notes(answer: &Value) -> Vec<String> {
    answer["served"]["notes"]
        .as_array()
        .unwrap_or_else(|| panic!("no served notes: {answer}"))
        .iter()
        .map(|n| {
            format!(
                "{}/{}",
                n["vault"].as_str().unwrap(),
                n["path"].as_str().unwrap()
            )
        })
        .collect()
}

#[test]
fn over_http_a_write_session_is_its_credentials_until_it_ends() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    let tokens: Vec<String> = CALLERS.iter().map(|who| issue(&root, who.chain)).collect();
    let mut contract = Contract::load();
    for (c, who) in CALLERS.iter().enumerate() {
        let (token, other) = (&tokens[c], &tokens[(c + 1) % tokens.len()]);
        let what = who.chain;
        // Any caller may open one: reads in it are reads as anywhere else; only a write
        // in it follows the UI's rule.
        let answer = server.open_write(token);
        assert_eq!(answer.status, 200, "{what}: {}", answer.body);
        assert_eq!(answer.header("cache-control"), Some("no-store"), "{what}");
        let opened = answer.json();
        let name = contract.response_of("session_new");
        contract.assert_valid(&name, &opened, what);
        let id = opened["session"].as_str().unwrap();
        let (vault, path, _) = NOTES
            .iter()
            .find(|(v, _, _)| who.reads.contains(v))
            .unwrap();
        let read = json!({"vault": vault, "note": path});
        let in_it =
            |token: &str, id: &str| server.api(token, "read", &read, &[("Exograph-Session", id)]);
        // Another credential can neither use nor end it, and learns nothing from trying:
        // it is answered as an id never opened.
        assert_no_session(
            &in_it(other, id),
            &format!("{what}'s session used by another"),
        );
        assert_no_session(
            &server.close_write(other, id),
            &format!("{what}'s session ended by another"),
        );
        let never = "0".repeat(32);
        assert_no_session(&in_it(token, &never), what);
        assert_no_session(&server.close_write(token, &never), what);
        // Its owner still has it.
        let own = in_it(token, id);
        assert_eq!(own.status, 200, "{what}: {}", own.body);
        let closed = server.close_write(token, id);
        assert_eq!(closed.status, 200, "{what}: {}", closed.body);
        let name = contract.response_of("session_close");
        contract.assert_valid(&name, &closed.json(), what);
        assert_no_session(&server.close_write(token, id), &format!("{what}, ended"));
        assert_no_session(&in_it(token, id), &format!("{what}, ended"));
        contract.assert_valid("ErrorBody", &in_it(token, id).json(), what);
    }
    // The body the client sends is the route's request type, and no other object is.
    let mut names = Vec::new();
    refs(&contract.doc["routes"]["session_new"], &mut names);
    let request = names[0].strip_prefix("#/$defs/").unwrap();
    assert!(contract.def(request).is_object());
    assert_eq!(contract.check(request, &json!({})), Vec::<String>::new());
    assert!(!contract.check(request, &json!({"vault": "org"})).is_empty());
}

#[test]
fn over_http_a_composers_write_records_what_its_session_served() {
    let o = org_with_files(&[("README.md", "Payment notes\n")]);
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    let token = issue(&root, "person:carol");
    // The tab browses a note in the credential's API session.
    let browsed = server.api(&token, "read", &json!({"note": "handbook.md"}), &[]);
    assert_eq!(browsed.status, 200, "{}", browsed.body);
    // The composer reads its target note in its own session.
    let id = server.opened(&token);
    let header = [("Exograph-Session", id.as_str())];
    let target = json!({"vault": "person/carol", "note": "carol.md"});
    let checksum = |header: &[(&str, &str)]| {
        let read = server.api(&token, "read", &target, header);
        assert_eq!(read.status, 200, "{}", read.body);
        read.json()["loc"]["checksum"].as_str().unwrap().to_string()
    };
    let first = checksum(&header);
    // A second composer on the same tab opens an unrelated source. It must
    // neither contribute evidence to the first nor end when the first writes.
    let other = server.opened(&token);
    assert_ne!(id, other);
    let source = server.api(
        &token,
        "read",
        &json!({"repo": REPO, "path": "README.md"}),
        &[("Exograph-Session", &other)],
    );
    assert_eq!(source.status, 200, "{}", source.body);
    assert_eq!(source.json()["loc"]["path"], "README.md");
    let append = |checksum: &str, header: &[(&str, &str)]| {
        server.api(
            &token,
            "note_append",
            &json!({"vault": "person/carol", "note": "carol.md", "verbosity": "detailed",
                    "expected_checksum": checksum, "model": "some-model",
                    "observations": one_line(&o.commit, "composed")}),
            header,
        )
    };
    // The note changes before the person sends: the write is stale, and the session
    // stays open for the composer to read the note again and resend.
    let file = root.join("vaults/person/carol/carol.md");
    let mut text = std::fs::read_to_string(&file).unwrap();
    text = text.replace("## Relations", &format!(
        "- [fact] Edited meanwhile, citing code://{REPO}/src/lib.rs#L1@{} #stated\n\n## Relations",
        o.commit
    ));
    std::fs::write(&file, text).unwrap();
    let stale = append(&first, &header);
    assert_eq!(stale.status, 409, "{}", stale.body);
    assert_eq!(stale.json()["error"]["code"], "stale_checksum");
    let again = checksum(&header);
    assert_ne!(again, first);
    let composed = append(&again, &header);
    assert_eq!(composed.status, 200, "{}", composed.body);
    let body = composed.json();
    Contract::load().assert_valid("AppendResult", &body, "a write in a session");
    assert_eq!(body["author"]["kind"], "human");
    assert_eq!(body["author"]["actor"], "person:carol");
    assert_eq!(body["author"]["chain"], json!(["person:carol"]));
    assert_eq!(body["author"]["identity_trust"], "credential");
    assert!(body["author"].get("model").is_none());
    let expected = json!({
        "code": [], "commits": [], "tools": {"read": 2},
        "notes": [
            {"vault": "person/carol", "path": "carol.md", "checksum": first},
            {"vault": "person/carol", "path": "carol.md", "checksum": again}
        ]
    });
    assert_eq!(body["served"], expected);
    // The stale attempt must leave no entry in Carol's write log.
    let records = root.join("vaults/person/carol/.exograph");
    let logs = walk_files(&records.join("writes"));
    assert_eq!(logs.len(), 1);
    let read_entry = |path: &Path| -> Value {
        let log = std::fs::read_to_string(path).unwrap();
        assert_eq!(log.lines().count(), 1, "{log}");
        serde_json::from_str(&log).unwrap()
    };
    let entry = read_entry(&logs[0]);
    assert_eq!(entry["id"], body["write_id"]);
    assert_eq!(entry["author"], body["author"]["id"]);
    assert_eq!(entry["before"], again);
    assert_eq!(entry["after"], body["checksum"]);
    assert_eq!(entry["served"], expected);
    let author = entry["author"].as_str().unwrap();
    let record = std::fs::read_to_string(records.join(format!("authors/{author}.md"))).unwrap();
    assert!(
        !record.lines().any(|line| line.starts_with("model:")),
        "{record}"
    );
    for field in [
        "kind: human",
        "actor: person:carol",
        "chain: person:carol",
        "identity_trust: credential",
        &format!("harness: exograph-ui {}", version()),
        "harness_trust: client-reported",
    ] {
        assert!(
            record.lines().any(|line| line == field),
            "{field} in {record}"
        );
    }
    // The write ended the session.
    let after = append(body["checksum"].as_str().unwrap(), &header);
    assert_no_session(&after, "after its write");
    let cancelled = server.opened(&token);
    assert_eq!(server.close_write(&token, &cancelled).status, 200);
    assert_no_session(
        &append(
            body["checksum"].as_str().unwrap(),
            &[("Exograph-Session", &cancelled)],
        ),
        "after cancelling a composer",
    );
    // The second composer still has exactly the source it read.
    let second = server.api(
        &token,
        "note_append",
        &json!({"vault": "person/carol", "note": "source.md", "title": "Source",
                "verbosity": "detailed", "observations": one_line(&o.commit, "source")}),
        &[("Exograph-Session", &other)],
    );
    assert_eq!(second.status, 200, "{}", second.body);
    assert_eq!(
        second.json()["served"],
        json!({
            "code": [format!("code://{REPO}/README.md@{}", o.commit)],
            "notes": [], "commits": [], "tools": {"read": 1}
        })
    );
    // Without the header, a write is the credential's API session's, which served the
    // browsed note and nothing the composer read.
    let browsing = server.api(
        &token,
        "note_append",
        &json!({"note": "browsing.md", "title": "Browsing", "verbosity": "detailed",
                "observations": one_line(&o.commit, "browsing")}),
        &[],
    );
    assert_eq!(browsing.status, 200, "{}", browsing.body);
    assert_eq!(
        browsing.json()["served"],
        json!({
            "code": [], "commits": [], "tools": {"read": 1},
            "notes": [{"vault": "org", "path": "handbook.md",
                       "checksum": browsed.json()["loc"]["checksum"]}]
        })
    );
    // Each session has its own log and persists exactly the evidence it reports.
    let mut logs: Vec<_> = walk_files(&root.join("vaults"))
        .into_iter()
        .filter(|path| path.to_string_lossy().contains("/.exograph/writes/"))
        .map(|path| read_entry(&path))
        .collect();
    assert_eq!(logs.len(), 3, "{logs:?}");
    for reply in [body, second.json(), browsing.json()] {
        let index = logs
            .iter()
            .position(|entry| entry["id"] == reply["write_id"])
            .unwrap_or_else(|| panic!("missing write {} in {logs:?}", reply["write_id"]));
        let entry = logs.swap_remove(index);
        assert_eq!(entry["served"], reply["served"]);
        assert_eq!(entry["author"], reply["author"]["id"]);
        assert_eq!(entry["after"], reply["checksum"]);
    }
}

/// The files under `dir`, at any depth.
fn walk_files(dir: &Path) -> Vec<std::path::PathBuf> {
    let mut out = Vec::new();
    for entry in std::fs::read_dir(dir).unwrap() {
        let path = entry.unwrap().path();
        if path.is_dir() {
            out.extend(walk_files(&path));
        } else {
            out.push(path);
        }
    }
    out
}

#[test]
fn over_http_a_write_in_a_session_is_a_persons_stated_lines() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    let carol = issue(&root, "person:carol");
    let id = server.opened(&carol);
    let header = [("Exograph-Session", id.as_str())];
    let mut hunch = one_line(&o.commit, "guessed");
    hunch[0]["provenance"] = json!("hunch");
    let args = json!({"note": "guess.md", "title": "Guess", "observations": hunch});
    for extra in [&header[..], &[]] {
        let refused = server.api(&carol, "note_append", &args, extra);
        assert_eq!(refused.status, 400, "{}", refused.body);
        let error = refused.json();
        Contract::load().assert_valid("ErrorBody", &error, "a hunch");
        assert_eq!(error["error"]["code"], "invalid_argument");
        assert_eq!(error["error"]["field"], "observations[0].provenance");
        assert!(!root.join("vaults/person/carol/guess.md").exists());
    }
    // A refused write leaves the session open; `model` is no part of a person's write.
    let written = server.api(
        &carol,
        "note_append",
        &json!({"note": "mine.md", "title": "Mine", "model": "some-model",
                "observations": one_line(&o.commit, "mine")}),
        &header,
    );
    assert_eq!(written.status, 200, "{}", written.body);
    assert_eq!(written.json()["author"]["kind"], "human");
    assert!(
        written.json()["author"].get("model").is_none(),
        "{}",
        written.body
    );
    let text = std::fs::read_to_string(root.join("vaults/person/carol/mine.md")).unwrap();
    assert!(!text.contains("some-model"), "{text}");
    // An agent, or a person through one, may open a session and read in it, and is
    // refused a write in it; the session stays open.
    for chain in ["agent:juno", "person:alice > agent:narrow"] {
        let token = issue(&root, chain);
        let id = server.opened(&token);
        let header = [("Exograph-Session", id.as_str())];
        let refused = server.api(
            &token,
            "note_append",
            &json!({"note": "agent.md", "title": "Agent",
                    "observations": one_line(&o.commit, "agent")}),
            &header,
        );
        assert_eq!(refused.status, 403, "{chain}: {}", refused.body);
        assert_eq!(refused.json()["error"]["code"], "refused", "{chain}");
        let read = server.api(&token, "status", &json!({}), &header);
        assert_eq!(read.status, 200, "{chain}: {}", read.body);
    }
}

/// A call may already have its session turn and still be waiting behind UI writers.
/// Cancelling it then must free the turn without writing a note or logging a call.
#[test]
fn cancelling_an_mcp_write_waiting_for_an_inspector_slot() {
    let o = org();
    let root = o.t.root.dir();
    let server = Server::hosted(root, true);
    let token = issue(root, "person:alice");
    let auth = format!("Bearer {token}");
    let mut mcp = Mcp::open(&server, &token);
    let args = |i: usize| {
        json!({
            "note": format!("queued-{i}.md"), "title": format!("Queued {i}"),
            "observations": one_line(&o.commit, "waiting")
        })
    };
    let sessions: Vec<_> = (0..4).map(|_| server.opened(&token)).collect();
    let held = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(root.join(".lock"))
        .unwrap();
    held.lock().unwrap();
    let mut writers = Vec::new();
    for (i, session) in sessions.iter().enumerate() {
        writers.push(server.start_request(
            "POST",
            "/api/note_append",
            &[
                ("Authorization", &auth),
                ("Content-Type", "application/json"),
                ("Exograph-Session", session),
            ],
            &args(i).to_string(),
        ));
    }
    // Each connection must still be waiting on the vault lock.
    for writer in &writers {
        writer
            .set_read_timeout(Some(Duration::from_millis(100)))
            .unwrap();
        let err = writer.peek(&mut [0u8; 1]).unwrap_err();
        assert!(matches!(
            err.kind(),
            std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
        ));
        writer.set_read_timeout(Some(ANSWER)).unwrap();
    }
    let id = mcp.next_id;
    mcp.next_id += 1;
    let call = server.send(
        "POST",
        "/mcp",
        &[
            ("Authorization", &auth),
            ("Content-Type", "application/json"),
            ("Accept", "application/json, text/event-stream"),
            ("Mcp-Session-Id", mcp.session.as_ref().unwrap()),
            ("MCP-Protocol-Version", "2025-06-18"),
        ],
        &json!({"jsonrpc":"2.0","id":id,"method":"tools/call",
        "params":{"name":"note_append","arguments":args(4),
        "_meta":{"io.modelcontextprotocol/clientInfo":{"name":"withdrawn","version":"1"}}}})
        .to_string(),
        Some(&|body| body.contains("id:")),
    );
    assert_eq!(call.status, 200);
    assert!(message_with_id(&call.body, id).is_none());
    let (status, _) = mcp.post(
        &json!({"jsonrpc":"2.0","method":"notifications/cancelled",
        "params":{"requestId":id,"reason":"test"}}),
        None,
    );
    assert_eq!(status, 202);
    // A later read in the same session can run while all four writes are still blocked.
    assert!(!mcp.call("status", &json!({})).0);
    // A stateless request waits for the same permit, even for schema validation.
    let mut direct = server.start_request(
        "POST",
        "/mcp",
        &[
            ("Authorization", &auth),
            ("Content-Type", "application/json"),
            ("Accept", "application/json, text/event-stream"),
            ("MCP-Protocol-Version", "2026-07-28"),
            ("Mcp-Method", "tools/call"),
            ("Mcp-Name", "note_append"),
        ],
        &json!({"jsonrpc":"2.0","id":10,"method":"tools/call","params":{
            "name":"note_append","arguments":{}, "_meta":{
                "io.modelcontextprotocol/protocolVersion":"2026-07-28",
                "io.modelcontextprotocol/clientCapabilities":{},
                "io.modelcontextprotocol/clientInfo":{"name":"direct","version":"1"}
            }
        }})
        .to_string(),
    );
    direct
        .set_read_timeout(Some(Duration::from_millis(300)))
        .unwrap();
    let mut reply = String::new();
    let err = direct.read_to_string(&mut reply).unwrap_err();
    assert!(matches!(
        err.kind(),
        std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
    ));
    assert!(message_with_id(&reply, 10).is_none(), "{reply}");
    drop(held);
    direct.set_read_timeout(Some(ANSWER)).unwrap();
    direct.read_to_string(&mut reply).unwrap();
    let result = message_with_id(&reply, 10).unwrap_or_else(|| panic!("{reply}"));
    assert_eq!(result["result"]["isError"], true, "{result}");
    for mut writer in writers {
        let mut response = String::new();
        writer.read_to_string(&mut response).unwrap();
        assert!(response.starts_with("HTTP/1.1 200"), "{response}");
    }
    let vault = root.join("vaults/person/alice");
    for i in 0..4 {
        assert!(vault.join(format!("queued-{i}.md")).exists());
    }
    assert!(!vault.join("queued-4.md").exists());
    // Recording is asynchronous. Wait for the two HTTP calls we expect.
    let started = Instant::now();
    loop {
        let trace = server
            .send(
                "GET",
                "/api/trace?own=1",
                &[("Authorization", &auth)],
                "",
                None,
            )
            .json();
        let events = trace["events"].as_array().unwrap();
        let status = events
            .iter()
            .any(|e| e["tool"] == "status" && e["ok"] == true && e["client"] == "parity-check 1");
        let writes: Vec<_> = events
            .iter()
            .filter(|e| e["tool"] == "note_append" && e["via"] != "ui")
            .collect();
        if status && !writes.is_empty() {
            assert_eq!(writes.len(), 1, "{trace}");
            assert_eq!(writes[0]["client"], "direct 1", "{trace}");
            assert_eq!(writes[0]["ok"], false, "{trace}");
            break;
        }
        assert!(started.elapsed() < Duration::from_secs(5), "{trace}");
        std::thread::sleep(Duration::from_millis(10));
    }
}

#[test]
fn over_http_a_lines_write_sessions_and_mcp_sessions_share_one_cap() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    let alice = issue(&root, "person:alice");
    let auth = format!("Bearer {alice}");
    let exchanged = server.send(
        "POST",
        "/credential/exchange",
        &[
            ("Authorization", &auth),
            ("Content-Type", "application/json"),
        ],
        &json!({"agent": "alice-assistant"}).to_string(),
        None,
    );
    assert_eq!(exchanged.status, 200, "{}", exchanged.body);
    let child = exchanged.json()["token"].as_str().unwrap().to_string();
    // One MCP session, then write sessions from alice and the credential exchanged from
    // her in turn until one is refused: how many depends on the descriptors the server
    // has free, at most 32 in all.
    let _mcp = Mcp::open(&server, &alice);
    let mut open = Vec::new();
    let mut refused = None;
    for i in 0..exograph::mcp::http::MAX_SESSIONS_PER_LINE {
        let token = if i % 2 == 0 { &alice } else { &child };
        let answer = server.open_write(token);
        if answer.status != 200 {
            refused = Some(answer);
            break;
        }
        open.push((
            token.clone(),
            answer.json()["session"].as_str().unwrap().to_string(),
        ));
    }
    let full = refused.expect("the MCP session and the write sessions share the line's cap");
    assert_eq!(full.status, 429, "{}", full.body);
    assert_eq!(full.json()["error"]["code"], "refused");
    assert_eq!(full.header("cache-control"), Some("no-store"));
    assert_eq!(full.header("x-content-type-options"), Some("nosniff"));
    assert!(
        full.json()["error"]["message"]
            .as_str()
            .unwrap()
            .contains("DELETE /api/session/<id>")
    );
    Contract::load().assert_valid("ErrorBody", &full.json(), "a full line");
    assert!(!open.is_empty(), "no write session opened");
    // The line is full for MCP too, and for both credentials; another line is not.
    let initialize = |token: &str| {
        let mut client = Mcp {
            server: &server,
            token: token.to_string(),
            session: None,
            next_id: 1,
        };
        client
            .request(
                "initialize",
                json!({"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "cap-check", "version": "1"}}),
            )
            .0
    };
    assert_eq!(initialize(&alice), 429);
    assert_eq!(server.open_write(&child).status, 429);
    let carol = issue(&root, "person:carol");
    server.opened(&carol);
    // A session is its credential's, not its line's; ending one makes room.
    let (owner, id) = open.pop().unwrap();
    let other = if owner == alice { &child } else { &alice };
    assert_no_session(&server.close_write(other, &id), "ended by its line");
    assert_eq!(server.close_write(&owner, &id).status, 200);
    assert_eq!(initialize(&alice), 200);
    assert_eq!(server.open_write(&alice).status, 429);
}

#[test]
fn over_http_the_session_routes_take_their_method_body_and_token() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    let token = issue(&root, "person:alice");
    let auth = format!("Bearer {token}");
    let get = server.send(
        "GET",
        "/api/session/new",
        &[("Authorization", &auth)],
        "",
        None,
    );
    assert_eq!(get.status, 405);
    assert_eq!(get.header("allow"), Some("POST"));
    let id = server.opened(&token);
    let post = server.send(
        "POST",
        &format!("/api/session/{id}"),
        &[("Authorization", &auth)],
        "",
        None,
    );
    assert_eq!(post.status, 405);
    assert_eq!(post.header("allow"), Some("DELETE"));
    // A body with no type, or arguments, is refused; no body at all is `{}`.
    let json = ("Content-Type", "application/json");
    let plain = server.send(
        "POST",
        "/api/session/new",
        &[("Authorization", &auth), ("Content-Type", "text/plain")],
        "{}",
        None,
    );
    assert_eq!(plain.status, 415, "{}", plain.body);
    let args = server.send(
        "POST",
        "/api/session/new",
        &[("Authorization", &auth), json],
        "{\"vault\": \"org\"}",
        None,
    );
    assert_eq!(args.status, 400, "{}", args.body);
    assert_eq!(args.json()["error"]["field"], "body");
    let empty = server.send(
        "POST",
        "/api/session/new",
        &[("Authorization", &auth)],
        "",
        None,
    );
    assert_eq!(empty.status, 200, "{}", empty.body);
    // Without a good token, nothing.
    for (method, path) in [
        ("POST", "/api/session/new".to_string()),
        ("DELETE", format!("/api/session/{id}")),
    ] {
        for headers in [vec![json], vec![("Authorization", "Bearer nope"), json]] {
            let answer = server.send(method, &path, &headers, "{}", None);
            assert_eq!(answer.status, 401, "{method} {path}: {}", answer.body);
        }
    }
    // The session is still there for its owner.
    assert_eq!(server.close_write(&token, &id).status, 200);
}

// ---------------------------------------------------------------------------
// Hosted: the transport
// ---------------------------------------------------------------------------

#[test]
fn over_http_no_api_route_answers_without_a_good_token() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    let mut routes: Vec<String> = TOOL_NAMES.iter().map(|t| format!("/api/{t}")).collect();
    routes.extend(["/api/session".to_string(), "/api/nothing".to_string()]);
    for route in &routes {
        // A credential for each route: ten wrong tokens for one id from one source would
        // be answered 429 (contract 7.4), which is tested with /mcp.
        let token = issue(&root, "person:alice");
        let mut wrong = token.clone();
        let last = wrong.pop().unwrap();
        wrong.push(if last == '0' { '1' } else { '0' });
        for auth in [
            None,
            Some(format!("Bearer {wrong}")),
            Some(format!("Basic {token}")),
        ] {
            let mut headers = vec![
                ("Content-Type", "application/json"),
                // Headers a proxy or a client might add to name a user: none is read.
                ("X-Forwarded-User", "person:alice"),
                ("X-Exograph-As", "person:alice"),
            ];
            if let Some(auth) = &auth {
                headers.push(("Authorization", auth));
            }
            // Every method: authentication comes before any routing by method.
            for method in ["POST", "GET", "HEAD"] {
                let body = if method == "POST" { "{}" } else { "" };
                let answer = server.send(method, route, &headers, body, None);
                assert_eq!(
                    answer.status, 401,
                    "{method} {route} {auth:?}: {}",
                    answer.body
                );
                assert_eq!(answer.header("www-authenticate"), Some("Bearer"));
                if method != "HEAD" {
                    assert_eq!(answer.json()["error"]["message"], "unauthorized");
                }
            }
        }
    }
}

#[test]
fn over_http_the_api_answers_its_own_page_and_no_other_origin_or_host() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    let token = issue(&root, "person:alice");
    let port = server.addr.rsplit(':').next().unwrap().to_string();
    let own_http = format!("http://{}", server.addr);
    let own_https = format!("https://{}", server.addr);
    let own_localhost = format!("http://localhost:{port}");
    for origin in [own_http.as_str(), own_https.as_str()] {
        let answer = server.api(&token, "status", &json!({}), &[("Origin", origin)]);
        assert_eq!(answer.status, 200, "{origin}: {}", answer.body);
    }
    // localhost names the server too, but a page at it is another origin than the
    // Host this request gives.
    let other_port = format!("http://127.0.0.1:{}", port.parse::<u16>().unwrap() ^ 1);
    for origin in [
        "http://evil.example",
        "null",
        other_port.as_str(),
        own_localhost.as_str(),
        "http://127.0.0.1",
        "file://",
    ] {
        let answer = server.api(&token, "status", &json!({}), &[("Origin", origin)]);
        assert_eq!(answer.status, 403, "{origin}: {}", answer.body);
        assert_eq!(answer.json()["error"]["code"], "refused");
    }
    let answer = server.api(&token, "status", &json!({}), &[("Host", "evil.example")]);
    assert_eq!(answer.status, 403, "{}", answer.body);
    // Two Origin headers are no origin the server can trust.
    let answer = server.api(
        &token,
        "status",
        &json!({}),
        &[("Origin", own_http.as_str()), ("Origin", own_http.as_str())],
    );
    assert_eq!(answer.status, 403);
    // The MCP endpoint keeps refusing every Origin, its own server's included.
    let auth = format!("Bearer {token}");
    let answer = server.send(
        "POST",
        "/mcp",
        &[
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
            ("Accept", "application/json, text/event-stream"),
            ("Origin", own_http.as_str()),
        ],
        &json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "page", "version": "1"}}})
        .to_string(),
        None,
    );
    assert_eq!(answer.status, 403);
}

#[test]
fn over_http_the_api_refuses_what_is_not_a_json_call() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    let token = issue(&root, "person:alice");
    let auth = format!("Bearer {token}");
    let plain = server.send(
        "POST",
        "/api/search",
        &[("Authorization", &auth), ("Content-Type", "text/plain")],
        "{\"query\": \"rule\"}",
        None,
    );
    assert_eq!(plain.status, 415, "{}", plain.body);
    // A body that says it is over the limit is refused before it is read. (A chunked
    // body is cut off by the same limit as it is read; not tested over a socket, where the
    // server's close with unread bytes can reset the connection before the answer.)
    let limit = exograph::mcp::api::API_BODY_LIMIT;
    let mut stream = TcpStream::connect(&server.addr).unwrap();
    stream.set_read_timeout(Some(ANSWER)).unwrap();
    write!(
        stream,
        "POST /api/search HTTP/1.1\r\nHost: {}\r\nAuthorization: {auth}\r\n\
         Content-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        server.addr,
        limit + 1
    )
    .unwrap();
    let mut line = String::new();
    BufReader::new(stream).read_line(&mut line).unwrap();
    assert!(line.starts_with("HTTP/1.1 413"), "{line}");
    // Route, method and media checks precede body collection.
    for (route, status) in [("session", 405), ("unknown", 404), ("status", 415)] {
        let mut stream = TcpStream::connect(&server.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        write!(
            stream,
            "POST /api/{route} HTTP/1.1\r\nHost: {}\r\nAuthorization: {auth}\r\n\
             Content-Type: text/plain\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
            server.addr,
            limit + 1
        )
        .unwrap();
        let mut line = String::new();
        BufReader::new(stream).read_line(&mut line).unwrap();
        assert!(
            line.starts_with(&format!("HTTP/1.1 {status} ")),
            "{route}: {line}"
        );
    }
    let no_session = server.api(
        &token,
        "status",
        &json!([]),
        &[("Exograph-Session", "ended")],
    );
    assert_no_session(
        &no_session,
        "session selection precedes argument validation",
    );
    let get = server.send("GET", "/api/search", &[("Authorization", &auth)], "", None);
    assert_eq!(get.status, 405);
    assert_eq!(get.header("allow"), Some("POST"));
    let post = server.send(
        "POST",
        "/api/session",
        &[("Authorization", &auth)],
        "",
        None,
    );
    assert_eq!(post.status, 405);
    // HEAD of the session: its headers and the length of its body, and no body.
    let get = server.session(&token);
    let head = server.send(
        "HEAD",
        "/api/session",
        &[("Authorization", &auth)],
        "",
        None,
    );
    assert_eq!(head.status, 200);
    assert_eq!(head.body, "", "HEAD sent a body");
    assert_eq!(head.header("content-type"), get.header("content-type"));
    assert_eq!(
        head.header("content-length"),
        Some(get.body.len().to_string().as_str())
    );
    let none = server.api(&token, "nothing", &json!({}), &[]);
    assert_eq!(none.status, 404);
    assert_eq!(none.json()["error"]["code"], "not_found");
    let broken = server.send(
        "POST",
        "/api/search",
        &[
            ("Authorization", &auth),
            ("Content-Type", "application/json"),
        ],
        "{\"query\":",
        None,
    );
    assert_eq!(broken.status, 400);
    assert_eq!(broken.json()["error"]["field"], "arguments");
    // An empty body is a call without arguments; a list is not arguments.
    let empty = server.send(
        "POST",
        "/api/status",
        &[
            ("Authorization", &auth),
            ("Content-Type", "application/json"),
        ],
        "",
        None,
    );
    assert_eq!(empty.status, 200, "{}", empty.body);
    let list = server.api(&token, "status", &json!([]), &[]);
    assert_eq!(list.status, 400);
    assert_eq!(list.header("cache-control"), Some("no-store"));
}

#[test]
fn over_http_the_pages_need_no_token_and_carry_their_policy() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, true);
    for path in ["/", "/atlas", "/notes/org/handbook"] {
        let page = server.send("GET", path, &[], "", None);
        assert_eq!(page.status, 200, "{path}");
        assert!(
            page.header("content-type")
                .unwrap()
                .starts_with("text/html")
        );
        let policy = page.header("content-security-policy").unwrap();
        assert!(policy.contains("frame-ancestors 'none'"), "{policy}");
        assert_eq!(page.header("x-frame-options"), Some("DENY"));
        assert!(
            !page.body.contains("orgword"),
            "{path}: a page holds no data"
        );
        // Built with the UI (`--features ui`, as CI's ui job runs this file), the app
        // under the strict policy; built without, the page that says how to build it.
        if exograph::mcp::api::assets::embedded() {
            assert!(page.body.contains(r#"<div id="root">"#), "{path}");
            assert_eq!(policy, exograph::mcp::api::assets::CONTENT_SECURITY_POLICY);
        } else {
            assert!(page.body.contains("npm run build"), "{path}");
            assert!(!page.body.contains("<script"), "{path}");
        }
    }
    let foreign = server.send("GET", "/", &[("Host", "evil.example")], "", None);
    assert_eq!(foreign.status, 403);
    let framed = server.send("GET", "/", &[("Origin", "http://evil.example")], "", None);
    assert_eq!(framed.status, 403);
    // The MCP routes are not pages: they still want a token.
    for path in ["/mcp", "/credential/exchange"] {
        assert_eq!(
            server.send("POST", path, &[], "{}", None).status,
            401,
            "{path}"
        );
    }
}

#[test]
fn without_ui_the_server_serves_no_page_and_no_api() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::hosted(&root, false);
    let token = issue(&root, "person:alice");
    assert_eq!(server.send("GET", "/", &[], "", None).status, 401);
    assert_eq!(server.session(&token).status, 404);
    assert_eq!(server.api(&token, "status", &json!({}), &[]).status, 404);
}

// ---------------------------------------------------------------------------
// exograph ui: one person, identity local
// ---------------------------------------------------------------------------

#[test]
fn exograph_ui_answers_what_the_tools_answer_for_its_person() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    // Three people who read and write different vaults; each a server of their own. All
    // reads come first: a write would have the next server index it in the background
    // while its answers are compared with a direct session's.
    for who in &CALLERS[..3] {
        let server = Server::local(&root, who.chain);
        let token = server.token.clone().unwrap();
        let session = server.session(&token).json();
        assert_eq!(session["mode"], "local");
        assert_eq!(session["caller"]["identity_trust"], "local");
        assert_eq!(session["caller"]["actor"], who.chain);
        assert_eq!(
            strings(&session["vaults"]["read"]),
            who.reads,
            "{}",
            who.chain
        );
        assert_eq!(
            strings(&session["vaults"]["write"]),
            who.writes,
            "{}",
            who.chain
        );

        let caller = Caller::local(Chain::parse(who.chain).unwrap());
        let mut ctx = Ctx::open_as(o.t.root.clone(), Some(caller), false).unwrap();
        for (tool, args) in reads() {
            let what = format!("{} {tool} {args}", who.chain);
            let direct = match call_tool(&mut ctx, tool, &args) {
                Ok(answer) => answer,
                Err(e) => exograph::mcp::without_root_paths(&ctx.root, e).to_json(),
            };
            let over_api = server.api(&token, tool, &args, &[]);
            let mut body = comparable(tool, &over_api.json());
            let mut direct = comparable(tool, &direct);
            // The two independent indexing passes can finish in different seconds.
            // Check the second index's time against its own CLI, preserving every
            // other comparison with the in-process reference.
            if tool == "status"
                && let Some(binary) = std::env::var_os("EXOGRAPH_UI_TEST_BIN")
            {
                let out = Command::new(binary)
                    .args(["call", "--root"])
                    .arg(&root)
                    .args(["--as", who.chain, tool, &args.to_string()])
                    .output()
                    .unwrap();
                assert!(out.status.success(), "{out:?}");
                let cli: Value = serde_json::from_slice(&out.stdout).unwrap();
                for (i, repo) in direct["repos"]
                    .as_array_mut()
                    .unwrap()
                    .iter_mut()
                    .enumerate()
                {
                    if repo.get("indexed_at").is_some() {
                        let time = &cli["repos"][i]["indexed_at"];
                        let indexed =
                            exograph::util::parse_rfc3339(time.as_str().unwrap()).unwrap();
                        assert!(
                            o.sync_window.contains(&indexed),
                            "{time} outside {:?}",
                            o.sync_window
                        );
                        repo["indexed_at"] = time.clone();
                    }
                }
            }
            // Each program says its own version. Everything else in `server` stays compared.
            if tool == "status" {
                assert_eq!(direct["server"]["version"], env!("CARGO_PKG_VERSION"));
                direct["server"]["version"] = json!(version());
            }
            // The server holds the indexer lease; the direct session is a reader.
            for answer in [&mut body, &mut direct] {
                if let Some(server) = answer.get_mut("server") {
                    server["role"] = json!("-");
                }
            }
            assert_eq!(body, direct, "{what}");
        }
    }
    // A write to the person's default vault is theirs, as a human; one to a vault they
    // do not write is refused and leaves nothing.
    for (n, who) in CALLERS[..3].iter().enumerate() {
        let server = Server::local(&root, who.chain);
        let token = server.token.clone().unwrap();
        let note = format!("local-{n}.md");
        let answer = server.api(
            &token,
            "note_append",
            &json!({"note": note, "title": "Local", "observations": one_line(&o.commit, "local")}),
            &[],
        );
        assert_eq!(answer.status, 200, "{}", answer.body);
        let body = answer.json();
        assert_eq!(body["vault"], who.writes[0]);
        assert_eq!(body["author"]["actor"], who.chain);
        assert_eq!(body["author"]["kind"], "human");
        assert_eq!(body["author"]["identity_trust"], "local");
        let foreign = NOTES
            .iter()
            .map(|(vault, _, _)| *vault)
            .find(|vault| !who.writes.contains(vault))
            .unwrap();
        let refused = server.api(
            &token,
            "note_append",
            &json!({"vault": foreign, "note": note, "title": "Local",
                    "observations": one_line(&o.commit, "local")}),
            &[],
        );
        assert_eq!(
            refused.status, 403,
            "{} into {foreign}: {}",
            who.chain, refused.body
        );
        assert_eq!(refused.json()["error"]["code"], "refused");
        assert!(!root.join("vaults").join(foreign).join(&note).exists());
    }
}

#[test]
fn exograph_ui_opens_write_sessions_for_its_person() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::local(&root, "person:carol");
    let token = server.token.clone().unwrap();
    let id = server.opened(&token);
    let header = [("Exograph-Session", id.as_str())];
    let read = server.api(
        &token,
        "read",
        &json!({"vault": "org", "note": "handbook.md"}),
        &header,
    );
    assert_eq!(read.status, 200, "{}", read.body);
    let written = server.api(
        &token,
        "note_append",
        &json!({"note": "local.md", "title": "Local", "verbosity": "detailed",
                "observations": one_line(&o.commit, "local")}),
        &header,
    );
    assert_eq!(written.status, 200, "{}", written.body);
    let body = written.json();
    assert_eq!(body["author"]["identity_trust"], "local");
    assert_eq!(served_notes(&body), ["org/handbook.md"], "{body}");
    assert_no_session(&server.close_write(&token, &id), "after its write");
    let other = server.opened(&token);
    assert_eq!(server.close_write(&token, &other).status, 200);
}

#[test]
fn exograph_ui_wants_its_own_token_and_serves_nothing_of_mcp() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::local(&root, "person:carol");
    let token = server.token.clone().unwrap();
    assert!(
        token.starts_with("exgui_") && token.len() == 6 + 64,
        "{token}"
    );
    // A credential of the root is not the UI's token, not even carol's own.
    let credential = issue(&root, "person:carol");
    for wrong in [credential.as_str(), "exgui_", ""] {
        let answer = server.api(wrong, "status", &json!({}), &[]);
        assert_eq!(answer.status, 401, "{wrong:?}");
    }
    assert_eq!(server.api(&token, "status", &json!({}), &[]).status, 200);
    let foreign = server.api(
        &token,
        "status",
        &json!({}),
        &[("Origin", "http://evil.example")],
    );
    assert_eq!(foreign.status, 403);
    for path in ["/mcp", "/credential/exchange"] {
        let auth = format!("Bearer {token}");
        let answer = server.send("POST", path, &[("Authorization", &auth)], "{}", None);
        assert_eq!(answer.status, 404, "{path}");
    }
    let page = server.send("GET", "/search", &[], "", None);
    assert_eq!(page.status, 200);
    assert!(page.header("content-security-policy").is_some());
}

/// Runs `command`, which should refuse to start, and its output. A server that starts
/// anyway is stopped after [`ANSWER`] and fails the test, rather than hanging it.
fn refused_start(mut command: Command) -> std::process::Output {
    let mut child = command
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let deadline = Instant::now() + ANSWER;
    while child.try_wait().unwrap().is_none() {
        if Instant::now() > deadline {
            let _ = child.kill();
            let _ = child.wait();
            panic!("it started, and was still running after {ANSWER:?}");
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    child.wait_with_output().unwrap()
}

#[test]
fn exograph_ui_starts_only_as_a_person_who_may_act() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    for (who, why) in [
        ("agent:juno", "one person"),
        ("person:dave", "dave"),
        ("person:nobody", "nobody"),
    ] {
        let mut command = Command::new(ui_binary::binary());
        command.args([
            "ui",
            "--root",
            root.to_str().unwrap(),
            "--as",
            who,
            "--port",
            "0",
        ]);
        let out = refused_start(command);
        assert!(!out.status.success(), "{who} started");
        let err = String::from_utf8_lossy(&out.stderr);
        assert!(err.contains(why), "{who}: {err}");
    }
    // Several people and no --as: the server cannot tell who you are, and says so.
    let mut command = Command::new(ui_binary::binary());
    command
        .args(["ui", "--root", root.to_str().unwrap(), "--port", "0"])
        .env("USER", "nobody-here")
        .env("USERNAME", "nobody-here");
    let out = refused_start(command);
    assert!(!out.status.success());
    let err = String::from_utf8_lossy(&out.stderr);
    assert!(err.contains("alice"), "{err}");
    assert!(err.contains("--as person:<name>"), "{err}");
}

/// `--open` never puts the token on a command line, where other users of the machine
/// could read it: the browser is handed a page only its owner may read, which holds the
/// link. A stand-in `xdg-open` records what it was given.
#[cfg(target_os = "linux")]
#[test]
fn exograph_ui_open_hands_the_browser_a_private_page_not_the_token() {
    use std::os::unix::fs::PermissionsExt;
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let scratch = tempfile::tempdir().unwrap();
    let bin = scratch.path().join("bin");
    let tmp = scratch.path().join("tmp");
    std::fs::create_dir_all(&bin).unwrap();
    std::fs::create_dir_all(&tmp).unwrap();
    let opened = scratch.path().join("opened.txt");
    let fake = bin.join("xdg-open");
    std::fs::write(
        &fake,
        format!(
            "#!/bin/sh\nprintf '%s\\n' \"$@\" > {}.part && mv {0}.part {0}\n",
            opened.display()
        ),
    )
    .unwrap();
    std::fs::set_permissions(&fake, std::fs::Permissions::from_mode(0o755)).unwrap();
    let path = format!(
        "{}:{}",
        bin.display(),
        std::env::var("PATH").unwrap_or_default()
    );
    let mut child = Command::new(ui_binary::binary())
        .args(["ui", "--root", root.to_str().unwrap()])
        .args(["--as", "person:carol", "--port", "0", "--open"])
        .env("PATH", path)
        .env("TMPDIR", &tmp)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let (tx, rx) = channel();
    let err = child.stderr.take().unwrap();
    std::thread::spawn(move || {
        for line in BufReader::new(err).lines() {
            let Ok(line) = line else { break };
            let _ = tx.send(line);
        }
    });
    let deadline = Instant::now() + ANSWER;
    let token = loop {
        let Ok(line) = rx.recv_timeout(deadline.saturating_duration_since(Instant::now())) else {
            let _ = child.kill();
            let _ = child.wait();
            panic!("exograph ui printed no link");
        };
        if let Some(link) = line.split("open this link to use the UI: ").nth(1) {
            break link.trim().split_once("#token=").unwrap().1.to_string();
        }
    };
    while !opened.exists() && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(50));
    }
    let _ = child.kill();
    let _ = child.wait();
    let args = std::fs::read_to_string(&opened).expect("the opener ran");
    assert!(
        !args.contains(&token),
        "the token is on the opener's command line"
    );
    let page = Path::new(args.trim());
    assert_eq!(args.lines().count(), 1, "{args}");
    assert_eq!(page.parent(), Some(tmp.as_path()), "{args}");
    let mode = std::fs::metadata(page).unwrap().permissions().mode();
    assert_eq!(mode & 0o777, 0o600, "{mode:o}");
    let html = std::fs::read_to_string(page).unwrap();
    assert!(html.contains(&format!("#token={token}")), "{html}");
    assert!(html.contains(r#"<meta name="referrer" content="no-referrer">"#));
}

#[test]
fn exograph_ui_refuses_a_person_the_config_no_longer_has() {
    let o = org();
    let root = o.t.root.dir().to_path_buf();
    let server = Server::local(&root, "person:carol");
    let token = server.token.clone().unwrap();
    assert_eq!(server.api(&token, "status", &json!({}), &[]).status, 200);
    let config = std::fs::read_to_string(root.join("exograph.toml")).unwrap();
    std::fs::write(
        root.join("exograph.toml"),
        config.replace("[people.carol]\n", ""),
    )
    .unwrap();
    let answer = server.api(&token, "status", &json!({}), &[]);
    assert_eq!(answer.status, 403, "{}", answer.body);
    assert_eq!(answer.json()["error"]["code"], "refused");
    assert_eq!(server.session(&token).status, 403);
}
