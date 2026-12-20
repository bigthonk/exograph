//! exo_json: a small JSON library for the Exograph MCP (JSON-RPC 2.0) server.
//!
//! - [`Value`], [`Number`] and [`Map`] hold a document. A map keeps its keys in the order
//!   they were inserted, so printing is stable byte for byte.
//! - [`parse`] and [`parse_bytes`] are a strict RFC 8259 parser with a nesting limit.
//! - [`to_string`] and [`to_string_pretty`] print as `serde_json` does.
//! - [`ObjectBuilder`] and the `req_*`/`opt_*` methods of [`Map`] are for hand-written
//!   encoding and decoding of protocol structs.
//!
//! See `NOTES.md` for the decisions about numbers and the differences from `serde_json`.

mod builder;
mod decode;
mod error;
mod map;
mod number;
mod parse;
mod print;
mod value;

#[cfg(test)]
mod tests;

pub use builder::ObjectBuilder;
pub use decode::FieldError;
pub use error::{Error, ErrorKind};
pub use map::{Map, MapIter};
pub use number::Number;
pub use parse::{DEFAULT_MAX_DEPTH, parse, parse_bytes, parse_bytes_with_depth};
pub use print::{to_string, to_string_pretty, to_vec, write_compact, write_escaped, write_pretty};
pub use value::Value;
