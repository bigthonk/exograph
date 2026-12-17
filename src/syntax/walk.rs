//! The engine behind every language: parse with a work budget, then walk the tree once
//! with a cursor (no recursion, so nesting depth cannot overflow the stack) and let the
//! language's rules turn nodes into symbols, references and interface rows.
//!
//! The walker owns what is the same in every language: the stack of enclosing symbols
//! (which gives `qname`, `parent` and `enclosing`), the comment block directly above a
//! declaration (the doc span), signatures, and the caps that keep one odd file from
//! producing unbounded rows.

use std::ops::ControlFlow;

use tree_sitter::{Node, Parser, Tree};

use super::{Api, ParseStatus, Ref, Sym};

/// Larger contents are not parsed at all (`failed`). The indexer never passes one: its
/// own limit, `max_text_bytes`, is 2 MiB by default.
pub(crate) const MAX_PARSE_BYTES: usize = 4 * 1024 * 1024;

/// The parser's work budget: a fixed allowance plus one progress tick for every four
/// input bytes. A parse that needs more is abandoned (`failed`).
///
/// A tick is one call of tree-sitter's progress callback, which the library makes every
/// hundred parse operations, so the limit is a function of the input alone and never of
/// the machine's speed or the clock. Ordinary source needs about one tick per hundred
/// bytes; the worst input measured (deeply nested C++ template brackets) needed one per
/// ten.
pub(crate) const PARSE_TICKS_BASE: u64 = 10_000;
pub(crate) const PARSE_BYTES_PER_TICK: u64 = 4;

/// Names and reference texts longer than this are not rows.
pub(crate) const MAX_NAME_BYTES: usize = 200;
/// A symbol whose qualified name would be longer than this is not a row, and neither is
/// anything named through it: nesting cannot make names grow without bound.
pub(crate) const MAX_QNAME_BYTES: usize = 1000;
/// Signatures are cut here, at a character boundary, and end with `…` when cut.
pub(crate) const MAX_SIGNATURE_BYTES: usize = 400;
/// At most this many symbols, and this many references, per file content. A file that
/// reaches a cap is reported as `partial`.
pub(crate) const MAX_SYMS_PER_FILE: usize = 50_000;
pub(crate) const MAX_REFS_PER_FILE: usize = 200_000;

/// Content whose brackets nest deeper than this is not parsed (`failed`).
///
/// The tick budget bounds the parser's work and not its memory, and memory grows with
/// nesting: a 2 MB file of 690,000 nested C++ template brackets took 3.5 GB to parse,
/// and a million nested JavaScript brackets 1.3 GB, on every index pass and on every
/// `read` or `search` at a commit outside the index. No source written or generated
/// for use nests five thousand deep.
pub(crate) const MAX_NESTING: u32 = 5_000;

/// True when the brackets of `src` nest deeper than [`MAX_NESTING`], counted without
/// parsing: `(`, `[` and `{` against their closers, and `<` against `>`.
///
/// Angle brackets are counted apart and start again at every `;`, `{` and `}`, because
/// `<` is also "less than" and is then never closed; a template or generic argument
/// list does not span those. Brackets inside strings and comments are counted too: a
/// file refused for five thousand unclosed brackets in a string loses only its symbols.
pub(crate) fn nests_too_deep(src: &[u8]) -> bool {
    let mut depth: u32 = 0;
    let mut angles: u32 = 0;
    for byte in src {
        match byte {
            b'(' | b'[' => depth += 1,
            b')' | b']' => depth = depth.saturating_sub(1),
            b'{' => {
                depth += 1;
                angles = 0;
            }
            b'}' => {
                depth = depth.saturating_sub(1);
                angles = 0;
            }
            b';' => angles = 0,
            b'<' => angles += 1,
            b'>' => angles = angles.saturating_sub(1),
            _ => continue,
        }
        if depth > MAX_NESTING || angles > MAX_NESTING {
            return true;
        }
    }
    false
}

/// Content with a line longer than this is not parsed (`failed`): it is minified or
/// generated, and keeps its text index but has no symbols or references.
///
/// Measured on the evaluation corpus (eight repositories, every version of every source
/// file reachable from any of their refs, 15,343 contents): the longest line is 1,201
/// bytes (a string in `ky`), and no other repository passes 600. A minified bundle is one
/// line, or lines wrapped at a few hundred bytes, and every identifier in it is a
/// reference row and every function a symbol touched, once per version in history: a
/// synthetic repository of 40 builds of a 180 KB bundle beside its sources had a shard
/// 7.6 times its text with these rows and 2.8 times without (`docs/EVAL.md`, "Sizes").
pub(crate) const MAX_LINE_BYTES: usize = 4_096;

/// Content of at least [`MEAN_LINE_MIN_BYTES`] whose lines average more than this is not
/// parsed either: a bundle wrapped at, say, 500 columns has no line over
/// [`MAX_LINE_BYTES`]. The highest mean in the corpus, over contents of at least
/// [`MEAN_LINE_MIN_BYTES`], is 132 bytes (a C header of `cJSON`).
pub(crate) const MAX_MEAN_LINE_BYTES: usize = 200;
/// The mean line length is only judged on content this large, so that a short file with
/// one long string is still parsed.
pub(crate) const MEAN_LINE_MIN_BYTES: usize = 4_096;

/// True when `src` has a line longer than [`MAX_LINE_BYTES`], or is at least
/// [`MEAN_LINE_MIN_BYTES`] long with lines that average more than
/// [`MAX_MEAN_LINE_BYTES`] (all bytes over the number of lines). A line's length does
/// not count its `\n`; a final `\n` does not start another line. A function of the bytes
/// alone, so a rebuild skips exactly what the first build skipped.
pub(crate) fn has_very_long_lines(src: &[u8]) -> bool {
    let mut lines = 0usize;
    for line in src.split(|byte| *byte == b'\n') {
        if line.len() > MAX_LINE_BYTES {
            return true;
        }
        lines += 1;
    }
    // `split` yields an empty last piece after a final newline; it is not a line.
    if src.ends_with(b"\n") {
        lines -= 1;
    }
    src.len() >= MEAN_LINE_MIN_BYTES && src.len() > MAX_MEAN_LINE_BYTES * lines.max(1)
}

/// Parses `src` with the grammar of `lang`. `None` when the grammar is unknown, the
/// content is too large, nests too deep or has very long lines, or the work budget ran
/// out.
pub(crate) fn parse(lang: &str, src: &[u8]) -> Option<Tree> {
    if nests_too_deep(src) || has_very_long_lines(src) {
        return None;
    }
    let budget = PARSE_TICKS_BASE + src.len() as u64 / PARSE_BYTES_PER_TICK;
    parse_with_budget(lang, src, budget)
}

pub(crate) fn parse_with_budget(lang: &str, src: &[u8], budget: u64) -> Option<Tree> {
    if src.len() > MAX_PARSE_BYTES {
        return None;
    }
    let language = super::grammar(lang)?;
    let mut parser = Parser::new();
    parser.set_language(&language).ok()?;
    let mut ticks: u64 = 0;
    let mut progress = |_: &tree_sitter::ParseState| {
        ticks += 1;
        if ticks > budget {
            ControlFlow::Break(())
        } else {
            ControlFlow::Continue(())
        }
    };
    let len = src.len();
    let mut read = |offset: usize, _: tree_sitter::Point| -> &[u8] {
        if offset < len { &src[offset..] } else { &[] }
    };
    let options = tree_sitter::ParseOptions::new().progress_callback(&mut progress);
    parser.parse_with_options(&mut read, None, Some(options))
}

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

#[derive(Debug)]
struct Scope {
    depth: u32,
    kind: ScopeKind,
    /// The symbol this scope belongs to; `None` for a scope that is not a symbol of its
    /// own, such as a Rust `impl` block.
    sym: Option<u32>,
    qname: String,
    /// Language-specific note, such as a route prefix declared on a class.
    data: String,
}

#[derive(Clone, Copy, Debug)]
struct DocRun {
    start_byte: u32,
    end_byte: u32,
    /// Row of the last line the run, or an attribute below it, occupies.
    end_row: usize,
}

/// A route declared by an attribute or decorator that stands before its handler.
#[derive(Debug)]
struct PendingRoute {
    api: usize,
    depth: u32,
}

/// Whether the walk goes into a node's children.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Flow {
    Descend,
    Skip,
}

/// What one language contributes.
pub(crate) struct Rules {
    /// Called for every named node that is not a comment, before its children.
    pub enter: for<'t> fn(&mut Walker<'_, 't>, Node<'t>, Option<&'t str>) -> Flow,
    /// Node kinds that are comments.
    pub comments: &'static [&'static str],
    /// Node kinds that may stand between a doc comment and its declaration (attributes,
    /// decorators).
    pub transparent: &'static [&'static str],
    /// Node kinds that wrap a declaration (an export statement, a decorated definition):
    /// a doc comment above the wrapper belongs to the declaration inside.
    pub wrappers: &'static [&'static str],
}

pub(crate) struct Walker<'a, 't> {
    pub src: &'a [u8],
    pub lang: &'static str,
    pub syms: Vec<Sym>,
    pub refs: Vec<Ref>,
    pub apis: Vec<Api>,
    /// Per symbol: the qualified name of an enclosing scope that is not a symbol here
    /// (`impl Type`), to be looked up among the file's symbols after the walk.
    virt_parent: Vec<Option<String>>,
    /// Per api row: where its literal starts, and the name of its handler, to be looked
    /// up after the walk.
    api_notes: Vec<(u32, Option<String>)>,
    /// Caps, as fields so that a test can lower them.
    pub max_syms: usize,
    pub max_refs: usize,
    scopes: Vec<Scope>,
    /// The nodes above the one being visited, outermost first.
    ancestors: Vec<Node<'t>>,
    /// The node being visited.
    current: Option<Node<'t>>,
    doc_runs: Vec<Option<DocRun>>,
    doc_here: Option<DocRun>,
    carry_doc: Option<(DocRun, u32)>,
    pending_routes: Vec<PendingRoute>,
    pub capped: bool,
}

impl<'a, 't> Walker<'a, 't> {
    pub fn new(src: &'a [u8], lang: &'static str) -> Self {
        Walker {
            src,
            lang,
            syms: Vec::new(),
            refs: Vec::new(),
            apis: Vec::new(),
            virt_parent: Vec::new(),
            api_notes: Vec::new(),
            max_syms: MAX_SYMS_PER_FILE,
            max_refs: MAX_REFS_PER_FILE,
            scopes: Vec::new(),
            ancestors: Vec::new(),
            current: None,
            doc_runs: Vec::new(),
            doc_here: None,
            carry_doc: None,
            pending_routes: Vec::new(),
            capped: false,
        }
    }

    fn depth(&self) -> u32 {
        self.ancestors.len() as u32
    }

    /// The text of a node; empty when its bytes are not UTF-8.
    pub fn text(&self, node: Node<'_>) -> &'a str {
        self.src
            .get(node.byte_range())
            .and_then(|bytes| std::str::from_utf8(bytes).ok())
            .unwrap_or("")
    }

    /// The parent of the node being visited.
    pub fn parent(&self) -> Option<Node<'t>> {
        self.ancestors.last().copied()
    }

    /// The node `up` levels above the one being visited: 1 is its parent.
    pub fn ancestor(&self, up: usize) -> Option<Node<'t>> {
        let n = self.ancestors.len();
        if up == 0 || up > n {
            None
        } else {
            Some(self.ancestors[n - up])
        }
    }

    pub fn parent_kind(&self) -> &'t str {
        self.parent().map(|n| n.kind()).unwrap_or("")
    }

    pub fn grandparent_kind(&self) -> &'t str {
        let n = self.ancestors.len();
        if n >= 2 {
            self.ancestors[n - 2].kind()
        } else {
            ""
        }
    }

    /// The kind of the innermost scope.
    pub fn scope_kind(&self) -> Option<ScopeKind> {
        self.scopes.last().map(|s| s.kind)
    }

    pub fn in_type(&self) -> bool {
        self.scope_kind() == Some(ScopeKind::Type)
    }

    pub fn in_func(&self) -> bool {
        self.scope_kind() == Some(ScopeKind::Func)
    }

    /// The note left on the innermost scope of the given kind.
    pub fn scope_data(&self, kind: ScopeKind) -> &str {
        self.scopes
            .iter()
            .rev()
            .find(|s| s.kind == kind)
            .map(|s| s.data.as_str())
            .unwrap_or("")
    }

    pub fn set_scope_data(&mut self, data: String) {
        if let Some(scope) = self.scopes.last_mut() {
            scope.data = data;
        }
    }

    /// The symbol that encloses the node being visited.
    pub fn enclosing(&self) -> Option<u32> {
        self.scopes.iter().rev().find_map(|s| s.sym)
    }

    fn qualify(&self, name: &str) -> String {
        match self.scopes.last() {
            Some(scope) if !scope.qname.is_empty() => format!("{}.{name}", scope.qname),
            _ => name.to_string(),
        }
    }

    /// Opens a scope that is not a symbol, such as `impl Type` or a method defined
    /// outside its class: symbols inside get `name` as the next part of their qualified
    /// name, and their parent is looked up after the walk.
    pub fn push_virtual_scope(&mut self, kind: ScopeKind, name: &str) {
        if name.is_empty() || name.len() > MAX_NAME_BYTES {
            return;
        }
        let qname = self.qualify(name);
        if qname.len() > MAX_QNAME_BYTES {
            return;
        }
        let depth = self.depth();
        self.scopes.push(Scope {
            depth,
            kind,
            sym: None,
            qname,
            data: String::new(),
        });
    }

    /// Adds a symbol.
    ///
    /// `span` is what the symbol covers, `decl` is where its signature starts (the two
    /// differ when a wrapper such as a decorator list is part of the span), and the
    /// signature ends where `body` starts. With `scope`, the symbol encloses what
    /// follows until the walk leaves the node being visited.
    pub fn add_sym(
        &mut self,
        span: Node<'_>,
        decl: Node<'_>,
        kind: &'static str,
        name: &str,
        body: Option<Node<'_>>,
        scope: Option<ScopeKind>,
    ) -> Option<u32> {
        let sig_end = match body {
            Some(body) if body.start_byte() > decl.start_byte() => body.start_byte(),
            _ => decl.end_byte(),
        };
        self.add_sym_at(span, decl.start_byte(), sig_end, kind, name, scope)
    }

    /// [`Walker::add_sym`] with the signature given as a byte range.
    pub fn add_sym_at(
        &mut self,
        span: Node<'_>,
        sig_start: usize,
        sig_end: usize,
        kind: &'static str,
        name: &str,
        scope: Option<ScopeKind>,
    ) -> Option<u32> {
        let doc = self.take_doc(span);
        if name.is_empty() || name.len() > MAX_NAME_BYTES {
            return None;
        }
        // Symbols are rows in file order. A span that reaches back before the previous
        // symbol (a wrapper around broken code that already gave one) is replaced by the
        // node being visited, which a walk in document order never puts earlier.
        let bounds = |node: Node<'_>| {
            (
                node.start_byte() as u32,
                node.end_byte() as u32,
                node.start_position().row as u32 + 1,
                end_line(node),
            )
        };
        let previous = self.syms.last().map(|s| s.start_byte).unwrap_or(0);
        let (start_byte, end_byte, start_line, end_line) = match self.current {
            Some(current) if (span.start_byte() as u32) < previous => bounds(current),
            _ => bounds(span),
        };
        if start_byte < previous || start_byte >= end_byte {
            return None;
        }
        if self.syms.len() >= self.max_syms {
            self.capped = true;
            return None;
        }
        let qname = self.qualify(name);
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
        let signature = self
            .src
            .get(sig_start..sig_end.max(sig_start))
            .and_then(|bytes| std::str::from_utf8(bytes).ok())
            .map(signature_text)
            .filter(|s| !s.is_empty());
        self.syms.push(Sym {
            parent,
            kind: kind.to_string(),
            name: name.to_string(),
            qname: qname.clone(),
            start_line,
            end_line,
            start_byte,
            end_byte,
            signature,
            doc: doc.map(|d| (d.start_byte, d.end_byte)),
        });
        self.virt_parent.push(virt);
        if matches!(kind, "function" | "method") {
            // Routes declared just above this function are handled by it.
            for pending in self.pending_routes.drain(..) {
                self.apis[pending.api].sym = Some(id);
            }
        }
        if let Some(kind) = scope {
            let depth = self.depth();
            self.scopes.push(Scope {
                depth,
                kind,
                sym: Some(id),
                qname,
                data: String::new(),
            });
        }
        Some(id)
    }

    /// Makes the innermost scope last as long as the parent of the node being visited:
    /// for a declaration that covers the siblings after it, such as a file-scoped
    /// namespace. The symbol's span is stretched to the end of that parent.
    pub fn scope_covers_parent(&mut self) {
        let Some(parent) = self.parent() else { return };
        if let Some(scope) = self.scopes.last_mut()
            && scope.depth > 0
        {
            scope.depth -= 1;
            if let Some(sym) = scope.sym.and_then(|id| self.syms.get_mut(id as usize)) {
                sym.end_byte = parent.end_byte() as u32;
                sym.end_line = end_line(parent);
            }
        }
    }

    fn take_doc(&mut self, span: Node<'_>) -> Option<DocRun> {
        if let Some(doc) = self.doc_here.take() {
            self.carry_doc = None;
            return Some(doc);
        }
        match self.carry_doc.take() {
            Some((doc, _)) if doc.end_byte as usize <= span.start_byte() => Some(doc),
            _ => None,
        }
    }

    /// Sets the doc span of a symbol from a node inside it (a Python docstring).
    pub fn set_doc(&mut self, sym: u32, node: Node<'_>) {
        if let Some(sym) = self.syms.get_mut(sym as usize) {
            sym.doc = Some((node.start_byte() as u32, node.end_byte() as u32));
        }
    }

    /// Adds a reference whose span is `node`.
    pub fn add_ref(&mut self, kind: &'static str, name: &str, node: Node<'_>) {
        let name = name.trim();
        if name.is_empty() || name.len() > MAX_NAME_BYTES {
            return;
        }
        // A node the parser made up to recover from an error has no text: `.` alone, or
        // a name of no length, is not a reference.
        if node.start_byte() >= node.end_byte() || name.trim_matches(['.', '!']).is_empty() {
            return;
        }
        if self.refs.len() >= self.max_refs {
            self.capped = true;
            return;
        }
        self.refs.push(Ref {
            kind: kind.to_string(),
            name: name.to_string(),
            enclosing: self.enclosing(),
            line: node.start_position().row as u32 + 1,
            start_byte: node.start_byte() as u32,
            end_byte: node.end_byte() as u32,
        });
    }

    /// Adds a provided route found in an annotation or a registration call, with a `route`
    /// reference for the literal as written. `literal` is the string node.
    ///
    /// `handler` says who handles it: a symbol id, a name to look up after the walk, or
    /// (with `Handler::Next`) the next function declared after an attribute or decorator.
    pub fn add_route(
        &mut self,
        path: &str,
        method: Option<&str>,
        literal: Node<'_>,
        handler: Handler<'_>,
    ) {
        let Some(name) = super::iface::normalize_route(path) else {
            return;
        };
        if name.len() > MAX_NAME_BYTES || path.len() > MAX_NAME_BYTES {
            return;
        }
        // The reference is the literal as written; the row is the whole normalised path.
        let written = string_literal(self, literal).unwrap_or_else(|| path.to_string());
        self.add_ref("route", &written, literal);
        let (sym, handler_name) = match handler {
            Handler::Sym(id) => (Some(id), None),
            Handler::Named(name) => (None, Some(name.to_string())),
            Handler::Next | Handler::None => (None, None),
        };
        let api = self.apis.len();
        self.apis.push(Api {
            kind: "route".to_string(),
            role: "provides".to_string(),
            name,
            method: method.map(|m| m.to_ascii_uppercase()),
            source: "annotation".to_string(),
            sym,
            line: Some(literal.start_position().row as u32 + 1),
        });
        self.api_notes
            .push((literal.start_byte() as u32, handler_name));
        if matches!(handler, Handler::Next) {
            // The attribute or decorator is a sibling of the function it stands on.
            let depth = self.depth();
            self.pending_routes.push(PendingRoute { api, depth });
        }
    }

    fn visit(&mut self, node: Node<'t>, field: Option<&'t str>, rules: &Rules) -> Flow {
        let depth = self.depth() as usize;
        if has(rules.comments, node.kind()) {
            self.see_comment(node, depth);
            return Flow::Skip;
        }
        if !node.is_named() {
            return Flow::Skip;
        }
        self.current = Some(node);
        self.see_grpc_literal(node);
        if has(rules.transparent, node.kind()) {
            // An attribute between a doc comment and its declaration keeps the run alive.
            if let Some(Some(run)) = self.doc_runs.get_mut(depth) {
                run.end_row = last_row(node);
            }
            self.doc_here = None;
            return (rules.enter)(self, node, field);
        }
        self.doc_here = match self.doc_runs.get_mut(depth).and_then(Option::take) {
            Some(run) if run.end_row + 1 >= node.start_position().row => Some(run),
            _ => None,
        };
        if has(rules.wrappers, node.kind())
            && let Some(doc) = self.doc_here.take()
        {
            self.carry_doc = Some((doc, depth as u32));
        }
        let flow = (rules.enter)(self, node, field);
        self.doc_here = None;
        // A route attribute that no function took belongs to nothing.
        self.pending_routes.retain(|p| p.depth as usize != depth);
        flow
    }

    /// A string that is a full gRPC method name (`/pkg.Service/Method`) is a call of
    /// that service wherever it stands: generated stubs and hand-written invocations
    /// both carry it as a literal.
    fn see_grpc_literal(&mut self, node: Node<'_>) {
        let len = node.end_byte().saturating_sub(node.start_byte());
        if !(8..=MAX_NAME_BYTES).contains(&len) || !is_string_kind(node.kind()) {
            return;
        }
        if let Some(literal) = string_literal(self, node)
            && super::iface::is_grpc_method(&literal)
        {
            self.add_ref("client_url", &literal, node);
        }
    }

    fn see_comment(&mut self, node: Node<'_>, depth: usize) {
        let text = self.text(node);
        // Rust's inner doc comments describe what they are inside of, not what follows.
        let inner_doc = self.lang == "rust" && (text.starts_with("//!") || text.starts_with("/*!"));
        if inner_doc || !self.starts_its_line(node) {
            if let Some(run) = self.doc_runs.get_mut(depth) {
                *run = None;
            }
            return;
        }
        let mut end = node.end_byte();
        while end > node.start_byte() && matches!(self.src.get(end - 1), Some(b'\n' | b'\r')) {
            end -= 1;
        }
        if self.doc_runs.len() <= depth {
            self.doc_runs.resize(depth + 1, None);
        }
        let start_row = node.start_position().row;
        let run = match self.doc_runs[depth] {
            Some(run) if run.end_row + 1 >= start_row => DocRun {
                start_byte: run.start_byte,
                end_byte: end as u32,
                end_row: last_row(node),
            },
            _ => DocRun {
                start_byte: node.start_byte() as u32,
                end_byte: end as u32,
                end_row: last_row(node),
            },
        };
        self.doc_runs[depth] = Some(run);
    }

    /// True when only blanks stand before the node on its line.
    fn starts_its_line(&self, node: Node<'_>) -> bool {
        let start = node.start_byte().min(self.src.len());
        self.src[..start]
            .iter()
            .rev()
            .take_while(|b| **b != b'\n')
            .all(|b| *b == b' ' || *b == b'\t' || *b == b'\r')
    }

    /// Called when the walk is done with the node at the current depth.
    fn leave(&mut self) {
        let depth = self.depth();
        while self.scopes.last().is_some_and(|s| s.depth == depth) {
            self.scopes.pop();
        }
        // Comment runs among this node's children end with it.
        self.doc_runs.truncate(depth as usize + 1);
        if self.carry_doc.is_some_and(|(_, d)| d == depth) {
            self.carry_doc = None;
        }
        self.pending_routes.retain(|p| p.depth <= depth);
    }

    /// Walks the tree and returns what was found.
    pub fn run(mut self, tree: &'t Tree, rules: &Rules) -> Walked {
        let root = tree.root_node();
        let mut cursor = root.walk();
        'walk: loop {
            let node = cursor.node();
            let flow = self.visit(node, cursor.field_name(), rules);
            if flow == Flow::Descend && cursor.goto_first_child() {
                self.ancestors.push(node);
                continue;
            }
            loop {
                self.leave();
                if cursor.goto_next_sibling() {
                    break;
                }
                if !cursor.goto_parent() {
                    break 'walk;
                }
                self.ancestors.pop();
            }
        }
        self.finish(root.has_error())
    }

    fn finish(mut self, has_error: bool) -> Walked {
        // Parents that were not symbols during the walk: `impl Type` finds `struct Type`.
        // The first type-like symbol of that qualified name in file order wins.
        for id in 0..self.syms.len() {
            let Some(wanted) = self.virt_parent[id].take() else {
                continue;
            };
            self.syms[id].parent = self
                .syms
                .iter()
                .position(|s| s.qname == wanted && is_container_kind(&s.kind))
                .filter(|p| *p != id)
                .map(|p| p as u32);
        }
        // Handlers named in a registration call: the first function of that name.
        for (api, (_, name)) in self.apis.iter_mut().zip(&self.api_notes) {
            let Some(name) = name else { continue };
            if api.sym.is_none() {
                api.sym = self
                    .syms
                    .iter()
                    .position(|s| {
                        &s.name == name && matches!(s.kind.as_str(), "function" | "method")
                    })
                    .map(|p| p as u32);
            }
        }
        // File order. A chain of calls is visited outermost first, which is last in the
        // file; rows of one literal keep the order they were found in.
        let mut apis: Vec<(u32, Api)> = self
            .api_notes
            .iter()
            .map(|(at, _)| *at)
            .zip(std::mem::take(&mut self.apis))
            .collect();
        apis.sort_by_key(|(at, _)| *at);
        self.apis = apis.into_iter().map(|(_, api)| api).collect();
        // Symbols are found in file order; references of one statement may not be.
        self.refs.sort_by(|a, b| {
            (a.start_byte, a.end_byte, &a.kind, &a.name).cmp(&(
                b.start_byte,
                b.end_byte,
                &b.kind,
                &b.name,
            ))
        });
        self.refs.dedup();
        Walked {
            parse: if has_error || self.capped {
                ParseStatus::Partial
            } else {
                ParseStatus::Ok
            },
            syms: self.syms,
            refs: self.refs,
            apis: self.apis,
        }
    }
}

/// Who handles a route.
#[derive(Clone, Copy, Debug)]
pub(crate) enum Handler<'s> {
    /// A symbol already added.
    Sym(u32),
    /// A function named in the registration, looked up after the walk.
    Named(&'s str),
    /// The next function declared after the attribute or decorator being visited.
    Next,
    None,
}

pub(crate) struct Walked {
    pub parse: ParseStatus,
    pub syms: Vec<Sym>,
    pub refs: Vec<Ref>,
    pub apis: Vec<Api>,
}

fn has(list: &[&str], kind: &str) -> bool {
    list.contains(&kind)
}

fn is_container_kind(kind: &str) -> bool {
    matches!(
        kind,
        "class" | "struct" | "enum" | "interface" | "trait" | "type" | "module"
    )
}

/// The row of the last line a node occupies. A node that ends with its line break (a
/// line comment in some grammars) ends on the line before.
fn last_row(node: Node<'_>) -> usize {
    let end = node.end_position();
    if end.column == 0 && end.row > node.start_position().row {
        end.row - 1
    } else {
        end.row
    }
}

/// 1-based last line of a node.
pub(crate) fn end_line(node: Node<'_>) -> u32 {
    last_row(node) as u32 + 1
}

/// Collapses whitespace, drops a trailing `:` or `{`, and cuts at
/// [`MAX_SIGNATURE_BYTES`].
pub(crate) fn signature_text(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len().min(MAX_SIGNATURE_BYTES + 8));
    let mut cut = false;
    for word in raw.split_whitespace() {
        if !out.is_empty() {
            out.push(' ');
        }
        for c in word.chars() {
            if out.len() + c.len_utf8() > MAX_SIGNATURE_BYTES {
                cut = true;
                break;
            }
            out.push(c);
        }
        if cut {
            break;
        }
    }
    if cut {
        let trimmed = out.trim_end().len();
        out.truncate(trimmed);
        out.push('…');
        return out;
    }
    for suffix in [":", "{", "="] {
        if let Some(stripped) = out.strip_suffix(suffix) {
            let trimmed = stripped.trim_end().len();
            out.truncate(trimmed);
            break;
        }
    }
    out
}

/// Removes every whitespace character: `a :: b` and `a::b` are one name.
pub(crate) fn compact(text: &str) -> String {
    text.chars().filter(|c| !c.is_whitespace()).collect()
}

/// The named children of a node.
pub(crate) fn named_children<'t>(node: Node<'t>) -> Vec<Node<'t>> {
    let mut cursor = node.walk();
    node.named_children(&mut cursor).collect()
}

/// The content of a string literal node without its quotes, when it is a plain literal
/// or a template whose substitutions can be written as `{}`. `None` for anything that is
/// not a string.
///
/// Works across the grammars: the content is whatever lies between the first and the last
/// quote character of the node's text, with interpolations replaced.
pub(crate) fn string_literal(w: &Walker<'_, '_>, node: Node<'_>) -> Option<String> {
    let kind = node.kind();
    if !is_string_kind(kind) {
        return None;
    }
    let text = w.text(node);
    if text.len() > 4 * MAX_NAME_BYTES {
        return None;
    }
    // Prefix letters (Python `f`, `rb`; Rust `r#`; C# `$@`) come before the first quote.
    let open = text.find(['"', '\'', '`'])?;
    let prefix = &text[..open];
    let quote = text[open..].chars().next()?;
    let body = &text[open + quote.len_utf8()..];
    // Triple-quoted Python strings.
    let body = body
        .strip_prefix(&format!("{quote}{quote}"))
        .unwrap_or(body);
    let close = body.find(quote).unwrap_or(body.len());
    let content = &body[..close];
    if content.contains('\n') {
        return None;
    }
    let interpolated = kind == "template_string"
        || kind == "interpolated_string_expression"
        || prefix.contains('f')
        || prefix.contains('F')
        || prefix.contains('$');
    Some(if interpolated {
        replace_interpolations(content)
    } else {
        content.to_string()
    })
}

fn is_string_kind(kind: &str) -> bool {
    matches!(
        kind,
        "string"
            | "string_literal"
            | "interpreted_string_literal"
            | "raw_string_literal"
            | "template_string"
            | "concatenated_string"
            | "verbatim_string_literal"
            | "interpolated_string_expression"
    )
}

/// `${id}` and `{id}` become `{}`.
fn replace_interpolations(content: &str) -> String {
    let mut out = String::with_capacity(content.len());
    let mut depth = 0u32;
    let mut chars = content.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '$' if depth == 0 && chars.peek() == Some(&'{') => {}
            '{' => {
                if depth == 0 {
                    out.push_str("{}");
                }
                depth += 1;
            }
            '}' if depth > 0 => depth -= 1,
            _ if depth == 0 => out.push(c),
            _ => {}
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn signatures_are_collapsed_and_cut() {
        assert_eq!(
            signature_text("pub fn  price(\n    &self,\n) -> u32 "),
            "pub fn price( &self, ) -> u32"
        );
        assert_eq!(signature_text("def f(a):"), "def f(a)");
        assert_eq!(signature_text("class A {"), "class A");
        assert_eq!(signature_text("  "), "");
        let long = "x".repeat(1000);
        let cut = signature_text(&long);
        assert!(cut.ends_with('…'));
        assert_eq!(cut.len(), MAX_SIGNATURE_BYTES + '…'.len_utf8());
        // Never cut inside a character.
        let wide = "é".repeat(600);
        let cut = signature_text(&wide);
        assert!(cut.ends_with('…'));
        assert!(cut.len() <= MAX_SIGNATURE_BYTES + '…'.len_utf8());
    }

    #[test]
    fn interpolations_become_placeholders() {
        assert_eq!(replace_interpolations("/v1/users/${id}"), "/v1/users/{}");
        assert_eq!(replace_interpolations("/v1/{a}/x/{b.c}"), "/v1/{}/x/{}");
        assert_eq!(replace_interpolations("/v1/${a[{}]}/x"), "/v1/{}/x");
        assert_eq!(replace_interpolations("/plain"), "/plain");
        assert_eq!(compact("a :: b\n::c"), "a::b::c");
    }

    #[test]
    fn a_parse_stops_at_the_size_cap() {
        let big = vec![b' '; MAX_PARSE_BYTES + 1];
        assert!(parse("rust", &big).is_none());
        assert!(parse("cobol", b"x").is_none());
        assert!(parse("rust", b"fn main() {}").is_some());
    }

    #[test]
    fn a_parse_stops_when_its_budget_runs_out() {
        let source: String = (0..5000)
            .map(|i| format!("fn f{i}() {{ g({i}); }}\n"))
            .collect();
        assert!(parse("rust", source.as_bytes()).is_some());
        assert!(parse_with_budget("rust", source.as_bytes(), 3).is_none());
        // The same budget always stops at the same place: twice none, never a tree.
        assert!(parse_with_budget("rust", source.as_bytes(), 3).is_none());
    }
}
