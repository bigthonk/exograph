//! The lines of the write log as text (contract 5.2): how an entry and a read line are
//! written, how a line is read back and checked, which notes of a read-set a vault's
//! log may name, and the order entries are taken in. No file is touched here; the
//! files are in [`crate::writelog`]. From `src/vault/writelog.rs`.

use std::collections::BTreeMap;

use exo_access::{Chain, Identity, VaultId, parse_rfc3339, reach};
use exo_hash::{is_lower_hex, parse_checksum};
use exo_json::write_escaped;

use crate::logjson::{RawLine, read_raw_line};
use crate::store::Config;
use crate::types::{NoteRead, ReadSet};

/// The largest `order` a log line can carry, 2^53: the largest integer every JSON
/// reader holds exactly. A line with a larger one is damaged.
pub const MAX_ORDER: u64 = 1 << 53;

// ---------------------------------------------------------------------------
// Writing
// ---------------------------------------------------------------------------

/// One line of the log, with the fields in the order contract 5.2 shows them.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LogLine<'a> {
    pub v: u32,
    pub id: &'a str,
    /// The write's place in its vault's write order, taken under the write lock.
    pub order: u64,
    pub time: &'a str,
    pub session: &'a str,
    pub author: &'a str,
    /// The id of the credential the caller presented; absent over stdio.
    pub credential: Option<&'a str>,
    /// The vault written.
    pub vault: &'a str,
    pub note: &'a str,
    pub before: Option<&'a str>,
    pub after: &'a str,
    pub lines: &'a [String],
    /// The read-set: what the server served to the session before the write.
    pub served: LoggedReadSet<'a>,
}

/// A read-set as the log of one vault records it (contract 5.2 and 7.5): notes of a
/// vault that some reader of the logged vault cannot read are left out and counted in
/// `redacted`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LoggedReadSet<'a> {
    pub code: &'a [String],
    pub commits: &'a [String],
    pub notes: Vec<&'a NoteRead>,
    pub redacted: u64,
    pub tools: &'a BTreeMap<String, u64>,
}

impl<'a> LoggedReadSet<'a> {
    /// Every entry of `set`.
    pub fn all(set: &'a ReadSet) -> LoggedReadSet<'a> {
        let mut notes = Vec::with_capacity(set.notes.len());
        for note in &set.notes {
            notes.push(note);
        }
        LoggedReadSet {
            code: &set.code,
            commits: &set.commits,
            notes,
            redacted: 0,
            tools: &set.tools,
        }
    }

    /// `set` as the log of `vault` may hold it: a note of another vault only when
    /// everyone who reads `vault` also reads that one ([`may_name_in_log`]).
    pub fn for_vault(config: &Config, vault: &str, set: &'a ReadSet) -> LoggedReadSet<'a> {
        let mut logged = LoggedReadSet::all(set);
        let mut kept = Vec::with_capacity(logged.notes.len());
        let mut redacted = 0u64;
        for note in logged.notes {
            if may_name_in_log(config, vault, &note.vault) {
                kept.push(note);
            } else {
                redacted += 1;
            }
        }
        logged.notes = kept;
        logged.redacted = redacted;
        logged
    }
}

/// A note of a read line: its path and checksum in the vault whose log holds the line,
/// and `at`, its place among the notes of the write's whole read-set.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ReadNote<'a> {
    pub path: &'a str,
    pub checksum: &'a str,
    pub at: u64,
}

/// A read line (contract 5.2): the notes of this vault that the entry `write` of vault
/// `vault` was served and its own log leaves out.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ReadLine<'a> {
    pub v: u32,
    /// The id of the write, `<session>.<n>`.
    pub write: &'a str,
    pub time: &'a str,
    /// The vault written: the one whose log holds the write's entry.
    pub vault: &'a str,
    pub notes: Vec<ReadNote<'a>>,
}

fn key(out: &mut String, first: bool, name: &str) {
    if !first {
        out.push(',');
    }
    out.push('"');
    out.push_str(name);
    out.push_str("\":");
}

fn text_field(out: &mut String, first: bool, name: &str, value: &str) {
    key(out, first, name);
    write_escaped(out, value);
}

fn number_field(out: &mut String, first: bool, name: &str, value: u64) {
    key(out, first, name);
    out.push_str(&value.to_string());
}

fn text_list(out: &mut String, values: &[String]) {
    out.push('[');
    for (i, value) in values.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        write_escaped(out, value);
    }
    out.push(']');
}

/// An entry as one line of compact JSON, without the line end: the bytes the reference
/// writes (`serde_json::to_string`).
pub fn render_log_line(line: &LogLine<'_>) -> String {
    let mut out = String::from("{");
    number_field(&mut out, true, "v", u64::from(line.v));
    text_field(&mut out, false, "id", line.id);
    number_field(&mut out, false, "order", line.order);
    text_field(&mut out, false, "time", line.time);
    text_field(&mut out, false, "session", line.session);
    text_field(&mut out, false, "author", line.author);
    if let Some(credential) = line.credential {
        text_field(&mut out, false, "credential", credential);
    }
    text_field(&mut out, false, "vault", line.vault);
    text_field(&mut out, false, "note", line.note);
    key(&mut out, false, "before");
    match line.before {
        Some(before) => write_escaped(&mut out, before),
        None => out.push_str("null"),
    }
    text_field(&mut out, false, "after", line.after);
    key(&mut out, false, "lines");
    text_list(&mut out, line.lines);
    key(&mut out, false, "served");
    out.push('{');
    key(&mut out, true, "code");
    text_list(&mut out, line.served.code);
    key(&mut out, false, "commits");
    text_list(&mut out, line.served.commits);
    key(&mut out, false, "notes");
    out.push('[');
    for (i, note) in line.served.notes.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        out.push('{');
        let mut first = true;
        if !note.vault.is_empty() {
            text_field(&mut out, true, "vault", &note.vault);
            first = false;
        }
        text_field(&mut out, first, "path", &note.path);
        text_field(&mut out, false, "checksum", &note.checksum);
        out.push('}');
    }
    out.push(']');
    if line.served.redacted != 0 {
        number_field(&mut out, false, "redacted", line.served.redacted);
    }
    key(&mut out, false, "tools");
    out.push('{');
    let mut first = true;
    for (tool, count) in line.served.tools {
        if !first {
            out.push(',');
        }
        first = false;
        write_escaped(&mut out, tool);
        out.push(':');
        out.push_str(&count.to_string());
    }
    out.push_str("}}}");
    out
}

/// A read line as one line of compact JSON, without the line end.
pub fn render_read_line(line: &ReadLine<'_>) -> String {
    let mut out = String::from("{");
    number_field(&mut out, true, "v", u64::from(line.v));
    text_field(&mut out, false, "write", line.write);
    text_field(&mut out, false, "time", line.time);
    text_field(&mut out, false, "vault", line.vault);
    key(&mut out, false, "notes");
    out.push('[');
    for (i, note) in line.notes.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        out.push('{');
        text_field(&mut out, true, "path", note.path);
        text_field(&mut out, false, "checksum", note.checksum);
        number_field(&mut out, false, "at", note.at);
        out.push('}');
    }
    out.push_str("]}");
    out
}

// ---------------------------------------------------------------------------
// Which notes a log may name
// ---------------------------------------------------------------------------

fn reads_into_but_not_of(config: &Config, chain: &Chain, into: &VaultId, of: &VaultId) -> bool {
    match reach(&config.org, chain) {
        Ok(reach) => reach.can_read(into) && !reach.can_read(of),
        // Suspended: reads nothing.
        Err(_) => false,
    }
}

/// True when a note of vault `of` may be named in the write log of vault `into`: it is
/// the same vault, or everyone who reads `into` also reads `of`. The readers of a
/// vault are the identities of the config whose own reach holds it (contract 7.3); a
/// longer chain only narrows reach, so these are all the readers there are.
pub fn may_name_in_log(config: &Config, into: &str, of: &str) -> bool {
    if of.is_empty() || of == into {
        return true;
    }
    let (into, of) = match (VaultId::parse(into), VaultId::parse(of)) {
        (Ok(into), Ok(of)) => (into, of),
        _ => return false,
    };
    let mut identities: Vec<exo_access::Result<Identity>> = Vec::new();
    for person in config.org.people() {
        identities.push(Identity::person(person.name()));
    }
    for agent in config.org.agents() {
        identities.push(Identity::agent(agent.name()));
    }
    for identity in identities {
        // A name the config holds but no chain can carry reads nothing.
        let chain = match identity {
            Ok(identity) => match Chain::of(identity) {
                Ok(chain) => chain,
                Err(_) => continue,
            },
            Err(_) => continue,
        };
        if reads_into_but_not_of(config, &chain, &into, &of) {
            return false;
        }
    }
    true
}

/// The notes of `set` that the log of `vault` leaves out, by the vault they belong to,
/// each with its place in `set.notes`. A note whose vault is no vault id is in none.
pub fn left_out<'a>(
    config: &Config,
    vault: &str,
    set: &'a ReadSet,
) -> BTreeMap<VaultId, Vec<ReadNote<'a>>> {
    let mut out: BTreeMap<VaultId, Vec<ReadNote<'a>>> = BTreeMap::new();
    for (at, note) in set.notes.iter().enumerate() {
        if may_name_in_log(config, vault, &note.vault) {
            continue;
        }
        if let Ok(of) = VaultId::parse(&note.vault) {
            let read = ReadNote {
                path: &note.path,
                checksum: &note.checksum,
                at: at as u64,
            };
            match out.get_mut(&of) {
                Some(list) => list.push(read),
                None => {
                    out.insert(of, vec![read]);
                }
            }
        }
    }
    out
}

// ---------------------------------------------------------------------------
// Reading
// ---------------------------------------------------------------------------

/// One `note_append` call, from the log.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Entry {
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
pub struct ReadEntry {
    /// The id of the write, `<session>.<n>`.
    pub write: String,
    /// The vault written.
    pub vault: String,
    /// `(at, path, checksum)`: the place of each note in the write's read-set.
    pub notes: Vec<(u64, String, String)>,
}

/// What one line of the log is.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Parsed {
    Entry(Box<Entry>),
    Read(ReadEntry),
}

/// `<session>.<n>` exactly, with `n` in its shortest decimal form and not 0.
fn write_number(id: &str, session: &str) -> Option<u64> {
    let rest = id.strip_prefix(session)?;
    let digits = rest.strip_prefix('.')?;
    let n: u64 = match digits.parse() {
        Ok(n) => n,
        Err(_) => return None,
    };
    if n == 0 || id != format!("{session}.{n}") {
        return None;
    }
    Some(n)
}

/// A read line names a write by a well-formed id, a vault by its id, and each note by
/// a path, a checksum and its place.
fn parse_read(raw: RawLine, write: String) -> Option<ReadEntry> {
    let (session, _) = write.split_once('.')?;
    if raw.v != 1 || session.len() != 12 || !is_lower_hex(session) {
        return None;
    }
    write_number(&write, session)?;
    if VaultId::parse(&raw.vault).is_err() {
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

/// The entry a line that is not a read line holds, when it is a version 1 entry.
pub fn entry_of(raw: RawLine) -> Option<Entry> {
    if raw.v != 1 || raw.session.len() != 12 || !is_lower_hex(&raw.session) {
        return None;
    }
    let n = write_number(&raw.id, &raw.session)?;
    if raw.author.len() != 8 || !is_lower_hex(&raw.author) || raw.note.is_empty() {
        return None;
    }
    if let Some(order) = raw.order {
        if order == 0 || order > MAX_ORDER {
            return None;
        }
    }
    let time = parse_rfc3339(&raw.time)?;
    Some(Entry {
        id: raw.id,
        session: raw.session,
        n,
        order: raw.order,
        time,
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

/// What a line of the log is, from its text: an entry, a read line, or `None` for a
/// damaged line.
pub fn parse_any(text: &str) -> Option<Parsed> {
    let raw = match read_raw_line(text.as_bytes()) {
        Ok(raw) => raw,
        Err(_) => return None,
    };
    match raw.write.clone() {
        Some(write) => match parse_read(raw, write) {
            Some(read) => Some(Parsed::Read(read)),
            None => None,
        },
        None => match entry_of(raw) {
            Some(entry) => Some(Parsed::Entry(Box::new(entry))),
            None => None,
        },
    }
}

/// The entry a line holds, if it is one.
pub fn parse_entry(text: &str) -> Option<Entry> {
    match read_raw_line(text.as_bytes()) {
        Ok(raw) => entry_of(raw),
        Err(_) => None,
    }
}

/// The `order` of a line of the log, given as its bytes with or without the line end,
/// if the log's readers would take it as an entry; else 0.
pub fn order_of(line: &[u8]) -> u64 {
    let raw = match read_raw_line(line) {
        Ok(raw) => raw,
        Err(_) => return 0,
    };
    if raw.write.is_some() {
        return 0;
    }
    match entry_of(raw) {
        Some(entry) => entry.order.unwrap_or(0),
        None => 0,
    }
}

/// The pieces of a line: its quotes, commas and opening brackets and braces. Every
/// string parsed from it takes two quotes, and every element of an array or a map is
/// the first after its opening bracket or brace or follows a comma, so neither can
/// outnumber the pieces.
pub fn pieces(text: &str) -> u64 {
    let mut n = 0u64;
    for b in text.as_bytes() {
        if matches!(b, b'"' | b',' | b'[' | b'{') {
            n += 1;
        }
    }
    n
}

// ---------------------------------------------------------------------------
// Order
// ---------------------------------------------------------------------------

fn by_order(a: &Entry, b: &Entry) -> std::cmp::Ordering {
    (a.order, &a.session, a.n, &a.note).cmp(&(b.order, &b.session, b.n, &b.note))
}

fn by_time(a: &Entry, b: &Entry) -> std::cmp::Ordering {
    (a.time, &a.session, a.n, &a.note).cmp(&(b.time, &b.session, b.n, &b.note))
}

/// `entries` in the order they were written, as far as the log can say (contract 5.2).
/// Entries that carry `order` were numbered under the write lock, so they are taken in
/// that order, wherever the clock put them. Entries written before the order was
/// recorded are taken by time, then by session and number. The two runs are merged by
/// time; within one second the entries without `order` come first.
pub fn in_write_order(entries: Vec<Entry>) -> Vec<Entry> {
    let total = entries.len();
    let mut counted: Vec<Entry> = Vec::new();
    let mut rest: Vec<Entry> = Vec::new();
    for entry in entries {
        if entry.order.is_some() {
            counted.push(entry);
        } else {
            rest.push(entry);
        }
    }
    counted.sort_by(by_order);
    rest.sort_by(by_time);
    // The run without `order` is in time order; the counted run is in the order of its
    // numbers, whatever its times. The head of each is compared, as the reference does.
    let mut out: Vec<Entry> = Vec::with_capacity(total);
    let mut rest = rest.into_iter();
    let mut counted = counted.into_iter();
    let mut next_rest = rest.next();
    let mut next_counted = counted.next();
    loop {
        let take_rest = match (&next_rest, &next_counted) {
            (Some(r), Some(c)) => r.time <= c.time,
            (Some(_), None) => true,
            (None, Some(_)) => false,
            (None, None) => break,
        };
        if take_rest {
            if let Some(entry) = next_rest.take() {
                out.push(entry);
            }
            next_rest = rest.next();
        } else {
            if let Some(entry) = next_counted.take() {
                out.push(entry);
            }
            next_counted = counted.next();
        }
    }
    out
}

// ---------------------------------------------------------------------------
// Charges
// ---------------------------------------------------------------------------

/// What the allocator may take for one heap block beyond the bytes asked for.
pub const HEAP_BLOCK: u64 = 16;

/// The reference's `size_of::<Entry>()` on a 64-bit machine.
const ENTRY_SIZE: u64 = 296;
/// The reference's `size_of::<ReadEntry>()`.
const READ_ENTRY_SIZE: u64 = 72;
/// The reference's `size_of::<(usize, ReadEntry)>()`.
const PLACED_READ_SIZE: u64 = 80;
const STRING_SIZE: u64 = 24;
const NOTE_READ_SIZE: u64 = 72;
const READ_NOTE_SIZE: u64 = 56;

fn string_heap(s: &str) -> u64 {
    if s.is_empty() {
        0
    } else {
        s.len() as u64 + HEAP_BLOCK
    }
}

/// The capacity the reference's vector has after `len` elements were pushed one at a
/// time: nothing, or the least of 4, 8, 16, ... that holds them.
fn grown(len: usize) -> u64 {
    if len == 0 {
        return 0;
    }
    let mut cap = 4u64;
    while cap < len as u64 {
        cap = cap.saturating_mul(2);
    }
    cap
}

fn vec_heap(capacity: u64, element: u64) -> u64 {
    if capacity == 0 {
        0
    } else {
        capacity.saturating_mul(element).saturating_add(HEAP_BLOCK)
    }
}

/// A map of `n` entries: at most one node for the root and one for each 5 entries,
/// each node under 512 bytes.
fn map_heap(n: usize) -> u64 {
    if n == 0 { 0 } else { 512 * (1 + n as u64 / 5) }
}

fn opt_heap(s: &Option<String>) -> u64 {
    match s {
        Some(s) => string_heap(s),
        None => 0,
    }
}

/// What a kept entry is charged: an estimate of the heap it takes in the reference
/// (its strings by their length, its vectors by the capacity they grow to there), its
/// slot three times over, and for each of its lines 64 bytes and for itself 128 bytes
/// for the maps the vault pass builds from it. The same number the reference charges.
pub fn entry_charge(e: &Entry) -> u64 {
    let s = &e.served;
    let mut sum = 3 * ENTRY_SIZE + 128;
    sum += string_heap(&e.id) + string_heap(&e.session) + string_heap(&e.author);
    sum += string_heap(&e.note) + opt_heap(&e.before) + opt_heap(&e.after);
    sum += vec_heap(grown(e.lines.len()), STRING_SIZE) + 64 * e.lines.len() as u64;
    for line in &e.lines {
        sum += string_heap(line);
    }
    sum += vec_heap(grown(s.code.len()), STRING_SIZE);
    for code in &s.code {
        sum += string_heap(code);
    }
    sum += vec_heap(grown(s.commits.len()), STRING_SIZE);
    for commit in &s.commits {
        sum += string_heap(commit);
    }
    sum += vec_heap(grown(s.notes.len()), NOTE_READ_SIZE);
    for note in &s.notes {
        sum += string_heap(&note.vault) + string_heap(&note.path) + string_heap(&note.checksum);
    }
    sum += map_heap(s.tools.len());
    for tool in s.tools.keys() {
        sum += string_heap(tool);
    }
    sum
}

/// What a kept read line is charged: the heap it takes, and its slot twice over in the
/// log and twice over in the list the vault pass keeps until every vault is read.
pub fn read_charge(r: &ReadEntry) -> u64 {
    let mut sum = 2 * READ_ENTRY_SIZE + 2 * PLACED_READ_SIZE;
    sum += string_heap(&r.write) + string_heap(&r.vault);
    sum += vec_heap(r.notes.len() as u64, READ_NOTE_SIZE);
    for (_, path, checksum) in &r.notes {
        sum += string_heap(path) + string_heap(checksum);
    }
    sum
}
