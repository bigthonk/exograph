//! Fuzz target `search_patterns` (audit P1, check 1.10 run B): what a `search` (and a
//! `history` pickaxe) does with its `query`, and what every tool does with a `path` or
//! `repo` glob, through the public functions the tools call:
//! `exo_text::plan::Pattern`, `exo_search::Matcher`,
//! `exo_text::plan::plan` (the trigram requirement the index narrows by),
//! `exo_history::glob::path_glob_match`, `path_glob_prefix` and `repo_glob_match`.
//!
//! Input: byte 0 picks the mode (words, literal, regex) and case sensitivity; the rest
//! is split at NUL bytes into the query, a text (a file's content), a glob and a path,
//! each read as UTF-8 with replacement.
//!
//! The oracle, beyond "no panic, no hang, no stack overflow":
//! - plan soundness: when the matcher finds the text matching, the text satisfies the
//!   trigram plan (`TrigramQuery::accepts`). A plan the text fails hides a real hit;
//! - the plan has at most `MAX_TERMS` trigrams;
//! - the fast whole-text matcher and the line-by-line definition agree
//!   (`match_text` == `match_by_line`);
//! - case-sensitive literal: a match exactly when some line contains the query;
//!   case-sensitive words: a match exactly when every word is in some line;
//! - `path_glob_match` agrees with a direct recursive reading of tools-v2.json's
//!   `PathGlob` written here; a matched path lies under `path_glob_prefix`;
//! - `repo_glob_match` agrees with a direct reading of `Repos`.
#![no_main]

use exo_cli::status::repo_glob_match;
use exo_history::glob::{path_glob_match, path_glob_prefix};
use exo_search::Matcher;
use exo_text::plan::plan;
use exo_text::plan::{Pattern, SearchMode};
use exo_text::trigram::MAX_TERMS;
use libfuzzer_sys::fuzz_target;

fn segments(s: &str) -> Vec<&str> {
    s.split('/')
        .filter(|seg| !seg.is_empty() && *seg != ".")
        .collect()
}

/// `*` inside one segment: matches any run of bytes, other bytes match themselves.
/// Dynamic programming over (pattern position, text position), so no input is slow.
fn segment_ref(p: &[u8], t: &[u8]) -> bool {
    // ok[j]: p[..i] matches t[..j].
    let mut ok = vec![false; t.len() + 1];
    ok[0] = true;
    for &c in p {
        let mut next = vec![false; t.len() + 1];
        for j in 0..=t.len() {
            next[j] = if c == b'*' {
                ok[j] || (j > 0 && next[j - 1])
            } else {
                j > 0 && ok[j - 1] && t[j - 1] == c
            };
        }
        ok = next;
    }
    ok[t.len()]
}

/// The whole pattern against the whole of `path`: `**` takes any number of segments.
/// The same dynamic programming, over segments.
fn whole_ref(p: &[&str], path: &[&str]) -> bool {
    let mut ok = vec![false; path.len() + 1];
    ok[0] = true;
    for seg in p {
        let mut next = vec![false; path.len() + 1];
        for j in 0..=path.len() {
            next[j] = if *seg == "**" {
                ok[j] || (j > 0 && next[j - 1])
            } else {
                j > 0 && ok[j - 1] && segment_ref(seg.as_bytes(), path[j - 1].as_bytes())
            };
        }
        ok = next;
    }
    ok[path.len()]
}

/// `PathGlob`: matches the whole path or any leading run of its segments.
fn path_glob_ref(pattern: &str, path: &str) -> bool {
    let p = segments(pattern);
    let s = segments(path);
    (0..=s.len()).any(|n| whole_ref(&p, &s[..n]))
}

fn repo_glob_ref(pattern: &str, id: &str) -> bool {
    let (p, r) = (segments(pattern), segments(id));
    p.len() == r.len()
        && p.iter()
            .zip(&r)
            .all(|(a, b)| segment_ref(a.as_bytes(), b.as_bytes()))
}

fn check_pattern(pattern: &Pattern, text: &str) {
    let planned = plan(pattern);
    assert!(
        planned.terms() <= MAX_TERMS,
        "plan of {} terms for {pattern:?}",
        planned.terms()
    );
    let Ok(matcher) = Matcher::new(pattern) else {
        return;
    };
    let fast = matcher.match_text(text);
    let slow = exo_text::verify::match_by_line(&matcher, text);
    assert_eq!(
        fast, slow,
        "match_text and match_by_line differ for {pattern:?} on {text:?}"
    );
    if slow.is_some() {
        assert!(
            planned.accepts(text),
            "the text matches {pattern:?} but fails its trigram plan {planned:?}: {text:?}"
        );
    }
    if pattern.case_sensitive {
        let lines: Vec<&str> = text.lines().collect();
        let expected = match pattern.mode {
            SearchMode::Literal => Some(lines.iter().any(|l| l.contains(pattern.query.as_str()))),
            SearchMode::Words => Some(
                pattern
                    .query
                    .split_whitespace()
                    .all(|w| lines.iter().any(|l| l.contains(w))),
            ),
            SearchMode::Regex => None,
        };
        if let Some(expected) = expected {
            assert_eq!(slow.is_some(), expected, "{pattern:?} on {text:?}");
        }
    }
}

fuzz_target!(|data: &[u8]| {
    let Some((&flags, rest)) = data.split_first() else {
        return;
    };
    let mut parts = rest.split(|b| *b == 0);
    let mut next = || String::from_utf8_lossy(parts.next().unwrap_or_default()).into_owned();
    let (query, text, glob, path) = (next(), next(), next(), next());

    let mode = [SearchMode::Words, SearchMode::Literal, SearchMode::Regex][usize::from(flags % 3)];
    let pattern = Pattern {
        query,
        mode,
        case_sensitive: flags & 0x80 != 0,
    };
    check_pattern(&pattern, &text);

    // The reference is quadratic and runs once per leading run: keep it fast.
    if glob.len() <= 512 && path.len() <= 512 {
        let got = path_glob_match(&glob, &path);
        assert_eq!(
            got,
            path_glob_ref(&glob, &path),
            "path_glob_match({glob:?}, {path:?})"
        );
        if got {
            let prefix = segments_owned(&path_glob_prefix(&glob));
            let segs = segments_owned(&path);
            // A directory glob matches what lies under it, so the prefix may be longer
            // than the path only when the path is a leading run of it.
            let n = prefix.len().min(segs.len());
            assert_eq!(
                prefix[..n],
                segs[..n],
                "path {path:?} is not under the prefix of {glob:?}"
            );
        }
        assert_eq!(
            repo_glob_match(&glob, &path),
            repo_glob_ref(&glob, &path),
            "repo_glob_match({glob:?}, {path:?})"
        );
    } else {
        let _ = path_glob_match(&glob, &path);
        let _ = repo_glob_match(&glob, &path);
        let _ = path_glob_prefix(&glob);
    }
});

fn segments_owned(s: &str) -> Vec<String> {
    segments(s).into_iter().map(str::to_string).collect()
}
