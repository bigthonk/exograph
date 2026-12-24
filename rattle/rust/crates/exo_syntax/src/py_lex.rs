//! The Python lexer: source bytes to tokens and logical lines, comments apart.
//!
//! A logical line ends at a line break outside brackets; a backslash joins lines; a
//! blank line or a line with only a comment is not a line. Indentation is counted as
//! the reference's grammar counts it: a space is 1, a tab is 8, a form feed starts
//! again at 0. Strings may carry any prefix (`r`, `b`, `f`, `rb`, ...) and one or three
//! quotes.

use crate::out::Comment;
use crate::text::{at, is_name_byte, is_name_start};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Kind {
    Name,
    Num,
    Str,
    /// An operator or delimiter, one to three bytes.
    Op,
    Open,
    Close,
    /// The end of a logical line; no text.
    Newline,
}

#[derive(Clone, Copy, Debug)]
pub(crate) struct Tok {
    pub kind: Kind,
    pub start: u32,
    pub end: u32,
}

/// A logical line: tokens `first..end`, where `end` is its [`Kind::Newline`].
#[derive(Clone, Copy, Debug)]
pub(crate) struct Line {
    pub first: u32,
    pub end: u32,
    pub indent: u32,
}

pub(crate) struct Lexed {
    pub toks: Vec<Tok>,
    pub lines: Vec<Line>,
    pub comments: Vec<Comment>,
    /// Per token: for a bracket, the token that pairs with it; for an opener without a
    /// closer, the number of tokens.
    pub mate: Vec<u32>,
    pub broken: bool,
}

struct Lexer<'a> {
    src: &'a [u8],
    /// Lexing stops here.
    limit: usize,
    out: Lexed,
    /// Open brackets.
    stack: Vec<u32>,
    /// A logical line is open, and where it started.
    line_open: bool,
    line_first: u32,
    line_indent: u32,
    /// A token stands on the current physical line.
    seen_on_line: bool,
}

/// Lexes `src[from..to]`. Offsets in the result are offsets into `src`.
pub(crate) fn lex(src: &[u8], from: usize, to: usize) -> Lexed {
    let limit = if to > src.len() { src.len() } else { to };
    let mut lexer = Lexer {
        src,
        limit,
        out: Lexed {
            toks: Vec::new(),
            lines: Vec::new(),
            comments: Vec::new(),
            mate: Vec::new(),
            broken: false,
        },
        stack: Vec::new(),
        line_open: false,
        line_first: 0,
        line_indent: 0,
        seen_on_line: false,
    };
    let mut i = from;
    if i == 0 && at(src, 0) == 0xEF && at(src, 1) == 0xBB && at(src, 2) == 0xBF {
        i = 3;
    }
    let mut indent: u32 = 0;
    while i < limit {
        let b = src[i];
        if b == b'\n' {
            lexer.end_of_physical_line(i);
            indent = 0;
            i += 1;
        } else if b == b' ' {
            indent = indent.saturating_add(1);
            i += 1;
        } else if b == b'\t' {
            indent = indent.saturating_add(8);
            i += 1;
        } else if b == b'\r' || b == 0x0C {
            indent = 0;
            i += 1;
        } else if b == b'\\' && (at(src, i + 1) == b'\n' || at(src, i + 1) == b'\r') {
            // A joined line.
            i += 1;
            if at(src, i) == b'\r' {
                i += 1;
            }
            if at(src, i) == b'\n' {
                i += 1;
            }
        } else if b == b'#' {
            i = lexer.comment(i, indent);
        } else {
            if !lexer.line_open {
                lexer.line_open = true;
                lexer.line_first = lexer.out.toks.len() as u32;
                lexer.line_indent = indent;
            }
            lexer.seen_on_line = true;
            i = lexer.token(i);
        }
    }
    lexer.end_line(limit);
    if !lexer.stack.is_empty() {
        lexer.out.broken = true;
    }
    let count = lexer.out.toks.len() as u32;
    while let Some(open) = lexer.stack.pop() {
        if let Some(mate) = lexer.out.mate.get_mut(open as usize) {
            *mate = count;
        }
    }
    lexer.out
}

impl<'a> Lexer<'a> {
    fn push(&mut self, kind: Kind, start: usize, end: usize) {
        self.out.toks.push(Tok {
            kind,
            start: start as u32,
            end: end as u32,
        });
        self.out.mate.push(self.out.toks.len() as u32);
    }

    fn end_of_physical_line(&mut self, at: usize) {
        self.seen_on_line = false;
        if self.stack.is_empty() {
            self.end_line(at);
        }
    }

    /// Ends the open logical line, if there is one.
    fn end_line(&mut self, at: usize) {
        if !self.line_open {
            return;
        }
        self.line_open = false;
        let end = self.out.toks.len() as u32;
        self.push(Kind::Newline, at, at);
        self.out.lines.push(Line {
            first: self.line_first,
            end,
            indent: self.line_indent,
        });
    }

    fn comment(&mut self, start: usize, indent: u32) -> usize {
        let mut end = start;
        while end < self.limit && self.src[end] != b'\n' {
            end += 1;
        }
        let mut trimmed = end;
        while trimmed > start && self.src[trimmed - 1] == b'\r' {
            trimmed -= 1;
        }
        self.out.comments.push(Comment {
            start: start as u32,
            end: trimmed as u32,
            before_tok: self.out.toks.len() as u32,
            line_start: !self.seen_on_line,
            inner: false,
            indent,
        });
        end
    }

    fn token(&mut self, i: usize) -> usize {
        let src = self.src;
        let b = src[i];
        if is_name_start(b) {
            let mut end = i;
            while end < self.limit && is_name_byte(src[end]) {
                end += 1;
            }
            let quote = at(src, end);
            if end < self.limit && (quote == b'"' || quote == b'\'') && is_prefix(&src[i..end]) {
                let close = self.string(end);
                self.push(Kind::Str, i, close);
                return close;
            }
            self.push(Kind::Name, i, end);
            return end;
        }
        if b == b'"' || b == b'\'' {
            let close = self.string(i);
            self.push(Kind::Str, i, close);
            return close;
        }
        if b.is_ascii_digit() || (b == b'.' && at(src, i + 1).is_ascii_digit()) {
            let end = self.number(i);
            self.push(Kind::Num, i, end);
            return end;
        }
        if matches!(b, b'(' | b'[' | b'{') {
            self.stack.push(self.out.toks.len() as u32);
            self.push(Kind::Open, i, i + 1);
            return i + 1;
        }
        if matches!(b, b')' | b']' | b'}') {
            let index = self.out.toks.len() as u32;
            self.push(Kind::Close, i, i + 1);
            match self.stack.pop() {
                Some(open) => {
                    if let Some(mate) = self.out.mate.get_mut(open as usize) {
                        *mate = index;
                    }
                    if let Some(mate) = self.out.mate.get_mut(index as usize) {
                        *mate = open;
                    }
                }
                None => self.out.broken = true,
            }
            return i + 1;
        }
        let len = operator_len(src, i, self.limit);
        self.push(Kind::Op, i, i + len);
        i + len
    }

    /// The end of the string whose first quote is at `open`: after its closing quote.
    /// A string of one quote ends with its line; one of three quotes ends with the file.
    fn string(&mut self, open: usize) -> usize {
        let src = self.src;
        let quote = src[open];
        let triple = at(src, open + 1) == quote && at(src, open + 2) == quote;
        let mut i = if triple { open + 3 } else { open + 1 };
        while i < self.limit {
            let b = src[i];
            if b == b'\\' {
                i += 2;
            } else if b == quote {
                if !triple {
                    return i + 1;
                }
                if at(src, i + 1) == quote && at(src, i + 2) == quote {
                    return i + 3;
                }
                i += 1;
            } else if b == b'\n' && !triple {
                self.out.broken = true;
                return i;
            } else {
                i += 1;
            }
        }
        self.out.broken = true;
        self.limit
    }

    fn number(&self, start: usize) -> usize {
        let src = self.src;
        let radix = at(src, start) == b'0'
            && matches!(at(src, start + 1), b'x' | b'X' | b'o' | b'O' | b'b' | b'B');
        let mut i = start;
        while i < self.limit {
            let b = src[i];
            if is_name_byte(b)
                || b == b'.'
                || ((b == b'+' || b == b'-')
                    && !radix
                    && i > start
                    && matches!(src[i - 1], b'e' | b'E'))
            {
                i += 1;
            } else {
                break;
            }
        }
        i
    }
}

/// Letters that may stand before a string's quote: `r`, `b`, `u`, `f`, `t` in any
/// case, at most three.
fn is_prefix(word: &[u8]) -> bool {
    if word.is_empty() || word.len() > 3 {
        return false;
    }
    for byte in word {
        if !matches!(
            *byte,
            b'r' | b'R' | b'b' | b'B' | b'u' | b'U' | b'f' | b'F' | b't' | b'T'
        ) {
            return false;
        }
    }
    true
}

/// The length of the operator at `i`: the longest of Python's that matches.
fn operator_len(src: &[u8], i: usize, limit: usize) -> usize {
    let a = src[i];
    let b = if i + 1 < limit { src[i + 1] } else { 0 };
    let c = if i + 2 < limit { src[i + 2] } else { 0 };
    if (a == b'*' && b == b'*' && c == b'=')
        || (a == b'/' && b == b'/' && c == b'=')
        || (a == b'>' && b == b'>' && c == b'=')
        || (a == b'<' && b == b'<' && c == b'=')
        || (a == b'.' && b == b'.' && c == b'.')
    {
        return 3;
    }
    let two = matches!(
        (a, b),
        (b'-', b'>')
            | (b':', b'=')
            | (b'=', b'=')
            | (b'!', b'=')
            | (b'<', b'=')
            | (b'>', b'=')
            | (b'*', b'*')
            | (b'/', b'/')
            | (b'<', b'<')
            | (b'>', b'>')
            | (b'+', b'=')
            | (b'-', b'=')
            | (b'*', b'=')
            | (b'/', b'=')
            | (b'%', b'=')
            | (b'&', b'=')
            | (b'|', b'=')
            | (b'^', b'=')
            | (b'@', b'=')
    );
    if two { 2 } else { 1 }
}
