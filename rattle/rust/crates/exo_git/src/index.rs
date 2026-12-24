//! Pack index, version 2: a pure view over the bytes of an `.idx` file.
//!
//! ```text
//! \377tOc | version 2 | fanout[256] | ids[n] | crc32[n] | offset32[n] | offset64[m] |
//! pack checksum | index checksum
//! ```
//!
//! `parse` checks the header, that the fanout never decreases and that the file is as
//! long as the fanout says. Every later read goes through `get`, so an index whose ids
//! are not sorted or whose offsets lie gives wrong answers or errors, never a panic.

use std::cmp::Ordering;

use crate::error::{Error, Result, corrupt};
use crate::id::{HashKind, Oid, Prefix};

const MAGIC: [u8; 4] = [0xff, b't', b'O', b'c'];
const FANOUT_AT: u64 = 8;
const IDS_AT: u64 = 8 + 256 * 4;

fn be32(data: &[u8], pos: u64) -> Option<u32> {
    let start = usize::try_from(pos).ok()?;
    let end = start.checked_add(4)?;
    let b = data.get(start..end)?;
    Some(u32::from_be_bytes([b[0], b[1], b[2], b[3]]))
}

fn be64(data: &[u8], pos: u64) -> Option<u64> {
    let hi = be32(data, pos)?;
    let lo = be32(data, pos.checked_add(4)?)?;
    Some((u64::from(hi) << 32) | u64::from(lo))
}

/// A parsed pack index. It owns the file's bytes.
#[derive(Clone, Debug)]
pub struct Index {
    data: Vec<u8>,
    hash: HashKind,
    /// Objects in the pack.
    count: u64,
    /// Entries of the 64-bit offset table.
    wide: u64,
}

impl Index {
    pub fn parse(data: Vec<u8>, hash: HashKind) -> Result<Index> {
        let Some(magic) = data.get(..4) else {
            return Err(corrupt("pack index: shorter than its header"));
        };
        if magic != MAGIC {
            return Err(Error::Unsupported(
                "pack index: not version 2 (no \\377tOc magic)".to_string(),
            ));
        }
        let Some(version) = be32(&data, 4) else {
            return Err(corrupt("pack index: shorter than its header"));
        };
        if version != 2 {
            return Err(Error::Unsupported(format!("pack index: version {version}")));
        }
        let mut count: u32 = 0;
        let mut i: u64 = 0;
        while i < 256 {
            let Some(v) = be32(&data, FANOUT_AT + i * 4) else {
                return Err(corrupt("pack index: shorter than its fanout"));
            };
            if v < count {
                return Err(corrupt("pack index: the fanout decreases"));
            }
            count = v;
            i += 1;
        }
        let count = u64::from(count);
        let hl = hash.byte_len() as u64;
        // count < 2^32, so none of this overflows.
        let fixed = IDS_AT + count * (hl + 8) + 2 * hl;
        let len = data.len() as u64;
        if len < fixed {
            return Err(corrupt("pack index: shorter than its fanout says"));
        }
        let extra = len - fixed;
        if !extra.is_multiple_of(8) || extra / 8 > count {
            return Err(corrupt("pack index: bad 64-bit offset table"));
        }
        Ok(Index {
            data,
            hash,
            count,
            wide: extra / 8,
        })
    }

    /// Objects in the pack.
    pub fn count(&self) -> u64 {
        self.count
    }

    pub fn hash(&self) -> HashKind {
        self.hash
    }

    fn id_bytes(&self, i: u64) -> Option<&[u8]> {
        if i >= self.count {
            return None;
        }
        let hl = self.hash.byte_len();
        let start = usize::try_from(IDS_AT + i * hl as u64).ok()?;
        self.data.get(start..start.checked_add(hl)?)
    }

    /// The id at position `i` of the sorted table.
    pub fn oid_at(&self, i: u64) -> Option<Oid> {
        Oid::from_bytes(self.id_bytes(i)?)
    }

    /// The CRC-32 of the packed entry at position `i`.
    pub fn crc_at(&self, i: u64) -> Option<u32> {
        if i >= self.count {
            return None;
        }
        be32(
            &self.data,
            IDS_AT + self.count * self.hash.byte_len() as u64 + i * 4,
        )
    }

    /// Where in the pack the entry at position `i` starts.
    pub fn offset_at(&self, i: u64) -> Result<u64> {
        if i >= self.count {
            return Err(corrupt("pack index: position past the end"));
        }
        let table = IDS_AT + self.count * (self.hash.byte_len() as u64 + 4);
        let Some(small) = be32(&self.data, table + i * 4) else {
            return Err(corrupt("pack index: offset table cut short"));
        };
        if small & 0x8000_0000 == 0 {
            return Ok(u64::from(small));
        }
        let k = u64::from(small & 0x7fff_ffff);
        if k >= self.wide {
            return Err(corrupt("pack index: 64-bit offset past its table"));
        }
        match be64(&self.data, table + self.count * 4 + k * 8) {
            Some(v) => Ok(v),
            None => Err(corrupt("pack index: 64-bit offset table cut short")),
        }
    }

    /// The positions `[lo, hi)` of the ids that start with `first`.
    fn bucket(&self, first: u8) -> (u64, u64) {
        let b = u64::from(first);
        let hi = be32(&self.data, FANOUT_AT + b * 4).map_or(0, u64::from);
        let lo = if b == 0 {
            0
        } else {
            be32(&self.data, FANOUT_AT + (b - 1) * 4).map_or(0, u64::from)
        };
        (lo.min(self.count), hi.min(self.count))
    }

    /// The position of `id`, by binary search within its fanout bucket.
    pub fn find(&self, id: &Oid) -> Option<u64> {
        if id.kind() != self.hash {
            return None;
        }
        let want = id.as_bytes();
        let (mut lo, mut hi) = self.bucket(id.first_byte());
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            match self.id_bytes(mid)?.cmp(want) {
                Ordering::Equal => return Some(mid),
                Ordering::Less => lo = mid + 1,
                Ordering::Greater => hi = mid,
            }
        }
        None
    }

    /// Appends to `out` the ids that start with `prefix`, stopping once `out` holds
    /// `max` ids: two are enough to know an abbreviation is ambiguous.
    pub fn find_prefix(&self, prefix: &Prefix, out: &mut Vec<Oid>, max: usize) {
        if prefix.hex_len() > self.hash.hex_len() {
            return;
        }
        let (mut lo, hi) = self.bucket(prefix.first_byte());
        let mut end = hi;
        // The first position whose id is not below the abbreviation.
        while lo < end {
            let mid = lo + (end - lo) / 2;
            let Some(bytes) = self.id_bytes(mid) else {
                return;
            };
            if prefix.cmp_id(bytes) == Ordering::Less {
                lo = mid + 1;
            } else {
                end = mid;
            }
        }
        let mut i = lo;
        while i < hi && out.len() < max {
            let Some(id) = self.oid_at(i) else {
                return;
            };
            if !prefix.matches(&id) {
                return;
            }
            if !out.contains(&id) {
                out.push(id);
            }
            i += 1;
        }
    }

    /// The checksum of the pack this index describes, from the index's trailer.
    pub fn pack_checksum(&self) -> Option<&[u8]> {
        let hl = self.hash.byte_len();
        let end = self.data.len().checked_sub(hl)?;
        self.data.get(end.checked_sub(hl)?..end)
    }

    /// Every entry's offset, ascending. The entry at one offset ends where the next
    /// begins, which is how a reader knows how many bytes to read for it. Offsets that
    /// repeat, or fall outside `[12, data_end)`, are `Corrupt`.
    pub fn sorted_offsets(&self, data_end: u64) -> Result<Vec<u64>> {
        // `count` entries exist in `data`, so this allocation is at most 2/7 of it.
        let mut offsets: Vec<u64> = Vec::new();
        let mut i = 0;
        while i < self.count {
            offsets.push(self.offset_at(i)?);
            i += 1;
        }
        offsets.sort_unstable();
        let mut previous: Option<u64> = None;
        for o in &offsets {
            if *o < 12 || *o >= data_end {
                return Err(corrupt("pack index: an offset lies outside the pack"));
            }
            if previous == Some(*o) {
                return Err(corrupt("pack index: two objects at one offset"));
            }
            previous = Some(*o);
        }
        Ok(offsets)
    }
}
