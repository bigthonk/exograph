//! Rust declarations: which become symbols, how far they reach, and what their headers
//! refer to.
//!
//! [`Rs::item`] is tried where a declaration may start. Each declaration reads its own
//! header (generics, parameters, bounds) for type references, adds its symbol, and
//! either reads its body itself (the fields of a struct, the variants of an enum) or
//! opens a frame so that the main loop reads it (a function body, the declarations of
//! an `impl`, a trait or a module).
//!
//! As in the reference: a function in a type, a trait or an `impl` is a `method`;
//! methods of `impl Type` and `impl Trait for Type` are `Type.method`; constants,
//! statics and type aliases inside a function body are not symbols.

use crate::model::{RefKind, SymKind};
use crate::out::{Decl, ScopeKind};
use crate::rust_lex::Kind;
use crate::rust_scan::{Arm, Rs, is_keyword};
use crate::text::push_bytes;

impl<'o, 'a> Rs<'o, 'a> {
    /// A declaration that starts at token `i`: the token to go on from. `None` when
    /// what stands here is not a declaration.
    pub fn item(&mut self, i: usize) -> Option<usize> {
        let mut i = i;
        if self.is_word(i, b"safe")
            && (self.is_word(i + 1, b"fn") || self.is_word(i + 1, b"static"))
        {
            // `safe fn` in an `extern` block: the reference's grammar does not know
            // the word, and its declaration starts after it.
            self.out.partial = true;
            i += 1;
        }
        let mut p = i;
        if self.is_word(p, b"pub") {
            p += 1;
            if self.is_open(p, b'(') {
                p = self.after_group(p);
            }
        }
        // At most a handful of modifiers stand before the keyword.
        for _ in 0..6 {
            if !self.is_ident(p) {
                return None;
            }
            let word = self.text(p);
            let next_is_name = self.is_ident(p + 1) && !is_keyword(self.text(p + 1));
            if word == b"fn" {
                return if next_is_name {
                    self.function(i, p)
                } else {
                    None
                };
            }
            if word == b"struct" || word == b"enum" || word == b"union" {
                if !next_is_name {
                    return None;
                }
                if word == b"union" && !self.union_follows(p + 2) {
                    return None;
                }
                return self.data(i, p, word == b"enum");
            }
            if word == b"trait" {
                return if next_is_name {
                    self.trait_item(i, p)
                } else {
                    None
                };
            }
            if word == b"mod" {
                return if next_is_name {
                    self.module(i, p)
                } else {
                    None
                };
            }
            if word == b"type" {
                return if next_is_name {
                    self.type_alias(i, p)
                } else {
                    None
                };
            }
            if word == b"impl" {
                return self.impl_block(p);
            }
            if word == b"use" {
                return Some(self.use_declaration(p));
            }
            if word == b"static" {
                let name = if self.is_word(p + 1, b"mut") {
                    p + 2
                } else {
                    p + 1
                };
                if self.is_ident(name) && !is_keyword(self.text(name)) {
                    return Some(self.constant(i, name, SymKind::Var));
                }
                return None;
            }
            if word == b"const" {
                if next_is_name {
                    return Some(self.constant(i, p + 1, SymKind::Const));
                }
                p += 1;
            } else if word == b"extern" {
                p += 1;
                if self.kind(p) == Some(Kind::Str) {
                    p += 1;
                }
                if self.is_word(p, b"crate") {
                    return Some(self.skip_to_semicolon(p));
                }
            } else if matches!(word, b"async" | b"default" | b"safe" | b"unsafe") {
                p += 1;
            } else {
                return None;
            }
        }
        None
    }

    /// `union` is a keyword only before a name and a body.
    fn union_follows(&self, after_name: usize) -> bool {
        self.is_open(after_name, b'{')
            || self.is_punct(after_name, b'<')
            || self.is_word(after_name, b"where")
    }

    /// The token after the next `;`, looking at a few tokens only.
    fn skip_to_semicolon(&self, i: usize) -> usize {
        let mut p = i;
        for _ in 0..6 {
            if self.is_punct(p, b';') {
                return p + 1;
            }
            if self.kind(p) != Some(Kind::Ident) {
                return p;
            }
            p += 1;
        }
        p
    }

    /// A declaration without its end: what was read is kept, the symbol is not.
    fn broken(&mut self, p: usize) -> Option<usize> {
        self.out.partial = true;
        Some(p)
    }

    /// Adds a symbol and, when it is a row, puts the references of its header in it.
    fn add(&mut self, decl: Decl<'_>, refs_from: usize) -> Option<u32> {
        let id = self.out.add_sym(decl);
        if let Some(id) = id {
            self.out.enclose_refs(refs_from, id);
        }
        id
    }

    /// `fn name<G>(params) -> T where ... { body }`, or the same ending in `;`.
    fn function(&mut self, i: usize, keyword: usize) -> Option<usize> {
        let kind = if self.out.in_type() {
            SymKind::Method
        } else {
            SymKind::Function
        };
        let doc = self.doc_for(i);
        let refs_from = self.out.refs.len();
        let mut p = keyword + 2;
        if self.is_punct(p, b'<') {
            p = self.generic_params(p);
        }
        if !self.is_open(p, b'(') {
            return self.broken(p);
        }
        self.parameters(p);
        p = self.after_group(p);
        if self.is_arrow(p) {
            p = self.type_at(p + 2, 0, true);
        }
        if self.is_word(p, b"where") {
            p = self.where_clause(p + 1);
        }
        let start = self.start(i);
        if self.is_open(p, b'{') {
            let id = self.add(
                Decl {
                    kind,
                    name: self.text(keyword + 1),
                    start,
                    end: self.group_end(p),
                    sig_start: start,
                    sig_end: self.start(p),
                    doc,
                    scope: Some(ScopeKind::Func),
                },
                refs_from,
            );
            self.push_frame(p, Arm::No, id.is_some());
            return Some(p + 1);
        }
        if self.is_punct(p, b';') {
            let end = self.end(p);
            self.add(
                Decl {
                    kind,
                    name: self.text(keyword + 1),
                    start,
                    end,
                    sig_start: start,
                    sig_end: end,
                    doc,
                    scope: None,
                },
                refs_from,
            );
            return Some(p + 1);
        }
        self.broken(p)
    }

    /// The parameters between the parentheses that open at `open`: a pattern and a type
    /// each.
    fn parameters(&mut self, open: usize) {
        let close = self.mate_of(open);
        let mut p = open + 1;
        while p < close {
            if self.is_punct(p, b',') {
                p += 1;
                continue;
            }
            if let Some(after) = self.attribute(p) {
                p = after;
                continue;
            }
            let mut q = self.pattern(p, 0, false);
            if self.is_colon(q) {
                q = self.type_at(q + 1, 0, true);
            }
            // On to the next parameter.
            while q < close && !self.is_punct(q, b',') {
                q = if self.kind(q) == Some(Kind::Open) {
                    self.after_group(q)
                } else {
                    q + 1
                };
            }
            p = if q > p { q } else { p + 1 };
        }
    }

    /// `struct`, `union` or `enum`: the symbol, then its fields or variants.
    fn data(&mut self, i: usize, keyword: usize, is_enum: bool) -> Option<usize> {
        let kind = if is_enum {
            SymKind::Enum
        } else {
            SymKind::Struct
        };
        let doc = self.doc_for(i);
        let refs_from = self.out.refs.len();
        let name = self.text(keyword + 1);
        let start = self.start(i);
        let mut p = keyword + 2;
        if self.is_punct(p, b'<') {
            p = self.generic_params(p);
        }
        let mut has_where = false;
        if self.is_word(p, b"where") {
            has_where = true;
            p = self.where_clause(p + 1);
        }
        if self.is_open(p, b'{') {
            let id = self.add(
                Decl {
                    kind,
                    name,
                    start,
                    end: self.group_end(p),
                    sig_start: start,
                    sig_end: self.start(p),
                    doc,
                    scope: Some(ScopeKind::Type),
                },
                refs_from,
            );
            if is_enum {
                self.variants(p);
            } else {
                self.fields(p, true);
            }
            if id.is_some() {
                self.out.pop_scope();
            }
            return Some(self.after_group(p));
        }
        if is_enum {
            return self.broken(p);
        }
        if self.is_open(p, b'(') && !has_where {
            // A tuple struct: its fields are types, and it ends at the `;`.
            let open = p;
            self.type_list(open, 0, false);
            p = self.after_group(open);
            if self.is_word(p, b"where") {
                p = self.where_clause(p + 1);
            }
            if !self.is_punct(p, b';') {
                return self.broken(p);
            }
            self.add(
                Decl {
                    kind,
                    name,
                    start,
                    end: self.end(p),
                    sig_start: start,
                    sig_end: self.start(open),
                    doc,
                    scope: None,
                },
                refs_from,
            );
            return Some(p + 1);
        }
        if self.is_punct(p, b';') {
            let end = self.end(p);
            self.add(
                Decl {
                    kind,
                    name,
                    start,
                    end,
                    sig_start: start,
                    sig_end: end,
                    doc,
                    scope: None,
                },
                refs_from,
            );
            return Some(p + 1);
        }
        self.broken(p)
    }

    /// The fields between the braces that open at `open`. The fields of a struct or
    /// union are symbols; those of an enum variant are not.
    fn fields(&mut self, open: usize, symbols: bool) {
        let close = self.mate_of(open);
        let mut p = open + 1;
        while p < close {
            if self.is_punct(p, b',') {
                p += 1;
                continue;
            }
            if let Some(after) = self.attribute(p) {
                p = after;
                continue;
            }
            let first = p;
            if self.is_word(p, b"pub") {
                p += 1;
                if self.is_open(p, b'(') {
                    p = self.after_group(p);
                }
            }
            if !(self.is_ident(p) && self.is_colon(p + 1)) {
                p = if self.kind(p) == Some(Kind::Open) {
                    self.after_group(p)
                } else {
                    p + 1
                };
                continue;
            }
            let after = self.type_at(p + 2, 0, true);
            if symbols {
                let start = self.start(first);
                let end = self.end(after.saturating_sub(1));
                let doc = self.doc_for(first);
                self.out.add_sym(Decl {
                    kind: SymKind::Field,
                    name: self.text(p),
                    start,
                    end,
                    sig_start: start,
                    sig_end: end,
                    doc,
                    scope: None,
                });
            }
            p = after;
        }
    }

    /// The variants between the braces that open at `open`: each is a `const`.
    fn variants(&mut self, open: usize) {
        let close = self.mate_of(open);
        let mut p = open + 1;
        while p < close {
            if self.is_punct(p, b',') {
                p += 1;
                continue;
            }
            if let Some(after) = self.attribute(p) {
                p = after;
                continue;
            }
            let first = p;
            if self.is_word(p, b"pub") {
                p += 1;
                if self.is_open(p, b'(') {
                    p = self.after_group(p);
                }
            }
            if !self.is_ident(p) {
                p = if self.kind(p) == Some(Kind::Open) {
                    self.after_group(p)
                } else {
                    p + 1
                };
                continue;
            }
            let name = p;
            let doc = self.doc_for(first);
            p += 1;
            if self.is_open(p, b'(') {
                self.type_list(p, 0, false);
                p = self.after_group(p);
            } else if self.is_open(p, b'{') {
                self.fields(p, false);
                p = self.after_group(p);
            }
            if self.is_assign(p) {
                // A discriminant, up to the comma.
                let from = p + 1;
                p = from;
                while p < close && !self.is_punct(p, b',') {
                    p = if self.kind(p) == Some(Kind::Open) {
                        self.after_group(p)
                    } else {
                        p + 1
                    };
                }
                self.simple_calls(from, p);
            }
            let start = self.start(first);
            let end = self.end(p.saturating_sub(1));
            self.out.add_sym(Decl {
                kind: SymKind::Const,
                name: self.text(name),
                start,
                end,
                sig_start: start,
                sig_end: end,
                doc,
                scope: None,
            });
        }
    }

    /// `trait Name<G>: Bounds where ... { declarations }`.
    fn trait_item(&mut self, i: usize, keyword: usize) -> Option<usize> {
        let doc = self.doc_for(i);
        let refs_from = self.out.refs.len();
        let mut p = keyword + 2;
        if self.is_punct(p, b'<') {
            p = self.generic_params(p);
        }
        if self.is_colon(p) {
            p = self.type_at(p + 1, 0, true);
        }
        if self.is_word(p, b"where") {
            p = self.where_clause(p + 1);
        }
        if !self.is_open(p, b'{') {
            return self.broken(p);
        }
        let start = self.start(i);
        let id = self.add(
            Decl {
                kind: SymKind::Trait,
                name: self.text(keyword + 1),
                start,
                end: self.group_end(p),
                sig_start: start,
                sig_end: self.start(p),
                doc,
                scope: Some(ScopeKind::Type),
            },
            refs_from,
        );
        self.push_frame(p, Arm::No, id.is_some());
        Some(p + 1)
    }

    /// `mod name;` or `mod name { declarations }`.
    fn module(&mut self, i: usize, keyword: usize) -> Option<usize> {
        let doc = self.doc_for(i);
        let start = self.start(i);
        let p = keyword + 2;
        if self.is_punct(p, b';') {
            let end = self.end(p);
            self.out.add_sym(Decl {
                kind: SymKind::Module,
                name: self.text(keyword + 1),
                start,
                end,
                sig_start: start,
                sig_end: end,
                doc,
                scope: None,
            });
            return Some(p + 1);
        }
        if !self.is_open(p, b'{') {
            return self.broken(p);
        }
        let id = self.out.add_sym(Decl {
            kind: SymKind::Module,
            name: self.text(keyword + 1),
            start,
            end: self.group_end(p),
            sig_start: start,
            sig_end: self.start(p),
            doc,
            scope: Some(ScopeKind::Module),
        });
        self.push_frame(p, Arm::No, id.is_some());
        Some(p + 1)
    }

    /// `type Name<G>: Bounds = T where ...;`, also an associated type of a trait.
    fn type_alias(&mut self, i: usize, keyword: usize) -> Option<usize> {
        let doc = self.doc_for(i);
        let mut p = keyword + 2;
        if self.is_punct(p, b'<') {
            p = self.generic_params(p);
        }
        if self.is_colon(p) {
            p = self.type_at(p + 1, 0, true);
        }
        if self.is_word(p, b"where") {
            p = self.where_clause(p + 1);
        }
        if self.is_assign(p) {
            p = self.type_at(p + 1, 0, true);
        }
        if self.is_word(p, b"where") {
            p = self.where_clause(p + 1);
        }
        if !self.is_punct(p, b';') {
            return self.broken(p);
        }
        if !self.out.in_func() {
            let start = self.start(i);
            let end = self.end(p);
            self.out.add_sym(Decl {
                kind: SymKind::Type,
                name: self.text(keyword + 1),
                start,
                end,
                sig_start: start,
                sig_end: end,
                doc,
                scope: None,
            });
        }
        Some(p + 1)
    }

    /// `const NAME: T = value;` or `static NAME: T = value;`, with the name at token
    /// `name`. The value is read by the main loop, which ends the symbol at the `;`.
    fn constant(&mut self, i: usize, name: usize, kind: SymKind) -> usize {
        let doc = self.doc_for(i);
        let mut p = name + 1;
        if self.is_colon(p) {
            p = self.type_at(p + 1, 0, true);
        }
        if self.out.in_func() {
            return p;
        }
        let start = self.start(i);
        let end = self.end(p.saturating_sub(1));
        let id = self.out.add_sym(Decl {
            kind,
            name: self.text(name),
            start,
            end,
            sig_start: start,
            sig_end: end,
            doc,
            scope: None,
        });
        if let Some(id) = id {
            let top = self.top();
            top.pending = id;
            top.pending_start = start;
        }
        p
    }

    /// `impl<G> Trait for Type where ... { declarations }`: no symbol, but what is
    /// declared inside is named through the type.
    fn impl_block(&mut self, keyword: usize) -> Option<usize> {
        let mut p = keyword + 1;
        if self.is_punct(p, b'<') {
            p = self.generic_params(p);
        }
        if self.is_punct(p, b'!') {
            p += 1;
        }
        let mut type_start = p;
        p = self.type_at(p, 0, true);
        if self.is_word(p, b"for") {
            type_start = p + 1;
            p = self.type_at(p + 1, 0, true);
        }
        let type_end = p;
        if self.is_word(p, b"where") {
            p = self.where_clause(p + 1);
        }
        if !self.is_open(p, b'{') {
            return self.broken(p);
        }
        let pushed = match self.impl_type_name(type_start, type_end) {
            Some(name) => self
                .out
                .push_virtual_scope(ScopeKind::Type, self.text(name)),
            None => false,
        };
        self.push_frame(p, Arm::No, pushed);
        Some(p + 1)
    }

    /// The token that names the type an `impl` is for: `Client` for `Client<T>`,
    /// `&mut Client` and `crate::Client`. `None` for a type with no one name (a tuple,
    /// a slice, `dyn Trait`).
    fn impl_type_name(&self, from: usize, to: usize) -> Option<usize> {
        let mut p = from;
        let mut prefixes = 0;
        loop {
            if self.is_punct(p, b'&') || self.is_punct(p, b'*') {
                prefixes += 1;
                p += 1;
            } else if self.kind(p) == Some(Kind::Lifetime)
                || self.is_word(p, b"mut")
                || self.is_word(p, b"const")
            {
                p += 1;
            } else {
                break;
            }
        }
        if prefixes > 6 || p >= to {
            return None;
        }
        if self.is_punct(p, b'<') {
            // `<A as B>::Name`.
            p = self.skip_angles(p);
            if !self.is_path_sep(p) {
                return None;
            }
        }
        if self.is_path_sep(p) {
            p += 2;
        }
        loop {
            if !self.is_seg(p) {
                return None;
            }
            let name = p;
            p += 1;
            if self.is_punct(p, b'<') {
                p = self.skip_angles(p);
            } else if self.is_path_sep(p) && self.is_punct(p + 2, b'<') {
                p = self.skip_angles(p + 2);
            }
            if p >= to {
                return Some(name);
            }
            if !self.is_path_sep(p) {
                return None;
            }
            p += 2;
        }
    }

    /// `use a::{b, c as d, e::*};` from the `use` at `keyword`: one import reference
    /// per name it brings in. Returns the token after the `;`.
    fn use_declaration(&mut self, keyword: usize) -> usize {
        // The paths of the lists that are open, each joined with what is before it.
        let mut prefixes: Vec<String> = Vec::new();
        let mut path = String::new();
        let mut path_start = keyword + 1;
        let mut path_last = keyword + 1;
        let mut p = keyword + 1;
        loop {
            let prefix_len = match prefixes.last() {
                Some(prefix) => prefix.len(),
                None => 0,
            };
            if self.is_path_sep(p) {
                if self.is_open(p + 2, b'{') {
                    // `path::{`: the list's prefix.
                    let joined = self.joined(&prefixes, path.as_bytes());
                    prefixes.push(joined);
                    path = String::new();
                    p += 3;
                    path_start = p;
                    continue;
                }
                if path.is_empty() {
                    path_start = p;
                }
                path.push_str("::");
                p += 2;
                continue;
            }
            if self.is_open(p, b'{') {
                let joined = self.joined(&prefixes, b"");
                prefixes.push(joined);
                p += 1;
                path_start = p;
                continue;
            }
            if self.is_punct(p, b'*') {
                if path.is_empty() {
                    path_start = p;
                }
                path.push('*');
                path_last = p;
                p += 1;
                continue;
            }
            if self.is_word(p, b"as") && self.is_ident(p + 1) && !path.is_empty() {
                let mut name = self.joined(&prefixes, path.as_bytes());
                name.push_str(" as ");
                push_bytes(&mut name, self.text(p + 1));
                self.out.add_ref(
                    RefKind::Import,
                    name.as_bytes(),
                    self.start(path_start),
                    self.end(p + 1),
                );
                path = String::new();
                p += 2;
                continue;
            }
            if self.is_ident(p) {
                if path.is_empty() {
                    path_start = p;
                }
                push_bytes(&mut path, self.text(p));
                path_last = p;
                p += 1;
                continue;
            }
            // The end of one name: `,`, `}` or `;`.
            if !path.is_empty() {
                let name = if path.as_bytes() == b"self" && prefix_len > 0 {
                    // `use a::{self}` imports `a` itself.
                    self.joined(&prefixes, b"")
                } else {
                    self.joined(&prefixes, path.as_bytes())
                };
                self.out.add_ref(
                    RefKind::Import,
                    name.as_bytes(),
                    self.start(path_start),
                    self.end(path_last),
                );
                path = String::new();
            }
            if self.is_punct(p, b',') {
                p += 1;
                path_start = p;
            } else if self.kind(p) == Some(Kind::Close)
                && self.byte(p) == b'}'
                && !prefixes.is_empty()
            {
                prefixes.pop();
                p += 1;
            } else if self.is_punct(p, b';') {
                return p + 1;
            } else {
                self.out.partial = true;
                return p;
            }
        }
    }

    /// The innermost prefix and `rest`, joined with `::`.
    fn joined(&self, prefixes: &[String], rest: &[u8]) -> String {
        let mut name = String::new();
        if let Some(prefix) = prefixes.last() {
            name.push_str(prefix.as_str());
        }
        if !name.is_empty() && !rest.is_empty() {
            name.push_str("::");
        }
        push_bytes(&mut name, rest);
        name
    }
}
