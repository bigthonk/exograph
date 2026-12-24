//! The Rust scanner: one pass over the tokens with an explicit stack of open brackets,
//! so that no nesting of blocks, calls or modules can use the call stack.
//!
//! A frame is one open `(`, `[` or `{` in code. Inside a frame the scanner follows just
//! enough of an expression to name what is called: where the current postfix chain
//! started, whether it is a plain path, `self`/a name, or one field of those, and
//! whether the last thing read was an operand. Declarations (`rust_item.rs`), types and
//! patterns (`rust_type.rs`) are read ahead from where they start; their brackets nest
//! only a little, and their recursion is limited by [`MAX_DEPTH`].
//!
//! Macro invocations are token trees: nothing inside is a declaration, and a name
//! directly followed by `(` is taken as a call, as the reference does.

use crate::model::{RefKind, SymKind};
use crate::out::{Comment, Decl, DocRun, Handler, MAX_NAME_BYTES, Out};
use crate::route::{http_method, is_client_call, is_grpc_method, normalize_route};
use crate::rust_lex::{Kind, NONE, Tok, lex};
use crate::text::{at, push_bytes, push_compact, string_literal, sub};

/// Types and patterns nested deeper than this are skipped, not read.
pub(crate) const MAX_DEPTH: u32 = 48;

/// What the postfix chain being read looks like so far.
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum Shape {
    /// `self` or one name.
    One,
    /// One field of `self` or of a name: `self.client`, `x.0`.
    Two,
    Other,
}

/// What was read last in the chain: what a `(` that follows would call.
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum Last {
    Nothing,
    /// A path; its text is the frame's `callee`.
    Path,
    /// `.name`, with the name at token `field`.
    Field,
}

/// Where a `match` body stands.
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum Arm {
    /// Not a `match` body.
    No,
    /// Before a pattern.
    Start,
    /// In a guard, before `=>`.
    Guard,
    /// In the value of an arm.
    Body,
}

pub(crate) struct Frame {
    /// The token where the group ends.
    pub close: u32,
    pub arm: Arm,
    /// The value of the arm being read started with a block, `if`, `match` or a loop,
    /// and ends with its last block, not with a comma.
    pub blocklike: bool,
    /// Leaving the frame leaves a scope.
    pub pops_scope: bool,
    /// A declaration may start here: the frame just opened, or the last token was `;`
    /// or `}`.
    pub at_start: bool,
    /// How many conditions of `if`, `while`, `match` or `for` are open: in one, a `{`
    /// opens the body and is not a struct literal.
    pub conditions: u8,
    /// One bit per open condition, innermost lowest: set when its body is a `match`
    /// body.
    pub match_bits: u32,
    /// A `const` or `static` whose `;` has not been reached: its symbol, and where it
    /// starts.
    /// Where the `if`, `while` or `match` expression being read started.
    pub chain: u32,
    /// The block that is open, or that just closed, is the body of one.
    pub body: bool,
    pub pending: u32,
    pub pending_start: u32,
    /// The chain: the token it starts at.
    pub start: u32,
    pub operand: bool,
    pub shape: Shape,
    pub last: Last,
    pub callee: String,
    /// For [`Last::Field`]: the shape of the receiver, where its text ends, the token
    /// of the name, and the token after a turbofish (0 without one).
    pub recv_shape: Shape,
    pub recv_end: u32,
    pub field: u32,
    pub turbofish_end: u32,
    /// For a `(` that is not a call: 1 before its first top-level comma, 2 after it.
    pub tuple: u8,
}

pub(crate) struct Rs<'o, 'a> {
    pub out: &'o mut Out<'a>,
    pub src: &'a [u8],
    pub toks: Vec<Tok>,
    pub mate: Vec<u32>,
    pub comments: Vec<Comment>,
    pub frames: Vec<Frame>,
    /// Reading the type of an `as` cast, where `<<` and `<=` are operators.
    pub cast: bool,
}

pub(crate) fn scan(out: &mut Out<'_>) {
    let lexed = lex(out.src);
    if lexed.broken {
        out.partial = true;
    }
    let src = out.src;
    if !out.partial {
        let mut t = 0;
        while t < lexed.toks.len() {
            let tok = &lexed.toks[t];
            let text = src.get(tok.start as usize..tok.end as usize).unwrap_or(&[]);
            // An escape the reference's grammar does not know, or a character that
            // is no token of it.
            let unknown = match tok.kind {
                Kind::Str | Kind::Char => bad_escape(text),
                Kind::Punct => {
                    let byte = text.first().copied().unwrap_or(0);
                    byte == b'~' || byte == b'`' || byte == b'\\'
                }
                _ => false,
            };
            if unknown {
                out.partial = true;
                break;
            }
            t += 1;
        }
    }
    let mut rs = Rs {
        out,
        src,
        toks: lexed.toks,
        mate: lexed.mate,
        comments: lexed.comments,
        frames: Vec::new(),
        cast: false,
    };
    rs.run();
}

/// Whether a string or character literal has an escape the reference's grammar does
/// not know: `\x` without two hex digits, `\u` without four or without `{hex}`.
fn bad_escape(text: &[u8]) -> bool {
    let mut i = 0;
    // The prefix: `b`, `c`, and `r` for a raw literal, which has no escapes.
    while i < 2 {
        let byte = text.get(i).copied().unwrap_or(0);
        if byte == b'r' {
            return false;
        }
        if byte != b'b' && byte != b'c' {
            break;
        }
        i += 1;
    }
    while i < text.len() {
        if text.get(i).copied() != Some(b'\\') {
            i += 1;
            continue;
        }
        let kind = text.get(i + 1).copied().unwrap_or(0);
        if kind == b'x' {
            if hex_run(text, i + 2) < 2 {
                return true;
            }
        } else if kind == b'u' {
            if text.get(i + 2).copied() == Some(b'{') {
                let digits = hex_run(text, i + 3);
                if digits == 0 || text.get(i + 3 + digits).copied() != Some(b'}') {
                    return true;
                }
            } else if hex_run(text, i + 2) < 4 {
                return true;
            }
        }
        i += 2;
    }
    false
}

/// How many hex digits stand at `from`.
fn hex_run(text: &[u8], from: usize) -> usize {
    let mut n = 0;
    loop {
        let digit = match text.get(from.saturating_add(n)) {
            Some(byte) => byte.is_ascii_hexdigit(),
            None => false,
        };
        if !digit {
            return n;
        }
        n += 1;
    }
}

// ---------------------------------------------------------------------------
// Tokens
// ---------------------------------------------------------------------------

impl<'o, 'a> Rs<'o, 'a> {
    pub fn n(&self) -> usize {
        self.toks.len()
    }

    pub fn kind(&self, i: usize) -> Option<Kind> {
        self.toks.get(i).map(|tok| tok.kind)
    }

    /// The byte offset where token `i` starts; the end of the source past the last.
    pub fn start(&self, i: usize) -> u32 {
        match self.toks.get(i) {
            Some(tok) => tok.start,
            None => self.src.len() as u32,
        }
    }

    /// The byte offset where token `i` ends.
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

    pub fn is_punct(&self, i: usize, byte: u8) -> bool {
        self.kind(i) == Some(Kind::Punct) && self.byte(i) == byte
    }

    pub fn is_open(&self, i: usize, byte: u8) -> bool {
        self.kind(i) == Some(Kind::Open) && self.byte(i) == byte
    }

    pub fn is_ident(&self, i: usize) -> bool {
        self.kind(i) == Some(Kind::Ident)
    }

    pub fn is_word(&self, i: usize, word: &[u8]) -> bool {
        self.is_ident(i) && self.text(i) == word
    }

    /// Token `i + 1` starts where token `i` ends.
    pub fn adjacent(&self, i: usize) -> bool {
        match (self.toks.get(i), self.toks.get(i + 1)) {
            (Some(a), Some(b)) => a.end == b.start,
            _ => false,
        }
    }

    /// Two punctuation bytes written together at `i`: `::`, `->`, `=>`, `..`.
    pub fn is_pair(&self, i: usize, first: u8, second: u8) -> bool {
        self.is_punct(i, first) && self.is_punct(i + 1, second) && self.adjacent(i)
    }

    pub fn is_path_sep(&self, i: usize) -> bool {
        self.is_pair(i, b':', b':')
    }

    pub fn is_arrow(&self, i: usize) -> bool {
        self.is_pair(i, b'-', b'>')
    }

    /// A `:` that is not half of `::`.
    pub fn is_colon(&self, i: usize) -> bool {
        self.is_punct(i, b':') && !self.is_path_sep(i) && !(i > 0 && self.is_path_sep(i - 1))
    }

    /// A `=` that is not part of `==`, `=>`, `<=`, `>=` or `!=`.
    pub fn is_assign(&self, i: usize) -> bool {
        if !self.is_punct(i, b'=') {
            return false;
        }
        let next = self.adjacent(i) && matches!(self.byte(i + 1), b'=' | b'>');
        let before = i > 0
            && self.adjacent(i - 1)
            && self.kind(i - 1) == Some(Kind::Punct)
            && matches!(self.byte(i - 1), b'=' | b'<' | b'>' | b'!');
        !next && !before
    }

    /// A `>` that closes angle brackets: not the head of `->` or `=>`.
    pub fn is_angle_close(&self, i: usize) -> bool {
        self.is_punct(i, b'>')
            && !(i > 0
                && self.adjacent(i - 1)
                && self.kind(i - 1) == Some(Kind::Punct)
                && matches!(self.byte(i - 1), b'-' | b'='))
    }

    /// True when the opener at `i` has its own closer.
    pub fn has_closer(&self, i: usize) -> bool {
        let m = self.mate_of(i);
        m < self.n() && self.mate_of(m) == i
    }

    pub fn mate_of(&self, i: usize) -> usize {
        match self.mate.get(i) {
            Some(m) if *m != NONE => *m as usize,
            _ => self.n(),
        }
    }

    /// The token after the group that opens at `i`. Always past `i`.
    pub fn after_group(&self, i: usize) -> usize {
        let m = self.mate_of(i);
        let next = if self.has_closer(i) { m + 1 } else { m };
        if next > i { next } else { i + 1 }
    }

    /// The byte offset where the group that opens at `i` ends.
    pub fn group_end(&self, i: usize) -> u32 {
        let m = self.mate_of(i);
        if self.has_closer(i) {
            self.end(m)
        } else if m > 0 {
            self.end(m - 1)
        } else {
            self.end(i)
        }
    }

    /// A name that can be a path segment: not a keyword, or one of `self`, `Self`,
    /// `super`, `crate`.
    pub fn is_seg(&self, i: usize) -> bool {
        self.is_ident(i) && !is_keyword(self.text(i))
    }
}

/// Keywords that are never a path segment.
pub(crate) fn is_keyword(word: &[u8]) -> bool {
    matches!(
        word,
        b"as"
            | b"async"
            | b"await"
            | b"break"
            | b"const"
            | b"continue"
            | b"dyn"
            | b"else"
            | b"enum"
            | b"extern"
            | b"false"
            | b"fn"
            | b"for"
            | b"if"
            | b"impl"
            | b"in"
            | b"let"
            | b"loop"
            | b"match"
            | b"mod"
            | b"move"
            | b"mut"
            | b"pub"
            | b"ref"
            | b"return"
            | b"static"
            | b"struct"
            | b"trait"
            | b"true"
            | b"type"
            | b"unsafe"
            | b"use"
            | b"where"
            | b"while"
            | b"yield"
    )
}

pub(crate) fn is_primitive(word: &[u8]) -> bool {
    matches!(
        word,
        b"u8"
            | b"i8"
            | b"u16"
            | b"i16"
            | b"u32"
            | b"i32"
            | b"u64"
            | b"i64"
            | b"u128"
            | b"i128"
            | b"isize"
            | b"usize"
            | b"f32"
            | b"f64"
            | b"bool"
            | b"str"
            | b"char"
    )
}

/// Words that are not identifiers inside a macro's tokens.
fn is_token_tree_word(word: &[u8]) -> bool {
    is_primitive(word)
        || matches!(
            word,
            b"as"
                | b"async"
                | b"await"
                | b"break"
                | b"const"
                | b"continue"
                | b"default"
                | b"enum"
                | b"fn"
                | b"for"
                | b"gen"
                | b"if"
                | b"impl"
                | b"let"
                | b"loop"
                | b"match"
                | b"mod"
                | b"pub"
                | b"return"
                | b"static"
                | b"struct"
                | b"trait"
                | b"type"
                | b"union"
                | b"unsafe"
                | b"use"
                | b"where"
                | b"while"
                | b"mut"
                | b"self"
                | b"super"
                | b"crate"
                | b"true"
                | b"false"
                | b"_"
        )
}

// ---------------------------------------------------------------------------
// Comments, attributes, literals
// ---------------------------------------------------------------------------

impl<'o, 'a> Rs<'o, 'a> {
    /// Feeds the comments that stand directly before token `tok` to a run.
    fn comments_before(&self, tok: usize, run: &mut Option<DocRun>) {
        // The first comment with `before_tok >= tok`.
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
        while lo < self.comments.len() && self.comments[lo].before_tok as usize == tok {
            self.out.see_comment(run, &self.comments[lo]);
            lo += 1;
        }
    }

    /// The doc span of a declaration whose first token is `i`: the run of comments
    /// directly above it. Attributes may stand between the comments and the
    /// declaration, and keep the run alive.
    pub fn doc_for(&self, i: usize) -> Option<(u32, u32)> {
        // Back over the outer attributes above the declaration.
        let mut first = i;
        loop {
            if first < 3 || self.kind(first - 1) != Some(Kind::Close) {
                break;
            }
            let open = match self.mate.get(first - 1) {
                Some(m) if *m != NONE => *m as usize,
                _ => break,
            };
            if open == 0 || !self.is_open(open, b'[') || !self.is_punct(open - 1, b'#') {
                break;
            }
            first = open - 1;
        }
        let mut run: Option<DocRun> = None;
        self.comments_before(first, &mut run);
        let mut p = first;
        while p < i {
            let after = self.after_group(p + 1);
            if let Some(alive) = run.as_mut() {
                alive.end_line = self.out.end_line_of(self.start(p), self.end(after - 1));
            }
            self.comments_before(after, &mut run);
            p = after;
        }
        self.out.doc_span(run, self.start(i))
    }

    /// An attribute at `i` (`#[...]` or `#![...]`): the token after it. `#[get("/x")]`
    /// declares a route.
    pub fn attribute(&mut self, i: usize) -> Option<usize> {
        if !self.is_punct(i, b'#') {
            return None;
        }
        let inner = self.is_punct(i + 1, b'!');
        let open = if inner { i + 2 } else { i + 1 };
        if !self.is_open(open, b'[') {
            return None;
        }
        if inner {
            // The arguments of an inner attribute are read as a macro's tokens are.
            let mut p = open + 1;
            while self.is_ident(p) || self.is_punct(p, b':') {
                p += 1;
            }
            if self.is_assign(p) && self.is_seg(p + 1) {
                // `#![doc = include_str!("...")]`.
                let path = self.expr_path(p + 1);
                if self.is_punct(path.after, b'!') && self.kind(path.after + 1) == Some(Kind::Open)
                {
                    let mut name = String::new();
                    name.push_str(path.name.as_str());
                    name.push('!');
                    self.out.add_ref(
                        RefKind::Call,
                        name.as_bytes(),
                        self.start(p + 1),
                        self.end(path.after.saturating_sub(1)),
                    );
                    self.token_tree(path.after + 1);
                }
            } else if self.kind(p) == Some(Kind::Open) && p < self.mate_of(open) {
                self.token_tree(p);
            }
        } else {
            self.route_attribute(open);
        }
        Some(self.after_group(open))
    }

    /// actix-web and rocket: `#[get("/path")]` on the handler that follows.
    fn route_attribute(&mut self, open: usize) {
        let mut p = open + 1;
        if self.is_path_sep(p) {
            p += 2;
        }
        let last;
        loop {
            if !self.is_ident(p) {
                return;
            }
            if self.is_path_sep(p + 1) {
                p += 3;
            } else {
                last = p;
                break;
            }
        }
        if http_method(self.text(last)).is_none() || !self.is_open(last + 1, b'(') {
            return;
        }
        let literal = last + 2;
        if self.kind(literal) != Some(Kind::Str) {
            return;
        }
        if let Some(path) = string_literal(self.text(literal))
            && path.as_bytes().first() == Some(&b'/')
        {
            self.add_route(path.as_bytes(), literal);
            let method = http_method(self.text(last));
            self.out
                .add_route(path.as_bytes(), method, self.start(literal), Handler::Next);
        }
    }

    /// True when a comment stands between tokens `a` and `b`: the reference's tree
    /// holds comments as nodes, so one there takes an argument's place. Between two
    /// tokens only white space and comments stand, and only a comment has a `/`.
    fn comment_between(&self, a: usize, b: usize) -> bool {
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

    /// The end of the argument that starts at `p` inside the group that closes at
    /// `close`: the next `,` at its own level, or `close`.
    fn argument_end(&self, p: usize, close: usize) -> usize {
        let mut q = p;
        while q < close && !self.is_punct(q, b',') {
            q = if self.kind(q) == Some(Kind::Open) {
                self.after_group(q)
            } else {
                q + 1
            };
        }
        if q > close { close } else { q }
    }

    /// The last name of a path that is all of `p..end` (`h`, `a::b::h`, `::h`).
    fn whole_path_last(&self, p: usize, end: usize) -> Option<&'a [u8]> {
        let mut q = p;
        if self.is_path_sep(q) {
            q += 2;
        }
        loop {
            if q >= end || !self.is_ident(q) {
                return None;
            }
            if q + 1 == end {
                return Some(self.text(q));
            }
            if self.is_path_sep(q + 1) {
                q += 3;
            } else {
                return None;
            }
        }
    }

    /// The methods and handlers of `get(show).post(create)` (tokens `p..end`), in the
    /// order written: from the outermost call inwards while each callee is a call
    /// itself, as the reference walks the tree, at most eight.
    fn routing_methods(&self, p: usize, end: usize) -> Vec<(&'static str, Option<&'a [u8]>)> {
        // The calls of the chain from the right: (callee name token, `(` token).
        let mut found: Vec<(&'static str, Option<&'a [u8]>)> = Vec::new();
        let mut close = end;
        let mut steps = 0;
        while steps < 8 && close > p {
            steps += 1;
            let last = close - 1;
            if self.kind(last) != Some(Kind::Close) {
                break;
            }
            let open = match self.mate.get(last) {
                Some(m) if (*m as usize) < last && (*m as usize) >= p => *m as usize,
                _ => break,
            };
            if !self.is_open(open, b'(') || open == p {
                break;
            }
            let args_close = last;
            let first_end = self.argument_end(open + 1, args_close);
            let handler = if first_end > open + 1 && !self.comment_between(open, open + 1) {
                self.whole_path_last(open + 1, first_end)
            } else {
                None
            };
            let callee = open - 1;
            if !self.is_ident(callee) {
                break;
            }
            if callee > p && self.is_punct(callee - 1, b'.') {
                if let Some(method) = http_method(self.text(callee)) {
                    found.push((method, handler));
                }
                close = callee - 1;
                continue;
            }
            // The innermost call: its callee must be the whole path from `p`.
            if self.whole_path_last(p, open).is_some()
                && let Some(method) = http_method(self.text(callee))
            {
                found.push((method, handler));
            }
            break;
        }
        found.reverse();
        found
    }

    /// A `route` reference for the literal at token `literal`, as written.
    fn add_route(&mut self, path: &[u8], literal: usize) {
        let Some(name) = normalize_route(path) else {
            return;
        };
        if name.len() > MAX_NAME_BYTES || path.len() > MAX_NAME_BYTES {
            return;
        }
        self.out
            .add_ref(RefKind::Route, path, self.start(literal), self.end(literal));
    }

    /// A string that is a full gRPC method name is a call of that service wherever it
    /// stands.
    pub fn see_string(&mut self, i: usize) {
        let text = self.text(i);
        if text.len() < 8 || text.len() > MAX_NAME_BYTES {
            return;
        }
        if let Some(literal) = string_literal(text)
            && is_grpc_method(literal.as_bytes())
        {
            self.out.add_ref(
                RefKind::ClientUrl,
                literal.as_bytes(),
                self.start(i),
                self.end(i),
            );
        }
    }

    /// The tokens of a macro invocation, from the opener at `open` to its end. A name
    /// directly followed by `(` is taken as a call: `total(&c, 3)` in
    /// `println!("{}", total(&c, 3))`.
    pub fn token_tree(&mut self, open: usize) {
        let close = self.mate_of(open);
        let mut j = open + 1;
        while j < close {
            match self.kind(j) {
                Some(Kind::Str) => self.see_string(j),
                Some(Kind::Ident)
                    if self.is_open(j + 1, b'(')
                        && self.adjacent(j)
                        && !is_token_tree_word(self.text(j)) =>
                {
                    self.token_tree_call(j);
                }
                _ => {}
            }
            j += 1;
        }
    }

    fn is_token_tree_ident(&self, i: usize) -> bool {
        if !self.is_ident(i) {
            return false;
        }
        let word = self.text(i);
        matches!(word, b"crate" | b"self" | b"super") || !is_token_tree_word(word)
    }

    fn token_tree_call(&mut self, j: usize) {
        // `a::b(` reads backwards as a name, `::`, a name.
        let mut first = j;
        while first >= 3
            && self.is_path_sep(first - 2)
            && !(first >= 4 && self.is_punct(first - 3, b':') && self.adjacent(first - 3))
            && self.is_token_tree_ident(first - 3)
        {
            first -= 3;
        }
        let mut name = String::new();
        if first == j && j >= 1 && self.is_lone_dot(j - 1) {
            if j >= 2 && self.is_word(j - 2, b"self") {
                name.push_str("self");
            }
            name.push('.');
        }
        let mut k = first;
        while k <= j {
            if k > first {
                name.push_str("::");
            }
            push_bytes(&mut name, self.text(k));
            k += 3;
        }
        self.out
            .add_ref(RefKind::Call, name.as_bytes(), self.start(j), self.end(j));
    }

    /// A `.` that is not part of `..`.
    fn is_lone_dot(&self, i: usize) -> bool {
        self.is_punct(i, b'.')
            && !(i >= 1 && self.is_punct(i - 1, b'.') && self.adjacent(i - 1))
            && !(self.is_punct(i + 1, b'.') && self.adjacent(i))
    }

    /// Calls in a stretch of tokens that is an expression nobody else reads (an array
    /// length, a discriminant): a path directly before `(`.
    pub fn simple_calls(&mut self, from: usize, to: usize) {
        let mut j = from;
        while j < to && j < self.n() {
            if self.kind(j) == Some(Kind::Str) {
                self.see_string(j);
            }
            if !self.is_seg(j) {
                j += 1;
                continue;
            }
            let macro_call = self.is_punct(j + 1, b'!') && self.kind(j + 2) == Some(Kind::Open);
            let turbofish_next = self.is_path_sep(j + 1) && self.is_punct(j + 3, b'<');
            if !macro_call && !turbofish_next && !self.is_open(j + 1, b'(') {
                j += 1;
                continue;
            }
            // The path that ends at `j`: walked once, for a call.
            let mut first = j;
            while first >= 3
                && first - 3 >= from
                && self.is_path_sep(first - 2)
                && self.is_seg(first - 3)
            {
                first -= 3;
            }
            let mut name = String::new();
            let mut k = first;
            while k <= j {
                if k > first {
                    name.push_str("::");
                }
                push_bytes(&mut name, self.text(k));
                k += 3;
            }
            if macro_call {
                name.push('!');
                self.out.add_ref(
                    RefKind::Call,
                    name.as_bytes(),
                    self.start(first),
                    self.end(j),
                );
                self.token_tree(j + 2);
                j = self.after_group(j + 2);
                continue;
            }
            let mut open = j + 1;
            let mut end = self.end(j);
            let mut turbofish = false;
            if turbofish_next {
                open = self.generic_args(j + 3, 0);
                end = self.end(open.saturating_sub(1));
                turbofish = true;
            }
            if !self.is_open(open, b'(') {
                j = if open > j + 1 { open } else { j + 1 };
                continue;
            }
            let mut start = self.start(first);
            if first == j && first > from && self.is_lone_dot(first - 1) {
                // A method: of a plain name, or of anything else.
                let recv = first - 1;
                let plain = recv > from
                    && self.is_ident(recv - 1)
                    && !(recv - 1 > from
                        && (self.is_punct(recv - 2, b'.') || self.is_punct(recv - 2, b':')));
                let mut method = String::new();
                if plain {
                    push_bytes(&mut method, self.text(recv - 1));
                    start = self.start(recv - 1);
                } else if turbofish {
                    start = self.start(from);
                }
                method.push('.');
                method.push_str(name.as_str());
                name = method;
            }
            self.out.add_ref(RefKind::Call, name.as_bytes(), start, end);
            j = open;
        }
    }
}

// ---------------------------------------------------------------------------
// Frames
// ---------------------------------------------------------------------------

impl<'o, 'a> Rs<'o, 'a> {
    /// Opens a frame for the group whose opener is token `open`.
    pub fn push_frame(&mut self, open: usize, arm: Arm, pops_scope: bool) {
        let close = if open < self.n() {
            self.mate_of(open) as u32
        } else {
            self.n() as u32
        };
        self.frames.push(Frame {
            close,
            arm,
            blocklike: false,
            pops_scope,
            at_start: self.byte(open) == b'{' || open >= self.n(),
            conditions: 0,
            match_bits: 0,
            chain: NONE,
            body: false,
            pending: NONE,
            pending_start: 0,
            start: open as u32,
            operand: false,
            shape: Shape::Other,
            last: Last::Nothing,
            callee: String::new(),
            recv_shape: Shape::Other,
            recv_end: 0,
            field: 0,
            turbofish_end: 0,
            tuple: 0,
        });
    }

    fn pop_frame(&mut self) {
        if let Some(frame) = self.frames.pop() {
            if frame.pops_scope {
                self.out.pop_scope();
            }
            if frame.pending != NONE {
                // A `const` without its `;`.
                self.out.partial = true;
            }
        }
    }

    pub fn top(&mut self) -> &mut Frame {
        if self.frames.is_empty() {
            let n = self.n();
            self.push_frame(n, Arm::No, false);
        }
        let last = self.frames.len() - 1;
        &mut self.frames[last]
    }

    /// Nothing has been read of an expression: after `;`, a declaration or an operator.
    pub fn reset_chain(&mut self) {
        let top = self.top();
        top.operand = false;
        top.shape = Shape::Other;
        top.last = Last::Nothing;
    }

    /// An operand that is not a path was read, starting at token `i`.
    fn operand_at(&mut self, i: usize) {
        let top = self.top();
        top.start = i as u32;
        top.operand = true;
        top.shape = Shape::Other;
        top.last = Last::Nothing;
        top.at_start = false;
    }

    fn operator(&mut self) {
        let top = self.top();
        top.operand = false;
        top.last = Last::Nothing;
        top.at_start = false;
    }

    fn run(&mut self) {
        let n = self.n();
        self.push_frame(n, Arm::No, false);
        let mut i = 0;
        while i < n {
            let next = self.step(i);
            // Every step moves forward.
            i = if next > i { next } else { i + 1 };
        }
        while !self.frames.is_empty() {
            self.pop_frame();
        }
    }

    fn step(&mut self, i: usize) -> usize {
        // Leave the groups that end here, or that a declaration read past.
        let mut closed = false;
        while self.frames.len() > 1 {
            let close = self.top().close as usize;
            if close > i {
                break;
            }
            if close == i {
                closed = true;
            }
            self.pop_frame();
        }
        if closed {
            return self.after_close(i);
        }
        if self.top().arm == Arm::Start {
            return self.arm_pattern(i);
        }
        match self.kind(i) {
            Some(Kind::Ident) => self.code_ident(i),
            Some(Kind::Str) => {
                self.see_string(i);
                self.operand_at(i);
                i + 1
            }
            Some(Kind::Num) | Some(Kind::Char) => {
                self.operand_at(i);
                i + 1
            }
            Some(Kind::Lifetime) => i + 1,
            Some(Kind::Open) => self.code_open(i),
            Some(Kind::Close) => {
                // A closer that closes nothing.
                if self.byte(i) == b'}' {
                    self.top().at_start = true;
                }
                i + 1
            }
            Some(Kind::Punct) => self.code_punct(i),
            None => i + 1,
        }
    }

    /// The closer at `i` ended a group; the frame around it goes on.
    fn after_close(&mut self, i: usize) -> usize {
        let brace = self.byte(i) == b'}';
        let continues = self.is_punct(i + 1, b'.') || self.is_punct(i + 1, b'?');
        let next_is_else = self.is_word(i + 1, b"else");
        let top = self.top();
        top.shape = Shape::Other;
        top.last = Last::Nothing;
        if brace {
            top.at_start = true;
            // What follows a block is an operator when it can be one.
            top.operand = true;
            if top.body && top.chain != NONE {
                // The whole `if` or `match` is the operand.
                top.start = top.chain;
            }
            if top.arm == Arm::Body && top.blocklike && !next_is_else {
                if continues {
                    top.blocklike = false;
                } else {
                    top.arm = Arm::Start;
                }
            }
        } else {
            top.at_start = false;
            top.operand = true;
        }
        i + 1
    }

    fn code_open(&mut self, i: usize) -> usize {
        let byte = self.byte(i);
        let operand = self.top().operand;
        if byte == b'(' && operand {
            self.call(i);
        }
        let mut arm = Arm::No;
        let mut body = false;
        if byte == b'{' {
            let after_else = i >= 1 && self.is_word(i - 1, b"else");
            let top = self.top();
            // `if { a } != b {`: a block where the condition's operand is due is the
            // operand, not the body.
            let in_condition = top.conditions > 0 && top.operand;
            body = (in_condition || after_else) && top.chain != NONE;
            if in_condition {
                top.conditions -= 1;
                if top.match_bits & 1 == 1 {
                    arm = Arm::Start;
                }
                top.match_bits >>= 1;
            }
        }
        if !operand || byte == b'{' {
            self.top().start = i as u32;
        }
        self.top().body = body;
        self.top().at_start = false;
        self.push_frame(i, arm, false);
        if byte == b'(' && !operand {
            self.top().tuple = 1;
        }
        i + 1
    }

    fn code_punct(&mut self, i: usize) -> usize {
        match self.byte(i) {
            b'.' => self.dot(i),
            b'?' => {
                let top = self.top();
                top.shape = Shape::Other;
                top.last = Last::Nothing;
                i + 1
            }
            b'#' => {
                if self.top().tuple == 2 && self.is_open(i + 1, b'[') {
                    // An attribute on a later element of a tuple is an error in the
                    // reference's grammar.
                    self.out.partial = true;
                }
                match self.attribute(i) {
                    Some(after) => after,
                    None => i + 1,
                }
            }
            b'|' => {
                if self.top().operand {
                    // `|` or `||` between operands.
                    self.operator();
                    if self.is_pair(i, b'|', b'|') {
                        i + 2
                    } else {
                        i + 1
                    }
                } else {
                    self.closure(i)
                }
            }
            b'<' => {
                if self.top().operand && !self.top().at_start {
                    // `<`, `<<` or `<=` between operands.
                    self.operator();
                    if self.is_pair(i, b'<', b'<') {
                        i + 2
                    } else {
                        i + 1
                    }
                } else {
                    self.qualified_path(i)
                }
            }
            b';' => {
                self.finish_pending(i);
                self.reset_chain();
                let top = self.top();
                top.at_start = true;
                top.conditions = 0;
                top.match_bits = 0;
                i + 1
            }
            b',' => {
                self.operator();
                let top = self.top();
                if top.tuple == 1 {
                    top.tuple = 2;
                }
                if top.arm == Arm::Body || top.arm == Arm::Guard {
                    top.arm = Arm::Start;
                }
                i + 1
            }
            b'=' => {
                self.operator();
                if self.is_pair(i, b'=', b'>') && self.top().arm == Arm::Guard {
                    return self.arm_body(i + 2);
                }
                i + 1
            }
            b':' => {
                if self.is_path_sep(i)
                    && (!self.top().operand || self.top().at_start)
                    && self.is_seg(i + 2)
                {
                    return self.code_path(i);
                }
                self.operator();
                i + 1
            }
            _ => {
                self.operator();
                i + 1
            }
        }
    }

    /// A condition of `if`, `while`, `for` or `match` starts: its body opens at the
    /// next `{` of this frame.
    fn condition(&mut self, is_match: bool) {
        let top = self.top();
        if top.conditions < 32 {
            top.conditions += 1;
            top.match_bits = (top.match_bits << 1) | (is_match as u32);
        }
    }

    /// The `;` of a `const` or `static` was reached: its symbol ends here.
    fn finish_pending(&mut self, semi: usize) {
        let end = self.end(semi);
        let top = self.top();
        if top.pending == NONE {
            return;
        }
        let id = top.pending;
        let start = top.pending_start;
        top.pending = NONE;
        self.out.set_end(id, end);
        self.out.set_signature(id, start, end);
    }

    fn dot(&mut self, i: usize) -> usize {
        if !self.top().operand || self.is_punct(i + 1, b'.') {
            self.operator();
            return i + 1;
        }
        let recv_end = self.end(i.saturating_sub(1));
        let recv_shape = self.top().shape;
        match self.kind(i + 1) {
            Some(Kind::Ident) => {
                if self.text(i + 1) == b"await" {
                    let top = self.top();
                    top.shape = Shape::Other;
                    top.last = Last::Nothing;
                    return i + 2;
                }
                let mut after = i + 2;
                let mut turbofish_end = 0;
                if self.is_path_sep(after) && self.is_punct(after + 2, b'<') {
                    after = self.generic_args(after + 2, 0);
                    turbofish_end = after;
                }
                let top = self.top();
                top.last = Last::Field;
                top.recv_shape = recv_shape;
                top.recv_end = recv_end;
                top.field = i as u32 + 1;
                top.turbofish_end = turbofish_end as u32;
                top.shape = if recv_shape == Shape::One && turbofish_end == 0 {
                    Shape::Two
                } else {
                    Shape::Other
                };
                after
            }
            Some(Kind::Num) => {
                // A tuple index counts as a field.
                let top = self.top();
                top.last = Last::Field;
                top.recv_shape = recv_shape;
                top.recv_end = recv_end;
                top.field = i as u32 + 1;
                top.turbofish_end = 0;
                top.shape = if recv_shape == Shape::One {
                    Shape::Two
                } else {
                    Shape::Other
                };
                i + 2
            }
            _ => i + 1,
        }
    }

    /// A `(` after an operand is a call. The reference is the callee as written when
    /// it is a plain path or a method of `self`, a name, or one field of those; `.name`
    /// for a method of anything else.
    fn call(&mut self, open: usize) {
        let before = self.end(open.saturating_sub(1));
        let (last, chain_start, recv_shape, recv_end, field, turbofish_end) = {
            let top = self.top();
            (
                top.last,
                top.start as usize,
                top.recv_shape,
                top.recv_end,
                top.field as usize,
                top.turbofish_end,
            )
        };
        let mut name = String::new();
        let (start, end) = match last {
            Last::Nothing => return,
            Last::Path => {
                name.push_str(self.top().callee.as_str());
                if matches!(name.as_bytes(), b"self" | b"crate" | b"super") {
                    // Not a name that can be called.
                    return;
                }
                (self.start(chain_start), before)
            }
            Last::Field => {
                let plain = recv_shape == Shape::One || recv_shape == Shape::Two;
                if plain {
                    push_compact(&mut name, self.out.text(self.start(chain_start), recv_end));
                }
                name.push('.');
                push_bytes(&mut name, self.text(field));
                if plain || turbofish_end != 0 {
                    (self.start(chain_start), before)
                } else {
                    (self.start(field), self.end(field))
                }
            }
        };
        if name.is_empty() {
            return;
        }
        self.out.add_ref(RefKind::Call, name.as_bytes(), start, end);
        self.first_argument(open, name.as_bytes());
    }

    /// A string as the first argument makes a call a route registration
    /// (`.route("/path", get(handler))`) or an HTTP client call.
    fn first_argument(&mut self, open: usize, name: &[u8]) {
        let first = open + 1;
        if self.kind(first) != Some(Kind::Str) || self.comment_between(open, first) {
            return;
        }
        let close = self.mate_of(open);
        let comma = self.is_punct(first + 1, b',');
        if !comma && first + 1 != close {
            return;
        }
        let Some(literal) = string_literal(self.text(first)) else {
            return;
        };
        let mut last = name.len();
        while last > 0 && name[last - 1] != b'.' && name[last - 1] != b':' {
            last -= 1;
        }
        let is_route = sub(name, last, name.len()) == b"route";
        let two_arguments = comma && first + 2 < close;
        if is_route && literal.as_bytes().first() == Some(&b'/') && two_arguments {
            self.add_route(literal.as_bytes(), first);
            // axum: `.route("/path", get(handler).post(other))`.
            let second_end = self.argument_end(first + 2, close);
            // A comment before the second argument is the reference's second argument.
            let methods = if self.comment_between(first, first + 2) {
                Vec::new()
            } else {
                self.routing_methods(first + 2, second_end)
            };
            let start = self.start(first);
            if methods.is_empty() {
                self.out
                    .add_route(literal.as_bytes(), None, start, Handler::None);
            }
            for (method, handler) in methods {
                let handler = match handler {
                    Some(name) => Handler::Named(name),
                    None => Handler::None,
                };
                self.out
                    .add_route(literal.as_bytes(), Some(method), start, handler);
            }
        } else if is_client_call(name, literal.as_bytes()) {
            self.out.add_ref(
                RefKind::ClientUrl,
                literal.as_bytes(),
                self.start(first),
                self.end(first),
            );
        }
    }

    fn code_ident(&mut self, i: usize) -> usize {
        if self.top().at_start {
            let frame = self.frames.len() - 1;
            if let Some(next) = self.item(i) {
                // The frame the declaration stands in; its body may have opened another.
                if let Some(parent) = self.frames.get_mut(frame) {
                    parent.at_start = true;
                    parent.operand = false;
                    parent.last = Last::Nothing;
                }
                return next;
            }
        }
        let word = self.text(i);
        if word == b"let" {
            let mut p = self.pattern(i + 1, 0, false);
            if self.is_colon(p) {
                p = self.type_at(p + 1, 0, true);
            }
            self.operator();
            return p;
        }
        if word == b"for" && !self.is_punct(i + 1, b'<') {
            let mut p = self.pattern(i + 1, 0, false);
            if self.is_word(p, b"in") {
                p += 1;
            }
            self.operator();
            self.condition(false);
            return p;
        }
        if word == b"if" || word == b"while" || word == b"match" {
            let after_else = i >= 1 && self.is_word(i - 1, b"else");
            self.operator();
            let top = self.top();
            if top.conditions == 0 && !after_else {
                top.chain = i as u32;
            }
            self.condition(word == b"match");
            return i + 1;
        }
        if word == b"as" {
            self.cast = true;
            let p = self.type_at(i + 1, 0, false);
            self.cast = false;
            let top = self.top();
            top.operand = true;
            top.shape = Shape::Other;
            top.last = Last::Nothing;
            return p;
        }
        if word == b"true" || word == b"false" {
            self.operand_at(i);
            return i + 1;
        }
        if word == b"try" && self.is_punct(i + 1, b'!') && self.kind(i + 2) == Some(Kind::Open) {
            // The reference's grammar knows `try` as a keyword only: `try!` is an error
            // it steps over, and the group after it is read as an expression.
            self.out.partial = true;
            return i + 2;
        }
        if word == b"macro_rules"
            && self.is_punct(i + 1, b'!')
            && self.is_ident(i + 2)
            && self.kind(i + 3) == Some(Kind::Open)
        {
            return self.macro_definition(i);
        }
        if is_keyword(word) {
            self.operator();
            if matches!(word, b"unsafe" | b"async" | b"const" | b"move")
                && self.is_open(i + 1, b'{')
            {
                // A block that is an operand, also in the condition of an `if` or `match`.
                self.top().start = i as u32;
                self.push_frame(i + 1, Arm::No, false);
                return i + 2;
            }
            return i + 1;
        }
        self.code_path(i)
    }

    /// `macro_rules! name { ... }`: a symbol, and nothing inside is code.
    fn macro_definition(&mut self, i: usize) -> usize {
        let open = i + 3;
        let mut after = self.after_group(open);
        let mut end = self.group_end(open);
        if self.byte(open) != b'{' && self.is_punct(after, b';') {
            end = self.end(after);
            after += 1;
        }
        // In a definition the reference's grammar wants a name directly after `$`, or
        // a `(`; anything else is an error.
        let mut j = open + 1;
        while j < after && j < self.n() {
            if self.is_punct(j, b'$')
                && !self.is_open(j + 1, b'(')
                && !(self.is_ident(j + 1) && self.adjacent(j))
            {
                self.out.partial = true;
                break;
            }
            j += 1;
        }
        let doc = self.doc_for(i);
        self.out.add_sym(Decl {
            kind: SymKind::Macro,
            name: self.text(i + 2),
            start: self.start(i),
            end,
            sig_start: self.start(i),
            sig_end: end,
            doc,
            scope: None,
        });
        self.reset_chain();
        self.top().at_start = true;
        after
    }

    /// A path in an expression: a macro invocation, a struct literal, or an operand
    /// that a `(` may call.
    fn code_path(&mut self, i: usize) -> usize {
        let mark = self.out.refs.len();
        let path = self.expr_path(i);
        let after = path.after;
        if self.is_punct(after, b'!') && self.kind(after + 1) == Some(Kind::Open) {
            let mut name = String::new();
            name.push_str(path.name.as_str());
            name.push('!');
            self.out.add_ref(
                RefKind::Call,
                name.as_bytes(),
                self.start(i),
                self.end(after.saturating_sub(1)),
            );
            self.token_tree(after + 1);
            let next = self.after_group(after + 1);
            // `quote! { .. }.into()` goes on; any other `name! { .. }` ends a statement.
            let brace = self.byte(after + 1) == b'{'
                && !self.is_lone_dot(next)
                && !self.is_punct(next, b'?');
            self.operand_at(i);
            let top = self.top();
            top.at_start = brace;
            top.operand = !brace;
            return self.after_group(after + 1);
        }
        if self.is_open(after, b'{') && self.top().conditions == 0 {
            // A struct literal names its type; the reference's grammar has no name for
            // one written with a turbofish.
            let mid = path.generics && path.after == path.last + 1;
            if mid {
                // `A::<T>::B { .. }`: the arguments are not read.
                self.forget_refs(mark);
            }
            if path.generics && !mid && (path.segments > 1 || path.leading) {
                // `a::B::<T> { .. }`: the reference's grammar gives the path no name.
            } else if path.segments == 1 && !path.leading {
                if self.text(path.last) != b"Self" {
                    self.out.add_ref(
                        RefKind::Type,
                        self.text(path.last),
                        self.start(path.last),
                        self.end(path.last),
                    );
                }
            } else {
                self.out.add_ref(
                    RefKind::Type,
                    path.name.as_bytes(),
                    self.start(i),
                    self.end(path.last),
                );
            }
            self.operand_at(i);
            self.push_frame(after, Arm::No, false);
            return after + 1;
        }
        let top = self.top();
        top.start = i as u32;
        top.operand = true;
        top.at_start = false;
        top.last = Last::Path;
        top.shape = if path.simple {
            Shape::One
        } else {
            Shape::Other
        };
        top.callee = path.name;
        after
    }

    /// `<T as Trait>::name` at the start of an operand: the types are references, the
    /// call is not.
    fn qualified_path(&mut self, i: usize) -> usize {
        let mut p = self.type_at(i + 1, 0, true);
        if self.is_word(p, b"as") {
            p = self.type_at(p + 1, 0, true);
        }
        if self.is_angle_close(p) {
            p += 1;
        }
        loop {
            if self.is_path_sep(p) && self.is_punct(p + 2, b'<') {
                p = self.generic_args(p + 2, 0);
            } else if self.is_path_sep(p) && self.is_seg(p + 2) {
                p += 3;
            } else {
                break;
            }
        }
        self.operand_at(i);
        p
    }

    /// A closure's parameters, from the `|` at `i`, and its return type.
    fn closure(&mut self, i: usize) -> usize {
        let mut p = i + 1;
        if !(self.is_punct(i + 1, b'|') && self.adjacent(i)) {
            loop {
                if p >= self.n() {
                    break;
                }
                if self.is_punct(p, b'|') {
                    break;
                }
                if self.is_punct(p, b',') {
                    p += 1;
                    continue;
                }
                if let Some(after) = self.attribute(p) {
                    p = after;
                    continue;
                }
                let mut q = self.pattern(p, 0, true);
                if self.is_colon(q) {
                    q = self.type_at(q + 1, 0, true);
                }
                if q == p {
                    // Not a parameter: this was not a closure.
                    break;
                }
                p = q;
            }
        }
        if self.is_punct(p, b'|') {
            p += 1;
        }
        if self.is_arrow(p) {
            p = self.type_at(p + 2, 0, false);
        }
        self.operator();
        p
    }

    /// The pattern of a `match` arm, from token `i`.
    fn arm_pattern(&mut self, i: usize) -> usize {
        if let Some(after) = self.attribute(i) {
            return after;
        }
        if self.is_punct(i, b',') {
            return i + 1;
        }
        let p = self.pattern(i, 0, false);
        if self.is_pair(p, b'=', b'>') {
            return self.arm_body(p + 2);
        }
        if self.is_word(p, b"if") {
            self.reset_chain();
            self.top().arm = Arm::Guard;
            return p + 1;
        }
        if p > i {
            return p;
        }
        // Not a pattern: skip what stands here.
        if self.kind(i) == Some(Kind::Open) {
            return self.after_group(i);
        }
        i + 1
    }

    /// The value of a `match` arm starts at token `i`.
    fn arm_body(&mut self, i: usize) -> usize {
        let blocklike = self.is_open(i, b'{')
            || self.kind(i) == Some(Kind::Lifetime)
            || (self.is_ident(i)
                && matches!(
                    self.text(i),
                    b"if" | b"match" | b"loop" | b"while" | b"for" | b"unsafe"
                ));
        self.reset_chain();
        let top = self.top();
        top.arm = Arm::Body;
        top.at_start = false;
        top.blocklike = blocklike;
        top.conditions = 0;
        top.match_bits = 0;
        i
    }
}
