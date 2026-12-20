//! What every language shares, from the reference's `walk.rs`: the stack of enclosing
//! symbols (which gives `qname`, `parent` and `enclosing`), the comment block directly
//! above a declaration, signatures, the caps that keep one odd file from producing
//! unbounded rows, and the order of the rows.

use crate::model::{Api, Extracted, Ref, RefKind, Sym, SymKind};
use crate::route::normalize_route;
use crate::text::{count_le, push_bytes, signature_of, string_of, sub, trim};

/// Names and reference texts longer than this are not rows.
pub const MAX_NAME_BYTES: usize = 200;
/// A symbol whose qualified name would be longer than this is not a row, and neither is
/// anything named through it: nesting cannot make names grow without bound.
pub const MAX_QNAME_BYTES: usize = 1000;
/// Signatures are cut here, at a character boundary, and end with `…` when cut.
pub const MAX_SIGNATURE_BYTES: usize = 400;
/// At most this many symbols, and this many references, per file content.
pub const MAX_SYMS_PER_FILE: usize = 50_000;
pub const MAX_REFS_PER_FILE: usize = 200_000;

/// What kind of thing a scope is; decides whether a function inside it is a method and
/// whether variables inside it are worth a row.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum ScopeKind {
    /// A class, struct, interface, trait, enum or an `impl` block.
    Type,
    /// A function or method body.
    Func,
    /// A module or namespace.
    Module,
}

struct Scope {
    kind: ScopeKind,
    /// The symbol this scope belongs to; `None` for a scope that is not a symbol of its
    /// own, such as a Rust `impl` block.
    sym: Option<u32>,
    qname: String,
}

/// A comment, as the lexers record it.
#[derive(Clone, Copy, Debug)]
pub(crate) struct Comment {
    pub start: u32,
    /// Without the line break.
    pub end: u32,
    /// The number of tokens before it.
    pub before_tok: u32,
    /// Only blanks stand before it on its line.
    pub line_start: bool,
    /// A Rust inner doc comment (`//!`, `/*!`): it describes what it is inside of.
    pub inner: bool,
    /// Python: the width of the blanks before it, as the indentation rule counts them.
    pub indent: u32,
}

/// A run of comments on adjacent lines.
#[derive(Clone, Copy, Debug)]
pub(crate) struct DocRun {
    pub start: u32,
    pub end: u32,
    /// The last line (1-based) the run, or an attribute below it, occupies.
    pub end_line: u32,
}

/// A declaration to add.
pub(crate) struct Decl<'n> {
    pub kind: SymKind,
    pub name: &'n [u8],
    pub start: u32,
    pub end: u32,
    /// The signature is the text from here ...
    pub sig_start: u32,
    /// ... to here.
    pub sig_end: u32,
    pub doc: Option<(u32, u32)>,
    /// With a scope, the symbol encloses what follows until [`Out::pop_scope`].
    pub scope: Option<ScopeKind>,
}

/// Who handles a route.
#[derive(Clone, Copy, Debug)]
pub(crate) enum Handler<'n> {
    /// A symbol already added.
    Sym(u32),
    /// A function named in the registration, looked up when the scan is done: the
    /// first function or method of that name in the file.
    Named(&'n [u8]),
    /// The next symbol added, when it is a function or a method: the one an attribute
    /// or decorator stands on.
    Next,
    None,
}

pub(crate) struct Out<'a> {
    pub src: &'a [u8],
    line_starts: Vec<u32>,
    pub syms: Vec<Sym>,
    pub refs: Vec<Ref>,
    pub apis: Vec<Api>,
    /// Per api row: where its literal starts, and the name of its handler to look up.
    api_notes: Vec<(u32, Option<String>)>,
    /// Api rows waiting for the function their attribute or decorator stands on.
    pending_routes: Vec<usize>,
    /// Per symbol: the qualified name of an enclosing scope that is not a symbol here
    /// (`impl Type`), to be looked up among the file's symbols at the end.
    virt_parent: Vec<Option<String>>,
    scopes: Vec<Scope>,
    pub partial: bool,
    /// Caps, as fields so that a test can lower them.
    pub max_syms: usize,
    pub max_refs: usize,
}

impl<'a> Out<'a> {
    pub fn new(src: &'a [u8]) -> Out<'a> {
        let mut line_starts: Vec<u32> = Vec::new();
        line_starts.push(0);
        for i in 0..src.len() {
            if src[i] == b'\n' {
                line_starts.push(i as u32 + 1);
            }
        }
        Out {
            src,
            line_starts,
            syms: Vec::new(),
            refs: Vec::new(),
            apis: Vec::new(),
            api_notes: Vec::new(),
            pending_routes: Vec::new(),
            virt_parent: Vec::new(),
            scopes: Vec::new(),
            partial: false,
            max_syms: MAX_SYMS_PER_FILE,
            max_refs: MAX_REFS_PER_FILE,
        }
    }

    /// The 1-based line of a byte offset.
    pub fn line_of(&self, byte: u32) -> u32 {
        count_le(&self.line_starts, byte) as u32
    }

    /// The line the text before `end` ends on.
    pub fn end_line_of(&self, start: u32, end: u32) -> u32 {
        if end > start {
            self.line_of(end - 1)
        } else {
            self.line_of(start)
        }
    }

    pub fn text(&self, start: u32, end: u32) -> &'a [u8] {
        sub(self.src, start as usize, end as usize)
    }

    fn scope_kind(&self) -> Option<ScopeKind> {
        match self.scopes.last() {
            Some(scope) => Some(scope.kind),
            None => None,
        }
    }

    pub fn in_type(&self) -> bool {
        self.scope_kind() == Some(ScopeKind::Type)
    }

    pub fn in_func(&self) -> bool {
        self.scope_kind() == Some(ScopeKind::Func)
    }

    pub fn in_module(&self) -> bool {
        self.scope_kind() == Some(ScopeKind::Module)
    }

    /// The symbol that encloses the current position.
    pub fn enclosing(&self) -> Option<u32> {
        let mut i = self.scopes.len();
        while i > 0 {
            i -= 1;
            if let Some(sym) = self.scopes[i].sym {
                return Some(sym);
            }
        }
        None
    }

    fn qualify(&self, name: &[u8]) -> String {
        let mut qname = String::new();
        if let Some(scope) = self.scopes.last() {
            if !scope.qname.is_empty() {
                qname.push_str(scope.qname.as_str());
                qname.push_str(".");
            }
        }
        push_bytes(&mut qname, name);
        qname
    }

    /// Opens a scope that is not a symbol, such as `impl Type`: symbols inside get `name`
    /// as the next part of their qualified name, and their parent is looked up at the
    /// end. False when the name is empty or too long, and no scope was opened.
    pub fn push_virtual_scope(&mut self, kind: ScopeKind, name: &[u8]) -> bool {
        if name.is_empty() || name.len() > MAX_NAME_BYTES {
            return false;
        }
        let qname = self.qualify(name);
        if qname.len() > MAX_QNAME_BYTES {
            return false;
        }
        self.scopes.push(Scope {
            kind,
            sym: None,
            qname,
        });
        true
    }

    pub fn pop_scope(&mut self) {
        self.pending_routes.clear();
        self.scopes.pop();
    }

    /// Adds a symbol. `None` when it is not a row: no name, a name or qualified name that
    /// is too long, an empty span, a span before the previous symbol, or the cap. No
    /// scope is opened then.
    pub fn add_sym(&mut self, decl: Decl<'_>) -> Option<u32> {
        // Routes declared just above this symbol are handled by it when it is a
        // function; above anything else, or above what is no row, they belong to
        // nothing.
        let pending = core::mem::take(&mut self.pending_routes);
        if decl.name.is_empty() || decl.name.len() > MAX_NAME_BYTES {
            return None;
        }
        // Symbols are rows in file order.
        let previous = match self.syms.last() {
            Some(sym) => sym.start_byte,
            None => 0,
        };
        if decl.start < previous || decl.start >= decl.end || decl.end as usize > self.src.len() {
            return None;
        }
        if self.syms.len() >= self.max_syms {
            self.partial = true;
            return None;
        }
        let qname = self.qualify(decl.name);
        if qname.len() > MAX_QNAME_BYTES {
            return None;
        }
        let id = self.syms.len() as u32;
        let (parent, virt) = match self.scopes.last() {
            Some(scope) => match scope.sym {
                Some(sym) => (Some(sym), None),
                None => (None, Some(scope.qname.clone())),
            },
            None => (None, None),
        };
        let signature = self.signature(decl.sig_start, decl.sig_end);
        self.syms.push(Sym {
            local_id: id,
            parent,
            kind: decl.kind,
            name: string_of(decl.name),
            qname: qname.clone(),
            start_line: self.line_of(decl.start),
            end_line: self.end_line_of(decl.start, decl.end),
            start_byte: decl.start,
            end_byte: decl.end,
            signature,
            doc: decl.doc,
        });
        self.virt_parent.push(virt);
        let handles = matches!(decl.kind, SymKind::Function | SymKind::Method);
        for api in pending {
            if handles {
                if let Some(row) = self.apis.get_mut(api) {
                    row.sym = Some(id);
                }
            }
        }
        if let Some(kind) = decl.scope {
            self.scopes.push(Scope {
                kind,
                sym: Some(id),
                qname,
            });
        }
        Some(id)
    }

    fn signature(&self, start: u32, end: u32) -> Option<String> {
        let text = signature_of(self.text(start, end));
        if text.is_empty() { None } else { Some(text) }
    }

    /// Moves the end of a symbol whose extent was not known when it was added.
    pub fn set_end(&mut self, id: u32, end: u32) {
        let limit = self.src.len() as u32;
        let mut end_line = 0;
        if let Some(sym) = self.syms.get(id as usize) {
            if end > sym.start_byte && end <= limit {
                end_line = self.end_line_of(sym.start_byte, end);
            }
        }
        if end_line == 0 {
            return;
        }
        if let Some(sym) = self.syms.get_mut(id as usize) {
            sym.end_byte = end;
            sym.end_line = end_line;
        }
    }

    /// Sets the signature of a symbol to the text of a span.
    pub fn set_signature(&mut self, id: u32, start: u32, end: u32) {
        let signature = self.signature(start, end);
        if let Some(sym) = self.syms.get_mut(id as usize) {
            sym.signature = signature;
        }
    }

    /// Sets the doc span of a symbol from something inside it (a Python docstring).
    pub fn set_doc(&mut self, id: u32, start: u32, end: u32) {
        if let Some(sym) = self.syms.get_mut(id as usize) {
            sym.doc = Some((start, end));
        }
    }

    /// Adds a reference whose span is `start..end`.
    pub fn add_ref(&mut self, kind: RefKind, name: &[u8], start: u32, end: u32) {
        let name = trim(name);
        if name.is_empty() || name.len() > MAX_NAME_BYTES {
            return;
        }
        if start >= end || end as usize > self.src.len() {
            return;
        }
        // `.` alone, or a name of no length, is not a reference.
        let mut only_marks = true;
        for byte in name {
            if *byte != b'.' && *byte != b'!' {
                only_marks = false;
            }
        }
        if only_marks {
            return;
        }
        if self.refs.len() >= self.max_refs {
            self.partial = true;
            return;
        }
        self.refs.push(Ref {
            local_id: 0,
            kind,
            name: string_of(name),
            enclosing: self.enclosing(),
            line: self.line_of(start),
            start_byte: start,
            end_byte: end,
        });
    }

    /// Adds a provided route found in an annotation or a registration call: `path` is
    /// the literal's text, `start` where the literal starts. Nothing when the path
    /// normalises to nothing or is too long. The scanner adds the `route` reference.
    pub fn add_route(&mut self, path: &[u8], method: Option<&'static str>, start: u32, handler: Handler<'_>) {
        let Some(name) = normalize_route(path) else {
            return;
        };
        if name.len() > MAX_NAME_BYTES || path.len() > MAX_NAME_BYTES {
            return;
        }
        let (sym, named) = match handler {
            Handler::Sym(id) => (Some(id), None),
            Handler::Named(name) => (None, Some(string_of(name))),
            Handler::Next | Handler::None => (None, None),
        };
        let index = self.apis.len();
        self.apis.push(Api {
            local_id: 0,
            kind: "route",
            role: "provides",
            name: string_of(&name),
            method,
            source: "annotation",
            sym,
            line: Some(self.line_of(start)),
        });
        self.api_notes.push((start, named));
        if let Handler::Next = handler {
            self.pending_routes.push(index);
        }
    }

    /// Routes of an attribute or decorator whose declaration turned out to be no
    /// symbol belong to nothing.
    pub fn drop_pending_routes(&mut self) {
        self.pending_routes.clear();
    }

    /// The references added since `from` are inside the symbol `sym`: a declaration's
    /// header is read before the declaration is added.
    pub fn enclose_refs(&mut self, from: usize, sym: u32) {
        let mut i = from;
        while i < self.refs.len() {
            self.refs[i].enclosing = Some(sym);
            i += 1;
        }
    }

    /// Extends a run of comments with the next comment, as the reference's walker does:
    /// a comment that does not start its line, or an inner doc comment, ends the run.
    pub fn see_comment(&self, run: &mut Option<DocRun>, comment: &Comment) {
        // A byte order mark is not blank to the reference: the comment after it does
        // not start its line.
        let after_mark = comment.start == 3 && self.src.len() >= 3 && self.src[0] == 0xEF && self.src[1] == 0xBB && self.src[2] == 0xBF;
        if comment.inner || !comment.line_start || after_mark {
            *run = None;
            return;
        }
        let line = self.line_of(comment.start);
        let end_line = self.end_line_of(comment.start, comment.end);
        let start = match *run {
            Some(before) if before.end_line + 1 >= line => before.start,
            _ => comment.start,
        };
        *run = Some(DocRun {
            start,
            end: comment.end,
            end_line,
        });
    }

    /// The doc span of a declaration that starts at `start`, given the run above it.
    pub fn doc_span(&self, run: Option<DocRun>, start: u32) -> Option<(u32, u32)> {
        match run {
            Some(run) if run.end_line + 1 >= self.line_of(start) && run.start < run.end => {
                Some((run.start, run.end))
            }
            _ => None,
        }
    }

    /// Resolves parents that were not symbols during the scan, puts the references in
    /// file order and returns the rows.
    pub fn finish(mut self) -> Extracted {
        self.resolve_virtual_parents();
        let apis = self.finish_apis();
        self.refs.sort_unstable_by(ref_order);
        let mut refs: Vec<Ref> = Vec::with_capacity(self.refs.len());
        for mut r in self.refs {
            let same = match refs.last() {
                Some(last) => {
                    last.start_byte == r.start_byte
                        && last.end_byte == r.end_byte
                        && last.kind == r.kind
                        && last.name == r.name
                        && last.enclosing == r.enclosing
                }
                None => false,
            };
            if !same {
                r.local_id = refs.len() as u32;
                refs.push(r);
            }
        }
        Extracted {
            syms: self.syms,
            refs,
            apis,
            partial: self.partial,
        }
    }

    /// Handlers named in a registration call are the first function or method of
    /// that name; rows go in the order of their literals, rows of one literal in the
    /// order they were found.
    fn finish_apis(&mut self) -> Vec<Api> {
        let mut order: Vec<(u32, usize)> = Vec::with_capacity(self.apis.len());
        let mut i = 0;
        while i < self.apis.len() {
            let named = match self.api_notes.get(i) {
                Some((start, named)) => {
                    order.push((*start, i));
                    named.clone()
                }
                None => None,
            };
            if let Some(name) = named {
                if self.apis[i].sym.is_none() {
                    let mut k = 0;
                    while k < self.syms.len() {
                        let sym = &self.syms[k];
                        if sym.name == name && matches!(sym.kind, SymKind::Function | SymKind::Method) {
                            self.apis[i].sym = Some(k as u32);
                            break;
                        }
                        k += 1;
                    }
                }
            }
            i += 1;
        }
        order.sort_unstable();
        let mut apis: Vec<Api> = Vec::with_capacity(order.len());
        for (_, index) in order {
            if let Some(api) = self.apis.get(index) {
                let mut api = api.clone();
                api.local_id = apis.len() as u32;
                apis.push(api);
            }
        }
        apis
    }

    /// `impl Type` finds `struct Type`: the first type-like symbol of that qualified name
    /// in file order wins.
    fn resolve_virtual_parents(&mut self) {
        let mut containers: Vec<u32> = Vec::new();
        for id in 0..self.syms.len() {
            if self.syms[id].kind.is_container() {
                containers.push(id as u32);
            }
        }
        let syms = &self.syms;
        containers.sort_unstable_by(|a, b| {
            let left = &syms[*a as usize].qname;
            let right = &syms[*b as usize].qname;
            then(left.as_str().cmp(right.as_str()), a.cmp(b))
        });
        for id in 0..self.syms.len() {
            let Some(wanted) = self.virt_parent[id].take() else {
                continue;
            };
            // The first container whose qualified name is not below `wanted`.
            let mut lo = 0;
            let mut hi = containers.len();
            while lo < hi {
                let mid = lo + (hi - lo) / 2;
                let name = &self.syms[containers[mid] as usize].qname;
                if name.as_str() < wanted.as_str() {
                    lo = mid + 1;
                } else {
                    hi = mid;
                }
            }
            let mut parent = None;
            if let Some(found) = containers.get(lo) {
                if self.syms[*found as usize].qname == wanted && *found as usize != id {
                    parent = Some(*found);
                }
            }
            self.syms[id].parent = parent;
        }
    }
}

fn ref_order(a: &Ref, b: &Ref) -> core::cmp::Ordering {
    let mut order = a.start_byte.cmp(&b.start_byte);
    order = then(order, a.end_byte.cmp(&b.end_byte));
    order = then(order, a.kind.cmp(&b.kind));
    order = then(order, a.name.as_str().cmp(b.name.as_str()));
    then(order, a.enclosing.cmp(&b.enclosing))
}

/// `first`, or `second` when `first` is a tie.
fn then(first: core::cmp::Ordering, second: core::cmp::Ordering) -> core::cmp::Ordering {
    match first {
        core::cmp::Ordering::Equal => second,
        _ => first,
    }
}
