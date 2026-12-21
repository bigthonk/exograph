//! exo_pack: indexes a pack that a server sent, as `git index-pack` does, for the
//! in-process git transport (issue #7).
//!
//! `index_pack` checks the pack's trailing SHA-1, inflates every entry, resolves every
//! delta (offset and ref deltas, against bases in the pack only: the client never asks
//! for a thin pack) and names every object. `Indexed::idx_bytes` writes the pack index
//! (version 2) that `exo_git` and git read. Everything is pure over byte slices; the
//! caller reads and writes the files.
//!
//! Delta chains are followed without recursion: each base object starts an explicit
//! stack of the objects made from it, so only one chain's objects are held at a time,
//! within `Limits`.

mod idx;

pub use idx::IDX_SIGNATURE;

use exo_git::{EntryKind, HashKind, Kind, Oid, apply_delta, hash_object, parse_entry_header};
use exo_hash::Sha1;
use exo_inflate::{crc32, decompress_prefix_to_vec};

/// Why a pack was refused.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum PackError {
    /// The pack is not what git writes: a bad header, a checksum or zlib stream that does
    /// not verify, a delta that does not apply, a base that is not in the pack.
    Corrupt(String),
    /// Something passes a bound in `Limits`.
    TooLarge(String),
    /// A pack version or object form this build does not read.
    Unsupported(String),
}

impl std::fmt::Display for PackError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            PackError::Corrupt(m) => write!(f, "the pack is corrupt: {m}"),
            PackError::TooLarge(m) => write!(f, "the pack is too large: {m}"),
            PackError::Unsupported(m) => write!(f, "the pack is not supported: {m}"),
        }
    }
}

impl std::error::Error for PackError {}

fn corrupt(why: &str) -> PackError {
    PackError::Corrupt(why.to_string())
}

fn from_git(e: exo_git::Error) -> PackError {
    match e {
        exo_git::Error::Unsupported(m) => PackError::Unsupported(m),
        exo_git::Error::TooLarge(m) | exo_git::Error::Limit(m) => PackError::TooLarge(m),
        other => PackError::Corrupt(other.to_string()),
    }
}

/// The bounds on what one pack may make `index_pack` allocate or walk.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// The largest object or delta, inflated.
    pub max_object_bytes: u64,
    /// The longest chain of deltas under one object.
    pub max_delta_depth: usize,
    /// The most bytes of objects held along one chain while its deltas are applied.
    pub max_chain_bytes: u64,
    /// The most objects in one pack.
    pub max_objects: u32,
}

impl Limits {
    /// As `exo_git`'s defaults for reading: 1 GiB objects and chains, chains of 4,096
    /// deltas; and up to 50 million objects.
    pub const DEFAULT: Limits = Limits {
        max_object_bytes: 1 << 30,
        max_delta_depth: 4096,
        max_chain_bytes: 1 << 30,
        max_objects: 50_000_000,
    };
}

/// One object of an indexed pack.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Entry {
    pub oid: Oid,
    /// Where its entry starts in the pack.
    pub offset: u64,
    /// The CRC-32 of its entry's bytes (header and zlib stream), as the index keeps.
    pub crc32: u32,
    /// What it is, deltas resolved.
    pub kind: Kind,
}

/// An indexed pack: its objects in id order, and its trailing checksum.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Indexed {
    pub entries: Vec<Entry>,
    pub checksum: [u8; 20],
}

impl Indexed {
    /// The entry of `oid`, if the pack holds it.
    pub fn find(&self, oid: &Oid) -> Option<&Entry> {
        let mut lo = 0usize;
        let mut hi = self.entries.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            match self.entries[mid].oid.as_bytes().cmp(oid.as_bytes()) {
                std::cmp::Ordering::Less => lo = mid + 1,
                std::cmp::Ordering::Greater => hi = mid,
                std::cmp::Ordering::Equal => return Some(&self.entries[mid]),
            }
        }
        None
    }

    /// The pack's name as git spells it: `pack-<checksum in hex>`.
    pub fn name(&self) -> String {
        let mut out = String::from("pack-");
        for b in self.checksum {
            out.push_str(&format!("{b:02x}"));
        }
        out
    }

    /// The pack index, version 2.
    pub fn idx_bytes(&self) -> Vec<u8> {
        idx::write(&self.entries, &self.checksum)
    }
}

/// How an entry is made.
#[derive(Clone, Copy, Debug)]
enum Base {
    Whole(Kind),
    /// A delta against the entry at this index.
    Ofs(usize),
    /// A delta against the object with this id.
    Ref(Oid),
}

/// What the first pass learns of an entry.
struct Raw {
    offset: usize,
    /// Where its zlib stream starts, and how many bytes it inflates to.
    data_start: usize,
    size: u64,
    crc32: u32,
    base: Base,
}

/// One object along the chain being resolved, with the children not yet made from it.
struct Frame {
    data: Vec<u8>,
    kind: Kind,
    /// Positions still to visit in the offset-delta and ref-delta child lists.
    next_ofs: usize,
    end_ofs: usize,
    next_ref: usize,
    end_ref: usize,
}

/// Inflates the zlib stream at `start`, which must hold exactly `size` bytes; returns them
/// and where the stream ends.
fn inflate_at(
    pack: &[u8],
    start: usize,
    end: usize,
    size: u64,
) -> Result<(Vec<u8>, usize), PackError> {
    let input = match pack.get(start..end) {
        Some(i) => i,
        None => return Err(corrupt("an entry runs past the end")),
    };
    let (data, read) = match decompress_prefix_to_vec(input, size as usize) {
        Ok(r) => r,
        Err(exo_inflate::Error::Invalid) => return Err(corrupt("a zlib stream does not decode")),
        Err(exo_inflate::Error::TooSmall) => {
            return Err(corrupt("an entry inflates to more than its header says"));
        }
    };
    if data.len() as u64 != size {
        return Err(corrupt("an entry inflates to less than its header says"));
    }
    Ok((data, start + read))
}

/// The index of the entry that starts at `offset`, if one does.
fn entry_at(raws: &[Raw], offset: usize) -> Option<usize> {
    let mut lo = 0usize;
    let mut hi = raws.len();
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        if raws[mid].offset < offset {
            lo = mid + 1;
        } else if raws[mid].offset > offset {
            hi = mid;
        } else {
            return Some(mid);
        }
    }
    None
}

/// The range of `pairs` (sorted by their first element) whose first element is `key`.
fn range_of<K: Ord>(pairs: &[(K, usize)], key: &K) -> (usize, usize) {
    let mut lo = 0usize;
    let mut hi = pairs.len();
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        if pairs[mid].0 < *key {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    let start = lo;
    let mut end = start;
    while end < pairs.len() && pairs[end].0 == *key {
        end += 1;
    }
    (start, end)
}

/// The first pass: checks the header and the trailing checksum, and reads every entry's
/// header and zlib stream. Whole objects are named at once.
fn read_entries(
    pack: &[u8],
    limits: &Limits,
    oids: &mut Vec<Option<(Oid, Kind)>>,
) -> Result<(Vec<Raw>, [u8; 20]), PackError> {
    let count = exo_git::parse_pack_header(pack).map_err(from_git)?;
    if pack.len() < 32 {
        return Err(corrupt("shorter than a header and a checksum"));
    }
    let body_end = pack.len() - 20;
    let mut sha = Sha1::new();
    sha.update(&pack[..body_end]);
    let digest = sha.finalize();
    if digest[..] != pack[body_end..] {
        return Err(corrupt("its checksum does not match its contents"));
    }
    if count > limits.max_objects {
        return Err(PackError::TooLarge(format!("{count} objects")));
    }
    // Every entry takes at least a header byte and an 8-byte zlib stream.
    if count as usize > (body_end - 12) / 9 {
        return Err(corrupt("more objects than its bytes can hold"));
    }
    let mut raws: Vec<Raw> = Vec::with_capacity(count as usize);
    let mut pos = 12usize;
    let mut i = 0u32;
    while i < count {
        if pos >= body_end {
            return Err(corrupt("fewer entries than its header says"));
        }
        let header = parse_entry_header(&pack[pos..body_end], HashKind::Sha1).map_err(from_git)?;
        if header.size > limits.max_object_bytes {
            return Err(PackError::TooLarge(format!(
                "an object of {} bytes",
                header.size
            )));
        }
        let data_start = pos + header.header_len;
        let (data, end) = inflate_at(pack, data_start, body_end, header.size)?;
        let base = match header.kind {
            EntryKind::Base(kind) => {
                oids.push(Some((hash_object(kind, &data), kind)));
                Base::Whole(kind)
            }
            EntryKind::OfsDelta { distance } => {
                oids.push(None);
                if distance > pos as u64 {
                    return Err(corrupt("a delta against a base before the pack"));
                }
                match entry_at(&raws, pos - distance as usize) {
                    Some(b) => Base::Ofs(b),
                    None => return Err(corrupt("a delta against a base that is not an entry")),
                }
            }
            EntryKind::RefDelta { base } => {
                oids.push(None);
                Base::Ref(base)
            }
        };
        raws.push(Raw {
            offset: pos,
            data_start,
            size: header.size,
            crc32: crc32(&pack[pos..end]),
            base,
        });
        pos = end;
        i += 1;
    }
    if pos != body_end {
        return Err(corrupt("bytes after its last entry"));
    }
    let mut checksum = [0u8; 20];
    checksum.copy_from_slice(&pack[body_end..]);
    Ok((raws, checksum))
}

/// Indexes `pack`, a whole pack file (version 2 or 3, SHA-1).
pub fn index_pack(pack: &[u8], limits: &Limits) -> Result<Indexed, PackError> {
    index(pack, limits, true)
}

/// [`index_pack`] for a pack [`concatenate`] made: an object may be in it more than
/// once (two fetches can bring the same object), and each copy gets its entry, next to
/// each other in name order, as git's index-pack writes them when it is not strict
/// (git checks that an index counts every object of its pack).
pub fn index_merged_pack(pack: &[u8], limits: &Limits) -> Result<Indexed, PackError> {
    index(pack, limits, false)
}

fn index(pack: &[u8], limits: &Limits, strict: bool) -> Result<Indexed, PackError> {
    let mut oids: Vec<Option<(Oid, Kind)>> = Vec::new();
    let (raws, checksum) = read_entries(pack, limits, &mut oids)?;
    let body_end = pack.len() - 20;

    // Children of each base, as (base index, child) and (base id, child), sorted.
    let mut ofs_children: Vec<(usize, usize)> = Vec::new();
    let mut ref_children: Vec<(Oid, usize)> = Vec::new();
    for (i, raw) in raws.iter().enumerate() {
        match raw.base {
            Base::Whole(_) => {}
            Base::Ofs(b) => ofs_children.push((b, i)),
            Base::Ref(id) => ref_children.push((id, i)),
        }
    }
    ofs_children.sort();
    ref_children.sort_by(|a, b| a.0.as_bytes().cmp(b.0.as_bytes()).then(a.1.cmp(&b.1)));

    // Each whole object roots a walk over the deltas made from it, one chain at a time.
    let mut root = 0usize;
    while root < raws.len() {
        let kind = match raws[root].base {
            Base::Whole(k) => k,
            _ => {
                root += 1;
                continue;
            }
        };
        let (next_ofs, end_ofs) = range_of(&ofs_children, &root);
        let root_oid = match oids[root] {
            Some((oid, _)) => oid,
            None => return Err(corrupt("an object without a name")),
        };
        let (next_ref, end_ref) = range_of(&ref_children, &root_oid);
        if next_ofs == end_ofs && next_ref == end_ref {
            root += 1;
            continue;
        }
        let (data, _) = inflate_at(pack, raws[root].data_start, body_end, raws[root].size)?;
        let mut held = data.len() as u64;
        let mut stack = vec![Frame {
            data,
            kind,
            next_ofs,
            end_ofs,
            next_ref,
            end_ref,
        }];
        loop {
            let depth = stack.len();
            let top = match stack.last_mut() {
                Some(t) => t,
                None => break,
            };
            let child = if top.next_ofs < top.end_ofs {
                top.next_ofs += 1;
                ofs_children[top.next_ofs - 1].1
            } else if top.next_ref < top.end_ref {
                top.next_ref += 1;
                ref_children[top.next_ref - 1].1
            } else {
                held -= top.data.len() as u64;
                stack.pop();
                continue;
            };
            if oids[child].is_some() {
                // Made already, from another copy of its base.
                continue;
            }
            // The child is the stack's length deltas away from the whole object.
            if depth > limits.max_delta_depth {
                return Err(PackError::TooLarge("a delta chain is too long".to_string()));
            }
            let raw = &raws[child];
            let (delta, _) = inflate_at(pack, raw.data_start, body_end, raw.size)?;
            let data = apply_delta(&top.data, &delta, limits.max_object_bytes).map_err(from_git)?;
            let kind = top.kind;
            let oid = hash_object(kind, &data);
            oids[child] = Some((oid, kind));
            let (next_ofs, end_ofs) = range_of(&ofs_children, &child);
            let (next_ref, end_ref) = range_of(&ref_children, &oid);
            if next_ofs == end_ofs && next_ref == end_ref {
                continue;
            }
            held += data.len() as u64;
            if held > limits.max_chain_bytes {
                return Err(PackError::TooLarge(
                    "a delta chain holds too many bytes".to_string(),
                ));
            }
            stack.push(Frame {
                data,
                kind,
                next_ofs,
                end_ofs,
                next_ref,
                end_ref,
            });
        }
        root += 1;
    }

    let mut entries: Vec<Entry> = Vec::with_capacity(raws.len());
    for (i, raw) in raws.iter().enumerate() {
        let (oid, kind) = match oids[i] {
            Some(o) => o,
            None => {
                return Err(corrupt(
                    "a delta whose base is not in the pack (a thin pack, or a loop of deltas)",
                ));
            }
        };
        entries.push(Entry {
            oid,
            offset: raw.offset as u64,
            crc32: raw.crc32,
            kind,
        });
    }
    // A stable sort: copies of one object stay in pack order.
    entries.sort_by(|a, b| a.oid.as_bytes().cmp(b.oid.as_bytes()));
    let mut k = 1;
    while strict && k < entries.len() {
        if entries[k].oid == entries[k - 1].oid {
            return Err(corrupt("an object is in it twice"));
        }
        k += 1;
    }
    Ok(Indexed { entries, checksum })
}

/// One pack made of the entries of `packs`, in order, with a new header and checksum,
/// for merging small packs into one (index it with [`index_merged_pack`] before it is
/// used: two packs may hold the same object).
/// The entries are copied as they are: an offset delta points back within its own
/// pack's entries, which stay together, and a ref delta names its base. Each pack's
/// header and checksum are checked first.
pub fn concatenate(packs: &[&[u8]]) -> Result<Vec<u8>, PackError> {
    let mut count: u32 = 0;
    let mut total: usize = 32;
    for pack in packs {
        let n = exo_git::parse_pack_header(pack).map_err(from_git)?;
        if pack.len() < 32 {
            return Err(corrupt("shorter than a header and a checksum"));
        }
        let body_end = pack.len() - 20;
        let mut sha = Sha1::new();
        sha.update(&pack[..body_end]);
        if sha.finalize()[..] != pack[body_end..] {
            return Err(corrupt("its checksum does not match its contents"));
        }
        count = match count.checked_add(n) {
            Some(c) => c,
            None => {
                return Err(PackError::TooLarge(
                    "more objects than a pack can count".into(),
                ));
            }
        };
        total = match total.checked_add(body_end - 12) {
            Some(t) => t,
            None => return Err(PackError::TooLarge("the packs together".into())),
        };
    }
    let mut out = Vec::with_capacity(total);
    out.extend_from_slice(b"PACK");
    out.extend_from_slice(&2u32.to_be_bytes());
    out.extend_from_slice(&count.to_be_bytes());
    for pack in packs {
        out.extend_from_slice(&pack[12..pack.len() - 20]);
    }
    let mut sha = Sha1::new();
    sha.update(&out);
    let digest = sha.finalize();
    out.extend_from_slice(&digest);
    Ok(out)
}

#[cfg(test)]
mod tests;
