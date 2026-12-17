//! Audit P1, check 1.3, run B (tester): a `note_append` whose client goes away at some
//! point of the call. Written against commit b0ae803.
//!
//! Each test sends a write through a real surface (an `exograph serve` stdio session or
//! the hosted HTTP endpoint of the built binary, or `exograph::mcp::call_tool`) and
//! abandons it: half a frame and then end of input, a whole frame and then end of
//! input, an MCP `notifications/cancelled`, a socket closed after the headers, half the
//! body or the whole body, SIGTERM or SIGINT to the server. It then checks that the note
//! is unchanged or holds the line once and whole, that a retry with the old checksum
//! lands exactly when the abandoned write did not and is otherwise `stale_checksum`
//! naming the current checksum, that the write log has no entry the note does not
//! account for, that no lock blocks the next write, and that the index agrees after a
//! sync. Two findings: a retry after an abandoned write can lose its credit in the index
//! (P1-03b-1), and a `.git/index.lock` left by a hosted commit stopped with the server's
//! process group stops every later hosted commit of the vault (P1-03b-2).
//!
//! The ordinary tests are hostile cases the code handles correctly: evidence for the
//! check. A test marked `#[ignore = "audit P1 finding ..."]` asserts the correct
//! behaviour and fails on this commit: it is the reproducer of that finding. A test
//! marked `#[ignore = "audit P1 evidence, slow: ..."]` is evidence that takes longer.
//! The script reproducers are `docs/audits/reproducers/2026-12-p1/03b-1.sh` (P1-03b-1,
//! through stdio and signals) and `03b-2.sh` (P1-03b-2, through group signals to the
//! hosted server); `docs/audits/2026-12-p1-evidence/03b-cancel.sh` abandons hundreds of
//! writes over HTTP and stdio, the many-round evidence.
//!
//! Run the evidence:  cargo test --locked --test audit_p1_03b
//! Run the findings:  cargo test --locked --test audit_p1_03b -- --ignored

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{Shutdown, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{Receiver, RecvTimeoutError, channel};
use std::time::{Duration, Instant};

use exograph::access::{Caller, Chain};
use exograph::mcp::{Ctx, call_tool};
use exograph::store::Root;
use exograph::store::testkit::TestRoot;
use exograph::util::note_checksum;
use serde_json::{Value, json};

/// How long one answer or one exit may take. Generous: the suite runs many processes.
const PATIENCE: Duration = Duration::from_secs(60);

const CONFIG: &str = "schema = 2\norganisation = \"acme\"\n\n[people.alex]\n\n[agents.bot-a]\nowner = \"person:alex\"\n";

const NOTE: &str = "c/ledger.md";

/// A root with alex and alex's agent `bot-a`; hosted roots commit every second.
fn new_root(hosted: bool) -> (tempfile::TempDir, PathBuf) {
    let tmp = tempfile::tempdir().unwrap();
    let mut config = CONFIG.to_string();
    if hosted {
        config.push_str("\n[hosted]\ncommit_seconds = 1\n");
    }
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    let dir = t.root.dir().to_path_buf();
    (tmp, dir)
}

fn vault(root: &Path) -> PathBuf {
    root.join("vaults/person/alex")
}

fn note_bytes(root: &Path) -> Vec<u8> {
    std::fs::read(vault(root).join(NOTE)).unwrap_or_default()
}

fn current(root: &Path) -> String {
    note_checksum(&note_bytes(root))
}

/// How many lines of the note carry `token`.
fn count(root: &Path, token: &str) -> usize {
    String::from_utf8_lossy(&note_bytes(root))
        .lines()
        .filter(|l| l.contains(token))
        .count()
}

/// The `- [` lines of the note.
fn note_lines(root: &Path) -> usize {
    String::from_utf8_lossy(&note_bytes(root))
        .lines()
        .filter(|l| l.starts_with("- ["))
        .count()
}

fn args(token: &str, expected: Option<&str>, title: Option<&str>) -> Value {
    let mut a = json!({
        "note": NOTE,
        "observations": [{
            "category": "fact",
            "text": format!("probe {token} lands whole"),
            "provenance": "stated",
            "unsourced": "agent"
        }]
    });
    if let Some(e) = expected {
        a["expected_checksum"] = json!(e);
    }
    if let Some(t) = title {
        a["title"] = json!(t);
    }
    a
}

/// Every entry of the vault's write log, in no particular order.
fn log_entries(root: &Path) -> Vec<Value> {
    let mut entries = Vec::new();
    let Ok(months) = std::fs::read_dir(vault(root).join(".exograph/writes")) else {
        return entries;
    };
    for month in months {
        let month = month.unwrap().path();
        for file in std::fs::read_dir(&month).unwrap() {
            let text = std::fs::read_to_string(file.unwrap().path()).unwrap();
            for line in text.lines() {
                if let Ok(entry) = serde_json::from_str::<Value>(line)
                    && entry.get("id").is_some()
                {
                    entries.push(entry);
                }
            }
        }
    }
    entries
}

/// Files whose name ends in `.tmp` anywhere in the vault outside `.git`.
fn temp_files(dir: &Path) -> Vec<PathBuf> {
    let mut found = Vec::new();
    let Ok(entries) = std::fs::read_dir(dir) else {
        return found;
    };
    for entry in entries {
        let path = entry.unwrap().path();
        if path.file_name().is_some_and(|n| n == ".git") {
            continue;
        }
        if path.is_dir() {
            found.extend(temp_files(&path));
        } else if path.to_string_lossy().ends_with(".tmp") {
            found.push(path);
        }
    }
    found
}

fn exograph(args: &[&str]) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .output()
        .expect("run the exograph binary")
}

fn sync(root: &Path) {
    let out = exograph(&["sync", "--root", root.to_str().unwrap(), "--no-fetch"]);
    assert!(
        out.status.success(),
        "sync: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

fn signal(child: &Child, name: &str) {
    let status = Command::new("kill")
        .args([&format!("-{name}"), &child.id().to_string()])
        .status()
        .unwrap();
    assert!(status.success());
}

/// Waits for `child` to exit; false when it is still running after `PATIENCE`.
fn exits(child: &mut Child) -> bool {
    let deadline = Instant::now() + PATIENCE;
    while Instant::now() < deadline {
        if child.try_wait().unwrap().is_some() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    false
}

// ---------------------------------------------------------------------------
// stdio
// ---------------------------------------------------------------------------

/// One `exograph serve` process as agent `bot-a` for alex, and its MCP session.
struct Server {
    child: Child,
    stdin: Option<ChildStdin>,
    frames: Receiver<String>,
    next_id: u64,
}

impl Server {
    fn start(root: &Path) -> Server {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--as", "agent:bot-a", "--for", "person:alex"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .expect("start exograph serve");
        let stdout = child.stdout.take().unwrap();
        let (tx, frames) = channel();
        std::thread::spawn(move || {
            for line in BufReader::new(stdout).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let stdin = child.stdin.take();
        let mut server = Server {
            child,
            stdin,
            frames,
            next_id: 1,
        };
        server.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "audit-03b", "version": "1"}}),
        );
        server.send(&frame(
            &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        ));
        server
    }

    fn send(&mut self, bytes: &[u8]) {
        let stdin = self.stdin.as_mut().unwrap();
        stdin.write_all(bytes).unwrap();
        stdin.flush().unwrap();
    }

    fn close_stdin(&mut self) {
        self.stdin = None;
    }

    /// The bytes of a `tools/call` request, and its id.
    fn call_frame(&mut self, tool: &str, arguments: Value) -> (Vec<u8>, u64) {
        let id = self.next_id;
        self.next_id += 1;
        let message = json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                             "params": {"name": tool, "arguments": arguments}});
        (frame(&message), id)
    }

    fn wait_for(&mut self, id: u64) -> Value {
        let deadline = Instant::now() + PATIENCE;
        loop {
            let line = self
                .frames
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .expect("an answer");
            let message: Value = serde_json::from_str(&line).unwrap();
            if message["id"] == json!(id) {
                return message;
            }
        }
    }

    fn request(&mut self, method: &str, params: Value) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        self.send(&frame(
            &json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}),
        ));
        self.wait_for(id)
    }

    /// A tool's structured answer: the result, or `{"error": ...}`.
    fn call(&mut self, tool: &str, arguments: Value) -> Value {
        let (bytes, id) = self.call_frame(tool, arguments);
        self.send(&bytes);
        self.wait_for(id)["result"]["structuredContent"].clone()
    }

    /// Closes standard input and collects the frames the server still prints until
    /// it exits. The frames, and whether it exited.
    fn finish(mut self) -> (Vec<Value>, bool) {
        self.close_stdin();
        let mut frames = Vec::new();
        let deadline = Instant::now() + PATIENCE;
        loop {
            match self
                .frames
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
            {
                Ok(line) => frames.extend(serde_json::from_str::<Value>(&line).ok()),
                Err(RecvTimeoutError::Disconnected) => break,
                Err(RecvTimeoutError::Timeout) => return (frames, false),
            }
        }
        let exited = exits(&mut self.child);
        (frames, exited)
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn frame(message: &Value) -> Vec<u8> {
    let mut bytes = serde_json::to_vec(message).unwrap();
    bytes.push(b'\n');
    bytes
}

/// Creates the note in a session of its own.
fn seed(root: &Path) {
    let mut s = Server::start(root);
    let made = s.call("note_append", args("t00000a", None, Some("Ledger")));
    assert!(made.get("error").is_none(), "{made}");
    assert!(s.finish().1);
}

fn checksum_by_read(s: &mut Server) -> String {
    let seen = s.call("read", json!({"note": NOTE}));
    seen["loc"]["checksum"].as_str().unwrap().to_string()
}

/// The retry of an abandoned write, in a fresh session, with the checksum the abandoned
/// write expected. Asserts the contract: it lands when the abandoned write did not, it
/// is `stale_checksum` naming the note's checksum when it did, the token is in the note
/// once either way, and no lock held it up. Returns whether the abandoned write landed.
fn retry(root: &Path, token: &str, before: &str) -> bool {
    let landed = count(root, token) == 1;
    let started = Instant::now();
    let mut s = Server::start(root);
    let answer = s.call("note_append", args(token, Some(before), None));
    assert!(s.finish().1, "the retry's server did not exit");
    assert!(
        started.elapsed() < Duration::from_secs(25),
        "the retry took {:?}: a lock left behind?",
        started.elapsed()
    );
    if landed {
        assert_eq!(answer["error"]["code"], "stale_checksum", "{answer}");
        assert_eq!(
            answer["error"]["checksum"],
            json!(current(root)),
            "{answer}"
        );
    } else {
        assert!(answer.get("error").is_none(), "{answer}");
        assert_eq!(answer["checksum"], json!(current(root)), "{answer}");
    }
    assert_eq!(count(root, token), 1, "token {token} after the retry");
    landed
}

/// A whole `note_append` frame and then the end of input: the write is not cut short.
/// The server answers before it exits, and the note holds the line once.
#[test]
fn end_of_input_right_after_a_write_frame_lets_the_write_finish() {
    let (_tmp, root) = new_root(false);
    seed(&root);
    for round in 1..=4 {
        let token = format!("t{round:05}e");
        let mut s = Server::start(&root);
        let before = checksum_by_read(&mut s);
        let (bytes, id) = s.call_frame("note_append", args(&token, Some(&before), None));
        s.send(&bytes);
        let (frames, exited) = s.finish();
        assert!(exited, "the server did not exit after end of input");
        let answer = frames.iter().find(|f| f["id"] == json!(id));
        let answer = answer.map(|f| f["result"]["structuredContent"].clone());
        if let Some(answer) = &answer {
            // An answer that says written is true of the disk.
            assert!(answer.get("error").is_none(), "{answer}");
            assert_eq!(answer["checksum"], json!(current(&root)));
        }
        assert!(retry(&root, &token, &before) || answer.is_none());
    }
    // One line per write in the note; the log has an entry for each (a server that
    // exits under a write it has logged would add an abandoned one: P1-03a-1).
    assert_eq!(note_lines(&root), 5);
    assert!(log_entries(&root).len() >= 5);
}

/// Half a frame and then the end of input: nothing is written, nothing is logged, and
/// the next write is not held up by a lock.
#[test]
fn half_a_frame_and_then_end_of_input_writes_nothing() {
    let (_tmp, root) = new_root(false);
    seed(&root);
    let before = current(&root);
    let mut s = Server::start(&root);
    let (bytes, _) = s.call_frame("note_append", args("t00001h", Some(&before), None));
    s.send(&bytes[..bytes.len() / 2]);
    assert!(s.finish().1);
    assert_eq!(current(&root), before);
    assert_eq!(log_entries(&root).len(), 1);
    assert!(!retry(&root, "t00001h", &before));
    // A whole frame without its line end is not a request either.
    let before = current(&root);
    let mut s = Server::start(&root);
    let (bytes, _) = s.call_frame("note_append", args("t00002h", Some(&before), None));
    s.send(&bytes[..bytes.len() - 1]);
    assert!(s.finish().1);
    assert_eq!(current(&root), before);
    assert!(!retry(&root, "t00002h", &before));
}

/// `notifications/cancelled` for a write in flight, then the end of input: the write
/// either lands whole or not at all, and the retry with the old checksum completes it
/// exactly once.
#[test]
fn a_cancelled_write_lands_whole_or_not_at_all() {
    let (_tmp, root) = new_root(false);
    seed(&root);
    for round in 1..=3 {
        let token = format!("t{round:05}k");
        let mut s = Server::start(&root);
        let before = checksum_by_read(&mut s);
        let (bytes, id) = s.call_frame("note_append", args(&token, Some(&before), None));
        s.send(&bytes);
        s.send(&frame(
            &json!({"jsonrpc": "2.0", "method": "notifications/cancelled",
                               "params": {"requestId": id, "reason": "audit"}}),
        ));
        assert!(s.finish().1);
        assert!(count(&root, &token) <= 1);
        retry(&root, &token, &before);
    }
    assert_eq!(note_lines(&root), 4);
    assert!(log_entries(&root).len() >= 4);
}

/// SIGTERM and SIGINT at spread-out moments of a write over stdio. The server has no
/// handler for either, so this is a kill at that moment: the note is old or new, the
/// retry completes it exactly once, no lock is left, and after a final write and a sync
/// no temporary file is left and the index counts the file's lines.
#[test]
#[ignore = "audit P1 evidence, slow: 60 stdio writes ended by SIGTERM or SIGINT, each retried"]
fn a_signal_during_a_write_leaves_the_note_old_or_new() {
    let (_tmp, root) = new_root(false);
    seed(&root);
    let mut landed = 0;
    for round in 1..=60u64 {
        let token = format!("t{round:05}s");
        let mut s = Server::start(&root);
        let before = checksum_by_read(&mut s);
        let (bytes, _) = s.call_frame("note_append", args(&token, Some(&before), None));
        s.send(&bytes);
        std::thread::sleep(Duration::from_millis(round * 7 % 40));
        signal(&s.child, if round % 2 == 0 { "TERM" } else { "INT" });
        assert!(exits(&mut s.child));
        drop(s);
        landed += usize::from(retry(&root, &token, &before));
    }
    let mut s = Server::start(&root);
    let before = checksum_by_read(&mut s);
    let last = s.call("note_append", args("t99999z", Some(&before), None));
    assert!(last.get("error").is_none(), "{last}");
    assert!(s.finish().1);
    assert_eq!(temp_files(&vault(&root)), Vec::<PathBuf>::new());
    sync(&root);
    let mut s = Server::start(&root);
    let status = s.call("status", json!({}));
    assert_eq!(
        status["vault"]["lines"],
        json!(note_lines(&root)),
        "{status}"
    );
    eprintln!("{landed} of 60 signalled writes had landed");
}

// ---------------------------------------------------------------------------
// HTTP
// ---------------------------------------------------------------------------

/// One `exograph serve --http` process on a port the system picks.
struct Hosted {
    child: Child,
    addr: String,
    _stderr: Receiver<String>,
}

impl Hosted {
    fn start(root: &Path) -> Hosted {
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
        let deadline = Instant::now() + PATIENCE;
        let addr = loop {
            let line = rx
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .expect("the server says where it listens");
            if let Some(rest) = line.split(" over HTTP at http://").nth(1) {
                break rest.trim_end_matches("/mcp").to_string();
            }
        };
        Hosted {
            child,
            addr,
            _stderr: rx,
        }
    }
}

impl Drop for Hosted {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// An MCP session over HTTP with one credential.
struct Session {
    addr: String,
    token: String,
    session: Option<String>,
    next_id: u64,
}

impl Session {
    fn open(addr: &str, token: &str) -> Session {
        let mut s = Session {
            addr: addr.to_string(),
            token: token.to_string(),
            session: None,
            next_id: 1,
        };
        let (status, _) = s.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "audit-03b", "version": "1"}}),
        );
        assert_eq!(status, 200);
        let note = json!({"jsonrpc": "2.0", "method": "notifications/initialized"});
        s.post(&note.to_string(), None);
        s
    }

    fn head(&self, length: usize) -> String {
        let mut head = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {length}\r\n\
             Authorization: Bearer {}\r\nContent-Type: application/json\r\n\
             Accept: application/json, text/event-stream\r\n",
            self.addr, self.token
        );
        if let Some(session) = &self.session {
            head.push_str(&format!(
                "Mcp-Session-Id: {session}\r\nMCP-Protocol-Version: 2025-06-18\r\n"
            ));
        }
        head.push_str("\r\n");
        head
    }

    /// One POST; the status, and the JSON-RPC message with `id` when one is wanted.
    fn post(&mut self, body: &str, id: Option<u64>) -> (u16, Option<Value>) {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(PATIENCE)).unwrap();
        stream.write_all(self.head(body.len()).as_bytes()).unwrap();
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
            if name == "mcp-session-id" && self.session.is_none() {
                self.session = Some(value.to_string());
            }
            chunked |= name == "transfer-encoding" && value.eq_ignore_ascii_case("chunked");
            if name == "content-length" {
                length = value.parse::<usize>().ok();
            }
        }
        let Some(id) = id else {
            return (status, None);
        };
        let find = |body: &str| {
            body.lines()
                .map(|l| l.strip_prefix("data:").unwrap_or(l))
                .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
                .find(|m| m["id"] == json!(id))
        };
        let mut body = String::new();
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
                body.push_str(std::str::from_utf8(&chunk[..size]).unwrap());
                if let Some(found) = find(&body) {
                    return (status, Some(found));
                }
            }
        } else if let Some(length) = length {
            let mut bytes = vec![0u8; length];
            reader.read_exact(&mut bytes).unwrap();
            body = String::from_utf8(bytes).unwrap();
        } else {
            reader.read_to_string(&mut body).unwrap();
        }
        (status, find(&body))
    }

    fn request(&mut self, method: &str, params: Value) -> (u16, Option<Value>) {
        let id = self.next_id;
        self.next_id += 1;
        let body = json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params});
        self.post(&body.to_string(), Some(id))
    }

    fn call(&mut self, tool: &str, arguments: Value) -> Value {
        let (status, message) =
            self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        assert_eq!(status, 200);
        message.unwrap()["result"]["structuredContent"].clone()
    }
}

fn issue(root: &Path) -> String {
    let out = exograph(&[
        "credential",
        "issue",
        "--root",
        root.to_str().unwrap(),
        "--as",
        "agent:bot-a",
        "--for",
        "person:alex",
    ]);
    assert!(out.status.success());
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    issued["token"].as_str().unwrap().to_string()
}

/// A client of the hosted server that hangs up after the headers, after half the body,
/// right after the whole body, or that cancels the request: the write lands whole or
/// not at all, a retry with the old checksum completes it exactly once, the write log
/// has exactly one entry per landed write (no client can leave an abandoned entry),
/// and the hosted commit names every write and leaves nothing uncommitted.
#[test]
fn an_http_client_that_hangs_up_does_not_cut_a_write_short() {
    let (_tmp, root) = new_root(true);
    let server = Hosted::start(&root);
    let token = issue(&root);
    let mut control = Session::open(&server.addr, &token);
    let mut aborter = Session::open(&server.addr, &token);
    let made = control.call("note_append", args("t00000a", None, Some("Ledger")));
    assert!(made.get("error").is_none(), "{made}");
    let modes = ["headers", "half-body", "body", "cancel"];
    let mut landed = 0;
    for round in 1..=12 {
        let mode = modes[round % modes.len()];
        let token = format!("t{round:05}w");
        let before = control.call("read", json!({"note": NOTE}))["loc"]["checksum"]
            .as_str()
            .unwrap()
            .to_string();
        let id = aborter.next_id;
        aborter.next_id += 1;
        let body = json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                          "params": {"name": "note_append",
                                     "arguments": args(&token, Some(&before), None)}})
        .to_string();
        let head = aborter.head(body.len());
        let mut stream = TcpStream::connect(&server.addr).unwrap();
        match mode {
            "headers" => stream.write_all(head.as_bytes()).unwrap(),
            "half-body" => {
                stream.write_all(head.as_bytes()).unwrap();
                stream
                    .write_all(&body.as_bytes()[..body.len() / 2])
                    .unwrap();
            }
            "body" => {
                stream.write_all(head.as_bytes()).unwrap();
                stream.write_all(body.as_bytes()).unwrap();
            }
            _ => {
                stream.write_all(head.as_bytes()).unwrap();
                stream.write_all(body.as_bytes()).unwrap();
                let cancel = json!({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                    "params": {"requestId": id, "reason": "audit"}});
                aborter.post(&cancel.to_string(), None);
            }
        }
        let _ = stream.shutdown(Shutdown::Both);
        drop(stream);
        let answer = control.call("note_append", args(&token, Some(&before), None));
        let n = count(&root, &token);
        assert_eq!(n, 1, "{mode}: token {token} is in the note {n} times");
        match answer.get("error") {
            Some(error) => {
                assert_eq!(error["code"], "stale_checksum", "{mode}: {answer}");
                assert_eq!(error["checksum"], json!(current(&root)), "{mode}: {answer}");
                landed += 1;
            }
            None => assert_eq!(answer["checksum"], json!(current(&root)), "{mode}"),
        }
    }
    // Writes still queued from a hung-up client found the note changed and were refused.
    std::thread::sleep(Duration::from_millis(500));
    let entries = log_entries(&root);
    let writes = note_lines(&root);
    assert_eq!(writes, 13);
    assert_eq!(
        entries.len(),
        writes,
        "an entry per landed write, none abandoned"
    );
    let mut chain: Vec<(Option<String>, String)> = entries
        .iter()
        .map(|e| {
            (
                e["before"].as_str().map(str::to_string),
                e["after"].as_str().unwrap().to_string(),
            )
        })
        .collect();
    let mut state: Option<String> = None;
    while let Some(i) = chain.iter().position(|(b, _)| *b == state) {
        state = Some(chain.remove(i).1);
    }
    assert!(chain.is_empty(), "the log is one chain");
    assert_eq!(state.as_deref(), Some(current(&root).as_str()));
    // The hosted commit names every write, and leaves nothing behind.
    let ids: Vec<String> = entries
        .iter()
        .map(|e| e["id"].as_str().unwrap().to_string())
        .collect();
    let deadline = Instant::now() + PATIENCE;
    loop {
        let log = Command::new("git")
            .arg("-C")
            .arg(vault(&root))
            .args(["log", "--format=%B"])
            .output()
            .unwrap();
        let log = String::from_utf8_lossy(&log.stdout).to_string();
        let dirty = Command::new("git")
            .arg("-C")
            .arg(vault(&root))
            .args(["status", "--porcelain"])
            .output()
            .unwrap();
        let named = ids
            .iter()
            .all(|id| log.contains(&format!("Exograph-Write: {id}")));
        if named && dirty.stdout.is_empty() {
            break;
        }
        assert!(Instant::now() < deadline, "not committed: {log}");
        std::thread::sleep(Duration::from_millis(200));
    }
    eprintln!("{landed} of 12 abandoned writes had landed");
}

// ---------------------------------------------------------------------------
// The credit of a retry (P1-03b-1)
// ---------------------------------------------------------------------------

fn session(root: &Path) -> Ctx {
    let chain = Chain::parse("person:alex > agent:bot-a").unwrap();
    Ctx::open_as(Root::open(root).unwrap(), Some(Caller::local(chain)), false).unwrap()
}

/// A write that is abandoned after its log line (the note's directory read-only, as a
/// kill between the log line and the rename leaves it), then the client's retry with
/// the same lines and the same checksum from a fresh session, which lands. Contract 5.2:
/// "a retry with identical lines gets the credit". Returns the retry's write id, the
/// write id the index serves for the line, and whether the abandoned session's id sorts
/// after the retry's within the same second; `None` when the two fell in different
/// seconds; `Err(Unbound)` when file permissions do not bind the user running the test.
fn abandoned_then_retried() -> Result<Option<(String, String, bool)>, Unbound> {
    use std::os::unix::fs::PermissionsExt;
    let (_tmp, root) = new_root(false);
    let mut first = session(&root);
    call_tool(
        &mut first,
        "note_append",
        &args("t00000a", None, Some("Ledger")),
    )
    .unwrap();
    let before = current(&root);
    let dir = vault(&root).join("c");
    let mut abandoned = session(&root);
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o555)).unwrap();
    if std::fs::write(dir.join("probe.tmp"), b"").is_ok() {
        // Permissions do not bind this user (root): the abandoned write cannot be made
        // this way here.
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
        return Err(Unbound);
    }
    let failed = call_tool(
        &mut abandoned,
        "note_append",
        &args("t00001r", Some(&before), None),
    );
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
    assert!(failed.is_err(), "the write was to fail after its log line");
    assert_eq!(current(&root), before);
    let mut retrying = session(&root);
    let landed = call_tool(
        &mut retrying,
        "note_append",
        &args("t00001r", Some(&before), None),
    )
    .unwrap();
    let retry_id = landed["write_id"].as_str().unwrap().to_string();
    let entries = log_entries(&root);
    let twins: Vec<&Value> = entries
        .iter()
        .filter(|e| e["before"] == json!(before))
        .collect();
    assert_eq!(twins.len(), 2);
    assert_eq!(twins[0]["lines"], twins[1]["lines"], "the same lines");
    assert_eq!(
        twins[0]["after"], twins[1]["after"],
        "the same checksum after"
    );
    let other = twins.iter().find(|e| e["id"] != json!(retry_id)).unwrap();
    let real = twins.iter().find(|e| e["id"] == json!(retry_id)).unwrap();
    if other["time"] != real["time"] {
        return Ok(None);
    }
    let abandoned_sorts_later = other["session"].as_str() > real["session"].as_str();
    sync(&root);
    let mut reader = session(&root);
    let found = call_tool(
        &mut reader,
        "search",
        &json!({"query": "probe t00001r lands", "mode": "literal",
                "scope": ["notes"], "verbosity": "detailed"}),
    )
    .unwrap();
    let hits = found["hits"].as_array().unwrap();
    assert_eq!(hits.len(), 1, "{found}");
    let credited = hits[0]["line"]["write_id"]
        .as_str()
        .unwrap_or("")
        .to_string();
    Ok(Some((retry_id, credited, abandoned_sorts_later)))
}

/// File permissions do not bind the user running the test (root).
#[derive(Debug)]
struct Unbound;

/// The control: when the abandoned session's id sorts before the retry's, the retry
/// gets the credit.
#[test]
fn a_retry_gets_the_credit_when_its_session_sorts_later() {
    for _ in 0..40 {
        let Ok(made) = abandoned_then_retried() else {
            eprintln!("skipped: file permissions do not bind this user");
            return;
        };
        let Some((retry_id, credited, abandoned_sorts_later)) = made else {
            continue;
        };
        if abandoned_sorts_later {
            continue;
        }
        assert_eq!(credited, retry_id);
        return;
    }
    panic!("in 40 attempts the retry's session never sorted later within one second");
}

/// P1-03b-1. When the abandoned session's id sorts after the retry's within the same
/// second, the index credits the line to the abandoned entry, whose write never landed:
/// the retry's write id and read-set are lost from the index. The session ids are
/// random, so the scenario is repeated until that order comes up (about half the time).
#[test]
fn a_retry_gets_the_credit_whatever_the_session_ids() {
    for _ in 0..40 {
        let Ok(made) = abandoned_then_retried() else {
            eprintln!("skipped: file permissions do not bind this user");
            return;
        };
        let Some((retry_id, credited, abandoned_sorts_later)) = made else {
            continue;
        };
        if !abandoned_sorts_later {
            continue;
        }
        assert_eq!(
            credited, retry_id,
            "the retry {retry_id} wrote the line; the index credits it to {credited}, \
             the abandoned entry whose session sorts later in the same second"
        );
        return;
    }
    panic!("in 40 attempts the abandoned session never sorted later within one second");
}

// ---------------------------------------------------------------------------
// A lock left by an interrupted hosted commit (P1-03b-2)
// ---------------------------------------------------------------------------

/// The bodies of every commit of the vault.
fn vault_log(root: &Path) -> String {
    let out = Command::new("git")
        .arg("-C")
        .arg(vault(root))
        .args(["log", "--all", "--format=%B"])
        .output()
        .unwrap();
    String::from_utf8_lossy(&out.stdout).to_string()
}

/// Whether a commit names `id` within `within`.
fn committed_within(root: &Path, id: &str, within: Duration) -> bool {
    let deadline = Instant::now() + within;
    let trailer = format!("Exograph-Write: {id}");
    loop {
        if vault_log(root).contains(&trailer) {
            return true;
        }
        if Instant::now() >= deadline {
            return false;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

/// P1-03b-2. A hosted commit's git that is stopped with the server's process group
/// (Ctrl-C in a terminal, a service manager's stop, the out-of-memory killer) can leave
/// `.git/index.lock` in the vault; `docs/audits/reproducers/2026-12-p1/03b-2.sh` makes
/// it happen with signals. Here the lock is put where that git leaves it. The next
/// server takes writes and answers them as written, but every hosted commit of the
/// vault fails from then on, so the writes never reach the vault's history. Contract
/// 7.7: "Every `commit_seconds` the server commits each vault written since its last
/// commit".
#[test]
fn a_lock_left_by_an_interrupted_commit_does_not_stop_hosted_commits() {
    let (_tmp, root) = new_root(true);
    let token = issue(&root);
    {
        let server = Hosted::start(&root);
        let mut s = Session::open(&server.addr, &token);
        let made = s.call("note_append", args("t00000a", None, Some("Ledger")));
        let id = made["write_id"].as_str().unwrap().to_string();
        assert!(committed_within(&root, &id, PATIENCE), "the first commit");
    }
    std::fs::write(vault(&root).join(".git/index.lock"), b"").unwrap();
    let server = Hosted::start(&root);
    let mut s = Session::open(&server.addr, &token);
    let started = Instant::now();
    let written = s.call("note_append", args("t00001l", Some(&current(&root)), None));
    assert!(written.get("error").is_none(), "{written}");
    assert!(
        started.elapsed() < Duration::from_secs(10),
        "the write itself is not held up"
    );
    let id = written["write_id"].as_str().unwrap().to_string();
    assert!(
        committed_within(&root, &id, Duration::from_secs(15)),
        "write {id} landed and was answered as written, and after 15 commit periods no \
         commit names it: every hosted commit fails on the index.lock an interrupted git \
         left"
    );
}
