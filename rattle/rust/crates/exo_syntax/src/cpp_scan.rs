//! The C++ scanner: tokens to symbols and references, as `lang_c.rs` of the reference
//! does over the tree of its C++ grammar.
//!
//! It is the C scanner (`c_scan.rs`, which see for the design) with what C++ adds:
//! names with scopes and template arguments, classes with bases and methods,
//! namespaces, templates, constructors and operators, `using`, lambdas and `new`.
//! The two share no code beyond the lexer: the reference's two grammars recover from
//! what they cannot read in different ways, and each scanner follows its own.
//!
//! C++ cannot be parsed without knowing which names are types and which are
//! templates. The reference grammar does not know either and decides by fixed
//! preferences (`a * b;` and `a<b> c;` declare, `a<b>(c)` calls a template, `a < b > c`
//! compares, `sizeof(a)` measures a value); those are followed here.

use crate::brace::{Kind, Toks};
use crate::c_lex::lex_cpp;
use crate::model::{RefKind, SymKind};
use crate::out::{Decl, MAX_NAME_BYTES, Out, ScopeKind};
use crate::route::{is_client_call, is_grpc_method};
use crate::text::{at, is_name_byte, is_name_start, push_bytes, push_compact, string_literal, sub};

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
/// `(` of the arguments of a call that was recorded with its name.
const R_ARGS: u8 = 10;
/// `{` of an initialiser.
const R_INIT: u8 = 11;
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
/// A keyword of C++ that is no name, type or call.
const W_CPP: u8 = 13;

// How a path is read.
const P_PROBE: u8 = 0;
/// As a type: the last name is a reference.
const P_TYPE: u8 = 1;
/// As a declared or called name.
const P_NAME: u8 = 2;

/// How far a look ahead for the `>` of template arguments goes.
const MAX_TARGS: u32 = 256;

fn word_class(text: &[u8]) -> u8 {
    match text {
        b"extern" | b"static" | b"register" | b"inline" | b"__inline" | b"__inline__"
        | b"__forceinline" | b"thread_local" | b"__thread" => W_STORAGE,
        b"virtual" | b"explicit" | b"friend" | b"mutable" | b"constexpr" | b"consteval"
        | b"constinit" => W_STORAGE,
        b"const" | b"volatile" | b"restrict" | b"__restrict__" | b"__extension__" | b"_Atomic"
        | b"_Noreturn" | b"noreturn" | b"_Nonnull" => W_QUAL,
        b"signed" | b"unsigned" | b"long" | b"short" => W_SIZED,
        b"bool" | b"char" | b"int" | b"float" | b"double" | b"void" | b"size_t" | b"ssize_t"
        | b"ptrdiff_t" | b"intptr_t" | b"uintptr_t" | b"charptr_t" | b"nullptr_t"
        | b"max_align_t" => W_PRIM,
        b"int8_t" | b"int16_t" | b"int32_t" | b"int64_t" | b"uint8_t" | b"uint16_t"
        | b"uint32_t" | b"uint64_t" | b"char8_t" | b"char16_t" | b"char32_t" | b"char64_t"
        | b"auto" => W_PRIM,
        b"struct" | b"union" | b"enum" | b"class" => W_TAG,
        b"__attribute__" | b"__attribute" | b"__declspec" | b"alignas" | b"_Alignas"
        | b"__based" => W_ATTR,
        b"typedef" => W_TYPEDEF,
        b"__cdecl" | b"__clrcall" | b"__stdcall" | b"__fastcall" | b"__thiscall"
        | b"__vectorcall" => W_CALLMOD,
        b"__restrict" | b"__uptr" | b"__sptr" | b"_unaligned" | b"__unaligned" => W_PTRMOD,
        b"if" | b"else" | b"while" | b"do" | b"for" | b"switch" | b"case" | b"default"
        | b"return" | b"break" | b"continue" | b"goto" | b"__try" | b"__except" | b"__finally"
        | b"__leave" => W_STMT,
        b"try" | b"catch" | b"throw" | b"co_return" | b"co_yield" => W_STMT,
        b"sizeof" | b"offsetof" | b"_Generic" | b"__alignof__" | b"__alignof" | b"_alignof"
        | b"alignof" | b"_Alignof" | b"asm" | b"__asm__" | b"__asm" | b"defined" => W_EXPR,
        b"NULL" | b"nullptr" | b"true" | b"false" | b"TRUE" | b"FALSE" | b"this" => W_LIT,
        b"namespace" | b"using" | b"template" | b"public" | b"private" | b"protected"
        | b"operator" | b"new" | b"delete" | b"typename" | b"decltype" | b"noexcept"
        | b"requires" | b"concept" | b"static_assert" | b"co_await" => W_CPP,
        _ => W_NONE,
    }
}

pub(crate) fn scan(out: &mut Out<'_>) {
    let lexed = lex_cpp(out.src);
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
        of_param: false,
        spec_block: false,
        spec_fields: false,
        defs: Vec::new(),
        tmpl: None,
        friend_at: usize::MAX,
        targs_until: 0,
        friend_tmpl: None,
        for_decl: usize::MAX,
        params_memo: Vec::new(),
        word_types: false,
        lit_first: false,
        guide_ok: false,
        try_tok: None,
        instance_at: usize::MAX,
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
    /// The type is a name with scopes.
    scoped: bool,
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
    /// The declared name as a path.
    path: Option<Path>,
    /// `[a, b]`: a structured binding.
    binding: bool,
    /// A parameter list stands in it: a body may follow.
    callable: bool,
    /// The arguments of an initialiser follow the name: `x(1)`.
    init: bool,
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
    /// The declarator read next is a parameter's: `(name)` in it is a parameter
    /// list, not a name in parentheses.
    of_param: bool,
    /// The specifiers read next are a statement's in a block, or a field's.
    spec_block: bool,
    spec_fields: bool,
    /// The classes and enums with a body that the look ahead found.
    defs: Vec<Def>,
    /// A `template <..>` line was read: where the first of the run starts, where
    /// the last starts, and the token at which what it declares begins.
    tmpl: Option<(usize, u32, usize)>,
    /// The declaration that starts at this token follows `friend`.
    friend_at: usize,
    /// Where the template arguments of the last name read in an expression end.
    targs_until: usize,
    /// The first token of the `template <..>` before that `friend`.
    friend_tmpl: Option<usize>,
    /// The declaration that starts at this token is a condition's or a loop's: it
    /// may end at the closing parenthesis, or at a `:`.
    for_decl: usize,
    /// Per `(`: whether it can be a parameter list (1 yes, 2 no), once known.
    params_memo: Vec<u8>,
    /// The specifiers read next are a parameter's: `true` and `sizeof` are names
    /// of types there, as they are to the grammar where it expects a type.
    word_types: bool,
    /// The parameters read next follow `T *name`: a literal word first in them
    /// is a type name to the grammar.
    lit_first: bool,
    /// A `template <..>` stands before the declaration being read: it may guide
    /// deduction.
    guide_ok: bool,
    /// The `try` before the body of the function being declared.
    try_tok: Option<usize>,
    /// The declaration that starts at this token follows `template` without
    /// parameters: it instantiates and declares nothing.
    instance_at: usize,
}

/// A struct, union, class or enum with a name and a body.
#[derive(Clone, Copy)]
struct Def {
    /// The `;` after the body belongs to it: it stands alone after `template <..>`.
    semi: bool,
    /// The keyword.
    tok: usize,
    name: usize,
    body: usize,
    start: u32,
    kind: SymKind,
}

/// A name with its scopes and template arguments: `a::b<c>::d`.
#[derive(Clone, Copy)]
struct Path {
    start: usize,
    /// The first token after it.
    end: usize,
    /// The token of the last name; of `~` or `operator` when it is special.
    last: usize,
    /// The first token after the last name, before its template arguments.
    name_end: usize,
    /// `::` stands in it.
    scoped: bool,
    /// The last name has template arguments.
    targs: bool,
    /// 0 a name, 1 `~name`, 2 `operator +`, 3 `operator type`.
    special: u8,
    /// `::template` stands in it: the reference finds no name for it.
    dependent: bool,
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
                    self.bad();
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
                        if args && i >= self.targs_until {
                            self.check_argument(i);
                            let class = self.class(i + 1);
                            if class == W_QUAL || class == W_STORAGE {
                                self.bad();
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
            self.bad();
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

    /// Something the grammar takes as an error.
    fn bad(&mut self) {
        self.out.partial = true;
    }

    // ---- names ----

    /// `::` at `i`.
    fn is_scope(&self, i: usize) -> bool {
        self.t.is_pair(i, b':', b':')
    }

    /// `...` at `i`.
    fn is_dots(&self, i: usize) -> bool {
        self.t.is_punct(i, b'.') && self.t.is_punct(i + 1, b'.') && self.t.is_punct(i + 2, b'.')
    }

    /// The `>` that closes the template arguments opened by the `<` at `open`, when
    /// what stands between can be arguments. `mode` 1 is an expression, where
    /// `a < b > c` compares; 2 a parameter list, where `=` may stand.
    fn targs_end(&self, open: usize, limit: usize, mode: u8) -> Option<usize> {
        let mut depth = 1u32;
        let mut j = open + 1;
        let mut steps = 0u32;
        while j < limit && steps < MAX_TARGS {
            steps += 1;
            match self.t.kind(j) {
                Some(Kind::Open) => {
                    // The body of a lambda may stand in them, and `Name{1}`.
                    let body = j > open
                        && (self.t.is_close(j - 1, b']')
                            || self.t.is_close(j - 1, b')')
                            || self.is_name(j - 1)
                            || self.t.is_punct(j - 1, b'>'));
                    if (self.t.byte(j) == b'{' && !body) || !self.t.is_closed(j) {
                        return None;
                    }
                    j = self.t.after_group(j);
                    continue;
                }
                Some(Kind::Close) | Some(Kind::Semi) | Some(Kind::Tag) | None => return None,
                Some(Kind::Punct) => {
                    let b = self.t.byte(j);
                    if b == b'<' {
                        depth += 1;
                    } else if b == b'>' {
                        depth -= 1;
                        if depth == 0 {
                            return Some(j);
                        }
                    } else if b == b'-' {
                        if self.is_arrow(j) {
                            j += 2;
                            continue;
                        }
                    } else if b == b'=' {
                        // `!=` and `==` compare, in a type's arguments too.
                        let compares = (j > open
                            && self.t.is_punct(j - 1, b'!')
                            && self.t.adjacent(j - 1))
                            || (self.t.is_punct(j + 1, b'=') && self.t.adjacent(j))
                            || (j > open && self.t.is_punct(j - 1, b'=') && self.t.adjacent(j - 1));
                        if mode != 2 && (mode == 1 || !compares) {
                            return None;
                        }
                    } else if b == b'&' {
                        if mode == 1
                            && self.t.is_pair(j, b'&', b'&')
                            && !self.t.is_punct(j + 2, b'>')
                            && !self.t.is_punct(j + 2, b',')
                            && !self.t.is_punct(j + 2, b'.')
                        {
                            return None;
                        }
                    } else if matches!(b, b'|' | b'?' | b'!') && mode == 1 {
                        return None;
                    }
                }
                _ => {}
            }
            j += 1;
        }
        None
    }

    /// In an expression: true when what follows the `>` at `close` cannot be the
    /// right side of a comparison, so that `a<b>` before it is a template.
    fn targs_follow(&self, close: usize) -> bool {
        let next = close + 1;
        match self.t.kind(next) {
            Some(Kind::Open) | Some(Kind::Close) | Some(Kind::Semi) | None => true,
            // `a<b> + c`, `a<b> == c`: any operator but `=`; a name or a number
            // after it makes a comparison.
            Some(Kind::Punct) => self.t.byte(next) != b'=' || self.t.is_pair(next, b'=', b'='),
            _ => false,
        }
    }

    /// The end of the template argument that starts at `a`: the next `,` outside
    /// brackets of any kind, or `close`.
    fn targ_end(&self, a: usize, close: usize) -> usize {
        let mut depth = 0u32;
        let mut k = a;
        while k < close {
            match self.t.kind(k) {
                Some(Kind::Open) => {
                    k = self.t.after_group(k);
                    continue;
                }
                Some(Kind::Punct) => {
                    let b = self.t.byte(k);
                    if b == b'<' {
                        depth += 1;
                    } else if b == b'>' {
                        depth = depth.saturating_sub(1);
                    } else if b == b',' && depth == 0 {
                        break;
                    }
                }
                _ => {}
            }
            k += 1;
        }
        if k > close { close } else { k }
    }

    /// Marks the template arguments between `open` and `close`: each is a type
    /// where it can be one.
    fn mark_targs(&mut self, open: usize, close: usize) {
        if self.depth >= MAX_DEPTH {
            return;
        }
        self.depth += 1;
        let mut a = open + 1;
        let mut parts = 0u32;
        while a < close && parts < 256 {
            parts += 1;
            let b = self.targ_end(a, close);
            let mut e = b;
            if e >= a + 3 && self.is_dots(e - 3) {
                e -= 3;
            }
            if e > a && self.type_class(a, e) > 0 {
                self.mark_type(a, e);
                // `long(int)`: a type here, no call.
                if self.class(a) == W_SIZED
                    && self.t.is_open(a + 1, b'(')
                    && self.role_of(a) & ROLE == R_NONE
                {
                    self.set_role(a, R_SKIP);
                }
            }
            a = b + 1;
        }
        self.depth -= 1;
    }

    /// Marks the parameters of a template between `open` and `close`.
    fn tparams(&mut self, open: usize, close: usize) {
        if self.depth >= MAX_DEPTH {
            return;
        }
        self.depth += 1;
        let mut a = open + 1;
        let mut parts = 0u32;
        while a < close && parts < 256 {
            parts += 1;
            let b = self.targ_end(a, close);
            let mut k = a;
            if self.t.is_word(k, b"template") && self.t.is_punct(k + 1, b'<') {
                match self.targs_end(k + 1, b, 2) {
                    Some(inner) => {
                        self.tparams(k + 1, inner);
                        k = inner + 1;
                    }
                    None => k = b,
                }
            }
            let word = self.t.is_word(k, b"typename") || self.t.is_word(k, b"class");
            let named = self.is_name(k + 1) && (k + 2 >= b || self.t.is_punct(k + 2, b'='));
            let pack = self.is_dots(k + 1) && (k + 4 >= b || (self.is_name(k + 4) && k + 5 >= b));
            if word && (k + 1 >= b || named || pack || self.t.is_punct(k + 1, b'=')) {
                self.set_role(k, R_SKIP);
                k += 1;
                let mut variadic = false;
                if self.is_dots(k) {
                    variadic = true;
                    k += 3;
                }
                if k < b && self.is_name(k) {
                    // The reference takes the name of a pack as a use of it.
                    self.set_role(k, if variadic { R_TYPE } else { R_SKIP });
                    k += 1;
                }
                if k < b && self.t.is_punct(k, b'=') {
                    if k + 2 == b && self.is_name(k + 1) {
                        // A lone name as the default is no use of it to the
                        // reference.
                        self.set_role(k + 1, R_SKIP);
                    } else {
                        self.mark_type(k + 1, b);
                    }
                }
            } else if k < b {
                let e = self.default_at(k, b);
                let spec = self.specifiers(k, e, true, false);
                if spec.has_type && spec.end < e {
                    self.of_param = true;
                    self.declarator(spec.end, e, true, false, false, 1);
                    self.of_param = false;
                }
            }
            a = b + 1;
        }
        self.depth -= 1;
    }

    /// Where the name of an operator function ends whose word `operator` is at `j`,
    /// and whether it is a conversion (`operator bool`).
    fn operator_end(&self, j: usize, limit: usize) -> (usize, bool) {
        let k = j + 1;
        if self.t.is_open(k, b'(') && self.t.is_close(k + 1, b')') {
            return (k + 2, false);
        }
        if self.t.is_open(k, b'[') && self.t.is_close(k + 1, b']') {
            return (k + 2, false);
        }
        if self.t.is_word(k, b"new")
            || self.t.is_word(k, b"delete")
            || self.t.is_word(k, b"co_await")
        {
            if self.t.is_open(k + 1, b'[') && self.t.is_close(k + 2, b']') {
                return (k + 3, false);
            }
            return (k + 1, false);
        }
        if self.t.kind(k) == Some(Kind::Str) {
            return if self.t.is_ident(k + 1) {
                (k + 2, false)
            } else {
                (k + 1, false)
            };
        }
        if self.t.kind(k) == Some(Kind::Punct) && !self.is_scope(k) {
            let mut e = k;
            while e < limit
                && e < k + 3
                && self.t.kind(e) == Some(Kind::Punct)
                && (e == k || self.t.adjacent(e - 1))
            {
                e += 1;
            }
            return (e, false);
        }
        let mut e = k;
        while e < limit && e < k + 32 {
            match self.t.kind(e) {
                Some(Kind::Open) | Some(Kind::Close) | Some(Kind::Semi) | Some(Kind::Tag)
                | None => break,
                _ => e += 1,
            }
        }
        (e, true)
    }

    /// Reads a name with its scopes and template arguments from `k`. `mode` says
    /// what to mark; `strict` that it stands in an expression; `declares` that a
    /// destructor or an operator may be named.
    fn path(
        &mut self,
        k: usize,
        limit: usize,
        mode: u8,
        strict: bool,
        declares: bool,
    ) -> Option<Path> {
        if self.depth >= MAX_DEPTH {
            return None;
        }
        let mut j = k;
        let mut scoped = false;
        if self.is_scope(j) {
            j += 2;
            scoped = true;
        }
        // The name, the `<` and the `>` of each part; no `<` is 0.
        let mut segs: Vec<(usize, usize, usize)> = Vec::new();
        let mut special = 0u8;
        let mut dependent = false;
        let last;
        let name_end;
        let mut targs = false;
        let mut steps = 0u32;
        loop {
            steps += 1;
            if steps > 64 || j >= limit {
                return None;
            }
            if scoped && self.t.is_word(j, b"template") {
                dependent = true;
                j += 1;
            }
            if declares && self.t.is_punct(j, b'~') && self.is_name(j + 1) && j + 1 < limit {
                special = 1;
                last = j;
                name_end = j + 2;
                j += 2;
                break;
            }
            if declares && self.t.is_word(j, b"operator") {
                let (end, conversion) = self.operator_end(j, limit);
                special = if conversion { 3 } else { 2 };
                last = j;
                name_end = end;
                j = end;
                break;
            }
            // After `::` the names of the primitive types are names like any other.
            let plain = scoped
                && self.t.is_ident(j)
                && (self.class(j) == W_PRIM || self.class(j) == W_SIZED);
            if !self.is_name(j) && !plain {
                return None;
            }
            let seg = j;
            j += 1;
            let mut open = 0;
            let mut close = 0;
            if j < limit && self.t.is_punct(j, b'<') {
                // After `.template` arguments are certain.
                let certain = seg > 0 && self.t.is_word(seg - 1, b"template");
                if let Some(c) = self.targs_end(j, limit, if strict && !certain { 1 } else { 0 }) {
                    open = j;
                    close = c;
                }
            }
            let next = if close > 0 { close + 1 } else { j };
            let after = next + 2;
            let prim = self.t.is_ident(after)
                && (self.class(after) == W_PRIM || self.class(after) == W_SIZED);
            let more = self.is_scope(next)
                && after < limit
                && (self.is_name(after)
                    || prim
                    || self.t.is_word(after, b"template")
                    || (declares
                        && (self.t.is_punct(after, b'~') || self.t.is_word(after, b"operator"))));
            if more {
                segs.push((seg, open, close));
                j = after;
                scoped = true;
                continue;
            }
            if close > 0 && strict && !self.targs_follow(close) {
                open = 0;
                close = 0;
            }
            segs.push((seg, open, close));
            last = seg;
            name_end = seg + 1;
            targs = close > 0;
            j = if close > 0 { close + 1 } else { seg + 1 };
            break;
        }
        if j > limit {
            return None;
        }
        if mode != P_PROBE {
            let count = segs.len();
            let mut idx = 0;
            while idx < count {
                let (seg, open, close) = segs[idx];
                idx += 1;
                let is_last = idx == count && special == 0;
                let role = if is_last {
                    if mode == P_TYPE { R_TYPE } else { R_SKIP }
                } else if close > 0 {
                    R_TYPE
                } else {
                    R_SKIP
                };
                self.set_role(seg, role);
                if close > 0 {
                    self.mark_targs(open, close);
                }
            }
            if special == 1 {
                self.set_role(last + 1, R_SKIP);
            } else if special == 2 {
                let mut m = last;
                while m < name_end {
                    self.set_role(m, R_SKIP);
                    m += 1;
                }
            } else if special == 3 {
                self.set_role(last, R_SKIP);
                self.mark_type(last + 1, name_end);
            }
        }
        Some(Path {
            start: k,
            end: j,
            last,
            name_end,
            scoped,
            targs,
            special,
            dependent,
        })
    }

    /// The tokens of the names of the scopes of a path: `a` and `b` of `a::b<c>::d`.
    fn scope_names(&self, p: &Path) -> Vec<usize> {
        let mut names: Vec<usize> = Vec::new();
        let mut j = p.start;
        if self.is_scope(j) {
            j += 2;
        }
        let mut steps = 0u32;
        while j < p.last && steps < 64 {
            steps += 1;
            if self.t.is_word(j, b"template") {
                j += 1;
                continue;
            }
            if !self.t.is_ident(j) {
                break;
            }
            names.push(j);
            j += 1;
            if self.t.is_punct(j, b'<') {
                match self.targs_end(j, p.last, 0) {
                    Some(c) => j = c + 1,
                    None => break,
                }
            }
            if self.is_scope(j) {
                j += 2;
            } else {
                break;
            }
        }
        names
    }

    /// The last name of a path: `d`, `~d`, `operator==`.
    fn path_name(&self, p: &Path) -> String {
        let mut name = String::new();
        if p.special == 0 {
            push_bytes(&mut name, self.t.text(p.last));
        } else if p.name_end > p.last {
            let text = self
                .out
                .text(self.t.start(p.last), self.t.end(p.name_end - 1));
            push_compact(&mut name, text);
        }
        name
    }

    /// A path as the reference writes it: the names joined by `::`, no arguments.
    fn path_text(&self, p: &Path) -> String {
        let mut text = String::new();
        let scopes = self.scope_names(p);
        let mut at_scope = 0;
        while at_scope < scopes.len() {
            push_bytes(&mut text, self.t.text(scopes[at_scope]));
            text.push_str("::");
            at_scope += 1;
        }
        text.push_str(&self.path_name(p));
        text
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
            self.bad();
        }
        if top_kind == FrameKind::Enum {
            // An enumerator may follow the line without a comma before it.
            self.set_start(true);
        }
        // In a class the grammar has no node for an inclusion.
        let unread: &[u8] = b"";
        let word = if top_kind == FrameKind::Fields && word == b"include" {
            unread
        } else {
            word
        };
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
            self.bad();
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
                self.bad();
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
                    self.bad();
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
                } else if self.t.is_open(i + 1, b'[') && self.t.adjacent(i) {
                    // `[[attribute]]`, and then what it belongs to.
                    self.set_role(i, R_PLAIN);
                    let after = self.t.after_group(i);
                    let class = self.class(after);
                    if class == W_STMT || class == W_CPP || !self.t.is_ident(after) {
                        self.flag(after, if declares { F_DECL } else { F_STMT });
                    } else if declares
                        || top_kind == FrameKind::File
                        || top_kind == FrameKind::Fields
                    {
                        self.declaration(i, top_kind);
                    }
                }
                return;
            }
            Some(Kind::Ident) => {}
            Some(Kind::Punct) => {
                // `::name x;`, and `~Name();` in a class.
                let scoped = self.is_scope(i) && self.is_name(i + 2);
                let destructor = self.t.is_punct(i, b'~')
                    && self.is_name(i + 1)
                    && top_kind == FrameKind::Fields;
                if (scoped || destructor)
                    && (declares || top_kind == FrameKind::File || top_kind == FrameKind::Fields)
                {
                    self.declaration(i, top_kind);
                }
                return;
            }
            _ => return,
        }
        if self.role_of(i) & ROLE != R_NONE {
            return;
        }
        let text = self.t.text(i);
        let class = word_class(text);
        if (class == W_CPP || text == b"inline" || text == b"friend") && self.cpp_statement(i) {
            return;
        }
        if class == W_STMT && top_kind != FrameKind::Fields {
            match text {
                b"if" | b"while" | b"switch" | b"__except" => {
                    let mut open = i + 1;
                    if self.t.is_word(open, b"constexpr") || self.t.is_word(open, b"consteval") {
                        open += 1;
                    }
                    if self.t.is_open(open, b'(') {
                        self.set_role(open, R_PLAIN);
                        // A condition may declare: `if (T *p = f())`.
                        self.flag(open + 1, F_DECL);
                        self.for_decl = open + 1;
                        let after = self.t.after_group(open);
                        self.flag(after, F_STMT);
                    }
                }
                b"for" => {
                    if self.t.is_open(i + 1, b'(') {
                        self.set_role(i + 1, R_PLAIN);
                        self.flag(i + 2, F_DECL);
                        self.for_decl = i + 2;
                        let after = self.t.after_group(i + 1);
                        self.flag(after, F_STMT);
                    }
                }
                b"try" => self.flag(i + 1, F_STMT),
                b"catch" => {
                    if self.t.is_open(i + 1, b'(') {
                        self.params(i + 1, false, 0);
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
                        if self.t.is_open(i + 2, b'(') && !self.params_ok(i + 2, 0) {
                            // `else name(1);`: a variable of type `else`.
                            self.set_role(i + 2, R_PLAIN);
                            let limit = self.limit();
                            let semi = self.t.after_group(i + 2);
                            if self.t.is_semi(semi) && semi < limit && !self.out.in_func() {
                                let start = self.t.start(i);
                                self.out.add_sym(Decl {
                                    kind: SymKind::Var,
                                    name: self.t.text(i + 1),
                                    start,
                                    end: self.t.end(semi),
                                    sig_start: start,
                                    sig_end: self.t.end(semi),
                                    doc: None,
                                    scope: None,
                                });
                            }
                        } else if self.t.is_open(i + 2, b'(') {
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
                                } else if b == b':' && self.is_scope(k) {
                                    k += 2;
                                    continue;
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

    /// The statements that only C++ has. True when the look ahead is done.
    fn cpp_statement(&mut self, i: usize) -> bool {
        let limit = self.limit();
        let text = self.t.text(i);
        match text {
            b"template" => {
                let mut next = i + 1;
                if !self.t.is_punct(next, b'<') {
                    self.instance_at = next;
                    self.flag(next, F_DECL);
                    return true;
                }
                if self.t.is_punct(next, b'<') {
                    match self.targs_end(next, limit, 2) {
                        Some(close) => {
                            self.tparams(next, close);
                            next = close + 1;
                        }
                        None => {
                            self.bad();
                            return true;
                        }
                    }
                }
                if self.t.is_word(next, b"requires") && next < limit {
                    // `template <class T> requires C<T>`
                    self.set_role(next, R_SKIP);
                    next = self.constraint(next + 1, limit, true);
                }
                let first = match self.tmpl {
                    Some((first, _, at)) => {
                        if at == i {
                            first
                        } else {
                            i
                        }
                    }
                    None => i,
                };
                self.tmpl = Some((first, self.t.start(i), next));
                self.flag(next, F_DECL);
                true
            }
            b"inline" | b"namespace" => {
                let kw = if text == b"inline" { i + 1 } else { i };
                if !self.t.is_word(kw, b"namespace") {
                    return false;
                }
                let mut k = kw + 1;
                let mut steps = 0u32;
                while steps < 8
                    && k < limit
                    && self.class(k) == W_ATTR
                    && self.t.is_open(k + 1, b'(')
                {
                    k = self.t.after_group(k + 1);
                    steps += 1;
                }
                let from = k;
                while k < limit
                    && steps < 64
                    && (self.is_name(k) || self.is_scope(k) || self.t.is_word(k, b"inline"))
                {
                    if self.t.is_ident(k) {
                        self.set_role(k, R_SKIP);
                        k += 1;
                    } else {
                        k += 2;
                    }
                    steps += 1;
                }
                if k < limit && self.t.is_open(k, b'{') {
                    self.set_role(k, R_FILE);
                    if k > from {
                        let mut compact = String::new();
                        push_compact(
                            &mut compact,
                            self.out.text(self.t.start(from), self.t.end(k - 1)),
                        );
                        let name = compact.replace("::", ".");
                        let own = self.t.doc_for(self.out, i);
                        let doc = self.take_doc(own);
                        let start = self.t.start(i);
                        let id = self.out.add_sym(Decl {
                            kind: SymKind::Module,
                            name: name.as_bytes(),
                            start,
                            end: self.t.group_end(k),
                            sig_start: start,
                            sig_end: self.t.start(k),
                            doc,
                            scope: Some(ScopeKind::Module),
                        });
                        if id.is_some() {
                            self.pops.push(self.t.after_group(k));
                        }
                    }
                    return true;
                }
                // `namespace a = b::c;`
                self.skip_names_to_semi(k, limit);
                true
            }
            b"using" => {
                let mut eq = i + 2;
                if self.t.is_open(eq, b'[') && self.t.is_open(eq + 1, b'[') && self.t.adjacent(eq) {
                    // `using X [[maybe_unused]] = Y;`
                    self.attribute(eq);
                    eq = self.t.after_group(eq);
                }
                if self.is_name(i + 1) && self.t.is_punct(eq, b'=') && eq < limit {
                    let end_tok = self.skip_to_semi(eq + 1, limit);
                    self.set_role(i + 1, R_SKIP);
                    self.mark_type(eq + 1, end_tok);
                    let closed = self.t.is_semi(end_tok) && end_tok < limit;
                    if !closed {
                        self.bad();
                    }
                    let (start, doc_tok) = match self.tmpl {
                        Some((first, start, at)) => {
                            if at == i {
                                (start, first)
                            } else {
                                (self.t.start(i), i)
                            }
                        }
                        None => (self.t.start(i), i),
                    };
                    self.tmpl = None;
                    let end = if closed {
                        self.t.end(end_tok)
                    } else {
                        self.t.end(end_tok.saturating_sub(1))
                    };
                    let mut own = self.t.doc_for(self.out, i);
                    if own.is_none() {
                        own = self.t.doc_for(self.out, doc_tok);
                    }
                    let doc = self.take_doc(own);
                    self.out.add_sym(Decl {
                        kind: SymKind::Type,
                        name: self.t.text(i + 1),
                        start,
                        end,
                        sig_start: start,
                        sig_end: end,
                        doc,
                        scope: None,
                    });
                    return true;
                }
                // `using a::B<T>::b;`: the templates in the name are types.
                let mut from = i + 1;
                if self.t.is_word(from, b"typename") {
                    from += 1;
                }
                if let Some(p) = self.path(from, limit, P_PROBE, false, true)
                    && p.scoped
                {
                    self.path(from, limit, P_NAME, false, true);
                }
                self.skip_names_to_semi(i + 1, limit);
                true
            }
            b"public" | b"private" | b"protected" => {
                if self.t.is_punct(i + 1, b':') && !self.is_scope(i + 1) {
                    self.flag(i + 2, F_DECL);
                    return true;
                }
                false
            }
            b"friend" => {
                self.friend_tmpl = match self.tmpl {
                    Some((first, _, at)) => {
                        if at == i {
                            Some(first)
                        } else {
                            None
                        }
                    }
                    None => None,
                };
                self.friend_at = i + 1;
                self.flag(i + 1, F_DECL);
                true
            }
            b"static_assert" => {
                if self.t.is_open(i + 1, b'(') {
                    self.set_role(i + 1, R_PLAIN);
                    if i > 0 && self.t.is_word(i - 1, b"else") {
                        // After `else` a call by that name, to the grammar.
                        self.out
                            .add_ref(RefKind::Call, text, self.t.start(i), self.t.end(i));
                    }
                }
                true
            }
            b"concept" => {
                if self.is_name(i + 1) {
                    self.set_role(i + 1, R_SKIP);
                }
                true
            }
            b"requires" => {
                // `requires C<T>;` in what a `requires` asks for.
                if !self.t.is_open(i + 1, b'(') && !self.t.is_open(i + 1, b'{') {
                    self.constraint(i + 1, limit, true);
                }
                true
            }
            b"new" | b"delete" | b"noexcept" | b"co_await" => true,
            _ => false,
        }
    }

    /// Marks the names in the `[[attribute]]` opened at `open` as read.
    fn attribute(&mut self, open: usize) {
        let close = self.t.mate_of(open);
        let mut k = open + 1;
        let mut steps = 0u32;
        while k < close && steps < 256 {
            steps += 1;
            if self.t.is_ident(k) && self.role_of(k) & ROLE == R_NONE {
                self.set_role(k, R_SKIP);
            }
            k += 1;
        }
    }

    /// Marks the names up to the `;` as read: `using namespace a::b;`.
    fn skip_names_to_semi(&mut self, k: usize, limit: usize) {
        let mut k = k;
        let mut steps = 0u32;
        while k < limit && steps < 256 {
            steps += 1;
            match self.t.kind(k) {
                Some(Kind::Ident) => {
                    if self.role_of(k) & ROLE == R_NONE {
                        self.set_role(k, R_SKIP);
                    }
                }
                Some(Kind::Semi) | Some(Kind::Close) | Some(Kind::Open) | Some(Kind::Tag) => break,
                _ => {}
            }
            k += 1;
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

    /// Where the declarator of a declaration without a type starts: a constructor, a
    /// destructor or an operator, after `explicit`, `virtual` and their kin.
    fn typeless(&mut self, i: usize, limit: usize, ctx: FrameKind) -> Option<usize> {
        let mut s = i;
        let mut steps = 0u32;
        while s < limit && steps < 16 {
            steps += 1;
            let class = self.class(s);
            if class == W_STORAGE || class == W_QUAL {
                s += 1;
            } else if class == W_ATTR {
                s = if self.t.is_open(s + 1, b'(') {
                    self.t.after_group(s + 1)
                } else {
                    s + 1
                };
            } else if self.t.is_open(s, b'[') && self.t.is_open(s + 1, b'[') && self.t.adjacent(s) {
                s = self.t.after_group(s);
            } else {
                break;
            }
        }
        let p = self.path(s, limit, P_PROBE, false, true)?;
        if !self.t.is_open(p.end, b'(') || !self.t.is_closed(p.end) || p.end >= limit {
            return None;
        }
        if p.special != 0 {
            return Some(s);
        }
        if ctx == FrameKind::Fields {
            // `Name(..)` declares a constructor; `T (*name)(..)` a field.
            let first = p.end + 1;
            if p.scoped
                || self.t.is_punct(first, b'*')
                || self.t.is_punct(first, b'&')
                || self.t.is_open(first, b'(')
            {
                return None;
            }
            return Some(s);
        }
        // At the top: a definition, which has a body.
        let mut e = self.t.after_group(p.end);
        let mut more = 0u32;
        while e < limit && more < 16 {
            more += 1;
            if self.t.is_word(e, b"noexcept") || self.t.is_word(e, b"throw") {
                e = if self.t.is_open(e + 1, b'(') {
                    self.t.after_group(e + 1)
                } else {
                    e + 1
                };
            } else if self.class(e) == W_QUAL
                || self.t.is_word(e, b"override")
                || self.t.is_word(e, b"final")
            {
                e += 1;
            } else {
                break;
            }
        }
        let init = self.t.is_punct(e, b':') && !self.is_scope(e);
        let preset = self.t.is_punct(e, b'=')
            && (self.t.is_word(e + 1, b"default") || self.t.is_word(e + 1, b"delete"));
        if e < limit && (self.t.is_open(e, b'{') || init || preset || self.t.is_word(e, b"try")) {
            return Some(s);
        }
        if e < limit && self.is_arrow(e) && !p.scoped && self.guide_ok {
            // `Name(T) -> Name<T>;` guides deduction.
            return Some(s);
        }
        None
    }

    /// True when a word that only a type has stands directly in the group opened
    /// at `open`: `(int, T)`.
    fn has_prim(&self, open: usize) -> bool {
        if !self.t.is_open(open, b'(') {
            return false;
        }
        let close = self.t.mate_of(open);
        let mut k = open + 1;
        let mut steps = 0u32;
        while k < close && steps < 1024 {
            steps += 1;
            if self.t.kind(k) == Some(Kind::Open) {
                k = self.t.after_group(k);
                continue;
            }
            let class = self.class(k);
            if class == W_PRIM || class == W_SIZED || class == W_QUAL || class == W_TAG {
                return true;
            }
            k += 1;
        }
        false
    }

    /// True when a `;` stands directly in the group opened at `open`.
    fn has_semi(&self, open: usize) -> bool {
        let close = self.t.mate_of(open);
        let mut k = open + 1;
        let mut steps = 0u32;
        if self.class(k) == W_STMT {
            return true;
        }
        while k < close && steps < 4096 {
            steps += 1;
            match self.t.kind(k) {
                Some(Kind::Semi) => return true,
                Some(Kind::Open) => k = self.t.after_group(k),
                _ => k += 1,
            }
        }
        false
    }

    /// True when the braces opened at `open` hold preprocessor lines and nothing else.
    fn only_lines(&self, open: usize) -> bool {
        let close = self.t.mate_of(open);
        let mut k = open + 1;
        if k >= close {
            return false;
        }
        while k < close {
            if self.t.kind(k) != Some(Kind::Tag) {
                return false;
            }
            k += 1;
        }
        true
    }

    /// Steps over the initialisers of a constructor from `k`, after the `:`.
    fn ctor_init(&mut self, k: usize, limit: usize) -> usize {
        let mut k = k;
        let mut steps = 0u32;
        while k < limit && steps < 256 {
            steps += 1;
            match self.path(k, limit, P_NAME, false, false) {
                Some(p) => k = p.end,
                None => break,
            }
            if self.t.is_open(k, b'(') {
                self.set_role(k, R_PLAIN);
                k = self.t.after_group(k);
            } else if self.t.is_open(k, b'{') {
                self.set_role(k, R_INIT);
                k = self.t.after_group(k);
            } else {
                break;
            }
            if self.is_dots(k) {
                k += 3;
            }
            if self.t.is_punct(k, b',') {
                k += 1;
            } else {
                break;
            }
        }
        if k > limit { limit } else { k }
    }

    /// Tries to read a declaration at `i`; adds its symbols and marks its tokens.
    fn declaration(&mut self, i: usize, ctx: FrameKind) {
        let limit = self.limit();
        let in_block = ctx == FrameKind::Block || ctx == FrameKind::Group || ctx == FrameKind::Init;
        let in_cond = self.for_decl == i;
        self.for_decl = usize::MAX;
        let friend = self.friend_at == i;
        self.friend_at = usize::MAX;
        let instance = self.instance_at == i;
        self.instance_at = usize::MAX;
        let tmpl = match self.tmpl {
            Some((first, start, at)) => {
                if at == i {
                    Some((first, start))
                } else {
                    None
                }
            }
            None => None,
        };
        if tmpl.is_some() {
            self.tmpl = None;
        }
        self.guide_ok = tmpl.is_some();
        let typeless = if in_block {
            None
        } else {
            self.typeless(i, limit, ctx)
        };
        self.guide_ok = false;
        let mut spec = Spec {
            end: i,
            has_type: true,
            definite: true,
            type_tok: None,
            typedef: false,
            bad: false,
            scoped: false,
        };
        let j;
        if let Some(from) = typeless {
            spec.end = from;
            j = from;
        } else {
            self.spec_block = in_block;
            self.spec_fields = ctx == FrameKind::Fields;
            spec = self.specifiers(i, limit, false, false);
            self.spec_block = false;
            self.spec_fields = false;
            if !spec.has_type {
                return;
            }
            j = spec.end;
            if in_block && !spec.definite && j > i && self.t.is_punct(j - 1, b'>') && j < limit {
                // `a<b || c> d`: a declaration when a name follows and then what
                // ends or starts its value; anything else compares.
                let follows = if self.t.is_ident(j) {
                    let n = j + 1;
                    let assigns = self.t.is_punct(n, b'=') && !self.t.is_pair(n, b'=', b'=');
                    let ranges = self.t.is_punct(n, b':') && !self.is_scope(n);
                    let loose = !in_cond
                        && (n >= limit
                            || self.t.is_punct(n, b',')
                            || self.t.kind(n) == Some(Kind::Open));
                    self.class(j) == W_NONE
                        && (loose
                            || self.t.is_semi(n)
                            || self.t.is_open(n, b'{')
                            || assigns
                            || ranges)
                } else {
                    self.t.is_punct(j, b'*')
                        || self.t.is_punct(j, b'&')
                        || self.t.kind(j) == Some(Kind::Open)
                        || self.is_scope(j)
                        || self.is_dots(j)
                };
                if !follows {
                    return;
                }
            }
            if j == i + 1
                && self.class(i) == W_PRIM
                && self.t.is_open(j, b'(')
                && j < limit
                && ctx != FrameKind::Fields
                && tmpl.is_none()
            {
                // `void (*name)(a * b);` reads as an expression where it can.
                let d = self.declarator(j, limit, false, false, false, 0);
                let ends = self.t.is_semi(d.end)
                    || self.t.is_punct(d.end, b',')
                    || self.t.is_punct(d.end, b'=');
                let typed = d.typed || self.has_prim(self.t.after_group(j));
                if d.name.is_some() && ends && d.parens > 0 && !typed && !d.func {
                    return;
                }
                if in_block && !ends {
                    // `int(a) & b`: a value.
                    return;
                }
            }
            if in_block && self.t.is_open(j, b'{') && j < limit {
                // `T{a} == b`: a value.
                return;
            }
            if spec.type_tok.is_some() {
                // A lone name as the type: the token after it decides.
                let next = self.t.kind(j);
                if self.t.is_ident(j) && j < limit {
                    // `a b`: a declaration.
                    if self.class(j) == W_LIT || self.class(j) == W_EXPR || self.class(j) == W_STMT
                    {
                        return;
                    }
                } else if (self.t.is_punct(j, b'*') || self.t.is_punct(j, b'&')) && j < limit {
                    if !in_block && !spec.definite && ctx == FrameKind::File && self.out.in_module()
                    {
                        // `a* (*b)(c * d) = e;` in a namespace multiplies.
                        let d = self.declarator(j, limit, false, false, false, 0);
                        if d.name.is_some() && d.parens > 0 && !d.typed && !d.func {
                            return;
                        }
                    }
                    if in_block && !spec.definite {
                        let d = self.declarator(j, limit, false, false, false, 0);
                        let mut ends = self.t.is_semi(d.end)
                            || self.t.is_punct(d.end, b',')
                            || (self.t.is_punct(d.end, b'=') && !self.t.is_punct(d.end + 1, b'='))
                            || self.t.is_open(d.end, b'{');
                        if in_cond && self.t.is_punct(d.end, b':') && !self.is_scope(d.end) {
                            ends = true;
                        }
                        if in_cond && self.t.is_semi(d.end) && self.t.is_punct(j, b'&') {
                            // `for (a & b; ..)`
                            ends = false;
                        }
                        // `a * b(1);` multiplies by the result of a call.
                        if d.name.is_none()
                            || !ends
                            || d.init
                            || d.ptrs <= d.parens.saturating_mul(10)
                        {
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
                        // types.
                        let body = self.t.after_group(j);
                        if !in_cond
                            && self.t.is_open(body, b'{')
                            && body < limit
                            && self.t.is_closed(j)
                            && self.t.mate_of(j) > j + 1
                            && self.params_ok(j, 0)
                        {
                            // `FOREACH (a, b) { .. }`: the definition of a function,
                            // to the grammar.
                            self.set_role(i, R_SKIP);
                            self.params(j, false, 0);
                            self.set_role(body, R_BLOCK);
                            let start = self.t.start(i);
                            let id = self.out.add_sym(Decl {
                                kind: SymKind::Function,
                                name: self.t.text(i),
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
                            return;
                        }
                        let d = self.declarator(j, limit, false, false, false, 0);
                        let ends = self.t.is_semi(d.end)
                            || self.t.is_punct(d.end, b',')
                            || self.t.is_punct(d.end, b'=');
                        let typed = d.typed || self.has_prim(self.t.after_group(j));
                        if d.name.is_none() || !(ends && typed) || d.parens == 0 {
                            return;
                        }
                    } else {
                        // At the top `T (*name)(U u);` declares, as its parameters
                        // can only be types; anything else is a call, and an error
                        // when no `;` ends it.
                        let d = self.declarator(j, limit, false, false, false, 0);
                        let ends = self.t.is_semi(d.end)
                            || self.t.is_punct(d.end, b',')
                            || self.t.is_punct(d.end, b'=');
                        // `NAME(A, B)(T x) { .. }`: two lists of parameters and no
                        // symbol.
                        let second = self.t.after_group(j);
                        if self.t.is_open(second, b'(')
                            && self.t.is_open(self.t.after_group(second), b'{')
                            && self.params_ok(j, 0)
                            && self.params_ok(second, 0)
                            && self.t.after_group(second) < limit
                        {
                            self.set_role(i, R_SKIP);
                            self.params(j, false, 0);
                            self.params(second, false, 0);
                            self.set_role(self.t.after_group(second), R_BLOCK);
                            return;
                        }
                        let typed = d.typed || self.has_prim(self.t.after_group(j));
                        if d.name.is_none() || !(ends && typed) || d.parens == 0 {
                            let after = self.t.after_group(j);
                            if self.t.is_ident(after) || self.t.is_open(after, b'{') {
                                self.bad();
                            }
                            return;
                        }
                    }
                } else if next == Some(Kind::Semi) && j < limit {
                    if !(spec.definite || ctx == FrameKind::Fields) {
                        return;
                    }
                } else if self.t.is_open(j, b'[') && j < limit && self.t.is_word(i, b"auto") {
                    // `auto [a, b] = ..`
                } else if !(ctx == FrameKind::Fields
                    && self.t.is_punct(j, b':')
                    && !self.is_scope(j))
                {
                    return;
                }
            }
            // It is a declaration.
            self.spec_block = in_block;
            self.spec_fields = ctx == FrameKind::Fields;
            spec = self.specifiers(i, limit, true, false);
            self.spec_block = false;
            self.spec_fields = false;
            if spec.bad {
                self.bad();
            }
        }
        if let Some((_, tstart)) = tmpl {
            // A class alone after `template <..>` starts at the template.
            if self.role_of(i) & ROLE == R_DEF && (self.t.is_semi(j) || j >= limit) {
                let mut at_def = self.defs.len();
                let mut tries = 0;
                while at_def > 0 && tries < 8 {
                    at_def -= 1;
                    tries += 1;
                    if self.defs[at_def].tok == i {
                        self.defs[at_def].semi = self.t.is_semi(j) && j < limit;
                        self.defs[at_def].start = tstart;
                        break;
                    }
                }
            }
        }
        let statement =
            ctx == FrameKind::File || ctx == FrameKind::Block || ctx == FrameKind::Fields;
        let doc_tok = match tmpl {
            Some((first, _)) => first,
            None => {
                if friend && i > 0 {
                    i - 1
                } else {
                    i
                }
            }
        };
        // `constexpr friend T f();`
        let mut late_friend: Option<usize> = None;
        if ctx == FrameKind::Fields && !friend {
            let mut f = i;
            while f < limit && f < i + 6 && self.class(f) == W_STORAGE {
                if self.t.is_word(f, b"friend") {
                    late_friend = Some(f);
                    break;
                }
                f += 1;
            }
        }
        let friend = friend || late_friend.is_some();
        // A friend has the comment before its `template <..>` and no other.
        let own = if !statement || (friend && tmpl.is_none() && self.friend_tmpl.is_none()) {
            None
        } else {
            match self.friend_tmpl {
                Some(first) => self.t.doc_for(self.out, first),
                None => {
                    // The comment before the declaration, else the one before
                    // its `template <..>`.
                    let near = if friend {
                        None
                    } else {
                        self.t.doc_for(self.out, i)
                    };
                    if near.is_some() {
                        near
                    } else {
                        self.t.doc_for(self.out, doc_tok)
                    }
                }
            }
        };
        self.friend_tmpl = None;
        let mut names: Vec<Declarator> = Vec::new();
        let mut k = j;
        let mut first = true;
        let mut body: Option<usize> = None;
        let mut end_tok = k;
        let mut closed = false;
        // `T() = default;`: a definition to the grammar.
        let mut preset = false;
        let mut ranged = false;
        loop {
            if k >= limit {
                end_tok = k;
                closed = in_cond;
                break;
            }
            if self.t.is_semi(k) {
                end_tok = k;
                closed = true;
                break;
            }
            let d = self.declarator(k, limit, true, false, false, 0);
            if d.end <= k {
                // Nothing that declares.
                if in_cond && self.t.is_punct(k, b':') {
                    end_tok = k;
                    closed = true;
                    break;
                }
                self.bad();
                end_tok = self.skip_to_semi(k, limit);
                closed = self.t.is_semi(end_tok);
                break;
            }
            k = d.end;
            if d.name.is_some() && !d.lost && !instance {
                names.push(d);
            }
            // What may follow a declarator: attributes and `asm(..)`.
            let mut steps = 0u32;
            while k < limit && steps < 64 {
                steps += 1;
                let class = self.class(k);
                if (class == W_ATTR || class == W_EXPR) && self.t.is_open(k + 1, b'(') {
                    k = self.t.after_group(k + 1);
                } else if class == W_EXPR && self.t.is_ident(k + 1) && self.t.is_open(k + 2, b'(') {
                    k = self.t.after_group(k + 2);
                } else if self.t.is_open(k, b'[')
                    && self.t.is_open(k + 1, b'[')
                    && self.t.adjacent(k)
                {
                    self.set_role(k, R_PLAIN);
                    k = self.t.after_group(k);
                } else {
                    break;
                }
            }
            let colon = self.t.is_punct(k, b':') && !self.is_scope(k);
            if colon && d.func && first && !in_block {
                k = self.ctor_init(k + 1, limit);
            } else if colon && ctx == FrameKind::Fields {
                k = self.skip_value(k + 1, limit);
            }
            if first
                && d.func
                && self.t.is_punct(k, b'=')
                && (self.t.is_word(k + 1, b"default") || self.t.is_word(k + 1, b"delete"))
            {
                // `T A::f() = default;` with a type is a declaration to the
                // grammar, and one of a qualified name gives nothing.
                let scoped = match d.path {
                    Some(p) => p.scoped,
                    None => false,
                };
                preset = typeless.is_some() || !scoped;
                if typeless.is_some() && ctx == FrameKind::File && tmpl.is_none() {
                    self.first_param_quirk(&d);
                }
            }
            if self.t.is_punct(k, b'=') {
                k = self.skip_value(k + 1, limit);
            } else if first
                && !d.callable
                && self.t.is_open(k, b'{')
                && k < limit
                && self.only_lines(k)
            {
                // `T name[] {` and nothing but preprocessor lines in the braces: a
                // function body to the grammar, of a function without a name.
                self.set_role(k, R_BLOCK);
                return;
            } else if self.t.is_open(k, b'{') && k < limit && !d.callable {
                // `T x{1};`
                self.set_role(k, R_INIT);
                k = self.t.after_group(k);
            }
            self.try_tok = None;
            if first && d.func && self.t.is_word(k, b"try") {
                self.try_tok = Some(k);
                k += 1;
            }
            if first && d.callable && self.t.is_open(k, b'{') && k < limit {
                let empty = self.t.mate_of(k) == k + 1 && self.t.is_semi(k + 2) && k + 2 < limit;
                if empty && typeless.is_none() {
                    // `void f() {};` declares with an empty list for a value, to
                    // the grammar.
                    self.set_role(k, R_INIT);
                    k += 2;
                } else {
                    body = Some(k);
                    break;
                }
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
            if in_cond && (k >= limit || (self.t.is_punct(k, b':') && !self.is_scope(k))) {
                // `for (T x : xs)` declares no symbol to the reference.
                ranged = k < limit;
                end_tok = k;
                closed = true;
                break;
            }
            self.bad();
            end_tok = self.skip_to_semi(k, limit);
            closed = self.t.is_semi(end_tok) && end_tok < limit;
            break;
        }
        let start = match late_friend {
            Some(f) => self.t.start(f + 1),
            None => self.t.start(i),
        };
        let fstart = match (tmpl, late_friend) {
            (Some((_, tstart)), None) => tstart,
            _ => start,
        };
        if let Some(body) = body {
            // A function definition.
            if typeless.is_some()
                && ctx == FrameKind::File
                && tmpl.is_none()
                && let Some(d) = names.first().copied()
            {
                self.first_param_quirk(&d);
            }
            self.set_role(body, R_BLOCK);
            if let Some(d) = names.first().copied() {
                self.define_function(&d, fstart, body, own);
            }
            return;
        }
        let end = if closed && self.t.is_semi(end_tok) {
            self.t.end(end_tok)
        } else if end_tok > i {
            self.t.end(end_tok - 1)
        } else {
            self.t.end(i)
        };
        if !closed {
            self.bad();
        }
        if ranged {
            return;
        }
        let in_func = self.out.in_func();
        let in_type = self.out.in_type();
        // Behind `friend` or `template <..>` the declaration is no direct member.
        let in_class = in_type
            && ctx == FrameKind::Fields
            && self.field_conds() == 0
            && !friend
            && tmpl.is_none();
        let mut doc = own;
        let mut any = false;
        let mut at_name = 0;
        while at_name < names.len() {
            let d = names[at_name];
            at_name += 1;
            let name = match d.name {
                Some(name) => name,
                None => continue,
            };
            let (scoped, special) = match d.path {
                Some(p) => (p.scoped, p.special),
                None => (false, 0),
            };
            let mut from = start;
            let kind = if spec.typedef {
                if d.prim || scoped || special != 0 {
                    continue;
                }
                let by_ref = name > 0 && self.t.is_punct(name - 1, b'&');
                if by_ref
                    || (name > 0
                        && self.t.is_open(name - 1, b'(')
                        && self.t.is_close(name + 1, b')'))
                {
                    // `typedef void (name)(int)`: the reference takes the name in
                    // parentheses as a use of the type as well.
                    self.set_role(name, R_TYPE);
                }
                SymKind::Type
            } else if d.func && preset && at_name == 1 {
                if special == 3 {
                    continue;
                }
                from = fstart;
                if in_type || scoped {
                    SymKind::Method
                } else {
                    SymKind::Function
                }
            } else if d.func {
                if in_func || scoped || special == 3 {
                    continue;
                }
                from = fstart;
                if in_class {
                    SymKind::Method
                } else {
                    SymKind::Function
                }
            } else if scoped && special == 0 && self.templated_scope(&d) && !in_func && !in_type {
                // `int S<float>::p = 5;`: a variable named `S` to the reference.
                SymKind::Var
            } else if scoped || special != 0 {
                continue;
            } else if in_class {
                SymKind::Field
            } else if !in_func && !in_type {
                SymKind::Var
            } else {
                continue;
            };
            if d.prim {
                continue;
            }
            let mut text = match d.path {
                Some(p) => self.path_name(&p),
                None => {
                    let mut text = String::new();
                    push_bytes(&mut text, self.t.text(name));
                    text
                }
            };
            if kind == SymKind::Var
                && scoped
                && let Some(p) = d.path
            {
                text = String::new();
                push_bytes(&mut text, self.t.text(p.start));
            }
            let taken = self.take_doc(doc);
            doc = None;
            any = true;
            let mut pushed = 0u32;
            if d.func
                && preset
                && at_name == 1
                && let Some(p) = d.path
            {
                let scopes = self.scope_names(&p);
                let mut at_scope = 0;
                while at_scope < scopes.len() {
                    if self
                        .out
                        .push_virtual_scope(ScopeKind::Type, self.t.text(scopes[at_scope]))
                    {
                        pushed += 1;
                    }
                    at_scope += 1;
                }
            }
            let is_preset = d.func && preset && at_name == 1;
            let id = self.out.add_sym(Decl {
                kind,
                name: text.as_bytes(),
                start: from,
                end,
                sig_start: from,
                sig_end: end,
                doc: taken,
                scope: if is_preset {
                    Some(ScopeKind::Func)
                } else {
                    None
                },
            });
            if is_preset && id.is_some() {
                pushed += 1;
            }
            // What stands in the definition belongs to it.
            let after = if closed { end_tok + 1 } else { end_tok };
            while pushed > 0 {
                self.pops.push(after);
                pushed -= 1;
            }
        }
        // In a class a nested class has the comment before its `template <..>`
        // and no other.
        if !any && doc.is_some() && (ctx != FrameKind::Fields || tmpl.is_some()) {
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

    /// `A::A(B<C> d) { .. }`: the reference has no use of `C`, the template
    /// arguments of the first parameter's type.
    fn first_param_quirk(&mut self, d: &Declarator) {
        let (p, open) = match (d.path, d.params) {
            (Some(p), Some(open)) => (p, open),
            _ => return,
        };
        if !p.scoped || p.special != 0 {
            return;
        }
        let close = self.t.mate_of(open);
        let end = self.skip_value(open + 1, close);
        let first = match self.path(open + 1, end, P_PROBE, false, false) {
            Some(first) => first,
            None => return,
        };
        if !first.targs {
            return;
        }
        let mut k = first.name_end;
        let mut top = true;
        let mut steps = 0;
        // The arguments are read as values: a lone name, and the name of each
        // template in them.
        while steps < MAX_TARGS && self.t.is_punct(k, b'<') && k < end {
            steps += 1;
            let last = match self.targs_end(k, end, 0) {
                Some(last) => last,
                None => return,
            };
            let name = k + 1;
            if !self.is_name(name) || self.role_of(name) & ROLE != R_TYPE {
                return;
            }
            if name + 1 == last && top {
                self.set_role(name, R_SKIP);
                return;
            }
            if !self.t.is_punct(name + 1, b'<') {
                return;
            }
            self.set_role(name, R_SKIP);
            top = false;
            k = name + 1;
        }
    }

    /// True when the declared name starts with a template: `S<float>::p`.
    fn templated_scope(&self, d: &Declarator) -> bool {
        match d.path {
            Some(p) => self.is_name(p.start) && self.t.is_punct(p.start + 1, b'<'),
            None => false,
        }
    }

    /// The symbol of a function with a body.
    fn define_function(
        &mut self,
        d: &Declarator,
        start: u32,
        body: usize,
        own: Option<(u32, u32)>,
    ) {
        if !d.func {
            return;
        }
        let name_tok = match d.name {
            Some(name) => name,
            None => return,
        };
        let mut scopes: Vec<usize> = Vec::new();
        let mut name = String::new();
        match d.path {
            Some(p) => {
                if p.special == 3 {
                    // `operator bool() { .. }`: the reference finds no name.
                    return;
                }
                scopes = self.scope_names(&p);
                name = self.path_name(&p);
            }
            None => push_bytes(&mut name, self.t.text(name_tok)),
        }
        let kind = if self.out.in_type() || !scopes.is_empty() {
            SymKind::Method
        } else {
            SymKind::Function
        };
        let mut after = self.t.after_group(body);
        let mut end = self.t.group_end(body);
        let mut sig_end = self.t.start(body);
        if let Some(t) = self.try_tok {
            // `void f() try { .. } catch (..) { .. }`: the handlers belong to it.
            let limit = self.limit();
            let mut handlers = 0;
            while handlers < 64
                && self.t.is_word(after, b"catch")
                && self.t.is_open(after + 1, b'(')
                && after + 1 < limit
            {
                let block = self.t.after_group(after + 1);
                if !self.t.is_open(block, b'{') || block >= limit {
                    break;
                }
                handlers += 1;
                end = self.t.group_end(block);
                after = self.t.after_group(block);
            }
            sig_end = if t + 1 == body { self.t.start(t) } else { end };
        }
        self.try_tok = None;
        let mut at_scope = 0;
        while at_scope < scopes.len() {
            if self
                .out
                .push_virtual_scope(ScopeKind::Type, self.t.text(scopes[at_scope]))
            {
                self.pops.push(after);
            }
            at_scope += 1;
        }
        let doc = self.take_doc(own);
        let id = self.out.add_sym(Decl {
            kind,
            name: name.as_bytes(),
            start,
            end,
            sig_start: start,
            sig_end,
            doc,
            scope: Some(ScopeKind::Func),
        });
        if id.is_some() {
            self.pops.push(after);
        }
    }

    fn field_conds(&self) -> u32 {
        match self.frames.last() {
            Some(frame) => frame.conds,
            None => 0,
        }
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
                Some(Kind::Punct) => {
                    let b = self.t.byte(k);
                    if b == b',' {
                        break;
                    }
                    let lambda = b == b'<' && k > 0 && self.t.is_close(k - 1, b']');
                    if b == b'<' && k > 0 && (self.is_name(k - 1) || lambda) {
                        // The commas of template arguments are not the value's.
                        if let Some(close) = self.targs_end(k, limit, if lambda { 2 } else { 0 }) {
                            k = close + 1;
                            continue;
                        }
                    }
                }
                _ => {}
            }
            k += 1;
        }
        k
    }

    fn skip_to_semi(&self, k: usize, limit: usize) -> usize {
        let from = k;
        let mut k = k;
        while k < limit {
            match self.t.kind(k) {
                Some(Kind::Open) => {
                    // The body of a lambda is no end.
                    let body =
                        k > from && (self.t.is_close(k - 1, b']') || self.t.is_close(k - 1, b')'));
                    if self.t.byte(k) == b'{' && !body {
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
        let word_types = self.word_types;
        self.spec_block = false;
        self.spec_fields = false;
        self.word_types = false;
        let mut spec = Spec {
            end: i,
            has_type: false,
            definite: false,
            type_tok: None,
            typedef: false,
            bad: false,
            scoped: false,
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
            if spec.type_tok.is_some()
                && self.t.is_word(j, b"auto")
                && self.is_name(j + 1)
                && self.t.is_open(j + 2, b'(')
                && j + 2 < limit
            {
                // `MACRO auto name(..)`
                j += 1;
                continue;
            }
            let global = self.is_scope(j) && self.is_name(j + 2) && j + 2 < limit;
            if !self.t.is_ident(j) && !global {
                break;
            }
            let mut class = if global {
                W_NONE
            } else {
                word_class(self.t.text(j))
            };
            if word_types && !spec.has_type && (class == W_LIT || class == W_EXPR) {
                spec.has_type = true;
                spec.type_tok = Some(j);
                if mark {
                    self.set_role(j, R_TYPE);
                }
                j += 1;
                continue;
            }
            if class == W_LIT || class == W_EXPR {
                class = W_STMT;
            }
            match class {
                W_CPP => {
                    let text = self.t.text(j);
                    if text == b"typename" {
                        spec.definite = true;
                        j += 1;
                    } else if text == b"decltype" && self.t.is_open(j + 1, b'(') && !spec.has_type {
                        if mark {
                            self.set_role(j + 1, R_PLAIN);
                        }
                        spec.has_type = true;
                        spec.definite = true;
                        spec.type_tok = None;
                        j = self.t.after_group(j + 1);
                        // `decltype(x)::type`
                        let mut parts = 0;
                        while parts < 16 && self.is_scope(j) && self.is_name(j + 2) && j + 2 < limit
                        {
                            parts += 1;
                            if mark {
                                let last = !self.is_scope(j + 3);
                                self.set_role(j + 2, if last { R_TYPE } else { R_SKIP });
                            }
                            j += 3;
                        }
                    } else {
                        break;
                    }
                }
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
                    if spec.has_type && global {
                        break;
                    }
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
                    match self.path(j, limit, if mark { P_TYPE } else { P_PROBE }, false, false) {
                        Some(p) => {
                            spec.has_type = true;
                            spec.type_tok = Some(p.last);
                            spec.scoped = p.scoped;
                            j = p.end;
                        }
                        None => break,
                    }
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
                || self.t.is_punct(next, b'&')
                || self.t.is_open(next, b'(')
                || self.t.is_semi(next)
                || self.t.is_punct(next, b':')
                || self.is_dots(next)
                || self.t.is_punct(next, b'~');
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

    /// `struct`, `union`, `class` or `enum` at `j`: the token after the specifier.
    /// With `mark`, sets the roles of its name, bases and body.
    fn tag(&mut self, j: usize, limit: usize, mark: bool) -> usize {
        let word = self.t.text(j);
        let is_enum = word == b"enum";
        let mut k = j + 1;
        if is_enum && (self.t.is_word(k, b"class") || self.t.is_word(k, b"struct")) {
            if mark {
                self.set_role(k, R_SKIP);
            }
            k += 1;
        }
        let mut steps = 0;
        while steps < 8 && k < limit {
            steps += 1;
            if self.class(k) == W_ATTR && self.t.is_open(k + 1, b'(') {
                k = self.t.after_group(k + 1);
            } else if self.t.is_open(k, b'[') && self.t.is_open(k + 1, b'[') && self.t.adjacent(k) {
                k = self.t.after_group(k);
            } else {
                break;
            }
        }
        let mut name: Option<Path> = None;
        if k < limit
            && let Some(p) = self.path(k, limit, P_PROBE, false, false)
        {
            name = Some(p);
            k = p.end;
        }
        let after_name = k;
        if !is_enum
            && k + 1 < limit
            && self.is_name(k)
            && !self.t.is_word(k, b"final")
            && self.t.is_open(k + 1, b'{')
            && self.has_semi(k + 1)
            && let Some(p) = name
            && !p.scoped
            && !p.targs
        {
            // `class MACRO Name { .. }`: to the grammar the definition of
            // something named `Name`, of type `class MACRO`, with a body
            // of statements.
            if mark {
                self.set_role(p.last, R_TYPE);
                self.set_role(k, R_SKIP);
                self.set_role(k + 1, R_BLOCK);
            }
            let end = self.t.after_group(k + 1);
            return if end > limit { limit } else { end };
        }
        if k < limit && self.t.is_word(k, b"final") {
            k += 1;
        }
        // The bases of a class, the underlying type of an enum.
        let mut bases = 0;
        if k < limit && self.t.is_punct(k, b':') && !self.is_scope(k) {
            let mut m = k + 1;
            let mut scanned = 0u32;
            while m < limit && scanned < 512 {
                scanned += 1;
                match self.t.kind(m) {
                    Some(Kind::Open) => {
                        let after = self.t.after_group(m);
                        if self.t.byte(m) == b'{' {
                            // `: a<b<c>{} && d>`: a value among the arguments
                            // of a base, not the body.
                            let value = after < limit
                                && (self.t.is_punct(after, b'&')
                                    || self.t.is_punct(after, b'|')
                                    || self.t.is_punct(after, b'>')
                                    || self.t.is_punct(after, b','));
                            if !value {
                                break;
                            }
                        }
                        m = after;
                    }
                    Some(Kind::Semi) | Some(Kind::Close) | Some(Kind::Tag) | None => break,
                    _ => m += 1,
                }
            }
            if m < limit && self.t.is_open(m, b'{') {
                bases = k + 1;
                k = m;
            } else if is_enum && m < limit && self.t.is_semi(m) && name.is_some() {
                // `enum class E : T;`
                if mark {
                    if let Some(p) = name {
                        self.path(p.start, limit, P_TYPE, false, false);
                    }
                    self.mark_type(k + 1, m);
                }
                return m;
            }
        }
        if k < limit && self.t.is_open(k, b'{') {
            if mark {
                self.set_role(k, if is_enum { R_ENUM } else { R_FIELDS });
                if bases > 0 {
                    if is_enum {
                        self.mark_type(bases, k);
                    } else {
                        self.bases(bases, k);
                    }
                }
                if let Some(p) = name {
                    self.path(p.start, limit, P_NAME, false, false);
                    if p.targs || p.scoped {
                        // `struct X<T *> { .. }`, `struct A::B { .. }`: the reference
                        // takes the name as a use as well.
                        self.set_role(p.last, R_TYPE);
                    }
                    self.set_role(j, R_DEF);
                    let kind = if is_enum {
                        SymKind::Enum
                    } else if word == b"class" {
                        SymKind::Class
                    } else {
                        SymKind::Struct
                    };
                    self.defs.push(Def {
                        semi: false,
                        tok: j,
                        name: p.last,
                        body: k,
                        start: self.t.start(j),
                        kind,
                    });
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
        if mark && let Some(p) = name {
            self.path(p.start, limit, P_TYPE, false, false);
        }
        after_name
    }

    /// Marks the base classes between `a` and `b`.
    fn bases(&mut self, a: usize, b: usize) {
        let mut k = a;
        let mut steps = 0u32;
        while k < b && steps < 256 {
            steps += 1;
            while k < b
                && (self.t.is_word(k, b"public")
                    || self.t.is_word(k, b"private")
                    || self.t.is_word(k, b"protected")
                    || self.t.is_word(k, b"virtual"))
            {
                k += 1;
            }
            if let Some(p) = self.path(k, b, P_TYPE, false, false) {
                k = p.end;
            }
            k = self.targ_end(k, b) + 1;
        }
    }

    /// The symbol of a struct, union, class or enum with a name and a body, whose
    /// keyword is at `j`.
    fn tag_def(&mut self, j: usize) {
        let mut found: Option<Def> = None;
        let mut at_def = self.defs.len();
        let mut tries = 0;
        while at_def > 0 && tries < 64 {
            at_def -= 1;
            tries += 1;
            if self.defs[at_def].tok == j {
                found = Some(self.defs.swap_remove(at_def));
                break;
            }
        }
        let def = match found {
            Some(def) => def,
            None => return,
        };
        let body = def.body;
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
        if def.semi && self.t.is_semi(end_tok) {
            end = self.t.end(end_tok);
        }
        let doc = self.take_doc(None);
        let id = self.out.add_sym(Decl {
            kind: def.kind,
            name: self.t.text(def.name),
            start: def.start,
            end,
            sig_start: def.start,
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
            path: None,
            binding: false,
            callable: false,
            init: false,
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
            if self.t.is_punct(j, b'*') || self.t.is_punct(j, b'&') {
                d.ptrs += 1;
                j += 1;
            } else if self.is_dots(j) {
                // A parameter pack.
                j += 3;
            } else if self.is_name(j) && self.is_scope(j + 1) && self.t.is_punct(j + 3, b'*') {
                // A pointer to a member: `T Class::*name`.
                if mark {
                    self.set_role(j, R_SKIP);
                }
                d.ptrs += 1;
                j += 4;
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
        let named = self.t.is_ident(j) || self.is_scope(j) || self.t.is_punct(j, b'~');
        if j < limit && named && !abstract_ {
            let class = self.class(j);
            if class == W_PRIM || class == W_SIZED {
                d.name = Some(j);
                d.prim = true;
                direct_name = true;
                if mark {
                    self.set_role(j, R_SKIP);
                }
                j += 1;
            } else if let Some(p) =
                self.path(j, limit, if mark { P_NAME } else { P_PROBE }, false, true)
            {
                d.name = Some(p.last);
                d.path = Some(p);
                direct_name = true;
                j = p.end;
            }
        } else if j < limit
            && !abstract_
            && depth == 0
            && self.t.is_open(j, b'[')
            && self.t.is_closed(j)
            && self.is_name(j + 1)
            && !self.t.is_open(j + 1, b'[')
        {
            // `auto [a, b]`: the reference takes the first name.
            let close = self.t.mate_of(j);
            d.name = Some(j + 1);
            d.binding = true;
            if mark {
                self.set_role(j, R_PLAIN);
                let mut m = j + 1;
                while m < close {
                    if self.t.is_ident(m) {
                        self.set_role(m, R_SKIP);
                    }
                    m += 1;
                }
            }
            j = close + 1;
        } else if j < limit && self.t.is_open(j, b'(') && self.t.is_closed(j) {
            let close = self.t.mate_of(j);
            let first = j + 1;
            let modified = self.class(first) == W_CALLMOD;
            let member =
                self.is_name(first) && self.is_scope(first + 1) && self.t.is_punct(first + 3, b'*');
            let wraps = if self.t.is_punct(first, b'*')
                || self.t.is_punct(first, b'&')
                || self.t.is_open(first, b'(')
                || modified
                || member
            {
                first < close
            } else if abstract_ || of_param {
                false
            } else {
                match self.path(first, close, P_PROBE, false, true) {
                    Some(p) => {
                        p.end == close || self.t.is_open(p.end, b'[') || self.t.is_open(p.end, b'(')
                    }
                    None => false,
                }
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
                self.lit_first = d.ptrs > 0 && depth == 0;
                let fits = self.params_ok(j, depth);
                self.lit_first = false;
                if !fits {
                    if abstract_ {
                        // An expression in parentheses, not parameters.
                        break;
                    }
                    if !self.params_typed(j) {
                        // `T x(1, y.z);`: the arguments of an initialiser.
                        if direct_name && suffixes == 0 && !d.binding {
                            if mark {
                                self.set_role(j, R_PLAIN);
                            }
                            d.init = true;
                            j = self.t.after_group(j);
                        }
                        break;
                    }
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
                    self.lit_first = d.ptrs > 0 && depth == 0;
                    self.params(j, old_style && suffixes == 1 && direct_name, depth);
                    self.lit_first = false;
                }
                func_at = suffixes;
                j = self.t.after_group(j);
                if suffixes == 1 {
                    j = self.func_suffix(j, limit, mark, depth, depth == 0 && !abstract_);
                }
            } else if self.t.is_open(j, b'[') && self.t.is_open(j + 1, b'[') && self.t.adjacent(j) {
                // `[[attribute]]`
                if mark {
                    self.set_role(j, R_PLAIN);
                }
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
        d.callable = func_at > 0;
        if func_at > 1 {
            d.lost = true;
        } else if func_at == 1 && first_is_func {
            if direct_name {
                d.func = true;
            } else if let Some(got) = inner {
                d.name = got.name;
                d.path = got.path;
                d.func = got.func;
                d.prim = got.prim;
                d.lost = d.lost || got.lost;
            }
        } else if let Some(got) = inner {
            d.name = got.name;
            d.path = got.path;
            d.func = got.func;
            d.callable = d.callable || got.callable;
            d.prim = got.prim;
            d.lost = d.lost || got.lost;
            if d.params.is_none() {
                d.params = got.params;
            }
        }
        d.end = j;
        d
    }

    /// What may follow the parameters of a function: `const`, `noexcept`, `&`,
    /// `override`, `-> type`. Gives the first token after it.
    fn func_suffix(
        &mut self,
        j: usize,
        limit: usize,
        mark: bool,
        depth: u32,
        arrow: bool,
    ) -> usize {
        let mut j = j;
        let mut steps = 0u32;
        while j < limit && steps < 16 {
            steps += 1;
            if self.t.is_word(j, b"noexcept") || self.t.is_word(j, b"throw") {
                if self.t.is_open(j + 1, b'(') {
                    if mark {
                        self.set_role(j + 1, R_PLAIN);
                    }
                    j = self.t.after_group(j + 1);
                } else {
                    j += 1;
                }
            } else if self.t.is_word(j, b"const")
                || self.t.is_word(j, b"volatile")
                || self.t.is_word(j, b"override")
                || self.t.is_word(j, b"final")
                || self.t.is_word(j, b"mutable")
                || self.t.is_word(j, b"constexpr")
            {
                if mark && self.class(j) == W_NONE {
                    self.set_role(j, R_SKIP);
                }
                j += 1;
            } else if self.t.is_punct(j, b'&') {
                j += 1;
            } else if self.class(j) == W_ATTR && self.t.is_open(j + 1, b'(') {
                j = self.t.after_group(j + 1);
            } else if self.t.is_open(j, b'[') && self.t.is_open(j + 1, b'[') && self.t.adjacent(j) {
                if mark {
                    self.set_role(j, R_PLAIN);
                }
                j = self.t.after_group(j);
            } else if arrow && self.is_arrow(j) {
                // The return type, written after.
                let spec = self.specifiers(j + 2, limit, mark, true);
                let mut e = spec.end;
                if spec.has_type && e < limit {
                    let d = self.declarator(e, limit, mark, true, false, depth + 1);
                    if d.end > e {
                        e = d.end;
                    }
                }
                if e <= j + 2 {
                    break;
                }
                j = e;
            } else if self.t.is_word(j, b"requires") {
                if mark {
                    self.set_role(j, R_SKIP);
                }
                let e = self.constraint(j + 1, limit, mark);
                if e <= j {
                    break;
                }
                j = e;
            } else {
                break;
            }
        }
        if j > limit { limit } else { j }
    }

    /// The `=` of a default value in the parameter `a..b`, or `b`.
    fn default_at(&self, a: usize, b: usize) -> usize {
        let mut k = a;
        while k < b {
            match self.t.kind(k) {
                Some(Kind::Open) => {
                    k = self.t.after_group(k);
                    continue;
                }
                Some(Kind::Punct) if self.t.byte(k) == b'=' => {
                    // `==`, `<=`, `>=` and `!=` assign nothing.
                    let before = k > a
                        && self.t.adjacent(k - 1)
                        && (self.t.is_punct(k - 1, b'!')
                            || self.t.is_punct(k - 1, b'<')
                            || self.t.is_punct(k - 1, b'>'));
                    if self.t.adjacent(k) && self.t.is_punct(k + 1, b'=') {
                        k += 2;
                        continue;
                    }
                    if !before {
                        return k;
                    }
                }
                _ => {}
            }
            k += 1;
        }
        b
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
        let lit_first = self.lit_first;
        self.lit_first = false;
        let close = self.t.mate_of(open);
        let mut a = open + 1;
        while a < close {
            // The end of this parameter.
            let mut b = self.skip_value(a, close);
            if b > close {
                b = close;
            }
            if old_style {
                if self.is_name(a) {
                    self.set_role(a, R_SKIP);
                }
            } else if b > a {
                let value = self.default_at(a, b);
                self.word_types = a > open + 1 || depth > 0 || lit_first;
                let spec = self.specifiers(a, value, true, false);
                let mut end = spec.end;
                if spec.has_type && spec.end < value {
                    self.of_param = true;
                    let d = self.declarator(spec.end, value, true, false, false, depth + 1);
                    self.of_param = false;
                    end = d.end;
                }
                let mut attrs = 0;
                while attrs < 8
                    && end < value
                    && self.t.is_word(end, b"__attribute__")
                    && self.t.is_open(end + 1, b'(')
                {
                    attrs += 1;
                    end = self.t.after_group(end + 1);
                }
                let variadic = self.t.is_punct(a, b'.');
                if !variadic && (spec.bad || !spec.has_type || end != value) {
                    // `int flag UNUSED`, `__unused char *tty`: errors to the
                    // grammar.
                    self.bad();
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
        if self.params_memo.is_empty() {
            let slots = self.t.n() + 1;
            let mut made = 0;
            while made < slots {
                self.params_memo.push(0);
                made += 1;
            }
        }
        match self.params_memo.get(open) {
            Some(1) => return true,
            Some(2) => return false,
            _ => {}
        }
        let ok = self.params_ok_in(open, depth);
        if let Some(slot) = self.params_memo.get_mut(open) {
            *slot = if ok { 1 } else { 2 };
        }
        ok
    }

    fn params_ok_in(&mut self, open: usize, depth: u32) -> bool {
        let lit_first = self.lit_first;
        self.lit_first = false;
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
            } else if b == a + 3 && self.is_dots(a) {
                // `...`
            } else {
                let value = self.default_at(a, b);
                self.word_types = a > open + 1 || depth > 0 || lit_first;
                let spec = self.specifiers(a, value, false, false);
                if !spec.has_type {
                    ok = false;
                } else if spec.end < value
                    && self.t.is_open(spec.end, b'(')
                    && !spec.definite
                    && self.out.in_func()
                    && !self.params_ok(spec.end, depth + 1)
                {
                    // `a(*b)`, `a(&b)`: a call.
                    ok = false;
                } else if spec.end < value {
                    self.of_param = true;
                    let d = self.declarator(spec.end, value, false, false, false, depth + 1);
                    self.of_param = false;
                    if d.end != value {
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
            let first = self.class(cur + 1);
            if (first == W_PRIM || first == W_SIZED)
                && self.t.is_open(cur + 2, b'(')
                && self.t.after_group(cur + 2) == close
            {
                // `(int(a))`: a value in parentheses.
                break;
            }
            let class = self.type_class(cur + 1, close);
            if class == 0 {
                break;
            }
            chain.push(cur);
            // `(a::b)(c)` casts to the grammar, `(a)(c)` calls.
            let scoped =
                self.is_scope(cur + 1) || (self.t.is_ident(cur + 1) && self.is_scope(cur + 2));
            // `(a::b)()` and `(a::b)(c)(d)` call.
            let callish = self.t.is_open(close + 1, b'(')
                && (self.t.is_close(close + 2, b')')
                    || self.t.is_open(self.t.after_group(close + 1), b'('));
            let named = self.t.is_ident(close - 1) || self.t.is_punct(close - 1, b'>');
            if callish && named && (scoped || self.t.is_punct(cur + 2, b'<')) {
                break;
            }
            let unary = self.t.is_punct(close + 1, b'&') && !self.t.is_pair(close + 1, b'&', b'&');
            if class == 2 || (scoped && (self.t.is_open(close + 1, b'(') || unary)) {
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
                R_INIT => FrameKind::Init,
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
                    // In arguments a list of values; a lambda's body was marked.
                    // A list of values, but for `MACRO(a) { .. }` between statements.
                    let after_call = i > 0 && self.t.is_close(i - 1, b')');
                    // `MACRO({ T x; })`: statements, as a `;` ends one.
                    let argument = in_args && (after_paren || after_comma) && self.has_semi(i);
                    if (statements && !value && after_call) || argument {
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
            let indexes = i > 0
                && (self.t.is_ident(i - 1) || self.t.kind(i - 1) == Some(Kind::Close))
                && self.class(i - 1) != W_STMT;
            if self.t.is_open(i + 1, b'[') && self.t.adjacent(i) && (!indexes || role != R_NONE) {
                self.attribute(i);
            } else if role == R_NONE {
                self.lambda(i);
            }
            self.push(FrameKind::Group, i, false);
            return;
        }
        if role != R_NONE {
            self.push(FrameKind::Group, i, role == R_ARGS);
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
                    } else if class == W_STMT
                        || self.t.text(p) == b"__extension__"
                        || self.t.text(p) == b"delete"
                    {
                        self.cast(i);
                    }
                }
                Some(Kind::Close) => {
                    // After a cast another cast may stand: `(int)(T)x`.
                    let before = match self.t.mate.get(p) {
                        Some(m) => *m as usize,
                        None => self.t.n(),
                    };
                    let deletes = self.t.is_close(p, b']')
                        && p >= 2
                        && self.t.is_open(p - 1, b'[')
                        && self.t.is_word(p - 2, b"delete");
                    if (self.t.is_close(p, b')') && self.role_of(before) & ROLE == R_CAST)
                        || deletes
                    {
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

    /// `[` at `i` where an operand may stand opens a lambda: marks its parameters,
    /// its return type and its body.
    fn lambda(&mut self, i: usize) {
        if !self.t.is_closed(i) {
            return;
        }
        if i > 0 {
            let operand = match self.t.kind(i - 1) {
                Some(Kind::Ident) => {
                    let class = self.class(i - 1);
                    class != W_STMT && class != W_CPP
                }
                Some(Kind::Close) | Some(Kind::Num) | Some(Kind::Str) | Some(Kind::Char) => true,
                _ => false,
            };
            if operand {
                return;
            }
        }
        let limit = self.limit();
        let mut k = self.t.after_group(i);
        if self.t.is_punct(k, b'<') {
            // `[]<typename T>(T x) { .. }`
            match self.targs_end(k, limit, 2) {
                Some(close) => {
                    self.tparams(k, close);
                    k = close + 1;
                }
                None => return,
            }
        }
        if self.t.is_open(k, b'{') {
            self.set_role(k, R_BLOCK);
            return;
        }
        if !self.t.is_open(k, b'(') || !self.t.is_closed(k) {
            return;
        }
        let after = self.func_suffix(self.t.after_group(k), limit, false, 0, true);
        if !self.t.is_open(after, b'{') || after >= limit {
            return;
        }
        self.params(k, false, 0);
        self.func_suffix(self.t.after_group(k), limit, true, 0, true);
        self.set_role(after, R_BLOCK);
    }

    /// What the grammar takes as an error at the end of a call's arguments (`i` is
    /// a comma in them or their closer): an argument that ends in an operator, as
    /// a type does (`va_arg(ap, char *)`), or that starts like a declaration.
    fn check_argument(&mut self, i: usize) {
        if i == 0 {
            return;
        }
        let p = i - 1;
        if i < self.targs_until {
            // A comma between template arguments.
            return;
        }
        if self.t.kind(p) == Some(Kind::Punct)
            && !self.t.is_punct(p, b'>')
            && !self.t.is_punct(p, b'.')
        {
            let b = self.t.byte(p);
            let doubled = (b == b'+' || b == b'-')
                && p > 0
                && self.t.is_punct(p - 1, b)
                && self.t.adjacent(p - 1);
            if !doubled {
                self.bad();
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
                    self.bad();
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
                self.bad();
            }
        }
        if popped == Some(FrameKind::Block) || popped == Some(FrameKind::File) {
            let (kind, _) = self.top();
            if kind == FrameKind::File || kind == FrameKind::Block || kind == FrameKind::Fields {
                self.set_start(true);
            }
        }
    }

    /// A call whose name is the token `p`, before `(`: the fallback for a name that
    /// was not read as a path.
    fn call(&mut self, p: usize) {
        self.out.add_ref(
            RefKind::Call,
            self.t.text(p),
            self.t.start(p),
            self.t.end(p),
        );
        self.client_url(self.t.text(p), p + 1);
    }

    /// A name at `i` in an expression: a call when `(` follows, a type when `{`
    /// follows, and the template arguments it has.
    fn expr_path(&mut self, i: usize) {
        // `a.template name<T>()`: the reference names the call as it is written.
        let keyword = i >= 2
            && self.t.is_word(i - 1, b"template")
            && (self.t.is_punct(i - 2, b'.') || (i >= 3 && self.is_arrow(i - 3)));
        // `p->~Name()`
        let destroys = i >= 2
            && self.t.is_punct(i - 1, b'~')
            && (self.t.is_punct(i - 2, b'.') || (i >= 3 && self.is_arrow(i - 3)));
        let base = if keyword || destroys { i - 1 } else { i };
        let dot = base >= 1 && self.t.is_punct(base - 1, b'.');
        let arrow = base >= 2 && self.is_arrow(base - 2);
        let member = dot || arrow;
        let mut start_tok = i;
        if !member && i >= 2 && self.is_scope(i - 2) {
            // `::name`: the name of the whole.
            let before = if i >= 3 { self.t.kind(i - 3) } else { None };
            let named = before == Some(Kind::Ident)
                && (self.class(i - 3) == W_NONE || self.class(i - 3) == W_PRIM);
            if named || (i >= 3 && self.t.is_punct(i - 3, b'>')) {
                return;
            }
            start_tok = i - 2;
        }
        let limit = self.limit();
        let p = match self.path(i, limit, P_PROBE, true, false) {
            Some(p) => p,
            None => return,
        };
        if self.is_scope(p.end) && self.t.is_word(p.end + 2, b"operator") {
            // `a<b>::operator[](c)`: the types in the name.
            if let Some(q) = self.path(i, limit, P_PROBE, true, true)
                && q.special == 2
            {
                self.path(i, limit, P_NAME, true, true);
                self.own_type(i);
                if self.t.is_open(q.end, b'(') {
                    self.set_role(q.end, R_PLAIN);
                }
                return;
            }
        }
        if p.targs && p.end > self.targs_until {
            self.targs_until = p.end;
        }
        if member
            && !keyword
            && p.end == i + 4
            && self.t.is_punct(i + 1, b'<')
            && self.t.kind(i + 2) == Some(Kind::Num)
            && self.t.is_open(p.end, b'(')
        {
            // `x = a.b<0>(c);` compares, to the grammar; `a.b<0>()` and
            // `s << a.b<0>(c) << t` call.
            let close = self.t.mate_of(p.end);
            let after = close + 1;
            let ends = self.t.is_semi(after)
                || self.t.kind(after) == Some(Kind::Close)
                || self.t.is_punct(after, b',');
            if close > p.end + 1 && ends {
                return;
            }
        }
        if !member
            && !p.targs
            && !p.scoped
            && i > 0
            && self.t.is_open(i - 1, b'(')
            && self.role_of(i - 1) & ROLE == R_ARGS
            && self.less_scope(i)
        {
            return;
        }
        let after = p.end;
        if after < limit && self.t.is_open(after, b'(') {
            self.path(i, limit, P_NAME, true, false);
            self.own_type(i);
            self.set_role(after, R_ARGS);
            let mut text = self.path_text(&p);
            let end = self.t.end(after - 1);
            if keyword {
                text = String::new();
                push_bytes(&mut text, self.out.text(self.t.start(base), end));
            }
            if destroys {
                text.insert(0, '~');
            }
            if p.dependent && !keyword {
                return;
            }
            if !member {
                // `"text" NAME (x)`: the name is part of a string to the grammar.
                if i >= 1 && self.t.kind(i - 1) == Some(Kind::Str) && !p.scoped {
                    return;
                }
                self.out
                    .add_ref(RefKind::Call, text.as_bytes(), self.t.start(start_tok), end);
                self.client_url(text.as_bytes(), after);
                return;
            }
            let op = if arrow { base - 2 } else { base - 1 };
            let mut whole = false;
            if op >= 1 {
                let q = op - 1;
                // `"text"_suffix.name()`: the suffix is part of the literal.
                let suffix = q >= 1
                    && self.t.adjacent(q - 1)
                    && (self.t.kind(q - 1) == Some(Kind::Str)
                        || self.t.kind(q - 1) == Some(Kind::Char));
                let named = self.t.is_ident(q)
                    && !suffix
                    && (word_class(self.t.text(q)) == W_NONE || self.t.text(q) == b"this");
                if named {
                    let chained = (q >= 1 && self.t.is_punct(q - 1, b'.'))
                        || (q >= 2 && self.is_arrow(q - 2))
                        || (q >= 2 && self.is_scope(q - 2));
                    whole = !chained;
                }
            }
            let mut name = String::new();
            if whole {
                push_bytes(&mut name, self.t.text(op - 1));
                name.push_str(if arrow { "->" } else { "." });
                name.push_str(&text);
                self.out
                    .add_ref(RefKind::Call, name.as_bytes(), self.t.start(op - 1), end);
            } else {
                name.push('.');
                name.push_str(&text);
                self.out
                    .add_ref(RefKind::Call, name.as_bytes(), self.t.start(base), end);
            }
            self.client_url(name.as_bytes(), after);
            return;
        }
        if after < limit
            && self.t.is_open(after, b'{')
            && !member
            && self.role_of(after) & ROLE == R_NONE
        {
            // `Name{1, 2}`: a value of the type.
            self.path(i, limit, P_TYPE, true, false);
            self.set_role(after, R_INIT);
            self.own_type(i);
            return;
        }
        if p.scoped || p.targs {
            self.path(i, limit, P_NAME, true, false);
            self.own_type(i);
        }
    }

    /// `requires (T x) { .. }` at `i`: its parameters and what it asks for.
    fn requires_expr(&mut self, i: usize) -> usize {
        let mut k = i + 1;
        if self.t.is_open(k, b'(') && self.t.is_closed(k) {
            if self.t.is_open(self.t.after_group(k), b'{') {
                self.params(k, false, 0);
            } else {
                self.set_role(k, R_PLAIN);
            }
            k = self.t.after_group(k);
        }
        if !self.t.is_open(k, b'{') || !self.t.is_closed(k) {
            return k;
        }
        self.set_role(k, R_BLOCK);
        let close = self.t.mate_of(k);
        // `{ x } -> T;`: a value in braces, and the type it is to have.
        let mut m = k + 1;
        let mut steps = 0u32;
        while m < close && steps < 1024 {
            steps += 1;
            if self.t.is_open(m, b'{') {
                self.set_role(m, R_INIT);
                let mut after = self.t.after_group(m);
                if self.t.is_word(after, b"noexcept") {
                    after += 1;
                }
                if self.is_arrow(after) {
                    let end = self.skip_to_semi(after + 2, close);
                    self.mark_type(after + 2, end);
                    m = end;
                } else {
                    m = after;
                }
            } else if self.t.kind(m) == Some(Kind::Open) {
                m = self.t.after_group(m);
            } else {
                m += 1;
            }
        }
        close + 1
    }

    /// Marks what a `requires` clause asks from `k`: names of concepts with their
    /// arguments, joined by `&&` and `||`. Returns where it ends.
    fn constraint(&mut self, k: usize, limit: usize, mark: bool) -> usize {
        let mut k = k;
        let mut steps = 0u32;
        while k < limit && steps < 64 {
            steps += 1;
            while k < limit && self.t.is_punct(k, b'!') {
                k += 1;
            }
            if self.t.is_open(k, b'(') {
                if mark {
                    self.set_role(k, R_PLAIN);
                }
                k = self.t.after_group(k);
            } else if self.t.is_word(k, b"requires") {
                if mark {
                    self.set_role(k, R_SKIP);
                    k = self.requires_expr(k);
                } else {
                    k += 1;
                    if self.t.is_open(k, b'(') {
                        k = self.t.after_group(k);
                    }
                    if self.t.is_open(k, b'{') {
                        k = self.t.after_group(k);
                    }
                }
            } else if self.class(k) == W_LIT || self.t.kind(k) == Some(Kind::Num) {
                k += 1;
            } else {
                match self.path(k, limit, if mark { P_TYPE } else { P_PROBE }, false, false) {
                    Some(p) => k = p.end,
                    None => break,
                }
            }
            if self.t.is_pair(k, b'&', b'&') || self.t.is_pair(k, b'|', b'|') {
                k += 2;
            } else {
                break;
            }
        }
        if k > limit { limit } else { k }
    }

    /// `g(e < a * b<T>::c)`: where the name `e` starts the first argument of a
    /// call, the grammar reads `e<a * b<T>` as a template and `::c` as its
    /// member. True when that reading was taken and recorded.
    fn less_scope(&mut self, i: usize) -> bool {
        let open = i + 1;
        if !self.t.is_punct(open, b'<')
            || self.t.is_punct(open + 1, b'<')
            || self.t.is_punct(open + 1, b'=')
        {
            return false;
        }
        let limit = self.limit();
        // The last `>` before `::name`, in this argument.
        let mut closer = 0;
        let mut k = open + 1;
        let mut steps = 0u32;
        while k < limit && steps < 512 {
            steps += 1;
            match self.t.kind(k) {
                Some(Kind::Open) => {
                    k = self.t.after_group(k);
                    continue;
                }
                Some(Kind::Close) | Some(Kind::Semi) | Some(Kind::Tag) | None => break,
                Some(Kind::Punct) => {
                    let b = self.t.byte(k);
                    if b == b','
                        || b == b'?'
                        || b == b'|'
                        || b == b'='
                        || self.t.is_pair(k, b'&', b'&')
                    {
                        break;
                    }
                    let scope = self.is_scope(k + 1) && self.is_name(k + 3);
                    if b == b'>' && (scope || self.t.is_open(k + 1, b'(')) && !self.is_arrow(k - 1)
                    {
                        closer = k;
                    }
                }
                _ => {}
            }
            k += 1;
        }
        if closer == 0 {
            return false;
        }
        // The template that `>` would close when read alone, and its arguments,
        // are values in this reading.
        let mut depth = 0u32;
        let mut m = closer - 1;
        let mut inner = 0;
        while m > open {
            if self.t.is_punct(m, b'>') {
                depth += 1;
            } else if self.t.is_punct(m, b'<') {
                if depth == 0 {
                    inner = m;
                    break;
                }
                depth -= 1;
            }
            m -= 1;
        }
        if inner == 0 {
            return false;
        }
        let mut arg = inner + 1;
        while arg < closer {
            let class = self.class(arg);
            if class == W_PRIM || class == W_SIZED || class == W_QUAL || class == W_TAG {
                // `b<int>`: no value can be read there.
                return false;
            }
            arg += 1;
        }
        let mut head = inner;
        while head > open + 1
            && (self.t.is_ident(head - 1) || self.is_scope(head - 2) || self.is_scope(head - 1))
        {
            head -= 1;
        }
        let mut q = head;
        while q < closer {
            if self.t.is_ident(q) && self.role_of(q) & ROLE == R_NONE {
                self.set_role(q, R_SKIP);
            }
            q += 1;
        }
        if self.t.is_open(closer + 1, b'(') {
            // `g(e < b<T>(1))`: a call of the template `e`.
            self.out.add_ref(
                RefKind::Call,
                self.t.text(i),
                self.t.start(i),
                self.t.end(closer),
            );
            self.set_role(closer + 1, R_ARGS);
            return true;
        }
        self.out.add_ref(
            RefKind::Type,
            self.t.text(i),
            self.t.start(i),
            self.t.end(i),
        );
        let mut name = String::new();
        push_bytes(&mut name, self.t.text(i));
        let mut last = closer;
        let mut n = closer + 1;
        let mut parts = 0;
        while parts < 16 && self.is_scope(n) && self.is_name(n + 2) && n + 2 < limit {
            parts += 1;
            self.set_role(n + 2, R_SKIP);
            name.push_str("::");
            push_bytes(&mut name, self.t.text(n + 2));
            last = n + 2;
            n += 3;
        }
        if self.t.is_open(n, b'(') && n < limit {
            self.out.add_ref(
                RefKind::Call,
                name.as_bytes(),
                self.t.start(i),
                self.t.end(last),
            );
            self.set_role(n, R_ARGS);
        }
        true
    }

    /// The name at `i` was just marked, after the loop met it: its reference.
    fn own_type(&mut self, i: usize) {
        if self.role_of(i) & ROLE == R_TYPE {
            self.out.add_ref(
                RefKind::Type,
                self.t.text(i),
                self.t.start(i),
                self.t.end(i),
            );
        }
    }

    /// `new` at `i`: the type it makes is recorded as a call of its constructor.
    fn new_expr(&mut self, i: usize) {
        let limit = self.limit();
        let mut k = i + 1;
        if self.t.is_open(k, b'(') && self.t.is_closed(k) {
            // `new (place) T`, or `new (T)`.
            let after = self.t.after_group(k);
            if self.t.is_ident(after) || self.is_scope(after) {
                self.set_role(k, R_PLAIN);
                k = after;
            } else {
                return;
            }
        }
        let mut steps = 0;
        while steps < 4 && k < limit && self.class(k) == W_QUAL {
            k += 1;
            steps += 1;
        }
        let p = match self.path(k, limit, P_PROBE, false, false) {
            Some(p) => p,
            None => return,
        };
        let text = self.path_text(&p);
        self.out.add_ref(
            RefKind::Call,
            text.as_bytes(),
            self.t.start(k),
            self.t.end(p.end - 1),
        );
        if p.scoped || p.targs {
            self.path(k, limit, P_TYPE, false, false);
        } else {
            self.set_role(p.last, R_SKIP);
        }
        if self.t.is_open(p.end, b'(') {
            self.set_role(p.end, R_PLAIN);
        } else if self.t.is_open(p.end, b'{') {
            self.set_role(p.end, R_INIT);
        }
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
        if class == W_NONE {
            self.expr_path(i);
            return;
        }
        if class == W_SIZED && self.t.is_open(i + 1, b'(') {
            // `short()`, `unsigned(x)`: calls to the reference.
            self.call(i);
            self.set_role(i + 1, R_ARGS);
            return;
        }
        if class == W_SIZED && self.t.is_open(i + 1, b'{') && self.role_of(i + 1) & ROLE == R_NONE {
            // `unsigned{x}`: a type by that name, to the reference.
            self.out
                .add_ref(RefKind::Type, text, self.t.start(i), self.t.end(i));
            self.set_role(i + 1, R_INIT);
            return;
        }
        if class == W_CPP {
            match text {
                b"new" => self.new_expr(i),
                b"decltype" | b"noexcept" | b"requires" => {
                    if text == b"requires" {
                        self.requires_expr(i);
                        return;
                    }
                    if self.t.is_open(i + 1, b'(') {
                        self.set_role(i + 1, R_PLAIN);
                        if text == b"decltype" {
                            // `decltype(x)::name(a)`: a call named as written.
                            let limit = self.limit();
                            let mut k = self.t.after_group(i + 1);
                            let mut parts = 0;
                            while parts < 16
                                && self.is_scope(k)
                                && self.is_name(k + 2)
                                && k + 2 < limit
                            {
                                parts += 1;
                                k += 3;
                            }
                            if parts > 0 && self.t.is_open(k, b'(') {
                                let mut m = self.t.after_group(i + 1);
                                while m < k {
                                    if self.t.is_ident(m) {
                                        self.set_role(m, R_SKIP);
                                    }
                                    m += 1;
                                }
                                let mut name = String::new();
                                push_compact(
                                    &mut name,
                                    self.out.text(self.t.start(i), self.t.end(k - 1)),
                                );
                                self.out.add_ref(
                                    RefKind::Call,
                                    name.as_bytes(),
                                    self.t.start(i),
                                    self.t.end(k - 1),
                                );
                                self.set_role(k, R_ARGS);
                            }
                        }
                        // `noexcept(x)` as a value is a call to the reference.
                        let value = i > 0
                            && (self.t.kind(i - 1) == Some(Kind::Punct)
                                || self.t.kind(i - 1) == Some(Kind::Open)
                                || self.t.is_word(i - 1, b"return"));
                        if text == b"noexcept" && value {
                            self.out
                                .add_ref(RefKind::Call, text, self.t.start(i), self.t.end(i));
                        }
                    }
                }
                b"operator" => {
                    // `a.operator==(b)`, `&T::operator()`.
                    let limit = self.limit();
                    let (end, _) = self.operator_end(i, limit);
                    let mut m = i + 1;
                    while m < end {
                        self.set_role(m, R_SKIP);
                        m += 1;
                    }
                    if self.t.is_open(end, b'(') {
                        self.set_role(end, R_PLAIN);
                        let member = i > 0
                            && (self.t.is_punct(i - 1, b'.')
                                || self.t.is_punct(i - 1, b'>')
                                || self.t.is_punct(i - 1, b':'));
                        if end == i + 3 && self.t.is_open(i + 1, b'(') && !member {
                            // `operator()(a)` in a member: a call of `operator`.
                            self.out
                                .add_ref(RefKind::Call, text, self.t.start(i), self.t.end(i));
                        }
                    }
                }
                _ => {}
            }
            return;
        }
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
                // `sizeof(a::b)` measures a type to the grammar, `sizeof(a)` a value.
                let global = self.is_scope(open + 1);
                let scoped = class == 1
                    && (global || (self.is_name(open + 1) && self.is_scope(open + 2)))
                    && !self.t.is_punct(close - 1, b'>');
                let is_type = class == 2
                    || scoped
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
            self.bad();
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
            self.bad();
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
