//! Live agent activity (issue 34, milestone M4): every tool call a server runs is
//! recorded as one small [`Event`] in a bounded ring buffer under `index/`, and read back
//! live or from a cursor, cut down to what one viewer may see.
//!
//! ```text
//!  stdio server ─┐                                         ┌─ EventHub (the UI's server)
//!  HTTP server  ─┼─ Handler::run ─ record ─▶ index/events-v1.sqlite ─▶ poll ─▶ Subscription
//!  /api/<tool>  ─┘   (server.rs)    (one thread a process)              (any process)  │
//!                                                                     Viewer::view ◀─┘
//!                                                                          │
//!                                                              SseStream (/api/events)
//! ```
//!
//! **Who records.** [`record`] is called by `Handler::run` in `server.rs` for every
//! tool call it runs, whatever the transport: an MCP call over stdio or over HTTP, and a
//! call of the web UI's `/api/<tool>`, which goes through the same handler. It never
//! waits on SQLite: the event is handed to one recorder thread per process, which writes
//! the events of all its roots in batches. When that thread falls behind, events are
//! dropped and counted, and the call is not slowed.
//!
//! **Where.** `index/events-v1.sqlite`, a file of its own beside the catalog
//! ([`store`]). Every server process on a root writes into it, so one UI server sees the
//! calls of every stdio and HTTP server of the root. It is bounded: at most
//! [`PER_SESSION`] events of one session, [`MAX_EVENTS`] in all, none older than
//! [`KEEP`]. It holds no note text (a `note_append` is recorded by its place and the ids
//! of its new lines) and nothing a tool reads: no tool answer depends on it.
//!
//! **Disposable.** Like everything under `index/` it is derived. Deleting it, or the
//! whole of `index/`, loses live history and nothing else: the recorders and hubs notice
//! the file is gone, a new one is made with a new epoch, and a subscriber is told to
//! start over ([`Item::Reset`]).
//!
//! **Who sees what.** A [`Viewer`] is a chain and the config that says what it reaches.
//! An event is shown to a viewer only when the call was the viewer's own, or made by an
//! agent the viewer owns (the chain rule of `docs/ui/DESIGN.md`, section 8.6). What is
//! shown is then cut to the vaults the viewer reads now, decided by
//! [`crate::access::reach`], the function every MCP call is checked with: a place in a
//! vault outside reach is left out, counts are recounted without it, and search ranks
//! are renumbered so that no gap betrays it.
//!
//! **Reading.** [`EventHub`] watches the file (and is woken at once by a recorder in its
//! own process). [`EventHub::subscribe`] gives a [`Subscription`] that yields the events
//! after a [`Cursor`], first those already recorded and then new ones as they come, and
//! [`EventHub::replay`] reads a page of them. [`sse`] turns a subscription into a
//! `text/event-stream` body whose event ids are cursors, so a client that reconnects
//! with `Last-Event-ID` resumes where it was.
//!
//! | File | Holds |
//! |---|---|
//! | [`record`] | What a call is recorded as: places, counts, the summary of its arguments |
//! | [`store`] | The SQLite ring buffer |
//! | [`view`] | [`Viewer`]: the chain rule and the cut to read reach |
//! | [`hub`] | [`EventHub`], [`Subscription`], [`Cursor`] and replay |
//! | [`sse`] | The server-sent events encoder and response body |

pub mod hub;
pub mod record;
pub mod sse;
pub mod store;
pub mod view;

#[cfg(test)]
mod tests;

use std::time::Duration;

use serde::{Deserialize, Serialize};

pub use hub::{Cursor, EventHub, Item, Recent, Replay, Start, Subscription};
pub use record::{Call, dropped, flush, record};
pub use view::{Viewer, ViewerSource};

/// The file under `index/` that holds the events. The version is in the name, so that
/// two binaries that store events differently never share, or delete, one file.
pub const EVENTS_FILE: &str = "events-v1.sqlite";

/// The most events kept of one session: the newest are kept.
pub const PER_SESSION: usize = 1_000;
/// The most events kept in all, over every session of the root.
pub const MAX_EVENTS: usize = 5_000;
/// How long an event is kept.
pub const KEEP: Duration = Duration::from_secs(24 * 60 * 60);
/// The most places one event lists under `touched`. Counts are kept in full.
pub const MAX_TOUCHED: usize = 50;
/// The longest `args_summary`, in characters.
pub const SUMMARY_CHARS: usize = 200;
/// The longest error message an event keeps, in characters.
pub const MESSAGE_CHARS: usize = 300;

/// How a call reached the server.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Transport {
    /// MCP over standard input and output.
    Stdio,
    /// MCP over streamable HTTP, or the web UI's API.
    Http,
}

/// Where a call came from when it was not an agent's: `ui` for the web UI's own calls,
/// which a viewer may choose to hide.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Via {
    Ui,
}

/// What kind of thing a [`Place`] is.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum PlaceKind {
    /// A note, or one line of it: `vault`, `note`, and maybe `line_id`.
    Note,
    /// A file of a repository, or a span or symbol in it: `repo`, `path`, maybe `symbol`.
    Code,
    /// A whole commit: `repo` and `commit`.
    Commit,
    /// A repository, or a directory in one: `repo`, maybe `path`.
    Repo,
}

/// A place a call started from or touched (`Place` in `docs/ui/DESIGN.md`, section 16).
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
pub struct Place {
    pub kind: PlaceKind,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub vault: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub note: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub line_id: Option<String>,
    /// A search hit's place among the hits the viewer sees, from 1.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rank: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub repo: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub path: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub symbol: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub commit: Option<String>,
}

impl Place {
    /// A note, or a line of it when `line_id` is given.
    pub fn note(vault: Option<String>, note: String, line_id: Option<String>) -> Place {
        Place {
            kind: PlaceKind::Note,
            vault,
            note: Some(note),
            line_id,
            ..Place::empty(PlaceKind::Note)
        }
    }

    /// A file of a repository, or a symbol in it.
    pub fn code(repo: String, path: String, symbol: Option<String>) -> Place {
        Place {
            repo: Some(repo),
            path: Some(path),
            symbol,
            ..Place::empty(PlaceKind::Code)
        }
    }

    fn empty(kind: PlaceKind) -> Place {
        Place {
            kind,
            vault: None,
            note: None,
            line_id: None,
            rank: None,
            repo: None,
            path: None,
            symbol: None,
            commit: None,
        }
    }
}

/// How much a call found, counted over what the viewer may see.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Counts {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hits: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub edges: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lines: Option<u32>,
}

/// What a `note_append` wrote: its note and the ids of the new lines.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Write {
    pub vault: String,
    pub note: String,
    pub line_ids: Vec<String>,
}

/// Why a call failed: its error code (contract 3.3) and, to the caller itself only, the
/// message it was given.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Failure {
    pub code: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub message: Option<String>,
}

/// One tool call as one viewer may see it (`Event` in `docs/ui/DESIGN.md`, section 16,
/// with `transport`, `client` and `error` besides).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Event {
    /// Its place in the root's event file; with the file's epoch, its [`Cursor`].
    pub seq: u64,
    /// When the call finished: RFC 3339 in UTC, to the millisecond.
    pub t: String,
    /// The write-log session of the call (contract 5.2).
    pub session: String,
    pub tool: String,
    pub ok: bool,
    /// How long the tool ran, in milliseconds.
    pub ms: u64,
    pub transport: Transport,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub via: Option<Via>,
    /// The caller's chain, first the identity the work is for, last the actor.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub chain: Option<Vec<String>>,
    /// The client's name and version, as it reported them.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub client: Option<String>,
    /// The query or the target, at most [`SUMMARY_CHARS`] characters.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub args_summary: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub counts: Option<Counts>,
    /// The note or code the call started from.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub subject: Option<Place>,
    /// What the answer served, at most [`MAX_TOUCHED`] places.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub touched: Vec<Place>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub write: Option<Write>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<Failure>,
}

/// RFC 3339 in UTC to the millisecond, `2026-12-21T10:04:05.123Z`, of milliseconds since
/// the Unix epoch.
pub(crate) fn format_millis(ms: i64) -> String {
    let seconds = crate::util::format_rfc3339(ms.div_euclid(1000));
    // `...:05Z` becomes `...:05.123Z`.
    let stem = seconds.strip_suffix('Z').unwrap_or(&seconds);
    format!("{stem}.{:03}Z", ms.rem_euclid(1000))
}

/// Milliseconds since the Unix epoch, now.
pub(crate) fn now_millis() -> i64 {
    millis_of(std::time::SystemTime::now())
}

/// Milliseconds since the Unix epoch of `time`.
pub(crate) fn millis_of(time: std::time::SystemTime) -> i64 {
    match time.duration_since(std::time::UNIX_EPOCH) {
        Ok(d) => i64::try_from(d.as_millis()).unwrap_or(i64::MAX),
        Err(e) => -i64::try_from(e.duration().as_millis()).unwrap_or(i64::MAX),
    }
}
