//! SHA-1 (FIPS 180-4), for git object ids in SHA-1 repositories, in place of gix's.
//!
//! Plain SHA-1 with no collision detection: see `NOTES.md`.

/// The length of a SHA-1 digest in bytes.
pub const SHA1_LEN: usize = 20;

const BLOCK: usize = 64;

const INIT: [u32; 5] = [0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476, 0xc3d2e1f0];

/// A SHA-1 computation in progress: `new`, any number of `update`s, then `finalize`.
#[derive(Clone, Debug)]
pub struct Sha1 {
    state: [u32; 5],
    /// The bytes of the block being filled; `buf[..filled]` is message data.
    buf: [u8; BLOCK],
    /// Always below `BLOCK` between calls.
    filled: usize,
    /// Message bytes taken so far, modulo 2^64.
    total: u64,
}

impl Default for Sha1 {
    fn default() -> Sha1 {
        Sha1::new()
    }
}

impl Sha1 {
    /// The state before any input.
    pub fn new() -> Sha1 {
        Sha1 {
            state: INIT,
            buf: [0u8; BLOCK],
            filled: 0,
            total: 0,
        }
    }

    /// Appends `data` to the message.
    pub fn update(&mut self, data: &[u8]) {
        self.total = self.total.wrapping_add(data.len() as u64);
        for b in data {
            self.push_byte(*b);
        }
    }

    /// The digest of everything given to `update`.
    pub fn finalize(mut self) -> [u8; SHA1_LEN] {
        // The length in bits, modulo 2^64 as FIPS 180-4 writes it.
        let bits = self.total.wrapping_mul(8);
        self.push_byte(0x80);
        while self.filled != BLOCK - 8 {
            self.push_byte(0);
        }
        let length = bits.to_be_bytes();
        let mut i = 0;
        while i < 8 {
            self.push_byte(length[i]);
            i += 1;
        }
        // The last push filled a block, so `filled` is 0 and `state` is final.
        let mut out = [0u8; SHA1_LEN];
        i = 0;
        while i < 5 {
            let word = self.state[i].to_be_bytes();
            out[i * 4] = word[0];
            out[i * 4 + 1] = word[1];
            out[i * 4 + 2] = word[2];
            out[i * 4 + 3] = word[3];
            i += 1;
        }
        out
    }

    /// Puts one byte in the block and compresses when the block is full. Does not count
    /// the byte in `total`, so padding uses it too.
    fn push_byte(&mut self, b: u8) {
        if self.filled < BLOCK {
            self.buf[self.filled] = b;
            self.filled += 1;
        }
        if self.filled >= BLOCK {
            compress(&mut self.state, &self.buf);
            self.filled = 0;
        }
    }
}

/// SHA-1 of `bytes`.
pub fn sha1(bytes: &[u8]) -> [u8; SHA1_LEN] {
    let mut h = Sha1::new();
    h.update(bytes);
    h.finalize()
}

/// The message schedule of one block (FIPS 180-4 section 6.1.2, step 1).
fn schedule(block: &[u8; BLOCK]) -> [u32; 80] {
    let mut w = [0u32; 80];
    let mut t = 0;
    while t < 16 {
        w[t] = u32::from_be_bytes([
            block[t * 4],
            block[t * 4 + 1],
            block[t * 4 + 2],
            block[t * 4 + 3],
        ]);
        t += 1;
    }
    while t < 80 {
        w[t] = (w[t - 3] ^ w[t - 8] ^ w[t - 14] ^ w[t - 16]).rotate_left(1);
        t += 1;
    }
    w
}

/// The round function and constant of round `t` (FIPS 180-4 sections 4.1.1 and 4.2.1).
fn round_f_k(t: usize, b: u32, c: u32, d: u32) -> (u32, u32) {
    if t < 20 {
        ((b & c) ^ (!b & d), 0x5a827999)
    } else if t < 40 {
        (b ^ c ^ d, 0x6ed9eba1)
    } else if t < 60 {
        ((b & c) ^ (b & d) ^ (c & d), 0x8f1bbcdc)
    } else {
        (b ^ c ^ d, 0xca62c1d6)
    }
}

/// The compression function: folds one block into `state`.
fn compress(state: &mut [u32; 5], block: &[u8; BLOCK]) {
    let w = schedule(block);
    let mut a = state[0];
    let mut b = state[1];
    let mut c = state[2];
    let mut d = state[3];
    let mut e = state[4];
    let mut t = 0;
    while t < 80 {
        let (f, k) = round_f_k(t, b, c, d);
        let temp = a
            .rotate_left(5)
            .wrapping_add(f)
            .wrapping_add(e)
            .wrapping_add(k)
            .wrapping_add(w[t]);
        e = d;
        d = c;
        c = b.rotate_left(30);
        b = a;
        a = temp;
        t += 1;
    }
    state[0] = state[0].wrapping_add(a);
    state[1] = state[1].wrapping_add(b);
    state[2] = state[2].wrapping_add(c);
    state[3] = state[3].wrapping_add(d);
    state[4] = state[4].wrapping_add(e);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::hex::hex_encode;

    const MSG_448: &[u8] = b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    const MSG_896: &[u8] = b"abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmn\
hijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu";

    fn hex(bytes: &[u8]) -> String {
        hex_encode(&sha1(bytes))
    }

    #[test]
    fn fips_empty() {
        assert_eq!(hex(b""), "da39a3ee5e6b4b0d3255bfef95601890afd80709");
    }

    #[test]
    fn fips_abc() {
        assert_eq!(hex(b"abc"), "a9993e364706816aba3e25717850c26c9cd0d89d");
    }

    #[test]
    fn fips_448_bits() {
        assert_eq!(MSG_448.len() * 8, 448);
        assert_eq!(hex(MSG_448), "84983e441c3bd26ebaae4aa1f95129e5e54670f1");
    }

    #[test]
    fn fips_896_bits() {
        assert_eq!(MSG_896.len() * 8, 896);
        assert_eq!(hex(MSG_896), "a49b2446a02c645bf419f995b67091253a04a259");
    }

    #[test]
    fn fips_one_million_a() {
        let mut h = Sha1::new();
        let chunk = [b'a'; 1000];
        for _ in 0..1000 {
            h.update(&chunk);
        }
        assert_eq!(
            hex_encode(&h.finalize()),
            "34aa973cd4c4daa4f61eeb2bdbad27316534016f"
        );
        assert_eq!(
            hex(&vec![b'a'; 1_000_000]),
            "34aa973cd4c4daa4f61eeb2bdbad27316534016f"
        );
    }

    /// Lengths around the padding boundaries, checked against `shasum -a 1`.
    #[test]
    fn padding_boundaries() {
        let cases: [(usize, &str); 8] = [
            (55, "c1c8bbdc22796e28c0e15163d20899b65621d65a"),
            (56, "c2db330f6083854c99d4b5bfb6e8f29f201be699"),
            (57, "f08f24908d682555111be7ff6f004e78283d989a"),
            (63, "03f09f5b158a7a8cdad920bddc29b81c18a551f5"),
            (64, "0098ba824b5c16427bd7a1122a5a442a25ec644d"),
            (65, "11655326c708d70319be2610e8a57d9a5b959d3b"),
            (119, "ee971065aaa017e0632a8ca6c77bb3bf8b1dfc56"),
            (128, "ad5b3fdbcb526778c2839d2f151ea753995e26a0"),
        ];
        for (len, want) in cases {
            assert_eq!(hex(&vec![b'a'; len]), want, "{len} bytes");
        }
    }

    /// What git computes: the id of the empty blob and of a blob holding `hello\n`.
    #[test]
    fn git_blob_ids() {
        assert_eq!(hex(b"blob 0\0"), "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391");
        let mut h = Sha1::new();
        h.update(b"blob 6\0");
        h.update(b"hello\n");
        assert_eq!(
            hex_encode(&h.finalize()),
            "ce013625030ba8dba906f756967f9e9ca394464a"
        );
    }

    fn split_at_every_point(msg: &[u8]) {
        let want = sha1(msg);
        for cut in 0..=msg.len() {
            let mut h = Sha1::new();
            h.update(&msg[..cut]);
            h.update(&msg[cut..]);
            assert_eq!(h.finalize(), want, "cut at {cut} of {}", msg.len());
        }
    }

    #[test]
    fn streaming_split_at_every_boundary() {
        split_at_every_point(b"");
        split_at_every_point(b"abc");
        split_at_every_point(MSG_448);
        split_at_every_point(MSG_896);
        let mut long = Vec::new();
        for i in 0..300u32 {
            long.push((i.wrapping_mul(31) % 251) as u8);
        }
        split_at_every_point(&long);
    }

    #[test]
    fn streaming_one_byte_at_a_time_and_empty_updates() {
        let mut h = Sha1::new();
        h.update(b"");
        for b in MSG_896 {
            h.update(&[*b]);
            h.update(b"");
        }
        assert_eq!(h.finalize(), sha1(MSG_896));
    }

    #[test]
    fn streaming_three_way_splits() {
        let msg = MSG_896;
        let want = sha1(msg);
        for first in [0, 1, 55, 56, 63, 64, 65, 111] {
            for second in first..=msg.len() {
                let mut h = Sha1::new();
                h.update(&msg[..first]);
                h.update(&msg[first..second]);
                h.update(&msg[second..]);
                assert_eq!(h.finalize(), want, "{first} {second}");
            }
        }
    }

    #[test]
    fn clone_forks_the_state() {
        let mut h = Sha1::new();
        h.update(b"ab");
        let mut fork = h.clone();
        h.update(b"c");
        fork.update(b"d");
        assert_eq!(h.finalize(), sha1(b"abc"));
        assert_eq!(fork.finalize(), sha1(b"abd"));
        assert_eq!(Sha1::default().finalize(), sha1(b""));
    }
}
