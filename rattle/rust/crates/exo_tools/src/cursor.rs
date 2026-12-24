//! The opaque `cursor` of a paged tool: the reference's `src/mcp/cursor.rs`, byte for
//! byte, so that a cursor either server issued reads the same in the other.
//!
//! A cursor is base64url (no padding) of `{"v":1,"t":tool,"a":digest of the
//! arguments,"h":digest of the indexed heads,"o":offset,"s":state?}`.

use exo_git::Oid;
use exo_json::{Map, Value};

use crate::err::{Result, cursor_expired, invalid};

const VERSION: u64 = 1;

/// Arguments a caller may change between pages without starting a new call.
const FREE_ARGUMENTS: [&str; 3] = ["cursor", "limit", "verbosity"];

/// One indexed head a page was computed against.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct HeadKey {
    pub repo: String,
    pub ref_name: String,
    pub commit: Oid,
}

impl HeadKey {
    pub fn new(repo: &str, ref_name: &str, commit: Oid) -> HeadKey {
        HeadKey {
            repo: repo.to_string(),
            ref_name: ref_name.to_string(),
            commit,
        }
    }
}

/// Where the next page starts.
#[derive(Clone, Debug, PartialEq)]
pub struct Position {
    pub offset: u64,
    /// Whatever else the tool needs to continue; it comes back unchanged.
    pub state: Option<Value>,
}

impl Position {
    pub fn at(offset: u64) -> Position {
        Position {
            offset,
            state: None,
        }
    }
}

/// What a cursor is valid for: the tool, its arguments and the indexed heads.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CursorScope {
    tool: String,
    arguments: String,
    heads: String,
}

fn digest(bytes: &[u8]) -> String {
    exo_hash::sha256_hex_prefix(bytes, 16)
}

/// The JSON text of `value` with the keys of every object in byte order and no
/// whitespace.
pub fn canonical_json(value: &Value) -> String {
    let mut sorted = value.clone();
    sorted.sort_all_keys();
    exo_json::to_string(&sorted)
}

/// A digest of a set of indexed heads, the same for any order of `heads`.
pub fn heads_digest(heads: &[HeadKey]) -> String {
    let mut sorted: Vec<&HeadKey> = Vec::with_capacity(heads.len());
    for head in heads {
        sorted.push(head);
    }
    sorted.sort();
    sorted.dedup();
    let mut text: Vec<u8> = Vec::new();
    for head in sorted {
        text.extend_from_slice(head.repo.as_bytes());
        text.push(0);
        text.extend_from_slice(head.ref_name.as_bytes());
        text.push(0);
        text.extend_from_slice(head.commit.as_bytes());
        text.push(b'\n');
    }
    digest(&text)
}

impl CursorScope {
    /// The scope of one call. `cursor`, `limit` and `verbosity` are left out of the
    /// comparison.
    pub fn new(tool: &str, arguments: &Map, heads: &[HeadKey]) -> CursorScope {
        let mut compared = Map::new();
        for (key, value) in arguments.entries() {
            if !FREE_ARGUMENTS.contains(&key.as_str()) {
                compared.insert(key.clone(), value.clone());
            }
        }
        CursorScope {
            tool: tool.to_string(),
            arguments: digest(canonical_json(&Value::Object(compared)).as_bytes()),
            heads: heads_digest(heads),
        }
    }

    /// The cursor for `position` in this scope.
    pub fn encode(&self, position: &Position) -> String {
        let mut text = String::from("{\"v\":1,\"t\":");
        exo_json::write_compact(&mut text, &Value::from(self.tool.as_str()));
        text.push_str(",\"a\":");
        exo_json::write_compact(&mut text, &Value::from(self.arguments.as_str()));
        text.push_str(",\"h\":");
        exo_json::write_compact(&mut text, &Value::from(self.heads.as_str()));
        text.push_str(",\"o\":");
        text.push_str(&position.offset.to_string());
        if let Some(state) = &position.state {
            text.push_str(",\"s\":");
            text.push_str(&canonical_json(state));
        }
        text.push('}');
        base64url_encode(text.as_bytes())
    }

    /// Reads a cursor a caller presented: `invalid_argument` on `cursor` when it is
    /// not a cursor or belongs to another call, `cursor_expired` when a head moved.
    pub fn decode(&self, cursor: &str) -> Result<Position> {
        let wire = match read_wire(cursor) {
            Some(wire) => wire,
            None => return Err(invalid("cursor", "is not a cursor this server issued")),
        };
        if wire.tool != self.tool || wire.arguments != self.arguments {
            return Err(invalid(
                "cursor",
                "belongs to another call: a cursor continues the call that returned it, with the same arguments",
            ));
        }
        if wire.heads != self.heads {
            return Err(cursor_expired(
                "an indexed head moved since this cursor was issued; make the call again without cursor",
            ));
        }
        Ok(Position {
            offset: wire.offset,
            state: wire.state,
        })
    }
}

struct Wire {
    tool: String,
    arguments: String,
    heads: String,
    offset: u64,
    state: Option<Value>,
}

fn wire_text(map: &Map, key: &str) -> Option<String> {
    match map.get(key) {
        Some(Value::String(text)) => Some(text.clone()),
        _ => None,
    }
}

fn read_wire(cursor: &str) -> Option<Wire> {
    let bytes = base64url_decode(cursor)?;
    let value = match exo_json::parse_bytes(&bytes) {
        Ok(value) => value,
        Err(_) => return None,
    };
    let map = value.as_object()?;
    // `v` and `o` are unsigned integers in the reference's reader: `1.0` is refused.
    let version = match map.get("v") {
        Some(Value::Number(n)) => {
            if n.is_f64() {
                return None;
            }
            n.as_u64()?
        }
        _ => return None,
    };
    if version > u64::from(u32::MAX) {
        return None;
    }
    let offset = match map.get("o") {
        Some(Value::Number(n)) => {
            if n.is_f64() {
                return None;
            }
            n.as_u64()?
        }
        _ => return None,
    };
    let state = match map.get("s") {
        None | Some(Value::Null) => None,
        Some(state) => Some(state.clone()),
    };
    let wire = Wire {
        tool: wire_text(map, "t")?,
        arguments: wire_text(map, "a")?,
        heads: wire_text(map, "h")?,
        offset,
        state,
    };
    if version != VERSION {
        return None;
    }
    Some(wire)
}

const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

fn sextet_char(sextet: u8) -> char {
    match ALPHABET.get(usize::from(sextet & 0x3f)) {
        Some(c) => char::from(*c),
        None => 'A',
    }
}

/// Base64 with the URL-safe alphabet and no padding (RFC 4648, section 5).
pub fn base64url_encode(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len().div_ceil(3).saturating_mul(4));
    let mut at = 0usize;
    while at < bytes.len() {
        let left = bytes.len() - at;
        let b0 = bytes[at];
        let b1 = if left > 1 { bytes[at + 1] } else { 0 };
        let b2 = if left > 2 { bytes[at + 2] } else { 0 };
        out.push(sextet_char(b0 >> 2));
        out.push(sextet_char(((b0 & 0x03) << 4) | (b1 >> 4)));
        if left > 1 {
            out.push(sextet_char(((b1 & 0x0f) << 2) | (b2 >> 6)));
        }
        if left > 2 {
            out.push(sextet_char(b2 & 0x3f));
        }
        at = at.saturating_add(3);
    }
    out
}

fn sextet_of(c: u8) -> Option<u8> {
    match c {
        b'A'..=b'Z' => Some(c - b'A'),
        b'a'..=b'z' => Some(c - b'a' + 26),
        b'0'..=b'9' => Some(c - b'0' + 52),
        b'-' => Some(62),
        b'_' => Some(63),
        _ => None,
    }
}

/// Reverses [`base64url_encode`]. `None` for a character outside the alphabet, a
/// length no encoding has, or spare bits that are not zero.
pub fn base64url_decode(text: &str) -> Option<Vec<u8>> {
    let bytes = text.as_bytes();
    if bytes.is_empty() || bytes.len() % 4 == 1 {
        return None;
    }
    let mut out = Vec::with_capacity(bytes.len() / 4 * 3 + 2);
    let mut at = 0usize;
    while at < bytes.len() {
        let left = bytes.len() - at;
        let take = if left < 4 { left } else { 4 };
        let mut sextets = [0u8; 4];
        for i in 0..take {
            sextets[i] = sextet_of(bytes[at + i])?;
        }
        out.push((sextets[0] << 2) | (sextets[1] >> 4));
        if take == 2 {
            if sextets[1] & 0x0f != 0 {
                return None;
            }
        } else if take == 3 {
            out.push((sextets[1] << 4) | (sextets[2] >> 2));
            if sextets[2] & 0x03 != 0 {
                return None;
            }
        } else {
            out.push((sextets[1] << 4) | (sextets[2] >> 2));
            out.push((sextets[2] << 6) | sextets[3]);
        }
        at += take;
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(text: &str) -> Map {
        match exo_json::parse(text) {
            Ok(Value::Object(map)) => map,
            _ => Map::new(),
        }
    }

    fn oid(hex: &str) -> Oid {
        Oid::from_hex(hex).unwrap()
    }

    #[test]
    fn base64url_round_trips_and_refuses_what_no_encoding_is() {
        for len in 0..40usize {
            let bytes: Vec<u8> = (0..len).map(|i| (i * 37 + len) as u8).collect();
            let text = base64url_encode(&bytes);
            if len == 0 {
                assert_eq!(base64url_decode(&text), None);
            } else {
                assert_eq!(base64url_decode(&text), Some(bytes));
            }
        }
        assert_eq!(base64url_decode("A"), None);
        assert_eq!(base64url_decode("AB"), None, "spare bits");
        assert_eq!(base64url_decode("AA=="), None);
        assert_eq!(base64url_decode("A+"), None);
    }

    #[test]
    fn the_reference_reads_this_cursor_the_same() {
        // Issued by the reference binary for
        // history {"op":"log","repo":["example.test/acme/tiny"],"limit":2}.
        let reference = "eyJ2IjoxLCJ0IjoiaGlzdG9yeSIsImEiOiI3YWNlM2FlNWZiZjUxNWI3IiwiaCI6IjllNmNkOWE4YjlkYWEyM2UiLCJvIjoyLCJzIjp7ImMiOiJhYTlmOTJmNGJiMzBlMjBhNDM5OTY1OTE3NjZmNTY0MTViNTMxZTI0IiwiayI6ImFmdGVyIiwiciI6ImV4YW1wbGUudGVzdC9hY21lL3RpbnkifX0";
        let validated = args(
            r#"{"limit":2,"mode":"literal","op":"log","repo":["example.test/acme/tiny"],"verbosity":"concise"}"#,
        );
        let heads = [HeadKey::new(
            "example.test/acme/tiny",
            "refs/heads/main",
            oid("a70eb0895e30dc63b738ec01d29e48dbf32fcd96"),
        )];
        let scope = CursorScope::new("history", &validated, &heads);
        let position = scope.decode(reference).unwrap();
        assert_eq!(position.offset, 2);
        assert_eq!(scope.encode(&position), reference);
    }

    #[test]
    fn a_cursor_is_checked_against_tool_arguments_and_heads() {
        let a = args(r#"{"query":"x","limit":5}"#);
        let head = HeadKey::new(
            "r",
            "refs/heads/main",
            oid("a70eb0895e30dc63b738ec01d29e48dbf32fcd96"),
        );
        let scope = CursorScope::new("search", &a, std::slice::from_ref(&head));
        let cursor = scope.encode(&Position::at(7));
        assert_eq!(scope.decode(&cursor).unwrap().offset, 7);
        // limit, verbosity and cursor are free.
        let b = args(r#"{"query":"x","limit":9,"verbosity":"detailed","cursor":"zz"}"#);
        assert!(
            CursorScope::new("search", &b, std::slice::from_ref(&head))
                .decode(&cursor)
                .is_ok()
        );
        let other = CursorScope::new(
            "search",
            &args(r#"{"query":"y"}"#),
            std::slice::from_ref(&head),
        );
        assert_eq!(other.decode(&cursor).unwrap_err().field(), Some("cursor"));
        let tool = CursorScope::new("symbol", &a, &[head]);
        assert_eq!(tool.decode(&cursor).unwrap_err().code, "invalid_argument");
        let moved = HeadKey::new(
            "r",
            "refs/heads/main",
            oid("4ad93fc553d17484346a7de9236846e4933aeb83"),
        );
        assert_eq!(
            CursorScope::new("search", &a, &[moved])
                .decode(&cursor)
                .unwrap_err()
                .code,
            "cursor_expired"
        );
        for bad in ["", "!!!", "e30", "bm90IGpzb24"] {
            let e = scope.decode(bad).unwrap_err();
            assert_eq!(
                e.message, "cursor: is not a cursor this server issued",
                "{bad}"
            );
        }
    }
}
