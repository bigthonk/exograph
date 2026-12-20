//! exo_hash: SHA-256, SHA-1, lowercase hex, constant-time equality and the digests the
//! contract derives from them (note checksums, line ids, short hex ids).
//!
//! Replaces the `sha2` and `subtle` crates and gix's SHA-1 in the Rust reference
//! (`src/util.rs`, `src/access/credential.rs`). See `rattle/CONVENTIONS.md` and
//! `NOTES.md`.
//!
//! Nothing here panics on any input: every index is bounded by a loop condition or a
//! fixed array length, and all hash arithmetic is `wrapping_*`.

mod ct;
mod digest;
mod hex;
mod sha1;
mod sha256;

pub use ct::ct_eq;
pub use digest::{
    checksum_to_string, line_body, line_id, note_checksum, parse_checksum, sha1_hex, sha256_hex,
    sha256_hex_prefix,
};
pub use hex::{hex_decode, hex_decode_array, hex_encode, hex_val, is_lower_hex};
pub use sha1::{SHA1_LEN, Sha1, sha1};
pub use sha256::{SHA256_LEN, Sha256, sha256};
