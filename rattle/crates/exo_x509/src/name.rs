//! Matching a host against a certificate's subjectAltName (RFC 6125, RFC 9525).
//!
//! Only subjectAltName is read: the subject's common name is not a fallback, as current
//! browsers and RFC 9525 say. A wildcard is accepted only as the whole leftmost label
//! (`*.example.com`), matches exactly one label, and needs at least two labels after it.
//! Comparison is ASCII and case-insensitive; a host with non-ASCII characters (an
//! IDN not in its `xn--` form) matches nothing.

use crate::cert::GeneralName;

/// The labels of a DNS name, or None if it is not a plausible one: empty, a label
/// empty or longer than 63 bytes, a byte outside letters, digits, `-`, `_` and `*`, or
/// longer than 253 bytes. One trailing dot is dropped.
fn labels(name: &[u8]) -> Option<Vec<&[u8]>> {
    let name = match name.split_last() {
        Some((b'.', rest)) => rest,
        _ => name,
    };
    if name.is_empty() || name.len() > 253 {
        return None;
    }
    let mut out = Vec::new();
    for label in name.split(|b| *b == b'.') {
        if label.is_empty() || label.len() > 63 {
            return None;
        }
        for b in label {
            if !(b.is_ascii_alphanumeric() || *b == b'-' || *b == b'_' || *b == b'*') {
                return None;
            }
        }
        out.push(label);
    }
    Some(out)
}

fn label_eq(a: &[u8], b: &[u8]) -> bool {
    a.eq_ignore_ascii_case(b)
}

/// True when the dNSName `pattern` from a certificate covers `host`.
fn dns_matches(pattern: &[u8], host: &[u8]) -> bool {
    let (p, h) = match (labels(pattern), labels(host)) {
        (Some(p), Some(h)) => (p, h),
        _ => return false,
    };
    // The host itself may not hold a wildcard.
    for label in &h {
        if label.contains(&b'*') {
            return false;
        }
    }
    if p.len() != h.len() {
        return false;
    }
    let mut i = 0;
    while i < p.len() {
        let pl = p[i];
        if i == 0 && pl == b"*" {
            // `*.com` is refused: a wildcard needs two labels after it.
            if p.len() < 3 {
                return false;
            }
        } else if pl.contains(&b'*') || !label_eq(pl, h[i]) {
            // Partial wildcards (`f*.example.com`) and wildcards in other labels match
            // nothing.
            return false;
        }
        i += 1;
    }
    true
}

/// True when some dNSName of `names` covers `host` (a DNS name, not an IP address).
pub fn matches_dns_name(names: &[GeneralName], host: &str) -> bool {
    let host = host.as_bytes();
    for name in names {
        if let GeneralName::Dns(pattern) = name {
            if dns_matches(pattern, host) {
                return true;
            }
        }
    }
    false
}

/// True when some iPAddress of `names` is `ip` (4 or 16 bytes).
pub fn matches_ip(names: &[GeneralName], ip: &[u8]) -> bool {
    for name in names {
        if let GeneralName::Ip(addr) = name {
            if *addr == ip {
                return true;
            }
        }
    }
    false
}
