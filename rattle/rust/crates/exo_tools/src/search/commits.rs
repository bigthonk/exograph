//! Scopes `commits` and `diffs`: commit messages and changed lines along the
//! first-parent chain of one tracked ref. The reference's `src/history/search.rs`.
//!
//! - `commits`: a message matches when every expression matches one of its lines. In
//!   `words` and `literal` mode the reference first asks its full-text table
//!   (`commit_text`: subject and body of every commit of the repository, FTS5,
//!   `unicode61`) which commits hold the words, and takes them in the order of its
//!   bm25, the subject weighted double. There is no such table here: the same
//!   documents are read from git and the same numbers are worked out from them
//!   ([`Corpus`]). In `words` mode the score is that bm25; otherwise it is the number of
//!   matching lines, plus one when the subject is among them, and bm25 only orders
//!   commits with the same score.
//! - `diffs`: `exo_history::pickaxe::scan_diffs`; the score is the number of matching
//!   added and removed lines.

use std::cmp::Ordering;
use std::collections::BTreeMap;

use exo_git::Oid;
use exo_history::pickaxe::LineMatch;
use exo_history::query::{Commit, Filter, Range, View, Walk};
use exo_history::when::format_rfc3339;
use exo_history::{RepoSource, Source};
use exo_json::{ObjectBuilder, Value};
use exo_regex::Regex;
use exo_search::Needle;
use exo_text::plan::{Pattern, SearchMode, query_words};
use exo_text::rank::total_cmp;

use super::{AuthorArg, Scope};
use crate::err::{self, Result};
use crate::store::RepoView;

/// Commit messages one scan reads from git before it stops and says so.
pub(crate) const SCAN_MAX_MESSAGES: usize = 20_000;

const K1: f64 = 1.2;
const B: f64 = 0.75;
const SUBJECT_WEIGHT: f64 = 2.0;
const BODY_WEIGHT: f64 = 1.0;

// ---------------------------------------------------------------------------
// The pattern, line by line
// ---------------------------------------------------------------------------

enum Part {
    Literal(Needle),
    Regex(Regex),
}

/// The expressions of a pattern: a text matches when every one of them matches
/// somewhere in it, and a line is a matching line when any of them matches it.
pub(crate) struct Terms {
    parts: Vec<Part>,
    /// No expression can match across a line end.
    literal: bool,
}

impl Terms {
    pub(crate) fn of(pattern: &Pattern) -> Result<Terms> {
        let expressions = match pattern.expressions() {
            Ok(expressions) => expressions,
            Err(e) => return Err(err::invalid("query", &e.message())),
        };
        let config = exo_search::engine_config(pattern.case_sensitive);
        let mut parts = Vec::with_capacity(expressions.len());
        for expression in &expressions {
            if expression.literal {
                parts.push(Part::Literal(Needle::new(
                    &expression.text,
                    pattern.case_sensitive,
                )));
            } else {
                match Regex::with_config(&expression.text, &config) {
                    Ok(regex) => parts.push(Part::Regex(regex)),
                    Err(e) => {
                        return Err(err::invalid(
                            "query",
                            &format!("not a valid regular expression: {e}"),
                        ));
                    }
                }
            }
        }
        Ok(Terms {
            parts,
            literal: pattern.mode != SearchMode::Regex,
        })
    }

    fn part_matches(&self, part: usize, text: &str) -> bool {
        match self.parts.get(part) {
            Some(Part::Literal(needle)) => needle.is_match(text),
            Some(Part::Regex(regex)) => regex.is_match(text),
            None => false,
        }
    }
}

impl LineMatch for Terms {
    fn parts(&self) -> usize {
        self.parts.len()
    }

    fn matches(&self, part: usize, text: &str) -> bool {
        self.part_matches(part, text)
    }

    fn whole_text_first(&self) -> bool {
        self.literal
    }
}

/// How a message matched.
#[derive(Debug, PartialEq)]
struct MessageMatch {
    /// The matching lines, verbatim, in message order.
    lines: Vec<String>,
    count: u64,
    /// The subject line is among them.
    subject: bool,
}

/// Matches a commit message line by line; `None` when some expression matches no line.
fn match_message(message: &str, terms: &Terms) -> Option<MessageMatch> {
    let n = terms.parts.len();
    let mut satisfied = vec![false; n];
    let mut found = MessageMatch {
        lines: Vec::new(),
        count: 0,
        subject: false,
    };
    for (index, line) in message.lines().enumerate() {
        let mut any = false;
        for part in 0..n {
            if terms.part_matches(part, line) {
                if let Some(slot) = satisfied.get_mut(part) {
                    *slot = true;
                }
                any = true;
            }
        }
        if any {
            found.count += 1;
            if index == 0 {
                found.subject = true;
            }
            found.lines.push(line.to_string());
        }
    }
    if found.count == 0 {
        return None;
    }
    for s in &satisfied {
        if !*s {
            return None;
        }
    }
    Some(found)
}

// ---------------------------------------------------------------------------
// The full-text question
// ---------------------------------------------------------------------------

/// One phrase of the full-text query: tokens next to each other in one column, the
/// last one a prefix when asked.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Phrase {
    tokens: Vec<String>,
    prefix: bool,
}

fn has_ascii_alphanumeric(text: &str) -> bool {
    for c in text.chars() {
        if c.is_ascii_alphanumeric() {
            return true;
        }
    }
    false
}

fn phrase_of(text: &str, prefix: bool, out: &mut Vec<Phrase>) {
    let tokens = exo_notes::text::tokens(text);
    if !tokens.is_empty() {
        out.push(Phrase { tokens, prefix });
    }
}

/// The phrases of a `words` query: every word that holds an ASCII letter or digit, as
/// a whole word. Empty when no word narrows anything.
fn words_phrases(query: &str) -> Vec<Phrase> {
    let mut out = Vec::new();
    for word in query_words(query) {
        if has_ascii_alphanumeric(word) {
            phrase_of(word, false, &mut out);
        }
    }
    out
}

/// Phrases that every message holding `literal` as a substring matches. The literal is
/// cut where the tokenizer cuts; its first run may be the end of a longer word and is
/// left out, its last run may be the start of one and is asked for as a prefix.
fn literal_phrases(literal: &str) -> Vec<Phrase> {
    let mut out = Vec::new();
    let mut start: Option<usize> = None;
    let mut runs: Vec<(usize, usize)> = Vec::new();
    for (at, c) in literal.char_indices() {
        let is_word = c.is_ascii_alphanumeric() || !c.is_ascii();
        match (is_word, start) {
            (true, None) => start = Some(at),
            (false, Some(from)) => {
                runs.push((from, at));
                start = None;
            }
            _ => {}
        }
    }
    if let Some(from) = start {
        runs.push((from, literal.len()));
    }
    for (from, to) in runs {
        let run = match literal.get(from..to) {
            Some(run) => run,
            None => continue,
        };
        if from == 0 || !has_ascii_alphanumeric(run) {
            continue;
        }
        phrase_of(run, to >= literal.len(), &mut out);
    }
    out
}

/// How often `phrase` occurs in the tokens of one column.
fn occurrences(tokens: &[String], phrase: &Phrase) -> u64 {
    let n = phrase.tokens.len();
    if n == 0 || tokens.len() < n {
        return 0;
    }
    let last = n - 1;
    let mut count = 0u64;
    for at in 0..=(tokens.len() - n) {
        let mut same = true;
        for k in 0..n {
            let (have, want) = match (tokens.get(at + k), phrase.tokens.get(k)) {
                (Some(have), Some(want)) => (have, want),
                _ => {
                    same = false;
                    break;
                }
            };
            let equal = if k == last && phrase.prefix {
                have.starts_with(want.as_str())
            } else {
                have == want
            };
            if !equal {
                same = false;
                break;
            }
        }
        if same {
            count += 1;
        }
    }
    count
}

/// What the full-text table knows of one commit.
struct Doc {
    /// Per phrase: its occurrences, those in the subject weighted double.
    freqs: Vec<f64>,
    /// Tokens in subject and body.
    tokens: u64,
    /// The message, kept for a commit that holds every phrase.
    message: Option<String>,
}

fn doc_of(message: String, phrases: &[Phrase]) -> Doc {
    let subject = exo_notes::text::tokens(exo_history::source::subject_of(&message));
    let body = exo_notes::text::tokens(exo_history::source::body_of(&message));
    let mut freqs = Vec::with_capacity(phrases.len());
    let mut all = true;
    for phrase in phrases {
        let in_subject = occurrences(&subject, phrase);
        let in_body = occurrences(&body, phrase);
        if in_subject == 0 && in_body == 0 {
            all = false;
        }
        freqs.push(SUBJECT_WEIGHT * in_subject as f64 + BODY_WEIGHT * in_body as f64);
    }
    Doc {
        freqs,
        tokens: (subject.len() as u64).saturating_add(body.len() as u64),
        message: if all { Some(message) } else { None },
    }
}

/// The messages of every commit the repository's tracked refs reach, as the phrases
/// see them.
struct Corpus {
    docs: BTreeMap<Oid, Doc>,
    /// The inverse document frequency of each phrase.
    idf: Vec<f64>,
    /// The mean number of tokens of a message.
    mean: f64,
}

fn idf_of(rows: u64, holding: u64) -> f64 {
    let idf = ((rows as f64 - holding as f64 + 0.5) / (holding as f64 + 0.5)).ln();
    if idf <= 0.0 { 1e-6 } else { idf }
}

impl Corpus {
    fn of(docs: BTreeMap<Oid, Doc>, phrases: usize) -> Corpus {
        let mut holding = vec![0u64; phrases];
        let mut tokens = 0u64;
        for doc in docs.values() {
            tokens = tokens.saturating_add(doc.tokens);
            for (i, freq) in doc.freqs.iter().enumerate() {
                if *freq > 0.0 {
                    if let Some(slot) = holding.get_mut(i) {
                        *slot += 1;
                    }
                }
            }
        }
        let rows = docs.len() as u64;
        let mut idf = Vec::with_capacity(phrases);
        for n in &holding {
            idf.push(idf_of(rows, *n));
        }
        let mean = if rows == 0 {
            0.0
        } else {
            tokens as f64 / rows as f64
        };
        Corpus { docs, idf, mean }
    }

    /// FTS5's `bm25(commit_text, 2.0, 1.0)` of a commit that holds every phrase:
    /// smaller is better. `None` for a commit that does not hold them all.
    fn rank(&self, oid: &Oid) -> Option<f64> {
        let doc = match self.docs.get(oid) {
            Some(doc) => doc,
            None => return None,
        };
        if doc.message.is_none() {
            return None;
        }
        let length = if self.mean > 0.0 {
            doc.tokens as f64 / self.mean
        } else {
            0.0
        };
        let mut score = 0.0_f64;
        for (i, freq) in doc.freqs.iter().enumerate() {
            let idf = match self.idf.get(i) {
                Some(idf) => *idf,
                None => continue,
            };
            score += idf * ((*freq * (K1 + 1.0)) / (*freq + K1 * (1.0 - B + B * length)));
        }
        Some(-score)
    }
}

fn read_corpus(view: &mut RepoView, phrases: &[Phrase]) -> Result<Corpus> {
    let mut docs: BTreeMap<Oid, Doc> = BTreeMap::new();
    for head in 0..view.heads.len() {
        let parts = view.history_parts(head)?;
        let index = parts.index;
        let mut source = RepoSource::new(parts.repo);
        for row in &index.commits {
            if docs.contains_key(&row.oid) {
                continue;
            }
            // A commit git no longer reads has no words to ask about.
            if let Ok(info) = source.commit(&row.oid) {
                docs.insert(row.oid, doc_of(info.message, phrases));
            }
        }
    }
    Ok(Corpus::of(docs, phrases.len()))
}

// ---------------------------------------------------------------------------
// The scan
// ---------------------------------------------------------------------------

/// A `search` call narrowed to scopes `commits` and `diffs` in one repository.
pub(crate) struct Query<'a> {
    pub pattern: &'a Pattern,
    pub terms: &'a Terms,
    pub messages: bool,
    pub diffs: bool,
    pub path: Option<&'a str>,
    pub author: Option<&'a AuthorArg>,
    pub since: Option<Oid>,
    pub until: Option<Oid>,
}

/// One matching commit, small: its detail is read when a page shows it.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct Hit {
    pub repo: String,
    /// The tracked head whose index `seq` counts in.
    pub head: usize,
    pub seq: u32,
    pub oid: Oid,
    pub score: f64,
    /// The matching lines; of a diff, each with its sign.
    pub lines: Vec<String>,
}

pub(crate) struct Scan {
    /// The tracked head whose index the commits are counted in: the one asked about,
    /// unless `until` is a commit only another tracked ref reaches.
    pub head: usize,
    /// Score descending, then the order the scan met them in.
    pub messages: Vec<Hit>,
    pub diffs: Vec<Hit>,
    pub truncated: bool,
    /// Where a cut diff scan stopped.
    pub resume: Option<Oid>,
}

fn author_filter(author: Option<&AuthorArg>) -> Option<exo_history::query::AuthorFilter> {
    let author = match author {
        Some(author) => author,
        None => return None,
    };
    Some(exo_history::query::AuthorFilter {
        person: author.person.clone(),
        kind: match &author.kind {
            Some(kind) => exo_history::contrib::AuthorKind::parse(kind),
            None => None,
        },
        agent: author.agent.clone(),
        model: author.model.clone(),
        id: author.id.clone(),
        principal: author.principal.clone(),
    })
}

fn holds(view: &mut RepoView, head: usize, commit: &Oid) -> Result<bool> {
    let parts = view.history_parts(head)?;
    Ok(parts.index.commit_seq(commit).is_some())
}

/// Score descending; the sort is stable, so equal scores keep the order they came in.
fn best_first(hits: &mut [Hit]) {
    hits.sort_by(|a, b| total_cmp(b.score, a.score));
}

pub(crate) fn scan(view: &mut RepoView, head: usize, query: &Query<'_>) -> Result<Scan> {
    let mut out = Scan {
        head,
        messages: Vec::new(),
        diffs: Vec::new(),
        truncated: false,
        resume: None,
    };
    if !(query.messages || query.diffs) {
        return Ok(out);
    }
    // The reference keeps one table of commits for a repository, so `until` may be a
    // commit that the ref asked about does not reach: the walk starts there all the
    // same. Here each ref has its own index, and the one that holds the commit serves.
    let asked = head;
    let mut head = head;
    if let Some(until) = &query.until {
        if !holds(view, head, until)? {
            for other in 0..view.heads.len() {
                if other != asked && holds(view, other, until)? {
                    head = other;
                    break;
                }
            }
        }
    }
    out.head = head;
    let phrases = if query.messages {
        match query.pattern.mode {
            SearchMode::Words => words_phrases(&query.pattern.query),
            SearchMode::Literal => literal_phrases(&query.pattern.query),
            SearchMode::Regex => Vec::new(),
        }
    } else {
        Vec::new()
    };
    let corpus = if phrases.is_empty() {
        None
    } else {
        Some(read_corpus(view, &phrases)?)
    };

    let repo = view.repo_id.clone();
    let parts = view.history_parts(head)?;
    let index = parts.index;
    let lookup = parts.lookup;
    let mut source = RepoSource::new(parts.repo);
    let mut hv = View {
        index,
        lookup,
        source: &mut source,
        repo_id: parts.repo_id,
        ref_name: parts.ref_name,
    };
    let author = author_filter(query.author);
    let filter = match Filter::build(&mut hv, query.path, None, author.as_ref(), false) {
        Ok(filter) => filter,
        Err(e) => return Err(err::history(&e)),
    };
    let range = Range {
        since: query.since,
        until: query.until,
        first_parent: true,
        after: None,
        at: None,
        merges: false,
    };

    if query.messages {
        let mut walk = match Walk::new(&mut hv, &range) {
            Ok(walk) => walk,
            Err(e) => return Err(err::history(&e)),
        };
        // The full-text table is asked along the chain only: an `until` off it is
        // walked without it.
        let until = match query.until {
            Some(until) => Some(until),
            None => index.head(),
        };
        let on_chain = match until {
            Some(until) => match index.commit_seq(&until) {
                Some(seq) => lookup.ord_of(seq).is_some(),
                None => false,
            },
            None => false,
        };
        let words = query.pattern.mode == SearchMode::Words;
        // The commits to check, in order, each with its bm25 when the table ranked it.
        let mut candidates: Vec<(u32, Option<f64>)> = Vec::new();
        let narrowed = if on_chain && head == asked {
            corpus.as_ref()
        } else {
            None
        };
        while let Some(seq) = walk.next(index, lookup) {
            match narrowed {
                Some(corpus) => {
                    let oid = match index.commits.get(seq as usize) {
                        Some(row) => row.oid,
                        None => continue,
                    };
                    if let Some(rank) = corpus.rank(&oid) {
                        candidates.push((seq, Some(rank)));
                    }
                }
                None => candidates.push((seq, None)),
            }
        }
        if narrowed.is_some() {
            // Best first; the walk is newest first and the sort is stable.
            candidates.sort_by(|a, b| match (a.1, b.1) {
                (Some(x), Some(y)) => total_cmp(x, y),
                _ => Ordering::Equal,
            });
        }
        let mut read = 0usize;
        for (seq, rank) in candidates {
            if !filter.accepts(index, seq) {
                continue;
            }
            if read >= SCAN_MAX_MESSAGES {
                out.truncated = true;
                break;
            }
            read += 1;
            let oid = match index.commits.get(seq as usize) {
                Some(row) => row.oid,
                None => continue,
            };
            let kept = match narrowed {
                Some(corpus) => match corpus.docs.get(&oid) {
                    Some(doc) => doc.message.as_deref(),
                    None => None,
                },
                None => None,
            };
            let found = match kept {
                Some(message) => match_message(message, query.terms),
                None => match hv.source.commit(&oid) {
                    Ok(info) => match_message(&info.message, query.terms),
                    Err(e) => return Err(err::history(&e)),
                },
            };
            let found = match found {
                Some(found) => found,
                None => continue,
            };
            let score = match rank {
                // bm25 is smaller for a better match.
                Some(rank) => {
                    if words {
                        -rank
                    } else {
                        (found.count + u64::from(found.subject)) as f64
                    }
                }
                None => (found.count + u64::from(found.subject)) as f64,
            };
            out.messages.push(Hit {
                repo: repo.clone(),
                head,
                seq,
                oid,
                score,
                lines: found.lines,
            });
        }
    }

    if query.diffs {
        let found =
            match exo_history::pickaxe::scan_diffs(&mut hv, &range, &filter, query.terms, None) {
                Ok(found) => found,
                Err(e) => return Err(err::history(&e)),
            };
        if found.truncated {
            out.truncated = true;
        }
        // Where a cut diff scan stopped: every commit after it was read in full.
        out.resume = found.resume;
        for m in found.items {
            let oid = match index.commits.get(m.seq as usize) {
                Some(row) => row.oid,
                None => continue,
            };
            out.diffs.push(Hit {
                repo: repo.clone(),
                head,
                seq: m.seq,
                oid,
                score: m.count as f64,
                lines: m.lines,
            });
        }
    }

    best_first(&mut out.messages);
    best_first(&mut out.diffs);
    Ok(out)
}

/// Per commit of `seqs`: the paths it changed against its first parent.
pub(crate) fn changed_paths(
    view: &mut RepoView,
    head: usize,
    seqs: &[u32],
) -> Result<Vec<Vec<String>>> {
    let parts = view.history_parts(head)?;
    let index = parts.index;
    let mut out = Vec::with_capacity(seqs.len());
    for seq in seqs {
        let mut paths = Vec::new();
        for change in index.changes_of(*seq) {
            paths.push(index.strings.get(change.path).to_string());
        }
        out.push(paths);
    }
    Ok(out)
}

/// Per commit: `Name <email>` of its author after the `.mailmap` at the head.
pub(crate) fn author_keys(
    view: &mut RepoView,
    head: usize,
    commits: &[Oid],
) -> Result<Vec<String>> {
    let parts = view.history_parts(head)?;
    let mut source = RepoSource::new(parts.repo);
    let mut hv = View {
        index: parts.index,
        lookup: parts.lookup,
        source: &mut source,
        repo_id: parts.repo_id,
        ref_name: parts.ref_name,
    };
    match exo_history::query::author_keys(&mut hv, commits) {
        Ok(keys) => Ok(keys),
        Err(e) => Err(err::history(&e)),
    }
}

// ---------------------------------------------------------------------------
// The answer
// ---------------------------------------------------------------------------

fn commit_json(repo: &str, commit: &Commit) -> Value {
    let mut out = ObjectBuilder::new()
        .field("loc", crate::out::commit_loc(repo, &commit.oid))
        .field("time", format_rfc3339(commit.time))
        .field("subject", commit.subject.as_str());
    if let Some((name, email)) = &commit.author {
        out = out.field(
            "author",
            ObjectBuilder::new()
                .field("name", name.as_str())
                .field("email", email.as_str())
                .build(),
        );
    }
    if let Some(parents) = &commit.parents {
        let mut list = Vec::with_capacity(parents.len());
        for parent in parents {
            list.push(Value::from(parent.to_hex()));
        }
        out = out.field("parents", Value::Array(list));
    }
    if let Some(body) = &commit.body {
        out = out.field("body", body.as_str());
    }
    if let Some(files) = &commit.files {
        let mut list = Vec::with_capacity(files.len());
        for file in files {
            let mut one = ObjectBuilder::new()
                .field("path", file.path.as_str())
                .field("status", file.status.letter());
            if let Some(added) = file.added {
                one = one.field("added", added);
            }
            if let Some(deleted) = file.deleted {
                one = one.field("deleted", deleted);
            }
            list.push(one.build());
        }
        out = out.field("files", Value::Array(list));
    }
    if let Some(symbols) = &commit.symbols {
        let mut list = Vec::with_capacity(symbols.len());
        for touch in symbols {
            list.push(
                ObjectBuilder::new()
                    .field("path", touch.path.as_str())
                    .field("symbol", touch.symbol.as_str())
                    .field("touch", touch.touch.letter())
                    .build(),
            );
        }
        out = out.field("symbols", Value::Array(list));
    }
    if let Some(contrib) = &commit.contrib {
        let mut list = Vec::with_capacity(contrib.len());
        for c in contrib {
            let mut one = ObjectBuilder::new().field("kind", c.kind.as_str());
            if let Some(name) = &c.name {
                one = one.field("name", name.as_str());
            }
            if let Some(tool) = &c.tool {
                one = one.field("tool", tool.as_str());
            }
            if let Some(model) = &c.model {
                one = one.field("model", model.as_str());
            }
            list.push(
                one.field("signal", c.signal)
                    .field("tier", u64::from(c.tier))
                    .build(),
            );
        }
        out = out.field("contrib", Value::Array(list));
    }
    if commit.cut {
        out = out.field("cut", true);
    }
    out.build()
}

/// One hit as the answer holds it; at `detailed` with its lines and the commit.
pub(crate) fn hit_json(
    view: &mut RepoView,
    hit: &Hit,
    scope: Scope,
    score: f64,
    detailed: bool,
) -> Result<Value> {
    let mut out = ObjectBuilder::new()
        .field("loc", crate::out::commit_loc(&hit.repo, &hit.oid))
        .field("scope", scope.as_str())
        .field("score", score);
    if !detailed {
        return Ok(out.build());
    }
    out = out.field("text", crate::out::strings(&hit.lines));
    let parts = view.history_parts(hit.head)?;
    // The index the scan counted in must still be the one that is open.
    let same = match parts.index.commits.get(hit.seq as usize) {
        Some(row) => row.oid == hit.oid,
        None => false,
    };
    if !same {
        return Err(err::not_indexed(
            "the index changed under this search; make the call again",
        ));
    }
    let mut source = RepoSource::new(parts.repo);
    let mut hv = View {
        index: parts.index,
        lookup: parts.lookup,
        source: &mut source,
        repo_id: parts.repo_id,
        ref_name: parts.ref_name,
    };
    let mut commit = match exo_history::query::to_commit(&mut hv, hit.seq, true) {
        Ok(commit) => commit,
        Err(e) => return Err(err::history(&e)),
    };
    exo_history::query::bound_detail(&mut commit);
    Ok(out.field("commit", commit_json(&hit.repo, &commit)).build())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn terms(query: &str, mode: SearchMode) -> Terms {
        match Terms::of(&Pattern {
            query: query.to_string(),
            mode,
            case_sensitive: false,
        }) {
            Ok(terms) => terms,
            Err(e) => panic!("{}", e.message),
        }
    }

    fn phrase(tokens: &[&str], prefix: bool) -> Phrase {
        let mut out = Vec::new();
        for t in tokens {
            out.push(t.to_string());
        }
        Phrase {
            tokens: out,
            prefix,
        }
    }

    #[test]
    fn a_message_matches_when_every_word_is_on_some_line() {
        let t = terms("quote cache", SearchMode::Words);
        let found = match_message(
            "Fix the Quote path\n\nThe cache went stale.\nUnrelated.\n",
            &t,
        )
        .unwrap();
        assert_eq!(found.count, 2);
        assert!(found.subject);
        assert_eq!(
            found.lines,
            vec![
                "Fix the Quote path".to_string(),
                "The cache went stale.".to_string()
            ]
        );
        assert_eq!(match_message("Fix the quote path\n", &t), None);
        assert_eq!(match_message("", &t), None);
    }

    #[test]
    fn a_regular_expression_is_matched_within_lines() {
        let t = terms("^fix.*cache$", SearchMode::Regex);
        assert!(match_message("fix the cache\nmore", &t).is_some());
        assert!(match_message("fix the\ncache", &t).is_none());
        let found = match_message("body first\nfix cache", &t).unwrap();
        assert!(!found.subject);
        assert_eq!(found.count, 1);
    }

    #[test]
    fn words_ask_for_whole_words_that_hold_a_letter_or_digit() {
        assert_eq!(
            words_phrases("Fix -- foo.bar é"),
            vec![phrase(&["fix"], false), phrase(&["foo", "bar"], false)]
        );
        assert!(words_phrases("-- ++").is_empty());
    }

    #[test]
    fn a_literal_asks_for_its_inner_runs_and_its_last_as_a_prefix() {
        // The first run may be the end of a longer word.
        assert_eq!(
            literal_phrases("fix the cach"),
            vec![phrase(&["the"], false), phrase(&["cach"], true)]
        );
        assert_eq!(literal_phrases("cache"), Vec::new());
        assert_eq!(literal_phrases(" cache."), vec![phrase(&["cache"], false)]);
        assert_eq!(literal_phrases("a_b"), vec![phrase(&["b"], true)]);
    }

    #[test]
    fn a_phrase_is_counted_where_its_tokens_are_adjacent() {
        let tokens = exo_notes::text::tokens("the cache, the cached cache");
        assert_eq!(occurrences(&tokens, &phrase(&["cache"], false)), 2);
        assert_eq!(occurrences(&tokens, &phrase(&["cache"], true)), 3);
        assert_eq!(occurrences(&tokens, &phrase(&["the", "cache"], false)), 1);
        assert_eq!(occurrences(&tokens, &phrase(&["the", "cache"], true)), 2);
        assert_eq!(occurrences(&[], &phrase(&["the"], false)), 0);
    }

    #[test]
    fn rank_is_the_bm25_of_fts5_with_the_subject_weighted_double() {
        let phrases = vec![phrase(&["cache"], false)];
        let mut docs = BTreeMap::new();
        let messages = [
            "Fix the cache\n\nIt went stale.",
            "Add a parser\n\nNo cache here, none.",
            "Tidy\n",
            "More\n",
            "Less\n",
        ];
        let mut oids = Vec::new();
        for (i, message) in messages.iter().enumerate() {
            let oid = Oid::from_bytes(&[i as u8 + 1; 20]).unwrap();
            oids.push(oid);
            docs.insert(oid, doc_of(message.to_string(), &phrases));
        }
        let corpus = Corpus::of(docs, 1);
        // 5 rows, 2 hold the phrase; 6 + 7 + 1 + 1 + 1 tokens.
        let idf = ((5.0_f64 - 2.0 + 0.5) / 2.5).ln();
        let mean = 16.0 / 5.0;
        let subject = -(idf * (2.0 * 2.2) / (2.0 + 1.2 * (0.25 + 0.75 * 6.0 / mean)));
        let body = -(idf * (1.0 * 2.2) / (1.0 + 1.2 * (0.25 + 0.75 * 7.0 / mean)));
        assert!((corpus.rank(&oids[0]).unwrap() - subject).abs() < 1e-12);
        assert!((corpus.rank(&oids[1]).unwrap() - body).abs() < 1e-12);
        assert!(corpus.rank(&oids[0]).unwrap() < corpus.rank(&oids[1]).unwrap());
        assert_eq!(corpus.rank(&oids[2]), None);
    }

    #[test]
    fn a_phrase_in_most_rows_still_counts_a_little() {
        assert_eq!(idf_of(2, 2), 1e-6);
        assert!(idf_of(10, 1) > 1.0);
    }
}
