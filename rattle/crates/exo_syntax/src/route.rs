//! The route vocabulary the language rules share, from the reference's `iface.rs`: how
//! a path is normalised, which names are HTTP methods, which calls look like an HTTP
//! client, and what a gRPC method name looks like.

use crate::text::{at, eq_ignore_case, sub, trim, ws_len};

const METHODS: [&str; 8] = [
    "GET", "PUT", "POST", "DELETE", "OPTIONS", "HEAD", "PATCH", "TRACE",
];

/// The HTTP method a name spells (`get`, `Get`, `GET`), in upper case.
pub(crate) fn http_method(name: &[u8]) -> Option<&'static str> {
    for method in METHODS {
        if eq_ignore_case(method.as_bytes(), name) {
            return Some(method);
        }
    }
    None
}

/// What follows `http://` or `https://`, in either case; `None` for any other text.
fn after_scheme(text: &[u8]) -> Option<&[u8]> {
    for scheme in ["http://", "https://"] {
        let n = scheme.len();
        if text.len() >= n && eq_ignore_case(sub(text, 0, n), scheme.as_bytes()) {
            return Some(sub(text, n, text.len()));
        }
    }
    None
}

fn find_byte(text: &[u8], a: u8, b: u8) -> Option<usize> {
    for i in 0..text.len() {
        if text[i] == a || text[i] == b {
            return Some(i);
        }
    }
    None
}

/// True when the text has a white-space or control character.
fn has_blank_or_control(text: &[u8]) -> bool {
    let mut i = 0;
    while i < text.len() {
        let b = text[i];
        if ws_len(text, i) > 0 || b < 0x20 || b == 0x7F {
            return true;
        }
        // U+0080 to U+009F.
        if b == 0xC2 && at(text, i + 1) >= 0x80 && at(text, i + 1) <= 0x9F {
            return true;
        }
        i += 1;
    }
    false
}

/// A route in the form `api.name` holds: the path only, every parameter written `{}`,
/// no trailing slash. `None` when nothing path-like is left.
pub(crate) fn normalize_route(raw: &[u8]) -> Option<Vec<u8>> {
    let mut rest = trim(raw);
    let root: &[u8] = b"/";
    if let Some(after) = after_scheme(rest) {
        rest = match find_byte(after, b'/', b'/') {
            Some(slash) => sub(after, slash, after.len()),
            None => root,
        };
    }
    if let Some(cut) = find_byte(rest, b'?', b'#') {
        rest = sub(rest, 0, cut);
    }
    if rest.is_empty() || has_blank_or_control(rest) {
        return None;
    }
    let mut out: Vec<u8> = Vec::with_capacity(rest.len() + 1);
    let mut start = 0;
    let mut i = 0;
    while i <= rest.len() {
        if i == rest.len() || rest[i] == b'/' {
            if i > start {
                out.push(b'/');
                normalize_segment(sub(rest, start, i), &mut out);
            }
            start = i + 1;
        }
        i += 1;
    }
    if out.is_empty() {
        out.push(b'/');
    }
    Some(out)
}

fn normalize_segment(segment: &[u8], out: &mut Vec<u8>) {
    let first = at(segment, 0);
    if first == b':' || first == b'*' {
        out.push(b'{');
        out.push(b'}');
        return;
    }
    let mut i = 0;
    while i < segment.len() {
        let c = segment[i];
        i += 1;
        if c == b'{' || c == b'<' {
            let close = if c == b'{' { b'}' } else { b'>' };
            let mut depth: u32 = 1;
            while i < segment.len() {
                let inner = segment[i];
                i += 1;
                if inner == c {
                    depth = depth.saturating_add(1);
                } else if inner == close {
                    depth -= 1;
                    if depth == 0 {
                        break;
                    }
                }
            }
            out.push(b'{');
            out.push(b'}');
        } else if c == b'$' && at(segment, i) == b'{' {
            // The brace that follows writes the placeholder.
        } else if c == b'%' && matches!(at(segment, i), b's' | b'd' | b'v') {
            i += 1;
            out.push(b'{');
            out.push(b'}');
        } else {
            out.push(c);
        }
    }
}

fn is_ident(text: &[u8]) -> bool {
    let first = at(text, 0);
    if !(first.is_ascii_alphabetic() || first == b'_') {
        return false;
    }
    for byte in text {
        if !(byte.is_ascii_alphanumeric() || *byte == b'_') {
            return false;
        }
    }
    true
}

fn last_index_of(text: &[u8], byte: u8) -> Option<usize> {
    let mut i = text.len();
    while i > 0 {
        i -= 1;
        if text[i] == byte {
            return Some(i);
        }
    }
    None
}

/// True for a full gRPC method name as it appears in code: `/pkg.Service/Method`, with
/// a package, and with the service and the method capitalised.
pub(crate) fn is_grpc_method(literal: &[u8]) -> bool {
    if at(literal, 0) != b'/' {
        return false;
    }
    let rest = sub(literal, 1, literal.len());
    let Some(slash) = find_byte(rest, b'/', b'/') else {
        return false;
    };
    let service = sub(rest, 0, slash);
    let method = sub(rest, slash + 1, rest.len());
    let Some(dot) = last_index_of(service, b'.') else {
        return false;
    };
    let package = sub(service, 0, dot);
    let name = sub(service, dot + 1, service.len());
    // Every dotted part of the package is an identifier.
    let mut start = 0;
    let mut i = 0;
    while i <= package.len() {
        if i == package.len() || package[i] == b'.' {
            if !is_ident(sub(package, start, i)) {
                return false;
            }
            start = i + 1;
        }
        i += 1;
    }
    is_ident(name)
        && at(name, 0).is_ascii_uppercase()
        && is_ident(method)
        && at(method, 0).is_ascii_uppercase()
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

fn is_part_break(byte: u8) -> bool {
    matches!(byte, b'.' | b':' | b'>' | b'?' | b'-' | b'!' | b'#')
}

fn contains(text: &[u8], word: &[u8]) -> bool {
    if word.len() > text.len() {
        return false;
    }
    for start in 0..=(text.len() - word.len()) {
        if eq_ignore_case(sub(text, start, start + word.len()), word) {
            return true;
        }
    }
    false
}

/// `part` is compared without case; the words are lower case.
fn is_client_word(part: &[u8]) -> bool {
    for word in CLIENT_WORDS {
        let w = word.as_bytes();
        if eq_ignore_case(part, w) || (w.len() > 3 && contains(part, w)) {
            return true;
        }
    }
    false
}

fn is_client_verb(part: &[u8]) -> bool {
    for verb in CLIENT_VERBS {
        if eq_ignore_case(part, verb.as_bytes()) {
            return true;
        }
    }
    false
}

/// True when the receiver of `app.get("/x", handler)` is named like a router and not
/// like a client.
pub(crate) fn is_router_name(receiver: &[u8]) -> bool {
    // The last part of the receiver as written: `this.app` gives `app`.
    let mut end = receiver.len();
    while end > 0 && is_part_break(receiver[end - 1]) {
        end -= 1;
    }
    let mut start = end;
    while start > 0 && !is_part_break(receiver[start - 1]) {
        start -= 1;
    }
    let last = sub(receiver, start, end);
    if last.is_empty() || is_client_word(last) {
        return false;
    }
    for word in ["app", "router", "server", "route", "routes", "mux", "blueprint", "bp"] {
        let w = word.as_bytes();
        if last.len() >= w.len() && eq_ignore_case(sub(last, last.len() - w.len(), last.len()), w) {
            return true;
        }
    }
    false
}

/// True when a call of `callee` with the string `literal` as its first argument is an
/// HTTP client call: the literal is an absolute `http(s)` URL and the function is named
/// like a request verb, or the literal is a path and the receiver is named like a client.
pub(crate) fn is_client_call(callee: &[u8], literal: &[u8]) -> bool {
    // The parts of the callee as written: `a.b::c` gives `a`, `b`, `c`.
    let mut parts: Vec<(usize, usize)> = Vec::new();
    let mut start = 0;
    let mut i = 0;
    while i <= callee.len() {
        if i == callee.len() || is_part_break(callee[i]) {
            if i > start {
                parts.push((start, i));
            }
            start = i + 1;
        }
        i += 1;
    }
    let Some(last_span) = parts.last().copied() else {
        return false;
    };
    let last = sub(callee, last_span.0, last_span.1);
    let absolute = match after_scheme(literal) {
        Some(rest) => !rest.is_empty(),
        None => false,
    };
    if !is_client_verb(last) && !(parts.len() == 1 && is_client_word(last)) {
        return false;
    }
    if absolute {
        return true;
    }
    if at(literal, 0) != b'/' || at(literal, 1) == b'/' {
        return false;
    }
    // A bare path needs a receiver, or a function, that is named like a client.
    let named = if parts.len() == 1 { 1 } else { parts.len() - 1 };
    for k in 0..named {
        if let Some(span) = parts.get(k) {
            if is_client_word(sub(callee, span.0, span.1)) {
                return true;
            }
        }
    }
    false
}

/// The segments of a route between `/`s, as `str::split('/')` gives them.
fn segments(route: &[u8]) -> Vec<&[u8]> {
    let mut out: Vec<&[u8]> = Vec::new();
    let mut start = 0;
    let mut i = 0;
    while i < route.len() {
        if route[i] == b'/' {
            out.push(sub(route, start, i));
            start = i + 1;
        }
        i += 1;
    }
    out.push(sub(route, start, route.len()));
    out
}

/// True when a normalised route says something: it has a segment that is not a
/// parameter. `/` and `/{}` match everything and are never used as evidence.
pub fn route_is_specific(route: &str) -> bool {
    for segment in segments(route.as_bytes()) {
        if !segment.is_empty() && segment != b"{}" {
            return true;
        }
    }
    false
}

/// Two normalised routes name the same path: equal segment by segment, where `{}` on
/// either side matches any one segment.
pub fn routes_match(a: &str, b: &str) -> bool {
    let left = segments(a.as_bytes());
    let right = segments(b.as_bytes());
    if left.len() != right.len() {
        return false;
    }
    let mut i = 0;
    while i < left.len() {
        let (x, y) = (left[i], right[i]);
        if !(x == y || x == b"{}" || y == b"{}") {
            return false;
        }
        i += 1;
    }
    true
}

/// [`normalize_route`] for callers outside the crate: the route as `api.name` holds it.
pub fn normalized_route(raw: &str) -> Option<String> {
    match normalize_route(raw.as_bytes()) {
        Some(name) => Some(crate::text::string_of(&name)),
        None => None,
    }
}

/// [`is_grpc_method`] for callers outside the crate.
pub fn grpc_method(literal: &str) -> bool {
    is_grpc_method(literal.as_bytes())
}
