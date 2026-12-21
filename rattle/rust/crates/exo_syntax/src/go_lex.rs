//! The Go lexer: source bytes to tokens, comments apart, with the statement ends Go
//! puts at line ends.
//!
//! Go ends a statement at a line break after a name, a literal, one of `break`,
//! `continue`, `fallthrough` and `return`, `++`, `--`, or a closer. Those ends are
//! tokens here ([`Kind::Semi`], of no length), as a written `;` is.

use crate::brace::{block_comment, line_comment, pair_brackets, Kind, Lexed};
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
    // Set once a `/*` was found that nothing closes: no later one is closed either.
    let mut open_comment = false;
    while i < src.len() {
        let b = src[i];
        if b == b'\n' {
            line_end(src, i, &mut lexed);
            line_start = true;
            nl = true;
            i += 1;
        } else if b == b' ' || b == b'\t' || b == b'\r' {
            i += 1;
        } else if b == b'/' && at(src, i + 1) == b'/' {
            i = line_comment(src, i, line_start, &mut lexed);
            line_start = false;
        } else if b == b'/' && at(src, i + 1) == b'*' && comment_closes(src, i, &mut open_comment) {
            let (end, newline) = block_comment(src, i, line_start, &mut lexed);
            if newline {
                // A comment over several lines ends a statement as a line break does.
                line_end(src, i, &mut lexed);
                nl = true;
            }
            i = end;
            line_start = false;
        } else {
            i = token(src, i, nl, &mut lexed);
            line_start = false;
            nl = false;
        }
    }
    line_end(src, src.len(), &mut lexed);
    pair_brackets(src, &mut lexed);
    lexed
}

/// True when the `/*` at `start` has its `*/`. One that has not is no comment to the
/// reference grammar but a division and a star.
fn comment_closes(src: &[u8], start: usize, open_comment: &mut bool) -> bool {
    if *open_comment {
        return false;
    }
    let mut i = start + 2;
    while i + 1 < src.len() {
        if src[i] == b'*' && src[i + 1] == b'/' {
            return true;
        }
        i += 1;
    }
    *open_comment = true;
    false
}

/// Puts a statement end at `at` when the last token calls for one.
fn line_end(src: &[u8], at_byte: usize, lexed: &mut Lexed) {
    let count = lexed.toks.len();
    let Some(last) = lexed.toks.last() else {
        return;
    };
    let text = match src.get(last.start as usize..last.end as usize) {
        Some(text) => text,
        None => return,
    };
    let ends = match last.kind {
        Kind::Ident => !is_keyword(text) || ends_statement(text),
        Kind::Num | Kind::Str | Kind::Char | Kind::Close => true,
        Kind::Punct => {
            // `++` and `--`.
            let byte = at(src, last.start as usize);
            let mut twice = false;
            if (byte == b'+' || byte == b'-') && count >= 2 {
                let before = lexed.toks[count - 2];
                twice = before.kind == Kind::Punct
                    && before.end == last.start
                    && at(src, before.start as usize) == byte;
            }
            twice
        }
        Kind::Open | Kind::Semi | Kind::Tag => false,
    };
    if ends {
        lexed.push(Kind::Semi, at_byte, at_byte, false);
    }
}

fn ends_statement(word: &[u8]) -> bool {
    matches!(word, b"break" | b"continue" | b"fallthrough" | b"return")
}

pub(crate) fn is_keyword(word: &[u8]) -> bool {
    matches!(
        word,
        b"break"
            | b"case"
            | b"chan"
            | b"const"
            | b"continue"
            | b"default"
            | b"defer"
            | b"else"
            | b"fallthrough"
            | b"for"
            | b"func"
            | b"go"
            | b"goto"
            | b"if"
            | b"import"
            | b"interface"
            | b"map"
            | b"package"
            | b"range"
            | b"return"
            | b"select"
            | b"struct"
            | b"switch"
            | b"type"
            | b"var"
    )
}

/// Lexes the token that starts at `i` and returns where the next one starts.
fn token(src: &[u8], i: usize, nl: bool, lexed: &mut Lexed) -> usize {
    let b = src[i];
    if is_name_start(b) {
        let mut end = i;
        while end < src.len() && is_name_byte(src[end]) {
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
    if b == b'`' {
        let mut end = i + 1;
        while end < src.len() && src[end] != b'`' {
            end += 1;
        }
        if end < src.len() {
            end += 1;
        } else {
            lexed.broken = true;
        }
        lexed.push(Kind::Str, i, end, nl);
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

/// The end of a number: digits, letters and `_`, a `.`, and the sign of an exponent.
fn number(src: &[u8], start: usize) -> usize {
    let hex = at(src, start) == b'0' && matches!(at(src, start + 1), b'x' | b'X');
    let mut i = start;
    let mut dot = false;
    while i < src.len() {
        let b = src[i];
        if b.is_ascii_alphanumeric() || b == b'_' {
            i += 1;
        } else if b == b'.' && !dot && at(src, i + 1) != b'.' {
            // One `.`; `1..` is not Go, and `x[1...]` does not occur.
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
