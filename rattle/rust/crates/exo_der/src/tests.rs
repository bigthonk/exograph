//! Expected times are from Python's `calendar.timegm`.

use super::*;

#[test]
fn short_and_long_lengths() {
    let mut r = Reader::new(&[0x04, 0x02, 0xaa, 0xbb, 0x05, 0x00]);
    let t = r.read();
    assert_eq!(
        t.map(|t| (t.tag, t.value.to_vec(), t.raw.len())),
        Ok((0x04, vec![0xaa, 0xbb], 4))
    );
    assert_eq!(r.expect(tag::NULL), Ok(&[][..]));
    assert!(r.is_empty());
    assert_eq!(r.finish(), Ok(()));

    let mut long = vec![0x04, 0x81, 0x80];
    long.extend_from_slice(&[7u8; 0x80]);
    assert_eq!(Reader::new(&long).read().map(|t| t.value.len()), Ok(0x80));
    let mut two = vec![0x04, 0x82, 0x01, 0x00];
    two.extend_from_slice(&[7u8; 0x100]);
    assert_eq!(Reader::new(&two).read().map(|t| t.value.len()), Ok(0x100));
}

#[test]
fn lengths_that_are_not_der_are_refused() {
    let cases: [(&str, Vec<u8>); 8] = [
        ("indefinite", vec![0x30, 0x80, 0x00, 0x00]),
        (
            "long form for a short length",
            vec![0x04, 0x81, 0x05, 1, 2, 3, 4, 5],
        ),
        (
            "leading zero in a long length",
            vec![0x04, 0x82, 0x00, 0x80],
        ),
        ("five length bytes", vec![0x04, 0x85, 1, 0, 0, 0, 0]),
        ("past the end", vec![0x04, 0x03, 1, 2]),
        ("no length", vec![0x04]),
        ("long length cut short", vec![0x04, 0x82, 0x01]),
        ("high tag number", vec![0x1f, 0x81, 0x01, 0x00]),
    ];
    for (name, bytes) in cases {
        assert_eq!(
            Reader::new(&bytes).read().map(|_| ()),
            Err(DerError),
            "{name}"
        );
    }
    assert_eq!(Reader::new(&[]).read().map(|_| ()), Err(DerError), "empty");
}

#[test]
fn huge_lengths_do_not_overflow() {
    let bytes = [0x04, 0x84, 0xff, 0xff, 0xff, 0xff, 0x00];
    assert_eq!(Reader::new(&bytes).read().map(|_| ()), Err(DerError));
}

#[test]
fn expect_optional_and_finish() {
    let bytes = [0x02, 0x01, 0x05, 0xa0, 0x03, 0x02, 0x01, 0x02];
    let mut r = Reader::new(&bytes);
    assert_eq!(r.optional(tag::BOOLEAN), Ok(None));
    assert_eq!(r.peek_tag(), Some(tag::INTEGER));
    assert_eq!(r.expect(tag::INTEGER), Ok(&[5u8][..]));
    assert_eq!(r.finish(), Err(DerError));
    let explicit = r.optional(tag::context_constructed(0));
    assert_eq!(
        explicit.map(|t| t.map(|t| t.value.to_vec())),
        Ok(Some(vec![0x02, 0x01, 0x02]))
    );
    assert_eq!(r.finish(), Ok(()));
    assert_eq!(
        Reader::new(&[0x02, 0x01, 0x05]).expect(tag::OID),
        Err(DerError)
    );
    assert_eq!(tag::context_primitive(2), 0x82);
}

#[test]
fn integers() {
    assert_eq!(unsigned_integer(&[0x00]), Ok(&[0x00][..]));
    assert_eq!(unsigned_integer(&[0x7f]), Ok(&[0x7f][..]));
    assert_eq!(unsigned_integer(&[0x00, 0x80]), Ok(&[0x80][..]));
    assert_eq!(unsigned_integer(&[]), Err(DerError));
    assert_eq!(unsigned_integer(&[0x80]), Err(DerError), "negative");
    assert_eq!(
        unsigned_integer(&[0x00, 0x7f]),
        Err(DerError),
        "needless zero"
    );
    assert_eq!(unsigned_integer(&[0xff, 0x80]), Err(DerError), "negative");
    assert_eq!(small_unsigned(&[0x02]), Ok(2));
    assert_eq!(
        small_unsigned(&[0x00, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff]),
        Ok(u64::MAX)
    );
    assert_eq!(
        small_unsigned(&[0x01, 0, 0, 0, 0, 0, 0, 0, 0]),
        Err(DerError),
        "past u64"
    );
}

#[test]
fn booleans() {
    assert_eq!(boolean(&[0x00]), Ok(false));
    assert_eq!(boolean(&[0xff]), Ok(true));
    assert_eq!(boolean(&[0x01]), Err(DerError));
    assert_eq!(boolean(&[]), Err(DerError));
    assert_eq!(boolean(&[0xff, 0xff]), Err(DerError));
}

#[test]
fn bit_strings() {
    assert_eq!(bit_string_bytes(&[0x00, 1, 2]), Ok(&[1u8, 2][..]));
    assert_eq!(bit_string_bytes(&[0x01, 1, 2]), Err(DerError));
    assert_eq!(bit_string_bytes(&[]), Err(DerError));
    // KeyUsage digitalSignature | keyCertSign: 1000 0100, unused 2.
    assert_eq!(bit_string_flags(&[0x02, 0x84]), Ok(&[0x84u8][..]));
    assert_eq!(
        bit_string_flags(&[0x02, 0x85]),
        Err(DerError),
        "unused bit set"
    );
    assert_eq!(
        bit_string_flags(&[0x08, 0x00]),
        Err(DerError),
        "8 unused bits"
    );
    assert_eq!(
        bit_string_flags(&[0x01]),
        Err(DerError),
        "unused bits of nothing"
    );
    assert_eq!(bit_string_flags(&[0x00]), Ok(&[][..]));
}

#[test]
fn times() {
    let cases: [(u8, &str, i64); 8] = [
        (tag::UTC_TIME, "500101000000Z", -631152000),
        (tag::UTC_TIME, "491231235959Z", 2524607999),
        (tag::UTC_TIME, "000229120000Z", 951825600),
        (tag::UTC_TIME, "700101000000Z", 0),
        (tag::UTC_TIME, "691231235959Z", -1),
        (tag::GENERALIZED_TIME, "99991231235959Z", 253402300799),
        (tag::GENERALIZED_TIME, "20261220090000Z", 1797757200),
        (tag::GENERALIZED_TIME, "21000301000000Z", 4107542400),
    ];
    for (t, s, want) in cases {
        assert_eq!(time(t, s.as_bytes()), Ok(want), "{s}");
    }
}

#[test]
fn times_rfc5280_does_not_allow_are_refused() {
    let cases: [(u8, &str); 13] = [
        (tag::UTC_TIME, "5001010000Z"),       // no seconds
        (tag::UTC_TIME, "500101000000+0100"), // offset
        (tag::UTC_TIME, "500101000000z"),
        (tag::GENERALIZED_TIME, "20261220090000.5Z"),
        (tag::GENERALIZED_TIME, "20261220090000"),
        (tag::UTC_TIME, "20261220090000Z"), // a GeneralizedTime under the UTCTime tag
        (tag::GENERALIZED_TIME, "261220090000Z"),
        (tag::UTC_TIME, "010229000000Z"), // 2001 is not a leap year
        (tag::GENERALIZED_TIME, "21000229000000Z"), // nor is 2100
        (tag::UTC_TIME, "501301000000Z"),
        (tag::UTC_TIME, "501200000000Z"),
        (tag::UTC_TIME, "500101240000Z"),
        (tag::UTC_TIME, "500101235960Z"), // no leap seconds
    ];
    for (t, s) in cases {
        assert_eq!(time(t, s.as_bytes()), Err(DerError), "{s}");
    }
    assert_eq!(time(tag::OCTET_STRING, b"500101000000Z"), Err(DerError));
    assert_eq!(time(tag::UTC_TIME, b"5a0101000000Z"), Err(DerError));
}

#[test]
fn object_identifiers() {
    // 1.2.840.113549.1.1.11 (sha256WithRSAEncryption).
    let rsa = [0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x01, 0x0b];
    assert_eq!(oid(&rsa), Ok(&rsa[..]));
    assert_eq!(oid(&[]), Err(DerError));
    assert_eq!(oid(&[0x2a, 0x86]), Err(DerError), "cut inside an arc");
    assert_eq!(
        oid(&[0x2a, 0x80, 0x01]),
        Err(DerError),
        "arc padded with 0x80"
    );
}
