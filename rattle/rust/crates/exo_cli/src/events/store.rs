//! All processes append under one file lock. Readers hold no lock. A rename
//! publishes a whole snapshot with its high-water mark and the pruning applied.
//! The fixed-size first line is the cursor. Each remaining line is a sequence,
//! finish time, JSON session string and JSON body separated by tabs, newest
//! first. JSON escapes tabs and newlines. Pruning never parses the bodies.

use std::collections::BTreeMap;
use std::fs::{self, File, OpenOptions};
use std::io::{self, ErrorKind, Read, Write};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc::{Receiver, SyncSender, sync_channel};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use exo_access::{OsRandom, RandomSource};
use exo_json::Value;

use super::Cursor;

const KEEP_MS: u64 = 86_400_000;
const PER_SESSION: usize = 1_000;
const IN_ALL: usize = 5_000;
const MAX_BYTES: usize = 16 * 1024 * 1024;
const HEADER: usize = 16 + 1 + 20 + 1;
const EVENTS: &str = "events-v1.rattle";
const LOCK: &str = "events-v1.lock";
const TEMP: &str = "events-v1.tmp";

pub(super) fn millis() -> u64 {
    let elapsed = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    u64::try_from(elapsed.as_millis()).unwrap_or(u64::MAX)
}

pub(super) struct Row<'a> {
    pub line: &'a str,
    pub seq: u64,
    pub time: u64,
    pub session: &'a str,
    pub body: &'a str,
}

impl<'a> Row<'a> {
    pub fn parse(line: &'a str) -> Option<Self> {
        let mut parts = line.splitn(4, '\t');
        Some(Self {
            line,
            seq: parts.next()?.parse().ok()?,
            time: parts.next()?.parse().ok()?,
            session: parts.next()?,
            body: parts.next()?,
        })
    }
}

pub(super) struct Snapshot {
    pub head: Cursor,
    lines: String,
}

impl Snapshot {
    pub fn rows(&self) -> impl DoubleEndedIterator<Item = Row<'_>> {
        let cutoff = millis().saturating_sub(KEEP_MS);
        self.lines
            .lines()
            .filter_map(Row::parse)
            .filter(move |r| r.time >= cutoff)
    }

    fn empty() -> io::Result<Self> {
        let mut bytes = [0; 8];
        OsRandom.fill(&mut bytes).map_err(|_| ErrorKind::Other)?;
        Ok(Self {
            head: Cursor {
                epoch: exo_hash::hex_encode(&bytes),
                seq: 0,
            },
            lines: String::new(),
        })
    }

    fn add(&self, batch: &[String], now: u64) -> io::Result<String> {
        let head = self
            .head
            .seq
            .checked_add(batch.len() as u64)
            .ok_or(ErrorKind::InvalidData)?;
        let mut new = String::new();
        let mut seq = head;
        for payload in batch.iter().rev() {
            new.push_str(&format!("{seq}\t{payload}\n"));
            seq = seq.saturating_sub(1);
        }
        let mut out = format!("{}-{head:020}\n", self.head.epoch);
        let mut sessions = BTreeMap::new();
        let mut kept = 0;
        let cutoff = now.saturating_sub(KEEP_MS);
        for line in new.lines().chain(self.lines.lines()) {
            let Some(row) = Row::parse(line) else {
                continue;
            };
            if row.time < cutoff {
                continue;
            }
            let n = sessions.entry(row.session).or_insert(0usize);
            if *n == PER_SESSION {
                continue;
            }
            if kept == IN_ALL || out.len().saturating_add(line.len()) >= MAX_BYTES {
                break;
            }
            *n += 1;
            kept += 1;
            out.push_str(line);
            out.push('\n');
        }
        Ok(out)
    }
}

/// Read the header alone when polling. Opening the file pins this version for
/// the rest of the read, even if another process has since replaced it.
fn open(root: &Path) -> io::Result<Option<(Cursor, File)>> {
    let dir = root.join("index");
    let path = dir.join(EVENTS);
    for p in [&dir, &path] {
        let meta = match fs::symlink_metadata(p) {
            Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
            result => result?,
        };
        if (p == &dir && !meta.is_dir()) || (p == &path && !meta.is_file()) {
            return Err(ErrorKind::InvalidInput.into());
        }
    }
    let mut file = match File::open(&path) {
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
        result => result?,
    };
    let meta = file.metadata()?;
    if meta.len() < HEADER as u64 || meta.len() > MAX_BYTES as u64 {
        return Ok(None);
    }
    let mut buf = [0; HEADER];
    file.read_exact(&mut buf)?;
    let Some(head) = std::str::from_utf8(&buf).ok().and_then(Cursor::parse) else {
        return Ok(None);
    };
    if head.epoch.len() != 16 || head.seq == u64::MAX || buf.last() != Some(&b'\n') {
        return Ok(None);
    }
    Ok(Some((head, file)))
}

pub(super) fn newest(root: &Path) -> io::Result<Option<Cursor>> {
    Ok(open(root)?.map(|(head, _)| head))
}

pub(super) fn read(root: &Path, known: Option<&Cursor>) -> io::Result<Option<Snapshot>> {
    let Some((head, file)) = open(root)? else {
        return Ok(None);
    };
    if known == Some(&head) {
        return Ok(None);
    }
    let mut lines = String::new();
    file.take(MAX_BYTES as u64).read_to_string(&mut lines)?;
    let mut last = head.seq.saturating_add(1);
    for (i, line) in lines.lines().enumerate() {
        let Some(row) = Row::parse(line) else {
            return Ok(None);
        };
        if i >= IN_ALL || row.seq == 0 || row.seq >= last {
            return Ok(None);
        }
        last = row.seq;
    }
    Ok(Some(Snapshot { head, lines }))
}

fn lock(dir: &Path) -> io::Result<File> {
    match fs::DirBuilder::new().mode(0o700).create(dir) {
        Err(e) if e.kind() == ErrorKind::AlreadyExists => {}
        result => result?,
    }
    if !fs::symlink_metadata(dir)?.is_dir() {
        return Err(ErrorKind::InvalidInput.into());
    }
    let path = dir.join(LOCK);
    match fs::symlink_metadata(&path) {
        Ok(meta) if meta.is_file() => {}
        Err(e) if e.kind() == ErrorKind::NotFound => {}
        _ => return Err(ErrorKind::InvalidInput.into()),
    }
    let file = OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .mode(0o600)
        .open(&path)?;
    let start = Instant::now();
    loop {
        match file.try_lock() {
            Ok(()) => break,
            Err(fs::TryLockError::WouldBlock) if start.elapsed() < Duration::from_secs(2) => {
                std::thread::sleep(Duration::from_millis(2))
            }
            Err(_) => return Err(ErrorKind::WouldBlock.into()),
        }
    }
    if !current(&file, dir)? {
        return Err(ErrorKind::InvalidData.into());
    }
    Ok(file)
}

fn current(file: &File, dir: &Path) -> io::Result<bool> {
    let held = file.metadata()?;
    let named = fs::symlink_metadata(dir.join(LOCK))?;
    Ok(named.is_file() && named.dev() == held.dev() && named.ino() == held.ino())
}

fn append(root: &Path, batch: &[String]) -> io::Result<()> {
    let dir = root.join("index");
    let guard = lock(&dir)?;
    let old = match read(root, None) {
        Ok(Some(file)) => file,
        Ok(None) => Snapshot::empty()?,
        Err(e) if e.kind() == ErrorKind::InvalidData => Snapshot::empty()?,
        Err(e) => return Err(e),
    };
    let snapshot = old.add(batch, millis())?;
    // The only writer owns the lock. A leftover temporary file can only be
    // from an interrupted write. Never open an existing file for truncation.
    let tmp = dir.join(TEMP);
    if !current(&guard, &dir)? {
        return Err(ErrorKind::InvalidData.into());
    }
    match fs::remove_file(&tmp) {
        Err(e) if e.kind() == ErrorKind::NotFound => {}
        result => result?,
    }
    let mut file = OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(&tmp)?;
    file.write_all(snapshot.as_bytes())?;
    fs::rename(&tmp, dir.join(EVENTS))
}

struct Job {
    root: PathBuf,
    payload: String,
}

// Bound bytes as well as job count. A slow disk never blocks a tool call.
static PENDING: AtomicUsize = AtomicUsize::new(0);
static DROPPED: AtomicUsize = AtomicUsize::new(0);
static QUEUE: OnceLock<Option<SyncSender<Job>>> = OnceLock::new();

pub(super) fn enqueue(root: &Path, time: u64, session: &str, body: &Value) {
    let payload = format!("{time}\t{}\t{body}", Value::from(session));
    let size = payload.len();
    // Allow space for ranks, timestamps and cursors when paging the result.
    if size > crate::ANSWER_MAX_BYTES.saturating_sub(2048) {
        DROPPED.fetch_add(1, Ordering::Relaxed);
        return;
    }
    let Some(tx) = QUEUE.get_or_init(|| {
        let (tx, rx) = sync_channel(4096);
        std::thread::Builder::new()
            .spawn(move || run(rx))
            .ok()
            .map(|_| tx)
    }) else {
        DROPPED.fetch_add(1, Ordering::Relaxed);
        return;
    };
    let before = PENDING.fetch_add(size, Ordering::AcqRel);
    if before > MAX_BYTES.saturating_sub(size)
        || tx
            .try_send(Job {
                root: root.to_path_buf(),
                payload,
            })
            .is_err()
    {
        PENDING.fetch_sub(size, Ordering::AcqRel);
        DROPPED.fetch_add(1, Ordering::Relaxed);
    }
}

fn run(rx: Receiver<Job>) {
    while let Ok(first) = rx.recv() {
        let mut groups: BTreeMap<PathBuf, Vec<String>> = BTreeMap::new();
        let mut size = 0usize;
        for job in std::iter::once(first).chain(rx.try_iter().take(511)) {
            size = size.saturating_add(job.payload.len());
            groups.entry(job.root).or_default().push(job.payload);
        }
        for (root, batch) in groups {
            if append(&root, &batch).is_err() {
                let previous = DROPPED.fetch_add(batch.len(), Ordering::Relaxed);
                if previous == 0 {
                    let _ = std::io::stderr()
                        .lock()
                        .write_all(b"exograph: could not write live activity, dropping events\n");
                }
            }
        }
        PENDING.fetch_sub(size, Ordering::AcqRel);
    }
}

/// Drain the recorder before a short-lived process exits. The index is disposable,
/// so a broken or locked file must not hold up shutdown indefinitely.
pub fn flush() {
    drain(Duration::from_secs(3));
}

pub(super) fn drain(timeout: Duration) {
    let start = Instant::now();
    while PENDING.load(Ordering::Acquire) != 0 && start.elapsed() < timeout {
        std::thread::sleep(Duration::from_millis(2));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::events::tests::root;

    #[test]
    fn prune_by_age_session_and_root_without_reusing_an_id() {
        let dir = root();
        let now = millis();
        let mut batch = Vec::new();
        for i in 0..5_010 {
            batch.push(format!("{now}\t\"s{i}\"\t{{}}"));
        }
        append(&dir, &batch).unwrap();
        let file = read(&dir, None).unwrap().unwrap();
        assert_eq!(file.rows().count(), 5_000);
        assert_eq!(file.rows().next_back().unwrap().seq, 11);
        let mut burst = vec![format!("{now}\t\"same\"\t{{}}"); 1_001];
        burst.push("0\t\"expired\"\t{}".to_string());
        append(&dir, &burst).unwrap();
        let next = read(&dir, None).unwrap().unwrap();
        assert_eq!(next.head.epoch, file.head.epoch);
        assert_eq!(next.head.seq, 6_012);
        assert_eq!(next.rows().next().unwrap().seq, 6_011);
        assert_eq!(
            next.rows().filter(|r| r.session == "\"same\"").count(),
            1_000
        );
        assert!(!next.lines.contains("expired"));
        assert!(!next.rows().any(|r| r.seq == 5_011));
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn independent_writers_publish_one_sequence_and_recover_a_damaged_file() {
        let dir = root();
        let mut threads = Vec::new();
        for i in 0..3 {
            let root = dir.clone();
            threads.push(std::thread::spawn(move || {
                for _ in 0..10 {
                    append(&root, &[format!("{}\t\"s{i}\"\t{{}}", millis())]).unwrap();
                }
            }));
        }
        for t in threads {
            t.join().unwrap();
        }
        let file = read(&dir, None).unwrap().unwrap();
        assert_eq!(file.rows().count(), 30);
        for (i, row) in file.rows().rev().enumerate() {
            assert_eq!(row.seq, 1 + i as u64);
        }
        fs::write(dir.join("index").join(EVENTS), "broken").unwrap();
        assert!(read(&dir, None).unwrap().is_none());
        append(&dir, &[format!("{}\t\"new\"\t{{}}", millis())]).unwrap();
        let fresh = read(&dir, None).unwrap().unwrap();
        assert_eq!(fresh.head.seq, 1);
        assert_ne!(fresh.head.epoch, file.head.epoch);
        fs::remove_dir_all(&dir).unwrap();
        assert!(append(&dir, &[]).is_err());
        assert!(!dir.exists());
    }
}
