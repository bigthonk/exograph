//! The event file: `index/events-v1.sqlite`, a bounded ring buffer of [`Recorded`]
//! calls that every server process of a root appends to.
//!
//! ```sql
//! meta  (key TEXT PRIMARY KEY, value TEXT)          -- format, epoch
//! event (seq INTEGER PRIMARY KEY AUTOINCREMENT,     -- the cursor
//!        t_ms INTEGER, session TEXT, body TEXT)     -- body: Recorded as JSON
//! ```
//!
//! `seq` only grows: SQLite gives `AUTOINCREMENT` keys in commit order and never hands
//! one out twice, so a reader that has seen every event up to `seq` finds the rest
//! with `seq > ?`, whichever process wrote them. The file's `epoch`, random digits drawn
//! when it is made, tells a reader that the file was deleted and made again: its `seq`
//! counts start over, and a cursor of the old file means nothing in the new one.
//!
//! Each append prunes in the same transaction: events older than [`KEEP`], those of a
//! session beyond its newest [`PER_SESSION`], and those beyond the newest
//! [`MAX_EVENTS`]. Nothing outside this file reads it; deleting it loses live history
//! only.
//!
//! The file is made under a name of its own and linked into place whole, as the index
//! files are (`store::db`), so that a process never opens a file without its tables.
//! Any process may make it, not only the holder of the indexer lease, so a creation is
//! counted stale, and deleted, only once it is an hour old.

use std::path::{Path, PathBuf};
use std::time::Duration;

use rusqlite::{Connection, ErrorCode, OpenFlags, OptionalExtension, TransactionBehavior, params};

use super::record::Recorded;
use super::{EVENTS_FILE, KEEP, MAX_EVENTS, PER_SESSION};
use crate::error::{Error, Result};
use crate::store::Root;

/// `meta` key and value that say what the file holds.
const FORMAT_KEY: &str = "format";
const FORMAT: &str = "exograph-events-1";
/// `meta` key: sixteen random hex digits drawn when the file was made.
const EPOCH_KEY: &str = "epoch";

/// How long a connection waits for another process's write.
const BUSY: Duration = Duration::from_secs(2);
/// A creation older than this was left by a process that died while making the file.
const STALE_CREATION: Duration = Duration::from_secs(60 * 60);

const SCHEMA: &str = "
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE event (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    t_ms INTEGER NOT NULL,
    session TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE INDEX event_session ON event (session, seq);
CREATE INDEX event_time ON event (t_ms);
";

/// `<root>/index/events-v1.sqlite`.
pub fn events_path(root: &Root) -> PathBuf {
    root.index_dir().join(EVENTS_FILE)
}

/// One stored event: its `seq`, and the call, or `None` for a body this binary cannot
/// read (it is skipped, and the cursor moves past it).
pub(crate) type Row = (u64, Option<Recorded>);

/// An open event file.
pub struct EventStore {
    conn: Connection,
    path: PathBuf,
    identity: Option<FileId>,
    epoch: String,
}

impl EventStore {
    /// Opens the event file at `path` for appending, making it, and `index/`, when they
    /// are missing. A file that is damaged or holds something else is made again. Only
    /// `index/` is made, never the root above it: a root deleted under a running server
    /// is not made again by recording a call.
    pub fn open_or_create(path: &Path) -> Result<EventStore> {
        if let Some(dir) = path.parent() {
            match crate::util::create_private_dir(dir) {
                Ok(()) => {}
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
                Err(e) => return Err(Error::io(format!("create {}", dir.display()), e)),
            }
        }
        let opened = FileId::of(path);
        match EventStore::open(path) {
            Ok(Some(store)) => return Ok(store),
            Ok(None) => {}
            Err(e) if e.is_damaged_index() || matches!(e, Error::NotIndexed(_)) => {
                // Only the file that failed: one another process made in its place since
                // is opened below, not deleted.
                // (Where std reads no file identity, both are `None`: deleted as before.)
                if FileId::of(path) == opened {
                    EventStore::remove(path)?;
                }
            }
            Err(e) => return Err(e),
        }
        create(path)?;
        EventStore::open(path)?.ok_or_else(|| {
            Error::internal(format!("{} was deleted as it was made", path.display()))
        })
    }

    /// Opens the event file at `path` to read it. `Ok(None)` when there is none yet.
    /// Never makes one: only a recorder does, whole, under a temporary name.
    pub fn open_existing(path: &Path) -> Result<Option<EventStore>> {
        match EventStore::open(path) {
            Ok(store) => Ok(store),
            // Something else, or damaged: as good as none until a recorder makes it again.
            Err(Error::NotIndexed(_)) => Ok(None),
            Err(e) if e.is_damaged_index() => Ok(None),
            Err(e) => Err(e),
        }
    }

    /// Opens the file at `path`, `Ok(None)` when there is none (or `index/` is gone).
    /// SQLite is not let make it: a file made by opening it would be no event file.
    fn open(path: &Path) -> Result<Option<EventStore>> {
        let identity = FileId::of(path);
        let flags = OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NO_MUTEX;
        let conn = match Connection::open_with_flags(path, flags) {
            Ok(conn) => conn,
            Err(rusqlite::Error::SqliteFailure(e, _)) if e.code == ErrorCode::CannotOpen => {
                return Ok(None);
            }
            Err(e) => return Err(e.into()),
        };
        conn.busy_timeout(BUSY)?;
        let mode: String = conn.query_row("PRAGMA journal_mode = WAL", [], |r| r.get(0))?;
        if !mode.eq_ignore_ascii_case("wal") {
            return Err(Error::internal(format!(
                "{} is in journal mode {mode}, not WAL",
                path.display()
            )));
        }
        // Never synced: the file is derived and disposable, and one SQLite reports
        // damaged is made again (`record::write_batch`). A call must not wait on a
        // disk flush to be recorded.
        conn.execute_batch("PRAGMA synchronous = OFF; PRAGMA temp_store = MEMORY;")?;
        let meta = |key: &str| -> Result<Option<String>> {
            let found = conn
                .query_row("SELECT value FROM meta WHERE key = ?1", [key], |r| r.get(0))
                .optional();
            match found {
                Ok(value) => Ok(value),
                // No `meta` table: not an event file of this format.
                Err(rusqlite::Error::SqliteFailure(_, Some(message)))
                    if message.contains("no such table") =>
                {
                    Ok(None)
                }
                Err(e) => Err(e.into()),
            }
        };
        if meta(FORMAT_KEY)?.as_deref() != Some(FORMAT) {
            return Err(Error::not_indexed(format!(
                "{} is not an event file of format {FORMAT}",
                path.display()
            )));
        }
        let Some(epoch) = meta(EPOCH_KEY)? else {
            return Err(Error::not_indexed(format!(
                "{} has no epoch",
                path.display()
            )));
        };
        Ok(Some(EventStore {
            conn,
            path: path.to_path_buf(),
            identity,
            epoch,
        }))
    }

    /// Deletes the event file at `path`, with its `-wal` and `-shm` files.
    pub fn remove(path: &Path) -> Result<()> {
        for suffix in ["", "-wal", "-shm"] {
            let mut name = path.as_os_str().to_owned();
            name.push(suffix);
            let p = PathBuf::from(name);
            match std::fs::remove_file(&p) {
                Ok(()) => {}
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
                Err(e) => return Err(Error::io(format!("remove {}", p.display()), e)),
            }
        }
        Ok(())
    }

    /// The file's epoch: sixteen hex digits drawn when it was made.
    pub fn epoch(&self) -> &str {
        &self.epoch
    }

    /// True while `path` still names the file this opened: false once it was deleted,
    /// or deleted and made again, as `rm -rf index/` does under a running server.
    pub fn is_current(&self) -> bool {
        match (&self.identity, FileId::of(&self.path)) {
            (Some(mine), Some(now)) => *mine == now,
            (None, now) => now.is_some() || self.path.exists(),
            (Some(_), None) => false,
        }
    }

    /// Appends `events` in one transaction and prunes what is past the bounds, with `now_ms`
    /// the time [`KEEP`] counts back from.
    pub(crate) fn append(&mut self, events: &[Recorded], now_ms: i64) -> Result<()> {
        let tx = self
            .conn
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let mut sessions: Vec<&str> = Vec::new();
        {
            let mut insert =
                tx.prepare_cached("INSERT INTO event (t_ms, session, body) VALUES (?1, ?2, ?3)")?;
            for event in events {
                let body = serde_json::to_string(event)?;
                insert.execute(params![event.t_ms, event.session, body])?;
                if !sessions.contains(&event.session.as_str()) {
                    sessions.push(&event.session);
                }
            }
        }
        let keep_ms = i64::try_from(KEEP.as_millis()).unwrap_or(i64::MAX);
        tx.execute(
            "DELETE FROM event WHERE t_ms < ?1",
            [now_ms.saturating_sub(keep_ms)],
        )?;
        {
            let mut per_session = tx.prepare_cached(
                "DELETE FROM event WHERE session = ?1 AND seq < (
                     SELECT seq FROM event WHERE session = ?1 ORDER BY seq DESC LIMIT 1 OFFSET ?2)",
            )?;
            for session in sessions {
                per_session.execute(params![session, PER_SESSION as i64 - 1])?;
            }
        }
        tx.execute(
            "DELETE FROM event WHERE seq < (SELECT seq FROM event ORDER BY seq DESC LIMIT 1 OFFSET ?1)",
            [MAX_EVENTS as i64 - 1],
        )?;
        tx.commit()?;
        Ok(())
    }

    /// The last `seq` given out in this file, kept or pruned since; 0 before the first.
    pub fn head(&self) -> Result<u64> {
        let seq: Option<i64> = self
            .conn
            .query_row(
                "SELECT seq FROM sqlite_sequence WHERE name = 'event'",
                [],
                |r| r.get(0),
            )
            .optional()?;
        Ok(seq.map_or(0, |s| u64::try_from(s).unwrap_or(0)))
    }

    /// The `seq` of the oldest event still kept.
    pub fn oldest(&self) -> Result<Option<u64>> {
        let seq: Option<i64> = self
            .conn
            .query_row("SELECT min(seq) FROM event", [], |r| r.get(0))?;
        Ok(seq.and_then(|s| u64::try_from(s).ok()))
    }

    /// At most `limit` events after `seq`, oldest first.
    pub(crate) fn after(&self, seq: u64, limit: usize) -> Result<Vec<Row>> {
        self.rows(
            "SELECT seq, body FROM event WHERE seq > ?1 ORDER BY seq LIMIT ?2",
            seq,
            limit,
        )
    }

    /// At most `limit` events before `seq`, newest first.
    pub(crate) fn before(&self, seq: u64, limit: usize) -> Result<Vec<Row>> {
        self.rows(
            "SELECT seq, body FROM event WHERE seq < ?1 ORDER BY seq DESC LIMIT ?2",
            seq,
            limit,
        )
    }

    fn rows(&self, sql: &str, seq: u64, limit: usize) -> Result<Vec<Row>> {
        let mut query = self.conn.prepare_cached(sql)?;
        let rows = query.query_map(
            params![
                i64::try_from(seq).unwrap_or(i64::MAX),
                i64::try_from(limit).unwrap_or(i64::MAX)
            ],
            |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?)),
        )?;
        let mut out = Vec::new();
        for row in rows {
            let (seq, body) = row?;
            let seq = u64::try_from(seq).unwrap_or(0);
            out.push((seq, serde_json::from_str::<Recorded>(&body).ok()));
        }
        Ok(out)
    }

    /// How many events the file keeps.
    pub fn len(&self) -> Result<u64> {
        let n: i64 = self
            .conn
            .query_row("SELECT count(*) FROM event", [], |r| r.get(0))?;
        Ok(u64::try_from(n).unwrap_or(0))
    }

    /// True when the file keeps no event.
    pub fn is_empty(&self) -> Result<bool> {
        Ok(self.len()? == 0)
    }
}

/// Makes the event file at `path` whole under a name of its own, then links it into
/// place. Another process that made it first wins; this one then opens that file.
fn create(path: &Path) -> Result<()> {
    remove_stale_creations(path);
    let token = crate::util::random_hex(8).map_err(|e| Error::io("draw an epoch", e))?;
    let mut name = path.as_os_str().to_owned();
    name.push(format!(".creating-{}-{token}", std::process::id()));
    let creating = PathBuf::from(name);
    let made = make_whole(&creating).and_then(|()| match std::fs::hard_link(&creating, path) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => Ok(()),
        // Another process made it first: its file is the one, never replaced.
        Err(_) if path.exists() => Ok(()),
        // A file system without hard links. Std has no rename that refuses to replace,
        // so two processes making the file at once there may both rename, and the
        // second file wins: its readers are told `reset`, and the first's few events
        // are lost. Live history only; on a file system with hard links this never
        // happens.
        Err(_) => std::fs::rename(&creating, path).map_err(|e| {
            Error::io(
                format!("rename {} to {}", creating.display(), path.display()),
                e,
            )
        }),
    });
    let _ = EventStore::remove(&creating);
    made
}

fn make_whole(path: &Path) -> Result<()> {
    // Owner only, as every file under index/ is; SQLite gives its journals the same mode.
    crate::util::new_private_file(path)
        .map_err(|e| Error::io(format!("create {}", path.display()), e))?;
    let epoch = crate::util::random_hex(8).map_err(|e| Error::io("draw an epoch", e))?;
    let mut conn = Connection::open(path)?;
    conn.busy_timeout(BUSY)?;
    // Nothing is synced and the journal stays in memory: the file is disposable, and
    // until it is linked into place no one else can open it. A crash leaves a
    // creation that is deleted later, never a half-made file in place.
    let journal: String = conn.query_row("PRAGMA journal_mode = MEMORY", [], |r| r.get(0))?;
    if !journal.eq_ignore_ascii_case("memory") {
        return Err(Error::internal(format!(
            "{} is in journal mode {journal}, not MEMORY",
            path.display()
        )));
    }
    conn.execute_batch("PRAGMA synchronous = OFF")?;
    let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
    tx.execute_batch(SCHEMA)?;
    tx.execute(
        "INSERT INTO meta (key, value) VALUES (?1, ?2), (?3, ?4)",
        params![FORMAT_KEY, FORMAT, EPOCH_KEY, epoch],
    )?;
    tx.commit()?;
    let mode: String = conn.query_row("PRAGMA journal_mode = WAL", [], |r| r.get(0))?;
    if !mode.eq_ignore_ascii_case("wal") {
        return Err(Error::internal(format!(
            "{} is in journal mode {mode}, not WAL",
            path.display()
        )));
    }
    conn.close().map_err(|(_, e)| e)?;
    Ok(())
}

/// Deletes creations of the event file that a process left when it died making it.
fn remove_stale_creations(path: &Path) {
    let (Some(dir), Some(name)) = (path.parent(), path.file_name()) else {
        return;
    };
    let prefix = format!("{}.creating-", name.to_string_lossy());
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let stale = entry
            .metadata()
            .and_then(|m| m.modified())
            .ok()
            .and_then(|t| t.elapsed().ok())
            .is_some_and(|age| age > STALE_CREATION);
        if stale && entry.file_name().to_string_lossy().starts_with(&prefix) {
            let _ = std::fs::remove_file(entry.path());
        }
    }
}

/// What tells one file from another at the same path.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct FileId {
    dev: u64,
    ino: u64,
    /// When the file was made, where the file system says: an inode number freed by
    /// `rm -rf index/` and given to the new file does not make it the old one.
    born: Option<std::time::SystemTime>,
}

impl FileId {
    #[cfg(unix)]
    fn of(path: &Path) -> Option<FileId> {
        use std::os::unix::fs::MetadataExt;
        let meta = std::fs::metadata(path).ok()?;
        Some(FileId {
            dev: meta.dev(),
            ino: meta.ino(),
            born: meta.created().ok(),
        })
    }

    /// Where std reads no file identity, only whether the path names a file.
    #[cfg(not(unix))]
    fn of(_path: &Path) -> Option<FileId> {
        None
    }
}
