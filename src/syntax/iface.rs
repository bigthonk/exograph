//! Declared interfaces that need no grammar: OpenAPI documents (YAML and JSON) and
//! `.proto` files, read by hand for the small subset the index keeps. Also the route
//! vocabulary shared with the language rules: how a path is normalised, which names are
//! HTTP methods, and which calls look like an HTTP client.

use super::detect::{basename, extension};
use super::{Api, Ref};

const METHODS: [&str; 8] = [
    "GET", "PUT", "POST", "DELETE", "OPTIONS", "HEAD", "PATCH", "TRACE",
];

/// The HTTP method a name spells (`get`, `Get`, `GET`), in upper case.
pub(crate) fn http_method(name: &str) -> Option<&'static str> {
    METHODS
        .iter()
        .copied()
        .find(|m| m.eq_ignore_ascii_case(name))
}

/// What follows `http://` or `https://`, in either case; `None` for any other text.
fn after_scheme(text: &str) -> Option<&str> {
    ["http://", "https://"].iter().find_map(|scheme| {
        let head = text.as_bytes().get(..scheme.len())?;
        // The bytes that matched are ASCII, so the cut falls on a character boundary.
        head.eq_ignore_ascii_case(scheme.as_bytes())
            .then(|| &text[scheme.len()..])
    })
}

/// A route in the form `api.name` holds: the path only, every parameter written `{}`,
/// no trailing slash. `None` when nothing path-like is left.
///
/// `https://host/v1/users/42?x=1` gives `/v1/users/42`; `/v1/users/:id`,
/// `/v1/users/<int:id>`, `/v1/users/{id}` and `/v1/users/${id}` all give `/v1/users/{}`.
pub(crate) fn normalize_route(raw: &str) -> Option<String> {
    let mut rest = raw.trim();
    // Scheme and host.
    if let Some(after) = after_scheme(rest) {
        rest = match after.find('/') {
            Some(at) => &after[at..],
            None => "/",
        };
    }
    if let Some(at) = rest.find(['?', '#']) {
        rest = &rest[..at];
    }
    if rest.is_empty() || rest.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return None;
    }
    let mut out = String::with_capacity(rest.len() + 1);
    for segment in rest.split('/').filter(|s| !s.is_empty()) {
        out.push('/');
        out.push_str(&normalize_segment(segment));
    }
    if out.is_empty() {
        out.push('/');
    }
    Some(out)
}

fn normalize_segment(segment: &str) -> String {
    if segment.starts_with(':') || segment.starts_with('*') {
        return "{}".to_string();
    }
    let mut out = String::with_capacity(segment.len());
    let mut chars = segment.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '{' | '<' => {
                let close = if c == '{' { '}' } else { '>' };
                let mut depth = 1u32;
                for inner in chars.by_ref() {
                    if inner == c {
                        depth += 1;
                    } else if inner == close {
                        depth -= 1;
                        if depth == 0 {
                            break;
                        }
                    }
                }
                out.push_str("{}");
            }
            '$' if chars.peek() == Some(&'{') => {}
            '%' if matches!(chars.peek(), Some('s' | 'd' | 'v')) => {
                chars.next();
                out.push_str("{}");
            }
            _ => out.push(c),
        }
    }
    out
}

/// True when a normalised route says something: it has a segment that is not a
/// parameter. `/` and `/{}` match everything and are never used as evidence.
pub(crate) fn route_is_specific(route: &str) -> bool {
    route
        .split('/')
        .any(|segment| !segment.is_empty() && segment != "{}")
}

/// Two normalised routes name the same path: equal segment by segment, where `{}` on
/// either side matches any one segment.
pub(crate) fn routes_match(a: &str, b: &str) -> bool {
    let (mut left, mut right) = (a.split('/'), b.split('/'));
    loop {
        match (left.next(), right.next()) {
            (None, None) => return true,
            (Some(x), Some(y)) if x == y || x == "{}" || y == "{}" => {}
            _ => return false,
        }
    }
}

/// True for a full gRPC method name as it appears in code: `/pkg.Service/Method`, with
/// a package, and with the service and the method capitalised as the protobuf style
/// guide has them. That shape is rare enough among HTTP paths to be taken as a call of
/// the service wherever the literal stands.
pub(crate) fn is_grpc_method(literal: &str) -> bool {
    let Some(rest) = literal.strip_prefix('/') else {
        return false;
    };
    let Some((service, method)) = rest.split_once('/') else {
        return false;
    };
    let ident = |s: &str| {
        s.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
            && s.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
    };
    let capital = |s: &str| s.starts_with(|c: char| c.is_ascii_uppercase());
    let Some((package, name)) = service.rsplit_once('.') else {
        return false;
    };
    package.split('.').all(ident)
        && ident(name)
        && capital(name)
        && ident(method)
        && capital(method)
}

/// The parts of a callee as written: `a.b::c->d` gives `a`, `b`, `c`, `d`.
pub(crate) fn name_parts(name: &str) -> Vec<&str> {
    name.split(['.', ':', '>', '?', '-', '!', '#'])
        .filter(|part| !part.is_empty())
        .collect()
}

const CLIENT_VERBS: [&str; 18] = [
    "get",
    "post",
    "put",
    "delete",
    "patch",
    "head",
    "options",
    "request",
    "fetch",
    "urlopen",
    "newrequest",
    "getforobject",
    "getforentity",
    "postforobject",
    "postforentity",
    "exchange",
    "getasync",
    "postasync",
];

const CLIENT_WORDS: [&str; 12] = [
    "axios",
    "client",
    "http",
    "requests",
    "session",
    "reqwest",
    "superagent",
    "resttemplate",
    "fetch",
    "api",
    "got",
    "ky",
];

/// True when a call of `callee` with the string `literal` as its first argument is an
/// HTTP client call: the literal is an absolute `http(s)` URL and the function is named
/// like a request verb, or the literal is a path and the receiver is named like a client
/// (`axios.get("/v1/x")`, `fetch("/v1/x")`, `self.client.post("/v1/x")`).
pub(crate) fn is_client_call(callee: &str, literal: &str) -> bool {
    let parts = name_parts(callee);
    let Some(last) = parts.last() else {
        return false;
    };
    let last = last.to_ascii_lowercase();
    let absolute = after_scheme(literal).is_some_and(|rest| !rest.is_empty());
    if !CLIENT_VERBS.contains(&last.as_str()) && !(parts.len() == 1 && is_client_word(&last)) {
        return false;
    }
    if absolute {
        return true;
    }
    if !literal.starts_with('/') || literal.starts_with("//") {
        return false;
    }
    // A bare path needs a receiver, or a function, that is named like a client.
    let named = if parts.len() == 1 {
        &parts[..]
    } else {
        &parts[..parts.len() - 1]
    };
    named
        .iter()
        .any(|p| is_client_word(&p.to_ascii_lowercase()))
}

fn is_client_word(lower: &str) -> bool {
    CLIENT_WORDS
        .iter()
        .any(|w| lower == *w || (w.len() > 3 && lower.contains(w)))
}

/// True when the receiver of `app.get("/x", handler)` is named like a router and not
/// like a client.
pub(crate) fn is_router_name(receiver: &str) -> bool {
    let parts = name_parts(receiver);
    let Some(last) = parts.last() else {
        return false;
    };
    let lower = last.to_ascii_lowercase();
    if is_client_word(&lower) {
        return false;
    }
    [
        "app",
        "router",
        "server",
        "route",
        "routes",
        "mux",
        "blueprint",
        "bp",
    ]
    .iter()
    .any(|w| lower == *w || lower.ends_with(w))
}

// ---------------------------------------------------------------------------
// Files
// ---------------------------------------------------------------------------

/// Adds the interfaces a file declares by being an OpenAPI document or a `.proto` file.
pub(crate) fn extract(path: &str, text: &str, apis: &mut Vec<Api>, refs: &mut Vec<Ref>) {
    match extension(path).as_deref() {
        Some("proto") => proto(text, apis, refs),
        Some("yaml" | "yml") => openapi_yaml(text, apis),
        Some("json") if basename(path) != "package.json" => openapi_json(text, apis),
        _ => {}
    }
}

fn route_api(path: &str, method: Option<&'static str>, line: u32) -> Option<Api> {
    let name = normalize_route(path)?;
    if !path.starts_with('/') || name.len() > super::walk::MAX_NAME_BYTES {
        return None;
    }
    Some(Api {
        kind: "route".to_string(),
        role: "provides".to_string(),
        name,
        method: method.map(str::to_string),
        source: "openapi".to_string(),
        sym: None,
        line: Some(line),
    })
}

/// The key of a YAML mapping line, without quotes, and what follows the colon.
fn yaml_key(line: &str) -> Option<(&str, &str)> {
    let line = line.trim_start();
    let (key, rest) = if let Some(quoted) = line.strip_prefix('"') {
        let end = quoted.find('"')?;
        (&quoted[..end], quoted[end + 1..].trim_start())
    } else if let Some(quoted) = line.strip_prefix('\'') {
        let end = quoted.find('\'')?;
        (&quoted[..end], quoted[end + 1..].trim_start())
    } else {
        // A plain key ends at the first `: ` or at a colon that ends the line.
        let mut end = None;
        for (at, _) in line.match_indices(':') {
            let after = &line[at + 1..];
            if after.is_empty() || after.starts_with([' ', '\t']) {
                end = Some(at);
                break;
            }
        }
        let end = end?;
        (line[..end].trim_end(), &line[end..])
    };
    let rest = rest.strip_prefix(':')?;
    Some((key, rest.trim()))
}

fn indent_of(line: &str) -> usize {
    line.len() - line.trim_start_matches([' ', '\t']).len()
}

/// OpenAPI in block-style YAML: the document must have a top-level `openapi:` or
/// `swagger:` key; every key one level under the top-level `paths:` is a path, and
/// every HTTP method key one level under a path is an operation. Flow style
/// (`paths: { ... }`) is not read.
fn openapi_yaml(text: &str, apis: &mut Vec<Api>) {
    let is_openapi = text.lines().any(|line| {
        indent_of(line) == 0
            && yaml_key(line).is_some_and(|(key, _)| key == "openapi" || key == "swagger")
    });
    if !is_openapi {
        return;
    }
    let mut in_paths = false;
    // Indentation of path keys and of method keys, learned from the first of each.
    let mut path_indent: Option<usize> = None;
    let mut method_indent: Option<usize> = None;
    let mut current: Option<(String, u32)> = None;
    let mut had_method = false;
    let mut found: Vec<Api> = Vec::new();
    let flush =
        |current: &mut Option<(String, u32)>, had_method: &mut bool, found: &mut Vec<Api>| {
            if let Some((path, line)) = current.take()
                && !*had_method
            {
                found.extend(route_api(&path, None, line));
            }
            *had_method = false;
        };
    for (number, line) in text.lines().enumerate() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') || trimmed == "---" {
            continue;
        }
        let indent = indent_of(line);
        if indent == 0 {
            flush(&mut current, &mut had_method, &mut found);
            in_paths = yaml_key(line).is_some_and(|(key, rest)| key == "paths" && rest.is_empty());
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
        if indent == *path_indent.get_or_insert(indent) {
            flush(&mut current, &mut had_method, &mut found);
            method_indent = None;
            if key.starts_with('/') {
                current = Some((key.to_string(), number as u32 + 1));
            }
        } else if current.is_some()
            && indent > path_indent.unwrap_or(0)
            && indent == *method_indent.get_or_insert(indent)
            && let Some(method) = http_method(key)
            && let Some((path, _)) = &current
        {
            had_method = true;
            found.extend(route_api(path, Some(method), number as u32 + 1));
        }
    }
    flush(&mut current, &mut had_method, &mut found);
    apis.extend(found);
}

/// Where the object keys of a JSON text are, found in one pass over the text.
///
/// A manifest reader asks for the line of each key it found by parsing. Searching the
/// text again for every key, and counting lines from the top for every answer, made a
/// `package.json` of 120,000 dependencies take 57 seconds: quadratic in the file.
pub(crate) struct JsonKeys<'a> {
    /// For each key as the text writes it, quotes included: the byte offsets of its
    /// uses as a key, ascending.
    at: std::collections::HashMap<&'a str, Vec<usize>>,
    /// The byte offset each line starts at.
    line_starts: Vec<usize>,
}

impl<'a> JsonKeys<'a> {
    pub(crate) fn new(text: &'a str) -> JsonKeys<'a> {
        let bytes = text.as_bytes();
        let mut at: std::collections::HashMap<&'a str, Vec<usize>> =
            std::collections::HashMap::new();
        let mut line_starts = vec![0usize];
        let mut i = 0;
        while i < bytes.len() {
            match bytes[i] {
                b'\n' => {
                    line_starts.push(i + 1);
                    i += 1;
                }
                b'"' => {
                    // A string: to its closing quote, over escaped characters.
                    let start = i;
                    let mut j = i + 1;
                    while j < bytes.len() && bytes[j] != b'"' {
                        if bytes[j] == b'\n' {
                            line_starts.push(j + 1);
                        }
                        j += if bytes[j] == b'\\' { 2 } else { 1 };
                    }
                    let end = (j + 1).min(bytes.len());
                    // A key is a string followed by a colon.
                    let mut after = end;
                    while after < bytes.len() && bytes[after].is_ascii_whitespace() {
                        after += 1;
                    }
                    if j < bytes.len() && bytes.get(after) == Some(&b':') {
                        // Both ends are at a quote, so the slice is whole characters.
                        at.entry(&text[start..end]).or_default().push(start);
                    }
                    i = end;
                }
                _ => i += 1,
            }
        }
        JsonKeys { at, line_starts }
    }

    /// 1-based line of the first use of `key` as an object key at or after byte
    /// `from`, and the byte just after it.
    pub(crate) fn line(&self, key: &str, from: usize) -> Option<(u32, usize)> {
        let quoted = serde_json::to_string(key).ok()?;
        let uses = self.at.get(quoted.as_str())?;
        let start = *uses.get(uses.partition_point(|at| *at < from))?;
        let line = self.line_starts.partition_point(|at| *at <= start) as u32;
        Some((line, start + quoted.len()))
    }
}

/// OpenAPI as JSON: a top-level `openapi` or `swagger` key and a `paths` object.
fn openapi_json(text: &str, apis: &mut Vec<Api>) {
    // Cheap test first: most JSON files are not API descriptions.
    if !text.contains("\"paths\"")
        || !(text.contains("\"openapi\"") || text.contains("\"swagger\""))
    {
        return;
    }
    let Ok(serde_json::Value::Object(doc)) = serde_json::from_str::<serde_json::Value>(text) else {
        return;
    };
    if !doc.contains_key("openapi") && !doc.contains_key("swagger") {
        return;
    }
    let Some(serde_json::Value::Object(paths)) = doc.get("paths") else {
        return;
    };
    let keys = JsonKeys::new(text);
    let paths_at = keys.line("paths", 0).map(|(_, end)| end).unwrap_or(0);
    let mut found: Vec<Api> = Vec::new();
    for (path, item) in paths {
        if !path.starts_with('/') {
            continue;
        }
        let (path_line, path_end) = keys.line(path, paths_at).unwrap_or((1, paths_at));
        let mut any = false;
        if let serde_json::Value::Object(item) = item {
            for (key, _) in item {
                let Some(method) = http_method(key) else {
                    continue;
                };
                any = true;
                let line = keys
                    .line(key, path_end)
                    .map(|(l, _)| l)
                    .unwrap_or(path_line);
                found.extend(route_api(path, Some(method), line));
            }
        }
        if !any {
            found.extend(route_api(path, None, path_line));
        }
    }
    // File order, whatever order the JSON map iterates in.
    found.sort_by(|a, b| (a.line, &a.name, &a.method).cmp(&(b.line, &b.name, &b.method)));
    apis.extend(found);
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum Token {
    Word(String),
    Str(String),
    Punct(char),
}

/// Splits proto source into words, strings and punctuation, with the line and byte span
/// of each, dropping comments.
fn proto_tokens(text: &str) -> Vec<(Token, u32, u32, u32)> {
    let bytes = text.as_bytes();
    let mut tokens = Vec::new();
    let mut line = 1u32;
    let mut i = 0usize;
    while i < bytes.len() {
        let b = bytes[i];
        match b {
            b'\n' => {
                line += 1;
                i += 1;
            }
            b' ' | b'\t' | b'\r' => i += 1,
            b'/' if bytes.get(i + 1) == Some(&b'/') => {
                while i < bytes.len() && bytes[i] != b'\n' {
                    i += 1;
                }
            }
            b'/' if bytes.get(i + 1) == Some(&b'*') => {
                i += 2;
                while i < bytes.len() && !(bytes[i] == b'*' && bytes.get(i + 1) == Some(&b'/')) {
                    if bytes[i] == b'\n' {
                        line += 1;
                    }
                    i += 1;
                }
                i = (i + 2).min(bytes.len());
            }
            b'"' | b'\'' => {
                let start = i;
                i += 1;
                let content = i;
                while i < bytes.len() && bytes[i] != b && bytes[i] != b'\n' {
                    if bytes[i] == b'\\' {
                        i += 1;
                    }
                    i += 1;
                }
                let end = i.min(bytes.len());
                let value = text.get(content..end).unwrap_or("").to_string();
                i = (end + 1).min(bytes.len());
                tokens.push((Token::Str(value), line, start as u32, i as u32));
            }
            _ if b.is_ascii_alphanumeric() || b == b'_' || b == b'.' || b >= 0x80 => {
                let start = i;
                while i < bytes.len()
                    && (bytes[i].is_ascii_alphanumeric()
                        || bytes[i] == b'_'
                        || bytes[i] == b'.'
                        || bytes[i] >= 0x80)
                {
                    i += 1;
                }
                let word = text.get(start..i).unwrap_or("").to_string();
                tokens.push((Token::Word(word), line, start as u32, i as u32));
            }
            _ => {
                tokens.push((Token::Punct(b as char), line, i as u32, i as u32 + 1));
                i += 1;
            }
        }
    }
    tokens
}

/// `.proto`: every `rpc` of every `service` is a provided interface named
/// `package.Service/Method`, and every `import "x.proto";` is an import reference.
fn proto(text: &str, apis: &mut Vec<Api>, refs: &mut Vec<Ref>) {
    let tokens = proto_tokens(text);
    let word = |i: usize| match tokens.get(i) {
        Some((Token::Word(w), ..)) => Some(w.as_str()),
        _ => None,
    };
    let punct = |i: usize, c: char| matches!(tokens.get(i), Some((Token::Punct(p), ..)) if *p == c);
    let mut package = String::new();
    // The service whose body is open, and the brace depth at which it was opened.
    let mut service: Option<(String, u32)> = None;
    let mut depth = 0u32;
    let mut i = 0usize;
    while i < tokens.len() {
        match &tokens[i].0 {
            Token::Punct('{') => depth += 1,
            Token::Punct('}') => {
                depth = depth.saturating_sub(1);
                if service.as_ref().is_some_and(|(_, d)| depth < *d) {
                    service = None;
                }
            }
            Token::Word(w) if w == "package" && depth == 0 => {
                if let (Some(name), true) = (word(i + 1), punct(i + 2, ';')) {
                    package = name.to_string();
                }
            }
            Token::Word(w) if w == "import" && depth == 0 => {
                // import [public|weak] "path";
                let at = if matches!(word(i + 1), Some("public" | "weak")) {
                    i + 2
                } else {
                    i + 1
                };
                if let Some((Token::Str(path), line, start, end)) = tokens.get(at)
                    && !path.is_empty()
                    && path.len() <= super::walk::MAX_NAME_BYTES
                {
                    refs.push(Ref {
                        kind: "import".to_string(),
                        name: path.clone(),
                        enclosing: None,
                        line: *line,
                        start_byte: *start,
                        end_byte: *end,
                    });
                }
            }
            Token::Word(w) if w == "service" && depth == 0 => {
                if let (Some(name), true) = (word(i + 1), punct(i + 2, '{')) {
                    service = Some((name.to_string(), 1));
                }
            }
            Token::Word(w) if w == "rpc" => {
                if let (Some((service, d)), Some(method), true) =
                    (&service, word(i + 1), punct(i + 2, '('))
                    && depth == *d
                {
                    let full = if package.is_empty() {
                        format!("{service}/{method}")
                    } else {
                        format!("{package}.{service}/{method}")
                    };
                    if full.len() <= super::walk::MAX_NAME_BYTES {
                        apis.push(Api {
                            kind: "rpc".to_string(),
                            role: "provides".to_string(),
                            name: full,
                            method: None,
                            source: "proto".to_string(),
                            sym: None,
                            line: Some(tokens[i].1),
                        });
                    }
                }
            }
            _ => {}
        }
        i += 1;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn apis_of(path: &str, text: &str) -> (Vec<Api>, Vec<Ref>) {
        let (mut apis, mut refs) = (Vec::new(), Vec::new());
        extract(path, text, &mut apis, &mut refs);
        (apis, refs)
    }

    fn rows(apis: &[Api]) -> Vec<(String, Option<String>, u32)> {
        apis.iter()
            .map(|a| (a.name.clone(), a.method.clone(), a.line.unwrap()))
            .collect()
    }

    #[test]
    fn routes_are_normalised() {
        let cases = [
            ("/v1/users/{id}", "/v1/users/{}"),
            ("/v1/users/:id", "/v1/users/{}"),
            ("/v1/users/<int:id>/", "/v1/users/{}"),
            ("/v1/users/${user.id}/posts", "/v1/users/{}/posts"),
            (
                "https://api.example.test/v1/users/42?x=1#top",
                "/v1/users/42",
            ),
            ("HTTP://api.example.test", "/"),
            ("users", "/users"),
            ("//a//b/", "/a/b"),
            ("/files/*rest", "/files/{}"),
            ("/v{version}/x", "/v{}/x"),
            ("/a/%s/b/%d", "/a/{}/b/{}"),
            ("/", "/"),
        ];
        for (raw, want) in cases {
            assert_eq!(normalize_route(raw).as_deref(), Some(want), "{raw}");
        }
        assert_eq!(normalize_route(""), None);
        assert_eq!(normalize_route("/a b"), None);
        assert_eq!(normalize_route("?x=1"), None);
    }

    #[test]
    fn routes_match_through_parameters() {
        assert!(routes_match("/v1/users/{}", "/v1/users/42"));
        assert!(routes_match("/v1/users/42", "/v1/users/{}"));
        assert!(routes_match("/v1/users", "/v1/users"));
        assert!(!routes_match("/v1/users", "/v1/users/42"));
        assert!(!routes_match("/v1/users/{}", "/v1/orders/{}"));
        assert!(route_is_specific("/v1/{}"));
        assert!(!route_is_specific("/"));
        assert!(!route_is_specific("/{}/{}"));
    }

    #[test]
    fn methods_and_clients() {
        assert_eq!(http_method("get"), Some("GET"));
        assert_eq!(http_method("Patch"), Some("PATCH"));
        assert_eq!(http_method("route"), None);
        assert!(is_client_call("fetch", "/v1/quotes"));
        assert!(is_client_call("axios.get", "/v1/quotes"));
        assert!(is_client_call("requests.post", "https://x.test/v1/quotes"));
        assert!(is_client_call("self.client.get", "/v1/quotes"));
        assert!(is_client_call("http.Get", "http://x.test/v1"));
        assert!(is_client_call("reqwest::get", "https://x.test/v1"));
        assert!(is_client_call("this.httpClient.get", "/v1/quotes"));
        // A router, a map and a plain function are not clients.
        assert!(!is_client_call("app.get", "/v1/quotes"));
        assert!(!is_client_call("cache.get", "/v1/quotes"));
        assert!(!is_client_call("print", "https://x.test"));
        assert!(!is_client_call("axios.get", "quotes"));
        assert!(!is_client_call("axios.get", "//cdn.test/x"));
        assert!(!is_client_call("", "/x"));
        assert!(is_grpc_method("/pricing.Pricing/Quote"));
        assert!(is_grpc_method("/acme.pricing.v1.Pricing/GetQuote"));
        assert!(!is_grpc_method("/Pricing/Quote"));
        assert!(!is_grpc_method("/api.v1/users"));
        assert!(!is_grpc_method("/pricing.Pricing/Quote/more"));
        assert!(!is_grpc_method("pricing.Pricing/Quote"));
        assert!(!is_grpc_method("/pricing..Pricing/Quote"));
        assert!(!is_grpc_method("/"));
        assert!(is_router_name("app"));
        assert!(is_router_name("this.router"));
        assert!(is_router_name("apiRouter"));
        assert!(!is_router_name("axios"));
        assert!(!is_router_name("httpClient"));
        assert!(!is_router_name("cache"));
    }

    #[test]
    fn openapi_yaml_gives_one_row_per_operation() {
        let text = r#"openapi: 3.0.3
info:
  title: Payments
  version: 0.3.0
paths:
  /v1/payments:
    post:
      operationId: createPayment
      responses:
        "201":
          description: Created
  # A comment.
  "/v1/payments/{id}":
    parameters:
      - name: id
    get:
      operationId: getPayment
    delete:
      operationId: deletePayment
  /v1/health: {}
components:
  schemas:
    /not/a/path:
      get: 1
"#;
        let (apis, refs) = apis_of("openapi.yaml", text);
        assert!(refs.is_empty());
        assert_eq!(
            rows(&apis),
            vec![
                ("/v1/payments".to_string(), Some("POST".to_string()), 7),
                ("/v1/payments/{}".to_string(), Some("GET".to_string()), 16),
                (
                    "/v1/payments/{}".to_string(),
                    Some("DELETE".to_string()),
                    18
                ),
                ("/v1/health".to_string(), None, 20),
            ]
        );
        assert!(apis.iter().all(|a| a.kind == "route"
            && a.role == "provides"
            && a.source == "openapi"
            && a.sym.is_none()));
    }

    #[test]
    fn yaml_that_is_not_openapi_gives_nothing() {
        let text = "paths:\n  /v1/x:\n    get: {}\n";
        assert!(apis_of("config.yaml", text).0.is_empty());
        let text = "openapi: 3.1.0\npaths: {}\n";
        assert!(apis_of("api.yml", text).0.is_empty());
        let text = "swagger: \"2.0\"\npaths:\n  /a:\n    get:\n      x: 1\n";
        assert_eq!(apis_of("api.yml", text).0.len(), 1);
        // Tabs, odd indentation and a file that stops in the middle.
        let text = "openapi: 3.0.0\npaths:\n      /a:\n        put:";
        assert_eq!(
            rows(&apis_of("a.yaml", text).0),
            vec![("/a".to_string(), Some("PUT".to_string()), 4)]
        );
    }

    #[test]
    fn openapi_json_gives_one_row_per_operation() {
        let text = r#"{
  "openapi": "3.0.0",
  "paths": {
    "/v1/b/{id}": {
      "get": {},
      "parameters": []
    },
    "/v1/a": {
      "post": {},
      "get": {}
    }
  }
}"#;
        let (apis, _) = apis_of("api.json", text);
        assert_eq!(
            rows(&apis),
            vec![
                ("/v1/b/{}".to_string(), Some("GET".to_string()), 5),
                ("/v1/a".to_string(), Some("POST".to_string()), 9),
                ("/v1/a".to_string(), Some("GET".to_string()), 10),
            ]
        );
        assert!(
            apis_of("data.json", r#"{"paths": {"/a": {"get": {}}}}"#)
                .0
                .is_empty()
        );
        assert!(
            apis_of("bad.json", r#"{"openapi": "3", "paths": {"#)
                .0
                .is_empty()
        );
        assert!(apis_of("package.json", text).0.is_empty());
    }

    #[test]
    fn proto_services_and_imports() {
        let text = r#"syntax = "proto3";

package pricing.v1;

import "google/protobuf/empty.proto";
import public "common/money.proto";

// rpc Fake (A) returns (B);
service Pricing {
  option deprecated = false;
  rpc Quote (QuoteRequest) returns (QuoteReply);
  rpc Watch (stream QuoteRequest) returns (stream QuoteReply) {
    option (google.api.http) = { get: "/v1/watch" };
  }
  /* rpc Hidden (A) returns (B); */
  rpc Last(A) returns (B) {}
}

message QuoteRequest {
  string rpc = 1;
  string service = 2;
}

service Admin { rpc Reset (A) returns (B); }
"#;
        let (apis, refs) = apis_of("proto/pricing.proto", text);
        assert_eq!(
            rows(&apis),
            vec![
                ("pricing.v1.Pricing/Quote".to_string(), None, 11),
                ("pricing.v1.Pricing/Watch".to_string(), None, 12),
                ("pricing.v1.Pricing/Last".to_string(), None, 16),
                ("pricing.v1.Admin/Reset".to_string(), None, 24),
            ]
        );
        assert!(
            apis.iter()
                .all(|a| a.kind == "rpc" && a.source == "proto" && a.role == "provides")
        );
        let imports: Vec<(&str, u32)> = refs.iter().map(|r| (r.name.as_str(), r.line)).collect();
        assert_eq!(
            imports,
            vec![
                ("google/protobuf/empty.proto", 5),
                ("common/money.proto", 6)
            ]
        );
        assert_eq!(
            &text[refs[0].start_byte as usize..refs[0].end_byte as usize],
            "\"google/protobuf/empty.proto\""
        );
    }

    #[test]
    fn proto_without_a_package_and_broken_proto() {
        let (apis, _) = apis_of("a.proto", "service S { rpc M (A) returns (B); }");
        assert_eq!(rows(&apis), vec![("S/M".to_string(), None, 1)]);
        // Unbalanced braces, an unterminated string and comment: no panic, no rows.
        for text in [
            "service S { rpc",
            "}}}} rpc X (",
            "import \"x",
            "/* open",
            "service { rpc M (A) }",
        ] {
            let (apis, _) = apis_of("a.proto", text);
            assert!(apis.is_empty(), "{text}");
        }
    }
}
