//! Audit P0, check 0.6, run A (tag 06a): locking across read-modify-write-commit.
//! Written against commit 82c8c3f.
//!
//! The tests that are not ignored are hostile cases the code handles correctly; they
//! are evidence for a pass and must stay green. A test marked
//! `#[ignore = "audit P0 finding <id>: ..."]` asserts the CORRECT behaviour and fails on
//! this commit: it is the reproducer of that finding. A test marked
//! `#[ignore = "audit P0 evidence, slow: ..."]` passes, and is ignored only because it
//! takes longer than about two seconds.
//!
//! ```text
//! cargo test --locked --test audit_p0_06a
//! cargo test --locked --test audit_p0_06a -- --ignored
//! ```
//!
//! The locks under test (the table is docs/audits/2026-12-p0-evidence/06a-locks.tsv):
//! `<root>/.lock`, an advisory file lock every `note_append` holds from before it
//! reads the note until the note is renamed into place; `<root>/index/lease.lock`,
//! held by the one process that writes the index; and, in a hosted server, an
//! in-process mutex that every HTTP write and the commit tick take.

#![cfg(unix)]

use std::collections::{BTreeMap, BTreeSet};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, TestRoot, wait_for_lease};
use exograph::util::note_checksum;
use serde_json::{Value, json};

/// How long one answer, or one settled state, may take. Generous: the machine is shared.
const PATIENCE: Duration = Duration::from_secs(90);

/// One person, alice, who may write to `person/alice`. A hosted server commits every
/// second, and an indexer looks at the vault every second.
const CONFIG: &str = "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\n\n[fetch]\npoll_seconds = 1\n\n[hosted]\ncommit_seconds = 1\n";

const VAULT: &str = "vaults/person/alice";

/// A root whose `vaults/person/alice` does not exist yet: the first write creates it,
/// with `git init`, as a server does. (A vault made by hand, without its own `.git`,
/// is never committed.)
fn root_in(dir: &Path) -> TestRoot {
    TestRoot::with_config(dir.join("root"), CONFIG)
}

/// A session of `person:alice` in this process. With `lease` it is the root's indexer,
/// as the first server process of a root is; without, a reader, as every further
/// server process and every `exograph call` is.
fn session(t: &TestRoot, lease: bool) -> Ctx {
    if lease {
        drop(wait_for_lease(&t.root));
    }
    testkit::open(t.root.clone(), Some("alice".to_string()), lease).unwrap()
}

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "the audit"})
}

fn create(ctx: &mut Ctx, note: &str, title: &str) -> Value {
    call_tool(
        ctx,
        "note_append",
        &json!({"note": note, "title": title, "observations": [observation("Start")]}),
    )
    .unwrap_or_else(|e| panic!("create {note}: {e}"))
}

fn note_bytes(root: &Path, note: &str) -> Vec<u8> {
    std::fs::read(root.join(VAULT).join(note)).unwrap()
}

fn note_text(root: &Path, note: &str) -> String {
    String::from_utf8(note_bytes(root, note)).unwrap()
}

/// Every write-log entry of the vault on disk (a line with a `note`).
fn log_entries(root: &Path) -> Vec<Value> {
    let mut entries = Vec::new();
    let Ok(months) = std::fs::read_dir(root.join(VAULT).join(".exograph/writes")) else {
        return entries;
    };
    for month in months.flatten() {
        let Ok(files) = std::fs::read_dir(month.path()) else {
            continue;
        };
        for file in files.flatten() {
            let text = std::fs::read_to_string(file.path()).unwrap();
            for line in text.lines() {
                let entry: Value = serde_json::from_str(line)
                    .unwrap_or_else(|e| panic!("a log line that is not JSON ({e}): {line}"));
                if entry.get("note").is_some() {
                    entries.push(entry);
                }
            }
        }
    }
    entries
}

/// Every file under `dir`, as paths relative to it.
fn files_under(dir: &Path) -> Vec<String> {
    let mut found = Vec::new();
    let mut todo = vec![dir.to_path_buf()];
    while let Some(next) = todo.pop() {
        for entry in std::fs::read_dir(&next).unwrap().flatten() {
            let path = entry.path();
            if entry.file_type().unwrap().is_dir() {
                todo.push(path);
            } else {
                found.push(
                    path.strip_prefix(dir)
                        .unwrap()
                        .to_string_lossy()
                        .into_owned(),
                );
            }
        }
    }
    found
}

/// The device and inode of a file: what tells a file from another of the same name.
fn identity(path: &Path) -> (u64, u64) {
    let meta = std::fs::metadata(path).unwrap();
    (meta.dev(), meta.ino())
}

fn git(dir: &Path, args: &[&str]) -> Vec<u8> {
    let out = Command::new("git")
        .arg("-C")
        .arg(dir)
        .args(args)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    out.stdout
}

fn git_text(dir: &Path, args: &[&str]) -> String {
    String::from_utf8(git(dir, args)).unwrap()
}

fn exograph(args: &[&str]) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .output()
        .expect("run exograph")
}

/// `exograph call --as person:alice note_append <args>`: a write by a process of its
/// own. The parsed answer, or the standard error of a failed call.
fn call_append(root: &Path, args: &Value) -> Result<Value, String> {
    let out = exograph(&[
        "call",
        "--root",
        root.to_str().unwrap(),
        "--as",
        "person:alice",
        "note_append",
        &args.to_string(),
    ]);
    if out.status.success() {
        Ok(serde_json::from_slice(&out.stdout).unwrap())
    } else {
        Err(String::from_utf8_lossy(&out.stderr).into_owned())
    }
}

// ---------------------------------------------------------------------------
// A server process, and an HTTP client of a hosted one
// ---------------------------------------------------------------------------

/// One `exograph serve` process, over stdio or HTTP, with its standard error read
/// line by line. Killed when dropped.
struct Server {
    child: Child,
    /// `host:port`, for a hosted server.
    addr: String,
    stderr: Receiver<String>,
    seen: Vec<String>,
}

impl Server {
    fn spawn(mut command: Command) -> Server {
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve");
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
        Server {
            child,
            addr: String::new(),
            stderr,
            seen: Vec::new(),
        }
    }

    /// `exograph serve --root <root> --http 127.0.0.1:0`: a port the system picks.
    fn hosted(root: &Path) -> Server {
        let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
        command
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"]);
        let mut server = Server::spawn(command);
        let line = server.wait_for_line(" over HTTP at http://");
        server.addr = line
            .split(" over HTTP at http://")
            .nth(1)
            .unwrap()
            .trim_end_matches("/mcp")
            .to_string();
        server
    }

    /// `exograph serve --root <root> --as person:alice` over stdio. Its standard input
    /// stays open, so it serves until it is dropped.
    fn stdio(root: &Path) -> Server {
        let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
        command
            .args(["serve", "--root"])
            .arg(root)
            .args(["--as", "person:alice"]);
        let mut server = Server::spawn(command);
        server.wait_for_line("exograph: serving ");
        server
    }

    /// Reads standard error until a line contains `part`, and returns that line.
    fn wait_for_line(&mut self, part: &str) -> String {
        let deadline = Instant::now() + PATIENCE;
        loop {
            let line = self
                .stderr
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .unwrap_or_else(|_| panic!("no line with {part:?}; saw {:#?}", self.seen));
            self.seen.push(line.clone());
            if line.contains(part) {
                return line;
            }
        }
    }

    /// Every line of standard error so far.
    fn lines(&mut self) -> &[String] {
        while let Ok(line) = self.stderr.try_recv() {
            self.seen.push(line);
        }
        &self.seen
    }

    fn signal(&self, name: &str) {
        let status = Command::new("kill")
            .arg(format!("-{name}"))
            .arg(self.child.id().to_string())
            .status()
            .unwrap();
        assert!(status.success(), "kill -{name}");
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// `exograph credential issue --as person:alice`: the token.
fn token(root: &Path) -> String {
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

/// One MCP session of a hosted server: a few lines over `std::net::TcpStream`, one
/// request per connection.
struct Client {
    addr: String,
    token: String,
    session: Option<String>,
    next_id: u64,
}

impl Client {
    fn open(addr: &str, token: &str) -> Client {
        let mut client = Client {
            addr: addr.to_string(),
            token: token.to_string(),
            session: None,
            next_id: 1,
        };
        let (status, _) = client.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "audit-06a", "version": "0.1"}}),
        );
        assert_eq!(status, 200, "initialize");
        let (status, _, _) = client.post(
            &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            None,
        );
        assert_eq!(status, 202, "notifications/initialized");
        client
    }

    /// One POST to `/mcp`: the status, the session header and the body. With `id`,
    /// reading stops once the body holds the answer to that request.
    fn post(&self, message: &Value, id: Option<u64>) -> (u16, Option<String>, String) {
        let body = message.to_string();
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(PATIENCE)).unwrap();
        let mut head = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n\
             Authorization: Bearer {}\r\nContent-Type: application/json\r\n\
             Accept: application/json, text/event-stream\r\n",
            self.addr,
            body.len(),
            self.token
        );
        if let Some(session) = &self.session {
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
        let mut headers = BTreeMap::new();
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let Some((name, value)) = line.trim_end().split_once(':') else {
                break;
            };
            headers.insert(name.to_ascii_lowercase(), value.trim().to_string());
        }
        let mut text = String::new();
        if headers
            .get("transfer-encoding")
            .is_some_and(|v| v.eq_ignore_ascii_case("chunked"))
        {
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
                if id.is_some_and(|id| answer_to(&text, id).is_some()) {
                    break;
                }
            }
        } else if let Some(length) = headers.get("content-length") {
            let mut bytes = vec![0u8; length.parse().unwrap()];
            reader.read_exact(&mut bytes).unwrap();
            text = String::from_utf8(bytes).unwrap();
        } else {
            reader.read_to_string(&mut text).unwrap();
        }
        (status, headers.get("mcp-session-id").cloned(), text)
    }

    fn request(&mut self, method: &str, params: Value) -> (u16, Option<Value>) {
        let id = self.next_id;
        self.next_id += 1;
        let (status, session, body) = self.post(
            &json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}),
            Some(id),
        );
        if self.session.is_none() {
            self.session = session;
        }
        (status, answer_to(&body, id))
    }

    /// `tools/call`: the tool's answer, or its error body.
    fn call(&mut self, tool: &str, arguments: Value) -> Result<Value, Value> {
        let (status, message) =
            self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        let message = message.unwrap_or_else(|| panic!("{tool} was not answered: HTTP {status}"));
        let result = &message["result"];
        if result["isError"] == json!(false) {
            Ok(result["structuredContent"].clone())
        } else {
            Err(result["structuredContent"]["error"].clone())
        }
    }

    /// Appends one observation to `note`, creating it when it is not there, reading the
    /// checksum again whenever another writer got in first.
    fn append_until_it_lands(&mut self, root: &Path, note: &str, text: &str) -> Value {
        let deadline = Instant::now() + PATIENCE;
        loop {
            let mut args = json!({"note": note, "observations": [observation(text)]});
            match std::fs::read(root.join(VAULT).join(note)) {
                Ok(bytes) => args["expected_checksum"] = json!(note_checksum(&bytes)),
                Err(_) => args["title"] = json!(format!("Note {note}")),
            }
            match self.call("note_append", args) {
                Ok(answer) => return answer,
                Err(error)
                    if matches!(
                        error["code"].as_str(),
                        Some("stale_checksum" | "invalid_argument" | "not_found")
                    ) && Instant::now() < deadline => {}
                Err(error) => panic!("append to {note}: {error}"),
            }
        }
    }
}

/// The JSON-RPC message with `id` in a body that is JSON or an event stream.
fn answer_to(body: &str, id: u64) -> Option<Value> {
    let framed = body
        .lines()
        .filter_map(|l| l.strip_prefix("data:"))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id));
    framed.or_else(|| {
        serde_json::from_str::<Value>(body)
            .ok()
            .filter(|m| m["id"] == json!(id))
    })
}

// ---------------------------------------------------------------------------
// What a commit of a vault holds
// ---------------------------------------------------------------------------

/// What is wrong with each commit of the vault at `dir`: a commit holds every write
/// whole when it holds no temporary file of a write in progress, and every note that
/// its write log names is at the checksum the newest log entry for that note gives.
/// Empty when every commit holds whole writes only.
fn commits_with_half_a_write(dir: &Path) -> Vec<String> {
    let mut wrong = Vec::new();
    for commit in git_text(dir, &["rev-list", "--reverse", "HEAD"]).lines() {
        let listing = git_text(dir, &["ls-tree", "-r", "--name-only", "-z", commit]);
        let names: BTreeSet<&str> = listing.split('\0').filter(|n| !n.is_empty()).collect();
        for name in names.iter().filter(|n| n.ends_with(".tmp")) {
            wrong.push(format!("{}: holds the temporary file {name}", &commit[..8]));
        }
        // For each note, the checksums the log gives it, and those a later entry
        // started from: a checksum that no entry started from is where the note is.
        let mut after: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
        let mut before: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
        for name in names
            .iter()
            .filter(|n| n.starts_with(".exograph/writes/") && n.ends_with(".jsonl"))
        {
            let log = git(dir, &["show", &format!("{commit}:{name}")]);
            for line in String::from_utf8_lossy(&log).lines() {
                let Ok(entry) = serde_json::from_str::<Value>(line) else {
                    wrong.push(format!(
                        "{}: {name} holds a line that is not JSON",
                        &commit[..8]
                    ));
                    continue;
                };
                let Some(note) = entry["note"].as_str() else {
                    continue;
                };
                if let Some(sum) = entry["after"].as_str() {
                    after
                        .entry(note.to_string())
                        .or_default()
                        .insert(sum.to_string());
                }
                if let Some(sum) = entry["before"].as_str() {
                    before
                        .entry(note.to_string())
                        .or_default()
                        .insert(sum.to_string());
                }
            }
        }
        for (note, sums) in &after {
            if !names.contains(note.as_str()) {
                wrong.push(format!(
                    "{}: the log names a write to {note}, and the note is not in the commit",
                    &commit[..8]
                ));
                continue;
            }
            let blob = git(dir, &["show", &format!("{commit}:{note}")]);
            let have = note_checksum(&blob);
            let started_from = before.get(note);
            let newest = sums.contains(&have) && !started_from.is_some_and(|b| b.contains(&have));
            if !newest {
                let what = if sums.contains(&have) {
                    "the log already holds a later write to it"
                } else {
                    "the log holds no write that left it so"
                };
                wrong.push(format!(
                    "{}: {note} is at {}, and {what}",
                    &commit[..8],
                    &have[..18]
                ));
            }
        }
    }
    wrong
}

/// Waits until the vault at `dir` has nothing uncommitted and every write id in its
/// log is named by a commit. `Err` with what is still open when that takes too long.
fn wait_until_committed(dir: &Path, root: &Path) -> Result<(), String> {
    let deadline = Instant::now() + PATIENCE;
    loop {
        let status = Command::new("git")
            .arg("-C")
            .arg(dir)
            .args(["status", "--porcelain"])
            .output()
            .map_err(|e| e.to_string())?;
        let open = String::from_utf8_lossy(&status.stdout).into_owned();
        let clean = dir.join(".git").exists() && status.status.success() && open.is_empty();
        // Fails while the vault has no commit yet: then no id is named.
        let named = Command::new("git")
            .arg("-C")
            .arg(dir)
            .args(["log", "--format=%B"])
            .output()
            .map(|o| String::from_utf8_lossy(&o.stdout).into_owned())
            .unwrap_or_default();
        let named: BTreeSet<&str> = named
            .lines()
            .filter_map(|l| l.strip_prefix("Exograph-Write: "))
            .collect();
        let missing: Vec<String> = log_entries(root)
            .iter()
            .filter_map(|e| e["id"].as_str().map(str::to_string))
            .filter(|id| !named.contains(id.as_str()))
            .collect();
        if clean && missing.is_empty() {
            return Ok(());
        }
        if Instant::now() > deadline {
            return Err(format!(
                "after {} seconds the vault is not committed. git status:\n{open}\n{} write ids no commit names, the first: {:?}",
                PATIENCE.as_secs(),
                missing.len(),
                missing.first()
            ));
        }
        std::thread::sleep(Duration::from_millis(200));
    }
}

/// [`wait_until_committed`], or a panic that shows what the server said.
fn settle(server: &mut Server, dir: &Path, root: &Path) {
    if let Err(open) = wait_until_committed(dir, root) {
        let said: Vec<&String> = server.lines().iter().rev().take(12).rev().collect();
        panic!("{open}\nthe server's last lines: {said:#?}");
    }
}

/// A long line of words that do not repeat, so that git cannot compress the write log
/// to nothing: the larger and the less regular the writes, the longer git takes
/// between reading the write log and reading the note.
fn long_text(tag: &str) -> String {
    let mut state = tag.bytes().fold(0x9e37_79b9_7f4a_7c15_u64, |h, b| {
        (h ^ u64::from(b)).wrapping_mul(0x0100_0000_01b3)
    });
    let mut text = format!("{tag} lorem");
    for _ in 0..180 {
        state = state
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        text.push_str(&format!(" {:08x}", state >> 32));
    }
    text
}

// ---------------------------------------------------------------------------
// Evidence: one process, two sessions
// ---------------------------------------------------------------------------

/// The session that holds the indexer lease and a reader session take different paths
/// after a write (the holder indexes, the reader does not), and the same lock before
/// it. Racing on one checksum, exactly one of them wins each round, the other is told
/// the winner's checksum, and the note grows by the winner's line and nothing else.
#[test]
fn the_lease_holder_and_a_reader_never_both_win_one_checksum() {
    holder_and_reader_race(20);
}

/// The same race, 1,000 times: the count the specification's pass column names.
#[test]
#[ignore = "audit P0 evidence, slow: 1,000 rounds of two sessions racing on one checksum, about a minute"]
fn the_lease_holder_and_a_reader_never_both_win_in_a_thousand_rounds() {
    holder_and_reader_race(1000);
}

fn holder_and_reader_race(rounds: usize) {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let mut holder = session(&t, true);
    let mut reader = session(&t, false);
    assert!(holder.is_indexer() && !reader.is_indexer());
    create(&mut holder, "race.md", "Race");

    for round in 0..rounds {
        let before = note_text(&root, "race.md");
        let expected = note_checksum(before.as_bytes());
        let barrier = std::sync::Barrier::new(2);
        let run = |ctx: &mut Ctx, who: &str| {
            let args = json!({"note": "race.md", "expected_checksum": expected,
                "observations": [observation(&format!("Round {round} by the {who}"))]});
            barrier.wait();
            call_tool(ctx, "note_append", &args)
        };
        let (first, second) = std::thread::scope(|scope| {
            let a = scope.spawn(|| run(&mut holder, "holder"));
            let b = scope.spawn(|| run(&mut reader, "reader"));
            (a.join().unwrap(), b.join().unwrap())
        });
        let (won, lost) = match (first, second) {
            (Ok(won), Err(lost)) | (Err(lost), Ok(won)) => (won, lost),
            (Ok(a), Ok(b)) => panic!("round {round}: both won: {a} {b}"),
            (Err(a), Err(b)) => panic!("round {round}: both lost: {a} / {b}"),
        };
        let after = note_text(&root, "race.md");
        assert_eq!(won["checksum"], json!(note_checksum(after.as_bytes())));
        assert_eq!(lost.code(), "stale_checksum", "round {round}: {lost}");
        assert_eq!(lost.to_json()["error"]["checksum"], won["checksum"]);
        // The old note, whole, and then one new line.
        assert!(after.starts_with(before.trim_end_matches('\n')), "{after}");
        assert_eq!(after.lines().count(), before.lines().count() + 1);
        assert_eq!(after.matches(&format!("Round {round} by the")).count(), 1);
    }
    // One log entry per write that landed, each starting where another ended.
    let entries = log_entries(&root);
    assert_eq!(entries.len(), 1 + rounds);
    let afters: BTreeSet<&str> = entries.iter().filter_map(|e| e["after"].as_str()).collect();
    assert_eq!(afters.len(), 1 + rounds, "no two writes left the same note");
    for entry in &entries {
        assert!(
            entry["before"].is_null() || afters.contains(entry["before"].as_str().unwrap()),
            "{entry}"
        );
    }
    assert!(
        files_under(&root.join(VAULT))
            .iter()
            .all(|f| !f.ends_with(".tmp")),
        "a temporary file is left"
    );
}

/// Two `exograph call` processes started together with the same expected checksum:
/// exactly one lands, the other is answered `stale_checksum` with the winner's
/// checksum and exits with a failure, and the note grows by one whole line.
#[test]
#[ignore = "audit P0 evidence, slow: 500 rounds of two exograph call processes racing on one checksum, about 30 seconds"]
fn two_processes_never_both_win_one_checksum() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    call_append(
        &root,
        &json!({"note": "race.md", "title": "Race", "observations": [observation("Start")]}),
    )
    .unwrap();
    let rounds = 500;
    for round in 0..rounds {
        let before = note_text(&root, "race.md");
        let expected = note_checksum(before.as_bytes());
        let children: Vec<Child> = ["first", "second"]
            .iter()
            .map(|who| {
                let args = json!({"note": "race.md", "expected_checksum": expected,
                    "observations": [observation(&format!("Round {round} by the {who} process"))]});
                Command::new(env!("CARGO_BIN_EXE_exograph"))
                    .args(["call", "--root"])
                    .arg(&root)
                    .args(["--as", "person:alice", "note_append", &args.to_string()])
                    .stdout(Stdio::piped())
                    .stderr(Stdio::piped())
                    .spawn()
                    .unwrap()
            })
            .collect();
        let outcomes: Vec<(bool, Value)> = children
            .into_iter()
            .map(|child| {
                let out = child.wait_with_output().unwrap();
                let answer = serde_json::from_slice(&out.stdout).unwrap_or_else(|e| {
                    panic!(
                        "round {round}: {e}: {}",
                        String::from_utf8_lossy(&out.stderr)
                    )
                });
                (out.status.success(), answer)
            })
            .collect();
        let won: Vec<&Value> = outcomes.iter().filter(|o| o.0).map(|o| &o.1).collect();
        let lost: Vec<&Value> = outcomes.iter().filter(|o| !o.0).map(|o| &o.1).collect();
        assert_eq!(
            (won.len(), lost.len()),
            (1, 1),
            "round {round}: {outcomes:?}"
        );
        let after = note_text(&root, "race.md");
        assert_eq!(won[0]["checksum"], json!(note_checksum(after.as_bytes())));
        assert_eq!(lost[0]["error"]["code"], "stale_checksum", "round {round}");
        assert_eq!(lost[0]["error"]["checksum"], won[0]["checksum"]);
        assert!(after.starts_with(before.trim_end_matches('\n')), "{after}");
        assert_eq!(after.lines().count(), before.lines().count() + 1);
        assert_eq!(after.matches(&format!("Round {round} by the")).count(), 1);
    }
    assert_eq!(log_entries(&root).len(), 1 + rounds);
    assert!(
        files_under(&root.join(VAULT))
            .iter()
            .all(|f| !f.ends_with(".tmp")),
        "a temporary file is left"
    );
}

/// A session of a hosted server, over HTTP, and a session of another process race on
/// one checksum: the hosted write holds the server's own mutex and then the root
/// lock, the other process the root lock alone. Exactly one wins each round.
#[test]
#[ignore = "audit P0 evidence, slow: 150 rounds of an HTTP session and another process racing on one checksum, about 10 seconds"]
fn a_hosted_session_and_another_process_never_both_win_one_checksum() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let token = token(&root);
    let server = Server::hosted(&root);
    let mut hosted = Client::open(&server.addr, &token);
    let mut local = session(&t, false);
    create(&mut local, "race.md", "Race");

    let rounds = 150;
    let (mut hosted_won, mut local_won) = (0, 0);
    for round in 0..rounds {
        let before = note_text(&root, "race.md");
        let expected = note_checksum(before.as_bytes());
        let args = |who: &str| {
            json!({"note": "race.md", "expected_checksum": expected,
                "observations": [observation(&format!("Round {round} by the {who}"))]})
        };
        let barrier = std::sync::Barrier::new(2);
        let (over_http, in_process) = std::thread::scope(|scope| {
            let a = scope.spawn(|| {
                barrier.wait();
                hosted.call("note_append", args("hosted session"))
            });
            let b = scope.spawn(|| {
                barrier.wait();
                // An HTTP request takes a few milliseconds to reach the lock: the other
                // process starts a little later each round, so both orders occur.
                std::thread::sleep(Duration::from_micros(400 * (round as u64 % 24)));
                call_tool(&mut local, "note_append", &args("other process"))
            });
            (a.join().unwrap(), b.join().unwrap())
        });
        let after = note_text(&root, "race.md");
        let now = json!(note_checksum(after.as_bytes()));
        match (over_http, in_process) {
            (Ok(won), Err(lost)) => {
                hosted_won += 1;
                assert_eq!(won["checksum"], now);
                assert_eq!(lost.code(), "stale_checksum", "round {round}: {lost}");
                assert_eq!(lost.to_json()["error"]["checksum"], now);
            }
            (Err(lost), Ok(won)) => {
                local_won += 1;
                assert_eq!(won["checksum"], now);
                assert_eq!(lost["code"], "stale_checksum", "round {round}: {lost}");
                assert_eq!(lost["checksum"], now);
            }
            (Ok(a), Ok(b)) => panic!("round {round}: both won: {a} {b}"),
            (Err(a), Err(b)) => panic!("round {round}: both lost: {a} / {b}"),
        }
        assert!(after.starts_with(before.trim_end_matches('\n')), "{after}");
        assert_eq!(after.lines().count(), before.lines().count() + 1);
        assert_eq!(after.matches(&format!("Round {round} by the")).count(), 1);
    }
    eprintln!("the hosted session won {hosted_won} rounds, the other process {local_won}");
    assert_eq!(log_entries(&root).len(), 1 + rounds);
    drop(server);
}

// ---------------------------------------------------------------------------
// Evidence: the lock file of the writers, `<root>/.lock`
// ---------------------------------------------------------------------------

/// While another holder has `<root>/.lock`, a write does not read, log or write
/// anything: it waits. It does not delete or replace the lock file, and lands once the
/// lock is free. The holder here is this test, with the lock a writing process takes.
#[test]
fn a_write_waits_for_the_root_lock_and_never_removes_it() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let mut ctx = session(&t, false);
    create(&mut ctx, "held.md", "Held");
    let lock_path = root.join(".lock");
    let lock_was = identity(&lock_path);
    let before = note_bytes(&root, "held.md");
    let entries_before = log_entries(&root).len();

    let held = std::fs::OpenOptions::new()
        .write(true)
        .open(&lock_path)
        .unwrap();
    held.lock().unwrap();

    let (done_tx, done) = channel();
    let args = json!({"note": "held.md", "expected_checksum": note_checksum(&before),
        "observations": [observation("Written after the wait")]});
    let writer = std::thread::spawn(move || {
        let outcome = call_tool(&mut ctx, "note_append", &args);
        let _ = done_tx.send(());
        outcome
    });
    assert!(
        done.recv_timeout(Duration::from_millis(700)).is_err(),
        "the write did not wait for the lock"
    );
    assert_eq!(note_bytes(&root, "held.md"), before, "written while locked");
    assert_eq!(
        log_entries(&root).len(),
        entries_before,
        "logged while locked"
    );
    assert_eq!(identity(&lock_path), lock_was, "the lock file was replaced");

    held.unlock().unwrap();
    done.recv_timeout(PATIENCE).expect("the write lands");
    let answer = writer.join().unwrap().unwrap();
    let after = note_bytes(&root, "held.md");
    assert_eq!(answer["checksum"], json!(note_checksum(&after)));
    assert!(String::from_utf8_lossy(&after).contains("Written after the wait"));
    assert_eq!(identity(&lock_path), lock_was, "the lock file was replaced");
}

/// A process that is killed while it holds `<root>/.lock` leaves the file behind and
/// the lock free: the operating system drops the lock with the process. The next write
/// neither waits nor removes the file.
#[test]
fn a_holder_of_the_root_lock_that_is_killed_leaves_no_lock_behind() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let mut ctx = session(&t, false);
    create(&mut ctx, "killed.md", "Killed");
    let lock_path = root.join(".lock");
    let lock_was = identity(&lock_path);

    let marker = tmp.path().join("holding");
    let mut holder = Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "child_lock_holder", "--nocapture"])
        .env("EXOGRAPH_AUDIT_06A_LOCK", &lock_path)
        .env("EXOGRAPH_AUDIT_06A_MARKER", &marker)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    let deadline = Instant::now() + PATIENCE;
    while !marker.exists() {
        assert!(Instant::now() < deadline, "the child never took the lock");
        std::thread::sleep(Duration::from_millis(20));
    }
    let probe = std::fs::OpenOptions::new()
        .write(true)
        .open(&lock_path)
        .unwrap();
    assert!(
        matches!(probe.try_lock(), Err(std::fs::TryLockError::WouldBlock)),
        "the child holds the lock"
    );
    drop(probe);

    holder.kill().unwrap();
    holder.wait().unwrap();
    assert_eq!(
        identity(&lock_path),
        lock_was,
        "the lock file outlives its holder"
    );

    let started = Instant::now();
    let before = note_bytes(&root, "killed.md");
    call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "killed.md", "expected_checksum": note_checksum(&before),
            "observations": [observation("Written after the holder died")]}),
    )
    .unwrap();
    assert!(
        started.elapsed() < Duration::from_secs(20),
        "the write waited for a dead holder"
    );
    assert_eq!(identity(&lock_path), lock_was, "the lock file was replaced");
}

/// Not a test of its own: the body of the child process of the test above. Without
/// the environment that test sets, it does nothing.
#[test]
fn child_lock_holder() {
    let Some(lock) = std::env::var_os("EXOGRAPH_AUDIT_06A_LOCK") else {
        return;
    };
    let marker = PathBuf::from(std::env::var_os("EXOGRAPH_AUDIT_06A_MARKER").unwrap());
    let file = std::fs::OpenOptions::new().write(true).open(lock).unwrap();
    file.lock().unwrap();
    std::fs::write(marker, "held").unwrap();
    std::thread::sleep(Duration::from_secs(120));
}

/// The wait is bounded: after 30 seconds a write gives up with `internal`, having
/// written nothing, logged nothing and spent no write number, and the lock file is
/// still the same file.
#[test]
#[ignore = "audit P0 evidence, slow: a write gives up after 30 seconds behind a held root lock"]
fn a_write_gives_up_after_thirty_seconds_and_has_written_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let mut ctx = session(&t, false);
    create(&mut ctx, "stuck.md", "Stuck");
    let lock_path = root.join(".lock");
    let lock_was = identity(&lock_path);
    let before = note_bytes(&root, "stuck.md");
    let files_before = files_under(&root.join(VAULT));

    let held = std::fs::OpenOptions::new()
        .write(true)
        .open(&lock_path)
        .unwrap();
    held.lock().unwrap();
    let started = Instant::now();
    let args = json!({"note": "stuck.md", "expected_checksum": note_checksum(&before),
        "observations": [observation("Never lands")]});
    let error = call_tool(&mut ctx, "note_append", &args).unwrap_err();
    let waited = started.elapsed();
    assert_eq!(error.code(), "internal", "{error}");
    assert!(
        error.to_string().contains("another write has held"),
        "{error}"
    );
    assert!(
        waited >= Duration::from_secs(29) && waited < Duration::from_secs(60),
        "waited {waited:?}"
    );
    assert_eq!(note_bytes(&root, "stuck.md"), before);
    let mut files_after = files_under(&root.join(VAULT));
    files_after.sort();
    let mut files_before = files_before;
    files_before.sort();
    assert_eq!(files_after, files_before, "the failed write left a file");
    assert_eq!(log_entries(&root).len(), 1);
    assert_eq!(identity(&lock_path), lock_was);

    // The same call lands once the lock is free, under the number the failed one had.
    held.unlock().unwrap();
    let answer = call_tool(&mut ctx, "note_append", &args).unwrap();
    assert!(
        answer["write_id"].as_str().unwrap().ends_with(".2"),
        "{answer}"
    );
}

// ---------------------------------------------------------------------------
// Evidence: the indexer lease, `<root>/index/lease.lock`
// ---------------------------------------------------------------------------

/// The lease has no expiry. A holder that is stopped (SIGSTOP) for longer than the
/// other processes' wait between two looks keeps it: `exograph sync` is refused before
/// and after, a write by another process lands meanwhile, and the lock file is the
/// same file throughout. Once the holder is gone the lease is free.
#[test]
#[ignore = "audit P0 evidence, slow: a stopped lease holder keeps the lease for 7 seconds"]
fn a_stopped_lease_holder_keeps_the_lease() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let root_arg = root.to_str().unwrap().to_string();
    call_append(
        &root,
        &json!({"note": "lease.md", "title": "Lease", "observations": [observation("Start")]}),
    )
    .unwrap();

    let mut holder = Server::stdio(&root);
    assert!(
        holder.lines().iter().any(|l| l.ends_with(" as indexer")),
        "{:?}",
        holder.lines()
    );
    let lease_path = root.join("index/lease.lock");
    let lease_was = identity(&lease_path);
    let refused = |when: &str| {
        let out = exograph(&["sync", "--root", &root_arg, "--no-fetch"]);
        let stderr = String::from_utf8_lossy(&out.stderr).into_owned();
        assert!(!out.status.success(), "{when}: sync took the lease");
        assert!(stderr.contains("lease.lock"), "{when}: {stderr}");
    };
    refused("while the holder runs");

    holder.signal("STOP");
    std::thread::sleep(Duration::from_secs(7));
    refused("after the holder was stopped for 7 seconds");
    assert_eq!(
        identity(&lease_path),
        lease_was,
        "the lease file was replaced"
    );
    // A write needs the root lock, not the lease: it lands beside a stopped holder.
    let before = note_bytes(&root, "lease.md");
    call_append(
        &root,
        &json!({"note": "lease.md", "expected_checksum": note_checksum(&before),
            "observations": [observation("Written beside a stopped indexer")]}),
    )
    .unwrap();
    holder.signal("CONT");
    refused("after the holder was resumed");

    drop(holder);
    let out = exograph(&["sync", "--root", &root_arg, "--no-fetch"]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert_eq!(
        identity(&lease_path),
        lease_was,
        "the lease file was replaced"
    );
}

/// `rm -rf index/` takes the lease file from under its holder (contract 1 calls the
/// deletion always safe). Two servers share the root, and writes go on throughout by a
/// third process. The holder notices, gives the lease up and asks again; afterwards
/// exactly one process holds the lease on the new file, no write was lost or refused
/// (the lock of the writers is outside `index/`), and the rebuilt index catches up
/// with every line.
#[test]
#[ignore = "audit P0 evidence, slow: the lease is handed over after rm -rf index/, about 10 seconds"]
fn deleting_the_index_hands_the_lease_over_and_loses_no_write() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let root_arg = root.to_str().unwrap().to_string();
    call_append(
        &root,
        &json!({"note": "gone.md", "title": "Gone", "observations": [observation("Start")]}),
    )
    .unwrap();
    let mut first = Server::stdio(&root);
    let mut second = Server::stdio(&root);
    assert!(first.lines().iter().any(|l| l.ends_with(" as indexer")));
    assert!(second.lines().iter().any(|l| l.ends_with(" as reader")));
    let lock_was = identity(&root.join(".lock"));

    let stop = AtomicBool::new(false);
    let written = std::thread::scope(|scope| {
        let writer = scope.spawn(|| {
            let mut written = 0;
            while !stop.load(Ordering::Relaxed) {
                let before = note_bytes(&root, "gone.md");
                call_append(
                    &root,
                    &json!({"note": "gone.md", "expected_checksum": note_checksum(&before),
                        "observations": [observation(&format!("Line {written} of the writer"))]}),
                )
                .unwrap_or_else(|e| panic!("write {written} failed: {e}"));
                written += 1;
            }
            written
        });
        std::thread::sleep(Duration::from_millis(300));
        std::fs::remove_dir_all(root.join("index")).unwrap();
        first.wait_for_line("giving the lease up");
        // Whichever asked first has it now; the other stays a reader.
        let deadline = Instant::now() + PATIENCE;
        loop {
            let took = |s: &mut Server| {
                s.lines()
                    .iter()
                    .filter(|l| l.contains("took the indexer lease"))
                    .count()
            };
            if took(&mut first) + took(&mut second) >= 1 {
                break;
            }
            assert!(Instant::now() < deadline, "nobody took the lease");
            std::thread::sleep(Duration::from_millis(100));
        }
        std::thread::sleep(Duration::from_secs(3));
        stop.store(true, Ordering::Relaxed);
        writer.join().unwrap()
    });
    let took = first
        .lines()
        .iter()
        .chain(second.lines().iter())
        .filter(|l| l.contains("took the indexer lease"))
        .count();
    assert_eq!(took, 1, "{:?} {:?}", first.lines(), second.lines());
    let out = exograph(&["sync", "--root", &root_arg, "--no-fetch"]);
    assert!(!out.status.success(), "a third process took the lease");
    assert!(root.join("index/lease.lock").is_file());

    assert!(written > 0);
    let text = note_text(&root, "gone.md");
    for n in 0..written {
        assert_eq!(
            text.matches(&format!("Line {n} of the writer #stated"))
                .count(),
            1,
            "line {n}"
        );
    }
    assert_eq!(log_entries(&root).len(), 1 + written);
    assert_eq!(identity(&root.join(".lock")), lock_was);

    // The index was deleted and rebuilt beside the writes: whoever holds the lease now
    // catches up with every line.
    let deadline = Instant::now() + PATIENCE;
    loop {
        let out = exograph(&[
            "call",
            "--root",
            &root_arg,
            "--as",
            "person:alice",
            "status",
            "{}",
        ]);
        let lines = serde_json::from_slice::<Value>(&out.stdout)
            .ok()
            .and_then(|status| status["vault"]["lines"].as_u64());
        if lines == Some(1 + written as u64) {
            break;
        }
        assert!(
            Instant::now() < deadline,
            "the index holds {lines:?} lines, the note {}",
            1 + written
        );
        std::thread::sleep(Duration::from_millis(300));
    }
}

/// Inside the process that holds the lease, two threads index the vault: the indexer
/// thread, and the thread of a `note_append` call right after its write. Nothing but
/// SQLite stands between them. When both create the catalog at the same moment, one
/// may fail with a passing SQLite error (the tool call ignores it, the indexer says so
/// and tries again at its next tick); at least one succeeds, and the catalog on disk
/// then holds the vault whole. This calls the index pass directly, as both threads do.
#[test]
fn two_index_passes_of_the_lease_holder_at_once_leave_a_whole_catalog() {
    use exograph::store::{Catalog, sync_vault};
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let mut ctx = session(&t, false);
    create(&mut ctx, "a.md", "A");
    let lease = t.lease();
    let mut failed: BTreeMap<String, usize> = BTreeMap::new();
    for round in 0..100 {
        for suffix in ["", "-wal", "-shm"] {
            let _ = std::fs::remove_file(root.join(format!("index/catalog-v1.sqlite{suffix}")));
        }
        let barrier = std::sync::Barrier::new(2);
        let pass = || {
            barrier.wait();
            sync_vault(&t.root, &lease).map(|stats| stats.lines)
        };
        let (first, second) = std::thread::scope(|scope| {
            let a = scope.spawn(pass);
            let b = scope.spawn(pass);
            (a.join().unwrap(), b.join().unwrap())
        });
        for outcome in [&first, &second] {
            match outcome {
                Ok(lines) => assert_eq!(*lines, 1, "round {round}"),
                Err(e) => {
                    assert_eq!(e.code(), "internal", "round {round}: {e}");
                    *failed.entry(e.to_string()).or_default() += 1;
                }
            }
        }
        assert!(
            first.is_ok() || second.is_ok(),
            "round {round}: both passes failed: {first:?} {second:?}"
        );
        let catalog = Catalog::open_ro(&t.root).unwrap();
        let lines: i64 = catalog
            .conn
            .query_row("SELECT count(*) FROM obs", [], |r| r.get(0))
            .unwrap();
        assert_eq!(lines, 1, "round {round}: the catalog on disk");
    }
    eprintln!("passes that failed, by message: {failed:?}");
}

// ---------------------------------------------------------------------------
// Evidence: a hosted server, its commit tick and git beside it
// ---------------------------------------------------------------------------

/// One hosted server, three HTTP sessions writing to one note as fast as they can, the
/// commit tick every second, the indexer every second, and `git status` run in a loop
/// in the vault as its owner might. Nothing deadlocks, no line is lost or doubled,
/// every write id ends in a commit, every commit holds whole writes only, and git's
/// own `index.lock` is not left behind.
#[test]
#[ignore = "audit P0 evidence, slow: hosted writers, the commit tick and git status in a loop, about 15 seconds"]
fn hosted_writers_the_commit_tick_and_git_status_in_a_loop_lose_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let vault = root.join(VAULT);
    let token = token(&root);
    let mut server = Server::hosted(&root);
    Client::open(&server.addr, &token).append_until_it_lands(&root, "busy.md", "Start");

    let (writers, each) = (3, 80);
    let addr = server.addr.clone();
    let stop = AtomicBool::new(false);
    let status_runs = std::thread::scope(|scope| {
        let looker = scope.spawn(|| {
            let mut runs = 0;
            while !stop.load(Ordering::Relaxed) {
                if vault.join(".git").exists() {
                    let _ = Command::new("git")
                        .arg("-C")
                        .arg(&vault)
                        .arg("status")
                        .output();
                    runs += 1;
                }
            }
            runs
        });
        let handles: Vec<_> = (0..writers)
            .map(|w| {
                let (addr, token, root) = (&addr, &token, &root);
                scope.spawn(move || {
                    let mut client = Client::open(addr, token);
                    for n in 0..each {
                        client.append_until_it_lands(
                            root,
                            "busy.md",
                            &long_text(&format!("Writer {w} line {n}")),
                        );
                    }
                })
            })
            .collect();
        for handle in handles {
            handle.join().unwrap();
        }
        settle(&mut server, &vault, &root);
        stop.store(true, Ordering::Relaxed);
        looker.join().unwrap()
    });
    assert!(status_runs > 10, "git status ran {status_runs} times");
    eprintln!(
        "git status ran {status_runs} times beside {} commits; the server said:\n{}",
        git_text(&vault, &["rev-list", "--count", "HEAD"]).trim(),
        server.lines().join("\n")
    );

    let text = note_text(&root, "busy.md");
    for w in 0..writers {
        for n in 0..each {
            assert_eq!(
                text.matches(&format!("Writer {w} line {n} lorem")).count(),
                1,
                "writer {w} line {n}"
            );
        }
    }
    assert_eq!(log_entries(&root).len(), 1 + writers * each);
    assert!(git_text(&vault, &["rev-list", "--count", "HEAD"]).trim() != "0");
    assert_eq!(commits_with_half_a_write(&vault), Vec::<String>::new());
    assert!(!vault.join(".git/index.lock").exists());
    drop(server);
}

/// A stale `index.lock` in a vault's `.git`, as a killed git leaves it, stops the
/// commits and nothing else: writes still land, the server tries again at every tick,
/// and it never deletes the file. Once its owner removes it, the next tick commits
/// every write made meanwhile, each with its id.
#[test]
#[ignore = "audit P0 evidence, slow: a stale index.lock beside a hosted server, about 10 seconds"]
fn a_stale_index_lock_stops_commits_not_writes_and_is_never_deleted() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let vault = root.join(VAULT);
    let token = token(&root);
    let mut server = Server::hosted(&root);
    let mut client = Client::open(&server.addr, &token);
    client.append_until_it_lands(&root, "stale.md", "Start");
    settle(&mut server, &vault, &root);
    let commits = git_text(&vault, &["rev-list", "--count", "HEAD"]);

    let stale = vault.join(".git/index.lock");
    std::fs::write(&stale, b"left by a git that was killed").unwrap();
    let stale_was = identity(&stale);
    for n in 0..3 {
        client.append_until_it_lands(&root, "stale.md", &format!("Behind the lock {n}"));
    }
    // Three ticks at least: each fails, says so, and leaves the file alone.
    server.wait_for_line("could not commit vault person/alice, will retry");
    server.wait_for_line("could not commit vault person/alice, will retry");
    server.wait_for_line("could not commit vault person/alice, will retry");
    assert_eq!(identity(&stale), stale_was, "index.lock was replaced");
    assert_eq!(
        std::fs::read(&stale).unwrap(),
        b"left by a git that was killed"
    );
    assert_eq!(git_text(&vault, &["rev-list", "--count", "HEAD"]), commits);
    assert!(note_text(&root, "stale.md").contains("Behind the lock 2"));

    std::fs::remove_file(&stale).unwrap();
    settle(&mut server, &vault, &root);
    assert_eq!(commits_with_half_a_write(&vault), Vec::<String>::new());
    assert_eq!(log_entries(&root).len(), 4);
}

// ---------------------------------------------------------------------------
// Candidate: the hosted commit and a writer in another process
// ---------------------------------------------------------------------------

/// A hosted server commits each vault "with no write running" (contract 7.7). It
/// holds off its own writes with a mutex inside the process; the commit does not take
/// `<root>/.lock`, the lock that writers of other processes hold. So a write by
/// another process on the same root (an `exograph call`, a stdio server, a second
/// hosted server) can run while git reads the vault, and the commit then holds half of
/// that write: the note without its log line, the log line without the note, or the
/// temporary file.
///
/// Here the other process is this test, writing through the call path `exograph call`
/// uses, while one HTTP session writes a small note so that every tick has something
/// to commit.
#[test]
#[ignore = "audit P0 finding P0-06a-1: a hosted commit can hold half of a write made by another process on the root"]
fn a_hosted_commit_holds_no_half_of_a_write_by_another_process() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let vault = root.join(VAULT);
    let token = token(&root);
    let mut server = Server::hosted(&root);
    let mut hosted = Client::open(&server.addr, &token);
    hosted.append_until_it_lands(&root, "hosted.md", "Start");

    // The second process: a reader session, as `exograph call` opens one.
    let mut local = session(&t, false);
    let stop = AtomicBool::new(false);
    let local_writes = std::thread::scope(|scope| {
        let ticker = scope.spawn(|| {
            let mut n = 0;
            while !stop.load(Ordering::Relaxed) {
                hosted.append_until_it_lands(&root, "hosted.md", &format!("Hosted line {n}"));
                n += 1;
                std::thread::sleep(Duration::from_millis(150));
            }
        });
        let started = Instant::now();
        let mut written = 0;
        while started.elapsed() < Duration::from_secs(15) {
            // A new note every 20 writes keeps each note small.
            let note = format!("local/n{}.md", written / 20);
            let mut args = json!({"note": note, "observations": (0..10)
                .map(|i| observation(&long_text(&format!("Local write {written} line {i}"))))
                .collect::<Vec<_>>()});
            match std::fs::read(vault.join(&note)) {
                Ok(bytes) => args["expected_checksum"] = json!(note_checksum(&bytes)),
                Err(_) => args["title"] = json!(format!("Local {}", written / 20)),
            }
            call_tool(&mut local, "note_append", &args)
                .unwrap_or_else(|e| panic!("local write {written}: {e}"));
            written += 1;
        }
        stop.store(true, Ordering::Relaxed);
        ticker.join().unwrap();
        written
    });
    // One more hosted write, so that a last tick commits whatever is left.
    hosted.append_until_it_lands(&root, "hosted.md", "Last");
    settle(&mut server, &vault, &root);

    let commits = git_text(&vault, &["rev-list", "--count", "HEAD"]);
    let wrong = commits_with_half_a_write(&vault);
    eprintln!(
        "{} commits, {local_writes} writes by the other process, {} commits with half a write; the server said:\n{}",
        commits.trim(),
        wrong.len(),
        server.lines().join("\n")
    );
    assert!(
        wrong.is_empty(),
        "{} commits, {local_writes} writes by the other process; commits that hold half a write:\n{}",
        commits.trim(),
        wrong.join("\n")
    );
    drop(server);
}

/// The same defect with nothing but hosted servers: two `exograph serve --http`
/// processes on one root. Each holds off its own writes while it commits, and neither
/// holds off the other's. One session writes to the second server as fast as it can;
/// one writes a small note to the first so that its every tick has something to commit.
#[test]
#[ignore = "audit P0 finding P0-06a-1: a hosted commit can hold half of a write made by a second hosted server on the root"]
fn a_hosted_commit_holds_no_half_of_a_write_by_a_second_hosted_server() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_path_buf();
    let vault = root.join(VAULT);
    let token = token(&root);
    let mut first = Server::hosted(&root);
    let mut second = Server::hosted(&root);
    let mut slow = Client::open(&first.addr, &token);
    slow.append_until_it_lands(&root, "hosted.md", "Start");
    let mut fast = Client::open(&second.addr, &token);

    let stop = AtomicBool::new(false);
    let fast_writes = std::thread::scope(|scope| {
        let ticker = scope.spawn(|| {
            let mut n = 0;
            while !stop.load(Ordering::Relaxed) {
                slow.append_until_it_lands(&root, "hosted.md", &format!("Hosted line {n}"));
                n += 1;
                std::thread::sleep(Duration::from_millis(150));
            }
        });
        let started = Instant::now();
        let mut written = 0;
        while started.elapsed() < Duration::from_secs(15) {
            let note = format!("second/n{}.md", written / 20);
            let mut args = json!({"note": note, "observations": (0..10)
                .map(|i| observation(&long_text(&format!("Second server write {written} line {i}"))))
                .collect::<Vec<_>>()});
            match std::fs::read(vault.join(&note)) {
                Ok(bytes) => args["expected_checksum"] = json!(note_checksum(&bytes)),
                Err(_) => args["title"] = json!(format!("Second {}", written / 20)),
            }
            fast.call("note_append", args)
                .unwrap_or_else(|e| panic!("write {written} to the second server: {e}"));
            written += 1;
        }
        stop.store(true, Ordering::Relaxed);
        ticker.join().unwrap();
        written
    });
    slow.append_until_it_lands(&root, "hosted.md", "Last");
    settle(&mut first, &vault, &root);

    let commits = git_text(&vault, &["rev-list", "--count", "HEAD"]);
    let wrong = commits_with_half_a_write(&vault);
    eprintln!(
        "{} commits, {fast_writes} writes through the second server, {} commits with half a write; the first server said:\n{}\nthe second server said:\n{}",
        commits.trim(),
        wrong.len(),
        first.lines().join("\n"),
        second.lines().join("\n")
    );
    assert!(
        wrong.is_empty(),
        "{} commits, {fast_writes} writes through the second server; commits that hold half a write:\n{}",
        commits.trim(),
        wrong.join("\n")
    );
}
