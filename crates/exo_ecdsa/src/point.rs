//! Points of P-256 and P-384 (y^2 = x^3 - 3x + b) in Jacobian coordinates: (X, Y, Z)
//! stands for (X / Z^2, Y / Z^3), and Z = 0 is the point at infinity.

use exo_bignum::{Elem, Modulus};

/// The parameters of SEC 2 (and FIPS 186-5, appendix G.1), big-endian hex.
struct Params {
    p: &'static str,
    b: &'static str,
    gx: &'static str,
    gy: &'static str,
    n: &'static str,
}

const P256: Params = Params {
    p: "ffffffff00000001000000000000000000000000ffffffffffffffffffffffff",
    b: "5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b",
    gx: "6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296",
    gy: "4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5",
    n: "ffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551",
};

const P384: Params = Params {
    p: "fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffeffffffff0000000000000000ffffffff",
    b: "b3312fa7e23ee7e4988e056be3f82d19181d9c6efe8141120314088f5013875ac656398d8a2ed19d2a85c8edd3ec2aef",
    gx: "aa87ca22be8b05378eb1c71ef320ad746e1d3b628ba79b9859f741e082542a385502f25dbf55296c3a545e3872760ab7",
    gy: "3617de4a96262c6f5d9e98bf9292dc29f8f41dbd289a147ce9da3113b5f0b8c00a60b1ce1d7e819d7a431d7c90ea0e5f",
    n: "ffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973",
};

/// The bytes of a hex constant of this file (always well formed).
fn unhex(s: &str) -> Vec<u8> {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len() / 2);
    let mut i = 0;
    while i + 1 < b.len() {
        out.push(nibble(b[i]) * 16 + nibble(b[i + 1]));
        i += 2;
    }
    out
}

fn nibble(c: u8) -> u8 {
    match c {
        b'0'..=b'9' => c - b'0',
        b'a'..=b'f' => c - b'a' + 10,
        _ => 0,
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Point {
    x: Elem,
    y: Elem,
    z: Elem,
}

/// A curve's moduli and constants, in Montgomery form.
pub struct Curve {
    pub p: Modulus,
    pub n: Modulus,
    size: usize,
    b: Elem,
    gx: Elem,
    gy: Elem,
}

impl Curve {
    /// The curve's context. None only if a constant of this file were not a valid
    /// modulus or not below p, which the tests rule out; callers refuse then.
    pub fn new(which: crate::Curve) -> Option<Curve> {
        let params = match which {
            crate::Curve::P256 => &P256,
            crate::Curve::P384 => &P384,
        };
        let p = Modulus::new(&unhex(params.p)).ok()?;
        let n = Modulus::new(&unhex(params.n)).ok()?;
        let b = p.elem(&unhex(params.b)).ok()?;
        let gx = p.elem(&unhex(params.gx)).ok()?;
        let gy = p.elem(&unhex(params.gy)).ok()?;
        Some(Curve {
            p,
            n,
            size: which.size(),
            b,
            gx,
            gy,
        })
    }

    pub fn generator(&self) -> Point {
        Point {
            x: self.gx.clone(),
            y: self.gy.clone(),
            z: self.p.small(1),
        }
    }

    pub fn infinity(&self) -> Point {
        Point {
            x: self.p.small(1),
            y: self.p.small(1),
            z: self.p.small(0),
        }
    }

    pub fn is_infinity(&self, a: &Point) -> bool {
        self.p.is_zero(&a.z)
    }

    /// x^3 - 3x + b.
    fn rhs(&self, x: &Elem) -> Elem {
        let p = &self.p;
        let x3 = p.mul(&p.mul(x, x), x);
        let three_x = p.add(&p.add(x, x), x);
        p.add(&p.sub(&x3, &three_x), &self.b)
    }

    /// The point of a SEC 1 uncompressed encoding, if it is one and is on the curve.
    pub fn decode(&self, bytes: &[u8]) -> Option<Point> {
        if bytes.len() != 1 + 2 * self.size || bytes[0] != 0x04 {
            return None;
        }
        let x = self.p.elem(&bytes[1..1 + self.size]).ok()?;
        let y = self.p.elem(&bytes[1 + self.size..]).ok()?;
        if self.p.mul(&y, &y) != self.rhs(&x) {
            return None;
        }
        Some(Point {
            x,
            y,
            z: self.p.small(1),
        })
    }

    /// 2a (dbl-2001-b, for a = -3). Infinity and points with y = 0 give Z = 0.
    pub fn double(&self, a: &Point) -> Point {
        let p = &self.p;
        let delta = p.mul(&a.z, &a.z);
        let gamma = p.mul(&a.y, &a.y);
        let beta = p.mul(&a.x, &gamma);
        let t = p.mul(&p.sub(&a.x, &delta), &p.add(&a.x, &delta));
        let alpha = p.add(&p.add(&t, &t), &t);
        let beta2 = p.add(&beta, &beta);
        let beta4 = p.add(&beta2, &beta2);
        let beta8 = p.add(&beta4, &beta4);
        let x3 = p.sub(&p.mul(&alpha, &alpha), &beta8);
        let yz = p.add(&a.y, &a.z);
        let z3 = p.sub(&p.sub(&p.mul(&yz, &yz), &gamma), &delta);
        let gamma2 = p.mul(&gamma, &gamma);
        let g2 = p.add(&gamma2, &gamma2);
        let g4 = p.add(&g2, &g2);
        let g8 = p.add(&g4, &g4);
        let y3 = p.sub(&p.mul(&alpha, &p.sub(&beta4, &x3)), &g8);
        Point {
            x: x3,
            y: y3,
            z: z3,
        }
    }

    /// a + b (add-2007-bl), with the cases the formula does not cover: either input at
    /// infinity, a = b (doubled), and a = -b (infinity).
    pub fn add(&self, a: &Point, b: &Point) -> Point {
        if self.is_infinity(a) {
            return b.clone();
        }
        if self.is_infinity(b) {
            return a.clone();
        }
        let p = &self.p;
        let z1z1 = p.mul(&a.z, &a.z);
        let z2z2 = p.mul(&b.z, &b.z);
        let u1 = p.mul(&a.x, &z2z2);
        let u2 = p.mul(&b.x, &z1z1);
        let s1 = p.mul(&p.mul(&a.y, &b.z), &z2z2);
        let s2 = p.mul(&p.mul(&b.y, &a.z), &z1z1);
        let h = p.sub(&u2, &u1);
        let s_diff = p.sub(&s2, &s1);
        if p.is_zero(&h) {
            if p.is_zero(&s_diff) {
                return self.double(a);
            }
            return self.infinity();
        }
        let h2 = p.add(&h, &h);
        let i = p.mul(&h2, &h2);
        let j = p.mul(&h, &i);
        let r = p.add(&s_diff, &s_diff);
        let v = p.mul(&u1, &i);
        let v2 = p.add(&v, &v);
        let x3 = p.sub(&p.sub(&p.mul(&r, &r), &j), &v2);
        let s1j = p.mul(&s1, &j);
        let y3 = p.sub(&p.mul(&r, &p.sub(&v, &x3)), &p.add(&s1j, &s1j));
        let zs = p.add(&a.z, &b.z);
        let z3 = p.mul(&p.sub(&p.sub(&p.mul(&zs, &zs), &z1z1), &z2z2), &h);
        Point {
            x: x3,
            y: y3,
            z: z3,
        }
    }

    /// k1 × a + k2 × b, the scalars big-endian (public), by one pass of doublings over
    /// both scalars' bits (Shamir's trick).
    pub fn double_scalar_mul(&self, k1: &[u8], a: &Point, k2: &[u8], b: &Point) -> Point {
        let both = self.add(a, b);
        let len = k1.len().max(k2.len());
        let mut acc = self.infinity();
        let mut i = 0;
        while i < len {
            // Byte i counted from the most significant end of the longer scalar.
            let b1 = byte_from_top(k1, len, i);
            let b2 = byte_from_top(k2, len, i);
            let mut bit = 8;
            while bit > 0 {
                bit -= 1;
                acc = self.double(&acc);
                let x1 = (b1 >> bit) & 1;
                let x2 = (b2 >> bit) & 1;
                if x1 == 1 && x2 == 1 {
                    acc = self.add(&acc, &both);
                } else if x1 == 1 {
                    acc = self.add(&acc, a);
                } else if x2 == 1 {
                    acc = self.add(&acc, b);
                }
            }
            i += 1;
        }
        acc
    }

    /// The affine x of a point, big-endian in `size` bytes, or None at infinity.
    pub fn affine_x(&self, a: &Point) -> Option<Vec<u8>> {
        if self.is_infinity(a) {
            return None;
        }
        let p = &self.p;
        let z_inv = p.inverse_prime(&a.z);
        let x = p.mul(&a.x, &p.mul(&z_inv, &z_inv));
        Some(p.to_be_bytes(&x))
    }

    /// The affine (x, y) of a point, or None at infinity. For tests.
    #[cfg(test)]
    pub fn affine(&self, a: &Point) -> Option<(Vec<u8>, Vec<u8>)> {
        if self.is_infinity(a) {
            return None;
        }
        let p = &self.p;
        let z_inv = p.inverse_prime(&a.z);
        let z_inv2 = p.mul(&z_inv, &z_inv);
        let x = p.mul(&a.x, &z_inv2);
        let y = p.mul(&a.y, &p.mul(&z_inv2, &z_inv));
        Some((p.to_be_bytes(&x), p.to_be_bytes(&y)))
    }

    #[cfg(test)]
    pub fn negate(&self, a: &Point) -> Point {
        Point {
            x: a.x.clone(),
            y: self.p.sub(&self.p.small(0), &a.y),
            z: a.z.clone(),
        }
    }
}

/// Byte `i` from the top of `k` when `k` is right-aligned in `len` bytes.
fn byte_from_top(k: &[u8], len: usize, i: usize) -> u8 {
    let pad = len - k.len();
    if i < pad { 0 } else { k[i - pad] }
}
