//! exo_ecdsa: ECDSA signature verification on P-256 and P-384 (FIPS 186-5, SEC 1), for
//! the git transport's certificate and `CertificateVerify` checks (issue #7).
//!
//! Verification only, on public values, so nothing needs to be constant-time (see
//! `exo_bignum`). The caller hashes the message; this crate takes the digest, so it works
//! with any hash. It fails closed: a key off the curve, a signature that is not strict
//! DER, r or s out of range, and a result at infinity are all refused. Nothing panics on
//! any input.

mod der;
mod point;

use exo_bignum::Modulus;
use point::Curve as Ctx;

pub use der::parse_signature;

/// The curves accepted.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Curve {
    /// secp256r1 (prime256v1).
    P256,
    /// secp384r1.
    P384,
}

impl Curve {
    /// The length of a field element and of the group order, in bytes.
    pub fn size(self) -> usize {
        match self {
            Curve::P256 => 32,
            Curve::P384 => 48,
        }
    }
}

/// Why a key or a signature was refused.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EcdsaError {
    /// The public key is not an uncompressed point on the curve.
    BadKey,
    /// The signature is not strict DER, r or s is not in [1, n - 1], or it does not
    /// verify.
    BadSignature,
}

impl std::fmt::Display for EcdsaError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            EcdsaError::BadKey => f.write_str("unacceptable ECDSA public key"),
            EcdsaError::BadSignature => f.write_str("ECDSA signature does not verify"),
        }
    }
}

impl std::error::Error for EcdsaError {}

/// An ECDSA public key: a point on a curve, checked when made.
#[derive(Clone, Debug)]
pub struct PublicKey {
    curve: Curve,
    /// The SEC 1 uncompressed encoding, 04 || X || Y.
    encoded: Vec<u8>,
}

impl PublicKey {
    /// The key of a SEC 1 uncompressed point (04 || X || Y). Refuses any other form
    /// (compressed points, the point at infinity), coordinates not below p, and a point
    /// not on the curve.
    pub fn from_sec1(curve: Curve, bytes: &[u8]) -> Result<PublicKey, EcdsaError> {
        let decoded = match Ctx::new(curve) {
            Some(ctx) => ctx.decode(bytes),
            None => None,
        };
        if decoded.is_none() {
            return Err(EcdsaError::BadKey);
        }
        Ok(PublicKey {
            curve,
            encoded: bytes.to_vec(),
        })
    }

    pub fn curve(&self) -> Curve {
        self.curve
    }
}

/// Checks a DER-encoded ECDSA signature (`Ecdsa-Sig-Value`, RFC 3279) of `digest` under
/// `key`.
pub fn verify(key: &PublicKey, digest: &[u8], signature_der: &[u8]) -> Result<(), EcdsaError> {
    let (r, s) = match parse_signature(signature_der) {
        Some(pair) => pair,
        None => return Err(EcdsaError::BadSignature),
    };
    verify_raw(key, digest, r, s)
}

/// Checks a signature given as r and s (big-endian, leading zeros allowed) of `digest`
/// under `key` (FIPS 186-5, section 6.4.2).
pub fn verify_raw(key: &PublicKey, digest: &[u8], r: &[u8], s: &[u8]) -> Result<(), EcdsaError> {
    let ctx = match Ctx::new(key.curve) {
        Some(ctx) => ctx,
        None => return Err(EcdsaError::BadKey),
    };
    let q = match ctx.decode(&key.encoded) {
        Some(q) => q,
        None => return Err(EcdsaError::BadKey),
    };
    let n: &Modulus = &ctx.n;
    // r and s in [1, n - 1].
    let (r_elem, s_elem) = match (n.elem(r), n.elem(s)) {
        (Ok(r), Ok(s)) => (r, s),
        _ => return Err(EcdsaError::BadSignature),
    };
    if n.is_zero(&r_elem) || n.is_zero(&s_elem) {
        return Err(EcdsaError::BadSignature);
    }
    // e: the leftmost bits of the digest, as many as n has (both orders are whole bytes).
    let size = key.curve.size();
    let e_bytes = if digest.len() > size {
        &digest[..size]
    } else {
        digest
    };
    let e = n.elem_reduced(e_bytes);
    let w = n.inverse_prime(&s_elem);
    let u1 = n.to_be_bytes(&n.mul(&e, &w));
    let u2 = n.to_be_bytes(&n.mul(&r_elem, &w));
    let sum = ctx.double_scalar_mul(&u1, &ctx.generator(), &u2, &q);
    let x = match ctx.affine_x(&sum) {
        Some(x) => x,
        None => return Err(EcdsaError::BadSignature),
    };
    // x is below p; v = x mod n, compared with r.
    if n.elem_reduced(&x) != r_elem {
        return Err(EcdsaError::BadSignature);
    }
    Ok(())
}

/// For tests of the point arithmetic.
#[cfg(test)]
pub(crate) fn context(curve: Curve) -> Ctx {
    match Ctx::new(curve) {
        Some(ctx) => ctx,
        None => panic!("the constants of {curve:?} do not load"),
    }
}

#[cfg(test)]
mod tests;
