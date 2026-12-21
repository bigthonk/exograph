//! `PathGlob` of tools-v2.json over changed paths: `*` matches inside a segment, `**`
//! across segments, and a directory path matches everything under it.
//!
//! The same code as `exo_search/src/glob.rs` (a port of the reference's `src/util.rs`),
//! copied so that the history model does not depend on the search crate; both belong in
//! a shared crate once one exists. `path_glob_prefix` is ported here.

/// Matches one path segment against a pattern in which `*` stands for any run of
/// bytes, possibly empty.
pub fn segment_match(pattern: &[u8], text: &[u8]) -> bool {
    let mut p = 0;
    let mut t = 0;
    let mut star: Option<(usize, usize)> = None;
    while t < text.len() {
        if p < pattern.len() && pattern[p] == b'*' {
            star = Some((p, t));
            p += 1;
        } else if p < pattern.len() && pattern[p] == text[t] {
            p += 1;
            t += 1;
        } else {
            match star {
                Some((sp, st)) => {
                    p = sp + 1;
                    t = st + 1;
                    star = Some((sp, st + 1));
                }
                None => return false,
            }
        }
    }
    while p < pattern.len() {
        if pattern[p] != b'*' {
            return false;
        }
        p += 1;
    }
    true
}

/// The segments of a path or a pattern: the runs between `/`, without the empty ones
/// and without `.`.
pub fn segments(s: &str) -> Vec<&str> {
    let bytes = s.as_bytes();
    let mut out: Vec<&str> = Vec::new();
    let mut start = 0;
    let mut i = 0;
    while i <= bytes.len() {
        if i == bytes.len() || bytes[i] == b'/' {
            // Both ends are at a `/` or at an end of the string: character boundaries.
            let segment = s.get(start..i).unwrap_or("");
            if !segment.is_empty() && segment != "." {
                out.push(segment);
            }
            start = i + 1;
        }
        i += 1;
    }
    out
}

/// The number of segments of a `PathGlob`, as [`PathGlob`] counts them.
pub fn path_glob_segments(pattern: &str) -> usize {
    segments(pattern).len()
}

/// A pattern split once, to be matched against any number of paths. The work of one
/// match is the number of pattern segments times the number of path segments.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PathGlob {
    /// The segments, with several `**` in a row as one.
    pat: Vec<String>,
}

fn settle(pat: &[String], at: &mut [bool]) {
    for i in 0..pat.len() {
        if at[i] && pat[i] == "**" {
            at[i + 1] = true;
        }
    }
}

impl PathGlob {
    pub fn new(pattern: &str) -> PathGlob {
        let mut pat: Vec<String> = Vec::new();
        for segment in segments(pattern) {
            let repeated = segment == "**" && pat.last().map(String::as_str) == Some("**");
            if !repeated {
                pat.push(String::from(segment));
            }
        }
        PathGlob { pat }
    }

    /// True when the glob matches `path`.
    pub fn matches(&self, path: &str) -> bool {
        let pat = &self.pat;
        let done = pat.len();
        // `at[i]`: the first `i` pattern segments can match the path segments read so
        // far. A `**` may match nothing, so reaching it also reaches the one after it.
        let mut at = vec![false; done + 1];
        at[0] = true;
        settle(pat, &mut at);
        let mut next = vec![false; done + 1];
        for segment in segments(path) {
            // The whole pattern matched a leading run of segments: a directory matches
            // everything under it.
            if at[done] {
                return true;
            }
            for reached in next.iter_mut() {
                *reached = false;
            }
            let mut any = false;
            for i in 0..done {
                if !at[i] {
                    continue;
                }
                if pat[i] == "**" {
                    next[i] = true;
                    any = true;
                } else if segment_match(pat[i].as_bytes(), segment.as_bytes()) {
                    next[i + 1] = true;
                    any = true;
                }
            }
            if !any {
                return false;
            }
            settle(pat, &mut next);
            core::mem::swap(&mut at, &mut next);
        }
        at[done]
    }
}

/// [`PathGlob::matches`] for one path.
pub fn path_glob_match(pattern: &str, path: &str) -> bool {
    PathGlob::new(pattern).matches(path)
}


/// The directory prefix of a `PathGlob` that holds no wildcard, without a trailing slash:
/// `src/net` for `src/net/*/mod.rs`, and the empty string for `**/*.rs`. Every path the
/// glob matches is this prefix or lies under it, so an index can narrow by it first.
pub fn path_glob_prefix(pattern: &str) -> String {
    let mut out = String::new();
    for segment in segments(pattern) {
        if segment.contains('*') {
            break;
        }
        if !out.is_empty() {
            out.push('/');
        }
        out.push_str(segment);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn globs_match_as_the_reference_documents() {
        assert!(path_glob_match("src", "src/a/b.rs"));
        assert!(path_glob_match("src/*.rs", "src/a.rs"));
        assert!(!path_glob_match("src/*.rs", "src/a/b.rs"));
        assert!(!path_glob_match("*.rs", "src/a.rs"));
        assert!(path_glob_match("**/*.rs", "src/a.rs"));
        assert!(path_glob_match("**/*.rs", "a.rs"));
        assert!(path_glob_match("./src//a.rs", "src/a.rs"));
        assert!(!path_glob_match("src/a", "src/ab"));
        assert!(path_glob_match("", "anything"));
    }

    #[test]
    fn prefixes_stop_at_the_first_wildcard() {
        assert_eq!(path_glob_prefix("src/net/*/mod.rs"), "src/net");
        assert_eq!(path_glob_prefix("**/*.rs"), "");
        assert_eq!(path_glob_prefix("/src//a.rs"), "src/a.rs");
        assert_eq!(path_glob_prefix("*"), "");
        assert_eq!(path_glob_prefix(""), "");
    }
}
