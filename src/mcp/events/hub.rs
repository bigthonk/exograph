//! Reading the events of a root: [`EventHub`], [`Subscription`] and [`EventHub::replay`].
//!
//! One hub watches one root's event file. A thread looks at the file every
//! [`POLL`] while anyone subscribes (every [`IDLE_POLL`] otherwise), and at once when a
//! recorder of the same process has written to it, and publishes the newest `seq` it
//! saw. A subscription waits for that to move and then reads, on a blocking thread,
//! the events after its own cursor, cut for its viewer. So:
//!
//! - nothing is lost to a slow subscriber: it reads from the file at its own pace, and
//!   holds at most one batch ([`BATCH`]) in memory. Only events pruned before it read
//!   them are missed, and it is told so ([`Item::Gap`]);
//! - replay and live are one path: a subscription that starts at an old cursor reads
//!   what is recorded and then goes on with what comes;
//! - another process's event reaches a subscriber within [`POLL`] of being written, one
//!   of this process's at once.
//!
//! A [`Cursor`] is the file's epoch and a `seq`. When the file was deleted and made
//! again, its epoch is new: a subscription at a cursor of the old file is told
//! [`Item::Reset`] and reads the new file from its start.

use std::collections::VecDeque;
use std::fmt;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, MutexGuard, Weak};
use std::time::{Duration, Instant};

use tokio::sync::watch;
use tokio::task::{JoinError, JoinHandle};

use super::Event;
use super::record::{Wake, watch as watch_writes};
use super::store::{EventStore, events_path};
use super::view::{Viewer, ViewerSource};
use crate::error::{Error, Result};
use crate::store::Root;

/// How often a hub looks at its file while anyone subscribes.
pub const POLL: Duration = Duration::from_millis(50);
/// How often it looks while no one does.
pub const IDLE_POLL: Duration = Duration::from_millis(500);
/// The most events a subscription reads at once.
pub const BATCH: usize = 256;
/// How old the viewer an event was cut for may be when the event is handed out.
pub const RECHECK: Duration = Duration::from_secs(1);
/// The most events one [`EventHub::replay`] returns.
pub const MAX_REPLAY: usize = 1_000;
/// How long a subscription waits for the hub before it looks at the file itself, in
/// case the hub's thread could not be started.
const FALLBACK: Duration = Duration::from_secs(1);

/// A place in a root's event file: its epoch and the `seq` of the last event read. Its
/// text, `<epoch>-<seq>`, is the id of a server-sent event.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Cursor {
    epoch: String,
    seq: u64,
}

impl Cursor {
    pub fn new(epoch: impl Into<String>, seq: u64) -> Cursor {
        Cursor {
            epoch: epoch.into(),
            seq,
        }
    }

    /// The epoch of the file the cursor is in.
    pub fn epoch(&self) -> &str {
        &self.epoch
    }

    /// The `seq` of the last event read; 0 before the first.
    pub fn seq(&self) -> u64 {
        self.seq
    }

    /// Reads `<epoch>-<seq>`: an epoch of hex digits, then a decimal `seq`.
    pub fn parse(text: &str) -> Option<Cursor> {
        let (epoch, seq) = text.trim().rsplit_once('-')?;
        let hex = !epoch.is_empty()
            && epoch.len() <= 32
            && epoch
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b));
        let digits = !seq.is_empty() && seq.len() <= 20 && seq.bytes().all(|b| b.is_ascii_digit());
        if !hex || !digits {
            return None;
        }
        Some(Cursor::new(epoch, seq.parse().ok()?))
    }
}

impl fmt::Display for Cursor {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}-{}", self.epoch, self.seq)
    }
}

/// Where a subscription starts.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Start {
    /// With the first event recorded after the subscription is made.
    Now,
    /// With the oldest event the file keeps.
    Oldest,
    /// With the event after this cursor.
    After(Cursor),
}

impl Start {
    /// Where a server-sent events client resumes: after its `Last-Event-ID`, or now
    /// when it sends none. An id that is no cursor starts over like a cursor of a file
    /// that is gone: [`Item::Reset`], then the oldest event kept.
    pub fn from_last_event_id(id: Option<&str>) -> Start {
        match id {
            None => Start::Now,
            Some(text) if text.trim().is_empty() => Start::Now,
            Some(text) => Start::After(Cursor::parse(text).unwrap_or_else(|| Cursor::new("", 0))),
        }
    }
}

/// What a subscription yields.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Item {
    /// An event the viewer may see, as the viewer may see it, and the cursor after it.
    Event { event: Box<Event>, cursor: Cursor },
    /// The event file was made anew since the cursor (the index was deleted): what the
    /// subscriber shows of the old one is gone, and the new file's events follow.
    Reset { cursor: Cursor },
    /// Events after the subscriber's cursor were pruned before they were read; reading
    /// goes on from `cursor`.
    Gap { cursor: Cursor },
}

impl Item {
    /// The cursor after this item.
    pub fn cursor(&self) -> &Cursor {
        match self {
            Item::Event { cursor, .. } | Item::Reset { cursor } | Item::Gap { cursor } => cursor,
        }
    }
}

/// A page of events read by [`EventHub::replay`].
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Replay {
    pub items: Vec<Item>,
    /// Where the next page starts; `None` while the root has no event file.
    pub cursor: Option<Cursor>,
    /// True when more events follow the page.
    pub more: bool,
}

/// A page of the newest events, read by [`EventHub::recent`].
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Recent {
    /// The events the viewer may see, newest first.
    pub events: Vec<Event>,
    /// Where the next, older page starts (its `before`); `None` when no older event is
    /// kept.
    pub older: Option<Cursor>,
    /// The newest event of the file when the page was read, seen or not: a stream from
    /// it ([`Start::After`]) goes on where the page starts, with nothing missed and
    /// nothing twice. `None` while the root has no event file.
    pub newest: Option<Cursor>,
    /// True when `before` named a file that is gone (the index was deleted): the page is
    /// of the new file, from its newest event.
    pub reset: bool,
}

/// The newest `seq` a hub saw, and in which file.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
struct Head {
    epoch: Option<String>,
    seq: u64,
}

/// Where a reader is: a start not yet applied, or a cursor.
#[derive(Clone, Debug)]
struct Position {
    start: Option<Start>,
    cursor: Option<Cursor>,
}

impl Position {
    fn at(start: Start) -> Position {
        Position {
            start: Some(start),
            cursor: None,
        }
    }
}

struct Inner {
    path: PathBuf,
    reader: Mutex<Option<EventStore>>,
    head: watch::Sender<Head>,
    /// Rings the hub's thread: a write of this process, or a new subscriber, so that
    /// a hub that looked every [`IDLE_POLL`] looks every [`POLL`] from now on.
    wake: Arc<Wake>,
}

/// Watches the event file of one root and hands out subscriptions to it. Cheap to
/// clone; its thread ends a moment after the hub and every subscription are dropped.
#[derive(Clone)]
pub struct EventHub {
    inner: Arc<Inner>,
}

impl EventHub {
    /// The hub of `root`'s event file. The file need not exist yet.
    pub fn open(root: &Root) -> EventHub {
        EventHub::at(events_path(root))
    }

    /// The hub of the event file at `path`.
    pub fn at(path: PathBuf) -> EventHub {
        let (head, _) = watch::channel(Head::default());
        let wake = Arc::new(Wake::default());
        let inner = Arc::new(Inner {
            path,
            reader: Mutex::new(None),
            head,
            wake: wake.clone(),
        });
        watch_writes(&inner.path, &wake);
        let weak = Arc::downgrade(&inner);
        let started = std::thread::Builder::new()
            .name("exograph-events-hub".into())
            .spawn(move || poll(weak, wake));
        if let Err(e) = started {
            crate::mcp::server::log(format!(
                "live activity: the event watcher did not start ({e}); subscribers look once a second"
            ));
        }
        EventHub { inner }
    }

    /// A subscription for the viewer `source` gives, starting at `start`.
    ///
    /// [`Start::Now`] is fixed here, not at the first read: every event recorded after
    /// this returns is delivered, however late the subscriber first reads. Fixing it
    /// reads the file, so with [`Start::Now`] call this from a blocking thread; it
    /// fails when the file cannot be read.
    pub fn subscribe(
        &self,
        source: impl ViewerSource + 'static,
        start: Start,
    ) -> Result<Subscription> {
        self.subscribe_shared(Arc::new(source), start)
    }

    /// [`EventHub::subscribe`] with a source that is already shared.
    pub fn subscribe_shared(
        &self,
        source: Arc<dyn ViewerSource>,
        start: Start,
    ) -> Result<Subscription> {
        let start = match start {
            Start::Now => self.inner.now()?,
            start => start,
        };
        let subscription = Subscription::new(self.inner.clone(), source, Position::at(start));
        // A hub no one watched looks only every `IDLE_POLL`: from now on, every `POLL`.
        self.inner.wake.ring();
        Ok(subscription)
    }

    /// At most `limit` (and at most [`MAX_REPLAY`]) events after `after`, or from the
    /// oldest kept without one, cut for `viewer`. Reads the file: call it from a
    /// blocking thread.
    pub fn replay(&self, viewer: &Viewer, after: Option<&Cursor>, limit: usize) -> Result<Replay> {
        let start = match after {
            Some(cursor) => Start::After(cursor.clone()),
            None => Start::Oldest,
        };
        let mut position = Position::at(start);
        let limit = limit.clamp(1, MAX_REPLAY);
        let (items, caught_up) = self.inner.read_batch(&mut position, viewer, limit)?;
        Ok(Replay {
            items,
            cursor: position.cursor,
            more: !caught_up,
        })
    }

    /// The newest events `viewer` may see, newest first: at most `limit` (and at most
    /// [`MAX_REPLAY`]) of those before `before`, or of all kept without one. Reads the
    /// file: call it from a blocking thread.
    ///
    /// Events the viewer may not see do not count against `limit`: the page is full
    /// unless no older event is kept. A `before` of a file that is gone reads the new
    /// file from its newest event, with [`Recent::reset`] set.
    pub fn recent(&self, viewer: &Viewer, before: Option<&Cursor>, limit: usize) -> Result<Recent> {
        let limit = limit.clamp(1, MAX_REPLAY);
        self.inner.with_store(|store| {
            let mut page = Recent::default();
            let Some(store) = store else {
                return Ok(page);
            };
            let epoch = store.epoch();
            let head = store.head()?;
            page.newest = Some(Cursor::new(epoch, head));
            let mut from = match before {
                Some(cursor) if cursor.epoch() == epoch => cursor.seq().min(head + 1),
                Some(_) => {
                    page.reset = true;
                    head + 1
                }
                None => head + 1,
            };
            loop {
                let rows = store.before(from, BATCH)?;
                let last_batch = rows.len() < BATCH;
                for (seq, recorded) in rows {
                    from = seq;
                    if let Some(event) = recorded.and_then(|r| viewer.view(seq, &r)) {
                        page.events.push(event);
                        if page.events.len() == limit {
                            if !store.before(seq, 1)?.is_empty() {
                                page.older = Some(Cursor::new(epoch, seq));
                            }
                            return Ok(page);
                        }
                    }
                }
                if last_batch {
                    return Ok(page);
                }
            }
        })
    }

    /// The cursor of the newest event recorded, when the root has an event file. Reads
    /// the file: call it from a blocking thread.
    pub fn newest(&self) -> Result<Option<Cursor>> {
        self.inner.with_store(|store| {
            store
                .map(|s| Ok(Cursor::new(s.epoch(), s.head()?)))
                .transpose()
        })
    }
}

impl Inner {
    fn lock(&self) -> MutexGuard<'_, Option<EventStore>> {
        self.reader.lock().unwrap_or_else(|p| p.into_inner())
    }

    /// Runs `f` with the event file, opened again when it was deleted or made anew, or
    /// with `None` while there is none.
    fn with_store<T>(&self, f: impl FnOnce(Option<&EventStore>) -> Result<T>) -> Result<T> {
        let mut reader = self.lock();
        if reader.as_ref().is_some_and(|store| !store.is_current()) {
            *reader = None;
        }
        if reader.is_none() {
            *reader = EventStore::open_existing(&self.path)?;
        }
        let outcome = f(reader.as_ref());
        if outcome.as_ref().is_err_and(Error::is_damaged_index) {
            // The recorder makes it again; this reader opens the new one next time.
            *reader = None;
        }
        outcome
    }

    /// Where [`Start::Now`] starts at this moment: after the newest event of the file,
    /// or with its oldest when there is no file yet (whatever file comes is new).
    fn now(&self) -> Result<Start> {
        self.with_store(|store| {
            Ok(match store {
                Some(store) => Start::After(Cursor::new(store.epoch(), store.head()?)),
                None => Start::Oldest,
            })
        })
    }

    /// Publishes the newest `seq` of the file, when it moved.
    fn refresh_head(&self) {
        let head = self
            .with_store(|store| match store {
                Some(store) => Ok(Head {
                    epoch: Some(store.epoch().to_string()),
                    seq: store.head()?,
                }),
                None => Ok(Head::default()),
            })
            .unwrap_or_default();
        self.head.send_if_modified(|seen| {
            if *seen == head {
                false
            } else {
                *seen = head;
                true
            }
        });
    }

    /// Reads at most `limit` events after `position`, cut for `viewer`, and moves
    /// `position` past them. The flag is true when the reader has caught up with the
    /// file.
    fn read_batch(
        &self,
        position: &mut Position,
        viewer: &Viewer,
        limit: usize,
    ) -> Result<(Vec<Item>, bool)> {
        self.with_store(|store| {
            let Some(store) = store else {
                // No file yet: whatever file comes is read from its start.
                return Ok((Vec::new(), true));
            };
            let epoch = store.epoch();
            let head = store.head()?;
            let mut items = Vec::new();
            let at = |seq| Cursor::new(epoch, seq);
            let resume = match position.start.take() {
                // Fixed by `subscribe`; never left to a read.
                Some(Start::Now) => Some(at(head)),
                Some(Start::Oldest) => None,
                Some(Start::After(cursor)) => Some(cursor),
                None => position.cursor.clone(),
            };
            let (after, resumed) = match resume {
                // A `seq` past the head names no event this file gave out: read on from
                // the head, so that the next events are not skipped.
                Some(cursor) if cursor.epoch() == epoch => (cursor.seq().min(head), true),
                Some(_) => {
                    items.push(Item::Reset { cursor: at(0) });
                    (0, false)
                }
                None => (0, false),
            };
            let rows = store.after(after, limit)?;
            let mut last = after;
            // `seq` is given out with no holes, so a hole in what is kept was pruned:
            // before the first row (a prefix, `MAX_EVENTS`), or between two rows (a
            // session's oldest past `PER_SESSION`, or one past `KEEP`). Each is a gap,
            // as is a head past `after` with nothing kept. From 0 too: a file's first
            // `seq` is 1. Read from the oldest kept, the first hole is no one's gap.
            if resumed && rows.is_empty() && head > after {
                items.push(Item::Gap { cursor: at(head) });
                last = head;
            }
            let mut holes_are_gaps = resumed;
            let caught_up = rows.len() < limit;
            for (seq, recorded) in rows {
                if holes_are_gaps && seq > last + 1 {
                    items.push(Item::Gap {
                        cursor: at(seq - 1),
                    });
                }
                holes_are_gaps = true;
                last = seq;
                if let Some(event) = recorded.and_then(|r| viewer.view(seq, &r)) {
                    items.push(Item::Event {
                        event: Box::new(event),
                        cursor: at(seq),
                    });
                }
            }
            position.cursor = Some(at(last));
            Ok((items, caught_up))
        })
    }
}

/// The hub's thread: looks at the file and publishes its head, until the hub and every
/// subscription are gone.
fn poll(inner: Weak<Inner>, wake: Arc<Wake>) {
    loop {
        let Some(hub) = inner.upgrade() else {
            return;
        };
        let watched = hub.head.receiver_count() > 0;
        if watched {
            hub.refresh_head();
        }
        drop(hub);
        wake.wait(if watched { POLL } else { IDLE_POLL });
    }
}

/// The events of a root as one viewer may see them, from a start, then live.
///
/// [`Subscription::next`] is async and never blocks the runtime: the file is read, and
/// the viewer asked for, on a blocking thread (`tokio::task::spawn_blocking`), and no
/// lock is held across that work, so it needs a Tokio runtime with time enabled. It is
/// cancel-safe: a `next` dropped while that work runs (by a timeout, say) loses
/// nothing, because the work is kept and the next `next` waits for it.
pub struct Subscription {
    inner: Arc<Inner>,
    source: Arc<dyn ViewerSource>,
    head: watch::Receiver<Head>,
    /// Where the next read starts.
    position: Position,
    /// Where the subscription started: read again from there when the viewer changed
    /// before anything was handed out.
    origin: Position,
    /// The cursor of the last item handed out.
    delivered: Option<Cursor>,
    /// Items read and cut, not yet handed out.
    queue: VecDeque<Item>,
    /// The viewer the queue was cut for, and when the source gave it.
    viewer: Option<(Viewer, Instant)>,
    /// Work on a blocking thread that a dropped `next` left running.
    pending: Option<Pending>,
    /// The failure that ended the subscription, until `next` reports it.
    failure: Option<Error>,
    ended: bool,
}

/// What a subscription's blocking thread is doing.
enum Pending {
    Read(JoinHandle<Result<Read>>),
    Check(JoinHandle<Result<(Viewer, Instant)>>),
}

/// One batch read from the file and cut for the viewer of the moment.
struct Read {
    viewer: Viewer,
    asked: Instant,
    position: Position,
    items: Vec<Item>,
    caught_up: bool,
}

impl Subscription {
    fn new(inner: Arc<Inner>, source: Arc<dyn ViewerSource>, position: Position) -> Self {
        Subscription {
            head: inner.head.subscribe(),
            inner,
            source,
            origin: position.clone(),
            position,
            delivered: None,
            queue: VecDeque::new(),
            viewer: None,
            pending: None,
            failure: None,
            ended: false,
        }
    }

    /// The next item, waiting for one as long as it takes. `Some(Err)` once, and then
    /// `None`, when the viewer's source fails (the viewer may no longer watch) or the
    /// file cannot be read.
    ///
    /// An item is handed out only while the viewer it was cut for is at most
    /// [`RECHECK`] old: an older one is asked for again first, and when it changed (a
    /// narrower reach, an agent given away) what is queued is read and cut again.
    pub async fn next(&mut self) -> Option<Result<Item>> {
        loop {
            match self.pending.as_mut() {
                Some(Pending::Read(work)) => {
                    let read = work.await;
                    self.pending = None;
                    let caught_up = self.apply_read(read);
                    if caught_up && self.queue.is_empty() && !self.ended {
                        let _ = tokio::time::timeout(FALLBACK, self.head.changed()).await;
                    }
                    continue;
                }
                Some(Pending::Check(work)) => {
                    let checked = work.await;
                    self.pending = None;
                    if let Err(e) = self.apply_check(joined(checked)) {
                        self.failure = Some(e);
                    }
                    continue;
                }
                None => {}
            }
            if let Some(failure) = self.failure.take() {
                return Some(Err(failure));
            }
            if self.ended {
                return None;
            }
            if !self.queue.is_empty() {
                let stale = self
                    .viewer
                    .as_ref()
                    .is_none_or(|(_, asked)| asked.elapsed() > RECHECK);
                if stale {
                    self.pending = Some(Pending::Check(self.ask()));
                    continue;
                }
                let item = self.queue.pop_front()?;
                self.delivered = Some(item.cursor().clone());
                return Some(Ok(item));
            }
            // Marked seen before the read: a head that moves after it wakes the wait.
            self.head.borrow_and_update();
            let inner = self.inner.clone();
            let source = self.source.clone();
            let mut position = self.position.clone();
            self.pending = Some(Pending::Read(tokio::task::spawn_blocking(move || {
                let asked = Instant::now();
                let viewer = source.viewer()?;
                let (items, caught_up) = inner.read_batch(&mut position, &viewer, BATCH)?;
                Ok(Read {
                    viewer,
                    asked,
                    position,
                    items,
                    caught_up,
                })
            })));
        }
    }

    /// Asks the viewer's source again, as a heartbeat does: `Err` when the viewer may
    /// no longer watch, after which the subscription yields nothing more.
    pub async fn check(&mut self) -> Result<()> {
        let checked = self.ask().await;
        self.apply_check(joined(checked))
    }

    /// Where the subscription is: the cursor after the last event read, once it has
    /// read the file.
    pub fn cursor(&self) -> Option<Cursor> {
        self.position.cursor.clone()
    }

    /// The viewer, from the source, on a blocking thread.
    fn ask(&self) -> JoinHandle<Result<(Viewer, Instant)>> {
        let source = self.source.clone();
        tokio::task::spawn_blocking(move || {
            let asked = Instant::now();
            source.viewer().map(|viewer| (viewer, asked))
        })
    }

    /// Takes in a batch the blocking thread read. True when it caught up with the
    /// file, or the subscription ended.
    fn apply_read(&mut self, read: std::result::Result<Result<Read>, JoinError>) -> bool {
        if self.ended {
            return true;
        }
        let read = read
            .unwrap_or_else(|e| Err(Error::internal(format!("reading the events failed: {e}"))));
        match read {
            Ok(read) => {
                self.position = read.position;
                self.queue.extend(read.items);
                self.viewer = Some((read.viewer, read.asked));
                read.caught_up
            }
            Err(e) => {
                self.end();
                self.failure = Some(e);
                true
            }
        }
    }

    /// Takes in the viewer the source gave again, or ends the subscription.
    fn apply_check(&mut self, checked: Result<(Viewer, Instant)>) -> Result<()> {
        let (viewer, asked) = match checked {
            Ok(checked) => checked,
            Err(e) => {
                self.end();
                return Err(e);
            }
        };
        if self
            .viewer
            .as_ref()
            .is_some_and(|(cut_for, _)| *cut_for != viewer)
        {
            // Cut for a viewer that is no more: read it again from the last item handed
            // out. A read still running was started for that viewer too.
            self.queue.clear();
            self.pending = None;
            self.position = match &self.delivered {
                Some(cursor) => Position {
                    start: None,
                    cursor: Some(cursor.clone()),
                },
                None => self.origin.clone(),
            };
        }
        self.viewer = Some((viewer, asked));
        Ok(())
    }

    fn end(&mut self) {
        self.ended = true;
        self.queue.clear();
        self.pending = None;
    }
}

/// The outcome of a blocking task, a panic in it as an internal error.
fn joined<T>(outcome: std::result::Result<Result<T>, JoinError>) -> Result<T> {
    outcome.unwrap_or_else(|e| Err(Error::internal(format!("the viewer check failed: {e}"))))
}
