//! exo_bignum: arithmetic modulo an odd number, in Montgomery form, for checking RSA and
//! ECDSA signatures (issue #7, the git transport's certificate checks).
//!
//! **For public values only.** Signature checks handle no secret: the key, the message
//! and the signature are all public. So nothing here is constant-time: comparisons and
//! exponentiation branch on the values. Do not use it with a private key.
//!
//! Numbers are little-endian vectors of 64-bit limbs, all of the modulus's length.
//! Products are 128-bit. Nothing panics on any input: lengths are checked when a number
//! comes in, and every index is bounded by the modulus's limb count.

use std::cmp::Ordering;

/// The largest modulus accepted, in bits. RSA keys in certificates are at most 8192 bits.
pub const MAX_BITS: usize = 8192;

const MAX_LIMBS: usize = MAX_BITS / 64;

/// Why a number or a modulus was refused.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BigError {
    /// The modulus is even, below 3, or longer than [`MAX_BITS`].
    BadModulus,
    /// A number is not below the modulus.
    OutOfRange,
}

impl std::fmt::Display for BigError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            BigError::BadModulus => f.write_str("modulus is even, too small or too long"),
            BigError::OutOfRange => f.write_str("number is not below the modulus"),
        }
    }
}

impl std::error::Error for BigError {}

/// A number below a [`Modulus`], in Montgomery form (times 2^(64 × limbs), modulo m).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Elem {
    limbs: Vec<u64>,
}

/// An odd modulus above 2, with what Montgomery multiplication needs.
#[derive(Clone, Debug)]
pub struct Modulus {
    m: Vec<u64>,
    /// -m^-1 modulo 2^64.
    m_inv: u64,
    /// R^2 modulo m, R = 2^(64 × limbs), as a plain number.
    r2: Vec<u64>,
    bits: usize,
}

/// The limbs of a big-endian number, with leading zeros dropped, or None when it needs
/// more than `max` limbs.
fn limbs_of(be: &[u8], max: usize) -> Option<Vec<u64>> {
    let mut start = 0;
    while start < be.len() && be[start] == 0 {
        start += 1;
    }
    let bytes = be.len() - start;
    let count = bytes.div_ceil(8);
    if count > max {
        return None;
    }
    let mut out = vec![0u64; count];
    let mut i = 0;
    while i < bytes {
        // Byte i from the end goes to limb i / 8, at bit 8 × (i % 8).
        let byte = be[be.len() - 1 - i] as u64;
        out[i / 8] |= byte << (8 * (i % 8));
        i += 1;
    }
    Some(out)
}

fn bit_length(limbs: &[u64]) -> usize {
    let mut i = limbs.len();
    while i > 0 {
        let top = limbs[i - 1];
        if top != 0 {
            return (i - 1) * 64 + (64 - top.leading_zeros() as usize);
        }
        i -= 1;
    }
    0
}

/// Compares two numbers of the same length.
fn compare(a: &[u64], b: &[u64]) -> Ordering {
    let mut i = a.len().min(b.len());
    while i > 0 {
        if a[i - 1] != b[i - 1] {
            return if a[i - 1] > b[i - 1] {
                Ordering::Greater
            } else {
                Ordering::Less
            };
        }
        i -= 1;
    }
    Ordering::Equal
}

/// a -= b over the length of `a` (b no longer); returns the borrow out.
fn sub_in_place(a: &mut [u64], b: &[u64]) -> bool {
    let mut borrow = false;
    let mut i = 0;
    while i < a.len() {
        let bi = if i < b.len() { b[i] } else { 0 };
        let (d1, o1) = a[i].overflowing_sub(bi);
        let (d2, o2) = d1.overflowing_sub(borrow as u64);
        a[i] = d2;
        borrow = o1 || o2;
        i += 1;
    }
    borrow
}

/// a += b over the length of `a` (b no longer); returns the carry out.
fn add_in_place(a: &mut [u64], b: &[u64]) -> bool {
    let mut carry = false;
    let mut i = 0;
    while i < a.len() {
        let bi = if i < b.len() { b[i] } else { 0 };
        let (s1, o1) = a[i].overflowing_add(bi);
        let (s2, o2) = s1.overflowing_add(carry as u64);
        a[i] = s2;
        carry = o1 || o2;
        i += 1;
    }
    carry
}

impl Modulus {
    /// The modulus of a big-endian number. Refuses an even number, one below 3, and one
    /// longer than [`MAX_BITS`].
    pub fn new(be: &[u8]) -> Result<Modulus, BigError> {
        let m = match limbs_of(be, MAX_LIMBS) {
            Some(m) => m,
            None => return Err(BigError::BadModulus),
        };
        let bits = bit_length(&m);
        if m.is_empty() || m[0] & 1 == 0 || bits < 2 {
            return Err(BigError::BadModulus);
        }
        // m0^-1 modulo 2^64 by Newton's iteration: m0 is its own inverse modulo 8, and
        // each step doubles the bits that are right (3, 6, 12, 24, 48, 96).
        let m0 = m[0];
        let mut x = m0;
        let mut step = 0;
        while step < 5 {
            x = x.wrapping_mul(2u64.wrapping_sub(m0.wrapping_mul(x)));
            step += 1;
        }
        let m_inv = x.wrapping_neg();
        let r2 = r_squared(&m);
        Ok(Modulus { m, m_inv, r2, bits })
    }

    /// The length of the modulus in bits.
    pub fn bits(&self) -> usize {
        self.bits
    }

    /// The length of the modulus in bytes.
    pub fn byte_len(&self) -> usize {
        self.bits.div_ceil(8)
    }

    /// The Montgomery product a × b × R^-1 modulo m (CIOS form).
    fn mont_mul(&self, a: &[u64], b: &[u64]) -> Vec<u64> {
        let n = self.m.len();
        let mut t = vec![0u64; n + 2];
        let mut i = 0;
        while i < n {
            let bi = if i < b.len() { b[i] as u128 } else { 0 };
            let mut carry: u128 = 0;
            let mut j = 0;
            while j < n {
                let aj = if j < a.len() { a[j] as u128 } else { 0 };
                // At most (2^64 - 1) + (2^64 - 1)^2 + (2^64 - 1) = 2^128 - 1.
                let sum = t[j] as u128 + aj * bi + carry;
                t[j] = sum as u64;
                carry = sum >> 64;
                j += 1;
            }
            let sum = t[n] as u128 + carry;
            t[n] = sum as u64;
            t[n + 1] = (sum >> 64) as u64;

            let q = t[0].wrapping_mul(self.m_inv) as u128;
            let sum = t[0] as u128 + q * self.m[0] as u128;
            let mut carry = sum >> 64;
            j = 1;
            while j < n {
                let sum = t[j] as u128 + q * self.m[j] as u128 + carry;
                t[j - 1] = sum as u64;
                carry = sum >> 64;
                j += 1;
            }
            let sum = t[n] as u128 + carry;
            t[n - 1] = sum as u64;
            t[n] = t[n + 1].wrapping_add((sum >> 64) as u64);
            i += 1;
        }
        let mut out = vec![0u64; n];
        let mut k = 0;
        while k < n {
            out[k] = t[k];
            k += 1;
        }
        if t[n] != 0 || compare(&out, &self.m) != Ordering::Less {
            sub_in_place(&mut out, &self.m);
        }
        out
    }

    /// A big-endian number below the modulus, into Montgomery form. Leading zero bytes
    /// are allowed; a value not below m is refused.
    pub fn elem(&self, be: &[u8]) -> Result<Elem, BigError> {
        let mut limbs = match limbs_of(be, self.m.len()) {
            Some(l) => l,
            None => return Err(BigError::OutOfRange),
        };
        limbs.resize(self.m.len(), 0);
        if compare(&limbs, &self.m) != Ordering::Less {
            return Err(BigError::OutOfRange);
        }
        Ok(Elem {
            limbs: self.mont_mul(&limbs, &self.r2),
        })
    }

    /// A big-endian number of any length, reduced modulo m, into Montgomery form. For
    /// a hash taken as a number (ECDSA), which may be at or above the group order.
    pub fn elem_reduced(&self, be: &[u8]) -> Elem {
        // Horner over bytes, in Montgomery form: acc = acc × 256 + byte.
        let n = self.m.len();
        let mut acc = Elem {
            limbs: vec![0u64; n],
        };
        let base = self.small(256);
        let mut i = 0;
        while i < be.len() {
            acc = self.mul(&acc, &base);
            acc = self.add(&acc, &self.small(be[i] as u64));
            i += 1;
        }
        acc
    }

    /// A small number (below 2^64, reduced modulo m) in Montgomery form.
    pub fn small(&self, v: u64) -> Elem {
        let n = self.m.len();
        let mut limbs = vec![0u64; n];
        limbs[0] = v;
        if compare(&limbs, &self.m) != Ordering::Less {
            // Only when m has one limb; v < 2^64 < 2m does not hold in general, so
            // reduce by repeated subtraction of a one-limb modulus.
            let m0 = self.m[0];
            limbs[0] = v % m0;
        }
        Elem {
            limbs: self.mont_mul(&limbs, &self.r2),
        }
    }

    /// The plain big-endian value of `a`, in exactly [`Modulus::byte_len`] bytes.
    pub fn to_be_bytes(&self, a: &Elem) -> Vec<u8> {
        let mut one = vec![0u64; self.m.len()];
        one[0] = 1;
        let plain = self.mont_mul(&a.limbs, &one);
        let len = self.byte_len();
        let mut out = vec![0u8; len];
        let mut i = 0;
        while i < len {
            let limb = if i / 8 < plain.len() { plain[i / 8] } else { 0 };
            out[len - 1 - i] = (limb >> (8 * (i % 8))) as u8;
            i += 1;
        }
        out
    }

    pub fn mul(&self, a: &Elem, b: &Elem) -> Elem {
        Elem {
            limbs: self.mont_mul(&a.limbs, &b.limbs),
        }
    }

    pub fn add(&self, a: &Elem, b: &Elem) -> Elem {
        let mut out = a.limbs.clone();
        let carry = add_in_place(&mut out, &b.limbs);
        if carry || compare(&out, &self.m) != Ordering::Less {
            sub_in_place(&mut out, &self.m);
        }
        Elem { limbs: out }
    }

    pub fn sub(&self, a: &Elem, b: &Elem) -> Elem {
        let mut out = a.limbs.clone();
        if sub_in_place(&mut out, &b.limbs) {
            add_in_place(&mut out, &self.m);
        }
        Elem { limbs: out }
    }

    pub fn is_zero(&self, a: &Elem) -> bool {
        let mut i = 0;
        while i < a.limbs.len() {
            if a.limbs[i] != 0 {
                return false;
            }
            i += 1;
        }
        true
    }

    /// base^exp, the exponent a big-endian number (public: the loop branches on its
    /// bits). An empty or zero exponent gives 1.
    pub fn pow(&self, base: &Elem, exp: &[u8]) -> Elem {
        let mut acc = self.small(1);
        let mut i = 0;
        while i < exp.len() {
            let mut bit = 8;
            while bit > 0 {
                bit -= 1;
                acc = self.mul(&acc, &acc);
                if (exp[i] >> bit) & 1 == 1 {
                    acc = self.mul(&acc, base);
                }
            }
            i += 1;
        }
        acc
    }

    /// 1/a modulo m, for a prime m (Fermat: a^(m-2)). Zero gives zero.
    pub fn inverse_prime(&self, a: &Elem) -> Elem {
        let mut exp = self.m.clone();
        let two = [2u64];
        sub_in_place(&mut exp, &two);
        let mut be = Vec::with_capacity(exp.len() * 8);
        let mut i = exp.len();
        while i > 0 {
            let bytes = exp[i - 1].to_be_bytes();
            be.extend_from_slice(&bytes);
            i -= 1;
        }
        self.pow(a, &be)
    }
}

/// R^2 modulo m, R = 2^(64 × limbs): 1 doubled 2 × 64 × limbs times, modulo m.
fn r_squared(m: &[u64]) -> Vec<u64> {
    let n = m.len();
    let mut x = vec![0u64; n];
    x[0] = 1;
    if compare(&x, m) != Ordering::Less {
        // m is 1 (refused by the caller); keep the loop's invariant x < m anyway.
        x[0] = 0;
    }
    let doublings = 2 * 64 * n;
    let mut step = 0;
    while step < doublings {
        let mut carry = 0u64;
        let mut i = 0;
        while i < n {
            let next = x[i] >> 63;
            x[i] = (x[i] << 1) | carry;
            carry = next;
            i += 1;
        }
        if carry != 0 || compare(&x, m) != Ordering::Less {
            sub_in_place(&mut x, m);
        }
        step += 1;
    }
    x
}

#[cfg(test)]
mod tests;
