//! `PathGlob` of tools-v2.json, ported from the reference's `src/util.rs`: `*` matches
//! inside a segment, `**` across segments, and a directory path matches everything
//! under it. Matching is case-sensitive, and nothing but `*` is special.
//!
//! A pattern matches when it matches the whole path or any leading run of its
//! segments: `src` matches `src/a/b.rs`, and `src/*.rs` matches `src/a.rs`. `*.rs`
//! matches only at the top level; `**/*.rs` at any depth.

/// The longest `PathGlob` a tool takes, in characters (tools-v2.json).
pub const PATH_GLOB_MAX_CHARS: usize = 1024;
/// The most segments of a `PathGlob` a tool takes.
pub const PATH_GLOB_MAX_SEGMENTS: usize = 64;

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

#[cfg(test)]
mod tests {
    use super::*;

    /// Every split of the path tried for every `**`: right, and exponential.
    fn by_trying(pattern: &str, path: &str) -> bool {
        fn go(pat: &[&str], path: &[&str], depth: usize) -> bool {
            assert!(depth < 64);
            match pat.split_first() {
                None => true,
                Some((&"**", rest)) => {
                    (0..=path.len()).any(|skip| go(rest, &path[skip..], depth + 1))
                }
                Some((seg, rest)) => match path.split_first() {
                    Some((first, tail)) => {
                        segment_match(seg.as_bytes(), first.as_bytes()) && go(rest, tail, depth + 1)
                    }
                    None => false,
                },
            }
        }
        go(&segments(pattern), &segments(path), 0)
    }

    #[test]
    fn a_glob_of_many_double_stars_is_matched_in_no_time_and_as_before() {
        let pattern = format!("{}zzz", "**/".repeat(30));
        let deep = "a/b/c/d/e/f/g/h/i/j/k/l/m/n/o/p/q/r/s/t.rs";
        for _ in 0..1000 {
            assert!(!path_glob_match(&pattern, deep));
        }
        assert!(path_glob_match(&format!("{}t.rs", "**/".repeat(30)), deep));

        let parts = ["**", "*", "a", "b", "a*", "*.rs", "x.rs"];
        let names = ["a", "b", "ab", "x.rs", "c"];
        let mut patterns: Vec<String> = vec![String::new()];
        let mut paths: Vec<String> = vec![String::new()];
        for _ in 0..3 {
            let longer: Vec<String> = patterns
                .iter()
                .flat_map(|p| parts.iter().map(move |s| format!("{p}/{s}")))
                .collect();
            patterns.extend(longer);
            patterns.sort();
            patterns.dedup();
        }
        for _ in 0..4 {
            let longer: Vec<String> = paths
                .iter()
                .flat_map(|p| names.iter().map(move |s| format!("{p}/{s}")))
                .collect();
            paths.extend(longer);
            paths.sort();
            paths.dedup();
        }
        for pattern in &patterns {
            for path in &paths {
                assert_eq!(
                    path_glob_match(pattern, path),
                    by_trying(pattern, path),
                    "{pattern:?} against {path:?}"
                );
            }
        }
    }

    #[test]
    fn a_compiled_glob_answers_every_path_as_a_fresh_one() {
        let paths = [
            "src/a/mod.rs",
            "lib/mod.rs",
            "src/mod.rs",
            "src",
            "src/a/b/c/mod.rs",
            "",
        ];
        for pattern in ["src/**/mod.rs", "**/*.rs", "src", "*/mod.rs", "./src//a"] {
            let glob = PathGlob::new(pattern);
            for _ in 0..2 {
                for path in paths {
                    assert_eq!(
                        glob.matches(path),
                        PathGlob::new(pattern).matches(path),
                        "{pattern} {path}"
                    );
                }
            }
        }
        assert_eq!(path_glob_segments("./src//a/**/"), 3);
    }

    #[test]
    fn path_globs() {
        assert!(path_glob_match("src/price.rs", "src/price.rs"));
        assert!(path_glob_match("src", "src/a/b.rs"));
        assert!(path_glob_match("src/", "src/a/b.rs"));
        assert!(path_glob_match("./src", "src/a.rs"));
        assert!(!path_glob_match("src", "srcs/a.rs"));
        assert!(!path_glob_match("src/a/b.rs", "src/a"));
        assert!(path_glob_match("src/*.rs", "src/a.rs"));
        assert!(!path_glob_match("src/*.rs", "src/a/b.rs"));
        assert!(path_glob_match("*.rs", "main.rs"));
        assert!(!path_glob_match("*.rs", "src/main.rs"));
        assert!(path_glob_match("src/*/mod.rs", "src/git/mod.rs"));
        assert!(path_glob_match("src/a*b*c", "src/aXbYc"));
        assert!(!path_glob_match("src/a*b*c", "src/aXbY"));
        assert!(
            path_glob_match("src/*", "src/a/b.rs"),
            "a directory match covers its files"
        );
        assert!(path_glob_match("**/*.rs", "main.rs"));
        assert!(path_glob_match("**/*.rs", "a/b/c/main.rs"));
        assert!(path_glob_match("src/**/mod.rs", "src/mod.rs"));
        assert!(path_glob_match("src/**/mod.rs", "src/a/b/mod.rs"));
        assert!(!path_glob_match("src/**/mod.rs", "lib/a/mod.rs"));
        assert!(path_glob_match("**", "anything/at/all"));
        assert!(!path_glob_match("SRC", "src/a.rs"));
        assert!(!path_glob_match("src/?.rs", "src/a.rs"));
        assert!(path_glob_match("src/[a].rs", "src/[a].rs"));
        assert!(path_glob_match("", "anything"), "no segments: everything");
    }
}
