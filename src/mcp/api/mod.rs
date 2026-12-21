//! The web UI (`exograph ui`, `exograph serve --http --ui`): its pages, and the JSON API
//! they call (`/api/*`). `docs/contract/api-v1.json` is the API's contract, and
//! `docs/decisions/2026-12-21-embedded-ui.md` says why it is built this way.
//!
//! ```text
//! GET  /api/session     who the caller is, the vaults it reads and writes, the API version
//! GET  /api/events      live activity: the calls the caller may see, as server-sent events
//! GET  /api/trace       the newest of those calls, newest first, a page at a time
//! POST /api/session/new a write session for a composer: { "session": "<id>" } (session)
//! DELETE /api/session/<id>  ends that write session (session)
//! POST /api/<tool>      one of the eight tools: the body is its arguments, the answer
//!                       its result, a failure the error body of contract 3.3
//! GET  /api/graph       what the atlas draws: vaults, notes, sources, reefs, edges (graph)
//! GET  /api/review      the review inbox: defects, drift, unreviewed inferences (review)
//! POST /api/review/draft    a correction draft for one line (triage)
//! POST /api/review/accept   accept one inbox item (triage)
//! POST /api/review/correct  correct or supersede one inbox item (triage)
//! POST /api/review/dismiss  dismiss one inbox item (triage)
//! GET  /api/activity    the AI writes to the vaults the caller reads, newest first (activity)
//! GET  anything else    a page of the UI (assets), or the UI's index for its routes
//! ```
//!
//! **One path for every tool call.** A call to `/api/<tool>` is run by
//! [`Handler::run`], the function that runs an MCP `tools/call` over HTTP, with the
//! caller the request's credential (or, under `exograph ui`, the person the server was
//! started as) names. Validation, vault access, the read-set, the write lock, the
//! indexer nudge and the scrubbing of root paths from errors are therefore the MCP
//! tools' own: the API adds a route, not a second access layer. `tests/ui_api.rs`
//! checks, caller by caller and tool by tool, that both answer alike.
//!
//! **Sessions.** Each credential (under `exograph ui`, the one person) has one API
//! session: one write-log session with its own read-set, as one MCP session has, so a
//! human's write through the UI records what the UI served them before it (contract
//! 5.2). Its calls run one at a time, the others queued, as in an MCP session. At most
//! [`MAX_API_SESSIONS`] are kept; one idle for [`API_SESSION_IDLE`] makes room. A call
//! with the `Exograph-Session` header runs in that write session instead, which a
//! composer or the review inbox opens for its reads and its one write ([`session`]).
//!
//! **UI writes.** `/api/note_append` writes only for a person chain of one, `stated`
//! lines only, and drops `model` ([`session::ui_write`], design spec 8.4).
//!
//! **Read routes.** `GET /api/graph`, `GET /api/review` and `GET /api/activity` answer
//! what no tool returns in one call. Each is a function of a session opened for the request's caller
//! ([`READ_ROUTES`]), run on a blocking thread like a tool call, with the caller's
//! vault reach as the tools apply it ([`Ctx::vaults`]). They only read, so they leave
//! the API session's read-set alone and do not wait for its turn.
//!
//! | File | Holds |
//! |---|---|
//! | [`activity`] | `GET /api/activity`, Agent Activity |
//! | [`assets`] | The UI's files, built into the binary with the `ui` feature, and how they are served |
//! | [`events`] | `GET /api/events`: live activity as server-sent events, cut to the caller ([`super::events`]) |
//! | [`graph`] | `GET /api/graph`, the atlas |
//! | [`review`] | `GET /api/review`, the review inbox |
//! | [`session`] | Write sessions (`POST /api/session/new`, `DELETE /api/session/<id>`, `Exograph-Session`) and the rule of a UI write |
//! | [`triage`] | `POST /api/review/draft`, `/accept`, `/correct` and `/dismiss` |
//! | [`local`] | `exograph ui`: a loopback server for one person, behind a token made at start |
//! | [`trace`] | `GET /api/trace`: the newest calls the caller may see, paged back by cursor, for the Trace tab ([`super::events`]) |

pub mod activity;
pub mod assets;
pub mod events;
pub mod graph;
pub mod local;
pub mod review;
pub mod session;
pub mod trace;
pub mod triage;

use std::collections::{BTreeMap, HashMap};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use http::{HeaderValue, Method, Request, Response, StatusCode, header};
use http_body_util::{BodyExt, Limited};
use hyper::body::Incoming;
use rmcp::model::{Implementation, Tool};
use serde_json::{Value, json};
use tokio::sync::Semaphore;

use super::cursor::HeadKey;
use super::http::{Body, RequestAccess, json_response};
use super::server::{CallSlots, Calls, Handler, SessionCalls, Shared, Signal, log};
use super::{Ctx, TOOL_NAMES, readable_vaults, writable_vaults};
use crate::error::Error;
use crate::store::Root;
use crate::util::{Oid, sha256};

/// The version of `docs/contract/api-v1.json` this server speaks. A change that a UI
/// built for this version could not read raises it, with a new contract file.
pub const API_VERSION: u32 = 1;
/// Where the API is served: `/api/session` and `/api/<tool>`.
pub const API_PREFIX: &str = "/api/";
/// The name the UI writes under (an author record's `harness`, contract 5.1).
pub const UI_CLIENT_NAME: &str = "exograph-ui";
/// The largest request body read: a `note_append` of many long lines fits.
pub const API_BODY_LIMIT: usize = 4 * 1024 * 1024;
/// The most API sessions kept at once (one per credential).
pub const MAX_API_SESSIONS: usize = 64;
/// An API session without a call for this long may be dropped to make room for another.
pub const API_SESSION_IDLE: Duration = Duration::from_secs(30 * 60);
/// The largest answer of a read route; a longer one is paged, or cut with `cut: true`.
pub const READ_ANSWER_LIMIT: usize = 256 * 1024;
/// The most read-route requests answered at once; more wait their turn.
pub const MAX_RUNNING_READ_ROUTES: usize = 4;

/// A read route: its answer to a query string, for the caller of the session.
type ReadRoute = fn(&mut Ctx, Option<&str>) -> crate::error::Result<Value>;

/// The read routes, `GET /api/<name>`: one line each.
const READ_ROUTES: [(&str, ReadRoute); 3] = [
    ("activity", activity::route),
    ("graph", graph::route),
    ("review", review::route),
];

/// Which server the API runs in.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    /// `exograph ui`: one person on their own machine, identity `local`.
    Local,
    /// `exograph serve --http --ui`: each request's bearer credential names its caller.
    Hosted,
}

impl Mode {
    pub fn as_str(self) -> &'static str {
        match self {
            Mode::Local => "local",
            Mode::Hosted => "hosted",
        }
    }
}

/// Whether `path` is the API's: `/api` or below it.
pub fn is_api(path: &str) -> bool {
    path == "/api" || path.starts_with(API_PREFIX)
}

/// Whether `path` is a page of the UI: anything but the API and the routes of the MCP
/// server (`/mcp`, `/credential/...`), which keep their own rules.
pub fn is_page(path: &str) -> bool {
    let under = |prefix: &str| {
        path == prefix
            || path
                .strip_prefix(prefix)
                .is_some_and(|rest| rest.starts_with('/'))
    };
    !(is_api(path) || under(super::http::MCP_PATH) || under("/credential"))
}

/// A page of the UI, for a request that passes the `Host` rule (contract 7.4) and comes
/// from no other origin. No token is asked for: the pages hold no data.
pub(super) fn page<B>(request: &Request<B>, hosts: &[super::http::AllowedHost]) -> Response<Body> {
    if let Some(refused) = super::http::refused_host_or_foreign_origin(request, hosts) {
        return refused;
    }
    assets::serve(request)
}

/// Says on standard error when the UI is not built into this binary.
pub(super) fn log_ui_build() {
    if !assets::embedded() {
        log(
            "the web UI is not built into this binary (built without the `ui` feature); its \
             API is served, and its pages say how to build it",
        );
    }
}

/// Who an API request is from, as the server established it.
pub(crate) struct ApiCaller {
    /// The API session the request belongs to: one per credential.
    pub(crate) session: String,
    pub(crate) access: RequestAccess,
    pub(crate) mode: Mode,
    /// How a live activity stream checks this caller again while it is open.
    pub(crate) recheck: events::Recheck,
}

/// One API session, and when it last had a call.
struct ApiSession {
    handler: Arc<Handler>,
    used: Instant,
}

/// The API's state: what a [`Handler`] needs, shared with the MCP sessions of the
/// process, and the API sessions.
pub(crate) struct Api {
    root: Root,
    base: Shared,
    signal: Arc<Signal>,
    running: Arc<Calls>,
    slots: Arc<CallSlots>,
    tools: Arc<Vec<Tool>>,
    sessions: Mutex<HashMap<String, ApiSession>>,
    /// The root's live activity, for `GET /api/events` and `GET /api/trace`.
    events: super::events::EventHub,
    /// Places for read-route requests ([`MAX_RUNNING_READ_ROUTES`]).
    read_places: Arc<Semaphore>,
    /// The open write sessions ([`session`]).
    writes: session::Sessions<Handler>,
}

impl Api {
    /// The API of a server whose own session is `base`, with its indexer's `signal`, its
    /// running calls and its places for tool calls.
    pub(crate) fn new(
        root: Root,
        base: Shared,
        signal: Arc<Signal>,
        running: Arc<Calls>,
        slots: Arc<CallSlots>,
        tools: Arc<Vec<Tool>>,
    ) -> Api {
        Api {
            events: super::events::EventHub::open(&root),
            root,
            base,
            signal,
            running,
            slots,
            tools,
            sessions: Mutex::new(HashMap::new()),
            read_places: Arc::new(Semaphore::new(MAX_RUNNING_READ_ROUTES)),
            writes: session::Sessions::default(),
        }
    }

    /// Answers one request under `/api/` from `caller`, whose credential, `Host` and
    /// `Origin` the server has checked: `exograph ui`, where the one person is the one
    /// line of write sessions ([`session::Room::alone`]).
    pub(crate) async fn handle(
        &self,
        request: Request<Incoming>,
        caller: ApiCaller,
    ) -> Response<Body> {
        let line = caller.session.clone();
        self.handle_in_line(request, caller, session::Admission::alone(&line))
            .await
    }

    /// [`Api::handle`] where a write session is opened by `admission` (hosted: the
    /// caller's line of credentials, and the MCP sessions that share its caps).
    pub(crate) async fn handle_in_line(
        &self,
        request: Request<Incoming>,
        caller: ApiCaller,
        admission: session::Admission<'_>,
    ) -> Response<Body> {
        let path = request.uri().path().to_string();
        let name = path.strip_prefix(API_PREFIX).unwrap_or("");
        if name == "session" {
            return match *request.method() {
                Method::GET => self.session(&caller),
                Method::HEAD => without_body(self.session(&caller)).await,
                _ => not_allowed("GET, HEAD"),
            };
        }
        match name {
            "events" => return events::serve(&self.events, &request, caller).await,
            "trace" => return trace::serve(&self.events, &request, caller).await,
            _ => {}
        }
        if name == "session/new" {
            if request.method() != Method::POST {
                return not_allowed("POST");
            }
            return self.open_write_session(request, &caller, admission).await;
        }
        if let Some(id) = name.strip_prefix("session/") {
            if request.method() != Method::DELETE {
                return not_allowed("DELETE");
            }
            return if self.writes.close(id, &caller.session, Instant::now()) {
                json_answer(StatusCode::OK, &json!({}))
            } else {
                api_error(StatusCode::NOT_FOUND, &session::no_such_session())
            };
        }
        if let Some((route, run)) = READ_ROUTES.iter().find(|(route, _)| *route == name) {
            return match *request.method() {
                Method::GET => {
                    let query = request.uri().query().map(str::to_string);
                    self.read(route, *run, query, caller).await
                }
                _ => not_allowed("GET"),
            };
        }
        if name == "review/draft" {
            return triage::serve(self, triage::Route::Draft, request, caller).await;
        }
        if name == "review/accept" {
            return triage::serve(self, triage::Route::Accept, request, caller).await;
        }
        if name == "review/correct" {
            return triage::serve(self, triage::Route::Correct, request, caller).await;
        }
        if name == "review/dismiss" {
            return triage::serve(self, triage::Route::Dismiss, request, caller).await;
        }
        if !TOOL_NAMES.contains(&name) {
            let reads: Vec<&str> = READ_ROUTES.iter().map(|(route, _)| *route).collect();
            return api_error(
                StatusCode::NOT_FOUND,
                &Error::not_found(format!(
                    "no API route {path}; the routes are /api/session, /api/session/new, \
                     /api/session/<id>, /api/events, /api/trace, /api/review/draft, \
                     /api/review/accept, /api/review/correct, /api/review/dismiss, \
                     /api/{{{}}} and /api/<tool> for the tools {}",
                    reads.join(","),
                    TOOL_NAMES.join(", ")
                )),
            );
        }
        if request.method() != Method::POST {
            return not_allowed("POST");
        }
        if !is_json(&request) {
            return api_error(
                StatusCode::UNSUPPORTED_MEDIA_TYPE,
                &Error::invalid(
                    "body",
                    "send the arguments as Content-Type: application/json",
                ),
            );
        }
        let declared = request
            .headers()
            .get(header::CONTENT_LENGTH)
            .and_then(|v| v.to_str().ok()?.parse::<u64>().ok());
        // The write session the call names, if it names one: any value that is not an
        // open session of this credential is answered alike.
        let write_session = match request.headers().get(session::SESSION_HEADER) {
            None => None,
            Some(value) => match value.to_str() {
                Ok(id) => Some(id.to_string()),
                Err(_) => return api_error(StatusCode::NOT_FOUND, &session::no_such_session()),
            },
        };
        let arguments = match arguments_of(request.into_body(), declared).await {
            Ok(arguments) => arguments,
            Err(refused) => return refused,
        };
        let write = name == "note_append";
        // The call's session: the write session it names, now in a call (a write in it
        // holds it until it ends), or the credential's API session.
        let (handler, turn) = match &write_session {
            Some(id) => match self
                .writes
                .begin(id, &caller.session, write, Instant::now())
            {
                Ok((handler, turn)) => (handler, Some(turn)),
                Err(not_now) => {
                    let error = not_now.error();
                    return api_error(status_of(error.code()), &error);
                }
            },
            None => match self.session_handler(&caller.session) {
                Some(handler) => (handler, None),
                None => {
                    return api_error(
                        StatusCode::SERVICE_UNAVAILABLE,
                        &Error::refused(format!(
                            "the server has {MAX_API_SESSIONS} API sessions open, the most it \
                             keeps; try again later"
                        )),
                    );
                }
            },
        };
        // The UI's rule for a write; a refusal ends the turn without a write, which
        // leaves its session open.
        let arguments = if write {
            match session::ui_write(caller.access.caller(), arguments) {
                Ok(arguments) => arguments,
                Err(error) => {
                    if let Some(turn) = turn {
                        turn.end(false, Instant::now());
                    }
                    return api_error(status_of(error.code()), &error);
                }
            }
        } else {
            arguments
        };
        let client = Implementation::new(UI_CLIENT_NAME, env!("CARGO_PKG_VERSION"));
        let outcome = handler
            .run(
                name.to_string(),
                arguments,
                Some(client),
                Some(caller.access.for_ui()),
                // A call is not cancelled by a closed connection, as over MCP (7.4).
                std::future::pending::<()>(),
            )
            .await;
        // A write session ends with its write, and is idle from now otherwise.
        if let Some(turn) = turn {
            turn.end(outcome.is_ok(), Instant::now());
        }
        drop(handler);
        match outcome {
            Ok(answer) => json_answer(StatusCode::OK, &answer),
            Err(error) => api_error(status_of(error.code()), &error),
        }
    }

    /// `POST /api/session/new`: a write session for `caller`, if `admission` has room.
    /// The body is an empty JSON object, or nothing.
    async fn open_write_session(
        &self,
        request: Request<Incoming>,
        caller: &ApiCaller,
        admission: session::Admission<'_>,
    ) -> Response<Body> {
        let declared = request
            .headers()
            .get(header::CONTENT_LENGTH)
            .and_then(|v| v.to_str().ok()?.parse::<u64>().ok());
        if declared != Some(0) && !is_json(&request) {
            return api_error(
                StatusCode::UNSUPPORTED_MEDIA_TYPE,
                &Error::invalid("body", "send an empty JSON object, {}, as application/json"),
            );
        }
        match arguments_of(request.into_body(), declared).await {
            Ok(Value::Object(map)) if map.is_empty() => {}
            Ok(_) => {
                return api_error(
                    StatusCode::BAD_REQUEST,
                    &Error::invalid("body", "a write session takes no arguments: send {}"),
                );
            }
            Err(refused) => return refused,
        }
        // Once the body is read: the other sessions are counted, and this one opened,
        // holding the admission lock.
        let _admitted = match admission.lock {
            Some(lock) => Some(lock.lock().await),
            None => None,
        };
        let (others_in_line, others) = match admission.others {
            Some(count) => count().await,
            None => (0, 0),
        };
        let room = session::Room {
            line: admission.line,
            per_line: admission.per_line,
            total: admission.total,
            others_in_line,
            others,
        };
        let opened = self.writes.open(&caller.session, room, Instant::now(), || {
            self.new_handler()
                .ok_or_else(|| Error::internal("the write session could not be made"))
        });
        match opened {
            Ok(id) => json_answer(StatusCode::OK, &json!({ "session": id })),
            Err(Ok(no_room)) => {
                let status = match no_room {
                    session::NoRoom::Line(_) => StatusCode::TOO_MANY_REQUESTS,
                    session::NoRoom::Server(_) => StatusCode::SERVICE_UNAVAILABLE,
                };
                api_error(status, &no_room.error())
            }
            Err(Err(error)) => api_error(status_of(error.code()), &error),
        }
    }
}

/// A write session is in a call while a request holds its handler or a tool call
/// still runs with its session (a blocking thread holds `shared`), even for a request
/// that is gone.
impl session::InCall for Handler {
    fn in_call(&self) -> bool {
        Arc::strong_count(&self.shared) > 1
    }
}

impl Api {
    /// The write sessions open now: of `line`, and in all. Hosted, MCP sessions count
    /// them against the same caps.
    pub(crate) fn write_sessions(&self, line: &str) -> (usize, usize) {
        self.writes.count(line, Instant::now())
    }

    /// A read route: `run` on a session of its own, opened for the caller with the
    /// config read for this request, on a blocking thread, once one of
    /// [`MAX_RUNNING_READ_ROUTES`] places is free. Counted among the server's calls, so
    /// a closing server waits for it.
    async fn read(
        &self,
        route: &'static str,
        run: ReadRoute,
        query: Option<String>,
        caller: ApiCaller,
    ) -> Response<Body> {
        let Some(running) = self.running.enter() else {
            return api_error(
                StatusCode::SERVICE_UNAVAILABLE,
                &Error::internal("the server is stopping; the request was not answered"),
            );
        };
        let Ok(place) = self.read_places.clone().acquire_owned().await else {
            return api_error(
                StatusCode::SERVICE_UNAVAILABLE,
                &Error::internal("the server is stopping; the request was not answered"),
            );
        };
        let root = self.root.clone();
        let outcome = tokio::task::spawn_blocking(move || {
            let _held = (running, place);
            catch_unwind(AssertUnwindSafe(|| {
                let mut root = root;
                root.config.people = caller.access.config().people.clone();
                root.config.agents = caller.access.config().agents.clone();
                let who = caller.access.caller().clone();
                let mut ctx = Ctx::open_as(root, Some(who), false)?;
                run(&mut ctx, query.as_deref())
            }))
            .unwrap_or_else(|_| Err(Error::internal(format!("GET /api/{route} panicked"))))
        })
        .await
        .unwrap_or_else(|join| {
            Err(Error::internal(format!(
                "GET /api/{route} did not finish: {join}"
            )))
        });
        // What the client reads names files under the root, not where the root is.
        match outcome.map_err(|e| super::without_root_paths(&self.root, e)) {
            Ok(answer) => json_answer(StatusCode::OK, &answer),
            Err(error) => api_error(status_of(error.code()), &error),
        }
    }

    /// `GET /api/session`.
    fn session(&self, caller: &ApiCaller) -> Response<Body> {
        let mut root = self.root.clone();
        root.config.people = caller.access.config().people.clone();
        root.config.agents = caller.access.config().agents.clone();
        let who = caller.access.caller();
        let ids = |vaults: Vec<crate::access::VaultId>| -> Vec<String> {
            vaults.iter().map(ToString::to_string).collect()
        };
        json_answer(
            StatusCode::OK,
            &json!({
                "api": API_VERSION,
                "server": {
                    "name": super::SERVER_NAME,
                    "version": env!("CARGO_PKG_VERSION"),
                },
                "mode": caller.mode.as_str(),
                "caller": {
                    "actor": who.actor().to_string(),
                    "chain": who.chain.to_strings(),
                    "identity_trust": who.trust,
                },
                "vaults": {
                    "read": ids(readable_vaults(&root, Some(who))),
                    "write": ids(writable_vaults(&root, Some(who))),
                },
                "tools": TOOL_NAMES,
            }),
        )
    }

    /// Runs one review-inbox call. With `write_session`, the call runs in that write
    /// session, as a tool call with `Exograph-Session` does; without it, in the
    /// credential's API session. A successful write ends the write session.
    pub(super) async fn run_triage<F>(
        &self,
        caller: &ApiCaller,
        write_session: Option<&str>,
        write: bool,
        recorded: Value,
        job: F,
    ) -> std::result::Result<Value, (StatusCode, Error)>
    where
        F: FnOnce(&mut Ctx) -> crate::error::Result<Value> + Send + 'static,
    {
        let (handler, turn) = match write_session {
            Some(id) => match self
                .writes
                .begin(id, &caller.session, write, Instant::now())
            {
                Ok((handler, turn)) => (handler, Some(turn)),
                Err(not_now) => {
                    let error = not_now.error();
                    return Err((status_of(error.code()), error));
                }
            },
            None => match self.session_handler(&caller.session) {
                Some(handler) => (handler, None),
                None => {
                    return Err((
                        StatusCode::SERVICE_UNAVAILABLE,
                        Error::refused(format!(
                            "the server has {MAX_API_SESSIONS} API sessions open, the most it \
                             keeps; try again later"
                        )),
                    ));
                }
            },
        };
        let client = Implementation::new(UI_CLIENT_NAME, env!("CARGO_PKG_VERSION"));
        let kind = super::server::JobKind {
            slot: if write { "note_append" } else { "read" },
            record_as: if write { "note_append" } else { "read" },
            write,
        };
        let outcome = handler
            .run_job(
                kind,
                recorded,
                Some(client),
                Some(caller.access.clone().for_ui()),
                job,
            )
            .await;
        if let Some(turn) = turn {
            turn.end(outcome.is_ok(), Instant::now());
        }
        drop(handler);
        outcome.map_err(|error| (status_of(error.code()), error))
    }

    /// The handler of API session `key`, made when it has none. `None` when
    /// [`MAX_API_SESSIONS`] are open and none has been idle for [`API_SESSION_IDLE`].
    fn session_handler(&self, key: &str) -> Option<Arc<Handler>> {
        let mut sessions = self
            .sessions
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let now = Instant::now();
        if let Some(session) = sessions.get_mut(key) {
            session.used = now;
            return Some(session.handler.clone());
        }
        if sessions.len() >= MAX_API_SESSIONS {
            // A session with a call in progress is in use, however long it has waited.
            sessions.retain(|_, s| {
                Arc::strong_count(&s.handler) > 1 || now.duration_since(s.used) < API_SESSION_IDLE
            });
            if sessions.len() >= MAX_API_SESSIONS {
                return None;
            }
        }
        let handler = self.new_handler()?;
        sessions.insert(
            key.to_string(),
            ApiSession {
                handler: handler.clone(),
                used: now,
            },
        );
        Some(handler)
    }

    /// A session of its own: its own read-set and write-log session, as an MCP session
    /// has. Opens no file: its catalog connection is opened by its first call, on that
    /// call's thread.
    fn new_handler(&self) -> Option<Arc<Handler>> {
        let ctx = Ctx::open_as(self.root.clone(), None, false).ok()?;
        Some(Arc::new(Handler {
            shared: Arc::new(Mutex::new(ctx)),
            root: self.root.clone(),
            tools: self.tools.clone(),
            signal: self.signal.clone(),
            running: self.running.clone(),
            base: Some(self.base.clone()),
            slots: self.slots.clone(),
            calls: Arc::new(SessionCalls::hosted()),
            announced: Arc::default(),
        }))
    }
}

/// The write session a request names, if it names one. A value that is not text is
/// answered as a session that is not open, as a tool call answers it.
pub(super) fn write_session_of<B>(
    request: &Request<B>,
) -> std::result::Result<Option<String>, Response<Body>> {
    match request.headers().get(session::SESSION_HEADER) {
        None => Ok(None),
        Some(value) => match value.to_str() {
            Ok(id) => Ok(Some(id.to_string())),
            Err(_) => Err(api_error(
                StatusCode::NOT_FOUND,
                &session::no_such_session(),
            )),
        },
    }
}

/// The HTTP status of a failed call with error `code` (contract 3.3); the body says
/// the code itself, which a client should read first.
pub fn status_of(code: &str) -> StatusCode {
    match code {
        "invalid_argument" => StatusCode::BAD_REQUEST,
        "invalid_line" => StatusCode::UNPROCESSABLE_ENTITY,
        "not_found" => StatusCode::NOT_FOUND,
        "ambiguous" | "stale_checksum" | "not_indexed" => StatusCode::CONFLICT,
        "cursor_expired" => StatusCode::GONE,
        "refused" => StatusCode::FORBIDDEN,
        _ => StatusCode::INTERNAL_SERVER_ERROR,
    }
}

/// Whether the request says its body is JSON: `application/json`, with or without
/// parameters such as `charset=utf-8`.
fn is_json<B>(request: &Request<B>) -> bool {
    request
        .headers()
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.split(';').next())
        .is_some_and(|media| media.trim().eq_ignore_ascii_case("application/json"))
}

/// A JSON answer of the API: never cached, never sniffed as anything else.
fn json_answer(status: StatusCode, body: &Value) -> Response<Body> {
    let mut response = json_response(status, body);
    let headers = response.headers_mut();
    headers.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    headers.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    response
}

/// The arguments of a call: the JSON body, or `{}` for an empty one. A body that says
/// it is over [`API_BODY_LIMIT`] (`declared`, its `Content-Length`) is refused before
/// any of it is read, and one that turns out to be over it, as a chunked body may, once
/// it passes the limit: `413`. A body that is not JSON is `400`.
async fn arguments_of<B>(body: B, declared: Option<u64>) -> Result<Value, Response<Body>>
where
    B: hyper::body::Body,
    B::Error: Into<Box<dyn std::error::Error + Send + Sync>>,
{
    let too_large = || {
        api_error(
            StatusCode::PAYLOAD_TOO_LARGE,
            &Error::invalid(
                "body",
                format!("the body could not be read, or is larger than {API_BODY_LIMIT} bytes"),
            ),
        )
    };
    if declared.is_some_and(|n| n > API_BODY_LIMIT as u64) {
        return Err(too_large());
    }
    let body = match Limited::new(body, API_BODY_LIMIT).collect().await {
        Ok(body) => body.to_bytes(),
        Err(_) => return Err(too_large()),
    };
    if body.iter().all(u8::is_ascii_whitespace) {
        return Ok(json!({}));
    }
    serde_json::from_slice(&body).map_err(|e| {
        api_error(
            StatusCode::BAD_REQUEST,
            &Error::invalid("arguments", format!("not valid JSON: {e}")),
        )
    })
}

/// `response` as the answer to `HEAD`: its status and headers, the length of the body
/// it would have sent, and no body.
async fn without_body(response: Response<Body>) -> Response<Body> {
    let (mut parts, body) = response.into_parts();
    let length = match body.collect().await {
        Ok(collected) => collected.to_bytes().len(),
        Err(never) => match never {},
    };
    parts
        .headers
        .insert(header::CONTENT_LENGTH, HeaderValue::from(length));
    Response::from_parts(
        parts,
        http_body_util::Empty::new()
            .map_err(|never| match never {})
            .boxed(),
    )
}

/// The heads a read route's cursor is checked against, as `links` checks its own: the
/// indexed head of every tracked ref and the commit each repository's edges were derived
/// from (a sync that moves them can change drift), and a digest of every note of the
/// readable vaults as the index holds it (vault, path, checksum). A cursor expires
/// (`cursor_expired`) once any of them changes, so an offset never lands in a list that
/// moved under it. Repository heads are the same for every caller, and the digest covers
/// readable vaults only, so the expiry says nothing of a vault the caller cannot read.
pub(super) fn index_heads(
    catalog: &rusqlite::Connection,
    readable: &[String],
) -> crate::error::Result<Vec<HeadKey>> {
    let mut heads = Vec::new();
    let mut stmt = catalog.prepare(
        "SELECT r.name, f.ref_name, f.indexed_head FROM repo_ref f
         JOIN repo r ON r.id = f.repo_id WHERE f.indexed_head IS NOT NULL",
    )?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        heads.push(HeadKey::new(
            row.get::<_, String>(0)?,
            row.get::<_, String>(1)?,
            row.get::<_, Oid>(2)?,
        ));
    }
    // A ref name cannot be empty, so these cannot be taken for a tracked ref.
    let mut stmt =
        catalog.prepare("SELECT name, derived_head FROM repo WHERE derived_head IS NOT NULL")?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        heads.push(HeadKey::new(
            row.get::<_, String>(0)?,
            "",
            row.get::<_, Oid>(1)?,
        ));
    }
    let mut text = Vec::new();
    let mut stmt =
        catalog.prepare("SELECT vault, path, checksum FROM note ORDER BY vault, path")?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        let vault: String = row.get(0)?;
        if !readable.contains(&vault) {
            continue;
        }
        text.extend_from_slice(vault.as_bytes());
        text.push(0);
        text.extend_from_slice(row.get::<_, String>(1)?.as_bytes());
        text.push(0);
        text.extend_from_slice(&row.get::<_, Vec<u8>>(2)?);
        text.push(b'\n');
    }
    // A repository id cannot be empty either.
    heads.extend(Oid::from_bytes(&sha256(&text)).map(|digest| HeadKey::new("", "vault", digest)));
    Ok(heads)
}

/// Shrinks a read route's answer that paging alone could not bring under
/// [`READ_ANSWER_LIMIT`]: halves the largest string or list in it, again and again, and
/// says `cut: true` (contract 3.2). A value under a key in `keep` (what the page and its
/// cursor are made of: the paged lists, ids, paths) is never shortened, though what a
/// kept list holds may be. `internal` when only kept values are left and the answer still
/// does not fit.
pub(super) fn fit(answer: &mut Value, keep: &[&str]) -> crate::error::Result<()> {
    while answer.to_string().len() > READ_ANSWER_LIMIT {
        if let Some(map) = answer.as_object_mut() {
            map.insert("cut".into(), Value::Bool(true));
        }
        let Some((pointer, _)) = largest(answer, keep, String::new()) else {
            return Err(Error::internal(format!(
                "the answer does not fit {READ_ANSWER_LIMIT} bytes"
            )));
        };
        match answer.pointer_mut(&pointer) {
            Some(Value::String(text)) => {
                let mut end = text.len() / 2;
                while !text.is_char_boundary(end) {
                    end -= 1;
                }
                text.truncate(end);
            }
            Some(Value::Array(items)) => items.truncate(items.len() / 2),
            _ => return Err(Error::internal("the answer could not be shortened")),
        }
    }
    Ok(())
}

/// The JSON pointer and size of the largest string or list in `value` that [`fit`] may
/// shorten: not empty, and not directly under a key in `keep`.
fn largest(value: &Value, keep: &[&str], at: String) -> Option<(String, usize)> {
    let mut best: Option<(String, usize)> = None;
    let mut consider = |found: Option<(String, usize)>| {
        if let Some(found) = found
            && best.as_ref().is_none_or(|b| found.1 > b.1)
        {
            best = Some(found);
        }
    };
    match value {
        Value::Object(map) => {
            for (key, inner) in map {
                let here = format!("{at}/{}", key.replace('~', "~0").replace('/', "~1"));
                let kept = keep.contains(&key.as_str());
                let size = match inner {
                    Value::String(text) => text.len(),
                    Value::Array(items) if !items.is_empty() => inner.to_string().len(),
                    _ => 0,
                };
                if !kept && size > 0 {
                    consider(Some((here.clone(), size)));
                }
                consider(largest(inner, keep, here));
            }
        }
        Value::Array(items) => {
            for (i, inner) in items.iter().enumerate() {
                consider(largest(inner, keep, format!("{at}/{i}")));
            }
        }
        _ => {}
    }
    best
}

/// The parameters of a read route's query string, percent-decoded. `invalid_argument`
/// for a parameter not in `allowed`, one given twice or empty, or text that does not
/// decode to UTF-8.
pub fn query_args(
    query: Option<&str>,
    allowed: &[&str],
) -> crate::error::Result<BTreeMap<String, String>> {
    let mut out = BTreeMap::new();
    for pair in query.unwrap_or("").split('&').filter(|p| !p.is_empty()) {
        let (key, value) = pair.split_once('=').unwrap_or((pair, ""));
        let key = percent_decode(key).ok_or_else(|| {
            Error::invalid("query", format!("{key:?} is not percent-encoded UTF-8"))
        })?;
        let value = percent_decode(value)
            .ok_or_else(|| Error::invalid(key.as_str(), "is not percent-encoded UTF-8"))?;
        if !allowed.contains(&key.as_str()) {
            return Err(Error::invalid(
                key.as_str(),
                format!(
                    "is not a parameter of this route; it takes {}",
                    allowed.join(", ")
                ),
            ));
        }
        if value.is_empty() {
            return Err(Error::invalid(
                key.as_str(),
                "is empty; leave it out instead",
            ));
        }
        if out.insert(key.clone(), value).is_some() {
            return Err(Error::invalid(key.as_str(), "is given more than once"));
        }
    }
    Ok(out)
}

/// `text` with `%XX` escapes and `+` (a space, in a query) decoded; `None` when an
/// escape is broken or the bytes are not UTF-8.
fn percent_decode(text: &str) -> Option<String> {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'%' => {
                let hex = std::str::from_utf8(bytes.get(i + 1..i + 3)?).ok()?;
                out.push(u8::from_str_radix(hex, 16).ok()?);
                i += 3;
            }
            b'+' => {
                out.push(b' ');
                i += 1;
            }
            byte => {
                out.push(byte);
                i += 1;
            }
        }
    }
    String::from_utf8(out).ok()
}

/// A failure of the API: `status`, and the error body of contract 3.3.
fn api_error(status: StatusCode, error: &Error) -> Response<Body> {
    json_answer(status, &error.to_json())
}

/// `405`, with the methods the route takes.
fn not_allowed(allow: &'static str) -> Response<Body> {
    let mut response = api_error(
        StatusCode::METHOD_NOT_ALLOWED,
        &Error::invalid("method", format!("this route takes {allow}")),
    );
    response
        .headers_mut()
        .insert(header::ALLOW, HeaderValue::from_static(allow));
    response
}

#[cfg(test)]
mod tests {
    use super::*;

    fn arguments(body: Vec<u8>, declared: Option<u64>) -> Result<Value, u16> {
        let body = http_body_util::Full::new(hyper::body::Bytes::from(body));
        tokio::runtime::Builder::new_current_thread()
            .build()
            .unwrap()
            .block_on(arguments_of(body, declared))
            .map_err(|refused| refused.status().as_u16())
    }

    #[test]
    fn a_body_is_its_arguments_within_the_limit_and_refused_past_it() {
        assert_eq!(arguments(b"".to_vec(), Some(0)), Ok(json!({})));
        assert_eq!(arguments(b" \n".to_vec(), None), Ok(json!({})));
        assert_eq!(
            arguments(br#"{"query":"x"}"#.to_vec(), None),
            Ok(json!({"query": "x"}))
        );
        assert_eq!(arguments(b"{not json".to_vec(), None), Err(400));
        // Declared too large: refused unread, whatever the body holds.
        let limit = API_BODY_LIMIT as u64;
        assert_eq!(arguments(b"{}".to_vec(), Some(limit + 1)), Err(413));
        // Not declared (a chunked body): cut off at the limit as it is read.
        let at_limit = format!("{{\"query\":\"{}\"}}", "a".repeat(API_BODY_LIMIT - 12));
        assert_eq!(at_limit.len(), API_BODY_LIMIT);
        assert!(arguments(at_limit.into_bytes(), None).is_ok());
        let past = vec![b' '; API_BODY_LIMIT + 1];
        assert_eq!(arguments(past, None), Err(413));
    }

    #[test]
    fn the_api_and_the_pages_split_every_path() {
        for api in ["/api", "/api/", "/api/search", "/api/session", "/api/x/y"] {
            assert!(is_api(api), "{api}");
            assert!(!is_page(api), "{api}");
        }
        for page in [
            "/",
            "/atlas",
            "/assets/index-abc.js",
            "/apis",
            "/mcpx",
            "/credentials",
        ] {
            assert!(is_page(page), "{page}");
            assert!(!is_api(page), "{page}");
        }
        for mcp in [
            "/mcp",
            "/mcp/",
            "/mcp/x",
            "/credential/exchange",
            "/credential",
        ] {
            assert!(!is_page(mcp), "{mcp}");
            assert!(!is_api(mcp), "{mcp}");
        }
    }

    #[test]
    fn fit_shortens_the_largest_value_it_may_and_keeps_the_rest() {
        let note = json!({ "path": "p".repeat(100), "title": "t".repeat(READ_ANSWER_LIMIT) });
        let mut answer = json!({
            "vaults": [{ "id": "org", "folders": [{ "path": "", "notes": [note] }],
                         "sources": vec![json!({ "path": "s.md", "title": "s" }); 30_000] }],
            "ticks": vec!["2026-01-01"; 10],
            "cursor": "c".repeat(64),
            "more": true,
        });
        let keep = ["vaults", "folders", "notes", "path", "id", "cursor"];
        fit(&mut answer, &keep).unwrap();
        assert!(answer.to_string().len() <= READ_ANSWER_LIMIT);
        assert_eq!(answer["cut"], true);
        assert_eq!(answer["cursor"], "c".repeat(64));
        assert_eq!(
            answer["ticks"].as_array().unwrap().len(),
            10,
            "small values stay"
        );
        let kept = &answer["vaults"][0]["folders"][0]["notes"][0];
        assert_eq!(kept["path"], "p".repeat(100));
        assert!(kept["title"].as_str().unwrap().len() <= READ_ANSWER_LIMIT / 2);

        // Only kept values left, and still too large: refused, not sent.
        let mut answer = json!({ "cursor": "c".repeat(READ_ANSWER_LIMIT) });
        assert_eq!(fit(&mut answer, &keep).unwrap_err().code(), "internal");
        let mut small = json!({ "title": "t" });
        fit(&mut small, &keep).unwrap();
        assert!(small.get("cut").is_none());
    }

    #[test]
    fn a_query_string_is_its_parameters_or_refused() {
        let allowed = ["vault", "as_of"];
        let args = query_args(Some("vault=team%2Fplatform&as_of=2026-01-02"), &allowed).unwrap();
        assert_eq!(args["vault"], "team/platform");
        assert_eq!(args["as_of"], "2026-01-02");
        assert!(query_args(None, &allowed).unwrap().is_empty());
        assert!(query_args(Some(""), &allowed).unwrap().is_empty());
        assert_eq!(
            query_args(Some("vault=a+b%20c"), &allowed).unwrap()["vault"],
            "a b c"
        );
        for bad in [
            "other=1",
            "vault=org&vault=org",
            "vault=",
            "vault",
            "vault=%zz",
            "vault=%e2%28",
            "vault=%4",
        ] {
            let error = query_args(Some(bad), &allowed).unwrap_err();
            assert_eq!(error.code(), "invalid_argument", "{bad}");
        }
    }

    #[test]
    fn every_error_code_has_a_status() {
        let codes = [
            ("invalid_argument", 400),
            ("invalid_line", 422),
            ("not_found", 404),
            ("not_indexed", 409),
            ("ambiguous", 409),
            ("stale_checksum", 409),
            ("cursor_expired", 410),
            ("refused", 403),
            ("internal", 500),
        ];
        for (code, status) in codes {
            assert_eq!(status_of(code).as_u16(), status, "{code}");
        }
    }

    #[test]
    fn a_body_is_json_only_when_it_says_so() {
        let with = |value: Option<&str>| {
            let mut builder = Request::builder();
            if let Some(value) = value {
                builder = builder.header(header::CONTENT_TYPE, value);
            }
            is_json(&builder.body(()).unwrap())
        };
        assert!(with(Some("application/json")));
        assert!(with(Some("Application/JSON; charset=utf-8")));
        assert!(!with(Some("text/plain")));
        assert!(!with(Some("application/x-www-form-urlencoded")));
        assert!(!with(Some("multipart/form-data; boundary=x")));
        assert!(!with(None));
    }
}
