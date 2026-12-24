//! `Gemfile` and `*.gemspec` into `dep` rows (ecosystem `gem`), line by line. The
//! reference's `gemfile`, `gemspec`, `leading_strings` and `gem_version`
//! (`src/syntax/manifest.rs`).

use crate::manifest::dep;
use crate::model::Dep;
use crate::pypi::{contains, find, lines_of, trim_start};
use crate::text::{string_of, sub, trim};

/// At most this many open `do` blocks in a `Gemfile`; more ends the reading.
const MAX_BLOCKS: usize = 64;

/// The quoted strings that open a comma-separated argument list: `"a", '~> 1', x: 1`
/// gives `a` and `~> 1`.
pub(crate) fn leading_strings(args: &[u8]) -> Vec<&[u8]> {
    let mut found: Vec<&[u8]> = Vec::new();
    let mut rest = trim_start(args);
    let mut start = 0;
    while start < rest.len() && rest[start] == b'(' {
        start += 1;
    }
    rest = trim_start(sub(rest, start, rest.len()));
    while found.len() < 8 {
        let quote = match rest.first() {
            Some(b'"') => b'"',
            Some(b'\'') => b'\'',
            _ => break,
        };
        let Some(close) = crate::pypi::find_byte(sub(rest, 1, rest.len()), quote) else {
            break;
        };
        found.push(sub(rest, 1, 1 + close));
        rest = trim_start(sub(rest, close + 2, rest.len()));
        if rest.first() == Some(&b',') {
            rest = trim_start(sub(rest, 1, rest.len()));
        } else {
            break;
        }
    }
    found
}

/// The version requirements after the name, joined with `, `.
fn gem_version(strings: &[&[u8]]) -> Option<String> {
    if strings.len() <= 1 {
        return None;
    }
    let mut out = String::new();
    let mut i = 1;
    while i < strings.len() {
        if i > 1 {
            out.push_str(", ");
        }
        out.push_str(&string_of(strings[i]));
        i += 1;
    }
    Some(out)
}

fn is_dev(text: &[u8]) -> bool {
    contains(text, b":development") || contains(text, b":test")
}

/// What `text.split(word).nth(1)` gives: the text between the first and the second
/// `word`, or after the first when there is no second.
fn second_piece<'t>(text: &'t [u8], word: &[u8]) -> Option<&'t [u8]> {
    let first = find(text, word)?;
    let after = sub(text, first + word.len(), text.len());
    match find(after, word) {
        Some(next) => Some(sub(after, 0, next)),
        None => Some(after),
    }
}

pub(crate) fn gemfile(text: &[u8], out: &mut Vec<Dep>) {
    // One entry per open block: true when it is a development or test group.
    let mut blocks: Vec<bool> = Vec::new();
    for (raw, number) in lines_of(text) {
        let line = match find(raw, b" #") {
            Some(cut) => trim(sub(raw, 0, cut)),
            None => trim(raw),
        };
        if line.is_empty() || line[0] == b'#' {
            continue;
        }
        if line == b"end" {
            blocks.pop();
            continue;
        }
        let args = if line.starts_with(b"gem ") || line.starts_with(b"gem(") {
            Some(sub(line, 4, line.len()))
        } else {
            None
        };
        if let Some(args) = args {
            let strings = leading_strings(args);
            if let Some(name) = strings.first() {
                // `group: :test` on the line itself, or an enclosing group block.
                let own_group = match second_piece(args, b"group") {
                    Some(piece) => is_dev(piece),
                    None => false,
                };
                let mut in_dev = false;
                for dev in &blocks {
                    if *dev {
                        in_dev = true;
                    }
                }
                let scope = if own_group || in_dev {
                    "dev"
                } else {
                    "runtime"
                };
                let version = gem_version(&strings);
                out.push(dep(
                    "gem",
                    "requires",
                    &string_of(name),
                    version.as_deref(),
                    Some(scope),
                    number,
                ));
            }
        } else if line.ends_with(b" do") || contains(line, b" do |") {
            blocks.push(line.starts_with(b"group ") && is_dev(line));
            if blocks.len() > MAX_BLOCKS {
                return;
            }
        }
    }
}

/// `spec.name = "x"`: a literal only; a constant is not a version as written.
fn assigned(line: &[u8], field: &[u8]) -> Option<String> {
    let at = find(line, field)?;
    let rest = trim_start(sub(line, at + field.len(), line.len()));
    if rest.first() != Some(&b'=') {
        return None;
    }
    let strings = leading_strings(sub(rest, 1, rest.len()));
    strings.first().map(|first| string_of(first))
}

pub(crate) fn gemspec(text: &[u8], out: &mut Vec<Dep>) {
    let mut name: Option<(String, u32)> = None;
    let mut version: Option<String> = None;
    let mut requires: Vec<Dep> = Vec::new();
    for (raw, line_no) in lines_of(text) {
        let line = trim(raw);
        if line.first() == Some(&b'#') {
            continue;
        }
        if name.is_none()
            && let Some(value) = assigned(line, b".name")
        {
            name = Some((value, line_no));
        }
        if version.is_none() {
            version = assigned(line, b".version");
        }
        for (marker, scope) in [
            (&b".add_development_dependency"[..], "dev"),
            (b".add_runtime_dependency", "runtime"),
            (b".add_dependency", "runtime"),
        ] {
            if let Some(at) = find(line, marker) {
                let strings = leading_strings(sub(line, at + marker.len(), line.len()));
                if let Some(package) = strings.first() {
                    let version = gem_version(&strings);
                    requires.push(dep(
                        "gem",
                        "requires",
                        &string_of(package),
                        version.as_deref(),
                        Some(scope),
                        line_no,
                    ));
                }
                break;
            }
        }
    }
    if let Some((name, line)) = name {
        out.push(dep(
            "gem",
            "provides",
            &name,
            version.as_deref(),
            None,
            line,
        ));
    }
    out.extend(requires);
}
