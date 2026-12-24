//! The C lexer: source bytes to tokens, comments apart.
//!
//! Punctuation is one byte a token. A preprocessor line (`#define X 1`, with its
//! continuation lines, the comments on it and its line end) is one token of kind
//! [`Kind::Tag`]: the reference grammar has a node for each, and reads the code of
//! every branch of an `#if`.

use crate::brace::{Kind, Lexed, block_comment, pair_brackets};
use crate::text::{at, is_name_byte, is_name_start};

pub(crate) fn lex(src: &[u8]) -> Lexed {
    lex_with(src, false)
}

/// The same for C++: raw strings as well.
pub(crate) fn lex_cpp(src: &[u8]) -> Lexed {
    lex_with(src, true)
}

fn lex_with(src: &[u8], cpp: bool) -> Lexed {
    let mut lexed = Lexed::new();
    let mut i = 0;
    if at(src, 0) == 0xEF && at(src, 1) == 0xBB && at(src, 2) == 0xBF {
        i = 3;
    }
    // True until a token or comment is seen on the current line.
    let mut line_start = true;
    let mut nl = false;
    while i < src.len() {
        let b = src[i];
        if b == b'\n' {
            line_start = true;
            nl = true;
            i += 1;
        } else if b == b' ' || b == b'\t' || b == b'\r' || b == 0x0c || b == 0x0b {
            i += 1;
        } else if b == b'\\' {
            // A line continuation, or a stray backslash.
            i += 1;
        } else if b == b'/' && at(src, i + 1) == b'/' {
            let end = line_comment(src, i);
            let mut trimmed = end;
            while trimmed > i && (src[trimmed - 1] == b'\r' || src[trimmed - 1] == b'\n') {
                trimmed -= 1;
            }
            lexed.comment(i, trimmed, line_start);
            line_start = false;
            i = end;
        } else if b == b'/' && at(src, i + 1) == b'*' && comment_closes(src, i + 2) {
            let (end, newline) = block_comment(src, i, line_start, &mut lexed);
            if newline {
                nl = true;
            }
            line_start = false;
            i = end;
        } else if b == b'#' {
            let end = directive(src, i, &mut lexed);
            lexed.push(Kind::Tag, i, end, nl);
            nl = true;
            line_start = true;
            i = end;
        } else if b == b'"' {
            let end = quoted(src, i, b'"', &mut lexed);
            lexed.push(Kind::Str, i, end, nl);
            nl = false;
            line_start = false;
            i = end;
        } else if b == b'\'' {
            let end = quoted(src, i, b'\'', &mut lexed);
            lexed.push(Kind::Char, i, end, nl);
            nl = false;
            line_start = false;
            i = end;
        } else if b.is_ascii_digit() || (b == b'.' && at(src, i + 1).is_ascii_digit()) {
            let end = number(src, i);
            lexed.push(Kind::Num, i, end, nl);
            nl = false;
            line_start = false;
            i = end;
        } else if is_name_start(b) || b == b'$' {
            let mut end = i + 1;
            while is_name_byte(at(src, end)) || at(src, end) == b'$' {
                end += 1;
            }
            // `L"wide"`, `u8'c'`: the prefix is part of the literal.
            let quote = at(src, end);
            if cpp && quote == b'"' && is_raw_prefix(src, i, end) {
                let close = raw_string(src, end, &mut lexed);
                lexed.push(Kind::Str, i, close, nl);
                end = close;
            } else if (quote == b'"' || quote == b'\'') && is_prefix(src, i, end) {
                let close = quoted(src, end, quote, &mut lexed);
                let kind = if quote == b'"' { Kind::Str } else { Kind::Char };
                lexed.push(kind, i, close, nl);
                end = close;
            } else {
                lexed.push(Kind::Ident, i, end, nl);
            }
            nl = false;
            line_start = false;
            i = end;
        } else {
            let kind = match b {
                b'(' | b'[' | b'{' => Kind::Open,
                b')' | b']' | b'}' => Kind::Close,
                b';' => Kind::Semi,
                _ => Kind::Punct,
            };
            lexed.push(kind, i, i + 1, nl);
            nl = false;
            line_start = false;
            i += 1;
        }
    }
    pair_brackets(src, &mut lexed);
    lexed
}

fn is_prefix(src: &[u8], start: usize, end: usize) -> bool {
    matches!(
        crate::text::sub(src, start, end),
        b"L" | b"u" | b"U" | b"u8"
    )
}

fn is_raw_prefix(src: &[u8], start: usize, end: usize) -> bool {
    matches!(
        crate::text::sub(src, start, end),
        b"R" | b"LR" | b"uR" | b"UR" | b"u8R"
    )
}

/// True when a `*/` follows `from`. Without one the grammar has no comment at
/// all: `/` and `*` are then two operators, and what follows is code.
fn comment_closes(src: &[u8], from: usize) -> bool {
    let mut i = from;
    while i < src.len() {
        if src[i] == b'*' && at(src, i + 1) == b'/' {
            return true;
        }
        i += 1;
    }
    false
}

/// Where the raw string whose quote is at `start` ends: `"delimiter( .. )delimiter"`.
fn raw_string(src: &[u8], start: usize, lexed: &mut Lexed) -> usize {
    let mut open = start + 1;
    while open < src.len()
        && src[open] != b'('
        && src[open] != b'"'
        && src[open] != b'\n'
        && open - start <= 17
    {
        open += 1;
    }
    if at(src, open) != b'(' {
        // No raw string after all.
        return quoted(src, start, b'"', lexed);
    }
    let delimiter = crate::text::sub(src, start + 1, open);
    let mut i = open + 1;
    while i < src.len() {
        if src[i] == b')' {
            let after = i + 1 + delimiter.len();
            if crate::text::sub(src, i + 1, after) == delimiter && at(src, after) == b'"' {
                return after + 1;
            }
        }
        i += 1;
    }
    lexed.broken = true;
    src.len()
}

/// Where a `//` comment from `start` ends: at its line end, or at the end of a later
/// line when a backslash stands before the line end.
fn line_comment(src: &[u8], start: usize) -> usize {
    let mut i = start;
    while i < src.len() {
        let b = src[i];
        if b == b'\\' {
            // A backslash takes the next byte with it, a line end too.
            if at(src, i + 1) == b'\r' && at(src, i + 2) == b'\n' {
                i += 3;
            } else {
                i += 2;
            }
        } else if b == b'\n' {
            break;
        } else {
            i += 1;
        }
    }
    if i > src.len() { src.len() } else { i }
}

/// Where the preprocessor line from `start` ends: after its line end, with the
/// continuation lines and the block comments that start on it.
fn directive(src: &[u8], start: usize, lexed: &mut Lexed) -> usize {
    let mut i = start + 1;
    // `#define NAME` with blanks before the line end: the grammar's line end must
    // follow at once, so its lexer steps over the blanks, the line end with them,
    // and takes the next line that is not blank as the value.
    let mut w = i;
    while at(src, w) == b' ' || at(src, w) == b'\t' {
        w += 1;
    }
    let mut e = w;
    while is_name_byte(at(src, e)) {
        e += 1;
    }
    if crate::text::sub(src, w, e) == b"define" {
        let mut p = e;
        while at(src, p) == b' ' || at(src, p) == b'\t' {
            p += 1;
        }
        while is_name_byte(at(src, p)) || at(src, p) == b'$' {
            p += 1;
        }
        if at(src, p) == b'(' {
            while p < src.len() && src[p] != b')' && src[p] != b'\n' {
                p += 1;
            }
            if at(src, p) == b')' {
                p += 1;
            }
        }
        let mut q = p;
        while at(src, q) == b' ' || at(src, q) == b'\t' || at(src, q) == b'\r' {
            q += 1;
        }
        let blanks = q > p && !(q == p + 1 && at(src, p) == b'\r');
        if blanks && at(src, q) == b'\n' {
            while q < src.len()
                && (src[q] == b' ' || src[q] == b'\t' || src[q] == b'\r' || src[q] == b'\n')
            {
                q += 1;
            }
            i = q;
        }
    }
    while i < src.len() {
        let b = src[i];
        if b == b'\\' {
            if at(src, i + 1) == b'\r' && at(src, i + 2) == b'\n' {
                i += 3;
            } else {
                i += 2;
            }
        } else if b == b'/' && at(src, i + 1) == b'*' {
            let mut k = i + 2;
            let mut closed = false;
            while k < src.len() {
                if src[k] == b'*' && at(src, k + 1) == b'/' {
                    k += 2;
                    closed = true;
                    break;
                }
                k += 1;
            }
            if !closed {
                lexed.broken = true;
            }
            i = k;
        } else if b == b'\n' {
            return i + 1;
        } else {
            i += 1;
        }
    }
    // The grammar wants the line end, but after `#endif`.
    if crate::text::sub(src, w, e) != b"endif" {
        lexed.broken = true;
    }
    src.len()
}

/// Where the string or character literal whose quote is at `start` ends. A line end
/// that no backslash precedes ends it too, as an error.
fn quoted(src: &[u8], start: usize, quote: u8, lexed: &mut Lexed) -> usize {
    let mut i = start + 1;
    while i < src.len() {
        let b = src[i];
        if b == b'\\' {
            if at(src, i + 1) == b'\r' && at(src, i + 2) == b'\n' {
                i += 3;
            } else {
                i += 2;
            }
        } else if b == quote {
            return i + 1;
        } else if b == b'\n' {
            lexed.broken = true;
            return i;
        } else {
            i += 1;
        }
    }
    lexed.broken = true;
    src.len()
}

/// Where the number from `start` ends: digits, letters, dots, `'` between digits, and
/// the sign of an exponent.
fn number(src: &[u8], start: usize) -> usize {
    let mut i = start + 1;
    while i < src.len() {
        let b = src[i];
        if b.is_ascii_alphanumeric() || b == b'.' || b == b'_' {
            i += 1;
        } else if b == b'\'' && at(src, i + 1).is_ascii_alphanumeric() {
            i += 2;
        } else if (b == b'+' || b == b'-') && i > start {
            let before = src[i - 1];
            let hex = at(src, start) == b'0'
                && (at(src, start + 1) == b'x' || at(src, start + 1) == b'X');
            let exponent = if hex {
                before == b'p' || before == b'P'
            } else {
                before == b'e' || before == b'E'
            };
            if exponent {
                i += 1;
            } else {
                break;
            }
        } else {
            break;
        }
    }
    i
}
