//! Tests. The expected texts in `printing.rs` are what serde_json 1.0.157 prints.

mod hostile;
mod parsing;
mod printing;
mod value;

use crate::{Error, ErrorKind, Value, parse};

/// Parses text that must be valid.
fn ok(text: &str) -> Value {
    match parse(text) {
        Ok(value) => value,
        Err(error) => panic!("{text:?} should parse: {error}"),
    }
}

/// The error for text that must be refused.
fn bad(text: &str) -> Error {
    bad_bytes(text.as_bytes())
}

fn bad_bytes(bytes: &[u8]) -> Error {
    match crate::parse_bytes(bytes) {
        Ok(value) => panic!("{bytes:?} should be refused, gave {value}"),
        Err(error) => error,
    }
}

fn refuses(text: &str, kind: ErrorKind, offset: usize) {
    assert_eq!(bad(text), Error { kind, offset }, "{text:?}");
}
