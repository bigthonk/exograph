//! The C scanner: tokens to symbols and references, as `lang_c.rs` of the reference
//! does over the tree of its C grammar.
//!
//! One loop over the tokens with a stack of frames (file, block, the body of a
//! struct or an enum, a group in an expression). Where a statement may start, a look
//! ahead decides whether it is a declaration, adds its symbols, and marks its tokens
//! with roles (a type to reference, a declared name, the body of a function); the
//! loop then meets each token with its role. Tokens without a role are read as an
//! expression: a name before `(` is a call, a parenthesis that holds a type is a cast.
//!
//! C cannot be parsed without knowing which names are types, and the reference
//! grammar does not know either: it resolves each ambiguity by fixed preferences
//! (`a * b;` declares, `a(b);` calls, `(a)*b` multiplies, `(a)b` casts). Those
//! preferences are followed here; NOTES.md lists them.

use crate::brace::{Kind, Toks};
use crate::c_lex::lex;
use crate::model::{RefKind, SymKind};
use crate::out::{Decl, MAX_NAME_BYTES, Out, ScopeKind};
use crate::route::{is_client_call, is_grpc_method};
use crate::text::{at, is_name_byte, is_name_start, string_literal, sub};

/// How deep declarators and parameter lists are followed.
const MAX_DEPTH: u32 = 40;

// Roles of a token, set by the look ahead.
const R_NONE: u8 = 0;
/// A type name: a `type` reference.
const R_TYPE: u8 = 1;
/// A declared name, a label, a macro's name: no row.
const R_SKIP: u8 = 2;
/// `struct`, `union` or `enum` with a name and a body: a symbol.
const R_DEF: u8 = 3;
/// `{` of a compound statement.
const R_BLOCK: u8 = 4;
/// `{` of the body of a struct or union.
const R_FIELDS: u8 = 5;
/// `{` of the body of an enum.
const R_ENUM: u8 = 6;
/// `{` after `extern "C"`.
const R_FILE: u8 = 7;
/// `(` that the look ahead has read: neither call nor cast.
const R_PLAIN: u8 = 8;
/// `(` of a cast.
const R_CAST: u8 = 9;
const ROLE: u8 = 0x0f;
/// A statement or a declaration starts at this token.
const F_DECL: u8 = 0x40;
/// A statement that is no declaration starts at this token.
const F_STMT: u8 = 0x80;

// Classes of words.
const W_NONE: u8 = 0;
const W_STORAGE: u8 = 1;
const W_QUAL: u8 = 2;
const W_SIZED: u8 = 3;
const W_PRIM: u8 = 4;
const W_TAG: u8 = 5;
/// A word that takes a parenthesis and stands among the specifiers.
const W_ATTR: u8 = 6;
const W_TYPEDEF: u8 = 7;
const W_CALLMOD: u8 = 8;
const W_PTRMOD: u8 = 9;
const W_STMT: u8 = 10;
const W_EXPR: u8 = 11;
const W_LIT: u8 = 12;

fn word_class(text: &[u8]) -> u8 {
    match text {
        b"extern" | b"static" | b"auto" | b"register" | b"inline" | b"__inline" | b"__inline__"
        | b"__forceinline" | b"thread_local" | b"__thread" => W_STORAGE,
        b"const" | b"constexpr" | b"volatile" | b"restrict" | b"__restrict__"
        | b"__extension__" | b"_Atomic" | b"_Noreturn" | b"noreturn" | b"_Nonnull" => W_QUAL,
        b"signed" | b"unsigned" | b"long" | b"short" => W_SIZED,
        b"bool" | b"char" | b"int" | b"float" | b"double" | b"void" | b"size_t" | b"ssize_t"
        | b"ptrdiff_t" | b"intptr_t" | b"uintptr_t" | b"charptr_t" | b"nullptr_t"
        | b"max_align_t" => W_PRIM,
        b"int8_t" | b"int16_t" | b"int32_t" | b"int64_t" | b"uint8_t" | b"uint16_t"
        | b"uint32_t" | b"uint64_t" | b"char8_t" | b"char16_t" | b"char32_t" | b"char64_t" => {
            W_PRIM
        }
        b"struct" | b"union" | b"enum" => W_TAG,
        b"__attribute__" | b"__attribute" | b"__declspec" | b"alignas" | b"_Alignas"
        | b"__based" => W_ATTR,
        b"typedef" => W_TYPEDEF,
        b"__cdecl" | b"__clrcall" | b"__stdcall" | b"__fastcall" | b"__thiscall"
        | b"__vectorcall" => W_CALLMOD,
        b"__restrict" | b"__uptr" | b"__sptr" | b"_unaligned" | b"__unaligned" => W_PTRMOD,
        b"if" | b"else" | b"while" | b"do" | b"for" | b"switch" | b"case" | b"default"
        | b"return" | b"break" | b"continue" | b"goto" | b"__try" | b"__except" | b"__finally"
        | b"__leave" => W_STMT,
        b"sizeof" | b"offsetof" | b"_Generic" | b"__alignof__" | b"__alignof" | b"_alignof"
        | b"alignof" | b"_Alignof" | b"asm" | b"__asm__" | b"__asm" | b"defined" => W_EXPR,
        b"NULL" | b"nullptr" | b"true" | b"false" | b"TRUE" | b"FALSE" => W_LIT,
        _ => W_NONE,
    }
}

pub(crate) fn scan(out: &mut Out<'_>) {
    let lexed = lex(out.src);
    if lexed.broken {
        out.partial = true;
    }
    let src = out.src;
    let t = Toks::new(src, lexed);
    let mut role: Vec<u8> = Vec::with_capacity(t.n() + 1);
    let mut k = 0;
    while k <= t.n() {
        role.push(R_NONE);
        k += 1;
    }
    let mut c = C {
        out,
        t,
        role,
        frames: Vec::new(),
        pops: Vec::new(),
        conds: Vec::new(),
        carry: None,
        carry_until: 0,
        depth: 0,
        skip_names: false,
        of_param: false,
        spec_block: false,
        spec_fields: false,
    };
    c.run();
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum FrameKind {
    /// The file, or the braces after `extern "C"`.
    File,
    /// A compound statement.
    Block,
    /// The body of a struct or union.
    Fields,
    /// The body of an enum.
    Enum,
    /// Parentheses or square brackets.
    Group,
    /// The braces of an initialiser.
    Init,
}

#[derive(Clone, Copy)]
struct Frame {
    kind: FrameKind,
    /// A statement, a field or an enumerator may start at the next token.
    start: bool,
    /// The token that closes the frame.
    close: usize,
    /// How many `#if` are open in the body of a struct.
    conds: u32,
    /// The parentheses of a call's arguments.
    args: bool,
}

/// What the specifiers of a declaration were found to be.
#[derive(Clone, Copy)]
struct Spec {
    /// The first token after them.
    end: usize,
    has_type: bool,
    /// A keyword among them says that this is a declaration.
    definite: bool,
    /// The type is a lone name: this token.
    type_tok: Option<usize>,
    typedef: bool,
    /// Something the grammar takes as an error.
    bad: bool,
}

/// What a declarator was found to be.
#[derive(Clone, Copy)]
struct Declarator {
    /// The first token after it.
    end: usize,
    /// The token of the declared name.
    name: Option<usize>,
    /// It declares a function.
    func: bool,
    /// The name is one of the grammar's primitive types (`typedef int size_t`).
    prim: bool,
    /// The name stands for nothing: `f(a)(b)`.
    lost: bool,
    /// `*` seen, at any level.
    ptrs: u32,
    /// Parentheses around a declarator, at any level.
    parens: u32,
    /// The parameter list directly after the name.
    params: Option<usize>,
    /// A parameter list that cannot be the arguments of a call: `(const char *)`.
    typed: bool,
}

struct C<'a, 'o> {
    out: &'o mut Out<'a>,
    t: Toks<'a>,
    role: Vec<u8>,
    frames: Vec<Frame>,
    /// Tokens at which a scope ends, innermost last.
    pops: Vec<usize>,
    /// For each open `#if`: how many frames were open at it, and where the
    /// innermost closes.
    conds: Vec<(usize, usize)>,
    /// The comment above a declaration that gave no symbol itself: the first symbol
    /// inside it takes it.
    carry: Option<(u32, u32)>,
    carry_until: usize,
    /// How deep the look ahead is in declarators, parameters and types.
    depth: u32,
    /// A declarator may have macro names before its name: `void *CDECL name(..)`.
    skip_names: bool,
    /// The declarator read next is a parameter's: `(name)` in it is a parameter
    /// list, not a name in parentheses.
    of_param: bool,
    /// The specifiers read next are a statement's in a block, or a field's.
    spec_block: bool,
    spec_fields: bool,
}

impl<'a, 'o> C<'a, 'o> {
    fn run(&mut self) {
        let n = self.t.n();
        self.frames.push(Frame {
            kind: FrameKind::File,
            start: true,
            close: n,
            conds: 0,
            args: false,
        });
        let mut i = 0;
        while i < n {
            self.leave_scopes(i);
            let kind = match self.t.kind(i) {
                Some(kind) => kind,
                None => break,
            };
            if kind == Kind::Tag {
                // What was to start here starts after the line.
                let flags = self.role_of(i) & (F_DECL | F_STMT);
                if flags & F_STMT != 0 {
                    // `else` or `if (x)` and then a line of the preprocessor: the
                    // grammar wants the statement first.
                    self.out.partial = true;
                }
                self.directive(i, flags != 0);
                if flags != 0 {
                    self.flag(i + 1, flags);
                }
                i += 1;
                continue;
            }
            let flags = self.role_of(i) & (F_DECL | F_STMT);
            let (top_kind, top_start) = self.top();
            let mut begins = false;
            let mut declares = false;
            if flags & F_DECL != 0 {
                begins = true;
                declares = true;
            } else if flags & F_STMT != 0 {
                begins = true;
            } else if top_start {
                begins = true;
                declares = true;
            }
            if begins {
                self.set_start(false);
                if top_kind == FrameKind::Enum && flags == 0 {
                    self.enumerator(i);
                } else if top_kind != FrameKind::Init || flags != 0 {
                    self.statement(i, declares);
                }
            }
            match kind {
                Kind::Open => self.open(i),
                Kind::Close => self.close(i),
                Kind::Semi => {
                    let skipped = self.role_of(i) & ROLE == R_SKIP;
                    if !skipped
                        && (top_kind == FrameKind::File
                            || top_kind == FrameKind::Block
                            || top_kind == FrameKind::Fields)
                    {
                        self.set_start(true);
                    }
                }
                Kind::Punct => {
                    if self.t.byte(i) == b',' {
                        if top_kind == FrameKind::Enum {
                            self.set_start(true);
                        }
                        let args = match self.frames.last() {
                            Some(frame) => frame.args,
                            None => false,
                        };
                        if args {
                            self.check_argument(i);
                            let class = self.class(i + 1);
                            if class == W_QUAL || class == W_STORAGE {
                                self.out.partial = true;
                            }
                        }
                    }
                }
                Kind::Ident => self.ident(i),
                Kind::Str => self.see_string(i),
                _ => {}
            }
            i += 1;
        }
        if !self.conds.is_empty() {
            // An `#if` without its `#endif`.
            self.out.partial = true;
        }
        self.leave_scopes(n);
    }

    fn role_of(&self, i: usize) -> u8 {
        match self.role.get(i) {
            Some(role) => *role,
            None => R_NONE,
        }
    }

    fn set_role(&mut self, i: usize, role: u8) {
        if let Some(slot) = self.role.get_mut(i) {
            *slot = (*slot & !ROLE) | role;
        }
    }

    fn flag(&mut self, i: usize, flag: u8) {
        if let Some(slot) = self.role.get_mut(i) {
            *slot |= flag;
        }
    }

    fn top(&self) -> (FrameKind, bool) {
        match self.frames.last() {
            Some(frame) => (frame.kind, frame.start),
            None => (FrameKind::File, false),
        }
    }

    fn set_start(&mut self, start: bool) {
        if let Some(frame) = self.frames.last_mut() {
            frame.start = start;
        }
    }

    fn leave_scopes(&mut self, i: usize) {
        while let Some(end) = self.pops.last().copied() {
            if i < end {
                break;
            }
            self.pops.pop();
            self.out.pop_scope();
        }
        if self.carry.is_some() && i > self.carry_until {
            self.carry = None;
        }
    }

    /// The doc of a symbol: its own comment, else the one carried from the
    /// declaration around it.
    fn take_doc(&mut self, own: Option<(u32, u32)>) -> Option<(u32, u32)> {
        if own.is_some() {
            self.carry = None;
            return own;
        }
        self.carry.take()
    }

    fn class(&self, i: usize) -> u8 {
        if self.t.is_ident(i) {
            word_class(self.t.text(i))
        } else {
            W_NONE
        }
    }

    /// A name that is no keyword.
    fn is_name(&self, i: usize) -> bool {
        self.t.is_ident(i) && word_class(self.t.text(i)) == W_NONE
    }

    /// `->` at `i`.
    fn is_arrow(&self, i: usize) -> bool {
        self.t.is_pair(i, b'-', b'>')
    }

    // ---- preprocessor lines ----

    fn directive(&mut self, i: usize, starts: bool) {
        let text = self.t.text(i);
        let base = self.t.start(i) as usize;
        let mut w = 1;
        while at(text, w) == b' ' || at(text, w) == b'\t' {
            w += 1;
        }
        let mut e = w;
        while is_name_byte(at(text, e)) {
            e += 1;
        }
        let word = sub(text, w, e);
        let (top_kind, top_start) = self.top();
        // The grammar has preprocessor lines between statements, fields and
        // enumerators only.
        let between = match top_kind {
            FrameKind::File | FrameKind::Block | FrameKind::Fields => top_start || starts,
            FrameKind::Enum => true,
            _ => false,
        };
        if !between {
            self.out.partial = true;
        }
        if top_kind == FrameKind::Enum {
            // An enumerator may follow the line without a comma before it.
            self.set_start(true);
        }
        match word {
            b"define" => {
                // In an enum the grammar has no node for a definition.
                if top_kind != FrameKind::Enum {
                    self.define(i, e);
                }
            }
            b"include" => {
                let mut p = e;
                while at(text, p) == b' ' || at(text, p) == b'\t' {
                    p += 1;
                }
                let first = at(text, p);
                if first == b'"' {
                    let mut q = p + 1;
                    while q < text.len() && text[q] != b'"' && text[q] != b'\n' {
                        if text[q] == b'\\' {
                            q += 1;
                        }
                        q += 1;
                    }
                    if at(text, q) == b'"'
                        && let Some(name) = string_literal(sub(text, p, q + 1))
                    {
                        self.out.add_ref(
                            RefKind::Import,
                            name.as_bytes(),
                            (base + p) as u32,
                            (base + q + 1) as u32,
                        );
                    }
                } else if first == b'<' {
                    let mut q = p + 1;
                    while q < text.len() && text[q] != b'>' && text[q] != b'\n' {
                        q += 1;
                    }
                    if at(text, q) == b'>' {
                        self.out.add_ref(
                            RefKind::Import,
                            sub(text, p, q + 1),
                            (base + p) as u32,
                            (base + q + 1) as u32,
                        );
                    }
                } else {
                    self.condition(i, p);
                }
            }
            b"if" => {
                self.condition(i, e);
                self.open_cond();
            }
            b"ifdef" | b"ifndef" => self.open_cond(),
            b"elif" => {
                self.condition(i, e);
                self.check_cond();
            }
            b"else" | b"elifdef" | b"elifndef" => self.check_cond(),
            b"endif" => {
                self.check_cond();
                self.conds.pop();
                if let Some(frame) = self.frames.last_mut() {
                    frame.conds = frame.conds.saturating_sub(1);
                }
            }
            _ => {}
        }
    }

    fn open_cond(&mut self) {
        self.conds.push((self.frames.len(), self.limit()));
        if let Some(frame) = self.frames.last_mut() {
            frame.conds = frame.conds.saturating_add(1);
        }
    }

    /// A branch that opens or closes a bracket for the other branches is an error
    /// to the grammar.
    fn check_cond(&mut self) {
        // `#endif` alone is a line like `#pragma` to the grammar.
        if let Some((depth, close)) = self.conds.last()
            && (*depth != self.frames.len() || *close != self.limit())
        {
            self.out.partial = true;
        }
    }

    /// The calls in the condition of an `#if`: `NAME(..)`, but not `defined(..)`.
    fn condition(&mut self, i: usize, from: usize) {
        let text = self.t.text(i);
        let base = self.t.start(i) as usize;
        let mut p = from;
        while p < text.len() {
            let b = text[p];
            if b == b'/' && at(text, p + 1) == b'*' {
                p += 2;
                while p < text.len() && !(text[p] == b'*' && at(text, p + 1) == b'/') {
                    p += 1;
                }
                p += 2;
            } else if b == b'/' && at(text, p + 1) == b'/' {
                break;
            } else if is_name_start(b) {
                let start = p;
                while is_name_byte(at(text, p)) {
                    p += 1;
                }
                let mut q = p;
                while at(text, q) == b' ' || at(text, q) == b'\t' {
                    q += 1;
                }
                if at(text, q) == b'(' && sub(text, start, p) != b"defined" {
                    self.out.add_ref(
                        RefKind::Call,
                        sub(text, start, p),
                        (base + start) as u32,
                        (base + p) as u32,
                    );
                }
            } else if b.is_ascii_digit() {
                while is_name_byte(at(text, p)) {
                    p += 1;
                }
            } else {
                p += 1;
            }
        }
    }

    /// `#define NAME` or `#define NAME(params)`: a macro. `name_from` is where the
    /// word `define` ends in the token.
    fn define(&mut self, i: usize, name_from: usize) {
        let text = self.t.text(i);
        let base = self.t.start(i);
        let mut p = name_from;
        while at(text, p) == b' ' || at(text, p) == b'\t' {
            p += 1;
        }
        if !is_name_start(at(text, p)) {
            return;
        }
        let name_start = p;
        while is_name_byte(at(text, p)) || at(text, p) == b'$' {
            p += 1;
        }
        let name_end = p;
        let mut sig_end = name_end;
        if at(text, p) == b'(' {
            while p < text.len()
                && text[p] != b')'
                && (text[p] != b'\n'
                    || (p > 0
                        && (text[p - 1] == b'\\'
                            || (text[p - 1] == b'\r' && p > 1 && text[p - 2] == b'\\'))))
            {
                p += 1;
            }
            if at(text, p) != b')' {
                self.out.partial = true;
                return;
            }
            p += 1;
            sig_end = p;
        }
        // The value may be followed by a comment, and nothing may follow that.
        let mut value = false;
        let mut after_comment = false;
        while p < text.len() {
            let b = text[p];
            if b == b'\\' {
                p += 2;
            } else if b == b'/' && at(text, p + 1) == b'*' {
                p += 2;
                while p < text.len() && !(text[p] == b'*' && at(text, p + 1) == b'/') {
                    p += 1;
                }
                p += 2;
                if value {
                    after_comment = true;
                }
            } else if b == b' ' || b == b'\t' || b == b'\r' || b == b'\n' {
                p += 1;
            } else {
                if after_comment {
                    self.out.partial = true;
                    return;
                }
                value = true;
                p += 1;
            }
        }
        let own = self.t.doc_for(self.out, i);
        let doc = self.take_doc(own);
        self.out.add_sym(Decl {
            kind: SymKind::Macro,
            name: sub(text, name_start, name_end),
            start: base,
            end: self.t.end(i),
            sig_start: base,
            sig_end: base + sig_end as u32,
            doc,
            scope: None,
        });
    }

    // ---- statements ----

    /// A statement may start at token `i`: marks what the look ahead finds.
    fn statement(&mut self, i: usize, declares: bool) {
        let (top_kind, _) = self.top();
        match self.t.kind(i) {
            Some(Kind::Open) => {
                if self.role_of(i) & ROLE != R_NONE {
                    return;
                }
                if self.t.byte(i) == b'{' {
                    if top_kind != FrameKind::Fields {
                        self.set_role(i, R_BLOCK);
                    }
                } else if self.t.byte(i) == b'(' {
                    self.cast(i);
                    if self.role_of(i) & ROLE == R_NONE {
                        self.set_role(i, R_PLAIN);
                    }
                }
                return;
            }
            Some(Kind::Ident) => {}
            _ => return,
        }
        if self.role_of(i) & ROLE != R_NONE {
            return;
        }
        let text = self.t.text(i);
        let class = word_class(text);
        if class == W_STMT && top_kind != FrameKind::Fields {
            match text {
                b"if" | b"while" | b"switch" | b"__except" => {
                    if self.t.is_open(i + 1, b'(') {
                        self.set_role(i + 1, R_PLAIN);
                        let after = self.t.after_group(i + 1);
                        self.flag(after, F_STMT);
                    }
                }
                b"for" => {
                    if self.t.is_open(i + 1, b'(') {
                        self.set_role(i + 1, R_PLAIN);
                        self.flag(i + 2, F_DECL);
                        let after = self.t.after_group(i + 1);
                        self.flag(after, F_STMT);
                    }
                }
                b"else" | b"do" | b"__try" | b"__finally" => {
                    let named = self.is_name(i + 1)
                        || (self.t.is_word(i + 1, b"if")
                            && self.t.is_open(i + 2, b'(')
                            && self.t.is_open(self.t.after_group(i + 2), b'{'));
                    if text == b"else" && i > 0 && self.t.kind(i - 1) == Some(Kind::Tag) && named {
                        // `#if X` then `else name = 1;`: no `if` stands before it
                        // in the branch, and the grammar reads a declaration of
                        // type `else`; `else if (x) { .. }` is to it the definition
                        // of a function `if`.
                        self.set_role(i, R_TYPE);
                        self.set_role(i + 1, R_SKIP);
                        if self.t.is_open(i + 2, b'(') {
                            self.params(i + 2, false, 0);
                            let body = self.t.after_group(i + 2);
                            if self.t.is_open(body, b'{') {
                                self.set_role(body, R_BLOCK);
                                let start = self.t.start(i);
                                let id = self.out.add_sym(Decl {
                                    kind: SymKind::Function,
                                    name: self.t.text(i + 1),
                                    start,
                                    end: self.t.group_end(body),
                                    sig_start: start,
                                    sig_end: self.t.start(body),
                                    doc: None,
                                    scope: Some(ScopeKind::Func),
                                });
                                if id.is_some() {
                                    self.pops.push(self.t.after_group(body));
                                }
                            }
                        }
                    } else {
                        self.flag(i + 1, F_STMT);
                    }
                }
                b"case" => {
                    // The colon that ends the value.
                    let mut k = i + 1;
                    let mut ternaries = 0u32;
                    let limit = self.limit();
                    while k < limit {
                        match self.t.kind(k) {
                            Some(Kind::Open) => {
                                k = self.t.after_group(k);
                                continue;
                            }
                            Some(Kind::Close) | Some(Kind::Semi) | Some(Kind::Tag) => break,
                            Some(Kind::Punct) => {
                                let b = self.t.byte(k);
                                if b == b'?' {
                                    ternaries += 1;
                                } else if b == b':' {
                                    if ternaries == 0 {
                                        self.flag(k + 1, F_DECL);
                                        break;
                                    }
                                    ternaries -= 1;
                                }
                            }
                            _ => {}
                        }
                        k += 1;
                    }
                }
                b"default" => {
                    if self.t.is_punct(i + 1, b':') {
                        self.flag(i + 2, F_DECL);
                    }
                }
                b"goto" if self.is_name(i + 1) => {
                    self.set_role(i + 1, R_SKIP);
                }
                _ => {}
            }
            return;
        }
        if class == W_STORAGE && text == b"extern" && self.t.kind(i + 1) == Some(Kind::Str) {
            // `extern "C" { .. }` or `extern "C" declaration`.
            if self.t.is_open(i + 2, b'{') {
                self.set_role(i + 2, R_FILE);
            } else {
                self.flag(i + 2, F_DECL);
            }
            return;
        }
        if class == W_NONE
            && self.t.is_punct(i + 1, b':')
            && !self.t.is_punct(i + 2, b':')
            && (top_kind == FrameKind::Block
                || top_kind == FrameKind::Group
                || top_kind == FrameKind::File)
        {
            // A label.
            self.set_role(i, R_SKIP);
            self.flag(i + 2, F_DECL);
            return;
        }
        if class == W_EXPR || class == W_LIT {
            return;
        }
        if declares || top_kind == FrameKind::File || top_kind == FrameKind::Fields {
            self.declaration(i, top_kind);
        }
    }

    /// The token at which the innermost frame closes: no look ahead passes it.
    fn limit(&self) -> usize {
        match self.frames.last() {
            Some(frame) => {
                if frame.close < self.t.n() {
                    frame.close
                } else {
                    self.t.n()
                }
            }
            None => self.t.n(),
        }
    }

    /// Tries to read a declaration at `i`; adds its symbols and marks its tokens.
    fn declaration(&mut self, i: usize, ctx: FrameKind) {
        let limit = self.limit();
        let in_block = ctx == FrameKind::Block || ctx == FrameKind::Group || ctx == FrameKind::Init;
        self.spec_block = in_block;
        self.spec_fields = ctx == FrameKind::Fields;
        let spec = self.specifiers(i, limit, false, false);
        self.spec_block = false;
        self.spec_fields = false;
        if !spec.has_type {
            return;
        }
        let j = spec.end;
        if spec.type_tok.is_some() {
            // A lone name as the type: the token after it decides.
            let next = self.t.kind(j);
            if self.t.is_ident(j) && j < limit {
                // `a b`: a declaration.
            } else if self.t.is_punct(j, b'*') && j < limit {
                if in_block && !spec.definite {
                    let d = self.declarator(j, limit, false, false, false, 0);
                    let ends = self.t.is_semi(d.end)
                        || self.t.is_punct(d.end, b',')
                        || self.t.is_punct(d.end, b'=');
                    if d.name.is_none() || !ends || d.ptrs <= d.parens.saturating_mul(10) {
                        return;
                    }
                }
            } else if self.t.is_open(j, b'(') && j < limit {
                if spec.definite {
                    // `static T (x);`
                } else if ctx == FrameKind::Fields {
                    // A field.
                } else if in_block {
                    // `a (*b)(c);` calls `a`, unless the parameters can only be
                    // types; `NAME(x) { .. }` defines a function.
                    let d = self.declarator(j, limit, false, false, false, 0);
                    let ends = self.t.is_semi(d.end)
                        || self.t.is_punct(d.end, b',')
                        || self.t.is_punct(d.end, b'=');
                    let after = self.t.after_group(j);
                    let defines = d.end == after && self.t.is_open(after, b'{');
                    if d.name.is_none() || !((ends && d.typed) || defines) {
                        return;
                    }
                } else {
                    // At the top: `NAME(x) { .. }` is a function definition to the
                    // grammar, with `NAME` as its type; anything else is a call.
                    let d = self.declarator(j, limit, false, false, false, 0);
                    let after = self.t.after_group(j);
                    if !(d.name.is_some() && d.end == after && self.t.is_open(after, b'{')) {
                        if self.t.is_ident(after) || self.t.is_open(after, b'{') {
                            self.out.partial = true;
                        }
                        return;
                    }
                }
            } else if next == Some(Kind::Semi) && j < limit {
                if !(spec.definite || ctx == FrameKind::Fields) {
                    return;
                }
            } else if !(ctx == FrameKind::Fields && self.t.is_punct(j, b':')) {
                return;
            }
        }
        // It is a declaration.
        self.spec_block = in_block;
        self.spec_fields = ctx == FrameKind::Fields;
        let spec = self.specifiers(i, limit, true, false);
        self.spec_block = false;
        self.spec_fields = false;
        if spec.bad {
            self.out.partial = true;
        }
        let statement =
            ctx == FrameKind::File || ctx == FrameKind::Block || ctx == FrameKind::Fields;
        let own = if statement {
            self.t.doc_for(self.out, i)
        } else {
            None
        };
        let mut names: Vec<(usize, bool, bool)> = Vec::new();
        let mut k = j;
        let mut first = true;
        let mut body: Option<usize> = None;
        let mut end_tok = k;
        let mut closed = false;
        loop {
            if k >= limit {
                end_tok = k;
                break;
            }
            if self.t.is_semi(k) {
                end_tok = k;
                closed = true;
                break;
            }
            let probe = self.declarator(k, limit, false, false, false, 0);
            // An old-style definition: `int f(a, b) int a; char *b; { .. }`.
            let mut old_style = false;
            let mut old_body = 0;
            if first
                && probe.func
                && probe.name.is_some()
                && ctx == FrameKind::File
                && self.t.is_ident(probe.end)
            {
                let mut s = probe.end;
                let mut semis = 0u32;
                while s < limit && semis < 64 {
                    match self.t.kind(s) {
                        Some(Kind::Open) => {
                            if self.t.byte(s) == b'{' {
                                break;
                            }
                            s = self.t.after_group(s);
                            continue;
                        }
                        Some(Kind::Close) | Some(Kind::Tag) => break,
                        Some(Kind::Semi) => semis += 1,
                        _ => {}
                    }
                    s += 1;
                }
                if semis > 0 && self.t.is_open(s, b'{') && s > 0 && self.t.is_semi(s - 1) {
                    old_style = true;
                    old_body = s;
                }
            }
            self.skip_names = spec.type_tok.is_none();
            let d = self.declarator(k, limit, true, false, old_style, 0);
            self.skip_names = false;
            if first
                && spec.type_tok.is_some()
                && d.name == Some(k)
                && d.end == k + 1
                && self.t.is_ident(k + 1)
                && k + 1 < limit
                && self.class(k + 1) != W_ATTR
                && self.class(k + 1) != W_EXPR
            {
                // `A B C ..`: the grammar ends a declaration `A B` here.
                names.push((k, false, false));
                self.flag(k + 1, F_DECL);
                end_tok = k + 1;
                break;
            }
            if d.end <= k {
                // Nothing that declares.
                self.out.partial = true;
                end_tok = self.skip_to_semi(k, limit);
                closed = self.t.is_semi(end_tok);
                break;
            }
            k = d.end;
            if let Some(name) = d.name
                && !d.lost
            {
                names.push((name, d.func, d.prim));
            }
            if old_style {
                self.flag(k, F_DECL);
                body = Some(old_body);
                break;
            }
            // What may follow a declarator: attributes, `asm(..)`, and after a
            // function's parameters names and calls of macros.
            let mut steps = 0u32;
            let mut cut = false;
            while k < limit && steps < 64 {
                steps += 1;
                let class = self.class(k);
                if class == W_ATTR
                    && !d.func
                    && !in_block
                    && ctx == FrameKind::File
                    && !spec.typedef
                    && self.t.is_open(k + 1, b'(')
                    && self.t.is_semi(self.t.after_group(k + 1))
                    && (self.t.text(k) == b"__attribute__" || self.t.text(k) == b"__attribute")
                {
                    // `int x __attribute__((..));`: the grammar has no attribute
                    // there; the declaration ends and the next begins at it.
                    cut = true;
                    break;
                } else if (class == W_ATTR || class == W_EXPR) && self.t.is_open(k + 1, b'(') {
                    k = self.t.after_group(k + 1);
                } else if class == W_EXPR && self.t.is_ident(k + 1) && self.t.is_open(k + 2, b'(') {
                    // `asm volatile (..)`
                    k = self.t.after_group(k + 2);
                } else if self.t.is_ident(k)
                    && class != W_ATTR
                    && d.func
                    && d.params.is_some()
                    && first
                    && ctx == FrameKind::File
                    && self.trailing_ok(k, limit, d.ptrs > 0 || d.parens > 0)
                {
                    if self.t.is_open(k + 1, b'(') {
                        // A call to the grammar; what follows it is no error.
                        let close = self.t.mate_of(k + 1);
                        self.set_role(close, R_SKIP);
                        k = self.t.after_group(k + 1);
                    } else {
                        self.set_role(k, R_SKIP);
                        k += 1;
                    }
                } else {
                    break;
                }
            }
            if cut {
                let semi = self.t.after_group(k + 1);
                self.set_role(semi, R_SKIP);
                self.flag(k, F_DECL);
                end_tok = k;
                break;
            }
            if ctx == FrameKind::Fields && self.t.is_punct(k, b':') {
                k = self.skip_value(k + 1, limit);
            }
            if self.t.is_punct(k, b'=') {
                k = self.skip_value(k + 1, limit);
            }
            if first && self.t.is_open(k, b'{') && k < limit && ctx != FrameKind::Fields {
                body = Some(k);
                break;
            }
            first = false;
            if self.t.is_punct(k, b',') && k < limit {
                k += 1;
                continue;
            }
            if self.t.is_semi(k) && k < limit {
                end_tok = k;
                closed = true;
                break;
            }
            self.out.partial = true;
            end_tok = self.skip_to_semi(k, limit);
            closed = self.t.is_semi(end_tok) && end_tok < limit;
            break;
        }
        let start = self.t.start(i);
        if let Some(body) = body {
            // A function definition.
            self.set_role(body, R_BLOCK);
            let mut added = false;
            if let Some((name, func, _)) = names.first().copied()
                && func
            {
                let kind = if self.out.in_type() {
                    SymKind::Method
                } else {
                    SymKind::Function
                };
                let doc = self.take_doc(own);
                let id = self.out.add_sym(Decl {
                    kind,
                    name: self.t.text(name),
                    start,
                    end: self.t.group_end(body),
                    sig_start: start,
                    sig_end: self.t.start(body),
                    doc,
                    scope: Some(ScopeKind::Func),
                });
                if id.is_some() {
                    self.pops.push(self.t.after_group(body));
                }
                added = true;
            }
            // A comment above a definition that gave no symbol is used up.
            let _ = added;
            return;
        }
        let end = if closed {
            self.t.end(end_tok)
        } else if end_tok > i {
            self.t.end(end_tok - 1)
        } else {
            self.t.end(i)
        };
        if !closed {
            self.out.partial = true;
        }
        let in_func = self.out.in_func();
        let in_type = self.out.in_type();
        let in_class = in_type && ctx == FrameKind::Fields && self.field_conds() == 0;
        let mut doc = own;
        let mut any = false;
        let mut at_name = 0;
        while at_name < names.len() {
            let (name, func, prim) = names[at_name];
            at_name += 1;
            let kind = if spec.typedef {
                if prim {
                    continue;
                }
                if name > 0 && self.t.is_open(name - 1, b'(') && self.t.is_close(name + 1, b')') {
                    // `typedef void (name)(int)`: the reference takes the name in
                    // parentheses as a use of the type as well.
                    self.set_role(name, R_TYPE);
                }
                SymKind::Type
            } else if func {
                if in_func {
                    continue;
                }
                if in_class {
                    SymKind::Method
                } else {
                    SymKind::Function
                }
            } else if in_class {
                SymKind::Field
            } else if !in_func && !in_type {
                SymKind::Var
            } else {
                continue;
            };
            if prim {
                continue;
            }
            let taken = self.take_doc(doc);
            doc = None;
            any = true;
            self.out.add_sym(Decl {
                kind,
                name: self.t.text(name),
                start,
                end,
                sig_start: start,
                sig_end: end,
                doc: taken,
                scope: None,
            });
        }
        if !any && doc.is_some() && ctx != FrameKind::Fields {
            if j > i && (self.t.is_semi(j) || j >= limit) {
                // A struct, union or enum alone: the comment is its own, and is
                // lost when it has no name.
                if self.role_of(i) & ROLE == R_DEF {
                    self.carry = doc;
                    self.carry_until = i;
                }
            } else {
                self.carry = doc;
                self.carry_until = end_tok;
            }
        }
    }

    fn field_conds(&self) -> u32 {
        match self.frames.last() {
            Some(frame) => frame.conds,
            None => 0,
        }
    }

    /// True when the names and calls from `k`, after the parameters of a function,
    /// lead to its body: `void f(void) MACRO NAME(x) {`.
    fn trailing_ok(&self, k: usize, limit: usize, nested: bool) -> bool {
        let mut k = k;
        let mut steps = 0;
        while k < limit && steps < 64 {
            steps += 1;
            if self.t.is_open(k, b'{') {
                return true;
            }
            // Behind `*` or in parentheses the grammar takes them in a
            // declaration without a body too.
            if nested && (self.t.is_semi(k) || self.t.is_punct(k, b',') || self.t.is_punct(k, b'='))
            {
                return true;
            }
            if !self.t.is_ident(k) {
                return false;
            }
            k += 1;
            if self.t.is_open(k, b'(') {
                k = self.t.after_group(k);
            }
        }
        false
    }

    /// The token after an initialiser or a bit width that starts at `k`: the next
    /// `,` or `;` outside brackets.
    fn skip_value(&self, k: usize, limit: usize) -> usize {
        let mut k = k;
        while k < limit {
            match self.t.kind(k) {
                Some(Kind::Open) => {
                    k = self.t.after_group(k);
                    continue;
                }
                Some(Kind::Close) | Some(Kind::Semi) | Some(Kind::Tag) => break,
                Some(Kind::Punct) if self.t.byte(k) == b',' => {
                    break;
                }
                _ => {}
            }
            k += 1;
        }
        k
    }

    fn skip_to_semi(&self, k: usize, limit: usize) -> usize {
        let mut k = k;
        while k < limit {
            match self.t.kind(k) {
                Some(Kind::Open) => {
                    if self.t.byte(k) == b'{' {
                        break;
                    }
                    k = self.t.after_group(k);
                    continue;
                }
                Some(Kind::Close) | Some(Kind::Semi) | Some(Kind::Tag) => break,
                _ => {}
            }
            k += 1;
        }
        k
    }

    /// Reads declaration specifiers from `i`. With `mark`, sets the roles of their
    /// tokens. `abstract_` says that no declared name can follow (a cast, `sizeof`).
    fn specifiers(&mut self, i: usize, limit: usize, mark: bool, abstract_: bool) -> Spec {
        let in_block = self.spec_block;
        let in_fields = self.spec_fields;
        self.spec_block = false;
        self.spec_fields = false;
        let mut spec = Spec {
            end: i,
            has_type: false,
            definite: false,
            type_tok: None,
            typedef: false,
            bad: false,
        };
        // The type so far is made of `unsigned`, `long` and their kin only.
        let mut sized_only = false;
        let mut j = i;
        let mut steps = 0u32;
        while j < limit && steps < 256 {
            steps += 1;
            if self.t.is_open(j, b'[') && self.t.is_open(j + 1, b'[') && self.t.adjacent(j) {
                // `[[attribute]]`
                j = self.t.after_group(j);
                spec.definite = true;
                continue;
            }
            if !self.t.is_ident(j) {
                break;
            }
            let class = word_class(self.t.text(j));
            match class {
                W_STORAGE | W_QUAL => {
                    spec.definite = true;
                    if self.t.text(j) == b"_Atomic"
                        && self.t.is_open(j + 1, b'(')
                        && self.t.is_closed(j + 1)
                        && !spec.has_type
                    {
                        // `_Atomic(type)`: read, though an error to the grammar.
                        spec.bad = true;
                        let close = self.t.mate_of(j + 1);
                        if mark {
                            self.set_role(j + 1, R_PLAIN);
                            self.mark_type(j + 2, close);
                        }
                        spec.has_type = true;
                        j = close + 1;
                    } else {
                        j += 1;
                    }
                }
                W_TYPEDEF => {
                    spec.definite = true;
                    spec.typedef = true;
                    j += 1;
                }
                W_ATTR => {
                    if self.t.is_open(j + 1, b'(') {
                        j = self.t.after_group(j + 1);
                    } else {
                        j += 1;
                    }
                    spec.definite = true;
                    // An attribute cut off from the declaration before it takes the
                    // `;` and the next declaration with it.
                    if self.t.is_semi(j) && self.role_of(j) & ROLE == R_SKIP {
                        j += 1;
                    }
                }
                W_TAG => {
                    if spec.has_type {
                        break;
                    }
                    j = self.tag(j, limit, mark);
                    spec.has_type = true;
                    spec.definite = true;
                    spec.type_tok = None;
                    sized_only = false;
                }
                W_SIZED => {
                    if !spec.has_type {
                        sized_only = true;
                    }
                    spec.has_type = true;
                    spec.definite = true;
                    j += 1;
                }
                W_PRIM => {
                    if spec.has_type && !sized_only {
                        let names = self.t.is_open(j + 1, b'(')
                            || self.t.is_semi(j + 1)
                            || self.t.is_punct(j + 1, b',')
                            || self.t.is_punct(j + 1, b'=')
                            || self.t.is_open(j + 1, b'[')
                            || j + 1 >= limit;
                        if spec.type_tok.is_some() && !abstract_ && names {
                            // `API int (name)(int x);`: where no type can stand,
                            // `int` is a name to the grammar, here the declared one.
                            break;
                        }
                        if spec.type_tok.is_some() && !abstract_ {
                            // `EXPORT int f(void)`: an error to the grammar, which
                            // keeps the name as the type.
                            spec.bad = true;
                            spec.definite = true;
                            j += 1;
                            continue;
                        }
                        break;
                    }
                    if sized_only && !abstract_ {
                        // `typedef unsigned long size_t;` declares a name that is a
                        // primitive type to the grammar.
                        let next = j + 1;
                        if self.t.is_semi(next)
                            || self.t.is_punct(next, b',')
                            || self.t.is_punct(next, b'=')
                            || self.t.is_open(next, b'[')
                        {
                            break;
                        }
                    }
                    spec.has_type = true;
                    spec.definite = true;
                    sized_only = false;
                    j += 1;
                }
                W_NONE => {
                    if spec.has_type {
                        if sized_only {
                            let next = j + 1;
                            let more = next < limit
                                && (self.t.is_ident(next) || self.t.is_punct(next, b'*'));
                            if abstract_ || more {
                                if mark {
                                    self.set_role(j, R_TYPE);
                                }
                                sized_only = false;
                                j += 1;
                                continue;
                            }
                        }
                        if spec.type_tok.is_some() && !abstract_ && self.extra_name(j, limit) {
                            // `EXPORT type name ..`: an error to the grammar, which
                            // keeps both names as types.
                            spec.bad = true;
                            spec.type_tok = Some(j);
                            if mark {
                                self.set_role(j, R_TYPE);
                            }
                            j += 1;
                            continue;
                        }
                        break;
                    }
                    if self.t.is_open(j + 1, b'(') && self.t.is_closed(j + 1) && !abstract_ {
                        // `NAME(type) declarator`: a type written with a macro.
                        let close = self.t.mate_of(j + 1);
                        let after = close + 1;
                        let mut follows = after < limit
                            && (self.t.is_ident(after)
                                || (self.t.is_punct(after, b'*') && !in_block))
                            && self.class(after) != W_STMT
                            && self.class(after) != W_EXPR
                            && self.class(after) != W_LIT;
                        if in_fields && self.t.is_semi(after) {
                            // `BIT(name);` in a struct is a type and no field.
                            follows = true;
                        }
                        if follows
                            && close > j + 2
                            && !self.has_comma(j + 1)
                            && (spec.definite || self.type_class(j + 2, close) > 0)
                        {
                            if mark {
                                self.set_role(j, R_SKIP);
                                self.set_role(j + 1, R_PLAIN);
                                self.mark_type(j + 2, close);
                            }
                            spec.has_type = true;
                            spec.definite = true;
                            j = after;
                            continue;
                        }
                    }
                    spec.has_type = true;
                    spec.type_tok = Some(j);
                    if mark {
                        self.set_role(j, R_TYPE);
                    }
                    j += 1;
                }
                _ => break,
            }
        }
        if spec.type_tok.is_some() && spec.definite && !abstract_ {
            // `__extension__ x = 1`: the name is a value unless a declarator follows.
            let next = j;
            let declarator = next >= limit
                || self.t.is_ident(next)
                || self.t.is_punct(next, b'*')
                || self.t.is_open(next, b'(')
                || self.t.is_semi(next)
                || self.t.is_punct(next, b':');
            if !declarator {
                spec.has_type = false;
            }
        }
        spec.end = j;
        spec
    }

    /// True when the name at `j`, which follows a name taken as the type, is the
    /// type itself: `MACRO type name (`, `MACRO type *name;`.
    fn extra_name(&self, j: usize, limit: usize) -> bool {
        let mut k = j + 1;
        let mut stars = false;
        while k < limit && (self.t.is_punct(k, b'*') || self.class(k) == W_QUAL) {
            if self.t.is_punct(k, b'*') {
                stars = true;
            }
            k += 1;
        }
        if k >= limit || !self.is_name(k) {
            return false;
        }
        let after = k + 1;
        if stars {
            return self.t.is_open(after, b'(')
                || self.t.is_open(after, b'[')
                || self.t.is_semi(after)
                || self.t.is_punct(after, b'=')
                || self.t.is_punct(after, b',');
        }
        // `A B C D` is `A B` and then `C D`.
        !(self.t.is_ident(after) || self.t.is_punct(after, b'*'))
    }

    /// True when a comma stands directly in the group opened at `open`.
    fn has_comma(&self, open: usize) -> bool {
        let close = self.t.mate_of(open);
        let mut k = open + 1;
        while k < close {
            match self.t.kind(k) {
                Some(Kind::Open) => {
                    k = self.t.after_group(k);
                    continue;
                }
                Some(Kind::Punct) if self.t.byte(k) == b',' => {
                    return true;
                }
                _ => {}
            }
            k += 1;
        }
        false
    }

    /// `struct`, `union` or `enum` at `j`: the token after the specifier. With
    /// `mark`, sets the roles of its name and body.
    fn tag(&mut self, j: usize, limit: usize, mark: bool) -> usize {
        let is_enum = self.t.text(j) == b"enum";
        let mut k = j + 1;
        let mut steps = 0;
        while steps < 8 && k < limit && self.class(k) == W_ATTR && self.t.is_open(k + 1, b'(') {
            k = self.t.after_group(k + 1);
            steps += 1;
        }
        let mut name: Option<usize> = None;
        if k < limit && self.is_name(k) {
            name = Some(k);
            k += 1;
        }
        if is_enum && name.is_some() && self.t.is_punct(k, b':') {
            // The underlying type.
            let mut m = k + 1;
            while m < limit && self.t.is_ident(m) {
                m += 1;
            }
            if self.t.is_open(m, b'{') {
                k = m;
            }
        }
        if k < limit && self.t.is_open(k, b'{') {
            if mark {
                self.set_role(k, if is_enum { R_ENUM } else { R_FIELDS });
                if let Some(name) = name {
                    self.set_role(name, R_SKIP);
                    self.set_role(j, R_DEF);
                }
            }
            let mut end = self.t.after_group(k);
            if end < limit
                && (self.t.is_word(end, b"__attribute__") || self.t.is_word(end, b"__attribute"))
                && self.t.is_open(end + 1, b'(')
            {
                end = self.t.after_group(end + 1);
            }
            return if end > limit { limit } else { end };
        }
        if mark && let Some(name) = name {
            self.set_role(name, R_TYPE);
        }
        k
    }

    /// The symbol of a struct, union or enum with a name and a body, whose keyword
    /// is at `j`.
    fn tag_def(&mut self, j: usize) {
        let n = self.t.n();
        let is_enum = self.t.text(j) == b"enum";
        let mut k = j + 1;
        let mut name = 0;
        let mut found = false;
        while k < n {
            if self.role_of(k) & ROLE == R_SKIP && self.t.is_ident(k) {
                name = k;
                found = true;
                break;
            }
            if self.t.is_open(k, b'{') || self.t.is_semi(k) {
                break;
            }
            if self.t.is_open(k, b'(') {
                k = self.t.after_group(k);
            } else {
                k += 1;
            }
        }
        if !found {
            return;
        }
        let mut body = name + 1;
        while body < n && !self.t.is_open(body, b'{') {
            body += 1;
        }
        if body >= n {
            return;
        }
        let mut end_tok = self.t.after_group(body);
        let mut end = self.t.group_end(body);
        if (self.t.is_word(end_tok, b"__attribute__") || self.t.is_word(end_tok, b"__attribute"))
            && self.t.is_open(end_tok + 1, b'(')
        {
            end = self.t.group_end(end_tok + 1);
            end_tok = self.t.after_group(end_tok + 1);
        }
        let limit = self.limit();
        if end_tok > limit {
            end_tok = limit;
        }
        let doc = self.take_doc(None);
        let start = self.t.start(j);
        let id = self.out.add_sym(Decl {
            kind: if is_enum {
                SymKind::Enum
            } else {
                SymKind::Struct
            },
            name: self.t.text(name),
            start,
            end,
            sig_start: start,
            sig_end: self.t.start(body),
            doc,
            scope: Some(ScopeKind::Type),
        });
        if id.is_some() {
            self.pops.push(end_tok);
        }
    }

    /// Reads a declarator from `k`. With `mark`, sets the roles of its tokens.
    /// `abstract_` says it has no name; `old_style` that the parameters directly
    /// after its name are names, not types.
    fn declarator(
        &mut self,
        k: usize,
        limit: usize,
        mark: bool,
        abstract_: bool,
        old_style: bool,
        depth: u32,
    ) -> Declarator {
        let d = Declarator {
            end: k,
            name: None,
            func: false,
            prim: false,
            lost: false,
            ptrs: 0,
            parens: 0,
            params: None,
            typed: false,
        };
        if self.depth >= MAX_DEPTH {
            return d;
        }
        self.depth += 1;
        let d = self.declarator_in(d, limit, mark, abstract_, old_style, depth);
        self.depth -= 1;
        d
    }

    fn declarator_in(
        &mut self,
        start: Declarator,
        limit: usize,
        mark: bool,
        abstract_: bool,
        old_style: bool,
        depth: u32,
    ) -> Declarator {
        let mut d = start;
        let k = d.end;
        let of_param = self.of_param;
        self.of_param = false;
        let mut j = k;
        // Pointers and what qualifies them.
        let mut steps = 0u32;
        while j < limit && steps < 256 {
            steps += 1;
            if self.t.is_punct(j, b'*') {
                d.ptrs += 1;
                j += 1;
            } else if self.t.is_ident(j) {
                let class = word_class(self.t.text(j));
                if class == W_QUAL || class == W_PTRMOD || class == W_CALLMOD {
                    j += 1;
                } else if class == W_ATTR && self.t.is_open(j + 1, b'(') {
                    j = self.t.after_group(j + 1);
                } else {
                    break;
                }
            } else {
                break;
            }
        }
        // The name, or a declarator in parentheses.
        let mut inner: Option<Declarator> = None;
        let mut direct_name = false;
        if j < limit && self.t.is_ident(j) && !abstract_ {
            let class = word_class(self.t.text(j));
            if class == W_NONE || class == W_PRIM || class == W_SIZED {
                d.name = Some(j);
                d.prim = class != W_NONE;
                direct_name = true;
                if mark {
                    self.set_role(j, R_SKIP);
                }
                j += 1;
                let mut more = 0;
                while self.skip_names && depth == 0 && more < 4 && j < limit && self.is_name(j) {
                    // An error to the grammar, which goes on at the last name.
                    d.name = Some(j);
                    d.prim = false;
                    if mark {
                        self.set_role(j, R_SKIP);
                        self.out.partial = true;
                    }
                    j += 1;
                    more += 1;
                }
            }
        } else if j < limit && self.t.is_open(j, b'(') && self.t.is_closed(j) {
            let close = self.t.mate_of(j);
            let first = j + 1;
            let modified = self.class(first) == W_CALLMOD;
            let wraps = if self.t.is_punct(first, b'*') || self.t.is_open(first, b'(') || modified {
                first < close
            } else if abstract_ || of_param {
                false
            } else {
                self.is_name(first)
                    && (first + 1 == close
                        || self.t.is_open(first + 1, b'[')
                        || self.t.is_open(first + 1, b'('))
            };
            if wraps && depth < MAX_DEPTH {
                let got = self.declarator(first, close, mark, abstract_, old_style, depth + 1);
                if got.end == close {
                    if mark {
                        self.set_role(j, R_PLAIN);
                    }
                    d.typed = got.typed;
                    // `(__cdecl *name)`: the reference loses the name behind the
                    // modifier.
                    d.lost = modified;
                    d.parens = d.parens.saturating_add(1).saturating_add(got.parens);
                    d.ptrs = d.ptrs.saturating_add(got.ptrs);
                    inner = Some(got);
                    j = close + 1;
                }
            }
        }
        // Parameter lists and array sizes, innermost first.
        let mut suffixes = 0u32;
        let mut first_is_func = false;
        let mut func_at = 0u32;
        while j < limit && suffixes < 64 {
            if self.t.is_open(j, b'(') {
                if !mark && abstract_ && !self.params_ok(j, depth) {
                    // An expression in parentheses, not parameters.
                    break;
                }
                suffixes += 1;
                if !mark && self.params_typed(j) {
                    d.typed = true;
                }
                if suffixes == 1 {
                    first_is_func = true;
                    if direct_name {
                        d.params = Some(j);
                    }
                }
                if mark {
                    self.params(j, old_style && suffixes == 1 && direct_name, depth);
                }
                func_at = suffixes;
                j = self.t.after_group(j);
            } else if self.t.is_open(j, b'[') {
                suffixes += 1;
                j = self.t.after_group(j);
            } else {
                break;
            }
        }
        if j > limit {
            j = limit;
        }
        // What is declared, read from the outside in as the reference does: the
        // outermost parameter list makes a function when the name stands directly
        // before it.
        if func_at > 1 {
            d.lost = true;
        } else if func_at == 1 && first_is_func {
            if direct_name {
                d.func = true;
            } else if let Some(got) = inner {
                d.name = got.name;
                d.func = got.func;
                d.prim = got.prim;
                d.lost = d.lost || got.lost;
            }
        } else if let Some(got) = inner {
            d.name = got.name;
            d.func = got.func;
            d.prim = got.prim;
            d.lost = d.lost || got.lost;
            if d.params.is_none() {
                d.params = got.params;
            }
        }
        d.end = j;
        d
    }

    /// Marks the parameters in the group opened at `open`.
    fn params(&mut self, open: usize, old_style: bool, depth: u32) {
        self.set_role(open, R_PLAIN);
        if depth >= MAX_DEPTH || self.depth >= MAX_DEPTH {
            return;
        }
        self.depth += 1;
        self.params_in(open, old_style, depth);
        self.depth -= 1;
    }

    fn params_in(&mut self, open: usize, old_style: bool, depth: u32) {
        let close = self.t.mate_of(open);
        let mut a = open + 1;
        while a < close {
            // The end of this parameter.
            let mut b = a;
            while b < close {
                match self.t.kind(b) {
                    Some(Kind::Open) => {
                        b = self.t.after_group(b);
                        continue;
                    }
                    Some(Kind::Punct) if self.t.byte(b) == b',' => {
                        break;
                    }
                    _ => {}
                }
                b += 1;
            }
            if b > close {
                b = close;
            }
            if old_style {
                if self.is_name(a) {
                    self.set_role(a, R_SKIP);
                }
            } else if b > a {
                let spec = self.specifiers(a, b, true, false);
                let mut end = spec.end;
                if spec.has_type && spec.end < b {
                    self.of_param = true;
                    let d = self.declarator(spec.end, b, true, false, false, depth + 1);
                    self.of_param = false;
                    end = d.end;
                }
                let variadic = self.t.is_punct(a, b'.');
                if !variadic && (spec.bad || !spec.has_type || end != b) {
                    // `int flag UNUSED`, `__unused char *tty`: errors to the
                    // grammar.
                    self.out.partial = true;
                }
            }
            a = b + 1;
        }
    }

    /// True when a part of the group opened at `open` starts with a word that only a
    /// type can start with, or is a type and nothing else (`T *`, `T name`).
    fn params_typed(&self, open: usize) -> bool {
        let close = self.t.mate_of(open);
        let mut a = open + 1;
        let mut parts = 0;
        while a < close && parts < 64 {
            parts += 1;
            let b = self.skip_value(a, close);
            // `int` and `void` alone are names to the grammar where no type is due.
            let class = self.class(a);
            if class == W_QUAL || class == W_TAG || class == W_STORAGE {
                return true;
            }
            let word = class == W_NONE || class == W_PRIM || class == W_SIZED;
            if self.t.is_ident(a) && word && b > a + 1 {
                let next = self.class(a + 1);
                let second = self.t.is_ident(a + 1)
                    && (next == W_NONE || next == W_PRIM || next == W_SIZED || next == W_QUAL);
                if second || self.t.is_punct(b - 1, b'*') {
                    return true;
                }
            }
            a = b + 1;
        }
        false
    }

    /// True when the group opened at `open` can be a parameter list: each part is a
    /// type with or without a declarator.
    fn params_ok(&mut self, open: usize, depth: u32) -> bool {
        if depth >= MAX_DEPTH || self.depth >= MAX_DEPTH || !self.t.is_closed(open) {
            return false;
        }
        self.depth += 1;
        let close = self.t.mate_of(open);
        let mut ok = true;
        let mut a = open + 1;
        let mut parts = 0;
        while a < close && ok && parts < 64 {
            parts += 1;
            let b = self.skip_value(a, close);
            if b == a {
                ok = false;
            } else if b == a + 3
                && self.t.is_punct(a, b'.')
                && self.t.is_punct(a + 1, b'.')
                && self.t.is_punct(a + 2, b'.')
            {
                // `...`
            } else {
                let spec = self.specifiers(a, b, false, false);
                if !spec.has_type {
                    ok = false;
                } else if spec.end < b {
                    self.of_param = true;
                    let d = self.declarator(spec.end, b, false, false, false, depth + 1);
                    self.of_param = false;
                    if d.end != b {
                        ok = false;
                    }
                }
            }
            if b < close && !self.t.is_punct(b, b',') {
                ok = false;
            }
            a = b + 1;
        }
        self.depth -= 1;
        ok
    }

    /// What the tokens `a..b` are as a type without a name: 0 no type, 1 a type or
    /// an expression (`a`, `a[3]`, `a(b)`), 2 a type.
    fn type_class(&mut self, a: usize, b: usize) -> u8 {
        if a >= b {
            return 0;
        }
        let spec = self.specifiers(a, b, false, true);
        if !spec.has_type {
            return 0;
        }
        if spec.end >= b {
            return if spec.definite { 2 } else { 1 };
        }
        let d = self.declarator(spec.end, b, false, true, false, 0);
        if d.end != b || d.name.is_some() {
            return 0;
        }
        if spec.definite || d.ptrs > 0 {
            return 2;
        }
        if self.t.is_open(spec.end, b'[') && self.t.is_close(spec.end + 1, b']') {
            return 2;
        }
        1
    }

    /// Marks the tokens `a..b` as a type without a name.
    fn mark_type(&mut self, a: usize, b: usize) {
        if a >= b {
            return;
        }
        let spec = self.specifiers(a, b, true, true);
        if spec.has_type && spec.end < b {
            self.declarator(spec.end, b, true, true, false, 0);
        }
    }

    /// Decides whether the parenthesis at `i` is a cast, and marks it if so.
    fn cast(&mut self, i: usize) {
        if self.role_of(i) & ROLE != R_NONE {
            return;
        }
        // `(a)(b)c`: each parenthesis casts when the last one does.
        let mut chain: Vec<usize> = Vec::new();
        let mut cur = i;
        let mut is_cast = false;
        loop {
            if !self.t.is_open(cur, b'(') || !self.t.is_closed(cur) {
                break;
            }
            let close = self.t.mate_of(cur);
            let class = self.type_class(cur + 1, close);
            if class == 0 {
                break;
            }
            chain.push(cur);
            if class == 2 {
                is_cast = true;
                break;
            }
            let after = close + 1;
            if self.t.is_open(after, b'(')
                && chain.len() == 1
                && let Some(inner) = self.signed_cast(after)
            {
                // `(T)(sizeof(a)-1)`: the grammar's lexer takes `-1` as a
                // number where it can, which makes `(a)-1` a cast, and that
                // reading wins with `(T)` as a cast too.
                let inner_close = self.t.mate_of(inner);
                self.mark_type(inner + 1, inner_close);
                self.set_role(inner, R_CAST);
                is_cast = true;
                break;
            }
            if self.t.is_open(after, b'(') && chain.len() < 16 {
                cur = after;
                continue;
            }
            is_cast = match self.t.kind(after) {
                Some(Kind::Ident) | Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) => true,
                Some(Kind::Open) => self.t.byte(after) == b'{',
                Some(Kind::Punct) => {
                    let b = self.t.byte(after);
                    // `(a)++b` casts; `(a)++;` does not.
                    let operand = match self.t.kind(after + 2) {
                        Some(Kind::Ident) | Some(Kind::Num) | Some(Kind::Str)
                        | Some(Kind::Char) | Some(Kind::Open) => true,
                        Some(Kind::Punct) => {
                            let c = self.t.byte(after + 2);
                            c == b'*'
                                || c == b'&'
                                || c == b'-'
                                || c == b'+'
                                || c == b'!'
                                || c == b'~'
                        }
                        _ => false,
                    };
                    let unequal =
                        b == b'!' && self.t.is_punct(after + 1, b'=') && self.t.adjacent(after);
                    b == b'~'
                        || (b == b'!' && !unequal)
                        || ((b == b'+' || b == b'-')
                            && self.t.is_punct(after + 1, b)
                            && self.t.adjacent(after)
                            && operand)
                }
                _ => false,
            };
            break;
        }
        if !is_cast {
            return;
        }
        let mut k = 0;
        while k < chain.len() {
            let open = chain[k];
            k += 1;
            let close = self.t.mate_of(open);
            self.mark_type(open + 1, close);
            self.set_role(open, R_CAST);
        }
    }

    /// In the group opened at `open`: a parenthesis that may hold a type, followed
    /// by a sign and a number written together (`(a)-1`, `sizeof(a) +1`).
    fn signed_cast(&mut self, open: usize) -> Option<usize> {
        if !self.t.is_closed(open) {
            return None;
        }
        let close = self.t.mate_of(open);
        let mut k = open + 1;
        let mut steps = 0;
        while k < close && steps < 4096 {
            steps += 1;
            if self.t.kind(k) == Some(Kind::Open) {
                let end = self.t.after_group(k);
                let sign = self.t.is_punct(end, b'-') || self.t.is_punct(end, b'+');
                if self.t.byte(k) == b'('
                    && self.t.is_closed(k)
                    && sign
                    && self.t.kind(end + 1) == Some(Kind::Num)
                    && self.t.adjacent(end)
                {
                    let called =
                        k > 0 && (self.is_name(k - 1) || self.t.kind(k - 1) == Some(Kind::Close));
                    if !called && self.type_class(k + 1, end - 1) == 1 {
                        return Some(k);
                    }
                }
                k = end;
            } else {
                k += 1;
            }
        }
        None
    }

    // ---- tokens ----

    fn push(&mut self, kind: FrameKind, i: usize, args: bool) {
        let start = kind == FrameKind::File
            || kind == FrameKind::Block
            || kind == FrameKind::Fields
            || kind == FrameKind::Enum;
        self.frames.push(Frame {
            kind,
            start,
            close: self.t.mate_of(i),
            conds: 0,
            args,
        });
    }

    fn open(&mut self, i: usize) {
        let byte = self.t.byte(i);
        let role = self.role_of(i) & ROLE;
        if byte == b'{' {
            let kind = match role {
                R_BLOCK => FrameKind::Block,
                R_FIELDS => FrameKind::Fields,
                R_ENUM => FrameKind::Enum,
                R_FILE => FrameKind::File,
                _ => {
                    // `({ .. })` and `MACRO(a, { .. })` hold statements.
                    let in_args = match self.frames.last() {
                        Some(frame) => frame.kind == FrameKind::Group && frame.args,
                        None => false,
                    };
                    let after_paren = i > 0 && self.t.is_open(i - 1, b'(');
                    let after_comma = i > 0 && self.t.is_punct(i - 1, b',');
                    let (top_kind, _) = self.top();
                    let statements = top_kind == FrameKind::File || top_kind == FrameKind::Block;
                    // After `=` an initialiser, after a cast a compound literal.
                    let mut value = i > 0 && self.t.is_punct(i - 1, b'=');
                    if i > 0 && self.t.is_close(i - 1, b')') {
                        let before = match self.t.mate.get(i - 1) {
                            Some(m) => *m as usize,
                            None => self.t.n(),
                        };
                        if self.role_of(before) & ROLE == R_CAST {
                            value = true;
                        }
                    }
                    if after_paren || (in_args && after_comma) || (statements && !value) {
                        FrameKind::Block
                    } else {
                        FrameKind::Init
                    }
                }
            };
            self.push(kind, i, false);
            return;
        }
        if byte == b'[' {
            self.push(FrameKind::Group, i, false);
            return;
        }
        if role != R_NONE {
            self.push(FrameKind::Group, i, false);
            return;
        }
        let mut args = false;
        if i > 0 {
            let p = i - 1;
            match self.t.kind(p) {
                Some(Kind::Ident) => {
                    let class = word_class(self.t.text(p));
                    let prole = self.role_of(p) & ROLE;
                    if class == W_NONE && prole == R_NONE {
                        self.call(p);
                        args = true;
                    } else if class == W_STMT || self.t.text(p) == b"__extension__" {
                        self.cast(i);
                    }
                }
                Some(Kind::Close) => {
                    // After a cast another cast may stand: `(int)(T)x`.
                    let before = match self.t.mate.get(p) {
                        Some(m) => *m as usize,
                        None => self.t.n(),
                    };
                    if self.t.is_close(p, b')') && self.role_of(before) & ROLE == R_CAST {
                        self.cast(i);
                    } else {
                        args = true;
                    }
                }
                Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) => {}
                _ => self.cast(i),
            }
        } else {
            self.cast(i);
        }
        self.push(FrameKind::Group, i, args);
    }

    /// What the grammar takes as an error at the end of a call's arguments (`i` is
    /// a comma in them or their closer): an argument that ends in an operator, as
    /// a type does (`va_arg(ap, char *)`), or that starts like a declaration.
    fn check_argument(&mut self, i: usize) {
        if i == 0 {
            return;
        }
        let p = i - 1;
        if self.t.kind(p) == Some(Kind::Punct) {
            let b = self.t.byte(p);
            let doubled = (b == b'+' || b == b'-')
                && p > 0
                && self.t.is_punct(p - 1, b)
                && self.t.adjacent(p - 1);
            if !doubled {
                self.out.partial = true;
            }
        }
    }

    fn close(&mut self, i: usize) {
        let stray = match self.t.mate.get(i) {
            Some(m) => *m == crate::brace::NONE,
            None => true,
        };
        if stray {
            // A closer that closes nothing: at the top the next declaration is read.
            let (kind, _) = self.top();
            if kind == FrameKind::File {
                self.set_start(true);
            }
            return;
        }
        let mut popped: Option<FrameKind> = None;
        let mut was_args = false;
        while self.frames.len() > 1 {
            let (close, args) = match self.frames.last() {
                Some(frame) => (frame.close, frame.args),
                None => break,
            };
            if close > i {
                break;
            }
            was_args = args && close == i;
            popped = self.frames.pop().map(|frame| frame.kind);
        }
        if was_args {
            self.check_argument(i);
            // `FOREACH(a, b) statement`: the grammar misses a `;`.
            if (self.t.is_ident(i + 1) || self.t.is_open(i + 1, b'{'))
                && self.role_of(i) & ROLE != R_SKIP
            {
                let (kind, _) = self.top();
                if kind == FrameKind::Block || kind == FrameKind::File {
                    self.out.partial = true;
                }
            }
        }
        if popped == Some(FrameKind::Block) && i > 0 && self.t.is_close(i, b'}') {
            // `{ a = 1 }`: a statement without its `;`.
            let before = self.t.kind(i - 1);
            let ended = match before {
                Some(Kind::Semi) | Some(Kind::Open) | Some(Kind::Tag) => true,
                Some(Kind::Close) => self.t.byte(i - 1) == b'}',
                Some(Kind::Punct) => self.t.byte(i - 1) == b':',
                _ => false,
            };
            if !ended {
                self.out.partial = true;
            }
        }
        if popped == Some(FrameKind::Block) || popped == Some(FrameKind::File) {
            let (kind, _) = self.top();
            if kind == FrameKind::File || kind == FrameKind::Block {
                self.set_start(true);
            }
        }
    }

    /// A call whose name is the token `p`, before `(`.
    fn call(&mut self, p: usize) {
        let dot = p >= 1 && self.t.is_punct(p - 1, b'.');
        let arrow = p >= 2 && self.is_arrow(p - 2);
        if !dot && !arrow {
            // `"text" NAME (x)`: the name is part of a string to the grammar.
            if p >= 1 && self.t.kind(p - 1) == Some(Kind::Str) {
                return;
            }
            self.out.add_ref(
                RefKind::Call,
                self.t.text(p),
                self.t.start(p),
                self.t.end(p),
            );
            self.client_url(self.t.text(p), p + 1);
            return;
        }
        let op = if arrow { p - 2 } else { p - 1 };
        let mut whole = false;
        if op >= 1 {
            let q = op - 1;
            if self.t.is_ident(q) && word_class(self.t.text(q)) == W_NONE {
                let chained =
                    (q >= 1 && self.t.is_punct(q - 1, b'.')) || (q >= 2 && self.is_arrow(q - 2));
                whole = !chained;
            }
        }
        let mut name = String::new();
        if whole {
            crate::text::push_bytes(&mut name, self.t.text(op - 1));
            name.push_str(if arrow { "->" } else { "." });
            crate::text::push_bytes(&mut name, self.t.text(p));
            self.out.add_ref(
                RefKind::Call,
                name.as_bytes(),
                self.t.start(op - 1),
                self.t.end(p),
            );
        } else {
            name.push('.');
            crate::text::push_bytes(&mut name, self.t.text(p));
            self.out.add_ref(
                RefKind::Call,
                name.as_bytes(),
                self.t.start(p),
                self.t.end(p),
            );
        }
        self.client_url(name.as_bytes(), p + 1);
    }

    /// The URL that the first argument of a call is, when the call is named like one
    /// of an HTTP client. `open` is the parenthesis of the arguments.
    fn client_url(&mut self, name: &[u8], open: usize) {
        if !self.t.is_open(open, b'(') {
            return;
        }
        let close = self.t.mate_of(open);
        let first = open + 1;
        let mut k = first;
        let mut strings = 0;
        while k < close && k < first + 64 {
            match self.t.kind(k) {
                Some(Kind::Str) => strings += 1,
                Some(Kind::Ident) => {
                    if !self.is_name(k) {
                        return;
                    }
                }
                _ => break,
            }
            k += 1;
        }
        if strings == 0 || !(k == close || self.t.is_punct(k, b',')) {
            return;
        }
        if k == first + 1 && self.t.kind(first) != Some(Kind::Str) {
            return;
        }
        let start = self.t.start(first);
        let end = self.t.end(k - 1);
        if let Some(literal) = string_literal(self.out.text(start, end))
            && is_client_call(name, literal.as_bytes())
        {
            self.out
                .add_ref(RefKind::ClientUrl, literal.as_bytes(), start, end);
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

    fn ident(&mut self, i: usize) {
        let role = self.role_of(i) & ROLE;
        match role {
            R_TYPE => {
                self.out.add_ref(
                    RefKind::Type,
                    self.t.text(i),
                    self.t.start(i),
                    self.t.end(i),
                );
                return;
            }
            R_DEF => {
                self.tag_def(i);
                return;
            }
            R_NONE => {}
            _ => return,
        }
        let text = self.t.text(i);
        let class = word_class(text);
        if class == W_TAG {
            // In an expression or a place the look ahead did not read.
            let limit = self.limit();
            self.tag(i, limit, true);
            if self.role_of(i) & ROLE == R_DEF {
                self.tag_def(i);
            }
            return;
        }
        if class == W_EXPR && (text == b"asm" || text == b"__asm__" || text == b"__asm") {
            // `asm volatile (..)`
            let mut k = i + 1;
            while k < i + 4 && self.t.is_ident(k) {
                self.set_role(k, R_SKIP);
                k += 1;
            }
            return;
        }
        if class != W_EXPR || !self.t.is_open(i + 1, b'(') || !self.t.is_closed(i + 1) {
            return;
        }
        let open = i + 1;
        let close = self.t.mate_of(open);
        match text {
            b"sizeof" => {
                let class = self.type_class(open + 1, close);
                let after = close + 1;
                let is_type = class == 2
                    || (class == 1 && (self.t.is_open(after, b'(') || self.t.is_open(after, b'{')));
                if is_type {
                    self.mark_type(open + 1, close);
                    self.set_role(open, R_CAST);
                } else {
                    self.set_role(open, R_PLAIN);
                }
            }
            b"__alignof__" | b"__alignof" | b"_alignof" | b"alignof" | b"_Alignof" => {
                self.mark_type(open + 1, close);
                self.set_role(open, R_PLAIN);
            }
            b"offsetof" => {
                let comma = self.skip_value(open + 1, close);
                self.mark_type(open + 1, comma);
                self.set_role(open, R_PLAIN);
            }
            b"_Generic" => {
                // `_Generic(value, type: value, ..)`
                self.set_role(open, R_PLAIN);
                let mut a = self.skip_value(open + 1, close) + 1;
                while a < close {
                    let b = self.skip_value(a, close);
                    let mut colon = a;
                    while colon < b && !self.t.is_punct(colon, b':') {
                        if self.t.kind(colon) == Some(Kind::Open) {
                            colon = self.t.after_group(colon);
                        } else {
                            colon += 1;
                        }
                    }
                    if colon == a + 1 && self.t.is_word(a, b"default") {
                        // A name like any other to the grammar.
                        self.set_role(a, R_TYPE);
                        self.out.add_ref(
                            RefKind::Type,
                            self.t.text(a),
                            self.t.start(a),
                            self.t.end(a),
                        );
                        self.set_role(a, R_SKIP);
                    } else if colon < b {
                        self.mark_type(a, colon);
                    }
                    a = b + 1;
                }
            }
            _ => {}
        }
    }

    /// An enumerator at `i`: a constant, with its value.
    fn enumerator(&mut self, i: usize) {
        if !self.is_name(i) {
            return;
        }
        let limit = self.limit();
        let mut end_tok = i + 1;
        if self.t.is_punct(i + 1, b'=') {
            end_tok = self.skip_value(i + 1, limit);
        } else if self.t.is_open(i + 1, b'(') && self.t.is_closed(i + 1) {
            // `MACRO(A, B, 1),`: an error to the grammar, which takes each name in
            // the parentheses as an enumerator.
            self.out.partial = true;
            self.set_role(i, R_SKIP);
            self.set_role(i + 1, R_PLAIN);
            let close = self.t.mate_of(i + 1);
            let mut a = i + 2;
            while a < close {
                let b = self.skip_value(a, close);
                if b == a + 1 && self.is_name(a) {
                    self.set_role(a, R_SKIP);
                    self.out.add_sym(Decl {
                        kind: SymKind::Const,
                        name: self.t.text(a),
                        start: self.t.start(a),
                        end: self.t.end(a),
                        sig_start: self.t.start(a),
                        sig_end: self.t.end(a),
                        doc: None,
                        scope: None,
                    });
                }
                a = b + 1;
            }
            return;
        } else if !(self.t.is_punct(i + 1, b',')
            || self.t.kind(i + 1) == Some(Kind::Close)
            || self.t.kind(i + 1) == Some(Kind::Tag))
        {
            // `NAME MACRO(..) = 1`: the grammar's enumerator ends at the name.
            self.out.partial = true;
        }
        self.set_role(i, R_SKIP);
        let start = self.t.start(i);
        let end = if end_tok > i + 1 {
            self.t.end(end_tok - 1)
        } else {
            self.t.end(i)
        };
        let own = self.t.doc_for(self.out, i);
        let doc = self.take_doc(own);
        self.out.add_sym(Decl {
            kind: SymKind::Const,
            name: self.t.text(i),
            start,
            end,
            sig_start: start,
            sig_end: end,
            doc,
            scope: None,
        });
    }
}
