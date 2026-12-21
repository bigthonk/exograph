//! Arithmetic modulo p = 2^255 - 19 in five 51-bit limbs, with 128-bit products.
//!
//! No branch and no index depends on a value: carries are shifts and masks, the final
//! reduction selects with arithmetic, and `cswap` swaps with a mask. The only loops are
//! over fixed counts.
//!
//! Bounds: every function takes limbs below 2^54 and returns limbs below 2^52 (each
//! ends with a carry pass), so a product of two limbs, one times 19, is below
//! 2^54 * 2^59 = 2^113, and a sum of five is below 2^116.

const MASK51: u64 = (1 << 51) - 1;

/// An element of the field, not always fully reduced.
#[derive(Clone, Copy)]
pub struct Fe(pub [u64; 5]);

impl Fe {
    pub const ZERO: Fe = Fe([0, 0, 0, 0, 0]);
    pub const ONE: Fe = Fe([1, 0, 0, 0, 0]);
}

fn load64(bytes: &[u8; 32], at: usize) -> u64 {
    let mut word = [0u8; 8];
    let mut i = 0;
    while i < 8 {
        if at + i < 32 {
            word[i] = bytes[at + i];
        }
        i += 1;
    }
    u64::from_le_bytes(word)
}

/// The field element of 32 little-endian bytes, with the top bit ignored (RFC 7748,
/// section 5). A value from p to 2^255 - 1 is taken modulo p by the arithmetic.
pub fn from_bytes(bytes: &[u8; 32]) -> Fe {
    Fe([
        load64(bytes, 0) & MASK51,
        (load64(bytes, 6) >> 3) & MASK51,
        (load64(bytes, 12) >> 6) & MASK51,
        (load64(bytes, 19) >> 1) & MASK51,
        (load64(bytes, 24) >> 12) & MASK51,
    ])
}

/// One carry pass over 128-bit limbs: each limb ends below 2^51, except the first, which
/// takes 19 times the carry out of the top and ends below 2^52.
fn carry_wide(r: [u128; 5]) -> Fe {
    let mask = MASK51 as u128;
    let mut r0 = r[0];
    let mut r1 = r[1];
    let mut r2 = r[2];
    let mut r3 = r[3];
    let mut r4 = r[4];
    r1 += r0 >> 51;
    r0 &= mask;
    r2 += r1 >> 51;
    r1 &= mask;
    r3 += r2 >> 51;
    r2 &= mask;
    r4 += r3 >> 51;
    r3 &= mask;
    r0 += (r4 >> 51) * 19;
    r4 &= mask;
    r1 += r0 >> 51;
    r0 &= mask;
    Fe([r0 as u64, r1 as u64, r2 as u64, r3 as u64, r4 as u64])
}

fn widen(a: &Fe) -> [u128; 5] {
    [
        a.0[0] as u128,
        a.0[1] as u128,
        a.0[2] as u128,
        a.0[3] as u128,
        a.0[4] as u128,
    ]
}

pub fn add(a: &Fe, b: &Fe) -> Fe {
    let mut r = widen(a);
    let mut i = 0;
    while i < 5 {
        r[i] += b.0[i] as u128;
        i += 1;
    }
    carry_wide(r)
}

/// a - b, computed as a + 4p - b so that no limb goes below zero (4p's limbs are above
/// 2^53, and b's are below 2^53 here since every input has passed a carry).
pub fn sub(a: &Fe, b: &Fe) -> Fe {
    // 4 * (2^51 - 19), then 4 * (2^51 - 1) four times.
    const FOUR_P: [u128; 5] = [
        0x1f_ffff_ffff_ffb4,
        0x1f_ffff_ffff_fffc,
        0x1f_ffff_ffff_fffc,
        0x1f_ffff_ffff_fffc,
        0x1f_ffff_ffff_fffc,
    ];
    let mut r = widen(a);
    let mut i = 0;
    while i < 5 {
        r[i] = r[i] + FOUR_P[i] - b.0[i] as u128;
        i += 1;
    }
    carry_wide(r)
}

pub fn mul(a: &Fe, b: &Fe) -> Fe {
    let [a0, a1, a2, a3, a4] = widen(a);
    let [b0, b1, b2, b3, b4] = widen(b);
    let b1_19 = b1 * 19;
    let b2_19 = b2 * 19;
    let b3_19 = b3 * 19;
    let b4_19 = b4 * 19;
    carry_wide([
        a0 * b0 + a1 * b4_19 + a2 * b3_19 + a3 * b2_19 + a4 * b1_19,
        a0 * b1 + a1 * b0 + a2 * b4_19 + a3 * b3_19 + a4 * b2_19,
        a0 * b2 + a1 * b1 + a2 * b0 + a3 * b4_19 + a4 * b3_19,
        a0 * b3 + a1 * b2 + a2 * b1 + a3 * b0 + a4 * b4_19,
        a0 * b4 + a1 * b3 + a2 * b2 + a3 * b1 + a4 * b0,
    ])
}

pub fn square(a: &Fe) -> Fe {
    mul(a, a)
}

/// a times a small constant (below 2^20, as 121665 is).
pub fn mul_small(a: &Fe, k: u32) -> Fe {
    let mut r = widen(a);
    let mut i = 0;
    while i < 5 {
        r[i] *= k as u128;
        i += 1;
    }
    carry_wide(r)
}

/// a^(p-2) = 1/a (and 0 for 0), by square and multiply over the fixed exponent
/// p - 2 = 2^255 - 21. The exponent is public, so branching on its bits leaks nothing.
pub fn invert(a: &Fe) -> Fe {
    let mut result = Fe::ONE;
    let mut bit: i32 = 254;
    while bit >= 0 {
        result = square(&result);
        // p - 2 has every bit from 0 to 254 set except bits 2 and 4.
        if bit != 2 && bit != 4 {
            result = mul(&result, a);
        }
        bit -= 1;
    }
    result
}

/// Swaps a and b when `swap` is 1, leaves them when it is 0, in the same time.
pub fn cswap(swap: u64, a: &mut Fe, b: &mut Fe) {
    let mask = 0u64.wrapping_sub(swap & 1);
    let mut i = 0;
    while i < 5 {
        let t = mask & (a.0[i] ^ b.0[i]);
        a.0[i] ^= t;
        b.0[i] ^= t;
        i += 1;
    }
}

/// The 32 little-endian bytes of the fully reduced value (below p).
pub fn to_bytes(a: &Fe) -> [u8; 32] {
    // Two carry passes bring every limb below 2^51 (the second leaves at most a tiny
    // value in the first limb above that, which the pass below handles).
    let t = carry_wide(widen(&carry_wide(widen(a))));
    let mut h = t.0;
    // q = 1 when h >= p: h + 19 carries out of bit 255.
    let mut q = (h[0] + 19) >> 51;
    q = (h[1] + q) >> 51;
    q = (h[2] + q) >> 51;
    q = (h[3] + q) >> 51;
    q = (h[4] + q) >> 51;
    // h - p = h + 19 - 2^255: add 19q, carry, and drop bit 255.
    h[0] += 19 * q;
    h[1] += h[0] >> 51;
    h[0] &= MASK51;
    h[2] += h[1] >> 51;
    h[1] &= MASK51;
    h[3] += h[2] >> 51;
    h[2] &= MASK51;
    h[4] += h[3] >> 51;
    h[3] &= MASK51;
    h[4] &= MASK51;

    let mut out = [0u8; 32];
    let mut acc: u128 = 0;
    let mut acc_bits = 0u32;
    let mut next = 0;
    let mut i = 0;
    while i < 5 {
        acc |= (h[i] as u128) << acc_bits;
        acc_bits += 51;
        while acc_bits >= 8 && next < 32 {
            out[next] = (acc & 0xff) as u8;
            acc >>= 8;
            acc_bits -= 8;
            next += 1;
        }
        i += 1;
    }
    if next < 32 {
        out[next] = (acc & 0xff) as u8;
    }
    out
}
