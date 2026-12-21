# exo_hkdf_rt

Native Rattle port of `rattle/rust/crates/exo_hkdf` (issue #10). HMAC-SHA256 (RFC 2104)
and HKDF-SHA256 (RFC 5869). The Bazel target and crate name are `exo_hkdf_rt`.

SHA-256, hex and `ct_eq` come from `//rust/crates/exo_hash`. Differential tests link
`//rust/crates/exo_hkdf` through `test_deps`.

The folder is `exo_hkdf` and the Bazel target is `exo_hkdf_rt`, so the proved build is
`bazel build //rt/crates/exo_hkdf:exo_hkdf_rt`.

## Done

- Same public API as the Rust twin: `HmacSha256` (`new`, `update`, `finalize`, `Clone`,
  and a `Debug` that shows nothing of the key), `hmac_sha256`, `hmac_sha256_verify`,
  `hkdf_extract`, `hkdf_expand`, `HkdfError`, `HKDF_MAX_OUTPUT`.
- `xor_block` is `#[total]`. Its contract says the result is 64 bytes and each byte is
  the input byte xor the pad byte.
- `key_block` says a key of at most 64 bytes is copied and then padded with zeros.
  A longer key is hashed, and bytes 32 to 63 of the block stay zero.
- `hkdf_expand` refuses more than 255 × 32 bytes and then leaves `out` unchanged. On
  success it returns `Ok`. A slice cannot change length, so the length fact in that
  clause is the type's, and the proved content is `Ok` and the refusal.
- While another expand block is still to be written, the counter is between 1 and 255
  and the bytes already written are `32 * (counter - 1)`.
- RFC 4231 cases 1 to 7 (case 5 truncated) and RFC 5869 cases 1 to 3, plus the twin's
  other unit tests, run as `#[test]` functions.
- `differential_matches_rust_twin` checks HMAC, verify, extract, expand, the length
  refusal, the 8160-byte success case, empty salt, keys of 64 and 65 bytes, an empty
  key, an empty output, a wrong or short tag, and streaming splits against
  `//rust/crates/exo_hkdf`.

## Proved

- Memory safety of the crate, including the tests. The proved build exits 0.
- `xor_block`: totality, and the bytewise xor. The length 64 follows from the return type.
- `key_block`: for a short key the copy-and-zero pad, and for a long key a zero tail
  from byte 32. The length 64 follows from the return type.
- `HmacSha256::new`: `outer_pad` is the padded key xor `0x5c`. For a short key that is
  each key byte xor `0x5c`, then `0x5c`. For a long key, bytes 32 to 63 are `0x5c`.
- `hmac_sha256` and `hkdf_extract`: the contracts state length 32, which follows from
  the return type `[u8; 32]`.
- `hkdf_expand`: the RFC 5869 length bound. Over-long output is refused and `out` is
  unchanged. Output within the bound returns `Ok`.
- `hkdf_expand`: while `written` is still below `out`'s length, the counter is in
  1 to 255, so the wrapping increment after the last block is never used as a counter.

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
- The inner pad is the padded key xor `0x36`. `HmacSha256::new` feeds that pad straight
  into `Sha256`, whose state has no contract, so the inner pad is not named in an
  `ensures`. The outer pad is a field of the result, and that one is proved.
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
