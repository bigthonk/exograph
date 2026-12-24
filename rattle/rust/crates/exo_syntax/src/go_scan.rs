//! The Go scanner: declarations into symbols; imports, calls and type names into
//! references.
//!
//! As in the reference (`lang_go.rs`): the `package` clause is a `module` symbol that
//! encloses nothing; a method is `Receiver.Name`, with the receiver's type found after
//! the scan; `type` declarations give `struct`, `interface` or `type`, with fields and
//! interface methods; `const` and `var` outside function bodies give `const` and `var`.
//! Imports are their paths (`path as alias` when renamed). Every type name is a `type`
//! reference but the predeclared ones.
//!
//! The scanner is a loop over the tokens with one frame per open bracket (no recursion
//! on nesting). Types are read by functions that call each other to a fixed depth;
//! deeper types are left to the loop, which then reads their names as expressions.
//!
//! Go needs to know where a type stands to tell a type name from a value. The places:
//! declarations, signatures, composite literals (`T{`, `[]T{`, `map[K]V{`), conversions
//! written with a type (`[]T(x)`, `Name[T](x)`), `x.(T)`, the cases of a type switch,
//! and the first argument of `new` and `make`.

use crate::brace::{Kind, Toks};
use crate::go_lex::{is_keyword, lex};
use crate::model::{RefKind, SymKind};
use crate::out::{Decl, Handler, MAX_NAME_BYTES, Out, ScopeKind};
use crate::route::{http_method, is_client_call, is_grpc_method, normalize_route};
use crate::text::{push_compact, string_literal, sub};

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
    let mut go = Go {
        out,
        t: Toks::new(src, lexed),
        frames: Vec::new(),
        first_now: false,
    };
    go.run();
}

fn is_predeclared(word: &[u8]) -> bool {
    matches!(
        word,
        b"any"
            | b"bool"
            | b"byte"
            | b"comparable"
            | b"complex128"
            | b"complex64"
            | b"error"
            | b"float32"
            | b"float64"
            | b"int"
            | b"int16"
            | b"int32"
            | b"int64"
            | b"int8"
            | b"rune"
            | b"string"
            | b"uint"
            | b"uint16"
            | b"uint32"
            | b"uint64"
            | b"uint8"
            | b"uintptr"
    )
}

/// What a bracketed list of types holds.
struct Shape {
    /// It can be nothing but types: `[]T`, `map[K]V`, or two entries and more.
    sure: bool,
    /// How many `Name[..]` stand inside.
    generics: u32,
    /// How many `pkg.Name` stand inside.
    qualified: u32,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum FrameKind {
    /// Statements.
    Block,
    /// The specs of `const ( .. )` or `var ( .. )`.
    Specs,
    /// `( .. )`: arguments or a parenthesised expression.
    Paren,
    /// `[ .. ]` after an operand.
    Index,
    /// The elements of a composite literal.
    Literal,
}

struct Frame {
    /// The token where the group ends.
    close: u32,
    kind: FrameKind,
    /// How many scopes end with the frame.
    pops: u8,
    /// A statement or a spec may start here.
    at_start: bool,
    /// In the header of `if`, `for`, `switch` or `select`: the next `{` is its body.
    header: bool,
    /// The header had `.(type)`.
    type_switch: bool,
    /// The body of a type switch: what follows `case` is types.
    cases_are_types: bool,
    /// For [`FrameKind::Specs`]: `const` rather than `var`.
    constant: bool,
    /// For [`FrameKind::Specs`]: the span of the whole declaration, when its symbols
    /// take it.
    decl_span: Option<(u32, u32)>,
    /// A doc comment above the declaration that its first symbol may take.
    carry: Option<(u32, u32)>,
    /// An operand was read: what follows is an operator, a call or an index.
    operand: bool,
    /// The operand is `a`, `a.b`, ...: the token it starts at, how many names it has
    /// (0 when it is not of that shape) and its last token.
    chain_start: u32,
    chain_parts: u8,
    chain_end: u32,
    /// The operand ended with `.name`: the token of the name.
    last_field: u32,
    /// The operand was read as a type: a `{` after it is a composite literal.
    typed: bool,
    /// The `(` at this token calls the operand though type arguments stand between.
    call_at: u32,
    /// No statement of this block, or of this `case`, has started: comments here
    /// belong to the block and document nothing.
    first: bool,
    /// After `case` or `default`, before its `:`.
    in_case: bool,
}

struct Go<'o, 'a> {
    out: &'o mut Out<'a>,
    t: Toks<'a>,
    frames: Vec<Frame>,
    /// The token in hand starts the first statement of its block or case.
    first_now: bool,
}

impl<'o, 'a> Go<'o, 'a> {
    // -----------------------------------------------------------------------
    // Frames
    // -----------------------------------------------------------------------

    fn push_frame(&mut self, kind: FrameKind, open: usize, pops: u8) {
        let close = if open < self.t.n() {
            self.t.mate_of(open)
        } else {
            self.t.n()
        };
        self.frames.push(Frame {
            close: close as u32,
            kind,
            pops,
            at_start: kind == FrameKind::Block || kind == FrameKind::Specs,
            header: false,
            type_switch: false,
            cases_are_types: false,
            constant: false,
            decl_span: None,
            carry: None,
            operand: false,
            chain_start: NO,
            chain_parts: 0,
            chain_end: NO,
            last_field: NO,
            typed: false,
            call_at: NO,
            first: kind == FrameKind::Block && !self.frames.is_empty(),
            in_case: false,
        });
    }

    fn top(&mut self) -> &mut Frame {
        if self.frames.is_empty() {
            let n = self.t.n();
            self.push_frame(FrameKind::Block, n, 0);
        }
        let last = self.frames.len() - 1;
        &mut self.frames[last]
    }

    fn pop_frame(&mut self) {
        if let Some(frame) = self.frames.pop() {
            for _ in 0..frame.pops {
                self.out.pop_scope();
            }
        }
    }

    /// Nothing was read: an operator, a keyword or a separator came.
    fn operator(&mut self) {
        let top = self.top();
        top.operand = false;
        top.chain_parts = 0;
        top.chain_start = NO;
        top.chain_end = NO;
        top.last_field = NO;
        top.typed = false;
        top.call_at = NO;
        top.at_start = false;
    }

    /// An operand that is no name was read.
    fn operand(&mut self) {
        self.operator();
        self.top().operand = true;
    }

    fn run(&mut self) {
        let n = self.t.n();
        self.push_frame(FrameKind::Block, n, 0);
        let mut i = 0;
        while i < n {
            let next = self.step(i);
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
            self.operand();
            return i + 1;
        }
        let semi = self.t.kind(i) == Some(Kind::Semi);
        let top = self.top();
        let first = top.first;
        if !semi {
            top.first = false;
        }
        self.first_now = first;
        match self.t.kind(i) {
            Some(Kind::Semi) => {
                self.operator();
                self.top().at_start = true;
                i + 1
            }
            Some(Kind::Ident) => self.ident(i),
            Some(Kind::Str) => {
                self.see_string(i);
                self.operand();
                i + 1
            }
            Some(Kind::Num) | Some(Kind::Char) | Some(Kind::Tag) => {
                self.operand();
                i + 1
            }
            Some(Kind::Open) => self.open(i),
            Some(Kind::Close) => i + 1,
            Some(Kind::Punct) => self.punct(i),
            None => i + 1,
        }
    }

    // -----------------------------------------------------------------------
    // Expressions
    // -----------------------------------------------------------------------

    fn punct(&mut self, i: usize) -> usize {
        let byte = self.t.byte(i);
        if byte == b'.' {
            if self.t.is_open(i + 1, b'(') && self.top().operand {
                // `x.(T)`, or `x.(type)` in the header of a type switch.
                let open = i + 1;
                let close = self.t.mate_of(open);
                if self.t.is_word(open + 1, b"type") {
                    self.top().type_switch = true;
                } else {
                    self.ty(open + 1, 0);
                }
                self.operand();
                return self.t.after_group(open).max(close.min(open + 1));
            }
            if self.t.is_ident(i + 1) && self.top().operand {
                let top = self.top();
                if top.chain_parts > 0 && top.chain_end as usize + 1 == i && top.chain_parts < 200 {
                    top.chain_parts += 1;
                    top.chain_end = i as u32 + 1;
                } else {
                    top.chain_parts = 0;
                }
                top.last_field = i as u32 + 1;
                // `pkg.Name` may name a type.
                top.typed = top.chain_parts == 2;
                return i + 2;
            }
            self.operator();
            return i + 1;
        }
        if byte == b':' && !self.t.is_pair(i, b':', b'=') {
            // After a label or a `case`, a statement starts.
            let block = self.top().kind == FrameKind::Block;
            self.operator();
            if block {
                let top = self.top();
                top.at_start = true;
                if top.in_case {
                    top.in_case = false;
                    top.first = true;
                }
            }
            return i + 1;
        }
        self.operator();
        i + 1
    }

    fn ident(&mut self, i: usize) -> usize {
        let word = self.t.text(i);
        let at_start = self.top().at_start;
        let kind = self.top().kind;
        if at_start && kind == FrameKind::Specs {
            return self.spec(i);
        }
        if !is_keyword(word) {
            // A name: an operand that a `.`, `(`, `[` or `{` may go on from.
            self.operator();
            let top = self.top();
            top.operand = true;
            top.chain_start = i as u32;
            top.chain_parts = 1;
            top.chain_end = i as u32;
            top.typed = true;
            return i + 1;
        }
        if at_start && kind == FrameKind::Block {
            if word == b"package" && self.t.is_ident(i + 1) && !self.t.nl(i + 1) {
                let doc = self.t.doc_for(self.out, i);
                self.out.add_sym(Decl {
                    kind: SymKind::Module,
                    name: self.t.text(i + 1),
                    start: self.t.start(i),
                    end: self.t.end(i + 1),
                    sig_start: self.t.start(i),
                    sig_end: self.t.end(i + 1),
                    doc,
                    scope: None,
                });
                self.operator();
                if !self.t.is_semi(i + 2) {
                    // `package a.b/c`.
                    self.out.partial = true;
                }
                return i + 2;
            }
            if word == b"import" {
                self.operator();
                return self.import(i);
            }
            if word == b"type" {
                self.operator();
                return self.type_declaration(i);
            }
            if word == b"const" || word == b"var" {
                self.operator();
                return self.value_declaration(i, word == b"const");
            }
            if word == b"func" && self.frames.len() == 1 {
                let named = self.t.is_ident(i + 1)
                    || (self.t.is_open(i + 1, b'(') && self.t.is_ident(self.t.after_group(i + 1)));
                if named {
                    self.operator();
                    return self.function(i);
                }
            }
        }
        if word == b"func" {
            // A function literal, or a function type before a conversion.
            let after = self.signature(i + 1, 0);
            self.operand();
            if self.t.is_open(after, b'{') {
                self.push_frame(FrameKind::Block, after, 0);
                return after + 1;
            }
            self.top().typed = true;
            return after;
        }
        if matches!(word, b"struct" | b"interface" | b"map" | b"chan") {
            let after = self.ty(i, 0);
            self.operand();
            self.top().typed = true;
            return after;
        }
        if matches!(word, b"if" | b"for" | b"switch" | b"select") {
            self.operator();
            if self.top().kind == FrameKind::Block {
                let top = self.top();
                top.header = true;
                top.type_switch = false;
            }
            return i + 1;
        }
        if (word == b"case" || word == b"default") && self.top().kind == FrameKind::Block {
            self.top().in_case = true;
        }
        if word == b"case" && self.top().cases_are_types {
            self.operator();
            // The types of the case, up to its `:`.
            let close = self.top().close as usize;
            let mut p = i + 1;
            while p < close && !self.t.is_punct(p, b':') && !self.t.is_semi(p) {
                let after = self.ty(p, 0);
                p = if after > p { after } else { p + 1 };
            }
            return p;
        }
        self.operator();
        i + 1
    }

    fn open(&mut self, i: usize) -> usize {
        let byte = self.t.byte(i);
        let operand = self.top().operand;
        if byte == b'(' {
            let mut name = String::new();
            if operand {
                self.call_name(i, &mut name);
            }
            self.operand();
            self.push_frame(FrameKind::Paren, i, 0);
            if !name.is_empty() {
                self.first_argument(i, name.as_bytes());
                if name == "new" || name == "make" {
                    // The first argument is a type.
                    return self.ty(i + 1, 0).max(i + 1);
                }
            }
            return i + 1;
        }
        if byte == b'[' {
            if !operand {
                // `[]T`, `[n]T`: a type that a literal or a conversion follows.
                let after = self.ty(i, 0);
                self.operand();
                self.top().typed = true;
                return after.max(i + 1);
            }
            if let Some(after) = self.generic(i) {
                return after;
            }
            self.operand();
            self.push_frame(FrameKind::Index, i, 0);
            return i + 1;
        }
        // `{`.
        let top = self.top();
        let named = top.chain_parts >= 1;
        if top.header && top.kind == FrameKind::Block && (named || !(top.operand && top.typed)) {
            let types = top.type_switch;
            top.header = false;
            top.type_switch = false;
            self.operator();
            self.push_frame(FrameKind::Block, i, 0);
            self.top().cases_are_types = types;
            return i + 1;
        }
        if top.operand && top.typed {
            if top.chain_parts >= 1 && top.chain_end as usize + 1 == i {
                let start = top.chain_start as usize;
                let end = top.chain_end as usize;
                self.type_name(start, end);
            }
            self.operand();
            self.push_frame(FrameKind::Literal, i, 0);
            return i + 1;
        }
        let inner = if top.kind == FrameKind::Literal && !top.operand {
            FrameKind::Literal
        } else {
            FrameKind::Block
        };
        self.operand();
        self.push_frame(inner, i, 0);
        i + 1
    }

    /// The brackets at `open` after an operand, when the reference grammar reads them
    /// as type arguments and not as an index: the token to go on from. Its readings,
    /// found by probing it:
    ///
    /// * `N[T](x)` with one argument is a conversion to the type `N[T]`;
    /// * `N[A, B](..)` otherwise is a call of `N` with type arguments;
    /// * `N[T]{..}` is a composite literal;
    /// * `N[A, B]`, `N[[]T]`, `N[p.A][p.B]`, `N[A][[]T]` are generic types.
    ///
    /// `N` is a name or `pkg.Name`; `T` has the shape of a type.
    fn generic(&mut self, open: usize) -> Option<usize> {
        let after = self.t.after_group(open);
        if after <= open + 2 {
            return None;
        }
        let top = self.top();
        let named =
            top.chain_parts >= 1 && top.chain_parts <= 2 && top.chain_end as usize + 1 == open;
        let start = top.chain_start as usize;
        let end = top.chain_end as usize;
        let header = top.header;
        let callable = (top.chain_parts >= 1 && top.chain_end as usize + 1 == open)
            || (top.last_field != NO && top.last_field as usize + 1 == open);
        if top.chain_parts == 1 && matches!(self.t.text(start), b"new" | b"make") {
            return None;
        }
        let shape = self.bracket_shape(open, 0)?;
        let weight = shape.generics + shape.qualified;
        if self.t.is_open(after, b'(') && !self.t.nl(after) {
            if named && self.one_argument(after) {
                self.type_name(start, end);
                self.type_arguments(open, 0);
                self.operand();
                return Some(after);
            }
            if (shape.sure || weight >= 1) && callable {
                self.type_arguments(open, 0);
                let top = self.top();
                top.call_at = after as u32;
                return Some(after);
            }
            return None;
        }
        if !named {
            return None;
        }
        if self.t.is_open(after, b'{') && !header {
            self.type_name(start, end);
            self.type_arguments(open, 0);
            self.operand();
            self.top().typed = true;
            return Some(after);
        }
        if self.t.is_open(after, b'[') && !self.t.nl(after) {
            let second = self.bracket_shape(after, 0)?;
            let generics = 1 + shape.generics + second.generics;
            let qualified = shape.qualified + second.qualified;
            let generic = shape.sure || second.sure || generics >= 2 || qualified >= 2;
            let last = self.t.after_group(after);
            if generic && (shape.sure || !self.t.is_open(last, b'(')) {
                self.type_name(start, end);
                self.type_arguments(open, 0);
                self.type_arguments(after, 0);
                self.operand();
                return Some(last);
            }
            return None;
        }
        let alone =
            shape.sure || shape.generics >= 2 || (shape.generics >= 1 && shape.qualified >= 2);
        if alone || self.parenthesised_conversion(start, after) {
            self.type_name(start, end);
            self.type_arguments(open, 0);
            self.operand();
            return Some(after);
        }
        None
    }

    /// `(*Name[T])(x)`: the parentheses that close at `close` hold only stars and a
    /// name that starts at `start`, and one argument follows.
    fn parenthesised_conversion(&mut self, start: usize, close: usize) -> bool {
        let top = self.top();
        if top.kind != FrameKind::Paren || top.close as usize != close {
            return false;
        }
        let mut p = start;
        while p > 0 && self.t.is_punct(p - 1, b'*') {
            p -= 1;
        }
        if p == 0 || !self.t.is_open(p - 1, b'(') || self.t.mate_of(p - 1) != close {
            return false;
        }
        if p >= 2 {
            // The parentheses are not the arguments of a call.
            match self.t.kind(p - 2) {
                Some(Kind::Ident) => {
                    if !is_keyword(self.t.text(p - 2)) {
                        return false;
                    }
                }
                Some(Kind::Close) | Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) => {
                    return false;
                }
                _ => {}
            }
        }
        self.t.is_open(close + 1, b'(') && self.one_argument(close + 1)
    }

    /// True when the parentheses at `open` hold one argument and no `...`.
    fn one_argument(&self, open: usize) -> bool {
        let close = self.t.mate_of(open);
        if close <= open + 1 {
            return false;
        }
        let end = self.entry_end(open + 1, close, Some(b','));
        if end < close && end + 1 < close {
            return false;
        }
        let last = if end < close { end } else { close };
        !(last >= 3 && self.t.is_punct(last - 1, b'.') && self.t.is_punct(last - 2, b'.'))
    }

    /// What the brackets at `open` hold, when every entry has the shape of a type.
    fn bracket_shape(&self, open: usize, depth: u32) -> Option<Shape> {
        let close = self.t.mate_of(open);
        let mut shape = Shape {
            sure: false,
            generics: 0,
            qualified: 0,
        };
        let mut count: u32 = 0;
        let mut p = open + 1;
        while p < close {
            let end = self.entry_end(p, close, Some(b','));
            if end == p || self.type_end(p, depth + 1, &mut shape) != Some(end) {
                return None;
            }
            count = count.saturating_add(1);
            if self.t.is_open(p, b'[')
                || matches!(
                    self.t.text(p),
                    b"map" | b"chan" | b"func" | b"struct" | b"interface"
                )
            {
                shape.sure = true;
            }
            p = end + 1;
        }
        if count == 0 {
            return None;
        }
        if count >= 2 {
            shape.sure = true;
        }
        Some(shape)
    }

    /// Where the type that starts at `p` ends, when the tokens there have the shape of
    /// a type. Nothing is recorded but the counts in `shape`.
    fn type_end(&self, p: usize, depth: u32, shape: &mut Shape) -> Option<usize> {
        if depth > MAX_DEPTH {
            return None;
        }
        match self.t.kind(p) {
            Some(Kind::Punct) => {
                if self.t.byte(p) == b'*' {
                    return self.type_end(p + 1, depth + 1, shape);
                }
                if self.t.is_pair(p, b'<', b'-') && self.t.is_word(p + 2, b"chan") {
                    return self.type_end(p + 3, depth + 1, shape);
                }
                None
            }
            Some(Kind::Open) => {
                let byte = self.t.byte(p);
                let after = self.t.after_group(p);
                if byte == b'[' {
                    return self.type_end(after, depth + 1, shape);
                }
                if byte == b'(' && self.type_end(p + 1, depth + 1, shape) == Some(self.t.mate_of(p))
                {
                    return Some(after);
                }
                None
            }
            Some(Kind::Ident) => {
                let word = self.t.text(p);
                if word == b"map" {
                    if !self.t.is_open(p + 1, b'[') {
                        return None;
                    }
                    return self.type_end(self.t.after_group(p + 1), depth + 1, shape);
                }
                if word == b"chan" {
                    let mut q = p + 1;
                    if self.t.is_pair(q, b'<', b'-') {
                        q += 2;
                    }
                    return self.type_end(q, depth + 1, shape);
                }
                if word == b"func" {
                    if !self.t.is_open(p + 1, b'(') {
                        return None;
                    }
                    let q = self.t.after_group(p + 1);
                    if self.t.is_open(q, b'(') {
                        return Some(self.t.after_group(q));
                    }
                    return match self.type_end(q, depth + 1, shape) {
                        Some(end) => Some(end),
                        None => Some(q),
                    };
                }
                if word == b"struct" || word == b"interface" {
                    if !self.t.is_open(p + 1, b'{') {
                        return None;
                    }
                    return Some(self.t.after_group(p + 1));
                }
                if is_keyword(word) {
                    return None;
                }
                let mut q = p + 1;
                if self.t.is_punct(q, b'.')
                    && self.t.is_ident(q + 1)
                    && !is_keyword(self.t.text(q + 1))
                {
                    q += 2;
                    shape.qualified += 1;
                }
                if self.t.is_open(q, b'[')
                    && let Some(inner) = self.bracket_shape(q, depth + 1)
                {
                    shape.generics += 1 + inner.generics;
                    shape.qualified += inner.qualified;
                    q = self.t.after_group(q);
                }
                Some(q)
            }
            _ => None,
        }
    }

    /// The type reference of a name read as an operand: `Name` or `pkg.Name`.
    fn type_name(&mut self, start: usize, end: usize) {
        if start == end {
            let word = self.t.text(start);
            if !is_predeclared(word) {
                self.out
                    .add_ref(RefKind::Type, word, self.t.start(start), self.t.end(start));
            }
            return;
        }
        let mut name = String::new();
        push_compact(
            &mut name,
            self.out.text(self.t.start(start), self.t.end(end)),
        );
        self.out.add_ref(
            RefKind::Type,
            name.as_bytes(),
            self.t.start(start),
            self.t.end(end),
        );
    }

    /// The call that the `(` at `open` makes of the operand before it: `f`, `a.b.c` up
    /// to four names, `.name` for a method of anything else.
    fn call_name(&mut self, open: usize, name: &mut String) {
        let top = self.top();
        let parts = top.chain_parts;
        let start = top.chain_start as usize;
        let end = top.chain_end as usize;
        let field = top.last_field as usize;
        let direct = end + 1 == open || top.call_at as usize == open;
        let after_field = field + 1 == open || top.call_at as usize == open;
        if (1..=4).contains(&parts) && direct {
            push_compact(name, self.out.text(self.t.start(start), self.t.end(end)));
            self.out.add_ref(
                RefKind::Call,
                name.as_bytes(),
                self.t.start(start),
                self.t.end(end),
            );
        } else if top.last_field != NO && after_field {
            name.push('.');
            push_compact(name, self.t.text(field));
            self.out.add_ref(
                RefKind::Call,
                name.as_bytes(),
                self.t.start(field),
                self.t.end(field),
            );
        }
    }

    /// A string as the first argument of a call: a route registered with a router, or
    /// the URL of an HTTP client call.
    fn first_argument(&mut self, open: usize, name: &[u8]) {
        let first = open + 1;
        if self.t.kind(first) != Some(Kind::Str) {
            return;
        }
        let close = self.t.mate_of(open);
        let comma = self.t.is_punct(first + 1, b',');
        if !comma && first + 1 != close {
            return;
        }
        let Some(literal) = string_literal(self.t.text(first)) else {
            return;
        };
        let mut last = name.len();
        while last > 0 && name[last - 1] != b'.' {
            last -= 1;
        }
        let verb = sub(name, last, name.len());
        let registers = verb == b"HandleFunc" || verb == b"Handle" || http_method(verb).is_some();
        let two = comma && first + 2 < close;
        if registers && two && last > 0 {
            // Go 1.22 patterns may start with the method.
            let bytes = literal.as_bytes();
            let mut path = bytes;
            let mut space = 0;
            while space < bytes.len() && bytes[space] != b' ' {
                space += 1;
            }
            let mut method = http_method(verb);
            if space < bytes.len() && http_method(sub(bytes, 0, space)).is_some() {
                path = sub(bytes, space + 1, bytes.len());
                method = http_method(sub(bytes, 0, space));
            }
            if path.first() == Some(&b'/') {
                if is_route(path) {
                    self.out.add_ref(
                        RefKind::Route,
                        bytes,
                        self.t.start(first),
                        self.t.end(first),
                    );
                }
                // A comment after the last argument is the reference's last argument.
                let handler = match self.t.last_argument(open) {
                    Some((a, b)) if !self.t.comment_between(b - 1, close) => self.dotted_last(a, b),
                    _ => None,
                };
                let handler = match handler {
                    Some(name) => Handler::Named(name),
                    None => Handler::None,
                };
                self.out
                    .add_route(path, method, self.t.start(first), handler);
                return;
            }
        }
        if is_client_call(name, literal.as_bytes()) {
            self.out.add_ref(
                RefKind::ClientUrl,
                literal.as_bytes(),
                self.t.start(first),
                self.t.end(first),
            );
        }
    }

    /// The last name of `a`, `a.b`, up to `a.b.c.d`, when that is all of tokens
    /// `p..end`.
    fn dotted_last(&self, p: usize, end: usize) -> Option<&'a [u8]> {
        let mut q = p;
        let mut parts = 0;
        loop {
            if q >= end || !self.t.is_ident(q) {
                return None;
            }
            parts += 1;
            if parts > 4 {
                return None;
            }
            if q + 1 == end {
                return Some(self.t.text(q));
            }
            if !self.t.is_punct(q + 1, b'.') {
                return None;
            }
            q += 2;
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

    // -----------------------------------------------------------------------
    // Types
    // -----------------------------------------------------------------------

    /// A token that a type can start with.
    fn starts_type(&self, i: usize) -> bool {
        match self.t.kind(i) {
            Some(Kind::Ident) => {
                let word = self.t.text(i);
                !is_keyword(word)
                    || matches!(word, b"func" | b"map" | b"chan" | b"struct" | b"interface")
            }
            Some(Kind::Open) => self.t.byte(i) != b'{',
            Some(Kind::Punct) => {
                let byte = self.t.byte(i);
                byte == b'*' || byte == b'~' || self.t.is_pair(i, b'<', b'-')
            }
            _ => false,
        }
    }

    /// Reads the type that starts at token `i`: the token after it, or `i` when no type
    /// stands there.
    fn ty(&mut self, i: usize, depth: u32) -> usize {
        if depth > MAX_DEPTH {
            return i;
        }
        match self.t.kind(i) {
            Some(Kind::Punct) => {
                let byte = self.t.byte(i);
                if byte == b'*' || byte == b'~' {
                    return self.ty(i + 1, depth + 1).max(i + 1);
                }
                if self.t.is_pair(i, b'<', b'-') && self.t.is_word(i + 2, b"chan") {
                    return self.ty(i + 3, depth + 1).max(i + 3);
                }
                i
            }
            Some(Kind::Open) => {
                let byte = self.t.byte(i);
                let after = self.t.after_group(i);
                if byte == b'(' {
                    self.ty(i + 1, depth + 1);
                    return after;
                }
                if byte == b'[' {
                    // A slice, or an array whose length is an expression.
                    self.length_calls(i);
                    return self.ty(after, depth + 1).max(after);
                }
                i
            }
            Some(Kind::Ident) => {
                let word = self.t.text(i);
                if word == b"map" {
                    if !self.t.is_open(i + 1, b'[') {
                        return i + 1;
                    }
                    self.ty(i + 2, depth + 1);
                    let after = self.t.after_group(i + 1);
                    return self.ty(after, depth + 1).max(after);
                }
                if word == b"chan" {
                    let mut p = i + 1;
                    if self.t.is_pair(p, b'<', b'-') {
                        p += 2;
                    }
                    return self.ty(p, depth + 1).max(p);
                }
                if word == b"func" {
                    return self.signature(i + 1, depth + 1);
                }
                if word == b"struct" {
                    if !self.t.is_open(i + 1, b'{') {
                        return i + 1;
                    }
                    self.fields(i + 1, depth + 1);
                    return self.t.after_group(i + 1);
                }
                if word == b"interface" {
                    if !self.t.is_open(i + 1, b'{') {
                        return i + 1;
                    }
                    self.interface(i + 1, depth + 1);
                    return self.t.after_group(i + 1);
                }
                if is_keyword(word) {
                    return i;
                }
                let mut p = i + 1;
                if self.t.is_punct(p, b'.')
                    && self.t.is_ident(p + 1)
                    && !self.t.is_punct(p + 2, b'.')
                    && !is_keyword(self.t.text(p + 1))
                {
                    self.type_name(i, p + 1);
                    p += 2;
                } else {
                    self.type_name(i, i);
                }
                if self.t.is_open(p, b'[') && !self.t.nl(p) {
                    self.type_arguments(p, depth + 1);
                    p = self.t.after_group(p);
                }
                p
            }
            _ => i,
        }
    }

    /// The calls in the length of an array type, between the brackets at `open`:
    /// `[len(prefix) + 1]byte`.
    fn length_calls(&mut self, open: usize) {
        let close = self.t.mate_of(open);
        let mut q = open + 2;
        while q < close {
            if self.t.is_open(q, b'(') && self.t.is_ident(q - 1) && !is_keyword(self.t.text(q - 1))
            {
                let mut first = q - 1;
                let mut parts = 1;
                while first >= open + 3
                    && self.t.is_punct(first - 1, b'.')
                    && self.t.is_ident(first - 2)
                    && parts < 5
                {
                    first -= 2;
                    parts += 1;
                }
                if parts <= 4 && !self.t.is_punct(first - 1, b'.') {
                    let mut name = String::new();
                    push_compact(
                        &mut name,
                        self.out.text(self.t.start(first), self.t.end(q - 1)),
                    );
                    self.out.add_ref(
                        RefKind::Call,
                        name.as_bytes(),
                        self.t.start(first),
                        self.t.end(q - 1),
                    );
                }
            }
            q += 1;
        }
    }

    /// The types between the brackets at `open`, separated by `,` or `|`.
    fn type_arguments(&mut self, open: usize, depth: u32) {
        let close = self.t.mate_of(open);
        let mut p = open + 1;
        while p < close {
            let after = self.ty(p, depth + 1);
            p = if after > p { after } else { p + 1 };
        }
    }

    /// A signature from the `(` of its parameters at `open`: the token after its
    /// result.
    fn signature(&mut self, open: usize, depth: u32) -> usize {
        if !self.t.is_open(open, b'(') {
            return open;
        }
        self.parameters(open, depth + 1);
        let p = self.t.after_group(open);
        if self.t.is_open(p, b'(') {
            self.parameters(p, depth + 1);
            return self.t.after_group(p);
        }
        if self.starts_type(p) && !self.t.nl(p) {
            return self.ty(p, depth + 1).max(p);
        }
        p
    }

    /// Where the entry that starts at `p` ends: the next `,` of this group, or `close`.
    fn entry_end(&self, p: usize, close: usize, separator: Option<u8>) -> usize {
        let mut q = p;
        while q < close {
            match self.t.kind(q) {
                Some(Kind::Open) => {
                    let after = self.t.after_group(q);
                    q = if after > q { after } else { q + 1 };
                    continue;
                }
                Some(Kind::Semi) => {
                    if separator.is_none() {
                        return q;
                    }
                }
                Some(Kind::Punct) => {
                    if let Some(byte) = separator
                        && self.t.byte(q) == byte
                    {
                        return q;
                    }
                }
                _ => {}
            }
            q += 1;
        }
        if q > close { close } else { q }
    }

    /// True when the entry `p..end` is a name and then a type: `a T`, `a ...T`,
    /// `a []T`. `a`, `a.B` and `A[T]` are types alone.
    fn names_then_type(&self, p: usize, end: usize) -> bool {
        if !self.t.is_ident(p) || is_keyword(self.t.text(p)) || p + 1 >= end {
            return false;
        }
        let q = p + 1;
        if self.t.is_punct(q, b'.') {
            // `...T`, not `pkg.T`.
            return self.t.is_punct(q + 1, b'.');
        }
        if self.t.is_open(q, b'[') {
            // An array or slice type has its element after the bracket.
            let after = self.t.after_group(q);
            return after < end && self.starts_type(after);
        }
        self.starts_type(q)
    }

    /// A parameter list: names are not references, types are. Either every entry has a
    /// name or none has.
    fn parameters(&mut self, open: usize, depth: u32) {
        if depth > MAX_DEPTH {
            return;
        }
        let close = self.t.mate_of(open);
        let mut named = false;
        let mut p = open + 1;
        while p < close {
            let end = self.entry_end(p, close, Some(b','));
            if self.names_then_type(p, end) {
                named = true;
            }
            p = end + 1;
        }
        p = open + 1;
        while p < close {
            let end = self.entry_end(p, close, Some(b','));
            let mut q = p;
            if named && self.t.is_ident(q) && !is_keyword(self.t.text(q)) {
                if q + 1 >= end {
                    // A name whose type comes with a later one.
                    p = end + 1;
                    continue;
                }
                if self.names_then_type(q, end) {
                    q += 1;
                }
            }
            while self.t.is_punct(q, b'.') && q < end {
                q += 1;
            }
            if q < end {
                self.ty(q, depth + 1);
            }
            p = end + 1;
        }
    }

    /// Type parameters: `[T any, K comparable, V A | B]`.
    fn type_parameters(&mut self, open: usize, depth: u32) {
        let close = self.t.mate_of(open);
        let mut p = open + 1;
        while p < close {
            let end = self.entry_end(p, close, Some(b','));
            let mut q = p + 1;
            while q < end {
                let after = self.ty(q, depth + 1);
                q = if after > q { after } else { q + 1 };
            }
            p = end + 1;
        }
    }

    /// True when the brackets at `open`, after the name of a type declaration, hold
    /// type parameters and not the length of an array.
    fn is_type_parameters(&self, open: usize) -> bool {
        let first = open + 1;
        if !self.t.is_ident(first) || is_keyword(self.t.text(first)) {
            return false;
        }
        let second = first + 1;
        if self.t.is_punct(second, b',') {
            return true;
        }
        if self.t.is_punct(second, b'*') || self.t.is_punct(second, b'.') {
            return false;
        }
        second < self.t.mate_of(open) && self.starts_type(second)
    }

    /// The fields of a struct, between the braces at `open`.
    fn fields(&mut self, open: usize, depth: u32) {
        if depth > MAX_DEPTH {
            return;
        }
        let close = self.t.mate_of(open);
        let mut p = open + 1;
        while p < close {
            let end = self.entry_end(p, close, None);
            if end == p {
                p += 1;
                continue;
            }
            self.field(p, end, depth);
            let mut s = p;
            while s < end {
                if self.t.kind(s) == Some(Kind::Str) {
                    self.see_string(s);
                }
                s += 1;
            }
            p = end;
        }
    }

    fn field(&mut self, p: usize, end: usize, depth: u32) {
        // The names: `a, b T`, or none for an embedded type.
        let mut names_end = p;
        if self.t.is_ident(p) && !is_keyword(self.t.text(p)) {
            if self.t.is_punct(p + 1, b',') {
                let mut q = p;
                while self.t.is_ident(q) && self.t.is_punct(q + 1, b',') && q + 2 < end {
                    q += 2;
                }
                names_end = q + 1;
            } else if self.names_then_type(p, end) && self.t.kind(p + 1) != Some(Kind::Str) {
                names_end = p + 1;
            }
        }
        if names_end > p && self.out.in_type() {
            let mut doc = self.t.doc_for(self.out, p);
            let start = self.t.start(p);
            let stop = self.t.end(end - 1);
            let mut q = p;
            while q < names_end {
                if self.t.is_ident(q) {
                    self.out.add_sym(Decl {
                        kind: SymKind::Field,
                        name: self.t.text(q),
                        start,
                        end: stop,
                        sig_start: start,
                        sig_end: stop,
                        doc,
                        scope: None,
                    });
                    doc = None;
                }
                q += 1;
            }
        }
        if names_end < end {
            self.ty(names_end, depth + 1);
        }
    }

    /// The elements of an interface, between the braces at `open`: methods and types.
    fn interface(&mut self, open: usize, depth: u32) {
        if depth > MAX_DEPTH {
            return;
        }
        let close = self.t.mate_of(open);
        let mut p = open + 1;
        while p < close {
            let end = self.entry_end(p, close, None);
            if end == p {
                p += 1;
                continue;
            }
            if self.t.is_ident(p) && self.t.is_open(p + 1, b'(') && !is_keyword(self.t.text(p)) {
                if self.out.in_type() {
                    let doc = self.t.doc_for(self.out, p);
                    let start = self.t.start(p);
                    let stop = self.t.end(end - 1);
                    self.out.add_sym(Decl {
                        kind: SymKind::Method,
                        name: self.t.text(p),
                        start,
                        end: stop,
                        sig_start: start,
                        sig_end: stop,
                        doc,
                        scope: None,
                    });
                }
                self.signature(p + 1, depth + 1);
            } else {
                let mut q = p;
                while q < end {
                    let after = self.ty(q, depth + 1);
                    q = if after > q { after } else { q + 1 };
                }
            }
            p = end;
        }
    }

    // -----------------------------------------------------------------------
    // Declarations
    // -----------------------------------------------------------------------

    /// Where the statement that starts at `p` ends: its `;` or line end, or the end of
    /// the frame.
    fn statement_end(&mut self, p: usize) -> usize {
        let close = self.top().close as usize;
        self.entry_end(p, close, None)
    }

    /// `import "path"`, `import alias "path"`, and the same in a group.
    fn import(&mut self, i: usize) -> usize {
        if self.t.is_open(i + 1, b'(') {
            let close = self.t.mate_of(i + 1);
            let mut p = i + 2;
            while p < close {
                let end = self.entry_end(p, close, None);
                self.import_spec(p, end);
                p = end + 1;
            }
            return self.t.after_group(i + 1);
        }
        let end = self.statement_end(i + 1);
        self.import_spec(i + 1, end);
        end
    }

    fn import_spec(&mut self, p: usize, end: usize) {
        if p >= end {
            return;
        }
        let mut path = p;
        if self.t.kind(p) != Some(Kind::Str) {
            path = p + 1;
        }
        if path >= end || self.t.kind(path) != Some(Kind::Str) {
            return;
        }
        let Some(literal) = string_literal(self.t.text(path)) else {
            return;
        };
        let mut name = literal;
        if path > p {
            name.push_str(" as ");
            crate::text::push_bytes(&mut name, self.t.text(p));
        }
        self.out.add_ref(
            RefKind::Import,
            name.as_bytes(),
            self.t.start(p),
            self.t.end(path),
        );
    }

    /// The doc comment of the declaration at `i`. The comments before the first
    /// statement of a block are the block's, not the statement's.
    fn declaration_doc(&self, i: usize) -> Option<(u32, u32)> {
        if self.first_now {
            return None;
        }
        self.t.doc_for(self.out, i)
    }

    /// True when a comment stands directly in the group opened at `open`, not in a
    /// group inside it.
    fn group_comment(&self, open: usize) -> bool {
        let close = self.t.mate_of(open);
        let mut p = open + 1;
        while p <= close {
            if self.t.comment_before(p) {
                return true;
            }
            if p < close && self.t.kind(p) == Some(Kind::Open) {
                let after = self.t.after_group(p);
                p = if after > p { after } else { p + 1 };
            } else {
                p += 1;
            }
        }
        false
    }

    /// `type Name ...`, alone or in a group.
    fn type_declaration(&mut self, i: usize) -> usize {
        let carry = self.declaration_doc(i);
        if self.t.is_open(i + 1, b'(') {
            let open = i + 1;
            let close = self.t.mate_of(open);
            // The declaration's span is its symbol's when it holds one thing only.
            let mut specs = 0;
            let mut p = open + 1;
            while p < close {
                let end = self.entry_end(p, close, None);
                if end > p {
                    specs += 1;
                }
                p = end + 1;
            }
            let single = specs == 1 && !self.group_comment(open);
            let span = if single {
                Some((self.t.start(i), self.t.group_end(open)))
            } else {
                None
            };
            let mut carry = carry;
            p = open + 1;
            while p < close {
                let end = self.entry_end(p, close, None);
                if end > p {
                    self.type_spec(p, end, span, &mut carry);
                }
                p = end + 1;
            }
            return self.t.after_group(open);
        }
        let end = self.statement_end(i + 1);
        if end <= i + 1 {
            return i + 1;
        }
        let span = Some((self.t.start(i), self.t.end(end - 1)));
        let mut carry = carry;
        self.type_spec(i + 1, end, span, &mut carry);
        end
    }

    /// The doc of a symbol in a declaration: the comments directly above it, or else
    /// those above the declaration, which only its first symbol takes.
    fn spec_doc(&self, p: usize, carry: &mut Option<(u32, u32)>) -> Option<(u32, u32)> {
        let own = self.t.doc_for(self.out, p);
        let carried = carry.take();
        if own.is_some() { own } else { carried }
    }

    fn type_spec(
        &mut self,
        p: usize,
        end: usize,
        decl: Option<(u32, u32)>,
        carry: &mut Option<(u32, u32)>,
    ) {
        if !self.t.is_ident(p) {
            return;
        }
        let (start, stop) = match decl {
            Some(span) => span,
            None => (self.t.start(p), self.t.end(end - 1)),
        };
        let mut q = p + 1;
        let mut parameters = None;
        if self.t.is_open(q, b'[') && self.is_type_parameters(q) {
            parameters = Some(q);
            q = self.t.after_group(q);
        }
        if self.t.is_punct(q, b'=') {
            q += 1;
        }
        let word = self.t.text(q);
        let body = self.t.is_ident(q) && self.t.is_open(q + 1, b'{');
        let mut kind = SymKind::Type;
        let mut sig_end = stop;
        let mut scope = None;
        if body && word == b"struct" {
            kind = SymKind::Struct;
            sig_end = self.t.start(q + 1);
            scope = Some(ScopeKind::Type);
        } else if self.t.is_word(q, b"interface") {
            kind = SymKind::Interface;
            sig_end = self.t.start(q) + 9;
            scope = Some(ScopeKind::Type);
        }
        let doc = self.spec_doc(p, carry);
        let id = self.out.add_sym(Decl {
            kind,
            name: self.t.text(p),
            start,
            end: stop,
            sig_start: start,
            sig_end,
            doc,
            scope,
        });
        if let Some(open) = parameters {
            self.type_parameters(open, 0);
        }
        if q < end {
            self.ty(q, 0);
        }
        if id.is_some() && scope.is_some() {
            self.out.pop_scope();
        }
    }

    /// `const` or `var`, alone or in a group: the names here, the values by the loop.
    fn value_declaration(&mut self, i: usize, constant: bool) -> usize {
        let carry = self.declaration_doc(i);
        if self.t.is_open(i + 1, b'(') {
            let open = i + 1;
            let close = self.t.mate_of(open);
            let mut span = None;
            if constant {
                let mut specs = 0;
                let mut p = open + 1;
                while p < close {
                    let end = self.entry_end(p, close, None);
                    if end > p {
                        specs += 1;
                    }
                    p = end + 1;
                }
                if specs == 1 && !self.group_comment(open) {
                    span = Some((self.t.start(i), self.t.group_end(open)));
                }
            }
            self.push_frame(FrameKind::Specs, open, 0);
            let top = self.top();
            top.constant = constant;
            top.decl_span = span;
            top.carry = carry;
            return open + 1;
        }
        let end = self.statement_end(i + 1);
        if end <= i + 1 {
            return i + 1;
        }
        let span = Some((self.t.start(i), self.t.end(end - 1)));
        let mut carry = carry;
        self.value_spec(i + 1, end, constant, span, &mut carry)
    }

    /// A spec at the start of a line of a `const` or `var` group.
    fn spec(&mut self, i: usize) -> usize {
        let close = self.top().close as usize;
        let end = self.entry_end(i, close, None);
        let constant = self.top().constant;
        let span = self.top().decl_span;
        let mut carry = self.top().carry;
        let after = self.value_spec(i, end, constant, span, &mut carry);
        self.top().carry = carry;
        after
    }

    /// `a, b T = x, y`: symbols for the names outside function bodies, the type, and
    /// the token the values start at.
    fn value_spec(
        &mut self,
        p: usize,
        end: usize,
        constant: bool,
        decl: Option<(u32, u32)>,
        carry: &mut Option<(u32, u32)>,
    ) -> usize {
        self.operator();
        if !self.t.is_ident(p) || is_keyword(self.t.text(p)) {
            return p;
        }
        let mut names_end = p + 1;
        while self.t.is_punct(names_end, b',')
            && self.t.is_ident(names_end + 1)
            && names_end + 1 < end
        {
            names_end += 2;
        }
        if !self.out.in_func() {
            let (start, stop) = match decl {
                Some(span) => span,
                None => (self.t.start(p), self.t.end(end.max(p + 1) - 1)),
            };
            let mut doc = self.spec_doc(p, carry);
            let mut q = p;
            while q < names_end {
                if self.t.is_ident(q) {
                    self.out.add_sym(Decl {
                        kind: if constant {
                            SymKind::Const
                        } else {
                            SymKind::Var
                        },
                        name: self.t.text(q),
                        start,
                        end: stop,
                        sig_start: start,
                        sig_end: stop,
                        doc,
                        scope: None,
                    });
                    doc = None;
                }
                q += 1;
            }
        }
        let mut q = names_end;
        if q < end && !self.t.is_punct(q, b'=') {
            q = self.ty(q, 0).max(q);
        }
        q
    }

    /// The name of a method's receiver type: `Client` for `c *Client`, `Client` and
    /// `p Pair[K, V]`.
    fn receiver_type(&self, open: usize) -> Option<usize> {
        let close = self.t.mate_of(open);
        let end = self.entry_end(open + 1, close, Some(b','));
        let mut q = open + 1;
        if self.names_then_type(q, end) {
            q += 1;
        }
        for _ in 0..6 {
            if q >= end {
                return None;
            }
            if self.t.is_punct(q, b'*') || self.t.is_open(q, b'(') {
                q += 1;
                continue;
            }
            if self.t.is_ident(q) && !is_keyword(self.t.text(q)) {
                if self.t.is_punct(q + 1, b'.') {
                    return None;
                }
                return Some(q);
            }
            return None;
        }
        None
    }

    /// True when a `func` stands at the start of a line after token `p`: the file goes
    /// on with other declarations.
    fn later_function(&self, p: usize) -> bool {
        let mut q = p + 1;
        while q < self.t.n() {
            if self.t.is_word(q, b"func") {
                let start = self.t.start(q) as usize;
                if start > 0 && crate::text::at(self.out.src, start - 1) == b'\n' {
                    return true;
                }
            }
            q += 1;
        }
        false
    }

    /// `func Name(..) ..` and `func (r T) Name(..) ..` at the top of the file.
    fn function(&mut self, i: usize) -> usize {
        let mark = self.out.refs.len();
        let mut p = i + 1;
        let mut receiver = None;
        if self.t.is_open(p, b'(') {
            receiver = Some(p);
            self.parameters(p, 0);
            p = self.t.after_group(p);
        }
        let name = p;
        p += 1;
        if self.t.is_open(p, b'[') {
            self.type_parameters(p, 0);
            p = self.t.after_group(p);
        }
        p = self.signature(p, 0).max(p);
        // A body that is never closed, in a file that ends within it, is no body to
        // the reference grammar: the function ends with its signature, and what
        // follows stands outside it.
        let unclosed = self.t.is_open(p, b'{') && !self.t.is_closed(p) && !self.later_function(p);
        let body = self.t.is_open(p, b'{') && !unclosed;
        let end = if body {
            self.t.group_end(p)
        } else {
            self.t.end(p.max(1) - 1)
        };
        let mut pops = 0u8;
        if let Some(open) = receiver
            && let Some(ty) = self.receiver_type(open)
            && self
                .out
                .push_virtual_scope(ScopeKind::Type, self.t.text(ty))
        {
            pops += 1;
        }
        let doc = self.t.doc_for(self.out, i);
        let id = self.out.add_sym(Decl {
            kind: if receiver.is_some() {
                SymKind::Method
            } else {
                SymKind::Function
            },
            name: self.t.text(name),
            start: self.t.start(i),
            end,
            sig_start: self.t.start(i),
            sig_end: if body { self.t.start(p) } else { end },
            doc,
            scope: Some(ScopeKind::Func),
        });
        if let Some(id) = id {
            self.out.enclose_refs(mark, id);
            pops += 1;
        }
        if body {
            self.push_frame(FrameKind::Block, p, pops);
            return p + 1;
        }
        for _ in 0..pops {
            self.out.pop_scope();
        }
        if unclosed {
            self.push_frame(FrameKind::Block, p, 0);
            return p + 1;
        }
        p
    }
}

/// True when `path` is a route the reference keeps: something path-like is left of
/// it, within the name cap.
fn is_route(path: &[u8]) -> bool {
    match normalize_route(path) {
        Some(name) => name.len() <= MAX_NAME_BYTES && path.len() <= MAX_NAME_BYTES,
        None => false,
    }
}
