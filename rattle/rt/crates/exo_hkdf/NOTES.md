# exo_hkdf_rt

Native Rattle port of `rattle/rust/crates/exo_hkdf` (issue #10). HMAC-SHA256 (RFC 2104)
and HKDF-SHA256 (RFC 5869). The Bazel target and crate name are `exo_hkdf_rt`.

SHA-256, hex and `ct_eq` come from the proved crate `//rt/crates/exo_hash:exo_hash_rt`,
whose `sha256` is FIPS 180-4. Differential tests link `//rust/crates/exo_hkdf` through
`test_deps`.

The folder is `exo_hkdf` and the Bazel target is `exo_hkdf_rt`, so the proved build is
`bazel build //rt/crates/exo_hkdf:exo_hkdf_rt`.

## Done

- Same public API as the Rust twin: `HmacSha256` (`new`, `update`, `finalize`, `Clone`,
  and a `Debug` that shows nothing of the key), `hmac_sha256`, `hmac_sha256_verify`,
  `hkdf_extract`, `hkdf_expand`, `HkdfError`, `HKDF_MAX_OUTPUT`.
- Every function except the `Debug` and `Display` formatters is `#[total]`.
- `xor_block` says each byte of the result is the input byte xor the pad byte (that it
  has 64 bytes is the return type's).
- `key_block` says a key of at most 64 bytes is copied and then padded with zeros.
  A longer key is hashed, and bytes 32 to 63 of the block stay zero.
- `hkdf_expand` refuses more than 255 × 32 bytes and then leaves `out` unchanged. On
  success it returns `Ok` and writes the RFC 5869 Expand output.
- While another expand block is still to be written, the counter is between 1 and 255
  and the bytes already written are `32 * (counter - 1)`.
- RFC 4231 cases 1 to 7 (case 5 truncated) and RFC 5869 cases 1 to 3, plus the twin's
  other unit tests, run as `#[test]` functions.
- `differential_matches_rust_twin` checks HMAC, verify, extract, expand, the length
  refusal, the 8160-byte success case, empty salt, keys of 64 and 65 bytes, an empty
  key, an empty output, a wrong or short tag, and streaming splits against
  `//rust/crates/exo_hkdf`.
- `random_inputs_match_rust_twin` runs both crates on 600 pseudo-random cases: keys of
  0 to 200 bytes (so both sides of the 64-byte block), messages of 0 to 300 bytes split
  at a uniform point for streaming, a right and a changed tag for `verify`, salts and IKM
  of 0 to 100 bytes, info of 0 to 100 bytes, and outputs of 0 to 300 bytes, with every
  20th case drawn from 8100 to 8200 bytes, across the 8160-byte limit. Each case also
  expands from a pseudorandom key of 0 to 100 bytes, not only the 32-byte one `extract`
  gives.

## Proved

- Memory safety of the crate, including the tests. The proved build exits 0.
- `xor_block`: totality, and the bytewise xor. The length 64 is the return type's, so no
  clause states it.
- `key_block`: for a short key the copy-and-zero pad, and for a long key a zero tail
  from byte 32. The length 64 is the return type's.
- `HmacSha256::new`: the result is `(hmac_inner_start key, hmac_outer_pad key)`.
- `HmacSha256::update`: the inner state absorbs the new bytes, and a later absorb of
  `rest` is the absorb of the concatenation.
- `HmacSha256::finalize`: the result is `hmac_done` of the inner state under the outer pad.
- `hmac_sha256`: `result ≡ specs.hmac_sha256 key data`, which is RFC 2104 over the
  SHA-256 of `exo_hash_rt`: a key longer than a block is hashed, the key is padded to
  64 bytes, and the tag is SHA-256(outer pad ++ SHA-256(inner pad ++ data)). The length
  32 is the return type's. The inner state (`specs.hmac_inner_start`) starts from
  `exo_hash_rt`'s FIPS 180-4 initial value `specs.Constants.sha256_init`, like its
  SHA-256 spec, not from the code's array.
- `hmac_sha256_verify`: true exactly when the tag equals that MAC. `ct_eq` of
  `exo_hash_rt` supplies the comparison.
- `hkdf_extract`: `result ≡ hmac_sha256 salt ikm` (RFC 5869 section 2.2). An empty salt
  gives the same pseudorandom key as 32 zero bytes, because both pad to the same
  64-byte HMAC key.
- `hkdf_expand`: the RFC 5869 length bound. Over-long output is refused and `out` is
  unchanged. Output within the bound returns `Ok` and equals `take len (T(1) ++ … ++ T(N))`,
  where `T(0)` is empty and `T(i) = HMAC(PRK, T(i-1) ++ info ++ i)` (RFC 5869 section 2.3).
- `hkdf_expand`: while `written` is still below `out`'s length, the counter is in
  1 to 255, so the wrapping increment after the last block is never used as a counter.

## Open goals

None. HMAC-SHA256 and HKDF-SHA256 are proved equal to the RFC 2104 and RFC 5869
definitions over the SHA-256 spec of `exo_hash_rt`.

## Library gaps

- `exo_hash_rt` keeps its `absorb-append` proof in its own `proofs/`, which another
  crate cannot import, so `proofs/Stream.antt` proves feed-append and absorb-append again.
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
