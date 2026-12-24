//! Sorted runs on disk: the thin IO half of [`crate::run`].
//!
//! - [`Source`] is where bytes come from: a file ([`FileSource`]) or memory
//!   ([`MemSource`]). Reads are ordinary positioned reads; nothing is mapped.
//! - [`Run`] is one open run. Opening reads the header, the two document lists, the
//!   table and the keys; a lookup then reads one postings list.
//! - [`Stack`] is the runs of one index, oldest first, answering lookups with
//!   tombstones and replacements applied.
//! - [`RunDir`] is a directory of numbered run files with a `CURRENT` file naming the
//!   live range, written by rename so that a reader sees the old stack or the new one.
//!
//! Like [`crate::run`], this module knows nothing about what the keys mean.

use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

use crate::run::{
    self, HEADER_LEN, Header, Layout, RunData, RunError, Section, Table, difference, union,
};

/// The most bytes read into memory for one section by default (1 GiB). A header may
/// claim any size; a claim past the limit is refused before anything is allocated.
pub const DEFAULT_SECTION_LIMIT: u64 = 1 << 30;

/// Why a run could not be read or written.
#[derive(Debug)]
pub enum StoreError {
    /// The operating system refused.
    Io(std::io::Error),
    /// The bytes are not a valid run.
    Run(RunError),
    /// The `CURRENT` file of a directory is damaged.
    BadCurrent,
}

impl From<RunError> for StoreError {
    fn from(error: RunError) -> StoreError {
        StoreError::Run(error)
    }
}

impl From<std::io::Error> for StoreError {
    fn from(error: std::io::Error) -> StoreError {
        StoreError::Io(error)
    }
}

/// Bytes that can be read at a position.
pub trait Source {
    /// The total length.
    fn size(&mut self) -> Result<u64, StoreError>;
    /// Fills `buf` from `offset`. An error when the bytes are not all there.
    fn read_at(&mut self, offset: u64, buf: &mut [u8]) -> Result<(), StoreError>;
}

/// A run held in memory. Counts what is read from it, for tests of how much a lookup
/// touches.
#[derive(Clone, Debug, Default)]
pub struct MemSource {
    pub bytes: Vec<u8>,
    /// The number of `read_at` calls so far.
    pub reads: u64,
    /// The number of bytes they returned.
    pub bytes_read: u64,
}

impl MemSource {
    pub fn new(bytes: Vec<u8>) -> MemSource {
        MemSource {
            bytes,
            reads: 0,
            bytes_read: 0,
        }
    }
}

impl Source for MemSource {
    fn size(&mut self) -> Result<u64, StoreError> {
        Ok(self.bytes.len() as u64)
    }

    fn read_at(&mut self, offset: u64, buf: &mut [u8]) -> Result<(), StoreError> {
        let start = match usize::try_from(offset) {
            Ok(s) => s,
            Err(_) => return Err(StoreError::Run(RunError::Truncated)),
        };
        let end = match start.checked_add(buf.len()) {
            Some(e) => e,
            None => return Err(StoreError::Run(RunError::Truncated)),
        };
        match self.bytes.get(start..end) {
            Some(part) => {
                buf.copy_from_slice(part);
                self.reads += 1;
                self.bytes_read += buf.len() as u64;
                Ok(())
            }
            None => Err(StoreError::Run(RunError::Truncated)),
        }
    }
}

/// A run in a file.
#[derive(Debug)]
pub struct FileSource {
    file: File,
}

impl FileSource {
    pub fn open(path: &Path) -> Result<FileSource, StoreError> {
        Ok(FileSource {
            file: File::open(path)?,
        })
    }
}

impl Source for FileSource {
    fn size(&mut self) -> Result<u64, StoreError> {
        Ok(self.file.seek(SeekFrom::End(0))?)
    }

    fn read_at(&mut self, offset: u64, buf: &mut [u8]) -> Result<(), StoreError> {
        self.file.seek(SeekFrom::Start(offset))?;
        self.file.read_exact(buf)?;
        Ok(())
    }
}

/// Reads `len` bytes at `offset`, refusing a length past `limit`.
fn read_section<S: Source>(
    source: &mut S,
    offset: u64,
    len: u64,
    limit: u64,
) -> Result<Vec<u8>, StoreError> {
    if len > limit {
        return Err(StoreError::Run(RunError::TooLarge));
    }
    let len = match usize::try_from(len) {
        Ok(l) => l,
        Err(_) => return Err(StoreError::Run(RunError::TooLarge)),
    };
    let mut buf: Vec<u8> = vec![0; len];
    source.read_at(offset, &mut buf)?;
    Ok(buf)
}

/// One open run.
#[derive(Debug)]
pub struct Run<S: Source> {
    source: S,
    header: Header,
    layout: Layout,
    limit: u64,
    table: Table,
    ids: Vec<u64>,
    removed: Vec<u64>,
}

impl<S: Source> Run<S> {
    /// Opens a run with [`DEFAULT_SECTION_LIMIT`].
    pub fn open(source: S) -> Result<Run<S>, StoreError> {
        Run::open_with_limit(source, DEFAULT_SECTION_LIMIT)
    }

    /// Opens a run: reads and checks everything but the postings. No section longer
    /// than `limit` bytes is read, now or later.
    pub fn open_with_limit(mut source: S, limit: u64) -> Result<Run<S>, StoreError> {
        let size = source.size()?;
        if size < HEADER_LEN as u64 {
            return Err(StoreError::Run(RunError::Truncated));
        }
        let mut head = [0u8; HEADER_LEN];
        source.read_at(0, &mut head)?;
        let header = run::parse_header(&head)?;
        let layout = run::layout(&header)?;
        if layout.file_len != size {
            return Err(StoreError::Run(RunError::BadLength));
        }
        let removed = run::parse_id_section(
            &read_section(&mut source, layout.removed_at, header.removed_len, limit)?,
            header.removed_count,
            header.removed_sum,
            Section::Removed,
        )?;
        let ids = run::parse_id_section(
            &read_section(&mut source, layout.ids_at, header.ids_len, limit)?,
            header.id_count,
            header.ids_sum,
            Section::Ids,
        )?;
        if !run::intersect(&removed, &ids).is_empty() {
            return Err(StoreError::Run(RunError::BadMembership));
        }
        let table = Table::parse(
            &header,
            read_section(&mut source, layout.table_at, layout.table_len, limit)?,
            read_section(&mut source, layout.keys_at, header.keys_len, limit)?,
        )?;
        Ok(Run {
            source,
            header,
            layout,
            limit,
            table,
            ids,
            removed,
        })
    }

    /// The caller's tag of the run.
    pub fn kind(&self) -> u32 {
        self.header.kind
    }

    /// The documents the run describes, ascending.
    pub fn ids(&self) -> &[u64] {
        &self.ids
    }

    /// The documents the run deletes, ascending.
    pub fn removed(&self) -> &[u64] {
        &self.removed
    }

    /// The number of keys.
    pub fn key_count(&self) -> usize {
        self.table.len()
    }

    /// The documents posted under `key` in this run alone, ascending; empty when the
    /// key is absent. Reads that one postings list. A document outside the run's `ids`
    /// in the list is an error.
    pub fn postings(&mut self, key: &[u8]) -> Result<Vec<u64>, StoreError> {
        let at = match self.table.find(key) {
            Some(at) => at,
            None => return Ok(Vec::new()),
        };
        let (start, len) = match self.table.postings_range(at) {
            Some(range) => range,
            None => return Err(StoreError::Run(RunError::BadTable)),
        };
        let offset = match self.layout.postings_at.checked_add(start) {
            Some(o) => o,
            None => return Err(StoreError::Run(RunError::BadLength)),
        };
        let bytes = read_section(&mut self.source, offset, len, self.limit)?;
        let posted = run::parse_postings(&bytes)?;
        if !run::is_subset(&posted, &self.ids) {
            return Err(StoreError::Run(RunError::BadMembership));
        }
        Ok(posted)
    }

    /// The whole run, read again from the start and fully checked.
    pub fn read_all(&mut self) -> Result<RunData, StoreError> {
        let bytes = read_section(&mut self.source, 0, self.layout.file_len, self.limit)?;
        Ok(run::parse_run(&bytes)?)
    }

    /// The source, back.
    pub fn into_source(self) -> S {
        self.source
    }
}

/// The runs of one index, oldest first.
#[derive(Debug)]
pub struct Stack<S: Source> {
    runs: Vec<Run<S>>,
    kind: u32,
    /// Per run, the documents newer runs shadow in it.
    shadows: Vec<Vec<u64>>,
    /// The documents of the whole stack: every run's `ids` less its shadow.
    live: Vec<u64>,
}

impl<S: Source> Stack<S> {
    /// A stack of the given runs, oldest first, all of kind `kind`.
    pub fn new(runs: Vec<Run<S>>, kind: u32) -> Result<Stack<S>, StoreError> {
        let mut shadows: Vec<Vec<u64>> = Vec::with_capacity(runs.len());
        for _ in 0..runs.len() {
            shadows.push(Vec::new());
        }
        let mut shadow: Vec<u64> = Vec::new();
        let mut live: Vec<u64> = Vec::new();
        let mut i = runs.len();
        while i > 0 {
            i -= 1;
            let run = &runs[i];
            if run.kind() != kind {
                return Err(StoreError::Run(RunError::KindMismatch));
            }
            live = union(&live, &difference(run.ids(), &shadow));
            let next = union(&shadow, &union(run.ids(), run.removed()));
            shadows[i] = shadow;
            shadow = next;
        }
        Ok(Stack {
            runs,
            kind,
            shadows,
            live,
        })
    }

    /// The number of runs.
    pub fn len(&self) -> usize {
        self.runs.len()
    }

    pub fn is_empty(&self) -> bool {
        self.runs.is_empty()
    }

    /// Every document of the index, ascending.
    pub fn ids(&self) -> &[u64] {
        &self.live
    }

    /// The documents posted under `key`, ascending: each run's list less the documents
    /// that newer runs replaced or removed.
    pub fn lookup(&mut self, key: &[u8]) -> Result<Vec<u64>, StoreError> {
        let mut found: Vec<u64> = Vec::new();
        let mut i = 0;
        while i < self.runs.len() {
            let posted = self.runs[i].postings(key)?;
            if !posted.is_empty() {
                found = union(&found, &difference(&posted, &self.shadows[i]));
            }
            i += 1;
        }
        Ok(found)
    }

    /// The stack as one run ([`run::merge_runs`]), with every run read whole and
    /// fully checked first.
    pub fn merged(&mut self) -> Result<RunData, StoreError> {
        let mut all: Vec<RunData> = Vec::with_capacity(self.runs.len());
        let mut i = 0;
        while i < self.runs.len() {
            all.push(self.runs[i].read_all()?);
            i += 1;
        }
        Ok(run::merge_runs(self.kind, &all)?)
    }
}

/// A stack of runs held in memory, oldest first.
pub fn mem_stack(files: &[Vec<u8>], kind: u32) -> Result<Stack<MemSource>, StoreError> {
    let mut runs: Vec<Run<MemSource>> = Vec::with_capacity(files.len());
    for bytes in files {
        runs.push(Run::open(MemSource::new(bytes.clone()))?);
    }
    Stack::new(runs, kind)
}

/// The first eight bytes of a `CURRENT` file.
pub const CURRENT_MAGIC: [u8; 8] = *b"EXOCUR1\n";
/// The length of a `CURRENT` file.
pub const CURRENT_LEN: usize = 32;

/// The bytes of a `CURRENT` file: the magic, `first` and `next` as little-endian
/// `u64`, and the FNV-1a 64 of those 24 bytes. The live runs are numbered
/// `first..next`.
pub fn encode_current(first: u64, next: u64) -> Vec<u8> {
    let mut out: Vec<u8> = Vec::with_capacity(CURRENT_LEN);
    out.extend_from_slice(&CURRENT_MAGIC);
    out.extend_from_slice(&first.to_le_bytes());
    out.extend_from_slice(&next.to_le_bytes());
    let sum = run::fnv1a(&out);
    out.extend_from_slice(&sum.to_le_bytes());
    out
}

fn current_u64(bytes: &[u8], at: usize) -> Option<u64> {
    let part = bytes.get(at..at.checked_add(8)?)?;
    let mut raw = [0u8; 8];
    raw.copy_from_slice(part);
    Some(u64::from_le_bytes(raw))
}

/// Reads a `CURRENT` file: `(first, next)`.
pub fn parse_current(bytes: &[u8]) -> Option<(u64, u64)> {
    if bytes.len() != CURRENT_LEN || bytes.get(..8) != Some(&CURRENT_MAGIC[..]) {
        return None;
    }
    let first = current_u64(bytes, 8)?;
    let next = current_u64(bytes, 16)?;
    if current_u64(bytes, 24)? != run::fnv1a(bytes.get(..24)?) || first > next {
        return None;
    }
    Some((first, next))
}

/// The file name of run number `n`: twenty decimal digits and `.run`, so that names
/// sort as numbers do.
pub fn run_file_name(n: u64) -> String {
    let mut digits = [b'0'; 20];
    let mut rest = n;
    let mut i = digits.len();
    while i > 0 {
        i -= 1;
        digits[i] = b'0' + (rest % 10) as u8;
        rest /= 10;
    }
    let mut name = String::with_capacity(24);
    for d in digits {
        name.push(d as char);
    }
    name.push_str(".run");
    name
}

/// A directory holding the runs of one index.
///
/// One writer at a time; the caller sees to that. A reader that opened a stack keeps
/// reading the files it opened. Nothing here calls `fsync`: after a power loss the
/// directory may hold a damaged file, which every reader reports as an error, and the
/// index is then rebuilt from its documents.
#[derive(Clone, Debug)]
pub struct RunDir {
    dir: PathBuf,
    kind: u32,
    first: u64,
    next: u64,
}

impl RunDir {
    /// Opens the directory `dir`, which must exist. Without a `CURRENT` file it is an
    /// empty index.
    pub fn open(dir: &Path, kind: u32) -> Result<RunDir, StoreError> {
        let current = dir.join("CURRENT");
        let (first, next) = match std::fs::read(&current) {
            Ok(bytes) => match parse_current(&bytes) {
                Some(range) => range,
                None => return Err(StoreError::BadCurrent),
            },
            Err(error) => {
                if error.kind() == std::io::ErrorKind::NotFound {
                    (0, 0)
                } else {
                    return Err(StoreError::Io(error));
                }
            }
        };
        Ok(RunDir {
            dir: dir.to_path_buf(),
            kind,
            first,
            next,
        })
    }

    /// The number of live runs.
    pub fn run_count(&self) -> u64 {
        self.next - self.first
    }

    fn run_path(&self, n: u64) -> PathBuf {
        self.dir.join(run_file_name(n))
    }

    /// Writes `bytes` under `name` by way of a temporary file and a rename. The runs are
    /// part of a root's index, so the file is open to its owner only (0600 on Unix),
    /// however open the umask (`docs/CONTRACT.md`, section 1). What a run that was stopped
    /// left under the temporary name is removed first, so the file is this call's own
    /// (`O_EXCL`): it never keeps an older mode, and is never opened through a link.
    fn write_file(&self, name: &str, bytes: &[u8]) -> Result<(), StoreError> {
        use std::io::Write as _;
        let mut tmp_name = String::from(name);
        tmp_name.push_str(".tmp");
        let tmp = self.dir.join(tmp_name);
        let _ = std::fs::remove_file(&tmp);
        let mut options = std::fs::OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
        options.open(&tmp)?.write_all(bytes)?;
        std::fs::rename(&tmp, self.dir.join(name))?;
        Ok(())
    }

    /// The live runs, opened as a stack.
    pub fn stack(&self) -> Result<Stack<FileSource>, StoreError> {
        let mut runs: Vec<Run<FileSource>> = Vec::new();
        let mut n = self.first;
        while n < self.next {
            runs.push(Run::open(FileSource::open(&self.run_path(n))?)?);
            n += 1;
        }
        Stack::new(runs, self.kind)
    }

    /// Adds a run on top of the stack. The run must be of this directory's kind.
    pub fn push(&mut self, data: &RunData) -> Result<(), StoreError> {
        if data.kind != self.kind {
            return Err(StoreError::Run(RunError::KindMismatch));
        }
        let bytes = run::encode_run(data)?;
        let after = match self.next.checked_add(1) {
            Some(n) => n,
            None => return Err(StoreError::Run(RunError::TooLarge)),
        };
        self.write_file(&run_file_name(self.next), &bytes)?;
        self.write_file("CURRENT", &encode_current(self.first, after))?;
        self.next = after;
        Ok(())
    }

    /// Replaces the live runs by their merge, then deletes the old files. With one
    /// run and no tombstones in it, or none at all, nothing is written.
    pub fn merge(&mut self) -> Result<(), StoreError> {
        if self.first == self.next {
            return Ok(());
        }
        let mut stack = self.stack()?;
        let merged = stack.merged()?;
        let mut tombstones = false;
        for run in &stack.runs {
            tombstones = tombstones || !run.removed().is_empty();
        }
        if stack.len() == 1 && !tombstones {
            return Ok(());
        }
        let (old_first, old_next) = (self.first, self.next);
        let after = match old_next.checked_add(1) {
            Some(n) => n,
            None => return Err(StoreError::Run(RunError::TooLarge)),
        };
        self.write_file(&run_file_name(old_next), &run::encode_run(&merged)?)?;
        self.write_file("CURRENT", &encode_current(old_next, after))?;
        self.first = old_next;
        self.next = after;
        let mut n = old_first;
        while n < old_next {
            // A file that is already gone is no failure of the merge.
            let _ = std::fs::remove_file(self.run_path(n));
            n += 1;
        }
        Ok(())
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::run::tests::{Rng, meaning, random_run, resum};
    use crate::run::{RunBuilder, encode_run, merge_runs};

    /// A fresh, empty directory under the system's temporary directory.
    pub(crate) fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("exo_text-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn is_run_error(result: Result<Run<MemSource>, StoreError>, want: RunError) -> bool {
        matches!(result, Err(StoreError::Run(e)) if e == want)
    }

    #[test]
    fn a_lookup_reads_the_table_once_and_then_one_list() {
        let mut builder = RunBuilder::new(1);
        for id in 0..2000u64 {
            for k in 0..20u64 {
                builder.post(format!("key{:05}", (id * 7 + k * 13) % 5000).as_bytes(), id);
            }
        }
        let bytes = builder.encode().unwrap();
        let total = bytes.len() as u64;
        let postings_len = run::parse_header(&bytes).unwrap().postings_len;
        let run = Run::open(MemSource::new(bytes)).unwrap();
        assert_eq!(run.kind(), 1);
        assert_eq!(run.ids().len(), 2000);
        assert!(run.removed().is_empty());
        assert_eq!(run.key_count(), 5000);
        let source = run.into_source();
        assert_eq!(source.reads, 5, "header, removed, ids, table, keys");
        let opened = source.bytes_read;
        let mut run = Run::open(source).unwrap();
        let before = run.source.bytes_read;
        let posted = run.postings(b"key00013").unwrap();
        assert!(!posted.is_empty());
        assert!(run.postings(b"nokey").unwrap().is_empty());
        let after = run.source.bytes_read;
        assert_eq!(run.source.reads, 5 + 5 + 1, "one read for the list");
        assert!(after - before <= 2 * posted.len() as u64 + 2);
        assert!(postings_len > 40_000);
        assert_eq!(opened, total - postings_len, "all but the postings");
        let data = run.read_all().unwrap();
        let want: Vec<u64> = data
            .entries
            .iter()
            .find(|(k, _)| k == b"key00013")
            .unwrap()
            .1
            .clone();
        assert_eq!(posted, want);
    }

    #[test]
    fn a_stack_answers_as_its_merge_does() {
        let mut rng = Rng(2024);
        for _ in 0..300 {
            let runs: Vec<RunData> = (0..rng.below(5)).map(|_| random_run(&mut rng, 6)).collect();
            let files: Vec<Vec<u8>> = runs.iter().map(|r| encode_run(r).unwrap()).collect();
            let mut stack = mem_stack(&files, 6).unwrap();
            assert_eq!(stack.len(), runs.len());
            assert_eq!(stack.is_empty(), runs.is_empty());
            let merged = merge_runs(6, &runs).unwrap();
            assert_eq!(stack.merged().unwrap(), merged);
            assert_eq!(stack.ids(), &merged.ids[..]);
            let truth = meaning(&runs);
            let mut keys: Vec<Vec<u8>> = runs
                .iter()
                .flat_map(|r| r.entries.iter().map(|(k, _)| k.clone()))
                .collect();
            keys.push(b"zz-absent".to_vec());
            for key in keys {
                let want: Vec<u64> = truth
                    .iter()
                    .filter(|(_, keys)| keys.contains(&key))
                    .map(|(id, _)| *id)
                    .collect();
                assert_eq!(stack.lookup(&key).unwrap(), want);
            }
        }
        let files = [encode_run(&random_run(&mut rng, 6)).unwrap()];
        assert!(matches!(
            mem_stack(&files, 7),
            Err(StoreError::Run(RunError::KindMismatch))
        ));
    }

    #[test]
    fn opening_checks_what_it_reads() {
        let mut builder = RunBuilder::new(1);
        builder.post(b"abc", 1);
        builder.post(b"abd", 2);
        builder.post(b"abd", 900);
        builder.remove(5);
        let good = builder.encode().unwrap();
        let open = |bytes: &[u8]| Run::open(MemSource::new(bytes.to_vec()));
        assert!(open(&good).is_ok());
        assert!(is_run_error(open(&[]), RunError::Truncated));
        assert!(is_run_error(open(&good[..50]), RunError::Truncated));
        assert!(is_run_error(
            open(&good[..good.len() - 1]),
            RunError::BadLength
        ));
        // Any flipped bit outside the postings is found when the run is opened; one
        // inside them when the list is read or the run is read whole.
        let at = run::layout(&run::parse_header(&good).unwrap()).unwrap();
        for i in 0..good.len() {
            let mut bad = good.clone();
            bad[i] ^= 0x10;
            let opened = open(&bad);
            if (i as u64) < at.postings_at {
                assert!(opened.is_err(), "byte {i}");
            } else {
                let mut run = opened.unwrap();
                assert!(run.read_all().is_err(), "byte {i}");
                // A point read gives an error or a list; it does not panic.
                let _ = run.postings(b"abc");
                let _ = run.postings(b"abd");
            }
        }
        // A list naming a document the run does not have, behind valid checksums.
        let mut bad = good.clone();
        let last = bad.len() - 1;
        bad[last] ^= 1;
        resum(&mut bad);
        let mut run = open(&bad).unwrap();
        assert!(matches!(
            run.postings(b"abd"),
            Err(StoreError::Run(RunError::BadMembership))
        ));
        assert!(run.postings(b"abc").is_ok(), "other lists are still read");
        // A limit below a section's size.
        assert!(matches!(
            Run::open_with_limit(MemSource::new(good.clone()), 4),
            Err(StoreError::Run(RunError::TooLarge))
        ));
    }

    /// Random damage with the checksums repaired: opening and every lookup return,
    /// with a value or an error.
    #[test]
    fn damaged_runs_never_panic_a_reader() {
        let mut rng = Rng(31337);
        let mut builder = RunBuilder::new(1);
        for id in 0..40u64 {
            for _ in 0..6 {
                builder.post(&[b'a' + rng.below(4) as u8, b'a' + rng.below(4) as u8], id);
            }
        }
        builder.remove(77);
        let good = builder.encode().unwrap();
        let mut opened = 0;
        for round in 0..5000 {
            let mut bad = good.clone();
            for _ in 0..1 + rng.below(3) {
                let at = rng.below(bad.len());
                bad[at] = rng.next() as u8;
            }
            if round % 2 == 0 {
                resum(&mut bad);
            }
            if let Ok(mut run) = Run::open(MemSource::new(bad)) {
                opened += 1;
                for a in b'a'..b'f' {
                    for b in b'a'..b'f' {
                        if let Ok(ids) = run.postings(&[a, b]) {
                            assert!(run::is_ascending(&ids));
                        }
                    }
                }
                let _ = run.read_all();
            }
        }
        assert!(opened > 500, "{opened}");
    }

    #[test]
    fn current_files() {
        let bytes = encode_current(3, 9);
        assert_eq!(bytes.len(), CURRENT_LEN);
        assert_eq!(parse_current(&bytes), Some((3, 9)));
        assert_eq!(parse_current(&encode_current(0, 0)), Some((0, 0)));
        assert_eq!(parse_current(&encode_current(9, 3)), None);
        for i in 0..bytes.len() {
            let mut bad = bytes.clone();
            bad[i] ^= 4;
            assert_eq!(parse_current(&bad), None, "byte {i}");
        }
        assert_eq!(parse_current(&bytes[..31]), None);
        assert_eq!(parse_current(&[]), None);
        assert_eq!(run_file_name(0), "00000000000000000000.run");
        assert_eq!(run_file_name(42), "00000000000000000042.run");
        assert_eq!(run_file_name(u64::MAX), "18446744073709551615.run");
    }

    #[test]
    fn a_directory_of_runs() {
        let dir = temp_dir("rundir");
        let mut runs = RunDir::open(&dir, 5).unwrap();
        assert_eq!(runs.run_count(), 0);
        assert!(runs.stack().unwrap().is_empty());
        runs.merge().unwrap();

        // What a run that was stopped left under the temporary names, open to all.
        #[cfg(unix)]
        for name in [
            "CURRENT.tmp".to_string(),
            format!("{}.tmp", run_file_name(0)),
        ] {
            use std::os::unix::fs::PermissionsExt as _;
            std::fs::write(dir.join(&name), b"half").unwrap();
            std::fs::set_permissions(dir.join(&name), std::fs::Permissions::from_mode(0o644))
                .unwrap();
        }
        let mut a = RunBuilder::new(5);
        a.post(b"x", 1);
        a.post(b"y", 1);
        a.post(b"x", 2);
        runs.push(&a.data()).unwrap();
        // The first run and `CURRENT` took the place of what was left, and are their
        // owner's alone.
        assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 2);
        #[cfg(unix)]
        for entry in std::fs::read_dir(&dir).unwrap() {
            use std::os::unix::fs::PermissionsExt as _;
            let path = entry.unwrap().path();
            let mode = std::fs::metadata(&path).unwrap().permissions().mode() & 0o777;
            assert_eq!(mode, 0o600, "{}", path.display());
        }
        let mut b = RunBuilder::new(5);
        b.post(b"y", 2);
        b.remove(1);
        runs.push(&b.data()).unwrap();
        assert_eq!(runs.run_count(), 2);
        // The runs and `CURRENT` are their owner's alone (0600); nothing else is there.
        assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 3);
        #[cfg(unix)]
        for entry in std::fs::read_dir(&dir).unwrap() {
            use std::os::unix::fs::PermissionsExt as _;
            let path = entry.unwrap().path();
            let mode = std::fs::metadata(&path).unwrap().permissions().mode() & 0o777;
            assert_eq!(mode, 0o600, "{}", path.display());
        }
        assert!(matches!(
            runs.push(&RunBuilder::new(6).data()),
            Err(StoreError::Run(RunError::KindMismatch))
        ));

        // Opened again from disk.
        let mut again = RunDir::open(&dir, 5).unwrap();
        assert_eq!(again.run_count(), 2);
        let mut stack = again.stack().unwrap();
        assert_eq!(stack.ids(), [2]);
        assert!(stack.lookup(b"x").unwrap().is_empty());
        assert_eq!(stack.lookup(b"y").unwrap(), [2]);

        again.merge().unwrap();
        assert_eq!(again.run_count(), 1);
        let mut merged = again.stack().unwrap();
        assert_eq!(merged.ids(), [2]);
        assert_eq!(merged.lookup(b"y").unwrap(), [2]);
        assert!(!dir.join(run_file_name(0)).exists(), "old runs are deleted");
        assert!(!dir.join(run_file_name(1)).exists());
        let file = std::fs::read(dir.join(run_file_name(2))).unwrap();
        let mut only = RunBuilder::new(5);
        only.post(b"y", 2);
        assert_eq!(
            file,
            only.encode().unwrap(),
            "the merge is the canonical run"
        );
        // Merging a single clean run writes nothing.
        again.merge().unwrap();
        assert_eq!(again.run_count(), 1);
        assert!(dir.join(run_file_name(2)).exists());

        // The wrong kind, a damaged run and a damaged CURRENT are errors.
        assert!(RunDir::open(&dir, 6).unwrap().stack().is_err());
        std::fs::write(dir.join(run_file_name(2)), &file[..file.len() - 1]).unwrap();
        assert!(again.stack().is_err());
        std::fs::write(dir.join("CURRENT"), b"junk").unwrap();
        assert!(matches!(RunDir::open(&dir, 5), Err(StoreError::BadCurrent)));
        std::fs::remove_dir_all(&dir).unwrap();
        assert!(RunDir::open(&dir, 5).unwrap().stack().unwrap().is_empty());
    }
}
