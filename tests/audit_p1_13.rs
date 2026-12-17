//! Audit P1, check 1.13: the HTTP transport (`exograph serve --http`), on commit b0ae803.
//!
//! What is checked, each time against a real `exograph serve --http` process on
//! 127.0.0.1 with a port the system picks: which addresses the server agrees to bind
//! with and without `--allow-remote`; rmcp's `Host` validation on `/mcp` and whether it
//! covers the other route; how a foreign `Host` or `Origin` header (the shape of a
//! DNS-rebinding request) is answered; that every route and method needs a token, and
//! that a missing, malformed or query-string token gets the same `401`; that a token
//! never shows in the server's log or in an answer; and that `X-Forwarded-*` headers
//! do not change who the rate limiter thinks a request is from.
//!
//! The tests that are not ignored pass: they are hostile cases the server handles
//! correctly. A test marked `#[ignore = "audit P1 finding P1-13-<n>: ..."]` asserts the
//! correct behaviour and fails on this commit; it is the reproducer of that finding.
//!
//! Run the passing tests:  cargo test --locked --test audit_p1_13
//! Run the findings:       cargo test --locked --test audit_p1_13 -- --ignored

use std::io::{Read, Write};
use std::net::TcpStream;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use exograph::access::{Chain, credential};
use exograph::store::testkit::TestRoot;
use exograph::util::now_unix;

/// Generous: the audit machine runs many suites at once.
const ANSWER: Duration = Duration::from_secs(60);

/// A host name an attacker's page would carry after rebinding its name to 127.0.0.1.
const FOREIGN: &str = "rebind.attacker.example";

const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[agents.alice-assistant]
owner = "person:alice"
"#;

const INITIALIZE: &str = r#"{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"audit-p1-13","version":"0"}}}"#;

fn text_of(path: &Path) -> &str {
    path.to_str().expect("a UTF-8 path")
}

/// A root with the config above and a token for `person:alice`.
fn root_and_token() -> (tempfile::TempDir, TestRoot, String) {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    let issued = credential::issue(
        &t.root,
        Chain::parse("person:alice").unwrap(),
        None,
        now_unix(),
    )
    .unwrap();
    (tmp, t, issued.token)
}

/// The 64 hex digits after the id: the only secret part of a token.
fn secret_of(token: &str) -> &str {
    token.rsplit('_').next().unwrap()
}

/// One `exograph serve --http 127.0.0.1:0 [extra]`, stopped when dropped. Everything it
/// writes to standard error is kept.
struct Server {
    child: Child,
    /// `127.0.0.1:<port>`.
    addr: String,
    log: Arc<Mutex<String>>,
}

impl Server {
    fn start(root: &Path, extra: &[&str]) -> Server {
        let mut args = vec!["serve", "--root", text_of(root), "--http", "127.0.0.1:0"];
        args.extend_from_slice(extra);
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(&args)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let log = Arc::new(Mutex::new(String::new()));
        let (tx, rx) = std::sync::mpsc::channel();
        let mut err = child.stderr.take().unwrap();
        let kept = log.clone();
        std::thread::spawn(move || {
            let mut buf = [0u8; 4096];
            let mut pending = String::new();
            loop {
                let n = match err.read(&mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => n,
                };
                let chunk = String::from_utf8_lossy(&buf[..n]).to_string();
                kept.lock().unwrap().push_str(&chunk);
                pending.push_str(&chunk);
                while let Some(end) = pending.find('\n') {
                    let line: String = pending.drain(..=end).collect();
                    if let Some(rest) = line.split(" over HTTP at http://").nth(1) {
                        let _ = tx.send(rest.trim().trim_end_matches("/mcp").to_string());
                    }
                }
            }
        });
        let addr = match rx.recv_timeout(ANSWER) {
            Ok(addr) => addr,
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                panic!(
                    "the server never said where it listens: {}",
                    log.lock().unwrap()
                );
            }
        };
        Server { child, addr, log }
    }

    fn port(&self) -> &str {
        self.addr.rsplit(':').next().unwrap()
    }

    fn log(&self) -> String {
        self.log.lock().unwrap().clone()
    }

    /// Sends `head` (a request line and headers, without the blank line) and `body`,
    /// and reads the answer until the connection closes, `done` holds for what came
    /// so far, or [`ANSWER`] passes.
    fn raw(&self, head: &str, body: &str, done: impl Fn(&str) -> bool) -> Answer {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream
            .set_read_timeout(Some(Duration::from_millis(250)))
            .unwrap();
        let request = format!(
            "{head}\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{body}",
            body.len()
        );
        stream.write_all(request.as_bytes()).unwrap();
        let deadline = Instant::now() + ANSWER;
        let mut bytes = Vec::new();
        let mut buf = [0u8; 8192];
        while Instant::now() < deadline {
            match stream.read(&mut buf) {
                Ok(0) => break,
                Ok(n) => bytes.extend_from_slice(&buf[..n]),
                Err(e)
                    if matches!(
                        e.kind(),
                        std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                    ) => {}
                Err(_) => break,
            }
            if done(&String::from_utf8_lossy(&bytes)) {
                break;
            }
        }
        Answer::parse(String::from_utf8_lossy(&bytes).to_string())
    }

    /// `method target`, with `Host: host` and the given header lines.
    fn send(
        &self,
        method: &str,
        target: &str,
        host: &str,
        headers: &[String],
        body: &str,
    ) -> Answer {
        let mut head = format!("{method} {target} HTTP/1.1\r\nHost: {host}");
        for header in headers {
            head.push_str("\r\n");
            head.push_str(header);
        }
        self.raw(&head, body, Answer::complete)
    }

    /// An MCP `initialize` on `/mcp`, with the given `Host` and other headers.
    fn initialize(&self, host: &str, headers: &[String]) -> Answer {
        let mut all = vec![
            "Content-Type: application/json".to_string(),
            "Accept: application/json, text/event-stream".to_string(),
        ];
        all.extend_from_slice(headers);
        self.send("POST", "/mcp", host, &all, INITIALIZE)
    }

    /// The `Host` value a local client sends.
    fn local_host(&self) -> String {
        format!("localhost:{}", self.port())
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// An HTTP answer, as read off the wire.
#[derive(Debug)]
struct Answer {
    status: u16,
    /// The head, lower-cased, for header lookups.
    head: String,
    body: String,
    whole: String,
}

impl Answer {
    fn parse(whole: String) -> Answer {
        let status = whole
            .split_whitespace()
            .nth(1)
            .and_then(|s| s.parse().ok())
            .unwrap_or(0);
        let (head, body) = whole.split_once("\r\n\r\n").unwrap_or((&whole, ""));
        Answer {
            status,
            head: head.to_ascii_lowercase(),
            body: body.to_string(),
            whole: whole.clone(),
        }
    }

    /// Enough has come to judge: a non-200 head and its body, or a 200 whose event
    /// stream or JSON body holds a JSON-RPC result or error.
    fn complete(so_far: &str) -> bool {
        let Some((head, body)) = so_far.split_once("\r\n\r\n") else {
            return false;
        };
        let ok = head.split_whitespace().nth(1) == Some("200");
        ok && (body.contains("\"result\"") || body.contains("\"error\""))
            && (body.contains("}\n") || body.trim_end().ends_with('}'))
    }

    fn header(&self, name: &str) -> Option<&str> {
        let name = format!("{}:", name.to_ascii_lowercase());
        self.head
            .lines()
            .find_map(|line| line.strip_prefix(&name))
            .map(str::trim)
    }
}

fn bearer(token: &str) -> String {
    format!("Authorization: Bearer {token}")
}

/// Runs `f` on each item on its own thread and gives the answers in order: each
/// refusal waits out the server's 100 ms floor, so side by side keeps the test short.
fn side_by_side<T: Sync, R: Send>(items: &[T], f: impl Fn(&T) -> R + Sync) -> Vec<R> {
    std::thread::scope(|scope| {
        let handles: Vec<_> = items
            .iter()
            .map(|item| {
                let f = &f;
                scope.spawn(move || f(item))
            })
            .collect();
        handles.into_iter().map(|h| h.join().unwrap()).collect()
    })
}

// ---------------------------------------------------------------------------
// The bind address
// ---------------------------------------------------------------------------

/// Without `--allow-remote` the server refuses, before it listens, every address that
/// is not loopback: the wildcard addresses, a documentation address, a name that
/// resolves to the wildcard, and an IPv4-mapped IPv6 address. `--allow-remote` needs
/// `--http`. A loopback address and `localhost` are served on loopback.
#[test]
fn only_loopback_is_bound_without_allow_remote() {
    let (_tmp, t, _token) = root_and_token();
    let root = text_of(t.root.dir());
    for addr in [
        "0.0.0.0:0",
        "[::]:0",
        "192.0.2.1:0",
        "0:0",
        "[::ffff:127.0.0.1]:0",
        "[::ffff:0.0.0.0]:0",
    ] {
        let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root", root, "--http", addr])
            .stdin(Stdio::null())
            .output()
            .unwrap();
        let said = String::from_utf8_lossy(&out.stderr);
        assert!(!out.status.success(), "{addr} was served: {said}");
        assert!(
            said.contains("not a loopback address") && !said.contains("over HTTP at"),
            "{addr}: {said}"
        );
    }
    let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(["serve", "--root", root, "--allow-remote"])
        .stdin(Stdio::null())
        .output()
        .unwrap();
    assert!(!out.status.success());
    assert!(String::from_utf8_lossy(&out.stderr).contains("--allow-remote needs --http"));

    let server = Server::start(t.root.dir(), &[]);
    assert!(server.addr.starts_with("127.0.0.1:"), "{}", server.addr);
}

// ---------------------------------------------------------------------------
// The token: every route, every method
// ---------------------------------------------------------------------------

/// Every route and method, without a token, gets the one `401` with
/// `WWW-Authenticate: Bearer`: `/mcp` and `/credential/exchange` with each method,
/// unknown paths, path variants, the `*` target and an absolute-form target. So does
/// a CORS preflight, without any `Access-Control-Allow-*` header, so a browser page
/// on another origin cannot send a token-bearing request at all.
#[test]
fn every_route_and_method_needs_a_token() {
    let (_tmp, t, _token) = root_and_token();
    let server = Server::start(t.root.dir(), &[]);
    let host = server.local_host();
    let absolute = format!("http://{host}/mcp");
    let mut cases: Vec<(String, String, Vec<String>)> = Vec::new();
    for method in ["GET", "POST", "DELETE", "PUT", "PATCH", "HEAD", "OPTIONS"] {
        for target in [
            "/mcp",
            "/mcp/",
            "/MCP",
            "//mcp",
            "/mcp?x=1",
            "/credential/exchange",
            "/credential/exchange/",
            "/",
            "/nope",
            "/../mcp",
            absolute.as_str(),
        ] {
            cases.push((method.to_string(), target.to_string(), vec![]));
        }
    }
    cases.push(("OPTIONS".into(), "*".into(), vec![]));
    cases.push((
        "OPTIONS".into(),
        "/mcp".into(),
        vec![
            format!("Origin: http://{FOREIGN}"),
            "Access-Control-Request-Method: POST".into(),
            "Access-Control-Request-Headers: authorization, content-type".into(),
        ],
    ));
    let answers = side_by_side(&cases, |(method, target, headers)| {
        server.send(method, target, &host, headers, "")
    });
    let mut body = None;
    for ((method, target, _), answer) in cases.iter().zip(&answers) {
        assert_eq!(answer.status, 401, "{method} {target}: {}", answer.whole);
        assert_eq!(
            answer.header("www-authenticate"),
            Some("bearer"),
            "{method} {target}"
        );
        assert!(
            answer.header("access-control-allow-origin").is_none()
                && answer.header("access-control-allow-headers").is_none(),
            "{method} {target}: {}",
            answer.whole
        );
        if method != "HEAD" {
            let b = body.get_or_insert_with(|| answer.body.clone());
            assert_eq!(b, &answer.body, "{method} {target}");
        }
    }
    assert!(body.unwrap().contains("unauthorized"));
}

/// Malformed tokens, other schemes, a token in a second header, a token in the query
/// string, path, a cookie or another header: each is the same `401` on both routes,
/// and no answer repeats the secret. The same right token then gets in.
#[test]
fn a_malformed_or_misplaced_token_is_the_same_401() {
    let (_tmp, t, token) = root_and_token();
    let server = Server::start(t.root.dir(), &[]);
    let host = server.local_host();
    let secret = secret_of(&token).to_string();
    let id = token.split('_').nth(1).unwrap().to_string();
    let long = "a".repeat(16 * 1024);
    let headers: Vec<Vec<String>> = vec![
        vec!["Authorization: Bearer".into()],
        vec!["Authorization: Bearer ".into()],
        vec!["Authorization: Bearer    ".into()],
        vec!["Authorization: Bearer exg_".into()],
        vec!["Authorization: Bearer exg__".into()],
        vec![format!("Authorization: Bearer {long}")],
        vec![format!("Authorization: Basic {token}")],
        vec![format!("Authorization: {token}")],
        vec![format!("Authorization:Bearer\t{token}")],
        vec![bearer(&token), bearer(&token)],
        vec![bearer(&token), "Authorization: Bearer x".into()],
        vec![format!("Cookie: token={token}")],
        vec![format!("X-Api-Key: {token}")],
        vec![format!("Proxy-Authorization: Bearer {token}")],
        vec![format!("X-Forwarded-Authorization: Bearer {token}")],
    ];
    // Tokens that name the real credential id are counted against that id (10 in a
    // window make it 429), so these go to one route only: five in all.
    let naming_the_id: Vec<Vec<String>> = vec![
        vec![format!("Authorization: Bearer exg_{id}")],
        vec![format!("Authorization: Bearer exg_{id}_")],
        vec![format!("Authorization: Bearer {token}x")],
        vec![format!(
            "Authorization: Bearer {}",
            &token[..token.len() - 1]
        )],
        vec![format!("Authorization: Bearer {token},{token}")],
    ];
    let mut cases: Vec<(String, String, Vec<String>)> = Vec::new();
    for target in ["/mcp", "/credential/exchange"] {
        for h in &headers {
            cases.push(("POST".into(), target.into(), h.clone()));
        }
    }
    for h in naming_the_id {
        cases.push(("POST".into(), "/mcp".into(), h));
    }
    for target in [
        format!("/mcp?token={token}"),
        format!("/mcp?access_token={token}"),
        format!("/credential/exchange?access_token={token}"),
        format!("/{token}"),
    ] {
        cases.push(("POST".into(), target, vec![]));
    }
    let answers = side_by_side(&cases, |(method, target, headers)| {
        server.send(method, target, &host, headers, "{}")
    });
    for ((_, target, headers), answer) in cases.iter().zip(&answers) {
        assert_eq!(answer.status, 401, "{target} {headers:?}: {}", answer.whole);
        assert!(
            !answer.whole.contains(&secret),
            "{target}: {}",
            answer.whole
        );
        assert_eq!(answers[0].body, answer.body, "{target} {headers:?}");
    }
    // After all that, still under every limit, the right token gets in.
    let answer = server.initialize(&host, &[bearer(&token)]);
    assert_eq!(answer.status, 200, "{}", answer.whole);
    assert!(
        answer.header("mcp-session-id").is_some(),
        "{}",
        answer.whole
    );
}

/// Over everything a client can do wrong or right, the server's standard error never
/// holds a token, its secret, or `exg_`; neither does any answer except the one that
/// hands out an exchanged token. The server never builds a URL with a token in it.
#[test]
fn a_token_never_reaches_the_log_or_an_answer() {
    let (_tmp, t, token) = root_and_token();
    let server = Server::start(t.root.dir(), &[]);
    let host = server.local_host();
    let secret = secret_of(&token).to_string();
    let mut answers = Vec::new();
    for (target, headers, body) in [
        (format!("/mcp?token={token}"), vec![], String::new()),
        (format!("/{token}"), vec![], String::new()),
        (
            "/mcp".to_string(),
            vec![format!("X-Forwarded-For: {token}")],
            String::new(),
        ),
        (
            "/credential/exchange".to_string(),
            vec![bearer(&token)],
            format!("{{\"agent\":{}}}", 7),
        ),
        (
            "/credential/exchange".to_string(),
            vec![bearer(&token)],
            "{\"agent\":\"nobody\",\"extra\":1}".to_string(),
        ),
        (
            "/credential/exchange".to_string(),
            vec![bearer(&token)],
            format!("{{\"agent\":\"{token}\"}}"),
        ),
    ] {
        answers.push(server.send("POST", &target, &host, &headers, &body));
    }
    answers.push(server.initialize(&host, &[bearer(&token)]));
    answers.push(server.send("GET", "/nope", &host, &[bearer(&token)], ""));
    // A request with the token as the Host header (a client bug), and in the path of
    // a request with the right token.
    answers.push(server.send("POST", "/mcp", &token, &[], ""));
    answers.push(server.send("GET", &format!("/x/{token}"), &host, &[bearer(&token)], ""));
    for answer in &answers {
        assert!(answer.status != 0, "no answer");
        assert!(
            answer.header("location").is_none(),
            "a redirect: {}",
            answer.whole
        );
    }
    // The last exchange names an agent that is the caller's own token: the error text,
    // if any, goes back to the one client that sent it, and that is not a leak. All
    // other answers must not hold the secret.
    for (i, answer) in answers.iter().enumerate() {
        if i != 5 {
            assert!(!answer.whole.contains(&secret), "{i}: {}", answer.whole);
        }
    }
    let log = server.log();
    assert!(log.contains("over HTTP at http://"), "{log}");
    assert!(!log.contains("exg_"), "{log}");
    assert!(!log.contains(&secret), "{log}");
}

// ---------------------------------------------------------------------------
// Host and Origin: DNS-rebinding shaped requests
// ---------------------------------------------------------------------------

/// In the default (loopback) mode rmcp checks `Host` on `/mcp`: with a right token, a
/// foreign host name, with or without a port, a name that only starts like a loopback
/// name, and a foreign `Host` with `X-Forwarded-Host: localhost` or an absolute-form
/// target naming localhost, are all `403`. The loopback names are served.
#[test]
fn mcp_checks_the_host_in_the_default_mode() {
    let (_tmp, t, token) = root_and_token();
    let server = Server::start(t.root.dir(), &[]);
    let port = server.port().to_string();
    let auth = bearer(&token);
    let refused: Vec<(String, Vec<String>)> = vec![
        (FOREIGN.to_string(), vec![]),
        (format!("{FOREIGN}:{port}"), vec![]),
        (format!("localhost.{FOREIGN}:{port}"), vec![]),
        (format!("127.0.0.1.nip.io:{port}"), vec![]),
        (
            format!("{FOREIGN}:{port}"),
            vec![format!("X-Forwarded-Host: localhost:{port}")],
        ),
        (
            format!("{FOREIGN}:{port}"),
            vec![format!("Forwarded: host=localhost:{port}")],
        ),
    ];
    let answers = side_by_side(&refused, |(host, extra)| {
        let mut headers = vec![auth.clone()];
        headers.extend_from_slice(extra);
        server.initialize(host, &headers)
    });
    for ((host, extra), answer) in refused.iter().zip(&answers) {
        assert_eq!(answer.status, 403, "{host} {extra:?}: {}", answer.whole);
        assert!(answer.header("mcp-session-id").is_none());
    }
    // Absolute form: the request line names localhost, the Host header the attacker.
    let answer = server.raw(
        &format!(
            "POST http://localhost:{port}/mcp HTTP/1.1\r\nHost: {FOREIGN}:{port}\r\n{auth}\r\n\
             Content-Type: application/json\r\nAccept: application/json, text/event-stream"
        ),
        INITIALIZE,
        Answer::complete,
    );
    assert_eq!(answer.status, 403, "{}", answer.whole);

    for host in [
        format!("localhost:{port}"),
        format!("127.0.0.1:{port}"),
        "localhost".to_string(),
    ] {
        let answer = server.initialize(&host, std::slice::from_ref(&auth));
        assert_eq!(answer.status, 200, "{host}: {}", answer.whole);
    }
}

/// Finding P1-13-1. In the default mode `Host` is checked by rmcp, so only on `/mcp`.
/// `POST /credential/exchange` is answered by exograph before rmcp and never looks at
/// `Host`: a request naming a foreign host is served and hands out a new token. It
/// should be refused like `/mcp`.
#[test]
fn the_exchange_checks_the_host_like_mcp() {
    let (_tmp, t, token) = root_and_token();
    let server = Server::start(t.root.dir(), &[]);
    let host = format!("{FOREIGN}:{}", server.port());
    let mcp = server.initialize(&host, &[bearer(&token)]);
    assert_eq!(mcp.status, 403, "/mcp: {}", mcp.whole);
    let exchange = server.send(
        "POST",
        "/credential/exchange",
        &host,
        &[bearer(&token), "Content-Type: application/json".into()],
        r#"{"agent":"alice-assistant"}"#,
    );
    assert_eq!(
        exchange.status,
        403,
        "POST /credential/exchange with Host: {host} was answered {}; a new token handed out: {}",
        exchange.status,
        exchange.body.contains("\"token\":\"exg_")
    );
}

/// Finding P1-13-2. With `--allow-remote` the server calls rmcp's
/// `disable_allowed_hosts()`, and there is no option to name the host names a
/// deployment uses, so any `Host` is served on every route.
#[test]
fn allow_remote_keeps_host_validation() {
    let (_tmp, t, token) = root_and_token();
    let server = Server::start(t.root.dir(), &["--allow-remote"]);
    let host = format!("{FOREIGN}:{}", server.port());
    let answer = server.initialize(&host, &[bearer(&token)]);
    assert_eq!(
        answer.status,
        403,
        "with --allow-remote, initialize with Host: {host} was answered {} (session {:?})",
        answer.status,
        answer.header("mcp-session-id")
    );
}

/// Finding P1-13-3. No `Origin` is ever checked: rmcp checks it only when given a list
/// of allowed origins, and exograph gives none. A request from a page on a foreign
/// origin, with a loopback `Host`, is served.
#[test]
fn a_foreign_origin_is_refused() {
    let (_tmp, t, token) = root_and_token();
    for extra in [&[][..], &["--allow-remote"][..]] {
        let server = Server::start(t.root.dir(), extra);
        let answer = server.initialize(
            &server.local_host(),
            &[bearer(&token), format!("Origin: http://{FOREIGN}")],
        );
        assert_eq!(
            answer.status,
            403,
            "{extra:?}: initialize with Origin: http://{FOREIGN} was answered {} (session {:?})",
            answer.status,
            answer.header("mcp-session-id")
        );
    }
}

// ---------------------------------------------------------------------------
// Behind a proxy: X-Forwarded-* is not trusted
// ---------------------------------------------------------------------------

/// The limiter counts a source by the peer's address and by nothing a client sends:
/// 100 refused tokens, each claiming a different client in `X-Forwarded-For`,
/// `X-Real-IP` and `Forwarded`, lock the one real source, so the next wrong token is
/// `429` whatever it claims. The right token still gets in.
#[test]
fn forwarded_headers_do_not_move_the_source() {
    let (_tmp, t, token) = root_and_token();
    let server = Server::start(t.root.dir(), &[]);
    let host = server.local_host();
    let claims: Vec<usize> = (0..100).collect();
    // 20 threads of 5 requests: each refusal waits out the 100 ms floor.
    let chunks: Vec<&[usize]> = claims.chunks(5).collect();
    let statuses: Vec<Vec<u16>> = side_by_side(&chunks, |chunk| {
        chunk
            .iter()
            .map(|n| {
                let ip = format!("198.51.100.{}", n + 1);
                let headers = vec![
                    "Authorization: Bearer not-a-token".to_string(),
                    format!("X-Forwarded-For: {ip}"),
                    format!("X-Real-IP: {ip}"),
                    format!("Forwarded: for={ip};proto=https"),
                ];
                server.send("POST", "/mcp", &host, &headers, "").status
            })
            .collect()
    });
    let statuses: Vec<u16> = statuses.into_iter().flatten().collect();
    assert!(statuses.iter().all(|s| *s == 401), "{statuses:?}");
    let next = server.send(
        "POST",
        "/mcp",
        &host,
        &[
            "Authorization: Bearer not-a-token".into(),
            "X-Forwarded-For: 203.0.113.9".into(),
            "X-Real-IP: 203.0.113.9".into(),
            "Forwarded: for=203.0.113.9".into(),
        ],
        "",
    );
    assert_eq!(next.status, 429, "{}", next.whole);
    assert!(next.header("retry-after").is_some());
    let right = server.initialize(
        &host,
        &[bearer(&token), "X-Forwarded-For: 203.0.113.9".into()],
    );
    assert_eq!(right.status, 200, "{}", right.whole);
}
