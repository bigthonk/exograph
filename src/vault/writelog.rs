//! The write log (contract 5.2): one JSON object per `note_append` call, one file per
//! session, under `.exograph/writes/<YYYY-MM>/<session>.jsonl`. The log is truth and is
//! only ever appended to.
//!
//! A write's entry names a note of another vault only when every reader of the vault
//! written also reads that one (contract 7.5). The notes left out are each named, with
//! their place in the read-set, by a read line (`"write": <id>`) in the log of the
//! vault they belong to, which is open to exactly those who may know them. The index
//! joins the two, so each caller sees the part of the read-set it may read.

use std::io::{BufRead, Write};
use std::path::PathBuf;

use serde::{Deserialize, Serialize};

use crate::access::{Chain, Identity, VaultId, reach};
use crate::error::{Error, Result};
use crate::mcp::types::{NoteRead, ReadSet};
use crate::store::{Config, Root};
use crate::util::{NoteDate, append_private_file, is_lower_hex, parse_checksum, parse_rfc3339};

/// One line of the log, with the fields in the order contract 5.2 shows them.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub(crate) struct LogLine<'a> {
    pub v: u32,
    pub id: &'a str,
    /// The write's place in its vault's write order (contract 5.2): taken under the
    /// write lock, so it orders the writes of a vault as they were made.
    pub order: u64,
    pub time: &'a str,
    pub session: &'a str,
    pub author: &'a str,
    /// The id of the credential the caller presented (contract 7.5); absent over stdio.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub credential: Option<&'a str>,
    /// The vault written (contract 7.5).
    pub vault: &'a str,
    pub note: &'a str,
    pub before: Option<&'a str>,
    pub after: &'a str,
    pub lines: &'a [String],
    /// The read-set: what the server served to the session before the write. Logged
    /// as `read_set` before contract version 2 was frozen, and still read under that name.
    pub served: LoggedReadSet<'a>,
}

/// A read-set as the log of one vault records it (contract 5.2 and 7.5): notes of a
/// vault that some reader of the logged vault cannot read are left out and counted in
/// `redacted`, because the log, and in hosted mode the vault's git, is open to every
/// reader of that vault.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub(crate) struct LoggedReadSet<'a> {
    pub code: &'a [String],
    pub commits: &'a [String],
    pub notes: Vec<&'a NoteRead>,
    #[serde(skip_serializing_if = "is_zero")]
    pub redacted: u64,
    pub tools: &'a std::collections::BTreeMap<String, u64>,
}

fn is_zero(n: &u64) -> bool {
    *n == 0
}

impl<'a> LoggedReadSet<'a> {
    /// Every entry of `set`.
    pub fn all(set: &'a ReadSet) -> LoggedReadSet<'a> {
        LoggedReadSet {
            code: &set.code,
            commits: &set.commits,
            notes: set.notes.iter().collect(),
            redacted: 0,
            tools: &set.tools,
        }
    }

    /// `set` as the log of `vault` may hold it: a note of another vault only when
    /// everyone who reads `vault` also reads that one ([`may_name_in_log`]).
    pub fn for_vault(config: &Config, vault: &str, set: &'a ReadSet) -> LoggedReadSet<'a> {
        let mut logged = LoggedReadSet::all(set);
        let before = logged.notes.len();
        logged
            .notes
            .retain(|n| may_name_in_log(config, vault, &n.vault));
        logged.redacted = (before - logged.notes.len()) as u64;
        logged
    }
}

/// The notes of `set` that the log of `vault` leaves out ([`LoggedReadSet::for_vault`]),
/// by the vault they belong to, each with its place in `set.notes`. A note whose vault
/// is no vault id is in none.
pub(crate) fn left_out<'a>(
    config: &Config,
    vault: &str,
    set: &'a ReadSet,
) -> std::collections::BTreeMap<VaultId, Vec<ReadNote<'a>>> {
    let mut out: std::collections::BTreeMap<VaultId, Vec<ReadNote<'a>>> = Default::default();
    for (at, note) in set.notes.iter().enumerate() {
        if may_name_in_log(config, vault, &note.vault) {
            continue;
        }
        if let Ok(of) = VaultId::parse(&note.vault) {
            out.entry(of).or_default().push(ReadNote {
                path: &note.path,
                checksum: &note.checksum,
                at: at as u64,
            });
        }
    }
    out
}

/// A read line (contract 5.2): the notes of this vault that the entry `write` of vault
/// `vault` was served and its own log leaves out, with the fields in contract order.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub(crate) struct ReadLine<'a> {
    pub v: u32,
    /// The id of the write, `<session>.<n>`.
    pub write: &'a str,
    pub time: &'a str,
    /// The vault written: the one whose log holds the write's entry.
    pub vault: &'a str,
    pub notes: Vec<ReadNote<'a>>,
}

/// A note of a read line: its path and checksum in the vault whose log holds the line,
/// and `at`, its place among the notes of the write's whole read-set.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub(crate) struct ReadNote<'a> {
    pub path: &'a str,
    pub checksum: &'a str,
    pub at: u64,
}

/// True when a note of vault `of` may be named in the write log of vault `into`: it is
/// the same vault, or everyone who reads `into` also reads `of`. The readers of a
/// vault are the identities of the config whose own reach holds it (contract 7.3); a
/// longer chain only narrows reach, so these are all the readers there are.
pub(crate) fn may_name_in_log(config: &Config, into: &str, of: &str) -> bool {
    if of.is_empty() || of == into {
        return true;
    }
    let (Ok(into), Ok(of)) = (VaultId::parse(into), VaultId::parse(of)) else {
        return false;
    };
    let people = config.people.keys().map(|name| Identity::person(name));
    let agents = config.agents.keys().map(|name| Identity::agent(name));
    for identity in people.chain(agents) {
        let Ok(chain) = identity.and_then(Chain::of) else {
            // A name the config holds but no chain can carry reads nothing.
            continue;
        };
        let Ok(reach) = reach(config, &chain) else {
            // Suspended: reads nothing.
            continue;
        };
        if reach.can_read(&into) && !reach.can_read(&of) {
            return false;
        }
    }
    true
}

/// A log line as read back. Every field may be missing in a damaged line, which is then
/// skipped by [`read_log`].
#[derive(Clone, Debug, Default, Deserialize)]
struct RawLine {
    #[serde(default)]
    v: u32,
    #[serde(default)]
    id: String,
    /// Absent in lines written before the write order was recorded.
    #[serde(default)]
    order: Option<u64>,
    #[serde(default)]
    time: String,
    #[serde(default)]
    session: String,
    #[serde(default)]
    author: String,
    #[serde(default)]
    note: String,
    #[serde(default)]
    before: Option<String>,
    #[serde(default)]
    after: Option<String>,
    #[serde(default)]
    lines: Vec<String>,
    #[serde(default, alias = "read_set")]
    served: RawReadSet,
    /// A read line: the id of the write it belongs to.
    #[serde(default)]
    write: Option<String>,
    #[serde(default)]
    vault: String,
    #[serde(default)]
    notes: Vec<RawReadNote>,
}

#[derive(Clone, Debug, Default, Deserialize)]
struct RawReadNote {
    #[serde(default)]
    path: String,
    #[serde(default)]
    checksum: String,
    #[serde(default)]
    at: Option<u64>,
}

#[derive(Clone, Debug, Default, Deserialize)]
struct RawReadSet {
    #[serde(default)]
    code: Vec<String>,
    #[serde(default)]
    commits: Vec<String>,
    #[serde(default)]
    notes: Vec<NoteRead>,
    #[serde(default)]
    tools: std::collections::BTreeMap<String, u64>,
}

/// One `note_append` call, from the log.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Entry {
    /// `<session>.<n>`.
    pub id: String,
    pub session: String,
    pub n: u64,
    /// The place in the vault's write order; `None` in a line written before it was
    /// recorded.
    pub order: Option<u64>,
    /// Unix seconds.
    pub time: i64,
    /// Author id.
    pub author: String,
    /// Vault path of the note written.
    pub note: String,
    /// The note's checksum the write found, `None` when it created the note.
    pub before: Option<String>,
    /// The note's checksum the write would leave; `None` when the line has none.
    pub after: Option<String>,
    /// The lines exactly as written.
    pub lines: Vec<String>,
    /// The read-set (`served` in the log).
    pub served: ReadSet,
}

/// A read line, from the log: notes of this vault served to a write of another.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct ReadEntry {
    /// The id of the write, `<session>.<n>`.
    pub write: String,
    /// The vault written.
    pub vault: String,
    /// `(at, path, checksum)`: the place of each note in the write's read-set.
    pub notes: Vec<(u64, String, String)>,
}

/// The whole log.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct Log {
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
    /// What the entries kept are charged ([`entry_charge`]): at most
    /// [`MAX_LOG_ENTRY_CHARGE`].
    pub entries_charged: u64,
    /// What the read lines kept are charged ([`read_charge`]), taken from the
    /// [`ReadBudget`].
    pub reads_charged: u64,
}

/// The longest line of the log that is read: twice the largest note the indexer reads,
/// so every line a write can log fits. A longer line is read past, a block at a time,
/// and counted in [`Log::damaged`]; it is never held in memory whole.
pub(crate) const MAX_LOG_LINE_BYTES: usize = 2 * super::index::MAX_NOTE_BYTES as usize;

/// The most pieces ([`pieces`]) a line of the log may have to be parsed. A piece is a
/// quote, a comma or an opening bracket or brace, so every string and every element of
/// an array or a map takes at least one: this bounds what parsing one line allocates,
/// whose bytes are few but whose strings and elements are many ([`MAX_LINE_PARSE`]).
/// A line with more is counted in [`Log::damaged`] and not parsed. A write logs at
/// most 50 lines; a read-set of tens of thousands of entries fits.
pub(crate) const MAX_LOG_LINE_PIECES: u64 = 1 << 18;

/// What the entries of one read of a vault's log may be charged in all
/// ([`entry_charge`], an estimate of the heap they take, with what the vault pass
/// builds from them). The entries past it are counted in [`Log::damaged`] and not
/// credited. A vault pass holds the entries of one vault at a time.
pub(crate) const MAX_LOG_ENTRY_CHARGE: u64 = 512 * 1024 * 1024;

/// What the read lines of every vault's log may be charged in all ([`read_charge`]) in
/// one vault pass: they are kept until every vault is read ([`ReadBudget`]).
pub(crate) const MAX_LOG_READ_CHARGE: u64 = 128 * 1024 * 1024;

/// The most heap parsing one line of the log can take before it is charged or dropped:
/// its bytes twice (the strings parsed from it, and the parser's scratch space for a
/// string with escapes); for each of at most [`MAX_LOG_LINE_PIECES`] elements the slot
/// of the largest element, doubled as a vector grows, and a heap block of its own; and
/// the line's own structures.
pub(crate) const MAX_LINE_PARSE: u64 = 2 * MAX_LOG_LINE_BYTES as u64
    + MAX_LOG_LINE_PIECES * (2 * LARGEST_ELEMENT + HEAP_BLOCK)
    + (std::mem::size_of::<RawLine>() + std::mem::size_of::<Entry>()) as u64;

/// The largest element of a vector a line is parsed into: a read-set note, or a note
/// of a read line. A string is smaller, and a map entry ([`map_heap`]) is charged less
/// than two such slots.
const LARGEST_ELEMENT: u64 = {
    let note = std::mem::size_of::<NoteRead>();
    let read_note = std::mem::size_of::<RawReadNote>();
    (if note > read_note { note } else { read_note }) as u64
};

/// The most memory one vault pass spends on the write log: one vault's entries, every
/// vault's read lines, and the line being read with what parsing it takes.
/// `docs/ASSUMPTIONS.md` states this number.
pub(crate) const MAX_LOG_MEMORY: u64 =
    MAX_LOG_ENTRY_CHARGE + MAX_LOG_READ_CHARGE + MAX_LOG_LINE_BYTES as u64 + MAX_LINE_PARSE;

// The write log never takes a vault pass past 1 GiB.
const _: () = assert!(MAX_LOG_MEMORY < 1024 * 1024 * 1024);

/// What one vault pass may still charge the read lines it keeps, over every vault.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct ReadBudget {
    pub left: u64,
}

impl Default for ReadBudget {
    fn default() -> ReadBudget {
        ReadBudget {
            left: MAX_LOG_READ_CHARGE,
        }
    }
}

/// The pieces of a line: its quotes, commas and opening brackets and braces. Every
/// string parsed from it takes two quotes, and every element of an array or a map is
/// the first after its opening bracket or brace or follows a comma, so neither can
/// outnumber the pieces.
fn pieces(text: &str) -> u64 {
    text.bytes()
        .filter(|b| matches!(b, b'"' | b',' | b'[' | b'{'))
        .count() as u64
}

/// What the allocator may take for one heap block beyond the bytes asked for: its
/// rounding and its own book-keeping.
const HEAP_BLOCK: u64 = 16;

fn string_heap(s: &String) -> u64 {
    if s.capacity() == 0 {
        0
    } else {
        s.capacity() as u64 + HEAP_BLOCK
    }
}

fn strings_heap<'s>(strings: impl Iterator<Item = &'s String>) -> u64 {
    strings.map(string_heap).sum()
}

fn vec_heap<T>(v: &Vec<T>) -> u64 {
    if v.capacity() == 0 {
        0
    } else {
        (v.capacity() * std::mem::size_of::<T>()) as u64 + HEAP_BLOCK
    }
}

/// A map of `n` entries: a B-tree whose nodes hold up to 11 and, but for the root, at
/// least 5, so at most one node for the root and one for each 5 entries, each node
/// under 512 bytes for these keys and values with its share of the inner nodes.
fn map_heap(n: usize) -> u64 {
    if n == 0 { 0 } else { 512 * (1 + n as u64 / 5) }
}

/// What a kept entry is charged: the heap it takes, by the capacities of its strings
/// and vectors, and for the vectors the vault pass keeps it in its slot three times
/// over (the vector grows by doubling, and sorting it takes scratch space), and for
/// each of its lines 64 bytes and for itself 128 bytes for the maps the pass builds
/// from it (`index_one`).
pub(crate) fn entry_charge(e: &Entry) -> u64 {
    let s = &e.served;
    3 * std::mem::size_of::<Entry>() as u64
        + 128
        + strings_heap([&e.id, &e.session, &e.author, &e.note].into_iter())
        + strings_heap(e.before.iter().chain(e.after.iter()))
        + vec_heap(&e.lines)
        + strings_heap(e.lines.iter())
        + 64 * e.lines.len() as u64
        + vec_heap(&s.code)
        + strings_heap(s.code.iter())
        + vec_heap(&s.commits)
        + strings_heap(s.commits.iter())
        + vec_heap(&s.notes)
        + strings_heap(
            s.notes
                .iter()
                .flat_map(|n| [&n.vault, &n.path, &n.checksum]),
        )
        + map_heap(s.tools.len())
        + strings_heap(s.tools.keys())
}

/// What a kept read line is charged: the heap it takes, and its slot twice over in
/// the log and twice over in the list the vault pass keeps until every vault is read
/// (`index_one`), with the place of its vault.
pub(crate) fn read_charge(r: &ReadEntry) -> u64 {
    2 * std::mem::size_of::<ReadEntry>() as u64
        + 2 * std::mem::size_of::<(usize, ReadEntry)>() as u64
        + strings_heap([&r.write, &r.vault].into_iter())
        + vec_heap(&r.notes)
        + strings_heap(
            r.notes
                .iter()
                .flat_map(|(_, path, checksum)| [path, checksum]),
        )
}

/// What one line of the log is.
enum Parsed {
    Entry(Box<Entry>),
    Read(ReadEntry),
}

fn parse_any(text: &str) -> Option<Parsed> {
    let raw: RawLine = serde_json::from_str(text).ok()?;
    match raw.write.clone() {
        Some(write) => parse_read(raw, write).map(Parsed::Read),
        None => entry_of(raw).map(|e| Parsed::Entry(Box::new(e))),
    }
}

/// A read line names a write by a well-formed id, a vault by its id, and each note by
/// a path, a checksum and its place.
fn parse_read(raw: RawLine, write: String) -> Option<ReadEntry> {
    let (session, n) = write.split_once('.')?;
    let n: u64 = n.parse().ok()?;
    if raw.v != 1 || session.len() != 12 || !is_lower_hex(session) || n == 0 {
        return None;
    }
    if write != format!("{session}.{n}") || VaultId::parse(&raw.vault).is_err() {
        return None;
    }
    let mut notes = Vec::with_capacity(raw.notes.len());
    for note in raw.notes {
        if note.path.is_empty() || parse_checksum(&note.checksum).is_none() {
            return None;
        }
        notes.push((note.at?, note.path, note.checksum));
    }
    if notes.is_empty() {
        return None;
    }
    Some(ReadEntry {
        write,
        vault: raw.vault,
        notes,
    })
}

#[cfg(test)]
fn parse_line(text: &str) -> Option<Entry> {
    entry_of(serde_json::from_str(text).ok()?)
}

fn entry_of(raw: RawLine) -> Option<Entry> {
    if raw.v != 1 || raw.session.len() != 12 || !is_lower_hex(&raw.session) {
        return None;
    }
    let n: u64 = raw
        .id
        .strip_prefix(raw.session.as_str())?
        .strip_prefix('.')?
        .parse()
        .ok()?;
    if n == 0 || raw.id != format!("{}.{n}", raw.session) {
        return None;
    }
    if raw.author.len() != 8 || !is_lower_hex(&raw.author) || raw.note.is_empty() {
        return None;
    }
    if raw.order == Some(0) || raw.order > Some(MAX_ORDER) {
        return None;
    }
    Some(Entry {
        id: raw.id,
        session: raw.session,
        n,
        order: raw.order,
        time: parse_rfc3339(&raw.time)?,
        author: raw.author,
        note: raw.note,
        before: raw.before,
        after: raw.after,
        lines: raw.lines,
        served: ReadSet {
            code: raw.served.code,
            commits: raw.served.commits,
            notes: raw.served.notes,
            tools: raw.served.tools,
        },
    })
}

/// The files of the log, in path order, and how many of its directories could not be
/// listed.
fn log_files(root: &Root) -> Result<(Vec<PathBuf>, u64)> {
    let mut files = Vec::new();
    let mut unreadable = 0;
    let dir = match super::authors::internal_dir(root, &["writes"], false) {
        Ok(dir) => dir,
        // A link where the directory should be: nothing outside the vault is read.
        Err(Error::Refused(_)) => return Ok((files, unreadable)),
        // `.exograph` cannot be looked into: left out and counted, like a directory
        // below it that cannot be listed.
        Err(Error::Io { .. }) => return Ok((files, 1)),
        Err(e) => return Err(e),
    };
    let months = match crate::util::read_dir_entered(&dir) {
        Ok(entries) => entries,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok((files, unreadable)),
        // Left out and counted: one directory the server cannot list does not stop the
        // index of every vault.
        Err(_) => return Ok((files, 1)),
    };
    for month in months {
        let Ok(month) = month else {
            unreadable += 1;
            continue;
        };
        let path = month.path();
        let is_dir = month.file_type().is_ok_and(|t| t.is_dir());
        if !is_dir {
            continue;
        }
        let listing = match crate::util::read_dir_entered(&path) {
            Ok(listing) => listing,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(_) => {
                unreadable += 1;
                continue;
            }
        };
        for file in listing {
            let Ok(file) = file else {
                unreadable += 1;
                continue;
            };
            let is_log = file.file_type().is_ok_and(|t| t.is_file())
                && file.path().extension().is_some_and(|e| e == "jsonl");
            if is_log {
                files.push(file.path());
            }
        }
    }
    files.sort();
    Ok((files, unreadable))
}

/// What [`next_line`] found.
#[derive(Debug, PartialEq, Eq)]
enum NextLine {
    /// The end of the file.
    End,
    /// A line, now in the buffer, without its line end.
    Line,
    /// A line longer than the limit: read past and dropped, the buffer empty.
    TooLong,
}

/// Reads the next line of `reader` into `buf`, holding at most `limit` bytes of it. A
/// longer line is read to its end a block at a time and dropped, so no line is ever
/// held in memory whole.
fn next_line(
    reader: &mut impl BufRead,
    buf: &mut Vec<u8>,
    limit: usize,
) -> std::io::Result<NextLine> {
    buf.clear();
    let mut read_any = false;
    let mut too_long = false;
    loop {
        let block = match reader.fill_buf() {
            Ok(block) => block,
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(e) => return Err(e),
        };
        if block.is_empty() {
            break;
        }
        read_any = true;
        let end = block.iter().position(|b| *b == b'\n');
        let part = &block[..end.unwrap_or(block.len())];
        if !too_long {
            if buf.len() + part.len() > limit {
                too_long = true;
                buf.clear();
            } else {
                buf.extend_from_slice(part);
            }
        }
        let used = end.map_or(block.len(), |i| i + 1);
        reader.consume(used);
        if end.is_some() {
            break;
        }
    }
    Ok(match (read_any, too_long) {
        (false, _) => NextLine::End,
        (true, true) => NextLine::TooLong,
        (true, false) => NextLine::Line,
    })
}

/// Reads every entry of the log. A line that is not a version 1 entry, is longer than
/// [`MAX_LOG_LINE_BYTES`] or has more than [`MAX_LOG_LINE_PIECES`] pieces is counted
/// and skipped, and so is every entry past [`MAX_LOG_ENTRY_CHARGE`] and every read line
/// past what `reads` has left, which this read takes from. A file or directory that
/// cannot be read is counted and left out. A missing directory is an empty log.
pub(crate) fn read_log(root: &Root, reads: &mut ReadBudget) -> Result<Log> {
    read_log_within(root, MAX_LOG_ENTRY_CHARGE, reads)
}

/// [`read_log`], with the entries kept charged at most `entry_budget`.
fn read_log_within(root: &Root, entry_budget: u64, reads: &mut ReadBudget) -> Result<Log> {
    let mut log = Log::default();
    let (files, unreadable) = log_files(root)?;
    log.unreadable = unreadable;
    for path in files {
        let file = match std::fs::File::open(&path) {
            Ok(file) => file,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(_) => {
                log.unreadable += 1;
                continue;
            }
        };
        let mut reader = std::io::BufReader::new(file);
        let mut buf = Vec::new();
        loop {
            let line = match next_line(&mut reader, &mut buf, MAX_LOG_LINE_BYTES) {
                Ok(line) => line,
                Err(_) => {
                    // What was read of the file stands; the rest is left out.
                    log.unreadable += 1;
                    break;
                }
            };
            match line {
                NextLine::End => break,
                NextLine::TooLong => {
                    log.damaged += 1;
                    continue;
                }
                NextLine::Line => {}
            }
            let Ok(text) = std::str::from_utf8(&buf) else {
                log.damaged += 1;
                continue;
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
                    if log.entries_charged + charge > entry_budget {
                        log.damaged += 1;
                        continue;
                    }
                    log.entries_charged += charge;
                    log.entries.push(*entry);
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
    log.entries = in_write_order(std::mem::take(&mut log.entries));
    Ok(log)
}

/// `entries` in the order they were written, as far as the log can say (contract 5.2).
/// Entries that carry `order` were numbered under the write lock, so they are taken in
/// that order, wherever the clock put them. Entries written before the order
/// was recorded are taken by time, then by session and number, so two of one second
/// from two sessions are ordered by session id, which is random. The two runs are
/// merged by time; within one second the entries without `order` come first.
fn in_write_order(entries: Vec<Entry>) -> Vec<Entry> {
    let (mut counted, mut rest): (Vec<Entry>, Vec<Entry>) =
        entries.into_iter().partition(|e| e.order.is_some());
    counted.sort_by(|a, b| {
        (a.order, &a.session, a.n, &a.note).cmp(&(b.order, &b.session, b.n, &b.note))
    });
    rest.sort_by(|a, b| {
        (a.time, &a.session, a.n, &a.note).cmp(&(b.time, &b.session, b.n, &b.note))
    });
    let mut out = Vec::with_capacity(counted.len() + rest.len());
    let mut counted = counted.into_iter().peekable();
    let mut rest = rest.into_iter().peekable();
    loop {
        let take_rest = match (rest.peek(), counted.peek()) {
            (Some(r), Some(c)) => r.time <= c.time,
            (Some(_), None) => true,
            (None, Some(_)) => false,
            (None, None) => break,
        };
        out.extend(if take_rest {
            rest.next()
        } else {
            counted.next()
        });
    }
    out
}

/// The longest line [`last_order`] reads; the rest of a longer one is skipped unread.
const MAX_ORDER_LINE: u64 = 16 << 20;

/// The largest `order` a log line can carry, 2^53: the largest integer every JSON
/// reader holds exactly. A line with a larger one is damaged, so it neither counts as
/// an entry nor moves the write order on. A vault writing a million times a second
/// would take 285 years to reach it.
pub(crate) const MAX_ORDER: u64 = 1 << 53;

/// What this process has read of each vault's log for [`last_order`]: by the log's
/// directory, how far each file was read and the highest order seen in it so far.
static ORDER_SCANS: std::sync::Mutex<std::collections::BTreeMap<PathBuf, OrderScan>> =
    std::sync::Mutex::new(std::collections::BTreeMap::new());

#[derive(Debug, Default)]
struct OrderScan {
    /// For each file, the bytes read: up to the end of its last ended line.
    read: std::collections::BTreeMap<PathBuf, u64>,
    /// The highest order seen.
    last: u64,
}

/// The highest `order` of an entry in the log of the vault `root` is narrowed to, 0
/// when no entry carries one (contract 5.2). Only lines [`read_log`] takes as entries
/// count, so a damaged line, whatever number it holds, cannot move the order on or
/// use it up. The log is append-only, so only what was added since
/// this process last looked is read: a write reads its own vault's new lines and no
/// more. Called under the write lock, so no line is added while it reads. A last line
/// with no line end counts if the log's readers take it as an entry (a whole entry
/// whose line end was cut off or never written), and is read again once more is added.
pub(crate) fn last_order(root: &Root) -> Result<u64> {
    use std::io::{Read, Seek, SeekFrom};
    let (files, unreadable) = log_files(root)?;
    // The vault pass leaves such a folder out; a write cannot, or its order could
    // repeat one in the folder it did not read.
    if unreadable > 0 {
        return Err(Error::internal(format!(
            "{unreadable} folder(s) of the write log of this vault cannot be listed, so the \
             next write's order is not known"
        )));
    }
    let mut scans = ORDER_SCANS.lock().unwrap_or_else(|e| e.into_inner());
    let scan = scans.entry(root.writes_dir()).or_default();
    for path in files {
        let io = |e| Error::io(format!("read {}", path.display()), e);
        let mut file = match std::fs::File::open(&path) {
            Ok(file) => file,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(io(e)),
        };
        let len = file.metadata().map_err(io)?.len();
        // A file shorter than what was read of it was replaced: read it all again.
        let from = scan
            .read
            .get(&path)
            .copied()
            .filter(|&at| at <= len)
            .unwrap_or(0);
        if from == len {
            continue;
        }
        file.seek(SeekFrom::Start(from)).map_err(io)?;
        let mut reader = std::io::BufReader::new(file.take(len - from));
        let mut at = from;
        let mut line = Vec::new();
        loop {
            line.clear();
            let n = (&mut reader)
                .take(MAX_ORDER_LINE)
                .read_until(b'\n', &mut line)
                .map_err(io)?;
            if n == 0 {
                break;
            }
            let mut ended = line.last() == Some(&b'\n');
            let mut skipped = 0;
            if !ended && n as u64 == MAX_ORDER_LINE {
                // Too long to be a line the server wrote: skip to its end unread.
                loop {
                    let buf = reader.fill_buf().map_err(io)?;
                    if buf.is_empty() {
                        break;
                    }
                    let (used, end) = match buf.iter().position(|&b| b == b'\n') {
                        Some(i) => (i + 1, true),
                        None => (buf.len(), false),
                    };
                    reader.consume(used);
                    skipped += used as u64;
                    if end {
                        ended = true;
                        break;
                    }
                }
                line.clear();
            }
            // A last line with no line end yet is read as an entry by the readers of
            // the log, so its order counts now, or the next write could repeat it. It
            // is read again from its start once more is added to the file.
            scan.last = scan.last.max(order_of(&line));
            if !ended {
                break;
            }
            at += n as u64 + skipped;
        }
        scan.read.insert(path, at);
    }
    Ok(scan.last)
}

/// The `order` of a line of the log, if [`read_log`] would take it as an entry; else 0.
fn order_of(line: &[u8]) -> u64 {
    serde_json::from_slice::<RawLine>(line)
        .ok()
        .filter(|raw| raw.write.is_none())
        .and_then(entry_of)
        .and_then(|entry| entry.order)
        .unwrap_or(0)
}

/// The log file of a session: `<writes>/<YYYY-MM>/<session>.jsonl`, with the month the
/// session started in, in UTC.
pub(crate) fn session_file(root: &Root, session: &str, session_started: i64) -> Result<PathBuf> {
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
pub(crate) fn append_line(root: &Root, session_started: i64, line: &LogLine<'_>) -> Result<()> {
    debug_assert!(line.before.is_none_or(|c| parse_checksum(c).is_some()));
    append_json(root, line.session, session_started, line)
}

/// Appends a read line to the session's file of the vault `root` is narrowed to, and
/// flushes it to disk.
pub(crate) fn append_read_line(
    root: &Root,
    session: &str,
    session_started: i64,
    line: &ReadLine<'_>,
) -> Result<()> {
    append_json(root, session, session_started, line)
}

fn append_json(
    root: &Root,
    session: &str,
    session_started: i64,
    line: &impl Serialize,
) -> Result<()> {
    let named = session_file(root, session, session_started)?;
    let (Some(month), Some(file)) = (
        named
            .parent()
            .and_then(|m| m.file_name())
            .and_then(|m| m.to_str()),
        named.file_name(),
    ) else {
        return Err(Error::internal("the log file of a session has no name"));
    };
    // No part of the way to the file may be a link: the log stays inside the vault,
    // where the indexer reads it.
    let dir = super::authors::internal_dir(root, &["writes", month], true)?;
    let path = dir.join(file);
    if super::authors::is_link(&path) {
        return Err(Error::refused(format!(
            "vault/.exograph/writes/{month}/{} is a symbolic link; the write log is only written inside the vault",
            file.to_string_lossy()
        )));
    }
    let io = |e| Error::io(format!("append to {}", path.display()), e);
    // Readable by its owner only, as the notes are (contract 1).
    let mut file = append_private_file(&path).map_err(io)?;
    // An append cut short (a full disk) leaves the start of a line with no line end.
    // That fragment is ended here, so this entry is a line of its own; readers count
    // the fragment as a damaged line and skip it. Nothing already written is changed.
    let mut text = String::new();
    if ends_in_a_torn_line(&mut file).map_err(io)? {
        text.push('\n');
    }
    text.push_str(&serde_json::to_string(line)?);
    text.push('\n');
    file.write_all(text.as_bytes()).map_err(io)?;
    file.sync_all().map_err(io)?;
    Ok(())
}

/// Whether the file is not empty and its last byte is not a line end.
fn ends_in_a_torn_line(file: &mut std::fs::File) -> std::io::Result<bool> {
    use std::io::{Read, Seek, SeekFrom};
    if file.metadata()?.len() == 0 {
        return Ok(false);
    }
    file.seek(SeekFrom::End(-1))?;
    let mut last = [0u8; 1];
    file.read_exact(&mut last)?;
    Ok(last[0] != b'\n')
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::testkit::TestRoot;
    use serde_json::{Value, json};

    /// [`super::read_log`] with a read budget of its own.
    fn read_log(root: &Root) -> Result<Log> {
        super::read_log(root, &mut ReadBudget::default())
    }

    fn read_set() -> ReadSet {
        let mut tools = std::collections::BTreeMap::new();
        tools.insert("search".to_string(), 7);
        tools.insert("read".to_string(), 4);
        ReadSet {
            code: vec!["code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c".into()],
            commits: vec!["code://github.com/acme/payments@9b1c0d2e3f4a5b6c7d8e9f0a1b2c3d4e5f6a7b8c".into()],
            notes: vec![NoteRead {
                vault: String::new(),
                path: "sources/reviews/pricing-review-2026-11-28.md".into(),
                checksum: format!("sha256:{}", "ab".repeat(32)),
            }],
            tools,
        }
    }

    #[test]
    fn a_line_has_exactly_the_contract_fields_in_order() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        // The vault a write lands in: a log is a vault's own.
        let root = t.vault();
        let lines =
            vec!["- [decision] Price lookups go through the client (2026-11-28)".to_string()];
        let set = read_set();
        let after = format!("sha256:{}", "cd".repeat(32));
        let started = parse_rfc3339("2026-11-30T21:00:00Z").unwrap();
        append_line(
            &root,
            started,
            &LogLine {
                v: 1,
                id: "8c41d2e09a7b.3",
                order: 41,
                time: "2026-11-30T22:14:05Z",
                session: "8c41d2e09a7b",
                author: "015ee0e9",
                credential: None,
                vault: "person/alex",
                note: "projects/pricing.md",
                before: None,
                after: &after,
                lines: &lines,
                served: LoggedReadSet::all(&set),
            },
        )
        .unwrap();
        let path = root.writes_dir().join("2026-11/8c41d2e09a7b.jsonl");
        let text = std::fs::read_to_string(&path).unwrap();
        assert!(text.ends_with('\n') && text.matches('\n').count() == 1);
        let keys: Vec<&str> = [
            "\"v\"",
            "\"id\"",
            "\"order\"",
            "\"time\"",
            "\"session\"",
            "\"author\"",
            "\"vault\"",
            "\"note\"",
            "\"before\"",
            "\"after\"",
            "\"lines\"",
            "\"served\"",
            "\"code\"",
            "\"commits\"",
            "\"notes\"",
            "\"path\"",
            "\"checksum\"",
            "\"tools\"",
        ]
        .to_vec();
        let positions: Vec<usize> = keys.iter().map(|k| text.find(k).unwrap()).collect();
        assert!(positions.is_sorted(), "{text}");
        let value: Value = serde_json::from_str(&text).unwrap();
        assert_eq!(
            value,
            json!({
                "v": 1, "id": "8c41d2e09a7b.3", "order": 41, "time": "2026-11-30T22:14:05Z",
                "session": "8c41d2e09a7b", "author": "015ee0e9", "vault": "person/alex",
                "note": "projects/pricing.md",
                "before": null, "after": after, "lines": lines,
                "served": {
                    "code": set.code, "commits": set.commits,
                    "notes": [{"path": "sources/reviews/pricing-review-2026-11-28.md", "checksum": set.notes[0].checksum}],
                    "tools": {"read": 4, "search": 7}
                }
            })
        );

        // And it reads back.
        let log = read_log(&root).unwrap();
        assert_eq!(log.damaged, 0);
        assert_eq!(
            log.entries,
            [Entry {
                id: "8c41d2e09a7b.3".into(),
                session: "8c41d2e09a7b".into(),
                n: 3,
                order: Some(41),
                time: 1_796_076_845,
                author: "015ee0e9".into(),
                note: "projects/pricing.md".into(),
                before: None,
                after: Some(after.clone()),
                lines,
                served: set,
            }]
        );
    }

    #[test]
    fn a_log_names_a_note_only_when_every_reader_of_its_vault_reads_the_note() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"acme\"\n[people.alice]\nteams = [\"platform\"]\n[people.bob]\n[agents.helper]\nowner = \"person:alice\"\n[agents.gone]\nowner = \"person:zed\"\n",
        );
        let config = &t.root.config;
        let may = |into: &str, of: &str| may_name_in_log(config, into, of);
        // The same vault, or a version 1 entry without one.
        assert!(may("org", "org") && may("org", ""));
        // Everyone reads org.
        assert!(may("person/alice", "org") && may("team/platform", "org"));
        assert!(may("agent/helper", "org"));
        // bob reads org and not the rest.
        assert!(!may("org", "person/alice") && !may("org", "team/platform"));
        // Only alice reads team/platform and person/alice.
        assert!(may("team/platform", "person/alice") && may("person/alice", "team/platform"));
        // helper reads its own vault and not its owner's.
        assert!(!may("agent/helper", "person/alice"));
        assert!(may("person/alice", "agent/helper"));
        // Text that is no vault id is never named elsewhere.
        assert!(!may("org", "../x"));

        let set = read_set();
        let mut other = set.clone();
        other.notes[0].vault = "person/alice".into();
        let logged = LoggedReadSet::for_vault(config, "org", &other);
        assert!(logged.notes.is_empty());
        assert_eq!(logged.redacted, 1);
        let text = serde_json::to_string(&logged).unwrap();
        assert!(!text.contains("pricing-review"), "{text}");
        // Nothing redacted: the line is what it was.
        assert_eq!(
            serde_json::to_value(LoggedReadSet::for_vault(config, "org", &set)).unwrap(),
            serde_json::to_value(&set).unwrap()
        );
    }

    #[test]
    fn what_a_log_leaves_out_goes_to_the_log_of_its_own_vault_as_a_read_line() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"acme\"\n[people.alice]\nteams = [\"platform\"]\n[people.bob]\n",
        );
        let config = &t.root.config;
        let note = |vault: &str, path: &str| NoteRead {
            vault: vault.into(),
            path: path.into(),
            checksum: format!("sha256:{}", "ab".repeat(32)),
        };
        let set = ReadSet {
            notes: vec![
                note("org", "a.md"),
                note("team/platform", "b.md"),
                note("person/alice", "c.md"),
                note("team/platform", "d.md"),
            ],
            ..ReadSet::default()
        };
        let out = left_out(config, "org", &set);
        let named: Vec<(String, Vec<(&str, u64)>)> = out
            .iter()
            .map(|(v, ns)| (v.to_string(), ns.iter().map(|n| (n.path, n.at)).collect()))
            .collect();
        assert_eq!(
            named,
            [
                ("team/platform".to_string(), vec![("b.md", 1), ("d.md", 3)]),
                ("person/alice".to_string(), vec![("c.md", 2)]),
            ]
        );
        assert!(left_out(config, "person/alice", &set).is_empty());

        // Written and read back; a read line is not a damaged entry.
        let team = t
            .root
            .for_vault(&VaultId::parse("team/platform").unwrap())
            .unwrap();
        let notes = out[&VaultId::parse("team/platform").unwrap()].clone();
        append_read_line(
            &team,
            "8c41d2e09a7b",
            parse_rfc3339("2026-11-30T21:00:00Z").unwrap(),
            &ReadLine {
                v: 1,
                write: "8c41d2e09a7b.3",
                time: "2026-11-30T22:14:05Z",
                vault: "org",
                notes,
            },
        )
        .unwrap();
        let log = read_log(&team).unwrap();
        assert_eq!((log.entries.len(), log.damaged), (0, 0));
        assert_eq!(
            log.reads,
            [ReadEntry {
                write: "8c41d2e09a7b.3".into(),
                vault: "org".into(),
                notes: vec![
                    (1, "b.md".into(), set.notes[1].checksum.clone()),
                    (3, "d.md".into(), set.notes[3].checksum.clone()),
                ],
            }]
        );
        // A read line without a well-formed write id, vault or place is damaged.
        for bad in [
            json!({"v": 1, "write": "x.1", "vault": "org", "notes": [{"path": "b.md", "checksum": set.notes[1].checksum, "at": 1}]}),
            json!({"v": 1, "write": "8c41d2e09a7b.1", "vault": "../x", "notes": [{"path": "b.md", "checksum": set.notes[1].checksum, "at": 1}]}),
            json!({"v": 1, "write": "8c41d2e09a7b.1", "vault": "org", "notes": [{"path": "b.md", "checksum": set.notes[1].checksum}]}),
            json!({"v": 1, "write": "8c41d2e09a7b.1", "vault": "org", "notes": []}),
        ] {
            assert!(parse_any(&bad.to_string()).is_none(), "{bad}");
        }
    }

    #[test]
    fn a_line_logged_under_the_old_name_read_set_reads_as_served() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        // The vault a write lands in: a log is a vault's own.
        let root = t.vault();
        let set = read_set();
        let line = |key: &str, n: u32| {
            json!({"v": 1, "id": format!("8c41d2e09a7b.{n}"), "time": "2026-11-30T22:14:05Z",
                   "session": "8c41d2e09a7b", "author": "015ee0e9", "note": "a.md",
                   "before": null, "after": "sha256:00", "lines": ["- x"],
                   key: serde_json::to_value(&set).unwrap()})
            .to_string()
        };
        let dir = root.writes_dir().join("2026-11");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(
            dir.join("8c41d2e09a7b.jsonl"),
            format!("{}\n{}\n", line("read_set", 1), line("served", 2)),
        )
        .unwrap();
        let log = read_log(&root).unwrap();
        assert_eq!(log.damaged, 0);
        assert_eq!(log.entries.len(), 2);
        for entry in &log.entries {
            assert_eq!(entry.served, set, "{}", entry.id);
        }
    }

    #[test]
    fn the_month_is_the_one_the_session_started_in() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        // The vault a write lands in: a log is a vault's own.
        let root = t.vault();
        let started = parse_rfc3339("2026-12-31T23:59:59Z").unwrap();
        let path = session_file(&root, "8c41d2e09a7b", started).unwrap();
        assert!(path.ends_with(".exograph/writes/2026-12/8c41d2e09a7b.jsonl"));
        for bad in [
            "",
            "8c41d2e09a7",
            "8C41D2E09A7B",
            "../../../etc/x",
            "8c41d2e09a7b0",
        ] {
            assert!(session_file(&root, bad, started).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn damaged_lines_are_counted_and_entries_are_in_time_order() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        // The vault a write lands in: a log is a vault's own.
        let root = t.vault();
        let entry = |session: &str, n: u32, time: &str| {
            json!({"v": 1, "id": format!("{session}.{n}"), "time": time, "session": session,
                   "author": "015ee0e9", "note": "a.md", "before": null, "after": "sha256:00",
                   "lines": ["- x [[Y]]"],
                   "read_set": {"code": [], "commits": [], "notes": [], "tools": {}}})
            .to_string()
        };
        let a = "aaaaaaaaaaaa";
        let b = "bbbbbbbbbbbb";
        let dir = root.writes_dir();
        std::fs::create_dir_all(dir.join("2026-11")).unwrap();
        std::fs::create_dir_all(dir.join("2026-12")).unwrap();
        std::fs::write(
            dir.join("2026-12").join(format!("{a}.jsonl")),
            format!(
                "{}\n\n{}\nnot json\n{{\"v\": 2}}\n{}\n{}\n{}\n{}",
                entry(a, 2, "2026-12-02T10:00:00Z"),
                entry(a, 1, "2026-12-01T10:00:00Z"),
                entry(a, 0, "2026-12-01T10:00:00Z"),
                entry(a, 3, "yesterday"),
                entry(b, 9, "2026-12-01T10:00:00Z").replace(&format!("{b}.9"), "cccccccccccc.9"),
                entry(a, 4, "2026-12-01T10:00:00Z").replace("015ee0e9", "nobody"),
            ),
        )
        .unwrap();
        std::fs::write(
            dir.join("2026-11").join(format!("{b}.jsonl")),
            format!("{}\n", entry(b, 10, "2026-12-01T10:00:00Z")),
        )
        .unwrap();
        std::fs::write(dir.join("2026-11").join("notes.txt"), "ignored").unwrap();
        std::fs::write(dir.join("stray.jsonl"), "ignored: not in a month directory").unwrap();
        std::fs::write(
            dir.join("2026-11").join("binary.jsonl"),
            [0xff, 0xfe, b'\n'],
        )
        .unwrap();

        let log = read_log(&root).unwrap();
        assert_eq!(
            log.entries
                .iter()
                .map(|e| e.id.as_str())
                .collect::<Vec<_>>(),
            [format!("{a}.1"), format!("{b}.10"), format!("{a}.2")]
        );
        assert_eq!(log.damaged, 7);
        // A missing field reads as its empty value; a minimal entry still parses.
        assert!(
            parse_line(
                &json!({"v": 1, "id": "aaaaaaaaaaaa.1", "time": "2026-12-01T10:00:00Z",
            "session": "aaaaaaaaaaaa", "author": "015ee0e9", "note": "a.md"})
                .to_string()
            )
            .is_some()
        );
    }

    #[test]
    fn a_line_cut_short_is_ended_before_the_next_entry_and_counted_as_damaged() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        // The vault a write lands in: a log is a vault's own.
        let root = t.vault();
        let lines = vec!["- [fact] One (2026-11-30)".to_string()];
        let set = read_set();
        let after = format!("sha256:{}", "cd".repeat(32));
        let started = parse_rfc3339("2026-11-30T21:00:00Z").unwrap();
        let write = |id: &str| {
            append_line(
                &root,
                started,
                &LogLine {
                    v: 1,
                    id,
                    order: 1,
                    time: "2026-11-30T22:14:05Z",
                    session: "8c41d2e09a7b",
                    author: "015ee0e9",
                    credential: None,
                    vault: "person/alex",
                    note: "a.md",
                    before: None,
                    after: &after,
                    lines: &lines,
                    served: LoggedReadSet::all(&set),
                },
            )
            .unwrap();
        };
        write("8c41d2e09a7b.1");
        let path = root.writes_dir().join("2026-11/8c41d2e09a7b.jsonl");
        // What an append cut short leaves: the first bytes of a line, with no line end.
        let whole = std::fs::read(&path).unwrap();
        let mut cut = whole.clone();
        cut.extend_from_slice(&whole[..whole.len() / 2]);
        std::fs::write(&path, &cut).unwrap();

        write("8c41d2e09a7b.2");
        let text = std::fs::read(&path).unwrap();
        // Append-only: what was there is unchanged, and the new entry is its own line.
        assert!(text.starts_with(&cut));
        assert_eq!(text[cut.len()], b'\n');
        let entry = std::str::from_utf8(&text[cut.len() + 1..]).unwrap();
        assert_eq!(entry.matches('\n').count(), 1, "{entry}");
        let value: Value = serde_json::from_str(entry).unwrap();
        assert_eq!(value["id"], "8c41d2e09a7b.2");
        let log = read_log(&root).unwrap();
        assert_eq!(log.damaged, 1);
        assert_eq!(
            log.entries
                .iter()
                .map(|e| e.id.as_str())
                .collect::<Vec<_>>(),
            ["8c41d2e09a7b.1", "8c41d2e09a7b.2"]
        );

        // A log that ends in a line end gets no empty line.
        write("8c41d2e09a7b.3");
        let third = std::fs::read(&path).unwrap();
        assert!(third.starts_with(&text));
        assert_ne!(third[text.len()], b'\n');
        assert_eq!(read_log(&root).unwrap().entries.len(), 3);
    }

    /// Several month folders that cannot be listed are each counted by the reader,
    /// whatever order the file system lists them in, and the log is read without them
    /// (audit P1 S-6). The order of the next write is not known without them, so
    /// [`last_order`] refuses rather than risk giving one twice (C-3).
    #[cfg(unix)]
    #[test]
    fn unreadable_month_folders_are_counted_and_the_next_order_is_refused() {
        use std::os::unix::fs::PermissionsExt;
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let root = t.vault();
        let mode = |dir: &std::path::Path, mode: u32| {
            std::fs::set_permissions(dir, std::fs::Permissions::from_mode(mode)).unwrap();
        };
        let months: Vec<PathBuf> = (1..=8)
            .rev()
            .map(|m| root.writes_dir().join(format!("2026-{m:02}")))
            .collect();
        for dir in &months {
            std::fs::create_dir_all(dir).unwrap();
            mode(dir, 0o000);
        }
        // A user who can read anything (root) has nothing to leave out.
        let readable = std::fs::read_dir(&months[0]).is_ok();
        let log = read_log(&root);
        let order = last_order(&root);
        for dir in &months {
            mode(dir, 0o755);
        }
        if readable {
            return;
        }
        let log = log.unwrap();
        assert_eq!(log.unreadable, 8);
        assert!(log.entries.is_empty());
        let refused = order.unwrap_err();
        assert_eq!(refused.code(), "internal");
        assert!(
            refused.to_string().contains("cannot be listed"),
            "{refused}"
        );
        // Once they can be read, the order is known again.
        assert_eq!(last_order(&root).unwrap(), 0);
    }

    /// U-4: a line longer than the limit is read past and dropped, never held whole,
    /// and the lines around it are read as usual.
    #[test]
    fn a_line_over_the_limit_is_read_past_and_dropped() {
        let text = b"short\nthis line is far too long\n\nlast";
        // A buffer of 4 bytes: a long line goes through it a block at a time.
        let mut reader = std::io::BufReader::with_capacity(4, &text[..]);
        let mut buf = Vec::new();
        let mut seen = Vec::new();
        loop {
            let line = next_line(&mut reader, &mut buf, 8).unwrap();
            assert!(
                buf.capacity() <= 16,
                "the buffer grew to {}",
                buf.capacity()
            );
            match line {
                NextLine::End => break,
                NextLine::TooLong => seen.push("<too long>".to_string()),
                NextLine::Line => seen.push(String::from_utf8(buf.clone()).unwrap()),
            }
        }
        assert_eq!(seen, ["short", "<too long>", "", "last"]);
        // A line of exactly the limit is kept.
        let mut reader = std::io::BufReader::new(&b"12345678\n"[..]);
        assert_eq!(next_line(&mut reader, &mut buf, 8).unwrap(), NextLine::Line);
        assert_eq!(buf, b"12345678");
        assert_eq!(next_line(&mut reader, &mut buf, 8).unwrap(), NextLine::End);
    }

    /// U-4 through [`read_log`]: a log file whose first line is longer than
    /// [`MAX_LOG_LINE_BYTES`] (zero bytes, as a sparse file plants them) is counted as
    /// one damaged line, and the entry after it is read.
    #[test]
    fn a_log_line_over_the_limit_is_counted_and_the_next_one_read() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let root = t.vault();
        let dir = root.writes_dir().join("2026-12");
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("aaaaaaaaaaaa.jsonl");
        let file = std::fs::File::create(&path).unwrap();
        file.set_len(MAX_LOG_LINE_BYTES as u64 + 1).unwrap();
        drop(file);
        let entry = json!({"v": 1, "id": "aaaaaaaaaaaa.1", "time": "2026-12-01T10:00:00Z",
                           "session": "aaaaaaaaaaaa", "author": "015ee0e9", "note": "a.md"});
        let mut file = std::fs::OpenOptions::new()
            .append(true)
            .open(&path)
            .unwrap();
        writeln!(file, "\n{entry}").unwrap();
        drop(file);
        let log = read_log(&root).unwrap();
        assert_eq!(log.damaged, 1);
        assert_eq!(log.unreadable, 0);
        assert_eq!(
            log.entries
                .iter()
                .map(|e| e.id.as_str())
                .collect::<Vec<_>>(),
            ["aaaaaaaaaaaa.1"]
        );
    }

    /// S-6: a log file, or a month directory, the server cannot read is left out and
    /// counted, and the rest of the log is read.
    #[cfg(unix)]
    #[test]
    fn an_unreadable_log_file_is_counted_and_the_rest_read() {
        use std::os::unix::fs::PermissionsExt;
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let root = t.vault();
        let entry = |session: &str| {
            json!({"v": 1, "id": format!("{session}.1"), "time": "2026-12-01T10:00:00Z",
                   "session": session, "author": "015ee0e9", "note": "a.md"})
            .to_string()
        };
        let month = root.writes_dir().join("2026-12");
        let locked_month = root.writes_dir().join("2026-11");
        std::fs::create_dir_all(&month).unwrap();
        std::fs::create_dir_all(&locked_month).unwrap();
        let open = month.join("aaaaaaaaaaaa.jsonl");
        let locked = month.join("bbbbbbbbbbbb.jsonl");
        std::fs::write(&open, entry("aaaaaaaaaaaa") + "\n").unwrap();
        std::fs::write(&locked, entry("bbbbbbbbbbbb") + "\n").unwrap();
        std::fs::write(
            locked_month.join("cccccccccccc.jsonl"),
            entry("cccccccccccc") + "\n",
        )
        .unwrap();
        std::fs::set_permissions(&locked, std::fs::Permissions::from_mode(0o000)).unwrap();
        std::fs::set_permissions(&locked_month, std::fs::Permissions::from_mode(0o000)).unwrap();
        let readable = std::fs::read(&locked).is_ok();
        let log = read_log(&root);
        std::fs::set_permissions(&locked, std::fs::Permissions::from_mode(0o600)).unwrap();
        std::fs::set_permissions(&locked_month, std::fs::Permissions::from_mode(0o700)).unwrap();
        if readable {
            // Running as root: mode 000 stops nothing, so the case cannot be built.
            return;
        }
        let log = log.unwrap();
        assert_eq!(log.unreadable, 2);
        assert_eq!(
            log.entries
                .iter()
                .map(|e| e.id.as_str())
                .collect::<Vec<_>>(),
            ["aaaaaaaaaaaa.1"]
        );
    }

    /// U-4: an entry is charged what it takes once parsed, not its bytes. Empty strings
    /// are three bytes in a line and a slot of 24 or more once parsed, so a log of them
    /// passed the earlier cap on line bytes at eleven times its size in memory. The
    /// entries past the charge are dropped and counted, and what is kept never passes it.
    #[test]
    fn entries_are_charged_what_they_take_once_parsed_and_kept_within_the_charge() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let root = t.vault();
        let dir = root.writes_dir().join("2026-12");
        std::fs::create_dir_all(&dir).unwrap();
        let line = |n: u32| {
            json!({"v": 1, "id": format!("aaaaaaaaaaaa.{n}"), "time": "2026-12-01T10:00:00Z",
                   "session": "aaaaaaaaaaaa", "author": "015ee0e9", "note": "a.md",
                   "served": {"code": vec![""; 20_000]}})
            .to_string()
        };
        let mut text = String::new();
        for n in 1..=8 {
            text.push_str(&line(n));
            text.push('\n');
        }
        std::fs::write(dir.join("aaaaaaaaaaaa.jsonl"), &text).unwrap();

        let one = entry_of(serde_json::from_str(&line(1)).unwrap()).unwrap();
        let charge = entry_charge(&one);
        let bytes = line(1).len() as u64;
        assert!(
            charge >= 20_000 * std::mem::size_of::<String>() as u64,
            "{charge}"
        );
        assert!(charge > 7 * bytes, "{charge} against {bytes} bytes");

        // Room for three such entries.
        let budget = 3 * charge + charge / 2;
        let mut reads = ReadBudget::default();
        let log = read_log_within(&root, budget, &mut reads).unwrap();
        assert_eq!(log.entries.len(), 3);
        assert_eq!(log.damaged, 5);
        assert!(log.entries_charged <= budget);
        assert_eq!(
            log.entries_charged,
            log.entries.iter().map(entry_charge).sum::<u64>()
        );
        assert_eq!(reads, ReadBudget::default(), "no read line, nothing taken");

        // With the charge of a real read, all eight are kept.
        let log = super::read_log(&root, &mut ReadBudget::default()).unwrap();
        assert_eq!((log.entries.len(), log.damaged), (8, 0));
        assert!(log.entries_charged <= MAX_LOG_ENTRY_CHARGE);
    }

    /// U-4: a line with more pieces than [`MAX_LOG_LINE_PIECES`] is not parsed. One
    /// with as many as it may have, of the shapes that take the most once parsed, is
    /// charged less than [`MAX_LINE_PARSE`], the most parsing one line takes.
    #[test]
    fn a_line_of_too_many_pieces_is_not_parsed_and_one_within_takes_less_than_the_bound() {
        let entry = |served: Value| {
            json!({"v": 1, "id": "aaaaaaaaaaaa.1", "time": "2026-12-01T10:00:00Z",
                   "session": "aaaaaaaaaaaa", "author": "015ee0e9", "note": "a.md",
                   "lines": [], "served": served})
            .to_string()
        };
        let room = |per: u64| ((MAX_LOG_LINE_PIECES - 100) / per) as usize;
        let checksum = format!("sha256:{}", "ab".repeat(32));
        let shapes = [
            // Three pieces each: two quotes and a comma.
            json!({"code": vec![""; room(3)]}),
            json!({"commits": vec!["a"; room(3)]}),
            json!({"tools": (0..room(5)).map(|n| (n.to_string(), json!(1))).collect::<serde_json::Map<_, _>>()}),
            json!({"notes": vec![json!({"path": "", "checksum": checksum}); room(12)]}),
        ];
        for served in shapes {
            let text = entry(served);
            assert!(pieces(&text) <= MAX_LOG_LINE_PIECES);
            let Some(Parsed::Entry(parsed)) = parse_any(&text) else {
                panic!("not an entry: {}", &text[..200]);
            };
            let charge = entry_charge(&parsed);
            assert!(charge <= MAX_LINE_PARSE, "{charge} > {MAX_LINE_PARSE}");
        }

        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let root = t.vault();
        let dir = root.writes_dir().join("2026-12");
        std::fs::create_dir_all(&dir).unwrap();
        let too_many = entry(json!({"code": vec![""; MAX_LOG_LINE_PIECES as usize / 3 + 1]}));
        assert!(pieces(&too_many) > MAX_LOG_LINE_PIECES);
        assert!(too_many.len() < MAX_LOG_LINE_BYTES);
        std::fs::write(dir.join("aaaaaaaaaaaa.jsonl"), too_many + "\n").unwrap();
        let log = read_log(&root).unwrap();
        assert_eq!((log.entries.len(), log.damaged), (0, 1));
    }

    /// U-4: the read lines of every vault are kept until the vault pass has read them
    /// all, so they share one charge: what one vault's log takes, the next one's cannot.
    #[test]
    fn read_lines_of_every_vault_share_one_charge() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"acme\"\n[people.alice]\nteams = [\"platform\"]\n",
        );
        let read_line = |n: u32| {
            json!({"v": 1, "write": format!("8c41d2e09a7b.{n}"), "time": "2026-11-30T22:14:05Z",
                   "vault": "org",
                   "notes": [{"path": "b.md", "checksum": format!("sha256:{}", "ab".repeat(32)), "at": 1}]})
            .to_string()
        };
        let mut logs = Vec::new();
        for vault in ["team/platform", "person/alice"] {
            let one = t.root.for_vault(&VaultId::parse(vault).unwrap()).unwrap();
            let dir = one.writes_dir().join("2026-11");
            std::fs::create_dir_all(&dir).unwrap();
            std::fs::write(
                dir.join("8c41d2e09a7b.jsonl"),
                format!("{}\n{}\n", read_line(1), read_line(2)),
            )
            .unwrap();
            logs.push(one);
        }
        let Some(Parsed::Read(one)) = parse_any(&read_line(1)) else {
            panic!("not a read line");
        };
        let charge = read_charge(&one);
        // Room for three of the four.
        let mut reads = ReadBudget {
            left: 3 * charge + charge / 2,
        };
        let first = super::read_log(&logs[0], &mut reads).unwrap();
        assert_eq!((first.reads.len(), first.damaged), (2, 0));
        let second = super::read_log(&logs[1], &mut reads).unwrap();
        assert_eq!((second.reads.len(), second.damaged), (1, 1));
        assert_eq!(first.reads_charged + second.reads_charged, 3 * charge);
        assert!(reads.left < charge);
    }

    /// `docs/ASSUMPTIONS.md` states the most memory a vault pass spends on the write
    /// log, which is [`MAX_LOG_MEMORY`].
    #[test]
    fn the_documented_bound_on_the_log_is_the_one_kept() {
        let mib = 1024 * 1024;
        let stated = format!("at most {} MiB in all", MAX_LOG_MEMORY.div_ceil(mib));
        let doc = include_str!("../../docs/ASSUMPTIONS.md");
        assert!(
            doc.contains(&stated),
            "docs/ASSUMPTIONS.md does not say {stated:?}"
        );
        for (name, value) in [
            ("MAX_LOG_ENTRY_CHARGE", MAX_LOG_ENTRY_CHARGE),
            ("MAX_LOG_READ_CHARGE", MAX_LOG_READ_CHARGE),
        ] {
            let stated = format!("{} MiB (`{name}`", value / mib);
            assert!(
                doc.contains(&stated),
                "docs/ASSUMPTIONS.md does not say {stated:?}"
            );
        }
        let stated = format!(
            "at most {} MiB that parsing it takes",
            MAX_LINE_PARSE.div_ceil(mib)
        );
        assert!(
            doc.contains(&stated),
            "docs/ASSUMPTIONS.md does not say {stated:?}"
        );
    }

    #[test]
    fn no_log_directory_is_an_empty_log() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        // The vault a write lands in: a log is a vault's own.
        let root = t.vault();
        assert_eq!(read_log(&root).unwrap(), Log::default());
    }

    /// An entry with only what [`in_write_order`] looks at.
    fn at(session: &str, n: u64, time: i64, order: Option<u64>) -> Entry {
        Entry {
            id: format!("{session}.{n}"),
            session: session.into(),
            n,
            order,
            time,
            author: "015ee0e9".into(),
            note: "a.md".into(),
            before: None,
            after: None,
            lines: Vec::new(),
            served: ReadSet::default(),
        }
    }

    /// C-3: entries that carry the write order are taken in it, whatever their session
    /// ids and seconds; entries written before it was recorded keep the old order (time,
    /// then session), and come first within a second they share with numbered ones.
    #[test]
    fn entries_are_in_write_order_where_the_log_records_it() {
        let ids = |entries: Vec<Entry>| -> Vec<String> {
            in_write_order(entries).into_iter().map(|e| e.id).collect()
        };
        let (a, b, c) = ("aaaaaaaaaaaa", "bbbbbbbbbbbb", "cccccccccccc");
        // One second, two sessions: the order decides, not the session id.
        assert_eq!(
            ids(vec![at(a, 1, 100, Some(8)), at(b, 1, 100, Some(7))]),
            [format!("{b}.1"), format!("{a}.1")]
        );
        // The clock read before the lock was taken: the order still decides.
        assert_eq!(
            ids(vec![at(a, 1, 101, Some(7)), at(b, 1, 100, Some(8))]),
            [format!("{a}.1"), format!("{b}.1")]
        );
        // Older lines without it: by time, then session, as before.
        assert_eq!(
            ids(vec![
                at(b, 1, 100, None),
                at(a, 1, 100, None),
                at(c, 1, 99, None)
            ]),
            [format!("{c}.1"), format!("{a}.1"), format!("{b}.1")]
        );
        // Both kinds: merged by time, the older kind first within one second.
        assert_eq!(
            ids(vec![
                at(c, 2, 102, Some(2)),
                at(a, 1, 100, Some(1)),
                at(b, 1, 100, None),
                at(b, 2, 101, None),
                at(b, 3, 103, None),
            ]),
            [
                format!("{b}.1"),
                format!("{a}.1"),
                format!("{b}.2"),
                format!("{c}.2"),
                format!("{b}.3"),
            ]
        );
        // A line whose order is 0 is damaged; one without it reads as before.
        let line = |order: Value| {
            let mut v = json!({"v": 1, "id": "aaaaaaaaaaaa.1", "time": "2026-12-01T10:00:00Z",
                "session": "aaaaaaaaaaaa", "author": "015ee0e9", "note": "a.md"});
            if !order.is_null() {
                v["order"] = order;
            }
            parse_line(&v.to_string()).map(|e| e.order)
        };
        assert_eq!(line(json!(5)), Some(Some(5)));
        assert_eq!(line(Value::Null), Some(None));
        assert_eq!(line(json!(0)), None);
        assert_eq!(line(json!("5")), None);
        assert_eq!(line(json!(MAX_ORDER)), Some(Some(MAX_ORDER)));
        assert_eq!(line(json!(MAX_ORDER + 1)), None);
    }

    /// C-3: the highest order of a vault's log, read only as far as this process has
    /// not read it: lines appended since count, a line not yet ended counts once it is,
    /// and a line too long to be the server's is skipped.
    #[test]
    fn the_last_order_of_a_log_counts_what_was_appended_since() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let root = t.vault();
        assert_eq!(last_order(&root).unwrap(), 0);
        let dir = root.writes_dir().join("2026-12");
        std::fs::create_dir_all(&dir).unwrap();
        let entry = |order: Value| {
            json!({"v": 1, "id": "aaaaaaaaaaaa.1", "order": order, "time": "2026-12-01T10:00:00Z",
                "session": "aaaaaaaaaaaa", "author": "015ee0e9", "note": "a.md"})
        };
        let line = |order: u64| format!("{}\n", entry(json!(order)));
        let append = |name: &str, text: &str| {
            use std::io::Write;
            let mut file = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(dir.join(name))
                .unwrap();
            file.write_all(text.as_bytes()).unwrap();
        };
        append("aaaaaaaaaaaa.jsonl", &format!("{}{}", line(3), line(5)));
        append("bbbbbbbbbbbb.jsonl", &line(4));
        assert_eq!(last_order(&root).unwrap(), 5);
        // The start of a line not yet ended does not count, and does when it is.
        let whole = line(9);
        append("bbbbbbbbbbbb.jsonl", &whole[..6]);
        assert_eq!(last_order(&root).unwrap(), 5);
        append("bbbbbbbbbbbb.jsonl", &whole[6..]);
        assert_eq!(last_order(&root).unwrap(), 9);
        // A line too long is skipped unread; the lines after it count.
        let mut long = entry(json!(99));
        long["pad"] = json!("x".repeat(MAX_ORDER_LINE as usize));
        append("cccccccccccc.jsonl", &format!("{long}\n{}", line(10)));
        // A line that is not JSON, or whose order is no number, adds nothing.
        append(
            "cccccccccccc.jsonl",
            &format!("not json\n{}\n", entry(json!("12"))),
        );
        assert_eq!(last_order(&root).unwrap(), 10);
        // Nor does a line that is not an entry, whatever its order: one with only an
        // order, an entry beyond the largest order, a read line. So a damaged line
        // cannot use the order up.
        let read = json!({"v": 1, "write": "aaaaaaaaaaaa.1", "time": "2026-12-01T10:00:00Z",
            "vault": "org", "order": 50, "notes": [{"path": "a.md",
            "checksum": format!("sha256:{}", "cd".repeat(32)), "at": 0}]});
        append(
            "dddddddddddd.jsonl",
            &format!(
                "{{\"v\": 1, \"order\": {}}}\n{}\n{read}\n",
                u64::MAX,
                entry(json!(MAX_ORDER + 1))
            ),
        );
        assert_eq!(last_order(&root).unwrap(), 10);
        // (The read line is a sound one: the log takes it as a read.)
        assert_eq!(read_log(&root).unwrap().reads.len(), 1);
        // An entry at the largest order counts.
        append("dddddddddddd.jsonl", &line(MAX_ORDER));
        assert_eq!(last_order(&root).unwrap(), MAX_ORDER);
        // Another process, with nothing read yet, finds the same.
        ORDER_SCANS.lock().unwrap().clear();
        assert_eq!(last_order(&root).unwrap(), MAX_ORDER);
    }

    /// A whole entry as the last line of a file, with no line end (a clone that wrote
    /// it so, or an append cut just before its line end), is an entry to the readers of
    /// the log, so its order counts for the next write's, which never repeats it
    /// (audit P1 C-3, from the credit review). It counts once more is added, too.
    #[test]
    fn an_entry_without_a_line_end_counts_for_the_next_order() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let root = t.vault();
        let dir = root.writes_dir().join("2026-12");
        std::fs::create_dir_all(&dir).unwrap();
        let entry = |n: u64| {
            json!({"v": 1, "id": format!("aaaaaaaaaaaa.{n}"), "order": n,
                   "time": "2026-12-01T10:00:00Z", "session": "aaaaaaaaaaaa",
                   "author": "015ee0e9", "note": "a.md"})
        };
        let path = dir.join("aaaaaaaaaaaa.jsonl");
        std::fs::write(&path, format!("{}\n{}", entry(3), entry(4))).unwrap();
        let orders = |log: Log| log.entries.iter().map(|e| e.order).collect::<Vec<_>>();
        assert_eq!(orders(read_log(&root).unwrap()), [Some(3), Some(4)]);
        assert_eq!(
            last_order(&root).unwrap(),
            4,
            "the next write would repeat 4"
        );
        // The next append ends the line first; both orders still count, read again.
        let mut file = std::fs::OpenOptions::new()
            .append(true)
            .open(&path)
            .unwrap();
        writeln!(file, "\n{}", entry(5)).unwrap();
        drop(file);
        assert_eq!(last_order(&root).unwrap(), 5);
        assert_eq!(
            orders(read_log(&root).unwrap()),
            [Some(3), Some(4), Some(5)]
        );
        // A process with nothing read yet finds the same.
        ORDER_SCANS.lock().unwrap().clear();
        assert_eq!(last_order(&root).unwrap(), 5);
    }
}
