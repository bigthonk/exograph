//! Reading a deflate stream's bits: the lowest bit of each byte comes first (RFC 1951, 3.1.1).

use crate::Error;

/// A position in the input. `word` holds `count` bits that were loaded and not yet taken,
/// lowest first, and every higher bit of it is zero. `next` is the first byte not loaded.
#[derive(Clone, Copy, Debug)]
pub struct Bits {
    word: u64,
    count: u32,
    next: usize,
}

impl Bits {
    /// At the start of the byte `at`.
    pub fn at(at: usize) -> Bits {
        Bits {
            word: 0,
            count: 0,
            next: at,
        }
    }

    /// Loads whole bytes while there is room and input. Afterwards at least 57 bits are
    /// loaded, or all that the input has.
    pub fn refill(&mut self, input: &[u8]) {
        while self.count <= 56 && self.next < input.len() {
            self.word |= (input[self.next] as u64) << self.count;
            self.count += 8;
            self.next += 1;
        }
    }

    /// The loaded bits, with zeros above them.
    pub fn peek(&self) -> u64 {
        self.word
    }

    /// Drops `n` loaded bits. A stream that ends before them is invalid.
    pub fn skip(&mut self, n: u32) -> Result<(), Error> {
        if n > self.count || n >= 64 {
            return Err(Error::Invalid);
        }
        self.word >>= n;
        self.count -= n;
        Ok(())
    }

    /// The next `n` bits as a number, the first bit lowest. `n` is at most 16.
    pub fn take(&mut self, input: &[u8], n: u32) -> Result<usize, Error> {
        if n > 16 {
            return Err(Error::Invalid);
        }
        self.refill(input);
        let value = (self.word & ((1u64 << n) - 1)) as usize;
        self.skip(n)?;
        Ok(value)
    }

    /// How many bytes of the input have had a bit taken. The bits that fill the last such
    /// byte are dropped.
    pub fn bytes_taken(&self) -> usize {
        self.next - (self.count / 8) as usize
    }
}
