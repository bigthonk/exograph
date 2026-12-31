use super::ok;
use crate::{
    Map, Number, ObjectBuilder, Value, parse, to_string, to_string_pretty, to_vec, write_compact,
    write_escaped, write_pretty,
};

fn float(value: f64) -> String {
    to_string(&Value::from(value))
}

#[test]
fn scalars() {
    assert_eq!(to_string(&Value::Null), "null");
    assert_eq!(to_string(&Value::Bool(true)), "true");
    assert_eq!(to_string(&Value::Bool(false)), "false");
    assert_eq!(to_string(&Value::from("a")), "\"a\"");
    assert_eq!(to_string(&Value::from(())), "null");
}

#[test]
fn integers() {
    assert_eq!(to_string(&Value::from(0)), "0");
    assert_eq!(to_string(&Value::from(-1)), "-1");
    assert_eq!(to_string(&Value::from(1234567890u64)), "1234567890");
    assert_eq!(to_string(&Value::from(u64::MAX)), "18446744073709551615");
    assert_eq!(to_string(&Value::from(i64::MAX)), "9223372036854775807");
    assert_eq!(to_string(&Value::from(i64::MIN)), "-9223372036854775808");
    assert_eq!(to_string(&Value::from(usize::MAX)), usize::MAX.to_string());
    assert_eq!(to_string(&Value::from(u32::MAX)), "4294967295");
    assert_eq!(to_string(&Value::from(i32::MIN)), "-2147483648");
    assert_eq!(Number::from(10u64).to_string(), "10");
}

#[test]
fn floats_in_plain_notation() {
    assert_eq!(float(0.0), "0.0");
    assert_eq!(float(-0.0), "-0.0");
    assert_eq!(float(1.0), "1.0");
    assert_eq!(float(-1.5), "-1.5");
    assert_eq!(float(20.0), "20.0");
    assert_eq!(float(0.1), "0.1");
    assert_eq!(float(0.1 + 0.2), "0.30000000000000004");
    assert_eq!(float(100000.0), "100000.0");
    assert_eq!(float(1e15), "1000000000000000.0");
    assert_eq!(float(1234567890123456.0), "1234567890123456.0");
    assert_eq!(float(9007199254740992.0), "9007199254740992.0");
    assert_eq!(float(123456.789), "123456.789");
    assert_eq!(float(0.001), "0.001");
    assert_eq!(float(0.0001), "0.0001");
    assert_eq!(float(1e-5), "0.00001");
    assert_eq!(float(1.234e-5), "0.00001234");
    assert_eq!(float(0.000011), "0.000011");
    assert_eq!(float(2.5), "2.5");
    assert_eq!(float(std::f64::consts::PI), "3.141592653589793");
}

#[test]
fn floats_with_an_exponent() {
    assert_eq!(float(1e16), "1e+16");
    assert_eq!(float(1.5e16), "1.5e+16");
    assert_eq!(float(12345678901234567.0), "1.2345678901234568e+16");
    assert_eq!(float(123456789012345680.0), "1.2345678901234568e+17");
    assert_eq!(float(1e21), "1e+21");
    assert_eq!(float(1e23), "1e+23");
    assert_eq!(float(8.41e21), "8.41e+21");
    assert_eq!(float(1e300), "1e+300");
    assert_eq!(float(-1e300), "-1e+300");
    assert_eq!(float(f64::MAX), "1.7976931348623157e+308");
    assert_eq!(float(f64::MIN), "-1.7976931348623157e+308");
    assert_eq!(float(1e-6), "1e-6");
    assert_eq!(float(9.999e-6), "9.999e-6");
    assert_eq!(float(1.5e-7), "1.5e-7");
    assert_eq!(float(f64::MIN_POSITIVE), "2.2250738585072014e-308");
    assert_eq!(float(f64::from_bits(1)), "5e-324");
    assert_eq!(float(f64::EPSILON), "2.220446049250313e-16");
    assert_eq!(float(18446744073709551616.0), "1.8446744073709552e+19");
}

#[test]
#[allow(
    clippy::excessive_precision,
    reason = "keep the exact halfway inputs shared with the native rounding tests"
)]
fn floats_half_way_between_two_shortest_forms_take_the_even_one() {
    // Each is exactly ....25 or ....75 with 16 digits to print; Ryu rounds to even.
    assert_eq!(float(644379870255761.25), "644379870255761.2");
    assert_eq!(float(1459774851475661.25), "1459774851475661.2");
    assert_eq!(float(15716493735692.5625), "15716493735692.562");
    assert_eq!(float(-943238624648691.25), "-943238624648691.2");
    assert_eq!(float(128704686444760.625), "128704686444760.62");
    assert_eq!(float(644379870255761.75), "644379870255761.8");
    // Not ties: these have one shortest form.
    assert_eq!(float(0.25), "0.25");
    assert_eq!(float(2.5e-9), "2.5e-9");
    assert_eq!(float(5e15), "5000000000000000.0");
}

#[test]
fn floats_read_back_as_the_same_bits() {
    let mut state: u64 = 0x9E3779B97F4A7C15;
    let mut checked = 0;
    while checked < 200_000 {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        let value = f64::from_bits(state);
        if !value.is_finite() {
            continue;
        }
        checked += 1;
        let text = float(value);
        let back = ok(&text);
        assert_eq!(
            back.as_f64().map(f64::to_bits),
            Some(value.to_bits()),
            "{text}"
        );
        assert!(
            back.as_number().unwrap().is_f64(),
            "{text} must stay a float"
        );
        assert_eq!(
            text.parse::<f64>().map(f64::to_bits),
            Ok(value.to_bits()),
            "{text}"
        );
    }
}

#[test]
fn non_finite_floats_are_null() {
    assert_eq!(Value::from(f64::NAN), Value::Null);
    assert_eq!(Value::from(f64::INFINITY), Value::Null);
    assert_eq!(Value::from(f64::NEG_INFINITY), Value::Null);
    assert_eq!(Number::from_f64(f64::NAN), None);
    assert_eq!(Number::from_f64(f64::INFINITY), None);
    assert!(Number::from_f64(1.5).is_some());
    assert_eq!(to_string(&Value::from(vec![f64::NAN, 1.0])), "[null,1.0]");
}

#[test]
fn string_escaping() {
    assert_eq!(to_string(&Value::from("a\"b\\c/d")), r#""a\"b\\c/d""#);
    assert_eq!(
        to_string(&Value::from("\u{8}\u{c}\n\r\t")),
        r#""\b\f\n\r\t""#
    );
    assert_eq!(
        to_string(&Value::from("\u{0}\u{1}\u{b}\u{1f}")),
        r#""\u0000\u0001\u000b\u001f""#
    );
    // Nothing else is escaped: DEL, the line separators, and anything outside ASCII.
    assert_eq!(
        to_string(&Value::from("\u{7f}\u{2028}\u{2029}\u{e9}\u{1F600}<>&'")),
        "\"\u{7f}\u{2028}\u{2029}\u{e9}\u{1F600}<>&'\""
    );
    assert_eq!(to_string(&Value::from(" ")), "\" \"");
    let mut out = String::from("key=");
    write_escaped(&mut out, "a\"b");
    assert_eq!(out, r#"key="a\"b""#);
}

#[test]
fn every_control_character_round_trips() {
    for code in 0u32..0x80 {
        let text = char::from_u32(code).unwrap().to_string();
        let printed = to_string(&Value::from(text.as_str()));
        assert!(printed.bytes().all(|byte| byte >= 0x20), "{code}");
        assert_eq!(ok(&printed).as_str(), Some(text.as_str()), "{code}");
    }
}

#[test]
fn compact_containers() {
    assert_eq!(to_string(&Value::Array(Vec::new())), "[]");
    assert_eq!(to_string(&Value::Object(Map::new())), "{}");
    let value =
        ok(r#" { "a" : [ 1 , 2.0 , "x" , null , true ] , "b" : { "c" : { } , "d" : [ ] } } "#);
    assert_eq!(
        to_string(&value),
        r#"{"a":[1,2.0,"x",null,true],"b":{"c":{},"d":[]}}"#
    );
    assert_eq!(to_vec(&value), to_string(&value).into_bytes());
    assert_eq!(value.to_string(), to_string(&value));
    assert_eq!(format!("{value}"), to_string(&value));
}

#[test]
fn pretty_containers() {
    let value = ok(r#"{"a":[1,2.0,"x",null,true],"b":{"c":{},"d":[]},"e":[[1],[]],"f":"\n"}"#);
    let expected = "{\n  \"a\": [\n    1,\n    2.0,\n    \"x\",\n    null,\n    true\n  ],\n  \"b\": {\n    \"c\": {},\n    \"d\": []\n  },\n  \"e\": [\n    [\n      1\n    ],\n    []\n  ],\n  \"f\": \"\\n\"\n}";
    assert_eq!(to_string_pretty(&value), expected);
    assert_eq!(format!("{value:#}"), expected);
    assert_eq!(to_string_pretty(&Value::Array(Vec::new())), "[]");
    assert_eq!(to_string_pretty(&Value::Object(Map::new())), "{}");
    assert_eq!(to_string_pretty(&Value::from(1)), "1");
    assert_eq!(to_string_pretty(&Value::from(vec![1])), "[\n  1\n]");
    assert_eq!(to_string_pretty(&ok(r#"{"a":1}"#)), "{\n  \"a\": 1\n}");
}

#[test]
fn writers_append() {
    let value = ok("[1,{}]");
    let mut out = String::from("data: ");
    write_compact(&mut out, &value);
    out.push('\n');
    write_pretty(&mut out, &value);
    assert_eq!(out, "data: [1,{}]\n[\n  1,\n  {}\n]");
}

#[test]
fn output_is_stable() {
    let value = ObjectBuilder::new()
        .field("jsonrpc", "2.0")
        .field("id", 3)
        .field(
            "result",
            ObjectBuilder::new()
                .field("zeta", 1)
                .field("alpha", 2)
                .build(),
        )
        .build();
    let first = to_string(&value);
    assert_eq!(
        first,
        r#"{"jsonrpc":"2.0","id":3,"result":{"zeta":1,"alpha":2}}"#
    );
    assert_eq!(to_string(&value.clone()), first);
    assert_eq!(to_string(&ok(&first)), first);
    assert_eq!(to_string(&ok(&to_string_pretty(&value))), first);
}

#[test]
fn round_trips() {
    let texts = [
        "null",
        "true",
        "0",
        "-0.0",
        "18446744073709551615",
        "-9223372036854775808",
        "1.8446744073709552e+19",
        "1e-7",
        "5e-324",
        "1.7976931348623157e+308",
        "\"\"",
        r#""\u0000\"\\\n\u001f""#,
        "[]",
        "{}",
        r#"[[],{},[[]],{"":{}}]"#,
        r#"{"b":1,"a":[true,false,null,"s",1.5,-2,{"z":0,"y":[]}]}"#,
    ];
    for text in texts {
        let value = ok(text);
        assert_eq!(to_string(&value), text);
        assert_eq!(
            parse(&to_string_pretty(&value)),
            Ok(value.clone()),
            "{text}"
        );
        assert_eq!(to_string(&ok(&to_string_pretty(&value))), text);
    }
}
