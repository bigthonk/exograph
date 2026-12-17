//! Audit P0, check 0.11, run B (tag 11b): the canary-token test, end to end, on commit
//! 82c8c3f.
//!
//! The canary is the bearer token `exograph credential issue` prints once. The tests
//! issue credentials, use them every way a caller can (all eight tools over HTTP, every
//! failure that could be caused, the exchange, the stdio path, the commands, SIGTERM and
//! SIGINT with requests in flight) and then look for the token, and for encodings of
//! any 12 characters of its secret part, in every byte the server and the commands
//! wrote, every HTTP answer, and every file under the root, git objects included.
//!
//! Every test here asserts the correct behaviour. A test marked
//! `#[ignore = "audit P0 finding <id>: ..."]` would be one that fails on this commit;
//! this run produced none. The tests marked `#[ignore = "audit P0 evidence, slow: ..."]`
//! pass and are kept out of the ordinary suite only because they take seconds.
//!
//! ```text
//! cargo test --locked --test audit_p0_11b
//! cargo test --locked --test audit_p0_11b -- --ignored
//! ```
//!
//! A wider run of the same test from outside the crate (more failures, the limiters, a
//! dump of the SQLite files, the argv and environment of every git child, 10,000 timed
//! refusals per kind of wrong token over HTTP) is
//! `docs/audits/2026-12-p0-evidence/11b-canary-run.py`; its results are beside it.
//!
//! The credential id (the twelve hex digits after `exg_`) is not secret (contract 7.4,
//! decision 82): it is in file names, `credential list` and the server's log, and the
//! scanner does not count it. Two places hold a token by design and are checked to be
//! the only ones: the standard output of `credential issue`, and the `200` of
//! `POST /credential/exchange`, sent to the caller that asked. A third answer repeats a
//! token only because the caller put it in the request body itself: the `400` of an
//! exchange whose agent name is not a name quotes that name back to that caller.
#![cfg(unix)]

use std::collections::{BTreeSet, HashMap};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Output, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use exograph::access::credential;
use exograph::git::testkit::TestRepo;
use exograph::store::testkit::TestRoot;
use exograph::util::{hex_decode, hex_encode, now_unix, sha256_hex};
use serde_json::{Value, json};

/// How long a single answer may take. Generous: the machine runs many suites at once.
const ANSWER: Duration = Duration::from_secs(60);
const REPO: &str = "example.test/acme/widgets";
/// `exg_`, twelve hex digits and `_`: what precedes the secret in a token.
const HEAD_LEN: usize = 17;

// ---------------------------------------------------------------------------
// The canary and the scanner
// ---------------------------------------------------------------------------

/// One issued token.
struct Canary {
    name: String,
    token: String,
    id: String,
}

impl Canary {
    fn of(name: &str, issued: &Value) -> Canary {
        let token = issued["token"].as_str().expect("a token").to_string();
        let id = issued["id"].as_str().expect("an id").to_string();
        assert_eq!(token.len(), HEAD_LEN + 64, "exg_<12 hex>_<64 hex>");
        assert_eq!(&token[..HEAD_LEN], format!("exg_{id}_"));
        Canary {
            name: name.to_string(),
            token,
            id,
        }
    }

    fn secret(&self) -> &str {
        &self.token[HEAD_LEN..]
    }

    /// The hex SHA-256 of the token: what the store may hold, and nothing else may.
    fn digest(&self) -> String {
        sha256_hex(self.token.as_bytes())
    }

    /// The token with the character at `at` replaced by another hex digit.
    fn wrong_at(&self, at: usize) -> String {
        let mut bytes = self.token.clone().into_bytes();
        bytes[at] = if bytes[at] == b'0' { b'1' } else { b'0' };
        String::from_utf8(bytes).unwrap()
    }

    /// Every form the scanner looks for: each 12-character window of the token that
    /// holds at least one character of the secret, as it is, in upper case, as hex and
    /// percent-encoded; the base64 of each 9-byte window (12 characters, whatever the
    /// alignment of the text around it); the 32 bytes the secret is the hex of, and
    /// their base64.
    fn forms(&self) -> Vec<(String, Vec<u8>)> {
        let token = self.token.as_bytes();
        let mut forms = Vec::new();
        let mut add = |what: &str, bytes: Vec<u8>| {
            forms.push((format!("{}: {what}", self.name), bytes));
        };
        // A window starting before 6 lies inside `exg_<id>_`, which is not secret.
        for start in 6..=token.len() - 12 {
            let window = &token[start..start + 12];
            add("12 characters", window.to_vec());
            add("12 characters, upper case", window.to_ascii_uppercase());
            add("12 characters, hex", hex_encode(window).into_bytes());
            add(
                "12 characters, percent-encoded",
                window
                    .iter()
                    .flat_map(|b| format!("%{b:02X}").into_bytes())
                    .collect(),
            );
        }
        for start in 9..=token.len() - 9 {
            add("9 bytes, base64", base64(&token[start..start + 9]));
        }
        let raw = hex_decode(self.secret()).expect("the secret is hex");
        add("the secret's 32 bytes, base64", base64(&raw)[..40].to_vec());
        add("the secret's 32 bytes", raw);
        forms
    }
}

/// Standard base64, padded.
fn base64(bytes: &[u8]) -> Vec<u8> {
    const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = Vec::new();
    for chunk in bytes.chunks(3) {
        let b = [
            chunk[0],
            chunk.get(1).copied().unwrap_or(0),
            chunk.get(2).copied().unwrap_or(0),
        ];
        let n = (u32::from(b[0]) << 16) | (u32::from(b[1]) << 8) | u32::from(b[2]);
        for i in 0..4 {
            if i <= chunk.len() {
                out.push(ALPHABET[((n >> (18 - 6 * i)) & 63) as usize]);
            } else {
                out.push(b'=');
            }
        }
    }
    out
}

/// Finds any form of any canary in a run of bytes, in one pass over it.
struct Scanner {
    /// Each form under its first twelve bytes.
    by_head: HashMap<Vec<u8>, Vec<(String, Vec<u8>)>>,
}

impl Scanner {
    fn new(canaries: &[&Canary]) -> Scanner {
        let mut by_head: HashMap<Vec<u8>, Vec<(String, Vec<u8>)>> = HashMap::new();
        for canary in canaries {
            for (what, bytes) in canary.forms() {
                by_head
                    .entry(bytes[..12].to_vec())
                    .or_default()
                    .push((what, bytes));
            }
        }
        Scanner { by_head }
    }

    /// What of the canaries `hay` holds; empty when it holds nothing.
    fn scan(&self, hay: &[u8]) -> BTreeSet<String> {
        let mut found = BTreeSet::new();
        for (at, window) in hay.windows(12).enumerate() {
            if let Some(forms) = self.by_head.get(window) {
                for (what, bytes) in forms {
                    if hay[at..].starts_with(bytes) {
                        found.insert(what.clone());
                    }
                }
            }
        }
        found
    }
}

/// Everything a run produced, each piece under a name that says where it came from.
#[derive(Default)]
struct Evidence {
    pieces: Vec<(String, Vec<u8>)>,
}

impl Evidence {
    fn add(&mut self, place: impl Into<String>, bytes: impl Into<Vec<u8>>) {
        self.pieces.push((place.into(), bytes.into()));
    }

    fn add_output(&mut self, place: &str, out: &Output) {
        self.add(format!("{place}: stdout"), out.stdout.clone());
        self.add(format!("{place}: stderr"), out.stderr.clone());
    }

    /// Every regular file under `dir`, by its bytes and by its name, and the target of
    /// every symbolic link. Links are not followed.
    fn add_tree(&mut self, label: &str, dir: &Path) {
        let mut stack = vec![dir.to_path_buf()];
        while let Some(at) = stack.pop() {
            let Ok(entries) = std::fs::read_dir(&at) else {
                continue;
            };
            for entry in entries.flatten() {
                let path = entry.path();
                let shown = format!(
                    "{label}/{}",
                    path.strip_prefix(dir).unwrap_or(&path).display()
                );
                let Ok(meta) = std::fs::symlink_metadata(&path) else {
                    continue;
                };
                if meta.file_type().is_symlink() {
                    let target = std::fs::read_link(&path).unwrap_or_default();
                    self.add(
                        format!("{shown} (link target)"),
                        target.to_string_lossy().as_bytes(),
                    );
                } else if meta.is_dir() {
                    if path.join("HEAD").is_file() && path.join("objects").is_dir() {
                        self.add_git_objects(&shown, &path);
                    }
                    stack.push(path);
                } else if meta.is_file() {
                    self.add(format!("{shown} (name)"), shown.as_bytes());
                    self.add(shown, std::fs::read(&path).unwrap_or_default());
                }
            }
        }
    }

    /// The content of every object of a git directory, loose or packed, inflated.
    fn add_git_objects(&mut self, shown: &str, git_dir: &Path) {
        let out = Command::new("git")
            .arg("--git-dir")
            .arg(git_dir)
            .args(["cat-file", "--batch-all-objects", "--batch"])
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .output()
            .expect("run git cat-file");
        assert!(out.status.success(), "git cat-file in {shown}");
        self.add(format!("{shown} (every git object)"), out.stdout);
    }

    /// The places where `scanner` finds a canary, with what it found there.
    fn leaks(&self, scanner: &Scanner) -> Vec<String> {
        self.pieces
            .iter()
            .filter_map(|(place, bytes)| {
                let found = scanner.scan(bytes);
                let first = found.iter().next()?;
                Some(format!("{place}: {first} (and {} more)", found.len() - 1))
            })
            .collect()
    }

    /// The places whose bytes contain `needle`.
    fn places_with(&self, needle: &[u8]) -> Vec<&str> {
        self.pieces
            .iter()
            .filter(|(_, bytes)| bytes.windows(needle.len()).any(|w| w == needle))
            .map(|(place, _)| place.as_str())
            .collect()
    }

    fn any_place(&self, part: &str) -> bool {
        self.pieces.iter().any(|(place, _)| place.contains(part))
    }
}

// ---------------------------------------------------------------------------
// The root, the commands and the server
// ---------------------------------------------------------------------------

/// Alice with an assistant of her own, and bob. Hosted writes are committed every second.
fn config(repo: Option<&TestRepo>) -> String {
    let mut config = String::from(
        "schema = 2\norganisation = \"larkspur\"\n\n[hosted]\ncommit_seconds = 1\n\n\
         [people.alice]\n\n[people.bob]\n\n[agents.alice-assistant]\nowner = \"person:alice\"\n",
    );
    if let Some(repo) = repo {
        config.push_str(&format!(
            "\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"HEAD\"]\n",
            repo.url()
        ));
    }
    config
}

/// A root with two notes in `vaults/org`.
fn root(dir: &Path, repo: Option<&TestRepo>) -> PathBuf {
    let t = TestRoot::with_config(dir.join("root"), &config(repo));
    t.write_note(
        "notes/pricing.md",
        "# Pricing\n\nThe price function sets the price. See [[Other]].\n",
    );
    t.write_note("notes/other.md", "# Other\n\nBack to [[Pricing]].\n");
    t.root.dir().to_path_buf()
}

/// Runs the binary with `TMPDIR` set to `tmp`.
fn exograph(tmp: &Path, args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .env("TMPDIR", tmp)
        .output()
        .expect("run exograph")
}

/// `exograph credential issue` under `umask 000`: the printed JSON, token included,
/// and what it wrote to standard error.
fn issue(root: &Path, tmp: &Path, args: &[&str]) -> (Value, Vec<u8>) {
    let out = Command::new("sh")
        .arg("-c")
        .arg("umask 000; exec \"$@\"")
        .arg("sh")
        .arg(env!("CARGO_BIN_EXE_exograph"))
        .args(["credential", "issue", "--root"])
        .arg(root)
        .args(args)
        .env("TMPDIR", tmp)
        .output()
        .expect("run exograph credential issue");
    assert!(
        out.status.success(),
        "issue {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    (
        serde_json::from_slice(&out.stdout).expect("the issue prints JSON"),
        out.stderr,
    )
}

fn mode(path: &Path) -> u32 {
    std::fs::symlink_metadata(path)
        .unwrap_or_else(|e| panic!("{}: {e}", path.display()))
        .permissions()
        .mode()
        & 0o7777
}

/// When to stop reading an answer that stays open: given everything read so far.
type Until<'a> = Option<&'a dyn Fn(&[u8]) -> bool>;

/// A request that must be refused: its label, its path and its extra headers.
type Refused = (&'static str, String, Vec<(String, String)>);

/// Collects everything a child writes to one of its pipes.
fn collect(pipe: impl Read + Send + 'static) -> Arc<Mutex<Vec<u8>>> {
    let all = Arc::new(Mutex::new(Vec::new()));
    let into = all.clone();
    std::thread::spawn(move || {
        let mut pipe = pipe;
        let mut buffer = [0u8; 4096];
        while let Ok(n) = pipe.read(&mut buffer) {
            if n == 0 {
                break;
            }
            into.lock().unwrap().extend_from_slice(&buffer[..n]);
        }
    });
    all
}

/// One `exograph serve --http` process on a port the system picks, with everything it
/// writes and every answer it gives kept.
struct Server {
    child: Child,
    addr: String,
    stdout: Arc<Mutex<Vec<u8>>>,
    stderr: Arc<Mutex<Vec<u8>>>,
    /// Every answer, whole, under the label of its request.
    answers: Mutex<Vec<(String, Vec<u8>)>>,
}

impl Server {
    fn start(root: &Path, tmp: &Path) -> Server {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .env("TMPDIR", tmp)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let stdout = collect(child.stdout.take().unwrap());
        let stderr = collect(child.stderr.take().unwrap());
        let deadline = Instant::now() + ANSWER;
        let addr = loop {
            let said = String::from_utf8_lossy(&stderr.lock().unwrap()).to_string();
            if let Some(rest) = said.split(" over HTTP at http://").nth(1)
                && let Some(addr) = rest.split("/mcp").next()
                && rest.contains("/mcp")
            {
                break addr.to_string();
            }
            assert!(
                Instant::now() < deadline,
                "the server says where it listens"
            );
            std::thread::sleep(Duration::from_millis(20));
        };
        Server {
            child,
            addr,
            stdout,
            stderr,
            answers: Mutex::new(Vec::new()),
        }
    }

    /// Sends `request` as it is and returns every byte that comes back, until the
    /// server closes the connection, `until` is satisfied, or nothing comes for
    /// `patience`. With `hold`, the sending side stays open, as a client that stalls.
    fn raw(
        &self,
        label: &str,
        request: &[u8],
        until: Until<'_>,
        patience: Duration,
        hold: bool,
    ) -> Vec<u8> {
        let mut got = Vec::new();
        if let Ok(mut stream) = TcpStream::connect(&self.addr) {
            stream.set_read_timeout(Some(patience)).unwrap();
            // The server may answer and close before a large request is all sent.
            let _ = stream.write_all(request);
            if !hold {
                let _ = stream.shutdown(std::net::Shutdown::Write);
            }
            let mut buffer = [0u8; 8192];
            while let Ok(n) = stream.read(&mut buffer) {
                if n == 0 {
                    break;
                }
                got.extend_from_slice(&buffer[..n]);
                if until.is_some_and(|done| done(&got)) {
                    break;
                }
            }
        }
        self.answers
            .lock()
            .unwrap()
            .push((label.to_string(), got.clone()));
        got
    }

    /// One well-formed request.
    fn send(
        &self,
        label: &str,
        method: &str,
        path: &str,
        headers: &[(&str, &str)],
        body: &str,
        until: Until<'_>,
    ) -> Vec<u8> {
        let mut head = format!(
            "{method} {path} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n",
            self.addr,
            body.len()
        );
        for (name, value) in headers {
            head.push_str(&format!("{name}: {value}\r\n"));
        }
        head.push_str("\r\n");
        head.push_str(body);
        self.raw(label, head.as_bytes(), until, ANSWER, true)
    }

    /// The command line of the server process, as `ps` shows it to any local user.
    fn command_line(&self) -> Vec<u8> {
        Command::new("ps")
            .args(["-ww", "-o", "command=", "-p"])
            .arg(self.child.id().to_string())
            .output()
            .expect("run ps")
            .stdout
    }

    /// Sends the process `signal` (`TERM` or `INT`), waits for it to end, and returns
    /// what it wrote to standard output and standard error.
    fn stop_with(mut self, signal: &str) -> (Vec<u8>, Vec<u8>) {
        let sent = Command::new("kill")
            .arg(format!("-{signal}"))
            .arg(self.child.id().to_string())
            .status()
            .expect("run kill");
        assert!(sent.success(), "kill -{signal}");
        let deadline = Instant::now() + ANSWER;
        while self.child.try_wait().expect("wait").is_none() {
            assert!(
                Instant::now() < deadline,
                "the server ends after SIG{signal}"
            );
            std::thread::sleep(Duration::from_millis(20));
        }
        // The pipes close with the process; give the readers a moment to drain them.
        std::thread::sleep(Duration::from_millis(200));
        let stdout = self.stdout.lock().unwrap().clone();
        let stderr = self.stderr.lock().unwrap().clone();
        (stdout, stderr)
    }

    fn take_answers(&self) -> Vec<(String, Vec<u8>)> {
        std::mem::take(&mut *self.answers.lock().unwrap())
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn status_of(answer: &[u8]) -> u16 {
    String::from_utf8_lossy(answer)
        .split(' ')
        .nth(1)
        .and_then(|s| s.parse().ok())
        .unwrap_or(0)
}

fn header_of(answer: &[u8], name: &str) -> Option<String> {
    let text = String::from_utf8_lossy(answer).to_string();
    let head = text.split("\r\n\r\n").next()?.to_string();
    head.lines().skip(1).find_map(|line| {
        let (n, v) = line.split_once(':')?;
        n.eq_ignore_ascii_case(name).then(|| v.trim().to_string())
    })
}

fn body_of(answer: &[u8]) -> String {
    let text = String::from_utf8_lossy(answer).to_string();
    text.split_once("\r\n\r\n")
        .map(|(_, body)| body.to_string())
        .unwrap_or_default()
}

/// The JSON-RPC message with `id` in an event stream's `data:` lines.
fn message_with_id(answer: &[u8], id: u64) -> Option<Value> {
    String::from_utf8_lossy(answer)
        .lines()
        .filter_map(|l| l.strip_prefix("data:"))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id))
}

/// An MCP client of the server, holding a token and, once initialised, a session.
struct Client<'a> {
    server: &'a Server,
    name: String,
    token: String,
    session: Option<String>,
    next_id: u64,
}

impl<'a> Client<'a> {
    fn new(server: &'a Server, canary: &Canary) -> Client<'a> {
        Client {
            server,
            name: canary.name.clone(),
            token: canary.token.clone(),
            session: None,
            next_id: 1,
        }
    }

    fn request(&mut self, label: &str, method: &str, params: Value) -> (u16, Option<Value>) {
        let id = self.next_id;
        self.next_id += 1;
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
        let done = move |got: &[u8]| message_with_id(got, id).is_some();
        let answer = self.server.send(
            &format!("{} {label}", self.name),
            "POST",
            "/mcp",
            &headers,
            &json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}).to_string(),
            Some(&done),
        );
        if self.session.is_none() {
            self.session = header_of(&answer, "mcp-session-id");
        }
        (status_of(&answer), message_with_id(&answer, id))
    }

    fn initialize(&mut self) {
        let (status, _) = self.request(
            "initialize",
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "audit-11b", "version": "0"}}),
        );
        assert_eq!(status, 200, "{} initializes", self.name);
        let auth = format!("Bearer {}", self.token);
        let session = self.session.clone().expect("a session id");
        let note = self.server.send(
            &format!("{} initialized", self.name),
            "POST",
            "/mcp",
            &[
                ("Authorization", auth.as_str()),
                ("Content-Type", "application/json"),
                ("Accept", "application/json, text/event-stream"),
                ("Mcp-Session-Id", session.as_str()),
                ("MCP-Protocol-Version", "2025-06-18"),
            ],
            &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}).to_string(),
            None,
        );
        assert_eq!(status_of(&note), 202);
    }

    /// `tools/call`: the result object of the answer.
    fn call(&mut self, tool: &str, arguments: Value) -> Value {
        let (status, message) = self.request(
            &format!("call {tool}"),
            "tools/call",
            json!({"name": tool, "arguments": arguments}),
        );
        assert_eq!(status, 200, "{} calls {tool}", self.name);
        message.expect("an answer")["result"].clone()
    }

    /// One valid call of each of the eight tools; each must succeed. The write creates
    /// a note named after the caller and `run`.
    fn all_eight_tools(&mut self, run: u32) {
        let note = format!("notes/audit-{}-{run}.md", self.name);
        let calls = [
            ("status", json!({"verbosity": "detailed"})),
            ("search", json!({"query": "price"})),
            ("read", json!({"note": "notes/pricing.md"})),
            ("symbol", json!({"op": "definitions", "name": "price"})),
            ("map", json!({})),
            ("history", json!({"op": "log", "repo": [REPO]})),
            ("links", json!({"note": "notes/pricing.md"})),
            (
                "note_append",
                json!({"note": note, "title": format!("Audit {} {run}", self.name),
                       "observations": [{"category": "fact", "text": "written in the canary run",
                                         "provenance": "stated", "unsourced": "the audit"}]}),
            ),
        ];
        for (tool, arguments) in calls {
            let result = self.call(tool, arguments);
            assert_eq!(result["isError"], false, "{} {tool}: {result}", self.name);
        }
    }
}

const JSON_HEADERS: [(&str, &str); 2] = [
    ("Content-Type", "application/json"),
    ("Accept", "application/json, text/event-stream"),
];

fn initialize_body() -> String {
    json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "audit-11b", "version": "0"}}})
    .to_string()
}

/// Requests that must be refused, each putting `canary`'s token, or most of it, where a
/// careless client or an attacker might: `(label, path, extra headers)`.
fn refused_requests(canary: &Canary) -> Vec<Refused> {
    let token = &canary.token;
    let auth = |value: String| vec![("Authorization".to_string(), value)];
    vec![
        (
            "wrong last character",
            "/mcp".into(),
            auth(format!("Bearer {}", canary.wrong_at(token.len() - 1))),
        ),
        (
            "wrong first character of the secret",
            "/mcp".into(),
            auth(format!("Bearer {}", canary.wrong_at(HEAD_LEN))),
        ),
        (
            "truncated by one",
            "/mcp".into(),
            auth(format!("Bearer {}", &token[..token.len() - 1])),
        ),
        (
            "not a bearer token",
            "/mcp".into(),
            auth(format!("Basic {token}")),
        ),
        ("in the query string", format!("/mcp?token={token}"), vec![]),
        ("in the URL path", format!("/mcp/{token}"), vec![]),
        (
            "in a cookie",
            "/mcp".into(),
            vec![("Cookie".to_string(), format!("token={token}"))],
        ),
        (
            "oversized Authorization",
            "/mcp".into(),
            auth(format!("Bearer {token}{}", "a".repeat(100_000))),
        ),
    ]
}

// ---------------------------------------------------------------------------
// The scanner itself
// ---------------------------------------------------------------------------

/// A positive control: a made-up token planted as text, hex, base64 at each alignment,
/// percent-encoded, as raw bytes, as a 12-character piece, and in a packed git object is
/// found every time; text without it is not flagged.
#[test]
fn the_scanner_finds_a_planted_token_in_every_form() {
    let made_up = format!("exg_0123456789ab_{}", sha256_hex(b"scanner control"));
    let canary = Canary::of("control", &json!({"token": made_up, "id": "0123456789ab"}));
    let scanner = Scanner::new(&[&canary]);
    let token = canary.token.as_bytes();
    let percent: Vec<u8> = token
        .iter()
        .flat_map(|b| format!("%{b:02X}").into_bytes())
        .collect();
    let planted: Vec<(&str, Vec<u8>)> = vec![
        ("text", format!("x {} y", canary.token).into_bytes()),
        ("a 12-character piece", token[40..52].to_vec()),
        ("a piece across the id", token[8..20].to_vec()),
        ("upper case", canary.token.to_uppercase().into_bytes()),
        ("hex", hex_encode(token).into_bytes()),
        ("base64", base64(token)),
        ("base64, shifted one", base64(&[b"a", token].concat())),
        ("base64, shifted two", base64(&[b"ab", token].concat())),
        (
            "basic auth",
            base64(format!("user:{}", canary.token).as_bytes()),
        ),
        ("percent-encoded", percent),
        ("raw bytes", hex_decode(canary.secret()).unwrap()),
    ];
    for (what, bytes) in &planted {
        assert!(!scanner.scan(bytes).is_empty(), "not found as {what}");
    }
    // What is not secret is not flagged: the id, the digest, ordinary text.
    for clean in [
        canary.id.clone(),
        format!("exg_{}_", canary.id),
        canary.digest(),
        "exograph: serving ./root as indexer over HTTP".to_string(),
    ] {
        assert!(scanner.scan(clean.as_bytes()).is_empty(), "{clean}");
    }

    // In a git repository, after `git gc` has packed and deflated it.
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("repo"));
    repo.write("n.md", format!("a line with {}\n", canary.token));
    repo.commit("add");
    repo.remove("n.md");
    repo.commit("remove");
    repo.git(&["gc", "-q"]);
    let mut evidence = Evidence::default();
    evidence.add_tree("repo", repo.path());
    let leaks = evidence.leaks(&scanner);
    assert!(
        leaks.iter().any(|l| l.contains("every git object")),
        "{leaks:?}"
    );
}

// ---------------------------------------------------------------------------
// Storage
// ---------------------------------------------------------------------------

/// "Only a hash stored; token file mode 0600, outside every vault", with the files
/// created under `umask 000`, and kept so by a second issue and by a revocation.
#[test]
fn the_store_holds_a_digest_in_a_0600_file_outside_every_vault() {
    let tmp = tempfile::tempdir().unwrap();
    let root = root(tmp.path(), None);
    let (issued, said) = issue(&root, tmp.path(), &["--as", "person:alice"]);
    let alice = Canary::of("alice", &issued);
    let scanner = Scanner::new(&[&alice]);
    assert!(
        scanner.scan(&said).is_empty(),
        "standard error holds the token"
    );

    let dir = root.join("credentials");
    let file = dir.join(format!("{}.json", alice.id));
    assert_eq!(mode(&dir), 0o700, "credentials/ under umask 000");
    assert_eq!(mode(&file), 0o600, "the credential file under umask 000");
    assert!(
        !dir.starts_with(root.join("vaults")),
        "the store is in a vault"
    );
    let entries: Vec<String> = std::fs::read_dir(&dir)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().to_string())
        .collect();
    assert_eq!(entries, vec![format!("{}.json", alice.id)], "no stray file");

    // The file is the digest and the public fields, and nothing of the token.
    let bytes = std::fs::read(&file).unwrap();
    assert!(scanner.scan(&bytes).is_empty(), "the file holds the token");
    let stored: Value = serde_json::from_slice(&bytes).unwrap();
    let keys: Vec<&str> = stored
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    assert_eq!(keys, ["chain", "created", "id", "token_sha256", "v"]);
    assert_eq!(stored["token_sha256"], json!(alice.digest()));

    // A second credential and a revocation (which rewrites the file) keep the modes.
    let (second, _) = issue(
        &root,
        tmp.path(),
        &["--as", "person:bob", "--expires", "12h"],
    );
    let bob = Canary::of("bob", &second);
    let revoked = Command::new("sh")
        .arg("-c")
        .arg("umask 000; exec \"$@\"")
        .arg("sh")
        .arg(env!("CARGO_BIN_EXE_exograph"))
        .args(["credential", "revoke", "--root"])
        .arg(&root)
        .arg(&alice.id)
        .output()
        .unwrap();
    assert!(revoked.status.success());
    assert_eq!(mode(&dir), 0o700);
    assert_eq!(mode(&file), 0o600, "after the revocation rewrote it");
    assert_eq!(mode(&dir.join(format!("{}.json", bob.id))), 0o600);

    // A directory someone loosened is tightened by the next issue.
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o777)).unwrap();
    issue(&root, tmp.path(), &["--as", "person:bob"]);
    assert_eq!(mode(&dir), 0o700, "a loosened credentials/ is tightened");

    // The listing and the revocation print ids, states and references, never a token.
    let listed = exograph(
        tmp.path(),
        &["credential", "list", "--root", root.to_str().unwrap()],
    );
    assert!(listed.status.success());
    let both = Scanner::new(&[&alice, &bob]);
    for out in [&listed, &revoked] {
        assert!(both.scan(&out.stdout).is_empty());
        assert!(both.scan(&out.stderr).is_empty());
        assert!(!String::from_utf8_lossy(&out.stdout).contains(&alice.digest()));
    }
}

/// No tool reads or writes the store: not by its path, not by its content, and not
/// through a symbolic link to it planted inside a vault.
#[test]
fn no_tool_reaches_the_store_even_through_a_link_in_a_vault() {
    let tmp = tempfile::tempdir().unwrap();
    let root = root(tmp.path(), None);
    let (issued, _) = issue(&root, tmp.path(), &["--as", "person:alice"]);
    let alice = Canary::of("alice", &issued);
    let digest = alice.digest();
    let store = root.join("credentials");
    let file = store.join(format!("{}.json", alice.id));
    let before = std::fs::read(&file).unwrap();

    // Links from vaults/org: a relative one, an absolute one, and one to the directory.
    let org = root.join("vaults/org");
    let relative = format!("../../../credentials/{}.json", alice.id);
    std::os::unix::fs::symlink(&relative, org.join("notes/cred-link.md")).unwrap();
    std::os::unix::fs::symlink(&file, org.join("notes/cred-abs.md")).unwrap();
    std::os::unix::fs::symlink("../../credentials", org.join("creds")).unwrap();
    // The links are live: the file system itself reads the digest through each.
    for link in [
        org.join("notes/cred-link.md"),
        org.join("notes/cred-abs.md"),
        org.join("creds").join(format!("{}.json", alice.id)),
    ] {
        assert_eq!(std::fs::read(&link).unwrap(), before, "{}", link.display());
    }

    let root_arg = root.to_str().unwrap();
    let synced = exograph(tmp.path(), &["sync", "--root", root_arg, "--no-fetch"]);
    assert!(
        synced.status.success(),
        "{}",
        String::from_utf8_lossy(&synced.stderr)
    );
    let call = |tool: &str, arguments: Value| {
        exograph(
            tmp.path(),
            &[
                "call",
                "--root",
                root_arg,
                "--as",
                "person:alice",
                tool,
                &arguments.to_string(),
            ],
        )
    };
    // The vault is indexed and readable: an ordinary note beside the links is served.
    let control = call("read", json!({"vault": "org", "note": "notes/pricing.md"}));
    assert!(control.status.success());

    let id_json = format!("{}.json", alice.id);
    let observation = json!([{"category": "fact", "text": "x", "provenance": "stated",
                              "unsourced": "the audit"}]);
    let asks = [
        (
            "read",
            json!({"vault": "org", "note": "notes/cred-link.md"}),
        ),
        ("read", json!({"vault": "org", "note": "notes/cred-abs.md"})),
        (
            "read",
            json!({"vault": "org", "note": format!("creds/{id_json}")}),
        ),
        (
            "read",
            json!({"note": format!("../../credentials/{id_json}")}),
        ),
        ("read", json!({"note": file.to_str().unwrap()})),
        (
            "links",
            json!({"vault": "org", "note": "notes/cred-link.md"}),
        ),
        ("search", json!({"query": digest})),
        ("search", json!({"query": "token_sha256"})),
        ("map", json!({"node": "credentials"})),
        ("map", json!({"verbosity": "detailed"})),
        (
            "note_append",
            json!({"vault": "org", "note": "notes/cred-link.md", "title": "T",
                   "observations": observation}),
        ),
        (
            "note_append",
            json!({"vault": "org", "note": "notes/cred-abs.md", "observations": observation}),
        ),
        (
            "note_append",
            json!({"vault": "org", "note": "creds/planted.md", "title": "Planted",
                   "observations": observation}),
        ),
    ];
    for (tool, arguments) in asks {
        let out = call(tool, arguments.clone());
        let shown = format!(
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        );
        assert!(
            !shown.contains(&digest),
            "{tool} {arguments} shows the digest"
        );
        assert!(
            !shown.contains("token_sha256\":"),
            "{tool} {arguments} shows the credential file: {shown}"
        );
        if tool == "note_append" {
            assert!(!out.status.success(), "{tool} {arguments} wrote: {shown}");
            assert!(shown.contains("is a symbolic link"), "{shown}");
        }
    }
    // Nothing was written into the store, and the credential is as it was.
    let entries: Vec<String> = std::fs::read_dir(&store)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().to_string())
        .collect();
    assert_eq!(entries, vec![id_json]);
    assert_eq!(std::fs::read(&file).unwrap(), before);
    assert_eq!(mode(&file), 0o600);
}

// ---------------------------------------------------------------------------
// The hosted server
// ---------------------------------------------------------------------------

/// Every refusal is the same `401` and repeats nothing of the token, wherever the
/// request put it; nor does the server's log.
#[test]
fn a_refusal_repeats_nothing_of_the_token() {
    let tmp = tempfile::tempdir().unwrap();
    let root = root(tmp.path(), None);
    let (issued, _) = issue(&root, tmp.path(), &["--as", "person:alice"]);
    let alice = Canary::of("alice", &issued);
    let scanner = Scanner::new(&[&alice]);
    let server = Server::start(&root, tmp.path());
    let body = initialize_body();

    // Each refusal takes 100 ms by design, so they are sent side by side.
    let requests = refused_requests(&alice);
    let answers: Vec<(&str, Vec<u8>)> = std::thread::scope(|scope| {
        let handles: Vec<_> = requests
            .iter()
            .map(|(label, path, extra)| {
                let (server, body) = (&server, &body);
                scope.spawn(move || {
                    let mut headers = JSON_HEADERS.to_vec();
                    headers.extend(extra.iter().map(|(n, v)| (n.as_str(), v.as_str())));
                    (
                        *label,
                        server.send(label, "POST", path, &headers, body, None),
                    )
                })
            })
            .collect();
        handles.into_iter().map(|h| h.join().unwrap()).collect()
    });
    let mut bodies = BTreeSet::new();
    for (label, answer) in &answers {
        assert_eq!(
            status_of(answer),
            401,
            "{label}: {}",
            String::from_utf8_lossy(answer)
        );
        assert!(scanner.scan(answer).is_empty(), "{label} echoes the token");
        assert_eq!(
            header_of(answer, "www-authenticate").as_deref(),
            Some("Bearer")
        );
        assert!(header_of(answer, "mcp-session-id").is_none(), "{label}");
        bodies.insert(body_of(answer));
    }
    assert_eq!(bodies.len(), 1, "every refusal reads the same: {bodies:?}");

    // A request line that is not HTTP, with the token in it.
    let garbage = format!("GARBAGE {}\r\n\r\n", alice.token);
    let answer = server.raw(
        "malformed",
        garbage.as_bytes(),
        None,
        Duration::from_secs(20),
        false,
    );
    assert_eq!(status_of(&answer), 400);
    assert!(scanner.scan(&answer).is_empty());

    // The good token gets in, and the errors of a good caller do not carry it either.
    let mut client = Client::new(&server, &alice);
    client.initialize();
    let unknown = client.call("no_such_tool", json!({}));
    assert_eq!(unknown["isError"], true);
    let missing = client.call("read", json!({"note": "notes/missing.md"}));
    assert_eq!(missing["isError"], true);
    let session = client.session.clone().unwrap();
    assert!(scanner.scan(session.as_bytes()).is_empty());

    let answers = server.take_answers();
    let (stdout, stderr) = server.stop_with("TERM");
    assert!(
        stdout.is_empty(),
        "standard output of serve --http is not empty"
    );
    assert!(
        scanner.scan(&stderr).is_empty(),
        "{}",
        String::from_utf8_lossy(&stderr)
    );
    for (label, answer) in &answers {
        assert!(scanner.scan(answer).is_empty(), "{label}");
    }
}

/// The whole run: two issued credentials and one exchanged, all eight tools for each,
/// the failures, the stdio path and the commands on the same root, SIGTERM and SIGINT
/// with requests in flight; then the scan of everything written and everything stored.
#[test]
#[ignore = "audit P0 evidence, slow: the full canary run, two servers and a scan of the root (about 10 s)"]
fn a_full_hosted_run_leaves_the_token_nowhere() {
    let tmp = tempfile::tempdir().unwrap();
    let scratch = tmp.path().join("tmpdir");
    std::fs::create_dir_all(&scratch).unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write(
        "src/lib.rs",
        "/// The price of a widget.\npub fn price() -> u32 { tax(1) }\nfn tax(x: u32) -> u32 { x + 1 }\n",
    );
    repo.commit("feat: price");
    let root = root(tmp.path(), Some(&repo));
    let root_arg = root.to_str().unwrap();
    let mut evidence = Evidence::default();

    let (issued, said) = issue(&root, &scratch, &["--as", "person:alice"]);
    let alice = Canary::of("alice", &issued);
    evidence.add("credential issue (alice): stderr", said);
    let (issued, said) = issue(&root, &scratch, &["--as", "person:bob", "--expires", "12h"]);
    let bob = Canary::of("bob", &issued);
    evidence.add("credential issue (bob): stderr", said);
    let synced = exograph(&scratch, &["sync", "--root", root_arg]);
    assert!(
        synced.status.success(),
        "{}",
        String::from_utf8_lossy(&synced.stderr)
    );
    evidence.add_output("sync", &synced);

    // ---- the first server
    let server = Server::start(&root, &scratch);
    evidence.add("ps: the server's command line", server.command_line());
    let mut a = Client::new(&server, &alice);
    a.initialize();
    a.all_eight_tools(1);
    let mut b = Client::new(&server, &bob);
    b.initialize();
    b.all_eight_tools(1);

    // Failures: the token misplaced, and a good caller's errors.
    let body = initialize_body();
    for (label, path, extra) in refused_requests(&alice) {
        let mut headers = JSON_HEADERS.to_vec();
        headers.extend(extra.iter().map(|(n, v)| (n.as_str(), v.as_str())));
        let answer = server.send(label, "POST", &path, &headers, &body, None);
        assert_eq!(status_of(&answer), 401, "{label}");
    }
    let in_body = json!({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                         "params": {"token": alice.token}})
    .to_string();
    let answer = server.send("in the body", "POST", "/mcp", &JSON_HEADERS, &in_body, None);
    assert_eq!(status_of(&answer), 401);
    for (label, request) in [
        (
            "malformed request line",
            format!("GARBAGE {}\r\n\r\n", alice.token),
        ),
        (
            "malformed header",
            format!(
                "POST /mcp HTTP/1.1\r\nAuthorization Bearer {}\r\n\r\n",
                alice.token
            ),
        ),
        (
            "bad version",
            format!(
                "POST /mcp HTTP/9.9\r\nAuthorization: Bearer {}\r\n\r\n",
                alice.token
            ),
        ),
    ] {
        server.raw(
            label,
            request.as_bytes(),
            None,
            Duration::from_secs(20),
            false,
        );
    }
    let cut = format!(
        "POST /mcp HTTP/1.1\r\nHost: {}\r\nAuthorization: Bearer {}\r\n\
         Content-Type: application/json\r\nAccept: application/json, text/event-stream\r\n\
         Content-Length: 5000\r\n\r\n{}",
        server.addr,
        alice.token,
        &body[..60]
    );
    let answer = server.raw(
        "body cut short",
        cut.as_bytes(),
        None,
        Duration::from_secs(20),
        false,
    );
    assert_ne!(status_of(&answer), 200);
    for (tool, arguments) in [
        ("no_such_tool", json!({})),
        ("read", json!({"note": "notes/missing.md"})),
        ("search", json!({"queery": 1})),
        ("history", json!({"op": "log", "repo": ["no/such"]})),
    ] {
        assert_eq!(a.call(tool, arguments)["isError"], true, "{tool}");
    }
    let other_session = b.session.clone().unwrap();
    let auth = format!("Bearer {}", alice.token);
    let mut headers = JSON_HEADERS.to_vec();
    headers.push(("Authorization", auth.as_str()));
    headers.push(("Mcp-Session-Id", other_session.as_str()));
    let listing = json!({"jsonrpc": "2.0", "id": 9, "method": "tools/list"}).to_string();
    let answer = server.send(
        "another caller's session",
        "POST",
        "/mcp",
        &headers,
        &listing,
        None,
    );
    assert_eq!(status_of(&answer), 404);

    // The exchange: its 200 carries a new token to the caller that asked.
    let exchange_headers = [
        ("Authorization", auth.as_str()),
        ("Content-Type", "application/json"),
    ];
    let answer = server.send(
        "EXCHANGE 200",
        "POST",
        "/credential/exchange",
        &exchange_headers,
        r#"{"agent": "alice-assistant"}"#,
        None,
    );
    assert_eq!(
        status_of(&answer),
        200,
        "{}",
        String::from_utf8_lossy(&answer)
    );
    let granted: Value = serde_json::from_str(&body_of(&answer)).unwrap();
    let exchanged = Canary::of("exchanged", &granted);
    let mut x = Client::new(&server, &exchanged);
    x.initialize();
    x.all_eight_tools(1);
    let answer = server.send(
        "exchange refused",
        "POST",
        "/credential/exchange",
        &exchange_headers,
        r#"{"agent": "no-such-agent"}"#,
        None,
    );
    assert_eq!(status_of(&answer), 403);
    // A caller that sends its own token as the agent's name is told the name is bad,
    // name included: its own request body, back to itself.
    let answer = server.send(
        "ECHO OF THE CALLER'S OWN BODY",
        "POST",
        "/credential/exchange",
        &exchange_headers,
        &json!({"agent": alice.token}).to_string(),
        None,
    );
    assert_eq!(status_of(&answer), 400);

    // The commands and the stdio path, beside the running server.
    for (label, args) in [
        (
            "credential list",
            vec!["credential", "list", "--root", root_arg],
        ),
        (
            "call status",
            vec!["call", "--root", root_arg, "--as", "person:alice", "status"],
        ),
        (
            "call search",
            vec![
                "call",
                "--root",
                root_arg,
                "--as",
                "person:alice",
                "search",
                r#"{"query":"price"}"#,
            ],
        ),
    ] {
        let out = exograph(&scratch, &args);
        assert!(out.status.success(), "{label}");
        evidence.add_output(label, &out);
    }
    let stdio = stdio_session(&root, &scratch);
    evidence.add_output("serve over stdio", &stdio);

    // The hosted commit puts the write logs and author records into the vaults' git.
    let committed = |vault: &str| {
        Command::new("git")
            .arg("-C")
            .arg(root.join("vaults").join(vault))
            .args(["rev-parse", "--verify", "--quiet", "HEAD"])
            .output()
            .is_ok_and(|out| out.status.success())
    };
    let deadline = Instant::now() + ANSWER;
    while !(committed("person/alice") && committed("person/bob")) {
        assert!(Instant::now() < deadline, "the hosted commit runs");
        std::thread::sleep(Duration::from_millis(200));
    }
    std::thread::sleep(Duration::from_millis(1500));

    // SIGTERM with an event stream open and a request stalled in its body.
    let session = a.session.clone().unwrap();
    let (stdout, stderr) = stop_in_flight(server, &alice, &session, "TERM", &mut evidence);
    assert!(stdout.is_empty(), "serve --http wrote to standard output");
    evidence.add("server 1: stdout", stdout);
    evidence.add("server 1: stderr", stderr);

    // ---- between the servers: sync, revocation, listing
    for (label, args) in [
        (
            "sync --no-fetch",
            vec!["sync", "--root", root_arg, "--no-fetch"],
        ),
        (
            "credential revoke",
            vec!["credential", "revoke", "--root", root_arg, bob.id.as_str()],
        ),
        (
            "credential list 2",
            vec!["credential", "list", "--root", root_arg],
        ),
    ] {
        let out = exograph(&scratch, &args);
        assert!(
            out.status.success(),
            "{label}: {}",
            String::from_utf8_lossy(&out.stderr)
        );
        evidence.add_output(label, &out);
    }

    // ---- the second server: the revoked token, a last write, then SIGINT in flight
    let server = Server::start(&root, &scratch);
    let bob_auth = format!("Bearer {}", bob.token);
    let mut headers = JSON_HEADERS.to_vec();
    headers.push(("Authorization", bob_auth.as_str()));
    let answer = server.send("revoked token", "POST", "/mcp", &headers, &body, None);
    assert_eq!(status_of(&answer), 401);
    let mut a = Client::new(&server, &alice);
    a.initialize();
    a.all_eight_tools(2);
    std::thread::sleep(Duration::from_millis(2500));
    let session = a.session.clone().unwrap();
    let (stdout, stderr) = stop_in_flight(server, &alice, &session, "INT", &mut evidence);
    evidence.add("server 2: stdout", stdout);
    evidence.add("server 2: stderr", stderr);

    // ---- the scan
    evidence.add_tree("root", &root);
    evidence.add_tree("TMPDIR", &scratch);
    let scanner = Scanner::new(&[&alice, &bob, &exchanged]);
    let leaks = evidence.leaks(&scanner);
    // The two places that hold a token by design, and no third.
    let expected = |leak: &&String| {
        leak.starts_with("answer: EXCHANGE 200: exchanged:")
            || leak.starts_with("answer: ECHO OF THE CALLER'S OWN BODY: alice:")
    };
    let unexpected: Vec<&String> = leaks.iter().filter(|l| !expected(l)).collect();
    assert!(unexpected.is_empty(), "the token is in: {unexpected:#?}");
    assert_eq!(leaks.iter().filter(expected).count(), 2, "{leaks:#?}");

    // Only the store holds a digest, each in its own file.
    for canary in [&alice, &bob, &exchanged] {
        assert_eq!(
            evidence.places_with(canary.digest().as_bytes()),
            vec![format!("root/credentials/{}.json", canary.id)],
            "the digest of {}",
            canary.name
        );
    }
    // The scan saw what it was meant to: the index, write logs, author records, the
    // vaults' git objects, the server's log, and the answers.
    for part in [
        "root/index/catalog-v1.sqlite",
        "/.exograph/writes/",
        "/.exograph/authors/",
        "root/vaults/person/alice/.git (every git object)",
        "root/vaults/person/bob/.git (every git object)",
        "root/credentials/",
        "server 1: stderr",
        "answer: alice call note_append",
        "answer: in flight",
        "ps: the server's command line",
    ] {
        assert!(evidence.any_place(part), "the scan did not cover {part}");
    }
    assert!(
        evidence.pieces.len() > 150,
        "{} pieces",
        evidence.pieces.len()
    );
    // The server's log names the exchange by credential ids.
    let log = evidence
        .pieces
        .iter()
        .find(|(place, _)| place == "server 1: stderr")
        .map(|(_, bytes)| String::from_utf8_lossy(bytes).to_string())
        .unwrap();
    assert!(
        log.contains(&format!(
            "credential {} exchanged for {}",
            alice.id, exchanged.id
        )),
        "{log}"
    );
}

/// Opens an event stream and stalls a request in its body, both with `canary`'s token,
/// then stops the server with `signal`. The answers of the whole server go into
/// `evidence`; the server's standard output and standard error are returned.
fn stop_in_flight(
    server: Server,
    canary: &Canary,
    session: &str,
    signal: &str,
    evidence: &mut Evidence,
) -> (Vec<u8>, Vec<u8>) {
    let stream = format!(
        "GET /mcp HTTP/1.1\r\nHost: {}\r\nAuthorization: Bearer {}\r\nAccept: text/event-stream\r\n\
         Mcp-Session-Id: {session}\r\nMCP-Protocol-Version: 2025-06-18\r\n\r\n",
        server.addr, canary.token
    );
    let stalled = format!(
        "POST /mcp HTTP/1.1\r\nHost: {}\r\nAuthorization: Bearer {}\r\n\
         Content-Type: application/json\r\nAccept: application/json, text/event-stream\r\n\
         Content-Length: 5000\r\n\r\n{{\"jsonrpc\"",
        server.addr, canary.token
    );
    let server = Arc::new(server);
    let flights: Vec<_> = [
        ("in flight: event stream", stream),
        ("in flight: stalled body", stalled),
    ]
    .into_iter()
    .map(|(label, request)| {
        let server = server.clone();
        std::thread::spawn(move || {
            server.raw(
                label,
                request.as_bytes(),
                None,
                Duration::from_secs(30),
                true,
            );
        })
    })
    .collect();
    std::thread::sleep(Duration::from_millis(700));
    let pid = server.child.id().to_string();
    let sent = Command::new("kill")
        .arg(format!("-{signal}"))
        .arg(&pid)
        .status()
        .expect("run kill");
    assert!(sent.success());
    for flight in flights {
        flight.join().unwrap();
    }
    let server = Arc::into_inner(server).expect("the flights are over");
    for (label, answer) in server.take_answers() {
        evidence.add(format!("answer: {label}"), answer);
    }
    // The process has had its signal: this only waits for it and collects its output.
    let mut server = server;
    let deadline = Instant::now() + ANSWER;
    while server.child.try_wait().expect("wait").is_none() {
        assert!(
            Instant::now() < deadline,
            "the server ends after SIG{signal}"
        );
        std::thread::sleep(Duration::from_millis(20));
    }
    std::thread::sleep(Duration::from_millis(200));
    let stdout = server.stdout.lock().unwrap().clone();
    let stderr = server.stderr.lock().unwrap().clone();
    (stdout, stderr)
}

/// One stdio session of `person:alice` on the root: status, a search and a write.
fn stdio_session(root: &Path, tmp: &Path) -> Output {
    let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(["serve", "--root"])
        .arg(root)
        .args(["--as", "person:alice"])
        .env("TMPDIR", tmp)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("start exograph serve");
    let stderr = collect(child.stderr.take().unwrap());
    let mut stdin = child.stdin.take().unwrap();
    let mut stdout = BufReader::new(child.stdout.take().unwrap());
    let messages = [
        json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "audit-11b", "version": "0"}}}),
        json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
               "params": {"name": "status", "arguments": {"verbosity": "detailed"}}}),
        json!({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
               "params": {"name": "search", "arguments": {"query": "price"}}}),
        json!({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "note_append", "arguments": {
                "note": "notes/audit-stdio.md", "title": "Audit stdio",
                "observations": [{"category": "fact", "text": "written over stdio",
                                  "provenance": "stated", "unsourced": "the audit"}]}}}),
    ];
    let mut frames = Vec::new();
    for message in &messages {
        writeln!(stdin, "{message}").unwrap();
        stdin.flush().unwrap();
        if let Some(id) = message.get("id") {
            // Each request is answered before the next is sent.
            loop {
                let mut line = String::new();
                assert!(
                    stdout.read_line(&mut line).unwrap() > 0,
                    "an answer to {id}"
                );
                frames.extend_from_slice(line.as_bytes());
                let frame: Value = serde_json::from_str(&line).expect("a JSON frame");
                if &frame["id"] == id {
                    if id != &json!(1) {
                        assert_eq!(frame["result"]["isError"], false, "{frame}");
                    }
                    break;
                }
            }
        }
    }
    drop(stdin);
    let mut rest = Vec::new();
    stdout.read_to_end(&mut rest).unwrap();
    frames.extend_from_slice(&rest);
    let status = child.wait().unwrap();
    std::thread::sleep(Duration::from_millis(100));
    let stderr = stderr.lock().unwrap().clone();
    Output {
        status,
        stdout: frames,
        stderr,
    }
}

// ---------------------------------------------------------------------------
// Timing
// ---------------------------------------------------------------------------

/// The time `authenticate` takes does not follow where a wrong token differs from the
/// right one: 10,000 checks each of a token wrong in the first, the middle and the last
/// character of its secret, taken in turn so that load on the machine falls on all
/// three alike. The medians are printed; they must agree within a quarter.
///
/// What is compared is the SHA-256 of the whole token, so a token wrong in one
/// character has a digest that differs everywhere. Over HTTP every refusal also waits
/// until 100 ms have passed.
#[test]
#[ignore = "audit P0 evidence, slow: 30,000 timed credential checks (about 5 s)"]
fn the_time_to_refuse_does_not_follow_the_position_of_the_wrong_character() {
    let tmp = tempfile::tempdir().unwrap();
    let root = root(tmp.path(), None);
    let (issued, _) = issue(&root, tmp.path(), &["--as", "person:alice"]);
    let alice = Canary::of("alice", &issued);
    let now = now_unix();
    assert!(credential::authenticate(&root, &alice.token, now).is_some());
    let wrong = [
        ("first", alice.wrong_at(HEAD_LEN)),
        ("middle", alice.wrong_at(HEAD_LEN + 32)),
        ("last", alice.wrong_at(alice.token.len() - 1)),
    ];
    let mut nanos: [Vec<u128>; 3] = [Vec::new(), Vec::new(), Vec::new()];
    for _ in 0..10_000 {
        for (class, (_, token)) in wrong.iter().enumerate() {
            let started = Instant::now();
            let outcome = credential::authenticate(&root, std::hint::black_box(token), now);
            let took = started.elapsed().as_nanos();
            assert!(outcome.is_none());
            nanos[class].push(took);
        }
    }
    let medians: Vec<u128> = nanos
        .iter_mut()
        .map(|all| {
            all.sort_unstable();
            all[all.len() / 2]
        })
        .collect();
    for ((position, _), median) in wrong.iter().zip(&medians) {
        eprintln!("wrong in the {position} character of the secret: median {median} ns");
    }
    let (least, most) = (
        *medians.iter().min().unwrap(),
        *medians.iter().max().unwrap(),
    );
    assert!(
        most * 4 <= least * 5,
        "the medians differ by more than a quarter: {medians:?} ns"
    );
}
