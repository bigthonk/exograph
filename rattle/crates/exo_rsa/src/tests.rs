use super::*;

mod vectors;

fn h(s: &str) -> Vec<u8> {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len() / 2 + 1);
    let mut i = 0;
    // An odd count of digits has an implied leading zero.
    if b.len() % 2 == 1 {
        out.push(digit(b[0]));
        i = 1;
    }
    while i + 1 < b.len() {
        out.push(digit(b[i]) * 16 + digit(b[i + 1]));
        i += 2;
    }
    out
}

fn digit(c: u8) -> u8 {
    match (c as char).to_digit(16) {
        Some(d) => d as u8,
        None => panic!("bad hex digit in a test: {c}"),
    }
}

fn key(n: &str, e: &str) -> PublicKey {
    match PublicKey::new(&h(n), &h(e)) {
        Ok(k) => k,
        Err(err) => panic!("key: {err}"),
    }
}

fn hash_of(name: &str) -> Hash {
    match name {
        "Sha256" => Hash::Sha256,
        "Sha384" => Hash::Sha384,
        "Sha512" => Hash::Sha512,
        _ => panic!("unknown hash {name}"),
    }
}

fn verify(scheme: &str, k: &PublicKey, hash: Hash, msg: &[u8], sig: &[u8]) -> Result<(), RsaError> {
    match scheme {
        "Pkcs1" => verify_pkcs1v15(k, hash, msg, sig),
        "Pss" => verify_pss(k, hash, msg, sig),
        _ => panic!("unknown scheme {scheme}"),
    }
}

#[test]
fn every_valid_signature_verifies() {
    for (bits, n, e, hash, scheme, msg, sig) in vectors::VALID {
        let k = key(n, e);
        assert_eq!(k.bits(), *bits);
        let r = verify(scheme, &k, hash_of(hash), &h(msg), &h(sig));
        assert_eq!(r, Ok(()), "{bits} {hash} {scheme}");
    }
}

/// Each valid signature fails under the other scheme, another hash, another message, any
/// one flipped bit (a sample of positions), and when cut or lengthened.
#[test]
fn every_change_is_refused() {
    for (bits, n, e, hash, scheme, msg, sig) in vectors::VALID {
        let k = key(n, e);
        let hash = hash_of(hash);
        let msg = h(msg);
        let sig = h(sig);
        let other_scheme = if *scheme == "Pkcs1" { "Pss" } else { "Pkcs1" };
        let bad = Err(RsaError::BadSignature);
        assert_eq!(
            verify(other_scheme, &k, hash, &msg, &sig),
            bad,
            "{bits} {scheme} as {other_scheme}"
        );
        for other in [Hash::Sha256, Hash::Sha384, Hash::Sha512] {
            if other != hash {
                assert_eq!(
                    verify(scheme, &k, other, &msg, &sig),
                    bad,
                    "{bits} {scheme} {other:?}"
                );
            }
        }
        let mut other_msg = msg.clone();
        other_msg.push(b'!');
        assert_eq!(
            verify(scheme, &k, hash, &other_msg, &sig),
            bad,
            "{bits} {scheme} message"
        );
        for pos in [0, 1, sig.len() / 2, sig.len() - 1] {
            for bit in [0, 7] {
                let mut s = sig.clone();
                s[pos] ^= 1 << bit;
                assert_eq!(
                    verify(scheme, &k, hash, &msg, &s),
                    bad,
                    "{bits} {scheme} byte {pos} bit {bit}"
                );
            }
        }
        assert_eq!(
            verify(scheme, &k, hash, &msg, &sig[1..]),
            bad,
            "{bits} {scheme} short"
        );
        let mut long = vec![0u8];
        long.extend_from_slice(&sig);
        assert_eq!(
            verify(scheme, &k, hash, &msg, &long),
            bad,
            "{bits} {scheme} leading zero"
        );
        assert_eq!(
            verify(scheme, &k, hash, &msg, b""),
            bad,
            "{bits} {scheme} empty"
        );
    }
}

/// A signature equal to or above n is refused (RFC 8017, RSAVP1 step 1).
#[test]
fn a_signature_not_below_n_is_refused() {
    let k = key(vectors::N2048, "010001");
    let n = h(vectors::N2048);
    assert_eq!(
        verify_pkcs1v15(&k, Hash::Sha256, b"m", &n),
        Err(RsaError::BadSignature)
    );
    assert_eq!(
        verify_pss(&k, Hash::Sha256, b"m", &[0xff; 256]),
        Err(RsaError::BadSignature)
    );
}

/// PSS with any salt length but the digest's is refused, as TLS 1.3 requires.
#[test]
fn pss_salts_of_other_lengths_are_refused() {
    let k = key(vectors::N2048, "010001");
    for (msg, sig) in [vectors::PSS_SALT_0, vectors::PSS_SALT_20] {
        assert_eq!(
            verify_pss(&k, Hash::Sha256, &h(msg), &h(sig)),
            Err(RsaError::BadSignature)
        );
    }
}

/// A SHA-1 PKCS #1 signature is not accepted as any of the three hashes.
#[test]
fn sha1_signatures_are_refused() {
    let k = key(vectors::N2048, "010001");
    let (msg, sig) = vectors::PKCS1_SHA1;
    for hash in [Hash::Sha256, Hash::Sha384, Hash::Sha512] {
        assert_eq!(
            verify_pkcs1v15(&k, hash, &h(msg), &h(sig)),
            Err(RsaError::BadSignature)
        );
    }
}

#[test]
fn exponent_three_verifies() {
    let (n, msg, sig) = vectors::E3;
    let k = key(n, "03");
    assert_eq!(verify_pkcs1v15(&k, Hash::Sha256, &h(msg), &h(sig)), Ok(()));
}

#[test]
fn bad_keys_are_refused() {
    let n = h(vectors::N2048);
    let (n1024, _, _) = vectors::N1024;
    assert_eq!(
        PublicKey::new(&h(n1024), &h("010001")).map(|_| ()),
        Err(RsaError::BadKey),
        "1024 bits"
    );
    for e in ["", "00", "01", "02", "010000", "0000"] {
        assert_eq!(
            PublicKey::new(&n, &h(e)).map(|_| ()),
            Err(RsaError::BadKey),
            "e = {e:?}"
        );
    }
    assert_eq!(
        PublicKey::new(&n, &n).map(|_| ()),
        Err(RsaError::BadKey),
        "e = n"
    );
    let mut even = n.clone();
    let last = even.len() - 1;
    even[last] &= 0xfe;
    assert_eq!(
        PublicKey::new(&even, &h("010001")).map(|_| ()),
        Err(RsaError::BadKey),
        "even n"
    );
    assert_eq!(
        PublicKey::new(&[0xff; 1025], &h("010001")).map(|_| ()),
        Err(RsaError::BadKey),
        "8200 bits"
    );
    let mut padded_e = vec![0u8; 10];
    padded_e.extend_from_slice(&h("010001"));
    assert!(PublicKey::new(&n, &padded_e).is_ok(), "leading zeros in e");
}

/// The DigestInfo prefixes are those of RFC 8017, section 9.2, note 1.
#[test]
fn digest_info_prefixes() {
    let want = [
        (Hash::Sha256, "3031300d060960864801650304020105000420"),
        (Hash::Sha384, "3041300d060960864801650304020205000430"),
        (Hash::Sha512, "3051300d060960864801650304020305000440"),
    ];
    for (hash, prefix) in want {
        assert_eq!(hash.digest_info_prefix(), h(prefix).as_slice(), "{hash:?}");
    }
}
