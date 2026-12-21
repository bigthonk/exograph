//! The grammar: tokens to events, as `toml_parser` 1.1's `parse_document` gives them
//! through its whitespace check and its recursion guard.
//!
//! `toml_parser` goes on after an error to find more; `toml` reports only the first.
//! This parser stops at the first error it would report, so every function here returns
//! `Err` with that error. Where `toml_parser` recovers *without* reporting (a table
//! header with no key and no `]`), the same recovery is done here, because the
//! reported error then comes from the later pass, after anything this pass finds.

use crate::error::{Expected, Span, TomlError};
use crate::lexer::{Token, TokenKind};

/// How deep arrays and inline tables may nest, and how many keys a dotted key may
/// have before the guard refuses: `toml`'s limit.
pub const DEPTH_LIMIT: u32 = 80;

/// How the text of a key or a scalar is written.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Encoding {
    /// Bare: an unquoted key, a number, a date, `true`.
    Bare,
    LiteralString,
    BasicString,
    MlLiteralString,
    MlBasicString,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EventKind {
    StdTableOpen,
    StdTableClose,
    ArrayTableOpen,
    ArrayTableClose,
    InlineTableOpen,
    InlineTableClose,
    ArrayOpen,
    ArrayClose,
    SimpleKey,
    KeySep,
    KeyValSep,
    Scalar,
    ValueSep,
    Whitespace,
    Comment,
    Newline,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Event {
    pub kind: EventKind,
    pub encoding: Encoding,
    pub span: Span,
}

type Step = Result<(), TomlError>;

fn fail(description: &str, expected: &[Expected], unexpected: Span) -> TomlError {
    TomlError::parse(description, Some(expected), unexpected)
}

fn encoding_of(kind: TokenKind) -> Encoding {
    match kind {
        TokenKind::LiteralString => Encoding::LiteralString,
        TokenKind::BasicString => Encoding::BasicString,
        TokenKind::MlLiteralString => Encoding::MlLiteralString,
        TokenKind::MlBasicString => Encoding::MlBasicString,
        _ => Encoding::Bare,
    }
}

fn is_string(kind: TokenKind) -> bool {
    matches!(
        kind,
        TokenKind::LiteralString
            | TokenKind::BasicString
            | TokenKind::MlLiteralString
            | TokenKind::MlBasicString
    )
}

/// What an inline table wants next.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Needs {
    Key,
    Equals,
    Value,
    Comma,
}

impl Needs {
    fn expected(self) -> &'static [Expected] {
        match self {
            Needs::Key => &[Expected::Description("key")],
            Needs::Equals => &[Expected::Literal("=")],
            Needs::Value => &[Expected::Description("value")],
            Needs::Comma => &[Expected::Literal(",")],
        }
    }
}

struct Parser<'a> {
    input: &'a [u8],
    tokens: &'a [Token],
    at: usize,
    events: Vec<Event>,
    /// Open arrays and inline tables.
    depth: u32,
    /// Keys seen since the last `=` or `]`.
    key_depth: u64,
}

const EOF: Token = Token {
    kind: TokenKind::Eof,
    span: Span { start: 0, end: 0 },
};

impl<'a> Parser<'a> {
    fn next(&mut self) -> Option<Token> {
        match self.tokens.get(self.at) {
            Some(token) => {
                self.at += 1;
                Some(*token)
            }
            None => None,
        }
    }

    fn peek(&self) -> Option<Token> {
        self.tokens.get(self.at).copied()
    }

    fn peek_kind(&self, ahead: usize) -> Option<TokenKind> {
        match self.tokens.get(self.at.saturating_add(ahead)) {
            Some(token) => Some(token.kind),
            None => None,
        }
    }

    fn next_if(&mut self, kind: TokenKind) -> Option<Token> {
        match self.peek() {
            Some(token) => {
                if token.kind == kind {
                    self.at += 1;
                    Some(token)
                } else {
                    None
                }
            }
            None => None,
        }
    }

    fn unread(&mut self) {
        self.at = self.at.saturating_sub(1);
    }

    /// The span of the last token read that is not white space, a comment, a line
    /// break or the end.
    fn previous_span(&self) -> Span {
        let mut i = self.at;
        while i > 0 {
            i -= 1;
            if let Some(token) = self.tokens.get(i) {
                match token.kind {
                    TokenKind::Whitespace
                    | TokenKind::Comment
                    | TokenKind::Newline
                    | TokenKind::Eof => {}
                    _ => return token.span,
                }
            }
        }
        Span::default()
    }

    fn push(&mut self, kind: EventKind, encoding: Encoding, span: Span) {
        self.events.push(Event {
            kind,
            encoding,
            span,
        });
    }

    fn plain(&mut self, kind: EventKind, span: Span) {
        self.push(kind, Encoding::Bare, span);
    }

    // What the guard and the whitespace check do on the way to the event list.

    fn simple_key(&mut self, span: Span, encoding: Encoding) -> Step {
        let depth = self.key_depth;
        self.key_depth = self.key_depth.saturating_add(1);
        if depth > u64::from(DEPTH_LIMIT) {
            return Err(depth_error(span));
        }
        self.push(EventKind::SimpleKey, encoding, span);
        Ok(())
    }

    fn key_sep(&mut self, span: Span) {
        // Past the limit the guard drops the separator; the key after it is refused.
        if self.key_depth <= u64::from(DEPTH_LIMIT) {
            self.plain(EventKind::KeySep, span);
        }
    }

    fn key_val_sep(&mut self, span: Span) {
        self.key_depth = 0;
        self.plain(EventKind::KeyValSep, span);
    }

    fn open(&mut self, kind: EventKind, span: Span) -> Step {
        self.plain(kind, span);
        self.depth = self.depth.saturating_add(1);
        if self.depth > DEPTH_LIMIT {
            return Err(depth_error(span));
        }
        Ok(())
    }

    fn close(&mut self, kind: EventKind, span: Span) {
        self.depth = self.depth.saturating_sub(1);
        self.plain(kind, span);
    }

    fn comment(&mut self, span: Span) -> Step {
        let bytes = match self.input.get(span.start..span.end) {
            Some(bytes) => bytes,
            None => &[],
        };
        for (i, b) in bytes.iter().enumerate() {
            let ok = *b == 0x09 || (0x20..=0x7E).contains(b) || *b >= 0x80;
            if !ok {
                let at = span.start.saturating_add(i);
                return Err(fail(
                    "invalid comment character",
                    &[Expected::Description("printable characters")],
                    Span::new(at, at),
                ));
            }
        }
        self.plain(EventKind::Comment, span);
        Ok(())
    }

    fn newline(&mut self, span: Span) -> Step {
        if self.input.get(span.start..span.end) == Some(b"\r") {
            return Err(fail(
                "carriage return must be followed by newline",
                &[Expected::Literal("\n")],
                span.after(),
            ));
        }
        self.plain(EventKind::Newline, span);
        Ok(())
    }

    fn opt_whitespace(&mut self) {
        if let Some(token) = self.next_if(TokenKind::Whitespace) {
            self.plain(EventKind::Whitespace, token.span);
        }
    }

    // The grammar.

    fn document(&mut self) -> Step {
        while let Some(token) = self.next() {
            match token.kind {
                TokenKind::LeftSquare => self.on_table(token)?,
                TokenKind::RightSquare => {
                    return Err(fail(
                        "missing table open",
                        &[Expected::Literal("[")],
                        token.span.before(),
                    ));
                }
                TokenKind::LiteralString
                | TokenKind::BasicString
                | TokenKind::MlLiteralString
                | TokenKind::MlBasicString
                | TokenKind::Atom => {
                    self.simple_key(token.span, encoding_of(token.kind))?;
                    self.rest_of_expression("key with no value")?;
                }
                TokenKind::Equals => {
                    self.simple_key(token.span.before(), Encoding::Bare)?;
                    self.key_value_from(token)?;
                }
                TokenKind::Dot => {
                    self.simple_key(token.span.before(), Encoding::Bare)?;
                    self.unread();
                    self.rest_of_expression("missing value for key")?;
                }
                TokenKind::Comma | TokenKind::RightCurly | TokenKind::LeftCurly => {
                    return Err(fail(
                        "invalid key-value pair",
                        &[Expected::Description("key")],
                        token.span.before(),
                    ));
                }
                TokenKind::Whitespace => self.plain(EventKind::Whitespace, token.span),
                TokenKind::Newline => self.newline(token.span)?,
                TokenKind::Comment => self.on_comment(token)?,
                TokenKind::Eof => break,
            }
        }
        Ok(())
    }

    /// After the first key of a key-value line: more keys, `=`, the value, the end of
    /// the line.
    fn rest_of_expression(&mut self, no_equals: &str) -> Step {
        self.opt_dot_keys()?;
        self.opt_whitespace();
        match self.next_if(TokenKind::Equals) {
            Some(eq) => self.key_value_from(eq),
            None => {
                let peek = match self.peek() {
                    Some(token) => token,
                    None => EOF,
                };
                Err(fail(
                    no_equals,
                    &[Expected::Literal("=")],
                    peek.span.before(),
                ))
            }
        }
    }

    fn key_value_from(&mut self, eq: Token) -> Step {
        self.key_val_sep(eq.span);
        self.opt_whitespace();
        self.value()?;
        self.ws_comment_newline()
    }

    fn on_table(&mut self, open: Token) -> Step {
        let is_array = match self.next_if(TokenKind::LeftSquare) {
            Some(second) => {
                self.plain(EventKind::ArrayTableOpen, open.span.append(second.span));
                true
            }
            None => {
                self.plain(EventKind::StdTableOpen, open.span);
                false
            }
        };
        self.opt_whitespace();
        let valid_key = self.key()?;
        self.opt_whitespace();
        let mut success = false;
        match self.next_if(TokenKind::RightSquare) {
            Some(close) => {
                if is_array {
                    match self.next_if(TokenKind::RightSquare) {
                        Some(second) => {
                            self.key_depth = 0;
                            self.plain(EventKind::ArrayTableClose, close.span.append(second.span));
                            success = true;
                        }
                        None => {
                            return Err(fail(
                                "unclosed array table",
                                &[Expected::Literal("]")],
                                close.span.after(),
                            ));
                        }
                    }
                } else {
                    self.key_depth = 0;
                    self.plain(EventKind::StdTableClose, close.span);
                    success = true;
                }
            }
            None => {
                if valid_key {
                    let last = self.last_before_whitespace(open);
                    if is_array {
                        return Err(fail(
                            "unclosed array table",
                            &[Expected::Literal("]]")],
                            last.after(),
                        ));
                    }
                    return Err(fail(
                        "unclosed table",
                        &[Expected::Literal("]")],
                        last.after(),
                    ));
                }
            }
        }
        if success {
            self.ws_comment_newline()
        } else {
            // A header with no key and no `]`: nothing is reported here. The key that
            // was made up for it is refused when it is read.
            self.ignore_to_newline()
        }
    }

    /// The span of the last token read that is not white space, or of `open`.
    fn last_before_whitespace(&self, open: Token) -> Span {
        let mut i = self.at;
        while i > 0 {
            i -= 1;
            if let Some(token) = self.tokens.get(i) {
                if token.kind != TokenKind::Whitespace {
                    return token.span;
                }
            }
        }
        open.span
    }

    /// The key of a table header. False when there was none, or it ended in a dot.
    fn key(&mut self) -> Result<bool, TomlError> {
        while let Some(token) = self.next() {
            match token.kind {
                TokenKind::RightSquare
                | TokenKind::Comment
                | TokenKind::Equals
                | TokenKind::Comma
                | TokenKind::LeftSquare
                | TokenKind::LeftCurly
                | TokenKind::RightCurly
                | TokenKind::Newline
                | TokenKind::Eof => {
                    self.simple_key(token.span.before(), Encoding::Bare)?;
                    self.unread();
                    return Ok(false);
                }
                TokenKind::Whitespace => {
                    self.plain(EventKind::Whitespace, token.span);
                }
                TokenKind::Dot => {
                    self.simple_key(token.span.before(), Encoding::Bare)?;
                    self.key_sep(token.span);
                }
                TokenKind::LiteralString
                | TokenKind::BasicString
                | TokenKind::MlLiteralString
                | TokenKind::MlBasicString
                | TokenKind::Atom => {
                    self.simple_key(token.span, encoding_of(token.kind))?;
                    return self.opt_dot_keys();
                }
            }
        }
        let previous = self.previous_span();
        Err(fail(
            "invalid table",
            &[Expected::Description("key")],
            previous.after(),
        ))
    }

    /// `. key` any number of times. False when a dot had no key after it.
    fn opt_dot_keys(&mut self) -> Result<bool, TomlError> {
        self.opt_whitespace();
        while let Some(dot) = self.next_if(TokenKind::Dot) {
            self.key_sep(dot.span);
            let mut found = false;
            while let Some(token) = self.next() {
                match token.kind {
                    TokenKind::Equals
                    | TokenKind::Comma
                    | TokenKind::LeftSquare
                    | TokenKind::RightSquare
                    | TokenKind::LeftCurly
                    | TokenKind::RightCurly
                    | TokenKind::Comment
                    | TokenKind::Newline
                    | TokenKind::Eof => {
                        self.simple_key(token.span.before(), Encoding::Bare)?;
                        self.unread();
                        return Ok(false);
                    }
                    TokenKind::Whitespace => {
                        self.plain(EventKind::Whitespace, token.span);
                    }
                    TokenKind::Dot => {
                        self.simple_key(token.span.before(), Encoding::Bare)?;
                        self.key_sep(token.span);
                    }
                    TokenKind::LiteralString
                    | TokenKind::BasicString
                    | TokenKind::MlLiteralString
                    | TokenKind::MlBasicString
                    | TokenKind::Atom => {
                        self.simple_key(token.span, encoding_of(token.kind))?;
                        self.opt_whitespace();
                        found = true;
                        break;
                    }
                }
            }
            if !found {
                self.simple_key(dot.span.after(), Encoding::Bare)?;
            }
        }
        Ok(true)
    }

    fn value(&mut self) -> Step {
        let token = match self.next() {
            Some(token) => token,
            None => {
                let previous = self.previous_span();
                return Err(fail(
                    "missing value",
                    &[Expected::Description("value")],
                    previous.after(),
                ));
            }
        };
        match token.kind {
            TokenKind::Equals => Err(fail("extra `=`", &[], token.span)),
            TokenKind::Comment
            | TokenKind::Comma
            | TokenKind::Newline
            | TokenKind::Eof
            | TokenKind::Whitespace => {
                // No value: an empty one is made up, and refused when it is read.
                self.push(EventKind::Scalar, Encoding::Bare, token.span.before());
                self.unread();
                Ok(())
            }
            TokenKind::LeftCurly => self.on_inline_table_open(token),
            TokenKind::RightCurly => Err(fail(
                "missing inline table opening",
                &[Expected::Literal("{")],
                token.span.before(),
            )),
            TokenKind::LeftSquare => self.on_array_open(token),
            TokenKind::RightSquare => Err(fail(
                "missing array opening",
                &[Expected::Literal("[")],
                token.span.before(),
            )),
            TokenKind::LiteralString
            | TokenKind::BasicString
            | TokenKind::MlLiteralString
            | TokenKind::MlBasicString
            | TokenKind::Dot
            | TokenKind::Atom => {
                self.on_scalar(token);
                Ok(())
            }
        }
    }

    /// One scalar. A bare one takes the atoms and dots that follow, and an atom after
    /// one run of white space (a date, a space, a time).
    fn on_scalar(&mut self, scalar: Token) {
        let mut span = scalar.span;
        if !is_string(scalar.kind) {
            loop {
                match self.peek_kind(0) {
                    Some(TokenKind::Dot) | Some(TokenKind::Atom) => {
                        if let Some(token) = self.next() {
                            span = span.append(token.span);
                        }
                    }
                    Some(TokenKind::Whitespace) => {
                        if self.peek_kind(1) != Some(TokenKind::Atom) {
                            break;
                        }
                        let _ = self.next();
                        if let Some(token) = self.next() {
                            span = span.append(token.span);
                        }
                    }
                    _ => break,
                }
            }
        }
        self.push(EventKind::Scalar, encoding_of(scalar.kind), span);
    }

    fn missing_comma(&self, needs_comma: bool, token: Token) -> Step {
        if needs_comma {
            return Err(fail(
                "missing comma between array elements",
                &[Expected::Literal(",")],
                token.span.before(),
            ));
        }
        Ok(())
    }

    fn on_array_open(&mut self, open: Token) -> Step {
        self.open(EventKind::ArrayOpen, open.span)?;
        let mut needs_comma = false;
        while let Some(token) = self.next() {
            match token.kind {
                TokenKind::Comment => self.on_comment(token)?,
                TokenKind::Whitespace => self.plain(EventKind::Whitespace, token.span),
                TokenKind::Newline => self.newline(token.span)?,
                TokenKind::Eof => break,
                TokenKind::Comma => {
                    if !needs_comma {
                        return Err(fail(
                            "extra comma in array",
                            &[Expected::Description("value")],
                            token.span,
                        ));
                    }
                    self.plain(EventKind::ValueSep, token.span);
                    needs_comma = false;
                }
                TokenKind::Equals => {
                    return Err(fail(
                        "unexpected `=` in array",
                        &[Expected::Description("value"), Expected::Literal("]")],
                        token.span,
                    ));
                }
                TokenKind::LeftCurly => {
                    self.missing_comma(needs_comma, token)?;
                    self.on_inline_table_open(token)?;
                    needs_comma = true;
                }
                TokenKind::RightCurly => {
                    self.missing_comma(needs_comma, token)?;
                    return Err(fail(
                        "missing inline table opening",
                        &[Expected::Literal("{")],
                        token.span.before(),
                    ));
                }
                TokenKind::LeftSquare => {
                    self.missing_comma(needs_comma, token)?;
                    self.on_array_open(token)?;
                    needs_comma = true;
                }
                TokenKind::RightSquare => {
                    self.close(EventKind::ArrayClose, token.span);
                    return Ok(());
                }
                TokenKind::LiteralString
                | TokenKind::BasicString
                | TokenKind::MlLiteralString
                | TokenKind::MlBasicString
                | TokenKind::Dot
                | TokenKind::Atom => {
                    self.missing_comma(needs_comma, token)?;
                    self.on_scalar(token);
                    needs_comma = true;
                }
            }
        }
        let previous = self.previous_span();
        Err(fail(
            "unclosed array",
            &[Expected::Literal("]")],
            previous.after(),
        ))
    }

    fn on_inline_table_open(&mut self, open: Token) -> Step {
        self.open(EventKind::InlineTableOpen, open.span)?;
        let mut state = Needs::Key;
        while let Some(token) = self.next() {
            let before = token.span.before();
            match token.kind {
                TokenKind::Comment => self.on_comment(token)?,
                TokenKind::Whitespace => self.plain(EventKind::Whitespace, token.span),
                TokenKind::Newline => self.newline(token.span)?,
                TokenKind::Eof => break,
                TokenKind::Comma => {
                    if state != Needs::Comma {
                        return Err(fail(
                            "extra comma in inline table",
                            state.expected(),
                            before,
                        ));
                    }
                    self.plain(EventKind::ValueSep, token.span);
                    state = Needs::Key;
                }
                TokenKind::Equals => match state {
                    Needs::Key => {
                        self.simple_key(before, Encoding::Bare)?;
                        self.key_val_sep(token.span);
                        state = Needs::Value;
                    }
                    Needs::Equals => {
                        self.key_val_sep(token.span);
                        state = Needs::Value;
                    }
                    Needs::Value | Needs::Comma => {
                        return Err(fail(
                            "extra assignment between key-value pairs",
                            state.expected(),
                            before,
                        ));
                    }
                },
                TokenKind::LeftCurly | TokenKind::LeftSquare => match state {
                    Needs::Key | Needs::Comma => {
                        return Err(fail(
                            "missing key for inline table element",
                            state.expected(),
                            before,
                        ));
                    }
                    Needs::Equals => {
                        return Err(fail(
                            "missing assignment between key-value pairs",
                            state.expected(),
                            before,
                        ));
                    }
                    Needs::Value => {
                        if token.kind == TokenKind::LeftCurly {
                            self.on_inline_table_open(token)?;
                        } else {
                            self.on_array_open(token)?;
                        }
                        state = Needs::Comma;
                    }
                },
                TokenKind::RightCurly => {
                    // A key with no `=` or no value gets an empty literal string, which
                    // is refused when it is read.
                    match state {
                        Needs::Equals => {
                            self.key_val_sep(before);
                            self.push(EventKind::Scalar, Encoding::LiteralString, before);
                        }
                        Needs::Value => {
                            self.push(EventKind::Scalar, Encoding::LiteralString, before);
                        }
                        Needs::Key | Needs::Comma => {}
                    }
                    self.close(EventKind::InlineTableClose, token.span);
                    return Ok(());
                }
                TokenKind::RightSquare => match state {
                    Needs::Value => {
                        return Err(fail(
                            "missing array opening",
                            &[Expected::Literal("[")],
                            before,
                        ));
                    }
                    Needs::Key | Needs::Equals | Needs::Comma => {
                        return Err(fail(
                            "invalid inline table element",
                            state.expected(),
                            before,
                        ));
                    }
                },
                TokenKind::LiteralString
                | TokenKind::BasicString
                | TokenKind::MlLiteralString
                | TokenKind::MlBasicString
                | TokenKind::Dot
                | TokenKind::Atom => match state {
                    Needs::Key => {
                        if token.kind == TokenKind::Dot {
                            self.simple_key(before, Encoding::Bare)?;
                            self.unread();
                        } else {
                            self.simple_key(token.span, encoding_of(token.kind))?;
                        }
                        self.opt_dot_keys()?;
                        state = Needs::Equals;
                    }
                    Needs::Equals => {
                        return Err(fail(
                            "missing assignment between key-value pairs",
                            state.expected(),
                            before,
                        ));
                    }
                    Needs::Value => {
                        self.on_scalar(token);
                        state = Needs::Comma;
                    }
                    Needs::Comma => {
                        return Err(fail(
                            "missing comma between key-value pairs",
                            state.expected(),
                            before,
                        ));
                    }
                },
            }
        }
        let previous = self.previous_span();
        Err(fail(
            "unclosed inline table",
            &[Expected::Literal("}")],
            previous.after(),
        ))
    }

    /// What may follow a value or a table header on its line.
    fn ws_comment_newline(&mut self) -> Step {
        while let Some(token) = self.next() {
            match token.kind {
                TokenKind::Comment => return self.on_comment(token),
                TokenKind::Whitespace => self.plain(EventKind::Whitespace, token.span),
                TokenKind::Newline => return self.newline(token.span),
                TokenKind::Eof => return Ok(()),
                _ => {
                    return Err(fail(
                        "unexpected key or value",
                        &[Expected::Literal("\n"), Expected::Literal("#")],
                        token.span.before(),
                    ));
                }
            }
        }
        Ok(())
    }

    fn on_comment(&mut self, comment: Token) -> Step {
        self.comment(comment.span)?;
        match self.next() {
            Some(token) => match token.kind {
                TokenKind::Newline => self.newline(token.span),
                TokenKind::Eof => Ok(()),
                // The lexer ends a comment only at a line break or the end.
                _ => Err(fail(
                    "unexpected content between comment and newline",
                    &[Expected::Literal("\n")],
                    token.span.before(),
                )),
            },
            None => Ok(()),
        }
    }

    /// Skips the rest of a line that was given up on without a report.
    fn ignore_to_newline(&mut self) -> Step {
        while let Some(token) = self.next() {
            match token.kind {
                TokenKind::Comment => return self.on_comment(token),
                TokenKind::Whitespace => self.plain(EventKind::Whitespace, token.span),
                TokenKind::Newline => return self.newline(token.span),
                TokenKind::Eof => return Ok(()),
                _ => {}
            }
        }
        Ok(())
    }
}

fn depth_error(span: Span) -> TomlError {
    TomlError::parse(
        "cannot recurse further; max recursion depth met",
        None,
        span,
    )
}

/// The events of a document, or the first error of the grammar.
pub fn parse_events(input: &str, tokens: &[Token]) -> Result<Vec<Event>, TomlError> {
    let mut parser = Parser {
        input: input.as_bytes(),
        tokens,
        at: 0,
        events: Vec::with_capacity(tokens.len()),
        depth: 0,
        key_depth: 0,
    };
    parser.document()?;
    Ok(parser.events)
}
