//! Git object ids (the reference's `util::Oid`). Hex, SHA-256 and line ids are in
//! `exo_hash`.

use std::fmt;

use exo_hash::{hex_decode, hex_encode};

/// A git object id: 20 bytes (SHA-1) or 32 bytes (SHA-256).
///
/// Contract section 0: full lowercase hex in tool calls and vault text.
#[derive(Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct Oid {
    len: u8,
    bytes: [u8; 32],
}

impl Oid {
    /// From raw bytes. `None` unless there are exactly 20 or 32 of them.
    pub fn from_bytes(bytes: &[u8]) -> Option<Oid> {
        if bytes.len() != 20 && bytes.len() != 32 {
            return None;
        }
        let mut buf = [0u8; 32];
        for (i, b) in bytes.iter().enumerate() {
            buf[i] = *b;
        }
        Some(Oid {
            len: bytes.len() as u8,
            bytes: buf,
        })
    }

    /// From full lowercase hex: 40 or 64 digits. `None` for anything else, including
    /// abbreviations.
    pub fn from_hex(hex: &str) -> Option<Oid> {
        if hex.len() != 40 && hex.len() != 64 {
            return None;
        }
        Oid::from_bytes(&hex_decode(hex)?)
    }

    /// The raw bytes, 20 or 32 of them.
    pub fn as_bytes(&self) -> &[u8] {
        if self.len == 20 {
            &self.bytes[..20]
        } else {
            &self.bytes
        }
    }

    /// Full lowercase hex.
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
        write!(f, "Oid({})", self.to_hex())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn object_ids() {
        let sha1 = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";
        let oid = Oid::from_hex(sha1).unwrap();
        assert_eq!(oid.to_hex(), sha1);
        assert_eq!(oid.to_string(), sha1);
        assert_eq!(format!("{oid:?}"), format!("Oid({sha1})"));
        assert_eq!(oid.as_bytes().len(), 20);
        let sha256_id = "ab".repeat(32);
        assert_eq!(Oid::from_hex(&sha256_id).unwrap().to_hex(), sha256_id);
        assert_eq!(Oid::from_hex(&sha256_id).unwrap().as_bytes().len(), 32);
        for bad in [
            "",
            "4f2a9c0",
            &sha1[1..],
            &sha1.to_uppercase(),
            &format!("{sha1}0"),
            &"é".repeat(20),
            &"g".repeat(40),
        ] {
            assert_eq!(Oid::from_hex(bad), None, "{bad:?}");
        }
        assert_eq!(Oid::from_bytes(&[0; 19]), None);
        assert_eq!(Oid::from_bytes(&[0; 33]), None);
        assert!(Oid::from_bytes(&[0; 20]).unwrap() < Oid::from_bytes(&[1; 20]).unwrap());
    }
}
