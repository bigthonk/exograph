//! Verification: which lines of a text really match a pattern.
//!
//! The trigram index only nominates files. This is where a match is decided, with the
//! regex crate, on the text as it is in git.
//!
//! The rules, shared with the brute-force oracle ([`crate::text::oracle()`]):
//!
//! - A text is cut into lines as [`str::lines`] does: at `\n`, a `\r` before it is not
//!   part of the line, and a last line without a line feed counts. Lines are numbered
//!   from 1. The count equals [`crate::text::count_lines`].
//! - Every expression of the pattern ([`crate::text::Pattern::regexes`]) is tried on
//!   each line by itself, so no match spans two lines and `^` and `$` mean the ends of
//!   the line.
//! - A text matches when every expression matches some line. Its matching lines are the
//!   lines on which any expression matches.

use regex::Regex;

use crate::error::Result;
use crate::text::{Pattern, SearchMode};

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

/// A compiled pattern.
#[derive(Clone, Debug)]
pub struct Matcher {
    regexes: Vec<Regex>,
    /// True when no expression can match a line break or a carriage return, so that a
    /// search over the whole text finds exactly the matches a search line by line does.
    line_safe: bool,
}

fn term_bit(index: usize) -> u32 {
    1 << index.min(31)
}

fn saturating_u32(n: usize) -> u32 {
    u32::try_from(n).unwrap_or(u32::MAX)
}

impl Matcher {
    /// Compiles a pattern. `invalid_argument` on `query` when it is empty or not a
    /// valid regular expression.
    pub fn new(pattern: &Pattern) -> Result<Matcher> {
        let regexes = pattern.regexes()?;
        // An escaped literal matches only itself, and a word holds no whitespace. A
        // free-form expression may match across lines (`\s`, `[^x]`), so it is run line
        // by line.
        let line_safe = pattern.mode != SearchMode::Regex && !pattern.query.contains(['\n', '\r']);
        Ok(Matcher { regexes, line_safe })
    }

    /// The number of expressions: 1 for a literal or a regular expression, one per word
    /// otherwise.
    pub fn terms(&self) -> usize {
        self.regexes.len()
    }

    /// How many expressions match `s`, taken as one line. Used for the path boost.
    pub fn terms_matching(&self, s: &str) -> u32 {
        saturating_u32(self.regexes.iter().filter(|re| re.is_match(s)).count())
    }

    /// The matching lines of `text`, or `None` when the text does not match.
    pub fn match_text(&self, text: &str) -> Option<TextMatch> {
        if self.line_safe {
            self.match_whole(text)
        } else {
            self.match_by_line(text)
        }
    }

    /// The definition, applied directly: every expression on every line.
    pub fn match_by_line(&self, text: &str) -> Option<TextMatch> {
        let mut lines = Vec::new();
        let mut term_lines = vec![0u32; self.regexes.len()];
        for (index, line) in text.lines().enumerate() {
            let mut terms = 0;
            for (i, re) in self.regexes.iter().enumerate() {
                if re.is_match(line) {
                    terms |= term_bit(i);
                    term_lines[i] = term_lines[i].saturating_add(1);
                }
            }
            if terms != 0 {
                lines.push(LineMatch {
                    line: saturating_u32(index + 1),
                    terms,
                });
            }
        }
        (term_lines.iter().all(|n| *n > 0)).then_some(TextMatch { lines, term_lines })
    }

    /// The same result for expressions that cannot match a line break: one pass over
    /// the text per expression, jumping from each match to the start of the next line.
    fn match_whole(&self, text: &str) -> Option<TextMatch> {
        let bytes = text.as_bytes();
        let mut found: Vec<(u32, u32)> = Vec::new();
        let mut term_lines = vec![0u32; self.regexes.len()];
        for (i, re) in self.regexes.iter().enumerate() {
            // `counted` bytes of the text lie before the current position, holding
            // `line` line feeds.
            let (mut at, mut counted, mut line) = (0usize, 0usize, 0usize);
            while at <= text.len() {
                let Some(m) = re.find_at(text, at) else {
                    break;
                };
                line += bytes[counted..m.start()]
                    .iter()
                    .filter(|b| **b == b'\n')
                    .count();
                found.push((saturating_u32(line + 1), term_bit(i)));
                term_lines[i] = term_lines[i].saturating_add(1);
                // Continue after this line: more matches on it change nothing.
                match bytes[m.start()..].iter().position(|b| *b == b'\n') {
                    Some(offset) => {
                        at = m.start() + offset + 1;
                        counted = at;
                        line += 1;
                    }
                    None => break,
                }
            }
            if term_lines[i] == 0 {
                return None;
            }
        }
        found.sort_unstable();
        let mut lines: Vec<LineMatch> = Vec::with_capacity(found.len());
        for (line, bit) in found {
            match lines.last_mut() {
                Some(last) if last.line == line => last.terms |= bit,
                _ => lines.push(LineMatch { line, terms: bit }),
            }
        }
        Some(TextMatch { lines, term_lines })
    }
}

/// The lines of `text` with the given 1-based numbers, without their line ends. A
/// number past the end gives an empty string.
pub fn lines_at(text: &str, wanted: &[u32]) -> Vec<String> {
    let mut sorted: Vec<u32> = wanted.to_vec();
    sorted.sort_unstable();
    sorted.dedup();
    let mut found: Vec<(u32, &str)> = Vec::with_capacity(sorted.len());
    let mut next = sorted.iter().peekable();
    for (index, line) in text.lines().enumerate() {
        let Some(want) = next.peek() else {
            break;
        };
        if saturating_u32(index + 1) == **want {
            found.push((**want, line));
            next.next();
        }
    }
    wanted
        .iter()
        .map(|n| {
            found
                .binary_search_by_key(n, |(line, _)| *line)
                .map(|i| found[i].1.to_string())
                .unwrap_or_default()
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::text::count_lines;
    use crate::text::trigram::tests::Rng;

    fn try_matcher(query: &str, mode: SearchMode, case_sensitive: bool) -> Result<Matcher> {
        Matcher::new(&Pattern {
            query: query.to_string(),
            mode,
            case_sensitive,
        })
    }

    fn matcher(query: &str, mode: SearchMode, case_sensitive: bool) -> Matcher {
        try_matcher(query, mode, case_sensitive).unwrap()
    }

    fn line_numbers(m: &Option<TextMatch>) -> Vec<u32> {
        m.as_ref()
            .map(|m| m.lines.iter().map(|l| l.line).collect())
            .unwrap_or_default()
    }

    const TEXT: &str = "fn price() {}\r\n\nstruct Quote;\n  let price = quote(price);\nlast price";

    #[test]
    fn literal_lines() {
        let m = matcher("price", SearchMode::Literal, true).match_text(TEXT);
        assert_eq!(line_numbers(&m), [1, 4, 5]);
        assert_eq!(m.unwrap().term_lines, [3], "lines, not occurrences");
        assert_eq!(
            line_numbers(&matcher("QUOTE", SearchMode::Literal, false).match_text(TEXT)),
            [3, 4]
        );
        assert_eq!(
            matcher("QUOTE", SearchMode::Literal, true).match_text(TEXT),
            None
        );
        assert_eq!(
            matcher("price", SearchMode::Literal, true).match_text(""),
            None
        );
    }

    #[test]
    fn a_match_never_spans_lines() {
        assert_eq!(
            matcher("{}\r\n\nstruct", SearchMode::Literal, true).match_text(TEXT),
            None
        );
        assert_eq!(
            matcher("Quote;\n", SearchMode::Literal, true).match_text(TEXT),
            None
        );
        assert_eq!(
            matcher(r"Quote;\s+let", SearchMode::Regex, true).match_text(TEXT),
            None,
            "\\s does not reach over the line feed"
        );
        assert_eq!(
            line_numbers(&matcher(r"[^x]+", SearchMode::Regex, true).match_text("ab\ncd\n")),
            [1, 2]
        );
    }

    #[test]
    fn regex_anchors_are_line_ends_and_a_carriage_return_is_not_text() {
        assert_eq!(
            line_numbers(&matcher(r"\{\}$", SearchMode::Regex, true).match_text(TEXT)),
            [1],
            "the \\r of a \\r\\n ending is not part of the line"
        );
        assert_eq!(
            line_numbers(&matcher(r"^$", SearchMode::Regex, true).match_text(TEXT)),
            [2]
        );
        assert_eq!(
            line_numbers(&matcher(r"^\s+let", SearchMode::Regex, true).match_text(TEXT)),
            [4]
        );
        assert_eq!(
            line_numbers(&matcher(r"\Alast", SearchMode::Regex, true).match_text(TEXT)),
            [5],
            "each line is a text of its own"
        );
        assert!(
            Matcher::new(&Pattern::default()).is_err(),
            "an empty query is refused before it gets here"
        );
        assert_eq!(
            line_numbers(&matcher("x*", SearchMode::Regex, true).match_text("a\n\nb")),
            [1, 2, 3],
            "an expression that matches the empty string matches every line"
        );
        assert_eq!(matcher("x*", SearchMode::Regex, true).match_text(""), None);
        // A lone carriage return is content.
        assert_eq!(
            line_numbers(&matcher("a\rb", SearchMode::Literal, true).match_text("a\rb\nab\r\n")),
            [1]
        );
        assert_eq!(
            line_numbers(&matcher("b\r", SearchMode::Literal, true).match_text("ab\r\nab\r")),
            [2],
            "kept at the very end, where no line feed follows"
        );
    }

    #[test]
    fn words_need_every_word_in_the_file_and_mark_lines_with_any() {
        let m = matcher("QUOTE price", SearchMode::Words, false)
            .match_text(TEXT)
            .unwrap();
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
            matcher("price absent", SearchMode::Words, false).match_text(TEXT),
            None
        );
        assert_eq!(
            matcher("quote price", SearchMode::Words, true)
                .match_text(TEXT)
                .unwrap()
                .term_lines,
            [1, 3]
        );
    }

    #[test]
    fn many_words_share_the_last_bit() {
        let words: Vec<String> = (0..40).map(|i| format!("w{i:02}x")).collect();
        let text = words.join("\n");
        let m = matcher(&words.join(" "), SearchMode::Words, true)
            .match_text(&text)
            .unwrap();
        assert_eq!(m.lines.len(), 40);
        assert_eq!(m.lines[5].terms, 1 << 5);
        assert_eq!(m.lines[31].terms, 1 << 31);
        assert_eq!(m.lines[39].terms, 1 << 31);
        assert_eq!(m.term_lines.len(), 40);
    }

    #[test]
    fn path_terms() {
        let m = matcher("price quote", SearchMode::Words, false);
        assert_eq!(m.terms(), 2);
        assert_eq!(m.terms_matching("src/Price.rs"), 1);
        assert_eq!(m.terms_matching("src/price_quote.rs"), 2);
        assert_eq!(m.terms_matching("README.md"), 0);
    }

    #[test]
    fn lines_by_number() {
        assert_eq!(
            lines_at(TEXT, &[4, 1, 1, 9, 5]),
            [
                "  let price = quote(price);",
                "fn price() {}",
                "fn price() {}",
                "",
                "last price"
            ]
        );
        assert!(lines_at("", &[1]).iter().all(String::is_empty));
        assert!(lines_at(TEXT, &[]).is_empty());
    }

    /// The fast path is an optimisation of the definition and nothing else.
    #[test]
    fn the_whole_text_pass_equals_the_line_by_line_definition() {
        let pieces = [
            "price",
            "Price",
            "quote",
            "x",
            "é",
            "É",
            "ſ",
            "s",
            " ",
            "\t",
            "\n",
            "\n",
            "\r\n",
            "\r",
            "",
            "(",
            ".",
            "pricequote",
            "\n\n",
        ];
        let queries = [
            "price",
            "PRICE",
            "x",
            "é",
            "s",
            " ",
            "(",
            ".",
            "price quote",
            "x é",
            "quote x price",
            "pricequote",
            "e\tq",
            "\t",
        ];
        let mut rng = Rng(7);
        let mut hits = 0;
        for _ in 0..500 {
            let text: String = (0..rng.below(30)).map(|_| *rng.pick(&pieces)).collect();
            assert_eq!(
                text.lines().count() as u64,
                count_lines(text.as_bytes()),
                "the line rule is the one blob.lines uses: {text:?}"
            );
            for query in queries {
                for mode in [SearchMode::Literal, SearchMode::Words] {
                    for case_sensitive in [true, false] {
                        // A query of nothing but whitespace has no words.
                        let Ok(m) = try_matcher(query, mode, case_sensitive) else {
                            assert!(query.trim().is_empty() && mode == SearchMode::Words);
                            continue;
                        };
                        assert!(m.line_safe);
                        let fast = m.match_text(&text);
                        assert_eq!(
                            fast,
                            m.match_by_line(&text),
                            "{query:?} {mode:?} in {text:?}"
                        );
                        hits += fast.map_or(0, |f| f.lines.len());
                    }
                }
            }
        }
        assert!(hits > 5000, "{hits}");
    }
}
