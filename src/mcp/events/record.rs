//! What a tool call is recorded as ([`Recorded`]), and the recorder that writes it.
//!
//! [`record`] runs on the call's own thread, after the tool has answered and before the
//! answer is sent. It reads the arguments and the answer for places and counts, keeps
//! no note text, and hands the result to one recorder thread per process, without
//! waiting: a full queue drops the event ([`dropped`] counts them), so recording never
//! slows a call. The thread writes the events of every root of the process in batches
//! ([`super::store::EventStore::append`]) and then wakes the hubs of this process that
//! watch the same file.
//!
//! What is kept of a call, and how a viewer's cut later treats it:
//!
//! | Kept | From | Shown to a viewer when |
//! |---|---|---|
//! | `touched` | every location in the answer, in order, at most [`MAX_TOUCHED`] | its vault is read (code always) |
//! | tallies | hits, edges, lines, each under the vaults it involves | every one of those vaults is read |
//! | `subject` | the answer's place (`read`, `note_append`), else the arguments' | as `touched` |
//! | summary | the query or target as the caller wrote it, with the vaults it names | every vault it names is read, and none is unknown |
//! | `write` | a `note_append` answer: place and new line ids, never text | its vault is read |
//! | `error` | the error code, and the message with the root's place removed | the code always; the message to the caller itself |

use std::collections::{BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, SyncSender, TrySendError};
use std::sync::{Arc, Mutex, OnceLock, Weak};
use std::time::{Duration, Instant, SystemTime};

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use super::store::EventStore;
use super::{
    EVENTS_FILE, MAX_TOUCHED, MESSAGE_CHARS, Place, PlaceKind, SUMMARY_CHARS, Transport, Write,
    format_millis, millis_of,
};
use crate::access::{Caller, default_write_vault};
use crate::error::Error;
use crate::store::Root;

/// One tool call, as [`record`] is given it.
pub struct Call<'a> {
    /// The tool's name. A call to a name that is no tool is recorded too, as a failure.
    pub tool: &'a str,
    /// The arguments as the client sent them.
    pub args: &'a Value,
    /// The answer, or the error the client is given.
    pub outcome: std::result::Result<&'a Value, &'a Error>,
    /// Who called; `None` for a session without a caller.
    pub caller: Option<&'a Caller>,
    /// The write-log session of the call.
    pub session: &'a str,
    /// The client's name and version, as it reported them.
    pub client: Option<&'a str>,
    pub transport: Transport,
    /// A call of the web UI itself.
    pub via_ui: bool,
    /// How long the tool ran.
    pub elapsed: Duration,
    /// When it finished.
    pub finished: SystemTime,
}

/// The vaults a part of an event involves, for the viewer's cut.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub(crate) struct Scope {
    /// Every vault named. Empty when only code is.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub vaults: Vec<String>,
    /// A note is named whose vault is not known (a failed call that named a note by
    /// path and no vault): no viewer is shown it.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub unknown: bool,
}

/// The query or target of a call as its caller wrote it.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub(crate) struct Summary {
    pub text: String,
    #[serde(flatten)]
    pub scope: Scope,
}

/// Counts of what a call found that involve one set of vaults.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub(crate) struct Tally {
    /// Sorted, without repeats. Empty for code.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub vaults: Vec<String>,
    #[serde(default, skip_serializing_if = "is_zero")]
    pub hits: u32,
    #[serde(default, skip_serializing_if = "is_zero")]
    pub edges: u32,
    #[serde(default, skip_serializing_if = "is_zero")]
    pub lines: u32,
}

fn is_zero(n: &u32) -> bool {
    *n == 0
}

/// Which count a tally adds to.
#[derive(Clone, Copy)]
enum Count {
    Hits,
    Edges,
    Lines,
}

/// An error as it is kept: the code, and the message with the root's place removed.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub(crate) struct Kept {
    pub code: String,
    pub message: String,
}

/// One call as the event file stores it, before any viewer's cut. The JSON of this is
/// the `body` column ([`super::store`]).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub(crate) struct Recorded {
    /// Milliseconds since the Unix epoch at which the call finished.
    pub t_ms: i64,
    pub session: String,
    pub transport: Transport,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub ui: bool,
    pub tool: String,
    pub ok: bool,
    pub ms: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub chain: Option<Vec<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub client: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub summary: Option<Summary>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub tallies: Vec<Tally>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub subject: Option<Place>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub touched: Vec<Place>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub write: Option<Write>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<Kept>,
}

impl Recorded {
    /// What `call` is recorded as. `root` is used only to take its place on the
    /// machine out of an error message.
    pub(crate) fn of(root: &Root, call: &Call<'_>) -> Recorded {
        let mut found = Found::default();
        let ok = call.outcome.is_ok();
        if let Ok(answer) = call.outcome {
            found.read_answer(call.tool, answer);
        }
        let args = call.args.as_object();
        let subject = found
            .subject
            .take()
            .or_else(|| args.and_then(|a| subject_of_args(call.tool, a, call.caller, &found)));
        let answer = call.outcome.ok();
        let summary = args.and_then(|a| summary_of(call.tool, a, answer, subject.as_ref()));
        let error = call.outcome.err().map(|error| kept_error(root, error));
        Recorded {
            t_ms: millis_of(call.finished),
            session: call.session.to_string(),
            transport: call.transport,
            ui: call.via_ui,
            tool: cut_chars(call.tool, 64),
            ok,
            ms: u64::try_from(call.elapsed.as_millis()).unwrap_or(u64::MAX),
            chain: call.caller.map(|c| c.chain.to_strings()),
            client: call.client.map(|c| cut_chars(c, 128)),
            summary,
            tallies: found.tallies(),
            subject,
            touched: found.touched,
            write: found.write,
            error,
        }
    }

    /// When the call finished, as the event says it.
    pub(crate) fn t(&self) -> String {
        format_millis(self.t_ms)
    }
}

/// The places and counts read from an answer.
#[derive(Default)]
struct Found {
    subject: Option<Place>,
    touched: Vec<Place>,
    seen: BTreeSet<Place>,
    tallies: HashMap<Vec<String>, Tally>,
    write: Option<Write>,
}

impl Found {
    fn read_answer(&mut self, tool: &str, answer: &Value) {
        let Some(map) = answer.as_object() else {
            return;
        };
        match tool {
            "search" => {
                let mut rank = 0u32;
                for hit in array(map, "hits") {
                    let Some(place) = hit.get("loc").and_then(place_of_loc) else {
                        continue;
                    };
                    rank = rank.saturating_add(1);
                    self.count(Count::Hits, vaults_of([&place]), 1);
                    self.touch(Place {
                        rank: Some(rank),
                        ..place
                    });
                }
            }
            "read" => {
                if let Some(place) = map.get("loc").and_then(place_of_loc) {
                    let lines = map
                        .get("text")
                        .and_then(Value::as_str)
                        .map_or(0, |text| text.lines().count());
                    self.count(
                        Count::Lines,
                        vaults_of([&place]),
                        u32::try_from(lines).unwrap_or(u32::MAX),
                    );
                    self.subject = Some(place);
                }
                for (key, value) in map {
                    if key != "loc" {
                        self.walk(value);
                    }
                }
            }
            "links" => {
                for edge in array(map, "edges") {
                    let ends: Vec<Place> = ["from", "to"]
                        .into_iter()
                        .filter_map(|end| edge.get(end).and_then(place_of_end))
                        .collect();
                    self.count(Count::Edges, vaults_of(ends.iter()), 1);
                    for end in ends {
                        self.touch(end);
                    }
                }
            }
            "symbol" => {
                let symbols = array(map, "symbols").count();
                let edges = array(map, "edges").count();
                self.count(Count::Hits, Vec::new(), clamp(symbols));
                self.count(Count::Edges, Vec::new(), clamp(edges));
                self.walk(answer);
            }
            "history" => {
                self.count(
                    Count::Hits,
                    Vec::new(),
                    clamp(array(map, "commits").count()),
                );
                self.walk(answer);
            }
            "note_append" => {
                let vault = map.get("vault").and_then(Value::as_str);
                let note = map.get("note").and_then(Value::as_str);
                if let (Some(vault), Some(note)) = (vault, note) {
                    let line_ids: Vec<String> = array(map, "written")
                        .filter_map(|w| w.get("line_id").and_then(Value::as_str))
                        .map(str::to_string)
                        .collect();
                    self.count(Count::Lines, vec![vault.to_string()], clamp(line_ids.len()));
                    self.subject =
                        Some(Place::note(Some(vault.to_string()), note.to_string(), None));
                    self.write = Some(Write {
                        vault: vault.to_string(),
                        note: note.to_string(),
                        line_ids,
                    });
                }
            }
            // `map` lists notes and code; `status` names nothing worth showing.
            "map" => self.walk(answer),
            _ => {}
        }
    }

    /// Adds every location in `value` to `touched`, in the order the answer holds them.
    fn walk(&mut self, value: &Value) {
        match value {
            Value::Object(map) => {
                if let Some(place) = place_of_loc(value) {
                    self.touch(place);
                    return;
                }
                for child in map.values() {
                    self.walk(child);
                }
            }
            Value::Array(items) => {
                for item in items {
                    self.walk(item);
                }
            }
            _ => {}
        }
    }

    fn touch(&mut self, place: Place) {
        if self.touched.len() >= MAX_TOUCHED {
            return;
        }
        let key = Place {
            rank: None,
            ..place.clone()
        };
        if self.seen.insert(key) {
            self.touched.push(place);
        }
    }

    fn count(&mut self, count: Count, vaults: Vec<String>, n: u32) {
        if n == 0 {
            return;
        }
        let tally = self.tallies.entry(vaults.clone()).or_insert_with(|| Tally {
            vaults,
            ..Tally::default()
        });
        let slot = match count {
            Count::Hits => &mut tally.hits,
            Count::Edges => &mut tally.edges,
            Count::Lines => &mut tally.lines,
        };
        *slot = slot.saturating_add(n);
    }

    fn tallies(&self) -> Vec<Tally> {
        let mut all: Vec<Tally> = self.tallies.values().cloned().collect();
        all.sort_by(|a, b| a.vaults.cmp(&b.vaults));
        all
    }
}

fn clamp(n: usize) -> u32 {
    u32::try_from(n).unwrap_or(u32::MAX)
}

fn array<'a>(map: &'a Map<String, Value>, key: &str) -> impl Iterator<Item = &'a Value> {
    map.get(key)
        .and_then(Value::as_array)
        .map(|items| items.iter())
        .into_iter()
        .flatten()
}

/// The vaults of the note places among `places`, sorted and without repeats.
fn vaults_of<'a>(places: impl IntoIterator<Item = &'a Place>) -> Vec<String> {
    let set: BTreeSet<String> = places
        .into_iter()
        .filter(|p| p.kind == PlaceKind::Note)
        // A note with no vault (no answer gives one; a hand-made body might) is counted
        // under "", which is no vault id: no viewer reads it, so no one is shown the
        // count.
        .map(|p| p.vault.clone().unwrap_or_default())
        .collect();
    set.into_iter().collect()
}

fn text(map: &Map<String, Value>, key: &str) -> Option<String> {
    map.get(key).and_then(Value::as_str).map(str::to_string)
}

fn only_keys(map: &Map<String, Value>, allowed: &[&str]) -> bool {
    map.keys().all(|key| allowed.contains(&key.as_str()))
}

/// A location of an answer as a place: the shapes [`crate::mcp::readset`] recognises.
fn place_of_loc(value: &Value) -> Option<Place> {
    let map = value.as_object()?;
    let has = |key: &str| map.get(key).is_some_and(Value::is_string);
    if has("note")
        && has("checksum")
        && only_keys(map, &["vault", "note", "checksum", "lines", "line_id"])
    {
        return Some(Place::note(
            text(map, "vault"),
            text(map, "note")?,
            text(map, "line_id"),
        ));
    }
    if has("repo") && has("path") && has("commit") {
        if !only_keys(map, &["repo", "path", "commit", "lines", "symbol"]) {
            return None;
        }
        return Some(Place::code(
            text(map, "repo")?,
            text(map, "path")?,
            text(map, "symbol"),
        ));
    }
    if has("repo") && has("commit") && only_keys(map, &["repo", "commit"]) {
        return Some(Place {
            repo: text(map, "repo"),
            commit: text(map, "commit"),
            ..Place::empty(PlaceKind::Commit)
        });
    }
    None
}

/// One end of a `links` edge: a location, or a whole repository.
fn place_of_end(value: &Value) -> Option<Place> {
    if let Some(place) = place_of_loc(value) {
        return Some(place);
    }
    let map = value.as_object()?;
    if only_keys(map, &["repo"]) {
        return Some(Place {
            repo: text(map, "repo"),
            ..Place::empty(PlaceKind::Repo)
        });
    }
    None
}

/// The place a call names in its arguments, when its answer did not say.
fn subject_of_args(
    tool: &str,
    args: &Map<String, Value>,
    caller: Option<&Caller>,
    found: &Found,
) -> Option<Place> {
    match tool {
        "read" | "links" => {
            if let Some(note) = text(args, "note") {
                let vault = text(args, "vault").or_else(|| {
                    // A note named without a vault: the vault of the line the walk
                    // started from, when the answer has it.
                    (tool == "links")
                        .then(|| {
                            found
                                .touched
                                .iter()
                                .find(|p| {
                                    p.kind == PlaceKind::Note && p.note.as_ref() == Some(&note)
                                })
                                .and_then(|p| p.vault.clone())
                        })
                        .flatten()
                });
                return Some(Place::note(vault, note, text(args, "line_id")));
            }
            let repo = text(args, "repo")?;
            match text(args, "path") {
                Some(path) => Some(Place::code(repo, path, text(args, "symbol"))),
                None => Some(Place {
                    repo: Some(repo),
                    ..Place::empty(PlaceKind::Repo)
                }),
            }
        }
        "note_append" => {
            let note = text(args, "note")?;
            // Without `vault` a write goes to the chain's own vault (contract 7.3).
            let vault = text(args, "vault")
                .or_else(|| caller.map(|c| default_write_vault(&c.chain).to_string()));
            Some(Place::note(vault, note, None))
        }
        "symbol" | "history" => {
            let repos = strings(args.get("repo"));
            let [repo] = repos.as_slice() else {
                return None;
            };
            let path = text(args, "path")?;
            if path.contains('*') {
                return None;
            }
            Some(Place::code(repo.clone(), path, text(args, "symbol")))
        }
        _ => None,
    }
}

/// A string or an array of strings, as a list.
fn strings(value: Option<&Value>) -> Vec<String> {
    match value {
        Some(Value::String(s)) => vec![s.clone()],
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect(),
        _ => Vec::new(),
    }
}

/// The query or target of a call, with the vaults it names or, for a search, covers.
fn summary_of(
    tool: &str,
    args: &Map<String, Value>,
    answer: Option<&Value>,
    subject: Option<&Place>,
) -> Option<Summary> {
    let code = |text: String| Summary {
        text,
        scope: Scope::default(),
    };
    let summary = match tool {
        "search" => {
            let query = text(args, "query")?;
            // The query is shown only to a viewer who reads every vault the search
            // covered: those its answer lists as searched (a glob, or no `vault` at
            // all, covers every vault of the caller's it matches), and those named.
            let named = strings(args.get("vault"));
            let mut vaults: BTreeSet<String> =
                named.iter().filter(|v| !v.contains('*')).cloned().collect();
            let searched = answer.and_then(|a| a.get("vaults"));
            vaults.extend(strings(searched));
            // With no list of the vaults searched (the call failed, or notes were not
            // searched), a search that may have looked in notes, under a glob or the
            // caller's default, could have covered any vault the caller reads.
            let notes = match args.get("scope") {
                Some(scope) => strings(Some(scope)).iter().any(|s| s == "notes"),
                None => true,
            };
            let unknown = searched.is_none()
                && notes
                && (named.is_empty() || named.iter().any(|v| v.contains('*')));
            Summary {
                text: query,
                scope: Scope {
                    vaults: vaults.into_iter().collect(),
                    unknown,
                },
            }
        }
        "read" | "links" | "note_append" => {
            if let Some(note) = text(args, "note") {
                // The vault the subject resolved to: the answer's, or the arguments'.
                let vault = subject
                    .filter(|p| p.kind == PlaceKind::Note)
                    .and_then(|p| p.vault.clone());
                let text = match (&vault, tool) {
                    (Some(vault), "note_append") => format!("{vault}: {note}"),
                    _ => note,
                };
                Summary {
                    text,
                    scope: Scope {
                        unknown: vault.is_none(),
                        vaults: vault.into_iter().collect(),
                    },
                }
            } else if let Some(anchor) = text(args, "anchor") {
                code(anchor)
            } else {
                let repo = text(args, "repo")?;
                let mut text = repo;
                if let Some(path) = args.get("path").and_then(Value::as_str) {
                    text.push(':');
                    text.push_str(path);
                }
                if let Some(symbol) = args.get("symbol").and_then(Value::as_str) {
                    text.push('#');
                    text.push_str(symbol);
                }
                code(text)
            }
        }
        "symbol" => code(text(args, "name").or_else(|| text(args, "path"))?),
        "map" => code(text(args, "node").filter(|n| !n.is_empty())?),
        "history" => {
            let op = text(args, "op").unwrap_or_default();
            let target = text(args, "query")
                .or_else(|| text(args, "symbol"))
                .or_else(|| text(args, "path"))
                .unwrap_or_default();
            code(format!("{op} {target}").trim().to_string())
        }
        _ => return None,
    };
    (!summary.text.is_empty()).then(|| Summary {
        text: cut_chars(&summary.text, SUMMARY_CHARS),
        ..summary
    })
}

/// The error a call's client was given, as an event keeps it.
fn kept_error(root: &Root, error: &Error) -> Kept {
    let body = error.to_json();
    let message = body["error"]["message"].as_str().unwrap_or_default();
    // The same scrubbing the client's copy had (`Handler::run`).
    let message = crate::mcp::without_root_paths(root, Error::internal(message.to_string()));
    let message = match message {
        Error::Internal(text) => text,
        other => other.to_string(),
    };
    Kept {
        code: error.code().to_string(),
        message: cut_chars(&message, MESSAGE_CHARS),
    }
}

/// `text` cut to at most `max` characters, with `…` at the end when it was cut.
pub(crate) fn cut_chars(text: &str, max: usize) -> String {
    match text.char_indices().nth(max.saturating_sub(1)) {
        Some((at, _)) if text[at..].chars().nth(1).is_some() => format!("{}…", &text[..at]),
        _ => text.to_string(),
    }
}

// ---------------------------------------------------------------------------
// The recorder
// ---------------------------------------------------------------------------

/// Events waiting for the recorder thread, at most. More are dropped.
const QUEUE: usize = 4_096;
/// The most events written in one transaction.
const BATCH: usize = 512;
/// An event file the recorder has not written for this long is closed.
const IDLE: Duration = Duration::from_secs(30);
/// The most event files the recorder keeps open at once; past it, the one written
/// longest ago is closed. A server has one root; a test process has many.
const MAX_OPEN: usize = 8;

/// Events dropped because the recorder's queue was full or its file could not be
/// written, since the process started.
static DROPPED: AtomicU64 = AtomicU64::new(0);

/// How many events this process has dropped: recording never waits, so an event is
/// dropped when the recorder falls behind or its file cannot be written.
pub fn dropped() -> u64 {
    DROPPED.load(Ordering::Relaxed)
}

/// One event on its way to a file.
struct Job {
    path: PathBuf,
    recorded: Recorded,
}

/// Records `call` in the event file of `root`. Never waits and never fails: an event
/// that cannot be queued is dropped and counted ([`dropped`]). Never panics.
pub fn record(root: &Root, call: &Call<'_>) {
    let made = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| Recorded::of(root, call)));
    let Ok(recorded) = made else {
        DROPPED.fetch_add(1, Ordering::Relaxed);
        return;
    };
    enqueue(super::store::events_path(root), recorded);
}

/// Hands one event to the recorder thread.
pub(crate) fn enqueue(path: PathBuf, recorded: Recorded) {
    let Some(sender) = recorder() else {
        DROPPED.fetch_add(1, Ordering::Relaxed);
        return;
    };
    // Counted before it is sent, so that the recorder never takes it below zero.
    UNWRITTEN.fetch_add(1, Ordering::AcqRel);
    match sender.try_send(Job { path, recorded }) {
        Ok(()) => {}
        Err(TrySendError::Full(_) | TrySendError::Disconnected(_)) => {
            UNWRITTEN.fetch_sub(1, Ordering::AcqRel);
            DROPPED.fetch_add(1, Ordering::Relaxed);
        }
    }
}

/// Events handed to the recorder thread and not yet written (or dropped).
static UNWRITTEN: AtomicU64 = AtomicU64::new(0);

/// Waits, at most `within`, until every event handed to the recorder thread has been
/// written (or dropped). True when none is left. A closing server calls it, so that
/// the events of its last calls are not lost with the process.
pub fn flush(within: Duration) -> bool {
    let deadline = Instant::now() + within;
    while UNWRITTEN.load(Ordering::Acquire) > 0 {
        if Instant::now() >= deadline {
            return false;
        }
        std::thread::sleep(Duration::from_millis(2));
    }
    true
}

/// The recorder thread's queue, started the first time it is needed. `None` when the
/// thread could not be started.
fn recorder() -> Option<&'static SyncSender<Job>> {
    static SENDER: OnceLock<Option<SyncSender<Job>>> = OnceLock::new();
    SENDER
        .get_or_init(|| {
            let (sender, receiver) = std::sync::mpsc::sync_channel(QUEUE);
            std::thread::Builder::new()
                .name("exograph-events".into())
                .spawn(move || run_recorder(receiver))
                .map(|_| sender)
                .map_err(|e| {
                    crate::mcp::server::log(format!(
                        "live activity is not recorded: the recorder thread did not start: {e}"
                    ));
                })
                .ok()
        })
        .as_ref()
}

/// The recorder thread: takes what is queued, up to [`BATCH`] at a time, writes each
/// file's events in one transaction, and wakes the hubs that watch it.
fn run_recorder(receiver: Receiver<Job>) {
    let mut open: HashMap<PathBuf, (EventStore, Instant)> = HashMap::new();
    let mut failures = Failures::default();
    loop {
        let first = match receiver.recv_timeout(IDLE) {
            Ok(job) => job,
            Err(RecvTimeoutError::Timeout) => {
                open.retain(|_, (_, used)| used.elapsed() < IDLE);
                continue;
            }
            Err(RecvTimeoutError::Disconnected) => return,
        };
        let mut batch: HashMap<PathBuf, Vec<Recorded>> = HashMap::new();
        batch.entry(first.path).or_default().push(first.recorded);
        let mut taken = 1;
        while taken < BATCH {
            let Ok(job) = receiver.try_recv() else {
                break;
            };
            batch.entry(job.path).or_default().push(job.recorded);
            taken += 1;
        }
        for (path, events) in batch {
            let count = events.len() as u64;
            match write_batch(&mut open, &path, &events) {
                Ok(()) => wake(&path),
                Err(e) => {
                    DROPPED.fetch_add(count, Ordering::Relaxed);
                    failures.report(&path, &e);
                }
            }
            UNWRITTEN.fetch_sub(count, Ordering::AcqRel);
        }
        open.retain(|_, (_, used)| used.elapsed() < IDLE);
    }
}

/// Writes `events` to the file at `path`, opening it, or making it again when it was
/// deleted or damaged since it was opened.
fn write_batch(
    open: &mut HashMap<PathBuf, (EventStore, Instant)>,
    path: &Path,
    events: &[Recorded],
) -> crate::error::Result<()> {
    if let Some((store, _)) = open.get(path)
        && !store.is_current()
    {
        open.remove(path);
    }
    if !open.contains_key(path) {
        if open.len() >= MAX_OPEN
            && let Some(oldest) = open
                .iter()
                .min_by_key(|(_, (_, used))| *used)
                .map(|(p, _)| p.clone())
        {
            open.remove(&oldest);
        }
        let store = EventStore::open_or_create(path)?;
        open.insert(path.to_path_buf(), (store, Instant::now()));
    }
    let Some((store, used)) = open.get_mut(path) else {
        return Err(Error::internal("the event file is not open"));
    };
    *used = Instant::now();
    match store.append(events, super::now_millis()) {
        Ok(()) => Ok(()),
        Err(e) if e.is_damaged_index() => {
            // Derived and disposable: made again, and the batch written to the new file.
            // Only when the path still names the damaged file: one another process
            // already made in its place is used, not deleted.
            let damaged_here = open
                .remove(path)
                .is_some_and(|(store, _)| store.is_current());
            if damaged_here {
                EventStore::remove(path)?;
            }
            let mut store = EventStore::open_or_create(path)?;
            store.append(events, super::now_millis())?;
            open.insert(path.to_path_buf(), (store, Instant::now()));
            Ok(())
        }
        Err(e) => Err(e),
    }
}

/// Says on standard error when an event file cannot be written: the first time, and
/// then at most once a minute for each file.
#[derive(Default)]
struct Failures {
    last: HashMap<PathBuf, Instant>,
}

impl Failures {
    fn report(&mut self, path: &Path, error: &Error) {
        let now = Instant::now();
        if self
            .last
            .get(path)
            .is_some_and(|at| now.duration_since(*at) < Duration::from_secs(60))
        {
            return;
        }
        self.last.insert(path.to_path_buf(), now);
        let name = path
            .file_name()
            .map_or_else(|| EVENTS_FILE.into(), |n| n.to_string_lossy());
        crate::mcp::server::log(format!(
            "live activity: could not write index/{name}; events are dropped until it can be: {error}"
        ));
    }
}

// ---------------------------------------------------------------------------
// Waking the hubs of this process
// ---------------------------------------------------------------------------

/// What a hub waits on between looks at its file: a recorder of the same process that
/// has written to the file wakes it at once.
#[derive(Default)]
pub(crate) struct Wake {
    rung: Mutex<bool>,
    bell: std::sync::Condvar,
}

impl Wake {
    /// Waits until woken or until `within` has passed.
    pub(crate) fn wait(&self, within: Duration) {
        let rung = self.rung.lock().unwrap_or_else(|p| p.into_inner());
        let (mut rung, _) = self
            .bell
            .wait_timeout_while(rung, within, |rung| !*rung)
            .unwrap_or_else(|p| p.into_inner());
        *rung = false;
    }

    pub(crate) fn ring(&self) {
        *self.rung.lock().unwrap_or_else(|p| p.into_inner()) = true;
        self.bell.notify_all();
    }
}

type Wakes = Mutex<HashMap<PathBuf, Vec<Weak<Wake>>>>;

fn wakes() -> &'static Wakes {
    static WAKES: OnceLock<Wakes> = OnceLock::new();
    WAKES.get_or_init(Wakes::default)
}

/// Has `wake` rung whenever this process writes events to the file at `path`.
pub(crate) fn watch(path: &Path, wake: &Arc<Wake>) {
    let mut all = wakes().lock().unwrap_or_else(|p| p.into_inner());
    let list = all.entry(path.to_path_buf()).or_default();
    list.retain(|w| w.strong_count() > 0);
    list.push(Arc::downgrade(wake));
}

fn wake(path: &Path) {
    let mut all = wakes().lock().unwrap_or_else(|p| p.into_inner());
    if let Some(list) = all.get_mut(path) {
        list.retain(|w| match w.upgrade() {
            Some(wake) => {
                wake.ring();
                true
            }
            None => false,
        });
        if list.is_empty() {
            all.remove(path);
        }
    }
}
