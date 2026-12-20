//! Pack files: the file header, entry headers and delta application, as pure functions
//! over byte slices. Reading the bytes and following delta chains is `odb.rs`.

use crate::error::{Error, Result, corrupt};
use crate::id::{HashKind, Kind, Oid};

/// What a pack entry holds.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EntryKind {
    /// A whole object.
    Base(Kind),
    /// A delta against the entry that starts `distance` bytes before this one.
    OfsDelta { distance: u64 },
    /// A delta against the object with this id, wherever it is.
    RefDelta { base: Oid },
}

/// The header of one pack entry.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct EntryHeader {
    pub kind: EntryKind,
    /// The inflated size of what follows: the object, or the delta.
    pub size: u64,
    /// Bytes of header before the zlib stream.
    pub header_len: usize,
}

/// The most bytes an entry header takes: 10 of size, and a 32-byte id or 10 of distance.
pub(crate) const MAX_ENTRY_HEADER: usize = 48;

/// Checks the 12-byte header of a pack file and returns its object count.
pub fn parse_pack_header(buf: &[u8]) -> Result<u32> {
    let Some(h) = buf.get(..12) else {
        return Err(corrupt("pack: shorter than its header"));
    };
    if h[0] != b'P' || h[1] != b'A' || h[2] != b'C' || h[3] != b'K' {
        return Err(corrupt("pack: no PACK signature"));
    }
    let version = u32::from_be_bytes([h[4], h[5], h[6], h[7]]);
    if version != 2 && version != 3 {
        return Err(Error::Unsupported(format!("pack: version {version}")));
    }
    Ok(u32::from_be_bytes([h[8], h[9], h[10], h[11]]))
}

fn byte_at(buf: &[u8], pos: usize) -> Result<u8> {
    match buf.get(pos) {
        Some(b) => Ok(*b),
        None => Err(corrupt("pack entry: header cut short")),
    }
}

/// Parses the header at the start of `buf`, the bytes of one entry.
pub fn parse_entry_header(buf: &[u8], hash: HashKind) -> Result<EntryHeader> {
    let first = byte_at(buf, 0)?;
    let code = (first >> 4) & 7;
    let mut size = u64::from(first & 15);
    let mut pos: usize = 1;
    let mut shift: u32 = 4;
    let mut more = first & 0x80 != 0;
    while more {
        let b = byte_at(buf, pos)?;
        pos += 1;
        if shift > 57 {
            return Err(corrupt("pack entry: size does not fit 64 bits"));
        }
        size |= u64::from(b & 0x7f) << shift;
        shift += 7;
        more = b & 0x80 != 0;
    }
    let kind = match code {
        1 => EntryKind::Base(Kind::Commit),
        2 => EntryKind::Base(Kind::Tree),
        3 => EntryKind::Base(Kind::Blob),
        4 => EntryKind::Base(Kind::Tag),
        6 => {
            let mut b = byte_at(buf, pos)?;
            pos += 1;
            let mut distance = u64::from(b & 0x7f);
            while b & 0x80 != 0 {
                b = byte_at(buf, pos)?;
                pos += 1;
                distance += 1;
                if distance > (u64::MAX >> 7) {
                    return Err(corrupt("pack entry: base distance does not fit 64 bits"));
                }
                distance = (distance << 7) | u64::from(b & 0x7f);
            }
            if distance == 0 {
                return Err(corrupt("pack entry: a delta against itself"));
            }
            EntryKind::OfsDelta { distance }
        }
        7 => {
            let end = pos.saturating_add(hash.byte_len());
            let Some(base) = buf.get(pos..end).and_then(Oid::from_bytes) else {
                return Err(corrupt("pack entry: header cut short"));
            };
            pos = end;
            EntryKind::RefDelta { base }
        }
        _ => return Err(corrupt("pack entry: unknown type")),
    };
    Ok(EntryHeader {
        kind,
        size,
        header_len: pos,
    })
}

/// The two sizes a delta starts with.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DeltaSizes {
    /// The size of the object the delta applies to.
    pub base: u64,
    /// The size of the object it makes.
    pub result: u64,
    /// Bytes the two sizes take.
    pub header_len: usize,
}

fn delta_varint(delta: &[u8], pos: &mut usize) -> Result<u64> {
    let mut value: u64 = 0;
    let mut shift: u32 = 0;
    loop {
        let Some(b) = delta.get(*pos) else {
            return Err(corrupt("delta: size cut short"));
        };
        *pos += 1;
        if shift > 56 {
            return Err(corrupt("delta: size does not fit 64 bits"));
        }
        value |= u64::from(*b & 0x7f) << shift;
        shift += 7;
        if *b & 0x80 == 0 {
            return Ok(value);
        }
    }
}

pub fn delta_sizes(delta: &[u8]) -> Result<DeltaSizes> {
    let mut pos = 0usize;
    let base = delta_varint(delta, &mut pos)?;
    let result = delta_varint(delta, &mut pos)?;
    Ok(DeltaSizes {
        base,
        result,
        header_len: pos,
    })
}

/// Applies `delta` to `base`. The delta must name `base`'s size, every copy must lie
/// inside `base`, and the result must have exactly the size the delta declares, which
/// may not pass `max_result`.
pub fn apply_delta(base: &[u8], delta: &[u8], max_result: u64) -> Result<Vec<u8>> {
    let sizes = delta_sizes(delta)?;
    if sizes.base != base.len() as u64 {
        return Err(corrupt("delta: made for a base of another size"));
    }
    if sizes.result > max_result {
        return Err(Error::TooLarge(format!(
            "delta: declares a result of {} bytes, more than the {max_result} allowed",
            sizes.result
        )));
    }
    let mut out: Vec<u8> = Vec::new();
    let mut pos = sizes.header_len;
    while pos < delta.len() {
        let cmd = delta[pos];
        pos += 1;
        if cmd & 0x80 != 0 {
            let mut offset: u64 = 0;
            let mut size: u64 = 0;
            let mut i: u32 = 0;
            while i < 4 {
                if cmd & (1 << i) != 0 {
                    let Some(b) = delta.get(pos) else {
                        return Err(corrupt("delta: copy cut short"));
                    };
                    pos += 1;
                    offset |= u64::from(*b) << (8 * i);
                }
                i += 1;
            }
            i = 0;
            while i < 3 {
                if cmd & (0x10 << i) != 0 {
                    let Some(b) = delta.get(pos) else {
                        return Err(corrupt("delta: copy cut short"));
                    };
                    pos += 1;
                    size |= u64::from(*b) << (8 * i);
                }
                i += 1;
            }
            if size == 0 {
                size = 0x10000;
            }
            // offset < 2^32 and size < 2^24: the sum cannot overflow.
            let end = offset + size;
            let (Ok(start), Ok(end)) = (usize::try_from(offset), usize::try_from(end)) else {
                return Err(corrupt("delta: copy outside its base"));
            };
            let Some(src) = base.get(start..end) else {
                return Err(corrupt("delta: copy outside its base"));
            };
            if (out.len() as u64).saturating_add(size) > sizes.result {
                return Err(corrupt("delta: writes more than it declares"));
            }
            out.extend_from_slice(src);
        } else if cmd != 0 {
            let n = usize::from(cmd);
            let Some(src) = delta.get(pos..pos.saturating_add(n)) else {
                return Err(corrupt("delta: insert cut short"));
            };
            pos += n;
            if (out.len() as u64).saturating_add(n as u64) > sizes.result {
                return Err(corrupt("delta: writes more than it declares"));
            }
            out.extend_from_slice(src);
        } else {
            return Err(corrupt("delta: reserved instruction 0"));
        }
    }
    if out.len() as u64 != sizes.result {
        return Err(corrupt("delta: writes less than it declares"));
    }
    Ok(out)
}
