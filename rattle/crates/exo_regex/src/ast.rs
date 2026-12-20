//! The syntax tree of a pattern: what was written, before flags are applied.
//!
//! The tree mirrors the syntax of the `regex` crate one construct to one node. It is
//! public so that a caller can read a pattern without matching with it (the search
//! planner derives the trigrams a match must contain). [`crate::lower`] gives the same
//! pattern with flags, case folding and classes resolved.
//!
//! A tree from [`crate::parse`] is never nested deeper than the parser's limit, so
//! walking it by recursion is safe.

/// A range of byte offsets of the pattern.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Span {
    pub start: usize,
    pub end: usize,
}

/// One node of a pattern.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Ast {
    /// Nothing: an empty pattern, group or alternation branch.
    Empty,
    /// A flag setting without a group, as `(?i)`. It holds to the end of the group it
    /// is written in.
    Flags(Vec<FlagItem>),
    /// One character.
    Literal(Literal),
    /// `.`
    Dot(Span),
    /// `^`, `$`, `\b` and the like.
    Assertion(AssertionKind),
    /// `\d`, `\s`, `\w` or a negation.
    ClassPerl(ClassPerl),
    /// `\p{..}` or `\P{..}`.
    ClassUnicode(ClassUnicode),
    /// `[..]`
    ClassBracketed(ClassBracketed),
    /// An item with a repetition operator.
    Repetition(Repetition),
    /// `(..)`
    Group(Group),
    /// Two or more branches separated by `|`.
    Alternation(Vec<Ast>),
    /// Two or more items in sequence.
    Concat(Vec<Ast>),
}

/// How a literal character was written.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LiteralKind {
    /// As itself.
    Verbatim,
    /// Escaped punctuation, as `\.`.
    Escaped,
    /// `\a`, `\f`, `\t`, `\n`, `\r` or `\v`.
    Special,
    /// `\x` with exactly two digits. Where `(?-u)` holds this names a byte.
    HexByte,
    /// Any other hexadecimal escape.
    Hex,
}

/// One literal character.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Literal {
    pub span: Span,
    pub kind: LiteralKind,
    pub c: char,
}

/// A zero-width assertion as written.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum AssertionKind {
    /// `^`
    StartLine,
    /// `$`
    EndLine,
    /// `\A`
    StartText,
    /// `\z`
    EndText,
    /// `\b`
    WordBoundary,
    /// `\B`
    NotWordBoundary,
    /// `\b{start}` or `\<`
    WordStart,
    /// `\b{end}` or `\>`
    WordEnd,
    /// `\b{start-half}`
    WordStartHalf,
    /// `\b{end-half}`
    WordEndHalf,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ClassPerlKind {
    Digit,
    Space,
    Word,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ClassPerl {
    pub span: Span,
    pub kind: ClassPerlKind,
    pub negated: bool,
}

/// What stands after `\p`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ClassUnicodeKind {
    /// `\pL`
    OneLetter(char),
    /// `\p{Greek}`
    Named(String),
    /// `\p{sc=Greek}`, `\p{sc:Greek}` or, with `not_equal`, `\p{sc!=Greek}`.
    NamedValue {
        name: String,
        value: String,
        not_equal: bool,
    },
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ClassUnicode {
    pub span: Span,
    /// Written with `\P`.
    pub negated: bool,
    pub kind: ClassUnicodeKind,
}

impl ClassUnicode {
    /// Whether the class is the complement of the property: `\P{..}` or `!=`, not both.
    pub fn is_negated(&self) -> bool {
        match &self.kind {
            ClassUnicodeKind::NamedValue { not_equal, .. } => self.negated != *not_equal,
            _ => self.negated,
        }
    }
}

/// The POSIX classes, as `[:alpha:]` inside a bracketed class.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ClassAsciiKind {
    Alnum,
    Alpha,
    Ascii,
    Blank,
    Cntrl,
    Digit,
    Graph,
    Lower,
    Print,
    Punct,
    Space,
    Upper,
    Word,
    Xdigit,
}

impl ClassAsciiKind {
    pub fn from_name(name: &str) -> Option<ClassAsciiKind> {
        let kind = match name {
            "alnum" => ClassAsciiKind::Alnum,
            "alpha" => ClassAsciiKind::Alpha,
            "ascii" => ClassAsciiKind::Ascii,
            "blank" => ClassAsciiKind::Blank,
            "cntrl" => ClassAsciiKind::Cntrl,
            "digit" => ClassAsciiKind::Digit,
            "graph" => ClassAsciiKind::Graph,
            "lower" => ClassAsciiKind::Lower,
            "print" => ClassAsciiKind::Print,
            "punct" => ClassAsciiKind::Punct,
            "space" => ClassAsciiKind::Space,
            "upper" => ClassAsciiKind::Upper,
            "word" => ClassAsciiKind::Word,
            "xdigit" => ClassAsciiKind::Xdigit,
            _ => return None,
        };
        Some(kind)
    }

    /// The members, as inclusive ranges of ASCII.
    pub fn ranges(self) -> &'static [(u32, u32)] {
        match self {
            ClassAsciiKind::Alnum => &[(0x30, 0x39), (0x41, 0x5A), (0x61, 0x7A)],
            ClassAsciiKind::Alpha => &[(0x41, 0x5A), (0x61, 0x7A)],
            ClassAsciiKind::Ascii => &[(0x00, 0x7F)],
            ClassAsciiKind::Blank => &[(0x09, 0x09), (0x20, 0x20)],
            ClassAsciiKind::Cntrl => &[(0x00, 0x1F), (0x7F, 0x7F)],
            ClassAsciiKind::Digit => &[(0x30, 0x39)],
            ClassAsciiKind::Graph => &[(0x21, 0x7E)],
            ClassAsciiKind::Lower => &[(0x61, 0x7A)],
            ClassAsciiKind::Print => &[(0x20, 0x7E)],
            ClassAsciiKind::Punct => &[(0x21, 0x2F), (0x3A, 0x40), (0x5B, 0x60), (0x7B, 0x7E)],
            ClassAsciiKind::Space => &[(0x09, 0x0D), (0x20, 0x20)],
            ClassAsciiKind::Upper => &[(0x41, 0x5A)],
            ClassAsciiKind::Word => &[(0x30, 0x39), (0x41, 0x5A), (0x5F, 0x5F), (0x61, 0x7A)],
            ClassAsciiKind::Xdigit => &[(0x30, 0x39), (0x41, 0x46), (0x61, 0x66)],
        }
    }
}

/// `[..]`: the set, and whether it is written with a leading `^`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ClassBracketed {
    pub span: Span,
    pub negated: bool,
    pub set: ClassSetNode,
}

/// The content of a bracketed class: items, or two sets joined by an operator.
/// Operators have one precedence and group to the left: `[a&&b--c]` is `(a&&b)--c`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ClassSetNode {
    Item(ClassSetItem),
    BinaryOp {
        kind: ClassSetOpKind,
        lhs: Box<ClassSetNode>,
        rhs: Box<ClassSetNode>,
    },
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ClassSetOpKind {
    /// `&&`
    Intersection,
    /// `--`
    Difference,
    /// `~~`
    SymmetricDifference,
}

/// One member of a bracketed class.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ClassSetItem {
    /// No item, as on one side of `[a&&]`.
    Empty,
    Literal(Literal),
    /// `a-z`
    Range(Literal, Literal),
    /// `[:alpha:]` or `[:^alpha:]`
    Ascii {
        span: Span,
        kind: ClassAsciiKind,
        negated: bool,
    },
    Unicode(ClassUnicode),
    Perl(ClassPerl),
    /// A nested class.
    Bracketed(Box<ClassBracketed>),
    /// Two or more items side by side.
    Union(Vec<ClassSetItem>),
}

/// A repetition operator.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RepetitionKind {
    /// `?`
    ZeroOrOne,
    /// `*`
    ZeroOrMore,
    /// `+`
    OneOrMore,
    /// `{n}`
    Exactly(u32),
    /// `{n,}`
    AtLeast(u32),
    /// `{n,m}`
    Bounded(u32, u32),
}

impl RepetitionKind {
    /// The least and, if there is one, the greatest number of times.
    pub fn bounds(self) -> (u32, Option<u32>) {
        match self {
            RepetitionKind::ZeroOrOne => (0, Some(1)),
            RepetitionKind::ZeroOrMore => (0, None),
            RepetitionKind::OneOrMore => (1, None),
            RepetitionKind::Exactly(n) => (n, Some(n)),
            RepetitionKind::AtLeast(n) => (n, None),
            RepetitionKind::Bounded(n, m) => (n, Some(m)),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Repetition {
    pub kind: RepetitionKind,
    /// False when the operator is followed by `?`. The `U` flag swaps the meaning.
    pub greedy: bool,
    pub ast: Box<Ast>,
}

/// A flag letter.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Flag {
    /// `i`
    CaseInsensitive,
    /// `m`
    MultiLine,
    /// `s`
    DotMatchesNewLine,
    /// `U`
    SwapGreed,
    /// `u`
    Unicode,
    /// `R`
    Crlf,
    /// `x`
    IgnoreWhitespace,
}

/// One item between `(?` and `)` or `:`. Flags after a `-` are turned off.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FlagItem {
    Negation,
    Flag(Flag),
}

/// The state a list of flag items gives to `flag`, if it names it.
pub fn flag_state(items: &[FlagItem], flag: Flag) -> Option<bool> {
    let mut enable = true;
    let mut state: Option<bool> = None;
    for item in items {
        match item {
            FlagItem::Negation => enable = false,
            FlagItem::Flag(f) => {
                if *f == flag {
                    state = Some(enable);
                }
            }
        }
    }
    state
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum GroupKind {
    /// `(..)`, with its index, from 1.
    Capture(u32),
    /// `(?P<name>..)` or `(?<name>..)`.
    CaptureName { index: u32, name: String },
    /// `(?:..)` or `(?flags:..)`.
    NonCapturing(Vec<FlagItem>),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Group {
    pub kind: GroupKind,
    pub ast: Box<Ast>,
}
