//! Live activity for the Brain Inspector. Both routes read the same disposable
//! log, and use the same projection of a call for the viewer.

mod record;
mod store;
mod view;

#[cfg(test)]
mod tests;

use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use exo_access::Caller;
use exo_http::{Event, EventStream, Next};
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::{ToolError, ToolResult};

pub use record::record;
pub use store::flush;
use view::Viewer;

fn text<'a>(m: &'a Map, key: &str) -> Option<&'a str> {
    m.get(key).and_then(Value::as_str)
}

fn items<'a>(m: &'a Map, key: &str) -> &'a [Value] {
    m.get(key).and_then(Value::as_array).unwrap_or(&[])
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct Cursor {
    epoch: String,
    seq: u64,
}

impl Cursor {
    fn parse(s: &str) -> Option<Self> {
        let (epoch, seq) = s.trim().split_once('-')?;
        if epoch.len() > 32
            || !exo_hash::is_lower_hex(epoch)
            || seq.len() > 20
            || !seq.bytes().all(|b| b.is_ascii_digit())
        {
            return None;
        }
        Some(Self {
            epoch: epoch.to_string(),
            seq: seq.parse().ok()?,
        })
    }

    fn id(&self, seq: u64) -> String {
        format!("{}-{seq}", self.epoch)
    }
}

fn own(args: &Map) -> Result<bool, ToolError> {
    match text(args, "own") {
        None => Ok(false),
        Some("1" | "true") => Ok(true),
        _ => Err(ToolError::invalid("own", "own is 1 or true, or left out")),
    }
}

fn read_error(_: std::io::Error) -> ToolError {
    ToolError::internal("could not read live activity")
}

pub fn trace(root: &Path, caller: &Caller, token: Option<&str>, args: &Map) -> ToolResult {
    let include = own(args)?;
    let before =
        match text(args, "before") {
            None => None,
            Some(s) => Some(Cursor::parse(s).ok_or_else(|| {
                ToolError::invalid("before", "before is a cursor, `<epoch>-<seq>`")
            })?),
        };
    let limit = match text(args, "limit").unwrap_or("100").parse::<usize>() {
        Ok(n) if (1..=1000).contains(&n) => n,
        _ => {
            return Err(ToolError::invalid(
                "limit",
                "limit is a whole number from 1 to 1000",
            ));
        }
    };
    // A GET immediately after POST /api/<tool> can race that call's queued
    // event. Give the local writer a chance to publish it before taking the
    // snapshot, but keep serving history even if the writer is stuck.
    store::drain(Duration::from_millis(100));
    let viewer = Viewer::load(root, caller, token, include)?;
    let mut out = Map::new();
    let mut events = Vec::new();
    if let Some(mut file) = store::read(root, None).map_err(read_error)? {
        let head = file.head.clone();
        out.insert("newest", head.id(head.seq));
        let upper = match before {
            Some(pos) if pos.epoch == head.epoch => pos.seq,
            Some(_) => {
                out.insert("reset", true);
                u64::MAX
            }
            None => u64::MAX,
        };
        // Reserve room for the cursors, surrounding object and array.
        let mut size = 256usize;
        let mut last = None;
        for line in file.lines() {
            let line = line.map_err(read_error)?;
            let Some(row) = store::Row::parse(&line) else {
                continue;
            };
            if row.seq >= upper {
                continue;
            }
            if events.len() == limit {
                if let Some(seq) = last {
                    out.insert("older", head.id(seq));
                }
                break;
            }
            if let Some(event) = viewer.event(&row) {
                size = size
                    .saturating_add(event.to_string().len())
                    .saturating_add(1);
                if size > crate::ANSWER_MAX_BYTES {
                    match last {
                        Some(seq) => {
                            out.insert("older", head.id(seq));
                        }
                        None => {
                            return Err(ToolError::internal("the event exceeds the answer limit"));
                        }
                    }
                    break;
                }
                last = Some(row.seq);
                events.push(event);
            }
        }
    }
    out.insert("events", Value::Array(events));
    // The trace is a JSON value. Live frames retain the field order of Event.
    let mut answer = Value::Object(out);
    answer.sort_all_keys();
    Ok(answer)
}

const HEARTBEAT: Duration = Duration::from_secs(15);
const RECHECK: Duration = Duration::from_secs(1);
const POLL: Duration = Duration::from_millis(35);

/// Queue the raw rows until delivery. An access change can therefore narrow
/// even a batch a slow browser has already started receiving.
enum Pending {
    Marker(&'static str, String),
    Call(String),
}

enum Start {
    Now,
    Oldest,
    After(Cursor),
}

pub struct Stream {
    root: PathBuf,
    caller: Caller,
    token: Option<String>,
    include_ui: bool,
    viewer: Viewer,
    checked: Instant,
    beat: Instant,
    opening: bool,
    ended: bool,
    cursor: Option<Cursor>,
    // Resume at the last delivered item (or the original position) if reach changes.
    delivered: Option<Cursor>,
    snapshot: Option<store::Replay>,
    pending: VecDeque<Pending>,
}

pub fn subscribe(
    root: &Path,
    caller: &Caller,
    token: Option<&str>,
    args: &Map,
    last: Option<&str>,
) -> Result<Stream, ToolError> {
    let include_ui = own(args)?;
    // A reconnect always wins over the URL, including a stale/malformed id.
    let from = match last {
        Some(id) if id.trim().is_empty() => Start::Now,
        Some(id) => Start::After(Cursor::parse(id).unwrap_or(Cursor {
            epoch: String::new(),
            seq: 0,
        })),
        None => match text(args, "from") {
            None => Start::Now,
            Some("oldest") => Start::Oldest,
            Some(s) => Start::After(Cursor::parse(s).ok_or_else(|| {
                ToolError::invalid("from", "from is `oldest` or a cursor, `<epoch>-<seq>`")
            })?),
        },
    };
    let checked = Instant::now();
    let viewer = Viewer::load(root, caller, token, include_ui)?;
    // Fix "now" before the HTTP response head is sent.
    let cursor = match from {
        Start::After(pos) => Some(pos),
        Start::Oldest => None,
        Start::Now => store::newest(root).map_err(read_error)?,
    };
    Ok(Stream {
        root: root.to_path_buf(),
        caller: caller.clone(),
        token: token.map(str::to_string),
        include_ui,
        viewer,
        checked,
        beat: checked,
        opening: true,
        ended: false,
        delivered: cursor.clone(),
        cursor,
        snapshot: None,
        pending: VecDeque::new(),
    })
}

impl Stream {
    fn recheck(&mut self) -> Result<(), ToolError> {
        self.checked = Instant::now();
        let viewer = Viewer::load(
            &self.root,
            &self.caller,
            self.token.as_deref(),
            self.include_ui,
        )?;
        if viewer != self.viewer {
            self.pending.clear();
            self.snapshot = None;
            self.cursor = self.delivered.clone();
            self.viewer = viewer;
        }
        Ok(())
    }

    fn fill(&mut self) -> Result<(), ToolError> {
        let newest = store::newest(&self.root).map_err(read_error)?;
        if newest == self.cursor || newest.is_none() {
            self.snapshot = None;
            return Ok(());
        }
        self.recheck()?;
        // Consume offsets once per snapshot, instead of rescanning the entire
        // log for every bounded batch. A new head invalidates the offsets.
        let Some(mut file) = store::resume(&self.root, self.cursor.as_ref(), self.snapshot.take())
            .map_err(read_error)?
        else {
            return Ok(());
        };
        let head = file.head.clone();
        let (mut last, mut resume) = match &self.cursor {
            Some(c) if c.epoch == head.epoch => {
                if c.seq > head.seq {
                    // Store the normalized origin too. A later access change
                    // must not skip arrivals by restoring a future position.
                    self.delivered = Some(head.clone());
                }
                (c.seq.min(head.seq), true)
            }
            Some(_) => {
                self.pending.push_back(Pending::Marker("reset", head.id(0)));
                (0, false)
            }
            None => (0, false),
        };
        let mut bytes = 0usize;
        let mut count = 0;
        let mut visited = 0;
        for line in file.lines().rev() {
            visited += 1;
            let line = line.map_err(read_error)?;
            let Some(row) = store::Row::parse(&line) else {
                continue;
            };
            if row.seq <= last {
                continue;
            }
            if resume && row.seq > last.saturating_add(1) {
                self.pending
                    .push_back(Pending::Marker("gap", head.id(row.seq - 1)));
            }
            resume = true;
            last = row.seq;
            bytes = bytes.saturating_add(row.line.len());
            self.pending.push_back(Pending::Call(row.line.to_string()));
            count += 1;
            if count == 256 || bytes >= 1024 * 1024 {
                break;
            }
        }
        self.snapshot = file.remaining(visited);
        if count == 0 && head.seq > last {
            if resume {
                self.pending
                    .push_back(Pending::Marker("gap", head.id(head.seq)));
            }
            last = head.seq;
        }
        self.cursor = Some(Cursor {
            epoch: head.epoch,
            seq: last,
        });
        Ok(())
    }

    fn frame(&self, pending: Pending) -> Option<Event> {
        match pending {
            Pending::Marker(name, id) => {
                let data = ObjectBuilder::new().field("cursor", &id).build();
                Some(frame(name, Some(id), data))
            }
            Pending::Call(line) => {
                let row = store::Row::parse(&line)?;
                let data = self.viewer.event(&row)?;
                Some(frame("call", Some(self.cursor.as_ref()?.id(row.seq)), data))
            }
        }
    }

    fn poll(&mut self, wait: Duration) -> Result<Next, ToolError> {
        let start = Instant::now();
        loop {
            if self.beat.elapsed() >= HEARTBEAT {
                self.recheck()?;
                self.beat = Instant::now();
                return Ok(Next::Event(Event {
                    comment: Some("heartbeat".into()),
                    ..Event::default()
                }));
            }
            if self.checked.elapsed() >= RECHECK {
                self.recheck()?;
            }
            if self.pending.is_empty() {
                self.fill()?;
            }
            // A disk read can outlive the viewer check at the start of fill.
            if !self.pending.is_empty() && self.checked.elapsed() >= RECHECK {
                self.recheck()?;
                continue;
            }
            if let Some(item) = self.pending.pop_front() {
                if let Some(event) = self.frame(item) {
                    self.delivered = event.id.as_deref().and_then(Cursor::parse);
                    return Ok(Next::Event(event));
                }
                continue;
            }
            let left = wait.saturating_sub(start.elapsed());
            if left.is_zero() {
                return Ok(Next::Idle);
            }
            std::thread::sleep(
                left.min(POLL)
                    .min(HEARTBEAT.saturating_sub(self.beat.elapsed())),
            );
        }
    }
}

fn frame(name: &str, id: Option<String>, data: Value) -> Event {
    Event {
        event: Some(name.to_string()),
        id,
        data: Some(data.to_string()),
        comment: None,
        retry: None,
    }
}

impl EventStream for Stream {
    fn next(&mut self, wait: Duration) -> Next {
        if self.ended {
            return Next::End;
        }
        if self.opening {
            self.opening = false;
            self.beat = Instant::now();
            return Next::Event(Event {
                retry: Some(1000),
                comment: Some("exograph live activity".into()),
                ..Event::default()
            });
        }
        match self.poll(wait) {
            Ok(item) => item,
            Err(error) => {
                self.ended = true;
                let name = if error.code == "refused" {
                    "denied"
                } else {
                    "error"
                };
                Next::Event(frame(name, None, error.to_json()))
            }
        }
    }
}
