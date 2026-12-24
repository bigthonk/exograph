//! Lines of a text, and the small scanning helpers the readers share.

/// The number of lines in a file content: the number of `\n` bytes, plus one when the
/// content does not end with one. Empty content has 0. (The reference's
/// `text::count_lines`.)
pub fn count_lines(bytes: &[u8]) -> u64 {
    let mut newlines = 0u64;
    for b in bytes {
        if *b == b'\n' {
            newlines += 1;
        }
    }
    match bytes.last() {
        None => 0,
        Some(b'\n') => newlines,
        Some(_) => newlines + 1,
    }
}

/// Splits text into lines the way line numbers count them: at `\n`, without the line
/// end and without a `\r` before it. Text that ends with a line feed has no empty last
/// line, so the number of lines equals [`count_lines`].
pub fn split_lines(text: &str) -> Vec<&str> {
    let mut lines = Vec::new();
    if text.is_empty() {
        return lines;
    }
    let body = text.strip_suffix('\n').unwrap_or(text);
    let bytes = body.as_bytes();
    let mut start = 0;
    for i in 0..=bytes.len() {
        if i == bytes.len() || bytes[i] == b'\n' {
            // `\n` is one byte of its own in UTF-8, so both ends are character
            // boundaries.
            let line = body.get(start..i).unwrap_or("");
            lines.push(line.strip_suffix('\r').unwrap_or(line));
            start = i + 1;
        }
    }
    lines
}

/// The character that starts at byte `pos` of `s`. `None` at the end, past it, or
/// inside a character.
pub(crate) fn char_at(s: &str, pos: usize) -> Option<char> {
    s.get(pos..)?.chars().next()
}

/// The character that ends at byte `pos` of `s`. `None` at the start, or when `pos` is
/// not the end of a character.
pub(crate) fn char_before(s: &str, pos: usize) -> Option<char> {
    let bytes = s.as_bytes();
    if pos == 0 || pos > bytes.len() {
        return None;
    }
    let mut start = pos - 1;
    let mut steps = 0;
    while start > 0 && steps < 3 && (bytes[start] & 0xc0) == 0x80 {
        start -= 1;
        steps += 1;
    }
    s.get(start..pos)?.chars().next()
}

/// The offset of the first whitespace character of `s`.
pub(crate) fn find_whitespace(s: &str) -> Option<usize> {
    for (i, c) in s.char_indices() {
        if c.is_whitespace() {
            return Some(i);
        }
    }
    None
}

/// The first offset at or after `from` where `needle` occurs in `hay`. `needle` is one
/// of this crate's short markers, so comparing at every offset is cheap.
pub(crate) fn find_bytes(hay: &[u8], needle: &[u8], from: usize) -> Option<usize> {
    if needle.is_empty() || hay.len() < needle.len() {
        return None;
    }
    let last = hay.len() - needle.len();
    let mut i = from;
    while i <= last {
        if hay[i] == needle[0] && &hay[i..i + needle.len()] == needle {
            return Some(i);
        }
        i += 1;
    }
    None
}

/// True when `needle` occurs in `hay` at `at`.
pub(crate) fn has_at(hay: &[u8], at: usize, needle: &[u8]) -> bool {
    match at.checked_add(needle.len()) {
        Some(end) => end <= hay.len() && &hay[at..end] == needle,
        None => false,
    }
}

/// The number of bytes of `s` before its first character that is not whitespace.
pub(crate) fn indent_of(s: &str) -> usize {
    s.len() - s.trim_start().len()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn counting_lines() {
        assert_eq!(count_lines(b""), 0);
        assert_eq!(count_lines(b"a"), 1);
        assert_eq!(count_lines(b"a\n"), 1);
        assert_eq!(count_lines(b"a\nb"), 2);
        assert_eq!(count_lines(b"a\nb\n"), 2);
        assert_eq!(count_lines(b"\n\n"), 2);
    }

    #[test]
    fn split_lines_matches_the_line_count() {
        for text in [
            "",
            "a",
            "a\n",
            "a\nb",
            "a\n\n",
            "\n",
            "\r\n",
            "a\r\nb\r\n",
            "\r",
            "é\n日本\r\n",
        ] {
            assert_eq!(
                split_lines(text).len() as u64,
                count_lines(text.as_bytes()),
                "{text:?}"
            );
        }
        assert_eq!(split_lines("a\r\nb\r\n"), ["a", "b"]);
        assert_eq!(split_lines("a\n\n"), ["a", ""]);
        assert_eq!(split_lines("\n"), [""]);
        assert_eq!(split_lines("a\r\r\n\rb"), ["a\r", "\rb"]);
    }

    #[test]
    fn characters_around_an_offset() {
        let s = "aé日😀z";
        assert_eq!(char_at(s, 0), Some('a'));
        assert_eq!(char_at(s, 1), Some('é'));
        assert_eq!(char_at(s, 2), None, "inside a character");
        assert_eq!(char_at(s, s.len()), None);
        assert_eq!(char_at(s, s.len() + 5), None);
        assert_eq!(char_before(s, 0), None);
        assert_eq!(char_before(s, 1), Some('a'));
        assert_eq!(char_before(s, 3), Some('é'));
        assert_eq!(char_before(s, 6), Some('日'));
        assert_eq!(char_before(s, 10), Some('😀'));
        assert_eq!(char_before(s, s.len()), Some('z'));
        assert_eq!(char_before(s, 2), None, "inside a character");
        assert_eq!(char_before(s, s.len() + 1), None);
    }

    #[test]
    fn finding() {
        assert_eq!(find_bytes(b"abcabc", b"bc", 0), Some(1));
        assert_eq!(find_bytes(b"abcabc", b"bc", 2), Some(4));
        assert_eq!(find_bytes(b"abcabc", b"bc", 5), None);
        assert_eq!(find_bytes(b"abc", b"abcd", 0), None);
        assert_eq!(find_bytes(b"abc", b"", 0), None);
        assert_eq!(find_bytes(b"abc", b"c", usize::MAX), None);
        assert!(has_at(b"abc", 1, b"bc"));
        assert!(!has_at(b"abc", 2, b"bc"));
        assert!(!has_at(b"abc", usize::MAX, b"bc"));
        assert_eq!(find_whitespace("ab\u{3000}c d"), Some(2));
        assert_eq!(find_whitespace("abc"), None);
        assert_eq!(indent_of(" \t\u{a0}x "), 4);
    }
}
