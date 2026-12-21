//! Tests against certificates made by `gen/vectors.py` (Python's cryptography and hand-made
//! DER variants) and github.com's real chain.

mod vectors;

use crate::sig::parse_algorithm;
use crate::{
    BasicConstraints, GeneralName, KEY_USAGE_DIGITAL_SIGNATURE, KEY_USAGE_KEY_CERT_SIGN,
    PublicKeyInfo, SignatureAlgorithm, X509Error, matches_dns_name, matches_ip, oids, parse,
    verify_signature,
};
use exo_der::tag;
use vectors::*;

fn unhex(s: &str) -> Vec<u8> {
    let b = s.as_bytes();
    let mut out = Vec::new();
    let mut i = 0;
    while i + 1 < b.len() {
        let hi = (b[i] as char).to_digit(16).unwrap();
        let lo = (b[i + 1] as char).to_digit(16).unwrap();
        out.push((hi * 16 + lo) as u8);
        i += 2;
    }
    out
}

/// Checks `child`'s signature under `issuer`'s key.
fn signed_by(child: &[u8], issuer: &[u8]) -> Result<(), X509Error> {
    let c = parse(child).unwrap();
    let i = parse(issuer).unwrap();
    verify_signature(
        c.signature_algorithm.unwrap(),
        &i.public_key,
        c.tbs,
        c.signature,
    )
}

#[test]
fn the_fields_of_a_leaf_are_read() {
    let der = unhex(LEAF);
    let c = parse(&der).unwrap();
    assert_eq!(c.version, 3);
    assert_eq!(c.der, &der[..]);
    assert_eq!(c.signature_algorithm, Some(SignatureAlgorithm::EcdsaSha256));
    assert_eq!(c.not_before, 1_767_225_600); // 2026-01-01T00:00:00Z
    assert_eq!(c.not_after, 2_082_758_400); // 2036-01-01T00:00:00Z
    assert!(
        matches!(c.public_key, PublicKeyInfo::Ec { curve: exo_ecdsa::Curve::P256, point } if point.len() == 65)
    );
    assert_eq!(
        c.basic_constraints,
        Some(BasicConstraints {
            ca: false,
            path_len: None
        })
    );
    assert_eq!(c.key_usage, Some(KEY_USAGE_DIGITAL_SIGNATURE));
    assert_eq!(c.ext_key_usage, Some(vec![oids::SERVER_AUTH]));
    assert!(!c.has_name_constraints);
    let names = c.subject_alt_names.unwrap();
    assert_eq!(
        names,
        vec![
            GeneralName::Dns(b"example.test"),
            GeneralName::Dns(b"*.wild.example.test"),
            GeneralName::Ip(&[192, 0, 2, 1]),
            GeneralName::Ip(&[0x20, 0x01, 0x0d, 0xb8, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1]),
            GeneralName::Other,
        ]
    );
    // The issuer of the leaf is the subject of its CA, byte for byte.
    let ca = unhex(CA_P256);
    assert_eq!(c.issuer, parse(&ca).unwrap().subject);
    // The TBS is the first element of the certificate, as encoded.
    assert_eq!(&der[4..4 + c.tbs.len()], c.tbs);
}

#[test]
fn the_fields_of_cas_and_roots_are_read() {
    let root = unhex(ROOT_P384);
    let r = parse(&root).unwrap();
    assert_eq!(r.subject, r.issuer);
    assert_eq!(r.signature_algorithm, Some(SignatureAlgorithm::EcdsaSha384));
    assert!(
        matches!(r.public_key, PublicKeyInfo::Ec { curve: exo_ecdsa::Curve::P384, point } if point.len() == 97)
    );
    assert_eq!(
        r.basic_constraints,
        Some(BasicConstraints {
            ca: true,
            path_len: None
        })
    );
    assert_eq!(
        r.key_usage.map(|k| k & KEY_USAGE_KEY_CERT_SIGN),
        Some(KEY_USAGE_KEY_CERT_SIGN)
    );
    assert_eq!(r.subject_alt_names, None);
    assert_eq!(r.ext_key_usage, None);

    let ca = unhex(CA_P256);
    let c = parse(&ca).unwrap();
    assert_eq!(
        c.basic_constraints,
        Some(BasicConstraints {
            ca: true,
            path_len: Some(0)
        })
    );
    assert_eq!(c.issuer, r.subject);

    let rsa = unhex(ROOT_RSA);
    let k = parse(&rsa).unwrap();
    assert_eq!(
        k.signature_algorithm,
        Some(SignatureAlgorithm::RsaPkcs1Sha256)
    );
    match k.public_key {
        PublicKeyInfo::Rsa { n, e } => {
            assert_eq!(n.len(), 256);
            assert_eq!(e, &[1, 0, 1]);
        }
        _ => panic!("not an RSA key"),
    }

    // A version 1 certificate has no extensions.
    let v1 = unhex(V1);
    let c = parse(&v1).unwrap();
    assert_eq!(c.version, 1);
    assert_eq!(c.basic_constraints, None);
    assert_eq!(c.key_usage, None);
}

#[test]
fn signatures_verify_under_the_issuer_s_key() {
    let pairs: [(&str, &str, SignatureAlgorithm); 8] = [
        (ROOT_P384, ROOT_P384, SignatureAlgorithm::EcdsaSha384),
        (CA_P256, ROOT_P384, SignatureAlgorithm::EcdsaSha384),
        (LEAF, CA_P256, SignatureAlgorithm::EcdsaSha256),
        (ROOT_RSA, ROOT_RSA, SignatureAlgorithm::RsaPkcs1Sha256),
        (LEAF_RSA384, ROOT_RSA, SignatureAlgorithm::RsaPkcs1Sha384),
        (LEAF_PSS256, ROOT_RSA, SignatureAlgorithm::RsaPssSha256),
        (LEAF_PSS512, ROOT_RSA, SignatureAlgorithm::RsaPssSha512),
        (
            LEAF_UNKNOWN_NONCRITICAL,
            CA_P256,
            SignatureAlgorithm::EcdsaSha256,
        ),
    ];
    for (child, issuer, alg) in pairs {
        let c = unhex(child);
        assert_eq!(parse(&c).unwrap().signature_algorithm, Some(alg));
        assert_eq!(signed_by(&c, &unhex(issuer)), Ok(()), "{alg:?}");
    }
}

#[test]
fn github_s_chain_verifies_up_to_the_usertrust_root() {
    let leaf = unhex(GITHUB_LEAF);
    let ca = unhex(GITHUB_CA);
    let e46 = unhex(GITHUB_ROOT_E46);
    let root = unhex(USERTRUST_ECC);
    assert_eq!(signed_by(&leaf, &ca), Ok(()));
    assert_eq!(signed_by(&ca, &e46), Ok(()));
    assert_eq!(signed_by(&e46, &root), Ok(()));
    assert_eq!(signed_by(&root, &root), Ok(()));
    let l = parse(&leaf).unwrap();
    assert_eq!(l.not_before, 1_793_318_400); // 2026-10-30T00:00:00Z
    assert_eq!(l.not_after, 1_801_094_399); // 2027-01-27T23:59:59Z
    let names = l.subject_alt_names.unwrap();
    assert!(matches_dns_name(&names, "github.com"));
    assert!(matches_dns_name(&names, "WWW.GitHub.com."));
    assert!(!matches_dns_name(&names, "api.github.com"));
    assert!(!matches_dns_name(&names, "github.com.evil.test"));
    assert_eq!(
        l.ext_key_usage
            .as_ref()
            .map(|e| e.contains(&oids::SERVER_AUTH)),
        Some(true)
    );
    assert_eq!(l.basic_constraints.map(|b| b.ca), Some(false));
    let c = parse(&ca).unwrap();
    assert_eq!(
        c.basic_constraints,
        Some(BasicConstraints {
            ca: true,
            path_len: Some(0)
        })
    );
    assert_eq!(c.issuer, parse(&e46).unwrap().subject);
}

#[test]
fn wrong_keys_and_changed_bytes_are_refused() {
    let leaf = unhex(LEAF);
    // Signed by the CA, not the root.
    assert_eq!(
        signed_by(&leaf, &unhex(ROOT_P384)),
        Err(X509Error::BadSignature)
    );
    // A P-256 signature under the RSA root's key: the key does not fit the algorithm.
    assert_eq!(
        signed_by(&leaf, &unhex(ROOT_RSA)),
        Err(X509Error::Unsupported)
    );
    assert_eq!(
        signed_by(&unhex(LEAF_PSS256), &unhex(CA_P256)),
        Err(X509Error::Unsupported)
    );
    // One bit changed in the signed part, then in the signature.
    let c = parse(&leaf).unwrap();
    let ca = unhex(CA_P256);
    let key = parse(&ca).unwrap().public_key;
    let alg = c.signature_algorithm.unwrap();
    let mut tbs = c.tbs.to_vec();
    tbs[40] ^= 1;
    assert_eq!(
        verify_signature(alg, &key, &tbs, c.signature),
        Err(X509Error::BadSignature)
    );
    let mut sig = c.signature.to_vec();
    let last = sig.len() - 1;
    sig[last] ^= 1;
    assert_eq!(
        verify_signature(alg, &key, c.tbs, &sig),
        Err(X509Error::BadSignature)
    );
    // The RSA root's signature over another message.
    let p = unhex(LEAF_PSS256);
    let pc = parse(&p).unwrap();
    let r = unhex(ROOT_RSA);
    let rk = parse(&r).unwrap().public_key;
    assert_eq!(
        verify_signature(SignatureAlgorithm::RsaPssSha256, &rk, c.tbs, pc.signature),
        Err(X509Error::BadSignature)
    );
    // A PSS signature checked as PKCS #1 v1.5, and the reverse.
    assert_eq!(
        verify_signature(
            SignatureAlgorithm::RsaPkcs1Sha256,
            &rk,
            pc.tbs,
            pc.signature
        ),
        Err(X509Error::BadSignature)
    );
    let k = unhex(LEAF_RSA384);
    let kc = parse(&k).unwrap();
    assert_eq!(
        verify_signature(SignatureAlgorithm::RsaPssSha384, &rk, kc.tbs, kc.signature),
        Err(X509Error::BadSignature)
    );
}

#[test]
fn unsupported_signature_algorithms_parse_without_one() {
    // SHA-1 and a PSS salt shorter than the digest: the certificate is read (a store may
    // hold such roots, which are trusted for their key), but nothing it signs verifies.
    for v in [LEAF_SHA1, LEAF_PSS_SALT20] {
        let der = unhex(v);
        let c = parse(&der).unwrap();
        assert_eq!(c.signature_algorithm, None);
        assert!(matches!(c.public_key, PublicKeyInfo::Ec { .. }));
    }
}

#[test]
fn what_cannot_be_judged_is_refused() {
    assert_eq!(
        parse(&unhex(LEAF_UNKNOWN_CRITICAL)),
        Err(X509Error::UnknownCriticalExtension)
    );
    assert!(parse(&unhex(LEAF_UNKNOWN_NONCRITICAL)).is_ok());
    assert_eq!(
        parse(&unhex(DUPLICATE_EXTENSION)),
        Err(X509Error::DuplicateExtension)
    );
    assert_eq!(parse(&unhex(INNER_ALG_MISMATCH)), Err(X509Error::Malformed));
    assert_eq!(parse(&unhex(PADDED_SERIAL)), Err(X509Error::Malformed));
    assert_eq!(parse(&unhex(TRAILING_BYTE)), Err(X509Error::Malformed));
    assert_eq!(parse(&unhex(TRUNCATED)), Err(X509Error::Malformed));
    assert_eq!(parse(&[]), Err(X509Error::Malformed));
    // A version 4 (the INTEGER 3).
    let mut der = unhex(LEAF);
    let at = der
        .windows(5)
        .position(|w| w == [0xa0, 0x03, 0x02, 0x01, 0x02])
        .unwrap();
    der[at + 4] = 3;
    assert_eq!(parse(&der), Err(X509Error::Malformed));
}

#[test]
fn any_prefix_or_changed_byte_is_read_without_a_panic() {
    for v in [LEAF, LEAF_PSS256, GITHUB_LEAF] {
        let der = unhex(v);
        let mut n = 0;
        while n < der.len() {
            assert!(parse(&der[..n]).is_err());
            n += 1;
        }
        let mut i = 0;
        while i < der.len() {
            for x in [0x01u8, 0x80, 0xff] {
                let mut d = der.clone();
                d[i] ^= x;
                if let Ok(c) = parse(&d) {
                    // Whatever still parses is checked without a panic.
                    if let Some(alg) = c.signature_algorithm {
                        let _ = verify_signature(alg, &c.public_key, c.tbs, c.signature);
                    }
                }
            }
            i += 1;
        }
    }
}

#[test]
fn dns_names_match_as_rfc_6125_says() {
    let names = [
        GeneralName::Dns(b"example.test"),
        GeneralName::Dns(b"*.wild.example.test"),
        GeneralName::Dns(b"*.com"),
        GeneralName::Dns(b"f*.part.test"),
        GeneralName::Dns(b"a.*.mid.test"),
        GeneralName::Dns(b"Trailing.Test."),
        GeneralName::Ip(&[192, 0, 2, 1]),
        GeneralName::Other,
    ];
    let yes = [
        "example.test",
        "EXAMPLE.test",
        "example.test.",
        "x.wild.example.test",
        "X-Y.Wild.Example.Test",
        "trailing.test",
    ];
    let no = [
        "",
        ".",
        "example",
        "www.example.test",
        "example.test..",
        "wild.example.test",
        "a.b.wild.example.test",
        ".wild.example.test",
        "x.com",
        "com",
        "foo.part.test",
        "fx.part.test",
        "a.b.mid.test",
        "192.0.2.1",
        "examplextest",
        "example.tes",
    ];
    for h in yes {
        assert!(matches_dns_name(&names, h), "{h}");
    }
    for h in no {
        assert!(!matches_dns_name(&names, h), "{h}");
    }
    assert!(!matches_dns_name(&[], "example.test"));
}

#[test]
fn ip_addresses_match_only_ip_entries() {
    let names = [
        GeneralName::Dns(b"192.0.2.2"),
        GeneralName::Ip(&[192, 0, 2, 1]),
        GeneralName::Ip(&[0x20, 0x01, 0x0d, 0xb8, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1]),
    ];
    assert!(matches_ip(&names, &[192, 0, 2, 1]));
    assert!(matches_ip(
        &names,
        &[0x20, 0x01, 0x0d, 0xb8, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1]
    ));
    assert!(!matches_ip(&names, &[192, 0, 2, 2]));
    assert!(!matches_ip(&names, &[192, 0, 2]));
    assert!(!matches_ip(&names, &[]));
    // An IPv4 address mapped into IPv6 is another address.
    assert!(!matches_ip(
        &names,
        &[0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xff, 0xff, 192, 0, 2, 1]
    ));
}
fn tlv(tag: u8, body: &[u8]) -> Vec<u8> {
    let mut v = vec![tag, body.len() as u8];
    v.extend_from_slice(body);
    v
}

/// The contents of an RSA-PSS AlgorithmIdentifier with these parameter fields.
fn pss(fields: &[Vec<u8>]) -> Vec<u8> {
    let mut v = tlv(tag::OID, oids::RSA_PSS);
    v.extend(tlv(tag::SEQUENCE, &fields.concat()));
    v
}

fn hash_id(oid: &[u8], null: bool) -> Vec<u8> {
    let mut body = tlv(tag::OID, oid);
    if null {
        body.extend([tag::NULL, 0]);
    }
    tlv(tag::SEQUENCE, &body)
}

fn mgf(oid: &[u8], hash: &[u8]) -> Vec<u8> {
    let mut body = tlv(tag::OID, oid);
    body.extend_from_slice(&hash_id(hash, true));
    tlv(0xa1, &tlv(tag::SEQUENCE, &body))
}

#[test]
fn rsa_pss_parameters_are_read_strictly() {
    let sha1 = [0x2b, 0x0e, 0x03, 0x02, 0x1a];
    let h256 = tlv(0xa0, &hash_id(oids::SHA256, true));
    let h384 = tlv(0xa0, &hash_id(oids::SHA384, false));
    let m256 = mgf(oids::MGF1, oids::SHA256);
    let m384 = mgf(oids::MGF1, oids::SHA384);
    let salt = |n: u8| tlv(0xa2, &[tag::INTEGER, 1, n]);
    let ok = |f: &[Vec<u8>]| parse_algorithm(&pss(f));

    assert_eq!(
        ok(&[h256.clone(), m256.clone(), salt(32)]),
        Ok(SignatureAlgorithm::RsaPssSha256)
    );
    assert_eq!(
        ok(&[h384.clone(), m384.clone(), salt(48)]),
        Ok(SignatureAlgorithm::RsaPssSha384)
    );
    // Fields left out take the SHA-1 and salt-20 defaults, which are not accepted.
    assert_eq!(ok(&[]), Err(X509Error::Unsupported));
    assert_eq!(
        ok(&[h256.clone(), m256.clone()]),
        Err(X509Error::Unsupported)
    );
    assert_eq!(ok(&[h256.clone(), salt(32)]), Err(X509Error::Unsupported));
    assert_eq!(ok(&[m256.clone(), salt(32)]), Err(X509Error::Unsupported));
    // Other hashes, mask functions and salts.
    assert_eq!(
        ok(&[tlv(0xa0, &hash_id(&sha1, true)), m256.clone(), salt(32)]),
        Err(X509Error::Unsupported)
    );
    assert_eq!(
        ok(&[h256.clone(), m384.clone(), salt(32)]),
        Err(X509Error::Unsupported)
    );
    assert_eq!(
        ok(&[h256.clone(), mgf(oids::SHA256, oids::SHA256), salt(32)]),
        Err(X509Error::Unsupported)
    );
    assert_eq!(
        ok(&[h256.clone(), m256.clone(), salt(20)]),
        Err(X509Error::Unsupported)
    );
    assert_eq!(
        ok(&[h256.clone(), m256.clone(), salt(64)]),
        Err(X509Error::Unsupported)
    );
    // Malformed: a trailer field, fields out of order, NULL with contents, a field that
    // holds two values, and malformed wins over unsupported.
    assert_eq!(
        ok(&[
            h256.clone(),
            m256.clone(),
            salt(32),
            tlv(0xa3, &[tag::INTEGER, 1, 1])
        ]),
        Err(X509Error::Malformed)
    );
    assert_eq!(
        ok(&[m256.clone(), h256.clone(), salt(32)]),
        Err(X509Error::Malformed)
    );
    let mut bad_null = tlv(tag::OID, oids::SHA256);
    bad_null.extend([tag::NULL, 1, 0]);
    assert_eq!(
        ok(&[
            tlv(0xa0, &tlv(tag::SEQUENCE, &bad_null)),
            m256.clone(),
            salt(32)
        ]),
        Err(X509Error::Malformed)
    );
    let two = [hash_id(oids::SHA256, true), hash_id(oids::SHA256, true)].concat();
    assert_eq!(
        ok(&[tlv(0xa0, &two), m256.clone(), salt(32)]),
        Err(X509Error::Malformed)
    );
    let mut bad_mgf = tlv(tag::OID, oids::MGF1);
    bad_mgf.extend(tlv(tag::SEQUENCE, &bad_null));
    let bad_mgf = tlv(0xa1, &tlv(tag::SEQUENCE, &bad_mgf));
    assert_eq!(
        ok(&[tlv(0xa0, &hash_id(&sha1, true)), bad_mgf, salt(32)]),
        Err(X509Error::Malformed)
    );
    // No parameters at all, and PKCS #1 v1.5 without its NULL.
    assert_eq!(
        parse_algorithm(&tlv(tag::OID, oids::RSA_PSS)),
        Err(X509Error::Malformed)
    );
    assert_eq!(
        parse_algorithm(&tlv(tag::OID, oids::SHA256_WITH_RSA)),
        Err(X509Error::Malformed)
    );
    // ECDSA with parameters.
    let mut e = tlv(tag::OID, oids::ECDSA_SHA256);
    e.extend([tag::NULL, 0]);
    assert_eq!(parse_algorithm(&e), Err(X509Error::Malformed));
}

#[test]
fn purposes_and_key_usages_are_judged() {
    let leaf = unhex(LEAF);
    let mut c = parse(&leaf).unwrap();
    assert!(c.allows_server_auth());
    assert!(c.allows_key_usage(KEY_USAGE_DIGITAL_SIGNATURE));
    assert!(!c.allows_key_usage(KEY_USAGE_KEY_CERT_SIGN));
    let client_auth: &[u8] = &[0x2b, 0x06, 0x01, 0x05, 0x05, 0x07, 0x03, 0x02];
    c.ext_key_usage = Some(vec![client_auth]);
    assert!(!c.allows_server_auth());
    c.ext_key_usage = Some(vec![client_auth, oids::ANY_EXT_KEY_USAGE]);
    assert!(c.allows_server_auth());
    c.ext_key_usage = Some(vec![]);
    assert!(!c.allows_server_auth());
    c.ext_key_usage = None;
    c.key_usage = None;
    assert!(c.allows_server_auth());
    assert!(c.allows_key_usage(KEY_USAGE_KEY_CERT_SIGN));
    let root = unhex(ROOT_P384);
    let r = parse(&root).unwrap();
    assert!(r.allows_key_usage(KEY_USAGE_KEY_CERT_SIGN));
    assert!(!r.allows_key_usage(KEY_USAGE_DIGITAL_SIGNATURE));
}
