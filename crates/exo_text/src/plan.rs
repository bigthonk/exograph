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
//!
//! No regex engine is needed here: the reference reads the expression's *text*, and so
//! does this. For an engine that can report the literals of a parsed expression,
//! [`Needs`] is the type to hand over and [`needs_query`] turns it into a query.

use std::collections::BTreeSet;

use crate::trigram::{MAX_TERMS, TrigramQuery};

/// Groups nested deeper than this are not analysed (the reader recurses once a level).
const MAX_DEPTH: usize = 32;

/// How the `query` of a search is read (tools-v2.json, `search.mode`).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash)]
pub enum SearchMode {
    /// Ranked match on all the words.
    #[default]
    Words,
    /// Exact substring.
    Literal,
    /// A regular expression matched line by line.
    Regex,
}

impl SearchMode {
    pub fn parse(s: &str) -> Option<SearchMode> {
        match s {
            "words" => Some(SearchMode::Words),
            "literal" => Some(SearchMode::Literal),
            "regex" => Some(SearchMode::Regex),
            _ => None,
        }
    }
}

/// What to look for: the part of a `search` call every scope shares.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Pattern {
    pub query: String,
    pub mode: SearchMode,
    pub case_sensitive: bool,
}

/// The longest `query` a search takes, in bytes.
pub const MAX_QUERY_BYTES: usize = 4096;
/// The most different words of a `words` query.
pub const MAX_QUERY_WORDS: usize = 64;

/// True for the characters that separate the words of a `words` query: whitespace and
/// control characters (general category Cc).
pub fn is_word_break(c: char) -> bool {
    let code = c as u32;
    c.is_whitespace() || code < 0x20 || (0x7F..=0x9F).contains(&code)
}

/// The words of a `words` query: the runs of text between whitespace and control
/// characters, in order.
pub fn query_words(query: &str) -> Vec<&str> {
    let mut words: Vec<&str> = Vec::new();
    let mut start: Option<usize> = None;
    let mut at = 0;
    for c in query.chars() {
        if is_word_break(c) {
            if let Some(s) = start
                && let Some(word) = query.get(s..at)
            {
                words.push(word);
            }
            start = None;
        } else if start.is_none() {
            start = Some(at);
        }
        at += c.len_utf8();
    }
    if let Some(s) = start
        && let Some(word) = query.get(s..)
    {
        words.push(word);
    }
    words
}

/// Punctuation that ends a word of a sentence, or a part of the sentence.
fn ends_sentence(c: char) -> bool {
    matches!(
        c,
        '.' | ','
            | ';'
            | ':'
            | '?'
            | '!'
            | '…'
            | '–'
            | '—'
            | '。'
            | '，'
            | '、'
            | '；'
            | '：'
            | '？'
            | '！'
            | '؟'
            | '،'
            | '؛'
    )
}

/// Quotation marks and the backtick, on either side of what they enclose.
fn quotes(c: char) -> bool {
    matches!(
        c,
        '"' | '\'' | '`' | '“' | '”' | '„' | '‘' | '’' | '‚' | '«' | '»' | '‹' | '›'
    )
}

/// The bracket that closes `c`.
fn closing_of(c: char) -> Option<char> {
    match c {
        '(' => Some(')'),
        '[' => Some(']'),
        '{' => Some('}'),
        '（' => Some('）'),
        '「' => Some('」'),
        _ => None,
    }
}

/// The bracket that `c` closes.
fn opening_of(c: char) -> Option<char> {
    match c {
        ')' => Some('('),
        ']' => Some('['),
        '}' => Some('{'),
        '）' => Some('（'),
        '」' => Some('「'),
        _ => None,
    }
}

/// True when the bracket `word` starts with is closed before the last character.
fn closes_early(word: &str, open: char, close: char) -> bool {
    let mut depth = 0usize;
    let mut closed = false;
    for c in word.chars() {
        if closed {
            return true;
        }
        if c == open {
            depth = depth.saturating_add(1);
        } else if c == close {
            depth = depth.saturating_sub(1);
            closed = depth == 0;
        }
    }
    false
}

/// True when the bracket `word` ends with closes one that is open in it.
fn closes_one(word: &str, open: char, close: char) -> bool {
    let mut depth = 0usize;
    let mut closes = false;
    for c in word.chars() {
        closes = false;
        if c == open {
            depth = depth.saturating_add(1);
        } else if c == close {
            closes = depth > 0;
            depth = depth.saturating_sub(1);
        }
    }
    closes
}

/// `word` without the last or else the first character, when that is punctuation of the
/// sentence. Of a pair around the whole word the first goes, and then the last closes
/// nothing.
fn without_one(word: &str) -> Option<&str> {
    let last = word.chars().next_back()?;
    let goes = match opening_of(last) {
        Some(open) => !closes_one(word, open, last),
        None => quotes(last) || ends_sentence(last),
    };
    if goes {
        return word.strip_suffix(last);
    }
    let first = word.chars().next()?;
    let goes = match closing_of(first) {
        Some(close) => !closes_early(word, first, close),
        None => quotes(first) || first == '¿' || first == '¡',
    };
    if goes {
        return word.strip_prefix(first);
    }
    None
}

/// `word` without the punctuation that a sentence puts around it: `launch` for
/// `launch?`, `"launch",` and `(launch)`. What belongs to a name stays: the dot of
/// `.env`, a bracket closed in the word (`f()`, `a[0]`), and every other sign. Empty
/// when nothing else is left.
///
/// The result is a piece of `word`, so a text that holds `word` holds it too.
pub fn bare_word(word: &str) -> &str {
    let mut rest = word;
    while let Some(shorter) = without_one(rest) {
        rest = shorter;
    }
    rest
}

/// The words of a `words` query as notes are searched for them: the [`bare_word`] of
/// each, without those that are punctuation alone. A query of nothing else is searched
/// for as it is written.
pub fn sentence_words(query: &str) -> Vec<&str> {
    let words = query_words(query);
    let mut out: Vec<&str> = Vec::with_capacity(words.len());
    for word in &words {
        let bare = bare_word(word);
        if !bare.is_empty() {
            out.push(bare);
        }
    }
    if out.is_empty() { words } else { out }
}

/// One expression of a pattern, for whoever compiles it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Expr {
    /// The literal text, or the regular expression as written.
    pub text: String,
    /// True when `text` is to be matched as it stands (the reference escapes it and
    /// hands it to the regex engine); false when it is a regular expression.
    pub literal: bool,
}

/// Why a pattern is refused. The reference answers `invalid_argument` on `query` with
/// [`PatternError::message`].
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PatternError {
    /// The query is this many bytes long.
    TooLong(usize),
    /// The query has this many different words.
    TooManyWords(usize),
    Empty,
}

impl PatternError {
    /// The reference's message, word for word.
    pub fn message(&self) -> String {
        match self {
            PatternError::TooLong(n) => format!(
                "the query is {n} bytes long; at most {MAX_QUERY_BYTES} are searched for (a query is matched within single lines)"
            ),
            PatternError::TooManyWords(n) => format!(
                "the query has {n} different words; at most {MAX_QUERY_WORDS} are searched for in one call"
            ),
            PatternError::Empty => String::from("the query is empty"),
        }
    }
}

impl Pattern {
    /// The pattern as expressions over single lines, before compilation.
    ///
    /// - `Literal`: one literal expression, the query.
    /// - `Regex`: one regular expression, the query as written; `^` and `$` match at
    ///   line ends, and the search's case flag applies.
    /// - `Words`: one literal expression per different word ([`query_words`]). A word
    ///   that repeats an earlier one (in another case too, unless the search is
    ///   case-sensitive) adds nothing and is left out.
    ///
    /// A text matches when every expression matches somewhere in it, and a line is a
    /// matching line when any expression matches it. Whether a regular expression is
    /// valid is for the engine to say.
    pub fn expressions(&self) -> Result<Vec<Expr>, PatternError> {
        if self.query.len() > MAX_QUERY_BYTES {
            return Err(PatternError::TooLong(self.query.len()));
        }
        let mut out: Vec<Expr> = Vec::new();
        match self.mode {
            SearchMode::Literal => out.push(Expr {
                text: self.query.clone(),
                literal: true,
            }),
            SearchMode::Regex => out.push(Expr {
                text: self.query.clone(),
                literal: false,
            }),
            SearchMode::Words => {
                let mut seen: BTreeSet<String> = BTreeSet::new();
                for word in query_words(&self.query) {
                    let key = if self.case_sensitive {
                        String::from(word)
                    } else {
                        word.to_lowercase()
                    };
                    if seen.insert(key) {
                        out.push(Expr {
                            text: String::from(word),
                            literal: true,
                        });
                    }
                }
                if out.len() > MAX_QUERY_WORDS {
                    return Err(PatternError::TooManyWords(out.len()));
                }
            }
        }
        if self.query.is_empty() || out.is_empty() {
            return Err(PatternError::Empty);
        }
        Ok(out)
    }
}

/// The trigram requirement of a pattern: every file with a matching line satisfies it.
/// `All` when nothing can be required, which makes the search scan every text file.
///
/// The index is folded, so the requirement is the same whether or not the search is
/// case-sensitive.
pub fn plan(pattern: &Pattern) -> TrigramQuery {
    let query = match pattern.mode {
        SearchMode::Literal => TrigramQuery::literal(&pattern.query),
        SearchMode::Words => {
            let mut parts: Vec<TrigramQuery> = Vec::new();
            for word in query_words(&pattern.query) {
                parts.push(TrigramQuery::literal(word));
            }
            TrigramQuery::and(parts)
        }
        SearchMode::Regex => regex_query(&pattern.query),
    };
    query.limited(MAX_TERMS)
}

/// What a matcher knows a match must contain: the input of [`needs_query`], for an
/// engine that can read literals off a parsed expression (the adapter is the engine's
/// side to write; see NOTES.md).
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Needs {
    /// Nothing is known.
    Anything,
    /// Every match contains this text, compared case-insensitively, within one line.
    Literal(String),
    /// Every part holds.
    All(Vec<Needs>),
    /// At least one part holds.
    OneOf(Vec<Needs>),
}

/// The trigram requirement of a [`Needs`] tree, thinned to [`MAX_TERMS`]. Parts nested
/// deeper than the planner's depth limit count as `Anything`.
pub fn needs_query(needs: &Needs) -> TrigramQuery {
    needs_at(needs, 0).limited(MAX_TERMS)
}

fn needs_at(needs: &Needs, depth: usize) -> TrigramQuery {
    match needs {
        Needs::Anything => TrigramQuery::All,
        Needs::Literal(text) => TrigramQuery::literal(text),
        Needs::All(parts) => {
            if depth >= MAX_DEPTH {
                return TrigramQuery::All;
            }
            let mut out: Vec<TrigramQuery> = Vec::new();
            for part in parts {
                out.push(needs_at(part, depth + 1));
            }
            TrigramQuery::and(out)
        }
        Needs::OneOf(parts) => {
            if depth >= MAX_DEPTH {
                return TrigramQuery::All;
            }
            let mut out: Vec<TrigramQuery> = Vec::new();
            for part in parts {
                out.push(needs_at(part, depth + 1));
            }
            TrigramQuery::or(out)
        }
    }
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
    let mut chars: Vec<char> = Vec::new();
    for c in source.chars() {
        chars.push(c);
    }
    let mut parser = Parser {
        chars: &chars,
        pos: 0,
        depth: 0,
    };
    match parser.alternation() {
        Some(query) => {
            if parser.pos == chars.len() {
                query
            } else {
                TrigramQuery::All
            }
        }
        None => TrigramQuery::All,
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

/// The repetition operators found after an item.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Repeat {
    /// None at all.
    Once,
    /// Repeated, and the item must still occur at least once.
    AtLeastOnce,
    /// Repeated, and the item may be absent.
    MaybeAbsent,
}

struct Parser<'a> {
    chars: &'a [char],
    pos: usize,
    depth: usize,
}

fn decimal_digit(c: char) -> Option<u32> {
    if c.is_ascii_digit() {
        Some(c as u32 - '0' as u32)
    } else {
        None
    }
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
            let repeat = self.repetition()?;
            match atom {
                Atom::Char(c) => {
                    if repeat == Repeat::Once {
                        run.push(c);
                    } else {
                        // A repeated character: the literal run ends here.
                        parts.push(TrigramQuery::literal(&run));
                        run.clear();
                    }
                }
                Atom::Group(query) => {
                    parts.push(TrigramQuery::literal(&run));
                    run.clear();
                    if repeat != Repeat::MaybeAbsent {
                        parts.push(query);
                    }
                }
                // An unknown character or an assertion: the literal run ends here.
                // (Cutting at an assertion is more than is needed, and harmless.)
                Atom::Any | Atom::Empty => {
                    parts.push(TrigramQuery::literal(&run));
                    run.clear();
                }
            }
        }
        parts.push(TrigramQuery::literal(&run));
        Some(TrigramQuery::and(parts))
    }

    /// The repetition operators after an item, if any.
    fn repetition(&mut self) -> Option<Repeat> {
        let mut result = Repeat::Once;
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
                    let max_allows = match max {
                        None => true,
                        Some(max) => max >= 1,
                    };
                    min >= 1 && max_allows
                }
                _ => return Some(result),
            };
            // A lazy marker changes which match is found, not whether one exists.
            self.eat('?');
            result = if result != Repeat::MaybeAbsent && at_least_once {
                Repeat::AtLeastOnce
            } else {
                Repeat::MaybeAbsent
            };
        }
    }

    fn number(&mut self) -> Option<u32> {
        let start = self.pos;
        let mut value: u32 = 0;
        loop {
            let digit = match self.peek() {
                Some(c) => decimal_digit(c),
                None => None,
            };
            match digit {
                Some(d) => {
                    value = value.saturating_mul(10).saturating_add(d);
                    self.pos += 1;
                }
                None => break,
            }
        }
        if self.pos > start { Some(value) } else { None }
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
                    let c = self.bump()?;
                    if c == '>' {
                        break;
                    }
                    let named = c.is_alphanumeric() || c == '_' || c == '.' || c == '[' || c == ']';
                    if !named {
                        return None;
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
        match c {
            '<' | '>' | 'A' | 'z' | 'B' => Some(Atom::Empty),
            'b' => {
                // `\b{start}` and its kin, or a counted repetition of an assertion.
                if self.peek() == Some('{') {
                    return None;
                }
                Some(Atom::Empty)
            }
            'd' | 'D' | 'w' | 'W' | 's' | 'S' | 'a' | 'f' | 'v' | 'n' | 'r' => Some(Atom::Any),
            't' => Some(Atom::Char('\t')),
            'p' | 'P' => {
                if self.eat('{') {
                    while self.bump()? != '}' {}
                } else {
                    self.bump()?;
                }
                Some(Atom::Any)
            }
            c => {
                if c.is_ascii() && !c.is_ascii_alphanumeric() {
                    Some(Atom::Char(c))
                } else {
                    // `\x41`, `\u{..}`, octal, and letters the syntax may give a
                    // meaning later.
                    None
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fold::fold_str;
    use crate::trigram::tests::{Rng, tri};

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
    fn control_characters_separate_the_words_of_a_query() {
        assert_eq!(query_words("wid\u{0}get"), ["wid", "get"]);
        assert_eq!(
            query_words(" cents\u{1}\u{7f}pr\tice \u{0}"),
            ["cents", "pr", "ice"]
        );
        assert!(query_words("\u{0}\u{1b}").is_empty());
        assert_eq!(
            query_words("a\u{85}b\u{3000}c\u{9f}d"),
            ["a", "b", "c", "d"]
        );
        assert_eq!(query_words("größe 語"), ["größe", "語"]);
        // The rule is the standard library's, character by character.
        for c in '\0'..='\u{3100}' {
            assert_eq!(
                is_word_break(c),
                c.is_whitespace() || c.is_control(),
                "{c:?}"
            );
        }
        let texts = |q: &str| -> Vec<String> {
            pattern(q, SearchMode::Words)
                .expressions()
                .unwrap()
                .into_iter()
                .map(|e| e.text)
                .collect()
        };
        assert_eq!(texts("wid\u{0}get"), texts("wid get"));
        assert_eq!(
            pattern("\u{0}", SearchMode::Words).expressions(),
            Err(PatternError::Empty)
        );
    }

    #[test]
    fn the_punctuation_of_a_sentence_is_not_part_of_a_word() {
        for (word, bare) in [
            ("launch?", "launch"),
            ("launch?!", "launch"),
            ("Kestrel,", "Kestrel"),
            ("(Kestrel", "Kestrel"),
            ("launch)", "launch"),
            ("(launch)", "launch"),
            ("((launch))?", "launch"),
            ("\"launch\"", "launch"),
            ("“launch.”", "launch"),
            ("‘Kestrel’s’", "Kestrel’s"),
            ("`queue_url`,", "queue_url"),
            ("[[Kestrel", "Kestrel"),
            ("launch]]?", "launch"),
            ("¿cuándo?", "cuándo"),
            ("發射？", "發射"),
            // What belongs to a name.
            (".env", ".env"),
            (".env?", ".env"),
            ("f()", "f()"),
            ("f()?", "f()"),
            ("(f())", "f()"),
            ("(f()", "f()"),
            ("a[0]", "a[0]"),
            ("(a)(b)", "(a)(b)"),
            ("((a)", "a"),
            ("#[test]", "#[test]"),
            ("kestrel.io", "kestrel.io"),
            ("Sam's", "Sam's"),
            ("C++", "C++"),
            ("C#?", "C#"),
            ("@sam:", "@sam"),
            ("--force", "--force"),
            ("50%", "50%"),
            ("f(", "f("),
            (")(", ")("),
            ("launch", "launch"),
            // Nothing but punctuation.
            ("?", ""),
            ("...", ""),
            ("()", ""),
            ("—", ""),
            ("'", ""),
            ("", ""),
        ] {
            assert_eq!(bare_word(word), bare, "{word}");
            assert!(word.contains(bare_word(word)));
            assert_eq!(bare_word(bare), bare, "{word}, twice");
        }
    }

    #[test]
    fn a_question_has_the_words_it_has_without_its_punctuation() {
        assert_eq!(
            sentence_words("When does Kestrel launch?"),
            ["When", "does", "Kestrel", "launch"]
        );
        assert_eq!(sentence_words("\"Kestrel launch\""), ["Kestrel", "launch"]);
        assert_eq!(sentence_words("Kestrel launch ?"), ["Kestrel", "launch"]);
        // Punctuation alone is looked for as it is written.
        assert_eq!(sentence_words("? ..."), ["?", "..."]);
        assert!(sentence_words(" \u{0}").is_empty());
    }

    #[test]
    fn expressions_of_a_pattern() {
        let exprs = |q: &str, mode, case_sensitive| {
            Pattern {
                query: q.to_string(),
                mode,
                case_sensitive,
            }
            .expressions()
        };
        let literal = |s: &str| Expr {
            text: s.to_string(),
            literal: true,
        };
        assert_eq!(
            exprs("a.*b", SearchMode::Literal, true),
            Ok(vec![literal("a.*b")])
        );
        assert_eq!(
            exprs("a.*b", SearchMode::Regex, false),
            Ok(vec![Expr {
                text: "a.*b".to_string(),
                literal: false
            }])
        );
        assert_eq!(
            exprs("Price quote PRICE price", SearchMode::Words, false),
            Ok(vec![literal("Price"), literal("quote")]),
            "a repeated word is left out, in any case"
        );
        assert_eq!(
            exprs("Price quote PRICE Price", SearchMode::Words, true),
            Ok(vec![literal("Price"), literal("quote"), literal("PRICE")])
        );
        for mode in [SearchMode::Literal, SearchMode::Regex, SearchMode::Words] {
            assert_eq!(exprs("", mode, false), Err(PatternError::Empty));
        }
        assert_eq!(
            exprs("  \t", SearchMode::Words, false),
            Err(PatternError::Empty)
        );
        assert!(exprs("  \t", SearchMode::Literal, false).is_ok());
        let long = "x".repeat(MAX_QUERY_BYTES + 1);
        assert_eq!(
            exprs(&long, SearchMode::Literal, false),
            Err(PatternError::TooLong(MAX_QUERY_BYTES + 1))
        );
        assert!(exprs(&long[1..], SearchMode::Literal, false).is_ok());
        let many: Vec<String> = (0..65).map(|i| format!("w{i}")).collect();
        assert_eq!(
            exprs(&many.join(" "), SearchMode::Words, false),
            Err(PatternError::TooManyWords(65))
        );
        assert_eq!(
            exprs(&many[1..].join(" "), SearchMode::Words, false)
                .unwrap()
                .len(),
            64
        );
        assert_eq!(
            PatternError::TooManyWords(65).message(),
            "the query has 65 different words; at most 64 are searched for in one call"
        );
        assert_eq!(
            PatternError::TooLong(5000).message(),
            "the query is 5000 bytes long; at most 4096 are searched for (a query is matched within single lines)"
        );
        assert_eq!(PatternError::Empty.message(), "the query is empty");
        assert_eq!(SearchMode::parse("regex"), Some(SearchMode::Regex));
        assert_eq!(SearchMode::parse("words"), Some(SearchMode::Words));
        assert_eq!(SearchMode::parse("literal"), Some(SearchMode::Literal));
        assert_eq!(SearchMode::parse("Regex"), None);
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

    /// Noise instead of expressions: strings of the characters that mean something in
    /// the syntax, most of them invalid. Reading one must never panic, and what is read
    /// is in normal form and within the term limit. (The reference also checks the
    /// requirement against the regex engine; that half waits for the engine.)
    #[test]
    fn noise_is_read_without_panic() {
        let alphabet: Vec<char> = r"aabbc(|)[]{}*+?\.^$-,:<>!=#&~ 0123PpxiUusmdwSbBAzté"
            .chars()
            .collect();
        let mut rng = Rng(0xDEAD_BEEF_0BAD_F00D);
        let mut selective = 0;
        for _ in 0..30_000 {
            let source: String = (0..1 + rng.below(10))
                .map(|_| *rng.pick(&alphabet))
                .collect();
            let query = plan(&pattern(&source, SearchMode::Regex));
            assert!(query.is_well_formed(), "{source:?}");
            assert!(query.terms() <= MAX_TERMS);
            selective += usize::from(!query.is_all());
        }
        assert!(selective > 50, "{selective}");
        // Longer than any real query, and deeply nested: still no panic.
        let _ = regex_query(&"(a|".repeat(5000));
        let _ = regex_query(&"[".repeat(5000));
        let _ = regex_query(&"\\".repeat(5000));
        let _ = regex_query(&"a{".repeat(5000));
        let _ = regex_query(&"a{99999999999999999999}".repeat(50));
        let _ = plan(&pattern(&"\u{1F600}".repeat(4000), SearchMode::Literal));
    }

    /// A regular expression made only of literal pieces and alternations, with a text
    /// built to match it: the plan accepts the text. A small stand-in for the
    /// reference's check against the regex engine.
    #[test]
    fn a_planned_requirement_accepts_a_text_built_to_match() {
        const WORDS: &[&str] = &["abc", "price", "Quote", "x", "_id", "größe", "σοφός", "::"];
        let mut rng = Rng(0x1234_5678_9ABC_DEF1);
        let mut selective = 0;
        for _ in 0..3000 {
            // (w1|w2)w3.w4+ ... as source, and one string it matches.
            let mut source = String::new();
            let mut text = String::from("  ");
            for _ in 0..1 + rng.below(4) {
                match rng.below(5) {
                    0 => {
                        let (a, b) = (*rng.pick(WORDS), *rng.pick(WORDS));
                        source.push_str(&format!("({a}|{b})"));
                        text.push_str(if rng.below(2) == 0 { a } else { b });
                    }
                    1 => {
                        let a = *rng.pick(WORDS);
                        source.push_str(&format!("(?:{a})+"));
                        text.push_str(&a.repeat(1 + rng.below(3)));
                    }
                    2 => {
                        source.push_str(r".\w*");
                        text.push_str("#zz");
                    }
                    3 => {
                        let a = *rng.pick(WORDS);
                        source.push_str(&format!("({a})?"));
                        if rng.below(2) == 0 {
                            text.push_str(a);
                        }
                    }
                    _ => {
                        let a = *rng.pick(WORDS);
                        source.push_str(a);
                        text.push_str(a);
                    }
                }
            }
            text.push_str(" tail");
            let query = plan(&pattern(&source, SearchMode::Regex));
            selective += usize::from(!query.is_all());
            for candidate in [text.clone(), text.to_uppercase(), text.to_lowercase()] {
                // Upper-casing may change the length (ß); only equal-length texts are
                // still matches of the case-insensitive expression.
                if candidate.chars().count() == text.chars().count() {
                    assert!(query.accepts(&candidate), "{source:?} on {candidate:?}");
                }
            }
        }
        assert!(selective > 2000, "{selective}");
    }

    /// The same property for literals, with the case of the text changed. "Contains"
    /// is decided on folded text here; the fold is at least as coarse as an engine's
    /// case-insensitive comparison.
    #[test]
    fn literal_plans_accept_every_text_that_contains_the_literal() {
        let mut rng = Rng(42);
        let alphabet: Vec<char> = "abcXYZ _.()éÉßſsSkK\u{212A}σςΣ語".chars().collect();
        let mut checked = 0;
        for _ in 0..2000 {
            let text: String = (0..rng.below(30)).map(|_| *rng.pick(&alphabet)).collect();
            let chars: Vec<char> = text.chars().collect();
            if chars.is_empty() {
                continue;
            }
            let start = rng.below(chars.len());
            let len = 1 + rng.below(chars.len() - start);
            let needle: String = chars[start..start + len].iter().collect();
            for mode in [SearchMode::Literal, SearchMode::Words] {
                let query = plan(&pattern(&needle, mode));
                for candidate in [text.clone(), text.to_uppercase(), text.to_lowercase()] {
                    if fold_str(&candidate).contains(&fold_str(&needle)) {
                        checked += 1;
                        assert!(query.accepts(&candidate), "{needle:?} in {candidate:?}");
                    }
                }
            }
        }
        assert!(checked > 4000, "{checked}");
    }

    #[test]
    fn needs_trees_become_queries() {
        let needs = Needs::All(vec![
            Needs::Literal("get_".into()),
            Needs::OneOf(vec![
                Needs::Literal("Price".into()),
                Needs::Literal("quote".into()),
            ]),
            Needs::Anything,
        ]);
        assert_eq!(needs_query(&needs), regex_query("get_(price|quote).*"));
        assert_eq!(needs_query(&Needs::Anything), TrigramQuery::All);
        assert_eq!(needs_query(&Needs::All(vec![])), TrigramQuery::All);
        assert_eq!(needs_query(&Needs::OneOf(vec![])), TrigramQuery::All);
        assert_eq!(
            needs_query(&Needs::OneOf(vec![
                Needs::Literal("abc".into()),
                Needs::Literal("ab".into())
            ])),
            TrigramQuery::All,
            "a branch that requires nothing"
        );
        let mut deep = Needs::Literal("abcd".into());
        for _ in 0..200 {
            deep = Needs::All(vec![deep]);
        }
        assert_eq!(needs_query(&deep), TrigramQuery::All);
        let long: String = ('a'..='z').cycle().take(300).collect();
        assert!(needs_query(&Needs::Literal(long)).terms() <= MAX_TERMS);
    }
}
