//! RFC 1951: decoding a deflate stream into a buffer that the caller gives.
//!
//! It accepts and refuses the same streams as zlib, and as the reference decoder of
//! Rattle's verified zlib (`examples/zlib/format/src/deflate.rt`), whose notes list where
//! that differs from the RFC.

use crate::Error;
use crate::bits::Bits;
use crate::code::{Code, Shape, shape};
use crate::tables::{
    DISTANCE_BASES, DISTANCE_EXTRAS, LENGTH_BASES, LENGTH_CODE_ORDER, LENGTH_EXTRAS,
};

/// Decodes the deflate stream at the start of `input` into the start of `out`, and gives
/// the counts of bytes written and of bytes read. Bytes after the stream are left alone.
/// It may change the rest of `out`, also when it fails.
///
/// `Invalid` says that no stream starts `input`, and `TooSmall` that `out` filled up
/// before the stream ended.
pub fn inflate(input: &[u8], out: &mut [u8]) -> Result<(usize, usize), Error> {
    let mut bits = Bits::at(0);
    let mut end = 0;
    loop {
        let last = bits.take(input, 1)?;
        let kind = bits.take(input, 2)?;
        end = match kind {
            0 => stored(input, &mut bits, out, end)?,
            1 => fixed(input, &mut bits, out, end)?,
            2 => dynamic(input, &mut bits, out, end)?,
            _ => return Err(Error::Invalid),
        };
        if last == 1 {
            return Ok((end, bits.bytes_taken()));
        }
    }
}

// ---- A stored block (3.2.4)

/// Each of these gets the output so far as `out[..end]`, and gives the new `end`.
fn stored(input: &[u8], bits: &mut Bits, out: &mut [u8], end: usize) -> Result<usize, Error> {
    let at = bits.bytes_taken();
    let Some(rest) = input.get(at..) else {
        return Err(Error::Invalid);
    };
    if rest.len() < 4 {
        return Err(Error::Invalid);
    }
    let len = rest[0] as usize | (rest[1] as usize) << 8;
    let check = rest[2] as usize | (rest[3] as usize) << 8;
    if len + check != 0xffff || rest.len() - 4 < len {
        return Err(Error::Invalid);
    }
    if out.len() - end < len {
        return Err(Error::TooSmall);
    }
    out[end..end + len].copy_from_slice(&rest[4..4 + len]);
    *bits = Bits::at(at + 4 + len);
    Ok(end + len)
}

// ---- The fixed codes (3.2.6)

fn fixed(input: &[u8], bits: &mut Bits, out: &mut [u8], end: usize) -> Result<usize, Error> {
    let mut lengths = [8u8; 288];
    for symbol in 144..256 {
        lengths[symbol] = 9;
    }
    for symbol in 256..280 {
        lengths[symbol] = 7;
    }
    let (Some(literals), Some(distances)) = (Code::new(&lengths), Code::new(&[5; 32])) else {
        return Err(Error::Invalid);
    };
    symbols(&literals, &distances, input, bits, out, end)
}

// ---- Dynamic codes (3.2.7)

fn dynamic(input: &[u8], bits: &mut Bits, out: &mut [u8], end: usize) -> Result<usize, Error> {
    let literal_count = bits.take(input, 5)? + 257;
    let distance_count = bits.take(input, 5)? + 1;
    let length_count = bits.take(input, 4)? + 4;
    if literal_count > 286 || distance_count > 30 {
        return Err(Error::Invalid);
    }

    let mut length_lengths = [0u8; 19];
    for place in 0..length_count {
        length_lengths[LENGTH_CODE_ORDER[place]] = bits.take(input, 3)? as u8;
    }
    if shape(&length_lengths) != Shape::Complete {
        return Err(Error::Invalid);
    }
    let Some(length_code) = Code::new(&length_lengths) else {
        return Err(Error::Invalid);
    };

    let mut lengths = [0u8; 286 + 30];
    let total = literal_count + distance_count;
    runs(&length_code, &mut lengths[..total], input, bits)?;
    let (literals, distances) = lengths[..total].split_at(literal_count);

    let literal_shape = shape(literals);
    if (literal_shape != Shape::Complete && literal_shape != Shape::Lone) || literals[256] == 0 {
        return Err(Error::Invalid);
    }
    let distance_shape = shape(distances);
    if distance_shape == Shape::Incomplete || distance_shape == Shape::Over {
        return Err(Error::Invalid);
    }
    let (Some(literals), Some(distances)) = (Code::new(literals), Code::new(distances)) else {
        return Err(Error::Invalid);
    };
    symbols(&literals, &distances, input, bits, out, end)
}

/// Fills `lengths` with the lengths of both codes, which a run may span. A repeat with
/// no length before it is invalid, and so is a run that passes the end.
fn runs(code: &Code, lengths: &mut [u8], input: &[u8], bits: &mut Bits) -> Result<(), Error> {
    let mut at = 0;
    while at < lengths.len() {
        let symbol = code.symbol(bits, input)?;
        let (value, run) = match symbol {
            0..=15 => (symbol as u8, 1),
            16 => {
                if at == 0 {
                    return Err(Error::Invalid);
                }
                (lengths[at - 1], 3 + bits.take(input, 2)?)
            }
            17 => (0, 3 + bits.take(input, 3)?),
            18 => (0, 11 + bits.take(input, 7)?),
            _ => return Err(Error::Invalid),
        };
        if lengths.len() - at < run {
            return Err(Error::Invalid);
        }
        for _ in 0..run {
            lengths[at] = value;
            at += 1;
        }
    }
    Ok(())
}

// ---- Compressed data (3.2.3, 3.2.5)

/// A block's symbols: each is a byte, the end of the block, or a copy of earlier output.
fn symbols(
    literals: &Code,
    distances: &Code,
    input: &[u8],
    bits: &mut Bits,
    out: &mut [u8],
    mut end: usize,
) -> Result<usize, Error> {
    loop {
        let symbol = literals.symbol(bits, input)?;
        if symbol < 256 {
            if end >= out.len() {
                return Err(Error::TooSmall);
            }
            out[end] = symbol as u8;
            end += 1;
        } else if symbol == 256 {
            return Ok(end);
        } else {
            let len = match_length(symbol, input, bits)?;
            let distance = match_distance(distances.symbol(bits, input)?, input, bits)?;
            if distance > end {
                return Err(Error::Invalid);
            }
            if out.len() - end < len {
                return Err(Error::TooSmall);
            }
            copy_back(out, end, len, distance);
            end += len;
        }
    }
}

/// Extra bits come lowest first (3.1.1). The symbols 286 and 287 have words in the fixed
/// code, and stand for nothing.
fn match_length(symbol: usize, input: &[u8], bits: &mut Bits) -> Result<usize, Error> {
    if symbol < 257 || symbol > 285 {
        return Err(Error::Invalid);
    }
    let extra = bits.take(input, LENGTH_EXTRAS[symbol - 257])?;
    Ok(LENGTH_BASES[symbol - 257] + extra)
}

fn match_distance(symbol: usize, input: &[u8], bits: &mut Bits) -> Result<usize, Error> {
    if symbol > 29 {
        return Err(Error::Invalid);
    }
    let extra = bits.take(input, DISTANCE_EXTRAS[symbol])?;
    Ok(DISTANCE_BASES[symbol] + extra)
}

/// Appends `len` bytes that start `distance` back. A match may reach into itself, and
/// then it goes one byte at a time. The caller checked `1 <= distance <= end` and
/// `end + len <= out.len()`.
fn copy_back(out: &mut [u8], end: usize, len: usize, distance: usize) {
    let from = end - distance;
    if distance >= len {
        out.copy_within(from..from + len, end);
    } else {
        for i in 0..len {
            out[end + i] = out[from + i];
        }
    }
}
