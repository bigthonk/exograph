//! exo_inflate: zlib (RFC 1950) and deflate (RFC 1951) for reading and writing git
//! objects, with Adler-32 and CRC-32. See `NOTES.md`, and `rattle/CONVENTIONS.md`.
//!
//! The four functions on buffers (`compress`, `decompress`, `deflate`, `inflate`), with
//! `compress_bound` and `Error`, have the signatures of Rattle's verified zlib
//! (`rattle/examples/zlib`, crates `zip` and `codec`), so that it can take their place.
//! The rest is written on top of those and stays as it is after the swap.
//!
//! No function here panics on any input, and none allocates more than its limit allows.

mod bits;
mod checksum;
mod code;
mod deflate;
mod inflate;
mod tables;

#[cfg(test)]
mod tests;
#[cfg(test)]
mod vectors;

pub use checksum::{adler32, adler32_update, crc32, crc32_update};
pub use deflate::{deflate, deflate_bound};
pub use inflate::inflate;

/// Why a stream wasn't decoded.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error {
    /// The input doesn't start with a valid stream: it is malformed, cut short, or its
    /// checksum is wrong.
    Invalid,
    /// The data doesn't fit in the buffer or under the limit. A decoder may also say
    /// this of an invalid stream whose data, as far as it goes, doesn't fit.
    TooSmall,
}

// ---- Buffers that the caller gives: the verified zlib's interface

/// The room that `compress` needs for `len` bytes. No stream that it writes is longer.
pub fn compress_bound(len: usize) -> usize {
    deflate_bound(len).saturating_add(6)
}

/// Writes a zlib stream for `data` at the start of `out`, and gives its length. It may
/// change the rest of `out`. Level 0 only stores, and higher levels, up to 10, take
/// longer and usually give fewer bytes.
///
/// `out` must have `compress_bound(data.len())` bytes. If it has fewer, nothing is
/// written and the result is 0, which is the length of no stream.
pub fn compress(data: &[u8], level: u8, out: &mut [u8]) -> usize {
    if out.len() < compress_bound(data.len()) {
        return 0;
    }
    let (head, body) = out.split_at_mut(2);
    head[0] = CMF;
    head[1] = flg(level);
    let len = deflate(data, level, body);
    if len == 0 || body.len() - len < 4 {
        return 0;
    }
    body[len..len + 4].copy_from_slice(&adler32(data).to_be_bytes());
    2 + len + 4
}

/// Decodes `stream`, which is one whole zlib stream, into the start of `out`, and gives
/// the data's length. It may change the rest of `out`, also when it fails. Bytes after
/// the stream make it invalid: see `decompress_prefix` for those.
pub fn decompress(stream: &[u8], out: &mut [u8]) -> Result<usize, Error> {
    let (len, read) = decompress_prefix(stream, out)?;
    if read != stream.len() {
        return Err(Error::Invalid);
    }
    Ok(len)
}

// ---- What a reader of packs and loose objects needs on top

/// Decodes the zlib stream at the start of `input` into the start of `out`, and gives
/// the counts of bytes written and of bytes read. Whatever follows the stream is left
/// alone, as a pack's entries follow each other with no length between them.
pub fn decompress_prefix(input: &[u8], out: &mut [u8]) -> Result<(usize, usize), Error> {
    if input.len() < 2 || !is_header(input[0], input[1]) {
        return Err(Error::Invalid);
    }
    let body = &input[2..];
    let (len, read) = inflate(body, out)?;
    let Some(trailer) = body.get(read..read + 4) else {
        return Err(Error::Invalid);
    };
    if trailer != adler32(&out[..len]).to_be_bytes().as_slice() {
        return Err(Error::Invalid);
    }
    Ok((len, 2 + read + 4))
}

/// Decodes the zlib stream at the start of `input`, and gives the data with the count
/// of bytes read. Data of more than `limit` bytes is `TooSmall`. It never allocates more
/// than `limit` bytes at once, nor more than about four times the data that the stream
/// really holds, or `FIRST_ROOM`, so a wrong size in a header costs nothing.
///
/// It decodes again from the start when the data outgrows its buffer. A caller that
/// knows and trusts the size does better with `decompress_prefix`.
pub fn decompress_prefix_to_vec(input: &[u8], limit: usize) -> Result<(Vec<u8>, usize), Error> {
    let mut room = limit.min(FIRST_ROOM);
    loop {
        let mut out = vec![0u8; room];
        match decompress_prefix(input, &mut out) {
            Ok((len, read)) => return Ok((trimmed(out, len), read)),
            Err(Error::TooSmall) => {
                if room >= limit {
                    return Err(Error::TooSmall);
                }
                room = limit.min(room.saturating_mul(4));
            }
            Err(Error::Invalid) => return Err(Error::Invalid),
        }
    }
}

/// As `decompress_prefix_to_vec`, for one whole stream: bytes after it make it invalid.
pub fn decompress_to_vec(stream: &[u8], limit: usize) -> Result<Vec<u8>, Error> {
    let (out, read) = decompress_prefix_to_vec(stream, limit)?;
    if read != stream.len() {
        return Err(Error::Invalid);
    }
    Ok(out)
}

/// A zlib stream for `data`. It allocates `compress_bound(data.len())` bytes.
pub fn compress_to_vec(data: &[u8], level: u8) -> Vec<u8> {
    let mut out = vec![0u8; compress_bound(data.len())];
    let len = compress(data, level, &mut out);
    out.truncate(len);
    out
}

/// The first buffer of `decompress_prefix_to_vec`. Most git objects are smaller.
const FIRST_ROOM: usize = 1 << 16;

/// The first `len` bytes of `out`, without keeping a buffer far larger than them.
fn trimmed(mut out: Vec<u8>, len: usize) -> Vec<u8> {
    if len < out.len() / 2 {
        let mut small = Vec::new();
        small.extend_from_slice(&out[..len]);
        return small;
    }
    out.truncate(len);
    out
}

// ---- The header (RFC 1950, 2.2)

/// Deflate, with a window of 32 KiB.
const CMF: u8 = 0x78;

/// FLEVEL, as zlib sets it, and FCHECK.
fn flg(level: u8) -> u8 {
    match level {
        0..=1 => 0x01,
        2..=5 => 0x5e,
        6 => 0x9c,
        _ => 0xda,
    }
}

/// Deflate, a window of at most 32 KiB, a check that holds, and no preset dictionary.
fn is_header(cmf: u8, flg: u8) -> bool {
    cmf % 16 == 8
        && cmf / 16 <= 7
        && (cmf as u32 * 256 + flg as u32).is_multiple_of(31)
        && (flg / 32).is_multiple_of(2)
}
