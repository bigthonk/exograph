//! The UI's write sessions and the rule a UI write follows (design spec, section 8.4).
//!
//! ```text
//! POST   /api/session/new    {}  ->  { "session": "<id>" }    opens a write session
//! DELETE /api/session/<id>       ->  {}                       ends it (composer cancel)
//! Exograph-Session: <id>         on POST /api/<tool>: the call runs in that session
//! ```
//!
//! **Why.** Browse calls and write calls do not share a read-set. A composer opens a
//! write session, reads the target note and any source the person opens in it, then
//! sends its `note_append` in the same session, so the write log records what the
//! person was served for that write (contract 5.2) and not everything the tab browsed.
//! A call without the header runs in the credential's one API session, as before.
//!
//! **Lifetime.** A write session is a session of its own: its own read-set and its own
//! write-log session, like an MCP session. It ends when its `note_append` succeeds, on
//! `DELETE`, or after [`WRITE_SESSION_IDLE`] without a request, counted from the end of
//! its last call. A refused or failed `note_append` (a stale checksum, say) leaves it
//! open, so the composer can read the note again and resubmit in it. One `note_append`
//! runs in a session at a time: another sent while one runs is `refused`, so a session
//! never writes twice, and a request abandoned during its `note_append` ends the
//! session, since the write may still land. A reaper ends idle sessions every [`SWEEP_EVERY`], so an
//! abandoned composer holds no file for long.
//!
//! **Whose.** A session belongs to the credential that opened it (under `exograph ui`,
//! the one person). Any other credential, and an id that is not open, gets `404`
//! `not_found` with the same message, so an id says nothing about another credential's
//! sessions. Ids are 128 random bits.
//!
//! **How many.** Hosted, write sessions count toward the caps of MCP sessions (design
//! spec 8.4): one line of credentials (an issued credential and those exchanged from
//! it) may have as many MCP and write sessions open together as it may have MCP
//! sessions (32, fewer when the process has few file descriptors), and one more is
//! `429`; the server's total is shared the same way, and one more is `503`. Each holds
//! what an MCP session holds (a catalog connection once it has run a tool), so the
//! descriptor budget the server measured at start covers both. A session that has
//! ended while a tool call still runs with it (its request gone, say) keeps its place
//! until that call ends ([`InCall`]). Under `exograph ui`, one
//! person, the line is the person and the cap [`MAX_SESSIONS_PER_LINE`].
//!
//! **The write rule.** [`ui_write`]: `/api/note_append` writes only for a person chain
//! of one (`person:<name>`), else `refused`. Every observation is `stated`, else
//! `invalid_argument` on that observation's `provenance`. A `model` field is dropped,
//! because a person writing has no model.

use std::collections::HashMap;
use std::future::Future;
use std::pin::Pin;
use std::sync::{Arc, Mutex, MutexGuard, Once, Weak};
use std::time::{Duration, Instant};

use serde_json::Value;

use crate::access::Caller;
use crate::error::{Error, Result};
use crate::mcp::http::MAX_SESSIONS_PER_LINE;

/// The header that names the write session a tool call runs in.
pub const SESSION_HEADER: &str = "exograph-session";
/// A write session without a request for this long ends.
pub const WRITE_SESSION_IDLE: Duration = Duration::from_secs(5 * 60);
/// How often the reaper ends the write sessions idle past [`WRITE_SESSION_IDLE`].
pub const SWEEP_EVERY: Duration = Duration::from_secs(60);

/// What counts the other sessions open (MCP sessions), of a line and in all.
pub(crate) type Counting<'a> = Pin<Box<dyn Future<Output = (usize, usize)> + Send + 'a>>;

/// How a write session is admitted: the line of credentials it counts against, the
/// caps, and, hosted, the other sessions that share them (design spec 8.4).
#[derive(Clone, Copy)]
pub(crate) struct Admission<'a> {
    /// The issued credential at the top of the caller's line.
    pub line: &'a str,
    /// The most sessions one line may have open, write sessions and others together.
    pub per_line: usize,
    /// The most the server keeps open, write sessions and others together.
    pub total: usize,
    /// Held while any session is admitted, an MCP session or a write session, so two
    /// opens at once cannot both take the last place.
    pub lock: Option<&'a tokio::sync::Mutex<()>>,
    /// Counts the other sessions open, holding `lock`.
    pub others: Option<&'a (dyn Fn() -> Counting<'a> + Sync)>,
}

impl Admission<'_> {
    /// One line with nothing else counted: `exograph ui`, whose one person is `line`.
    pub(crate) fn alone(line: &str) -> Admission<'_> {
        Admission {
            line,
            per_line: MAX_SESSIONS_PER_LINE,
            total: MAX_SESSIONS_PER_LINE,
            lock: None,
            others: None,
        }
    }
}

/// The room a write session is admitted into: [`Admission`] with the other sessions
/// counted.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) struct Room<'a> {
    pub line: &'a str,
    pub per_line: usize,
    pub total: usize,
    /// Other sessions of `line` open now.
    pub others_in_line: usize,
    /// Other sessions open now, over every line.
    pub others: usize,
}

/// Why a session could not be opened.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum NoRoom {
    /// The line has its cap open: `429`.
    Line(usize),
    /// The server has its cap open: `503`.
    Server(usize),
}

impl NoRoom {
    pub(super) fn error(self) -> Error {
        match self {
            NoRoom::Line(cap) => Error::refused(format!(
                "this credential, and those exchanged from the same issued credential, have \
                 {cap} sessions open (MCP sessions and the UI's write sessions together), the \
                 most they may; end one (DELETE /api/session/<id>) or wait until one has had \
                 no request for five minutes"
            )),
            NoRoom::Server(cap) => Error::refused(format!(
                "the server has {cap} sessions open (MCP sessions and the UI's write sessions \
                 together), the most it serves at once; try again later"
            )),
        }
    }
}

/// Why a call cannot run in the session it names.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum NotNow {
    /// Not an open session of this credential: `404`.
    Missing,
    /// A `note_append` is already running in it: `refused`.
    Writing,
}

impl NotNow {
    pub(super) fn error(self) -> Error {
        match self {
            NotNow::Missing => no_such_session(),
            NotNow::Writing => Error::refused(
                "a note_append is already running in this write session, and a write session \
                 writes once: wait for its answer",
            ),
        }
    }
}

/// What a session runs its calls with.
pub(super) trait InCall {
    /// A call still holds what the session holds (its catalog connection), on a thread
    /// of its own, even if the request that started it is gone.
    fn in_call(&self) -> bool;
}

struct Entry<T> {
    /// The credential that opened it (the API session key).
    owner: String,
    /// The line of credentials it counts against.
    line: String,
    value: Arc<T>,
    /// The start or end of its last call, or when it opened.
    used: Instant,
    /// A `note_append` is running in it.
    writing: bool,
    /// It has ended: no call may use it, and it is kept, and counted, only until no
    /// call holds it.
    ended: bool,
}

impl<T: InCall> Entry<T> {
    /// A request holds its value, or a call still runs with it.
    fn busy(&self) -> bool {
        Arc::strong_count(&self.value) > 1 || self.value.in_call()
    }

    /// Open, and `owner`'s.
    fn usable_by(&self, owner: &str) -> bool {
        !self.ended && self.owner == owner
    }
}

type Table<T> = Mutex<HashMap<String, Entry<T>>>;

fn guard<T>(table: &Table<T>) -> MutexGuard<'_, HashMap<String, Entry<T>>> {
    table
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Takes out the sessions not in a call that have ended or been idle for `idle` at
/// `now`, for the caller to drop once the table is unlocked.
fn expired<T: InCall>(
    open: &mut HashMap<String, Entry<T>>,
    now: Instant,
    idle: Duration,
) -> Vec<Entry<T>> {
    let ids: Vec<String> = open
        .iter()
        .filter(|(_, e)| !e.busy() && (e.ended || now.duration_since(e.used) >= idle))
        .map(|(id, _)| id.clone())
        .collect();
    ids.iter().filter_map(|id| open.remove(id)).collect()
}

/// The open write sessions, by id. `T` is what a session runs calls with (a
/// `Handler`); a session whose value is held elsewhere is in a call.
pub(super) struct Sessions<T> {
    open: Arc<Table<T>>,
    reaper: Once,
    /// How often the reaper runs: [`SWEEP_EVERY`].
    sweep_every: Duration,
    /// How long a session may go without a request: [`WRITE_SESSION_IDLE`].
    idle: Duration,
}

impl<T> Default for Sessions<T> {
    fn default() -> Self {
        Sessions {
            open: Arc::new(Mutex::new(HashMap::new())),
            reaper: Once::new(),
            sweep_every: SWEEP_EVERY,
            idle: WRITE_SESSION_IDLE,
        }
    }
}

impl<T: InCall + Send + Sync + 'static> Sessions<T> {
    /// Opens a session for `owner` with the value `make` gives, if `room` has room for
    /// it, and returns its id. `Err(Ok(_))` when there is no room, `Err(Err(_))` when
    /// `make` or the random id failed. The first open starts the reaper, on the runtime
    /// it is called on.
    pub(super) fn open(
        &self,
        owner: &str,
        room: Room<'_>,
        now: Instant,
        make: impl FnOnce() -> Result<Arc<T>>,
    ) -> std::result::Result<String, std::result::Result<NoRoom, Error>> {
        self.start_reaper();
        let mut open = guard(&self.open);
        let ended = expired(&mut open, now, self.idle);
        let mine = open.values().filter(|e| e.line == room.line).count();
        if mine + room.others_in_line >= room.per_line {
            return Err(Ok(NoRoom::Line(room.per_line)));
        }
        if open.len() + room.others >= room.total {
            return Err(Ok(NoRoom::Server(room.total)));
        }
        let id = crate::util::random_hex(16)
            .map_err(|e| Err(Error::internal(format!("no random session id: {e}"))))?;
        let value = make().map_err(Err)?;
        open.insert(
            id.clone(),
            Entry {
                owner: owner.to_string(),
                line: room.line.to_string(),
                value,
                used: now,
                writing: false,
                ended: false,
            },
        );
        drop(open);
        drop(ended);
        Ok(id)
    }

    /// The reaper: every [`SWEEP_EVERY`], ends the sessions idle past their time. It
    /// holds the table weakly and stops when the table is gone. Without a runtime (a
    /// unit test) there is none, and sessions end when next looked at.
    fn start_reaper(&self) {
        self.reaper.call_once(|| {
            let Ok(runtime) = tokio::runtime::Handle::try_current() else {
                return;
            };
            let table: Weak<Table<T>> = Arc::downgrade(&self.open);
            let (every, idle) = (self.sweep_every, self.idle);
            runtime.spawn(async move {
                let mut ticks = tokio::time::interval(every);
                ticks.tick().await;
                loop {
                    ticks.tick().await;
                    let Some(table) = table.upgrade() else { break };
                    let ended = expired(&mut guard(&table), Instant::now(), idle);
                    drop(ended);
                }
            });
        });
    }

    /// Starts a call in session `id` for `owner` at `now`: its value, and the turn that
    /// ends the call. With `write`, the call is a `note_append`, and no other may run in
    /// the session until it ends.
    pub(super) fn begin(
        &self,
        id: &str,
        owner: &str,
        write: bool,
        now: Instant,
    ) -> std::result::Result<(Arc<T>, Turn<'_, T>), NotNow> {
        let mut open = guard(&self.open);
        let ended = expired(&mut open, now, self.idle);
        let entry = open
            .get_mut(id)
            .filter(|e| e.usable_by(owner))
            .ok_or(NotNow::Missing)?;
        if write && entry.writing {
            return Err(NotNow::Writing);
        }
        entry.writing |= write;
        entry.used = now;
        let value = entry.value.clone();
        drop(open);
        drop(ended);
        let turn = Turn {
            sessions: self,
            id: id.to_string(),
            write,
            done: false,
        };
        Ok((value, turn))
    }

    /// Ends session `id` if `owner` opened it and it is open at `now`; false otherwise.
    /// A call already running in it finishes, and the session counts until then.
    pub(super) fn close(&self, id: &str, owner: &str, now: Instant) -> bool {
        let mut open = guard(&self.open);
        let closed = match open.get_mut(id).filter(|e| e.usable_by(owner)) {
            Some(entry) => {
                entry.ended = true;
                true
            }
            None => false,
        };
        let ended = expired(&mut open, now, self.idle);
        drop(open);
        drop(ended);
        closed
    }

    /// The write sessions open at `now`, with those that have ended but that a call
    /// still holds: of `line`, and in all.
    pub(crate) fn count(&self, line: &str, now: Instant) -> (usize, usize) {
        let mut open = guard(&self.open);
        let ended = expired(&mut open, now, self.idle);
        let counted = (open.values().filter(|e| e.line == line).count(), open.len());
        drop(open);
        drop(ended);
        counted
    }
}

/// A call running in a write session, from [`Sessions::begin`]. [`Turn::end`] says how
/// it ended. Dropped without that, the request was abandoned (its client went away)
/// and the call may still finish: a write ends the session, since whether it wrote is
/// not known, and anything else leaves it open.
pub(super) struct Turn<'a, T: InCall + Send + Sync + 'static> {
    sessions: &'a Sessions<T>,
    id: String,
    write: bool,
    done: bool,
}

impl<T: InCall + Send + Sync + 'static> Turn<'_, T> {
    /// The call ended at `now`, with a write when `wrote`: a write ends the session;
    /// anything else (a read, a refused or failed write) leaves it open, idle from
    /// `now`. Call it before dropping the call's value, so the session is never idle
    /// and out of a call in between.
    pub(super) fn end(mut self, wrote: bool, now: Instant) {
        self.finish(wrote && self.write, now);
    }

    /// An ended session stays in the table, counted, until no call holds it.
    fn finish(&mut self, wrote: bool, now: Instant) {
        self.done = true;
        let mut open = guard(&self.sessions.open);
        if let Some(entry) = open.get_mut(&self.id) {
            entry.ended |= wrote;
            entry.used = now;
            entry.writing &= !self.write;
        }
    }
}

impl<T: InCall + Send + Sync + 'static> Drop for Turn<'_, T> {
    fn drop(&mut self) {
        if !self.done {
            self.finish(self.write, Instant::now());
        }
    }
}

/// The error for a session id that `owner` cannot use: the same whether it is open for
/// another credential, was never open, or has ended.
pub(super) fn no_such_session() -> Error {
    Error::not_found(
        "no write session with that id is open for this credential; it ended, or it was \
         never opened here: open one with POST /api/session/new",
    )
}

/// The arguments of a `note_append` sent through the UI, checked and cleaned by the
/// rule of section 8.4 (module docs).
pub(super) fn ui_write(caller: &Caller, mut args: Value) -> Result<Value> {
    let identities = caller.chain.identities();
    if identities.len() != 1 || !identities[0].is_person() {
        return Err(Error::refused(format!(
            "the UI writes only as a person, a chain of one person:<name>; {} is not one: \
             an agent writes over MCP",
            caller.chain.to_strings().join(" > ")
        )));
    }
    if let Some(map) = args.as_object_mut() {
        map.remove("model");
    }
    if let Some(observations) = args.get("observations").and_then(Value::as_array) {
        for (i, observation) in observations.iter().enumerate() {
            match observation.get("provenance").and_then(Value::as_str) {
                Some("stated") | None => {}
                Some(other) => {
                    return Err(Error::invalid(
                        format!("observations[{i}].provenance"),
                        format!(
                            "is {other:?}: a person writing through the UI states what they \
                             write, so every observation is \"stated\""
                        ),
                    ));
                }
            }
        }
    }
    Ok(args)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use std::sync::atomic::{AtomicBool, Ordering};

    use super::*;
    use crate::access::Chain;

    impl InCall for () {
        fn in_call(&self) -> bool {
            false
        }
    }

    /// A value a call on another thread may hold.
    #[derive(Default)]
    struct Work(AtomicBool);

    impl InCall for Work {
        fn in_call(&self) -> bool {
            self.0.load(Ordering::SeqCst)
        }
    }

    fn room(line: &str) -> Room<'_> {
        Room {
            line,
            per_line: 3,
            total: 5,
            others_in_line: 0,
            others: 0,
        }
    }

    fn opened(sessions: &Sessions<()>, owner: &str, line: &str, now: Instant) -> String {
        sessions
            .open(owner, room(line), now, || Ok(Arc::new(())))
            .unwrap_or_else(|e| panic!("{e:?}"))
    }

    /// A read in session `id` at `now`, begun and ended then.
    fn usable(sessions: &Sessions<()>, id: &str, owner: &str, now: Instant) -> bool {
        match sessions.begin(id, owner, false, now) {
            Ok((value, turn)) => {
                turn.end(false, now);
                drop(value);
                true
            }
            Err(_) => false,
        }
    }

    #[test]
    fn a_session_is_its_owners_until_it_ends() {
        let sessions = Sessions::default();
        let now = Instant::now();
        let id = opened(&sessions, "credential:a", "a", now);
        assert_eq!(id.len(), 32);
        assert!(id.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')));
        assert!(usable(&sessions, &id, "credential:a", now));
        let other = sessions.begin(&id, "credential:b", false, now);
        assert_eq!(other.err(), Some(NotNow::Missing), "another credential");
        assert!(
            !sessions.close(&id, "credential:b", now),
            "another credential"
        );
        assert!(sessions.close(&id, "credential:a", now));
        assert!(!usable(&sessions, &id, "credential:a", now));
        assert!(!sessions.close(&id, "credential:a", now), "ended already");
        let again = opened(&sessions, "credential:a", "a", now);
        assert_ne!(again, id);
        assert_eq!(NotNow::Missing.error().code(), "not_found");
    }

    #[test]
    fn a_session_writes_once_and_a_refused_write_leaves_it_open() {
        let sessions = Sessions::default();
        let now = Instant::now();
        let id = opened(&sessions, "o", "l", now);
        let (value, turn) = sessions.begin(&id, "o", true, now).unwrap();
        // While the write runs, another write is refused; a read may queue behind it.
        let second = sessions.begin(&id, "o", true, now);
        assert_eq!(second.err(), Some(NotNow::Writing));
        assert_eq!(NotNow::Writing.error().code(), "refused");
        let (read, reading) = sessions.begin(&id, "o", false, now).unwrap();
        reading.end(true, now);
        drop(read);
        assert!(usable(&sessions, &id, "o", now), "a read writes nothing");
        // A write that failed frees the session for the next.
        turn.end(false, now);
        drop(value);
        let (value, turn) = sessions.begin(&id, "o", true, now).unwrap();
        turn.end(true, now);
        drop(value);
        assert!(!usable(&sessions, &id, "o", now), "the write ended it");
        assert_eq!(sessions.count("l", now), (0, 0));
        // An abandoned write may yet land, so it ends its session; an abandoned read
        // does not.
        let id = opened(&sessions, "o", "l", now);
        drop(sessions.begin(&id, "o", false, now).unwrap());
        assert!(usable(&sessions, &id, "o", now));
        drop(sessions.begin(&id, "o", true, now).unwrap());
        assert!(!usable(&sessions, &id, "o", now));
    }

    #[test]
    fn an_ended_session_counts_until_no_call_holds_it() {
        let sessions: Sessions<Work> = Sessions::default();
        let now = Instant::now();
        let room = Room {
            line: "l",
            per_line: 3,
            total: 5,
            others_in_line: 0,
            others: 0,
        };
        let open = || {
            sessions
                .open("o", room, now, || Ok(Arc::new(Work::default())))
                .unwrap_or_else(|e| panic!("{e:?}"))
        };
        // Ended by DELETE, by its write and by an abandoned write, each while a call
        // on another thread still holds it, after its request has gone.
        let (closed, written, abandoned) = (open(), open(), open());
        let mut held = Vec::new();
        for (id, how) in [(&closed, 0), (&written, 1), (&abandoned, 2)] {
            let (value, turn) = sessions.begin(id, "o", how != 0, now).unwrap();
            value.0.store(true, Ordering::SeqCst);
            match how {
                0 => {
                    turn.end(false, now);
                    assert!(sessions.close(id, "o", now));
                }
                1 => turn.end(true, now),
                _ => drop(turn),
            }
            held.push(value);
        }
        for id in [&closed, &written, &abandoned] {
            let gone = sessions.begin(id, "o", false, now);
            assert_eq!(gone.err(), Some(NotNow::Missing));
            assert!(!sessions.close(id, "o", now));
        }
        // They still take their places, until their calls end.
        assert_eq!(sessions.count("l", now), (3, 3));
        let full = sessions.open("o", room, now, || Ok(Arc::new(Work::default())));
        assert_eq!(
            full.err().and_then(std::result::Result::ok),
            Some(NoRoom::Line(3))
        );
        for value in &held {
            value.0.store(false, Ordering::SeqCst);
        }
        assert_eq!(
            sessions.count("l", now),
            (3, 3),
            "the requests' values are held"
        );
        drop(held);
        assert_eq!(sessions.count("l", now), (0, 0));
    }

    #[test]
    fn a_session_idle_for_five_minutes_after_its_last_call_ends_unless_in_one() {
        let sessions = Sessions::default();
        let start = Instant::now();
        let id = opened(&sessions, "o", "l", start);
        let busy = opened(&sessions, "o", "l", start);
        // A call that starts at `start` and runs for ten minutes.
        let (call, turn) = sessions.begin(&busy, "o", false, start).unwrap();
        // A request keeps a session open: idleness counts from the last one.
        let later = start + WRITE_SESSION_IDLE - Duration::from_secs(1);
        assert!(usable(&sessions, &id, "o", later));
        assert!(usable(
            &sessions,
            &id,
            "o",
            later + WRITE_SESSION_IDLE - Duration::from_secs(1)
        ));
        assert!(
            !usable(&sessions, &id, "o", later + 2 * WRITE_SESSION_IDLE),
            "idle"
        );
        // The session in the call stays while it runs, and is idle from its end, not
        // its start.
        let ended = start + 2 * WRITE_SESSION_IDLE;
        assert_eq!(sessions.count("l", ended), (1, 1), "in a call");
        turn.end(false, ended);
        drop(call);
        let soon = ended + WRITE_SESSION_IDLE - Duration::from_secs(1);
        assert_eq!(sessions.count("l", soon), (1, 1));
        assert!(usable(&sessions, &busy, "o", soon));
        assert_eq!(sessions.count("l", soon + WRITE_SESSION_IDLE), (0, 0));
    }

    #[test]
    fn a_line_and_the_server_share_their_caps_with_other_sessions() {
        let sessions = Sessions::default();
        let now = Instant::now();
        let open = |owner: &str, room: Room<'_>, at: Instant| {
            sessions
                .open(owner, room, at, || Ok(Arc::new(())))
                .err()
                .and_then(std::result::Result::ok)
        };
        for _ in 0..3 {
            opened(&sessions, "credential:a1", "a", now);
        }
        // Another credential of the same line counts against it too.
        assert_eq!(open("credential:a2", room("a"), now), Some(NoRoom::Line(3)));
        // Other sessions of the line, and of the server, count as well.
        let crowded = Room {
            others_in_line: 3,
            others: 3,
            ..room("b")
        };
        assert_eq!(open("credential:b", crowded, now), Some(NoRoom::Line(3)));
        opened(&sessions, "credential:b", "b", now);
        assert_eq!(sessions.count("a", now), (3, 4));
        let busy = Room {
            others: 1,
            ..room("c")
        };
        assert_eq!(open("credential:c", busy, now), Some(NoRoom::Server(5)));
        opened(&sessions, "credential:c", "c", now);
        assert_eq!(
            open("credential:d", room("d"), now),
            Some(NoRoom::Server(5))
        );
        // Idle sessions make room.
        let later = now + WRITE_SESSION_IDLE;
        opened(&sessions, "credential:a1", "a", later);
        assert_eq!(NoRoom::Line(3).error().code(), "refused");
        let failed = sessions.open("credential:c", room("c"), later, || {
            Err(Error::internal("x"))
        });
        assert!(matches!(failed, Err(Err(_))));
        assert_eq!(Admission::alone("local").per_line, MAX_SESSIONS_PER_LINE);
    }

    #[test]
    fn the_reaper_ends_idle_sessions_without_a_request() {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_time()
            .build()
            .unwrap();
        let sessions: Sessions<()> = Sessions {
            sweep_every: Duration::from_millis(5),
            idle: Duration::from_millis(100),
            ..Sessions::default()
        };
        // The first open, on a runtime, starts the reaper there.
        let now = Instant::now();
        let (idle, busy) = runtime.block_on(async {
            (
                opened(&sessions, "o", "l", now),
                opened(&sessions, "o", "l", now),
            )
        });
        let value = Arc::downgrade(&guard(&sessions.open)[&idle].value);
        let (call, turn) = sessions.begin(&busy, "o", false, now).unwrap();
        runtime.block_on(async { tokio::time::sleep(Duration::from_millis(300)).await });
        // With no request: the idle one has ended and its value is dropped; the one in a
        // call has not.
        assert_eq!(guard(&sessions.open).keys().collect::<Vec<_>>(), [&busy]);
        assert!(value.upgrade().is_none(), "its value was dropped");
        turn.end(false, Instant::now());
        drop(call);
    }

    #[test]
    fn the_ui_writes_stated_lines_as_a_person_only() {
        let person = Caller::local(Chain::parse("person:alice").unwrap());
        let args = json!({"note": "a.md", "model": "gpt-9", "observations": [
            {"category": "fact", "text": "x", "provenance": "stated"}]});
        let cleaned = ui_write(&person, args).unwrap();
        assert!(cleaned.get("model").is_none());
        assert_eq!(cleaned["note"], "a.md");

        for chain in ["agent:juno", "person:alice > agent:narrow"] {
            let caller = Caller::local(Chain::parse(chain).unwrap());
            let refused = ui_write(&caller, json!({"note": "a.md"})).unwrap_err();
            assert_eq!(refused.code(), "refused", "{chain}");
        }
        let hunch = json!({"note": "a.md", "observations": [
            {"category": "fact", "text": "x", "provenance": "stated"},
            {"category": "fact", "text": "y", "provenance": "hunch"}]});
        let refused = ui_write(&person, hunch).unwrap_err();
        assert_eq!(refused.code(), "invalid_argument");
        assert_eq!(
            refused.to_json()["error"]["field"],
            "observations[1].provenance"
        );
    }
}
