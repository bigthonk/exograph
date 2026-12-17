//! The frontmatter of a note: the subset of YAML that existing tools emit (contract 4.1).
//!
//! Written here, with no YAML dependency. It reads top-level `key: value` pairs whose
//! value is a plain, single-quoted or double-quoted scalar (also when wrapped onto
//! following lines), a block scalar (`|`, `>`), or a list in either form (`[a, b]` or
//! one `- item` per line). Anything else, such as a nested mapping, is skipped without
//! disturbing the keys after it. It never fails: a line it cannot read is ignored.

use std::collections::BTreeMap;

/// One top-level value.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum Value {
    /// A scalar, unquoted and unfolded. A plain `null`, `~` or empty value is `Null`.
    Scalar(String),
    List(Vec<String>),
    Null,
    /// A nested mapping or another form this reader does not interpret.
    Other,
}

/// The frontmatter block at the top of a note.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct Frontmatter {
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
                let one_line = s.split_whitespace().collect::<Vec<_>>().join(" ");
                (!one_line.is_empty()).then_some(one_line)
            }
            _ => None,
        }
    }
}

/// Reads the frontmatter from the lines of a note (already split, without line ends).
/// A note has frontmatter when its first line is `---` and a later line is `---` (or
/// `...`); otherwise the result is empty with `lines == 0`.
pub(crate) fn parse(lines: &[&str]) -> Frontmatter {
    let Some(first) = lines.first() else {
        return Frontmatter::default();
    };
    if first.trim_start_matches('\u{feff}').trim_end() != "---" {
        return Frontmatter::default();
    }
    let Some(end) = lines
        .iter()
        .enumerate()
        .skip(1)
        .find(|(_, l)| matches!(l.trim_end(), "---" | "..."))
        .map(|(i, _)| i)
    else {
        return Frontmatter::default();
    };
    let content = &lines[1..end];
    let mut values = BTreeMap::new();
    let mut i = 0;
    while i < content.len() {
        let line = content[i];
        let Some((key, rest)) = split_key(line) else {
            i += 1;
            continue;
        };
        // The lines that belong to this key: blank or indented ones, and for a block
        // list also `- item` lines at the key's own indentation.
        let mut j = i + 1;
        let list_at_margin = rest.is_empty();
        while j < content.len() {
            let next = content[j];
            let blank = next.trim().is_empty();
            let indented = next.starts_with([' ', '\t']);
            let item = list_at_margin && (next.starts_with("- ") || next.trim_end() == "-");
            if blank || indented || item {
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
    if line.trim().is_empty() || line.starts_with([' ', '\t', '#', '-']) {
        return None;
    }
    let (raw_key, rest) =
        if let Some(quote) = line.chars().next().filter(|c| *c == '"' || *c == '\'') {
            // A quoted key: up to the matching quote, then a colon.
            let close = line[1..].find(quote)? + 1;
            let after = line[close + 1..].trim_start();
            let rest = after.strip_prefix(':')?;
            (&line[1..close], rest)
        } else {
            let mut found = None;
            for (pos, _) in line.match_indices(':') {
                let after = &line[pos + 1..];
                if after.is_empty() || after.starts_with([' ', '\t']) {
                    found = Some(pos);
                    break;
                }
            }
            let pos = found?;
            (&line[..pos], &line[pos + 1..])
        };
    let key = raw_key.trim();
    if key.is_empty() {
        return None;
    }
    Some((key.to_string(), rest.trim()))
}

fn read_value(rest: &str, continuation: &[&str]) -> Value {
    let first_cont = continuation.iter().find(|l| !l.trim().is_empty());
    if rest.is_empty() || rest.starts_with('#') {
        return match first_cont {
            None => Value::Null,
            Some(l) if is_list_item(l) => Value::List(block_list(continuation)),
            Some(l) if split_nested_key(l) => Value::Other,
            Some(_) => plain_scalar("", continuation),
        };
    }
    match rest.as_bytes()[0] {
        b'[' => flow_list(rest, continuation),
        b'{' => Value::Other,
        b'|' | b'>' if is_block_header(rest) => block_scalar(rest, continuation),
        b'"' => Value::Scalar(double_quoted(&join_folded(rest, continuation)).0),
        b'\'' => Value::Scalar(single_quoted(&join_folded(rest, continuation)).0),
        b'&' | b'*' | b'!' => Value::Other,
        _ => plain_scalar(rest, continuation),
    }
}

fn is_list_item(line: &str) -> bool {
    let t = line.trim();
    t == "-" || t.starts_with("- ")
}

/// True when an indented line looks like `key: value`, the start of a nested mapping.
fn split_nested_key(line: &str) -> bool {
    let t = line.trim();
    if t.starts_with(['"', '\'']) {
        return false;
    }
    t.ends_with(':') || t.contains(": ")
}

fn is_block_header(rest: &str) -> bool {
    let header = rest.split('#').next().unwrap_or("").trim();
    let mut chars = header.chars();
    matches!(chars.next(), Some('|' | '>')) && chars.all(|c| matches!(c, '+' | '-' | '0'..='9'))
}

/// Cuts a ` #comment` from a plain scalar line.
fn strip_comment(s: &str) -> &str {
    if s.starts_with('#') {
        return "";
    }
    match s.find(" #").or_else(|| s.find("\t#")) {
        Some(pos) => &s[..pos],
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
    if matches!(out.as_str(), "" | "~" | "null" | "Null" | "NULL") {
        Value::Null
    } else {
        Value::Scalar(out)
    }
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
        let trailing_backslashes = out.chars().rev().take_while(|c| *c == '\\').count();
        if trailing_backslashes % 2 == 1 {
            out.pop();
        } else if !after_blank {
            while out.ends_with([' ', '\t']) {
                out.pop();
            }
            out.push(' ');
        }
        after_blank = false;
        out.push_str(t);
    }
    out
}

/// Reads a double-quoted scalar from the start of `s`. Returns the value and the number
/// of bytes it took, closing quote included. An unclosed scalar runs to the end.
fn double_quoted(s: &str) -> (String, usize) {
    let mut out = String::new();
    let mut chars = s.char_indices().skip(1).peekable();
    while let Some((pos, c)) = chars.next() {
        match c {
            '"' => return (out, pos + 1),
            '\\' => {
                let Some((_, e)) = chars.next() else { break };
                match e {
                    'n' => out.push('\n'),
                    't' => out.push('\t'),
                    'r' => out.push('\r'),
                    '0' => out.push('\0'),
                    'a' => out.push('\u{7}'),
                    'b' => out.push('\u{8}'),
                    'e' => out.push('\u{1b}'),
                    'f' => out.push('\u{c}'),
                    'v' => out.push('\u{b}'),
                    'N' => out.push('\u{85}'),
                    '_' => out.push('\u{a0}'),
                    'L' => out.push('\u{2028}'),
                    'P' => out.push('\u{2029}'),
                    'x' | 'u' | 'U' => {
                        let want = match e {
                            'x' => 2,
                            'u' => 4,
                            _ => 8,
                        };
                        let mut hex = String::new();
                        while hex.len() < want {
                            match chars.peek() {
                                Some((_, h)) if h.is_ascii_hexdigit() => {
                                    hex.push(*h);
                                    chars.next();
                                }
                                _ => break,
                            }
                        }
                        let decoded = (hex.len() == want)
                            .then(|| u32::from_str_radix(&hex, 16).ok())
                            .flatten()
                            .and_then(char::from_u32);
                        match decoded {
                            Some(ch) => out.push(ch),
                            None => {
                                out.push('\\');
                                out.push(e);
                                out.push_str(&hex);
                            }
                        }
                    }
                    other => out.push(other),
                }
            }
            other => out.push(other),
        }
    }
    (out, s.len())
}

/// Reads a single-quoted scalar from the start of `s`: `''` is a quote.
fn single_quoted(s: &str) -> (String, usize) {
    let mut out = String::new();
    let mut chars = s.char_indices().skip(1).peekable();
    while let Some((pos, c)) = chars.next() {
        if c == '\'' {
            if matches!(chars.peek(), Some((_, '\''))) {
                chars.next();
                out.push('\'');
            } else {
                return (out, pos + 1);
            }
        } else {
            out.push(c);
        }
    }
    (out, s.len())
}

fn block_scalar(rest: &str, continuation: &[&str]) -> Value {
    let folded = rest.starts_with('>');
    let indent = continuation
        .iter()
        .filter(|l| !l.trim().is_empty())
        .map(|l| l.len() - l.trim_start().len())
        .min()
        .unwrap_or(0);
    let mut out = String::new();
    let mut pending_break = false;
    for line in continuation {
        if line.trim().is_empty() {
            if folded {
                pending_break = !out.is_empty();
            } else {
                out.push('\n');
            }
            continue;
        }
        let text = line.get(indent..).unwrap_or(line.trim_start()).trim_end();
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
    let body = &text[1..];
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
        let item = match bytes[pos] {
            b'"' => {
                let (value, used) = double_quoted(&body[pos..]);
                pos += used;
                value
            }
            b'\'' => {
                let (value, used) = single_quoted(&body[pos..]);
                pos += used;
                value
            }
            _ => {
                let end = body[pos..]
                    .find([',', ']'])
                    .map_or(body.len(), |offset| pos + offset);
                let value = body[pos..end].trim().to_string();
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

/// Writes a scalar the way this reader, and any YAML reader, reads it back as the same
/// string: plain when that is safe, double-quoted otherwise.
pub(crate) fn write_scalar(value: &str) -> String {
    let plain_safe = !value.is_empty()
        && value == value.trim()
        && !value.contains(": ")
        && !value.contains(" #")
        && !value.ends_with(':')
        && !value.chars().any(|c| c.is_control())
        && !value.starts_with([
            '"', '\'', '[', ']', '{', '}', '#', '&', '*', '!', '|', '>', '%', '@', '`', '-', '?',
            ':', ',', '~',
        ])
        && !matches!(
            value.to_ascii_lowercase().as_str(),
            "null" | "true" | "false" | "yes" | "no" | "on" | "off"
        )
        && value.parse::<f64>().is_err();
    if plain_safe {
        return value.to_string();
    }
    let mut out = String::with_capacity(value.len() + 2);
    out.push('"');
    for c in value.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\t' => out.push_str("\\t"),
            '\r' => out.push_str("\\r"),
            c if c.is_control() => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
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
}
