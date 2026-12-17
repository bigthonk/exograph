//! Audit P1, check 1.1 run A: blocking calls on async runtime workers.
//!
//! Commit b0ae803. Both servers run on a tokio `current_thread` runtime (one thread,
//! `src/mcp/server.rs` and `src/mcp/http.rs`), so anything that blocks that thread
//! stops every request of the process, pings and other sessions included.
//!
//! Tests marked `#[ignore = "audit P1 finding ..."]` assert the correct behaviour and
//! FAIL on this commit: each is the reproducer of the finding it names. Tests marked
//! `#[ignore = "audit P1 evidence, slow: ..."]` pass but take longer than two seconds.
//! The other tests are evidence that the server handles the case correctly, and pass.
//!
//! Run the evidence:  cargo test --locked --test audit_p1_01a
//! Run the findings:  cargo test --locked --test audit_p1_01a -- --ignored
//!
//! The tests start the `exograph` binary cargo built for them; set `AUDIT_EXOGRAPH_BIN`
//! to the path of another build (a release build, say) to test that one instead.
//!
//! How a call is made slow: every `note_append` takes `<root>/.lock` and waits up to
//! 30 seconds for it while holding its session's lock. The test holds that file lock
//! itself, as a second writer (another server, or `exograph call`) would.

use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{Receiver, RecvTimeoutError, channel};
use std::time::{Duration, Instant};

use exograph::store::testkit::TestRoot;
use serde_json::{Value, json};

const CONFIG: &str = "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\n\n[people.bob]\n";

/// How long an answer that should be prompt may take. Generous for a loaded machine,
/// and well under the 30 seconds a write waits for `<root>/.lock`.
const PROMPT: Duration = Duration::from_secs(10);
/// How long any answer may take at all.
const ANSWER: Duration = Duration::from_secs(60);

/// The binary under test: `AUDIT_EXOGRAPH_BIN` when set (a release build, say), else the
/// one cargo built for this test.
fn exograph_bin() -> PathBuf {
    std::env::var_os("AUDIT_EXOGRAPH_BIN")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_BIN_EXE_exograph")))
}

fn root() -> (tempfile::TempDir, PathBuf) {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG);
    let dir = t.root.dir().to_path_buf();
    (tmp, dir)
}

/// Holds `<root>/.lock` the way a second writer does, until dropped.
fn hold_write_lock(root: &Path) -> File {
    let file = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(root.join(".lock"))
        .unwrap();
    file.lock().unwrap();
    file
}

fn note_append_args(note: &str) -> Value {
    json!({"note": note, "title": "T",
           "observations": [{"category": "fact", "text": "x", "provenance": "stated",
                             "unsourced": "the audit test"}]})
}

// ---------------------------------------------------------------------------
// stdio
// ---------------------------------------------------------------------------

struct Stdio1 {
    child: Child,
    stdin: Option<ChildStdin>,
    stdout: Receiver<String>,
}

impl Stdio1 {
    fn start(root: &Path) -> Stdio1 {
        let mut child = Command::new(exograph_bin())
            .arg("serve")
            .arg("--root")
            .arg(root)
            .args(["--as", "person:alice"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take();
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
        let mut server = Stdio1 {
            child,
            stdin,
            stdout,
        };
        server.send(&json!({"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "audit-p1", "version": "0.1"}}}));
        let first = server.next(ANSWER).expect("the server answers initialize");
        assert_eq!(first["id"], 1, "{first}");
        server.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
        server
    }

    fn send(&mut self, message: &Value) {
        let stdin = self.stdin.as_mut().unwrap();
        writeln!(stdin, "{message}").unwrap();
        stdin.flush().unwrap();
    }

    fn call(&mut self, id: u64, tool: &str, arguments: Value) {
        self.send(&json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                          "params": {"name": tool, "arguments": arguments}}));
    }

    /// The next frame, or `None` when none comes within `wait`.
    fn next(&mut self, wait: Duration) -> Option<Value> {
        match self.stdout.recv_timeout(wait) {
            Ok(line) => Some(serde_json::from_str(&line).unwrap()),
            Err(RecvTimeoutError::Timeout) => None,
            Err(RecvTimeoutError::Disconnected) => panic!("the server closed its output"),
        }
    }

    /// Frames until the one with `id`, within `wait`; the ids seen before it.
    fn until_id(&mut self, id: u64, wait: Duration) -> (Option<Value>, Vec<Value>) {
        let deadline = Instant::now() + wait;
        let mut before = Vec::new();
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            match self.next(left) {
                Some(frame) if frame["id"] == json!(id) => return (Some(frame), before),
                Some(frame) => before.push(frame["id"].clone()),
                None => return (None, before),
            }
        }
    }
}

impl Drop for Stdio1 {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// Evidence: one slow call runs off the runtime (`spawn_blocking`), so a ping sent
/// while it waits is answered at once.
#[test]
fn stdio_a_slow_call_alone_does_not_stop_a_ping() {
    let (_tmp, root) = root();
    let mut server = Stdio1::start(&root);
    let held = hold_write_lock(&root);
    server.call(2, "note_append", note_append_args("a.md"));
    std::thread::sleep(Duration::from_millis(300));
    server.send(&json!({"jsonrpc": "2.0", "id": 9, "method": "ping"}));
    let started = Instant::now();
    let (ping, before) = server.until_id(9, PROMPT);
    assert!(ping.is_some(), "no ping answer within {PROMPT:?}");
    assert!(before.is_empty(), "the write answered first: {before:?}");
    eprintln!(
        "ping answered in {:?} while the write waited",
        started.elapsed()
    );
    drop(held);
    let (write, _) = server.until_id(2, ANSWER);
    let write = write.expect("the write ends once the lock is free");
    assert_eq!(write["result"]["isError"], false, "{write}");
}

/// P1-01a-1, over stdio. A second tool call, sent while a first one waits, takes the
/// session lock on the runtime thread (`Handler::note_client` in `call_tool`), so the
/// one runtime thread waits for the first call and nothing else is answered.
#[test]
fn stdio_a_second_call_does_not_stop_a_ping() {
    let (_tmp, root) = root();
    let mut server = Stdio1::start(&root);
    let held = hold_write_lock(&root);
    server.call(2, "note_append", note_append_args("a.md"));
    std::thread::sleep(Duration::from_millis(300));
    server.call(3, "status", json!({}));
    std::thread::sleep(Duration::from_millis(300));
    server.send(&json!({"jsonrpc": "2.0", "id": 9, "method": "ping"}));
    let started = Instant::now();
    let (ping, _) = server.until_id(9, PROMPT);
    let answered_in_time = ping.is_some();
    // Free the lock so that the server can finish, then see in what order it answered.
    drop(held);
    let (late, before) = if answered_in_time {
        (ping, Vec::new())
    } else {
        server.until_id(9, ANSWER)
    };
    eprintln!(
        "ping answered: {answered_in_time} within {PROMPT:?}; finally after {:?}, \
         behind the answers to ids {before:?}",
        started.elapsed()
    );
    assert!(late.is_some(), "the ping was never answered");
    assert!(
        answered_in_time,
        "a ping waited {:?} for another call's lock (answered after ids {before:?})",
        started.elapsed()
    );
}

// ---------------------------------------------------------------------------
// HTTP
// ---------------------------------------------------------------------------

fn issue(root: &Path, who: &str) -> String {
    let out = Command::new(exograph_bin())
        .args(["credential", "issue", "--root"])
        .arg(root)
        .args(["--as", who])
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

struct Http {
    child: Child,
    addr: String,
}

impl Http {
    fn start(root: &Path) -> Http {
        let mut child = Command::new(exograph_bin())
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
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
        // Keep draining standard error so that the server never blocks on it.
        std::thread::spawn(move || while rx.recv().is_ok() {});
        Http { child, addr }
    }
}

impl Drop for Http {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// One answer: status, the session header if any, and the body (de-chunked).
#[derive(Debug)]
struct Answer {
    status: u16,
    session: Option<String>,
    body: String,
}

/// The JSON-RPC message with `id` in the `data:` lines of an event stream.
fn message_with_id(body: &str, id: u64) -> Option<Value> {
    body.lines()
        .filter_map(|l| l.strip_prefix("data:"))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id))
}

/// Sends one request on a connection of its own, on a thread of its own; the answer
/// arrives on the receiver. Reading stops once a message with `id` is in the body.
fn send(
    addr: &str,
    method: &str,
    headers: Vec<(String, String)>,
    body: String,
    id: Option<u64>,
) -> Receiver<Answer> {
    send_to(addr, method, "/mcp", headers, body, id)
}

/// [`send`], to `path`.
fn send_to(
    addr: &str,
    method: &str,
    path: &str,
    headers: Vec<(String, String)>,
    body: String,
    id: Option<u64>,
) -> Receiver<Answer> {
    let (tx, rx) = channel();
    let addr = addr.to_string();
    let method = method.to_string();
    let path = path.to_string();
    std::thread::spawn(move || {
        let Ok(mut stream) = TcpStream::connect(&addr) else {
            return;
        };
        let _ = stream.set_read_timeout(Some(ANSWER));
        let mut head = format!(
            "{method} {path} HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\nContent-Length: {}\r\n",
            body.len()
        );
        for (name, value) in &headers {
            head.push_str(&format!("{name}: {value}\r\n"));
        }
        head.push_str("\r\n");
        if stream.write_all(head.as_bytes()).is_err() || stream.write_all(body.as_bytes()).is_err()
        {
            return;
        }
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        if reader.read_line(&mut line).unwrap_or(0) == 0 {
            return;
        }
        let status: u16 = line
            .split(' ')
            .nth(1)
            .and_then(|s| s.parse().ok())
            .unwrap_or(0);
        let (mut session, mut chunked, mut length) = (None, false, None);
        loop {
            line.clear();
            if reader.read_line(&mut line).unwrap_or(0) == 0 {
                break;
            }
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            if let Some((name, value)) = l.split_once(':') {
                let (name, value) = (name.to_ascii_lowercase(), value.trim().to_string());
                match name.as_str() {
                    "mcp-session-id" => session = Some(value),
                    "transfer-encoding" => chunked = value.eq_ignore_ascii_case("chunked"),
                    "content-length" => length = value.parse::<usize>().ok(),
                    _ => {}
                }
            }
        }
        let mut text = String::new();
        if chunked {
            loop {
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
                let mut chunk = vec![0u8; size + 2];
                if reader.read_exact(&mut chunk).is_err() {
                    break;
                }
                text.push_str(&String::from_utf8_lossy(&chunk[..size]));
                if id.is_some_and(|id| message_with_id(&text, id).is_some()) {
                    break;
                }
            }
        } else if let Some(length) = length {
            let mut bytes = vec![0u8; length];
            if reader.read_exact(&mut bytes).is_ok() {
                text = String::from_utf8_lossy(&bytes).into_owned();
            }
        } else {
            let _ = reader.read_to_string(&mut text);
        }
        let _ = tx.send(Answer {
            status,
            session,
            body: text,
        });
    });
    rx
}

struct Session {
    addr: String,
    token: String,
    id: Option<String>,
}

impl Session {
    fn headers(&self) -> Vec<(String, String)> {
        let mut headers = vec![
            ("Authorization".into(), format!("Bearer {}", self.token)),
            ("Content-Type".into(), "application/json".into()),
            (
                "Accept".into(),
                "application/json, text/event-stream".into(),
            ),
        ];
        if let Some(id) = &self.id {
            headers.push(("Mcp-Session-Id".into(), id.clone()));
            headers.push(("MCP-Protocol-Version".into(), "2025-06-18".into()));
        }
        headers
    }

    fn open(addr: &str, token: &str) -> Session {
        let mut session = Session {
            addr: addr.to_string(),
            token: token.to_string(),
            id: None,
        };
        let init = json!({"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "audit-p1", "version": "0.1"}}});
        let answer = send(addr, "POST", session.headers(), init.to_string(), Some(1))
            .recv_timeout(ANSWER)
            .expect("initialize answers");
        assert_eq!(answer.status, 200, "{answer:?}");
        session.id = answer.session.clone();
        assert!(session.id.is_some(), "{answer:?}");
        let note = json!({"jsonrpc": "2.0", "method": "notifications/initialized"});
        let answer = send(addr, "POST", session.headers(), note.to_string(), None)
            .recv_timeout(ANSWER)
            .expect("the notification is taken");
        assert_eq!(answer.status, 202, "{answer:?}");
        session
    }

    fn call(&self, id: u64, tool: &str, arguments: Value) -> Receiver<Answer> {
        let message = json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                             "params": {"name": tool, "arguments": arguments}});
        send(
            &self.addr,
            "POST",
            self.headers(),
            message.to_string(),
            Some(id),
        )
    }
}

/// A request with no token: answered `401` after the refusal floor, touching no session.
fn probe_401(addr: &str) -> Receiver<Answer> {
    send(addr, "GET", Vec::new(), String::new(), None)
}

/// Evidence: over HTTP a slow call holds up neither another session nor a request
/// without a token, as long as its own session sends nothing else.
#[test]
fn http_a_slow_call_holds_up_only_its_own_session() {
    let (_tmp, root) = root();
    let (alice, bob) = (issue(&root, "person:alice"), issue(&root, "person:bob"));
    let server = Http::start(&root);
    let a = Session::open(&server.addr, &alice);
    let b = Session::open(&server.addr, &bob);
    let held = hold_write_lock(&root);
    let write = a.call(2, "note_append", note_append_args("a.md"));
    std::thread::sleep(Duration::from_millis(300));
    let other = b.call(2, "status", json!({})).recv_timeout(PROMPT);
    let other = other.expect("session b waited for session a's write");
    let message = message_with_id(&other.body, 2).expect("an answer to the call");
    assert_eq!(message["result"]["isError"], false, "{message}");
    let probe = probe_401(&server.addr).recv_timeout(PROMPT);
    assert_eq!(probe.expect("a 401 waited for a write").status, 401);
    assert!(
        write.try_recv().is_err(),
        "the write ended while its lock was held"
    );
    drop(held);
    let write = write.recv_timeout(ANSWER).expect("the write ends");
    let message = message_with_id(&write.body, 2).expect("an answer to the write");
    assert_eq!(message["result"]["isError"], false, "{message}");
}

/// P1-01a-1, over HTTP. When session `a` sends a second call while its first waits,
/// the second call blocks the one runtime thread on `a`'s session lock: session `b`
/// and even a request without a token get no answer until `a`'s first call ends.
#[test]
fn http_a_second_call_in_one_session_does_not_stall_the_server() {
    let (_tmp, root) = root();
    let (alice, bob) = (issue(&root, "person:alice"), issue(&root, "person:bob"));
    let server = Http::start(&root);
    let a = Session::open(&server.addr, &alice);
    let b = Session::open(&server.addr, &bob);
    let held = hold_write_lock(&root);
    let write = a.call(2, "note_append", note_append_args("a.md"));
    std::thread::sleep(Duration::from_millis(300));
    let second = a.call(3, "status", json!({}));
    std::thread::sleep(Duration::from_millis(300));
    let started = Instant::now();
    let other = b.call(2, "status", json!({}));
    let probe = probe_401(&server.addr);
    let other_in_time = other.recv_timeout(PROMPT).is_ok();
    let probe_in_time = probe.recv_timeout(Duration::from_secs(1)).is_ok();
    let waited = started.elapsed();
    drop(held);
    let write_ok = write.recv_timeout(ANSWER).is_ok();
    let second_ok = second.recv_timeout(ANSWER).is_ok();
    eprintln!(
        "session b answered within {PROMPT:?}: {other_in_time}; 401 probe answered: \
         {probe_in_time}; waited {waited:?}; after the lock was freed, write answered: \
         {write_ok}, second call answered: {second_ok}"
    );
    assert!(
        other_in_time && probe_in_time,
        "session b ({other_in_time}) and a request without a token ({probe_in_time}) \
         waited {waited:?} for session a's lock"
    );
}

/// Sends one request on a connection of its own and closes the connection without
/// reading the answer, as a client that gives up does.
fn fire(addr: &str, headers: &[(String, String)], body: &str) {
    let Ok(mut stream) = TcpStream::connect(addr) else {
        return;
    };
    let mut head = format!(
        "POST /mcp HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\nContent-Length: {}\r\n",
        body.len()
    );
    for (name, value) in headers {
        head.push_str(&format!("{name}: {value}\r\n"));
    }
    head.push_str("\r\n");
    let _ = stream.write_all(head.as_bytes());
    let _ = stream.write_all(body.as_bytes());
    let _ = stream.flush();
    // Give the server a moment to read the request before the connection goes.
    let _ = stream.set_read_timeout(Some(Duration::from_millis(50)));
    let mut byte = [0u8; 1];
    let _ = stream.read(&mut byte);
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
    let lines = String::from_utf8_lossy(&out.stdout).lines().count();
    lines.checked_sub(1)
}

/// P1-01a-2. Tool calls go to `spawn_blocking` with no bound of their own, so the only
/// limit is tokio's default pool of 512 threads. Writes from all HTTP sessions run one
/// at a time, so while one write waits, each further write holds a pool thread. One
/// credential opens enough sessions, each sending one write and hanging up, to fill
/// the pool; a read of another person's session then waits behind the writes.
#[test]
#[ignore = "audit P1 evidence, cannot run since the fix: it opens 560 sessions with one credential, past the session cap; fixed by mcp: a call waits for its session and for a thread without holding the runtime thread; tests/mcp_http.rs writes_that_wait_hold_no_thread_and_do_not_hold_up_reads checks the same within the caps"]
fn http_waiting_writes_do_not_take_every_thread_or_stall_reads() {
    const WRITES: usize = 560;
    let (_tmp, root) = root();
    let (alice, bob) = (issue(&root, "person:alice"), issue(&root, "person:bob"));
    let server = Http::start(&root);
    let pid = server.child.id();
    let b = Session::open(&server.addr, &bob);
    let before = threads_of(pid);
    let held = hold_write_lock(&root);
    for n in 0..WRITES {
        let session = Session::open(&server.addr, &alice);
        let message = json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "note_append", "arguments": note_append_args(&format!("n{n}.md"))}});
        fire(&server.addr, &session.headers(), &message.to_string());
    }
    std::thread::sleep(Duration::from_secs(2));
    let during = threads_of(pid);
    let started = Instant::now();
    let read = b.call(2, "status", json!({})).recv_timeout(PROMPT);
    let read_in_time = read.is_ok();
    let waited = started.elapsed();
    drop(held);
    eprintln!(
        "{WRITES} waiting writes: server threads {before:?} before, {during:?} during; \
         session b's status answered within {PROMPT:?}: {read_in_time} ({waited:?})"
    );
    assert!(
        read_in_time,
        "a read of another session waited {waited:?} behind {WRITES} waiting writes \
         (server threads {before:?} -> {during:?})"
    );
}

/// A ping of session `s`, on a connection of its own; how long the answer took.
fn ping_time(s: &Session, id: u64) -> Option<Duration> {
    let started = Instant::now();
    let message = json!({"jsonrpc": "2.0", "id": id, "method": "ping"});
    send(&s.addr, "POST", s.headers(), message.to_string(), Some(id))
        .recv_timeout(ANSWER)
        .ok()
        .map(|_| started.elapsed())
}

/// Session `b` pings every 20 ms while session `a` reads `note`; the slowest ping, and
/// the size of the HTTP body that carried the read's answer.
fn slowest_ping_during_read(root: &Path, note: &str) -> (Duration, usize) {
    let (alice, bob) = (issue(root, "person:alice"), issue(root, "person:bob"));
    let server = Http::start(root);
    let a = Session::open(&server.addr, &alice);
    let b = Session::open(&server.addr, &bob);
    let arguments = json!({"note": note, "vault": "person/alice", "max_lines": 2000});
    // The indexer builds the index after the server starts; until then a read fails.
    let deadline = Instant::now() + ANSWER;
    let mut warm = 100;
    loop {
        warm += 1;
        let answer = a.call(warm, "read", arguments.clone()).recv_timeout(ANSWER);
        let message = answer.ok().and_then(|a| message_with_id(&a.body, warm));
        if message.is_some_and(|m| m["result"]["isError"] == json!(false)) {
            break;
        }
        assert!(Instant::now() < deadline, "the note never became readable");
        std::thread::sleep(Duration::from_millis(200));
    }
    let read = a.call(2, "read", arguments);
    let mut slowest = Duration::ZERO;
    let mut id = 10;
    let answer = loop {
        if let Ok(answer) = read.try_recv() {
            break answer;
        }
        id += 1;
        if let Some(t) = ping_time(&b, id) {
            slowest = slowest.max(t);
        }
        std::thread::sleep(Duration::from_millis(20));
    };
    let message = message_with_id(&answer.body, 2).expect("an answer to the read");
    assert_eq!(message["result"]["isError"], false, "{message}");
    (slowest, answer.body.len())
}

/// A note of `lines` lines of `width` bytes in `person/alice`.
fn root_with_note(lines: usize, width: usize) -> (tempfile::TempDir, PathBuf) {
    let (tmp, root) = root();
    let dir = root.join("vaults/person/alice");
    std::fs::create_dir_all(&dir).unwrap();
    let line = "x".repeat(width);
    let mut text = String::from("# Big\n\n");
    for n in 0..lines {
        text.push_str(&format!("{n} {line}\n"));
    }
    std::fs::write(dir.join("big.md"), text).unwrap();
    (tmp, root)
}

/// Evidence: the answer is serialised on the runtime thread (`tool_result` and rmcp's
/// transport), but every answer is cut to 256 KiB first (`src/mcp/mod.rs:435`), so even
/// a read of a note of 8 MB, the largest the reader takes, stalls no other session.
#[test]
#[ignore = "audit P1 evidence, slow: reads an 8 MB note in a debug build"]
fn http_the_largest_read_answer_does_not_stall_another_session() {
    let (_tmp, root) = root_with_note(2000, 4_000);
    let (slowest, body) = slowest_ping_during_read(&root, "big.md");
    eprintln!("slowest ping of session b {slowest:?}; answer body {body} bytes");
    assert!(body < 1024 * 1024, "the answer was not cut: {body} bytes");
    assert!(slowest < Duration::from_secs(1), "a ping took {slowest:?}");
}

/// Evidence: below the pool's 512 threads, writes that wait do not hold up a read of
/// another session; the stall of P1-01a-2 needs the pool to be full.
#[test]
fn http_a_few_waiting_writes_do_not_stall_reads() {
    const WRITES: usize = 20;
    let (_tmp, root) = root();
    let (alice, bob) = (issue(&root, "person:alice"), issue(&root, "person:bob"));
    let server = Http::start(&root);
    let b = Session::open(&server.addr, &bob);
    let held = hold_write_lock(&root);
    for n in 0..WRITES {
        let session = Session::open(&server.addr, &alice);
        let message = json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "note_append", "arguments": note_append_args(&format!("n{n}.md"))}});
        fire(&server.addr, &session.headers(), &message.to_string());
    }
    let read = b.call(2, "status", json!({})).recv_timeout(PROMPT);
    drop(held);
    let read = read.expect("a read waited behind a few waiting writes");
    let message = message_with_id(&read.body, 2).expect("an answer to the call");
    assert_eq!(message["result"]["isError"], false, "{message}");
}

const AGENTS: &str = "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\n\n[people.bob]\n\n[agents.a1]\nowner = \"person:alice\"\n\n[agents.a2]\nowner = \"person:alice\"\n\n[agents.a3]\nowner = \"person:alice\"\n";

/// One exchange of `token` for `agent`: the new token, and how long the answer took.
fn exchange(addr: &str, token: &str, agent: &str) -> (Option<String>, Duration) {
    let started = Instant::now();
    let headers = vec![
        ("Authorization".to_string(), format!("Bearer {token}")),
        ("Content-Type".to_string(), "application/json".to_string()),
    ];
    let body = json!({ "agent": agent }).to_string();
    let answer = send_to(addr, "POST", "/credential/exchange", headers, body, None)
        .recv_timeout(ANSWER)
        .expect("the exchange answers");
    let took = started.elapsed();
    if answer.status != 200 {
        return (None, took);
    }
    let issued: Value = serde_json::from_str(&answer.body).unwrap();
    (issued["token"].as_str().map(str::to_string), took)
}

/// P1-01a-3. `POST /credential/exchange` runs on the runtime thread and, before it reads
/// the body, lists and parses every file under `credentials/` (`credential::prune`),
/// then writes and syncs a new one. Each exchanged credential may exchange again, ten
/// times a minute, so one credential that may delegate to three agents makes 1,110 files
/// in a couple of minutes; from then on every exchange, even a refused one, holds the
/// one runtime thread for the time it takes to read them all. A burst of refused
/// exchanges from the new credentials stalls every other session.
#[test]
#[ignore = "audit P1 evidence, cannot run: the per-line exchange count stops its fan-out after 10 exchanges, so the burst it times sends no request and the test would check nothing; fixed by mcp: exchanges are counted per issued credential and do no file work on the runtime thread; tests/mcp_http.rs a_slow_credential_file_holds_up_no_other_session checks that the token check is off the runtime thread"]
fn http_credential_exchanges_do_not_stall_other_sessions() {
    const BURST: usize = 100;
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), AGENTS);
    let root = t.root.dir().to_path_buf();
    let (alice, bob) = (issue(&root, "person:alice"), issue(&root, "person:bob"));
    let server = Http::start(&root);
    let b = Session::open(&server.addr, &bob);
    let quiet = ping_time(&b, 90).expect("a ping answers");
    // Ten children per credential, three levels deep: 10 + 100 + 1,000 credentials.
    let mut level = vec![alice];
    for agent in ["a1", "a2", "a3"] {
        let mut next = Vec::new();
        for parent in &level {
            for _ in 0..10 {
                if let (Some(token), _) = exchange(&server.addr, parent, agent) {
                    next.push(token);
                }
            }
        }
        level = next;
    }
    let files = std::fs::read_dir(root.join("credentials")).unwrap().count();
    // A burst of exchanges the server refuses (`a1` is in the chain already).
    let headers = |token: &str| {
        vec![
            ("Authorization".to_string(), format!("Bearer {token}")),
            ("Content-Type".to_string(), "application/json".to_string()),
        ]
    };
    let burst: Vec<Receiver<Answer>> = level
        .iter()
        .take(BURST)
        .map(|token| {
            let body = json!({"agent": "a1"}).to_string();
            send_to(
                &server.addr,
                "POST",
                "/credential/exchange",
                headers(token),
                body,
                None,
            )
        })
        .collect();
    std::thread::sleep(Duration::from_millis(100));
    let during = ping_time(&b, 91).expect("a ping answers");
    let started = Instant::now();
    let refused = burst
        .iter()
        .filter(|rx| rx.recv_timeout(ANSWER).is_ok_and(|a| a.status == 400))
        .count();
    eprintln!(
        "{files} credential files; ping of session b {quiet:?} when quiet, {during:?} during \
         a burst of {BURST} refused exchanges ({refused} answered 400; the rest of the burst \
         took {:?} more)",
        started.elapsed()
    );
    assert!(
        during < Duration::from_secs(2),
        "a ping of another session waited {during:?} behind {BURST} refused exchanges \
         ({files} credential files)"
    );
}
