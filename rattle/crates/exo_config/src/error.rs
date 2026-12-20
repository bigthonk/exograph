//! A TOML error with its place, and the text `toml` 1.2 prints for it.

/// A range of bytes of the document.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Span {
    pub start: usize,
    pub end: usize,
}

impl Span {
    pub fn new(start: usize, end: usize) -> Span {
        Span { start, end }
    }

    /// The empty span at the start of this one.
    pub fn before(&self) -> Span {
        Span::new(self.start, self.start)
    }

    /// The empty span at the end of this one.
    pub fn after(&self) -> Span {
        Span::new(self.end, self.end)
    }

    /// From the start of this span to the end of `after`.
    pub fn append(&self, after: Span) -> Span {
        Span::new(self.start, after.end)
    }

    /// This span moved `offset` bytes to the right.
    pub fn rebase(&self, offset: usize) -> Span {
        Span::new(
            self.start.saturating_add(offset),
            self.end.saturating_add(offset),
        )
    }
}

/// One thing a parser wanted where it found something else.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Expected {
    /// The exact text.
    Literal(&'static str),
    /// What it is called.
    Description(&'static str),
}

/// Why a document is not the TOML this crate reads, or not the configuration.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TomlError {
    message: String,
    span: Option<Span>,
}

fn all_ascii_control(text: &str) -> bool {
    for b in text.as_bytes() {
        if !b.is_ascii_control() {
            return false;
        }
    }
    true
}

fn render_literal(literal: &str) -> String {
    if literal == "\n" {
        return "newline".to_string();
    }
    if literal == "`" {
        return "'`'".to_string();
    }
    if all_ascii_control(literal) {
        return format!("`{}`", literal.escape_debug());
    }
    format!("`{literal}`")
}

impl TomlError {
    /// An error with `message` as it stands.
    pub fn custom(message: String, span: Option<Span>) -> TomlError {
        TomlError { message, span }
    }

    /// A parser's error: what is wrong, what was wanted (`None`: not said; an empty
    /// list: nothing), and where.
    pub fn parse(description: &str, expected: Option<&[Expected]>, unexpected: Span) -> TomlError {
        let mut message = String::from(description);
        if let Some(list) = expected {
            message.push_str(", expected ");
            if list.is_empty() {
                message.push_str("nothing");
            }
            for (i, item) in list.iter().enumerate() {
                if i != 0 {
                    message.push_str(", ");
                }
                match item {
                    Expected::Literal(text) => message.push_str(&render_literal(text)),
                    Expected::Description(text) => message.push_str(text),
                }
            }
        }
        TomlError {
            message,
            span: Some(unexpected),
        }
    }

    /// The message without the place.
    pub fn message(&self) -> &str {
        &self.message
    }

    /// Where in the document, when the error has a place.
    pub fn span(&self) -> Option<Span> {
        self.span
    }

    /// Gives the error a place if it has none.
    pub fn or_span(mut self, span: Span) -> TomlError {
        if self.span.is_none() {
            self.span = Some(span);
        }
        self
    }

    /// Line and column of the error, both from 1, counted as `toml` counts them.
    pub fn line_column(&self, input: &str) -> Option<(usize, usize)> {
        match self.span {
            Some(span) => {
                let (line, column) = translate_position(input.as_bytes(), span.start);
                Some((line.saturating_add(1), column.saturating_add(1)))
            }
            None => None,
        }
    }

    /// The error as `toml` prints it for the document `input`: the line and column,
    /// the line itself with the place marked, and the message. Ends with a line break.
    pub fn render(&self, input: &str) -> String {
        let mut out = String::new();
        if let Some(span) = self.span {
            let (line, column) = translate_position(input.as_bytes(), span.start);
            let line_num = line.saturating_add(1);
            let col_num = column.saturating_add(1);
            let number = line_num.to_string();
            let gutter = number.len();
            let content = nth_line(input, line);
            let mut highlight_len = span.end.saturating_sub(span.start);
            let room = content.len().saturating_sub(column);
            if room < highlight_len {
                highlight_len = room;
            }
            out.push_str(&format!(
                "TOML parse error at line {line_num}, column {col_num}\n"
            ));
            push_spaces(&mut out, gutter.saturating_add(1));
            out.push_str("|\n");
            out.push_str(&number);
            out.push_str(" | ");
            out.push_str(content);
            out.push('\n');
            push_spaces(&mut out, gutter.saturating_add(1));
            out.push('|');
            push_spaces(&mut out, column.saturating_add(1));
            out.push('^');
            let mut i = 1;
            while i < highlight_len {
                out.push('^');
                i += 1;
            }
            out.push('\n');
        }
        out.push_str(&self.message);
        out.push('\n');
        out
    }
}

fn push_spaces(out: &mut String, count: usize) {
    let mut i = 0;
    while i < count {
        out.push(' ');
        i += 1;
    }
}

/// Line `line` (from 0) of `input`, without its line feed. Empty past the end.
fn nth_line(input: &str, line: usize) -> &str {
    let mut seen = 0;
    for part in input.split('\n') {
        if seen == line {
            return part;
        }
        seen += 1;
    }
    ""
}

/// Line and column, both from 0, of byte `index`: the column counts characters, and an
/// index past the end counts on from the last byte.
fn translate_position(input: &[u8], index: usize) -> (usize, usize) {
    if input.is_empty() {
        return (0, index);
    }
    let last = input.len() - 1;
    let safe_index = if index < last { index } else { last };
    let column_offset = index - safe_index;
    let index = safe_index;

    let mut line_start = 0;
    let mut line = 0;
    let mut i = 0;
    while i < index {
        if input[i] == b'\n' {
            line_start = i + 1;
            line += 1;
        }
        i += 1;
    }
    let column = match input.get(line_start..index + 1) {
        Some(bytes) => match std::str::from_utf8(bytes) {
            Ok(text) => text.chars().count().saturating_sub(1),
            Err(_) => index - line_start,
        },
        None => 0,
    };
    (line, column.saturating_add(column_offset))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn positions_as_toml_counts_them() {
        assert_eq!(translate_position(b"", 0), (0, 0));
        assert_eq!(translate_position(b"Hello", 0), (0, 0));
        assert_eq!(translate_position(b"Hello", 4), (0, 4));
        assert_eq!(translate_position(b"Hello", 5), (0, 5));
        assert_eq!(translate_position(b"Hello\nWorld\n", 2), (0, 2));
        assert_eq!(translate_position(b"Hello\nWorld\n", 5), (0, 5));
        assert_eq!(translate_position(b"Hello\nWorld\n", 6), (1, 0));
        assert_eq!(translate_position(b"Hello\nWorld\n", 8), (1, 2));
        // Characters, not bytes; and a place inside a character falls back to bytes.
        assert_eq!(translate_position("é = 1".as_bytes(), 3), (0, 2));
        assert_eq!(translate_position("é = 1".as_bytes(), 0), (0, 0));
    }

    #[test]
    fn rendering() {
        let e = TomlError::parse(
            "string values must be quoted",
            Some(&[Expected::Description("literal string")]),
            Span::new(15, 15),
        );
        assert_eq!(
            e.render("schema = 2\na = \n"),
            "TOML parse error at line 2, column 5\n  |\n2 | a = \n  |     ^\nstring values must be quoted, expected literal string\n"
        );
        assert_eq!(e.line_column("schema = 2\na = \n"), Some((2, 5)));
        let wide = TomlError::custom("unknown field `colour`".to_string(), Some(Span::new(0, 6)));
        assert_eq!(
            wide.render("colour = 1\n"),
            "TOML parse error at line 1, column 1\n  |\n1 | colour = 1\n  | ^^^^^^\nunknown field `colour`\n"
        );
        let nowhere = TomlError::custom("recursion limit".to_string(), None);
        assert_eq!(nowhere.render("x"), "recursion limit\n");
        assert_eq!(nowhere.line_column("x"), None);
    }

    #[test]
    fn expectations() {
        let at = Span::new(0, 0);
        assert_eq!(
            TomlError::parse("extra `=`", Some(&[]), at).message(),
            "extra `=`, expected nothing"
        );
        assert_eq!(
            TomlError::parse(
                "unexpected key or value",
                Some(&[Expected::Literal("\n"), Expected::Literal("#")]),
                at
            )
            .message(),
            "unexpected key or value, expected newline, `#`"
        );
        assert_eq!(
            TomlError::parse("duplicate key", None, at).message(),
            "duplicate key"
        );
    }
}
