//! Constant-time comparison, in place of `subtle::ConstantTimeEq` for byte slices.

use std::hint::black_box;

/// True when `a` and `b` hold the same bytes.
///
/// Slices of different lengths are unequal at once: a length is not a secret (as in
/// `subtle`). For equal lengths every byte pair is read and folded into one
/// accumulator, with no branch on the data, so the time taken does not depend on where
/// the slices differ. `black_box` keeps an optimizer from turning the fold back into an
/// early exit.
pub fn ct_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let mut diff = 0u8;
    let mut i = 0;
    while i < a.len() {
        diff |= black_box(a[i] ^ b[i]);
        i += 1;
    }
    black_box(diff) == 0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn equal_slices() {
        assert!(ct_eq(b"", b""));
        assert!(ct_eq(b"a", b"a"));
        assert!(ct_eq(&[0u8; 32], &[0u8; 32]));
        assert!(ct_eq(&[0xffu8; 32], &[0xffu8; 32]));
    }

    #[test]
    fn length_is_compared() {
        assert!(!ct_eq(b"", b"\0"));
        assert!(!ct_eq(b"\0", b""));
        assert!(!ct_eq(b"abc", b"abcd"));
        assert!(!ct_eq(b"abcd", b"abc"));
        assert!(!ct_eq(&[0u8; 32], &[0u8; 31]));
    }

    /// A difference in any one bit of any one byte is seen, wherever it is.
    #[test]
    fn any_single_bit_difference() {
        let a = [0x5au8; 32];
        for i in 0..32 {
            for bit in 0..8 {
                let mut b = a;
                b[i] ^= 1 << bit;
                assert!(!ct_eq(&a, &b), "byte {i} bit {bit}");
                assert!(!ct_eq(&b, &a), "byte {i} bit {bit}");
            }
        }
    }

    /// Differences that cancel under addition or xor across bytes still count.
    #[test]
    fn differences_do_not_cancel() {
        assert!(!ct_eq(&[1, 1], &[0, 0]));
        assert!(!ct_eq(&[1, 2], &[2, 1]));
        assert!(!ct_eq(&[0x80, 0x80], &[0, 0]));
        assert!(!ct_eq(&[0xff; 4], &[0x00; 4]));
    }

    #[test]
    fn agrees_with_plain_equality() {
        let samples: [&[u8]; 6] = [b"", b"a", b"b", b"ab", b"ba", b"exg_token"];
        for a in samples {
            for b in samples {
                assert_eq!(ct_eq(a, b), a == b, "{a:?} {b:?}");
            }
        }
    }
}
