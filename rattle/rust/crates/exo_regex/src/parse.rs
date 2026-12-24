//! From the text of a pattern to its [`Ast`].
//!
//! The syntax is that of the `regex` crate (regex-syntax 0.8), read the same way down
//! to the handling of spaces under the `x` flag. Nothing here recurses: open groups
//! and open classes are kept on explicit stacks, which the nesting limit bounds.

use crate::ast::{
    AssertionKind, Ast, ClassAsciiKind, ClassBracketed, ClassPerl, ClassPerlKind, ClassSetItem,
    ClassSetNode, ClassSetOpKind, ClassUnicode, ClassUnicodeKind, Flag, FlagItem, Group, GroupKind,
    Literal, LiteralKind, Repetition, RepetitionKind, Span, flag_state,
};
use crate::error::{Error, ErrorKind};
use crate::unicode;

/// The default of [`Config::nest_limit`], which is the `regex` crate's.
pub const DEFAULT_NEST_LIMIT: u32 = 250;
/// The default of [`Config::pattern_limit`], in bytes.
pub const DEFAULT_PATTERN_LIMIT: usize = 65_536;
/// The default of [`Config::program_limit`], in instructions.
pub const DEFAULT_PROGRAM_LIMIT: usize = 20_000;

/// The flags a pattern starts with, and the limits it is held to.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Config {
    /// `i`: letters match in either case.
    pub case_insensitive: bool,
    /// `m`: `^` and `$` match at line ends.
    pub multi_line: bool,
    /// `s`: `.` matches a line feed.
    pub dot_matches_new_line: bool,
    /// `U`: `a*` is lazy and `a*?` is greedy.
    pub swap_greed: bool,
    /// `u`: classes and word boundaries are Unicode's. On by default.
    pub unicode: bool,
    /// `R`: a carriage return ends a line too.
    pub crlf: bool,
    /// `x`: spaces in the pattern mean nothing and `#` starts a comment.
    pub ignore_whitespace: bool,
    /// How deep groups, repetitions, alternations and classes may nest.
    pub nest_limit: u32,
    /// The longest pattern, in bytes.
    pub pattern_limit: usize,
    /// The most instructions a compiled pattern may have. Matching takes time
    /// proportional to this number times the length of the text.
    pub program_limit: usize,
}

impl Default for Config {
    fn default() -> Config {
        Config {
            case_insensitive: false,
            multi_line: false,
            dot_matches_new_line: false,
            swap_greed: false,
            unicode: true,
            crlf: false,
            ignore_whitespace: false,
            nest_limit: DEFAULT_NEST_LIMIT,
            pattern_limit: DEFAULT_PATTERN_LIMIT,
            program_limit: DEFAULT_PROGRAM_LIMIT,
        }
    }
}

/// Parses `pattern` with the default configuration.
pub fn parse(pattern: &str) -> Result<Ast, Error> {
    parse_with(pattern, &Config::default())
}

/// Parses `pattern`. Of the flags only `ignore_whitespace` changes how a pattern is
/// read; the others take effect in [`crate::lower_with`].
pub fn parse_with(pattern: &str, config: &Config) -> Result<Ast, Error> {
    if pattern.len() > config.pattern_limit {
        return Err(Error::limit(ErrorKind::PatternTooLong(
            config.pattern_limit,
        )));
    }
    let mut chars: Vec<char> = Vec::new();
    let mut offsets: Vec<usize> = Vec::new();
    let mut offset = 0usize;
    for c in pattern.chars() {
        chars.push(c);
        offsets.push(offset);
        offset += c.len_utf8();
    }
    offsets.push(offset);
    let mut parser = Parser {
        pattern,
        chars,
        offsets,
        pos: 0,
        ignore_whitespace: config.ignore_whitespace,
        nest_limit: config.nest_limit,
        capture_index: 0,
        capture_names: Vec::new(),
    };
    let node = parser.parse_pattern()?;
    Ok(node.ast)
}

/// A node with the depth of nesting below it, counted as the `regex` crate counts it.
struct Node {
    ast: Ast,
    height: u32,
}

/// A class set with its nesting depth.
struct SetNode {
    set: ClassSetNode,
    height: u32,
}

/// The items of a concatenation or of a class union that is being read.
struct Items<T> {
    items: Vec<T>,
    heights: Vec<u32>,
}

impl<T> Items<T> {
    fn new() -> Items<T> {
        Items {
            items: Vec::new(),
            heights: Vec::new(),
        }
    }

    fn push(&mut self, item: T, height: u32) {
        self.items.push(item);
        self.heights.push(height);
    }

    fn max_height(&self) -> u32 {
        let mut max = 0u32;
        for h in &self.heights {
            if *h > max {
                max = *h;
            }
        }
        max
    }
}

/// A group whose `)` has not been read yet.
struct OpenGroup {
    kind: GroupKind,
    /// The position of its `(`.
    open: usize,
    /// The `x` flag outside the group, to restore at its end.
    outer_ignore_whitespace: bool,
}

/// What has been read of one group, or of the pattern outside every group.
struct Frame {
    /// The finished branches, when a `|` has been read.
    branches: Items<Ast>,
    /// The items of the branch being read.
    concat: Items<Ast>,
    start: usize,
    group: Option<OpenGroup>,
}

impl Frame {
    fn new(start: usize, group: Option<OpenGroup>) -> Frame {
        Frame {
            branches: Items::new(),
            concat: Items::new(),
            start,
            group,
        }
    }
}

/// What has been read of one bracketed class.
struct ClassFrame {
    /// The position of its `[`.
    start: usize,
    /// The position after its opening: after `[`, `^` and leading members.
    open_end: usize,
    negated: bool,
    /// The items read since the last operator.
    union: Items<ClassSetItem>,
    /// The set to the left of the last operator, with that operator.
    pending: Option<(ClassSetOpKind, SetNode)>,
}

/// What an escape or a single character can be.
enum Primitive {
    Literal(Literal),
    Assertion(AssertionKind),
    Dot(Span),
    Perl(ClassPerl),
    Unicode(ClassUnicode),
}

struct Parser<'p> {
    pattern: &'p str,
    chars: Vec<char>,
    /// The byte offset of each character, and of the end.
    offsets: Vec<usize>,
    /// An index into `chars`.
    pos: usize,
    ignore_whitespace: bool,
    nest_limit: u32,
    capture_index: u32,
    capture_names: Vec<(String, Span)>,
}

fn is_hex(c: char) -> bool {
    c.is_ascii_hexdigit()
}

/// The characters with a meaning in the syntax: [`crate::escape`] escapes exactly these.
pub fn is_meta_character(c: char) -> bool {
    matches!(
        c,
        '\\' | '.'
            | '+'
            | '*'
            | '?'
            | '('
            | ')'
            | '|'
            | '['
            | ']'
            | '{'
            | '}'
            | '^'
            | '$'
            | '#'
            | '&'
            | '-'
            | '~'
    )
}

/// Whether `\c` is a literal `c`: the meta characters and the rest of ASCII apart from
/// letters, digits, `<` and `>`.
pub fn is_escapeable_character(c: char) -> bool {
    if is_meta_character(c) {
        return true;
    }
    if !c.is_ascii() {
        return false;
    }
    if c.is_ascii_alphanumeric() || c == '<' || c == '>' {
        return false;
    }
    true
}

fn is_capture_char(c: char, first: bool) -> bool {
    if first {
        c == '_' || unicode::is_alphabetic(c)
    } else {
        c == '_' || c == '.' || c == '[' || c == ']' || unicode::is_alphanumeric(c)
    }
}

impl Parser<'_> {
    // ---- positions and errors

    fn offset_at(&self, pos: usize) -> usize {
        match self.offsets.get(pos) {
            Some(offset) => *offset,
            None => self.pattern.len(),
        }
    }

    fn error(&self, kind: ErrorKind, start: usize, end: usize) -> Error {
        Error::new(
            kind,
            self.pattern,
            self.offset_at(start),
            self.offset_at(end),
        )
    }

    /// An error at the current position, of no width.
    fn error_here(&self, kind: ErrorKind) -> Error {
        self.error(kind, self.pos, self.pos)
    }

    /// An error about the current character.
    fn error_char(&self, kind: ErrorKind) -> Error {
        self.error(kind, self.pos, self.pos + 1)
    }

    fn span(&self, start: usize, end: usize) -> Span {
        Span {
            start: self.offset_at(start),
            end: self.offset_at(end),
        }
    }

    fn check_height(&self, height: u32, start: usize) -> Result<u32, Error> {
        if height > self.nest_limit {
            return Err(self.error(
                ErrorKind::NestLimitExceeded(self.nest_limit),
                start,
                start + 1,
            ));
        }
        Ok(height)
    }

    // ---- reading characters

    fn is_eof(&self) -> bool {
        self.pos >= self.chars.len()
    }

    /// The current character.
    fn cur(&self) -> Option<char> {
        self.chars.get(self.pos).copied()
    }

    fn at(&self, c: char) -> bool {
        self.cur() == Some(c)
    }

    /// Moves to the next character. False when that is the end.
    fn bump(&mut self) -> bool {
        if self.is_eof() {
            return false;
        }
        self.pos += 1;
        !self.is_eof()
    }

    /// Under `x`, skips whitespace and comments.
    fn bump_space(&mut self) {
        if !self.ignore_whitespace {
            return;
        }
        while let Some(c) = self.cur() {
            if unicode::is_whitespace(c) {
                self.pos += 1;
            } else if c == '#' {
                self.pos += 1;
                while let Some(c) = self.cur() {
                    self.pos += 1;
                    if c == '\n' {
                        break;
                    }
                }
            } else {
                break;
            }
        }
    }

    fn bump_and_bump_space(&mut self) -> bool {
        if !self.bump() {
            return false;
        }
        self.bump_space();
        !self.is_eof()
    }

    /// Skips `prefix` if the pattern continues with it.
    fn bump_if(&mut self, prefix: &str) -> bool {
        let mut count = 0usize;
        for expected in prefix.chars() {
            if self.chars.get(self.pos + count).copied() != Some(expected) {
                return false;
            }
            count += 1;
        }
        self.pos += count;
        true
    }

    /// The character after the current one.
    fn peek(&self) -> Option<char> {
        if self.is_eof() {
            return None;
        }
        self.chars.get(self.pos + 1).copied()
    }

    /// [`Parser::peek`], looking past whitespace and one comment mark under `x`. This is
    /// the `regex` crate's reading, kept as it is: a class written over several lines
    /// with comments is read the same way by both.
    fn peek_space(&self) -> Option<char> {
        if !self.ignore_whitespace {
            return self.peek();
        }
        if self.is_eof() {
            return None;
        }
        let mut in_comment = false;
        let mut index = self.pos + 1;
        while let Some(c) = self.chars.get(index).copied() {
            if unicode::is_whitespace(c) {
                index += 1;
            } else if !in_comment && c == '#' {
                in_comment = true;
                index += 1;
            } else {
                return Some(c);
            }
        }
        self.chars.get(self.pos + 1).copied()
    }

    // ---- alternation, concatenation, repetition

    /// The whole pattern. Groups are kept on a stack of frames, not on the call
    /// stack, so that nesting costs no recursion here.
    fn parse_pattern(&mut self) -> Result<Node, Error> {
        let mut stack: Vec<Frame> = Vec::new();
        let mut frame = Frame::new(0, None);
        loop {
            self.bump_space();
            let c = match self.cur() {
                Some(c) => c,
                None => break,
            };
            match c {
                '(' => {
                    let open = self.pos;
                    if let Some(group) = self.parse_group_open(&mut frame.concat)? {
                        if stack.len() >= self.nest_limit as usize {
                            return Err(self.error(
                                ErrorKind::NestLimitExceeded(self.nest_limit),
                                open,
                                open + 1,
                            ));
                        }
                        let inner = Frame::new(self.pos, Some(group));
                        stack.push(frame);
                        frame = inner;
                    }
                }
                ')' => {
                    let mut outer = match stack.pop() {
                        Some(outer) => outer,
                        None => return Err(self.error_char(ErrorKind::GroupUnopened)),
                    };
                    let group = match frame.group.take() {
                        Some(group) => group,
                        None => return Err(self.error_char(ErrorKind::GroupUnopened)),
                    };
                    let body = self.finish_frame(frame)?;
                    self.ignore_whitespace = group.outer_ignore_whitespace;
                    self.bump();
                    let height = self.check_height(body.height + 1, group.open)?;
                    outer.concat.push(
                        Ast::Group(Group {
                            kind: group.kind,
                            ast: Box::new(body.ast),
                        }),
                        height,
                    );
                    frame = outer;
                }
                '|' => {
                    let start = frame.start;
                    let concat = std::mem::replace(&mut frame.concat, Items::new());
                    let branch = self.finish_concat(concat, start)?;
                    frame.branches.push(branch.ast, branch.height);
                    self.pos += 1;
                }
                '[' => {
                    let class_start = self.pos;
                    let (class, height) = self.parse_class()?;
                    let height = self.check_height(height + 1, class_start)?;
                    frame.concat.push(Ast::ClassBracketed(class), height);
                }
                '?' => {
                    self.parse_uncounted_repetition(&mut frame.concat, RepetitionKind::ZeroOrOne)?
                }
                '*' => {
                    self.parse_uncounted_repetition(&mut frame.concat, RepetitionKind::ZeroOrMore)?
                }
                '+' => {
                    self.parse_uncounted_repetition(&mut frame.concat, RepetitionKind::OneOrMore)?
                }
                '{' => self.parse_counted_repetition(&mut frame.concat)?,
                _ => {
                    let primitive = self.parse_primitive()?;
                    frame.concat.push(primitive_into_ast(primitive), 0);
                }
            }
        }
        if let Some(group) = &frame.group {
            // The innermost group that is still open.
            return Err(self.error(ErrorKind::GroupUnclosed, group.open, group.open + 1));
        }
        self.finish_frame(frame)
    }

    /// The branches of a finished group or of the whole pattern as one node.
    fn finish_frame(&self, frame: Frame) -> Result<Node, Error> {
        let start = frame.start;
        let mut branches = frame.branches;
        let last = self.finish_concat(frame.concat, start)?;
        if branches.items.is_empty() {
            return Ok(last);
        }
        branches.push(last.ast, last.height);
        let height = self.check_height(branches.max_height() + 1, start)?;
        Ok(Node {
            ast: Ast::Alternation(branches.items),
            height,
        })
    }

    /// The items of a concatenation as one node.
    fn finish_concat(&self, mut concat: Items<Ast>, start: usize) -> Result<Node, Error> {
        if concat.items.len() <= 1 {
            let height = concat.max_height();
            let ast = match concat.items.pop() {
                Some(ast) => ast,
                None => Ast::Empty,
            };
            return Ok(Node { ast, height });
        }
        let height = self.check_height(concat.max_height() + 1, start)?;
        Ok(Node {
            ast: Ast::Concat(concat.items),
            height,
        })
    }

    /// Takes the item a repetition operator applies to.
    fn pop_repeated(&self, concat: &mut Items<Ast>) -> Result<(Ast, u32), Error> {
        let ast = match concat.items.pop() {
            Some(ast) => ast,
            None => return Err(self.error_here(ErrorKind::RepetitionMissing)),
        };
        let height = concat.heights.pop().unwrap_or(0);
        match ast {
            Ast::Empty => Err(self.error_here(ErrorKind::RepetitionMissing)),
            Ast::Flags(_) => Err(self.error_here(ErrorKind::RepetitionMissing)),
            ast => Ok((ast, height)),
        }
    }

    fn push_repetition(
        &self,
        concat: &mut Items<Ast>,
        ast: Ast,
        height: u32,
        kind: RepetitionKind,
        greedy: bool,
        start: usize,
    ) -> Result<(), Error> {
        let height = self.check_height(height + 1, start)?;
        concat.push(
            Ast::Repetition(Repetition {
                kind,
                greedy,
                ast: Box::new(ast),
            }),
            height,
        );
        Ok(())
    }

    /// `?`, `*` or `+`, with an optional `?` for lazy.
    fn parse_uncounted_repetition(
        &mut self,
        concat: &mut Items<Ast>,
        kind: RepetitionKind,
    ) -> Result<(), Error> {
        let start = self.pos;
        let (ast, height) = self.pop_repeated(concat)?;
        let mut greedy = true;
        if self.bump() && self.at('?') {
            greedy = false;
            self.bump();
        }
        self.push_repetition(concat, ast, height, kind, greedy, start)
    }

    /// `{n}`, `{n,}` or `{n,m}`, with an optional `?` for lazy.
    fn parse_counted_repetition(&mut self, concat: &mut Items<Ast>) -> Result<(), Error> {
        let start = self.pos;
        let (ast, height) = self.pop_repeated(concat)?;
        if !self.bump_and_bump_space() {
            return Err(self.error(ErrorKind::RepetitionCountUnclosed, start, self.pos));
        }
        let count_start = self.parse_repetition_count();
        if self.is_eof() {
            return Err(self.error(ErrorKind::RepetitionCountUnclosed, start, self.pos));
        }
        let kind = if self.at(',') {
            if !self.bump_and_bump_space() {
                return Err(self.error(ErrorKind::RepetitionCountUnclosed, start, self.pos));
            }
            if !self.at('}') {
                let count_start = count_start?;
                let count_end = self.parse_repetition_count()?;
                RepetitionKind::Bounded(count_start, count_end)
            } else {
                RepetitionKind::AtLeast(count_start?)
            }
        } else {
            RepetitionKind::Exactly(count_start?)
        };
        if !self.at('}') {
            return Err(self.error(ErrorKind::RepetitionCountUnclosed, start, self.pos));
        }
        let mut greedy = true;
        if self.bump_and_bump_space() && self.at('?') {
            greedy = false;
            self.bump();
        }
        if let RepetitionKind::Bounded(min, max) = kind {
            if min > max {
                return Err(self.error(ErrorKind::RepetitionCountInvalid, start, self.pos));
            }
        }
        self.push_repetition(concat, ast, height, kind, greedy, start)
    }

    fn parse_repetition_count(&mut self) -> Result<u32, Error> {
        match self.parse_decimal() {
            Ok(n) => Ok(n),
            Err(e) => {
                if *e.kind() == ErrorKind::DecimalEmpty {
                    let (start, end) = e.span();
                    Err(Error::new(
                        ErrorKind::RepetitionCountDecimalEmpty,
                        self.pattern,
                        start,
                        end,
                    ))
                } else {
                    Err(e)
                }
            }
        }
    }

    /// A decimal number that fits in 32 bits, with whitespace around it.
    fn parse_decimal(&mut self) -> Result<u32, Error> {
        while let Some(c) = self.cur() {
            if !unicode::is_whitespace(c) {
                break;
            }
            self.pos += 1;
        }
        let start = self.pos;
        let mut value: Option<u32> = Some(0);
        let mut digits = 0usize;
        while let Some(c) = self.cur() {
            let digit = match c.to_digit(10) {
                Some(d) => d,
                None => break,
            };
            if !c.is_ascii_digit() {
                break;
            }
            value = match value {
                Some(v) => match v.checked_mul(10) {
                    Some(v) => v.checked_add(digit),
                    None => None,
                },
                None => None,
            };
            digits += 1;
            self.bump_and_bump_space();
        }
        let end = self.pos;
        while let Some(c) = self.cur() {
            if !unicode::is_whitespace(c) {
                break;
            }
            self.bump_and_bump_space();
        }
        if digits == 0 {
            return Err(self.error(ErrorKind::DecimalEmpty, start, end));
        }
        match value {
            Some(v) => Ok(v),
            None => Err(self.error(ErrorKind::DecimalInvalid, start, end)),
        }
    }

    // ---- groups and flags

    /// The opening of a group, positioned at its `(`: `(`, `(?:`, `(?flags:` or
    /// `(?P<name>`. A flag setting such as `(?i)` is read whole and pushed on `concat`,
    /// and `None` is returned.
    fn parse_group_open(&mut self, concat: &mut Items<Ast>) -> Result<Option<OpenGroup>, Error> {
        let open = self.pos;
        self.bump();
        self.bump_space();
        if self.bump_if("?=") || self.bump_if("?!") || self.bump_if("?<=") || self.bump_if("?<!") {
            return Err(self.error(ErrorKind::UnsupportedLookAround, open, self.pos));
        }
        let inner = self.pos;
        let kind = if self.bump_if("?P<") || self.bump_if("?<") {
            let index = self.next_capture_index(open)?;
            let name = self.parse_capture_name()?;
            GroupKind::CaptureName { index, name }
        } else if self.bump_if("?") {
            if self.is_eof() {
                return Err(self.error(ErrorKind::GroupUnclosed, open, open + 1));
            }
            let flags = self.parse_flags()?;
            let end = self.cur();
            self.bump();
            if end == Some(')') {
                if flags.is_empty() {
                    return Err(self.error(ErrorKind::RepetitionMissing, inner, inner));
                }
                if let Some(state) = flag_state(&flags, Flag::IgnoreWhitespace) {
                    self.ignore_whitespace = state;
                }
                concat.push(Ast::Flags(flags), 0);
                return Ok(None);
            }
            GroupKind::NonCapturing(flags)
        } else {
            GroupKind::Capture(self.next_capture_index(open)?)
        };
        let outer_ignore_whitespace = self.ignore_whitespace;
        if let GroupKind::NonCapturing(flags) = &kind {
            if let Some(state) = flag_state(flags, Flag::IgnoreWhitespace) {
                self.ignore_whitespace = state;
            }
        }
        Ok(Some(OpenGroup {
            kind,
            open,
            outer_ignore_whitespace,
        }))
    }

    fn next_capture_index(&mut self, open: usize) -> Result<u32, Error> {
        match self.capture_index.checked_add(1) {
            Some(index) => {
                self.capture_index = index;
                Ok(index)
            }
            None => Err(self.error(ErrorKind::CaptureLimitExceeded, open, open + 1)),
        }
    }

    /// A group name up to its `>`, which is consumed.
    fn parse_capture_name(&mut self) -> Result<String, Error> {
        if self.is_eof() {
            return Err(self.error_here(ErrorKind::GroupNameUnexpectedEof));
        }
        let start = self.pos;
        let mut name = String::new();
        loop {
            let c = match self.cur() {
                Some(c) => c,
                None => break,
            };
            if c == '>' {
                break;
            }
            if !is_capture_char(c, self.pos == start) {
                return Err(self.error_char(ErrorKind::GroupNameInvalid));
            }
            name.push(c);
            if !self.bump() {
                break;
            }
        }
        let end = self.pos;
        if self.is_eof() {
            return Err(self.error_here(ErrorKind::GroupNameUnexpectedEof));
        }
        self.bump();
        if name.is_empty() {
            return Err(self.error(ErrorKind::GroupNameEmpty, start, start));
        }
        let span = self.span(start, end);
        for (known, original) in &self.capture_names {
            if *known == name {
                return Err(self
                    .error(ErrorKind::GroupNameDuplicate, start, end)
                    .with_aux(original.start, original.end));
            }
        }
        self.capture_names.push((name.clone(), span));
        Ok(name)
    }

    /// Flag letters up to a `:` or a `)`, which is left. Not at the end of the pattern.
    fn parse_flags(&mut self) -> Result<Vec<FlagItem>, Error> {
        let mut items: Vec<FlagItem> = Vec::new();
        let mut positions: Vec<usize> = Vec::new();
        let mut last_was_negation: Option<usize> = None;
        loop {
            let c = match self.cur() {
                Some(c) => c,
                None => return Err(self.error_here(ErrorKind::FlagUnexpectedEof)),
            };
            if c == ':' || c == ')' {
                break;
            }
            let item = if c == '-' {
                last_was_negation = Some(self.pos);
                FlagItem::Negation
            } else {
                last_was_negation = None;
                FlagItem::Flag(self.parse_flag(c)?)
            };
            for i in 0..items.len() {
                if items[i] == item {
                    let kind = if item == FlagItem::Negation {
                        ErrorKind::FlagRepeatedNegation
                    } else {
                        ErrorKind::FlagDuplicate
                    };
                    let original = self.span(positions[i], positions[i] + 1);
                    return Err(self.error_char(kind).with_aux(original.start, original.end));
                }
            }
            items.push(item);
            positions.push(self.pos);
            if !self.bump() {
                return Err(self.error_here(ErrorKind::FlagUnexpectedEof));
            }
        }
        if let Some(pos) = last_was_negation {
            return Err(self.error(ErrorKind::FlagDanglingNegation, pos, pos + 1));
        }
        Ok(items)
    }

    fn parse_flag(&self, c: char) -> Result<Flag, Error> {
        match c {
            'i' => Ok(Flag::CaseInsensitive),
            'm' => Ok(Flag::MultiLine),
            's' => Ok(Flag::DotMatchesNewLine),
            'U' => Ok(Flag::SwapGreed),
            'u' => Ok(Flag::Unicode),
            'R' => Ok(Flag::Crlf),
            'x' => Ok(Flag::IgnoreWhitespace),
            _ => Err(self.error_char(ErrorKind::FlagUnrecognized)),
        }
    }

    // ---- single items and escapes

    /// One character or escape outside a class. Not at the end of the pattern.
    fn parse_primitive(&mut self) -> Result<Primitive, Error> {
        let start = self.pos;
        let c = match self.cur() {
            Some(c) => c,
            None => return Err(self.error_here(ErrorKind::EscapeUnexpectedEof)),
        };
        if c == '\\' {
            return self.parse_escape();
        }
        self.bump();
        let span = self.span(start, start + 1);
        Ok(match c {
            '.' => Primitive::Dot(span),
            '^' => Primitive::Assertion(AssertionKind::StartLine),
            '$' => Primitive::Assertion(AssertionKind::EndLine),
            c => Primitive::Literal(Literal {
                span,
                kind: LiteralKind::Verbatim,
                c,
            }),
        })
    }

    /// An escape, positioned at its backslash.
    fn parse_escape(&mut self) -> Result<Primitive, Error> {
        let start = self.pos;
        if !self.bump() {
            return Err(self.error(ErrorKind::EscapeUnexpectedEof, start, self.pos));
        }
        let c = match self.cur() {
            Some(c) => c,
            None => return Err(self.error(ErrorKind::EscapeUnexpectedEof, start, self.pos)),
        };
        match c {
            '0'..='9' => {
                return Err(self.error(ErrorKind::UnsupportedBackreference, start, self.pos + 1));
            }
            'x' | 'u' | 'U' => {
                let mut literal = self.parse_hex(c)?;
                literal.span.start = self.offset_at(start);
                return Ok(Primitive::Literal(literal));
            }
            'p' | 'P' => {
                let mut class = self.parse_unicode_class(c == 'P')?;
                class.span.start = self.offset_at(start);
                return Ok(Primitive::Unicode(class));
            }
            'd' | 's' | 'w' | 'D' | 'S' | 'W' => {
                self.bump();
                let (kind, negated) = match c {
                    'd' => (ClassPerlKind::Digit, false),
                    'D' => (ClassPerlKind::Digit, true),
                    's' => (ClassPerlKind::Space, false),
                    'S' => (ClassPerlKind::Space, true),
                    'w' => (ClassPerlKind::Word, false),
                    _ => (ClassPerlKind::Word, true),
                };
                return Ok(Primitive::Perl(ClassPerl {
                    span: self.span(start, self.pos),
                    kind,
                    negated,
                }));
            }
            _ => {}
        }
        self.bump();
        let span = self.span(start, self.pos);
        if is_escapeable_character(c) {
            return Ok(Primitive::Literal(Literal {
                span,
                kind: LiteralKind::Escaped,
                c,
            }));
        }
        let special = match c {
            'a' => Some('\u{07}'),
            'f' => Some('\u{0C}'),
            't' => Some('\t'),
            'n' => Some('\n'),
            'r' => Some('\r'),
            'v' => Some('\u{0B}'),
            _ => None,
        };
        if let Some(c) = special {
            return Ok(Primitive::Literal(Literal {
                span,
                kind: LiteralKind::Special,
                c,
            }));
        }
        let kind = match c {
            'A' => AssertionKind::StartText,
            'z' => AssertionKind::EndText,
            'b' => {
                let mut kind = AssertionKind::WordBoundary;
                if self.at('{') {
                    if let Some(special) = self.maybe_parse_special_word_boundary(start)? {
                        kind = special;
                    }
                }
                kind
            }
            'B' => AssertionKind::NotWordBoundary,
            '<' => AssertionKind::WordStart,
            '>' => AssertionKind::WordEnd,
            _ => return Err(self.error(ErrorKind::EscapeUnrecognized, start, self.pos)),
        };
        Ok(Primitive::Assertion(kind))
    }

    /// After `\b`, at a `{`: `{start}` and its kin. `None`, with the position back at
    /// the brace, when what follows is not a name, so that `\b{2}` is a repetition.
    fn maybe_parse_special_word_boundary(
        &mut self,
        boundary_start: usize,
    ) -> Result<Option<AssertionKind>, Error> {
        let start = self.pos;
        if !self.bump_and_bump_space() {
            return Err(self.error(
                ErrorKind::SpecialWordOrRepetitionUnexpectedEof,
                boundary_start,
                self.pos,
            ));
        }
        let content_start = self.pos;
        let mut name = String::new();
        while let Some(c) = self.cur() {
            if !(c.is_ascii_alphabetic() || c == '-') {
                break;
            }
            name.push(c);
            self.bump_and_bump_space();
        }
        if name.is_empty() {
            self.pos = start;
            return Ok(None);
        }
        if !self.at('}') {
            return Err(self.error(ErrorKind::SpecialWordBoundaryUnclosed, start, self.pos));
        }
        let end = self.pos;
        self.bump();
        let kind = match name.as_str() {
            "start" => AssertionKind::WordStart,
            "end" => AssertionKind::WordEnd,
            "start-half" => AssertionKind::WordStartHalf,
            "end-half" => AssertionKind::WordEndHalf,
            _ => {
                return Err(self.error(
                    ErrorKind::SpecialWordBoundaryUnrecognized,
                    content_start,
                    end,
                ));
            }
        };
        Ok(Some(kind))
    }

    /// `\x`, `\u` or `\U`, positioned at the letter. The span starts after the letter;
    /// the caller moves it to the backslash.
    fn parse_hex(&mut self, letter: char) -> Result<Literal, Error> {
        let digits = match letter {
            'x' => 2usize,
            'u' => 4usize,
            _ => 8usize,
        };
        if !self.bump_and_bump_space() {
            return Err(self.error_here(ErrorKind::EscapeUnexpectedEof));
        }
        if self.at('{') {
            self.parse_hex_brace()
        } else {
            self.parse_hex_digits(digits)
        }
    }

    fn parse_hex_digits(&mut self, digits: usize) -> Result<Literal, Error> {
        let start = self.pos;
        let mut value: u32 = 0;
        for i in 0..digits {
            if i > 0 && !self.bump_and_bump_space() {
                return Err(self.error_here(ErrorKind::EscapeUnexpectedEof));
            }
            let digit = match self.cur() {
                Some(c) => {
                    if !is_hex(c) {
                        return Err(self.error_char(ErrorKind::EscapeHexInvalidDigit));
                    }
                    c.to_digit(16).unwrap_or(0)
                }
                None => return Err(self.error_here(ErrorKind::EscapeUnexpectedEof)),
            };
            // At most eight digits: no overflow.
            value = value.wrapping_mul(16).wrapping_add(digit);
        }
        self.bump_and_bump_space();
        let end = self.pos;
        match char::from_u32(value) {
            Some(c) => Ok(Literal {
                span: self.span(start, end),
                kind: if digits == 2 {
                    LiteralKind::HexByte
                } else {
                    LiteralKind::Hex
                },
                c,
            }),
            None => Err(self.error(ErrorKind::EscapeHexInvalid, start, end)),
        }
    }

    fn parse_hex_brace(&mut self) -> Result<Literal, Error> {
        let brace = self.pos;
        let start = self.pos + 1;
        let mut value: Option<u32> = Some(0);
        let mut digits = 0usize;
        while self.bump_and_bump_space() && !self.at('}') {
            let digit = match self.cur() {
                Some(c) => {
                    if !is_hex(c) {
                        return Err(self.error_char(ErrorKind::EscapeHexInvalidDigit));
                    }
                    c.to_digit(16).unwrap_or(0)
                }
                None => break,
            };
            value = match value {
                Some(v) => match v.checked_mul(16) {
                    Some(v) => v.checked_add(digit),
                    None => None,
                },
                None => None,
            };
            digits += 1;
        }
        if self.is_eof() {
            return Err(self.error(ErrorKind::EscapeUnexpectedEof, brace, self.pos));
        }
        let end = self.pos;
        self.bump_and_bump_space();
        if digits == 0 {
            return Err(self.error(ErrorKind::EscapeHexEmpty, brace, self.pos));
        }
        let c = match value {
            Some(v) => char::from_u32(v),
            None => None,
        };
        match c {
            Some(c) => Ok(Literal {
                span: self.span(start, self.pos),
                kind: LiteralKind::Hex,
                c,
            }),
            None => Err(self.error(ErrorKind::EscapeHexInvalid, start, end)),
        }
    }

    /// `\p` or `\P`, positioned at the letter.
    fn parse_unicode_class(&mut self, negated: bool) -> Result<ClassUnicode, Error> {
        if !self.bump_and_bump_space() {
            return Err(self.error_here(ErrorKind::EscapeUnexpectedEof));
        }
        let start = self.pos;
        let kind = if self.at('{') {
            let mut name = String::new();
            while self.bump_and_bump_space() && !self.at('}') {
                if let Some(c) = self.cur() {
                    name.push(c);
                }
            }
            if self.is_eof() {
                return Err(self.error_here(ErrorKind::EscapeUnexpectedEof));
            }
            self.bump();
            split_property(&name)
        } else {
            let c = match self.cur() {
                Some(c) => c,
                None => return Err(self.error_here(ErrorKind::EscapeUnexpectedEof)),
            };
            if c == '\\' {
                return Err(self.error_char(ErrorKind::UnicodeClassInvalid));
            }
            self.bump_and_bump_space();
            ClassUnicodeKind::OneLetter(c)
        };
        Ok(ClassUnicode {
            span: self.span(start, self.pos),
            negated,
            kind,
        })
    }

    // ---- bracketed classes

    /// The opening of a bracketed class, positioned at its `[`: the bracket, a `^`, and
    /// the hyphens and the one `]` that are members when they come first.
    fn parse_class_open(&mut self) -> Result<ClassFrame, Error> {
        let start = self.pos;
        if !self.bump_and_bump_space() {
            return Err(self.error(ErrorKind::ClassUnclosed, start, self.pos));
        }
        let mut negated = false;
        if self.at('^') {
            negated = true;
            if !self.bump_and_bump_space() {
                return Err(self.error(ErrorKind::ClassUnclosed, start, self.pos));
            }
        }
        let mut union: Items<ClassSetItem> = Items::new();
        while self.at('-') {
            let literal = self.verbatim('-');
            union.push(ClassSetItem::Literal(literal), 0);
            if !self.bump_and_bump_space() {
                return Err(self.error(ErrorKind::ClassUnclosed, start, start));
            }
        }
        if union.items.is_empty() && self.at(']') {
            let literal = self.verbatim(']');
            union.push(ClassSetItem::Literal(literal), 0);
            if !self.bump_and_bump_space() {
                return Err(self.error(ErrorKind::ClassUnclosed, start, self.pos));
            }
        }
        Ok(ClassFrame {
            start,
            open_end: self.pos,
            negated,
            union,
            pending: None,
        })
    }

    /// A bracketed class, positioned at its `[`, with the nesting depth of its set.
    /// Nested classes are kept on a stack of frames, not on the call stack.
    fn parse_class(&mut self) -> Result<(ClassBracketed, u32), Error> {
        let mut stack: Vec<ClassFrame> = Vec::new();
        let mut frame = self.parse_class_open()?;
        loop {
            self.bump_space();
            let c = match self.cur() {
                Some(c) => c,
                None => {
                    // The innermost class that is still open.
                    return Err(self.error(ErrorKind::ClassUnclosed, frame.start, frame.open_end));
                }
            };
            let op = if c == '&' && self.peek() == Some('&') {
                Some(ClassSetOpKind::Intersection)
            } else if c == '-' && self.peek() == Some('-') {
                Some(ClassSetOpKind::Difference)
            } else if c == '~' && self.peek() == Some('~') {
                Some(ClassSetOpKind::SymmetricDifference)
            } else {
                None
            };
            if let Some(kind) = op {
                self.pos += 2;
                let union = std::mem::replace(&mut frame.union, Items::new());
                let lhs = self.finish_class_operand(union, frame.pending.take(), frame.start)?;
                frame.pending = Some((kind, lhs));
                continue;
            }
            if c == '[' {
                if let Some(item) = self.maybe_parse_ascii_class() {
                    frame.union.push(item, 0);
                    continue;
                }
                if stack.len() >= self.nest_limit as usize {
                    return Err(self.error_char(ErrorKind::NestLimitExceeded(self.nest_limit)));
                }
                let inner = self.parse_class_open()?;
                stack.push(frame);
                frame = inner;
                continue;
            }
            if c == ']' {
                let start = frame.start;
                let set = self.finish_class_operand(frame.union, frame.pending, start)?;
                self.bump();
                let class = ClassBracketed {
                    span: self.span(start, self.pos),
                    negated: frame.negated,
                    set: set.set,
                };
                match stack.pop() {
                    None => return Ok((class, set.height)),
                    Some(outer) => {
                        frame = outer;
                        let height = self.check_height(set.height + 1, start)?;
                        frame
                            .union
                            .push(ClassSetItem::Bracketed(Box::new(class)), height);
                    }
                }
                continue;
            }
            let item = self.parse_class_range(frame.start, frame.open_end)?;
            frame.union.push(item, 0);
        }
    }

    fn verbatim(&self, c: char) -> Literal {
        Literal {
            span: self.span(self.pos, self.pos + 1),
            kind: LiteralKind::Verbatim,
            c,
        }
    }

    /// The items read so far as one set, joined to the pending operator's left side.
    fn finish_class_operand(
        &self,
        mut union: Items<ClassSetItem>,
        pending: Option<(ClassSetOpKind, SetNode)>,
        start: usize,
    ) -> Result<SetNode, Error> {
        let rhs = if union.items.len() <= 1 {
            let height = union.max_height();
            let item = match union.items.pop() {
                Some(item) => item,
                None => ClassSetItem::Empty,
            };
            SetNode {
                set: ClassSetNode::Item(item),
                height,
            }
        } else {
            let height = self.check_height(union.max_height() + 1, start)?;
            SetNode {
                set: ClassSetNode::Item(ClassSetItem::Union(union.items)),
                height,
            }
        };
        match pending {
            None => Ok(rhs),
            Some((kind, lhs)) => {
                let deeper = if lhs.height > rhs.height {
                    lhs.height
                } else {
                    rhs.height
                };
                let height = self.check_height(deeper + 1, start)?;
                Ok(SetNode {
                    set: ClassSetNode::BinaryOp {
                        kind,
                        lhs: Box::new(lhs.set),
                        rhs: Box::new(rhs.set),
                    },
                    height,
                })
            }
        }
    }

    /// One item of a class, or a range of two.
    fn parse_class_range(
        &mut self,
        class_start: usize,
        open_end: usize,
    ) -> Result<ClassSetItem, Error> {
        let unclosed = self.error(ErrorKind::ClassUnclosed, class_start, open_end);
        let first_start = self.pos;
        let first = self.parse_class_item()?;
        let first_end = self.pos;
        self.bump_space();
        if self.is_eof() {
            return Err(unclosed);
        }
        let next = self.peek_space();
        if !self.at('-') || next == Some(']') || next == Some('-') {
            return match first {
                Primitive::Literal(literal) => Ok(ClassSetItem::Literal(literal)),
                Primitive::Perl(class) => Ok(ClassSetItem::Perl(class)),
                Primitive::Unicode(class) => Ok(ClassSetItem::Unicode(class)),
                _ => Err(self.error(ErrorKind::ClassEscapeInvalid, first_start, first_end)),
            };
        }
        if !self.bump_and_bump_space() {
            return Err(unclosed);
        }
        let second_start = self.pos;
        let second = self.parse_class_item()?;
        let second_end = self.pos;
        let low = match first {
            Primitive::Literal(literal) => literal,
            _ => return Err(self.error(ErrorKind::ClassRangeLiteral, first_start, first_end)),
        };
        let high = match second {
            Primitive::Literal(literal) => literal,
            _ => return Err(self.error(ErrorKind::ClassRangeLiteral, second_start, second_end)),
        };
        if low.c > high.c {
            return Err(self.error(ErrorKind::ClassRangeInvalid, first_start, second_end));
        }
        Ok(ClassSetItem::Range(low, high))
    }

    /// One character or escape inside a class. Not at the end of the pattern.
    fn parse_class_item(&mut self) -> Result<Primitive, Error> {
        if self.at('\\') {
            return self.parse_escape();
        }
        let c = match self.cur() {
            Some(c) => c,
            None => return Err(self.error_here(ErrorKind::ClassUnclosed)),
        };
        let literal = self.verbatim(c);
        self.bump();
        Ok(Primitive::Literal(literal))
    }

    /// `[:name:]` or `[:^name:]` at a `[` inside a class. `None`, with the position
    /// unchanged, when the text is anything else.
    fn maybe_parse_ascii_class(&mut self) -> Option<ClassSetItem> {
        let start = self.pos;
        let mut index = start + 1;
        if self.chars.get(index).copied() != Some(':') {
            return None;
        }
        index += 1;
        let mut negated = false;
        if self.chars.get(index).copied() == Some('^') {
            negated = true;
            index += 1;
        }
        let mut name = String::new();
        loop {
            match self.chars.get(index).copied() {
                Some(':') => break,
                Some(c) => {
                    name.push(c);
                    index += 1;
                }
                None => return None,
            }
        }
        if self.chars.get(index + 1).copied() != Some(']') {
            return None;
        }
        let kind = ClassAsciiKind::from_name(&name)?;
        self.pos = index + 2;
        Some(ClassSetItem::Ascii {
            span: self.span(start, self.pos),
            kind,
            negated,
        })
    }
}

fn primitive_into_ast(primitive: Primitive) -> Ast {
    match primitive {
        Primitive::Literal(literal) => Ast::Literal(literal),
        Primitive::Assertion(kind) => Ast::Assertion(kind),
        Primitive::Dot(span) => Ast::Dot(span),
        Primitive::Perl(class) => Ast::ClassPerl(class),
        Primitive::Unicode(class) => Ast::ClassUnicode(class),
    }
}

/// The text between the braces of `\p{..}`, cut at `!=`, `:` or `=`.
fn split_property(text: &str) -> ClassUnicodeKind {
    let chars: Vec<char> = text.chars().collect();
    let mut not_equal_at: Option<usize> = None;
    let mut colon_at: Option<usize> = None;
    let mut equal_at: Option<usize> = None;
    for i in 0..chars.len() {
        let c = chars[i];
        if c == '!' && chars.get(i + 1).copied() == Some('=') && not_equal_at.is_none() {
            not_equal_at = Some(i);
        }
        if c == ':' && colon_at.is_none() {
            colon_at = Some(i);
        }
        if c == '=' && equal_at.is_none() {
            equal_at = Some(i);
        }
    }
    let (cut, width, not_equal) = if let Some(i) = not_equal_at {
        (i, 2usize, true)
    } else if let Some(i) = colon_at {
        (i, 1usize, false)
    } else if let Some(i) = equal_at {
        (i, 1usize, false)
    } else {
        return ClassUnicodeKind::Named(text.to_string());
    };
    let mut name = String::new();
    let mut value = String::new();
    for i in 0..chars.len() {
        if i < cut {
            name.push(chars[i]);
        } else if i >= cut + width {
            value.push(chars[i]);
        }
    }
    ClassUnicodeKind::NamedValue {
        name,
        value,
        not_equal,
    }
}
