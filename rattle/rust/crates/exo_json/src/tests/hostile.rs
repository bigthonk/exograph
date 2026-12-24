use super::{bad, ok};
use crate::{
    DEFAULT_MAX_DEPTH, ErrorKind, Value, parse, parse_bytes, parse_bytes_with_depth, to_string,
    to_string_pretty,
};

fn nested_arrays(depth: usize) -> String {
    let mut text = "[".repeat(depth);
    text.push_str(&"]".repeat(depth));
    text
}

fn nested_objects(depth: usize) -> String {
    let mut text = "{\"k\":".repeat(depth);
    text.push('1');
    text.push_str(&"}".repeat(depth));
    text
}

#[test]
fn depth_limit_is_serde_jsons() {
    assert_eq!(DEFAULT_MAX_DEPTH, 127);
    assert!(parse(&nested_arrays(127)).is_ok());
    assert!(parse(&nested_objects(127)).is_ok());
    let error = bad(&nested_arrays(128));
    assert_eq!((error.kind, error.offset), (ErrorKind::DepthLimit, 127));
    let error = bad(&nested_objects(128));
    assert_eq!((error.kind, error.offset), (ErrorKind::DepthLimit, 127 * 5));
}

#[test]
fn depth_counts_open_containers_not_siblings() {
    let wide = format!("[{}]", vec!["[[]]"; 5000].join(","));
    assert_eq!(ok(&wide).as_array().unwrap().len(), 5000);
    let mixed = "[{\"a\":".repeat(63) + "[]" + &"}]".repeat(63);
    assert!(parse(&mixed).is_ok());
    let too_deep = "[{\"a\":".repeat(64) + "[]" + &"}]".repeat(64);
    assert_eq!(bad(&too_deep).kind, ErrorKind::DepthLimit);
}

#[test]
fn custom_depth_limits() {
    assert_eq!(parse_bytes_with_depth(b"1", 0), Ok(Value::from(1)));
    assert_eq!(
        parse_bytes_with_depth(b"[]", 0).unwrap_err().kind,
        ErrorKind::DepthLimit
    );
    assert_eq!(
        parse_bytes_with_depth(b"{}", 0).unwrap_err().kind,
        ErrorKind::DepthLimit
    );
    assert!(parse_bytes_with_depth(b"[[],{}]", 2).is_ok());
    assert_eq!(parse_bytes_with_depth(b"[[[]]]", 2).unwrap_err().offset, 2);
    assert!(parse_bytes_with_depth(nested_arrays(1000).as_bytes(), 1000).is_ok());
    assert_eq!(
        parse_bytes_with_depth(nested_arrays(1001).as_bytes(), 1000)
            .unwrap_err()
            .kind,
        ErrorKind::DepthLimit
    );
}

#[test]
fn a_million_open_brackets_do_not_overflow_the_stack() {
    let arrays = "[".repeat(1_000_000);
    assert_eq!(bad(&arrays).kind, ErrorKind::DepthLimit);
    let objects = "{\"a\":".repeat(1_000_000);
    assert_eq!(bad(&objects).kind, ErrorKind::DepthLimit);
    let closes = "]".repeat(1_000_000);
    assert_eq!(bad(&closes).kind, ErrorKind::UnexpectedByte);
}

#[test]
fn a_deep_value_parses_and_prints_without_the_call_stack() {
    // Far deeper than the default; only the explicit stacks grow. Kept under the depth
    // at which dropping the value, which does recurse, would be a risk in a test thread.
    let depth = 3_000;
    let text = nested_arrays(depth);
    let value = parse_bytes_with_depth(text.as_bytes(), depth).unwrap();
    assert_eq!(to_string(&value), text);
    assert_eq!(
        to_string_pretty(&value).len(),
        text.len() + pretty_overhead(depth)
    );
    // Take the value apart from the outside in, so that dropping it doesn't recurse.
    let mut rest = value;
    while let Value::Array(mut items) = rest {
        rest = match items.pop() {
            Some(inner) => inner,
            None => Value::Null,
        };
    }
}

/// The newlines and spaces pretty printing adds to `depth` nested arrays, the innermost
/// of which is empty and stays `[]`.
fn pretty_overhead(depth: usize) -> usize {
    let mut total = 0;
    for level in 1..depth {
        // One line break going in and one coming out, with `level` and `level - 1` indents.
        total += 2 + 2 * level + 2 * (level - 1);
    }
    total
}

#[test]
fn huge_numbers() {
    let digits = "9".repeat(100_000);
    assert_eq!(bad(&digits).kind, ErrorKind::NumberOutOfRange);
    assert_eq!(bad(&format!("-{digits}")).kind, ErrorKind::NumberOutOfRange);
    let small = format!("0.{}1", "0".repeat(100_000));
    assert_eq!(ok(&small).as_f64(), Some(0.0));
    let long_fraction = format!("1.{}", "3".repeat(100_000));
    assert_eq!(ok(&long_fraction).as_f64(), Some(1.3333333333333333));
    let long_one = format!("1{}e-300", "0".repeat(300));
    assert_eq!(ok(&long_one).as_f64(), Some(1.0));
    let exponent = format!("1e{}", "9".repeat(10_000));
    assert_eq!(bad(&exponent).kind, ErrorKind::NumberOutOfRange);
    let negative_exponent = format!("1e-{}", "9".repeat(10_000));
    assert_eq!(ok(&negative_exponent).as_f64(), Some(0.0));
}

#[test]
fn many_repeated_and_distinct_keys() {
    // Quadratic handling of either would take minutes here.
    let mut text = String::from("{");
    for index in 0..200_000 {
        if index > 0 {
            text.push(',');
        }
        text.push_str(&format!("\"k{}\":{}", index % 100_000, index));
    }
    text.push('}');
    let value = ok(&text);
    let map = value.as_object().unwrap();
    assert_eq!(map.len(), 100_000);
    assert_eq!(map.entries()[0].0, "k0");
    assert_eq!(map.entries()[0].1, Value::from(100_000));
    assert_eq!(map.entries()[99_999].0, "k99999");
    assert_eq!(map.entries()[99_999].1, Value::from(199_999));
    let same = "\"a\":1,".repeat(200_000);
    let value = ok(&format!("{{{same}\"a\":2}}"));
    assert_eq!(value.to_string(), r#"{"a":2}"#);
}

#[test]
fn long_strings_and_many_escapes() {
    let plain = "x".repeat(1_000_000);
    assert_eq!(
        ok(&format!("\"{plain}\"")).as_str().unwrap().len(),
        1_000_000
    );
    let escapes = "\\u00e9".repeat(100_000);
    assert_eq!(
        ok(&format!("\"{escapes}\""))
            .as_str()
            .unwrap()
            .chars()
            .count(),
        100_000
    );
    let unterminated = format!("\"{plain}");
    assert_eq!(bad(&unterminated).offset, 1_000_001);
}

#[test]
fn every_single_byte_and_every_byte_pair_is_handled() {
    for first in 0u16..256 {
        let _ = parse_bytes(&[first as u8]);
        for second in 0u16..256 {
            let _ = parse_bytes(&[first as u8, second as u8]);
            let _ = parse_bytes(&[b'"', first as u8, second as u8, b'"']);
            let _ = parse_bytes(&[b'"', b'\\', first as u8, second as u8]);
        }
    }
}

/// A small deterministic generator, so the test needs no dependency.
struct Random(u64);

impl Random {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }

    fn below(&mut self, bound: usize) -> usize {
        (self.next() % bound as u64) as usize
    }
}

#[test]
fn mutated_documents_never_panic_and_survivors_round_trip() {
    let seeds: [&str; 4] = [
        r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"read","arguments":{"note":"a.md","lines":[1,20]}}}"#,
        r#"[1,-2,3.5e-7,"a\u00e9\ud83d\ude00\\\"",true,false,null,{"k":[{}, []]}]"#,
        r#"{"a":{"b":{"c":[[[["deep"]]]]}},"n":-0.0,"big":18446744073709551616}"#,
        "  [ \"\u{e9}\u{1F600}\" , 1e300 , 0 ]  ",
    ];
    let alphabet = b"[]{},:\"\\ue0123456789.-+tfn \n\x00\xff\xc3\xa9\xf0\x9f";
    let mut random = Random(0x2545F4914F6CDD1D);
    let mut survivors = 0;
    for round in 0..40_000 {
        let mut bytes = seeds[round % seeds.len()].as_bytes().to_vec();
        for _ in 0..1 + random.below(3) {
            if bytes.is_empty() {
                break;
            }
            let at = random.below(bytes.len());
            let byte = alphabet[random.below(alphabet.len())];
            match random.below(4) {
                0 => bytes[at] = byte,
                1 => bytes.insert(at, byte),
                2 => {
                    bytes.remove(at);
                }
                _ => bytes.truncate(at.max(1)),
            }
        }
        if let Ok(value) = parse_bytes(&bytes) {
            survivors += 1;
            assert_eq!(parse(&to_string(&value)).as_ref(), Ok(&value));
            assert_eq!(parse(&to_string_pretty(&value)).as_ref(), Ok(&value));
        }
    }
    assert!(survivors > 100, "only {survivors} mutations still parsed");
}
