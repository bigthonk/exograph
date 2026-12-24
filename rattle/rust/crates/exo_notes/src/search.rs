//! Searching the text of notes: the reference's `scan`, `rank` and `build`
//! (`src/vault/query.rs`), over a snapshot.
//!
//! A hit is a line of a source note, an observation line of a derived note, or a note
//! as a whole (its title). Candidates of a `words` search are the notes that hold
//! every word as a full-text term; the rank of a note is bm25 over the notes the
//! caller may look in, and nothing else is counted.

use std::collections::{BTreeMap, BTreeSet};

use exo_text::fold::fold_str;
use exo_text::plan::{Pattern, SearchMode, query_words};
use exo_text::rank::total_cmp;
use exo_vault::Layer;
use exo_vault::parse::{canonical_category, file_stem};
use exo_vault::text::split_lines;

use crate::error::{Error, Result};
use crate::gate::{Gate, VNote};
use crate::glob::PathGlob;
use crate::lines::{
    LineFilter, author_key, author_matches, author_out, line_passes, obs_line, superseders,
    valid_on,
};
use crate::links::groups_from;
use crate::out::{By, Group, Hit};
use crate::rows::layer_of;
use crate::text::{NoteTerms, note_scores, note_tokens, phrase_count, score_share, terms};

/// The most hits one search ranks; past this many the scan stops.
pub const MAX_RANKED_HITS: usize = 100_000;

/// One expression of a pattern, compiled: something that says whether a text holds it.
pub trait Matcher {
    fn is_match(&self, text: &str) -> bool;
}

/// A literal, matched as a substring; without regard to case when asked, by the
/// simple case folding of `exo_text::fold`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Literal {
    needle: String,
    case_sensitive: bool,
}

impl Literal {
    pub fn new(text: &str, case_sensitive: bool) -> Literal {
        Literal {
            needle: if case_sensitive {
                text.to_string()
            } else {
                fold_str(text)
            },
            case_sensitive,
        }
    }
}

impl Matcher for Literal {
    fn is_match(&self, text: &str) -> bool {
        if self.case_sensitive {
            text.contains(self.needle.as_str())
        } else if text.is_ascii() && self.needle.is_ascii() {
            contains_ascii_folded(text.as_bytes(), self.needle.as_bytes())
        } else {
            fold_str(text).contains(self.needle.as_str())
        }
    }
}

/// `needle` is already in lower case.
fn contains_ascii_folded(text: &[u8], needle: &[u8]) -> bool {
    if needle.is_empty() {
        return true;
    }
    if text.len() < needle.len() {
        return false;
    }
    for at in 0..=(text.len() - needle.len()) {
        let mut same = true;
        for k in 0..needle.len() {
            if text[at + k].to_ascii_lowercase() != needle[k] {
                same = false;
                break;
            }
        }
        if same {
            return true;
        }
    }
    false
}

/// A search of notes.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct NoteQuery {
    pub pattern: Pattern,
    /// Look in this vault only; every vault the caller may read when `None`.
    pub vault: Option<String>,
    /// `PathGlob` on the vault path.
    pub path: Option<String>,
    /// Filters on the line. With any of `kinds`, `author`, `since`, `until`, `as_of`
    /// only observation lines are hits.
    pub filter: LineFilter,
    /// At most this many hits, the best ones; 0 means every hit.
    pub limit: usize,
    pub detailed: bool,
}

/// The literal matchers of a `words` or `literal` pattern. A `regex` pattern needs an
/// engine: compile it and call the `_with` functions.
pub fn matchers(pattern: &Pattern) -> Result<Vec<Literal>> {
    let exprs = match pattern.expressions() {
        Ok(exprs) => exprs,
        Err(e) => return Err(Error::invalid("query", e.message())),
    };
    let mut out = Vec::with_capacity(exprs.len());
    for e in &exprs {
        if !e.literal {
            return Err(Error::invalid(
                "query",
                "a regular expression needs a regex engine: compile it and call search_with"
                    .to_string(),
            ));
        }
        out.push(Literal::new(&e.text, pattern.case_sensitive));
    }
    Ok(out)
}

/// The fewest words of a query of `words` different words that a partial match holds:
/// half of them, rounded up.
pub fn partial_floor(words: usize) -> usize {
    let half = words / 2 + words % 2;
    if half < 1 { 1 } else { half }
}

/// A hit as the ranking keeps it.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Ranked {
    pub score: f64,
    /// The place of its note among the notes of the ranking.
    note: u32,
    /// 0 for a hit on the note as a whole.
    pub line: u32,
    /// How many of the query's words the line (or the title) holds.
    pub words: u32,
}

/// The hits of a search in compact form, scored.
#[derive(Clone, Debug)]
pub struct Ranking<'g> {
    notes: Vec<VNote<'g>>,
    hits: Vec<Ranked>,
    stopped: Option<usize>,
    any: bool,
}

/// One hit as the scan meets it.
struct Met<'m, 'g> {
    note: &'m VNote<'g>,
    note_at: usize,
    line: u32,
    words: usize,
    score: f64,
    category: Option<&'m str>,
    author: Option<String>,
}

/// What takes the hits of a scan. `met` answers false to stop the scan.
trait Sink {
    fn wants_authors(&self) -> bool;
    fn met(&mut self, hit: &Met<'_, '_>) -> bool;
}

struct Keep {
    hits: Vec<Ranked>,
    max: usize,
    stopped: Option<usize>,
}

impl Sink for Keep {
    fn wants_authors(&self) -> bool {
        false
    }

    fn met(&mut self, hit: &Met<'_, '_>) -> bool {
        if self.hits.len() == self.max {
            self.stopped = Some(hit.note_at);
            return false;
        }
        self.hits.push(Ranked {
            score: hit.score,
            note: hit.note_at as u32,
            line: hit.line,
            words: hit.words as u32,
        });
        true
    }
}

struct Count<'a> {
    group_by: &'a str,
    counts: BTreeMap<String, u64>,
}

impl Sink for Count<'_> {
    fn wants_authors(&self) -> bool {
        self.group_by == "author"
    }

    fn met(&mut self, hit: &Met<'_, '_>) -> bool {
        let key = match self.group_by {
            "path" => format!("{}:{}", hit.note.vault_name(), hit.note.path()),
            "kind" => match hit.category {
                Some(c) => c.to_string(),
                None => String::new(),
            },
            _ => match &hit.author {
                Some(key) => key.clone(),
                None => String::new(),
            },
        };
        match self.counts.get_mut(&key) {
            Some(n) => *n += 1,
            None => {
                self.counts.insert(key, 1);
            }
        }
        true
    }
}

struct Scan<'g> {
    notes: Vec<VNote<'g>>,
    /// f(t) and D of each of `notes`, when full-text terms rank them.
    note_terms: Option<Vec<NoteTerms>>,
    /// How many of the notes looked in hold each term.
    held: Vec<usize>,
    /// How many notes were looked in.
    total: usize,
}

fn text_of<'g>(note: &VNote<'g>) -> Option<std::borrow::Cow<'g, str>> {
    match note.bytes() {
        Some(bytes) => Some(String::from_utf8_lossy(bytes)),
        None => None,
    }
}

/// The notes of `all` that hold each term, as indices into `all`; and their tokens,
/// kept for the ranking.
fn holders<'g>(
    gate: &'g Gate<'g>,
    all: &[VNote<'g>],
    terms: &[Vec<String>],
    tokens: &mut BTreeMap<usize, (Vec<String>, Vec<String>)>,
) -> Vec<BTreeSet<usize>> {
    let mut place: BTreeMap<u32, usize> = BTreeMap::new();
    for (i, note) in all.iter().enumerate() {
        place.insert(note.id(), i);
    }
    let mut out = Vec::with_capacity(terms.len());
    for phrase in terms {
        // What the word index names, or every note when there is none.
        let mut maybe: Vec<usize> = Vec::new();
        match gate.word_candidates(phrase) {
            Some(notes) => {
                for note in notes {
                    if let Some(i) = place.get(&note.id()) {
                        maybe.push(*i);
                    }
                }
            }
            None => {
                for i in 0..all.len() {
                    maybe.push(i);
                }
            }
        }
        let mut holds: BTreeSet<usize> = BTreeSet::new();
        for i in maybe {
            if !tokens.contains_key(&i) {
                let text = match text_of(&all[i]) {
                    Some(text) => text,
                    None => continue,
                };
                let row = all[i].row();
                tokens.insert(i, note_tokens(all[i].title(), &text, row.front as usize));
            }
            if let Some((title, body)) = tokens.get(&i) {
                if phrase_count(title, phrase) > 0 || phrase_count(body, phrase) > 0 {
                    holds.insert(i);
                }
            }
        }
        out.push(holds);
    }
    out
}

fn scan<'g, M: Matcher, S: Sink>(
    gate: &'g Gate<'g>,
    query: &NoteQuery,
    regexes: &[M],
    any: bool,
    sink: &mut S,
) -> Result<Scan<'g>> {
    let floor = if any { partial_floor(regexes.len()) } else { 1 };
    let mut all: Vec<VNote<'g>> = Vec::new();
    match &query.vault {
        Some(name) => {
            if let Some(v) = gate.vault(name) {
                all = v.notes();
            }
        }
        None => {
            for v in gate.vaults() {
                for note in v.notes() {
                    all.push(note);
                }
            }
        }
    }
    let filter = &query.filter;
    let line_filters = !filter.is_empty();

    let terms = if query.pattern.mode == SearchMode::Words {
        terms(&query_words(&query.pattern.query))
    } else {
        Vec::new()
    };
    let mut tokens: BTreeMap<usize, (Vec<String>, Vec<String>)> = BTreeMap::new();
    let mut candidates: Option<BTreeSet<usize>> = None;
    let mut held: Vec<usize> = Vec::new();
    if !terms.is_empty() {
        let holds = holders(gate, &all, &terms, &mut tokens);
        let mut set: BTreeSet<usize> = BTreeSet::new();
        for (k, h) in holds.iter().enumerate() {
            held.push(h.len());
            if any {
                for i in h {
                    set.insert(*i);
                }
            } else if k == 0 {
                set = h.clone();
            } else {
                let mut both = BTreeSet::new();
                for i in &set {
                    if h.contains(i) {
                        both.insert(*i);
                    }
                }
                set = both;
            }
        }
        candidates = Some(set);
    }
    let mut out = Scan {
        notes: Vec::new(),
        note_terms: if candidates.is_some() {
            Some(Vec::new())
        } else {
            None
        },
        held,
        total: all.len(),
    };
    let glob = match &query.path {
        Some(p) => Some(PathGlob::new(p)),
        None => None,
    };
    let count = if regexes.is_empty() { 1 } else { regexes.len() };
    for (i, note) in all.iter().enumerate() {
        if let Some(glob) = &glob {
            if !glob.matches(note.path()) {
                continue;
            }
        }
        if let Some(ids) = &candidates {
            if !ids.contains(&i) {
                continue;
            }
        }
        let text = match text_of(note) {
            Some(text) => text,
            None => continue,
        };
        let lines = split_lines(&text);
        let title = note.title();
        if any {
            // The reference looks at the raw text first, where it can (no carriage
            // return, valid UTF-8), and lets go of a note that holds too few of the
            // words anywhere. Such a note is then not among the notes ranked, which
            // the mean length of the ranking is taken over, so the same is done here.
            let raw = match note.bytes() {
                Some(bytes) => bytes,
                None => continue,
            };
            if !raw.contains(&b'\r') && std::str::from_utf8(raw).is_ok() {
                let stem = file_stem(note.path());
                let mut held = 0;
                for re in regexes {
                    if re.is_match(&text) || re.is_match(title) || re.is_match(stem) {
                        held += 1;
                    }
                }
                if held < floor {
                    continue;
                }
            }
        } else {
            let mut everywhere = true;
            for re in regexes {
                let mut found = re.is_match(title);
                if !found {
                    for l in &lines {
                        if re.is_match(l) {
                            found = true;
                            break;
                        }
                    }
                }
                if !found {
                    everywhere = false;
                    break;
                }
            }
            if !everywhere {
                continue;
            }
        }
        let note_at = out.notes.len();
        out.notes.push(*note);
        if let Some(note_terms) = &mut out.note_terms {
            match tokens.get(&i) {
                Some((t, b)) => note_terms.push(NoteTerms::of(t, b, &terms)),
                None => {
                    let (t, b) = note_tokens(title, &text, note.row().front as usize);
                    note_terms.push(NoteTerms::of(&t, &b, &terms));
                }
            }
        }

        let title_words = matched(regexes, title, floor);
        if !line_filters && (title_words == regexes.len() || (any && title_words > 0)) {
            let hit = Met {
                note,
                note_at,
                line: 0,
                words: title_words,
                score: 2.0,
                category: None,
                author: None,
            };
            if !sink.met(&hit) {
                return Ok(out);
            }
        }
        if layer_of(note.row().layer) == Some(Layer::Source) {
            if line_filters {
                continue;
            }
            for (k, line) in lines.iter().enumerate() {
                let n = matched(regexes, line, floor);
                if n == 0 {
                    continue;
                }
                let hit = Met {
                    note,
                    note_at,
                    line: k as u32 + 1,
                    words: n,
                    score: 0.5 + 0.5 * n as f64 / count as f64,
                    category: None,
                    author: None,
                };
                if !sink.met(&hit) {
                    return Ok(out);
                }
            }
            continue;
        }
        for obs in note.obs() {
            let line = match (obs.line as usize).checked_sub(1) {
                Some(k) => match lines.get(k) {
                    Some(line) => line,
                    None => continue,
                },
                None => continue,
            };
            let n = matched(regexes, line, floor);
            if n == 0 {
                continue;
            }
            if !line_passes(gate, obs, filter) {
                continue;
            }
            let mut author: Option<String> = None;
            if sink.wants_authors() || filter.author.is_some() {
                let row = match note.author(obs) {
                    Some(row) => row,
                    None => continue,
                };
                let full = author_out(gate, row);
                if let Some(wanted) = &filter.author {
                    if !author_matches(wanted, &full) {
                        continue;
                    }
                }
                author = Some(author_key(&full));
            }
            if let Some(as_of) = filter.as_of {
                if !valid_on(gate, obs, as_of) {
                    continue;
                }
            }
            let hit = Met {
                note,
                note_at,
                line: obs.line,
                words: n,
                score: 0.5 + 0.5 * n as f64 / count as f64,
                category: Some(canonical_category(gate.str(obs.category))),
                author,
            };
            if !sink.met(&hit) {
                return Ok(out);
            }
        }
    }
    Ok(out)
}

/// The words a text holds; 0 when that is fewer than the floor.
fn matched<M: Matcher>(regexes: &[M], text: &str, floor: usize) -> usize {
    let mut n = 0;
    for re in regexes {
        if re.is_match(text) {
            n += 1;
        }
    }
    if n < floor { 0 } else { n }
}

fn best_score(hits: &[Ranked]) -> f64 {
    let mut best = 0.0_f64;
    for h in hits {
        if h.score.is_finite() && h.score > best {
            best = h.score;
        }
    }
    best
}

/// Ranks the hits of a search without building them, in no particular order. With
/// `any`, a `words` search for partial matches: a line is a hit when it holds at
/// least [`partial_floor`] of the query's words. At most `max_hits` are kept.
pub fn rank_with<'g, M: Matcher>(
    gate: &'g Gate<'g>,
    query: &NoteQuery,
    regexes: &[M],
    any: bool,
    max_hits: usize,
) -> Result<Ranking<'g>> {
    let mut keep = Keep {
        hits: Vec::new(),
        max: max_hits,
        stopped: None,
    };
    let scan = scan(gate, query, regexes, any, &mut keep)?;
    let mut hits = keep.hits;
    if let Some(note_terms) = &scan.note_terms {
        let scores = note_scores(note_terms, &scan.held, scan.total);
        for hit in hits.iter_mut() {
            if let Some(s) = scores.get(hit.note as usize) {
                hit.score *= *s;
            }
        }
    }
    if any {
        let best = best_score(&hits);
        for hit in hits.iter_mut() {
            let share = if best > 0.0 {
                let s = hit.score / best;
                if s.is_nan() || s < 0.0 {
                    0.0
                } else if s > 1.0 {
                    1.0
                } else {
                    s
                }
            } else {
                1.0
            };
            hit.score = hit.words as f64 + 0.5 * share;
        }
    }
    Ok(Ranking {
        notes: scan.notes,
        hits,
        stopped: keep.stopped,
        any,
    })
}

impl<'g> Ranking<'g> {
    pub fn len(&self) -> usize {
        self.hits.len()
    }

    pub fn is_empty(&self) -> bool {
        self.hits.is_empty()
    }

    pub fn hits(&self) -> &[Ranked] {
        &self.hits
    }

    /// True when the scan stopped at its budget: the hits rank what it met till then.
    pub fn stopped(&self) -> bool {
        self.stopped.is_some()
    }

    /// Contract 3.2: score descending, then vault, path and line ascending.
    pub fn sort(&mut self) {
        let mut keyed: Vec<(usize, Ranked)> = Vec::with_capacity(self.hits.len());
        // The notes are in (vault, path) order, so their place is the order.
        for h in &self.hits {
            keyed.push((h.note as usize, *h));
        }
        keyed.sort_by(|a, b| match total_cmp(b.1.score, a.1.score) {
            std::cmp::Ordering::Equal => (a.0, a.1.line).cmp(&(b.0, b.1.line)),
            other => other,
        });
        let mut hits = Vec::with_capacity(keyed.len());
        for (_, h) in keyed {
            hits.push(h);
        }
        self.hits = hits;
    }

    /// Each score replaced by its share of the best, and the hits in the order of
    /// that share, then vault, path and line: the order of an answer that merges
    /// scopes.
    pub fn sort_by_share(&mut self) {
        let best = best_score(&self.hits);
        for hit in self.hits.iter_mut() {
            hit.score = score_share(hit.score, best);
        }
        self.sort();
    }

    /// Keeps the first `n` hits.
    pub fn truncate(&mut self, n: usize) {
        self.hits.truncate(n);
    }

    /// Builds hits `offset..offset + limit` in full, and says whether more follow.
    pub fn page(
        &self,
        gate: &'g Gate<'g>,
        detailed: bool,
        offset: usize,
        limit: usize,
    ) -> Result<(Vec<Hit>, bool)> {
        let from = if offset < self.hits.len() {
            offset
        } else {
            self.hits.len()
        };
        let to = match from.checked_add(limit) {
            Some(to) => {
                if to < self.hits.len() {
                    to
                } else {
                    self.hits.len()
                }
            }
            None => self.hits.len(),
        };
        let mut out = Vec::with_capacity(to - from);
        let mut shared: BTreeMap<u32, crate::lines::Superseders> = BTreeMap::new();
        for ranked in &self.hits[from..to] {
            let note = match self.notes.get(ranked.note as usize) {
                Some(note) => note,
                None => continue,
            };
            let text = match text_of(note) {
                Some(text) => text,
                None => continue,
            };
            let lines = split_lines(&text);
            let line_text = |n: u32| -> Option<Vec<String>> {
                if !detailed {
                    return None;
                }
                match lines.get((n as usize).wrapping_sub(1)) {
                    Some(l) => Some(vec![l.to_string()]),
                    None => None,
                }
            };
            let mut hit = if ranked.line == 0 {
                Hit {
                    loc: note.loc(),
                    score: ranked.score,
                    by: None,
                    text: None,
                    line: None,
                    matched: None,
                    superseded_by: Vec::new(),
                }
            } else if layer_of(note.row().layer) == Some(Layer::Source) {
                Hit {
                    loc: note.line_loc(ranked.line, None),
                    score: ranked.score,
                    by: None,
                    text: line_text(ranked.line),
                    line: None,
                    matched: None,
                    superseded_by: Vec::new(),
                }
            } else {
                let obs = match note.obs_at(ranked.line) {
                    Some(obs) => obs,
                    None => continue,
                };
                if !shared.contains_key(&ranked.note) {
                    shared.insert(ranked.note, superseders(gate, note));
                }
                let sup = match shared.get(&ranked.note) {
                    Some(sup) => sup,
                    None => continue,
                };
                let line_id = gate.str(obs.line_id);
                Hit {
                    loc: note.line_loc(obs.line, Some(line_id)),
                    score: ranked.score,
                    by: match note.author(obs) {
                        Some(row) => {
                            let a = author_out(gate, row);
                            Some(By {
                                actor: a.actor,
                                kind: a.kind,
                            })
                        }
                        None => None,
                    },
                    text: line_text(obs.line),
                    line: if detailed {
                        Some(obs_line(gate, note, obs, sup)?)
                    } else {
                        None
                    },
                    matched: None,
                    superseded_by: match sup.get(line_id) {
                        Some(list) => list.clone(),
                        None => Vec::new(),
                    },
                }
            };
            if self.any {
                hit.matched = Some(ranked.words);
            }
            out.push(hit);
        }
        Ok((out, to < self.hits.len()))
    }
}

/// Searches notes with compiled expressions: the best `query.limit` hits (every hit
/// when 0), score descending, then vault, path and line.
pub fn search_with<'g, M: Matcher>(
    gate: &'g Gate<'g>,
    query: &NoteQuery,
    regexes: &[M],
    any: bool,
) -> Result<Vec<Hit>> {
    let mut ranking = rank_with(gate, query, regexes, any, MAX_RANKED_HITS)?;
    ranking.sort();
    if query.limit > 0 {
        ranking.truncate(query.limit);
    }
    let n = ranking.len();
    let (hits, _) = ranking.page(gate, query.detailed, 0, n)?;
    Ok(hits)
}

/// Searches notes for a `words` or `literal` pattern.
pub fn search<'g>(gate: &'g Gate<'g>, query: &NoteQuery) -> Result<Vec<Hit>> {
    let m = matchers(&query.pattern)?;
    search_with(gate, query, &m, false)
}

/// The best partial matches of a `words` query: the lines that hold at least half its
/// words, most words first.
pub fn search_partial<'g>(gate: &'g Gate<'g>, query: &NoteQuery) -> Result<Vec<Hit>> {
    let m = matchers(&query.pattern)?;
    search_with(gate, query, &m, true)
}

/// Counts the hits of a search per group: `"path"` (keyed `vault:path`), `"kind"`
/// (the category; empty for a hit that is no observation line) or `"author"`
/// (`agent@id`). Every hit is counted; count descending, then key.
pub fn search_groups_with<'g, M: Matcher>(
    gate: &'g Gate<'g>,
    query: &NoteQuery,
    regexes: &[M],
    group_by: &str,
) -> Result<Vec<Group>> {
    if group_by != "path" && group_by != "kind" && group_by != "author" {
        return Err(Error::invalid(
            "group_by",
            format!("notes are grouped by path, kind or author, not by {group_by:?}"),
        ));
    }
    let mut count = Count {
        group_by,
        counts: BTreeMap::new(),
    };
    scan(gate, query, regexes, false, &mut count)?;
    Ok(groups_from(count.counts))
}

pub fn search_groups<'g>(
    gate: &'g Gate<'g>,
    query: &NoteQuery,
    group_by: &str,
) -> Result<Vec<Group>> {
    let m = matchers(&query.pattern)?;
    search_groups_with(gate, query, &m, group_by)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn literals() {
        let m = Literal::new("Rate", false);
        assert!(m.is_match("the RATE limit"));
        assert!(m.is_match("ſtrate") && Literal::new("STRASSE", false).is_match("strasse"));
        assert!(Literal::new("ÉCOLE", false).is_match("une école"));
        assert!(!Literal::new("Rate", true).is_match("the rate"));
        assert!(Literal::new("Rate", true).is_match("the Rate"));
        assert!(!m.is_match("ra te"));
    }

    #[test]
    fn floors() {
        assert_eq!(partial_floor(0), 1);
        assert_eq!(partial_floor(1), 1);
        assert_eq!(partial_floor(2), 1);
        assert_eq!(partial_floor(3), 2);
        assert_eq!(partial_floor(5), 3);
    }
}
