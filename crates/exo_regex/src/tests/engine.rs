//! The matcher and the API: the reference's own patterns, time bounds, limits.

use std::time::{Duration, Instant};

use super::{Rng, build, search_regex, spans};
use crate::{Config, ErrorKind, Regex, RegexBuilder, Scratch, escape};

// ---- the patterns of the Rust reference's tests

/// src/text/mod.rs, `patterns_compile_per_mode`.
#[test]
fn reference_patterns_per_mode() {
    let text = "struct Quote;\nFn Price(a.b) {}\n";
    let literal = search_regex(&escape("price(a.b)"), false);
    assert_eq!(literal.as_str(), r"price\(a\.b\)");
    assert!(
        literal.is_match(text),
        "the dot and the brackets are literal, the case is folded"
    );
    assert!(!literal.is_match("price(aXb)"));
    assert!(!search_regex(&escape("price(a.b)"), true).is_match(text));

    let regex = search_regex("^fn price", false);
    assert_eq!(
        regex.find(text).map(|m| m.start()),
        Some(14),
        "^ matches at a line start"
    );
    assert!(build("(unclosed", 3).is_err());

    for word in ["quote", "price"] {
        assert!(search_regex(&escape(word), false).is_match(text));
    }
}

/// The lines of `text` (cut as `str::lines` cuts) on which the expression matches,
/// numbered from 1: how src/text/verify.rs applies an expression.
fn matching_lines(regex: &Regex, text: &str) -> Vec<u32> {
    let mut out = Vec::new();
    let mut scratch = Scratch::new();
    for (index, line) in text.lines().enumerate() {
        if regex.is_match_with(&mut scratch, line) {
            out.push(index as u32 + 1);
        }
    }
    out
}

/// src/text/verify.rs: `literal_lines`, `a_match_never_spans_lines`,
/// `regex_anchors_are_line_ends_and_a_carriage_return_is_not_text`.
#[test]
fn reference_line_matching() {
    let text = "fn price() {}\r\n\nstruct Quote;\n  let price = quote(price);\nlast price";
    assert_eq!(
        matching_lines(&search_regex("price", true), text),
        [1, 4, 5]
    );
    assert_eq!(matching_lines(&search_regex("QUOTE", false), text), [3, 4]);
    assert_eq!(
        matching_lines(&search_regex("QUOTE", true), text),
        [] as [u32; 0]
    );
    assert_eq!(
        matching_lines(&search_regex(r"Quote;\s+let", true), text),
        [] as [u32; 0]
    );
    assert_eq!(
        matching_lines(&search_regex(r"[^x]+", true), "ab\ncd\n"),
        [1, 2]
    );
    assert_eq!(matching_lines(&search_regex(r"\{\}$", true), text), [1]);
    assert_eq!(matching_lines(&search_regex(r"^$", true), text), [2]);
    assert_eq!(matching_lines(&search_regex(r"^\s+let", true), text), [4]);
    assert_eq!(matching_lines(&search_regex(r"\Alast", true), text), [5]);
    assert_eq!(
        matching_lines(&search_regex("x*", true), "a\n\nb"),
        [1, 2, 3]
    );
    assert_eq!(
        matching_lines(&search_regex("x*", true), ""),
        [] as [u32; 0]
    );
    assert_eq!(
        matching_lines(&search_regex(&escape("a\rb"), true), "a\rb\nab\r\n"),
        [1]
    );
}

/// The whole-text search of src/text/verify.rs (`match_whole`): `find_at` from the
/// start of each line gives the same lines as matching line by line, for a literal.
#[test]
fn reference_whole_text_search_with_find_at() {
    let text = "fn price() {}\r\n\nstruct Quote;\n  let price = quote(price);\nlast price";
    let regex = search_regex(&escape("price"), false);
    let bytes = text.as_bytes();
    let mut lines: Vec<u32> = Vec::new();
    let mut at = 0usize;
    let mut line = 1u32;
    let mut counted = 0usize;
    while at <= text.len() {
        let m = match regex.find_at(text, at) {
            Some(m) => m,
            None => break,
        };
        for b in &bytes[counted..m.start()] {
            if *b == b'\n' {
                line += 1;
            }
        }
        lines.push(line);
        match bytes[m.start()..].iter().position(|b| *b == b'\n') {
            Some(offset) => {
                at = m.start() + offset + 1;
                counted = at;
                line += 1;
            }
            None => break,
        }
    }
    assert_eq!(lines, matching_lines(&regex, text));
    assert_eq!(lines, [1, 4, 5]);
}

/// src/history/search.rs (`match_message`), tests/tool_history.rs, tests/tool_search.rs
/// and the audit tests: each pattern with a line it must and a line it must not match.
#[test]
fn reference_search_patterns() {
    let cases: &[(&str, &str, &str)] = &[
        ("^rounding", "Rounding fix", "fix rounding"),
        (r"price\s+The", "price   the rule", "price-The"),
        ("ROUNDING_[A-Z]+$", "const rounding_marker", "ROUNDING_ 1"),
        (r"^\s+\d+$", "    42", "x 42"),
        ("(?i)rounding_marker", "ROUNDING_MARKER", "rounding marker"),
        (r"^m\d Alex", "m4 Alex said", "am4 Alex"),
        (r"pub fn \w+\(", "pub fn price(", "pub fn ("),
        (r"\bround", "to round_up", "around"),
        ("The .*word rule", "the three-word rule", "the word"),
        ("pri.e", "PRICE", "prie"),
        ("pr.ce", "prXce", "prce"),
        (r"fn\s+price", "fn  price", "fnprice"),
        ("mk[0-9][a-z]+", "mk7abc", "mkabc"),
        ("^- ", "- item", " - item"),
        ("(?i)LEDGER", "ledger", "ledge"),
        (r"\[\[|code://|\(by:", "see [[Note]]", "[x] (by claude)"),
        (".", "x", ""),
        (".*", "", "\n"),
        (r"pri\x63e", "price", "pri\\x63e"),
        (r"pri\u{63}e", "price", "prie"),
        (
            "(?x) round _to _cents",
            "round_to_cents",
            "round _to _cents",
        ),
        (r"[[:alpha:]]+_to_cents", "round_to_cents", "1_to_cents"),
        (
            r"\b{start}round_to_cents\b{end}",
            "x round_to_cents y",
            "xround_to_cents",
        ),
        (r"(?i)ROUND_TO_CENTS", "round_to_cents", "round to cents"),
        (
            r"(?:round|square)_to_(?P<unit>cents)",
            "square_to_cents",
            "cube_to_cents",
        ),
        (
            "round_to_c(?-u:\\x65)nts",
            "round_to_cents",
            "round_to_c\\x65nts",
        ),
        ("\u{212A}ELVIN", "kelvin", "elvin"),
    ];
    for (pattern, yes, no) in cases {
        let regex = search_regex(pattern, false);
        assert!(regex.is_match(yes), "{pattern:?} on {yes:?}");
        if !(*pattern == ".*" || no.is_empty()) {
            assert!(!regex.is_match(no), "{pattern:?} on {no:?}");
        }
    }
    assert!(!search_regex(".", false).is_match(""));
    assert!(search_regex(".*", false).is_match(""));
}

/// The `pattern` keywords of docs/contract/tools-v2.json, used by src/mcp/schema.rs
/// with `Regex::new` and `is_match`: a search unless anchored, as in JSON Schema.
#[test]
fn reference_schema_patterns() {
    let cases: &[(&str, &[&str], &[&str])] = &[
        (
            "^(org|(team|person|agent)/[a-z0-9][a-z0-9-]*)$",
            &["org", "team/core", "agent/a-1"],
            &["orgs", "team/", "team/-a", "Team/core", "org\n"],
        ),
        (
            "^[0-9a-f]{8}$",
            &["0123abcd"],
            &["0123abc", "0123abcde", "0123ABCD"],
        ),
        ("^[0-9a-f]{12}$", &["0123456789ab"], &["0123456789a"]),
        (r"\.md$", &["a.md", "x/y.md"], &["a.md ", "amd", "a.md\n"]),
        (
            "^sha256:[0-9a-f]{64}$",
            &["sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"],
            &[
                "sha256:0123",
                "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdeg",
            ],
        ),
        (
            "^[a-z][a-z0-9_-]*$",
            &["decision", "a_b-1"],
            &["1a", "A", ""],
        ),
        (
            r"^(m[0-9]+|[0-9]{4}-[0-9]{2}-[0-9]{2}|p\.[0-9]+)$",
            &["m4", "2026-11-28", "p.12"],
            &["m", "2026-11-2", "p12", "m4 "],
        ),
        (
            "^[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?$",
            &["2026", "2026-11", "2026-11-28"],
            &["2026-", "2026-1", "26"],
        ),
        ("^[a-z][a-z0-9_]*$", &["kind_1"], &["Kind", "k-1"]),
        (
            "^[a-z0-9._-]+/[A-Za-z0-9._:-]+$",
            &["anthropic/claude-fable-5-2", "a/B:1"],
            &["a", "/b", "A/b"],
        ),
        (
            "^code://",
            &["code://github.com/x"],
            &["xcode://", " code://"],
        ),
    ];
    for (pattern, yes, no) in cases {
        let regex = match Regex::new(pattern) {
            Ok(regex) => regex,
            Err(e) => panic!("{pattern}: {e}"),
        };
        for text in *yes {
            assert!(regex.is_match(text), "{pattern} on {text:?}");
        }
        for text in *no {
            assert!(!regex.is_match(text), "{pattern} on {text:?}");
        }
    }
    assert!(
        Regex::new("(").is_err(),
        "a schema pattern that does not compile"
    );
}

/// tests/audit_p1_10b.rs, `malformed_and_extreme_regexes_are_refused_or_answered_quickly`:
/// which of the fuzzer's favourites compile is the `regex` crate's answer.
#[test]
fn reference_malformed_and_extreme_patterns() {
    let deep = "(".repeat(300) + &")".repeat(300);
    let cases: &[(&str, bool)] = &[
        (deep.as_str(), false),
        ("a{4294967296}", false),
        ("a{2,1}", false),
        ("[a-", false),
        ("\\", false),
        ("(?P<>a)", false),
        ("(?<n>a)(?<n>b)", false),
        ("\u{0}", true),
        ("a\u{0}b", true),
        ("*", false),
        ("+?", false),
        ("{", false),
        ("(?z)", false),
        ("\\p{NoSuchClass}", false),
        ("x{0}", true),
        ("^$", true),
        ("(|)", true),
    ];
    let started = Instant::now();
    for (pattern, compiles) in cases {
        let built = build(pattern, 3);
        assert_eq!(built.is_ok(), *compiles, "{pattern:?}");
        if let Ok(regex) = built {
            let _ = regex.is_match("fn price() {}");
            let _ = regex.is_match("");
        }
    }
    assert!(search_regex("a\u{0}b", true).is_match("xa\u{0}by"));
    assert!(search_regex("x{0}", true).is_match("abc"));
    assert!(started.elapsed() < Duration::from_secs(5));
    // tests/audit_p0_07r.rs: 2,045 nested groups fit in the server's 4,096-byte query
    // and are refused, as the regex crate refuses them, without a deep recursion.
    let nested = "(".repeat(2045) + "price" + &")".repeat(2045);
    assert!(nested.len() <= 4096);
    match Regex::new(&nested) {
        Ok(_) => panic!("2,045 nested groups compiled"),
        Err(e) => assert_eq!(*e.kind(), ErrorKind::NestLimitExceeded(250)),
    }
}

// ---- linear time

fn assert_quick(pattern: &str, text: &str, expected: Option<(usize, usize)>) {
    let regex = match Regex::new(pattern) {
        Ok(regex) => regex,
        Err(e) => panic!("{pattern}: {e}"),
    };
    let started = Instant::now();
    let found = regex.find(text).map(|m| (m.start(), m.end()));
    assert_eq!(found, expected, "{pattern}");
    assert_eq!(regex.is_match(text), expected.is_some(), "{pattern}");
    let took = started.elapsed();
    assert!(took < Duration::from_secs(10), "{pattern} took {took:?}");
}

/// Patterns that take a backtracking matcher exponential or quadratic time.
#[test]
fn pathological_patterns_finish_quickly() {
    let n = 20_000;
    let a = "a".repeat(n);
    assert_quick("(a*)*b", &a, None);
    assert_quick("(a|aa)+$", &a, Some((0, n)));
    let a_then_b = a.clone() + "b";
    assert_quick("(a|aa)+$", &a_then_b, None);
    assert_quick("(a*)*b", &a_then_b, Some((0, n + 1)));
    assert_quick("^(a+)+$", &a_then_b, None);
    assert_quick("(a+)+$", &a, Some((0, n)));
    assert_quick("(x+x+)+y", &"x".repeat(n), None);
    assert_quick("(a|a)*c", &a, None);
    assert_quick("(.*)*=.*", &a, None);
    assert_quick(r"(\w+\s?)+$", &("word ".repeat(n / 5) + "!"), None);
    assert_quick("(?i)(a|A)*b", &a, None);
    assert_quick(".*.*.*.*x", &a, None);
    assert_quick("(a?){30}a{30}", &"a".repeat(30), Some((0, 30)));
    // a?^k a^k on a^k, the textbook case, at a size no backtracker finishes.
    let k = 200;
    let pattern = "a?".repeat(k) + &"a".repeat(k);
    assert_quick(&pattern, &"a".repeat(k), Some((0, k)));
    // An empty loop body.
    assert_quick("(|a)*b", &a, None);
    assert_quick("(a*)+$", &a_then_b, Some((n + 1, n + 1)));
}

/// The work of a search is bounded by the size of the program times the length of the
/// text: doubling the text about doubles the time, for the largest program allowed.
#[test]
fn a_large_program_is_still_linear_in_the_text() {
    let regex = match Regex::new("(a|b|ab|ba|aa|bb){1,400}c") {
        Ok(regex) => regex,
        Err(e) => panic!("{e}"),
    };
    assert!(regex.program_len() <= crate::DEFAULT_PROGRAM_LIMIT);
    let text = "ab".repeat(2_000);
    let started = Instant::now();
    assert!(!regex.is_match(&text));
    assert!(started.elapsed() < Duration::from_secs(20));
}

// ---- limits

#[test]
fn limits_are_errors() {
    // Length of the pattern.
    let long = "a".repeat(crate::DEFAULT_PATTERN_LIMIT + 1);
    match Regex::new(&long) {
        Ok(_) => panic!("a pattern over the limit compiled"),
        Err(e) => {
            assert_eq!(
                *e.kind(),
                ErrorKind::PatternTooLong(crate::DEFAULT_PATTERN_LIMIT)
            );
            assert!(e.to_string().len() < 100, "the pattern is not repeated");
        }
    }
    assert!(RegexBuilder::new("abcd").pattern_limit(3).build().is_err());
    assert!(RegexBuilder::new("abc").pattern_limit(3).build().is_ok());

    // Nesting: 250 levels, counted as the regex crate counts them.
    let nest = |n: usize| "(".repeat(n) + "a" + &")".repeat(n);
    assert!(Regex::new(&nest(250)).is_ok());
    match Regex::new(&nest(251)) {
        Ok(_) => panic!("251 nested groups compiled"),
        Err(e) => assert_eq!(*e.kind(), ErrorKind::NestLimitExceeded(250)),
    }
    assert!(Regex::new(&("a".to_string() + &"*".repeat(250))).is_ok());
    assert!(Regex::new(&("a".to_string() + &"*".repeat(251))).is_err());
    assert!(Regex::new(&("[".repeat(250) + "a" + &"]".repeat(250))).is_ok());
    assert!(Regex::new(&("[".repeat(251) + "a" + &"]".repeat(251))).is_err());
    assert!(Regex::new(&("[a".to_string() + &"--b".repeat(249) + "]")).is_ok());
    assert!(Regex::new(&("[a".to_string() + &"--b".repeat(250) + "]")).is_err());
    assert!(RegexBuilder::new("((a))").nest_limit(1).build().is_err());
    assert!(RegexBuilder::new("(a)").nest_limit(1).build().is_ok());
    assert!(RegexBuilder::new("a").nest_limit(0).build().is_ok());
    assert!(
        RegexBuilder::new("ab").nest_limit(0).build().is_err(),
        "a concatenation nests"
    );

    // Repetition counts and the size of the program.
    for pattern in [
        "a{100000}",
        "(a{1000}){1000}",
        "((a{100}){100}){100}",
        "a{4294967295}",
        "(?:a{0,4294967295}){2}",
        r"\w{20001}",
        "(a|b){0,30000}",
        "(a*){4294967295}",
    ] {
        let started = Instant::now();
        match Regex::new(pattern) {
            Ok(_) => panic!("{pattern} compiled"),
            Err(e) => {
                assert_eq!(
                    *e.kind(),
                    ErrorKind::ProgramTooBig(crate::DEFAULT_PROGRAM_LIMIT)
                );
                assert_eq!(
                    e.to_string(),
                    "Compiled regex exceeds size limit of 20000 instructions."
                );
            }
        }
        assert!(started.elapsed() < Duration::from_secs(5), "{pattern}");
    }
    assert!(Regex::new("a{4294967296}").is_err(), "a count over 32 bits");
    assert!(RegexBuilder::new("abc").program_limit(3).build().is_err());
    assert!(RegexBuilder::new("abc").program_limit(4).build().is_ok());
    let big = RegexBuilder::new("a{100000}")
        .program_limit(200_000)
        .build();
    assert!(big.is_ok(), "the limit can be raised");

    // Repeating nothing costs nothing, however often.
    for pattern in [
        "(){1000}{1000}{1000}{1000}",
        "(?:){4294967295}",
        "(?:(?:)*)+{9999}",
        "(?i){3}x",
    ] {
        let started = Instant::now();
        if let Ok(regex) = Regex::new(pattern) {
            assert!(regex.program_len() < 10, "{pattern}");
        }
        assert!(started.elapsed() < Duration::from_secs(2), "{pattern}");
    }
    assert_eq!(
        spans(&Regex::new("(){1000}{1000}").unwrap(), "ab"),
        [(0, 0), (1, 1), (2, 2)]
    );
}

/// The server's own bound is 4,096 bytes. Whatever fits in the engine's bound and is
/// hostile is refused or compiled without a panic, a deep recursion or a long wait.
#[test]
fn hostile_patterns_do_not_panic() {
    let started = Instant::now();
    for piece in [
        "(a|", "[", "\\", "a{", "(", "(?:", "[^", "(?i", "\\p{", "a|", "[a&&", "(?x: #", "*",
        "\\b{", "[[:", "(?P<a",
    ] {
        for count in [1usize, 2, 250, 251, 5000, 12_000] {
            let pattern = piece.repeat(count);
            if pattern.len() > crate::DEFAULT_PATTERN_LIMIT {
                continue;
            }
            if let Ok(regex) = Regex::new(&pattern) {
                let _ = regex.is_match("a(a|[\\a{");
            }
        }
    }
    let nested = "(".repeat(30_000) + "price" + &")".repeat(30_000);
    assert!(Regex::new(&nested).is_err());
    let alternatives = "a|".repeat(30_000);
    assert!(crate::parse(&alternatives).is_ok(), "wide is not deep");
    assert!(
        Regex::new(&alternatives).is_err(),
        "and too large a program"
    );
    assert!(
        started.elapsed() < Duration::from_secs(20),
        "{:?}",
        started.elapsed()
    );
}

/// Noise: strings of the characters that mean something in the syntax. None may
/// panic, in the parser or in a search.
#[test]
fn noise_does_not_panic() {
    let alphabet: Vec<char> = r"aabbc(|)[]{}*+?\.^$-,:<>!=#&~ 0123PpxiUusmRdwSbBAzté"
        .chars()
        .collect();
    let lines = [
        "",
        "a",
        "ab c",
        "a.b",
        "aab bc",
        "é",
        "tab\tc",
        "a-b,c",
        "<a>",
        "a{2}\n[b]",
    ];
    let mut rng = Rng(0xDEAD_BEEF_0BAD_F00D);
    let mut compiled = 0usize;
    let mut scratch = Scratch::new();
    for _ in 0..20_000 {
        let mut pattern = String::new();
        for _ in 0..1 + rng.below(12) {
            pattern.push(alphabet[rng.below(alphabet.len())]);
        }
        let flags = rng.below(4) as u8;
        let regex = match build(&pattern, flags) {
            Ok(regex) => regex,
            Err(e) => {
                assert!(
                    e.to_string().starts_with("regex parse error:"),
                    "{pattern:?}: {e}"
                );
                continue;
            }
        };
        compiled += 1;
        for line in lines {
            let found = regex.find(line);
            assert_eq!(
                found.is_some(),
                regex.is_match_with(&mut scratch, line),
                "{pattern:?}"
            );
            if let Some(m) = found {
                assert!(m.start() <= m.end() && m.end() <= line.len());
                assert!(line.is_char_boundary(m.start()) && line.is_char_boundary(m.end()));
            }
            let mut last_end = 0usize;
            for m in regex.find_iter(line) {
                assert!(m.start() >= last_end, "{pattern:?} on {line:?}");
                last_end = m.end();
            }
        }
    }
    assert!(compiled > 3000, "{compiled}");
}

// ---- the API

#[test]
fn find_at_keeps_the_text_before_the_start_in_view() {
    let text = "price reprice price";
    let word = Regex::new(r"\bprice\b").unwrap();
    assert_eq!(word.find_at(text, 0).map(|m| m.start()), Some(0));
    assert_eq!(word.find_at(text, 1).map(|m| m.start()), Some(14));
    assert_eq!(
        word.find_at(text, 8).map(|m| m.start()),
        Some(14),
        "not the one inside reprice"
    );
    assert_eq!(word.find_at(text, 15), None);
    assert_eq!(word.find_at(text, text.len()), None);
    assert_eq!(
        word.find_at(text, text.len() + 1),
        None,
        "past the end is no match, not a panic"
    );
    assert_eq!(word.find_at(text, usize::MAX), None);

    let start = Regex::new("^price").unwrap();
    assert_eq!(
        start.find_at(text, 14),
        None,
        "^ is the start of the text, not of the search"
    );
    assert_eq!(
        Regex::new(r"\Aprice")
            .unwrap()
            .find_at(text, 0)
            .map(|m| m.end()),
        Some(5)
    );
    let line_start = search_regex("^b", true);
    assert_eq!(line_start.find_at("a\nb", 2).map(|m| m.start()), Some(2));
    assert_eq!(line_start.find_at("ab", 1), None);

    // Inside a character: no match.
    let any = Regex::new(".").unwrap();
    let text = "é語";
    assert_eq!(any.find_at(text, 1), None);
    assert_eq!(
        any.find_at(text, 2).map(|m| (m.start(), m.end())),
        Some((2, 5))
    );
    assert_eq!(any.find_at(text, 3), None);
    assert_eq!(
        Regex::new("").unwrap().find_at(text, 5).map(|m| m.start()),
        Some(5)
    );
}

#[test]
fn find_iter_and_empty_matches() {
    let star = Regex::new("a*").unwrap();
    assert_eq!(spans(&star, "baaa"), [(0, 0), (1, 4)]);
    assert_eq!(spans(&star, ""), [(0, 0)]);
    assert_eq!(
        spans(&Regex::new("").unwrap(), "aé"),
        [(0, 0), (1, 1), (3, 3)]
    );
    assert_eq!(
        spans(&Regex::new(r"\b").unwrap(), "ab cd"),
        [(0, 0), (2, 2), (3, 3), (5, 5)]
    );
    assert_eq!(
        spans(&Regex::new("a|").unwrap(), "bab"),
        [(0, 0), (1, 2), (3, 3)]
    );
    assert_eq!(spans(&Regex::new("$").unwrap(), "ab"), [(2, 2)]);
    let mut iter = Regex::new("x").unwrap();
    iter = iter.clone();
    let mut matches = iter.find_iter("x");
    assert_eq!(matches.next().map(|m| m.as_str()), Some("x"));
    assert!(matches.next().is_none());
    assert!(matches.next().is_none(), "stays finished");
}

#[test]
fn leftmost_first_not_leftmost_longest() {
    let cases: &[(&str, &str, (usize, usize))] = &[
        ("a|ab", "ab", (0, 1)),
        ("ab|a", "ab", (0, 2)),
        ("(a|ab)(c|bcd)", "abcd", (0, 4)),
        ("a*?", "aaa", (0, 0)),
        ("a+?", "aaa", (0, 1)),
        ("a{2,3}?", "aaa", (0, 2)),
        ("(?U)a+", "aaa", (0, 1)),
        ("(?U)a+?", "aaa", (0, 3)),
        ("(|a)*", "aaa", (0, 0)),
        ("(|a)+", "aaa", (0, 0)),
        ("(a|)+", "aaa", (0, 3)),
        ("(a*)*", "aab", (0, 2)),
        ("(a*)+", "aab", (0, 2)),
        ("(a*?)*", "aab", (0, 0)),
        ("x*|b", "b", (0, 0)),
        ("b|x*", "b", (0, 1)),
        ("foo|foobar", "foobar", (0, 3)),
        ("(?:foo|foobar)$", "foobar", (0, 6)),
        ("b+|a", "abb", (0, 1)),
    ];
    for (pattern, text, expected) in cases {
        let regex = Regex::new(pattern).unwrap();
        let found = regex.find(text).map(|m| (m.start(), m.end()));
        assert_eq!(found, Some(*expected), "{pattern} on {text}");
    }
}

#[test]
fn escape_quotes_exactly_the_meta_characters() {
    assert_eq!(escape(r"a.b*c"), r"a\.b\*c");
    assert_eq!(
        escape(r"\.+*?()|[]{}^$#&-~"),
        r"\\\.\+\*\?\(\)\|\[\]\{\}\^\$\#\&\-\~"
    );
    assert_eq!(escape("plain text_1 é 語 \t\n"), "plain text_1 é 語 \t\n");
    // An escaped text matches itself and only itself, with any flags.
    let mut rng = Rng(42);
    let alphabet: Vec<char> = "abcXYZ _.()[]{}*+?|\\^$#&-~éÉß語\t\n".chars().collect();
    for _ in 0..500 {
        let mut text = String::new();
        for _ in 0..1 + rng.below(12) {
            text.push(alphabet[rng.below(alphabet.len())]);
        }
        let config = Config {
            ignore_whitespace: false,
            multi_line: true,
            ..Config::default()
        };
        let regex = Regex::with_config(&escape(&text), &config).unwrap();
        let wrapped = format!("<{text}>");
        let found = regex.find(&wrapped).map(|m| (m.start(), m.end()));
        assert_eq!(found, Some((1, 1 + text.len())), "{text:?}");
        // Nothing in it is an operator: one instruction per character, and the end.
        assert_eq!(regex.program_len(), text.chars().count() + 1, "{text:?}");
    }
}

#[test]
fn builder_flags() {
    let build = |pattern: &str, set: fn(&mut RegexBuilder)| {
        let mut builder = RegexBuilder::new(pattern);
        set(&mut builder);
        builder.build().unwrap()
    };
    assert!(
        build("price", |b| {
            b.case_insensitive(true);
        })
        .is_match("PRICE")
    );
    assert!(
        !build("price", |b| {
            b.case_insensitive(false);
        })
        .is_match("PRICE")
    );
    assert!(
        build("^b$", |b| {
            b.multi_line(true);
        })
        .is_match("a\nb\nc")
    );
    assert!(!build("^b$", |_| {}).is_match("a\nb\nc"));
    assert!(
        build("a.b", |b| {
            b.dot_matches_new_line(true);
        })
        .is_match("a\nb")
    );
    assert!(!build("a.b", |_| {}).is_match("a\nb"));
    assert_eq!(
        spans(
            &build("a+", |b| {
                b.swap_greed(true);
            }),
            "aa"
        ),
        [(0, 1), (1, 2)]
    );
    assert!(
        build("a b # c", |b| {
            b.ignore_whitespace(true);
        })
        .is_match("ab")
    );
    assert!(
        build(r"\w", |b| {
            b.unicode(false);
        })
        .is_match("a")
    );
    assert!(
        !build(r"\w", |b| {
            b.unicode(false);
        })
        .is_match("é")
    );
    assert!(build(r"\w", |_| {}).is_match("é"));
    assert!(
        RegexBuilder::new(".").unicode(false).build().is_err(),
        "could match half a character"
    );
    assert_eq!(
        spans(
            &build("^a$", |b| {
                b.multi_line(true).crlf(true);
            }),
            "a\r\na\ra"
        ),
        [(0, 1), (3, 4), (5, 6)]
    );
    assert_eq!(
        spans(
            &build("^a$", |b| {
                b.multi_line(true);
            }),
            "a\r\na\na"
        ),
        [(3, 4), (5, 6)]
    );
    // An inline flag overrides the builder.
    assert!(
        !build("(?-i)price", |b| {
            b.case_insensitive(true);
        })
        .is_match("PRICE")
    );
    assert!(
        !build("(?-m)^b", |b| {
            b.multi_line(true);
        })
        .is_match("a\nb")
    );
    let regex = Regex::new("a|b").unwrap();
    assert_eq!(regex.as_str(), "a|b");
    assert!(format!("{regex:?}").contains("a|b"));
}

#[test]
fn scratch_is_reusable_across_patterns_and_texts() {
    let mut scratch = Scratch::new();
    let small = Regex::new("a").unwrap();
    let large = Regex::new("(abc|abd|x{20}y){2,9}z").unwrap();
    for _ in 0..3 {
        assert!(small.is_match_with(&mut scratch, "bab"));
        assert!(!large.is_match_with(&mut scratch, "abcabdabc"));
        assert!(large.is_match_with(&mut scratch, "abcabdz"));
        assert_eq!(
            large
                .find_at_with(&mut scratch, "..abcabdz", 1)
                .map(|m| (m.start(), m.end())),
            Some((2, 9))
        );
        assert!(!small.is_match_with(&mut scratch, ""));
    }
}

#[test]
fn a_search_skips_to_where_a_match_can_start() {
    // The same answers with and without a known first character.
    let text = "x".repeat(5000) + "né語 needle" + &"y".repeat(100);
    for pattern in [
        "needle",
        "(?i)NEEDLE",
        "語 n",
        "é語",
        r"\bneedle",
        "[n語]e",
        "(?i)É語",
        "n?eedle",
        "^x+n",
    ] {
        let regex = Regex::new(pattern).unwrap();
        let found = regex.find(&text).map(|m| m.as_str().to_lowercase());
        assert!(found.is_some(), "{pattern}");
        assert!(regex.is_match(&text));
    }
    assert_eq!(
        Regex::new("needle").unwrap().find(&text).map(|m| m.start()),
        Some(5007)
    );
    assert_eq!(Regex::new("zzz").unwrap().find(&text), None);
    assert_eq!(Regex::new("^needle").unwrap().find(&text), None);
    assert_eq!(
        Regex::new(r"\Ax").unwrap().find(&text).map(|m| m.start()),
        Some(0)
    );
}
