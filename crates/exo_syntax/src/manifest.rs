//! Package manifests into `dep` rows: what a manifest provides and what it requires.
//!
//! A manifest is recognised by its file name. All ten of the reference's formats are
//! read: `Cargo.toml` here, with a small TOML reader of its own (tables, dotted keys,
//! inline tables, strings and arrays of strings, which is all the rows are made of),
//! `package.json` in `npm.rs`, `go.mod` in `gomod.rs`, `pyproject.toml` (through the
//! TOML reader), `requirements*.txt` and `setup.cfg` in `pypi.rs`, `pom.xml` and
//! `*.csproj` in `xmlman.rs`, `Gemfile` and `*.gemspec` in `gem.rs`. Anything
//! unreadable gives no rows rather than
//! an error, as in the reference: a manifest is found by name, so an odd file with
//! that name must not stop an ingest.

use crate::model::{Dep, Error};
use crate::text::{at, char_len, trim};

/// Deeper bracket nesting than this is not a manifest anyone wrote.
pub const MAX_MANIFEST_NESTING: usize = 64;
/// At most this many `dep` rows per manifest.
pub const MAX_DEPS_PER_FILE: usize = 20_000;
/// A package name or version longer than this is not kept.
pub const MAX_FIELD_BYTES: usize = 200;

/// Which manifest format a path names, as the reference names them: `cargo`, `npm`,
/// `pyproject`, `setup.cfg`, `go.mod`, `pom`, `gemfile`, `csproj`, `gemspec` or
/// `requirements`.
pub fn manifest_kind(path: &str) -> Option<&'static str> {
    let bytes = path.as_bytes();
    let name = base_name(bytes);
    if name == b"Cargo.toml" {
        return Some("cargo");
    }
    if name == b"package.json" {
        return Some("npm");
    }
    if name == b"pyproject.toml" {
        return Some("pyproject");
    }
    if name == b"setup.cfg" {
        return Some("setup.cfg");
    }
    if name == b"go.mod" {
        return Some("go.mod");
    }
    if name == b"pom.xml" {
        return Some("pom");
    }
    if name == b"Gemfile" {
        return Some("gemfile");
    }
    if name.ends_with(b".csproj") {
        return Some("csproj");
    }
    if name.ends_with(b".gemspec") {
        return Some("gemspec");
    }
    if name.ends_with(b".txt")
        && (name.starts_with(b"requirements")
            || name.ends_with(b"-requirements.txt")
            || name.ends_with(b"_requirements.txt")
            || base_name(dir_name(bytes)) == b"requirements")
    {
        return Some("requirements");
    }
    None
}

fn base_name(path: &[u8]) -> &[u8] {
    let mut i = path.len();
    while i > 0 && path[i - 1] != b'/' {
        i -= 1;
    }
    match path.get(i..) {
        Some(name) => name,
        None => path,
    }
}

fn dir_name(path: &[u8]) -> &[u8] {
    let mut i = path.len();
    while i > 0 && path[i - 1] != b'/' {
        i -= 1;
    }
    if i == 0 {
        return &[];
    }
    match path.get(..i - 1) {
        Some(dir) => dir,
        None => &[],
    }
}

/// The packages the manifest at `path` names, in file order: every format the
/// reference reads (`Cargo.toml`, `go.mod`, `package.json`, `pyproject.toml`,
/// `requirements*.txt`, `setup.cfg`, `pom.xml`, `*.csproj`, `Gemfile`, `*.gemspec`). No
/// rows for a path that is no manifest, and none for content that cannot be read.
/// Never an error today; the `Result` stays for a format that might not be read.
pub fn manifest(path: &str, source: &[u8]) -> Result<Vec<Dep>, Error> {
    let Some(kind) = manifest_kind(path) else {
        return Ok(Vec::new());
    };
    if source.len() > crate::MAX_PARSE_BYTES || core::str::from_utf8(source).is_err() {
        return Ok(Vec::new());
    }
    let mut found: Vec<Dep> = Vec::new();
    if kind == "npm" {
        crate::npm::npm(source, &mut found);
    } else if kind == "go.mod" {
        crate::gomod::go_mod(source, &mut found);
    } else if kind == "pyproject" {
        crate::pypi::pyproject(source, &mut found);
    } else if kind == "requirements" {
        crate::pypi::requirements(source, base_name(path.as_bytes()), &mut found);
    } else if kind == "setup.cfg" {
        crate::pypi::setup_cfg(source, &mut found);
    } else if kind == "pom" {
        crate::xmlman::pom(source, &mut found);
    } else if kind == "csproj" {
        crate::xmlman::csproj(source, &mut found);
    } else if kind == "gemfile" {
        crate::gem::gemfile(source, &mut found);
    } else if kind == "gemspec" {
        crate::gem::gemspec(source, &mut found);
    } else {
        cargo(source, &mut found);
    }
    // File order; rows of one line keep the order they were found in.
    let mut order: Vec<(u32, usize)> = Vec::new();
    let mut i = 0;
    while i < found.len() {
        let dep = &found[i];
        let version_ok = match &dep.version {
            Some(version) => version.len() <= MAX_FIELD_BYTES,
            None => true,
        };
        if !dep.package.is_empty() && dep.package.len() <= MAX_FIELD_BYTES && version_ok {
            let line = dep.line.unwrap_or_default();
            order.push((line, i));
        }
        i += 1;
    }
    order.sort_unstable();
    let mut deps: Vec<Dep> = Vec::new();
    let mut k = 0;
    while k < order.len() && k < MAX_DEPS_PER_FILE {
        let mut dep = found[order[k].1].clone();
        dep.local_id = k as u32;
        deps.push(dep);
        k += 1;
    }
    Ok(deps)
}

/// True when brackets nest deeper than [`MAX_MANIFEST_NESTING`]. Counts every bracket,
/// also those inside strings, which only makes it stricter.
pub(crate) fn too_nested(text: &[u8]) -> bool {
    let mut depth: usize = 0;
    for byte in text {
        match *byte {
            b'[' | b'{' => {
                depth += 1;
                if depth > MAX_MANIFEST_NESTING {
                    return true;
                }
            }
            b']' | b'}' => depth = depth.saturating_sub(1),
            _ => {}
        }
    }
    false
}

// ---------------------------------------------------------------------------
// TOML
// ---------------------------------------------------------------------------

/// The deepest key a row is made of has five parts
/// (`target.<name>.dependencies.<package>.version`).
const MAX_KEY_PARTS: usize = 8;

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum Value {
    Str(String),
    Bool(bool),
    /// A table: a `[header]` or `{ ... }`, whatever is in it.
    Table,
    /// An array: its strings that stand directly in it, each with the line its quote
    /// is on. Other items (numbers, tables, arrays) are left out.
    Array(Vec<(String, u32)>),
    /// A number, a date.
    Other,
}

/// One key of the document with its value: the full path of the key, and for each part
/// of the path the line it was written on.
pub(crate) struct Entry {
    pub(crate) path: Vec<String>,
    pub(crate) lines: Vec<u32>,
    pub(crate) value: Value,
}

/// An open inline table.
struct Inline {
    /// How long the path was before the table's key.
    base: usize,
    /// How many entries there were before the table.
    mark: usize,
    /// Its key was read; when not, nothing in it is kept.
    keep: bool,
    /// A value was read and no comma after it yet.
    need_comma: bool,
}

struct Toml<'a> {
    src: &'a [u8],
    i: usize,
    line: u32,
    /// The path of the table being filled, then of the key being read.
    path: Vec<String>,
    lines: Vec<u32>,
    entries: Vec<Entry>,
}

/// Reads a TOML document into its keys. A line that cannot be read is left out and
/// reading goes on with the next.
pub(crate) fn read_toml(src: &[u8]) -> Vec<Entry> {
    let mut toml = Toml {
        src,
        i: 0,
        line: 1,
        path: Vec::new(),
        lines: Vec::new(),
        entries: Vec::new(),
    };
    if at(src, 0) == 0xEF && at(src, 1) == 0xBB && at(src, 2) == 0xBF {
        toml.i = 3;
    }
    toml.run();
    toml.entries
}

impl<'a> Toml<'a> {
    fn peek(&self) -> u8 {
        at(self.src, self.i)
    }

    fn done(&self) -> bool {
        self.i >= self.src.len()
    }

    /// Skips blanks; with `lines`, also line ends and comments.
    fn skip(&mut self, lines: bool) {
        while !self.done() {
            let b = self.peek();
            if b == b' ' || b == b'\t' || b == b'\r' {
                self.i += 1;
            } else if lines && b == b'\n' {
                self.line += 1;
                self.i += 1;
            } else if lines && b == b'#' {
                while !self.done() && self.peek() != b'\n' {
                    self.i += 1;
                }
            } else {
                return;
            }
        }
    }

    fn skip_line(&mut self) {
        while !self.done() && self.peek() != b'\n' {
            self.i += 1;
        }
    }

    fn cut(&mut self, len: usize) {
        while self.path.len() > len {
            self.path.pop();
        }
        while self.lines.len() > len {
            self.lines.pop();
        }
    }

    /// Keeps the key being read with its value. No row is made of a key deeper than
    /// [`MAX_KEY_PARTS`]: such a key is kept cut, as something in a table, so that a
    /// long header cannot be copied once for every key under it.
    fn emit(&mut self, value: Value) {
        let mut path: Vec<String> = Vec::new();
        let mut lines: Vec<u32> = Vec::new();
        let mut k = 0;
        while k < self.path.len() && k < MAX_KEY_PARTS {
            path.push(self.path[k].clone());
            lines.push(match self.lines.get(k) {
                Some(line) => *line,
                None => self.line,
            });
            k += 1;
        }
        let value = if self.path.len() > MAX_KEY_PARTS {
            Value::Other
        } else {
            value
        };
        self.entries.push(Entry { path, lines, value });
    }

    fn run(&mut self) {
        let mut inline: Vec<Inline> = Vec::new();
        while !self.done() {
            self.skip(true);
            if self.done() {
                break;
            }
            let b = self.peek();
            if let Some(top) = inline.last_mut() {
                if b == b'}' {
                    self.i += 1;
                    self.close(&mut inline, false);
                    continue;
                }
                if b == b',' {
                    self.i += 1;
                    top.need_comma = false;
                    continue;
                }
                if top.need_comma {
                    // A key with no comma before it: the table is given up, to its end.
                    self.skip_inline();
                    self.close(&mut inline, true);
                    continue;
                }
            } else if b == b'[' {
                self.cut(0);
                if self.header() {
                    self.emit(Value::Table);
                } else {
                    // Keys under a header that cannot be read belong to no table.
                    self.cut(0);
                    self.path.push(String::from("\u{0}"));
                    self.lines.push(self.line);
                }
                self.skip_line();
                continue;
            }
            let base = self.path.len();
            let mut keep = self.keys();
            if keep {
                self.skip(false);
                keep = self.peek() == b'=';
            }
            if !keep {
                // Not a key: what is before the next `=` is left out with its value.
                self.cut(base);
                while !self.done() && self.peek() != b'=' {
                    if self.peek() == b'\n' {
                        self.line += 1;
                    }
                    self.i += 1;
                }
                if self.done() {
                    break;
                }
            }
            self.i += 1;
            self.skip(false);
            let b = self.peek();
            if b == b'{' {
                self.i += 1;
                let mark = self.entries.len();
                if keep {
                    self.emit(Value::Table);
                }
                inline.push(Inline {
                    base,
                    mark,
                    keep,
                    need_comma: false,
                });
                continue;
            }
            let value = if b == b'"' || b == b'\'' {
                Value::Str(self.string())
            } else if b == b'[' {
                Value::Array(self.array())
            } else {
                let start = self.i;
                while !self.done() && !matches!(self.peek(), b'\n' | b',' | b'}' | b'#') {
                    self.i += 1;
                }
                let word = trim(match self.src.get(start..self.i) {
                    Some(word) => word,
                    None => &[],
                });
                if word == b"true" {
                    Value::Bool(true)
                } else if word == b"false" {
                    Value::Bool(false)
                } else {
                    Value::Other
                }
            };
            if keep {
                self.emit(value);
            }
            self.cut(base);
            match inline.last_mut() {
                Some(top) => top.need_comma = true,
                // Whatever else is on the line is not read.
                None => self.skip_line(),
            }
        }
    }

    /// The innermost inline table ends. With `empty`, or when its key could not be
    /// read, what it held is left out.
    fn close(&mut self, inline: &mut Vec<Inline>, empty: bool) {
        let Some(frame) = inline.pop() else {
            return;
        };
        let keep = if frame.keep {
            frame.mark + 1
        } else {
            frame.mark
        };
        if empty || !frame.keep {
            while self.entries.len() > keep {
                self.entries.pop();
            }
        }
        self.cut(frame.base);
        match inline.last_mut() {
            Some(top) => top.need_comma = true,
            None => self.skip_line(),
        }
    }

    /// From inside an inline table to after its `}`, or to the end.
    fn skip_inline(&mut self) {
        let mut depth: usize = 0;
        while !self.done() {
            let b = self.peek();
            if b == b'"' || b == b'\'' {
                self.string();
                continue;
            }
            if b == b'\n' {
                self.line += 1;
            } else if b == b'#' {
                self.skip_line();
                continue;
            } else if b == b'{' || b == b'[' {
                depth += 1;
            } else if b == b'}' || b == b']' {
                if depth == 0 {
                    self.i += 1;
                    return;
                }
                depth -= 1;
            }
            self.i += 1;
        }
    }

    /// `[a.b]` or `[[a.b]]`, from its `[`. The path is set to the table's.
    fn header(&mut self) -> bool {
        self.i += 1;
        let array = self.peek() == b'[';
        if array {
            self.i += 1;
        }
        if !self.keys() {
            return false;
        }
        self.skip(false);
        if self.peek() != b']' {
            return false;
        }
        self.i += 1;
        if array {
            if self.peek() != b']' {
                return false;
            }
            self.i += 1;
            // The tables of an array are not the table of that name: their keys go
            // under a name nothing asks for.
            let mut path: Vec<String> = Vec::new();
            let mut lines: Vec<u32> = Vec::new();
            path.push(String::from("\u{0}"));
            lines.push(self.line);
            let mut k = 0;
            while k < self.path.len() {
                path.push(self.path[k].clone());
                lines.push(self.line);
                k += 1;
            }
            self.path = path;
            self.lines = lines;
        }
        self.skip(false);
        self.done() || self.peek() == b'\n' || self.peek() == b'#'
    }

    /// A dotted key, added to the path.
    fn keys(&mut self) -> bool {
        let mut first = true;
        loop {
            self.skip(false);
            let b = self.peek();
            let key = if b == b'"' || b == b'\'' {
                self.string()
            } else {
                let start = self.i;
                while !self.done()
                    && (self.peek().is_ascii_alphanumeric()
                        || self.peek() == b'_'
                        || self.peek() == b'-')
                {
                    self.i += 1;
                }
                if self.i == start && first {
                    return false;
                }
                // After a dot, a key that is not there is an empty one.
                let mut key = String::new();
                push(&mut key, self.src, start, self.i);
                key
            };
            self.path.push(key);
            self.lines.push(self.line);
            self.skip(false);
            if self.peek() != b'.' {
                return true;
            }
            self.i += 1;
            first = false;
        }
    }

    /// A string, from its quote: basic or literal, on one line or with three quotes.
    /// One that is not closed ends with its line, or with the text when it has three
    /// quotes.
    fn string(&mut self) -> String {
        let src = self.src;
        let quote = self.peek();
        let basic = quote == b'"';
        let triple = at(src, self.i + 1) == quote && at(src, self.i + 2) == quote;
        self.i += if triple { 3 } else { 1 };
        if triple {
            // A line end directly after the quotes is not part of the string.
            if self.peek() == b'\r' && at(src, self.i + 1) == b'\n' {
                self.i += 1;
            }
            if self.peek() == b'\n' {
                self.line += 1;
                self.i += 1;
            }
        }
        let mut out = String::new();
        while !self.done() {
            let b = self.peek();
            if b == quote {
                if !triple {
                    self.i += 1;
                    return out;
                }
                if at(src, self.i + 1) == quote && at(src, self.i + 2) == quote {
                    self.i += 3;
                    // Up to two more quotes belong to the string.
                    let mut extra = 0;
                    while extra < 2 && self.peek() == quote {
                        push_code(&mut out, quote as u32);
                        self.i += 1;
                        extra += 1;
                    }
                    return out;
                }
                push_code(&mut out, quote as u32);
                self.i += 1;
            } else if b == b'\n' {
                if !triple {
                    return out;
                }
                push_code(&mut out, 10);
                self.line += 1;
                self.i += 1;
            } else if b == b'\\' && basic {
                self.i += 1;
                self.escape(&mut out, triple);
            } else {
                let len = char_len(b);
                push(&mut out, src, self.i, self.i + len);
                self.i += len;
            }
        }
        out
    }

    /// The escape after a backslash in a basic string. One that is no escape stands
    /// as it is written; a code that is no character is U+FFFD.
    fn escape(&mut self, out: &mut String, triple: bool) {
        let b = self.peek();
        let code = match b {
            b'b' => 8,
            b't' => 9,
            b'n' => 10,
            b'f' => 12,
            b'r' => 13,
            b'e' => 27,
            b'"' => 34,
            b'\\' => 92,
            _ => 0,
        };
        if code != 0 {
            self.i += 1;
            push_code(out, code);
            return;
        }
        if b == b'u' || b == b'U' || b == b'x' {
            let digits = if b == b'u' {
                4
            } else if b == b'U' {
                8
            } else {
                2
            };
            let mut code: u32 = 0;
            let mut k = 0;
            while k < digits {
                match hex_digit(at(self.src, self.i + 1 + k)) {
                    Some(digit) => code = code.saturating_mul(16).saturating_add(digit),
                    None => break,
                }
                k += 1;
            }
            if k == digits {
                self.i += 1 + digits;
                if !push_code(out, code) {
                    push_code(out, 0xFFFD);
                }
                return;
            }
        }
        if triple && matches!(b, b' ' | b'\t' | b'\r' | b'\n') {
            // A backslash at the end of a line joins it to the next text.
            while !self.done() && matches!(self.peek(), b' ' | b'\t' | b'\r' | b'\n') {
                if self.peek() == b'\n' {
                    self.line += 1;
                }
                self.i += 1;
            }
            return;
        }
        push_code(out, 92);
    }

    /// An array, from its `[`: read past, strings and comments in it too. Returns the
    /// strings that stand directly in it, with their lines.
    fn array(&mut self) -> Vec<(String, u32)> {
        let mut items: Vec<(String, u32)> = Vec::new();
        let mut depth: usize = 0;
        while !self.done() {
            let b = self.peek();
            if b == b'"' || b == b'\'' {
                let line = self.line;
                let text = self.string();
                if depth == 1 {
                    items.push((text, line));
                }
                continue;
            }
            if b == b'#' {
                self.skip_line();
                continue;
            }
            if b == b'\n' {
                self.line += 1;
            } else if b == b'[' || b == b'{' {
                depth += 1;
            } else if b == b']' || b == b'}' {
                depth = depth.saturating_sub(1);
                if depth == 0 {
                    self.i += 1;
                    return items;
                }
            }
            self.i += 1;
        }
        items
    }
}

pub(crate) fn hex_digit(byte: u8) -> Option<u32> {
    match byte {
        b'0'..=b'9' => Some((byte - b'0') as u32),
        b'a'..=b'f' => Some((byte - b'a') as u32 + 10),
        b'A'..=b'F' => Some((byte - b'A') as u32 + 10),
        _ => None,
    }
}

/// Appends the character with this code. False when there is none.
pub(crate) fn push_code(out: &mut String, code: u32) -> bool {
    let mut bytes = [0u8; 4];
    let len = if code < 0x80 {
        bytes[0] = code as u8;
        1
    } else if code < 0x800 {
        bytes[0] = 0xC0 | (code >> 6) as u8;
        bytes[1] = 0x80 | (code & 0x3F) as u8;
        2
    } else if code < 0x1_0000 {
        bytes[0] = 0xE0 | (code >> 12) as u8;
        bytes[1] = 0x80 | ((code >> 6) & 0x3F) as u8;
        bytes[2] = 0x80 | (code & 0x3F) as u8;
        3
    } else if code < 0x11_0000 {
        bytes[0] = 0xF0 | (code >> 18) as u8;
        bytes[1] = 0x80 | ((code >> 12) & 0x3F) as u8;
        bytes[2] = 0x80 | ((code >> 6) & 0x3F) as u8;
        bytes[3] = 0x80 | (code & 0x3F) as u8;
        4
    } else {
        return false;
    };
    // Rejects the surrogates.
    match core::str::from_utf8(&bytes[..len]) {
        Ok(text) => {
            out.push_str(text);
            true
        }
        Err(_) => false,
    }
}

fn push(out: &mut String, src: &[u8], start: usize, end: usize) {
    if let Some(bytes) = src.get(start..end)
        && let Ok(text) = core::str::from_utf8(bytes)
    {
        out.push_str(text);
    }
}

// ---------------------------------------------------------------------------
// Cargo.toml
// ---------------------------------------------------------------------------

const SCOPES: [(&str, &str); 3] = [
    ("dependencies", "runtime"),
    ("dev-dependencies", "dev"),
    ("build-dependencies", "build"),
];

fn scope_of(key: &str) -> Option<&'static str> {
    for (name, scope) in SCOPES {
        if name == key {
            return Some(scope);
        }
    }
    None
}

/// Where the name of a dependency stands in the path of a key, and its scope: under
/// `dependencies` and its kin at the root, in `workspace` and in `target.<name>`.
fn dependency_of(path: &[String]) -> Option<(usize, &'static str)> {
    let first = path.first()?;
    let at = if first == "workspace" {
        1
    } else if first == "target" {
        2
    } else {
        0
    };
    if path.len() < at + 2 {
        return None;
    }
    let key = path.get(at)?;
    match scope_of(key.as_str()) {
        Some(scope) => Some((at + 1, scope)),
        None => None,
    }
}

fn is_path(entry: &Entry, a: &str, b: &str) -> bool {
    entry.path.len() == 2 && entry.path[0] == a && entry.path[1] == b
}

fn clean(text: &str) -> String {
    let mut out = String::new();
    let trimmed = trim(text.as_bytes());
    push(&mut out, trimmed, 0, trimmed.len());
    out
}

fn cargo(text: &[u8], out: &mut Vec<Dep>) {
    if too_nested(text) {
        return;
    }
    let entries = read_toml(text);
    // The package: its name, and its version when that is written here.
    let mut name: Option<&Entry> = None;
    let mut version: Option<&str> = None;
    for entry in &entries {
        if let Value::Str(text) = &entry.value {
            if is_path(entry, "package", "name") && name.is_none() {
                name = Some(entry);
            } else if is_path(entry, "package", "version") && version.is_none() {
                version = Some(text.as_str());
            }
        }
    }
    if let Some(entry) = name
        && let Value::Str(text) = &entry.value
    {
        out.push(dep(
            "cargo",
            "provides",
            text,
            version,
            None,
            entry.lines[1],
        ));
    }
    // The keys of each dependency, together.
    let mut keyed: Vec<Keyed<'_>> = Vec::new();
    let mut i = 0;
    while i < entries.len() {
        if let Some((at, scope)) = dependency_of(&entries[i].path) {
            keyed.push(Keyed {
                entry: &entries[i],
                index: i,
                at,
                scope,
            });
        }
        i += 1;
    }
    keyed.sort_unstable_by(keyed_order);
    let mut k = 0;
    while k < keyed.len() {
        let first = keyed[k].entry;
        let at = keyed[k].at;
        let scope = keyed[k].scope;
        let name = first.path[at].as_str();
        let mut line = u32::MAX;
        let mut string: Option<&str> = None;
        let mut table = false;
        let mut version: Option<&str> = None;
        let mut package: Option<&str> = None;
        let mut optional = false;
        let mut end = k;
        while end < keyed.len() && same_dependency(&keyed[k], &keyed[end]) {
            let entry = keyed[end].entry;
            if entry.lines[at] < line {
                line = entry.lines[at];
            }
            let rest = entry.path.len() - at - 1;
            match &entry.value {
                Value::Str(text) => {
                    // Of a key written twice the first is kept.
                    if rest == 0 {
                        if string.is_none() {
                            string = Some(text.as_str());
                        }
                    } else {
                        table = true;
                        if rest == 1 && entry.path[at + 1] == "version" {
                            if version.is_none() {
                                version = Some(text.as_str());
                            }
                        } else if rest == 1 && entry.path[at + 1] == "package" && package.is_none()
                        {
                            package = Some(text.as_str());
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
            end += 1;
        }
        k = end;
        if let Some(version) = string {
            out.push(dep(
                "cargo",
                "requires",
                name,
                Some(version),
                Some(scope),
                line,
            ));
        } else if table {
            // `package = "real-name"` renames; `optional = true` is a scope.
            let scope = if optional && scope == "runtime" {
                "optional"
            } else {
                scope
            };
            let package = match package {
                Some(package) => package,
                None => name,
            };
            out.push(dep(
                "cargo",
                "requires",
                package,
                version,
                Some(scope),
                line,
            ));
        }
    }
}

/// A key that belongs to a dependency: `at` is where the dependency's name stands in
/// its path.
struct Keyed<'a> {
    entry: &'a Entry,
    index: usize,
    at: usize,
    scope: &'static str,
}

/// By the path up to the dependency's name, then by place in the file.
fn keyed_order(a: &Keyed<'_>, b: &Keyed<'_>) -> core::cmp::Ordering {
    let mut i = 0;
    loop {
        let left = if i <= a.at { a.entry.path.get(i) } else { None };
        let right = if i <= b.at { b.entry.path.get(i) } else { None };
        match (left, right) {
            (None, None) => return a.index.cmp(&b.index),
            (None, Some(_)) => return core::cmp::Ordering::Less,
            (Some(_), None) => return core::cmp::Ordering::Greater,
            (Some(l), Some(r)) => {
                let order = l.as_bytes().cmp(r.as_bytes());
                if order != core::cmp::Ordering::Equal {
                    return order;
                }
            }
        }
        i += 1;
    }
}

fn same_dependency(a: &Keyed<'_>, b: &Keyed<'_>) -> bool {
    if a.at != b.at {
        return false;
    }
    let mut i = 0;
    while i <= a.at {
        match (a.entry.path.get(i), b.entry.path.get(i)) {
            (Some(l), Some(r)) => {
                if l != r {
                    return false;
                }
            }
            _ => return false,
        }
        i += 1;
    }
    true
}

pub(crate) fn dep(
    ecosystem: &str,
    role: &str,
    package: &str,
    version: Option<&str>,
    scope: Option<&str>,
    line: u32,
) -> Dep {
    let version = match version {
        Some(version) => {
            let version = clean(version);
            if version.is_empty() {
                None
            } else {
                Some(version)
            }
        }
        None => None,
    };
    Dep {
        local_id: 0,
        ecosystem: String::from(ecosystem),
        role: String::from(role),
        package: clean(package),
        version,
        scope: scope.map(String::from),
        line: Some(line),
    }
}
