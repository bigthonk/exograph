# exo_x25519

X25519 (RFC 7748), the key exchange of the git transport's TLS 1.3 client (issue #7),
group `x25519`.

## Done

- `field.rs`: arithmetic modulo 2^255 - 19 in five 51-bit limbs with 128-bit products;
  the bounds are in the module comment. Every function ends with a carry pass. `sub`
  adds 4p first. `invert` is square and multiply over the fixed exponent p - 2. `cswap`
  swaps with a mask; `to_bytes` reduces fully without a branch on the value.
- `x25519`: the Montgomery ladder of RFC 7748, section 5, 255 steps for every scalar.
  `public_key` is X25519(k, 9). `shared_secret` refuses an all-zero result
  (`LowOrderPoint`), as RFC 8446, section 7.4.2 requires.
- 9 tests (`cargo test -p exo_x25519`): RFC 7748 section 5.2 (both vectors, and the
  iteration after 1 and 1,000 steps), section 6.1 (both public keys and the shared
  secret), the top bit of u ignored, p + 9 the same as 9, six points of small order
  refused (0, 1, p - 1, p, p + 1, an order-8 point), clamping, field round trips and
  inversion. Expected values also computed with Python's `cryptography`.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- The 1,000,000-step iteration of RFC 7748 is not run; it takes minutes in a debug build.
- Scalars are not wiped on drop (no volatile write in Rattle's dialect).
- No Ed25519; TLS certificates here are ECDSA or RSA.

## Public API

```
pub const X25519_LEN: usize = 32;
pub const BASE_POINT: [u8; 32];
pub fn x25519(scalar: &[u8; 32], u: &[u8; 32]) -> [u8; 32];
pub fn public_key(scalar: &[u8; 32]) -> [u8; 32];
pub fn shared_secret(scalar: &[u8; 32], peer: &[u8; 32]) -> Result<[u8; 32], LowOrderPoint>;
```

## Standard library

`u128` arithmetic, `u64::wrapping_sub`, `from_le_bytes`, `std::hint::black_box`: in
Rattle's library (`library/core/src/num/wide.rt` for `u128`).

## Worth proving first

The limb bounds of `field.rs` (no overflow, so no panic); `to_bytes` gives the value
modulo p below p; `cswap` swaps exactly when asked.
