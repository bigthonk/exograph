# exo_bignum

Arithmetic modulo an odd number in Montgomery form, for the RSA and ECDSA signature checks
of the in-process git transport (issue #7). The Rust reference has no counterpart: it
fetches with system git, which checks certificates itself.

**Public values only.** Signature checks handle no secret, so nothing here is
constant-time: comparisons, the final subtraction and exponentiation branch on the
values. The crate's doc comment says so; do not use it with a private key.

## Done

- `Modulus::new` (odd, at least 3, at most 8192 bits), `bits`, `byte_len`.
- `Elem` (a number below the modulus, in Montgomery form): `elem` (refuses a value not
  below m; leading zero bytes allowed), `elem_reduced` (any length, reduced; for a hash
  taken as a number), `small`, `to_be_bytes` (exactly `byte_len` bytes), `add`, `sub`,
  `mul`, `is_zero`, `pow` (public exponent, left to right), `inverse_prime` (Fermat).
- Multiplication is CIOS Montgomery over 64-bit limbs with 128-bit products; the bound
  on each step is in a comment. R^2 mod m is made by doubling, and -m^-1 mod 2^64 by
  Newton's iteration.
- 7 tests (`cargo test -p exo_bignum`): products, sums, differences, powers and round
  trips against Python's integers for twelve moduli from 2 to 8192 bits
  (`gen/vectors.py`, seeded), inverses modulo six primes, refused moduli (empty, 0, 1, 2,
  even, too long), values not below m, reduction of long inputs, one-limb moduli, and
  exponents of zero and one.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- Speed: CIOS in plain loops, about what verification needs (a 4096-bit RSA check with
  e = 65537 is 17 multiplications).
- Nothing for secret values (no constant-time exponentiation, no blinding).

## Public API

```
pub const MAX_BITS: usize = 8192;
pub enum BigError { BadModulus, OutOfRange }
pub struct Modulus; pub struct Elem;
Modulus::new(be) -> Result<Modulus, BigError>; bits(); byte_len();
elem(be) -> Result<Elem, BigError>; elem_reduced(be) -> Elem; small(u64) -> Elem;
to_be_bytes(&Elem) -> Vec<u8>; add; sub; mul; is_zero; pow(&Elem, exp_be); inverse_prime
```

## Standard library

`u128` arithmetic, `u64::overflowing_add`, `overflowing_sub`, `leading_zeros`,
`wrapping_mul`, `wrapping_neg`, `usize::div_ceil`, `Vec::resize`: in Rattle's library
(`grep -RnE 'fn NAME\b' library/core/src library/alloc/src`).

## Worth proving first

`mont_mul` returns a value below m for inputs below m; no index passes the limb count.
