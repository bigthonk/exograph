//! The server loop: one accepting thread, one thread per admitted connection, at most
//! `max_connections` of them. All parsing and serialising is in `parse` and `response`;
//! this module only moves bytes and keeps time.
//!
//! ```text
//! serve ── accept ── admitted? ── no ──> closed at once (or a 503, if configured)
//!                        │ yes
//!                  connection thread, per request:
//!                    read head (head_timeout, from the connection's start or the last answer)
//!                    handler.admit(head)  ── Reject(response) ──> written; body not read
//!                    read body (up to the admitted limit)
//!                    handler.handle(ticket, request) ──> written, or streamed as events
//! ```

use std::io::{ErrorKind, Read, Write};
use std::net::{Shutdown, SocketAddr, TcpListener, TcpStream};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use crate::parse::{Head, Limits, ParseError, Parser, Request, Version};
use crate::policy::{Source, source_of};
use crate::response::{
    Body, Delimit, Event, EventStream, HeadOptions, LAST_CHUNK, Next, PING, Response, encode_chunk,
    encode_event, encode_full, encode_head, http_date,
};

/// How the server holds its connections. `Config::contract()` gives contract 7.4's.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Config {
    pub limits: Limits,
    /// How long a client has to send a request's head, from the connection's start or
    /// the end of the previous answer. It also closes idle kept-alive connections.
    pub head_timeout: Duration,
    /// The longest wait for more of a body, or `None` for no limit.
    pub body_timeout: Option<Duration>,
    /// The longest a write may block, or `None` for no limit.
    pub write_timeout: Option<Duration>,
    /// The most connections served at once.
    pub max_connections: usize,
    /// The most connections from one source at once, or `None` not to count by source.
    pub max_per_source: Option<usize>,
    /// The most requests answered on one connection; the last answer says
    /// `connection: close`.
    pub max_requests: usize,
    /// How long an event stream may be quiet before a ping is sent.
    pub ping_every: Duration,
    /// Whether a connection beyond the limits is sent a `503` before it is closed.
    pub refuse_with_503: bool,
    /// Whether responses carry a `date` header.
    pub send_date: bool,
    /// How long a closing connection is read from, so that the last answer arrives.
    pub linger: Duration,
}

impl Config {
    /// Contract 7.4: ten seconds for a head, 128 connections, no deadline for a body or
    /// an answer, a connection beyond the cap closed as it comes in. `allow_remote`
    /// adds the cap of 32 connections from one source.
    pub fn contract(allow_remote: bool) -> Config {
        Config {
            limits: Limits::standard(),
            head_timeout: Duration::from_secs(10),
            body_timeout: None,
            write_timeout: None,
            max_connections: 128,
            max_per_source: if allow_remote { Some(32) } else { None },
            max_requests: 1000,
            ping_every: Duration::from_secs(15),
            refuse_with_503: false,
            send_date: true,
            linger: Duration::from_millis(500),
        }
    }
}

/// What the handler decides from a request's head, before its body is read.
pub enum Admission<T, S> {
    /// Read a body of at most `max_body` bytes, then call `handle` with `ticket`.
    Accept { ticket: T, max_body: usize },
    /// Answer now. The body is not read; unless all of it has come already, the
    /// connection is closed after the answer.
    Reject(Response<S>),
}

/// Something the transport noticed, for the handler's log.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Notice {
    /// `accept` failed; the loop waits 100 ms and goes on.
    AcceptFailed,
    /// The first connection refused since the last one admitted.
    Refusing(Source),
    /// No thread could be started for a connection; it was closed.
    SpawnFailed,
}

/// What answers requests. One value serves every connection, from many threads.
pub trait Handler: Send + Sync + 'static {
    /// What `admit` hands to `handle`: who the caller is, which route was chosen.
    type Ticket;
    type Stream: EventStream;

    /// Decides from the head alone: the credential, `Host` and `Origin`, the route, the
    /// method, `Accept` and `Content-Type`.
    fn admit(&self, head: &Head, peer: SocketAddr) -> Admission<Self::Ticket, Self::Stream>;

    /// Answers an admitted request.
    fn handle(
        &self,
        ticket: Self::Ticket,
        request: Request,
        peer: SocketAddr,
    ) -> Response<Self::Stream>;

    /// Answers an admitted request whose body is over its limit. The connection is
    /// closed after it.
    fn too_large(
        &self,
        _ticket: Self::Ticket,
        _head: &Head,
        _max_body: usize,
    ) -> Response<Self::Stream> {
        Response::text(413, "Payload Too Large\n")
    }

    fn notice(&self, _notice: Notice) {}
}

/// Asks a running [`serve`] to return.
#[derive(Clone, Debug)]
pub struct Stopper {
    stop: Arc<AtomicBool>,
    wake: SocketAddr,
}

impl Stopper {
    /// Stops the accept loop: no new connection is taken. Connections already open are
    /// served until they close.
    pub fn stop(&self) {
        self.stop.store(true, Ordering::SeqCst);
        // The loop is in `accept`: a connection wakes it.
        let _ = TcpStream::connect_timeout(&self.wake, Duration::from_secs(1));
    }
}

/// A bound listener, not yet serving.
#[derive(Debug)]
pub struct Server {
    listener: TcpListener,
    local: SocketAddr,
    stop: Arc<AtomicBool>,
}

impl Server {
    /// Binds `addr`. No TLS: a proxy in front does that.
    pub fn bind(addr: SocketAddr) -> std::io::Result<Server> {
        let listener = TcpListener::bind(addr)?;
        let local = listener.local_addr()?;
        Ok(Server {
            listener,
            local,
            stop: Arc::new(AtomicBool::new(false)),
        })
    }

    /// The address bound, with the port the system chose for port 0.
    pub fn local_addr(&self) -> SocketAddr {
        self.local
    }

    pub fn stopper(&self) -> Stopper {
        let mut wake = self.local;
        if wake.ip().is_unspecified() {
            match wake {
                SocketAddr::V4(_) => {
                    wake.set_ip(std::net::IpAddr::V4(std::net::Ipv4Addr::LOCALHOST))
                }
                SocketAddr::V6(_) => {
                    wake.set_ip(std::net::IpAddr::V6(std::net::Ipv6Addr::LOCALHOST))
                }
            }
        }
        Stopper {
            stop: self.stop.clone(),
            wake,
        }
    }

    /// Accepts and serves connections on this thread until a [`Stopper`] stops it.
    pub fn serve<H: Handler>(self, config: Config, handler: Arc<H>) {
        let mut open: Vec<Open> = Vec::new();
        let mut refusing = false;
        loop {
            let accepted = self.listener.accept();
            if self.stop.load(Ordering::SeqCst) {
                return;
            }
            let (stream, peer) = match accepted {
                Ok(accepted) => accepted,
                Err(_) => {
                    handler.notice(Notice::AcceptFailed);
                    std::thread::sleep(Duration::from_millis(100));
                    continue;
                }
            };
            let source = source_of(peer.ip());
            forget_closed(&mut open);
            if !has_room(&open, source, config.max_connections, config.max_per_source) {
                if !refusing {
                    handler.notice(Notice::Refusing(source));
                    refusing = true;
                }
                refuse(stream, &config);
                continue;
            }
            refusing = false;
            let done = Arc::new(AtomicBool::new(false));
            open.push(Open {
                source,
                done: done.clone(),
            });
            let handler_for_thread = handler.clone();
            let spawned = std::thread::Builder::new().spawn(move || {
                let place = Place { done };
                serve_connection(stream, peer, &config, &*handler_for_thread);
                drop(place);
            });
            if spawned.is_err() {
                // The closure was dropped, and the stream in it closed, without running:
                // nothing will mark the place as free, so it is taken back here.
                open.pop();
                handler.notice(Notice::SpawnFailed);
            }
        }
    }
}

/// One connection the accept loop admitted. Only the accept loop's thread holds the
/// list; a connection's thread says it is done through `done`.
pub(crate) struct Open {
    pub(crate) source: Source,
    pub(crate) done: Arc<AtomicBool>,
}

/// Held by a connection's thread; dropping it gives the place back.
struct Place {
    pub(crate) done: Arc<AtomicBool>,
}

impl Drop for Place {
    fn drop(&mut self) {
        self.done.store(true, Ordering::SeqCst);
    }
}

pub(crate) fn forget_closed(open: &mut Vec<Open>) {
    let mut kept: Vec<Open> = Vec::with_capacity(open.len());
    for entry in open.drain(..) {
        if !entry.done.load(Ordering::SeqCst) {
            kept.push(entry);
        }
    }
    *open = kept;
}

/// Whether one more connection from `source` is within the limits.
pub(crate) fn has_room(
    open: &[Open],
    source: Source,
    total: usize,
    per_source: Option<usize>,
) -> bool {
    if open.len() >= total {
        return false;
    }
    match per_source {
        None => true,
        Some(most) => {
            let mut from = 0usize;
            for entry in open {
                if entry.source == source {
                    from = from.saturating_add(1);
                }
            }
            from < most
        }
    }
}

/// Closes a connection there is no place for, before anything is read.
fn refuse(stream: TcpStream, config: &Config) {
    if config.refuse_with_503 {
        let options = HeadOptions {
            version: Version::Http11,
            keep_alive: false,
            date: None,
        };
        let headers = [(
            "content-type".to_string(),
            "text/plain; charset=utf-8".to_string(),
        )];
        if let Ok(bytes) = encode_full(503, &headers, b"too many connections\n", false, options) {
            // One write into an empty socket buffer; it must not hold up the accept loop.
            let _ = stream.set_write_timeout(Some(Duration::from_millis(50)));
            let mut writer = &stream;
            let _ = writer.write(&bytes);
            let _ = stream.shutdown(Shutdown::Write);
        }
    }
    drop(stream);
}

/// How a read ended.
enum ReadEnd {
    Bytes(usize),
    Closed,
    TimedOut,
}

fn read_some(stream: &TcpStream, buf: &mut [u8], timeout: Option<Duration>) -> ReadEnd {
    // A zero timeout is an error to set; nothing is left to wait for.
    if timeout == Some(Duration::ZERO) {
        return ReadEnd::TimedOut;
    }
    if stream.set_read_timeout(timeout).is_err() {
        return ReadEnd::Closed;
    }
    let mut reader = stream;
    loop {
        match reader.read(buf) {
            Ok(0) => return ReadEnd::Closed,
            Ok(n) => return ReadEnd::Bytes(n),
            Err(e) => match e.kind() {
                ErrorKind::Interrupted => {}
                ErrorKind::WouldBlock | ErrorKind::TimedOut => return ReadEnd::TimedOut,
                _ => return ReadEnd::Closed,
            },
        }
    }
}

/// Writes all of `bytes`; `false` when the client is gone or too slow.
fn write_all(stream: &TcpStream, bytes: &[u8]) -> bool {
    let mut writer = stream;
    writer.write_all(bytes).is_ok()
}

fn date_now(config: &Config) -> Option<String> {
    if !config.send_date {
        return None;
    }
    match SystemTime::now().duration_since(UNIX_EPOCH) {
        Ok(since) => Some(http_date(since.as_secs())),
        Err(_) => None,
    }
}

/// What reading a head came to.
enum HeadEnd {
    Head(Head),
    /// The client closed, went quiet or timed out: close without an answer.
    Gone,
    Refused(ParseError),
}

fn read_head(stream: &TcpStream, parser: &mut Parser, config: &Config) -> HeadEnd {
    let started = Instant::now();
    let mut buf = [0u8; 8192];
    loop {
        match parser.poll_head() {
            Ok(Some(head)) => return HeadEnd::Head(head),
            Ok(None) => {}
            Err(error) => return HeadEnd::Refused(error),
        }
        let left = config.head_timeout.saturating_sub(started.elapsed());
        match read_some(stream, &mut buf, Some(left)) {
            ReadEnd::Bytes(n) => parser.feed(buf.get(..n).unwrap_or(&[])),
            ReadEnd::Closed | ReadEnd::TimedOut => return HeadEnd::Gone,
        }
    }
}

/// What reading a body came to.
enum BodyEnd {
    Body(Vec<u8>),
    Gone,
    TimedOut,
    Refused(ParseError),
}

fn read_body(
    stream: &TcpStream,
    parser: &mut Parser,
    max_body: usize,
    continue_first: bool,
    config: &Config,
) -> BodyEnd {
    let mut buf = [0u8; 8192];
    let mut said_continue = !continue_first;
    loop {
        match parser.poll_body(max_body) {
            Ok(Some(body)) => return BodyEnd::Body(body),
            Ok(None) => {}
            Err(error) => return BodyEnd::Refused(error),
        }
        if !said_continue {
            said_continue = true;
            if !write_all(stream, b"HTTP/1.1 100 Continue\r\n\r\n") {
                return BodyEnd::Gone;
            }
        }
        match read_some(stream, &mut buf, config.body_timeout) {
            ReadEnd::Bytes(n) => parser.feed(buf.get(..n).unwrap_or(&[])),
            ReadEnd::Closed => return BodyEnd::Gone,
            ReadEnd::TimedOut => return BodyEnd::TimedOut,
        }
    }
}

/// Serves one connection until it closes.
fn serve_connection<H: Handler>(stream: TcpStream, peer: SocketAddr, config: &Config, handler: &H) {
    let _ = stream.set_nodelay(true);
    if stream.set_write_timeout(config.write_timeout).is_err() {
        return;
    }
    let mut parser = Parser::new(config.limits);
    let mut served = 0usize;
    loop {
        let head = match read_head(&stream, &mut parser, config) {
            HeadEnd::Head(head) => head,
            HeadEnd::Gone => return,
            HeadEnd::Refused(error) => {
                let response: Response = Response::new(error.status());
                let _ = write_response(&stream, response, Version::Http11, false, false, config);
                finish(&stream, config);
                return;
            }
        };
        served = served.saturating_add(1);
        let version = head.version;
        let head_only = head.method == "HEAD";
        let keep = head.keep_alive() && served < config.max_requests;
        let kept = match handler.admit(&head, peer) {
            Admission::Reject(response) => {
                // The connection can be used again only if the unread body is all here.
                let whole = matches!(parser.poll_body(usize::MAX), Ok(Some(_)));
                write_response(&stream, response, version, keep && whole, head_only, config)
            }
            Admission::Accept { ticket, max_body } => {
                match read_body(
                    &stream,
                    &mut parser,
                    max_body,
                    head.expects_continue(),
                    config,
                ) {
                    BodyEnd::Body(body) => {
                        let response = handler.handle(ticket, Request { head, body }, peer);
                        write_response(&stream, response, version, keep, head_only, config)
                    }
                    BodyEnd::Gone => return,
                    BodyEnd::TimedOut => {
                        let response: Response = Response::new(408);
                        write_response(&stream, response, version, false, head_only, config)
                    }
                    BodyEnd::Refused(ParseError::BodyTooLarge) => {
                        let response = handler.too_large(ticket, &head, max_body);
                        write_response(&stream, response, version, false, head_only, config)
                    }
                    BodyEnd::Refused(error) => {
                        let response: Response = Response::new(error.status());
                        write_response(&stream, response, version, false, head_only, config)
                    }
                }
            }
        };
        if !kept {
            finish(&stream, config);
            return;
        }
    }
}

/// Writes `response`. `true` when it was written whole and the connection stays open.
fn write_response<S: EventStream>(
    stream: &TcpStream,
    response: Response<S>,
    version: Version,
    keep: bool,
    head_only: bool,
    config: &Config,
) -> bool {
    let keep = keep && !response.asks_close();
    let date = date_now(config);
    let Response {
        status,
        headers,
        body,
    } = response;
    match body {
        Body::Full(bytes) => {
            let options = HeadOptions {
                version,
                keep_alive: keep,
                date: date.as_deref(),
            };
            match encode_full(status, &headers, &bytes, head_only, options) {
                Ok(out) => write_all(stream, &out) && keep,
                Err(_) => {
                    write_failure(stream, version, date.as_deref());
                    false
                }
            }
        }
        Body::Events(events) => {
            // HTTP/1.0 has no chunks: the stream ends with the connection.
            let chunked = version == Version::Http11;
            let keep = keep && chunked;
            let delimit = if chunked {
                Delimit::Chunked
            } else {
                Delimit::UntilClose
            };
            let options = HeadOptions {
                version,
                keep_alive: keep,
                date: date.as_deref(),
            };
            match encode_head(status, &headers, delimit, options) {
                Ok(out) => {
                    if !write_all(stream, &out) {
                        return false;
                    }
                    if head_only {
                        return keep;
                    }
                    write_events(stream, events, chunked, config) && keep
                }
                Err(_) => {
                    write_failure(stream, version, date.as_deref());
                    false
                }
            }
        }
    }
}

/// The answer in place of a response that could not be written: an empty `500`.
fn write_failure(stream: &TcpStream, version: Version, date: Option<&str>) {
    let options = HeadOptions {
        version,
        keep_alive: false,
        date,
    };
    if let Ok(out) = encode_full(500, &[], &[], false, options) {
        let _ = write_all(stream, &out);
    }
}

/// Writes a stream's events as they come, and a ping when it has been quiet for
/// `ping_every`. `true` when the stream ended and all of it was written.
fn write_events<S: EventStream>(
    stream: &TcpStream,
    mut events: S,
    chunked: bool,
    config: &Config,
) -> bool {
    let mut last = Instant::now();
    let mut out: Vec<u8> = Vec::new();
    loop {
        let wait = config.ping_every.saturating_sub(last.elapsed());
        out.clear();
        match events.next(wait) {
            Next::Event(event) => frame(&event, chunked, &mut out),
            Next::Idle => {
                if last.elapsed() < config.ping_every {
                    continue;
                }
                if chunked {
                    encode_chunk(PING, &mut out)
                } else {
                    out.extend_from_slice(PING)
                }
            }
            Next::End => {
                return if chunked {
                    write_all(stream, LAST_CHUNK)
                } else {
                    true
                };
            }
        }
        if !write_all(stream, &out) {
            return false;
        }
        last = Instant::now();
    }
}

fn frame(event: &Event, chunked: bool, out: &mut Vec<u8>) {
    if chunked {
        let mut bytes = Vec::new();
        encode_event(event, &mut bytes);
        encode_chunk(&bytes, out);
    } else {
        encode_event(event, out);
    }
}

/// Closes a connection so that its last answer arrives: no more is written, and what
/// the client still sends is read and dropped for at most `linger`, or 64 KiB.
fn finish(stream: &TcpStream, config: &Config) {
    let _ = stream.shutdown(Shutdown::Write);
    let started = Instant::now();
    let mut buf = [0u8; 4096];
    let mut dropped = 0usize;
    while dropped < 65536 {
        let left = config.linger.saturating_sub(started.elapsed());
        match read_some(stream, &mut buf, Some(left)) {
            ReadEnd::Bytes(n) => dropped = dropped.saturating_add(n),
            ReadEnd::Closed | ReadEnd::TimedOut => return,
        }
    }
}
