//! A value that is not an array or a table: which kind it is, and its text, as
//! `toml_parser` 1.1 decides. Offsets are into the raw text; `base` is where that text
//! starts in the document.

use crate::datetime::parse_datetime;
use crate::error::{Expected, Span, TomlError};
use crate::events::Encoding;
use crate::strings;
use crate::value::{Integer, Value};

type Decoded = Result<Value, TomlError>;

struct Raw<'a> {
    text: &'a str,
    base: usize,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Kind {
    Float,
    /// With the radix.
    Integer(u32),
}

impl<'a> Raw<'a> {
    fn bytes(&self) -> &'a [u8] {
        self.text.as_bytes()
    }

    fn len(&self) -> usize {
        self.text.len()
    }

    fn at(&self, i: usize) -> Option<u8> {
        self.text.as_bytes().get(i).copied()
    }

    fn fail(
        &self,
        description: &str,
        expected: Option<&[Expected]>,
        start: usize,
        end: usize,
    ) -> TomlError {
        TomlError::parse(
            description,
            expected,
            Span::new(start, end).rebase(self.base),
        )
    }

    /// Text that is no value of any kind.
    fn invalid(&self) -> TomlError {
        const MISSING: &str = "missing opening quote";
        if self.text.ends_with("'''") {
            self.fail(MISSING, Some(&[Expected::Literal("'''")]), 0, 0)
        } else if self.text.ends_with("\"\"\"") {
            self.fail(MISSING, Some(&[Expected::Literal("\"\"\"")]), 0, 0)
        } else if self.text.ends_with('\'') {
            self.fail(MISSING, Some(&[Expected::Literal("'")]), 0, 0)
        } else if self.text.ends_with('"') {
            self.fail(MISSING, Some(&[Expected::Literal("\"")]), 0, 0)
        } else {
            self.fail(
                "string values must be quoted",
                Some(&[Expected::Description("literal string")]),
                0,
                self.len(),
            )
        }
    }

    fn has_space_from(&self, from: usize) -> bool {
        let bytes = self.bytes();
        let mut i = from;
        while i < bytes.len() {
            if bytes[i] == b' ' {
                return true;
            }
            i += 1;
        }
        false
    }

    fn symbol(&self, symbol: &'static str, description: &str, value: Value) -> Decoded {
        if self.text != symbol {
            return Err(self.fail(
                description,
                Some(&[Expected::Literal(symbol)]),
                0,
                self.len(),
            ));
        }
        Ok(value)
    }

    /// `inf` or `nan` after a sign, which is at 0; the word starts at 1.
    fn signed_symbol(&self, symbol: &'static str) -> Decoded {
        if self.text.get(1..) != Some(symbol) {
            return Err(self.fail(
                "invalid float",
                Some(&[Expected::Literal(symbol)]),
                1,
                self.len(),
            ));
        }
        Ok(Value::Float(self.text.to_string()))
    }

    fn sign_prefix(&self) -> Decoded {
        let first = match self.at(1) {
            Some(b) => b,
            None => return Err(self.invalid()),
        };
        match first {
            b'+' | b'-' => Err(self.fail("redundant numeric sign", Some(&[]), 1, 2)),
            b'_' | b'1'..=b'9' => self.datetime_or_number(1),
            b'0' => self.zero_prefix(1, true),
            b'.' => {
                self.ensure_float(0)?;
                self.number(0, Kind::Float)
            }
            b'i' | b'I' => self.signed_symbol("inf"),
            b'n' | b'N' => self.signed_symbol("nan"),
            _ => Err(self.invalid()),
        }
    }

    /// A value whose digits start at `off` with `0`.
    fn zero_prefix(&self, off: usize, signed: bool) -> Decoded {
        if self.len() - off == 1 {
            return self.number(0, Kind::Integer(10));
        }
        let letter = match self.at(off + 1) {
            Some(b) => b,
            None => return Err(self.invalid()),
        };
        let (radix, prefix, lower): (u32, &'static str, bool) = match letter {
            b'x' => (16, "0x", true),
            b'X' => (16, "0x", false),
            b'o' => (8, "0o", true),
            b'O' => (8, "0o", false),
            b'b' => (2, "0b", true),
            b'B' => (2, "0b", false),
            b'd' | b'D' => (10, "", true),
            _ => return self.datetime_or_number(off),
        };
        if self.has_space_from(off) {
            return Err(self.invalid());
        }
        if signed {
            return Err(self.fail("integers with a radix cannot be signed", Some(&[]), 0, 1));
        }
        if prefix.is_empty() {
            return Err(self.fail("redundant integer number prefix", Some(&[]), 0, 2));
        }
        if !lower {
            return Err(self.fail(
                "radix must be lowercase",
                Some(&[Expected::Literal(prefix)]),
                off,
                off + 2,
            ));
        }
        self.ensure_radixed(off + 2, radix)?;
        self.number(off + 2, Kind::Integer(radix))
    }

    /// A value whose digits start at `off`.
    fn datetime_or_number(&self, off: usize) -> Decoded {
        let bytes = self.bytes();
        let mut digit_end = off;
        while digit_end < bytes.len() && bytes[digit_end].is_ascii_digit() {
            digit_end += 1;
        }
        if digit_end == bytes.len() {
            self.ensure_no_leading_zero(off)?;
            return self.number(0, Kind::Integer(10));
        }
        let next = bytes[digit_end];
        if next == b'-' || next == b':' {
            return match parse_datetime(self.text) {
                Ok(value) => Ok(Value::Datetime(value)),
                Err(e) => Err(TomlError::custom(
                    e.to_string(),
                    Some(Span::new(0, self.len()).rebase(self.base)),
                )),
            };
        }
        if self.has_space_from(digit_end) {
            return Err(self.invalid());
        }
        let mut is_float = false;
        let mut i = digit_end;
        while i < bytes.len() {
            if bytes[i] == b'.' || bytes[i] == b'e' || bytes[i] == b'E' {
                is_float = true;
            }
            i += 1;
        }
        if is_float {
            self.ensure_float(off)?;
            return self.number(0, Kind::Float);
        }
        if next == b'_' {
            self.ensure_no_leading_zero(off)?;
            return self.number(0, Kind::Integer(10));
        }
        Err(self.invalid())
    }

    fn ensure_no_leading_zero(&self, off: usize) -> Result<(), TomlError> {
        if self.at(off) == Some(b'0') {
            return Err(self.fail("unexpected leading zero", Some(&[]), off, off + 1));
        }
        Ok(())
    }

    /// Digits and `_` from `at`. Returns where they end.
    fn ensure_dec_uint(
        &self,
        at: usize,
        zero_prefix: bool,
        description: &str,
    ) -> Result<usize, TomlError> {
        let bytes = self.bytes();
        let mut i = at;
        let mut digits: usize = 0;
        while i < bytes.len() {
            if bytes[i].is_ascii_digit() {
                digits = digits.saturating_add(1);
            } else if bytes[i] != b'_' {
                break;
            }
            i += 1;
        }
        if digits == 0 {
            return Err(self.fail(
                description,
                Some(&[Expected::Description("digits")]),
                at,
                at,
            ));
        }
        if digits > 1 && bytes[at] == b'0' && !zero_prefix {
            return Err(self.fail("unexpected leading zero", Some(&[]), at, at + 1));
        }
        Ok(i)
    }

    fn ensure_float(&self, off: usize) -> Result<(), TomlError> {
        let mut i = self.ensure_dec_uint(off, false, "invalid mantissa")?;
        if self.at(i) == Some(b'.') {
            i = self.ensure_dec_uint(i + 1, true, "invalid fraction")?;
        }
        if self.at(i) == Some(b'e') || self.at(i) == Some(b'E') {
            i += 1;
            if self.at(i) == Some(b'+') || self.at(i) == Some(b'-') {
                i += 1;
            }
            i = self.ensure_dec_uint(i, true, "invalid exponent")?;
        }
        if i < self.len() {
            return Err(self.fail("invalid float", Some(&[]), i, self.len()));
        }
        Ok(())
    }

    fn ensure_radixed(&self, off: usize, radix: u32) -> Result<(), TomlError> {
        let bytes = self.bytes();
        if self.at(off) == Some(b'+') || self.at(off) == Some(b'-') {
            return Err(self.fail("unexpected sign", Some(&[]), off, off + 1));
        }
        let description = match radix {
            16 => "invalid hexadecimal number",
            8 => "invalid octal number",
            2 => "invalid binary number",
            _ => "invalid integer number",
        };
        let mut i = off;
        while i < bytes.len() {
            let b = bytes[i];
            let valid = match radix {
                16 => b.is_ascii_hexdigit(),
                8 => (b'0'..=b'7').contains(&b),
                2 => b == b'0' || b == b'1',
                _ => b.is_ascii_digit(),
            };
            if !valid && b != b'_' {
                return Err(self.fail(description, None, i, i));
            }
            i += 1;
        }
        Ok(())
    }

    /// The number text from `start` with its `_` removed, each of which must stand
    /// between two digits.
    fn number(&self, start: usize, kind: Kind) -> Decoded {
        let bytes = self.bytes();
        let is_digit = |b: u8| -> bool {
            if kind == Kind::Float {
                b.is_ascii_digit()
            } else {
                b.is_ascii_hexdigit()
            }
        };
        let mut out = String::new();
        let mut i = start;
        while i < bytes.len() {
            if bytes[i] != b'_' {
                let run = i;
                while i < bytes.len() && bytes[i] != b'_' {
                    i += 1;
                }
                // `_` is ASCII, so the run starts and ends between characters.
                if let Some(part) = self.text.get(run..i) {
                    out.push_str(part);
                }
                continue;
            }
            let before_ok = i > start && is_digit(bytes[i - 1]);
            let after_ok = match self.at(i + 1) {
                Some(b) => is_digit(b),
                None => false,
            };
            if !before_ok || !after_ok {
                return Err(self.fail("`_` may only go between digits", Some(&[]), i, i + 1));
            }
            i += 1;
        }
        match kind {
            Kind::Float => Ok(Value::Float(out)),
            Kind::Integer(radix) => Ok(Value::Integer(Integer { digits: out, radix })),
        }
    }

    fn unquoted(&self) -> Decoded {
        let first = match self.at(0) {
            Some(b) => b,
            None => return Err(self.invalid()),
        };
        if !first.is_ascii_digit() && self.has_space_from(0) {
            return Err(self.invalid());
        }
        match first {
            b'+' | b'-' => self.sign_prefix(),
            b'_' | b'1'..=b'9' => self.datetime_or_number(0),
            b'0' => self.zero_prefix(0, false),
            b'.' => {
                self.ensure_float(0)?;
                self.number(0, Kind::Float)
            }
            b't' | b'T' => self.symbol("true", "invalid boolean", Value::Boolean(true)),
            b'f' | b'F' => self.symbol("false", "invalid boolean", Value::Boolean(false)),
            b'i' | b'I' => self.symbol("inf", "invalid float", Value::Float("inf".to_string())),
            b'n' | b'N' => self.symbol("nan", "invalid float", Value::Float("nan".to_string())),
            _ => Err(self.invalid()),
        }
    }
}

/// The value written as `raw`, which starts at `base`.
pub fn decode_scalar(raw: &str, encoding: Encoding, base: usize) -> Decoded {
    match encoding {
        Encoding::LiteralString => Ok(Value::String(strings::decode_literal_string(raw, base)?)),
        Encoding::BasicString => Ok(Value::String(strings::decode_basic_string(raw, base)?)),
        Encoding::MlLiteralString => {
            Ok(Value::String(strings::decode_ml_literal_string(raw, base)?))
        }
        Encoding::MlBasicString => Ok(Value::String(strings::decode_ml_basic_string(raw, base)?)),
        Encoding::Bare => Raw { text: raw, base }.unquoted(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn show(raw: &str) -> String {
        match decode_scalar(raw, Encoding::Bare, 0) {
            Ok(Value::Integer(i)) => format!("int {} r{}", i.digits, i.radix),
            Ok(Value::Float(f)) => format!("float {f}"),
            Ok(Value::Boolean(b)) => format!("bool {b}"),
            Ok(Value::Datetime(d)) => format!("datetime {d}"),
            Ok(other) => format!("{other:?}"),
            Err(e) => {
                let span = e.span().unwrap_or_default();
                format!("{} @{}..{}", e.message(), span.start, span.end)
            }
        }
    }

    #[test]
    fn integers() {
        assert_eq!(show("0"), "int 0 r10");
        assert_eq!(show("-17"), "int -17 r10");
        assert_eq!(show("+1_000"), "int +1000 r10");
        assert_eq!(
            show("0x_"),
            "`_` may only go between digits, expected nothing @2..3"
        );
        assert_eq!(show("0xDEAD_beef"), "int DEADbeef r16");
        assert_eq!(show("0o17"), "int 17 r8");
        assert_eq!(show("0b101"), "int 101 r2");
        assert_eq!(show("0x"), "int  r16");
        assert_eq!(
            show("01"),
            "unexpected leading zero, expected nothing @0..1"
        );
        assert_eq!(
            show("-01"),
            "unexpected leading zero, expected nothing @1..2"
        );
        assert_eq!(
            show("1__0"),
            "`_` may only go between digits, expected nothing @1..2"
        );
        assert_eq!(
            show("1_"),
            "`_` may only go between digits, expected nothing @1..2"
        );
        assert_eq!(
            show("_1"),
            "`_` may only go between digits, expected nothing @0..1"
        );
        assert_eq!(
            show("--1"),
            "redundant numeric sign, expected nothing @1..2"
        );
        assert_eq!(
            show("+0x1"),
            "integers with a radix cannot be signed, expected nothing @0..1"
        );
        assert_eq!(show("0X1"), "radix must be lowercase, expected `0x` @0..2");
        assert_eq!(
            show("0d1"),
            "redundant integer number prefix, expected nothing @0..2"
        );
        assert_eq!(show("0o8"), "invalid octal number @2..2");
        assert_eq!(show("0x-1"), "unexpected sign, expected nothing @2..3");
        assert_eq!(show("1_a"), "int 1a r10");
    }

    #[test]
    fn floats_and_words() {
        assert_eq!(show("1.5"), "float 1.5");
        assert_eq!(show("-0.5e-1_0"), "float -0.5e-10");
        assert_eq!(show("6E2"), "float 6E2");
        assert_eq!(show("-inf"), "float -inf");
        assert_eq!(show("nan"), "float nan");
        assert_eq!(show("1."), "invalid fraction, expected digits @2..2");
        assert_eq!(show(".5"), "invalid mantissa, expected digits @0..0");
        assert_eq!(show("1e"), "invalid exponent, expected digits @2..2");
        assert_eq!(show("1.5x"), "invalid float, expected nothing @3..4");
        assert_eq!(
            show("00.5"),
            "unexpected leading zero, expected nothing @0..1"
        );
        assert_eq!(show("+infinity"), "invalid float, expected `inf` @1..9");
        assert_eq!(show("true"), "bool true");
        assert_eq!(show("True"), "invalid boolean, expected `true` @0..4");
        assert_eq!(show("falsy"), "invalid boolean, expected `false` @0..5");
        assert_eq!(show("1979-05-27"), "datetime 1979-05-27");
        assert_eq!(
            show("1979-05-27 07:32:00Z"),
            "datetime 1979-05-27T07:32:00Z"
        );
        assert_eq!(
            show("1979-05-7"),
            "invalid date, expected a two-digit day (DD) @0..9"
        );
    }

    #[test]
    fn not_a_value() {
        assert_eq!(
            show(""),
            "string values must be quoted, expected literal string @0..0"
        );
        assert_eq!(
            show("hello"),
            "string values must be quoted, expected literal string @0..5"
        );
        assert_eq!(
            show("1 2"),
            "string values must be quoted, expected literal string @0..3"
        );
        assert_eq!(show("x'"), "missing opening quote, expected `'` @0..0");
        assert_eq!(
            show("x\"\"\""),
            "missing opening quote, expected `\"\"\"` @0..0"
        );
        assert_eq!(
            show("+"),
            "string values must be quoted, expected literal string @0..1"
        );
    }
}
