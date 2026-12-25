//! The streamable-HTTP transport (contract 7.4), on `exo_http`: bearer tokens to
//! callers, `/mcp` with its sessions, and `/credential/exchange`. What the reference
//! does here with rmcp's `StreamableHttpService` and its own `route` is one
//! [`exo_http::Handler`], [`Hosted`]. See NOTES.md, "HTTP".
//!
//! Shared state is behind `std::sync::Mutex`, each lock held for a few lines and never
//! across a tool call, except the lock of a session's tools, which only the thread of the
//! session's running call takes ([`Live`]).

use std::collections::VecDeque;
use std::net::{IpAddr, SocketAddr};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use exo_access::{Caller, Credential, CredentialStore, RandomSource, credential, reach};
use exo_config::Config;
use exo_http::policy::{self, AllowedHost};
use exo_http::{Admission, Event, EventStream, Head, Next, Response};
use exo_json::{ObjectBuilder, Value};

use crate::error::ToolError;
use crate::http_checks::{self as checks, Answer};
use crate::jsonrpc::{
    self, DecodeError, INVALID_REQUEST, Incoming, Outgoing, PARSE_ERROR, Request, RequestId,
};
use crate::limits::{
    Attempts, CALLS_GRACE, EXCHANGE_BODY_LIMIT, FAILED_ATTEMPT_WINDOW, Lines, MAX_BODY,
    MAX_EXCHANGES_PER_WINDOW, MAX_FAILED_ATTEMPTS, MAX_FAILED_PER_SOURCE, MAX_LIVE_EXCHANGED,
    MAX_WAITING_CALLS, NoRoom, REFUSAL_FLOOR, SESSION_IDLE, SessionCaps, no_room, whole_seconds,
};
use crate::schema::Catalog;
use crate::serde_text;
use crate::session::{self, Begun, ServerInfo, Session, ToolCall, Tools};

pub const MCP_PATH: &str = "/mcp";
pub const EXCHANGE_PATH: &str = "/credential/exchange";
/// The reconnection time every event stream announces, in milliseconds.
pub const RETRY_MS: u64 = 3000;

/// What a request gets, with status 503, once the server is stopping.
const STOPPING: &str = "the server is stopping";

/// Session tools used over HTTP. Each call gets the access rules from its own
/// credential check, even when it waits for another call to finish.
pub trait HostedTools: Tools {
    fn refresh_access(&mut self, config: &Config);
}

/// What the transport needs from the server around it. One value serves every
/// connection, from many threads.
pub trait Host: Send + Sync + 'static {
    type Tools: HostedTools + Send + 'static;
    type Store: CredentialStore;
    type Random: RandomSource;

    /// The time, in Unix seconds.
    fn now(&self) -> i64;
    /// The credentials of the root.
    fn store(&self) -> Self::Store;
    fn random(&self) -> Self::Random;
    /// The config, read again for each request, so that an edit to
    /// `exograph.toml` holds from the next one. `Err` says why it cannot be read; the
    /// text goes to the log, never to a client.
    fn config(&self) -> Result<Config, String>;
    /// The tools of one new session.
    fn open(&self, config: Config) -> Self::Tools;
    /// Open UI write sessions in the given credential line and in total.
    /// Called under the MCP session lock, also held while a write session opens.
    fn write_sessions(&self, _line: &str) -> (usize, usize) {
        (0, 0)
    }
    /// One line for the operator's log.
    fn log(&self, _line: &str) {}
    /// An error text as a client may see it: the reference takes the root's path out.
    fn public_text(&self, text: &str) -> String {
        text.to_string()
    }
}

/// What a [`Hosted`] is set up with. [`Settings::contract`] gives the contract's.
#[derive(Clone, Debug)]
pub struct Settings {
    pub server: ServerInfo,
    /// The names a request's `Host` may give.
    pub hosts: Vec<AllowedHost>,
    pub caps: SessionCaps,
    pub session_idle: Duration,
    pub refusal_floor: Duration,
    pub failed_attempts: u32,
    pub failed_per_source: u32,
    pub exchanges_per_window: u32,
    pub live_exchanged: usize,
    pub window: Duration,
    pub max_body: usize,
}

impl Settings {
    /// Contract 7.4, for a server bound to `local` that also answers to `extra` names.
    pub fn contract(server: ServerInfo, local: IpAddr, extra: &[AllowedHost]) -> Settings {
        Settings {
            server,
            hosts: policy::hosts_served(local, extra),
            caps: SessionCaps::contract(),
            session_idle: SESSION_IDLE,
            refusal_floor: REFUSAL_FLOOR,
            failed_attempts: MAX_FAILED_ATTEMPTS,
            failed_per_source: MAX_FAILED_PER_SOURCE,
            exchanges_per_window: MAX_EXCHANGES_PER_WINDOW,
            live_exchanged: MAX_LIVE_EXCHANGED,
            window: FAILED_ATTEMPT_WINDOW,
            max_body: MAX_BODY,
        }
    }
}

/// Locks a mutex. Rattle's locks are never poisoned (a panic ends the process); under
/// cargo a poisoned lock still holds data every writer left whole, so it is used.
fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    match mutex.lock() {
        Ok(guard) => guard,
        Err(poisoned) => poisoned.into_inner(),
    }
}

// ---------------------------------------------------------------------------
// Sessions
// ---------------------------------------------------------------------------

/// What the requests of a session share, under one lock.
#[derive(Default)]
struct Signal {
    closed: bool,
    /// Request streams opened so far: the next one's number.
    streams: u64,
    /// The requests that are not answered yet, and the last answered ones, for a client
    /// that lost its stream and asks again with `Last-Event-ID`.
    asked: Vec<Arc<Asked>>,
    /// The client ended the session: it takes no more requests.
    deleted: bool,
    /// When a call last ended.
    last_call: Option<Instant>,
    /// Whether a call has its turn.
    running: bool,
    /// The calls behind it, in the order they came.
    waiting: VecDeque<Turn>,
}

impl Signal {
    /// Ends a request, with an answer or, for a cancelled one, without. The first end
    /// counts.
    fn end(&mut self, number: u64, answer: Option<String>) {
        let now = Instant::now();
        for asked in &self.asked {
            if asked.number == number {
                let mut part = lock(&asked.part);
                if part.ended.is_none() {
                    part.ended = Some(Ended { answer, at: now });
                    part.in_flight = None;
                }
                break;
            }
        }
        // A stream still reading an answer dropped here has its own hold on it.
        self.asked.retain(|asked| match &lock(&asked.part).ended {
            Some(ended) => now.saturating_duration_since(ended.at) < REPLAY_FOR,
            None => true,
        });
        loop {
            let mut ended_requests = 0usize;
            let mut oldest: Option<(usize, Instant)> = None;
            for (index, asked) in self.asked.iter().enumerate() {
                if let Some(ended) = &lock(&asked.part).ended {
                    ended_requests = ended_requests.saturating_add(1);
                    let older = match oldest {
                        Some((_, at)) => ended.at < at,
                        None => true,
                    };
                    if older {
                        oldest = Some((index, ended.at));
                    }
                }
            }
            match oldest {
                Some((index, _)) if ended_requests > REPLAY_KEEPS => {
                    self.asked.remove(index);
                }
                _ => break,
            }
        }
    }

    /// Whether a request of the session is not answered, or a call still runs.
    fn is_busy(&self) -> bool {
        self.running
            || self
                .asked
                .iter()
                .any(|asked| lock(&asked.part).ended.is_none())
    }
}

/// A request of a session: what its stream waits for.
struct Asked {
    /// The stream's number in the session.
    number: u64,
    id: RequestId,
    // Only an explicit cancellation withdraws a call from shared admission.
    // A lost stream or a deleted session still lets it run.
    cancelled: AtomicBool,
    part: Mutex<Part>,
}

struct Part {
    /// Which stream gets the answer: a resumed one takes the place of the one before.
    reader: u64,
    ended: Option<Ended>,
    /// For a stream that resumes it: a stop waits for that one's answer too. Until the
    /// request has ended.
    in_flight: Option<Arc<InFlight>>,
}

struct Ended {
    /// `None` for a request that was cancelled.
    answer: Option<String>,
    at: Instant,
}

/// A tool call that waits for its turn in its session.
struct Turn {
    asked: Arc<Asked>,
    call: ToolCall,
    caller: Caller,
    /// The config used to check this request before it joined the queue.
    config: Box<Config>,
    /// Shared with the call's stream, so that a stop waits for a call whose client is
    /// gone, and counts it once.
    _in_flight: Arc<InFlight>,
}

/// How long a finished stream's answer can be asked for again, as in rmcp.
pub const REPLAY_FOR: Duration = Duration::from_secs(60);
/// How many finished streams a session remembers: a full queue and the call before it.
/// rmcp has no such cap; an answer can be 256 KiB, so this one keeps a session's memory
/// bounded.
pub const REPLAY_KEEPS: usize = 33;

/// An SSE event id of rmcp's: `index`, or `index/stream`.
pub fn parse_event_id(text: &str) -> Option<(usize, Option<u64>)> {
    match text.split_once('/') {
        Some((index, stream)) => {
            let index = index.parse::<usize>().ok()?;
            let stream = stream.parse::<u64>().ok()?;
            Some((index, Some(stream)))
        }
        None => Some((text.parse::<usize>().ok()?, None)),
    }
}

/// One live session, shared by the table, by the streams that serve it and by the thread
/// of its running call.
///
/// Its calls run one at a time, each on a thread of its own: so a `ping` is answered
/// while one runs, a call that is cancelled ends its stream at once, and a call whose
/// client is gone runs all the same.
struct Live<T> {
    state: Mutex<Session>,
    /// Taken by the call whose turn it is, and by nothing else.
    tools: Mutex<T>,
    catalog: Arc<Catalog>,
    signal: Mutex<Signal>,
    changed: Condvar,
}

impl<T> Live<T> {
    fn close(&self) {
        lock(&self.signal).closed = true;
        self.changed.notify_all();
    }

    /// The client ended the session. The streams of its requests end without an answer,
    /// as nobody can ask for one any more; its calls keep their turns, as the reference's do.
    fn delete(&self) {
        {
            let mut signal = lock(&self.signal);
            signal.closed = true;
            signal.deleted = true;
            let numbers: Vec<u64> = signal.asked.iter().map(|asked| asked.number).collect();
            for number in numbers {
                signal.end(number, None);
            }
        }
        self.changed.notify_all();
    }

    /// The client cancelled its request `id` (`notifications/cancelled`): its stream ends
    /// without an answer, and a call that waits leaves the queue. One that runs is not
    /// interrupted.
    fn cancel(&self, id: &RequestId, gate: &Gate) {
        {
            let mut signal = lock(&self.signal);
            // Of requests with one id, which a client must not send, the last one counts.
            let number = match signal.asked.iter().rev().find(|asked| asked.id == *id) {
                Some(asked) if lock(&asked.part).ended.is_none() => {
                    if !gate.try_cancel(&asked.cancelled) {
                        return;
                    }
                    asked.number
                }
                _ => return,
            };
            signal.end(number, None);
            signal.waiting.retain(|turn| turn.asked.number != number);
        }
        self.changed.notify_all();
    }
}

/// The turn of one call. Dropping it answers the call and gives the turn to the next one.
/// A call can have no answer if it was cancelled, its tool panicked or no thread
/// could be started for it.
struct Running<T: HostedTools + Send + 'static> {
    live: Arc<Live<T>>,
    turn: Turn,
    answer: Option<Outgoing>,
}

impl<T: HostedTools + Send + 'static> Running<T> {
    fn run(&mut self) {
        let Turn {
            call,
            caller,
            config,
            asked,
            ..
        } = &self.turn;
        self.answer =
            lock(&self.live.tools).with_http_admission(&call.name, &asked.cancelled, |tools| {
                tools.refresh_access(config);
                let client = call.announce(&mut lock(&self.live.state));
                call.run(client.as_ref(), Some(caller), tools)
            });
    }
}

impl<T: HostedTools + Send + 'static> Drop for Running<T> {
    fn drop(&mut self) {
        let answer = match self.answer.take() {
            Some(answer) => answer,
            None => self
                .turn
                .call
                .answer(Err(ToolError::internal("the call did not finish"))),
        };
        next_turn(&self.live, self.turn.asked.number, &answer);
    }
}

/// Ends the call `number`, which had its turn, and gives the turn to the first waiting
/// one, on a thread of its own; without one, the session is idle. Under one lock, so a
/// client that has read an answer finds its place in the queue free.
fn next_turn<T: HostedTools + Send + 'static>(live: &Arc<Live<T>>, number: u64, answer: &Outgoing) {
    let next = {
        let mut signal = lock(&live.signal);
        signal.end(number, Some(answer.to_json()));
        signal.last_call = Some(Instant::now());
        let next = signal.waiting.pop_front();
        signal.running = next.is_some();
        next
    };
    live.changed.notify_all();
    if let Some(turn) = next {
        start(live, turn);
    }
}

/// Runs the call whose turn it is on a thread of its own.
fn start<T: HostedTools + Send + 'static>(live: &Arc<Live<T>>, turn: Turn) {
    let mut running = Running {
        live: live.clone(),
        turn,
        answer: None,
    };
    // A thread that cannot be started drops the closure, and `running` with it.
    let _ = std::thread::Builder::new()
        .name("exograph-call".to_string())
        .spawn(move || running.run());
}

struct Entry<T> {
    id: String,
    /// The credential the session was opened with; no other may use it.
    credential: String,
    /// The issued credential at the top of that one's line.
    line: String,
    last_seen: Instant,
    /// The client ended it. It keeps its place among the sessions until its calls are
    /// over, so that ending sessions does not make room for ever more calls.
    deleted: bool,
    live: Arc<Live<T>>,
}

/// Requests in flight on the whole server, for a stop that waits for them.
#[derive(Default)]
struct Gate {
    passing: Mutex<Passing>,
    idle: Condvar,
}

impl Gate {
    // A cancellation POST may itself have entered before shutdown. Decide
    // when it reaches the call, under the same lock that closes admission.
    // Release that lock before ending the stream can drop an InFlight.
    fn try_cancel(&self, cancelled: &AtomicBool) -> bool {
        let passing = lock(&self.passing);
        if passing.closed {
            return false;
        }
        cancelled.store(true, Ordering::Release);
        true
    }

    fn close(&self, stopping: &AtomicBool) {
        let mut passing = lock(&self.passing);
        passing.closed = true;
        stopping.store(true, Ordering::SeqCst);
    }
}

#[cfg(test)]
#[test]
fn an_in_flight_cancel_must_reach_the_call_before_shutdown() {
    let gate = Arc::new(Gate::default());
    let _notification = InFlight::enter(&gate, false).unwrap();
    let early = AtomicBool::new(false);
    let late = AtomicBool::new(false);
    assert!(gate.try_cancel(&early));
    gate.close(&AtomicBool::new(false));
    assert!(!gate.try_cancel(&late));
    assert!(early.load(Ordering::Acquire));
    assert!(!late.load(Ordering::Acquire));
}

#[derive(Default)]
struct Passing {
    in_flight: usize,
    /// How many of them are tool calls: what a stop says it waits for.
    calls: usize,
    /// Set when the server stops: no request is counted, or served, after it. It is
    /// under the lock of the count, so none slips in behind a stop that saw 0.
    closed: bool,
}

/// One request in flight, from when it is handled; gives its place back when dropped.
/// The stream that answers a request holds it until its end is written, but for the one
/// that answers `initialize`.
struct InFlight {
    gate: Arc<Gate>,
    is_call: bool,
}

impl InFlight {
    /// `None` once the server is stopping.
    fn enter(gate: &Arc<Gate>, is_call: bool) -> Option<InFlight> {
        let mut passing = lock(&gate.passing);
        if passing.closed {
            return None;
        }
        passing.in_flight = passing.in_flight.saturating_add(1);
        if is_call {
            passing.calls = passing.calls.saturating_add(1);
        }
        Some(InFlight {
            gate: gate.clone(),
            is_call,
        })
    }
}

impl Drop for InFlight {
    fn drop(&mut self) {
        let mut passing = lock(&self.gate.passing);
        passing.in_flight = passing.in_flight.saturating_sub(1);
        if self.is_call {
            passing.calls = passing.calls.saturating_sub(1);
        }
        if passing.in_flight == 0 {
            self.gate.idle.notify_all();
        }
    }
}

enum Kind<T> {
    /// Events already made, last first.
    Fixed(Vec<Event>),
    /// The priming event, then the answer of a request when there is one: with `answer`
    /// false, only the wait for it.
    Answer {
        priming: Option<Event>,
        answer: bool,
        asked: Arc<Asked>,
        reader: u64,
        live: Arc<Live<T>>,
    },
    /// The standing `GET` stream: a priming event, then nothing until the session ends.
    Standing {
        priming: Option<Event>,
        live: Arc<Live<T>>,
    },
}

/// The event stream of one response.
pub struct Stream<T: Tools> {
    kind: Kind<T>,
    /// The request the stream answers. The transport drops a stream when it has written
    /// its end, so a stopping server waits for the answer to be written too.
    _in_flight: Option<Arc<InFlight>>,
}

pub(crate) fn priming(id: &str) -> Event {
    Event {
        comment: None,
        event: None,
        data: Some(String::new()),
        id: Some(id.to_string()),
        retry: Some(RETRY_MS),
    }
}

fn answer_event(text: &str, number: u64) -> Event {
    Event {
        comment: None,
        event: None,
        data: Some(text.to_string()),
        id: Some(format!("1/{number}")),
        retry: None,
    }
}

fn fixed<T: Tools>(mut events: Vec<Event>) -> Stream<T> {
    events.reverse();
    Stream {
        kind: Kind::Fixed(events),
        _in_flight: None,
    }
}

/// Puts a request to its session: a tool call into the queue, or straight to its turn;
/// any other is answered now. The stream that gives the answer, or `None` when the session
/// has just been deleted.
fn ask<T: HostedTools + Send + 'static>(
    live: &Arc<Live<T>>,
    request: Request,
    caller: Caller,
    config: Box<Config>,
    in_flight: InFlight,
) -> Option<Stream<T>> {
    let in_flight = Arc::new(in_flight);
    let id = request.id.clone();
    let begun = {
        let mut state = lock(&live.state);
        let (next, call, answer) =
            match session::begin(state.clone(), Incoming::Request(request), &live.catalog) {
                Begun::Done(step) => (step.state, None, step.out.into_iter().next()),
                Begun::Call(next, call) => (next, Some(call), None),
            };
        *state = next;
        (call, answer)
    };
    let (call, mut answer) = begun;
    let mut first = None;
    let mut queued = false;
    let asked = {
        let mut signal = lock(&live.signal);
        if signal.deleted {
            return None;
        }
        let number = signal.streams;
        signal.streams = signal.streams.saturating_add(1);
        let asked = Arc::new(Asked {
            number,
            id,
            cancelled: AtomicBool::new(false),
            part: Mutex::new(Part {
                reader: 0,
                ended: None,
                in_flight: Some(in_flight.clone()),
            }),
        });
        signal.asked.push(asked.clone());
        match call {
            Some(call) if signal.running && signal.waiting.len() >= MAX_WAITING_CALLS => {
                answer = Some(call.answer(Err(session_busy())));
            }
            Some(call) => {
                let turn = Turn {
                    asked: asked.clone(),
                    call,
                    caller,
                    config,
                    _in_flight: in_flight.clone(),
                };
                if signal.running {
                    signal.waiting.push_back(turn);
                } else {
                    signal.running = true;
                    first = Some(turn);
                }
                queued = true;
            }
            None => {}
        }
        if !queued {
            signal.end(number, answer.map(|answer| answer.to_json()));
        }
        asked
    };
    if let Some(turn) = first {
        start(live, turn);
    }
    let priming = Some(priming(&format!("0/{}", asked.number)));
    let kind = Kind::Answer {
        priming,
        answer: true,
        asked,
        reader: 0,
        live: live.clone(),
    };
    Some(Stream {
        kind,
        _in_flight: Some(in_flight),
    })
}

/// The answer to a call of a session that has [`MAX_WAITING_CALLS`] waiting already.
fn session_busy() -> ToolError {
    ToolError::refused(&format!(
        "this session already has {MAX_WAITING_CALLS} tool calls waiting behind the one running; send this call again once one of them has been answered"
    ))
}

/// The stream of request `number` again, from its event `index` on: it takes the place of
/// the stream that waits for the answer now. `None` when the request is not kept.
fn resumed<T: Tools>(live: &Arc<Live<T>>, index: usize, number: u64) -> Option<Stream<T>> {
    let (asked, reader, in_flight) = {
        let signal = lock(&live.signal);
        let asked = signal
            .asked
            .iter()
            .find(|asked| asked.number == number)?
            .clone();
        let mut part = lock(&asked.part);
        match &part.ended {
            Some(ended) if ended.at.elapsed() >= REPLAY_FOR => return None,
            Some(_) => {}
            None => part.reader = part.reader.saturating_add(1),
        }
        let (reader, in_flight) = (part.reader, part.in_flight.clone());
        drop(part);
        (asked, reader, in_flight)
    };
    live.changed.notify_all();
    let first = if index == 0 {
        Some(priming(&format!("0/{number}")))
    } else {
        None
    };
    let kind = Kind::Answer {
        priming: first,
        answer: index <= 1,
        asked,
        reader,
        live: live.clone(),
    };
    Some(Stream {
        kind,
        _in_flight: in_flight,
    })
}

/// The standing `GET` stream. It is no request in flight: a stop ends it.
fn standing<T: Tools>(priming: Option<Event>, live: Arc<Live<T>>) -> Stream<T> {
    Stream {
        kind: Kind::Standing { priming, live },
        _in_flight: None,
    }
}

impl<T: Tools> EventStream for Stream<T> {
    fn next(&mut self, wait: Duration) -> Next {
        match &mut self.kind {
            Kind::Fixed(events) => match events.pop() {
                Some(event) => Next::Event(event),
                None => Next::End,
            },
            Kind::Answer {
                priming,
                answer,
                asked,
                reader,
                live,
            } => {
                if let Some(event) = priming.take() {
                    return Next::Event(event);
                }
                let started = Instant::now();
                let mut signal = lock(&live.signal);
                loop {
                    {
                        let part = lock(&asked.part);
                        if part.reader != *reader {
                            return Next::End;
                        }
                        if let Some(ended) = &part.ended {
                            return match &ended.answer {
                                Some(text) if *answer => {
                                    *answer = false;
                                    Next::Event(answer_event(text, asked.number))
                                }
                                _ => Next::End,
                            };
                        }
                    }
                    // Other requests of the session wake it too.
                    let left = wait.saturating_sub(started.elapsed());
                    if left.is_zero() {
                        return Next::Idle;
                    }
                    signal = match live.changed.wait_timeout(signal, left) {
                        Ok((signal, _)) => signal,
                        Err(poisoned) => poisoned.into_inner().0,
                    };
                }
            }
            Kind::Standing { priming, live } => {
                if let Some(event) = priming.take() {
                    return Next::Event(event);
                }
                let signal = lock(&live.signal);
                if signal.closed {
                    return Next::End;
                }
                let closed = match live.changed.wait_timeout(signal, wait) {
                    Ok((signal, _)) => signal.closed,
                    Err(poisoned) => poisoned.into_inner().0.closed,
                };
                if closed { Next::End } else { Next::Idle }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// The handler
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Route {
    Mcp,
    Exchange,
}

/// What `admit` learned from a request's head.
pub struct Ticket {
    route: Route,
    credential: Credential,
    /// The issued credential at the top of the caller's line.
    top: String,
    config: Box<Config>,
    now: i64,
}

/// The hosted MCP server: an [`exo_http::Handler`].
pub struct Hosted<H: Host> {
    host: H,
    settings: Settings,
    attempts: Mutex<Attempts>,
    by_source: Mutex<Attempts>,
    exchanges: Mutex<Attempts>,
    lines: Mutex<Lines>,
    sessions: Mutex<Vec<Entry<H::Tools>>>,
    stopping: AtomicBool,
    gate: Arc<Gate>,
}

type Answered<H> = Response<Stream<<H as Host>::Tools>>;

fn plain<S>(status: u16, body: &str) -> Response<S> {
    Response::new(status).body(body.as_bytes().to_vec())
}

fn json<S>(status: u16, body: &Value) -> Response<S> {
    Response::json(status, exo_json::to_vec(body))
}

fn error_json<S>(status: u16, error: &ToolError) -> Response<S> {
    json(status, &error.to_json())
}

fn answer<S>(answer: Answer) -> Response<S> {
    match answer {
        Answer::Plain {
            status,
            body,
            allow,
        } => {
            let response = plain(status, &body);
            match allow {
                Some(methods) => response.header("allow", methods),
                None => response,
            }
        }
        Answer::Rpc { status, message } => Response::json(status, message.to_json().into_bytes()),
    }
}

/// `429` with `Retry-After`.
fn later<S>(seconds: u64, message: &str) -> Response<S> {
    error_json(429, &ToolError::refused(message)).header("retry-after", &seconds.to_string())
}

/// A version-4 UUID from sixteen random bytes, as rmcp names its sessions.
pub fn uuid_v4(mut bytes: [u8; 16]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    if let Some(byte) = bytes.get_mut(6) {
        *byte = (*byte & 0x0f) | 0x40;
    }
    if let Some(byte) = bytes.get_mut(8) {
        *byte = (*byte & 0x3f) | 0x80;
    }
    let mut text = String::with_capacity(36);
    for (i, byte) in bytes.iter().enumerate() {
        if i == 4 || i == 6 || i == 8 || i == 10 {
            text.push('-');
        }
        for nibble in [byte >> 4, byte & 0x0f] {
            if let Some(digit) = HEX.get(usize::from(nibble)) {
                text.push(char::from(*digit));
            }
        }
    }
    text
}

/// The agent a `POST /credential/exchange` body asks for: `{"agent": "<name>"}` and
/// nothing else. `Err` is the reason in serde's words, with `serde_json`'s line and
/// column, since the reference puts its error into the answer.
pub fn exchange_agent(body: &[u8]) -> Result<String, String> {
    if let Err(error) = exo_json::parse_bytes(body) {
        return Err(match serde_text::error_text(body) {
            Some(text) => text,
            None => error.to_string(),
        });
    }
    // The body is JSON from here on, so every skip below finds what it looks for.
    let at = jsonrpc::skip_space(body, 0);
    match body.get(at) {
        Some(b'{') => exchange_object(body, at),
        // serde reads a struct from a sequence of its fields too.
        Some(b'[') => {
            let first = jsonrpc::skip_space(body, at.saturating_add(1));
            if body.get(first) == Some(&b']') {
                return Err(serde_text::located(
                    body,
                    "invalid length 0, expected struct Exchange with 1 element",
                    first.saturating_add(1),
                ));
            }
            let agent = exchange_string(body, first)?;
            let end = jsonrpc::skip_value(body, first).unwrap_or(body.len());
            let next = jsonrpc::skip_space(body, end);
            if body.get(next) != Some(&b',') {
                return Ok(agent);
            }
            let after = jsonrpc::skip_space(body, next.saturating_add(1));
            let what = if body.get(after) == Some(&b']') {
                "trailing comma"
            } else {
                "trailing characters"
            };
            Err(serde_text::located(body, what, after.saturating_add(1)))
        }
        _ => Err(unexpected(body, at, "struct Exchange")),
    }
}

/// `invalid type: ..., expected ...` for the value at `at`, placed where serde_json
/// stops: after a scalar, before an array or object.
fn unexpected(body: &[u8], at: usize, expected: &str) -> String {
    let end = jsonrpc::skip_value(body, at).unwrap_or(body.len());
    let token = body.get(at..end).unwrap_or(&[]);
    let (found, upto) = match exo_json::parse_bytes(token) {
        Ok(Value::Null) => ("null".to_string(), end),
        Ok(Value::Bool(b)) => (format!("boolean `{b}`"), end),
        Ok(Value::Number(n)) => {
            if n.is_f64() {
                (format!("floating point `{n}`"), end)
            } else {
                (format!("integer `{n}`"), end)
            }
        }
        Ok(Value::String(s)) => (format!("string {s:?}"), end),
        Ok(Value::Array(_)) => ("sequence".to_string(), at),
        Ok(Value::Object(_)) | Err(_) => ("map".to_string(), at),
    };
    serde_text::located(
        body,
        &format!("invalid type: {found}, expected {expected}"),
        upto,
    )
}

/// The string at `at`, or serde's refusal of what is there instead.
fn exchange_string(body: &[u8], at: usize) -> Result<String, String> {
    let end = jsonrpc::skip_value(body, at).unwrap_or(body.len());
    match exo_json::parse_bytes(body.get(at..end).unwrap_or(&[])) {
        Ok(Value::String(text)) => Ok(text),
        _ => Err(unexpected(body, at, "a string")),
    }
}

fn exchange_object(body: &[u8], open: usize) -> Result<String, String> {
    let mut agent: Option<String> = None;
    let mut at = jsonrpc::skip_space(body, open.saturating_add(1));
    loop {
        if body.get(at) == Some(&b'}') {
            return match agent {
                Some(agent) => Ok(agent),
                None => Err(serde_text::located(
                    body,
                    "missing field `agent`",
                    at.saturating_add(1),
                )),
            };
        }
        let key_end = jsonrpc::skip_string(body, at).unwrap_or(body.len());
        let key = match exo_json::parse_bytes(body.get(at..key_end).unwrap_or(&[])) {
            Ok(Value::String(key)) => key,
            _ => String::new(),
        };
        if key != "agent" {
            return Err(serde_text::located(
                body,
                &format!("unknown field `{key}`, expected `agent`"),
                key_end,
            ));
        }
        if agent.is_some() {
            return Err(serde_text::located(
                body,
                "duplicate field `agent`",
                key_end,
            ));
        }
        let colon = jsonrpc::skip_space(body, key_end);
        let value = jsonrpc::skip_space(body, colon.saturating_add(1));
        agent = Some(exchange_string(body, value)?);
        let end = jsonrpc::skip_value(body, value).unwrap_or(body.len());
        at = jsonrpc::skip_space(body, end);
        if body.get(at) == Some(&b',') {
            at = jsonrpc::skip_space(body, at.saturating_add(1));
        } else if body.get(at) != Some(&b'}') {
            return Err(serde_text::located(
                body,
                "expected `,` or `}`",
                at.saturating_add(1),
            ));
        }
    }
}

impl<H: Host> Hosted<H> {
    pub fn new(host: H, settings: Settings) -> Hosted<H> {
        let hosted = Hosted {
            attempts: Mutex::new(Attempts::with(
                settings.failed_attempts,
                settings.window,
                crate::limits::MAX_COUNTED_IDS,
            )),
            by_source: Mutex::new(Attempts::with(
                settings.failed_per_source,
                settings.window,
                crate::limits::MAX_COUNTED_IDS,
            )),
            exchanges: Mutex::new(Attempts::with(
                settings.exchanges_per_window,
                settings.window,
                crate::limits::MAX_COUNTED_IDS,
            )),
            lines: Mutex::new(Lines::with_limit(settings.live_exchanged)),
            sessions: Mutex::new(Vec::new()),
            stopping: AtomicBool::new(false),
            gate: Arc::new(Gate::default()),
            host,
            settings,
        };
        hosted.recount();
        hosted
    }

    pub fn hosts(&self) -> &[AllowedHost] {
        &self.settings.hosts
    }

    pub fn host(&self) -> &H {
        &self.host
    }

    /// Counts the live exchanged credentials of the store again: at start, and after
    /// each prune, so that a credential removed by hand frees its place.
    pub fn recount(&self) {
        let now = self.host.now();
        let all = match credential::list(&self.host.store()) {
            Ok(all) => all,
            Err(_) => return,
        };
        let mut lines = lock(&self.lines);
        lines.clear();
        for one in &all {
            if let (Some(_), Some(expires)) = (&one.parent, one.expires)
                && let Some(top) = credential::line_top(&all, one, now)
            {
                lines.note(top, expires);
            }
        }
    }

    /// Removes the exchanged credentials that are over (the reference does this every
    /// ten minutes) and counts again. Gives how many were removed.
    pub fn prune(&self) -> usize {
        let mut store = self.host.store();
        let removed = credential::prune(&mut store, self.host.now()).unwrap_or_default();
        self.recount();
        removed
    }

    /// How many sessions are open.
    pub fn session_count(&self) -> usize {
        lock(&self.sessions).len()
    }

    /// From now on every request is answered `503`, and standing streams end.
    pub fn begin_stop(&self) {
        self.gate.close(&self.stopping);
        for entry in lock(&self.sessions).iter() {
            entry.live.close();
        }
    }

    /// Waits until no request is in flight, at most `grace`. True when none is left.
    pub fn wait_idle(&self, grace: Duration) -> bool {
        let started = Instant::now();
        let mut passing = lock(&self.gate.passing);
        loop {
            if passing.in_flight == 0 {
                return true;
            }
            let left = grace.saturating_sub(started.elapsed());
            if left.is_zero() {
                return false;
            }
            passing = match self.gate.idle.wait_timeout(passing, left) {
                Ok((passing, _)) => passing,
                Err(poisoned) => poisoned.into_inner().0,
            };
        }
    }

    /// Stops as the reference does: refuse new requests, wait for the calls in flight
    /// for [`CALLS_GRACE`], then end the accept loop. True when every request counted
    /// was over in time.
    pub fn shutdown(&self, stopper: &exo_http::Stopper) -> bool {
        self.shutdown_within(stopper, CALLS_GRACE)
    }

    /// [`Hosted::shutdown`] with another grace.
    pub fn shutdown_within(&self, stopper: &exo_http::Stopper, grace: Duration) -> bool {
        self.begin_stop();
        let running = lock(&self.gate.passing).calls;
        if running > 0 {
            self.host.log(&format!(
                "waiting up to {} seconds for {running} running tool call(s) to finish",
                grace.as_secs()
            ));
        }
        let finished = self.wait_idle(grace);
        let left = lock(&self.gate.passing).calls;
        if left > 0 {
            self.host.log(&format!(
                "{left} tool call(s) still running; a write among them that has not begun will not be made"
            ));
        }
        stopper.stop();
        finished
    }

    fn sleep_to_floor(&self, started: Instant) {
        let left = self
            .settings
            .refusal_floor
            .saturating_sub(started.elapsed());
        if !left.is_zero() {
            std::thread::sleep(left);
        }
    }

    /// Refuses a request whose token was not accepted: counts it, waits out the floor,
    /// and answers `429` when the key was already locked, else `401`.
    fn refuse<S>(
        &self,
        source: Option<&str>,
        presented: Option<&str>,
        locked: Option<Duration>,
        started: Instant,
    ) -> Response<S> {
        let seconds = self.settings.window.as_secs();
        if let Some(source) = source
            && lock(&self.by_source).failed(source, started)
        {
            self.host.log(&format!(
                "{source}: {} refused tokens; refusing it for {seconds} seconds",
                self.settings.failed_per_source
            ));
        }
        if let Some(key) = presented
            && lock(&self.attempts).failed(key, started)
        {
            self.host.log(&format!(
                "{key}: {} refused tokens for this source and credential id; refusing them for {seconds} seconds",
                self.settings.failed_attempts
            ));
        }
        self.sleep_to_floor(started);
        match locked {
            Some(wait) => {
                let seconds = whole_seconds(wait.saturating_sub(started.elapsed()));
                later(
                    seconds,
                    &format!(
                        "too many failed attempts with this credential; try again in {seconds} seconds"
                    ),
                )
            }
            None => error_json(401, &ToolError::refused("unauthorized"))
                .header("www-authenticate", "Bearer"),
        }
    }

    /// Closes the sessions that have had no request for too long and no call running.
    fn sweep(&self, sessions: &mut Vec<Entry<H::Tools>>, now: Instant) {
        let idle = self.settings.session_idle;
        sessions.retain(|entry| {
            let signal = lock(&entry.live.signal);
            // The end of a call counts as use: its client may still ask for the answer.
            let last = match signal.last_call {
                Some(ended) if ended > entry.last_seen => ended,
                _ => entry.last_seen,
            };
            let quiet = entry.deleted || now.saturating_duration_since(last) >= idle;
            let over = quiet && !signal.is_busy();
            drop(signal);
            if over {
                entry.live.close();
                return false;
            }
            true
        });
    }

    /// The session `id` when `credential` opened it; marks it as just used.
    fn session_of(&self, id: &str, credential: &str) -> Option<Arc<Live<H::Tools>>> {
        let now = Instant::now();
        let mut sessions = lock(&self.sessions);
        self.sweep(&mut sessions, now);
        for entry in sessions.iter_mut() {
            if entry.id == id && !entry.deleted {
                if entry.credential != credential {
                    return None;
                }
                entry.last_seen = now;
                return Some(entry.live.clone());
            }
        }
        None
    }

    /// Common authentication and failed-attempt budget of the hosted transports.
    /// The caller still has to check Host and the Origin policy of its route.
    pub fn authenticate<S>(
        &self,
        head: &Head,
        peer: SocketAddr,
    ) -> Result<(Credential, String, Box<Config>, i64), Response<S>> {
        if self.stopping.load(Ordering::SeqCst) {
            return Err(Response::text(503, STOPPING));
        }
        let started = Instant::now();
        let now = self.host.now();
        let source = policy::source_of(peer.ip()).name();
        let token = policy::bearer(head);
        let presented = token
            .and_then(exo_access::token::token_id)
            .map(|id| format!("{source} {id}"));
        let mut locked = None;
        if token.is_some() {
            locked = lock(&self.by_source).blocked(&source, started);
            if locked.is_none()
                && let Some(key) = &presented
            {
                locked = lock(&self.attempts).blocked(key, started);
            }
        }
        let checked = match token {
            Some(token) => credential::authenticate_line(&self.host.store(), token, now),
            None => None,
        };
        let Some((credential, top)) = checked else {
            let source = if token.is_some() {
                Some(source.as_str())
            } else {
                None
            };
            return Err(self.refuse(source, presented.as_deref(), locked, started));
        };
        let config = match self.host.config() {
            Ok(config) => Box::new(config),
            Err(why) => {
                self.host.log(&format!(
                    "cannot read exograph.toml, refusing requests: {why}"
                ));
                return Err(error_json(
                    503,
                    &ToolError::internal("the server's config cannot be read"),
                ));
            }
        };
        if reach(&config.org, &credential.chain).is_err() {
            return Err(self.refuse(Some(&source), presented.as_deref(), locked, started));
        }
        if let Some(key) = &presented {
            lock(&self.attempts).succeeded(key);
        }
        Ok((credential, top, config, now))
    }

    /// The Inspector also checks this before serving static assets.
    pub fn is_stopping(&self) -> bool {
        self.stopping.load(Ordering::SeqCst)
    }

    /// Count an API call in the same shutdown grace period as MCP.
    pub fn during_call<S>(&self, run: impl FnOnce() -> Response<S>) -> Response<S> {
        let Some(_call) = InFlight::enter(&self.gate, true) else {
            return Response::text(503, STOPPING);
        };
        run()
    }

    /// The same admission lock for both ways to acquire a session slot.
    pub fn open_write_session<T>(&self, line: &str, open: impl FnOnce() -> T) -> Result<T, NoRoom> {
        let mut sessions = lock(&self.sessions);
        self.sweep(&mut sessions, Instant::now());
        match self.full(&sessions, line) {
            Some(reason) => Err(reason),
            None => Ok(open()),
        }
    }

    fn full(&self, sessions: &[Entry<H::Tools>], line: &str) -> Option<NoRoom> {
        let mine = sessions.iter().filter(|entry| entry.line == line).count();
        let (writes, total) = self.host.write_sessions(line);
        no_room(mine + writes, sessions.len() + total, self.settings.caps)
    }

    fn room_refusal<S>(&self, sessions: &[Entry<H::Tools>], line: &str) -> Option<Response<S>> {
        let refusal = self.full(sessions, line)?;
        Some(error_json(
            refusal.status(),
            &ToolError::refused(&refusal.message()),
        ))
    }

    fn admit_mcp(&self, head: &Head, ticket: Ticket) -> Admission<Ticket, Stream<H::Tools>> {
        let session = checks::session_header(head);
        let mut live = None;
        if let Some(id) = session {
            live = self.session_of(id, &ticket.credential.id);
            if live.is_none() {
                return Admission::Reject(Response::text(404, "Not Found: Session not found\n"));
            }
        }
        if session.is_none() && head.method == "POST" {
            let mut sessions = lock(&self.sessions);
            self.sweep(&mut sessions, Instant::now());
            if let Some(refused) = self.room_refusal(&sessions, &ticket.top) {
                return Admission::Reject(refused);
            }
        }
        match head.method.as_str() {
            "POST" => {
                let (accepts_json, accepts_events) = checks::accepts(head);
                if !accepts_json || !accepts_events {
                    return Admission::Reject(plain(
                        406,
                        "Not Acceptable: Client must accept both application/json and text/event-stream",
                    ));
                }
                if !checks::content_type_is_json(head) {
                    return Admission::Reject(plain(
                        415,
                        "Unsupported Media Type: Content-Type must be application/json",
                    ));
                }
                Admission::Accept {
                    ticket,
                    max_body: self.settings.max_body,
                }
            }
            "GET" => Admission::Reject(match self.get(head, live) {
                Ok(response) => response,
                Err(refusal) => answer(refusal),
            }),
            "DELETE" => Admission::Reject(match self.delete(head, session, live) {
                Ok(response) => response,
                Err(refusal) => answer(refusal),
            }),
            _ => Admission::Reject(answer(checks::method_not_allowed())),
        }
    }

    /// `GET /mcp`: the standing stream of a session.
    fn get(&self, head: &Head, live: Option<Arc<Live<H::Tools>>>) -> Result<Answered<H>, Answer> {
        let (_, accepts_events) = checks::accepts(head);
        if !accepts_events {
            return Err(Answer::plain(
                406,
                "Not Acceptable: Client must accept text/event-stream",
            ));
        }
        if !checks::is_legacy_request(None, head)? {
            return Err(checks::post_only());
        }
        let Some(live) = live else {
            return Err(checks::session_id_required());
        };
        let Some(last) = head.headers.get_str(checks::LAST_EVENT_ID_HEADER) else {
            return Ok(Response::events(standing(Some(priming("0")), live)));
        };
        match parse_event_id(last) {
            // The standing stream again; it has sent nothing but its first event.
            Some((_, None)) => Ok(Response::events(standing(None, live))),
            // A request's stream: what it sent from event `index` on, as rmcp replays it
            // (which includes the event the client names), if it is still kept, and the
            // answer when it comes for one that is not answered yet.
            Some((index, Some(number))) => {
                Ok(Response::events(match resumed(&live, index, number) {
                    Some(stream) => stream,
                    None => fixed(Vec::new()),
                }))
            }
            None => Ok(Response::events(fixed(Vec::new()))),
        }
    }

    /// `DELETE /mcp`: ends a session.
    fn delete(
        &self,
        head: &Head,
        session: Option<&str>,
        live: Option<Arc<Live<H::Tools>>>,
    ) -> Result<Answered<H>, Answer> {
        if !checks::is_legacy_request(None, head)? {
            return Err(checks::post_only());
        }
        let (Some(id), Some(live)) = (session, live) else {
            return Err(checks::session_id_required());
        };
        live.delete();
        let mut sessions = lock(&self.sessions);
        for entry in sessions.iter_mut() {
            if entry.id == id {
                entry.deleted = true;
            }
        }
        self.sweep(&mut sessions, Instant::now());
        drop(sessions);
        Ok(Response::new(202))
    }

    /// `POST /mcp`.
    fn post(&self, ticket: Ticket, request: &exo_http::Request) -> Result<Answered<H>, Answer> {
        let head = &request.head;
        let message = match jsonrpc::decode(&request.body) {
            Ok(message) => message,
            Err(DecodeError::Syntax(error)) => {
                let text = match serde_text::error_text(&request.body) {
                    Some(text) => text,
                    None => error.to_string(),
                };
                return Err(Answer::Rpc {
                    status: 400,
                    message: Outgoing::error(None, PARSE_ERROR, &format!("Parse error: {text}")),
                });
            }
            Err(DecodeError::ShapeThenMore) => {
                return Err(Answer::Rpc {
                    status: 400,
                    message: Outgoing::error(
                        None,
                        PARSE_ERROR,
                        "Parse error: unrecognized JSON-RPC message",
                    ),
                });
            }
            Err(DecodeError::Shape { id, .. }) => {
                return Err(Answer::Rpc {
                    status: 400,
                    message: Outgoing::error(
                        id,
                        INVALID_REQUEST,
                        "Invalid request: unrecognized JSON-RPC message",
                    ),
                });
            }
        };
        let caller = ticket.credential.caller();
        // A stop that began since `admit` waits for the requests counted before it and
        // for no other, so this one is not served.
        let is_call = match &message {
            Incoming::Request(request) => request.method == "tools/call",
            _ => false,
        };
        let Some(in_flight) = InFlight::enter(&self.gate, is_call) else {
            return Ok(Response::text(503, STOPPING));
        };
        let per_request = checks::has_per_request_version(Some(&message));
        if !checks::is_legacy_request(Some(&message), head)? {
            checks::validate_version_header(head, per_request)?;
            checks::validate_standard_headers(head, &message)?;
            checks::validate_request_meta_version(head, &message)?;
            return match message {
                Incoming::Request(request) => {
                    Ok(self.direct(request, head, &caller, *ticket.config, in_flight))
                }
                Incoming::Notification(_) => Ok(Response::new(202)),
                Incoming::Response { .. } | Incoming::Error { .. } => Err(Answer::Rpc {
                    status: 400,
                    message: Outgoing::error(
                        None,
                        INVALID_REQUEST,
                        "stateless server does not accept JSON-RPC responses",
                    ),
                }),
            };
        }
        if let Some(id) = checks::session_header(head) {
            let Some(live) = self.session_of(id, &ticket.credential.id) else {
                return Err(checks::session_not_found());
            };
            checks::validate_version_header(head, per_request)?;
            checks::validate_request_meta_version(head, &message)?;
            checks::validate_standard_headers(head, &message)?;
            let Incoming::Request(request) = message else {
                if let Some(id) = session::cancels(&message) {
                    live.cancel(&id, &self.gate);
                }
                return Ok(Response::new(202));
            };
            return match ask(&live, request, caller, ticket.config, in_flight) {
                Some(events) => Ok(Response::events(events)),
                None => Err(checks::session_not_found()),
            };
        }
        let Incoming::Request(request) = message else {
            checks::validate_standard_headers(head, &message)?;
            return Err(checks::session_id_required());
        };
        if session::is_discover(&request) {
            let message = Incoming::Request(request);
            checks::validate_version_header(head, per_request)?;
            checks::validate_standard_headers(head, &message)?;
            checks::validate_request_meta_version(head, &message)?;
            let Incoming::Request(request) = message else {
                return Err(checks::session_id_required());
            };
            return Ok(self.direct(request, head, &caller, *ticket.config, in_flight));
        }
        let message = Incoming::Request(request);
        checks::validate_standard_headers(head, &message)?;
        let Incoming::Request(request) = &message else {
            return Err(checks::session_id_required());
        };
        if session::initialize_version(request).is_none() {
            return Err(checks::session_id_required());
        }
        Ok(self.open_session(ticket, message, &caller))
    }

    /// Opens a session on an `initialize` request and answers it.
    fn open_session(&self, ticket: Ticket, message: Incoming, caller: &Caller) -> Answered<H> {
        let mut bytes = [0u8; 16];
        if self.host.random().fill(&mut bytes).is_err() {
            return plain(500, "Internal Server Error: create session");
        }
        let id = uuid_v4(bytes);
        let mut tools = self.host.open(*ticket.config);
        let step = session::handle(
            Session::new(self.settings.server.clone()),
            message,
            Some(caller),
            &mut tools,
        );
        let Some(first) = step.out.first() else {
            return plain(500, "Internal Server Error: create stream");
        };
        let live = Arc::new(Live {
            state: Mutex::new(step.state),
            catalog: tools.shared_catalog(),
            tools: Mutex::new(tools),
            signal: Mutex::new(Signal::default()),
            changed: Condvar::new(),
        });
        {
            let now = Instant::now();
            let mut sessions = lock(&self.sessions);
            self.sweep(&mut sessions, now);
            // Asked again under the lock that adds the session: of two requests that
            // both found room, only one may take the last place.
            if let Some(refused) = self.room_refusal(&sessions, &ticket.top) {
                return refused;
            }
            sessions.push(Entry {
                id: id.clone(),
                credential: ticket.credential.id.clone(),
                line: ticket.top.clone(),
                last_seen: now,
                deleted: false,
                live,
            });
        }
        let events = vec![priming("0"), Event::data(&first.to_json())];
        Response::events(fixed(events)).header(checks::SESSION_HEADER, &id)
    }

    /// Serves one request that stands alone (protocol 2026-07-28, or
    /// `server/discover`): no session is made or kept.
    fn direct(
        &self,
        request: Request,
        head: &Head,
        caller: &Caller,
        config: Config,
        in_flight: InFlight,
    ) -> Answered<H> {
        let malformed = !session::missing_meta(&request.meta).is_empty();
        let version = match checks::version_header(head) {
            Some(version) => version,
            None => checks::DEFAULT_VERSION,
        };
        let state = Session::direct(self.settings.server.clone(), version);
        let mut tools = self.host.open(config);
        // Stateless calls have no session queue or cancellation notification,
        // but take the same server-wide permit before validating arguments.
        let answer = match session::begin(state, Incoming::Request(request), tools.catalog()) {
            Begun::Done(step) => step.out.into_iter().next(),
            Begun::Call(mut state, call) => {
                tools.with_http_admission(&call.name, &AtomicBool::new(false), |tools| {
                    let client = call.announce(&mut state);
                    call.run(client.as_ref(), Some(caller), tools)
                })
            }
        };
        let Some(first) = answer else {
            return plain(500, "Internal Server Error: empty response");
        };
        let status = checks::jsonrpc_http_status(&first, malformed);
        if status != 200 {
            return Response::json(status, first.to_json().into_bytes());
        }
        let mut stream = fixed(vec![Event::data(&first.to_json())]);
        stream._in_flight = Some(Arc::new(in_flight));
        Response::events(stream)
    }

    /// `POST /credential/exchange`, its limiter already passed.
    fn exchange(&self, ticket: &Ticket, body: &[u8]) -> Answered<H> {
        let Some(_in_flight) = InFlight::enter(&self.gate, false) else {
            return Response::text(503, STOPPING);
        };
        let agent = match exchange_agent(body) {
            Ok(agent) => agent,
            Err(why) => {
                return error_json(
                    400,
                    &ToolError::invalid(
                        "body",
                        &format!("expected {{\"agent\": \"<name>\"}}: {why}"),
                    ),
                );
            }
        };
        let now = ticket.now;
        let until = now.saturating_add(credential::EXCHANGE_SECONDS);
        if let Err(seconds) = lock(&self.lines).reserve(&ticket.top, now, until) {
            return later(
                seconds,
                &format!(
                    "the credentials exchanged from this one's issued credential have {} live, the most they may; try again in {seconds} seconds",
                    self.settings.live_exchanged
                ),
            );
        }
        let mut store = self.host.store();
        let mut random = self.host.random();
        let made = credential::exchange(
            &mut store,
            &mut random,
            &ticket.config.org,
            &ticket.credential,
            &agent,
            now,
        );
        let expires = match &made {
            Ok(issued) => issued.credential.expires,
            Err(_) => None,
        };
        lock(&self.lines).settle(&ticket.top, until, expires);
        let parent = &ticket.credential.id;
        match made {
            Ok(issued) => {
                self.host.log(&format!(
                    "credential {parent} exchanged for {} ({})",
                    issued.credential.id, issued.credential.chain
                ));
                let mut chain = Vec::new();
                for identity in issued.credential.chain.to_strings() {
                    chain.push(Value::from(identity));
                }
                let expires = match issued.credential.expires {
                    Some(at) => Value::from(exo_access::format_rfc3339(at)),
                    None => Value::Null,
                };
                let body = ObjectBuilder::new()
                    .field("chain", Value::Array(chain))
                    .field("expires", expires)
                    .field("id", issued.credential.id.as_str())
                    .field("token", issued.token.as_str())
                    .build();
                json(200, &body)
            }
            Err(error) => {
                let status = match error.code() {
                    "invalid_argument" => 400,
                    "refused" => 403,
                    _ => {
                        self.host
                            .log(&format!("could not exchange credential {parent}: {error}"));
                        500
                    }
                };
                let mut shown =
                    ToolError::new(error.code(), &self.host.public_text(&error.to_string()));
                if let exo_access::Error::InvalidArgument { field, .. } = &error {
                    shown = shown.with("field", Value::from(field.as_str()));
                }
                error_json(status, &shown)
            }
        }
    }
}

impl<H: Host> exo_http::Handler for Hosted<H> {
    type Ticket = Ticket;
    type Stream = Stream<H::Tools>;

    /// The reference's `route`: the token first, then `Host` and `Origin`, then the
    /// path, and for `/mcp` everything that can be said from the head.
    fn admit(&self, head: &Head, peer: SocketAddr) -> Admission<Ticket, Stream<H::Tools>> {
        let started = Instant::now();
        let (credential, top, config, now) = match self.authenticate(head, peer) {
            Ok(access) => access,
            Err(refused) => return Admission::Reject(refused),
        };
        if let Some(refusal) = policy::refused_host_or_origin(head, &self.settings.hosts) {
            return Admission::Reject(error_json(403, &ToolError::refused(refusal.message())));
        }
        let path = head.path();
        if path == MCP_PATH {
            return self.admit_mcp(
                head,
                Ticket {
                    route: Route::Mcp,
                    credential,
                    top,
                    config,
                    now,
                },
            );
        }
        if path != EXCHANGE_PATH {
            return Admission::Reject(Response::text(404, "not found\n"));
        }
        if head.method != "POST" {
            return Admission::Reject(Response::text(405, "method not allowed\n"));
        }
        // Asked and counted under one lock, so two requests cannot both take the last
        // place in the window.
        let wait = {
            let mut exchanges = lock(&self.exchanges);
            let wait = exchanges.blocked(&top, started);
            if wait.is_none() {
                exchanges.failed(&top, started);
            }
            wait
        };
        if let Some(wait) = wait {
            let seconds = whole_seconds(wait);
            return Admission::Reject(later(
                seconds,
                &format!(
                    "too many exchanges with this credential and those exchanged from the same one; try again in {seconds} seconds"
                ),
            ));
        }
        Admission::Accept {
            ticket: Ticket {
                route: Route::Exchange,
                credential,
                top,
                config,
                now,
            },
            max_body: EXCHANGE_BODY_LIMIT,
        }
    }

    fn handle(&self, ticket: Ticket, request: exo_http::Request, _peer: SocketAddr) -> Answered<H> {
        match ticket.route {
            Route::Exchange => self.exchange(&ticket, &request.body),
            Route::Mcp => match self.post(ticket, &request) {
                Ok(response) => response,
                Err(refusal) => answer(refusal),
            },
        }
    }

    fn too_large(&self, ticket: Ticket, _head: &Head, max_body: usize) -> Answered<H> {
        match ticket.route {
            Route::Mcp => plain(
                413,
                &format!("Payload Too Large: request body exceeds {max_body} bytes"),
            ),
            Route::Exchange => error_json(
                400,
                &ToolError::invalid("body", "the body could not be read, or is too large"),
            ),
        }
    }
}
