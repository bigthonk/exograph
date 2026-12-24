//! Verification: which lines of a text really match a pattern.
//!
//! The trigram index only nominates documents. This is where a match is decided, by a
//! matcher the caller supplies ([`LineMatcher`]; the regex engine will implement it),
//! on the text as it is stored.
//!
//! The rules, as in the reference:
//!
//! - A text is cut into lines as `str::lines` does: at `\n`, a `\r` before it is not
//!   part of the line, and a last line without a line feed counts. Lines are numbered
//!   from 1. The count equals [`count_lines`].
//! - Every expression of the pattern is tried on each line by itself, so no match spans
//!   two lines and `^` and `$` mean the ends of the line.
//! - A text matches when every expression matches some line. Its matching lines are the
//!   lines on which any expression matches.

/// A compiled pattern: some number of expressions, each of which can be tried on a line.
pub trait LineMatcher {
    /// The number of expressions: 1 for a literal or a regular expression, one per
    /// word otherwise.
    fn terms(&self) -> usize;
    /// Whether expression `term` matches somewhere in `line`, a text without line
    /// breaks.
    fn is_match(&self, term: usize, line: &str) -> bool;
}

/// Where the texts of candidate documents come from.
pub trait Texts {
    /// The text of document `doc`, or `None` when it is gone or is not text.
    fn text(&mut self, doc: u64) -> Option<String>;
}

/// One matching line of a text.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LineMatch {
    /// 1-based.
    pub line: u32,
    /// Which expressions of the pattern match this line: bit `i` for expression `i`,
    /// and bit 31 for every expression from the 32nd on.
    pub terms: u32,
}

impl LineMatch {
    /// How many different expressions match the line (at most 32 are told apart).
    pub fn distinct_terms(&self) -> u32 {
        self.terms.count_ones()
    }
}

/// The verified matches of one text.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TextMatch {
    /// The matching lines in line order. Never empty.
    pub lines: Vec<LineMatch>,
    /// Per expression of the pattern, the number of lines it matches. No entry is 0.
    pub term_lines: Vec<u32>,
}

fn term_bit(index: usize) -> u32 {
    1 << index.min(31)
}

fn saturating_u32(n: usize) -> u32 {
    u32::try_from(n).unwrap_or(u32::MAX)
}

/// The number of lines in a file content: the number of `\n` bytes, plus one when the
/// content does not end with one. Empty content has 0.
pub fn count_lines(bytes: &[u8]) -> u64 {
    let mut newlines: u64 = 0;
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

/// The lines of `text`, as `str::lines` gives them: cut at `\n`, without it and
/// without a `\r` just before it; a last line with no line feed counts and keeps a
/// trailing `\r`.
pub fn split_lines(text: &str) -> Vec<&str> {
    let bytes = text.as_bytes();
    let mut lines: Vec<&str> = Vec::new();
    let mut start = 0;
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'\n' {
            let mut end = i;
            if end > start && bytes[end - 1] == b'\r' {
                end -= 1;
            }
            // Both ends are next to an ASCII byte, so they are character boundaries.
            lines.push(text.get(start..end).unwrap_or(""));
            start = i + 1;
        }
        i += 1;
    }
    if start < bytes.len() {
        lines.push(text.get(start..).unwrap_or(""));
    }
    lines
}

/// How many expressions match `s`, taken as one line. Used for the path boost.
pub fn terms_matching<M: LineMatcher>(matcher: &M, s: &str) -> u32 {
    let mut count = 0;
    for term in 0..matcher.terms() {
        if matcher.is_match(term, s) {
            count += 1;
        }
    }
    saturating_u32(count)
}

/// The matching lines of `text`, or `None` when the text does not match: every
/// expression on every line.
pub fn match_by_line<M: LineMatcher>(matcher: &M, text: &str) -> Option<TextMatch> {
    let terms = matcher.terms();
    let mut lines: Vec<LineMatch> = Vec::new();
    let mut term_lines: Vec<u32> = vec![0; terms];
    let mut index = 0;
    for line in split_lines(text) {
        index += 1;
        let mut bits = 0;
        for (term, count) in term_lines.iter_mut().enumerate() {
            if matcher.is_match(term, line) {
                bits |= term_bit(term);
                *count = count.saturating_add(1);
            }
        }
        if bits != 0 {
            lines.push(LineMatch {
                line: saturating_u32(index),
                terms: bits,
            });
        }
    }
    for n in &term_lines {
        if *n == 0 {
            return None;
        }
    }
    Some(TextMatch { lines, term_lines })
}

/// The candidates that really match, in the order given, each with its matching
/// lines. A candidate whose text is gone is left out.
pub fn verify<M: LineMatcher, T: Texts>(
    candidates: &[u64],
    texts: &mut T,
    matcher: &M,
) -> Vec<(u64, TextMatch)> {
    let mut found: Vec<(u64, TextMatch)> = Vec::new();
    for doc in candidates {
        if let Some(text) = texts.text(*doc)
            && let Some(matched) = match_by_line(matcher, &text)
        {
            found.push((*doc, matched));
        }
    }
    found
}

/// The lines of `text` with the given 1-based numbers, without their line ends. A
/// number past the end gives an empty string.
pub fn lines_at(text: &str, wanted: &[u32]) -> Vec<String> {
    let lines = split_lines(text);
    let mut out: Vec<String> = Vec::with_capacity(wanted.len());
    for number in wanted {
        let line = match (*number as usize).checked_sub(1) {
            Some(index) => lines.get(index).copied().unwrap_or(""),
            None => "",
        };
        out.push(String::from(line));
    }
    out
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::fold::fold_str;
    use crate::trigram::tests::Rng;

    /// Literal words, case-sensitive or compared on folded text: a stand-in for the
    /// regex engine.
    pub(crate) struct Words {
        pub words: Vec<String>,
        pub case_sensitive: bool,
    }

    impl Words {
        pub(crate) fn new(words: &[&str], case_sensitive: bool) -> Words {
            Words {
                words: words.iter().map(|w| w.to_string()).collect(),
                case_sensitive,
            }
        }
    }

    impl LineMatcher for Words {
        fn terms(&self) -> usize {
            self.words.len()
        }

        fn is_match(&self, term: usize, line: &str) -> bool {
            if self.case_sensitive {
                line.contains(self.words[term].as_str())
            } else {
                fold_str(line).contains(&fold_str(&self.words[term]))
            }
        }
    }

    /// Matches every line: an expression that matches the empty string.
    struct Always;

    impl LineMatcher for Always {
        fn terms(&self) -> usize {
            1
        }

        fn is_match(&self, _term: usize, _line: &str) -> bool {
            true
        }
    }

    fn line_numbers(m: &Option<TextMatch>) -> Vec<u32> {
        m.as_ref()
            .map(|m| m.lines.iter().map(|l| l.line).collect())
            .unwrap_or_default()
    }

    const TEXT: &str = "fn price() {}\r\n\nstruct Quote;\n  let price = quote(price);\nlast price";

    #[test]
    fn line_counts() {
        assert_eq!(count_lines(b""), 0);
        assert_eq!(count_lines(b"a"), 1);
        assert_eq!(count_lines(b"a\n"), 1);
        assert_eq!(count_lines(b"a\nb"), 2);
        assert_eq!(count_lines(b"a\nb\n"), 2);
        assert_eq!(count_lines(b"\n\n"), 2);
    }

    #[test]
    fn lines_are_cut_as_the_standard_library_cuts_them() {
        let pieces = [
            "price", "x", "é", " ", "\t", "\n", "\n", "\r\n", "\r", "", "\n\n", "語",
        ];
        let mut rng = Rng(7);
        for _ in 0..2000 {
            let text: String = (0..rng.below(30)).map(|_| *rng.pick(&pieces)).collect();
            let want: Vec<&str> = text.lines().collect();
            assert_eq!(split_lines(&text), want, "{text:?}");
            assert_eq!(want.len() as u64, count_lines(text.as_bytes()), "{text:?}");
        }
        assert!(split_lines("").is_empty());
        assert_eq!(split_lines("ab\r\nab\r"), ["ab", "ab\r"]);
        assert_eq!(split_lines("\r\n"), [""]);
        assert_eq!(split_lines("a\r\r\n"), ["a\r"]);
    }

    #[test]
    fn literal_lines() {
        let m = match_by_line(&Words::new(&["price"], true), TEXT);
        assert_eq!(line_numbers(&m), [1, 4, 5]);
        assert_eq!(m.unwrap().term_lines, [3], "lines, not occurrences");
        assert_eq!(
            line_numbers(&match_by_line(&Words::new(&["QUOTE"], false), TEXT)),
            [3, 4]
        );
        assert_eq!(match_by_line(&Words::new(&["QUOTE"], true), TEXT), None);
        assert_eq!(match_by_line(&Words::new(&["price"], true), ""), None);
    }

    #[test]
    fn a_match_never_spans_lines_and_a_carriage_return_is_not_text() {
        let lit = |s: &str| match_by_line(&Words::new(&[s], true), TEXT);
        assert_eq!(lit("{}\r\n\nstruct"), None);
        assert_eq!(lit("Quote;\n"), None);
        assert_eq!(
            lit("{}\r"),
            None,
            "the \\r of a \\r\\n ending is not in the line"
        );
        assert_eq!(line_numbers(&match_by_line(&Always, "a\n\nb")), [1, 2, 3]);
        assert_eq!(match_by_line(&Always, ""), None);
        // A lone carriage return is content.
        assert_eq!(
            line_numbers(&match_by_line(&Words::new(&["a\rb"], true), "a\rb\nab\r\n")),
            [1]
        );
        assert_eq!(
            line_numbers(&match_by_line(&Words::new(&["b\r"], true), "ab\r\nab\r")),
            [2],
            "kept at the very end, where no line feed follows"
        );
    }

    #[test]
    fn words_need_every_word_in_the_file_and_mark_lines_with_any() {
        let m = match_by_line(&Words::new(&["QUOTE", "price"], false), TEXT).unwrap();
        assert_eq!(
            m.lines,
            [
                LineMatch {
                    line: 1,
                    terms: 0b10
                },
                LineMatch {
                    line: 3,
                    terms: 0b01
                },
                LineMatch {
                    line: 4,
                    terms: 0b11
                },
                LineMatch {
                    line: 5,
                    terms: 0b10
                },
            ]
        );
        assert_eq!(m.term_lines, [2, 3]);
        assert_eq!(m.lines[2].distinct_terms(), 2);
        assert_eq!(
            match_by_line(&Words::new(&["price", "absent"], false), TEXT),
            None
        );
        assert_eq!(
            match_by_line(&Words::new(&["quote", "price"], true), TEXT)
                .unwrap()
                .term_lines,
            [1, 3]
        );
    }

    #[test]
    fn many_words_share_the_last_bit() {
        let words: Vec<String> = (0..40).map(|i| format!("w{i:02}x")).collect();
        let text = words.join("\n");
        let refs: Vec<&str> = words.iter().map(String::as_str).collect();
        let m = match_by_line(&Words::new(&refs, true), &text).unwrap();
        assert_eq!(m.lines.len(), 40);
        assert_eq!(m.lines[5].terms, 1 << 5);
        assert_eq!(m.lines[31].terms, 1 << 31);
        assert_eq!(m.lines[39].terms, 1 << 31);
        assert_eq!(m.term_lines.len(), 40);
    }

    #[test]
    fn path_terms() {
        let m = Words::new(&["price", "quote"], false);
        assert_eq!(terms_matching(&m, "src/Price.rs"), 1);
        assert_eq!(terms_matching(&m, "src/price_quote.rs"), 2);
        assert_eq!(terms_matching(&m, "README.md"), 0);
    }

    #[test]
    fn lines_by_number() {
        assert_eq!(
            lines_at(TEXT, &[4, 1, 1, 9, 5, 0]),
            [
                "  let price = quote(price);",
                "fn price() {}",
                "fn price() {}",
                "",
                "last price",
                ""
            ]
        );
        assert!(lines_at("", &[1]).iter().all(String::is_empty));
        assert!(lines_at(TEXT, &[]).is_empty());
        assert_eq!(lines_at("a", &[u32::MAX]), [""]);
    }

    struct Shelf(Vec<(u64, String)>);

    impl Texts for Shelf {
        fn text(&mut self, doc: u64) -> Option<String> {
            self.0
                .iter()
                .find(|(id, _)| *id == doc)
                .map(|(_, t)| t.clone())
        }
    }

    #[test]
    fn candidates_are_verified_in_order() {
        let mut shelf = Shelf(vec![
            (1, "a price\n".into()),
            (2, "nothing\n".into()),
            (5, "x\nPRICE\n".into()),
        ]);
        let found = verify(&[5, 9, 2, 1], &mut shelf, &Words::new(&["price"], false));
        let ids: Vec<u64> = found.iter().map(|(id, _)| *id).collect();
        assert_eq!(ids, [5, 1]);
        assert_eq!(found[0].1.lines[0].line, 2);
    }
}
