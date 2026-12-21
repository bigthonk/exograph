# exo_sha512

SHA-512 and SHA-384 (FIPS 180-4), streaming and one-shot. Part of the in-process git
transport (issue #7): the TLS 1.3 client checks certificate and `CertificateVerify`
signatures made with SHA-384 and SHA-512 (github.com's chain ends in a P-384 root that
signs with SHA-384). The Rust reference has no counterpart: it fetches with system git.

## Done

- `Sha512`, `Sha384` (`new`, `update`, `finalize`), `sha512`, `sha384`. One engine, two
  initial values; SHA-384 is the first 48 bytes.
- All hash arithmetic is `wrapping_*`; the only plain `+`/`-`/`*` are on indices bounded
  by a constant.
- 6 tests (`cargo test -p exo_sha512`): the FIPS examples (empty, `abc`, 896-bit, one
  million `a`) for both, lengths around the padding boundary (111 to 256 bytes),
  streaming split at every point of 300 bytes, and a cloned state. Expected digests
  checked against Python's `hashlib`.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- Bytes go through the block buffer one at a time, as in `exo_hash`. Fast enough for
  certificates and handshakes, which is all it hashes.
- SHA-512/t and SHA-224 are not here; nothing needs them.

## Public API

```
pub const SHA512_LEN: usize = 64;
pub const SHA384_LEN: usize = 48;
pub struct Sha512; pub struct Sha384;   // Clone, Debug, Default; new, update, finalize
pub fn sha512(bytes: &[u8]) -> [u8; 64];
pub fn sha384(bytes: &[u8]) -> [u8; 48];
```

## Standard library

`u64::rotate_right`, `wrapping_add`, `to_be_bytes`, `from_be_bytes`, `u128::wrapping_mul`
and `to_be_bytes`: all in Rattle's library (`grep -RnE 'fn NAME\b' library/core/src`).

## Worth proving first

No panic on any input; `finalize` leaves `filled` at 0 (the padding ends on a block).
