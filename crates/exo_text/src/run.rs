//! The sorted run: an immutable file of byte-string keys in sorted order, each with a
//! postings list of document ids. This module is the pure half: encoding, decoding and
//! merging over byte slices. It knows nothing about trigrams, text or files, and uses
//! nothing else of this crate. [`crate::store`] reads runs from files.
//!
//! # What a run says
//!
//! A run is one batch of changes to an index:
//!
//! - `ids`: the documents this run describes. For each, the run holds *all* of its
//!   postings: a document is posted under a key in this run or not at all.
//! - `removed`: documents deleted by this run.
//! - `entries`: for each key, the ascending list of documents posted under it. Every
//!   listed document is in `ids`.
//!
//! Runs are stacked oldest to newest. A document id in the `ids` or `removed` of a run
//! *shadows* that id in every older run: nothing an older run says about it counts.
//! Replacing a document is writing it again in a newer run; deleting it is a tombstone.
//! [`merge_runs`] folds a stack into one run with the same meaning and no tombstones.
//!
//! # File format (version 1)
//!
//! All integers are little-endian. The file is five sections after a fixed header, with
//! no padding, and its length is exactly the sum of the parts.
//!
//! ```text
//! header (112 bytes)
//!   0  magic          8 bytes  "EXORUN1\n"
//!   8  version        u32      1
//!  12  kind           u32      the caller's tag: which index this is, and the version
//!                              of whatever decides its keys
//!  16  id_count       u64      documents in `ids`
//!  24  ids_len        u64      bytes of the ids section
//!  32  removed_count  u64      documents in `removed`
//!  40  removed_len    u64      bytes of the removed section
//!  48  key_count      u64      entries
//!  56  keys_len       u64      bytes of the keys section
//!  64  postings_len   u64      bytes of the postings section
//!  72  ids_sum        u64      FNV-1a 64 of the ids section
//!  80  removed_sum    u64      FNV-1a 64 of the removed section
//!  88  table_sum      u64      FNV-1a 64 of the table section, then the keys section
//!  96  postings_sum   u64      FNV-1a 64 of the postings section
//! 104  header_sum     u64      FNV-1a 64 of bytes 0..104
//! removed   an id list (below) of removed_count ids
//! ids       an id list of id_count ids
//! table     key_count entries of 16 bytes: key_end u64, postings_end u64
//! keys      the keys, concatenated, in ascending byte order
//! postings  one id list per key, concatenated, in key order
//! ```
//!
//! Entry `i` of the table gives where key `i` and its postings *end*, as offsets into
//! the keys and postings sections; they start where entry `i - 1` ends (at 0 for the
//! first). Keys are strictly ascending as byte strings, so `key_end` never decreases
//! (only the first key can be empty); a postings list is never empty, so `postings_end`
//! strictly increases. The last entry ends both sections exactly.
//!
//! An *id list* is a strictly ascending list of `u64` in LEB128 varints: the first id,
//! then for each further id the gap to its predecessor minus one. A varint uses the
//! fewest bytes possible (at most ten). A list fills its byte range exactly.
//!
//! There is one way to write a given run, so equal runs are equal files.
//!
//! # Reading untrusted files
//!
//! Every length and offset is checked with checked arithmetic before use, and every
//! failure is a [`RunError`]. A point lookup reads the header, the removed, ids, table
//! and keys sections (once, when the run is opened) and then one postings list per key;
//! their checksums are verified. The postings checksum covers the whole section and is
//! verified by [`parse_run`], which a merge uses; a single list is checked structurally
//! (canonical varints, ascending ids, exact length).

use std::collections::BTreeMap;

/// The first eight bytes of a run.
pub const MAGIC: [u8; 8] = *b"EXORUN1\n";
/// The format version this module reads and writes.
pub const VERSION: u32 = 1;
/// The length of the header.
pub const HEADER_LEN: usize = 112;
/// The length of one table entry.
pub const ENTRY_LEN: usize = 16;

/// Why bytes are not a run, or runs cannot be combined.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RunError {
    /// Fewer bytes than the header, or than a section says it has.
    Truncated,
    BadMagic,
    BadVersion,
    /// The header's own checksum does not match.
    BadHeaderSum,
    /// The header's lengths overflow, or do not add up to the length of the file.
    BadLength,
    /// A section's checksum does not match.
    BadSum(Section),
    /// A varint is cut short, longer than needed, or past `u64`.
    BadVarint,
    /// An id list does not ascend, overflows, or has another count than declared.
    BadIds(Section),
    /// The table is not ascending, or does not end its sections exactly.
    BadTable,
    /// A posting names a document that is not in `ids`, or a document is both in `ids`
    /// and `removed`.
    BadMembership,
    /// Runs of different kinds were given to one merge or one stack.
    KindMismatch,
    /// Input to the encoder that is not in order.
    NotSorted,
    /// A size that does not fit the machine or the limit the reader was given.
    TooLarge,
}

/// The sections of a run, for error reports.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Section {
    Removed,
    Ids,
    Table,
    Postings,
}

/// FNV-1a, 64 bits, continued from `state`.
pub fn fnv1a_more(state: u64, bytes: &[u8]) -> u64 {
    let mut hash = state;
    for b in bytes {
        hash ^= *b as u64;
        hash = hash.wrapping_mul(0x0000_0100_0000_01B3);
    }
    hash
}

/// FNV-1a, 64 bits.
pub fn fnv1a(bytes: &[u8]) -> u64 {
    fnv1a_more(0xCBF2_9CE4_8422_2325, bytes)
}

/// Appends `value` as a LEB128 varint.
pub fn put_varint(out: &mut Vec<u8>, value: u64) {
    let mut v = value;
    while v >= 0x80 {
        out.push((v & 0x7F) as u8 | 0x80);
        v >>= 7;
    }
    out.push(v as u8);
}

/// Reads one varint at `pos`: the value and the position after it.
pub fn get_varint(bytes: &[u8], pos: usize) -> Result<(u64, usize), RunError> {
    let mut value: u64 = 0;
    let mut i: usize = 0;
    while i < 10 {
        let at = match pos.checked_add(i) {
            Some(at) => at,
            None => return Err(RunError::BadVarint),
        };
        let byte = match bytes.get(at) {
            Some(b) => *b,
            None => return Err(RunError::BadVarint),
        };
        let payload = (byte & 0x7F) as u64;
        if i == 9 && payload > 1 {
            return Err(RunError::BadVarint);
        }
        value |= payload << (7 * i as u32);
        if byte & 0x80 == 0 {
            if i > 0 && payload == 0 {
                // A longer spelling of a smaller number.
                return Err(RunError::BadVarint);
            }
            return Ok((value, at + 1));
        }
        i += 1;
    }
    Err(RunError::BadVarint)
}

/// True when `ids` is strictly ascending.
pub fn is_ascending(ids: &[u64]) -> bool {
    let mut i = 1;
    while i < ids.len() {
        if ids[i - 1] >= ids[i] {
            return false;
        }
        i += 1;
    }
    true
}

/// Appends an id list. `ids` must be strictly ascending ([`is_ascending`]); the caller
/// checks, and a list that is not is written as if each id were just above the last.
pub fn put_ids(out: &mut Vec<u8>, ids: &[u64]) {
    let mut prev: u64 = 0;
    let mut first = true;
    for id in ids {
        if first {
            put_varint(out, *id);
            first = false;
        } else {
            put_varint(out, id.saturating_sub(prev).saturating_sub(1));
        }
        prev = *id;
    }
}

/// Decodes an id list that fills `bytes` exactly. The result is strictly ascending.
pub fn get_ids(bytes: &[u8], section: Section) -> Result<Vec<u64>, RunError> {
    let mut ids: Vec<u64> = Vec::new();
    let mut pos = 0;
    let mut prev: u64 = 0;
    while pos < bytes.len() {
        let (value, next) = get_varint(bytes, pos)?;
        let id = if ids.is_empty() {
            value
        } else {
            let above = match prev.checked_add(1) {
                Some(a) => a,
                None => return Err(RunError::BadIds(section)),
            };
            match above.checked_add(value) {
                Some(id) => id,
                None => return Err(RunError::BadIds(section)),
            }
        };
        ids.push(id);
        prev = id;
        pos = next;
    }
    Ok(ids)
}

/// The ids in both lists. Both must be ascending; so is the result.
pub fn intersect(a: &[u64], b: &[u64]) -> Vec<u64> {
    let mut out: Vec<u64> = Vec::new();
    let (mut i, mut j) = (0, 0);
    while i < a.len() && j < b.len() {
        if a[i] < b[j] {
            i += 1;
        } else if a[i] > b[j] {
            j += 1;
        } else {
            out.push(a[i]);
            i += 1;
            j += 1;
        }
    }
    out
}

/// The ids in either list. Both must be ascending; so is the result.
pub fn union(a: &[u64], b: &[u64]) -> Vec<u64> {
    let mut out: Vec<u64> = Vec::with_capacity(a.len() + b.len());
    let (mut i, mut j) = (0, 0);
    while i < a.len() && j < b.len() {
        if a[i] < b[j] {
            out.push(a[i]);
            i += 1;
        } else if a[i] > b[j] {
            out.push(b[j]);
            j += 1;
        } else {
            out.push(a[i]);
            i += 1;
            j += 1;
        }
    }
    while i < a.len() {
        out.push(a[i]);
        i += 1;
    }
    while j < b.len() {
        out.push(b[j]);
        j += 1;
    }
    out
}

/// The ids of `a` that are not in `b`. Both must be ascending; so is the result.
pub fn difference(a: &[u64], b: &[u64]) -> Vec<u64> {
    let mut out: Vec<u64> = Vec::new();
    let (mut i, mut j) = (0, 0);
    while i < a.len() {
        while j < b.len() && b[j] < a[i] {
            j += 1;
        }
        if j >= b.len() || b[j] != a[i] {
            out.push(a[i]);
        }
        i += 1;
    }
    out
}

/// True when every id of `a` is in `b`. Both must be ascending.
pub fn is_subset(a: &[u64], b: &[u64]) -> bool {
    let mut j = 0;
    for id in a {
        while j < b.len() && b[j] < *id {
            j += 1;
        }
        if j >= b.len() || b[j] != *id {
            return false;
        }
    }
    true
}

/// The header of a run, as read.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Header {
    pub kind: u32,
    pub id_count: u64,
    pub ids_len: u64,
    pub removed_count: u64,
    pub removed_len: u64,
    pub key_count: u64,
    pub keys_len: u64,
    pub postings_len: u64,
    pub ids_sum: u64,
    pub removed_sum: u64,
    pub table_sum: u64,
    pub postings_sum: u64,
}

/// Where the sections of a run lie in its file.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Layout {
    pub removed_at: u64,
    pub ids_at: u64,
    pub table_at: u64,
    pub table_len: u64,
    pub keys_at: u64,
    pub postings_at: u64,
    /// The exact length of the file.
    pub file_len: u64,
}

fn u32_at(bytes: &[u8], at: usize) -> Option<u32> {
    let end = at.checked_add(4)?;
    let part = bytes.get(at..end)?;
    let mut raw = [0u8; 4];
    raw.copy_from_slice(part);
    Some(u32::from_le_bytes(raw))
}

fn u64_at(bytes: &[u8], at: usize) -> Option<u64> {
    let end = at.checked_add(8)?;
    let part = bytes.get(at..end)?;
    let mut raw = [0u8; 8];
    raw.copy_from_slice(part);
    Some(u64::from_le_bytes(raw))
}

fn header_u64(bytes: &[u8], at: usize) -> Result<u64, RunError> {
    match u64_at(bytes, at) {
        Some(v) => Ok(v),
        None => Err(RunError::Truncated),
    }
}

/// Reads a header from the first [`HEADER_LEN`] bytes of `bytes`.
pub fn parse_header(bytes: &[u8]) -> Result<Header, RunError> {
    let head = match bytes.get(..HEADER_LEN) {
        Some(h) => h,
        None => return Err(RunError::Truncated),
    };
    if head.get(..8) != Some(&MAGIC[..]) {
        return Err(RunError::BadMagic);
    }
    if header_u64(head, 104)? != fnv1a(head.get(..104).unwrap_or(&[])) {
        return Err(RunError::BadHeaderSum);
    }
    if u32_at(head, 8) != Some(VERSION) {
        return Err(RunError::BadVersion);
    }
    let kind = match u32_at(head, 12) {
        Some(k) => k,
        None => return Err(RunError::Truncated),
    };
    Ok(Header {
        kind,
        id_count: header_u64(head, 16)?,
        ids_len: header_u64(head, 24)?,
        removed_count: header_u64(head, 32)?,
        removed_len: header_u64(head, 40)?,
        key_count: header_u64(head, 48)?,
        keys_len: header_u64(head, 56)?,
        postings_len: header_u64(head, 64)?,
        ids_sum: header_u64(head, 72)?,
        removed_sum: header_u64(head, 80)?,
        table_sum: header_u64(head, 88)?,
        postings_sum: header_u64(head, 96)?,
    })
}

/// The bytes of a header.
pub fn encode_header(header: &Header) -> Vec<u8> {
    let mut out: Vec<u8> = Vec::with_capacity(HEADER_LEN);
    out.extend_from_slice(&MAGIC);
    out.extend_from_slice(&VERSION.to_le_bytes());
    out.extend_from_slice(&header.kind.to_le_bytes());
    let fields = [
        header.id_count,
        header.ids_len,
        header.removed_count,
        header.removed_len,
        header.key_count,
        header.keys_len,
        header.postings_len,
        header.ids_sum,
        header.removed_sum,
        header.table_sum,
        header.postings_sum,
    ];
    for field in fields {
        out.extend_from_slice(&field.to_le_bytes());
    }
    let sum = fnv1a(&out);
    out.extend_from_slice(&sum.to_le_bytes());
    out
}

/// Where the sections lie, or `BadLength` when the header's lengths overflow.
pub fn layout(header: &Header) -> Result<Layout, RunError> {
    let table_len = match header.key_count.checked_mul(ENTRY_LEN as u64) {
        Some(n) => n,
        None => return Err(RunError::BadLength),
    };
    let removed_at = HEADER_LEN as u64;
    let lens = [
        header.removed_len,
        header.ids_len,
        table_len,
        header.keys_len,
        header.postings_len,
    ];
    let mut starts = [0u64; 6];
    let mut at = removed_at;
    let mut i = 0;
    while i < lens.len() {
        starts[i] = at;
        at = match at.checked_add(lens[i]) {
            Some(next) => next,
            None => return Err(RunError::BadLength),
        };
        i += 1;
    }
    starts[5] = at;
    Ok(Layout {
        removed_at: starts[0],
        ids_at: starts[1],
        table_at: starts[2],
        table_len,
        keys_at: starts[3],
        postings_at: starts[4],
        file_len: starts[5],
    })
}

/// Decodes one of the two document lists of a run and checks it against the header.
pub fn parse_id_section(
    bytes: &[u8],
    count: u64,
    sum: u64,
    section: Section,
) -> Result<Vec<u64>, RunError> {
    if fnv1a(bytes) != sum {
        return Err(RunError::BadSum(section));
    }
    let ids = get_ids(bytes, section)?;
    if ids.len() as u64 != count {
        return Err(RunError::BadIds(section));
    }
    Ok(ids)
}

/// The lookup table of a run with its keys, checked: what a reader keeps in memory.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Table {
    table: Vec<u8>,
    keys: Vec<u8>,
    count: usize,
}

impl Table {
    /// Checks the table and keys sections of a run against its header.
    pub fn parse(header: &Header, table: Vec<u8>, keys: Vec<u8>) -> Result<Table, RunError> {
        let count = match usize::try_from(header.key_count) {
            Ok(n) => n,
            Err(_) => return Err(RunError::TooLarge),
        };
        if count.checked_mul(ENTRY_LEN) != Some(table.len()) {
            return Err(RunError::BadTable);
        }
        if keys.len() as u64 != header.keys_len {
            return Err(RunError::BadTable);
        }
        if fnv1a_more(fnv1a(&table), &keys) != header.table_sum {
            return Err(RunError::BadSum(Section::Table));
        }
        let checked = Table { table, keys, count };
        let mut key_start: u64 = 0;
        let mut postings_start: u64 = 0;
        let mut i = 0;
        while i < count {
            let (key_end, postings_end) = match checked.ends(i) {
                Some(ends) => ends,
                None => return Err(RunError::BadTable),
            };
            if key_end < key_start || key_end > header.keys_len {
                return Err(RunError::BadTable);
            }
            if postings_end <= postings_start || postings_end > header.postings_len {
                return Err(RunError::BadTable);
            }
            if i > 0 {
                let before = checked.key(i - 1);
                let this = checked.key(i);
                match (before, this) {
                    (Some(a), Some(b)) => {
                        if a >= b {
                            return Err(RunError::BadTable);
                        }
                    }
                    _ => return Err(RunError::BadTable),
                }
            }
            key_start = key_end;
            postings_start = postings_end;
            i += 1;
        }
        if key_start != header.keys_len || postings_start != header.postings_len {
            return Err(RunError::BadTable);
        }
        Ok(checked)
    }

    /// The number of keys.
    pub fn len(&self) -> usize {
        self.count
    }

    pub fn is_empty(&self) -> bool {
        self.count == 0
    }

    /// Where key `i` and its postings end.
    fn ends(&self, i: usize) -> Option<(u64, u64)> {
        let at = i.checked_mul(ENTRY_LEN)?;
        let key_end = u64_at(&self.table, at)?;
        let postings_end = u64_at(&self.table, at.checked_add(8)?)?;
        Some((key_end, postings_end))
    }

    /// Where key `i` and its postings start.
    fn starts(&self, i: usize) -> Option<(u64, u64)> {
        if i == 0 {
            Some((0, 0))
        } else {
            self.ends(i - 1)
        }
    }

    /// Key `i`, or `None` past the end.
    pub fn key(&self, i: usize) -> Option<&[u8]> {
        if i >= self.count {
            return None;
        }
        let (start, _) = self.starts(i)?;
        let (end, _) = self.ends(i)?;
        let start = usize::try_from(start).ok()?;
        let end = usize::try_from(end).ok()?;
        self.keys.get(start..end)
    }

    /// The postings of key `i` as an offset into the postings section and a length.
    pub fn postings_range(&self, i: usize) -> Option<(u64, u64)> {
        if i >= self.count {
            return None;
        }
        let (_, start) = self.starts(i)?;
        let (_, end) = self.ends(i)?;
        let len = end.checked_sub(start)?;
        Some((start, len))
    }

    /// The position of `key`, by binary search.
    pub fn find(&self, key: &[u8]) -> Option<usize> {
        let mut low = 0;
        let mut high = self.count;
        while low < high {
            let mid = low + (high - low) / 2;
            let here = self.key(mid)?;
            if here < key {
                low = mid + 1;
            } else if here > key {
                high = mid;
            } else {
                return Some(mid);
            }
        }
        None
    }
}

/// A run, decoded.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RunData {
    /// The caller's tag ([`Header::kind`]).
    pub kind: u32,
    /// Documents deleted by this run, ascending. None of them is in `ids`.
    pub removed: Vec<u64>,
    /// Documents this run describes, ascending.
    pub ids: Vec<u64>,
    /// Keys, strictly ascending, each with the ascending, non-empty list of documents
    /// posted under it. Every document is in `ids`.
    pub entries: Vec<(Vec<u8>, Vec<u64>)>,
}

/// Whether `data` keeps the rules written at its fields.
fn check_data(data: &RunData) -> Result<(), RunError> {
    if !is_ascending(&data.removed) || !is_ascending(&data.ids) {
        return Err(RunError::NotSorted);
    }
    if !intersect(&data.removed, &data.ids).is_empty() {
        return Err(RunError::BadMembership);
    }
    let mut i = 0;
    while i < data.entries.len() {
        let (key, posted) = &data.entries[i];
        if i > 0 && data.entries[i - 1].0 >= *key {
            return Err(RunError::NotSorted);
        }
        if posted.is_empty() || !is_ascending(posted) {
            return Err(RunError::NotSorted);
        }
        if !is_subset(posted, &data.ids) {
            return Err(RunError::BadMembership);
        }
        i += 1;
    }
    Ok(())
}

/// The file of a run. `Err` when `data` breaks the rules written at its fields.
pub fn encode_run(data: &RunData) -> Result<Vec<u8>, RunError> {
    check_data(data)?;
    let mut removed: Vec<u8> = Vec::new();
    put_ids(&mut removed, &data.removed);
    let mut ids: Vec<u8> = Vec::new();
    put_ids(&mut ids, &data.ids);
    let mut table: Vec<u8> = Vec::with_capacity(data.entries.len() * ENTRY_LEN);
    let mut keys: Vec<u8> = Vec::new();
    let mut postings: Vec<u8> = Vec::new();
    for (key, posted) in &data.entries {
        keys.extend_from_slice(key);
        put_ids(&mut postings, posted);
        table.extend_from_slice(&(keys.len() as u64).to_le_bytes());
        table.extend_from_slice(&(postings.len() as u64).to_le_bytes());
    }
    let header = Header {
        kind: data.kind,
        id_count: data.ids.len() as u64,
        ids_len: ids.len() as u64,
        removed_count: data.removed.len() as u64,
        removed_len: removed.len() as u64,
        key_count: data.entries.len() as u64,
        keys_len: keys.len() as u64,
        postings_len: postings.len() as u64,
        ids_sum: fnv1a(&ids),
        removed_sum: fnv1a(&removed),
        table_sum: fnv1a_more(fnv1a(&table), &keys),
        postings_sum: fnv1a(&postings),
    };
    let mut out = encode_header(&header);
    out.extend_from_slice(&removed);
    out.extend_from_slice(&ids);
    out.extend_from_slice(&table);
    out.extend_from_slice(&keys);
    out.extend_from_slice(&postings);
    Ok(out)
}

/// `bytes[at..at + len]`, with every step checked.
fn section(bytes: &[u8], at: u64, len: u64) -> Result<&[u8], RunError> {
    let start = match usize::try_from(at) {
        Ok(s) => s,
        Err(_) => return Err(RunError::TooLarge),
    };
    let len = match usize::try_from(len) {
        Ok(l) => l,
        Err(_) => return Err(RunError::TooLarge),
    };
    let end = match start.checked_add(len) {
        Some(e) => e,
        None => return Err(RunError::BadLength),
    };
    match bytes.get(start..end) {
        Some(part) => Ok(part),
        None => Err(RunError::Truncated),
    }
}

/// Decodes one postings list read from a run. Never empty.
pub fn parse_postings(bytes: &[u8]) -> Result<Vec<u64>, RunError> {
    let ids = get_ids(bytes, Section::Postings)?;
    if ids.is_empty() {
        return Err(RunError::BadIds(Section::Postings));
    }
    Ok(ids)
}

/// Decodes a whole run and checks everything: lengths, all four checksums, order,
/// and that postings only name documents of the run. For a valid file,
/// `encode_run(&parse_run(bytes)?)` gives `bytes` back.
pub fn parse_run(bytes: &[u8]) -> Result<RunData, RunError> {
    let header = parse_header(bytes)?;
    let at = layout(&header)?;
    if at.file_len != bytes.len() as u64 {
        return Err(RunError::BadLength);
    }
    let removed = parse_id_section(
        section(bytes, at.removed_at, header.removed_len)?,
        header.removed_count,
        header.removed_sum,
        Section::Removed,
    )?;
    let ids = parse_id_section(
        section(bytes, at.ids_at, header.ids_len)?,
        header.id_count,
        header.ids_sum,
        Section::Ids,
    )?;
    if !intersect(&removed, &ids).is_empty() {
        return Err(RunError::BadMembership);
    }
    let table = Table::parse(
        &header,
        section(bytes, at.table_at, at.table_len)?.to_vec(),
        section(bytes, at.keys_at, header.keys_len)?.to_vec(),
    )?;
    let postings = section(bytes, at.postings_at, header.postings_len)?;
    if fnv1a(postings) != header.postings_sum {
        return Err(RunError::BadSum(Section::Postings));
    }
    let mut entries: Vec<(Vec<u8>, Vec<u64>)> = Vec::with_capacity(table.len());
    let mut i = 0;
    while i < table.len() {
        let key = match table.key(i) {
            Some(k) => k.to_vec(),
            None => return Err(RunError::BadTable),
        };
        let (start, len) = match table.postings_range(i) {
            Some(range) => range,
            None => return Err(RunError::BadTable),
        };
        let posted = parse_postings(section(postings, start, len)?)?;
        if !is_subset(&posted, &ids) {
            return Err(RunError::BadMembership);
        }
        entries.push((key, posted));
        i += 1;
    }
    Ok(RunData {
        kind: header.kind,
        removed,
        ids,
        entries,
    })
}

/// One run that means what the stack `runs` (oldest first) means: the documents that
/// are not shadowed, with their postings, and no tombstones. Every run must be of kind
/// `kind`; no runs give the empty run of that kind. The result depends only on what
/// the stack means, not on how the documents were spread over runs.
pub fn merge_runs(kind: u32, runs: &[RunData]) -> Result<RunData, RunError> {
    let mut shadow: Vec<u64> = Vec::new();
    let mut ids: Vec<u64> = Vec::new();
    let mut merged: BTreeMap<Vec<u8>, Vec<u64>> = BTreeMap::new();
    let mut i = runs.len();
    while i > 0 {
        i -= 1;
        let run = &runs[i];
        if run.kind != kind {
            return Err(RunError::KindMismatch);
        }
        ids = union(&ids, &difference(&run.ids, &shadow));
        for (key, posted) in &run.entries {
            let live = difference(posted, &shadow);
            if live.is_empty() {
                continue;
            }
            let joined = match merged.get(key) {
                Some(known) => union(known, &live),
                None => live,
            };
            merged.insert(key.clone(), joined);
        }
        shadow = union(&shadow, &union(&run.ids, &run.removed));
    }
    let mut entries: Vec<(Vec<u8>, Vec<u64>)> = Vec::with_capacity(merged.len());
    for (key, posted) in merged {
        entries.push((key, posted));
    }
    Ok(RunData {
        kind,
        removed: Vec::new(),
        ids,
        entries,
    })
}

/// Collects one batch of changes and gives the run for it. Calls may come in any
/// order: the run depends only on the final state of each document.
#[derive(Clone, Debug, Default)]
pub struct RunBuilder {
    kind: u32,
    /// Per touched document: true when present, false when removed.
    state: BTreeMap<u64, bool>,
    /// Per key, the documents posted under it, in no order and possibly repeated.
    posted: BTreeMap<Vec<u8>, Vec<u64>>,
}

impl RunBuilder {
    pub fn new(kind: u32) -> RunBuilder {
        RunBuilder {
            kind,
            state: BTreeMap::new(),
            posted: BTreeMap::new(),
        }
    }

    /// True when nothing was added or removed.
    pub fn is_empty(&self) -> bool {
        self.state.is_empty()
    }

    /// Forgets what this batch posted for `id`.
    fn unpost(&mut self, id: u64) {
        let mut emptied: Vec<Vec<u8>> = Vec::new();
        for (key, ids) in self.posted.iter_mut() {
            let mut kept: Vec<u64> = Vec::with_capacity(ids.len());
            for other in ids.iter() {
                if *other != id {
                    kept.push(*other);
                }
            }
            if kept.is_empty() {
                emptied.push(key.clone());
            }
            *ids = kept;
        }
        for key in emptied {
            self.posted.remove(&key);
        }
    }

    /// Starts document `id` afresh: it is in this run, with no postings yet. Whatever
    /// this batch or an older run said about `id` is replaced.
    pub fn put(&mut self, id: u64) {
        if self.state.insert(id, true) == Some(true) {
            self.unpost(id);
        }
    }

    /// Posts document `id` under `key`. A document not yet [`RunBuilder::put`] (or
    /// removed) in this batch is put first.
    pub fn post(&mut self, key: &[u8], id: u64) {
        if self.state.get(&id) != Some(&true) {
            self.state.insert(id, true);
        }
        match self.posted.get_mut(key) {
            Some(ids) => ids.push(id),
            None => {
                self.posted.insert(key.to_vec(), vec![id]);
            }
        }
    }

    /// Deletes document `id`, here and in every older run.
    pub fn remove(&mut self, id: u64) {
        if self.state.insert(id, false) == Some(true) {
            self.unpost(id);
        }
    }

    /// The batch as a run.
    pub fn data(&self) -> RunData {
        let mut removed: Vec<u64> = Vec::new();
        let mut ids: Vec<u64> = Vec::new();
        for (id, present) in &self.state {
            if *present {
                ids.push(*id);
            } else {
                removed.push(*id);
            }
        }
        let mut entries: Vec<(Vec<u8>, Vec<u64>)> = Vec::with_capacity(self.posted.len());
        for (key, posted) in &self.posted {
            let mut sorted = posted.clone();
            sorted.sort_unstable();
            sorted.dedup();
            if !sorted.is_empty() {
                entries.push((key.clone(), sorted));
            }
        }
        RunData {
            kind: self.kind,
            removed,
            ids,
            entries,
        }
    }

    /// The batch as the bytes of a run file.
    pub fn encode(&self) -> Result<Vec<u8>, RunError> {
        encode_run(&self.data())
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    /// xorshift64*, as in the reference's tests.
    pub(crate) struct Rng(pub u64);

    impl Rng {
        pub(crate) fn next(&mut self) -> u64 {
            self.0 ^= self.0 >> 12;
            self.0 ^= self.0 << 25;
            self.0 ^= self.0 >> 27;
            self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
        }

        pub(crate) fn below(&mut self, n: usize) -> usize {
            (self.next() % n.max(1) as u64) as usize
        }
    }

    pub(crate) fn random_ids(rng: &mut Rng, max_len: usize, spread: usize) -> Vec<u64> {
        let mut ids: Vec<u64> = (0..rng.below(max_len + 1))
            .map(|_| rng.below(spread) as u64)
            .collect();
        ids.sort_unstable();
        ids.dedup();
        ids
    }

    /// A random valid run over small ids and short keys.
    pub(crate) fn random_run(rng: &mut Rng, kind: u32) -> RunData {
        let ids = random_ids(rng, 12, 30);
        let removed = difference(&random_ids(rng, 5, 30), &ids);
        let mut entries: BTreeMap<Vec<u8>, Vec<u64>> = BTreeMap::new();
        if !ids.is_empty() {
            for _ in 0..rng.below(12) {
                let key: Vec<u8> = (0..rng.below(4))
                    .map(|_| b"ab\0\xff"[rng.below(4)])
                    .collect();
                let mut posted: Vec<u64> = (0..1 + rng.below(5))
                    .map(|_| ids[rng.below(ids.len())])
                    .collect();
                posted.sort_unstable();
                posted.dedup();
                entries.insert(key, posted);
            }
        }
        RunData {
            kind,
            removed,
            ids,
            entries: entries.into_iter().collect(),
        }
    }

    #[test]
    fn varints_round_trip_and_have_one_spelling() {
        let values = [
            0,
            1,
            127,
            128,
            300,
            16_383,
            16_384,
            u32::MAX as u64,
            1 << 56,
            (1 << 63) - 1,
            1 << 63,
            u64::MAX,
        ];
        for v in values {
            let mut out = vec![0xAA];
            put_varint(&mut out, v);
            assert_eq!(get_varint(&out, 1), Ok((v, out.len())), "{v}");
            assert!(out.len() <= 11);
            // Cut short.
            assert_eq!(
                get_varint(&out[..out.len() - 1], 1),
                Err(RunError::BadVarint)
            );
        }
        assert_eq!(get_varint(&[0x80, 0x00], 0), Err(RunError::BadVarint));
        assert_eq!(get_varint(&[0xFF, 0x80, 0x00], 0), Err(RunError::BadVarint));
        assert_eq!(get_varint(&[], 0), Err(RunError::BadVarint));
        assert_eq!(get_varint(&[1], usize::MAX), Err(RunError::BadVarint));
        let mut eleven = vec![0xFF; 10];
        eleven.push(0x01);
        assert_eq!(get_varint(&eleven, 0), Err(RunError::BadVarint));
        let mut too_big = vec![0xFF; 9];
        too_big.push(0x02);
        assert_eq!(get_varint(&too_big, 0), Err(RunError::BadVarint));
        let mut max = vec![0xFF; 9];
        max.push(0x01);
        assert_eq!(get_varint(&max, 0), Ok((u64::MAX, 10)));
    }

    #[test]
    fn id_lists_round_trip() {
        let lists: [&[u64]; 6] = [
            &[],
            &[0],
            &[u64::MAX],
            &[0, 1, 2, 3],
            &[5, 1000, 1001, 1 << 40, u64::MAX - 1, u64::MAX],
            &[127, 128, 255, 256],
        ];
        for ids in lists {
            let mut out = Vec::new();
            put_ids(&mut out, ids);
            assert_eq!(get_ids(&out, Section::Ids), Ok(ids.to_vec()));
        }
        let mut dense = Vec::new();
        put_ids(&mut dense, &[10, 11, 12, 13]);
        assert_eq!(dense, [10, 0, 0, 0], "a gap of one is a zero byte");
        // An id past u64::MAX.
        let mut over = Vec::new();
        put_varint(&mut over, u64::MAX);
        put_varint(&mut over, 0);
        assert_eq!(
            get_ids(&over, Section::Ids),
            Err(RunError::BadIds(Section::Ids))
        );
        let mut over = Vec::new();
        put_varint(&mut over, 5);
        put_varint(&mut over, u64::MAX - 5);
        assert_eq!(
            get_ids(&over, Section::Removed),
            Err(RunError::BadIds(Section::Removed))
        );
        let mut rng = Rng(11);
        for _ in 0..500 {
            let ids = random_ids(&mut rng, 40, 5000);
            let mut out = Vec::new();
            put_ids(&mut out, &ids);
            assert_eq!(get_ids(&out, Section::Ids).unwrap(), ids);
            // Any bytes decode to an ascending list or an error, never a panic.
            let noise: Vec<u8> = (0..rng.below(24)).map(|_| rng.next() as u8).collect();
            if let Ok(ids) = get_ids(&noise, Section::Ids) {
                assert!(is_ascending(&ids));
                let mut again = Vec::new();
                put_ids(&mut again, &ids);
                assert_eq!(again, noise, "one spelling per list");
            }
        }
    }

    #[test]
    fn set_operations_agree_with_sets() {
        use std::collections::BTreeSet;
        let mut rng = Rng(5);
        for _ in 0..1000 {
            let a = random_ids(&mut rng, 20, 40);
            let b = random_ids(&mut rng, 20, 40);
            let (sa, sb): (BTreeSet<u64>, BTreeSet<u64>) =
                (a.iter().copied().collect(), b.iter().copied().collect());
            let want = |it: Vec<u64>| it;
            assert_eq!(
                intersect(&a, &b),
                want(sa.intersection(&sb).copied().collect())
            );
            assert_eq!(union(&a, &b), want(sa.union(&sb).copied().collect()));
            assert_eq!(
                difference(&a, &b),
                want(sa.difference(&sb).copied().collect())
            );
            assert_eq!(is_subset(&a, &b), sa.is_subset(&sb));
        }
        assert!(is_subset(&[], &[]));
        assert!(is_ascending(&[]));
        assert!(!is_ascending(&[1, 1]));
        assert!(!is_ascending(&[2, 1]));
    }

    #[test]
    fn a_run_round_trips_and_has_one_encoding() {
        let empty = RunData::default();
        let bytes = encode_run(&empty).unwrap();
        assert_eq!(bytes.len(), HEADER_LEN);
        assert_eq!(parse_run(&bytes), Ok(empty));

        let data = RunData {
            kind: 7,
            removed: vec![2, 9],
            ids: vec![1, 3, 4],
            entries: vec![
                (b"".to_vec(), vec![4]),
                (b"a".to_vec(), vec![1, 3]),
                (b"a\0".to_vec(), vec![3]),
                (b"b".to_vec(), vec![1, 3, 4]),
            ],
        };
        let bytes = encode_run(&data).unwrap();
        assert_eq!(parse_run(&bytes), Ok(data.clone()));
        let header = parse_header(&bytes).unwrap();
        assert_eq!(header.kind, 7);
        assert_eq!(layout(&header).unwrap().file_len, bytes.len() as u64);

        let mut rng = Rng(21);
        for _ in 0..300 {
            let data = random_run(&mut rng, 3);
            let bytes = encode_run(&data).unwrap();
            let back = parse_run(&bytes).unwrap();
            assert_eq!(back, data);
            assert_eq!(encode_run(&back).unwrap(), bytes);
        }
    }

    #[test]
    fn the_encoder_refuses_data_out_of_order() {
        let ok = RunData {
            kind: 0,
            removed: vec![],
            ids: vec![1, 2],
            entries: vec![(b"a".to_vec(), vec![1])],
        };
        assert!(encode_run(&ok).is_ok());
        let mut bad = ok.clone();
        bad.ids = vec![2, 1];
        assert_eq!(encode_run(&bad), Err(RunError::NotSorted));
        let mut bad = ok.clone();
        bad.removed = vec![2];
        assert_eq!(encode_run(&bad), Err(RunError::BadMembership));
        let mut bad = ok.clone();
        bad.entries.push((b"a".to_vec(), vec![2]));
        assert_eq!(encode_run(&bad), Err(RunError::NotSorted));
        let mut bad = ok.clone();
        bad.entries[0].1 = vec![];
        assert_eq!(encode_run(&bad), Err(RunError::NotSorted));
        let mut bad = ok.clone();
        bad.entries[0].1 = vec![3];
        assert_eq!(encode_run(&bad), Err(RunError::BadMembership));
        let mut bad = ok;
        bad.entries[0].1 = vec![1, 1];
        assert_eq!(encode_run(&bad), Err(RunError::NotSorted));
    }

    #[test]
    fn the_table_is_searched_by_key() {
        let data = RunData {
            kind: 0,
            removed: vec![],
            ids: vec![1],
            entries: (0u32..200)
                .map(|i| (format!("k{:03}", i * 3).into_bytes(), vec![1]))
                .collect(),
        };
        let bytes = encode_run(&data).unwrap();
        let header = parse_header(&bytes).unwrap();
        let at = layout(&header).unwrap();
        let table = Table::parse(
            &header,
            section(&bytes, at.table_at, at.table_len).unwrap().to_vec(),
            section(&bytes, at.keys_at, header.keys_len)
                .unwrap()
                .to_vec(),
        )
        .unwrap();
        assert_eq!(table.len(), 200);
        assert!(!table.is_empty());
        for i in 0u32..600 {
            let key = format!("k{i:03}").into_bytes();
            let found = table.find(&key);
            if i % 3 == 0 {
                let at = found.unwrap();
                assert_eq!(at as u32, i / 3);
                assert_eq!(table.key(at), Some(&key[..]));
                assert_eq!(table.postings_range(at), Some((at as u64, 1)));
            } else {
                assert_eq!(found, None);
            }
        }
        assert_eq!(table.find(b""), None);
        assert_eq!(table.find(b"zzz"), None);
        assert_eq!(table.key(200), None);
        assert_eq!(table.postings_range(200), None);
    }

    /// Recomputes the four checksums of a damaged file, so that the damage reaches the
    /// structural checks.
    pub(crate) fn resum(bytes: &mut [u8]) {
        let mut raw = [0u8; HEADER_LEN];
        raw.copy_from_slice(&bytes[..HEADER_LEN]);
        let put = |raw: &mut [u8; HEADER_LEN], at: usize, v: u64| {
            raw[at..at + 8].copy_from_slice(&v.to_le_bytes());
        };
        let get = |raw: &[u8; HEADER_LEN], at: usize| u64_at(raw, at).unwrap();
        let (removed_len, ids_len) = (get(&raw, 40) as usize, get(&raw, 24) as usize);
        let table_len = (get(&raw, 48) as usize).saturating_mul(ENTRY_LEN);
        let (keys_len, postings_len) = (get(&raw, 56) as usize, get(&raw, 64) as usize);
        let mut at = HEADER_LEN;
        let mut part = |len: usize| -> Vec<u8> {
            let end = at.saturating_add(len).min(bytes.len());
            let slice = bytes[at.min(bytes.len())..end].to_vec();
            at = end;
            slice
        };
        let removed = part(removed_len);
        let ids = part(ids_len);
        let table = part(table_len);
        let keys = part(keys_len);
        let postings = part(postings_len);
        put(&mut raw, 72, fnv1a(&ids));
        put(&mut raw, 80, fnv1a(&removed));
        put(&mut raw, 88, fnv1a_more(fnv1a(&table), &keys));
        put(&mut raw, 96, fnv1a(&postings));
        let sum = fnv1a(&raw[..104]);
        put(&mut raw, 104, sum);
        bytes[..HEADER_LEN].copy_from_slice(&raw);
    }

    fn sample() -> Vec<u8> {
        encode_run(&RunData {
            kind: 1,
            removed: vec![7, 300],
            ids: vec![1, 2, 500],
            entries: vec![
                (b"abc".to_vec(), vec![1, 500]),
                (b"abd".to_vec(), vec![2]),
                (b"b".to_vec(), vec![1, 2, 500]),
            ],
        })
        .unwrap()
    }

    #[test]
    fn every_damaged_byte_is_noticed() {
        let good = sample();
        assert!(parse_run(&good).is_ok());
        for at in 0..good.len() {
            for bit in 0..8 {
                let mut bad = good.clone();
                bad[at] ^= 1 << bit;
                assert!(parse_run(&bad).is_err(), "byte {at} bit {bit}");
            }
        }
        for len in 0..good.len() {
            assert!(parse_run(&good[..len]).is_err(), "cut at {len}");
        }
        let mut longer = good.clone();
        longer.push(0);
        assert_eq!(parse_run(&longer), Err(RunError::BadLength));
        assert_eq!(parse_run(&[]), Err(RunError::Truncated));
        let mut magic = good.clone();
        magic[0] = b'X';
        assert_eq!(parse_run(&magic), Err(RunError::BadMagic));
        let mut version = good.clone();
        version[8] = 2;
        resum(&mut version);
        assert_eq!(parse_run(&version), Err(RunError::BadVersion));
        let mut sum = good.clone();
        sum[20] ^= 1;
        assert_eq!(parse_run(&sum), Err(RunError::BadHeaderSum));
    }

    /// Damage with the checksums made right again: the structure checks alone must
    /// refuse the file or read it as some other valid run. Never a panic, and a file
    /// that parses re-encodes to itself.
    #[test]
    fn damage_behind_valid_checksums_is_an_error_or_another_valid_run() {
        let good = sample();
        let mut rng = Rng(77);
        let (mut refused, mut accepted) = (0, 0);
        for _ in 0..20_000 {
            let mut bad = good.clone();
            for _ in 0..1 + rng.below(3) {
                let at = rng.below(bad.len());
                bad[at] = match rng.below(4) {
                    0 => 0,
                    1 => 0xFF,
                    2 => bad[at].wrapping_add(1),
                    _ => rng.next() as u8,
                };
            }
            if rng.below(8) == 0 {
                let cut = rng.below(bad.len() + 1);
                bad.truncate(cut.max(HEADER_LEN));
            }
            resum(&mut bad);
            match parse_run(&bad) {
                Ok(data) => {
                    accepted += 1;
                    assert_eq!(encode_run(&data).unwrap(), bad);
                }
                Err(_) => refused += 1,
            }
        }
        assert!(refused > 5000, "{refused}");
        assert!(accepted > 100, "{accepted}");
    }

    #[test]
    fn hostile_headers_are_refused_without_allocating() {
        let good = sample();
        // Each count and length in turn claims to be enormous.
        for field in [16usize, 24, 32, 40, 48, 56, 64] {
            for value in [u64::MAX, u64::MAX / 16, 1 << 62, 1 << 40, 1000] {
                let mut bad = good.clone();
                bad[field..field + 8].copy_from_slice(&value.to_le_bytes());
                let sum = fnv1a(&bad[..104]);
                bad[104..112].copy_from_slice(&sum.to_le_bytes());
                assert!(parse_run(&bad).is_err(), "field {field} = {value}");
            }
        }
        let header = Header {
            kind: 0,
            id_count: 0,
            ids_len: u64::MAX,
            removed_count: 0,
            removed_len: 1,
            key_count: 0,
            keys_len: 0,
            postings_len: 0,
            ids_sum: 0,
            removed_sum: 0,
            table_sum: 0,
            postings_sum: 0,
        };
        assert_eq!(layout(&header), Err(RunError::BadLength));
        let header = Header {
            key_count: u64::MAX / 8,
            ids_len: 0,
            ..header
        };
        assert_eq!(layout(&header), Err(RunError::BadLength));
    }

    /// What a stack of runs means, computed the slow way: per document, the newest run
    /// that mentions it decides.
    pub(crate) fn meaning(runs: &[RunData]) -> BTreeMap<u64, Vec<Vec<u8>>> {
        let mut docs: BTreeMap<u64, Vec<Vec<u8>>> = BTreeMap::new();
        for run in runs {
            for id in &run.removed {
                docs.remove(id);
            }
            for id in &run.ids {
                let keys = run
                    .entries
                    .iter()
                    .filter(|(_, posted)| posted.contains(id))
                    .map(|(key, _)| key.clone())
                    .collect();
                docs.insert(*id, keys);
            }
        }
        docs
    }

    #[test]
    fn a_merge_means_what_the_stack_means() {
        let mut rng = Rng(123);
        for _ in 0..400 {
            let runs: Vec<RunData> = (0..rng.below(5)).map(|_| random_run(&mut rng, 9)).collect();
            let merged = merge_runs(9, &runs).unwrap();
            assert!(merged.removed.is_empty());
            assert_eq!(meaning(std::slice::from_ref(&merged)), meaning(&runs));
            // Valid, and merging again changes nothing.
            let bytes = encode_run(&merged).unwrap();
            assert_eq!(parse_run(&bytes).unwrap(), merged);
            assert_eq!(
                merge_runs(9, std::slice::from_ref(&merged)).unwrap(),
                merged
            );
            // Merging in two steps gives the same file as merging at once.
            if runs.len() >= 2 {
                let cut = 1 + rng.below(runs.len() - 1);
                let lower = merge_runs(9, &runs[..cut]).unwrap();
                let mut stack = vec![lower];
                stack.extend_from_slice(&runs[cut..]);
                assert_eq!(merge_runs(9, &stack).unwrap(), merged);
            }
        }
        assert_eq!(merge_runs(0, &[]).unwrap(), RunData::default());
        assert_eq!(merge_runs(8, &[]).unwrap().kind, 8);
        let mixed = [random_run(&mut rng, 1), random_run(&mut rng, 2)];
        assert_eq!(merge_runs(1, &mixed), Err(RunError::KindMismatch));
        assert_eq!(merge_runs(2, &mixed[..1]), Err(RunError::KindMismatch));
    }

    #[test]
    fn a_builder_depends_only_on_the_final_state() {
        let mut a = RunBuilder::new(4);
        assert!(a.is_empty());
        a.post(b"x", 1);
        a.post(b"y", 1);
        a.post(b"x", 2);
        a.post(b"x", 2);
        a.remove(3);
        a.put(5);
        // Document 1 again, with other keys; document 2 removed; 3 comes back.
        a.put(1);
        a.post(b"z", 1);
        a.remove(2);
        a.post(b"y", 3);
        assert!(!a.is_empty());

        let mut b = RunBuilder::new(4);
        b.post(b"y", 3);
        b.put(5);
        b.remove(2);
        b.post(b"z", 1);
        assert_eq!(a.encode().unwrap(), b.encode().unwrap());
        assert_eq!(
            a.data(),
            RunData {
                kind: 4,
                removed: vec![2],
                ids: vec![1, 3, 5],
                entries: vec![(b"y".to_vec(), vec![3]), (b"z".to_vec(), vec![1])],
            }
        );
    }
}
