# exo_chacha

ChaCha20, Poly1305 and AEAD_CHACHA20_POLY1305 (RFC 8439). Part of the in-process git
transport (issue #7): the record protection of the TLS 1.3 client.

## Why this suite and not AES-GCM

The client offers one suite, `TLS_CHACHA20_POLY1305_SHA256`. ChaCha20 and Poly1305 use
only additions, xors, rotations and multiplications, so plain code takes the same time
whatever the key and data. AES in plain code reads tables at secret indices; doing it in
constant time needs a bitsliced implementation and a carry-less GHASH, roughly twice the
code. On 2026-12-20 github.com, gitlab.com, bitbucket.org and codeberg.org all
negotiated this suite with X25519 (`openssl s_client -tls1_3 -ciphersuites
TLS_CHACHA20_POLY1305_SHA256 -groups X25519`). A server that refuses it fails the
handshake; the TLS crate reports that as an error.

## Done

- `block`, `xor_in_place` (refuses, changing nothing, when the 32-bit block counter
  would pass its last value).
- `Poly1305` (`new`, `update`, `pad_to_block`, `finalize`; a `Debug` that shows nothing),
  `poly1305`. Five 26-bit limbs and 64-bit products after poly1305-donna (public
  domain); the bound on every sum is in a comment in `absorb`. The final reduction
  selects with a mask.
- `seal`, `open`. `open` compares tags with `exo_hash::ct_eq` and decrypts only when
  they match; on any error the buffer is as it was.
- 12 tests (`cargo test -p exo_chacha`): RFC 8439 sections 2.3.2, 2.4.2, 2.5.2, 2.6.2
  and 2.8.2; six Poly1305 cases at the edges of the arithmetic (all-ones keys and
  messages, h just above and below 2^130 - 5, s overflowing 2^128); streaming split at
  every point; the counter limit; every single-bit change to ciphertext, additional
  data, tag, nonce and key refused without decrypting; AEAD lengths 0 to 129. Expected
  values also computed with Python's `cryptography`.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- Keys are not wiped on drop (no volatile write in Rattle's dialect).
- XChaCha20 and the original 64-bit nonce form are not here; TLS uses neither.

## Public API

```
pub const KEY_LEN: usize = 32; pub const NONCE_LEN: usize = 12;
pub const BLOCK_LEN: usize = 64; pub const TAG_LEN: usize = 16;
pub const POLY1305_KEY_LEN: usize = 32;
pub fn block(key, counter: u32, nonce) -> [u8; 64];
pub fn xor_in_place(key, counter: u32, nonce, data: &mut [u8]) -> Result<(), CounterOverflow>;
pub struct Poly1305; pub fn poly1305(key: &[u8; 32], message: &[u8]) -> [u8; 16];
pub fn seal(key, nonce, aad: &[u8], data: &mut [u8]) -> Result<[u8; 16], AeadError>;
pub fn open(key, nonce, aad: &[u8], data: &mut [u8], tag: &[u8]) -> Result<(), AeadError>;
pub enum AeadError { BadTag, TooLong }
```

## Standard library

`u32::rotate_left`, `wrapping_add`, `wrapping_sub`, `from_le_bytes`, `to_le_bytes`,
`u64::div_ceil`: all in Rattle's library (`grep -RnE 'fn NAME\b' library/core/src`).

## Worth proving first

No panic on any input (the Poly1305 limb bounds); `open` changes `data` only when the
tag matches.
