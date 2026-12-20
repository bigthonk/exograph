//! The parser's error: what went wrong, and at which byte.

use std::fmt;

/// What the parser refused.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ErrorKind {
    /// The input ended inside a value.
    UnexpectedEnd,
    /// A byte that can't start a value.
    UnexpectedByte,
    /// A word that starts like `true`, `false` or `null` but isn't one.
    InvalidLiteral,
    /// Bytes other than whitespace after the value.
    TrailingData,
    /// A comma before `]` or `}`.
    TrailingComma,
    /// An object's key isn't followed by `:`.
    ExpectedColon,
    /// An element isn't followed by `,` or the closing bracket.
    ExpectedCommaOrClose,
    /// An object's key isn't a string.
    KeyMustBeString,
    /// A number that breaks the grammar, such as `01`, `1.`, `-` or `1e`.
    InvalidNumber,
    /// A number too large for an `f64`, such as `1e400`.
    NumberOutOfRange,
    /// A backslash followed by a byte that isn't an escape.
    InvalidEscape,
    /// A `\u` not followed by four hex digits.
    InvalidUnicodeEscape,
    /// A `\u` surrogate without its other half.
    LoneSurrogate,
    /// A raw byte below 0x20 inside a string.
    ControlCharacter,
    /// A string that isn't UTF-8.
    InvalidUtf8,
    /// Arrays and objects nested deeper than the limit.
    DepthLimit,
}

impl ErrorKind {
    /// A short description, in lower case.
    pub fn as_str(self) -> &'static str {
        match self {
            ErrorKind::UnexpectedEnd => "unexpected end of input",
            ErrorKind::UnexpectedByte => "expected a value",
            ErrorKind::InvalidLiteral => "invalid literal",
            ErrorKind::TrailingData => "trailing characters",
            ErrorKind::TrailingComma => "trailing comma",
            ErrorKind::ExpectedColon => "expected `:`",
            ErrorKind::ExpectedCommaOrClose => "expected `,` or a closing bracket",
            ErrorKind::KeyMustBeString => "key must be a string",
            ErrorKind::InvalidNumber => "invalid number",
            ErrorKind::NumberOutOfRange => "number out of range",
            ErrorKind::InvalidEscape => "invalid escape",
            ErrorKind::InvalidUnicodeEscape => "invalid unicode escape",
            ErrorKind::LoneSurrogate => "lone surrogate in unicode escape",
            ErrorKind::ControlCharacter => "control character in string",
            ErrorKind::InvalidUtf8 => "invalid UTF-8",
            ErrorKind::DepthLimit => "nesting too deep",
        }
    }
}

/// A parse error. `offset` is the index of the offending byte, or the input's length when
/// the input ended too soon.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Error {
    pub kind: ErrorKind,
    pub offset: usize,
}

impl Error {
    /// The 1-based line and column (in bytes) of the error in `input`, as `serde_json`
    /// counts them.
    pub fn line_column(&self, input: &[u8]) -> (usize, usize) {
        let mut line: usize = 1;
        let mut column: usize = 0;
        let mut seen: usize = 0;
        for byte in input {
            if seen >= self.offset {
                break;
            }
            seen = seen.saturating_add(1);
            if *byte == b'\n' {
                line = line.saturating_add(1);
                column = 0;
            } else {
                column = column.saturating_add(1);
            }
        }
        (line, column.saturating_add(1))
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{} at byte {}", self.kind.as_str(), self.offset)
    }
}

impl std::error::Error for Error {}
