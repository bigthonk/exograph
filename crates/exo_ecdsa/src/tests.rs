use super::*;

mod vectors;

fn h(s: &str) -> Vec<u8> {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len() / 2 + 1);
    let mut i = 0;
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

fn hex(b: &[u8]) -> String {
    let mut s = String::new();
    for x in b {
        s.push_str(&format!("{x:02x}"));
    }
    s
}

fn curve_of(name: &str) -> Curve {
    match name {
        "P256" => Curve::P256,
        "P384" => Curve::P384,
        _ => panic!("unknown curve {name}"),
    }
}

fn key(curve: Curve, s: &str) -> PublicKey {
    match PublicKey::from_sec1(curve, &h(s)) {
        Ok(k) => k,
        Err(e) => panic!("key {s}: {e}"),
    }
}

/// A DER INTEGER of a big-endian magnitude.
fn der_int(mag: &[u8]) -> Vec<u8> {
    let mut start = 0;
    while start + 1 < mag.len() && mag[start] == 0 {
        start += 1;
    }
    let mut body = mag[start..].to_vec();
    if body.is_empty() {
        body.push(0);
    }
    if body[0] & 0x80 != 0 {
        body.insert(0, 0);
    }
    let mut out = vec![0x02, body.len() as u8];
    out.extend_from_slice(&body);
    out
}

fn der_sig(r: &[u8], s: &[u8]) -> Vec<u8> {
    let mut body = der_int(r);
    body.extend_from_slice(&der_int(s));
    let mut out = vec![0x30, body.len() as u8];
    out.extend_from_slice(&body);
    out
}

/// The SEC 1 encoding of 2 × G on `curve`: a valid key that signed none of the vectors.
fn two_g(curve: &str) -> String {
    for (c, k, x, y) in vectors::MULTIPLES {
        if *c == curve && *k == "2" {
            return format!("04{x}{y}");
        }
    }
    panic!("no 2G for {curve}");
}

const P256_N: &str = "ffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551";

#[test]
fn every_valid_signature_verifies() {
    for (curve, pk, digest, sig) in vectors::VALID {
        let k = key(curve_of(curve), pk);
        assert_eq!(verify(&k, &h(digest), &h(sig)), Ok(()), "{curve} {digest}");
    }
}

/// Every valid signature fails for another digest, under another key, and with any one
/// bit flipped (a sample of positions).
#[test]
fn every_change_is_refused() {
    let bad = Err(EcdsaError::BadSignature);
    for (i, (curve, pk, digest, sig)) in vectors::VALID.iter().enumerate() {
        let k = key(curve_of(curve), pk);
        let d = h(digest);
        let s = h(sig);
        let mut other = d.clone();
        other[0] ^= 1;
        assert_eq!(verify(&k, &other, &s), bad, "{i} digest");
        // A digest change past the curve's size is not seen: the digest is truncated to
        // the order's length (FIPS 186-5, 6.4.2).
        if d.len() > curve_of(curve).size() {
            let mut tail = d.clone();
            let last = tail.len() - 1;
            tail[last] ^= 1;
            assert_eq!(verify(&k, &tail, &s), Ok(()), "{i} truncated tail");
        }
        for pos in [4, s.len() / 2, s.len() - 1] {
            let mut t = s.clone();
            t[pos] ^= 0x01;
            assert_eq!(verify(&k, &d, &t), bad, "{i} byte {pos}");
        }
        let other_key = key(curve_of(curve), &two_g(curve));
        assert_eq!(verify(&other_key, &d, &s), bad, "{i} other key");
    }
}

/// (r, n - s) is also a valid signature; ECDSA verification accepts both, as OpenSSL does.
#[test]
fn the_negated_s_also_verifies() {
    let k = key(Curve::P256, vectors::P256_KEY);
    let d = h(vectors::P256_DIGEST);
    let n = num(P256_N);
    let s = num(vectors::P256_S);
    let neg_s = to_bytes(&sub_big(&n, &s), 32);
    assert_eq!(
        verify_raw(&k, &d, &h(vectors::P256_R), &h(vectors::P256_S)),
        Ok(())
    );
    assert_eq!(verify_raw(&k, &d, &h(vectors::P256_R), &neg_s), Ok(()));
}

#[test]
fn r_and_s_out_of_range_are_refused() {
    let k = key(Curve::P256, vectors::P256_KEY);
    let d = h(vectors::P256_DIGEST);
    let r = h(vectors::P256_R);
    let s = h(vectors::P256_S);
    let n = h(P256_N);
    let n_plus_s = to_bytes(&add_big(&num(P256_N), &num(vectors::P256_S)), 33);
    let bad = Err(EcdsaError::BadSignature);
    assert_eq!(verify_raw(&k, &d, &[0], &s), bad, "r = 0");
    assert_eq!(verify_raw(&k, &d, &r, &[]), bad, "s = 0");
    assert_eq!(verify_raw(&k, &d, &n, &s), bad, "r = n");
    assert_eq!(verify_raw(&k, &d, &r, &n), bad, "s = n");
    assert_eq!(verify_raw(&k, &d, &r, &n_plus_s), bad, "s + n");
    assert_eq!(verify_raw(&k, &d, &r, &[0xff; 33]), bad, "s too long");
    assert_eq!(verify(&k, &d, &der_sig(&[0], &s)), bad, "DER r = 0");
}

#[test]
fn keys_that_are_not_points_on_the_curve_are_refused() {
    let good = h(vectors::P256_KEY);
    let mut off = good.clone();
    off[64] ^= 1;
    let mut compressed = vec![0x02 | (good[64] & 1)];
    compressed.extend_from_slice(&good[1..33]);
    let mut x_is_p = good.clone();
    x_is_p[1..33].copy_from_slice(&h(
        "ffffffff00000001000000000000000000000000ffffffffffffffffffffffff",
    ));
    let cases: [(&str, Vec<u8>); 7] = [
        ("off the curve", off),
        ("compressed", compressed),
        ("infinity", vec![0x00]),
        ("empty", vec![]),
        ("short", good[..64].to_vec()),
        ("x = p", x_is_p),
        ("P-384 length", vec![0x04; 97]),
    ];
    for (name, bytes) in cases {
        assert_eq!(
            PublicKey::from_sec1(Curve::P256, &bytes).map(|_| ()),
            Err(EcdsaError::BadKey),
            "{name}"
        );
    }
    assert_eq!(
        PublicKey::from_sec1(Curve::P384, &good).map(|_| ()),
        Err(EcdsaError::BadKey),
        "P-256 key as P-384"
    );
}

/// Strict DER only: each malformation of a valid signature is refused.
#[test]
fn signatures_that_are_not_strict_der_are_refused() {
    let k = key(Curve::P256, vectors::P256_KEY);
    let d = h(vectors::P256_DIGEST);
    let r = h(vectors::P256_R);
    let s = h(vectors::P256_S);
    let good = der_sig(&r, &s);
    assert_eq!(verify(&k, &d, &good), Ok(()));
    assert!(parse_signature(&good).is_some());

    let mut trailing = good.clone();
    trailing.push(0);
    let mut wrong_tag = good.clone();
    wrong_tag[0] = 0x31;
    let mut long_form = vec![0x30, 0x81, good[1]];
    long_form.extend_from_slice(&good[2..]);
    // r with a needless leading zero.
    let mut padded_r = vec![0x02, (r.len() + 1) as u8, 0x00];
    padded_r.extend_from_slice(&r);
    if r[0] & 0x80 != 0 {
        padded_r = vec![0x02, (r.len() + 2) as u8, 0x00, 0x00];
        padded_r.extend_from_slice(&r);
    }
    let mut body = padded_r;
    body.extend_from_slice(&der_int(&s));
    let mut needless_zero = vec![0x30, body.len() as u8];
    needless_zero.extend_from_slice(&body);
    // r negative: its sign byte removed when it has one, or its top bit set.
    let mut neg_body = vec![0x02, 1, 0x80];
    neg_body.extend_from_slice(&der_int(&s));
    let mut negative = vec![0x30, neg_body.len() as u8];
    negative.extend_from_slice(&neg_body);
    let mut short_len = good.clone();
    short_len[1] -= 1;
    let cases: [(&str, Vec<u8>); 8] = [
        ("trailing byte", trailing),
        ("set tag", wrong_tag),
        ("long-form length", long_form),
        ("needless leading zero", needless_zero),
        ("negative r", negative),
        ("length one short", short_len),
        ("empty", vec![]),
        ("one INTEGER", {
            let mut v = vec![0x30, 0];
            let i = der_int(&r);
            v[1] = i.len() as u8;
            v.extend_from_slice(&i);
            v
        }),
    ];
    for (name, der) in cases {
        assert_eq!(
            verify(&k, &d, &der),
            Err(EcdsaError::BadSignature),
            "{name}"
        );
    }
}

/// k × G against OpenSSL, through the double-scalar path (k × G + 0 × G).
#[test]
fn multiples_of_the_generator() {
    for (curve, kk, x, y) in vectors::MULTIPLES {
        let ctx = context(curve_of(curve));
        let g = ctx.generator();
        let point = ctx.double_scalar_mul(&h(kk), &g, &[0], &g);
        let affine = ctx.affine(&point).map(|(a, b)| (hex(&a), hex(&b)));
        assert_eq!(affine, Some((x.to_string(), y.to_string())), "{curve} {kk}");
    }
}

#[test]
fn addition_special_cases() {
    for curve in [Curve::P256, Curve::P384] {
        let ctx = context(curve);
        let g = ctx.generator();
        let two_g = ctx.double(&g);
        assert_eq!(
            ctx.affine(&ctx.add(&g, &g)),
            ctx.affine(&two_g),
            "{curve:?} G + G"
        );
        assert!(
            ctx.is_infinity(&ctx.add(&g, &ctx.negate(&g))),
            "{curve:?} G - G"
        );
        let inf = ctx.infinity();
        assert_eq!(
            ctx.affine(&ctx.add(&inf, &g)),
            ctx.affine(&g),
            "{curve:?} O + G"
        );
        assert_eq!(
            ctx.affine(&ctx.add(&g, &inf)),
            ctx.affine(&g),
            "{curve:?} G + O"
        );
        assert!(ctx.is_infinity(&ctx.double(&inf)), "{curve:?} 2O");
        // n × G is infinity.
        let n = ctx.n.to_be_bytes(&ctx.n.small(0));
        assert_eq!(n.len(), curve.size());
        let order = match curve {
            Curve::P256 => h(P256_N),
            Curve::P384 => h(
                "ffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973",
            ),
        };
        assert!(
            ctx.is_infinity(&ctx.double_scalar_mul(&order, &g, &[0], &g)),
            "{curve:?} nG"
        );
        assert_eq!(ctx.affine_x(&ctx.infinity()), None);
    }
}

// Small big-number helpers for building out-of-range values in the tests.

fn num(s: &str) -> Vec<u8> {
    h(s)
}

fn to_bytes(v: &[u8], len: usize) -> Vec<u8> {
    let mut out = v.to_vec();
    while out.len() < len {
        out.insert(0, 0);
    }
    out
}

fn add_big(a: &[u8], b: &[u8]) -> Vec<u8> {
    let len = a.len().max(b.len()) + 1;
    let (a, b) = (to_bytes(a, len), to_bytes(b, len));
    let mut out = vec![0u8; len];
    let mut carry = 0u16;
    for i in (0..len).rev() {
        let t = a[i] as u16 + b[i] as u16 + carry;
        out[i] = t as u8;
        carry = t >> 8;
    }
    out
}

fn sub_big(a: &[u8], b: &[u8]) -> Vec<u8> {
    let len = a.len().max(b.len());
    let (a, b) = (to_bytes(a, len), to_bytes(b, len));
    let mut out = vec![0u8; len];
    let mut borrow = 0i16;
    for i in (0..len).rev() {
        let mut t = a[i] as i16 - b[i] as i16 - borrow;
        borrow = 0;
        if t < 0 {
            t += 256;
            borrow = 1;
        }
        out[i] = t as u8;
    }
    out
}
