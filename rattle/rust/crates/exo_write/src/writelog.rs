//! The write log on disk (contract 5.2): one JSON object per `note_append` call, one
//! file per session, under `.exograph/writes/<YYYY-MM>/<session>.jsonl`. The log is
//! truth and is only ever appended to (`O_APPEND`, then `fsync`). The lines themselves
//! are in [`crate::logline`]. From `src/vault/writelog.rs`.

use std::fs::File;
use std::io::{Read, Seek as _, SeekFrom, Write as _};
use std::path::PathBuf;

use exo_hash::is_lower_hex;
use exo_vault::NoteDate;

use crate::error::{Error, Result};
use crate::fsio::{append_private_file, internal_dir, is_link, read_dir_entered};
use crate::logline::{
    Entry, LogLine, Parsed, ReadEntry, ReadLine, entry_charge, in_write_order, order_of, parse_any,
    pieces, read_charge, render_log_line, render_read_line,
};
use crate::store::Root;
use crate::validate::MAX_NOTE_BYTES;

pub use crate::logline::MAX_ORDER;
pub use crate::store::OrderScan;

/// The longest line of the log that is read: twice the largest note the indexer reads,
/// so every line a write can log fits. A longer line is read past, a block at a time,
/// and counted in [`Log::damaged`]; it is never held in memory whole.
pub const MAX_LOG_LINE_BYTES: usize = 2 * MAX_NOTE_BYTES as usize;

/// The most pieces ([`pieces`]) a line of the log may have to be parsed.
pub const MAX_LOG_LINE_PIECES: u64 = 1 << 18;

/// What the entries of one read of a vault's log may be charged in all
/// ([`entry_charge`]). The entries past it are counted in [`Log::damaged`].
pub const MAX_LOG_ENTRY_CHARGE: u64 = 512 * 1024 * 1024;

/// What the read lines of every vault's log may be charged in all ([`read_charge`]) in
/// one vault pass ([`ReadBudget`]).
pub const MAX_LOG_READ_CHARGE: u64 = 128 * 1024 * 1024;

/// The longest line [`last_order`] reads; the rest of a longer one is skipped unread.
pub const MAX_ORDER_LINE: u64 = 16 << 20;

/// The whole log of a vault.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Log {
    /// In the order they were written, as far as the log says ([`in_write_order`]).
    pub entries: Vec<Entry>,
    /// Read lines, in file order.
    pub reads: Vec<ReadEntry>,
    /// Lines that are neither a version 1 entry nor a read line, lines longer than
    /// [`MAX_LOG_LINE_BYTES`] or with more than [`MAX_LOG_LINE_PIECES`] pieces, and
    /// lines past [`MAX_LOG_ENTRY_CHARGE`] or the [`ReadBudget`].
    pub damaged: u64,
    /// Log files and month directories that could not be read, and were left out.
    pub unreadable: u64,
    /// What the entries kept are charged: at most [`MAX_LOG_ENTRY_CHARGE`].
    pub entries_charged: u64,
    /// What the read lines kept are charged, taken from the [`ReadBudget`].
    pub reads_charged: u64,
}

/// What one vault pass may still charge the read lines it keeps, over every vault.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ReadBudget {
    pub left: u64,
}

impl Default for ReadBudget {
    fn default() -> ReadBudget {
        ReadBudget {
            left: MAX_LOG_READ_CHARGE,
        }
    }
}

/// The files of the log, in path order, and how many of its directories could not be
/// listed.
fn log_files(root: &Root<'_>) -> Result<(Vec<PathBuf>, u64)> {
    let mut files = Vec::new();
    let mut unreadable = 0u64;
    let dir = match internal_dir(root, &["writes"], false) {
        Ok(dir) => dir,
        // A link where the directory should be: nothing outside the vault is read.
        Err(Error::Refused(_)) => return Ok((files, unreadable)),
        // `.exograph` cannot be looked into: left out and counted.
        Err(Error::Io { .. }) => return Ok((files, 1)),
        Err(e) => return Err(e),
    };
    let months = match read_dir_entered(&dir) {
        Ok(entries) => entries,
        Err(e) => {
            if e.kind() == std::io::ErrorKind::NotFound {
                return Ok((files, unreadable));
            }
            return Ok((files, 1));
        }
    };
    for month in months {
        let month = match month {
            Ok(month) => month,
            Err(_) => {
                unreadable += 1;
                continue;
            }
        };
        let path = month.path();
        let is_dir = match month.file_type() {
            Ok(kind) => kind.is_dir(),
            Err(_) => false,
        };
        if !is_dir {
            continue;
        }
        let listing = match read_dir_entered(&path) {
            Ok(listing) => listing,
            Err(e) => {
                if e.kind() != std::io::ErrorKind::NotFound {
                    unreadable += 1;
                }
                continue;
            }
        };
        for file in listing {
            let file = match file {
                Ok(file) => file,
                Err(_) => {
                    unreadable += 1;
                    continue;
                }
            };
            let is_file = match file.file_type() {
                Ok(kind) => kind.is_file(),
                Err(_) => false,
            };
            let file_path = file.path();
            let is_jsonl = match file_path.extension() {
                Some(extension) => extension.to_str() == Some("jsonl"),
                None => false,
            };
            if is_file && is_jsonl {
                files.push(file_path);
            }
        }
    }
    files.sort();
    Ok((files, unreadable))
}

/// What [`LineReader::next_line`] found.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NextLine {
    /// The end of the file.
    End,
    /// A line, now in the buffer, without its line end.
    Line,
    /// A line longer than the limit: read past and dropped, the buffer empty.
    TooLong,
}

/// One line as [`LineReader::next_line`] read it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LineRead {
    pub what: NextLine,
    /// The bytes taken from the reader, the line end included.
    pub taken: u64,
    /// Whether the line had its line end.
    pub ended: bool,
}

const BLOCK: usize = 64 * 1024;

/// Reads lines from `reader` a block at a time, never holding more than the limit of
/// one line, and never reading past `left` bytes.
pub struct LineReader<R: Read> {
    reader: R,
    block: Vec<u8>,
    start: usize,
    end: usize,
    left: u64,
}

impl<R: Read> LineReader<R> {
    /// A reader of at most `left` bytes of `reader`.
    pub fn new(reader: R, left: u64) -> LineReader<R> {
        LineReader {
            reader,
            block: vec![0u8; BLOCK],
            start: 0,
            end: 0,
            left,
        }
    }

    /// Makes sure the block holds unread bytes; false at the end.
    fn fill(&mut self) -> std::io::Result<bool> {
        if self.start < self.end {
            return Ok(true);
        }
        self.start = 0;
        self.end = 0;
        if self.left == 0 {
            return Ok(false);
        }
        let want = match usize::try_from(self.left) {
            Ok(left) => left.min(self.block.len()),
            Err(_) => self.block.len(),
        };
        let space = match self.block.get_mut(..want) {
            Some(space) => space,
            None => return Ok(false),
        };
        loop {
            match self.reader.read(space) {
                Ok(n) => {
                    let n = n.min(want);
                    self.end = n;
                    self.left = self.left.saturating_sub(n as u64);
                    return Ok(n > 0);
                }
                Err(e) => {
                    if e.kind() != std::io::ErrorKind::Interrupted {
                        return Err(e);
                    }
                }
            }
        }
    }

    /// Reads the next line into `buf`, holding at most `limit` bytes of it. A longer
    /// line is read to its end and dropped.
    pub fn next_line(&mut self, buf: &mut Vec<u8>, limit: usize) -> std::io::Result<LineRead> {
        buf.clear();
        let mut read_any = false;
        let mut too_long = false;
        let mut ended = false;
        let mut taken = 0u64;
        while self.fill()? {
            read_any = true;
            let unread = match self.block.get(self.start..self.end) {
                Some(unread) => unread,
                None => break,
            };
            let mut newline: Option<usize> = None;
            for (i, b) in unread.iter().enumerate() {
                if *b == b'\n' {
                    newline = Some(i);
                    break;
                }
            }
            let part_len = match newline {
                Some(i) => i,
                None => unread.len(),
            };
            if !too_long {
                if buf.len() + part_len > limit {
                    too_long = true;
                    buf.clear();
                } else if let Some(part) = unread.get(..part_len) {
                    buf.extend_from_slice(part);
                }
            }
            let used = match newline {
                Some(i) => i + 1,
                None => unread.len(),
            };
            self.start += used;
            taken += used as u64;
            if newline.is_some() {
                ended = true;
                break;
            }
        }
        let what = if !read_any {
            NextLine::End
        } else if too_long {
            NextLine::TooLong
        } else {
            NextLine::Line
        };
        Ok(LineRead { what, taken, ended })
    }
}

/// Reads every entry of the log of the vault `root` is narrowed to. A line that is not
/// a version 1 entry, is longer than [`MAX_LOG_LINE_BYTES`] or has more than
/// [`MAX_LOG_LINE_PIECES`] pieces is counted and skipped, and so is every entry past
/// [`MAX_LOG_ENTRY_CHARGE`] and every read line past what `reads` has left, which this
/// read takes from. A file or directory that cannot be read is counted and left out. A
/// missing directory is an empty log.
pub fn read_log(root: &Root<'_>, reads: &mut ReadBudget) -> Result<Log> {
    read_log_within(root, MAX_LOG_ENTRY_CHARGE, reads)
}

/// [`read_log`], with the entries kept charged at most `entry_budget`.
pub fn read_log_within(root: &Root<'_>, entry_budget: u64, reads: &mut ReadBudget) -> Result<Log> {
    let mut log = Log::default();
    let (files, unreadable) = log_files(root)?;
    log.unreadable = unreadable;
    let mut entries: Vec<Entry> = Vec::new();
    for path in files {
        let file = match File::open(&path) {
            Ok(file) => file,
            Err(e) => {
                if e.kind() != std::io::ErrorKind::NotFound {
                    log.unreadable += 1;
                }
                continue;
            }
        };
        let mut reader = LineReader::new(file, u64::MAX);
        let mut buf = Vec::new();
        loop {
            let line = match reader.next_line(&mut buf, MAX_LOG_LINE_BYTES) {
                Ok(line) => line,
                Err(_) => {
                    // What was read of the file stands; the rest is left out.
                    log.unreadable += 1;
                    break;
                }
            };
            match line.what {
                NextLine::End => break,
                NextLine::TooLong => {
                    log.damaged += 1;
                    continue;
                }
                NextLine::Line => {}
            }
            let text = match std::str::from_utf8(&buf) {
                Ok(text) => text,
                Err(_) => {
                    log.damaged += 1;
                    continue;
                }
            };
            let text = text.trim();
            if text.is_empty() {
                continue;
            }
            if pieces(text) > MAX_LOG_LINE_PIECES {
                log.damaged += 1;
                continue;
            }
            match parse_any(text) {
                Some(Parsed::Entry(entry)) => {
                    let charge = entry_charge(&entry);
                    if log.entries_charged.saturating_add(charge) > entry_budget {
                        log.damaged += 1;
                        continue;
                    }
                    log.entries_charged += charge;
                    entries.push(*entry);
                }
                Some(Parsed::Read(read)) => {
                    let charge = read_charge(&read);
                    if charge > reads.left {
                        log.damaged += 1;
                        continue;
                    }
                    reads.left -= charge;
                    log.reads_charged += charge;
                    log.reads.push(read);
                }
                None => log.damaged += 1,
            }
        }
    }
    log.entries = in_write_order(entries);
    Ok(log)
}

/// The highest `order` of an entry in the log of the vault `root` is narrowed to, 0
/// when no entry carries one (contract 5.2). Only lines [`read_log`] takes as entries
/// count, so a damaged line, whatever number it holds, cannot move the order on or use
/// it up. The log is append-only, so only what was added since this root's state last
/// looked is read ([`crate::store::RootState`]). Called under the write lock, so no
/// line is added while it reads. A last line with no line end counts if it reads as an
/// entry, and is read again once more is added.
pub fn last_order(root: &Root<'_>) -> Result<u64> {
    let (files, unreadable) = log_files(root)?;
    // The vault pass leaves such a folder out; a write cannot, or its order could
    // repeat one in the folder it did not read.
    if unreadable > 0 {
        return Err(Error::internal(format!(
            "{unreadable} folder(s) of the write log of this vault cannot be listed, so the \
             next write's order is not known"
        )));
    }
    let mut scans = match root.state().scans.lock() {
        Ok(guard) => guard,
        Err(poisoned) => poisoned.into_inner(),
    };
    let key = root.writes_dir();
    if !scans.contains_key(&key) {
        scans.insert(key.clone(), OrderScan::default());
    }
    let scan = match scans.get_mut(&key) {
        Some(scan) => scan,
        None => return Err(Error::internal("the write order was not kept".to_string())),
    };
    for path in files {
        let mut file = match File::open(&path) {
            Ok(file) => file,
            Err(e) => {
                if e.kind() == std::io::ErrorKind::NotFound {
                    continue;
                }
                return Err(Error::io(format!("read {}", path.display()), e));
            }
        };
        let len = match file.metadata() {
            Ok(meta) => meta.len(),
            Err(e) => return Err(Error::io(format!("read {}", path.display()), e)),
        };
        // A file shorter than what was read of it was replaced: read it all again.
        let from = match scan.read.get(&path) {
            Some(at) => {
                if *at <= len {
                    *at
                } else {
                    0
                }
            }
            None => 0,
        };
        if from == len {
            continue;
        }
        if let Err(e) = file.seek(SeekFrom::Start(from)) {
            return Err(Error::io(format!("read {}", path.display()), e));
        }
        let mut reader = LineReader::new(file, len - from);
        let mut at = from;
        let mut line = Vec::new();
        // A line of the limit or more, before its line end, is too long to be one the
        // server wrote: it is skipped unread.
        let limit = (MAX_ORDER_LINE - 1) as usize;
        loop {
            let read = match reader.next_line(&mut line, limit) {
                Ok(read) => read,
                Err(e) => return Err(Error::io(format!("read {}", path.display()), e)),
            };
            if read.what == NextLine::End {
                break;
            }
            // A last line with no line end yet is read as an entry by the readers of
            // the log, so its order counts now, or the next write could repeat it. It
            // is read again from its start once more is added to the file.
            if read.what == NextLine::Line {
                let order = order_of(&line);
                if order > scan.last {
                    scan.last = order;
                }
            }
            if !read.ended {
                break;
            }
            at += read.taken;
        }
        scan.read.insert(path, at);
    }
    Ok(scan.last)
}

/// The log file of a session: `<writes>/<YYYY-MM>/<session>.jsonl`, with the month the
/// session started in, in UTC.
pub fn session_file(root: &Root<'_>, session: &str, session_started: i64) -> Result<PathBuf> {
    if session.len() != 12 || !is_lower_hex(session) {
        return Err(Error::internal(format!(
            "the session id {session:?} is not 12 lowercase hex digits"
        )));
    }
    let started = NoteDate::from_unix(session_started);
    let month = format!("{:04}-{:02}", started.year, started.month.unwrap_or(1));
    Ok(root
        .writes_dir()
        .join(month)
        .join(format!("{session}.jsonl")))
}

/// Appends one entry to the session's file and flushes it to disk.
pub fn append_line(root: &Root<'_>, session_started: i64, line: &LogLine<'_>) -> Result<()> {
    append_text(root, line.session, session_started, &render_log_line(line))
}

/// Appends a read line to the session's file of the vault `root` is narrowed to, and
/// flushes it to disk.
pub fn append_read_line(
    root: &Root<'_>,
    session: &str,
    session_started: i64,
    line: &ReadLine<'_>,
) -> Result<()> {
    append_text(root, session, session_started, &render_read_line(line))
}

fn append_text(root: &Root<'_>, session: &str, session_started: i64, json: &str) -> Result<()> {
    let named = session_file(root, session, session_started)?;
    let month = match named.parent() {
        Some(parent) => match parent.file_name() {
            Some(name) => name.to_str(),
            None => None,
        },
        None => None,
    };
    let (month, file_name) = match (month, named.file_name()) {
        (Some(month), Some(file_name)) => (month, file_name),
        _ => {
            return Err(Error::internal(
                "the log file of a session has no name".to_string(),
            ));
        }
    };
    // No part of the way to the file may be a link: the log stays inside the vault,
    // where the indexer reads it.
    let dir = internal_dir(root, &["writes", month], true)?;
    let path = dir.join(file_name);
    if is_link(&path) {
        return Err(Error::refused(format!(
            "vault/.exograph/writes/{month}/{} is a symbolic link; the write log is only written inside the vault",
            file_name.to_string_lossy()
        )));
    }
    // Readable by its owner only, as the notes are (contract 1).
    let mut file = match append_private_file(&path) {
        Ok(file) => file,
        Err(e) => return Err(Error::io(format!("append to {}", path.display()), e)),
    };
    // An append cut short (a full disk) leaves the start of a line with no line end.
    // That fragment is ended here, so this entry is a line of its own; readers count
    // the fragment as a damaged line and skip it. Nothing already written is changed.
    let mut text = String::with_capacity(json.len() + 2);
    let torn = match ends_in_a_torn_line(&mut file) {
        Ok(torn) => torn,
        Err(e) => return Err(Error::io(format!("append to {}", path.display()), e)),
    };
    if torn {
        text.push('\n');
    }
    text.push_str(json);
    text.push('\n');
    if let Err(e) = file.write_all(text.as_bytes()) {
        return Err(Error::io(format!("append to {}", path.display()), e));
    }
    if let Err(e) = file.sync_all() {
        return Err(Error::io(format!("append to {}", path.display()), e));
    }
    Ok(())
}

/// Whether the file is not empty and its last byte is not a line end.
fn ends_in_a_torn_line(file: &mut File) -> std::io::Result<bool> {
    if file.metadata()?.len() == 0 {
        return Ok(false);
    }
    file.seek(SeekFrom::End(-1))?;
    let mut last = [0u8; 1];
    file.read_exact(&mut last)?;
    Ok(last != *b"\n")
}
