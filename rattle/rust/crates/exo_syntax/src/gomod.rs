//! `go.mod` into `dep` rows: the module it declares and the modules it requires.
//!
//! Read line by line, as the reference reads it: what stands after `//` is a comment,
//! `module name` provides, `require name version` and the lines of a `require ( .. )`
//! block require. Nothing else is looked at, so a `replace` or `exclude` block gives no
//! rows, and neither does `require(` written without a space.

use crate::manifest::dep;
use crate::model::Dep;
use crate::text::{at, string_of, sub, trim, ws_len};

/// The next word of `line` at or after `from`: its start and end. A word is what
/// stands between white space.
fn word(line: &[u8], from: usize) -> Option<(usize, usize)> {
    let mut start = from;
    loop {
        if start >= line.len() {
            return None;
        }
        let ws = ws_len(line, start);
        if ws == 0 {
            break;
        }
        start += ws;
    }
    let mut end = start;
    while end < line.len() && ws_len(line, end) == 0 {
        end += 1;
    }
    Some((start, end))
}

/// `text` without the `"` at its ends, however many there are.
fn unquote(text: &[u8]) -> &[u8] {
    let mut start = 0;
    while start < text.len() && at(text, start) == b'"' {
        start += 1;
    }
    let mut end = text.len();
    while end > start && at(text, end - 1) == b'"' {
        end -= 1;
    }
    sub(text, start, end)
}

pub(crate) fn go_mod(text: &[u8], out: &mut Vec<Dep>) {
    let mut in_require = false;
    let mut line_no: u32 = 0;
    let mut pos = 0;
    while pos < text.len() {
        // One line: to the line feed, without the carriage return before it.
        let mut end = pos;
        while end < text.len() && at(text, end) != b'\n' {
            end += 1;
        }
        let next = end + 1;
        if end > pos && end < text.len() && at(text, end - 1) == b'\r' {
            end -= 1;
        }
        let raw = sub(text, pos, end);
        pos = next;
        line_no = line_no.saturating_add(1);
        // What stands before the first `//`.
        let mut cut = raw.len();
        let mut k = 0;
        while k + 1 < raw.len() {
            if at(raw, k) == b'/' && at(raw, k + 1) == b'/' {
                cut = k;
                break;
            }
            k += 1;
        }
        let line = trim(sub(raw, 0, cut));
        if line.is_empty() {
            continue;
        }
        let first = word(line, 0);
        let second = match first {
            Some((_, end)) => word(line, end),
            None => None,
        };
        if in_require {
            if at(line, 0) == b')' {
                in_require = false;
            } else if let (Some(module), Some(version)) = (first, second) {
                out.push(requires(line, module, version, line_no));
            }
            continue;
        }
        let Some((start, end)) = first else {
            continue;
        };
        let keyword = sub(line, start, end);
        if keyword == b"module" {
            if let Some((start, end)) = second {
                let name = string_of(unquote(sub(line, start, end)));
                out.push(dep("go", "provides", name.as_str(), None, None, line_no));
            }
        } else if keyword == b"require" {
            let third = match second {
                Some((_, end)) => word(line, end),
                None => None,
            };
            if let Some((start, end)) = second {
                if sub(line, start, end) == b"(" {
                    in_require = true;
                } else if let Some(version) = third {
                    out.push(requires(line, (start, end), version, line_no));
                }
            }
        }
    }
}

fn requires(line: &[u8], module: (usize, usize), version: (usize, usize), line_no: u32) -> Dep {
    let name = string_of(sub(line, module.0, module.1));
    let version = string_of(sub(line, version.0, version.1));
    dep(
        "go",
        "requires",
        name.as_str(),
        Some(version.as_str()),
        Some("runtime"),
        line_no,
    )
}
