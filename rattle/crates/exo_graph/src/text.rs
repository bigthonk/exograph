//! Names and paths as byte slices: the string helpers of the reference's `link.rs` and
//! `detect.rs` (`join`, `child`, `name_parts`, `split_alias`, `qname_has_tail`,
//! `basename`, `dirname`), written over `&[u8]` so that no `str` is ever sliced. Every
//! input here is the bytes of a `str`; every cut is made at an ASCII byte, so each piece
//! is valid UTF-8 again.

/// `s[from..to]`, or nothing when the range is not inside `s`.
pub(crate) fn sub(s: &[u8], from: usize, to: usize) -> &[u8] {
    match s.get(from..to) {
        Some(part) => part,
        None => &[],
    }
}

pub(crate) fn rfind_byte(s: &[u8], byte: u8) -> Option<usize> {
    let mut i = s.len();
    while i > 0 {
        i -= 1;
        if s[i] == byte {
            return Some(i);
        }
    }
    None
}

/// The first place `pattern` occurs in `s`. An empty pattern is never found.
pub(crate) fn find_seq(s: &[u8], pattern: &[u8]) -> Option<usize> {
    if pattern.is_empty() || pattern.len() > s.len() {
        return None;
    }
    let mut i = 0;
    while i + pattern.len() <= s.len() {
        if sub(s, i, i + pattern.len()) == pattern {
            return Some(i);
        }
        i += 1;
    }
    None
}

pub(crate) fn contains_seq(s: &[u8], pattern: &[u8]) -> bool {
    find_seq(s, pattern).is_some()
}

/// The last path segment.
pub(crate) fn basename(path: &[u8]) -> &[u8] {
    match rfind_byte(path, b'/') {
        Some(at) => sub(path, at + 1, path.len()),
        None => path,
    }
}

/// The directory of a path, without a trailing slash; empty for a top-level file.
pub(crate) fn dirname(path: &[u8]) -> &[u8] {
    match rfind_byte(path, b'/') {
        Some(at) => sub(path, 0, at),
        None => &[],
    }
}

pub(crate) fn owned(s: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(s.len());
    out.extend_from_slice(s);
    out
}

pub(crate) fn concat(a: &[u8], b: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(a.len().saturating_add(b.len()));
    out.extend_from_slice(a);
    out.extend_from_slice(b);
    out
}

/// `dir/name`, or `name` at the top level.
pub(crate) fn child(dir: &[u8], name: &[u8]) -> Vec<u8> {
    if dir.is_empty() {
        return owned(name);
    }
    let mut out = Vec::with_capacity(dir.len().saturating_add(name.len()).saturating_add(1));
    out.extend_from_slice(dir);
    out.push(b'/');
    out.extend_from_slice(name);
    out
}

/// The pieces of `s` between occurrences of `byte`, as `str::split` gives them: empty
/// pieces included, one piece for an empty input.
pub(crate) fn split_all(s: &[u8], byte: u8) -> Vec<&[u8]> {
    let mut parts = Vec::new();
    let mut start = 0;
    let mut i = 0;
    while i < s.len() {
        if s[i] == byte {
            parts.push(sub(s, start, i));
            start = i + 1;
        }
        i += 1;
    }
    parts.push(sub(s, start, s.len()));
    parts
}

/// The pieces of `s` between occurrences of `byte` that are not empty.
pub(crate) fn split_parts(s: &[u8], byte: u8) -> Vec<&[u8]> {
    let mut parts = Vec::new();
    for part in split_all(s, byte) {
        if !part.is_empty() {
            parts.push(part);
        }
    }
    parts
}

/// The pieces of `s` between occurrences of `::`, read left to right, that are not
/// empty: `a:::b` gives `a` and `:b`, as `str::split("::")` does.
pub(crate) fn split_colons(s: &[u8]) -> Vec<&[u8]> {
    let mut parts = Vec::new();
    let mut start = 0;
    let mut i = 0;
    while i + 1 < s.len() {
        if s[i] == b':' && s[i + 1] == b':' {
            if i > start {
                parts.push(sub(s, start, i));
            }
            i += 2;
            start = i;
        } else {
            i += 1;
        }
    }
    if start < s.len() {
        parts.push(sub(s, start, s.len()));
    }
    parts
}

pub(crate) fn join_parts(parts: &[&[u8]], separator: u8) -> Vec<u8> {
    let mut out = Vec::new();
    let mut i = 0;
    while i < parts.len() {
        if i > 0 {
            out.push(separator);
        }
        out.extend_from_slice(parts[i]);
        i += 1;
    }
    out
}

/// `a/b` + `../c/./d` = `a/c/d`. `None` when the path climbs out of the tree.
pub(crate) fn join(dir: &[u8], rel: &[u8]) -> Option<Vec<u8>> {
    let mut parts = split_parts(dir, b'/');
    for part in split_all(rel, b'/') {
        if part.is_empty() || part == b"." {
            continue;
        }
        if part == b".." {
            if parts.pop().is_none() {
                return None;
            }
        } else {
            parts.push(part);
        }
    }
    Some(join_parts(&parts, b'/'))
}

pub(crate) fn trim_start_byte(s: &[u8], byte: u8) -> &[u8] {
    let mut start = 0;
    while start < s.len() && s[start] == byte {
        start += 1;
    }
    sub(s, start, s.len())
}

pub(crate) fn trim_end_byte(s: &[u8], byte: u8) -> &[u8] {
    let mut end = s.len();
    while end > 0 && s[end - 1] == byte {
        end -= 1;
    }
    sub(s, 0, end)
}

/// The length of the white-space character `s` starts with (Unicode `White_Space`, the
/// set `str::trim` removes), or 0.
fn space_at_start(s: &[u8]) -> usize {
    let a = match s.first() {
        Some(a) => *a,
        None => return 0,
    };
    if (a >= 0x09 && a <= 0x0d) || a == 0x20 {
        return 1;
    }
    let b = match s.get(1) {
        Some(b) => *b,
        None => return 0,
    };
    if a == 0xc2 && (b == 0x85 || b == 0xa0) {
        return 2;
    }
    let c = match s.get(2) {
        Some(c) => *c,
        None => return 0,
    };
    let three = match (a, b) {
        (0xe1, 0x9a) => c == 0x80,
        (0xe2, 0x80) => (c >= 0x80 && c <= 0x8a) || c == 0xa8 || c == 0xa9 || c == 0xaf,
        (0xe2, 0x81) => c == 0x9f,
        (0xe3, 0x80) => c == 0x80,
        _ => false,
    };
    if three { 3 } else { 0 }
}

/// The length of the white-space character `s` ends with, or 0.
fn space_at_end(s: &[u8]) -> usize {
    let n = s.len();
    if n >= 1 && space_at_start(sub(s, n - 1, n)) == 1 {
        return 1;
    }
    if n >= 2 && space_at_start(sub(s, n - 2, n)) == 2 {
        return 2;
    }
    if n >= 3 && space_at_start(sub(s, n - 3, n)) == 3 {
        return 3;
    }
    0
}

/// `str::trim` over the bytes of a `str`.
pub(crate) fn trim(s: &[u8]) -> &[u8] {
    let mut start = 0;
    loop {
        let step = space_at_start(sub(s, start, s.len()));
        if step == 0 {
            break;
        }
        start += step;
    }
    let mut end = s.len();
    while end > start {
        let step = space_at_end(sub(s, start, end));
        if step == 0 {
            break;
        }
        end -= step;
    }
    sub(s, start, end)
}

/// `path as alias` split at the first ` as `.
pub(crate) fn split_alias(name: &[u8]) -> (&[u8], Option<&[u8]>) {
    match find_seq(name, b" as ") {
        Some(at) => (
            trim(sub(name, 0, at)),
            Some(trim(sub(name, at + 4, name.len()))),
        ),
        None => (trim(name), None),
    }
}

fn is_name_separator(byte: u8) -> bool {
    byte == b'.' || byte == b':' || byte == b'>' || byte == b'-' || byte == b'?'
}

/// The parts of a reference name: `a::b.c->d` gives `a`, `b`, `c`, `d`; and whether it
/// is a macro call (`name!`).
pub(crate) fn name_parts(name: &[u8]) -> (Vec<&[u8]>, bool) {
    let is_macro = name.last() == Some(&b'!');
    let name = trim_end_byte(name, b'!');
    let mut parts = Vec::new();
    let mut start = 0;
    let mut i = 0;
    while i < name.len() {
        if is_name_separator(name[i]) {
            if i > start {
                parts.push(sub(name, start, i));
            }
            start = i + 1;
        }
        i += 1;
    }
    if start < name.len() {
        parts.push(sub(name, start, name.len()));
    }
    (parts, is_macro)
}

/// True when `s` ends with `.` followed by `tail`.
pub(crate) fn ends_with_dotted(s: &[u8], tail: &[u8]) -> bool {
    if s.len() <= tail.len() || !s.ends_with(tail) {
        return false;
    }
    s[s.len() - tail.len() - 1] == b'.'
}

/// True when the last two parts of `qname` are `owner` and `name`.
pub(crate) fn qname_has_tail(qname: &[u8], owner: &[u8], name: &[u8]) -> bool {
    if !ends_with_dotted(qname, name) {
        return false;
    }
    let rest = sub(qname, 0, qname.len() - name.len() - 1);
    rest == owner || ends_with_dotted(rest, owner)
}

/// The part of a qualified name that is its owner's last part and its own name
/// (`Client.price` of `acme.Client.price`), when `qname` ends with `.name`.
pub(crate) fn qname_tail<'a>(qname: &'a [u8], name: &[u8]) -> Option<&'a [u8]> {
    if !ends_with_dotted(qname, name) {
        return None;
    }
    let owner_end = qname.len() - name.len() - 1;
    let start = match rfind_byte(sub(qname, 0, owner_end), b'.') {
        Some(dot) => dot + 1,
        None => 0,
    };
    Some(sub(qname, start, qname.len()))
}

/// The first character of the bytes of a `str`.
fn first_char(s: &[u8]) -> Option<char> {
    let a = *s.first()? as u32;
    if a < 0x80 {
        return char::from_u32(a);
    }
    let (extra, mut code) = if a >= 0xf0 {
        (3, a & 0x07)
    } else if a >= 0xe0 {
        (2, a & 0x0f)
    } else {
        (1, a & 0x1f)
    };
    let mut i = 1;
    while i <= extra {
        let next = *s.get(i)? as u32;
        code = (code << 6) | (next & 0x3f);
        i += 1;
    }
    char::from_u32(code)
}

/// True for a name that reads like a variable or a field: it starts with a lowercase
/// letter or an underscore.
pub(crate) fn starts_like_a_variable(s: &[u8]) -> bool {
    match first_char(s) {
        Some(c) => c.is_lowercase() || c == '_',
        None => false,
    }
}

/// The first index of a sorted list whose entry is not less than `key`.
pub(crate) fn lower_bound(sorted: &[&[u8]], key: &[u8]) -> usize {
    let mut low = 0;
    let mut high = sorted.len();
    while low < high {
        let mid = low + (high - low) / 2;
        if sorted[mid] < key {
            low = mid + 1;
        } else {
            high = mid;
        }
    }
    low
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(bytes: &[u8]) -> &str {
        core::str::from_utf8(bytes).unwrap()
    }

    /// The reference's `helpers` test (`src/syntax/link.rs`).
    #[test]
    fn helpers() {
        assert_eq!(join(b"a/b", b"../c/./d").as_deref(), Some(&b"a/c/d"[..]));
        assert_eq!(join(b"", b"x").as_deref(), Some(&b"x"[..]));
        assert_eq!(join(b"a", b"../../x"), None);
        let (parts, is_macro) = name_parts(b"a::b.c->d");
        assert_eq!(parts, vec![&b"a"[..], b"b", b"c", b"d"]);
        assert!(!is_macro);
        let (parts, is_macro) = name_parts(b"println!");
        assert_eq!(parts, vec![&b"println"[..]]);
        assert!(is_macro);
        let (parts, is_macro) = name_parts(b"a?.b");
        assert_eq!(parts, vec![&b"a"[..], b"b"]);
        assert!(!is_macro);
        assert_eq!(split_alias(b"a::b as c"), (&b"a::b"[..], Some(&b"c"[..])));
        assert_eq!(split_alias(b"a::b"), (&b"a::b"[..], None));
        assert!(qname_has_tail(b"Client.price", b"Client", b"price"));
        assert!(qname_has_tail(b"acme.Client.price", b"Client", b"price"));
        assert!(!qname_has_tail(b"MyClient.price", b"Client", b"price"));
        assert!(!qname_has_tail(b"price", b"Client", b"price"));
    }

    /// The reference's `path_helpers` test (`src/syntax/detect.rs`), the part about paths.
    #[test]
    fn path_helpers() {
        assert_eq!(basename(b"a/b/c.rs"), b"c.rs");
        assert_eq!(basename(b"c.rs"), b"c.rs");
        assert_eq!(dirname(b"a/b/c.rs"), b"a/b");
        assert_eq!(dirname(b"c.rs"), b"");
        assert_eq!(child(b"", b"x"), b"x");
        assert_eq!(child(b"a", b"x"), b"a/x");
    }

    #[test]
    fn splitting_agrees_with_str() {
        let cases = [
            "", "a", "a::b", "::a::", "a:::b", "a::::b", ":", "::", "a:b", "x/y//z/", "/",
        ];
        for case in cases {
            let want: Vec<&str> = case.split("::").filter(|p| !p.is_empty()).collect();
            let got: Vec<&str> = split_colons(case.as_bytes()).into_iter().map(s).collect();
            assert_eq!(got, want, "{case:?}");
            let want: Vec<&str> = case.split('/').collect();
            let got: Vec<&str> = split_all(case.as_bytes(), b'/')
                .into_iter()
                .map(s)
                .collect();
            assert_eq!(got, want, "{case:?}");
        }
        for case in [
            "a!",
            "a!!",
            "!",
            "",
            "a.b!",
            "..a",
            "a->b?.c::d",
            "-",
            "a-b",
        ] {
            let want_macro = case.ends_with('!');
            let want: Vec<&str> = case
                .trim_end_matches('!')
                .split(['.', ':', '>', '-', '?'])
                .filter(|p| !p.is_empty())
                .collect();
            let (got, is_macro) = name_parts(case.as_bytes());
            let got: Vec<&str> = got.into_iter().map(s).collect();
            assert_eq!((got, is_macro), (want, want_macro), "{case:?}");
        }
    }

    #[test]
    fn trimming_agrees_with_str() {
        let cases = [
            "",
            " ",
            " a ",
            "\t\n a b \r\n",
            "\u{a0}x\u{2003}",
            "\u{3000}\u{85}é\u{1680}\u{2028}\u{2029}\u{202f}\u{205f}",
            "é",
            "\u{200b}x\u{200b}",
            "\u{2000}\u{200a}y",
            "  as  ",
        ];
        for case in cases {
            assert_eq!(s(trim(case.as_bytes())), case.trim(), "{case:?}");
        }
        assert_eq!(split_alias(b" a  as  b "), (&b"a"[..], Some(&b"b"[..])));
        assert_eq!(
            split_alias(b"a as b as c"),
            (&b"a"[..], Some(&b"b as c"[..]))
        );
    }

    #[test]
    fn variables_start_lowercase() {
        for case in [
            "a", "_x", "é", "ß", "client", "A", "É", "1", "", "中", "𝒶", "𝒜",
        ] {
            let want = case.starts_with(|c: char| c.is_lowercase() || c == '_');
            assert_eq!(starts_like_a_variable(case.as_bytes()), want, "{case:?}");
        }
    }

    #[test]
    fn tails() {
        assert_eq!(
            qname_tail(b"acme.Client.price", b"price"),
            Some(&b"Client.price"[..])
        );
        assert_eq!(
            qname_tail(b"Client.price", b"price"),
            Some(&b"Client.price"[..])
        );
        assert_eq!(qname_tail(b"price", b"price"), None);
        assert_eq!(qname_tail(b"xprice", b"price"), None);
        assert_eq!(qname_tail(b".price", b"price"), Some(&b".price"[..]));
        assert!(!contains_seq(b"a:b", b"::"));
        assert!(contains_seq(b"a::b", b"::"));
        assert_eq!(trim_start_byte(b"//a/", b'/'), b"a/");
        assert_eq!(rfind_byte(b"a.b.c", b'.'), Some(3));
    }
}
