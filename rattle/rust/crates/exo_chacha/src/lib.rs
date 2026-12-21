//! exo_chacha: ChaCha20, Poly1305 and AEAD_CHACHA20_POLY1305 (RFC 8439).
//!
//! The record protection of the git transport's TLS 1.3 client, which offers the one
//! suite `TLS_CHACHA20_POLY1305_SHA256`. ChaCha20 and Poly1305 need no tables and no
//! branches on secret data, so plain code runs in constant time; AES would need a
//! bitsliced implementation to do the same. See `rattle/CONVENTIONS.md` and `NOTES.md`.
//!
//! Nothing here panics on any input: indices are bounded by loop conditions or fixed
//! array lengths, and the limb arithmetic of Poly1305 stays below 2^59 (see `absorb`).

mod aead;
mod chacha20;
mod poly1305;

pub use aead::{AeadError, open, seal};
pub use chacha20::{BLOCK_LEN, CounterOverflow, KEY_LEN, NONCE_LEN, block, xor_in_place};
pub use poly1305::{Poly1305, TAG_LEN, poly1305};

/// The length of a Poly1305 one-time key, which is also the length of a ChaCha20 key.
pub const POLY1305_KEY_LEN: usize = poly1305::KEY_LEN;

#[cfg(test)]
mod tests;
