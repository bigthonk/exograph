//! Ref files and `packed-refs`, parsed; and which names a short ref name may mean.

use crate::error::{Result, corrupt};
use crate::id::Oid;

/// What a ref file holds.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum RefValue {
    /// An object id.
    Direct(Oid),
    /// `ref: <name>`: another ref.
    Symbolic(String),
}

/// One line of `packed-refs`, with the `^` line under it when there is one.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PackedRef {
    pub name: String,
    pub oid: Oid,
    /// For an annotated tag: the object it leads to, as git wrote it down.
    pub peeled: Option<Oid>,
}

fn trim_end(mut s: &[u8]) -> &[u8] {
    while let Some((last, rest)) = s.split_last() {
        if last.is_ascii_whitespace() {
            s = rest;
        } else {
            break;
        }
    }
    s
}

fn trim_start(mut s: &[u8]) -> &[u8] {
    while let Some((first, rest)) = s.split_first() {
        if first.is_ascii_whitespace() {
            s = rest;
        } else {
            break;
        }
    }
    s
}

/// The id at the start of `line`: 40 or 64 hex digits, then the end or whitespace.
fn leading_oid(line: &[u8]) -> Option<(Oid, &[u8])> {
    let mut n = 0;
    while n < line.len() && line[n].is_ascii_hexdigit() {
        n += 1;
    }
    let id = Oid::from_hex_bytes(line.get(..n)?)?;
    let rest = line.get(n..)?;
    match rest.first() {
        None => Some((id, rest)),
        Some(b) => {
            if b.is_ascii_whitespace() {
                Some((id, rest))
            } else {
                None
            }
        }
    }
}

/// Parses a loose ref file: `ref: <name>`, or an id followed by nothing or by
/// whitespace and anything (`FETCH_HEAD` has text after its id).
pub fn parse_ref_file(data: &[u8]) -> Result<RefValue> {
    if let Some(rest) = data.strip_prefix(b"ref:") {
        let line = match rest.iter().position(|b| *b == b'\n') {
            Some(nl) => rest.get(..nl).unwrap_or(&[]),
            None => rest,
        };
        let name = trim_end(trim_start(line));
        if let Ok(name) = std::str::from_utf8(name) {
            if !name.is_empty() {
                return Ok(RefValue::Symbolic(name.to_string()));
            }
        }
        return Err(corrupt("ref: a symbolic ref without a name"));
    }
    match leading_oid(data) {
        Some((id, _)) => Ok(RefValue::Direct(id)),
        None => Err(corrupt("ref: neither `ref: <name>` nor an object id")),
    }
}

/// Parses `packed-refs`: `<id> <name>` lines, `^<id>` lines that give the line above
/// its peeled object, and `#` comments. Entries whose name is not UTF-8 are left out.
pub fn parse_packed_refs(data: &[u8]) -> Result<Vec<PackedRef>> {
    let mut refs: Vec<PackedRef> = Vec::new();
    // Whether the last entry line was kept, so that a `^` line has an owner.
    let mut last_kept = false;
    let mut pos = 0usize;
    while pos < data.len() {
        let end = match data
            .get(pos..)
            .and_then(|rest| rest.iter().position(|b| *b == b'\n'))
        {
            Some(nl) => pos + nl,
            None => data.len(),
        };
        let line = trim_end(data.get(pos..end).unwrap_or(&[]));
        pos = end + 1;
        let Some(first) = line.first() else {
            continue;
        };
        if *first == b'#' {
            continue;
        }
        if *first == b'^' {
            let Some(id) = Oid::from_hex_bytes(line.get(1..).unwrap_or(&[])) else {
                return Err(corrupt("packed-refs: bad peeled id"));
            };
            if last_kept {
                if let Some(last) = refs.last_mut() {
                    last.peeled = Some(id);
                }
            }
            continue;
        }
        let Some((oid, rest)) = leading_oid(line) else {
            return Err(corrupt("packed-refs: a line without an id"));
        };
        let name = trim_start(rest);
        match std::str::from_utf8(name) {
            Ok(name) => {
                if name.is_empty() {
                    return Err(corrupt("packed-refs: a line without a name"));
                }
                refs.push(PackedRef {
                    name: name.to_string(),
                    oid,
                    peeled: None,
                });
                last_kept = true;
            }
            Err(_) => last_kept = false,
        }
    }
    Ok(refs)
}

/// True for a name that is safe to look up as a file under the git directory and that
/// git would take for a ref: `/`-separated parts, none empty, none starting with `.`
/// or ending in `.lock`, no `..`, no `@{`, no control character, space or any of
/// `~^:?*[\`, and not ending in `/` or `.`.
pub fn is_safe_ref_name(name: &str) -> bool {
    let bytes = name.as_bytes();
    if bytes.is_empty() || bytes.len() > 4096 {
        return false;
    }
    let mut previous: u8 = b'/';
    for b in bytes {
        let b = *b;
        if b < 0x20 || b == 0x7f {
            return false;
        }
        if matches!(b, b' ' | b'~' | b'^' | b':' | b'?' | b'*' | b'[' | b'\\') {
            return false;
        }
        // An empty part, or a part that starts with a dot (which covers `.` and `..`).
        if previous == b'/' && (b == b'/' || b == b'.') {
            return false;
        }
        if previous == b'.' && b == b'.' {
            return false;
        }
        if previous == b'@' && b == b'{' {
            return false;
        }
        previous = b;
    }
    if previous == b'/' || previous == b'.' {
        return false;
    }
    for part in name.split('/') {
        if part.ends_with(".lock") {
            return false;
        }
    }
    true
}

/// True for a name such as `HEAD` or `FETCH_HEAD`: capitals, digits, `_` and `-` only.
/// git takes only such names for refs directly under the git directory, which keeps
/// `config` and the like from being read as refs.
fn is_root_ref_name(name: &str) -> bool {
    !name.is_empty()
        && name
            .bytes()
            .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_' || b == b'-')
}

/// The full names a short name may mean, in git's order: the name itself (when it is
/// under `refs/` or a root name such as `HEAD`), `refs/<name>`, `refs/tags/<name>`,
/// `refs/heads/<name>`, `refs/remotes/<name>`, `refs/remotes/<name>/HEAD`.
pub fn ref_candidates(name: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    if !is_safe_ref_name(name) {
        return out;
    }
    if name.starts_with("refs/") || is_root_ref_name(name) {
        out.push(name.to_string());
    }
    out.push(format!("refs/{name}"));
    out.push(format!("refs/tags/{name}"));
    out.push(format!("refs/heads/{name}"));
    out.push(format!("refs/remotes/{name}"));
    out.push(format!("refs/remotes/{name}/HEAD"));
    out
}
