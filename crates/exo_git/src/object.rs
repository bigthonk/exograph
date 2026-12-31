//! Commits, trees and tags, parsed from the bytes of an object.

use crate::error::{Result, corrupt};
use crate::id::{HashKind, Kind, Oid};

/// The mode of a directory entry in a tree (040000).
pub const MODE_TREE: u32 = 0o040000;
/// The mode of a symbolic link (0120000); its blob holds the target.
pub const MODE_SYMLINK: u32 = 0o120000;
/// The mode of a submodule (0160000); its id names a commit of another repository.
pub const MODE_GITLINK: u32 = 0o160000;
/// The bits of a mode that say what kind of entry it is.
pub(crate) const MODE_TYPE_MASK: u32 = 0o170000;

/// Who and when, from an `author`, `committer` or `tagger` header.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Signature {
    /// Trimmed of ASCII whitespace, as written otherwise.
    pub name: Vec<u8>,
    pub email: Vec<u8>,
    /// Unix seconds; 0 when the header's time cannot be read.
    pub time: i64,
    /// The zone as minutes east of UTC: `-0730` is -450. 0 when it cannot be read.
    pub tz_minutes: i32,
}

/// A commit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Commit {
    pub tree: Oid,
    /// First parent first.
    pub parents: Vec<Oid>,
    /// The `author` header's value, unparsed; see [`parse_signature`].
    pub author: Vec<u8>,
    pub committer: Vec<u8>,
    /// The `encoding` header, when there is one. The message is in that encoding.
    pub encoding: Option<Vec<u8>>,
    /// Every other header (`gpgsig`, `mergetag`, ...), with continuation lines joined
    /// by a newline.
    pub extra: Vec<(Vec<u8>, Vec<u8>)>,
    /// Everything after the blank line that ends the headers.
    pub message: Vec<u8>,
}

impl Commit {
    pub fn author(&self) -> Option<Signature> {
        parse_signature(&self.author)
    }

    pub fn committer(&self) -> Option<Signature> {
        parse_signature(&self.committer)
    }

    /// The committer's time, or 0: what commit walks order by.
    pub fn time(&self) -> i64 {
        match self.committer() {
            Some(s) => s.time,
            None => 0,
        }
    }
}

/// An annotated tag.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Tag {
    pub target: Oid,
    pub target_kind: Kind,
    pub name: Vec<u8>,
    /// The `tagger` header's value; very old tags have none.
    pub tagger: Option<Vec<u8>>,
    pub message: Vec<u8>,
}

/// One entry of a tree.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct TreeEntry {
    pub name: Vec<u8>,
    /// As an integer: 0o100644, 0o100755, 0o120000, 0o040000 or 0o160000.
    pub mode: u32,
    pub oid: Oid,
}

impl TreeEntry {
    pub fn is_tree(&self) -> bool {
        self.mode & MODE_TYPE_MASK == MODE_TREE
    }

    pub fn is_gitlink(&self) -> bool {
        self.mode == MODE_GITLINK
    }

    pub fn is_symlink(&self) -> bool {
        self.mode == MODE_SYMLINK
    }

    /// False for a name git never writes, because the path it makes would mean
    /// something else: empty, `.`, `..`, or one that holds a `/`.
    pub fn has_sound_name(&self) -> bool {
        !(self.name.is_empty()
            || self.name == b"."
            || self.name == b".."
            || self.name.contains(&b'/'))
    }
}

/// The position of the first `wanted` in `data` at or after `from`.
fn find_byte(data: &[u8], from: usize, wanted: u8) -> Option<usize> {
    let mut i = from;
    while i < data.len() {
        if data[i] == wanted {
            return Some(i);
        }
        i += 1;
    }
    None
}

fn trim_ascii(mut s: &[u8]) -> &[u8] {
    while let Some((first, rest)) = s.split_first() {
        if first.is_ascii_whitespace() {
            s = rest;
        } else {
            break;
        }
    }
    while let Some((last, rest)) = s.split_last() {
        if last.is_ascii_whitespace() {
            s = rest;
        } else {
            break;
        }
    }
    s
}

/// The headers of a commit or tag, and the message after them. A line that starts with
/// a space continues the header before it (this is how `gpgsig` spans lines).
struct Headers {
    fields: Vec<(Vec<u8>, Vec<u8>)>,
    message: Vec<u8>,
}

fn parse_headers(data: &[u8]) -> Result<Headers> {
    let mut fields: Vec<(Vec<u8>, Vec<u8>)> = Vec::new();
    let mut pos = 0usize;
    while pos < data.len() {
        let end = find_byte(data, pos, b'\n').unwrap_or(data.len());
        let line = data.get(pos..end).unwrap_or(&[]);
        let next = if end < data.len() { end + 1 } else { end };
        if line.is_empty() {
            // The blank line: the rest is the message.
            return Ok(Headers {
                fields,
                message: data.get(next..).unwrap_or(&[]).to_vec(),
            });
        }
        if line[0] == b' ' {
            let Some(last) = fields.last_mut() else {
                return Err(corrupt("object: a continuation line before any header"));
            };
            last.1.push(b'\n');
            last.1.extend_from_slice(line.get(1..).unwrap_or(&[]));
        } else {
            let (name, value) = match find_byte(line, 0, b' ') {
                Some(sp) => (
                    line.get(..sp).unwrap_or(&[]),
                    line.get(sp + 1..).unwrap_or(&[]),
                ),
                None => (line, &line[..0]),
            };
            fields.push((name.to_vec(), value.to_vec()));
        }
        pos = next;
    }
    Ok(Headers {
        fields,
        message: Vec::new(),
    })
}

/// Parses a commit. It must start with `tree`, and have `author` and `committer`; the
/// other headers may come in any order.
pub fn parse_commit(data: &[u8]) -> Result<Commit> {
    let headers = parse_headers(data)?;
    let mut tree: Option<Oid> = None;
    let mut parents: Vec<Oid> = Vec::new();
    let mut author: Option<Vec<u8>> = None;
    let mut committer: Option<Vec<u8>> = None;
    let mut encoding: Option<Vec<u8>> = None;
    let mut extra: Vec<(Vec<u8>, Vec<u8>)> = Vec::new();
    for (i, (name, value)) in headers.fields.into_iter().enumerate() {
        if i == 0 {
            if name != b"tree" {
                return Err(corrupt("commit: does not start with a tree"));
            }
            match Oid::from_hex_bytes(&value) {
                Some(id) => tree = Some(id),
                None => return Err(corrupt("commit: bad tree id")),
            }
        } else if name == b"parent" {
            match Oid::from_hex_bytes(&value) {
                Some(id) => parents.push(id),
                None => return Err(corrupt("commit: bad parent id")),
            }
        } else if name == b"author" && author.is_none() {
            author = Some(value);
        } else if name == b"committer" && committer.is_none() {
            committer = Some(value);
        } else if name == b"encoding" && encoding.is_none() {
            encoding = Some(value);
        } else {
            extra.push((name, value));
        }
    }
    let Some(tree) = tree else {
        return Err(corrupt("commit: no tree"));
    };
    let (Some(author), Some(committer)) = (author, committer) else {
        return Err(corrupt("commit: no author or no committer"));
    };
    Ok(Commit {
        tree,
        parents,
        author,
        committer,
        encoding,
        extra,
        message: headers.message,
    })
}

/// Parses an annotated tag: `object`, `type`, `tag`, an optional `tagger`, the message.
pub fn parse_tag(data: &[u8]) -> Result<Tag> {
    let headers = parse_headers(data)?;
    let mut target: Option<Oid> = None;
    let mut target_kind: Option<Kind> = None;
    let mut name: Option<Vec<u8>> = None;
    let mut tagger: Option<Vec<u8>> = None;
    for (field, value) in headers.fields {
        if field == b"object" && target.is_none() {
            target = Oid::from_hex_bytes(&value);
            if target.is_none() {
                return Err(corrupt("tag: bad object id"));
            }
        } else if field == b"type" && target_kind.is_none() {
            target_kind = Kind::from_name(&value);
            if target_kind.is_none() {
                return Err(corrupt("tag: unknown type"));
            }
        } else if field == b"tag" && name.is_none() {
            name = Some(value);
        } else if field == b"tagger" && tagger.is_none() {
            tagger = Some(value);
        }
    }
    let (Some(target), Some(target_kind), Some(name)) = (target, target_kind, name) else {
        return Err(corrupt("tag: no object, type or tag header"));
    };
    Ok(Tag {
        target,
        target_kind,
        name,
        tagger,
        message: headers.message,
    })
}

/// A decimal of optional sign and digits; `None` for anything else.
fn parse_i64(s: &[u8]) -> Option<i64> {
    let (negative, digits) = match s.split_first() {
        Some((b'-', rest)) => (true, rest),
        Some((b'+', rest)) => (false, rest),
        _ => (false, s),
    };
    if digits.is_empty() {
        return None;
    }
    let mut value: i64 = 0;
    for d in digits {
        if !d.is_ascii_digit() {
            return None;
        }
        let digit = i64::from(*d - b'0');
        value = value.checked_mul(10)?;
        value = if negative {
            value.checked_sub(digit)?
        } else {
            value.checked_add(digit)?
        };
    }
    Some(value)
}

/// `+hhmm` or `-hhmm` as minutes east of UTC.
fn parse_zone(s: &[u8]) -> Option<i32> {
    if s.len() != 5 {
        return None;
    }
    let sign = match s[0] {
        b'+' => 1,
        b'-' => -1,
        _ => return None,
    };
    let mut digits = [0i32; 4];
    let mut i = 0;
    while i < 4 {
        let d = s[i + 1];
        if !d.is_ascii_digit() {
            return None;
        }
        digits[i] = i32::from(d - b'0');
        i += 1;
    }
    Some(sign * ((digits[0] * 10 + digits[1]) * 60 + digits[2] * 10 + digits[3]))
}

/// Parses `Name <email> seconds zone`. The name is what stands before the first `<`,
/// the email what stands between it and the last `>`; both are trimmed. `None` when
/// there is no `<...>`. A time or zone that cannot be read is 0, as in the reference.
pub fn parse_signature(raw: &[u8]) -> Option<Signature> {
    let lt = find_byte(raw, 0, b'<')?;
    let mut gt = None;
    let mut i = raw.len();
    while i > lt {
        i -= 1;
        if raw[i] == b'>' {
            gt = Some(i);
            break;
        }
    }
    let gt = gt?;
    let name = trim_ascii(raw.get(..lt)?);
    let email = trim_ascii(raw.get(lt + 1..gt)?);
    let rest = trim_ascii(raw.get(gt + 1..)?);
    let (time_text, zone_text) = match find_byte(rest, 0, b' ') {
        Some(sp) => (rest.get(..sp)?, trim_ascii(rest.get(sp + 1..)?)),
        None => (rest, &rest[..0]),
    };
    Some(Signature {
        name: name.to_vec(),
        email: email.to_vec(),
        time: parse_i64(time_text).unwrap_or(0),
        tz_minutes: parse_zone(zone_text).unwrap_or(0),
    })
}

/// Parses a tree: entries of `<octal mode> <name>\0<id>`, in the order they are stored.
/// git sorts them by name, a directory's name compared as if it ended in `/`; that
/// order is not checked here, and the walks do not rely on it.
pub fn parse_tree(data: &[u8], hash: HashKind) -> Result<Vec<TreeEntry>> {
    let mut entries: Vec<TreeEntry> = Vec::new();
    let mut pos = 0usize;
    while pos < data.len() {
        let Some(space) = find_byte(data, pos, b' ') else {
            return Err(corrupt("tree: entry without a mode"));
        };
        let digits = data.get(pos..space).unwrap_or(&[]);
        if digits.is_empty() || digits.len() > 7 {
            return Err(corrupt("tree: bad mode"));
        }
        let mut mode: u32 = 0;
        for d in digits {
            if *d < b'0' || *d > b'7' {
                return Err(corrupt("tree: bad mode"));
            }
            mode = (mode << 3) | u32::from(*d - b'0');
        }
        let Some(nul) = find_byte(data, space + 1, 0) else {
            return Err(corrupt("tree: entry without a name"));
        };
        let name = data.get(space + 1..nul).unwrap_or(&[]);
        let id_end = (nul + 1).saturating_add(hash.byte_len());
        let Some(oid) = data.get(nul + 1..id_end).and_then(Oid::from_bytes) else {
            return Err(corrupt("tree: entry cut short"));
        };
        entries.push(TreeEntry {
            name: name.to_vec(),
            mode,
            oid,
        });
        pos = id_end;
    }
    Ok(entries)
}
