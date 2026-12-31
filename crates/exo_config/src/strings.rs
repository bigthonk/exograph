//! The text of keys and of the four kinds of string, as `toml_parser` 1.1 decodes them
//! (TOML 1.1: `\e` and `\xHH` are escapes). Each function gets the raw text of one
//! token, quotes included, and the offset of that text in the document, and returns
//! the decoded text or the first error `toml_parser` reports for it.

use crate::error::{Expected, Span, TomlError};
use crate::events::Encoding;

type Decoded = Result<String, TomlError>;

/// An error at `start..end` of the raw text.
fn fail(
    base: usize,
    description: &str,
    expected: &[Expected],
    start: usize,
    end: usize,
) -> TomlError {
    TomlError::parse(
        description,
        Some(expected),
        Span::new(start, end).rebase(base),
    )
}

fn is_literal_char(b: u8) -> bool {
    b == 0x09 || (0x20..=0x26).contains(&b) || (0x28..=0x7E).contains(&b) || b >= 0x80
}

fn is_basic_unescaped(b: u8) -> bool {
    b == b' '
        || b == b'\t'
        || b == 0x21
        || (0x23..=0x5B).contains(&b)
        || (0x5D..=0x7E).contains(&b)
        || b >= 0x80
}

fn starts_with_at(bytes: &[u8], at: usize, text: &[u8]) -> bool {
    match bytes.get(at..at.saturating_add(text.len())) {
        Some(part) => part == text,
        None => false,
    }
}

/// The text of `raw[start..end]`. The offsets come from scans that stop at ASCII
/// bytes, so they are between characters; if one is not, nothing is taken.
fn slice(raw: &str, start: usize, end: usize) -> &str {
    raw.get(start..end).unwrap_or_default()
}

/// `start..end` of the content between `open` and `close` delimiters, with the error
/// for a missing one.
fn between(
    raw: &str,
    base: usize,
    open: &str,
    close: &str,
    description: &str,
    quote: &'static str,
) -> Result<(usize, usize), TomlError> {
    let expected = [Expected::Literal(quote)];
    if !raw.starts_with(open) {
        return Err(fail(base, description, &expected, 0, 0));
    }
    let start = open.len();
    let rest = slice(raw, start, raw.len());
    if !rest.ends_with(close) {
        return Err(fail(base, description, &expected, raw.len(), raw.len()));
    }
    Ok((start, raw.len() - close.len()))
}

/// Past one line break at `at`, as a multi-line string drops it after its opening.
fn after_first_newline(bytes: &[u8], at: usize, end: usize) -> usize {
    if at < end && bytes[at] == b'\n' {
        return at + 1;
    }
    if at + 1 < end && bytes[at] == b'\r' && bytes[at + 1] == b'\n' {
        return at + 2;
    }
    at
}

pub fn decode_literal_string(raw: &str, base: usize) -> Decoded {
    const INVALID: &str = "invalid literal string";
    let (start, end) = between(raw, base, "'", "'", INVALID, "'")?;
    let bytes = raw.as_bytes();
    let mut i = start;
    while i < end {
        if !is_literal_char(bytes[i]) {
            return Err(fail(
                base,
                INVALID,
                &[Expected::Description("non-single-quote visible characters")],
                i,
                i,
            ));
        }
        i += 1;
    }
    Ok(slice(raw, start, end).to_string())
}

pub fn decode_ml_literal_string(raw: &str, base: usize) -> Decoded {
    const INVALID: &str = "invalid multi-line literal string";
    let (start, end) = between(raw, base, "'''", "'''", INVALID, "'")?;
    let bytes = raw.as_bytes();
    let start = after_first_newline(bytes, start, end);
    // The closing delimiter is looked for after the first line break is dropped.
    if start > end {
        return Err(fail(
            base,
            INVALID,
            &[Expected::Literal("'")],
            raw.len(),
            raw.len(),
        ));
    }
    let mut i = start;
    while i < end {
        let b = bytes[i];
        if b == b'\'' || b == b'\n' {
            // part of the text
        } else if b == b'\r' {
            if i + 1 >= end || bytes[i + 1] != b'\n' {
                return Err(fail(
                    base,
                    "carriage return must be followed by newline",
                    &[Expected::Literal("\n")],
                    i + 1,
                    i + 1,
                ));
            }
        } else if !is_literal_char(b) {
            return Err(fail(
                base,
                INVALID,
                &[Expected::Description("non-single-quote characters")],
                i,
                i,
            ));
        }
        i += 1;
    }
    Ok(slice(raw, start, end).to_string())
}

const EXPECTED_ESCAPES: [Expected; 10] = [
    Expected::Literal("b"),
    Expected::Literal("e"),
    Expected::Literal("f"),
    Expected::Literal("n"),
    Expected::Literal("r"),
    Expected::Literal("\\"),
    Expected::Literal("\""),
    Expected::Literal("x"),
    Expected::Literal("u"),
    Expected::Literal("U"),
];

fn hex_value(b: u8) -> Option<u32> {
    match b {
        b'0'..=b'9' => Some(u32::from(b - b'0')),
        b'a'..=b'f' => Some(u32::from(b - b'a') + 10),
        b'A'..=b'F' => Some(u32::from(b - b'A') + 10),
        _ => None,
    }
}

/// The character of `digits` hexadecimal digits at `at`, and the offset after them.
fn hex_escape(
    raw: &str,
    base: usize,
    at: usize,
    end: usize,
    digits: usize,
) -> Result<(char, usize), TomlError> {
    let bytes = raw.as_bytes();
    let mut value: u32 = 0;
    let mut i = at;
    while i < end && i - at < digits {
        match hex_value(bytes[i]) {
            Some(v) => value = (value << 4) | v,
            None => break,
        }
        i += 1;
    }
    if i - at != digits {
        return Err(fail(
            base,
            "too few unicode value digits",
            &[Expected::Description("unicode hexadecimal value")],
            i,
            i,
        ));
    }
    match char::from_u32(value) {
        Some(c) => Ok((c, i)),
        None => Err(fail(
            base,
            "invalid value",
            &[Expected::Description("unicode hexadecimal value")],
            at,
            at,
        )),
    }
}

/// The character an escape stands for, `at` being just after the backslash, and the
/// offset after the escape.
fn escape(raw: &str, base: usize, at: usize, end: usize) -> Result<(char, usize), TomlError> {
    let bytes = raw.as_bytes();
    let missing = fail(base, "missing escaped value", &EXPECTED_ESCAPES, at, at);
    if at >= end {
        return Err(missing);
    }
    let next = at + 1;
    match bytes[at] {
        b'b' => Ok(('\u{8}', next)),
        b'e' => Ok(('\u{1b}', next)),
        b'f' => Ok(('\u{c}', next)),
        b'n' => Ok(('\n', next)),
        b'r' => Ok(('\r', next)),
        b't' => Ok(('\t', next)),
        b'x' => hex_escape(raw, base, next, end, 2),
        b'u' => hex_escape(raw, base, next, end, 4),
        b'U' => hex_escape(raw, base, next, end, 8),
        b'\\' => Ok(('\\', next)),
        b'"' => Ok(('"', next)),
        _ => Err(missing),
    }
}

pub fn decode_basic_string(raw: &str, base: usize) -> Decoded {
    const INVALID: &str = "invalid basic string";
    let (start, end) = between(raw, base, "\"", "\"", INVALID, "\"")?;
    let bytes = raw.as_bytes();
    let mut out = String::new();
    let mut i = start;
    while i < end {
        let run = i;
        while i < end && is_basic_unescaped(bytes[i]) {
            i += 1;
        }
        out.push_str(slice(raw, run, i));
        if i >= end {
            break;
        }
        if bytes[i] == b'\\' {
            let (c, next) = escape(raw, base, i + 1, end)?;
            out.push(c);
            i = next;
        } else {
            let bad = i;
            while i < end && !is_basic_unescaped(bytes[i]) && bytes[i] != b'\\' {
                i += 1;
            }
            return Err(fail(
                base,
                INVALID,
                &[
                    Expected::Description("non-double-quote visible characters"),
                    Expected::Literal("\\"),
                ],
                bad,
                i,
            ));
        }
    }
    Ok(out)
}

fn is_ws(b: u8) -> bool {
    b == b' ' || b == b'\t'
}

/// A backslash at the end of a line: the white space and line breaks up to the next
/// other character are dropped. `at` is just after the backslash. Returns the offset
/// of that next character.
fn escaped_newline(raw: &str, base: usize, at: usize, end: usize) -> Result<usize, TomlError> {
    let bytes = raw.as_bytes();
    let cr = "carriage return must be followed by newline";
    let mut i = at;
    while i < end && is_ws(bytes[i]) {
        i += 1;
    }
    if i < end && bytes[i] == b'\n' {
        i += 1;
    } else if i < end && bytes[i] == b'\r' {
        i += 1;
        if i < end && bytes[i] == b'\n' {
            i += 1;
        } else {
            return Err(fail(base, cr, &[Expected::Literal("\n")], i, i));
        }
    } else {
        return Err(fail(
            base,
            "invalid multi-line basic string",
            &[Expected::Literal("\n")],
            i,
            i,
        ));
    }
    loop {
        let before = i;
        while i < end && (is_ws(bytes[i]) || bytes[i] == b'\n') {
            i += 1;
        }
        if i < end && bytes[i] == b'\r' {
            if i + 1 < end && bytes[i + 1] == b'\n' {
                i += 2;
            } else {
                return Err(fail(base, cr, &[Expected::Literal("\n")], i + 1, i + 1));
            }
        }
        if i == before {
            return Ok(i);
        }
    }
}

pub fn decode_ml_basic_string(raw: &str, base: usize) -> Decoded {
    const INVALID: &str = "invalid multi-line basic string";
    let (start, end) = between(raw, base, "\"\"\"", "\"\"\"", INVALID, "\"")?;
    let bytes = raw.as_bytes();
    let start = after_first_newline(bytes, start, end);
    if start > end {
        return Err(fail(
            base,
            INVALID,
            &[Expected::Literal("\"")],
            raw.len(),
            raw.len(),
        ));
    }
    let mut out = String::new();
    let mut i = start;
    while i < end {
        let run = i;
        while i < end && (is_basic_unescaped(bytes[i]) || bytes[i] == b'"' || bytes[i] == b'\n') {
            i += 1;
        }
        out.push_str(slice(raw, run, i));
        if i >= end {
            break;
        }
        let b = bytes[i];
        if b == b'\\' {
            let after = i + 1;
            let line_end = after < end
                && (is_ws(bytes[after]) || bytes[after] == b'\r' || bytes[after] == b'\n');
            if line_end {
                i = escaped_newline(raw, base, after, end)?;
            } else {
                let (c, next) = escape(raw, base, after, end)?;
                out.push(c);
                i = next;
            }
        } else if b == b'\r' {
            if starts_with_at(bytes, i, b"\r\n") && i + 1 < end {
                out.push_str("\r\n");
                i += 2;
            } else {
                return Err(fail(
                    base,
                    "carriage return must be followed by newline",
                    &[Expected::Literal("\n")],
                    i + 1,
                    i + 1,
                ));
            }
        } else {
            let bad = i;
            while i < end {
                let c = bytes[i];
                if is_basic_unescaped(c) || c == b'"' || c == b'\n' || c == b'\\' || c == b'\r' {
                    break;
                }
                i += 1;
            }
            return Err(fail(
                base,
                INVALID,
                &[Expected::Literal("\\"), Expected::Description("characters")],
                bad,
                i,
            ));
        }
    }
    Ok(out)
}

const KEY_CHARS: [Expected; 4] = [
    Expected::Description("letters"),
    Expected::Description("numbers"),
    Expected::Literal("-"),
    Expected::Literal("_"),
];

fn is_unquoted_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'-' || b == b'_'
}

pub fn decode_unquoted_key(raw: &str, base: usize) -> Decoded {
    let bytes = raw.as_bytes();
    if bytes.is_empty() {
        return Err(fail(
            base,
            "unquoted keys cannot be empty",
            &KEY_CHARS,
            0,
            0,
        ));
    }
    let mut i = 0;
    while i < bytes.len() {
        if !is_unquoted_char(bytes[i]) {
            let bad = i;
            while i < bytes.len() && !is_unquoted_char(bytes[i]) {
                i += 1;
            }
            return Err(fail(base, "invalid unquoted key", &KEY_CHARS, bad, i));
        }
        i += 1;
    }
    Ok(raw.to_string())
}

/// A key, by how it is written. A multi-line string is never a key.
pub fn decode_key(raw: &str, encoding: Encoding, base: usize) -> Decoded {
    let quoted = [
        Expected::Description("basic string"),
        Expected::Description("literal string"),
    ];
    match encoding {
        Encoding::LiteralString => decode_literal_string(raw, base),
        Encoding::BasicString => decode_basic_string(raw, base),
        Encoding::MlLiteralString => Err(fail(
            base,
            "keys cannot be multi-line literal strings",
            &quoted,
            0,
            raw.len(),
        )),
        Encoding::MlBasicString => Err(fail(
            base,
            "keys cannot be multi-line basic strings",
            &quoted,
            0,
            raw.len(),
        )),
        Encoding::Bare => decode_unquoted_key(raw, base),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn message(result: Decoded) -> String {
        match result {
            Ok(text) => format!("ok {text:?}"),
            Err(e) => {
                let span = e.span().unwrap_or_default();
                format!("{} @{}..{}", e.message(), span.start, span.end)
            }
        }
    }

    #[test]
    fn literal_strings() {
        assert_eq!(
            message(decode_literal_string("'a\\b\"c'", 0)),
            "ok \"a\\\\b\\\"c\""
        );
        assert_eq!(message(decode_literal_string("''", 0)), "ok \"\"");
        assert_eq!(
            message(decode_literal_string("'a", 10)),
            "invalid literal string, expected `'` @12..12"
        );
        assert_eq!(
            message(decode_literal_string("'", 0)),
            "invalid literal string, expected `'` @1..1"
        );
        assert_eq!(
            message(decode_literal_string("'a\u{7f}b'", 0)),
            "invalid literal string, expected non-single-quote visible characters @2..2"
        );
        assert_eq!(
            message(decode_literal_string("", 3)),
            "invalid literal string, expected `'` @3..3"
        );
    }

    #[test]
    fn multi_line_literal_strings() {
        assert_eq!(
            message(decode_ml_literal_string("'''\na'b\r\nc'''", 0)),
            "ok \"a'b\\r\\nc\""
        );
        assert_eq!(
            message(decode_ml_literal_string("''''a'''''", 0)),
            "ok \"'a''\""
        );
        assert_eq!(
            message(decode_ml_literal_string("'''a\rb'''", 0)),
            "carriage return must be followed by newline, expected newline @5..5"
        );
        assert_eq!(
            message(decode_ml_literal_string("'''a", 0)),
            "invalid multi-line literal string, expected `'` @4..4"
        );
        assert_eq!(
            message(decode_ml_literal_string("'''''", 0)),
            "invalid multi-line literal string, expected `'` @5..5"
        );
        assert_eq!(
            message(decode_ml_literal_string("'''a\u{1}'''", 0)),
            "invalid multi-line literal string, expected non-single-quote characters @4..4"
        );
    }

    #[test]
    fn basic_strings() {
        assert_eq!(
            message(decode_basic_string(
                "\"a\\tb\\\\\\\"\\u00e9\\U0001F600\\x41\\e\"",
                0
            )),
            "ok \"a\\tb\\\\\\\"é😀A\\u{1b}\""
        );
        assert_eq!(
            message(decode_basic_string("\"a\\qb\"", 0)),
            "missing escaped value, expected `b`, `e`, `f`, `n`, `r`, `\\`, `\"`, `x`, `u`, `U` @3..3"
        );
        assert_eq!(
            message(decode_basic_string("\"\\u12\"", 0)),
            "too few unicode value digits, expected unicode hexadecimal value @5..5"
        );
        assert_eq!(
            message(decode_basic_string("\"\\uD800\"", 0)),
            "invalid value, expected unicode hexadecimal value @3..3"
        );
        assert_eq!(
            message(decode_basic_string("\"a\u{1}\u{2}b\"", 0)),
            "invalid basic string, expected non-double-quote visible characters, `\\` @2..4"
        );
        assert_eq!(
            message(decode_basic_string("\"a", 0)),
            "invalid basic string, expected `\"` @2..2"
        );
        // The closing quote is taken even when a backslash stands before it.
        assert_eq!(
            message(decode_basic_string("\"a\\\"", 0)),
            "missing escaped value, expected `b`, `e`, `f`, `n`, `r`, `\\`, `\"`, `x`, `u`, `U` @3..3"
        );
    }

    #[test]
    fn multi_line_basic_strings() {
        assert_eq!(
            message(decode_ml_basic_string(
                "\"\"\"\na \"b\"\n\\\n   c\\  \n\n d\"\"\"",
                0
            )),
            "ok \"a \\\"b\\\"\\ncd\""
        );
        assert_eq!(
            message(decode_ml_basic_string("\"\"\"a\r\nb\"\"\"", 0)),
            "ok \"a\\r\\nb\""
        );
        assert_eq!(
            message(decode_ml_basic_string("\"\"\"a\\ b\"\"\"", 0)),
            "invalid multi-line basic string, expected newline @6..6"
        );
        assert_eq!(
            message(decode_ml_basic_string("\"\"\"a\rb\"\"\"", 0)),
            "carriage return must be followed by newline, expected newline @5..5"
        );
        assert_eq!(
            message(decode_ml_basic_string("\"\"\"a\u{0}b\"\"\"", 0)),
            "invalid multi-line basic string, expected `\\`, characters @4..5"
        );
        assert_eq!(
            message(decode_ml_basic_string("\"\"\"a", 0)),
            "invalid multi-line basic string, expected `\"` @4..4"
        );
    }

    #[test]
    fn keys() {
        assert_eq!(
            message(decode_key("a-b_9", Encoding::Bare, 0)),
            "ok \"a-b_9\""
        );
        assert_eq!(
            message(decode_key("", Encoding::Bare, 7)),
            "unquoted keys cannot be empty, expected letters, numbers, `-`, `_` @7..7"
        );
        assert_eq!(
            message(decode_key("a+*b!", Encoding::Bare, 0)),
            "invalid unquoted key, expected letters, numbers, `-`, `_` @1..3"
        );
        assert_eq!(
            message(decode_key("'a b'", Encoding::LiteralString, 0)),
            "ok \"a b\""
        );
        assert_eq!(
            message(decode_key("\"\"", Encoding::BasicString, 0)),
            "ok \"\""
        );
        assert_eq!(
            message(decode_key("'''a'''", Encoding::MlLiteralString, 2)),
            "keys cannot be multi-line literal strings, expected basic string, literal string @2..9"
        );
        assert_eq!(
            message(decode_key("\"\"\"a\"\"\"", Encoding::MlBasicString, 0)),
            "keys cannot be multi-line basic strings, expected basic string, literal string @0..7"
        );
    }
}
