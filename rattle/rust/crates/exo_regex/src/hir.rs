//! A pattern with its flags applied: what it matches, no longer how it was written.
//!
//! Lowering resolves `(?i)` into classes, `.` `\d` `[..]` `\p{..}` into sets of code
//! points, `^` `$` `\b` into one of the [`Look`] assertions, and the `U` flag into the
//! greediness of each repetition.

use crate::ast::{
    AssertionKind, Ast, ClassBracketed, ClassPerl, ClassPerlKind, ClassSetItem, ClassSetNode,
    ClassSetOpKind, ClassUnicode, ClassUnicodeKind, Flag, FlagItem, Group, GroupKind, Literal,
    LiteralKind, Repetition, Span,
};
use crate::class::{ClassSet, MAX_CODE_POINT};
use crate::error::{Error, ErrorKind};
use crate::parse::{Config, parse_with};
use crate::unicode::{self, PropertyError};

/// A zero-width assertion.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Look {
    /// The start of the text.
    Start,
    /// The end of the text.
    End,
    /// The start of the text or just after a line feed.
    StartLf,
    /// The end of the text or just before a line feed.
    EndLf,
    /// The start of a line, where `\r\n`, `\n` and `\r` all end lines.
    StartCrlf,
    /// The end of a line in the same sense.
    EndCrlf,
    /// A word character on exactly one side.
    Word { unicode: bool },
    /// Not [`Look::Word`].
    NotWord { unicode: bool },
    /// No word character before and one after.
    WordStart { unicode: bool },
    /// A word character before and none after.
    WordEnd { unicode: bool },
    /// No word character before.
    WordStartHalf { unicode: bool },
    /// No word character after.
    WordEndHalf { unicode: bool },
}

/// One node of a lowered pattern.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Hir {
    /// Matches the empty string.
    Empty,
    /// One character.
    Char(char),
    /// One character out of the set `classes[index]` of the [`Lowered`] pattern. The
    /// set may be empty, which matches nothing.
    Class(usize),
    /// A zero-width assertion.
    Look(Look),
    /// `sub` between `min` and `max` times (no upper bound for `None`).
    Repeat {
        min: u32,
        max: Option<u32>,
        greedy: bool,
        sub: Box<Hir>,
    },
    /// A capture group. The matcher does not record captures; the node is kept so
    /// that a reader of the tree sees the groups.
    Capture {
        index: u32,
        name: Option<String>,
        sub: Box<Hir>,
    },
    /// Two or more parts in sequence.
    Concat(Vec<Hir>),
    /// Two or more branches, the first that matches wins.
    Alt(Vec<Hir>),
}

/// A lowered pattern: the tree and the classes it refers to.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Lowered {
    pub hir: Hir,
    pub classes: Vec<ClassSet>,
}

/// Parses and lowers `pattern` with the default configuration.
pub fn lower(pattern: &str) -> Result<Lowered, Error> {
    lower_with(pattern, &Config::default())
}

/// Parses and lowers `pattern`.
pub fn lower_with(pattern: &str, config: &Config) -> Result<Lowered, Error> {
    let ast = parse_with(pattern, config)?;
    let mut lowering = Lowering {
        pattern,
        classes: Vec::new(),
    };
    let mut flags = Flags {
        case_insensitive: config.case_insensitive,
        multi_line: config.multi_line,
        dot_matches_new_line: config.dot_matches_new_line,
        swap_greed: config.swap_greed,
        unicode: config.unicode,
        crlf: config.crlf,
    };
    let hir = lowering.lower(&ast, &mut flags)?;
    Ok(Lowered {
        hir,
        classes: lowering.classes,
    })
}

#[derive(Clone, Copy)]
struct Flags {
    case_insensitive: bool,
    multi_line: bool,
    dot_matches_new_line: bool,
    swap_greed: bool,
    unicode: bool,
    crlf: bool,
}

impl Flags {
    fn apply(&mut self, items: &[FlagItem]) {
        let mut enable = true;
        for item in items {
            match item {
                FlagItem::Negation => enable = false,
                FlagItem::Flag(Flag::CaseInsensitive) => self.case_insensitive = enable,
                FlagItem::Flag(Flag::MultiLine) => self.multi_line = enable,
                FlagItem::Flag(Flag::DotMatchesNewLine) => self.dot_matches_new_line = enable,
                FlagItem::Flag(Flag::SwapGreed) => self.swap_greed = enable,
                FlagItem::Flag(Flag::Unicode) => self.unicode = enable,
                FlagItem::Flag(Flag::Crlf) => self.crlf = enable,
                FlagItem::Flag(Flag::IgnoreWhitespace) => {}
            }
        }
    }
}

struct Lowering<'p> {
    pattern: &'p str,
    classes: Vec<ClassSet>,
}

impl Lowering<'_> {
    fn error(&self, kind: ErrorKind, span: Span) -> Error {
        Error::new(kind, self.pattern, span.start, span.end)
    }

    /// A node for one character out of `set`.
    fn class(&mut self, set: ClassSet) -> Hir {
        if let Some(c) = set.as_single() {
            return Hir::Char(c);
        }
        // The same set written twice (`\w+\s\w+`) is kept once.
        for index in 0..self.classes.len() {
            if self.classes[index] == set {
                return Hir::Class(index);
            }
        }
        self.classes.push(set);
        Hir::Class(self.classes.len() - 1)
    }

    /// Lowers one node. The recursion is as deep as the tree, which the parser bounds.
    fn lower(&mut self, ast: &Ast, flags: &mut Flags) -> Result<Hir, Error> {
        match ast {
            Ast::Repetition(repetition) => self.repetition(repetition, flags),
            Ast::Group(group) => self.group(group, flags),
            Ast::Concat(items) => self.concat(items, flags),
            Ast::Alternation(items) => self.alternation(items, flags),
            leaf => self.leaf(leaf, flags),
        }
    }

    /// Lowers a node without nodes below it.
    fn leaf(&mut self, ast: &Ast, flags: &mut Flags) -> Result<Hir, Error> {
        match ast {
            Ast::Empty => Ok(Hir::Empty),
            Ast::Flags(items) => {
                flags.apply(items);
                Ok(Hir::Empty)
            }
            Ast::Literal(literal) => self.literal(literal, flags),
            Ast::Dot(span) => self.dot(*span, flags),
            Ast::Assertion(kind) => Ok(Hir::Look(look(*kind, flags))),
            Ast::ClassPerl(class) => {
                let set = self.perl_class(class, flags)?;
                Ok(self.class(set))
            }
            Ast::ClassUnicode(class) => {
                let set = self.unicode_class(class, flags)?;
                Ok(self.class(set))
            }
            Ast::ClassBracketed(class) => {
                let set = self.bracketed(class, flags)?;
                Ok(self.class(set))
            }
            // Not leaves: `lower` handles them.
            Ast::Repetition(_) => Ok(Hir::Empty),
            Ast::Group(_) => Ok(Hir::Empty),
            Ast::Concat(_) => Ok(Hir::Empty),
            Ast::Alternation(_) => Ok(Hir::Empty),
        }
    }

    fn repetition(&mut self, repetition: &Repetition, flags: &mut Flags) -> Result<Hir, Error> {
        let sub = self.lower(&repetition.ast, flags)?;
        let (min, max) = repetition.kind.bounds();
        Ok(Hir::Repeat {
            min,
            max,
            greedy: repetition.greedy != flags.swap_greed,
            sub: Box::new(sub),
        })
    }

    fn group(&mut self, group: &Group, flags: &mut Flags) -> Result<Hir, Error> {
        // Flags set inside a group end with it.
        let outer = *flags;
        if let GroupKind::NonCapturing(items) = &group.kind {
            flags.apply(items);
        }
        let sub = self.lower(&group.ast, flags);
        *flags = outer;
        let sub = sub?;
        Ok(match &group.kind {
            GroupKind::Capture(index) => Hir::Capture {
                index: *index,
                name: None,
                sub: Box::new(sub),
            },
            GroupKind::CaptureName { index, name } => Hir::Capture {
                index: *index,
                name: Some(name.clone()),
                sub: Box::new(sub),
            },
            GroupKind::NonCapturing(_) => sub,
        })
    }

    fn concat(&mut self, items: &[Ast], flags: &mut Flags) -> Result<Hir, Error> {
        let mut parts: Vec<Hir> = Vec::new();
        for item in items {
            let part = self.lower(item, flags)?;
            if part != Hir::Empty {
                parts.push(part);
            }
        }
        if parts.len() <= 1 {
            return Ok(match parts.pop() {
                Some(part) => part,
                None => Hir::Empty,
            });
        }
        Ok(Hir::Concat(parts))
    }

    fn alternation(&mut self, items: &[Ast], flags: &mut Flags) -> Result<Hir, Error> {
        // A flag set in one branch holds in the branches after it.
        let mut branches: Vec<Hir> = Vec::new();
        for item in items {
            branches.push(self.lower(item, flags)?);
        }
        if branches.len() <= 1 {
            return Ok(match branches.pop() {
                Some(branch) => branch,
                None => Hir::Empty,
            });
        }
        Ok(Hir::Alt(branches))
    }

    fn literal(&mut self, literal: &Literal, flags: &Flags) -> Result<Hir, Error> {
        let c = literal.c;
        if !flags.unicode && literal.kind == LiteralKind::HexByte && (c as u32) > 0x7F {
            // A lone byte above 0x7F is not UTF-8, and a `&str` never holds one.
            return Err(self.error(ErrorKind::InvalidUtf8, literal.span));
        }
        if !flags.case_insensitive {
            return Ok(Hir::Char(c));
        }
        let mut set = ClassSet::single(c);
        if flags.unicode {
            set.case_fold();
        } else {
            set.case_fold_ascii();
        }
        Ok(self.class(set))
    }

    fn dot(&mut self, span: Span, flags: &Flags) -> Result<Hir, Error> {
        if !flags.unicode {
            // Any byte: could match half a character.
            return Err(self.error(ErrorKind::InvalidUtf8, span));
        }
        let mut set = ClassSet::new();
        if !flags.dot_matches_new_line {
            set.add(0x0A, 0x0A);
            if flags.crlf {
                set.add(0x0D, 0x0D);
            }
        }
        set.negate(MAX_CODE_POINT);
        Ok(self.class(set))
    }

    fn perl_class(&self, class: &ClassPerl, flags: &Flags) -> Result<ClassSet, Error> {
        if flags.unicode {
            let mut set = match class.kind {
                ClassPerlKind::Digit => unicode::perl_digit(),
                ClassPerlKind::Space => unicode::perl_space(),
                ClassPerlKind::Word => unicode::perl_word(),
            };
            if class.negated {
                set.negate(MAX_CODE_POINT);
            }
            return Ok(set);
        }
        if class.negated {
            // The complement among bytes holds the bytes above 0x7F.
            return Err(self.error(ErrorKind::InvalidUtf8, class.span));
        }
        let ranges: &[(u32, u32)] = match class.kind {
            ClassPerlKind::Digit => &[(0x30, 0x39)],
            ClassPerlKind::Space => &[(0x09, 0x0D), (0x20, 0x20)],
            ClassPerlKind::Word => &[(0x30, 0x39), (0x41, 0x5A), (0x5F, 0x5F), (0x61, 0x7A)],
        };
        Ok(ClassSet::from_ranges(ranges))
    }

    fn unicode_class(&self, class: &ClassUnicode, flags: &Flags) -> Result<ClassSet, Error> {
        if !flags.unicode {
            return Err(self.error(ErrorKind::UnicodeNotAllowed, class.span));
        }
        let found = match &class.kind {
            ClassUnicodeKind::OneLetter(c) => {
                let mut name = String::new();
                name.push(*c);
                unicode::property_class(&name, None)
            }
            ClassUnicodeKind::Named(name) => unicode::property_class(name, None),
            ClassUnicodeKind::NamedValue { name, value, .. } => {
                unicode::property_class(name, Some(value))
            }
        };
        let mut set = match found {
            Ok(set) => set,
            Err(PropertyError::NotFound) => {
                return Err(self.error(ErrorKind::UnicodePropertyNotFound, class.span));
            }
            Err(PropertyError::ValueNotFound) => {
                return Err(self.error(ErrorKind::UnicodePropertyValueNotFound, class.span));
            }
        };
        if flags.case_insensitive {
            set.case_fold();
        }
        if class.is_negated() {
            set.negate(MAX_CODE_POINT);
        }
        Ok(set)
    }

    /// Case folding and negation of a class, in that order. Where `(?-u)` holds the
    /// class is a set of bytes and must stay within ASCII.
    fn fold_and_negate(
        &self,
        set: &mut ClassSet,
        negated: bool,
        span: Span,
        flags: &Flags,
    ) -> Result<(), Error> {
        if flags.unicode {
            if flags.case_insensitive {
                set.case_fold();
            }
            if negated {
                set.negate(MAX_CODE_POINT);
            }
            return Ok(());
        }
        if flags.case_insensitive {
            set.case_fold_ascii();
        }
        if negated {
            set.negate(0xFF);
        }
        if let Some(max) = set.max() {
            if max > 0x7F {
                return Err(self.error(ErrorKind::InvalidUtf8, span));
            }
        }
        Ok(())
    }

    fn bracketed(&self, class: &ClassBracketed, flags: &Flags) -> Result<ClassSet, Error> {
        let mut set = self.class_set(&class.set, flags)?;
        self.fold_and_negate(&mut set, class.negated, class.span, flags)?;
        Ok(set)
    }

    /// The members of a class set. The recursion is as deep as the class is nested.
    fn class_set(&self, node: &ClassSetNode, flags: &Flags) -> Result<ClassSet, Error> {
        match node {
            ClassSetNode::Item(item) => self.class_item(item, flags),
            ClassSetNode::BinaryOp { kind, lhs, rhs } => {
                let mut left = self.class_set(lhs, flags)?;
                let mut right = self.class_set(rhs, flags)?;
                if flags.case_insensitive {
                    if flags.unicode {
                        left.case_fold();
                        right.case_fold();
                    } else {
                        left.case_fold_ascii();
                        right.case_fold_ascii();
                    }
                }
                match kind {
                    ClassSetOpKind::Intersection => left.intersect(&right),
                    ClassSetOpKind::Difference => left.difference(&right),
                    ClassSetOpKind::SymmetricDifference => left.symmetric_difference(&right),
                }
                Ok(left)
            }
        }
    }

    /// The code point a literal stands for inside a class.
    fn class_literal(&self, literal: &Literal, flags: &Flags) -> Result<u32, Error> {
        let code = literal.c as u32;
        if flags.unicode || code <= 0x7F {
            return Ok(code);
        }
        if literal.kind == LiteralKind::HexByte {
            // A byte that is not ASCII.
            return Err(self.error(ErrorKind::InvalidUtf8, literal.span));
        }
        Err(self.error(ErrorKind::UnicodeNotAllowed, literal.span))
    }

    fn class_item(&self, item: &ClassSetItem, flags: &Flags) -> Result<ClassSet, Error> {
        match item {
            ClassSetItem::Empty => Ok(ClassSet::new()),
            ClassSetItem::Literal(literal) => {
                let code = self.class_literal(literal, flags)?;
                Ok(ClassSet::from_ranges(&[(code, code)]))
            }
            ClassSetItem::Range(low, high) => {
                let low = self.class_literal(low, flags)?;
                let high = self.class_literal(high, flags)?;
                Ok(ClassSet::from_ranges(&[(low, high)]))
            }
            ClassSetItem::Ascii {
                span,
                kind,
                negated,
            } => {
                let mut set = ClassSet::from_ranges(kind.ranges());
                self.fold_and_negate(&mut set, *negated, *span, flags)?;
                Ok(set)
            }
            ClassSetItem::Unicode(class) => self.unicode_class(class, flags),
            ClassSetItem::Perl(class) => self.perl_class(class, flags),
            ClassSetItem::Bracketed(class) => self.bracketed(class, flags),
            ClassSetItem::Union(items) => {
                let mut ranges: Vec<(u32, u32)> = Vec::new();
                for item in items {
                    let set = self.class_item(item, flags)?;
                    ranges.extend_from_slice(set.ranges());
                }
                Ok(ClassSet::from_vec(ranges))
            }
        }
    }
}

fn look(kind: AssertionKind, flags: &Flags) -> Look {
    let unicode = flags.unicode;
    match kind {
        AssertionKind::StartLine => {
            if !flags.multi_line {
                Look::Start
            } else if flags.crlf {
                Look::StartCrlf
            } else {
                Look::StartLf
            }
        }
        AssertionKind::EndLine => {
            if !flags.multi_line {
                Look::End
            } else if flags.crlf {
                Look::EndCrlf
            } else {
                Look::EndLf
            }
        }
        AssertionKind::StartText => Look::Start,
        AssertionKind::EndText => Look::End,
        AssertionKind::WordBoundary => Look::Word { unicode },
        AssertionKind::NotWordBoundary => Look::NotWord { unicode },
        AssertionKind::WordStart => Look::WordStart { unicode },
        AssertionKind::WordEnd => Look::WordEnd { unicode },
        AssertionKind::WordStartHalf => Look::WordStartHalf { unicode },
        AssertionKind::WordEndHalf => Look::WordEndHalf { unicode },
    }
}
