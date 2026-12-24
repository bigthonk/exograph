//! JSON-RPC 2.0 messages as the MCP server reads and writes them, converted by hand to
//! and from `exo_json` values. The accepted shapes are those of rmcp 3.12.0's
//! `JsonRpcMessage<ClientRequest, ClientResult, ClientNotification>`, which the Rust
//! reference parses with (see NOTES.md, "JSON-RPC").
//!
//! Nothing here does IO or knows a transport. A transport decides what a failed
//! [`decode`] means: stdio drops text that is not JSON and answers `-32600` to JSON that
//! is not a message, HTTP answers `400` to both.

use exo_json::{Map, ObjectBuilder, Value};

/// `Parse error`: the text is not JSON.
pub const PARSE_ERROR: i32 = -32700;
/// `Invalid request`: JSON, but not a message.
pub const INVALID_REQUEST: i32 = -32600;
pub const METHOD_NOT_FOUND: i32 = -32601;
pub const INVALID_PARAMS: i32 = -32602;
pub const INTERNAL_ERROR: i32 = -32603;
/// rmcp's code for a header that disagrees with the body (streamable HTTP).
pub const HEADER_MISMATCH: i32 = -32020;
/// rmcp's code for a protocol version the server does not speak.
pub const UNSUPPORTED_PROTOCOL_VERSION: i32 = -32022;

/// 2^53: a float at or past it does not say which integer was meant.
const EXACT_FLOAT: f64 = 9_007_199_254_740_992.0;

/// A request's id: an integer that fits 64 signed bits, or a string.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum RequestId {
    Number(i64),
    String(String),
}

impl RequestId {
    /// The id a JSON value stands for. An integer literal within `i64`, a float with no
    /// fraction below 2^53 in size (`1.0`, `1e2`), or a string; nothing else.
    pub fn from_value(value: &Value) -> Option<RequestId> {
        match value {
            Value::String(text) => Some(RequestId::String(text.clone())),
            Value::Number(number) => {
                if let Some(i) = number.as_i64() {
                    return Some(RequestId::Number(i));
                }
                if number.is_u64() {
                    return None;
                }
                let f = number.as_f64();
                if f.fract() == 0.0 && f.abs() < EXACT_FLOAT {
                    Some(RequestId::Number(f as i64))
                } else {
                    None
                }
            }
            _ => None,
        }
    }

    pub fn to_value(&self) -> Value {
        match self {
            RequestId::Number(n) => Value::from(*n),
            RequestId::String(text) => Value::from(text.as_str()),
        }
    }
}

/// A request from the client.
#[derive(Clone, Debug, PartialEq)]
pub struct Request {
    pub id: RequestId,
    pub method: String,
    /// `params` without its `_meta`; `None` when `params` was absent or `null`.
    pub params: Option<Map>,
    /// `params._meta`; empty when there was none.
    pub meta: Map,
    /// Keys written more than once in `params`. A typed reading of the request fails
    /// on one of its own fields given twice, as serde's does.
    pub repeated: Vec<String>,
}

/// A notification from the client.
#[derive(Clone, Debug, PartialEq)]
pub struct Notification {
    pub method: String,
    pub params: Option<Map>,
    pub meta: Map,
}

/// One message a client may send.
#[derive(Clone, Debug, PartialEq)]
pub enum Incoming {
    Request(Request),
    Notification(Notification),
    /// A response to a request of the server's. The server makes none, so it is read,
    /// checked and dropped.
    Response {
        id: RequestId,
    },
    /// An error response; its id may be missing.
    Error {
        id: Option<RequestId>,
    },
}

/// Why bytes are not a message.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum DecodeError {
    /// Not JSON at all.
    Syntax(exo_json::Error),
    /// JSON that is not a JSON-RPC 2.0 message. `ignorable` is rmcp's rule for
    /// notifications it does not know: true when the value has a string `method` and
    /// either no `id` and a method outside MCP, or a `notifications/` method outside
    /// MCP. The stdio transport drops such a message without an answer.
    ///
    /// `id` is the value's `id` when it is one a request may have: the HTTP transport
    /// puts it into its refusal.
    Shape {
        ignorable: bool,
        id: Option<RequestId>,
    },
    /// A whole JSON value that is not a message, and then more text. rmcp reads the
    /// value, finds it is no message, and never looks at the rest: stdio answers
    /// `-32600` as for [`DecodeError::Shape`], HTTP answers `-32700` with the words of
    /// a shape error. (A message followed by more text is [`DecodeError::Syntax`].)
    ShapeThenMore,
}

/// Reads one message from JSON text.
pub fn decode(bytes: &[u8]) -> Result<Incoming, DecodeError> {
    let value = match exo_json::parse_bytes(bytes) {
        Ok(value) => value,
        Err(error) => {
            if error.kind == exo_json::ErrorKind::TrailingData {
                let first = bytes.get(..error.offset).unwrap_or(&[]);
                if let Ok(value) = exo_json::parse_bytes(first)
                    && from_value(&value, first).is_none()
                {
                    return Err(DecodeError::ShapeThenMore);
                }
            }
            return Err(DecodeError::Syntax(error));
        }
    };
    match from_value(&value, bytes) {
        Some(message) => Ok(message),
        None => {
            let id = match value.get("id") {
                Some(id) => RequestId::from_value(id),
                None => None,
            };
            Err(DecodeError::Shape {
                ignorable: ignorable(&value),
                id,
            })
        }
    }
}

/// The message a parsed value is, with the text it was parsed from (for repeated keys,
/// which a parsed object no longer shows). `None` when it is not a message.
pub fn from_value(value: &Value, text: &[u8]) -> Option<Incoming> {
    let object = value.as_object()?;
    let method = object.contains_key("method");
    let id = object.contains_key("id");
    let result = object.contains_key("result");
    let error = object.contains_key("error");
    if object.get("jsonrpc").and_then(Value::as_str) != Some("2.0") {
        return None;
    }
    let keys = object_keys(text, 0).unwrap_or_default();
    match (method, id, result, error) {
        (true, true, false, false) => {
            if repeats(&keys, &["jsonrpc", "id", "method", "params"]) {
                return None;
            }
            let id = RequestId::from_value(object.get("id")?)?;
            let method = object.get("method")?.as_str()?.to_string();
            let (params, meta, repeated) = split_params(object.get("params"), &keys, text)?;
            Some(Incoming::Request(Request {
                id,
                method,
                params,
                meta,
                repeated,
            }))
        }
        (true, false, false, false) => {
            if repeats(&keys, &["jsonrpc", "method", "params"]) {
                return None;
            }
            let method = object.get("method")?.as_str()?.to_string();
            let (params, meta, _) = split_params(object.get("params"), &keys, text)?;
            Some(Incoming::Notification(Notification {
                method,
                params,
                meta,
            }))
        }
        (false, _, true, false) => {
            if repeats(&keys, &["jsonrpc", "id", "result"]) {
                return None;
            }
            let id = RequestId::from_value(object.get("id")?)?;
            Some(Incoming::Response { id })
        }
        (false, _, false, true) => {
            if repeats(&keys, &["jsonrpc", "id", "error"]) {
                return None;
            }
            let id = match object.get("id") {
                None | Some(Value::Null) => None,
                Some(value) => Some(RequestId::from_value(value)?),
            };
            let error = object.get("error")?.as_object()?;
            let code = error.get("code")?.as_i64()?;
            if code < i64::from(i32::MIN) || code > i64::from(i32::MAX) {
                return None;
            }
            error.get("message")?.as_str()?;
            Some(Incoming::Error { id })
        }
        _ => None,
    }
}

/// `params` as rmcp reads it: absent or `null`, or an object whose `_meta` is absent,
/// `null` or an object. Gives the object without `_meta`, the `_meta`, and the keys of
/// `params` that were written twice.
fn split_params(
    params: Option<&Value>,
    keys: &[Key],
    text: &[u8],
) -> Option<(Option<Map>, Map, Vec<String>)> {
    let object = match params {
        None | Some(Value::Null) => return Some((None, Map::new(), Vec::new())),
        Some(Value::Object(object)) => object,
        Some(_) => return None,
    };
    let mut inner: Vec<Key> = Vec::new();
    for key in keys {
        if key.name == "params" {
            inner = object_keys(text, key.value_at).unwrap_or_default();
        }
    }
    let mut repeated: Vec<String> = Vec::new();
    for (i, key) in inner.iter().enumerate() {
        let mut earlier = false;
        for other in inner.iter().take(i) {
            if other.name == key.name {
                earlier = true;
            }
        }
        if earlier && !repeated.contains(&key.name) {
            repeated.push(key.name.clone());
        }
    }
    if repeated.iter().any(|name| name == "_meta") {
        return None;
    }
    let mut rest = Map::new();
    let mut meta = Map::new();
    for (name, value) in object.entries() {
        if name == "_meta" {
            match value {
                Value::Null => {}
                Value::Object(found) => meta = found.clone(),
                _ => return None,
            }
        } else {
            rest.insert(name.clone(), value.clone());
        }
    }
    Some((Some(rest), meta, repeated))
}

/// rmcp's `should_ignore_notification` on a value that failed to read as a message.
fn ignorable(value: &Value) -> bool {
    let Some(method) = value.get("method").and_then(Value::as_str) else {
        return false;
    };
    let is_notification = value.get("id").is_none();
    if is_notification && !is_standard_method(method) {
        return true;
    }
    method.starts_with("notifications/") && !is_standard_notification(method)
}

/// The methods of MCP 2026-07-28, as rmcp lists them.
pub fn is_standard_method(method: &str) -> bool {
    matches!(
        method,
        "initialize"
            | "ping"
            | "server/discover"
            | "prompts/get"
            | "prompts/list"
            | "resources/list"
            | "resources/read"
            | "resources/subscribe"
            | "resources/unsubscribe"
            | "resources/templates/list"
            | "subscriptions/listen"
            | "tools/call"
            | "tools/list"
            | "completion/complete"
            | "elicitation/create"
            | "logging/setLevel"
            | "roots/list"
            | "sampling/createMessage"
    ) || is_standard_notification(method)
}

pub fn is_standard_notification(method: &str) -> bool {
    matches!(
        method,
        "notifications/cancelled"
            | "notifications/initialized"
            | "notifications/message"
            | "notifications/progress"
            | "notifications/prompts/list_changed"
            | "notifications/resources/list_changed"
            | "notifications/resources/updated"
            | "notifications/roots/list_changed"
            | "notifications/subscriptions/acknowledged"
            | "notifications/tools/list_changed"
    )
}

// ---------------------------------------------------------------------------
// Repeated keys
// ---------------------------------------------------------------------------

/// A key of an object in the text, and where its value starts.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Key {
    name: String,
    value_at: usize,
}

fn repeats(keys: &[Key], names: &[&str]) -> bool {
    for name in names {
        let mut seen = 0usize;
        for key in keys {
            if key.name == *name {
                seen = seen.saturating_add(1);
            }
        }
        if seen > 1 {
            return true;
        }
    }
    false
}

pub(crate) fn skip_space(text: &[u8], mut at: usize) -> usize {
    while let Some(&b) = text.get(at) {
        if b == b' ' || b == b'\t' || b == b'\n' || b == b'\r' {
            at = at.saturating_add(1);
        } else {
            break;
        }
    }
    at
}

/// The index just past the string that opens at `at` (a `"`).
pub(crate) fn skip_string(text: &[u8], at: usize) -> Option<usize> {
    if text.get(at) != Some(&b'"') {
        return None;
    }
    let mut i = at.checked_add(1)?;
    loop {
        match text.get(i) {
            None => return None,
            Some(b'"') => return i.checked_add(1),
            Some(b'\\') => i = i.checked_add(2)?,
            Some(_) => i = i.checked_add(1)?,
        }
    }
}

/// The index just past the JSON value that starts at `at`. The text is known to be
/// JSON, so brackets are only counted, never matched by kind.
pub(crate) fn skip_value(text: &[u8], at: usize) -> Option<usize> {
    match text.get(at) {
        None => None,
        Some(b'"') => skip_string(text, at),
        Some(b'{') | Some(b'[') => {
            let mut depth = 0usize;
            let mut i = at;
            loop {
                match text.get(i) {
                    None => return None,
                    Some(b'"') => {
                        i = skip_string(text, i)?;
                        continue;
                    }
                    Some(b'{') | Some(b'[') => depth = depth.checked_add(1)?,
                    Some(b'}') | Some(b']') => {
                        depth = depth.checked_sub(1)?;
                        if depth == 0 {
                            return i.checked_add(1);
                        }
                    }
                    Some(_) => {}
                }
                i = i.checked_add(1)?;
            }
        }
        Some(_) => {
            let mut i = at;
            while let Some(&b) = text.get(i) {
                if b == b','
                    || b == b'}'
                    || b == b']'
                    || b == b' '
                    || b == b'\t'
                    || b == b'\n'
                    || b == b'\r'
                {
                    break;
                }
                i = i.checked_add(1)?;
            }
            Some(i)
        }
    }
}

/// The keys of the object that starts at or after `at` (white space and a byte order
/// mark may come first), in the order written, repeats included. `None` when the text
/// there is not an object.
fn object_keys(text: &[u8], at: usize) -> Option<Vec<Key>> {
    let mut i = skip_space(text, at);
    if text.get(i) != Some(&b'{') {
        return None;
    }
    i = skip_space(text, i.checked_add(1)?);
    let mut keys = Vec::new();
    if text.get(i) == Some(&b'}') {
        return Some(keys);
    }
    loop {
        let end = skip_string(text, i)?;
        let name = match exo_json::parse_bytes(text.get(i..end)?) {
            Ok(Value::String(name)) => name,
            _ => return None,
        };
        i = skip_space(text, end);
        if text.get(i) != Some(&b':') {
            return None;
        }
        i = skip_space(text, i.checked_add(1)?);
        keys.push(Key { name, value_at: i });
        i = skip_space(text, skip_value(text, i)?);
        match text.get(i) {
            Some(b',') => i = skip_space(text, i.checked_add(1)?),
            Some(b'}') => return Some(keys),
            _ => return None,
        }
    }
}

// ---------------------------------------------------------------------------
// What the server writes
// ---------------------------------------------------------------------------

/// A JSON-RPC error object.
#[derive(Clone, Debug, PartialEq)]
pub struct RpcError {
    pub code: i32,
    pub message: String,
    pub data: Option<Value>,
}

impl RpcError {
    pub fn new(code: i32, message: &str) -> RpcError {
        RpcError {
            code,
            message: message.to_string(),
            data: None,
        }
    }

    /// `-32601`, with the method as the message, as rmcp words it.
    pub fn method_not_found(method: &str) -> RpcError {
        RpcError::new(METHOD_NOT_FOUND, method)
    }

    pub fn to_value(&self) -> Value {
        ObjectBuilder::new()
            .field("code", self.code)
            .field("message", self.message.as_str())
            .field_opt("data", self.data.clone())
            .build()
    }
}

/// One message the server sends. It sends responses only: it makes no request and, with
/// only the `tools` capability and no `listChanged`, no notification.
#[derive(Clone, Debug, PartialEq)]
pub enum Outgoing {
    Result {
        id: RequestId,
        result: Value,
    },
    /// `id` is left out of the text when the request's id could not be read.
    Error {
        id: Option<RequestId>,
        error: RpcError,
    },
}

impl Outgoing {
    pub fn error(id: Option<RequestId>, code: i32, message: &str) -> Outgoing {
        Outgoing::Error {
            id,
            error: RpcError::new(code, message),
        }
    }

    /// The id this answers, when it has one.
    pub fn id(&self) -> Option<&RequestId> {
        match self {
            Outgoing::Result { id, .. } => Some(id),
            Outgoing::Error { id, .. } => id.as_ref(),
        }
    }

    pub fn is_error(&self) -> bool {
        matches!(self, Outgoing::Error { .. })
    }

    /// `jsonrpc`, `id`, then `result` or `error`: the order rmcp's structs print in.
    pub fn to_value(&self) -> Value {
        match self {
            Outgoing::Result { id, result } => ObjectBuilder::new()
                .field("jsonrpc", "2.0")
                .field("id", id.to_value())
                .field("result", result.clone())
                .build(),
            Outgoing::Error { id, error } => {
                let id = id.as_ref().map(|id| id.to_value());
                ObjectBuilder::new()
                    .field("jsonrpc", "2.0")
                    .field_opt("id", id)
                    .field("error", error.to_value())
                    .build()
            }
        }
    }

    /// The message as one line of compact JSON, without a line end.
    pub fn to_json(&self) -> String {
        exo_json::to_string(&self.to_value())
    }
}
