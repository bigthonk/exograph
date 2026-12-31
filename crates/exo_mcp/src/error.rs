//! A tool's failure, as a value: the error body of contract 3.3.
//!
//! The reference's `Error::to_json` builds a `serde_json::Value`, whose objects print
//! their keys sorted; [`ToolError::to_json`] sorts for the same bytes.

use exo_json::{Map, ObjectBuilder, Value};

/// The most bytes of compact JSON one answer holds (contract 3.2).
pub const ANSWER_MAX_BYTES: usize = 256 * 1024;
/// What a shortened text of an error answer keeps, in bytes, before `...`.
pub const ERROR_TEXT_KEEPS: usize = 4096;

/// A failed tool call. `code` is one of the codes of contract 3.3; `message` is the
/// whole message a client reads (for `invalid_argument` it starts with the field).
#[derive(Clone, Debug, PartialEq)]
pub struct ToolError {
    pub code: String,
    pub message: String,
    /// The other members of the error object: `field`, `candidates`, `checksum`,
    /// `index`, `reason`.
    pub extra: Map,
}

impl ToolError {
    /// An error with a code and the message as a client reads it.
    pub fn new(code: &str, message: &str) -> ToolError {
        ToolError {
            code: code.to_string(),
            message: message.to_string(),
            extra: Map::new(),
        }
    }

    /// The same error with one more member.
    pub fn with(mut self, key: &str, value: Value) -> ToolError {
        self.extra.insert(key, value);
        self
    }

    /// `invalid_argument` naming `field`; the message reads `field: message`.
    pub fn invalid(field: &str, message: &str) -> ToolError {
        let mut text =
            String::with_capacity(field.len().saturating_add(message.len()).saturating_add(2));
        text.push_str(field);
        text.push_str(": ");
        text.push_str(message);
        ToolError::new("invalid_argument", &text).with("field", Value::from(field))
    }

    pub fn not_found(message: &str) -> ToolError {
        ToolError::new("not_found", message)
    }

    pub fn refused(message: &str) -> ToolError {
        ToolError::new("refused", message)
    }

    /// `internal`; the message reads `internal: message`.
    pub fn internal(message: &str) -> ToolError {
        let mut text = String::from("internal: ");
        text.push_str(message);
        ToolError::new("internal", &text)
    }

    /// The `field` of an `invalid_argument`.
    pub fn field(&self) -> Option<&str> {
        self.extra.get("field").and_then(Value::as_str)
    }

    /// `{"error": {"code": .., "message": .., ...}}`, keys sorted, kept within
    /// [`ANSWER_MAX_BYTES`] as the reference keeps it.
    pub fn to_json(&self) -> Value {
        let mut error = Map::new();
        error.insert("code", self.code.as_str());
        error.insert("message", self.message.as_str());
        for (key, value) in self.extra.entries() {
            error.insert(key.clone(), value.clone());
        }
        let mut body = ObjectBuilder::new()
            .field("error", Value::Object(error))
            .build();
        body.sort_all_keys();
        bound_error(&mut body, ANSWER_MAX_BYTES);
        body
    }
}

fn size(body: &Value) -> usize {
    exo_json::to_string(body).len()
}

fn shorten(text: &mut String) {
    if text.len() <= ERROR_TEXT_KEEPS {
        return;
    }
    let mut at = ERROR_TEXT_KEEPS;
    while at > 0 && !text.is_char_boundary(at) {
        at = at.saturating_sub(1);
    }
    text.truncate(at);
    text.push_str("...");
}

/// Keeps an error body within `cap` bytes of compact JSON: long texts are cut to
/// [`ERROR_TEXT_KEEPS`] bytes, then `candidates` loses its tail.
fn bound_error(body: &mut Value, cap: usize) {
    if size(body) <= cap {
        return;
    }
    for key in ["message", "field", "reason"] {
        if let Some(Value::String(text)) = body.get_mut("error").and_then(|e| e.get_mut(key)) {
            shorten(text);
        }
    }
    let mut over = size(body).saturating_sub(cap);
    if over == 0 {
        return;
    }
    if let Some(Value::Array(candidates)) =
        body.get_mut("error").and_then(|e| e.get_mut("candidates"))
    {
        while over > 0 {
            match candidates.pop() {
                Some(gone) => over = over.saturating_sub(size(&gone).saturating_add(1)),
                None => break,
            }
        }
    }
}
