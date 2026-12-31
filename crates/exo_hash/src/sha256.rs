//! SHA-256 (FIPS 180-4), in place of the `sha2` crate.

/// The length of a SHA-256 digest in bytes.
pub const SHA256_LEN: usize = 32;

const BLOCK: usize = 64;

const INIT: [u32; 8] = [
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
];

const K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

/// A SHA-256 computation in progress: `new`, any number of `update`s, then `finalize`.
#[derive(Clone, Debug)]
pub struct Sha256 {
    state: [u32; 8],
    /// The bytes of the block being filled; `buf[..filled]` is message data.
    buf: [u8; BLOCK],
    /// Always below `BLOCK` between calls.
    filled: usize,
    /// Message bytes taken so far, modulo 2^64.
    total: u64,
}

impl Default for Sha256 {
    fn default() -> Sha256 {
        Sha256::new()
    }
}

impl Sha256 {
    /// The state before any input.
    pub fn new() -> Sha256 {
        Sha256 {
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
    pub fn finalize(mut self) -> [u8; SHA256_LEN] {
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
        let mut out = [0u8; SHA256_LEN];
        i = 0;
        while i < 8 {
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

/// SHA-256 of `bytes`.
pub fn sha256(bytes: &[u8]) -> [u8; SHA256_LEN] {
    let mut h = Sha256::new();
    h.update(bytes);
    h.finalize()
}

fn small_sigma0(x: u32) -> u32 {
    x.rotate_right(7) ^ x.rotate_right(18) ^ (x >> 3)
}

fn small_sigma1(x: u32) -> u32 {
    x.rotate_right(17) ^ x.rotate_right(19) ^ (x >> 10)
}

fn big_sigma0(x: u32) -> u32 {
    x.rotate_right(2) ^ x.rotate_right(13) ^ x.rotate_right(22)
}

fn big_sigma1(x: u32) -> u32 {
    x.rotate_right(6) ^ x.rotate_right(11) ^ x.rotate_right(25)
}

fn ch(x: u32, y: u32, z: u32) -> u32 {
    (x & y) ^ (!x & z)
}

fn maj(x: u32, y: u32, z: u32) -> u32 {
    (x & y) ^ (x & z) ^ (y & z)
}

/// The message schedule of one block (FIPS 180-4 section 6.2.2, step 1).
fn schedule(block: &[u8; BLOCK]) -> [u32; 64] {
    let mut w = [0u32; 64];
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
    while t < 64 {
        w[t] = small_sigma1(w[t - 2])
            .wrapping_add(w[t - 7])
            .wrapping_add(small_sigma0(w[t - 15]))
            .wrapping_add(w[t - 16]);
        t += 1;
    }
    w
}

/// The compression function: folds one block into `state`.
fn compress(state: &mut [u32; 8], block: &[u8; BLOCK]) {
    let w = schedule(block);
    let mut a = state[0];
    let mut b = state[1];
    let mut c = state[2];
    let mut d = state[3];
    let mut e = state[4];
    let mut f = state[5];
    let mut g = state[6];
    let mut h = state[7];
    let mut t = 0;
    while t < 64 {
        let t1 = h
            .wrapping_add(big_sigma1(e))
            .wrapping_add(ch(e, f, g))
            .wrapping_add(K[t])
            .wrapping_add(w[t]);
        let t2 = big_sigma0(a).wrapping_add(maj(a, b, c));
        h = g;
        g = f;
        f = e;
        e = d.wrapping_add(t1);
        d = c;
        c = b;
        b = a;
        a = t1.wrapping_add(t2);
        t += 1;
    }
    state[0] = state[0].wrapping_add(a);
    state[1] = state[1].wrapping_add(b);
    state[2] = state[2].wrapping_add(c);
    state[3] = state[3].wrapping_add(d);
    state[4] = state[4].wrapping_add(e);
    state[5] = state[5].wrapping_add(f);
    state[6] = state[6].wrapping_add(g);
    state[7] = state[7].wrapping_add(h);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::hex::hex_encode;

    const MSG_448: &[u8] = b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    const MSG_896: &[u8] = b"abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmn\
hijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu";

    fn hex(bytes: &[u8]) -> String {
        hex_encode(&sha256(bytes))
    }

    #[test]
    fn fips_empty() {
        assert_eq!(
            hex(b""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
    }

    #[test]
    fn fips_abc() {
        assert_eq!(
            hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn fips_448_bits() {
        assert_eq!(MSG_448.len() * 8, 448);
        assert_eq!(
            hex(MSG_448),
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
        );
    }

    #[test]
    fn fips_896_bits() {
        assert_eq!(MSG_896.len() * 8, 896);
        assert_eq!(
            hex(MSG_896),
            "cf5b16a778af8380036ce59e7b0492370b249b11e8f07a51afac45037afee9d1"
        );
    }

    #[test]
    fn fips_one_million_a() {
        let mut h = Sha256::new();
        let chunk = [b'a'; 1000];
        for _ in 0..1000 {
            h.update(&chunk);
        }
        assert_eq!(
            hex_encode(&h.finalize()),
            "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"
        );
        assert_eq!(
            hex(&vec![b'a'; 1_000_000]),
            "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"
        );
    }

    /// Lengths around the padding boundaries (55, 56, 63, 64, 65 bytes and two blocks),
    /// checked against `shasum -a 256`.
    #[test]
    fn padding_boundaries() {
        let cases: [(usize, &str); 8] = [
            (
                55,
                "9f4390f8d30c2dd92ec9f095b65e2b9ae9b0a925a5258e241c9f1e910f734318",
            ),
            (
                56,
                "b35439a4ac6f0948b6d6f9e3c6af0f5f590ce20f1bde7090ef7970686ec6738a",
            ),
            (
                57,
                "f13b2d724659eb3bf47f2dd6af1accc87b81f09f59f2b75e5c0bed6589dfe8c6",
            ),
            (
                63,
                "7d3e74a05d7db15bce4ad9ec0658ea98e3f06eeecf16b4c6fff2da457ddc2f34",
            ),
            (
                64,
                "ffe054fe7ae0cb6dc65c3af9b61d5209f439851db43d0ba5997337df154668eb",
            ),
            (
                65,
                "635361c48bb9eab14198e76ea8ab7f1a41685d6ad62aa9146d301d4f17eb0ae0",
            ),
            (
                119,
                "31eba51c313a5c08226adf18d4a359cfdfd8d2e816b13f4af952f7ea6584dcfb",
            ),
            (
                128,
                "6836cf13bac400e9105071cd6af47084dfacad4e5e302c94bfed24e013afb73e",
            ),
        ];
        for (len, want) in cases {
            assert_eq!(hex(&vec![b'a'; len]), want, "{len} bytes");
        }
    }

    fn split_at_every_point(msg: &[u8]) {
        let want = sha256(msg);
        for cut in 0..=msg.len() {
            let mut h = Sha256::new();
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
        let mut h = Sha256::new();
        h.update(b"");
        for b in MSG_896 {
            h.update(&[*b]);
            h.update(b"");
        }
        assert_eq!(h.finalize(), sha256(MSG_896));
    }

    #[test]
    fn streaming_three_way_splits() {
        let msg = MSG_896;
        let want = sha256(msg);
        for first in [0, 1, 55, 56, 63, 64, 65, 111] {
            for second in first..=msg.len() {
                let mut h = Sha256::new();
                h.update(&msg[..first]);
                h.update(&msg[first..second]);
                h.update(&msg[second..]);
                assert_eq!(h.finalize(), want, "{first} {second}");
            }
        }
    }

    #[test]
    fn clone_forks_the_state() {
        let mut h = Sha256::new();
        h.update(b"ab");
        let mut fork = h.clone();
        h.update(b"c");
        fork.update(b"d");
        assert_eq!(h.finalize(), sha256(b"abc"));
        assert_eq!(fork.finalize(), sha256(b"abd"));
        assert_eq!(Sha256::default().finalize(), sha256(b""));
    }
}
