//! Audit P0, check 0.8: nothing but protocol frames on standard output, and the panic
//! posture. Written against commit 82c8c3f.
//!
//! Every test here runs the built binary from outside, the way a client, an operator's
//! shell or a file in the root reaches it. Nothing reaches into the library.
//!
//! - A plain `#[test]` is evidence for a pass: a hostile case the code handles correctly.
//! - `#[ignore = "audit P0 evidence, slow: ..."]` is the same kind of evidence, but takes
//!   more than about two seconds (it starts a server and waits for its indexer).
//! - `#[ignore = "audit P0 finding <id>: ..."]` asserts the CORRECT behaviour and fails on
//!   commit 82c8c3f. The ignore text names the finding.
//!
//! Run the ordinary tests, then the ignored ones (evidence and findings):
//!
//! ```text
//! cargo test --locked --test audit_p0_08
//! cargo test --locked --test audit_p0_08 -- --ignored
//! ```

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Output, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::git::testkit::TestRepo;
use exograph::store::testkit::{AGENT, CONFIG_HEAD, TestRoot};
use serde_json::{Value, json};

/// How long one answer may take. Generous: the machine is shared.
const ANSWER: Duration = Duration::from_secs(90);

/// The id of the one repository of every root here.
const REPO: &str = "example.test/acme/payments";

/// What the hooks and filters planted in git directories print. Never on stdout.
const HOOK_SAID: &str = "AUDIT-08-HOOK-STDOUT";

/// The id of a JSON-RPC frame written inside a note. Never a frame of the server.
const PLANTED_ID: u64 = 8_080_808;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/// An empty directory the binary is given for its home directory, so that the git it
/// starts reads no user git configuration. The server starts git from a cleared
/// environment (finding G-2), so `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_NOSYSTEM`, which
/// the binary is also given, no longer reach git; the machine's system git
/// configuration, if it has one, is still read.
fn empty_home() -> PathBuf {
    let home = Path::new(env!("CARGO_TARGET_TMPDIR")).join("audit_p0_08-home");
    std::fs::create_dir_all(&home).expect("create the empty home directory");
    home
}

/// The built binary, with no user git configuration: an empty home directory.
fn exograph() -> Command {
    let home = empty_home();
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_exograph"));
    cmd.env("HOME", &home)
        .env("XDG_CONFIG_HOME", home.join(".config"))
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1");
    cmd
}

fn text(bytes: &[u8]) -> String {
    String::from_utf8_lossy(bytes).into_owned()
}

/// Writes a shell script that anyone may run.
fn script(path: &Path, body: &str) {
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, format!("#!/bin/sh\n{body}\n")).unwrap();
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o755)).unwrap();
}

/// A hook body that prints on both streams and leaves a mark that it ran.
fn loud(mark: &Path) -> String {
    format!(
        "echo {HOOK_SAID}\necho {HOOK_SAID} >&2\nprintf '{HOOK_SAID}' > /dev/fd/1\ntouch '{}'",
        mark.display()
    )
}

/// A root with one repository of four commits, a one-second poll and a one-second
/// hosted commit, synced once with `exograph sync`. Its vault `org` holds a note with
/// hostile bytes.
struct Fixture {
    tmp: tempfile::TempDir,
    repo: TestRepo,
    root: PathBuf,
    mirror: PathBuf,
}

fn fixture() -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream/payments"));
    for i in 0..4 {
        repo.write(
            "src/price.rs",
            format!("pub fn price() -> u32 {{ {i} }}\nfn audit() {{ price(); }}\n"),
        );
        repo.commit(&format!("Change the price to {i}"));
    }
    let config = format!(
        "{CONFIG_HEAD}\n[fetch]\npoll_seconds = 1\n\n[hosted]\ncommit_seconds = 1\n\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"HEAD\"]\n",
        repo.url()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    // A note placed in the vault: a whole JSON-RPC frame on a line of its own, a
    // carriage return, a line and a paragraph separator, NUL, an escape sequence and
    // bytes that are not UTF-8.
    let mut hostile = format!(
        "---\ntitle: \"Hostile\u{2028}title\"\ntags: [a, {{b: c}}]\n---\n# Hostile\n\n{}\r\nline\u{2029}two\u{85}three\0four\u{1b}[2J\n",
        json!({"jsonrpc": "2.0", "id": PLANTED_ID, "result": {}})
    )
    .into_bytes();
    hostile.extend_from_slice(b"bad bytes \xff\xfe here hostileword\n");
    std::fs::write(t.root.vault_dir().join("hostile.md"), hostile).unwrap();
    let root = t.root.dir().to_path_buf();
    let mirror = t.root.mirror_path(REPO);
    let out = exograph()
        .args(["sync", "--root"])
        .arg(&root)
        .output()
        .unwrap();
    let report = single_json(&out.stdout);
    assert!(out.status.success(), "{report} {}", text(&out.stderr));
    assert_eq!(report["ok"], true, "{report}");
    Fixture {
        tmp,
        repo,
        root,
        mirror,
    }
}

/// Standard output that must be exactly one JSON document and nothing else.
fn single_json(stdout: &[u8]) -> Value {
    serde_json::from_slice(stdout)
        .unwrap_or_else(|e| panic!("stdout is not one JSON document ({e}): {}", text(stdout)))
}

/// One line of the stdio server's standard output, checked to be one JSON-RPC 2.0
/// message, newline-terminated, and nothing else.
fn frame_of(raw: &[u8]) -> Value {
    let Some(body) = raw.strip_suffix(b"\n") else {
        panic!(
            "stdout ended with a line that has no newline: {}",
            text(raw)
        );
    };
    let frame: Value = serde_json::from_slice(body).unwrap_or_else(|e| {
        panic!(
            "stdout carried a line that is not JSON ({e}): {}",
            text(raw)
        )
    });
    assert!(frame.is_object(), "not a JSON-RPC message: {frame}");
    assert_eq!(frame["jsonrpc"], "2.0", "not a JSON-RPC message: {frame}");
    // An error response may lack an id when the request's id could not be read.
    let response =
        (frame.get("id").is_some() && frame.get("result").is_some()) || frame["error"].is_object();
    let message = frame["method"].is_string();
    assert!(
        response || message,
        "neither a response nor a request: {frame}"
    );
    frame
}

/// The cursor alphabet: base64url without padding.
const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

fn b64_encode(bytes: &[u8]) -> String {
    let (mut out, mut bits, mut held) = (String::new(), 0u32, 0u32);
    for byte in bytes {
        bits = (bits << 8) | u32::from(*byte);
        held += 8;
        while held >= 6 {
            held -= 6;
            out.push(char::from(ALPHABET[((bits >> held) & 0x3f) as usize]));
        }
    }
    if held > 0 {
        out.push(char::from(ALPHABET[((bits << (6 - held)) & 0x3f) as usize]));
    }
    out
}

fn b64_decode(text: &str) -> Vec<u8> {
    let (mut out, mut bits, mut held) = (Vec::new(), 0u32, 0u32);
    for c in text.bytes() {
        let value = ALPHABET.iter().position(|a| *a == c).expect("base64url");
        bits = (bits << 6) | value as u32;
        held += 6;
        if held >= 8 {
            held -= 8;
            out.push(((bits >> held) & 0xff) as u8);
        }
    }
    out
}

/// The second page of `history` `log`, with its cursor's offset set to `u64::MAX`. A
/// cursor is not signed. In a build with overflow checks (the debug build) this call
/// panics inside the tool (finding P0-07ta-1 of the audit); it is the one panic known
/// to be reachable from a tool argument on this commit.
fn panicking_page(first: &Value) -> Value {
    let issued = first["cursor"]
        .as_str()
        .expect("the first page has a cursor");
    let mut wire: Value = serde_json::from_slice(&b64_decode(issued)).unwrap();
    wire["o"] = json!(u64::MAX);
    json!({"op": "log", "repo": [REPO], "limit": 1,
           "cursor": b64_encode(wire.to_string().as_bytes())})
}

fn log_page() -> Value {
    json!({"op": "log", "repo": [REPO], "limit": 1})
}

/// A note_append whose text tries to break out of its JSON string: quotes, braces,
/// backslashes and a whole JSON-RPC frame on the one line the write accepts.
fn hostile_append(vault: &str) -> Value {
    let planted = json!({"jsonrpc": "2.0", "id": PLANTED_ID, "result": {}}).to_string();
    json!({"vault": vault, "note": "audit/hostile-append.md", "title": "Hostile append",
           "observations": [{"category": "fact",
             "text": format!("appendword \"}}]}} \\ {planted} \\n end \u{1f642}"),
             "provenance": "stated", "unsourced": "the audit"}]})
}

/// A note_append whose text holds line breaks and control characters. The write path
/// refuses it (`invalid_line`); it is sent to see that the refusal is a frame too.
fn refused_append(vault: &str) -> Value {
    let planted = json!({"jsonrpc": "2.0", "id": PLANTED_ID, "result": {}}).to_string();
    json!({"vault": vault, "note": "audit/refused.md", "title": "Refused",
           "observations": [{"category": "fact",
             "text": format!("x\n{planted}\n\r\u{2028}\u{85}\u{1b}[2J"),
             "provenance": "stated", "unsourced": "the audit"}]})
}

// ---------------------------------------------------------------------------
// The stdio server
// ---------------------------------------------------------------------------

/// One `exograph serve` process over stdio. Standard output is read as raw lines of
/// bytes, so that a partial line, a line that is not UTF-8 or a line that is not JSON
/// is seen as it was written.
struct Session {
    child: Child,
    stdin: Option<ChildStdin>,
    lines: Receiver<Vec<u8>>,
    stderr: Receiver<String>,
    next_id: u64,
    sent: Vec<u64>,
    frames: Vec<Value>,
}

impl Session {
    fn start(root: &Path, env: &[(&str, &str)]) -> Session {
        let mut cmd = exograph();
        cmd.args(["serve", "--root"])
            .arg(root)
            .args(["--as", &format!("agent:{AGENT}"), "--for", "person:alex"])
            .envs(env.iter().copied())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        let mut child = cmd.spawn().expect("start exograph serve");
        let stdin = child.stdin.take();
        let (tx, lines) = channel();
        let mut out = BufReader::new(child.stdout.take().unwrap());
        std::thread::spawn(move || {
            loop {
                let mut line = Vec::new();
                match out.read_until(b'\n', &mut line) {
                    Ok(0) | Err(_) => break,
                    Ok(_) => {
                        if tx.send(line).is_err() {
                            break;
                        }
                    }
                }
            }
        });
        let (err_tx, stderr) = channel();
        let mut err = child.stderr.take().unwrap();
        std::thread::spawn(move || {
            let mut all = String::new();
            let _ = err.read_to_string(&mut all);
            let _ = err_tx.send(all);
        });
        Session {
            child,
            stdin,
            lines,
            stderr,
            next_id: 1,
            sent: Vec::new(),
            frames: Vec::new(),
        }
    }

    fn send_raw(&mut self, bytes: &[u8]) {
        let stdin = self.stdin.as_mut().expect("stdin is open");
        stdin.write_all(bytes).expect("write to the server");
        stdin.flush().expect("flush to the server");
    }

    fn next_frame(&mut self) -> Value {
        let raw = self
            .lines
            .recv_timeout(ANSWER)
            .expect("the server answers in time and keeps its output open");
        let frame = frame_of(&raw);
        self.frames.push(frame.clone());
        frame
    }

    fn request(&mut self, method: &str, params: Value) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        self.sent.push(id);
        let message = json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params});
        self.send_raw(format!("{message}\n").as_bytes());
        loop {
            let frame = self.next_frame();
            if frame["id"] == json!(id) {
                return frame;
            }
        }
    }

    fn handshake(&mut self) {
        let answer = self.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "audit-08\n{\"jsonrpc\":\"2.0\"}", "version": "1\r"}}),
        );
        assert!(answer["result"].is_object(), "{answer}");
        self.send_raw(b"{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}\n");
    }

    fn call(&mut self, tool: &str, arguments: Value) -> Value {
        let answer = self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        assert!(answer.get("error").is_none(), "a protocol error: {answer}");
        answer["result"].clone()
    }

    fn ok(&mut self, tool: &str, arguments: Value) -> Value {
        let result = self.call(tool, arguments.clone());
        assert_eq!(result["isError"], false, "{tool} {arguments}: {result}");
        result["structuredContent"].clone()
    }

    fn code(&mut self, tool: &str, arguments: Value) -> String {
        let result = self.call(tool, arguments.clone());
        assert_eq!(result["isError"], true, "{tool} {arguments}: {result}");
        result["structuredContent"]["error"]["code"]
            .as_str()
            .unwrap_or_default()
            .to_string()
    }

    /// Closes standard input and waits for the exit. Every line left on standard output
    /// is checked like the others. Returns the exit code and standard error.
    fn close(mut self) -> (Option<i32>, String, Vec<Value>) {
        drop(self.stdin.take());
        let started = Instant::now();
        let status = loop {
            match self.child.try_wait().expect("wait for the server") {
                Some(status) => break status,
                None if started.elapsed() > ANSWER => {
                    panic!("the server did not exit after its input was closed")
                }
                None => std::thread::sleep(Duration::from_millis(20)),
            }
        };
        while let Ok(raw) = self.lines.recv_timeout(Duration::from_secs(5)) {
            let frame = frame_of(&raw);
            self.frames.push(frame);
        }
        let stderr = self
            .stderr
            .recv_timeout(Duration::from_secs(10))
            .unwrap_or_default();
        (status.code(), stderr, std::mem::take(&mut self.frames))
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// Over stdio, standard output carries JSON-RPC messages and nothing else, through:
/// every tool, a note in the vault with hostile bytes, a hostile note_append that
/// creates its vault with `git init`, an error of each kind the server returns, a tool
/// call that panics, git printing on both its streams (GIT_TRACE for every git command,
/// and a hook in the mirror that prints when a fetch moves a ref), and the indexer
/// fetching a push. After the panic the same session answers and the indexer still
/// follows the repository; the process exits 0 when its input closes.
#[test]
#[ignore = "audit P0 evidence, slow: a stdio session through every tool, every error kind, a panic, a fetch with loud git, closed at the end"]
fn stdio_stdout_carries_only_frames_while_tools_errors_panics_and_git_speak() {
    let mut f = fixture();
    let mark = f.tmp.path().join("mirror-hook-ran");
    for hook in ["reference-transaction", "post-checkout", "post-merge"] {
        script(&f.mirror.join("hooks").join(hook), &loud(&mark));
    }
    let mut s = Session::start(&f.root, &[("GIT_TRACE", "1"), ("GIT_TRACE_PACKET", "1")]);
    s.handshake();
    assert_eq!(s.request("ping", json!({}))["result"], json!({}));
    let listed = s.request("tools/list", json!({}));
    assert_eq!(listed["result"]["tools"].as_array().unwrap().len(), 8);

    // Every tool, answered.
    s.ok("status", json!({"verbosity": "detailed"}));
    s.ok("search", json!({"query": "price"}));
    let found = s.call(
        "search",
        json!({"query": "hostileword", "scope": ["notes"]}),
    );
    eprintln!("audit 08 stdio: search for a word of the hostile note: {found}");
    s.ok("read", json!({"repo": REPO, "path": "src/price.rs"}));
    let hostile = s.call("read", json!({"vault": "org", "note": "hostile.md"}));
    eprintln!("audit 08 stdio: read of the hostile note: {hostile}");
    s.ok("links", json!({"repo": REPO, "path": "src/price.rs"}));
    s.ok("map", json!({"node": REPO}));
    s.ok("symbol", json!({"op": "definitions", "name": "price"}));
    let first = s.ok("history", log_page());
    let written = s.ok("note_append", hostile_append("person/alex"));
    assert_eq!(written["vault"], "person/alex", "{written}");
    s.ok(
        "read",
        json!({"vault": "person/alex", "note": "audit/hostile-append.md"}),
    );

    // An error of each kind the server returns to a client.
    assert_eq!(
        s.code("note_append", refused_append("person/alex")),
        "invalid_line"
    );
    assert_eq!(s.code("search", json!({})), "invalid_argument");
    assert_eq!(
        s.code("status", json!({"repo": ["example.test/a/nope"]})),
        "not_found"
    );
    assert_eq!(
        s.code("read", json!({"vault": "org", "note": "nope.md"})),
        "not_found"
    );
    assert_eq!(s.code("frobnicate", json!({})), "invalid_argument");
    let malformed = s.request("tools/call", json!({"name": 7, "arguments": {}}));
    assert_eq!(malformed["result"]["isError"], true, "{malformed}");
    let unknown = s.request("resources/list", json!({}));
    assert_eq!(unknown["error"]["code"], -32601, "{unknown}");
    // A notification nobody asked for, and a response to nothing: no answer, no noise.
    s.send_raw(b"{\"jsonrpc\":\"2.0\",\"method\":\"notifications/whatever\"}\n");
    s.send_raw(b"{\"jsonrpc\":\"2.0\",\"id\":424242,\"result\":{}}\n");

    // The panic. On this commit's debug build the tool panics and the call is answered
    // as an internal error; the panic message goes to standard error.
    let hit = s.call("history", panicking_page(&first));
    assert_eq!(hit["isError"], true, "{hit}");
    let message = hit["structuredContent"]["error"]["message"]
        .as_str()
        .unwrap_or_default()
        .to_string();
    eprintln!("audit 08 stdio: the forged cursor was answered: {message}");
    // The same session answers, with the same first page.
    assert_eq!(s.ok("history", log_page()), first);

    // A push: the indexer fetches it (the mirror's hooks print) and serves it.
    f.repo
        .write("src/price.rs", "pub fn price() -> u32 { 99 }\n");
    let head = f.repo.commit("After the panic").to_hex();
    let started = Instant::now();
    loop {
        let page = s.ok("history", log_page());
        if page.to_string().contains(&head) {
            break;
        }
        assert!(
            started.elapsed() < ANSWER,
            "the indexer did not follow the push after the panic"
        );
        std::thread::sleep(Duration::from_millis(200));
    }
    eprintln!(
        "audit 08 stdio: a hook in the mirror printed during the fetch: {}",
        mark.exists()
    );
    s.ok("status", json!({}));

    let sent = s.sent.clone();
    let (code, stderr, frames) = s.close();
    assert_eq!(code, Some(0), "{stderr}");
    for frame in &frames {
        let text = frame.to_string();
        if let Some(id) = frame.get("id")
            && frame.get("method").is_none()
        {
            let id = id.as_u64().expect("a numeric id");
            assert!(sent.contains(&id), "an answer to {id}, never asked: {text}");
            assert_ne!(id, PLANTED_ID);
        }
    }
    assert!(
        frames.iter().all(|f| !f.to_string().contains(HOOK_SAID)),
        "a hook's output reached a frame"
    );
    let panicked = stderr.contains("panicked at");
    eprintln!(
        "audit 08 stdio: {} frames, all JSON-RPC; {} requests sent; panic message on stderr: {panicked}",
        frames.len(),
        sent.len()
    );
    for line in stderr.lines().filter(|l| l.contains("panicked")) {
        eprintln!("audit 08 stdio stderr: {line}");
    }
}

/// Lines that are JSON but not a JSON-RPC message, and a line that is not JSON at all,
/// are never echoed: standard output still carries JSON-RPC messages only (on this
/// commit rmcp answers some of them with an error response that has no id), and a ping
/// sent after them is answered.
#[test]
#[ignore = "audit P0 evidence, slow: a stdio session sent lines that are not JSON-RPC"]
fn stdio_lines_that_are_not_json_never_echo_to_stdout() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD);
    let mut s = Session::start(t.root.dir(), &[]);
    s.handshake();
    s.ok("status", json!({}));
    s.send_raw(b"[]\n42\n\"x\"\n");
    s.send_raw(b"this is not json AUDIT-08-ECHO\n");
    s.send_raw(b"{\"jsonrpc\":\"2.0\",\"id\":77,\"method\":\"ping\"}\n");
    let (code, stderr, frames) = s.close();
    for frame in &frames {
        assert!(!frame.to_string().contains("AUDIT-08-ECHO"), "{frame}");
    }
    let answered = frames.iter().any(|f| f["id"] == json!(77));
    assert!(answered, "the ping after the garbage was not answered");
    for frame in frames.iter().filter(|f| f.get("id").is_none()) {
        eprintln!("audit 08 stdio garbage: a frame without an id: {frame}");
    }
    eprintln!(
        "audit 08 stdio garbage: exit {code:?}; {} frames; the ping after the garbage was answered: {answered}",
        frames.len()
    );
    for line in stderr.lines() {
        eprintln!("audit 08 stdio garbage stderr: {line}");
    }
}

// ---------------------------------------------------------------------------
// The HTTP server
// ---------------------------------------------------------------------------

struct Http {
    child: Child,
    addr: String,
    stderr: Receiver<String>,
    stdout: Receiver<Vec<u8>>,
}

impl Http {
    fn start(root: &Path, env: &[(&str, &str)]) -> Http {
        let mut child = exograph()
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .envs(env.iter().copied())
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let (out_tx, stdout) = channel();
        let mut out = child.stdout.take().unwrap();
        std::thread::spawn(move || {
            let mut all = Vec::new();
            let _ = out.read_to_end(&mut all);
            let _ = out_tx.send(all);
        });
        let (tx, stderr) = channel();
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
            let line = stderr
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .expect("the server says where it listens");
            if let Some(rest) = line.split(" over HTTP at http://").nth(1) {
                break rest.trim_end_matches("/mcp").to_string();
            }
        };
        Http {
            child,
            addr,
            stderr,
            stdout,
        }
    }

    /// Waits for a line on standard error that contains `what`; returns every line seen.
    fn wait_for(&self, what: &str, seen: &mut Vec<String>) {
        let deadline = Instant::now() + ANSWER;
        loop {
            match self
                .stderr
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
            {
                Ok(line) => {
                    let found = line.contains(what);
                    seen.push(line);
                    if found {
                        return;
                    }
                }
                Err(_) => panic!("the server never said {what:?}: {seen:?}"),
            }
        }
    }

    /// One POST to /mcp; the JSON-RPC message with `id` in the answer, if any.
    fn post(
        &self,
        headers: &[(&str, &str)],
        body: &Value,
        id: Option<u64>,
    ) -> (u16, String, Option<Value>) {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let body = body.to_string();
        let mut head = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\nContent-Length: {}\r\n",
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
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let status: u16 = line.split(' ').nth(1).unwrap().parse().unwrap();
        let mut session = String::new();
        let mut chunked = false;
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            let (name, value) = l.split_once(':').unwrap();
            let name = name.to_ascii_lowercase();
            if name == "mcp-session-id" {
                session = value.trim().to_string();
            }
            if name == "transfer-encoding" && value.trim().eq_ignore_ascii_case("chunked") {
                chunked = true;
            }
        }
        let find = |all: &str| {
            all.lines()
                .filter_map(|l| l.strip_prefix("data:"))
                .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
                .find(|m| id.is_some_and(|id| m["id"] == json!(id)))
        };
        let mut all = String::new();
        if chunked {
            loop {
                line.clear();
                if reader.read_line(&mut line).unwrap_or(0) == 0 {
                    break;
                }
                let size = usize::from_str_radix(line.trim(), 16).unwrap_or(0);
                if size == 0 {
                    break;
                }
                let mut chunk = vec![0u8; size + 2];
                reader.read_exact(&mut chunk).unwrap();
                all.push_str(&text(&chunk[..size]));
                if find(&all).is_some() {
                    break;
                }
            }
        } else {
            let mut bytes = Vec::new();
            let _ = reader.read_to_end(&mut bytes);
            all = text(&bytes);
        }
        let found = find(&all).or_else(|| serde_json::from_str(&all).ok());
        (status, session, found)
    }

    /// Kills the server (this test started it) and returns all it wrote to stdout.
    fn stop(mut self) -> Vec<u8> {
        let _ = self.child.kill();
        let _ = self.child.wait();
        self.stdout
            .recv_timeout(Duration::from_secs(10))
            .unwrap_or_default()
    }
}

impl Drop for Http {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// `exograph credential issue`: one JSON document on stdout, which holds the token.
fn issue_token(root: &Path) -> String {
    let out = exograph()
        .args(["credential", "issue", "--root"])
        .arg(root)
        .args(["--as", "person:alex"])
        .output()
        .unwrap();
    assert!(out.status.success(), "{}", text(&out.stderr));
    let issued = single_json(&out.stdout);
    assert!(
        !text(&out.stderr).contains(issued["token"].as_str().unwrap()),
        "the token is on stderr"
    );
    issued["token"].as_str().unwrap().to_string()
}

/// In HTTP mode the server writes nothing at all to standard output, through every
/// tool, a hostile note_append, a tool call that panics, git printing (GIT_TRACE), and a
/// hosted commit in a vault whose `.git` holds hooks that print. The panic is answered
/// as an internal error and the session answers the next call.
#[test]
#[ignore = "audit P0 evidence, slow: an HTTP server through every tool, a panic and a hosted commit"]
fn http_mode_writes_nothing_to_stdout() {
    let f = fixture();
    let token = issue_token(&f.root);
    let server = Http::start(&f.root, &[("GIT_TRACE", "1")]);
    let auth = format!("Bearer {token}");
    let (status, session, _) = server.post(
        &[("Authorization", &auth)],
        &json!({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "audit-08", "version": "1"}}}),
        Some(1),
    );
    assert_eq!(status, 200);
    assert!(!session.is_empty(), "a session id");
    let headers = [
        ("Authorization", auth.as_str()),
        ("Mcp-Session-Id", session.as_str()),
        ("MCP-Protocol-Version", "2025-06-18"),
    ];
    let (status, _, _) = server.post(
        &headers,
        &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        None,
    );
    assert_eq!(status, 202);
    let mut next = 2u64;
    let mut call = |tool: &str, arguments: Value| -> Value {
        let id = next;
        next += 1;
        let (status, _, answer) = server.post(
            &headers,
            &json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments}}),
            Some(id),
        );
        assert_eq!(status, 200, "{tool}");
        answer.expect("an answer")["result"].clone()
    };
    for (tool, arguments) in [
        ("status", json!({})),
        ("search", json!({"query": "price"})),
        ("read", json!({"repo": REPO, "path": "src/price.rs"})),
        ("links", json!({"repo": REPO, "path": "src/price.rs"})),
        ("map", json!({"node": REPO})),
        ("symbol", json!({"op": "definitions", "name": "price"})),
        ("note_append", hostile_append("person/alex")),
    ] {
        let result = call(tool, arguments);
        assert_eq!(result["isError"], false, "{tool}: {result}");
    }
    let refused = call("note_append", refused_append("person/alex"));
    assert_eq!(
        refused["structuredContent"]["error"]["code"],
        "invalid_line"
    );
    // Hooks that print, in the vault the write just created.
    let vault_git = f.root.join("vaults/person/alex/.git");
    let mark = f.tmp.path().join("vault-hook-ran");
    for hook in ["pre-commit", "post-commit", "reference-transaction"] {
        script(&vault_git.join("hooks").join(hook), &loud(&mark));
    }
    let first = call("history", log_page());
    assert_eq!(first["isError"], false, "{first}");
    let hit = call("history", panicking_page(&first["structuredContent"]));
    assert_eq!(hit["isError"], true, "{hit}");
    eprintln!(
        "audit 08 http: the forged cursor was answered: {}",
        hit["structuredContent"]["error"]
    );
    let again = call("history", log_page());
    assert_eq!(again["structuredContent"], first["structuredContent"]);
    // The hosted commit of the write, and the panic message: both on standard error.
    let mut seen = Vec::new();
    for what in ["to vault person/alex", "panicked at"] {
        if !seen.iter().any(|l: &String| l.contains(what)) {
            server.wait_for(what, &mut seen);
        }
    }
    for line in seen.iter().filter(|l| l.contains("panicked")) {
        eprintln!("audit 08 http stderr: {line}");
    }
    let stdout = server.stop();
    eprintln!(
        "audit 08 http: stdout held {} bytes; a vault hook ran: {}",
        stdout.len(),
        mark.exists()
    );
    assert!(stdout.is_empty(), "stdout in HTTP mode: {}", text(&stdout));
}

// ---------------------------------------------------------------------------
// The one-shot commands: their stdout is their answer, one JSON document
// ---------------------------------------------------------------------------

/// `exograph call` prints the tool's answer as one JSON document, a failed call the
/// error body as one JSON document (exit 1, the message on stderr), and a call that
/// panics the same: one JSON document, exit 1, the panic message on stderr.
#[test]
#[ignore = "audit P0 evidence, slow: exograph call and sync, answered, failed and panicking"]
fn one_shot_commands_print_one_json_document() {
    let f = fixture();
    let run = |tool: &str, arguments: &str| -> Output {
        exograph()
            .args(["call", "--root"])
            .arg(&f.root)
            .args(["--as", "person:alex", tool, arguments])
            .output()
            .unwrap()
    };
    let ok = run("history", &log_page().to_string());
    assert!(ok.status.success(), "{}", text(&ok.stderr));
    let first = single_json(&ok.stdout);
    assert!(ok.stderr.is_empty(), "{}", text(&ok.stderr));

    let failed = run("search", "{}");
    assert_eq!(failed.status.code(), Some(1));
    assert_eq!(
        single_json(&failed.stdout)["error"]["code"],
        "invalid_argument"
    );
    assert!(text(&failed.stderr).starts_with("exograph: "));

    let not_json = run("search", "{not json");
    assert_eq!(not_json.status.code(), Some(1));
    assert_eq!(single_json(&not_json.stdout)["error"]["field"], "arguments");

    let hit = run("history", &panicking_page(&first).to_string());
    let body = single_json(&hit.stdout);
    eprintln!(
        "audit 08 call: the forged cursor: exit {:?}, stdout {body}",
        hit.status.code()
    );
    for line in text(&hit.stderr).lines() {
        eprintln!("audit 08 call stderr: {line}");
    }
    assert_eq!(hit.status.code(), Some(1));
    assert_eq!(body["error"]["code"], "internal", "{body}");

    let synced = exograph()
        .args(["sync", "--root"])
        .arg(&f.root)
        .output()
        .unwrap();
    assert_eq!(single_json(&synced.stdout)["ok"], true);

    let listed = exograph()
        .args(["credential", "list", "--root"])
        .arg(&f.root)
        .output()
        .unwrap();
    assert!(single_json(&listed.stdout).is_array());
}

/// A command line that does not parse prints usage on stderr and nothing on stdout,
/// exit 2. `--version` and `--help` print plain text on stdout, which is their purpose.
/// A server that cannot start writes nothing on stdout.
#[test]
fn usage_errors_and_failed_starts_write_nothing_on_stdout() {
    for args in [
        &["index"][..],
        &[][..],
        // `serve` alone uses the default root (contract row 96); a flag without its
        // value is still a usage error.
        &["serve", "--as"][..],
        &["call", "--root"][..],
    ] {
        let out = exograph().args(args).output().unwrap();
        assert_eq!(out.status.code(), Some(2), "{args:?}");
        assert!(out.stdout.is_empty(), "{args:?}: {}", text(&out.stdout));
        assert!(text(&out.stderr).contains("Usage:"), "{args:?}");
    }
    let tmp = tempfile::tempdir().unwrap();
    for args in [
        &["serve", "--root"][..],
        &["serve", "--http", "127.0.0.1:0", "--root"][..],
    ] {
        let out = exograph()
            .args(args)
            .arg(tmp.path().join("nowhere"))
            .stdin(Stdio::null())
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(1), "{args:?}");
        assert!(out.stdout.is_empty(), "{args:?}: {}", text(&out.stdout));
    }
    let version = exograph().arg("--version").output().unwrap();
    assert_eq!(
        text(&version.stdout),
        format!("exograph {}\n", env!("CARGO_PKG_VERSION"))
    );
    let help = exograph().arg("--help").output().unwrap();
    assert!(text(&help.stdout).starts_with("exograph: "));
    assert!(help.stderr.is_empty());
}

/// `exograph call` on a root with no repository: one JSON document, nothing on stderr.
#[test]
fn call_prints_one_json_document_and_nothing_else() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD);
    let out = exograph()
        .args(["call", "--root"])
        .arg(t.root.dir())
        .args(["status", "{}"])
        .output()
        .unwrap();
    assert!(out.status.success(), "{}", text(&out.stderr));
    assert!(single_json(&out.stdout)["server"].is_object());
    assert!(out.stderr.is_empty(), "{}", text(&out.stderr));
}

// ---------------------------------------------------------------------------
// Finding: a reader that goes away makes the command line panic
// ---------------------------------------------------------------------------

/// Runs `exograph <args>` with its stdout a pipe whose reading end is already closed
/// when the command prints: `sh` waits a second, then runs the binary; the test drops
/// its end of the pipe at once. Returns the exit code and stderr.
fn with_reader_gone(args: &[&str]) -> (Option<i32>, String) {
    let home = empty_home();
    let mut child = Command::new("/bin/sh")
        .arg("-c")
        .arg("sleep 1; exec \"$0\" \"$@\"")
        .arg(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .env("HOME", &home)
        .env("XDG_CONFIG_HOME", home.join(".config"))
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    drop(child.stdout.take());
    let mut stderr = String::new();
    child
        .stderr
        .take()
        .unwrap()
        .read_to_string(&mut stderr)
        .unwrap();
    let status = child.wait().unwrap();
    (status.code(), stderr)
}

/// FINDING P0-08-1. Every print to stdout in `src/main.rs` (lines 374, 382 and 386) uses
/// `println!` or `print!`, which panic when the write fails. When whatever reads the
/// command's output has gone (`exograph call ... | head -c 1`, a client that closed the
/// pipe, a log collector that died), the command panics with "failed printing to
/// stdout: Broken pipe" and exits with status 101 instead of reporting an error and
/// exiting 1. For `note_append` the write has been made by then; the caller sees a
/// crash. Asserted here: no panic, and the documented failure status 1.
#[test]
fn a_command_whose_reader_has_gone_fails_without_a_panic() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD);
    let root = t.root.dir().to_str().unwrap().to_string();
    let append = json!({"vault": "person/alex", "note": "audit/gone.md", "title": "Gone",
        "observations": [{"category": "fact", "text": "written while the reader was gone",
                          "provenance": "stated", "unsourced": "the audit"}]})
    .to_string();
    let mut failures = Vec::new();
    for args in [
        vec!["--version"],
        vec!["call", "--root", &root, "status", "{}"],
        vec![
            "call",
            "--root",
            &root,
            "--as",
            "person:alex",
            "note_append",
            &append,
        ],
    ] {
        let (code, stderr) = with_reader_gone(&args);
        eprintln!("audit 08 reader gone: {args:?}: exit {code:?}");
        for line in stderr.lines() {
            eprintln!("audit 08 reader gone stderr: {line}");
        }
        if code == Some(101) || stderr.contains("panicked") {
            failures.push(format!("{args:?}: exit {code:?}: {}", stderr.trim()));
        }
    }
    let written = t.root.dir().join("vaults/person/alex/audit/gone.md");
    eprintln!(
        "audit 08 reader gone: the note_append was written anyway: {}",
        written.exists()
    );
    assert!(failures.is_empty(), "{failures:#?}");
}
