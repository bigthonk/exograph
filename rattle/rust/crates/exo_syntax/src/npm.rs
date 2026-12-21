//! `package.json` into `dep` rows: the package it declares and the packages its four
//! dependency sections name.
//!
//! The reference parses the text with a JSON library and then looks each key up in the
//! text for its line. This file has a JSON reader of its own that does both in one
//! pass: it accepts what that library accepts, keeps the members of the top object and
//! of the objects directly inside it, and notes where every object key of the text
//! stands. A text that is not JSON, or whose top value is not an object, gives no rows.
//!
//! The reader is a loop with a stack of open brackets; nothing recurses.

use crate::manifest::{dep, hex_digit, push_code};
use crate::model::Dep;
use crate::text::{at, sub};

/// The reference's JSON library refuses the 128th open bracket.
const MAX_JSON_DEPTH: usize = 127;

const SECTIONS: [(&str, &str); 4] = [
    ("dependencies", "runtime"),
    ("devDependencies", "dev"),
    ("peerDependencies", "runtime"),
    ("optionalDependencies", "optional"),
];

/// An object key where the text writes it: the bytes from quote to quote, and its line.
pub(crate) struct KeyUse {
    start: u32,
    end: u32,
    line: u32,
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum Shape {
    /// A string: its text is kept.
    Text,
    Object,
    Other,
}

/// A member of the top object, or of an object directly inside it (or, read deep,
/// one level further).
pub(crate) struct Member {
    pub key: String,
    pub shape: Shape,
    pub text: String,
    /// For a member that is an object: its members are `inner[from..to]` (a member of
    /// the top object) or `third[from..to]` (a member of `inner`, read deep).
    pub from: usize,
    pub to: usize,
}

pub(crate) struct Doc {
    pub uses: Vec<KeyUse>,
    pub top: Vec<Member>,
    pub inner: Vec<Member>,
    /// Read deep only: the members of the objects in `inner`.
    pub third: Vec<Member>,
}

struct Reader<'a> {
    src: &'a [u8],
    i: usize,
    line: u32,
}

impl<'a> Reader<'a> {
    fn skip_space(&mut self) {
        loop {
            let byte = at(self.src, self.i);
            if self.i >= self.src.len() {
                return;
            }
            if byte == b'\n' {
                self.line = self.line.saturating_add(1);
            } else if byte != b' ' && byte != b'\t' && byte != b'\r' {
                return;
            }
            self.i += 1;
        }
    }

    /// Four hex digits at `i`.
    fn hex4(&mut self) -> Option<u32> {
        let mut code: u32 = 0;
        for _ in 0..4 {
            if self.i >= self.src.len() {
                return None;
            }
            let digit = hex_digit(at(self.src, self.i))?;
            code = code * 16 + digit;
            self.i += 1;
        }
        Some(code)
    }

    /// A string, from its opening quote; `i` is left after the closing quote. The
    /// decoded text goes to `out` when one is given.
    fn string(&mut self, mut out: Option<&mut String>) -> bool {
        self.i += 1;
        loop {
            if self.i >= self.src.len() {
                return false;
            }
            let byte = at(self.src, self.i);
            if byte == b'"' {
                self.i += 1;
                return true;
            }
            if byte < 0x20 {
                return false;
            }
            if byte != b'\\' {
                // Plain bytes up to the next quote, escape or control byte.
                let start = self.i;
                while self.i < self.src.len() {
                    let b = at(self.src, self.i);
                    if b == b'"' || b == b'\\' || b < 0x20 {
                        break;
                    }
                    self.i += 1;
                }
                if let Some(text) = out.as_mut() {
                    if let Ok(plain) = core::str::from_utf8(sub(self.src, start, self.i)) {
                        text.push_str(plain);
                    }
                }
                continue;
            }
            if self.i + 1 >= self.src.len() {
                return false;
            }
            let kind = at(self.src, self.i + 1);
            self.i += 2;
            let code: u32 = match kind {
                b'"' => 0x22,
                b'\\' => 0x5C,
                b'/' => 0x2F,
                b'b' => 0x08,
                b'f' => 0x0C,
                b'n' => 0x0A,
                b'r' => 0x0D,
                b't' => 0x09,
                b'u' => {
                    let Some(first) = self.hex4() else {
                        return false;
                    };
                    if first >= 0xDC00 && first <= 0xDFFF {
                        return false;
                    }
                    if first >= 0xD800 && first <= 0xDBFF {
                        // Half of a pair: the other half must follow.
                        if at(self.src, self.i) != b'\\' || at(self.src, self.i + 1) != b'u' {
                            return false;
                        }
                        self.i += 2;
                        let Some(second) = self.hex4() else {
                            return false;
                        };
                        if second < 0xDC00 || second > 0xDFFF {
                            return false;
                        }
                        (((first - 0xD800) << 10) | (second - 0xDC00)) + 0x1_0000
                    } else {
                        first
                    }
                }
                _ => return false,
            };
            if let Some(text) = out.as_mut() {
                if !push_code(text, code) {
                    return false;
                }
            }
        }
    }

    fn digits(&mut self) -> usize {
        let start = self.i;
        while self.i < self.src.len() && at(self.src, self.i).is_ascii_digit() {
            self.i += 1;
        }
        self.i - start
    }

    /// A number, from its first byte. One too large for a 64-bit float is refused, as
    /// the reference's library refuses it.
    fn number(&mut self) -> bool {
        let start = self.i;
        if at(self.src, self.i) == b'-' {
            self.i += 1;
        }
        if self.i >= self.src.len() {
            return false;
        }
        if at(self.src, self.i) == b'0' {
            self.i += 1;
            if self.i < self.src.len() && at(self.src, self.i).is_ascii_digit() {
                return false;
            }
        } else if self.digits() == 0 {
            return false;
        }
        let mut float = false;
        if self.i < self.src.len() && at(self.src, self.i) == b'.' {
            self.i += 1;
            if self.digits() == 0 {
                return false;
            }
            float = true;
        }
        if self.i < self.src.len() && (at(self.src, self.i) == b'e' || at(self.src, self.i) == b'E') {
            self.i += 1;
            if self.i < self.src.len() && (at(self.src, self.i) == b'+' || at(self.src, self.i) == b'-') {
                self.i += 1;
            }
            if self.digits() == 0 {
                return false;
            }
            float = true;
        }
        if !float && self.i - start < 19 {
            // Fits in 64 bits.
            return true;
        }
        match core::str::from_utf8(sub(self.src, start, self.i)) {
            Ok(text) => match text.parse::<f64>() {
                Ok(value) => !value.is_infinite(),
                Err(_) => false,
            },
            Err(_) => false,
        }
    }

    fn word(&mut self, word: &[u8]) -> bool {
        if sub(self.src, self.i, self.i + word.len()) == word {
            self.i += word.len();
            true
        } else {
            false
        }
    }
}

/// Reads a whole JSON text whose top value is an object. `None` for anything else.
/// `deep` keeps a third level of members too.
pub(crate) fn read(src: &[u8], deep: bool) -> Option<Doc> {
    let mut r = Reader { src, i: 0, line: 1 };
    let mut doc = Doc {
        uses: Vec::new(),
        top: Vec::new(),
        inner: Vec::new(),
        third: Vec::new(),
    };
    r.skip_space();
    if at(src, r.i) != b'{' {
        return None;
    }
    // One entry per open bracket: true for an object.
    let mut stack: Vec<bool> = Vec::new();
    // The key of the member being read, at depths 1 and 2.
    let mut key = String::new();
    // The member of the top object that is open, when it is an object.
    let mut open_member: Option<usize> = None;
    // Read deep: the member of `inner` that is open, when it is an object.
    let mut open_inner: Option<usize> = None;
    // What is due: a value (0), a key (1), or a comma or closer (2).
    let mut due = 0u8;
    loop {
        r.skip_space();
        if due == 2 {
            let Some(object) = stack.last().copied() else {
                // After the top value: nothing but white space.
                return if r.i >= src.len() { Some(doc) } else { None };
            };
            let byte = at(src, r.i);
            if r.i >= src.len() {
                return None;
            }
            if byte == b',' {
                r.i += 1;
                due = if object { 1 } else { 0 };
            } else if (object && byte == b'}') || (!object && byte == b']') {
                r.i += 1;
                stack.pop();
                if stack.len() == 2 {
                    if let Some(index) = open_inner {
                        if let Some(member) = doc.inner.get_mut(index) {
                            member.to = doc.third.len();
                        }
                    }
                    open_inner = None;
                }
                if stack.len() == 1 {
                    if let Some(index) = open_member {
                        if let Some(member) = doc.top.get_mut(index) {
                            member.to = doc.inner.len();
                        }
                    }
                    open_member = None;
                }
            } else {
                return None;
            }
            continue;
        }
        if r.i >= src.len() {
            return None;
        }
        if due == 1 {
            if at(src, r.i) != b'"' {
                return None;
            }
            let start = r.i;
            let line = r.line;
            let keep = stack.len() == 1
                || (stack.len() == 2 && open_member.is_some())
                || (stack.len() == 3 && open_inner.is_some());
            if keep {
                key = String::new();
                if !r.string(Some(&mut key)) {
                    return None;
                }
            } else if !r.string(None) {
                return None;
            }
            doc.uses.push(KeyUse {
                start: start as u32,
                end: r.i as u32,
                line,
            });
            r.skip_space();
            if at(src, r.i) != b':' || r.i >= src.len() {
                return None;
            }
            r.i += 1;
            due = 0;
            continue;
        }
        // A value.
        let byte = at(src, r.i);
        let depth = stack.len();
        let keep_top = depth == 1;
        let keep_inner = depth == 2 && open_member.is_some();
        let keep_third = depth == 3 && open_inner.is_some();
        let mut shape = Shape::Other;
        let mut text = String::new();
        due = 2;
        if byte == b'{' || byte == b'[' {
            if stack.len() >= MAX_JSON_DEPTH {
                return None;
            }
            let object = byte == b'{';
            stack.push(object);
            r.i += 1;
            r.skip_space();
            let closer = if object { b'}' } else { b']' };
            if r.i < src.len() && at(src, r.i) == closer {
                r.i += 1;
                stack.pop();
            } else {
                due = if object { 1 } else { 0 };
                if keep_top && object {
                    open_member = Some(doc.top.len());
                }
                if deep && keep_inner && object {
                    open_inner = Some(doc.inner.len());
                }
            }
            if object {
                shape = Shape::Object;
            }
        } else if byte == b'"' {
            let ok = if keep_top || keep_inner || keep_third {
                r.string(Some(&mut text))
            } else {
                r.string(None)
            };
            if !ok {
                return None;
            }
            shape = Shape::Text;
        } else if byte == b'-' || byte.is_ascii_digit() {
            if !r.number() {
                return None;
            }
        } else if !(r.word(b"true") || r.word(b"false") || r.word(b"null")) {
            return None;
        }
        if keep_top || keep_inner || keep_third {
            let mut member_key = String::new();
            member_key.push_str(key.as_str());
            let below = if keep_top { doc.inner.len() } else { doc.third.len() };
            let member = Member {
                key: member_key,
                shape,
                text,
                from: below,
                to: below,
            };
            if keep_top {
                doc.top.push(member);
            } else if keep_inner {
                doc.inner.push(member);
            } else {
                doc.third.push(member);
            }
        }
    }
}

/// The key as the reference's library writes it, quotes included: what the text must
/// say for the key to be found in it.
fn quoted(key: &str) -> Vec<u8> {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out: Vec<u8> = Vec::new();
    out.push(b'"');
    for byte in key.as_bytes() {
        let byte = *byte;
        match byte {
            b'"' => {
                out.push(b'\\');
                out.push(b'"');
            }
            b'\\' => {
                out.push(b'\\');
                out.push(b'\\');
            }
            0x08 => {
                out.push(b'\\');
                out.push(b'b');
            }
            0x0C => {
                out.push(b'\\');
                out.push(b'f');
            }
            b'\n' => {
                out.push(b'\\');
                out.push(b'n');
            }
            b'\r' => {
                out.push(b'\\');
                out.push(b'r');
            }
            b'\t' => {
                out.push(b'\\');
                out.push(b't');
            }
            0..=0x1F => {
                out.push(b'\\');
                out.push(b'u');
                out.push(b'0');
                out.push(b'0');
                out.push(HEX[(byte >> 4) as usize]);
                out.push(HEX[(byte & 0x0F) as usize]);
            }
            _ => out.push(byte),
        }
    }
    out.push(b'"');
    out
}

/// The key uses in the order of their text, then of their place.
pub(crate) struct Index<'a> {
    src: &'a [u8],
    uses: &'a [KeyUse],
    order: Vec<u32>,
}

impl<'a> Index<'a> {
    pub(crate) fn new(src: &'a [u8], uses: &'a [KeyUse]) -> Index<'a> {
        let mut order: Vec<u32> = Vec::new();
        let mut i = 0;
        while i < uses.len() {
            order.push(i as u32);
            i += 1;
        }
        order.sort_unstable_by(|a, b| {
            let (ua, ub) = match (uses.get(*a as usize), uses.get(*b as usize)) {
                (Some(ua), Some(ub)) => (ua, ub),
                _ => return core::cmp::Ordering::Equal,
            };
            let ta = sub(src, ua.start as usize, ua.end as usize);
            let tb = sub(src, ub.start as usize, ub.end as usize);
            match ta.cmp(tb) {
                core::cmp::Ordering::Equal => ua.start.cmp(&ub.start),
                other => other,
            }
        });
        Index { src, uses, order }
    }

    /// The line of the first use of `key` at or after byte `from`, and the byte after
    /// that use.
    pub(crate) fn line(&self, key: &str, from: usize) -> Option<(u32, usize)> {
        let wanted = quoted(key);
        let at = self.order.partition_point(|index| {
            let Some(u) = self.uses.get(*index as usize) else {
                return false;
            };
            let text = sub(self.src, u.start as usize, u.end as usize);
            match text.cmp(wanted.as_slice()) {
                core::cmp::Ordering::Less => true,
                core::cmp::Ordering::Equal => (u.start as usize) < from,
                core::cmp::Ordering::Greater => false,
            }
        });
        let u = self.uses.get(*self.order.get(at)? as usize)?;
        if sub(self.src, u.start as usize, u.end as usize) != wanted.as_slice() {
            return None;
        }
        Some((u.line, u.end as usize))
    }
}

/// The last member of `members` with this key: a later duplicate replaces an earlier
/// one.
pub(crate) fn last<'m>(members: &'m [Member], key: &str) -> Option<&'m Member> {
    let mut i = members.len();
    while i > 0 {
        i -= 1;
        if let Some(member) = members.get(i) {
            if member.key == key {
                return Some(member);
            }
        }
    }
    None
}

pub(crate) fn npm(text: &[u8], out: &mut Vec<Dep>) {
    let Some(doc) = read(text, false) else {
        return;
    };
    let index = Index::new(text, &doc.uses);
    if let Some(name) = last(&doc.top, "name") {
        if name.shape == Shape::Text {
            let mut version: Option<&str> = None;
            if let Some(member) = last(&doc.top, "version") {
                if member.shape == Shape::Text {
                    version = Some(member.text.as_str());
                }
            }
            let line = match index.line("name", 0) {
                Some((line, _)) => line,
                None => 1,
            };
            out.push(dep("npm", "provides", name.text.as_str(), version, None, line));
        }
    }
    for (section, scope) in SECTIONS {
        let Some(member) = last(&doc.top, section) else {
            continue;
        };
        if member.shape != Shape::Object {
            continue;
        }
        let (section_line, section_at) = match index.line(section, 0) {
            Some(found) => found,
            None => (1, 0),
        };
        let packages = match doc.inner.get(member.from..member.to) {
            Some(packages) => packages,
            None => continue,
        };
        // The reference's library keeps an object as a map ordered by key: the packages
        // come out in the order of their names, and of a package named twice the last
        // version is kept. (Rows are then put in line order; this order is what is
        // left between rows of one line.)
        let mut order: Vec<u32> = Vec::new();
        let mut i = 0;
        while i < packages.len() {
            order.push(i as u32);
            i += 1;
        }
        order.sort_unstable_by(|a, b| {
            match (packages.get(*a as usize), packages.get(*b as usize)) {
                (Some(pa), Some(pb)) => match pa.key.as_bytes().cmp(pb.key.as_bytes()) {
                    core::cmp::Ordering::Equal => a.cmp(b),
                    other => other,
                },
                _ => core::cmp::Ordering::Equal,
            }
        });
        let mut k = 0;
        while k < order.len() {
            let mut run = k;
            while run + 1 < order.len() && same_key(packages, order[k], order[run + 1]) {
                run += 1;
            }
            if let Some(latest) = packages.get(order[run] as usize) {
                let line = match index.line(latest.key.as_str(), section_at) {
                    Some((line, _)) => line,
                    None => section_line,
                };
                let version = if latest.shape == Shape::Text {
                    Some(latest.text.as_str())
                } else {
                    None
                };
                out.push(dep(
                    "npm",
                    "requires",
                    latest.key.as_str(),
                    version,
                    Some(scope),
                    line,
                ));
            }
            k = run + 1;
        }
    }
}

fn same_key(packages: &[Member], a: u32, b: u32) -> bool {
    match (packages.get(a as usize), packages.get(b as usize)) {
        (Some(pa), Some(pb)) => pa.key == pb.key,
        _ => false,
    }
}
