//! Audit tier P1, check 1.2 run A (tag 02a): guards held across `.await`, nested lock
//! order, and the poison policy, on commit b0ae803.
//!
//! Every test drives the built binary from outside: `exograph serve` over stdio, or
//! `exograph serve --http` on 127.0.0.1 with a port the system picks. To make one tool
//! call last a known time, the test itself holds `<root>/.lock`, the cross-process lock
//! every `note_append` takes (`src/vault/append.rs`, `WriteLock`), the way a second
//! exograph process writing to the same root holds it.
//!
//! An ignored test whose reason starts "audit P1 finding" asserts the correct behaviour
//! and fails on b0ae803: it is the reproducer of that finding. The other tests pass;
//! they are evidence for what the code does right.
//!
//! Run the passing evidence:  cargo test --locked --test audit_p1_02a
//! Run the findings:          cargo test --locked --test audit_p1_02a -- --ignored

use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::store::testkit::{AGENT, PRINCIPAL, TestRoot};
use serde_json::{Value, json};

/// The longest any one answer may take before the test gives up on it.
const ANSWER: Duration = Duration::from_secs(60);
/// How long the test holds `<root>/.lock` in a reproducer. Well under the 30 seconds a
/// write waits for it (`LOCK_WAIT`), so the held write succeeds in the end.
const HOLD: Duration = Duration::from_secs(8);
/// What "answered at once" means here. Generous, for a loaded machine: an answer that
/// does not wait for the held lock comes in milliseconds.
const PROMPT: Duration = Duration::from_secs(3);
/// The pause that lets a request reach the server before the next one is sent.
const SETTLE: Duration = Duration::from_millis(700);

/// Team-less organisation: alice with her assistant, and bob.
const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]

[people.bob]

[agents.alice-assistant]
owner = "person:alice"
"#;

fn bin() -> &'static str {
    env!("CARGO_BIN_EXE_exograph")
}

/// Takes `<root>/.lock` exclusively, as a second writer process would. Waits for it.
fn hold_write_lock(root: &Path) -> File {
    let file = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(root.join(".lock"))
        .expect("open <root>/.lock");
    file.lock().expect("lock <root>/.lock");
    file
}

fn note_append_args(note: &str) -> Value {
    json!({
        "note": note,
        "title": format!("Note {note}"),
        "observations": [{"category": "fact", "text": "written while the lock was held",
                          "provenance": "stated", "unsourced": "the audit test"}]
    })
}

// ---------------------------------------------------------------------------
// stdio
// ---------------------------------------------------------------------------

/// One `exograph serve` process over stdio. Every line it writes is kept with the
/// moment it arrived.
struct Stdio1 {
    child: Child,
    stdin: ChildStdin,
    frames: Receiver<(Instant, Value)>,
    seen: Vec<(Instant, Value)>,
}

impl Stdio1 {
    fn start(root: &Path) -> Stdio1 {
        let mut child = Command::new(bin())
            .arg("serve")
            .arg("--root")
            .arg(root)
            .args(["--as", &format!("agent:{AGENT}")])
            .args(["--for", &format!("person:{PRINCIPAL}")])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take().unwrap();
        let out = child.stdout.take().unwrap();
        let (tx, frames) = channel();
        std::thread::spawn(move || {
            for line in BufReader::new(out).lines() {
                let Ok(line) = line else { break };
                let Ok(frame) = serde_json::from_str::<Value>(&line) else {
                    continue;
                };
                if tx.send((Instant::now(), frame)).is_err() {
                    break;
                }
            }
        });
        let mut server = Stdio1 {
            child,
            stdin,
            frames,
            seen: Vec::new(),
        };
        server.send(
            &json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "audit-p1-02a", "version": "1"}
            }}),
        );
        server.wait_for(1);
        server.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
        server
    }

    fn send(&mut self, message: &Value) {
        writeln!(self.stdin, "{message}").unwrap();
        self.stdin.flush().unwrap();
    }

    fn request(&mut self, id: u64, method: &str, params: Value) {
        self.send(&json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
    }

    /// The frame answering `id`, and when it arrived.
    fn wait_for(&mut self, id: u64) -> (Instant, Value) {
        if let Some(found) = self.seen.iter().find(|(_, f)| f["id"] == json!(id)) {
            return found.clone();
        }
        let deadline = Instant::now() + ANSWER;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            let (at, frame) = self
                .frames
                .recv_timeout(left)
                .unwrap_or_else(|_| panic!("no answer to request {id}"));
            self.seen.push((at, frame.clone()));
            if frame["id"] == json!(id) {
                return (at, frame);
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

fn stdio_root(tmp: &Path) -> PathBuf {
    let t = TestRoot::new(tmp.join("root"), &[]);
    t.root.dir().to_path_buf()
}

fn is_tool_success(frame: &Value) -> bool {
    frame["result"]["isError"] == json!(false)
}

/// Evidence: while one tool call waits (here a `note_append` blocked on `<root>/.lock`),
/// a `ping` is answered at once. No lock guard is held across an `.await` in the
/// request path, and the blocking call runs off the async thread.
#[test]
fn stdio_a_ping_is_answered_while_a_call_waits_for_the_write_lock() {
    let tmp = tempfile::tempdir().unwrap();
    let root = stdio_root(tmp.path());
    let mut server = Stdio1::start(&root);
    let lock = hold_write_lock(&root);
    server.request(
        2,
        "tools/call",
        json!({"name": "note_append",
        "arguments": note_append_args("held.md")}),
    );
    std::thread::sleep(SETTLE);
    let sent = Instant::now();
    server.request(3, "ping", json!({}));
    let (at, ping) = server.wait_for(3);
    let waited = at.duration_since(sent);
    drop(lock);
    assert!(ping.get("result").is_some(), "{ping}");
    let (_, write) = server.wait_for(2);
    assert!(is_tool_success(&write), "{write}");
    assert!(
        waited < PROMPT,
        "the ping waited {waited:?} for a call holding the write lock"
    );
}

/// P1-02a-1 over stdio. A second `tools/call` sent while the first still runs blocks
/// the server's only async thread: `Handler::call_tool` calls `note_client`, which takes
/// the session mutex with a blocking `lock()` on the runtime thread
/// (`src/mcp/server.rs:158`, reached from `:194`; the runtime is `new_current_thread`,
/// `src/mcp/server.rs:850`). Until the first call ends, the server reads nothing more:
/// a `ping` sent after it is answered only when the write lock is released.
/// `docs/ASSUMPTIONS.md` (lines 1436 and 2949) says `ping` is answered at once.
#[test]
fn stdio_a_ping_is_answered_while_a_second_call_waits_for_the_session() {
    let tmp = tempfile::tempdir().unwrap();
    let root = stdio_root(tmp.path());
    let mut server = Stdio1::start(&root);
    let lock = hold_write_lock(&root);
    let release = std::thread::spawn(move || {
        std::thread::sleep(HOLD);
        drop(lock);
    });
    server.request(
        2,
        "tools/call",
        json!({"name": "note_append",
        "arguments": note_append_args("held.md")}),
    );
    std::thread::sleep(SETTLE);
    server.request(3, "tools/call", json!({"name": "status", "arguments": {}}));
    std::thread::sleep(SETTLE);
    let sent = Instant::now();
    server.request(4, "ping", json!({}));
    let (at, ping) = server.wait_for(4);
    let waited = at.duration_since(sent);
    release.join().unwrap();
    let (_, write) = server.wait_for(2);
    let (_, status) = server.wait_for(3);
    assert!(ping.get("result").is_some(), "{ping}");
    assert!(is_tool_success(&write), "{write}");
    assert!(is_tool_success(&status), "{status}");
    assert!(
        waited < PROMPT,
        "the ping waited {waited:?}: the async thread was blocked on the session lock \
         until the first call let go of it (write lock held for {HOLD:?})"
    );
}

/// P1-02a-1, second site. A call that fails takes the session mutex once more on the
/// async thread, after its blocking part has ended, to strip the root from the error
/// (`Handler::call_tool`, `src/mcp/server.rs:225`). When the next call of the session
/// has taken the mutex in the meantime and waits (here a `note_append` on
/// `<root>/.lock`), the async thread waits for that whole call, and a `ping` waits with
/// it. Whether the next call takes the mutex first is a race, so the sequence is tried
/// up to `TRIES` times; one long wait is the defect. A wait can only be this long here
/// because of line 225: the failing call holds the mutex for milliseconds, so the
/// blocking `lock()` of line 194 is over at once.
#[test]
#[ignore = "audit P1 evidence, slow: fixed by mcp: a call waits for its session and for a thread without holding the runtime thread"]
fn stdio_a_ping_is_answered_after_a_failed_call_while_the_next_call_waits() {
    const TRIES: u64 = 4;
    let tmp = tempfile::tempdir().unwrap();
    let root = stdio_root(tmp.path());
    let mut server = Stdio1::start(&root);
    let mut waits = Vec::new();
    for attempt in 0..TRIES {
        let id = 10 + attempt * 10;
        let lock = hold_write_lock(&root);
        let release = std::thread::spawn(move || {
            std::thread::sleep(HOLD);
            drop(lock);
        });
        // A call that fails at once (no target), then a write that waits for the lock.
        server.request(id, "tools/call", json!({"name": "read", "arguments": {}}));
        server.request(
            id + 1,
            "tools/call",
            json!({"name": "note_append",
            "arguments": note_append_args(&format!("held-{attempt}.md"))}),
        );
        std::thread::sleep(SETTLE);
        let sent = Instant::now();
        server.request(id + 2, "ping", json!({}));
        let (at, ping) = server.wait_for(id + 2);
        let waited = at.duration_since(sent);
        release.join().unwrap();
        let (_, failed) = server.wait_for(id);
        let (_, write) = server.wait_for(id + 1);
        assert!(ping.get("result").is_some(), "{ping}");
        assert_eq!(failed["result"]["isError"], json!(true), "{failed}");
        assert!(is_tool_success(&write), "{write}");
        waits.push(waited);
        if waited >= PROMPT {
            break;
        }
    }
    assert!(
        waits.iter().all(|w| *w < PROMPT),
        "a ping waited for a call that holds the session lock (write lock held for \
         {HOLD:?}); the waits of each try: {waits:?}"
    );
}

// ---------------------------------------------------------------------------
// HTTP
// ---------------------------------------------------------------------------

fn issue(root: &Path, args: &[&str]) -> String {
    let out = Command::new(bin())
        .args(["credential", "issue", "--root"])
        .arg(root)
        .args(args)
        .output()
        .expect("run exograph credential issue");
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    issued["token"].as_str().unwrap().to_string()
}

/// One `exograph serve --http 127.0.0.1:0` process.
struct Http {
    child: Child,
    addr: String,
    _stderr: std::sync::Mutex<Receiver<String>>,
}

impl Http {
    fn start(root: &Path) -> Http {
        let mut child = Command::new(bin())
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
        Http {
            child,
            addr,
            _stderr: std::sync::Mutex::new(rx),
        }
    }

    /// One POST to `/mcp`; the status, the session header, and the JSON-RPC message
    /// that answers `id` (read from the event stream or the JSON body).
    fn post(
        &self,
        token: &str,
        session: Option<&str>,
        body: &Value,
        id: Option<u64>,
    ) -> (u16, Option<String>, Option<Value>) {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let body = body.to_string();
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
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let status: u16 = line.split(' ').nth(1).unwrap().parse().unwrap();
        let mut chunked = false;
        let mut length = None;
        let mut opened = None;
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            let (name, value) = l.split_once(':').unwrap();
            let (name, value) = (name.to_ascii_lowercase(), value.trim().to_string());
            match name.as_str() {
                "transfer-encoding" => chunked = value.eq_ignore_ascii_case("chunked"),
                "content-length" => length = value.parse::<usize>().ok(),
                "mcp-session-id" => opened = Some(value),
                _ => {}
            }
        }
        let find = |text: &str| -> Option<Value> {
            let id = id?;
            if let Ok(v) = serde_json::from_str::<Value>(text)
                && v["id"] == json!(id)
            {
                return Some(v);
            }
            text.lines()
                .filter_map(|l| l.strip_prefix("data:"))
                .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
                .find(|m| m["id"] == json!(id))
        };
        let mut text = String::new();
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
                text.push_str(std::str::from_utf8(&chunk[..size]).unwrap());
                if find(&text).is_some() {
                    break;
                }
            }
        } else if let Some(length) = length {
            let mut bytes = vec![0u8; length];
            reader.read_exact(&mut bytes).unwrap();
            text = String::from_utf8(bytes).unwrap();
        } else {
            reader.read_to_string(&mut text).unwrap();
        }
        (status, opened, find(&text))
    }
}

impl Drop for Http {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// One MCP session over HTTP. `call` takes `&self`, so one session may be used from
/// several threads at once, as a client with overlapping calls does.
struct Session<'a> {
    server: &'a Http,
    token: String,
    id: String,
    next: AtomicU64,
}

impl<'a> Session<'a> {
    fn open(server: &'a Http, token: &str) -> Session<'a> {
        let (status, opened, _) = server.post(
            token,
            None,
            &json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "audit-p1-02a", "version": "1"}
            }}),
            Some(1),
        );
        assert_eq!(status, 200);
        let id = opened.expect("a session id");
        let (status, _, _) = server.post(
            token,
            Some(&id),
            &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            None,
        );
        assert_eq!(status, 202);
        Session {
            server,
            token: token.to_string(),
            id,
            next: AtomicU64::new(2),
        }
    }

    /// `tools/call`: the `result`, or what came back instead.
    fn call(&self, tool: &str, arguments: Value) -> Result<Value, String> {
        let id = self.next.fetch_add(1, Ordering::SeqCst);
        let (status, _, message) = self.server.post(
            &self.token,
            Some(&self.id),
            &json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments}}),
            Some(id),
        );
        match message {
            Some(m) if status == 200 && m["result"]["isError"] == json!(false) => {
                Ok(m["result"].clone())
            }
            other => Err(format!("{status}: {other:?}")),
        }
    }
}

fn http_root(tmp: &Path) -> PathBuf {
    let t = TestRoot::with_config(tmp.join("root"), ORG);
    t.root.dir().to_path_buf()
}

/// Evidence: over HTTP, a session whose call waits (a `note_append` blocked on
/// `<root>/.lock`, holding its session and the hosted write lock) does not hold up a
/// read of another session. This is the design of `run_call`, seen from a client.
#[test]
fn http_a_busy_session_does_not_hold_up_another_session() {
    let tmp = tempfile::tempdir().unwrap();
    let root = http_root(tmp.path());
    let alice = issue(
        &root,
        &["--as", "agent:alice-assistant", "--for", "person:alice"],
    );
    let bob = issue(&root, &["--as", "person:bob"]);
    let server = Http::start(&root);
    let a = Session::open(&server, &alice);
    let b = Session::open(&server, &bob);
    let lock = hold_write_lock(&root);
    std::thread::scope(|s| {
        let write = s.spawn(|| a.call("note_append", note_append_args("held.md")));
        std::thread::sleep(SETTLE);
        let started = Instant::now();
        let other = b.call("status", json!({}));
        let waited = started.elapsed();
        drop(lock);
        assert!(other.is_ok(), "{other:?}");
        let written = write.join().unwrap();
        assert!(written.is_ok(), "{written:?}");
        assert!(
            waited < PROMPT,
            "session b waited {waited:?} for session a's write"
        );
    });
}

/// P1-02a-1 over HTTP. Session a has a `note_append` waiting for `<root>/.lock` and
/// sends a second call, `status`, which must wait for the first: that is by design. But
/// the second call's handler takes session a's mutex with a blocking `lock()` on the
/// HTTP server's only async thread (`note_client`, `src/mcp/server.rs:158`, from
/// `:194`; the runtime is `new_current_thread`, `src/mcp/http.rs:788`). The whole
/// server stops: session b, another credential, gets no answer until session a's first
/// call ends. `docs/CONTRACT.md` row 83 (sections 7.4, 7.7) says one slow call holds up
/// only its session.
#[test]
fn http_a_second_call_in_a_busy_session_does_not_hold_up_another_session() {
    let tmp = tempfile::tempdir().unwrap();
    let root = http_root(tmp.path());
    let alice = issue(
        &root,
        &["--as", "agent:alice-assistant", "--for", "person:alice"],
    );
    let bob = issue(&root, &["--as", "person:bob"]);
    let server = Http::start(&root);
    let a = Session::open(&server, &alice);
    let b = Session::open(&server, &bob);
    assert!(b.call("status", json!({})).is_ok());
    let lock = hold_write_lock(&root);
    std::thread::scope(|s| {
        s.spawn(move || {
            std::thread::sleep(HOLD);
            drop(lock);
        });
        let write = s.spawn(|| a.call("note_append", note_append_args("held.md")));
        std::thread::sleep(SETTLE);
        let second = s.spawn(|| a.call("status", json!({})));
        std::thread::sleep(SETTLE);
        let started = Instant::now();
        let other = b.call("status", json!({}));
        let waited = started.elapsed();
        let written = write.join().unwrap();
        let second = second.join().unwrap();
        assert!(other.is_ok(), "{other:?}");
        assert!(written.is_ok(), "{written:?}");
        assert!(second.is_ok(), "{second:?}");
        assert!(
            waited < PROMPT,
            "session b waited {waited:?}: the server's async thread was blocked on session \
             a's lock until a's first call ended (write lock held for {HOLD:?})"
        );
    });
}

/// Evidence that P1-02a-1 is the session lock and nothing else: a second request in
/// the busy session that takes no lock (`tools/list`) leaves the server answering
/// session b at once.
#[test]
fn http_a_second_request_that_takes_no_lock_does_not_hold_up_another_session() {
    let tmp = tempfile::tempdir().unwrap();
    let root = http_root(tmp.path());
    let alice = issue(
        &root,
        &["--as", "agent:alice-assistant", "--for", "person:alice"],
    );
    let bob = issue(&root, &["--as", "person:bob"]);
    let server = Http::start(&root);
    let a = Session::open(&server, &alice);
    let b = Session::open(&server, &bob);
    let lock = hold_write_lock(&root);
    std::thread::scope(|s| {
        let write = s.spawn(|| a.call("note_append", note_append_args("held.md")));
        std::thread::sleep(SETTLE);
        let (status, _, listed) = server.post(
            &a.token,
            Some(&a.id),
            &json!({"jsonrpc": "2.0", "id": 99, "method": "tools/list"}),
            Some(99),
        );
        assert_eq!(status, 200);
        assert!(listed.is_some_and(|l| l["result"]["tools"].is_array()));
        let started = Instant::now();
        let other = b.call("status", json!({}));
        let waited = started.elapsed();
        drop(lock);
        assert!(other.is_ok(), "{other:?}");
        let written = write.join().unwrap();
        assert!(written.is_ok(), "{written:?}");
        assert!(waited < PROMPT, "session b waited {waited:?}");
    });
}

/// Evidence on lock order: writes from several sessions at once, beside the hosted
/// commit thread, all land and none waits for ever. Each session's write takes the
/// hosted write lock, then its session, then `<root>/.lock`, in that order every time.
#[test]
fn http_writes_from_several_sessions_at_once_all_land() {
    let tmp = tempfile::tempdir().unwrap();
    let root = http_root(tmp.path());
    let alice = issue(
        &root,
        &["--as", "agent:alice-assistant", "--for", "person:alice"],
    );
    let server = Http::start(&root);
    let sessions: Vec<Session<'_>> = (0..4).map(|_| Session::open(&server, &alice)).collect();
    std::thread::scope(|s| {
        let handles: Vec<_> = sessions
            .iter()
            .enumerate()
            .map(|(i, session)| {
                s.spawn(move || {
                    (0..3)
                        .map(|j| {
                            session.call("note_append", note_append_args(&format!("s{i}-{j}.md")))
                        })
                        .collect::<Vec<_>>()
                })
            })
            .collect();
        for handle in handles {
            for result in handle.join().unwrap() {
                assert!(result.is_ok(), "{result:?}");
            }
        }
    });
    let vault = root.join("vaults/person/alice");
    for i in 0..4 {
        for j in 0..3 {
            let text = std::fs::read_to_string(vault.join(format!("s{i}-{j}.md"))).unwrap();
            assert!(text.contains("written while the lock was held"), "{text}");
        }
    }
}
