//! The text of a credential file (contract 7.4): one JSON object,
//!
//! ```json
//! {"v":1,"id":"3f9a0c1d2b4e","chain":"person:alice > agent:alice-assistant",
//!  "created":"2026-12-03T10:00:00Z","expires":"2026-12-04T10:00:00Z",
//!  "parent":"0a1b2c3d4e5f","revoked":"2026-12-03T11:00:00Z",
//!  "token_sha256":"<64 hex digits>"}
//! ```
//!
//! written in that key order with `expires`, `parent` and `revoked` left out when they
//! have no value. Reading takes exactly the JSON this shape needs: one object whose
//! values are strings, `null` (for the three optional keys) or, for `v`, an unsigned
//! integer. An unknown key, a key given twice and anything after the object are
//! refused, as the reference's `serde` shape (`deny_unknown_fields`) refuses them.

use exo_hash::{hex_decode_array, hex_encode, hex_val};

use crate::credential::Credential;
use crate::identity::Chain;
use crate::time::{format_rfc3339, parse_rfc3339};
use crate::token::is_id;

fn push_json_string(out: &mut String, text: &str) {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    out.push('"');
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c => {
                let n = c as usize;
                if n < 0x20 {
                    out.push_str("\\u00");
                    out.push(HEX[n >> 4] as char);
                    out.push(HEX[n & 15] as char);
                } else {
                    out.push(c);
                }
            }
        }
    }
    out.push('"');
}

fn push_field(out: &mut String, key: &str, value: &str) {
    out.push_str(",\"");
    out.push_str(key);
    out.push_str("\":");
    push_json_string(out, value);
}

/// The file's text for `credential`, without the final line feed. Byte for byte what
/// the reference writes.
pub fn to_json(credential: &Credential) -> String {
    let mut out = String::with_capacity(256);
    out.push_str("{\"v\":1");
    push_field(&mut out, "id", &credential.id);
    push_field(&mut out, "chain", &credential.chain.to_string());
    push_field(&mut out, "created", &format_rfc3339(credential.created));
    if let Some(at) = credential.expires {
        push_field(&mut out, "expires", &format_rfc3339(at));
    }
    if let Some(parent) = &credential.parent {
        push_field(&mut out, "parent", parent);
    }
    if let Some(at) = credential.revoked {
        push_field(&mut out, "revoked", &format_rfc3339(at));
    }
    push_field(
        &mut out,
        "token_sha256",
        &hex_encode(&credential.token_sha256),
    );
    out.push('}');
    out
}

struct Reader<'a> {
    bytes: &'a [u8],
    at: usize,
}

type Parsed<T> = std::result::Result<T, &'static str>;

impl Reader<'_> {
    fn peek(&self) -> Option<u8> {
        if self.at < self.bytes.len() {
            Some(self.bytes[self.at])
        } else {
            None
        }
    }

    fn skip_space(&mut self) {
        while let Some(b' ' | b'\t' | b'\n' | b'\r') = self.peek() {
            self.at += 1;
        }
    }

    /// Takes `byte` if it is next.
    fn eat(&mut self, byte: u8) -> bool {
        if self.peek() == Some(byte) {
            self.at += 1;
            true
        } else {
            false
        }
    }

    /// Takes `null` if it is next.
    fn eat_null(&mut self) -> bool {
        let word = b"null";
        let end = self.at + word.len();
        if end > self.bytes.len() {
            return false;
        }
        for i in 0..word.len() {
            if self.bytes[self.at + i] != word[i] {
                return false;
            }
        }
        self.at = end;
        true
    }

    /// Four hex digits, of either case.
    fn hex4(&mut self) -> Parsed<u32> {
        let mut n: u32 = 0;
        for _ in 0..4 {
            let digit = match self.peek() {
                Some(c) => hex_val(c.to_ascii_lowercase()),
                None => None,
            };
            match digit {
                Some(d) => n = n * 16 + d as u32,
                None => return Err("a \\u escape needs four hex digits"),
            }
            self.at += 1;
        }
        Ok(n)
    }

    /// The code point of a `\u` escape, after the `u`: one unit, or a surrogate pair.
    fn escaped_code_point(&mut self) -> Parsed<u32> {
        let unit = self.hex4()?;
        if is_low_surrogate(unit) {
            return Err("a lone low surrogate in a string");
        }
        if !(0xD800..0xDC00).contains(&unit) {
            return Ok(unit);
        }
        if !(self.eat(b'\\') && self.eat(b'u')) {
            return Err("a lone high surrogate in a string");
        }
        let low = self.hex4()?;
        if !is_low_surrogate(low) {
            return Err("a lone high surrogate in a string");
        }
        Ok(0x10000 + ((unit - 0xD800) << 10) + (low - 0xDC00))
    }

    /// A JSON string. The text is valid UTF-8 already, so bytes outside escapes are
    /// copied as they are.
    fn string(&mut self) -> Parsed<String> {
        if !self.eat(b'"') {
            return Err("expected a string");
        }
        let mut out: Vec<u8> = Vec::new();
        loop {
            let c = match self.peek() {
                Some(c) => c,
                None => return Err("a string does not end"),
            };
            self.at += 1;
            match c {
                b'"' => break,
                b'\\' => {
                    let e = match self.peek() {
                        Some(e) => e,
                        None => return Err("a string does not end"),
                    };
                    self.at += 1;
                    match e {
                        b'"' => out.push(b'"'),
                        b'\\' => out.push(b'\\'),
                        b'/' => out.push(b'/'),
                        b'b' => out.push(8),
                        b'f' => out.push(12),
                        b'n' => out.push(b'\n'),
                        b'r' => out.push(b'\r'),
                        b't' => out.push(b'\t'),
                        b'u' => push_utf8(&mut out, self.escaped_code_point()?),
                        _ => return Err("an unknown escape in a string"),
                    }
                }
                0..=0x1f => return Err("a control character in a string"),
                c => out.push(c),
            }
        }
        match String::from_utf8(out) {
            Ok(text) => Ok(text),
            Err(_) => Err("a string is not UTF-8"),
        }
    }

    /// An unsigned integer that fits a `u32`, written as JSON writes one.
    fn uint(&mut self) -> Parsed<u32> {
        let start = self.at;
        let mut n: u32 = 0;
        while let Some(c) = self.peek() {
            if !c.is_ascii_digit() {
                break;
            }
            let digit = (c - b'0') as u32;
            n = match n.checked_mul(10) {
                Some(tens) => match tens.checked_add(digit) {
                    Some(sum) => sum,
                    None => return Err("a number is too large"),
                },
                None => return Err("a number is too large"),
            };
            self.at += 1;
        }
        let digits = self.at - start;
        if digits == 0 {
            return Err("expected an unsigned integer");
        }
        if digits > 1 && self.bytes[start] == b'0' {
            return Err("a number starts with 0");
        }
        if let Some(b'.' | b'e' | b'E') = self.peek() {
            return Err("expected an unsigned integer");
        }
        Ok(n)
    }
}

fn is_low_surrogate(unit: u32) -> bool {
    (0xDC00..0xE000).contains(&unit)
}

/// Appends the UTF-8 of `code`, a scalar value (never a surrogate, at most 0x10FFFF).
fn push_utf8(out: &mut Vec<u8>, code: u32) {
    if code < 0x80 {
        out.push(code as u8);
    } else if code < 0x800 {
        out.push(0xC0 | (code >> 6) as u8);
        out.push(0x80 | (code & 0x3F) as u8);
    } else if code < 0x10000 {
        out.push(0xE0 | (code >> 12) as u8);
        out.push(0x80 | ((code >> 6) & 0x3F) as u8);
        out.push(0x80 | (code & 0x3F) as u8);
    } else {
        out.push(0xF0 | ((code >> 18) & 0x07) as u8);
        out.push(0x80 | ((code >> 12) & 0x3F) as u8);
        out.push(0x80 | ((code >> 6) & 0x3F) as u8);
        out.push(0x80 | (code & 0x3F) as u8);
    }
}

/// The file's fields as written, before they are checked.
#[derive(Default)]
struct Fields {
    v: Option<u32>,
    id: Option<String>,
    chain: Option<String>,
    created: Option<String>,
    expires: Option<Option<String>>,
    parent: Option<Option<String>>,
    revoked: Option<Option<String>>,
    token_sha256: Option<String>,
}

fn set<T>(slot: &mut Option<T>, value: T) -> Parsed<()> {
    if slot.is_some() {
        return Err("a key is given twice");
    }
    *slot = Some(value);
    Ok(())
}

fn optional_string(reader: &mut Reader<'_>) -> Parsed<Option<String>> {
    if reader.eat_null() {
        Ok(None)
    } else {
        Ok(Some(reader.string()?))
    }
}

fn read_fields(text: &str) -> Parsed<Fields> {
    let mut r = Reader {
        bytes: text.as_bytes(),
        at: 0,
    };
    let mut fields = Fields::default();
    r.skip_space();
    if !r.eat(b'{') {
        return Err("expected an object");
    }
    r.skip_space();
    if !r.eat(b'}') {
        loop {
            r.skip_space();
            let key = r.string()?;
            r.skip_space();
            if !r.eat(b':') {
                return Err("expected ':' after a key");
            }
            r.skip_space();
            match key.as_str() {
                "v" => set(&mut fields.v, r.uint()?)?,
                "id" => set(&mut fields.id, r.string()?)?,
                "chain" => set(&mut fields.chain, r.string()?)?,
                "created" => set(&mut fields.created, r.string()?)?,
                "expires" => set(&mut fields.expires, optional_string(&mut r)?)?,
                "parent" => set(&mut fields.parent, optional_string(&mut r)?)?,
                "revoked" => set(&mut fields.revoked, optional_string(&mut r)?)?,
                "token_sha256" => set(&mut fields.token_sha256, r.string()?)?,
                _ => return Err("an unknown key"),
            }
            r.skip_space();
            if r.eat(b',') {
                continue;
            }
            if r.eat(b'}') {
                break;
            }
            return Err("expected ',' or '}'");
        }
    }
    r.skip_space();
    if r.at != r.bytes.len() {
        return Err("text after the object");
    }
    Ok(fields)
}

fn optional_time(field: Option<Option<String>>) -> Parsed<Option<i64>> {
    match field {
        Some(Some(text)) => match parse_rfc3339(&text) {
            Some(at) => Ok(Some(at)),
            None => Err("a time is not an RFC 3339 time"),
        },
        _ => Ok(None),
    }
}

/// The credential a file's text holds, or why it is not one.
pub fn from_json(text: &str) -> Parsed<Credential> {
    let fields = read_fields(text)?;
    let (v, id, chain, created, token_sha256) = match (
        fields.v,
        fields.id,
        fields.chain,
        fields.created,
        fields.token_sha256,
    ) {
        (Some(v), Some(id), Some(chain), Some(created), Some(hash)) => {
            (v, id, chain, created, hash)
        }
        _ => return Err("a key is missing"),
    };
    let token_sha256: [u8; 32] = match hex_decode_array(&token_sha256) {
        Some(hash) => hash,
        None => return Err("token_sha256 is not 64 lowercase hex digits"),
    };
    if v != 1 {
        return Err("v is not 1");
    }
    if !is_id(&id) {
        return Err("id is not twelve lowercase hex digits");
    }
    let parent = match fields.parent {
        Some(Some(parent)) => {
            if !is_id(&parent) {
                return Err("parent is not twelve lowercase hex digits");
            }
            Some(parent)
        }
        _ => None,
    };
    let chain = match Chain::parse(&chain) {
        Ok(chain) => chain,
        Err(_) => return Err("chain is not a chain"),
    };
    let created = match parse_rfc3339(&created) {
        Some(at) => at,
        None => return Err("a time is not an RFC 3339 time"),
    };
    Ok(Credential {
        id,
        chain,
        created,
        expires: optional_time(fields.expires)?,
        revoked: optional_time(fields.revoked)?,
        parent,
        token_sha256,
    })
}
