//! End to end, live activity (issue 34, M4): the built binary serves tool calls over
//! stdio and over HTTP, and a subscriber in this process, reading the root's event file
//! the way the web UI's server does, sees each call within 500 ms of its answer.
//!
//! The servers are separate processes, so these events reach the subscriber through
//! the file under `index/` and the hub's polling, the path a stdio agent's calls take
//! to a UI started beside it.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::Path;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant, SystemTime};

use exograph::access::Chain;
use exograph::mcp::events::{Event, EventHub, Item, Start, Transport, Viewer};
use exograph::store::Root;
use exograph::store::testkit::TestRoot;
use serde_json::{Value, json};

/// The budget of `docs/ui/DESIGN.md`, section 12: a call's event on screen within this.
const BUDGET: Duration = Duration::from_millis(500);
/// How long a server may take to answer. Generous: the suite runs many processes.
const ANSWER: Duration = Duration::from_secs(60);

const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]

[people.bob]

[agents.alice-assistant]
owner = "person:alice"
"#;

fn root() -> (tempfile::TempDir, Root) {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    let note = t.root.dir().join("vaults/org/handbook.md");
    std::fs::write(
        &note,
        "---\ntitle: Handbook\n---\n# Handbook\n\n- [fact] Deploys happen on Thursday #stated\n",
    )
    .unwrap();
    let root = t.root.clone();
    (tmp, root)
}

/// What a subscriber received, and when.
struct Received {
    at: Instant,
    wall: SystemTime,
    event: Event,
}

/// A subscriber for `viewer` on a thread of its own, from now on.
fn subscribe(root: &Root, viewer: &str) -> Receiver<Received> {
    let hub = EventHub::open(root);
    let chain = Chain::parse(viewer).unwrap();
    let viewer = Viewer::new(&root.config, &chain).unwrap();
    let (tx, rx) = channel();
    let (ready_tx, ready_rx) = channel();
    std::thread::spawn(move || {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        runtime.block_on(async move {
            let mut sub = hub.subscribe(viewer, Start::Now);
            // Read once, so that `Now` is fixed before the test makes its first call.
            let _ = tokio::time::timeout(Duration::from_millis(20), sub.next()).await;
            let _ = ready_tx.send(());
            while let Some(item) = sub.next().await {
                if let Ok(Item::Event { event, .. }) = item {
                    let received = Received {
                        at: Instant::now(),
                        wall: SystemTime::now(),
                        event: *event,
                    };
                    if tx.send(received).is_err() {
                        return;
                    }
                }
            }
        });
    });
    ready_rx.recv_timeout(ANSWER).unwrap();
    rx
}

/// Milliseconds since the Unix epoch of an event's `t`, `YYYY-MM-DDTHH:MM:SS.mmmZ`.
fn millis_of_t(t: &str) -> i64 {
    let (seconds, millis) = t.trim_end_matches('Z').split_once('.').unwrap();
    let date = &seconds[..10];
    let (y, m, d): (i64, i64, i64) = (
        date[..4].parse().unwrap(),
        date[5..7].parse().unwrap(),
        date[8..10].parse().unwrap(),
    );
    let (hh, mm, ss): (i64, i64, i64) = (
        seconds[11..13].parse().unwrap(),
        seconds[14..16].parse().unwrap(),
        seconds[17..19].parse().unwrap(),
    );
    // Days from the civil date (Howard Hinnant's algorithm).
    let y = if m <= 2 { y - 1 } else { y };
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let doy = (153 * (if m > 2 { m - 3 } else { m + 9 }) + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146_097 + doe - 719_468;
    ((days * 86_400 + hh * 3600 + mm * 60 + ss) * 1000) + millis.parse::<i64>().unwrap()
}

fn wall_millis(time: SystemTime) -> i64 {
    time.duration_since(SystemTime::UNIX_EPOCH)
        .unwrap()
        .as_millis() as i64
}

/// Checks that the event of the call answered at `answered` arrived within the budget,
/// both from the answer and from the moment the server says the call finished.
fn within_budget(rx: &Receiver<Received>, answered: Instant, tool: &str) -> Event {
    let got = rx
        .recv_timeout(Duration::from_secs(10))
        .unwrap_or_else(|_| panic!("no event for {tool}"));
    assert_eq!(got.event.tool, tool);
    let from_answer = got.at.saturating_duration_since(answered);
    assert!(
        from_answer < BUDGET,
        "{tool}: {from_answer:?} from the answer to the subscriber"
    );
    let from_finish = wall_millis(got.wall) - millis_of_t(&got.event.t);
    assert!(
        from_finish < BUDGET.as_millis() as i64,
        "{tool}: {from_finish} ms from the call finishing to the subscriber"
    );
    got.event
}

// ---------------------------------------------------------------------------
// stdio
// ---------------------------------------------------------------------------

struct StdioServer {
    child: Child,
    stdin: ChildStdin,
    stdout: Receiver<String>,
    next_id: u64,
}

impl StdioServer {
    /// `exograph serve --as <as_> [--for <for_>]`.
    fn start(root: &Path, as_: &str, for_: Option<&str>) -> StdioServer {
        let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
        command
            .args(["serve", "--root"])
            .arg(root)
            .args(["--as", as_]);
        if let Some(for_) = for_ {
            command.args(["--for", for_]);
        }
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take().unwrap();
        let out = child.stdout.take().unwrap();
        let (tx, stdout) = channel();
        std::thread::spawn(move || {
            for line in BufReader::new(out).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let mut server = StdioServer {
            child,
            stdin,
            stdout,
            next_id: 1,
        };
        server.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "live-e2e", "version": "0.1"}}),
        );
        server.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
        server
    }

    fn send(&mut self, message: &Value) {
        writeln!(self.stdin, "{message}").unwrap();
        self.stdin.flush().unwrap();
    }

    fn request(&mut self, method: &str, params: Value) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        self.send(&json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
        let deadline = Instant::now() + ANSWER;
        loop {
            let line = self
                .stdout
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .expect("the server answers");
            let frame: Value = serde_json::from_str(&line).unwrap();
            if frame["id"] == json!(id) {
                return frame;
            }
        }
    }
}

impl Drop for StdioServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[test]
fn a_stdio_agents_calls_reach_its_owner_within_the_budget() {
    let (_tmp, root) = root();
    let alice = subscribe(&root, "person:alice");
    let bob = subscribe(&root, "person:bob");
    let mut server = StdioServer::start(root.dir(), "agent:alice-assistant", Some("person:alice"));
    let calls = [
        ("status", json!({})),
        ("search", json!({"query": "Thursday", "scope": ["notes"]})),
        ("read", json!({"note": "handbook.md", "vault": "org"})),
        ("search", json!({"query": "deploys"})),
        ("read", json!({"note": "nowhere.md", "vault": "org"})),
    ];
    for (tool, arguments) in calls {
        let frame = server.request("tools/call", json!({"name": tool, "arguments": arguments}));
        let answered = Instant::now();
        assert!(frame["result"].is_object(), "{frame}");
        let event = within_budget(&alice, answered, tool);
        assert_eq!(event.transport, Transport::Stdio);
        assert_eq!(
            event.chain,
            Some(vec![
                "person:alice".to_string(),
                "agent:alice-assistant".to_string()
            ])
        );
        assert_eq!(event.client.as_deref(), Some("live-e2e 0.1"));
        assert_eq!(
            event.ok,
            frame["result"]["isError"] != json!(true),
            "{frame}"
        );
    }
    assert!(
        bob.recv_timeout(Duration::from_millis(300)).is_err(),
        "bob sees none of alice's agent's calls"
    );
}

// ---------------------------------------------------------------------------
// HTTP
// ---------------------------------------------------------------------------

struct HttpServer {
    child: Child,
    addr: String,
    _stderr: Receiver<String>,
}

impl HttpServer {
    fn start(root: &Path) -> HttpServer {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let err = child.stderr.take().unwrap();
        let (tx, rx) = channel();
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
        HttpServer {
            child,
            addr,
            _stderr: rx,
        }
    }

    /// One POST to `/mcp`; the response headers and the JSON-RPC message with `id`,
    /// when the request has one.
    fn post(
        &self,
        token: &str,
        session: Option<&str>,
        message: &Value,
    ) -> (Vec<(String, String)>, Option<Value>) {
        let id = message.get("id").cloned();
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let body = message.to_string();
        let mut head = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n\
             Authorization: Bearer {token}\r\nContent-Type: application/json\r\n\
             Accept: application/json, text/event-stream\r\n",
            self.addr,
            body.len()
        );
        if let Some(session) = session {
            head.push_str(&format!(
                "Mcp-Session-Id: {session}\r\nMCP-Protocol-Version: 2025-06-18\r\n"
            ));
        }
        head.push_str("\r\n");
        stream.write_all(head.as_bytes()).unwrap();
        stream.write_all(body.as_bytes()).unwrap();
        let mut reader = BufReader::new(stream);
        let mut headers = Vec::new();
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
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
        let Some(id) = id else {
            return (headers, None);
        };
        // The answer is an event stream (chunked) or JSON; read until the message is in.
        let mut text = String::new();
        let mut buf = [0u8; 4096];
        loop {
            let found = text
                .split(['\n', '\r'])
                .filter_map(|l| l.strip_prefix("data:").or(Some(l)))
                .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
                .find(|m| m["id"] == id);
            if found.is_some() {
                return (headers, found);
            }
            let n = reader.read(&mut buf).unwrap();
            if n == 0 {
                return (headers, None);
            }
            text.push_str(&String::from_utf8_lossy(&buf[..n]));
        }
    }
}

impl Drop for HttpServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn issue(root: &Path, as_: &str) -> String {
    let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(["credential", "issue", "--root"])
        .arg(root)
        .args(["--as", as_])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    issued["token"].as_str().unwrap().to_string()
}

#[test]
fn an_http_agents_calls_reach_its_owner_within_the_budget() {
    let (_tmp, root) = root();
    let token = issue(root.dir(), "agent:alice-assistant");
    let alice = subscribe(&root, "person:alice");
    let bob = subscribe(&root, "person:bob");
    let server = HttpServer::start(root.dir());
    let (headers, init) = server.post(
        &token,
        None,
        &json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "live-http", "version": "0.2"}}}),
    );
    assert!(init.is_some(), "initialize answers");
    let session = headers
        .iter()
        .find(|(n, _)| n == "mcp-session-id")
        .map(|(_, v)| v.clone())
        .expect("a session id");
    server.post(
        &token,
        Some(&session),
        &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
    );
    let calls = [
        ("status", json!({})),
        ("search", json!({"query": "Thursday"})),
        ("read", json!({"note": "handbook.md", "vault": "org"})),
    ];
    for (i, (tool, arguments)) in calls.into_iter().enumerate() {
        let (_, message) = server.post(
            &token,
            Some(&session),
            &json!({"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments}}),
        );
        let answered = Instant::now();
        assert!(message.is_some(), "{tool} answers");
        let event = within_budget(&alice, answered, tool);
        assert_eq!(event.transport, Transport::Http);
        assert_eq!(event.chain, Some(vec!["agent:alice-assistant".to_string()]));
    }
    assert!(
        bob.recv_timeout(Duration::from_millis(300)).is_err(),
        "bob sees none of alice's agent's calls"
    );
}

/// The stdio and the HTTP server of one root write one event file, and one subscriber
/// sees both, in the order they were made.
#[test]
fn stdio_and_http_calls_of_one_root_reach_one_subscriber() {
    let (_tmp, root) = root();
    let token = issue(root.dir(), "person:alice");
    let alice = subscribe(&root, "person:alice");
    let http = HttpServer::start(root.dir());
    let mut stdio = StdioServer::start(root.dir(), "person:alice", None);
    let (headers, _) = http.post(
        &token,
        None,
        &json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "live-http", "version": "0.2"}}}),
    );
    let session = headers
        .iter()
        .find(|(n, _)| n == "mcp-session-id")
        .map(|(_, v)| v.clone())
        .expect("a session id");
    let mut transports = Vec::new();
    for round in 0..3 {
        stdio.request("tools/call", json!({"name": "status", "arguments": {}}));
        transports.push(within_budget(&alice, Instant::now(), "status").transport);
        http.post(
            &token,
            Some(&session),
            &json!({"jsonrpc": "2.0", "id": 100 + round, "method": "tools/call",
                    "params": {"name": "status", "arguments": {}}}),
        );
        transports.push(within_budget(&alice, Instant::now(), "status").transport);
    }
    assert_eq!(
        transports,
        [
            Transport::Stdio,
            Transport::Http,
            Transport::Stdio,
            Transport::Http,
            Transport::Stdio,
            Transport::Http
        ]
    );
}
