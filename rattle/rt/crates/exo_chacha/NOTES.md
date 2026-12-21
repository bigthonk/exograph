# exo_chacha_rt

Native Rattle port of `exo_chacha` for issue 10. The Bazel target and crate name are `exo_chacha_rt`. Differential tests link `//rust/crates/exo_chacha`.

The crate is not `#![total]`, so the tests can `assert!` and call the Rust twin. Library functions are `#[total]`. No goal is closed with `proved = False`.

## Proved

- ChaCha20 `block` equals the RFC 8439 quarter-round, column-round, and diagonal-round specification, including the final addition of the initial state.
- `xor_in_place` equals the RFC keystream XOR, and refuses a counter that would pass `2^32` blocks.
- Poly1305 `poly1305` equals the RFC 8439 polynomial: clamped `r`, the message blocks with the `0x01` byte, and `s`, reduced modulo `2^128`.
- AEAD `tag` equals RFC 8439 section 2.8: the one-time key is the first 32 bytes of block 0, and the MAC input is the padded additional data, the padded ciphertext, and both lengths as little-endian 64-bit words.
- `seal` returns that tag and replaces the buffer with the RFC keystream XOR, or returns `TooLong` and leaves the buffer unchanged when the message needs more than `2^32 - 1` blocks.
- `open` returns `BadTag` and leaves the buffer unchanged when the received tag differs from that RFC tag. When the tag matches, it decrypts the buffer, or returns `TooLong` and leaves the buffer unchanged when the message needs more than `2^32 - 1` blocks.
- `ct_eq` and `ct_eq_tag` return true exactly when the two byte strings are equal.

## Constant time

Rattle proves functional equality. It does not model time or caches. The contracts do not prove that two executions take the same time. The source of `ct_eq` walks every byte and combines the differences with `black_box`, and the Poly1305 reduction selects with a mask. Those are facts about the source, checked by reading it. A compiler may still turn a mask into a branch.

## Open goals

None. Every contract in this crate has a proof answer. The proved build of `//rt/crates/exo_chacha:exo_chacha_rt` checks the library theorem and the tests theorem.

## Library gaps

- The dialect `ct_eq` has no functional contract, so this crate implements its own comparison.
- `u64::to_le_bytes` ensures `little_endian` of the target byte count. On `x86_64-linux` that count is 8, which is the RFC length encoding.
- `Poly1305::new` and `pad_to_block` state the 16-byte buffer length, because a later call's range facts do not include the length of a buffer returned by an earlier call.
- The Rust twin is not `#![total]` and its functions may do IO. The differential tests are therefore `#[unconfined]`.

## Checked by running

`src/tests.rt` covers RFC 8439 sections 2.3.2, 2.4.2, 2.5.2, 2.6.2 and 2.8.2, the counter limit, Poly1305 streaming splits, the six Poly1305 edge cases from the Rust twin (all-ones keys and messages, a reduction just above and just below `2^130 - 5`, and `s` overflowing `2^128`), `ct_eq`, a flipped tag that leaves the buffer unchanged, and differential comparison with `//rust/crates/exo_chacha` for the RFC vectors, those edge cases, and for lengths 0 through 129.
