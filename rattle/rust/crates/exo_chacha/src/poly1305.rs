//! The Poly1305 one-time authenticator (RFC 8439, section 2.5).
//!
//! Arithmetic modulo 2^130 - 5 in five 26-bit limbs, with 64-bit products, after
//! Andrew Moon's public-domain poly1305-donna (32-bit form). Every limb operation is a
//! multiplication, addition, shift or mask: no branch and no index depends on the key or
//! the message, and the final reduction selects with a mask.

/// The length of a Poly1305 key (r then s) in bytes.
pub const KEY_LEN: usize = 32;

/// The length of a Poly1305 tag in bytes.
pub const TAG_LEN: usize = 16;

const MASK26: u64 = 0x3ff_ffff;

fn le32(bytes: &[u8], at: usize) -> u64 {
    let mut word = [0u8; 4];
    let mut i = 0;
    while i < 4 {
        if at + i < bytes.len() {
            word[i] = bytes[at + i];
        }
        i += 1;
    }
    u32::from_le_bytes(word) as u64
}

/// A Poly1305 computation in progress.
#[derive(Clone)]
pub struct Poly1305 {
    /// r, clamped, in 26-bit limbs.
    r: [u64; 5],
    /// The accumulator, in 26-bit limbs (each a little over 26 bits between blocks).
    h: [u64; 5],
    /// s, the second half of the key, as four little-endian words.
    pad: [u64; 4],
    /// A partial block waiting for more bytes; `buf[..filled]` is message data.
    buf: [u8; 16],
    filled: usize,
}

impl std::fmt::Debug for Poly1305 {
    /// Shows nothing of the key or the state.
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Poly1305 { .. }")
    }
}

impl Poly1305 {
    /// Starts a MAC under the one-time `key` (r, clamped as RFC 8439 says, then s).
    pub fn new(key: &[u8; KEY_LEN]) -> Poly1305 {
        let r = [
            le32(key, 0) & 0x3ff_ffff,
            (le32(key, 3) >> 2) & 0x3ff_ff03,
            (le32(key, 6) >> 4) & 0x3ff_c0ff,
            (le32(key, 9) >> 6) & 0x3f0_3fff,
            (le32(key, 12) >> 8) & 0x00f_ffff,
        ];
        let pad = [le32(key, 16), le32(key, 20), le32(key, 24), le32(key, 28)];
        Poly1305 {
            r,
            h: [0; 5],
            pad,
            buf: [0; 16],
            filled: 0,
        }
    }

    /// Appends `data` to the message.
    pub fn update(&mut self, data: &[u8]) {
        for b in data {
            if self.filled < 16 {
                self.buf[self.filled] = *b;
                self.filled += 1;
            }
            if self.filled == 16 {
                let block = self.buf;
                self.absorb(&block, 1 << 24);
                self.filled = 0;
            }
        }
    }

    /// Pads the message with zeros to a multiple of 16 bytes, as the AEAD construction
    /// does between its parts (RFC 8439, section 2.8). Nothing happens on a boundary.
    pub fn pad_to_block(&mut self) {
        if self.filled > 0 {
            while self.filled < 16 {
                self.buf[self.filled] = 0;
                self.filled += 1;
            }
            let block = self.buf;
            self.absorb(&block, 1 << 24);
            self.filled = 0;
        }
    }

    /// The tag of everything given to `update`.
    pub fn finalize(mut self) -> [u8; TAG_LEN] {
        if self.filled > 0 {
            // A short last block gets a 1 byte after it and zeros to 16 bytes, and no
            // 2^128 bit.
            let mut last = [0u8; 16];
            let mut i = 0;
            while i < self.filled && i < 16 {
                last[i] = self.buf[i];
                i += 1;
            }
            if self.filled < 16 {
                last[self.filled] = 1;
            }
            self.absorb(&last, 0);
        }
        self.tag()
    }

    /// h = (h + block + hibit * 2^128) * r mod 2^130 - 5, partly reduced.
    fn absorb(&mut self, m: &[u8; 16], hibit: u64) {
        let [r0, r1, r2, r3, r4] = self.r;
        let s1 = r1 * 5;
        let s2 = r2 * 5;
        let s3 = r3 * 5;
        let s4 = r4 * 5;
        let h0 = self.h[0] + (le32(m, 0) & MASK26);
        let h1 = self.h[1] + ((le32(m, 3) >> 2) & MASK26);
        let h2 = self.h[2] + ((le32(m, 6) >> 4) & MASK26);
        let h3 = self.h[3] + ((le32(m, 9) >> 6) & MASK26);
        let h4 = self.h[4] + ((le32(m, 12) >> 8) | hibit);

        // Each limb of h is below 2^27 and each of r and s below 2^29, so a sum of five
        // products is below 2^59.
        let d0 = h0 * r0 + h1 * s4 + h2 * s3 + h3 * s2 + h4 * s1;
        let mut d1 = h0 * r1 + h1 * r0 + h2 * s4 + h3 * s3 + h4 * s2;
        let mut d2 = h0 * r2 + h1 * r1 + h2 * r0 + h3 * s4 + h4 * s3;
        let mut d3 = h0 * r3 + h1 * r2 + h2 * r1 + h3 * r0 + h4 * s4;
        let mut d4 = h0 * r4 + h1 * r3 + h2 * r2 + h3 * r1 + h4 * r0;

        let mut c = d0 >> 26;
        let mut n0 = d0 & MASK26;
        d1 += c;
        c = d1 >> 26;
        let mut n1 = d1 & MASK26;
        d2 += c;
        c = d2 >> 26;
        let n2 = d2 & MASK26;
        d3 += c;
        c = d3 >> 26;
        let n3 = d3 & MASK26;
        d4 += c;
        c = d4 >> 26;
        let n4 = d4 & MASK26;
        n0 += c * 5;
        c = n0 >> 26;
        n0 &= MASK26;
        n1 += c;
        self.h = [n0, n1, n2, n3, n4];
    }

    /// Fully reduces h, adds s, and writes the low 128 bits.
    fn tag(&self) -> [u8; TAG_LEN] {
        let [mut h0, mut h1, mut h2, mut h3, mut h4] = self.h;
        let mut c = h1 >> 26;
        h1 &= MASK26;
        h2 += c;
        c = h2 >> 26;
        h2 &= MASK26;
        h3 += c;
        c = h3 >> 26;
        h3 &= MASK26;
        h4 += c;
        c = h4 >> 26;
        h4 &= MASK26;
        h0 += c * 5;
        c = h0 >> 26;
        h0 &= MASK26;
        h1 += c;

        // g = h + 5 - 2^130. If that does not borrow, h >= p and the result is g.
        let mut g0 = h0 + 5;
        c = g0 >> 26;
        g0 &= MASK26;
        let mut g1 = h1 + c;
        c = g1 >> 26;
        g1 &= MASK26;
        let mut g2 = h2 + c;
        c = g2 >> 26;
        g2 &= MASK26;
        let mut g3 = h3 + c;
        c = g3 >> 26;
        g3 &= MASK26;
        let g4 = (h4 + c).wrapping_sub(1 << 26);

        // All ones when g4 did not borrow (keep g), zero when it did (keep h).
        let keep_g = (g4 >> 63).wrapping_sub(1);
        let keep_h = !keep_g;
        h0 = (h0 & keep_h) | (g0 & keep_g);
        h1 = (h1 & keep_h) | (g1 & keep_g);
        h2 = (h2 & keep_h) | (g2 & keep_g);
        h3 = (h3 & keep_h) | (g3 & keep_g);
        h4 = (h4 & keep_h) | (g4 & keep_g & MASK26);

        // h mod 2^128 as four 32-bit words, then + s mod 2^128.
        let w0 = (h0 | (h1 << 26)) & 0xffff_ffff;
        let w1 = ((h1 >> 6) | (h2 << 20)) & 0xffff_ffff;
        let w2 = ((h2 >> 12) | (h3 << 14)) & 0xffff_ffff;
        let w3 = ((h3 >> 18) | (h4 << 8)) & 0xffff_ffff;

        let mut out = [0u8; TAG_LEN];
        let words = [w0, w1, w2, w3];
        let mut carry = 0u64;
        let mut i = 0;
        while i < 4 {
            let f = words[i] + self.pad[i] + carry;
            carry = f >> 32;
            let bytes = (f as u32).to_le_bytes();
            out[i * 4] = bytes[0];
            out[i * 4 + 1] = bytes[1];
            out[i * 4 + 2] = bytes[2];
            out[i * 4 + 3] = bytes[3];
            i += 1;
        }
        out
    }
}

/// The Poly1305 tag of `message` under the one-time `key`.
pub fn poly1305(key: &[u8; KEY_LEN], message: &[u8]) -> [u8; TAG_LEN] {
    let mut mac = Poly1305::new(key);
    mac.update(message);
    mac.finalize()
}
