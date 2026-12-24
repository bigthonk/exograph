//! Cuts a document into tokens, as `toml_parser` 1.1 does. The lexer refuses nothing:
//! a string that is not closed is still one token, and the decoder says what is wrong.

use crate::error::Span;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TokenKind {
    Dot,
    Equals,
    Comma,
    LeftSquare,
    RightSquare,
    LeftCurly,
    RightCurly,
    Whitespace,
    Comment,
    Newline,
    LiteralString,
    BasicString,
    MlLiteralString,
    MlBasicString,
    /// Anything else: a bare key, a number, a date, `true`.
    Atom,
    /// Once, at the end.
    Eof,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Token {
    pub kind: TokenKind,
    pub span: Span,
}

const BOM: [u8; 3] = [0xEF, 0xBB, 0xBF];

fn starts_with(bytes: &[u8], at: usize, text: &[u8]) -> bool {
    match bytes.get(at..at.saturating_add(text.len())) {
        Some(part) => part == text,
        None => false,
    }
}

fn byte_at(bytes: &[u8], at: usize) -> Option<u8> {
    bytes.get(at).copied()
}

/// True for the bytes that end an atom.
fn starts_a_token(b: u8) -> bool {
    matches!(
        b,
        b'.' | b'=' | b',' | b'[' | b']' | b'{' | b'}' | b' ' | b'\t' | b'#' | b'\r' | b'\n'
    )
}

/// The end of the literal string that opens at `start`.
fn literal_string_end(bytes: &[u8], start: usize) -> usize {
    let mut at = start + 1;
    while at < bytes.len() {
        if bytes[at] == b'\'' {
            return at + 1;
        }
        if bytes[at] == b'\n' {
            return at;
        }
        at += 1;
    }
    bytes.len()
}

/// The end of the multi-line string that opens at `start` with three of `quote`.
/// `escapes` is true for a basic string, where `\` hides the byte after it.
fn ml_string_end(bytes: &[u8], start: usize, quote: u8, escapes: bool) -> usize {
    let delim = [quote, quote, quote];
    let mut at = start + 3;
    let mut closed = false;
    while at < bytes.len() {
        if starts_with(bytes, at, &delim) {
            at += 3;
            closed = true;
            break;
        }
        if escapes && bytes[at] == b'\\' {
            at += 1;
            match byte_at(bytes, at) {
                Some(b'\\') | Some(b'"') => at += 1,
                _ => {}
            }
            continue;
        }
        at += 1;
    }
    if !closed {
        return bytes.len();
    }
    // Up to two more quotes belong to the string's content.
    if byte_at(bytes, at) == Some(quote) {
        at += 1;
        if byte_at(bytes, at) == Some(quote) {
            at += 1;
        }
    }
    at
}

/// The end of the basic string that opens at `start`.
fn basic_string_end(bytes: &[u8], start: usize) -> usize {
    let mut at = start + 1;
    while at < bytes.len() {
        let b = bytes[at];
        if b == b'"' {
            return at + 1;
        }
        if b == b'\n' {
            return at;
        }
        if b == b'\\' {
            at += 1;
            match byte_at(bytes, at) {
                Some(b'\\') | Some(b'"') => at += 1,
                _ => {}
            }
            continue;
        }
        at += 1;
    }
    bytes.len()
}

/// The tokens of `input`, the last one [`TokenKind::Eof`]. A byte order mark at the
/// start is skipped. Every span starts and ends between characters.
pub fn lex(input: &str) -> Vec<Token> {
    let bytes = input.as_bytes();
    let mut tokens = Vec::new();
    let mut at = 0;
    if starts_with(bytes, 0, &BOM) {
        at = BOM.len();
    }
    while at < bytes.len() {
        let start = at;
        let b = bytes[at];
        let kind = match b {
            b'.' => TokenKind::Dot,
            b'=' => TokenKind::Equals,
            b',' => TokenKind::Comma,
            b'[' => TokenKind::LeftSquare,
            b']' => TokenKind::RightSquare,
            b'{' => TokenKind::LeftCurly,
            b'}' => TokenKind::RightCurly,
            b'\n' => TokenKind::Newline,
            b' ' | b'\t' => TokenKind::Whitespace,
            b'#' => TokenKind::Comment,
            b'\r' => TokenKind::Newline,
            b'\'' => {
                if starts_with(bytes, at, b"'''") {
                    TokenKind::MlLiteralString
                } else {
                    TokenKind::LiteralString
                }
            }
            b'"' => {
                if starts_with(bytes, at, b"\"\"\"") {
                    TokenKind::MlBasicString
                } else {
                    TokenKind::BasicString
                }
            }
            _ => TokenKind::Atom,
        };
        at = match kind {
            TokenKind::Whitespace => {
                let mut end = at;
                while end < bytes.len() && (bytes[end] == b' ' || bytes[end] == b'\t') {
                    end += 1;
                }
                end
            }
            TokenKind::Comment => {
                let mut end = at;
                while end < bytes.len() && bytes[end] != b'\r' && bytes[end] != b'\n' {
                    end += 1;
                }
                end
            }
            TokenKind::Newline => {
                if b == b'\r' && byte_at(bytes, at + 1) == Some(b'\n') {
                    at + 2
                } else {
                    at + 1
                }
            }
            TokenKind::LiteralString => literal_string_end(bytes, at),
            TokenKind::MlLiteralString => ml_string_end(bytes, at, b'\'', false),
            TokenKind::BasicString => basic_string_end(bytes, at),
            TokenKind::MlBasicString => ml_string_end(bytes, at, b'"', true),
            TokenKind::Atom => {
                let mut end = at;
                while end < bytes.len() && !starts_a_token(bytes[end]) {
                    end += 1;
                }
                end
            }
            _ => at + 1,
        };
        tokens.push(Token {
            kind,
            span: Span::new(start, at),
        });
    }
    tokens.push(Token {
        kind: TokenKind::Eof,
        span: Span::new(at, at),
    });
    tokens
}

#[cfg(test)]
mod tests {
    use super::*;

    fn kinds(input: &str) -> Vec<(TokenKind, &str)> {
        let mut out = Vec::new();
        for token in lex(input) {
            out.push((token.kind, &input[token.span.start..token.span.end]));
        }
        out
    }

    #[test]
    fn a_key_value_line() {
        use TokenKind::*;
        assert_eq!(
            kinds("a.b = \"x\" # c\r\n"),
            [
                (Atom, "a"),
                (Dot, "."),
                (Atom, "b"),
                (Whitespace, " "),
                (Equals, "="),
                (Whitespace, " "),
                (BasicString, "\"x\""),
                (Whitespace, " "),
                (Comment, "# c"),
                (Newline, "\r\n"),
                (Eof, ""),
            ]
        );
    }

    #[test]
    fn strings_closed_or_not() {
        use TokenKind::*;
        assert_eq!(kinds("'a'b")[0], (LiteralString, "'a'"));
        assert_eq!(kinds("'a\nb")[0], (LiteralString, "'a"));
        assert_eq!(kinds("'a")[0], (LiteralString, "'a"));
        assert_eq!(kinds("\"a\\\"b\"c")[0], (BasicString, "\"a\\\"b\""));
        assert_eq!(kinds("\"a\\\\\"c")[0], (BasicString, "\"a\\\\\""));
        assert_eq!(kinds("\"a\nb")[0], (BasicString, "\"a"));
        assert_eq!(kinds("\"a\\")[0], (BasicString, "\"a\\"));
        assert_eq!(
            kinds("'''a\n'b'''''x")[0],
            (MlLiteralString, "'''a\n'b'''''")
        );
        assert_eq!(kinds("'''a")[0], (MlLiteralString, "'''a"));
        assert_eq!(
            kinds("\"\"\"a\\\"\"\"b\"\"\"\"x")[0],
            (MlBasicString, "\"\"\"a\\\"\"\"b\"\"\"\"")
        );
        assert_eq!(kinds("\"\"\"a\"")[0], (MlBasicString, "\"\"\"a\""));
        // A quote inside an atom does not start a string.
        assert_eq!(kinds("a'b' c")[0], (Atom, "a'b'"));
    }

    #[test]
    fn odd_bytes() {
        use TokenKind::*;
        assert_eq!(kinds("\u{feff}a"), [(Atom, "a"), (Eof, "")]);
        assert_eq!(kinds("\r"), [(Newline, "\r"), (Eof, "")]);
        assert_eq!(kinds("#x\ry")[0], (Comment, "#x"));
        assert_eq!(kinds(""), [(Eof, "")]);
        assert_eq!(kinds("é\u{0}=")[0], (Atom, "é\u{0}"));
    }
}
