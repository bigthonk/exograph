//! Tests against chains made by `gen/vectors.py` and github.com's real chain.

mod vectors;

use crate::*;
use vectors::*;

/// 2030-01-01T00:00:00Z, inside every generated certificate's validity unless its name
/// says otherwise.
const NOW: i64 = 1_893_456_000;
/// 2026-12-20T00:00:00Z, when github.com's chain was fetched.
const GITHUB_NOW: i64 = 1_797_724_800;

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

fn store(anchors: &[&str]) -> TrustStore {
    TrustStore {
        anchors: anchors.iter().map(|a| unhex(a)).collect(),
        skipped: 0,
    }
}

/// Verifies the chain of hex certificates for `host` at `now`.
fn check(store: &TrustStore, chain: &[&str], host: &str, now: i64) -> Result<(), TrustError> {
    let ders: Vec<Vec<u8>> = chain.iter().map(|c| unhex(c)).collect();
    let refs: Vec<&[u8]> = ders.iter().map(|d| d.as_slice()).collect();
    verify_server(store, &refs, host, now)
}

#[test]
fn a_good_chain_is_trusted_for_each_of_its_names() {
    let s = store(&[ROOT]);
    for host in [
        "host.test",
        "HOST.Test",
        "host.test.",
        "a.wild.test",
        "192.0.2.7",
        "2001:db8::7",
        "[2001:db8::7]",
        "[2001:0db8:0:0:0:0:0:7]",
    ] {
        assert_eq!(check(&s, &[LEAF, CA], host, NOW), Ok(()), "{host}");
    }
    // At both ends of the validity period.
    assert_eq!(check(&s, &[LEAF, CA], "host.test", 1_767_225_600), Ok(()));
    assert_eq!(check(&s, &[LEAF, CA], "host.test", 2_082_758_400), Ok(()));
    // A leaf straight under the anchor, an RSA chain, a leaf with no extensions but its
    // names, and one for any purpose.
    assert_eq!(check(&s, &[LEAF_UNDER_ROOT], "host.test", NOW), Ok(()));
    assert_eq!(
        check(&store(&[RSA_ROOT]), &[LEAF_UNDER_RSA], "host.test", NOW),
        Ok(())
    );
    assert_eq!(check(&s, &[LEAF_BARE, CA], "host.test", NOW), Ok(()));
    assert_eq!(check(&s, &[LEAF_ANY_PURPOSE, CA], "host.test", NOW), Ok(()));
    // An intermediate limited to server authentication.
    assert_eq!(
        check(
            &s,
            &[LEAF_UNDER_SERVER_EKU, CA_SERVER_EKU],
            "host.test",
            NOW
        ),
        Ok(())
    );
    // Extra, unrelated and repeated certificates in any order are passed over.
    assert_eq!(
        check(
            &s,
            &[LEAF, RSA_ROOT, LEAF, LOOP_A, CA, CA],
            "host.test",
            NOW
        ),
        Ok(())
    );
    // The anchor itself sent by the server is fine too.
    assert_eq!(check(&s, &[LEAF, CA, ROOT], "host.test", NOW), Ok(()));
}

#[test]
fn the_leaf_must_be_for_this_host_now_and_for_servers() {
    let s = store(&[ROOT]);
    for host in [
        "other.test",
        "www.host.test",
        "wild.test",
        "a.b.wild.test",
        "192.0.2.8",
        "2001:db8::8",
        "::ffff:192.0.2.7",
        "",
        "host test",
        "host.test/x",
        "[host.test]",
    ] {
        assert_eq!(
            check(&s, &[LEAF, CA], host, NOW),
            Err(TrustError::NameMismatch),
            "{host}"
        );
    }
    assert_eq!(
        check(&s, &[LEAF_NO_SAN, CA], "host.test", NOW),
        Err(TrustError::NameMismatch)
    );
    assert_eq!(
        check(&s, &[LEAF_EXPIRED, CA], "host.test", NOW),
        Err(TrustError::Expired)
    );
    assert_eq!(
        check(&s, &[LEAF_FUTURE, CA], "host.test", NOW),
        Err(TrustError::NotYetValid)
    );
    assert_eq!(
        check(&s, &[LEAF, CA], "host.test", 1_767_225_599),
        Err(TrustError::NotYetValid)
    );
    assert_eq!(
        check(&s, &[LEAF, CA], "host.test", 2_082_758_401),
        Err(TrustError::Expired)
    );
    for leaf in [
        LEAF_IS_CA,
        LEAF_CLIENT_ONLY,
        LEAF_NO_DIGITAL_SIGNATURE,
        LEAF_NAME_CONSTRAINTS,
    ] {
        assert_eq!(
            check(&s, &[leaf, CA], "host.test", NOW),
            Err(TrustError::NotForServers)
        );
    }
}

#[test]
fn each_intermediate_must_be_allowed_to_issue() {
    let s = store(&[ROOT]);
    for (leaf, ca) in [
        (LEAF_UNDER_NOT_CA, CA_NOT_CA),
        (LEAF_UNDER_NO_BASIC_CONSTRAINTS, CA_NO_BASIC_CONSTRAINTS),
        (LEAF_UNDER_NO_CERT_SIGN, CA_NO_CERT_SIGN),
        (LEAF_UNDER_CLIENT_ONLY, CA_CLIENT_ONLY),
        (LEAF_UNDER_NAME_CONSTRAINTS, CA_NAME_CONSTRAINTS),
    ] {
        assert_eq!(
            check(&s, &[leaf, ca], "host.test", NOW),
            Err(TrustError::UnknownIssuer)
        );
    }
    // The CA is expired at NOW, but valid in 2026 when the leaf is too.
    assert_eq!(
        check(&s, &[LEAF, CA_EXPIRED], "host.test", NOW),
        Err(TrustError::UnknownIssuer)
    );
    // A path passes over the expired copy to the good one, in either order.
    assert_eq!(check(&s, &[LEAF, CA_EXPIRED, CA], "host.test", NOW), Ok(()));
    assert_eq!(check(&s, &[LEAF, CA, CA_EXPIRED], "host.test", NOW), Ok(()));
}

#[test]
fn path_length_constraints_and_depth_are_kept() {
    let s = store(&[ROOT]);
    assert_eq!(
        check(
            &s,
            &[LEAF_BELOW_PATHLEN_0, CA_BELOW_PATHLEN_0, CA_PATHLEN_0],
            "host.test",
            NOW
        ),
        Err(TrustError::UnknownIssuer)
    );
    assert_eq!(
        check(
            &s,
            &[LEAF_BELOW_PATHLEN_1, CA_BELOW_PATHLEN_1, CA_PATHLEN_1],
            "host.test",
            NOW
        ),
        Ok(())
    );
    // Six intermediates are allowed, seven are not.
    let six = [
        LEAF_DEPTH_6,
        DEPTH_6,
        DEPTH_5,
        DEPTH_4,
        DEPTH_3,
        DEPTH_2,
        DEPTH_1,
    ];
    assert_eq!(check(&s, &six, "host.test", NOW), Ok(()));
    let seven = [
        LEAF_DEPTH_7,
        DEPTH_7,
        DEPTH_6,
        DEPTH_5,
        DEPTH_4,
        DEPTH_3,
        DEPTH_2,
        DEPTH_1,
    ];
    assert_eq!(
        check(&s, &seven, "host.test", NOW),
        Err(TrustError::UnknownIssuer)
    );
    // A missing link.
    let gap = [LEAF_DEPTH_6, DEPTH_6, DEPTH_5, DEPTH_3, DEPTH_2, DEPTH_1];
    assert_eq!(
        check(&s, &gap, "host.test", NOW),
        Err(TrustError::UnknownIssuer)
    );
}

#[test]
fn unknown_issuers_loops_and_search_bounds() {
    let s = store(&[ROOT]);
    assert_eq!(
        check(&s, &[LEAF], "host.test", NOW),
        Err(TrustError::UnknownIssuer)
    );
    assert_eq!(
        check(&s, &[LEAF_WRONG_KEY, CA], "host.test", NOW),
        Err(TrustError::UnknownIssuer)
    );
    assert_eq!(
        check(&store(&[RSA_ROOT]), &[LEAF, CA], "host.test", NOW),
        Err(TrustError::UnknownIssuer)
    );
    assert_eq!(
        check(&store(&[]), &[LEAF, CA], "host.test", NOW),
        Err(TrustError::UnknownIssuer)
    );
    // A root with nameConstraints anchors nothing, even for a name it permits.
    assert_eq!(
        check(
            &store(&[ROOT_NAME_CONSTRAINTS]),
            &[LEAF_UNDER_ROOT_NAME_CONSTRAINTS],
            "host.test",
            NOW
        ),
        Err(TrustError::UnknownIssuer)
    );
    assert!(
        parse(&unhex(ROOT_NAME_CONSTRAINTS))
            .unwrap()
            .has_name_constraints
    );
    // A loop of two CAs ends.
    assert_eq!(
        check(&s, &[LEAF_UNDER_LOOP, LOOP_A, LOOP_B], "host.test", NOW),
        Err(TrustError::UnknownIssuer)
    );
    // 155 verifying dead ends exhaust the 64 signature checks.
    let mut fan = vec![LEAF_UNDER_FAN];
    fan.extend([FAN_1_0, FAN_1_1, FAN_1_2, FAN_1_3, FAN_1_4]);
    fan.extend([FAN_2_0, FAN_2_1, FAN_2_2, FAN_2_3, FAN_2_4]);
    fan.extend([FAN_3_0, FAN_3_1, FAN_3_2, FAN_3_3, FAN_3_4]);
    assert_eq!(fan.len(), MAX_PRESENTED);
    assert_eq!(
        check(&s, &fan, "host.test", NOW),
        Err(TrustError::TooManySteps)
    );
    // Fewer dead ends are searched to the end.
    let small = [LEAF_UNDER_FAN, FAN_1_0, FAN_1_1, FAN_2_0, FAN_2_1, FAN_3_0];
    assert_eq!(
        check(&s, &small, "host.test", NOW),
        Err(TrustError::UnknownIssuer)
    );
    // No certificates, too many, and a leaf that does not parse.
    assert_eq!(
        verify_server(&s, &[], "host.test", NOW),
        Err(TrustError::BadChainLength)
    );
    let mut many = vec![LEAF, CA];
    many.extend([RSA_ROOT; 15]);
    assert_eq!(
        check(&s, &many, "host.test", NOW),
        Err(TrustError::BadChainLength)
    );
    assert_eq!(
        verify_server(&s, &[&[0x30, 0x00]], "host.test", NOW),
        Err(TrustError::BadCertificate(exo_x509::X509Error::Malformed))
    );
    // A certificate in the middle that does not parse is passed over.
    let ders = [unhex(LEAF), vec![0x30, 0x03, 0x02, 0x01], unhex(CA)];
    let refs: Vec<&[u8]> = ders.iter().map(|d| d.as_slice()).collect();
    assert_eq!(verify_server(&s, &refs, "host.test", NOW), Ok(()));
}

#[test]
fn github_s_chain_reaches_either_store_root() {
    let cross = store(&[USERTRUST_ECC]);
    let own = store(&[SECTIGO_E46]);
    let both = store(&[USERTRUST_ECC, SECTIGO_E46]);
    let chain = [GITHUB_LEAF, GITHUB_CA, GITHUB_E46_CROSS];
    assert_eq!(check(&cross, &chain, "github.com", GITHUB_NOW), Ok(()));
    assert_eq!(check(&own, &chain, "github.com", GITHUB_NOW), Ok(()));
    assert_eq!(
        check(&own, &chain[..2], "www.github.com", GITHUB_NOW),
        Ok(())
    );
    assert_eq!(check(&both, &chain, "GitHub.com", GITHUB_NOW), Ok(()));
    // Without the cross-signed root, USERTrust alone cannot be reached.
    assert_eq!(
        check(&cross, &chain[..2], "github.com", GITHUB_NOW),
        Err(TrustError::UnknownIssuer)
    );
    assert_eq!(
        check(&both, &chain, "gitlab.com", GITHUB_NOW),
        Err(TrustError::NameMismatch)
    );
    assert_eq!(
        check(&both, &chain, "api.github.com", GITHUB_NOW),
        Err(TrustError::NameMismatch)
    );
    // 2027-02-01: the leaf has expired.
    assert_eq!(
        check(&both, &chain, "github.com", 1_801_440_000),
        Err(TrustError::Expired)
    );
    assert_eq!(
        check(&store(&[ROOT]), &chain, "github.com", GITHUB_NOW),
        Err(TrustError::UnknownIssuer)
    );
}

#[test]
fn base64_is_strict() {
    let good: [(&str, &[u8]); 7] = [
        ("", b""),
        ("Zg==", b"f"),
        ("Zm8=", b"fo"),
        ("Zm9v", b"foo"),
        ("Zm9vYg==", b"foob"),
        ("Zm9vYmE=", b"fooba"),
        ("Zm9vYmFy", b"foobar"),
    ];
    for (text, bytes) in good {
        assert_eq!(
            base64_decode(text.as_bytes()),
            Some(bytes.to_vec()),
            "{text}"
        );
    }
    assert_eq!(base64_decode(b"+/+/"), Some(vec![0xfb, 0xff, 0xbf]));
    for bad in [
        "Zg=", "Zh==", "Zm9=", "Z===", "====", "Zm9v=", "=Zm9", "Zm=v", "Zm 9v", "Zm9v\n", "Zm-_",
        "Zm9",
    ] {
        assert_eq!(base64_decode(bad.as_bytes()), None, "{bad:?}");
    }
}

#[test]
fn pem_blocks_are_found_in_any_text() {
    let root = unhex(ROOT);
    let rsa = unhex(RSA_ROOT);
    let (one, skipped) = certificates(ROOT_PEM.as_bytes());
    assert_eq!((one, skipped), (vec![root.clone()], 0));
    // Comments, other block types, CRLF line ends and blanks around lines.
    let text = format!(
        "# a comment\n-----BEGIN TRUSTED CERTIFICATE-----\nAAAA\n-----END TRUSTED CERTIFICATE-----\n{}\r\n  junk  \n{}",
        ROOT_PEM.replace('\n', "\r\n"),
        RSA_ROOT_PEM.replace('\n', " \t\n")
    );
    assert_eq!(
        certificates(text.as_bytes()),
        (vec![root.clone(), rsa.clone()], 0)
    );
    // A block with bad base64, one never ended, an END with no BEGIN, an empty block.
    let bad = ROOT_PEM.replacen("M", "!", 1);
    let unended = RSA_ROOT_PEM.replace("-----END CERTIFICATE-----\n", "");
    let text = format!(
        "-----END CERTIFICATE-----\n{bad}-----BEGIN CERTIFICATE-----\n-----END CERTIFICATE-----\n{}{unended}",
        ROOT_PEM
    );
    assert_eq!(certificates(text.as_bytes()), (vec![root.clone()], 3));
    // A BEGIN inside a block: the first is dropped, the second read.
    let text = format!("{unended}{}", ROOT_PEM);
    assert_eq!(certificates(text.as_bytes()), (vec![root.clone()], 1));
    assert_eq!(certificates(b""), (vec![], 0));
}

#[test]
fn stores_load_what_parses() {
    let s = TrustStore::from_pem(format!("{ROOT_PEM}{RSA_ROOT_PEM}").as_bytes());
    assert_eq!((s.len(), s.skipped(), s.is_empty()), (2, 0, false));
    assert_eq!(check(&s, &[LEAF, CA], "host.test", NOW), Ok(()));
    // A block of base64 that is not a certificate is skipped.
    let s = TrustStore::from_pem(b"-----BEGIN CERTIFICATE-----\nMAA=\n-----END CERTIFICATE-----\n");
    assert_eq!((s.len(), s.skipped()), (0, 1));
}

#[test]
fn hosts_are_read_as_addresses_or_names() {
    let v6 = |s: &str| match parse_host(s) {
        Some(Host::Ip(a)) if a.len() == 16 => Some(a),
        _ => None,
    };
    assert_eq!(parse_host("192.0.2.7"), Some(Host::Ip(vec![192, 0, 2, 7])));
    assert_eq!(parse_host("0.0.0.0"), Some(Host::Ip(vec![0, 0, 0, 0])));
    assert_eq!(parse_host("255.255.255.255"), Some(Host::Ip(vec![255; 4])));
    // Not IPv4: these are read as names, which no certificate here has.
    for s in ["256.0.0.1", "1.2.3", "01.2.3.4", "1.2.3.4.5", "1..2.3"] {
        assert_eq!(parse_host(s), Some(Host::Dns(s.to_string())), "{s}");
    }
    let mut loopback = vec![0u8; 16];
    loopback[15] = 1;
    assert_eq!(v6("::1"), Some(loopback.clone()));
    assert_eq!(v6("[::1]"), Some(loopback));
    assert_eq!(v6("::"), Some(vec![0; 16]));
    let mut a = vec![0u8; 16];
    a[0] = 0x20;
    a[1] = 0x01;
    a[2] = 0x0d;
    a[3] = 0xb8;
    a[15] = 7;
    assert_eq!(v6("2001:db8::7"), Some(a.clone()));
    assert_eq!(v6("2001:DB8:0:0:0:0:0:7"), Some(a.clone()));
    assert_eq!(v6("2001:db8:0::0:7"), Some(a));
    let mut m = vec![0u8; 16];
    m[10] = 0xff;
    m[11] = 0xff;
    m[12] = 192;
    m[14] = 2;
    m[15] = 7;
    assert_eq!(v6("::ffff:192.0.2.7"), Some(m));
    let mut tail = vec![0u8; 16];
    tail[0] = 0xfe;
    tail[1] = 0x80;
    tail[15] = 1;
    assert_eq!(
        v6("fe80::"),
        Some({
            let mut f = vec![0u8; 16];
            f[0] = 0xfe;
            f[1] = 0x80;
            f
        })
    );
    assert_eq!(v6("fe80:0:0:0:0:0:0:1"), Some(tail));
    for s in [
        ":",
        ":::",
        "1::2::3",
        ":1:2:3:4:5:6:7",
        "1:2:3:4:5:6:7:",
        "1:2:3:4:5:6:7",
        "1:2:3:4:5:6:7:8:9",
        "1:2:3:4:5:6:7::8",
        "12345::",
        "g::",
        "[::1",
        "::1]",
        "::1.2.3",
        "1:2:3:4:5:6:7:1.2.3.4",
        "fe80::1%eth0",
        "[]",
    ] {
        assert!(v6(s).is_none(), "{s}");
    }
    assert_eq!(
        parse_host("Example.COM."),
        Some(Host::Dns("Example.COM.".to_string()))
    );
    for s in ["", ".", "a b", "a/b", "a@b", "é.test", &"a".repeat(254)] {
        assert!(!matches!(parse_host(s), Some(Host::Dns(_))), "{s}");
    }
}
