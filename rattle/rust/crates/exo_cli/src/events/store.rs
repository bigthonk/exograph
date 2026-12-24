//! All processes append under one file lock. Readers hold no lock. A rename
//! publishes a whole snapshot with its high-water mark and the pruning applied.
//! The fixed-size first line is the cursor. Each remaining line is a sequence,
//! finish time, JSON session string and JSON body separated by tabs, newest
//! first. JSON escapes tabs and newlines. Pruning never parses the bodies.

use crate::serve::lock as mutex;
use std::collections::BTreeMap;
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufRead, BufReader, BufWriter, ErrorKind, Read, Seek, SeekFrom, Write};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc::{Receiver, SyncSender, sync_channel};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use exo_access::{OsRandom, RandomSource};
use exo_json::Value;

use super::Cursor;

const KEEP_MS: u64 = 86_400_000;
const PER_SESSION: usize = 1_000;
const IN_ALL: usize = 5_000;
// The queue is bounded independently of retention. A valid answer can
// contain long locations, so a fixed byte budget must not shorten history.
const QUEUE_BYTES: usize = 16 * 1024 * 1024;
const ROW_BYTES: u64 = QUEUE_BYTES as u64 + 32;
const MAX_BYTES: u64 = IN_ALL as u64 * ROW_BYTES + HEADER as u64;
const HEADER: usize = 16 + 1 + 20 + 1;
const EVENTS: &str = "events-v1.rattle";
const LOCK: &str = "events-v1.lock";
const NONCE_BYTES: usize = 16;
const SNAPSHOT_WAIT: Duration = Duration::from_millis(500);

pub(super) fn millis() -> u64 {
    let elapsed = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    u64::try_from(elapsed.as_millis()).unwrap_or(u64::MAX)
}

pub(super) struct Row<'a> {
    pub seq: u64,
    pub time: u64,
    pub session: &'a str,
    pub body: &'a str,
}

impl<'a> Row<'a> {
    pub fn parse(line: &'a str) -> Option<Self> {
        let mut parts = line.splitn(4, '\t');
        Some(Self {
            seq: parts.next()?.parse().ok()?,
            time: parts.next()?.parse().ok()?,
            session: parts.next()?,
            body: parts.next()?,
        })
    }
}

pub(super) struct Snapshot {
    pub head: Cursor,
    file: Option<File>,
    offsets: Vec<(u64, usize)>,
}

impl Snapshot {
    /// A reader pins one generation. Keep only offsets in memory, even when
    /// many search calls named long paths. SSE reads in reverse order.
    pub fn lines(&mut self) -> impl DoubleEndedIterator<Item = io::Result<String>> + '_ {
        let file = &mut self.file;
        self.offsets.iter().map(move |&(offset, len)| {
            let f = file.as_mut().ok_or(ErrorKind::InvalidData)?;
            f.seek(SeekFrom::Start(offset))?;
            let mut bytes = vec![0; len];
            f.read_exact(&mut bytes)?;
            String::from_utf8(bytes).map_err(|_| ErrorKind::InvalidData.into())
        })
    }

    /// Save only the unused offsets between batches. Slow subscribers do not
    /// pin a file descriptor or keep a deleted log alive.
    pub(super) fn remaining(mut self, n: usize) -> Option<Replay> {
        self.offsets.truncate(self.offsets.len().saturating_sub(n));
        if self.offsets.is_empty() {
            None
        } else {
            Some(Replay {
                head: self.head,
                offsets: self.offsets,
            })
        }
    }

    fn empty() -> io::Result<Self> {
        let mut bytes = [0; 8];
        OsRandom.fill(&mut bytes).map_err(|_| ErrorKind::Other)?;
        Ok(Self {
            head: Cursor {
                epoch: exo_hash::hex_encode(&bytes),
                seq: 0,
            },
            file: None,
            offsets: Vec::new(),
        })
    }

    fn add(&mut self, file: &mut File, batch: &[String], now: u64) -> io::Result<()> {
        let head = self
            .head
            .seq
            .checked_add(batch.len() as u64)
            .ok_or(ErrorKind::InvalidData)?;
        let mut out = BufWriter::new(file);
        writeln!(out, "{}-{head:020}", self.head.epoch)?;
        let new = batch.iter().rev().enumerate().map(|(i, payload)| {
            let seq = head - i as u64;
            Ok(format!("{seq}\t{payload}"))
        });
        let mut sessions = BTreeMap::new();
        let mut kept = 0;
        let cutoff = now.saturating_sub(KEEP_MS);
        for line in new.chain(self.lines()) {
            let line = line?;
            let Some(row) = Row::parse(&line) else {
                continue;
            };
            if row.time < cutoff {
                continue;
            }
            let n = sessions.entry(row.session.to_string()).or_insert(0usize);
            if *n == PER_SESSION {
                continue;
            }
            if kept == IN_ALL {
                break;
            }
            *n += 1;
            kept += 1;
            writeln!(out, "{line}")?;
        }
        out.flush()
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
    if meta.len() < HEADER as u64 || meta.len() > MAX_BYTES {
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

pub(super) struct Replay {
    head: Cursor,
    offsets: Vec<(u64, usize)>,
}

pub(super) fn read(root: &Path, known: Option<&Cursor>) -> io::Result<Option<Snapshot>> {
    resume(root, known, None)
}

pub(super) fn resume(
    root: &Path,
    known: Option<&Cursor>,
    cached: Option<Replay>,
) -> io::Result<Option<Snapshot>> {
    let Some((head, file)) = open(root)? else {
        return Ok(None);
    };
    if known == Some(&head) {
        return Ok(None);
    }
    if let Some(replay) = cached {
        if replay.head == head {
            return Ok(Some(Snapshot {
                head,
                file: Some(file),
                offsets: replay.offsets,
            }));
        }
    }
    let mut reader = BufReader::new(file);
    let mut offset = HEADER as u64;
    let mut offsets = Vec::new();
    let mut last = head.seq.saturating_add(1);
    let mut line = String::new();
    for i in 0..=IN_ALL {
        line.clear();
        let n = reader.by_ref().take(ROW_BYTES).read_line(&mut line)?;
        if n == 0 {
            break;
        }
        let Some(row) = line.strip_suffix('\n').and_then(Row::parse) else {
            return Ok(None);
        };
        if i >= IN_ALL || row.seq == 0 || row.seq >= last || row.session.len() > 256 {
            return Ok(None);
        }
        // Rows are newest first. For a live subscriber the rest of this
        // generation has already been consumed, including any hidden calls.
        if known.is_some_and(|c| c.epoch == head.epoch && row.seq <= c.seq) {
            break;
        }
        // Prune on publication, as the reference does, so idle readers
        // observe a stable snapshot until the next append.
        offsets.push((offset, n - 1));
        last = row.seq;
        offset += n as u64;
    }
    Ok(Some(Snapshot {
        head,
        file: Some(reader.into_inner()),
        offsets,
    }))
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
    remove_abandoned(&dir, &guard)?;
    let generation = identity(&dir)?;
    let mut old = match read(root, None) {
        Ok(Some(file)) => file,
        Ok(None) => Snapshot::empty()?,
        Err(e) if e.kind() == ErrorKind::InvalidData => Snapshot::empty()?,
        Err(e) => return Err(e),
    };
    publish(&dir, &guard, generation, |file| {
        old.add(file, batch, millis())
    })
}

fn identity(dir: &Path) -> io::Result<Option<(u64, u64)>> {
    match fs::symlink_metadata(dir.join(EVENTS)) {
        Ok(meta) if meta.is_file() => Ok(Some((meta.dev(), meta.ino()))),
        Ok(_) => Err(ErrorKind::InvalidInput.into()),
        Err(e) if e.kind() == ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e),
    }
}

// The exclusive writer is the only process entitled to have a staging file.
fn remove_abandoned(dir: &Path, guard: &File) -> io::Result<()> {
    for entry in fs::read_dir(dir)? {
        let entry = entry?;
        let name = entry.file_name();
        let Some(nonce) = name
            .to_str()
            .and_then(|n| n.strip_prefix("events-v1-"))
            .and_then(|n| n.strip_suffix(".tmp"))
        else {
            continue;
        };
        if nonce.len() == 2 * NONCE_BYTES
            && exo_hash::is_lower_hex(nonce)
            && entry.file_type()?.is_file()
        {
            if !current(guard, dir)? {
                return Err(ErrorKind::InvalidData.into());
            }
            let _ = fs::remove_file(entry.path());
        }
    }
    Ok(())
}

fn publish(
    dir: &Path,
    guard: &File,
    generation: Option<(u64, u64)>,
    write: impl FnOnce(&mut File) -> io::Result<()>,
) -> io::Result<()> {
    // Give this generation its own staging name. After creation, check that
    // this is still our directory. If it disappears after the check, rename
    // cannot find our source in a replacement directory.
    let mut nonce = [0; NONCE_BYTES];
    OsRandom.fill(&mut nonce).map_err(|_| ErrorKind::Other)?;
    let tmp = dir.join(format!("events-v1-{}.tmp", exo_hash::hex_encode(&nonce)));
    let mut file = OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(&tmp)?;
    let result = (|| {
        if !current(guard, dir)? {
            return Err(ErrorKind::InvalidData.into());
        }
        write(&mut file)?;
        // Deleting just the snapshot also resets history, even when the
        // directory and writer lock survived a rebuild.
        if !current(guard, dir)? || identity(dir)? != generation {
            return Err(ErrorKind::InvalidData.into());
        }
        fs::rename(&tmp, dir.join(EVENTS))
    })();
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result
}

struct Job {
    root: PathBuf,
    payload: String,
}

// Only calls occupy the bounded queue. These counters describe its FIFO
// order, including the batch currently being written. No disk I/O runs
// under the progress lock.
#[derive(Default)]
struct Progress {
    bytes: usize,
    submitted: u64,
    finished: u64,
    readers: Vec<u64>,
}

impl Progress {
    fn batch_size(&self) -> usize {
        // An active reader need not wait for later calls in the same batch.
        let end = self
            .readers
            .iter()
            .copied()
            .filter(|&n| n > self.finished)
            .min()
            .unwrap_or(self.submitted);
        (end - self.finished).min(512) as usize
    }
}

struct Recorder {
    tx: SyncSender<Job>,
    progress: Arc<Mutex<Progress>>,
}

impl Recorder {
    fn new() -> (Self, Receiver<Job>) {
        let (tx, rx) = sync_channel(4096);
        (
            Self {
                tx,
                progress: Arc::new(Mutex::new(Progress::default())),
            },
            rx,
        )
    }

    fn submit(&self, job: Job) -> bool {
        let size = job.payload.len();
        let mut p = mutex(&self.progress);
        if size > QUEUE_BYTES - p.bytes || self.tx.try_send(job).is_err() {
            return false;
        }
        p.bytes += size;
        p.submitted += 1;
        true
    }

    fn wait_for_snapshot(&self, budget: Duration) {
        let start = Instant::now();
        let mut p = mutex(&self.progress);
        let target = p.submitted;
        if target == p.finished {
            return;
        }
        p.readers.push(target);
        while p.finished < target && start.elapsed() < budget {
            drop(p);
            std::thread::sleep(Duration::from_millis(2));
            p = mutex(&self.progress);
        }
        // Other readers can share this target. Remove only this request
        // so a timeout never leaves a stale batch boundary.
        if let Some(i) = p.readers.iter().position(|&n| n == target) {
            p.readers.swap_remove(i);
        }
    }
}

static DROPPED: AtomicUsize = AtomicUsize::new(0);
static QUEUE: OnceLock<Option<Recorder>> = OnceLock::new();

pub(super) fn enqueue(root: &Path, time: u64, session: &str, body: &Value) {
    let payload = format!("{time}\t{}\t{body}", Value::from(session));
    if payload.len() > QUEUE_BYTES {
        DROPPED.fetch_add(1, Ordering::Relaxed);
        return;
    }
    let Some(recorder) = QUEUE.get_or_init(|| {
        let (recorder, rx) = Recorder::new();
        let progress = recorder.progress.clone();
        match std::thread::Builder::new().spawn(move || run(rx, &progress)) {
            Ok(_) => Some(recorder),
            Err(_) => {
                let _ = std::io::stderr().lock().write_all(
                    b"exograph: could not start live activity recorder, dropping events\n",
                );
                None
            }
        }
    }) else {
        DROPPED.fetch_add(1, Ordering::Relaxed);
        return;
    };
    if !recorder.submit(Job {
        root: root.to_path_buf(),
        payload,
    }) {
        DROPPED.fetch_add(1, Ordering::Relaxed);
    }
}

fn run(rx: Receiver<Job>, progress: &Mutex<Progress>) {
    let mut warned = BTreeMap::<PathBuf, Instant>::new();
    while let Ok(first) = rx.recv() {
        let mut groups: BTreeMap<PathBuf, Vec<String>> = BTreeMap::new();
        let mut size = 0usize;
        let mut count = 0;
        let limit = mutex(progress).batch_size();
        for job in std::iter::once(first).chain(rx.try_iter()).take(limit) {
            count += 1;
            size = size.saturating_add(job.payload.len());
            groups.entry(job.root).or_default().push(job.payload);
        }
        for (root, batch) in groups {
            if append(&root, &batch).is_err() {
                DROPPED.fetch_add(batch.len(), Ordering::Relaxed);
                warned.retain(|_, when| when.elapsed() < Duration::from_secs(60));
                if let std::collections::btree_map::Entry::Vacant(e) = warned.entry(root) {
                    e.insert(Instant::now());
                    let _ = std::io::stderr()
                        .lock()
                        .write_all(b"exograph: could not write live activity, dropping events\n");
                }
            }
        }
        let mut p = mutex(progress);
        p.bytes -= size;
        p.finished += count;
    }
}

pub(super) fn wait_for_snapshot() {
    if let Some(Some(recorder)) = QUEUE.get() {
        recorder.wait_for_snapshot(SNAPSHOT_WAIT);
    }
}

/// Drain the recorder before a short-lived process exits. The index is disposable,
/// so a broken or locked file must not hold up shutdown indefinitely.
pub fn flush() {
    if let Some(Some(recorder)) = QUEUE.get() {
        let start = Instant::now();
        while mutex(&recorder.progress).bytes != 0 && start.elapsed() < Duration::from_secs(3) {
            std::thread::sleep(Duration::from_millis(2));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::events::tests::root;

    fn job(root: &Path) -> Job {
        Job {
            root: root.to_path_buf(),
            payload: format!("{}\t\"session\"\t{{}}", millis()),
        }
    }

    #[test]
    fn timed_out_readers_preserve_channel_capacity_and_batch_size() {
        let dir = root();
        let (recorder, _rx) = Recorder::new();
        // Leave the writer stopped so every wait expires. A marker in
        // the call queue would steal the last slot and split the batch.
        for i in 0..4095 {
            assert!(recorder.submit(job(&dir)));
            if i < 100 {
                recorder.wait_for_snapshot(Duration::ZERO);
            }
        }
        recorder.wait_for_snapshot(Duration::ZERO);
        assert!(recorder.submit(job(&dir)));
        assert!(!recorder.submit(job(&dir)));
        let p = mutex(&recorder.progress);
        assert!(p.readers.is_empty());
        assert_eq!(p.batch_size(), 512);
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn a_trace_waits_only_for_earlier_calls_and_times_out_with_history_intact() {
        let dir = root();
        let other = root();
        let guard = lock(&other.join("index")).unwrap();
        let (recorder, rx) = Recorder::new();
        let recorder = Arc::new(recorder);
        assert!(recorder.submit(job(&dir)));
        let reader = recorder.clone();
        let first = std::thread::spawn(move || reader.wait_for_snapshot(Duration::from_secs(3)));
        let start = Instant::now();
        while mutex(&recorder.progress).readers.is_empty() {
            assert!(start.elapsed() < Duration::from_secs(2));
            std::thread::sleep(Duration::from_millis(2));
        }
        // Register both readers before starting the writer. The second
        // call must not enter the first batch or hold up the first reader.
        assert!(recorder.submit(job(&other)));
        let reader = recorder.clone();
        let second = std::thread::spawn(move || reader.wait_for_snapshot(Duration::from_secs(3)));
        let start = Instant::now();
        while mutex(&recorder.progress).readers.len() != 2 {
            assert!(start.elapsed() < Duration::from_secs(2));
            std::thread::sleep(Duration::from_millis(2));
        }
        let progress = recorder.progress.clone();
        let writer = std::thread::spawn(move || run(rx, &progress));
        first.join().unwrap();
        assert_eq!(newest(&dir).unwrap().unwrap().seq, 1);
        assert_eq!(mutex(&recorder.progress).readers, vec![2]);

        // The next reader waits for the second call but can still use
        // the published snapshot if that writer stays locked.
        let start = Instant::now();
        recorder.wait_for_snapshot(SNAPSHOT_WAIT);
        let elapsed = start.elapsed();
        assert!(elapsed >= Duration::from_millis(500));
        assert!(elapsed < Duration::from_millis(850));
        assert_eq!(newest(&dir).unwrap().unwrap().seq, 1);
        assert!(newest(&other).unwrap().is_none());
        drop(guard);
        second.join().unwrap();
        assert_eq!(newest(&other).unwrap().unwrap().seq, 1);
        drop(recorder);
        writer.join().unwrap();
        fs::remove_dir_all(dir).unwrap();
        fs::remove_dir_all(other).unwrap();
    }

    #[test]
    fn a_deleted_index_cannot_publish_over_a_new_generation() {
        let root = root();
        let dir = root.join("index");
        let old = lock(&dir).unwrap();
        fs::remove_dir_all(&dir).unwrap();
        append(&root, &[format!("{}\t\"new\"\t{{}}", millis())]).unwrap();
        let fresh = newest(&root).unwrap().unwrap();
        assert!(publish(&dir, &old, None, |f| f.write_all(b"stale")).is_err());
        assert_eq!(newest(&root).unwrap(), Some(fresh));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn deleting_only_the_snapshot_blocks_a_stale_publication() {
        let root = root();
        let dir = root.join("index");
        let call = format!("{}\t\"s\"\t{{}}", millis());
        append(&root, std::slice::from_ref(&call)).unwrap();
        let guard = lock(&dir).unwrap();
        let result = publish(&dir, &guard, identity(&dir).unwrap(), |f| {
            f.write_all(b"old")?;
            fs::remove_file(dir.join(EVENTS))
        });
        assert!(result.is_err());
        assert!(newest(&root).unwrap().is_none());
        drop(guard);
        let abandoned = dir.join("events-v1-0123456789abcdef0123456789abcdef.tmp");
        let unrelated = dir.join("events-v1-0123456789abcdef.tmp");
        fs::write(&unrelated, "keep").unwrap();
        fs::write(&abandoned, "interrupted").unwrap();
        append(&root, &[call]).unwrap();
        assert!(!abandoned.exists());
        assert!(unrelated.exists());
        assert_eq!(newest(&root).unwrap().unwrap().seq, 1);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn prune_by_age_session_and_root_without_reusing_an_id() {
        let dir = root();
        let now = millis();
        let mut batch = Vec::new();
        for i in 0..5_010 {
            batch.push(format!("{now}\t\"s{i}\"\t{{}}"));
        }
        append(&dir, &batch).unwrap();
        let mut file = read(&dir, None).unwrap().unwrap();
        assert_eq!(file.lines().count(), 5_000);
        assert_eq!(
            Row::parse(&file.lines().next_back().unwrap().unwrap())
                .unwrap()
                .seq,
            11
        );
        let mut burst = vec![format!("{now}\t\"same\"\t{{}}"); 1_001];
        burst.push("0\t\"expired\"\t{}".to_string());
        append(&dir, &burst).unwrap();
        let mut next = read(&dir, None).unwrap().unwrap();
        assert_eq!(next.head.epoch, file.head.epoch);
        assert_eq!(next.head.seq, 6_012);
        assert_eq!(
            Row::parse(&next.lines().next().unwrap().unwrap())
                .unwrap()
                .seq,
            6_011
        );
        assert_eq!(
            next.lines()
                .map(Result::unwrap)
                .filter(|s| Row::parse(s).unwrap().session == "\"same\"")
                .count(),
            1_000
        );
        assert!(!next.lines().any(|s| s.unwrap().contains("expired")));
        assert!(
            !next
                .lines()
                .any(|s| Row::parse(&s.unwrap()).unwrap().seq == 5_011)
        );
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
        let mut file = read(&dir, None).unwrap().unwrap();
        assert_eq!(file.lines().count(), 30);
        for (i, line) in file.lines().rev().enumerate() {
            let line = line.unwrap();
            let row = Row::parse(&line).unwrap();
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
