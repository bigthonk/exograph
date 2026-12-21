//! What the languages with brackets and `//` comments share: the token, the pairing of
//! brackets, and the lookups a scanner makes on a token list (the text of a token, the
//! end of a group, the comments above a declaration).
//!
//! A language's lexer fills a [`Lexed`]; its scanner reads it through [`Toks`]. Go,
//! JavaScript and TypeScript use this; the Rust lexer is older and has its own copy of
//! the same shapes (`rust_lex.rs`), which can move here when it is next touched.

use crate::out::{Comment, DocRun, Out};
use crate::text::{at, sub};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Kind {
    /// A name or a keyword.
    Ident,
    Num,
    /// A string of any flavour.
    Str,
    /// A character literal (Go's rune), or a regular expression (JavaScript).
    Char,
    /// One punctuation byte.
    Punct,
    /// `(`, `[` or `{`.
    Open,
    /// `)`, `]` or `}`.
    Close,
    /// The end of a statement: a `;`, or a line end that counts as one.
    Semi,
    /// A JSX opening tag: `<` and its name.
    Tag,
}

#[derive(Clone, Copy, Debug)]
pub(crate) struct Tok {
    pub kind: Kind,
    pub start: u32,
    pub end: u32,
    /// A line break stands between the token before and this one.
    pub nl: bool,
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

impl Lexed {
    pub fn new() -> Lexed {
        Lexed {
            toks: Vec::new(),
            comments: Vec::new(),
            mate: Vec::new(),
            broken: false,
        }
    }

    pub fn push(&mut self, kind: Kind, start: usize, end: usize, nl: bool) {
        self.toks.push(Tok {
            kind,
            start: start as u32,
            end: end as u32,
            nl,
        });
    }

    /// Records a comment that stands before the next token.
    pub fn comment(&mut self, start: usize, end: usize, line_start: bool) {
        self.comments.push(Comment {
            start: start as u32,
            end: end as u32,
            before_tok: self.toks.len() as u32,
            line_start,
            inner: false,
            indent: 0,
        });
    }
}

fn bracket_kind(byte: u8) -> usize {
    match byte {
        b'(' | b')' => 0,
        b'[' | b']' => 1,
        _ => 2,
    }
}

/// Pairs the brackets. A closer with no opener of its kind is left alone; an opener
/// that is still open when a closer of an enclosing group arrives ends there, and one
/// still open at the end of the file ends there.
pub(crate) fn pair_brackets(src: &[u8], lexed: &mut Lexed) {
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

/// A line comment from `start`: records it and returns where the line ends.
pub(crate) fn line_comment(src: &[u8], start: usize, line_start: bool, lexed: &mut Lexed) -> usize {
    let mut end = start;
    while end < src.len() && src[end] != b'\n' {
        end += 1;
    }
    let mut trimmed = end;
    while trimmed > start && src[trimmed - 1] == b'\r' {
        trimmed -= 1;
    }
    lexed.comment(start, trimmed, line_start);
    end
}

/// A block comment from `start` (they do not nest): records it and returns where it
/// ends, and whether a line break stands inside it.
pub(crate) fn block_comment(
    src: &[u8],
    start: usize,
    line_start: bool,
    lexed: &mut Lexed,
) -> (usize, bool) {
    let mut i = start + 2;
    let mut newline = false;
    let mut closed = false;
    while i < src.len() {
        if src[i] == b'*' && at(src, i + 1) == b'/' {
            i += 2;
            closed = true;
            break;
        }
        if src[i] == b'\n' {
            newline = true;
        }
        i += 1;
    }
    if !closed {
        lexed.broken = true;
    }
    let end = if i > src.len() { src.len() } else { i };
    lexed.comment(start, end, line_start);
    (end, newline)
}

/// A token list and the questions scanners ask of it. Every lookup past the end
/// answers "no" or the end, so no caller can index out of bounds.
pub(crate) struct Toks<'a> {
    pub src: &'a [u8],
    pub toks: Vec<Tok>,
    pub mate: Vec<u32>,
    pub comments: Vec<Comment>,
}

impl<'a> Toks<'a> {
    pub fn new(src: &'a [u8], lexed: Lexed) -> Toks<'a> {
        Toks {
            src,
            toks: lexed.toks,
            mate: lexed.mate,
            comments: lexed.comments,
        }
    }

    pub fn n(&self) -> usize {
        self.toks.len()
    }

    pub fn kind(&self, i: usize) -> Option<Kind> {
        match self.toks.get(i) {
            Some(tok) => Some(tok.kind),
            None => None,
        }
    }

    /// Where token `i` starts; the end of the source past the last token.
    pub fn start(&self, i: usize) -> u32 {
        match self.toks.get(i) {
            Some(tok) => tok.start,
            None => self.src.len() as u32,
        }
    }

    pub fn end(&self, i: usize) -> u32 {
        match self.toks.get(i) {
            Some(tok) => tok.end,
            None => self.src.len() as u32,
        }
    }

    pub fn text(&self, i: usize) -> &'a [u8] {
        match self.toks.get(i) {
            Some(tok) => sub(self.src, tok.start as usize, tok.end as usize),
            None => &[],
        }
    }

    /// The first byte of token `i`, or 0.
    pub fn byte(&self, i: usize) -> u8 {
        match self.toks.get(i) {
            Some(tok) => at(self.src, tok.start as usize),
            None => 0,
        }
    }

    /// A line break stands before token `i`.
    pub fn nl(&self, i: usize) -> bool {
        match self.toks.get(i) {
            Some(tok) => tok.nl,
            None => true,
        }
    }

    pub fn is_punct(&self, i: usize, byte: u8) -> bool {
        self.kind(i) == Some(Kind::Punct) && self.byte(i) == byte
    }

    pub fn is_open(&self, i: usize, byte: u8) -> bool {
        self.kind(i) == Some(Kind::Open) && self.byte(i) == byte
    }

    pub fn is_close(&self, i: usize, byte: u8) -> bool {
        self.kind(i) == Some(Kind::Close) && self.byte(i) == byte
    }

    pub fn is_ident(&self, i: usize) -> bool {
        self.kind(i) == Some(Kind::Ident)
    }

    pub fn is_word(&self, i: usize, word: &[u8]) -> bool {
        self.is_ident(i) && self.text(i) == word
    }

    pub fn is_semi(&self, i: usize) -> bool {
        self.kind(i) == Some(Kind::Semi)
    }

    /// Token `i + 1` starts where token `i` ends.
    pub fn adjacent(&self, i: usize) -> bool {
        match (self.toks.get(i), self.toks.get(i + 1)) {
            (Some(a), Some(b)) => a.end == b.start,
            _ => false,
        }
    }

    /// Two punctuation bytes written together at `i`: `:=`, `=>`, `<-`.
    pub fn is_pair(&self, i: usize, first: u8, second: u8) -> bool {
        self.is_punct(i, first) && self.is_punct(i + 1, second) && self.adjacent(i)
    }

    /// The token where the group opened at `i` ends: its closer, the closer of an
    /// enclosing group, or the number of tokens. `i + 1` at least.
    pub fn mate_of(&self, i: usize) -> usize {
        let end = match self.mate.get(i) {
            Some(m) => {
                if *m != NONE {
                    *m as usize
                } else {
                    i + 1
                }
            }
            None => i + 1,
        };
        if end > i && end <= self.n() { end } else { self.n() }
    }

    /// True when the opener at `i` has a closer of its own. One that ends at the closer
    /// of an enclosing group, or at the end, has none.
    pub fn is_closed(&self, i: usize) -> bool {
        let m = self.mate_of(i);
        match self.mate.get(m) {
            Some(back) => *back as usize == i,
            None => false,
        }
    }

    /// True when a comment stands between tokens `a` and `b`: the reference's tree
    /// holds comments as nodes, so one there takes an argument's place. Between two
    /// tokens only white space and comments stand, and only a comment has a `/`.
    pub fn comment_between(&self, a: usize, b: usize) -> bool {
        let from = self.end(a) as usize;
        let to = self.start(b) as usize;
        let mut i = from;
        while i < to && i < self.src.len() {
            if self.src[i] == b'/' {
                return true;
            }
            i += 1;
        }
        false
    }

    /// The tokens `start..end` of the last argument of the group opened at `open`, a
    /// trailing comma left out. `None` for an empty group.
    pub fn last_argument(&self, open: usize) -> Option<(usize, usize)> {
        let close = self.mate_of(open);
        let mut start = open + 1;
        let mut last: Option<(usize, usize)> = None;
        let mut q = start;
        while q < close {
            if self.is_punct(q, b',') {
                if q > start {
                    last = Some((start, q));
                }
                start = q + 1;
                q += 1;
            } else if self.kind(q) == Some(Kind::Open) {
                q = self.after_group(q);
            } else {
                q += 1;
            }
        }
        if start < close {
            last = Some((start, close));
        }
        last
    }

    /// The token after the group opened at `i`.
    pub fn after_group(&self, i: usize) -> usize {
        let m = self.mate_of(i);
        if self.is_closed(i) { m + 1 } else { m }
    }

    /// The byte where the group opened at `i` ends: after its own closer, or where the
    /// enclosing group's closer starts.
    pub fn group_end(&self, i: usize) -> u32 {
        let after = self.after_group(i);
        if after == 0 {
            return self.end(i);
        }
        let m = self.mate_of(i);
        if after == m + 1 { self.end(m) } else { self.end(after - 1) }
    }

    /// The first comment recorded at or after token `tok`.
    fn first_comment_at(&self, tok: usize) -> usize {
        let mut lo = 0;
        let mut hi = self.comments.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            if (self.comments[mid].before_tok as usize) < tok {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        lo
    }

    /// True when a comment stands directly before token `tok`.
    pub fn comment_before(&self, tok: usize) -> bool {
        let first = self.first_comment_at(tok);
        match self.comments.get(first) {
            Some(comment) => comment.before_tok as usize == tok,
            None => false,
        }
    }

    /// Where the comments end that the reference grammars put inside a declaration
    /// that ends, without a `;`, before token `tok`. Both grammars insert the missing
    /// `;` with a scanner of their own, and the two scanners differ:
    ///
    /// - JavaScript (`same_line` false): a `//` comment on the declaration's last line
    ///   is inside, unless a `/* */` comment stands between it and `tok`.
    /// - TypeScript (`same_line` true): every comment on the declaration's last line
    ///   is inside.
    pub fn trailing_comment(&self, tok: usize, same_line: bool) -> Option<u32> {
        let first = self.first_comment_at(tok);
        let comment = match self.comments.get(first) {
            Some(comment) => comment,
            None => return None,
        };
        if comment.before_tok as usize != tok || comment.line_start || tok == 0 {
            return None;
        }
        let mut end = comment.end;
        let mut k = first + 1;
        if same_line {
            while let Some(next) = self.comments.get(k) {
                if next.before_tok as usize != tok || next.line_start {
                    break;
                }
                end = next.end;
                k += 1;
            }
            return Some(end);
        }
        if at(self.src, comment.start as usize + 1) != b'/' {
            return None;
        }
        while let Some(next) = self.comments.get(k) {
            if next.before_tok as usize != tok {
                break;
            }
            if at(self.src, next.start as usize + 1) == b'*' {
                return None;
            }
            k += 1;
        }
        Some(end)
    }

    /// The run of comments that stands directly before token `tok`.
    pub fn run_before(&self, out: &Out<'_>, tok: usize) -> Option<DocRun> {
        let mut run: Option<DocRun> = None;
        let mut at = self.first_comment_at(tok);
        while at < self.comments.len() && self.comments[at].before_tok as usize == tok {
            out.see_comment(&mut run, &self.comments[at]);
            at += 1;
        }
        run
    }

    /// The doc span of a declaration whose first token is `i`: the run of comments
    /// directly above it.
    pub fn doc_for(&self, out: &Out<'_>, i: usize) -> Option<(u32, u32)> {
        out.doc_span(self.run_before(out, i), self.start(i))
    }
}
