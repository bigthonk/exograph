//! The crate's one error type.
//!
//! The first eight variants are the error codes of contract section 3.3 and reach MCP
//! clients as they are. The rest are failures inside the server; they all report the code
//! `internal`, which the contract does not list (see docs/ASSUMPTIONS.md).

use std::fmt;

use serde_json::{Value, json};

use crate::mcp::types::Loc;

/// `Result` with the crate's [`Error`].
pub type Result<T> = std::result::Result<T, Error>;

#[derive(Debug)]
pub enum Error {
    /// Schema violation, a broken "exactly one of" rule, or an argument that does not
    /// apply to the chosen `op`.
    InvalidArgument { field: String, message: String },
    /// No such repository, path, symbol, note, commit or ref.
    NotFound(String),
    /// It exists, but the index cannot answer for that revision or scope.
    NotIndexed(String),
    /// Several candidates match.
    Ambiguous {
        message: String,
        candidates: Vec<Loc>,
    },
    /// An indexed head moved since the cursor was issued.
    CursorExpired(String),
    /// The note changed since the caller read it. `checksum` is the current one.
    StaleChecksum { checksum: String, message: String },
    /// A write the server will not make (contract 3.3).
    Refused(String),
    /// Line `index` of a `note_append` call failed validation. The index counts
    /// observations first, then relations, from 0.
    InvalidLine { index: usize, reason: String },

    /// A file-system failure. `context` says what was being done, and to which path.
    Io {
        context: String,
        source: std::io::Error,
    },
    /// A failure reported by SQLite.
    Sqlite(rusqlite::Error),
    /// A failure reading a mirror, or running system git.
    Git(String),
    /// `exograph.toml` is missing, malformed or inconsistent.
    Config(String),
    /// Anything else that is the server's fault.
    Internal(String),
}

impl Error {
    /// `invalid_argument` for `field`.
    pub fn invalid(field: impl Into<String>, message: impl Into<String>) -> Error {
        Error::InvalidArgument {
            field: field.into(),
            message: message.into(),
        }
    }

    /// `not_found`.
    pub fn not_found(message: impl Into<String>) -> Error {
        Error::NotFound(message.into())
    }

    /// `not_indexed`.
    pub fn not_indexed(message: impl Into<String>) -> Error {
        Error::NotIndexed(message.into())
    }

    /// `refused`.
    pub fn refused(message: impl Into<String>) -> Error {
        Error::Refused(message.into())
    }

    /// An I/O failure with what was being done, for example `"read /root/exograph.toml"`.
    pub fn io(context: impl Into<String>, source: std::io::Error) -> Error {
        Error::Io {
            context: context.into(),
            source,
        }
    }

    /// A git failure.
    pub fn git(message: impl Into<String>) -> Error {
        Error::Git(message.into())
    }

    /// A config failure.
    pub fn config(message: impl Into<String>) -> Error {
        Error::Config(message.into())
    }

    /// An internal failure.
    pub fn internal(message: impl Into<String>) -> Error {
        Error::Internal(message.into())
    }

    /// The contract's error code (section 3.3), or `internal`.
    pub fn code(&self) -> &'static str {
        match self {
            Error::InvalidArgument { .. } => "invalid_argument",
            Error::NotFound(_) => "not_found",
            Error::NotIndexed(_) => "not_indexed",
            Error::Ambiguous { .. } => "ambiguous",
            Error::CursorExpired(_) => "cursor_expired",
            Error::StaleChecksum { .. } => "stale_checksum",
            Error::Refused(_) => "refused",
            Error::InvalidLine { .. } => "invalid_line",
            Error::Io { .. }
            | Error::Sqlite(_)
            | Error::Git(_)
            | Error::Config(_)
            | Error::Internal(_) => "internal",
        }
    }

    /// True when SQLite says a file is damaged or is not a database at all. An index
    /// file in that state is deleted and built again: the index is derived.
    pub fn is_damaged_index(&self) -> bool {
        matches!(
            self,
            Error::Sqlite(rusqlite::Error::SqliteFailure(failure, _))
                if matches!(
                    failure.code,
                    rusqlite::ErrorCode::DatabaseCorrupt | rusqlite::ErrorCode::NotADatabase
                )
        )
    }

    /// The same error with every occurrence of the given directories replaced by the
    /// given names, so that an answer to a client does not say where on the machine
    /// the root lies. An error that names none of them is returned as it is.
    pub fn without_paths(self, replace: &[(String, &str)]) -> Error {
        let clean = |text: &str| -> String {
            let mut out = text.to_string();
            for (path, name) in replace {
                if !path.is_empty() {
                    out = out.replace(path.as_str(), name);
                }
            }
            out
        };
        if clean(&self.to_string()) == self.to_string() {
            return self;
        }
        match self {
            Error::InvalidArgument { field, message } => Error::InvalidArgument {
                field,
                message: clean(&message),
            },
            Error::NotFound(m) => Error::NotFound(clean(&m)),
            Error::NotIndexed(m) => Error::NotIndexed(clean(&m)),
            Error::Ambiguous {
                message,
                candidates,
            } => Error::Ambiguous {
                message: clean(&message),
                candidates,
            },
            Error::CursorExpired(m) => Error::CursorExpired(clean(&m)),
            Error::StaleChecksum { checksum, message } => Error::StaleChecksum {
                checksum,
                message: clean(&message),
            },
            Error::Refused(m) => Error::Refused(clean(&m)),
            Error::InvalidLine { index, reason } => Error::InvalidLine {
                index,
                reason: clean(&reason),
            },
            Error::Io { context, source } => Error::Io {
                context: clean(&context),
                source,
            },
            // The text of a SQLite failure is SQLite's own; it is kept, cleaned, as text.
            Error::Sqlite(e) => Error::Internal(clean(&format!("sqlite: {e}"))),
            Error::Git(m) => Error::Git(clean(&m)),
            Error::Config(m) => Error::Config(clean(&m)),
            Error::Internal(m) => Error::Internal(clean(&m)),
        }
    }

    /// True for the eight codes a caller can act on; false for `internal`.
    pub fn is_contract_code(&self) -> bool {
        self.code() != "internal"
    }

    /// The body of a failed tool call (contract 3.3):
    /// `{ "error": { "code": ..., "message": ..., <extra fields> } }`.
    ///
    /// Like every answer, at most [`crate::mcp::support::ANSWER_MAX_BYTES`] of compact
    /// JSON (contract 3.2): a body over that has each message, field or reason longer
    /// than [`ERROR_TEXT_KEEPS`] bytes shortened to its first [`ERROR_TEXT_KEEPS`], and
    /// its list of candidates loses its tail. A body within it is left whole.
    pub fn to_json(&self) -> Value {
        let mut body = self.to_json_whole();
        bound_error(&mut body, crate::mcp::support::ANSWER_MAX_BYTES);
        body
    }

    fn to_json_whole(&self) -> Value {
        let mut error = json!({ "code": self.code(), "message": self.to_string() });
        match self {
            Error::InvalidArgument { field, .. } => error["field"] = json!(field),
            Error::Ambiguous { candidates, .. } => {
                error["candidates"] = serde_json::to_value(candidates).unwrap_or(Value::Null);
            }
            Error::StaleChecksum { checksum, .. } => error["checksum"] = json!(checksum),
            Error::InvalidLine { index, reason } => {
                error["index"] = json!(index);
                error["reason"] = json!(reason);
            }
            _ => {}
        }
        json!({ "error": error })
    }
}

/// What a shortened text of an error answer keeps, in bytes, before `...`.
pub const ERROR_TEXT_KEEPS: usize = 4096;

/// Keeps an error body within `cap` bytes of compact JSON.
fn bound_error(body: &mut Value, cap: usize) {
    let size = |body: &Value| serde_json::to_vec(body).map_or(usize::MAX, |v| v.len());
    if size(body) <= cap {
        return;
    }
    let Some(Value::Object(error)) = body.get_mut("error") else {
        return;
    };
    for key in ["message", "field", "reason"] {
        if let Some(Value::String(text)) = error.get_mut(key)
            && text.len() > ERROR_TEXT_KEEPS
        {
            let mut at = ERROR_TEXT_KEEPS;
            while !text.is_char_boundary(at) {
                at -= 1;
            }
            text.truncate(at);
            text.push_str("...");
        }
    }
    let over = size(body).saturating_sub(cap);
    if over > 0
        && let Some(Value::Array(candidates)) =
            body.get_mut("error").and_then(|e| e.get_mut("candidates"))
    {
        let mut over = over;
        while over > 0 && !candidates.is_empty() {
            let gone = candidates
                .pop()
                .map_or(0, |c| serde_json::to_vec(&c).map_or(0, |v| v.len()) + 1);
            over = over.saturating_sub(gone);
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::InvalidArgument { field, message } => write!(f, "{field}: {message}"),
            Error::NotFound(m)
            | Error::NotIndexed(m)
            | Error::CursorExpired(m)
            | Error::Refused(m) => f.write_str(m),
            Error::Ambiguous { message, .. } | Error::StaleChecksum { message, .. } => {
                f.write_str(message)
            }
            Error::InvalidLine { index, reason } => write!(f, "line {index}: {reason}"),
            Error::Io { context, source } => write!(f, "{context}: {source}"),
            Error::Sqlite(e) if self.is_damaged_index() => write!(
                f,
                "sqlite: {e}. An index file is damaged; the index is derived, and `exograph sync` (or a running server's next pass) deletes the damaged file and builds it again"
            ),
            Error::Sqlite(e) => write!(f, "sqlite: {e}"),
            Error::Git(m) => write!(f, "git: {m}"),
            Error::Config(m) => write!(f, "config: {m}"),
            Error::Internal(m) => write!(f, "internal: {m}"),
        }
    }
}

impl std::error::Error for Error {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Error::Io { source, .. } => Some(source),
            Error::Sqlite(e) => Some(e),
            _ => None,
        }
    }
}

impl From<rusqlite::Error> for Error {
    fn from(e: rusqlite::Error) -> Self {
        Error::Sqlite(e)
    }
}

impl From<gix::Error> for Error {
    fn from(e: gix::Error) -> Self {
        Error::Git(e.to_string())
    }
}

impl From<serde_json::Error> for Error {
    fn from(e: serde_json::Error) -> Self {
        Error::Internal(format!("json: {e}"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mcp::types::{CommitLoc, NoteLoc};
    use crate::util::Oid;

    /// Contract 3.2: only an error answer over the cap is shortened, and then each long
    /// text keeps its first 4 KiB and `...`; one within the cap keeps a long message.
    #[test]
    fn only_an_error_answer_over_the_cap_keeps_the_first_4_kib_of_its_texts() {
        let cap = crate::mcp::support::ANSWER_MAX_BYTES;
        let within = Error::refused("x".repeat(2 * ERROR_TEXT_KEEPS));
        assert_eq!(
            within.to_json()["error"]["message"],
            json!("x".repeat(2 * ERROR_TEXT_KEEPS))
        );
        let over = Error::invalid("y".repeat(cap), "z".repeat(cap));
        let body = over.to_json();
        assert!(serde_json::to_vec(&body).unwrap().len() <= cap);
        for key in ["message", "field"] {
            let text = body["error"][key].as_str().unwrap();
            assert_eq!(text.len(), ERROR_TEXT_KEEPS + 3, "{key}");
            assert!(text.ends_with("..."), "{key}");
        }
        assert!(body["error"]["field"].as_str().unwrap().starts_with('y'));
    }

    #[test]
    fn codes_cover_the_contract_table() {
        let io = std::io::Error::other("boom");
        let cases: Vec<(Error, &str)> = vec![
            (
                Error::invalid("limit", "must be at least 1"),
                "invalid_argument",
            ),
            (Error::not_found("no such repository"), "not_found"),
            (
                Error::not_indexed("not indexed at that commit"),
                "not_indexed",
            ),
            (
                Error::Ambiguous {
                    message: "two notes share the title".into(),
                    candidates: vec![],
                },
                "ambiguous",
            ),
            (Error::CursorExpired("head moved".into()), "cursor_expired"),
            (
                Error::StaleChecksum {
                    checksum: "sha256:00".into(),
                    message: "the note changed".into(),
                },
                "stale_checksum",
            ),
            (Error::refused("under sources/"), "refused"),
            (
                Error::InvalidLine {
                    index: 2,
                    reason: "no evidence".into(),
                },
                "invalid_line",
            ),
            (Error::io("read x", io), "internal"),
            (Error::Sqlite(rusqlite::Error::InvalidQuery), "internal"),
            (Error::git("fetch failed"), "internal"),
            (Error::config("schema must be 1"), "internal"),
            (Error::internal("bug"), "internal"),
        ];
        for (err, code) in &cases {
            assert_eq!(err.code(), *code);
            let body = err.to_json();
            assert_eq!(body["error"]["code"], *code);
            assert!(!body["error"]["message"].as_str().unwrap().is_empty());
            assert_eq!(err.is_contract_code(), *code != "internal");
        }
    }

    /// The answer cap of contract 3.2 covers an error answer too.
    #[test]
    fn an_error_answer_is_bounded() {
        let cap = crate::mcp::support::ANSWER_MAX_BYTES;
        let size = |e: &Error| serde_json::to_vec(&e.to_json()).unwrap().len();
        let huge = "x".repeat(cap + 10);
        let e = Error::invalid(huge.clone(), format!("must not repeat an item: {huge}"));
        assert!(size(&e) <= cap, "{}", size(&e));
        let message = e.to_json()["error"]["message"]
            .as_str()
            .unwrap()
            .to_string();
        assert!(message.ends_with("...") && message.starts_with("xxx"));
        let e = Error::InvalidLine {
            index: 1,
            reason: huge.clone(),
        };
        assert!(size(&e) <= cap);
        let candidate = |i: usize| {
            Loc::Note(NoteLoc {
                vault: "org".into(),
                note: format!("{}-{i}.md", "n".repeat(200)),
                checksum: "sha256:00".into(),
                lines: None,
                line_id: None,
            })
        };
        let e = Error::Ambiguous {
            message: "several notes".into(),
            candidates: (0..5000).map(candidate).collect(),
        };
        assert!(size(&e) <= cap, "{}", size(&e));
        assert!(e.to_json()["error"]["candidates"].as_array().unwrap().len() > 100);
        // A short error is left as it is.
        let e = Error::not_found("no such note");
        assert_eq!(e.to_json()["error"]["message"], "no such note");
    }

    #[test]
    fn extra_fields() {
        let e = Error::invalid("lines", "first is after last").to_json();
        assert_eq!(e["error"]["field"], "lines");
        assert_eq!(e["error"]["message"], "lines: first is after last");

        let oid = Oid::from_hex("4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c").unwrap();
        let e = Error::Ambiguous {
            message: "two matches".into(),
            candidates: vec![
                Loc::Commit(CommitLoc {
                    repo: "github.com/acme/payments".into(),
                    commit: oid,
                }),
                Loc::Note(NoteLoc {
                    vault: String::new(),
                    note: "projects/pricing.md".into(),
                    checksum: "sha256:00".into(),
                    lines: None,
                    line_id: None,
                }),
            ],
        }
        .to_json();
        assert_eq!(e["error"]["candidates"][0]["commit"], oid.to_hex());
        assert_eq!(e["error"]["candidates"][1]["note"], "projects/pricing.md");

        let e = Error::StaleChecksum {
            checksum: "sha256:ab".into(),
            message: "changed".into(),
        }
        .to_json();
        assert_eq!(e["error"]["checksum"], "sha256:ab");

        let e = Error::InvalidLine {
            index: 3,
            reason: "a source points at a derived note".into(),
        }
        .to_json();
        assert_eq!(e["error"]["index"], 3);
        assert_eq!(e["error"]["reason"], "a source points at a derived note");
        assert!(e["error"].get("field").is_none());
    }

    #[test]
    fn conversions() {
        let e: Error = rusqlite::Error::InvalidQuery.into();
        assert!(matches!(e, Error::Sqlite(_)));
        let e: Error = serde_json::from_str::<Value>("{").unwrap_err().into();
        assert_eq!(e.code(), "internal");
        let e = Error::io("open /x", std::io::Error::other("denied"));
        assert_eq!(e.to_string(), "open /x: denied");
    }
}
