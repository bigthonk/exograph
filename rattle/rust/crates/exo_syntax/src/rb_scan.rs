//! Ruby, as `lang_ruby.rs` reads it: classes and modules (`class A::B` is `A.B`),
//! methods, constants assigned outside methods, `attr_accessor` fields, `require`
//! imports, superclass and `include` type references, routes, and calls.
//!
//! Ruby has no token that could be told from its bytes alone: `/` divides or opens a
//! regular expression, `foo -1` passes an argument where `foo - 1` subtracts, a name
//! is a call only when arguments, parentheses, a block or a receiver say so. The
//! reference grammar settles each case from what the parser expects and from the
//! blanks around the token; this scanner keeps the same two facts while it reads:
//! whether an operand is expected (`val`), and whether the operand may be a call
//! without parentheses (`cmd`, the grammar's `_expression` against its `_arg`).
//!
//! One pass, one stack of frames (brackets, blocks, `end`-closed constructs, the
//! arguments of a command call, interpolations), no recursion.

use crate::model::{RefKind, SymKind};
use crate::out::{Comment, Decl, DocRun, Handler, MAX_NAME_BYTES, Out, ScopeKind};
use crate::rb_lex::{
    Lit, char_end, ends_command, global_end, heredoc, heredoc_ends, ident_end, is_blank,
    is_ident_start, is_keyword, is_space, no_lit, number_end, operator_end, percent, symbol_end,
};
use crate::route::{http_method, is_client_call, is_grpc_method, normalize_route};
use crate::text::{at, push_bytes, push_compact, string_literal, sub};

/// More frames than this are not opened: the rest of the file is not read.
const MAX_FRAMES: usize = 10_000;

const NONE: u32 = u32::MAX;

// Frame kinds.
const K_TOP: u8 = 0;
/// `( statements )`.
const K_PAREN: u8 = 1;
/// The parenthesised arguments of a call.
const K_ARGS: u8 = 2;
/// `[ ... ]`: an array or an element reference.
const K_INDEX: u8 = 3;
const K_HASH: u8 = 4;
/// `{ ... }` as a block.
const K_BLOCK: u8 = 5;
/// `#{ ... }` in a literal.
const K_INTERP: u8 = 6;
/// The arguments of a call without parentheses.
const K_CMD: u8 = 7;
/// `( ... )` as the parameters of a method or a lambda.
const K_PARAMS: u8 = 8;
/// `| ... |`.
const K_BARS: u8 = 9;
/// The parameters of a method without parentheses.
const K_BARE: u8 = 10;
/// Something an `end` closes.
const K_KW: u8 = 11;

const W_NONE: u8 = 0;
const W_CLASS: u8 = 1;
const W_DEF: u8 = 2;
const W_IF: u8 = 3;
const W_LOOP: u8 = 4;
const W_OTHER: u8 = 5;
const W_DO: u8 = 6;

// What the operand read last is, for the name of a call on it.
const C_NONE: u8 = 0;
const C_IDENT: u8 = 1;
const C_CONST: u8 = 2;
const C_SCOPE: u8 = 3;
const C_SELF: u8 = 4;
const C_OTHER: u8 = 5;

// What follows a name.
const F_NONE: u8 = 0;
const F_PAREN: u8 = 1;
const F_BLOCK: u8 = 2;
const F_ARGS: u8 = 3;

// What the arguments of a call are read for.
const S_NONE: u8 = 0;
/// `attr_accessor :a, :b` in a class: fields.
const S_ATTR: u8 = 1;
/// `include A, B`: types.
const S_TYPES: u8 = 2;
/// `require "x"`.
const S_IMPORT: u8 = 3;
/// `require_relative "x"`.
const S_RELATIVE: u8 = 4;
/// A call whose first argument starts with a quote: a client call, perhaps.
const S_CLIENT: u8 = 5;
/// The same for a name that is an HTTP method: a route when the string is a path, and
/// then no call.
const S_ROUTE: u8 = 6;

const A_NONE: u8 = 0;
const A_STR: u8 = 1;
const A_SYM: u8 = 2;
const A_OTHER: u8 = 3;

// Headers of `class`, `module` and `def`.
const H_NONE: u8 = 0;
/// Before the line break or `;` that ends the header.
const H_OPEN: u8 = 1;
/// After it: the next token starts the body, and the signature ends there.
const H_BODY: u8 = 2;

const P_CONST: u8 = 0;
const P_DEF: u8 = 1;

struct Frame {
    kind: u8,
    kw: u8,
    start: u32,
    /// The state outside, to return to.
    s_cmd: bool,
    s_assign: bool,
    s_mlhs: bool,
    s_pat: bool,
    s_lam: bool,
    s_tern: u32,
    /// Where the operand that this frame ends started.
    cs_after: u32,
    sym: Option<u32>,
    scopes: u32,
    doc: Option<(u32, u32)>,
    /// No statement of a body was read yet: a comment before it is not its doc.
    first: bool,
    header: u8,
    /// The superclass starts here.
    superclass: u32,
    /// A loop whose `do` or line break is still to come.
    cond: bool,
    /// The condition of an `if`, a `when` or a `rescue` is being read: when a line
    /// break ends it, the comment after it is not the doc of the first statement.
    clause: bool,
    is_for: bool,
    /// `|` would open the parameters of this block.
    params_ok: bool,
    /// This parameter list belongs to a `def`.
    def_params: bool,
    run: Option<DocRun>,
    lit: Lit,
    special: u8,
    args: u32,
    arg_start: u32,
    arg_kind: u8,
    arg_end: u32,
    name_start: u32,
    name_end: u32,
    full: String,
}

struct Pend {
    kind: u8,
    sym: u32,
    depth: usize,
    start: u32,
    doc: Option<(u32, u32)>,
}

/// The state of the statement a here document stands in, kept while its body is read.
#[derive(Clone, Copy)]
struct State {
    val: bool,
    cmd: bool,
    arg0: bool,
    assign: bool,
    mlhs: bool,
    pat: bool,
    lam: bool,
    tern: u32,
    stmt: bool,
    ck: u8,
    cs: u32,
    last_end: u32,
    dot: u8,
}

struct R<'a, 'o> {
    out: &'o mut Out<'a>,
    src: &'a [u8],
    pos: usize,
    frames: Vec<Frame>,
    pend: Vec<Pend>,
    heredocs: Vec<Lit>,
    here_at: usize,
    /// Bodies of here documents being read, counting those left for an interpolation.
    here_open: u32,
    here_state: Vec<State>,
    /// An operand is expected.
    val: bool,
    /// The operand may be a call without parentheses.
    cmd: bool,
    /// At the start of an argument: `name:` is the key of a pair.
    arg0: bool,
    /// After `=` in this statement.
    assign: bool,
    /// A `,` stood before any `=` in this statement.
    mlhs: bool,
    /// In a pattern of `in`.
    pat: bool,
    /// After `->`, before its body.
    lam: bool,
    /// How many `?` of this statement wait for their `:`; a line break cannot end the
    /// statement before.
    tern: u32,
    /// The end of the last row.
    reach: u32,
    /// The next token starts a statement.
    stmt: bool,
    stmt_tok: u32,
    stmt_doc: Option<(u32, u32)>,
    ck: u8,
    cs: u32,
    last_end: u32,
    /// Blanks stood before the token being read.
    ws: bool,
    /// 1 after `.` or `&.`, 2 after `::`, 3 after a `::` that starts an operand.
    dot: u8,
    /// The token before was a name with `(` directly after it.
    paren_call: bool,
    next_special: u8,
    next_full: String,
    next_name: (u32, u32),
}

pub(crate) fn scan(out: &mut Out<'_>) {
    let src = out.src;
    let mut r = R {
        out,
        src,
        pos: 0,
        frames: Vec::new(),
        pend: Vec::new(),
        heredocs: Vec::new(),
        here_at: 0,
        here_open: 0,
        here_state: Vec::new(),
        val: true,
        cmd: true,
        arg0: false,
        assign: false,
        mlhs: false,
        pat: false,
        lam: false,
        tern: 0,
        reach: 0,
        stmt: true,
        stmt_tok: NONE,
        stmt_doc: None,
        ck: C_NONE,
        cs: 0,
        last_end: 0,
        ws: false,
        dot: 0,
        paren_call: false,
        next_special: S_NONE,
        next_full: String::new(),
        next_name: (0, 0),
    };
    r.frames.push(new_frame(K_TOP, 0));
    r.run();
}

fn new_frame(kind: u8, start: u32) -> Frame {
    Frame {
        kind,
        kw: W_NONE,
        start,
        s_cmd: true,
        s_assign: false,
        s_mlhs: false,
        s_pat: false,
        s_lam: false,
        s_tern: 0,
        cs_after: start,
        sym: None,
        scopes: 0,
        doc: None,
        first: false,
        header: H_NONE,
        superclass: NONE,
        cond: false,
        clause: false,
        is_for: false,
        params_ok: false,
        def_params: false,
        run: None,
        lit: no_lit(),
        special: S_NONE,
        args: 0,
        arg_start: NONE,
        arg_kind: A_NONE,
        arg_end: 0,
        name_start: 0,
        name_end: 0,
        full: String::new(),
    }
}

/// A call without parentheses may stand in a frame of this kind.
fn allows_cmd(kind: u8) -> bool {
    !matches!(kind, K_HASH | K_PARAMS | K_BARS | K_BARE)
}

/// Line breaks mean nothing in a frame of this kind.
fn is_bracket(kind: u8) -> bool {
    matches!(kind, K_ARGS | K_INDEX | K_HASH | K_PARAMS | K_BARS)
}

/// A frame whose `,` separates arguments.
fn is_list(kind: u8) -> bool {
    matches!(kind, K_ARGS | K_INDEX | K_CMD)
}

fn is_route(path: &[u8]) -> bool {
    match normalize_route(path) {
        Some(name) => name.len() <= MAX_NAME_BYTES && path.len() <= MAX_NAME_BYTES,
        None => false,
    }
}

impl<'a, 'o> R<'a, 'o> {
    fn run(&mut self) {
        let n = self.src.len();
        while self.pos < n {
            let c = self.src[self.pos];
            if c == b'\n' {
                self.newline();
                continue;
            }
            if is_blank(c) {
                self.pos += 1;
                self.ws = true;
                continue;
            }
            if c == b'\\'
                && (at(self.src, self.pos + 1) == b'\n'
                    || (at(self.src, self.pos + 1) == b'\r' && at(self.src, self.pos + 2) == b'\n'))
            {
                self.pos += if at(self.src, self.pos + 1) == b'\n' {
                    2
                } else {
                    3
                };
                self.ws = true;
                continue;
            }
            if c == b'#' {
                self.comment();
                continue;
            }
            if c == b'=' && self.line_start(self.pos) && self.block_comment() {
                continue;
            }
            if self.frames.len() >= MAX_FRAMES {
                self.flag();
                break;
            }
            let before = self.pos;
            let was_paren_call = self.paren_call;
            self.token(c);
            if was_paren_call {
                self.paren_call = self.paren_call && self.pos == before;
            }
            self.ws = false;
            if self.pos == before {
                // Nothing read: never loop on a byte.
                self.pos += 1;
            }
        }
        self.finish();
    }

    fn finish(&mut self) {
        self.pop_cmds();
        if self.frames.len() > 1 {
            self.flag();
        }
        while self.frames.len() > 1 {
            self.pop_frame(true);
        }
        self.end_pending(0, false, false);
    }

    /// The header state of the construct on top, when an `end` closes it.
    fn top_header(&self) -> u8 {
        match self.frames.last() {
            Some(frame) => {
                if frame.kind == K_KW {
                    frame.header
                } else {
                    H_NONE
                }
            }
            None => H_NONE,
        }
    }

    fn save(&self) -> State {
        State {
            val: self.val,
            cmd: self.cmd,
            arg0: self.arg0,
            assign: self.assign,
            mlhs: self.mlhs,
            pat: self.pat,
            lam: self.lam,
            tern: self.tern,
            stmt: self.stmt,
            ck: self.ck,
            cs: self.cs,
            last_end: self.last_end,
            dot: self.dot,
        }
    }

    fn restore(&mut self, state: State) {
        self.val = state.val;
        self.cmd = state.cmd;
        self.arg0 = state.arg0;
        self.assign = state.assign;
        self.mlhs = state.mlhs;
        self.pat = state.pat;
        self.lam = state.lam;
        self.tern = state.tern;
        self.stmt = state.stmt;
        self.ck = state.ck;
        self.cs = state.cs;
        self.last_end = state.last_end;
        self.dot = state.dot;
    }

    fn add_ref(&mut self, kind: RefKind, name: &[u8], start: u32, end: u32) {
        if end > self.reach {
            self.reach = end;
        }
        self.out.add_ref(kind, name, start, end);
    }

    /// Ends a symbol, and never before a row that was read inside it: a construct
    /// that lost its closer still holds what it held.
    fn set_end(&mut self, sym: u32, end: u32) {
        let end = if end > self.reach { end } else { self.reach };
        self.reach = end;
        self.out.set_end(sym, end);
    }

    /// Something the grammar would not accept.
    fn flag(&mut self) {
        self.out.partial = true;
    }

    fn top_kind(&self) -> u8 {
        match self.frames.last() {
            Some(frame) => frame.kind,
            None => K_TOP,
        }
    }

    /// The kind of the nearest frame that is not the argument list of a command call.
    fn base_kind(&self) -> u8 {
        let mut i = self.frames.len();
        while i > 0 {
            i -= 1;
            if self.frames[i].kind != K_CMD {
                return self.frames[i].kind;
            }
        }
        K_TOP
    }

    fn line_start(&self, pos: usize) -> bool {
        pos == 0 || at(self.src, pos - 1) == b'\n'
    }

    // ---- comments ----

    fn comment(&mut self) {
        let start = self.pos;
        let mut end = start;
        while end < self.src.len() && self.src[end] != b'\n' {
            end += 1;
        }
        let mut text_end = end;
        while text_end > start && self.src[text_end - 1] == b'\r' {
            text_end -= 1;
        }
        let mut line_start = true;
        let mut p = start;
        while p > 0 && self.src[p - 1] != b'\n' {
            p -= 1;
            if !matches!(self.src[p], b' ' | b'\t' | b'\r') {
                line_start = false;
            }
        }
        self.see_comment(start, text_end, line_start);
        self.pos = end;
    }

    fn see_comment(&mut self, start: usize, end: usize, line_start: bool) {
        let comment = Comment {
            start: start as u32,
            end: end as u32,
            before_tok: 0,
            line_start,
            inner: false,
            indent: 0,
        };
        // A command call that a line break is about to end is no place of its own.
        let mut i = self.frames.len();
        while i > 1 && self.frames[i - 1].kind == K_CMD {
            i -= 1;
        }
        if i == 0 {
            return;
        }
        let mut run = self.frames[i - 1].run;
        self.out.see_comment(&mut run, &comment);
        self.frames[i - 1].run = run;
    }

    /// `=begin` to the line with the next `=end`. False when this is no such comment.
    fn block_comment(&mut self) -> bool {
        let src = self.src;
        let start = self.pos;
        if sub(src, start, start + 6) != b"=begin" {
            return false;
        }
        let mut p = start + 6;
        while p < src.len() && src[p] != b'\n' {
            p += 1;
        }
        if p >= src.len() {
            return false;
        }
        let mut found = NONE as usize;
        let mut q = p + 1;
        while q + 4 <= src.len() {
            if src[q] == b'=' && src[q + 1] == b'e' && src[q + 2] == b'n' && src[q + 3] == b'd' {
                found = q;
                break;
            }
            q += 1;
        }
        if found == NONE as usize {
            return false;
        }
        let mut end = found + 4;
        while end < src.len() && src[end] != b'\n' {
            end += 1;
        }
        let mut text_end = end;
        while text_end > start && src[text_end - 1] == b'\r' {
            text_end -= 1;
        }
        self.see_comment(start, text_end, true);
        self.pos = end;
        true
    }

    // ---- line breaks and statements ----

    fn newline(&mut self) {
        if self.here_open == 0 && self.here_at < self.heredocs.len() {
            let lit = self.heredocs[self.here_at];
            self.here_at += 1;
            if self.here_at >= self.heredocs.len() {
                self.heredocs.clear();
                self.here_at = 0;
            }
            self.here_open += 1;
            self.here_body(lit, self.pos, false);
            return;
        }
        let header_open = self.top_header() == H_OPEN;
        let bare = self.top_kind() == K_BARE;
        if is_bracket(self.base_kind())
            || (self.val && (!header_open || bare))
            || self.dot != 0
            || self.tern > 0
        {
            self.pos += 1;
            self.ws = true;
            return;
        }
        // The line goes on when the next one starts with `.name` or `&`; a comment
        // puts the question off to its own line break.
        let src = self.src;
        let mut p = self.pos;
        while p < src.len() && is_space(src[p]) {
            p += 1;
        }
        let c = at(src, p);
        if p < src.len() && (c == b'#' || c == b'&' || (c == b'.' && at(src, p + 1) != b'.')) {
            self.pos += 1;
            self.ws = true;
            return;
        }
        self.terminator(self.pos, false);
        self.pos += 1;
    }

    /// The end of a statement at `at`: a line break or a `;`.
    fn terminator(&mut self, at_pos: usize, semi: bool) {
        self.pop_cmds();
        if self.top_kind() == K_BARE {
            self.pop_frame(false);
        }
        let depth = self.frames.len();
        self.end_pending(depth, false, false);
        let mut header = H_NONE;
        if let Some(frame) = self.frames.last_mut()
            && frame.kind == K_KW
        {
            header = frame.header;
            frame.cond = false;
            if frame.clause {
                frame.clause = false;
                frame.first = true;
            }
        }
        if header == H_OPEN {
            self.end_header();
        } else if header == H_BODY && semi {
            self.body_starts(at_pos as u32);
        }
        self.statement_state();
    }

    /// The state at the start of a statement.
    fn statement_state(&mut self) {
        self.val = true;
        self.cmd = allows_cmd(self.top_kind());
        self.arg0 = false;
        self.assign = false;
        self.mlhs = false;
        self.pat = false;
        self.lam = false;
        self.tern = 0;
        self.stmt = true;
        self.ck = C_NONE;
        self.dot = 0;
    }

    /// The header of a `class`, `module` or `def` ended: its signature ends here unless
    /// a body follows, and a superclass that is one name is a type.
    fn end_header(&mut self) {
        let (sym, start, superclass) = match self.frames.last() {
            Some(frame) => (frame.sym, frame.start, frame.superclass),
            None => return,
        };
        if superclass != NONE
            && !self.val
            && (self.ck == C_CONST || self.ck == C_SCOPE)
            && self.cs == superclass
        {
            let mut name = String::new();
            push_compact(&mut name, self.out.text(self.cs, self.last_end));
            self.add_ref(RefKind::Type, name.as_bytes(), self.cs, self.last_end);
        }
        if let Some(sym) = sym {
            self.out.set_signature(sym, start, self.last_end);
        }
        if let Some(frame) = self.frames.last_mut() {
            frame.header = H_BODY;
            frame.superclass = NONE;
        }
    }

    /// The body of the construct on top starts at `at`.
    fn body_starts(&mut self, at_pos: u32) {
        let (sym, start) = match self.frames.last() {
            Some(frame) => (frame.sym, frame.start),
            None => return,
        };
        if let Some(sym) = sym {
            self.out.set_signature(sym, start, at_pos);
        }
        if let Some(frame) = self.frames.last_mut() {
            frame.header = H_NONE;
        }
    }

    /// Called with the first byte of every token that can start a statement or an
    /// operand.
    fn begin(&mut self, start: usize, kind: u8) {
        if self.stmt {
            self.stmt = false;
            self.stmt_tok = start as u32;
            let mut doc = None;
            let mut header = H_NONE;
            if let Some(frame) = self.frames.last_mut() {
                let run = frame.run;
                frame.run = None;
                if !frame.first {
                    doc = self.out.doc_span(run, start as u32);
                }
                frame.first = false;
                frame.params_ok = false;
                if frame.kind == K_KW {
                    header = frame.header;
                }
            }
            self.stmt_doc = doc;
            if header == H_OPEN {
                self.end_header();
                header = H_BODY;
            }
            if header == H_BODY {
                self.body_starts(start as u32);
            }
        }
        if self.arg0 {
            self.arg0 = false;
            if let Some(frame) = self.frames.last_mut() {
                frame.arg_start = start as u32;
                frame.arg_kind = kind;
                frame.arg_end = 0;
            }
        }
    }

    /// The doc of a symbol that starts at `start`: the comment above the statement it
    /// starts.
    fn doc_at(&mut self, start: usize) -> Option<(u32, u32)> {
        if self.stmt_tok == start as u32 {
            let doc = self.stmt_doc;
            self.stmt_doc = None;
            return doc;
        }
        None
    }

    // ---- frames ----

    fn push(&mut self, mut frame: Frame) {
        frame.s_cmd = self.cmd;
        frame.s_assign = self.assign;
        frame.s_mlhs = self.mlhs;
        frame.s_pat = self.pat;
        frame.s_lam = self.lam;
        frame.s_tern = self.tern;
        self.tern = 0;
        let kind = frame.kind;
        let statements = matches!(kind, K_PAREN | K_BLOCK | K_INTERP | K_KW);
        self.val = true;
        self.cmd = allows_cmd(kind);
        self.arg0 = !statements;
        self.assign = false;
        self.mlhs = false;
        if !matches!(kind, K_PAREN | K_INDEX | K_HASH) {
            self.pat = false;
        }
        self.lam = false;
        self.stmt = statements;
        self.ck = C_NONE;
        self.dot = 0;
        self.frames.push(frame);
    }

    /// Ends the frame on top. `lost` when nothing closed it.
    fn pop_frame(&mut self, lost: bool) {
        if self.frames.len() <= 1 {
            return;
        }
        let depth = self.frames.len();
        if is_list(self.top_kind()) {
            self.commit_arg(true);
        }
        self.end_pending(depth, false, false);
        let frame = match self.frames.pop() {
            Some(frame) => frame,
            None => return,
        };
        if frame.kind == K_KW
            && let Some(sym) = frame.sym
            && lost
        {
            self.set_end(sym, self.last_end);
        }
        if lost && frame.kind == K_PARAMS && frame.def_params {
            // A method whose parameters never closed.
            if let Some(sym) = frame.sym {
                self.set_end(sym, self.last_end);
                self.out.pop_scope();
            }
        }
        if lost {
            let mut k = 0;
            while k < frame.scopes {
                self.out.pop_scope();
                k += 1;
            }
            if frame.kind == K_INTERP && frame.lit.here {
                if self.here_open > 0 {
                    self.here_open -= 1;
                }
                self.here_state.pop();
            }
        }
        self.val = false;
        self.cmd = frame.s_cmd;
        self.assign = frame.s_assign;
        self.mlhs = frame.s_mlhs;
        self.pat = frame.s_pat;
        self.lam = frame.s_lam;
        self.tern = frame.s_tern;
        self.arg0 = false;
        self.stmt = false;
        self.ck = C_OTHER;
        self.cs = frame.cs_after;
        self.dot = 0;
    }

    /// Ends the argument lists of the command calls on top.
    fn pop_cmds(&mut self) {
        while self.top_kind() == K_CMD {
            self.pop_frame(false);
        }
    }

    /// Ends the assignments and the one-line methods that were waiting for the end of
    /// their expression in a frame at `depth` or deeper. `wrapped`: a modifier or an
    /// `and` follows, and the statement is more than the symbol. `only_defs`: at a `,`
    /// that a constant's value may hold.
    fn end_pending(&mut self, depth: usize, wrapped: bool, only_defs: bool) {
        while let Some(p) = self.pend.last() {
            let (kind, sym, at_depth, start, doc) = (p.kind, p.sym, p.depth, p.start, p.doc);
            if at_depth < depth || (only_defs && kind != P_DEF) {
                break;
            }
            self.pend.pop();
            self.set_end(sym, self.last_end);
            if kind == P_CONST {
                self.out.set_signature(sym, start, self.last_end);
            } else {
                self.out.pop_scope();
            }
            if !wrapped && let Some((a, b)) = doc {
                self.out.set_doc(sym, a, b);
            }
        }
    }

    /// Looks for a frame of one of the two kinds to close with a closer that does not
    /// close the frame on top, without leaving the construct it stands in.
    fn close_lost(&mut self, a: u8, b: u8, c: u8) -> bool {
        self.flag();
        let mut i = self.frames.len();
        while i > 1 {
            i -= 1;
            let kind = self.frames[i].kind;
            if kind == a || kind == b || kind == c {
                while self.frames.len() > i + 1 {
                    self.pop_frame(true);
                }
                return true;
            }
            if kind == K_KW {
                return false;
            }
        }
        false
    }

    // ---- arguments ----

    fn open_args(&mut self, kind: u8, start: usize) {
        let mut frame = new_frame(kind, start as u32);
        frame.cs_after = self.cs;
        frame.special = self.next_special;
        frame.name_start = self.next_name.0;
        frame.name_end = self.next_name.1;
        frame.full = core::mem::take(&mut self.next_full);
        if frame.special == S_ATTR {
            frame.doc = self.doc_at(frame.name_start as usize);
        }
        self.next_special = S_NONE;
        self.push(frame);
    }

    /// An argument of the list on top is complete (`last`: so is the list).
    fn commit_arg(&mut self, last: bool) {
        let (special, args, arg_start, arg_kind, arg_end) = match self.frames.last() {
            Some(f) => (f.special, f.args, f.arg_start, f.arg_kind, f.arg_end),
            None => return,
        };
        if special == S_NONE {
            return;
        }
        let has_arg = arg_start != NONE;
        let single = has_arg && arg_end == self.last_end;
        if special == S_ATTR {
            if single && arg_kind == A_SYM && arg_end > arg_start + 1 {
                let doc = match self.frames.last_mut() {
                    Some(f) => {
                        let doc = f.doc;
                        f.doc = None;
                        doc
                    }
                    None => None,
                };
                self.out.add_sym(Decl {
                    kind: SymKind::Field,
                    name: self.out.text(arg_start + 1, arg_end),
                    start: arg_start,
                    end: arg_end,
                    sig_start: arg_start,
                    sig_end: arg_end,
                    doc,
                    scope: None,
                });
            }
        } else if special == S_TYPES {
            if has_arg
                && !self.val
                && (self.ck == C_CONST || self.ck == C_SCOPE)
                && self.cs == arg_start
            {
                let mut name = String::new();
                push_compact(&mut name, self.out.text(self.cs, self.last_end));
                self.add_ref(RefKind::Type, name.as_bytes(), self.cs, self.last_end);
            }
        } else if args == 0 {
            let literal = if single && arg_kind == A_STR {
                string_literal(self.out.text(arg_start, arg_end))
            } else {
                None
            };
            self.first_arg(special, literal, arg_start, arg_end);
        }
        if let Some(f) = self.frames.last_mut() {
            if has_arg {
                f.args += 1;
            }
            f.arg_start = NONE;
            f.arg_kind = A_NONE;
            if last {
                f.special = S_NONE;
            }
        }
    }

    /// What the first argument of a call means, `literal` being its text when it is a
    /// string and nothing else.
    fn first_arg(&mut self, special: u8, literal: Option<String>, arg_start: u32, arg_end: u32) {
        let (name_start, name_end) = match self.frames.last() {
            Some(f) => (f.name_start, f.name_end),
            None => return,
        };
        let full = match self.frames.last_mut() {
            Some(f) => core::mem::take(&mut f.full),
            None => String::new(),
        };
        if special == S_IMPORT || special == S_RELATIVE {
            if let Some(path) = literal {
                if special == S_RELATIVE && !path.starts_with('.') {
                    let mut relative = String::from("./");
                    relative.push_str(path.as_str());
                    self.add_ref(RefKind::Import, relative.as_bytes(), arg_start, arg_end);
                } else {
                    self.add_ref(RefKind::Import, path.as_bytes(), arg_start, arg_end);
                }
            }
            return;
        }
        if special == S_ROUTE {
            if let Some(path) = &literal
                && path.starts_with('/')
            {
                if is_route(path.as_bytes()) {
                    self.add_ref(RefKind::Route, path.as_bytes(), arg_start, arg_end);
                }
                let method = http_method(sub(self.out.src, name_start as usize, name_end as usize));
                self.out
                    .add_route(path.as_bytes(), method, arg_start, Handler::None);
                return;
            }
            self.add_ref(RefKind::Call, full.as_bytes(), name_start, name_end);
        }
        if let Some(text) = literal
            && is_client_call(full.as_bytes(), text.as_bytes())
        {
            self.add_ref(RefKind::ClientUrl, text.as_bytes(), arg_start, arg_end);
        }
    }

    /// The token that ends at `end` is all of the argument it started, so far.
    fn arg_token(&mut self, start: usize, end: usize) {
        if let Some(f) = self.frames.last_mut()
            && f.arg_start == start as u32
        {
            f.arg_end = end as u32;
        }
    }

    // ---- what follows a name ----

    /// The first byte after the blanks at `p` (a `\` before a line break is a blank),
    /// and whether there were blanks.
    fn after_blanks(&self, mut p: usize) -> (usize, bool) {
        let src = self.src;
        let start = p;
        loop {
            let c = at(src, p);
            if p < src.len() && is_blank(c) {
                p += 1;
            } else if c == b'\\' && at(src, p + 1) == b'\n' {
                p += 2;
            } else if c == b'\\' && at(src, p + 1) == b'\r' && at(src, p + 2) == b'\n' {
                p += 3;
            } else {
                break;
            }
        }
        (p, p > start)
    }

    /// True when a `do` here would be the block of a call and not the `do` of a loop
    /// or of the command call whose arguments are being read.
    fn do_is_block(&self) -> bool {
        match self.frames.last() {
            Some(top) => top.kind != K_CMD && !(top.kind == K_KW && top.kw == W_LOOP && top.cond),
            None => true,
        }
    }

    /// What follows the name that ends at `end`: parentheses, a block, the arguments
    /// of a command call, or nothing that makes it a call. `braces`: a `{` is a block.
    fn follow(&self, end: usize, cmd: bool) -> u8 {
        let src = self.src;
        let (p, ws) = self.after_blanks(end);
        if p >= src.len() {
            return F_NONE;
        }
        let c = src[p];
        let d = at(src, p + 1);
        if c == b'(' && !ws {
            return F_PAREN;
        }
        if c == b'{' {
            return F_BLOCK;
        }
        if is_ident_start(c) {
            let e = ident_end(src, p);
            let word = sub(src, p, e);
            let key = at(src, e) == b':' && at(src, e + 1) != b':';
            if word == b"do" && !key {
                return if self.do_is_block() { F_BLOCK } else { F_NONE };
            }
            if !cmd {
                return F_NONE;
            }
            if !key && ends_command(word) {
                return F_NONE;
            }
            return F_ARGS;
        }
        if !cmd {
            return F_NONE;
        }
        let args = match c {
            b'"' | b'\'' | b'`' | b'@' | b'$' | b'~' => true,
            b'0'..=b'9' => true,
            b':' => {
                if d == b':' {
                    ws
                } else if d == b'"' || d == b'\'' {
                    true
                } else {
                    symbol_end(src, p) > p
                }
            }
            b'?' => ws && char_end(src, p) > p,
            b'-' => {
                if d == b'>' {
                    true
                } else if d == b'=' {
                    false
                } else {
                    ws && p + 1 < src.len() && !is_space(d)
                }
            }
            b'*' => {
                let mut q = p + 1;
                if d == b'*' {
                    q += 1;
                }
                let e = at(src, q);
                e != b'=' && ws && q < src.len() && !is_space(e)
            }
            b'&' => p + 1 < src.len() && d != b'&' && d != b'.' && d != b'=' && !is_space(d),
            b'[' | b'(' => ws,
            b'/' => ws && p + 1 < src.len() && !is_space(d) && d != b'=',
            b'%' => percent(src, p).is_some(),
            b'<' => d == b'<' && heredoc(src, p).is_some(),
            b'!' => d != b'=' && d != b'~',
            _ => false,
        };
        if args { F_ARGS } else { F_NONE }
    }

    /// True when the first argument after the name that ends at `end` starts with a
    /// quote.
    fn quote_follows(&self, end: usize, follow: u8) -> bool {
        let src = self.src;
        let mut p = end;
        if follow == F_PAREN {
            p += 1;
            while p < src.len() && is_space(src[p]) {
                p += 1;
            }
        } else {
            p = self.after_blanks(end).0;
        }
        at(src, p) == b'"' || at(src, p) == b'\''
    }

    // ---- tokens ----

    fn token(&mut self, c: u8) {
        let src = self.src;
        let p = self.pos;
        let d = at(src, p + 1);
        if is_ident_start(c) {
            self.word();
            return;
        }
        if self.dot != 0 && c != b'(' {
            // `a.+ b`, `a&.[](1)`: a method that is an operator, and no row.
            let was = self.dot;
            self.dot = 0;
            let end = operator_end(src, p);
            if was != 3 && end > p {
                self.pos = end;
                self.last_end = end as u32;
                self.val = false;
                self.ck = C_OTHER;
                let follow = self.follow(end, self.cmd);
                self.next_special = S_NONE;
                if follow == F_PAREN {
                    self.paren_call = true;
                } else if follow == F_ARGS {
                    self.open_args(K_CMD, end);
                }
                return;
            }
        }
        match c {
            b'0'..=b'9' => {
                let end = number_end(src, p);
                self.operand(p, end, A_OTHER);
            }
            b'"' | b'\'' | b'`' => {
                let mut lit = no_lit();
                lit.start = p as u32;
                lit.close = c;
                lit.interp = c != b'\'';
                lit.string = c != b'`';
                lit.quoted = c != b'`';
                self.begin(p, if c == b'`' { A_OTHER } else { A_STR });
                self.literal(lit, p + 1);
            }
            b'@' => {
                let mut q = p + 1;
                if at(src, q) == b'@' {
                    q += 1;
                }
                let end = ident_end(src, q);
                self.variable(p, end, C_OTHER);
            }
            b'$' => {
                let end = global_end(src, p);
                self.variable(p, end, C_OTHER);
            }
            b'(' => self.open_paren(),
            b')' => self.close_paren(),
            b'[' => {
                let mut frame = new_frame(K_INDEX, p as u32);
                if self.val {
                    self.begin(p, A_OTHER);
                } else {
                    frame.cs_after = self.cs;
                }
                self.push(frame);
                self.pos = p + 1;
            }
            b']' => {
                self.pop_cmds();
                if self.top_kind() == K_INDEX || self.close_lost(K_INDEX, K_INDEX, K_INDEX) {
                    self.pop_frame(false);
                }
                self.pos = p + 1;
                self.last_end = self.pos as u32;
            }
            b'{' => {
                if self.val && !self.lam {
                    self.begin(p, A_OTHER);
                    self.push(new_frame(K_HASH, p as u32));
                } else {
                    let mut frame = new_frame(K_BLOCK, p as u32);
                    frame.cs_after = self.cs;
                    frame.first = true;
                    frame.params_ok = true;
                    self.lam = false;
                    self.push(frame);
                }
                self.pos = p + 1;
            }
            b'}' => self.close_brace(),
            b',' => {
                self.comma();
                self.pos = p + 1;
            }
            b';' => {
                if self.top_kind() == K_BARS {
                    self.val = true;
                } else {
                    self.terminator(p, true);
                }
                self.pos = p + 1;
            }
            b'.' => {
                if d == b'.' {
                    self.pos = if at(src, p + 2) == b'.' { p + 3 } else { p + 2 };
                    self.binary();
                } else {
                    self.dot = 1;
                    self.pos = p + 1;
                }
            }
            b':' => self.colon(),
            b'?' => {
                let end = char_end(src, p);
                if self.val && end > p {
                    self.operand(p, end, A_OTHER);
                } else {
                    self.misplaced();
                    self.tern = self.tern.saturating_add(1);
                    self.pos = p + 1;
                    self.binary();
                }
            }
            b'=' => {
                if d == b'=' || d == b'~' || d == b'>' {
                    if d != b'>' {
                        self.misplaced();
                    }
                    self.pos = if d == b'=' && at(src, p + 2) == b'=' {
                        p + 3
                    } else {
                        p + 2
                    };
                    self.binary();
                } else {
                    if !self.mlhs {
                        // `a, = b` and `a, * = b` are fine.
                        self.misplaced();
                    }
                    self.pos = p + 1;
                    self.assignment();
                }
            }
            b'!' => {
                if d == b'=' || d == b'~' {
                    self.misplaced();
                    self.pos = p + 2;
                    self.binary();
                } else {
                    // The operand of `!` is as much a command as what `!` stands for.
                    self.begin(p, A_OTHER);
                    self.val = true;
                    self.pos = p + 1;
                }
            }
            b'~' => {
                self.begin(p, A_OTHER);
                self.val = true;
                self.pos = p + 1;
            }
            b'<' => self.less(),
            b'-' => {
                if d == b'>' {
                    self.begin(p, A_OTHER);
                    self.lam = true;
                    self.val = false;
                    self.ck = C_OTHER;
                    self.cs = p as u32;
                    self.pos = p + 2;
                } else {
                    self.arith(p, 1);
                }
            }
            b'+' | b'^' => self.arith(p, 1),
            b'>' => {
                let len = if d == b'>' { 2 } else { 1 };
                self.arith(p, len);
            }
            b'*' => {
                let len = if d == b'*' { 2 } else { 1 };
                self.arith(p, len);
            }
            b'/' => {
                if self.val {
                    let mut lit = no_lit();
                    lit.start = p as u32;
                    lit.close = b'/';
                    lit.interp = true;
                    lit.regex = true;
                    self.begin(p, A_OTHER);
                    self.literal(lit, p + 1);
                } else {
                    self.arith(p, 1);
                }
            }
            b'%' => {
                let found = if self.val { percent(src, p) } else { None };
                match found {
                    Some((lit, content)) => {
                        self.begin(p, A_OTHER);
                        self.literal(lit, content);
                    }
                    None => self.arith(p, 1),
                }
            }
            b'&' => {
                if d == b'.' {
                    self.dot = 1;
                    self.pos = p + 2;
                } else {
                    let len = if d == b'&' { 2 } else { 1 };
                    self.arith(p, len);
                }
            }
            b'|' => self.bar(),
            _ => {
                self.pos = p + 1;
            }
        }
    }

    /// A literal, a number or another operand that is one token.
    fn operand(&mut self, start: usize, end: usize, kind: u8) {
        self.begin(start, kind);
        self.arg_token(start, end);
        self.val = false;
        self.ck = C_OTHER;
        self.cs = start as u32;
        self.last_end = end as u32;
        self.pos = end;
    }

    /// A binary operator where an operand should stand.
    fn misplaced(&mut self) {
        if self.val && !self.pat {
            self.flag();
        }
    }

    /// A binary operator was read: an operand follows, and not a command call.
    fn binary(&mut self) {
        self.val = true;
        self.cmd = false;
        self.arg0 = false;
        self.last_end = self.pos as u32;
    }

    /// `+`, `-`, `*`, `**`, `/`, `%`, `&`, `&&`, `^`, `>`, `>>` and their assignments.
    fn arith(&mut self, p: usize, len: usize) {
        let src = self.src;
        let mut end = p + len;
        let c = src[p];
        if at(src, end) == b'=' && !(c == b'>' && len == 1) && !self.val {
            // `+=`, `||=`, `>>=`.
            self.pos = end + 1;
            self.assignment();
            return;
        }
        if c == b'>' && len == 1 && at(src, end) == b'=' {
            end += 1;
        }
        if self.val {
            // A sign, a splat or a block argument.
            if !matches!(c, b'+' | b'-' | b'*' | b'&') || (c == b'&' && len == 2) {
                self.misplaced();
            }
            self.begin(p, A_OTHER);
            self.cmd = false;
        }
        self.pos = end;
        self.binary();
    }

    fn assignment(&mut self) {
        self.val = true;
        self.assign = true;
        self.arg0 = false;
        // `a, b = c d`: the value of a multiple assignment may be a command.
        self.cmd = (self.cmd || self.mlhs) && allows_cmd(self.top_kind());
        self.last_end = self.pos as u32;
    }

    fn comma(&mut self) {
        let kind = self.top_kind();
        let depth = self.frames.len();
        if is_list(kind) {
            self.commit_arg(false);
            self.end_pending(depth, false, false);
            self.val = true;
            self.cmd = true;
            self.arg0 = true;
            self.assign = false;
        } else if !allows_cmd(kind) {
            self.val = true;
            self.cmd = false;
            self.arg0 = true;
        } else {
            self.end_pending(depth, false, true);
            self.val = true;
            self.cmd = false;
            if !self.assign {
                self.mlhs = true;
            }
        }
        self.ck = C_NONE;
        self.last_end = self.pos as u32 + 1;
    }

    fn open_paren(&mut self) {
        let p = self.pos;
        self.pos = p + 1;
        if self.dot != 0 {
            // `a.(1)`: a call without a name.
            self.dot = 0;
            self.next_special = S_NONE;
            self.open_args(K_ARGS, p);
            return;
        }
        if self.lam {
            let mut frame = new_frame(K_PARAMS, p as u32);
            frame.cs_after = self.cs;
            self.push(frame);
            self.lam = false;
            if let Some(f) = self.frames.last_mut() {
                f.s_lam = true;
            }
            return;
        }
        if !self.val && !self.ws && self.paren_call {
            self.paren_call = false;
            self.open_args(K_ARGS, p);
            return;
        }
        if !self.val && self.top_kind() != K_BARS && self.top_kind() != K_PARAMS && !self.pat {
            self.flag();
        }
        self.begin(p, A_OTHER);
        self.push(new_frame(K_PAREN, p as u32));
    }

    fn close_paren(&mut self) {
        let p = self.pos;
        self.pop_cmds();
        let kind = self.top_kind();
        let found = kind == K_PAREN
            || kind == K_ARGS
            || kind == K_PARAMS
            || self.close_lost(K_PAREN, K_ARGS, K_PARAMS);
        self.pos = p + 1;
        if !found {
            return;
        }
        let (def_params, sym, start, doc) = match self.frames.last() {
            Some(f) => (f.def_params, f.sym, f.start, f.doc),
            None => (false, None, 0, None),
        };
        self.pop_frame(false);
        self.last_end = self.pos as u32;
        if def_params {
            self.after_def_params(sym, start, doc);
        }
    }

    fn close_brace(&mut self) {
        let p = self.pos;
        self.pop_cmds();
        let kind = self.top_kind();
        let found = kind == K_HASH
            || kind == K_BLOCK
            || kind == K_INTERP
            || self.close_lost(K_HASH, K_BLOCK, K_INTERP);
        self.pos = p + 1;
        if !found {
            return;
        }
        let (kind, lit) = match self.frames.last() {
            Some(f) => (f.kind, f.lit),
            None => return,
        };
        self.pop_frame(false);
        if kind == K_INTERP {
            // Back in the literal.
            if lit.here {
                if let Some(state) = self.here_state.pop() {
                    self.restore(state);
                }
                self.here_body(lit, self.pos, true);
            } else {
                self.literal(lit, self.pos);
            }
            return;
        }
        self.last_end = self.pos as u32;
    }

    fn bar(&mut self) {
        let src = self.src;
        let p = self.pos;
        let d = at(src, p + 1);
        let (top_kind, params_ok) = match self.frames.last() {
            Some(top) => (top.kind, top.params_ok),
            None => (K_TOP, false),
        };
        if top_kind == K_BARS {
            self.pop_frame(false);
            self.pos = p + 1;
            self.last_end = self.pos as u32;
            self.statement_state();
            return;
        }
        if self.val && self.stmt && params_ok {
            if d == b'|' {
                self.pos = p + 2;
                return;
            }
            self.push(new_frame(K_BARS, p as u32));
            self.stmt = false;
            self.pos = p + 1;
            return;
        }
        let len = if d == b'|' { 2 } else { 1 };
        self.arith(p, len);
    }

    fn less(&mut self) {
        let src = self.src;
        let p = self.pos;
        let d = at(src, p + 1);
        if d == b'<' {
            if self.val
                && let Some((lit, end)) = heredoc(src, p)
            {
                self.heredocs.push(lit);
                self.operand(p, end, A_OTHER);
                return;
            }
            self.arith(p, 2);
            return;
        }
        let mut end = p + 1;
        if d == b'=' {
            end = if at(src, p + 2) == b'>' { p + 3 } else { p + 2 };
        }
        self.misplaced();
        self.pos = end;
        self.binary();
    }

    fn colon(&mut self) {
        let src = self.src;
        let p = self.pos;
        let d = at(src, p + 1);
        if d == b':' {
            self.pos = p + 2;
            if self.val {
                self.begin(p, A_OTHER);
                self.cs = p as u32;
                self.dot = 3;
            } else {
                if self.ws {
                    self.flag();
                }
                self.dot = 2;
            }
            return;
        }
        if self.val {
            if d == b'"' || d == b'\'' {
                let mut lit = no_lit();
                lit.start = p as u32;
                lit.close = d;
                lit.interp = d == b'"';
                self.begin(p, A_OTHER);
                self.literal(lit, p + 2);
                return;
            }
            let end = symbol_end(src, p);
            if end > p {
                self.operand(p, end, A_SYM);
                return;
            }
            // `:` and nothing a symbol is made of.
            self.flag();
        }
        // The `:` of `a ? b : c`.
        self.tern = self.tern.saturating_sub(1);
        self.pos = p + 1;
        self.binary();
    }

    /// `@a`, `$a`, `self`, `super`: operands that the grammar lets take arguments.
    fn variable(&mut self, start: usize, end: usize, ck: u8) {
        if !self.val && !self.quiet() {
            self.flag();
        }
        self.begin(start, A_OTHER);
        self.arg_token(start, end);
        self.ck = ck;
        self.cs = start as u32;
        self.last_end = end as u32;
        self.pos = end;
        self.val = false;
        let follow = if self.pat || self.lam {
            F_NONE
        } else {
            self.follow(end, self.cmd)
        };
        if follow == F_ARGS {
            self.next_special = S_NONE;
            self.open_args(K_CMD, end);
        } else if follow == F_PAREN {
            self.next_special = S_NONE;
            self.paren_call = true;
        }
    }

    /// Where two operands in a row are no error: parameters and patterns.
    fn quiet(&self) -> bool {
        self.pat || self.lam || matches!(self.top_kind(), K_BARS | K_PARAMS | K_BARE)
    }

    // ---- literals ----

    /// Reads a delimited literal from `from`, to its end or to an interpolation.
    fn literal(&mut self, lit: Lit, from: usize) {
        let src = self.src;
        let mut depth = lit.depth;
        let mut p = from;
        loop {
            if p >= src.len() {
                self.flag();
                self.end_literal(lit, src.len());
                return;
            }
            let c = src[p];
            if c == lit.close {
                if depth <= 1 {
                    p += 1;
                    if lit.regex {
                        while at(src, p).is_ascii_lowercase() {
                            p += 1;
                        }
                    }
                    self.end_literal(lit, p);
                    return;
                }
                depth -= 1;
                p += 1;
            } else if lit.open != 0 && c == lit.open {
                depth += 1;
                p += 1;
            } else if lit.interp && c == b'#' && at(src, p + 1) == b'{' {
                let mut frame = new_frame(K_INTERP, p as u32);
                frame.lit = lit;
                frame.lit.depth = depth;
                frame.cs_after = lit.start;
                self.push(frame);
                self.pos = p + 2;
                return;
            } else if c == b'\\' {
                let mut q = p + 2;
                if lit.interp && at(src, p + 1) == b'u' && at(src, p + 2) == b'{' {
                    // `\u{1F600 1F601}` is one escape, braces and all.
                    let mut k = p + 3;
                    while at(src, k).is_ascii_hexdigit() || at(src, k) == b' ' {
                        k += 1;
                    }
                    if k > p + 3 && at(src, k) == b'}' {
                        q = k + 1;
                    }
                }
                p = q;
            } else {
                p += 1;
            }
        }
    }

    fn end_literal(&mut self, lit: Lit, end: usize) {
        let src = self.src;
        let start = lit.start as usize;
        self.arg_token(start, end);
        self.val = false;
        self.ck = C_OTHER;
        self.cs = lit.start;
        self.last_end = end as u32;
        self.pos = end;
        self.stmt = false;
        if lit.string {
            let len = end - start;
            if (8..=MAX_NAME_BYTES).contains(&len)
                && let Some(text) = string_literal(sub(src, start, end))
                && is_grpc_method(text.as_bytes())
            {
                self.add_ref(RefKind::ClientUrl, text.as_bytes(), lit.start, end as u32);
            }
        }
        if lit.quoted && at(src, end) == b':' && at(src, end + 1) != b':' {
            let kind = self.top_kind();
            let mut is_arg = false;
            if let Some(f) = self.frames.last_mut()
                && f.arg_start == lit.start
                && (is_list(kind) || kind == K_HASH)
            {
                // `"key": value`.
                f.arg_kind = A_OTHER;
                is_arg = true;
            }
            if is_arg {
                self.pos = end + 1;
                self.binary();
            }
        }
    }

    /// Reads the body of a here document from `from`: at the line break before it, or
    /// (`resumed`) after an interpolation.
    fn here_body(&mut self, lit: Lit, from: usize, resumed: bool) {
        let src = self.src;
        let mut p = from;
        if resumed && let Some(end) = heredoc_ends(src, &lit, p) {
            self.end_here(end);
            return;
        }
        loop {
            if p >= src.len() {
                self.end_here(src.len());
                return;
            }
            let c = src[p];
            if c == b'\n' {
                p += 1;
                let mut q = p;
                while at(src, q) == b' ' || at(src, q) == b'\t' {
                    q += 1;
                }
                if (q == p || lit.indent)
                    && let Some(end) = heredoc_ends(src, &lit, q)
                {
                    self.end_here(end);
                    return;
                }
                p = q;
            } else if lit.interp && c == b'\\' {
                p += 2;
                if let Some(end) = heredoc_ends(src, &lit, p)
                    && at(src, p - 1) != b'\n'
                {
                    self.end_here(end);
                    return;
                }
            } else if lit.interp && c == b'#' && at(src, p + 1) == b'{' {
                let mut frame = new_frame(K_INTERP, p as u32);
                frame.lit = lit;
                frame.cs_after = self.cs;
                // The statement the document belongs to goes on after the body: keep
                // its state in the frame.
                let state = self.save();
                self.push(frame);
                self.here_state.push(state);
                self.pos = p + 2;
                return;
            } else {
                p += 1;
            }
        }
    }

    fn end_here(&mut self, end: usize) {
        if self.here_open > 0 {
            self.here_open -= 1;
        }
        self.pos = end;
    }
}

impl<'a, 'o> R<'a, 'o> {
    // ---- names ----

    fn word(&mut self) {
        let src = self.src;
        let start = self.pos;
        let mut end = ident_end(src, start);
        let first = src[start];
        let upper = first.is_ascii_uppercase();
        let dot = self.dot;
        let kind = self.top_kind();
        let keyed = is_list(kind) || !allows_cmd(kind);
        if dot == 0 && self.arg0 && keyed && at(src, end) == b':' && at(src, end + 1) != b':' {
            // `name: value`.
            self.begin(start, A_OTHER);
            self.pos = end + 1;
            self.binary();
            return;
        }
        let c = at(src, end);
        let mut suffixed = false;
        if c == b'?' || (c == b'!' && at(src, end + 1) != b'=') {
            suffixed = true;
            end += 1;
            if dot == 0 && self.arg0 && keyed && at(src, end) == b':' && at(src, end + 1) != b':' {
                // `name?: value`.
                if sub(src, start, end) == b"defined?" {
                    self.flag();
                }
                self.begin(start, A_OTHER);
                self.pos = end + 1;
                self.binary();
                return;
            }
        }
        if dot == 1 || dot == 2 {
            self.method(start, end, upper && !suffixed);
            return;
        }
        if dot == 3 {
            // `::Name`.
            self.dot = 0;
            self.val = false;
            self.ck = C_SCOPE;
            self.last_end = end as u32;
            self.pos = end;
            return;
        }
        if self.lam && sub(src, start, end) != b"do" {
            // A parameter of `-> a, b { }`.
            self.last_end = end as u32;
            self.pos = end;
            return;
        }
        let word = sub(src, start, end);
        if word == b"__END__" && self.frames.len() == 1 && self.stmt {
            self.pos = src.len();
            return;
        }
        if is_keyword(word) || word == b"defined?" {
            self.keyword(start, end);
            return;
        }
        self.name(start, end, upper, suffixed);
    }

    /// True when `=` (and not `==`, `=~` or `=>`) follows the name that ends at `end`.
    fn assigns_at(&self, end: usize) -> bool {
        let (p, _) = self.after_blanks(end);
        at(self.src, p) == b'=' && !matches!(at(self.src, p + 1), b'=' | b'~' | b'>')
    }

    /// A name that is not after a dot: a variable, a constant or a call.
    fn name(&mut self, start: usize, end: usize, upper: bool, suffixed: bool) {
        let quiet = self.quiet();
        if !self.val && !quiet {
            // Two operands in a row.
            self.flag();
        }
        self.begin(start, A_OTHER);
        self.arg_token(start, end);
        self.cs = start as u32;
        self.last_end = end as u32;
        self.pos = end;
        self.val = false;
        if upper && !suffixed && !quiet && !self.mlhs && !self.out.in_func() && self.assigns_at(end)
        {
            let doc = self.doc_at(start);
            let sym = self.out.add_sym(Decl {
                kind: SymKind::Const,
                name: sub(self.src, start, end),
                start: start as u32,
                end: end as u32,
                sig_start: start as u32,
                sig_end: end as u32,
                doc: None,
                scope: None,
            });
            if let Some(sym) = sym {
                self.pend.push(Pend {
                    kind: P_CONST,
                    sym,
                    depth: self.frames.len(),
                    start: start as u32,
                    doc,
                });
            }
        }
        let follow = if self.pat {
            F_NONE
        } else {
            self.follow(end, self.cmd)
        };
        if follow == F_NONE && !suffixed {
            self.ck = if upper { C_CONST } else { C_IDENT };
            return;
        }
        self.bare_call(start, end, follow);
    }

    /// A call of a name without a receiver.
    fn bare_call(&mut self, start: usize, end: usize, follow: u8) {
        let name = sub(self.src, start, end);
        self.ck = C_OTHER;
        let mut special = S_NONE;
        let mut emit = true;
        match name {
            b"require" | b"load" => {
                emit = false;
                special = S_IMPORT;
            }
            b"require_relative" => {
                emit = false;
                special = S_RELATIVE;
            }
            b"attr_accessor" | b"attr_reader" | b"attr_writer" => {
                if self.out.in_type() {
                    emit = false;
                    special = S_ATTR;
                }
            }
            b"include" | b"extend" | b"prepend" => {
                emit = false;
                special = S_TYPES;
            }
            _ => {}
        }
        let has_args = follow == F_PAREN || follow == F_ARGS;
        let mut full = String::new();
        if special == S_NONE && has_args && self.quote_follows(end, follow) {
            push_bytes(&mut full, name);
            if http_method(name).is_some() {
                // A route or a call: the first argument says.
                special = S_ROUTE;
                emit = false;
            } else {
                special = S_CLIENT;
            }
        }
        if emit {
            self.add_ref(RefKind::Call, name, start as u32, end as u32);
        }
        if !has_args {
            return;
        }
        self.next_special = special;
        self.next_full = full;
        self.next_name = (start as u32, end as u32);
        if follow == F_PAREN {
            self.paren_call = true;
        } else {
            self.open_args(K_CMD, end);
        }
    }

    /// A name after `.`, `&.` or `::`.
    fn method(&mut self, start: usize, end: usize, constant: bool) {
        let name = sub(self.src, start, end);
        let dot = self.dot;
        let recv_ck = self.ck;
        let recv_start = self.cs;
        let recv_end = self.last_end;
        self.dot = 0;
        self.last_end = end as u32;
        self.pos = end;
        self.val = false;
        let follow = if self.pat {
            F_NONE
        } else {
            self.follow(end, self.cmd)
        };
        if dot == 2 && constant && follow == F_NONE {
            // `A::B` names a constant.
            self.ck = C_SCOPE;
            return;
        }
        self.ck = C_OTHER;
        let mut full = String::new();
        let named = matches!(recv_ck, C_IDENT | C_CONST | C_SCOPE | C_SELF);
        if named && recv_end > recv_start {
            if (recv_end - recv_start) as usize > 4 * MAX_NAME_BYTES {
                // Too long to be a row.
                full.push('?');
            } else {
                push_compact(&mut full, self.out.text(recv_start, recv_end));
            }
        }
        let too_long = full.as_str() == "?";
        full.push('.');
        push_bytes(&mut full, name);
        if !too_long {
            self.add_ref(RefKind::Call, full.as_bytes(), start as u32, end as u32);
        }
        let has_args = follow == F_PAREN || follow == F_ARGS;
        if !has_args {
            return;
        }
        self.next_special = S_NONE;
        self.next_full = String::new();
        if !too_long && self.quote_follows(end, follow) {
            self.next_special = S_CLIENT;
            self.next_full = full;
        }
        self.next_name = (start as u32, end as u32);
        if follow == F_PAREN {
            self.paren_call = true;
        } else {
            self.open_args(K_CMD, end);
        }
    }

    // ---- keywords ----

    fn keyword(&mut self, start: usize, end: usize) {
        let word = sub(self.src, start, end);
        self.pos = end;
        if matches!(
            word,
            b"then" | b"else" | b"elsif" | b"ensure" | b"when" | b"rescue"
        ) && self.val
        {
            // Outside of anything an `end` closes these are names to the grammar.
            let mut inside = false;
            for frame in &self.frames {
                if frame.kind == K_KW || frame.kind == K_BLOCK {
                    inside = true;
                }
            }
            if !inside {
                self.name(start, end, false, false);
                return;
            }
        }
        match word {
            b"class" => self.class_head(start, end, false),
            b"module" => self.class_head(start, end, true),
            b"def" => self.def_head(start, end),
            b"if" | b"unless" | b"while" | b"until" => {
                if self.val {
                    self.begin(start, A_OTHER);
                    let looping = word == b"while" || word == b"until";
                    let mut frame = new_frame(K_KW, start as u32);
                    frame.kw = if looping { W_LOOP } else { W_IF };
                    frame.cond = looping;
                    frame.clause = true;
                    self.push(frame);
                    self.stmt = false;
                } else {
                    self.modifier();
                }
                self.last_end = end as u32;
            }
            b"for" => {
                self.begin(start, A_OTHER);
                let mut frame = new_frame(K_KW, start as u32);
                frame.kw = W_LOOP;
                frame.cond = true;
                frame.clause = true;
                frame.is_for = true;
                self.push(frame);
                self.stmt = false;
                self.cmd = false;
                self.last_end = end as u32;
            }
            b"case" | b"begin" => {
                self.begin(start, A_OTHER);
                let mut frame = new_frame(K_KW, start as u32);
                frame.kw = W_OTHER;
                self.push(frame);
                if word == b"case" {
                    self.stmt = false;
                }
                self.last_end = end as u32;
            }
            b"do" => self.do_kw(start),
            b"end" => self.end_kw(start, end),
            b"then" | b"else" | b"ensure" => {
                self.clause(start);
                self.last_end = end as u32;
            }
            b"elsif" => {
                self.clause(start);
                self.set_clause(true);
                self.stmt = false;
                self.last_end = end as u32;
            }
            b"when" => {
                self.clause(start);
                self.set_clause(true);
                self.stmt = false;
                self.cmd = false;
                self.last_end = end as u32;
            }
            b"in" => {
                let for_in = match self.frames.last() {
                    Some(top) => top.kind == K_KW && top.kw == W_LOOP && top.cond && top.is_for,
                    None => false,
                };
                if for_in {
                    self.val = true;
                    self.cmd = false;
                    self.ck = C_NONE;
                } else {
                    if self.val {
                        self.clause(start);
                        self.set_clause(true);
                    } else {
                        self.modifier();
                    }
                    self.pat = true;
                    self.stmt = false;
                    self.cmd = false;
                }
                self.last_end = end as u32;
            }
            b"rescue" => {
                if self.val {
                    self.clause(start);
                    // The exceptions are no commands; a `rescue` alone ends at its line.
                    let (p, _) = self.after_blanks(end);
                    let c = at(self.src, p);
                    if p < self.src.len() && c != b'\n' && c != b'#' {
                        self.cmd = false;
                        self.stmt = false;
                        self.set_clause(true);
                    } else if let Some(frame) = self.frames.last_mut() {
                        frame.first = true;
                    }
                } else {
                    // `a rescue b`: part of the value of an assignment.
                    self.pop_cmds();
                    self.val = true;
                    self.cmd = !self.assign && allows_cmd(self.top_kind());
                    self.arg0 = false;
                    self.ck = C_NONE;
                }
                self.last_end = end as u32;
            }
            b"and" | b"or" => {
                self.pop_cmds();
                let depth = self.frames.len();
                self.end_pending(depth, true, false);
                self.val = true;
                self.cmd = allows_cmd(self.top_kind());
                self.assign = false;
                self.arg0 = false;
                self.ck = C_NONE;
                self.last_end = end as u32;
            }
            b"not" | b"defined?" => {
                self.begin(start, A_OTHER);
                self.val = true;
                self.last_end = end as u32;
            }
            b"return" | b"break" | b"next" | b"redo" | b"retry" | b"yield" => {
                self.jump(start, end, word == b"yield")
            }
            b"super" => self.variable(start, end, C_OTHER),
            b"self" => self.variable(start, end, C_SELF),
            b"alias" => {
                self.begin(start, A_OTHER);
                self.method_names(end, false);
            }
            b"undef" => {
                self.begin(start, A_OTHER);
                self.method_names(end, true);
            }
            b"BEGIN" | b"END" => {
                self.operand(start, end, A_OTHER);
            }
            _ => self.operand(start, end, A_OTHER),
        }
    }

    /// `return`, `break`, `next` and `yield`, which take arguments as a command does.
    fn jump(&mut self, start: usize, end: usize, is_yield: bool) {
        self.begin(start, A_OTHER);
        self.ck = C_OTHER;
        self.cs = start as u32;
        self.last_end = end as u32;
        self.val = false;
        let mut follow = self.follow(end, true);
        let (p, _) = self.after_blanks(end);
        if at(self.src, p) == b'{' {
            // A hash, not a block.
            follow = F_ARGS;
        }
        self.next_special = S_NONE;
        if follow == F_ARGS {
            self.open_args(K_CMD, end);
        } else if follow == F_PAREN {
            if is_yield {
                self.paren_call = true;
            } else {
                self.val = true;
                self.cmd = true;
            }
        }
    }

    /// A keyword that ends a statement and starts a part of the construct around it:
    /// `then`, `else`, `when`, `rescue`.
    fn clause(&mut self, start: usize) {
        self.pop_cmds();
        if self.top_kind() == K_BARE {
            self.pop_frame(false);
        }
        let depth = self.frames.len();
        self.end_pending(depth, false, false);
        let header = self.top_header();
        if header == H_OPEN {
            self.end_header();
        }
        if header != H_NONE {
            self.body_starts(start as u32);
        }
        if let Some(frame) = self.frames.last_mut() {
            frame.cond = false;
            frame.clause = false;
            frame.first = false;
            frame.params_ok = false;
            frame.run = None;
        }
        self.statement_state();
    }

    fn set_clause(&mut self, on: bool) {
        if let Some(frame) = self.frames.last_mut() {
            frame.clause = on;
        }
    }

    /// `if`, `unless`, `while` or `until` after a statement.
    fn modifier(&mut self) {
        self.pop_cmds();
        let depth = self.frames.len();
        self.end_pending(depth, true, false);
        self.val = true;
        self.cmd = allows_cmd(self.top_kind());
        self.assign = false;
        self.arg0 = false;
        self.pat = false;
        self.stmt = false;
        self.ck = C_NONE;
    }

    fn do_kw(&mut self, start: usize) {
        let end = start + 2;
        self.pos = end;
        let mut i = self.frames.len();
        let mut loop_do = false;
        while i > 0 {
            i -= 1;
            let frame = &self.frames[i];
            if frame.kind != K_CMD {
                loop_do = frame.kind == K_KW && frame.kw == W_LOOP && frame.cond;
                break;
            }
        }
        if loop_do && !self.lam {
            self.pop_cmds();
            if let Some(frame) = self.frames.last_mut() {
                frame.cond = false;
                frame.clause = false;
            }
            let depth = self.frames.len();
            self.end_pending(depth, false, false);
            self.last_end = end as u32;
            self.statement_state();
            return;
        }
        if !self.lam {
            self.pop_cmds();
        }
        let mut frame = new_frame(K_KW, start as u32);
        frame.kw = W_DO;
        frame.first = true;
        frame.params_ok = true;
        frame.cs_after = self.cs;
        self.lam = false;
        self.push(frame);
        self.last_end = end as u32;
    }

    fn end_kw(&mut self, start: usize, end: usize) {
        self.pop_cmds();
        if self.top_kind() == K_BARE {
            self.pop_frame(false);
        }
        if self.top_kind() != K_KW {
            let was_partial = self.out.partial;
            self.flag();
            let mut found = false;
            let mut i = self.frames.len();
            while i > 1 {
                i -= 1;
                if self.frames[i].kind == K_KW {
                    found = true;
                    break;
                }
            }
            if !found {
                // An `end` that ends nothing is a name to the grammar.
                self.out.partial = was_partial;
                self.name(start, end, false, false);
                return;
            }
            while self.top_kind() != K_KW {
                self.pop_frame(true);
            }
        }
        if self.top_header() == H_OPEN {
            self.end_header();
        }
        let depth = self.frames.len();
        self.end_pending(depth, false, false);
        let (sym, scopes, doc) = match self.frames.last() {
            Some(frame) => (frame.sym, frame.scopes, frame.doc),
            None => (None, 0, None),
        };
        self.pop_frame(false);
        let mut k = 0;
        while k < scopes {
            self.out.pop_scope();
            k += 1;
        }
        if let Some(sym) = sym {
            self.set_end(sym, end as u32);
            if let Some((a, b)) = doc {
                // `end.freeze`, `end if x`: the statement is more than the definition.
                let (p, _) = self.after_blanks(end);
                let c = at(self.src, p);
                let alone = p >= self.src.len()
                    || matches!(c, b'\n' | b'#' | b';' | b')' | b'}' | b']' | b',');
                if alone {
                    self.out.set_doc(sym, a, b);
                }
            }
        }
        let _ = start;
        self.last_end = end as u32;
    }

    // ---- definitions ----

    /// The end of the method name at `p` (a name, a setter, an operator, a symbol or a
    /// variable), or `p`.
    fn method_name_end(&self, p: usize) -> usize {
        let src = self.src;
        let c = at(src, p);
        if p >= src.len() {
            return p;
        }
        if is_ident_start(c) {
            let mut e = ident_end(src, p);
            if (at(src, e) == b'?' || at(src, e) == b'!')
                && (at(src, e + 1) != b'=' || at(src, e) == b'?')
            {
                return e + 1;
            }
            let after = at(src, e + 1);
            if at(src, e) == b'=' && (after == b'(' || is_space(after) || e + 1 >= src.len()) {
                e += 1;
            }
            return e;
        }
        if c == b':' {
            return symbol_end(src, p);
        }
        if c == b'$' {
            return global_end(src, p);
        }
        if c == b'@' {
            let mut q = p + 1;
            if at(src, q) == b'@' {
                q += 1;
            }
            return ident_end(src, q);
        }
        operator_end(src, p)
    }

    /// `alias a b` and `undef a, b`: names of methods, which are no calls.
    fn method_names(&mut self, from: usize, commas: bool) {
        let mut p = from;
        let mut count = 0;
        loop {
            let (q, _) = self.after_blanks(p);
            let e = self.method_name_end(q);
            if e == q {
                break;
            }
            p = e;
            count += 1;
            if commas {
                let (r, _) = self.after_blanks(p);
                if at(self.src, r) != b',' {
                    break;
                }
                p = r + 1;
            } else if count == 2 {
                break;
            }
        }
        self.pos = p;
        self.last_end = p as u32;
        self.val = false;
        self.ck = C_OTHER;
    }

    fn class_head(&mut self, start: usize, end: usize, module: bool) {
        let src = self.src;
        self.begin(start, A_OTHER);
        let doc = self.doc_at(start);
        let (mut p, _) = self.after_blanks(end);
        if !module && at(src, p) == b'<' && at(src, p + 1) == b'<' {
            // `class << self`: no symbol and no scope.
            let mut frame = new_frame(K_KW, start as u32);
            frame.kw = W_CLASS;
            frame.first = true;
            frame.header = H_OPEN;
            self.push(frame);
            self.stmt = false;
            self.cmd = false;
            self.pos = p + 2;
            self.last_end = self.pos as u32;
            return;
        }
        let name_start = p;
        if at(src, p) == b':' && at(src, p + 1) == b':' {
            p += 2;
        }
        let mut parts: Vec<(usize, usize)> = Vec::new();
        loop {
            if p >= src.len() || !is_ident_start(src[p]) {
                break;
            }
            let e = ident_end(src, p);
            parts.push((p, e));
            p = e;
            if at(src, p) == b':'
                && at(src, p + 1) == b':'
                && p + 2 < src.len()
                && is_ident_start(src[p + 2])
            {
                p += 2;
            } else {
                break;
            }
        }
        let name_end = p;
        let Some(last) = parts.pop() else {
            // `class` without a name.
            self.flag();
            self.val = false;
            self.last_end = end as u32;
            return;
        };
        let mut scopes = 0;
        for part in &parts {
            if self
                .out
                .push_virtual_scope(ScopeKind::Module, sub(src, part.0, part.1))
            {
                scopes += 1;
            }
        }
        let sym = self.out.add_sym(Decl {
            kind: if module {
                SymKind::Module
            } else {
                SymKind::Class
            },
            name: sub(src, last.0, last.1),
            start: start as u32,
            end: name_end as u32,
            sig_start: start as u32,
            sig_end: name_end as u32,
            doc: None,
            scope: Some(if module {
                ScopeKind::Module
            } else {
                ScopeKind::Type
            }),
        });
        if sym.is_some() {
            scopes += 1;
        }
        let mut frame = new_frame(K_KW, start as u32);
        frame.kw = W_CLASS;
        frame.sym = sym;
        frame.scopes = scopes;
        frame.doc = doc;
        frame.first = true;
        frame.header = H_OPEN;
        self.push(frame);
        self.val = false;
        self.stmt = false;
        self.ck = C_OTHER;
        self.cs = name_start as u32;
        self.last_end = name_end as u32;
        self.pos = name_end;
        if !module {
            let (q, _) = self.after_blanks(name_end);
            if at(src, q) == b'<' && at(src, q + 1) != b'<' {
                let (s, _) = self.after_blanks(q + 1);
                if let Some(frame) = self.frames.last_mut() {
                    frame.superclass = s as u32;
                }
                self.pos = q + 1;
                self.last_end = self.pos as u32;
                self.val = true;
                self.cmd = true;
                return;
            }
        }
        // `class A def b; end end`: the line break after the name may be left out.
        let (q, _) = self.after_blanks(name_end);
        if q < src.len() && !matches!(src[q], b'\n' | b';' | b'#') {
            self.end_header();
            self.statement_state();
        }
    }

    fn def_head(&mut self, start: usize, end: usize) {
        let src = self.src;
        self.begin(start, A_OTHER);
        let doc = self.doc_at(start);
        let (p, _) = self.after_blanks(end);
        let mut singleton = false;
        let mut name_start = p;
        let mut name_end;
        if at(src, p) == b'(' {
            // `def (expr).name`.
            let mut depth: u32 = 0;
            let mut q = p;
            while q < src.len() && src[q] != b'\n' {
                if src[q] == b'(' {
                    depth += 1;
                } else if src[q] == b')' {
                    depth = depth.saturating_sub(1);
                    if depth == 0 {
                        q += 1;
                        break;
                    }
                }
                q += 1;
            }
            if at(src, q) == b'.' {
                q += 1;
            } else if at(src, q) == b':' && at(src, q + 1) == b':' {
                q += 2;
            }
            singleton = true;
            name_start = q;
            name_end = self.method_name_end(q);
        } else {
            let e = self.method_name_end(p);
            name_end = e;
            let sep = if at(src, e) == b'.' && at(src, e + 1) != b'.' {
                1
            } else if at(src, e) == b':' && at(src, e + 1) == b':' {
                2
            } else {
                0
            };
            if sep > 0 && e > p {
                let ns = e + sep;
                let ne = self.method_name_end(ns);
                if ne > ns {
                    singleton = true;
                    name_start = ns;
                    name_end = ne;
                }
            }
        }
        if name_end <= name_start {
            self.flag();
            self.val = false;
            self.last_end = end as u32;
            return;
        }
        let kind = if singleton || self.out.in_type() || self.out.in_module() {
            SymKind::Method
        } else {
            SymKind::Function
        };
        let sym = self.out.add_sym(Decl {
            kind,
            name: sub(src, name_start, name_end),
            start: start as u32,
            end: name_end as u32,
            sig_start: start as u32,
            sig_end: name_end as u32,
            doc: None,
            scope: Some(ScopeKind::Func),
        });
        self.ck = C_OTHER;
        self.cs = start as u32;
        self.last_end = name_end as u32;
        self.pos = name_end;
        let (q, _) = self.after_blanks(name_end);
        let c = at(src, q);
        if c == b'(' {
            let mut frame = new_frame(K_PARAMS, start as u32);
            frame.def_params = true;
            frame.sym = sym;
            frame.doc = doc;
            self.push(frame);
            self.pos = q + 1;
            return;
        }
        if c == b'=' && !matches!(at(src, q + 1), b'=' | b'~' | b'>') {
            self.endless(sym, start as u32, doc, q);
            return;
        }
        self.def_body(sym, start as u32, doc);
        if q >= src.len() || c == b'\n' || c == b';' || c == b'#' {
            self.val = false;
            self.stmt = false;
        } else {
            self.push(new_frame(K_BARE, q as u32));
        }
    }

    /// Opens the body of a `def` whose header may still go on.
    fn def_body(&mut self, sym: Option<u32>, start: u32, doc: Option<(u32, u32)>) {
        let mut frame = new_frame(K_KW, start);
        frame.kw = W_DEF;
        frame.sym = sym;
        frame.scopes = if sym.is_some() { 1 } else { 0 };
        frame.doc = doc;
        frame.first = true;
        frame.header = H_OPEN;
        self.push(frame);
    }

    /// After the `)` of a method's parameters: `= value`, or a body up to `end`.
    fn after_def_params(&mut self, sym: Option<u32>, start: u32, doc: Option<(u32, u32)>) {
        let (q, _) = self.after_blanks(self.pos);
        if at(self.src, q) == b'=' && !matches!(at(self.src, q + 1), b'=' | b'~' | b'>') {
            self.endless(sym, start, doc, q);
            return;
        }
        self.def_body(sym, start, doc);
    }

    /// `def name(...) = value`: the method ends with the value. `eq` is the `=`.
    fn endless(&mut self, sym: Option<u32>, start: u32, doc: Option<(u32, u32)>, eq: usize) {
        self.pos = eq + 1;
        self.last_end = self.pos as u32;
        if let Some(sym) = sym {
            self.out.set_signature(sym, start, self.last_end);
            self.pend.push(Pend {
                kind: P_DEF,
                sym,
                depth: self.frames.len(),
                start,
                doc,
            });
        }
        self.val = true;
        self.cmd = false;
        self.assign = true;
        self.arg0 = false;
        self.stmt = false;
        self.ck = C_NONE;
    }
}
