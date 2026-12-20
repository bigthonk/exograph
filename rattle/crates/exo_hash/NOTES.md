# exo_hash

SHA-256, SHA-1, lowercase hex, constant-time equality and the digests the contract derives
from them. Replaces the `sha2` and `subtle` crates and gix's SHA-1 in the Rust reference.

## Done

- `sha256.rs`, `sha1.rs`: FIPS 180-4, streaming and one-shot. All hash arithmetic is
  `wrapping_*`; the only plain `+`/`-`/`*` are on loop indices bounded by a constant.
- `hex.rs`: the reference's `hex_encode`, `hex_decode`, `is_lower_hex` (`src/util.rs`),
  plus `hex_val` (private there) and an allocation-free `hex_decode_array`.
- `ct.rs`: `ct_eq`, for `same_hash` in `src/access/credential.rs`.
- `digest.rs`: `sha256_hex`, `note_checksum`, `checksum_to_string`, `parse_checksum`,
  `line_body`, `line_id` ported from `src/util.rs`, plus `sha1_hex` and
  `sha256_hex_prefix`.
- 39 tests, `cargo test -p exo_hash` and `cargo clippy --all-targets` clean. Ported from
  the reference: `hex_round_trip`, `checksums`, `line_id_matches_the_contract_example`.
  FIPS vectors for both hashes (empty, `abc`, 448-bit, 896-bit, one million `a`), lengths
  around the padding boundary (checked against `shasum`), two git blob ids (checked
  against `git hash-object`), streaming split at every point of five inputs.

## Not done

- Not compiled by Rattle (no builder yet); no contracts, `specs/` and `proofs/` are empty.
- The rest of `src/util.rs` that calls SHA-256 stays with its owners and should call
  this crate: `author_id` and the other `[..8]` id (`sha256_hex_prefix(x, 8)`), the
  `[..12]` session-derived id (`..., 12)`), `Credential::log_ref` (`..., 16)`),
  `mcp/cursor.rs` digests, `Oid` (a git type; `Oid::from_hex` is `hex_decode` after a
  length check of 40 or 64), `random_hex` (needs a random source).
- No git object helper (`"<kind> <len>\0"` header): the git crate can feed the header
  and the body to `Sha1`/`Sha256::update`.
- No HMAC, no SHA-512; the reference uses neither.

## Public API

```
pub const SHA256_LEN: usize = 32;
pub struct Sha256;            // Clone, Debug, Default
  Sha256::new() -> Sha256
  update(&mut self, data: &[u8])
  finalize(self) -> [u8; 32]
pub fn sha256(bytes: &[u8]) -> [u8; 32]

pub const SHA1_LEN: usize = 20;
pub struct Sha1;              // same shape, finalize(self) -> [u8; 20]
pub fn sha1(bytes: &[u8]) -> [u8; 20]

pub fn hex_encode(bytes: &[u8]) -> String                      // lowercase
pub fn hex_decode(hex: &str) -> Option<Vec<u8>>                // 0-9a-f only, even length
pub fn hex_decode_array<const N: usize>(hex: &str) -> Option<[u8; N]>   // exactly 2N digits
pub fn hex_val(c: u8) -> Option<u8>
pub fn is_lower_hex(s: &str) -> bool                           // not empty, 0-9a-f only

pub fn ct_eq(a: &[u8], b: &[u8]) -> bool

pub fn sha256_hex(bytes: &[u8]) -> String                      // 64 digits
pub fn sha1_hex(bytes: &[u8]) -> String                        // 40 digits
pub fn sha256_hex_prefix(bytes: &[u8], digits: usize) -> String  // min(digits, 64) digits
pub fn note_checksum(file_bytes: &[u8]) -> String              // "sha256:" + 64 digits
pub fn checksum_to_string(sha: &[u8]) -> String
pub fn parse_checksum(s: &str) -> Option<[u8; 32]>
pub fn line_body(line: &str) -> &str
pub fn line_id(line: &str) -> String                           // 12 digits
```

## Differences from the Rust reference

- **SHA-1 has no collision detection.** gix's default SHA-1 is the collision-detecting
  one (`sha1-checked`) and reports an error for the known attack inputs. This is plain
  SHA-1: same digest for every ordinary input, no error for an attack input. Decide in
  the git crate whether that matters for a mirror the server only reads.
- `sha256_hex_prefix(x, n)` with `n > 64` returns all 64 digits where the reference's
  `[..n]` would panic. No caller passes more than 16.
- `token_hash` in the reference hashes, hex-encodes and decodes again; callers here
  take `sha256(token.as_bytes())` directly (a test shows they are the same bytes).
- The message length counter wraps at 2^64 bytes instead of 2^61 (unreachable).
- Otherwise the same: `hex_decode` rejects uppercase and odd lengths; `parse_checksum`
  wants exactly `sha256:` and 64 lowercase digits; `line_body` trims Unicode whitespace
  as `str::trim_start`/`trim_end` do; `ct_eq` returns false at once for unequal lengths,
  as `subtle` does for slices.

## std APIs avoided here

These were once listed as missing from Rattle; all of them exist (corrected 2026-12-19,
checked with `grep -R`; The earlier search missed them because most of `library/{core,alloc,std}/src` is symbolic links into `library/third_party/*/` (a plain `grep -r` skips those; see CONVENTIONS.md).). The code avoids them anyway and needs no change:

- `slice::as_chunks` (`library/core/src/slice/nested.rt:35`; the reference's
  `hex_decode` uses it): index loop over pairs.
- `slice::copy_from_slice` (`library/core/src/slice/edit.rt:49`): bytes and words are
  copied by index.
- `slice::chunks_exact` (`library/core/src/slice/parts.rt:60`): not used; input goes
  through `push_byte` one byte at a time.
- `usize::is_multiple_of` (`library/core/src/num/unsigned/dividing.rt:143`; clippy
  suggests it): `len & 1 != 0`.
- `Vec<u8> -> [u8; N]` by `try_into` (`library/alloc/src/vec.rt:636`; the reference's
  `parse_checksum`): `hex_decode_array` fills the array directly.

Used and found: `u32::{wrapping_add, rotate_left, rotate_right, to_be_bytes,
from_be_bytes}`, `u64::{wrapping_add, wrapping_mul, to_be_bytes}`, `u8::{wrapping_add,
wrapping_sub}`, `usize::saturating_mul`, `core::hint::black_box` (it has
`ensures { result ≡ value }`, so `ct_eq` stays provable), `String::{with_capacity, push,
push_str, truncate, len}`, `Vec::{with_capacity, push}`, `str::{as_bytes, is_empty,
strip_prefix, trim_start, trim_end}`, `Option::is_none`. `str::trim_start`/`trim_end`
exist; that they use the same Unicode White_Space set as Rust is **not checked** and
decides `line_id` for lines with non-ASCII leading or trailing space.

## Properties worth proving first

1. **No panic, total.** Every function is `#[total]`. The loop invariants are
   `filled < 64` between calls of `push_byte`, `t < 64`/`t < 80` in the schedules and
   rounds, and `i * 2 + 1 < h.len()` in the hex decoders.
2. **Streaming equals one-shot.** With a ghost message, `update` appends:
   `h.update(a); h.update(b)` leaves the state of `h.update(a ++ b)`, so
   `finalize` after any split equals `sha256(a ++ b)`. Same for SHA-1. This is what the
   split tests sample.
3. **Padding.** `finalize` compresses exactly `msg ++ [0x80] ++ zeros ++ be64(8 * len)`
   with a length that is a multiple of 64, and the `while filled != 56` loop ends
   within 64 steps.
4. **Hex round trip.** `hex_decode(hex_encode(b)) ≡ Some b`; `hex_decode s ≡ Some b →
   hex_encode b ≡ s` (decoding accepts only what encoding writes, which is why
   uppercase is rejected); `length (hex_encode b) ≡ 2 * length b`;
   `hex_decode_array` agrees with `hex_decode` when the length is `2N`.
5. **`ct_eq a b ≡ (a == b)`.** Functional correctness only: constant time is a property
   of the generated code, not of the contract, and has to be checked on the assembly.
6. **Checksum round trip.** `parse_checksum(checksum_to_string(d)) ≡ Some d` for a
   32-byte `d`; `length (line_id l) ≡ 12`; `line_id l ≡ line_id (line_body l)` when
   the body does not itself start with `- ` or whitespace.
7. Later, against a spec in `specs/`: the compression functions equal the FIPS 180-4
   definitions written over `ℕ` modulo 2^32.

## Performance and size

1,064 lines, 542 before the test modules. `update` copies input into the block buffer a
byte at a time, which keeps one invariant and one code path. If hashing large notes or
packs shows up in a profile, add a path that compresses whole 64-byte blocks straight
from the input when `filled == 0`; property 2 is the contract it must keep. The crate
needs no split; if HMAC or SHA-512 arrive, split `digest.rs` (the contract's ids) from
the primitives.
