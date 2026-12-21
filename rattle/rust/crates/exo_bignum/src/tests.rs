use super::*;

mod vectors;

fn h(s: &str) -> Vec<u8> {
    let b = s.as_bytes();
    assert!(b.len().is_multiple_of(2), "odd hex in a test");
    let mut out = Vec::with_capacity(b.len() / 2);
    for pair in b.chunks(2) {
        let hi = (pair[0] as char).to_digit(16);
        let lo = (pair[1] as char).to_digit(16);
        match (hi, lo) {
            (Some(x), Some(y)) => out.push((x * 16 + y) as u8),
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

fn modulus(s: &str) -> Modulus {
    match Modulus::new(&h(s)) {
        Ok(m) => m,
        Err(e) => panic!("modulus {s}: {e}"),
    }
}

fn elem(m: &Modulus, s: &str) -> Elem {
    match m.elem(&h(s)) {
        Ok(e) => e,
        Err(e) => panic!("elem {s}: {e}"),
    }
}

#[test]
fn arithmetic_agrees_with_python() {
    for (ms, a, b, prod, sum, diff, power, e) in vectors::CASES {
        let m = modulus(ms);
        let (x, y) = (elem(&m, a), elem(&m, b));
        assert_eq!(hex(&m.to_be_bytes(&m.mul(&x, &y))), *prod, "a*b mod {ms}");
        assert_eq!(hex(&m.to_be_bytes(&m.add(&x, &y))), *sum, "a+b mod {ms}");
        assert_eq!(hex(&m.to_be_bytes(&m.sub(&x, &y))), *diff, "a-b mod {ms}");
        assert_eq!(
            hex(&m.to_be_bytes(&m.pow(&x, &h(e)))),
            *power,
            "a^e mod {ms}"
        );
        // In and out of Montgomery form gives the number back, padded to the length.
        let back = m.to_be_bytes(&x);
        assert_eq!(back.len(), m.byte_len());
        let mut padded = h(a);
        while padded.len() < back.len() {
            padded.insert(0, 0);
        }
        assert_eq!(back, padded, "round trip of a mod {ms}");
    }
}

#[test]
fn inverse_modulo_primes() {
    let primes = [
        "03",
        "7fffffffffffffffffffffffffffffff",
        "7fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffed",
        "ffffffff00000001000000000000000000000000ffffffffffffffffffffffff",
        "ffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551",
        "ffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973",
    ];
    for p in primes {
        let m = modulus(p);
        let one = m.small(1);
        for v in [1u64, 2, 0xdead_beef, u64::MAX] {
            let x = m.small(v);
            if m.is_zero(&x) {
                continue;
            }
            assert_eq!(m.mul(&x, &m.inverse_prime(&x)), one, "{v} mod {p}");
        }
        assert!(m.is_zero(&m.inverse_prime(&m.small(0))));
    }
}

#[test]
fn bad_moduli_are_refused() {
    let too_long = vec![0xffu8; MAX_BITS / 8 + 1];
    for (name, be) in [
        ("empty", vec![]),
        ("zero", vec![0]),
        ("one", vec![1]),
        ("two", vec![2]),
        ("even", h("ffffffffffffffffffffffffffffff00")),
        ("too long", too_long),
    ] {
        assert_eq!(
            Modulus::new(&be).map(|_| ()),
            Err(BigError::BadModulus),
            "{name}"
        );
    }
    let mut longest = vec![0xffu8; MAX_BITS / 8];
    longest.insert(0, 0);
    assert_eq!(
        Modulus::new(&longest).map(|m| m.bits()),
        Ok(MAX_BITS),
        "leading zeros are dropped"
    );
}

#[test]
fn numbers_not_below_the_modulus_are_refused() {
    let m = modulus("ffffffff00000001000000000000000000000000ffffffffffffffffffffffff");
    assert_eq!(
        m.elem(&h(
            "ffffffff00000001000000000000000000000000ffffffffffffffffffffffff"
        )),
        Err(BigError::OutOfRange)
    );
    assert_eq!(
        m.elem(&h(
            "ffffffff00000001000000000000000000000001000000000000000000000000"
        )),
        Err(BigError::OutOfRange)
    );
    assert_eq!(m.elem(&[0xff; 33]), Err(BigError::OutOfRange));
    assert!(
        m.elem(&h(
            "ffffffff00000001000000000000000000000000fffffffffffffffffffffffe"
        ))
        .is_ok()
    );
    let mut long_zeros = vec![0u8; 100];
    long_zeros.push(5);
    assert_eq!(
        m.elem(&long_zeros),
        Ok(m.small(5)),
        "leading zeros are allowed"
    );
    assert_eq!(m.elem(&[]), Ok(m.small(0)));
}

#[test]
fn reduced_elements_wrap_around_the_modulus() {
    let m = modulus("0b"); // 11
    assert_eq!(
        m.to_be_bytes(&m.elem_reduced(&[0x01, 0x00])),
        vec![(256 % 11) as u8]
    );
    // 40 bytes of 0xff is 2^320 - 1; 2^10 = 1 mod 11, so 2^320 = 1 and the value is 0.
    assert_eq!(m.to_be_bytes(&m.elem_reduced(&[0xff; 40])), vec![0]);
    // 41 bytes: 2^328 - 1 = 2^8 - 1 = 255 = 2 mod 11.
    assert_eq!(m.to_be_bytes(&m.elem_reduced(&[0xff; 41])), vec![2]);
    assert_eq!(m.to_be_bytes(&m.elem_reduced(&[])), vec![0]);
    let n = modulus("ffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551");
    let n_plus_5 = h("ffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632556");
    assert_eq!(n.elem_reduced(&n_plus_5), n.small(5));
}

#[test]
fn small_values_of_a_one_limb_modulus_are_reduced() {
    let m = modulus("0b");
    assert_eq!(m.small(23), m.small(1));
    assert_eq!(
        m.to_be_bytes(&m.small(u64::MAX)),
        vec![(u64::MAX % 11) as u8]
    );
}

#[test]
fn power_edge_cases() {
    let m = modulus("7fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffed");
    let x = m.small(12345);
    assert_eq!(m.pow(&x, &[]), m.small(1));
    assert_eq!(m.pow(&x, &[0, 0, 0]), m.small(1));
    assert_eq!(m.pow(&x, &[1]), x);
    assert_eq!(m.pow(&m.small(0), &[5]), m.small(0));
}
