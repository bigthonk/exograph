//! Audit P1, check 1.1 run B (tester): blocking calls on the async runtime, measured
//! from outside the server, on commit b0ae803.
//!
//! Each test builds a root on disk with a generated repository (made with
//! `git fast-import`, no network) and starts the built binary as a child: `exograph
//! serve` over stdio, or `exograph serve --http 127.0.0.1:0`. While a long operation
//! runs (the initial index, a sync after a push, a heavy `search`, a large
//! `note_append`), it times cheap requests: `ping`, `tools/list`, `status`, a small
//! `read`, and requests of another HTTP client. A `ping` is answered by the async
//! runtime itself, without a tool, so its delay is how long the runtime thread was kept
//! from running: it stands in for timing the runtime's ticks, which needs
//! instrumentation the crate does not have.
//!
//! A test marked `#[ignore = "audit P1 finding ..."]` asserts the correct behaviour and
//! fails on b0ae803: it is the reproducer of that finding. A test marked
//! `#[ignore = "audit P1 evidence, slow: ..."]` passes on b0ae803 and is evidence for
//! the cases the server handles; it is ignored only because it takes more than a few
//! seconds. Every latency bound is generous (seconds, where an idle machine answers in
//! milliseconds) so that the tests hold on a loaded machine.
//!
//! Run:
//!
//! ```text
//! cargo test --locked --test audit_p1_01b                  # the fast tests
//! cargo test --locked --test audit_p1_01b -- --ignored     # findings and slow evidence
//! cargo test --locked --test audit_p1_01b -- --ignored finding_  # the findings only
//! ```

use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::thread;
use std::time::{Duration, Instant};

use exograph::store::testkit::TestRoot;
use serde_json::{Value, json};

/// The id of the generated repository in every root here.
const REPO: &str = "example.test/acme/big";

/// How long any one answer may take before the test gives up on it.
const GIVE_UP: Duration = Duration::from_secs(300);

/// The bound on a cheap request in the evidence tests. An idle machine answers in a few
/// milliseconds; the bound leaves room for a machine under heavy load.
const CHEAP: Duration = Duration::from_secs(2);

/// A diffs search for a literal that is in no diff: it reads every diff the work limit
/// allows, and finds nothing. It is the long call of the stall tests.
fn heavy_search() -> Value {
    json!({"query": "no_such_text_in_any_diff_zq", "mode": "literal", "scope": ["diffs"]})
}

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

/// The shape of a generated repository.
#[derive(Clone, Copy)]
struct Shape {
    /// Files in the first commit.
    files: usize,
    /// Lines in each file.
    lines: usize,
    /// Commits after the first.
    commits: usize,
    /// Files each later commit rewrites.
    per_commit: usize,
    /// Rust source (parsed for symbols) or plain text.
    rust: bool,
}

/// The repository of the stall tests: few files, long diffs.
const DIFFY: Shape = Shape {
    files: 60,
    lines: 200,
    commits: 120,
    per_commit: 6,
    rust: false,
};

/// The repository of the indexing tests: many Rust files, many commits.
const WIDE: Shape = Shape {
    files: 1500,
    lines: 20,
    commits: 150,
    per_commit: 10,
    rust: true,
};

fn file_text(shape: Shape, file: usize, rev: usize) -> String {
    let mut text = format!("// file {file} revision {rev}\n");
    for k in 0..shape.lines {
        if shape.rust {
            text.push_str(&format!(
                "pub fn f_{file}_{k}(x: u32) -> u32 {{ g_{}(x) + {rev} }}\n",
                (file + k) % shape.files
            ));
        } else {
            text.push_str(&format!(
                "line {k} of file {file} at revision {rev}: the quick brown fox {}\n",
                (file * 31 + k * 7 + rev) % 1000
            ));
        }
    }
    text
}

fn file_path(shape: Shape, file: usize) -> String {
    let ext = if shape.rust { "rs" } else { "txt" };
    format!("src/m{:02}/f{file:05}.{ext}", file % 50)
}

/// The fast-import stream of commits `first..first + count` (commit 0 adds every file).
fn import_stream(shape: Shape, first: usize, count: usize, branch_exists: bool) -> Vec<u8> {
    let mut out = String::new();
    for c in first..first + count {
        out.push_str("commit refs/heads/main\n");
        out.push_str(&format!(
            "committer A U Thor <author@example.test> {} +0000\n",
            1_700_000_000 + c * 60
        ));
        let message = format!("commit {c}: rewrite some files\n");
        out.push_str(&format!("data {}\n{message}", message.len()));
        if c == first && branch_exists {
            out.push_str("from refs/heads/main^0\n");
        }
        let files: Vec<usize> = if c == 0 {
            (0..shape.files).collect()
        } else {
            (0..shape.per_commit)
                .map(|j| (c * 7 + j * 13) % shape.files)
                .collect()
        };
        for file in files {
            let body = file_text(shape, file, c);
            out.push_str(&format!(
                "M 100644 inline {}\ndata {}\n{body}\n",
                file_path(shape, file),
                body.len()
            ));
        }
    }
    out.into_bytes()
}

fn git(dir: &Path, args: &[&str], input: Option<&[u8]>) {
    let mut child = Command::new("git")
        .arg("-C")
        .arg(dir)
        .args(args)
        .stdin(if input.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .expect("run git");
    if let Some(input) = input {
        let mut stdin = child.stdin.take().unwrap();
        // A write error is reported with git's own message below.
        let _ = stdin.write_all(input);
    }
    let out = child.wait_with_output().expect("wait for git");
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

/// A bare repository at `dir` with `shape`'s history on `main`.
fn generate(dir: &Path, shape: Shape) {
    std::fs::create_dir_all(dir).unwrap();
    git(
        dir,
        &[
            "init",
            "--quiet",
            "--bare",
            "--initial-branch=main",
            "--object-format=sha1",
        ],
        None,
    );
    let stream = import_stream(shape, 0, shape.commits + 1, false);
    git(dir, &["fast-import", "--quiet"], Some(&stream));
}

/// Adds `count` commits on `main` of the repository at `dir`.
fn push_commits(dir: &Path, shape: Shape, count: usize) {
    let stream = import_stream(shape, shape.commits + 1, count, true);
    git(dir, &["fast-import", "--quiet"], Some(&stream));
}

/// A root tracking the repository at `upstream`, whose person is alex, with the vaults
/// `org` and `person/alex`. `extra` is appended to the config.
fn root_with(tmp: &Path, upstream: &Path, extra: &str) -> PathBuf {
    let config = format!(
        "schema = 2\norganisation = \"alex\"\n{extra}\n[people.alex]\n\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"HEAD\"]\n",
        upstream.to_string_lossy()
    );
    let t = TestRoot::with_config(tmp.join("root"), &config).in_vault("person/alex");
    t.root.dir().to_path_buf()
}

fn exograph(args: &[&str]) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .stdin(Stdio::null())
        .output()
        .expect("run exograph")
}

/// `exograph sync`: the index brought up to date before the server starts.
fn sync(root: &Path) {
    let out = exograph(&["sync", "--root", root.to_str().unwrap()]);
    assert!(
        out.status.success(),
        "sync: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

/// A root whose repository has `shape`, indexed.
fn indexed_root(tmp: &Path, shape: Shape) -> PathBuf {
    let upstream = tmp.join("upstream.git");
    generate(&upstream, shape);
    let root = root_with(tmp, &upstream, "");
    sync(&root);
    root
}

/// Lines of the server's standard error, collected on a thread.
fn drain_stderr(child: &mut Child) -> Receiver<String> {
    let (tx, rx) = channel();
    let err = child.stderr.take().unwrap();
    thread::spawn(move || {
        for line in BufReader::new(err).lines() {
            let Ok(line) = line else { break };
            if tx.send(line).is_err() {
                break;
            }
        }
    });
    rx
}

// ---------------------------------------------------------------------------
// A stdio client that times each answer
// ---------------------------------------------------------------------------

/// One `exograph serve` over stdio, with each answer timed as it arrives.
struct Stdio1 {
    child: Child,
    stdin: ChildStdin,
    answers: Receiver<(Instant, Value)>,
    seen: HashMap<u64, (Instant, Value)>,
    sent: HashMap<u64, Instant>,
    next_id: u64,
    _stderr: Receiver<String>,
}

impl Stdio1 {
    fn start(root: &Path) -> Stdio1 {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--as", "person:alex"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take().unwrap();
        let stdout = child.stdout.take().unwrap();
        let (tx, rx) = channel();
        thread::spawn(move || {
            for line in BufReader::new(stdout).lines() {
                let Ok(line) = line else { break };
                let at = Instant::now();
                if let Ok(message) = serde_json::from_str::<Value>(&line)
                    && tx.send((at, message)).is_err()
                {
                    break;
                }
            }
        });
        let stderr = drain_stderr(&mut child);
        let mut server = Stdio1 {
            child,
            stdin,
            answers: rx,
            seen: HashMap::new(),
            sent: HashMap::new(),
            next_id: 1,
            _stderr: stderr,
        };
        let id = server.send(
            "initialize",
            json!({
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "audit-p1-01b", "version": "0"}
            }),
        );
        server.wait(id);
        server.notify("notifications/initialized");
        server
    }

    fn write(&mut self, message: &Value) {
        let mut line = message.to_string();
        line.push('\n');
        self.stdin.write_all(line.as_bytes()).unwrap();
        self.stdin.flush().unwrap();
    }

    fn notify(&mut self, method: &str) {
        self.write(&json!({"jsonrpc": "2.0", "method": method}));
    }

    /// Sends a request and returns its id at once.
    fn send(&mut self, method: &str, params: Value) -> u64 {
        let id = self.next_id;
        self.next_id += 1;
        self.sent.insert(id, Instant::now());
        self.write(&json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
        id
    }

    fn call(&mut self, tool: &str, arguments: Value) -> u64 {
        self.send("tools/call", json!({"name": tool, "arguments": arguments}))
    }

    /// Waits for the answer to `id`: when it arrived, and the message.
    fn wait(&mut self, id: u64) -> (Instant, Value) {
        let deadline = Instant::now() + GIVE_UP;
        while !self.seen.contains_key(&id) {
            let (at, message) = self
                .answers
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .unwrap_or_else(|_| panic!("no answer to request {id}"));
            if let Some(n) = message["id"].as_u64() {
                self.seen.insert(n, (at, message));
            }
        }
        self.seen[&id].clone()
    }

    /// How long the answer to `id` took, from sending to arriving.
    fn latency(&mut self, id: u64) -> Duration {
        let (at, _) = self.wait(id);
        at - self.sent[&id]
    }

    /// Sends one request and waits for it: its latency and its answer.
    fn timed(&mut self, method: &str, params: Value) -> (Duration, Value) {
        let id = self.send(method, params);
        let latency = self.latency(id);
        (latency, self.seen[&id].1.clone())
    }
}

impl Drop for Stdio1 {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

// ---------------------------------------------------------------------------
// An HTTP client
// ---------------------------------------------------------------------------

/// One `exograph serve --http` process.
struct Http {
    child: Child,
    addr: String,
    _stderr: Receiver<String>,
}

impl Http {
    fn start(root: &Path) -> Http {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let rx = drain_stderr(&mut child);
        let deadline = Instant::now() + GIVE_UP;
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
            _stderr: rx,
        }
    }
}

impl Drop for Http {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// `exograph credential issue --as person:alex`: the token.
fn issue(root: &Path) -> String {
    let out = exograph(&[
        "credential",
        "issue",
        "--root",
        root.to_str().unwrap(),
        "--as",
        "person:alex",
    ]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    issued["token"].as_str().unwrap().to_string()
}

/// One HTTP request on its own connection: the status, the session header, and the
/// body read until it holds the JSON-RPC message with `id` (or to its end).
fn http_send(
    addr: &str,
    method: &str,
    headers: &[(&str, &str)],
    body: &str,
    id: Option<u64>,
) -> (u16, Option<String>, String) {
    let mut stream = TcpStream::connect(addr).unwrap();
    stream.set_read_timeout(Some(GIVE_UP)).unwrap();
    let mut head = format!(
        "{method} /mcp HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\nContent-Length: {}\r\n",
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
    let status: u16 = line.split(' ').nth(1).unwrap_or("0").parse().unwrap_or(0);
    let mut session = None;
    loop {
        line.clear();
        if reader.read_line(&mut line).unwrap() == 0 {
            break;
        }
        let l = line.trim_end();
        if l.is_empty() {
            break;
        }
        if let Some((name, value)) = l.split_once(':')
            && name.eq_ignore_ascii_case("mcp-session-id")
        {
            session = Some(value.trim().to_string());
        }
    }
    let mut text = String::new();
    let marker = id.map(|id| format!("\"id\":{id}"));
    let mut buf = [0u8; 8192];
    loop {
        let n = reader.read(&mut buf).unwrap_or(0);
        if n == 0 {
            break;
        }
        text.push_str(&String::from_utf8_lossy(&buf[..n]));
        if marker.as_ref().is_some_and(|m| text.contains(m.as_str())) {
            break;
        }
    }
    (status, session, text)
}

/// An MCP client of an [`Http`] server, with its own credential and session.
struct HttpClient {
    addr: String,
    token: String,
    session: Option<String>,
    next_id: u64,
}

impl HttpClient {
    fn connect(server: &Http, root: &Path) -> HttpClient {
        let mut client = HttpClient {
            addr: server.addr.clone(),
            token: issue(root),
            session: None,
            next_id: 1,
        };
        let (status, _) = client.request(
            "initialize",
            json!({
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "audit-p1-01b", "version": "0"}
            }),
        );
        assert_eq!(status, 200);
        client.post(
            &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            None,
        );
        client
    }

    fn post(&mut self, message: &Value, id: Option<u64>) -> (u16, String) {
        let auth = format!("Bearer {}", self.token);
        let mut headers = vec![
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
            ("Accept", "application/json, text/event-stream"),
        ];
        let session = self.session.clone();
        if let Some(session) = &session {
            headers.push(("Mcp-Session-Id", session));
            headers.push(("MCP-Protocol-Version", "2025-06-18"));
        }
        let (status, got, body) = http_send(&self.addr, "POST", &headers, &message.to_string(), id);
        if self.session.is_none() {
            self.session = got;
        }
        (status, body)
    }

    fn request(&mut self, method: &str, params: Value) -> (u16, String) {
        let id = self.next_id;
        self.next_id += 1;
        self.post(
            &json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}),
            Some(id),
        )
    }

    /// A timed `tools/call`: its latency, HTTP status and body.
    fn call(&mut self, tool: &str, arguments: Value) -> (Duration, u16, String) {
        let started = Instant::now();
        let (status, body) =
            self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        (started.elapsed(), status, body)
    }
}

/// The subject of the head commit of a repository of `shape`.
fn head_subject(shape: Shape) -> String {
    format!("commit {}: rewrite some files", shape.commits)
}

fn small_read() -> Value {
    json!({"repo": REPO, "path": file_path(DIFFY, 1), "lines": "1-3"})
}

fn small_read_of(shape: Shape) -> Value {
    json!({"repo": REPO, "path": file_path(shape, 1), "lines": "1-3"})
}

fn tool_ok(answer: &Value) -> bool {
    answer["result"]["isError"] == json!(false)
}

// ---------------------------------------------------------------------------
// Finding P1-01b-1: a call that waits for the session lock blocks the runtime
// ---------------------------------------------------------------------------

/// Over stdio: a long call, then a second tool call, then a `ping`. The `ping` should
/// be answered at once: the long call runs on a blocking thread and the second waits
/// for it there. On b0ae803 the `ping` is answered only when the long call ends,
/// because the second call takes the session lock on the runtime's only thread
/// (`note_client` in `call_tool`, src/mcp/server.rs).
#[test]
#[ignore = "audit P1 evidence, slow: fixed by mcp: a call waits for its session and for a thread without holding the runtime thread"]
fn finding_stdio_ping_waits_behind_a_long_call_when_a_second_call_is_queued() {
    let tmp = tempfile::tempdir().unwrap();
    let root = indexed_root(tmp.path(), DIFFY);
    let mut server = Stdio1::start(&root);

    let heavy = server.call("search", heavy_search());
    thread::sleep(Duration::from_millis(300));
    let second = server.call("status", json!({}));
    thread::sleep(Duration::from_millis(300));
    let ping = server.send("ping", json!({}));
    let ping_sent = server.sent[&ping];

    let ping_latency = server.latency(ping);
    let (heavy_done, heavy_answer) = server.wait(heavy);
    let second_latency = server.latency(second);
    let heavy_after_ping = heavy_done.saturating_duration_since(ping_sent);
    eprintln!(
        "heavy call {:?} in all, ended {heavy_after_ping:?} after the ping was sent; \
         queued status {second_latency:?}; ping {ping_latency:?}",
        heavy_done - server.sent[&heavy]
    );
    assert!(tool_ok(&heavy_answer), "{heavy_answer}");
    assert!(
        heavy_after_ping >= Duration::from_secs(1),
        "inconclusive: the long call ended {heavy_after_ping:?} after the ping was sent; \
         make the repository larger"
    );
    assert!(
        ping_latency < Duration::from_secs(1),
        "ping waited {ping_latency:?}, the long call ended {heavy_after_ping:?} after it \
         was sent: the runtime thread was blocked"
    );
}

/// Over HTTP: client A sends a long call, then a second call in the same session;
/// client B, with its own credential and session, asks for `status`. B should be
/// answered at once. On b0ae803 B waits until A's long call ends: the whole HTTP server
/// runs on one runtime thread, and A's second call blocks it on A's session lock.
#[test]
#[ignore = "audit P1 evidence, slow: fixed by mcp: a call waits for its session and for a thread without holding the runtime thread"]
fn finding_http_other_client_waits_behind_one_clients_long_call() {
    let tmp = tempfile::tempdir().unwrap();
    let root = indexed_root(tmp.path(), DIFFY);
    let server = Http::start(&root);
    let mut a = HttpClient::connect(&server, &root);
    let mut a2 = HttpClient {
        addr: a.addr.clone(),
        token: a.token.clone(),
        session: a.session.clone(),
        next_id: 1000,
    };
    let mut b = HttpClient::connect(&server, &root);

    let started = Instant::now();
    let heavy = thread::spawn(move || {
        let (latency, status, body) = a.call("search", heavy_search());
        (started.elapsed(), latency, status, body)
    });
    thread::sleep(Duration::from_millis(300));
    let second = thread::spawn(move || a2.call("status", json!({})));
    thread::sleep(Duration::from_millis(300));
    let b_sent = started.elapsed();
    let (b_latency, b_status, b_body) = b.call("status", json!({}));
    let (heavy_end, heavy_latency, heavy_status, heavy_body) = heavy.join().unwrap();
    let (second_latency, _, _) = second.join().unwrap();
    let heavy_after_b = heavy_end.saturating_sub(b_sent);
    eprintln!(
        "A's long call {heavy_latency:?}, ended {heavy_after_b:?} after B asked; \
         A's queued status {second_latency:?}; B's status {b_latency:?}"
    );
    assert_eq!(heavy_status, 200, "{heavy_body}");
    assert_eq!(b_status, 200, "{b_body}");
    assert!(
        heavy_after_b >= Duration::from_secs(1),
        "inconclusive: A's long call ended {heavy_after_b:?} after B asked; make the \
         repository larger"
    );
    assert!(
        b_latency < Duration::from_secs(1),
        "client B's status waited {b_latency:?} behind client A's call, which ended \
         {heavy_after_b:?} after B asked"
    );
}

// ---------------------------------------------------------------------------
// Evidence: what the server handles
// ---------------------------------------------------------------------------

/// A root with no repository: a burst of cheap calls over stdio, each answered well
/// within the bound, and the session stays usable. Fast; the baseline.
#[test]
fn cheap_calls_on_an_empty_root_are_answered_promptly() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n",
    )
    .in_vault("person/alex");
    let mut server = Stdio1::start(t.root.dir());
    for _ in 0..10 {
        let (status, answer) =
            server.timed("tools/call", json!({"name": "status", "arguments": {}}));
        assert!(tool_ok(&answer), "{answer}");
        let (ping, _) = server.timed("ping", json!({}));
        let (list, _) = server.timed("tools/list", json!({}));
        assert!(status < CHEAP, "status took {status:?}");
        assert!(ping < CHEAP, "ping took {ping:?}");
        assert!(list < CHEAP, "tools/list took {list:?}");
    }
}

/// Over stdio, one long call alone does not block the runtime: `ping` and `tools/list`
/// are answered while it runs (it is on a blocking thread, `spawn_blocking` in
/// `call_tool`).
#[test]
#[ignore = "audit P1 evidence, slow: a generated repository is indexed, then a long search runs"]
fn stdio_a_long_call_alone_does_not_block_ping() {
    let tmp = tempfile::tempdir().unwrap();
    let root = indexed_root(tmp.path(), DIFFY);
    let mut server = Stdio1::start(&root);
    let heavy = server.call("search", heavy_search());
    let mut worst = Duration::ZERO;
    for _ in 0..4 {
        thread::sleep(Duration::from_millis(250));
        let (ping, _) = server.timed("ping", json!({}));
        let (list, _) = server.timed("tools/list", json!({}));
        worst = worst.max(ping).max(list);
    }
    let checked = Instant::now();
    let (done, answer) = server.wait(heavy);
    assert!(tool_ok(&answer), "{answer}");
    eprintln!(
        "worst ping or tools/list {worst:?}; the long call ended {:?} after the last",
        done.saturating_duration_since(checked)
    );
    assert!(worst < CHEAP, "a ping or tools/list took {worst:?}");
}

/// Over stdio, during the initial index of a large repository (the indexer thread's
/// first sync): `status`, a small `read`, `ping` and `tools/list` stay prompt.
#[test]
#[ignore = "audit P1 evidence, slow: the initial index of a generated repository"]
fn stdio_cheap_calls_stay_prompt_during_the_initial_index() {
    let tmp = tempfile::tempdir().unwrap();
    let upstream = tmp.path().join("upstream.git");
    generate(&upstream, WIDE);
    let root = root_with(tmp.path(), &upstream, "");
    let mut server = Stdio1::start(&root);
    let started = Instant::now();
    let mut worst = (Duration::ZERO, "");
    let mut rounds = 0;
    let mut indexed_at = None;
    while started.elapsed() < Duration::from_secs(600) {
        rounds += 1;
        let (status, answer) =
            server.timed("tools/call", json!({"name": "status", "arguments": {}}));
        assert!(tool_ok(&answer), "{answer}");
        let (read, _) = server.timed(
            "tools/call",
            json!({"name": "read", "arguments": small_read_of(WIDE)}),
        );
        let (ping, _) = server.timed("ping", json!({}));
        let (list, _) = server.timed("tools/list", json!({}));
        for (d, what) in [
            (status, "status"),
            (read, "read"),
            (ping, "ping"),
            (list, "tools/list"),
        ] {
            if d > worst.0 {
                worst = (d, what);
            }
        }
        let (_, history) = server.timed(
            "tools/call",
            json!({"name": "history", "arguments": {"op": "log", "repo": [REPO], "limit": 1}}),
        );
        if history.to_string().contains(&head_subject(WIDE)) {
            indexed_at = Some(started.elapsed());
            break;
        }
        thread::sleep(Duration::from_millis(200));
    }
    eprintln!(
        "{rounds} rounds; index done after {indexed_at:?}; worst {} {:?}",
        worst.1, worst.0
    );
    assert!(indexed_at.is_some(), "the initial index did not finish");
    assert!(
        rounds >= 3,
        "the index finished before it could be measured"
    );
    assert!(worst.0 < CHEAP, "{} took {:?}", worst.1, worst.0);
}

/// Over HTTP, during the initial index: another client's `status` and small `read`,
/// and a request without a token, stay prompt (the `401` waits for the refusal floor of
/// 100 ms by design).
#[test]
#[ignore = "audit P1 evidence, slow: the initial index of a generated repository"]
fn http_cheap_calls_stay_prompt_during_the_initial_index() {
    let tmp = tempfile::tempdir().unwrap();
    let upstream = tmp.path().join("upstream.git");
    generate(&upstream, WIDE);
    let root = root_with(tmp.path(), &upstream, "");
    let server = Http::start(&root);
    let mut b = HttpClient::connect(&server, &root);
    let started = Instant::now();
    let mut worst = (Duration::ZERO, "");
    let mut rounds = 0;
    let mut indexed_at = None;
    while started.elapsed() < Duration::from_secs(600) {
        rounds += 1;
        let (status, code, body) = b.call("status", json!({}));
        assert_eq!(code, 200, "{body}");
        let (read, code, body) = b.call("read", small_read_of(WIDE));
        assert_eq!(code, 200, "{body}");
        let t = Instant::now();
        let (code, _, _) = http_send(&server.addr, "GET", &[], "", None);
        let refused = t.elapsed();
        assert_eq!(code, 401);
        for (d, what) in [(status, "status"), (read, "read"), (refused, "401")] {
            if d > worst.0 {
                worst = (d, what);
            }
        }
        let (_, _, history) = b.call("history", json!({"op": "log", "repo": [REPO], "limit": 1}));
        if history.contains(&head_subject(WIDE)) {
            indexed_at = Some(started.elapsed());
            break;
        }
        thread::sleep(Duration::from_millis(200));
    }
    eprintln!(
        "{rounds} rounds; index done after {indexed_at:?}; worst {} {:?}",
        worst.1, worst.0
    );
    assert!(indexed_at.is_some(), "the initial index did not finish");
    assert!(
        rounds >= 3,
        "the index finished before it could be measured"
    );
    assert!(worst.0 < CHEAP, "{} took {:?}", worst.1, worst.0);
}

/// Over HTTP, one client's long call alone does not stall another client.
#[test]
#[ignore = "audit P1 evidence, slow: a generated repository is indexed, then a long search runs"]
fn http_one_clients_long_call_alone_does_not_stall_another() {
    let tmp = tempfile::tempdir().unwrap();
    let root = indexed_root(tmp.path(), DIFFY);
    let server = Http::start(&root);
    let mut a = HttpClient::connect(&server, &root);
    let mut b = HttpClient::connect(&server, &root);
    let heavy = thread::spawn(move || a.call("search", heavy_search()));
    let mut worst = Duration::ZERO;
    for _ in 0..4 {
        thread::sleep(Duration::from_millis(250));
        let (status, code, body) = b.call("status", json!({}));
        assert_eq!(code, 200, "{body}");
        let (read, code, body) = b.call("read", small_read());
        assert_eq!(code, 200, "{body}");
        worst = worst.max(status).max(read);
    }
    let (heavy_latency, code, body) = heavy.join().unwrap();
    assert_eq!(code, 200, "{body}");
    eprintln!("A's long call {heavy_latency:?}; B's worst {worst:?}");
    assert!(worst < CHEAP, "client B waited {worst:?}");
}

/// A push to the upstream while the server runs: with `poll_seconds = 1` the indexer
/// fetches and indexes the new commits, and over stdio `status`, a small `read` and
/// `ping` stay prompt meanwhile.
#[test]
#[ignore = "audit P1 evidence, slow: an index, then a push and the sync that follows it"]
fn stdio_cheap_calls_stay_prompt_during_a_sync_after_a_push() {
    let tmp = tempfile::tempdir().unwrap();
    let upstream = tmp.path().join("upstream.git");
    let shape = Shape {
        commits: 40,
        ..WIDE
    };
    generate(&upstream, shape);
    let root = root_with(tmp.path(), &upstream, "\n[fetch]\npoll_seconds = 1\n");
    sync(&root);
    let mut server = Stdio1::start(&root);
    let (_, before) = server.timed("tools/call", json!({"name": "status", "arguments": {}}));
    assert!(tool_ok(&before), "{before}");
    // Many files rewritten per commit, so that the sync has real work.
    let push = Shape {
        per_commit: 200,
        ..shape
    };
    push_commits(&upstream, push, 30);
    let started = Instant::now();
    let mut worst = (Duration::ZERO, "");
    let mut rounds = 0;
    let mut moved = false;
    let mut last = Value::Null;
    while started.elapsed() < Duration::from_secs(600) {
        rounds += 1;
        let (status, answer) =
            server.timed("tools/call", json!({"name": "status", "arguments": {}}));
        assert!(tool_ok(&answer), "{answer}");
        let (read, _) = server.timed(
            "tools/call",
            json!({"name": "read", "arguments": small_read_of(shape)}),
        );
        let (ping, _) = server.timed("ping", json!({}));
        for (d, what) in [(status, "status"), (read, "read"), (ping, "ping")] {
            if d > worst.0 {
                worst = (d, what);
            }
        }
        let (_, history) = server.timed(
            "tools/call",
            json!({"name": "history", "arguments": {"op": "log", "repo": [REPO], "limit": 1}}),
        );
        if history.to_string().contains(&head_subject(Shape {
            commits: shape.commits + 30,
            ..shape
        })) {
            moved = true;
            break;
        }
        last = history;
        thread::sleep(Duration::from_millis(200));
    }
    eprintln!(
        "{rounds} rounds; the new head was served after {:?}; worst {} {:?}",
        started.elapsed(),
        worst.1,
        worst.0
    );
    assert!(moved, "the pushed commits were not indexed: {last}");
    assert!(worst.0 < CHEAP, "{} took {:?}", worst.1, worst.0);
}

/// Over HTTP, client A appends the largest note the schema allows (50 observations of
/// 2000 characters) a few times, while client B asks for `status`: B stays prompt.
#[test]
#[ignore = "audit P1 evidence, slow: a generated repository is indexed, then large writes"]
fn http_a_large_note_append_does_not_stall_another_client() {
    let tmp = tempfile::tempdir().unwrap();
    let root = indexed_root(tmp.path(), DIFFY);
    let server = Http::start(&root);
    let mut a = HttpClient::connect(&server, &root);
    let mut b = HttpClient::connect(&server, &root);
    let writer = thread::spawn(move || {
        let mut times = Vec::new();
        for n in 0..5 {
            let observations: Vec<Value> = (0..50)
                .map(|k| {
                    json!({
                        "category": "fact",
                        "text": format!("{n}-{k} {}", "x".repeat(1990)),
                        "provenance": "stated",
                        "unsourced": "agent"
                    })
                })
                .collect();
            let (latency, code, body) = a.call(
                "note_append",
                json!({
                    "note": format!("big-{n}.md"),
                    "title": format!("Big {n}"),
                    "observations": observations
                }),
            );
            assert_eq!(code, 200, "{body}");
            assert!(body.contains("\"isError\":false"), "{body}");
            times.push(latency);
        }
        times
    });
    let mut worst = Duration::ZERO;
    while !writer.is_finished() {
        let (status, code, body) = b.call("status", json!({}));
        assert_eq!(code, 200, "{body}");
        worst = worst.max(status);
        thread::sleep(Duration::from_millis(50));
    }
    let times = writer.join().unwrap();
    eprintln!("A's writes {times:?}; B's worst status {worst:?}");
    assert!(worst < CHEAP, "client B waited {worst:?}");
}
