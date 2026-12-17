//! Audit P1, check 1.3 run A (cancellation): what happens to a `note_append` when the
//! future that serves it is dropped part way, on commit `b0ae803`.
//!
//! The server runs every tool call inside `tokio::task::spawn_blocking`
//! (`src/mcp/server.rs`, `call_tool`), so dropping the async side of a call cannot stop
//! the write itself. These tests drive the built binary through the surfaces a client
//! reaches: a hosted HTTP session whose client hangs up mid-call, a stdio session whose
//! client sends `notifications/cancelled`, and a stdio session whose standard input
//! closes mid-call. In each, the test holds the root's write lock (`<root>/.lock`) so
//! the call is stuck at a known point, then lets it go.
//!
//! A test ignored as "audit P1 finding" asserts the correct behaviour and fails now: it
//! is the reproducer of the finding named in its reason. A test ignored as "audit P1
//! evidence, slow" passes now and takes more than about two seconds. The tests that are
//! not ignored, and the slow ones, are evidence for behaviour that is correct now and
//! must stay so.
//!
//! Run:
//!   cargo test --locked --test audit_p1_03a
//!   cargo test --locked --test audit_p1_03a -- --ignored
//!   cargo test --locked --test audit_p1_03a -- --ignored a_hosted a_cancelled

use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{Shutdown, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, ExitStatus, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::store::testkit::TestRoot;
use serde_json::{Value, json};

/// How long a single answer may take. Generous: the suite runs many processes at once.
const ANSWER: Duration = Duration::from_secs(60);

/// How long a stuck call is left stuck before the client goes away: long enough for the
/// server to have read the request and to be waiting on the lock, on a loaded machine.
const SETTLE: Duration = Duration::from_millis(1500);

const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[hosted]
commit_seconds = 1
"#;

fn root() -> (tempfile::TempDir, PathBuf) {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    let dir = t.root.dir().to_path_buf();
    (tmp, dir)
}

fn exograph(args: &[&str]) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .output()
        .expect("run exograph")
}

/// The root's write lock, held by the test as a writer of the root would hold it.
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

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "the test"})
}

fn append_args(note: &str, text: &str) -> Value {
    json!({"note": note, "title": "Cancelled", "observations": [observation(text)]})
}

/// Every line of every write-log file of `vault`.
fn log_lines(vault: &Path) -> Vec<Value> {
    let mut lines = Vec::new();
    let mut dirs = vec![vault.join(".exograph/writes")];
    while let Some(dir) = dirs.pop() {
        let Ok(listing) = std::fs::read_dir(&dir) else {
            continue;
        };
        for entry in listing {
            let path = entry.unwrap().path();
            if path.is_dir() {
                dirs.push(path);
            } else {
                for line in std::fs::read_to_string(&path).unwrap().lines() {
                    lines.push(serde_json::from_str(line).unwrap());
                }
            }
        }
    }
    lines
}

/// Waits until `note` holds `text`; false when it does not within [`ANSWER`].
fn note_lands(note: &Path, text: &str) -> bool {
    let deadline = Instant::now() + ANSWER;
    while Instant::now() < deadline {
        if std::fs::read_to_string(note).is_ok_and(|body| body.contains(text)) {
            return true;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    false
}

/// Names left in the directory of `note` that are not the note itself.
fn leftovers_beside(note: &Path) -> Vec<String> {
    let name = note.file_name().unwrap().to_string_lossy().into_owned();
    let Ok(listing) = std::fs::read_dir(note.parent().unwrap()) else {
        return Vec::new();
    };
    let mut names: Vec<String> = listing
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .filter(|n| *n != name && n != ".exograph" && n != ".git")
        .collect();
    names.sort();
    names
}

// ---------------------------------------------------------------------------
// Hosted HTTP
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
        HttpServer {
            child,
            addr,
            _stderr: rx,
        }
    }

    /// The bytes of one POST to `/mcp`.
    fn post_bytes(&self, token: &str, session: Option<&str>, body: &str) -> String {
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
        head.push_str(body);
        head
    }

    /// One POST to `/mcp`, read until the JSON-RPC message with `id` (if any) arrives or
    /// the server closes: the status line, the session header and the body so far.
    fn post(
        &self,
        token: &str,
        session: Option<&str>,
        body: &Value,
        id: Option<u64>,
    ) -> (u16, Option<String>, String) {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        stream
            .write_all(
                self.post_bytes(token, session, &body.to_string())
                    .as_bytes(),
            )
            .unwrap();
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let status: u16 = line.split(' ').nth(1).unwrap().parse().unwrap();
        let mut opened = None;
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            if let Some((name, value)) = l.split_once(':')
                && name.eq_ignore_ascii_case("mcp-session-id")
            {
                opened = Some(value.trim().to_string());
            }
        }
        let mut text = String::new();
        loop {
            line.clear();
            match reader.read_line(&mut line) {
                Ok(0) | Err(_) => break,
                Ok(_) => text.push_str(&line),
            }
            if id.is_some_and(|id| message_with_id(&text, id).is_some()) {
                break;
            }
        }
        (status, opened, text)
    }

    /// `initialize` and `notifications/initialized`: the session id.
    fn session(&self, token: &str) -> String {
        let init = json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "audit-p1-03a", "version": "0.1"}}});
        let (status, session, body) = self.post(token, None, &init, Some(1));
        assert_eq!(status, 200, "{body}");
        let session = session.expect("a session is opened");
        let note = json!({"jsonrpc": "2.0", "method": "notifications/initialized"});
        let (status, _, body) = self.post(token, Some(&session), &note, None);
        assert_eq!(status, 202, "{body}");
        session
    }
}

impl Drop for HttpServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// The JSON-RPC message with `id` in an event stream's `data:` lines or a JSON body.
fn message_with_id(body: &str, id: u64) -> Option<Value> {
    body.lines()
        .map(|l| l.strip_prefix("data:").unwrap_or(l))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id))
}

fn issue_alice(root: &Path) -> String {
    let out = exograph(&[
        "credential",
        "issue",
        "--root",
        root.to_str().unwrap(),
        "--as",
        "person:alice",
    ]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    issued["token"].as_str().unwrap().to_string()
}

fn git_log(vault: &Path) -> String {
    let out = Command::new("git")
        .arg("-C")
        .arg(vault)
        .args(["log", "--all", "--format=%B"])
        .output()
        .unwrap();
    String::from_utf8_lossy(&out.stdout).into_owned()
}

/// A hosted client sends `note_append` and hangs up while the call waits for the root's
/// write lock. The write still lands whole, its log line is there once, its vault is
/// committed with its write id, nothing is left beside the note, and the server goes on
/// answering.
#[test]
#[ignore = "audit P1 evidence, slow: a hosted client hangs up mid note_append (about 4 s)"]
fn a_hosted_write_whose_client_hangs_up_mid_call_lands_and_is_committed() {
    let (_tmp, root) = root();
    let token = issue_alice(&root);
    let server = HttpServer::start(&root);
    let session = server.session(&token);

    let lock = hold_write_lock(&root);
    let call = json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": "note_append", "arguments": append_args("hung-up.md", "Sent then hung up")}});
    let mut stream = TcpStream::connect(&server.addr).unwrap();
    stream
        .write_all(
            server
                .post_bytes(&token, Some(&session), &call.to_string())
                .as_bytes(),
        )
        .unwrap();
    std::thread::sleep(SETTLE);
    // The client goes away with the call in flight.
    stream.shutdown(Shutdown::Both).unwrap();
    drop(stream);
    std::thread::sleep(SETTLE);
    drop(lock);

    let vault = root.join("vaults/person/alice");
    let note = vault.join("hung-up.md");
    assert!(
        note_lands(&note, "Sent then hung up"),
        "the write of a client that hung up never landed"
    );
    let lines = log_lines(&vault);
    assert_eq!(lines.len(), 1, "{lines:?}");
    let id = lines[0]["id"].as_str().unwrap().to_string();
    let deadline = Instant::now() + ANSWER;
    while !git_log(&vault).contains(&id) && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(100));
    }
    assert!(
        git_log(&vault).contains(&format!("Exograph-Write: {id}")),
        "the write was not committed: {}",
        git_log(&vault)
    );
    assert_eq!(leftovers_beside(&note), Vec::<String>::new());

    // The server and the session still answer.
    let status = json!({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "status", "arguments": {}}});
    let (code, _, body) = server.post(&token, Some(&session), &status, Some(3));
    assert_eq!(code, 200, "{body}");
    let answer = message_with_id(&body, 3).expect("status answers");
    assert_eq!(answer["result"]["isError"], false, "{answer}");
}

// ---------------------------------------------------------------------------
// stdio
// ---------------------------------------------------------------------------

struct StdioServer {
    child: Child,
    stdin: Option<ChildStdin>,
    stdout: Receiver<String>,
}

impl StdioServer {
    fn start(root: &Path) -> StdioServer {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .arg("serve")
            .arg("--root")
            .arg(root)
            .args(["--as", "person:alice"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take();
        let (tx, stdout) = channel();
        let out = child.stdout.take().unwrap();
        std::thread::spawn(move || {
            for line in BufReader::new(out).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let mut err = child.stderr.take().unwrap();
        std::thread::spawn(move || {
            let mut sink = Vec::new();
            let _ = err.read_to_end(&mut sink);
        });
        let mut server = StdioServer {
            child,
            stdin,
            stdout,
        };
        server.send(
            &json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "audit-p1-03a", "version": "0.1"}}}),
        );
        let answer = server.frame_with_id(1, ANSWER).expect("initialize answers");
        assert!(answer.get("result").is_some(), "{answer}");
        server.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
        server
    }

    fn send(&mut self, message: &Value) {
        let stdin = self.stdin.as_mut().expect("stdin is open");
        writeln!(stdin, "{message}").unwrap();
        stdin.flush().unwrap();
    }

    fn close_stdin(&mut self) {
        drop(self.stdin.take());
    }

    /// The frame with `id`, if one comes within `within`; other frames are skipped.
    fn frame_with_id(&mut self, id: u64, within: Duration) -> Option<Value> {
        let deadline = Instant::now() + within;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            let line = self.stdout.recv_timeout(left).ok()?;
            let frame: Value = serde_json::from_str(&line).unwrap();
            if frame["id"] == json!(id) {
                return Some(frame);
            }
        }
    }

    /// The exit status, if the process ends within `within`.
    fn exits_within(&mut self, within: Duration) -> Option<ExitStatus> {
        let deadline = Instant::now() + within;
        while Instant::now() < deadline {
            if let Some(status) = self.child.try_wait().unwrap() {
                return Some(status);
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        None
    }
}

impl Drop for StdioServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn call_frame(id: u64, tool: &str, arguments: Value) -> Value {
    json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
           "params": {"name": tool, "arguments": arguments}})
}

/// A stdio client cancels a `note_append` (`notifications/cancelled`) while it waits for
/// the root's write lock. The cancellation does not cut the write in two: it lands whole
/// once the lock is free, with one log line, and the session goes on answering.
#[test]
#[ignore = "audit P1 evidence, slow: a stdio client cancels a note_append mid-call (about 3 s)"]
fn a_cancelled_stdio_write_lands_whole_and_the_session_goes_on() {
    let (_tmp, root) = root();
    let mut server = StdioServer::start(&root);
    let lock = hold_write_lock(&root);
    server.send(&call_frame(
        2,
        "note_append",
        append_args("cancelled.md", "Sent then cancelled"),
    ));
    std::thread::sleep(SETTLE);
    server.send(
        &json!({"jsonrpc": "2.0", "method": "notifications/cancelled",
                        "params": {"requestId": 2, "reason": "the test"}}),
    );
    std::thread::sleep(SETTLE);
    drop(lock);

    let vault = root.join("vaults/person/alice");
    let note = vault.join("cancelled.md");
    assert!(note_lands(&note, "Sent then cancelled"));
    assert_eq!(log_lines(&vault).len(), 1);
    assert_eq!(leftovers_beside(&note), Vec::<String>::new());

    server.send(&call_frame(3, "status", json!({})));
    let status = server.frame_with_id(3, ANSWER).expect("status answers");
    assert_eq!(status["result"]["isError"], false, "{status}");
    server.close_stdin();
    assert!(server.exits_within(ANSWER).is_some_and(|s| s.success()));
}

/// A stdio client sends `note_append` and closes standard input while the call waits a
/// little (under rmcp's five-second drain) for the root's write lock. The call is
/// answered before the process exits, and the note lands.
#[test]
fn a_stdio_write_in_flight_at_end_of_input_is_answered_before_exit() {
    let (_tmp, root) = root();
    let mut server = StdioServer::start(&root);
    let lock = hold_write_lock(&root);
    server.send(&call_frame(
        2,
        "note_append",
        append_args("eof.md", "Sent then input closed"),
    ));
    std::thread::sleep(Duration::from_millis(300));
    server.close_stdin();
    std::thread::sleep(Duration::from_millis(1200));
    drop(lock);

    let answer = server
        .frame_with_id(2, ANSWER)
        .expect("the write is answered");
    assert_eq!(answer["result"]["isError"], false, "{answer}");
    let note = root.join("vaults/person/alice/eof.md");
    assert!(note_lands(&note, "Sent then input closed"));
    assert!(server.exits_within(ANSWER).is_some_and(|s| s.success()));
}

/// P1-03a-1. A stdio client sends `note_append` and closes standard input while the call
/// waits for the root's write lock longer than rmcp's five-second drain. The process
/// exits with the write still running on its blocking thread: the client gets no
/// answer and the write never happens, though the lock is freed well within the
/// write's own 30-second wait. Correct: the process waits for a write that is under
/// way, then answers it.
#[test]
#[ignore = "audit P1 finding P1-03a-1, partly fixed: the write is now finished before exit (tests/mcp_stdio.rs), but rmcp writes no answer later than 5 s after end of input, and the transport workaround (option C) was not taken"]
fn a_stdio_write_in_flight_at_end_of_input_is_not_abandoned_by_exit() {
    let (_tmp, root) = root();
    let mut server = StdioServer::start(&root);
    let lock = hold_write_lock(&root);
    let sent = Instant::now();
    server.send(&call_frame(
        2,
        "note_append",
        append_args("abandoned.md", "Sent then input closed"),
    ));
    std::thread::sleep(Duration::from_millis(300));
    server.close_stdin();
    // Another writer of the root holds the lock for 12 seconds in all.
    let exited_early = server.exits_within(Duration::from_secs(12));
    drop(lock);
    let held = sent.elapsed();

    let answer = server.frame_with_id(2, ANSWER);
    let exit = server.exits_within(ANSWER);
    let note = root.join("vaults/person/alice/abandoned.md");
    let landed = std::fs::read_to_string(&note).is_ok_and(|b| b.contains("Sent then input closed"));
    assert!(
        answer.is_some() && landed,
        "lock held {held:?}; process exited while the lock was held: {exited_early:?}; \
         exit after: {exit:?}; answer: {answer:?}; note landed: {landed}"
    );
}
