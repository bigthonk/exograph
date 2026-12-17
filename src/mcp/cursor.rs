//! The opaque `cursor` of a paged tool (contract 3: "page it with `limit` and an opaque
//! `cursor` that expires when an indexed head moves").
//!
//! A cursor is issued for one call: one tool, one set of arguments, and the indexed
//! heads the page was computed against. It carries a position and three short digests.
//! Presenting it again is checked against the same three things as they are now:
//!
//! | What differs | Answer |
//! |---|---|
//! | the text is not a cursor of this server | `invalid_argument` on `cursor` |
//! | the tool, or an argument other than `cursor`, `limit` and `verbosity` | `invalid_argument` on `cursor` |
//! | an indexed head | `cursor_expired` |
//!
//! The heads are held as a digest and not as a list, so a cursor stays short however
//! many repositories a call fans out over. A tool builds a [`CursorScope`] from its own
//! arguments and the heads it reads, decodes the incoming cursor with it, and encodes the
//! next one with the same scope:
//!
//! ```ignore
//! let scope = CursorScope::new(call.tool.name(), call.args, &heads);
//! let start = match call.cursor() {
//!     Some(text) => scope.decode(text)?.offset as usize,
//!     None => 0,
//! };
//! let (items, more) = support::page(all, start, call.limit());
//! let cursor = more.then(|| scope.encode(&Position::at((start + items.len()) as u64)));
//! ```

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use super::support::canonical_json;
use crate::error::{Error, Result};
use crate::util::{Oid, sha256_hex};

/// The version of the cursor format. A cursor of another version is not a cursor.
const VERSION: u32 = 1;

/// Arguments a caller may change between pages without starting a new call.
const FREE_ARGUMENTS: [&str; 3] = ["cursor", "limit", "verbosity"];

/// One indexed head a page was computed against.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct HeadKey {
    pub repo: String,
    /// Full ref name, such as `refs/heads/main`.
    pub ref_name: String,
    pub commit: Oid,
}

impl HeadKey {
    pub fn new(repo: impl Into<String>, ref_name: impl Into<String>, commit: Oid) -> HeadKey {
        HeadKey {
            repo: repo.into(),
            ref_name: ref_name.into(),
            commit,
        }
    }
}

/// Where the next page starts.
#[derive(Clone, Debug, PartialEq)]
pub struct Position {
    /// Number of items already served.
    pub offset: u64,
    /// Whatever else the tool needs to continue, such as the sort key of the last item.
    /// It travels inside the cursor and comes back unchanged.
    pub state: Option<Value>,
}

impl Position {
    /// A position that is only an offset.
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

/// The cursor as it travels, before encoding.
#[derive(Serialize, Deserialize)]
struct Wire {
    v: u32,
    t: String,
    a: String,
    h: String,
    o: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    s: Option<Value>,
}

impl CursorScope {
    /// The scope of one call. `arguments` are the call's validated arguments; `cursor`,
    /// `limit` and `verbosity` are left out of the comparison. `heads` are the indexed
    /// heads the call reads, in any order.
    pub fn new(tool: &str, arguments: &Map<String, Value>, heads: &[HeadKey]) -> CursorScope {
        let compared: Map<String, Value> = arguments
            .iter()
            .filter(|(key, _)| !FREE_ARGUMENTS.contains(&key.as_str()))
            .map(|(key, value)| (key.clone(), value.clone()))
            .collect();
        CursorScope {
            tool: tool.to_string(),
            arguments: digest(canonical_json(&Value::Object(compared)).as_bytes()),
            heads: heads_digest(heads),
        }
    }

    /// The cursor for `position` in this scope.
    pub fn encode(&self, position: &Position) -> String {
        let wire = Wire {
            v: VERSION,
            t: self.tool.clone(),
            a: self.arguments.clone(),
            h: self.heads.clone(),
            o: position.offset,
            s: position.state.clone(),
        };
        // A struct of strings, integers and a JSON value always serialises.
        let json = serde_json::to_vec(&wire).unwrap_or_default();
        base64url_encode(&json)
    }

    /// Reads a cursor a caller presented. See the table at the top of this file for the
    /// three ways it can fail.
    pub fn decode(&self, cursor: &str) -> Result<Position> {
        let unreadable = || Error::invalid("cursor", "is not a cursor this server issued");
        let bytes = base64url_decode(cursor).ok_or_else(unreadable)?;
        let wire: Wire = serde_json::from_slice(&bytes).map_err(|_| unreadable())?;
        if wire.v != VERSION {
            return Err(unreadable());
        }
        if wire.t != self.tool || wire.a != self.arguments {
            return Err(Error::invalid(
                "cursor",
                "belongs to another call: a cursor continues the call that returned it, with the same arguments",
            ));
        }
        if wire.h != self.heads {
            return Err(Error::CursorExpired(
                "an indexed head moved since this cursor was issued; make the call again without cursor".into(),
            ));
        }
        Ok(Position {
            offset: wire.o,
            state: wire.s,
        })
    }
}

fn digest(bytes: &[u8]) -> String {
    sha256_hex(bytes)[..16].to_string()
}

/// A digest of a set of indexed heads, the same for any order of `heads`.
pub fn heads_digest(heads: &[HeadKey]) -> String {
    let mut sorted: Vec<&HeadKey> = heads.iter().collect();
    sorted.sort();
    sorted.dedup();
    let mut text = Vec::new();
    for head in sorted {
        // A NUL cannot occur in a repository id or a ref name, so the fields cannot run
        // into each other.
        text.extend_from_slice(head.repo.as_bytes());
        text.push(0);
        text.extend_from_slice(head.ref_name.as_bytes());
        text.push(0);
        text.extend_from_slice(head.commit.as_bytes());
        text.push(b'\n');
    }
    digest(&text)
}

const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

/// Base64 with the URL-safe alphabet and no padding (RFC 4648, section 5).
fn base64url_encode(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let b = [
            chunk[0],
            chunk.get(1).copied().unwrap_or(0),
            chunk.get(2).copied().unwrap_or(0),
        ];
        let sextets = [
            b[0] >> 2,
            ((b[0] & 0x03) << 4) | (b[1] >> 4),
            ((b[1] & 0x0f) << 2) | (b[2] >> 6),
            b[2] & 0x3f,
        ];
        for sextet in sextets.iter().take(chunk.len() + 1) {
            out.push(ALPHABET[*sextet as usize] as char);
        }
    }
    out
}

/// Reverses [`base64url_encode`]. `None` for a character outside the alphabet, a length
/// no encoding has, or spare bits that are not zero.
fn base64url_decode(text: &str) -> Option<Vec<u8>> {
    let value = |c: u8| -> Option<u8> {
        match c {
            b'A'..=b'Z' => Some(c - b'A'),
            b'a'..=b'z' => Some(c - b'a' + 26),
            b'0'..=b'9' => Some(c - b'0' + 52),
            b'-' => Some(62),
            b'_' => Some(63),
            _ => None,
        }
    };
    let bytes = text.as_bytes();
    if bytes.is_empty() || bytes.len() % 4 == 1 {
        return None;
    }
    let mut out = Vec::with_capacity(bytes.len() / 4 * 3 + 2);
    for chunk in bytes.chunks(4) {
        let mut sextets = [0u8; 4];
        for (i, c) in chunk.iter().enumerate() {
            sextets[i] = value(*c)?;
        }
        out.push((sextets[0] << 2) | (sextets[1] >> 4));
        match chunk.len() {
            2 => {
                if sextets[1] & 0x0f != 0 {
                    return None;
                }
            }
            3 => {
                out.push((sextets[1] << 4) | (sextets[2] >> 2));
                if sextets[2] & 0x03 != 0 {
                    return None;
                }
            }
            _ => {
                out.push((sextets[1] << 4) | (sextets[2] >> 2));
                out.push((sextets[2] << 6) | sextets[3]);
            }
        }
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn oid(byte: u8) -> Oid {
        Oid::from_bytes(&[byte; 20]).unwrap()
    }

    fn heads() -> Vec<HeadKey> {
        vec![
            HeadKey::new("github.com/acme/payments", "refs/heads/main", oid(1)),
            HeadKey::new("github.com/acme/web", "refs/heads/main", oid(2)),
        ]
    }

    fn args(value: Value) -> Map<String, Value> {
        value.as_object().unwrap().clone()
    }

    #[test]
    fn base64url_round_trips() {
        // RFC 4648 test vectors, without padding.
        for (plain, encoded) in [
            ("f", "Zg"),
            ("fo", "Zm8"),
            ("foo", "Zm9v"),
            ("foob", "Zm9vYg"),
            ("fooba", "Zm9vYmE"),
            ("foobar", "Zm9vYmFy"),
        ] {
            assert_eq!(base64url_encode(plain.as_bytes()), encoded);
            assert_eq!(base64url_decode(encoded).unwrap(), plain.as_bytes());
        }
        assert_eq!(base64url_encode(&[0xfb, 0xff]), "-_8");
        assert_eq!(base64url_decode("-_8").unwrap(), [0xfb, 0xff]);
        for length in 0..70usize {
            let bytes: Vec<u8> = (0..length).map(|i| (i * 37 % 256) as u8).collect();
            let text = base64url_encode(&bytes);
            assert!(text.bytes().all(|c| ALPHABET.contains(&c)));
            if length > 0 {
                assert_eq!(base64url_decode(&text).unwrap(), bytes, "length {length}");
            }
        }
        for bad in [
            "", "Z", "Zm9vY", "Zm+v", "Zm/v", "Zm9v=", "Zh", "Zm9", "Z g",
        ] {
            assert_eq!(base64url_decode(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn a_cursor_continues_the_call_it_came_from() {
        let a = args(json!({"query": "price", "limit": 20, "verbosity": "concise"}));
        let scope = CursorScope::new("search", &a, &heads());
        let cursor = scope.encode(&Position::at(20));
        assert!(cursor.len() < 200, "a cursor stays short: {}", cursor.len());
        assert!(cursor.bytes().all(|c| ALPHABET.contains(&c)));
        assert_eq!(scope.decode(&cursor).unwrap(), Position::at(20));

        // The same call again: the cursor itself, another limit and another verbosity
        // do not make it a different call, and neither does the order of keys or heads.
        let again =
            args(json!({"verbosity": "detailed", "limit": 5, "cursor": cursor, "query": "price"}));
        let mut reversed = heads();
        reversed.reverse();
        let same = CursorScope::new("search", &again, &reversed);
        assert_eq!(same, scope);
        assert_eq!(same.decode(&cursor).unwrap().offset, 20);

        // State comes back as it went in.
        let with_state = Position {
            offset: 40,
            state: Some(json!({"after": ["github.com/acme/web", "src/a.rs", 12], "score": 1.5})),
        };
        assert_eq!(
            scope.decode(&scope.encode(&with_state)).unwrap(),
            with_state
        );
        assert_eq!(
            scope
                .decode(&scope.encode(&Position::at(u64::MAX)))
                .unwrap()
                .offset,
            u64::MAX
        );
    }

    #[test]
    fn a_moved_head_expires_the_cursor() {
        let a = args(json!({"query": "price"}));
        let cursor = CursorScope::new("search", &a, &heads()).encode(&Position::at(20));

        let mut moved = heads();
        moved[1].commit = oid(9);
        let err = CursorScope::new("search", &a, &moved)
            .decode(&cursor)
            .unwrap_err();
        assert_eq!(err.code(), "cursor_expired");
        assert_eq!(err.to_json()["error"]["code"], "cursor_expired");

        // A repository that gained or lost a tracked ref moved too.
        let mut more = heads();
        more.push(HeadKey::new(
            "github.com/acme/web",
            "refs/heads/release",
            oid(3),
        ));
        assert_eq!(
            CursorScope::new("search", &a, &more)
                .decode(&cursor)
                .unwrap_err()
                .code(),
            "cursor_expired"
        );
        assert_eq!(
            CursorScope::new("search", &a, &heads()[..1])
                .decode(&cursor)
                .unwrap_err()
                .code(),
            "cursor_expired"
        );
        // A call that reads no head at all pages too.
        let none = CursorScope::new("links", &a, &[]);
        assert_eq!(
            none.decode(&none.encode(&Position::at(3))).unwrap().offset,
            3
        );
    }

    #[test]
    fn a_cursor_of_another_call_is_refused() {
        let a = args(json!({"query": "price"}));
        let scope = CursorScope::new("search", &a, &heads());
        let cursor = scope.encode(&Position::at(20));
        let field = |e: Error| {
            assert_eq!(e.code(), "invalid_argument", "{e}");
            e.to_json()["error"]["field"].as_str().unwrap().to_string()
        };
        let other_args = args(json!({"query": "cost"}));
        assert_eq!(
            field(
                CursorScope::new("search", &other_args, &heads())
                    .decode(&cursor)
                    .unwrap_err()
            ),
            "cursor"
        );
        let more_args = args(json!({"query": "price", "path": "src"}));
        assert_eq!(
            field(
                CursorScope::new("search", &more_args, &heads())
                    .decode(&cursor)
                    .unwrap_err()
            ),
            "cursor"
        );
        assert_eq!(
            field(
                CursorScope::new("history", &a, &heads())
                    .decode(&cursor)
                    .unwrap_err()
            ),
            "cursor"
        );
        // Both differ: the call is named, because a new cursor would not help.
        let mut moved = heads();
        moved[0].commit = oid(7);
        assert_eq!(
            field(
                CursorScope::new("search", &other_args, &moved)
                    .decode(&cursor)
                    .unwrap_err()
            ),
            "cursor"
        );
    }

    #[test]
    fn text_that_is_not_a_cursor_is_refused() {
        let scope = CursorScope::new("search", &Map::new(), &[]);
        let wrong_version = base64url_encode(br#"{"v":2,"t":"search","a":"x","h":"y","o":0}"#);
        let not_an_object = base64url_encode(b"[1,2,3]");
        let missing = base64url_encode(br#"{"v":1,"t":"search"}"#);
        let negative = base64url_encode(br#"{"v":1,"t":"search","a":"x","h":"y","o":-1}"#);
        for text in [
            "",
            "next",
            "20",
            "not base64 at all!",
            "Zm9v",
            &wrong_version,
            &not_an_object,
            &missing,
            &negative,
            "\u{1f600}",
        ] {
            let e = scope.decode(text).unwrap_err();
            assert_eq!(e.code(), "invalid_argument", "{text:?}");
            assert_eq!(e.to_json()["error"]["field"], "cursor", "{text:?}");
        }
    }

    #[test]
    fn head_digests_ignore_order_and_tell_heads_apart() {
        let a = heads();
        let mut b = heads();
        b.reverse();
        assert_eq!(heads_digest(&a), heads_digest(&b));
        assert_eq!(heads_digest(&a).len(), 16);
        let mut renamed = heads();
        renamed[0].ref_name = "refs/heads/trunk".into();
        assert_ne!(heads_digest(&a), heads_digest(&renamed));
        // Fields cannot run into each other.
        let joined = [HeadKey::new("a", "bc", oid(1))];
        let split = [HeadKey::new("ab", "c", oid(1))];
        assert_ne!(heads_digest(&joined), heads_digest(&split));
        assert_ne!(heads_digest(&[]), heads_digest(&a));
    }
}
