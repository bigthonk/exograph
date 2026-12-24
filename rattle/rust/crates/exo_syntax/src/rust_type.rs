//! Rust paths, types and patterns, read ahead from where they start.
//!
//! Each function takes the token it starts at and returns the token after what it
//! read; it never goes back, and it stops at the first token that cannot belong, so a
//! caller always knows how far it got. Nesting is followed by recursion, limited by
//! [`MAX_DEPTH`]: a deeper group is skipped whole.
//!
//! What becomes a reference follows the reference's rules for tree-sitter's nodes: a
//! type name is a `type` reference unless it is a primitive, `Self`, or the name being
//! declared; a path of several segments in a type is one reference, and generic
//! arguments in the middle of such a path are not read.

use crate::model::RefKind;
use crate::rust_lex::Kind;
use crate::rust_scan::{MAX_DEPTH, Rs, is_primitive};
use crate::text::push_bytes;

/// A path read in an expression or a pattern.
pub(crate) struct ExprPath {
    /// The token after the path, turbofish included.
    pub after: usize,
    /// The token of the last segment.
    pub last: usize,
    pub segments: u32,
    /// It starts with `::`.
    pub leading: bool,
    /// The segments joined with `::`, without generic arguments.
    pub name: String,
    /// One segment that is `self` or a name, with no generic arguments.
    pub simple: bool,
    /// Generic arguments were written in it.
    pub generics: bool,
}

impl<'o, 'a> Rs<'o, 'a> {
    fn type_ref(&mut self, name: &[u8], first: usize, last: usize) {
        self.out
            .add_ref(RefKind::Type, name, self.start(first), self.end(last));
    }

    /// Drops the references added since `mark`: generic arguments that turned out to
    /// stand in the middle of a type path.
    pub fn forget_refs(&mut self, mark: usize) {
        while self.out.refs.len() > mark {
            self.out.refs.pop();
        }
    }

    /// The token after the angle brackets that open at `i`, without reading them.
    pub fn skip_angles(&self, i: usize) -> usize {
        let mut depth: u32 = 0;
        let mut p = i;
        while p < self.n() {
            match self.kind(p) {
                Some(Kind::Open) => {
                    p = self.after_group(p);
                    continue;
                }
                Some(Kind::Close) => return p,
                Some(Kind::Punct) => {
                    let byte = self.byte(p);
                    if byte == b'<' {
                        depth += 1;
                    } else if byte == b';' {
                        return p;
                    } else if self.is_angle_close(p) {
                        depth = depth.saturating_sub(1);
                        if depth == 0 {
                            return p + 1;
                        }
                    }
                }
                _ => {}
            }
            p += 1;
        }
        p
    }

    /// A path in an expression or pattern, from token `i`: `a::b`, `Vec::<u8>::new`,
    /// `f::<T>`. Generic arguments are read for their type references.
    pub fn expr_path(&mut self, i: usize) -> ExprPath {
        let mut path = ExprPath {
            after: i,
            last: i,
            segments: 0,
            leading: false,
            name: String::new(),
            simple: false,
            generics: false,
        };
        let mut p = i;
        if self.is_path_sep(p) {
            path.leading = true;
            p += 2;
        }
        let mut generics = false;
        loop {
            if !self.is_seg(p) {
                break;
            }
            if path.segments > 0 {
                path.name.push_str("::");
            }
            push_bytes(&mut path.name, self.text(p));
            path.last = p;
            path.segments += 1;
            p += 1;
            path.after = p;
            if !self.is_path_sep(p) {
                break;
            }
            if self.is_punct(p + 2, b'<') {
                generics = true;
                let first_only = path.segments == 1 && !path.leading;
                let after = self.generic_args(p + 2, 0);
                path.after = after;
                if self.is_path_sep(after) && self.is_seg(after + 2) {
                    // `Vec::<u8>::new`: the name before the arguments is a type.
                    if first_only && self.text(path.last) != b"Self" {
                        self.type_ref(self.text(path.last), path.last, path.last);
                    }
                    p = after + 2;
                    continue;
                }
                break;
            }
            if self.is_seg(p + 2) {
                p += 2;
                continue;
            }
            break;
        }
        if path.after <= i {
            path.after = i + 1;
        }
        path.generics = generics;
        let word = self.text(path.last);
        path.simple = path.segments == 1
            && !path.leading
            && !generics
            && word != b"crate"
            && word != b"super";
        path
    }

    /// Generic arguments, from the `<` at `i`: the token after the `>`.
    pub fn generic_args(&mut self, i: usize, depth: u32) -> usize {
        if depth > MAX_DEPTH {
            return self.skip_angles(i);
        }
        let mut p = i + 1;
        loop {
            if p >= self.n() {
                return p;
            }
            if self.is_angle_close(p) {
                return p + 1;
            }
            match self.kind(p) {
                Some(Kind::Close) => return p,
                Some(Kind::Open) if self.byte(p) == b'{' => {
                    // A constant argument.
                    let after = self.after_group(p);
                    self.simple_calls(p + 1, after);
                    p = after;
                    continue;
                }
                Some(Kind::Lifetime) | Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) => {
                    p += 1;
                    continue;
                }
                _ => {}
            }
            if self.is_punct(p, b'-') {
                // The reference's grammar has no negative number here.
                self.out.partial = true;
                p += 1;
                continue;
            }
            if self.is_punct(p, b',') {
                p += 1;
                continue;
            }
            if self.is_punct(p, b';') || self.is_assign(p) {
                return p;
            }
            // `Item = T` names an associated type, which is not a reference; the
            // reference's grammar reads the one of `Item: Bound` as a type.
            if self.is_ident(p) && (self.is_assign(p + 1) || self.is_colon(p + 1)) {
                if self.is_colon(p + 1) {
                    self.type_ref(self.text(p), p, p);
                }
                p = self.type_at(p + 2, depth + 1, true);
                continue;
            }
            if self.is_ident(p) && self.is_punct(p + 1, b'<') {
                // `Item<'a> = T`, `Array<T> = [T; N]`: an associated type with
                // arguments of its own.
                let after = self.skip_angles(p + 1);
                if self.is_assign(after) {
                    self.generic_args(p + 1, depth + 1);
                    p = self.type_at(after + 1, depth + 1, true);
                    continue;
                }
            }
            let after = self.type_at(p, depth + 1, true);
            p = if after > p { after } else { p + 1 };
        }
    }

    /// One type, from token `i`: the token after it. With `bounds`, a list joined by
    /// `+` is one type (`dyn A + Send`, the bounds of a parameter).
    pub fn type_at(&mut self, i: usize, depth: u32, bounds: bool) -> usize {
        let mut p = i;
        loop {
            p = self.type_prefix(p);
            p = self.type_atom(p, depth);
            if bounds && self.is_punct(p, b'+') {
                p += 1;
                continue;
            }
            return p;
        }
    }

    /// What may stand before a type's name: `&`, `*const`, lifetimes, `dyn`, `impl`,
    /// `?`, `for<'a>`.
    fn type_prefix(&mut self, i: usize) -> usize {
        let mut p = i;
        loop {
            match self.kind(p) {
                Some(Kind::Lifetime) => p += 1,
                Some(Kind::Punct) => {
                    if matches!(self.byte(p), b'&' | b'*' | b'?' | b'~') {
                        p += 1;
                    } else {
                        return p;
                    }
                }
                Some(Kind::Ident) => {
                    let word = self.text(p);
                    if matches!(word, b"mut" | b"dyn" | b"impl" | b"const" | b"unsafe") {
                        p += 1;
                    } else if word == b"extern" {
                        p += 1;
                        if self.kind(p) == Some(Kind::Str) {
                            p += 1;
                        }
                    } else if word == b"for" && self.is_punct(p + 1, b'<') {
                        p = self.skip_angles(p + 1);
                    } else {
                        return p;
                    }
                }
                _ => return p,
            }
        }
    }

    fn type_atom(&mut self, i: usize, depth: u32) -> usize {
        match self.kind(i) {
            Some(Kind::Open) => {
                let byte = self.byte(i);
                if byte == b'{' {
                    return i;
                }
                let after = self.after_group(i);
                if depth < MAX_DEPTH {
                    if byte == b'(' {
                        self.type_list(i, depth + 1, false);
                    } else {
                        self.array_type(i, depth + 1);
                    }
                }
                self.return_type(after, depth)
            }
            Some(Kind::Punct) => {
                let byte = self.byte(i);
                if byte == b'!' {
                    i + 1
                } else if byte == b'<' {
                    self.bracketed_type_path(i, depth)
                } else if self.is_path_sep(i) {
                    self.type_path(i, depth)
                } else {
                    i
                }
            }
            Some(Kind::Ident) => {
                if self.text(i) == b"use" && self.is_punct(i + 1, b'<') {
                    // `impl Trait + use<'a, T>`.
                    return self.generic_args(i + 1, depth + 1);
                }
                if self.text(i) == b"fn" {
                    if self.is_open(i + 1, b'(') {
                        let after = self.after_group(i + 1);
                        if depth < MAX_DEPTH {
                            self.type_list(i + 1, depth + 1, true);
                        }
                        return self.return_type(after, depth);
                    }
                    return i + 1;
                }
                if self.is_seg(i) {
                    self.type_path(i, depth)
                } else {
                    i
                }
            }
            _ => i,
        }
    }

    /// `-> T` after a parameter list.
    fn return_type(&mut self, i: usize, depth: u32) -> usize {
        if self.is_arrow(i) && depth < MAX_DEPTH {
            self.type_at(i + 2, depth + 1, false)
        } else {
            i
        }
    }

    /// The types between the parentheses that open at `open`: a tuple, or the
    /// parameters of a function type.
    pub fn type_list(&mut self, open: usize, depth: u32, params: bool) {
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
            // A visibility (`pub`, `pub(crate)`) or a parameter name.
            if self.is_word(p, b"pub") {
                p += 1;
                if self.is_open(p, b'(') {
                    p = self.after_group(p);
                }
                continue;
            }
            if self.is_ident(p) && self.is_colon(p + 1) {
                p += 2;
                continue;
            }
            if params && self.is_word(p, b"_") && (p + 1 == close || self.is_punct(p + 1, b',')) {
                // A parameter nobody names or types.
                p += 1;
                continue;
            }
            let after = self.type_at(p, depth, true);
            p = if after > p { after } else { p + 1 };
        }
    }

    /// `[T]` or `[T; n]`, from the `[` at `open`.
    fn array_type(&mut self, open: usize, depth: u32) {
        let close = self.mate_of(open);
        let after = self.type_at(open + 1, depth, true);
        if after < close {
            self.simple_calls(after, close);
        }
    }

    /// A type path from token `i`: `T`, `a::B`, `Vec<T>`, `Fn(A) -> B`, `name!(...)`.
    fn type_path(&mut self, i: usize, depth: u32) -> usize {
        let mut p = i;
        let leading = self.is_path_sep(p);
        if leading {
            p += 2;
        }
        let mut name = String::new();
        let mut segments: u32 = 0;
        let mut last = p;
        let mut after = p;
        loop {
            if !self.is_seg(p) {
                break;
            }
            if segments > 0 {
                name.push_str("::");
            }
            push_bytes(&mut name, self.text(p));
            segments += 1;
            last = p;
            p += 1;
            after = p;
            // In a cast, `x as u8 << 1` and `x as u8 <= y` are operators.
            let operator = self.is_pair(p, b'<', b'=')
                || (self.cast && depth == 0 && self.is_pair(p, b'<', b'<'));
            let args = if self.is_punct(p, b'<') && !operator {
                Some(p)
            } else if self.is_path_sep(p) && self.is_punct(p + 2, b'<') {
                Some(p + 2)
            } else {
                None
            };
            if let Some(open) = args {
                let mark = self.out.refs.len();
                let end = self.generic_args(open, depth + 1);
                after = end;
                if self.is_path_sep(end) && self.is_seg(end + 2) {
                    // Arguments in the middle of a path are not read.
                    self.forget_refs(mark);
                    p = end + 2;
                    continue;
                }
                if open == p + 2 {
                    // `Name::<T>` as a whole type is an error in the reference's
                    // grammar; the rows are the same.
                    self.out.partial = true;
                }
                break;
            }
            if self.is_path_sep(p) && self.is_seg(p + 2) {
                p += 2;
                continue;
            }
            break;
        }
        if segments == 0 {
            return i;
        }
        if self.is_punct(after, b'!') && self.kind(after + 1) == Some(Kind::Open) {
            // A macro in a type's place.
            name.push('!');
            self.out.add_ref(
                RefKind::Call,
                name.as_bytes(),
                self.start(i),
                self.end(last),
            );
            self.token_tree(after + 1);
            return self.after_group(after + 1);
        }
        if segments == 1 && !leading {
            let word = self.text(last);
            if !is_primitive(word) && word != b"Self" {
                self.type_ref(word, last, last);
            }
        } else {
            self.type_ref(name.as_bytes(), i, last);
        }
        if self.is_open(after, b'(') {
            // `Fn(A, B) -> C`.
            let end = self.after_group(after);
            if depth < MAX_DEPTH {
                self.type_list(after, depth + 1, true);
            }
            return self.return_type(end, depth);
        }
        after
    }

    /// `<T as Trait>::Name<U>` in a type's place: only the arguments at its end are
    /// read.
    fn bracketed_type_path(&mut self, i: usize, depth: u32) -> usize {
        let mut p = self.skip_angles(i);
        loop {
            if !(self.is_path_sep(p) && self.is_seg(p + 2)) {
                return p;
            }
            p += 3;
            let args = if self.is_punct(p, b'<') {
                Some(p)
            } else if self.is_path_sep(p) && self.is_punct(p + 2, b'<') {
                Some(p + 2)
            } else {
                None
            };
            if let Some(open) = args {
                let mark = self.out.refs.len();
                p = self.generic_args(open, depth + 1);
                if self.is_path_sep(p) && self.is_seg(p + 2) {
                    self.forget_refs(mark);
                } else {
                    return p;
                }
            }
        }
    }

    /// The parameters a declaration introduces, from the `<` at `i`: the token after
    /// the `>`. The names are not references; their bounds and defaults are.
    pub fn generic_params(&mut self, i: usize) -> usize {
        let mut p = i + 1;
        loop {
            if p >= self.n() {
                return p;
            }
            if self.is_angle_close(p) {
                return p + 1;
            }
            if self.is_punct(p, b',') {
                p += 1;
                continue;
            }
            if let Some(after) = self.attribute(p) {
                p = after;
                continue;
            }
            match self.kind(p) {
                Some(Kind::Lifetime) => {
                    p += 1;
                    if self.is_colon(p) {
                        p += 1;
                    }
                    while self.kind(p) == Some(Kind::Lifetime) || self.is_punct(p, b'+') {
                        p += 1;
                    }
                }
                Some(Kind::Ident) => {
                    let constant = self.is_word(p, b"const");
                    if constant {
                        p += 1;
                        if !self.is_ident(p) {
                            // No name: a closer here ends the list.
                            continue;
                        }
                    }
                    p += 1;
                    if self.is_colon(p) {
                        p = self.type_at(p + 1, 0, true);
                    }
                    if self.is_assign(p) {
                        let mark = self.out.refs.len();
                        let block = self.is_open(p + 1, b'{');
                        p = self.default_argument(p + 1);
                        if constant && !block {
                            // A constant's default is a value; the calls in a block
                            // are kept.
                            self.forget_refs(mark);
                        }
                    }
                }
                _ => return p,
            }
        }
    }

    /// The default of a generic parameter: a type, or a constant.
    fn default_argument(&mut self, i: usize) -> usize {
        match self.kind(i) {
            Some(Kind::Open) if self.byte(i) == b'{' => {
                let after = self.after_group(i);
                self.simple_calls(i + 1, after);
                after
            }
            Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) => i + 1,
            Some(Kind::Punct) if self.byte(i) == b'-' => {
                if self.kind(i + 1) == Some(Kind::Num) {
                    i + 2
                } else {
                    i + 1
                }
            }
            _ => self.type_at(i, 0, true),
        }
    }

    /// The predicates after `where`, from token `i`: the token that ends them (`{`, `;`
    /// or `=`).
    pub fn where_clause(&mut self, i: usize) -> usize {
        let mut p = i;
        loop {
            if p >= self.n() || self.is_punct(p, b';') || self.is_assign(p) {
                return p;
            }
            match self.kind(p) {
                Some(Kind::Close) => return p,
                Some(Kind::Open) if self.byte(p) == b'{' => return p,
                _ => {}
            }
            if self.is_punct(p, b',') || self.is_colon(p) || self.is_punct(p, b'+') {
                p += 1;
                continue;
            }
            let after = self.type_at(p, 0, true);
            p = if after > p { after } else { p + 1 };
        }
    }

    /// A pattern, from token `i`: the token that ends it (`=`, `:`, `,`, `;`, `in`,
    /// `if`, a closer, or with `stop_bar` a `|`).
    pub fn pattern(&mut self, i: usize, depth: u32, stop_bar: bool) -> usize {
        let mut p = i;
        loop {
            match self.kind(p) {
                None | Some(Kind::Close) => return p,
                Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) | Some(Kind::Lifetime) => {
                    p += 1;
                }
                Some(Kind::Open) => {
                    let byte = self.byte(p);
                    if byte == b'{' {
                        return p;
                    }
                    if depth < MAX_DEPTH {
                        self.pattern_list(p, depth + 1);
                    }
                    p = self.after_group(p);
                }
                Some(Kind::Punct) => {
                    let byte = self.byte(p);
                    if self.is_path_sep(p) && self.is_seg(p + 2) {
                        p = self.pattern_path(p, depth);
                    } else if byte == b'|' {
                        if stop_bar {
                            return p;
                        }
                        p += 1;
                    } else if byte == b'<' {
                        p = self.skip_angles(p);
                    } else if byte == b'.' {
                        // `..` and `..=` of a range.
                        p += 1;
                        if p >= 2
                            && self.is_punct(p - 2, b'.')
                            && self.is_punct(p, b'=')
                            && self.adjacent(p - 1)
                        {
                            p += 1;
                        }
                    } else if matches!(byte, b'&' | b'-' | b'@') {
                        p += 1;
                    } else {
                        return p;
                    }
                }
                Some(Kind::Ident) => {
                    let word = self.text(p);
                    if matches!(word, b"mut" | b"ref" | b"true" | b"false") {
                        p += 1;
                    } else if word == b"const" && self.is_open(p + 1, b'{') {
                        p = self.after_group(p + 1);
                    } else if self.is_seg(p) {
                        p = self.pattern_path(p, depth);
                    } else {
                        return p;
                    }
                }
            }
        }
    }

    /// A path in a pattern, and what it destructures.
    fn pattern_path(&mut self, i: usize, depth: u32) -> usize {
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
            return self.after_group(after + 1);
        }
        if self.is_open(after, b'(') {
            if depth < MAX_DEPTH {
                self.pattern_list(after, depth + 1);
            }
            return self.after_group(after);
        }
        if self.is_open(after, b'{') {
            // A struct pattern names its type.
            if path.segments == 1 && !path.leading {
                if self.text(path.last) != b"Self" {
                    self.type_ref(self.text(path.last), path.last, path.last);
                }
            } else {
                self.type_ref(path.name.as_bytes(), i, path.last);
            }
            if depth < MAX_DEPTH {
                self.pattern_fields(after, depth + 1);
            }
            return self.after_group(after);
        }
        after
    }

    /// The patterns between the brackets that open at `open`.
    fn pattern_list(&mut self, open: usize, depth: u32) {
        let close = self.mate_of(open);
        let mut p = open + 1;
        while p < close {
            let after = self.pattern(p, depth, false);
            p = if after > p { after } else { p + 1 };
        }
    }

    /// The fields of a struct pattern: `name`, `name: pattern`, `..`.
    fn pattern_fields(&mut self, open: usize, depth: u32) {
        let close = self.mate_of(open);
        let mut p = open + 1;
        while p < close {
            if let Some(after) = self.attribute(p) {
                p = after;
                continue;
            }
            if self.is_ident(p) && self.is_colon(p + 1) {
                p += 2;
                continue;
            }
            let after = self.pattern(p, depth, false);
            p = if after > p { after } else { p + 1 };
        }
    }
}
