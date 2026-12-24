//! The Rust lexer: source bytes to tokens, comments apart, and the pairing of brackets.
//!
//! It is exact about what breaks a naive scanner: nested block comments, raw strings
//! with any number of `#`, byte and C strings, character literals against lifetimes,
//! raw identifiers, and numbers that end before a method call or a range.

use crate::out::Comment;
use crate::text::{at, char_len, is_name_byte, is_name_start};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Kind {
    /// A name or a keyword, raw identifiers included.
    Ident,
    Lifetime,
    /// A string of any flavour.
    Str,
    Char,
    Num,
    /// One punctuation byte.
    Punct,
    /// `(`, `[` or `{`.
    Open,
    /// `)`, `]` or `}`.
    Close,
}

#[derive(Clone, Copy, Debug)]
pub(crate) struct Tok {
    pub kind: Kind,
    pub start: u32,
    pub end: u32,
}

/// No token: the mate of a closer that closes nothing.
pub(crate) const NONE: u32 = u32::MAX;

pub(crate) struct Lexed {
    pub toks: Vec<Tok>,
    pub comments: Vec<Comment>,
    /// Per token. For an opener: the index of the token where its group ends, which is
    /// its own closer, or the closer of an enclosing group when it has none, or the
    /// number of tokens. For a closer: its opener, or [`NONE`].
    pub mate: Vec<u32>,
    /// A literal or comment without its end, or brackets that do not pair.
    pub broken: bool,
}

pub(crate) fn lex(src: &[u8]) -> Lexed {
    let mut lexed = Lexed {
        toks: Vec::new(),
        comments: Vec::new(),
        mate: Vec::new(),
        broken: false,
    };
    let mut i = 0;
    // A byte-order mark is not a token.
    if at(src, 0) == 0xEF && at(src, 1) == 0xBB && at(src, 2) == 0xBF {
        i = 3;
    }
    // True until a token or comment is seen on the current line.
    let mut line_start = true;
    while i < src.len() {
        let b = src[i];
        if b == b'\n' {
            line_start = true;
            i += 1;
        } else if b == b' ' || b == b'\t' || b == b'\r' || b == 0x0B || b == 0x0C {
            i += 1;
        } else if b == b'/' && at(src, i + 1) == b'/' {
            i = line_comment(src, i, line_start, &mut lexed);
            line_start = false;
        } else if b == b'/' && at(src, i + 1) == b'*' {
            i = block_comment(src, i, line_start, &mut lexed);
            line_start = false;
        } else {
            i = token(src, i, &mut lexed);
            line_start = false;
        }
    }
    pair_brackets(src, &mut lexed);
    lexed
}

fn push(lexed: &mut Lexed, kind: Kind, start: usize, end: usize) {
    lexed.toks.push(Tok {
        kind,
        start: start as u32,
        end: end as u32,
    });
}

fn line_comment(src: &[u8], start: usize, line_start: bool, lexed: &mut Lexed) -> usize {
    let mut end = start;
    while end < src.len() && src[end] != b'\n' {
        end += 1;
    }
    let mut trimmed = end;
    while trimmed > start && src[trimmed - 1] == b'\r' {
        trimmed -= 1;
    }
    lexed.comments.push(Comment {
        start: start as u32,
        end: trimmed as u32,
        before_tok: lexed.toks.len() as u32,
        line_start,
        inner: at(src, start + 2) == b'!',
        indent: 0,
    });
    end
}

/// Block comments nest.
fn block_comment(src: &[u8], start: usize, line_start: bool, lexed: &mut Lexed) -> usize {
    let mut depth: u32 = 1;
    let mut i = start + 2;
    while i < src.len() && depth > 0 {
        if src[i] == b'/' && at(src, i + 1) == b'*' {
            depth = depth.saturating_add(1);
            i += 2;
        } else if src[i] == b'*' && at(src, i + 1) == b'/' {
            depth -= 1;
            i += 2;
        } else {
            i += 1;
        }
    }
    if depth > 0 {
        lexed.broken = true;
    }
    let end = if i > src.len() { src.len() } else { i };
    lexed.comments.push(Comment {
        start: start as u32,
        end: end as u32,
        before_tok: lexed.toks.len() as u32,
        line_start,
        inner: at(src, start + 2) == b'!',
        indent: 0,
    });
    end
}

/// Lexes the token that starts at `i` and returns where the next one starts.
fn token(src: &[u8], i: usize, lexed: &mut Lexed) -> usize {
    let b = src[i];
    if is_name_start(b) {
        return name_or_prefixed_literal(src, i, lexed);
    }
    if b.is_ascii_digit() {
        let end = number(src, i, lexed);
        push(lexed, Kind::Num, i, end);
        return end;
    }
    if b == b'"' {
        let end = string(src, i + 1, lexed);
        push(lexed, Kind::Str, i, end);
        return end;
    }
    if b == b'\'' {
        return quote(src, i, lexed);
    }
    let kind = match b {
        b'(' | b'[' | b'{' => Kind::Open,
        b')' | b']' | b'}' => Kind::Close,
        _ => Kind::Punct,
    };
    push(lexed, kind, i, i + 1);
    i + 1
}

fn name_end(src: &[u8], mut i: usize) -> usize {
    while i < src.len() && is_name_byte(src[i]) {
        i += 1;
    }
    i
}

/// A name, or a literal with a letter prefix: `b"..."`, `r#"..."#`, `br"..."`, `c"..."`,
/// `cr#"..."#`, `b'x'`, or a raw identifier `r#name`.
fn name_or_prefixed_literal(src: &[u8], start: usize, lexed: &mut Lexed) -> usize {
    let end = name_end(src, start);
    let word = match src.get(start..end) {
        Some(word) => word,
        None => return end,
    };
    let next = at(src, end);
    let raw = matches!(word, b"r" | b"br" | b"cr");
    let plain = matches!(word, b"b" | b"c");
    if (raw || plain) && next == b'"' {
        let close = if raw {
            raw_string(src, end + 1, 0, lexed)
        } else {
            string(src, end + 1, lexed)
        };
        push(lexed, Kind::Str, start, close);
        return close;
    }
    if raw && next == b'#' {
        let mut hashes = 0;
        while at(src, end + hashes) == b'#' {
            hashes += 1;
        }
        if at(src, end + hashes) == b'"' {
            let close = raw_string(src, end + hashes + 1, hashes, lexed);
            push(lexed, Kind::Str, start, close);
            return close;
        }
        if word == b"r" && hashes == 1 && is_name_start(at(src, end + 1)) {
            let close = name_end(src, end + 1);
            push(lexed, Kind::Ident, start, close);
            return close;
        }
    }
    if word == b"b" && next == b'\'' {
        return quote_literal(src, start, end, lexed);
    }
    push(lexed, Kind::Ident, start, end);
    end
}

/// The end of a string whose content starts at `i`: after the closing quote.
fn string(src: &[u8], mut i: usize, lexed: &mut Lexed) -> usize {
    while i < src.len() {
        if src[i] == b'\\' {
            i += 2;
        } else if src[i] == b'"' {
            return i + 1;
        } else {
            i += 1;
        }
    }
    lexed.broken = true;
    src.len()
}

/// The end of a raw string whose content starts at `i`: after `"` and `hashes` times `#`.
fn raw_string(src: &[u8], mut i: usize, hashes: usize, lexed: &mut Lexed) -> usize {
    while i < src.len() {
        if src[i] == b'"' {
            let mut seen = 0;
            while seen < hashes && at(src, i + 1 + seen) == b'#' {
                seen += 1;
            }
            if seen == hashes {
                return i + 1 + hashes;
            }
        }
        i += 1;
    }
    lexed.broken = true;
    src.len()
}

/// `'` starts a character literal, a lifetime or a label.
fn quote(src: &[u8], start: usize, lexed: &mut Lexed) -> usize {
    let next = at(src, start + 1);
    if next == b'\\' {
        return quote_literal(src, start, start, lexed);
    }
    if next != 0 && next != b'\n' && next != b'\'' {
        // One character and a closing quote: `'a'`, `'é'`.
        let after = start + 1 + char_len(next);
        if at(src, after) == b'\'' {
            push(lexed, Kind::Char, start, after + 1);
            return after + 1;
        }
    }
    if is_name_start(next) {
        let mut end = name_end(src, start + 1);
        if end == start + 2
            && next == b'r'
            && at(src, end) == b'#'
            && is_name_start(at(src, end + 1))
        {
            // A raw lifetime: `'r#name`.
            end = name_end(src, end + 1);
        }
        push(lexed, Kind::Lifetime, start, end);
        return end;
    }
    push(lexed, Kind::Punct, start, start + 1);
    start + 1
}

/// A character or byte literal whose opening quote is at `open`; the token starts at
/// `start` (the `b` of a byte literal). It ends at the closing quote on the same line.
fn quote_literal(src: &[u8], start: usize, open: usize, lexed: &mut Lexed) -> usize {
    let mut i = open + 1;
    while i < src.len() && src[i] != b'\n' {
        if src[i] == b'\\' {
            i += 2;
        } else if src[i] == b'\'' {
            push(lexed, Kind::Char, start, i + 1);
            return i + 1;
        } else {
            i += 1;
        }
    }
    // No closing quote: the quote alone is a token and the rest is read as code.
    lexed.broken = true;
    push(lexed, Kind::Punct, start, open + 1);
    open + 1
}

/// The end of a number. After a `.` (a tuple index) only digits belong to it; a `.` is
/// part of it only before a digit, so `1.max(2)` and `0..n` end at the `1` and the `0`.
fn number(src: &[u8], start: usize, lexed: &Lexed) -> usize {
    let after_dot = match lexed.toks.last() {
        Some(last) => {
            last.kind == Kind::Punct && last.end as usize == start && at(src, start - 1) == b'.'
        }
        None => false,
    };
    let mut i = start;
    if after_dot {
        while at(src, i).is_ascii_digit() {
            i += 1;
        }
        return i;
    }
    let radix = at(src, start) == b'0' && matches!(at(src, start + 1), b'x' | b'o' | b'b');
    i = name_end(src, i);
    if radix {
        return i;
    }
    if at(src, i) == b'.' && at(src, i + 1).is_ascii_digit() {
        i = name_end(src, i + 1);
    }
    // An exponent with a sign: `1e-5`, `2.5E+3`.
    let last = at(src, i - 1);
    if (last == b'e' || last == b'E')
        && matches!(at(src, i), b'+' | b'-')
        && at(src, i + 1).is_ascii_digit()
    {
        i = name_end(src, i + 1);
    }
    i
}

/// Pairs the brackets. A closer with no opener of its kind is left alone; an opener
/// that is still open when a closer of an enclosing group arrives ends there, and one
/// still open at the end of the file ends there.
fn pair_brackets(src: &[u8], lexed: &mut Lexed) {
    let count = lexed.toks.len();
    let mut mate: Vec<u32> = Vec::with_capacity(count);
    let mut stack: Vec<u32> = Vec::new();
    // How many openers of each kind are on the stack.
    let mut open = [0u32; 3];
    for index in 0..count {
        mate.push(NONE);
        let tok = lexed.toks[index];
        if tok.kind == Kind::Open {
            let kind = bracket_kind(at(src, tok.start as usize));
            open[kind] += 1;
            stack.push(index as u32);
        } else if tok.kind == Kind::Close {
            let kind = bracket_kind(at(src, tok.start as usize));
            if open[kind] == 0 {
                lexed.broken = true;
                continue;
            }
            while let Some(top) = stack.pop() {
                let top_kind = bracket_kind(at(src, lexed.toks[top as usize].start as usize));
                open[top_kind] -= 1;
                mate[top as usize] = index as u32;
                if top_kind == kind {
                    mate[index] = top;
                    break;
                }
                lexed.broken = true;
            }
        }
    }
    while let Some(top) = stack.pop() {
        mate[top as usize] = count as u32;
        lexed.broken = true;
    }
    lexed.mate = mate;
}

fn bracket_kind(byte: u8) -> usize {
    match byte {
        b'(' | b')' => 0,
        b'[' | b']' => 1,
        _ => 2,
    }
}
