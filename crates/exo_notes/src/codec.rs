//! The index as bytes, and back.
//!
//! All integers little-endian, no padding. There is exactly one file for an index:
//! `encode(decode(b)) == b` whenever `decode(b)` is `Ok`.
//!
//! ```text
//! header (64 bytes)
//!   0  magic     8 bytes  "EXONOTE1"
//!   8  version   u32      1
//!  12  counts    11 x u32 strings, text bytes, vaults, notes, obs, rels, links,
//!                         authors, writes, reads, oversize
//!  56  body_sum  u64      FNV-1a 64 of every byte after the header
//! header_sum     u64      FNV-1a 64 of the 64 bytes before it
//! string ends    strings x u32: where each string ends in the text
//! text           the strings concatenated, in ascending byte order, UTF-8
//! vaults         36 bytes a row    notes    61    obs     46    rels  33
//! links          33                authors  34    writes  32    reads 25
//! oversize       8
//! ```
//!
//! The columns of a row are in the order of the fields of its type in `rows.rs`. A
//! flag is one byte, 0 or 1. The length of the file is exactly what the counts give,
//! and that is checked before anything is allocated, so no allocation is larger than
//! the input. Then both checksums, then every rule of [`Index::seal`].

use exo_text::run::fnv1a;

use crate::rows::{
    AuthorRow, Index, LinkRow, NoteRow, ObsRow, OversizeRow, Parts, ReadRow, RelRow, VaultRow,
    WriteRow,
};
use crate::strings::Strings;

pub const MAGIC: [u8; 8] = *b"EXONOTE1";
pub const VERSION: u32 = 1;
/// The bytes before `header_sum`.
const HEAD: usize = 64;
/// The header with its checksum.
pub const HEADER_LEN: usize = HEAD + 8;

const VAULT_LEN: usize = 36;
const NOTE_LEN: usize = 61;
const OBS_LEN: usize = 46;
const REL_LEN: usize = 33;
const LINK_LEN: usize = 33;
const AUTHOR_LEN: usize = 34;
const WRITE_LEN: usize = 32;
const READ_LEN: usize = 25;
const OVERSIZE_LEN: usize = 8;

/// Why bytes are not an index.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum DecodeError {
    /// Shorter than a header.
    Short,
    BadMagic,
    BadVersion(u32),
    /// A checksum does not match: the header's, or the body's.
    BadChecksum,
    /// The length is not the one the header's counts give.
    BadLength,
    /// The text of the string table is not UTF-8, or the table breaks its rules.
    BadStrings,
    /// A flag byte that is neither 0 nor 1.
    BadFlag,
    /// The rows break a rule; the text says which.
    BadRows(String),
}

fn put_u32(out: &mut Vec<u8>, v: u32) {
    out.extend_from_slice(&v.to_le_bytes());
}

fn put_u64(out: &mut Vec<u8>, v: u64) {
    out.extend_from_slice(&v.to_le_bytes());
}

fn put_flag(out: &mut Vec<u8>, v: bool) {
    out.push(if v { 1 } else { 0 });
}

/// The file of an index.
pub fn encode(index: &Index) -> Vec<u8> {
    let p = index.parts();
    let s = &p.strings;
    let mut body: Vec<u8> = Vec::new();
    for end in s.ends() {
        put_u32(&mut body, *end);
    }
    body.extend_from_slice(s.text().as_bytes());
    for v in &p.vaults {
        put_u32(&mut body, v.name);
        put_u64(&mut body, v.rejected_authors);
        put_u64(&mut body, v.ignored_writes);
        put_u64(&mut body, v.unreadable);
        put_u64(&mut body, v.skipped);
    }
    for n in &p.notes {
        put_u32(&mut body, n.vault);
        put_u32(&mut body, n.path);
        put_u32(&mut body, n.title);
        put_u32(&mut body, n.type_);
        body.push(n.layer);
        put_u32(&mut body, n.author);
        body.extend_from_slice(&n.checksum);
        put_u32(&mut body, n.lines);
        put_u32(&mut body, n.front);
    }
    for o in &p.obs {
        put_u32(&mut body, o.note);
        put_u32(&mut body, o.line);
        put_u32(&mut body, o.line_id);
        put_u32(&mut body, o.category);
        body.push(o.provenance);
        put_u32(&mut body, o.author);
        put_u32(&mut body, o.by_date);
        put_u32(&mut body, o.obs_date);
        put_u32(&mut body, o.valid_from);
        put_u32(&mut body, o.valid_to);
        put_u32(&mut body, o.write);
        put_u32(&mut body, o.unsourced);
        put_flag(&mut body, o.has_evidence);
    }
    for r in &p.rels {
        put_u32(&mut body, r.note);
        put_u32(&mut body, r.line);
        put_u32(&mut body, r.ord);
        put_u32(&mut body, r.type_);
        put_u32(&mut body, r.target);
        put_u32(&mut body, r.to_note);
        put_u32(&mut body, r.to_line_id);
        put_u32(&mut body, r.at);
        put_flag(&mut body, r.line_found);
    }
    for l in &p.links {
        put_u32(&mut body, l.note);
        put_u32(&mut body, l.line);
        put_u32(&mut body, l.ord);
        put_u32(&mut body, l.repo);
        put_flag(&mut body, l.repo_known);
        put_u32(&mut body, l.path);
        put_u32(&mut body, l.fragment);
        put_u32(&mut body, l.commit);
        put_u32(&mut body, l.raw);
    }
    for a in &p.authors {
        put_u32(&mut body, a.vault);
        put_u32(&mut body, a.id);
        body.push(a.shadow);
        body.push(a.kind);
        put_u32(&mut body, a.actor);
        put_u32(&mut body, a.chain);
        put_u32(&mut body, a.owners);
        body.push(a.identity_trust);
        put_u32(&mut body, a.model);
        body.push(a.model_trust);
        put_u32(&mut body, a.harness);
        body.push(a.harness_trust);
        body.push(a.origin);
    }
    for w in &p.writes {
        put_u32(&mut body, w.vault);
        put_u32(&mut body, w.id);
        put_u32(&mut body, w.author_id);
        put_u32(&mut body, w.session);
        put_u64(&mut body, w.time as u64);
        put_u32(&mut body, w.note_path);
        put_u32(&mut body, w.n_lines);
    }
    for r in &p.reads {
        put_u32(&mut body, r.write);
        put_u64(&mut body, r.ord);
        body.push(r.kind);
        put_u32(&mut body, r.target);
        put_u32(&mut body, r.pin);
        put_u32(&mut body, r.note_vault);
    }
    for o in &p.oversize {
        put_u32(&mut body, o.vault);
        put_u32(&mut body, o.path);
    }

    let mut out: Vec<u8> = Vec::with_capacity(HEADER_LEN + body.len());
    out.extend_from_slice(&MAGIC);
    put_u32(&mut out, VERSION);
    // [`Index::seal`] keeps every count below `u32::MAX`.
    put_u32(&mut out, s.len() as u32);
    put_u32(&mut out, s.text().len() as u32);
    put_u32(&mut out, p.vaults.len() as u32);
    put_u32(&mut out, p.notes.len() as u32);
    put_u32(&mut out, p.obs.len() as u32);
    put_u32(&mut out, p.rels.len() as u32);
    put_u32(&mut out, p.links.len() as u32);
    put_u32(&mut out, p.authors.len() as u32);
    put_u32(&mut out, p.writes.len() as u32);
    put_u32(&mut out, p.reads.len() as u32);
    put_u32(&mut out, p.oversize.len() as u32);
    put_u64(&mut out, fnv1a(&body));
    let sum = fnv1a(&out);
    put_u64(&mut out, sum);
    out.extend_from_slice(&body);
    out
}

/// A cursor over bytes whose length was checked beforehand; a read past the end is
/// still an error and never a panic.
struct Reader<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl<'a> Reader<'a> {
    fn take(&mut self, n: usize) -> Result<&'a [u8], DecodeError> {
        let end = match self.at.checked_add(n) {
            Some(end) => end,
            None => return Err(DecodeError::BadLength),
        };
        match self.bytes.get(self.at..end) {
            Some(slice) => {
                self.at = end;
                Ok(slice)
            }
            None => Err(DecodeError::BadLength),
        }
    }

    fn u8(&mut self) -> Result<u8, DecodeError> {
        let b = self.take(1)?;
        match b.first() {
            Some(b) => Ok(*b),
            None => Err(DecodeError::BadLength),
        }
    }

    fn flag(&mut self) -> Result<bool, DecodeError> {
        match self.u8()? {
            0 => Ok(false),
            1 => Ok(true),
            _ => Err(DecodeError::BadFlag),
        }
    }

    fn u32(&mut self) -> Result<u32, DecodeError> {
        let b = self.take(4)?;
        let mut v: u32 = 0;
        for i in 0..4 {
            match b.get(3 - i) {
                Some(byte) => v = (v << 8) | *byte as u32,
                None => return Err(DecodeError::BadLength),
            }
        }
        Ok(v)
    }

    fn u64(&mut self) -> Result<u64, DecodeError> {
        let b = self.take(8)?;
        let mut v: u64 = 0;
        for i in 0..8 {
            match b.get(7 - i) {
                Some(byte) => v = (v << 8) | *byte as u64,
                None => return Err(DecodeError::BadLength),
            }
        }
        Ok(v)
    }
}

/// `count * width`, added to `total`.
fn grow(total: usize, count: u32, width: usize) -> Result<usize, DecodeError> {
    let bytes = match (count as usize).checked_mul(width) {
        Some(bytes) => bytes,
        None => return Err(DecodeError::BadLength),
    };
    match total.checked_add(bytes) {
        Some(total) => Ok(total),
        None => Err(DecodeError::BadLength),
    }
}

/// Reads an index back. Total: any bytes give an index that keeps every rule, or an
/// error.
pub fn decode(bytes: &[u8]) -> Result<Index, DecodeError> {
    if bytes.len() < HEADER_LEN {
        return Err(DecodeError::Short);
    }
    let mut r = Reader { bytes, at: 0 };
    if r.take(8)? != MAGIC {
        return Err(DecodeError::BadMagic);
    }
    let version = r.u32()?;
    if version != VERSION {
        return Err(DecodeError::BadVersion(version));
    }
    let strings = r.u32()?;
    let text_len = r.u32()?;
    let vaults = r.u32()?;
    let notes = r.u32()?;
    let obs = r.u32()?;
    let rels = r.u32()?;
    let links = r.u32()?;
    let authors = r.u32()?;
    let writes = r.u32()?;
    let reads = r.u32()?;
    let oversize = r.u32()?;
    let body_sum = r.u64()?;
    let header_sum = r.u64()?;
    let head = match bytes.get(..HEAD) {
        Some(head) => head,
        None => return Err(DecodeError::Short),
    };
    if fnv1a(head) != header_sum {
        return Err(DecodeError::BadChecksum);
    }

    let mut total = HEADER_LEN;
    total = grow(total, strings, 4)?;
    total = grow(total, text_len, 1)?;
    total = grow(total, vaults, VAULT_LEN)?;
    total = grow(total, notes, NOTE_LEN)?;
    total = grow(total, obs, OBS_LEN)?;
    total = grow(total, rels, REL_LEN)?;
    total = grow(total, links, LINK_LEN)?;
    total = grow(total, authors, AUTHOR_LEN)?;
    total = grow(total, writes, WRITE_LEN)?;
    total = grow(total, reads, READ_LEN)?;
    total = grow(total, oversize, OVERSIZE_LEN)?;
    if total != bytes.len() {
        return Err(DecodeError::BadLength);
    }
    let body = match bytes.get(HEADER_LEN..) {
        Some(body) => body,
        None => return Err(DecodeError::BadLength),
    };
    if fnv1a(body) != body_sum {
        return Err(DecodeError::BadChecksum);
    }

    let mut parts = Parts::default();
    let mut ends: Vec<u32> = Vec::with_capacity(strings as usize);
    for _ in 0..strings {
        ends.push(r.u32()?);
    }
    let text = match String::from_utf8(r.take(text_len as usize)?.to_vec()) {
        Ok(text) => text,
        Err(_) => return Err(DecodeError::BadStrings),
    };
    parts.strings = match Strings::from_parts(text, ends) {
        Some(table) => table,
        None => return Err(DecodeError::BadStrings),
    };
    parts.vaults.reserve(vaults as usize);
    for _ in 0..vaults {
        parts.vaults.push(VaultRow {
            name: r.u32()?,
            rejected_authors: r.u64()?,
            ignored_writes: r.u64()?,
            unreadable: r.u64()?,
            skipped: r.u64()?,
        });
    }
    parts.notes.reserve(notes as usize);
    for _ in 0..notes {
        let vault = r.u32()?;
        let path = r.u32()?;
        let title = r.u32()?;
        let type_ = r.u32()?;
        let layer = r.u8()?;
        let author = r.u32()?;
        let sum = r.take(32)?;
        let mut checksum = [0u8; 32];
        for i in 0..32 {
            if let Some(b) = sum.get(i) {
                checksum[i] = *b;
            }
        }
        parts.notes.push(NoteRow {
            vault,
            path,
            title,
            type_,
            layer,
            author,
            checksum,
            lines: r.u32()?,
            front: r.u32()?,
        });
    }
    parts.obs.reserve(obs as usize);
    for _ in 0..obs {
        parts.obs.push(ObsRow {
            note: r.u32()?,
            line: r.u32()?,
            line_id: r.u32()?,
            category: r.u32()?,
            provenance: r.u8()?,
            author: r.u32()?,
            by_date: r.u32()?,
            obs_date: r.u32()?,
            valid_from: r.u32()?,
            valid_to: r.u32()?,
            write: r.u32()?,
            unsourced: r.u32()?,
            has_evidence: r.flag()?,
        });
    }
    parts.rels.reserve(rels as usize);
    for _ in 0..rels {
        parts.rels.push(RelRow {
            note: r.u32()?,
            line: r.u32()?,
            ord: r.u32()?,
            type_: r.u32()?,
            target: r.u32()?,
            to_note: r.u32()?,
            to_line_id: r.u32()?,
            at: r.u32()?,
            line_found: r.flag()?,
        });
    }
    parts.links.reserve(links as usize);
    for _ in 0..links {
        parts.links.push(LinkRow {
            note: r.u32()?,
            line: r.u32()?,
            ord: r.u32()?,
            repo: r.u32()?,
            repo_known: r.flag()?,
            path: r.u32()?,
            fragment: r.u32()?,
            commit: r.u32()?,
            raw: r.u32()?,
        });
    }
    parts.authors.reserve(authors as usize);
    for _ in 0..authors {
        parts.authors.push(AuthorRow {
            vault: r.u32()?,
            id: r.u32()?,
            shadow: r.u8()?,
            kind: r.u8()?,
            actor: r.u32()?,
            chain: r.u32()?,
            owners: r.u32()?,
            identity_trust: r.u8()?,
            model: r.u32()?,
            model_trust: r.u8()?,
            harness: r.u32()?,
            harness_trust: r.u8()?,
            origin: r.u8()?,
        });
    }
    parts.writes.reserve(writes as usize);
    for _ in 0..writes {
        parts.writes.push(WriteRow {
            vault: r.u32()?,
            id: r.u32()?,
            author_id: r.u32()?,
            session: r.u32()?,
            time: r.u64()? as i64,
            note_path: r.u32()?,
            n_lines: r.u32()?,
        });
    }
    parts.reads.reserve(reads as usize);
    for _ in 0..reads {
        parts.reads.push(ReadRow {
            write: r.u32()?,
            ord: r.u64()?,
            kind: r.u8()?,
            target: r.u32()?,
            pin: r.u32()?,
            note_vault: r.u32()?,
        });
    }
    parts.oversize.reserve(oversize as usize);
    for _ in 0..oversize {
        parts.oversize.push(OversizeRow {
            vault: r.u32()?,
            path: r.u32()?,
        });
    }
    if r.at != bytes.len() {
        return Err(DecodeError::BadLength);
    }
    match Index::seal(parts) {
        Ok(index) => Ok(index),
        Err(why) => Err(DecodeError::BadRows(why)),
    }
}
