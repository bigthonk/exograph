//! The JavaScript scanner: declarations into symbols; imports, calls, rendered
//! components and superclasses into references.
//!
//! As in the reference (`lang_js.rs`). Symbols: function declarations; classes with
//! their methods and fields; a variable bound to a function, an arrow or a class takes
//! the kind of what it is bound to; other variables outside functions are `const` or
//! `var`; methods of object literals are functions; `exports.name = function`,
//! `module.exports.name = ..` and `Type.prototype.name = ..` outside functions. A
//! declaration spans from its `export`, and a single `const x = ..` from its `const`.
//! References: imports as `module#name` (`import`, re-exports, `require` and
//! `import()` bound to names); calls (`f`, `a.b.c` up to four names, `.name`
//! otherwise), `new`, tagged templates and JSX elements with an upper-case name;
//! Express-style routes; client URLs; the superclass as a type.
//!
//! The scanner is a loop over the tokens with one frame per open bracket (no recursion
//! at all). JavaScript says little about where a statement ends, so the scanner asks
//! [`Js::value_end`], which walks one expression by its brackets and line breaks.

use crate::brace::{Kind, Toks};
use crate::js_lex::{expects_value, lex};
use crate::model::{RefKind, SymKind};
use crate::out::{Decl, Handler, MAX_NAME_BYTES, Out, ScopeKind};
use crate::route::{http_method, is_client_call, is_grpc_method, is_router_name, normalize_route};
use crate::text::{at, push_bytes, push_compact, replace_interpolations, string_literal, sub};

/// No token.
const NO: u32 = u32::MAX;

pub(crate) fn scan(out: &mut Out<'_>, jsx: bool, ts: bool) {
    let lexed = lex(out.src, jsx, ts);
    if lexed.lexed.broken {
        out.partial = true;
    }
    let src = out.src;
    let mut js = Js {
        out,
        t: Toks::new(src, lexed.lexed),
        ts,
        jsx,
        quiet: false,
        bad: false,
        depth: 0,
        returns: Vec::new(),
        containers: lexed.containers,
        spans: lexed.ends,
        frames: Vec::new(),
        carry_depth: 0,
        ends: Vec::new(),
        bodies: Vec::new(),
        carry: None,
        memo: crate::ts_scan::Memo::new(),
        deco_refs: 0,
        bound_call: NO,
    };
    js.run();
}

/// Words that are never names of values.
pub(crate) fn is_keyword(word: &[u8]) -> bool {
    matches!(
        word,
        b"break"
            | b"case"
            | b"catch"
            | b"class"
            | b"const"
            | b"continue"
            | b"debugger"
            | b"default"
            | b"delete"
            | b"do"
            | b"else"
            | b"export"
            | b"extends"
            | b"finally"
            | b"for"
            | b"function"
            | b"if"
            | b"import"
            | b"in"
            | b"instanceof"
            | b"new"
            | b"return"
            | b"switch"
            | b"throw"
            | b"try"
            | b"typeof"
            | b"var"
            | b"void"
            | b"while"
            | b"with"
            | b"yield"
            | b"await"
            | b"let"
    )
}

/// Statements that are neither declarations nor expressions: a comment above one
/// documents nothing inside it.
fn is_control(word: &[u8]) -> bool {
    matches!(
        word,
        b"if"
            | b"for"
            | b"while"
            | b"do"
            | b"switch"
            | b"try"
            | b"return"
            | b"throw"
            | b"break"
            | b"continue"
            | b"with"
            | b"else"
            | b"case"
            | b"default"
    )
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum FrameKind {
    /// Statements.
    Block,
    /// The members of a class.
    Class,
    /// An object literal or pattern.
    Object,
    /// `( .. )`, `[ .. ]`, and code inside a template or JSX.
    Group,
    /// The members of a TypeScript `enum`.
    Enum,
}

pub(crate) struct Frame {
    /// The token where the group ends.
    pub(crate) close: u32,
    pub(crate) kind: FrameKind,
    /// A statement, or an entry of an object, may start at the next token.
    pub(crate) at_start: bool,
    /// An operand was read: what follows is an operator, a call or a member.
    pub(crate) operand: bool,
    /// The operand is `a`, `a.b`, ...: its first token, how many names it has (0 when
    /// it is not of that shape) and its last token.
    pub(crate) chain_start: u32,
    pub(crate) chain_parts: u8,
    pub(crate) chain_end: u32,
    /// The operand ended with `.name`: the token of the name.
    pub(crate) last_field: u32,
    /// `new` was read and its constructor has not been.
    pub(crate) after_new: bool,
    /// How many `?` of a conditional wait for their `:`.
    pub(crate) ternary: u32,
    /// The parentheses of `if (..)`, `for (..)`, `while (..)`: a statement follows.
    pub(crate) control: bool,
    /// A block that is the body of a function in an expression: an operand when it
    /// closes.
    pub(crate) value: bool,
    /// In a class: the token where the next member starts.
    pub(crate) next_member: u32,
    /// In a `const`, `let` or `var` declaration, up to this token: a `,` starts the
    /// next variable.
    pub(crate) decl_until: u32,
    pub(crate) decl_const: bool,
    /// TypeScript: the operand in hand stands after `+`, `*`, `!`, `await` or the like,
    /// which bind tighter than `<`.
    pub(crate) tight: bool,
    /// The parentheses hold the arguments of a call.
    pub(crate) call: bool,
    /// A `,` was read in this group.
    pub(crate) commas: bool,
    /// TypeScript: the `@` of the first decorator before the statement in hand.
    pub(crate) deco: u32,
    /// TypeScript, in a class: the `@` of the first decorator before the next member.
    pub(crate) member_start: u32,
}

/// What a `{` that is still to come opens.
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum BodyKind {
    /// The body of a declaration or a method: a statement or member follows it.
    Statement,
    Class,
    /// The body of a class that stands where a value does.
    ClassValue,
    /// The body of a function that stands where a value does, after a return type.
    Function,
    /// The members of a TypeScript `enum`.
    Enum,
}

/// What the value of a variable or an assignment is.
pub(crate) enum Value {
    /// A function or an arrow; the token its body starts at, if it has one.
    Function(Option<usize>),
    /// A class; the `{` of its body.
    Class(usize),
    /// `require("m")` or `await import("m")`; the string and the `(`.
    Required(usize, usize),
    Other,
}

pub(crate) struct Js<'o, 'a> {
    pub(crate) out: &'o mut Out<'a>,
    pub(crate) t: Toks<'a>,
    /// The source is TypeScript: types are read (`ts_scan.rs`).
    pub(crate) ts: bool,
    /// `<` where a value is due starts a JSX element.
    pub(crate) jsx: bool,
    /// A type is being read ahead: nothing is recorded.
    pub(crate) quiet: bool,
    /// What was read as a type is none.
    pub(crate) bad: bool,
    /// How deep the type in hand is nested.
    pub(crate) depth: u32,
    /// The `)` of parameter lists that a return type may follow.
    pub(crate) returns: Vec<u32>,
    containers: Vec<u32>,
    /// Where templates and JSX elements end; see [`crate::js_lex::JsLexed::ends`].
    spans: Vec<(u32, u32)>,
    /// How many frames were open where `carry` was set.
    carry_depth: usize,
    pub(crate) frames: Vec<Frame>,
    /// Scopes that end when the scan reaches a token: the token and how many.
    ends: Vec<(u32, u8)>,
    /// Bodies announced by a declaration that the scan has not reached.
    pub(crate) bodies: Vec<(u32, BodyKind)>,
    /// The comment above the statement in hand: the first symbol in it takes it.
    carry: Option<(u32, u32)>,
    /// TypeScript: what the speculative type readers found before.
    pub(crate) memo: crate::ts_scan::Memo,
    /// TypeScript: how many references were recorded before the first decorator of
    /// the statement in hand.
    pub(crate) deco_refs: usize,
    /// The `(` of a `require` whose module was recorded with the name it is bound to.
    bound_call: u32,
}

impl<'o, 'a> Js<'o, 'a> {
    // -----------------------------------------------------------------------
    // Frames and scopes
    // -----------------------------------------------------------------------

    pub(crate) fn push_frame(&mut self, kind: FrameKind, open: usize) {
        let close = if open < self.t.n() {
            self.t.mate_of(open)
        } else {
            self.t.n()
        };
        self.frames.push(Frame {
            close: close as u32,
            kind,
            at_start: kind != FrameKind::Group,
            operand: false,
            chain_start: NO,
            chain_parts: 0,
            chain_end: NO,
            last_field: NO,
            after_new: false,
            ternary: 0,
            control: false,
            value: false,
            next_member: open as u32 + 1,
            decl_until: 0,
            decl_const: false,
            tight: false,
            call: false,
            commas: false,
            deco: NO,
            member_start: NO,
        });
    }

    pub(crate) fn top(&mut self) -> &mut Frame {
        if self.frames.is_empty() {
            let n = self.t.n();
            self.push_frame(FrameKind::Block, n);
        }
        let last = self.frames.len() - 1;
        &mut self.frames[last]
    }

    /// The scopes opened last end when the scan reaches token `until`.
    pub(crate) fn end_scopes_at(&mut self, until: usize, count: u8) {
        if count == 0 {
            return;
        }
        // A scope cannot outlive the one around it.
        let mut until = until as u32;
        if let Some(outer) = self.ends.last()
            && outer.0 < until
        {
            until = outer.0;
        }
        self.ends.push((until, count));
    }

    pub(crate) fn add(&mut self, mut decl: Decl<'_>) -> Option<u32> {
        let carried = self.carry.take();
        if decl.doc.is_none() {
            decl.doc = carried;
        }
        // In damaged source a member can seem to run past what it stands in.
        if let Some(parent) = self.out.enclosing()
            && let Some(sym) = self.out.syms.get(parent as usize)
        {
            let limit = sym.end_byte;
            if decl.end > limit {
                decl.end = limit;
            }
            if decl.sig_end > limit {
                decl.sig_end = limit;
            }
        }
        self.out.add_sym(decl)
    }

    /// A constructor named after `new` without arguments is a call all the same.
    pub(crate) fn flush_new(&mut self) {
        let top = self.top();
        if !top.after_new {
            return;
        }
        top.after_new = false;
        let parts = top.chain_parts;
        let start = top.chain_start as usize;
        let end = top.chain_end as usize;
        if (1..=4).contains(&parts) {
            self.chain_ref(RefKind::Call, start, end);
        }
    }

    /// Nothing was read: an operator, a keyword or a separator came.
    pub(crate) fn operator(&mut self) {
        if self.top().operand {
            self.flush_new();
        }
        let top = self.top();
        top.after_new = false;
        top.operand = false;
        top.chain_parts = 0;
        top.chain_start = NO;
        top.chain_end = NO;
        top.last_field = NO;
        top.at_start = false;
        top.tight = false;
    }

    /// An operand that is no name was read.
    pub(crate) fn operand(&mut self) {
        let tight = self.top().tight;
        self.operator();
        let top = self.top();
        top.operand = true;
        top.tight = tight;
    }

    pub(crate) fn chain_ref(&mut self, kind: RefKind, start: usize, end: usize) {
        let mut name = String::new();
        push_compact(
            &mut name,
            self.out.text(self.t.start(start), self.t.end(end)),
        );
        self.out
            .add_ref(kind, name.as_bytes(), self.t.start(start), self.t.end(end));
    }

    /// The byte where what stands before token `q` ends: the end of the token before
    /// it, or of a template or JSX element that ends there.
    pub(crate) fn end_before(&self, q: usize) -> u32 {
        let mut end = if q == 0 { 0 } else { self.t.end(q - 1) };
        let mut at = self.spans.partition_point(|s| (s.0 as usize) <= q);
        // The spans that end with `q` tokens lexed are the last ones not past it.
        while at > 0 && self.spans[at - 1].0 as usize == q {
            if self.spans[at - 1].1 > end {
                end = self.spans[at - 1].1;
            }
            at -= 1;
        }
        end
    }

    /// The comment above the statement that starts at `i`, for the first symbol in it.
    /// A statement inside another keeps the outer comment unless it has its own.
    pub(crate) fn carry_for(&mut self, i: usize, control: bool) {
        let depth = self.frames.len();
        let doc = if control {
            None
        } else {
            self.t.doc_for(self.out, i)
        };
        if depth <= self.carry_depth || self.carry.is_none() || doc.is_some() {
            self.carry = doc;
            self.carry_depth = depth;
        }
    }

    pub(crate) fn drop_carry(&mut self) {
        if self.frames.len() <= self.carry_depth {
            self.carry = None;
        }
    }

    pub(crate) fn is_container(&self, i: usize) -> bool {
        let at = self.containers.partition_point(|c| (*c as usize) < i);
        match self.containers.get(at) {
            Some(c) => *c as usize == i,
            None => false,
        }
    }

    /// The token after the string at `i`: past the code inside a template.
    pub(crate) fn after_string(&self, i: usize) -> usize {
        let end = self.t.end(i);
        let mut p = i + 1;
        while p < self.t.n() && self.t.start(p) < end {
            p += 1;
        }
        p
    }

    /// The text of the string at `i` as the reference reads it: between its quotes,
    /// with the code inside a template written `{}`.
    pub(crate) fn literal(&self, i: usize) -> Option<String> {
        if self.t.kind(i) != Some(Kind::Str) {
            return None;
        }
        if i > 0 && self.t.kind(i - 1) == Some(Kind::Open) && self.t.comment_before(i) {
            // A comment before the first argument is the first thing in the list to
            // the reference, and no string.
            return None;
        }
        let text = self.t.text(i);
        if self.t.byte(i) != b'`' {
            return string_literal(text);
        }
        if text.len() > 800 {
            return None;
        }
        let mut end = 1;
        while end < text.len() && text[end] != b'`' {
            if text[end] == b'\n' {
                return None;
            }
            end += 1;
        }
        Some(replace_interpolations(sub(text, 1, end)))
    }

    pub(crate) fn run(&mut self) {
        let n = self.t.n();
        self.push_frame(FrameKind::Block, n);
        let mut i = 0;
        while i < n {
            let next = self.step(i);
            i = if next > i { next } else { i + 1 };
        }
        self.operator();
        while let Some((_, count)) = self.ends.pop() {
            for _ in 0..count {
                self.out.pop_scope();
            }
        }
        self.settle_references();
    }

    /// A scope ends at a token and its symbol at a byte. In whole source the two
    /// agree; in damaged source a reference can be read in a scope whose symbol ended
    /// before it. Such a reference belongs to the nearest symbol around it.
    pub(crate) fn settle_references(&mut self) {
        let mut k = 0;
        while k < self.out.refs.len() {
            let start = self.out.refs[k].start_byte;
            let end = self.out.refs[k].end_byte;
            let mut enclosing = self.out.refs[k].enclosing;
            while let Some(id) = enclosing {
                let Some(sym) = self.out.syms.get(id as usize) else {
                    enclosing = None;
                    break;
                };
                if sym.start_byte <= start && end <= sym.end_byte {
                    break;
                }
                enclosing = sym.parent;
            }
            self.out.refs[k].enclosing = enclosing;
            k += 1;
        }
    }

    pub(crate) fn step(&mut self, i: usize) -> usize {
        while let Some((until, count)) = self.ends.last().copied() {
            if until as usize > i {
                break;
            }
            self.ends.pop();
            for _ in 0..count {
                self.out.pop_scope();
            }
        }
        // Leave the groups that end here, or that a declaration read past.
        let mut closed: Option<Frame> = None;
        while self.frames.len() > 1 {
            let close = self.top().close as usize;
            if close > i {
                break;
            }
            self.operator();
            let frame = self.frames.pop();
            if close == i {
                closed = frame;
            }
        }
        if let Some(frame) = closed {
            return self.after_close(i, frame);
        }
        let kind = self.t.kind(i);
        let top = self.top();
        if top.kind == FrameKind::Class {
            if kind == Some(Kind::Semi) || kind == Some(Kind::Close) {
                return i + 1;
            }
            if top.next_member as usize <= i {
                return self.member(i, true);
            }
        }
        // A line break after a finished expression ends the statement.
        if top.kind == FrameKind::Block && top.operand && self.t.nl(i) {
            let starts = match kind {
                Some(Kind::Ident) => !matches!(
                    self.t.text(i),
                    b"in" | b"instanceof" | b"of" | b"as" | b"satisfies"
                ),
                Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Tag) | Some(Kind::Char) => true,
                Some(Kind::Punct) => self.ts && self.t.byte(i) == b'@',
                // A block of its own, not the body of what stands before it.
                Some(Kind::Open) => {
                    let body = match self.bodies.last() {
                        Some(body) => body.0 as usize == i,
                        None => false,
                    };
                    self.t.byte(i) == b'{'
                        && !body
                        && !self.is_container(i)
                        && i > 0
                        && !self.t.is_close(i - 1, b')')
                }
                _ => false,
            };
            if starts {
                self.operator();
                self.top().at_start = true;
                if self.top().deco == NO {
                    self.drop_carry();
                }
            }
        }
        let top = self.top();
        if top.at_start && kind != Some(Kind::Ident) && top.kind != FrameKind::Enum {
            if top.kind == FrameKind::Object {
                let names = match kind {
                    Some(Kind::Str) | Some(Kind::Num) => true,
                    Some(Kind::Open) => self.t.byte(i) == b'[',
                    Some(Kind::Punct) => self.t.byte(i) == b'*',
                    _ => false,
                };
                if names {
                    let next = self.member(i, false);
                    if next > i {
                        return next;
                    }
                }
            } else if top.kind == FrameKind::Block && kind != Some(Kind::Semi) {
                // A comment above a bare block documents nothing in it.
                let block = kind == Some(Kind::Open) && self.t.byte(i) == b'{';
                self.carry_for(i, block);
            }
        }
        let top = self.top();
        if top.kind == FrameKind::Enum
            && top.at_start
            && (kind == Some(Kind::Ident) || kind == Some(Kind::Str))
        {
            return self.enum_member(i);
        }
        match kind {
            Some(Kind::Semi) => {
                self.operator();
                let top = self.top();
                top.at_start = top.kind == FrameKind::Block;
                top.ternary = 0;
                top.deco = NO;
                self.drop_carry();
                i + 1
            }
            Some(Kind::Ident) => self.ident(i),
            Some(Kind::Str) => self.string(i),
            Some(Kind::Tag) => {
                // A component is used where it is rendered; lower-case tags are HTML.
                let name = self.t.text(i);
                if at(name, 1).is_ascii_uppercase() {
                    self.out.add_ref(
                        RefKind::Call,
                        sub(name, 1, name.len()),
                        self.t.start(i) + 1,
                        self.t.end(i),
                    );
                }
                self.operand();
                if self.ts && self.t.is_punct(i + 1, b'<') && self.t.adjacent(i) {
                    // `<List<Row> ..>`: the type arguments of the component.
                    let bad = self.bad;
                    let after = self.type_args(i + 1);
                    self.bad = bad;
                    return after.max(i + 1);
                }
                i + 1
            }
            Some(Kind::Num) | Some(Kind::Char) => {
                self.operand();
                i + 1
            }
            Some(Kind::Open) => self.open(i),
            Some(Kind::Close) => i + 1,
            Some(Kind::Punct) => self.punct(i),
            None => i + 1,
        }
    }

    /// The group `frame` closed at token `i`.
    pub(crate) fn after_close(&mut self, i: usize, frame: Frame) -> usize {
        if self.carry_depth > self.frames.len() {
            // A comment inside the group documents nothing after it.
            self.carry = None;
        }
        if self.ts
            && frame.kind == FrameKind::Group
            && self.t.is_close(i, b')')
            && let Some(next) = self.return_type(i, frame.control)
        {
            return next;
        }
        let statement = (frame.kind == FrameKind::Block && !frame.value)
            || frame.kind == FrameKind::Class && !frame.value
            || frame.kind == FrameKind::Enum
            || frame.control;
        if statement {
            self.operator();
            let top = self.top();
            top.at_start = top.kind == FrameKind::Block;
            self.drop_carry();
        } else {
            // `new (f()).Name(..)`: the constructor goes on after the parentheses.
            let constructing = self.top().after_new;
            self.operand();
            self.top().after_new = constructing;
        }
        i + 1
    }

    // -----------------------------------------------------------------------
    // Expressions
    // -----------------------------------------------------------------------

    pub(crate) fn string(&mut self, i: usize) -> usize {
        let text = self.t.text(i);
        if text.len() >= 8
            && text.len() <= MAX_NAME_BYTES
            && let Some(literal) = self.literal(i)
            && is_grpc_method(literal.as_bytes())
        {
            self.out.add_ref(
                RefKind::ClientUrl,
                literal.as_bytes(),
                self.t.start(i),
                self.t.end(i),
            );
        }
        if self.t.byte(i) == b'`' && self.top().operand {
            // A tagged template calls its tag.
            let mut name = String::new();
            self.call_name(i, &mut name);
        }
        self.operand();
        i + 1
    }

    pub(crate) fn punct(&mut self, i: usize) -> usize {
        let byte = self.t.byte(i);
        if byte == b'.' || (byte == b'?' && self.t.is_pair(i, b'?', b'.')) {
            let dot = if byte == b'.' { i } else { i + 1 };
            if byte == b'.' && self.t.is_pair(i, b'.', b'.') {
                // A spread.
                self.operator();
                return i + 3;
            }
            if byte == b'?' && self.t.byte(i + 2).is_ascii_digit() {
                // `a ? .5 : b` is lexed as a number; this is not reached for it.
                self.operator();
                return i + 1;
            }
            if self.t.is_ident(dot + 1) && self.top().operand {
                let private = self.t.byte(dot + 1) == b'#';
                let top = self.top();
                if top.chain_parts > 0
                    && top.chain_end as usize + 1 == i
                    && top.chain_parts < 200
                    && !private
                {
                    top.chain_parts += 1;
                    top.chain_end = dot as u32 + 1;
                } else {
                    top.chain_parts = 0;
                }
                top.last_field = if private { NO } else { dot as u32 + 1 };
                return dot + 2;
            }
            if byte == b'?' && self.top().operand {
                // `f?.(x)` and `a?.[i]`: the call or index of what stands before.
                let call = self.t.is_open(dot + 1, b'(');
                let top = self.top();
                if call && top.chain_end as usize + 1 == i {
                    top.chain_end = dot as u32;
                }
                if call && top.last_field as usize + 1 == i {
                    top.last_field = dot as u32;
                }
                return dot + 1;
            }
            self.operator();
            return dot + 1;
        }
        if byte == b'=' && self.is_assignment(i) {
            let next = self.assignment(i);
            self.operator();
            return next;
        }
        if byte == b'=' && self.t.is_pair(i, b'=', b'>') {
            self.operator();
            return i + 2;
        }
        if byte == b'?' {
            if self.ts && !self.t.is_pair(i, b'?', b'?') {
                // `name?: Type` and `(a?, b?) =>`: no conditional.
                let listed = self.top().kind == FrameKind::Group
                    && (self.t.is_punct(i + 1, b',') || self.t.is_close(i + 1, b')'));
                if listed || self.t.is_punct(i + 1, b':') {
                    self.operator();
                    return i + 1;
                }
            }
            self.operator();
            if self.t.is_pair(i, b'?', b'?') {
                return i + 2;
            }
            let top = self.top();
            top.ternary = top.ternary.saturating_add(1);
            return i + 1;
        }
        if byte == b':' {
            let ts = self.ts;
            let top = self.top();
            let annotation = ts
                && top.ternary == 0
                && match top.kind {
                    FrameKind::Group => true,
                    FrameKind::Block => (top.decl_until as usize) > i,
                    FrameKind::Class => (top.next_member as usize) > i,
                    FrameKind::Object | FrameKind::Enum => false,
                };
            if annotation {
                self.operator();
                let q = self.ty(i + 1);
                self.operand();
                return q.max(i + 1);
            }
            self.operator();
            let top = self.top();
            if top.ternary > 0 {
                top.ternary -= 1;
            } else if top.kind == FrameKind::Block {
                // After a label or a `case`.
                top.at_start = true;
            }
            return i + 1;
        }
        if byte == b',' {
            self.operator();
            let top = self.top();
            top.commas = true;
            if top.kind == FrameKind::Object || top.kind == FrameKind::Enum {
                top.at_start = true;
            } else if (top.decl_until as usize) > i {
                return self.declarator(i + 1, None);
            }
            return i + 1;
        }
        if byte == b'@' && self.ts {
            // In TypeScript a decorator is an expression: `@Input()` is a call.
            let top = self.top();
            if top.kind == FrameKind::Block && top.at_start && top.deco == NO {
                top.deco = i as u32;
                self.deco_refs = self.out.refs.len();
            }
            self.operator();
            return i + 1;
        }
        if byte == b'!' && self.ts && self.top().operand && !self.t.nl(i) {
            // `value!`: still an operand, but no longer a chain of names.
            if !(self.t.adjacent(i) && self.t.is_punct(i + 1, b'=')) {
                self.operand();
                return i + 1;
            }
        }
        if byte == b'<'
            && self.ts
            && let Some(next) = self.angle(i)
        {
            return next;
        }
        if byte == b'@' && self.t.is_ident(i + 1) {
            // A decorator: its name is no call.
            self.operator();
            let mut p = i + 1;
            while self.t.is_ident(p) && self.t.is_punct(p + 1, b'.') {
                p += 2;
            }
            return p + 1;
        }
        if (byte == b'+' || byte == b'-') && self.t.is_pair(i, byte, byte) && self.top().operand {
            // `x++`: still an operand, and a line break after it ends the statement.
            self.operand();
            return i + 2;
        }
        self.operator();
        if matches!(byte, b'+' | b'-' | b'*' | b'/' | b'%' | b'~' | b'!') {
            self.top().tight = true;
        }
        i + 1
    }

    /// True when the `=` at `i` assigns: it is not part of `==`, `=>`, `<=` or `+=`.
    pub(crate) fn is_assignment(&self, i: usize) -> bool {
        if self.t.adjacent(i) && (self.t.is_punct(i + 1, b'=') || self.t.is_punct(i + 1, b'>')) {
            return false;
        }
        if i > 0 && self.t.kind(i - 1) == Some(Kind::Punct) && self.t.adjacent(i - 1) {
            return false;
        }
        true
    }

    /// `exports.name = function ..`, `module.exports.name = ..` and
    /// `Type.prototype.name = function ..` outside functions: the token to go on from.
    pub(crate) fn assignment(&mut self, i: usize) -> usize {
        let top = self.top();
        let parts = top.chain_parts;
        let start = top.chain_start as usize;
        let end = top.chain_end as usize;
        if self.out.in_func() || !(2..=5).contains(&parts) || end + 1 != i || end < 2 {
            return i + 1;
        }
        let mut object = String::new();
        push_compact(
            &mut object,
            self.out.text(self.t.start(start), self.t.end(end - 2)),
        );
        if object.as_bytes().contains(&b'?') {
            return i + 1;
        }
        let mut owner: Option<&[u8]> = None;
        if parts == 3 && self.t.text(end - 2) == b"prototype" {
            owner = Some(self.t.text(start));
        } else if object != "exports" && object != "module.exports" {
            return i + 1;
        }
        let limit = self.top().close as usize;
        let q = self.value_end(i + 1, limit, true);
        let Value::Function(body) = self.value(i + 1, q) else {
            return i + 1;
        };
        if q <= i + 1 {
            return i + 1;
        }
        let span_start = self.t.start(start);
        let span_end = self.end_before(q);
        let sig_end = match body {
            Some(body) => self.t.start(body).min(span_end),
            None => span_end,
        };
        let mut pops = 0u8;
        if let Some(owner) = owner
            && self.out.push_virtual_scope(ScopeKind::Type, owner)
        {
            pops += 1;
        }
        let id = self.add(Decl {
            kind: if owner.is_some() {
                SymKind::Method
            } else {
                SymKind::Function
            },
            name: self.t.text(end),
            start: span_start,
            end: span_end,
            sig_start: span_start,
            sig_end,
            doc: None,
            scope: Some(ScopeKind::Func),
        });
        if id.is_some() {
            pops += 1;
        }
        self.end_scopes_at(q, pops);
        i + 1
    }

    pub(crate) fn ident(&mut self, i: usize) -> usize {
        let word = self.t.text(i);
        let top = self.top();
        let at_start = top.at_start;
        let kind = top.kind;
        if kind == FrameKind::Object && at_start {
            let next = self.member(i, false);
            if next > i {
                return next;
            }
            let plain = match self.t.kind(i + 1) {
                Some(Kind::Punct) => matches!(self.t.byte(i + 1), b':' | b','),
                Some(Kind::Close) => true,
                _ => false,
            };
            if plain {
                // A key, whatever the word.
                self.operator();
                self.top().operand = true;
                return i + 1;
            }
        }
        let deco = self.top().deco;
        if kind == FrameKind::Block
            && deco != NO
            && matches!(word, b"export" | b"class" | b"abstract")
        {
            // Decorators before a class: the declaration starts at the first.
            self.top().deco = NO;
            if let Some(next) = self.statement(i, deco as usize) {
                return next;
            }
        } else if kind == FrameKind::Block && at_start {
            self.top().deco = NO;
            self.carry_for(i, is_control(word));
            if let Some(next) = self.statement(i, i) {
                return next;
            }
        }
        if self.ts
            && let Some(next) = self.ts_word(i, word)
        {
            return next;
        }
        if (word == b"import" || word == b"new")
            && self.t.is_punct(i + 1, b'.')
            && self.t.is_ident(i + 2)
        {
            // `import.meta`, `new.target`: a value that is no name.
            self.operand();
            return i + 3;
        }
        if matches!(word, b"null" | b"true" | b"false") && !self.t.is_punct(i + 1, b':') {
            // Literals, not names: `null.x()` is a method of a value.
            self.operand();
            return i + 1;
        }
        // `await (f)(x)` is, to the reference's JavaScript grammar (not to its
        // TypeScript grammar), a call of something named `await`.
        let mut await_call = false;
        if word == b"await" && self.t.is_open(i + 1, b'(') && !self.ts {
            let after = self.t.after_group(i + 1);
            await_call = match self.t.kind(after) {
                Some(Kind::Open) => self.t.byte(after) != b'{',
                Some(Kind::Punct) => {
                    self.t.byte(after) == b'.' || self.t.is_pair(after, b'?', b'.')
                }
                _ => false,
            };
        }
        if word == b"of" && self.top().operand {
            // `for (x of xs)`; elsewhere `of` is a name like any other.
            self.operator();
            return i + 1;
        }
        if !is_keyword(word) || await_call || (word == b"import" && self.t.is_open(i + 1, b'(')) {
            if word == b"async" && self.is_function_start(i + 1) {
                self.operator();
                return i + 1;
            }
            // A name: an operand that a `.` or a `(` may go on from.
            let was_new = self.top().after_new && !self.top().operand;
            let tight = self.top().tight;
            self.operator();
            let top = self.top();
            top.tight = tight;
            top.after_new = was_new;
            top.operand = true;
            top.chain_start = i as u32;
            top.chain_parts = 1;
            top.chain_end = i as u32;
            return i + 1;
        }
        if word == b"function" {
            return self.function_expression(i);
        }
        if word == b"class" && (self.t.is_ident(i + 1) || self.t.is_open(i + 1, b'{')) {
            self.operator();
            return self.class(i, i, true);
        }
        if word == b"new" {
            self.operator();
            self.top().after_new = true;
            return i + 1;
        }
        if matches!(word, b"const" | b"let" | b"var") && self.top().kind == FrameKind::Group {
            // In the head of a `for`.
            self.operator();
            return self.declaration(i, i);
        }
        self.operator();
        if matches!(word, b"else" | b"do" | b"try" | b"finally" | b"catch") {
            self.top().at_start = true;
        }
        if matches!(word, b"return" | b"break" | b"continue") && self.t.nl(i + 1) {
            // Nothing follows on the line: the statement is over.
            let top = self.top();
            top.at_start = top.kind == FrameKind::Block;
        }
        if matches!(word, b"typeof" | b"void" | b"delete" | b"await") {
            self.top().tight = true;
        }
        i + 1
    }

    /// True when a function starts at `p`: `function`, or the parameters of an arrow.
    pub(crate) fn is_function_start(&mut self, p: usize) -> bool {
        if self.t.is_word(p, b"function") {
            return true;
        }
        if self.t.nl(p) {
            return false;
        }
        if self.t.is_ident(p) {
            return self.t.is_pair(p + 1, b'=', b'>');
        }
        let mut params = p;
        if self.ts && self.t.is_punct(params, b'<') {
            match self.try_type_params(params) {
                Some(after) => params = after,
                None => return false,
            }
        }
        if self.t.is_open(params, b'(') {
            let after = self.t.after_group(params);
            let arrow = self.returns_end(after);
            return self.t.is_pair(arrow, b'=', b'>');
        }
        false
    }

    /// `function` where a value stands: no symbol; its body is an operand.
    pub(crate) fn function_expression(&mut self, i: usize) -> usize {
        self.operator();
        let mut p = i + 1;
        if self.t.is_punct(p, b'*') {
            p += 1;
        }
        if self.t.is_ident(p) {
            p += 1;
        }
        if self.ts {
            p = self.function_head(p);
        }
        p
    }

    pub(crate) fn open(&mut self, i: usize) -> usize {
        let byte = self.t.byte(i);
        if byte == b'(' {
            let operand = self.top().operand;
            let control = i > 0
                && self.t.is_ident(i - 1)
                && matches!(
                    self.t.text(i - 1),
                    b"if" | b"for" | b"while" | b"switch" | b"catch" | b"with"
                )
                && !self.t.is_punct(i.max(2) - 2, b'.');
            let mut name = String::new();
            // `new (f()).Name(..)`: the parentheses are part of the constructor.
            let constructing = !operand && self.top().after_new;
            if operand {
                self.call_name(i, &mut name);
            }
            self.operand();
            self.top().after_new = constructing;
            self.push_frame(FrameKind::Group, i);
            self.top().control = control;
            self.top().call = operand;
            if !name.is_empty() {
                self.first_argument(i, name.as_bytes());
            }
            return i + 1;
        }
        if byte == b'[' {
            // `new table[key]()` names no constructor.
            let index = self.top().operand;
            self.top().after_new = false;
            self.operand();
            self.push_frame(FrameKind::Group, i);
            self.top().call = index;
            return i + 1;
        }
        // `{`.
        if self.is_container(i) {
            self.operand();
            self.push_frame(FrameKind::Group, i);
            return i + 1;
        }
        while let Some((tok, body)) = self.bodies.last().copied() {
            if (tok as usize) < i {
                // A body that never came.
                self.bodies.pop();
                continue;
            }
            if tok as usize == i {
                self.bodies.pop();
                self.operator();
                let kind = match body {
                    BodyKind::Statement | BodyKind::Function => FrameKind::Block,
                    BodyKind::Class | BodyKind::ClassValue => FrameKind::Class,
                    BodyKind::Enum => FrameKind::Enum,
                };
                self.push_frame(kind, i);
                self.top().value = body == BodyKind::ClassValue || body == BodyKind::Function;
                return i + 1;
            }
            break;
        }
        let after_paren = i > 0 && self.t.is_close(i - 1, b')');
        let top = self.top();
        let block = if (top.kind == FrameKind::Block && top.at_start) || i == 0 {
            Some(false)
        } else if after_paren {
            // The body of a function in an expression, or of `if (..)`.
            Some(!top.at_start)
        } else if self.t.is_pair(i.max(2) - 2, b'=', b'>') {
            Some(true)
        } else {
            None
        };
        match block {
            Some(value) => {
                self.operator();
                self.push_frame(FrameKind::Block, i);
                self.top().value = value;
            }
            None => {
                self.operand();
                self.push_frame(FrameKind::Object, i);
            }
        }
        i + 1
    }

    /// The call that the `(` or template at `open` makes of the operand before it.
    pub(crate) fn call_name(&mut self, open: usize, name: &mut String) {
        let top = self.top();
        let parts = top.chain_parts;
        let start = top.chain_start as usize;
        let end = top.chain_end as usize;
        let field = top.last_field;
        let new = top.after_new;
        top.after_new = false;
        let direct = parts >= 1 && end + 1 == open;
        if direct && parts == 1 {
            let word = self.t.text(start);
            if word == b"require" || word == b"import" {
                self.required(open);
                return;
            }
            if word == b"super" {
                return;
            }
        }
        // `f?.(x)` moved the end of the operand to the `.`; the name ends before `?.`.
        if direct && parts <= 4 {
            let last = if self.t.is_ident(end) {
                end
            } else {
                end.max(2) - 2
            };
            push_compact(name, self.out.text(self.t.start(start), self.t.end(last)));
            self.out.add_ref(
                RefKind::Call,
                name.as_bytes(),
                self.t.start(start),
                self.t.end(last),
            );
            if new {
                name.clear();
            }
        } else if field != NO && field as usize + 1 == open && !new {
            let field = field as usize;
            let at = if self.t.is_ident(field) {
                field
            } else {
                field.max(2) - 2
            };
            name.push('.');
            push_bytes(name, self.t.text(at));
            self.out.add_ref(
                RefKind::Call,
                name.as_bytes(),
                self.t.start(at),
                self.t.end(at),
            );
        }
    }

    /// `require("m")` and `import("m")` not bound to a name: the module.
    pub(crate) fn required(&mut self, open: usize) {
        if open as u32 == self.bound_call {
            return;
        }
        let first = open + 1;
        let Some(module) = self.literal(first) else {
            return;
        };
        let after = self.after_string(first);
        if !self.t.is_punct(after, b',') && after != self.t.mate_of(open) {
            return;
        }
        self.out.add_ref(
            RefKind::Import,
            module.as_bytes(),
            self.t.start(first),
            self.t.end(first),
        );
    }

    /// A string as the first argument of a call: a route registered with a router, or
    /// the URL of an HTTP client call.
    pub(crate) fn first_argument(&mut self, open: usize, name: &[u8]) {
        let first = open + 1;
        let Some(literal) = self.literal(first) else {
            return;
        };
        let close = self.t.mate_of(open);
        let after = self.after_string(first);
        let comma = self.t.is_punct(after, b',');
        if !comma && after != close {
            return;
        }
        let bytes = literal.as_bytes();
        let mut last = name.len();
        while last > 0 && name[last - 1] != b'.' {
            last -= 1;
        }
        let two = comma && after + 1 < close;
        if two && last > 1 && at(bytes, 0) == b'/' && at(name, 0) != b'.' {
            let object = sub(name, 0, last - 1);
            if http_method(sub(name, last, name.len())).is_some() && is_router_name(object) {
                let short = match normalize_route(bytes) {
                    Some(route) => route.len() <= MAX_NAME_BYTES && bytes.len() <= MAX_NAME_BYTES,
                    None => false,
                };
                if short {
                    self.out.add_ref(
                        RefKind::Route,
                        bytes,
                        self.t.start(first),
                        self.t.end(first),
                    );
                }
                let method = http_method(sub(name, last, name.len()));
                // A comment after the last argument is the reference's last argument.
                let handler = match self.t.last_argument(open) {
                    Some((a, b))
                        if b == a + 1
                            && self.t.is_ident(a)
                            && !self.t.comment_between(a, close) =>
                    {
                        Handler::Named(self.t.text(a))
                    }
                    _ => Handler::None,
                };
                self.out
                    .add_route(bytes, method, self.t.start(first), handler);
                return;
            }
        }
        if is_client_call(name, bytes) {
            self.out.add_ref(
                RefKind::ClientUrl,
                bytes,
                self.t.start(first),
                self.t.end(first),
            );
        }
    }

    // -----------------------------------------------------------------------
    // Where an expression ends
    // -----------------------------------------------------------------------

    /// The token where the expression that starts at `p` ends: a `;`, the end of the
    /// group (`limit`), a `,` when `commas` says so, or the first token of a new line
    /// that cannot go on with what stands before it.
    pub(crate) fn value_end(&mut self, p: usize, limit: usize, commas: bool) -> usize {
        let limit = if limit > self.t.n() {
            self.t.n()
        } else {
            limit
        };
        let mut q = p;
        // What stands before `q` is a finished operand.
        let mut operand = false;
        // TypeScript: how many `?` of a conditional wait for their `:`.
        let mut ternary = 0u32;
        // TypeScript: where the type of an annotation ended.
        let mut typed = NO as usize;
        while q < limit {
            match self.t.kind(q) {
                Some(Kind::Semi) => return q,
                Some(Kind::Close) => return q,
                Some(Kind::Open) => {
                    if operand && self.t.nl(q) && self.t.byte(q) == b'{' {
                        return q;
                    }
                    if q == typed && self.t.nl(q) {
                        // `name: Type` and on the next line `[key: string]: Type`.
                        return q;
                    }
                    let after = self.t.after_group(q);
                    q = if after > q { after } else { q + 1 };
                    operand = true;
                    continue;
                }
                Some(Kind::Punct) => {
                    let byte = self.t.byte(q);
                    if byte == b',' && commas {
                        return q;
                    }
                    if byte == b'@' && operand && self.t.nl(q) {
                        return q;
                    }
                    if self.ts {
                        // Types are stepped over whole: a `,` inside one separates
                        // nothing here.
                        let mut jump = None;
                        if byte == b'?' {
                            if self.t.is_punct(q + 1, b':') {
                                q += 1;
                                continue;
                            }
                            let other = self.t.is_pair(q, b'?', b'.')
                                || self.t.is_pair(q, b'?', b'?')
                                || (q > p && self.t.is_pair(q - 1, b'?', b'?'));
                            if !other {
                                ternary = ternary.saturating_add(1);
                            }
                        } else if byte == b':' {
                            if ternary > 0 {
                                ternary -= 1;
                            } else {
                                jump = self.try_type(q + 1);
                                if let Some(next) = jump {
                                    typed = next;
                                }
                            }
                        } else if byte == b'<' {
                            jump = self.try_angle(q, operand);
                        } else if byte == b'!'
                            && operand
                            && !self.t.nl(q)
                            && !(self.t.adjacent(q) && self.t.is_punct(q + 1, b'='))
                        {
                            q += 1;
                            continue;
                        }
                        if let Some(next) = jump {
                            q = if next > q { next } else { q + 1 };
                            operand = true;
                            continue;
                        }
                    }
                    // `x++` on its line end.
                    let postfix = (byte == b'+' || byte == b'-')
                        && operand
                        && q > p
                        && self.t.is_punct(q - 1, byte)
                        && self.t.adjacent(q - 1);
                    operand = postfix;
                }
                Some(Kind::Ident) => {
                    let word = self.t.text(q);
                    let joins =
                        matches!(word, b"in" | b"instanceof" | b"of" | b"as" | b"satisfies");
                    if operand && self.t.nl(q) && !joins {
                        return q;
                    }
                    if self.ts && operand && (word == b"as" || word == b"satisfies") {
                        if self.t.is_word(q + 1, b"const") {
                            q += 2;
                            continue;
                        }
                        if let Some(next) = self.try_type(q + 1) {
                            q = next;
                            continue;
                        }
                    }
                    let after_dot = q > p && self.t.is_punct(q - 1, b'.');
                    operand = after_dot || !(joins || expects_value(word) || is_declarator(word));
                }
                Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) | Some(Kind::Tag) => {
                    if operand && self.t.nl(q) {
                        return q;
                    }
                    operand = true;
                    if self.t.kind(q) == Some(Kind::Str) {
                        q = self.after_string(q);
                        continue;
                    }
                    if self.ts
                        && self.t.kind(q) == Some(Kind::Tag)
                        && self.t.is_punct(q + 1, b'<')
                        && let Some(after) = self.try_type_args(q + 1)
                    {
                        q = after;
                        continue;
                    }
                }
                None => return q,
            }
            q += 1;
        }
        limit
    }

    /// What the expression in `p..q` is, when it is one thing from end to end.
    pub(crate) fn value(&mut self, p: usize, q: usize) -> Value {
        let mut v = p;
        if self.t.is_word(v, b"await") {
            v += 1;
        }
        if (self.t.is_word(v, b"require") || self.t.is_word(v, b"import"))
            && self.t.is_open(v + 1, b'(')
        {
            if self.t.after_group(v + 1) == q {
                return Value::Required(v + 2, v + 1);
            }
            return Value::Other;
        }
        v = p;
        if self.t.is_word(v, b"async") && !self.t.nl(v + 1) && v + 1 < q {
            v += 1;
        }
        if self.t.is_word(v, b"function") {
            let mut params = v + 1;
            if self.t.is_punct(params, b'*') {
                params += 1;
            }
            if self.t.is_ident(params) {
                params += 1;
            }
            if self.ts
                && self.t.is_punct(params, b'<')
                && let Some(after) = self.try_type_params(params)
            {
                params = after;
            }
            if self.t.is_open(params, b'(') {
                let after = self.t.after_group(params);
                let body = self.body_after(after, q);
                if let Some(body) = body
                    && self.t.after_group(body) == q
                {
                    return Value::Function(Some(body));
                }
            }
            return Value::Other;
        }
        if self.ts && self.t.is_word(v, b"class") && v == p {
            let mut b = v + 1;
            if self.t.is_ident(b) && !matches!(self.t.text(b), b"extends" | b"implements") {
                b += 1;
            }
            if let Some(body) = self.class_body(b, q)
                && self.t.after_group(body) == q
            {
                return Value::Class(body);
            }
            return Value::Other;
        }
        if self.t.is_word(v, b"class") && v == p {
            let mut b = v + 1;
            while b < q {
                if self.t.is_open(b, b'{') {
                    if self.t.after_group(b) == q {
                        return Value::Class(b);
                    }
                    return Value::Other;
                }
                b = if self.t.kind(b) == Some(Kind::Open) {
                    self.t.after_group(b)
                } else {
                    b + 1
                };
            }
            return Value::Other;
        }
        // An arrow: `x =>`, `(a, b) =>`.
        let mut arrow = NO as usize;
        if self.ts
            && self.t.is_punct(v, b'<')
            && let Some(after) = self.try_type_params(v)
        {
            v = after;
        }
        if self.t.is_ident(v) && !is_keyword(self.t.text(v)) {
            arrow = v + 1;
        } else if self.t.is_open(v, b'(') {
            let after = self.t.after_group(v);
            arrow = self.returns_end(after);
        }
        if arrow < q && self.t.is_pair(arrow, b'=', b'>') {
            let body = arrow + 2;
            return Value::Function(if body < q { Some(body) } else { None });
        }
        Value::Other
    }

    /// The `{` of a function's body at or after `p`. In JavaScript it stands at `p`;
    /// in TypeScript a return type may stand before it.
    pub(crate) fn body_after(&mut self, p: usize, q: usize) -> Option<usize> {
        let p = self.returns_end(p);
        if p < q && self.t.is_open(p, b'{') {
            Some(p)
        } else {
            None
        }
    }

    /// The token after the return type that starts at `p` with a `:`; `p` when there
    /// is none, as always in JavaScript.
    pub(crate) fn returns_end(&mut self, p: usize) -> usize {
        if self.ts
            && self.t.is_punct(p, b':')
            && let Some(after) = self.try_type(p + 1)
        {
            return after;
        }
        p
    }

    // -----------------------------------------------------------------------
    // Statements
    // -----------------------------------------------------------------------

    /// Where the declaration whose body is the group at `body` ends: after the body,
    /// or after a `//` comment on the body's last line, which the reference grammar
    /// puts inside the declaration.
    pub(crate) fn declaration_end(&self, body: usize) -> u32 {
        let end = self.t.group_end(body);
        if !self.t.is_closed(body) {
            return end;
        }
        let after = self.t.after_group(body);
        if self.t.is_semi(after) && !self.t.nl(after) {
            return end;
        }
        match self.trailing(after) {
            Some(comment) => comment,
            None => end,
        }
    }

    /// Where the comments end that stand inside a declaration without a `;` whose
    /// last token stands before `tok`; see [`Toks::trailing_comment`].
    pub(crate) fn trailing(&self, tok: usize) -> Option<u32> {
        if !self.ts && self.t.is_close(tok, b'}') {
            // To the JavaScript grammar a `}` ends the declaration where it stands.
            return None;
        }
        self.t.trailing_comment(tok, self.ts)
    }

    /// A declaration at the start of a statement, `i`; `first` is where its span
    /// starts (an `export` before it). `None` when the statement is an expression.
    pub(crate) fn statement(&mut self, i: usize, first: usize) -> Option<usize> {
        let word = self.t.text(i);
        if self.ts {
            // No deeper than `export declare ..`: `ts_statement` comes back here only
            // for the word after a `declare`.
            if let Some(next) = self.ts_statement(i, first) {
                return Some(next);
            }
        }
        if word == b"import" {
            if self.t.is_open(i + 1, b'(') || self.t.is_punct(i + 1, b'.') {
                return None;
            }
            self.operator();
            let next = self.import(i);
            self.top().at_start = true;
            return Some(next);
        }
        if word == b"export" && (first == i || self.t.is_punct(first, b'@')) {
            self.operator();
            let next = self.export(i, first);
            if self.t.kind(next.max(1) - 1) == Some(Kind::Str) {
                // `export .. from "m"` is a whole statement.
                self.top().at_start = true;
            }
            return Some(next);
        }
        if matches!(word, b"const" | b"let" | b"var") {
            if word == b"let" && !(self.t.is_ident(i + 1) || self.t.kind(i + 1) == Some(Kind::Open))
            {
                return None;
            }
            self.operator();
            return Some(self.declaration(i, first));
        }
        let mut f = i;
        if word == b"async" && self.t.is_word(i + 1, b"function") && !self.t.nl(i + 1) {
            f = i + 1;
        }
        if self.t.is_word(f, b"function") {
            let mut name = f + 1;
            if self.t.is_punct(name, b'*') {
                name += 1;
            }
            let mut params = name + 1;
            if self.ts
                && self.t.is_punct(params, b'<')
                && let Some(after) = self.try_type_params(params)
            {
                params = after;
            }
            if !self.t.is_ident(name) || !self.t.is_open(params, b'(') {
                return None;
            }
            let after = self.t.after_group(params);
            let ret = self.returns_end(after);
            let body = if self.t.is_open(ret, b'{') {
                Some(ret)
            } else {
                None
            };
            self.operator();
            let start = self.t.start(first);
            let end = match body {
                Some(body) => self.declaration_end(body),
                None => {
                    if self.ts {
                        self.signature_end(ret)
                    } else {
                        self.t.end(after.max(1) - 1)
                    }
                }
            };
            let id = self.add(Decl {
                kind: SymKind::Function,
                name: self.t.text(name),
                start,
                end,
                sig_start: start,
                sig_end: match body {
                    Some(body) => self.t.start(body),
                    None => end,
                },
                doc: None,
                scope: Some(ScopeKind::Func),
            });
            let until = match body {
                Some(body) => {
                    self.bodies.push((body as u32, BodyKind::Statement));
                    self.t.after_group(body)
                }
                None => ret,
            };
            if id.is_some() {
                self.end_scopes_at(until, 1);
            }
            if self.ts {
                if params > name + 1 {
                    self.type_params(name + 1);
                }
                self.expect_return(params);
            }
            return Some(params);
        }
        if word == b"class" && self.t.is_ident(i + 1) {
            self.operator();
            return Some(self.class(i, first, false));
        }
        None
    }

    /// `class Name extends Base { .. }` from the `class` at `i`: the symbol when it has
    /// a name, the superclass, and the token to go on from.
    pub(crate) fn class(&mut self, i: usize, first: usize, value: bool) -> usize {
        let mut p = i + 1;
        let mut name = None;
        if self.t.is_ident(p) && !matches!(self.t.text(p), b"extends" | b"implements") {
            name = Some(p);
            p += 1;
        }
        // The body is the first `{` that is not inside the superclass expression.
        let limit = self.top().close as usize;
        let mut body = p;
        if self.ts {
            body = match self.class_body(p, limit) {
                Some(body) => body,
                None => return i + 1,
            };
        }
        while body < limit && !self.t.is_open(body, b'{') && !self.t.is_semi(body) {
            body = if self.t.kind(body) == Some(Kind::Open) {
                self.t.after_group(body)
            } else {
                body + 1
            };
        }
        if !self.t.is_open(body, b'{') || body >= limit {
            return i + 1;
        }
        let until = self.t.after_group(body);
        if let Some(name) = name {
            let start = self.t.start(first);
            let id = self.add(Decl {
                kind: SymKind::Class,
                name: self.t.text(name),
                start,
                end: if value {
                    self.class_value_end(i, body)
                } else {
                    self.declaration_end(body)
                },
                sig_start: start,
                sig_end: self.t.start(body),
                doc: None,
                scope: Some(ScopeKind::Type),
            });
            if let Some(id) = id {
                self.end_scopes_at(until, 1);
                if self.t.is_punct(first, b'@')
                    && !self.t.is_word(i.max(1) - 1, b"export")
                    && !self.t.is_word(i.max(2) - 2, b"export")
                {
                    // The decorators of a class that is not exported are inside it.
                    self.out.enclose_refs(self.deco_refs, id);
                }
            }
        } else {
            self.carry = None;
        }
        let kind = if value {
            BodyKind::ClassValue
        } else {
            BodyKind::Class
        };
        self.bodies.push((body as u32, kind));
        if self.ts {
            return self.ts_heritage(p, body);
        }
        self.heritage(p, body)
    }

    /// Where a class that stands as a value ends: after its body, and for
    /// `export = class .. { .. };` after the `;`.
    pub(crate) fn class_value_end(&self, i: usize, body: usize) -> u32 {
        let after = self.t.after_group(body);
        let exported = i >= 2 && self.t.is_punct(i - 1, b'=') && self.t.is_word(i - 2, b"export");
        if exported && self.t.is_semi(after) {
            return self.t.end(after);
        }
        self.t.group_end(body)
    }

    /// The superclass between `p` and the body: a type when it is a name, else an
    /// expression for the loop to read.
    pub(crate) fn heritage(&mut self, p: usize, body: usize) -> usize {
        if !self.t.is_word(p, b"extends") {
            return p.min(body);
        }
        let start = p + 1;
        let mut end = start;
        let mut parts = 0;
        if self.t.is_ident(start) {
            parts = 1;
            while self.t.is_punct(end + 1, b'.') && self.t.is_ident(end + 2) && end + 2 < body {
                end += 2;
                parts += 1;
            }
        }
        if parts >= 1 && end + 1 == body {
            if parts <= 4 {
                self.chain_ref(RefKind::Type, start, end);
            }
            return body;
        }
        start
    }

    /// `const a = .., b = ..` from its keyword at `i`.
    pub(crate) fn declaration(&mut self, i: usize, first: usize) -> usize {
        let limit = self.top().close as usize;
        // `for (const x of xs)` declares no symbol.
        let mut after_name = i + 2;
        if self.t.kind(i + 1) == Some(Kind::Open) {
            after_name = self.t.after_group(i + 1);
        }
        if self.t.is_word(after_name, b"of") || self.t.is_word(after_name, b"in") {
            return i + 1;
        }
        let end = self.value_end(i + 1, limit, false);
        // One variable when no `,` separates before the end.
        let mut single = self.value_end(i + 1, limit, true) >= end;
        let konst = self.t.text(i) == b"const";
        let top = self.top();
        top.decl_until = end as u32;
        top.decl_const = konst;
        let explicit = self.t.is_semi(end) && end < limit;
        let inside = if explicit {
            self.t.comment_before(end)
        } else {
            self.trailing(end).is_some()
        };
        if inside {
            // To the reference grammar a comment before the `;`, or a `//` comment on
            // the last line of a declaration without one, is inside the declaration,
            // and the reference then takes the declaration for more than one thing.
            single = false;
        }
        let span = if single {
            let stop = if explicit {
                self.t.end(end)
            } else {
                self.end_before(end)
            };
            Some((self.t.start(first), stop))
        } else {
            None
        };
        self.declarator(i + 1, span)
    }

    /// One variable of a declaration, from its name at `p`: its symbol, and the token
    /// its value starts at.
    pub(crate) fn declarator(&mut self, p: usize, span: Option<(u32, u32)>) -> usize {
        let until = self.top().decl_until as usize;
        let konst = self.top().decl_const;
        if p >= until {
            return p;
        }
        let q = self.value_end(p, until, true);
        let pattern = self.t.kind(p) == Some(Kind::Open);
        let name_end = if pattern {
            self.t.after_group(p)
        } else {
            p + 1
        };
        let eq = self.equals_after(name_end, q);
        let value = match eq {
            Some(eq) => self.value(eq + 1, q),
            None => Value::Other,
        };
        let next = if pattern {
            // The defaults inside a pattern are read by the loop.
            p
        } else {
            match eq {
                // TypeScript: the loop reads a type that stands after the name.
                Some(eq) => {
                    if self.ts && eq > name_end {
                        name_end
                    } else {
                        eq + 1
                    }
                }
                None => {
                    if self.ts && name_end < q {
                        name_end
                    } else {
                        q
                    }
                }
            }
        };
        if let Value::Required(module, open) = value {
            self.bound_call = open as u32;
            if let Some(literal) = self.literal(module) {
                let after = self.after_string(module);
                if after == self.t.mate_of(open) || self.t.is_punct(after, b',') {
                    self.bound(p, &literal);
                    return next;
                }
            }
            if pattern || !self.t.is_ident(p) {
                return next;
            }
        } else if pattern || !self.t.is_ident(p) {
            return next;
        }
        let (start, end) = match span {
            Some(span) => span,
            None => (self.t.start(p), self.end_before(q.max(p + 1))),
        };
        if eq.is_none() {
            // A name alone: a line break after it ends the statement.
            self.top().operand = true;
        }
        if span.is_none() {
            // One of several: a comment above it inside the declaration is its own.
            if let Some(doc) = self.t.doc_for(self.out, p) {
                self.carry = Some(doc);
            }
        }
        match value {
            Value::Function(body) => {
                let id = self.add(Decl {
                    kind: SymKind::Function,
                    name: self.t.text(p),
                    start,
                    end,
                    sig_start: start,
                    sig_end: match body {
                        Some(body) => self.t.start(body).min(end),
                        None => end,
                    },
                    doc: None,
                    scope: Some(ScopeKind::Func),
                });
                if id.is_some() {
                    self.end_scopes_at(q, 1);
                }
            }
            Value::Class(body) => {
                let id = self.add(Decl {
                    kind: SymKind::Class,
                    name: self.t.text(p),
                    start,
                    end,
                    sig_start: start,
                    sig_end: self.t.start(body).min(end),
                    doc: None,
                    scope: Some(ScopeKind::Type),
                });
                if id.is_some() {
                    self.end_scopes_at(q, 1);
                }
            }
            _ => {
                if !self.out.in_func() {
                    self.add(Decl {
                        kind: if konst { SymKind::Const } else { SymKind::Var },
                        name: self.t.text(p),
                        start,
                        end,
                        sig_start: start,
                        sig_end: end,
                        doc: None,
                        scope: None,
                    });
                }
            }
        }
        next
    }

    /// The `=` of a variable whose name ends before `p`. In JavaScript it stands at
    /// `p`; in TypeScript a type may stand before it.
    pub(crate) fn equals_after(&mut self, p: usize, q: usize) -> Option<usize> {
        let p = if self.ts { self.annotation_end(p) } else { p };
        if p < q && self.t.is_punct(p, b'=') && self.is_assignment(p) {
            Some(p)
        } else {
            None
        }
    }

    /// The names a `require` is bound to, at `p`: `x`, or `{ a, b: c }`.
    pub(crate) fn bound(&mut self, p: usize, module: &str) {
        if self.t.is_ident(p) {
            let mut name = String::from(module);
            name.push_str("#* as ");
            push_bytes(&mut name, self.t.text(p));
            self.out.add_ref(
                RefKind::Import,
                name.as_bytes(),
                self.t.start(p),
                self.t.end(p),
            );
            return;
        }
        if !self.t.is_open(p, b'{') {
            return;
        }
        let close = self.t.mate_of(p);
        let mut e = p + 1;
        while e < close {
            let mut end = e;
            while end < close && !self.t.is_punct(end, b',') {
                end = if self.t.kind(end) == Some(Kind::Open) {
                    self.t.after_group(end)
                } else {
                    end + 1
                };
            }
            if self.t.is_ident(e) && end == e + 1 {
                let mut name = String::from(module);
                name.push('#');
                push_bytes(&mut name, self.t.text(e));
                self.out.add_ref(
                    RefKind::Import,
                    name.as_bytes(),
                    self.t.start(e),
                    self.t.end(e),
                );
            } else if end > e + 2 && self.t.is_punct(e + 1, b':') && self.t.is_ident(e) {
                // `key: alias`; the alias as written, a pattern too.
                let stop = self.end_before(end);
                let mut name = String::from(module);
                name.push('#');
                push_bytes(&mut name, self.t.text(e));
                name.push_str(" as ");
                push_bytes(&mut name, self.out.text(self.t.start(e + 2), stop));
                self.out
                    .add_ref(RefKind::Import, name.as_bytes(), self.t.start(e), stop);
            }
            e = end + 1;
        }
    }

    /// `import ..` from its keyword at `i`: one reference per name taken, or the
    /// module alone. Nothing inside is read further.
    pub(crate) fn import(&mut self, i: usize) -> usize {
        // The module is the first string of the statement.
        let limit = self.top().close as usize;
        let mut names = i + 1;
        if self.ts {
            let mut bound = i + 1;
            if self.t.is_word(bound, b"type")
                && self.t.is_ident(bound + 1)
                && self.t.is_punct(bound + 2, b'=')
            {
                bound += 1;
            }
            if self.t.is_ident(bound) && self.t.is_punct(bound + 1, b'=') {
                // `import fs = require("fs")`: the reference reads nothing from it.
                return self.value_end(bound + 2, limit, false);
            }
            if self.t.is_word(names, b"type") {
                let typed = match self.t.kind(names + 1) {
                    Some(Kind::Open) => true,
                    Some(Kind::Punct) => self.t.byte(names + 1) == b'*',
                    Some(Kind::Ident) => !self.t.is_word(names + 1, b"from"),
                    _ => false,
                };
                if typed {
                    names += 1;
                }
            }
        }
        let mut source = i + 1;
        while source < limit && self.t.kind(source) != Some(Kind::Str) {
            if self.t.is_semi(source) || source > i + 4000 {
                return source;
            }
            let word = self.t.text(source);
            if self.t.nl(source)
                && self.t.is_ident(source)
                && is_keyword(word)
                && word != b"default"
            {
                return source;
            }
            source = if self.t.kind(source) == Some(Kind::Open) {
                self.t.after_group(source)
            } else {
                source + 1
            };
        }
        if source >= limit {
            return source;
        }
        let mut after = self.after_string(source);
        if (self.t.is_word(after, b"with") || self.t.is_word(after, b"assert"))
            && self.t.is_open(after + 1, b'{')
        {
            after = self.t.after_group(after + 1);
        }
        let Some(module) = self.literal(source) else {
            return after;
        };
        let mut any = false;
        let mut p = names;
        while p < source {
            if self.t.is_open(p, b'{') {
                let close = self.t.mate_of(p);
                let mut e = p + 1;
                while e < close {
                    let mut end = e;
                    while end < close && !self.t.is_punct(end, b',') {
                        end += 1;
                    }
                    if end > e {
                        any |= self.import_spec(&module, e, end, true);
                    }
                    e = end + 1;
                }
                p = self.t.after_group(p);
            } else if self.t.is_punct(p, b'*')
                && self.t.is_word(p + 1, b"as")
                && self.t.is_ident(p + 2)
            {
                let mut name = module.clone();
                name.push_str("#* as ");
                push_bytes(&mut name, self.t.text(p + 2));
                self.out.add_ref(
                    RefKind::Import,
                    name.as_bytes(),
                    self.t.start(p),
                    self.t.end(p + 2),
                );
                any = true;
                p += 3;
            } else if self.t.is_ident(p) && !self.t.is_word(p, b"from") {
                let mut name = module.clone();
                name.push_str("#default as ");
                push_bytes(&mut name, self.t.text(p));
                self.out.add_ref(
                    RefKind::Import,
                    name.as_bytes(),
                    self.t.start(p),
                    self.t.end(p),
                );
                any = true;
                p += 1;
            } else {
                p += 1;
            }
        }
        if !any {
            self.out.add_ref(
                RefKind::Import,
                module.as_bytes(),
                self.t.start(source),
                self.t.end(source),
            );
        }
        after
    }

    /// One `name` or `name as alias` of an import or export list, in `e..end`.
    pub(crate) fn import_spec(&mut self, module: &str, e: usize, end: usize, alias: bool) -> bool {
        let whole = e;
        let mut e = e;
        if self.ts && self.t.is_word(e, b"type") && end > e + 1 {
            // `type Name`, but not a thing named `type`: `type as alias`.
            let renamed = self.t.is_word(e + 1, b"as") && end == e + 3;
            if !renamed {
                e += 1;
            }
        }
        let named = self.t.is_ident(e) || self.t.kind(e) == Some(Kind::Str);
        if !named {
            return false;
        }
        let mut name = String::from(module);
        name.push('#');
        push_bytes(&mut name, self.t.text(e));
        if alias && end == e + 3 && self.t.is_word(e + 1, b"as") {
            name.push_str(" as ");
            push_bytes(&mut name, self.t.text(e + 2));
        }
        self.out.add_ref(
            RefKind::Import,
            name.as_bytes(),
            self.t.start(whole),
            self.t.end(end - 1),
        );
        true
    }

    /// `export ..` from its keyword at `i`.
    pub(crate) fn export(&mut self, i: usize, first: usize) -> usize {
        let mut p = i + 1;
        if self.ts
            && self.t.is_word(p, b"type")
            && (self.t.is_open(p + 1, b'{') || self.t.is_punct(p + 1, b'*'))
        {
            p += 1;
        }
        if self.t.is_open(p, b'{') || self.t.is_punct(p, b'*') {
            // `export { a, b as c } from "m"`, `export * from "m"`.
            let list = if self.t.is_open(p, b'{') {
                Some(p)
            } else {
                None
            };
            let mut source = match list {
                Some(open) => self.t.after_group(open),
                None => p + 1,
            };
            if list.is_none() && self.t.is_word(source, b"as") {
                source += 2;
            }
            if !self.t.is_word(source, b"from") || self.t.kind(source + 1) != Some(Kind::Str) {
                // `export { a, b }`: a whole statement.
                if list.is_some() {
                    self.top().at_start = true;
                }
                return source;
            }
            source += 1;
            let after = self.after_string(source);
            let Some(module) = self.literal(source) else {
                return after;
            };
            let mut any = false;
            if let Some(open) = list {
                let close = self.t.mate_of(open);
                let mut e = open + 1;
                while e < close {
                    let mut end = e;
                    while end < close && !self.t.is_punct(end, b',') {
                        end += 1;
                    }
                    if end > e {
                        any |= self.import_spec(&module, e, end, false);
                    }
                    e = end + 1;
                }
            }
            if !any {
                let mut name = module;
                name.push_str("#*");
                self.out.add_ref(
                    RefKind::Import,
                    name.as_bytes(),
                    self.t.start(source),
                    self.t.end(source),
                );
            }
            return after;
        }
        if self.t.is_word(p, b"default") {
            p += 1;
        }
        if self.ts
            && self.t.is_punct(p, b'=')
            && self.t.is_word(p + 1, b"class")
            && self.t.is_ident(p + 2)
        {
            // `export = class Name { .. }`.
            return self.class(p + 1, first, true);
        }
        if self.t.is_ident(p)
            && let Some(next) = self.statement(p, first)
        {
            return next;
        }
        p
    }

    // -----------------------------------------------------------------------
    // Members of classes and object literals
    // -----------------------------------------------------------------------

    /// A member that starts at `i`: a method (in an object literal a function), or in
    /// a class a field. Returns `i` when an entry of an object literal is no method.
    pub(crate) fn member(&mut self, i: usize, in_class: bool) -> usize {
        let limit = self.top().close as usize;
        let mut p = i;
        // Where the comment above the member is looked for, and where a field starts.
        let mut whole = i;
        if in_class {
            // Decorators stand before the member and are part of it.
            while self.t.is_punct(p, b'@') {
                p += 1;
                while self.t.is_ident(p) && self.t.is_punct(p + 1, b'.') {
                    p += 2;
                }
                if self.t.is_ident(p) {
                    p += 1;
                }
                if self.t.is_open(p, b'(') {
                    p = self.t.after_group(p);
                }
            }
            if self.ts && p > i {
                // In TypeScript they are expressions that the loop reads; the member
                // is read when the loop comes to it.
                self.operator();
                let top = self.top();
                if top.member_start == NO {
                    top.member_start = i as u32;
                }
                top.next_member = p as u32;
                return i + 1;
            }
            let top = self.top();
            if top.member_start != NO {
                whole = top.member_start as usize;
                top.member_start = NO;
            }
        }
        let first = p;
        if in_class {
            self.top().ternary = 0;
        }
        if in_class && self.t.is_word(p, b"static") && self.t.is_open(p + 1, b'{') {
            // A static block.
            self.operator();
            self.bodies.push((p as u32 + 1, BodyKind::Statement));
            self.top().next_member = self.t.after_group(p + 1) as u32;
            return p + 1;
        }
        // Modifiers, unless the word is itself the name.
        loop {
            if p >= limit {
                break;
            }
            if self.t.is_punct(p, b'*') {
                p += 1;
                continue;
            }
            let word = self.t.text(p);
            let modifier = self.t.is_ident(p) && self.is_modifier(word, in_class);
            if !modifier {
                break;
            }
            let names = match self.t.kind(p + 1) {
                Some(Kind::Ident) | Some(Kind::Str) | Some(Kind::Num) => true,
                Some(Kind::Open) => self.t.byte(p + 1) == b'[',
                Some(Kind::Punct) => self.t.byte(p + 1) == b'*',
                _ => false,
            };
            if !names {
                break;
            }
            p += 1;
        }
        let name = p;
        if self.ts
            && in_class
            && self.t.is_open(name, b'[')
            && self.t.is_ident(name + 1)
            && self.t.is_punct(name + 2, b':')
        {
            // An index signature: `[key: string]: Value`.
            self.operator();
            let after = self.t.after_group(name);
            self.ty(name + 3);
            let mut q = after;
            if self.t.is_punct(q, b':') {
                q = self.ty(q + 1);
            }
            let q = q.max(after);
            self.top().next_member = q as u32;
            return q;
        }
        let (name_start, name_end, after_name) = match self.t.kind(name) {
            Some(Kind::Ident) | Some(Kind::Str) | Some(Kind::Num) => {
                (self.t.start(name), self.t.end(name), name + 1)
            }
            Some(Kind::Open) => {
                if self.t.byte(name) != b'[' {
                    return self.no_member(i, in_class);
                }
                (
                    self.t.start(name),
                    self.t.group_end(name),
                    self.t.after_group(name),
                )
            }
            _ => return self.no_member(i, in_class),
        };
        if name >= limit {
            return self.no_member(i, in_class);
        }
        let text = self.out.text(name_start, name_end);
        let computed = self.t.kind(name) == Some(Kind::Open);
        let params = self.params_after(after_name);
        if self.t.is_open(params, b'(') && params < limit {
            let after = self.t.after_group(params);
            let ret = self.returns_end(after);
            let body = if ret < limit && self.t.is_open(ret, b'{') {
                Some(ret)
            } else {
                None
            };
            if body.is_none() && !in_class {
                return i;
            }
            // In TypeScript a method without a body is a signature, and a symbol.
            if body.is_none() && !self.ts {
                return self.no_member(i, in_class);
            }
            let doc = self.t.doc_for(self.out, whole);
            // In TypeScript the decorators of a method stand before it, not in it.
            let start = self.t.start(if self.ts { first } else { i });
            let kind = if in_class && self.out.in_type() {
                SymKind::Method
            } else {
                SymKind::Function
            };
            self.operator();
            let end = match body {
                Some(body) => self.t.group_end(body),
                None => self.end_before(ret),
            };
            let id = self.add(Decl {
                kind,
                name: text,
                start,
                end,
                sig_start: start,
                sig_end: match body {
                    Some(body) => self.t.start(body),
                    None => end,
                },
                doc,
                scope: Some(ScopeKind::Func),
            });
            let until = match body {
                Some(body) => self.t.after_group(body),
                None => ret,
            };
            if id.is_some() {
                self.end_scopes_at(until, 1);
            }
            if let Some(body) = body {
                self.bodies.push((body as u32, BodyKind::Statement));
            }
            if in_class {
                self.top().next_member = until as u32;
            } else {
                self.top().at_start = false;
            }
            if self.ts {
                let mut generics = after_name;
                if self.t.is_punct(generics, b'?') || self.t.is_punct(generics, b'!') {
                    generics += 1;
                }
                if self.t.is_punct(generics, b'<') {
                    self.type_params(generics);
                }
                self.expect_return(params);
                if generics < params {
                    return params;
                }
            }
            if computed {
                // A computed name is read by the loop, inside the member.
                return name;
            }
            return params;
        }
        if !in_class {
            return i;
        }
        // A field: to the end of its value.
        let q = self.value_end(name, limit, false);
        let eq = self.equals_after(after_name, q);
        let value = match eq {
            Some(eq) => self.value(eq + 1, q),
            None => Value::Other,
        };
        let doc = self.t.doc_for(self.out, whole);
        let start = self.t.start(whole);
        let end = self.end_before(q.max(name + 1));
        self.operator();
        let function = matches!(value, Value::Function(_));
        let sig_end = match value {
            Value::Function(Some(body)) => self.t.start(body).min(end),
            _ => end,
        };
        let id = self.add(Decl {
            kind: if function {
                SymKind::Method
            } else {
                SymKind::Field
            },
            name: text,
            start,
            end,
            sig_start: start,
            sig_end,
            doc,
            scope: if function {
                Some(ScopeKind::Func)
            } else {
                None
            },
        });
        if function && id.is_some() {
            self.end_scopes_at(q, 1);
        }
        self.top().next_member = q as u32;
        if computed {
            return name;
        }
        if self.ts && after_name < q && !self.t.is_punct(after_name, b'=') {
            // `name?: Type = value`: the loop reads the type.
            return after_name;
        }
        match eq {
            Some(eq) => eq + 1,
            None => q.max(i + 1),
        }
    }

    /// What is no member: in a class the token is stepped over.
    pub(crate) fn no_member(&mut self, i: usize, in_class: bool) -> usize {
        if !in_class {
            return i;
        }
        self.operator();
        self.top().next_member = i as u32 + 1;
        if self.t.kind(i) == Some(Kind::Open) {
            // Read as an expression.
            let after = self.t.after_group(i);
            self.top().next_member = after as u32;
            return self.open(i);
        }
        i + 1
    }

    pub(crate) fn is_modifier(&self, word: &[u8], in_class: bool) -> bool {
        if matches!(word, b"async" | b"get" | b"set") {
            return true;
        }
        if in_class && self.ts {
            let typed = matches!(
                word,
                b"public"
                    | b"private"
                    | b"protected"
                    | b"readonly"
                    | b"abstract"
                    | b"override"
                    | b"declare"
                    | b"accessor"
            );
            if typed {
                return true;
            }
        }
        in_class && word == b"static"
    }

    /// The `(` of a member's parameters at or after `p`. In JavaScript it stands at
    /// `p`; in TypeScript `?` and type parameters may stand before it. `p` when there
    /// is none.
    pub(crate) fn params_after(&mut self, p: usize) -> usize {
        if !self.ts {
            return p;
        }
        let mut q = p;
        if self.t.is_punct(q, b'?') || self.t.is_punct(q, b'!') {
            q += 1;
        }
        if self.t.is_punct(q, b'<') {
            match self.try_type_params(q) {
                Some(after) => q = after,
                None => return p,
            }
        }
        if self.t.is_open(q, b'(') { q } else { p }
    }
}

/// Words that start a declaration and so never end an operand.
fn is_declarator(word: &[u8]) -> bool {
    matches!(
        word,
        b"const" | b"let" | b"var" | b"function" | b"class" | b"async"
    )
}
