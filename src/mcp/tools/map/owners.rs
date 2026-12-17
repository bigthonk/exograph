//! Which `CODEOWNERS` rules can apply at or below a directory.
//!
//! A repository node lists every rule of the file. A directory node lists the rules
//! whose pattern can match a path at or below the directory, still in file order, so
//! that "the last matching pattern wins" can be applied to what is listed. The check
//! reads the pattern only, never the tree: it keeps a rule that might match and drops
//! one that cannot.
//!
//! Patterns are read as GitHub documents them: gitignore syntax without `!` and without
//! character ranges.
//!
//! - A pattern with no `/` before its last character (`*.rs`, `docs/`, `*`) matches at
//!   any depth, so it can apply anywhere.
//! - Any other pattern is anchored at the top of the repository and is compared with
//!   the directory segment by segment. `*` and `?` match inside a segment, and `**`
//!   stands for any run of segments.
//! - A pattern that ends in `/*` matches the files directly inside its directory and
//!   nothing deeper.

use crate::mcp::types::OwnerRule;

/// The rules of `rules` that can apply at or below `dir` (all of them for the top of
/// the repository), in their order.
pub(super) fn rules_under(rules: Vec<OwnerRule>, dir: &str) -> Vec<OwnerRule> {
    if dir.is_empty() {
        return rules;
    }
    rules
        .into_iter()
        .filter(|rule| can_apply_under(&rule.pattern, dir))
        .collect()
}

/// A pattern as written, without the backslashes that escape a character.
fn unescape(pattern: &str) -> String {
    let mut out = String::with_capacity(pattern.len());
    let mut chars = pattern.chars();
    while let Some(c) = chars.next() {
        if c == '\\' {
            out.extend(chars.next());
        } else {
            out.push(c);
        }
    }
    out
}

/// True when `pattern` can match some path at or below `dir`.
fn can_apply_under(pattern: &str, dir: &str) -> bool {
    let pattern = unescape(pattern);
    let anchored = pattern.trim_end_matches('/').contains('/');
    if !anchored {
        return true;
    }
    let pattern: Vec<&str> = pattern.split('/').filter(|s| !s.is_empty()).collect();
    let dir: Vec<&str> = dir.split('/').filter(|s| !s.is_empty()).collect();
    for (i, segment) in pattern.iter().enumerate() {
        if *segment == "**" {
            return true;
        }
        let Some(name) = dir.get(i) else {
            // The pattern goes on below the directory.
            return true;
        };
        if !segment_match(segment.as_bytes(), name.as_bytes()) {
            return false;
        }
    }
    // The whole pattern matched the directory or one above it. That covers everything
    // below, except for `dir/*`, which matches files directly inside `dir` only.
    pattern.last() != Some(&"*")
}

/// Matches one path segment: `*` is any run of bytes, `?` any one byte.
fn segment_match(pattern: &[u8], text: &[u8]) -> bool {
    let (mut p, mut t) = (0, 0);
    let mut star: Option<(usize, usize)> = None;
    while t < text.len() {
        if p < pattern.len() && pattern[p] == b'*' {
            star = Some((p, t));
            p += 1;
        } else if p < pattern.len() && (pattern[p] == b'?' || pattern[p] == text[t]) {
            p += 1;
            t += 1;
        } else if let Some((star_p, star_t)) = star {
            p = star_p + 1;
            t = star_t + 1;
            star = Some((star_p, star_t + 1));
        } else {
            return false;
        }
    }
    pattern[p..].iter().all(|c| *c == b'*')
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn patterns_against_directories() {
        // (pattern, directory, can it apply there?)
        let cases = [
            // Not anchored: any depth.
            ("*", "src/net", true),
            ("*.rs", "src/net", true),
            ("docs/", "src/net", true),
            ("Makefile", "src", true),
            // Anchored at the top.
            ("/src/", "src", true),
            ("/src/", "src/net", true),
            ("/src", "src/net/deep", true),
            ("/src/", "srcs", false),
            ("/src/", "docs", false),
            ("/docs/", "src/net", false),
            // A `/` in the middle anchors as well.
            ("src/net/", "src/net", true),
            ("src/net/", "src", true),
            ("src/net/", "src/web", false),
            ("src/net/tcp.rs", "src/net", true),
            ("src/net/tcp.rs", "src/net/deep", false),
            // The pattern goes on below the directory.
            ("/src/net/deep/", "src", true),
            ("/src/net/*.rs", "src", true),
            ("/src/net/*.rs", "src/net", true),
            ("/src/net/*.rs", "src/web", false),
            // Wildcards inside a segment.
            ("/src/n*/", "src/net", true),
            ("/src/n?t/", "src/net", true),
            ("/src/n?t/", "src/nest", false),
            ("/s*c/*.rs", "src", true),
            ("/apps/*/config/", "apps/web/config", true),
            ("/apps/*/config/", "apps/web/src", false),
            // `**` is any run of segments.
            ("/src/**/tests/", "src/net/deep", true),
            ("**/logs", "var", true),
            ("/docs/**", "docs/api", true),
            ("/docs/**", "src", false),
            // `dir/*` is the files directly inside, and nothing deeper.
            ("docs/*", "docs", true),
            ("docs/*", "docs/api", false),
            ("/docs/*", "docs/api/v2", false),
            ("docs/*.md", "docs/a.md", true),
            // An escaped space is a space.
            ("/my\\ docs/", "my docs", true),
            ("/my\\ docs/", "my", false),
        ];
        for (pattern, dir, expected) in cases {
            assert_eq!(
                can_apply_under(pattern, dir),
                expected,
                "{pattern:?} under {dir:?}"
            );
        }
    }

    #[test]
    fn rules_keep_their_order() {
        let rule = |pattern: &str, owner: &str| OwnerRule {
            pattern: pattern.into(),
            owners: if owner.is_empty() {
                vec![]
            } else {
                vec![owner.into()]
            },
        };
        let rules = vec![
            rule("*", "@all"),
            rule("/docs/", "@writers"),
            rule("/src/", "@dev"),
            rule("/src/net/", "@net"),
            rule("/src/net/vendor/", ""),
            rule("*.md", "@writers"),
        ];
        let patterns = |dir: &str| -> Vec<String> {
            rules_under(rules.clone(), dir)
                .into_iter()
                .map(|r| r.pattern)
                .collect()
        };
        assert_eq!(patterns("").len(), 6, "the repository lists every rule");
        assert_eq!(
            patterns("src/net"),
            ["*", "/src/", "/src/net/", "/src/net/vendor/", "*.md"]
        );
        assert_eq!(patterns("docs/api"), ["*", "/docs/", "*.md"]);
        assert_eq!(patterns("tools"), ["*", "*.md"]);
        // A rule without owners stays: it takes owners away.
        assert!(
            rules_under(rules.clone(), "src/net/vendor")
                .iter()
                .any(|r| r.owners.is_empty())
        );
    }

    #[test]
    fn segments() {
        let m = |p: &str, t: &str| segment_match(p.as_bytes(), t.as_bytes());
        assert!(m("", ""));
        assert!(m("*", ""));
        assert!(m("*", "anything"));
        assert!(m("a*c", "abc") && m("a*c", "ac") && m("a*c", "abbbc"));
        assert!(!m("a*c", "abd"));
        assert!(m("*.rs", "lib.rs") && !m("*.rs", "lib.rss"));
        assert!(m("?", "a") && !m("?", "") && !m("?", "ab"));
        assert!(m("**", "x"));
        assert!(!m("abc", "ab") && !m("ab", "abc"));
        assert_eq!(unescape("a\\ b\\\\c\\"), "a b\\c");
    }
}
