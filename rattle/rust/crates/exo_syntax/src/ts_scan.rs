//! TypeScript and TSX, on top of the JavaScript scanner (`js_scan.rs`), as the
//! reference reads all three with one set of rules (`lang_js.rs`).
//!
//! What TypeScript adds. Symbols: interfaces with their properties (fields) and
//! method signatures; type aliases; enums with their members (constants); namespaces
//! and modules; functions and methods without a body (overloads, `declare`,
//! `abstract`). A declaration under `declare` spans from that word. References: every
//! name in a type (`a.b.C` as one), wherever a type stands: annotations, return types,
//! type arguments, `as` and `satisfies`, `extends` and `implements`.
//!
//! Types are read by a recursive-descent reader ([`Js::ty`]) whose depth is bounded
//! ([`MAX_TYPE_DEPTH`]); a type nested deeper is not read as one. Where JavaScript
//! and TypeScript read the same tokens differently (`a < b > (c)`, `(x): T => y`) the
//! type is first read ahead without recording anything ([`Js::try_type`]), and what
//! follows it decides.

use crate::brace::Kind;
use crate::js_scan::{is_keyword, BodyKind, FrameKind, Js};
use crate::model::{RefKind, SymKind};
use crate::out::{Decl, ScopeKind};
use crate::text::{push_compact, sub};

/// How deep a type may be nested: each `(`, `[`, `{`, `<` and `=>` counts.
const MAX_TYPE_DEPTH: u32 = 64;

impl<'o, 'a> Js<'o, 'a> {
    // -----------------------------------------------------------------------
    // Reading ahead
    // -----------------------------------------------------------------------

    fn fail(&mut self, at: usize) -> usize {
        self.bad = true;
        at
    }

    /// The token after the type that starts at `p`, when one does. Nothing is
    /// recorded.
    pub(crate) fn try_type(&mut self, p: usize) -> Option<usize> {
        if let Some(known) = self.memo.get(0, p) {
            return known;
        }
        let quiet = self.quiet;
        let bad = self.bad;
        self.quiet = true;
        self.bad = false;
        let q = self.ty(p);
        let ok = !self.bad && q > p;
        self.quiet = quiet;
        self.bad = bad;
        let found = if ok { Some(q) } else { None };
        self.memo.put(0, p, found);
        found
    }

    /// The token after the type arguments `<A, B>` that start at `p`.
    pub(crate) fn try_type_args(&mut self, p: usize) -> Option<usize> {
        if !self.t.is_punct(p, b'<') {
            return None;
        }
        if let Some(known) = self.memo.get(1, p) {
            return known;
        }
        let quiet = self.quiet;
        let bad = self.bad;
        self.quiet = true;
        self.bad = false;
        let q = self.type_args(p);
        let ok = !self.bad && q > p;
        self.quiet = quiet;
        self.bad = bad;
        let found = if ok { Some(q) } else { None };
        self.memo.put(1, p, found);
        found
    }

    /// The token after the type parameters `<T, U extends V>` that start at `p`.
    pub(crate) fn try_type_params(&mut self, p: usize) -> Option<usize> {
        if !self.t.is_punct(p, b'<') {
            return None;
        }
        if let Some(known) = self.memo.get(2, p) {
            return known;
        }
        let quiet = self.quiet;
        let bad = self.bad;
        self.quiet = true;
        self.bad = false;
        let q = self.type_params(p);
        let ok = !self.bad && q > p;
        self.quiet = quiet;
        self.bad = bad;
        let found = if ok { Some(q) } else { None };
        self.memo.put(2, p, found);
        found
    }

    /// In [`Js::value_end`]: where the `<` at `q` leads when it opens type arguments
    /// of a call, the type parameters of an arrow, or a type assertion.
    pub(crate) fn try_angle(&mut self, q: usize, operand: bool) -> Option<usize> {
        if operand {
            let after = match self.try_type_args(q) {
                Some(after) => after,
                None => return None,
            };
            let ends = match self.t.kind(after) {
                Some(Kind::Open) => self.t.byte(after) == b'(',
                Some(Kind::Semi) | Some(Kind::Close) | None => true,
                Some(Kind::Punct) => self.t.byte(after) == b',',
                _ => false,
            };
            return if ends { Some(after) } else { None };
        }
        if let Some(after) = self.try_type_params(q) {
            if self.t.is_open(after, b'(') {
                return Some(after);
            }
        }
        if self.jsx {
            return None;
        }
        self.try_type_args(q)
    }

    // -----------------------------------------------------------------------
    // Types
    // -----------------------------------------------------------------------

    fn type_ref(&mut self, start: usize, end: usize) {
        if !self.quiet {
            self.chain_ref(RefKind::Type, start, end);
        }
    }

    /// Reads the type that starts at `i`: its names are type references. Returns the
    /// token after it; `self.bad` is set when what stands there is no type.
    pub(crate) fn ty(&mut self, i: usize) -> usize {
        if self.depth >= MAX_TYPE_DEPTH {
            return self.fail(i);
        }
        self.depth += 1;
        let q = self.conditional(i);
        self.depth -= 1;
        q
    }

    /// `Check extends Other ? A : B`, or what [`Js::simple`] reads.
    fn conditional(&mut self, i: usize) -> usize {
        let p = self.simple(i);
        if self.bad || !self.t.is_word(p, b"extends") {
            return p;
        }
        let q = self.simple(p + 1);
        if self.bad || !self.t.is_punct(q, b'?') {
            // `infer U extends string`.
            return q;
        }
        let a = self.ty(q + 1);
        if self.bad {
            return a;
        }
        if !self.t.is_punct(a, b':') {
            return self.fail(a);
        }
        self.ty(a + 1)
    }

    /// A function type, a type predicate, or a union or intersection.
    fn simple(&mut self, i: usize) -> usize {
        let mut p = i;
        if self.t.kind(p) == Some(Kind::Punct) && matches!(self.t.byte(p), b'|' | b'&') {
            p += 1;
        }
        if self.t.is_word(p, b"asserts") && self.t.is_ident(p + 1) && !self.t.nl(p + 1) {
            if self.t.is_word(p + 2, b"is") {
                return self.ty(p + 3);
            }
            return p + 2;
        }
        if self.t.is_ident(p) && self.t.is_word(p + 1, b"is") && !self.t.nl(p + 1) {
            return self.ty(p + 2);
        }
        let mut f = p;
        let mut function = false;
        if self.t.is_word(f, b"abstract") && self.t.is_word(f + 1, b"new") {
            f += 1;
        }
        if self.t.is_word(f, b"new") && (self.t.is_open(f + 1, b'(') || self.t.is_punct(f + 1, b'<')) {
            f += 1;
            function = true;
        }
        if self.t.is_punct(f, b'<') {
            f = self.type_params(f);
            if self.bad {
                return f;
            }
            function = true;
        }
        if self.t.is_open(f, b'(') {
            let after = self.t.after_group(f);
            // `(A) =>` after a return type is a type in parentheses and the arrow of
            // the function: parameters decide.
            let arrow = self.t.is_pair(after, b'=', b'>') && (function || self.try_params(f));
            if function || arrow {
                self.params(f);
                if self.bad {
                    return after;
                }
                if !arrow {
                    return self.fail(after);
                }
                return self.ty(after + 2);
            }
        } else if function {
            return self.fail(f);
        }
        loop {
            let q = self.postfix(p);
            if self.bad {
                return q;
            }
            if q <= p {
                return self.fail(p);
            }
            p = q;
            let joins = self.t.kind(p) == Some(Kind::Punct)
                && matches!(self.t.byte(p), b'|' | b'&')
                && !self.t.is_pair(p, b'|', b'|')
                && !self.t.is_pair(p, b'&', b'&');
            if !joins {
                return p;
            }
            p += 1;
        }
    }

    /// A type with what is written after it: `T[]`, `T[K]`.
    fn postfix(&mut self, p: usize) -> usize {
        let mut q = self.primary(p);
        if self.bad || q <= p {
            return q;
        }
        while self.t.is_open(q, b'[') && !self.t.nl(q) {
            if !self.t.is_close(q + 1, b']') {
                self.ty(q + 1);
                if self.bad {
                    return q;
                }
            }
            let after = self.t.after_group(q);
            if after <= q {
                break;
            }
            q = after;
        }
        q
    }

    fn primary(&mut self, p: usize) -> usize {
        if self.depth >= MAX_TYPE_DEPTH {
            return self.fail(p);
        }
        self.depth += 1;
        let q = self.primary_inner(p);
        self.depth -= 1;
        q
    }

    fn primary_inner(&mut self, p: usize) -> usize {
        match self.t.kind(p) {
            Some(Kind::Open) => {
                if !self.t.is_closed(p) {
                    return self.fail(p);
                }
                let after = self.t.after_group(p);
                let byte = self.t.byte(p);
                if byte == b'(' {
                    if self.t.is_pair(after, b'=', b'>') && self.try_params(p) {
                        self.params(p);
                        if self.bad {
                            return after;
                        }
                        return self.ty(after + 2);
                    }
                    let inner = self.ty(p + 1);
                    if self.bad {
                        return inner;
                    }
                    if inner + 1 != after {
                        return self.fail(inner);
                    }
                    return after;
                }
                if byte == b'[' {
                    self.tuple(p);
                    return after;
                }
                if self.is_container(p) {
                    return self.fail(p);
                }
                self.object_type(p, false);
                after
            }
            Some(Kind::Str) => {
                let after = self.after_string(p);
                if self.t.byte(p) == b'`' {
                    // The types inside a template literal type.
                    let mut c = p + 1;
                    while c < after {
                        if self.is_container(c) {
                            self.ty(c + 1);
                            let next = self.t.after_group(c);
                            c = if next > c { next } else { c + 1 };
                        } else {
                            c += 1;
                        }
                    }
                }
                after
            }
            Some(Kind::Num) => p + 1,
            Some(Kind::Punct) => {
                if self.t.byte(p) == b'-' && self.t.kind(p + 1) == Some(Kind::Num) {
                    return p + 2;
                }
                self.fail(p)
            }
            Some(Kind::Ident) => self.named(p),
            _ => self.fail(p),
        }
    }

    /// A type that starts with a word.
    fn named(&mut self, p: usize) -> usize {
        let word = self.t.text(p);
        if matches!(word, b"keyof" | b"readonly" | b"unique") {
            let q = self.postfix(p + 1);
            if q <= p + 1 {
                return self.fail(p);
            }
            return q;
        }
        if word == b"infer" && self.t.is_ident(p + 1) && !self.t.nl(p + 1) {
            self.type_ref(p + 1, p + 1);
            if self.t.is_word(p + 2, b"extends") {
                // `infer U extends Bound`.
                return self.simple(p + 3);
            }
            return p + 2;
        }
        if word == b"typeof" {
            // `typeof a.b`: a value, no type.
            let mut q = p + 1;
            if self.t.is_word(q, b"import") && self.t.is_open(q + 1, b'(') {
                q = self.import_type(q);
            } else if self.t.is_ident(q) {
                q += 1;
            } else {
                return self.fail(q);
            }
            while self.t.is_punct(q, b'.') && self.t.is_ident(q + 1) {
                q += 2;
            }
            if self.t.is_punct(q, b'<') && q > 0 && self.t.adjacent(q - 1) {
                q = self.type_args(q);
            }
            return q;
        }
        if word == b"import" {
            if !self.t.is_open(p + 1, b'(') {
                return self.fail(p);
            }
            let mut q = self.import_type(p);
            while self.t.is_punct(q, b'.') && self.t.is_ident(q + 1) {
                q += 2;
            }
            if self.t.is_punct(q, b'<') {
                q = self.type_args(q);
            }
            return q;
        }
        let predefined = matches!(
            word,
            b"this"
                | b"any"
                | b"unknown"
                | b"never"
                | b"void"
                | b"string"
                | b"number"
                | b"boolean"
                | b"symbol"
                | b"object"
                | b"undefined"
                | b"null"
                | b"true"
                | b"false"
        );
        if predefined {
            return p + 1;
        }
        if is_keyword(word) || self.t.byte(p) == b'#' {
            return self.fail(p);
        }
        let mut end = p;
        while self.t.is_punct(end + 1, b'.') && self.t.is_ident(end + 2) {
            end += 2;
        }
        self.type_ref(p, end);
        let mut q = end + 1;
        if self.t.is_punct(q, b'<') {
            q = self.type_args(q);
        }
        q
    }

    /// `import("module")` in a type, from the `import` at `p`: the module is imported.
    fn import_type(&mut self, p: usize) -> usize {
        let open = p + 1;
        let first = open + 1;
        if !self.quiet {
            if let Some(module) = self.literal(first) {
                if self.after_string(first) == self.t.mate_of(open) {
                    self.out.add_ref(
                        RefKind::Import,
                        module.as_bytes(),
                        self.t.start(first),
                        self.t.end(first),
                    );
                }
            }
        }
        self.t.after_group(open)
    }

    /// `<A, B>` from the `<` at `p`.
    pub(crate) fn type_args(&mut self, p: usize) -> usize {
        let mut q = p + 1;
        loop {
            let e = self.ty(q);
            if self.bad {
                return e;
            }
            if e <= q {
                return self.fail(q);
            }
            q = e;
            if self.t.is_punct(q, b',') {
                q += 1;
                if self.t.is_punct(q, b'>') {
                    return q + 1;
                }
                continue;
            }
            if self.t.is_punct(q, b'>') {
                return q + 1;
            }
            return self.fail(q);
        }
    }

    /// `<T, U extends V = W>` from the `<` at `p`: the names declare, their bounds are
    /// types.
    pub(crate) fn type_params(&mut self, p: usize) -> usize {
        let mut q = p + 1;
        loop {
            while self.t.is_ident(q)
                && matches!(self.t.text(q), b"const" | b"in" | b"out")
                && self.t.is_ident(q + 1)
            {
                q += 1;
            }
            if !self.t.is_ident(q) {
                return self.fail(q);
            }
            q += 1;
            if self.t.is_word(q, b"extends") {
                q = self.ty(q + 1);
                if self.bad {
                    return q;
                }
            }
            if self.t.is_punct(q, b'=') && !self.t.is_pair(q, b'=', b'>') {
                q = self.ty(q + 1);
                if self.bad {
                    return q;
                }
            }
            if self.t.is_punct(q, b',') {
                q += 1;
                if self.t.is_punct(q, b'>') {
                    return q + 1;
                }
                continue;
            }
            if self.t.is_punct(q, b'>') {
                return q + 1;
            }
            return self.fail(q);
        }
    }

    /// The parameters of a function type or a signature, in the group at `open`:
    /// names with their types.
    fn params(&mut self, open: usize) {
        if !self.t.is_closed(open) {
            self.bad = true;
            return;
        }
        let close = self.t.mate_of(open);
        let mut q = open + 1;
        while q < close {
            if self.t.is_pair(q, b'.', b'.') {
                q += 3;
            }
            // `public name`, `readonly name`.
            while self.t.is_ident(q) && self.t.is_ident(q + 1) {
                q += 1;
            }
            if self.t.is_open(q, b'{') || self.t.is_open(q, b'[') {
                q = self.t.after_group(q);
            } else if self.t.is_ident(q) {
                q += 1;
            } else {
                self.bad = true;
                return;
            }
            if self.t.is_punct(q, b'?') {
                q += 1;
            }
            if self.t.is_punct(q, b':') {
                q = self.ty(q + 1);
                if self.bad {
                    return;
                }
            }
            if self.t.is_punct(q, b',') {
                q += 1;
                continue;
            }
            if q != close {
                self.bad = true;
                return;
            }
        }
    }

    /// True when the group at `open` holds parameters.
    fn try_params(&mut self, open: usize) -> bool {
        if let Some(known) = self.memo.get(5, open) {
            return known.is_some();
        }
        let quiet = self.quiet;
        let bad = self.bad;
        self.quiet = true;
        self.bad = false;
        self.params(open);
        let ok = !self.bad;
        self.quiet = quiet;
        self.bad = bad;
        self.memo.put(5, open, if ok { Some(open) } else { None });
        ok
    }

    /// `[A, B?, ...C[]]` and `[name: A]` in the group at `open`.
    fn tuple(&mut self, open: usize) {
        let close = self.t.mate_of(open);
        let mut q = open + 1;
        while q < close {
            if self.t.is_pair(q, b'.', b'.') {
                q += 3;
            }
            if self.t.is_ident(q) {
                if self.t.is_punct(q + 1, b':') {
                    q += 2;
                } else if self.t.is_punct(q + 1, b'?') && self.t.is_punct(q + 2, b':') {
                    q += 3;
                }
            }
            let e = self.ty(q);
            if self.bad {
                return;
            }
            if e <= q {
                self.bad = true;
                return;
            }
            q = e;
            if self.t.is_punct(q, b'?') {
                q += 1;
            }
            if self.t.is_punct(q, b',') {
                q += 1;
                continue;
            }
            if q != close {
                self.bad = true;
                return;
            }
        }
    }

    /// The members of an object type or of an interface, in the group at `open`.
    /// Method signatures are symbols; properties are, as fields, only in the body of
    /// an interface (`interface`).
    pub(crate) fn object_type(&mut self, open: usize, interface: bool) {
        let close = self.t.mate_of(open);
        let mut m = open + 1;
        while m < close {
            if self.t.is_semi(m) || self.t.is_punct(m, b',') {
                m += 1;
                continue;
            }
            let next = self.type_member(m, interface);
            if next > m {
                m = next;
            } else {
                self.bad = true;
                m += 1;
            }
        }
    }

    /// `<T>(a: A): R` from `q`: type parameters, parameters and a return type.
    fn signature_tail(&mut self, q: usize) -> usize {
        let mut q = q;
        if self.t.is_punct(q, b'<') {
            q = self.type_params(q);
            if self.bad {
                return q;
            }
        }
        if !self.t.is_open(q, b'(') {
            return self.fail(q);
        }
        self.params(q);
        q = self.t.after_group(q);
        if self.t.is_punct(q, b':') {
            q = self.ty(q + 1);
        }
        q
    }

    fn try_signature_tail(&mut self, p: usize) -> Option<usize> {
        if let Some(known) = self.memo.get(3, p) {
            return known;
        }
        let quiet = self.quiet;
        let bad = self.bad;
        self.quiet = true;
        self.bad = false;
        let q = self.signature_tail(p);
        let ok = !self.bad && q > p;
        self.quiet = quiet;
        self.bad = bad;
        let found = if ok { Some(q) } else { None };
        self.memo.put(3, p, found);
        found
    }

    /// One member of an object type, from `m`: the token after it.
    fn type_member(&mut self, m: usize, interface: bool) -> usize {
        let mut p = m;
        if (self.t.is_punct(p, b'-') || self.t.is_punct(p, b'+')) && self.t.is_word(p + 1, b"readonly") {
            p += 1;
        }
        // Modifiers, unless the word is itself the name.
        while self.t.is_ident(p) && matches!(self.t.text(p), b"readonly" | b"get" | b"set") {
            let names = match self.t.kind(p + 1) {
                Some(Kind::Ident) | Some(Kind::Str) | Some(Kind::Num) => true,
                Some(Kind::Open) => self.t.byte(p + 1) == b'[',
                _ => false,
            };
            if !names {
                break;
            }
            p += 1;
        }
        // A call or a construct signature.
        let mut sig = p;
        if self.t.is_word(sig, b"new") && (self.t.is_open(sig + 1, b'(') || self.t.is_punct(sig + 1, b'<')) {
            sig += 1;
        }
        if self.t.is_punct(sig, b'<') || self.t.is_open(sig, b'(') {
            return self.signature_tail(sig);
        }
        let name = p;
        let after_name;
        let name_end;
        match self.t.kind(name) {
            Some(Kind::Open) => {
                if self.t.byte(name) != b'[' {
                    return m;
                }
                let inner = name + 1;
                let after = self.t.after_group(name);
                if self.t.is_ident(inner) && self.t.is_punct(inner + 1, b':') {
                    // An index signature: `[key: string]: Value`.
                    self.ty(inner + 2);
                    let mut q = after;
                    if self.t.is_punct(q, b':') {
                        q = self.ty(q + 1);
                    }
                    return q.max(after);
                }
                if self.t.is_ident(inner) && self.t.is_word(inner + 1, b"in") {
                    // A mapped type: `[K in Keys]: Value`.
                    self.type_ref(inner, inner);
                    let e = self.ty(inner + 2);
                    if self.t.is_word(e, b"as") {
                        self.ty(e + 1);
                    }
                    let mut q = after;
                    if (self.t.is_punct(q, b'-') || self.t.is_punct(q, b'+')) && self.t.is_punct(q + 1, b'?') {
                        q += 1;
                    }
                    if self.t.is_punct(q, b'?') {
                        q += 1;
                    }
                    if self.t.is_punct(q, b':') {
                        q = self.ty(q + 1);
                    }
                    return q.max(after);
                }
                after_name = after;
                name_end = self.t.group_end(name);
            }
            Some(Kind::Ident) | Some(Kind::Str) | Some(Kind::Num) => {
                after_name = name + 1;
                name_end = self.t.end(name);
            }
            _ => return m,
        }
        let mut q = after_name;
        if self.t.is_punct(q, b'?') {
            q += 1;
        }
        let start = self.t.start(m);
        let text = self.out.text(self.t.start(name), name_end);
        if self.t.is_punct(q, b'<') || self.t.is_open(q, b'(') {
            // A method signature. Its end is read ahead: the symbol comes first.
            let end_tok = match self.try_signature_tail(q) {
                Some(end_tok) => end_tok,
                None => return self.fail(q),
            };
            if self.quiet {
                return end_tok;
            }
            let doc = self.t.doc_for(self.out, m);
            let end = self.end_before(end_tok);
            let kind = if self.out.in_type() { SymKind::Method } else { SymKind::Function };
            let id = self.add(Decl {
                kind,
                name: text,
                start,
                end,
                sig_start: start,
                sig_end: end,
                doc,
                scope: Some(ScopeKind::Func),
            });
            self.signature_tail(q);
            if id.is_some() {
                self.out.pop_scope();
            }
            return end_tok;
        }
        // A property.
        let typed = self.t.is_punct(q, b':');
        let end_tok = if typed {
            match self.try_type(q + 1) {
                Some(end_tok) => end_tok,
                None => return self.fail(q),
            }
        } else {
            q
        };
        if self.quiet {
            return end_tok;
        }
        if interface {
            let doc = self.t.doc_for(self.out, m);
            let end = self.end_before(end_tok);
            self.add(Decl {
                kind: SymKind::Field,
                name: text,
                start,
                end,
                sig_start: start,
                sig_end: end,
                doc,
                scope: None,
            });
        }
        if typed {
            self.ty(q + 1);
        }
        end_tok
    }

    /// Types separated by commas, from `p`: after `extends` and `implements`.
    fn type_list(&mut self, p: usize) -> usize {
        let mut p = p;
        loop {
            let q = self.ty(p);
            if q <= p {
                return p;
            }
            if self.t.is_punct(q, b',') {
                p = q + 1;
                continue;
            }
            return q;
        }
    }

    fn try_type_list(&mut self, p: usize) -> Option<usize> {
        if let Some(known) = self.memo.get(4, p) {
            return known;
        }
        let quiet = self.quiet;
        let bad = self.bad;
        self.quiet = true;
        self.bad = false;
        let q = self.type_list(p);
        let ok = !self.bad && q > p;
        self.quiet = quiet;
        self.bad = bad;
        let found = if ok { Some(q) } else { None };
        self.memo.put(4, p, found);
        found
    }

    // -----------------------------------------------------------------------
    // Types in expressions
    // -----------------------------------------------------------------------

    /// The token after `?`, `!` and a type annotation that start at `p`.
    pub(crate) fn annotation_end(&mut self, p: usize) -> usize {
        let mut q = p;
        if self.t.is_punct(q, b'?') || self.t.is_punct(q, b'!') {
            q += 1;
        }
        if self.t.is_punct(q, b':') {
            if let Some(after) = self.try_type(q + 1) {
                return after;
            }
        }
        q
    }

    /// A return type may follow the parameters in the group at `params`.
    pub(crate) fn expect_return(&mut self, params: usize) {
        if self.t.is_open(params, b'(') && self.t.is_closed(params) {
            let close = self.t.mate_of(params) as u32;
            self.returns.push(close);
        }
    }

    /// After the name of a function in an expression, at `p`: its type parameters.
    /// Returns its `(`.
    pub(crate) fn function_head(&mut self, p: usize) -> usize {
        let mut p = p;
        if self.t.is_punct(p, b'<') {
            if self.try_type_params(p).is_some() {
                p = self.type_params(p);
            }
        }
        self.expect_return(p);
        p
    }

    /// A `)` closed at `i`. When a return type follows it (`): Type {`, `): Type =>`
    /// or the end of a signature), the type is read: the token to go on from.
    pub(crate) fn return_type(&mut self, i: usize, control: bool) -> Option<usize> {
        let mut declared = false;
        while let Some(last) = self.returns.last().copied() {
            if (last as usize) > i {
                break;
            }
            self.returns.pop();
            if last as usize == i {
                declared = true;
            }
        }
        if !self.t.is_punct(i + 1, b':') {
            return None;
        }
        if !declared {
            // The parameters of an arrow, when a type and `=>` follow.
            if control {
                return None;
            }
            let mut arrow = match self.try_type(i + 2) {
                Some(after) => self.t.is_pair(after, b'=', b'>'),
                None => false,
            };
            if arrow && self.top().ternary > 0 {
                // `c ? (a): T => a : b`, not `c ? (a) : b => b`: the `:` of the
                // conditional must still come.
                let limit = self.top().close as usize;
                let end = self.value_end(i + 2, limit, true);
                arrow = false;
                let mut q = i + 2;
                while q < end {
                    if self.t.is_pair(q, b'=', b'>') {
                        let mut c = q + 2;
                        while c < end {
                            if self.t.is_punct(c, b':') {
                                arrow = true;
                            }
                            c = if self.t.kind(c) == Some(Kind::Open) { self.t.after_group(c) } else { c + 1 };
                        }
                        break;
                    }
                    q = if self.t.kind(q) == Some(Kind::Open) { self.t.after_group(q) } else { q + 1 };
                }
            }
            if !arrow {
                return None;
            }
        }
        self.operator();
        let q = self.ty(i + 2);
        if self.t.is_open(q, b'{') {
            let known = match self.bodies.last() {
                Some(body) => body.0 as usize == q,
                None => false,
            };
            if !known {
                self.bodies.push((q as u32, BodyKind::Function));
            }
        } else if !self.t.is_pair(q, b'=', b'>') {
            // A signature without a body: a line break ends the statement.
            self.top().operand = true;
        }
        Some(q.max(i + 1))
    }

    /// Where a signature without a body ends when its last token stands before `q`:
    /// after its `;`, or after a `//` comment on its last line, which the reference
    /// grammar puts inside it.
    pub(crate) fn signature_end(&self, q: usize) -> u32 {
        if self.t.is_semi(q) {
            return self.t.end(q);
        }
        let end = self.end_before(q);
        match self.trailing(q) {
            Some(comment) => comment,
            None => end,
        }
    }

    /// The `<` at `i` in an expression: the type arguments of a call (`f<T>(x)`,
    /// `new Map<K, V>()`), the type parameters of an arrow, or `<T>value`. `None`
    /// when it compares.
    pub(crate) fn angle(&mut self, i: usize) -> Option<usize> {
        if self.top().operand {
            let after = match self.try_type_args(i) {
                Some(after) => after,
                None => return None,
            };
            let top = self.top();
            let close = top.close as usize;
            let listed = top.kind == FrameKind::Group
                && !top.commas
                && top.tight
                && !top.after_new
                && (top.call || self.t.is_close(close, b']'));
            if listed && self.t.is_open(after, b'(') && self.t.after_group(after) == close {
                // `f(await g<A, B>(x))`: the only argument of a call, or the only entry
                // of an array. The reference grammar reads two comparisons there,
                // `await g < A` and `B > (x)`, and no types.
                let mut c = i + 1;
                while c < after {
                    if self.t.is_punct(c, b',') {
                        return None;
                    }
                    c += 1;
                }
            }
            if self.t.is_open(after, b'(') {
                // After an operator that binds tighter than `<`, the reference grammar
                // takes all of `x + f` for what is called, and that has no name.
                let mut name = String::new();
                let top = self.top();
                if !top.tight || top.after_new {
                    self.call_name(i, &mut name);
                }
                self.type_args(i);
                self.operand();
                // The call took the operator with it: what follows is a plain chain.
                self.top().tight = false;
                self.push_frame(FrameKind::Group, after);
                self.top().call = true;
                if !name.is_empty() {
                    self.first_argument(after, name.as_bytes());
                }
                return Some(after + 1);
            }
            // `f<T>` alone, and `extends Base<T>`.
            let heritage = match self.bodies.last() {
                Some(body) => (body.0 as usize) >= after && body.1 != BodyKind::Statement,
                None => false,
            };
            let ends = match self.t.kind(after) {
                Some(Kind::Semi) | Some(Kind::Close) | None => true,
                Some(Kind::Punct) => self.t.byte(after) == b',',
                Some(Kind::Open) => heritage && self.t.byte(after) == b'{',
                Some(Kind::Ident) => heritage && self.t.text(after) == b"implements",
                _ => false,
            };
            let new = self.top().after_new;
            if !ends && !new {
                return None;
            }
            if new {
                let mut name = String::new();
                self.call_name(i, &mut name);
            }
            self.type_args(i);
            self.operand();
            return Some(after);
        }
        if let Some(params) = self.try_type_params(i) {
            if self.t.is_open(params, b'(') {
                let after = self.t.after_group(params);
                let arrow = self.returns_end(after);
                if self.t.is_pair(arrow, b'=', b'>') {
                    self.type_params(i);
                    self.operator();
                    return Some(params);
                }
            }
        }
        if self.jsx {
            return None;
        }
        let after = match self.try_type_args(i) {
            Some(after) => after,
            None => return None,
        };
        self.type_args(i);
        self.operator();
        Some(after)
    }

    /// A word that TypeScript reads in an expression: `as Type`, `satisfies Type`,
    /// and `implements A, B` before the body of a class.
    pub(crate) fn ts_word(&mut self, i: usize, word: &[u8]) -> Option<usize> {
        if (word == b"as" || word == b"satisfies") && self.top().operand {
            if self.t.is_word(i + 1, b"const") {
                self.operand();
                return Some(i + 2);
            }
            // `x as A.B.C` is `(x as A.B).C` to the reference grammar, except in the
            // first entry of an array, of an object literal or of parentheses, and
            // before `[`. Found by probing; the grammar's reasons are its own.
            let name = i + 1;
            let mut last = name;
            let mut parts = 1;
            if self.t.is_ident(name) {
                while self.t.is_punct(last + 1, b'.') && self.t.is_ident(last + 2) {
                    last += 2;
                    parts += 1;
                }
            }
            let top = self.top();
            let close = top.close as usize;
            let kind = top.kind;
            let first = !top.commas;
            let plain = !top.call && !top.control;
            let holds = match kind {
                FrameKind::Object => true,
                FrameKind::Group => {
                    plain && (self.t.is_close(close, b']') || self.t.is_close(close, b')'))
                }
                _ => false,
            };
            let whole = ((holds && first) || self.t.is_open(last + 1, b'['))
                && !self.t.is_punct(last + 1, b'<');
            if parts >= 3 && !whole {
                self.chain_ref(RefKind::Type, name, last - 2);
                self.operand();
                return Some(last - 1);
            }
            let q = self.ty(i + 1);
            self.operand();
            return Some(q.max(i + 1));
        }
        if word == b"implements" {
            let pending = match self.bodies.last() {
                Some(body) => (body.0 as usize) > i && body.1 != BodyKind::Statement,
                None => false,
            };
            if pending {
                let q = self.type_list(i + 1);
                self.operator();
                return Some(q.max(i + 1));
            }
        }
        None
    }

    // -----------------------------------------------------------------------
    // Declarations
    // -----------------------------------------------------------------------

    /// A TypeScript declaration at the start of a statement, `i`; `first` is where
    /// its span starts. `None` when the statement is none.
    pub(crate) fn ts_statement(&mut self, i: usize, first: usize) -> Option<usize> {
        let word = self.t.text(i);
        let next = i + 1;
        let follows = self.t.is_ident(next) && !self.t.nl(next);
        if word == b"declare" && follows {
            let after = self.t.text(next);
            if after == b"global" && self.t.is_open(next + 1, b'{') {
                self.operator();
                self.bodies.push((next as u32 + 1, BodyKind::Statement));
                return Some(next + 1);
            }
            let declares = matches!(
                after,
                b"function"
                    | b"class"
                    | b"abstract"
                    | b"interface"
                    | b"type"
                    | b"enum"
                    | b"const"
                    | b"let"
                    | b"var"
                    | b"namespace"
                    | b"module"
                    | b"async"
            );
            if declares {
                // The declaration spans from `declare`, not from an `export` before.
                return self.statement(next, i);
            }
            return None;
        }
        if word == b"abstract" && follows && self.t.text(next) == b"class" && self.t.is_ident(next + 1) {
            self.operator();
            return Some(self.class(next, first, false));
        }
        if word == b"interface" && follows {
            return self.interface(i, first);
        }
        if word == b"type" && follows && (self.t.is_punct(next + 1, b'=') || self.t.is_punct(next + 1, b'<')) {
            return self.alias(i, first);
        }
        if word == b"enum" && follows && self.t.is_open(next + 1, b'{') {
            return self.enumeration(next, first);
        }
        if word == b"const" && follows && self.t.text(next) == b"enum" {
            if self.t.is_ident(next + 1) && self.t.is_open(next + 2, b'{') {
                return self.enumeration(next + 1, first);
            }
        }
        if word == b"namespace" || word == b"module" {
            return self.namespace(i, first);
        }
        None
    }

    /// `interface Name<T> extends A, B { .. }` from its keyword at `i`.
    fn interface(&mut self, i: usize, first: usize) -> Option<usize> {
        let name = i + 1;
        let mut p = name + 1;
        if self.t.is_punct(p, b'<') {
            p = match self.try_type_params(p) {
                Some(after) => after,
                None => return None,
            };
        }
        let heritage = p;
        if self.t.is_word(p, b"extends") {
            p = match self.try_type_list(p + 1) {
                Some(after) => after,
                None => return None,
            };
        }
        if !self.t.is_open(p, b'{') {
            return None;
        }
        let body = p;
        self.operator();
        let start = self.t.start(first);
        let id = self.add(Decl {
            kind: SymKind::Interface,
            name: self.t.text(name),
            start,
            end: self.t.group_end(body),
            sig_start: start,
            sig_end: self.t.start(body),
            doc: None,
            scope: Some(ScopeKind::Type),
        });
        if heritage > name + 1 {
            self.type_params(name + 1);
        }
        if self.t.is_word(heritage, b"extends") {
            self.type_list(heritage + 1);
        }
        self.object_type(body, true);
        if id.is_some() {
            self.out.pop_scope();
        }
        self.top().at_start = true;
        self.drop_carry();
        Some(self.t.after_group(body))
    }

    /// `type Name<T> = ..` from its keyword at `i`.
    fn alias(&mut self, i: usize, first: usize) -> Option<usize> {
        let name = i + 1;
        let mut p = name + 1;
        if self.t.is_punct(p, b'<') {
            p = match self.try_type_params(p) {
                Some(after) => after,
                None => return None,
            };
        }
        if !self.t.is_punct(p, b'=') {
            return None;
        }
        let limit = self.top().close as usize;
        let q = match self.try_type(p + 1) {
            Some(after) => after,
            // Something this reader does not know: to the end of the statement.
            None => self.value_end(p + 1, limit, false),
        };
        self.operator();
        let start = self.t.start(first);
        let end = self.signature_end(q);
        self.add(Decl {
            kind: SymKind::Type,
            name: self.t.text(name),
            start,
            end,
            sig_start: start,
            sig_end: end,
            doc: None,
            scope: None,
        });
        if p > name + 1 {
            self.type_params(name + 1);
        }
        self.ty(p + 1);
        self.top().at_start = true;
        self.drop_carry();
        Some(q.max(p + 1))
    }

    /// `enum Name { .. }` from its name at `name`.
    fn enumeration(&mut self, name: usize, first: usize) -> Option<usize> {
        let body = name + 1;
        self.operator();
        let start = self.t.start(first);
        let id = self.add(Decl {
            kind: SymKind::Enum,
            name: self.t.text(name),
            start,
            end: self.t.group_end(body),
            sig_start: start,
            sig_end: self.t.start(body),
            doc: None,
            scope: Some(ScopeKind::Type),
        });
        if id.is_some() {
            let until = self.t.after_group(body);
            self.end_scopes_at(until, 1);
        }
        self.bodies.push((body as u32, BodyKind::Enum));
        Some(body)
    }

    /// A member of an enum at `i`: a constant, named as written.
    pub(crate) fn enum_member(&mut self, i: usize) -> usize {
        let limit = self.top().close as usize;
        let q = self.value_end(i, limit, true);
        let doc = self.t.doc_for(self.out, i);
        let start = self.t.start(i);
        let end = self.end_before(q.max(i + 1));
        self.operator();
        self.add(Decl {
            kind: SymKind::Const,
            name: self.t.text(i),
            start,
            end,
            sig_start: start,
            sig_end: end,
            doc,
            scope: None,
        });
        self.top().operand = true;
        if self.t.kind(i) == Some(Kind::Str) { self.after_string(i) } else { i + 1 }
    }

    /// `namespace A.B { .. }`, `module A { .. }` and `module "name" { .. }` from the
    /// keyword at `i`.
    fn namespace(&mut self, i: usize, first: usize) -> Option<usize> {
        let start_tok = i + 1;
        if self.t.nl(start_tok) {
            return None;
        }
        let quoted = self.t.kind(start_tok) == Some(Kind::Str);
        let mut end_tok = start_tok;
        let after;
        if quoted {
            after = self.after_string(start_tok);
        } else if self.t.is_ident(start_tok) {
            while self.t.is_punct(end_tok + 1, b'.') && self.t.is_ident(end_tok + 2) {
                end_tok += 2;
            }
            after = end_tok + 1;
        } else {
            return None;
        }
        let body = self.t.is_open(after, b'{');
        if !body && !(quoted && first != i) {
            // Without a body only `declare module "name"` declares.
            return None;
        }
        let mut name = String::new();
        let written = self.out.text(self.t.start(start_tok), self.t.end(end_tok));
        if quoted {
            let closed = written.len() >= 2 && written.first() == written.last();
            if !closed {
                // A string that never ends names nothing.
                return None;
            }
            push_compact(&mut name, sub(written, 1, written.len() - 1));
        } else {
            push_compact(&mut name, written);
        }
        self.operator();
        let start = self.t.start(first);
        if !body {
            let end = self.t.end(end_tok);
            let id = self.add(Decl {
                kind: SymKind::Module,
                name: name.as_bytes(),
                start,
                end,
                sig_start: start,
                sig_end: end,
                doc: None,
                scope: Some(ScopeKind::Module),
            });
            if id.is_some() {
                self.out.pop_scope();
            }
            return Some(after);
        }
        let end = self.declaration_end(after);
        let id = self.add(Decl {
            kind: SymKind::Module,
            name: name.as_bytes(),
            start,
            end,
            sig_start: start,
            sig_end: self.t.start(after),
            doc: None,
            scope: Some(ScopeKind::Module),
        });
        if id.is_some() {
            let until = self.t.after_group(after);
            self.end_scopes_at(until, 1);
        }
        self.bodies.push((after as u32, BodyKind::Statement));
        Some(after)
    }

    /// The `{` of the body of a class whose name ends before `p`: after its type
    /// parameters, its superclass and what it implements.
    pub(crate) fn class_body(&mut self, p: usize, limit: usize) -> Option<usize> {
        let mut q = p;
        if self.t.is_punct(q, b'<') {
            q = match self.try_type_params(q) {
                Some(after) => after,
                None => return None,
            };
        }
        if self.t.is_word(q, b"extends") {
            // An expression: to `implements` or the first `{` outside its brackets.
            q += 1;
            loop {
                if q >= limit || self.t.is_semi(q) {
                    return None;
                }
                if self.t.is_word(q, b"implements") || self.t.is_open(q, b'{') {
                    break;
                }
                if self.t.kind(q) == Some(Kind::Open) {
                    let after = self.t.after_group(q);
                    q = if after > q { after } else { q + 1 };
                    continue;
                }
                if self.t.is_punct(q, b'<') {
                    if let Some(after) = self.try_type_args(q) {
                        q = after;
                        continue;
                    }
                }
                q += 1;
            }
        }
        if self.t.is_word(q, b"implements") {
            q = match self.try_type_list(q + 1) {
                Some(after) => after,
                None => return None,
            };
        }
        if q < limit && self.t.is_open(q, b'{') { Some(q) } else { None }
    }

    /// What stands between the name of a class and its body, from `p`: type
    /// parameters, the superclass (a type reference when it is a name, else an
    /// expression for the loop to read) and the interfaces.
    pub(crate) fn ts_heritage(&mut self, p: usize, body: usize) -> usize {
        let mut p = p;
        if self.t.is_punct(p, b'<') {
            p = self.type_params(p);
        }
        if self.t.is_word(p, b"extends") {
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
            let named = parts >= 1
                && (end + 1 == body
                    || self.t.is_punct(end + 1, b'<')
                    || self.t.is_word(end + 1, b"implements"));
            if !named {
                return start.min(body);
            }
            if parts <= 4 {
                self.chain_ref(RefKind::Type, start, end);
            }
            p = end + 1;
            if self.t.is_punct(p, b'<') {
                p = self.type_args(p);
            }
        }
        if self.t.is_word(p, b"implements") {
            p = self.type_list(p + 1);
        }
        p.min(body)
    }
}

/// In [`Memo`]: a reading that failed.
const NONE: u32 = u32::MAX;

/// What the speculative readers found, by reader and token, so that a type nested in
/// types is not read once more for every level around it: without this, a reader that
/// tries one reading and then takes another doubles the work at each level.
///
/// An open-addressed table; the standard library's map is not in Rattle.
pub(crate) struct Memo {
    /// `token * 8 + reader + 1`; zero for a free slot.
    keys: Vec<u64>,
    /// The token after what was read, or `NONE` for a reading that failed.
    vals: Vec<u32>,
    used: usize,
}

impl Memo {
    pub(crate) fn new() -> Memo {
        Memo { keys: Vec::new(), vals: Vec::new(), used: 0 }
    }

    /// Never zero. A token index is far below 2^32, so nothing here overflows.
    fn key(kind: u64, p: usize) -> u64 {
        ((p as u64) & 0xffff_ffff) * 8 + (kind & 7) + 1
    }

    fn slot(keys: &[u64], key: u64) -> usize {
        let len = keys.len();
        if len == 0 {
            return 0;
        }
        let mut at = (key.wrapping_mul(0x9e37_79b9_7f4a_7c15) >> 32) as usize % len;
        let mut seen = 0;
        while seen < len {
            match keys.get(at) {
                Some(found) => {
                    if *found == key || *found == 0 {
                        return at;
                    }
                }
                None => return at,
            }
            at += 1;
            if at == len {
                at = 0;
            }
            seen += 1;
        }
        at
    }

    /// `Some(result)` when reader `kind` was tried at token `p` before.
    pub(crate) fn get(&self, kind: u64, p: usize) -> Option<Option<usize>> {
        let key = Memo::key(kind, p);
        let at = Memo::slot(&self.keys, key);
        if self.keys.get(at).copied() != Some(key) {
            return None;
        }
        match self.vals.get(at).copied() {
            None => Some(None),
            Some(q) => {
                if q == NONE {
                    Some(None)
                } else {
                    Some(Some(q as usize))
                }
            }
        }
    }

    pub(crate) fn put(&mut self, kind: u64, p: usize, found: Option<usize>) {
        let key = Memo::key(kind, p);
        if self.used >= self.keys.len() / 2 {
            self.grow();
        }
        let val = match found {
            Some(q) => {
                if q >= NONE as usize {
                    return;
                }
                q as u32
            }
            None => NONE,
        };
        let at = Memo::slot(&self.keys, key);
        if at >= self.keys.len() {
            return;
        }
        if self.keys[at] == 0 {
            self.used += 1;
        }
        self.keys[at] = key;
        self.vals[at] = val;
    }

    fn grow(&mut self) {
        let size = if self.keys.len() < 64 { 64 } else { self.keys.len() * 2 };
        let mut keys: Vec<u64> = Vec::new();
        let mut vals: Vec<u32> = Vec::new();
        while keys.len() < size {
            keys.push(0);
            vals.push(NONE);
        }
        let mut i = 0;
        while i < self.keys.len() {
            let key = self.keys[i];
            if key != 0 {
                let at = Memo::slot(&keys, key);
                if at < size {
                    keys[at] = key;
                    vals[at] = self.vals[i];
                }
            }
            i += 1;
        }
        self.keys = keys;
        self.vals = vals;
    }
}
