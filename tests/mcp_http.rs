//! End to end: the built binary serving MCP over streamable HTTP on 127.0.0.1 with an
//! ephemeral port, its credentials issued and revoked through the command line
//! (contract 7.4).
//!
//! Nothing here reaches into the server. The HTTP client is a few lines over
//! `std::net::TcpStream`, one request per connection.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::store::testkit::TestRoot;
use serde_json::{Value, json};

/// How long a single answer may take. Generous: the suite runs many processes at once.
const ANSWER: Duration = Duration::from_secs(60);

/// Team `platform` is alice and review-bot; review-bot is owned by the team and
/// alice-assistant by alice; bob is in no team.
const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]

[agents.alice-assistant]
owner = "person:alice"

[agents.review-bot]
owner = "team:platform"
teams = ["platform"]
"#;

fn exograph(args: &[&str]) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .output()
        .expect("run exograph")
}

fn root() -> (tempfile::TempDir, PathBuf) {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    let dir = t.root.dir().to_path_buf();
    (tmp, dir)
}

/// `exograph credential issue`: the printed JSON, token included.
fn issue(root: &Path, args: &[&str]) -> Value {
    let mut all = vec!["credential", "issue", "--root", root.to_str().unwrap()];
    all.extend(args);
    let out = exograph(&all);
    assert!(
        out.status.success(),
        "issue {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    serde_json::from_slice(&out.stdout).unwrap()
}

fn revoke(root: &Path, id: &str) {
    let out = exograph(&["credential", "revoke", "--root", root.to_str().unwrap(), id]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
}

/// One `exograph serve --http` process.
struct Server {
    child: Child,
    addr: String,
    /// The `Host` each request names: the address, unless a test changes it.
    host: String,
    _stderr: Receiver<String>,
}

impl Server {
    fn start(root: &Path) -> Server {
        Server::start_with(root, &[])
    }

    /// `exograph serve --http 127.0.0.1:0` with the `extra` flags.
    fn start_with(root: &Path, extra: &[&str]) -> Server {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .args(extra)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let (tx, rx) = channel();
        let err = child.stderr.take().unwrap();
        std::thread::spawn(move || {
            for line in BufReader::new(err).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let deadline = Instant::now() + ANSWER;
        let addr = loop {
            let line = rx
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .expect("the server says where it listens");
            if let Some(rest) = line.split(" over HTTP at http://").nth(1) {
                break rest.trim_end_matches("/mcp").to_string();
            }
        };
        Server {
            child,
            host: addr.clone(),
            addr,
            _stderr: rx,
        }
    }

    /// One request; the answer's status, headers (names in lower case) and body. With
    /// `until`, reading stops as soon as the body so far satisfies it, for an event
    /// stream that stays open.
    fn send(
        &self,
        method: &str,
        path: &str,
        headers: &[(&str, &str)],
        body: &str,
        until: Option<&dyn Fn(&str) -> bool>,
    ) -> Answer {
        send_to(&self.addr, &self.host, method, path, headers, body, until)
    }
}

/// One request to the server at `addr`, with `host` in its `Host` header, as
/// [`Server::send`] has it.
fn send_to(
    addr: &str,
    host: &str,
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
    body: &str,
    until: Option<&dyn Fn(&str) -> bool>,
) -> Answer {
    let mut stream = TcpStream::connect(addr).unwrap();
    stream.set_read_timeout(Some(ANSWER)).unwrap();
    let mut head = format!(
        "{method} {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\nContent-Length: {}\r\n",
        body.len()
    );
    for (name, value) in headers {
        head.push_str(&format!("{name}: {value}\r\n"));
    }
    head.push_str("\r\n");
    stream.write_all(head.as_bytes()).unwrap();
    stream.write_all(body.as_bytes()).unwrap();
    let mut reader = BufReader::new(stream);
    let mut line = String::new();
    reader.read_line(&mut line).unwrap();
    let status: u16 = line.split(' ').nth(1).unwrap().parse().unwrap();
    let mut headers = Vec::new();
    loop {
        line.clear();
        reader.read_line(&mut line).unwrap();
        let l = line.trim_end();
        if l.is_empty() {
            break;
        }
        let (name, value) = l.split_once(':').unwrap();
        headers.push((name.to_ascii_lowercase(), value.trim().to_string()));
    }
    let header = |name: &str| {
        headers
            .iter()
            .find(|(n, _)| n == name)
            .map(|(_, v)| v.clone())
    };
    let mut body = String::new();
    if header("transfer-encoding").is_some_and(|v| v.eq_ignore_ascii_case("chunked")) {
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
        headers,
        body,
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

struct Answer {
    status: u16,
    headers: Vec<(String, String)>,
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
        serde_json::from_str(&self.body).unwrap_or_else(|e| panic!("{e}: {}", self.body))
    }
}

/// The JSON-RPC message with `id` in an event stream's `data:` lines.
fn message_with_id(body: &str, id: u64) -> Option<Value> {
    body.lines()
        .filter_map(|l| l.strip_prefix("data:"))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id))
}

/// An MCP client of the server, holding a token and, once initialised, a session.
struct Client<'a> {
    server: &'a Server,
    token: String,
    session: Option<String>,
    next_id: u64,
}

impl<'a> Client<'a> {
    fn new(server: &'a Server, token: &str) -> Client<'a> {
        Client {
            server,
            token: token.to_string(),
            session: None,
            next_id: 1,
        }
    }

    fn post(&self, message: &Value, id: Option<u64>) -> Answer {
        let auth = format!("Bearer {}", self.token);
        let mut headers = vec![
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
            ("Accept", "application/json, text/event-stream"),
        ];
        if let Some(session) = &self.session {
            headers.push(("Mcp-Session-Id", session));
            headers.push(("MCP-Protocol-Version", "2025-06-18"));
        }
        let done = move |body: &str| id.is_some_and(|id| message_with_id(body, id).is_some());
        self.server
            .send("POST", "/mcp", &headers, &message.to_string(), Some(&done))
    }

    /// A request; the answer's status, and the JSON-RPC response when there is one.
    fn request(&mut self, method: &str, params: Value) -> (u16, Option<Value>) {
        let id = self.next_id;
        self.next_id += 1;
        let answer = self.post(
            &json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}),
            Some(id),
        );
        if self.session.is_none()
            && let Some(session) = answer.header("mcp-session-id")
        {
            self.session = Some(session.to_string());
        }
        let message = message_with_id(&answer.body, id);
        (answer.status, message)
    }

    fn initialize(&mut self) -> u16 {
        let (status, _) = self.request(
            "initialize",
            json!({
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "http-e2e", "version": "0.1"}
            }),
        );
        if status == 200 {
            let note = self.post(
                &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                None,
            );
            assert_eq!(note.status, 202, "{}", note.body);
        }
        status
    }

    /// `tools/call`; the result, or the HTTP status when there is none.
    fn call(&mut self, tool: &str, arguments: Value) -> Result<Value, u16> {
        let (status, message) =
            self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        match message {
            Some(m) if status == 200 => Ok(m["result"].clone()),
            _ => Err(status),
        }
    }
}

/// `tools/call` in `session` of the server at `addr`, as [`Client::call`] has it, for a
/// thread of its own.
fn call_in(
    addr: &str,
    token: &str,
    session: &str,
    id: u64,
    tool: &str,
    arguments: Value,
) -> Result<Value, u16> {
    let auth = format!("Bearer {token}");
    let headers = [
        ("Authorization", auth.as_str()),
        ("Content-Type", "application/json"),
        ("Accept", "application/json, text/event-stream"),
        ("Mcp-Session-Id", session),
        ("MCP-Protocol-Version", "2025-06-18"),
    ];
    let body = json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                      "params": {"name": tool, "arguments": arguments}});
    let done = move |body: &str| message_with_id(body, id).is_some();
    let answer = send_to(
        addr,
        addr,
        "POST",
        "/mcp",
        &headers,
        &body.to_string(),
        Some(&done),
    );
    match message_with_id(&answer.body, id) {
        Some(m) if answer.status == 200 => Ok(m["result"].clone()),
        _ => Err(answer.status),
    }
}

fn status_of(client: &mut Client<'_>) -> Value {
    let result = client.call("status", json!({})).expect("status answers");
    assert_eq!(result["isError"], false, "{result}");
    result["structuredContent"]["server"].clone()
}

#[test]
fn requests_without_a_good_token_get_401_and_nothing_else() {
    let (_tmp, root) = root();
    let live = issue(&root, &["--as", "person:alice"]);
    let short = issue(&root, &["--as", "person:bob", "--expires", "1s"]);
    let revoked = issue(&root, &["--as", "person:bob"]);
    revoke(&root, revoked["id"].as_str().unwrap());
    let server = Server::start(&root);

    let token = live["token"].as_str().unwrap();
    let mut wrong = token.to_string();
    let last = wrong.pop().unwrap();
    wrong.push(if last == '0' { '1' } else { '0' });
    // The expired one has had its second.
    std::thread::sleep(Duration::from_millis(2100));

    let init = json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "x", "version": "1"}}});
    let bad: Vec<(&str, Option<String>)> = vec![
        ("no token", None),
        ("not a bearer token", Some(format!("Basic {token}"))),
        ("wrong token", Some(format!("Bearer {wrong}"))),
        ("garbage", Some("Bearer exg_nonsense".to_string())),
        (
            "expired",
            Some(format!("Bearer {}", short["token"].as_str().unwrap())),
        ),
        (
            "revoked",
            Some(format!("Bearer {}", revoked["token"].as_str().unwrap())),
        ),
    ];
    let mut bodies = Vec::new();
    for (what, auth) in &bad {
        for (method, path) in [
            ("POST", "/mcp"),
            ("POST", "/credential/exchange"),
            ("GET", "/elsewhere"),
        ] {
            let mut headers = vec![
                ("Content-Type", "application/json"),
                ("Accept", "application/json, text/event-stream"),
            ];
            if let Some(auth) = auth {
                headers.push(("Authorization", auth.as_str()));
            }
            let answer = server.send(method, path, &headers, &init.to_string(), None);
            assert_eq!(
                answer.status, 401,
                "{what} {method} {path}: {}",
                answer.body
            );
            assert_eq!(answer.header("www-authenticate"), Some("Bearer"));
            assert!(answer.header("mcp-session-id").is_none());
            bodies.push(answer.body);
        }
    }
    // Every refusal reads the same: nothing says which check failed.
    bodies.dedup();
    assert_eq!(bodies.len(), 1, "{bodies:?}");
    // The body of contract 3.3.
    let body: Value = serde_json::from_str(&bodies[0]).unwrap();
    assert_eq!(
        body,
        json!({"error": {"code": "refused", "message": "unauthorized"}})
    );

    // The good token gets in.
    let mut client = Client::new(&server, token);
    assert_eq!(client.initialize(), 200);
    assert!(client.session.is_some());
}

#[test]
fn a_session_is_its_credential_and_writes_record_it() {
    let (_tmp, root) = root();
    let issued = issue(
        &root,
        &["--as", "agent:alice-assistant", "--for", "person:alice"],
    );
    assert_eq!(
        issued["chain"],
        json!(["person:alice", "agent:alice-assistant"])
    );
    let id = issued["id"].as_str().unwrap().to_string();
    let bob = issue(&root, &["--as", "person:bob"]);
    let server = Server::start(&root);

    let mut client = Client::new(&server, issued["token"].as_str().unwrap());
    assert_eq!(client.initialize(), 200);
    let status = status_of(&mut client);
    assert_eq!(
        status["chain"],
        json!(["person:alice", "agent:alice-assistant"])
    );
    assert_eq!(status["identity_trust"], "credential");
    assert_eq!(status["agent"], "alice-assistant");

    // A write: the author record says `credential`, and the log names the credential.
    let result = client
        .call(
            "note_append",
            json!({
                "note": "hosted.md",
                "title": "Hosted",
                "observations": [{"category": "fact", "text": "Written over HTTP",
                                  "provenance": "stated", "unsourced": "the test"}]
            }),
        )
        .unwrap();
    assert_eq!(result["isError"], false, "{result}");
    let author_id = result["structuredContent"]["author"]["id"]
        .as_str()
        .unwrap()
        .to_string();
    // With no `vault` named, a write goes to the chain's private vault (contract 7.3).
    assert_eq!(
        result["structuredContent"]["vault"], "person/alice",
        "{result}"
    );
    let vault = root.join("vaults/person/alice");
    let record =
        std::fs::read_to_string(vault.join(format!(".exograph/authors/{author_id}.md"))).unwrap();
    assert!(record.contains("identity_trust: credential\n"), "{record}");
    assert!(
        record.contains("chain: person:alice > agent:alice-assistant\n"),
        "{record}"
    );
    let mut log = String::new();
    let mut dirs = vec![vault.join(".exograph/writes")];
    while let Some(dir) = dirs.pop() {
        for entry in std::fs::read_dir(dir).unwrap() {
            let path = entry.unwrap().path();
            if path.is_dir() {
                dirs.push(path);
            } else {
                log.push_str(&std::fs::read_to_string(path).unwrap());
            }
        }
    }
    let entries: Vec<Value> = log
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    assert_eq!(entries.len(), 1, "{log}");
    // The log names the credential by its reference, never by the id a token carries.
    assert_eq!(entries[0]["credential"], issued["ref"]);
    assert_eq!(issued["ref"].as_str().unwrap().len(), 16);
    assert!(!log.contains(&id), "{log}");
    assert_eq!(entries[0]["vault"], "person/alice");

    // Nothing in a request changes who is calling: not a tool argument, not a header.
    let result = client.call("status", json!({"as": "person:bob"})).unwrap();
    assert_eq!(result["isError"], true, "an unknown argument is refused");
    let auth = format!("Bearer {}", client.token);
    let session = client.session.clone().unwrap();
    let call = json!({"jsonrpc": "2.0", "id": 90, "method": "tools/call",
                      "params": {"name": "status", "arguments": {},
                                 "_meta": {"chain": "person:bob"}}});
    let answer = server.send(
        "POST",
        "/mcp",
        &[
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
            ("Accept", "application/json, text/event-stream"),
            ("Mcp-Session-Id", session.as_str()),
            ("MCP-Protocol-Version", "2025-06-18"),
            ("X-Exograph-As", "person:bob"),
            ("X-Exograph-Chain", "person:bob"),
        ],
        &call.to_string(),
        Some(&|body: &str| message_with_id(body, 90).is_some()),
    );
    let message = message_with_id(&answer.body, 90).unwrap();
    assert_eq!(
        message["result"]["structuredContent"]["server"]["chain"],
        json!(["person:alice", "agent:alice-assistant"])
    );

    // Another credential cannot use this session, even a valid one.
    let mut intruder = Client::new(&server, bob["token"].as_str().unwrap());
    intruder.session = Some(session.clone());
    assert_eq!(intruder.call("status", json!({})), Err(404));
    // Its own session is its own identity.
    let mut own = Client::new(&server, bob["token"].as_str().unwrap());
    assert_eq!(own.initialize(), 200);
    assert_ne!(own.session.as_deref(), Some(session.as_str()));
    assert_eq!(status_of(&mut own)["chain"], json!(["person:bob"]));

    // Revoked: the very next request of the open session is refused.
    revoke(&root, &id);
    assert_eq!(client.call("status", json!({})), Err(401));
}

#[test]
fn a_credential_is_exchanged_for_a_longer_chain_and_dies_with_its_parent() {
    let (_tmp, root) = root();
    let alice = issue(&root, &["--as", "person:alice"]);
    let bob = issue(&root, &["--as", "person:bob"]);
    let server = Server::start(&root);

    let exchange = |token: &str, body: &str| {
        let auth = format!("Bearer {token}");
        server.send(
            "POST",
            "/credential/exchange",
            &[
                ("Authorization", auth.as_str()),
                ("Content-Type", "application/json"),
            ],
            body,
            None,
        )
    };
    let alice_token = alice["token"].as_str().unwrap();
    let answer = exchange(alice_token, r#"{"agent": "alice-assistant"}"#);
    assert_eq!(answer.status, 200, "{}", answer.body);
    let child = answer.json();
    assert_eq!(
        child["chain"],
        json!(["person:alice", "agent:alice-assistant"])
    );
    assert!(child["expires"].is_string());
    let child_token = child["token"].as_str().unwrap();

    // The child's file names its parent, and holds no token.
    let file = root.join(format!(
        "credentials/{}.json",
        child["id"].as_str().unwrap()
    ));
    let stored: Value = serde_json::from_str(&std::fs::read_to_string(&file).unwrap()).unwrap();
    assert_eq!(stored["parent"], alice["id"]);
    assert!(
        !std::fs::read_to_string(&file)
            .unwrap()
            .contains(child_token)
    );

    // The child's session is the longer chain.
    let mut client = Client::new(&server, child_token);
    assert_eq!(client.initialize(), 200);
    let status = status_of(&mut client);
    assert_eq!(
        status["chain"],
        json!(["person:alice", "agent:alice-assistant"])
    );
    assert_eq!(status["identity_trust"], "credential");

    // A team agent may act for alice's assistant too; the grandchild is a chain of three.
    let answer = exchange(child_token, r#"{"agent": "review-bot"}"#);
    assert_eq!(answer.status, 200, "{}", answer.body);
    let grandchild = answer.json();
    assert_eq!(grandchild["chain"].as_array().unwrap().len(), 3);

    // An agent that may not act for bob: refused, with the reason.
    let answer = exchange(
        bob["token"].as_str().unwrap(),
        r#"{"agent": "alice-assistant"}"#,
    );
    assert_eq!(answer.status, 403, "{}", answer.body);
    let error = answer.json();
    assert_eq!(error["error"]["code"], "refused", "{error}");
    assert!(
        error["error"]["message"]
            .as_str()
            .unwrap()
            .contains("may not act")
    );
    // Malformed requests.
    assert_eq!(
        exchange(alice_token, r#"{"agent": "person:bob"}"#).status,
        400
    );
    assert_eq!(exchange(alice_token, r#"{"who": "x"}"#).status, 400);
    assert_eq!(exchange(alice_token, "not json").status, 400);
    let get = server.send(
        "GET",
        "/credential/exchange",
        &[("Authorization", &format!("Bearer {alice_token}"))],
        "",
        None,
    );
    assert_eq!(get.status, 405);

    // Revoking the parent kills the child and the grandchild, at once.
    revoke(&root, alice["id"].as_str().unwrap());
    assert_eq!(client.call("status", json!({})), Err(401));
    let answer = exchange(
        grandchild["token"].as_str().unwrap(),
        r#"{"agent": "review-bot"}"#,
    );
    assert_eq!(answer.status, 401);

    // `credential list` shows them revoked, and prints no token.
    let out = exograph(&["credential", "list", "--root", root.to_str().unwrap()]);
    assert!(out.status.success());
    let text = String::from_utf8(out.stdout).unwrap();
    assert!(!text.contains(child_token) && !text.contains(alice_token));
    let listed: Value = serde_json::from_str(&text).unwrap();
    let state = |id: &Value| {
        listed
            .as_array()
            .unwrap()
            .iter()
            .find(|c| c["id"] == *id)
            .unwrap()["state"]
            .clone()
    };
    assert_eq!(state(&alice["id"]), "revoked");
    assert_eq!(state(&child["id"]), "revoked");
    assert_eq!(state(&grandchild["id"]), "revoked");
    assert_eq!(state(&bob["id"]), "live");
}

#[test]
fn a_credential_may_exchange_only_so_often() {
    let (_tmp, root) = root();
    let alice = issue(&root, &["--as", "person:alice"]);
    let bob = issue(&root, &["--as", "person:bob"]);
    let server = Server::start(&root);
    let exchange = |token: &str| {
        let auth = format!("Bearer {token}");
        server.send(
            "POST",
            "/credential/exchange",
            &[
                ("Authorization", auth.as_str()),
                ("Content-Type", "application/json"),
            ],
            r#"{"agent": "alice-assistant"}"#,
            None,
        )
    };
    let alice_token = alice["token"].as_str().unwrap();
    for i in 1..=10 {
        let answer = exchange(alice_token);
        assert_eq!(answer.status, 200, "exchange {i}: {}", answer.body);
    }
    let answer = exchange(alice_token);
    assert_eq!(answer.status, 429, "{}", answer.body);
    assert_eq!(answer.json()["error"]["code"], "refused");
    let wait: u64 = answer.header("retry-after").unwrap().parse().unwrap();
    assert!((1..=60).contains(&wait), "{wait}");
    // Two issued and ten exchanged: the refused exchange wrote no file.
    assert_eq!(
        std::fs::read_dir(root.join("credentials")).unwrap().count(),
        12
    );
    // The credential itself still works, and another may still exchange.
    let mut client = Client::new(&server, alice_token);
    assert_eq!(client.initialize(), 200);
    let answer = exchange(bob["token"].as_str().unwrap());
    assert_eq!(answer.status, 403, "{}", answer.body);
}

/// An issued credential and the credentials exchanged from it share one count of
/// exchanges: children cannot multiply it (audit P1 S-4).
#[test]
fn the_exchanges_of_a_line_of_credentials_share_one_count() {
    let (_tmp, root) = root();
    let alice = issue(&root, &["--as", "person:alice"]);
    let server = Server::start(&root);
    let exchange = |token: &str, agent: &str| {
        let auth = format!("Bearer {token}");
        server.send(
            "POST",
            "/credential/exchange",
            &[
                ("Authorization", auth.as_str()),
                ("Content-Type", "application/json"),
            ],
            &json!({ "agent": agent }).to_string(),
            None,
        )
    };
    let alice_token = alice["token"].as_str().unwrap();
    let mut children = Vec::new();
    for i in 1..=5 {
        let answer = exchange(alice_token, "alice-assistant");
        assert_eq!(answer.status, 200, "exchange {i}: {}", answer.body);
        children.push(answer.json()["token"].as_str().unwrap().to_string());
    }
    // Each child exchanges once: five more, ten in all for alice's line.
    for (i, child) in children.iter().enumerate() {
        let answer = exchange(child, "review-bot");
        assert_eq!(answer.status, 200, "child {i}: {}", answer.body);
    }
    // A child that has not exchanged yet is refused all the same.
    let answer = exchange(&children[0], "review-bot");
    assert_eq!(answer.status, 429, "{}", answer.body);
    assert_eq!(answer.json()["error"]["code"], "refused");
    assert!(answer.header("retry-after").is_some());
    let answer = exchange(alice_token, "alice-assistant");
    assert_eq!(answer.status, 429, "{}", answer.body);
    // One issued and ten exchanged: no refused exchange wrote a file.
    assert_eq!(
        std::fs::read_dir(root.join("credentials")).unwrap().count(),
        11
    );
}

/// A line of credentials, an issued credential and those exchanged from it, may keep
/// only so many MCP sessions open together; the rest of the server, and a session that
/// ends, give room back (audit P1 S-2). How many depends on the descriptors the server
/// has free, so the test opens sessions until one is refused.
#[test]
fn a_line_of_credentials_may_keep_only_so_many_sessions_open() {
    let (_tmp, root) = root();
    let alice = issue(&root, &["--as", "person:alice"]);
    let bob = issue(&root, &["--as", "person:bob"]);
    let server = Server::start(&root);
    let alice_token = alice["token"].as_str().unwrap();
    let auth = format!("Bearer {alice_token}");
    let child = server.send(
        "POST",
        "/credential/exchange",
        &[
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
        ],
        &json!({ "agent": "alice-assistant" }).to_string(),
        None,
    );
    assert_eq!(child.status, 200, "{}", child.body);
    let child_token = child.json()["token"].as_str().unwrap().to_string();
    let initialize = json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"}}});
    // Alice and the credential exchanged from her take turns.
    let mut open = Vec::new();
    let mut refused = None;
    for i in 0..=exograph::mcp::http::MAX_SESSIONS_PER_LINE {
        let token = if i % 2 == 0 {
            alice_token
        } else {
            &child_token
        };
        let mut client = Client::new(&server, token);
        match client.initialize() {
            200 => open.push(client),
            _ => {
                refused = Some(client.post(&initialize, Some(1)));
                break;
            }
        }
    }
    let answer = refused.expect("a line's sessions are capped");
    assert!(open.len() >= 2, "only {} sessions", open.len());
    assert_eq!(answer.status, 429, "{}", answer.body);
    assert_eq!(answer.json()["error"]["code"], "refused");
    assert!(answer.header("mcp-session-id").is_none());
    // Both credentials of the line are refused now.
    for token in [alice_token, child_token.as_str()] {
        let answer = Client::new(&server, token).post(&initialize, Some(1));
        assert_eq!(answer.status, 429, "{}", answer.body);
    }
    // Another credential still gets in, and the open sessions still answer.
    let mut other = Client::new(&server, bob["token"].as_str().unwrap());
    assert_eq!(other.initialize(), 200);
    assert_eq!(status_of(&mut open[0])["identity_trust"], "credential");
    // A session that ends gives its place back.
    let ended = open.pop().unwrap();
    let session = ended.session.clone().unwrap();
    let auth = format!("Bearer {}", ended.token);
    let answer = server.send(
        "DELETE",
        "/mcp",
        &[
            ("Authorization", auth.as_str()),
            ("Mcp-Session-Id", session.as_str()),
            ("MCP-Protocol-Version", "2025-06-18"),
        ],
        "",
        None,
    );
    assert!(answer.status < 300, "{} {}", answer.status, answer.body);
    let mut again = Client::new(&server, alice_token);
    assert_eq!(again.initialize(), 200);
}

/// The number of threads of process `pid`, if this platform says.
fn threads_of(pid: u32) -> Option<usize> {
    if let Ok(tasks) = std::fs::read_dir(format!("/proc/{pid}/task")) {
        return Some(tasks.count());
    }
    let out = Command::new("ps")
        .args(["-M", "-p", &pid.to_string()])
        .output()
        .ok()?;
    String::from_utf8_lossy(&out.stdout)
        .lines()
        .count()
        .checked_sub(1)
}

/// Writes that wait for the write lock wait without a thread, however many there are,
/// and a read of another person's session is answered meanwhile (audit P1 S-5). The
/// writes are sessionless requests of protocol 2026-07-28, so the session caps do not
/// stop them, each sent on a connection the client then drops.
#[test]
fn writes_that_wait_hold_no_thread_and_do_not_hold_up_reads() {
    const WRITES: usize = 300;
    let (_tmp, root) = root();
    let alice = issue(&root, &["--as", "person:alice"]);
    let bob = issue(&root, &["--as", "person:bob"]);
    let alice_token = alice["token"].as_str().unwrap().to_string();
    let server = Server::start(&root);
    let mut reader = Client::new(&server, bob["token"].as_str().unwrap());
    assert_eq!(reader.initialize(), 200);
    assert_eq!(status_of(&mut reader)["identity_trust"], "credential");
    let before = threads_of(server.child.id());
    let held = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(root.join(".lock"))
        .unwrap();
    held.lock().unwrap();
    let meta = json!({
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"}
    });
    std::thread::scope(|scope| {
        for t in 0..10 {
            let (meta, token, addr) = (&meta, &alice_token, &server.addr);
            scope.spawn(move || {
                for n in (t..WRITES).step_by(10) {
                    let body = json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": "note_append", "_meta": meta, "arguments": {
                            "note": format!("n{n}.md"), "title": "T",
                            "observations": [{"category": "fact", "text": "x",
                                "provenance": "stated", "unsourced": "the test"}]}}})
                    .to_string();
                    let Ok(mut stream) = TcpStream::connect(addr.as_str()) else {
                        continue;
                    };
                    let head = format!(
                        "POST /mcp HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n\
                         Authorization: Bearer {token}\r\nContent-Type: application/json\r\n\
                         Accept: application/json, text/event-stream\r\n\
                         MCP-Protocol-Version: 2026-07-28\r\nMcp-Method: tools/call\r\n\
                         Mcp-Name: note_append\r\nContent-Length: {}\r\n\r\n",
                        body.len()
                    );
                    let _ = stream.write_all(head.as_bytes());
                    let _ = stream.write_all(body.as_bytes());
                    // A moment for the server to take the request, then hang up.
                    let _ = stream.set_read_timeout(Some(Duration::from_millis(50)));
                    let _ = stream.read(&mut [0u8; 1]);
                }
            });
        }
    });
    std::thread::sleep(Duration::from_secs(1));
    let during = threads_of(server.child.id());
    let started = Instant::now();
    let status = reader.call("status", json!({}));
    let waited = started.elapsed();
    drop(held);
    assert!(
        status.as_ref().is_ok_and(|r| r["isError"] == false),
        "{status:?}"
    );
    assert!(
        waited < Duration::from_secs(10),
        "a read waited {waited:?} behind {WRITES} writes"
    );
    // Without a bound each waiting write held a thread of its own.
    if let (Some(before), Some(during)) = (before, during) {
        assert!(
            during < before + 100,
            "{WRITES} waiting writes took the server from {before} threads to {during}"
        );
    }
}

/// Tool calls sent at once in one session wait behind its running call and are all
/// answered, none refused, as an MCP client that sends parallel calls needs. A flood of
/// `initialize` requests in that busy session, each on a connection the client drops,
/// takes no thread, holds up no other session, and is answered without waiting for
/// the session; the session's next call records the client it names (audit P1 S-1,
/// S-5).
#[test]
fn parallel_calls_in_a_busy_session_all_wait_and_initialize_takes_no_thread() {
    const PARALLEL: u64 = 32;
    const FLOOD: usize = 300;
    let (_tmp, root) = root();
    let alice = issue(&root, &["--as", "person:alice"]);
    let bob = issue(&root, &["--as", "person:bob"]);
    let alice_token = alice["token"].as_str().unwrap().to_string();
    let server = Server::start(&root);
    let mut writer = Client::new(&server, &alice_token);
    assert_eq!(writer.initialize(), 200);
    let session = writer.session.clone().unwrap();
    let mut reader = Client::new(&server, bob["token"].as_str().unwrap());
    assert_eq!(reader.initialize(), 200);
    status_of(&mut reader);
    let before = threads_of(server.child.id());
    // The write holds alice's session while it waits for the root's write lock.
    let held = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(root.join(".lock"))
        .unwrap();
    held.lock().unwrap();
    let initialize = json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "again", "version": "2"}}})
    .to_string();
    let addr = server.addr.clone();
    let initialize_in_session = |hang_up: bool| -> String {
        let Ok(mut stream) = TcpStream::connect(addr.as_str()) else {
            return String::new();
        };
        let _ = write!(
            stream,
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\n\
             Authorization: Bearer {alice_token}\r\nContent-Type: application/json\r\n\
             Accept: application/json, text/event-stream\r\nMcp-Session-Id: {session}\r\n\
             MCP-Protocol-Version: 2025-06-18\r\nContent-Length: {}\r\n\r\n{initialize}",
            addr,
            initialize.len()
        );
        let mut answer = Vec::new();
        if hang_up {
            // A moment for the server to take the request, then hang up.
            let _ = stream.set_read_timeout(Some(Duration::from_millis(50)));
            let _ = stream.read(&mut [0u8; 1]);
        } else {
            let _ = stream.set_read_timeout(Some(ANSWER));
            let mut reader = BufReader::new(stream);
            let mut line = Vec::new();
            while reader.read_until(b'\n', &mut line).is_ok_and(|n| n > 0) {
                answer.append(&mut line);
                if String::from_utf8_lossy(&answer).contains("\"result\"") {
                    break;
                }
            }
        }
        String::from_utf8_lossy(&answer).into_owned()
    };
    std::thread::scope(|scope| {
        let (addr, token, session) = (&server.addr, &alice_token, &session);
        let write = scope.spawn(move || {
            call_in(
                addr,
                token,
                session,
                99,
                "note_append",
                json!({"note": "busy.md", "title": "Busy",
                       "observations": [{"category": "fact", "text": "x",
                                         "provenance": "stated", "unsourced": "the test"}]}),
            )
        });
        let calls: Vec<_> = (0..PARALLEL)
            .map(|k| {
                scope.spawn(move || call_in(addr, token, session, 100 + k, "status", json!({})))
            })
            .collect();
        let flood: Vec<_> = (0..10)
            .map(|t| {
                let initialize_in_session = &initialize_in_session;
                scope.spawn(move || {
                    for _ in (t..FLOOD).step_by(10) {
                        initialize_in_session(true);
                    }
                })
            })
            .collect();
        for thread in flood {
            thread.join().unwrap();
        }
        // One more, read to its end: answered while the session is still busy.
        let answered = initialize_in_session(false);
        assert!(
            answered.contains("\"result\""),
            "initialize in a busy session: {answered}"
        );
        let during = threads_of(server.child.id());
        // Another person's session is served meanwhile.
        status_of(&mut reader);
        drop(held);
        let write = write.join().unwrap().expect("the write is answered");
        assert_eq!(write["isError"], false, "{write}");
        for call in calls {
            let result = call.join().unwrap().expect("a waiting call is answered");
            assert_eq!(result["isError"], false, "a call was refused: {result}");
        }
        // Without a bound each waiting `initialize` held a thread of its own.
        if let (Some(before), Some(during)) = (before, during) {
            assert!(
                during < before + 100,
                "{FLOOD} initialize requests in a busy session took the server from \
                 {before} threads to {during}"
            );
        }
    });
    // Every `initialize` named the same client; the session's next call records it.
    let status = writer
        .call("status", json!({"verbosity": "detailed"}))
        .unwrap();
    assert_eq!(status["isError"], false, "{status}");
    assert!(status.to_string().contains("again 2"), "{status}");
}

/// A `status` call in `session`, sent on a connection the caller keeps: the stream.
fn call_on_connection(addr: &str, token: &str, session: &str, id: u64) -> TcpStream {
    tool_on_connection(addr, token, session, id, "status", &json!({}))
}

/// A `tools/call` of `tool` in `session`, sent on a connection the caller keeps: the
/// stream.
fn tool_on_connection(
    addr: &str,
    token: &str,
    session: &str,
    id: u64,
    tool: &str,
    arguments: &Value,
) -> TcpStream {
    let body = json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                      "params": {"name": tool, "arguments": arguments}})
    .to_string();
    let mut stream = TcpStream::connect(addr).unwrap();
    write!(
        stream,
        "POST /mcp HTTP/1.1\r\nHost: {addr}\r\nAuthorization: Bearer {token}\r\n\
         Content-Type: application/json\r\nAccept: application/json, text/event-stream\r\n\
         Mcp-Session-Id: {session}\r\nMCP-Protocol-Version: 2025-06-18\r\n\
         Content-Length: {}\r\n\r\n{body}",
        body.len()
    )
    .unwrap();
    stream
}

/// What arrives on `stream` within `within`, up to the message with `id`.
fn read_for(stream: &mut TcpStream, id: u64, within: Duration) -> String {
    let until = Instant::now() + within;
    let mut got = String::new();
    let mut buffer = [0u8; 4096];
    while !got.contains(&format!("\"id\":{id}")) {
        let left = until.saturating_duration_since(Instant::now());
        if left.is_zero() || stream.set_read_timeout(Some(left)).is_err() {
            break;
        }
        match stream.read(&mut buffer) {
            Ok(0) | Err(_) => break,
            Ok(n) => got.push_str(&String::from_utf8_lossy(&buffer[..n])),
        }
    }
    got
}

/// The id of the first event on `stream` (rmcp opens each `POST` stream with a priming
/// event that names where a client resumes it), read within `within`.
fn first_event_id(stream: &mut TcpStream, within: Duration) -> Option<String> {
    let until = Instant::now() + within;
    let mut got = String::new();
    let mut buffer = [0u8; 4096];
    loop {
        // Only a line that has ended: a chunk may cut one.
        let found = got
            .split_inclusive('\n')
            .filter(|l| l.ends_with('\n'))
            .find_map(|l| l.strip_prefix("id: "));
        if let Some(id) = found {
            return Some(id.trim().to_string());
        }
        let left = until.saturating_duration_since(Instant::now());
        if left.is_zero() || stream.set_read_timeout(Some(left)).is_err() {
            return None;
        }
        match stream.read(&mut buffer) {
            Ok(0) | Err(_) => return None,
            Ok(n) => got.push_str(&String::from_utf8_lossy(&buffer[..n])),
        }
    }
}

/// A call waiting for its session's turn whose client hangs up keeps its place: MCP
/// 2025-06-18 says a dropped connection is not to be read as a cancel, and the client
/// may resume the call's stream with `Last-Event-ID`. Once the session's queue is full,
/// hanging up the waiting calls frees nothing, so the next call is refused; an explicit
/// `notifications/cancelled` frees one place, and the cancelled call's stream ends
/// without an answer. Once the running call ends, the hung-up calls run, and a client
/// that resumes one reads its answer. Before, a hang-up cancelled the waiting call, and
/// a client that resumed read `refused`.
#[test]
fn a_waiting_call_whose_client_hangs_up_keeps_its_place_and_is_answered_on_resume() {
    const WAITING: u64 = 32;
    let (_tmp, root) = root();
    let alice = issue(&root, &["--as", "person:alice"]);
    let token = alice["token"].as_str().unwrap().to_string();
    let server = Server::start(&root);
    let mut writer = Client::new(&server, &token);
    assert_eq!(writer.initialize(), 200);
    let session = writer.session.clone().unwrap();
    let held = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(root.join(".lock"))
        .unwrap();
    held.lock().unwrap();
    let addr = server.addr.clone();
    {
        // The write runs first and holds the session while it waits for the lock, up
        // to 30 seconds; each call's stream has started, so the server has the call,
        // before the next is sent.
        let mut write = tool_on_connection(
            &addr,
            &token,
            &session,
            9,
            "note_append",
            &json!({"note": "busy.md", "title": "Busy",
                    "observations": [{"category": "fact", "text": "x",
                                      "provenance": "stated", "unsourced": "the test"}]}),
        );
        first_event_id(&mut write, ANSWER).expect("the write got no priming event");
        std::thread::sleep(Duration::from_millis(300));
        let mut waiting: Vec<(u64, TcpStream, String)> = (0..WAITING)
            .map(|k| {
                let id = 100 + k;
                let mut stream = call_on_connection(&addr, &token, &session, id);
                let event = first_event_id(&mut stream, ANSWER)
                    .unwrap_or_else(|| panic!("call {id} got no priming event"));
                (id, stream, event)
            })
            .collect();
        // The last one stays connected, to be cancelled; the others hang up.
        let (cancel_id, mut cancelled, _) = waiting.pop().unwrap();
        let hung_up: Vec<(u64, String)> = waiting
            .into_iter()
            .map(|(id, stream, event)| {
                drop(stream);
                (id, event)
            })
            .collect();
        std::thread::sleep(Duration::from_millis(500));
        // The hung-up calls still hold their places: the queue is full.
        let mut full = call_on_connection(&addr, &token, &session, 200);
        let answer = read_for(&mut full, 200, ANSWER);
        assert!(
            answer.contains("waiting behind"),
            "a hung-up call gave up its place: {answer}"
        );
        // An explicit cancel frees one place. rmcp drops the cancelled request's
        // stream, so that call is never answered.
        let cancel = writer.post(
            &json!({"jsonrpc": "2.0", "method": "notifications/cancelled",
                    "params": {"requestId": cancel_id, "reason": "the test"}}),
            None,
        );
        assert_eq!(cancel.status, 202);
        let after_cancel = read_for(&mut cancelled, cancel_id, Duration::from_secs(10));
        assert!(
            message_with_id(&after_cancel, cancel_id).is_none(),
            "a cancelled call was answered: {after_cancel}"
        );
        // A refusal comes at once; a call that waits says nothing. Should a refusal ever
        // take longer, the call is not answered with a success below and the test fails.
        let mut queued = None;
        let deadline = Instant::now() + Duration::from_secs(20);
        for id in 300.. {
            let mut probe = call_on_connection(&addr, &token, &session, id);
            let answer = read_for(&mut probe, id, Duration::from_secs(5));
            if !answer.contains(&format!("\"id\":{id}")) {
                queued = Some((probe, id));
                break;
            }
            assert!(answer.contains("waiting behind"), "{answer}");
            assert!(
                Instant::now() < deadline,
                "the cancelled call kept its place in the session's queue: {answer}"
            );
            std::thread::sleep(Duration::from_millis(100));
        }
        let (mut probe, probe_id) = queued.unwrap();
        drop(held);
        let written = read_for(&mut write, 9, ANSWER);
        let written = message_with_id(&written, 9).expect("the write is answered");
        assert_eq!(written["result"]["isError"], false, "{written}");
        let answered = read_for(&mut probe, probe_id, ANSWER);
        let message = message_with_id(&answered, probe_id).expect("the queued call is answered");
        assert_eq!(message["result"]["isError"], false, "{message}");
        // A client that hung up resumes its call's stream and reads the answer.
        let (id, event) = &hung_up[0];
        let mut resumed = TcpStream::connect(addr.as_str()).unwrap();
        write!(
            resumed,
            "GET /mcp HTTP/1.1\r\nHost: {addr}\r\nAuthorization: Bearer {token}\r\n\
             Accept: text/event-stream\r\nMcp-Session-Id: {session}\r\n\
             MCP-Protocol-Version: 2025-06-18\r\nLast-Event-ID: {event}\r\n\r\n"
        )
        .unwrap();
        let answered = read_for(&mut resumed, *id, ANSWER);
        let message = message_with_id(&answered, *id)
            .unwrap_or_else(|| panic!("the resumed stream of call {id}: {answered}"));
        assert_eq!(message["result"]["isError"], false, "{message}");
    }
}

/// The token check reads the credential's files on a blocking thread: a request whose
/// credential file cannot be read yet (here a named pipe no one writes to) holds up no
/// other session (audit P1 S-4).
#[cfg(unix)]
#[test]
fn a_slow_credential_file_holds_up_no_other_session() {
    let (_tmp, root) = root();
    let alice = issue(&root, &["--as", "person:alice"]);
    let bob = issue(&root, &["--as", "person:bob"]);
    let server = Server::start(&root);
    let mut reader = Client::new(&server, bob["token"].as_str().unwrap());
    assert_eq!(reader.initialize(), 200);
    let file = root
        .join("credentials")
        .join(format!("{}.json", alice["id"].as_str().unwrap()));
    let text = std::fs::read(&file).unwrap();
    std::fs::remove_file(&file).unwrap();
    let made = Command::new("mkfifo").arg(&file).status().unwrap();
    assert!(made.success());
    // Alice's request waits for her file to be written to the pipe.
    let (tx, rx) = channel();
    let alice_token = alice["token"].as_str().unwrap().to_string();
    let addr = server.addr.clone();
    std::thread::spawn(move || {
        let Ok(mut stream) = TcpStream::connect(&addr) else {
            return;
        };
        let _ = write!(
            stream,
            "GET /mcp HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n\
             Authorization: Bearer {alice_token}\r\n\r\n"
        );
        let mut answer = String::new();
        let _ = stream.read_to_string(&mut answer);
        let _ = tx.send(answer);
    });
    std::thread::sleep(Duration::from_millis(300));
    assert!(rx.try_recv().is_err(), "alice's request did not wait");
    // Bob's session is answered meanwhile. Should it wait, the pipe is written to after
    // ten seconds, so that it is answered then and the test fails.
    let (done_tx, done_rx) = channel::<()>();
    let writer = {
        let file = file.clone();
        std::thread::spawn(move || {
            let _ = done_rx.recv_timeout(Duration::from_secs(10));
            std::fs::write(&file, &text).unwrap();
        })
    };
    let started = Instant::now();
    let status = reader.call("status", json!({}));
    let waited = started.elapsed();
    let _ = done_tx.send(());
    writer.join().unwrap();
    assert!(
        status.as_ref().is_ok_and(|r| r["isError"] == false),
        "{status:?}"
    );
    assert!(
        waited < Duration::from_secs(10),
        "bob's call waited {waited:?} for alice's credential file"
    );
    let answer = rx
        .recv_timeout(ANSWER)
        .expect("alice's request is answered");
    assert!(!answer.starts_with("HTTP/1.1 401"), "{answer}");
}

/// Token checks hold a bounded number of blocking threads: requests whose credential
/// file cannot be read yet (a named pipe no one writes to) wait for a place without a
/// thread beyond the first ones.
#[cfg(unix)]
#[test]
fn token_checks_that_wait_hold_a_bounded_number_of_threads() {
    const REQUESTS: usize = 60;
    let (_tmp, root) = root();
    let alice = issue(&root, &["--as", "person:alice"]);
    let server = Server::start(&root);
    let file = root
        .join("credentials")
        .join(format!("{}.json", alice["id"].as_str().unwrap()));
    std::fs::remove_file(&file).unwrap();
    let made = Command::new("mkfifo").arg(&file).status().unwrap();
    assert!(made.success());
    let before = threads_of(server.child.id());
    let alice_token = alice["token"].as_str().unwrap();
    // The streams are kept open until the end; the server is killed then, with every
    // check still waiting for the pipe.
    let streams: Vec<TcpStream> = (0..REQUESTS)
        .filter_map(|_| {
            let mut stream = TcpStream::connect(&server.addr).ok()?;
            write!(
                stream,
                "GET /mcp HTTP/1.1\r\nHost: {}\r\nAuthorization: Bearer {alice_token}\r\n\r\n",
                server.addr
            )
            .ok()?;
            Some(stream)
        })
        .collect();
    assert_eq!(streams.len(), REQUESTS);
    std::thread::sleep(Duration::from_secs(1));
    let during = threads_of(server.child.id());
    if let (Some(before), Some(during)) = (before, during) {
        assert!(
            during < before + 40,
            "{REQUESTS} waiting token checks took the server from {before} threads to {during}"
        );
    }
}

#[test]
fn a_person_who_leaves_is_refused_on_the_next_request() {
    let (_tmp, root) = root();
    let bob = issue(&root, &["--as", "person:bob"]);
    let server = Server::start(&root);
    let mut client = Client::new(&server, bob["token"].as_str().unwrap());
    assert_eq!(client.initialize(), 200);
    assert_eq!(status_of(&mut client)["chain"], json!(["person:bob"]));
    let config = std::fs::read_to_string(root.join("exograph.toml")).unwrap();
    std::fs::write(
        root.join("exograph.toml"),
        config.replace("[people.bob]\n", ""),
    )
    .unwrap();
    assert_eq!(client.call("status", json!({})), Err(401));
}

#[test]
fn credentials_are_private_files_that_hold_no_token() {
    let (_tmp, root) = root();
    let issued = issue(&root, &["--as", "person:alice", "--expires", "12h"]);
    let token = issued["token"].as_str().unwrap();
    assert!(token.starts_with("exg_"));
    let dir = root.join("credentials");
    let files: Vec<PathBuf> = std::fs::read_dir(&dir)
        .unwrap()
        .map(|e| e.unwrap().path())
        .collect();
    assert_eq!(files.len(), 1);
    let text = std::fs::read_to_string(&files[0]).unwrap();
    assert!(!text.contains(&token[4..]), "{text}");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = |p: &Path| std::fs::metadata(p).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode(&dir), 0o700);
        assert_eq!(mode(&files[0]), 0o600);
    }
    // Not in the vault, and never indexed: the vault has no such file.
    assert!(!root.join("vaults/org/credentials").exists());

    // Issuing checks the chain first.
    let out = exograph(&[
        "credential",
        "issue",
        "--root",
        root.to_str().unwrap(),
        "--as",
        "agent:alice-assistant",
        "--for",
        "person:bob",
    ]);
    assert!(!out.status.success());
    assert!(String::from_utf8_lossy(&out.stderr).contains("may not act"));
    assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 1);

    // A non-loopback address needs --allow-remote.
    let out = exograph(&[
        "serve",
        "--root",
        root.to_str().unwrap(),
        "--http",
        "0.0.0.0:0",
    ]);
    assert!(!out.status.success());
    assert!(String::from_utf8_lossy(&out.stderr).contains("--allow-remote"));
}

/// A name given with `--allowed-host` is served on every route, with or without
/// `--allow-remote`, which leaves the `Host` check on; any other name, or the right
/// name with another port when the flag names one, is `403` with a good token, on
/// `/mcp` and on the exchange alike (contract 7.4).
#[test]
fn only_the_allowed_host_names_are_served() {
    let (_tmp, root) = root();
    let alice = issue(&root, &["--as", "person:alice"]);
    let token = alice["token"].as_str().unwrap();
    let cases: [(&[&str], &[&str], &[&str]); 2] = [
        (
            &["--allowed-host", "memory.example.org"],
            &["memory.example.org", "MEMORY.example.org:443", "localhost"],
            &["other.example.org", "memory.example.org.attacker.example"],
        ),
        (
            &["--allow-remote", "--allowed-host=memory.example.org:8443"],
            &["memory.example.org:8443", "127.0.0.1"],
            &[
                "memory.example.org",
                "memory.example.org:443",
                "other.example.org",
            ],
        ),
    ];
    for (flags, served, refused) in cases {
        let mut server = Server::start_with(&root, flags);
        for (host, status) in served
            .iter()
            .map(|h| (h, 200))
            .chain(refused.iter().map(|h| (h, 403)))
        {
            server.host = host.to_string();
            let mut client = Client::new(&server, token);
            assert_eq!(client.initialize(), status, "{flags:?} /mcp Host: {host}");
            let auth = format!("Bearer {token}");
            let answer = server.send(
                "POST",
                "/credential/exchange",
                &[
                    ("Authorization", auth.as_str()),
                    ("Content-Type", "application/json"),
                ],
                r#"{"agent": "alice-assistant"}"#,
                None,
            );
            assert_eq!(
                answer.status, status,
                "{flags:?} exchange Host: {host}: {}",
                answer.body
            );
        }
    }
    // A value that is not a host name stops the server before it listens.
    let out = exograph(&[
        "serve",
        "--root",
        root.to_str().unwrap(),
        "--http",
        "127.0.0.1:0",
        "--allowed-host",
        "https://memory.example.org/",
    ]);
    assert!(!out.status.success());
    let said = String::from_utf8_lossy(&out.stderr);
    assert!(
        said.contains("allowed-host") && !said.contains("over HTTP at"),
        "{said}"
    );
}

#[test]
fn a_far_future_expiry_is_refused_and_list_survives_a_bad_file() {
    let (_tmp, root) = root();
    let r = root.to_str().unwrap();
    let out = exograph(&[
        "credential",
        "issue",
        "--root",
        r,
        "--as",
        "person:alice",
        "--expires",
        "3000000000d",
    ]);
    assert!(!out.status.success());
    assert!(
        String::from_utf8_lossy(&out.stderr).contains("ten years"),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let alice = issue(&root, &["--as", "person:alice", "--expires", "3650d"]);
    std::fs::write(root.join("credentials/fa005a7f888e.json"), "{\"v\":1}\n").unwrap();
    let out = exograph(&["credential", "list", "--root", r]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert!(String::from_utf8_lossy(&out.stderr).contains("fa005a7f888e"));
    let listed: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(listed.as_array().unwrap().len(), 1, "{listed}");
    assert_eq!(listed[0]["id"], alice["id"]);
    revoke(&root, alice["id"].as_str().unwrap());
}

/// A token for credential `id` with a secret that is not its own.
fn wrong_token_for(id: &str) -> String {
    format!("exg_{id}_{}", "0".repeat(64))
}

/// `initialize` with `token`: the answer, and how long it took.
fn try_token(server: &Server, token: &str) -> (Answer, Duration) {
    let auth = format!("Bearer {token}");
    let init = json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "x", "version": "1"}}});
    let started = Instant::now();
    let answer = server.send(
        "POST",
        "/mcp",
        &[
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
            ("Accept", "application/json, text/event-stream"),
        ],
        &init.to_string(),
        Some(&|body: &str| message_with_id(body, 1).is_some()),
    );
    (answer, started.elapsed())
}

#[test]
fn a_credential_id_with_too_many_failed_attempts_is_refused_for_a_while() {
    let (_tmp, root) = root();
    let alice = issue(&root, &["--as", "person:alice"]);
    let bob = issue(&root, &["--as", "person:bob"]);
    let alice_id = alice["id"].as_str().unwrap();
    // An id no credential has: it must be treated exactly as alice's.
    let nobody = if alice_id == "0123456789ab" {
        "ba9876543210"
    } else {
        "0123456789ab"
    };
    let server = Server::start(&root);

    for id in [alice_id, nobody] {
        for attempt in 1..=10 {
            let (answer, took) = try_token(&server, &wrong_token_for(id));
            assert_eq!(
                answer.status, 401,
                "{id} attempt {attempt}: {}",
                answer.body
            );
            assert_eq!(answer.json()["error"]["message"], "unauthorized");
            // Every refusal takes at least the floor, so its time says nothing about
            // whether the credential exists.
            assert!(took >= Duration::from_millis(100), "{id}: {took:?}");
        }
        // The eleventh is refused, the same for both ids.
        let (answer, _) = try_token(&server, &wrong_token_for(id));
        assert_eq!(answer.status, 429, "{id}: {}", answer.body);
        let error = &answer.json()["error"];
        assert_eq!(error["code"], "refused", "{error}");
        assert!(
            error["message"]
                .as_str()
                .unwrap()
                .starts_with("too many failed attempts with this credential"),
            "{}",
            answer.body
        );
        let wait: u64 = answer.header("retry-after").unwrap().parse().unwrap();
        assert!((1..=60).contains(&wait), "{wait}");
    }

    // The right token still gets in: knowing an id does not lock its owner out. It
    // clears the count, so the next wrong token is a 401 again.
    let (answer, _) = try_token(&server, alice["token"].as_str().unwrap());
    assert_eq!(answer.status, 200, "{}", answer.body);
    let (answer, _) = try_token(&server, &wrong_token_for(alice_id));
    assert_eq!(answer.status, 401, "{}", answer.body);
    // The id no credential has stays refused.
    let (answer, took) = try_token(&server, &wrong_token_for(nobody));
    assert_eq!(answer.status, 429, "{}", answer.body);
    assert!(took >= Duration::from_millis(100), "{took:?}");

    // Another credential is not affected.
    let mut client = Client::new(&server, bob["token"].as_str().unwrap());
    assert_eq!(client.initialize(), 200);
}

/// The ids in the write log of the vault at `vault`.
fn write_ids(vault: &Path) -> Vec<String> {
    let mut ids = Vec::new();
    let mut dirs = vec![vault.join(".exograph/writes")];
    while let Some(dir) = dirs.pop() {
        for entry in std::fs::read_dir(dir).unwrap() {
            let path = entry.unwrap().path();
            if path.is_dir() {
                dirs.push(path);
            } else {
                for line in std::fs::read_to_string(path).unwrap().lines() {
                    let entry: Value = serde_json::from_str(line).unwrap();
                    ids.push(entry["id"].as_str().unwrap().to_string());
                }
            }
        }
    }
    ids.sort();
    ids
}

fn git(dir: &Path, args: &[&str]) -> String {
    let out = Command::new("git")
        .arg("-C")
        .arg(dir)
        .args(args)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).unwrap()
}

/// The write ids named by the commits of the vault at `dir`, newest commit first, once
/// it has `count` commits.
fn committed(dir: &Path, count: usize) -> Vec<Vec<String>> {
    let deadline = Instant::now() + ANSWER;
    loop {
        let has = dir.join(".git").exists()
            && Command::new("git")
                .arg("-C")
                .arg(dir)
                .args(["rev-list", "--count", "HEAD"])
                .output()
                .ok()
                .and_then(|o| String::from_utf8(o.stdout).ok())
                .and_then(|n| n.trim().parse::<usize>().ok())
                .is_some_and(|n| n >= count);
        if has {
            break;
        }
        assert!(Instant::now() < deadline, "no {count} commits in {dir:?}");
        std::thread::sleep(Duration::from_millis(100));
    }
    git(dir, &["log", "--format=%x00%B"])
        .split('\0')
        .skip(1)
        .map(|body| {
            let mut ids: Vec<String> = body
                .lines()
                .filter_map(|l| l.strip_prefix("Exograph-Write: "))
                .map(str::to_string)
                .collect();
            ids.sort();
            ids
        })
        .collect()
}

#[test]
fn hosted_writes_are_committed_to_the_vault_with_their_ids() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        &format!("{ORG}\n[hosted]\ncommit_seconds = 1\n"),
    );
    let root = t.root.dir().to_path_buf();
    let vault = root.join("vaults/person/alice");

    // A write made locally, before the server starts, is committed at its first tick.
    let out = exograph(&[
        "call",
        "--root",
        root.to_str().unwrap(),
        "--as",
        "person:alice",
        "note_append",
        &json!({"note": "local.md", "title": "Local",
                "observations": [{"category": "fact", "text": "Written locally",
                                  "provenance": "stated", "unsourced": "the test"}]})
        .to_string(),
    ]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let local_ids = write_ids(&vault);
    assert_eq!(local_ids.len(), 1);
    assert_eq!(
        git(&vault, &["rev-list", "--all"]),
        "",
        "local mode commits nothing"
    );

    let issued = issue(&root, &["--as", "person:alice"]);
    let server = Server::start(&root);
    assert_eq!(committed(&vault, 1), std::slice::from_ref(&local_ids));

    let mut client = Client::new(&server, issued["token"].as_str().unwrap());
    assert_eq!(client.initialize(), 200);
    for (note, title) in [("hosted.md", "Hosted"), ("second.md", "Second")] {
        let args = json!({"note": note, "title": title,
            "observations": [{"category": "fact", "text": format!("Written over HTTP in {title}"),
                              "provenance": "stated", "unsourced": "the test"}]});
        let result = client.call("note_append", args).unwrap();
        assert_eq!(result["isError"], false, "{result}");
    }
    let mut hosted_ids = write_ids(&vault);
    hosted_ids.retain(|id| !local_ids.contains(id));
    assert_eq!(hosted_ids.len(), 2);

    // Every write is in a commit, each id named once, and nothing is left uncommitted.
    let deadline = Instant::now() + ANSWER;
    let commits = loop {
        let commits = committed(&vault, 2);
        let named: usize = commits.iter().map(Vec::len).sum();
        if named == 3 || Instant::now() > deadline {
            break commits;
        }
        std::thread::sleep(Duration::from_millis(100));
    };
    let mut named: Vec<String> = commits.iter().flatten().cloned().collect();
    named.sort();
    let mut all = write_ids(&vault);
    all.sort();
    assert_eq!(named, all, "{commits:?}");
    assert_eq!(commits.last().unwrap(), &local_ids);
    assert_eq!(git(&vault, &["status", "--porcelain"]), "");
    let tracked = git(&vault, &["ls-files"]);
    assert!(tracked.contains("hosted.md\n"), "{tracked}");
    assert!(tracked.contains(".exograph/authors/"), "{tracked}");
    assert!(git(&vault, &["log", "-1", "--format=%an"]).trim() == "exograph");
    drop(server);
}

/// SIGTERM or SIGINT stop the hosted server as the end of input stops a stdio one, and
/// it commits the writes it answered before it exits, however long `commit_seconds`
/// is: no write is left uncommitted until a hosted server runs on the root again.
#[cfg(unix)]
#[test]
fn a_signal_stops_the_hosted_server_after_one_last_commit() {
    for signal in ["TERM", "INT"] {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            &format!("{ORG}\n[hosted]\ncommit_seconds = 3600\n"),
        );
        let root = t.root.dir().to_path_buf();
        let vault = root.join("vaults/person/alice");
        let issued = issue(&root, &["--as", "person:alice"]);
        let mut server = Server::start(&root);
        let mut client = Client::new(&server, issued["token"].as_str().unwrap());
        assert_eq!(client.initialize(), 200);
        let args = json!({"note": "last.md", "title": "Last",
            "observations": [{"category": "fact", "text": "Written just before the stop",
                              "provenance": "stated", "unsourced": "the test"}]});
        let result = client.call("note_append", args).unwrap();
        assert_eq!(result["isError"], false, "{result}");
        let id = result["structuredContent"]["write_id"]
            .as_str()
            .unwrap()
            .to_string();

        let killed = Command::new("sh")
            .args(["-c", "kill -s \"$0\" \"$1\"", signal])
            .arg(server.child.id().to_string())
            .status()
            .unwrap();
        assert!(killed.success());
        let deadline = Instant::now() + ANSWER;
        let status = loop {
            if let Some(status) = server.child.try_wait().unwrap() {
                break status;
            }
            assert!(
                Instant::now() < deadline,
                "SIG{signal}: the server did not stop"
            );
            std::thread::sleep(Duration::from_millis(20));
        };
        assert!(status.success(), "SIG{signal}: {status:?}");
        // The process has exited: whatever it committed is there now.
        let log = git(&vault, &["log", "--format=%B"]);
        assert!(
            log.contains(&format!("Exograph-Write: {id}")),
            "SIG{signal}: {log}"
        );
        assert_eq!(git(&vault, &["status", "--porcelain"]), "", "SIG{signal}");
    }
}

/// SIGTERM while a write waits for the root's lock and a second write of the same
/// session waits its turn behind it. The server waits for both: once the lock is free
/// they are made, in the order they were sent, and committed before the process exits.
/// Before, the waiting call was dropped with the runtime and never made.
#[cfg(unix)]
#[test]
fn a_write_waiting_its_turn_at_a_signal_is_made_and_committed_before_the_exit() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        &format!("{ORG}\n[hosted]\ncommit_seconds = 3600\n"),
    );
    let root = t.root.dir().to_path_buf();
    let vault = root.join("vaults/person/alice");
    let issued = issue(&root, &["--as", "person:alice"]);
    let token = issued["token"].as_str().unwrap().to_string();
    let mut server = Server::start(&root);
    let mut client = Client::new(&server, &token);
    assert_eq!(client.initialize(), 200);
    let session = client.session.clone().unwrap();
    let held = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(root.join(".lock"))
        .unwrap();
    held.lock().unwrap();
    let addr = server.addr.clone();
    // Each call's stream has started, so the server has the call, before the next.
    let mut streams = Vec::new();
    for (id, note, title) in [(9, "first.md", "First"), (10, "second.md", "Second")] {
        let mut stream = tool_on_connection(
            &addr,
            &token,
            &session,
            id,
            "note_append",
            &json!({"note": note, "title": title,
                    "observations": [{"category": "fact", "text": "Sent before the stop",
                                      "provenance": "stated", "unsourced": "the test"}]}),
        );
        first_event_id(&mut stream, ANSWER)
            .unwrap_or_else(|| panic!("call {id} got no priming event"));
        streams.push(stream);
    }
    std::thread::sleep(Duration::from_millis(300));
    let killed = Command::new("kill")
        .args(["-s", "TERM"])
        .arg(server.child.id().to_string())
        .status()
        .unwrap();
    assert!(killed.success());
    std::thread::sleep(Duration::from_secs(1));
    assert!(
        server.child.try_wait().unwrap().is_none(),
        "the server exited while its writes waited for the lock"
    );
    drop(held);
    let deadline = Instant::now() + ANSWER;
    let status = loop {
        if let Some(status) = server.child.try_wait().unwrap() {
            break status;
        }
        assert!(Instant::now() < deadline, "the server did not stop");
        std::thread::sleep(Duration::from_millis(20));
    };
    assert!(status.success(), "{status:?}");
    for (note, title) in [("first.md", "First"), ("second.md", "Second")] {
        let written = std::fs::read_to_string(vault.join(note)).unwrap_or_default();
        assert!(written.contains(title), "{note}: {written}");
    }
    assert_eq!(write_ids(&vault).len(), 2);
    assert_eq!(git(&vault, &["status", "--porcelain"]), "");
    let log = git(&vault, &["log", "--format=%B"]);
    assert_eq!(log.matches("Exograph-Write: ").count(), 2, "{log}");
}

/// Issue #329: a session that was open before `exograph.toml` changed serves the new
/// `[[repo]]` list, as one opened later does.
#[test]
fn an_open_session_follows_the_repositories_of_the_config() {
    use exograph::git::testkit::TestRepo;
    let (tmp, root) = root();
    let config_path = root.join("exograph.toml");
    let config = format!("{ORG}\n[fetch]\npoll_seconds = 1\n");
    std::fs::write(&config_path, &config).unwrap();
    let token = issue(&root, &["--as", "person:alice"])["token"]
        .as_str()
        .unwrap()
        .to_string();
    let server = Server::start(&root);
    let mut client = Client::new(&server, &token);
    assert_eq!(client.initialize(), 200);
    let status = client.call("status", json!({})).unwrap();
    assert_eq!(status["structuredContent"]["totals"]["repos"], 0);

    let mut web = TestRepo::init(tmp.path().join("web"));
    web.write("src/page.rs", "fn render_quokka() {}\n");
    web.commit("Add the page");
    let id = "example.test/acme/web";
    let added = format!("{config}\n[[repo]]\nurl = {:?}\nid = {id:?}\n", web.url());
    std::fs::write(&config_path, &added).unwrap();
    let deadline = Instant::now() + ANSWER;
    loop {
        let status = client.call("status", json!({"repo": [id]})).unwrap();
        assert_eq!(status["isError"], false, "{status}");
        if status["structuredContent"]["repos"][0]["indexed"].is_string() {
            break;
        }
        assert!(Instant::now() < deadline, "not indexed: {status}");
        std::thread::sleep(Duration::from_millis(50));
    }
    let mut later = Client::new(&server, &token);
    assert_eq!(later.initialize(), 200);
    for session in [&mut client, &mut later] {
        let status = session.call("status", json!({})).unwrap();
        assert_eq!(status["structuredContent"]["totals"]["repos"], 1);
        let found = session
            .call("search", json!({"query": "render_quokka"}))
            .unwrap();
        assert!(found.to_string().contains("src/page.rs"), "{found}");
    }

    // While the file is bad no caller can be checked, so requests are refused. The
    // session goes on once it is good, here without the repository.
    std::fs::write(&config_path, format!("{added}[[repo]\n")).unwrap();
    assert_eq!(client.call("status", json!({})), Err(503));
    std::fs::write(&config_path, &config).unwrap();
    for (tool, arguments) in [
        ("status", json!({"repo": [id]})),
        ("search", json!({"query": "render_quokka", "repo": [id]})),
    ] {
        let gone = client.call(tool, arguments).unwrap();
        assert_eq!(
            gone["structuredContent"]["error"]["code"], "not_found",
            "{gone}"
        );
    }
    let all = client
        .call("search", json!({"query": "render_quokka"}))
        .unwrap();
    assert_eq!(all["isError"], false, "{all}");
    assert_eq!(all["structuredContent"]["hits"], json!([]), "{all}");
}
