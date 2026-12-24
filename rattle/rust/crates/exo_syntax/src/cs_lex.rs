//! The C# lexer: source bytes to tokens, comments apart.
//!
//! Punctuation is one byte a token. A string is one token; an interpolated string is
//! one token too, followed by the tokens of the code in its holes, which lie inside
//! its span (each hole between a `{` and a `}` token). Preprocessor lines (`#if`,
//! `#region`) are stepped over: the reference grammar reads the code of every branch.

use crate::brace::{Kind, Lexed, block_comment, line_comment, pair_brackets};
use crate::text::{at, is_name_byte, is_name_start};

/// What the lexer is inside of.
#[derive(Clone, Copy)]
enum Mode {
    /// The text of an interpolated string: its token, whether it is verbatim (`""`
    /// for a quote, no `\`), for a raw string how many quotes end it (else 0), and
    /// how many `{` open a hole.
    Text(u32, bool, u32, u32),
    /// A hole: how many `{` are open in it, how many `(` and `[`, and how many more
    /// `}` than one close it.
    Hole(u32, u32, u32),
}

/// The tokens of `src`, and where each of its preprocessor lines starts with what it
/// is: `i` for `#if`, `e` for `#else` and `#elif`, `n` for `#endif`, `o` for another.
pub(crate) fn lex(src: &[u8]) -> (Lexed, Vec<(u32, u8)>) {
    let mut lexed = Lexed::new();
    let mut directives: Vec<(u32, u8)> = Vec::new();
    let mut modes: Vec<Mode> = Vec::new();
    let mut i = 0;
    if at(src, 0) == 0xEF && at(src, 1) == 0xBB && at(src, 2) == 0xBF {
        i = 3;
    }
    // True until a token or comment is seen on the current line.
    let mut line_start = true;
    let mut nl = false;
    while i < src.len() {
        if let Some(Mode::Text(tok, verbatim, raw, dollars)) = modes.last().copied() {
            i = text(
                src,
                i,
                (tok, verbatim, raw, dollars),
                &mut modes,
                &mut lexed,
            );
            line_start = false;
            continue;
        }
        let b = src[i];
        if b == b'\n' {
            line_start = true;
            nl = true;
            i += 1;
        } else if b == b' ' || b == b'\t' || b == b'\r' || b == 0x0c {
            i += 1;
        } else if b == b'#' && line_start && modes.is_empty() {
            // A preprocessor line.
            let mut w = i + 1;
            while at(src, w) == b' ' || at(src, w) == b'\t' {
                w += 1;
            }
            let mut e = w;
            while is_name_byte(at(src, e)) {
                e += 1;
            }
            let what = match crate::text::sub(src, w, e) {
                b"if" => b'i',
                b"else" | b"elif" => b'e',
                b"endif" => b'n',
                _ => b'o',
            };
            directives.push((i as u32, what));
            while i < src.len() && src[i] != b'\n' {
                i += 1;
            }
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
            let next = token(src, i, nl, &mut modes, &mut lexed);
            i = if next > i { next } else { i + 1 };
            line_start = false;
            nl = false;
        }
    }
    if !modes.is_empty() {
        lexed.broken = true;
        // The source ended inside a hole: its strings end with the last token, so
        // that what encloses that token encloses them.
        let mut last = 0;
        if let Some(tok) = lexed.toks.last() {
            last = tok.end;
        }
        for mode in &modes {
            if let Mode::Text(tok, _, _, _) = mode
                && let Some(tok) = lexed.toks.get_mut(*tok as usize)
                && last > tok.end
            {
                tok.end = last;
            }
        }
    }
    // When the source ends with a string that has holes, the last token is inside
    // it: it is made to end where the string does, so that what runs to the last
    // token holds the string.
    let mut reach = 0;
    for tok in &lexed.toks {
        if tok.end > reach {
            reach = tok.end;
        }
    }
    if let Some(tok) = lexed.toks.last_mut() {
        tok.end = reach;
    }
    pair_brackets(src, &mut lexed);
    (lexed, directives)
}

/// The text of an interpolated string from `i`: to a hole or to its end.
fn text(
    src: &[u8],
    i: usize,
    string: (u32, bool, u32, u32),
    modes: &mut Vec<Mode>,
    lexed: &mut Lexed,
) -> usize {
    let (tok, verbatim, raw, dollars) = string;
    let mut p = i;
    while p < src.len() {
        let b = src[p];
        if b == b'{' && raw > 0 {
            // As many `{` as there were `$` open a hole; the last of a longer run do.
            let mut run = 0u32;
            while at(src, p + run as usize) == b'{' {
                run += 1;
            }
            p += run as usize;
            if run >= dollars {
                lexed.push(Kind::Open, p - 1, p, false);
                modes.push(Mode::Hole(0, 0, dollars.saturating_sub(1)));
                return p;
            }
            continue;
        }
        if b == b'{' {
            if at(src, p + 1) == b'{' {
                p += 2;
                continue;
            }
            lexed.push(Kind::Open, p, p + 1, false);
            modes.push(Mode::Hole(0, 0, 0));
            return p + 1;
        }
        if raw > 0 {
            if b == b'"' {
                let mut run = 0u32;
                while at(src, p + run as usize) == b'"' {
                    run += 1;
                }
                if run >= raw {
                    p += run as usize;
                    return close_text(p, tok, modes, lexed);
                }
                p += run as usize;
                continue;
            }
            p += 1;
            continue;
        }
        if b == b'"' {
            if verbatim && at(src, p + 1) == b'"' {
                p += 2;
                continue;
            }
            return close_text(p + 1, tok, modes, lexed);
        }
        if b == b'\\' && !verbatim {
            p += 2;
            continue;
        }
        if b == b'\n' && !verbatim {
            // A string that is not closed ends with its line.
            lexed.broken = true;
            return close_text(p, tok, modes, lexed);
        }
        p += 1;
    }
    let end = src.len();
    lexed.broken = true;
    close_text(end, tok, modes, lexed)
}

fn close_text(end: usize, tok: u32, modes: &mut Vec<Mode>, lexed: &mut Lexed) -> usize {
    modes.pop();
    if let Some(tok) = lexed.toks.get_mut(tok as usize) {
        tok.end = end as u32;
    }
    end
}

/// A byte of a C# name.
fn is_cs_name_byte(byte: u8) -> bool {
    is_name_byte(byte)
}

/// Lexes the token that starts at `i` and returns where the next one starts.
fn token(src: &[u8], i: usize, nl: bool, modes: &mut Vec<Mode>, lexed: &mut Lexed) -> usize {
    let b = src[i];
    // Strings, with their prefixes.
    let mut q = i;
    let mut dollars = 0u32;
    let mut verbatim = false;
    while q < src.len() && (src[q] == b'$' || src[q] == b'@') {
        if src[q] == b'$' {
            dollars += 1;
        } else {
            verbatim = true;
        }
        q += 1;
    }
    if at(src, q) == b'"' && (q == i || q - i <= 3) {
        let mut quotes = 0u32;
        while at(src, q + quotes as usize) == b'"' {
            quotes += 1;
        }
        // `@"""x"` is verbatim: it starts with a quote written twice.
        let raw = if quotes >= 3 && !verbatim { quotes } else { 0 };
        if dollars == 1 || (dollars > 1 && raw > 0) {
            let tok = lexed.toks.len() as u32;
            let open = if raw > 0 { q + raw as usize } else { q + 1 };
            lexed.push(Kind::Str, i, open, nl);
            modes.push(Mode::Text(tok, verbatim, raw, dollars));
            return open;
        }
        let mut end = plain_string(src, q, verbatim, raw, lexed);
        // `"text"u8` is one literal.
        if matches!(at(src, end), b'u' | b'U')
            && at(src, end + 1) == b'8'
            && !is_name_byte(at(src, end + 2))
        {
            end += 2;
        }
        lexed.push(Kind::Str, i, end, nl);
        return end;
    }
    if is_name_start(b) || (b == b'@' && is_name_start(at(src, i + 1))) {
        let mut end = i + 1;
        while end < src.len() && is_cs_name_byte(src[end]) {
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
    if b == b'\'' {
        let mut end = i + 1;
        let mut closed = false;
        while end < src.len() && src[end] != b'\n' {
            if src[end] == b'\\' {
                end += 2;
                continue;
            }
            if src[end] == b'\'' {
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
        lexed.push(Kind::Char, i, end, nl);
        return end;
    }
    if b == b';' {
        lexed.push(Kind::Semi, i, i + 1, nl);
        return i + 1;
    }
    // Inside a hole: its braces, and the format after `:`.
    if let Some(Mode::Hole(braces, groups, extra)) = modes.last().copied() {
        let last = modes.len() - 1;
        match b {
            b'{' => modes[last] = Mode::Hole(braces + 1, groups, extra),
            b'(' | b'[' => modes[last] = Mode::Hole(braces, groups.saturating_add(1), extra),
            b')' | b']' => modes[last] = Mode::Hole(braces, groups.saturating_sub(1), extra),
            b'}' => {
                if braces == 0 {
                    modes.pop();
                    lexed.push(Kind::Close, i, i + 1, nl);
                    let mut end = i + 1;
                    let mut more = extra;
                    while more > 0 && at(src, end) == b'}' {
                        end += 1;
                        more -= 1;
                    }
                    return end;
                }
                modes[last] = Mode::Hole(braces - 1, groups, extra);
            }
            b':' if braces == 0 && groups == 0 && at(src, i + 1) != b':' => {
                // `{value:format}`: the format is text, to the `}`.
                let mut end = i + 1;
                while end < src.len() && src[end] != b'}' && src[end] != b'"' && src[end] != b'\n' {
                    end += 1;
                }
                return end;
            }
            _ => {}
        }
    }
    let kind = match b {
        b'(' | b'[' | b'{' => Kind::Open,
        b')' | b']' | b'}' => Kind::Close,
        _ => Kind::Punct,
    };
    lexed.push(kind, i, i + 1, nl);
    i + 1
}

/// A string without holes whose first quote is at `q`: where it ends.
fn plain_string(src: &[u8], q: usize, verbatim: bool, raw: u32, lexed: &mut Lexed) -> usize {
    if raw > 0 {
        let mut p = q + raw as usize;
        while p < src.len() {
            if src[p] == b'"' {
                let mut run = 0u32;
                while at(src, p + run as usize) == b'"' {
                    run += 1;
                }
                p += run as usize;
                if run >= raw {
                    return p;
                }
                continue;
            }
            p += 1;
        }
        lexed.broken = true;
        return src.len();
    }
    let mut end = q + 1;
    if verbatim {
        while end < src.len() {
            if src[end] == b'"' {
                if at(src, end + 1) == b'"' {
                    end += 2;
                    continue;
                }
                return end + 1;
            }
            end += 1;
        }
        lexed.broken = true;
        return src.len();
    }
    while end < src.len() && src[end] != b'\n' {
        if src[end] == b'\\' {
            end += 2;
            continue;
        }
        if src[end] == b'"' {
            return end + 1;
        }
        end += 1;
    }
    lexed.broken = true;
    if end > src.len() { src.len() } else { end }
}

/// The end of a number: digits, letters and `_`, one `.` before a digit, and the sign
/// of an exponent.
fn number(src: &[u8], start: usize) -> usize {
    let hex = at(src, start) == b'0' && matches!(at(src, start + 1), b'x' | b'X');
    let mut i = start;
    let mut dot = false;
    while i < src.len() {
        let b = src[i];
        if b.is_ascii_alphanumeric() || b == b'_' {
            i += 1;
        } else if b == b'.' && !dot && at(src, i + 1).is_ascii_digit() {
            dot = true;
            i += 1;
        } else if (b == b'+' || b == b'-') && i > start && !hex {
            let before = src[i - 1];
            if !(before == b'e' || before == b'E') {
                break;
            }
            i += 1;
        } else {
            break;
        }
    }
    i
}

/// A reserved word: it cannot name anything (without `@`).
pub(crate) fn is_keyword(word: &[u8]) -> bool {
    is_predefined(word)
        || matches!(
            word,
            b"abstract"
                | b"as"
                | b"base"
                | b"break"
                | b"case"
                | b"catch"
                | b"checked"
                | b"class"
                | b"const"
                | b"continue"
                | b"default"
                | b"delegate"
                | b"do"
                | b"else"
                | b"enum"
                | b"event"
                | b"explicit"
                | b"extern"
                | b"false"
                | b"finally"
                | b"fixed"
                | b"for"
                | b"foreach"
                | b"goto"
                | b"if"
                | b"implicit"
                | b"in"
                | b"interface"
                | b"internal"
                | b"is"
                | b"lock"
                | b"namespace"
                | b"new"
                | b"null"
                | b"operator"
                | b"out"
                | b"override"
                | b"params"
                | b"private"
                | b"protected"
                | b"public"
                | b"readonly"
                | b"ref"
                | b"return"
                | b"sealed"
                | b"sizeof"
                | b"stackalloc"
                | b"static"
                | b"struct"
                | b"switch"
                | b"this"
                | b"throw"
                | b"true"
                | b"try"
                | b"typeof"
                | b"unchecked"
                | b"unsafe"
                | b"using"
                | b"virtual"
                | b"volatile"
                | b"while"
        )
}

/// A type that is a keyword.
pub(crate) fn is_predefined(word: &[u8]) -> bool {
    matches!(
        word,
        b"bool"
            | b"byte"
            | b"char"
            | b"decimal"
            | b"double"
            | b"float"
            | b"int"
            | b"long"
            | b"nint"
            | b"nuint"
            | b"object"
            | b"sbyte"
            | b"short"
            | b"string"
            | b"uint"
            | b"ulong"
            | b"ushort"
            | b"void"
    )
}
