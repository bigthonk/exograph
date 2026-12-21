//! Object ids, abbreviated ids and object kinds.
//!
//! An [`Oid`] holds 32 bytes and the hash it belongs to, so that SHA-256 ids fit without
//! a change of type. Only SHA-1 repositories are opened today (`repo.rs` refuses the
//! others), but ids of both lengths parse and print.

use std::cmp::Ordering;
use std::fmt;

use exo_hash::hex_encode;

pub const SHA1_LEN: usize = 20;
pub const SHA256_LEN: usize = 32;
const MAX_LEN: usize = 32;

/// The fewest hex digits an abbreviated id may have, as in git.
pub const MIN_PREFIX_HEX: usize = 4;

/// The hash a repository names its objects with.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum HashKind {
    Sha1,
    Sha256,
}

impl HashKind {
    /// Bytes in one id: 20 or 32.
    pub fn byte_len(self) -> usize {
        match self {
            HashKind::Sha1 => SHA1_LEN,
            HashKind::Sha256 => SHA256_LEN,
        }
    }

    /// Hex digits in one id: 40 or 64.
    pub fn hex_len(self) -> usize {
        match self {
            HashKind::Sha1 => 2 * SHA1_LEN,
            HashKind::Sha256 => 2 * SHA256_LEN,
        }
    }

    /// `sha1` or `sha256`, as `extensions.objectFormat` writes it.
    pub fn name(self) -> &'static str {
        match self {
            HashKind::Sha1 => "sha1",
            HashKind::Sha256 => "sha256",
        }
    }
}

/// The four kinds of object.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Kind {
    Commit,
    Tree,
    Blob,
    Tag,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Kind::Commit => "commit",
            Kind::Tree => "tree",
            Kind::Blob => "blob",
            Kind::Tag => "tag",
        }
    }

    pub fn from_name(name: &[u8]) -> Option<Kind> {
        if name == b"commit" {
            Some(Kind::Commit)
        } else if name == b"tree" {
            Some(Kind::Tree)
        } else if name == b"blob" {
            Some(Kind::Blob)
        } else if name == b"tag" {
            Some(Kind::Tag)
        } else {
            None
        }
    }
}

/// The value of one hex digit. Uppercase only when `upper` allows it.
fn nibble(c: u8, upper: bool) -> Option<u8> {
    match c {
        b'0'..=b'9' => Some(c - b'0'),
        b'a'..=b'f' => Some(c - b'a' + 10),
        b'A'..=b'F' => {
            if upper {
                Some(c - b'A' + 10)
            } else {
                None
            }
        }
        _ => None,
    }
}

/// An object id. Bytes past the hash's length are zero.
#[derive(Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct Oid {
    bytes: [u8; MAX_LEN],
    kind: HashKind,
}

impl Oid {
    /// From 20 or 32 raw bytes.
    pub fn from_bytes(raw: &[u8]) -> Option<Oid> {
        let kind = if raw.len() == SHA1_LEN {
            HashKind::Sha1
        } else if raw.len() == SHA256_LEN {
            HashKind::Sha256
        } else {
            return None;
        };
        let mut bytes = [0u8; MAX_LEN];
        let mut i = 0;
        while i < raw.len() && i < MAX_LEN {
            bytes[i] = raw[i];
            i += 1;
        }
        Some(Oid { bytes, kind })
    }

    pub fn from_sha1(raw: [u8; SHA1_LEN]) -> Oid {
        let mut bytes = [0u8; MAX_LEN];
        let mut i = 0;
        while i < SHA1_LEN {
            bytes[i] = raw[i];
            i += 1;
        }
        Oid {
            bytes,
            kind: HashKind::Sha1,
        }
    }

    /// From 40 or 64 lowercase hex digits, which is how git writes ids everywhere.
    pub fn from_hex(hex: &str) -> Option<Oid> {
        Oid::from_hex_bytes(hex.as_bytes())
    }

    /// [`Oid::from_hex`] over bytes, for the parsers.
    pub fn from_hex_bytes(hex: &[u8]) -> Option<Oid> {
        let kind = if hex.len() == 2 * SHA1_LEN {
            HashKind::Sha1
        } else if hex.len() == 2 * SHA256_LEN {
            HashKind::Sha256
        } else {
            return None;
        };
        let mut bytes = [0u8; MAX_LEN];
        let mut i = 0;
        while i + 1 < hex.len() && i / 2 < MAX_LEN {
            let hi = nibble(hex[i], false)?;
            let lo = nibble(hex[i + 1], false)?;
            bytes[i / 2] = (hi << 4) | lo;
            i += 2;
        }
        Some(Oid { bytes, kind })
    }

    pub fn kind(&self) -> HashKind {
        self.kind
    }

    /// The 20 or 32 bytes.
    pub fn as_bytes(&self) -> &[u8] {
        match self.kind {
            HashKind::Sha1 => &self.bytes[..SHA1_LEN],
            HashKind::Sha256 => &self.bytes[..],
        }
    }

    pub fn first_byte(&self) -> u8 {
        self.bytes[0]
    }

    /// 40 or 64 lowercase hex digits.
    pub fn to_hex(&self) -> String {
        hex_encode(self.as_bytes())
    }
}

impl fmt::Display for Oid {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.to_hex())
    }
}

impl fmt::Debug for Oid {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.to_hex())
    }
}

/// An abbreviated id: the first 4 to 64 hex digits of one.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Prefix {
    /// The digits, packed; the unused half of the last byte and the rest are zero.
    bytes: [u8; MAX_LEN],
    hex_len: usize,
}

impl Prefix {
    /// From 4 to 64 hex digits, of either case.
    pub fn from_hex(hex: &str) -> Option<Prefix> {
        let hex = hex.as_bytes();
        if hex.len() < MIN_PREFIX_HEX || hex.len() > 2 * MAX_LEN {
            return None;
        }
        let mut bytes = [0u8; MAX_LEN];
        let mut i = 0;
        while i < hex.len() && i / 2 < MAX_LEN {
            let v = nibble(hex[i], true)?;
            if i % 2 == 0 {
                bytes[i / 2] = v << 4;
            } else {
                bytes[i / 2] |= v;
            }
            i += 1;
        }
        Some(Prefix {
            bytes,
            hex_len: hex.len(),
        })
    }

    pub fn hex_len(&self) -> usize {
        self.hex_len
    }

    pub fn first_byte(&self) -> u8 {
        self.bytes[0]
    }

    /// The digits, lowercase.
    pub fn to_hex(&self) -> String {
        let mut s = hex_encode(&self.bytes);
        s.truncate(self.hex_len);
        s
    }

    /// How the first digits of `id` compare with this abbreviation: `Equal` when `id`
    /// starts with it. An `id` shorter than the abbreviation is `Less`.
    pub fn cmp_id(&self, id: &[u8]) -> Ordering {
        let whole = self.hex_len / 2;
        let mut i = 0;
        while i < whole && i < MAX_LEN {
            let Some(b) = id.get(i) else {
                return Ordering::Less;
            };
            if *b != self.bytes[i] {
                return b.cmp(&self.bytes[i]);
            }
            i += 1;
        }
        if self.hex_len % 2 == 1 && whole < MAX_LEN {
            let Some(b) = id.get(whole) else {
                return Ordering::Less;
            };
            return (*b >> 4).cmp(&(self.bytes[whole] >> 4));
        }
        Ordering::Equal
    }

    pub fn matches(&self, id: &Oid) -> bool {
        self.hex_len <= id.kind().hex_len() && self.cmp_id(id.as_bytes()) == Ordering::Equal
    }
}
