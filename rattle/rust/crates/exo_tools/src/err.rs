//! Failures of a tool, as `exo_mcp::ToolError`: the codes of contract 3.3 that
//! `ToolError` has no constructor for, and the errors of the sibling crates turned
//! into them with the reference's codes.

use exo_json::Value;
use exo_mcp::ToolError;

pub type Result<T> = core::result::Result<T, ToolError>;

pub fn invalid(field: &str, message: &str) -> ToolError {
    ToolError::invalid(field, message)
}

pub fn not_found(message: &str) -> ToolError {
    ToolError::not_found(message)
}

pub fn not_indexed(message: &str) -> ToolError {
    ToolError::new("not_indexed", message)
}

pub fn refused(message: &str) -> ToolError {
    ToolError::refused(message)
}

pub fn internal(message: &str) -> ToolError {
    ToolError::internal(message)
}

pub fn cursor_expired(message: &str) -> ToolError {
    ToolError::new("cursor_expired", message)
}

/// `ambiguous`, with each candidate's location.
pub fn ambiguous(message: &str, candidates: Vec<Value>) -> ToolError {
    ToolError::new("ambiguous", message).with("candidates", Value::Array(candidates))
}

pub fn is(error: &ToolError, code: &str) -> bool {
    error.code == code
}

/// The message of an error without the `field: ` an `invalid_argument` starts with
/// and the `internal: ` an internal one does.
pub fn bare_message(error: &ToolError) -> &str {
    if error.code == "internal" {
        return match error.message.strip_prefix("internal: ") {
            Some(rest) => rest,
            None => &error.message,
        };
    }
    match error.field() {
        Some(field) => match error.message.strip_prefix(field) {
            Some(rest) => match rest.strip_prefix(": ") {
                Some(rest) => rest,
                None => &error.message,
            },
            None => &error.message,
        },
        None => &error.message,
    }
}

/// A failure of git as the reference words one: `not_found` stays, the rest is
/// `internal` (its `Error::Git`).
pub fn git(error: &exo_git::Error) -> ToolError {
    match error {
        exo_git::Error::NotFound(m) => not_found(m),
        exo_git::Error::Ambiguous(m) => not_found(m),
        exo_git::Error::Unsupported(m) => not_found(m),
        other => internal(&format!("git: {other}")),
    }
}

pub fn history(error: &exo_history::Error) -> ToolError {
    match error {
        exo_history::Error::NotFound(m) => not_found(m),
        exo_history::Error::NotIndexed(m) => not_indexed(m),
        exo_history::Error::Invalid { field, message } => invalid(field, message),
        exo_history::Error::CursorExpired(m) => cursor_expired(m),
        exo_history::Error::Internal(m) => internal(m),
    }
}

pub fn search(error: &exo_search::SearchError) -> ToolError {
    match error.field {
        Some(field) => {
            let prefix = format!("{field}: ");
            let bare = match error.message.strip_prefix(prefix.as_str()) {
                Some(rest) => rest,
                None => error.message.as_str(),
            };
            invalid(field, bare)
        }
        None => {
            if error.code == "internal" {
                internal(&error.message)
            } else {
                ToolError::new(error.code, &error.message)
            }
        }
    }
}

pub fn notes(error: &exo_notes::error::Error) -> ToolError {
    match error {
        exo_notes::error::Error::NotFound(m) => not_found(m),
        exo_notes::error::Error::InvalidArgument { field, message } => invalid(field, message),
        exo_notes::error::Error::NotIndexed(m) => not_indexed(m),
        exo_notes::error::Error::Ambiguous {
            message,
            candidates,
        } => {
            let mut list = Vec::with_capacity(candidates.len());
            for candidate in candidates {
                list.push(crate::out::note_loc(candidate));
            }
            ambiguous(message, list)
        }
    }
}

pub fn access(error: &exo_access::Error) -> ToolError {
    exo_cli::tools::tool_error(error)
}

pub fn io(context: &str, error: &std::io::Error) -> ToolError {
    internal(&format!("{context}: {error}"))
}
