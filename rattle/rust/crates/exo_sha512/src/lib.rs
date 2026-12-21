//! exo_sha512: SHA-512 and SHA-384 (FIPS 180-4, sections 6.4 and 6.5).
//!
//! The certificate and signature checks of the git transport need them: TLS 1.3
//! certificates and `CertificateVerify` signatures are made with SHA-384 and SHA-512 as
//! well as SHA-256 (`exo_hash`). See `rattle/CONVENTIONS.md` and `NOTES.md`.
//!
//! Nothing here panics on any input: every index is bounded by a loop condition or a
//! fixed array length, and all hash arithmetic is `wrapping_*`.

/// The length of a SHA-512 digest in bytes.
pub const SHA512_LEN: usize = 64;

/// The length of a SHA-384 digest in bytes.
pub const SHA384_LEN: usize = 48;

const BLOCK: usize = 128;

const INIT_512: [u64; 8] = [
    0x6a09e667f3bcc908,
    0xbb67ae8584caa73b,
    0x3c6ef372fe94f82b,
    0xa54ff53a5f1d36f1,
    0x510e527fade682d1,
    0x9b05688c2b3e6c1f,
    0x1f83d9abfb41bd6b,
    0x5be0cd19137e2179,
];

const INIT_384: [u64; 8] = [
    0xcbbb9d5dc1059ed8,
    0x629a292a367cd507,
    0x9159015a3070dd17,
    0x152fecd8f70e5939,
    0x67332667ffc00b31,
    0x8eb44a8768581511,
    0xdb0c2e0d64f98fa7,
    0x47b5481dbefa4fa4,
];

const K: [u64; 80] = [
    0x428a2f98d728ae22,
    0x7137449123ef65cd,
    0xb5c0fbcfec4d3b2f,
    0xe9b5dba58189dbbc,
    0x3956c25bf348b538,
    0x59f111f1b605d019,
    0x923f82a4af194f9b,
    0xab1c5ed5da6d8118,
    0xd807aa98a3030242,
    0x12835b0145706fbe,
    0x243185be4ee4b28c,
    0x550c7dc3d5ffb4e2,
    0x72be5d74f27b896f,
    0x80deb1fe3b1696b1,
    0x9bdc06a725c71235,
    0xc19bf174cf692694,
    0xe49b69c19ef14ad2,
    0xefbe4786384f25e3,
    0x0fc19dc68b8cd5b5,
    0x240ca1cc77ac9c65,
    0x2de92c6f592b0275,
    0x4a7484aa6ea6e483,
    0x5cb0a9dcbd41fbd4,
    0x76f988da831153b5,
    0x983e5152ee66dfab,
    0xa831c66d2db43210,
    0xb00327c898fb213f,
    0xbf597fc7beef0ee4,
    0xc6e00bf33da88fc2,
    0xd5a79147930aa725,
    0x06ca6351e003826f,
    0x142929670a0e6e70,
    0x27b70a8546d22ffc,
    0x2e1b21385c26c926,
    0x4d2c6dfc5ac42aed,
    0x53380d139d95b3df,
    0x650a73548baf63de,
    0x766a0abb3c77b2a8,
    0x81c2c92e47edaee6,
    0x92722c851482353b,
    0xa2bfe8a14cf10364,
    0xa81a664bbc423001,
    0xc24b8b70d0f89791,
    0xc76c51a30654be30,
    0xd192e819d6ef5218,
    0xd69906245565a910,
    0xf40e35855771202a,
    0x106aa07032bbd1b8,
    0x19a4c116b8d2d0c8,
    0x1e376c085141ab53,
    0x2748774cdf8eeb99,
    0x34b0bcb5e19b48a8,
    0x391c0cb3c5c95a63,
    0x4ed8aa4ae3418acb,
    0x5b9cca4f7763e373,
    0x682e6ff3d6b2b8a3,
    0x748f82ee5defb2fc,
    0x78a5636f43172f60,
    0x84c87814a1f0ab72,
    0x8cc702081a6439ec,
    0x90befffa23631e28,
    0xa4506cebde82bde9,
    0xbef9a3f7b2c67915,
    0xc67178f2e372532b,
    0xca273eceea26619c,
    0xd186b8c721c0c207,
    0xeada7dd6cde0eb1e,
    0xf57d4f7fee6ed178,
    0x06f067aa72176fba,
    0x0a637dc5a2c898a6,
    0x113f9804bef90dae,
    0x1b710b35131c471b,
    0x28db77f523047d84,
    0x32caab7b40c72493,
    0x3c9ebe0a15c9bebc,
    0x431d67c49c100d4c,
    0x4cc5d4becb3e42b6,
    0x597f299cfc657e2a,
    0x5fcb6fab3ad6faec,
    0x6c44198c4a475817,
];

/// The state shared by SHA-512 and SHA-384, which differ only in the initial value and
/// the length of the output.
#[derive(Clone, Debug)]
struct Engine {
    state: [u64; 8],
    /// The bytes of the block being filled; `buf[..filled]` is message data.
    buf: [u8; BLOCK],
    /// Always below `BLOCK` between calls.
    filled: usize,
    /// Message bytes taken so far, modulo 2^64. FIPS 180-4 counts bits modulo 2^128;
    /// the count written at the end is this number times 8, as a 128-bit number.
    total: u64,
}

impl Engine {
    fn new(init: [u64; 8]) -> Engine {
        Engine {
            state: init,
            buf: [0u8; BLOCK],
            filled: 0,
            total: 0,
        }
    }

    fn update(&mut self, data: &[u8]) {
        self.total = self.total.wrapping_add(data.len() as u64);
        for b in data {
            self.push_byte(*b);
        }
    }

    /// Pads the message and returns the eight words of the final state.
    fn finish(mut self) -> [u64; 8] {
        // The length in bits as a 128-bit big-endian number (FIPS 180-4, 5.1.2). A u64
        // times 8 is below 2^67, so the product does not wrap.
        let bits = (self.total as u128).wrapping_mul(8);
        self.push_byte(0x80);
        while self.filled != BLOCK - 16 {
            self.push_byte(0);
        }
        let length = bits.to_be_bytes();
        let mut i = 0;
        while i < 16 {
            self.push_byte(length[i]);
            i += 1;
        }
        // The last push filled a block, so `filled` is 0 and `state` is final.
        self.state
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

/// The first `N` bytes (`N` at most 64) of the big-endian encoding of `state`.
fn output<const N: usize>(state: &[u64; 8]) -> [u8; N] {
    let mut out = [0u8; N];
    let mut i = 0;
    while i < N && i < 64 {
        let word = state[i / 8].to_be_bytes();
        out[i] = word[i % 8];
        i += 1;
    }
    out
}

/// A SHA-512 computation in progress: `new`, any number of `update`s, then `finalize`.
#[derive(Clone, Debug)]
pub struct Sha512 {
    engine: Engine,
}

impl Default for Sha512 {
    fn default() -> Sha512 {
        Sha512::new()
    }
}

impl Sha512 {
    /// The state before any input.
    pub fn new() -> Sha512 {
        Sha512 {
            engine: Engine::new(INIT_512),
        }
    }

    /// Appends `data` to the message.
    pub fn update(&mut self, data: &[u8]) {
        self.engine.update(data);
    }

    /// The digest of everything given to `update`.
    pub fn finalize(self) -> [u8; SHA512_LEN] {
        output::<SHA512_LEN>(&self.engine.finish())
    }
}

/// A SHA-384 computation in progress: `new`, any number of `update`s, then `finalize`.
#[derive(Clone, Debug)]
pub struct Sha384 {
    engine: Engine,
}

impl Default for Sha384 {
    fn default() -> Sha384 {
        Sha384::new()
    }
}

impl Sha384 {
    /// The state before any input.
    pub fn new() -> Sha384 {
        Sha384 {
            engine: Engine::new(INIT_384),
        }
    }

    /// Appends `data` to the message.
    pub fn update(&mut self, data: &[u8]) {
        self.engine.update(data);
    }

    /// The digest of everything given to `update`: the first six words of the state.
    pub fn finalize(self) -> [u8; SHA384_LEN] {
        output::<SHA384_LEN>(&self.engine.finish())
    }
}

/// SHA-512 of `bytes`.
pub fn sha512(bytes: &[u8]) -> [u8; SHA512_LEN] {
    let mut h = Sha512::new();
    h.update(bytes);
    h.finalize()
}

/// SHA-384 of `bytes`.
pub fn sha384(bytes: &[u8]) -> [u8; SHA384_LEN] {
    let mut h = Sha384::new();
    h.update(bytes);
    h.finalize()
}

fn small_sigma0(x: u64) -> u64 {
    x.rotate_right(1) ^ x.rotate_right(8) ^ (x >> 7)
}

fn small_sigma1(x: u64) -> u64 {
    x.rotate_right(19) ^ x.rotate_right(61) ^ (x >> 6)
}

fn big_sigma0(x: u64) -> u64 {
    x.rotate_right(28) ^ x.rotate_right(34) ^ x.rotate_right(39)
}

fn big_sigma1(x: u64) -> u64 {
    x.rotate_right(14) ^ x.rotate_right(18) ^ x.rotate_right(41)
}

fn ch(x: u64, y: u64, z: u64) -> u64 {
    (x & y) ^ (!x & z)
}

fn maj(x: u64, y: u64, z: u64) -> u64 {
    (x & y) ^ (x & z) ^ (y & z)
}

/// The message schedule of one block (FIPS 180-4 section 6.4.2, step 1).
fn schedule(block: &[u8; BLOCK]) -> [u64; 80] {
    let mut w = [0u64; 80];
    let mut t = 0;
    while t < 16 {
        let mut bytes = [0u8; 8];
        let mut j = 0;
        while j < 8 {
            bytes[j] = block[t * 8 + j];
            j += 1;
        }
        w[t] = u64::from_be_bytes(bytes);
        t += 1;
    }
    while t < 80 {
        w[t] = small_sigma1(w[t - 2])
            .wrapping_add(w[t - 7])
            .wrapping_add(small_sigma0(w[t - 15]))
            .wrapping_add(w[t - 16]);
        t += 1;
    }
    w
}

/// The compression function: folds one block into `state`.
fn compress(state: &mut [u64; 8], block: &[u8; BLOCK]) {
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
    while t < 80 {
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
mod tests;
