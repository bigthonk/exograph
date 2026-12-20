//! Text helpers on bytes. The source is checked to be UTF-8 once, at the entry point;
//! everything here cuts only at character boundaries and falls back to nothing when a
//! range is out of bounds, so no helper can panic.

use crate::out::MAX_SIGNATURE_BYTES;

/// `src[start..end]`, or nothing when the range is not inside `src`.
pub(crate) fn sub(src: &[u8], start: usize, end: usize) -> &[u8] {
    if start > end {
        return &[];
    }
    match src.get(start..end) {
        Some(bytes) => bytes,
        None => &[],
    }
}

/// The byte at `i`, or 0 past the end.
pub(crate) fn at(src: &[u8], i: usize) -> u8 {
    match src.get(i) {
        Some(byte) => *byte,
        None => 0,
    }
}

/// The bytes as a `String`; empty when they are not UTF-8.
pub(crate) fn string_of(bytes: &[u8]) -> String {
    let mut out = String::new();
    if let Ok(text) = core::str::from_utf8(bytes) {
        out.push_str(text);
    }
    out
}

/// Appends bytes that are whole characters.
pub(crate) fn push_bytes(out: &mut String, bytes: &[u8]) {
    if let Ok(text) = core::str::from_utf8(bytes) {
        out.push_str(text);
    }
}

/// The length of the character that starts with `lead`.
pub(crate) fn char_len(lead: u8) -> usize {
    if lead < 0x80 {
        1
    } else if lead < 0xE0 {
        2
    } else if lead < 0xF0 {
        3
    } else {
        4
    }
}

/// The byte length of the white-space character at `i`, or 0 when there is none. The
/// set is Unicode's `White_Space`, which is what `char::is_whitespace` tests.
pub(crate) fn ws_len(src: &[u8], i: usize) -> usize {
    let b0 = at(src, i);
    if b0 == b' ' || (b0 >= 9 && b0 <= 13) {
        return 1;
    }
    if b0 < 0x80 {
        return 0;
    }
    let b1 = at(src, i + 1);
    let b2 = at(src, i + 2);
    if b0 == 0xC2 && (b1 == 0x85 || b1 == 0xA0) {
        return 2;
    }
    let three = match (b0, b1, b2) {
        (0xE1, 0x9A, 0x80) => true,
        (0xE2, 0x80, 0x80..=0x8A) => true,
        (0xE2, 0x80, 0xA8) => true,
        (0xE2, 0x80, 0xA9) => true,
        (0xE2, 0x80, 0xAF) => true,
        (0xE2, 0x81, 0x9F) => true,
        (0xE3, 0x80, 0x80) => true,
        _ => false,
    };
    if three { 3 } else { 0 }
}

/// Appends `bytes` without any white space: `a :: b` and `a::b` are one name.
pub(crate) fn push_compact(out: &mut String, bytes: &[u8]) {
    let mut kept: Vec<u8> = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        let ws = ws_len(bytes, i);
        if ws > 0 {
            i += ws;
        } else {
            kept.push(bytes[i]);
            i += 1;
        }
    }
    push_bytes(out, &kept);
}

/// `bytes` without leading and trailing white space.
pub(crate) fn trim(bytes: &[u8]) -> &[u8] {
    let mut start = 0;
    loop {
        let ws = ws_len(bytes, start);
        if ws == 0 || start >= bytes.len() {
            break;
        }
        start += ws;
    }
    let mut end = bytes.len();
    while end > start {
        // A white-space character ends at `end` when one of 1, 2 or 3 bytes starts there.
        let mut cut = 0;
        for len in 1..=3usize {
            if end >= start + len && ws_len(bytes, end - len) == len {
                cut = len;
            }
        }
        if cut == 0 {
            break;
        }
        end -= cut;
    }
    sub(bytes, start, end)
}

/// Collapses white space, drops one trailing `:`, `{` or `=`, and cuts at
/// [`MAX_SIGNATURE_BYTES`], at a character boundary, ending with `…` when cut.
pub fn signature_text(raw: &str) -> String {
    signature_of(raw.as_bytes())
}

/// [`signature_text`] of bytes that are whole characters.
pub(crate) fn signature_of(src: &[u8]) -> String {
    let mut out: Vec<u8> = Vec::new();
    let mut cut = false;
    let mut in_word = false;
    let mut i = 0;
    while i < src.len() {
        let ws = ws_len(src, i);
        if ws > 0 {
            in_word = false;
            i += ws;
            continue;
        }
        if !in_word && !out.is_empty() {
            out.push(b' ');
        }
        in_word = true;
        let len = char_len(src[i]);
        if out.len() + len > MAX_SIGNATURE_BYTES {
            cut = true;
            break;
        }
        for byte in sub(src, i, i + len) {
            out.push(*byte);
        }
        i += len;
    }
    if cut {
        while out.last() == Some(&b' ') {
            out.pop();
        }
        let mut text = string_of(&out);
        text.push_str("…");
        return text;
    }
    let last = out.last().copied();
    if last == Some(b':') || last == Some(b'{') || last == Some(b'=') {
        out.pop();
        while out.last() == Some(&b' ') {
            out.pop();
        }
    }
    string_of(&out)
}

/// The content of a string literal without its quotes: whatever lies between the first
/// quote character of `text` and the next one, with `{...}` written `{}` when the
/// prefix says the literal interpolates (Python `f`). `None` for a literal that is very
/// long, has no quote, or whose content spans lines.
pub(crate) fn string_literal(text: &[u8]) -> Option<String> {
    if text.len() > 800 {
        return None;
    }
    let mut open = 0;
    while open < text.len() && !matches!(text[open], b'"' | b'\'' | b'`') {
        open += 1;
    }
    if open >= text.len() {
        return None;
    }
    let quote = text[open];
    let mut interpolated = false;
    for byte in sub(text, 0, open) {
        if matches!(*byte, b'f' | b'F' | b'$') {
            interpolated = true;
        }
    }
    let mut start = open + 1;
    // Triple-quoted strings.
    if at(text, start) == quote && at(text, start + 1) == quote {
        start += 2;
    }
    let mut end = start;
    while end < text.len() && text[end] != quote {
        if text[end] == b'\n' {
            return None;
        }
        end += 1;
    }
    let content = sub(text, start, end);
    if interpolated {
        Some(replace_interpolations(content))
    } else {
        Some(string_of(content))
    }
}

/// `${id}` and `{id}` become `{}`.
pub(crate) fn replace_interpolations(content: &[u8]) -> String {
    let mut out: Vec<u8> = Vec::with_capacity(content.len());
    let mut depth: u32 = 0;
    let mut i = 0;
    while i < content.len() {
        let c = content[i];
        if c == b'$' && depth == 0 && at(content, i + 1) == b'{' {
            // The brace that follows writes the placeholder.
        } else if c == b'{' {
            if depth == 0 {
                out.push(b'{');
                out.push(b'}');
            }
            depth = depth.saturating_add(1);
        } else if c == b'}' && depth > 0 {
            depth -= 1;
        } else if depth == 0 {
            out.push(c);
        }
        i += 1;
    }
    string_of(&out)
}

/// How many of the sorted `values` are at most `x`.
pub(crate) fn count_le(values: &[u32], x: u32) -> usize {
    let mut lo = 0;
    let mut hi = values.len();
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        if values[mid] <= x {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    lo
}

pub(crate) fn lower(byte: u8) -> u8 {
    if byte.is_ascii_uppercase() {
        byte + 32
    } else {
        byte
    }
}

/// ASCII letters compared without case.
pub(crate) fn eq_ignore_case(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    for i in 0..a.len() {
        if lower(a[i]) != lower(b[i]) {
            return false;
        }
    }
    true
}

/// A byte that can be part of a name: an ASCII letter, a digit, `_`, or any byte of a
/// character outside ASCII.
pub(crate) fn is_name_byte(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || byte == b'_' || byte >= 0x80
}

pub(crate) fn is_name_start(byte: u8) -> bool {
    byte.is_ascii_alphabetic() || byte == b'_' || byte >= 0x80
}
