//! exo_regex: regular expressions for the Exograph server's text search, in place of
//! the `regex` crate.
//!
//! - [`Regex`] compiles a pattern in the `regex` crate's syntax and searches `&str`
//!   text: [`Regex::is_match`], [`Regex::find`], [`Regex::find_at`],
//!   [`Regex::find_iter`], with byte offsets. [`RegexBuilder`] sets the flags the
//!   server sets (`case_insensitive`, `multi_line`) and the others.
//! - Matching is a Pike VM: time linear in the text for every pattern, no
//!   backtracking, and the leftmost-first match the `regex` crate reports.
//! - [`parse`] gives the syntax tree ([`Ast`]) and [`lower`] the tree with flags and
//!   classes resolved ([`Hir`]), for callers that read a pattern, such as the trigram
//!   planner.
//! - Pattern length, nesting depth and compiled size are limited ([`Config`]); a
//!   pattern over a limit is an [`Error`], never a panic.
//! - [`escape`] quotes a literal.
//!
//! There are no capture groups in the results: the server does not use them. Groups
//! are parsed, named or not, and match as plain groups. See `NOTES.md` for the
//! differences from the `regex` crate.

// Style the conventions ask for (indices, plain `match`, no `if let` chains) and
// clippy would rewrite.
#![allow(
    clippy::collapsible_if,
    clippy::manual_map,
    clippy::manual_unwrap_or_default,
    clippy::needless_range_loop,
    clippy::question_mark,
    clippy::type_complexity,
    clippy::while_let_loop
)]

pub mod ast;
mod class;
mod compile;
mod error;
mod hir;
mod parse;
mod tables;
mod unicode;
mod vm;

#[cfg(test)]
mod tests;

pub use ast::Ast;
pub use class::{ClassSet, MAX_CODE_POINT, case_fold_partners};
pub use error::{Error, ErrorKind};
pub use hir::{Hir, Look, Lowered, lower, lower_with};
pub use parse::{
    Config, DEFAULT_NEST_LIMIT, DEFAULT_PATTERN_LIMIT, DEFAULT_PROGRAM_LIMIT,
    is_escapeable_character, is_meta_character, parse, parse_with,
};
pub use tables::UNICODE_VERSION;
pub use unicode::{
    general_category, is_alphabetic, is_alphanumeric, is_whitespace, is_word, is_word_ascii,
};
pub use vm::Scratch;

use compile::Program;

/// A compiled regular expression.
#[derive(Clone, Debug)]
pub struct Regex {
    pattern: String,
    program: Program,
}

/// One match: a range of bytes of the searched text.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Match<'h> {
    text: &'h str,
    start: usize,
    end: usize,
}

impl<'h> Match<'h> {
    /// The byte offset of the first character of the match.
    pub fn start(&self) -> usize {
        self.start
    }

    /// The byte offset just after the match.
    pub fn end(&self) -> usize {
        self.end
    }

    pub fn range(&self) -> std::ops::Range<usize> {
        self.start..self.end
    }

    pub fn len(&self) -> usize {
        self.end - self.start
    }

    pub fn is_empty(&self) -> bool {
        self.start == self.end
    }

    /// The matched text.
    pub fn as_str(&self) -> &'h str {
        match self.text.get(self.start..self.end) {
            Some(matched) => matched,
            None => "",
        }
    }
}

impl Regex {
    /// Compiles `pattern` with the default flags: case-sensitive, `^` and `$` at the
    /// ends of the text only, Unicode classes.
    pub fn new(pattern: &str) -> Result<Regex, Error> {
        Regex::with_config(pattern, &Config::default())
    }

    /// Compiles `pattern` with the given flags and limits.
    pub fn with_config(pattern: &str, config: &Config) -> Result<Regex, Error> {
        let lowered = lower_with(pattern, config)?;
        let program = compile::compile(lowered, config.program_limit)?;
        Ok(Regex {
            pattern: pattern.to_string(),
            program,
        })
    }

    /// The pattern as it was given.
    pub fn as_str(&self) -> &str {
        self.pattern.as_str()
    }

    /// The number of instructions of the compiled program. A search does at most this
    /// much work per character of the text.
    pub fn program_len(&self) -> usize {
        self.program.insts.len()
    }

    /// Whether the pattern matches anywhere in `text`.
    pub fn is_match(&self, text: &str) -> bool {
        let mut scratch = Scratch::new();
        self.is_match_with(&mut scratch, text)
    }

    /// [`Regex::is_match`] with working memory that is reused: for many short texts.
    pub fn is_match_with(&self, scratch: &mut Scratch, text: &str) -> bool {
        vm::search(&self.program, scratch, text, 0, true).is_some()
    }

    /// The leftmost-first match in `text`.
    pub fn find<'h>(&self, text: &'h str) -> Option<Match<'h>> {
        self.find_at(text, 0)
    }

    /// The leftmost-first match that starts at byte `start` or later. The text before
    /// `start` still counts for `^`, `\b` and the like. `None` if `start` is past the
    /// end of the text or not at a character boundary.
    pub fn find_at<'h>(&self, text: &'h str, start: usize) -> Option<Match<'h>> {
        let mut scratch = Scratch::new();
        self.find_at_with(&mut scratch, text, start)
    }

    /// [`Regex::find_at`] with working memory that is reused.
    pub fn find_at_with<'h>(
        &self,
        scratch: &mut Scratch,
        text: &'h str,
        start: usize,
    ) -> Option<Match<'h>> {
        let (start, end) = vm::search(&self.program, scratch, text, start, false)?;
        Some(Match { text, start, end })
    }

    /// The matches in `text` that do not overlap, from left to right. An empty match
    /// directly after another match is not reported.
    pub fn find_iter<'r, 'h>(&'r self, text: &'h str) -> Matches<'r, 'h> {
        Matches {
            regex: self,
            text,
            at: 0,
            last_end: None,
            scratch: Scratch::new(),
        }
    }
}

/// The iterator of [`Regex::find_iter`].
#[derive(Debug)]
pub struct Matches<'r, 'h> {
    regex: &'r Regex,
    text: &'h str,
    /// Where the next search starts; past the end when the iterator is done.
    at: usize,
    last_end: Option<usize>,
    scratch: Scratch,
}

/// The offset of the character boundary after `at`, or one past the end.
fn next_boundary(text: &str, at: usize) -> usize {
    let bytes = text.as_bytes();
    let mut next = at + 1;
    while let Some(b) = bytes.get(next) {
        if *b & 0xC0 != 0x80 {
            break;
        }
        next += 1;
    }
    next
}

impl<'r, 'h> Iterator for Matches<'r, 'h> {
    type Item = Match<'h>;

    fn next(&mut self) -> Option<Match<'h>> {
        if self.at > self.text.len() {
            return None;
        }
        let mut found = self
            .regex
            .find_at_with(&mut self.scratch, self.text, self.at);
        if let Some(m) = found {
            if m.is_empty() && self.last_end == Some(m.end()) {
                // An empty match where the last match ended: look one character on.
                self.at = next_boundary(self.text, self.at);
                if self.at > self.text.len() {
                    return None;
                }
                found = self
                    .regex
                    .find_at_with(&mut self.scratch, self.text, self.at);
            }
        }
        match found {
            Some(m) => {
                self.at = m.end();
                self.last_end = Some(m.end());
                Some(m)
            }
            None => {
                self.at = self.text.len() + 1;
                None
            }
        }
    }
}

/// A builder of a [`Regex`], with the `regex` crate's method names.
#[derive(Clone, Debug)]
pub struct RegexBuilder {
    pattern: String,
    config: Config,
}

impl RegexBuilder {
    pub fn new(pattern: &str) -> RegexBuilder {
        RegexBuilder {
            pattern: pattern.to_string(),
            config: Config::default(),
        }
    }

    /// The `i` flag.
    pub fn case_insensitive(&mut self, yes: bool) -> &mut RegexBuilder {
        self.config.case_insensitive = yes;
        self
    }

    /// The `m` flag.
    pub fn multi_line(&mut self, yes: bool) -> &mut RegexBuilder {
        self.config.multi_line = yes;
        self
    }

    /// The `s` flag.
    pub fn dot_matches_new_line(&mut self, yes: bool) -> &mut RegexBuilder {
        self.config.dot_matches_new_line = yes;
        self
    }

    /// The `U` flag.
    pub fn swap_greed(&mut self, yes: bool) -> &mut RegexBuilder {
        self.config.swap_greed = yes;
        self
    }

    /// The `x` flag.
    pub fn ignore_whitespace(&mut self, yes: bool) -> &mut RegexBuilder {
        self.config.ignore_whitespace = yes;
        self
    }

    /// The `u` flag, on by default.
    pub fn unicode(&mut self, yes: bool) -> &mut RegexBuilder {
        self.config.unicode = yes;
        self
    }

    /// The `R` flag.
    pub fn crlf(&mut self, yes: bool) -> &mut RegexBuilder {
        self.config.crlf = yes;
        self
    }

    /// [`Config::nest_limit`].
    pub fn nest_limit(&mut self, limit: u32) -> &mut RegexBuilder {
        self.config.nest_limit = limit;
        self
    }

    /// [`Config::program_limit`].
    pub fn program_limit(&mut self, limit: usize) -> &mut RegexBuilder {
        self.config.program_limit = limit;
        self
    }

    /// [`Config::pattern_limit`].
    pub fn pattern_limit(&mut self, limit: usize) -> &mut RegexBuilder {
        self.config.pattern_limit = limit;
        self
    }

    pub fn build(&self) -> Result<Regex, Error> {
        Regex::with_config(&self.pattern, &self.config)
    }
}

/// `text` with every character that has a meaning in the syntax escaped, so that the
/// result matches `text` and nothing else. The same characters as `regex::escape`.
pub fn escape(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for c in text.chars() {
        if is_meta_character(c) {
            out.push('\\');
        }
        out.push(c);
    }
    out
}
