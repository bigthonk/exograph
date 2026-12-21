//! The hosted server: the eight tools over streamable HTTP, behind bearer credentials
//! (contract 7.4).
//!
//! ```text
//! serve --http <addr>
//! ├── every request     Authorization: Bearer <token>, else 401
//! │                     the credential, its parents and its chain are checked against
//! │                     credentials/ and exograph.toml as they are now; then a
//! │                     Host that is not a name served, or any Origin, is 403
//! ├── /mcp              rmcp's streamable HTTP transport; one session per initialize,
//! │                     bound to the credential that opened it
//! ├── POST /credential/exchange
//! │                     {"agent": "<name>"} -> a token for the chain with that agent added
//! └── the indexer thread, as over stdio
//! ```
//!
//! The caller of a request comes from its credential and from nothing else: no header,
//! argument or MCP field is read for it. Missing, unknown, expired and revoked tokens,
//! and a credential whose chain no longer reaches anything, all get the same 401.
//!
//! Each MCP session has its own write-log session and read-set, as one stdio process
//! has. A session's calls run one at a time, as over stdio, the others queued without a
//! thread ([`MAX_WAITING_CALLS`](super::server::MAX_WAITING_CALLS) at most); calls of different sessions run side by side,
//! except writes, which run one at a time across all sessions and never while a hosted
//! commit runs ([`Pending::writing`]). A queued call whose connection closes keeps its
//! place: rmcp keeps the request, and the client may resume its stream with
//! `Last-Event-ID` (MCP 2025-06-18 reads a dropped connection as no cancel); only
//! `notifications/cancelled` takes it out of the queue.
//!
//! An issued credential and every credential exchanged from it, its line, may have
//! [`MAX_SESSIONS_PER_LINE`] sessions open together, and the server [`MAX_SESSIONS`];
//! fewer when the process has few file descriptors ([`SessionCaps`]). With `--ui` the
//! web UI's write sessions count among them ([`super::api::session`]). One more is
//! `429` or `503`. A line shares one count of exchanges
//! ([`MAX_EXCHANGES_PER_WINDOW`]) and may have [`MAX_LIVE_EXCHANGED`] live exchanged
//! credentials. The token check, the config, the exchange and the tool calls read and
//! write files on blocking threads; token checks take one of [`MAX_TOKEN_CHECKS`]
//! places first. rmcp's session factory runs on the runtime thread, for a session
//! opened and for each request of protocol `2026-07-28`, but [`Ctx::open_as`] without
//! the lease opens no file: a session's catalog connection is opened by its first call,
//! on that call's thread.
//!
//! A credential id that has had [`MAX_FAILED_ATTEMPTS`] refused tokens from one source
//! (the peer's address; for IPv6 its /64) within [`FAILED_ATTEMPT_WINDOW`] has every
//! wrong token from that source answered `429` until the window ends, whether or not a
//! credential of that id exists. So has a source with [`MAX_FAILED_PER_SOURCE`] refused
//! tokens in a window, over any ids. A token is checked even then, and the right one
//! gets in: knowing someone's credential id, or sharing a TLS proxy's address with
//! them, does not let anyone lock them out, and a 256-bit secret is not guessed in any
//! number of tries. Every `401` and `429` of a bad token takes at least
//! [`REFUSAL_FLOOR`], so how long a refusal takes does not say which check failed.
//! Writes are committed to their vault's git on a timer
//! ([`super::commits`]).

use std::collections::{HashMap, HashSet};
use std::convert::Infallible;
use std::future::Future;
use std::net::{IpAddr, SocketAddr, ToSocketAddrs};
use std::path::PathBuf;
use std::pin::Pin;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use http::{Method, Request, Response, StatusCode, header};
use http_body_util::{BodyExt, Full, Limited, combinators::BoxBody};
use hyper::body::{Bytes, Incoming};
use hyper::server::conn::http1;
use hyper::service::service_fn;
use hyper_util::rt::{TokioIo, TokioTimer};
use rmcp::service::{RequestContext, RoleServer};
use rmcp::transport::streamable_http_server::SessionManager as _;
use rmcp::transport::streamable_http_server::session::local::LocalSessionManager;
use rmcp::transport::{StreamableHttpServerConfig, StreamableHttpService};
use serde_json::{Value, json};

use super::api::{self, Api, ApiCaller};
use super::commits::{self, Pending};
use super::server::{
    CALLS_GRACE, CallSlots, Handler, SessionCalls, Shared, Stop, close_running, lock, log,
    mcp_tools, run_tool_prepared, start_background,
};
use super::{Ctx, without_root_paths};
use crate::access::credential::{self, Credential};
use crate::access::{Caller, reach};
use crate::error::{Error, Result};
use crate::store::{Config, Root};
use crate::util::now_unix;

/// Where the MCP endpoint is served.
pub const MCP_PATH: &str = "/mcp";
/// Where a credential is exchanged for a longer chain.
pub const EXCHANGE_PATH: &str = "/credential/exchange";
/// The largest exchange request body read.
const EXCHANGE_BODY_LIMIT: usize = 16 * 1024;
const SESSION_HEADER: &str = "mcp-session-id";
/// Refused tokens a credential id may be presented with in one window before it is
/// answered `429`.
pub const MAX_FAILED_ATTEMPTS: u32 = 10;
/// The window failed attempts are counted in, from the first; once an id has had
/// [`MAX_FAILED_ATTEMPTS`], it is refused until the window ends.
pub const FAILED_ATTEMPT_WINDOW: Duration = Duration::from_secs(60);
/// The least time a `401` takes, whatever check failed.
pub const REFUSAL_FLOOR: Duration = Duration::from_millis(100);
/// Exchanges one issued credential and the credentials exchanged from it, together, may
/// make in one [`FAILED_ATTEMPT_WINDOW`]; more are answered `429`.
pub const MAX_EXCHANGES_PER_WINDOW: u32 = 10;
/// The most live exchanged credentials one issued credential's line may have; one more
/// exchange is answered `429` until one of them expires. At the most exchanges a window
/// allows, a line reaches it in about six minutes; an hour's worth would be 600.
pub const MAX_LIVE_EXCHANGED: usize = 64;
/// How often the files of exchanged credentials that expired an hour or more ago are
/// removed, on a blocking thread, apart from once at start.
pub const PRUNE_EVERY: Duration = Duration::from_secs(600);
/// The most MCP sessions one line of credentials (an issued credential and those
/// exchanged from it, and from those) may have open at once; one more is answered
/// `429`. A session ends on `DELETE` or after five minutes without a request.
pub const MAX_SESSIONS_PER_LINE: usize = 32;
/// The most MCP sessions the server keeps open at once, over every credential; one more
/// is answered `503`. A session that has run a tool holds
/// [`DESCRIPTORS_PER_SESSION`] file descriptors for its catalog connection.
pub const MAX_SESSIONS: usize = 128;
/// The file descriptors a session that has run a tool holds: its catalog connection's
/// database and write-ahead log.
pub const DESCRIPTORS_PER_SESSION: usize = 2;
/// Refused tokens one source may present in one window, over any ids, before every
/// request it makes with a token is answered `429`.
pub const MAX_FAILED_PER_SOURCE: u32 = 100;
/// The most credential ids (or sources) whose failed attempts are counted at once.
const MAX_COUNTED_IDS: usize = 4096;
/// Token checks (reading a credential's files and the config) that may hold a blocking
/// thread at once. A request beyond them waits for a place without a thread.
pub const MAX_TOKEN_CHECKS: usize = 16;

/// Where a request comes from, as the limiter counts it: the peer's address, an
/// IPv4-mapped IPv6 address as IPv4, and any other IPv6 address as its /64, which one
/// host usually holds whole.
fn source_of(peer: IpAddr) -> String {
    match peer {
        IpAddr::V4(v4) => v4.to_string(),
        IpAddr::V6(v6) => match v6.to_ipv4_mapped() {
            Some(v4) => v4.to_string(),
            None => {
                let s = v6.segments();
                format!("{:x}:{:x}:{:x}:{:x}::/64", s[0], s[1], s[2], s[3])
            }
        },
    }
}

pub(super) type Body = BoxBody<Bytes, Infallible>;

/// Who a request is from, as the HTTP layer established it. It travels in the request's
/// extensions, which no client can write, to the tool call.
#[derive(Clone, Debug)]
pub(crate) struct RequestAccess {
    caller: Caller,
    /// `exograph.toml` as it was read for this request.
    config: Arc<Config>,
    /// The vaults written since their last commit (contract 7.7).
    pending: Arc<Pending>,
    /// A call of the web UI's own API (`/api/<tool>`), which its live activity marks
    /// `via: "ui"`. Set only by the API, never from anything a client sends.
    ui: bool,
}

impl RequestAccess {
    /// The access of one request: its `caller`, the config read for it, and the
    /// server's pending commits. The web UI's API (`super::api`) builds one per request
    /// as the MCP route does.
    pub(super) fn new(caller: Caller, config: Arc<Config>, pending: Arc<Pending>) -> RequestAccess {
        RequestAccess {
            caller,
            config,
            pending,
            ui: false,
        }
    }

    /// The same access, for a call of the web UI's own API.
    pub(super) fn for_ui(mut self) -> RequestAccess {
        self.ui = true;
        self
    }

    /// True for a call of the web UI's own API.
    pub(crate) fn is_ui(&self) -> bool {
        self.ui
    }

    /// The caller of the request.
    pub(super) fn caller(&self) -> &Caller {
        &self.caller
    }

    /// The config as it was read for the request.
    pub(super) fn config(&self) -> &Config {
        &self.config
    }

    /// What the HTTP layer attached to the request a tool call came in. `None` over
    /// stdio.
    pub(crate) fn of(context: &RequestContext<RoleServer>) -> Option<RequestAccess> {
        context
            .extensions
            .get::<http::request::Parts>()
            .and_then(|parts| parts.extensions.get::<RequestAccess>())
            .cloned()
    }
}

/// Runs one tool call of an HTTP session. The call's session, `shared`, follows the
/// indexer lease of the process's own session, `base`, which is locked only to read it,
/// and takes its caller, and the people and agents of the config, from the request.
/// Without `access` the call has no caller, so it reads and cannot write.
///
/// Only the call's own session is locked for the call, so a slow call holds up only
/// its session. A write (`note_append`) also holds [`Pending::writing`]: writes from all
/// sessions run one at a time, and never while a vault is being committed. `client`,
/// what the request says the client is, goes into the session before the tool runs.
pub(crate) fn run_call(
    base: &Shared,
    shared: &Shared,
    access: Option<RequestAccess>,
    client: Option<&rmcp::model::Implementation>,
    name: &str,
    arguments: &Value,
) -> Result<Value> {
    let lease = lock(base).shared_lease();
    let pending = access.as_ref().map(|a| a.pending.clone());
    // A write may also add read lines to the logs of the vaults of the notes the
    // session was served (contract 5.2), so those are marked with it.
    let mut read_vaults: Vec<crate::access::VaultId> = Vec::new();
    let _writing = match &pending {
        Some(pending) if name == "note_append" => Some(pending.writing()),
        _ => None,
    };
    let outcome = run_tool_prepared(shared, name, arguments, |ctx: &mut Ctx| {
        if let Some(client) = client {
            ctx.set_client(client);
        }
        if name == "note_append" {
            read_vaults = ctx
                .read_set
                .notes
                .iter()
                .filter_map(|n| crate::access::VaultId::parse(&n.vault).ok())
                .collect();
        }
        match lease {
            Some(lease) => ctx.adopt_lease(lease),
            None => ctx.give_up_lease(),
        }
        ctx.commits = access.as_ref().map(|a| a.pending.clone());
        match access {
            Some(access) => {
                ctx.root.config.people = access.config.people.clone();
                ctx.root.config.agents = access.config.agents.clone();
                ctx.caller = Some(access.caller);
            }
            None => ctx.caller = None,
        }
    });
    if let (Some(pending), Ok(answer)) = (&pending, &outcome) {
        pending.mark_written(name, answer);
        for vault in read_vaults {
            pending.mark(vault);
        }
    }
    outcome
}

/// Runs `job` on an HTTP session with the same preparation as [`run_call`]: the
/// caller and config of the request, and the indexer lease. The UI's curation routes
/// use this so a triage write is the session's `note_append`, with the read-set the
/// session already holds. The write lock ([`Pending::writing`]) is not taken here: the
/// job's checks read every vault the caller reads, so the curation write takes it
/// around its `note_append` only (`ctx.commits`).
pub(crate) fn run_prepared(
    base: &Shared,
    shared: &Shared,
    access: Option<RequestAccess>,
    client: Option<&rmcp::model::Implementation>,
    write: bool,
    job: impl FnOnce(&mut Ctx) -> Result<Value>,
) -> Result<Value> {
    let lease = lock(base).shared_lease();
    let pending = access.as_ref().map(|a| a.pending.clone());
    let mut read_vaults: Vec<crate::access::VaultId> = Vec::new();
    let outcome = super::server::run_prepared_job(shared, "curation", |ctx: &mut Ctx| {
        if let Some(client) = client {
            ctx.set_client(client);
        }
        if write {
            read_vaults = ctx
                .read_set
                .notes
                .iter()
                .filter_map(|n| crate::access::VaultId::parse(&n.vault).ok())
                .collect();
        }
        match lease {
            Some(lease) => ctx.adopt_lease(lease),
            None => ctx.give_up_lease(),
        }
        ctx.commits = access.as_ref().map(|a| a.pending.clone());
        match access {
            Some(access) => {
                ctx.root.config.people = access.config.people.clone();
                ctx.root.config.agents = access.config.agents.clone();
                ctx.caller = Some(access.caller);
            }
            None => ctx.caller = None,
        }
        job(ctx)
    });
    if let (Some(pending), Ok(answer)) = (&pending, &outcome)
        && write
    {
        pending.mark_written("note_append", answer);
        for vault in read_vaults {
            pending.mark(vault);
        }
    }
    outcome
}

/// The addresses `addr` names. `refused` when one is not a loopback address and
/// `allow_remote` is false.
pub fn bind_addresses(addr: &str, allow_remote: bool) -> Result<Vec<SocketAddr>> {
    let addrs: Vec<SocketAddr> = addr
        .to_socket_addrs()
        .map_err(|e| Error::invalid("http", format!("{addr:?} is not an address: {e}")))?
        .collect();
    if addrs.is_empty() {
        return Err(Error::invalid("http", format!("{addr:?} names no address")));
    }
    if !allow_remote && let Some(remote) = addrs.iter().find(|a| !a.ip().is_loopback()) {
        return Err(Error::refused(format!(
            "{remote} is not a loopback address; pass --allow-remote to serve on it, \
             and terminate TLS in front of the server"
        )));
    }
    Ok(addrs)
}

/// The loopback names every hosted server answers to, whatever its flags.
const LOOPBACK_NAMES: [&str; 3] = ["localhost", "127.0.0.1", "::1"];

/// A name the `Host` of a request may give (contract 7.4): a host name or IP address,
/// lower-case, an IPv6 address without its brackets, and the one port it must come
/// with, or `None` for any port or none.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AllowedHost {
    host: String,
    port: Option<u16>,
}

impl AllowedHost {
    /// The value of one `--allowed-host`: `name` (any port) or `name:port` (that port
    /// only), where the name is a host name, an IPv4 address or a bracketed IPv6
    /// address. `invalid_argument` for anything else, such as a path, a scheme, user
    /// information or a wildcard.
    pub fn parse(value: &str) -> Result<AllowedHost> {
        split_authority(value.trim()).ok_or_else(|| {
            Error::invalid(
                "allowed-host",
                format!("{value:?} is not a host name, IP address or host:port"),
            )
        })
    }

    /// `ip`, on any port.
    fn ip(ip: IpAddr) -> AllowedHost {
        AllowedHost {
            host: ip.to_string(),
            port: None,
        }
    }

    /// The form rmcp's own `Host` check takes.
    fn for_rmcp(&self) -> String {
        let host = if self.host.contains(':') {
            format!("[{}]", self.host)
        } else {
            self.host.clone()
        };
        match self.port {
            Some(port) => format!("{host}:{port}"),
            None => host,
        }
    }
}

/// `authority` (`name`, `name:port`, `[ipv6]` or `[ipv6]:port`) as an [`AllowedHost`]:
/// the name lower-cased, an IPv6 address without its brackets. `None` for anything
/// else: an empty name or port, a port that is not a number up to 65535, user
/// information, a path, or any character a host name or IP address does not hold.
fn split_authority(authority: &str) -> Option<AllowedHost> {
    let (host, port) = match authority.strip_prefix('[') {
        Some(rest) => {
            let (host, after) = rest.split_once(']')?;
            let ipv6 = !host.is_empty()
                && host.contains(':')
                && host
                    .chars()
                    .all(|c| c.is_ascii_hexdigit() || matches!(c, ':' | '.'));
            if !ipv6 {
                return None;
            }
            match after {
                "" => (host, None),
                _ => (host, Some(after.strip_prefix(':')?)),
            }
        }
        None => match authority.split_once(':') {
            Some((host, port)) => (host, Some(port)),
            None => (authority, None),
        },
    };
    let name = !host.is_empty()
        && host
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '.' | ':'));
    if !name || (host.contains(':') && !authority.starts_with('[')) {
        return None;
    }
    let port = match port {
        None => None,
        Some(digits) if !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) => {
            Some(digits.parse::<u16>().ok()?)
        }
        Some(_) => return None,
    };
    Some(AllowedHost {
        host: host.to_ascii_lowercase(),
        port,
    })
}

/// The names a hosted server bound to `local` answers to: the loopback names, the
/// address it is bound to unless that is the wildcard address, and `extra`, the
/// `--allowed-host` values. `--allow-remote` adds none: it changes only what may be
/// bound.
pub(super) fn hosts_served(local: IpAddr, extra: &[AllowedHost]) -> Vec<AllowedHost> {
    let mut hosts: Vec<AllowedHost> = LOOPBACK_NAMES
        .iter()
        .map(|name| AllowedHost {
            host: (*name).to_string(),
            port: None,
        })
        .collect();
    let bound = AllowedHost::ip(local);
    if !local.is_unspecified() && !hosts.contains(&bound) {
        hosts.push(bound);
    }
    for host in extra {
        if !hosts.contains(host) {
            hosts.push(host.clone());
        }
    }
    hosts
}

/// Whether `authority` (a `Host` value, or the authority of an absolute-form target)
/// names one of `hosts`.
fn names_allowed_host(authority: &str, hosts: &[AllowedHost]) -> bool {
    let Some(named) = split_authority(authority) else {
        return false;
    };
    hosts.iter().any(|allowed| {
        allowed.host == named.host && allowed.port.is_none_or(|p| named.port == Some(p))
    })
}

/// The `403` of a request with a good token that names a host the server does not
/// answer to, or that carries an `Origin` header (contract 7.4); `None` when it may
/// go on to its route. The request must carry exactly one `Host` header, and it and
/// the authority of an absolute-form target, if there is one, must each name one of
/// `hosts`. No browser client of the MCP endpoint is supported, so any `Origin` is
/// refused: a page on another site that got hold of a token, or a name rebound to this
/// server, is not served.
fn refused_host_or_origin<B>(
    request: &Request<B>,
    hosts: &[AllowedHost],
) -> Option<Response<Body>> {
    refused_host_or_origin_with(request, hosts, false)
}

/// [`refused_host_or_origin`] for the web UI and its API (`--ui`, `exograph ui`): the
/// same `Host` rule, and an `Origin` is served when it is this very server's, the
/// scheme `http` or `https` and the authority the request's `Host` (contract 7.4, as
/// amended by docs/decisions/2026-12-21-embedded-ui.md). The page the server itself
/// serves may call its API; a page of any other origin, including one on another port
/// of the same host, may not.
pub(super) fn refused_host_or_foreign_origin<B>(
    request: &Request<B>,
    hosts: &[AllowedHost],
) -> Option<Response<Body>> {
    refused_host_or_origin_with(request, hosts, true)
}

/// Whether the one `Origin` of `request` is the server's own: `http://` or `https://`
/// followed by exactly the `Host` the request carries, compared without regard to
/// case. `null`, a path, user information, or a second `Origin` header is foreign.
fn origin_is_own<B>(request: &Request<B>, host: &str) -> bool {
    let mut origins = request.headers().get_all(header::ORIGIN).iter();
    let (Some(origin), None) = (origins.next(), origins.next()) else {
        return false;
    };
    let Ok(origin) = origin.to_str() else {
        return false;
    };
    let authority = origin
        .strip_prefix("http://")
        .or_else(|| origin.strip_prefix("https://"));
    authority.is_some_and(|authority| authority.eq_ignore_ascii_case(host))
}

fn refused_host_or_origin_with<B>(
    request: &Request<B>,
    hosts: &[AllowedHost],
    own_origin_ok: bool,
) -> Option<Response<Body>> {
    let forbidden = |message: &str| {
        Some(json_response(
            StatusCode::FORBIDDEN,
            &Error::refused(message).to_json(),
        ))
    };
    let mut values = request.headers().get_all(header::HOST).iter();
    let host = match (values.next(), values.next()) {
        (Some(host), None) => host.to_str().ok(),
        _ => None,
    };
    if request.headers().contains_key(header::ORIGIN)
        && !(own_origin_ok && host.is_some_and(|host| origin_is_own(request, host)))
    {
        return forbidden(if own_origin_ok {
            "a request from a page of another origin is not served"
        } else {
            "a request with an Origin header is not served: no browser client is supported"
        });
    }
    let host_ok = host.is_some_and(|host| names_allowed_host(host, hosts));
    let target_ok = request
        .uri()
        .authority()
        .is_none_or(|authority| names_allowed_host(authority.as_str(), hosts));
    if !(host_ok && target_ok) {
        return forbidden(
            "the Host of this request is not a name this server answers to; \
             the operator adds names with --allowed-host",
        );
    }
    None
}

/// The failed attempts of one presented credential id.
#[derive(Clone, Copy, Debug)]
struct Window {
    start: Instant,
    failures: u32,
}

impl Window {
    fn end(&self) -> Instant {
        self.start + FAILED_ATTEMPT_WINDOW
    }
}

/// Failed token attempts, counted by a key: a source and the credential id the token
/// names, or a source alone. The count depends only on what was presented, never on
/// whether the credential exists.
#[derive(Debug)]
struct Attempts {
    by_id: Mutex<HashMap<String, Window>>,
    /// Failures a key may have in a window before it is refused.
    limit: u32,
}

impl Default for Attempts {
    /// Counted by source and credential id, [`MAX_FAILED_ATTEMPTS`] to a window.
    fn default() -> Attempts {
        Attempts::with_limit(MAX_FAILED_ATTEMPTS)
    }
}

impl Attempts {
    fn with_limit(limit: u32) -> Attempts {
        Attempts {
            by_id: Mutex::new(HashMap::new()),
            limit,
        }
    }

    fn guard(&self) -> std::sync::MutexGuard<'_, HashMap<String, Window>> {
        self.by_id
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// How long `id` is still refused at `now`; `None` when it is not.
    fn blocked(&self, id: &str, now: Instant) -> Option<Duration> {
        let by_id = self.guard();
        let window = by_id.get(id)?;
        (window.failures >= self.limit && now < window.end()).then(|| window.end() - now)
    }

    /// Counts a refused token for `id`. True when this failure is the one that has it
    /// refused.
    ///
    /// At most [`MAX_COUNTED_IDS`] ids are counted. To make room, ended windows go
    /// first, then the oldest window that is not refusing its id: a window that is
    /// refusing is never dropped, so no number of other ids lifts a refusal. When every
    /// counted id is refused, a new one is not counted until a window ends.
    fn failed(&self, id: &str, now: Instant) -> bool {
        let mut by_id = self.guard();
        if by_id.len() >= MAX_COUNTED_IDS && !by_id.contains_key(id) {
            by_id.retain(|_, w| now < w.end());
            if by_id.len() >= MAX_COUNTED_IDS {
                let oldest = by_id
                    .iter()
                    .filter(|(_, w)| w.failures < self.limit)
                    .min_by_key(|(_, w)| w.start)
                    .map(|(k, _)| k.clone());
                match oldest {
                    Some(oldest) => {
                        by_id.remove(&oldest);
                    }
                    None => return false,
                }
            }
        }
        let window = by_id.entry(id.to_string()).or_insert(Window {
            start: now,
            failures: 0,
        });
        if now >= window.end() {
            *window = Window {
                start: now,
                failures: 0,
            };
        }
        window.failures += 1;
        window.failures == self.limit
    }

    /// Forgets the failures of `id`, whose right token was just presented.
    fn succeeded(&self, id: &str) {
        self.guard().remove(id);
    }
}

/// The answer to a credential id refused for too many failed attempts.
fn too_many(wait: Duration) -> Response<Body> {
    let seconds = wait.as_secs() + u64::from(wait.subsec_nanos() > 0);
    let mut response = json_response(
        StatusCode::TOO_MANY_REQUESTS,
        &Error::refused(format!(
            "too many failed attempts with this credential; try again in {seconds} seconds"
        ))
        .to_json(),
    );
    response
        .headers_mut()
        .insert(header::RETRY_AFTER, header::HeaderValue::from(seconds));
    response
}

/// The state every connection shares.
struct Hosted {
    root: Root,
    root_dir: PathBuf,
    mcp: StreamableHttpService<Handler, LocalSessionManager>,
    manager: Arc<LocalSessionManager>,
    /// Each live MCP session, and the credential that opened it. Sessions rmcp no
    /// longer serves are forgotten whenever a session is opened.
    sessions: Mutex<HashMap<String, Bound>>,
    /// How many sessions it keeps open.
    caps: SessionCaps,
    /// Held while a session is checked or admitted against the caps (an MCP session,
    /// before and once rmcp has opened it, or a write session of the web UI), and while
    /// `sessions` forgets the sessions rmcp no longer serves. Taken before `sessions`
    /// and the write sessions' table, never while holding either.
    admission: tokio::sync::Mutex<()>,
    /// Failed token attempts, by source and credential id.
    attempts: Attempts,
    /// Failed token attempts, by source.
    by_source: Attempts,
    /// Exchanges, by the id of the issued credential at the top of the line of the
    /// credential exchanged.
    exchanges: Attempts,
    /// The live exchanged credentials of each line, shared with the prune timer.
    lines: Arc<Lines>,
    /// The vaults written since their last commit.
    pending: Arc<Pending>,
    /// The names a request's `Host` may give.
    hosts: Vec<AllowedHost>,
    /// The places of token checks ([`MAX_TOKEN_CHECKS`]).
    checks: Arc<tokio::sync::Semaphore>,
    /// With `--ui`: the web UI's pages and its API (`/api/*`, [`super::api`]).
    ui: Option<Arc<Api>>,
}

/// The exchanged credentials of each line that are still live: when each expires, by
/// the id of the issued credential at the top of the line. Counted by this process,
/// from the files at start and from its own exchanges since.
#[derive(Debug, Default)]
struct Lines {
    live: Mutex<HashMap<String, Vec<i64>>>,
}

impl Lines {
    /// The live exchanged credentials among `all`, by line.
    fn seed(all: &[Credential], now: i64) -> Lines {
        let by_id: HashMap<&str, &Credential> = all.iter().map(|c| (c.id.as_str(), c)).collect();
        let mut live: HashMap<String, Vec<i64>> = HashMap::new();
        for credential in all {
            let (Some(_), Some(expires)) = (&credential.parent, credential.expires) else {
                continue;
            };
            if let Some(top) = credential::line_top(&by_id, credential, now) {
                live.entry(top.to_string()).or_default().push(expires);
            }
        }
        Lines {
            live: Mutex::new(live),
        }
    }

    fn guard(&self) -> std::sync::MutexGuard<'_, HashMap<String, Vec<i64>>> {
        self.live
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Counts again from the files: a credential revoked since, or whose parent was,
    /// is no longer live. A place reserved meanwhile is dropped from the count, and so
    /// is the credential it was for when its file was written after `all` was read; the
    /// next count has it.
    fn recount(&self, all: &[Credential], now: i64) {
        let fresh = Lines::seed(all, now)
            .live
            .into_inner()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        *self.guard() = fresh;
    }

    /// Holds a place in line `top` at `now` for a credential that expires at the latest
    /// at `until`. `Err` with the seconds until a place frees when the line has
    /// [`MAX_LIVE_EXCHANGED`] live already. The place is given back when the
    /// [`Reserved`] is dropped without being settled.
    fn reserve<'a>(
        &'a self,
        top: &'a str,
        now: i64,
        until: i64,
    ) -> std::result::Result<Reserved<'a>, u64> {
        let mut live = self.guard();
        let line = live.entry(top.to_string()).or_default();
        line.retain(|&expires| expires > now);
        if line.len() >= MAX_LIVE_EXCHANGED {
            let soonest = line.iter().copied().min().unwrap_or(now);
            return Err(u64::try_from(soonest - now).unwrap_or(0).max(1));
        }
        line.push(until);
        Ok(Reserved {
            lines: self,
            top,
            until,
            settled: false,
        })
    }

    /// Settles a place [`Lines::reserve`] held for `until`: the credential's own expiry
    /// when one was made, or nothing.
    fn settle(&self, top: &str, until: i64, made: Option<i64>) {
        let mut live = self.guard();
        let Some(line) = live.get_mut(top) else {
            return;
        };
        if let Some(i) = line.iter().position(|&expires| expires == until) {
            match made {
                Some(expires) => line[i] = expires,
                None => {
                    line.swap_remove(i);
                }
            }
        }
        if line.is_empty() {
            live.remove(top);
        }
    }
}

/// A place [`Lines::reserve`] holds. Dropped unsettled, as when the client hangs up
/// while the exchange runs, it is given back.
struct Reserved<'a> {
    lines: &'a Lines,
    top: &'a str,
    until: i64,
    settled: bool,
}

impl Reserved<'_> {
    /// Keeps the place for a credential made that expires at `made`, or gives it back.
    fn settle(mut self, made: Option<i64>) {
        self.settled = true;
        self.lines.settle(self.top, self.until, made);
    }
}

impl Drop for Reserved<'_> {
    fn drop(&mut self) {
        if !self.settled {
            self.lines.settle(self.top, self.until, None);
        }
    }
}

/// The answer to an exchange refused for a while: `429`, `Retry-After` and the body of
/// 3.3, code `refused`.
fn exchange_later(root: &Root, seconds: u64, why: &str) -> Response<Body> {
    let mut response = json_response(
        StatusCode::TOO_MANY_REQUESTS,
        &without_root_paths(
            root,
            Error::refused(format!("{why}; try again in {seconds} seconds")),
        )
        .to_json(),
    );
    response
        .headers_mut()
        .insert(header::RETRY_AFTER, header::HeaderValue::from(seconds));
    response
}

/// A live MCP session: the credential that opened it, which every request in it must
/// carry, and the issued credential at the top of that credential's line, which the
/// cap counts by.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Bound {
    credential: String,
    line: String,
}

/// How many MCP sessions the server keeps open: in all, and per line of credentials.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct SessionCaps {
    total: usize,
    per_line: usize,
}

impl SessionCaps {
    /// The caps for a process that had `free` file descriptors free at start. Sessions
    /// may hold at most half of them, [`DESCRIPTORS_PER_SESSION`] each; the other half is
    /// for connections, the files requests read and the indexer. Then [`MAX_SESSIONS`]
    /// at most, and at least two. One line may have at most half of the total, and
    /// [`MAX_SESSIONS_PER_LINE`], so it never takes every place.
    fn for_free_descriptors(free: usize) -> SessionCaps {
        let total = (free / 2 / DESCRIPTORS_PER_SESSION).clamp(2, MAX_SESSIONS);
        SessionCaps {
            total,
            per_line: (total / 2).min(MAX_SESSIONS_PER_LINE),
        }
    }

    /// The caps this process can keep: [`free_descriptors`], counted up to what the
    /// largest caps need.
    fn measured() -> SessionCaps {
        SessionCaps::for_free_descriptors(free_descriptors(
            2 * DESCRIPTORS_PER_SESSION * MAX_SESSIONS,
        ))
    }
}

/// How many more files this process can open, counted up to `most`: as many as it
/// opens of `/dev/null` before the system refuses one, all closed again. Run before any
/// other thread opens files, so that none of them is refused meanwhile.
#[cfg(unix)]
fn free_descriptors(most: usize) -> usize {
    let mut held = Vec::with_capacity(most);
    while held.len() < most {
        match std::fs::File::open("/dev/null") {
            Ok(file) => held.push(file),
            Err(_) => break,
        }
    }
    held.len()
}

/// Elsewhere the limit is on handles, which are plenty.
#[cfg(not(unix))]
fn free_descriptors(most: usize) -> usize {
    most
}

/// Forgets the sessions in `sessions` that are not `live`, then says why there is no
/// room for one more session of `line`, if there is none: `429` when the line has
/// `caps.per_line`, `503` when the server has `caps.total`. The web UI's write sessions
/// count too (design spec 8.4): `writes` of the line, and in all.
fn no_room_for_session(
    sessions: &mut HashMap<String, Bound>,
    live: &HashSet<String>,
    line: &str,
    caps: SessionCaps,
    writes: (usize, usize),
) -> Option<Response<Body>> {
    sessions.retain(|id, _| live.contains(id));
    let mine = sessions.values().filter(|b| b.line == line).count() + writes.0;
    if mine >= caps.per_line {
        return Some(json_response(
            StatusCode::TOO_MANY_REQUESTS,
            &Error::refused(format!(
                "this credential, and those exchanged from the same issued credential, \
                 have {} sessions open (MCP sessions and the web UI's write sessions \
                 together), the most they may; end one (DELETE {MCP_PATH} \
                 with its Mcp-Session-Id) or wait until one has had no request for five \
                 minutes",
                caps.per_line
            ))
            .to_json(),
        ));
    }
    if sessions.len() + writes.1 >= caps.total {
        return Some(json_response(
            StatusCode::SERVICE_UNAVAILABLE,
            &Error::refused(format!(
                "the server has {} sessions open (MCP sessions and the web UI's write \
                 sessions together), the most it serves at once; try \
                 again later",
                caps.total
            ))
            .to_json(),
        ));
    }
    None
}

pub(super) fn text(status: StatusCode, body: &str) -> Response<Body> {
    Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
        .body(Full::new(Bytes::from(body.to_string())).boxed())
        .expect("a valid response")
}

pub(super) fn json_response(status: StatusCode, body: &Value) -> Response<Body> {
    Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, "application/json")
        .body(Full::new(Bytes::from(body.to_string())).boxed())
        .expect("a valid response")
}

/// The message of every `401`.
pub const UNAUTHORIZED: &str = "unauthorized";

/// The one answer to every request whose credential is not good, whatever is wrong
/// with it: the body of contract 3.3, code `refused`, message [`UNAUTHORIZED`].
pub(super) fn unauthorized() -> Response<Body> {
    let mut response = json_response(
        StatusCode::UNAUTHORIZED,
        &Error::refused(UNAUTHORIZED).to_json(),
    );
    response.headers_mut().insert(
        header::WWW_AUTHENTICATE,
        header::HeaderValue::from_static("Bearer"),
    );
    response
}

/// The token of `Authorization: Bearer <token>`. `None` when there is no such header,
/// more than one, or it is not a bearer token.
pub(super) fn bearer<B>(request: &Request<B>) -> Option<&str> {
    let mut values = request.headers().get_all(header::AUTHORIZATION).iter();
    let value = values.next()?;
    if values.next().is_some() {
        return None;
    }
    let (scheme, token) = value.to_str().ok()?.split_once(' ')?;
    scheme
        .eq_ignore_ascii_case("bearer")
        .then(|| token.trim())
        .filter(|t| !t.is_empty())
}

impl Hosted {
    async fn route(&self, mut request: Request<Incoming>, peer: IpAddr) -> Response<Body> {
        // With `--ui`, the pages of the web UI are served without a token: they hold no
        // data, and a browser cannot send one when it opens a page. The UI's API needs
        // a token like every other route, below.
        if self.ui.is_some() && api::is_page(request.uri().path()) {
            return api::page(&request, &self.hosts);
        }
        let started = Instant::now();
        let now = now_unix();
        let source = source_of(peer);
        let token = bearer(&request).map(str::to_string);
        // The id the token names, checked or not: a guess at a credential that does not
        // exist is counted as one at a credential that does. It is counted per source.
        let presented = token
            .as_deref()
            .and_then(credential::token_id)
            .map(|id| format!("{source} {id}"));
        // A refused source, or source and id, still has its token checked: the right
        // token gets in, so no one who knows an id, or shares a proxy, can lock its
        // owner out; a wrong one is answered `429`.
        let locked = token
            .as_ref()
            .and_then(|_| self.by_source.blocked(&source, started))
            .or_else(|| {
                presented
                    .as_ref()
                    .and_then(|key| self.attempts.blocked(key, started))
            });
        // The credential's files and the config are read on a blocking thread, once
        // the check has a place: requests beyond them wait without a thread. The
        // config as it is now: a person who left, or an agent that may no longer act,
        // takes effect on the next request.
        let checked = match token.clone() {
            None => None,
            Some(token) => {
                let root_dir = self.root_dir.clone();
                // The semaphore is never closed; were it, the check would run unbounded.
                let place = self.checks.clone().acquire_owned().await.ok();
                tokio::task::spawn_blocking(move || {
                    let _place = place;
                    let (credential, top) = credential::authenticate_line(&root_dir, &token, now)?;
                    Some((credential, top, Config::load(&root_dir)))
                })
                .await
                .unwrap_or(None)
            }
        };
        let Some((credential, top, config)) = checked else {
            let source = token.is_some().then_some(source.as_str());
            return self
                .refuse(source, presented.as_deref(), locked, started)
                .await;
        };
        let config = match config {
            Ok(config) => config,
            Err(e) => {
                log(format!("cannot read exograph.toml, refusing requests: {e}"));
                return json_response(
                    StatusCode::SERVICE_UNAVAILABLE,
                    &Error::internal("the server's config cannot be read").to_json(),
                );
            }
        };
        if reach(&config, &credential.chain).is_err() {
            return self
                .refuse(Some(&source), presented.as_deref(), locked, started)
                .await;
        }
        if let Some(key) = &presented {
            self.attempts.succeeded(key);
        }
        // Before any route: a good token is not enough from a foreign host or a page.
        // With `--ui` the API answers the page the server serves, and no other.
        let api = self
            .ui
            .as_ref()
            .filter(|_| api::is_api(request.uri().path()));
        let refused = match api {
            Some(_) => refused_host_or_foreign_origin(&request, &self.hosts),
            None => refused_host_or_origin(&request, &self.hosts),
        };
        if let Some(refused) = refused {
            return refused;
        }
        if let Some(api) = api {
            let caller = ApiCaller {
                session: format!("credential:{}", credential.id),
                access: RequestAccess::new(
                    credential.caller(),
                    Arc::new(config),
                    self.pending.clone(),
                ),
                mode: api::Mode::Hosted,
                recheck: api::events::Recheck::Hosted {
                    root_dir: self.root_dir.clone(),
                    token: token.unwrap_or_default(),
                },
            };
            // A write session counts toward the caps of MCP sessions (design spec 8.4),
            // admitted as an MCP session is.
            let line: &str = &top;
            let others =
                move || -> api::session::Counting<'_> { Box::pin(self.mcp_sessions_of(line)) };
            let admission = api::session::Admission {
                line,
                per_line: self.caps.per_line,
                total: self.caps.total,
                lock: Some(&self.admission),
                others: Some(&others),
            };
            return api.handle_in_line(request, caller, admission).await;
        }
        match request.uri().path() {
            MCP_PATH => {
                request.extensions_mut().insert(RequestAccess::new(
                    credential.caller(),
                    Arc::new(config),
                    self.pending.clone(),
                ));
                self.mcp_request(request, &credential, &top).await
            }
            EXCHANGE_PATH if request.method() == Method::POST => {
                self.exchange(request, credential, &top, config, now).await
            }
            EXCHANGE_PATH => text(StatusCode::METHOD_NOT_ALLOWED, "method not allowed\n"),
            _ => text(StatusCode::NOT_FOUND, "not found\n"),
        }
    }

    /// The `401` of a request whose token is not good, or the `429` when its source, or
    /// source and id, was `locked` already: the failure is counted against its
    /// `source` when it carried a token, and against the source and credential id the
    /// token names (`presented`) if it names one; the answer waits until
    /// [`REFUSAL_FLOOR`] has passed since the request came in.
    async fn refuse(
        &self,
        source: Option<&str>,
        presented: Option<&str>,
        locked: Option<Duration>,
        started: Instant,
    ) -> Response<Body> {
        if let Some(source) = source
            && self.by_source.failed(source, started)
        {
            log(format!(
                "{source}: {MAX_FAILED_PER_SOURCE} refused tokens; refusing it for {} seconds",
                FAILED_ATTEMPT_WINDOW.as_secs()
            ));
        }
        if let Some(key) = presented
            && self.attempts.failed(key, started)
        {
            log(format!(
                "{key}: {MAX_FAILED_ATTEMPTS} refused tokens for this source and credential id; \
                 refusing them for {} seconds",
                FAILED_ATTEMPT_WINDOW.as_secs()
            ));
        }
        tokio::time::sleep_until((started + REFUSAL_FLOOR).into()).await;
        match locked {
            Some(wait) => too_many(wait.saturating_sub(started.elapsed())),
            None => unauthorized(),
        }
    }

    /// Hands the request to rmcp. A request in a session must carry the credential
    /// that opened the session; a session another credential opened answers as one that
    /// does not exist.
    async fn mcp_request(
        &self,
        request: Request<Incoming>,
        credential: &Credential,
        top: &str,
    ) -> Response<Body> {
        let session = request
            .headers()
            .get(SESSION_HEADER)
            .and_then(|v| v.to_str().ok())
            .map(str::to_string);
        if let Some(session) = &session {
            let bound = self
                .sessions_lock()
                .get(session)
                .map(|b| b.credential.clone());
            if bound.as_deref() != Some(credential.id.as_str()) {
                return text(StatusCode::NOT_FOUND, "Not Found: Session not found\n");
            }
        }
        // A request outside a session may open one: refused at once when there is no
        // room for it.
        if session.is_none() && request.method() == Method::POST {
            let _admitted = self.admission.lock().await;
            let live = self.live_sessions().await;
            let writes = self.write_sessions_of(top);
            let refused =
                no_room_for_session(&mut self.sessions_lock(), &live, top, self.caps, writes);
            if let Some(refused) = refused {
                return refused;
            }
        }
        let deleting = request.method() == Method::DELETE;
        let response = self.mcp.handle(request).await;
        match &session {
            None => {
                let opened = response
                    .headers()
                    .get(SESSION_HEADER)
                    .and_then(|v| v.to_str().ok())
                    .map(str::to_string);
                if let Some(opened) = opened {
                    let refused = {
                        // Admitted one at a time with the web UI's write sessions, which
                        // count toward the same caps; the sessions rmcp serves are read
                        // under the same lock, so none admitted meanwhile is forgotten.
                        let _admitted = self.admission.lock().await;
                        let live = self.live_sessions().await;
                        let writes = self.write_sessions_of(top);
                        let mut sessions = self.sessions_lock();
                        let refused =
                            no_room_for_session(&mut sessions, &live, top, self.caps, writes);
                        if refused.is_none() {
                            let bound = Bound {
                                credential: credential.id.clone(),
                                line: top.to_string(),
                            };
                            sessions.insert(opened.clone(), bound);
                        }
                        refused
                    };
                    // Opens of the same line, at once, took the last places.
                    if let Some(refused) = refused {
                        let _ = self.manager.close_session(&opened.as_str().into()).await;
                        return refused;
                    }
                }
            }
            Some(session) if deleting && response.status().is_success() => {
                self.sessions_lock().remove(session);
            }
            Some(_) => {}
        }
        response
    }

    /// The ids of the sessions rmcp still serves: one that was closed or idled out is
    /// not among them.
    async fn live_sessions(&self) -> HashSet<String> {
        self.manager
            .sessions
            .read()
            .await
            .keys()
            .map(|id| id.to_string())
            .collect()
    }

    /// Forgets the MCP sessions rmcp no longer serves, and counts the others: of `line`,
    /// and in all. Called holding `admission`, so no session is admitted meanwhile and
    /// then forgotten.
    async fn mcp_sessions_of(&self, line: &str) -> (usize, usize) {
        let live = self.live_sessions().await;
        let mut sessions = self.sessions_lock();
        sessions.retain(|id, _| live.contains(id));
        let mine = sessions.values().filter(|b| b.line == line).count();
        (mine, sessions.len())
    }

    /// The web UI's write sessions open: of `line`, and in all (none without `--ui`).
    fn write_sessions_of(&self, line: &str) -> (usize, usize) {
        self.ui
            .as_ref()
            .map_or((0, 0), |api| api.write_sessions(line))
    }

    fn sessions_lock(&self) -> std::sync::MutexGuard<'_, HashMap<String, Bound>> {
        self.sessions
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// `POST /credential/exchange` (contract 7.4). `top` is the issued credential at the
    /// top of `parent`'s line, which the limits count by.
    async fn exchange(
        &self,
        request: Request<Incoming>,
        parent: Credential,
        top: &str,
        config: Config,
        now: i64,
    ) -> Response<Body> {
        let failed = |status: StatusCode, error: Error| {
            // The body of contract 3.3, as a failed tool call has it.
            json_response(status, &without_root_paths(&self.root, error).to_json())
        };
        // Each exchange writes a file and syncs it: a line of credentials, or an agent
        // talked into looping, may make only so many.
        let started = Instant::now();
        if let Some(wait) = self.exchanges.blocked(top, started) {
            let seconds = wait.as_secs() + u64::from(wait.subsec_nanos() > 0);
            return exchange_later(
                &self.root,
                seconds,
                "too many exchanges with this credential and those exchanged from the same one",
            );
        }
        self.exchanges.failed(top, started);
        let body = match Limited::new(request.into_body(), EXCHANGE_BODY_LIMIT)
            .collect()
            .await
        {
            Ok(body) => body.to_bytes(),
            Err(_) => {
                return failed(
                    StatusCode::BAD_REQUEST,
                    Error::invalid("body", "the body could not be read, or is too large"),
                );
            }
        };
        #[derive(serde::Deserialize)]
        #[serde(deny_unknown_fields)]
        struct Exchange {
            agent: String,
        }
        let asked: Exchange = match serde_json::from_slice(&body) {
            Ok(asked) => asked,
            Err(e) => {
                return failed(
                    StatusCode::BAD_REQUEST,
                    Error::invalid("body", format!("expected {{\"agent\": \"<name>\"}}: {e}")),
                );
            }
        };
        let until = now + credential::EXCHANGE_SECONDS;
        let reserved = match self.lines.reserve(top, now, until) {
            Ok(reserved) => reserved,
            Err(seconds) => {
                return exchange_later(
                    &self.root,
                    seconds,
                    &format!(
                        "the credentials exchanged from this one's issued credential have \
                         {MAX_LIVE_EXCHANGED} live, the most they may"
                    ),
                );
            }
        };
        // The new file is written and synced on a blocking thread.
        let root = self.root.clone();
        let parent_id = parent.id.clone();
        let made = tokio::task::spawn_blocking(move || {
            credential::exchange(&root, &config, &parent, &asked.agent, now)
        })
        .await
        .unwrap_or_else(|join| {
            Err(Error::internal(format!(
                "the exchange did not finish: {join}"
            )))
        });
        reserved.settle(
            made.as_ref()
                .ok()
                .and_then(|issued| issued.credential.expires),
        );
        let parent = parent_id;
        match made {
            Ok(issued) => {
                log(format!(
                    "credential {parent} exchanged for {} ({})",
                    issued.credential.id, issued.credential.chain
                ));
                json_response(
                    StatusCode::OK,
                    &json!({
                        "id": issued.credential.id,
                        "token": issued.token,
                        "chain": issued.credential.chain.to_strings(),
                        "expires": issued.credential.expires.map(crate::util::format_rfc3339),
                    }),
                )
            }
            Err(e) => {
                let status = match e.code() {
                    "invalid_argument" => StatusCode::BAD_REQUEST,
                    "refused" => StatusCode::FORBIDDEN,
                    _ => {
                        log(format!("could not exchange credential {parent}: {e}"));
                        StatusCode::INTERNAL_SERVER_ERROR
                    }
                };
                failed(status, e)
            }
        }
    }
}

/// How long a client has to send a request's head, from the connection's start or the
/// end of its previous answer. It also closes an idle kept-alive connection.
pub const HEADER_READ_TIMEOUT: Duration = Duration::from_secs(10);
/// The most connections served at once; more are closed as they come in.
pub const MAX_CONNECTIONS: usize = 128;
/// With `--allow-remote`, the most connections from one source at once.
pub const MAX_CONNECTIONS_PER_SOURCE: usize = 32;

/// What the accept loop holds connections to.
#[derive(Clone, Copy, Debug)]
pub(super) struct ConnectionLimits {
    header_read: Duration,
    total: usize,
    /// `None`: not counted per source.
    per_source: Option<usize>,
}

impl ConnectionLimits {
    /// The server's limits. On loopback every client has the same address, so only
    /// the total is counted.
    pub(super) fn serving(allow_remote: bool) -> ConnectionLimits {
        ConnectionLimits {
            header_read: HEADER_READ_TIMEOUT,
            total: MAX_CONNECTIONS,
            per_source: allow_remote.then_some(MAX_CONNECTIONS_PER_SOURCE),
        }
    }
}

/// The open connections, in all and by source.
#[derive(Debug, Default)]
struct Connections {
    open: Mutex<(usize, HashMap<String, usize>)>,
}

/// One admitted connection; dropping it frees its place.
struct Admitted {
    connections: Arc<Connections>,
    source: String,
}

impl Connections {
    fn guard(&self) -> std::sync::MutexGuard<'_, (usize, HashMap<String, usize>)> {
        self.open
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// A place for a connection from `source`, if `limits` leave one.
    fn admit(self: &Arc<Self>, source: &str, limits: &ConnectionLimits) -> Option<Admitted> {
        let mut open = self.guard();
        let (total, by_source) = &mut *open;
        let from = by_source.get(source).copied().unwrap_or(0);
        if *total >= limits.total || limits.per_source.is_some_and(|max| from >= max) {
            return None;
        }
        *total += 1;
        by_source.insert(source.to_string(), from + 1);
        Some(Admitted {
            connections: self.clone(),
            source: source.to_string(),
        })
    }
}

impl Drop for Admitted {
    fn drop(&mut self) {
        let mut open = self.connections.guard();
        let (total, by_source) = &mut *open;
        *total = total.saturating_sub(1);
        if let Some(n) = by_source.get_mut(&self.source) {
            *n -= 1;
            if *n == 0 {
                by_source.remove(&self.source);
            }
        }
    }
}

/// What answers one request, given the peer's address.
pub(super) type Handle = Arc<
    dyn Fn(Request<Incoming>, IpAddr) -> Pin<Box<dyn Future<Output = Response<Body>> + Send>>
        + Send
        + Sync,
>;

/// Accepts connections on `listener` and serves each with `handle`, for ever.
///
/// A connection beyond `limits` is closed at once, before anything is read. A client
/// that does not send a whole request head within `limits.header_read`, counted from
/// the connection's start or the end of the previous answer, is disconnected, so half-
/// sent requests and idle connections cannot hold the server's file descriptors. A
/// request's body and its answer, such as an event stream, have no deadline: they come
/// only after the token is checked.
pub(super) async fn accept_loop(
    listener: tokio::net::TcpListener,
    limits: ConnectionLimits,
    handle: Handle,
) {
    let connections = Arc::new(Connections::default());
    let mut refusing = false;
    loop {
        let (stream, peer) = match listener.accept().await {
            Ok(accepted) => accepted,
            Err(e) => {
                log(format!("could not accept a connection: {e}"));
                tokio::time::sleep(Duration::from_millis(100)).await;
                continue;
            }
        };
        let Some(admitted) = connections.admit(&source_of(peer.ip()), &limits) else {
            if !refusing {
                log(format!(
                    "too many connections (from {}); closing new ones until some end",
                    source_of(peer.ip())
                ));
                refusing = true;
            }
            drop(stream);
            continue;
        };
        refusing = false;
        let handle = handle.clone();
        tokio::spawn(async move {
            let _admitted = admitted;
            let service = service_fn(move |request| {
                let answer = handle(request, peer.ip());
                async move { Ok::<_, Infallible>(answer.await) }
            });
            let _ = http1::Builder::new()
                .timer(TokioTimer::new())
                .header_read_timeout(limits.header_read)
                .serve_connection(TokioIo::new(stream), service)
                .await;
        });
    }
}

/// Removes the files of exchanged credentials that expired an hour or more ago, and says
/// so on standard error.
fn prune_now(root_dir: &std::path::Path) {
    match credential::prune(root_dir, now_unix()) {
        Ok(0) => {}
        Ok(n) => log(format!("removed {n} expired exchanged credentials")),
        Err(e) => log(format!("could not remove expired credentials: {e}")),
    }
}

/// [`prune_now`] every `period`, on a blocking thread, for ever: not on the path of any
/// request. Then `lines` is counted again from the files that are left.
async fn prune_every(root_dir: PathBuf, period: Duration, lines: Arc<Lines>) {
    let mut ticks = tokio::time::interval_at((Instant::now() + period).into(), period);
    ticks.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    loop {
        ticks.tick().await;
        let dir = root_dir.clone();
        let lines = lines.clone();
        let _ = tokio::task::spawn_blocking(move || {
            prune_now(&dir);
            match credential::list(&dir) {
                Ok(all) => lines.recount(&all, now_unix()),
                Err(e) => log(format!("could not count the exchanged credentials: {e}")),
            }
        })
        .await;
    }
}

/// Serves the eight tools over streamable HTTP on `addr` until the process gets
/// SIGTERM or SIGINT (contract 7.4). It then takes no more requests, waits for its
/// tool calls, running or waiting their turn, as a stdio server does at the end of
/// input ([`super::server::close_running`]), commits the vaults written since the
/// last commit, and exits.
///
/// Only a loopback address is served unless `allow_remote` is set; TLS is not spoken,
/// so a remote deployment terminates it in front of the server. Whatever
/// `allow_remote` says, a request's `Host` must name a loopback name, the bound
/// address or one of `allowed_hosts` (the `--allowed-host` values), and a request with
/// an `Origin` header is refused. The process takes the indexer lease and keeps the
/// index current as [`super::serve`] does.
///
/// With `ui` (`--ui`) it also serves the web UI: its pages to anyone who may reach the
/// server, and its API (`/api/*`, [`super::api`]) behind the same bearer credentials as
/// `/mcp`, to requests without an `Origin` or from the server's own pages.
pub fn serve_http(
    root: Root,
    addr: &str,
    allow_remote: bool,
    allowed_hosts: &[String],
    ui: bool,
) -> Result<()> {
    let started = std::time::SystemTime::now();
    let addrs = bind_addresses(addr, allow_remote)?;
    let extra_hosts = allowed_hosts
        .iter()
        .map(|value| AllowedHost::parse(value))
        .collect::<Result<Vec<_>>>()?;
    // Before the indexer and the commit timer open any file.
    let caps = SessionCaps::measured();
    if caps.total < MAX_SESSIONS {
        log(format!(
            "few file descriptors are free: serving at most {} MCP sessions, {} per line of \
             credentials; raise the limit (ulimit -n) to {} or more to serve {MAX_SESSIONS}",
            caps.total,
            caps.per_line,
            4 * DESCRIPTORS_PER_SESSION * MAX_SESSIONS
        ));
    }
    let tools = Arc::new(mcp_tools()?);
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|e| Error::io("start the async runtime", e))?;
    // Before the indexer and the commits start: a stop is a clean shutdown from here on.
    let mut stop = {
        let _inside = runtime.enter();
        Stop::listen()?
    };
    let ctx = Ctx::open_as(root.clone(), None, true)?;
    let role = ctx.role.as_str();
    let background = start_background(root.clone(), ctx)?;
    commits::remove_stale_index_locks(&root, started);
    let committer = commits::start(root.clone());
    let pending = committer.pending.clone();
    prune_now(root.dir());
    // The live exchanged credentials each line has already, from the files.
    let lines = Arc::new(match credential::list(root.dir()) {
        Ok(all) => Lines::seed(&all, now_unix()),
        Err(e) => {
            log(format!("could not count the exchanged credentials: {e}"));
            Lines::default()
        }
    });

    let calls = background.calls.clone();
    let served = runtime.block_on(async {
        let listener = tokio::net::TcpListener::bind(addrs.as_slice())
            .await
            .map_err(|e| Error::io(format!("listen on {addr}"), e))?;
        let local = listener
            .local_addr()
            .map_err(|e| Error::io("read the listening address", e))?;
        log(format!(
            "serving {} as {role} over HTTP at http://{local}{MCP_PATH}",
            root.dir().display()
        ));

        let base = background.shared.clone();
        let signal = background.signal.clone();
        let session_root = root.clone();
        let slots = Arc::new(CallSlots::default());
        // The UI's API shares the process's session, its indexer and its places for
        // tool calls with the MCP sessions.
        let ui = ui.then(|| {
            api::log_ui_build();
            log(format!("serving the web UI at http://{local}/"));
            Arc::new(Api::new(
                root.clone(),
                base.clone(),
                signal.clone(),
                calls.clone(),
                slots.clone(),
                tools.clone(),
            ))
        });
        let factory = move || {
            let ctx = Ctx::open_as(session_root.clone(), None, false)
                .map_err(|e| std::io::Error::other(e.to_string()))?;
            Ok(Handler {
                shared: Arc::new(Mutex::new(ctx)),
                root: session_root.clone(),
                tools: tools.clone(),
                signal: signal.clone(),
                running: calls.clone(),
                base: Some(base.clone()),
                slots: slots.clone(),
                calls: Arc::new(SessionCalls::hosted()),
                announced: Arc::default(),
            })
        };
        let manager = Arc::new(LocalSessionManager::default());
        // The route checks `Host` and `Origin` before any path; rmcp is given the same
        // rules, so it agrees on `/mcp` and refuses nothing the route lets through.
        let hosts = hosts_served(local.ip(), &extra_hosts);
        let config = StreamableHttpServerConfig::default()
            .with_allowed_hosts(hosts.iter().map(AllowedHost::for_rmcp))
            .enforce_origin_validation();
        let hosted = Arc::new(Hosted {
            root_dir: root.dir().to_path_buf(),
            root: root.clone(),
            mcp: StreamableHttpService::new(factory, manager.clone(), config),
            manager,
            sessions: Mutex::new(HashMap::new()),
            caps,
            admission: tokio::sync::Mutex::new(()),
            attempts: Attempts::default(),
            by_source: Attempts::with_limit(MAX_FAILED_PER_SOURCE),
            exchanges: Attempts::with_limit(MAX_EXCHANGES_PER_WINDOW),
            lines: lines.clone(),
            pending,
            hosts,
            checks: Arc::new(tokio::sync::Semaphore::new(MAX_TOKEN_CHECKS)),
            ui,
        });
        let pruning = tokio::spawn(prune_every(root.dir().to_path_buf(), PRUNE_EVERY, lines));
        let stopped = background.calls.clone();
        let handle: Handle = Arc::new(move |request, peer| {
            let hosted = hosted.clone();
            let stopped = stopped.clone();
            Box::pin(async move {
                // While a stopped server waits for its calls, the connections it had
                // are still run, and a request on one is answered `503`.
                if stopped.closing() {
                    return text(StatusCode::SERVICE_UNAVAILABLE, "the server is stopping");
                }
                hosted.route(request, peer).await
            })
        });
        // The accept loop runs until a stop signal; then no request is taken any more.
        stop.run_until(accept_loop(
            listener,
            ConnectionLimits::serving(allow_remote),
            handle,
        ))
        .await;
        pruning.abort();
        Ok::<(), Error>(())
    });
    // The runtime goes on running while the tool calls are waited for, so a call still
    // waiting its turn runs in it; the writes they made are committed once more before
    // the exit.
    close_running(&runtime, &root, &background.calls, CALLS_GRACE);
    committer.stop();
    background.stop();
    runtime.shutdown_background();
    served
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_loopback_unless_allowed() {
        assert!(bind_addresses("127.0.0.1:0", false).is_ok());
        assert!(bind_addresses("[::1]:0", false).is_ok());
        let err = bind_addresses("0.0.0.0:0", false).unwrap_err();
        assert_eq!(err.code(), "refused");
        assert!(err.to_string().contains("--allow-remote"), "{err}");
        assert!(err.to_string().contains("TLS"), "{err}");
        assert!(bind_addresses("0.0.0.0:0", true).is_ok());
        assert!(bind_addresses("192.0.2.1:8080", false).is_err());
        assert_eq!(
            bind_addresses("not an address", false).unwrap_err().code(),
            "invalid_argument"
        );
    }

    #[test]
    fn an_allowed_host_is_a_name_with_or_without_a_port() {
        let parsed = |v: &str| AllowedHost::parse(v).map(|h| (h.host, h.port)).ok();
        assert_eq!(
            parsed("Memory.Example.org"),
            Some(("memory.example.org".into(), None))
        );
        assert_eq!(
            parsed("memory.example.org:8443"),
            Some(("memory.example.org".into(), Some(8443)))
        );
        assert_eq!(parsed("192.0.2.10"), Some(("192.0.2.10".into(), None)));
        assert_eq!(
            parsed("[2001:db8::1]:80"),
            Some(("2001:db8::1".into(), Some(80)))
        );
        for bad in [
            "",
            "https://memory.example.org",
            "memory.example.org/mcp",
            "user@memory.example.org",
            "*",
            "*.example.org",
            "memory.example.org:port",
            "memory.example.org:",
            "memory.example.org:70000",
            "::1",
            "[::1]x",
            "[]:80",
            "[not-v6]",
        ] {
            let err = AllowedHost::parse(bad).unwrap_err();
            assert_eq!(err.code(), "invalid_argument", "{bad:?}");
        }
        assert_eq!(AllowedHost::parse("[::1]").unwrap().for_rmcp(), "[::1]");
        assert_eq!(AllowedHost::parse("[::1]:9").unwrap().for_rmcp(), "[::1]:9");
        assert_eq!(
            AllowedHost::parse("a.example").unwrap().for_rmcp(),
            "a.example"
        );
    }

    #[test]
    fn the_hosts_served_are_loopback_the_bound_address_and_the_flags() {
        let loopback = hosts_served("127.0.0.1".parse().unwrap(), &[]);
        let names = |hosts: &[AllowedHost]| -> Vec<String> {
            hosts.iter().map(AllowedHost::for_rmcp).collect()
        };
        assert_eq!(names(&loopback), ["localhost", "127.0.0.1", "[::1]"]);
        let extra = [AllowedHost::parse("memory.example.org").unwrap()];
        assert_eq!(
            names(&hosts_served("192.0.2.10".parse().unwrap(), &extra)),
            [
                "localhost",
                "127.0.0.1",
                "[::1]",
                "192.0.2.10",
                "memory.example.org"
            ]
        );
        // The wildcard address is no name a client uses.
        assert_eq!(
            names(&hosts_served("0.0.0.0".parse().unwrap(), &[])),
            ["localhost", "127.0.0.1", "[::1]"]
        );
        assert_eq!(names(&hosts_served("::".parse().unwrap(), &[])).len(), 3);

        let hosts = hosts_served(
            "127.0.0.1".parse().unwrap(),
            &[AllowedHost::parse("memory.example.org:8443").unwrap()],
        );
        for ok in [
            "localhost",
            "localhost:7000",
            "LOCALHOST:7000",
            "127.0.0.1:7000",
            "[::1]:7000",
            "[::1]",
            "memory.example.org:8443",
        ] {
            assert!(names_allowed_host(ok, &hosts), "{ok}");
        }
        for refused in [
            "rebind.attacker.example",
            "rebind.attacker.example:7000",
            "localhost.attacker.example",
            "127.0.0.1.nip.io:7000",
            "memory.example.org",
            "memory.example.org:443",
            "user@localhost",
            "localhost:x",
            "",
        ] {
            assert!(!names_allowed_host(refused, &hosts), "{refused}");
        }
    }

    #[test]
    fn a_foreign_host_or_any_origin_is_refused_before_the_route() {
        let hosts = hosts_served("127.0.0.1".parse().unwrap(), &[]);
        let request = |target: &str, headers: &[(&str, &str)]| {
            let mut builder = Request::builder().method(Method::POST).uri(target);
            for (name, value) in headers {
                builder = builder.header(*name, *value);
            }
            builder.body(()).unwrap()
        };
        let status = |r: &Request<()>| refused_host_or_origin(r, &hosts).map(|a| a.status());
        for path in [MCP_PATH, EXCHANGE_PATH, "/nope"] {
            assert_eq!(status(&request(path, &[("host", "localhost:7000")])), None);
            for headers in [
                &[("host", "rebind.attacker.example:7000")][..],
                &[][..],
                &[("host", "localhost:7000"), ("host", "localhost:7000")][..],
                &[
                    ("host", "localhost:7000"),
                    ("origin", "http://localhost:7000"),
                ][..],
                &[("host", "localhost:7000"), ("origin", "null")][..],
                &[
                    ("host", "localhost:7000"),
                    ("origin", "http://rebind.attacker.example"),
                ][..],
            ] {
                assert_eq!(
                    status(&request(path, headers)),
                    Some(StatusCode::FORBIDDEN),
                    "{path} {headers:?}"
                );
            }
        }
        // An absolute-form target must name an allowed host too.
        assert_eq!(
            status(&request(
                "http://rebind.attacker.example/mcp",
                &[("host", "localhost")]
            )),
            Some(StatusCode::FORBIDDEN)
        );
        assert_eq!(
            status(&request(
                "http://localhost:7000/mcp",
                &[("host", "localhost:7000")]
            )),
            None
        );
        let answer = refused_host_or_origin(
            &request(MCP_PATH, &[("host", "rebind.attacker.example")]),
            &hosts,
        )
        .unwrap();
        assert_eq!(answer.headers()[header::CONTENT_TYPE], "application/json");
    }

    #[test]
    fn an_id_is_refused_for_a_window_after_too_many_failures() {
        let attempts = Attempts::default();
        let t0 = Instant::now();
        for i in 1..MAX_FAILED_ATTEMPTS {
            assert!(!attempts.failed("aaaaaaaaaaaa", t0), "failure {i}");
            assert_eq!(attempts.blocked("aaaaaaaaaaaa", t0), None);
        }
        assert!(attempts.failed("aaaaaaaaaaaa", t0));
        let later = t0 + Duration::from_secs(20);
        assert_eq!(
            attempts.blocked("aaaaaaaaaaaa", later),
            Some(FAILED_ATTEMPT_WINDOW - Duration::from_secs(20))
        );
        assert_eq!(attempts.blocked("bbbbbbbbbbbb", later), None, "per id");
        // The window ends, and counting starts again.
        let after = t0 + FAILED_ATTEMPT_WINDOW;
        assert_eq!(attempts.blocked("aaaaaaaaaaaa", after), None);
        assert!(!attempts.failed("aaaaaaaaaaaa", after));
        assert_eq!(attempts.blocked("aaaaaaaaaaaa", after), None);
        // A right token forgets the failures.
        for _ in 1..MAX_FAILED_ATTEMPTS {
            attempts.failed("cccccccccccc", t0);
        }
        attempts.succeeded("cccccccccccc");
        assert!(!attempts.failed("cccccccccccc", t0));
        assert_eq!(attempts.blocked("cccccccccccc", t0), None);
    }

    #[test]
    fn counting_ids_takes_bounded_memory() {
        let attempts = Attempts::default();
        let t0 = Instant::now();
        for i in 0..MAX_COUNTED_IDS + 10 {
            attempts.failed(&format!("{i:012x}"), t0 + Duration::from_millis(i as u64));
        }
        assert_eq!(attempts.guard().len(), MAX_COUNTED_IDS);
    }

    #[test]
    fn no_number_of_other_ids_lifts_a_refusal() {
        let attempts = Attempts::default();
        let t0 = Instant::now();
        for _ in 0..MAX_FAILED_ATTEMPTS {
            attempts.failed("aaaaaaaaaaaa", t0);
        }
        assert!(attempts.blocked("aaaaaaaaaaaa", t0).is_some());
        for i in 0..2 * MAX_COUNTED_IDS {
            attempts.failed(
                &format!("b{i:011x}"),
                t0 + Duration::from_millis(1 + i as u64 / 1000),
            );
        }
        let later = t0 + Duration::from_secs(10);
        assert!(
            attempts.blocked("aaaaaaaaaaaa", later).is_some(),
            "the refusal was evicted"
        );
        assert_eq!(attempts.guard().len(), MAX_COUNTED_IDS);

        // Every counted id refused: a new id is not counted, and nothing is dropped.
        let full = Attempts::default();
        for i in 0..MAX_COUNTED_IDS {
            for _ in 0..MAX_FAILED_ATTEMPTS {
                full.failed(&format!("c{i:011x}"), t0);
            }
        }
        assert!(!full.failed("dddddddddddd", t0));
        assert_eq!(full.guard().len(), MAX_COUNTED_IDS);
        assert!(full.blocked("c00000000000", t0).is_some());
        // Once windows end, counting starts again.
        let after = t0 + FAILED_ATTEMPT_WINDOW;
        assert!(!full.failed("dddddddddddd", after));
        assert!(full.guard().contains_key("dddddddddddd"));
    }

    #[test]
    fn a_lock_is_per_source_and_a_source_is_limited_over_all_ids() {
        let v4 = |s: &str| source_of(s.parse().unwrap());
        assert_eq!(v4("192.0.2.7"), "192.0.2.7");
        assert_eq!(v4("::ffff:192.0.2.7"), "192.0.2.7");
        assert_eq!(v4("2001:db8:1:2:aaaa::1"), "2001:db8:1:2::/64");
        assert_eq!(v4("2001:db8:1:2:bbbb::9"), v4("2001:db8:1:2::1"));
        assert_ne!(v4("2001:db8:1:3::1"), v4("2001:db8:1:2::1"));

        // The route's keys: an attacker's source locks only itself out of an id.
        let attempts = Attempts::default();
        let t0 = Instant::now();
        let key = |source: &str, id: &str| format!("{} {id}", v4(source));
        for _ in 0..MAX_FAILED_ATTEMPTS {
            attempts.failed(&key("198.51.100.9", "aaaaaaaaaaaa"), t0);
        }
        assert!(
            attempts
                .blocked(&key("198.51.100.9", "aaaaaaaaaaaa"), t0)
                .is_some()
        );
        assert_eq!(
            attempts.blocked(&key("192.0.2.7", "aaaaaaaaaaaa"), t0),
            None,
            "the victim's own source is not locked out"
        );

        let by_source = Attempts::with_limit(MAX_FAILED_PER_SOURCE);
        for i in 1..MAX_FAILED_PER_SOURCE {
            assert!(!by_source.failed("198.51.100.9", t0), "{i}");
        }
        assert!(by_source.failed("198.51.100.9", t0));
        assert!(by_source.blocked("198.51.100.9", t0).is_some());
        assert_eq!(by_source.blocked("192.0.2.7", t0), None);
    }

    /// An accept loop with `limits` on a thread of its own, answering every request
    /// `200 ok`; its address.
    fn serve_ok(limits: ConnectionLimits) -> SocketAddr {
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let runtime = tokio::runtime::Builder::new_current_thread()
                .enable_all()
                .build()
                .unwrap();
            runtime.block_on(async move {
                let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
                tx.send(listener.local_addr().unwrap()).unwrap();
                let handle: Handle =
                    Arc::new(|_, _| Box::pin(async { text(StatusCode::OK, "ok\n") }));
                accept_loop(listener, limits, handle).await;
            });
        });
        rx.recv().unwrap()
    }

    /// True when the server closes `stream` within `within`, sending nothing more.
    fn closed_within(stream: &mut std::net::TcpStream, within: Duration) -> bool {
        use std::io::Read;
        stream.set_read_timeout(Some(within)).unwrap();
        let mut buf = [0u8; 256];
        loop {
            match stream.read(&mut buf) {
                Ok(0) => return true,
                Ok(_) => continue,
                Err(e) if e.kind() == std::io::ErrorKind::ConnectionReset => return true,
                Err(_) => return false,
            }
        }
    }

    fn get(stream: &mut std::net::TcpStream) -> String {
        use std::io::{Read, Write};
        stream
            .write_all(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            .unwrap();
        stream
            .set_read_timeout(Some(Duration::from_secs(10)))
            .unwrap();
        let mut buf = [0u8; 512];
        let n = stream.read(&mut buf).unwrap();
        String::from_utf8_lossy(&buf[..n]).into_owned()
    }

    #[test]
    fn a_half_sent_or_idle_connection_is_closed() {
        use std::io::Write;
        let addr = serve_ok(ConnectionLimits {
            header_read: Duration::from_millis(200),
            total: 16,
            per_source: None,
        });
        // The slowloris: a request head that never ends.
        let mut slow = std::net::TcpStream::connect(addr).unwrap();
        slow.write_all(b"POST /mcp HTTP/1.1\r\nHost: x\r\n")
            .unwrap();
        // A connection that sends nothing.
        let mut silent = std::net::TcpStream::connect(addr).unwrap();
        // A kept-alive connection gone idle after one answer.
        let mut idle = std::net::TcpStream::connect(addr).unwrap();
        assert!(get(&mut idle).starts_with("HTTP/1.1 200"));
        for (name, stream) in [
            ("slow", &mut slow),
            ("silent", &mut silent),
            ("idle", &mut idle),
        ] {
            assert!(
                closed_within(stream, Duration::from_secs(5)),
                "{name} was not closed"
            );
        }
    }

    #[test]
    fn connections_beyond_the_cap_are_closed_and_places_come_back() {
        let addr = serve_ok(ConnectionLimits {
            header_read: Duration::from_secs(30),
            total: 3,
            per_source: None,
        });
        let held: Vec<std::net::TcpStream> = (0..3)
            .map(|_| std::net::TcpStream::connect(addr).unwrap())
            .collect();
        // Let the loop admit the three before the fourth arrives.
        std::thread::sleep(Duration::from_millis(100));
        let mut extra = std::net::TcpStream::connect(addr).unwrap();
        assert!(closed_within(&mut extra, Duration::from_secs(5)));
        drop(held);
        let deadline = Instant::now() + Duration::from_secs(10);
        loop {
            let mut next = std::net::TcpStream::connect(addr).unwrap();
            next.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
            use std::io::{Read, Write};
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
    fn one_source_cannot_take_every_place() {
        let connections = Arc::new(Connections::default());
        let limits = ConnectionLimits {
            header_read: HEADER_READ_TIMEOUT,
            total: 4,
            per_source: Some(2),
        };
        let a1 = connections.admit("198.51.100.9", &limits).unwrap();
        let _a2 = connections.admit("198.51.100.9", &limits).unwrap();
        assert!(connections.admit("198.51.100.9", &limits).is_none());
        let _b1 = connections.admit("192.0.2.7", &limits).unwrap();
        drop(a1);
        let _a3 = connections.admit("198.51.100.9", &limits).unwrap();
        let _b2 = connections.admit("192.0.2.7", &limits).unwrap();
        assert!(connections.admit("192.0.2.8", &limits).is_none(), "total");
        assert_eq!(connections.guard().0, 4);
        let serving = ConnectionLimits::serving(false);
        assert_eq!(serving.per_source, None);
        assert_eq!(serving.header_read, HEADER_READ_TIMEOUT);
        assert_eq!(
            ConnectionLimits::serving(true).per_source,
            Some(MAX_CONNECTIONS_PER_SOURCE)
        );
    }

    #[test]
    fn one_slow_call_holds_up_only_its_own_session_and_writes_wait_for_commits() {
        use crate::access::{Chain, IdentityTrust};
        use std::sync::mpsc::channel;
        let tmp = tempfile::tempdir().unwrap();
        let root = crate::store::testkit::TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\n",
        )
        .root;
        let open =
            || -> Shared { Arc::new(Mutex::new(Ctx::open_as(root.clone(), None, false).unwrap())) };
        let (base, a, b) = (open(), open(), open());
        let call =
            |session: &Shared, access: Option<RequestAccess>, name: &'static str, args: Value| {
                let (base, session) = (base.clone(), session.clone());
                let (tx, rx) = channel();
                std::thread::spawn(move || {
                    let _ = tx.send(run_call(&base, &session, access, None, name, &args));
                });
                rx
            };

        // A call of session `a` that cannot finish yet: its session is busy.
        let busy = lock(&a);
        let stuck = call(&a, None, "status", json!({}));
        std::thread::sleep(Duration::from_millis(100));
        let other = call(&b, None, "status", json!({}));
        let answer = other
            .recv_timeout(Duration::from_secs(20))
            .expect("session b waited for session a's call");
        assert!(answer.is_ok(), "{answer:?}");
        drop(busy);
        assert!(stuck.recv_timeout(Duration::from_secs(20)).unwrap().is_ok());

        // A write waits while a commit holds the vaults; reads do not.
        let pending = Arc::new(Pending::default());
        let access = RequestAccess {
            caller: Caller {
                chain: Chain::parse("person:alice").unwrap(),
                trust: IdentityTrust::Credential,
                credential: Some("0123456789abcdef".into()),
            },
            config: Arc::new(Config::load(root.dir()).unwrap()),
            pending: pending.clone(),
            ui: false,
        };
        let committing = pending.writing();
        let write = call(
            &b,
            Some(access),
            "note_append",
            json!({"note": "w.md", "title": "W",
                   "observations": [{"category": "fact", "text": "x",
                                     "provenance": "stated", "unsourced": "the test"}]}),
        );
        assert!(
            write.recv_timeout(Duration::from_millis(300)).is_err(),
            "a write ran during a commit"
        );
        let read = call(&a, None, "status", json!({}));
        assert!(
            read.recv_timeout(Duration::from_secs(20))
                .expect("a read waited for the commit")
                .is_ok()
        );
        drop(committing);
        let written = write.recv_timeout(Duration::from_secs(20)).unwrap();
        assert!(written.is_ok(), "{written:?}");
        assert_eq!(pending.take().len(), 1, "the write marked its vault");
    }

    #[test]
    fn sessions_are_capped_per_line_and_in_all() {
        let caps = SessionCaps::for_free_descriptors(usize::MAX);
        assert_eq!(
            caps,
            SessionCaps {
                total: MAX_SESSIONS,
                per_line: MAX_SESSIONS_PER_LINE
            }
        );
        let bound = |credential: &str, line: &str| Bound {
            credential: credential.into(),
            line: line.into(),
        };
        // Every session in the map still served by rmcp.
        let room = |sessions: &mut HashMap<String, Bound>, line: &str| {
            let live: HashSet<String> = sessions.keys().cloned().collect();
            no_room_for_session(sessions, &live, line, caps, (0, 0)).map(|refused| refused.status())
        };
        let mut sessions: HashMap<String, Bound> = HashMap::new();
        // Line `a`: the issued credential and two exchanged from it share one count.
        for i in 0..MAX_SESSIONS_PER_LINE {
            assert_eq!(room(&mut sessions, "a"), None);
            let credential = ["a", "a-child", "a-grandchild"][i % 3];
            sessions.insert(format!("a{i}"), bound(credential, "a"));
        }
        assert_eq!(
            room(&mut sessions, "a"),
            Some(StatusCode::TOO_MANY_REQUESTS)
        );
        assert_eq!(room(&mut sessions, "b"), None);
        for i in 0..MAX_SESSIONS - MAX_SESSIONS_PER_LINE {
            let line = format!("other{}", i % 8);
            sessions.insert(format!("o{i}"), bound(&line, &line));
        }
        assert_eq!(
            room(&mut sessions, "b"),
            Some(StatusCode::SERVICE_UNAVAILABLE)
        );
        // Sessions rmcp no longer serves are forgotten, and their places come back.
        let mut still: HashSet<String> = sessions.keys().cloned().collect();
        still.remove("a0");
        assert!(no_room_for_session(&mut sessions, &still, "a", caps, (0, 0)).is_none());
        assert!(!sessions.contains_key("a0"));
        assert_eq!(sessions.len(), MAX_SESSIONS - 1);
        // The web UI's write sessions take places too: of the line, and of the server.
        let full_line = no_room_for_session(&mut sessions, &still, "a", caps, (1, 1));
        assert_eq!(
            full_line.map(|r| r.status()),
            Some(StatusCode::TOO_MANY_REQUESTS)
        );
        let full = no_room_for_session(&mut sessions, &still, "c", caps, (0, 1));
        assert_eq!(
            full.map(|r| r.status()),
            Some(StatusCode::SERVICE_UNAVAILABLE)
        );
    }

    #[test]
    fn sessions_hold_at_most_half_the_free_descriptors_and_a_line_half_the_sessions() {
        let caps = SessionCaps::for_free_descriptors;
        // Under a limit of 256, about 240 are free at start.
        assert_eq!(
            caps(240),
            SessionCaps {
                total: 60,
                per_line: 30
            }
        );
        assert_eq!(
            caps(512),
            SessionCaps {
                total: MAX_SESSIONS,
                per_line: MAX_SESSIONS_PER_LINE
            }
        );
        assert_eq!(
            caps(0),
            SessionCaps {
                total: 2,
                per_line: 1
            }
        );
        for free in 0..1000 {
            let c = caps(free);
            assert!(c.per_line >= 1 && c.per_line < c.total, "{free}: {c:?}");
            assert!(
                c.total * DESCRIPTORS_PER_SESSION <= free / 2 || c.total == 2,
                "{free}: {c:?}"
            );
        }
    }

    #[cfg(unix)]
    #[test]
    fn free_descriptors_are_counted_up_to_the_most_asked() {
        assert_eq!(free_descriptors(16), 16);
        // All are closed again.
        assert_eq!(free_descriptors(16), 16);
    }

    #[test]
    fn a_line_has_at_most_so_many_live_exchanged_credentials() {
        let lines = Lines::default();
        let now = 1_000_000;
        for i in 0..MAX_LIVE_EXCHANGED as i64 {
            let reserved = lines.reserve("aaaaaaaaaaaa", now, now + 3600).unwrap();
            reserved.settle(Some(now + 100 + i));
        }
        // Full: a place frees when the soonest expires.
        assert_eq!(
            lines.reserve("aaaaaaaaaaaa", now, now + 3600).err(),
            Some(100)
        );
        let reserved = lines.reserve("bbbbbbbbbbbb", now, now + 3600);
        assert!(reserved.is_ok(), "per line");
        // A place held for an exchange that failed is given back.
        reserved.unwrap().settle(None);
        assert!(!lines.guard().contains_key("bbbbbbbbbbbb"));
        // So is one whose exchange was dropped before it settled.
        drop(lines.reserve("bbbbbbbbbbbb", now, now + 3600).unwrap());
        assert!(!lines.guard().contains_key("bbbbbbbbbbbb"));
        // Once one has expired, there is room again.
        lines
            .reserve("aaaaaaaaaaaa", now + 100, now + 3700)
            .unwrap()
            .settle(Some(now + 3700));
        assert_eq!(lines.guard()["aaaaaaaaaaaa"].len(), MAX_LIVE_EXCHANGED);
    }

    #[test]
    fn the_live_exchanged_credentials_are_counted_from_the_files_at_start() {
        let tmp = tempfile::tempdir().unwrap();
        let root = crate::store::testkit::TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\n\n\
             [agents.a1]\nowner = \"person:alice\"\n\n[agents.a2]\nowner = \"person:alice\"\n",
        )
        .root;
        let now = now_unix();
        let chain = crate::access::Chain::parse("person:alice").unwrap();
        let top = credential::issue(&root, chain, None, now)
            .unwrap()
            .credential;
        let child = credential::exchange(&root, &root.config, &top, "a1", now)
            .unwrap()
            .credential;
        credential::exchange(&root, &root.config, &child, "a2", now).unwrap();
        // Expired long ago: not counted.
        credential::exchange(&root, &root.config, &top, "a2", now - 10 * 3600).unwrap();
        let lines = Lines::seed(&credential::list(root.dir()).unwrap(), now);
        assert_eq!(lines.guard().len(), 1);
        assert_eq!(lines.guard()[&top.id].len(), 2);
        // Revoked: it and the one exchanged from it are counted no more.
        credential::revoke(&root, &child.id, now).unwrap();
        lines.recount(&credential::list(root.dir()).unwrap(), now);
        assert!(lines.guard().is_empty(), "{:?}", lines.guard());
    }

    #[test]
    fn expired_exchanged_credentials_are_pruned_on_a_timer() {
        let tmp = tempfile::tempdir().unwrap();
        let root = crate::store::testkit::TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\n\n\
             [agents.a1]\nowner = \"person:alice\"\n",
        )
        .root;
        let now = now_unix();
        let chain = crate::access::Chain::parse("person:alice").unwrap();
        let top = credential::issue(&root, chain, None, now)
            .unwrap()
            .credential;
        let old = credential::exchange(&root, &root.config, &top, "a1", now - 10 * 3600)
            .unwrap()
            .credential;
        let file = credential::credentials_dir(root.dir()).join(format!("{}.json", old.id));
        assert!(file.exists());
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        runtime.block_on(async {
            let lines = Arc::new(Lines::default());
            lines
                .reserve(&top.id, now, now + 3600)
                .unwrap()
                .settle(Some(now + 3600));
            let pruning = tokio::spawn(prune_every(
                root.dir().to_path_buf(),
                Duration::from_millis(20),
                lines.clone(),
            ));
            let deadline = Instant::now() + Duration::from_secs(30);
            while file.exists() || !lines.guard().is_empty() {
                assert!(
                    Instant::now() < deadline,
                    "the timer removed nothing, or counted nothing again"
                );
                tokio::time::sleep(Duration::from_millis(10)).await;
            }
            pruning.abort();
        });
        assert!(
            credential::credentials_dir(root.dir())
                .join(format!("{}.json", top.id))
                .exists(),
            "an issued credential is never removed"
        );
    }

    #[test]
    fn too_many_says_when_to_come_back() {
        let response = too_many(Duration::from_millis(30_200));
        assert_eq!(response.status(), StatusCode::TOO_MANY_REQUESTS);
        assert_eq!(response.headers()[header::RETRY_AFTER], "31");
        assert_eq!(response.headers()[header::CONTENT_TYPE], "application/json");
        let response = unauthorized();
        assert_eq!(response.status(), StatusCode::UNAUTHORIZED);
        assert_eq!(response.headers()[header::WWW_AUTHENTICATE], "Bearer");
    }

    #[test]
    fn the_bearer_token_is_the_only_authorization() {
        let request = |values: &[&str]| {
            let mut builder = Request::builder();
            for v in values {
                builder = builder.header(header::AUTHORIZATION, *v);
            }
            builder.body(()).unwrap()
        };
        assert_eq!(bearer(&request(&["Bearer abc"])), Some("abc"));
        assert_eq!(bearer(&request(&["bearer abc"])), Some("abc"));
        assert_eq!(bearer(&request(&[])), None);
        assert_eq!(bearer(&request(&["Basic abc"])), None);
        assert_eq!(bearer(&request(&["Bearer "])), None);
        assert_eq!(bearer(&request(&["Bearer"])), None);
        assert_eq!(bearer(&request(&["Bearer a", "Bearer b"])), None);
    }
}
