//! The HTTP transport: at the handler, with requests parsed by `exo_http`, and over
//! loopback with a real server.

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use exo_access::{Chain, CredentialStore, MemStore, RandomSource, credential};
use exo_config::Config;
use exo_http::{Admission, Body, EventStream, Handler, Limits, Next};
use exo_json::Value;

use super::http_cases::CASES;
use super::{Stub, j, server, stub};
use crate::http::{Host, Hosted, Settings, exchange_agent, parse_event_id, uuid_v4};
use crate::limits::SessionCaps;

/// A credential store every handle of which is the same store.
#[derive(Clone, Default)]
pub struct Shared(Arc<Mutex<MemStore>>);

impl CredentialStore for Shared {
    fn read(&self, id: &str) -> exo_access::Result<Option<String>> {
        self.0.lock().unwrap().read(id)
    }
    fn write(&mut self, id: &str, text: &str, create: bool) -> exo_access::Result<()> {
        self.0.lock().unwrap().write(id, text, create)
    }
    fn names(&self) -> exo_access::Result<Vec<String>> {
        self.0.lock().unwrap().names()
    }
    fn remove(&mut self, id: &str) -> exo_access::Result<bool> {
        self.0.lock().unwrap().remove(id)
    }
    fn describe(&self, id: &str) -> String {
        self.0.lock().unwrap().describe(id)
    }
}

/// Random bytes that never repeat and are the same on every run.
pub struct Counter(Arc<Mutex<u64>>);

impl RandomSource for Counter {
    fn fill(&mut self, bytes: &mut [u8]) -> exo_access::Result<()> {
        let mut state = self.0.lock().unwrap();
        for byte in bytes.iter_mut() {
            *state = state
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            *byte = (*state >> 33) as u8;
        }
        Ok(())
    }
}

pub struct TestHost {
    store: Shared,
    random: Arc<Mutex<u64>>,
    pub now: Arc<Mutex<i64>>,
    pub readable: Arc<AtomicBool>,
    pub with_helper: Arc<AtomicBool>,
    pub log: Arc<Mutex<Vec<String>>>,
    pub gate: super::CallGate,
}

fn config(with_helper: bool) -> Config {
    let mut text = String::from(
        "schema = 2\norganisation = \"acme\"\n[people.alex]\n[agents.claude-code]\nowner = \"person:alex\"\n",
    );
    if with_helper {
        text.push_str("[agents.helper]\nowner = \"person:alex\"\n");
    }
    Config::parse(&text).unwrap()
}

impl crate::http::HostedTools for Stub {
    fn refresh_access(&mut self, config: &Config) {
        // Let the status result tell us which config reached this call.
        self.failing = if config.org.agent("helper").is_none() {
            Some("status".to_string())
        } else {
            None
        };
    }
}

impl Host for TestHost {
    type Tools = Stub;
    type Store = Shared;
    type Random = Counter;

    fn now(&self) -> i64 {
        *self.now.lock().unwrap()
    }
    fn store(&self) -> Shared {
        self.store.clone()
    }
    fn random(&self) -> Counter {
        Counter(self.random.clone())
    }
    fn config(&self) -> Result<Config, String> {
        if self.readable.load(Ordering::SeqCst) {
            Ok(config(self.with_helper.load(Ordering::SeqCst)))
        } else {
            Err("exograph.toml: line 3: nonsense".to_string())
        }
    }
    fn open(&self, _config: Config) -> Stub {
        let mut tools = stub();
        tools.gate = self.gate.clone();
        tools
    }
    fn log(&self, line: &str) {
        self.log.lock().unwrap().push(line.to_string());
    }
}

pub struct Fixture {
    pub hosted: Arc<Hosted<TestHost>>,
    pub token: String,
    pub id: String,
}

fn issue(host: &TestHost, chain: &str) -> (String, String) {
    let issued = credential::issue(
        &mut host.store(),
        &mut host.random(),
        &config(true).org,
        Chain::parse(chain).unwrap(),
        None,
        host.now(),
    )
    .unwrap();
    (issued.token.clone(), issued.credential.id.clone())
}

pub fn fixture_with(change: fn(&mut Settings)) -> Fixture {
    let host = TestHost {
        store: Shared::default(),
        random: Arc::new(Mutex::new(7)),
        now: Arc::new(Mutex::new(1_800_000_000)),
        readable: Arc::new(AtomicBool::new(true)),
        with_helper: Arc::new(AtomicBool::new(true)),
        log: Arc::new(Mutex::new(Vec::new())),
        gate: super::CallGate::default(),
    };
    let (token, id) = issue(&host, "person:alex > agent:claude-code");
    let mut settings = Settings::contract(server(), "127.0.0.1".parse().unwrap(), &[]);
    settings.refusal_floor = Duration::ZERO;
    change(&mut settings);
    Fixture {
        hosted: Arc::new(Hosted::new(host, settings)),
        token,
        id,
    }
}

pub fn fixture() -> Fixture {
    fixture_with(|_| {})
}

#[derive(Debug)]
pub struct Reply {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    /// A full body, or the events of a stream as they go on the wire.
    pub body: String,
    /// A stream that had more to say when the reader stopped waiting.
    pub open: bool,
    pub stream: bool,
}

impl Reply {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(key, _)| key == name)
            .map(|(_, value)| value.as_str())
    }

    pub fn json(&self) -> Value {
        j(&self.body)
    }
}

fn peer() -> SocketAddr {
    "127.0.0.1:50000".parse().unwrap()
}

pub fn request_bytes(method: &str, path: &str, headers: &[(&str, &str)], body: &[u8]) -> Vec<u8> {
    let mut text = format!("{method} {path} HTTP/1.1\r\n");
    let mut has_host = false;
    for (name, value) in headers {
        has_host = has_host || name.eq_ignore_ascii_case("host");
        text.push_str(&format!("{name}: {value}\r\n"));
    }
    if !has_host {
        text.push_str("Host: 127.0.0.1\r\n");
    }
    if !body.is_empty() || method == "POST" {
        text.push_str(&format!("Content-Length: {}\r\n", body.len()));
    }
    text.push_str("\r\n");
    let mut bytes = text.into_bytes();
    bytes.extend_from_slice(body);
    bytes
}

/// One request through the handler, as `exo_http`'s server would put it through.
pub fn send(
    hosted: &Hosted<TestHost>,
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
    body: &[u8],
) -> Reply {
    let bytes = request_bytes(method, path, headers, body);
    let (request, _) = exo_http::parse::parse_request(&bytes, Limits::standard(), usize::MAX)
        .unwrap()
        .unwrap();
    let response = match hosted.admit(&request.head, peer()) {
        Admission::Reject(response) => response,
        Admission::Accept { ticket, max_body } => {
            if request.body.len() > max_body {
                hosted.too_large(ticket, &request.head, max_body)
            } else {
                hosted.handle(ticket, request, peer())
            }
        }
    };
    let mut reply = Reply {
        status: response.status,
        headers: response.headers,
        body: String::new(),
        open: false,
        stream: false,
    };
    match response.body {
        Body::Full(bytes) => reply.body = String::from_utf8(bytes).unwrap(),
        Body::Events(mut stream) => {
            reply.stream = true;
            let mut wire = Vec::new();
            loop {
                match stream.next(if method == "POST" {
                    PATIENCE
                } else {
                    Duration::from_millis(5)
                }) {
                    Next::Event(event) => exo_http::response::encode_event(&event, &mut wire),
                    Next::Idle => {
                        reply.open = true;
                        break;
                    }
                    Next::End => break,
                }
            }
            reply.body = String::from_utf8(wire).unwrap();
        }
    }
    reply
}

/// How long a test waits for what must come.
const PATIENCE: Duration = Duration::from_secs(20);

const ACCEPT: (&str, &str) = ("Accept", "application/json, text/event-stream");
const JSON: (&str, &str) = ("Content-Type", "application/json");

impl Fixture {
    pub fn auth(&self) -> String {
        format!("Bearer {}", self.token)
    }

    pub fn post(&self, session: Option<&str>, body: &str) -> Reply {
        let auth = self.auth();
        let mut headers = vec![("Authorization", auth.as_str()), ACCEPT, JSON];
        if let Some(session) = session {
            headers.push(("Mcp-Session-Id", session));
        }
        send(&self.hosted, "POST", "/mcp", &headers, body.as_bytes())
    }

    pub fn open(&self) -> String {
        let reply = self.post(None, super::INIT);
        assert_eq!(reply.status, 200, "{}", reply.body);
        reply.header("mcp-session-id").unwrap().to_string()
    }

    fn logged(&self) -> Vec<String> {
        self.hosted.host().log.lock().unwrap().clone()
    }
}

/// Every request of the comparison harness gets the answer the reference binary gave.
#[test]
fn the_reference_binarys_answers() {
    let fixture = fixture_with(|settings| {
        settings.exchanges_per_window = 10_000;
        settings.caps = SessionCaps {
            total: 1000,
            per_line: 1000,
        };
    });
    let session = fixture.open();
    assert_eq!(
        fixture
            .post(
                Some(&session),
                r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#
            )
            .status,
        202
    );
    let auth = fixture.auth();
    let large = format!(r#"{{"agent":"{}"}}"#, "a".repeat(20_000));
    let mut compared = 0;
    for case in CASES {
        let mut headers: Vec<(&str, String)> = Vec::new();
        for (name, value) in case.headers {
            headers.push((*name, value.replace("Bearer TOKEN", &auth)));
        }
        if case.flags & 1 != 0 {
            headers.push(("Mcp-Session-Id", session.clone()));
        }
        let borrowed: Vec<(&str, &str)> = headers
            .iter()
            .map(|(name, value)| (*name, value.as_str()))
            .collect();
        let body = if case.flags & 8 != 0 {
            large.as_bytes()
        } else {
            case.body
        };
        let reply = send(&fixture.hosted, case.method, case.path, &borrowed, body);
        let opened = reply.header("mcp-session-id").map(str::to_string);
        if case.flags & 4 == 0 {
            let mut lines: Vec<String> = Vec::new();
            for (name, value) in &reply.headers {
                let shown = if name == "mcp-session-id" {
                    "NEW"
                } else if name == "retry-after" {
                    "N"
                } else {
                    value.as_str()
                };
                lines.push(format!("{name}: {shown}"));
            }
            lines.sort();
            let mut body = reply.body.replace(&session, "SID");
            if reply.stream {
                body.push_str(if reply.open { "<open>" } else { "<end>" });
            }
            if case.method == "HEAD" {
                // The server sends no body after a HEAD; the handler is not asked to know.
                body.clear();
            }
            let found = format!("{}|{}|{}", reply.status, lines.join("|"), body);
            assert_eq!(found, case.expected, "{}", case.name);
            compared += 1;
        }
        if let (Some(opened), true) = (opened, case.flags & 2 != 0) {
            let deleted = send(
                &fixture.hosted,
                "DELETE",
                "/mcp",
                &[
                    ("Authorization", auth.as_str()),
                    ("Mcp-Session-Id", opened.as_str()),
                ],
                b"",
            );
            assert_eq!(deleted.status, 202);
        }
    }
    assert!(compared > 340, "{compared}");
}

#[test]
fn a_session_from_initialize_to_delete() {
    let fixture = fixture();
    let opened = fixture.post(None, super::INIT);
    assert_eq!(opened.status, 200);
    assert_eq!(opened.header("content-type"), Some("text/event-stream"));
    assert_eq!(opened.header("cache-control"), Some("no-cache"));
    assert_eq!(opened.header("x-accel-buffering"), Some("no"));
    let session = opened.header("mcp-session-id").unwrap().to_string();
    assert_eq!(session.len(), 36);
    assert_eq!(session.as_bytes()[14], b'4', "a version 4 UUID: {session}");
    assert_eq!(
        opened.body,
        "data: \nid: 0\nretry: 3000\n\ndata: {\"jsonrpc\":\"2.0\",\"id\":0,\"result\":{\"protocolVersion\":\"2025-06-18\",\"capabilities\":{\"tools\":{}},\"serverInfo\":{\"name\":\"exograph\",\"version\":\"0.1.0\"}}}\n\n"
    );
    assert_eq!(fixture.hosted.session_count(), 1);

    let ping = fixture.post(
        Some(&session),
        r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#,
    );
    assert_eq!(
        ping.body,
        "data: \nid: 0/0\nretry: 3000\n\ndata: {\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{}}\nid: 1/0\n\n"
    );
    assert!(!ping.open);
    let noted = fixture.post(
        Some(&session),
        r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#,
    );
    assert_eq!(
        (noted.status, noted.body.as_str(), noted.headers.len()),
        (202, "", 0)
    );
    // The caller is the credential's chain, and the client is the one that initialized.
    let call = fixture.post(
        Some(&session),
        r#"{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"status"}}"#,
    );
    assert!(
        call.body
            .starts_with("data: \nid: 0/1\nretry: 3000\n\ndata: {"),
        "{}",
        call.body
    );
    assert!(call.body.ends_with("\nid: 1/1\n\n"));
    let answer = j(call
        .body
        .split("data: ")
        .nth(2)
        .unwrap()
        .split('\n')
        .next()
        .unwrap());
    let content = answer
        .get("result")
        .unwrap()
        .get("structuredContent")
        .unwrap();
    assert_eq!(
        content.get("caller"),
        Some(&Value::from("person:alex > agent:claude-code"))
    );
    assert_eq!(
        content.get("client"),
        Some(&Value::from("claude-code 2.1.332"))
    );

    // The standing stream says its first event and waits; ending the session ends it.
    let auth = fixture.auth();
    let listen = [
        ("Authorization", auth.as_str()),
        ("Accept", "text/event-stream"),
        ("Mcp-Session-Id", session.as_str()),
    ];
    let standing = send(&fixture.hosted, "GET", "/mcp", &listen, b"");
    assert_eq!(
        (standing.status, standing.body.as_str(), standing.open),
        (200, "data: \nid: 0\nretry: 3000\n\n", true)
    );
    // A stream that was cut can be asked for again for a minute.
    let again = send(
        &fixture.hosted,
        "GET",
        "/mcp",
        &[listen[0], listen[1], listen[2], ("Last-Event-ID", "1/0")],
        b"",
    );
    assert_eq!(
        again.body,
        "data: {\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{}}\nid: 1/0\n\n"
    );
    let none = send(
        &fixture.hosted,
        "GET",
        "/mcp",
        &[listen[0], listen[1], listen[2], ("Last-Event-ID", "0/77")],
        b"",
    );
    assert_eq!(
        (none.status, none.body.as_str(), none.open),
        (200, "", false)
    );

    let deleted = send(
        &fixture.hosted,
        "DELETE",
        "/mcp",
        &[listen[0], listen[2]],
        b"",
    );
    assert_eq!((deleted.status, deleted.body.as_str()), (202, ""));
    assert_eq!(fixture.hosted.session_count(), 0);
    let gone = fixture.post(
        Some(&session),
        r#"{"jsonrpc":"2.0","id":3,"method":"ping"}"#,
    );
    assert_eq!(
        (gone.status, gone.body.as_str()),
        (404, "Not Found: Session not found\n")
    );
    assert_eq!(
        gone.header("content-type"),
        Some("text/plain; charset=utf-8")
    );
}

#[test]
fn a_standing_stream_ends_when_its_session_does() {
    let fixture = fixture();
    let session = fixture.open();
    let auth = fixture.auth();
    let bytes = request_bytes(
        "GET",
        "/mcp",
        &[
            ("Authorization", auth.as_str()),
            ("Accept", "text/event-stream"),
            ("Mcp-Session-Id", session.as_str()),
        ],
        b"",
    );
    let (request, _) = exo_http::parse::parse_request(&bytes, Limits::standard(), 0)
        .unwrap()
        .unwrap();
    let Admission::Reject(response) = fixture.hosted.admit(&request.head, peer()) else {
        panic!("a GET is answered from its head")
    };
    let Body::Events(mut stream) = response.body else {
        panic!("not a stream")
    };
    assert!(matches!(stream.next(Duration::ZERO), Next::Event(_)));
    let started = Instant::now();
    assert_eq!(stream.next(Duration::from_millis(30)), Next::Idle);
    assert!(
        started.elapsed() >= Duration::from_millis(25),
        "an idle stream waits; it does not spin"
    );
    let hosted = fixture.hosted.clone();
    let closer = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(30));
        send(
            &hosted,
            "DELETE",
            "/mcp",
            &[
                ("Authorization", auth.as_str()),
                ("Mcp-Session-Id", session.as_str()),
            ],
            b"",
        )
        .status
    });
    let started = Instant::now();
    let mut next = stream.next(Duration::from_secs(20));
    if next == Next::Idle {
        next = stream.next(Duration::from_secs(20));
    }
    assert_eq!(next, Next::End);
    assert!(
        started.elapsed() < Duration::from_secs(10),
        "the end is noticed at once, not at the next ping"
    );
    assert_eq!(closer.join().unwrap(), 202);
}

#[test]
fn a_session_belongs_to_the_credential_that_opened_it() {
    let fixture = fixture();
    let session = fixture.open();
    let (other, _) = issue(fixture.hosted.host(), "person:alex > agent:helper");
    let other = format!("Bearer {other}");
    for method in ["POST", "GET", "DELETE"] {
        let reply = send(
            &fixture.hosted,
            method,
            "/mcp",
            &[
                ("Authorization", other.as_str()),
                ACCEPT,
                JSON,
                ("Mcp-Session-Id", session.as_str()),
            ],
            br#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#,
        );
        assert_eq!(
            (reply.status, reply.body.as_str()),
            (404, "Not Found: Session not found\n"),
            "{method}"
        );
    }
    assert_eq!(
        fixture.hosted.session_count(),
        1,
        "and the other credential did not end it"
    );
    assert_eq!(
        fixture
            .post(
                Some(&session),
                r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#
            )
            .status,
        200
    );
}

#[test]
fn tokens_that_are_refused() {
    let fixture = fixture();
    let unauthorized = r#"{"error":{"code":"refused","message":"unauthorized"}}"#;
    let bad = format!("Bearer exg_{}_{}", "0".repeat(12), "0".repeat(64));
    for headers in [
        vec![],
        vec![("Authorization", "Basic abc")],
        vec![("Authorization", bad.as_str())],
        vec![("Authorization", "Bearer x"), ("Authorization", "Bearer y")],
    ] {
        let reply = send(&fixture.hosted, "GET", "/anything", &headers, b"");
        assert_eq!((reply.status, reply.body.as_str()), (401, unauthorized));
        assert_eq!(reply.header("www-authenticate"), Some("Bearer"));
        assert_eq!(reply.header("content-type"), Some("application/json"));
    }
    // A chain the organisation no longer holds is refused like a bad token.
    let (helper, _) = issue(fixture.hosted.host(), "person:alex > agent:helper");
    let helper = format!("Bearer {helper}");
    assert_eq!(
        send(
            &fixture.hosted,
            "GET",
            "/anything",
            &[("Authorization", helper.as_str())],
            b""
        )
        .status,
        404
    );
    fixture
        .hosted
        .host()
        .with_helper
        .store(false, Ordering::SeqCst);
    assert_eq!(
        send(
            &fixture.hosted,
            "GET",
            "/anything",
            &[("Authorization", helper.as_str())],
            b""
        )
        .status,
        401
    );
    // A config that cannot be read refuses everyone, and says why in the log only.
    fixture
        .hosted
        .host()
        .readable
        .store(false, Ordering::SeqCst);
    let auth = fixture.auth();
    let reply = send(
        &fixture.hosted,
        "GET",
        "/mcp",
        &[("Authorization", auth.as_str())],
        b"",
    );
    assert_eq!(
        (reply.status, reply.body.as_str()),
        (
            503,
            r#"{"error":{"code":"internal","message":"internal: the server's config cannot be read"}}"#
        )
    );
    assert_eq!(
        fixture.logged(),
        ["cannot read exograph.toml, refusing requests: exograph.toml: line 3: nonsense"]
    );
}

#[test]
fn refused_tokens_lock_their_id_and_then_their_source() {
    let fixture = fixture_with(|settings| {
        settings.failed_attempts = 3;
        settings.failed_per_source = 5;
    });
    let bad = format!("Bearer exg_0123456789ab_{}", "0".repeat(64));
    let headers = [("Authorization", bad.as_str())];
    for _ in 0..3 {
        assert_eq!(
            send(&fixture.hosted, "GET", "/mcp", &headers, b"").status,
            401
        );
    }
    let locked = send(&fixture.hosted, "GET", "/mcp", &headers, b"");
    assert_eq!(locked.status, 429);
    let wait = locked
        .header("retry-after")
        .unwrap()
        .parse::<u64>()
        .unwrap();
    assert!((59..=60).contains(&wait), "{wait}");
    assert_eq!(
        locked.json(),
        j(&format!(
            r#"{{"error":{{"code":"refused","message":"too many failed attempts with this credential; try again in {wait} seconds"}}}}"#
        ))
    );
    assert_eq!(
        fixture.logged(),
        [
            "127.0.0.1 0123456789ab: 3 refused tokens for this source and credential id; refusing them for 60 seconds"
        ]
    );
    // The good token has another id and is not held up.
    assert_eq!(fixture.post(None, super::INIT).status, 200);
    // The fifth refusal from the source locked the source: any wrong token is told so.
    let fifth = send(
        &fixture.hosted,
        "GET",
        "/mcp",
        &[("Authorization", "Bearer nonsense")],
        b"",
    );
    assert_eq!(fifth.status, 401);
    assert_eq!(
        send(
            &fixture.hosted,
            "GET",
            "/mcp",
            &[("Authorization", "Bearer nonsense")],
            b""
        )
        .status,
        429
    );
    assert!(
        fixture
            .logged()
            .contains(&"127.0.0.1: 5 refused tokens; refusing it for 60 seconds".to_string())
    );
    // No token at all is not a refused token: it is not counted and not locked.
    assert_eq!(send(&fixture.hosted, "GET", "/mcp", &[], b"").status, 401);
}

#[test]
fn a_refusal_is_never_sooner_than_the_floor() {
    let fixture = fixture_with(|settings| settings.refusal_floor = Duration::from_millis(60));
    let started = Instant::now();
    assert_eq!(
        send(
            &fixture.hosted,
            "GET",
            "/mcp",
            &[("Authorization", "Bearer nonsense")],
            b""
        )
        .status,
        401
    );
    assert!(started.elapsed() >= Duration::from_millis(60));
    let started = Instant::now();
    assert_eq!(fixture.post(None, super::INIT).status, 200);
    assert!(
        started.elapsed() < Duration::from_millis(60),
        "a good token does not wait"
    );
}

#[test]
fn sessions_are_capped_for_a_line_and_for_the_server() {
    let fixture = fixture_with(|settings| {
        settings.caps = SessionCaps {
            total: 3,
            per_line: 2,
        }
    });
    let first = fixture.open();
    fixture.open();
    let full = fixture.post(None, super::INIT);
    assert_eq!(full.status, 429);
    assert_eq!(
        full.json()
            .get("error")
            .unwrap()
            .get("message")
            .unwrap()
            .as_str()
            .unwrap(),
        "this credential, and those exchanged from the same issued credential, have 2 sessions open (MCP sessions and the web UI's write sessions together), the most they may; end one (DELETE /mcp with its Mcp-Session-Id) or wait until one has had no request for five minutes"
    );
    // A request that would open nothing is refused the same way, before it is read.
    assert_eq!(fixture.post(None, "not json").status, 429);
    // An existing session is not held up.
    assert_eq!(
        fixture
            .post(Some(&first), r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#)
            .status,
        200
    );
    // Another line has its own two, until the server is full.
    let (other, _) = issue(fixture.hosted.host(), "person:alex > agent:helper");
    let other = format!("Bearer {other}");
    let headers = [("Authorization", other.as_str()), ACCEPT, JSON];
    assert_eq!(
        send(
            &fixture.hosted,
            "POST",
            "/mcp",
            &headers,
            super::INIT.as_bytes()
        )
        .status,
        200
    );
    let server_full = send(
        &fixture.hosted,
        "POST",
        "/mcp",
        &headers,
        super::INIT.as_bytes(),
    );
    assert_eq!(server_full.status, 503);
    assert_eq!(
        server_full.body,
        r#"{"error":{"code":"refused","message":"the server has 3 sessions open (MCP sessions and the web UI's write sessions together), the most it serves at once; try again later"}}"#
    );
    // Ending one makes room.
    let auth = fixture.auth();
    assert_eq!(
        send(
            &fixture.hosted,
            "DELETE",
            "/mcp",
            &[
                ("Authorization", auth.as_str()),
                ("Mcp-Session-Id", first.as_str())
            ],
            b""
        )
        .status,
        202
    );
    assert_eq!(
        send(
            &fixture.hosted,
            "POST",
            "/mcp",
            &headers,
            super::INIT.as_bytes()
        )
        .status,
        200
    );
}

#[test]
fn an_idle_session_is_closed() {
    let fixture = fixture_with(|settings| {
        settings.session_idle = Duration::from_millis(40);
        settings.caps = SessionCaps {
            total: 2,
            per_line: 1,
        };
    });
    let session = fixture.open();
    assert_eq!(fixture.post(None, super::INIT).status, 429);
    std::thread::sleep(Duration::from_millis(60));
    let gone = fixture.post(
        Some(&session),
        r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#,
    );
    assert_eq!(gone.status, 404);
    assert_eq!(fixture.hosted.session_count(), 0);
    assert_eq!(
        fixture.post(None, super::INIT).status,
        200,
        "and its place is free"
    );
}

#[test]
fn exchanging_a_credential() {
    let fixture = fixture_with(|settings| {
        settings.exchanges_per_window = 3;
        settings.live_exchanged = 2;
    });
    let auth = fixture.auth();
    let headers = [("Authorization", auth.as_str()), JSON];
    let made = send(
        &fixture.hosted,
        "POST",
        "/credential/exchange",
        &headers,
        br#"{"agent":"helper"}"#,
    );
    assert_eq!(made.status, 200, "{}", made.body);
    assert_eq!(made.header("content-type"), Some("application/json"));
    let body = made.json();
    let keys: Vec<&str> = body.as_object().unwrap().keys().collect();
    assert_eq!(keys, ["chain", "expires", "id", "token"]);
    assert_eq!(
        body.get("chain"),
        Some(&j(r#"["person:alex","agent:claude-code","agent:helper"]"#))
    );
    assert_eq!(
        body.get("expires"),
        Some(&Value::from(exo_access::format_rfc3339(1_800_003_600)))
    );
    let id = body.get("id").unwrap().as_str().unwrap().to_string();
    assert_eq!(
        fixture.logged(),
        [format!(
            "credential {} exchanged for {id} (person:alex > agent:claude-code > agent:helper)",
            fixture.id
        )]
    );
    // The new token is a caller of its own, on the same line as its parent.
    let exchanged = format!("Bearer {}", body.get("token").unwrap().as_str().unwrap());
    let call = send(
        &fixture.hosted,
        "POST",
        "/mcp",
        &[("Authorization", exchanged.as_str()), ACCEPT, JSON],
        super::INIT.as_bytes(),
    );
    assert_eq!(call.status, 200);
    // Refusals of the exchange itself.
    let refused = send(
        &fixture.hosted,
        "POST",
        "/credential/exchange",
        &headers,
        br#"{"agent":"nobody"}"#,
    );
    assert_eq!(refused.status, 403, "{}", refused.body);
    assert_eq!(
        refused.json().get("error").unwrap().get("code"),
        Some(&Value::from("refused"))
    );
    let invalid = send(
        &fixture.hosted,
        "POST",
        "/credential/exchange",
        &headers,
        br#"{"agent":"Bad Name"}"#,
    );
    assert_eq!(invalid.status, 400);
    assert_eq!(
        invalid.json().get("error").unwrap().get("field"),
        Some(&Value::from("agent"))
    );
    // Three in the window, whatever came of them.
    let limited = send(
        &fixture.hosted,
        "POST",
        "/credential/exchange",
        &headers,
        br#"{"agent":"helper"}"#,
    );
    assert_eq!(limited.status, 429);
    assert!(limited.body.contains("too many exchanges with this credential and those exchanged from the same one; try again in "));
    assert!(limited.header("retry-after").is_some());
    // The exchanged credential counts against the same line.
    let through_child = send(
        &fixture.hosted,
        "POST",
        "/credential/exchange",
        &[("Authorization", exchanged.as_str()), JSON],
        br#"{"agent":"helper"}"#,
    );
    assert_eq!(through_child.status, 429);
}

#[test]
fn a_line_holds_only_so_many_live_exchanged_credentials() {
    let fixture = fixture_with(|settings| settings.live_exchanged = 2);
    let auth = fixture.auth();
    let headers = [("Authorization", auth.as_str()), JSON];
    for _ in 0..2 {
        assert_eq!(
            send(
                &fixture.hosted,
                "POST",
                "/credential/exchange",
                &headers,
                br#"{"agent":"helper"}"#
            )
            .status,
            200
        );
    }
    let full = send(
        &fixture.hosted,
        "POST",
        "/credential/exchange",
        &headers,
        br#"{"agent":"helper"}"#,
    );
    assert_eq!(full.status, 429);
    assert_eq!(
        full.json()
            .get("error")
            .unwrap()
            .get("message")
            .unwrap()
            .as_str()
            .unwrap(),
        "the credentials exchanged from this one's issued credential have 2 live, the most they may; try again in 3600 seconds"
    );
    assert_eq!(full.header("retry-after"), Some("3600"));
    // A failed exchange gives its place back.
    let fresh = fixture_with(|settings| settings.live_exchanged = 1);
    let auth = fresh.auth();
    let headers = [("Authorization", auth.as_str()), JSON];
    assert_eq!(
        send(
            &fresh.hosted,
            "POST",
            "/credential/exchange",
            &headers,
            br#"{"agent":"nobody"}"#
        )
        .status,
        403
    );
    assert_eq!(
        send(
            &fresh.hosted,
            "POST",
            "/credential/exchange",
            &headers,
            br#"{"agent":"helper"}"#
        )
        .status,
        200
    );
    // Once they are over they are pruned and counted again.
    *fresh.hosted.host().now.lock().unwrap() += 2 * 3600 + 1;
    assert_eq!(fresh.hosted.prune(), 1);
    assert_eq!(
        send(
            &fresh.hosted,
            "POST",
            "/credential/exchange",
            &headers,
            br#"{"agent":"helper"}"#
        )
        .status,
        200
    );
}

#[test]
fn the_exchange_body() {
    assert_eq!(
        exchange_agent(br#"{"agent":"helper"}"#),
        Ok("helper".to_string())
    );
    assert_eq!(
        exchange_agent(b" { \"agent\" : \"a\\u0062\" } "),
        Ok("ab".to_string())
    );
    assert_eq!(
        exchange_agent(br#"["helper"]"#),
        Ok("helper".to_string()),
        "serde reads a struct from a sequence too"
    );
    let rows: &[(&[u8], &str)] = &[
        (b"", "EOF while parsing a value at line 1 column 0"),
        (b"{}", "missing field `agent` at line 1 column 2"),
        (
            br#"{"agent":1}"#,
            "invalid type: integer `1`, expected a string at line 1 column 10",
        ),
        (
            br#"{"agent":null}"#,
            "invalid type: null, expected a string at line 1 column 13",
        ),
        (
            br#"{"agent":"helper","x":1}"#,
            "unknown field `x`, expected `agent` at line 1 column 21",
        ),
        (
            br#"{"x":1}"#,
            "unknown field `x`, expected `agent` at line 1 column 4",
        ),
        (
            br#"{"agent":"a","agent":"b"}"#,
            "duplicate field `agent` at line 1 column 20",
        ),
        (
            b"[]",
            "invalid length 0, expected struct Exchange with 1 element at line 1 column 2",
        ),
        (
            b"[1]",
            "invalid type: integer `1`, expected a string at line 1 column 2",
        ),
        (br#"["a","b"]"#, "trailing characters at line 1 column 6"),
        (
            b" {\n \"agent\" : 7 }",
            "invalid type: integer `7`, expected a string at line 2 column 12",
        ),
    ];
    for (body, why) in rows {
        assert_eq!(
            exchange_agent(body),
            Err(why.to_string()),
            "{:?}",
            String::from_utf8_lossy(body)
        );
    }
}

#[test]
fn ids_of_sessions_and_events() {
    assert_eq!(uuid_v4([0; 16]), "00000000-0000-4000-8000-000000000000");
    assert_eq!(uuid_v4([0xff; 16]), "ffffffff-ffff-4fff-bfff-ffffffffffff");
    assert_eq!(parse_event_id("0"), Some((0, None)));
    assert_eq!(parse_event_id("12/34"), Some((12, Some(34))));
    for bad in [
        "",
        "/",
        "1/",
        "/1",
        "a",
        "1/a",
        "-1/0",
        " 0/0",
        "1/2/3",
        "99999999999999999999999/0",
    ] {
        assert_eq!(parse_event_id(bad), None, "{bad}");
    }
}

#[test]
fn a_server_that_is_stopping() {
    let fixture = fixture();
    let session = fixture.open();
    let auth = fixture.auth();
    let bytes = request_bytes(
        "GET",
        "/mcp",
        &[
            ("Authorization", auth.as_str()),
            ("Accept", "text/event-stream"),
            ("Mcp-Session-Id", session.as_str()),
        ],
        b"",
    );
    let (request, _) = exo_http::parse::parse_request(&bytes, Limits::standard(), 0)
        .unwrap()
        .unwrap();
    let Admission::Reject(response) = fixture.hosted.admit(&request.head, peer()) else {
        panic!()
    };
    let Body::Events(mut standing) = response.body else {
        panic!()
    };
    assert!(matches!(standing.next(Duration::ZERO), Next::Event(_)));
    assert!(
        fixture.hosted.wait_idle(Duration::ZERO),
        "nothing is in flight"
    );
    fixture.hosted.begin_stop();
    assert_eq!(
        standing.next(Duration::from_secs(5)),
        Next::End,
        "standing streams end"
    );
    for (method, path) in [
        ("POST", "/mcp"),
        ("GET", "/mcp"),
        ("POST", "/credential/exchange"),
        ("GET", "/"),
    ] {
        let reply = send(
            &fixture.hosted,
            method,
            path,
            &[("Authorization", auth.as_str())],
            b"",
        );
        assert_eq!(
            (reply.status, reply.body.as_str()),
            (503, "the server is stopping")
        );
        assert_eq!(
            reply.header("content-type"),
            Some("text/plain; charset=utf-8")
        );
    }
    assert!(fixture.hosted.wait_idle(Duration::from_millis(10)));
}

/// A stop waits for a call until its answer has been written, which is when the
/// transport drops the stream, and a request it did not count is not served.
#[test]
fn a_stop_waits_for_the_answers_and_lets_no_request_in_behind_it() {
    let fixture = fixture();
    let session = fixture.open();
    let auth = fixture.auth();
    let headers = [
        ("Authorization", auth.as_str()),
        ACCEPT,
        JSON,
        ("Mcp-Session-Id", session.as_str()),
    ];
    let body = br#"{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"status","arguments":{}}}"#;
    let admitted = || {
        let bytes = request_bytes("POST", "/mcp", &headers, body);
        let (request, _) = exo_http::parse::parse_request(&bytes, Limits::standard(), usize::MAX)
            .unwrap()
            .unwrap();
        match fixture.hosted.admit(&request.head, peer()) {
            Admission::Accept { ticket, .. } => (ticket, request),
            Admission::Reject(response) => panic!("{}", response.status),
        }
    };
    let (ticket, request) = admitted();
    let Body::Events(mut call) = fixture.hosted.handle(ticket, request, peer()).body else {
        panic!()
    };
    let (late, late_request) = admitted();
    let bytes = request_bytes(
        "POST",
        "/credential/exchange",
        &headers[..1],
        br#"{"agent":"helper"}"#,
    );
    let (exchange, _) = exo_http::parse::parse_request(&bytes, Limits::standard(), usize::MAX)
        .unwrap()
        .unwrap();
    let Admission::Accept {
        ticket: exchange_ticket,
        ..
    } = fixture.hosted.admit(&exchange.head, peer())
    else {
        panic!()
    };

    let hosted = fixture.hosted.clone();
    let server = exo_http::Server::bind("127.0.0.1:0".parse().unwrap()).unwrap();
    let stopper = server.stopper();
    let stopping = std::thread::spawn(move || hosted.shutdown(&stopper));
    let line = "waiting up to 35 seconds for 1 running tool call(s) to finish".to_string();
    let asked = Instant::now();
    while !fixture.logged().contains(&line) {
        assert!(
            asked.elapsed() < Duration::from_secs(20),
            "{:?}",
            fixture.logged()
        );
        std::thread::sleep(Duration::from_millis(5));
    }
    // Admitted before the stop, and handled after it began.
    let refused = fixture.hosted.handle(late, late_request, peer());
    assert_eq!(refused.status, 503);
    assert!(matches!(refused.body, Body::Full(bytes) if bytes == b"the server is stopping"));
    assert_eq!(
        fixture
            .hosted
            .handle(exchange_ticket, exchange, peer())
            .status,
        503
    );

    assert!(
        matches!(call.next(Duration::ZERO), Next::Event(_)),
        "the priming event"
    );
    assert!(
        matches!(call.next(PATIENCE), Next::Event(_)),
        "the call runs during the stop"
    );
    std::thread::sleep(Duration::from_millis(50));
    assert!(!stopping.is_finished(), "the answer is not written yet");
    assert_eq!(call.next(Duration::ZERO), Next::End);
    drop(call);
    assert!(stopping.join().unwrap());
    assert!(
        !fixture
            .logged()
            .iter()
            .any(|line| line.contains("still running")),
        "{:?}",
        fixture.logged()
    );
}

/// A call that outlasts the grace is left behind with a line that says so. Another
/// request is waited for too, but no line calls it a tool call.
#[test]
fn a_stop_leaves_a_call_that_outlasts_the_grace() {
    let lines = &[
        "waiting up to 0 seconds for 1 running tool call(s) to finish",
        "1 tool call(s) still running; a write among them that has not begun will not be made",
    ][..];
    for (method, said) in [
        ("tools/call", lines),
        ("tools/list", &[][..]),
        ("server/discover", &[][..]),
    ] {
        let fixture = fixture();
        let session = fixture.open();
        let auth = fixture.auth();
        let mut headers = vec![("Authorization", auth.as_str()), ACCEPT, JSON];
        let mut body = format!(
            r#"{{"jsonrpc":"2.0","id":2,"method":"{method}","params":{{"name":"status","arguments":{{}}}}}}"#
        );
        if method == "server/discover" {
            // One that stands alone, outside any session.
            body = format!(
                r#"{{"jsonrpc":"2.0","id":2,"method":"{method}","params":{{{}}}}}"#,
                super::session::META_2026
            );
            headers.push(("MCP-Protocol-Version", "2026-07-28"));
            headers.push(("Mcp-Method", method));
        } else {
            headers.push(("Mcp-Session-Id", session.as_str()));
        }
        let bytes = request_bytes("POST", "/mcp", &headers, body.as_bytes());
        let (request, _) = exo_http::parse::parse_request(&bytes, Limits::standard(), usize::MAX)
            .unwrap()
            .unwrap();
        let Admission::Accept { ticket, .. } = fixture.hosted.admit(&request.head, peer()) else {
            panic!("{method}")
        };
        // The response is held, not read: its answer is never written.
        let held = fixture.hosted.handle(ticket, request, peer());
        assert_eq!(held.status, 200, "{method}");
        let server = exo_http::Server::bind("127.0.0.1:0".parse().unwrap()).unwrap();
        assert!(
            !fixture
                .hosted
                .shutdown_within(&server.stopper(), Duration::from_millis(20)),
            "{method}"
        );
        assert_eq!(fixture.logged(), said, "{method}");
        drop(held);
    }
}

// ---------------------------------------------------------------------------
// The calls of one session
// ---------------------------------------------------------------------------

type Events = crate::http::Stream<Stub>;

impl Fixture {
    /// The event stream that answers one request of a session, not read yet.
    fn stream(&self, session: &str, method: &str, resume: Option<&str>, body: &str) -> Events {
        let auth = self.auth();
        let mut headers = vec![
            ("Authorization", auth.as_str()),
            ACCEPT,
            JSON,
            ("Mcp-Session-Id", session),
        ];
        if let Some(last) = resume {
            headers.push(("Last-Event-ID", last));
        }
        let bytes = request_bytes(method, "/mcp", &headers, body.as_bytes());
        let (request, _) = exo_http::parse::parse_request(&bytes, Limits::standard(), usize::MAX)
            .unwrap()
            .unwrap();
        let response = match self.hosted.admit(&request.head, peer()) {
            Admission::Accept { ticket, .. } => self.hosted.handle(ticket, request, peer()),
            Admission::Reject(response) => response,
        };
        assert_eq!(response.status, 200);
        match response.body {
            Body::Events(events) => events,
            Body::Full(_) => panic!("no stream"),
        }
    }

    fn call(&self, session: &str, id: u32, tool: &str) -> Events {
        let args = match tool {
            "read" => r#"{"note":"a"}"#,
            "search" => r#"{"query":"x"}"#,
            _ => "{}",
        };
        self.stream(session, "POST", None, &format!(r#"{{"jsonrpc":"2.0","id":{id},"method":"tools/call","params":{{"name":"{tool}","arguments":{args}}}}}"#))
    }

    fn cancel(&self, session: &str, id: u32) {
        let reply = self.post(Some(session), &format!(r#"{{"jsonrpc":"2.0","method":"notifications/cancelled","params":{{"requestId":{id}}}}}"#));
        assert_eq!((reply.status, reply.body.as_str()), (202, ""));
    }

    /// Waits until `count` calls have run or run now; their names.
    fn called(&self, count: usize) -> Vec<String> {
        let started = Instant::now();
        loop {
            let called = self.hosted.host().gate.called();
            if called.len() >= count || started.elapsed() > PATIENCE {
                return called;
            }
            std::thread::sleep(Duration::from_millis(2));
        }
    }
}

/// The ids and data of what a stream still gives, up to its end.
fn rest(events: &mut Events) -> Vec<(String, String)> {
    let mut out = Vec::new();
    loop {
        match events.next(PATIENCE) {
            Next::Event(event) => {
                out.push((event.id.unwrap_or_default(), event.data.unwrap_or_default()))
            }
            Next::Idle => panic!("still waiting after {out:?}"),
            Next::End => return out,
        }
    }
}

fn ids(events: &mut Events) -> Vec<String> {
    rest(events).into_iter().map(|(id, _)| id).collect()
}

#[test]
fn queued_calls_use_the_access_rules_that_admitted_each_one() {
    let fixture = fixture();
    let host = fixture.hosted.host();
    let session = fixture.open();
    host.gate.shut();
    let mut first = fixture.call(&session, 1, "status");
    assert_eq!(fixture.called(1), ["status"]);
    let mut before = fixture.call(&session, 2, "status");
    host.with_helper.store(false, Ordering::SeqCst);
    let mut after = fixture.call(&session, 3, "status");
    host.gate.open();
    assert!(rest(&mut first)[1].1.contains(r#""isError":false"#));
    assert!(rest(&mut before)[1].1.contains(r#""isError":false"#));
    assert!(rest(&mut after)[1].1.contains(r#""code":"not_found""#));
}

#[test]
fn a_session_answers_other_requests_while_its_calls_wait_their_turn() {
    let fixture = fixture();
    let gate = &fixture.hosted.host().gate;
    let session = fixture.open();
    gate.shut();
    let mut first = fixture.call(&session, 1, "status");
    assert_eq!(fixture.called(1), ["status"]);
    let mut waiting: Vec<Events> = (0..32)
        .map(|n| fixture.call(&session, 10 + n, "status"))
        .collect();
    let ping = fixture.post(
        Some(&session),
        r#"{"jsonrpc":"2.0","id":50,"method":"ping"}"#,
    );
    assert!(
        ping.body
            .contains(r#"{"jsonrpc":"2.0","id":50,"result":{}}"#),
        "{}",
        ping.body
    );
    let list = fixture.post(
        Some(&session),
        r#"{"jsonrpc":"2.0","id":51,"method":"tools/list"}"#,
    );
    assert!(list.body.contains("note_append"));

    // One more is refused at once, and so is a call that is none; another session is free.
    let over = rest(&mut fixture.call(&session, 52, "status"));
    assert_eq!(over.len(), 2);
    let (_, message) = super::tool_error(&over[1].1);
    assert_eq!(
        message,
        "this session already has 32 tool calls waiting behind the one running; send this call again once one of them has been answered"
    );
    assert!(over[1].1.contains(r#""code":"refused""#), "{}", over[1].1);
    let malformed = fixture.post(
        Some(&session),
        r#"{"jsonrpc":"2.0","id":53,"method":"tools/call","params":{"name":5}}"#,
    );
    assert!(
        malformed.body.contains("the tool name must be a string"),
        "{}",
        malformed.body
    );
    let other = fixture.open();
    let mut beside = fixture.call(&other, 1, "read");
    assert_eq!(fixture.called(2), ["status", "read"]);
    assert_eq!(
        first.next(Duration::ZERO),
        Next::Event(crate::http::priming("0/0"))
    );
    assert_eq!(
        first.next(Duration::from_millis(5)),
        Next::Idle,
        "a quiet stream lets the transport ping"
    );

    gate.open();
    assert_eq!(ids(&mut first), ["1/0"]);
    for (n, events) in waiting.iter_mut().enumerate() {
        let answer = rest(events);
        assert_eq!(answer[1].0, format!("1/{}", n + 1));
        assert!(
            answer[1]
                .1
                .starts_with(&format!(r#"{{"jsonrpc":"2.0","id":{},"#, 10 + n)),
            "{}",
            answer[1].1
        );
    }
    assert_eq!(ids(&mut beside).len(), 2);
    // There is room again.
    assert_eq!(ids(&mut fixture.call(&session, 60, "status")).len(), 2);
    assert_eq!(fixture.called(35).len(), 35, "the refused call never ran");
}

#[test]
fn a_cancelled_call_gets_no_answer_and_does_not_run_if_it_waited() {
    let fixture = fixture();
    let gate = &fixture.hosted.host().gate;
    let session = fixture.open();
    gate.shut();
    let mut running = fixture.call(&session, 1, "status");
    let mut cancelled = fixture.call(&session, 2, "read");
    let mut last = fixture.call(&session, 3, "search");
    assert_eq!(fixture.called(1), ["status"]);
    fixture.cancel(&session, 2);
    assert_eq!(ids(&mut cancelled), ["0/1"], "its stream ends at once");
    let float = r#"{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":1.0,"reason":"slow"}}"#;
    assert_eq!(fixture.post(Some(&session), float).status, 202);
    assert_eq!(ids(&mut running), ["0/0"], "and so does a running call's");
    fixture.cancel(&session, 99);
    let odd = r#"{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":3,"reason":5}}"#;
    assert_eq!(fixture.post(Some(&session), odd).status, 202);
    assert_eq!(gate.called(), ["status"], "which still has its turn");
    gate.open();
    assert_eq!(ids(&mut last), ["0/2", "1/2"]);
    assert_eq!(gate.called(), ["status", "search"]);
    let mut again = fixture.stream(&session, "GET", Some("0/1"), "");
    assert_eq!(ids(&mut again), ["0/1"]);
}

#[test]
fn a_call_whose_client_is_gone_runs_and_its_stream_can_be_resumed() {
    let fixture = fixture();
    let gate = &fixture.hosted.host().gate;
    let session = fixture.open();
    gate.shut();
    let mut first = fixture.call(&session, 1, "status");
    drop(fixture.call(&session, 2, "read"));
    assert_eq!(fixture.called(1), ["status"]);
    assert!(!fixture.hosted.wait_idle(Duration::ZERO));

    let mut resumed = fixture.stream(&session, "GET", Some("0/1"), "");
    assert_eq!(
        resumed.next(PATIENCE),
        Next::Event(crate::http::priming("0/1"))
    );
    assert_eq!(resumed.next(Duration::from_millis(5)), Next::Idle);
    // A stream that is resumed gives way to the new one.
    let mut taken = fixture.stream(&session, "GET", Some("1/0"), "");
    assert_eq!(ids(&mut first), ["0/0"]);
    drop(first);

    gate.open();
    assert_eq!(ids(&mut taken), ["1/0"]);
    let answer = rest(&mut resumed);
    assert!(
        answer.len() == 1 && answer[0].1.contains(r#""id":2,"#),
        "{answer:?}"
    );
    assert_eq!(gate.called(), ["status", "read"]);
    assert!(
        !fixture.hosted.wait_idle(Duration::ZERO),
        "a stop waits for a resumed stream to be written too"
    );
    drop((taken, resumed));
    assert!(fixture.hosted.wait_idle(PATIENCE));
    assert_eq!(
        ids(&mut fixture.stream(&session, "GET", Some("0/9"), "")),
        Vec::<String>::new()
    );
}

#[test]
fn a_deleted_session_ends_its_streams_and_runs_what_it_queued() {
    let fixture = fixture_with(|settings| settings.caps.per_line = 1);
    let gate = &fixture.hosted.host().gate;
    let session = fixture.open();
    gate.shut();
    let mut running = fixture.call(&session, 1, "status");
    let mut waiting = fixture.call(&session, 2, "read");
    assert_eq!(fixture.called(1), ["status"]);
    let auth = fixture.auth();
    let headers = [
        ("Authorization", auth.as_str()),
        ("Mcp-Session-Id", session.as_str()),
    ];
    assert_eq!(
        send(&fixture.hosted, "DELETE", "/mcp", &headers, b"").status,
        202
    );
    assert_eq!(ids(&mut running), ["0/0"]);
    assert_eq!(ids(&mut waiting), ["0/1"]);
    assert_eq!(
        fixture
            .post(
                Some(&session),
                r#"{"jsonrpc":"2.0","id":3,"method":"ping"}"#
            )
            .status,
        404
    );
    assert_eq!(
        send(&fixture.hosted, "DELETE", "/mcp", &headers, b"").status,
        404
    );
    // It takes the only place until its calls are over.
    assert_eq!(fixture.post(None, super::INIT).status, 429);
    drop((running, waiting));
    gate.open();
    assert!(fixture.hosted.wait_idle(PATIENCE));
    assert_eq!(gate.called(), ["status", "read"]);
    let started = Instant::now();
    while fixture.post(None, super::INIT).status != 200 {
        assert!(started.elapsed() < PATIENCE, "its place is free again");
        std::thread::sleep(Duration::from_millis(2));
    }
}

/// Two requests with one id are the client's mistake; the later one is cancelled, once.
#[test]
fn a_cancel_means_the_last_request_with_its_id() {
    let fixture = fixture();
    let gate = &fixture.hosted.host().gate;
    let session = fixture.open();
    gate.shut();
    let mut running = fixture.call(&session, 1, "status");
    let mut first = fixture.call(&session, 5, "read");
    let mut second = fixture.call(&session, 5, "search");
    fixture.cancel(&session, 5);
    fixture.cancel(&session, 5);
    assert_eq!(ids(&mut second), ["0/2"]);
    gate.open();
    assert_eq!(ids(&mut running).len(), 2);
    assert_eq!(ids(&mut first).len(), 2);
    assert_eq!(gate.called(), ["status", "read"]);
}

/// A session is not idle until some time after its last call has ended: the client may
/// still come back for the answer.
#[test]
fn a_session_outlives_a_call_longer_than_its_idle_time() {
    let fixture = fixture_with(|settings| settings.session_idle = Duration::from_secs(2));
    let session = fixture.open();
    fixture.hosted.host().gate.shut();
    drop(fixture.call(&session, 1, "status"));
    std::thread::sleep(Duration::from_millis(2100));
    fixture.hosted.host().gate.open();
    assert!(fixture.hosted.wait_idle(PATIENCE));
    assert_eq!(
        ids(&mut fixture.stream(&session, "GET", Some("1/0"), "")),
        ["1/0"]
    );
}

/// What a session keeps is by when a request ended, not by when it was made.
#[test]
fn the_answer_of_a_long_call_is_kept_past_later_requests() {
    let fixture = fixture();
    let session = fixture.open();
    fixture.hosted.host().gate.shut();
    drop(fixture.call(&session, 1, "status"));
    for id in 0..40 {
        fixture.post(
            Some(&session),
            &format!(r#"{{"jsonrpc":"2.0","id":{},"method":"ping"}}"#, 100 + id),
        );
    }
    fixture.hosted.host().gate.open();
    assert!(fixture.hosted.wait_idle(PATIENCE));
    assert_eq!(
        ids(&mut fixture.stream(&session, "GET", Some("1/0"), "")),
        ["1/0"]
    );
    // Of the pings, the 32 that ended last are left.
    assert_eq!(
        ids(&mut fixture.stream(&session, "GET", Some("0/8"), "")).len(),
        0
    );
    assert_eq!(
        ids(&mut fixture.stream(&session, "GET", Some("0/9"), "")).len(),
        2
    );
}

/// A stop waits for the calls in the queue too, whose turn comes meanwhile, and for one
/// whose client is gone.
#[test]
fn a_stop_waits_for_the_calls_in_the_queue() {
    let fixture = fixture();
    let session = fixture.open();
    fixture.hosted.host().gate.shut();
    let mut first = fixture.call(&session, 1, "status");
    drop(fixture.call(&session, 2, "read"));
    assert_eq!(fixture.called(1), ["status"]);
    let hosted = fixture.hosted.clone();
    let stopper = exo_http::Server::bind("127.0.0.1:0".parse().unwrap())
        .unwrap()
        .stopper();
    let stopping = std::thread::spawn(move || hosted.shutdown(&stopper));
    let line = "waiting up to 35 seconds for 2 running tool call(s) to finish".to_string();
    let asked = Instant::now();
    while !fixture.logged().contains(&line) {
        assert!(asked.elapsed() < PATIENCE, "{:?}", fixture.logged());
        std::thread::sleep(Duration::from_millis(2));
    }
    fixture.hosted.host().gate.open();
    assert_eq!(ids(&mut first).len(), 2);
    drop(first);
    assert!(stopping.join().unwrap());
    assert_eq!(fixture.hosted.host().gate.called(), ["status", "read"]);
}

// ---------------------------------------------------------------------------
// Over loopback
// ---------------------------------------------------------------------------

fn dechunk(mut body: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    while let Some(end) = body.windows(2).position(|pair| pair == b"\r\n") {
        let size = usize::from_str_radix(std::str::from_utf8(&body[..end]).unwrap(), 16).unwrap();
        if size == 0 {
            break;
        }
        out.extend_from_slice(&body[end + 2..end + 2 + size]);
        body = &body[end + 2 + size + 2..];
    }
    out
}

/// One request on its own connection; the status, the head and the body.
fn over_tcp(addr: SocketAddr, bytes: &[u8]) -> (u16, String, String) {
    let mut stream = TcpStream::connect(addr).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(10)))
        .unwrap();
    let _ = stream.write_all(bytes);
    let mut all = Vec::new();
    let mut chunk = [0u8; 8192];
    loop {
        match stream.read(&mut chunk) {
            Ok(0) | Err(_) => break,
            Ok(n) => all.extend_from_slice(&chunk[..n]),
        }
    }
    let split = all
        .windows(4)
        .position(|four| four == b"\r\n\r\n")
        .unwrap_or_else(|| panic!("no head in {:?}", String::from_utf8_lossy(&all)));
    let head = String::from_utf8(all[..split].to_vec())
        .unwrap()
        .to_ascii_lowercase();
    let status = head[9..12].parse::<u16>().unwrap();
    let body = if head.contains("transfer-encoding: chunked") {
        dechunk(&all[split + 4..])
    } else {
        all[split + 4..].to_vec()
    };
    (status, head, String::from_utf8(body).unwrap())
}

#[test]
fn over_loopback() {
    let fixture = fixture();
    let listener = exo_http::Server::bind("127.0.0.1:0".parse().unwrap()).unwrap();
    let addr = listener.local_addr();
    let stopper = listener.stopper();
    let hosted = fixture.hosted.clone();
    let serving =
        std::thread::spawn(move || listener.serve(exo_http::Config::contract(false), hosted));
    let auth = fixture.auth();
    let close = ("Connection", "close");
    let base = [("Authorization", auth.as_str()), ACCEPT, JSON, close];

    let (status, head, body) = over_tcp(
        addr,
        &request_bytes("POST", "/mcp", &base, super::INIT.as_bytes()),
    );
    assert_eq!(status, 200);
    assert!(
        head.contains("content-type: text/event-stream")
            && head.contains("transfer-encoding: chunked"),
        "{head}"
    );
    assert!(body.starts_with("data: \nid: 0\nretry: 3000\n\ndata: {\"jsonrpc\":\"2.0\",\"id\":0,\"result\":{\"protocolVersion\":\"2025-06-18\""));
    let session = head
        .split("mcp-session-id: ")
        .nth(1)
        .unwrap()
        .split("\r\n")
        .next()
        .unwrap()
        .to_string();

    let with_session = [
        base[0],
        base[1],
        base[2],
        base[3],
        ("Mcp-Session-Id", session.as_str()),
    ];
    let (status, _, body) = over_tcp(
        addr,
        &request_bytes(
            "POST",
            "/mcp",
            &with_session,
            br#"{"jsonrpc":"2.0","id":1,"method":"tools/list"}"#,
        ),
    );
    assert_eq!(status, 200);
    assert!(body.starts_with("data: \nid: 0/0\nretry: 3000\n\ndata: {\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{\"tools\":[{\"name\":\"search\""));
    assert!(body.ends_with("]}}\nid: 1/0\n\n"));

    let (status, head, body) = over_tcp(
        addr,
        &request_bytes(
            "POST",
            "/mcp",
            &with_session,
            br#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#,
        ),
    );
    assert_eq!((status, body.as_str()), (202, ""));
    assert!(head.contains("content-length: 0"), "{head}");

    // A body over 4 MiB is refused without being read to its end.
    let mut large = Vec::with_capacity(4 * 1024 * 1024 + 100);
    large.extend_from_slice(br#"{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":""#);
    large.resize(4 * 1024 * 1024 + 1, b'a');
    let (status, _, body) = over_tcp(addr, &request_bytes("POST", "/mcp", &with_session, &large));
    assert_eq!(
        (status, body.as_str()),
        (413, "Payload Too Large: request body exceeds 4194304 bytes")
    );

    let (status, _, body) = over_tcp(addr, &request_bytes("GET", "/mcp", &[close], b""));
    assert_eq!(
        (status, body.as_str()),
        (
            401,
            r#"{"error":{"code":"refused","message":"unauthorized"}}"#
        )
    );

    // Stopping: what is open is told so, the calls in flight are waited for, and the
    // accept loop ends.
    let stopping = fixture.hosted.clone();
    let stopped = std::thread::spawn(move || stopping.shutdown(&stopper));
    assert!(stopped.join().unwrap(), "no call was left running");
    serving.join().unwrap();
    assert_eq!(send(&fixture.hosted, "GET", "/mcp", &[], b"").status, 503);
}
