# exo_x25519_rt

Native Rattle rewrite of `//rust/crates/exo_x25519` (issue #10). X25519 (RFC 7748).

The crate is `#![total]`. Every function below is proved to terminate and not to panic.
No goal is closed with `proved = False`.

## Proved

Field arithmetic, modulo `p = 2^255 - 19`:

- `from_bytes` returns the RFC 7748 limb decoding, with every limb below `2^51`, and ignores the top bit of the last byte.
- `carry_wide` returns limbs below `2^52`, keeps the represented integer modulo `p`, and equals `carried_limbs`.
- `add`, `mul`, `square` and `mul_small` take limbs below `2^54` and return limbs below `2^52` whose value is the sum or product modulo `p`.
- `sub` takes limbs below `2^52` and returns limbs below `2^52` whose value is `a + 4p - b` modulo `p`.
- `invert` returns `a^(p-2) mod p`, including `0` for `0`. The exponent is the public constant `p - 2`.
- `to_bytes` takes limbs below `2^54` and returns the 32-byte little-endian encoding of the value modulo `p`, and that integer is below `p`.
- `cswap` swaps the two elements exactly when `swap % 2` is 1, and otherwise leaves them. The result limbs stay below `2^54`.

Ladder and API:

- `clamp` equals the RFC 7748 `decodeScalar25519` masks.
- `x25519` and `public_key` return a canonical encoding: 32 bytes whose little-endian value is below `p`.
- `shared_secret` returns `Ok` only for a canonical encoding that is not all zeros. The zero scan reads every byte.

Constant-time shape, as far as the contracts state it:

- `cswap` is a mask. Its contract says the new limbs are exactly the swap selected by `swap % 2`, so the result does not depend on a branch.
- `invert` branches only on the public bit index of `p - 2`.
- The ladder loop in `x25519` runs while `step < 255`, and `step` starts at 0 and increases by 1. The crate is total, so that loop ends.
- `shared_secret` ors every secret byte through `black_box` before it tests the accumulator.

Checked by running, in `src/tests.rt` and `src/differential.rt`:

- RFC 7748 section 5.2, both vectors, and the 1-step and 1,000-step iteration.
- RFC 7748 section 6.1 Diffie-Hellman, including `shared_secret`.
- The top bit of `u` is ignored, `p + 9` matches the base point, and clamping ignores the bits RFC 7748 clears or sets.
- Six small-order points are refused.
- Field round trips and inversion.
- The same inputs given to `//rust/crates/exo_x25519` produce the same outputs.

## Open goals

- There is no spec of the Montgomery ladder, so `x25519` is not proved equal to the RFC function. The contracts prove that it terminates, does not panic, and returns a canonical encoding. The RFC vectors and the differential tests check the values against the twin.
- Rattle has no relational constant-time or noninterference judgment. The contracts above state the mask swap, the public inversion exponent, and the canonical result. They do not state that two executions with the same public inputs take the same time.
- `shared_ok` on `Err` is `⊤`. The `Ok` branch is proved canonical and nonzero. The contract does not say that `Err` happens exactly when the X25519 output is all zeros. The small-order tests check that refusal on the RFC points.

## Library gaps

- `LowOrderPoint` derives `Clone`, `Copy`, `Debug`, `Drop`, `PartialEq` and `Eq`. The twin also implements `Display` and `Error`. Those traits need `fmt`, which is IO, and this crate is `#![total]`, so they are left out.
- The Rust-dialect twin is not `#![total]` and its functions may do IO. The differential tests are therefore `#[unconfined]` and `#[partial]`. They still compare the two crates on the same inputs. The native functions they call stay total.

## Public API

```
pub const X25519_LEN: usize = 32;
pub const BASE_POINT: [u8; 32];
pub fn x25519(scalar: &[u8; 32], u: &[u8; 32]) -> [u8; 32];
pub fn public_key(scalar: &[u8; 32]) -> [u8; 32];
pub fn shared_secret(scalar: &[u8; 32], peer: &[u8; 32]) -> Result<[u8; 32], LowOrderPoint>;
```
