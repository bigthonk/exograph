# exo_hkdf

HMAC-SHA256 (RFC 2104) and HKDF-SHA256 (RFC 5869), over `exo_hash`'s SHA-256. Part of the
in-process git transport (issue #7): the TLS 1.3 key schedule is HKDF over the suite's
hash, and the transport offers the one suite `TLS_CHACHA20_POLY1305_SHA256`, so SHA-256
is the only hash needed. `HKDF-Expand-Label` (RFC 8446, section 7.1) goes in the TLS
crate.

## Done

- `HmacSha256` (`new`, `update`, `finalize`; `Clone`, and a `Debug` that shows nothing),
  `hmac_sha256`, `hmac_sha256_verify` (constant-time, through `exo_hash::ct_eq`).
- `hkdf_extract` (an empty salt is 32 zero bytes, as the RFC says) and `hkdf_expand`,
  which refuses more than 255 × 32 bytes and then writes nothing.
- 11 tests (`cargo test -p exo_hkdf`): RFC 4231 cases 1 to 7 (case 5 truncated), RFC 5869
  cases 1 to 3, a key of exactly one block against one byte longer, streaming split at
  every point, the expand limit, a wrong or short tag. Expected values are the RFCs',
  also checked with Python's `hmac`.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- No HMAC over SHA-384 or SHA-512: no suite the transport offers uses them.
- Key material is not wiped on drop; Rattle's dialect has no volatile write to do it
  with, and the process is short-lived.

## Public API

```
pub const HKDF_MAX_OUTPUT: usize = 8160;
pub struct HmacSha256;  // new(key), update, finalize -> [u8; 32]
pub fn hmac_sha256(key: &[u8], data: &[u8]) -> [u8; 32];
pub fn hmac_sha256_verify(key: &[u8], data: &[u8], tag: &[u8]) -> bool;
pub fn hkdf_extract(salt: &[u8], ikm: &[u8]) -> [u8; 32];
pub fn hkdf_expand(prk: &[u8], info: &[u8], out: &mut [u8]) -> Result<(), HkdfError>;
pub enum HkdfError { OutputTooLong }
```

## Standard library

Nothing beyond `exo_hash` and `std::error::Error`/`fmt`, which Rattle's library has.

## Worth proving first

No panic on any input; `hkdf_expand` writes exactly `out.len()` bytes or none.
