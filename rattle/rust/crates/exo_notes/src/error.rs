//! What a query answers when it cannot answer: the reference's error codes that the
//! read side gives (`src/error.rs`), with the same messages.

use crate::gate::NoteLoc;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Error {
    /// No such note, line or write among the vaults the caller may read.
    NotFound(String),
    /// An argument breaks a rule; `field` names it.
    InvalidArgument { field: String, message: String },
    /// A name means several notes; each is a candidate. Only notes of vaults the
    /// caller may read are counted and listed.
    Ambiguous {
        message: String,
        candidates: Vec<NoteLoc>,
    },
    /// The answer needs something the snapshot does not hold.
    NotIndexed(String),
}

pub type Result<T> = std::result::Result<T, Error>;

impl Error {
    pub fn invalid(field: &str, message: String) -> Error {
        Error::InvalidArgument {
            field: field.to_string(),
            message,
        }
    }

    /// The contract's code for the error.
    pub fn code(&self) -> &'static str {
        match self {
            Error::NotFound(_) => "not_found",
            Error::InvalidArgument { .. } => "invalid_argument",
            Error::Ambiguous { .. } => "ambiguous",
            Error::NotIndexed(_) => "not_indexed",
        }
    }

    pub fn message(&self) -> &str {
        match self {
            Error::NotFound(m) => m,
            Error::InvalidArgument { message, .. } => message,
            Error::Ambiguous { message, .. } => message,
            Error::NotIndexed(m) => m,
        }
    }
}
