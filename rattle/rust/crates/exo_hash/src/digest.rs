//! The digests the contract derives from SHA-256: note checksums, line ids and the
//! short hex ids (`src/util.rs` in the Rust reference).

use crate::hex::{hex_decode_array, hex_encode};
use crate::sha1::sha1;
use crate::sha256::{SHA256_LEN, sha256};

const CHECKSUM_PREFIX: &str = "sha256:";

/// SHA-256 of `bytes` as 64 lowercase hex digits.
pub fn sha256_hex(bytes: &[u8]) -> String {
    hex_encode(&sha256(bytes))
}

/// SHA-1 of `bytes` as 40 lowercase hex digits.
pub fn sha1_hex(bytes: &[u8]) -> String {
    hex_encode(&sha1(bytes))
}

/// The first `digits` hex digits of the SHA-256 of `bytes`, or all 64 when `digits` is
/// larger. The reference writes this as `sha256_hex(x)[..n].to_string()`, with 8 for an
/// author id, 12 for a line id and 16 for a credential reference.
pub fn sha256_hex_prefix(bytes: &[u8], digits: usize) -> String {
    let mut hex = sha256_hex(bytes);
    if digits < hex.len() {
        hex.truncate(digits);
    }
    hex
}

/// A note checksum over the file's bytes: `sha256:` and 64 hex digits (contract section 0).
pub fn note_checksum(file_bytes: &[u8]) -> String {
    checksum_to_string(&sha256(file_bytes))
}

/// Formats stored checksum bytes (`note.checksum`) the way tools print them.
pub fn checksum_to_string(sha: &[u8]) -> String {
    let mut out = String::with_capacity(CHECKSUM_PREFIX.len() + SHA256_LEN * 2);
    out.push_str(CHECKSUM_PREFIX);
    out.push_str(&hex_encode(sha));
    out
}

/// The 32 bytes of a `sha256:<64 hex>` string. `None` for any other form.
pub fn parse_checksum(s: &str) -> Option<[u8; SHA256_LEN]> {
    let hex = s.strip_prefix(CHECKSUM_PREFIX)?;
    hex_decode_array::<SHA256_LEN>(hex)
}

/// The part of a note line that its id is computed over: the line without leading
/// whitespace, without the `- ` list marker and without trailing whitespace
/// (contract 4.4).
pub fn line_body(line: &str) -> &str {
    let s = line.trim_start();
    let s = match s.strip_prefix("- ") {
        Some(rest) => rest,
        None => s,
    };
    s.trim_end()
}

/// The id of a note line: the first 12 hex digits of the SHA-256 of [`line_body`]
/// (contract 4.4).
pub fn line_id(line: &str) -> String {
    sha256_hex_prefix(line_body(line).as_bytes(), 12)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The reference's `checksums` test (src/util.rs).
    #[test]
    fn checksums() {
        let c = note_checksum(b"");
        assert_eq!(
            c,
            "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        let raw = parse_checksum(&c).unwrap();
        assert_eq!(raw, sha256(b""));
        assert_eq!(checksum_to_string(&raw), c);
        assert_eq!(parse_checksum("sha256:abcd"), None);
        assert_eq!(parse_checksum(&c[7..]), None);
    }

    #[test]
    fn parse_checksum_rejects_other_forms() {
        let hex = "ab".repeat(32);
        assert_eq!(parse_checksum(&format!("sha256:{hex}")), Some([0xab; 32]));
        for bad in [
            String::new(),
            "sha256:".to_string(),
            format!("SHA256:{hex}"),
            format!("sha1:{hex}"),
            format!(" sha256:{hex}"),
            format!("sha256:{hex} "),
            format!("sha256:{hex}00"),
            format!("sha256:{}", &hex[..63]),
            format!("sha256:{}", &hex[..62]),
            format!("sha256:{}", hex.to_uppercase()),
            format!("sha256:{}", "é".repeat(32)),
            format!("sha256:sha256:{hex}"),
        ] {
            assert_eq!(parse_checksum(&bad), None, "{bad:?}");
        }
    }

    /// Contract 4.4: "The first example line in section 4.2 has line id 7eb7bae91f7a."
    /// The reference's `line_id_matches_the_contract_example` (src/util.rs).
    #[test]
    fn line_id_matches_the_contract_example() {
        let line = "- [decision] Price lookups go through code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c #inferred (by:claude-code@015ee0e9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)";
        assert_eq!(line_id(line), "7eb7bae91f7a");
        assert_eq!(line_id(&format!("  {line}  \r\n")), "7eb7bae91f7a");
        assert_eq!(line_id(&line[2..]), "7eb7bae91f7a");
        assert_eq!(line_body("\t- [x] done  "), "[x] done");
        assert_ne!(line_id("- depends_on [[Claims Intake]]"), "7eb7bae91f7a");
    }

    #[test]
    fn line_body_edges() {
        assert_eq!(line_body(""), "");
        assert_eq!(line_body("   "), "");
        assert_eq!(line_body("-"), "-");
        assert_eq!(line_body("- "), "");
        assert_eq!(line_body("- - x"), "- x", "one marker is removed");
        assert_eq!(line_body("-x"), "-x");
        assert_eq!(
            line_body("\u{a0}- x\u{2003}"),
            "x",
            "Unicode whitespace, as str::trim"
        );
        assert_eq!(line_id(""), "e3b0c44298fc");
    }

    #[test]
    fn hex_digests_and_prefixes() {
        assert_eq!(
            sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert_eq!(sha1_hex(b"abc"), "a9993e364706816aba3e25717850c26c9cd0d89d");
        assert_eq!(sha256_hex_prefix(b"abc", 0), "");
        assert_eq!(sha256_hex_prefix(b"abc", 8), "ba7816bf");
        assert_eq!(sha256_hex_prefix(b"abc", 12), "ba7816bf8f01");
        assert_eq!(sha256_hex_prefix(b"abc", 16), "ba7816bf8f01cfea");
        assert_eq!(sha256_hex_prefix(b"abc", 64), sha256_hex(b"abc"));
        assert_eq!(sha256_hex_prefix(b"abc", usize::MAX), sha256_hex(b"abc"));
    }

    /// `token_hash` in src/access/credential.rs goes through hex and back; the bytes are
    /// the digest itself.
    #[test]
    fn credential_token_hash_shape() {
        let token = "exg_0123456789ab_secret";
        let direct = sha256(token.as_bytes());
        let through_hex = hex_decode_array::<32>(&sha256_hex(token.as_bytes()));
        assert_eq!(through_hex, Some(direct));
        assert!(crate::ct_eq(&direct, &direct));
    }
}
