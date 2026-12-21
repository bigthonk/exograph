//! Loose objects, after inflation: the `<kind> <size>\0` header and the id.

use exo_hash::Sha1;

use crate::error::{Result, corrupt};
use crate::id::{Kind, Oid};

/// A header is a kind, a space, a decimal size and a NUL: at most 4 + 1 + 20 + 1 bytes.
const MAX_HEADER: usize = 32;

/// The kind, the declared size and the length of the header (NUL included) at the start
/// of an inflated loose object.
pub fn parse_loose_header(data: &[u8]) -> Result<(Kind, u64, usize)> {
    let mut space = None;
    let mut nul = None;
    let mut i = 0;
    while i < data.len() && i < MAX_HEADER {
        if data[i] == b' ' && space.is_none() {
            space = Some(i);
        }
        if data[i] == 0 {
            nul = Some(i);
            break;
        }
        i += 1;
    }
    let (Some(space), Some(nul)) = (space, nul) else {
        return Err(corrupt("loose object: no header"));
    };
    let name = data.get(..space).unwrap_or(&[]);
    let digits = data.get(space + 1..nul).unwrap_or(&[]);
    let Some(kind) = Kind::from_name(name) else {
        return Err(corrupt("loose object: unknown kind"));
    };
    let Some(size) = parse_decimal(digits) else {
        return Err(corrupt("loose object: bad size"));
    };
    Ok((kind, size, nul + 1))
}

/// A decimal number as git writes one: digits only, no sign, no leading zero.
pub(crate) fn parse_decimal(digits: &[u8]) -> Option<u64> {
    if digits.is_empty() || (digits.len() > 1 && digits[0] == b'0') {
        return None;
    }
    let mut value: u64 = 0;
    for d in digits {
        if !d.is_ascii_digit() {
            return None;
        }
        value = value.checked_mul(10)?.checked_add(u64::from(*d - b'0'))?;
    }
    Some(value)
}

/// Splits an inflated loose object into its kind and its content, and checks that the
/// content has the size the header declares.
pub fn parse_loose(data: &[u8]) -> Result<(Kind, &[u8])> {
    let (kind, size, header) = parse_loose_header(data)?;
    let body = data.get(header..).unwrap_or(&[]);
    if body.len() as u64 != size {
        return Err(corrupt("loose object: size differs from its header"));
    }
    Ok((kind, body))
}

/// The SHA-1 id of an object: the hash of `<kind> <size>\0` and the content.
pub fn hash_object(kind: Kind, body: &[u8]) -> Oid {
    let mut h = Sha1::new();
    h.update(kind.name().as_bytes());
    h.update(b" ");
    h.update(body.len().to_string().as_bytes());
    h.update(&[0]);
    h.update(body);
    Oid::from_sha1(h.finalize())
}

/// Where a loose object lives under `objects/`: the directory of two hex digits and the
/// file name of the rest.
pub fn loose_path(id: &Oid) -> (String, String) {
    let hex = id.to_hex();
    let mut dir = String::new();
    let mut file = String::new();
    for (i, c) in hex.chars().enumerate() {
        if i < 2 {
            dir.push(c);
        } else {
            file.push(c);
        }
    }
    (dir, file)
}
