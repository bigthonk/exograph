use super::{bad, bad_bytes, ok, refuses};
use crate::{Error, ErrorKind, Map, Number, Value, parse, parse_bytes};

#[test]
fn scalars() {
    assert_eq!(ok("null"), Value::Null);
    assert_eq!(ok("true"), Value::Bool(true));
    assert_eq!(ok("false"), Value::Bool(false));
    assert_eq!(ok("0"), Value::from(0u64));
    assert_eq!(ok("-7"), Value::from(-7i64));
    assert_eq!(ok("\"hi\""), Value::from("hi"));
    assert_eq!(ok("\"\""), Value::from(""));
}

#[test]
fn whitespace_around_and_inside() {
    assert_eq!(ok(" \t\r\n[ 1 ,\n2 ] \n"), Value::from(vec![1, 2]));
    assert_eq!(
        ok("{ \"a\" : [ ] , \"b\" : { } }").to_string(),
        r#"{"a":[],"b":{}}"#
    );
    // Only the four JSON whitespace bytes count.
    refuses("\u{a0}1", ErrorKind::UnexpectedByte, 0);
    refuses("\u{c}1", ErrorKind::UnexpectedByte, 0);
    refuses("\u{feff}1", ErrorKind::UnexpectedByte, 0);
}

#[test]
fn containers() {
    assert_eq!(ok("[]"), Value::Array(Vec::new()));
    assert_eq!(ok("{}"), Value::Object(Map::new()));
    let value = ok(r#"{"a":[1,{"b":null},[[]]],"c":{"d":{"e":"f"}}}"#);
    assert_eq!(value["a"][0], Value::from(1));
    assert_eq!(value["a"][1]["b"], Value::Null);
    assert_eq!(value["a"][2][0], Value::Array(Vec::new()));
    assert_eq!(value["c"]["d"]["e"].as_str(), Some("f"));
}

#[test]
fn objects_keep_insertion_order() {
    let value = ok(r#"{"zebra":1,"apple":2,"mango":3}"#);
    let keys: Vec<&str> = value.as_object().unwrap().keys().collect();
    assert_eq!(keys, ["zebra", "apple", "mango"]);
    assert_eq!(value.to_string(), r#"{"zebra":1,"apple":2,"mango":3}"#);
}

#[test]
fn repeated_key_keeps_first_place_and_last_value() {
    let value = ok(r#"{"a":1,"b":2,"a":3,"c":4,"b":5,"a":6}"#);
    assert_eq!(value.to_string(), r#"{"a":6,"b":5,"c":4}"#);
    assert_eq!(ok(r#"{"":1,"":2}"#).to_string(), r#"{"":2}"#);
}

#[test]
fn integers_are_exact() {
    assert_eq!(ok("9223372036854775807").as_i64(), Some(i64::MAX));
    assert_eq!(ok("-9223372036854775808").as_i64(), Some(i64::MIN));
    assert_eq!(ok("18446744073709551615").as_u64(), Some(u64::MAX));
    assert_eq!(ok("9223372036854775808").as_i64(), None);
    assert_eq!(ok("9223372036854775808").as_u64(), Some(1 << 63));
    assert_eq!(ok("9007199254740993").as_u64(), Some(9_007_199_254_740_993));
    assert_eq!(ok("-1").as_u64(), None);
}

#[test]
fn integers_out_of_range_become_floats() {
    let above = ok("18446744073709551616").as_number().unwrap();
    assert!(above.is_f64() && !above.is_u64());
    assert_eq!(above.as_f64(), 18446744073709551616.0);
    let below = ok("-9223372036854775809").as_number().unwrap();
    assert!(below.is_f64() && !below.is_i64());
    assert_eq!(below.as_f64(), -9223372036854775808.0);
    assert_eq!(
        ok("123456789012345678901234567890").as_f64(),
        Some(1.2345678901234568e29)
    );
}

#[test]
fn minus_zero_is_a_float() {
    let zero = ok("-0").as_number().unwrap();
    assert!(zero.is_f64());
    assert!(zero.as_f64().is_sign_negative());
    assert_eq!(ok("-0").to_string(), "-0.0");
    assert_eq!(ok("0").as_u64(), Some(0));
}

#[test]
fn floats() {
    assert_eq!(ok("1.5").as_f64(), Some(1.5));
    assert_eq!(ok("-0.25").as_f64(), Some(-0.25));
    assert_eq!(ok("1e2").as_f64(), Some(100.0));
    assert_eq!(ok("1E+2").as_f64(), Some(100.0));
    assert_eq!(ok("25e-1").as_f64(), Some(2.5));
    assert_eq!(ok("0.1e1").as_f64(), Some(1.0));
    assert_eq!(ok("0e0").as_f64(), Some(0.0));
    // Written with a fraction or an exponent, so a float and not an integer.
    assert_eq!(ok("20.0").as_i64(), None);
    assert_eq!(ok("2e1").as_u64(), None);
    assert!(ok("20.0").as_number().unwrap().is_f64());
}

#[test]
fn floats_round_to_nearest() {
    assert_eq!(ok("0.1").as_f64(), Some(0.1));
    assert_eq!(ok("0.30000000000000004").as_f64(), Some(0.1 + 0.2));
    assert_eq!(ok("1.7976931348623157e308").as_f64(), Some(f64::MAX));
    assert_eq!(ok("5e-324").as_f64(), Some(f64::from_bits(1)));
    assert_eq!(
        ok("2.2250738585072014e-308").as_f64(),
        Some(f64::MIN_POSITIVE)
    );
    // A tie between two floats goes to the even one. serde_json gives ...994.0 here.
    assert_eq!(ok("9007199254740993.0").as_f64(), Some(9007199254740992.0));
    // Too small to hold: zero, with its sign.
    assert_eq!(ok("1e-400").as_f64(), Some(0.0));
    assert!(ok("-1e-400").as_f64().unwrap().is_sign_negative());
}

#[test]
fn floats_too_large_are_refused() {
    refuses("1e309", ErrorKind::NumberOutOfRange, 0);
    refuses("-1e400", ErrorKind::NumberOutOfRange, 0);
    refuses(
        "[1, 1.7976931348623159e308]",
        ErrorKind::NumberOutOfRange,
        4,
    );
    refuses("1e99999999999999999999", ErrorKind::NumberOutOfRange, 0);
    assert_eq!(ok("0e99999999999999999999").as_f64(), Some(0.0));
    assert_eq!(ok("1e-99999999999999999999").as_f64(), Some(0.0));
}

#[test]
fn number_grammar() {
    refuses("01", ErrorKind::InvalidNumber, 1);
    refuses("-01", ErrorKind::InvalidNumber, 2);
    refuses("00", ErrorKind::InvalidNumber, 1);
    refuses("-", ErrorKind::UnexpectedEnd, 1);
    refuses("-a", ErrorKind::InvalidNumber, 1);
    refuses("--1", ErrorKind::InvalidNumber, 1);
    refuses("1.", ErrorKind::UnexpectedEnd, 2);
    refuses("1.e3", ErrorKind::InvalidNumber, 2);
    refuses("1e", ErrorKind::UnexpectedEnd, 2);
    refuses("1e+", ErrorKind::UnexpectedEnd, 3);
    refuses("1e+-2", ErrorKind::InvalidNumber, 3);
    refuses("[1.]", ErrorKind::InvalidNumber, 3);
    refuses(".5", ErrorKind::UnexpectedByte, 0);
    refuses("+1", ErrorKind::UnexpectedByte, 0);
    refuses("0x10", ErrorKind::TrailingData, 1);
    refuses("1.2.3", ErrorKind::TrailingData, 3);
    refuses("1_000", ErrorKind::TrailingData, 1);
    refuses("NaN", ErrorKind::UnexpectedByte, 0);
    refuses("Infinity", ErrorKind::UnexpectedByte, 0);
    refuses("-Infinity", ErrorKind::InvalidNumber, 1);
    refuses("nan", ErrorKind::InvalidLiteral, 1);
    refuses("inf", ErrorKind::UnexpectedByte, 0);
}

#[test]
fn string_escapes() {
    assert_eq!(
        ok(r#""\"\\\/\b\f\n\r\t""#).as_str(),
        Some("\"\\/\u{8}\u{c}\n\r\t")
    );
    assert_eq!(
        ok(r#""\u0041\u00e9\u20AC\u0000""#).as_str(),
        Some("A\u{e9}\u{20ac}\u{0}")
    );
    assert_eq!(ok(r#""\ud83d\ude00""#).as_str(), Some("\u{1F600}"));
    assert_eq!(
        ok(r#""\uD800\uDC00\uDBFF\uDFFF""#).as_str(),
        Some("\u{10000}\u{10FFFF}")
    );
    assert_eq!(
        ok(r#""a\u00e9b\ud83d\ude00c""#).as_str(),
        Some("a\u{e9}b\u{1F600}c")
    );
    // Raw text passes through, including DEL and the line separators.
    assert_eq!(
        ok("\"\u{7f}\u{2028}\u{e9}\u{1F600}\"").as_str(),
        Some("\u{7f}\u{2028}\u{e9}\u{1F600}")
    );
}

#[test]
fn bad_escapes() {
    refuses(r#""\x41""#, ErrorKind::InvalidEscape, 2);
    refuses(r#""\a""#, ErrorKind::InvalidEscape, 2);
    refuses(r#""\U0041""#, ErrorKind::InvalidEscape, 2);
    refuses("\"\\\n\"", ErrorKind::InvalidEscape, 2);
    refuses(r#""\u12g4""#, ErrorKind::InvalidUnicodeEscape, 5);
    refuses(r#""\u+123""#, ErrorKind::InvalidUnicodeEscape, 3);
    refuses(r#""\u12""#, ErrorKind::InvalidUnicodeEscape, 5);
    refuses(r#""\u{41}""#, ErrorKind::InvalidUnicodeEscape, 3);
}

#[test]
fn lone_surrogates() {
    refuses(r#""\ud800""#, ErrorKind::LoneSurrogate, 1);
    refuses(r#""\udc00""#, ErrorKind::LoneSurrogate, 1);
    refuses(r#""ab\ud800x""#, ErrorKind::LoneSurrogate, 3);
    refuses(r#""\ud800\n""#, ErrorKind::LoneSurrogate, 1);
    refuses(r#""\ud800\u0041""#, ErrorKind::LoneSurrogate, 1);
    refuses(r#""\ud800\ud800""#, ErrorKind::LoneSurrogate, 1);
    refuses(r#""\ude00\ud83d""#, ErrorKind::LoneSurrogate, 1);
    refuses(r#""\ud83d\ude0""#, ErrorKind::InvalidUnicodeEscape, 12);
}

#[test]
fn control_characters_must_be_escaped() {
    refuses("\"a\nb\"", ErrorKind::ControlCharacter, 2);
    refuses("\"\t\"", ErrorKind::ControlCharacter, 1);
    refuses("\"\u{0}\"", ErrorKind::ControlCharacter, 1);
    refuses("\"\u{1f}\"", ErrorKind::ControlCharacter, 1);
    for byte in 0u8..0x20 {
        let text = [b'"', byte, b'"'];
        assert_eq!(
            bad_bytes(&text).kind,
            ErrorKind::ControlCharacter,
            "byte {byte}"
        );
    }
}

#[test]
fn invalid_utf8_is_refused() {
    let cases: [(&[u8], usize); 9] = [
        (b"\"\xff\"", 1),
        (b"\"ab\x80\"", 3),
        (b"\"\xc3\"", 1),
        (b"\"\xc3\\n\"", 1),
        (b"\"\xc0\xaf\"", 1),
        (b"\"\xed\xa0\x80\"", 1),
        (b"\"\xf4\x90\x80\x80\"", 1),
        (b"\"ok\\n\xe2\x82\"", 5),
        (b"{\"\xfe\":1}", 2),
    ];
    for (bytes, offset) in cases {
        assert_eq!(
            bad_bytes(bytes),
            Error {
                kind: ErrorKind::InvalidUtf8,
                offset
            },
            "{bytes:?}"
        );
    }
    assert_eq!(bad_bytes(b"\xff").kind, ErrorKind::UnexpectedByte);
    assert_eq!(bad_bytes(b"1\xff").kind, ErrorKind::TrailingData);
    assert_eq!(
        parse_bytes("\"\u{e9}\"".as_bytes()),
        Ok(Value::from("\u{e9}"))
    );
}

#[test]
fn structure_errors() {
    refuses("", ErrorKind::UnexpectedEnd, 0);
    refuses("  ", ErrorKind::UnexpectedEnd, 2);
    refuses("[1,]", ErrorKind::TrailingComma, 3);
    refuses("[1 , ]", ErrorKind::TrailingComma, 5);
    refuses(r#"{"a":1,}"#, ErrorKind::TrailingComma, 7);
    refuses("[,]", ErrorKind::UnexpectedByte, 1);
    refuses("[,1]", ErrorKind::UnexpectedByte, 1);
    refuses("[1,,2]", ErrorKind::UnexpectedByte, 3);
    refuses("{,}", ErrorKind::KeyMustBeString, 1);
    refuses("[1 2]", ErrorKind::ExpectedCommaOrClose, 3);
    refuses("[1}", ErrorKind::ExpectedCommaOrClose, 2);
    refuses(r#"{"a":1]"#, ErrorKind::ExpectedCommaOrClose, 6);
    refuses(r#"{"a":1 "b":2}"#, ErrorKind::ExpectedCommaOrClose, 7);
    refuses(r#"{"a" 1}"#, ErrorKind::ExpectedColon, 5);
    refuses(r#"{"a"}"#, ErrorKind::ExpectedColon, 4);
    refuses(r#"{"a":}"#, ErrorKind::UnexpectedByte, 5);
    refuses("{1:2}", ErrorKind::KeyMustBeString, 1);
    refuses("{a:2}", ErrorKind::KeyMustBeString, 1);
    refuses(r#"{"a":1,2}"#, ErrorKind::KeyMustBeString, 7);
    refuses("{null:1}", ErrorKind::KeyMustBeString, 1);
    refuses("]", ErrorKind::UnexpectedByte, 0);
    refuses("}", ErrorKind::UnexpectedByte, 0);
    refuses("'a'", ErrorKind::UnexpectedByte, 0);
    refuses("// c\n1", ErrorKind::UnexpectedByte, 0);
}

#[test]
fn trailing_data() {
    refuses("1 2", ErrorKind::TrailingData, 2);
    refuses("[] []", ErrorKind::TrailingData, 3);
    refuses("{}x", ErrorKind::TrailingData, 2);
    refuses("null,", ErrorKind::TrailingData, 4);
    refuses("truex", ErrorKind::TrailingData, 4);
    refuses("\"a\"\"b\"", ErrorKind::TrailingData, 3);
    refuses("1\u{0}", ErrorKind::TrailingData, 1);
    refuses("[1]]", ErrorKind::TrailingData, 3);
}

#[test]
fn literals() {
    refuses("nul", ErrorKind::UnexpectedEnd, 3);
    refuses("t", ErrorKind::UnexpectedEnd, 1);
    refuses("fals", ErrorKind::UnexpectedEnd, 4);
    refuses("nulL", ErrorKind::InvalidLiteral, 3);
    refuses("True", ErrorKind::UnexpectedByte, 0);
    refuses("tru e", ErrorKind::InvalidLiteral, 3);
    refuses("[falsy]", ErrorKind::InvalidLiteral, 5);
}

#[test]
fn truncated_input_is_refused_at_every_cut() {
    let text = r#"{"jsonrpc":"2.0","id":17,"method":"tools/call","params":{"name":"search","arguments":{"query":"a\u00e9\ud83d\ude00\n","limit":2.5e1,"deep":[true,false,null,-0.5,[{}]]}}}"#;
    assert!(parse(text).is_ok());
    for cut in 0..text.len() {
        let error = bad(&text[..cut]);
        assert_eq!(error.kind, ErrorKind::UnexpectedEnd, "cut at {cut}");
        assert_eq!(error.offset, cut, "cut at {cut}");
    }
}

#[test]
fn error_display_and_position() {
    let text = "{\n  \"a\": [1,\n    oops]\n}";
    let error = bad(text);
    assert_eq!(error.kind, ErrorKind::UnexpectedByte);
    assert_eq!(error.offset, 17);
    assert_eq!(error.to_string(), "expected a value at byte 17");
    assert_eq!(error.line_column(text.as_bytes()), (3, 5));
    assert_eq!(bad("").line_column(b""), (1, 1));
    assert_eq!(bad("[1,]").line_column(b"[1,]"), (1, 4));
}

#[test]
fn a_json_rpc_request() {
    let value = ok(
        r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"read","arguments":{"note":"a.md","max_lines":40}}}"#,
    );
    assert_eq!(value["jsonrpc"], Value::from("2.0"));
    assert_eq!(value["id"].as_i64(), Some(1));
    assert_eq!(
        value
            .pointer("/params/arguments/max_lines")
            .and_then(Value::as_u64),
        Some(40)
    );
    assert_eq!(value["params"]["arguments"]["missing"], Value::Null);
    assert_eq!(
        Number::from(40u64),
        value["params"]["arguments"]["max_lines"]
            .as_number()
            .unwrap()
    );
}
