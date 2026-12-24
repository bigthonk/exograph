//! RFC 1951, 3.2.2: a prefix code, given by the lengths of its symbols' words.
//! The length 0 says that the symbol has no word.

use crate::Error;
use crate::bits::Bits;

/// No word is longer.
pub const MAX_BITS: usize = 15;

/// No code has more symbols: the fixed literal/length code has 288.
pub const MAX_SYMBOLS: usize = 288;

/// Words of up to this many bits are found by one lookup.
const FAST_BITS: u32 = 9;
const FAST_SIZE: usize = 1 << FAST_BITS;

/// How much of the space of words a code takes.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Shape {
    /// Every string of bits starts with exactly one word.
    Complete,
    /// One word, of one bit.
    Lone,
    /// No word at all.
    Empty,
    /// Any other incomplete code.
    Incomplete,
    /// More words than fit, a length over 15, or too many symbols: not a prefix code.
    Over,
}

/// Classifies the lengths by Kraft's sum, times 2^15: a word of `len` bits begins
/// 2^(15 - len) of the strings of 15 bits.
pub fn shape(lengths: &[u8]) -> Shape {
    if lengths.len() > MAX_SYMBOLS {
        return Shape::Over;
    }
    let mut used: usize = 0;
    let mut ones = 0;
    for &len in lengths {
        let len = len as usize;
        if len > MAX_BITS {
            return Shape::Over;
        }
        if len != 0 {
            used += (1usize << MAX_BITS) >> len;
        }
        if len == 1 {
            ones += 1;
        }
    }
    let whole = 1usize << MAX_BITS;
    if used > whole {
        Shape::Over
    } else if used == whole {
        Shape::Complete
    } else if used == 0 {
        Shape::Empty
    } else if used == whole / 2 && ones == 1 {
        Shape::Lone
    } else {
        Shape::Incomplete
    }
}

/// A decoder for one code.
///
/// `symbols` lists the symbols that have a word, by length and then by value, which is
/// the order of their words (3.2.2). `count[len]` is how many have that length.
/// `fast[w]`, for the next `FAST_BITS` bits `w` of the stream, is `symbol << 4 | len` if a
/// word of at most that many bits starts there, and 0 otherwise.
pub struct Code {
    fast: [u16; FAST_SIZE],
    count: [u16; MAX_BITS + 1],
    symbols: [u16; MAX_SYMBOLS],
}

impl Code {
    /// The decoder of the code with these lengths, or `None` if its shape is `Over`.
    /// An incomplete code is built too: the bits that are no word decode as invalid.
    pub fn new(lengths: &[u8]) -> Option<Code> {
        if shape(lengths) == Shape::Over {
            return None;
        }
        let mut code = Code {
            fast: [0; FAST_SIZE],
            count: [0; MAX_BITS + 1],
            symbols: [0; MAX_SYMBOLS],
        };
        for &len in lengths {
            if len != 0 {
                code.count[len as usize] += 1;
            }
        }
        // Where each length's symbols start in `symbols`, and its least word.
        let mut place = [0usize; MAX_BITS + 1];
        let mut word = [0usize; MAX_BITS + 1];
        for len in 1..MAX_BITS + 1 {
            let before = code.count[len - 1] as usize;
            place[len] = place[len - 1] + before;
            word[len] = (word[len - 1] + before) * 2;
        }
        for (symbol, &length) in lengths.iter().enumerate() {
            let len = length as usize;
            if len == 0 {
                continue;
            }
            code.symbols[place[len]] = symbol as u16;
            place[len] += 1;
            if len <= FAST_BITS as usize {
                code.spread(reversed(word[len], len), len, symbol);
            }
            word[len] += 1;
        }
        Some(code)
    }

    /// Enters a short word at every index of `fast` that starts with it.
    fn spread(&mut self, first: usize, len: usize, symbol: usize) {
        let entry = (symbol << 4 | len) as u16;
        let mut at = first;
        while at < FAST_SIZE {
            self.fast[at] = entry;
            at += 1 << len;
        }
    }

    /// Takes the symbol whose word comes next. Bits that are no word, and a word that
    /// the input ends in, are invalid.
    pub fn symbol(&self, bits: &mut Bits, input: &[u8]) -> Result<usize, Error> {
        bits.refill(input);
        let ahead = bits.peek();
        let entry = self.fast[(ahead as usize) & (FAST_SIZE - 1)];
        if entry != 0 {
            bits.skip((entry & 15) as u32)?;
            return Ok((entry >> 4) as usize);
        }
        let (symbol, len) = self.walk(ahead)?;
        bits.skip(len)?;
        Ok(symbol)
    }

    /// Reads a word one bit at a time. Words of one length are consecutive numbers, so
    /// `word` is one of them if it is below `least + count`.
    fn walk(&self, mut ahead: u64) -> Result<(usize, u32), Error> {
        let mut word = 0usize;
        let mut least = 0usize;
        let mut place = 0usize;
        for len in 1..MAX_BITS + 1 {
            word |= (ahead & 1) as usize;
            ahead >>= 1;
            let count = self.count[len] as usize;
            if word >= least && word - least < count {
                return match self.symbols.get(place + (word - least)) {
                    Some(&symbol) => Ok((symbol as usize, len as u32)),
                    None => Err(Error::Invalid),
                };
            }
            place += count;
            least = (least + count) * 2;
            word *= 2;
        }
        Err(Error::Invalid)
    }
}

/// The lowest `len` bits of `word`, in the opposite order: the stream gives a word's
/// highest bit first (3.1.1).
pub fn reversed(word: usize, len: usize) -> usize {
    let mut from = word;
    let mut to = 0;
    for _ in 0..len {
        to = (to * 2) | (from & 1);
        from >>= 1;
    }
    to
}
