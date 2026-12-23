//! Credential-bound browsing and composer sessions. The registry lock only protects
//! membership and reservations. Each session serializes calls on its own tools.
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
            writing: false,
            closed: false,
            tools: Arc::new(Mutex::new(tools)),
        }
    }
}

pub(crate) struct Sessions<T: ToolSet> {
    entries: Mutex<Vec<Entry<T>>>,
    readers: Mutex<usize>,
    available: std::sync::Condvar,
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
            readers: Mutex::new(0),
            available: std::sync::Condvar::new(),
        }
    }

    /// The index-wide read routes have a separate budget of four concurrent calls.
    pub(super) fn read(&self, run: impl FnOnce() -> ToolResult) -> ToolResult {
        let mut readers = lock(&self.readers);
        while *readers >= 4 {
            readers = self
                .available
                .wait(readers)
                .unwrap_or_else(|e| e.into_inner());
        }
        *readers += 1;
        drop(readers);
        let result = run();
        *lock(&self.readers) -= 1;
        self.available.notify_one();
        result
    }

    fn sweep(&self) -> std::sync::MutexGuard<'_, Vec<Entry<T>>> {
        let mut entries = lock(&self.entries);
        entries.retain(|entry| {
            let idle = if entry.id.is_some() {
                WRITE_IDLE
            } else {
                BROWSE_IDLE
            };
            entry.active > 0 || (!entry.closed && entry.used.elapsed() < idle)
        });
        entries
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
        let mut entries = self.sweep();
        for entry in entries.iter_mut() {
            if !entry.closed && entry.owner == owner && entry.id.as_deref() == Some(id) {
                entry.closed = true;
                return Ok(Value::Object(Map::new()));
            }
        }
        Err(missing())
    }

    pub(super) fn run(
        &self,
        owner: &str,
        id: Option<&str>,
        write: bool,
        create: impl FnOnce() -> SessionTools<T>,
        call: impl FnOnce(&mut SessionTools<T>) -> ToolResult,
    ) -> Result<Value, (u16, ToolError)> {
        let mut entries = self.sweep();
        let found = entries
            .iter()
            .position(|e| !e.closed && e.owner == owner && e.id.as_deref() == id);
        let index = match found {
            Some(index) => index,
            None if id.is_some() => return Err((404, missing())),
            None => {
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
        if entry.active > MAX_WAITING {
            return Err((
                403,
                ToolError::refused("too many calls waiting in this session"),
            ));
        }
        entry.writing |= writing;
        entry.active += 1;
        let tools = entry.tools.clone();
        drop(entries);

        let result = call(&mut lock(&tools));
        let mut entries = lock(&self.entries);
        // Active sessions remain in the registry, even when deleted during the call.
        if let Some(entry) = entries.iter_mut().find(|e| Arc::ptr_eq(&e.tools, &tools)) {
            entry.active -= 1;
            entry.used = Instant::now();
            if writing {
                entry.writing = false;
                entry.closed |= result.is_ok();
            }
        }
        result.map_err(|e| (super::status_of(&e.code), e))
    }
}

/// Enforced here before MCP's schema and write path. A person can never set a model.
pub(super) fn ui_write(caller: &Caller, args: &mut Map) -> Result<(), ToolError> {
    if caller.chain.len() != 1 || !caller.actor().is_person() {
        return Err(ToolError::refused(&format!(
            "the UI writes only as a person, a chain of one person:<name>; {} is not one: an agent writes over MCP",
            caller.chain
        )));
    }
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
