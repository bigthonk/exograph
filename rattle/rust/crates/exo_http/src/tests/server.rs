//! Loopback tests: a server on 127.0.0.1:0 with a test handler, spoken to in raw HTTP
//! over `std::net::TcpStream`.

use std::io::{ErrorKind, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::{Duration, Instant};

use crate::parse::{Head, Limits, Request};
use crate::policy::{Source, bearer};
use crate::response::{Event, EventStream, Next, Response};
use crate::server::{
    Admission, Config, Handler, Notice, Open, Server, Stopper, forget_closed, has_room,
};

/// A stream of a few events, then quiet for a while, then over.
struct Events {
    events: Vec<Event>,
    at: usize,
    quiet_until: Instant,
}

impl EventStream for Events {
    fn next(&mut self, wait: Duration) -> Next {
        if let Some(event) = self.events.get(self.at) {
            self.at += 1;
            return Next::Event(event.clone());
        }
        let left = self.quiet_until.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Next::End;
        }
        std::thread::sleep(left.min(wait));
        Next::Idle
    }
}

fn events(events: Vec<Event>, quiet: Duration) -> Response<Events> {
    Response::events(Events {
        events,
        at: 0,
        quiet_until: Instant::now() + quiet,
    })
}

#[derive(Default)]
struct Routes {
    refusing: AtomicUsize,
}

impl Handler for Routes {
    type Ticket = usize;
    type Stream = Events;

    fn admit(&self, head: &Head, _peer: SocketAddr) -> Admission<usize, Events> {
        match head.path() {
            "/secret" => match bearer(head) {
                Some("good") => Admission::Accept {
                    ticket: 0,
                    max_body: 1024,
                },
                _ => Admission::Reject(
                    Response::json(401, b"{\"error\":\"unauthorized\"}".to_vec())
                        .header("www-authenticate", "Bearer"),
                ),
            },
            "/small" => Admission::Accept {
                ticket: 1,
                max_body: 16,
            },
            "/nope" => Admission::Reject(Response::text(404, "not found\n")),
            _ => Admission::Accept {
                ticket: 2,
                max_body: 1 << 20,
            },
        }
    }

    fn handle(&self, _ticket: usize, request: Request, peer: SocketAddr) -> Response<Events> {
        match request.head.path() {
            "/echo" => Response::new(200)
                .header("x-method", &request.head.method)
                .header(
                    "x-loopback",
                    if peer.ip().is_loopback() { "yes" } else { "no" },
                )
                .body(request.body),
            "/events" => events(
                vec![
                    Event {
                        comment: None,
                        event: None,
                        data: Some(String::new()),
                        id: Some("0".into()),
                        retry: Some(3000),
                    },
                    Event {
                        comment: None,
                        event: None,
                        data: Some("{\"n\":1}".into()),
                        id: Some("1".into()),
                        retry: None,
                    },
                    Event::data("two\nlines"),
                ],
                Duration::ZERO,
            ),
            "/quiet" => events(vec![Event::data("first")], Duration::from_millis(450)),
            "/long" => events(vec![Event::data("first")], Duration::from_secs(60)),
            "/split" => Response::new(200).header("x-bad", "a\r\nx-injected: 1"),
            "/bye" => Response::text(200, "bye\n").header("connection", "close"),
            "/empty" => Response::new(202),
            _ => Response::text(200, "ok\n"),
        }
    }

    fn notice(&self, notice: Notice) {
        if let Notice::Refusing(_) = notice {
            self.refusing.fetch_add(1, Ordering::SeqCst);
        }
    }
}

/// A running server; stopped when dropped.
struct Running {
    addr: SocketAddr,
    stopper: Stopper,
    routes: Arc<Routes>,
    returned: Arc<AtomicBool>,
}

impl Drop for Running {
    fn drop(&mut self) {
        self.stopper.stop();
    }
}

fn config() -> Config {
    Config {
        limits: Limits::standard(),
        head_timeout: Duration::from_secs(20),
        body_timeout: Some(Duration::from_secs(20)),
        write_timeout: Some(Duration::from_secs(20)),
        max_connections: 64,
        max_per_source: None,
        max_requests: 100,
        ping_every: Duration::from_secs(15),
        refuse_with_503: false,
        send_date: false,
        linger: Duration::from_millis(200),
    }
}

fn start(config: Config) -> Running {
    let server = Server::bind(SocketAddr::from(([127, 0, 0, 1], 0))).unwrap();
    let addr = server.local_addr();
    let stopper = server.stopper();
    let routes = Arc::new(Routes::default());
    let returned = Arc::new(AtomicBool::new(false));
    let (for_thread, flag) = (routes.clone(), returned.clone());
    std::thread::spawn(move || {
        server.serve(config, for_thread);
        flag.store(true, Ordering::SeqCst);
    });
    Running {
        addr,
        stopper,
        routes,
        returned,
    }
}

/// One response as a client reads it.
#[derive(Debug)]
struct Reply {
    status: u16,
    /// The head's text, status line and all.
    head: String,
    body: Vec<u8>,
}

impl Reply {
    fn header(&self, name: &str) -> Option<&str> {
        for line in self.head.split("\r\n").skip(1) {
            if let Some((key, value)) = line.split_once(": ")
                && key == name
            {
                return Some(value);
            }
        }
        None
    }

    fn text(&self) -> String {
        String::from_utf8_lossy(&self.body).into_owned()
    }
}

struct Client {
    stream: TcpStream,
    /// Bytes read and not yet used.
    rest: Vec<u8>,
}

impl Client {
    fn connect(addr: SocketAddr) -> Client {
        let stream = TcpStream::connect(addr).unwrap();
        stream
            .set_read_timeout(Some(Duration::from_secs(10)))
            .unwrap();
        Client {
            stream,
            rest: Vec::new(),
        }
    }

    fn send(&mut self, bytes: &[u8]) {
        self.stream.write_all(bytes).unwrap();
    }

    /// Reads more; `false` when the server has closed.
    fn more(&mut self) -> bool {
        let mut buf = [0u8; 4096];
        match self.stream.read(&mut buf) {
            Ok(0) => false,
            Ok(n) => {
                self.rest.extend_from_slice(&buf[..n]);
                true
            }
            Err(e) if e.kind() == ErrorKind::ConnectionReset => false,
            Err(e) => panic!("no answer: {e}"),
        }
    }

    fn until(&mut self, mark: &[u8]) -> Vec<u8> {
        loop {
            if let Some(at) = self.rest.windows(mark.len()).position(|w| w == mark) {
                let rest = self.rest.split_off(at + mark.len());
                return std::mem::replace(&mut self.rest, rest);
            }
            assert!(
                self.more(),
                "closed before {:?}; got {:?}",
                mark,
                String::from_utf8_lossy(&self.rest)
            );
        }
    }

    fn exactly(&mut self, n: usize) -> Vec<u8> {
        while self.rest.len() < n {
            assert!(self.more(), "closed {} bytes short", n - self.rest.len());
        }
        let rest = self.rest.split_off(n);
        std::mem::replace(&mut self.rest, rest)
    }

    fn head(&mut self) -> Reply {
        let head = String::from_utf8(self.until(b"\r\n\r\n")).unwrap();
        let status = head[9..12].parse().unwrap();
        Reply {
            status,
            head: head[..head.len() - 4].to_string(),
            body: Vec::new(),
        }
    }

    /// Reads one whole response: by its length, its chunks, or to the end.
    fn reply(&mut self) -> Reply {
        let mut reply = self.head();
        if reply.header("transfer-encoding") == Some("chunked") {
            loop {
                let line = String::from_utf8(self.until(b"\r\n")).unwrap();
                let size = usize::from_str_radix(line.trim_end(), 16).unwrap();
                let data = self.exactly(size + 2);
                assert!(data.ends_with(b"\r\n"));
                if size == 0 {
                    break;
                }
                reply.body.extend_from_slice(&data[..size]);
            }
        } else if let Some(length) = reply.header("content-length") {
            reply.body = self.exactly(length.parse().unwrap());
        } else if reply.status >= 200 && reply.status != 204 {
            while self.more() {}
            reply.body = std::mem::take(&mut self.rest);
        }
        reply
    }

    fn ask(&mut self, request: &[u8]) -> Reply {
        self.send(request);
        self.reply()
    }

    /// True when the server closes within `within`, sending nothing more.
    fn closed_within(&mut self, within: Duration) -> bool {
        self.stream.set_read_timeout(Some(within)).unwrap();
        let mut buf = [0u8; 256];
        match self.stream.read(&mut buf) {
            Ok(0) => true,
            Ok(n) => panic!("unexpected bytes: {:?}", String::from_utf8_lossy(&buf[..n])),
            Err(e) => e.kind() == ErrorKind::ConnectionReset,
        }
    }
}

const WAIT: Duration = Duration::from_secs(10);

#[test]
fn a_post_is_answered() {
    let server = start(config());
    let mut client = Client::connect(server.addr);
    let reply = client
        .ask(b"POST /echo HTTP/1.1\r\nHost: localhost\r\nContent-Length: 11\r\n\r\nhello world");
    assert_eq!(
        reply.head,
        "HTTP/1.1 200 OK\r\nx-method: POST\r\nx-loopback: yes\r\ncontent-length: 11"
    );
    assert_eq!(reply.body, b"hello world");
}

#[test]
fn a_date_is_sent_when_asked_for() {
    let server = start(Config {
        send_date: true,
        ..config()
    });
    let reply = Client::connect(server.addr).ask(b"GET / HTTP/1.1\r\n\r\n");
    let date = reply.header("date").unwrap();
    assert_eq!(date.len(), 29, "{date}");
    assert!(date.ends_with(" GMT"));
    assert!(reply.head.ends_with(date));
}

#[test]
fn a_connection_is_used_again() {
    let server = start(config());
    let mut client = Client::connect(server.addr);
    for n in 0..5 {
        let body = format!("request {n}");
        let request = format!(
            "POST /echo HTTP/1.1\r\nContent-Length: {}\r\n\r\n{body}",
            body.len()
        );
        let reply = client.ask(request.as_bytes());
        assert_eq!(reply.status, 200);
        assert_eq!(reply.text(), body);
        assert_eq!(reply.header("connection"), None);
    }
    // A chunked request, sent in pieces.
    client.send(b"POST /echo HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n4\r\nchun");
    client.send(b"\r\n3\r\nked\r\n0\r\n");
    client.send(b"\r\n");
    assert_eq!(client.reply().text(), "chunked");
    // Two requests sent at once are answered in order.
    client.send(b"POST /echo HTTP/1.1\r\nContent-Length: 1\r\n\r\naPOST /echo HTTP/1.1\r\nContent-Length: 1\r\n\r\nb");
    assert_eq!(client.reply().text(), "a");
    assert_eq!(client.reply().text(), "b");
    assert_eq!(
        client.ask(b"GET /empty HTTP/1.1\r\n\r\n").head,
        "HTTP/1.1 202 Accepted\r\ncontent-length: 0"
    );
}

#[test]
fn a_connection_answers_only_so_many_requests() {
    let server = start(Config {
        max_requests: 3,
        ..config()
    });
    let mut client = Client::connect(server.addr);
    assert_eq!(
        client.ask(b"GET / HTTP/1.1\r\n\r\n").header("connection"),
        None
    );
    assert_eq!(
        client.ask(b"GET / HTTP/1.1\r\n\r\n").header("connection"),
        None
    );
    let last = client.ask(b"GET / HTTP/1.1\r\n\r\n");
    assert_eq!(last.status, 200);
    assert_eq!(last.header("connection"), Some("close"));
    assert!(client.closed_within(WAIT));
}

#[test]
fn a_connection_closes_when_either_side_says_so() {
    let server = start(config());
    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"GET / HTTP/1.1\r\nConnection: close\r\n\r\n");
    assert_eq!(reply.header("connection"), Some("close"));
    assert_eq!(reply.text(), "ok\n");
    assert!(client.closed_within(WAIT));

    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"GET /bye HTTP/1.1\r\n\r\n");
    assert_eq!(
        reply.head,
        "HTTP/1.1 200 OK\r\ncontent-type: text/plain; charset=utf-8\r\ncontent-length: 4\r\nconnection: close"
    );
    assert!(client.closed_within(WAIT));

    // HTTP/1.0 closes unless it asks otherwise.
    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"GET / HTTP/1.0\r\n\r\n");
    assert!(reply.head.starts_with("HTTP/1.0 200 OK\r\n"));
    assert_eq!(reply.header("connection"), Some("close"));
    assert!(client.closed_within(WAIT));
    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"GET / HTTP/1.0\r\nConnection: keep-alive\r\n\r\n");
    assert_eq!(reply.header("connection"), Some("keep-alive"));
    assert_eq!(
        client.ask(b"GET / HTTP/1.0\r\n\r\n").header("connection"),
        Some("close")
    );
}

#[test]
fn a_body_over_its_limit_is_413_and_the_connection_closes() {
    let server = start(config());
    // The length says so: answered before any of the body is sent.
    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"POST /small HTTP/1.1\r\nContent-Length: 17\r\n\r\n");
    assert_eq!(reply.status, 413);
    assert_eq!(reply.header("connection"), Some("close"));
    assert_eq!(reply.text(), "Payload Too Large\n");
    assert!(client.closed_within(WAIT));
    // A huge length is not a reason to allocate or to wait.
    let mut client = Client::connect(server.addr);
    assert_eq!(
        client
            .ask(b"POST /small HTTP/1.1\r\nContent-Length: 18446744073709551615\r\n\r\n")
            .status,
        413
    );
    // Chunks that add up to too much.
    let mut client = Client::connect(server.addr);
    client.send(b"POST /small HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n10\r\n0123456789abcdef\r\n1\r\n");
    assert_eq!(client.reply().status, 413);
    assert!(client.closed_within(WAIT));
    // At the limit it is served, and the connection lives on.
    let mut client = Client::connect(server.addr);
    assert_eq!(
        client
            .ask(b"POST /small HTTP/1.1\r\nContent-Length: 16\r\n\r\n0123456789abcdef")
            .status,
        200
    );
    assert_eq!(client.ask(b"GET / HTTP/1.1\r\n\r\n").status, 200);
}

#[test]
fn a_request_that_does_not_parse_is_answered_and_the_connection_closes() {
    let limits = Limits {
        max_request_line: 64,
        max_header_line: 64,
        max_headers: 4,
        max_head_bytes: 200,
    };
    let server = start(Config { limits, ..config() });
    let long_target = format!("GET /{} HTTP/1.1\r\n\r\n", "a".repeat(80));
    let long_header = format!("GET / HTTP/1.1\r\nA: {}\r\n\r\n", "b".repeat(80));
    let cases: [(&[u8], u16); 8] = [
        (b"NOT HTTP\r\n\r\n", 400),
        (b"GET / HTTP/1.1\nHost: x\n\n", 400),
        (
            b"POST / HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\na",
            400,
        ),
        (
            b"POST / HTTP/1.1\r\nContent-Length: 1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
            400,
        ),
        (b"GET / HTTP/1.1\r\nA: b\r\n c\r\n\r\n", 400),
        (long_target.as_bytes(), 414),
        (long_header.as_bytes(), 431),
        (
            b"GET / HTTP/1.1\r\na:1\r\nb:2\r\nc:3\r\nd:4\r\ne:5\r\n\r\n",
            431,
        ),
    ];
    for (request, status) in cases {
        let mut client = Client::connect(server.addr);
        let reply = client.ask(request);
        assert_eq!(
            reply.status,
            status,
            "{:?}",
            String::from_utf8_lossy(request)
        );
        assert_eq!(reply.header("connection"), Some("close"));
        assert_eq!(reply.header("content-length"), Some("0"));
        assert!(client.closed_within(WAIT));
    }
    // A bad chunk, after the head was admitted.
    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"POST /echo HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n");
    assert_eq!(reply.status, 400);
    assert!(client.closed_within(WAIT));
    // The server is none the worse.
    assert_eq!(
        Client::connect(server.addr)
            .ask(b"GET / HTTP/1.1\r\n\r\n")
            .status,
        200
    );
}

#[test]
fn bytes_that_are_not_http_harm_nothing() {
    let server = start(config());
    let mut state = 0x9e37_79b9_7f4a_7c15u64;
    for round in 0..24 {
        let mut junk = Vec::new();
        for _ in 0..(round * 37 + 5) {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            junk.push((state >> 24) as u8);
        }
        junk.extend_from_slice(b"\r\n\r\n");
        let mut stream = TcpStream::connect(server.addr).unwrap();
        stream.set_read_timeout(Some(WAIT)).unwrap();
        let _ = stream.write_all(&junk);
        let mut answer = Vec::new();
        let _ = stream.read_to_end(&mut answer);
        if !answer.is_empty() {
            assert!(
                answer.starts_with(b"HTTP/1.1 4"),
                "{:?}",
                String::from_utf8_lossy(&answer)
            );
        }
    }
    assert_eq!(
        Client::connect(server.addr)
            .ask(b"GET / HTTP/1.1\r\n\r\n")
            .status,
        200
    );
}

#[test]
fn a_half_sent_or_idle_connection_is_closed() {
    let server = start(Config {
        head_timeout: Duration::from_millis(200),
        ..config()
    });
    let began = Instant::now();
    // The slowloris: a request head that never ends.
    let mut slow = Client::connect(server.addr);
    slow.send(b"POST /mcp HTTP/1.1\r\nHost: x\r\n");
    // A connection that sends nothing.
    let mut silent = Client::connect(server.addr);
    // A kept-alive connection gone idle after one answer.
    let mut idle = Client::connect(server.addr);
    assert_eq!(idle.ask(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n").status, 200);
    for (name, client) in [
        ("slow", &mut slow),
        ("silent", &mut silent),
        ("idle", &mut idle),
    ] {
        assert!(client.closed_within(WAIT), "{name} was not closed");
    }
    assert!(began.elapsed() >= Duration::from_millis(200));
}

#[test]
fn a_head_sent_a_byte_at_a_time_gets_no_more_time() {
    // The deadline is for the whole head, not for each read.
    let server = start(Config {
        head_timeout: Duration::from_millis(300),
        ..config()
    });
    let mut client = Client::connect(server.addr);
    let began = Instant::now();
    let mut closed = false;
    for _ in 0..100 {
        if client.stream.write_all(b"X").is_err() {
            closed = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    assert!(closed || client.closed_within(WAIT));
    assert!(
        began.elapsed() < Duration::from_secs(8),
        "{:?}",
        began.elapsed()
    );
}

#[test]
fn a_body_that_stops_coming_is_408() {
    let server = start(Config {
        body_timeout: Some(Duration::from_millis(200)),
        ..config()
    });
    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"POST /echo HTTP/1.1\r\nContent-Length: 10\r\n\r\nhalf");
    assert_eq!(
        reply.head,
        "HTTP/1.1 408 Request Timeout\r\ncontent-length: 0\r\nconnection: close"
    );
    assert!(client.closed_within(WAIT));
}

#[test]
fn events_are_streamed_in_chunks() {
    let server = start(config());
    let mut client = Client::connect(server.addr);
    client.send(b"GET /events HTTP/1.1\r\nAccept: text/event-stream\r\n\r\n");
    let head = client.head();
    assert_eq!(
        head.head,
        "HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ncache-control: no-cache\r\n\
         x-accel-buffering: no\r\ntransfer-encoding: chunked"
    );
    // One chunk for each event, then the end.
    let wire = String::from_utf8(client.until(b"0\r\n\r\n")).unwrap();
    assert_eq!(
        wire,
        "1a\r\ndata: \nid: 0\nretry: 3000\n\n\r\n\
         15\r\ndata: {\"n\":1}\nid: 1\n\n\r\n\
         17\r\ndata: two\ndata: lines\n\n\r\n\
         0\r\n\r\n"
    );
    // The stream ended cleanly: the connection serves the next request.
    assert_eq!(
        client
            .ask(b"GET /events HTTP/1.1\r\n\r\n")
            .text()
            .matches("data: ")
            .count(),
        4
    );
    assert_eq!(client.ask(b"GET / HTTP/1.1\r\n\r\n").text(), "ok\n");
}

#[test]
fn a_quiet_stream_is_pinged() {
    let server = start(Config {
        ping_every: Duration::from_millis(100),
        ..config()
    });
    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"GET /quiet HTTP/1.1\r\n\r\n");
    let text = reply.text();
    assert!(text.starts_with("data: first\n\n:\n\n"), "{text:?}");
    let pings = text.matches(":\n\n").count();
    // 450 ms of quiet at a ping each 100 ms: four, give or take the scheduler.
    assert!((2..=5).contains(&pings), "{text:?}");
    assert_eq!(text.len(), "data: first\n\n".len() + 3 * pings);
}

#[test]
fn a_stream_over_http_1_0_ends_with_the_connection() {
    let server = start(config());
    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"GET /events HTTP/1.0\r\nConnection: keep-alive\r\n\r\n");
    assert_eq!(reply.header("transfer-encoding"), None);
    assert_eq!(reply.header("connection"), Some("close"));
    assert_eq!(
        reply.text(),
        "data: \nid: 0\nretry: 3000\n\ndata: {\"n\":1}\nid: 1\n\ndata: two\ndata: lines\n\n"
    );
}

#[test]
fn a_client_that_leaves_a_stream_frees_its_place() {
    let server = start(Config {
        max_connections: 1,
        ping_every: Duration::from_millis(50),
        ..config()
    });
    let mut client = Client::connect(server.addr);
    client.send(b"GET /long HTTP/1.1\r\n\r\n");
    assert_eq!(client.head().status, 200);
    drop(client);
    // The next ping finds the client gone; the one place comes back.
    let deadline = Instant::now() + WAIT;
    loop {
        let mut next = TcpStream::connect(server.addr).unwrap();
        next.set_read_timeout(Some(WAIT)).unwrap();
        let _ = next.write_all(b"GET / HTTP/1.1\r\nConnection: close\r\n\r\n");
        let mut answer = Vec::new();
        let _ = next.read_to_end(&mut answer);
        if answer.starts_with(b"HTTP/1.1 200") {
            break;
        }
        assert!(Instant::now() < deadline, "no place came back");
        std::thread::sleep(Duration::from_millis(50));
    }
}

#[test]
fn a_request_refused_from_its_head_has_no_body_read() {
    let server = start(config());
    // All of the body is there already: the connection goes on.
    let mut client = Client::connect(server.addr);
    let reply = client
        .ask(b"POST /secret HTTP/1.1\r\nAuthorization: Bearer bad\r\nContent-Length: 2\r\n\r\n{}");
    assert_eq!(
        reply.head,
        "HTTP/1.1 401 Unauthorized\r\ncontent-type: application/json\r\nwww-authenticate: Bearer\r\ncontent-length: 24"
    );
    assert_eq!(reply.text(), "{\"error\":\"unauthorized\"}");
    let reply = client
        .ask(b"POST /secret HTTP/1.1\r\nAuthorization: Bearer good\r\nContent-Length: 2\r\n\r\n{}");
    assert_eq!(reply.text(), "ok\n");
    // The body is still to come, however large it claims to be: answered at once,
    // and closed.
    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"POST /secret HTTP/1.1\r\nContent-Length: 4000000000\r\n\r\npart");
    assert_eq!(reply.status, 401);
    assert_eq!(reply.header("connection"), Some("close"));
    assert!(client.closed_within(WAIT));
    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"POST /nope HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhel");
    assert_eq!(reply.status, 404);
    assert_eq!(reply.header("connection"), Some("close"));
    assert!(client.closed_within(WAIT));
}

#[test]
fn expect_continue_is_answered_before_the_body() {
    let server = start(config());
    let mut client = Client::connect(server.addr);
    client.send(b"POST /echo HTTP/1.1\r\nExpect: 100-continue\r\nContent-Length: 4\r\n\r\n");
    assert_eq!(client.until(b"\r\n\r\n"), b"HTTP/1.1 100 Continue\r\n\r\n");
    client.send(b"body");
    assert_eq!(client.reply().text(), "body");
    // Refused from its head: no 100, just the answer.
    client.send(b"POST /nope HTTP/1.1\r\nExpect: 100-continue\r\nContent-Length: 4\r\n\r\n");
    let reply = client.reply();
    assert_eq!(reply.status, 404);
    assert_eq!(reply.header("connection"), Some("close"));
}

#[test]
fn head_gets_the_head_alone() {
    let server = start(config());
    let mut client = Client::connect(server.addr);
    client.send(b"HEAD / HTTP/1.1\r\n\r\n");
    let head = client.head();
    assert_eq!(
        head.head,
        "HTTP/1.1 200 OK\r\ncontent-type: text/plain; charset=utf-8\r\ncontent-length: 3"
    );
    // No body followed: the next answer starts right after.
    assert_eq!(client.ask(b"GET / HTTP/1.1\r\n\r\n").text(), "ok\n");
    client.send(b"HEAD /events HTTP/1.1\r\n\r\n");
    assert_eq!(
        client.head().header("content-type"),
        Some("text/event-stream")
    );
    assert_eq!(client.ask(b"GET / HTTP/1.1\r\n\r\n").text(), "ok\n");
}

#[test]
fn a_response_that_cannot_be_written_is_500() {
    let server = start(config());
    let mut client = Client::connect(server.addr);
    let reply = client.ask(b"GET /split HTTP/1.1\r\n\r\n");
    assert_eq!(
        reply.head,
        "HTTP/1.1 500 Internal Server Error\r\ncontent-length: 0\r\nconnection: close"
    );
    assert!(client.closed_within(WAIT));
}

#[test]
fn many_connections_at_once() {
    let server = start(config());
    let addr = server.addr;
    let done = Arc::new(AtomicUsize::new(0));
    let mut threads = Vec::new();
    for t in 0..32usize {
        let done = done.clone();
        threads.push(std::thread::spawn(move || {
            let mut client = Client::connect(addr);
            for n in 0..20usize {
                let body = format!(
                    "thread {t} request {n} {}",
                    "x".repeat((t * 31 + n * 7) % 900)
                );
                let request = format!(
                    "POST /echo HTTP/1.1\r\nContent-Length: {}\r\n\r\n{body}",
                    body.len()
                );
                let reply = client.ask(request.as_bytes());
                assert_eq!(reply.status, 200);
                assert_eq!(reply.text(), body);
                done.fetch_add(1, Ordering::SeqCst);
            }
        }));
    }
    for thread in threads {
        thread.join().unwrap();
    }
    assert_eq!(done.load(Ordering::SeqCst), 32 * 20);
}

#[test]
fn connections_beyond_the_cap_are_closed_and_places_come_back() {
    let server = start(Config {
        max_connections: 3,
        ..config()
    });
    let mut held: Vec<Client> = (0..3).map(|_| Client::connect(server.addr)).collect();
    // The three are served.
    for client in &mut held {
        assert_eq!(client.ask(b"GET / HTTP/1.1\r\n\r\n").status, 200);
    }
    let mut extra = Client::connect(server.addr);
    assert!(extra.closed_within(WAIT));
    let mut another = Client::connect(server.addr);
    assert!(another.closed_within(WAIT));
    // Said once, not for each.
    assert_eq!(server.routes.refusing.load(Ordering::SeqCst), 1);
    drop(held);
    let deadline = Instant::now() + WAIT;
    loop {
        let mut next = TcpStream::connect(server.addr).unwrap();
        next.set_read_timeout(Some(WAIT)).unwrap();
        let _ = next.write_all(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n");
        let mut buf = [0u8; 64];
        if matches!(next.read(&mut buf), Ok(n) if buf[..n].starts_with(b"HTTP/1.1 200")) {
            break;
        }
        assert!(Instant::now() < deadline, "no place came back");
        std::thread::sleep(Duration::from_millis(50));
    }
}

#[test]
fn a_refusal_can_be_a_503() {
    let server = start(Config {
        max_connections: 1,
        refuse_with_503: true,
        ..config()
    });
    let mut held = Client::connect(server.addr);
    assert_eq!(held.ask(b"GET / HTTP/1.1\r\n\r\n").status, 200);
    let mut extra = Client::connect(server.addr);
    let reply = extra.reply();
    assert_eq!(
        reply.head,
        "HTTP/1.1 503 Service Unavailable\r\ncontent-type: text/plain; charset=utf-8\r\ncontent-length: 21\r\nconnection: close"
    );
    assert_eq!(reply.text(), "too many connections\n");
    assert!(extra.closed_within(WAIT));
    assert_eq!(held.ask(b"GET / HTTP/1.1\r\n\r\n").status, 200);
}

#[test]
fn one_source_cannot_take_every_place() {
    let a = Source::V4([198, 51, 100, 9]);
    let b = Source::V4([192, 0, 2, 7]);
    let c = Source::V4([192, 0, 2, 8]);
    let place = |source: Source| Open {
        source,
        done: Arc::new(AtomicBool::new(false)),
    };
    let mut open: Vec<Open> = Vec::new();
    assert!(has_room(&open, a, 4, Some(2)));
    open.push(place(a));
    assert!(has_room(&open, a, 4, Some(2)));
    open.push(place(a));
    assert!(!has_room(&open, a, 4, Some(2)));
    assert!(has_room(&open, a, 4, None));
    assert!(has_room(&open, b, 4, Some(2)));
    open.push(place(b));
    // One of the first source's connections ends.
    open[0].done.store(true, Ordering::SeqCst);
    forget_closed(&mut open);
    assert_eq!(open.len(), 2);
    assert!(has_room(&open, a, 4, Some(2)));
    open.push(place(a));
    open.push(place(b));
    assert!(!has_room(&open, c, 4, Some(2)), "total");
    assert!(!has_room(&open, c, 4, None), "total");
    assert!(!has_room(&[], a, 0, None));
    assert!(!has_room(&[], a, 4, Some(0)));
}

#[test]
fn the_contracts_limits() {
    let local = Config::contract(false);
    assert_eq!(local.head_timeout, Duration::from_secs(10));
    assert_eq!(local.max_connections, 128);
    assert_eq!(local.max_per_source, None);
    assert_eq!(local.body_timeout, None);
    assert_eq!(local.write_timeout, None);
    assert_eq!(local.ping_every, Duration::from_secs(15));
    assert!(!local.refuse_with_503);
    assert_eq!(Config::contract(true).max_per_source, Some(32));
}

#[test]
fn a_stopped_server_takes_no_more_connections() {
    let server = start(config());
    let mut open = Client::connect(server.addr);
    assert_eq!(open.ask(b"GET / HTTP/1.1\r\n\r\n").status, 200);
    server.stopper.stop();
    let deadline = Instant::now() + WAIT;
    while !server.returned.load(Ordering::SeqCst) {
        assert!(Instant::now() < deadline, "serve did not return");
        std::thread::sleep(Duration::from_millis(10));
    }
    // A connection it had is still served.
    assert_eq!(open.ask(b"GET / HTTP/1.1\r\n\r\n").status, 200);
    // The listener is gone.
    match TcpStream::connect_timeout(&server.addr, Duration::from_secs(2)) {
        Err(_) => {}
        Ok(mut stream) => {
            // Some systems finish a handshake on a closing listener; nothing answers.
            stream.set_read_timeout(Some(WAIT)).unwrap();
            let _ = stream.write_all(b"GET / HTTP/1.1\r\n\r\n");
            let mut buf = [0u8; 16];
            assert!(!matches!(stream.read(&mut buf), Ok(n) if n > 0));
        }
    }
}
