//! exo_smart: git's smart HTTP protocol, version 2, as a client (gitprotocol-http,
//! gitprotocol-v2), for the in-process git transport (issue #7).
//!
//! `Remote::open` reads a repository's capability advertisement (following up to five
//! redirects, never from https to http), `ls_refs` lists its refs, and `fetch` streams a
//! pack of the objects some refs reach into a writer. Connections go through a
//! `Connector`: `NetConnector` opens TCP with timeouts and TLS with `exo_tls` against a
//! trust store; tests replay recorded exchanges.
//!
//! The URL's user and password, if any, are sent as HTTP Basic credentials and never
//! appear in messages.

#![allow(clippy::collapsible_if)]

mod http;
mod pktline;
mod protocol;
mod url;

pub use http::USER_AGENT;
pub use protocol::{Capabilities, MAX_REFS, MAX_REFS_BYTES, RemoteRef, is_oid};
pub use url::{Url, parse_url, redact};

use exo_tls::exo_trust::TrustStore;
use exo_tls::{Config, TlsError, TlsStream};
use http::{Response, read_response, write_request};
use std::io::{Read, Write};
use std::net::TcpStream;
use std::time::{Duration, SystemTime};

/// Most redirects followed from the first request.
pub const MAX_REDIRECTS: usize = 5;
const ADVERTISEMENT: &str = "/info/refs?service=git-upload-pack";

/// Why talking to a remote failed.
#[derive(Debug)]
pub enum FetchError {
    /// The URL could not be read.
    Url(String),
    /// Something this build does not do (another scheme, protocol v0, SHA-256).
    Unsupported(String),
    Io(std::io::Error),
    Tls(TlsError),
    /// The server answered with an HTTP status that is not success.
    Http {
        status: u16,
        message: String,
    },
    /// The server broke the protocol.
    Protocol(String),
    /// The server reported an error (`ERR`, or band 3).
    Remote(String),
    /// A limit was reached.
    TooLarge(String),
}

impl std::fmt::Display for FetchError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            FetchError::Url(why) => write!(f, "bad repository URL: {why}"),
            FetchError::Unsupported(why) => write!(f, "{why}"),
            FetchError::Io(e) => write!(f, "{e}"),
            FetchError::Tls(e) => write!(f, "{e}"),
            FetchError::Http { status, message } => write!(f, "HTTP {status}: {message}"),
            FetchError::Protocol(why) => write!(f, "git protocol error: {why}"),
            FetchError::Remote(why) => write!(f, "the remote says: {why}"),
            FetchError::TooLarge(why) => write!(f, "{why}"),
        }
    }
}

impl std::error::Error for FetchError {}

/// Opens a connection for one request.
pub trait Connector {
    type Stream: Read + Write;
    fn connect(&mut self, url: &Url) -> Result<Self::Stream, FetchError>;
}

/// A connection over the network: TCP, with TLS for https. Reads and writes, the TLS
/// handshake's included, fail with `TimedOut` once the connection is older than its
/// limit.
pub struct NetStream {
    inner: NetInner,
}

enum NetInner {
    Plain(Timed),
    Tls(Box<TlsStream<Timed>>),
}

/// A clock started before a connection is opened, and the time the connection may take.
#[derive(Clone, Copy)]
struct Deadline {
    opened: SystemTime,
    limit: Duration,
}

impl Deadline {
    /// The time left, or `TimedOut`.
    fn left(&self) -> std::io::Result<Duration> {
        // A clock that goes back counts as no time passed.
        let age = SystemTime::now()
            .duration_since(self.opened)
            .unwrap_or(Duration::ZERO);
        if let Some(left) = self.limit.checked_sub(age) {
            if !left.is_zero() {
                return Ok(left);
            }
        }
        Err(std::io::Error::new(
            std::io::ErrorKind::TimedOut,
            "the transfer took longer than its limit",
        ))
    }
}

/// TCP that checks its deadline before each read and write, and once less time is left
/// than the socket's timeout, shortens the timeout to what is left, so that no read or
/// write waits past the deadline.
struct Timed {
    tcp: TcpStream,
    deadline: Deadline,
    /// The socket's read and write timeout now.
    timeout: Duration,
}

impl Timed {
    fn arm(&mut self) -> std::io::Result<()> {
        let left = self.deadline.left()?;
        if left < self.timeout {
            self.tcp.set_read_timeout(Some(left))?;
            self.tcp.set_write_timeout(Some(left))?;
            self.timeout = left;
        }
        Ok(())
    }
}

impl Read for Timed {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        self.arm()?;
        self.tcp.read(buf)
    }
}

impl Write for Timed {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.arm()?;
        self.tcp.write(buf)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.arm()?;
        self.tcp.flush()
    }
}

impl Read for NetStream {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        match &mut self.inner {
            NetInner::Plain(s) => s.read(buf),
            NetInner::Tls(s) => s.read(buf),
        }
    }
}

impl Write for NetStream {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        match &mut self.inner {
            NetInner::Plain(s) => s.write(buf),
            NetInner::Tls(s) => s.write(buf),
        }
    }
    fn flush(&mut self) -> std::io::Result<()> {
        match &mut self.inner {
            NetInner::Plain(s) => s.flush(),
            NetInner::Tls(s) => s.flush(),
        }
    }
}

/// Connects over the network, checking TLS servers against `store`.
pub struct NetConnector {
    pub store: TrustStore,
    /// For connecting, and for each read or write after.
    pub timeout: Duration,
    /// For the whole of one connection, from its start (a server that sends a byte now
    /// and then cannot hold the client for ever): connecting, the TLS handshake and the
    /// exchange. Looking the host up is left to the system resolver and its own
    /// timeouts, since std has no lookup with a time limit.
    pub limit: Duration,
}

impl Connector for NetConnector {
    type Stream = NetStream;

    fn connect(&mut self, url: &Url) -> Result<NetStream, FetchError> {
        use std::net::ToSocketAddrs;
        let deadline = Deadline {
            opened: SystemTime::now(),
            limit: self.limit,
        };
        let addresses = match (url.host.as_str(), url.port).to_socket_addrs() {
            Ok(a) => a,
            Err(e) => return Err(FetchError::Io(e)),
        };
        let mut last: Option<std::io::Error> = None;
        let mut tcp = None;
        for address in addresses {
            let left = match deadline.left() {
                Ok(left) => left,
                Err(e) => return Err(FetchError::Io(e)),
            };
            match TcpStream::connect_timeout(&address, self.timeout.min(left)) {
                Ok(s) => {
                    tcp = Some(s);
                    break;
                }
                Err(e) => last = Some(e),
            }
        }
        let tcp = match tcp {
            Some(t) => t,
            None => {
                return Err(FetchError::Io(last.unwrap_or_else(|| {
                    std::io::Error::new(std::io::ErrorKind::NotFound, "the host has no address")
                })));
            }
        };
        let timeouts = tcp
            .set_read_timeout(Some(self.timeout))
            .and_then(|_| tcp.set_write_timeout(Some(self.timeout)));
        if let Err(e) = timeouts {
            return Err(FetchError::Io(e));
        }
        let tcp = Timed {
            tcp,
            deadline,
            timeout: self.timeout,
        };
        if !url.secure {
            return Ok(NetStream {
                inner: NetInner::Plain(tcp),
            });
        }
        let config = Config {
            store: &self.store,
            alpn: &["http/1.1"],
        };
        match TlsStream::connect(tcp, &url.host, &config) {
            Ok(t) => Ok(NetStream {
                inner: NetInner::Tls(Box::new(t)),
            }),
            Err(e) => Err(FetchError::Tls(e)),
        }
    }
}

/// A remote repository whose advertisement has been read.
pub struct Remote<C: Connector> {
    connector: C,
    url: Url,
    caps: Capabilities,
}

/// The error for a response that is not a success.
fn status_error(url: &Url, status: u16) -> FetchError {
    let message = match status {
        401 => {
            if url.user.is_some() {
                "the server refused the URL's credentials".to_string()
            } else {
                "the server asks for credentials (or there is no such repository); for a private one, put a user and token in the repository URL"
                    .to_string()
            }
        }
        403 => "access denied".to_string(),
        404 => format!("no repository at {}", url.display()),
        _ => format!("from {}", url.display()),
    };
    FetchError::Http { status, message }
}

/// The advertisement's path and query after a repository's path.
const ADVERTISEMENT_TAIL: &str = "/info/refs?service=git-upload-pack";

/// `path` with its `.` and `..` segments resolved (RFC 3986, section 5.2.4). `path`
/// starts with `/`; `..` above the root stays at the root.
fn remove_dot_segments(path: &str) -> String {
    let mut kept: Vec<&str> = Vec::new();
    let mut last_was_dot = false;
    for segment in path.split('/').skip(1) {
        last_was_dot = segment == "." || segment == "..";
        if segment == ".." {
            kept.pop();
        } else if segment != "." {
            kept.push(segment);
        }
    }
    let mut out = String::new();
    for segment in &kept {
        out.push('/');
        out.push_str(segment);
    }
    if last_was_dot || out.is_empty() {
        out.push('/');
    }
    out
}

/// A Location header resolved against the advertisement URL of `from` (RFC 3986,
/// section 5.2, as curl does for git): an absolute URL as it is, `//host/...` with
/// `from`'s scheme, `/path` on `from`'s server, and any other path relative to the
/// directory of `<repo>/info/refs`.
fn resolve_location(from: &Url, location: &str) -> String {
    let scheme = if from.secure { "https:" } else { "http:" };
    let scheme_end = location.find("://");
    let first_slash = location.find('/');
    let absolute = match (scheme_end, first_slash) {
        (Some(c), Some(s)) => c < s,
        (Some(_), None) => true,
        _ => false,
    };
    if absolute {
        return location.to_string();
    }
    if location.starts_with("//") {
        return format!("{scheme}{location}");
    }
    let (path, query) = match location.find('?') {
        Some(q) => (&location[..q], &location[q..]),
        None => (location, ""),
    };
    let joined = if path.starts_with('/') {
        path.to_string()
    } else {
        format!("{}/info/{path}", from.path)
    };
    format!(
        "{scheme}//{}{}{query}",
        from.host_header(),
        remove_dot_segments(&joined)
    )
}

/// Where a redirect from the advertisement of `from` points: the new repository URL.
/// The target must end with `/info/refs?service=git-upload-pack`, as git requires, and
/// must not go from https to http. Credentials stay with the same host: on the same
/// port, or from http on port 80 to https on port 443 (they were already sent in the
/// clear); never to another host, not even ones written in the Location.
fn redirect_target(from: &Url, location: &str) -> Result<Url, FetchError> {
    let resolved = resolve_location(from, location);
    let base = match resolved.strip_suffix(ADVERTISEMENT_TAIL) {
        Some(b) => b,
        None => {
            return Err(FetchError::Protocol(
                "a redirect away from the repository".into(),
            ));
        }
    };
    let mut to = parse_url(base)?;
    if from.secure && !to.secure {
        return Err(FetchError::Protocol("a redirect from https to http".into()));
    }
    let upgrade = !from.secure && to.secure && from.port == 80 && to.port == 443;
    if to.host != from.host {
        to.user = None;
        to.password = None;
    } else if to.user.is_none() && (to.port == from.port || upgrade) {
        to.user = from.user.clone();
        to.password = from.password.clone();
    }
    Ok(to)
}

/// Whether a Content-Type header names `media_type`, whatever its parameters and case.
fn is_media_type(value: Option<&str>, media_type: &str) -> bool {
    let value = match value {
        Some(v) => v,
        None => return false,
    };
    let bare = match value.find(';') {
        Some(i) => &value[..i],
        None => value,
    };
    bare.trim().eq_ignore_ascii_case(media_type)
}

impl<C: Connector> Remote<C> {
    /// Reads the advertisement of the repository at `url` (`GET .../info/refs`).
    pub fn open(mut connector: C, url: &str) -> Result<Remote<C>, FetchError> {
        let mut url = parse_url(url)?;
        let mut redirects = 0;
        loop {
            let response = get(
                &mut connector,
                &url,
                &format!("{}{ADVERTISEMENT}", url.path),
            )?;
            match response.status {
                200 => {
                    let kind = response.header("content-type");
                    if !is_media_type(kind, "application/x-git-upload-pack-advertisement") {
                        return Err(FetchError::Unsupported(format!(
                            "{} does not speak git's smart HTTP protocol",
                            url.display()
                        )));
                    }
                    let caps = protocol::capabilities(response.body)?;
                    return Ok(Remote {
                        connector,
                        url,
                        caps,
                    });
                }
                301 | 302 | 303 | 307 | 308 => {
                    redirects += 1;
                    if redirects > MAX_REDIRECTS {
                        return Err(FetchError::Protocol("too many redirects".into()));
                    }
                    let location = match response.header("location") {
                        Some(l) => l.to_string(),
                        None => {
                            return Err(FetchError::Protocol(
                                "a redirect without a Location".into(),
                            ));
                        }
                    };
                    url = redirect_target(&url, &location)?;
                }
                status => return Err(status_error(&url, status)),
            }
        }
    }

    /// The repository URL, after redirects.
    pub fn url(&self) -> &Url {
        &self.url
    }

    /// What the server advertised.
    pub fn capabilities(&self) -> &Capabilities {
        &self.caps
    }

    /// Sends a command and checks the response's status and type.
    fn post(&mut self, body: &[u8]) -> Result<Response<C::Stream>, FetchError> {
        let mut stream = self.connector.connect(&self.url)?;
        write_request(
            &mut stream,
            &self.url,
            "POST",
            &format!("{}/git-upload-pack", self.url.path),
            "application/x-git-upload-pack-result",
            Some(("application/x-git-upload-pack-request", body)),
        )?;
        let response = read_response(stream)?;
        if response.status != 200 {
            return Err(status_error(&self.url, response.status));
        }
        if !is_media_type(
            response.header("content-type"),
            "application/x-git-upload-pack-result",
        ) {
            return Err(FetchError::Protocol(
                "a command response of another type".into(),
            ));
        }
        Ok(response)
    }

    /// The refs under `prefixes` (`refs/heads/`, ...) and `HEAD`, with `HEAD`'s target and
    /// tags' peeled objects. A prefix must fit one pkt-line and hold no space or control
    /// character.
    pub fn ls_refs(&mut self, prefixes: &[&str]) -> Result<Vec<RemoteRef>, FetchError> {
        for p in prefixes {
            if !protocol::is_prefix(p) {
                return Err(FetchError::Unsupported(format!(
                    "a ref prefix that cannot be sent ({} bytes, or a space or control character)",
                    p.len()
                )));
            }
        }
        let request = protocol::ls_refs_request(prefixes, &self.caps);
        let response = self.post(&request)?;
        protocol::ls_refs_response(response.body)
    }

    /// Fetches a pack of the objects `wants` reach and `haves` do not into `sink`, at most
    /// `limit` bytes, and returns its length. Nothing is asked for when `wants` is empty.
    pub fn fetch<W: Write>(
        &mut self,
        wants: &[String],
        haves: &[String],
        sink: &mut W,
        limit: u64,
    ) -> Result<u64, FetchError> {
        if wants.is_empty() {
            return Ok(0);
        }
        for list in [wants, haves] {
            for id in list {
                if !is_oid(id) {
                    return Err(FetchError::Protocol(format!("{id} is not an object id")));
                }
            }
        }
        let request = protocol::fetch_request(wants, haves, &self.caps);
        let response = self.post(&request)?;
        protocol::fetch_response(response.body, sink, limit)
    }
}

/// One GET.
fn get<C: Connector>(
    connector: &mut C,
    url: &Url,
    target: &str,
) -> Result<Response<C::Stream>, FetchError> {
    let mut stream = connector.connect(url)?;
    write_request(&mut stream, url, "GET", target, "*/*", None)?;
    read_response(stream)
}

#[cfg(test)]
mod tests;
