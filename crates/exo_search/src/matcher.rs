//! The compiled pattern: `exo_text`'s [`LineMatcher`] on top of `exo_regex`, and the
//! reference's `Matcher` (`src/text/verify.rs`).
//!
//! Each expression of [`Pattern::expressions`] is compiled as the reference compiles
//! it: a literal escaped, case-insensitive unless the search is case-sensitive,
//! multi-line on. An expression that is a plain literal (every expression of `literal`
//! and `words` mode, and a regular expression that parses to a run of characters) also
//! gets a [`Needle`], and is then searched for as a substring instead of through the
//! VM. Any other regular expression is asked for literals one of which every match
//! holds ([`required_literals`]); with some, only the lines that hold one go through
//! the VM. All give the same lines; [`Matcher::with_options`] turns both off, for the
//! tests and the measurements.

use exo_regex::{Config, Hir, Regex, Scratch, case_fold_partners, escape, lower_with};
use exo_text::plan::{Expr, Pattern, SearchMode};
use exo_text::verify::{LineMatch, LineMatcher, TextMatch};

use crate::needle::Needle;

/// Why a search is refused: the reference's error envelope (`code`, `field`,
/// `message`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SearchError {
    /// `invalid_argument`, `not_indexed` or `internal`.
    pub code: &'static str,
    /// The argument at fault, for `invalid_argument`.
    pub field: Option<&'static str>,
    /// As the reference's answer spells it: the field, a colon, the reason.
    pub message: String,
}

impl SearchError {
    pub fn invalid(field: &'static str, message: String) -> SearchError {
        SearchError {
            code: "invalid_argument",
            field: Some(field),
            message: format!("{field}: {message}"),
        }
    }

    pub fn internal(message: String) -> SearchError {
        SearchError {
            code: "internal",
            field: None,
            message,
        }
    }
}

impl core::fmt::Display for SearchError {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.write_str(&self.message)
    }
}

#[derive(Clone, Debug)]
struct Term {
    regex: Regex,
    needle: Option<Needle>,
    /// When not empty: every line the expression matches holds at least one of these
    /// ([`required_literals`]), so only such lines are given to the VM.
    required: Vec<Needle>,
    /// True when no match of this expression can hold a line end, so that one pass
    /// over the whole text finds what a pass line by line finds.
    line_safe: bool,
}

/// A compiled pattern.
#[derive(Clone, Debug)]
pub struct Matcher {
    terms: Vec<Term>,
}

fn term_bit(index: usize) -> u32 {
    let shift = if index < 31 { index } else { 31 };
    1u32 << shift
}

fn saturating_u32(n: usize) -> u32 {
    u32::try_from(n).unwrap_or(u32::MAX)
}

/// The flags the reference passes to the engine.
pub fn engine_config(case_sensitive: bool) -> Config {
    Config {
        case_insensitive: !case_sensitive,
        multi_line: true,
        ..Config::default()
    }
}

/// The characters of a lowered pattern that is nothing but a run of characters.
fn chars_of(hir: &Hir) -> Option<Vec<char>> {
    match hir {
        Hir::Char(c) => Some(vec![*c]),
        Hir::Concat(parts) => {
            let mut out: Vec<char> = Vec::with_capacity(parts.len());
            for part in parts {
                match part {
                    Hir::Char(c) => out.push(*c),
                    _ => return None,
                }
            }
            Some(out)
        }
        _ => None,
    }
}

/// The literal a regular expression is, when it is one: the text such that the
/// expression, under the search's case flag, matches exactly what the escaped text
/// would. `None` for anything else, and whenever unsure.
///
/// The expression is lowered twice. Case-sensitively it must be a run of characters.
/// When the search is case-insensitive, the real lowering must be that same run with
/// each cased character replaced by exactly its simple case folding class: an inline
/// `(?-i)`, `(?-u)` or anything else that changes what a character matches fails the
/// comparison.
pub fn regex_literal(source: &str, case_sensitive: bool) -> Option<String> {
    let plain = match lower_with(source, &engine_config(true)) {
        Ok(lowered) => lowered,
        Err(_) => return None,
    };
    let chars = chars_of(&plain.hir)?;
    if !case_sensitive {
        let folded = match lower_with(source, &engine_config(false)) {
            Ok(lowered) => lowered,
            Err(_) => return None,
        };
        let single;
        let parts: &[Hir] = match &folded.hir {
            Hir::Concat(parts) => parts,
            other => {
                single = [other.clone()];
                &single
            }
        };
        if parts.len() != chars.len() {
            return None;
        }
        for (part, c) in parts.iter().zip(&chars) {
            let partners = case_fold_partners(*c);
            match part {
                Hir::Char(found) => {
                    if found != c || !partners.is_empty() {
                        return None;
                    }
                }
                Hir::Class(index) => {
                    let class = folded.classes.get(*index)?;
                    let mut members: Vec<char> = partners;
                    members.push(*c);
                    let mut count: u64 = 0;
                    for range in class.ranges() {
                        count += (range.1 as u64) - (range.0 as u64) + 1;
                    }
                    if count != members.len() as u64 {
                        return None;
                    }
                    for member in &members {
                        if !class.contains(*member) {
                            return None;
                        }
                    }
                }
                _ => return None,
            }
        }
    }
    let mut text = String::new();
    for c in chars {
        text.push(c);
    }
    Some(text)
}

/// The most alternatives [`required_literals`] returns.
const REQUIRED_MAX: usize = 8;
/// The fewest bytes of a literal worth looking for before the VM.
const REQUIRED_MIN_BYTES: usize = 2;
/// How deep [`required_literals`] follows groups; deeper, it gives up.
const REQUIRED_DEPTH: u32 = 32;

/// Literals such that every match of the regular expression `source` holds at least
/// one of them, compared as the search compares (`case_sensitive`). Empty when none is
/// found, which is always a correct answer.
///
/// Read off the case-sensitive lowering: a character that lowering requires is
/// required by the real one too, as itself or, where the search folds case, as one of
/// its case partners, and a case-insensitive [`Needle`] finds all of those. A
/// character under an inline `(?i)` is a class in that lowering and is not used.
pub fn required_literals(source: &str) -> Vec<String> {
    let lowered = match lower_with(source, &engine_config(true)) {
        Ok(lowered) => lowered,
        Err(_) => return Vec::new(),
    };
    match required_in(&lowered.hir, REQUIRED_DEPTH) {
        Some(found) => {
            if weakest(&found) >= REQUIRED_MIN_BYTES {
                found
            } else {
                Vec::new()
            }
        }
        None => Vec::new(),
    }
}

/// The length of the shortest literal: what a set of alternatives is worth.
fn weakest(literals: &[String]) -> usize {
    let mut least = usize::MAX;
    for literal in literals {
        if literal.len() < least {
            least = literal.len();
        }
    }
    if literals.is_empty() { 0 } else { least }
}

/// Keeps the better of two requirements: the longer shortest literal, then the fewer
/// alternatives.
fn keep_better(best: &mut Option<Vec<String>>, candidate: Vec<String>) {
    let better = match best {
        Some(held) => {
            let (a, b) = (weakest(&candidate), weakest(held));
            a > b || (a == b && candidate.len() < held.len())
        }
        None => true,
    };
    if better {
        *best = Some(candidate);
    }
}

fn required_in(hir: &Hir, depth: u32) -> Option<Vec<String>> {
    if depth == 0 {
        return None;
    }
    match hir {
        Hir::Char(c) => {
            if *c == '\n' || *c == '\r' {
                return None;
            }
            Some(vec![String::from(*c)])
        }
        Hir::Capture { sub, .. } => required_in(sub, depth - 1),
        Hir::Repeat { min, sub, .. } => {
            if *min >= 1 {
                required_in(sub, depth - 1)
            } else {
                None
            }
        }
        Hir::Concat(parts) => {
            // Every part is required: the best of them, a run of characters being one.
            let mut best: Option<Vec<String>> = None;
            let mut run = String::new();
            for part in parts {
                let mut in_run = false;
                if let Hir::Char(c) = part {
                    if *c != '\n' && *c != '\r' {
                        run.push(*c);
                        in_run = true;
                    }
                }
                if in_run {
                    continue;
                }
                if !run.is_empty() {
                    keep_better(&mut best, vec![core::mem::take(&mut run)]);
                }
                if let Some(found) = required_in(part, depth - 1) {
                    keep_better(&mut best, found);
                }
            }
            if !run.is_empty() {
                keep_better(&mut best, vec![run]);
            }
            best
        }
        Hir::Alt(branches) => {
            // One of the branches matches: each must require something.
            let mut all: Vec<String> = Vec::new();
            for branch in branches {
                let found = required_in(branch, depth - 1)?;
                for literal in found {
                    if !all.contains(&literal) {
                        all.push(literal);
                    }
                }
                if all.len() > REQUIRED_MAX {
                    return None;
                }
            }
            if all.is_empty() { None } else { Some(all) }
        }
        Hir::Empty | Hir::Class(_) | Hir::Look(_) => None,
    }
}

/// The next line of `text` from byte `start`: where the line ends (without its line
/// feed and without a carriage return just before it) and where the next one starts.
/// `None` at the end of the text. The rule is `str::lines`'.
fn next_line(bytes: &[u8], start: usize) -> Option<(usize, usize)> {
    if start >= bytes.len() {
        return None;
    }
    let mut i = start;
    while i < bytes.len() {
        if bytes[i] == b'\n' {
            let mut end = i;
            if end > start && bytes[end - 1] == b'\r' {
                end -= 1;
            }
            return Some((end, i + 1));
        }
        i += 1;
    }
    Some((bytes.len(), bytes.len()))
}

fn count_line_feeds(bytes: &[u8]) -> usize {
    let mut n = 0;
    for b in bytes {
        if *b == b'\n' {
            n += 1;
        }
    }
    n
}

impl Matcher {
    /// Compiles a pattern, with the literal fast path. `invalid_argument` on `query`
    /// when the query is empty, too long, has too many words, or is not a valid
    /// regular expression; the messages are the reference's.
    pub fn new(pattern: &Pattern) -> Result<Matcher, SearchError> {
        Matcher::with_options(pattern, true)
    }

    /// [`Matcher::new`]; with `literal_fast_path` false every expression goes through
    /// the regex VM, as in the reference.
    pub fn with_options(
        pattern: &Pattern,
        literal_fast_path: bool,
    ) -> Result<Matcher, SearchError> {
        let expressions: Vec<Expr> = match pattern.expressions() {
            Ok(expressions) => expressions,
            Err(error) => return Err(SearchError::invalid("query", error.message())),
        };
        let config = engine_config(pattern.case_sensitive);
        // An escaped literal matches only itself, and a word holds no whitespace. A
        // free-form expression may match across lines, so it is run line by line.
        let query_breaks = pattern.query.contains('\n') || pattern.query.contains('\r');
        let mode_safe = pattern.mode != SearchMode::Regex && !query_breaks;
        let mut terms: Vec<Term> = Vec::with_capacity(expressions.len());
        for expression in &expressions {
            let source = if expression.literal {
                escape(&expression.text)
            } else {
                expression.text.clone()
            };
            let regex = match Regex::with_config(&source, &config) {
                Ok(regex) => regex,
                Err(error) => {
                    return Err(SearchError::invalid(
                        "query",
                        format!("not a valid regular expression: {error}"),
                    ));
                }
            };
            let mut needle: Option<Needle> = None;
            if literal_fast_path {
                if expression.literal {
                    needle = Some(Needle::new(&expression.text, pattern.case_sensitive));
                } else if let Some(literal) =
                    regex_literal(&expression.text, pattern.case_sensitive)
                {
                    needle = Some(Needle::new(&literal, pattern.case_sensitive));
                }
            }
            let line_safe = match &needle {
                Some(needle) => !needle.has_line_break(),
                None => mode_safe,
            };
            let mut required: Vec<Needle> = Vec::new();
            if literal_fast_path && needle.is_none() && !line_safe {
                for literal in required_literals(&source) {
                    required.push(Needle::new(&literal, pattern.case_sensitive));
                }
            }
            terms.push(Term {
                regex,
                needle,
                required,
                line_safe,
            });
        }
        Ok(Matcher { terms })
    }

    /// The number of expressions: 1 for a literal or a regular expression, one per
    /// word otherwise.
    pub fn terms(&self) -> usize {
        self.terms.len()
    }

    /// How many expressions are searched for as substrings.
    pub fn literal_terms(&self) -> usize {
        let mut n = 0;
        for term in &self.terms {
            if term.needle.is_some() {
                n += 1;
            }
        }
        n
    }

    fn term_matches(term: &Term, scratch: &mut Scratch, line: &str) -> bool {
        match &term.needle {
            Some(needle) => needle.is_match(line),
            None => term.regex.is_match_with(scratch, line),
        }
    }

    /// How many expressions match `s`, taken as one line. Used for the path boost.
    pub fn terms_matching(&self, s: &str) -> u32 {
        let mut scratch = Scratch::new();
        let mut count = 0;
        for term in &self.terms {
            if Matcher::term_matches(term, &mut scratch, s) {
                count += 1;
            }
        }
        saturating_u32(count)
    }

    /// The matching lines of `text`, or `None` when the text does not match.
    pub fn match_text(&self, text: &str) -> Option<TextMatch> {
        let mut scratch = Scratch::new();
        let mut found: Vec<(u32, u32)> = Vec::new();
        let mut term_lines: Vec<u32> = Vec::with_capacity(self.terms.len());
        for (i, term) in self.terms.iter().enumerate() {
            let before = found.len();
            if term.line_safe {
                Matcher::whole_pass(term, &mut scratch, text, term_bit(i), &mut found);
            } else if !term.required.is_empty() {
                Matcher::required_pass(term, &mut scratch, text, term_bit(i), &mut found);
            } else {
                Matcher::line_pass(term, &mut scratch, text, term_bit(i), &mut found);
            }
            let lines = found.len() - before;
            if lines == 0 {
                return None;
            }
            term_lines.push(saturating_u32(lines));
        }
        if self.terms.len() > 1 {
            found.sort_unstable();
        }
        let mut lines: Vec<LineMatch> = Vec::with_capacity(found.len());
        for (line, bit) in found {
            let same = match lines.last_mut() {
                Some(last) if last.line == line => {
                    last.terms |= bit;
                    true
                }
                _ => false,
            };
            if !same {
                lines.push(LineMatch { line, terms: bit });
            }
        }
        Some(TextMatch { lines, term_lines })
    }

    /// The definition, applied directly: the expression on every line.
    fn line_pass(
        term: &Term,
        scratch: &mut Scratch,
        text: &str,
        bit: u32,
        found: &mut Vec<(u32, u32)>,
    ) {
        let bytes = text.as_bytes();
        let mut start = 0;
        let mut number: usize = 0;
        while let Some((end, next)) = next_line(bytes, start) {
            number += 1;
            // Both ends are next to an ASCII byte or an end of the text.
            let line = text.get(start..end).unwrap_or("");
            if Matcher::term_matches(term, scratch, line) {
                found.push((saturating_u32(number), bit));
            }
            start = next;
        }
    }

    /// The same lines as [`Matcher::line_pass`], giving the VM only the lines that
    /// hold one of the literals every match holds. No such literal holds a line end,
    /// so each is found inside one line.
    fn required_pass(
        term: &Term,
        scratch: &mut Scratch,
        text: &str,
        bit: u32,
        found: &mut Vec<(u32, u32)>,
    ) {
        let bytes = text.as_bytes();
        // Where the lines to try start.
        let mut starts: Vec<usize> = Vec::new();
        for needle in &term.required {
            let mut at = 0;
            while let Some(hit) = needle.find(bytes, at) {
                let mut start = hit;
                while start > 0 && bytes.get(start - 1) != Some(&b'\n') {
                    start -= 1;
                }
                starts.push(start);
                match next_line(bytes, start) {
                    Some((_, next)) => {
                        // A hit is before its line's end, so this moves forward.
                        if next <= hit {
                            break;
                        }
                        at = next;
                    }
                    None => break,
                }
            }
        }
        if term.required.len() > 1 {
            starts.sort_unstable();
            starts.dedup();
        }
        let mut counted = 0;
        let mut number: usize = 0;
        for start in starts {
            number += count_line_feeds(bytes.get(counted..start).unwrap_or(&[]));
            counted = start;
            let end = match next_line(bytes, start) {
                Some((end, _)) => end,
                None => continue,
            };
            let line = text.get(start..end).unwrap_or("");
            if term.regex.is_match_with(scratch, line) {
                found.push((saturating_u32(number + 1), bit));
            }
        }
    }

    /// The same lines for an expression that cannot match a line end: one pass over
    /// the text, jumping from each match to the start of the next line.
    fn whole_pass(
        term: &Term,
        scratch: &mut Scratch,
        text: &str,
        bit: u32,
        found: &mut Vec<(u32, u32)>,
    ) {
        let bytes = text.as_bytes();
        // `counted` bytes of the text lie before the current position, holding `line`
        // line feeds.
        let mut at = 0;
        let mut counted = 0;
        let mut line: usize = 0;
        while at <= bytes.len() {
            let start = match &term.needle {
                Some(needle) => needle.find(bytes, at),
                None => match term.regex.find_at_with(scratch, text, at) {
                    Some(m) => Some(m.start()),
                    None => None,
                },
            };
            let start = match start {
                Some(start) => start,
                None => break,
            };
            line += count_line_feeds(bytes.get(counted..start).unwrap_or(&[]));
            found.push((saturating_u32(line + 1), bit));
            // Continue after this line: more matches on it change nothing.
            let rest = bytes.get(start..).unwrap_or(&[]);
            let mut offset: Option<usize> = None;
            for (k, b) in rest.iter().enumerate() {
                if *b == b'\n' {
                    offset = Some(k);
                    break;
                }
            }
            match offset {
                Some(offset) => {
                    at = start + offset + 1;
                    counted = at;
                    line += 1;
                }
                None => break,
            }
        }
    }
}

impl LineMatcher for Matcher {
    fn terms(&self) -> usize {
        self.terms.len()
    }

    fn is_match(&self, term: usize, line: &str) -> bool {
        match self.terms.get(term) {
            Some(term) => match &term.needle {
                Some(needle) => needle.is_match(line),
                None => term.regex.is_match(line),
            },
            None => false,
        }
    }
}
