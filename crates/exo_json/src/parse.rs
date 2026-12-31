//! A strict RFC 8259 parser. It keeps its own stack, so nesting never uses the call
//! stack, and it refuses input nested deeper than a limit.

use crate::error::{Error, ErrorKind};
use crate::map::Map;
use crate::number::Number;
use crate::value::Value;

/// How many arrays and objects may be open at once by default. This is what `serde_json`
/// allows: 127 nested arrays parse, and 128 are refused.
pub const DEFAULT_MAX_DEPTH: usize = 127;

/// Parses one JSON value from text, with [`DEFAULT_MAX_DEPTH`].
pub fn parse(text: &str) -> Result<Value, Error> {
    parse_bytes_with_depth(text.as_bytes(), DEFAULT_MAX_DEPTH)
}

/// Parses one JSON value from bytes, which must be UTF-8, with [`DEFAULT_MAX_DEPTH`].
pub fn parse_bytes(bytes: &[u8]) -> Result<Value, Error> {
    parse_bytes_with_depth(bytes, DEFAULT_MAX_DEPTH)
}

/// Parses one JSON value, with at most `max_depth` arrays and objects open at once. With
/// a limit of 0 only a scalar parses.
///
/// Only whitespace may surround the value. A byte order mark is refused. A key that an
/// object repeats keeps its first position and its last value.
pub fn parse_bytes_with_depth(bytes: &[u8], max_depth: usize) -> Result<Value, Error> {
    let mut parser = Parser { bytes, pos: 0 };
    let mut stack: Vec<Frame> = Vec::new();
    loop {
        let mut value = match parser.begin_value(&mut stack, max_depth)? {
            Some(value) => value,
            None => continue,
        };
        // `value` is complete: hand it to the containers that are open.
        loop {
            match stack.pop() {
                None => {
                    parser.skip_whitespace();
                    if parser.pos < parser.bytes.len() {
                        return Err(parser.error(ErrorKind::TrailingData));
                    }
                    return Ok(value);
                }
                Some(Frame::Array(mut items)) => {
                    items.push(value);
                    match parser.after_element(b']')? {
                        After::More => {
                            stack.push(Frame::Array(items));
                            break;
                        }
                        After::Close => value = Value::Array(items),
                    }
                }
                Some(Frame::Object(mut entries, key)) => {
                    entries.push((key, value));
                    match parser.after_element(b'}')? {
                        After::More => {
                            let next_key = parser.key()?;
                            stack.push(Frame::Object(entries, next_key));
                            break;
                        }
                        After::Close => value = Value::Object(Map::from_entries(entries)),
                    }
                }
            }
        }
    }
}

/// A container that is still open.
enum Frame {
    /// The elements so far.
    Array(Vec<Value>),
    /// The entries so far, and the key whose value is being parsed.
    Object(Vec<(String, Value)>, String),
}

/// What follows an element of a container.
enum After {
    /// A comma: another element follows.
    More,
    /// The closing bracket.
    Close,
}

struct Parser<'a> {
    bytes: &'a [u8],
    /// Invariant: `pos <= bytes.len()`.
    pos: usize,
}

impl Parser<'_> {
    fn error(&self, kind: ErrorKind) -> Error {
        Error {
            kind,
            offset: self.pos,
        }
    }

    fn peek(&self) -> Option<u8> {
        self.bytes.get(self.pos).copied()
    }

    /// Steps over one byte. Only called after `peek` returned `Some`.
    fn bump(&mut self) {
        if self.pos < self.bytes.len() {
            self.pos += 1;
        }
    }

    fn skip_whitespace(&mut self) {
        while let Some(byte) = self.peek() {
            match byte {
                b' ' | b'\t' | b'\n' | b'\r' => self.bump(),
                _ => return,
            }
        }
    }

    /// Starts a value. A scalar or an empty container is returned whole. For any other
    /// container a frame is pushed and `None` returned: its first element comes next.
    fn begin_value(
        &mut self,
        stack: &mut Vec<Frame>,
        max_depth: usize,
    ) -> Result<Option<Value>, Error> {
        self.skip_whitespace();
        let byte = match self.peek() {
            Some(byte) => byte,
            None => return Err(self.error(ErrorKind::UnexpectedEnd)),
        };
        match byte {
            b'[' => {
                self.open(stack.len(), max_depth)?;
                if self.peek() == Some(b']') {
                    self.bump();
                    return Ok(Some(Value::Array(Vec::new())));
                }
                stack.push(Frame::Array(Vec::new()));
                Ok(None)
            }
            b'{' => {
                self.open(stack.len(), max_depth)?;
                if self.peek() == Some(b'}') {
                    self.bump();
                    return Ok(Some(Value::Object(Map::new())));
                }
                let key = self.key()?;
                stack.push(Frame::Object(Vec::new(), key));
                Ok(None)
            }
            b'"' => Ok(Some(Value::String(self.string()?))),
            b't' => self.literal(b"true", Value::Bool(true)),
            b'f' => self.literal(b"false", Value::Bool(false)),
            b'n' => self.literal(b"null", Value::Null),
            b'-' | b'0'..=b'9' => Ok(Some(Value::Number(self.number()?))),
            _ => Err(self.error(ErrorKind::UnexpectedByte)),
        }
    }

    /// Steps over an opening bracket and the whitespace after it, if the limit allows
    /// one more open container.
    fn open(&mut self, depth: usize, max_depth: usize) -> Result<(), Error> {
        if depth >= max_depth {
            return Err(self.error(ErrorKind::DepthLimit));
        }
        self.bump();
        self.skip_whitespace();
        Ok(())
    }

    fn literal(&mut self, word: &[u8], value: Value) -> Result<Option<Value>, Error> {
        for expected in word {
            match self.peek() {
                None => return Err(self.error(ErrorKind::UnexpectedEnd)),
                Some(byte) => {
                    if byte != *expected {
                        return Err(self.error(ErrorKind::InvalidLiteral));
                    }
                    self.bump();
                }
            }
        }
        Ok(Some(value))
    }

    /// After an element: a comma, or `close`. A comma right before `close` is refused.
    fn after_element(&mut self, close: u8) -> Result<After, Error> {
        self.skip_whitespace();
        let byte = match self.peek() {
            Some(byte) => byte,
            None => return Err(self.error(ErrorKind::UnexpectedEnd)),
        };
        if byte == close {
            self.bump();
            return Ok(After::Close);
        }
        if byte != b',' {
            return Err(self.error(ErrorKind::ExpectedCommaOrClose));
        }
        self.bump();
        self.skip_whitespace();
        if self.peek() == Some(close) {
            return Err(self.error(ErrorKind::TrailingComma));
        }
        Ok(After::More)
    }

    /// An object's key and the colon after it.
    fn key(&mut self) -> Result<String, Error> {
        self.skip_whitespace();
        match self.peek() {
            Some(b'"') => {}
            Some(_) => return Err(self.error(ErrorKind::KeyMustBeString)),
            None => return Err(self.error(ErrorKind::UnexpectedEnd)),
        }
        let key = self.string()?;
        self.skip_whitespace();
        match self.peek() {
            Some(b':') => {
                self.bump();
                Ok(key)
            }
            Some(_) => Err(self.error(ErrorKind::ExpectedColon)),
            None => Err(self.error(ErrorKind::UnexpectedEnd)),
        }
    }

    /// A string. `pos` is at its opening quote.
    fn string(&mut self) -> Result<String, Error> {
        self.bump();
        let mut out = String::new();
        loop {
            let start = self.pos;
            self.skip_plain();
            self.push_run(start, &mut out)?;
            match self.peek() {
                None => return Err(self.error(ErrorKind::UnexpectedEnd)),
                Some(b'"') => {
                    self.bump();
                    return Ok(out);
                }
                Some(b'\\') => self.escape(&mut out)?,
                Some(_) => return Err(self.error(ErrorKind::ControlCharacter)),
            }
        }
    }

    /// Steps over bytes that stand for themselves in a string.
    fn skip_plain(&mut self) {
        while let Some(byte) = self.peek() {
            if byte == b'"' || byte == b'\\' || byte < 0x20 {
                return;
            }
            self.bump();
        }
    }

    /// Appends the bytes from `start` to `pos`, which must be UTF-8. A quote, a backslash
    /// or a control byte can't be inside a UTF-8 sequence, so each run is checked alone.
    fn push_run(&self, start: usize, out: &mut String) -> Result<(), Error> {
        let run = match self.bytes.get(start..self.pos) {
            Some(run) => run,
            None => return Err(self.error(ErrorKind::InvalidUtf8)),
        };
        match std::str::from_utf8(run) {
            Ok(text) => {
                out.push_str(text);
                Ok(())
            }
            Err(bad) => Err(Error {
                kind: ErrorKind::InvalidUtf8,
                offset: start.saturating_add(bad.valid_up_to()),
            }),
        }
    }

    /// An escape. `pos` is at its backslash.
    fn escape(&mut self, out: &mut String) -> Result<(), Error> {
        let start = self.pos;
        self.bump();
        let byte = match self.peek() {
            Some(byte) => byte,
            None => return Err(self.error(ErrorKind::UnexpectedEnd)),
        };
        let character = match byte {
            b'"' => '"',
            b'\\' => '\\',
            b'/' => '/',
            b'b' => '\u{8}',
            b'f' => '\u{c}',
            b'n' => '\n',
            b'r' => '\r',
            b't' => '\t',
            b'u' => {
                self.bump();
                out.push(self.unicode(start)?);
                return Ok(());
            }
            _ => return Err(self.error(ErrorKind::InvalidEscape)),
        };
        self.bump();
        out.push(character);
        Ok(())
    }

    /// The character of a `\u` escape that began at `start`, or of two that make a
    /// surrogate pair. `pos` is after the first `u`.
    fn unicode(&mut self, start: usize) -> Result<char, Error> {
        let lone = Error {
            kind: ErrorKind::LoneSurrogate,
            offset: start,
        };
        let first = self.hex4()?;
        if (0xDC00..=0xDFFF).contains(&first) {
            return Err(lone);
        }
        if !(0xD800..=0xDBFF).contains(&first) {
            return char::from_u32(first).ok_or(lone);
        }
        self.expect_low_half(b'\\', lone)?;
        self.expect_low_half(b'u', lone)?;
        let second = self.hex4()?;
        if !(0xDC00..=0xDFFF).contains(&second) {
            return Err(lone);
        }
        // Both halves are 10 bits, so this is at most 0x10FFFF.
        let code = 0x10000 + ((first - 0xD800) << 10) + (second - 0xDC00);
        char::from_u32(code).ok_or(lone)
    }

    /// Steps over `wanted`, a byte of the `\u` that must follow a leading surrogate.
    fn expect_low_half(&mut self, wanted: u8, lone: Error) -> Result<(), Error> {
        match self.peek() {
            None => Err(self.error(ErrorKind::UnexpectedEnd)),
            Some(byte) => {
                if byte != wanted {
                    return Err(lone);
                }
                self.bump();
                Ok(())
            }
        }
    }

    /// Four hex digits, as a number below 0x10000.
    fn hex4(&mut self) -> Result<u32, Error> {
        let mut code: u32 = 0;
        for _ in 0..4 {
            let byte = match self.peek() {
                Some(byte) => byte,
                None => return Err(self.error(ErrorKind::UnexpectedEnd)),
            };
            let digit = match byte {
                b'0'..=b'9' => byte - b'0',
                b'a'..=b'f' => byte - b'a' + 10,
                b'A'..=b'F' => byte - b'A' + 10,
                _ => return Err(self.error(ErrorKind::InvalidUnicodeEscape)),
            };
            code = (code << 4) | u32::from(digit);
            self.bump();
        }
        Ok(code)
    }

    /// A number. `pos` is at its first byte, a digit or a minus sign.
    fn number(&mut self) -> Result<Number, Error> {
        let start = self.pos;
        let negative = self.peek() == Some(b'-');
        if negative {
            self.bump();
        }
        let digits_start = self.pos;
        match self.peek() {
            Some(b'0') => {
                self.bump();
                if let Some(b'0'..=b'9') = self.peek() {
                    return Err(self.error(ErrorKind::InvalidNumber));
                }
            }
            _ => self.digits()?,
        }
        let digits_end = self.pos;
        let mut integer = true;
        if self.peek() == Some(b'.') {
            self.bump();
            self.digits()?;
            integer = false;
        }
        if let Some(b'e' | b'E') = self.peek() {
            self.bump();
            if let Some(b'+' | b'-') = self.peek() {
                self.bump();
            }
            self.digits()?;
            integer = false;
        }
        if integer && let Some(number) = self.integer(digits_start, digits_end, negative) {
            return Ok(number);
        }
        self.float(start)
    }

    /// One or more digits.
    fn digits(&mut self) -> Result<(), Error> {
        match self.peek() {
            Some(b'0'..=b'9') => {}
            Some(_) => return Err(self.error(ErrorKind::InvalidNumber)),
            None => return Err(self.error(ErrorKind::UnexpectedEnd)),
        }
        while let Some(b'0'..=b'9') = self.peek() {
            self.bump();
        }
        Ok(())
    }

    /// The digits from `start` to `end` as an exact integer, or `None` if it fits neither
    /// an `i64` nor a `u64`.
    fn integer(&self, start: usize, end: usize, negative: bool) -> Option<Number> {
        let digits = self.bytes.get(start..end)?;
        let mut magnitude: u64 = 0;
        for byte in digits {
            let digit = u64::from(byte.wrapping_sub(b'0'));
            magnitude = magnitude.checked_mul(10)?.checked_add(digit)?;
        }
        Number::from_parts(negative, magnitude)
    }

    /// The number text from `start` to `pos` as the nearest `f64`. One that rounds to an
    /// infinity is refused; one too small to hold becomes zero.
    fn float(&self, start: usize) -> Result<Number, Error> {
        let invalid = Error {
            kind: ErrorKind::InvalidNumber,
            offset: start,
        };
        let bytes = self.bytes.get(start..self.pos).ok_or(invalid)?;
        let text = std::str::from_utf8(bytes).map_err(|_| invalid)?;
        let value = text.parse::<f64>().map_err(|_| invalid)?;
        match Number::from_f64(value) {
            Some(number) => Ok(number),
            None => Err(Error {
                kind: ErrorKind::NumberOutOfRange,
                offset: start,
            }),
        }
    }
}
