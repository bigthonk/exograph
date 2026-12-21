//! PEM (RFC 7468) certificate blocks and the base64 (RFC 4648) inside them.

const BEGIN: &[u8] = b"-----BEGIN CERTIFICATE-----";
const END: &[u8] = b"-----END CERTIFICATE-----";

/// The value of one base64 character, or None.
fn sextet(c: u8) -> Option<u32> {
    match c {
        b'A'..=b'Z' => Some((c - b'A') as u32),
        b'a'..=b'z' => Some((c - b'a') as u32 + 26),
        b'0'..=b'9' => Some((c - b'0') as u32 + 52),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    }
}

/// Strict base64: the standard alphabet, padded to a multiple of 4 with at most two `=`
/// at the end, and the unused bits of the last character zero. None for anything else.
pub fn base64_decode(text: &[u8]) -> Option<Vec<u8>> {
    if !text.len().is_multiple_of(4) {
        return None;
    }
    let mut pad = 0;
    while pad < 2 && pad < text.len() && text[text.len() - 1 - pad] == b'=' {
        pad += 1;
    }
    let body = &text[..text.len() - pad];
    let mut out = Vec::with_capacity(text.len() / 4 * 3);
    let mut acc: u32 = 0;
    let mut bits = 0;
    let mut i = 0;
    while i < body.len() {
        let v = sextet(body[i])?;
        acc = (acc << 6) | v;
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((acc >> bits) as u8);
            acc &= (1 << bits) - 1;
        }
        i += 1;
    }
    // What is left are the unused bits of the last character: 2 or 4 of them, zero.
    if acc != 0 {
        return None;
    }
    Some(out)
}

/// One line of `text` from `at`, without its line ending, and where the next starts.
fn line(text: &[u8], at: usize) -> (&[u8], usize) {
    let mut end = at;
    while end < text.len() && text[end] != b'\n' {
        end += 1;
    }
    let next = if end < text.len() { end + 1 } else { end };
    (&text[at..end], next)
}

fn is_blank(c: u8) -> bool {
    c == b' ' || c == b'\t' || c == b'\r'
}

/// A line without the spaces, tabs and carriage return around it.
fn trim(l: &[u8]) -> &[u8] {
    let mut start = 0;
    let mut end = l.len();
    while start < end && is_blank(l[start]) {
        start += 1;
    }
    while end > start && is_blank(l[end - 1]) {
        end -= 1;
    }
    &l[start..end]
}

/// The certificates of PEM `text` as DER, and how many CERTIFICATE blocks were skipped
/// because they were not base64 or had no END line. Text between blocks and blocks of
/// other types (such as OpenSSL's TRUSTED CERTIFICATE) are passed over, as RFC 7468
/// allows.
pub fn certificates(text: &[u8]) -> (Vec<Vec<u8>>, usize) {
    let mut out = Vec::new();
    let mut skipped = 0;
    let mut body: Option<Vec<u8>> = None;
    let mut at = 0;
    while at < text.len() {
        let (raw, next) = line(text, at);
        at = next;
        let l = trim(raw);
        if l == BEGIN {
            if body.is_some() {
                // A BEGIN inside a block: the first block never ended.
                skipped += 1;
            }
            body = Some(Vec::new());
        } else if l == END {
            if let Some(b) = body.take() {
                match base64_decode(&b) {
                    Some(der) if !der.is_empty() => out.push(der),
                    _ => skipped += 1,
                }
            }
        } else if let Some(b) = body.as_mut() {
            b.extend_from_slice(l);
        }
    }
    if body.is_some() {
        skipped += 1;
    }
    (out, skipped)
}
