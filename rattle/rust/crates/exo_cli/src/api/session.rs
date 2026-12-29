//! Credential-bound browsing and composer sessions. The registry lock only protects
//! membership and reservations. Each session serializes calls on its own tools.
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use exo_access::{Caller, OsRandom};
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::{ToolError, ToolResult};

use crate::serve::lock;
use crate::{SessionTools, ToolSet};

const MAX_BROWSERS: usize = 64;
const MAX_WAITING: usize = 32;
const BROWSE_IDLE: Duration = Duration::from_secs(1800);
const WRITE_IDLE: Duration = Duration::from_secs(300);

struct Entry<T: ToolSet> {
    owner: String,
    line: String,
    // None for the credential's browsing session.
    id: Option<String>,
    used: Instant,
    active: usize,
    serving: usize,
    writing: bool,
    closed: bool,
    tools: Arc<Mutex<SessionTools<T>>>,
}

impl<T: ToolSet> Entry<T> {
    fn new(owner: &str, line: &str, id: Option<String>, tools: SessionTools<T>) -> Self {
        Self {
            owner: owner.to_string(),
            line: line.to_string(),
            id,
            used: Instant::now(),
            active: 0,
            serving: 0,
            writing: false,
            closed: false,
            tools: Arc::new(Mutex::new(tools)),
        }
    }
}

pub(crate) struct Sessions<T: ToolSet> {
    entries: Mutex<Vec<Entry<T>>>,
    advanced: std::sync::Condvar,
    readers: Slots,
    pub(crate) calls: Arc<CallSlots>,
}

// A server shares these limits between MCP and Inspector sessions. Aggregate
// routes have their own budget so that a slow graph cannot starve tool reads.
pub(crate) struct CallSlots {
    reads: Slots,
    writes: Slots,
}

impl CallSlots {
    // MCP names are untrusted until after admission. An unknown name that
    // happens to be an Inspector route is still an ordinary MCP read.
    fn tool_slots(&self, name: &str) -> &Slots {
        if name == "note_append" {
            &self.writes
        } else {
            &self.reads
        }
    }

    pub(crate) fn admit_http(&self, name: &str, cancelled: &AtomicBool) -> Option<Permit<'_>> {
        let slots = self.tool_slots(name);
        let mut used = lock(&slots.used);
        while *used >= slots.limit {
            if cancelled.load(Ordering::Acquire) {
                return None;
            }
            // Cancellation signals the session, not this server-wide condition.
            // Release the session turn promptly even if no writer finishes.
            used = slots
                .available
                .wait_timeout(used, Duration::from_millis(10))
                .unwrap_or_else(|e| e.into_inner())
                .0;
        }
        *used += 1;
        drop(used);
        // If cancellation won the race, return the permit and wake another waiter.
        let permit = Permit(slots);
        (!cancelled.load(Ordering::Acquire)).then_some(permit)
    }

    pub(crate) fn admit_ui(&self, name: &str) -> Option<Permit<'_>> {
        match name {
            "graph" | "activity" | "review" | "cases" | "cases/reviews" => None,
            "cases/review" | "review/accept" | "review/correct" | "review/dismiss" => {
                Some(self.writes.take())
            }
            _ => Some(self.tool_slots(name).take()),
        }
    }
}

struct Slots {
    limit: usize,
    used: Mutex<usize>,
    available: std::sync::Condvar,
}

impl Slots {
    fn new(limit: usize) -> Self {
        Self {
            limit,
            used: Mutex::new(0),
            available: std::sync::Condvar::new(),
        }
    }

    fn take(&self) -> Permit<'_> {
        let mut used = lock(&self.used);
        while *used >= self.limit {
            used = self.available.wait(used).unwrap_or_else(|e| e.into_inner());
        }
        *used += 1;
        Permit(self)
    }
}

// Release permits on unwinding as well as a normal return.
pub(crate) struct Permit<'a>(&'a Slots);

impl Drop for Permit<'_> {
    fn drop(&mut self) {
        *lock(&self.0.used) -= 1;
        self.0.available.notify_one();
    }
}

// An interrupted write may have reached the vault, so its composer cannot be used again.
struct Turn<'a, T: ToolSet> {
    sessions: &'a Sessions<T>,
    tools: Arc<Mutex<SessionTools<T>>>,
    writing: bool,
    retry: bool,
}

impl<T: ToolSet> Drop for Turn<'_, T> {
    fn drop(&mut self) {
        let mut entries = lock(&self.sessions.entries);
        if let Some(entry) = entries
            .iter_mut()
            .find(|e| Arc::ptr_eq(&e.tools, &self.tools))
        {
            entry.active -= 1;
            entry.serving = entry.serving.wrapping_add(1);
            self.sessions.advanced.notify_all();
            if entry.id.is_some() {
                entry.used = Instant::now();
            }
            if self.writing {
                entry.writing = false;
                entry.closed |= !self.retry;
            }
        }
    }
}

pub(super) fn missing() -> ToolError {
    ToolError::not_found(
        "no write session with that id is open for this credential; it ended, or it was \
        never opened here: open one with POST /api/session/new",
    )
}

impl<T: ToolSet> Sessions<T> {
    pub(crate) fn new() -> Self {
        Self {
            entries: Mutex::new(Vec::new()),
            advanced: std::sync::Condvar::new(),
            readers: Slots::new(4),
            calls: Arc::new(CallSlots {
                reads: Slots::new(28),
                writes: Slots::new(4),
            }),
        }
    }

    /// The index-wide read routes have a separate budget of four concurrent calls.
    pub(super) fn read(&self, route: &str, run: impl FnOnce() -> ToolResult) -> ToolResult {
        let _permit = self.readers.take();
        #[cfg(panic = "unwind")]
        {
            std::panic::catch_unwind(std::panic::AssertUnwindSafe(run))
                .unwrap_or_else(|_| Err(ToolError::internal(&format!("GET /api/{route} panicked"))))
        }
        #[cfg(not(panic = "unwind"))]
        run()
    }

    fn sweep(&self) -> std::sync::MutexGuard<'_, Vec<Entry<T>>> {
        let mut entries = lock(&self.entries);
        Self::expire(&mut entries);
        entries
    }

    fn expire(entries: &mut Vec<Entry<T>>) {
        entries.retain(|entry| {
            entry.active > 0
                || (!entry.closed && (entry.id.is_none() || entry.used.elapsed() < WRITE_IDLE))
        });
    }

    pub(super) fn reap(&self) {
        drop(self.sweep());
    }

    pub(crate) fn count(&self, line: &str) -> (usize, usize) {
        let entries = self.sweep();
        let mut mine = 0;
        let mut total = 0;
        for entry in entries.iter() {
            if entry.id.is_some() {
                total += 1;
                if entry.line == line {
                    mine += 1;
                }
            }
        }
        (mine, total)
    }

    /// Only called under Hosted's admission lock, after counting both kinds of session.
    pub(super) fn open(&self, owner: &str, line: &str, tools: SessionTools<T>) -> ToolResult {
        let id = exo_write::fsio::random_hex(&mut OsRandom, 16)
            .map_err(|_| ToolError::internal("the write session could not be made"))?;
        let mut entries = self.sweep();
        if entries.iter().any(|entry| entry.id.as_ref() == Some(&id)) {
            return Err(ToolError::internal("the write session could not be made"));
        }
        entries.push(Entry::new(owner, line, Some(id.clone()), tools));
        Ok(ObjectBuilder::new().field("session", id).build())
    }

    pub(super) fn close(&self, owner: &str, id: &str) -> ToolResult {
        // An owner may still close an idle session up to the next sweep.
        let mut entries = lock(&self.entries);
        let target = entries
            .iter_mut()
            .find(|entry| !entry.closed && entry.owner == owner && entry.id.as_deref() == Some(id));
        let result = match target {
            Some(entry) => {
                entry.closed = true;
                Ok(Value::Object(Map::new()))
            }
            None => Err(missing()),
        };
        Self::expire(&mut entries);
        result
    }

    pub(super) fn run(
        &self,
        owner: &str,
        id: Option<&str>,
        write: bool,
        checked: Result<(), ToolError>,
        create: impl FnOnce() -> SessionTools<T>,
        call: impl FnOnce(&mut SessionTools<T>) -> ToolResult,
    ) -> Result<Value, (u16, ToolError)> {
        let mut entries = if id.is_some() {
            self.sweep()
        } else {
            lock(&self.entries)
        };
        let found = entries
            .iter()
            .position(|e| !e.closed && e.owner == owner && e.id.as_deref() == id);
        let index = match found {
            Some(index) => index,
            None if id.is_some() => return Err((404, missing())),
            None => {
                if entries.iter().filter(|e| e.id.is_none()).count() >= MAX_BROWSERS {
                    // A browsing session retains its evidence until space is
                    // actually needed by another credential.
                    entries.retain(|e| {
                        e.id.is_some() || e.active > 0 || e.used.elapsed() < BROWSE_IDLE
                    });
                }
                if entries.iter().filter(|e| e.id.is_none()).count() >= MAX_BROWSERS {
                    return Err((
                        503,
                        ToolError::refused(
                            "the server has 64 API sessions open, the most it keeps; try again later",
                        ),
                    ));
                }
                let index = entries.len();
                entries.push(Entry::new(owner, "", None, create()));
                index
            }
        };
        let entry = &mut entries[index];
        let writing = write && id.is_some();
        if writing && entry.writing {
            return Err((
                403,
                ToolError::refused(
                    "a note_append is already running in this write session, and a write session writes once: wait for its answer",
                ),
            ));
        }
        // Session selection and an existing write reservation take precedence
        // over UI write rules. Refused writes never occupy a place in the queue.
        entry.used = Instant::now();
        checked.map_err(|e| (super::status_of(&e.code), e))?;
        if entry.active > MAX_WAITING {
            return Err((
                403,
                ToolError::refused(&format!(
                    "this session already has {MAX_WAITING} tool calls waiting behind the one running; send this call again once one of them has been answered"
                )),
            ));
        }
        entry.writing |= writing;
        let ticket = entry.serving.wrapping_add(entry.active);
        entry.active += 1;
        let mut turn = Turn {
            sessions: self,
            tools: entry.tools.clone(),
            writing,
            retry: false,
        };
        // A queued write must see evidence established by preceding reads.
        // An active entry cannot be reaped, though its position may change.
        while entries
            .iter()
            .any(|e| Arc::ptr_eq(&e.tools, &turn.tools) && e.serving != ticket)
        {
            entries = self
                .advanced
                .wait(entries)
                .unwrap_or_else(|e| e.into_inner());
        }
        drop(entries);
        let result = call(&mut lock(&turn.tools));
        turn.retry = result.is_err();
        result.map_err(|e| (super::status_of(&e.code), e))
    }
}

/// Enforced here before MCP's schema and write path. A person can never set a model.
pub(super) fn check_writer(caller: &Caller) -> Result<(), ToolError> {
    if caller.chain.len() != 1 || !caller.actor().is_person() {
        return Err(ToolError::refused(&format!(
            "the UI writes only as a person, a chain of one person:<name>; {} is not one: an agent writes over MCP",
            caller.chain
        )));
    }
    Ok(())
}

pub(super) fn ui_write(args: &mut Map) -> Result<(), ToolError> {
    args.remove("model");
    if let Some(lines) = args.get("observations").and_then(Value::as_array) {
        for (i, line) in lines.iter().enumerate() {
            if let Some(other) = line.get("provenance").and_then(Value::as_str) {
                if other != "stated" {
                    return Err(ToolError::invalid(
                        &format!("observations[{i}].provenance"),
                        &format!(
                            "is {other:?}: a person writing through the UI states what they write, so every observation is \"stated\""
                        ),
                    ));
                }
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::NoTools;

    fn tools() -> SessionTools<NoTools> {
        let catalog = crate::serve::contract_catalog().unwrap();
        SessionTools::broken(catalog, std::path::Path::new("."), "test")
    }

    #[test]
    fn http_sessions_use_shared_slots_with_the_admitted_config() {
        use crate::serve::{CliHost, StderrLog, contract_catalog};
        use exo_mcp::Tools;
        use exo_mcp::http::Host;

        let root = std::path::Path::new("Cargo.toml");
        let started_with =
            exo_config::Config::parse("schema = 2\norganisation = \"acme\"\n").unwrap();
        let host = CliHost::new(
            root,
            &started_with,
            contract_catalog().unwrap(),
            NoTools,
            StderrLog,
        );
        assert!(host.config().is_err());
        let mut tools = host.open(started_with);
        let writes = &host.api.calls.writes;
        let reply = tools.with_http_admission("note_append", &AtomicBool::new(false), |_| {
            assert_eq!(*lock(&writes.used), 1);
            exo_mcp::Outgoing::error(None, -32603, "configuration unavailable")
        });
        assert!(reply.is_some());
        assert_eq!(*lock(&writes.used), 0);
    }

    #[test]
    fn tools_and_triage_share_slots_separately_from_aggregates() {
        let sessions = Sessions::<NoTools>::new();
        let calls = &sessions.calls;
        let permits: Vec<_> = [
            "note_append",
            "review/accept",
            "review/correct",
            "review/dismiss",
        ]
        .iter()
        .map(|name| calls.admit_ui(name).unwrap())
        .collect();
        assert_eq!(*lock(&calls.writes.used), calls.writes.limit);
        let _read = calls.admit_ui("review/draft").unwrap();
        let _status = calls.admit_ui("status").unwrap();
        assert!(calls.admit_ui("graph").is_none());
        assert_eq!(*lock(&calls.reads.used), 2);
        drop(permits);
        assert_eq!(*lock(&calls.writes.used), 0);
        let running = AtomicBool::new(false);
        let _unknown = calls.admit_http("graph", &running).unwrap();
        let _unknown_write = calls.admit_http("review/accept", &running).unwrap();
        assert_eq!(*lock(&calls.reads.used), 4);
        assert_eq!(*lock(&calls.writes.used), 0);
    }

    #[test]
    fn delete_can_reach_an_idle_composer_before_the_next_sweep() {
        let sessions = Sessions::new();
        let opened = sessions.open("one", "line", tools()).unwrap();
        let id = opened["session"].as_str().unwrap();
        lock(&sessions.entries)[0].used = Instant::now() - WRITE_IDLE;
        sessions
            .run("one", None, false, Ok(()), tools, |_| Ok(Value::Null))
            .unwrap();
        sessions.close("one", id).unwrap();
        assert!(sessions.close("one", id).is_err());
    }

    #[test]
    fn a_write_waits_for_evidence_but_a_refusal_does_not_wait() {
        check_waiting_write(false);
        check_waiting_write(true);
    }

    fn check_waiting_write(composer: bool) {
        let sessions = Arc::new(Sessions::new());
        let id = if composer {
            let opened = sessions.open("one", "line", tools()).unwrap();
            Some(opened["session"].as_str().unwrap().to_string())
        } else {
            None
        };
        let first_id = id.clone();
        let second_id = id.clone();
        let third_id = id.clone();
        let first = sessions.clone();
        let seen = Arc::new(Mutex::new(Vec::new()));
        let read = seen.clone();
        let (ready, started) = std::sync::mpsc::channel();
        let (release, held) = std::sync::mpsc::channel();
        let running = std::thread::spawn(move || {
            first.run("one", first_id.as_deref(), false, Ok(()), tools, |_| {
                ready.send(()).unwrap();
                held.recv().unwrap();
                Ok(Value::Null)
            })
        });
        started.recv().unwrap();
        let second = sessions.clone();
        let evidence = std::thread::spawn(move || {
            second.run("one", second_id.as_deref(), false, Ok(()), tools, |_| {
                lock(&read).push(1);
                Ok(Value::Null)
            })
        });
        let until = Instant::now() + Duration::from_secs(5);
        while lock(&sessions.entries)[0].active != 2 {
            assert!(Instant::now() < until);
            std::thread::sleep(Duration::from_millis(1));
        }
        let invalid = Err(ToolError::invalid("provenance", "must be stated"));
        assert_eq!(
            sessions
                .run("one", id.as_deref(), true, invalid, tools, |_| panic!(
                    "invalid write"
                ))
                .unwrap_err()
                .0,
            400
        );
        let third = sessions.clone();
        let write = seen.clone();
        let writing = std::thread::spawn(move || {
            third.run("one", third_id.as_deref(), true, Ok(()), tools, |_| {
                lock(&write).push(2);
                Ok(Value::Null)
            })
        });
        while lock(&sessions.entries)[0].active != 3 {
            assert!(Instant::now() < until);
            std::thread::sleep(Duration::from_millis(1));
        }
        release.send(()).unwrap();
        running.join().unwrap().unwrap();
        evidence.join().unwrap().unwrap();
        writing.join().unwrap().unwrap();
        assert_eq!(*lock(&seen), vec![1, 2]);
        if let Some(id) = id {
            assert!(sessions.close("one", &id).is_err());
        }
    }

    #[test]
    fn browsing_evidence_expires_only_to_admit_another_credential() {
        let sessions = Sessions::new();
        let browse =
            |name: &str| sessions.run(name, None, false, Ok(()), tools, |_| Ok(Value::Null));
        browse("one").unwrap();
        let original = lock(&sessions.entries)[0].tools.clone();
        lock(&sessions.entries)[0].used = Instant::now() - BROWSE_IDLE;
        sessions.reap();
        browse("one").unwrap();
        assert!(Arc::ptr_eq(&original, &lock(&sessions.entries)[0].tools));
        for i in 1..MAX_BROWSERS {
            browse(&i.to_string()).unwrap();
        }
        assert_eq!(browse("another").unwrap_err().0, 503);
        lock(&sessions.entries)[0].used = Instant::now() - BROWSE_IDLE;
        browse("another").unwrap();
        assert_eq!(Arc::strong_count(&original), 1);
    }

    #[test]
    fn a_composer_expires_after_five_idle_minutes_from_the_end_of_its_call() {
        let sessions = Sessions::new();
        let busy = sessions.open("one", "line", tools()).unwrap();
        let idle = sessions.open("one", "line", tools()).unwrap();
        let busy_id = busy["session"].as_str().unwrap();
        let idle_id = idle["session"].as_str().unwrap();
        assert_eq!(WRITE_IDLE, Duration::from_secs(300));
        let age_both = |seconds| {
            let past = Instant::now() - Duration::from_secs(seconds);
            for entry in lock(&sessions.entries).iter_mut() {
                entry.used = past;
            }
        };
        age_both(240);
        sessions.reap();
        // Inspect the table directly because count() would sweep it again.
        assert_eq!(lock(&sessions.entries).len(), 2);
        sessions
            .run("one", Some(busy_id), false, Ok(()), tools, |_| {
                // Both composers were last used five minutes ago. Only this
                // one's call is still running when the reaper visits.
                age_both(300);
                sessions.reap();
                assert_eq!(lock(&sessions.entries).len(), 1);
                assert_eq!(sessions.close("one", idle_id), Err(missing()));
                Ok(Value::Null)
            })
            .unwrap();
        // Ending the read restarts the idle timer. The expired id must not
        // fall back to a new browsing session of the same credential.
        sessions.reap();
        assert_eq!(lock(&sessions.entries).len(), 1);
        let write = |id| sessions.run("one", Some(id), true, Ok(()), tools, |_| Ok(Value::Null));
        assert_eq!(write(idle_id), Err((404, missing())));
        assert_eq!(lock(&sessions.entries).len(), 1);
        write(busy_id).unwrap();
        assert_eq!(sessions.count("line"), (0, 0));
    }

    #[test]
    fn simultaneous_composers_reserve_only_their_own_write() {
        let sessions = Arc::new(Sessions::new());
        let first = sessions.open("one", "line", tools()).unwrap();
        let second = sessions.open("one", "line", tools()).unwrap();
        let first_id = first["session"].as_str().unwrap();
        let second_id = second["session"].as_str().unwrap();

        let (entered, started) = std::sync::mpsc::channel();
        let (release, wait) = std::sync::mpsc::channel();
        let other = sessions.clone();
        let id = first_id.to_string();
        let writer = std::thread::spawn(move || {
            other.run("one", Some(&id), true, Ok(()), tools, |_| {
                entered.send(()).unwrap();
                wait.recv_timeout(Duration::from_secs(30)).unwrap();
                Ok(Value::Null)
            })
        });
        started.recv_timeout(Duration::from_secs(30)).unwrap();
        let submit = |id| sessions.run("one", Some(id), true, Ok(()), tools, |_| Ok(Value::Null));
        let duplicate = submit(first_id).unwrap_err();
        assert_eq!(duplicate.0, 403);
        assert_eq!(duplicate.1.code, "refused");
        submit(second_id).unwrap();
        assert_eq!(submit(second_id), Err((404, missing())));
        assert_eq!(sessions.count("line"), (1, 1));
        release.send(()).unwrap();
        writer.join().unwrap().unwrap();
        assert_eq!(submit(first_id), Err((404, missing())));
        assert_eq!(sessions.count("line"), (0, 0));
    }

    #[test]
    fn a_refusal_allows_retry_but_cancel_and_success_close_the_session() {
        let sessions = Sessions::new();
        let opened = sessions.open("one", "line", tools()).unwrap();
        let id = opened["session"].as_str().unwrap();
        let write = || sessions.run("one", Some(id), true, Ok(()), tools, |_| Ok(Value::Null));
        assert!(sessions.close("other", id).is_err());
        let refused = sessions.run("one", Some(id), true, Ok(()), tools, |_| {
            assert_eq!(write().unwrap_err().0, 403);
            Err(ToolError::refused("try again"))
        });
        assert_eq!(refused.unwrap_err().0, 403);
        write().unwrap();
        assert_eq!(write().unwrap_err().0, 404);
        let other = sessions.open("one", "line", tools()).unwrap();
        let id = other["session"].as_str().unwrap();
        sessions
            .run("one", Some(id), false, Ok(()), tools, |_| {
                sessions.close("one", id)?;
                assert_eq!(sessions.count("line"), (1, 1));
                Ok(Value::Null)
            })
            .unwrap();
        assert_eq!(sessions.count("line"), (0, 0));
    }

    #[cfg(panic = "unwind")]
    #[test]
    fn unwinding_releases_the_reader_and_closes_an_abandoned_write() {
        let sessions = Sessions::new();
        let result = sessions.read("graph", || panic!("interrupted read"));
        let error = result.unwrap_err();
        assert_eq!(error.code, "internal");
        assert_eq!(error.message, "internal: GET /api/graph panicked");
        assert_eq!(*lock(&sessions.readers.used), 0);
        let opened = sessions.open("one", "line", tools()).unwrap();
        let id = opened["session"].as_str().unwrap();
        let failed = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let _ = sessions.run("one", Some(id), true, Ok(()), tools, |_| {
                panic!("abandoned")
            });
        }));
        assert!(failed.is_err());
        assert_eq!(sessions.count("line"), (0, 0));
    }
}
