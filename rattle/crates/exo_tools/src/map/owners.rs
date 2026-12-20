//! Which `CODEOWNERS` rules can apply at or below a directory.

/// A pattern as written, without its backslash escapes.
fn unescape(pattern: &str) -> String {
    let mut out = String::with_capacity(pattern.len());
    let mut chars = pattern.chars();
    loop {
        match chars.next() {
            Some('\\') => {
                if let Some(next) = chars.next() {
                    out.push(next);
                }
            }
            Some(c) => out.push(c),
            None => break,
        }
    }
    out
}

/// Whether a rule with `pattern` can match a path at or below `dir` (no slashes at its
/// ends; empty for the whole repository). A pattern without a slash before its end
/// matches at any depth. An anchored one is compared segment by segment with the
/// directory until one of them ends or the pattern says `**`.
pub fn can_apply_under(pattern: &str, dir: &str) -> bool {
    if dir.is_empty() {
        return true;
    }
    let pattern = unescape(pattern);
    if !pattern.trim_end_matches('/').contains('/') {
        return true;
    }
    let mut segments: Vec<&str> = Vec::new();
    for s in pattern.split('/') {
        if !s.is_empty() {
            segments.push(s);
        }
    }
    let mut names: Vec<&str> = Vec::new();
    for s in dir.split('/') {
        if !s.is_empty() {
            names.push(s);
        }
    }
    for (i, segment) in segments.iter().enumerate() {
        if *segment == "**" {
            return true;
        }
        let name = match names.get(i) {
            Some(name) => name,
            // The pattern goes deeper than the directory: it matches inside it.
            None => return true,
        };
        if !segment_match(segment.as_bytes(), name.as_bytes()) {
            return false;
        }
    }
    // The pattern ended at or above the directory. As a directory it covers everything
    // below; a final `*` matches files of its own level only.
    segments.last() != Some(&"*")
}

/// `*` and `?` within one path segment.
fn segment_match(pattern: &[u8], text: &[u8]) -> bool {
    let mut p = 0usize;
    let mut t = 0usize;
    let mut star: Option<(usize, usize)> = None;
    while t < text.len() {
        let here = pattern.get(p).copied();
        if here == Some(b'*') {
            star = Some((p, t));
            p += 1;
        } else if here == Some(b'?') || (here.is_some() && here == text.get(t).copied()) {
            p += 1;
            t += 1;
        } else {
            match star {
                Some((star_p, star_t)) => {
                    p = star_p + 1;
                    t = star_t + 1;
                    star = Some((star_p, star_t + 1));
                }
                None => return false,
            }
        }
    }
    while p < pattern.len() {
        if pattern.get(p).copied() != Some(b'*') {
            return false;
        }
        p += 1;
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rules_are_kept_for_the_directories_they_can_reach() {
        assert!(can_apply_under("*.rs", "src/mcp"));
        assert!(can_apply_under("docs/", "src"));
        assert!(can_apply_under("/src/", "src/mcp"));
        assert!(can_apply_under("/src/mcp/tools/", "src/mcp"));
        assert!(!can_apply_under("/docs/", "src"));
        assert!(!can_apply_under("/src/*", "src/mcp"));
        assert!(can_apply_under("/src/*", "src"));
        assert!(can_apply_under("/s?c/**/x", "src/deep/er"));
        assert!(can_apply_under("/a\\ b/c", "a b"));
        assert!(can_apply_under("/anything/", ""));
        assert!(segment_match(b"*.r?", b"a.rs") && !segment_match(b"a*b", b"ac"));
        assert!(segment_match(b"a**", b"a") && !segment_match(b"", b"a"));
    }
}
