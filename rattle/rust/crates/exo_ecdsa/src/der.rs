//! The DER form of an ECDSA signature: SEQUENCE { INTEGER r, INTEGER s } (RFC 3279,
//! section 2.2.3), read strictly.

/// The longest content of either INTEGER: a 384-bit number and a leading zero.
const MAX_INTEGER: usize = 49;

/// One INTEGER at `at`: its magnitude (without the sign byte) and the index after it.
/// Strict DER: short-form length, at least one byte, not negative, no needless leading
/// zero.
fn integer(der: &[u8], at: usize) -> Option<(&[u8], usize)> {
    if at + 2 > der.len() || der[at] != 0x02 {
        return None;
    }
    let len = der[at + 1] as usize;
    // Long-form lengths are never needed here, and DER forbids them below 128.
    if len == 0 || len > MAX_INTEGER || len >= 0x80 {
        return None;
    }
    let start = at + 2;
    let end = start + len;
    if end > der.len() {
        return None;
    }
    let body = &der[start..end];
    if body[0] & 0x80 != 0 {
        return None; // negative
    }
    if body.len() > 1 && body[0] == 0 && body[1] & 0x80 == 0 {
        return None; // a leading zero that is not needed
    }
    let magnitude = if body[0] == 0 { &body[1..] } else { body };
    Some((magnitude, end))
}

/// r and s of a DER signature, or None unless the whole input is exactly one strict
/// SEQUENCE of two INTEGERs.
pub fn parse_signature(der: &[u8]) -> Option<(&[u8], &[u8])> {
    if der.len() < 2 || der[0] != 0x30 {
        return None;
    }
    let len = der[1] as usize;
    if len >= 0x80 || 2 + len != der.len() {
        return None;
    }
    let (r, next) = integer(der, 2)?;
    let (s, end) = integer(der, next)?;
    if end != der.len() {
        return None;
    }
    Some((r, s))
}
