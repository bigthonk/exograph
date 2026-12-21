//! The errors of a write: the variants of the reference's `src/error.rs` that the write
//! path can return, with the same codes and the same text.

use std::fmt;

/// `Result` with this crate's [`Error`].
pub type Result<T> = std::result::Result<T, Error>;

#[derive(Debug)]
pub enum Error {
    /// `invalid_argument`: a broken rule of the schema, named by its field.
    InvalidArgument { field: String, message: String },
    /// `not_found`.
    NotFound(String),
    /// `stale_checksum`: the note changed since the caller read it. `checksum` is the
    /// current one.
    StaleChecksum { checksum: String, message: String },
    /// `refused`: a write the server will not make (contract 3.3).
    Refused(String),
    /// `invalid_line`: line `index` of the call failed validation. The index counts
    /// observations first, then relations, from 0.
    InvalidLine { index: usize, reason: String },
    /// A file-system failure. `context` says what was being done, and to which path.
    Io {
        context: String,
        source: std::io::Error,
    },
    /// The hook that makes a vault a git working tree failed (`Error::Git` there).
    Git(String),
    /// `exograph.toml` is inconsistent.
    Config(String),
    /// Anything else that is the server's fault.
    Internal(String),
}

impl Error {
    /// `invalid_argument` for `field`.
    pub fn invalid(field: &str, message: String) -> Error {
        Error::InvalidArgument {
            field: field.to_string(),
            message,
        }
    }

    /// `not_found`.
    pub fn not_found(message: String) -> Error {
        Error::NotFound(message)
    }

    /// `refused`.
    pub fn refused(message: String) -> Error {
        Error::Refused(message)
    }

    /// `invalid_line` for the line at `index`.
    pub fn invalid_line(index: usize, reason: String) -> Error {
        Error::InvalidLine { index, reason }
    }

    /// An I/O failure with what was being done, for example `"read /root/a.md"`.
    pub fn io(context: String, source: std::io::Error) -> Error {
        Error::Io { context, source }
    }

    /// An internal failure.
    pub fn internal(message: String) -> Error {
        Error::Internal(message)
    }

    /// The contract's error code (section 3.3), or `internal`.
    pub fn code(&self) -> &'static str {
        match self {
            Error::InvalidArgument { .. } => "invalid_argument",
            Error::NotFound(_) => "not_found",
            Error::StaleChecksum { .. } => "stale_checksum",
            Error::Refused(_) => "refused",
            Error::InvalidLine { .. } => "invalid_line",
            Error::Io { .. } => "internal",
            Error::Git(_) => "internal",
            Error::Config(_) => "internal",
            Error::Internal(_) => "internal",
        }
    }

    /// The field of an `invalid_argument`.
    pub fn field(&self) -> Option<&str> {
        match self {
            Error::InvalidArgument { field, .. } => Some(field.as_str()),
            _ => None,
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::InvalidArgument { field, message } => write!(f, "{field}: {message}"),
            Error::NotFound(m) => f.write_str(m),
            Error::StaleChecksum { message, .. } => f.write_str(message),
            Error::Refused(m) => f.write_str(m),
            Error::InvalidLine { index, reason } => write!(f, "line {index}: {reason}"),
            Error::Io { context, source } => write!(f, "{context}: {source}"),
            Error::Git(m) => write!(f, "git: {m}"),
            Error::Config(m) => write!(f, "config: {m}"),
            Error::Internal(m) => write!(f, "internal: {m}"),
        }
    }
}

/// The access layer's errors keep their code and text.
impl From<exo_access::Error> for Error {
    fn from(e: exo_access::Error) -> Error {
        match e {
            exo_access::Error::InvalidArgument { field, message } => {
                Error::InvalidArgument { field, message }
            }
            exo_access::Error::NotFound(m) => Error::NotFound(m),
            exo_access::Error::Refused(m) => Error::Refused(m),
            exo_access::Error::Io { context, source } => Error::Io { context, source },
            exo_access::Error::Config(m) => Error::Config(m),
            exo_access::Error::Internal(m) => Error::Internal(m),
        }
    }
}
