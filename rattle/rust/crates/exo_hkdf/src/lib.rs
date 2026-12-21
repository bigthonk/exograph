//! exo_hkdf: HMAC-SHA256 (RFC 2104) and HKDF-SHA256 (RFC 5869).
//!
//! The TLS 1.3 key schedule (RFC 8446, section 7.1) is HKDF over the suite's hash. The
//! git transport offers one suite, `TLS_CHACHA20_POLY1305_SHA256`, so SHA-256 is the
//! only hash here. `HKDF-Expand-Label` belongs to the TLS crate. See
//! `rattle/CONVENTIONS.md` and `NOTES.md`.
//!
//! Nothing here panics on any input: indices are bounded by loop conditions or fixed
//! array lengths, and `hkdf_expand` refuses an output longer than RFC 5869 allows.

use exo_hash::{SHA256_LEN, Sha256, ct_eq, sha256};

/// The block length of SHA-256, which HMAC pads its key to.
const BLOCK: usize = 64;

/// The longest output of one `hkdf_expand`: 255 blocks (RFC 5869, section 2.3).
pub const HKDF_MAX_OUTPUT: usize = 255 * SHA256_LEN;

/// An HMAC-SHA256 computation in progress: `new`, any number of `update`s, then
/// `finalize`.
#[derive(Clone)]
pub struct HmacSha256 {
    inner: Sha256,
    /// The key, padded to a block, xor 0x5c: the start of the outer hash.
    outer_pad: [u8; BLOCK],
}

impl HmacSha256 {
    /// Starts a MAC under `key`. A key longer than a block is hashed first.
    pub fn new(key: &[u8]) -> HmacSha256 {
        let mut block = [0u8; BLOCK];
        if key.len() > BLOCK {
            let digest = sha256(key);
            let mut i = 0;
            while i < SHA256_LEN {
                block[i] = digest[i];
                i += 1;
            }
        } else {
            let mut i = 0;
            while i < key.len() && i < BLOCK {
                block[i] = key[i];
                i += 1;
            }
        }
        let mut inner_pad = [0u8; BLOCK];
        let mut outer_pad = [0u8; BLOCK];
        let mut i = 0;
        while i < BLOCK {
            inner_pad[i] = block[i] ^ 0x36;
            outer_pad[i] = block[i] ^ 0x5c;
            i += 1;
        }
        let mut inner = Sha256::new();
        inner.update(&inner_pad);
        HmacSha256 { inner, outer_pad }
    }

    /// Appends `data` to the message.
    pub fn update(&mut self, data: &[u8]) {
        self.inner.update(data);
    }

    /// The MAC of everything given to `update`.
    pub fn finalize(self) -> [u8; SHA256_LEN] {
        let inner = self.inner.finalize();
        let mut outer = Sha256::new();
        outer.update(&self.outer_pad);
        outer.update(&inner);
        outer.finalize()
    }
}

impl std::fmt::Debug for HmacSha256 {
    /// Shows nothing of the key.
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("HmacSha256 { .. }")
    }
}

/// HMAC-SHA256 of `data` under `key`.
pub fn hmac_sha256(key: &[u8], data: &[u8]) -> [u8; SHA256_LEN] {
    let mut mac = HmacSha256::new(key);
    mac.update(data);
    mac.finalize()
}

/// True when `tag` is the HMAC-SHA256 of `data` under `key`. The comparison takes the
/// same time wherever the tags differ.
pub fn hmac_sha256_verify(key: &[u8], data: &[u8], tag: &[u8]) -> bool {
    ct_eq(&hmac_sha256(key, data), tag)
}

/// HKDF-Extract (RFC 5869, section 2.2): a pseudorandom key from input keying material.
/// An empty `salt` stands for 32 zero bytes, as the RFC says; HMAC pads both to the same
/// block.
pub fn hkdf_extract(salt: &[u8], ikm: &[u8]) -> [u8; SHA256_LEN] {
    hmac_sha256(salt, ikm)
}

/// Why `hkdf_expand` refused.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum HkdfError {
    /// More than [`HKDF_MAX_OUTPUT`] bytes were asked for.
    OutputTooLong,
}

impl std::fmt::Display for HkdfError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("HKDF output longer than 255 hash lengths")
    }
}

impl std::error::Error for HkdfError {}

/// HKDF-Expand (RFC 5869, section 2.3): fills `out` from the pseudorandom key `prk` and
/// the context `info`. Refuses (and writes nothing) when `out` is longer than
/// [`HKDF_MAX_OUTPUT`].
pub fn hkdf_expand(prk: &[u8], info: &[u8], out: &mut [u8]) -> Result<(), HkdfError> {
    if out.len() > HKDF_MAX_OUTPUT {
        return Err(HkdfError::OutputTooLong);
    }
    let base = HmacSha256::new(prk);
    let mut previous = [0u8; SHA256_LEN];
    let mut have_previous = false;
    let mut written = 0;
    let mut counter: u8 = 1;
    while written < out.len() {
        let mut mac = base.clone();
        if have_previous {
            mac.update(&previous);
        }
        mac.update(info);
        mac.update(&[counter]);
        previous = mac.finalize();
        have_previous = true;
        let mut i = 0;
        while i < SHA256_LEN && written < out.len() {
            out[written] = previous[i];
            written += 1;
            i += 1;
        }
        // At most 255 blocks are made, so the counter reaches 255 at the last one; the
        // wrap after it is never used.
        counter = counter.wrapping_add(1);
    }
    Ok(())
}

#[cfg(test)]
mod tests;
