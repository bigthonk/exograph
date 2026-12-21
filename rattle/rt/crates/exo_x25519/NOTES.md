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
- `x25519` returns the canonical encoding of `specs.x25519_value`: the Montgomery ladder of RFC 7748 section 5, on the clamped scalar and the decoded u-coordinate, reduced modulo `p`. The spec is `specs/Ladder.antt`. The loop invariant says that after `step` turns, the four coordinates are congruent to that ladder state, and `swap` is the last scalar bit.
- `public_key` is that same value on the base point 9.
- `shared_secret` returns `Ok` only for the X25519 output, canonical and not all zeros. It returns `Err` only when that output is the residue 0. The zero scan reads every byte.

Checked by running, in `src/tests.rt` and `src/differential.rt`:

- RFC 7748 section 5.2, both vectors, and the 1-step and 1,000-step iteration.
- RFC 7748 section 6.1 Diffie-Hellman, including `shared_secret`.
- The top bit of `u` is ignored, `p + 9` matches the base point, and clamping ignores the bits RFC 7748 clears or sets.
- Six small-order points are refused.
- Field round trips and inversion.
- The same inputs given to `//rust/crates/exo_x25519` produce the same outputs, including the six small-order points, non-canonical u-coordinates at and above `p`, and the 1,000-step iteration.

## Open goals

- Rattle has no relational constant-time or noninterference judgment. The ladder always runs 255 steps, `cswap` is a mask, `invert` branches only on the public bits of `p - 2`, and the zero scan reads every byte. Those are facts about the code. The contracts prove the functional result, the limb bounds, and termination. They do not prove that two executions with the same public inputs take the same time.
- The ladder spec is the RFC 7748 Montgomery ladder written over residues modulo `p`. It is not a separate proof that this ladder equals scalar multiplication on Curve25519. The RFC vectors check that agreement on the published inputs.

## Library gaps

Search run, following symbolic links, under `/home/ubuntu/rattle/rattle/library`:

```
grep -RnE 'fn wrapping_sub' library/core/src/num
grep -RnE 'fn from_le_bytes' library/core/src/num
grep -RnE 'fn black_box' library/core/src
grep -RnE 'fn as_bytes' library/core/src/str library/std/src
grep -RnE 'fn fmt' library/std/src
```

- `u64::wrapping_sub`, `u64::from_le_bytes`, `std::hint::black_box`, `str::as_bytes` and `u128` are in the library, and this crate uses them.
- `LowOrderPoint` derives `Clone`, `Copy`, `Debug`, `Drop`, `PartialEq` and `Eq`. The twin also implements `Display` and `Error`. `fmt` exists in the library (`library/std/src/sync/mutex/condvar.rt` and other `fmt` impls). Those traits need `fmt`, which is IO, and this crate is `#![total]`, so they are left out.
- The Rust-dialect twin is not `#![total]` and its functions may do IO. The differential tests are therefore `#[unconfined]` and `#[partial]`. They still compare the two crates on the same inputs. The native functions they call stay total.
- The twin's `field` module is private, so the differential tests call the public API only.

## Public API

```
pub const X25519_LEN: usize = 32;
pub const BASE_POINT: [u8; 32];
pub fn x25519(scalar: &[u8; 32], u: &[u8; 32]) -> [u8; 32];
pub fn public_key(scalar: &[u8; 32]) -> [u8; 32];
pub fn shared_secret(scalar: &[u8; 32], peer: &[u8; 32]) -> Result<[u8; 32], LowOrderPoint>;
```
