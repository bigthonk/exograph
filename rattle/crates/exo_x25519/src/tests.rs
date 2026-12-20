//! Known answers from RFC 7748 (sections 5.2 and 6.1), and inputs at the edges: the top
//! bit of u, u-coordinates of p and above, and points of small order. Every expected
//! value was also computed with Python's `cryptography` (OpenSSL).

use super::*;

fn arr(s: &str) -> [u8; 32] {
    let b = s.as_bytes();
    assert_eq!(b.len(), 64, "test constant of the wrong length");
    let mut out = [0u8; 32];
    for (i, o) in out.iter_mut().enumerate() {
        let hi = (b[2 * i] as char).to_digit(16);
        let lo = (b[2 * i + 1] as char).to_digit(16);
        match (hi, lo) {
            (Some(h), Some(l)) => *o = (h * 16 + l) as u8,
            _ => panic!("bad hex in a test: {s}"),
        }
    }
    out
}

fn hex(b: &[u8]) -> String {
    let mut s = String::new();
    for x in b {
        s.push_str(&format!("{x:02x}"));
    }
    s
}

#[test]
fn rfc7748_5_2_vectors() {
    let k = arr("a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4");
    let u = arr("e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c");
    assert_eq!(
        hex(&x25519(&k, &u)),
        "c3da55379de9c6908e94ea4df28d084f32eccf03491c71f754b4075577a28552"
    );
    let k = arr("4b66e9d4d1b4673c5ad22691957d6af5c11b6421e0ea01d42ca4169e7918ba0d");
    let u = arr("e5210f12786811d3f4b7959d0538ae2c31dbe7106fc03c3efc4cd549c715a493");
    assert_eq!(
        hex(&x25519(&k, &u)),
        "95cbde9476e8907d7aade45cb4b873f88b595a68799fa152e6f8f7647aac7957"
    );
}

/// Section 5.2's iteration: k = u = 9, then k, u = X25519(k, u), k.
#[test]
fn rfc7748_5_2_iterated_1_and_1000_times() {
    let mut k = BASE_POINT;
    let mut u = BASE_POINT;
    for i in 0..1000 {
        let r = x25519(&k, &u);
        u = k;
        k = r;
        if i == 0 {
            assert_eq!(
                hex(&k),
                "422c8e7a6227d7bca1350b3e2bb7279f7897b87bb6854b783c60e80311ae3079"
            );
        }
    }
    assert_eq!(
        hex(&k),
        "684cf59ba83309552800ef566f2f4d3c1c3887c49360e3875f2eb94d99532c51"
    );
}

#[test]
fn rfc7748_6_1_diffie_hellman() {
    let a = arr("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a");
    let b = arr("5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb");
    let pa = public_key(&a);
    let pb = public_key(&b);
    assert_eq!(
        hex(&pa),
        "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"
    );
    assert_eq!(
        hex(&pb),
        "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f"
    );
    let want = "4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742";
    assert_eq!(
        shared_secret(&a, &pb).map(|s| hex(&s)),
        Ok(want.to_string())
    );
    assert_eq!(
        shared_secret(&b, &pa).map(|s| hex(&s)),
        Ok(want.to_string())
    );
}

#[test]
fn the_top_bit_of_u_is_ignored() {
    let k = arr("a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4");
    let mut u = arr("e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c");
    u[31] |= 0x80;
    assert_eq!(
        hex(&x25519(&k, &u)),
        "c3da55379de9c6908e94ea4df28d084f32eccf03491c71f754b4075577a28552"
    );
}

/// p + 9 encodes the same point as 9 (RFC 7748 asks that non-canonical values be
/// accepted and taken modulo p).
#[test]
fn a_non_canonical_u_is_taken_modulo_p() {
    let k = arr("a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4");
    // p + 9 = 2^255 - 10, little-endian.
    let mut p_plus_9 = [0xffu8; 32];
    p_plus_9[0] = 0xf6;
    p_plus_9[31] = 0x7f;
    let want = "1c9fd88f45606d932a80c71824ae151d15d73e77de38e8e000852e614fae7019";
    assert_eq!(hex(&x25519(&k, &p_plus_9)), want);
    assert_eq!(hex(&x25519(&k, &BASE_POINT)), want);
}

/// u = 0, 1 and p - 1 (= -1) are of small order: every scalar gives zero, which
/// `shared_secret` refuses. p and p + 1 encode 0 and 1 again.
#[test]
fn points_of_small_order_are_refused() {
    let k = arr("a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4");
    let zero = [0u8; 32];
    let mut one = [0u8; 32];
    one[0] = 1;
    let mut p_minus_1 = [0xffu8; 32];
    p_minus_1[0] = 0xec;
    p_minus_1[31] = 0x7f;
    let mut p = [0xffu8; 32];
    p[0] = 0xed;
    p[31] = 0x7f;
    let mut p_plus_1 = p;
    p_plus_1[0] = 0xee;
    // The order-8 point of RFC 7748's errata list and of libsodium's blocklist.
    let order_8 = arr("e0eb7a7c3b41b8ae1656e3faf19fc46ada098deb9c32b1fd866205165f49b800");
    for (name, u) in [
        ("0", zero),
        ("1", one),
        ("p-1", p_minus_1),
        ("p", p),
        ("p+1", p_plus_1),
        ("order 8", order_8),
    ] {
        assert_eq!(x25519(&k, &u), [0u8; 32], "u = {name}");
        assert_eq!(shared_secret(&k, &u), Err(LowOrderPoint), "u = {name}");
    }
}

#[test]
fn clamping_makes_equivalent_scalars_agree() {
    let k = arr("a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4");
    let mut k2 = k;
    k2[0] |= 7;
    k2[31] |= 0x80;
    k2[31] &= !0x40;
    assert_eq!(public_key(&k), public_key(&k2));
}

/// The field encoding: every value below p comes back as it went in, and values from p
/// up are reduced.
#[test]
fn field_round_trips() {
    let samples = [
        [0u8; 32],
        BASE_POINT,
        arr("ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f"),
        arr("0000000000000000000000000000000000000000000000000000000000000040"),
        arr("e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c"),
    ];
    for s in samples {
        assert_eq!(field::to_bytes(&field::from_bytes(&s)), s);
    }
    let p = arr("edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f");
    assert_eq!(field::to_bytes(&field::from_bytes(&p)), [0u8; 32]);
    let top = arr("ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f");
    let mut want = [0u8; 32];
    want[0] = 18;
    assert_eq!(
        field::to_bytes(&field::from_bytes(&top)),
        want,
        "2^255 - 1 = 18 mod p"
    );
}

#[test]
fn inversion() {
    let a = field::from_bytes(&arr(
        "e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c",
    ));
    let one = field::to_bytes(&field::mul(&a, &field::invert(&a)));
    let mut want = [0u8; 32];
    want[0] = 1;
    assert_eq!(one, want);
    assert_eq!(field::to_bytes(&field::invert(&field::Fe::ZERO)), [0u8; 32]);
}
