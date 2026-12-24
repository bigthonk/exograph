//! The C# scanner: tokens to symbols and references, as the reference's
//! `lang_csharp.rs` gives them.
//!
//! Built like the Java scanner: one loop over the tokens with a stack of frames, a
//! look ahead where a member or a statement may start, and ranges of tokens (types
//! and declared names) that the look ahead has read and the loop steps over.
//!
//! The reference stores a `type` row for a name in a type position of its grammar: a
//! declared type, a return type, a cast, a base, a type argument, the element of an
//! array or of a nullable type. A lone name after `is` or `as` is none of these, and
//! gives no row; [`Mode`] says which kind of position a type is read in.

use crate::brace::{Kind, Toks};
use crate::cs_lex::{is_keyword, is_predefined, lex};
use crate::model::{RefKind, SymKind};
use crate::out::{Decl, MAX_NAME_BYTES, Out, ScopeKind};
use crate::route::{is_client_call, is_grpc_method};
use crate::text::{push_bytes, push_compact, string_literal};

/// Types nest at most this deep in the type reader.
const MAX_DEPTH: u32 = 40;

/// No token.
const NO: u32 = u32::MAX;

pub(crate) fn scan(out: &mut Out<'_>) {
    let (lexed, directives) = lex(out.src);
    if lexed.broken {
        out.partial = true;
    }
    let src = out.src;
    let mut cs = Cs {
        out,
        t: Toks::new(src, lexed),
        frames: Vec::new(),
        ends: Vec::new(),
        bodies: Vec::new(),
        skips: Vec::new(),
        skip_at: 0,
        head: (NO, Head::None),
        call_open: NO,
        cast_depth: NO,
        directives,
    };
    cs.run();
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum FrameKind {
    /// The file or the body of a namespace: declarations and statements.
    File,
    /// The body of a class, struct, interface or record.
    Class,
    /// The body of an enum.
    Enum,
    /// Statements, or the accessors of a property.
    Block,
    /// Parentheses, square brackets, an initialiser or a pattern.
    Group,
}

/// What the parentheses after a keyword hold.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Head {
    None,
    /// `if (..)`, `while (..)`, `lock (..)`, `switch (..)`: a statement follows.
    Control,
    /// `for`, `using`, `fixed`: may start with a declaration.
    Declares,
    /// `foreach`: starts with a declaration.
    Each,
    /// `catch (..)`: a type and perhaps a name.
    Catch,
}

/// How a type is read.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Mode {
    /// No rows.
    Quiet,
    /// A type position: every name is a row.
    Full,
    /// After `is` or `as`: a lone name is no row; the element of an array or of a
    /// nullable type is, and so are type arguments.
    Inner,
}

#[derive(Clone, Copy)]
struct Frame {
    close: u32,
    /// The group has a closer of its own at `close`.
    own: bool,
    kind: FrameKind,
    /// A member, a statement or a pattern may start here.
    at_start: bool,
    /// `?` seen whose `:` has not come.
    ternary: u32,
    head: Head,
    /// After `case`, before its `:`.
    in_case: bool,
    /// A pattern, or the arms of a `switch` expression: each part may name a type.
    pattern: bool,
    /// The arms of a `switch` expression.
    arms: bool,
    /// In the arms: after `when` or `=>`, where values stand, not patterns.
    value: bool,
    /// An argument list or a tuple: `Type name` in it declares a variable.
    args: bool,
    /// A query is being read: `from x in ..`.
    query: bool,
    /// A block that is a statement, or the body of a declaration: a statement or a
    /// member may start after it.
    statement: bool,
}

/// What a type is, as [`Cs::core`] reads it.
#[derive(Clone, Copy)]
struct Core {
    first: usize,
    /// The token after the name and its type arguments.
    end: usize,
    /// More than one name: `A.B`, `global::A`.
    qualified: bool,
    /// The `<` of the type arguments of a name that is not qualified, or `NO`.
    args: u32,
    predefined: bool,
}

struct Cs<'o, 'a> {
    out: &'o mut Out<'a>,
    t: Toks<'a>,
    frames: Vec<Frame>,
    /// The scopes that are open: the token each ends before.
    ends: Vec<u32>,
    /// Braces and parentheses whose meaning was decided before they were reached.
    bodies: Vec<(u32, Frame)>,
    /// Token ranges the loop steps over. Ascending.
    skips: Vec<(u32, u32)>,
    skip_at: usize,
    /// The `(` that follows a control keyword, and which.
    head: (u32, Head),
    /// The `(` of the arguments of the call just read.
    call_open: u32,
    /// How many frames were open at the cast just read, while what it is applied to
    /// is read: names, calls and `new`.
    cast_depth: u32,
    /// Where each preprocessor line starts.
    directives: Vec<(u32, u8)>,
}

impl<'o, 'a> Cs<'o, 'a> {
    fn run(&mut self) {
        let n = self.t.n();
        self.frames.push(Frame {
            close: n as u32,
            own: false,
            kind: FrameKind::File,
            at_start: true,
            ternary: 0,
            head: Head::None,
            in_case: false,
            pattern: false,
            arms: false,
            value: false,
            args: false,
            query: false,
            statement: false,
        });
        let mut i = 0;
        // Each turn moves forward or clears `at_start`, so the loop ends.
        let mut stalled = 0u32;
        while i < n {
            self.end_scopes(i);
            if let Some(to) = self.skip_from(i) {
                i = to;
                stalled = 0;
                continue;
            }
            if self.close_frames(i) {
                i += 1;
                stalled = 0;
                continue;
            }
            let next = self.step(i);
            if next > i {
                i = next;
                stalled = 0;
            } else {
                stalled += 1;
                if stalled > 2 {
                    i += 1;
                    stalled = 0;
                }
            }
        }
        while !self.ends.is_empty() {
            self.ends.pop();
            self.out.pop_scope();
        }
    }

    /// Where the name of the preprocessor line at `offset` ends: `#endif`.
    fn directive_end(&self, offset: u32) -> u32 {
        let src = self.out.src;
        let mut e = offset as usize + 1;
        while crate::text::at(src, e) == b' ' || crate::text::at(src, e) == b'\t' {
            e += 1;
        }
        while crate::text::is_name_byte(crate::text::at(src, e)) {
            e += 1;
        }
        e as u32
    }

    /// The token after the attribute lists that start at `p`.
    fn after_attributes(&self, p: usize) -> usize {
        let mut p = p;
        while self.t.is_open(p, b'[') && self.t.is_closed(p) {
            p = self.t.mate_of(p) + 1;
        }
        p
    }

    /// Where the declaration whose first token is `i` starts, and the comments that
    /// document it. `#if .. #endif` around its first attribute lists is part of it. A
    /// preprocessor line between the comments and the declaration is a node of the
    /// reference grammar, and takes them.
    fn begin(&self, i: usize) -> (u32, Option<(u32, u32)>) {
        let mut start = self.t.start(i);
        let before = if i > 0 { self.t.end(i - 1) } else { 0 };
        let next = self.directives.partition_point(|d| d.0 < start);
        if next > 0 && self.t.is_open(i, b'[') {
            let (at, what) = self.directives[next - 1];
            if what == b'i' && at >= before {
                // Its `#endif` must come before the rest of the declaration.
                let rest = self.after_attributes(i);
                let limit = if rest < self.t.n() {
                    self.t.start(rest)
                } else {
                    self.out.src.len() as u32
                };
                let mut depth = 0u32;
                let mut d = next;
                while d < self.directives.len() && self.directives[d].0 < limit {
                    let kind = self.directives[d].1;
                    if kind == b'i' {
                        depth += 1;
                    } else if kind == b'n' {
                        if depth == 0 {
                            start = at;
                            break;
                        }
                        depth -= 1;
                    }
                    d += 1;
                }
            }
        }
        // The run of comments before it.
        let mut run = None;
        let mut c = self
            .t
            .comments
            .partition_point(|c| (c.before_tok as usize) < i);
        while c < self.t.comments.len() && self.t.comments[c].before_tok as usize == i {
            let comment = &self.t.comments[c];
            if comment.start >= start {
                break;
            }
            self.out.see_comment(&mut run, comment);
            c += 1;
        }
        let doc = self.out.doc_span(run, start);
        if let Some((_, end)) = doc {
            let at = self.directives.partition_point(|d| d.0 < end);
            if let Some(next) = self.directives.get(at)
                && next.0 < start
            {
                return (start, None);
            }
        }
        (start, doc)
    }

    fn top(&mut self) -> &mut Frame {
        let last = self.frames.len() - 1;
        &mut self.frames[last]
    }

    fn end_scopes(&mut self, i: usize) {
        while let Some(end) = self.ends.last().copied() {
            if end as usize > i {
                break;
            }
            self.ends.pop();
            self.out.pop_scope();
        }
    }

    /// Opens the scope of a symbol just added, to end before token `end`.
    fn open_scope(&mut self, end: usize) {
        let mut end = end;
        if let Some(outer) = self.ends.last()
            && (*outer as usize) < end
        {
            end = *outer as usize;
        }
        self.ends.push(end as u32);
    }

    fn skip_from(&mut self, i: usize) -> Option<usize> {
        while let Some((start, end)) = self.skips.get(self.skip_at).copied() {
            if end as usize <= i {
                self.skip_at += 1;
                continue;
            }
            if start as usize <= i {
                self.skip_at += 1;
                return Some(end as usize);
            }
            break;
        }
        None
    }

    /// Marks the tokens `from..to` as read. Ranges arrive nearly in order.
    fn skip(&mut self, from: usize, to: usize) {
        if to <= from {
            return;
        }
        let range = (from as u32, to as u32);
        let mut at = self.skips.len();
        while at > self.skip_at && self.skips[at - 1].0 > range.0 {
            at -= 1;
        }
        self.skips.insert(at, range);
    }

    fn close_frames(&mut self, i: usize) -> bool {
        loop {
            if self.frames.len() <= 1 {
                return false;
            }
            let top = *self.top();
            if (top.close as usize) > i {
                return false;
            }
            self.frames.pop();
            let closed = top.own && top.close as usize == i;
            let after = match top.kind {
                FrameKind::Group => top.head != Head::None,
                _ => top.statement,
            };
            if after {
                let parent = self.top();
                if parent.kind != FrameKind::Group && parent.kind != FrameKind::Enum {
                    parent.at_start = true;
                }
            }
            if closed {
                return true;
            }
        }
    }

    fn frame_for(&self, open: usize, kind: FrameKind) -> Frame {
        Frame {
            close: self.t.mate_of(open) as u32,
            own: self.t.is_closed(open),
            kind,
            at_start: kind != FrameKind::Group,
            ternary: 0,
            head: Head::None,
            in_case: false,
            pattern: false,
            arms: false,
            value: false,
            args: false,
            query: false,
            statement: kind != FrameKind::Group,
        }
    }

    fn push(&mut self, open: usize, kind: FrameKind) {
        let frame = self.frame_for(open, kind);
        self.frames.push(frame);
    }

    /// Decides now what the bracket at `open` will be.
    fn register(&mut self, open: usize, frame: Frame) {
        let mut at = self.bodies.len();
        while at > 0 && self.bodies[at - 1].0 < open as u32 {
            at -= 1;
        }
        self.bodies.insert(at, (open as u32, frame));
    }

    fn step(&mut self, i: usize) -> usize {
        let top = *self.top();
        if self.cast_depth != NO {
            // The cast holds over names, `.`, calls and `new`.
            let depth = self.frames.len() as u32;
            let keep = if depth < self.cast_depth {
                false
            } else if depth > self.cast_depth {
                true
            } else {
                match self.t.kind(i) {
                    Some(Kind::Ident) => {
                        let word = self.t.text(i);
                        !is_keyword(word) || matches!(word, b"new" | b"this" | b"base")
                    }
                    Some(Kind::Punct) => {
                        let b = self.t.byte(i);
                        let scope = b == b':'
                            && (self.t.is_punct(i + 1, b':')
                                || (i > 0 && self.t.is_punct(i - 1, b':')));
                        matches!(b, b'.' | b'!' | b'<' | b'>') || scope
                    }
                    Some(Kind::Semi) => false,
                    _ => true,
                }
            };
            if !keep {
                self.cast_depth = NO;
            }
        }
        if top.at_start {
            let hooked = match top.kind {
                FrameKind::File | FrameKind::Class | FrameKind::Block => self.declaration(i),
                FrameKind::Enum => self.enum_member(i),
                FrameKind::Group => {
                    if top.pattern {
                        self.top().at_start = false;
                        let next = self.pattern_item(i);
                        if next > i { Some(next) } else { None }
                    } else if top.head == Head::Catch {
                        self.catch_head(i)
                    } else {
                        self.declaration(i)
                    }
                }
            };
            if let Some(next) = hooked {
                return next;
            }
        }
        match self.t.kind(i) {
            Some(Kind::Semi) => {
                let top = self.top();
                top.ternary = 0;
                top.in_case = false;
                top.query = false;
                top.at_start = !matches!(top.kind, FrameKind::Group | FrameKind::Enum);
                i + 1
            }
            Some(Kind::Ident) => self.ident(i),
            Some(Kind::Str) => {
                self.see_string(i);
                i + 1
            }
            Some(Kind::Open) => self.open(i, top.at_start),
            Some(Kind::Punct) => self.punct(i),
            Some(Kind::Close) => {
                // A closer that closes nothing: what follows starts anew.
                let top = self.top();
                if !matches!(top.kind, FrameKind::Group | FrameKind::Enum) {
                    top.at_start = true;
                }
                i + 1
            }
            _ => i + 1,
        }
    }

    // -----------------------------------------------------------------------
    // Expressions
    // -----------------------------------------------------------------------

    fn punct(&mut self, i: usize) -> usize {
        match self.t.byte(i) {
            b'?' => {
                let next = self.t.byte(i + 1);
                let punct = self.t.kind(i + 1) == Some(Kind::Punct)
                    || self.t.kind(i + 1) == Some(Kind::Open);
                let joined =
                    punct && (next == b'.' || (self.t.adjacent(i) && matches!(next, b'?' | b'[')));
                if !joined {
                    let top = self.top();
                    top.ternary = top.ternary.saturating_add(1);
                }
                if joined && next == b'?' {
                    return i + 2;
                }
                i + 1
            }
            b':' => {
                if self.t.is_punct(i + 1, b':') && self.t.adjacent(i) {
                    return i + 2;
                }
                let top = self.top();
                if top.ternary > 0 {
                    top.ternary -= 1;
                } else if top.kind == FrameKind::Block {
                    top.at_start = true;
                    top.in_case = false;
                } else if top.kind == FrameKind::Group && top.pattern && !top.arms {
                    // `{ Property: pattern }`.
                    top.at_start = true;
                }
                i + 1
            }
            b',' => {
                let top = self.top();
                top.value = false;
                if top.kind == FrameKind::Enum || (top.kind == FrameKind::Group && top.pattern) {
                    top.at_start = true;
                }
                i + 1
            }
            b'=' => {
                if self.t.is_punct(i + 1, b'>') && self.t.adjacent(i) {
                    let top = self.top();
                    if top.arms {
                        top.value = true;
                    }
                    return i + 2;
                }
                i + 1
            }
            _ => i + 1,
        }
    }

    /// The token after the string at `i` and the code in its holes.
    fn after_string(&self, i: usize) -> usize {
        let end = self.t.end(i);
        let mut q = i + 1;
        while q < self.t.n() && self.t.start(q) < end {
            q += 1;
        }
        q
    }

    fn see_string(&mut self, i: usize) {
        let text = self.t.text(i);
        if text.len() < 8 || text.len() > MAX_NAME_BYTES {
            return;
        }
        if let Some(literal) = string_literal(text)
            && is_grpc_method(literal.as_bytes())
        {
            self.out.add_ref(
                RefKind::ClientUrl,
                literal.as_bytes(),
                self.t.start(i),
                self.t.end(i),
            );
        }
    }

    /// Records a call named `name` spanning `start..end`, whose arguments open at
    /// token `open`, and the URL its first argument is.
    fn call(&mut self, name: &[u8], start: u32, end: u32, open: usize) {
        self.out.add_ref(RefKind::Call, name, start, end);
        let first = open + 1;
        if !self.t.is_open(open, b'(') || self.t.kind(first) != Some(Kind::Str) {
            return;
        }
        let after = self.after_string(first);
        let alone = self.t.is_punct(after, b',') || after == self.t.mate_of(open);
        if !alone {
            return;
        }
        if let Some(literal) = string_literal(self.t.text(first))
            && is_client_call(name, literal.as_bytes())
        {
            self.out.add_ref(
                RefKind::ClientUrl,
                literal.as_bytes(),
                self.t.start(first),
                self.t.end(first),
            );
        }
    }

    /// True when the brackets at `open` hold `new Name<..> { .. }` and nothing else:
    /// then the reference grammar reads what is before them as comparisons.
    fn created_alone(&mut self, open: usize) -> bool {
        if !self.t.is_closed(open) || !self.t.is_word(open + 1, b"new") {
            return false;
        }
        let core = match self.core(open + 2, 0) {
            Some(core) => core,
            None => return false,
        };
        let brace = core.end;
        let close = self.t.mate_of(open);
        if !(brace > 0
            && self.t.is_punct(brace - 1, b'>')
            && self.t.is_open(brace, b'{')
            && self.t.after_group(brace) == close)
        {
            return false;
        }
        // Its type arguments are plain names, and the value ends with the brackets.
        let mut q = open + 3;
        while q < brace {
            let name = self.t.is_ident(q) && !is_keyword(self.t.text(q));
            if !(name || self.t.kind(q) == Some(Kind::Punct))
                || self.t.is_punct(q, b'?')
                || self.t.is_punct(q, b'*')
            {
                return false;
            }
            q += 1;
        }
        match self.t.kind(close + 1) {
            Some(Kind::Close) | Some(Kind::Semi) | None => true,
            Some(Kind::Punct) => self.t.byte(close + 1) == b',',
            _ => false,
        }
    }

    /// True while what the last cast is applied to is being read.
    fn in_cast(&self) -> bool {
        self.cast_depth != NO && self.frames.len() as u32 == self.cast_depth
    }

    /// True when the type arguments from the `<` at `lt` to the token `after` are
    /// plain names, and either one, or several where commas separate values.
    fn plain_args(&mut self, lt: usize, after: usize) -> bool {
        let mut q = lt + 1;
        let mut commas = 0;
        while q + 1 < after {
            let name = self.t.is_ident(q) && !is_keyword(self.t.text(q));
            if self.t.is_punct(q, b',') {
                commas += 1;
            } else if !(name
                || self.t.is_punct(q, b'.')
                || self.t.is_punct(q, b'<')
                || self.t.is_punct(q, b'>'))
            {
                return false;
            }
            q += 1;
        }
        commas == 0 || self.top().kind == FrameKind::Group
    }

    /// Type arguments at `p` that the grammar reads as such in an expression: the
    /// token after them.
    fn generic_at(&mut self, p: usize) -> Option<usize> {
        if !self.t.is_punct(p, b'<') {
            return None;
        }
        let after = self.type_args(p, Mode::Quiet, 0)?;
        // `<(A a, B b)>`: one tuple that could be a value makes the reference grammar
        // read comparisons.
        let valued = self.t.is_open(after, b'(') && !self.t.is_close(after + 1, b')');
        if valued && self.t.is_open(p + 1, b'(') && self.t.mate_of(p + 1) + 2 == after {
            let close = self.t.mate_of(p + 1);
            let mut q = p + 2;
            let mut value = true;
            while q < close && value {
                let e = self.ty(q, Mode::Quiet, 0);
                if e > q && self.t.is_ident(e) {
                    q = e + 1;
                } else if e == q + 1 && !is_predefined(self.t.text(q)) {
                    q = e;
                } else {
                    value = false;
                }
                if self.t.is_punct(q, b',') {
                    q += 1;
                } else if q != close {
                    value = false;
                }
            }
            if value {
                return None;
            }
        }
        // After a cast it reads comparisons too, when every type argument is a name,
        // a value in brackets follows, and a comma would separate values here.
        if self.in_cast()
            && self.t.is_open(after, b'(')
            && !self.t.is_close(after + 1, b')')
            && self.plain_args(p, after)
        {
            return None;
        }
        // `G<A>(new D<T> { .. })`: comparisons.
        if self.t.is_open(after, b'(') && self.created_alone(after) && self.plain_args(p, after) {
            return None;
        }
        // `G<A>(x)[0]`: comparisons and a cast of `[0]` to `x`.
        if self.t.is_open(after, b'(')
            && self.t.is_closed(after)
            && self.t.is_open(self.t.mate_of(after) + 1, b'[')
        {
            let close = self.t.mate_of(after);
            let mut e = after + 1;
            let mut name = self.t.is_ident(e) && !is_keyword(self.t.text(e));
            e += 1;
            while name && e < close {
                name = self.t.is_punct(e, b'.') && self.t.is_ident(e + 1);
                e += 2;
            }
            if name && e == close && self.plain_args(p, after) {
                return None;
            }
        }
        let follows = match self.t.kind(after) {
            Some(Kind::Open) => self.t.byte(after) != b'{',
            Some(Kind::Close) | Some(Kind::Semi) | None => true,
            Some(Kind::Punct) => {
                let b = self.t.byte(after);
                let twice = self.t.is_punct(after + 1, b) && self.t.adjacent(after);
                match b {
                    b':' | b',' | b'.' | b'?' | b'^' => true,
                    b'|' | b'&' => true,
                    // Inside type arguments that are read as comparisons.
                    b'>' => self.in_cast(),
                    b'=' => twice,
                    b'!' => self.t.is_punct(after + 1, b'='),
                    _ => false,
                }
            }
            _ => false,
        };
        if follows { Some(after) } else { None }
    }

    fn ident(&mut self, i: usize) -> usize {
        let word = self.t.text(i);
        // After `.`, but not after the `..` of a range.
        let dotted = i > 0
            && self.t.is_punct(i - 1, b'.')
            && !(i > 1 && self.t.is_punct(i - 2, b'.') && self.t.adjacent(i - 2));
        let top = *self.top();
        if word == b"async" && !dotted && !self.t.is_ident(i + 1) && !self.t.is_open(i + 1, b'(') {
            // A value named `async` is an error to the reference grammar.
            self.out.partial = true;
        }
        if top.args && i > 0 && !dotted {
            // `Type name` as an argument declares a variable.
            let first = self.t.is_punct(i - 1, b',')
                || (self.t.kind(i - 1) == Some(Kind::Open)
                    && self.t.mate_of(i - 1) == top.close as usize);
            let named = i > 1 && self.t.is_punct(i - 1, b':') && self.t.is_ident(i - 2);
            if first || named {
                let q = self.ty(i, Mode::Quiet, 0);
                let ends = self.t.is_punct(q + 1, b',') || q + 1 == top.close as usize;
                if q > i
                    && self.t.is_ident(q)
                    && !is_keyword(self.t.text(q))
                    && ends
                    && word != b"await"
                {
                    self.ty(i, Mode::Full, 0);
                    return q + 1;
                }
            }
        }
        if is_keyword(word) && !matches!(word, b"this" | b"base") {
            if dotted {
                return i + 1;
            }
            return self.keyword(i);
        }
        if dotted {
            // `x?.Name(..)` is no call to the reference.
            let conditional = i > 1 && self.t.is_punct(i - 2, b'?');
            let mut after = i + 1;
            if let Some(end) = self.generic_at(i + 1) {
                self.type_args(i + 1, Mode::Full, 0);
                after = end;
            }
            if self.t.is_open(after, b'(') {
                self.call_open = after as u32;
            }
            if self.t.is_open(after, b'(') && !conditional {
                let mut name = String::from(".");
                push_bytes(&mut name, word);
                let end = if after > 0 {
                    self.t.end(after - 1)
                } else {
                    self.t.end(i)
                };
                self.call(name.as_bytes(), self.t.start(i), end, after);
            }
            return after;
        }
        if matches!(
            word,
            b"await" | b"yield" | b"when" | b"and" | b"or" | b"not" | b"var"
        ) && !self.t.is_punct(i + 1, b'.')
        {
            if matches!(word, b"and" | b"or" | b"not") {
                let next = self.pattern_item(i + 1);
                return if next > i + 1 { next } else { i + 1 };
            }
            if word == b"when" {
                let top = self.top();
                if top.arms {
                    top.value = true;
                }
            }
            if !self.t.is_open(i + 1, b'(') || matches!(word, b"var" | b"when" | b"await") {
                return i + 1;
            }
        }
        // `async (a, b) => ..` and `Type (A a) => ..` are lambdas.
        let lambda = self.t.is_open(i + 1, b'(')
            && self.t.is_closed(i + 1)
            && self.t.is_pair(self.t.mate_of(i + 1) + 1, b'=', b'>')
            && !self.top().arms
            && !matches!(word, b"this" | b"base");
        if lambda {
            if word != b"async" {
                self.type_ref(i, i + 1);
            }
            return i + 1;
        }
        // `from Type name in ..` and `join Type name in ..` in a query.
        if (word == b"from" || word == b"join") && self.t.is_ident(i + 1) {
            let q = self.ty(i + 1, Mode::Quiet, 0);
            if q > i + 1
                && self.t.is_ident(q)
                && self.t.is_word(q + 1, b"in")
                && !is_keyword(self.t.text(q))
            {
                self.ty(i + 1, Mode::Full, 0);
                self.top().query = true;
                return q + 1;
            }
        }
        if word == b"from" && self.t.is_ident(i + 1) && self.t.is_word(i + 2, b"in") {
            self.top().query = true;
            return i + 2;
        }
        if top.query
            && matches!(
                word,
                b"select"
                    | b"where"
                    | b"orderby"
                    | b"group"
                    | b"by"
                    | b"on"
                    | b"equals"
                    | b"into"
                    | b"let"
                    | b"join"
            )
        {
            return i + 1;
        }
        if matches!(
            word,
            b"__makeref" | b"__reftype" | b"__refvalue" | b"__arglist"
        ) {
            return i + 1;
        }
        // A chain of names: `a`, `a.b.c`, `this.x`, `A.B<T>.c`.
        // After `::` and after the `&` that takes an address the receiver is not a
        // plain chain of names to the reference.
        let address = i >= 2
            && self.t.is_punct(i - 1, b'&')
            && !self.t.is_punct(i - 2, b'&')
            && (self.t.kind(i - 2) == Some(Kind::Punct) || self.t.is_open(i - 2, b'('));
        let aliased = (i >= 2 && self.t.is_pair(i - 2, b':', b':')) || address;
        let mut last = i;
        // The token after the receiver.
        let mut receiver_end = i;
        let mut parts: usize = 1;
        let mut after;
        loop {
            after = last + 1;
            let mut generic = false;
            if let Some(end) = self.generic_at(last + 1) {
                self.type_args(last + 1, Mode::Full, 0);
                after = end;
                generic = true;
            }
            if generic && parts == 1 {
                break;
            }
            if !(self.t.is_punct(after, b'.') && self.t.is_ident(after + 1)) {
                break;
            }
            let text = self.t.text(after + 1);
            if is_keyword(text) || parts > 64 {
                break;
            }
            receiver_end = after;
            last = after + 1;
            parts += 1;
        }
        if self.t.is_open(after, b'(') {
            self.call_open = after as u32;
            if parts == 1 {
                if !matches!(word, b"this" | b"base") {
                    self.call(word, self.t.start(i), self.t.end(i), after);
                }
            } else {
                let end = self.t.end(after - 1);
                let mut name = String::new();
                if parts <= 4 && !aliased && receiver_end > 0 {
                    push_compact(
                        &mut name,
                        self.out.text(self.t.start(i), self.t.end(receiver_end - 1)),
                    );
                    name.push('.');
                    push_bytes(&mut name, self.t.text(last));
                    self.call(name.as_bytes(), self.t.start(i), end, after);
                } else {
                    name.push('.');
                    push_bytes(&mut name, self.t.text(last));
                    self.call(name.as_bytes(), self.t.start(last), end, after);
                }
            }
        }
        after
    }

    fn keyword(&mut self, i: usize) -> usize {
        let word = self.t.text(i);
        match word {
            b"new" => self.creation(i),
            b"stackalloc" => {
                if let Some(core) = self.core(i + 1, 0) {
                    self.emit_core(core, Mode::Full);
                    return core.end;
                }
                i + 1
            }
            b"typeof" | b"sizeof" | b"default" => {
                if self.t.is_open(i + 1, b'(') {
                    let close = self.t.mate_of(i + 1);
                    let q = self.ty(i + 2, Mode::Quiet, 0);
                    if q == close && q > i + 2 {
                        self.ty(i + 2, Mode::Full, 0);
                        self.skip(i + 2, close);
                    }
                } else if word == b"default" {
                    let top = self.top();
                    if top.kind == FrameKind::Block && top.at_start {
                        top.in_case = true;
                    }
                }
                i + 1
            }
            b"is" => {
                let next = self.pattern_item(i + 1);
                if next > i + 1 { next } else { i + 1 }
            }
            b"as" => {
                let q = self.ty_strict(i + 1, Mode::Inner);
                if q > i + 1 { q } else { i + 1 }
            }
            b"case" => {
                let top = self.top();
                if top.kind == FrameKind::Block {
                    top.in_case = true;
                }
                let next = self.pattern_item(i + 1);
                if next > i + 1 { next } else { i + 1 }
            }
            b"else" | b"do" | b"finally" | b"try" => {
                let top = self.top();
                if top.kind == FrameKind::Block {
                    top.at_start = true;
                }
                i + 1
            }
            b"if" | b"while" | b"lock" => {
                if self.t.is_open(i + 1, b'(') {
                    self.head = (i as u32 + 1, Head::Control);
                }
                i + 1
            }
            b"switch" => {
                if self.t.is_open(i + 1, b'(') {
                    self.head = (i as u32 + 1, Head::Control);
                } else if self.t.is_open(i + 1, b'{') {
                    // A `switch` expression: arms of `pattern => value`.
                    let mut frame = self.frame_for(i + 1, FrameKind::Group);
                    frame.pattern = true;
                    frame.arms = true;
                    frame.at_start = true;
                    self.register(i + 1, frame);
                }
                i + 1
            }
            b"for" | b"foreach" | b"using" | b"fixed" => {
                if self.t.is_open(i + 1, b'(') {
                    let head = if word == b"foreach" {
                        Head::Each
                    } else {
                        Head::Declares
                    };
                    self.head = (i as u32 + 1, head);
                }
                i + 1
            }
            b"catch" => {
                if self.t.is_open(i + 1, b'(') {
                    self.head = (i as u32 + 1, Head::Catch);
                }
                i + 1
            }
            b"out" | b"ref" | b"in" => {
                // `F(out Type name)` declares a variable.
                let top = *self.top();
                if top.kind == FrameKind::Group && top.head == Head::None {
                    let p = i + 1;
                    let q = self.ty(p, Mode::Quiet, 0);
                    if q > p && self.t.is_ident(q) && !is_keyword(self.t.text(q)) {
                        let after = q + 1;
                        if self.t.is_punct(after, b',') || after == top.close as usize {
                            self.ty(p, Mode::Full, 0);
                            self.skip(p, q + 1);
                        }
                    }
                }
                i + 1
            }
            b"delegate" => {
                // An anonymous method.
                if self.t.is_open(i + 1, b'(') {
                    self.parameters(i + 1, false);
                    let after = self.t.after_group(i + 1);
                    if self.t.is_open(after, b'{') {
                        let mut frame = self.frame_for(after, FrameKind::Block);
                        frame.statement = false;
                        self.register(after, frame);
                    }
                } else if self.t.is_open(i + 1, b'{') {
                    let mut frame = self.frame_for(i + 1, FrameKind::Block);
                    frame.statement = false;
                    self.register(i + 1, frame);
                }
                i + 1
            }
            _ => i + 1,
        }
    }

    /// `new Type(..)`, `new Type { .. }`, `new Type[..]`, `new(..)`, `new[] { .. }`.
    fn creation(&mut self, i: usize) -> usize {
        let p = i + 1;
        if self.t.is_open(p, b'(') {
            let after = self.t.after_group(p);
            // `new(a, async)`: `async` is no value to the reference grammar, which
            // reads a tuple type.
            let mut named_async = false;
            let mut e = p + 1;
            while e < after {
                if self.t.is_word(e, b"async") {
                    named_async = true;
                }
                e += 1;
            }
            if named_async && self.ty(p, Mode::Quiet, 0) == after {
                self.ty(p, Mode::Full, 0);
                self.skip(p, after);
                return after;
            }
            if self.t.is_open(after, b'[') && self.ty(p, Mode::Quiet, 0) >= after {
                // An array of tuples.
                self.ty(p, Mode::Full, 0);
                self.skip(p, after);
                let frame = self.frame_for(after, FrameKind::Group);
                self.register(after, frame);
                return after;
            }
            if self.t.is_open(after, b'{') {
                let frame = self.frame_for(after, FrameKind::Group);
                self.register(after, frame);
            }
            return p;
        }
        if self.t.is_open(p, b'{') {
            let frame = self.frame_for(p, FrameKind::Group);
            self.register(p, frame);
            return p;
        }
        let core = match self.core(p, 0) {
            Some(core) => core,
            None => return p,
        };
        let after = core.end;
        let compared = self.in_cast() || self.created_alone(after);
        if compared
            && core.args != NO
            && self.t.is_open(after, b'(')
            && !self.t.is_close(after + 1, b')')
        {
            // `(T)new Name<A>(x)`: `new Name`, compared.
            let lt = core.args as usize;
            if self.plain_args(lt, after) {
                self.out.add_ref(
                    RefKind::Call,
                    self.t.text(p),
                    self.t.start(p),
                    self.t.end(p),
                );
                return lt;
            }
        }
        if (core.args != NO || core.qualified)
            && let Some(next) = self.compared_creation(p, after)
        {
            return next;
        }
        if self.t.is_open(after, b'(') || self.t.is_open(after, b'{') {
            // The constructor is called.
            if !core.predefined {
                if core.qualified {
                    let mut name = String::new();
                    push_compact(
                        &mut name,
                        self.out
                            .text(self.t.start(core.first), self.t.end(after - 1)),
                    );
                    self.out.add_ref(
                        RefKind::Call,
                        name.as_bytes(),
                        self.t.start(core.first),
                        self.t.end(after - 1),
                    );
                } else {
                    let name = self.t.text(core.first);
                    self.out.add_ref(
                        RefKind::Call,
                        name,
                        self.t.start(core.first),
                        self.t.end(core.first),
                    );
                    if core.args != NO {
                        self.type_args(core.args as usize, Mode::Full, 0);
                    }
                }
            }
            let mut brace = after;
            if self.t.is_open(after, b'(') {
                brace = self.t.after_group(after);
            }
            if self.t.is_open(brace, b'{') {
                let frame = self.frame_for(brace, FrameKind::Group);
                self.register(brace, frame);
            }
            return after;
        }
        // An array: its element is in a type position.
        self.emit_core(core, Mode::Full);
        if self.t.is_open(after, b'[') {
            // Its sizes are values, not arguments.
            let frame = self.frame_for(after, FrameKind::Group);
            self.register(after, frame);
        }
        after
    }

    /// `new Name<A, B>(x) { .. }` from the name at `p`, with `after` the token after
    /// its type arguments. The reference grammar reads `new Name < A`, `B > (x) { .. }`:
    /// comparisons and a cast to `x`, when the type arguments are plain names, `x` is
    /// one, and either there is one type argument or a comma may separate values here.
    /// Returns the token to go on from.
    fn compared_creation(&mut self, p: usize, after: usize) -> Option<usize> {
        if !self.t.is_open(after, b'(')
            || !self.t.is_closed(after)
            || after == 0
            || !self.t.is_punct(after - 1, b'>')
        {
            return None;
        }
        let close = self.t.mate_of(after);
        if !self.t.is_open(close + 1, b'{') && !self.t.is_open(close + 1, b'[') {
            return None;
        }
        // The name, then `<`.
        let mut lt = p + 1;
        while self.t.is_punct(lt, b'.') && self.t.is_ident(lt + 1) {
            lt += 2;
        }
        if !self.t.is_punct(lt, b'<') || !self.t.is_ident(p) {
            return None;
        }
        let mut commas = 0;
        let mut q = lt + 1;
        while q + 1 < after {
            let plain =
                (self.t.is_ident(q) && !is_keyword(self.t.text(q))) || self.t.is_punct(q, b'.');
            if self.t.is_punct(q, b',') {
                commas += 1;
            } else if !plain {
                return None;
            }
            q += 1;
        }
        if commas > 0 && self.top().kind != FrameKind::Group {
            return None;
        }
        // `(x)`: a name, perhaps qualified.
        let mut e = after + 1;
        if !self.t.is_ident(e) || is_keyword(self.t.text(e)) {
            return None;
        }
        e += 1;
        while self.t.is_punct(e, b'.') && self.t.is_ident(e + 1) {
            e += 2;
        }
        if e != close {
            return None;
        }
        let mut name = String::new();
        push_compact(
            &mut name,
            self.out.text(self.t.start(p), self.t.end(lt - 1)),
        );
        self.out.add_ref(
            RefKind::Call,
            name.as_bytes(),
            self.t.start(p),
            self.t.end(lt - 1),
        );
        self.type_ref(after + 1, close);
        self.skip(p, close + 1);
        if self.t.is_open(close + 1, b'{') {
            let frame = self.frame_for(close + 1, FrameKind::Group);
            self.register(close + 1, frame);
        }
        Some(p)
    }

    /// The opener at `i`; `fresh` when a statement or a member may start there.
    fn open(&mut self, i: usize, fresh: bool) -> usize {
        // What was decided before.
        while let Some((tok, frame)) = self.bodies.last().copied() {
            if (tok as usize) < i {
                self.bodies.pop();
                continue;
            }
            if tok as usize == i {
                self.bodies.pop();
                self.frames.push(frame);
                return i + 1;
            }
            break;
        }
        let byte = self.t.byte(i);
        let top = *self.top();
        let patterns = top.kind == FrameKind::Group && top.pattern && !top.value;
        if byte == b'{' {
            // A block where a statement may start: after `case x:`, or alone.
            let mut block = fresh && matches!(top.kind, FrameKind::Block | FrameKind::File);
            let mut value = false;
            if i > 0 {
                let before = i - 1;
                match self.t.kind(before) {
                    Some(Kind::Close) => block = block || self.t.byte(before) == b')',
                    Some(Kind::Punct) => {
                        if self.t.byte(before) == b'>'
                            && i >= 2
                            && self.t.is_punct(i - 2, b'=')
                            && self.t.adjacent(i - 2)
                        {
                            block = true;
                            value = true;
                        }
                    }
                    Some(Kind::Ident) => {
                        let word = self.t.text(before);
                        block = block
                            || matches!(
                                word,
                                b"else"
                                    | b"do"
                                    | b"try"
                                    | b"finally"
                                    | b"catch"
                                    | b"unsafe"
                                    | b"checked"
                                    | b"unchecked"
                            );
                    }
                    _ => {}
                }
            }
            if block {
                self.push(i, FrameKind::Block);
                self.top().statement = !value;
            } else {
                self.push(i, FrameKind::Group);
                if patterns {
                    let frame = self.top();
                    frame.pattern = true;
                    frame.at_start = true;
                }
            }
            return i + 1;
        }
        if byte == b'[' {
            let due = self.value_due(i);
            if due && self.t.is_closed(i) && self.lambda_follows(self.t.mate_of(i) + 1) {
                // The attributes of a lambda.
                self.attributes(i, true);
            }
            self.push(i, FrameKind::Group);
            self.top().args = !due;
            if patterns {
                let frame = self.top();
                frame.pattern = true;
                frame.at_start = true;
            }
            return i + 1;
        }
        // Parentheses.
        let close = self.t.mate_of(i);
        if self.head.0 == i as u32 {
            let head = self.head.1;
            self.head = (NO, Head::None);
            self.push(i, FrameKind::Group);
            let frame = self.top();
            frame.head = head;
            frame.at_start = head != Head::Control;
            return i + 1;
        }
        if self.t.is_closed(i) && self.t.is_pair(close + 1, b'=', b'>') {
            self.parameters(i, true);
            self.push(i, FrameKind::Group);
            return i + 1;
        }
        let called = self.call_open == i as u32;
        let due = !called && self.value_due(i);
        if self.t.is_closed(i)
            && due
            && let Some(next) = self.cast(i, close)
        {
            return next;
        }
        let args = !due || self.has_comma(i);
        self.push(i, FrameKind::Group);
        self.top().args = args;
        if patterns {
            let frame = self.top();
            frame.pattern = true;
            frame.at_start = true;
        }
        i + 1
    }

    /// True when a comma stands directly in the group at `open`: a tuple.
    fn has_comma(&self, open: usize) -> bool {
        let close = self.t.mate_of(open);
        let mut q = open + 1;
        while q < close {
            if self.t.is_punct(q, b',') {
                return true;
            }
            q = if self.t.kind(q) == Some(Kind::Open) {
                self.t.after_group(q)
            } else {
                q + 1
            };
        }
        false
    }

    /// True when a lambda starts at `p`: `x =>`, `(..) =>`, or one after `static`,
    /// `async` or more attributes.
    fn lambda_follows(&self, p: usize) -> bool {
        let mut p = p;
        let mut turns = 0;
        while turns < 8 {
            turns += 1;
            if self.t.is_open(p, b'[') && self.t.is_closed(p) {
                p = self.t.mate_of(p) + 1;
            } else if self.t.is_word(p, b"static")
                || (self.t.is_word(p, b"async") && !self.t.is_pair(p + 1, b'=', b'>'))
            {
                p += 1;
            } else {
                break;
            }
        }
        if self.t.is_ident(p) && self.t.is_pair(p + 1, b'=', b'>') {
            return true;
        }
        self.t.is_open(p, b'(')
            && self.t.is_closed(p)
            && self.t.is_pair(self.t.mate_of(p) + 1, b'=', b'>')
    }

    /// True when a value may start at token `i`.
    fn value_due(&self, i: usize) -> bool {
        if i == 0 {
            return true;
        }
        let before = i - 1;
        match self.t.kind(before) {
            Some(Kind::Ident) => {
                let word = self.t.text(before);
                (is_keyword(word)
                    && !matches!(
                        word,
                        b"this"
                            | b"base"
                            | b"true"
                            | b"false"
                            | b"null"
                            | b"typeof"
                            | b"sizeof"
                            | b"default"
                            | b"checked"
                            | b"unchecked"
                            | b"new"
                            | b"delegate"
                    )
                    && !is_predefined(word))
                    || matches!(
                        word,
                        b"await"
                            | b"yield"
                            | b"when"
                            | b"and"
                            | b"or"
                            | b"not"
                            | b"select"
                            | b"where"
                            | b"orderby"
                            | b"by"
                            | b"equals"
                            | b"on"
                    )
            }
            Some(Kind::Close) => self.t.byte(before) == b')',
            Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) => false,
            _ => true,
        }
    }

    /// `(Type) operand`: the token after the cast.
    fn cast(&mut self, open: usize, close: usize) -> Option<usize> {
        let p = open + 1;
        if self.t.is_open(p, b'(') {
            return None;
        }
        let q = self.ty(p, Mode::Quiet, 0);
        if q == p || q != close {
            return None;
        }
        let after = close + 1;
        let operand = match self.t.kind(after) {
            Some(Kind::Ident) => {
                !matches!(
                    self.t.text(after),
                    b"is" | b"as" | b"and" | b"or" | b"when" | b"switch" | b"with" | b"in"
                ) && !(self.top().query
                    && matches!(
                        self.t.text(after),
                        b"into"
                            | b"select"
                            | b"where"
                            | b"orderby"
                            | b"group"
                            | b"by"
                            | b"on"
                            | b"equals"
                            | b"ascending"
                            | b"descending"
                    ))
            }
            Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) => true,
            Some(Kind::Open) => {
                (self.t.byte(after) == b'(' && !self.t.is_close(after + 1, b')'))
                    || self.t.byte(after) == b'['
            }
            Some(Kind::Punct) => {
                let b = self.t.byte(after);
                let next = self.t.byte(after + 1);
                let joined = self.t.adjacent(after) && self.t.kind(after + 1) == Some(Kind::Punct);
                match b {
                    b'~' => true,
                    b'!' => !(joined && next == b'='),
                    b'+' | b'-' => !(joined && (next == b'=' || next == b'>')),
                    b'*' => !(joined && next == b'='),
                    b'&' => !(joined && (next == b'=' || next == b'&')),
                    _ => false,
                }
            }
            _ => false,
        };
        if !operand {
            return None;
        }
        self.ty(p, Mode::Full, 0);
        self.cast_depth = self.frames.len() as u32;
        Some(after)
    }

    /// A pattern, or a type after `is` or `case`, from `p`: the token after what was
    /// read of it; `p` when nothing was.
    fn pattern_item(&mut self, p: usize) -> usize {
        let mut p = p;
        while self.t.is_word(p, b"not") {
            p += 1;
        }
        if self.t.is_open(p, b'{') || self.t.is_open(p, b'(') {
            // `{ Property: pattern }` and `(pattern, pattern)`.
            let mut frame = self.frame_for(p, FrameKind::Group);
            frame.pattern = true;
            frame.at_start = true;
            self.register(p, frame);
            return p;
        }
        if !self.t.is_ident(p) {
            return p;
        }
        let word = self.t.text(p);
        if is_keyword(word) && !is_predefined(word) {
            return p;
        }
        if word == b"var" {
            return p + 1;
        }
        let q = self.ty_strict(p, Mode::Quiet);
        if q == p {
            return p;
        }
        if self.t.is_ident(q) {
            let name = self.t.text(q);
            let query = self.top().query
                && matches!(
                    name,
                    b"select"
                        | b"where"
                        | b"orderby"
                        | b"group"
                        | b"into"
                        | b"join"
                        | b"let"
                        | b"on"
                        | b"equals"
                        | b"by"
                        | b"ascending"
                        | b"descending"
                );
            let designation =
                !is_keyword(name) && !matches!(name, b"and" | b"or" | b"when") && !query;
            if designation {
                self.ty_strict(p, Mode::Full);
                return q + 1;
            }
        }
        if self.t.is_open(q, b'{') {
            self.ty_strict(p, Mode::Full);
            let mut frame = self.frame_for(q, FrameKind::Group);
            frame.pattern = true;
            frame.at_start = true;
            self.register(q, frame);
            return q;
        }
        if self.t.is_open(q, b'(') {
            // `Type(a, b)`. In an arm it is a pattern and its type a row. After
            // `case` the reference grammar reads a call, and after `is` it reads
            // `x is Type` called with arguments, unless the type has a qualifier.
            // With a dotted name or a call among its parts it is a call everywhere.
            let close = self.t.mate_of(q);
            let mut e = q + 1;
            while e < close {
                if self.t.is_ident(e)
                    && (!is_keyword(self.t.text(e)) || is_predefined(self.t.text(e)))
                {
                    let next = self.t.byte(e + 1);
                    let punct = matches!(self.t.kind(e + 1), Some(Kind::Punct) | Some(Kind::Open));
                    if punct && matches!(next, b'.' | b'(' | b'<') {
                        return p;
                    }
                }
                while e < close && !self.t.is_punct(e, b',') {
                    e = if self.t.kind(e) == Some(Kind::Open) {
                        self.t.after_group(e)
                    } else {
                        e + 1
                    };
                }
                e += 1;
            }
            let top = *self.top();
            if top.kind == FrameKind::Group && top.pattern {
                self.ty_strict(p, Mode::Full);
                let mut frame = self.frame_for(q, FrameKind::Group);
                frame.pattern = true;
                frame.at_start = true;
                self.register(q, frame);
                return q;
            }
            if top.in_case || q != p + 1 {
                return p;
            }
            return q;
        }
        let top = *self.top();
        if top.kind == FrameKind::Group && top.pattern && !self.pattern_end(q) {
            // Not a pattern after all: a value in an arm or a property.
            return p;
        }
        self.ty_strict(p, Mode::Inner);
        q
    }

    /// True when a pattern may end before token `q`.
    fn pattern_end(&self, q: usize) -> bool {
        match self.t.kind(q) {
            Some(Kind::Close) | Some(Kind::Semi) | None => true,
            Some(Kind::Punct) => {
                let b = self.t.byte(q);
                b == b','
                    || b == b':'
                    || (b == b'=' && self.t.is_punct(q + 1, b'>'))
                    || b == b'&'
                    || b == b'|'
                    || b == b'?'
            }
            Some(Kind::Ident) => matches!(self.t.text(q), b"and" | b"or" | b"when"),
            _ => false,
        }
    }

    // -----------------------------------------------------------------------
    // Types
    // -----------------------------------------------------------------------

    /// A reference to the type named by the tokens `first..end`, as written.
    fn type_ref(&mut self, first: usize, end: usize) {
        if end == first + 1 {
            let name = self.t.text(first);
            if name == b"var" || is_predefined(name) {
                return;
            }
            self.out
                .add_ref(RefKind::Type, name, self.t.start(first), self.t.end(first));
            return;
        }
        let mut name = String::new();
        push_compact(
            &mut name,
            self.out.text(self.t.start(first), self.t.end(end - 1)),
        );
        self.out.add_ref(
            RefKind::Type,
            name.as_bytes(),
            self.t.start(first),
            self.t.end(end - 1),
        );
    }

    /// The name of a type from `p`, with its type arguments and without what follows
    /// them (`?`, `[]`, `*`).
    fn core(&mut self, p: usize, depth: u32) -> Option<Core> {
        if depth >= MAX_DEPTH || !self.t.is_ident(p) {
            return None;
        }
        let word = self.t.text(p);
        if is_predefined(word) {
            return Some(Core {
                first: p,
                end: p + 1,
                qualified: false,
                args: NO,
                predefined: true,
            });
        }
        if is_keyword(word) {
            return None;
        }
        let mut end = p + 1;
        let mut qualified = false;
        let mut args = NO;
        loop {
            if self.t.is_punct(end, b'<') {
                match self.type_args(end, Mode::Quiet, depth + 1) {
                    Some(after) => {
                        if !qualified {
                            args = end as u32;
                        }
                        end = after;
                    }
                    None => break,
                }
            }
            let mut next = NO;
            if self.t.is_punct(end, b'.') && self.t.is_ident(end + 1) {
                next = end as u32 + 1;
            } else if self.t.is_pair(end, b':', b':') && self.t.is_ident(end + 2) {
                next = end as u32 + 2;
            }
            if next == NO || is_keyword(self.t.text(next as usize)) {
                break;
            }
            qualified = true;
            args = NO;
            end = next as usize + 1;
        }
        Some(Core {
            first: p,
            end,
            qualified,
            args,
            predefined: false,
        })
    }

    fn emit_core(&mut self, core: Core, mode: Mode) {
        if core.predefined || mode == Mode::Quiet {
            return;
        }
        if core.qualified {
            if mode == Mode::Full {
                self.type_ref(core.first, core.end);
            }
            return;
        }
        if mode == Mode::Full {
            self.type_ref(core.first, core.first + 1);
        }
        if core.args != NO {
            self.type_args(core.args as usize, Mode::Full, 0);
        }
    }

    /// [`Cs::ty`] where a `?` after the type is more likely a conditional.
    fn ty_strict(&mut self, p: usize, mode: Mode) -> usize {
        self.ty_with(p, mode, 0, true)
    }

    /// Reads the type that starts at `p` and returns the token after it; `p` when no
    /// type starts there.
    fn ty(&mut self, p: usize, mode: Mode, depth: u32) -> usize {
        self.ty_with(p, mode, depth, false)
    }

    fn ty_with(&mut self, p: usize, mode: Mode, depth: u32, strict: bool) -> usize {
        if depth >= MAX_DEPTH {
            return p;
        }
        let mut q;
        let mut core: Option<Core> = None;
        if self.t.is_word(p, b"delegate") && self.t.is_punct(p + 1, b'*') {
            // A function pointer: `delegate* unmanaged[Cdecl]<A, B>`.
            let mut e = p + 2;
            if self.t.is_word(e, b"unmanaged") || self.t.is_word(e, b"managed") {
                e += 1;
                if self.t.is_open(e, b'[') {
                    e = self.t.after_group(e);
                }
            }
            if !self.t.is_punct(e, b'<') {
                return p;
            }
            e += 1;
            loop {
                while self.t.is_ident(e)
                    && matches!(self.t.text(e), b"ref" | b"out" | b"in" | b"readonly")
                {
                    e += 1;
                }
                let next = self.ty(e, mode, depth + 1);
                if next == e {
                    return p;
                }
                e = next;
                if self.t.is_punct(e, b',') {
                    e += 1;
                    continue;
                }
                break;
            }
            if !self.t.is_punct(e, b'>') {
                return p;
            }
            return e + 1;
        }
        if self.t.is_open(p, b'(') {
            // A tuple: `(A, B name)`.
            let close = self.t.mate_of(p);
            if !self.t.is_closed(p) {
                return p;
            }
            let mut e = p + 1;
            let mut count = 0;
            loop {
                let next = self.ty(e, Mode::Quiet, depth + 1);
                if next == e {
                    return p;
                }
                e = next;
                if self.t.is_ident(e) && !is_keyword(self.t.text(e)) {
                    e += 1;
                }
                count += 1;
                if self.t.is_punct(e, b',') {
                    e += 1;
                    continue;
                }
                break;
            }
            if e != close || count < 2 {
                return p;
            }
            if mode != Mode::Quiet {
                let mut e = p + 1;
                loop {
                    e = self.ty(e, Mode::Full, depth + 1);
                    if self.t.is_ident(e) && !is_keyword(self.t.text(e)) {
                        self.skip(e, e + 1);
                        e += 1;
                    }
                    if self.t.is_punct(e, b',') {
                        e += 1;
                        continue;
                    }
                    break;
                }
            }
            q = close + 1;
        } else {
            let found = match self.core(p, depth) {
                Some(found) => found,
                None => return p,
            };
            q = found.end;
            core = Some(found);
        }
        // `?`, `*` and `[,]` after it.
        let mut wrapped = false;
        loop {
            if self.t.is_open(q, b'[') {
                let mut e = q + 1;
                while self.t.is_punct(e, b',') {
                    e += 1;
                }
                if self.t.is_close(e, b']') {
                    q = e + 1;
                    wrapped = true;
                    continue;
                }
                break;
            }
            if self.t.is_punct(q, b'?') && self.nullable(q, strict) {
                q += 1;
                wrapped = true;
                continue;
            }
            if self.t.is_punct(q, b'*') && !strict {
                let after = q + 1;
                let points = self.t.is_ident(after) && !is_keyword(self.t.text(after))
                    || self.t.is_punct(after, b'*')
                    || self.t.is_close(after, b')')
                    || self.t.is_punct(after, b'>')
                    || self.t.is_open(after, b'[');
                if points {
                    q += 1;
                    wrapped = true;
                    continue;
                }
            }
            break;
        }
        if let Some(core) = core {
            let mode = if mode == Mode::Inner && wrapped {
                Mode::Full
            } else {
                mode
            };
            self.emit_core(core, mode);
        }
        q
    }

    /// True when the `?` at `q` after a type makes it nullable rather than starting a
    /// conditional.
    fn nullable(&self, q: usize, strict: bool) -> bool {
        let after = q + 1;
        match self.t.kind(after) {
            Some(Kind::Close) | Some(Kind::Semi) | None => true,
            Some(Kind::Open) => {
                self.t.byte(after) == b'['
                    && (self.t.is_close(after + 1, b']') || self.t.is_punct(after + 1, b','))
            }
            Some(Kind::Punct) => {
                let b = self.t.byte(after);
                let coalesce =
                    b == b'?' && self.t.is_punct(after + 1, b'?') && self.t.adjacent(after);
                b == b','
                    || b == b'>'
                    || b == b'='
                    || b == b'*'
                    || coalesce
                    || (strict && (b == b'&' || b == b'|'))
            }
            Some(Kind::Ident) => {
                if strict {
                    return false;
                }
                let word = self.t.text(after);
                !is_keyword(word) || word == b"this"
            }
            _ => false,
        }
    }

    /// `<A, B<C>>` from the `<` at `p`: the token after the `>`. Also `<>` and `<,>`.
    fn type_args(&mut self, p: usize, mode: Mode, depth: u32) -> Option<usize> {
        if depth >= MAX_DEPTH || !self.t.is_punct(p, b'<') {
            return None;
        }
        let mut q = p + 1;
        if self.t.is_punct(q, b'>') || self.t.is_punct(q, b',') {
            while self.t.is_punct(q, b',') {
                q += 1;
            }
            return if self.t.is_punct(q, b'>') {
                Some(q + 1)
            } else {
                None
            };
        }
        loop {
            let next = self.ty(q, mode, depth + 1);
            if next == q {
                return None;
            }
            q = next;
            if self.t.is_punct(q, b',') {
                q += 1;
                continue;
            }
            if self.t.is_punct(q, b'>') {
                return Some(q + 1);
            }
            return None;
        }
    }

    /// `<in T, out U>` from the `<` at `p`: the token after the `>`, or `p`.
    fn type_params(&self, p: usize) -> usize {
        if !self.t.is_punct(p, b'<') {
            return p;
        }
        let mut q = p + 1;
        loop {
            while self.t.is_open(q, b'[') {
                q = self.t.after_group(q);
            }
            if self.t.is_word(q, b"in") || self.t.is_word(q, b"out") {
                q += 1;
            }
            if !self.t.is_ident(q) {
                return p;
            }
            q += 1;
            if self.t.is_punct(q, b',') {
                q += 1;
                continue;
            }
            if self.t.is_punct(q, b'>') {
                return q + 1;
            }
            return p;
        }
    }

    /// The attribute lists `[A, B(..)]` from `p`: with `emit`, their names are marked
    /// read and their type arguments recorded. Returns the token after them.
    fn attributes(&mut self, p: usize, emit: bool) -> usize {
        let mut p = p;
        while self.t.is_open(p, b'[') && self.t.is_closed(p) {
            let close = self.t.mate_of(p);
            if emit {
                let mut q = p + 1;
                while q < close {
                    if self.t.is_ident(q)
                        && self.t.is_punct(q + 1, b':')
                        && !self.t.is_punct(q + 2, b':')
                    {
                        // `[return: A]`.
                        self.skip(q, q + 2);
                        q += 2;
                    }
                    let start = q;
                    while self.t.is_ident(q) || self.t.is_punct(q, b'.') || self.t.is_punct(q, b':')
                    {
                        q += 1;
                    }
                    self.skip(start, q);
                    if self.t.is_punct(q, b'<')
                        && let Some(after) = self.type_args(q, Mode::Full, 0)
                    {
                        self.skip(q, after);
                        q = after;
                    }
                    while q < close && !self.t.is_punct(q, b',') {
                        q = if self.t.kind(q) == Some(Kind::Open) {
                            self.t.after_group(q)
                        } else {
                            q + 1
                        };
                    }
                    q += 1;
                }
            }
            p = close + 1;
        }
        p
    }

    /// The parameters in the brackets at `open`: their types, and their names stepped
    /// over. In a lambda a lone name is a parameter without a type.
    fn parameters(&mut self, open: usize, lambda: bool) {
        let close = self.t.mate_of(open);
        let mut p = open + 1;
        while p < close {
            let mut s = self.attributes(p, true);
            while self.t.is_ident(s)
                && matches!(
                    self.t.text(s),
                    b"ref" | b"out" | b"in" | b"params" | b"this" | b"scoped" | b"readonly"
                )
                && !self.t.is_punct(s + 1, b',')
                && s + 1 < close
            {
                s += 1;
            }
            let lone = self.t.is_ident(s)
                && (s + 1 >= close || self.t.is_punct(s + 1, b',') || self.t.is_punct(s + 1, b'='));
            let mut read = s;
            if !(lambda && lone) {
                let q = self.ty(s, Mode::Quiet, 0);
                if q > s && (self.t.is_ident(q) || !lambda) {
                    self.ty(s, Mode::Full, 0);
                    self.skip(s, q);
                    if self.t.is_ident(q) && q < close {
                        self.skip(q, q + 1);
                    }
                    read = q;
                }
            }
            let mut q = if read > p { read } else { p };
            while q < close && !self.t.is_punct(q, b',') {
                q = if self.t.kind(q) == Some(Kind::Open) {
                    self.t.after_group(q)
                } else {
                    q + 1
                };
            }
            p = q + 1;
        }
    }

    /// `where T : A, class, new()` clauses from `p` up to `stop`.
    fn constraints(&mut self, p: usize, stop: usize) {
        let mut q = p;
        while q < stop {
            if !(self.t.is_word(q, b"where")
                && self.t.is_ident(q + 1)
                && self.t.is_punct(q + 2, b':'))
            {
                q = if self.t.kind(q) == Some(Kind::Open) {
                    self.t.after_group(q)
                } else {
                    q + 1
                };
                continue;
            }
            self.skip(q, q + 3);
            q += 3;
            loop {
                if self.t.is_word(q, b"new") && self.t.is_open(q + 1, b'(') {
                    self.skip(q, q + 3);
                    q += 3;
                } else if self.t.is_word(q, b"default") {
                    // The reference grammar reads a type here.
                    self.out
                        .add_ref(RefKind::Type, b"default", self.t.start(q), self.t.end(q));
                    self.skip(q, q + 1);
                    q += 1;
                } else if self.t.is_ident(q)
                    && matches!(
                        self.t.text(q),
                        b"class" | b"struct" | b"notnull" | b"unmanaged"
                    )
                {
                    self.skip(q, q + 1);
                    q += 1;
                    if self.t.is_punct(q, b'?') {
                        q += 1;
                    }
                } else {
                    let next = self.ty(q, Mode::Full, 0);
                    if next == q {
                        break;
                    }
                    self.skip(q, next);
                    q = next;
                }
                if self.t.is_punct(q, b',') {
                    q += 1;
                } else {
                    break;
                }
            }
        }
    }

    // -----------------------------------------------------------------------
    // Declarations
    // -----------------------------------------------------------------------

    /// The token after the modifiers that start at `p`.
    fn modifiers(&self, p: usize) -> usize {
        let mut p = p;
        loop {
            if !self.t.is_ident(p) {
                return p;
            }
            let word = self.t.text(p);
            let next_names =
                self.t.is_ident(p + 1) || self.t.is_open(p + 1, b'(') && word == b"ref";
            let modifier = matches!(
                word,
                b"public"
                    | b"private"
                    | b"protected"
                    | b"internal"
                    | b"static"
                    | b"readonly"
                    | b"volatile"
                    | b"abstract"
                    | b"virtual"
                    | b"override"
                    | b"sealed"
                    | b"extern"
                    | b"unsafe"
            ) || (matches!(
                word,
                b"new" | b"async" | b"partial" | b"required" | b"file" | b"ref" | b"scoped"
            ) && next_names
                && !(word == b"new" && !self.is_declaring_word(p + 1)));
            if !modifier {
                return p;
            }
            if word == b"extern" && self.t.is_word(p + 1, b"alias") {
                return p;
            }
            p += 1;
        }
    }

    /// After the modifier `new`: something that a member starts with.
    fn is_declaring_word(&self, p: usize) -> bool {
        if !self.t.is_ident(p) {
            return false;
        }
        // `new Type name` declares; `new Type(` and `new Type {` create.
        let q = p + 1;
        let mut e = q;
        while self.t.is_punct(e, b'.') && self.t.is_ident(e + 1) {
            e += 2;
        }
        if self.t.is_punct(e, b'<') {
            return true;
        }
        !(self.t.is_open(e, b'(') || self.t.is_open(e, b'{') || self.t.is_open(e, b'['))
    }

    /// A declaration may start at `i`: a member of a type, a declaration in a file or
    /// a namespace, a local function or a declaration of variables.
    fn declaration(&mut self, i: usize) -> Option<usize> {
        let top = *self.top();
        self.top().at_start = false;
        if self.t.is_semi(i) {
            self.top().at_start = true;
            return Some(i + 1);
        }
        let in_group = top.kind == FrameKind::Group;
        let in_class = top.kind == FrameKind::Class;
        let in_file = top.kind == FrameKind::File;
        let limit = top.close as usize;
        if in_file
            && self.t.is_open(i, b'[')
            && self.t.is_ident(i + 1)
            && self.t.is_punct(i + 2, b':')
        {
            let target = self.t.text(i + 1);
            if target == b"assembly" || target == b"module" {
                // `[assembly: A(..)]` stands alone; a declaration may follow it.
                let mut frame = self.frame_for(i, FrameKind::Group);
                frame.head = Head::Control;
                self.register(i, frame);
                self.skip(i + 1, i + 3);
                let mut q = i + 3;
                while self.t.is_ident(q) || self.t.is_punct(q, b'.') {
                    q += 1;
                }
                self.skip(i + 3, q);
                return Some(i);
            }
        }
        let attributed = if in_group {
            i
        } else {
            self.attributes(i, false)
        };
        let mut p = self.modifiers(attributed);
        if p >= limit {
            return None;
        }
        // Statements that start with a keyword.
        if !in_class && !in_group && self.t.is_ident(p) {
            let word = self.t.text(p);
            if word == b"await"
                && (self.t.is_word(p + 1, b"using") || self.t.is_word(p + 1, b"foreach"))
            {
                p += 1;
            }
            if self.t.is_word(p, b"using") {
                if self.t.is_open(p + 1, b'(') {
                    return None;
                }
                if in_file
                    && attributed == i
                    && let Some(next) = self.using_directive(i, p)
                {
                    return Some(next);
                }
                // `using var x = ..;`
                p += 1;
            } else if matches!(word, b"get" | b"set" | b"init" | b"add" | b"remove") {
                // An accessor.
                if self.t.is_open(p + 1, b'{') {
                    let frame = self.frame_for(p + 1, FrameKind::Block);
                    self.register(p + 1, frame);
                }
                if attributed > i {
                    self.attributes(i, true);
                }
                return if self.t.is_open(p + 1, b'{')
                    || self.t.is_semi(p + 1)
                    || self.t.is_pair(p + 1, b'=', b'>')
                {
                    Some(if attributed > i { i } else { p + 1 })
                } else {
                    None
                };
            } else if word == b"global"
                && self.t.is_word(p + 1, b"using")
                && in_file
                && let Some(next) = self.using_directive(i, p + 1)
            {
                return Some(next);
            }
        }
        if !in_group {
            if self.t.is_word(p, b"namespace") {
                return self.namespace(i, p);
            }
            if self.t.is_word(p, b"extern") && self.t.is_word(p + 1, b"alias") {
                self.top().at_start = true;
                let mut q = p + 2;
                while q < limit && !self.t.is_semi(q) {
                    q += 1;
                }
                return Some(q);
            }
            if let Some((kind, name)) = self.type_keyword(p) {
                return self.type_decl(i, p, kind, name);
            }
            if self.t.is_word(p, b"delegate") {
                let q = self.ty(p + 1, Mode::Quiet, 0);
                if q > p + 1 && self.t.is_ident(q) {
                    return self.delegate(i, p, q);
                }
                return None;
            }
            if self.t.is_word(p, b"event") {
                return self.typed(i, p + 1, top, true);
            }
            if self.t.is_word(p, b"const") {
                return self.typed(i, p + 1, top, false);
            }
            if in_class
                && self.t.is_punct(p, b'~')
                && self.t.is_ident(p + 1)
                && self.t.is_open(p + 2, b'(')
            {
                // A destructor: no symbol.
                self.attributes(i, true);
                self.skip(p, p + 2);
                let after = self.t.after_group(p + 2);
                if self.t.is_open(after, b'{') {
                    let frame = self.frame_for(after, FrameKind::Block);
                    self.register(after, frame);
                }
                return Some(i);
            }
            if in_class
                && (self.t.is_word(p, b"implicit") || self.t.is_word(p, b"explicit"))
                && self.t.is_word(p + 1, b"operator")
            {
                let mut q = p + 2;
                if self.t.is_word(q, b"checked") {
                    q += 1;
                }
                let after = self.ty(q, Mode::Full, 0);
                if self.t.is_open(after, b'(') {
                    self.attributes(i, true);
                    self.skip(p, after);
                    self.member_tail(after);
                    return Some(i);
                }
                return None;
            }
        }
        if !self.t.is_ident(p) && !self.t.is_open(p, b'(') {
            return None;
        }
        self.typed(i, p, top, false)
    }

    /// What follows the parameters at `open` of a member that is no symbol: its
    /// parameters are read and its body is a block.
    fn member_tail(&mut self, open: usize) {
        self.parameters(open, false);
        let limit = self.top().close as usize;
        let mut e = self.t.after_group(open);
        while e < limit && !self.t.is_semi(e) && !self.t.is_pair(e, b'=', b'>') {
            if self.t.is_open(e, b'{') {
                let frame = self.frame_for(e, FrameKind::Block);
                self.register(e, frame);
                break;
            }
            e = if self.t.kind(e) == Some(Kind::Open) {
                self.t.after_group(e)
            } else {
                e + 1
            };
        }
    }

    /// `using A.B;`, `using static A.B;`, `using X = A.B;` with `using` at `p` and
    /// the declaration starting at `start`: the token after it.
    fn using_directive(&mut self, start: usize, p: usize) -> Option<usize> {
        let mut q = p + 1;
        if self.t.is_word(q, b"static") || self.t.is_word(q, b"unsafe") {
            q += 1;
        }
        let mut alias = NO;
        if self.t.is_ident(q) && self.t.is_punct(q + 1, b'=') && !self.t.is_punct(q + 2, b'=') {
            alias = q as u32;
            q += 2;
        }
        let first = q;
        if !self.t.is_ident(q) {
            return None;
        }
        let mut depth = 0u32;
        while q < self.t.n() && !self.t.is_semi(q) {
            let fits = match self.t.kind(q) {
                Some(Kind::Ident) => q == first || !self.t.is_ident(q - 1) || depth > 0,
                Some(Kind::Punct) => {
                    let b = self.t.byte(q);
                    if b == b'<' {
                        depth += 1;
                    }
                    if b == b'>' {
                        depth = depth.saturating_sub(1);
                    }
                    matches!(b, b'.' | b':' | b'<' | b'>' | b',' | b'?')
                }
                Some(Kind::Open) => self.t.byte(q) == b'[' && self.t.is_close(q + 1, b']'),
                Some(Kind::Close) => self.t.byte(q) == b']',
                _ => false,
            };
            if !fits {
                return None;
            }
            q += 1;
        }
        if !self.t.is_semi(q) || q == first {
            return None;
        }
        let mut name = String::new();
        push_compact(
            &mut name,
            self.out.text(self.t.start(first), self.t.end(q - 1)),
        );
        if self.t.is_pair(first + 1, b':', b':') && first + 4 == q {
            // `global::A.B` is no name to the reference: the alias is all it finds.
            name.clear();
            if alias != NO {
                push_bytes(&mut name, self.t.text(alias as usize));
            }
            alias = NO;
        }
        if alias != NO {
            let written = self.t.text(alias as usize);
            if written != name.as_bytes() {
                name.push_str(" as ");
                push_bytes(&mut name, written);
            }
        }
        if !name.is_empty() {
            self.out.add_ref(
                RefKind::Import,
                name.as_bytes(),
                self.t.start(start),
                self.t.end(q),
            );
        }
        self.top().at_start = true;
        Some(q + 1)
    }

    fn namespace(&mut self, start: usize, p: usize) -> Option<usize> {
        let first = p + 1;
        let mut q = first;
        while self.t.is_ident(q) || self.t.is_punct(q, b'.') {
            q += 1;
        }
        if q == first {
            return None;
        }
        let mut name = String::new();
        push_compact(
            &mut name,
            self.out.text(self.t.start(first), self.t.end(q - 1)),
        );
        let (begin, doc) = self.begin(start);
        if self.t.is_open(q, b'{') {
            let mut end = self.t.group_end(q);
            let after = self.t.after_group(q);
            if self.t.is_closed(q) && self.t.is_semi(after) {
                self.skip(after, after + 1);
                end = self.t.end(after);
            }
            let id = self.out.add_sym(Decl {
                kind: SymKind::Module,
                name: name.as_bytes(),
                start: begin,
                end,
                sig_start: begin,
                sig_end: self.t.start(q),
                doc,
                scope: Some(ScopeKind::Module),
            });
            if id.is_some() {
                self.open_scope(self.t.after_group(q));
            }
            let frame = self.frame_for(q, FrameKind::File);
            self.register(q, frame);
            return Some(q);
        }
        if self.t.is_semi(q) {
            // File-scoped: the rest of the file.
            let n = self.t.n();
            // It covers what is left of its parent: the file, the `#if` it is in (to
            // the end of `#endif`), or the `#else` or `#elif` it is in (to the last
            // token before `#endif`).
            let mut end = self.out.src.len() as u32;
            let mut end_tok = n;
            if self.frames.len() > 1 {
                // Inside braces, in broken code: to their end.
                let close = self.top().close as usize;
                end_tok = close;
                if close < n {
                    end = self.t.end(close);
                }
            }
            let at = self.directives.partition_point(|d| d.0 < self.t.start(p));
            let mut stack: Vec<u8> = Vec::new();
            let mut d = 0;
            while d < at {
                match self.directives[d].1 {
                    b'i' => stack.push(b'i'),
                    b'e' => {
                        if let Some(top) = stack.last_mut() {
                            *top = b'e';
                        }
                    }
                    b'n' => {
                        stack.pop();
                    }
                    _ => {}
                }
                d += 1;
            }
            if let Some(branch) = stack.last().copied() {
                let mut depth = 0u32;
                while d < self.directives.len() {
                    let (offset, what) = self.directives[d];
                    if what == b'i' {
                        depth += 1;
                    } else if what == b'n' {
                        if depth == 0 {
                            end_tok = self.t.toks.partition_point(|t| t.start < offset);
                            if branch == b'i' {
                                end = self.directive_end(offset);
                            } else if end_tok > 0 {
                                end = self.t.end(end_tok - 1);
                            }
                            break;
                        }
                        depth -= 1;
                    }
                    d += 1;
                }
            }
            // Never past what it is declared in.
            if let Some(outer) = self.ends.last().copied() {
                let outer = outer as usize;
                if outer > 0 && outer <= n && self.t.end(outer - 1) < end {
                    end = self.t.end(outer - 1);
                    end_tok = outer;
                }
            }
            let id = self.out.add_sym(Decl {
                kind: SymKind::Module,
                name: name.as_bytes(),
                start: begin,
                end,
                sig_start: begin,
                sig_end: self.t.end(q),
                doc,
                scope: Some(ScopeKind::Module),
            });
            if id.is_some() {
                self.open_scope(end_tok);
            }
            self.top().at_start = true;
            return Some(q + 1);
        }
        None
    }

    /// The keyword of a type declaration at `p`: its kind and the token of its name.
    fn type_keyword(&self, p: usize) -> Option<(SymKind, usize)> {
        if !self.t.is_ident(p) {
            return None;
        }
        let found = match self.t.text(p) {
            b"class" => (SymKind::Class, p + 1),
            b"struct" => (SymKind::Struct, p + 1),
            b"interface" => (SymKind::Interface, p + 1),
            b"enum" => (SymKind::Enum, p + 1),
            b"record" => {
                if self.t.is_word(p + 1, b"struct") || self.t.is_word(p + 1, b"class") {
                    (SymKind::Class, p + 2)
                } else {
                    let after = p + 2;
                    let shaped = self.t.is_ident(p + 1)
                        && (self.t.is_open(after, b'(')
                            || self.t.is_open(after, b'{')
                            || self.t.is_punct(after, b'<')
                            || self.t.is_punct(after, b':')
                            || self.t.is_semi(after)
                            || self.t.is_word(after, b"where"));
                    if !shaped {
                        return None;
                    }
                    (SymKind::Class, p + 1)
                }
            }
            _ => return None,
        };
        if !self.t.is_ident(found.1) {
            return None;
        }
        Some(found)
    }

    fn type_decl(
        &mut self,
        start: usize,
        keyword: usize,
        kind: SymKind,
        name: usize,
    ) -> Option<usize> {
        let limit = self.top().close as usize;
        let mut e = name + 1;
        let mut body = NO;
        let mut semi = NO;
        while e < limit {
            if self.t.is_open(e, b'{') {
                body = e as u32;
                break;
            }
            if self.t.is_semi(e) {
                semi = e as u32;
                break;
            }
            e = if self.t.kind(e) == Some(Kind::Open) {
                self.t.after_group(e)
            } else {
                e + 1
            };
        }
        if body == NO && semi == NO {
            return None;
        }
        let (end, end_tok, sig_end, stop) = if body != NO {
            let b = body as usize;
            let after = self.t.after_group(b);
            if self.t.is_closed(b) && self.t.is_semi(after) && after < limit {
                // `class C { };`: the `;` is part of it.
                self.skip(after, after + 1);
                (self.t.end(after), after + 1, self.t.start(b), b)
            } else {
                (self.t.group_end(b), after, self.t.start(b), b)
            }
        } else {
            let s = semi as usize;
            (self.t.end(s), s + 1, self.t.end(s), s)
        };
        let (begin, doc) = self.begin(start);
        let id = self.out.add_sym(Decl {
            kind,
            name: self.t.text(name),
            start: begin,
            end,
            sig_start: begin,
            sig_end,
            doc,
            scope: Some(ScopeKind::Type),
        });
        if id.is_some() {
            self.open_scope(end_tok);
        }
        self.attributes(start, true);
        self.skip(keyword, name + 1);
        let mut h = name + 1;
        let params = self.type_params(h);
        if params > h {
            self.skip(h, params);
            h = params;
        }
        if self.t.is_open(h, b'(') {
            // A primary constructor.
            self.parameters(h, false);
            h = self.t.after_group(h);
        }
        if self.t.is_punct(h, b':') {
            // The bases; the arguments of one are read by the loop.
            h += 1;
            loop {
                let next = self.ty(h, Mode::Full, 0);
                if next == h {
                    break;
                }
                self.skip(h, next);
                h = next;
                if self.t.is_open(h, b'(') {
                    h = self.t.after_group(h);
                }
                if self.t.is_punct(h, b',') {
                    h += 1;
                } else {
                    break;
                }
            }
        }
        self.constraints(h, stop);
        if body != NO {
            let frame_kind = if kind == SymKind::Enum {
                FrameKind::Enum
            } else {
                FrameKind::Class
            };
            let frame = self.frame_for(body as usize, frame_kind);
            self.register(body as usize, frame);
        } else {
            self.top().at_start = false;
        }
        Some(start)
    }

    /// `delegate Ret Name<T>(..) where ..;` with the keyword at `p` and the name at
    /// `name`.
    fn delegate(&mut self, start: usize, p: usize, name: usize) -> Option<usize> {
        let limit = self.top().close as usize;
        let mut open = name + 1;
        let params = self.type_params(open);
        if params > open {
            open = params;
        }
        if !self.t.is_open(open, b'(') {
            return None;
        }
        let mut e = self.t.after_group(open);
        while e < limit && !self.t.is_semi(e) {
            e = if self.t.kind(e) == Some(Kind::Open) {
                self.t.after_group(e)
            } else {
                e + 1
            };
        }
        let end = if self.t.is_semi(e) {
            self.t.end(e)
        } else {
            self.t.end(e - 1)
        };
        let (begin, doc) = self.begin(start);
        self.out.add_sym(Decl {
            kind: SymKind::Type,
            name: self.t.text(name),
            start: begin,
            end,
            sig_start: begin,
            sig_end: end,
            doc,
            scope: None,
        });
        self.attributes(start, true);
        self.ty(p + 1, Mode::Full, 0);
        self.skip(p, open);
        self.parameters(open, false);
        self.constraints(self.t.after_group(open), e);
        Some(start)
    }

    /// The name of a member from `p`, perhaps `IFace<T>.Name`: the token of the name
    /// and the token after it and its type parameters. With `emit`, the type
    /// arguments of the interface are recorded.
    fn member_name(&mut self, p: usize, emit: bool) -> Option<(usize, usize)> {
        if !self.t.is_ident(p) || (is_keyword(self.t.text(p)) && !self.t.is_word(p, b"this")) {
            return None;
        }
        let mut name = p;
        let mut after = p + 1;
        loop {
            if self.t.is_punct(after, b'<') {
                if let Some(end) = self.type_args(after, Mode::Quiet, 0)
                    && self.t.is_punct(end, b'.')
                    && self.t.is_ident(end + 1)
                {
                    // The type arguments of an interface.
                    if emit {
                        self.type_args(after, Mode::Full, 0);
                    }
                    name = end + 1;
                    after = end + 2;
                    continue;
                }
                let params = self.type_params(after);
                if params > after {
                    return Some((name, params));
                }
                return Some((name, after));
            }
            if self.t.is_punct(after, b'.') && self.t.is_ident(after + 1) {
                name = after + 1;
                after += 2;
                continue;
            }
            return Some((name, after));
        }
    }

    /// A member or a statement that starts with a type: a method, a constructor, a
    /// property, fields, a local function or local variables. `start` is its first
    /// token and `p` the token after its modifiers.
    fn typed(&mut self, start: usize, p: usize, top: Frame, event: bool) -> Option<usize> {
        let in_class = top.kind == FrameKind::Class;
        let in_group = top.kind == FrameKind::Group;
        let limit = top.close as usize;
        if in_class
            && self.t.is_ident(p)
            && self.t.is_open(p + 1, b'(')
            && !is_keyword(self.t.text(p))
        {
            // A constructor.
            return self.method(start, p, p, p, p + 1, SymKind::Method);
        }
        if !in_group && self.t.is_ident(p) {
            let word = self.t.text(p);
            let excluded = (is_keyword(word) && !is_predefined(word))
                || (!in_class
                    && matches!(word, b"await" | b"yield" | b"nameof" | b"not" | b"when")
                    && !self.t.is_punct(p + 1, b'.'));
            if excluded {
                return None;
            }
        }
        let named = self.ty(p, Mode::Quiet, 0);
        if named == p || named >= limit {
            return None;
        }
        if self.t.is_open(p, b'(')
            && (self.t.is_punct(named, b'=') && !self.t.is_punct(named + 1, b'='))
            && !in_class
        {
            // `(A a, B b) = ..`: a declaration when every part has a name.
            if self.tuple_names(p) {
                self.ty(p, Mode::Full, 0);
                self.skip(p, named);
                return Some(start);
            }
            return None;
        }
        if in_class && self.t.is_word(named, b"operator") {
            let mut q = named + 1;
            while q < limit && !self.t.is_open(q, b'(') && self.t.kind(q) == Some(Kind::Punct)
                || self.t.is_word(q, b"checked")
                || self.t.is_word(q, b"true")
                || self.t.is_word(q, b"false")
            {
                q += 1;
            }
            if self.t.is_open(q, b'(') {
                self.attributes(start, true);
                self.ty(p, Mode::Full, 0);
                self.skip(p, q);
                self.member_tail(q);
                return Some(start);
            }
            return None;
        }
        let (name, after) = self.member_name(named, false)?;
        if after > limit {
            return None;
        }
        if self.t.is_word(name, b"this") {
            // An indexer: no symbol.
            if in_class && self.t.is_open(after, b'[') {
                self.attributes(start, true);
                self.ty(p, Mode::Full, 0);
                self.member_name(named, true);
                self.skip(p, after);
                self.parameters(after, false);
                let brace = self.t.after_group(after);
                if self.t.is_open(brace, b'{') {
                    let frame = self.frame_for(brace, FrameKind::Block);
                    self.register(brace, frame);
                }
                return Some(start);
            }
            return None;
        }
        if is_keyword(self.t.text(name)) {
            return None;
        }
        if self.t.is_open(after, b'(') && !in_group && !event {
            if in_class {
                return self.method(start, p, named, name, after, SymKind::Method);
            }
            // A local function has a body.
            let mut e = self.t.after_group(after);
            while self.t.is_word(e, b"where") {
                while e < limit
                    && !self.t.is_open(e, b'{')
                    && !self.t.is_pair(e, b'=', b'>')
                    && !self.t.is_semi(e)
                {
                    e += 1;
                }
            }
            // With a body, or declared only: `static extern int F(int x);`.
            if self.t.is_closed(after)
                && (self.t.is_open(e, b'{') || self.t.is_pair(e, b'=', b'>') || self.t.is_semi(e))
            {
                // In the braces of a namespace it is a method to the reference.
                let member = top.kind == FrameKind::File && self.frames.len() > 1;
                let kind = if member {
                    SymKind::Method
                } else {
                    SymKind::Function
                };
                return self.method(start, p, named, name, after, kind);
            }
            return None;
        }
        let heads = top.head == Head::Declares || top.head == Head::Each;
        if in_group
            && top.head == Head::Each
            && self.t.is_punct(p + 1, b'<')
            && named > p + 2
            && self.t.is_punct(named - 1, b'>')
        {
            // `foreach (A<B> x in ..)`: the reference grammar reads comparisons
            // when the type arguments are plain names without a comma.
            let mut q = p + 2;
            let mut plain = true;
            while q + 1 < named {
                let name = self.t.is_ident(q) && !is_keyword(self.t.text(q));
                if !(name
                    || self.t.is_punct(q, b'.')
                    || self.t.is_punct(q, b'<')
                    || self.t.is_punct(q, b'>'))
                {
                    plain = false;
                }
                q += 1;
            }
            if plain {
                return None;
            }
        }
        let property = self.t.is_open(after, b'{') || self.t.is_pair(after, b'=', b'>');
        if property && in_class && after == name + 1 {
            return self.property(start, p, named, name, event);
        }
        let declares = self.t.is_semi(after)
            || self.t.is_punct(after, b',')
            || (self.t.is_punct(after, b'=')
                && !self.t.is_punct(after + 1, b'=')
                && !self.t.is_punct(after + 1, b'>'))
            || (in_group && heads && self.t.is_word(after, b"in"))
            || (in_group && heads && after == limit);
        if !declares || after != name + 1 || name != named {
            return None;
        }
        // Fields, or local variables.
        let mut names: Vec<u32> = Vec::new();
        names.push(name as u32);
        let (stop, ended) = if in_group {
            (after, false)
        } else {
            self.declarators(name, limit, &mut names)
        };
        if in_class && self.out.in_type() {
            let end = if ended {
                self.t.end(stop)
            } else if stop > 0 {
                self.t.end(stop - 1)
            } else {
                self.t.end(name)
            };
            // The reference visits the declarators, which no comment stands before.
            let (begin, _) = self.begin(start);
            for at in &names {
                self.out.add_sym(Decl {
                    kind: SymKind::Field,
                    name: self.t.text(*at as usize),
                    start: begin,
                    end,
                    sig_start: begin,
                    sig_end: end,
                    doc: None,
                    scope: None,
                });
            }
        }
        if !in_group {
            self.attributes(start, true);
        }
        self.ty(p, Mode::Full, 0);
        self.skip(p, name + 1);
        Some(start)
    }

    /// True when every part of the tuple at `open` is `Type name`.
    fn tuple_names(&mut self, open: usize) -> bool {
        let close = self.t.mate_of(open);
        let mut e = open + 1;
        loop {
            let next = self.ty(e, Mode::Quiet, 0);
            if next == e || !self.t.is_ident(next) {
                return false;
            }
            e = next + 1;
            if self.t.is_punct(e, b',') {
                e += 1;
                continue;
            }
            return e == close;
        }
    }

    /// The names after the first of `Type a = .., b;` and the token of its `;`.
    fn declarators(&mut self, first: usize, limit: usize, names: &mut Vec<u32>) -> (usize, bool) {
        let mut e = first + 1;
        while e < limit {
            match self.t.kind(e) {
                Some(Kind::Semi) => return (e, true),
                Some(Kind::Open) => {
                    e = self.t.after_group(e);
                    continue;
                }
                Some(Kind::Str) => {
                    e = self.after_string(e);
                    continue;
                }
                Some(Kind::Punct) => {
                    let b = self.t.byte(e);
                    if b == b'<'
                        && let Some(after) = self.type_args(e, Mode::Quiet, 0)
                    {
                        e = after;
                        continue;
                    }
                    if b == b',' && self.t.is_ident(e + 1) {
                        let after = e + 2;
                        let declares = self.t.is_semi(after)
                            || self.t.is_punct(after, b',')
                            || (self.t.is_punct(after, b'=')
                                && !self.t.is_punct(after + 1, b'=')
                                && !self.t.is_punct(after + 1, b'>'));
                        if declares && names.len() < 4096 {
                            names.push(e as u32 + 1);
                        }
                    }
                }
                _ => {}
            }
            e += 1;
        }
        (limit, false)
    }

    /// A property: first token `start`, type at `ty`, name chain at `named`, name at
    /// `name`.
    fn property(
        &mut self,
        start: usize,
        ty: usize,
        named: usize,
        name: usize,
        event: bool,
    ) -> Option<usize> {
        let limit = self.top().close as usize;
        let after = name + 1;
        // Where it ends: after the accessors and an initialiser, or at the `;` of `=> ..;`.
        let mut e = after;
        let mut end_tok;
        if self.t.is_open(after, b'{') {
            e = self.t.after_group(after);
            end_tok = e;
            if self.t.is_punct(e, b'=')
                && !self.t.is_punct(e + 1, b'=')
                && !self.t.is_punct(e + 1, b'>')
            {
                while e < limit && !self.t.is_semi(e) {
                    e = if self.t.kind(e) == Some(Kind::Open) {
                        self.t.after_group(e)
                    } else {
                        e + 1
                    };
                }
                end_tok = if self.t.is_semi(e) { e + 1 } else { e };
            }
        } else {
            while e < limit && !self.t.is_semi(e) {
                e = if self.t.kind(e) == Some(Kind::Open) {
                    self.t.after_group(e)
                } else {
                    e + 1
                };
            }
            end_tok = if self.t.is_semi(e) { e + 1 } else { e };
        }
        if end_tok > limit {
            end_tok = limit;
        }
        let end = if end_tok > 0 {
            self.t.end(end_tok - 1)
        } else {
            self.t.end(name)
        };
        if self.out.in_type() && !event {
            let (begin, doc) = self.begin(start);
            self.out.add_sym(Decl {
                kind: SymKind::Field,
                name: self.t.text(name),
                start: begin,
                end,
                sig_start: begin,
                sig_end: self.t.end(name),
                doc,
                scope: None,
            });
        }
        self.attributes(start, true);
        self.ty(ty, Mode::Full, 0);
        self.member_name(named, true);
        self.skip(ty, name + 1);
        if self.t.is_open(after, b'{') {
            let frame = self.frame_for(after, FrameKind::Block);
            self.register(after, frame);
        }
        Some(start)
    }

    /// A method, constructor or local function: first token `start`, return type at
    /// `ret` (equal to `named` for a constructor), name chain at `named`, name at
    /// `name` and parameters at `open`.
    fn method(
        &mut self,
        start: usize,
        ret: usize,
        named: usize,
        name: usize,
        open: usize,
        kind: SymKind,
    ) -> Option<usize> {
        let limit = self.top().close as usize;
        let mut e = self.t.after_group(open);
        let mut body = NO;
        let mut arrow = NO;
        let mut semi = NO;
        while e < limit {
            if self.t.is_open(e, b'{') {
                body = e as u32;
                break;
            }
            if self.t.is_pair(e, b'=', b'>') {
                arrow = e as u32;
                let mut s = e + 2;
                while s < limit && !self.t.is_semi(s) {
                    s = match self.t.kind(s) {
                        Some(Kind::Open) => self.t.after_group(s),
                        Some(Kind::Str) => self.after_string(s),
                        _ => s + 1,
                    };
                }
                if self.t.is_semi(s) {
                    semi = s as u32;
                }
                e = s;
                break;
            }
            if self.t.is_semi(e) {
                semi = e as u32;
                break;
            }
            e = if self.t.kind(e) == Some(Kind::Open) {
                self.t.after_group(e)
            } else {
                e + 1
            };
        }
        let header_end = if body != NO {
            body as usize
        } else if arrow != NO {
            arrow as usize
        } else {
            e
        };
        let (end, end_tok) = if body != NO {
            (
                self.t.group_end(body as usize),
                self.t.after_group(body as usize),
            )
        } else if semi != NO {
            (self.t.end(semi as usize), semi as usize + 1)
        } else {
            let last = if e > 0 { e - 1 } else { e };
            (self.t.end(last), e)
        };
        let sig_end = if body != NO || arrow != NO {
            self.t.start(header_end)
        } else {
            end
        };
        let (begin, mut doc) = self.begin(start);
        if kind == SymKind::Function && self.frames.len() == 1 {
            // A statement of the file wraps it, and the comments are that statement's.
            doc = None;
        }
        let id = self.out.add_sym(Decl {
            kind,
            name: self.t.text(name),
            start: begin,
            end,
            sig_start: begin,
            sig_end,
            doc,
            scope: Some(ScopeKind::Func),
        });
        if id.is_some() {
            self.open_scope(end_tok);
        }
        self.attributes(start, true);
        if named > ret {
            self.ty(ret, Mode::Full, 0);
        }
        self.member_name(named, true);
        self.skip(ret, open);
        self.parameters(open, false);
        self.constraints(self.t.after_group(open), header_end);
        if body != NO {
            let frame = self.frame_for(body as usize, FrameKind::Block);
            self.register(body as usize, frame);
        }
        Some(start)
    }

    /// One member of an enum, from token `i`.
    fn enum_member(&mut self, i: usize) -> Option<usize> {
        self.top().at_start = false;
        let limit = self.top().close as usize;
        let name = self.attributes(i, false);
        if !self.t.is_ident(name) || name >= limit {
            return None;
        }
        let mut e = name + 1;
        while e < limit && !self.t.is_punct(e, b',') {
            e = match self.t.kind(e) {
                Some(Kind::Open) => self.t.after_group(e),
                Some(Kind::Str) => self.after_string(e),
                _ => e + 1,
            };
        }
        if e > limit {
            e = limit;
        }
        let end = self.t.end(e - 1);
        let (begin, doc) = self.begin(i);
        self.out.add_sym(Decl {
            kind: SymKind::Const,
            name: self.t.text(name),
            start: begin,
            end,
            sig_start: begin,
            sig_end: end,
            doc,
            scope: None,
        });
        self.attributes(i, true);
        self.skip(name, name + 1);
        Some(i)
    }

    /// `catch (Type name)` and `catch (Type)`.
    fn catch_head(&mut self, i: usize) -> Option<usize> {
        let close = self.top().close as usize;
        self.top().at_start = false;
        let q = self.ty(i, Mode::Quiet, 0);
        if q == i {
            return None;
        }
        if q == close || (self.t.is_ident(q) && q + 1 == close) {
            self.ty(i, Mode::Full, 0);
            self.skip(i, close);
        }
        Some(i)
    }
}
