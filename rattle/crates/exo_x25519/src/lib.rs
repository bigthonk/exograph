//! exo_x25519: the X25519 function of RFC 7748, the key exchange of the git transport's
//! TLS 1.3 client (group `x25519`, RFC 8446 section 4.2.7).
//!
//! The Montgomery ladder runs the same 255 steps for every scalar and swaps with a mask,
//! and the field arithmetic (`field.rs`) has no branch or index on a value, so the time
//! taken does not depend on the private key. See `rattle/CONVENTIONS.md` and `NOTES.md`.
//!
//! Nothing here panics on any input: every index is bounded by a fixed count, and the
//! limb arithmetic stays inside the bounds given in `field.rs`.

mod field;

use field::{Fe, add, cswap, from_bytes, invert, mul, mul_small, square, sub, to_bytes};

/// The length of a scalar, a u-coordinate and a shared secret, in bytes.
pub const X25519_LEN: usize = 32;

/// The u-coordinate of the base point, 9.
pub const BASE_POINT: [u8; X25519_LEN] = [
    9, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
];

/// (A - 2) / 4 for Curve25519's A = 486662 (RFC 7748, section 5).
const A24: u32 = 121665;

/// The scalar as RFC 7748's `decodeScalar25519` makes it: the low three bits cleared,
/// bit 255 cleared, bit 254 set.
fn clamp(scalar: &[u8; X25519_LEN]) -> [u8; X25519_LEN] {
    let mut k = *scalar;
    k[0] &= 248;
    k[31] &= 127;
    k[31] |= 64;
    k
}

/// X25519(scalar, u) (RFC 7748, section 5). Any 32 bytes are accepted for both: the
/// scalar is clamped, and the top bit of u is ignored.
pub fn x25519(scalar: &[u8; X25519_LEN], u: &[u8; X25519_LEN]) -> [u8; X25519_LEN] {
    let k = clamp(scalar);
    let x1 = from_bytes(u);
    let mut x2 = Fe::ONE;
    let mut z2 = Fe::ZERO;
    let mut x3 = x1;
    let mut z3 = Fe::ONE;
    let mut swap: u64 = 0;
    let mut t: i32 = 254;
    while t >= 0 {
        let index = (t / 8) as usize;
        let bit = ((k[index % X25519_LEN] >> (t % 8)) & 1) as u64;
        swap ^= bit;
        cswap(swap, &mut x2, &mut x3);
        cswap(swap, &mut z2, &mut z3);
        swap = bit;

        let a = add(&x2, &z2);
        let aa = square(&a);
        let b = sub(&x2, &z2);
        let bb = square(&b);
        let e = sub(&aa, &bb);
        let c = add(&x3, &z3);
        let d = sub(&x3, &z3);
        let da = mul(&d, &a);
        let cb = mul(&c, &b);
        x3 = square(&add(&da, &cb));
        z3 = mul(&x1, &square(&sub(&da, &cb)));
        x2 = mul(&aa, &bb);
        z2 = mul(&e, &add(&aa, &mul_small(&e, A24)));
        t -= 1;
    }
    cswap(swap, &mut x2, &mut x3);
    cswap(swap, &mut z2, &mut z3);
    to_bytes(&mul(&x2, &invert(&z2)))
}

/// The public key of a private scalar: X25519(scalar, 9).
pub fn public_key(scalar: &[u8; X25519_LEN]) -> [u8; X25519_LEN] {
    x25519(scalar, &BASE_POINT)
}

/// The peer's key is of small order: the shared secret came out all zeros, which TLS 1.3
/// must refuse (RFC 8446, section 7.4.2; RFC 7748, section 6.1).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LowOrderPoint;

impl std::fmt::Display for LowOrderPoint {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("the peer's X25519 key is of small order")
    }
}

impl std::error::Error for LowOrderPoint {}

/// The shared secret of our `scalar` and the peer's public key, refused when it is all
/// zeros. The zero check reads every byte, whatever their values.
pub fn shared_secret(
    scalar: &[u8; X25519_LEN],
    peer: &[u8; X25519_LEN],
) -> Result<[u8; X25519_LEN], LowOrderPoint> {
    let secret = x25519(scalar, peer);
    let mut any = 0u8;
    let mut i = 0;
    while i < X25519_LEN {
        any |= std::hint::black_box(secret[i]);
        i += 1;
    }
    if std::hint::black_box(any) == 0 {
        return Err(LowOrderPoint);
    }
    Ok(secret)
}

#[cfg(test)]
mod tests;
