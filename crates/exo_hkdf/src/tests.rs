//! Known answers: the HMAC-SHA-256 cases of RFC 4231 and the HKDF-SHA-256 cases of
//! RFC 5869 (appendix A, cases 1 to 3). Each expected value is the RFC's, and was also
//! checked with Python's `hmac`.

use super::*;
use exo_hash::{hex_decode, hex_encode};

fn h(s: &str) -> Vec<u8> {
    match hex_decode(s) {
        Some(v) => v,
        None => panic!("bad hex in a test: {s}"),
    }
}

fn repeat(byte: u8, n: usize) -> Vec<u8> {
    vec![byte; n]
}

fn range(from: u8, to_inclusive: u8) -> Vec<u8> {
    (from..=to_inclusive).collect()
}

#[test]
fn rfc4231_cases() {
    let long_key = repeat(0xaa, 131);
    // (RFC 4231 case number, key, data, HMAC-SHA-256); case 5 is the truncated one below.
    let cases: [(u32, Vec<u8>, &[u8], &str); 6] = [
        (1, repeat(0x0b, 20), b"Hi There", "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"),
        (2, b"Jefe".to_vec(), b"what do ya want for nothing?", "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"),
        (3, repeat(0xaa, 20), &[0xdd; 50], "773ea91e36800e46854db8ebd09181a72959098b3ef8c122d9635514ced565fe"),
        (4, range(1, 25), &[0xcd; 50], "82558a389a443c0ea4cc819899f2083a85f0faa3e578f8077a2e3ff46729665b"),
        (6, long_key.clone(), b"Test Using Larger Than Block-Size Key - Hash Key First", "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54"),
        (7, long_key, b"This is a test using a larger than block-size key and a larger than block-size data. The key needs to be hashed before being used by the HMAC algorithm.", "9b09ffa71b942fcb27635fbcd5b0e944bfdc63644f0713938a7f51535c3a35e2"),
    ];
    for (case, key, data, want) in cases.iter() {
        assert_eq!(
            hex_encode(&hmac_sha256(key, data)),
            *want,
            "RFC 4231 case {case}"
        );
        assert!(hmac_sha256_verify(key, data, &h(want)));
    }
}

/// RFC 4231 case 5: the tag truncated to 128 bits.
#[test]
fn rfc4231_truncated_case() {
    let tag = hmac_sha256(&repeat(0x0c, 20), b"Test With Truncation");
    assert_eq!(hex_encode(&tag[..16]), "a3b6167473100ee06e0c796c2955552b");
}

#[test]
fn verify_refuses_a_wrong_or_short_tag() {
    let tag = hmac_sha256(b"key", b"data");
    let mut wrong = tag;
    wrong[31] ^= 1;
    assert!(!hmac_sha256_verify(b"key", b"data", &wrong));
    assert!(!hmac_sha256_verify(b"key", b"data", &tag[..31]));
    assert!(!hmac_sha256_verify(b"key", b"data", b""));
    assert!(!hmac_sha256_verify(b"kez", b"data", &tag));
}

#[test]
fn a_key_of_exactly_one_block_is_not_hashed() {
    // 64 bytes is used as it is, 65 bytes is hashed: the two give different MACs, and the
    // 65-byte key gives the MAC of its digest.
    let k64 = repeat(7, 64);
    let k65 = repeat(7, 65);
    assert_ne!(hmac_sha256(&k64, b"m"), hmac_sha256(&k65, b"m"));
    assert_eq!(hmac_sha256(&k65, b"m"), hmac_sha256(&sha256(&k65), b"m"));
}

#[test]
fn streaming_matches_one_shot() {
    let data = range(0, 200);
    let whole = hmac_sha256(b"secret", &data);
    for cut in 0..=data.len() {
        let mut mac = HmacSha256::new(b"secret");
        mac.update(&data[..cut]);
        mac.update(&data[cut..]);
        assert_eq!(mac.finalize(), whole, "split at {cut}");
    }
}

#[test]
fn debug_shows_no_key() {
    let shown = format!("{:?}", HmacSha256::new(b"hunter2"));
    assert_eq!(shown, "HmacSha256 { .. }");
}

fn hkdf(salt: &[u8], ikm: &[u8], info: &[u8], len: usize) -> (String, String) {
    let prk = hkdf_extract(salt, ikm);
    let mut okm = vec![0u8; len];
    assert_eq!(hkdf_expand(&prk, info, &mut okm), Ok(()));
    (hex_encode(&prk), hex_encode(&okm))
}

#[test]
fn rfc5869_case_1() {
    let (prk, okm) = hkdf(
        &range(0x00, 0x0c),
        &repeat(0x0b, 22),
        &range(0xf0, 0xf9),
        42,
    );
    assert_eq!(
        prk,
        "077709362c2e32df0ddc3f0dc47bba6390b6c73bb50f9c3122ec844ad7c2b3e5"
    );
    assert_eq!(
        okm,
        "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"
    );
}

#[test]
fn rfc5869_case_2() {
    let (prk, okm) = hkdf(
        &range(0x60, 0xaf),
        &range(0x00, 0x4f),
        &range(0xb0, 0xff),
        82,
    );
    assert_eq!(
        prk,
        "06a6b88c5853361a06104c9ceb35b45cef760014904671014a193f40c15fc244"
    );
    assert_eq!(
        okm,
        "b11e398dc80327a1c8e7f78c596a49344f012eda2d4efad8a050cc4c19afa97c59045a99cac7827271cb41c65e590e09da3275600c2f09b8367793a9aca3db71cc30c58179ec3e87c14c01d5c1f3434f1d87"
    );
}

/// Case 3: empty salt and info. The salt stands for 32 zero bytes.
#[test]
fn rfc5869_case_3() {
    let (prk, okm) = hkdf(b"", &repeat(0x0b, 22), b"", 42);
    assert_eq!(
        prk,
        "19ef24a32c717b167f33a91d6f648bdf96596776afdb6377ac434c1c293ccb04"
    );
    assert_eq!(
        okm,
        "8da4e775a563c18f715f802a063c5a31b8a11f5c5ee1879ec3454e5f3c738d2d9d201395faa4b61a96c8"
    );
    assert_eq!(
        hkdf_extract(b"", &repeat(0x0b, 22)),
        hkdf_extract(&[0u8; 32], &repeat(0x0b, 22))
    );
}

#[test]
fn expand_to_the_limit_and_past_it() {
    let prk = hkdf_extract(b"", b"x");
    let mut most = vec![0u8; HKDF_MAX_OUTPUT];
    assert_eq!(hkdf_expand(&prk, b"", &mut most), Ok(()));
    assert_eq!(
        hex_encode(&most[HKDF_MAX_OUTPUT - 16..]),
        "ec50caef6aac4e368c8ea05f96cfe1ec"
    );
    let mut too_many = vec![0xeeu8; HKDF_MAX_OUTPUT + 1];
    assert_eq!(
        hkdf_expand(&prk, b"", &mut too_many),
        Err(HkdfError::OutputTooLong)
    );
    assert!(
        too_many.iter().all(|b| *b == 0xee),
        "nothing is written on refusal"
    );
}

#[test]
fn expand_of_nothing_and_a_prefix() {
    let prk = hkdf_extract(b"salt", b"ikm");
    let mut empty: [u8; 0] = [];
    assert_eq!(hkdf_expand(&prk, b"info", &mut empty), Ok(()));
    let mut long = [0u8; 100];
    let mut short = [0u8; 33];
    assert_eq!(hkdf_expand(&prk, b"info", &mut long), Ok(()));
    assert_eq!(hkdf_expand(&prk, b"info", &mut short), Ok(()));
    assert_eq!(&long[..33], &short[..]);
}
