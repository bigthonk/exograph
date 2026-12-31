//! What a URL's host is: an IPv4 or IPv6 address, or a DNS name.

/// A host as the certificate check compares it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Host {
    /// An address: 4 or 16 bytes, matched against iPAddress entries.
    Ip(Vec<u8>),
    /// A DNS name, matched against dNSName entries.
    Dns(String),
}

/// Dotted-decimal IPv4: four parts of 0 to 255, without leading zeros (which some
/// parsers read as octal).
fn ipv4(s: &[u8]) -> Option<[u8; 4]> {
    let mut out = [0u8; 4];
    let mut part = 0;
    let mut i = 0;
    while part < 4 {
        let start = i;
        let mut v: u32 = 0;
        while i < s.len() && s[i].is_ascii_digit() {
            v = v * 10 + (s[i] - b'0') as u32;
            if v > 255 || i - start >= 3 {
                return None;
            }
            i += 1;
        }
        if i == start || (i - start > 1 && s[start] == b'0') {
            return None;
        }
        out[part] = v as u8;
        part += 1;
        if part < 4 {
            if i >= s.len() || s[i] != b'.' {
                return None;
            }
            i += 1;
        }
    }
    if i != s.len() {
        return None;
    }
    Some(out)
}

fn hex(c: u8) -> Option<u16> {
    match c {
        b'0'..=b'9' => Some((c - b'0') as u16),
        b'a'..=b'f' => Some((c - b'a') as u16 + 10),
        b'A'..=b'F' => Some((c - b'A') as u16 + 10),
        _ => None,
    }
}

/// IPv6 text (RFC 4291, section 2.2): eight groups of one to four hex digits, one `::`
/// standing for one or more zero groups, and an IPv4 tail in place of the last two
/// groups. No zone index.
fn ipv6(s: &[u8]) -> Option<[u8; 16]> {
    let mut head: Vec<u16> = Vec::new();
    let mut tail: Vec<u16> = Vec::new();
    let mut gap = false;
    let mut i = 0;
    if s.len() >= 2 && s[0] == b':' && s[1] == b':' {
        gap = true;
        i = 2;
    } else if !s.is_empty() && s[0] == b':' {
        return None;
    }
    while i < s.len() {
        let groups = head.len() + tail.len();
        // An IPv4 tail: digits up to a dot.
        let mut j = i;
        while j < s.len() && s[j] != b':' && s[j] != b'.' {
            j += 1;
        }
        if j < s.len() && s[j] == b'.' {
            let v4 = ipv4(&s[i..])?;
            let target = if gap { &mut tail } else { &mut head };
            target.push(u16::from_be_bytes([v4[0], v4[1]]));
            target.push(u16::from_be_bytes([v4[2], v4[3]]));
            if groups + 2 > 8 {
                return None;
            }
            break;
        }
        if j == i || j - i > 4 {
            return None;
        }
        let mut v: u16 = 0;
        let mut k = i;
        while k < j {
            v = (v << 4) | hex(s[k])?;
            k += 1;
        }
        if gap {
            tail.push(v);
        } else {
            head.push(v);
        }
        if groups + 1 > 8 {
            return None;
        }
        i = j;
        if i < s.len() {
            // A colon; a second one is the gap, allowed once.
            i += 1;
            if i < s.len() && s[i] == b':' {
                if gap {
                    return None;
                }
                gap = true;
                i += 1;
            } else if i == s.len() {
                return None; // a trailing single colon
            }
        }
    }
    let n = head.len() + tail.len();
    if (gap && n > 7) || (!gap && n != 8) {
        return None;
    }
    let mut out = [0u8; 16];
    let mut g = 0;
    while g < head.len() {
        out[2 * g..2 * g + 2].copy_from_slice(&head[g].to_be_bytes());
        g += 1;
    }
    let start = 8 - tail.len();
    g = 0;
    while g < tail.len() {
        let at = 2 * (start + g);
        out[at..at + 2].copy_from_slice(&tail[g].to_be_bytes());
        g += 1;
    }
    Some(out)
}

/// Reads a URL host: an IPv6 address in brackets or not, an IPv4 address, or else a
/// DNS name of printable ASCII without spaces or slashes, 1 to 253 bytes (one trailing
/// dot allowed). None for anything else.
pub fn parse_host(host: &str) -> Option<Host> {
    let b = host.as_bytes();
    if b.len() >= 2 && b[0] == b'[' && b[b.len() - 1] == b']' {
        return ipv6(&b[1..b.len() - 1]).map(|a| Host::Ip(a.to_vec()));
    }
    if let Some(a) = ipv4(b) {
        return Some(Host::Ip(a.to_vec()));
    }
    if b.contains(&b':') {
        return ipv6(b).map(|a| Host::Ip(a.to_vec()));
    }
    let core = if b.last() == Some(&b'.') {
        &b[..b.len() - 1]
    } else {
        b
    };
    if core.is_empty() || core.len() > 253 {
        return None;
    }
    let mut i = 0;
    while i < core.len() {
        let c = core[i];
        if !(c.is_ascii_alphanumeric() || c == b'-' || c == b'.' || c == b'_') {
            return None;
        }
        i += 1;
    }
    Some(Host::Dns(host.to_string()))
}
