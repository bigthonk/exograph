//! Python manifests into `dep` rows (ecosystem `pypi`): `pyproject.toml` (PEP 621
//! `[project]`, `[build-system]`, `[dependency-groups]` and Poetry's `[tool.poetry]`),
//! `requirements*.txt` and `setup.cfg`. The reference's `pyproject`, `requirements`,
//! `setup_cfg` and `parse_requirement` (`src/syntax/manifest.rs`).
//!
//! `pyproject.toml` goes through the TOML reader of `manifest.rs`; the other two are
//! read line by line, as the reference reads them.

use crate::manifest::{Entry, Value, dep, read_toml, too_nested};
use crate::model::Dep;
use crate::text::{at, string_of, sub, trim, ws_len};

/// The lines of a text as `str::lines` gives them: split at `\n`, one `\r` before it
/// dropped, no empty line after a final line end. With each line its 1-based number.
pub(crate) fn lines_of(text: &[u8]) -> Vec<(&[u8], u32)> {
    let mut out: Vec<(&[u8], u32)> = Vec::new();
    let mut start = 0;
    let mut number: u32 = 1;
    let mut i = 0;
    while i < text.len() {
        if text[i] == b'\n' {
            let mut end = i;
            if end > start && text[end - 1] == b'\r' {
                end -= 1;
            }
            out.push((sub(text, start, end), number));
            number = number.saturating_add(1);
            start = i + 1;
        }
        i += 1;
    }
    if start < text.len() {
        out.push((sub(text, start, text.len()), number));
    }
    out
}

/// `bytes` without leading white space (`str::trim_start`).
pub(crate) fn trim_start(bytes: &[u8]) -> &[u8] {
    let mut start = 0;
    loop {
        let ws = ws_len(bytes, start);
        if ws == 0 || start >= bytes.len() {
            break;
        }
        start += ws;
    }
    sub(bytes, start, bytes.len())
}

/// The first place `needle` stands in `hay`.
pub(crate) fn find(hay: &[u8], needle: &[u8]) -> Option<usize> {
    if needle.is_empty() {
        return Some(0);
    }
    if needle.len() > hay.len() {
        return None;
    }
    let mut i = 0;
    while i + needle.len() <= hay.len() {
        if sub(hay, i, i + needle.len()) == needle {
            return Some(i);
        }
        i += 1;
    }
    None
}

/// The first place `byte` stands in `hay`.
pub(crate) fn find_byte(hay: &[u8], byte: u8) -> Option<usize> {
    let mut i = 0;
    while i < hay.len() {
        if hay[i] == byte {
            return Some(i);
        }
        i += 1;
    }
    None
}

/// True when `needle` stands anywhere in `hay`.
pub(crate) fn contains(hay: &[u8], needle: &[u8]) -> bool {
    find(hay, needle).is_some()
}

/// A PEP 508 requirement: the name, and the version part as written. `None` for an
/// option line, a URL or a path.
pub(crate) fn parse_requirement(raw: &[u8]) -> Option<(String, Option<String>)> {
    let line = match find_byte(raw, b';') {
        Some(cut) => trim(sub(raw, 0, cut)),
        None => trim(raw),
    };
    let mut name_end = 0;
    while name_end < line.len() {
        let b = line[name_end];
        if !(b.is_ascii_alphanumeric() || b == b'.' || b == b'_' || b == b'-') {
            break;
        }
        name_end += 1;
    }
    let name = sub(line, 0, name_end);
    if name.is_empty() || !name[0].is_ascii_alphanumeric() {
        return None;
    }
    let mut rest = trim_start(sub(line, name_end, line.len()));
    // Extras: name[extra1,extra2]
    if at(rest, 0) == b'[' && !rest.is_empty() {
        let after = sub(rest, 1, rest.len());
        rest = match find_byte(after, b']') {
            Some(close) => trim_start(sub(after, close + 1, after.len())),
            None => &[],
        };
    }
    if !rest.is_empty() && (rest[0] == b'/' || rest[0] == b':' || rest[0] == b'\\') {
        // A path or a URL that happened to start with letters.
        return None;
    }
    let mut version = trim(rest);
    let mut start = 0;
    while start < version.len() && version[start] == b'(' {
        start += 1;
    }
    let mut end = version.len();
    while end > start && version[end - 1] == b')' {
        end -= 1;
    }
    version = trim(sub(version, start, end));
    let version = if version.is_empty() {
        None
    } else {
        Some(string_of(version))
    };
    Some((string_of(name), version))
}

// ---------------------------------------------------------------------------
// requirements*.txt
// ---------------------------------------------------------------------------

pub(crate) fn requirements(text: &[u8], file_name: &[u8], out: &mut Vec<Dep>) {
    let mut lower: Vec<u8> = Vec::with_capacity(file_name.len());
    for byte in file_name {
        lower.push(byte.to_ascii_lowercase());
    }
    let mut scope = "runtime";
    for word in [&b"dev"[..], b"test", b"lint", b"doc"] {
        if contains(&lower, word) {
            scope = "dev";
        }
    }
    for (raw, number) in lines_of(text) {
        // A comment starts the line or follows a blank.
        let line = match find(raw, b" #") {
            Some(cut) => sub(raw, 0, cut),
            None => raw,
        };
        let mut line = trim(line);
        let mut end = line.len();
        while end > 0 && line[end - 1] == b'\\' {
            end -= 1;
        }
        line = trim(sub(line, 0, end));
        if line.is_empty() || line[0] == b'#' || line[0] == b'-' {
            continue;
        }
        if let Some((name, version)) = parse_requirement(line) {
            out.push(dep(
                "pypi",
                "requires",
                &name,
                version.as_deref(),
                Some(scope),
                number,
            ));
        }
    }
}

// ---------------------------------------------------------------------------
// setup.cfg
// ---------------------------------------------------------------------------

/// `[metadata]` name and version, and the requirement lists of `[options]` and
/// `[options.extras_require]`, one requirement per line.
pub(crate) fn setup_cfg(text: &[u8], out: &mut Vec<Dep>) {
    let mut section: Vec<u8> = Vec::new();
    // The list a continuation line belongs to.
    let mut list_scope: Option<&'static str> = None;
    let mut name: Option<(String, u32)> = None;
    let mut version: Option<String> = None;
    let mut requires: Vec<Dep> = Vec::new();
    for (raw, line_no) in lines_of(text) {
        let trimmed = trim(raw);
        if trimmed.is_empty() || trimmed[0] == b'#' || trimmed[0] == b';' {
            continue;
        }
        let continuation = !raw.is_empty() && (raw[0] == b' ' || raw[0] == b'\t');
        if continuation {
            if let Some(scope) = list_scope
                && let Some((package, version)) = parse_requirement(trimmed)
            {
                requires.push(dep(
                    "pypi",
                    "requires",
                    &package,
                    version.as_deref(),
                    Some(scope),
                    line_no,
                ));
            }
            continue;
        }
        list_scope = None;
        if trimmed[0] == b'[' {
            let header = sub(trimmed, 1, trimmed.len());
            let mut end = header.len();
            while end > 0 && header[end - 1] == b']' {
                end -= 1;
            }
            section.clear();
            section.extend_from_slice(trim(sub(header, 0, end)));
            continue;
        }
        let mut split = None;
        let mut k = 0;
        while k < trimmed.len() {
            if trimmed[k] == b'=' || trimmed[k] == b':' {
                split = Some(k);
                break;
            }
            k += 1;
        }
        let Some(split) = split else {
            continue;
        };
        let key = trim(sub(trimmed, 0, split));
        let value = trim(sub(trimmed, split + 1, trimmed.len()));
        let section_text: &[u8] = &section;
        if section_text == b"metadata" && key == b"name" {
            name = Some((string_of(value), line_no));
        } else if section_text == b"metadata" && key == b"version" {
            version = Some(string_of(value));
        } else if section_text == b"options" && key == b"install_requires" {
            list_scope = Some("runtime");
        } else if section_text == b"options" && key == b"setup_requires" {
            list_scope = Some("build");
        } else if section_text == b"options" && key == b"tests_require" {
            list_scope = Some("dev");
        } else if section_text == b"options.extras_require" {
            list_scope = Some("optional");
        }
        // A list may start on the key's own line.
        if let Some(scope) = list_scope
            && let Some((package, version)) = parse_requirement(value)
        {
            requires.push(dep(
                "pypi",
                "requires",
                &package,
                version.as_deref(),
                Some(scope),
                line_no,
            ));
        }
    }
    if let Some((name, line)) = name {
        // `attr:` and `file:` versions are computed elsewhere.
        let version = version.filter(|v| !contains(v.as_bytes(), b":"));
        out.push(dep(
            "pypi",
            "provides",
            &name,
            version.as_deref(),
            None,
            line,
        ));
    }
    out.extend(requires);
}

// ---------------------------------------------------------------------------
// pyproject.toml
// ---------------------------------------------------------------------------

/// True when the entry's path is `prefix` followed by exactly `extra` more parts.
fn under(entry: &Entry, prefix: &[&str], extra: usize) -> bool {
    if entry.path.len() != prefix.len() + extra {
        return false;
    }
    let mut i = 0;
    while i < prefix.len() {
        if entry.path[i] != prefix[i] {
            return false;
        }
        i += 1;
    }
    true
}

/// True when the entry's path starts with `prefix` and goes on.
fn below(entry: &Entry, prefix: &[&str]) -> bool {
    if entry.path.len() <= prefix.len() {
        return false;
    }
    let mut i = 0;
    while i < prefix.len() {
        if entry.path[i] != prefix[i] {
            return false;
        }
        i += 1;
    }
    true
}

/// The first string value at exactly `path`.
fn string_at<'e>(entries: &'e [Entry], path: &[&str]) -> Option<(&'e str, u32)> {
    for entry in entries {
        if under(entry, path, 0)
            && let Value::Str(text) = &entry.value
        {
            let line = match entry.lines.last() {
                Some(line) => *line,
                None => 1,
            };
            return Some((text.as_str(), line));
        }
    }
    None
}

/// True when anything is written at or below `path`.
fn has_table(entries: &[Entry], path: &[&str]) -> bool {
    for entry in entries {
        if under(entry, path, 0) {
            if let Value::Table = entry.value {
                return true;
            }
        } else if below(entry, path) {
            return true;
        }
    }
    false
}

/// The requirement strings of the first array at exactly `path`.
fn requirement_array(entries: &[Entry], path: &[&str], scope: &str, out: &mut Vec<Dep>) {
    for entry in entries {
        if !under(entry, path, 0) {
            continue;
        }
        if let Value::Array(items) = &entry.value {
            for (text, line) in items {
                if let Some((name, version)) = parse_requirement(text.as_bytes()) {
                    out.push(dep(
                        "pypi",
                        "requires",
                        &name,
                        version.as_deref(),
                        Some(scope),
                        *line,
                    ));
                }
            }
        }
        return;
    }
}

/// The names of the keys directly under `path`, each once, in file order.
fn keys_under(entries: &[Entry], path: &[&str]) -> Vec<String> {
    let mut names: Vec<String> = Vec::new();
    for entry in entries {
        if below(entry, path) {
            let name = &entry.path[path.len()];
            let mut known = false;
            for seen in &names {
                if seen == name {
                    known = true;
                }
            }
            if !known {
                names.push(name.clone());
            }
        }
    }
    names
}

/// Poetry's dependency tables: `name = "^1"` or `name = { version = "^1", optional =
/// true }`, the key's line; `python` is not a package.
fn poetry_table(entries: &[Entry], path: &[&str], scope: &str, out: &mut Vec<Dep>) {
    for name in keys_under(entries, path) {
        if name == "python" {
            continue;
        }
        let mut line = u32::MAX;
        let mut string: Option<&str> = None;
        let mut table = false;
        let mut version: Option<&str> = None;
        let mut optional = false;
        let at = path.len();
        for entry in entries {
            if !below(entry, path) || entry.path[at] != name {
                continue;
            }
            if let Some(l) = entry.lines.get(at)
                && *l < line
            {
                line = *l;
            }
            let rest = entry.path.len() - at - 1;
            match &entry.value {
                Value::Str(text) => {
                    if rest == 0 {
                        if string.is_none() {
                            string = Some(text.as_str());
                        }
                    } else {
                        table = true;
                        if rest == 1 && entry.path[at + 1] == "version" && version.is_none() {
                            version = Some(text.as_str());
                        }
                    }
                }
                Value::Bool(flag) => {
                    if rest > 0 {
                        table = true;
                        if rest == 1 && entry.path[at + 1] == "optional" {
                            optional = *flag;
                        }
                    }
                }
                Value::Table => table = true,
                Value::Other | Value::Array(_) => {
                    if rest > 0 {
                        table = true;
                    }
                }
            }
        }
        if line == u32::MAX {
            continue;
        }
        if let Some(version) = string {
            out.push(dep(
                "pypi",
                "requires",
                &name,
                Some(version),
                Some(scope),
                line,
            ));
        } else if table {
            let scope = if optional && scope == "runtime" {
                "optional"
            } else {
                scope
            };
            out.push(dep("pypi", "requires", &name, version, Some(scope), line));
        }
    }
}

pub(crate) fn pyproject(text: &[u8], out: &mut Vec<Dep>) {
    if too_nested(text) {
        return;
    }
    let entries = read_toml(text);
    let has_project = has_table(&entries, &["project"]);
    let has_poetry = has_table(&entries, &["tool", "poetry"]);
    // The package itself: `[project]`, else `[tool.poetry]`.
    let mut provided = false;
    if has_project && let Some((name, line)) = string_at(&entries, &["project", "name"]) {
        let version = string_at(&entries, &["project", "version"]).map(|(v, _)| v);
        out.push(dep("pypi", "provides", name, version, None, line));
        provided = true;
    }
    if !provided
        && has_poetry
        && let Some((name, line)) = string_at(&entries, &["tool", "poetry", "name"])
    {
        let version = string_at(&entries, &["tool", "poetry", "version"]).map(|(v, _)| v);
        out.push(dep("pypi", "provides", name, version, None, line));
    }
    if has_project {
        requirement_array(&entries, &["project", "dependencies"], "runtime", out);
        for extra in keys_under(&entries, &["project", "optional-dependencies"]) {
            requirement_array(
                &entries,
                &["project", "optional-dependencies", extra.as_str()],
                "optional",
                out,
            );
        }
    }
    requirement_array(&entries, &["build-system", "requires"], "build", out);
    for group in keys_under(&entries, &["dependency-groups"]) {
        requirement_array(&entries, &["dependency-groups", group.as_str()], "dev", out);
    }
    if has_poetry {
        poetry_table(
            &entries,
            &["tool", "poetry", "dependencies"],
            "runtime",
            out,
        );
        poetry_table(
            &entries,
            &["tool", "poetry", "dev-dependencies"],
            "dev",
            out,
        );
        for group in keys_under(&entries, &["tool", "poetry", "group"]) {
            poetry_table(
                &entries,
                &["tool", "poetry", "group", group.as_str(), "dependencies"],
                "dev",
                out,
            );
        }
    }
}
