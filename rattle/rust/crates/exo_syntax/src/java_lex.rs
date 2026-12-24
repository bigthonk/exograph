//! The Java lexer: source bytes to tokens, comments apart.
//!
//! Every token of punctuation is one byte long (`>>` is two tokens, which is what the
//! type reader wants). A text block `"""..."""` is one string token.

use crate::brace::{Kind, Lexed, block_comment, line_comment, pair_brackets};
use crate::text::{at, is_name_byte, is_name_start};

pub(crate) fn lex(src: &[u8]) -> Lexed {
    let mut lexed = Lexed::new();
    let mut i = 0;
    if at(src, 0) == 0xEF && at(src, 1) == 0xBB && at(src, 2) == 0xBF {
        i = 3;
    }
    // True until a token or comment is seen on the current line.
    let mut line_start = true;
    // A line break was passed since the last token.
    let mut nl = false;
    while i < src.len() {
        let b = src[i];
        if b == b'\n' {
            line_start = true;
            nl = true;
            i += 1;
        } else if b == b' ' || b == b'\t' || b == b'\r' || b == 0x0c {
            i += 1;
        } else if b == b'/' && at(src, i + 1) == b'/' {
            i = line_comment(src, i, line_start, &mut lexed);
            line_start = false;
        } else if b == b'/' && at(src, i + 1) == b'*' {
            let (end, newline) = block_comment(src, i, line_start, &mut lexed);
            if newline {
                nl = true;
            }
            i = end;
            line_start = false;
        } else {
            let next = token(src, i, nl, &mut lexed);
            i = if next > i { next } else { i + 1 };
            line_start = false;
            nl = false;
        }
    }
    pair_brackets(src, &mut lexed);
    lexed
}

/// A byte of a Java name: letters, digits, `_`, `$`, and bytes outside ASCII.
pub(crate) fn is_java_name_byte(byte: u8) -> bool {
    is_name_byte(byte) || byte == b'$'
}

/// Lexes the token that starts at `i` and returns where the next one starts.
fn token(src: &[u8], i: usize, nl: bool, lexed: &mut Lexed) -> usize {
    let b = src[i];
    if is_name_start(b) || b == b'$' {
        let mut end = i;
        while end < src.len() && is_java_name_byte(src[end]) {
            end += 1;
        }
        lexed.push(Kind::Ident, i, end, nl);
        return end;
    }
    if b.is_ascii_digit() || (b == b'.' && at(src, i + 1).is_ascii_digit()) {
        let end = number(src, i);
        lexed.push(Kind::Num, i, end, nl);
        return end;
    }
    if b == b'"' && at(src, i + 1) == b'"' && at(src, i + 2) == b'"' {
        // A text block, to the next `"""`.
        let mut end = i + 3;
        let mut closed = false;
        while end < src.len() {
            if src[end] == b'\\' {
                end += 2;
                continue;
            }
            if src[end] == b'"' && at(src, end + 1) == b'"' && at(src, end + 2) == b'"' {
                end += 3;
                closed = true;
                break;
            }
            end += 1;
        }
        if end > src.len() {
            end = src.len();
        }
        if !closed {
            lexed.broken = true;
        }
        lexed.push(Kind::Str, i, end, nl);
        return end;
    }
    if b == b'"' || b == b'\'' {
        // To the closing quote, over escapes; a line end stops one that is not closed.
        let mut end = i + 1;
        let mut closed = false;
        while end < src.len() && src[end] != b'\n' {
            if src[end] == b'\\' {
                end += 2;
                continue;
            }
            if src[end] == b {
                end += 1;
                closed = true;
                break;
            }
            end += 1;
        }
        if end > src.len() {
            end = src.len();
        }
        if !closed {
            lexed.broken = true;
        }
        let kind = if b == b'"' { Kind::Str } else { Kind::Char };
        lexed.push(kind, i, end, nl);
        return end;
    }
    if b == b';' {
        lexed.push(Kind::Semi, i, i + 1, nl);
        return i + 1;
    }
    let kind = match b {
        b'(' | b'[' | b'{' => Kind::Open,
        b')' | b']' | b'}' => Kind::Close,
        _ => Kind::Punct,
    };
    lexed.push(kind, i, i + 1, nl);
    i + 1
}

/// The end of a number: digits, letters and `_`, one `.`, and the sign of an exponent.
fn number(src: &[u8], start: usize) -> usize {
    let hex = at(src, start) == b'0' && matches!(at(src, start + 1), b'x' | b'X');
    let mut i = start;
    let mut dot = false;
    while i < src.len() {
        let b = src[i];
        if b.is_ascii_alphanumeric() || b == b'_' {
            i += 1;
        } else if b == b'.' && !dot && at(src, i + 1) != b'.' {
            dot = true;
            i += 1;
        } else if (b == b'+' || b == b'-') && i > start {
            let before = src[i - 1];
            let exponent = if hex {
                before == b'p' || before == b'P'
            } else {
                before == b'e' || before == b'E'
            };
            if !exponent {
                break;
            }
            i += 1;
        } else {
            break;
        }
    }
    i
}

/// A reserved word: it cannot name anything.
pub(crate) fn is_keyword(word: &[u8]) -> bool {
    is_primitive(word)
        || matches!(
            word,
            b"abstract"
                | b"assert"
                | b"break"
                | b"case"
                | b"catch"
                | b"class"
                | b"const"
                | b"continue"
                | b"default"
                | b"do"
                | b"else"
                | b"enum"
                | b"extends"
                | b"final"
                | b"finally"
                | b"for"
                | b"goto"
                | b"if"
                | b"implements"
                | b"import"
                | b"instanceof"
                | b"interface"
                | b"native"
                | b"new"
                | b"package"
                | b"private"
                | b"protected"
                | b"public"
                | b"return"
                | b"static"
                | b"strictfp"
                | b"super"
                | b"switch"
                | b"synchronized"
                | b"this"
                | b"throw"
                | b"throws"
                | b"transient"
                | b"try"
                | b"volatile"
                | b"while"
                | b"true"
                | b"false"
                | b"null"
        )
}

/// A primitive type, or `void`.
pub(crate) fn is_primitive(word: &[u8]) -> bool {
    matches!(
        word,
        b"boolean"
            | b"byte"
            | b"char"
            | b"double"
            | b"float"
            | b"int"
            | b"long"
            | b"short"
            | b"void"
    )
}
