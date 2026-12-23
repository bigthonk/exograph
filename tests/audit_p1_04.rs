//! Audit P1, check 1.4 (detached tasks, panic visibility, shutdown), on commit b0ae803.
//!
//! Every test here drives the built binary from outside, as a client or a service
//! manager does: `exograph serve` over stdio, `exograph serve --http` on 127.0.0.1 with
//! a port the system picks, and `kill -s TERM` or `kill -s INT` sent through `sh`. Each
//! server a test starts is stopped by that test.
//!
//! The ordinary tests are cases the server handles correctly; they are evidence for the
//! parts of the check that pass. A test marked `#[ignore = "audit P1 finding ..."]`
//! asserts the correct behaviour and FAILS on this commit: it is the reproducer of that
//! finding. A test marked `#[ignore = "audit P1 evidence, slow: ..."]` passes but takes
//! a few seconds.
//!
//! ```text
//! cargo test --locked --test audit_p1_04                 # the evidence; passes
//! cargo test --locked --test audit_p1_04 -- --ignored    # the findings fail, slow evidence passes
//! ```
//!
//! Findings reproduced here: P1-04-2 (a hosted server stopped by a signal leaves
//! acknowledged writes uncommitted) and P1-04-3 (after stdin EOF a slow reader gets a
//! half-written answer and exit code 0). P1-04-1 (a signal during a clone orphans git
//! and leaves its directory in `mirrors/`) is reproduced by the script
//! `docs/audits/reproducers/2026-12-p1/04-1.sh <binary>`. The whole file is Unix only.
#![cfg(unix)]

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::os::unix::process::ExitStatusExt;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, ExitStatus, Output, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use serde_json::{Value, json};

/// How long anything may take. Generous: the suite runs beside many other processes.
const PATIENCE: Duration = Duration::from_secs(60);

const CONFIG: &str = "schema = 2\norganisation = \"acme\"\n\n[people.alex]\n\n\
                      [agents.bot-a]\nowner = \"person:alex\"\n";

fn bin() -> &'static str {
    env!("CARGO_BIN_EXE_exograph")
}

/// A root with [`CONFIG`] and `extra` appended to it.
fn new_root(extra: &str) -> (tempfile::TempDir, PathBuf) {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path().join("root");
    std::fs::create_dir_all(&root).unwrap();
    std::fs::write(root.join("exograph.toml"), format!("{CONFIG}{extra}")).unwrap();
    (tmp, root)
}

fn exograph(args: &[&str]) -> Output {
    Command::new(bin())
        .args(args)
        .output()
        .expect("run exograph")
}

/// Sends `signal` (`TERM`, `INT`) to `pid` with the shell's `kill`.
fn send_signal(pid: u32, signal: &str) {
    let status = Command::new("sh")
        .args(["-c", "kill -s \"$0\" \"$1\"", signal, &pid.to_string()])
        .status()
        .expect("run sh");
    assert!(status.success(), "kill -s {signal} {pid}");
}

/// Waits for `child` to end, at most [`PATIENCE`]; kills it and fails after that.
fn wait_end(child: &mut Child, what: &str) -> (ExitStatus, Duration) {
    let started = Instant::now();
    loop {
        if let Some(status) = child.try_wait().unwrap() {
            return (status, started.elapsed());
        }
        if started.elapsed() > PATIENCE {
            let _ = child.kill();
            let _ = child.wait();
            panic!("{what}: the server had not ended {PATIENCE:?} after it was told to stop");
        }
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// The lines a pipe carries, on a thread of their own.
fn lines_of(pipe: impl Read + Send + 'static) -> Receiver<String> {
    let (tx, rx) = channel();
    std::thread::spawn(move || {
        for line in BufReader::new(pipe).lines() {
            let Ok(line) = line else { break };
            if tx.send(line).is_err() {
                break;
            }
        }
    });
    rx
}

/// The next line of `rx` that satisfies `wanted`, within [`PATIENCE`].
fn line_where(rx: &Receiver<String>, what: &str, wanted: impl Fn(&str) -> bool) -> String {
    let deadline = Instant::now() + PATIENCE;
    loop {
        let left = deadline.saturating_duration_since(Instant::now());
        match rx.recv_timeout(left) {
            Ok(line) if wanted(&line) => return line,
            Ok(_) => {}
            Err(e) => panic!("{what}: no such line ({e})"),
        }
    }
}

/// True when another process can take the indexer lease of `root` now: the stopped
/// server released `index/lease.lock`. `exograph sync` takes the lease or is refused.
fn lease_is_free(root: &Path) -> bool {
    let out = exograph(&["sync", "--root", root.to_str().unwrap()]);
    out.status.success()
}

/// True when another process can write in `root` now: the root's write lock is free
/// (a write waits for it and fails when it stays held).
fn a_write_goes_through(root: &Path, note: &str) -> bool {
    let args = json!({"note": note, "title": "After", "observations": [observation("after")]});
    let out = exograph(&[
        "call",
        "--root",
        root.to_str().unwrap(),
        "--as",
        "agent:bot-a",
        "--for",
        "person:alex",
        "note_append",
        &args.to_string(),
    ]);
    out.status.success()
}

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "the audit"})
}

/// How a process ended, in words.
fn ended(status: ExitStatus) -> String {
    match (status.code(), status.signal()) {
        (Some(code), _) => format!("exit code {code}"),
        (None, Some(signal)) => format!("killed by signal {signal}"),
        _ => format!("{status:?}"),
    }
}

// ---------------------------------------------------------------------------
// stdio
// ---------------------------------------------------------------------------

/// One `exograph serve` over stdio, as agent bot-a acting for alex.
struct StdioServer {
    child: Child,
    stdin: Option<ChildStdin>,
    out: Receiver<String>,
    err: Receiver<String>,
}

impl StdioServer {
    fn start(root: &Path) -> StdioServer {
        let mut child = Command::new(bin())
            .args(["serve", "--root"])
            .arg(root)
            .args(["--as", "agent:bot-a", "--for", "person:alex"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take();
        let out = lines_of(child.stdout.take().unwrap());
        let err = lines_of(child.stderr.take().unwrap());
        StdioServer {
            child,
            stdin,
            out,
            err,
        }
    }

    fn send(&mut self, message: &Value) {
        let pipe = self.stdin.as_mut().expect("standard input is open");
        writeln!(pipe, "{message}").unwrap();
        pipe.flush().unwrap();
    }

    /// The handshake, answered; then waits until the server says it serves as the
    /// indexer, so that it holds the lease when the test goes on.
    fn initialize(&mut self) {
        self.send(
            &json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "audit-p1-04", "version": "1"}}}),
        );
        let answer = line_where(&self.out, "the initialize answer", |_| true);
        let answer: Value = serde_json::from_str(&answer).unwrap();
        assert_eq!(answer["id"], 1, "{answer}");
        self.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
        line_where(&self.err, "the server's first line", |l| {
            l.contains("serving")
        });
    }

    /// Closes standard input: what a client does to end the session.
    fn close_stdin(&mut self) {
        self.stdin = None;
    }

    /// Every line written to standard output from now until the process ends.
    fn rest_of_stdout(&self) -> Vec<String> {
        let mut lines = Vec::new();
        while let Ok(line) = self.out.recv_timeout(PATIENCE) {
            lines.push(line);
        }
        lines
    }
}

impl Drop for StdioServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// Stdin EOF while idle: the process ends by itself with exit code 0, says nothing more
/// on standard output, and releases the indexer lease.
#[test]
fn stdio_eof_when_idle_exits_zero_and_releases_the_lease() {
    let (_tmp, root) = new_root("");
    let mut server = StdioServer::start(&root);
    server.initialize();
    assert!(
        !lease_is_free(&root),
        "the server holds the lease while it runs"
    );
    server.close_stdin();
    let (status, took) = wait_end(&mut server.child, "stdin EOF, idle");
    assert_eq!(status.code(), Some(0), "{}", ended(status));
    assert!(server.rest_of_stdout().is_empty());
    assert!(lease_is_free(&root));
    eprintln!("stdin EOF, idle: {} after {took:?}", ended(status));
}

/// Stdin EOF straight after a write was sent, before its answer: the write is made and
/// answered with one whole frame, then the process exits with code 0. (rmcp drains the
/// answers of calls in flight at EOF, for up to five seconds.)
#[test]
fn stdio_eof_right_after_a_write_answers_it_then_exits_zero() {
    let (_tmp, root) = new_root("");
    let mut server = StdioServer::start(&root);
    server.initialize();
    server.send(
        &json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": "note_append", "arguments": {
            "note": "eof.md", "title": "EOF", "observations": [observation("written at EOF")]}}}),
    );
    server.close_stdin();
    let (status, took) = wait_end(&mut server.child, "stdin EOF after a write");
    let rest = server.rest_of_stdout();
    assert_eq!(rest.len(), 1, "one answer: {rest:?}");
    let answer: Value = serde_json::from_str(&rest[0]).expect("a whole JSON frame");
    assert_eq!(answer["id"], 2, "{answer}");
    assert_eq!(answer["result"]["isError"], false, "{answer}");
    assert_eq!(status.code(), Some(0), "{}", ended(status));
    let note = std::fs::read_to_string(root.join("vaults/person/alex/eof.md")).unwrap();
    assert!(note.contains("written at EOF"), "{note}");
    assert!(lease_is_free(&root));
    assert!(a_write_goes_through(&root, "after.md"));
    eprintln!("stdin EOF after a write: {} after {took:?}", ended(status));
}

/// SIGTERM and SIGINT while idle: the process ends at once (by the signal: no handler
/// is installed), writes nothing more on standard output, and the operating system
/// releases both lock files, so the next process indexes and writes.
#[test]
fn stdio_sigterm_and_sigint_when_idle_end_the_process_and_free_the_locks() {
    for signal in ["TERM", "INT"] {
        let (_tmp, root) = new_root("");
        let mut server = StdioServer::start(&root);
        server.initialize();
        send_signal(server.child.id(), signal);
        let (status, took) = wait_end(&mut server.child, signal);
        assert!(server.rest_of_stdout().is_empty(), "{signal}");
        assert!(lease_is_free(&root), "{signal}");
        assert!(a_write_goes_through(&root, "after.md"), "{signal}");
        eprintln!("stdio SIG{signal}, idle: {} after {took:?}", ended(status));
    }
}

/// P1-04-3: a client sends a `read` whose answer is larger than a pipe holds (64 KiB),
/// closes standard input at once, and reads standard output only some seconds later,
/// as the slow end of a pipeline does. The server writes the first 64 KiB of the
/// answer, gives up five seconds after EOF (rmcp's drain limit) and exits with code 0:
/// the reader then gets half a JSON frame and no sign of a failure. Correct: an answer
/// to a request received before EOF is written whole before the process exits, or the
/// process does not report success.
#[test]
#[ignore = "audit P1 finding P1-04-3, documented and not fixed: rmcp writes answers for a fixed 5 s after stdin EOF; contract 7.4 and docs/GUIDE.md tell clients to keep reading"]
fn stdio_eof_with_a_slow_reader_still_gets_whole_answers() {
    let (_tmp, root) = new_root("");
    let vault = root.join("vaults/person/alex");
    std::fs::create_dir_all(&vault).unwrap();
    let mut big = String::from("# Big\n\n## Observations\n\n");
    for i in 0..4000 {
        big.push_str(&format!(
            "- [fact] line {i} of a long note, padded to make the answer large\n"
        ));
    }
    std::fs::write(vault.join("big.md"), big).unwrap();
    // The index is built before the server starts: a call made while a first index
    // pass builds it can fail with a short `internal` error, which is not this case.
    assert!(lease_is_free(&root), "exograph sync builds the index");

    let mut child = Command::new(bin())
        .args(["serve", "--root"])
        .arg(&root)
        .args(["--as", "agent:bot-a", "--for", "person:alex"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("start exograph serve");
    let _err = lines_of(child.stderr.take().unwrap());
    let mut stdin = child.stdin.take().unwrap();
    let mut stdout = BufReader::new(child.stdout.take().unwrap());
    let mut send = |message: Value| {
        writeln!(stdin, "{message}").unwrap();
        stdin.flush().unwrap();
    };
    send(
        json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "audit-p1-04", "version": "1"}}}),
    );
    let mut first = String::new();
    stdout.read_line(&mut first).unwrap();
    assert!(first.contains("\"id\":1"), "{first}");
    send(json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
    // One line of the note is asked for, and its answer read, until the server answers
    // it with the note, so that the large read below is answered with the note too.
    let deadline = Instant::now() + PATIENCE;
    for id in 100.. {
        assert!(
            Instant::now() < deadline,
            "the server never answered a read"
        );
        send(
            json!({"jsonrpc": "2.0", "id": id, "method": "tools/call", "params": {
            "name": "read", "arguments": {"note": "big.md", "max_lines": 1}}}),
        );
        let mut line = String::new();
        stdout.read_line(&mut line).unwrap();
        let answer: Value = serde_json::from_str(&line).unwrap();
        if answer["result"]["isError"] == false {
            break;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    send(
        json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": "read", "arguments": {"note": "big.md", "max_lines": 2000}}}),
    );
    drop(send);
    drop(stdin);
    // The slow reader: standard output is not read for ten seconds.
    std::thread::sleep(Duration::from_secs(10));
    let mut rest = Vec::new();
    stdout.read_to_end(&mut rest).unwrap();
    let (status, _) = wait_end(&mut child, "stdin EOF, slow reader");
    let text = String::from_utf8_lossy(&rest);
    let whole = text
        .lines()
        .filter_map(|l| serde_json::from_str::<Value>(l).ok())
        .any(|m| m["id"] == 2);
    eprintln!(
        "stdin EOF, slow reader: {}; {} bytes after the handshake, ending in a newline: {}; \
         a whole answer to the read: {whole}",
        ended(status),
        rest.len(),
        rest.ends_with(b"\n")
    );
    assert!(
        whole || !status.success(),
        "the server reported success after writing {} bytes of an answer it did not finish",
        rest.len()
    );
}

// ---------------------------------------------------------------------------
// HTTP
// ---------------------------------------------------------------------------

/// One `exograph serve --http 127.0.0.1:0`.
struct HttpServer {
    child: Child,
    addr: String,
    _err: Receiver<String>,
}

impl HttpServer {
    fn start(root: &Path) -> HttpServer {
        let mut child = Command::new(bin())
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let err = lines_of(child.stderr.take().unwrap());
        let line = line_where(&err, "the listening address", |l| {
            l.contains(" over HTTP at http://")
        });
        let addr = line
            .split(" over HTTP at http://")
            .nth(1)
            .unwrap()
            .trim_end_matches("/mcp")
            .to_string();
        HttpServer {
            child,
            addr,
            _err: err,
        }
    }

    /// One POST to /mcp on a connection of its own; the session header and the body,
    /// read until it holds the JSON-RPC message with `id` (or to its end without one).
    fn post(
        &self,
        headers: &[(&str, &str)],
        body: &Value,
        id: Option<u64>,
    ) -> (Option<String>, String) {
        let body = body.to_string();
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(PATIENCE)).unwrap();
        let mut head = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n\
             Content-Type: application/json\r\nAccept: application/json, text/event-stream\r\n",
            self.addr,
            body.len()
        );
        for (name, value) in headers {
            head.push_str(&format!("{name}: {value}\r\n"));
        }
        head.push_str("\r\n");
        stream.write_all(head.as_bytes()).unwrap();
        stream.write_all(body.as_bytes()).unwrap();
        let mut reader = BufReader::new(stream);
        let mut session = None;
        let mut chunked = false;
        let mut line = String::new();
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            if let Some((name, value)) = l.split_once(':') {
                let name = name.to_ascii_lowercase();
                if name == "mcp-session-id" {
                    session = Some(value.trim().to_string());
                }
                if name == "transfer-encoding" && value.trim().eq_ignore_ascii_case("chunked") {
                    chunked = true;
                }
            }
        }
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
                if id.is_some_and(|id| message_with_id(&text, id).is_some()) {
                    break;
                }
            }
        } else {
            let _ = reader.read_to_string(&mut text);
        }
        (session, text)
    }
}

impl Drop for HttpServer {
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

/// A token for agent bot-a acting for alex, from `exograph credential issue`.
fn token(root: &Path) -> String {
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
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    issued["token"].as_str().unwrap().to_string()
}

/// Opens an MCP session over HTTP and makes one write; the write's id.
fn hosted_write(server: &HttpServer, token: &str, note: &str) -> String {
    let auth = format!("Bearer {token}");
    let (session, body) = server.post(
        &[("Authorization", &auth)],
        &json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "audit-p1-04", "version": "1"}}}),
        Some(1),
    );
    let session = session.unwrap_or_else(|| panic!("no session: {body}"));
    let headers = [
        ("Authorization", auth.as_str()),
        ("Mcp-Session-Id", session.as_str()),
        ("MCP-Protocol-Version", "2025-06-18"),
    ];
    server.post(
        &headers,
        &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        None,
    );
    let (_, body) = server.post(
        &headers,
        &json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "note_append", "arguments": {
                "note": note, "title": "Hosted", "observations": [observation("hosted line")]}}}),
        Some(2),
    );
    let answer = message_with_id(&body, 2).unwrap_or_else(|| panic!("no answer: {body}"));
    assert_eq!(answer["result"]["isError"], false, "{answer}");
    answer["result"]["structuredContent"]["write_id"]
        .as_str()
        .unwrap_or_else(|| panic!("no write id: {answer}"))
        .to_string()
}

/// The messages of every commit of the git repository at `dir`, or `None` when it has
/// no commit.
fn commit_messages(dir: &Path) -> Option<String> {
    let out = Command::new("git")
        .arg("-C")
        .arg(dir)
        .args(["log", "--format=%B"])
        .output()
        .unwrap();
    out.status
        .success()
        .then(|| String::from_utf8_lossy(&out.stdout).into_owned())
}

/// SIGTERM and SIGINT to the hosted server just after a write: the process ends at
/// once, and both lock files are released.
#[test]
fn http_sigterm_and_sigint_end_the_process_and_free_the_locks() {
    for signal in ["TERM", "INT"] {
        let (_tmp, root) = new_root("");
        let token = token(&root);
        let mut server = HttpServer::start(&root);
        hosted_write(&server, &token, "hosted.md");
        send_signal(server.child.id(), signal);
        let (status, took) = wait_end(&mut server.child, signal);
        assert!(lease_is_free(&root), "{signal}");
        assert!(a_write_goes_through(&root, "after.md"), "{signal}");
        eprintln!("http SIG{signal}: {} after {took:?}", ended(status));
    }
}

/// The control for P1-04-2: with `commit_seconds = 1`, a server that keeps running
/// commits the hosted write, naming its id. So the check of the finding below does see
/// a commit when there is one.
#[test]
#[ignore = "audit P1 evidence, slow: waits for a hosted commit tick"]
fn a_running_hosted_server_commits_the_write_within_commit_seconds() {
    let (_tmp, root) = new_root("\n[hosted]\ncommit_seconds = 1\n");
    let token = token(&root);
    let server = HttpServer::start(&root);
    let id = hosted_write(&server, &token, "hosted.md");
    let vault = root.join("vaults/person/alex");
    let deadline = Instant::now() + PATIENCE;
    while !commit_messages(&vault).is_some_and(|m| m.contains(&id)) {
        assert!(Instant::now() < deadline, "no commit names {id}");
        std::thread::sleep(Duration::from_millis(100));
    }
    drop(server);
}

/// P1-04-2: a write the hosted server has acknowledged is still uncommitted after the
/// server is stopped by SIGTERM or SIGINT, and stays so: no process commits it until a
/// hosted server runs on the root again for `commit_seconds` (local mode never commits,
/// contract 7.7). Correct: the server commits pending writes before it exits, as it
/// promises to commit them "at most every `commit_seconds`".
#[test]
#[ignore = "audit P1 evidence, slow: fixed by mcp: end of input, SIGTERM and SIGINT stop a server only after its running calls, and a hosted server commits once more"]
fn a_hosted_write_is_committed_before_the_server_exits_on_a_signal() {
    let mut failures = Vec::new();
    for signal in ["TERM", "INT"] {
        let (_tmp, root) = new_root("\n[hosted]\ncommit_seconds = 30\n");
        let token = token(&root);
        let mut server = HttpServer::start(&root);
        let id = hosted_write(&server, &token, "hosted.md");
        send_signal(server.child.id(), signal);
        let (status, took) = wait_end(&mut server.child, signal);
        // Longer than the server's own shutdown grace, and still well under
        // commit_seconds: nothing is waiting to happen any more.
        std::thread::sleep(Duration::from_secs(4));
        let vault = root.join("vaults/person/alex");
        let messages = commit_messages(&vault);
        let status_lines = Command::new("git")
            .arg("-C")
            .arg(&vault)
            .args(["status", "--porcelain"])
            .output()
            .unwrap();
        let dirty = String::from_utf8_lossy(&status_lines.stdout).into_owned();
        eprintln!(
            "http SIG{signal}: {} after {took:?}; commits: {:?}; uncommitted files: {:?}",
            ended(status),
            messages.as_deref().map(str::trim),
            dirty.lines().collect::<Vec<_>>()
        );
        if !messages.is_some_and(|m| m.contains(&id)) {
            failures.push(format!("SIG{signal}: no commit names write {id}"));
        }
    }
    assert!(failures.is_empty(), "{failures:?}");
}
