//! Lowercase hex, as the contract writes it. Uppercase digits are rejected on decode.

const HEX: &[u8; 16] = b"0123456789abcdef";

/// Lowercase hex of `bytes`: two digits a byte, high nibble first.
pub fn hex_encode(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len().saturating_mul(2));
    for b in bytes {
        out.push(HEX[(*b >> 4) as usize] as char);
        out.push(HEX[(*b & 0x0f) as usize] as char);
    }
    out
}

/// The value of one lowercase hex digit. `None` for anything but `0-9a-f`.
pub fn hex_val(c: u8) -> Option<u8> {
    match c {
        b'0'..=b'9' => Some(c.wrapping_sub(b'0')),
        b'a'..=b'f' => Some(c.wrapping_sub(b'a').wrapping_add(10)),
        _ => None,
    }
}

/// Bytes of a lowercase hex string. `None` when the length is odd or a character is not
/// one of `0-9a-f` (uppercase is rejected: the contract writes hex in lowercase).
pub fn hex_decode(hex: &str) -> Option<Vec<u8>> {
    let h = hex.as_bytes();
    if h.len() & 1 != 0 {
        return None;
    }
    let mut out = Vec::with_capacity(h.len() / 2);
    let mut i = 0;
    while i < h.len() / 2 {
        let high = hex_val(h[i * 2])?;
        let low = hex_val(h[i * 2 + 1])?;
        out.push((high << 4) | low);
        i += 1;
    }
    Some(out)
}

/// Exactly `N` bytes from exactly `2 * N` lowercase hex digits. `None` for any other
/// length or any other character. Allocates nothing.
pub fn hex_decode_array<const N: usize>(hex: &str) -> Option<[u8; N]> {
    let h = hex.as_bytes();
    if h.len() / 2 != N || h.len() & 1 != 0 {
        return None;
    }
    let mut out = [0u8; N];
    let mut i = 0;
    while i < N {
        let high = hex_val(h[i * 2])?;
        let low = hex_val(h[i * 2 + 1])?;
        out[i] = (high << 4) | low;
        i += 1;
    }
    Some(out)
}

/// True when `s` is not empty and holds only `0-9a-f`.
pub fn is_lower_hex(s: &str) -> bool {
    if s.is_empty() {
        return false;
    }
    for c in s.as_bytes() {
        if hex_val(*c).is_none() {
            return false;
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The reference's `hex_round_trip` (src/util.rs).
    #[test]
    fn hex_round_trip() {
        assert_eq!(hex_encode(&[0x00, 0xab, 0xff]), "00abff");
        assert_eq!(hex_decode("00abff"), Some(vec![0x00, 0xab, 0xff]));
        assert_eq!(hex_decode("0"), None);
        assert_eq!(hex_decode("0G"), None);
        assert_eq!(hex_decode("AB"), None, "uppercase is rejected");
        assert!(is_lower_hex("4f2a9c0"));
        assert!(!is_lower_hex(""));
        assert!(!is_lower_hex("4F"));
    }

    #[test]
    fn empty_input() {
        assert_eq!(hex_encode(&[]), "");
        assert_eq!(hex_decode(""), Some(Vec::new()));
        assert_eq!(hex_decode_array::<0>(""), Some([]));
    }

    #[test]
    fn every_byte_round_trips() {
        let mut all = Vec::new();
        for b in 0..=255u8 {
            all.push(b);
        }
        let hex = hex_encode(&all);
        assert_eq!(hex.len(), 512);
        assert!(is_lower_hex(&hex));
        assert_eq!(&hex[..8], "00010203");
        assert_eq!(&hex[504..], "fcfdfeff");
        assert_eq!(hex_decode(&hex), Some(all.clone()));
        assert_eq!(hex_decode_array::<256>(&hex).map(|a| a.to_vec()), Some(all));
    }

    #[test]
    fn every_single_digit_value() {
        for (i, c) in b"0123456789abcdef".iter().enumerate() {
            assert_eq!(hex_val(*c), Some(i as u8));
        }
    }

    /// Every byte value in either position: only the sixteen lowercase digits decode.
    #[test]
    fn rejects_every_non_digit_byte() {
        for c in 0..=127u8 {
            let good = c.is_ascii_digit() || (b'a'..=b'f').contains(&c);
            assert_eq!(hex_val(c).is_some(), good, "byte {c}");
            let ch = c as char;
            assert_eq!(hex_decode(&format!("{ch}0")).is_some(), good, "high {c}");
            assert_eq!(hex_decode(&format!("0{ch}")).is_some(), good, "low {c}");
            assert_eq!(is_lower_hex(&format!("0{ch}")), good, "byte {c}");
        }
        for c in 128..=255u8 {
            assert_eq!(hex_val(c), None);
        }
    }

    #[test]
    fn rejects_hostile_strings() {
        for bad in [
            "0",
            "abc",
            "0x00",
            " 00",
            "00 ",
            "00\n",
            "+1",
            "-1",
            "0g",
            "g0",
            "A0",
            "0A",
            "é",
            "éé",
            "00é",
            "\u{ff10}\u{ff10}",
            "\0\0",
            "0\u{0}",
        ] {
            assert_eq!(hex_decode(bad), None, "{bad:?}");
            assert_eq!(hex_decode_array::<1>(bad), None, "{bad:?}");
        }
        // Two bytes of UTF-8 make an even length, and are still not digits.
        assert_eq!("é".len(), 2);
        assert!(!is_lower_hex("é"));
        assert!(!is_lower_hex("0 "));
    }

    #[test]
    fn array_decode_is_strict_about_length() {
        assert_eq!(hex_decode_array::<2>("00ff"), Some([0x00, 0xff]));
        assert_eq!(hex_decode_array::<2>("00f"), None);
        assert_eq!(hex_decode_array::<2>("00ff0"), None);
        assert_eq!(hex_decode_array::<2>("00ff00"), None);
        assert_eq!(hex_decode_array::<2>("00"), None);
        assert_eq!(hex_decode_array::<2>(""), None);
        assert_eq!(hex_decode_array::<2>("00FF"), None);
        assert_eq!(hex_decode_array::<0>("0"), None);
    }
}
