//! Tests. `cases.rs` holds expected values computed by the `regex` crate; the rest is
//! written by hand: the patterns of the Rust reference's own tests, hostile input,
//! limits, and the parts of the public API the table does not reach.

mod cases;
mod engine;
mod syntax;
mod unicode;

use crate::{Config, Regex, RegexBuilder};

/// The configuration of `Regex::new` with the two flags of a table row.
pub(crate) fn build(pattern: &str, flags: u8) -> Result<Regex, crate::Error> {
    RegexBuilder::new(pattern)
        .case_insensitive(flags & 1 != 0)
        .multi_line(flags & 2 != 0)
        .build()
}

/// The search expression as the server builds it: case-insensitive unless asked,
/// `^` and `$` at line ends.
pub(crate) fn search_regex(pattern: &str, case_sensitive: bool) -> Regex {
    let config = Config {
        case_insensitive: !case_sensitive,
        multi_line: true,
        ..Config::default()
    };
    match Regex::with_config(pattern, &config) {
        Ok(regex) => regex,
        Err(e) => panic!("{pattern:?} does not compile: {e}"),
    }
}

pub(crate) fn spans(regex: &Regex, text: &str) -> Vec<(usize, usize)> {
    let mut out = Vec::new();
    for m in regex.find_iter(text) {
        out.push((m.start(), m.end()));
    }
    out
}

/// A small deterministic generator for the randomized tests.
pub(crate) struct Rng(pub u64);

impl Rng {
    pub(crate) fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }

    pub(crate) fn below(&mut self, n: usize) -> usize {
        (self.next() % n as u64) as usize
    }
}

#[test]
fn the_table_agrees_with_the_regex_crate() {
    let mut scratch = crate::Scratch::new();
    for (pattern, flags, hay, expected) in cases::CASES {
        let text = cases::HAYS[*hay];
        let regex = match build(pattern, *flags) {
            Ok(regex) => regex,
            Err(e) => panic!("{pattern:?} (flags {flags}) does not compile: {e}"),
        };
        let found = spans(&regex, text);
        assert_eq!(
            found.as_slice(),
            *expected,
            "{pattern:?} (flags {flags}) on {text:?}"
        );
        assert_eq!(regex.is_match(text), !expected.is_empty(), "{pattern:?}");
        assert_eq!(
            regex.is_match_with(&mut scratch, text),
            !expected.is_empty(),
            "{pattern:?} with reused memory"
        );
        let first = regex.find(text).map(|m| (m.start(), m.end()));
        assert_eq!(first, expected.first().copied(), "{pattern:?} on {text:?}");
        if let Some(m) = regex.find(text) {
            assert_eq!(m.as_str(), &text[m.start()..m.end()]);
            assert_eq!(m.range(), m.start()..m.end());
            assert_eq!(m.len(), m.end() - m.start());
        }
    }
    assert!(cases::CASES.len() > 1500, "{}", cases::CASES.len());
}

#[test]
fn errors_read_as_the_regex_crate_writes_them() {
    for (pattern, expected) in cases::ERRORS {
        match Regex::new(pattern) {
            Ok(_) => panic!("{pattern:?} compiled"),
            Err(e) => {
                assert_eq!(e.to_string(), *expected, "{pattern:?}");
                assert!(!e.message().is_empty());
                let (start, end) = e.span();
                assert!(start <= end && end <= pattern.len(), "{pattern:?}");
            }
        }
    }
    assert!(cases::ERRORS.len() > 90);
}
