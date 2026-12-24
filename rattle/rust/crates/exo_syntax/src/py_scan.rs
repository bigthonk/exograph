//! The Python scanner: logical lines to blocks, definitions and their extents.
//!
//! Blocks are a stack of indentation widths, as in the reference's grammar, so no
//! nesting can use the call stack. A definition ends with the last statement of its
//! block. Comments follow the grammar's rule: a comment after the last statement of a
//! block still belongs to the block when it is indented at least as far, and a comment
//! at the end of a block's last line belongs to it too.
//!
//! As in the reference: a decorated definition starts at its first decorator; a
//! function in a class is a `method`; a plain `name = value` or `name: type` at module
//! or class level is a `const` (all capitals), a `var` or a `field`; a docstring is the
//! doc span and wins over a comment above.

use crate::model::SymKind;
use crate::out::{Comment, Decl, DocRun, Out, ScopeKind};
use crate::py_lex::{Kind, Line, Tok, lex};
use crate::text::{at, sub};

/// An open block: the lines indented this far.
struct Block {
    indent: u32,
    /// The definition whose body this is.
    sym: Option<u32>,
    pops_scope: bool,
}

/// The decorators read so far above a definition.
#[derive(Clone, Copy)]
struct Decorated {
    start: u32,
    /// The doc of the comments above the first decorator.
    outer: Option<(u32, u32)>,
}

/// What a line leaves for the lines after it.
pub(crate) enum After {
    Nothing,
    /// A definition whose body is the indented block that follows.
    Body {
        sym: Option<u32>,
        pops_scope: bool,
    },
    /// A definition written on one line: it ends with the line.
    Inline {
        sym: Option<u32>,
        pops_scope: bool,
    },
}

pub(crate) struct Py<'o, 'a> {
    pub out: &'o mut Out<'a>,
    pub src: &'a [u8],
    pub toks: Vec<Tok>,
    pub mate: Vec<u32>,
    pub lines: Vec<Line>,
    pub comments: Vec<Comment>,
    /// How deep in f-strings this scanner reads.
    pub fstring_depth: u32,
    decorated: Option<Decorated>,
}

pub(crate) fn scan(out: &mut Out<'_>) {
    let lexed = lex(out.src, 0, out.src.len());
    if lexed.broken {
        out.partial = true;
    }
    let src = out.src;
    let mut py = Py {
        out,
        src,
        toks: lexed.toks,
        mate: lexed.mate,
        lines: lexed.lines,
        comments: lexed.comments,
        fstring_depth: 0,
        decorated: None,
    };
    py.run();
}

impl<'o, 'a> Py<'o, 'a> {
    /// A scanner over the tokens of one stretch of the source (an f-string's
    /// replacement field), writing to the same rows.
    pub fn nested<'s>(&'s mut self, from: usize, to: usize) -> Py<'s, 'a> {
        let lexed = lex(self.src, from, to);
        Py {
            out: &mut *self.out,
            src: self.src,
            toks: lexed.toks,
            mate: lexed.mate,
            lines: lexed.lines,
            comments: Vec::new(),
            fstring_depth: self.fstring_depth + 1,
            decorated: None,
        }
    }

    pub fn n(&self) -> usize {
        self.toks.len()
    }

    pub fn kind(&self, i: usize) -> Option<Kind> {
        self.toks.get(i).map(|tok| tok.kind)
    }

    pub fn start(&self, i: usize) -> u32 {
        match self.toks.get(i) {
            Some(tok) => tok.start,
            None => self.src.len() as u32,
        }
    }

    pub fn end(&self, i: usize) -> u32 {
        match self.toks.get(i) {
            Some(tok) => tok.end,
            None => self.src.len() as u32,
        }
    }

    pub fn text(&self, i: usize) -> &'a [u8] {
        match self.toks.get(i) {
            Some(tok) => sub(self.src, tok.start as usize, tok.end as usize),
            None => &[],
        }
    }

    pub fn is_op(&self, i: usize, op: &[u8]) -> bool {
        self.kind(i) == Some(Kind::Op) && self.text(i) == op
    }

    pub fn is_open(&self, i: usize, byte: u8) -> bool {
        self.kind(i) == Some(Kind::Open) && at(self.src, self.start(i) as usize) == byte
    }

    pub fn is_name(&self, i: usize) -> bool {
        self.kind(i) == Some(Kind::Name)
    }

    pub fn is_word(&self, i: usize, word: &[u8]) -> bool {
        self.is_name(i) && self.text(i) == word
    }

    /// A name that is not a keyword.
    pub fn is_ident(&self, i: usize) -> bool {
        self.is_name(i) && !is_keyword(self.text(i))
    }

    /// The token that closes the bracket at `i`, or `limit` when it is past it.
    pub fn close_of(&self, i: usize, limit: usize) -> usize {
        match self.mate.get(i) {
            Some(m) if (*m as usize) > i && (*m as usize) < limit => *m as usize,
            _ => limit,
        }
    }

    /// The first token at or after `from`, before `to` and outside brackets, for which
    /// `is_op(.., op)` holds; `to` when there is none.
    pub fn find_op(&self, from: usize, to: usize, op: &[u8]) -> usize {
        let mut p = from;
        while p < to {
            if self.kind(p) == Some(Kind::Open) {
                p = self.close_of(p, to);
            } else if self.is_op(p, op) {
                return p;
            }
            p += 1;
        }
        to
    }

    /// Where a block ends when comment `index` is the last thing in it: after the
    /// comment, and after the carriage return of its line end, as in the reference's
    /// grammar.
    fn block_end_at(&self, index: usize) -> u32 {
        let end = match self.comments.get(index) {
            Some(comment) => comment.end,
            None => return self.src.len() as u32,
        };
        if at(self.src, end as usize) == b'\r' {
            end + 1
        } else {
            end
        }
    }

    fn run(&mut self) {
        let mut blocks: Vec<Block> = Vec::new();
        blocks.push(Block {
            indent: 0,
            sym: None,
            pops_scope: false,
        });
        // Where the last statement read, or a comment that belongs to its block, ends.
        let mut last_end: u32 = 0;
        let mut after = After::Nothing;
        let mut inner_run: Option<DocRun> = None;
        let mut next_comment = 0;
        let mut li = 0;
        while li <= self.lines.len() {
            let at_end = li == self.lines.len();
            let (first, indent) = match self.lines.get(li) {
                Some(line) => (line.first as usize, line.indent),
                None => (self.n(), 0),
            };
            // The comments between the last line and this one.
            while next_comment < self.comments.len()
                && (self.comments[next_comment].before_tok as usize) < first
            {
                next_comment += 1;
            }
            let from = next_comment;
            while next_comment < self.comments.len()
                && self.comments[next_comment].before_tok as usize == first
            {
                next_comment += 1;
            }
            let mut comment = from;
            let top = match blocks.last() {
                Some(block) => block.indent,
                None => 0,
            };
            let mut run: Option<DocRun> = None;
            if indent > top && !at_end {
                // A new block. What `after` holds is the definition it is the body of;
                // comments before its first statement are outside it.
                let (sym, pops_scope) = match after {
                    After::Body { sym, pops_scope } => (sym, pops_scope),
                    _ => (None, false),
                };
                blocks.push(Block {
                    indent,
                    sym,
                    pops_scope,
                });
                comment = next_comment;
                self.decorated = None;
            } else {
                if let After::Body { pops_scope, .. } = after {
                    // A header with no block under it.
                    if pops_scope {
                        self.out.pop_scope();
                    }
                }
                // Blocks that end before this line. A comment that is indented as far as
                // the innermost open block is still inside it.
                loop {
                    let current = match blocks.last() {
                        Some(block) => block.indent,
                        None => 0,
                    };
                    if indent >= current || blocks.len() <= 1 {
                        break;
                    }
                    if comment < next_comment && self.comments[comment].indent >= current {
                        last_end = self.block_end_at(comment);
                        comment += 1;
                    } else if let Some(block) = blocks.pop() {
                        self.decorated = None;
                        if let Some(sym) = block.sym {
                            self.out.set_end(sym, last_end);
                        }
                        if block.pops_scope {
                            self.out.pop_scope();
                        }
                    }
                }
                if self.decorated.is_some() {
                    run = inner_run;
                }
            }
            after = After::Nothing;
            while comment < next_comment {
                self.out.see_comment(&mut run, &self.comments[comment]);
                comment += 1;
            }
            if at_end {
                break;
            }
            let line_end = match self.lines.get(li) {
                Some(line) => line.end as usize,
                None => self.n(),
            };
            let result = self.line(first, line_end, li, &mut run);
            inner_run = run;
            last_end = self.end(line_end.saturating_sub(1));
            // A comment at the end of the line belongs to the block the line ends.
            let mut trailing = next_comment;
            while trailing < self.comments.len()
                && (self.comments[trailing].before_tok as usize) <= line_end
            {
                if self.comments[trailing].before_tok as usize == line_end {
                    last_end = self.block_end_at(trailing);
                }
                trailing += 1;
            }
            match result {
                After::Inline { sym, pops_scope } => {
                    if let Some(sym) = sym {
                        self.out.set_end(sym, last_end);
                    }
                    if pops_scope {
                        self.out.pop_scope();
                    }
                }
                other => after = other,
            }
            li += 1;
        }
    }

    /// One logical line, tokens `first..end`. `run` is the run of comments above it; a
    /// decorator leaves the run for the lines below.
    fn line(&mut self, first: usize, end: usize, li: usize, run: &mut Option<DocRun>) -> After {
        if self.is_op(first, b"@") {
            let start = self.start(first);
            match self.decorated {
                None => {
                    self.decorated = Some(Decorated {
                        start,
                        outer: self.out.doc_span(*run, start),
                    });
                    *run = None;
                }
                Some(_) => {
                    // A decorator keeps the comments above it alive.
                    if let Some(alive) = run.as_mut() {
                        alive.end_line =
                            self.out.end_line_of(start, self.end(end.saturating_sub(1)));
                    }
                }
            }
            self.expression(first + 1, end);
            self.route_decorator(first + 1, end);
            return After::Nothing;
        }
        let keyword = if self.is_word(first, b"async") && self.is_word(first + 1, b"def") {
            first + 1
        } else {
            first
        };
        let is_def = self.is_word(keyword, b"def");
        let is_class = self.is_word(keyword, b"class");
        if (is_def || is_class) && self.is_name(keyword + 1) {
            let decorated = self.decorated.take();
            return self.definition(first, keyword, end, li, decorated, *run, is_class);
        }
        self.decorated = None;
        self.out.drop_pending_routes();
        *run = None;
        if self.is_compound(first, end) {
            let colon = self.header_colon(first, end);
            if self.is_word(first, b"case") {
                // A pattern is not code; its guard is.
                let guard = self.find_word(first + 1, colon, b"if");
                self.expression(guard, colon);
            } else {
                self.expression(first, colon);
            }
            self.statements(colon + 1, end);
        } else {
            self.statements(first, end);
        }
        After::Nothing
    }

    /// `def name[T](params) -> T:` or `class Name[T](bases):`, with its body on the
    /// line or in the block below.
    #[allow(clippy::too_many_arguments)]
    fn definition(
        &mut self,
        first: usize,
        keyword: usize,
        end: usize,
        li: usize,
        decorated: Option<Decorated>,
        run: Option<DocRun>,
        is_class: bool,
    ) -> After {
        let name = keyword + 1;
        let mut p = name + 1;
        let mut type_params = None;
        if self.is_open(p, b'[') {
            type_params = Some(p);
            p = self.close_of(p, end) + 1;
        }
        let mut params = None;
        if self.is_open(p, b'(') {
            params = Some(p);
            p = self.close_of(p, end) + 1;
        }
        let colon = self.find_op(p, end, b":");
        let decl_start = self.start(first);
        let start = match decorated {
            Some(d) => d.start,
            None => decl_start,
        };
        let mut doc = self.out.doc_span(run, decl_start);
        if doc.is_none()
            && let Some(d) = decorated
        {
            doc = d.outer;
        }
        // Where the body starts: on this line, or in the block below.
        let indent = match self.lines.get(li) {
            Some(line) => line.indent,
            None => 0,
        };
        let inline = colon + 1 < end;
        let below = match self.lines.get(li + 1) {
            Some(next) if next.indent > indent => Some(next.first as usize),
            _ => None,
        };
        let header_end = self.end(end.saturating_sub(1));
        let body = if inline {
            Some(colon + 1)
        } else if colon < end {
            below
        } else {
            None
        };
        let sig_end = match body {
            Some(body) => self.start(body),
            None => header_end,
        };
        let kind = if is_class {
            SymKind::Class
        } else if self.out.in_type() {
            SymKind::Method
        } else {
            SymKind::Function
        };
        let scope = if is_class {
            ScopeKind::Type
        } else {
            ScopeKind::Func
        };
        let sym = self.out.add_sym(Decl {
            kind,
            name: self.text(name),
            start,
            end: header_end,
            sig_start: decl_start,
            sig_end,
            doc,
            scope: Some(scope),
        });
        if let (Some(sym), Some(body)) = (sym, body) {
            self.docstring(sym, body);
        }
        // The header: type parameters, parameters or bases, the return type.
        if let Some(open) = type_params {
            self.type_refs(open + 1, self.close_of(open, end));
        }
        if let Some(open) = params {
            let close = self.close_of(open, end);
            if is_class {
                self.bases(open, close);
            } else {
                self.parameters(open, close);
            }
        }
        let arrow = self.find_op(p, colon, b"->");
        if arrow < colon {
            self.type_refs(arrow + 1, colon);
        }
        let pops_scope = sym.is_some();
        if inline {
            self.statements(colon + 1, end);
            return After::Inline { sym, pops_scope };
        }
        After::Body { sym, pops_scope }
    }

    /// A docstring: the first statement of a body, when it is a string.
    fn docstring(&mut self, sym: u32, body: usize) {
        if self.kind(body) != Some(Kind::Str) {
            return;
        }
        let mut last = body;
        while self.kind(last + 1) == Some(Kind::Str) {
            last += 1;
        }
        let ends = match self.kind(last + 1) {
            Some(Kind::Newline) | None => true,
            Some(Kind::Op) => self.is_op(last + 1, b";") || self.is_op(last + 1, b","),
            _ => false,
        };
        if ends {
            self.out.set_doc(sym, self.start(body), self.end(last));
        }
    }

    /// The simple statements in tokens `from..to`, separated by `;`.
    pub fn statements(&mut self, from: usize, to: usize) {
        let mut p = from;
        while p < to {
            let semi = self.find_op(p, to, b";");
            if semi > p {
                self.statement(p, semi);
            }
            p = semi + 1;
        }
    }

    /// True when the line is the header of a compound statement.
    fn is_compound(&self, first: usize, end: usize) -> bool {
        if !self.is_name(first) {
            return false;
        }
        let word = self.text(first);
        if matches!(
            word,
            b"if"
                | b"elif"
                | b"else"
                | b"for"
                | b"while"
                | b"with"
                | b"try"
                | b"except"
                | b"finally"
                | b"async"
        ) {
            return true;
        }
        if word == b"match" || word == b"case" {
            // Soft keywords: a statement only when a subject follows and the line has
            // its colon.
            let second_is_operator = self.kind(first + 1) == Some(Kind::Op)
                && !matches!(self.text(first + 1), b"-" | b"*" | b"~" | b"+");
            return !second_is_operator
                && self.kind(first + 1) != Some(Kind::Newline)
                && self.header_colon(first, end) < end;
        }
        false
    }

    /// The `:` that ends a compound statement's header: the first outside brackets
    /// that does not belong to a `lambda`.
    fn header_colon(&self, first: usize, end: usize) -> usize {
        let mut lambdas: u32 = 0;
        let mut p = first;
        while p < end {
            if self.kind(p) == Some(Kind::Open) {
                p = self.close_of(p, end);
            } else if self.is_word(p, b"lambda") {
                lambdas += 1;
            } else if self.is_op(p, b":") {
                if lambdas == 0 {
                    return p;
                }
                lambdas -= 1;
            }
            p += 1;
        }
        end
    }

    /// The first `word` in `from..to` outside brackets, or `to`.
    fn find_word(&self, from: usize, to: usize, word: &[u8]) -> usize {
        let mut p = from;
        while p < to {
            if self.kind(p) == Some(Kind::Open) {
                p = self.close_of(p, to);
            } else if self.is_word(p, word) {
                return p;
            }
            p += 1;
        }
        to
    }
}

pub(crate) fn is_keyword(word: &[u8]) -> bool {
    matches!(
        word,
        b"False"
            | b"None"
            | b"True"
            | b"and"
            | b"as"
            | b"assert"
            | b"async"
            | b"await"
            | b"break"
            | b"class"
            | b"continue"
            | b"def"
            | b"del"
            | b"elif"
            | b"else"
            | b"except"
            | b"finally"
            | b"for"
            | b"from"
            | b"global"
            | b"if"
            | b"import"
            | b"in"
            | b"is"
            | b"lambda"
            | b"nonlocal"
            | b"not"
            | b"or"
            | b"pass"
            | b"raise"
            | b"return"
            | b"try"
            | b"while"
            | b"with"
            | b"yield"
    )
}
