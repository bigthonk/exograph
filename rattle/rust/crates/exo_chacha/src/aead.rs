//! AEAD_CHACHA20_POLY1305 (RFC 8439, section 2.8), the AEAD of the TLS 1.3 suite
//! `TLS_CHACHA20_POLY1305_SHA256`.

use crate::chacha20::{self, KEY_LEN, NONCE_LEN};
use crate::poly1305::{self, Poly1305, TAG_LEN};
use exo_hash::ct_eq;

/// Why `seal` or `open` refused. Neither says more: an attacker learns nothing from
/// which check failed.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum AeadError {
    /// The tag does not match: the data or the additional data was changed, or the key
    /// or nonce is wrong. The buffer is left as it was.
    BadTag,
    /// The plaintext is longer than RFC 8439 allows under one nonce (about 256 GiB).
    TooLong,
}

impl std::fmt::Display for AeadError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            AeadError::BadTag => f.write_str("authentication failed"),
            AeadError::TooLong => f.write_str("message too long for one nonce"),
        }
    }
}

impl std::error::Error for AeadError {}

/// The one-time Poly1305 key: the first 32 bytes of block 0 (RFC 8439, section 2.6).
fn mac_key(key: &[u8; KEY_LEN], nonce: &[u8; NONCE_LEN]) -> [u8; poly1305::KEY_LEN] {
    let block = chacha20::block(key, 0, nonce);
    let mut out = [0u8; poly1305::KEY_LEN];
    let mut i = 0;
    while i < poly1305::KEY_LEN {
        out[i] = block[i];
        i += 1;
    }
    out
}

/// The tag over the additional data and the ciphertext, each padded to 16 bytes, then
/// both lengths as little-endian 64-bit numbers.
fn tag(
    key: &[u8; KEY_LEN],
    nonce: &[u8; NONCE_LEN],
    aad: &[u8],
    ciphertext: &[u8],
) -> [u8; TAG_LEN] {
    let mut mac = Poly1305::new(&mac_key(key, nonce));
    mac.update(aad);
    mac.pad_to_block();
    mac.update(ciphertext);
    mac.pad_to_block();
    mac.update(&(aad.len() as u64).to_le_bytes());
    mac.update(&(ciphertext.len() as u64).to_le_bytes());
    mac.finalize()
}

/// Encrypts `data` in place and returns the tag over `aad` and the ciphertext.
pub fn seal(
    key: &[u8; KEY_LEN],
    nonce: &[u8; NONCE_LEN],
    aad: &[u8],
    data: &mut [u8],
) -> Result<[u8; TAG_LEN], AeadError> {
    if chacha20::xor_in_place(key, 1, nonce, data).is_err() {
        return Err(AeadError::TooLong);
    }
    Ok(tag(key, nonce, aad, data))
}

/// Checks `received` against `aad` and the ciphertext in `data`, then decrypts `data` in
/// place. The tags are compared in constant time, and nothing is decrypted unless they
/// match: on any error `data` is left as it was.
pub fn open(
    key: &[u8; KEY_LEN],
    nonce: &[u8; NONCE_LEN],
    aad: &[u8],
    data: &mut [u8],
    received: &[u8],
) -> Result<(), AeadError> {
    let expected = tag(key, nonce, aad, data);
    if !ct_eq(&expected, received) {
        return Err(AeadError::BadTag);
    }
    match chacha20::xor_in_place(key, 1, nonce, data) {
        Ok(()) => Ok(()),
        Err(_) => Err(AeadError::TooLong),
    }
}
