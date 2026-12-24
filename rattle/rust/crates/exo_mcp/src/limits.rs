//! The counters the hosted server limits callers with (contract 7.4), without their
//! locks: refused tokens in a window, live exchanged credentials for each issued one,
//! and how many sessions fit. Ported from `src/mcp/http.rs` of the Rust reference; the
//! caller passes the time in, so every rule here is a function of its arguments.

use std::time::{Duration, Instant};

/// Refused tokens for one source and credential id before both are refused unread.
pub const MAX_FAILED_ATTEMPTS: u32 = 10;
/// Refused tokens from one source before the source is refused unread.
pub const MAX_FAILED_PER_SOURCE: u32 = 100;
/// How long a count of failures lasts, and how long the refusal after it.
pub const FAILED_ATTEMPT_WINDOW: Duration = Duration::from_secs(60);
/// No `401` or `429` is sent sooner than this after its request arrived.
pub const REFUSAL_FLOOR: Duration = Duration::from_millis(100);
/// Exchanges for one issued credential and its line in a window.
pub const MAX_EXCHANGES_PER_WINDOW: u32 = 10;
/// Live credentials exchanged from one issued credential.
pub const MAX_LIVE_EXCHANGED: usize = 64;
/// The most keys a counter holds; past it the oldest that is not refused gives way.
pub const MAX_COUNTED_IDS: usize = 4096;
/// Sessions for one issued credential and those exchanged from it.
pub const MAX_SESSIONS_PER_LINE: usize = 32;
/// Sessions in all.
pub const MAX_SESSIONS: usize = 128;
/// File descriptors a session is taken to need.
pub const DESCRIPTORS_PER_SESSION: usize = 2;
/// A session with no request for this long is closed.
pub const SESSION_IDLE: Duration = Duration::from_secs(300);
/// The largest `POST /mcp` body.
pub const MAX_BODY: usize = 4 * 1024 * 1024;
/// The largest `POST /credential/exchange` body.
pub const EXCHANGE_BODY_LIMIT: usize = 16 * 1024;
/// The tool calls that may wait behind the running one in a session over HTTP; one more
/// is answered `refused` at once.
pub const MAX_WAITING_CALLS: usize = 32;
/// How long a stopping server waits for the calls it has.
pub const CALLS_GRACE: Duration = Duration::from_secs(35);

#[derive(Clone, Debug)]
struct Window {
    key: String,
    start: Instant,
    failures: u32,
}

impl Window {
    fn end(&self, length: Duration) -> Instant {
        match self.start.checked_add(length) {
            Some(end) => end,
            None => self.start,
        }
    }
}

/// Failures counted by key in windows of fixed length.
#[derive(Clone, Debug)]
pub struct Attempts {
    windows: Vec<Window>,
    limit: u32,
    window: Duration,
    capacity: usize,
}

impl Attempts {
    pub fn new(limit: u32) -> Attempts {
        Attempts::with(limit, FAILED_ATTEMPT_WINDOW, MAX_COUNTED_IDS)
    }

    pub fn with(limit: u32, window: Duration, capacity: usize) -> Attempts {
        Attempts {
            windows: Vec::new(),
            limit,
            window,
            capacity,
        }
    }

    pub fn len(&self) -> usize {
        self.windows.len()
    }

    pub fn is_empty(&self) -> bool {
        self.windows.is_empty()
    }

    fn find(&self, key: &str) -> Option<usize> {
        self.windows.iter().position(|w| w.key == key)
    }

    /// How long `key` is still refused, when it is.
    pub fn blocked(&self, key: &str, now: Instant) -> Option<Duration> {
        let window = self.windows.get(self.find(key)?)?;
        let end = window.end(self.window);
        if window.failures >= self.limit && now < end {
            Some(end.saturating_duration_since(now))
        } else {
            None
        }
    }

    /// Counts one failure. True when this one reached the limit.
    ///
    /// When the counter is full, windows that are over go first, then the oldest key
    /// that is not refused; if every key is refused the failure is not counted, so
    /// that a flood of new keys cannot unlock an old one.
    pub fn failed(&mut self, key: &str, now: Instant) -> bool {
        if self.windows.len() >= self.capacity && self.find(key).is_none() {
            let length = self.window;
            self.windows.retain(|w| now < w.end(length));
            if self.windows.len() >= self.capacity {
                let mut oldest: Option<usize> = None;
                for (i, window) in self.windows.iter().enumerate() {
                    if window.failures >= self.limit {
                        continue;
                    }
                    let older = match oldest.and_then(|at| self.windows.get(at)) {
                        Some(best) => window.start < best.start,
                        None => true,
                    };
                    if older {
                        oldest = Some(i);
                    }
                }
                match oldest {
                    Some(at) => {
                        self.windows.swap_remove(at);
                    }
                    None => return false,
                }
            }
        }
        let at = match self.find(key) {
            Some(at) => at,
            None => {
                self.windows.push(Window {
                    key: key.to_string(),
                    start: now,
                    failures: 0,
                });
                self.windows.len().saturating_sub(1)
            }
        };
        let length = self.window;
        let limit = self.limit;
        let Some(window) = self.windows.get_mut(at) else {
            return false;
        };
        if now >= window.end(length) {
            window.start = now;
            window.failures = 0;
        }
        window.failures = window.failures.saturating_add(1);
        window.failures == limit
    }

    /// Forgets `key`: a token that was accepted clears its count.
    pub fn succeeded(&mut self, key: &str) {
        if let Some(at) = self.find(key) {
            self.windows.swap_remove(at);
        }
    }
}

/// A wait in whole seconds, rounded up, for `Retry-After`.
pub fn whole_seconds(wait: Duration) -> u64 {
    wait.as_secs()
        .saturating_add(u64::from(wait.subsec_nanos() > 0))
}

/// For each issued credential, when its live exchanged credentials expire.
#[derive(Clone, Debug, Default)]
pub struct Lines {
    live: Vec<(String, Vec<i64>)>,
    limit: usize,
}

impl Lines {
    pub fn new() -> Lines {
        Lines::with_limit(MAX_LIVE_EXCHANGED)
    }

    pub fn with_limit(limit: usize) -> Lines {
        Lines {
            live: Vec::new(),
            limit,
        }
    }

    fn find(&self, top: &str) -> Option<usize> {
        self.live.iter().position(|(key, _)| key == top)
    }

    /// Counts a credential that already exists (at start, or after a prune).
    pub fn note(&mut self, top: &str, expires: i64) {
        match self.find(top) {
            Some(at) => {
                if let Some((_, line)) = self.live.get_mut(at) {
                    line.push(expires);
                }
            }
            None => self.live.push((top.to_string(), vec![expires])),
        }
    }

    pub fn clear(&mut self) {
        self.live.clear();
    }

    /// How many are counted for `top`.
    pub fn count(&self, top: &str) -> usize {
        match self.find(top).and_then(|at| self.live.get(at)) {
            Some((_, line)) => line.len(),
            None => 0,
        }
    }

    /// Takes a place for an exchange about to be made, which would expire at `until`.
    /// `Err` is the seconds until a place frees, at least one.
    pub fn reserve(&mut self, top: &str, now: i64, until: i64) -> Result<(), u64> {
        let at = match self.find(top) {
            Some(at) => at,
            None => {
                self.live.push((top.to_string(), Vec::new()));
                self.live.len().saturating_sub(1)
            }
        };
        let limit = self.limit;
        let Some((_, line)) = self.live.get_mut(at) else {
            return Err(1);
        };
        line.retain(|expires| *expires > now);
        if line.len() >= limit {
            let mut soonest = now;
            if let Some(min) = line.iter().copied().min() {
                soonest = min;
            }
            let wait = soonest.saturating_sub(now);
            let seconds = if wait > 0 { wait as u64 } else { 0 };
            return Err(seconds.max(1));
        }
        line.push(until);
        Ok(())
    }

    /// Settles a reserved place: the made credential's expiry replaces the reserved
    /// one, or the place is given back when nothing was made.
    pub fn settle(&mut self, top: &str, until: i64, made: Option<i64>) {
        let Some(at) = self.find(top) else {
            return;
        };
        let mut empty = false;
        if let Some((_, line)) = self.live.get_mut(at) {
            if let Some(i) = line.iter().position(|expires| *expires == until) {
                match made {
                    Some(expires) => {
                        if let Some(slot) = line.get_mut(i) {
                            *slot = expires;
                        }
                    }
                    None => {
                        line.swap_remove(i);
                    }
                }
            }
            empty = line.is_empty();
        }
        if empty {
            self.live.swap_remove(at);
        }
    }
}

/// How many sessions the server holds at once.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SessionCaps {
    pub total: usize,
    pub per_line: usize,
}

impl SessionCaps {
    /// The caps for a process with `free` file descriptors to spare: half of them go
    /// to sessions, and one line may hold half of those.
    pub fn for_free_descriptors(free: usize) -> SessionCaps {
        let total = (free / 2 / DESCRIPTORS_PER_SESSION).clamp(2, MAX_SESSIONS);
        SessionCaps {
            total,
            per_line: (total / 2).min(MAX_SESSIONS_PER_LINE),
        }
    }

    /// The contract's caps: 128 sessions, 32 for a line.
    pub fn contract() -> SessionCaps {
        SessionCaps {
            total: MAX_SESSIONS,
            per_line: MAX_SESSIONS_PER_LINE,
        }
    }
}

/// Why a new session is refused, when it is: the line's cap first, then the server's.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NoRoom {
    Line(usize),
    Server(usize),
}

impl NoRoom {
    pub fn status(self) -> u16 {
        match self {
            NoRoom::Line(_) => 429,
            NoRoom::Server(_) => 503,
        }
    }

    pub fn message(self) -> String {
        match self {
            NoRoom::Line(cap) => format!(
                "this credential, and those exchanged from the same issued credential, have {cap} sessions open (MCP sessions and the web UI's write sessions together), the most they may; end one (DELETE /mcp with its Mcp-Session-Id) or wait until one has had no request for five minutes"
            ),
            NoRoom::Server(cap) => {
                format!(
                    "the server has {cap} sessions open (MCP sessions and the web UI's write sessions together), the most it serves at once; try again later"
                )
            }
        }
    }
}

/// Whether one more session fits, given how many the line and the server have.
pub fn no_room(mine: usize, all: usize, caps: SessionCaps) -> Option<NoRoom> {
    if mine >= caps.per_line {
        return Some(NoRoom::Line(caps.per_line));
    }
    if all >= caps.total {
        return Some(NoRoom::Server(caps.total));
    }
    None
}
