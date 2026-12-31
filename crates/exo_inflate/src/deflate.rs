//! RFC 1951: writing a deflate stream. Level 0 stores. Higher levels write one block
//! with the fixed codes, from a greedy search for repeats along hash chains, and fall
//! back to stored blocks when that is no shorter.
//!
//! The search only decides which matches to try. `emit` compares every match against
//! the data before it is written, so a poor search gives a longer stream and never a
//! wrong one.

use crate::code::reversed;
use crate::tables::{
    DISTANCE_BASES, DISTANCE_EXTRAS, LENGTH_BASES, LENGTH_EXTRAS, MAX_MATCH, MIN_MATCH, WINDOW,
};

/// The most bytes that one stored block holds.
const STORED_MAX: usize = 65535;

const HASH_BITS: u32 = 15;
const HASH_SIZE: usize = 1 << HASH_BITS;

/// Stored blocks for `len` bytes take no more bytes than this, and no stream that
/// `deflate` writes is longer.
pub fn deflate_bound(len: usize) -> usize {
    len.saturating_add(5 * (len / STORED_MAX + 1))
}

/// Writes a deflate stream for `data` at the start of `out`, and gives its length. It
/// may change the rest of `out`.
///
/// `out` must have `deflate_bound(data.len())` bytes. If it has fewer, nothing is
/// written and the result is 0, which is the length of no stream.
pub fn deflate(data: &[u8], level: u8, out: &mut [u8]) -> usize {
    let bound = deflate_bound(data.len());
    if out.len() < bound {
        return 0;
    }
    let stored_len = data.len() + 5 * stored_blocks(data.len());
    // Positions are kept as `u32`, plus one.
    if level > 0 && data.len() < u32::MAX as usize {
        // One byte fewer than stored blocks take, so that a result is a gain.
        let room = &mut out[..stored_len - 1];
        if let Some(len) = fixed(data, level, room) {
            return len;
        }
    }
    stored(data, out)
}

// ---- Stored blocks (3.2.4)

fn stored_blocks(len: usize) -> usize {
    if len == 0 {
        1
    } else {
        (len - 1) / STORED_MAX + 1
    }
}

/// The caller checked that `out` has room.
fn stored(data: &[u8], out: &mut [u8]) -> usize {
    let mut from = 0;
    let mut to = 0;
    loop {
        let len = STORED_MAX.min(data.len() - from);
        let last = from + len == data.len();
        out[to] = if last { 1 } else { 0 };
        out[to + 1] = (len & 0xff) as u8;
        out[to + 2] = (len >> 8) as u8;
        out[to + 3] = (!len & 0xff) as u8;
        out[to + 4] = ((!len >> 8) & 0xff) as u8;
        out[to + 5..to + 5 + len].copy_from_slice(&data[from..from + len]);
        from += len;
        to += 5 + len;
        if last {
            return to;
        }
    }
}

// ---- Writing bits

/// Writes bits into `out`, lowest first. Once a byte doesn't fit it is `full`, and
/// drops the rest.
struct Sink<'a> {
    out: &'a mut [u8],
    at: usize,
    word: u64,
    count: u32,
    full: bool,
}

impl Sink<'_> {
    /// Appends the lowest `n` bits of `value`, which has no higher bit set. `n` is at
    /// most 32.
    fn put(&mut self, value: usize, n: u32) {
        self.word |= (value as u64) << self.count;
        self.count += n;
        while self.count >= 8 {
            self.byte();
        }
    }

    /// Moves the lowest loaded byte to `out`.
    fn byte(&mut self) {
        if self.at < self.out.len() {
            self.out[self.at] = (self.word & 0xff) as u8;
            self.at += 1;
        } else {
            self.full = true;
        }
        self.word >>= 8;
        self.count = self.count.saturating_sub(8);
    }

    /// Fills the last byte with zeros. The length, unless a byte was dropped.
    fn finish(mut self) -> Option<usize> {
        if self.count > 0 {
            self.byte();
        }
        if self.full { None } else { Some(self.at) }
    }
}

// ---- One block with the fixed codes (3.2.6)

/// The stream's length, or `None` if it doesn't fit in `out`.
fn fixed(data: &[u8], level: u8, out: &mut [u8]) -> Option<usize> {
    let mut sink = Sink {
        out,
        at: 0,
        word: 0,
        count: 0,
        full: false,
    };
    // BFINAL, then BTYPE 01.
    sink.put(1, 1);
    sink.put(1, 2);
    let mut chains = Chains::new(tries(level));
    let mut at = 0;
    while at < data.len() && !sink.full {
        let (len, distance) = chains.longest(data, at);
        let step = emit(&mut sink, data, at, len, distance);
        for _ in 0..step {
            chains.enter(data, at);
            at += 1;
        }
    }
    literal_or_length(&mut sink, 256);
    sink.finish()
}

/// Writes a match if it is one, and the byte at `at` otherwise. Gives how many bytes of
/// the data that covers. The caller checked `at < data.len()`.
fn emit(sink: &mut Sink, data: &[u8], at: usize, len: usize, distance: usize) -> usize {
    if is_match(data, at, len, distance) {
        let l = length_symbol(len);
        literal_or_length(sink, 257 + l);
        sink.put(len - LENGTH_BASES[l], LENGTH_EXTRAS[l]);
        let d = distance_symbol(distance);
        sink.put(reversed(d, 5), 5);
        sink.put(distance - DISTANCE_BASES[d], DISTANCE_EXTRAS[d]);
        len
    } else {
        literal_or_length(sink, data[at] as usize);
        1
    }
}

/// Whether the `len` bytes at `at` repeat those `distance` back, within the format's limits.
fn is_match(data: &[u8], at: usize, len: usize, distance: usize) -> bool {
    if !(MIN_MATCH..=MAX_MATCH).contains(&len) || !(1..=WINDOW).contains(&distance) {
        return false;
    }
    if distance > at || data.len() - at < len {
        return false;
    }
    for i in 0..len {
        if data[at + i] != data[at + i - distance] {
            return false;
        }
    }
    true
}

/// The word of a symbol below 288, highest bit first.
fn literal_or_length(sink: &mut Sink, symbol: usize) {
    let (word, len) = match symbol {
        0..=143 => (0x30 + symbol, 8),
        144..=255 => (0x190 + (symbol - 144), 9),
        256..=279 => (symbol - 256, 7),
        _ => (0xc0 + (symbol - 280), 8),
    };
    sink.put(reversed(word, len), len as u32);
}

/// The index of the last base that is at most `len`, which is at least 3.
fn length_symbol(len: usize) -> usize {
    let mut symbol = LENGTH_BASES.len() - 1;
    while symbol > 0 && LENGTH_BASES[symbol] > len {
        symbol -= 1;
    }
    symbol
}

/// The index of the last base that is at most `distance`, which is at least 1.
fn distance_symbol(distance: usize) -> usize {
    let mut symbol = DISTANCE_BASES.len() - 1;
    while symbol > 0 && DISTANCE_BASES[symbol] > distance {
        symbol -= 1;
    }
    symbol
}

// ---- The search

/// How many earlier positions a level tries at each byte.
fn tries(level: u8) -> usize {
    match level {
        0..=1 => 4,
        2..=5 => 16,
        6..=8 => 64,
        _ => 256,
    }
}

/// For each hash of three bytes, the last position that had it, and for each position
/// in the window, the one before it with the same hash. Positions are stored plus one,
/// and 0 says that there is none.
struct Chains {
    head: Vec<u32>,
    before: Vec<u32>,
    tries: usize,
}

impl Chains {
    fn new(tries: usize) -> Chains {
        Chains {
            head: vec![0; HASH_SIZE],
            before: vec![0; WINDOW],
            tries,
        }
    }

    /// The hash of the three bytes at `at`, if the data has them.
    fn hash(data: &[u8], at: usize) -> Option<usize> {
        if data.len() - at < MIN_MATCH {
            return None;
        }
        let three = (data[at] as u32) << 16 | (data[at + 1] as u32) << 8 | data[at + 2] as u32;
        Some((three.wrapping_mul(0x9e37_79b1) >> (32 - HASH_BITS)) as usize)
    }

    /// Records the position `at`, which is below `u32::MAX`.
    fn enter(&mut self, data: &[u8], at: usize) {
        if let Some(hash) = Chains::hash(data, at) {
            self.before[at % WINDOW] = self.head[hash];
            self.head[hash] = at as u32 + 1;
        }
    }

    /// The longest repeat found for the bytes at `at`, as a length and a distance. The
    /// length is 0 if there is none. `emit` checks the answer.
    fn longest(&self, data: &[u8], at: usize) -> (usize, usize) {
        let Some(hash) = Chains::hash(data, at) else {
            return (0, 0);
        };
        let most = MAX_MATCH.min(data.len() - at);
        let mut best = (0, 0);
        let mut link = self.head[hash] as usize;
        for _ in 0..self.tries {
            // A slot of `before` is reused once the window has passed, so a link that
            // doesn't lead back is stale.
            if link == 0 || link > at || at - (link - 1) > WINDOW {
                break;
            }
            let from = link - 1;
            let len = common(data, from, at, most);
            if len > best.0 {
                best = (len, at - from);
                if len == most {
                    break;
                }
            }
            let next = self.before[from % WINDOW] as usize;
            if next >= link {
                break;
            }
            link = next;
        }
        if best.0 < MIN_MATCH { (0, 0) } else { best }
    }
}

/// How many bytes at `from` and at `at` agree, up to `most`. The caller checked
/// `from < at` and `at + most <= data.len()`.
fn common(data: &[u8], from: usize, at: usize, most: usize) -> usize {
    let mut len = 0;
    while len < most && data[from + len] == data[at + len] {
        len += 1;
    }
    len
}
