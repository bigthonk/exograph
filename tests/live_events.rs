//! End to end, live activity (issue 34, M4): the built binary serves tool calls over
//! stdio and over HTTP, and a subscriber in this process, reading the root's event file
//! the way the web UI's server does, sees each call within 500 ms of its answer.
//!
//! The servers are separate processes, so these events reach the subscriber through
//! the file under `index/` and the hub's polling, the path a stdio agent's calls take
//! to a UI started beside it.

mod ui_binary;

use std::ffi::OsStr;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::Path;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{Receiver, RecvTimeoutError, channel};
use std::time::{Duration, Instant, SystemTime};

use exograph::access::Chain;
use exograph::mcp::events::{Event, EventHub, Item, Start, Transport, Viewer};
use exograph::store::Root;
use exograph::store::testkit::TestRoot;
use serde_json::{Value, json};

/// The budget of `docs/ui/DESIGN.md`, section 12: a call's event on screen within this.
const BUDGET: Duration = Duration::from_millis(500);
/// How long a viewer who must see nothing is watched, once the viewer who may has
/// the event: twice the budget, and many polls of the file.
const QUIET: Duration = Duration::from_secs(1);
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
    // Indexed before any server starts: a server's own first pass races its first
    // search, and the search must find the note.
    exograph::store::sync_catalog(&t.root, &t.lease(), &[]).unwrap();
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
            // `Now` is fixed when the subscription is made: every call from here on is
            // delivered.
            let mut sub = hub.subscribe(viewer, Start::Now).unwrap();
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

/// A call of each of the eight tools, a write among them, and one that fails.
fn every_tool() -> Vec<(&'static str, Value)> {
    vec![
        ("status", json!({})),
        ("search", json!({"query": "Thursday", "scope": ["notes"]})),
        ("read", json!({"note": "handbook.md", "vault": "org"})),
        ("links", json!({"note": "handbook.md", "vault": "org"})),
        ("map", json!({})),
        ("symbol", json!({"op": "definitions", "name": "deploy"})),
        ("history", json!({"op": "log"})),
        (
            "note_append",
            json!({"note": "log.md", "title": "Log", "observations": [
                {"category": "fact", "text": "Deploys need a pelican", "provenance": "stated",
                 "unsourced": "the owner said so"}]}),
        ),
        ("read", json!({"note": "nowhere.md", "vault": "org"})),
    ]
}

/// The vault and path of every note location (`vault`, `note`, `checksum`) in `value`.
fn note_locs(value: &Value, out: &mut Vec<(String, String)>) {
    match value {
        Value::Object(map) => {
            if let (Some(Value::String(vault)), Some(Value::String(note)), Some(Value::String(_))) =
                (map.get("vault"), map.get("note"), map.get("checksum"))
            {
                out.push((vault.clone(), note.clone()));
            }
            map.values().for_each(|v| note_locs(v, out));
        }
        Value::Array(items) => items.iter().for_each(|v| note_locs(v, out)),
        _ => {}
    }
}

/// The vault and the path of a note place.
fn note(p: &exograph::mcp::events::Place) -> (Option<&str>, Option<&str>) {
    (p.vault.as_deref(), p.note.as_deref())
}

/// What the event of `tool` must say, given the MCP answer `frame`: the operation, the
/// outcome, a time, and the places the answer named.
fn check_event(event: &Event, tool: &str, frame: &Value) {
    assert_eq!(event.tool, tool);
    let ok = frame.get("error").is_none() && frame["result"]["isError"] != json!(true);
    assert_eq!(event.ok, ok, "{tool}: {frame}");
    assert!(event.ms < ANSWER.as_millis() as u64, "{tool}: {}", event.ms);
    if !ok {
        assert!(event.error.is_some(), "{tool}: a failure names its code");
        return;
    }
    // Every note the answer located is among the places the event names, for each
    // tool alike (the event keeps at most 50).
    let mut located = Vec::new();
    note_locs(&frame["result"]["structuredContent"], &mut located);
    if matches!(tool, "search" | "read") {
        assert!(
            !located.is_empty(),
            "{tool}: the answer locates no note: {frame}"
        );
    }
    if located.len() < 50 {
        for (vault, path) in &located {
            let named = event
                .touched
                .iter()
                .chain(event.subject.as_ref())
                .any(|p| note(p) == (Some(vault.as_str()), Some(path.as_str())));
            assert!(named, "{tool}: {vault}/{path} is not in {event:?}");
        }
    }
    match tool {
        "read" | "links" => {
            let subject = event.subject.as_ref().expect("the note the call was about");
            assert_eq!(note(subject), (Some("org"), Some("handbook.md")), "{tool}");
        }
        "search" => assert!(
            event
                .touched
                .iter()
                .any(|p| note(p) == (Some("org"), Some("handbook.md"))),
            "search: {:?}",
            event.touched
        ),
        "note_append" => {
            let write = event.write.as_ref().expect("a write");
            assert_eq!(write.note, "log.md");
            assert_eq!(write.line_ids.len(), 1);
            let text = serde_json::to_string(event).unwrap();
            assert!(!text.contains("pelican"), "the text is never recorded");
        }
        _ => {}
    }
}

struct StdioServer {
    child: Child,
    /// `None` once closed.
    stdin: Option<ChildStdin>,
    stdout: Receiver<String>,
    next_id: u64,
}

impl StdioServer {
    /// `exograph serve --as <as_> [--for <for_>]`.
    fn start(root: &Path, as_: &str, for_: Option<&str>) -> StdioServer {
        Self::spawn(OsStr::new(env!("CARGO_BIN_EXE_exograph")), root, as_, for_)
    }

    fn spawn(binary: &OsStr, root: &Path, as_: &str, for_: Option<&str>) -> StdioServer {
        let mut command = Command::new(binary);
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
            stdin: Some(stdin),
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
        let stdin = self.stdin.as_mut().expect("the server's input is open");
        writeln!(stdin, "{message}").unwrap();
        stdin.flush().unwrap();
    }

    /// Ends the server's input, as a client that is done does, and waits for it to exit.
    fn close(&mut self) -> std::process::ExitStatus {
        self.stdin = None;
        let deadline = Instant::now() + ANSWER;
        loop {
            if let Some(status) = self.child.try_wait().unwrap() {
                return status;
            }
            assert!(
                Instant::now() < deadline,
                "stdio server did not exit at EOF"
            );
            std::thread::sleep(Duration::from_millis(5));
        }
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
    for (tool, arguments) in every_tool() {
        let frame = server.request("tools/call", json!({"name": tool, "arguments": arguments}));
        let answered = Instant::now();
        assert!(frame["result"].is_object(), "{frame}");
        let event = within_budget(&alice, answered, tool);
        check_event(&event, tool, &frame);
        assert_eq!(event.transport, Transport::Stdio);
        assert_eq!(
            event.chain,
            Some(vec![
                "person:alice".to_string(),
                "agent:alice-assistant".to_string()
            ])
        );
        assert_eq!(event.client.as_deref(), Some("live-e2e 0.1"));
    }
    quiet_subscriber(&bob, "bob sees none of alice's agent's calls");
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
        HttpServer::start_with(root, &[])
    }

    /// `exograph serve --http 127.0.0.1:0` with the `extra` flags.
    fn start_with(root: &Path, extra: &[&str]) -> HttpServer {
        Self::spawn(OsStr::new(env!("CARGO_BIN_EXE_exograph")), root, extra)
    }

    fn spawn(binary: &OsStr, root: &Path, extra: &[&str]) -> HttpServer {
        let mut child = Command::new(binary)
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .args(extra)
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

fn revoke(root: &Path, token: &str) {
    let id = exograph::access::credential::token_id(token).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(["credential", "revoke", "--root"])
        .arg(root)
        .arg(id)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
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
    for (i, (tool, arguments)) in every_tool().into_iter().enumerate() {
        let (_, message) = server.post(
            &token,
            Some(&session),
            &json!({"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments}}),
        );
        let answered = Instant::now();
        let message = message.unwrap_or_else(|| panic!("{tool} answers"));
        let event = within_budget(&alice, answered, tool);
        check_event(&event, tool, &message);
        assert_eq!(event.transport, Transport::Http);
        assert_eq!(event.chain, Some(vec!["agent:alice-assistant".to_string()]));
    }
    quiet_subscriber(&bob, "bob sees none of alice's agent's calls");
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

// ---------------------------------------------------------------------------
// GET /api/events
// ---------------------------------------------------------------------------

/// One frame of an event stream, and when it arrived; `None` once the stream ended.
type Frame = Option<(Instant, String)>;

/// Opens `GET <path>` with `token` (and `Last-Event-ID` when given) and reads it on a
/// thread of its own: the status, and each frame as it comes.
fn open_stream(
    addr: &str,
    token: Option<&str>,
    path: &str,
    last_event_id: Option<&str>,
    method: &str,
) -> (u16, Vec<(String, String)>, Receiver<Frame>) {
    read_stream(
        TcpStream::connect(addr).unwrap(),
        addr,
        token,
        path,
        last_event_id,
        method,
    )
}

fn read_stream(
    mut stream: TcpStream,
    addr: &str,
    token: Option<&str>,
    path: &str,
    last_event_id: Option<&str>,
    method: &str,
) -> (u16, Vec<(String, String)>, Receiver<Frame>) {
    stream.set_read_timeout(Some(ANSWER)).unwrap();
    let mut head = format!("{method} {path} HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n");
    if let Some(token) = token {
        head.push_str(&format!("Authorization: Bearer {token}\r\n"));
    }
    if let Some(id) = last_event_id {
        head.push_str(&format!("Last-Event-ID: {id}\r\n"));
    }
    head.push_str("Content-Length: 0\r\n\r\n");
    stream.write_all(head.as_bytes()).unwrap();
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
    let chunked = headers
        .iter()
        .any(|(n, v)| n == "transfer-encoding" && v.eq_ignore_ascii_case("chunked"));
    let (tx, rx) = channel();
    std::thread::spawn(move || {
        let mut frame = Vec::new();
        let mut line = String::new();
        let mut buf = [0u8; 4096];
        let mut chunk = Vec::new();
        loop {
            let piece = if chunked {
                line.clear();
                if reader.read_line(&mut line).unwrap_or(0) == 0 {
                    break;
                }
                let Ok(size) = usize::from_str_radix(line.trim(), 16) else {
                    break;
                };
                if size == 0 {
                    break;
                }
                chunk.resize(size + 2, 0);
                if reader.read_exact(&mut chunk).is_err() {
                    break;
                }
                &chunk[..size]
            } else {
                match reader.read(&mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => &buf[..n],
                }
            };
            // A read or HTTP chunk can end in the middle of a UTF-8 character.
            for &byte in piece {
                frame.push(byte);
                if frame.ends_with(b"\n\n") {
                    let text = String::from_utf8(std::mem::take(&mut frame)).unwrap();
                    if tx.send(Some((Instant::now(), text))).is_err() {
                        return;
                    }
                }
            }
        }
        let _ = tx.send(None);
    });
    (status, headers, rx)
}

fn opening_or_heartbeat(text: &str) -> bool {
    text.lines()
        .all(|line| line.is_empty() || line.starts_with(':') || line.starts_with("retry:"))
}

/// Watches a stream for [`QUIET`]: no call may come, and the stream must stay open (a
/// stream that ended shows nothing because it is gone, not because it was cut).
fn quiet_stream(rx: &Receiver<Frame>, what: &str) {
    let deadline = Instant::now() + QUIET;
    loop {
        match rx.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
            Ok(Some((_, text))) => assert!(opening_or_heartbeat(&text), "{what}: unexpected event"),
            Ok(None) | Err(RecvTimeoutError::Disconnected) => panic!("{what}: the stream ended"),
            Err(RecvTimeoutError::Timeout) => return,
        }
    }
}

/// The same for an in-process subscriber: nothing for [`QUIET`], and still subscribed.
fn quiet_subscriber(rx: &Receiver<Received>, what: &str) {
    match rx.recv_timeout(QUIET) {
        Err(RecvTimeoutError::Timeout) => {}
        Err(RecvTimeoutError::Disconnected) => panic!("{what}: the subscriber is gone"),
        Ok(received) => panic!("{what}: {:?}", received.event),
    }
}

/// The next `event: call` frame within `within`, parsed, with its id and arrival.
fn next_call(rx: &Receiver<Frame>, within: Duration) -> Option<(Instant, String, Event)> {
    next_call_as(rx, within)
}

fn next_call_as<T: serde::de::DeserializeOwned>(
    rx: &Receiver<Frame>,
    within: Duration,
) -> Option<(Instant, String, T)> {
    let deadline = Instant::now() + within;
    loop {
        let frame = rx
            .recv_timeout(deadline.saturating_duration_since(Instant::now()))
            .ok()??;
        let (at, text) = frame;
        if opening_or_heartbeat(&text) {
            continue;
        }
        assert_eq!(
            text.lines().find_map(|l| l.strip_prefix("event: ")),
            Some("call")
        );
        let id = text
            .lines()
            .find_map(|l| l.strip_prefix("id: "))
            .unwrap()
            .to_string();
        let data = text.lines().find_map(|l| l.strip_prefix("data: ")).unwrap();
        return Some((at, id, serde_json::from_str(data).unwrap()));
    }
}

/// `POST /api/<tool>` with `token`.
fn api_call(addr: &str, token: &str, tool: &str, args: &Value) -> u16 {
    let mut stream = TcpStream::connect(addr).unwrap();
    stream.set_read_timeout(Some(ANSWER)).unwrap();
    let body = args.to_string();
    let head = format!(
        "POST /api/{tool} HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n\
         Authorization: Bearer {token}\r\nContent-Type: application/json\r\n\
         Content-Length: {}\r\n\r\n{body}",
        body.len()
    );
    stream.write_all(head.as_bytes()).unwrap();
    let mut text = String::new();
    let _ = stream.read_to_string(&mut text);
    text.split(' ').nth(1).unwrap().parse().unwrap()
}

#[test]
fn the_api_streams_an_agents_calls_to_its_owner_alone_within_the_budget() {
    let (_tmp, root) = root();
    let alice = issue(root.dir(), "person:alice");
    let bob = issue(root.dir(), "person:bob");
    // This case uses only public endpoints, so it can run against either event store.
    let binary = ui_binary::binary();
    ui_binary::sync_candidate(root.dir());
    let server = HttpServer::spawn(&binary, root.dir(), &["--ui"]);
    let (status, headers, alice_rx) =
        open_stream(&server.addr, Some(&alice), "/api/events", None, "GET");
    assert_eq!(status, 200);
    assert!(
        headers
            .iter()
            .any(|(n, v)| n == "content-type" && v.starts_with("text/event-stream")),
        "{headers:?}"
    );
    let (_, _, own_rx) = open_stream(&server.addr, Some(&alice), "/api/events?own=1", None, "GET");
    let (_, _, bob_rx) = open_stream(&server.addr, Some(&bob), "/api/events", None, "GET");
    // The opening frame. The server subscribes before it sends the head, so every
    // call made from here on is on each stream.
    for rx in [&alice_rx, &own_rx, &bob_rx] {
        let (_, opening) = rx.recv_timeout(ANSWER).unwrap().unwrap();
        assert!(opening.starts_with("retry: "), "{opening}");
    }

    let mut agent = StdioServer::spawn(
        &binary,
        root.dir(),
        "agent:alice-assistant",
        Some("person:alice"),
    );
    let mut ids = Vec::new();
    for (tool, arguments) in [
        ("search", json!({"query": "Thursday"})),
        ("read", json!({"note": "handbook.md", "vault": "org"})),
    ] {
        let answer = agent.request("tools/call", json!({"name": tool, "arguments": arguments}));
        let answered = Instant::now();
        let (at, id, event) = next_call(&alice_rx, Duration::from_secs(10))
            .unwrap_or_else(|| panic!("alice's stream shows {tool}"));
        let latency = at.saturating_duration_since(answered);
        assert!(
            latency < BUDGET,
            "{tool}: {latency:?} from the answer to /api/events"
        );
        assert!(event.ok, "{tool}: {answer}");
        check_event(&event, tool, &answer);
        assert_eq!(
            (event.tool.as_str(), event.transport),
            (tool, Transport::Stdio)
        );
        assert_eq!(
            id,
            format!("{}-{}", id.split('-').next().unwrap(), event.seq)
        );
        ids.push(id);
        let (_, own_id, _) = next_call(&own_rx, Duration::from_secs(10)).unwrap();
        assert_eq!(own_id, *ids.last().unwrap());
    }
    // alice's own UI call: on the stream that asked for it, marked, and not on the other.
    assert_eq!(api_call(&server.addr, &alice, "status", &json!({})), 200);
    let (_, _, ui) = next_call(&own_rx, Duration::from_secs(10)).expect("the UI's own call");
    assert_eq!(
        (ui.tool.as_str(), ui.via),
        ("status", Some(exograph::mcp::events::Via::Ui))
    );
    assert_eq!(ui.transport, Transport::Http);
    quiet_stream(
        &alice_rx,
        "alice's stream without own=1 leaves out her UI call",
    );
    quiet_stream(&bob_rx, "bob sees none of alice's calls");

    // A reconnect with the first id resumes after it.
    let (_, _, resumed) = open_stream(
        &server.addr,
        Some(&alice),
        "/api/events",
        Some(&ids[0]),
        "GET",
    );
    let (_, id, event) = next_call(&resumed, Duration::from_secs(10)).unwrap();
    assert_eq!(
        (id.as_str(), event.tool.as_str()),
        (ids[1].as_str(), "read")
    );
    // So does `from`, and `from=oldest` starts with the first event kept.
    let path = format!("/api/events?from={}", ids[0]);
    let (_, _, from) = open_stream(&server.addr, Some(&alice), &path, None, "GET");
    assert_eq!(next_call(&from, Duration::from_secs(10)).unwrap().1, ids[1]);
    let (_, _, oldest) = open_stream(
        &server.addr,
        Some(&alice),
        "/api/events?from=oldest",
        None,
        "GET",
    );
    assert_eq!(
        next_call(&oldest, Duration::from_secs(10)).unwrap().1,
        ids[0]
    );

    // Revoked: the next event ends the stream with `denied`, and nothing of it shows.
    revoke(root.dir(), &alice);
    agent.request("tools/call", json!({"name": "status", "arguments": {}}));
    let deadline = Instant::now() + Duration::from_secs(10);
    let mut frames = Vec::new();
    loop {
        match alice_rx.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
            Ok(Some((_, text))) => frames.push(text),
            Ok(None) => break,
            Err(_) => panic!("the stream did not end: {frames:?}"),
        }
    }
    assert!(
        frames
            .last()
            .is_some_and(|f| f.starts_with("event: denied\n")),
        "{frames:?}"
    );
    assert!(
        !frames.iter().any(|f| f.contains("event: call")),
        "{frames:?}"
    );
}

#[test]
fn the_events_route_wants_a_token_a_get_and_a_cursor() {
    let (_tmp, root) = root();
    let alice = issue(root.dir(), "person:alice");
    let server = HttpServer::start_with(root.dir(), &["--ui"]);
    let (status, _, _) = open_stream(&server.addr, None, "/api/events", None, "GET");
    assert_eq!(status, 401);
    let (status, headers, _) = open_stream(&server.addr, Some(&alice), "/api/events", None, "POST");
    assert_eq!(status, 405);
    assert!(
        headers.iter().any(|(n, v)| n == "allow" && v == "GET"),
        "{headers:?}"
    );
    let (status, _, _) = open_stream(
        &server.addr,
        Some(&alice),
        "/api/events?from=nonsense",
        None,
        "GET",
    );
    assert_eq!(status, 400);
    for query in ["?own=yes", "?from=oldest&from=oldest", "?since=1"] {
        let (status, _, _) = open_stream(
            &server.addr,
            Some(&alice),
            &format!("/api/events{query}"),
            None,
            "GET",
        );
        assert_eq!(status, 400, "{query}");
    }
    // Without --ui there is no API at all.
    let plain = HttpServer::start(root.dir());
    let (status, _, _) = open_stream(&plain.addr, Some(&alice), "/api/events", None, "GET");
    assert_ne!(status, 200);
}

/// `GET /api/trace` with `token`: the status and the JSON answer.
fn trace(addr: &str, token: &str, query: &str) -> (u16, Value) {
    let mut stream = TcpStream::connect(addr).unwrap();
    stream.set_read_timeout(Some(ANSWER)).unwrap();
    write!(
        stream,
        "GET /api/trace{query} HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n\
         Authorization: Bearer {token}\r\n\r\n"
    )
    .unwrap();
    let mut text = String::new();
    stream.read_to_string(&mut text).unwrap();
    let status = text.split(' ').nth(1).unwrap().parse().unwrap();
    let body = text.split_once("\r\n\r\n").unwrap().1;
    (status, serde_json::from_str(body).unwrap_or(Value::Null))
}

/// Waits until the root's event file holds `seq`.
fn recorded(root: &Root, seq: u64) {
    let path = exograph::mcp::events::store::events_path(root);
    let deadline = Instant::now() + ANSWER;
    loop {
        let head = exograph::mcp::events::store::EventStore::open_existing(&path)
            .ok()
            .flatten()
            .and_then(|s| s.head().ok());
        if head.is_some_and(|h| h >= seq) {
            return;
        }
        assert!(Instant::now() < deadline, "{seq} calls were not recorded");
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// The parity of the trace route, caller by caller, over HTTP: `GET /api/trace`
/// holds exactly the events, cut exactly alike, that `GET /api/events?from=oldest`
/// streams to the same token, and that the hub gives the same chain under the vault
/// decision MCP makes (`Viewer::new`, which is `access::reach`), newest first.
#[test]
fn over_http_the_trace_page_holds_what_the_stream_and_mcp_decide_for_each_caller() {
    let (_tmp, root) = root();
    let diary = root.dir().join("vaults/person/bob/diary.md");
    std::fs::create_dir_all(diary.parent().unwrap()).unwrap();
    std::fs::write(
        &diary,
        "---\ntitle: Diary\n---\n# Diary\n\n- [fact] Thursday is my day off #stated\n",
    )
    .unwrap();
    let callers = ["person:alice", "person:bob", "agent:alice-assistant"];
    let tokens: Vec<String> = callers.iter().map(|c| issue(root.dir(), c)).collect();
    let server = HttpServer::start_with(root.dir(), &["--ui"]);
    let mut made = 0;
    for caller in callers {
        let mut agent = StdioServer::start(root.dir(), caller, None);
        for (tool, arguments) in [
            ("search", json!({"query": "Thursday"})),
            ("read", json!({"note": "diary.md", "vault": "person/bob"})),
            ("status", json!({})),
        ] {
            agent.request("tools/call", json!({"name": tool, "arguments": arguments}));
            made += 1;
        }
        // Recorded before the server is killed: a killed process loses what its
        // recorder had not written yet.
        recorded(&root, made);
    }
    // One call of alice's through the API: hers with own=1, and no one else's.
    assert_eq!(
        api_call(&server.addr, &tokens[0], "status", &json!({})),
        200
    );
    made += 1;
    recorded(&root, made);

    let hub = EventHub::open(&root);
    let mut shown = Vec::new();
    for (caller, token) in callers.iter().zip(&tokens) {
        for own in [false, true] {
            let query = if own {
                "?own=1&limit=1000"
            } else {
                "?limit=1000"
            };
            let (status, page) = trace(&server.addr, token, query);
            assert_eq!(status, 200, "{caller}: {page}");
            let events: Vec<Event> = serde_json::from_value(page["events"].clone()).unwrap();
            assert!(page.get("older").is_none(), "{caller}: {page}");

            // The hub, for the same chain, under the decision MCP makes.
            let chain = Chain::parse(caller).unwrap();
            let viewer = Viewer::new(&root.config, &chain)
                .unwrap()
                .with_ui_calls(own);
            let replay = hub.replay(&viewer, None, 1000).unwrap();
            let mut expected: Vec<Event> = replay
                .items
                .into_iter()
                .map(|item| match item {
                    Item::Event { event, .. } => *event,
                    other => panic!("{other:?}"),
                })
                .collect();
            expected.reverse();
            assert_eq!(events, expected, "{caller}, own {own}");
            assert_eq!(
                page["newest"].as_str(),
                replay.cursor.map(|c| c.to_string()).as_deref(),
                "{caller}"
            );

            // The stream from the oldest, for the same token: the same events.
            let path = format!("/api/events?from=oldest{}", if own { "&own=1" } else { "" });
            let (status, _, rx) = open_stream(&server.addr, Some(token), &path, None, "GET");
            assert_eq!(status, 200);
            let mut streamed = Vec::new();
            while streamed.len() < events.len() {
                let (_, _, event) = next_call(&rx, Duration::from_secs(10))
                    .unwrap_or_else(|| panic!("{caller}: the stream ended early"));
                streamed.push(event);
            }
            quiet_stream(
                &rx,
                &format!("{caller}: the stream holds no more than the page"),
            );
            streamed.reverse();
            assert_eq!(streamed, events, "{caller}, own {own}");
            shown.push((caller.to_string(), own, events));
        }
    }

    // What the parity was over: each caller's own calls, alice's agent's for alice,
    // bob's diary to bob alone, and alice's API call to her alone, with own=1.
    let of = |caller: &str, own: bool| -> &Vec<Event> {
        &shown
            .iter()
            .find(|(c, o, _)| c == caller && *o == own)
            .unwrap()
            .2
    };
    let diary_shown = |events: &Vec<Event>| {
        events.iter().any(|e| {
            e.subject
                .as_ref()
                .is_some_and(|p| p.vault.as_deref() == Some("person/bob"))
        })
    };
    assert_eq!(
        of("person:alice", false).len(),
        6,
        "her calls and her agent's"
    );
    assert_eq!(of("person:alice", true).len(), 7, "and her API call");
    assert_eq!(of("person:bob", false).len(), 3);
    assert_eq!(of("agent:alice-assistant", false).len(), 3);
    assert!(diary_shown(of("person:bob", false)));
    assert!(!diary_shown(of("person:alice", true)));
    assert!(!diary_shown(of("agent:alice-assistant", true)));
    assert!(of("person:bob", true).iter().all(|e| e.via.is_none()));

    // Calls bob may not see do not count against his limit: newer calls of alice's
    // and her agent's sit above his newest, and a page of one is still his newest.
    let (_, page) = trace(&server.addr, &tokens[1], "?limit=1");
    let first: Vec<Event> = serde_json::from_value(page["events"].clone()).unwrap();
    assert_eq!(first, of("person:bob", false)[..1], "{page}");
    assert!(page["older"].is_string(), "{page}");
}

#[test]
fn the_trace_route_wants_a_token_a_get_and_a_good_query() {
    let (_tmp, root) = root();
    let alice = issue(root.dir(), "person:alice");
    let server = HttpServer::start_with(root.dir(), &["--ui"]);
    let (status, _, _) = open_stream(&server.addr, None, "/api/trace", None, "GET");
    assert_eq!(status, 401);
    let (status, headers, _) = open_stream(&server.addr, Some(&alice), "/api/trace", None, "POST");
    assert_eq!(status, 405);
    assert!(
        headers.iter().any(|(n, v)| n == "allow" && v == "GET"),
        "{headers:?}"
    );
    for query in [
        "?before=nonsense",
        "?limit=0",
        "?limit=1001",
        "?limit=ten",
        "?own=0",
        "?limit=5&limit=6",
        "?after=ab-1",
        "?own=",
    ] {
        let (status, body) = trace(&server.addr, &alice, query);
        assert_eq!(status, 400, "{query}: {body}");
        assert_eq!(body["error"]["code"], "invalid_argument", "{query}: {body}");
    }
    // No event file yet: an empty page, no cursors.
    let (status, page) = trace(&server.addr, &alice, "");
    assert_eq!((status, page), (200, json!({"events": []})));
}

/// A server that exits after its client is done writes the events of its last calls
/// before it ends, so none is lost with the process.
#[test]
fn a_server_writes_the_events_of_its_last_calls_before_it_exits() {
    let (_tmp, root) = root();
    let mut agent = StdioServer::start(root.dir(), "person:alice", None);
    agent.request("tools/call", json!({"name": "status", "arguments": {}}));
    agent.request(
        "tools/call",
        json!({"name": "read", "arguments": {"note": "handbook.md"}}),
    );
    assert!(agent.close().success());
    let path = exograph::mcp::events::store::events_path(&root);
    let store = exograph::mcp::events::store::EventStore::open_existing(&path)
        .unwrap()
        .expect("the event file was made");
    assert_eq!(store.head().unwrap(), 2);
}

/// A failed read can name a target larger than a tool answer. It still
/// occupies one trace entry, including when stdio closes immediately after it.
#[test]
fn a_large_failed_read_at_stdio_eof_replays_on_trace_and_the_stream() {
    let (_tmp, root) = root();
    let binary = ui_binary::binary();
    let alice = issue(root.dir(), "person:alice");
    let mut agent = StdioServer::spawn(&binary, root.dir(), "agent:alice-assistant", None);
    // Hold the portable writer until after EOF, so both calls are still
    // pending at shutdown. The reference SQLite store ignores this lock.
    let lock = std::fs::File::create(root.dir().join("index/events-v1.lock")).unwrap();
    lock.try_lock().unwrap();
    agent.request("tools/call", json!({"name": "status", "arguments": {}}));
    let note = format!("{}.md", "n".repeat(270_000));
    let failure = agent.request(
        "tools/call",
        json!({"name": "read", "arguments": {"vault": "org", "note": note}}),
    );
    assert_eq!(failure["result"]["isError"], true);
    agent.stdin = None;
    std::thread::sleep(Duration::from_millis(200));
    drop(lock);
    assert!(agent.close().success());

    // A new process must be able to replay the last call and page past it.
    let server = HttpServer::spawn(&binary, root.dir(), &["--ui"]);
    let (status, page) = trace(&server.addr, &alice, "?limit=1");
    assert_eq!(status, 200);
    assert_eq!(page["events"].as_array().unwrap().len(), 1);
    let read = &page["events"][0];
    assert_eq!(read["tool"], "read");
    assert_eq!(read["ok"], false);
    // The owner sees the code. Only the calling chain sees the message.
    assert_eq!(read["error"], json!({"code": "not_found"}));
    assert!(
        read["subject"]["note"] == note,
        "the failed target must be intact"
    );
    assert_eq!(read["args_summary"], format!("{}…", "n".repeat(199)));
    let before = page["older"].as_str().unwrap();
    let (status, older) = trace(&server.addr, &alice, &format!("?before={before}"));
    assert_eq!(status, 200);
    assert_eq!(older["events"].as_array().unwrap().len(), 1);
    assert_eq!(older["events"][0]["tool"], "status");
    assert!(older.get("older").is_none());

    let connection = TcpStream::connect(&server.addr).unwrap();
    let (status, _, rx) = read_stream(
        connection.try_clone().unwrap(),
        &server.addr,
        Some(&alice),
        "/api/events?from=oldest",
        None,
        "GET",
    );
    assert_eq!(status, 200);
    // Compare the original JSON, including fields a typed Event would ignore.
    let (_, first_id, first) = next_call_as::<Value>(&rx, ANSWER).unwrap();
    assert_eq!(older["events"][0], first);
    connection.shutdown(std::net::Shutdown::Both).unwrap();
    drop(rx);
    let (status, _, resumed) = open_stream(
        &server.addr,
        Some(&alice),
        "/api/events",
        Some(&first_id),
        "GET",
    );
    assert_eq!(status, 200);
    let (_, id, last) = next_call_as::<Value>(&resumed, ANSWER).unwrap();
    assert_eq!(page["newest"], id);
    assert_eq!(before, id);
    assert!(*read == last, "the stream and trace must agree");
    quiet_stream(&resumed, "a reconnect replays the last call exactly once");

    // Exercise the portable recorder in its own process. Holding its
    // process-wide queue here cannot delay other tests' writers.
    if root.dir().join("index/events-v1.rattle").is_file() {
        check_busy_trace(root.dir(), &server.addr, &alice, &page);
    }
}

fn check_busy_trace(root: &Path, addr: &str, alice: &str, published: &Value) {
    let lock = std::fs::File::open(root.join("index/events-v1.lock")).unwrap();
    lock.try_lock().unwrap();
    assert_eq!(api_call(addr, alice, "status", &json!({})), 200);
    let start = Instant::now();
    let (status, pending) = trace(addr, alice, "?own=1&limit=1");
    let elapsed = start.elapsed();
    // Allow scheduling and HTTP overhead, but reject a one-second wait
    // or the longer shutdown drain in place of the trace budget.
    assert!(
        (BUDGET..Duration::from_millis(850)).contains(&elapsed),
        "{elapsed:?}"
    );
    assert_eq!(status, 200);
    assert!(
        pending == *published,
        "trace must still serve the published page"
    );
    drop(lock);
    let (status, current) = trace(addr, alice, "?own=1&limit=1");
    assert_eq!(status, 200);
    assert_eq!(current["events"][0]["tool"], "status");
    assert_eq!(
        current["events"][0]["seq"],
        published["events"][0]["seq"].as_u64().unwrap() + 1
    );
}

/// A trace page's `newest` is where the stream picks up: the first event of
/// `GET /api/events?from=<newest>` is the first call after the page, nothing missed or
/// twice. A `before` of a file that was deleted and made again pages the new file and
/// says `reset`.
#[test]
fn the_trace_hands_over_to_the_stream_and_says_when_the_file_is_new() {
    let (_tmp, root) = root();
    let alice = issue(root.dir(), "person:alice");
    let server = HttpServer::start_with(root.dir(), &["--ui"]);
    let mut agent = StdioServer::start(root.dir(), "person:alice", None);
    for _ in 0..3 {
        agent.request("tools/call", json!({"name": "status", "arguments": {}}));
    }
    recorded(&root, 3);
    let (status, page) = trace(&server.addr, &alice, "?limit=2");
    assert_eq!(status, 200, "{page}");
    let newest = page["newest"].as_str().unwrap().to_string();
    let older = page["older"].as_str().unwrap().to_string();
    assert!(newest.ends_with("-3") && older.ends_with("-2"), "{page}");
    let (status, _, rx) = open_stream(
        &server.addr,
        Some(&alice),
        &format!("/api/events?from={newest}"),
        None,
        "GET",
    );
    assert_eq!(status, 200);
    agent.request(
        "tools/call",
        json!({"name": "read", "arguments": {"note": "handbook.md", "vault": "org"}}),
    );
    let (_, id, event) = next_call(&rx, Duration::from_secs(10)).expect("the call after the page");
    assert_eq!((event.tool.as_str(), event.seq), ("read", 4));
    assert!(id.ends_with("-4"), "{id}");

    // The event file is deleted under the running servers; the next call makes a new one.
    let path = exograph::mcp::events::store::events_path(&root);
    exograph::mcp::events::store::EventStore::remove(&path).unwrap();
    agent.request("tools/call", json!({"name": "map", "arguments": {}}));
    recorded(&root, 1);
    let (status, page) = trace(&server.addr, &alice, &format!("?before={older}"));
    assert_eq!(status, 200, "{page}");
    assert_eq!(page["reset"], json!(true), "{page}");
    let events = page["events"].as_array().unwrap();
    assert_eq!(events.len(), 1, "{page}");
    assert_eq!(events[0]["tool"], "map");
    let epoch_of = |cursor: &str| cursor.split('-').next().unwrap().to_string();
    assert_ne!(epoch_of(page["newest"].as_str().unwrap()), epoch_of(&older));
}
