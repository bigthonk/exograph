//! The pack index, version 2 (git's `gitformat-pack`): the signature and version, a
//! fan-out table of 256 counts, the sorted ids, their CRC-32s, their offsets (31 bits,
//! or an index into a table of 64-bit offsets), the pack's checksum, and the index's
//! own SHA-1.

use crate::Entry;
use exo_hash::Sha1;

/// The first four bytes of a version 2 index.
pub const IDX_SIGNATURE: [u8; 4] = [0xff, 0x74, 0x4f, 0x63];

/// The index of `entries`, which are sorted by id with no id twice.
pub fn write(entries: &[Entry], pack_checksum: &[u8; 20]) -> Vec<u8> {
    let mut out = Vec::with_capacity(8 + 1024 + entries.len() * 28 + 40);
    out.extend_from_slice(&IDX_SIGNATURE);
    out.extend_from_slice(&2u32.to_be_bytes());
    let mut fanout = [0u32; 256];
    for e in entries {
        fanout[e.oid.first_byte() as usize] += 1;
    }
    let mut total = 0u32;
    for count in fanout {
        total += count;
        out.extend_from_slice(&total.to_be_bytes());
    }
    for e in entries {
        out.extend_from_slice(e.oid.as_bytes());
    }
    for e in entries {
        out.extend_from_slice(&e.crc32.to_be_bytes());
    }
    let mut large: Vec<u64> = Vec::new();
    for e in entries {
        if e.offset < 0x8000_0000 {
            out.extend_from_slice(&(e.offset as u32).to_be_bytes());
        } else {
            out.extend_from_slice(&(0x8000_0000 | large.len() as u32).to_be_bytes());
            large.push(e.offset);
        }
    }
    for offset in large {
        out.extend_from_slice(&offset.to_be_bytes());
    }
    out.extend_from_slice(pack_checksum);
    let mut sha = Sha1::new();
    sha.update(&out);
    let digest = sha.finalize();
    out.extend_from_slice(&digest);
    out
}
