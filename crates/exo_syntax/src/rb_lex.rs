//! Ruby: the parts of the lexer that need no state. What a `/`, a `%`, a `<<` or a
//! `?` is depends on what stands before it, so the scanner (`rb_scan.rs`) reads the
//! source itself and asks these functions what could start at a place.
//!
//! The rules are the ones of the reference grammar's hand-written scanner
//! (`tree-sitter-ruby/src/scanner.c`), whose choices decide what is a call.

use crate::text::{at, char_len};

/// A delimited literal that is being read: a string, a regular expression, a symbol,
/// a word list or the body of a here document.
#[derive(Clone, Copy)]
pub(crate) struct Lit {
    /// The first byte of the literal (of its opener).
    pub start: u32,
    /// 0 when the opener does not nest.
    pub open: u8,
    pub close: u8,
    pub depth: u32,
    /// `#{...}` holds code.
    pub interp: bool,
    /// Lower-case letters after the closer belong to it.
    pub regex: bool,
    /// A `string` to the reference: `"..."`, `'...'`, `%q(...)`, `%Q(...)`, `%(...)`.
    pub string: bool,
    /// Written with a quote: a `:` directly after it makes it the key of a pair.
    pub quoted: bool,
    /// The body of a here document, which ends at a line with its word.
    pub here: bool,
    pub word_start: u32,
    pub word_end: u32,
    /// The word may be indented (`<<-`, `<<~`).
    pub indent: bool,
}

pub(crate) fn no_lit() -> Lit {
    Lit {
        start: 0,
        open: 0,
        close: 0,
        depth: 1,
        interp: false,
        regex: false,
        string: false,
        quoted: false,
        here: false,
        word_start: 0,
        word_end: 0,
        indent: false,
    }
}

/// Bytes that end a name (the scanner's `NON_IDENTIFIER_CHARS`).
pub(crate) fn is_ident_byte(b: u8) -> bool {
    if b < 0x20 {
        return false;
    }
    !matches!(
        b,
        b' ' | b':'
            | b';'
            | b'`'
            | b'"'
            | b'\''
            | b'@'
            | b'$'
            | b'#'
            | b'.'
            | b','
            | b'|'
            | b'^'
            | b'&'
            | b'<'
            | b'='
            | b'>'
            | b'+'
            | b'-'
            | b'*'
            | b'/'
            | b'\\'
            | b'%'
            | b'?'
            | b'!'
            | b'~'
            | b'('
            | b')'
            | b'['
            | b']'
            | b'{'
            | b'}'
            | 0x7F
    )
}

/// A byte a name can start with.
pub(crate) fn is_ident_start(b: u8) -> bool {
    is_ident_byte(b) && !b.is_ascii_digit()
}

/// The end of the run of name bytes that starts at `i`.
pub(crate) fn ident_end(src: &[u8], i: usize) -> usize {
    let mut end = i;
    while end < src.len() && is_ident_byte(src[end]) {
        end += 1;
    }
    end
}

pub(crate) fn is_blank(b: u8) -> bool {
    b == b' ' || b == b'\t' || b == b'\r' || b == 0x0C || b == 0x0B
}

pub(crate) fn is_space(b: u8) -> bool {
    is_blank(b) || b == b'\n'
}

fn is_alnum(b: u8) -> bool {
    b.is_ascii_digit() || b.is_ascii_lowercase() || b.is_ascii_uppercase() || b >= 0x80
}

/// The end of an operator that can be a method name or a symbol (`<=>`, `[]=`, `+@`),
/// or `i` when none starts there.
pub(crate) fn operator_end(src: &[u8], i: usize) -> usize {
    let c = at(src, i);
    let d = at(src, i + 1);
    match c {
        b'<' => {
            if d == b'<' {
                i + 2
            } else if d == b'=' {
                if at(src, i + 2) == b'>' { i + 3 } else { i + 2 }
            } else {
                i + 1
            }
        }
        b'>' => {
            if d == b'>' || d == b'=' {
                i + 2
            } else {
                i + 1
            }
        }
        b'=' => {
            if d == b'~' {
                i + 2
            } else if d == b'=' {
                if at(src, i + 2) == b'=' { i + 3 } else { i + 2 }
            } else {
                i
            }
        }
        b'+' | b'-' | b'~' => {
            if d == b'@' {
                i + 2
            } else {
                i + 1
            }
        }
        b'.' => {
            if d == b'.' {
                i + 2
            } else {
                i
            }
        }
        b'&' | b'^' | b'|' | b'/' | b'%' | b'`' => i + 1,
        b'!' => {
            if d == b'=' || d == b'~' {
                i + 2
            } else {
                i + 1
            }
        }
        b'*' => {
            if d == b'*' {
                i + 2
            } else {
                i + 1
            }
        }
        b'[' => {
            if d == b']' {
                if at(src, i + 2) == b'=' { i + 3 } else { i + 2 }
            } else {
                i
            }
        }
        _ => i,
    }
}

/// The length of the character at `p` when a symbol can hold it, else 0. The
/// reference's scanner tests the low byte of the character's code: `:☠` (U+2620, low
/// byte a blank) is no symbol to it.
fn symbol_char(src: &[u8], p: usize) -> usize {
    if p >= src.len() {
        return 0;
    }
    let b = src[p];
    if b < 0x80 {
        return if is_ident_byte(b) { 1 } else { 0 };
    }
    let len = char_len(b);
    let mut code: u32 = match len {
        2 => (b & 0x1F) as u32,
        3 => (b & 0x0F) as u32,
        _ => (b & 0x07) as u32,
    };
    for k in 1..len {
        code = (code << 6) | (at(src, p + k) & 0x3F) as u32;
    }
    let low = (code & 0xFF) as u8;
    if low == 0 || (low < 0x80 && !is_ident_byte_c(low)) {
        0
    } else {
        len
    }
}

/// The scanner's own list, which unlike the grammar's lets control characters be part
/// of a name.
fn is_ident_byte_c(b: u8) -> bool {
    if b == 0 || b == b'\n' || b == b'\r' || b == b'\t' {
        return false;
    }
    b < 0x20 || b == 0x7F || is_ident_byte(b)
}

/// The end of the symbol whose `:` is at `i`, or `i` when the colon starts none.
pub(crate) fn symbol_end(src: &[u8], i: usize) -> usize {
    let mut p = i + 1;
    if at(src, p) == b'@' {
        p += 1;
        if at(src, p) == b'@' {
            p += 1;
        }
    } else if at(src, p) == b'$' {
        p += 1;
    }
    let first = symbol_char(src, p);
    if first > 0 {
        p += first;
    } else {
        let end = operator_end(src, p);
        if end == p {
            return i;
        }
        p = end;
    }
    loop {
        let len = symbol_char(src, p);
        if len == 0 {
            break;
        }
        p += len;
    }
    if at(src, p) == b'?' || at(src, p) == b'!' {
        p += 1;
    }
    if at(src, p) == b'=' && at(src, p + 1) != b'>' {
        p += 1;
    }
    p
}

/// The end of the character literal whose `?` is at `i`, or `i` when a blank follows.
pub(crate) fn char_end(src: &[u8], i: usize) -> usize {
    let c = at(src, i + 1);
    if i + 1 >= src.len() || is_space(c) {
        return i;
    }
    if c != b'\\' {
        return i + 1 + char_len(c);
    }
    let e = at(src, i + 2);
    if i + 2 >= src.len() || is_space(e) {
        return i + 2;
    }
    let mut p = i + 2 + char_len(e);
    if at(src, p) == b'{' {
        let mut q = p + 1;
        while at(src, q).is_ascii_hexdigit() {
            q += 1;
        }
        if at(src, q) == b'}' {
            return q + 1;
        }
    }
    if at(src, p).is_ascii_hexdigit() {
        while at(src, p).is_ascii_hexdigit() {
            p += 1;
        }
        return p;
    }
    if at(src, p) == b'-' && p + 1 < src.len() && !is_space(at(src, p + 1)) {
        p += 1 + char_len(at(src, p + 1));
        if (at(src, p) == b'M' || at(src, p) == b'C')
            && at(src, p + 1) == b'-'
            && p + 2 < src.len()
            && !is_space(at(src, p + 2))
        {
            p += 2 + char_len(at(src, p + 2));
        }
    }
    p
}

/// The end of the number that starts at `i`.
pub(crate) fn number_end(src: &[u8], i: usize) -> usize {
    let hex = at(src, i) == b'0' && (at(src, i + 1) == b'x' || at(src, i + 1) == b'X');
    let mut p = i;
    while p < src.len() {
        let c = src[p];
        if c.is_ascii_alphanumeric() || c == b'_' {
            if !hex
                && (c == b'e' || c == b'E')
                && (at(src, p + 1) == b'+' || at(src, p + 1) == b'-')
                && at(src, p + 2).is_ascii_digit()
            {
                p += 2;
            }
            p += 1;
        } else if c == b'.' && at(src, p + 1).is_ascii_digit() {
            p += 2;
        } else {
            break;
        }
    }
    p
}

/// The end of the global variable whose `$` is at `i`.
pub(crate) fn global_end(src: &[u8], i: usize) -> usize {
    let c = at(src, i + 1);
    if c == b'-' {
        let d = at(src, i + 2);
        if d.is_ascii_alphanumeric() || d == b'_' {
            return i + 3;
        }
        return i + 1;
    }
    if c.is_ascii_digit() {
        let mut p = i + 1;
        while at(src, p).is_ascii_digit() {
            p += 1;
        }
        return p;
    }
    if c.is_ascii_alphabetic() || c == b'_' || c >= 0x80 {
        let mut p = i + 1;
        while p < src.len() && (src[p].is_ascii_alphanumeric() || src[p] == b'_' || src[p] >= 0x80)
        {
            p += 1;
        }
        return p;
    }
    if matches!(
        c,
        b'!' | b'@'
            | b'&'
            | b'`'
            | b'\''
            | b'+'
            | b'~'
            | b'='
            | b'/'
            | b'\\'
            | b','
            | b';'
            | b'.'
            | b'<'
            | b'>'
            | b'*'
            | b'$'
            | b'?'
            | b':'
            | b'"'
    ) {
        return i + 2;
    }
    i + 1
}

/// The `%` literal that starts at `i`, and where its content starts. `None` when the
/// `%` is an operator.
pub(crate) fn percent(src: &[u8], i: usize) -> Option<(Lit, usize)> {
    let mut lit = no_lit();
    lit.start = i as u32;
    lit.interp = true;
    let mut p = i + 1;
    match at(src, p) {
        b's' | b'q' | b'w' | b'i' => {
            lit.interp = false;
            lit.string = at(src, p) == b'q';
            p += 1;
        }
        b'r' => {
            lit.regex = true;
            p += 1;
        }
        b'Q' => {
            lit.string = true;
            p += 1;
        }
        b'x' | b'W' | b'I' => {
            p += 1;
        }
        _ => {
            lit.string = true;
        }
    }
    let d = at(src, p);
    if p >= src.len() {
        return None;
    }
    match d {
        b'(' => {
            lit.open = b'(';
            lit.close = b')';
        }
        b'[' => {
            lit.open = b'[';
            lit.close = b']';
        }
        b'{' => {
            lit.open = b'{';
            lit.close = b'}';
        }
        b'<' => {
            lit.open = b'<';
            lit.close = b'>';
        }
        b'|' | b'!' | b'#' | b'/' | b'\\' | b'@' | b'$' | b'%' | b'^' | b'&' | b'*' | b')'
        | b']' | b'}' | b'>' | b'+' | b'-' | b'~' | b'`' | b',' | b'.' | b'?' | b':' | b';'
        | b'_' | b'"' | b'\'' => {
            lit.close = d;
        }
        _ => return None,
    }
    Some((lit, p + 1))
}

/// The here document whose `<<` is at `i`: the literal of its body and the end of its
/// opener. `None` when no word follows, and the `<<` is an operator.
pub(crate) fn heredoc(src: &[u8], i: usize) -> Option<(Lit, usize)> {
    let mut lit = no_lit();
    lit.start = i as u32;
    lit.here = true;
    lit.interp = true;
    let mut p = i + 2;
    if at(src, p) == b'-' || at(src, p) == b'~' {
        lit.indent = true;
        p += 1;
    }
    let quote = at(src, p);
    if quote == b'\'' || quote == b'"' || quote == b'`' {
        let mut q = p + 1;
        while q < src.len() && src[q] != quote {
            q += 1;
        }
        if q == p + 1 {
            return None;
        }
        lit.word_start = (p + 1) as u32;
        lit.word_end = q as u32;
        lit.interp = quote != b'\'';
        let end = if q < src.len() { q + 1 } else { q };
        return Some((lit, end));
    }
    let mut q = p;
    while q < src.len() && (is_alnum(src[q]) || src[q] == b'_') {
        q += 1;
    }
    if q == p {
        return None;
    }
    lit.word_start = p as u32;
    lit.word_end = q as u32;
    Some((lit, q))
}

/// True when the line of a here document's body that starts at `i` (after its
/// indentation) is the word alone: the body ends there. Gives the end of the word and
/// of the blanks after it.
pub(crate) fn heredoc_ends(src: &[u8], lit: &Lit, i: usize) -> Option<usize> {
    let word = crate::text::sub(src, lit.word_start as usize, lit.word_end as usize);
    if word.is_empty() || i + word.len() > src.len() {
        return None;
    }
    for k in 0..word.len() {
        if src[i + k] != word[k] {
            return None;
        }
    }
    let mut p = i + word.len();
    while at(src, p) == b' ' || at(src, p) == b'\t' {
        p += 1;
    }
    if p >= src.len() || src[p] == b'\n' || src[p] == b'\r' {
        return Some(p);
    }
    None
}

/// Words the grammar reserves.
pub(crate) fn is_keyword(word: &[u8]) -> bool {
    matches!(
        word,
        b"alias"
            | b"and"
            | b"begin"
            | b"BEGIN"
            | b"break"
            | b"case"
            | b"class"
            | b"def"
            | b"do"
            | b"else"
            | b"elsif"
            | b"end"
            | b"END"
            | b"ensure"
            | b"false"
            | b"for"
            | b"if"
            | b"in"
            | b"module"
            | b"next"
            | b"nil"
            | b"not"
            | b"or"
            | b"redo"
            | b"rescue"
            | b"retry"
            | b"return"
            | b"self"
            | b"super"
            | b"then"
            | b"true"
            | b"undef"
            | b"unless"
            | b"until"
            | b"when"
            | b"while"
            | b"yield"
    )
}

/// Words that cannot start the argument of a command call: after a name they end it,
/// or belong to what encloses it.
pub(crate) fn ends_command(word: &[u8]) -> bool {
    matches!(
        word,
        b"if"
            | b"unless"
            | b"while"
            | b"until"
            | b"rescue"
            | b"and"
            | b"or"
            | b"in"
            | b"then"
            | b"do"
            | b"end"
            | b"else"
            | b"elsif"
            | b"when"
            | b"ensure"
    )
}
