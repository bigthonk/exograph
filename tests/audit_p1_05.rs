//! Audit P1, check 1.5 (unbounded channels and fan-out; queues and maps that grow per
//! request or per session in the long-lived server), on commit b0ae803.
//!
//! Everything here goes through the built binary: `exograph serve --http 127.0.0.1:0`
//! in a child process, spoken to over plain `std::net::TcpStream`, one request per
//! connection, with credentials issued by `exograph credential issue`.
//!
//! An ignored test whose reason starts "audit P1 finding" asserts the CORRECT behaviour
//! and FAILS on b0ae803: it is the reproducer of that finding. An ignored test whose
//! reason starts "audit P1 evidence, slow" is a hostile case the code handles correctly
//! but takes more than a few seconds. The other tests are hostile cases handled
//! correctly, and pass.
//!
//! Run:
//!   cargo test --locked --test audit_p1_05                 (the passing evidence)
//!   cargo test --locked --test audit_p1_05 -- --ignored    (findings and slow evidence)

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::store::testkit::TestRoot;
use serde_json::{Value, json};

/// How long one answer may take. Generous: the suite runs many processes at once.
const ANSWER: Duration = Duration::from_secs(60);

const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]
"#;

fn root() -> (tempfile::TempDir, PathBuf) {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    let dir = t.root.dir().to_path_buf();
    (tmp, dir)
}

/// The token of a fresh credential for `who`.
fn issue(root: &Path, who: &str) -> String {
    let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(["credential", "issue", "--root"])
        .arg(root)
        .args(["--as", who])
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

/// One `exograph serve --http` process. With `fd_limit`, it runs under
/// `ulimit -n <fd_limit>`, as a service with a small descriptor limit does.
struct Server {
    child: Child,
    addr: String,
    _stderr: std::sync::Mutex<Receiver<String>>,
}

impl Server {
    fn start(root: &Path, fd_limit: Option<u32>) -> Server {
        let bin = env!("CARGO_BIN_EXE_exograph");
        let mut command = match fd_limit {
            Some(n) => {
                let mut c = Command::new("sh");
                c.arg("-c")
                    .arg(format!("ulimit -n {n} && exec \"$0\" \"$@\""))
                    .arg(bin);
                c
            }
            None => Command::new(bin),
        };
        let mut child = command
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
        Server {
            child,
            addr,
            _stderr: std::sync::Mutex::new(rx),
        }
    }

    /// The server's resident memory in KiB, as `ps` reports it.
    fn rss_kib(&self) -> u64 {
        let out = Command::new("ps")
            .args(["-o", "rss=", "-p", &self.child.id().to_string()])
            .output()
            .expect("run ps");
        String::from_utf8_lossy(&out.stdout).trim().parse().unwrap()
    }

    /// One POST to `/mcp`; the status, the session header and the body. With `id`,
    /// reading stops once the event stream holds the response with that id.
    fn post(&self, token: &str, session: Option<&str>, body: &Value, id: Option<u64>) -> Answer {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let body = body.to_string();
        let mut head = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\n\
             Authorization: Bearer {token}\r\nContent-Type: application/json\r\n\
             Accept: application/json, text/event-stream\r\nContent-Length: {}\r\n",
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
        let status: u16 = line.split(' ').nth(1).unwrap_or("0").parse().unwrap_or(0);
        let mut session_id = None;
        let mut chunked = false;
        let mut length = None;
        loop {
            line.clear();
            if reader.read_line(&mut line).unwrap_or(0) == 0 {
                break;
            }
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            let (name, value) = l.split_once(':').unwrap();
            let (name, value) = (name.to_ascii_lowercase(), value.trim().to_string());
            match name.as_str() {
                "mcp-session-id" => session_id = Some(value),
                "transfer-encoding" => chunked = value.eq_ignore_ascii_case("chunked"),
                "content-length" => length = value.parse::<usize>().ok(),
                _ => {}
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
            reader.read_exact(&mut bytes).unwrap();
            text = String::from_utf8_lossy(&bytes).into_owned();
        }
        Answer {
            status,
            session: session_id,
            body: text,
        }
    }

    /// Opens an MCP session with `token`: its id, or the status of the refusal.
    fn open(&self, token: &str) -> Result<String, Answer> {
        let answer = self.post(
            token,
            None,
            &json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "audit-p1-05", "version": "0.1"}
            }}),
            Some(1),
        );
        let Some(session) = answer.session.clone().filter(|_| answer.status == 200) else {
            return Err(answer);
        };
        let note = self.post(
            token,
            Some(&session),
            &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            None,
        );
        if note.status != 202 {
            return Err(note);
        }
        Ok(session)
    }

    /// `tools/call` in `session`: the result, or the answer when there is none.
    fn call(&self, token: &str, session: &str, tool: &str, args: Value) -> Result<Value, Answer> {
        let answer = self.post(
            token,
            Some(session),
            &json!({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                    "params": {"name": tool, "arguments": args}}),
            Some(7),
        );
        match message_with_id(&answer.body, 7) {
            Some(m) if answer.status == 200 => Ok(m["result"].clone()),
            _ => Err(answer),
        }
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[derive(Debug)]
struct Answer {
    status: u16,
    session: Option<String>,
    body: String,
}

/// The JSON-RPC message with `id` in an event stream's `data:` lines.
fn message_with_id(body: &str, id: u64) -> Option<Value> {
    body.lines()
        .filter_map(|l| l.strip_prefix("data:"))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id))
}

/// A token of the right shape for credential id `id` whose secret is wrong.
fn wrong_token(id: &str) -> String {
    format!("exg_{id}_{}", "0".repeat(64))
}

/// The status of a bare GET with `token`, which is all a token check needs.
fn status_with(addr: &str, token: &str) -> u16 {
    let mut stream = TcpStream::connect(addr).unwrap();
    stream.set_read_timeout(Some(ANSWER)).unwrap();
    write!(
        stream,
        "GET /nowhere HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nAuthorization: Bearer {token}\r\n\r\n",
        addr
    )
    .unwrap();
    let mut line = String::new();
    BufReader::new(stream).read_line(&mut line).unwrap();
    line.split(' ').nth(1).unwrap_or("0").parse().unwrap_or(0)
}

/// Sends a wrong token for each id in `ids` from `threads` threads at once.
fn fail_ids(addr: &str, ids: Vec<String>, threads: usize) {
    let per = ids.len().div_ceil(threads);
    std::thread::scope(|scope| {
        for part in ids.chunks(per) {
            scope.spawn(move || {
                for id in part {
                    let status = status_with(addr, &wrong_token(id));
                    assert!(status == 401 || status == 429, "{id}: {status}");
                }
            });
        }
    });
}

// ---------------------------------------------------------------------------
// Findings
// ---------------------------------------------------------------------------

/// P1-05-1. The hosted server has no limit on MCP sessions. Each session that has run
/// a tool keeps its own read-only connection to the catalog (two descriptors), and a
/// session lives until it has been idle for five minutes. One credential holder opens
/// sessions until the process runs out of descriptors; the server then cannot read the
/// credential files, so every request of every other client, with a good token, is
/// answered 401.
#[test]
fn one_credential_cannot_exhaust_the_servers_descriptors_with_sessions() {
    let (_tmp, root) = root();
    let attacker = issue(&root, "person:bob");
    let victim = issue(&root, "person:alice");
    let server = Server::start(&root, Some(256));
    // The victim's session, opened before anything else happens.
    let early = server.open(&victim).expect("the victim opens a session");
    let mut opened = 0;
    for _ in 0..200 {
        let Ok(session) = server.open(&attacker) else {
            break;
        };
        // Any tool that reads the index opens the session's catalog connection.
        let _ = server.call(&attacker, &session, "search", json!({"query": "pricing"}));
        opened += 1;
    }
    eprintln!("the attacker opened {opened} sessions");
    let late = server.open(&victim);
    assert!(
        late.is_ok(),
        "after {opened} sessions of another credential, the victim cannot open a session: {late:?}"
    );
    let status = server.call(&victim, &early, "status", json!({}));
    assert!(
        status.as_ref().is_ok_and(|r| r["isError"] == false),
        "after {opened} sessions of another credential, the victim's own session is refused: {status:?}"
    );
}

/// P1-05-1, the memory side. Opening sessions (initialize only, no tool call) has no
/// limit, and each costs about 100 KiB of resident memory until it has been idle for
/// five minutes.
#[test]
fn one_credentials_idle_sessions_take_bounded_memory() {
    let (_tmp, root) = root();
    let token = issue(&root, "person:bob");
    let server = Server::start(&root, None);
    let warm = server.open(&token).expect("a session");
    drop(warm);
    let before = server.rss_kib();
    let mut refused = 0;
    for _ in 0..2000 {
        if server.open(&token).is_err() {
            refused += 1;
        }
    }
    let after = server.rss_kib();
    eprintln!(
        "2000 opens ({refused} refused): resident memory {before} KiB -> {after} KiB, +{} KiB",
        after.saturating_sub(before)
    );
    assert!(
        after.saturating_sub(before) < 64 * 1024,
        "2000 idle sessions of one credential grew the server by {} KiB",
        after.saturating_sub(before)
    );
}

/// P1-05-2. Opening a session prunes the server's session map with a scan of the live
/// sessions for each entry (`Vec::contains` inside `HashMap::retain`, src/mcp/http.rs),
/// so the cost of one open grows with the square of the sessions alive, and it runs on
/// the server's only runtime thread under a lock. Opening session 2,500 should not take
/// many times as long as opening session 200.
#[test]
#[ignore = "audit P1 evidence, cannot run since the fix: it opens 2,500 sessions with one credential, past the session cap; fixed by mcp: a credential may have 32 hosted sessions and the server 128, kept in a hash set"]
fn opening_a_session_does_not_get_slower_with_the_sessions_alive() {
    let (_tmp, root) = root();
    let token = issue(&root, "person:bob");
    let server = Server::start(&root, None);
    let mut times = Vec::new();
    for _ in 0..2500 {
        let started = Instant::now();
        server.open(&token).expect("a session");
        times.push(started.elapsed());
    }
    let median = |slice: &[Duration]| {
        let mut s = slice.to_vec();
        s.sort();
        s[s.len() / 2]
    };
    let early = median(&times[100..200]);
    let late = median(&times[2400..2500]);
    eprintln!("median open: sessions 100-200 {early:?}, sessions 2400-2500 {late:?}");
    assert!(
        late <= early * 4 + Duration::from_millis(2),
        "opening session 2,500 takes {late:?}, opening session 200 {early:?}"
    );
}

/// The root of the exchange test: alice, and three agents that may act for her, so a
/// chain is at most four long and each credential may exchange for any agent not yet
/// in its chain.
const AGENTS: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]

[agents.a1]
owner = "person:alice"

[agents.a2]
owner = "person:alice"

[agents.a3]
owner = "person:alice"
"#;

/// `POST /credential/exchange` for `agent` with `token`: the status, the time the
/// answer took, and the new token when there is one.
fn exchange(addr: &str, token: &str, agent: &str) -> (u16, Duration, Option<String>) {
    let body = json!({ "agent": agent }).to_string();
    let started = Instant::now();
    let mut stream = TcpStream::connect(addr).unwrap();
    stream.set_read_timeout(Some(ANSWER)).unwrap();
    write!(
        stream,
        "POST /credential/exchange HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n\
         Authorization: Bearer {token}\r\nContent-Type: application/json\r\n\
         Content-Length: {}\r\n\r\n{body}",
        body.len()
    )
    .unwrap();
    let mut answer = String::new();
    stream.read_to_string(&mut answer).unwrap();
    let took = started.elapsed();
    let status = answer.split(' ').nth(1).unwrap_or("0").parse().unwrap_or(0);
    let token = answer
        .split_once("\r\n\r\n")
        .and_then(|(_, b)| serde_json::from_str::<Value>(b).ok())
        .and_then(|v| v["token"].as_str().map(str::to_string));
    (status, took, token)
}

/// P1-05-3. `MAX_EXCHANGES_PER_WINDOW` (10) is counted per parent credential, and an
/// exchanged credential may exchange again, so one issued credential fans out to
/// 10 + 100 + 1,000 credentials with three agents, each a file in `credentials/` that
/// stays for two hours. Every exchange first lists and parses every credential file
/// (`credential::prune` from `Hosted::exchange`, on the server's only runtime thread),
/// so each exchange costs time proportional to the files already there: the requests
/// grow the store, and the store makes every later exchange slower. The last hundred
/// of 1,110 exchanges should not take many times as long as the first hundred.
#[test]
#[ignore = "audit P1 evidence, cannot run since the fix: it expects all 1,110 exchanges of one line to succeed, past the per-line count; fixed by mcp: exchanges are counted per issued credential and do no file work on the runtime thread"]
fn exchanges_from_one_credential_stay_bounded_and_do_not_slow_down() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), AGENTS);
    let root = t.root.dir().to_path_buf();
    let alice = issue(&root, "person:alice");
    let server = Server::start(&root, None);
    let mut times = Vec::new();
    // Each level: every credential of the level before exchanges ten times.
    let mut level = vec![(alice, Vec::<&str>::new())];
    for depth in 0..3 {
        let mut next = Vec::new();
        for (token, used) in &level {
            for i in 0..10 {
                let free: Vec<&str> = ["a1", "a2", "a3"]
                    .into_iter()
                    .filter(|a| !used.contains(a))
                    .collect();
                let agent = free[i % free.len()];
                let (status, took, child) = exchange(&server.addr, token, agent);
                assert_eq!(status, 200, "exchange at depth {depth} refused");
                times.push(took);
                let mut chain = used.clone();
                chain.push(agent);
                next.push((child.unwrap(), chain));
            }
        }
        level = next;
    }
    let files = std::fs::read_dir(root.join("credentials")).unwrap().count();
    let median = |slice: &[Duration]| {
        let mut s = slice.to_vec();
        s.sort();
        s[s.len() / 2]
    };
    let early = median(&times[..100]);
    let late = median(&times[times.len() - 100..]);
    eprintln!(
        "{} exchanges from one issued credential, {files} credential files; \
         median exchange: first 100 {early:?}, last 100 {late:?}",
        times.len()
    );
    assert!(
        late <= early * 4 + Duration::from_millis(5),
        "with {files} credential files an exchange takes {late:?}; the first ones took {early:?}"
    );
}

// ---------------------------------------------------------------------------
// Evidence: hostile cases handled correctly
// ---------------------------------------------------------------------------

/// The connection map is bounded and gives places back: 200 idle connections at once
/// (more than MAX_CONNECTIONS, 128), then dropped; a good request is served after.
#[test]
fn idle_connections_beyond_the_cap_are_given_back() {
    let (_tmp, root) = root();
    let token = issue(&root, "person:alice");
    let server = Server::start(&root, None);
    let idle: Vec<TcpStream> = (0..200)
        .filter_map(|_| TcpStream::connect(&server.addr).ok())
        .collect();
    assert!(!idle.is_empty());
    drop(idle);
    // The server sees the closes asynchronously; a good request gets in soon.
    let deadline = Instant::now() + Duration::from_secs(10);
    let session = loop {
        match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| server.open(&token))) {
            Ok(Ok(session)) => break session,
            _ if Instant::now() < deadline => std::thread::sleep(Duration::from_millis(50)),
            other => panic!("no session after the idle connections closed: {other:?}"),
        }
    };
    let status = server.call(&token, &session, "status", json!({})).unwrap();
    assert_eq!(status["isError"], false, "{status}");
}

/// The failed-attempt maps: an id locked by ten wrong tokens stays locked while 150
/// other ids fail from the same source, and a good token still gets in.
#[test]
fn many_failing_ids_do_not_lift_a_lock_or_lock_out_a_good_token() {
    let (_tmp, root) = root();
    let good = issue(&root, "person:alice");
    let server = Server::start(&root, None);
    for _ in 0..10 {
        assert_eq!(status_with(&server.addr, &wrong_token("aaaaaaaaaaaa")), 401);
    }
    assert_eq!(status_with(&server.addr, &wrong_token("aaaaaaaaaaaa")), 429);
    let ids: Vec<String> = (0..150).map(|i| format!("b{i:011x}")).collect();
    fail_ids(&server.addr, ids, 50);
    assert_eq!(
        status_with(&server.addr, &wrong_token("aaaaaaaaaaaa")),
        429,
        "the lock was lifted"
    );
    assert_eq!(
        status_with(&server.addr, &good),
        404,
        "a good token is let in"
    );
}

/// The failed-attempt maps stop growing through the endpoint. 6,000 distinct
/// credential ids fail (more than MAX_COUNTED_IDS, 4,096), which also brings the
/// allocator to its high-water mark for 100 connections at once; then 6,000 more
/// distinct ids fail, and resident memory grows by less than 4 MiB in that second
/// round. A good token still gets in. This is weak evidence on its own (an unbounded
/// map would grow by about 1 MiB here); the bound itself is the code at
/// src/mcp/http.rs:263-279 and the unit test `counting_ids_takes_bounded_memory`.
#[test]
#[ignore = "audit P1 evidence, slow: 12,000 failing credential ids through HTTP"]
fn failing_ids_stop_growing_memory_after_the_cap() {
    let (_tmp, root) = root();
    let good = issue(&root, "person:alice");
    let server = Server::start(&root, None);
    let start = server.rss_kib();
    let first: Vec<String> = (0..6000).map(|i| format!("d{i:011x}")).collect();
    fail_ids(&server.addr, first, 100);
    let warm = server.rss_kib();
    let second: Vec<String> = (0..6000).map(|i| format!("e{i:011x}")).collect();
    fail_ids(&server.addr, second, 100);
    let after = server.rss_kib();
    eprintln!(
        "failing ids: resident memory {start} KiB, {warm} KiB after 6000, {after} KiB after 12000"
    );
    assert!(
        after.saturating_sub(warm) < 4 * 1024,
        "the second 6000 ids grew the server from {warm} KiB to {after} KiB"
    );
    assert_eq!(
        status_with(&server.addr, &good),
        404,
        "a good token is let in"
    );
}

/// Many concurrent requests: 24 clients at once, each in its own session, make eight
/// tool calls each. Every call is answered, and a fresh client is served after. Over
/// HTTP the in-flight requests are bounded by `MAX_CONNECTIONS` (128).
#[test]
fn many_concurrent_sessions_and_calls_are_all_answered() {
    let (_tmp, root) = root();
    let token = issue(&root, "person:alice");
    let server = Server::start(&root, None);
    std::thread::scope(|scope| {
        for _ in 0..24 {
            scope.spawn(|| {
                let session = server.open(&token).expect("a session");
                for _ in 0..8 {
                    let r = server
                        .call(&token, &session, "search", json!({"query": "pricing"}))
                        .expect("an answer");
                    assert!(r.is_object(), "{r}");
                }
            });
        }
    });
    let session = server.open(&token).expect("a session after the burst");
    let status = server.call(&token, &session, "status", json!({})).unwrap();
    assert_eq!(status["isError"], false, "{status}");
}
