//! Errors of parsing and compiling a pattern.
//!
//! The wording of the syntax errors and the layout of the message (the pattern, a line
//! of carets under the offending part, then `error: ...`) follow the `regex` crate, so
//! that a caller who prints the error shows what the Rust reference shows.

use std::fmt;

/// What is wrong with a pattern.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ErrorKind {
    /// More capture groups than fit in a `u32`.
    CaptureLimitExceeded,
    /// An escape that is not a single character inside a class, as `[\b]`.
    ClassEscapeInvalid,
    /// A class range whose start is after its end, as `[z-a]`.
    ClassRangeInvalid,
    /// A class range with a class as a bound, as `[a-\d]`.
    ClassRangeLiteral,
    /// A `[` without its `]`.
    ClassUnclosed,
    /// A missing number.
    DecimalEmpty,
    /// A number that does not fit in 32 bits.
    DecimalInvalid,
    /// `\x{}`.
    EscapeHexEmpty,
    /// A hexadecimal escape that is not a Unicode scalar value.
    EscapeHexInvalid,
    /// A character that is not a hexadecimal digit in a hexadecimal escape.
    EscapeHexInvalidDigit,
    /// The pattern ends inside an escape.
    EscapeUnexpectedEof,
    /// An escape without a meaning, as `\q`.
    EscapeUnrecognized,
    /// `(?i-)`.
    FlagDanglingNegation,
    /// `(?ii)`.
    FlagDuplicate,
    /// `(?--i)`.
    FlagRepeatedNegation,
    /// The pattern ends inside `(?...`.
    FlagUnexpectedEof,
    /// `(?z)`.
    FlagUnrecognized,
    /// Two groups with one name.
    GroupNameDuplicate,
    /// `(?P<>a)`.
    GroupNameEmpty,
    /// A character that a group name cannot hold.
    GroupNameInvalid,
    /// The pattern ends inside a group name.
    GroupNameUnexpectedEof,
    /// A `(` without its `)`.
    GroupUnclosed,
    /// A `)` without its `(`.
    GroupUnopened,
    /// Groups, repetitions and classes nested deeper than the limit, which is given.
    NestLimitExceeded(u32),
    /// `a{2,1}`.
    RepetitionCountInvalid,
    /// `a{}` or `a{,2}`.
    RepetitionCountDecimalEmpty,
    /// `a{2`.
    RepetitionCountUnclosed,
    /// A repetition operator with nothing to repeat, as `*a`.
    RepetitionMissing,
    /// `\b{start` or `\b{st art}`.
    SpecialWordBoundaryUnclosed,
    /// `\b{foo}`.
    SpecialWordBoundaryUnrecognized,
    /// The pattern ends right after `\b{`.
    SpecialWordOrRepetitionUnexpectedEof,
    /// `\p\`.
    UnicodeClassInvalid,
    /// `\1`.
    UnsupportedBackreference,
    /// `(?=a)` and its kin.
    UnsupportedLookAround,
    /// A Unicode class or a character above `\x7F` in a class where `(?-u)` holds.
    UnicodeNotAllowed,
    /// Where `(?-u)` holds, something that could match a byte that is not UTF-8.
    InvalidUtf8,
    /// `\p{NoSuchClass}`, or a property this engine has no table for.
    UnicodePropertyNotFound,
    /// `\p{sc=NoSuchScript}`.
    UnicodePropertyValueNotFound,
    /// The pattern is longer than the limit, in bytes, which is given.
    PatternTooLong(usize),
    /// The compiled program has more instructions than the limit, which is given.
    ProgramTooBig(usize),
}

/// An error from [`crate::Regex::new`], [`crate::parse`] or [`crate::lower`].
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Error {
    /// Boxed so that a `Result` with this error is one word wide: the parser and the
    /// compiler return many of them from deep in a nested pattern.
    inner: Box<ErrorInner>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct ErrorInner {
    kind: ErrorKind,
    /// The pattern; empty for the two limit errors that are not about one place.
    pattern: String,
    start: usize,
    end: usize,
    aux: Option<(usize, usize)>,
}

impl Error {
    pub(crate) fn new(kind: ErrorKind, pattern: &str, start: usize, end: usize) -> Error {
        Error {
            inner: Box::new(ErrorInner {
                kind,
                pattern: pattern.to_string(),
                start,
                end,
                aux: None,
            }),
        }
    }

    pub(crate) fn with_aux(mut self, start: usize, end: usize) -> Error {
        self.inner.aux = Some((start, end));
        self
    }

    /// An error that is about the whole pattern. The pattern is not kept.
    pub(crate) fn limit(kind: ErrorKind) -> Error {
        Error::new(kind, "", 0, 0)
    }

    /// What is wrong.
    pub fn kind(&self) -> &ErrorKind {
        &self.inner.kind
    }

    /// The part of the pattern the error is about, as a range of byte offsets.
    pub fn span(&self) -> (usize, usize) {
        (self.inner.start, self.inner.end)
    }

    /// The one-line description, without the pattern.
    pub fn message(&self) -> String {
        kind_message(&self.inner.kind)
    }
}

fn kind_message(kind: &ErrorKind) -> String {
    let text = match kind {
        ErrorKind::CaptureLimitExceeded => {
            "exceeded the maximum number of capturing groups (4294967295)"
        }
        ErrorKind::ClassEscapeInvalid => "invalid escape sequence found in character class",
        ErrorKind::ClassRangeInvalid => {
            "invalid character class range, the start must be <= the end"
        }
        ErrorKind::ClassRangeLiteral => "invalid range boundary, must be a literal",
        ErrorKind::ClassUnclosed => "unclosed character class",
        ErrorKind::DecimalEmpty => "decimal literal empty",
        ErrorKind::DecimalInvalid => "decimal literal invalid",
        ErrorKind::EscapeHexEmpty => "hexadecimal literal empty",
        ErrorKind::EscapeHexInvalid => "hexadecimal literal is not a Unicode scalar value",
        ErrorKind::EscapeHexInvalidDigit => "invalid hexadecimal digit",
        ErrorKind::EscapeUnexpectedEof => {
            "incomplete escape sequence, reached end of pattern prematurely"
        }
        ErrorKind::EscapeUnrecognized => "unrecognized escape sequence",
        ErrorKind::FlagDanglingNegation => "dangling flag negation operator",
        ErrorKind::FlagDuplicate => "duplicate flag",
        ErrorKind::FlagRepeatedNegation => "flag negation operator repeated",
        ErrorKind::FlagUnexpectedEof => "expected flag but got end of regex",
        ErrorKind::FlagUnrecognized => "unrecognized flag",
        ErrorKind::GroupNameDuplicate => "duplicate capture group name",
        ErrorKind::GroupNameEmpty => "empty capture group name",
        ErrorKind::GroupNameInvalid => "invalid capture group character",
        ErrorKind::GroupNameUnexpectedEof => "unclosed capture group name",
        ErrorKind::GroupUnclosed => "unclosed group",
        ErrorKind::GroupUnopened => "unopened group",
        ErrorKind::NestLimitExceeded(limit) => {
            return format!("exceed the maximum number of nested parentheses/brackets ({limit})");
        }
        ErrorKind::RepetitionCountInvalid => {
            "invalid repetition count range, the start must be <= the end"
        }
        ErrorKind::RepetitionCountDecimalEmpty => "repetition quantifier expects a valid decimal",
        ErrorKind::RepetitionCountUnclosed => "unclosed counted repetition",
        ErrorKind::RepetitionMissing => "repetition operator missing expression",
        ErrorKind::SpecialWordBoundaryUnclosed => {
            "special word boundary assertion is either unclosed or contains an invalid character"
        }
        ErrorKind::SpecialWordBoundaryUnrecognized => {
            "unrecognized special word boundary assertion, valid choices are: start, end, start-half or end-half"
        }
        ErrorKind::SpecialWordOrRepetitionUnexpectedEof => {
            "found either the beginning of a special word boundary or a bounded repetition on a \\b with an opening brace, but no closing brace"
        }
        ErrorKind::UnicodeClassInvalid => "invalid Unicode character class",
        ErrorKind::UnsupportedBackreference => "backreferences are not supported",
        ErrorKind::UnsupportedLookAround => {
            "look-around, including look-ahead and look-behind, is not supported"
        }
        ErrorKind::UnicodeNotAllowed => "Unicode not allowed here",
        ErrorKind::InvalidUtf8 => "pattern can match invalid UTF-8",
        ErrorKind::UnicodePropertyNotFound => "Unicode property not found",
        ErrorKind::UnicodePropertyValueNotFound => "Unicode property value not found",
        ErrorKind::PatternTooLong(limit) => {
            return format!("the pattern is longer than the limit of {limit} bytes");
        }
        ErrorKind::ProgramTooBig(limit) => {
            return format!("Compiled regex exceeds size limit of {limit} instructions.");
        }
    };
    text.to_string()
}

/// The 1-based line and column (in characters) of a byte offset of the pattern.
fn line_column(pattern: &str, offset: usize) -> (usize, usize) {
    let mut line = 1usize;
    let mut column = 1usize;
    let mut at = 0usize;
    for c in pattern.chars() {
        if at >= offset {
            break;
        }
        if c == '\n' {
            line += 1;
            column = 1;
        } else {
            column += 1;
        }
        at += c.len_utf8();
    }
    (line, column)
}

/// The lines of the pattern as `str::lines` cuts them.
fn lines_of(pattern: &str) -> Vec<String> {
    let mut lines: Vec<String> = Vec::new();
    let mut current = String::new();
    let mut open = false;
    for c in pattern.chars() {
        if c == '\n' {
            if current.ends_with('\r') {
                current.pop();
            }
            lines.push(current);
            current = String::new();
            open = false;
        } else {
            current.push(c);
            open = true;
        }
    }
    if open {
        lines.push(current);
    }
    lines
}

/// One span on one line, as columns.
struct Note {
    line: usize,
    start: usize,
    end: usize,
}

fn push_repeated(out: &mut String, c: char, count: usize) {
    for _ in 0..count {
        out.push(c);
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let message = kind_message(&self.inner.kind);
        match self.inner.kind {
            ErrorKind::PatternTooLong(_) => return f.write_str(&message),
            ErrorKind::ProgramTooBig(_) => return f.write_str(&message),
            _ => {}
        }
        let lines = lines_of(&self.inner.pattern);
        let mut line_count = lines.len();
        if self.inner.pattern.ends_with('\n') {
            line_count += 1;
        }
        let number_width = if line_count <= 1 {
            0
        } else {
            line_count.to_string().len()
        };
        // The spans: the error's own, then the place it refers back to.
        let mut notes: Vec<Note> = Vec::new();
        let mut multi_line: Vec<String> = Vec::new();
        let mut spans: Vec<(usize, usize)> = vec![(self.inner.start, self.inner.end)];
        if let Some(aux) = self.inner.aux {
            spans.push(aux);
        }
        spans.sort_unstable();
        for (start, end) in spans {
            let (start_line, start_column) = line_column(&self.inner.pattern, start);
            let (end_line, end_column) = line_column(&self.inner.pattern, end);
            if start_line == end_line {
                notes.push(Note {
                    line: start_line,
                    start: start_column,
                    end: end_column,
                });
            } else {
                multi_line.push(format!(
                    "on line {} (column {}) through line {} (column {})",
                    start_line,
                    start_column,
                    end_line,
                    end_column.saturating_sub(1)
                ));
            }
        }
        let padding = if number_width == 0 {
            4
        } else {
            2 + number_width
        };
        let mut notated = String::new();
        for (index, line) in lines.iter().enumerate() {
            if number_width > 0 {
                let number = (index + 1).to_string();
                push_repeated(&mut notated, ' ', number_width.saturating_sub(number.len()));
                notated.push_str(&number);
                notated.push_str(": ");
            } else {
                notated.push_str("    ");
            }
            notated.push_str(line);
            notated.push('\n');
            let mut carets = String::new();
            let mut any = false;
            let mut column = 0usize;
            for note in &notes {
                if note.line != index + 1 {
                    continue;
                }
                if !any {
                    push_repeated(&mut carets, ' ', padding);
                    any = true;
                }
                while column < note.start.saturating_sub(1) {
                    carets.push(' ');
                    column += 1;
                }
                let length = note.end.saturating_sub(note.start).max(1);
                push_repeated(&mut carets, '^', length);
                column += length;
            }
            if any {
                notated.push_str(&carets);
                notated.push('\n');
            }
        }
        f.write_str("regex parse error:\n")?;
        if self.inner.pattern.contains('\n') {
            let mut divider = String::new();
            push_repeated(&mut divider, '~', 79);
            f.write_str(&divider)?;
            f.write_str("\n")?;
            f.write_str(&notated)?;
            f.write_str(&divider)?;
            f.write_str("\n")?;
            for note in &multi_line {
                f.write_str(note)?;
                f.write_str("\n")?;
            }
        } else {
            f.write_str(&notated)?;
        }
        f.write_str("error: ")?;
        f.write_str(&message)
    }
}

impl std::error::Error for Error {}
