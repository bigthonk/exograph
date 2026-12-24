//! Each text here was sent to the reference binary as an HTTP body; the words are the
//! ones in its `400` answer.

use super::serde_cases::PARSE_ERRORS;
use crate::serde_text::error_text;

#[test]
fn the_words_of_serde_json() {
    let mut checked = 0;
    for (text, words) in PARSE_ERRORS {
        // A whole value that is no message, then more text: the session layer's case.
        if *words == "unrecognized JSON-RPC message" {
            assert!(matches!(
                crate::jsonrpc::decode(text),
                Err(crate::jsonrpc::DecodeError::ShapeThenMore)
            ));
            continue;
        }
        assert_eq!(
            error_text(text).as_deref(),
            Some(*words),
            "{:?}",
            String::from_utf8_lossy(text)
        );
        checked += 1;
    }
    assert!(checked > 60);
    let deep = "[".repeat(128);
    assert_eq!(
        error_text(deep.as_bytes()).as_deref(),
        Some("recursion limit exceeded at line 1 column 128")
    );
    let long = "1".repeat(400);
    assert_eq!(
        error_text(long.as_bytes()).as_deref(),
        Some("number out of range at line 1 column 400")
    );
}

#[test]
fn good_json_has_no_words() {
    let deep = format!("{}{}", "[".repeat(127), "]".repeat(127));
    for text in [
        "1",
        " null ",
        "[]",
        "{}",
        r#"{"a":[1,2,{"b":"\ud83d\ude00\n"}],"c":-0.5e+3}"#,
        "\"\"",
        &deep,
    ] {
        assert_eq!(error_text(text.as_bytes()), None, "{text}");
    }
}

/// It agrees with the parser on which bytes are JSON, for any bytes, and stops.
#[test]
fn it_refuses_what_the_parser_refuses() {
    let seeds: &[&[u8]] = &[
        b"{\"a\":[1,2.5e3,\"x\\u00e9\",null,true],\"b\":{}}",
        b"[\"\\ud83d\\ude00\",-0,1e5]",
        b" [ ] ",
    ];
    let noise = b"{}[]\",:\\u0123456789eE+-.ntf \n\x00\xff";
    let mut state = 0x2545_f491_4f6c_dd1du64;
    let mut checked = 0;
    for seed in seeds {
        for _ in 0..1500 {
            let mut text = seed.to_vec();
            for _ in 0..3 {
                state ^= state << 13;
                state ^= state >> 7;
                state ^= state << 17;
                let at = (state % (text.len() as u64 + 1)) as usize;
                let byte = noise[((state >> 20) % noise.len() as u64) as usize];
                match (state >> 40) % 3 {
                    0 => text.insert(at, byte),
                    1 => {
                        if at < text.len() {
                            text.remove(at);
                        }
                    }
                    _ => {
                        if at < text.len() {
                            text[at] = byte;
                        }
                    }
                }
            }
            let parsed = exo_json::parse_bytes(&text).is_ok();
            assert_eq!(
                error_text(&text).is_none(),
                parsed,
                "{:?}",
                String::from_utf8_lossy(&text)
            );
            checked += 1;
        }
    }
    assert_eq!(checked, 4500);
}
