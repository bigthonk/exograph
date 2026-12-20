//! A graph as bytes and back. Pure functions over byte slices; no file is opened here.
//!
//! Only the arrays that define a graph are written; the derived ones are computed again
//! on decoding, so they cannot disagree with the edges. Integers are little-endian.
//!
//! ```text
//! "EXOGRAPH"                      8 bytes
//! version                         u32 (1)
//! strings, text bytes, files,
//! symbols, sites, edges           6 x u32
//! string offsets                  (strings + 1) x u32
//! text                            text bytes, UTF-8
//! files                           files x (path u32, lang u32, blob u64)
//! first symbol of each file       (files + 1) x u32
//! first site of each file         (files + 1) x u32
//! symbols                         symbols x 12 x u32
//! sites                           sites x 8 x u32
//! first edge of each site         (sites + 1) x u32
//! edge targets                    edges x u32
//! edge tiers                      edges x u8
//! checksum                        u64: FNV-1a of every byte before it
//! ```
//!
//! [`decode`] checks every count, offset and id before anything is indexed with it, and
//! the length before anything is allocated. Corrupt bytes give an error, never a panic.

use crate::csr::{FileRec, Graph, NONE, Primary, SiteRec, SymRec, finish};

const MAGIC: &[u8; 8] = b"EXOGRAPH";
/// The format written by [`encode`].
pub const FORMAT_VERSION: u32 = 1;
const HEADER_LEN: usize = 36;

/// What is wrong with bytes that are not a graph.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DecodeError {
    /// Too short for a header, or not the length its header gives.
    Length,
    Magic,
    Version,
    Checksum,
    /// The string table: offsets that do not ascend to the text's length or cut a
    /// character, text that is not UTF-8, or strings out of order.
    Strings,
    /// A file with a string id out of range, paths out of order, or symbol and site
    /// ranges that do not ascend to the totals.
    Files,
    /// A symbol outside its file's range, or with a string id or a parent out of range.
    Symbols,
    /// A site outside its file's range, with ids out of order or out of range.
    Sites,
    /// Edge offsets that do not ascend to the edge count, a target that is not a
    /// symbol, targets of one site out of order, or a tier that is not 2, 3 or 4.
    Edges,
}

fn put_u32(out: &mut Vec<u8>, value: u32) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn put_all(out: &mut Vec<u8>, values: &[u32]) {
    for value in values {
        put_u32(out, *value);
    }
}

pub(crate) fn fnv1a(bytes: &[u8]) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in bytes {
        hash ^= *byte as u64;
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash
}

/// The bytes of a graph. Equal graphs give equal bytes.
pub fn encode(graph: &Graph) -> Vec<u8> {
    let mut out: Vec<u8> = Vec::new();
    out.extend_from_slice(MAGIC);
    put_u32(&mut out, FORMAT_VERSION);
    put_u32(&mut out, graph.string_count());
    put_u32(&mut out, graph.str_text.len() as u32);
    put_u32(&mut out, graph.file_count());
    put_u32(&mut out, graph.symbol_count());
    put_u32(&mut out, graph.site_count());
    put_u32(&mut out, graph.edge_count());
    put_all(&mut out, &graph.str_off);
    out.extend_from_slice(graph.str_text.as_bytes());
    for file in &graph.files {
        put_u32(&mut out, file.path);
        put_u32(&mut out, file.lang);
        out.extend_from_slice(&file.blob.to_le_bytes());
    }
    put_all(&mut out, &graph.file_sym);
    put_all(&mut out, &graph.file_site);
    for sym in &graph.syms {
        put_all(
            &mut out,
            &[
                sym.file,
                sym.parent,
                sym.kind,
                sym.name,
                sym.qname,
                sym.signature,
                sym.start_line,
                sym.end_line,
                sym.start_byte,
                sym.end_byte,
                sym.doc_start,
                sym.doc_end,
            ],
        );
    }
    for site in &graph.sites {
        put_all(
            &mut out,
            &[
                site.file,
                site.local_id,
                site.kind,
                site.name,
                site.enclosing,
                site.line,
                site.start_byte,
                site.end_byte,
            ],
        );
    }
    put_all(&mut out, &graph.fwd_off);
    put_all(&mut out, &graph.fwd_dst);
    out.extend_from_slice(&graph.fwd_res);
    let checksum = fnv1a(&out);
    out.extend_from_slice(&checksum.to_le_bytes());
    out
}

/// Bytes read from the front. Every read is checked against what is left.
struct Reader<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl<'a> Reader<'a> {
    fn take(&mut self, len: usize) -> Result<&'a [u8], DecodeError> {
        let end = match self.at.checked_add(len) {
            Some(end) => end,
            None => return Err(DecodeError::Length),
        };
        match self.bytes.get(self.at..end) {
            Some(part) => {
                self.at = end;
                Ok(part)
            }
            None => Err(DecodeError::Length),
        }
    }

    fn u32(&mut self) -> Result<u32, DecodeError> {
        let part = self.take(4)?;
        let mut four = [0u8; 4];
        let mut k = 0;
        while k < 4 {
            four[k] = match part.get(k) {
                Some(byte) => *byte,
                None => return Err(DecodeError::Length),
            };
            k += 1;
        }
        Ok(u32::from_le_bytes(four))
    }

    fn u64(&mut self) -> Result<u64, DecodeError> {
        let low = self.u32()? as u64;
        let high = self.u32()? as u64;
        Ok(low | (high << 32))
    }

    fn u32s(&mut self, count: usize) -> Result<Vec<u32>, DecodeError> {
        let mut values = Vec::with_capacity(count);
        let mut k = 0;
        while k < count {
            values.push(self.u32()?);
            k += 1;
        }
        Ok(values)
    }
}

/// The length a file with these counts has, when it fits in a `u64`.
fn expected_len(counts: &[u32; 6]) -> Option<u64> {
    let [strings, text, files, syms, sites, edges] = *counts;
    let mut total: u64 = HEADER_LEN as u64 + 8;
    let parts: [(u64, u64); 9] = [
        (strings as u64 + 1, 4),
        (text as u64, 1),
        (files as u64, 16),
        (files as u64 + 1, 8),
        (syms as u64, 48),
        (sites as u64, 32),
        (sites as u64 + 1, 4),
        (edges as u64, 4),
        (edges as u64, 1),
    ];
    for (count, size) in parts {
        total = total.checked_add(count.checked_mul(size)?)?;
    }
    Some(total)
}

/// True when `offsets` starts at 0, never descends and ends at `total`.
fn ascends_to(offsets: &[u32], total: u32) -> bool {
    if offsets.first() != Some(&0) || offsets.last() != Some(&total) {
        return false;
    }
    let mut k = 1;
    while k < offsets.len() {
        if offsets[k - 1] > offsets[k] {
            return false;
        }
        k += 1;
    }
    true
}

fn id_ok(id: u32, count: u32) -> bool {
    id < count
}

fn id_or_none_ok(id: u32, count: u32) -> bool {
    id == NONE || id < count
}

/// A graph from the bytes [`encode`] wrote.
pub fn decode(bytes: &[u8]) -> Result<Graph, DecodeError> {
    if bytes.len() < HEADER_LEN + 8 {
        return Err(DecodeError::Length);
    }
    let mut reader = Reader { bytes, at: 0 };
    if reader.take(8)? != MAGIC {
        return Err(DecodeError::Magic);
    }
    if reader.u32()? != FORMAT_VERSION {
        return Err(DecodeError::Version);
    }
    let mut counts = [0u32; 6];
    let mut k = 0;
    while k < 6 {
        counts[k] = reader.u32()?;
        k += 1;
    }
    // The length first: after this, every count is no more than the bytes at hand.
    if expected_len(&counts) != Some(bytes.len() as u64) {
        return Err(DecodeError::Length);
    }
    let body_len = bytes.len() - 8;
    let body = match bytes.get(..body_len) {
        Some(body) => body,
        None => return Err(DecodeError::Length),
    };
    let mut tail = Reader {
        bytes,
        at: body_len,
    };
    if tail.u64()? != fnv1a(body) {
        return Err(DecodeError::Checksum);
    }
    let [n_str, n_text, n_files, n_syms, n_sites, n_edges] = counts;
    if n_str == NONE || n_files == NONE || n_syms == NONE || n_sites == NONE {
        return Err(DecodeError::Length);
    }

    // Strings.
    let str_off = reader.u32s(n_str as usize + 1)?;
    let text = reader.take(n_text as usize)?;
    if !ascends_to(&str_off, n_text) {
        return Err(DecodeError::Strings);
    }
    let text = match core::str::from_utf8(text) {
        Ok(text) => text,
        Err(_) => return Err(DecodeError::Strings),
    };
    let mut k = 0;
    let mut before: Option<&str> = None;
    while k < n_str as usize {
        let s = match text.get(str_off[k] as usize..str_off[k + 1] as usize) {
            Some(s) => s,
            None => return Err(DecodeError::Strings),
        };
        if let Some(before) = before {
            if before >= s {
                return Err(DecodeError::Strings);
            }
        }
        before = Some(s);
        k += 1;
    }

    // Files.
    let mut files: Vec<FileRec> = Vec::with_capacity(n_files as usize);
    let mut k = 0;
    while k < n_files as usize {
        let path = reader.u32()?;
        let lang = reader.u32()?;
        let blob = reader.u64()?;
        let in_order = match files.last() {
            Some(last) => last.path < path,
            None => true,
        };
        if !id_ok(path, n_str) || !id_or_none_ok(lang, n_str) || !in_order {
            return Err(DecodeError::Files);
        }
        files.push(FileRec { path, lang, blob });
        k += 1;
    }
    let file_sym = reader.u32s(n_files as usize + 1)?;
    let file_site = reader.u32s(n_files as usize + 1)?;
    if !ascends_to(&file_sym, n_syms) || !ascends_to(&file_site, n_sites) {
        return Err(DecodeError::Files);
    }

    // Symbols, file by file.
    let mut syms: Vec<SymRec> = Vec::with_capacity(n_syms as usize);
    let mut file = 0;
    while file < n_files as usize {
        let (start, end) = (file_sym[file], file_sym[file + 1]);
        let mut node = start;
        while node < end {
            let v = reader.u32s(12)?;
            let sym = SymRec {
                file: v[0],
                parent: v[1],
                kind: v[2],
                name: v[3],
                qname: v[4],
                signature: v[5],
                start_line: v[6],
                end_line: v[7],
                start_byte: v[8],
                end_byte: v[9],
                doc_start: v[10],
                doc_end: v[11],
            };
            let parent_ok = sym.parent == NONE || (sym.parent >= start && sym.parent < end);
            if sym.file != file as u32
                || !parent_ok
                || !id_ok(sym.kind, n_str)
                || !id_ok(sym.name, n_str)
                || !id_ok(sym.qname, n_str)
                || !id_or_none_ok(sym.signature, n_str)
            {
                return Err(DecodeError::Symbols);
            }
            syms.push(sym);
            node += 1;
        }
        file += 1;
    }

    // Sites, file by file.
    let mut sites: Vec<SiteRec> = Vec::with_capacity(n_sites as usize);
    let mut file = 0;
    while file < n_files as usize {
        let (sym_start, sym_end) = (file_sym[file], file_sym[file + 1]);
        let (start, end) = (file_site[file], file_site[file + 1]);
        let mut at = start;
        while at < end {
            let v = reader.u32s(8)?;
            let site = SiteRec {
                file: v[0],
                local_id: v[1],
                kind: v[2],
                name: v[3],
                enclosing: v[4],
                line: v[5],
                start_byte: v[6],
                end_byte: v[7],
            };
            let in_order = if at == start {
                true
            } else {
                match sites.last() {
                    Some(last) => last.local_id < site.local_id,
                    None => true,
                }
            };
            let enclosing_ok =
                site.enclosing == NONE || (site.enclosing >= sym_start && site.enclosing < sym_end);
            if site.file != file as u32
                || !in_order
                || !enclosing_ok
                || !id_ok(site.kind, n_str)
                || !id_ok(site.name, n_str)
            {
                return Err(DecodeError::Sites);
            }
            sites.push(site);
            at += 1;
        }
        file += 1;
    }

    // Edges.
    let fwd_off = reader.u32s(n_sites as usize + 1)?;
    let fwd_dst = reader.u32s(n_edges as usize)?;
    let fwd_res = reader.take(n_edges as usize)?;
    if !ascends_to(&fwd_off, n_edges) {
        return Err(DecodeError::Edges);
    }
    let mut site = 0;
    while site < n_sites as usize {
        let (start, end) = (fwd_off[site] as usize, fwd_off[site + 1] as usize);
        let mut at = start;
        while at < end {
            if fwd_dst[at] >= n_syms || (at > start && fwd_dst[at - 1] >= fwd_dst[at]) {
                return Err(DecodeError::Edges);
            }
            at += 1;
        }
        site += 1;
    }
    let mut tiers: Vec<u8> = Vec::with_capacity(fwd_res.len());
    for tier in fwd_res {
        if *tier < 2 || *tier > 4 {
            return Err(DecodeError::Edges);
        }
        tiers.push(*tier);
    }
    if reader.at != body_len {
        return Err(DecodeError::Length);
    }
    Ok(finish(Primary {
        str_off,
        str_text: String::from(text),
        files,
        file_sym,
        file_site,
        syms,
        sites,
        fwd_off,
        fwd_dst,
        fwd_res: tiers,
    }))
}
