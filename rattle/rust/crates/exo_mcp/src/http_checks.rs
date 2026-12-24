//! The checks the streamable-HTTP transport makes on a request's headers against its
//! body, as rmcp 3.12.0's `StreamableHttpService` makes them (NOTES.md, "HTTP"). Pure:
//! a head and a message in, a verdict out.

use exo_http::{Head, One};
use exo_json::Value;

use crate::jsonrpc::{
    HEADER_MISMATCH, INVALID_PARAMS, INVALID_REQUEST, Incoming, METHOD_NOT_FOUND, Outgoing,
    Request, RequestId, RpcError, UNSUPPORTED_PROTOCOL_VERSION,
};
use crate::session::{self, NO_INITIALIZE, SUPPORTED_VERSIONS};

pub const SESSION_HEADER: &str = "mcp-session-id";
pub const VERSION_HEADER: &str = "mcp-protocol-version";
pub const METHOD_HEADER: &str = "mcp-method";
pub const NAME_HEADER: &str = "mcp-name";
pub const LAST_EVENT_ID_HEADER: &str = "last-event-id";
/// The version a request without a version header or `_meta` version is taken to be.
pub const DEFAULT_VERSION: &str = "2025-03-26";
/// rmcp's code for a client capability the server needs and the client lacks.
const MISSING_CLIENT_CAPABILITY: i32 = -32021;

/// An answer that ends a request before any session sees it.
#[derive(Clone, Debug, PartialEq)]
pub enum Answer {
    /// A status and a text, with no `content-type`, as rmcp sends them.
    Plain {
        status: u16,
        body: String,
        allow: Option<&'static str>,
    },
    /// A JSON-RPC error as an `application/json` body.
    Rpc { status: u16, message: Outgoing },
}

impl Answer {
    pub fn plain(status: u16, body: &str) -> Answer {
        Answer::Plain {
            status,
            body: body.to_string(),
            allow: None,
        }
    }

    fn rpc(id: Option<RequestId>, code: i32, message: String) -> Answer {
        Answer::Rpc {
            status: 400,
            message: Outgoing::Error {
                id,
                error: RpcError {
                    code,
                    message,
                    data: None,
                },
            },
        }
    }

    pub fn status(&self) -> u16 {
        match self {
            Answer::Plain { status, .. } => *status,
            Answer::Rpc { status, .. } => *status,
        }
    }
}

pub fn session_id_required() -> Answer {
    Answer::plain(400, "Bad Request: Session ID is required")
}

pub fn session_not_found() -> Answer {
    Answer::plain(404, "Not Found: Session not found")
}

/// `405` for a method the stateless lifecycle has no use for.
pub fn post_only() -> Answer {
    Answer::Plain {
        status: 405,
        body: "Method Not Allowed".to_string(),
        allow: Some("POST"),
    }
}

pub fn method_not_allowed() -> Answer {
    Answer::Plain {
        status: 405,
        body: "Method Not Allowed".to_string(),
        allow: Some("GET, POST, DELETE"),
    }
}

/// Splits at `delimiter` outside double quotes; a backslash inside quotes escapes.
fn split_unquoted(value: &str, delimiter: char) -> Vec<&str> {
    let mut parts = Vec::new();
    let mut quoted = false;
    let mut escaped = false;
    let mut start = 0usize;
    for (at, character) in value.char_indices() {
        if escaped {
            escaped = false;
        } else if quoted && character == '\\' {
            escaped = true;
        } else if character == '"' {
            quoted = !quoted;
        } else if !quoted && character == delimiter {
            parts.push(value.get(start..at).unwrap_or(""));
            start = at.saturating_add(character.len_utf8());
        }
    }
    parts.push(value.get(start..).unwrap_or(""));
    parts
}

/// Whether a `q` weight leaves its media range acceptable: only a well-formed zero
/// (`0`, `0.`, `0.000`) excludes it.
fn quality_is_acceptable(quality: &str) -> bool {
    let (whole, fraction) = match quality.split_once('.') {
        Some(parts) => parts,
        None => (quality, ""),
    };
    if fraction.len() > 3 || !fraction.bytes().all(|digit| digit.is_ascii_digit()) {
        return true;
    }
    whole != "0" || fraction.bytes().any(|digit| digit != b'0')
}

/// The media types the `Accept` lines list with a weight other than zero.
pub fn accepted_media_types(head: &Head) -> Vec<&str> {
    let mut types = Vec::new();
    for (name, value) in head.headers.entries() {
        if name != "accept" {
            continue;
        }
        let Some(value) = exo_http::parse::ascii_text(value) else {
            continue;
        };
        for entry in split_unquoted(value, ',') {
            let parts = split_unquoted(entry, ';');
            let Some(essence) = parts.first() else {
                continue;
            };
            let mut acceptable = true;
            for parameter in parts.iter().skip(1) {
                if let Some((key, weight)) = parameter.split_once('=')
                    && key.trim().eq_ignore_ascii_case("q")
                    && !quality_is_acceptable(weight.trim())
                {
                    acceptable = false;
                }
            }
            if acceptable {
                types.push(essence.trim());
            }
        }
    }
    types
}

/// Whether the client accepts `application/json`, and `text/event-stream`.
pub fn accepts(head: &Head) -> (bool, bool) {
    let mut json = false;
    let mut events = false;
    for essence in accepted_media_types(head) {
        json = json || essence.eq_ignore_ascii_case("application/json");
        events = events || essence.eq_ignore_ascii_case("text/event-stream");
    }
    (json, events)
}

/// Whether the first `Content-Type` is `application/json`, parameters aside.
pub fn content_type_is_json(head: &Head) -> bool {
    let Some(value) = head.headers.get_str("content-type") else {
        return false;
    };
    let essence = match value.split_once(';') {
        Some((essence, _)) => essence,
        None => value,
    };
    essence.trim().eq_ignore_ascii_case("application/json")
}

/// The first `MCP-Protocol-Version`, when it is text.
pub fn version_header(head: &Head) -> Option<&str> {
    head.headers.get_str(VERSION_HEADER)
}

/// The first `Mcp-Session-Id`, when it is text.
pub fn session_header(head: &Head) -> Option<&str> {
    head.headers.get_str(SESSION_HEADER)
}

fn request_of(message: Option<&Incoming>) -> Option<&Request> {
    match message {
        Some(Incoming::Request(request)) => Some(request),
        _ => None,
    }
}

/// Whether the message is a request that carries its own protocol version.
pub fn has_per_request_version(message: Option<&Incoming>) -> bool {
    match request_of(message) {
        Some(request) => session::meta_version(&request.meta).is_some(),
        None => false,
    }
}

/// The version header must name a version the server knows, unless the request
/// carries its own (`allow_unknown`).
pub fn validate_version_header(head: &Head, allow_unknown: bool) -> Result<(), Answer> {
    let Some(raw) = head.headers.get(VERSION_HEADER) else {
        return Ok(());
    };
    let Some(version) = exo_http::parse::ascii_text(raw) else {
        return Err(Answer::plain(
            400,
            "Bad Request: Invalid MCP-Protocol-Version header encoding",
        ));
    };
    if !allow_unknown && !SUPPORTED_VERSIONS.contains(&version) {
        return Err(Answer::plain(
            400,
            &format!("Bad Request: Unsupported MCP-Protocol-Version: {version}"),
        ));
    }
    Ok(())
}

/// An `initialize` request's version header, if any, must equal its
/// `params.protocolVersion`.
pub fn validate_header_matches_init_body(
    head: &Head,
    body_version: &str,
    id: &RequestId,
) -> Result<(), Answer> {
    let Some(raw) = head.headers.get(VERSION_HEADER) else {
        return Ok(());
    };
    let Some(header) = exo_http::parse::ascii_text(raw) else {
        return Err(Answer::rpc(
            Some(id.clone()),
            INVALID_REQUEST,
            "Invalid Request: MCP-Protocol-Version header is not valid UTF-8".to_string(),
        ));
    };
    if header != body_version {
        return Err(Answer::rpc(
            Some(id.clone()),
            INVALID_REQUEST,
            format!(
                "Invalid Request: MCP-Protocol-Version header ({header}) does not match initialize params.protocolVersion ({body_version})"
            ),
        ));
    }
    Ok(())
}

/// A request's `_meta` version and the version header must agree, and a request that
/// must carry metadata must carry all of it.
pub fn validate_request_meta_version(head: &Head, message: &Incoming) -> Result<(), Answer> {
    let Incoming::Request(request) = message else {
        return Ok(());
    };
    if session::initialize_version(request).is_some() {
        return Ok(());
    }
    let header = version_header(head);
    let Some(meta_version) = session::meta_version(&request.meta) else {
        let required = session::is_discover(request)
            || match header {
                Some(version) => version >= NO_INITIALIZE,
                None => false,
            };
        if required {
            let missing = session::missing_meta(&request.meta);
            let mut text = String::from("Invalid params: ");
            text.push_str(&session::missing_meta_message(&missing));
            return Err(Answer::rpc(Some(request.id.clone()), INVALID_PARAMS, text));
        }
        return Ok(());
    };
    let Some(header) = header else {
        return Err(Answer::rpc(
            Some(request.id.clone()),
            HEADER_MISMATCH,
            "request _meta protocolVersion requires MCP-Protocol-Version header".to_string(),
        ));
    };
    if header != meta_version {
        return Err(Answer::rpc(
            Some(request.id.clone()),
            HEADER_MISMATCH,
            format!(
                "MCP-Protocol-Version header ({header}) does not match request _meta protocolVersion ({meta_version})"
            ),
        ));
    }
    Ok(())
}

/// Whether a message belongs to the lifecycle with `initialize` and sessions (true) or
/// to the one of protocol 2026-07-28, where each request stands alone (false).
pub fn is_legacy_request(message: Option<&Incoming>, head: &Head) -> Result<bool, Answer> {
    validate_version_header(head, has_per_request_version(message))?;
    let request = request_of(message);
    if let Some(message) = message {
        if let Some(request) = request
            && let Some(version) = session::initialize_version(request)
        {
            validate_header_matches_init_body(head, &version, &request.id)?;
        }
        validate_request_meta_version(head, message)?;
    }
    let mut complete = false;
    let mut from_body: Option<&str> = None;
    if let Some(request) = request {
        if session::initialize_version(request).is_some() {
            return Ok(true);
        }
        complete = session::missing_meta(&request.meta).is_empty();
        from_body = session::meta_version(&request.meta);
    }
    let version = match (from_body, version_header(head)) {
        (Some(version), _) => version,
        (None, Some(version)) => version,
        (None, None) => DEFAULT_VERSION,
    };
    Ok(!complete && version < NO_INITIALIZE)
}

fn header_text<'a>(head: &'a Head, name: &str, shown: &str) -> Result<Option<&'a str>, String> {
    match head.headers.one(name) {
        One::Missing => Ok(None),
        One::Multiple => Err(format!("duplicate {shown} header")),
        One::Single(value) => match exo_http::parse::ascii_text(value) {
            Some(text) => Ok(Some(text)),
            None => Err(format!("{shown} header contains invalid characters")),
        },
    }
}

fn sextet(byte: u8) -> Option<u32> {
    match byte {
        b'A'..=b'Z' => Some(u32::from(byte.wrapping_sub(b'A'))),
        b'a'..=b'z' => Some(u32::from(byte.wrapping_sub(b'a')).saturating_add(26)),
        b'0'..=b'9' => Some(u32::from(byte.wrapping_sub(b'0')).saturating_add(52)),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    }
}

/// Standard base64 with its padding, as the `base64` crate's `STANDARD` engine reads
/// it: whole groups of four, `=` only at the end, no stray bits.
pub fn base64_decode(text: &str) -> Option<Vec<u8>> {
    let bytes = text.as_bytes();
    if !bytes.len().is_multiple_of(4) {
        return None;
    }
    let mut out = Vec::with_capacity(bytes.len() / 4 * 3);
    let groups = bytes.len() / 4;
    for (index, group) in bytes.chunks(4).enumerate() {
        let last = index.saturating_add(1) == groups;
        let (a, b, c, d) = match (group.first(), group.get(1), group.get(2), group.get(3)) {
            (Some(a), Some(b), Some(c), Some(d)) => (*a, *b, *c, *d),
            _ => return None,
        };
        let first = sextet(a)?;
        let second = sextet(b)?;
        if c == b'=' {
            if !last || d != b'=' || second & 0x0f != 0 {
                return None;
            }
            out.push(((first << 2) | (second >> 4)) as u8);
            continue;
        }
        let third = sextet(c)?;
        if d == b'=' {
            if !last || third & 0x03 != 0 {
                return None;
            }
            out.push(((first << 2) | (second >> 4)) as u8);
            out.push((((second & 0x0f) << 4) | (third >> 2)) as u8);
            continue;
        }
        let fourth = sextet(d)?;
        out.push(((first << 2) | (second >> 4)) as u8);
        out.push((((second & 0x0f) << 4) | (third >> 2)) as u8);
        out.push((((third & 0x03) << 6) | fourth) as u8);
    }
    Some(out)
}

/// A header value that may be wrapped as `=?base64?...?=`.
fn decode_header_value(value: &str) -> Option<String> {
    let inner = match value.strip_prefix("=?base64?") {
        Some(rest) => rest.strip_suffix("?="),
        None => None,
    };
    match inner {
        Some(inner) => String::from_utf8(base64_decode(inner)?).ok(),
        None => Some(value.to_string()),
    }
}

/// The body value `Mcp-Name` must repeat, for the methods that have one.
fn expected_name<'a>(method: &str, params: Option<&'a exo_json::Map>) -> Option<&'a str> {
    let key = match method {
        "tools/call" | "prompts/get" => "name",
        "resources/read" | "resources/subscribe" | "resources/unsubscribe" => "uri",
        "tasks/get" | "tasks/update" | "tasks/cancel" => "taskId",
        _ => return None,
    };
    params?.get(key).and_then(Value::as_str)
}

fn standard_headers_reason(
    head: &Head,
    method: &str,
    params: Option<&exo_json::Map>,
) -> Result<(), String> {
    match header_text(head, METHOD_HEADER, "Mcp-Method")? {
        None => return Err("missing required Mcp-Method header".to_string()),
        Some(value) => {
            if value != method {
                return Err(format!(
                    "Mcp-Method header `{value}` does not match body method `{method}`"
                ));
            }
        }
    }
    if let Some(expected) = expected_name(method, params) {
        match header_text(head, NAME_HEADER, "Mcp-Name")? {
            None => return Err(format!("missing required Mcp-Name header for `{method}`")),
            Some(raw) => {
                let Some(decoded) = decode_header_value(raw) else {
                    return Err("Mcp-Name header is not valid Base64".to_string());
                };
                if decoded != expected {
                    return Err(format!(
                        "Mcp-Name header `{decoded}` does not match body value `{expected}`"
                    ));
                }
            }
        }
    }
    Ok(())
}

/// From protocol 2026-07-28 on (by the version header), `Mcp-Method` must repeat the
/// body's method and `Mcp-Name` the tool's name. No tool of the contract maps a
/// parameter to a header, so there is no `Mcp-Param-*` to check.
pub fn validate_standard_headers(head: &Head, message: &Incoming) -> Result<(), Answer> {
    let required = match version_header(head) {
        Some(version) => version >= NO_INITIALIZE,
        None => false,
    };
    if !required {
        return Ok(());
    }
    let (id, method, params) = match message {
        Incoming::Request(request) => {
            if session::initialize_version(request).is_some() {
                let first = match head.headers.one(METHOD_HEADER) {
                    One::Missing => return Ok(()),
                    One::Multiple => {
                        return Err(Answer::rpc(
                            Some(request.id.clone()),
                            HEADER_MISMATCH,
                            "multiple Mcp-Method header values supplied; initialize requires exactly one".to_string(),
                        ));
                    }
                    One::Single(first) => first,
                };
                if first != b"initialize" {
                    return Err(Answer::rpc(
                        Some(request.id.clone()),
                        HEADER_MISMATCH,
                        format!(
                            "Mcp-Method header `{}` does not match body method `initialize`",
                            String::from_utf8_lossy(first)
                        ),
                    ));
                }
                return Ok(());
            }
            (
                Some(request.id.clone()),
                request.method.as_str(),
                request.params.as_ref(),
            )
        }
        Incoming::Notification(notification) => (
            None,
            notification.method.as_str(),
            notification.params.as_ref(),
        ),
        _ => return Ok(()),
    };
    match standard_headers_reason(head, method, params) {
        Ok(()) => Ok(()),
        Err(reason) => Err(Answer::rpc(id, HEADER_MISMATCH, reason)),
    }
}

/// The HTTP status of a stateless request's answer: some JSON-RPC errors are also HTTP
/// errors.
pub fn jsonrpc_http_status(message: &Outgoing, request_meta_malformed: bool) -> u16 {
    let Outgoing::Error { error, .. } = message else {
        return 200;
    };
    if error.code == UNSUPPORTED_PROTOCOL_VERSION
        || error.code == MISSING_CLIENT_CAPABILITY
        || error.code == HEADER_MISMATCH
    {
        return 400;
    }
    if error.code == INVALID_PARAMS && request_meta_malformed {
        return 400;
    }
    if error.code == METHOD_NOT_FOUND {
        return 404;
    }
    200
}
