//! Python statements and expressions: assignments, imports, calls, annotations,
//! decorators and strings.
//!
//! Expressions are read flat, token by token: a `(` after a name is a call whatever
//! brackets it stands in, so nesting costs no stack. The one recursion is into the
//! replacement fields of an f-string, and it is counted.

use crate::model::{RefKind, SymKind};
use crate::out::{Decl, Handler, MAX_NAME_BYTES};
use crate::py_lex::Kind;
use crate::py_scan::{is_keyword, Py};
use crate::route::{http_method, is_client_call, is_grpc_method, normalize_route};
use crate::text::{at, push_bytes, push_compact, string_literal};

/// F-strings inside the fields of f-strings are read this deep.
const MAX_FSTRING_DEPTH: u32 = 4;

impl<'o, 'a> Py<'o, 'a> {
    /// One simple statement, tokens `from..to`.
    pub fn statement(&mut self, from: usize, to: usize) {
        if self.is_word(from, b"import") {
            self.import(from, to);
            return;
        }
        if self.is_word(from, b"from") && self.find_word_flat(from + 1, to, b"import") < to {
            self.import_from(from, to);
            return;
        }
        if self.is_word(from, b"type")
            && self.is_name(from + 1)
            && (self.is_op(from + 2, b"=") || self.is_open(from + 2, b'['))
        {
            self.type_refs(from + 1, to);
            return;
        }
        let eq = self.find_op(from, to, b"=");
        if self.is_word(from, b"type")
            && self.is_open(from + 1, b'(')
            && eq < to
            && self.find_op(eq + 1, to, b"=") == to
            && self.find_op(from, to, b",") == to
            && self.find_op(from, eq, b":") == eq
        {
            // `type(x).name = value`: an assignment to an attribute of a class, which
            // the reference's grammar reads as a `type` statement, so that both sides
            // are types. The reference is wrong about the meaning; its rows are kept.
            self.type_refs(from + 1, eq);
            self.type_refs(eq + 1, to);
            return;
        }
        // An annotation: `target: type`, with or without a value.
        let mut colon = self.find_op(from, eq, b":");
        if colon < eq {
            let mut p = from;
            while p < colon {
                if self.is_name(p) && is_keyword(self.text(p)) {
                    colon = eq;
                }
                p += 1;
            }
        }
        let annotated = colon < eq;
        let target_end = if annotated { colon } else { eq };
        if target_end == from + 1
            && target_end < to
            && self.is_ident(from)
            && !self.out.in_func()
        {
            let name = self.text(from);
            let kind = if self.out.in_type() {
                SymKind::Field
            } else if is_constant_name(name) {
                SymKind::Const
            } else {
                SymKind::Var
            };
            let start = self.start(from);
            let end = self.end(to.saturating_sub(1));
            self.out.add_sym(Decl {
                kind,
                name,
                start,
                end,
                sig_start: start,
                sig_end: end,
                doc: None,
                scope: None,
            });
        }
        if annotated {
            self.expression(from, colon);
            self.type_refs(colon + 1, eq);
            if eq < to {
                self.expression(eq + 1, to);
            }
        } else {
            self.expression(from, to);
        }
    }

    /// The first `word` in `from..to`, in brackets or not; `to` when there is none.
    fn find_word_flat(&self, from: usize, to: usize, word: &[u8]) -> usize {
        let mut p = from;
        while p < to {
            if self.is_word(p, word) {
                return p;
            }
            p += 1;
        }
        to
    }

    /// `import a, b.c as d`: one reference per name.
    fn import(&mut self, from: usize, to: usize) {
        self.import_names(from + 1, to, &[]);
    }

    /// `from a.b import c, d as e` and `from a import *`.
    fn import_from(&mut self, from: usize, to: usize) {
        let import = self.find_word_flat(from + 1, to, b"import");
        let mut module = String::new();
        if import > from + 1 {
            push_compact(
                &mut module,
                self.out.text(self.start(from + 1), self.end(import - 1)),
            );
        }
        if module.as_bytes() == b"__future__" {
            return;
        }
        let mut first = import + 1;
        let mut last = to;
        if self.is_open(first, b'(') {
            last = self.close_of(first, to);
            first += 1;
        }
        if self.is_op(first, b"*") {
            if module.is_empty() {
                return;
            }
            if !module.as_bytes().ends_with(b".") {
                module.push_str(".");
            }
            module.push_str("*");
            self.out.add_ref(
                RefKind::Import,
                module.as_bytes(),
                self.start(from),
                self.end(first),
            );
            return;
        }
        self.import_names(first, last, module.as_bytes());
    }

    /// The names of an import, tokens `from..to`, separated by commas. `module` is the
    /// `from` part, empty for a plain `import`.
    fn import_names(&mut self, from: usize, to: usize, module: &[u8]) {
        let mut p = from;
        while p < to {
            if !self.is_name(p) {
                p += 1;
                continue;
            }
            // A dotted name.
            let first = p;
            let mut last = p;
            while self.is_op(last + 1, b".") && self.is_name(last + 2) && last + 2 < to {
                last += 2;
            }
            let mut full = String::new();
            push_bytes(&mut full, module);
            if !module.is_empty() && !module.ends_with(b".") {
                full.push_str(".");
            }
            push_compact(&mut full, self.out.text(self.start(first), self.end(last)));
            let mut end = last;
            if self.is_word(last + 1, b"as") && self.is_name(last + 2) && last + 2 < to {
                full.push_str(" as ");
                push_bytes(&mut full, self.text(last + 2));
                end = last + 2;
            }
            self.out.add_ref(
                RefKind::Import,
                full.as_bytes(),
                self.start(first),
                self.end(end),
            );
            // On to the comma.
            p = end + 1;
            while p < to && !self.is_op(p, b",") {
                p += 1;
            }
        }
    }

    /// The calls and strings of an expression, tokens `from..to`.
    pub fn expression(&mut self, from: usize, to: usize) {
        let mut p = from;
        while p < to && p < self.n() {
            match self.kind(p) {
                Some(Kind::Str) => self.string(p),
                Some(Kind::Open) => {
                    if p > from && self.is_open(p, b'(') {
                        self.call(p, from);
                    }
                }
                _ => {}
            }
            p += 1;
        }
    }

    /// The `(` at `open` follows something: a call when that is a name. The reference
    /// is the name; `a.b.c` for attributes of a name, up to four parts; `.name` for a
    /// method of anything else.
    fn call(&mut self, open: usize, from: usize) {
        let last = open - 1;
        if !self.is_ident(last) {
            return;
        }
        let mut first = last;
        let mut parts = 1;
        let mut dotted = true;
        while parts <= 4 {
            if first > from && self.is_op(first - 1, b".") {
                if first >= from + 2 && self.is_ident(first - 2) {
                    first -= 2;
                    parts += 1;
                    continue;
                }
                dotted = false;
            }
            break;
        }
        if dotted && parts <= 4 && self.splat_first(first, from) {
            // `[*x.f()]`: the reference's grammar reads `*x` first, as a pattern, so
            // what is called is not a name.
            if parts == 1 {
                return;
            }
            dotted = false;
        }
        let mut name = String::new();
        let start;
        if dotted && parts <= 4 {
            start = self.start(first);
            push_compact(&mut name, self.out.text(start, self.end(last)));
        } else {
            start = self.start(last);
            name.push_str(".");
            push_bytes(&mut name, self.text(last));
        }
        self.out
            .add_ref(RefKind::Call, name.as_bytes(), start, self.end(last));
        // A string as the first argument may be the URL of an HTTP client call.
        let close = self.close_of(open, self.n());
        if let Some(end) = self.string_argument(open + 1, close) {
            if let Some(literal) = string_literal(self.text(open + 1)) {
                if is_client_call(name.as_bytes(), literal.as_bytes()) {
                    self.out.add_ref(
                        RefKind::ClientUrl,
                        literal.as_bytes(),
                        self.start(open + 1),
                        self.end(end),
                    );
                }
            }
        }
    }

    /// True when the name at `first` follows a `*` that the reference's grammar takes
    /// with the name alone: the `*` opens a `[...]` or `{...}` that holds no comma, or
    /// stands first after `=`, `in`, `return` or `yield`.
    fn splat_first(&self, first: usize, from: usize) -> bool {
        if first < from + 2 || !self.is_op(first - 1, b"*") {
            return false;
        }
        let before = first - 2;
        if self.is_open(before, b'[') || self.is_open(before, b'{') {
            let close = self.close_of(before, self.n());
            return self.find_op(before + 1, close, b",") == close;
        }
        self.is_op(before, b"=")
            || self.is_word(before, b"in")
            || self.is_word(before, b"return")
            || self.is_word(before, b"yield")
    }

    /// When the argument that starts at `first` is a string and nothing else (one, or
    /// several side by side): its last token.
    fn string_argument(&self, first: usize, close: usize) -> Option<usize> {
        if self.kind(first) != Some(Kind::Str) || first >= close {
            return None;
        }
        let mut last = first;
        while self.kind(last + 1) == Some(Kind::Str) && last + 1 < close {
            last += 1;
        }
        if last + 1 == close || self.is_op(last + 1, b",") {
            Some(last)
        } else {
            None
        }
    }

    /// A string: a full gRPC method name is a client call wherever it stands, and the
    /// replacement fields of an f-string are code.
    fn string(&mut self, i: usize) {
        let text = self.text(i);
        if text.len() >= 8 && text.len() <= MAX_NAME_BYTES {
            if let Some(literal) = string_literal(text) {
                if is_grpc_method(literal.as_bytes()) {
                    self.out.add_ref(
                        RefKind::ClientUrl,
                        literal.as_bytes(),
                        self.start(i),
                        self.end(i),
                    );
                }
            }
        }
        let mut prefix = 0;
        let mut formatted = false;
        while prefix < text.len() && text[prefix] != b'"' && text[prefix] != b'\'' {
            if matches!(text[prefix], b'f' | b'F' | b't' | b'T') {
                formatted = true;
            }
            prefix += 1;
        }
        if formatted && self.fstring_depth < MAX_FSTRING_DEPTH {
            let quote = at(text, prefix);
            let triple = at(text, prefix + 1) == quote && at(text, prefix + 2) == quote;
            let quotes = if triple { 3 } else { 1 };
            let start = self.start(i) as usize + prefix + quotes;
            let end = (self.end(i) as usize).saturating_sub(quotes);
            if start < end {
                self.fields(start, end);
            }
        }
    }

    /// The replacement fields of an f-string whose content is `src[from..to]`.
    fn fields(&mut self, from: usize, to: usize) {
        let src = self.src;
        let mut i = from;
        while i < to {
            if at(src, i) != b'{' {
                i += 1;
                continue;
            }
            if at(src, i + 1) == b'{' {
                i += 2;
                continue;
            }
            let start = i + 1;
            let mut depth: u32 = 0;
            let mut end = to;
            let mut k = start;
            while k < to {
                let c = at(src, k);
                if c == b'"' || c == b'\'' {
                    // A string in the field: on to its other quote.
                    k += 1;
                    while k < to && at(src, k) != c {
                        k += 1;
                    }
                } else if matches!(c, b'(' | b'[' | b'{') {
                    depth += 1;
                } else if matches!(c, b')' | b']' | b'}') {
                    if depth == 0 {
                        break;
                    }
                    depth -= 1;
                } else if depth == 0 && (c == b':' || (c == b'!' && at(src, k + 1) != b'=')) {
                    // A conversion or a format, which may hold fields of its own.
                    break;
                }
                k += 1;
            }
            if k < end {
                end = k;
            }
            if end > start {
                let mut inner = self.nested(start, end);
                let count = inner.n();
                inner.expression(0, count);
            }
            i = end + 1;
        }
    }

    /// Every name in a type annotation is a type reference. An attribute is one
    /// reference with the text of all that stands before it: `a.b.C`, and also
    /// `f(x).name` and `(x).name`. Strings are not read.
    pub fn type_refs(&mut self, from: usize, to: usize) {
        let mut p = from;
        while p < to && p < self.n() {
            let open = self.kind(p) == Some(Kind::Open);
            if !open && !self.is_ident(p) {
                p += 1;
                continue;
            }
            if p > from {
                if self.is_op(p - 1, b".") {
                    // An attribute of something that is not a name.
                    p += 1;
                    continue;
                }
                if open && (self.is_ident(p - 1) || self.kind(p - 1) == Some(Kind::Close)) {
                    // The arguments or the subscript of what was read: no attribute
                    // follows them.
                    p += 1;
                    continue;
                }
            }
            // What follows: `.name`, `(..)` and `[..]`, up to the last `.name`.
            let mut q = if open { self.close_of(p, to) } else { p };
            let mut last = to;
            while q < to {
                if self.is_op(q + 1, b".") && self.is_ident(q + 2) && q + 2 < to {
                    q += 2;
                    last = q;
                } else if q + 1 < to
                    && self.kind(q + 1) == Some(Kind::Open)
                    && (self.is_open(q + 1, b'(') || self.is_open(q + 1, b'['))
                {
                    q = self.close_of(q + 1, to);
                } else {
                    break;
                }
            }
            if last < to {
                let mut name = String::new();
                push_compact(&mut name, self.out.text(self.start(p), self.end(last)));
                self.out
                    .add_ref(RefKind::Type, name.as_bytes(), self.start(p), self.end(last));
                p = last + 1;
                continue;
            }
            if !open {
                self.out
                    .add_ref(RefKind::Type, self.text(p), self.start(p), self.end(p));
            }
            p += 1;
        }
    }

    /// The parameters of a `def`, between `open` and `close`: annotations are types,
    /// defaults are expressions.
    pub fn parameters(&mut self, open: usize, close: usize) {
        let mut p = open + 1;
        while p < close {
            let comma = self.find_op(p, close, b",");
            let eq = self.find_op(p, comma, b"=");
            let colon = self.find_op(p, eq, b":");
            if colon < eq {
                self.type_refs(colon + 1, eq);
            }
            if eq < comma {
                self.expression(eq + 1, comma);
            }
            p = comma + 1;
        }
    }

    /// The bases of a class, between `open` and `close`: a name or `a.b.Name` is a
    /// type; anything else is an expression.
    pub fn bases(&mut self, open: usize, close: usize) {
        let mut p = open + 1;
        while p < close {
            let comma = self.find_op(p, close, b",");
            let mut dotted = self.is_ident(p);
            let mut q = p + 1;
            while dotted && q < comma {
                if self.is_op(q, b".") && self.is_ident(q + 1) && q + 1 < comma {
                    q += 2;
                } else {
                    dotted = false;
                }
            }
            if dotted {
                self.type_refs(p, comma);
            } else {
                self.expression(p, comma);
            }
            p = comma + 1;
        }
    }

    /// Flask and FastAPI: `@app.route("/x", methods=["GET"])`, `@router.get("/x")`.
    /// The decorator's expression is tokens `from..to`.
    pub fn route_decorator(&mut self, from: usize, to: usize) {
        if to < from + 4 || self.kind(to - 1) != Some(Kind::Close) {
            return;
        }
        let open = match self.mate.get(to - 1) {
            Some(m) if (*m as usize) > from && (*m as usize) < to - 1 => *m as usize,
            _ => return,
        };
        if !self.is_open(open, b'(') || !self.is_name(open - 1) || !self.is_op(open - 2, b".") {
            return;
        }
        let verb = self.text(open - 1);
        let Some(last) = self.string_argument(open + 1, to - 1) else {
            return;
        };
        let Some(path) = string_literal(self.text(open + 1)) else {
            return;
        };
        if path.as_bytes().first() != Some(&b'/') {
            return;
        }
        if http_method(verb).is_none() && verb != b"route" && verb != b"api_route" {
            return;
        }
        if normalize_route(path.as_bytes()).is_none() || path.len() > MAX_NAME_BYTES {
            return;
        }
        self.out.add_ref(
            RefKind::Route,
            path.as_bytes(),
            self.start(open + 1),
            self.end(last),
        );
        let start = self.start(open + 1);
        if let Some(method) = http_method(verb) {
            self.out.add_route(path.as_bytes(), Some(method), start, Handler::Next);
            return;
        }
        // `methods=[...]`; Flask's default is GET.
        let close = to - 1;
        let mut methods: Vec<&'static str> = Vec::new();
        let mut p = open + 1;
        while p < close {
            let end = self.argument_end(p, close);
            if end > p + 2 && self.is_name(p) && self.text(p) == b"methods" && self.is_op(p + 1, b"=") {
                self.methods_in(p + 2, end, &mut methods);
            }
            p = end + 1;
        }
        if methods.is_empty() {
            methods.push("GET");
        }
        for method in methods {
            self.out.add_route(path.as_bytes(), Some(method), start, Handler::Next);
        }
    }

    /// The end of the argument that starts at `p` in a group that closes at `close`.
    fn argument_end(&self, p: usize, close: usize) -> usize {
        let mut q = p;
        while q < close && !self.is_op(q, b",") {
            q = if self.kind(q) == Some(Kind::Open) { self.close_of(q, close) + 1 } else { q + 1 };
        }
        if q > close { close } else { q }
    }

    /// The methods a `methods=` value lists (tokens `p..end`): the strings that are
    /// items of a list, tuple or set, each an HTTP method.
    fn methods_in(&self, p: usize, end: usize, out: &mut Vec<&'static str>) {
        if self.kind(p) != Some(Kind::Open) || end == 0 || self.close_of(p, end) != end - 1 {
            return;
        }
        let close = end - 1;
        let mut q = p + 1;
        while q < close {
            let item_end = self.argument_end(q, close);
            if item_end == q + 1 && self.kind(q) == Some(Kind::Str) {
                if let Some(text) = string_literal(self.text(q)) {
                    if let Some(method) = http_method(text.as_bytes()) {
                        out.push(method);
                    }
                }
            }
            q = item_end + 1;
        }
    }
}

/// All capitals, digits and underscores, with at least one capital.
fn is_constant_name(name: &[u8]) -> bool {
    let mut any = false;
    for byte in name {
        if byte.is_ascii_uppercase() {
            any = true;
        } else if !byte.is_ascii_digit() && *byte != b'_' {
            return false;
        }
    }
    any
}
