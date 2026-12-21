//! The errors of the access layer: the variants of the reference's `src/error.rs` that
//! `src/access` can return, with the same codes and the same text.

use std::fmt;

/// `Result` with this crate's [`Error`].
pub type Result<T> = std::result::Result<T, Error>;

#[derive(Debug)]
pub enum Error {
    /// `invalid_argument`: an argument that is not what its field takes.
    InvalidArgument { field: String, message: String },
    /// `not_found`.
    NotFound(String),
    /// `refused`: something the server will not do (contract 3.3).
    Refused(String),
    /// A file-system failure. `context` says what was being done, and to which path.
    Io {
        context: String,
        source: std::io::Error,
    },
    /// `exograph.toml`, or a credential file, is malformed or inconsistent.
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

    /// An I/O failure with what was being done, for example `"read /root/x.json"`.
    pub fn io(context: String, source: std::io::Error) -> Error {
        Error::Io { context, source }
    }

    /// A config failure.
    pub fn config(message: String) -> Error {
        Error::Config(message)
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
            Error::Refused(_) => "refused",
            Error::Io { .. } => "internal",
            Error::Config(_) => "internal",
            Error::Internal(_) => "internal",
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::InvalidArgument { field, message } => write!(f, "{field}: {message}"),
            Error::NotFound(m) => f.write_str(m),
            Error::Refused(m) => f.write_str(m),
            Error::Io { context, source } => write!(f, "{context}: {source}"),
            Error::Config(m) => write!(f, "config: {m}"),
            Error::Internal(m) => write!(f, "internal: {m}"),
        }
    }
}
