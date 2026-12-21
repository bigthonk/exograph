# exo_hkdf_rt

Native Rattle port of `rattle/rust/crates/exo_hkdf` (issue #10). HMAC-SHA256 (RFC 2104)
and HKDF-SHA256 (RFC 5869). The Bazel target and crate name are `exo_hkdf_rt`.

SHA-256, hex and `ct_eq` come from `//rust/crates/exo_hash`. Differential tests link
`//rust/crates/exo_hkdf` through `test_deps`.

## Done

- Same public API as the Rust twin: `HmacSha256` (`new`, `update`, `finalize`, `Clone`,
  and a `Debug` that shows nothing of the key), `hmac_sha256`, `hmac_sha256_verify`,
  `hkdf_extract`, `hkdf_expand`, `HkdfError`, `HKDF_MAX_OUTPUT`.
- `xor_block` is `#[total]`. Its contract says the result is 64 bytes and each byte is
  the input byte xor the pad byte.
- `key_block` says a key of at most 64 bytes is copied and then padded with zeros.
- `hkdf_expand` refuses more than 255 × 32 bytes and then leaves `out` unchanged. On
  success it returns `Ok` and keeps `out`'s length.
- RFC 4231 cases 1 to 7 (case 5 truncated) and RFC 5869 cases 1 to 3, plus the twin's
  other unit tests, run as `#[test]` functions.
- `differential_matches_rust_twin` checks HMAC, verify, extract, expand, the length
  refusal, and streaming splits against `//rust/crates/exo_hkdf`.

## Proved

- Memory safety of the crate, including the tests. The proved build exits 0.
- `xor_block`: totality, length 64, and the bytewise xor.
- `key_block`: length 64, and for a short key the copy-and-zero pad.
- `hmac_sha256` and `hkdf_extract`: the result is 32 bytes.
- `hkdf_expand`: the RFC 5869 length bound. Over-long output is refused and `out` is
  unchanged. Output within the bound returns `Ok` and keeps the length.

## Open goals

- HMAC and HKDF equal the RFC 2104 / RFC 5869 definitions as functions of SHA-256.
  `//rust/crates/exo_hash` is a Rust-dialect crate with no SHA-256 contract, so a
  caller cannot name the digest in an `ensures`. The RFC known-answer tests and the
  differential tests check those values.
- Totality of every function that calls `exo_hash`. That crate's root is a `.rs` file,
  so its functions are unconfined (`docs/REFERENCE.md`, "Contracts"), and confined
  code cannot call them. Those callers are `#[unconfined]` and cannot be `#[total]`.
- `hmac_sha256_verify` returns true exactly when the tag equals the MAC. `ct_eq` has
  no contract in the dialect crate.
- An empty salt and a salt of 32 zero bytes give the same extract. Both pad to the
  same 64-byte HMAC key, but the MAC itself depends on SHA-256. The RFC 5869 case 3
  test checks the equality.

## Library gaps

- `//rust/crates/exo_hash` exports no functional contracts. Search:
  `grep -n ensures rattle/rust/crates/exo_hash/src/*.rs` finds none, which is expected
  of a `.rs` crate.
- The dialect twin's `HkdfError` does not implement Rattle `PartialEq`, so the
  differential test uses `is_ok` / `is_err` on the twin's `hkdf_expand` result.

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
