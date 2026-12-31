//! The Java scanner: tokens to symbols and references, as the reference's
//! `lang_java.rs` gives them.
//!
//! One loop over the tokens with a stack of frames, one per open bracket. Where a
//! member of a class or a statement starts, the scanner looks ahead to see what is
//! declared, adds the symbol (its extent is known then: to the `}` of its body or to
//! its `;`), reads the types of the header, and marks the tokens it has read (types
//! and declared names) to be stepped over. The loop then walks the header as it walks
//! any expression, which is how annotation arguments, initialisers and anonymous
//! classes inside them are read.
//!
//! Types are read by functions that call each other, to [`MAX_DEPTH`].

use crate::brace::{Kind, Toks};
use crate::java_lex::{is_keyword, is_primitive, lex};
use crate::model::{RefKind, SymKind};
use crate::out::{Decl, Handler, MAX_NAME_BYTES, Out, ScopeKind};
use crate::route::{http_method, is_client_call, is_grpc_method, normalize_route};
use crate::text::{push_bytes, push_compact, string_literal, sub};

/// Types nest at most this deep in the type reader.
const MAX_DEPTH: u32 = 40;

/// No token.
const NO: u32 = u32::MAX;

pub(crate) fn scan(out: &mut Out<'_>) {
    let lexed = lex(out.src);
    if lexed.broken {
        out.partial = true;
    }
    let src = out.src;
    let mut java = Java {
        out,
        t: Toks::new(src, lexed),
        frames: Vec::new(),
        ends: Vec::new(),
        bodies: Vec::new(),
        skips: Vec::new(),
        skip_at: 0,
        prefixes: Vec::new(),
        head: (NO, Head::None),
        dot_name: NO,
    };
    java.run();
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum FrameKind {
    /// The file: imports and type declarations.
    File,
    /// The body of a class, interface, enum or record, or of an anonymous class.
    Class,
    /// Statements.
    Block,
    /// Parentheses, square brackets, or the braces of an array.
    Group,
}

/// What the parentheses after a keyword hold.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Head {
    None,
    /// `if (..)`, `while (..)`, `switch (..)`, `synchronized (..)`: a statement follows.
    Control,
    /// `for (..)`: may start with a declaration.
    For,
    /// `try (..)`: declarations, apart by `;`.
    Try,
    /// `catch (..)`: types and a name.
    Catch,
}

#[derive(Clone, Copy)]
struct Frame {
    /// The token where the group ends.
    close: u32,
    /// The group has a closer of its own at `close`.
    own: bool,
    kind: FrameKind,
    /// A member, a statement or a declaration may start here.
    at_start: bool,
    /// `?` seen whose `:` has not come.
    ternary: u32,
    head: Head,
    /// After `case` or `default`, before its `:` or `->`.
    in_case: bool,
    /// For [`FrameKind::Class`]: an interface or annotation type, whose fields are
    /// constants.
    interface: bool,
    /// For [`FrameKind::Class`]: an enum body before the `;` that ends its constants.
    constants: bool,
    /// For [`FrameKind::Class`]: the body of a declaration; for [`FrameKind::Block`]:
    /// a block that is a statement. A statement may start after it.
    statement: bool,
}

/// An annotation among the modifiers of a declaration.
#[derive(Clone, Copy)]
struct Annotation {
    /// The token of its name, when the name is one word.
    name: u32,
    /// The `(` of its arguments, or `NO`.
    args: u32,
}

struct Java<'o, 'a> {
    out: &'o mut Out<'a>,
    t: Toks<'a>,
    frames: Vec<Frame>,
    /// The scopes that are open: the token each ends before, and whether it is a type.
    ends: Vec<(u32, bool)>,
    /// Braces whose meaning was decided when their declaration was read.
    bodies: Vec<(u32, Frame)>,
    /// Token ranges the loop steps over: types and names already read. Ascending.
    skips: Vec<(u32, u32)>,
    skip_at: usize,
    /// Per open type scope: the path of its `@RequestMapping`.
    prefixes: Vec<String>,
    /// The `(` that follows a control keyword, and which.
    head: (u32, Head),
    /// The name after `.<T>`: it is a member though `>` stands before it.
    dot_name: u32,
}

impl<'o, 'a> Java<'o, 'a> {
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
            interface: false,
            constants: false,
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
        self.end_scopes(n);
        while !self.ends.is_empty() {
            self.ends.pop();
            self.out.pop_scope();
        }
    }

    fn top(&mut self) -> &mut Frame {
        let last = self.frames.len() - 1;
        &mut self.frames[last]
    }

    fn end_scopes(&mut self, i: usize) {
        while let Some((end, is_type)) = self.ends.last().copied() {
            if end as usize > i {
                break;
            }
            self.ends.pop();
            self.out.pop_scope();
            if is_type {
                self.prefixes.pop();
            }
        }
    }

    /// Where the range that starts at or covers `i` ends.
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

    /// Pops the frames that end at token `i`. True when `i` is the closer of one and
    /// is used up.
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
                FrameKind::Block | FrameKind::Class => top.statement,
                FrameKind::Group => top.head != Head::None,
                FrameKind::File => false,
            };
            if after {
                let parent = self.top();
                if parent.kind != FrameKind::Group {
                    parent.at_start = true;
                }
            }
            if closed {
                return true;
            }
        }
    }

    fn push(&mut self, open: usize, kind: FrameKind) {
        let frame = Frame {
            close: self.t.mate_of(open) as u32,
            own: self.t.is_closed(open),
            kind,
            at_start: kind != FrameKind::Group,
            ternary: 0,
            head: Head::None,
            in_case: false,
            interface: false,
            constants: false,
            statement: false,
        };
        self.frames.push(frame);
    }

    fn step(&mut self, i: usize) -> usize {
        let top = *self.top();
        if top.at_start {
            let hooked = match top.kind {
                FrameKind::File => self.file_start(i),
                FrameKind::Class => {
                    if top.constants {
                        self.enum_constant(i)
                    } else {
                        self.member(i)
                    }
                }
                FrameKind::Block => self.local(i),
                FrameKind::Group => {
                    if top.head == Head::Catch {
                        self.catch_head(i)
                    } else {
                        self.local(i)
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
                top.at_start = top.kind != FrameKind::Group || top.head == Head::Try;
                if top.kind == FrameKind::Class {
                    top.constants = false;
                }
                i + 1
            }
            Some(Kind::Ident) => self.ident(i),
            Some(Kind::Str) => {
                self.see_string(i);
                i + 1
            }
            Some(Kind::Open) => self.open(i),
            Some(Kind::Punct) => self.punct(i),
            Some(Kind::Close) => {
                // A closer that closes nothing: what follows starts anew.
                let top = self.top();
                if top.kind != FrameKind::Group {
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
            b'@' => {
                // An annotation: its name is no reference; its arguments are read on.
                let mut p = i + 1;
                if self.t.is_ident(p) {
                    p += 1;
                    while self.t.is_punct(p, b'.') && self.t.is_ident(p + 1) {
                        p += 2;
                    }
                }
                p
            }
            b'?' => {
                let top = self.top();
                top.ternary = top.ternary.saturating_add(1);
                i + 1
            }
            b':' => {
                if self.t.is_punct(i + 1, b':') && self.t.adjacent(i) {
                    // A method reference names no call; `X::<T>name` has types.
                    let mut q = i + 2;
                    if let Some(after) = self.type_args(q, true, 0) {
                        q = after;
                    }
                    return if self.t.is_ident(q) { q + 1 } else { q };
                }
                let top = self.top();
                if top.ternary > 0 {
                    top.ternary -= 1;
                } else if top.kind == FrameKind::Block {
                    top.at_start = true;
                    top.in_case = false;
                }
                i + 1
            }
            b'-' => {
                if self.t.is_punct(i + 1, b'>') && self.t.adjacent(i) {
                    let top = self.top();
                    if top.kind == FrameKind::Block && top.in_case {
                        top.at_start = true;
                        top.in_case = false;
                    }
                    return i + 2;
                }
                i + 1
            }
            b',' => {
                let top = self.top();
                if top.kind == FrameKind::Class && top.constants {
                    top.at_start = true;
                }
                i + 1
            }
            b'.' => {
                if self.t.is_punct(i + 1, b'<') {
                    // `x.<T>name(..)`.
                    if let Some(after) = self.type_args(i + 1, false, 0)
                        && self.t.is_ident(after)
                    {
                        self.type_args(i + 1, true, 0);
                        self.dot_name = after as u32;
                        return after;
                    }
                }
                i + 1
            }
            _ => i + 1,
        }
    }

    fn ident(&mut self, i: usize) -> usize {
        let word = self.t.text(i);
        let dotted = (i > 0 && self.t.is_punct(i - 1, b'.')) || self.dot_name == i as u32;
        if is_keyword(word) && !matches!(word, b"this" | b"super") {
            if dotted {
                return i + 1;
            }
            return self.keyword(i);
        }
        if dotted {
            if self.t.is_open(i + 1, b'(') {
                let mut name = String::from(".");
                push_bytes(&mut name, word);
                self.call(name.as_bytes(), i);
            }
            return i + 1;
        }
        // A chain of names: `a`, `a.b.c`, `this.x`.
        let mut last = i;
        let mut parts: usize = 1;
        loop {
            if !self.t.is_punct(last + 1, b'.') {
                break;
            }
            let next = last + 2;
            if self.t.is_ident(next) {
                let text = self.t.text(next);
                if text == b"super"
                    && self.t.is_punct(next + 1, b'.')
                    && self.t.is_ident(next + 2)
                    && self.t.is_open(next + 3, b'(')
                {
                    // `Type.super.name(..)` is a call of `Type.name`.
                    self.call_chain(i, last, parts, next + 2);
                    return next + 3;
                }
                if is_keyword(text) && !matches!(text, b"this" | b"super") {
                    break;
                }
                last = next;
                parts += 1;
                continue;
            }
            if self.t.is_punct(next, b'<') {
                // `a.<T>name(..)`.
                if let Some(after) = self.type_args(next, false, 0)
                    && self.t.is_ident(after)
                    && self.t.is_open(after + 1, b'(')
                {
                    self.type_args(next, true, 0);
                    self.call_chain(i, last, parts, after);
                    return after + 1;
                }
            }
            break;
        }
        if self.t.is_open(last + 1, b'(') {
            if parts == 1 {
                // `this(..)` and `super(..)` are no calls, and `yield (x)` is a statement.
                if !matches!(word, b"this" | b"super" | b"yield") {
                    self.call(word, i);
                }
            } else {
                // The receiver is all but the last name.
                self.call_chain(i, last - 2, parts - 1, last);
            }
            return last + 1;
        }
        // `Name.class`, `a.b.Name.class`, `Name[].class`.
        let mut q = last + 1;
        while self.t.is_open(q, b'[') && self.t.is_close(q + 1, b']') {
            q += 2;
        }
        if self.t.is_punct(q, b'.') && self.t.is_word(q + 1, b"class") {
            self.type_ref(i, last);
            return q + 2;
        }
        if q > last + 1 && self.t.is_pair(q, b':', b':') {
            // `Name[]::new`.
            self.type_ref(i, last);
            return q;
        }
        if self.t.is_punct(last + 1, b'<') {
            // `Name<A>::new`.
            if let Some(after) = self.type_args(last + 1, false, 0)
                && self.t.is_pair(after, b':', b':')
            {
                self.type_ref(i, last);
                self.type_args(last + 1, true, 0);
                return after;
            }
        }
        last + 1
    }

    /// A call of the method at token `name` on the receiver `first..=last`, which has
    /// `parts` names.
    fn call_chain(&mut self, first: usize, last: usize, parts: usize, name: usize) {
        let mut full = String::new();
        if parts <= 3 {
            push_compact(
                &mut full,
                self.out.text(self.t.start(first), self.t.end(last)),
            );
        }
        full.push('.');
        push_bytes(&mut full, self.t.text(name));
        self.call(full.as_bytes(), name);
    }

    /// Records a call named `name` at token `at`, and the URL its first argument is.
    fn call(&mut self, name: &[u8], at: usize) {
        self.out
            .add_ref(RefKind::Call, name, self.t.start(at), self.t.end(at));
        let open = at + 1;
        let first = open + 1;
        if !self.t.is_open(open, b'(') || self.t.kind(first) != Some(Kind::Str) {
            return;
        }
        let alone = self.t.is_punct(first + 1, b',') || first + 1 == self.t.mate_of(open);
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

    /// A string that is a full gRPC method name is a call of that service wherever it
    /// stands.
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

    fn keyword(&mut self, i: usize) -> usize {
        let word = self.t.text(i);
        match word {
            b"new" => self.creation(i),
            b"instanceof" => {
                let mut p = i + 1;
                if self.t.is_word(p, b"final") {
                    p += 1;
                }
                let named = self.ty(p, false, 0);
                if named > p && self.t.is_open(named, b'(') {
                    // A record pattern: the record is no reference, its parts are.
                    self.parameters(named, false);
                    return named;
                }
                let q = self.ty(p, true, 0);
                if q > p {
                    // A pattern's variable.
                    if self.t.is_ident(q) && !is_keyword(self.t.text(q)) {
                        return q + 1;
                    }
                    return q;
                }
                i + 1
            }
            b"case" => {
                let top = self.top();
                if top.kind == FrameKind::Block {
                    top.in_case = true;
                }
                // A type pattern `case Type name`, or a record pattern `case Type(..)`.
                let p = i + 1;
                let q = self.ty(p, false, 0);
                if q > p && self.t.is_open(q, b'(') {
                    self.parameters(q, false);
                    self.skip(p, q);
                } else if q > p && self.t.is_ident(q) && !is_keyword(self.t.text(q)) {
                    let after = q + 1;
                    let binds = self.t.is_pair(after, b'-', b'>')
                        || self.t.is_punct(after, b':')
                        || self.t.is_punct(after, b',')
                        || self.t.is_word(after, b"when");
                    if binds {
                        self.ty(p, true, 0);
                        self.skip(p, q + 1);
                    }
                }
                i + 1
            }
            b"default" => {
                let labels = self.t.is_punct(i + 1, b':') || self.t.is_pair(i + 1, b'-', b'>');
                let top = self.top();
                if top.kind == FrameKind::Block && labels {
                    top.in_case = true;
                }
                i + 1
            }
            b"else" | b"do" | b"finally" => {
                let top = self.top();
                if top.kind == FrameKind::Block {
                    top.at_start = true;
                }
                i + 1
            }
            b"try" => {
                if self.t.is_open(i + 1, b'(') {
                    self.head = (i as u32 + 1, Head::Try);
                } else {
                    let top = self.top();
                    if top.kind == FrameKind::Block {
                        top.at_start = true;
                    }
                }
                i + 1
            }
            b"if" | b"while" | b"switch" | b"synchronized" => {
                if self.t.is_open(i + 1, b'(') {
                    self.head = (i as u32 + 1, Head::Control);
                }
                i + 1
            }
            b"for" => {
                if self.t.is_open(i + 1, b'(') {
                    self.head = (i as u32 + 1, Head::For);
                }
                i + 1
            }
            b"catch" => {
                if self.t.is_open(i + 1, b'(') {
                    self.head = (i as u32 + 1, Head::Catch);
                }
                i + 1
            }
            _ => i + 1,
        }
    }

    /// `new Type(..)`, `new Type[..]`, `new Type(..) { .. }`.
    fn creation(&mut self, i: usize) -> usize {
        let mut p = i + 1;
        p = self.after_annotations(p);
        if self.t.is_punct(p, b'<') {
            match self.type_args(p, true, 0) {
                Some(after) => p = after,
                None => return i + 1,
            }
        }
        if !self.t.is_ident(p) {
            return i + 1;
        }
        if is_keyword(self.t.text(p)) {
            return p + 1;
        }
        let first = p;
        let mut last = p;
        while self.t.is_punct(last + 1, b'.')
            && self.t.is_ident(last + 2)
            && !is_keyword(self.t.text(last + 2))
        {
            last += 2;
        }
        let mut after = last + 1;
        let mut args = NO;
        if self.t.is_punct(after, b'<')
            && let Some(end) = self.type_args(after, false, 0)
        {
            args = after as u32;
            after = end;
        }
        if self.t.is_open(after, b'(') {
            let mut name = String::new();
            push_compact(
                &mut name,
                self.out.text(self.t.start(first), self.t.end(last)),
            );
            let end = if after > 0 {
                self.t.end(after - 1)
            } else {
                self.t.end(last)
            };
            self.out
                .add_ref(RefKind::Call, name.as_bytes(), self.t.start(first), end);
            if last > first {
                self.type_ref(first, last);
            }
            if args != NO {
                self.type_args(args as usize, true, 0);
            }
            // The body of an anonymous class.
            let close = self.t.mate_of(after);
            if self.t.is_closed(after) && self.t.is_open(close + 1, b'{') {
                let mut frame = self.frame_for(close + 1, FrameKind::Class);
                frame.statement = false;
                self.bodies.push((close as u32 + 1, frame));
            }
            return after;
        }
        if self.t.is_open(after, b'[') {
            self.type_ref(first, last);
            if args != NO {
                self.type_args(args as usize, true, 0);
            }
            return after;
        }
        last + 1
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
            interface: false,
            constants: false,
            statement: true,
        }
    }

    fn open(&mut self, i: usize) -> usize {
        let byte = self.t.byte(i);
        if byte == b'{' {
            // A body whose declaration was read.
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
            let top = *self.top();
            let mut array = false;
            if i > 0 {
                let before = i - 1;
                array = match self.t.kind(before) {
                    Some(Kind::Punct) => {
                        let b = self.t.byte(before);
                        b == b'=' || (b == b',' && top.kind == FrameKind::Group)
                    }
                    Some(Kind::Close) => self.t.byte(before) == b']',
                    Some(Kind::Open) => {
                        self.t.byte(before) == b'('
                            || (self.t.byte(before) == b'{' && top.kind == FrameKind::Group)
                    }
                    _ => false,
                };
            }
            if array {
                self.push(i, FrameKind::Group);
                return i + 1;
            }
            // A lambda's body is part of an expression; other blocks are statements.
            let value = i >= 2 && self.t.is_pair(i - 2, b'-', b'>') && !top.at_start;
            self.push(i, FrameKind::Block);
            self.top().statement = !value;
            return i + 1;
        }
        if byte == b'[' {
            self.push(i, FrameKind::Group);
            return i + 1;
        }
        // Parentheses.
        let close = self.t.mate_of(i);
        if self.head.0 == i as u32 {
            let head = self.head.1;
            self.head = (NO, Head::None);
            self.push(i, FrameKind::Group);
            let top = self.top();
            top.head = head;
            top.at_start = head != Head::Control;
            return i + 1;
        }
        if self.t.is_closed(i) && self.t.is_pair(close + 1, b'-', b'>') {
            self.parameters(i, true);
            self.push(i, FrameKind::Group);
            return i + 1;
        }
        if self.t.is_closed(i)
            && self.value_due(i)
            && let Some(next) = self.cast(i, close)
        {
            return next;
        }
        self.push(i, FrameKind::Group);
        i + 1
    }

    /// True when a value may start at token `i`: what stands before it is no operand.
    fn value_due(&self, i: usize) -> bool {
        if i == 0 {
            return true;
        }
        let before = i - 1;
        match self.t.kind(before) {
            Some(Kind::Ident) => {
                let word = self.t.text(before);
                is_keyword(word)
                    && !matches!(word, b"this" | b"super" | b"true" | b"false" | b"null")
                    && !is_primitive(word)
            }
            Some(Kind::Close) => self.t.byte(before) == b')',
            Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) => false,
            _ => true,
        }
    }

    /// `(Type) operand`: the token after the cast when the parentheses at `open` hold
    /// a type and an operand follows.
    fn cast(&mut self, open: usize, close: usize) -> Option<usize> {
        let p = open + 1;
        let mut q = self.ty(p, false, 0);
        if q == p {
            return None;
        }
        let primitive = self.t.is_ident(p) && is_primitive(self.t.text(p));
        while self.t.is_punct(q, b'&') {
            let next = self.ty(q + 1, false, 0);
            if next == q + 1 {
                return None;
            }
            q = next;
        }
        if q != close {
            return None;
        }
        let after = close + 1;
        let operand = match self.t.kind(after) {
            Some(Kind::Ident) => !self.t.is_word(after, b"instanceof"),
            Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) => true,
            Some(Kind::Open) => self.t.byte(after) == b'(',
            Some(Kind::Punct) => {
                let b = self.t.byte(after);
                b == b'!' && !self.t.is_punct(after + 1, b'=')
                    || b == b'~'
                    || (primitive && (b == b'-' || b == b'+'))
            }
            _ => false,
        };
        if !operand {
            return None;
        }
        let mut q = self.ty(p, true, 0);
        while self.t.is_punct(q, b'&') {
            q = self.ty(q + 1, true, 0);
        }
        Some(after)
    }

    // -----------------------------------------------------------------------
    // Types
    // -----------------------------------------------------------------------

    /// The token after annotations that start at `p`.
    fn after_annotations(&self, p: usize) -> usize {
        let mut p = p;
        while self.t.is_punct(p, b'@')
            && self.t.is_ident(p + 1)
            && !self.t.is_word(p + 1, b"interface")
        {
            p += 2;
            while self.t.is_punct(p, b'.') && self.t.is_ident(p + 1) {
                p += 2;
            }
            if self.t.is_open(p, b'(') {
                p = self.t.after_group(p);
            }
        }
        p
    }

    /// A reference to the type named by the tokens `first..=last`.
    fn type_ref(&mut self, first: usize, last: usize) {
        if first == last {
            if is_primitive(self.t.text(first)) {
                return;
            }
            self.out.add_ref(
                RefKind::Type,
                self.t.text(first),
                self.t.start(first),
                self.t.end(first),
            );
            return;
        }
        let mut name = String::new();
        push_compact(
            &mut name,
            self.out.text(self.t.start(first), self.t.end(last)),
        );
        self.out.add_ref(
            RefKind::Type,
            name.as_bytes(),
            self.t.start(first),
            self.t.end(last),
        );
    }

    /// Reads the type that starts at `p` and returns the token after it; `p` when no
    /// type starts there. With `emit`, records its references.
    fn ty(&mut self, p: usize, emit: bool, depth: u32) -> usize {
        if depth >= MAX_DEPTH {
            return p;
        }
        let start = self.after_annotations(p);
        if !self.t.is_ident(start) {
            return p;
        }
        let word = self.t.text(start);
        let mut q;
        if is_primitive(word) {
            q = start + 1;
        } else if is_keyword(word) {
            return p;
        } else {
            let mut last = start;
            // Type arguments at the end of the name: where they start and end.
            let mut args = NO;
            let mut args_end = NO;
            loop {
                let next = last + 1;
                if self.t.is_punct(next, b'.')
                    && self.t.is_ident(next + 1)
                    && !is_keyword(self.t.text(next + 1))
                {
                    last = next + 1;
                    continue;
                }
                if self.t.is_punct(next, b'.') && self.t.is_punct(next + 1, b'@') {
                    // `java.lang.@NonNull String`.
                    let name = self.after_annotations(next + 1);
                    if self.t.is_ident(name) && !is_keyword(self.t.text(name)) {
                        last = name;
                        continue;
                    }
                }
                if self.t.is_punct(next, b'<')
                    && let Some(end) = self.type_args(next, false, depth + 1)
                {
                    if self.t.is_punct(end, b'.')
                        && self.t.is_ident(end + 1)
                        && !is_keyword(self.t.text(end + 1))
                    {
                        // `Outer<A>.Inner`: one name to the reference, arguments and all.
                        last = end + 1;
                        continue;
                    }
                    args = next as u32;
                    args_end = end as u32;
                }
                break;
            }
            if emit {
                self.type_ref(start, last);
                if args != NO {
                    self.type_args(args as usize, true, depth + 1);
                }
            }
            q = if args_end != NO {
                args_end as usize
            } else {
                last + 1
            };
        }
        loop {
            let dims = self.after_annotations(q);
            if self.t.is_open(dims, b'[') && self.t.is_close(dims + 1, b']') {
                q = dims + 2;
            } else {
                break;
            }
        }
        q
    }

    /// `<A, ? extends B>` from the `<` at `p`: the token after the `>`, or `None` when
    /// these are no type arguments.
    fn type_args(&mut self, p: usize, emit: bool, depth: u32) -> Option<usize> {
        if depth >= MAX_DEPTH || !self.t.is_punct(p, b'<') {
            return None;
        }
        let mut q = p + 1;
        if self.t.is_punct(q, b'>') {
            return Some(q + 1);
        }
        loop {
            q = self.after_annotations(q);
            if self.t.is_punct(q, b'?') {
                q += 1;
                if self.t.is_word(q, b"extends") || self.t.is_word(q, b"super") {
                    let next = self.ty(q + 1, emit, depth + 1);
                    if next == q + 1 {
                        return None;
                    }
                    q = next;
                }
            } else {
                let next = self.ty(q, emit, depth + 1);
                if next == q {
                    return None;
                }
                q = next;
            }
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

    /// `<T, U extends A & B>` from the `<` at `p`: the token after the `>`, or `p`.
    /// The parameters are no references; their bounds are.
    fn type_params(&mut self, p: usize, emit: bool) -> usize {
        if !self.t.is_punct(p, b'<') {
            return p;
        }
        let mut q = p + 1;
        loop {
            q = self.after_annotations(q);
            if !self.t.is_ident(q) {
                return p;
            }
            q += 1;
            if self.t.is_word(q, b"extends") {
                loop {
                    let next = self.ty(q + 1, emit, 0);
                    if next == q + 1 {
                        return p;
                    }
                    q = next;
                    if !self.t.is_punct(q, b'&') {
                        break;
                    }
                }
            }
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

    /// The types in `A, b.C<D>` from `p`, as after `implements` and `throws`.
    fn type_list(&mut self, p: usize) -> usize {
        let mut q = p;
        loop {
            let next = self.ty(q, true, 0);
            if next == q {
                break;
            }
            self.skip(q, next);
            q = next;
            if self.t.is_punct(q, b',') {
                q += 1;
            } else {
                break;
            }
        }
        q
    }

    /// The parameters in the parentheses at `open`: their types, and their names
    /// stepped over. In a lambda a lone name is a parameter without a type.
    fn parameters(&mut self, open: usize, lambda: bool) {
        let close = self.t.mate_of(open);
        let mut p = open + 1;
        while p < close {
            // Modifiers and annotations are left for the loop.
            let mut s = p;
            loop {
                let next = self.after_annotations(s);
                if next > s {
                    s = next;
                    continue;
                }
                if self.t.is_word(s, b"final") {
                    s += 1;
                    continue;
                }
                break;
            }
            let lone = self.t.is_ident(s) && (s + 1 >= close || self.t.is_punct(s + 1, b','));
            if lambda && lone {
                self.skip(s, s + 1);
            } else {
                let mut q = self.ty(s, true, 0);
                if q > s {
                    let typed = q;
                    q = self.after_annotations(q);
                    while self.t.is_punct(q, b'.') {
                        q += 1;
                    }
                    if self.t.is_ident(q) && q < close {
                        self.skip(s, typed);
                        self.skip(q, q + 1);
                    } else {
                        self.skip(s, typed);
                    }
                }
            }
            // To the next parameter.
            let mut q = if s > p { s } else { p };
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

    // -----------------------------------------------------------------------
    // Declarations
    // -----------------------------------------------------------------------

    fn file_start(&mut self, i: usize) -> Option<usize> {
        if self.t.is_word(i, b"package") {
            let mut q = i + 1;
            while q < self.t.n()
                && !self.t.is_semi(q)
                && (self.t.is_ident(q) || self.t.is_punct(q, b'.'))
            {
                q += 1;
            }
            return Some(q);
        }
        if self.t.is_word(i, b"import") {
            return Some(self.import(i));
        }
        self.member(i)
    }

    fn import(&mut self, i: usize) -> usize {
        let mut q = i + 1;
        if self.t.is_word(q, b"static") {
            q += 1;
        }
        let mut path = String::new();
        let mut star = false;
        while self.t.is_ident(q) || self.t.is_punct(q, b'.') || self.t.is_punct(q, b'*') {
            if self.t.is_ident(q) && self.t.nl(q) && q > i + 1 && self.t.is_ident(q - 1) {
                // A new declaration on the next line: the `;` is missing.
                break;
            }
            if self.t.is_punct(q, b'*') {
                star = true;
                q += 1;
                break;
            }
            push_bytes(&mut path, self.t.text(q));
            q += 1;
        }
        let mut end = if q > 0 {
            self.t.end(q - 1)
        } else {
            self.t.end(i)
        };
        if self.t.is_semi(q) {
            end = self.t.end(q);
            q += 1;
        }
        if star {
            while path.as_bytes().last() == Some(&b'.') {
                path.pop();
            }
            path.push_str(".*");
        }
        if !path.is_empty() {
            self.out
                .add_ref(RefKind::Import, path.as_bytes(), self.t.start(i), end);
        }
        let top = self.top();
        top.at_start = true;
        q
    }

    /// The token after the modifiers and annotations that start at `p`, and the
    /// annotations among them.
    fn modifiers(&self, p: usize, found: &mut Vec<Annotation>) -> usize {
        let mut p = p;
        loop {
            if self.t.is_punct(p, b'@')
                && self.t.is_ident(p + 1)
                && !self.t.is_word(p + 1, b"interface")
            {
                let mut q = p + 2;
                let mut simple = true;
                while self.t.is_punct(q, b'.') && self.t.is_ident(q + 1) {
                    q += 2;
                    simple = false;
                }
                let mut args = NO;
                if self.t.is_open(q, b'(') {
                    args = q as u32;
                    q = self.t.after_group(q);
                }
                if found.len() < 64 {
                    found.push(Annotation {
                        name: if simple { p as u32 + 1 } else { NO },
                        args,
                    });
                }
                p = q;
                continue;
            }
            if self.t.is_ident(p) {
                let word = self.t.text(p);
                let modifier = matches!(
                    word,
                    b"public"
                        | b"private"
                        | b"protected"
                        | b"static"
                        | b"final"
                        | b"abstract"
                        | b"native"
                        | b"transient"
                        | b"volatile"
                        | b"strictfp"
                ) || (word == b"synchronized" && !self.t.is_open(p + 1, b'('))
                    || (word == b"default"
                        && !self.t.is_punct(p + 1, b':')
                        && !self.t.is_pair(p + 1, b'-', b'>'))
                    || (word == b"sealed" && self.t.is_ident(p + 1));
                if modifier {
                    p += 1;
                    continue;
                }
                if word == b"non"
                    && self.t.is_punct(p + 1, b'-')
                    && self.t.is_word(p + 2, b"sealed")
                {
                    p += 3;
                    continue;
                }
            }
            return p;
        }
    }

    /// The keyword of a type declaration at `p`: its kind, the token of its name and
    /// whether it is an interface.
    fn type_keyword(&self, p: usize) -> Option<(SymKind, usize, bool)> {
        if self.t.is_punct(p, b'@') && self.t.is_word(p + 1, b"interface") {
            return Some((SymKind::Interface, p + 2, true));
        }
        if !self.t.is_ident(p) {
            return None;
        }
        let found = match self.t.text(p) {
            b"class" => (SymKind::Class, p + 1, false),
            b"interface" => (SymKind::Interface, p + 1, true),
            b"enum" => (SymKind::Enum, p + 1, false),
            b"record" => {
                let shaped = self.t.is_ident(p + 1)
                    && (self.t.is_open(p + 2, b'(') || self.t.is_punct(p + 2, b'<'));
                if !shaped {
                    return None;
                }
                (SymKind::Class, p + 1, false)
            }
            _ => return None,
        };
        if !self.t.is_ident(found.1) || (p > 0 && self.t.is_punct(p - 1, b'.')) {
            return None;
        }
        Some(found)
    }

    /// A member of a class body, or a declaration in a file, from token `i`.
    fn member(&mut self, i: usize) -> Option<usize> {
        self.top().at_start = false;
        if self.t.is_semi(i) {
            self.top().at_start = true;
            return Some(i + 1);
        }
        let mut annotations: Vec<Annotation> = Vec::new();
        let p = self.modifiers(i, &mut annotations);
        if let Some((kind, name, interface)) = self.type_keyword(p) {
            return self.type_decl(i, p, kind, name, interface, &annotations);
        }
        if self.top().kind == FrameKind::File {
            // `module a.b { requires c; }` declares nothing that is a row.
            let mut m = p;
            if self.t.is_word(m, b"open") {
                m += 1;
            }
            if self.t.is_word(m, b"module") && self.t.is_ident(m + 1) {
                let mut q = m + 2;
                while self.t.is_punct(q, b'.') && self.t.is_ident(q + 1) {
                    q += 2;
                }
                if self.t.is_open(q, b'{') {
                    self.top().at_start = true;
                    return Some(self.t.after_group(q));
                }
            }
        }
        let limit = self.top().close as usize;
        let mut q = p;
        let mut params = p;
        if self.t.is_punct(p, b'<') {
            params = self.type_params(p, false);
            if params == p {
                return None;
            }
            q = params;
        }
        if self.t.is_punct(q, b'@') {
            // Annotations of the return type stand with it.
            let named = self.after_annotations(q);
            if !self.t.is_ident(named) {
                return None;
            }
        } else if !self.t.is_ident(q) || q >= limit {
            return None;
        }
        if self.t.is_open(q + 1, b'(') && !is_keyword(self.t.text(q)) {
            // A constructor.
            return self.method(i, p, params, q, q, &annotations);
        }
        let named = self.ty(q, false, 0);
        if named == q || !self.t.is_ident(named) || is_keyword(self.t.text(named)) || named >= limit
        {
            return None;
        }
        if self.t.is_open(named + 1, b'(') {
            return self.method(i, p, params, q, named, &annotations);
        }
        if params > p {
            return None;
        }
        self.field(i, q, named)
    }

    /// The declaration of a class, interface, enum or record whose first token is
    /// `start`, keyword at `keyword` and name at `name`.
    fn type_decl(
        &mut self,
        start: usize,
        keyword: usize,
        kind: SymKind,
        name: usize,
        interface: bool,
        annotations: &[Annotation],
    ) -> Option<usize> {
        let limit = self.top().close as usize;
        let mut body = name + 1;
        loop {
            if body >= limit || self.t.is_semi(body) {
                return None;
            }
            if self.t.is_open(body, b'{') {
                break;
            }
            body = if self.t.kind(body) == Some(Kind::Open) {
                self.t.after_group(body)
            } else {
                body + 1
            };
        }
        let doc = self.t.doc_for(self.out, start);
        let id = self.out.add_sym(Decl {
            kind,
            name: self.t.text(name),
            start: self.t.start(start),
            end: self.t.group_end(body),
            sig_start: self.t.start(start),
            sig_end: self.t.start(body),
            doc,
            scope: Some(ScopeKind::Type),
        });
        if id.is_some() {
            let mut end = self.t.after_group(body);
            if let Some((outer, _)) = self.ends.last()
                && (*outer as usize) < end
            {
                end = *outer as usize;
            }
            self.ends.push((end as u32, true));
            let prefix = if kind == SymKind::Class {
                match self.mapping(annotations) {
                    Some((path, _)) => path,
                    None => String::new(),
                }
            } else {
                String::new()
            };
            self.prefixes.push(prefix);
        }
        self.skip(keyword, name + 1);
        let mut h = name + 1;
        if self.t.is_punct(h, b'<') {
            let after = self.type_params(h, true);
            self.skip(h, after);
            h = after;
        }
        if self.t.is_open(h, b'(') {
            // The components of a record.
            self.parameters(h, false);
            h = self.t.after_group(h);
        }
        while h < body {
            if self.t.is_ident(h)
                && matches!(self.t.text(h), b"extends" | b"implements" | b"permits")
            {
                h = self.type_list(h + 1);
            } else {
                h += 1;
            }
        }
        let mut frame = self.frame_for(body, FrameKind::Class);
        frame.interface = interface;
        frame.constants = kind == SymKind::Enum;
        self.bodies.push((body as u32, frame));
        Some(start)
    }

    /// The path of the first Spring mapping among `annotations`, and the token of its
    /// literal.
    fn mapping(&self, annotations: &[Annotation]) -> Option<(String, usize)> {
        self.mapping_method(annotations)
            .map(|(path, literal, _)| (path, literal))
    }

    /// [`Self::mapping`], with the HTTP method the annotation names: by its name
    /// (`GetMapping`) or a `method = RequestMethod.GET` argument.
    fn mapping_method(
        &self,
        annotations: &[Annotation],
    ) -> Option<(String, usize, Option<&'static str>)> {
        for annotation in annotations {
            if annotation.name == NO || annotation.args == NO {
                continue;
            }
            let name = self.t.text(annotation.name as usize);
            let mut method = None;
            if name != b"RequestMapping" {
                let known = name.len() > 7
                    && name.ends_with(b"Mapping")
                    && http_method(sub(name, 0, name.len() - 7)).is_some();
                if !known {
                    continue;
                }
                method = http_method(sub(name, 0, name.len() - 7));
            }
            let open = annotation.args as usize;
            let close = self.t.mate_of(open);
            let mut found: Option<(String, usize)> = None;
            let mut p = open + 1;
            while p < close {
                let mut q = p;
                while q < close && !self.t.is_punct(q, b',') {
                    q = if self.t.kind(q) == Some(Kind::Open) {
                        self.t.after_group(q)
                    } else {
                        q + 1
                    };
                }
                let mut literal = NO;
                if q == p + 1 && self.t.kind(p) == Some(Kind::Str) {
                    literal = p as u32;
                } else if q == p + 3
                    && self.t.is_ident(p)
                    && matches!(self.t.text(p), b"value" | b"path")
                    && self.t.is_punct(p + 1, b'=')
                    && self.t.kind(p + 2) == Some(Kind::Str)
                {
                    literal = p as u32 + 2;
                }
                if literal != NO {
                    if let Some(text) = string_literal(self.t.text(literal as usize)) {
                        found = Some((text, literal as usize));
                    }
                } else if q > p + 2 && self.t.is_word(p, b"method") && self.t.is_punct(p + 1, b'=')
                {
                    // `RequestMethod.GET`: the last dotted piece of the value as written.
                    let text = sub(
                        self.out.src,
                        self.t.start(p + 2) as usize,
                        self.t.end(q - 1) as usize,
                    );
                    let mut from = text.len();
                    while from > 0 && text[from - 1] != b'.' {
                        from -= 1;
                    }
                    if let Some(named) = http_method(sub(text, from, text.len())) {
                        method = Some(named);
                    }
                }
                p = q + 1;
            }
            if let Some((path, literal)) = found {
                return Some((path, literal, method));
            }
        }
        None
    }

    /// The routes that the mapping annotations of a method declare.
    fn routes(&mut self, annotations: &[Annotation], sym: u32) {
        let mut at = 0;
        while at < annotations.len() {
            let one = [annotations[at]];
            at += 1;
            let (path, literal, method) = match self.mapping_method(&one) {
                Some(found) => found,
                None => continue,
            };
            let mut full = String::new();
            if let Some(prefix) = self.prefixes.last() {
                let mut end = prefix.len();
                while end > 0 && prefix.as_bytes()[end - 1] == b'/' {
                    end -= 1;
                }
                push_bytes(&mut full, sub(prefix.as_bytes(), 0, end));
            }
            full.push('/');
            let mut from = 0;
            while from < path.len() && path.as_bytes()[from] == b'/' {
                from += 1;
            }
            push_bytes(&mut full, sub(path.as_bytes(), from, path.len()));
            let name = match normalize_route(full.as_bytes()) {
                Some(name) => name,
                None => continue,
            };
            if name.len() > MAX_NAME_BYTES || full.len() > MAX_NAME_BYTES {
                continue;
            }
            self.out.add_ref(
                RefKind::Route,
                path.as_bytes(),
                self.t.start(literal),
                self.t.end(literal),
            );
            self.out.add_route(
                full.as_bytes(),
                method,
                self.t.start(literal),
                Handler::Sym(sym),
            );
        }
    }

    /// A method or constructor: first token `start`, type parameters `tparams..ret`
    /// when `ret > tparams`, return type `ret..name` and the name at `name`.
    fn method(
        &mut self,
        start: usize,
        tparams: usize,
        ret: usize,
        ret_at: usize,
        name: usize,
        annotations: &[Annotation],
    ) -> Option<usize> {
        let limit = self.top().close as usize;
        let open = name + 1;
        let mut e = self.t.after_group(open);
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
            if self.t.is_word(e, b"default") {
                // The default of an annotation element, to the `;`.
                e += 1;
                while e < limit && !self.t.is_semi(e) {
                    e = if self.t.kind(e) == Some(Kind::Open) {
                        self.t.after_group(e)
                    } else {
                        e + 1
                    };
                }
                continue;
            }
            let header = match self.t.kind(e) {
                Some(Kind::Ident) => true,
                Some(Kind::Punct) => matches!(
                    self.t.byte(e),
                    b'.' | b',' | b'@' | b'<' | b'>' | b'?' | b'&'
                ),
                Some(Kind::Open) => self.t.byte(e) != b'{',
                _ => false,
            };
            if !header {
                break;
            }
            e = if self.t.kind(e) == Some(Kind::Open) {
                self.t.after_group(e)
            } else {
                e + 1
            };
        }
        let (end, end_tok, sig_end) = if body != NO {
            let b = body as usize;
            (self.t.group_end(b), self.t.after_group(b), self.t.start(b))
        } else if semi != NO {
            let s = semi as usize;
            (self.t.end(s), s + 1, self.t.end(s))
        } else {
            let last = if e > 0 { e - 1 } else { e };
            (self.t.end(last), e, self.t.end(last))
        };
        let doc = self.t.doc_for(self.out, start);
        let id = self.out.add_sym(Decl {
            kind: SymKind::Method,
            name: self.t.text(name),
            start: self.t.start(start),
            end,
            sig_start: self.t.start(start),
            sig_end,
            doc,
            scope: Some(ScopeKind::Func),
        });
        if let Some(id) = id {
            let mut end_tok = end_tok;
            if let Some((outer, _)) = self.ends.last()
                && (*outer as usize) < end_tok
            {
                end_tok = *outer as usize;
            }
            self.ends.push((end_tok as u32, false));
            self.routes(annotations, id);
        }
        if ret > tparams {
            self.type_params(tparams, true);
            self.skip(tparams, ret);
        }
        if name > ret_at {
            self.ty(ret_at, true, 0);
        }
        self.skip(ret_at, name + 1);
        self.parameters(open, false);
        let mut h = self.t.after_group(open);
        let stop = if body != NO { body as usize } else { e };
        while h < stop {
            if self.t.is_word(h, b"throws") {
                self.type_list(h + 1);
                break;
            }
            if self.t.is_word(h, b"default") {
                break;
            }
            h += 1;
        }
        if body != NO {
            let frame = self.frame_for(body as usize, FrameKind::Block);
            self.bodies.push((body, frame));
        }
        Some(start)
    }

    /// The names after the first of a declaration `Type a = .., b, c[] = ..;` and the
    /// token of its `;` (or where it stops without one).
    fn declarators(&mut self, first: usize, limit: usize, names: &mut Vec<u32>) -> (usize, bool) {
        let mut e = first + 1;
        while e < limit {
            match self.t.kind(e) {
                Some(Kind::Semi) => return (e, true),
                Some(Kind::Open) => {
                    e = self.t.after_group(e);
                    continue;
                }
                Some(Kind::Punct) => {
                    let b = self.t.byte(e);
                    if b == b'<'
                        && let Some(after) = self.type_args(e, false, 0)
                    {
                        e = after;
                        continue;
                    }
                    if b == b',' && self.t.is_ident(e + 1) {
                        let after = e + 2;
                        let declares = self.t.is_semi(after)
                            || self.t.is_punct(after, b',')
                            || self.t.is_open(after, b'[')
                            || (self.t.is_punct(after, b'=') && !self.t.is_punct(after + 1, b'='));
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

    /// Fields: first token `start`, their type at `ty` and the first name at `name`.
    fn field(&mut self, start: usize, ty: usize, name: usize) -> Option<usize> {
        let after = name + 1;
        let declares = self.t.is_semi(after)
            || self.t.is_punct(after, b',')
            || self.t.is_open(after, b'[')
            || (self.t.is_punct(after, b'=') && !self.t.is_punct(after + 1, b'='));
        if !declares {
            return None;
        }
        let top = *self.top();
        let limit = top.close as usize;
        let mut names: Vec<u32> = Vec::new();
        names.push(name as u32);
        let (stop, ended) = self.declarators(name, limit, &mut names);
        if self.out.in_type() && top.kind == FrameKind::Class {
            let end = if ended {
                self.t.end(stop)
            } else if stop > 0 {
                self.t.end(stop - 1)
            } else {
                self.t.end(name)
            };
            let kind = if top.interface {
                SymKind::Const
            } else {
                SymKind::Field
            };
            let mut doc = self.t.doc_for(self.out, start);
            for at in &names {
                self.out.add_sym(Decl {
                    kind,
                    name: self.t.text(*at as usize),
                    start: self.t.start(start),
                    end,
                    sig_start: self.t.start(start),
                    sig_end: end,
                    doc,
                    scope: None,
                });
                doc = None;
            }
        }
        self.ty(ty, true, 0);
        self.skip(ty, name + 1);
        Some(start)
    }

    /// One constant of an enum, from token `i`.
    fn enum_constant(&mut self, i: usize) -> Option<usize> {
        if self.t.is_punct(i, b',') {
            return Some(i + 1);
        }
        self.top().at_start = false;
        if self.t.is_semi(i) {
            let top = self.top();
            top.constants = false;
            top.at_start = true;
            return Some(i + 1);
        }
        let name = self.after_annotations(i);
        if !self.t.is_ident(name) || is_keyword(self.t.text(name)) {
            let top = self.top();
            top.constants = false;
            top.at_start = true;
            return Some(i);
        }
        let mut last = name;
        let mut after = name + 1;
        if self.t.is_open(after, b'(') {
            last = self.t.mate_of(after);
            after = self.t.after_group(after);
        }
        if self.t.is_open(after, b'{') {
            let mut frame = self.frame_for(after, FrameKind::Class);
            frame.statement = false;
            self.bodies.push((after as u32, frame));
            last = self.t.mate_of(after);
        }
        let limit = self.top().close as usize;
        if last >= limit {
            last = if limit > 0 { limit - 1 } else { name };
        }
        let end = if last >= self.t.n() {
            self.out.src.len() as u32
        } else {
            self.t.end(last)
        };
        let doc = self.t.doc_for(self.out, i);
        self.out.add_sym(Decl {
            kind: SymKind::Const,
            name: self.t.text(name),
            start: self.t.start(i),
            end,
            sig_start: self.t.start(i),
            sig_end: end,
            doc,
            scope: None,
        });
        self.skip(name, name + 1);
        Some(i)
    }

    /// A statement may start at `i`: a local class, or a declaration of variables.
    fn local(&mut self, i: usize) -> Option<usize> {
        let top = *self.top();
        self.top().at_start = false;
        if !self.t.is_ident(i) && !self.t.is_punct(i, b'@') {
            return None;
        }
        if top.kind == FrameKind::Block && self.t.is_word(i, b"import") {
            // The grammar takes an import where a statement may stand.
            return Some(self.import(i));
        }
        let mut annotations: Vec<Annotation> = Vec::new();
        let p = self.modifiers(i, &mut annotations);
        if top.kind == FrameKind::Block
            && let Some((kind, name, interface)) = self.type_keyword(p)
        {
            return self.type_decl(i, p, kind, name, interface, &annotations);
        }
        if !self.t.is_ident(p) {
            return None;
        }
        let word = self.t.text(p);
        if (is_keyword(word) && !is_primitive(word)) || word == b"yield" {
            return None;
        }
        let name = self.ty(p, false, 0);
        if name == p || !self.t.is_ident(name) || is_keyword(self.t.text(name)) {
            return None;
        }
        let after = name + 1;
        let declares = self.t.is_semi(after)
            || self.t.is_punct(after, b',')
            || self.t.is_open(after, b'[')
            || (self.t.is_punct(after, b'=') && !self.t.is_punct(after + 1, b'='))
            || (top.head == Head::For
                && self.t.is_punct(after, b':')
                && !self.t.is_punct(after + 1, b':'));
        if !declares {
            return None;
        }
        self.ty(p, true, 0);
        self.skip(p, name + 1);
        Some(i)
    }

    /// `catch (final A | b.C name)`.
    fn catch_head(&mut self, i: usize) -> Option<usize> {
        self.top().at_start = false;
        let mut annotations: Vec<Annotation> = Vec::new();
        let p = self.modifiers(i, &mut annotations);
        let mut q = p;
        loop {
            let next = self.ty(q, false, 0);
            if next == q {
                return None;
            }
            q = next;
            if self.t.is_punct(q, b'|') {
                q += 1;
            } else {
                break;
            }
        }
        if !self.t.is_ident(q) {
            return None;
        }
        let name = q;
        q = p;
        loop {
            let next = self.ty(q, true, 0);
            if next == q {
                break;
            }
            self.skip(q, next);
            q = next;
            if self.t.is_punct(q, b'|') {
                q += 1;
            } else {
                break;
            }
        }
        self.skip(name, name + 1);
        Some(i)
    }
}
