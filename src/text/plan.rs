//! From a search pattern to the trigrams a matching file must contain.
//!
//! A literal and each word of a `words` query require every three-character window of
//! themselves. A regular expression requires what can be read off its text without
//! doubt: runs of literal characters, combined with AND along a concatenation and with
//! OR across an alternation. The reading is deliberately conservative. It is not a
//! regex parser; it recognises the constructs listed in [`regex_query`] and gives up
//! (`All`, which means "scan everything") on anything else, because a requirement that
//! is wrong hides matches, while a requirement that is missing only costs time.
//!
//! Matching is line by line, so a required literal always lies inside one line, and so
//! do its windows.

use crate::text::trigram::{MAX_TERMS, TrigramQuery};
use crate::text::{Pattern, SearchMode, query_words};

/// Groups nested deeper than this are not analysed (the parser recurses once a level).
const MAX_DEPTH: usize = 32;

/// The trigram requirement of a pattern: every file with a matching line satisfies it.
/// `All` when nothing can be required, which makes the search scan every text file.
///
/// The index is folded, so the requirement is the same whether or not the search is
/// case-sensitive.
pub fn plan(pattern: &Pattern) -> TrigramQuery {
    let query = match pattern.mode {
        SearchMode::Literal => TrigramQuery::literal(&pattern.query),
        SearchMode::Words => TrigramQuery::and(
            query_words(&pattern.query)
                .map(TrigramQuery::literal)
                .collect(),
        ),
        SearchMode::Regex => regex_query(&pattern.query),
    };
    query.limited(MAX_TERMS)
}

/// The trigrams every match of a regular expression (in the regex crate's syntax)
/// must contain.
///
/// Understood: literal characters, escaped punctuation and `\t`; `.`; the classes `\d`
/// `\w` `\s` and their negations, `\p{..}`, and bracketed classes without a nested
/// bracket; the assertions `^` `$` `\b` `\B` `\A` `\z` `\<` `\>`; groups, named or not,
/// and the flags `i` `m` `s` `U` `R` `u`; alternation; and the repetitions `*` `+` `?`
/// `{n}` `{n,}` `{n,m}`, greedy or lazy. A literal run is cut at anything that is not a
/// plain literal character, and a repeated item contributes only when it must occur at
/// least once.
///
/// Anything else gives `All`: `\x..` and `\u..` escapes, the `x` flag (which changes
/// what a space means), nested classes, and whatever a later version of the syntax
/// adds.
pub fn regex_query(source: &str) -> TrigramQuery {
    let chars: Vec<char> = source.chars().collect();
    let mut parser = Parser {
        chars: &chars,
        pos: 0,
        depth: 0,
    };
    match parser.alternation() {
        Some(query) if parser.pos == chars.len() => query,
        _ => TrigramQuery::All,
    }
}

/// One item of a concatenation.
enum Atom {
    /// A literal character.
    Char(char),
    /// Something that consumes text the reading cannot name.
    Any,
    /// An assertion or a flag group: it consumes nothing.
    Empty,
    /// A group, with what its content requires.
    Group(TrigramQuery),
}

struct Parser<'a> {
    chars: &'a [char],
    pos: usize,
    depth: usize,
}

/// `None` throughout means "not understood": the caller gives up on the whole pattern.
impl Parser<'_> {
    fn peek(&self) -> Option<char> {
        self.chars.get(self.pos).copied()
    }

    fn bump(&mut self) -> Option<char> {
        let c = self.peek()?;
        self.pos += 1;
        Some(c)
    }

    fn eat(&mut self, c: char) -> bool {
        if self.peek() == Some(c) {
            self.pos += 1;
            true
        } else {
            false
        }
    }

    /// Branches separated by `|`, up to a `)` or the end.
    fn alternation(&mut self) -> Option<TrigramQuery> {
        let mut branches = vec![self.concat()?];
        while self.eat('|') {
            branches.push(self.concat()?);
        }
        Some(TrigramQuery::or(branches))
    }

    /// Items up to a `|`, a `)` or the end.
    fn concat(&mut self) -> Option<TrigramQuery> {
        let mut parts: Vec<TrigramQuery> = Vec::new();
        let mut run = String::new();
        while let Some(c) = self.peek() {
            let atom = match c {
                '|' | ')' => break,
                '(' => self.group()?,
                '[' => {
                    self.class()?;
                    Atom::Any
                }
                '\\' => self.escape()?,
                '.' => {
                    self.pos += 1;
                    Atom::Any
                }
                '^' | '$' => {
                    self.pos += 1;
                    Atom::Empty
                }
                // A repetition with nothing to repeat: not a pattern this reading knows.
                '*' | '+' | '?' | '{' => return None,
                c => {
                    self.pos += 1;
                    Atom::Char(c)
                }
            };
            let repeated = self.repetition()?;
            match (atom, repeated) {
                (Atom::Char(c), None) => run.push(c),
                (Atom::Group(query), at_least_once) => {
                    parts.push(TrigramQuery::literal(&run));
                    run.clear();
                    if at_least_once.unwrap_or(true) {
                        parts.push(query);
                    }
                }
                // A repeated character, an unknown character or an assertion: the
                // literal run ends here. (Cutting at an assertion is more than is
                // needed, and harmless.)
                _ => {
                    parts.push(TrigramQuery::literal(&run));
                    run.clear();
                }
            }
        }
        parts.push(TrigramQuery::literal(&run));
        Some(TrigramQuery::and(parts))
    }

    /// The repetition operators after an item, if any: `Some(true)` when the item must
    /// still occur at least once, `Some(false)` when it may be absent.
    fn repetition(&mut self) -> Option<Option<bool>> {
        let mut result: Option<bool> = None;
        loop {
            let at_least_once = match self.peek() {
                Some('*') | Some('?') => {
                    self.pos += 1;
                    false
                }
                Some('+') => {
                    self.pos += 1;
                    true
                }
                Some('{') => {
                    self.pos += 1;
                    let min = self.number()?;
                    let max = if self.eat(',') {
                        if self.peek() == Some('}') {
                            None
                        } else {
                            Some(self.number()?)
                        }
                    } else {
                        Some(min)
                    };
                    if !self.eat('}') {
                        return None;
                    }
                    min >= 1 && max.is_none_or(|max| max >= 1)
                }
                _ => return Some(result),
            };
            // A lazy marker changes which match is found, not whether one exists.
            self.eat('?');
            result = Some(result.unwrap_or(true) && at_least_once);
        }
    }

    fn number(&mut self) -> Option<u32> {
        let start = self.pos;
        let mut value: u32 = 0;
        while let Some(d) = self.peek().and_then(|c| c.to_digit(10)) {
            value = value.saturating_mul(10).saturating_add(d);
            self.pos += 1;
        }
        (self.pos > start).then_some(value)
    }

    /// A group, positioned at its `(`.
    fn group(&mut self) -> Option<Atom> {
        self.pos += 1;
        if self.depth >= MAX_DEPTH {
            return None;
        }
        if self.eat('?') {
            if self.eat('P') && self.peek() != Some('<') {
                return None;
            }
            if self.eat('<') {
                // A capture name. (`(?<=` and `(?<!` are not in this syntax.)
                loop {
                    match self.bump()? {
                        '>' => break,
                        c if c.is_alphanumeric()
                            || c == '_'
                            || c == '.'
                            || c == '['
                            || c == ']' => {}
                        _ => return None,
                    }
                }
            } else {
                // Flags, then `:` for a group or `)` for a setting.
                loop {
                    match self.bump()? {
                        ':' => break,
                        ')' => return Some(Atom::Empty),
                        'i' | 'm' | 's' | 'U' | 'R' | 'u' | '-' => {}
                        // `x` makes spaces in the pattern insignificant.
                        _ => return None,
                    }
                }
            }
        }
        self.depth += 1;
        let inner = self.alternation()?;
        self.depth -= 1;
        if !self.eat(')') {
            return None;
        }
        Some(Atom::Group(inner))
    }

    /// A bracketed class, positioned at its `[`. Only its end is looked for.
    fn class(&mut self) -> Option<()> {
        self.pos += 1;
        self.eat('^');
        // A `]` in first place is a member, not the end.
        self.eat(']');
        loop {
            match self.bump()? {
                ']' => return Some(()),
                // Nested classes and `[:alpha:]` have rules of their own.
                '[' => return None,
                '\\' => {
                    self.bump()?;
                }
                _ => {}
            }
        }
    }

    /// An escape, positioned at its backslash.
    fn escape(&mut self) -> Option<Atom> {
        self.pos += 1;
        let c = self.bump()?;
        Some(match c {
            '<' | '>' | 'A' | 'z' | 'B' => Atom::Empty,
            'b' => {
                // `\b{start}` and its kin, or a counted repetition of an assertion.
                if self.peek() == Some('{') {
                    return None;
                }
                Atom::Empty
            }
            'd' | 'D' | 'w' | 'W' | 's' | 'S' | 'a' | 'f' | 'v' | 'n' | 'r' => Atom::Any,
            't' => Atom::Char('\t'),
            'p' | 'P' => {
                if self.eat('{') {
                    while self.bump()? != '}' {}
                } else {
                    self.bump()?;
                }
                Atom::Any
            }
            c if c.is_ascii() && !c.is_ascii_alphanumeric() => Atom::Char(c),
            // `\x41`, `\u{..}`, octal, and letters the syntax may give a meaning later.
            _ => return None,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::text::trigram::tests::{Rng, tri};

    fn lit(s: &str) -> TrigramQuery {
        TrigramQuery::literal(s)
    }

    fn pattern(query: &str, mode: SearchMode) -> Pattern {
        Pattern {
            query: query.to_string(),
            mode,
            case_sensitive: false,
        }
    }

    #[test]
    fn literal_and_words_plans() {
        assert_eq!(plan(&pattern("price(", SearchMode::Literal)), lit("price("));
        assert_eq!(plan(&pattern("ab", SearchMode::Literal)), TrigramQuery::All);
        assert_eq!(
            plan(&pattern("a.*b", SearchMode::Literal)),
            lit("a.*b"),
            "nothing is special in a literal"
        );
        assert_eq!(
            plan(&pattern("quote  price", SearchMode::Words)),
            TrigramQuery::and(vec![lit("quote"), lit("price")])
        );
        assert_eq!(
            plan(&pattern("ab price", SearchMode::Words)),
            lit("price"),
            "a short word requires nothing, the other still does"
        );
        assert_eq!(
            plan(&pattern("ab cd", SearchMode::Words)),
            TrigramQuery::All
        );
        let long = "x".repeat(10) + &('a'..='z').cycle().take(200).collect::<String>();
        assert!(plan(&pattern(&long, SearchMode::Literal)).terms() <= MAX_TERMS);
    }

    #[test]
    fn regex_literal_runs() {
        assert_eq!(regex_query("price_lookup"), lit("price_lookup"));
        assert_eq!(regex_query(r"fn\s+main"), lit("main"));
        assert_eq!(regex_query(r"fn\s+run"), tri("run"));
        assert_eq!(regex_query(r"^fn main\(\)$"), lit("fn main()"));
        assert_eq!(
            regex_query(r"foo.bar"),
            TrigramQuery::and(vec![lit("foo"), lit("bar")])
        );
        assert_eq!(
            regex_query(r"foo\.bar"),
            lit("foo.bar"),
            "an escaped dot is a dot"
        );
        assert_eq!(regex_query(r"a\tbc"), lit("a\tbc"));
        assert_eq!(
            regex_query(r"use [a-z_]+::Regex;"),
            TrigramQuery::and(vec![lit("use "), lit("::Regex;")])
        );
        assert_eq!(regex_query(r"[]abc]def"), lit("def"));
        assert_eq!(regex_query(r"[^]]+xyz"), lit("xyz"));
        assert_eq!(regex_query(r"x[\]\\]yzw"), lit("yzw"));
        assert_eq!(regex_query(r"\bword\b"), lit("word"));
        assert_eq!(
            regex_query(r"\p{Lu}abc\pLdef"),
            TrigramQuery::and(vec![lit("abc"), lit("def")])
        );
        assert_eq!(regex_query("größe"), lit("größe"));
        assert_eq!(
            regex_query("a}b]c"),
            lit("a}b]c"),
            "literal outside a class"
        );
    }

    #[test]
    fn regex_repetition() {
        assert_eq!(regex_query("abc+def"), TrigramQuery::and(vec![tri("def")]));
        assert_eq!(
            regex_query("abcd*efgh"),
            TrigramQuery::and(vec![lit("abc"), lit("efgh")])
        );
        assert_eq!(regex_query("abcd?"), lit("abc"));
        assert_eq!(
            regex_query("abcd{2,3}xyz"),
            TrigramQuery::and(vec![lit("abc"), lit("xyz")])
        );
        assert_eq!(regex_query("(abc)+"), lit("abc"));
        assert_eq!(regex_query("(abc)+?"), lit("abc"));
        assert_eq!(regex_query("(abc){2,}"), lit("abc"));
        assert_eq!(regex_query("(abc){1}"), lit("abc"));
        assert_eq!(regex_query("(abc)*"), TrigramQuery::All);
        assert_eq!(regex_query("(abc)?xyz"), lit("xyz"));
        assert_eq!(regex_query("(abc){0,2}xyz"), lit("xyz"));
        assert_eq!(regex_query("(abc){0}xyz"), lit("xyz"));
        assert_eq!(
            regex_query("(abc)+*xyz"),
            lit("xyz"),
            "a starred plus may be absent"
        );
        assert_eq!(regex_query("(abc)+??xyz"), lit("xyz"));
        assert_eq!(regex_query("(abc){2}{3}"), lit("abc"));
        assert_eq!(regex_query(".*"), TrigramQuery::All);
    }

    #[test]
    fn regex_groups_and_alternation() {
        assert_eq!(
            regex_query("foo|bar"),
            TrigramQuery::or(vec![lit("foo"), lit("bar")])
        );
        assert_eq!(
            regex_query("foo|ba"),
            TrigramQuery::All,
            "a branch with nothing"
        );
        assert_eq!(regex_query("foo|"), TrigramQuery::All);
        assert_eq!(
            regex_query("get_(price|quote)_v2"),
            TrigramQuery::and(vec![
                lit("get_"),
                TrigramQuery::or(vec![lit("price"), lit("quote")]),
                lit("_v2"),
            ])
        );
        assert_eq!(
            regex_query("(?:abc)(?P<n>def)(?<m>ghi)"),
            TrigramQuery::and(vec![lit("abc"), lit("def"), lit("ghi")])
        );
        assert_eq!(regex_query("(?i)Price"), lit("price"));
        assert_eq!(
            regex_query("(?i:Price)Tag"),
            TrigramQuery::and(vec![lit("price"), lit("tag")])
        );
        assert_eq!(regex_query("(?s-m:abc)"), lit("abc"));
        assert_eq!(regex_query("((abc))"), lit("abc"));
    }

    #[test]
    fn regex_gives_up_when_unsure() {
        for source in [
            r"\x41bcd",
            r"\u0041bcd",
            r"\u{41}bcd",
            r"\101bcd",
            r"(?x) a b c d",
            r"(?x:abcd)",
            r"[[:alpha:]]abcd",
            r"[a[bc]]abcd",
            r"\b{start}abcd",
            r"abcd\b{2}",
            r"abcd)",
            r"(abcd",
            r"abcd\",
            r"*abcd",
            r"abcd{",
            r"abcd{x}",
            r"abcd{1,",
            r"[abcd",
            r"\qabcd",
            r"(?P=abcd)",
            r"(?#comment)abcd",
            r"\p{Greek",
        ] {
            assert_eq!(regex_query(source), TrigramQuery::All, "{source}");
        }
        let deep = "(".repeat(100) + "abcd" + &")".repeat(100);
        assert_eq!(regex_query(&deep), TrigramQuery::All);
        let shallow = "(".repeat(20) + "abcd" + &")".repeat(20);
        assert_eq!(regex_query(&shallow), lit("abcd"));
    }

    /// Random expressions over random lines: whenever the regex crate finds a match in
    /// a line, the planned requirement accepts that line. This is the property that
    /// makes the index safe to use for regex search.
    #[test]
    fn a_planned_requirement_never_rejects_a_matching_line() {
        const PIECES: &[&str] = &[
            "abc",
            "abcd",
            "price",
            "Quote",
            "x",
            "ab",
            "_id",
            "é",
            "größe",
            "σοφός",
            "k",
            "s",
            r"\.",
            r"\(",
            r"\)",
            r"\[",
            r"\\",
            r"\{",
            r"\}",
            r"\t",
            " ",
            "::",
            "->",
            r"\+",
            ".",
            r"\w",
            r"\d",
            r"\s",
            r"\S",
            "[a-c]",
            "[^x]",
            r"[\]a]",
            "[]x]",
            r"\pL",
            r"\p{Lu}",
            "^",
            "$",
            r"\b",
            r"\B",
            r"\A",
            r"\z",
            r"\<",
            r"\>",
            "(?i)",
            "(?s)",
            "(?m)",
            "(?U)",
            "(?-i)",
        ];
        const REPS: &[&str] = &[
            "", "", "", "", "*", "+", "?", "{2}", "{0,2}", "{1,}", "*?", "+?", "{1}",
        ];

        fn gen_concat(rng: &mut Rng, depth: usize) -> String {
            let mut out = String::new();
            for _ in 0..1 + rng.below(4) {
                if depth < 3 && rng.below(5) == 0 {
                    let open = *rng.pick(&["(", "(?:", "(?P<n>", "(?i:"]);
                    // A capture name may be used once, so nested groups stay unnamed.
                    let open = if open == "(?P<n>" && depth > 0 {
                        "("
                    } else {
                        open
                    };
                    out.push_str(open);
                    out.push_str(&gen_alt(rng, depth + 1));
                    out.push(')');
                    out.push_str(rng.pick(REPS));
                } else {
                    let piece = *rng.pick(PIECES);
                    out.push_str(piece);
                    let is_item = !piece.starts_with("(?")
                        && !matches!(
                            piece,
                            "^" | "$" | r"\b" | r"\B" | r"\A" | r"\z" | r"\<" | r"\>"
                        );
                    if is_item {
                        out.push_str(rng.pick(REPS));
                    }
                }
            }
            out
        }

        fn gen_alt(rng: &mut Rng, depth: usize) -> String {
            let mut out = gen_concat(rng, depth);
            while rng.below(4) == 0 {
                out.push('|');
                out.push_str(&gen_concat(rng, depth));
            }
            out
        }

        const WORDS: &[&str] = &[
            "abc",
            "abcd",
            "ABC",
            "price",
            "PRICE",
            "quote",
            "Quote",
            "x",
            "ab",
            "_id",
            "é",
            "É",
            "GRÖSSE",
            "größe",
            "Größe",
            "σοφός",
            "ΣΟΦΌΣ",
            "σοφόσ",
            "k",
            "\u{212A}",
            "s",
            "ſ",
            ".",
            "(",
            ")",
            "[",
            "\\",
            "{",
            "}",
            "\t",
            " ",
            "::",
            "->",
            "+",
            "7",
            "abcabc",
            "xx",
        ];

        let mut rng = Rng(0x1234_5678_9ABC_DEF1);
        let lines: Vec<String> = (0..400)
            .map(|_| {
                (0..rng.below(8))
                    .map(|_| *rng.pick(WORDS))
                    .collect::<String>()
            })
            .collect();
        let (mut compiled, mut selective, mut matched) = (0, 0, 0);
        for _ in 0..3000 {
            let source = gen_alt(&mut rng, 0);
            for case_sensitive in [true, false] {
                let p = Pattern {
                    query: source.clone(),
                    mode: SearchMode::Regex,
                    case_sensitive,
                };
                let Ok(regexes) = p.regexes() else {
                    continue;
                };
                compiled += 1;
                let query = plan(&p);
                if !query.is_all() {
                    selective += 1;
                }
                for line in &lines {
                    if regexes[0].is_match(line) {
                        matched += 1;
                        assert!(
                            query.accepts(line),
                            "{source:?} matches {line:?}, and the plan {query:?} rejects it"
                        );
                    }
                }
            }
        }
        assert!(
            compiled > 3000,
            "most generated expressions compile ({compiled})"
        );
        assert!(
            selective > 500,
            "many plans require something ({selective})"
        );
        assert!(matched > 10_000, "matches were checked ({matched})");
    }

    /// Noise instead of expressions: strings of the characters that mean something in
    /// the syntax, most of them invalid. Reading one must never panic, and for those
    /// that do compile the requirement must still hold.
    #[test]
    fn noise_is_read_without_panic_and_without_a_wrong_requirement() {
        let alphabet: Vec<char> = r"aabbc(|)[]{}*+?\.^$-,:<>!=#&~ 0123PpxiUusmdwSbBAzté"
            .chars()
            .collect();
        let lines = [
            "", "a", "ab", "abc", "aabb", "abab", "a.b", "a(b)c", "[ab]", "a{2}", "a\\b", "ab c",
            "aab bc", "abcabc", "xabcx", "é", "abé", "tab\tc", "a-b,c", "<a>", "a|b", "a*b+c?",
        ];
        let mut rng = Rng(0xDEAD_BEEF_0BAD_F00D);
        let (mut compiled, mut selective) = (0, 0);
        for _ in 0..30_000 {
            let source: String = (0..1 + rng.below(10))
                .map(|_| *rng.pick(&alphabet))
                .collect();
            let query = regex_query(&source);
            let p = Pattern {
                query: source.clone(),
                mode: SearchMode::Regex,
                case_sensitive: rng.below(2) == 0,
            };
            let Ok(regexes) = p.regexes() else {
                continue;
            };
            compiled += 1;
            selective += usize::from(!query.is_all());
            for line in lines {
                if regexes[0].is_match(line) {
                    assert!(
                        query.accepts(line),
                        "{source:?} matches {line:?}, and the plan {query:?} rejects it"
                    );
                }
            }
        }
        assert!(compiled > 3000, "{compiled}");
        assert!(selective > 50, "{selective}");
        // Longer than any real query, and deeply nested: still no panic.
        let _ = regex_query(&"(a|".repeat(5000));
        let _ = regex_query(&"[".repeat(5000));
        let _ = regex_query(&"\\".repeat(5000));
        let _ = regex_query(&"a{".repeat(5000));
        let _ = plan(&pattern(&"\u{1F600}".repeat(4000), SearchMode::Literal));
    }

    /// The same property for literals and words, with the case of the text changed.
    #[test]
    fn literal_plans_accept_every_text_that_contains_the_literal() {
        let mut rng = Rng(42);
        let alphabet: Vec<char> = "abcXYZ _.()éÉßſsSkK\u{212A}σςΣ語".chars().collect();
        for _ in 0..2000 {
            let text: String = (0..rng.below(30)).map(|_| *rng.pick(&alphabet)).collect();
            let chars: Vec<char> = text.chars().collect();
            if chars.is_empty() {
                continue;
            }
            let start = rng.below(chars.len());
            let len = 1 + rng.below(chars.len() - start);
            let needle: String = chars[start..start + len].iter().collect();
            for case_sensitive in [true, false] {
                let p = Pattern {
                    query: needle.clone(),
                    mode: SearchMode::Literal,
                    case_sensitive,
                };
                let re = &p.regexes().unwrap()[0];
                let query = plan(&p);
                for candidate in [text.clone(), text.to_uppercase(), text.to_lowercase()] {
                    if re.is_match(&candidate) {
                        assert!(query.accepts(&candidate), "{needle:?} in {candidate:?}");
                    }
                }
            }
        }
    }
}
