//! The index as bytes, and back.
//!
//! One file: a header, a table of sections, the sections. All integers are
//! little-endian and every row has a fixed width, so a reader can address a row
//! without parsing the ones before it.
//!
//! ```text
//!   0  magic       8 bytes  "EXOHIST1"
//!   8  version     u32      1
//!  12  parser_set  u32      the rules the rows were written with (model::PARSER_SET)
//!  16  extractor   u32      the symbol extractor's tag
//!  20  hash_len    u32      bytes of an object id: 20 or 32
//!  24  max_text    u64      max_text_bytes
//!  32  sections    u32      17
//!  36  reserved    u32      0
//!  40  per section: len u64, FNV-1a 64 of its bytes
//!      header_sum  u64      FNV-1a 64 of everything before it
//!      the sections, in order, with nothing between or after them
//! ```
//!
//! [`decode`] checks everything it can without the repository: the sums, every length,
//! every reference between rows, the order of every array, every code, and that unused
//! fields are zero. So a decoded index is safe to query and to extend, bytes that pass
//! are the only bytes for that index (`encode(decode(b)) == b`), and corrupt input is an
//! error, never a panic and never an allocation larger than the input.

use std::collections::HashSet;

use exo_git::{ChangeStatus, Oid};
use exo_text::run::fnv1a;

use crate::contrib::{AuthorKind, SIGNAL_GIT_AI_NOTE, signal_code};
use crate::model::{
    AttrRow, ChangeRow, CommitRow, ContribRow, Index, NoteRows, PARSER_SET, Strings, SymKey, Touch,
    TouchRow,
};

pub const MAGIC: &[u8; 8] = b"EXOHIST1";
pub const FORMAT_VERSION: u32 = 1;
const SECTIONS: usize = 17;
const HEADER_FIXED: usize = 40;

/// Why bytes are not an index.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum CodecError {
    /// Shorter than its header says, or longer.
    Length,
    Magic,
    /// A format version this code does not read.
    Version(u32),
    /// Written with other rules ([`PARSER_SET`]): build the index again.
    ParserSet(u32),
    /// A section's bytes do not match their sum.
    Checksum(usize),
    /// A value that no index holds; the text says which.
    Value(&'static str),
    /// The index holds object ids of two lengths, or more rows than the format counts.
    Unencodable(&'static str),
}

impl core::fmt::Display for CodecError {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        match self {
            CodecError::Length => f.write_str("history index: wrong length"),
            CodecError::Magic => f.write_str("history index: not a history index"),
            CodecError::Version(v) => write!(f, "history index: format version {v}"),
            CodecError::ParserSet(v) => write!(f, "history index: written with parser set {v}"),
            CodecError::Checksum(s) => write!(f, "history index: section {s} is damaged"),
            CodecError::Value(what) => write!(f, "history index: {what}"),
            CodecError::Unencodable(what) => write!(f, "history index: {what}"),
        }
    }
}

type Result<T> = core::result::Result<T, CodecError>;

fn bad<T>(what: &'static str) -> Result<T> {
    Err(CodecError::Value(what))
}

// ---------------------------------------------------------------------------
// Writing
// ---------------------------------------------------------------------------

fn put_u32(out: &mut Vec<u8>, value: u32) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn put_u64(out: &mut Vec<u8>, value: u64) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn put_oid(out: &mut Vec<u8>, oid: Option<&Oid>, hash_len: usize) -> Result<()> {
    match oid {
        Some(oid) => {
            if oid.as_bytes().len() != hash_len {
                return Err(CodecError::Unencodable("object ids of two lengths"));
            }
            out.extend_from_slice(oid.as_bytes());
        }
        None => {
            for _ in 0..hash_len {
                out.push(0);
            }
        }
    }
    Ok(())
}

fn put_u32s(out: &mut Vec<u8>, values: &[u32]) {
    for value in values {
        put_u32(out, *value);
    }
}

fn status_code(status: ChangeStatus) -> u8 {
    match status {
        ChangeStatus::Added => 0,
        ChangeStatus::Modified => 1,
        ChangeStatus::Deleted => 2,
        ChangeStatus::TypeChanged => 3,
    }
}

fn status_from(code: u8) -> Option<ChangeStatus> {
    match code {
        0 => Some(ChangeStatus::Added),
        1 => Some(ChangeStatus::Modified),
        2 => Some(ChangeStatus::Deleted),
        3 => Some(ChangeStatus::TypeChanged),
        _ => None,
    }
}

fn put_contribs(out: &mut Vec<u8>, rows: &[ContribRow]) {
    for row in rows {
        put_u32(out, row.commit);
        put_u32(out, row.ord);
        out.push(row.kind.code());
        out.push(row.signal);
        out.push(row.tier);
        let mut present = 0u8;
        let fields = [row.name, row.email, row.tool, row.model];
        for i in 0..fields.len() {
            if fields[i].is_some() {
                present |= 1 << i;
            }
        }
        out.push(present);
        for field in fields {
            put_u32(out, field.unwrap_or(0));
        }
    }
}

/// The object id length of an index: that of its first commit, 20 for an empty one.
fn hash_len_of(index: &Index) -> usize {
    match index.commits.first() {
        Some(row) => row.oid.as_bytes().len(),
        None => 20,
    }
}

/// The bytes of an index. The same index always gives the same bytes.
pub fn encode(index: &Index) -> Result<Vec<u8>> {
    let h = hash_len_of(index);
    let mut sections: Vec<Vec<u8>> = Vec::with_capacity(SECTIONS);

    let mut ends = Vec::new();
    put_u32s(&mut ends, &index.strings.ends);
    sections.push(ends);
    sections.push(index.strings.bytes.clone());

    let mut commits = Vec::new();
    for row in &index.commits {
        put_oid(&mut commits, Some(&row.oid), h)?;
        put_u32(&mut commits, row.parents_end);
        put_u32(&mut commits, row.author_name);
        put_u32(&mut commits, row.author_email);
        put_u64(&mut commits, row.author_time as u64);
        put_u32(&mut commits, row.committer_name);
        put_u32(&mut commits, row.committer_email);
        put_u64(&mut commits, row.commit_time as u64);
        put_u32(&mut commits, row.subject);
    }
    sections.push(commits);

    let mut parents = Vec::new();
    for parent in &index.parents {
        put_oid(&mut parents, Some(parent), h)?;
    }
    sections.push(parents);

    let mut by_oid = Vec::new();
    put_u32s(&mut by_oid, &index.by_oid);
    sections.push(by_oid);

    let mut chain = Vec::new();
    put_u32s(&mut chain, &index.chain);
    sections.push(chain);

    let mut changes = Vec::new();
    for row in &index.changes {
        put_u32(&mut changes, row.commit);
        put_u32(&mut changes, row.path);
        changes.push(status_code(row.status));
        let mut flags = 0u8;
        if row.old.is_some() {
            flags |= 1;
        }
        if row.new.is_some() {
            flags |= 2;
        }
        if row.lines.is_some() {
            flags |= 4;
        }
        changes.push(flags);
        put_oid(&mut changes, row.old.as_ref(), h)?;
        put_oid(&mut changes, row.new.as_ref(), h)?;
        let (added, deleted) = row.lines.unwrap_or((0, 0));
        put_u64(&mut changes, added);
        put_u64(&mut changes, deleted);
    }
    sections.push(changes);

    let mut symkeys = Vec::new();
    for key in &index.symkeys {
        put_u32(&mut symkeys, key.path);
        put_u32(&mut symkeys, key.qname);
        put_u32(&mut symkeys, key.kind);
    }
    sections.push(symkeys);

    let mut sorted = Vec::new();
    put_u32s(&mut sorted, &index.symkeys_sorted);
    sections.push(sorted);

    let mut touches = Vec::new();
    for row in &index.touches {
        put_u32(&mut touches, row.commit);
        put_u32(&mut touches, row.key);
        touches.push(row.touch.code());
    }
    sections.push(touches);

    let mut contribs = Vec::new();
    put_contribs(&mut contribs, &index.contribs);
    sections.push(contribs);

    let mut skipped = Vec::new();
    put_u32s(&mut skipped, &index.skipped);
    sections.push(skipped);

    let mut meta = Vec::new();
    let mut flags = 0u8;
    if index.notes.head.is_some() {
        flags |= 1;
    }
    if index.notes.skipped.is_some() {
        flags |= 2;
    }
    meta.push(flags);
    put_oid(&mut meta, index.notes.head.as_ref(), h)?;
    put_oid(&mut meta, index.notes.skipped.as_ref(), h)?;
    sections.push(meta);

    let mut note_ends = Vec::new();
    put_u32s(&mut note_ends, &index.notes.strings.ends);
    sections.push(note_ends);
    sections.push(index.notes.strings.bytes.clone());

    let mut note_contribs = Vec::new();
    put_contribs(&mut note_contribs, &index.notes.contribs);
    sections.push(note_contribs);

    let mut attrs = Vec::new();
    for row in &index.notes.attrs {
        put_u32(&mut attrs, row.commit);
        put_u32(&mut attrs, row.path);
        put_u32(&mut attrs, row.start_line);
        put_u32(&mut attrs, row.end_line);
        put_u32(&mut attrs, row.contrib_ord);
    }
    sections.push(attrs);

    let mut out = Vec::new();
    out.extend_from_slice(MAGIC);
    put_u32(&mut out, FORMAT_VERSION);
    put_u32(&mut out, PARSER_SET);
    put_u32(&mut out, index.extractor);
    put_u32(&mut out, h as u32);
    put_u64(&mut out, index.max_text_bytes);
    put_u32(&mut out, SECTIONS as u32);
    put_u32(&mut out, 0);
    for section in &sections {
        put_u64(&mut out, section.len() as u64);
        put_u64(&mut out, fnv1a(section));
    }
    let sum = fnv1a(&out);
    put_u64(&mut out, sum);
    for section in &sections {
        out.extend_from_slice(section);
    }
    Ok(out)
}

// ---------------------------------------------------------------------------
// Reading
// ---------------------------------------------------------------------------

/// A cursor over one section's bytes. Every read is checked.
struct Reader<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl<'a> Reader<'a> {
    fn new(bytes: &'a [u8]) -> Reader<'a> {
        Reader { bytes, at: 0 }
    }

    fn take(&mut self, n: usize) -> Result<&'a [u8]> {
        let end = match self.at.checked_add(n) {
            Some(end) => end,
            None => return Err(CodecError::Length),
        };
        match self.bytes.get(self.at..end) {
            Some(slice) => {
                self.at = end;
                Ok(slice)
            }
            None => Err(CodecError::Length),
        }
    }

    fn u8(&mut self) -> Result<u8> {
        let slice = self.take(1)?;
        Ok(slice[0])
    }

    fn u32(&mut self) -> Result<u32> {
        let slice = self.take(4)?;
        let mut raw = [0u8; 4];
        raw.copy_from_slice(slice);
        Ok(u32::from_le_bytes(raw))
    }

    fn u64(&mut self) -> Result<u64> {
        let slice = self.take(8)?;
        let mut raw = [0u8; 8];
        raw.copy_from_slice(slice);
        Ok(u64::from_le_bytes(raw))
    }

    fn oid(&mut self, hash_len: usize) -> Result<Oid> {
        match Oid::from_bytes(self.take(hash_len)?) {
            Some(oid) => Ok(oid),
            None => bad("an object id of the wrong length"),
        }
    }

    /// An id that is there when `present`, and all zero bytes when not.
    fn opt_oid(&mut self, hash_len: usize, present: bool) -> Result<Option<Oid>> {
        let slice = self.take(hash_len)?;
        if present {
            return match Oid::from_bytes(slice) {
                Some(oid) => Ok(Some(oid)),
                None => bad("an object id of the wrong length"),
            };
        }
        for b in slice {
            if *b != 0 {
                return bad("bytes in an absent object id");
            }
        }
        Ok(None)
    }
}

/// How many rows of `width` bytes a section holds; it must hold only whole rows.
fn rows(section: &[u8], width: usize) -> Result<usize> {
    if width == 0 || section.len() % width != 0 {
        return bad("a section that is not whole rows");
    }
    Ok(section.len() / width)
}

fn read_u32s(section: &[u8]) -> Result<Vec<u32>> {
    let n = rows(section, 4)?;
    let mut reader = Reader::new(section);
    let mut out = Vec::with_capacity(n);
    for _ in 0..n {
        out.push(reader.u32()?);
    }
    Ok(out)
}

/// A string pool: offsets that rise to the end of the bytes, UTF-8 between them, and no
/// string twice.
fn read_strings(ends: &[u8], bytes: &[u8]) -> Result<Strings> {
    let ends = read_u32s(ends)?;
    if bytes.len() > u32::MAX as usize {
        return bad("a string pool over 4 GiB");
    }
    let mut seen: HashSet<&str> = HashSet::with_capacity(ends.len());
    let mut start = 0usize;
    for end in &ends {
        let end = *end as usize;
        if end < start {
            return bad("string offsets that run backwards");
        }
        let slice = match bytes.get(start..end) {
            Some(slice) => slice,
            None => return bad("a string past the end of its pool"),
        };
        let text = match core::str::from_utf8(slice) {
            Ok(text) => text,
            Err(_) => return bad("a string that is not UTF-8"),
        };
        if !seen.insert(text) {
            return bad("a string stored twice");
        }
        start = end;
    }
    if start != bytes.len() {
        return bad("bytes after the last string");
    }
    Ok(Strings {
        bytes: bytes.to_vec(),
        ends,
    })
}

fn opt_id(present: bool, id: u32, strings: usize) -> Result<Option<u32>> {
    if present {
        if (id as usize) < strings {
            Ok(Some(id))
        } else {
            bad("a string id out of range")
        }
    } else if id == 0 {
        Ok(None)
    } else {
        bad("a value in an absent field")
    }
}

/// `contrib` rows: by (commit, ord), `ord` counting on from `base_of(commit)`.
fn read_contribs(
    section: &[u8],
    commits: usize,
    strings: usize,
    from_notes: bool,
    trailers: &[ContribRow],
) -> Result<Vec<ContribRow>> {
    let n = rows(section, 28)?;
    let note_signal = signal_code(SIGNAL_GIT_AI_NOTE).unwrap_or(u8::MAX);
    let mut reader = Reader::new(section);
    let mut out: Vec<ContribRow> = Vec::with_capacity(n);
    for _ in 0..n {
        let commit = reader.u32()?;
        let ord = reader.u32()?;
        let kind = match AuthorKind::from_code(reader.u8()?) {
            Some(kind) => kind,
            None => return bad("an author kind that does not exist"),
        };
        let signal = reader.u8()?;
        let tier = reader.u8()?;
        let present = reader.u8()?;
        if (commit as usize) >= commits {
            return bad("a contrib row of a commit that does not exist");
        }
        if crate::contrib::signal_from_code(signal).is_none()
            || (signal == note_signal) != from_notes
        {
            return bad("a signal in the wrong place");
        }
        if !(1..=3).contains(&tier) || present > 15 {
            return bad("a tier or a flag that does not exist");
        }
        let name = opt_id(present & 1 != 0, reader.u32()?, strings)?;
        let email = opt_id(present & 2 != 0, reader.u32()?, strings)?;
        let tool = opt_id(present & 4 != 0, reader.u32()?, strings)?;
        let model = opt_id(present & 8 != 0, reader.u32()?, strings)?;
        let expected = match out.last() {
            Some(last) => {
                if last.commit > commit {
                    return bad("contrib rows out of order");
                }
                if last.commit == commit {
                    last.ord.checked_add(1)
                } else {
                    None
                }
            }
            None => None,
        };
        let expected = match expected {
            Some(next) => next,
            // The first row of a commit: note rows follow its trailer rows.
            None => {
                if from_notes {
                    let (start, end) = crate::model::commit_range(trailers, commit, contrib_commit);
                    (end - start) as u32
                } else {
                    0
                }
            }
        };
        if ord != expected {
            return bad("contrib rows that do not count up");
        }
        out.push(ContribRow {
            commit,
            ord,
            kind,
            name,
            email,
            tool,
            model,
            signal,
            tier,
        });
    }
    Ok(out)
}

fn contrib_commit(row: &ContribRow) -> u32 {
    row.commit
}

fn check_permutation(what: &'static str, ids: &[u32], n: usize) -> Result<()> {
    if ids.len() != n {
        return bad(what);
    }
    for id in ids {
        if (*id as usize) >= n {
            return bad(what);
        }
    }
    Ok(())
}

/// Reads an index back, checking all of it.
pub fn decode(bytes: &[u8]) -> Result<Index> {
    let mut header = Reader::new(bytes);
    if header.take(8)? != MAGIC {
        return Err(CodecError::Magic);
    }
    let version = header.u32()?;
    if version != FORMAT_VERSION {
        return Err(CodecError::Version(version));
    }
    let parser_set = header.u32()?;
    if parser_set != PARSER_SET {
        return Err(CodecError::ParserSet(parser_set));
    }
    let extractor = header.u32()?;
    let h = header.u32()? as usize;
    if h != 20 && h != 32 {
        return bad("an object id length that is not 20 or 32");
    }
    let max_text_bytes = header.u64()?;
    if header.u32()? as usize != SECTIONS || header.u32()? != 0 {
        return bad("a header this version does not write");
    }
    let mut table: Vec<(usize, u64)> = Vec::with_capacity(SECTIONS);
    let header_len = HEADER_FIXED + SECTIONS * 16 + 8;
    let mut total = header_len;
    for _ in 0..SECTIONS {
        let len = match usize::try_from(header.u64()?) {
            Ok(len) => len,
            Err(_) => return Err(CodecError::Length),
        };
        let sum = header.u64()?;
        total = match total.checked_add(len) {
            Some(total) => total,
            None => return Err(CodecError::Length),
        };
        table.push((len, sum));
    }
    let summed = header.at;
    let header_sum = header.u64()?;
    if fnv1a(bytes.get(..summed).unwrap_or(&[])) != header_sum {
        return Err(CodecError::Checksum(SECTIONS));
    }
    // The header's lengths must add up to the input before any section is read, so
    // nothing below allocates more than the input holds.
    if total != bytes.len() {
        return Err(CodecError::Length);
    }
    let mut sections: Vec<&[u8]> = Vec::with_capacity(SECTIONS);
    for i in 0..SECTIONS {
        let section = header.take(table[i].0)?;
        if fnv1a(section) != table[i].1 {
            return Err(CodecError::Checksum(i));
        }
        sections.push(section);
    }

    let strings = read_strings(sections[0], sections[1])?;
    let n_strings = strings.len();

    // commits and parents
    let commit_width = h + 4 * 6 + 16;
    let n_commits = rows(sections[2], commit_width)?;
    let n_parents = rows(sections[3], h)?;
    let mut reader = Reader::new(sections[2]);
    let mut commits: Vec<CommitRow> = Vec::with_capacity(n_commits);
    let mut parents_end = 0u32;
    for _ in 0..n_commits {
        let row = CommitRow {
            oid: reader.oid(h)?,
            parents_end: reader.u32()?,
            author_name: reader.u32()?,
            author_email: reader.u32()?,
            author_time: reader.u64()? as i64,
            committer_name: reader.u32()?,
            committer_email: reader.u32()?,
            commit_time: reader.u64()? as i64,
            subject: reader.u32()?,
        };
        if row.parents_end < parents_end || row.parents_end as usize > n_parents {
            return bad("parent offsets that run backwards or past the end");
        }
        parents_end = row.parents_end;
        for id in [
            row.author_name,
            row.author_email,
            row.committer_name,
            row.committer_email,
            row.subject,
        ] {
            if (id as usize) >= n_strings {
                return bad("a string id out of range");
            }
        }
        commits.push(row);
    }
    if parents_end as usize != n_parents {
        return bad("parents that belong to no commit");
    }
    let mut reader = Reader::new(sections[3]);
    let mut parents: Vec<Oid> = Vec::with_capacity(n_parents);
    for _ in 0..n_parents {
        parents.push(reader.oid(h)?);
    }

    // by_oid: every commit once, ids strictly ascending
    let by_oid = read_u32s(sections[4])?;
    check_permutation(
        "an id lookup that is not one entry per commit",
        &by_oid,
        n_commits,
    )?;
    for i in 1..by_oid.len() {
        if commits[by_oid[i - 1] as usize].oid >= commits[by_oid[i] as usize].oid {
            return bad("an id lookup out of order, or a commit stored twice");
        }
    }

    let mut index = Index {
        max_text_bytes,
        extractor,
        strings,
        commits,
        parents,
        by_oid,
        chain: Vec::new(),
        changes: Vec::new(),
        symkeys: Vec::new(),
        symkeys_sorted: Vec::new(),
        touches: Vec::new(),
        contribs: Vec::new(),
        skipped: Vec::new(),
        notes: NoteRows::default(),
    };

    // chain: each commit's first parent is the commit before it
    let chain = read_u32s(sections[5])?;
    for i in 0..chain.len() {
        if (chain[i] as usize) >= n_commits {
            return bad("a chain entry that is no commit");
        }
        let first_parent = index.parents_of(chain[i]).first();
        if i == 0 {
            // The oldest chain commit is a root, or its first parent is not held.
            if let Some(parent) = first_parent {
                if index.commit_seq(parent).is_some() {
                    return bad("a chain that does not start at its oldest commit");
                }
            }
        } else if first_parent != Some(&index.commits[chain[i - 1] as usize].oid) {
            return bad("a chain that does not follow first parents");
        }
    }
    if chain.is_empty() != index.commits.is_empty() {
        return bad("commits without a chain, or a chain without commits");
    }
    index.chain = chain;

    // changes: by (commit, path), each status with the sides it has
    let change_width = 4 + 4 + 2 + 2 * h + 16;
    let n_changes = rows(sections[6], change_width)?;
    let mut reader = Reader::new(sections[6]);
    let mut changes: Vec<ChangeRow> = Vec::with_capacity(n_changes);
    for _ in 0..n_changes {
        let commit = reader.u32()?;
        let path = reader.u32()?;
        let status = match status_from(reader.u8()?) {
            Some(status) => status,
            None => return bad("a change status that does not exist"),
        };
        let flags = reader.u8()?;
        if flags > 7 {
            return bad("a change flag that does not exist");
        }
        let old = reader.opt_oid(h, flags & 1 != 0)?;
        let new = reader.opt_oid(h, flags & 2 != 0)?;
        let added = reader.u64()?;
        let deleted = reader.u64()?;
        let lines = if flags & 4 != 0 {
            Some((added, deleted))
        } else if added == 0 && deleted == 0 {
            None
        } else {
            return bad("line counts in a change that has none");
        };
        if (commit as usize) >= n_commits || (path as usize) >= n_strings {
            return bad("a change of a commit or a path that does not exist");
        }
        let sides_fit = match status {
            ChangeStatus::Added => old.is_none() && new.is_some(),
            ChangeStatus::Deleted => old.is_some() && new.is_none(),
            ChangeStatus::Modified | ChangeStatus::TypeChanged => old.is_some() && new.is_some(),
        };
        if !sides_fit {
            return bad("a change whose sides do not fit its status");
        }
        if let Some(last) = changes.last() {
            let in_order = last.commit < commit
                || (last.commit == commit
                    && index.strings.get(last.path) < index.strings.get(path));
            if !in_order {
                return bad("change rows out of order");
            }
        }
        changes.push(ChangeRow {
            commit,
            path,
            status,
            old,
            new,
            lines,
        });
    }
    index.changes = changes;

    // symkeys and their sorted lookup
    let n_keys = rows(sections[7], 12)?;
    let mut reader = Reader::new(sections[7]);
    let mut symkeys: Vec<SymKey> = Vec::with_capacity(n_keys);
    for _ in 0..n_keys {
        let key = SymKey {
            path: reader.u32()?,
            qname: reader.u32()?,
            kind: reader.u32()?,
        };
        for id in [key.path, key.qname, key.kind] {
            if (id as usize) >= n_strings {
                return bad("a string id out of range");
            }
        }
        symkeys.push(key);
    }
    index.symkeys = symkeys;
    let sorted = read_u32s(sections[8])?;
    check_permutation(
        "a symbol lookup that is not one entry per key",
        &sorted,
        n_keys,
    )?;
    for i in 1..sorted.len() {
        let a = &index.symkeys[sorted[i - 1] as usize];
        let b = &index.symkeys[sorted[i] as usize];
        if index.cmp_symkeys(a, b) != core::cmp::Ordering::Less {
            return bad("a symbol lookup out of order, or a symbol key stored twice");
        }
    }
    index.symkeys_sorted = sorted;

    // touches: by (commit, key); keys are numbered by first touch; the path changed
    let n_touches = rows(sections[9], 9)?;
    let mut reader = Reader::new(sections[9]);
    let mut touches: Vec<TouchRow> = Vec::with_capacity(n_touches);
    let mut next_new_key = 0u32;
    for _ in 0..n_touches {
        let commit = reader.u32()?;
        let key = reader.u32()?;
        let touch = match Touch::from_code(reader.u8()?) {
            Some(touch) => touch,
            None => return bad("a touch that does not exist"),
        };
        if (commit as usize) >= n_commits || (key as usize) >= n_keys {
            return bad("a touch of a commit or a symbol that does not exist");
        }
        if let Some(last) = touches.last() {
            if !(last.commit < commit || (last.commit == commit && last.key < key)) {
                return bad("touch rows out of order");
            }
        }
        if key == next_new_key {
            next_new_key += 1;
        } else if key > next_new_key {
            return bad("symbol keys that are not numbered by first touch");
        }
        let path = index.strings.get(index.symkeys[key as usize].path);
        if index.change_at(commit, path).is_none() {
            return bad("a touch in a path the commit did not change");
        }
        touches.push(TouchRow { commit, key, touch });
    }
    if next_new_key as usize != n_keys {
        return bad("a symbol key no commit touched");
    }
    index.touches = touches;

    index.contribs = read_contribs(sections[10], n_commits, n_strings, false, &[])?;

    let skipped = read_u32s(sections[11])?;
    for i in 0..skipped.len() {
        if (skipped[i] as usize) >= n_commits || (i > 0 && skipped[i - 1] >= skipped[i]) {
            return bad("skipped commits out of order or out of range");
        }
    }
    index.skipped = skipped;

    // notes
    if sections[12].len() != 1 + 2 * h {
        return bad("a notes header of the wrong length");
    }
    let mut reader = Reader::new(sections[12]);
    let flags = reader.u8()?;
    if flags > 2 {
        // Rows describe a notes commit, or it was skipped: never both.
        return bad("a notes flag that does not exist");
    }
    let head = reader.opt_oid(h, flags & 1 != 0)?;
    let skipped_notes = reader.opt_oid(h, flags & 2 != 0)?;
    let note_strings = read_strings(sections[13], sections[14])?;
    let note_contribs = read_contribs(
        sections[15],
        n_commits,
        note_strings.len(),
        true,
        &index.contribs,
    )?;
    let n_attrs = rows(sections[16], 20)?;
    let mut reader = Reader::new(sections[16]);
    let mut attrs: Vec<AttrRow> = Vec::with_capacity(n_attrs);
    for _ in 0..n_attrs {
        let row = AttrRow {
            commit: reader.u32()?,
            path: reader.u32()?,
            start_line: reader.u32()?,
            end_line: reader.u32()?,
            contrib_ord: reader.u32()?,
        };
        if (row.commit as usize) >= n_commits || (row.path as usize) >= note_strings.len() {
            return bad("an attr row of a commit or a path that does not exist");
        }
        if row.start_line == 0 || row.start_line > row.end_line {
            return bad("an attr row that is not a line range");
        }
        if let Some(last) = attrs.last() {
            let order = last
                .commit
                .cmp(&row.commit)
                .then(note_strings.get(last.path).cmp(note_strings.get(row.path)))
                .then(last.start_line.cmp(&row.start_line));
            if order != core::cmp::Ordering::Less {
                return bad("attr rows out of order");
            }
        }
        let (start, end) = crate::model::commit_range(&note_contribs, row.commit, contrib_commit);
        let mut found = false;
        for contrib in &note_contribs[start..end] {
            if contrib.ord == row.contrib_ord {
                found = true;
            }
        }
        if !found {
            return bad("an attr row of a contributor that does not exist");
        }
        attrs.push(row);
    }
    if head.is_none() && (!note_contribs.is_empty() || !note_strings.is_empty()) {
        return bad("note rows without the notes commit they describe");
    }
    index.notes = NoteRows {
        head,
        skipped: skipped_notes,
        strings: note_strings,
        contribs: note_contribs,
        attrs,
    };
    Ok(index)
}
