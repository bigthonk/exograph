//! The JSON of the locations every answer uses: the reference's `CodeLoc`,
//! `CommitLoc` and `NoteLoc` (`src/mcp/types.rs`). A member the reference leaves out
//! when it is absent is left out here. Each tool builds the rest of its answer.

use exo_git::Oid;
use exo_json::{ObjectBuilder, Value};
use exo_notes::gate::NoteLoc;

/// `[first, last]`.
pub fn lines(lines: [u32; 2]) -> Value {
    Value::Array(vec![Value::from(lines[0]), Value::from(lines[1])])
}

/// A place in code at a commit.
pub fn code_loc(
    repo: &str,
    path: &str,
    commit: &Oid,
    span: Option<[u32; 2]>,
    symbol: Option<&str>,
) -> Value {
    let mut out = ObjectBuilder::new()
        .field("repo", repo)
        .field("path", path)
        .field("commit", commit.to_hex());
    if let Some(span) = span {
        out = out.field("lines", lines(span));
    }
    if let Some(symbol) = symbol {
        out = out.field("symbol", symbol);
    }
    out.build()
}

/// A whole commit.
pub fn commit_loc(repo: &str, commit: &Oid) -> Value {
    ObjectBuilder::new()
        .field("repo", repo)
        .field("commit", commit.to_hex())
        .build()
}

/// A note, or lines of one. Only the gate of `exo_notes` makes a [`NoteLoc`], so every
/// note location in an answer is one the caller may read.
pub fn note_loc(loc: &NoteLoc) -> Value {
    let mut out = ObjectBuilder::new()
        .field("vault", loc.vault())
        .field("note", loc.note())
        .field("checksum", loc.checksum());
    if let Some(span) = loc.lines() {
        out = out.field("lines", lines(span));
    }
    if let Some(id) = loc.line_id() {
        out = out.field("line_id", id);
    }
    out.build()
}

/// A list of strings.
pub fn strings(items: &[String]) -> Value {
    let mut out = Vec::with_capacity(items.len());
    for item in items {
        out.push(Value::from(item.as_str()));
    }
    Value::Array(out)
}
