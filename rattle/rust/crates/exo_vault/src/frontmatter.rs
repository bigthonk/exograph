//! The frontmatter of a note: the subset of YAML that existing tools emit (contract 4.1).
//!
//! Written here, with no YAML dependency. It reads top-level `key: value` pairs whose
//! value is a plain, single-quoted or double-quoted scalar (also when wrapped onto
//! following lines), a block scalar (`|`, `>`), or a list in either form (`[a, b]` or
//! one `- item` per line). Anything else, such as a nested mapping, is skipped without
//! disturbing the keys after it. It never fails: a line it cannot read is ignored.

use std::collections::BTreeMap;

use crate::text::{char_at, indent_of};

/// One top-level value.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Value {
    /// A scalar, unquoted and unfolded. A plain `null`, `~` or empty value is `Null`.
    Scalar(String),
    List(Vec<String>),
    Null,
    /// A nested mapping or another form this reader does not interpret.
    Other,
}

/// The frontmatter block at the top of a note.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Frontmatter {
    /// Top-level keys. When a key is repeated the last one counts.
    pub values: BTreeMap<String, Value>,
    /// Number of lines the block takes, both `---` lines included; 0 when the note has
    /// no frontmatter.
    pub lines: usize,
}

impl Frontmatter {
    /// A scalar as one line of text: whitespace runs collapsed, ends trimmed. `None`
    /// when the key is absent, null, empty or not a scalar.
    pub fn text(&self, key: &str) -> Option<String> {
        match self.values.get(key) {
            Some(Value::Scalar(s)) => {
                let mut one_line = String::new();
                let mut gap = false;
                for c in s.chars() {
                    if c.is_whitespace() {
                        gap = true;
                    } else {
                        if gap && !one_line.is_empty() {
                            one_line.push(' ');
                        }
                        gap = false;
                        one_line.push(c);
                    }
                }
                if one_line.is_empty() {
                    None
                } else {
                    Some(one_line)
                }
            }
            _ => None,
        }
    }
}

fn is_blank(line: &str) -> bool {
    line.trim().is_empty()
}

fn starts_with_space_or_tab(s: &str) -> bool {
    s.starts_with(' ') || s.starts_with('\t')
}

fn closes_the_block(line: &str) -> bool {
    let t = line.trim_end();
    t == "---" || t == "..."
}

/// Reads the frontmatter from the lines of a note (already split, without line ends).
/// A note has frontmatter when its first line is `---` and a later line is `---` (or
/// `...`); otherwise the result is empty with `lines == 0`.
pub fn parse(lines: &[&str]) -> Frontmatter {
    let first = match lines.first() {
        Some(first) => *first,
        None => return Frontmatter::default(),
    };
    if first.trim_start_matches('\u{feff}').trim_end() != "---" {
        return Frontmatter::default();
    }
    let mut end = 0;
    for (i, line) in lines.iter().enumerate().skip(1) {
        if closes_the_block(line) {
            end = i;
            break;
        }
    }
    if end == 0 {
        return Frontmatter::default();
    }
    let content = &lines[1..end];
    let mut values = BTreeMap::new();
    let mut i = 0;
    while i < content.len() {
        let line = content[i];
        let (key, rest) = match split_key(line) {
            Some(found) => found,
            None => {
                i += 1;
                continue;
            }
        };
        // The lines that belong to this key: blank or indented ones, and for a block
        // list also `- item` lines at the key's own indentation.
        let mut j = i + 1;
        let list_at_margin = rest.is_empty();
        while j < content.len() {
            let next = content[j];
            let item = list_at_margin && (next.starts_with("- ") || next.trim_end() == "-");
            if is_blank(next) || starts_with_space_or_tab(next) || item {
                j += 1;
            } else {
                break;
            }
        }
        let continuation = &content[i + 1..j];
        values.insert(key, read_value(rest, continuation));
        i = j;
    }
    Frontmatter {
        values,
        lines: end + 1,
    }
}

/// Splits `key: rest` at the top level. `None` for a blank line, a comment, an indented
/// line or a line with no key.
fn split_key(line: &str) -> Option<(String, &str)> {
    if is_blank(line) {
        return None;
    }
    let bytes = line.as_bytes();
    let first = *bytes.first()?;
    if first == b' ' || first == b'\t' || first == b'#' || first == b'-' {
        return None;
    }
    let (raw_key, rest) = if first == b'"' || first == b'\'' {
        // A quoted key: up to the matching quote, then a colon.
        let mut close = 1;
        while close < bytes.len() && bytes[close] != first {
            close += 1;
        }
        if close >= bytes.len() {
            return None;
        }
        let after = line.get(close + 1..)?.trim_start();
        let rest = after.strip_prefix(':')?;
        (line.get(1..close)?, rest)
    } else {
        let mut found = None;
        for pos in 0..bytes.len() {
            if bytes[pos] == b':' {
                let ends = pos + 1 == bytes.len();
                if ends || bytes[pos + 1] == b' ' || bytes[pos + 1] == b'\t' {
                    found = Some(pos);
                    break;
                }
            }
        }
        let pos = found?;
        (line.get(..pos)?, line.get(pos + 1..)?)
    };
    let key = raw_key.trim();
    if key.is_empty() {
        return None;
    }
    Some((key.to_string(), rest.trim()))
}

fn read_value(rest: &str, continuation: &[&str]) -> Value {
    let first_byte = match rest.as_bytes().first() {
        Some(b) => *b,
        None => return read_continued(continuation),
    };
    match first_byte {
        b'#' => read_continued(continuation),
        b'[' => flow_list(rest, continuation),
        b'{' => Value::Other,
        b'|' | b'>' => {
            if is_block_header(rest) {
                block_scalar(rest, continuation)
            } else {
                plain_scalar(rest, continuation)
            }
        }
        b'"' => Value::Scalar(double_quoted(&join_folded(rest, continuation)).0),
        b'\'' => Value::Scalar(single_quoted(&join_folded(rest, continuation)).0),
        b'&' | b'*' | b'!' => Value::Other,
        _ => plain_scalar(rest, continuation),
    }
}

/// The value of a key with nothing after its colon: what the lines under it hold.
fn read_continued(continuation: &[&str]) -> Value {
    for line in continuation {
        if is_blank(line) {
            continue;
        }
        if is_list_item(line) {
            return Value::List(block_list(continuation));
        }
        if split_nested_key(line) {
            return Value::Other;
        }
        return plain_scalar("", continuation);
    }
    Value::Null
}

fn is_list_item(line: &str) -> bool {
    let t = line.trim();
    t == "-" || t.starts_with("- ")
}

/// True when an indented line looks like `key: value`, the start of a nested mapping.
fn split_nested_key(line: &str) -> bool {
    let t = line.trim();
    if t.starts_with('"') || t.starts_with('\'') {
        return false;
    }
    t.ends_with(':') || t.contains(": ")
}

fn is_block_header(rest: &str) -> bool {
    let header = match rest.find('#') {
        Some(pos) => rest.get(..pos).unwrap_or(""),
        None => rest,
    };
    let header = header.trim();
    let mut first = true;
    for c in header.chars() {
        if first {
            if c != '|' && c != '>' {
                return false;
            }
            first = false;
        } else if !(c == '+' || c == '-' || c.is_ascii_digit()) {
            return false;
        }
    }
    !first
}

/// Cuts a ` #comment` from a plain scalar line.
fn strip_comment(s: &str) -> &str {
    if s.starts_with('#') {
        return "";
    }
    let pos = match s.find(" #") {
        Some(pos) => Some(pos),
        None => s.find("\t#"),
    };
    match pos {
        Some(pos) => s.get(..pos).unwrap_or(s),
        None => s,
    }
}

fn plain_scalar(rest: &str, continuation: &[&str]) -> Value {
    let mut out = strip_comment(rest).trim().to_string();
    let mut pending_break = false;
    for line in continuation {
        let t = strip_comment(line.trim()).trim();
        if t.is_empty() {
            pending_break = !out.is_empty();
            continue;
        }
        if !out.is_empty() {
            out.push(if pending_break { '\n' } else { ' ' });
        }
        pending_break = false;
        out.push_str(t);
    }
    match out.as_str() {
        "" | "~" | "null" | "Null" | "NULL" => Value::Null,
        _ => Value::Scalar(out),
    }
}

/// The number of backslashes `s` ends with.
fn trailing_backslashes(s: &str) -> usize {
    let bytes = s.as_bytes();
    let mut count = 0;
    while count < bytes.len() && bytes[bytes.len() - 1 - count] == b'\\' {
        count += 1;
    }
    count
}

/// Joins a quoted scalar that was wrapped onto following lines: a line break becomes one
/// space, an empty line becomes a line feed, and a backslash at the end of a line joins
/// with nothing.
fn join_folded(rest: &str, continuation: &[&str]) -> String {
    let mut out = rest.to_string();
    let mut after_blank = false;
    for line in continuation {
        let t = line.trim();
        if t.is_empty() {
            out.push('\n');
            after_blank = true;
            continue;
        }
        if trailing_backslashes(&out) % 2 == 1 {
            out.pop();
        } else if !after_blank {
            while out.ends_with(' ') || out.ends_with('\t') {
                out.pop();
            }
            out.push(' ');
        }
        after_blank = false;
        out.push_str(t);
    }
    out
}

/// The length in bytes of the first character of `s`, which the quoted readers skip:
/// their callers pass text that starts with the opening quote.
fn first_char_len(s: &str) -> usize {
    match char_at(s, 0) {
        Some(c) => c.len_utf8(),
        None => 0,
    }
}

/// The character a one-letter escape of a double-quoted scalar stands for.
fn simple_escape(e: char) -> char {
    match e {
        'n' => '\n',
        't' => '\t',
        'r' => '\r',
        '0' => '\0',
        'a' => '\u{7}',
        'b' => '\u{8}',
        'e' => '\u{1b}',
        'f' => '\u{c}',
        'v' => '\u{b}',
        'N' => '\u{85}',
        '_' => '\u{a0}',
        'L' => '\u{2028}',
        'P' => '\u{2029}',
        other => other,
    }
}

/// Reads a `\x`, `\u` or `\U` escape whose letter `e` was just read and whose digits
/// start at `pos`. Appends what it stands for, or the escape as written when it is not
/// one. Returns the offset after the digits it took.
fn numeric_escape(s: &str, mut pos: usize, e: char, out: &mut String) -> usize {
    let want = match e {
        'x' => 2,
        'u' => 4,
        _ => 8,
    };
    let mut hex = String::new();
    let mut code = 0u32;
    while hex.len() < want {
        match char_at(s, pos) {
            Some(h) => match h.to_digit(16) {
                Some(digit) => {
                    // At most 8 digits, so the value fits 32 bits.
                    code = (code << 4) | digit;
                    hex.push(h);
                    pos += 1;
                }
                None => break,
            },
            None => break,
        }
    }
    let decoded = if hex.len() == want {
        char::from_u32(code)
    } else {
        None
    };
    match decoded {
        Some(ch) => out.push(ch),
        None => {
            out.push('\\');
            out.push(e);
            out.push_str(&hex);
        }
    }
    pos
}

/// Reads a double-quoted scalar from the start of `s`. Returns the value and the number
/// of bytes it took, closing quote included. An unclosed scalar runs to the end.
fn double_quoted(s: &str) -> (String, usize) {
    let mut out = String::new();
    let mut pos = first_char_len(s);
    while let Some(c) = char_at(s, pos) {
        let here = pos;
        pos += c.len_utf8();
        if c == '"' {
            return (out, here + 1);
        }
        if c != '\\' {
            out.push(c);
            continue;
        }
        let e = match char_at(s, pos) {
            Some(e) => e,
            None => break,
        };
        pos += e.len_utf8();
        if e == 'x' || e == 'u' || e == 'U' {
            pos = numeric_escape(s, pos, e, &mut out);
        } else {
            out.push(simple_escape(e));
        }
    }
    (out, s.len())
}

/// Reads a single-quoted scalar from the start of `s`: `''` is a quote.
fn single_quoted(s: &str) -> (String, usize) {
    let mut out = String::new();
    let mut pos = first_char_len(s);
    while let Some(c) = char_at(s, pos) {
        let here = pos;
        pos += c.len_utf8();
        if c != '\'' {
            out.push(c);
        } else if char_at(s, pos) == Some('\'') {
            pos += 1;
            out.push('\'');
        } else {
            return (out, here + 1);
        }
    }
    (out, s.len())
}

fn block_scalar(rest: &str, continuation: &[&str]) -> Value {
    let folded = rest.starts_with('>');
    let mut indent: Option<usize> = None;
    for line in continuation {
        if is_blank(line) {
            continue;
        }
        let this = indent_of(line);
        indent = match indent {
            Some(least) if least <= this => Some(least),
            _ => Some(this),
        };
    }
    let indent = indent.unwrap_or(0);
    let mut out = String::new();
    let mut pending_break = false;
    for line in continuation {
        if is_blank(line) {
            if folded {
                pending_break = !out.is_empty();
            } else {
                out.push('\n');
            }
            continue;
        }
        let text = match line.get(indent..) {
            Some(text) => text,
            None => line.trim_start(),
        };
        let text = text.trim_end();
        if folded {
            if !out.is_empty() {
                out.push(if pending_break { '\n' } else { ' ' });
            }
            pending_break = false;
            out.push_str(text);
        } else {
            if !out.is_empty() && !out.ends_with('\n') {
                out.push('\n');
            }
            out.push_str(text);
        }
    }
    let out = out.trim_end().to_string();
    if out.is_empty() {
        Value::Null
    } else {
        Value::Scalar(out)
    }
}

/// One item of a list, in either form: quoted or plain.
fn item_scalar(s: &str) -> String {
    let s = s.trim();
    match s.as_bytes().first() {
        Some(b'"') => double_quoted(s).0,
        Some(b'\'') => single_quoted(s).0,
        _ => strip_comment(s).trim().to_string(),
    }
}

fn block_list(continuation: &[&str]) -> Vec<String> {
    let mut items = Vec::new();
    for line in continuation {
        let t = line.trim();
        if t == "-" {
            items.push(String::new());
        } else if let Some(item) = t.strip_prefix("- ") {
            items.push(item_scalar(item));
        }
        // A deeper line continues the item before it; this reader keeps the first line.
    }
    items
}

fn flow_list(rest: &str, continuation: &[&str]) -> Value {
    let mut text = rest.to_string();
    for line in continuation {
        text.push(' ');
        text.push_str(line.trim());
    }
    // `rest` starts with `[`, one byte.
    let body = text.get(1..).unwrap_or("");
    let mut items = Vec::new();
    let mut pos = 0;
    let bytes = body.as_bytes();
    loop {
        while pos < bytes.len() && (bytes[pos] == b' ' || bytes[pos] == b'\t') {
            pos += 1;
        }
        if pos >= bytes.len() || bytes[pos] == b']' {
            break;
        }
        // `pos` is after an ASCII byte or at the start, so it is a character boundary.
        let tail = body.get(pos..).unwrap_or("");
        let item = match bytes[pos] {
            b'"' => {
                let (value, used) = double_quoted(tail);
                pos += used;
                value
            }
            b'\'' => {
                let (value, used) = single_quoted(tail);
                pos += used;
                value
            }
            _ => {
                let mut end = pos;
                while end < bytes.len() && bytes[end] != b',' && bytes[end] != b']' {
                    end += 1;
                }
                let value = body.get(pos..end).unwrap_or("").trim().to_string();
                pos = end;
                value
            }
        };
        items.push(item);
        // Skip to the separator.
        while pos < bytes.len() && bytes[pos] != b',' && bytes[pos] != b']' {
            pos += 1;
        }
        if pos < bytes.len() && bytes[pos] == b',' {
            pos += 1;
        }
    }
    Value::List(items)
}

/// Characters a plain scalar may not start with.
const NOT_PLAIN_FIRST: [char; 20] = [
    '"', '\'', '[', ']', '{', '}', '#', '&', '*', '!', '|', '>', '%', '@', '`', '-', '?', ':', ',',
    '~',
];

fn has_control(value: &str) -> bool {
    for c in value.chars() {
        if c.is_control() {
            return true;
        }
    }
    false
}

fn reads_as_another_type(value: &str) -> bool {
    let lower = value.to_ascii_lowercase();
    match lower.as_str() {
        "null" | "true" | "false" | "yes" | "no" | "on" | "off" => true,
        _ => value.parse::<f64>().is_ok(),
    }
}

/// Writes a scalar the way this reader, and any YAML reader, reads it back as the same
/// string: plain when that is safe, double-quoted otherwise.
pub fn write_scalar(value: &str) -> String {
    let first_ok = match char_at(value, 0) {
        Some(c) => !NOT_PLAIN_FIRST.contains(&c),
        None => false,
    };
    let plain_safe = first_ok
        && value == value.trim()
        && !value.contains(": ")
        && !value.contains(" #")
        && !value.ends_with(':')
        && !has_control(value)
        && !reads_as_another_type(value);
    if plain_safe {
        return value.to_string();
    }
    let mut out = String::with_capacity(value.len().saturating_add(2));
    out.push('"');
    for c in value.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\t' => out.push_str("\\t"),
            '\r' => out.push_str("\\r"),
            c => {
                if c.is_control() {
                    out.push_str(&format!("\\u{:04x}", c as u32));
                } else {
                    out.push(c);
                }
            }
        }
    }
    out.push('"');
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fm(text: &str) -> Frontmatter {
        let lines: Vec<&str> = text.lines().collect();
        parse(&lines)
    }

    fn scalar(text: &str, key: &str) -> Option<String> {
        fm(text).text(key)
    }

    #[test]
    fn the_contract_example() {
        let f = fm(
            "---\ntitle: Pricing\ntype: project\nderived: true\nauthor: claude-code\ncreated: 2026-11-30\n---\n# Pricing\n",
        );
        assert_eq!(f.lines, 7);
        assert_eq!(f.text("title").as_deref(), Some("Pricing"));
        assert_eq!(f.text("type").as_deref(), Some("project"));
        assert_eq!(f.text("author").as_deref(), Some("claude-code"));
        assert_eq!(f.text("created").as_deref(), Some("2026-11-30"));
        assert_eq!(f.text("derived").as_deref(), Some("true"));
        assert_eq!(f.text("missing"), None);
    }

    #[test]
    fn no_frontmatter() {
        assert_eq!(fm("# Title\n\ntext\n"), Frontmatter::default());
        assert_eq!(fm(""), Frontmatter::default());
        assert_eq!(
            fm("---\ntitle: never closed\n"),
            Frontmatter::default(),
            "an unclosed block is body text"
        );
        assert_eq!(fm("--- \ntitle: A\n---\n").lines, 3);
        assert_eq!(
            fm("\u{feff}---\ntitle: A\n...\n").text("title").as_deref(),
            Some("A")
        );
        assert_eq!(fm("---\n---\n").lines, 2);
        assert_eq!(fm(" ---\ntitle: A\n---\n").lines, 0);
    }

    #[test]
    fn plain_scalars() {
        assert_eq!(
            scalar("---\ntitle: Pricing review 2026-11-28\n---", "title").as_deref(),
            Some("Pricing review 2026-11-28")
        );
        assert_eq!(
            scalar("---\ntitle:   spaced out   \n---", "title").as_deref(),
            Some("spaced out")
        );
        assert_eq!(
            scalar("---\ntitle: a # comment\n---", "title").as_deref(),
            Some("a")
        );
        assert_eq!(
            scalar("---\ntitle: C#: the language\n---", "title").as_deref(),
            Some("C#: the language")
        );
        assert_eq!(
            scalar("---\ntitle: http://example.test/a\n---", "title").as_deref(),
            Some("http://example.test/a")
        );
        assert_eq!(scalar("---\ntitle:\n---", "title"), None);
        assert_eq!(scalar("---\ntitle: ~\n---", "title"), None);
        assert_eq!(scalar("---\ntitle: null\n---", "title"), None);
        assert_eq!(scalar("---\ntitle: # nothing\n---", "title"), None);
        assert_eq!(
            scalar("---\ntitle: 2026\n---", "title").as_deref(),
            Some("2026")
        );
    }

    #[test]
    fn wrapped_plain_scalars() {
        let text = "---\ntitle: A long title that the\n  writer wrapped onto\n  three lines\ntype: note\n---";
        assert_eq!(
            scalar(text, "title").as_deref(),
            Some("A long title that the writer wrapped onto three lines")
        );
        assert_eq!(scalar(text, "type").as_deref(), Some("note"));
        assert_eq!(
            scalar(
                "---\ntitle:\n  Starts on the next line\ntype: x\n---",
                "title"
            )
            .as_deref(),
            Some("Starts on the next line")
        );
    }

    #[test]
    fn single_quoted_scalars() {
        assert_eq!(
            scalar("---\ntitle: 'It''s quoted: yes'\n---", "title").as_deref(),
            Some("It's quoted: yes")
        );
        assert_eq!(
            scalar(
                "---\ntitle: 'wrapped onto\n  a second line'\nauthor: alex\n---",
                "title"
            )
            .as_deref(),
            Some("wrapped onto a second line")
        );
        assert_eq!(scalar("---\ntitle: ''\n---", "title"), None);
        assert_eq!(
            scalar("---\ntitle: 'null'\n---", "title").as_deref(),
            Some("null"),
            "a quoted null is a string"
        );
        assert_eq!(
            scalar("---\ntitle: 'never closed\n---", "title").as_deref(),
            Some("never closed")
        );
    }

    #[test]
    fn double_quoted_scalars() {
        assert_eq!(
            scalar(
                r#"---
title: "Say \"hi\" \\ there: now"
---"#,
                "title"
            )
            .as_deref(),
            Some(r#"Say "hi" \ there: now"#)
        );
        assert_eq!(
            scalar(
                "---\ntitle: \"wrapped onto\n  a second line\"\ntype: t\n---",
                "title"
            )
            .as_deref(),
            Some("wrapped onto a second line")
        );
        assert_eq!(
            scalar("---\ntitle: \"joined\\\n  up\"\n---", "title").as_deref(),
            Some("joinedup")
        );
        assert_eq!(
            scalar(
                r#"---
title: "caf\u00e9 \x41 \U0001F600 tab\there"
---"#,
                "title"
            )
            .as_deref(),
            Some("caf\u{e9} A \u{1F600} tab here")
        );
        assert_eq!(
            scalar("---\ntitle: \"# not a comment\"\n---", "title").as_deref(),
            Some("# not a comment")
        );
        assert_eq!(
            scalar("---\ntitle: \"bad \\xZZ escape\"\n---", "title").as_deref(),
            Some("bad \\xZZ escape")
        );
    }

    #[test]
    fn block_scalars() {
        assert_eq!(
            scalar(
                "---\ntitle: >-\n  folded over\n  two lines\ntype: t\n---",
                "title"
            )
            .as_deref(),
            Some("folded over two lines")
        );
        let f = fm("---\nsummary: |\n  line one\n  line two\ntitle: T\n---");
        assert_eq!(
            f.values.get("summary"),
            Some(&Value::Scalar("line one\nline two".into()))
        );
        assert_eq!(f.text("summary").as_deref(), Some("line one line two"));
        assert_eq!(f.text("title").as_deref(), Some("T"));
    }

    #[test]
    fn both_list_forms() {
        let f = fm(
            "---\ntags: [pricing, \"two words\", 'it''s', last]\naliases:\n  - One\n  - \"Two: second\"\npeople:\n- alex\n- sam\ntitle: After the lists\nempty: []\n---",
        );
        assert_eq!(
            f.values.get("tags"),
            Some(&Value::List(vec![
                "pricing".into(),
                "two words".into(),
                "it's".into(),
                "last".into()
            ]))
        );
        assert_eq!(
            f.values.get("aliases"),
            Some(&Value::List(vec!["One".into(), "Two: second".into()]))
        );
        assert_eq!(
            f.values.get("people"),
            Some(&Value::List(vec!["alex".into(), "sam".into()]))
        );
        assert_eq!(f.values.get("empty"), Some(&Value::List(vec![])));
        assert_eq!(f.text("title").as_deref(), Some("After the lists"));
        assert_eq!(f.text("tags"), None, "a list is not a scalar");
        // A flow list wrapped onto a second line.
        let f = fm("---\ntags: [a,\n  b]\ntitle: T\n---");
        assert_eq!(
            f.values.get("tags"),
            Some(&Value::List(vec!["a".into(), "b".into()]))
        );
        assert_eq!(f.text("title").as_deref(), Some("T"));
    }

    #[test]
    fn what_it_does_not_interpret_is_skipped() {
        let f = fm(
            "---\nmeta:\n  nested: value\n  deeper:\n    title: not this one\ninline: {a: 1}\n# a comment\n\ntitle: Real\nref: *anchor\n\"quoted key\": v\nno colon here\n: no key\n---",
        );
        assert_eq!(f.values.get("meta"), Some(&Value::Other));
        assert_eq!(f.values.get("inline"), Some(&Value::Other));
        assert_eq!(f.values.get("ref"), Some(&Value::Other));
        assert_eq!(f.text("title").as_deref(), Some("Real"));
        assert_eq!(f.text("quoted key").as_deref(), Some("v"));
        assert_eq!(f.values.len(), 5);
    }

    #[test]
    fn repeated_keys_and_odd_input() {
        assert_eq!(
            scalar("---\ntitle: one\ntitle: two\n---", "title").as_deref(),
            Some("two")
        );
        // Windows line ends are stripped by the caller; a stray one is whitespace here.
        assert_eq!(
            scalar("---\ntitle: A\t\n---", "title").as_deref(),
            Some("A")
        );
        let odd = "---\n\u{0}\u{1}: \u{2}\n[[[[\n- - -\n'''\n\"\\\n---";
        let _ = fm(odd);
        let _ = fm("---\ntags: [\"unclosed, 'x\n---");
        let _ = fm("---\ntitle: \"\\u12\n---");
        let _ = fm("---\nk: |\n---");
    }

    #[test]
    fn scalars_are_written_so_that_they_read_back() {
        for value in [
            "Pricing",
            "claude-code 2.1.332",
            "anthropic/claude-fable-5-2",
            "With: a colon",
            "trailing colon:",
            "a # hash",
            "\"quoted\"",
            "'single'",
            "[brackets]",
            "- dash",
            "null",
            "true",
            "42",
            "3.5",
            " padded ",
            "back\\slash",
            "tab\there",
            "@effective",
            "C#: the language",
            "100%",
            "é and 日本語",
        ] {
            let text = format!("---\ntitle: {}\n---", write_scalar(value));
            let f = fm(&text);
            assert_eq!(
                f.values.get("title"),
                Some(&Value::Scalar(value.to_string())),
                "{value:?} written as {text:?}"
            );
        }
        assert_eq!(write_scalar("Pricing"), "Pricing");
        assert_eq!(write_scalar("claude-code 2.1.332"), "claude-code 2.1.332");
        assert_eq!(write_scalar("null"), "\"null\"");
        assert_eq!(write_scalar(""), "\"\"");
    }

    // ---- cases the reference does not have ----

    #[test]
    fn hostile_frontmatter_is_read_without_a_panic() {
        let cases = [
            "---\n\"\n---",
            "---\n'\n---",
            "---\n\"k\n---",
            "---\n\"k\" x: v\n---",
            "---\n\"é\"   : v\n---",
            "---\nk: \"\\",
            "---\nk: \"\\\n---",
            "---\nk: \"\\x\n---",
            "---\nk: \"\\xé9\"\n---",
            "---\nk: \"\\UFFFFFFFF\"\n---",
            "---\nk: \"\\ud800\"\n---",
            "---\nk: '\n\n\n---",
            "---\nk: [\n---",
            "---\nk: [,,,]\n---",
            "---\nk: [é, \"日本\" x, 'a' b]\n---",
            "---\nk: [\"a\\\n---",
            "---\nk: |\n \u{3000}é\n  é\n---",
            "---\nk: >\n\n\n---",
            "---\nk: |+9- # c\n  x\n---",
            "---\nk: |x\n---",
            "---\nk:\n  - \"\n  -\n  - '\n---",
            "---\né: ü\n日本: [語]\n---",
            "---\n:\n: \n::\n: :\n---",
            "---\nk:\tv\n---",
            "---\nk: v\\\n  w\n---",
            "---\nk: \"v\\\\\n  w\"\n---",
        ];
        for text in cases {
            let _ = fm(text);
        }
        let f = fm("---\n\"é\"   : v\n---");
        assert_eq!(f.text("é").as_deref(), Some("v"));
        let f = fm("---\nk: \"\\UFFFFFFFF \\ud800 \\x4\"\n---");
        assert_eq!(
            f.values.get("k"),
            Some(&Value::Scalar("\\UFFFFFFFF \\ud800 \\x4".into()))
        );
        let f = fm("---\nk: [,,,]\n---");
        assert_eq!(
            f.values.get("k"),
            Some(&Value::List(vec!["".into(), "".into(), "".into()]))
        );
        let f = fm("---\nk: [é, \"日本\" x, 'a' b]\n---");
        assert_eq!(
            f.values.get("k"),
            Some(&Value::List(vec!["é".into(), "日本".into(), "a".into()]))
        );
        // A block scalar whose first line is indented with a wide space: the cut at the
        // least indentation would fall inside that character, so the line is trimmed.
        let f = fm("---\nk: |\n \u{3000}é\n  é\n---");
        assert_eq!(f.values.get("k"), Some(&Value::Scalar("é\né".into())));
        let f = fm("---\nk: \"v\\\\\n  w\"\n---");
        assert_eq!(f.values.get("k"), Some(&Value::Scalar("v\\ w".into())));
        assert_eq!(
            fm("---\nk: |x\n---").values.get("k"),
            Some(&Value::Scalar("|x".into()))
        );
    }

    #[test]
    fn a_frontmatter_of_many_lines() {
        let mut text = String::from("---\n");
        for i in 0..5_000 {
            text.push_str(&format!("k{i}: v{i}\n  more\n- x\n"));
        }
        text.push_str("---\n");
        let f = fm(&text);
        assert_eq!(f.values.len(), 5_000);
        assert_eq!(f.lines, 15_002);
        assert_eq!(f.text("k4999").as_deref(), Some("v4999 more"));
        let nested = format!("---\nk: {}\n---", "[".repeat(50_000));
        assert_eq!(fm(&nested).values.len(), 1);
    }

    #[test]
    fn scalars_that_must_be_quoted() {
        for value in [
            "", " ", "\u{1}", "a\nb", "1e5", "inf", "NaN", "-1", "~", "No", "OFF", "é: x", ",",
            "\u{85}",
        ] {
            let written = write_scalar(value);
            assert!(
                written.starts_with('"') && written.ends_with('"'),
                "{value:?}"
            );
        }
        assert_eq!(write_scalar("\u{1}\u{85}"), "\"\\u0001\\u0085\"");
        assert_eq!(write_scalar("\"a\\"), "\"\\\"a\\\\\"");
        assert_eq!(
            write_scalar("a\"b\\c"),
            "a\"b\\c",
            "plain: no quote at the start"
        );
        for value in ["a\nb", "\u{1}x", "tab\tin", "\r", "q\"q", "é: x", "\u{85}"] {
            let text = format!("---\ntitle: {}\n---", write_scalar(value));
            assert_eq!(
                fm(&text).values.get("title"),
                Some(&Value::Scalar(value.to_string())),
                "{value:?}"
            );
        }
    }
}
