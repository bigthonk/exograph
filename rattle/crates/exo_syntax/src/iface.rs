//! The interfaces a file declares by being an OpenAPI document or a `.proto` file: the
//! reference's `iface::extract`, after the language walk.
//!
//! - `*.yaml`, `*.yml`: block-style OpenAPI, read line by line as the reference does
//!   (no YAML parser).
//! - `*.json` but `package.json`: OpenAPI as JSON, through the JSON reader of `npm.rs`
//!   read three levels deep.
//! - `*.proto`: every `rpc` of every `service`, and every `import` as a reference.
//!
//! Everything is a loop over bytes or lines; nothing recurses.

use crate::model::{Api, Ref, RefKind};
use crate::npm::{last, read, Index, Shape};
use crate::out::MAX_NAME_BYTES;
use crate::pypi::{lines_of, trim_start};
use crate::route::{http_method, normalize_route};
use crate::text::{at, string_of, sub, trim};

/// The extension of the file name in lower case: `None` without a dot, with a leading
/// dot only, or with nothing after the dot.
fn extension(path: &[u8]) -> Option<Vec<u8>> {
    let name = base(path);
    let mut dot = name.len();
    while dot > 0 && name[dot - 1] != b'.' {
        dot -= 1;
    }
    if dot == 0 {
        return None;
    }
    let at_dot = dot - 1;
    if at_dot == 0 || dot == name.len() {
        return None;
    }
    let mut out: Vec<u8> = Vec::new();
    for byte in sub(name, dot, name.len()) {
        out.push(byte.to_ascii_lowercase());
    }
    Some(out)
}

fn base(path: &[u8]) -> &[u8] {
    let mut start = path.len();
    while start > 0 && path[start - 1] != b'/' {
        start -= 1;
    }
    sub(path, start, path.len())
}

/// The interfaces of one file content, and the `import` references of a `.proto` file:
/// the reference's `iface::extract`. Content that is not UTF-8 has none. Rows are
/// numbered from 0.
pub fn iface(path: &str, bytes: &[u8]) -> (Vec<Api>, Vec<Ref>) {
    let mut apis: Vec<Api> = Vec::new();
    let mut refs: Vec<Ref> = Vec::new();
    if core::str::from_utf8(bytes).is_err() {
        return (apis, refs);
    }
    match extension(path.as_bytes()) {
        Some(ext) => {
            if ext == b"proto" {
                proto(bytes, &mut apis, &mut refs);
            } else if ext == b"yaml" || ext == b"yml" {
                openapi_yaml(bytes, &mut apis);
            } else if ext == b"json" && base(path.as_bytes()) != b"package.json" {
                openapi_json(bytes, &mut apis);
            }
        }
        None => {}
    }
    let mut i = 0;
    while i < apis.len() {
        apis[i].local_id = i as u32;
        i += 1;
    }
    let mut i = 0;
    while i < refs.len() {
        refs[i].local_id = i as u32;
        i += 1;
    }
    (apis, refs)
}

fn route_api(path: &[u8], method: Option<&'static str>, line: u32) -> Option<Api> {
    let name = normalize_route(path)?;
    if at(path, 0) != b'/' || path.is_empty() || name.len() > MAX_NAME_BYTES {
        return None;
    }
    Some(Api {
        local_id: 0,
        kind: "route",
        role: "provides",
        name: string_of(&name),
        method,
        source: "openapi",
        sym: None,
        line: Some(line),
    })
}

// ---------------------------------------------------------------------------
// YAML
// ---------------------------------------------------------------------------

/// `bytes` without trailing white space (`str::trim_end`).
fn trim_end(bytes: &[u8]) -> &[u8] {
    let trimmed = trim(bytes);
    if trimmed.is_empty() {
        return sub(bytes, 0, 0);
    }
    let start = bytes.len() - trim_start(bytes).len();
    sub(bytes, 0, start + trimmed.len())
}

fn find_from(hay: &[u8], from: usize, byte: u8) -> Option<usize> {
    let mut i = from;
    while i < hay.len() {
        if hay[i] == byte {
            return Some(i);
        }
        i += 1;
    }
    None
}

/// The key of a YAML mapping line, without quotes, and what follows the colon.
fn yaml_key(line: &[u8]) -> Option<(&[u8], &[u8])> {
    let line = trim_start(line);
    let first = at(line, 0);
    let (key, rest) = if !line.is_empty() && (first == b'"' || first == b'\'') {
        let quoted = sub(line, 1, line.len());
        let end = find_from(quoted, 0, first)?;
        (sub(quoted, 0, end), trim_start(sub(quoted, end + 1, quoted.len())))
    } else {
        // A plain key ends at the first `: ` or at a colon that ends the line.
        let mut end = None;
        let mut i = 0;
        while i < line.len() {
            if line[i] == b':' {
                let next = i + 1;
                if next >= line.len() || line[next] == b' ' || line[next] == b'\t' {
                    end = Some(i);
                    break;
                }
            }
            i += 1;
        }
        let end = end?;
        (trim_end(sub(line, 0, end)), sub(line, end, line.len()))
    };
    if at(rest, 0) != b':' || rest.is_empty() {
        return None;
    }
    Some((key, trim(sub(rest, 1, rest.len()))))
}

fn indent_of(line: &[u8]) -> usize {
    let mut n = 0;
    while n < line.len() && (line[n] == b' ' || line[n] == b'\t') {
        n += 1;
    }
    n
}

/// Closes the path being read: a path with no method under it is one row of its own.
fn flush(current: &mut Option<(Vec<u8>, u32)>, had_method: &mut bool, found: &mut Vec<Api>) {
    if let Some((path, line)) = current.take() {
        if !*had_method {
            if let Some(api) = route_api(&path, None, line) {
                found.push(api);
            }
        }
    }
    *had_method = false;
}

/// OpenAPI in block-style YAML: the document must have a top-level `openapi:` or
/// `swagger:` key; every key one level under the top-level `paths:` is a path, and
/// every HTTP method key one level under a path is an operation. Flow style
/// (`paths: { ... }`) is not read.
fn openapi_yaml(text: &[u8], apis: &mut Vec<Api>) {
    let lines = lines_of(text);
    let mut is_openapi = false;
    for (line, _) in &lines {
        if indent_of(line) == 0 {
            if let Some((key, _)) = yaml_key(line) {
                if key == b"openapi" || key == b"swagger" {
                    is_openapi = true;
                    break;
                }
            }
        }
    }
    if !is_openapi {
        return;
    }
    let mut in_paths = false;
    // Indentation of path keys and of method keys, learned from the first of each.
    let mut path_indent: Option<usize> = None;
    let mut method_indent: Option<usize> = None;
    let mut current: Option<(Vec<u8>, u32)> = None;
    let mut had_method = false;
    let mut found: Vec<Api> = Vec::new();
    for (line, number) in &lines {
        let line: &[u8] = line;
        let number = *number;
        let trimmed = trim(line);
        if trimmed.is_empty() || at(trimmed, 0) == b'#' || trimmed == b"---" {
            continue;
        }
        let indent = indent_of(line);
        if indent == 0 {
            flush(&mut current, &mut had_method, &mut found);
            in_paths = match yaml_key(line) {
                Some((key, rest)) => key == b"paths" && rest.is_empty(),
                None => false,
            };
            path_indent = None;
            method_indent = None;
            continue;
        }
        if !in_paths {
            continue;
        }
        let Some((key, _)) = yaml_key(line) else {
            continue;
        };
        let paths_at = match path_indent {
            Some(n) => n,
            None => {
                path_indent = Some(indent);
                indent
            }
        };
        if indent == paths_at {
            flush(&mut current, &mut had_method, &mut found);
            method_indent = None;
            if at(key, 0) == b'/' && !key.is_empty() {
                current = Some((key.to_vec(), number));
            }
            continue;
        }
        if current.is_none() || indent <= paths_at {
            continue;
        }
        let methods_at = match method_indent {
            Some(n) => n,
            None => {
                method_indent = Some(indent);
                indent
            }
        };
        if indent != methods_at {
            continue;
        }
        if let Some(method) = http_method(key) {
            if let Some((path, _)) = &current {
                had_method = true;
                if let Some(api) = route_api(path, Some(method), number) {
                    found.push(api);
                }
            }
        }
    }
    flush(&mut current, &mut had_method, &mut found);
    for api in found {
        apis.push(api);
    }
}

// ---------------------------------------------------------------------------
// JSON
// ---------------------------------------------------------------------------

fn contains(hay: &[u8], needle: &[u8]) -> bool {
    crate::pypi::contains(hay, needle)
}

/// The keys of `members` once each, the last of equal keys kept, in key order: what
/// the reference's JSON map holds.
fn distinct(members: &[crate::npm::Member]) -> Vec<&crate::npm::Member> {
    let mut order: Vec<usize> = Vec::with_capacity(members.len());
    let mut i = 0;
    while i < members.len() {
        order.push(i);
        i += 1;
    }
    // By key, and of equal keys the later first.
    order.sort_by(|a, b| match members[*a].key.cmp(&members[*b].key) {
        core::cmp::Ordering::Equal => b.cmp(a),
        other => other,
    });
    let mut out: Vec<&crate::npm::Member> = Vec::new();
    let mut previous: Option<&str> = None;
    for index in order {
        let member = &members[index];
        if previous == Some(member.key.as_str()) {
            continue;
        }
        previous = Some(member.key.as_str());
        out.push(member);
    }
    out
}

/// OpenAPI as JSON: a top-level `openapi` or `swagger` key and a `paths` object.
fn openapi_json(text: &[u8], apis: &mut Vec<Api>) {
    // Cheap test first: most JSON files are not API descriptions.
    if !contains(text, b"\"paths\"") || !(contains(text, b"\"openapi\"") || contains(text, b"\"swagger\"")) {
        return;
    }
    let Some(doc) = read(text, true) else {
        return;
    };
    if last(&doc.top, "openapi").is_none() && last(&doc.top, "swagger").is_none() {
        return;
    }
    let Some(paths) = last(&doc.top, "paths") else {
        return;
    };
    if paths.shape != Shape::Object {
        return;
    }
    let inner = match doc.inner.get(paths.from..paths.to) {
        Some(members) => members,
        None => return,
    };
    let keys = Index::new(text, &doc.uses);
    let paths_at = match keys.line("paths", 0) {
        Some((_, end)) => end,
        None => 0,
    };
    let mut found: Vec<Api> = Vec::new();
    for item in distinct(inner) {
        let path = item.key.as_bytes();
        if at(path, 0) != b'/' || path.is_empty() {
            continue;
        }
        let (path_line, path_end) = match keys.line(item.key.as_str(), paths_at) {
            Some(found) => found,
            None => (1, paths_at),
        };
        let mut any = false;
        if item.shape == Shape::Object {
            if let Some(members) = doc.third.get(item.from..item.to) {
                for member in distinct(members) {
                    let Some(method) = http_method(member.key.as_bytes()) else {
                        continue;
                    };
                    any = true;
                    let line = match keys.line(member.key.as_str(), path_end) {
                        Some((line, _)) => line,
                        None => path_line,
                    };
                    if let Some(api) = route_api(path, Some(method), line) {
                        found.push(api);
                    }
                }
            }
        }
        if !any {
            if let Some(api) = route_api(path, None, path_line) {
                found.push(api);
            }
        }
    }
    // File order, whatever order the JSON map iterates in.
    found.sort_by(|a, b| {
        let left = (a.line, a.name.as_str(), a.method);
        let right = (b.line, b.name.as_str(), b.method);
        left.cmp(&right)
    });
    for api in found {
        apis.push(api);
    }
}

// ---------------------------------------------------------------------------
// Protocol buffers
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, PartialEq, Eq)]
enum Tok {
    Word,
    Str,
    Punct,
}

/// One token: its kind, line, byte span, and the span of its value (a string's
/// content between the quotes).
#[derive(Clone, Copy)]
struct Token {
    kind: Tok,
    line: u32,
    start: u32,
    end: u32,
    value_start: u32,
    value_end: u32,
}

fn is_word_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_' || b == b'.' || b >= 0x80
}

/// Splits proto source into words, strings and punctuation, with the line and byte span
/// of each, dropping comments.
fn proto_tokens(bytes: &[u8]) -> Vec<Token> {
    let mut tokens: Vec<Token> = Vec::new();
    let mut line = 1u32;
    let mut i = 0usize;
    while i < bytes.len() {
        let b = bytes[i];
        if b == b'\n' {
            line = line.saturating_add(1);
            i += 1;
        } else if b == b' ' || b == b'\t' || b == b'\r' {
            i += 1;
        } else if b == b'/' && at(bytes, i + 1) == b'/' && i + 1 < bytes.len() {
            while i < bytes.len() && bytes[i] != b'\n' {
                i += 1;
            }
        } else if b == b'/' && at(bytes, i + 1) == b'*' && i + 1 < bytes.len() {
            i += 2;
            while i < bytes.len() && !(bytes[i] == b'*' && i + 1 < bytes.len() && bytes[i + 1] == b'/') {
                if bytes[i] == b'\n' {
                    line = line.saturating_add(1);
                }
                i += 1;
            }
            i = if i + 2 < bytes.len() { i + 2 } else { bytes.len() };
        } else if b == b'"' || b == b'\'' {
            let start = i;
            i += 1;
            let content = i;
            while i < bytes.len() && bytes[i] != b && bytes[i] != b'\n' {
                if bytes[i] == b'\\' {
                    i += 1;
                }
                i += 1;
            }
            let end = if i < bytes.len() { i } else { bytes.len() };
            i = if end + 1 < bytes.len() { end + 1 } else { bytes.len() };
            // A cut inside a character gives no value, as `str::get` gives none.
            let (value_start, value_end) = if core::str::from_utf8(sub(bytes, content, end)).is_ok()
                && content <= end
            {
                (content as u32, end as u32)
            } else {
                (0, 0)
            };
            tokens.push(Token {
                kind: Tok::Str,
                line,
                start: start as u32,
                end: i as u32,
                value_start,
                value_end,
            });
        } else if is_word_byte(b) {
            let start = i;
            while i < bytes.len() && is_word_byte(bytes[i]) {
                i += 1;
            }
            tokens.push(Token {
                kind: Tok::Word,
                line,
                start: start as u32,
                end: i as u32,
                value_start: start as u32,
                value_end: i as u32,
            });
        } else {
            tokens.push(Token {
                kind: Tok::Punct,
                line,
                start: i as u32,
                end: i as u32 + 1,
                value_start: i as u32,
                value_end: i as u32 + 1,
            });
            i += 1;
        }
    }
    tokens
}

struct Proto<'a> {
    src: &'a [u8],
    tokens: Vec<Token>,
}

impl<'a> Proto<'a> {
    fn value(&self, i: usize) -> &'a [u8] {
        match self.tokens.get(i) {
            Some(t) => sub(self.src, t.value_start as usize, t.value_end as usize),
            None => &[],
        }
    }

    fn word(&self, i: usize) -> Option<&'a [u8]> {
        match self.tokens.get(i) {
            Some(t) if t.kind == Tok::Word => Some(self.value(i)),
            _ => None,
        }
    }

    fn punct(&self, i: usize, c: u8) -> bool {
        match self.tokens.get(i) {
            Some(t) => t.kind == Tok::Punct && at(self.src, t.start as usize) == c,
            None => false,
        }
    }
}

/// `.proto`: every `rpc` of every `service` is a provided interface named
/// `package.Service/Method`, and every `import "x.proto";` is an import reference.
fn proto(text: &[u8], apis: &mut Vec<Api>, refs: &mut Vec<Ref>) {
    let p = Proto { src: text, tokens: proto_tokens(text) };
    let mut package: &[u8] = &[];
    // The service whose body is open, and the brace depth at which it was opened.
    let mut service: Option<(&[u8], u32)> = None;
    let mut depth = 0u32;
    let mut i = 0usize;
    while i < p.tokens.len() {
        let token = p.tokens[i];
        if token.kind == Tok::Punct {
            let c = at(text, token.start as usize);
            if c == b'{' {
                depth = depth.saturating_add(1);
            } else if c == b'}' {
                depth = depth.saturating_sub(1);
                if let Some((_, d)) = service {
                    if depth < d {
                        service = None;
                    }
                }
            }
        } else if token.kind == Tok::Word {
            let w = p.value(i);
            if w == b"package" && depth == 0 {
                if let Some(name) = p.word(i + 1) {
                    if p.punct(i + 2, b';') {
                        package = name;
                    }
                }
            } else if w == b"import" && depth == 0 {
                // import [public|weak] "path";
                let next = p.word(i + 1);
                let at_path = if next == Some(b"public") || next == Some(b"weak") { i + 2 } else { i + 1 };
                if let Some(t) = p.tokens.get(at_path) {
                    let path = p.value(at_path);
                    if t.kind == Tok::Str && !path.is_empty() && path.len() <= MAX_NAME_BYTES {
                        refs.push(Ref {
                            local_id: 0,
                            kind: RefKind::Import,
                            name: string_of(path),
                            enclosing: None,
                            line: t.line,
                            start_byte: t.start,
                            end_byte: t.end,
                        });
                    }
                }
            } else if w == b"service" && depth == 0 {
                if let Some(name) = p.word(i + 1) {
                    if p.punct(i + 2, b'{') {
                        service = Some((name, 1));
                    }
                }
            } else if w == b"rpc" {
                if let (Some((name, d)), Some(method)) = (service, p.word(i + 1)) {
                    if p.punct(i + 2, b'(') && depth == d {
                        let mut full: Vec<u8> = Vec::new();
                        if !package.is_empty() {
                            full.extend_from_slice(package);
                            full.push(b'.');
                        }
                        full.extend_from_slice(name);
                        full.push(b'/');
                        full.extend_from_slice(method);
                        if full.len() <= MAX_NAME_BYTES {
                            apis.push(Api {
                                local_id: 0,
                                kind: "rpc",
                                role: "provides",
                                name: string_of(&full),
                                method: None,
                                source: "proto",
                                sym: None,
                                line: Some(token.line),
                            });
                        }
                    }
                }
            }
        }
        i += 1;
    }
}
