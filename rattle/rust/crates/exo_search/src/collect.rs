//! Code search in one commit: candidates from the trigram index, every one of them
//! verified against the text. The reference's `collect` (`src/text/search.rs`) over
//! `exo_code`'s inputs in place of the shard's `tree`, `blob` and `sym` tables.
//!
//! When the pattern requires no trigram (a query shorter than three characters, or a
//! regular expression with no literal run), every text file in scope is read and
//! checked. [`SearchStats::fallback`] says so.

use std::collections::{BTreeMap, BTreeSet};

use exo_code::{BlobSource, TextClass, blob_id};
use exo_git::Oid;
use exo_graph::SymFact;
use exo_text::plan::{Pattern, plan};
use exo_text::rank::{CodeSearch, FileLine, FileMatch, SymSpan};
use exo_text::store::Source;
use exo_text::verify::{LineMatch, split_lines};

use crate::glob::PathGlob;
use crate::index::CodeIndex;
use crate::matcher::{Matcher, SearchError};

/// How many lines from the start of a symbol are looked at for its name, to find the
/// line that defines it (a decorator or an attribute may come first).
const DEFINITION_SCAN_LINES: u32 = 6;

/// A `search` call narrowed to scope `code` in one repository at one commit.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct CodeQuery {
    pub pattern: Pattern,
    /// `PathGlob` on the repository path.
    pub path: Option<String>,
    /// Parser names; empty means every language.
    pub langs: Vec<String>,
    /// Symbol kinds; when not empty, only lines that define a symbol of one of these
    /// kinds are hits.
    pub kinds: Vec<String>,
}

/// What a search did.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct SearchStats {
    /// The pattern required no trigram, so every text file in scope was read.
    pub fallback: bool,
    /// Distinct contents the index nominated that are in scope (0 on a fallback).
    pub candidates: u64,
    /// Distinct contents read and checked.
    pub verified: u64,
    /// Bytes of those contents.
    pub verified_bytes: u64,
    /// Contents the inputs call text that are not UTF-8 when read.
    pub skipped_not_utf8: u64,
    pub matched_files: u64,
    pub matched_lines: u64,
}

/// Every verified match of one query in one commit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Found {
    /// The matching files, by path, in the form ranking takes.
    pub search: CodeSearch,
    /// The content of each file of `search.files`.
    pub blobs: Vec<Oid>,
    pub commit: Oid,
    pub stats: SearchStats,
}

fn span_of(sym: &SymFact) -> SymSpan {
    SymSpan {
        local_id: sym.local_id,
        kind: sym.kind.clone(),
        name: sym.name.clone(),
        qname: sym.qname.clone(),
        start_line: sym.start_line,
        end_line: sym.end_line,
        signature: sym.signature.clone(),
    }
}

/// The line of a symbol that defines it: the first of its opening lines that holds its
/// name, else its first line.
pub fn definition_line(sym: &SymSpan, lines: &[&str]) -> u32 {
    let scan_end = sym.start_line.saturating_add(DEFINITION_SCAN_LINES - 1);
    let last = if sym.end_line < scan_end {
        sym.end_line
    } else {
        scan_end
    };
    if sym.name.is_empty() {
        return sym.start_line;
    }
    let mut n = sym.start_line;
    while n <= last {
        if let Some(index) = n.checked_sub(1) {
            if let Some(line) = lines.get(index as usize) {
                if line.contains(sym.name.as_str()) {
                    return n;
                }
            }
        }
        if n == u32::MAX {
            break;
        }
        n += 1;
    }
    sym.start_line
}

fn kind_wanted(kinds: &[String], kind: &str) -> bool {
    for wanted in kinds {
        if wanted == kind {
            return true;
        }
    }
    false
}

/// The innermost symbol around a line: the one that starts last, the later in file
/// order on a tie.
fn symbol_around(symbols: &[SymSpan], line: u32) -> Option<usize> {
    let mut best: Option<(u32, usize)> = None;
    for (i, sym) in symbols.iter().enumerate() {
        if sym.start_line <= line && line <= sym.end_line {
            let better = match best {
                Some((start, _)) => sym.start_line >= start,
                None => true,
            };
            if better {
                best = Some((sym.start_line, i));
            }
        }
    }
    match best {
        Some((_, i)) => Some(i),
        None => None,
    }
}

/// The place of symbol `i` among the symbols still referred to.
fn position(used: &[usize], i: Option<usize>) -> Option<u32> {
    let i = i?;
    match used.binary_search(&i) {
        Ok(place) => u32::try_from(place).ok(),
        Err(_) => None,
    }
}

/// Ties each matching line to the symbol it defines and the symbol around it, applies
/// the `kind` filter, and keeps only the symbols still referred to.
pub fn annotate(
    found: &[LineMatch],
    symbols: Vec<SymSpan>,
    text: &str,
    kinds: &[String],
    matcher: &Matcher,
) -> (Vec<FileLine>, Vec<SymSpan>) {
    if symbols.is_empty() {
        if !kinds.is_empty() {
            return (Vec::new(), Vec::new());
        }
        let mut lines: Vec<FileLine> = Vec::with_capacity(found.len());
        for m in found {
            lines.push(FileLine {
                line: m.line,
                terms: m.terms,
                def: None,
                named: false,
                symbol: None,
            });
        }
        return (lines, Vec::new());
    }
    let text_lines = split_lines(text);
    // The first symbol in file order wins a line that defines several.
    let mut defined_at: BTreeMap<u32, usize> = BTreeMap::new();
    for (i, sym) in symbols.iter().enumerate() {
        let line = definition_line(sym, &text_lines);
        if !defined_at.contains_key(&line) {
            defined_at.insert(line, i);
        }
    }
    let mut lines: Vec<(FileLine, Option<usize>, Option<usize>)> = Vec::new();
    let mut used_set: BTreeSet<usize> = BTreeSet::new();
    for m in found {
        let def = defined_at.get(&m.line).copied();
        if !kinds.is_empty() {
            let wanted = match def {
                Some(i) => kind_wanted(kinds, &symbols[i].kind),
                None => false,
            };
            if !wanted {
                continue;
            }
        }
        let named = match def {
            Some(i) => matcher.terms_matching(&symbols[i].name) > 0,
            None => false,
        };
        let symbol = match def {
            Some(i) => Some(i),
            None => symbol_around(&symbols, m.line),
        };
        if let Some(i) = def {
            used_set.insert(i);
        }
        if let Some(i) = symbol {
            used_set.insert(i);
        }
        lines.push((
            FileLine {
                line: m.line,
                terms: m.terms,
                def: None,
                named,
                symbol: None,
            },
            def,
            symbol,
        ));
    }
    let mut used: Vec<usize> = Vec::with_capacity(used_set.len());
    for i in &used_set {
        used.push(*i);
    }
    let mut out: Vec<FileLine> = Vec::with_capacity(lines.len());
    for (line, def, symbol) in lines {
        out.push(FileLine {
            line: line.line,
            terms: line.terms,
            def: position(&used, def),
            named: line.named,
            symbol: position(&used, symbol),
        });
    }
    let mut kept: Vec<SymSpan> = Vec::with_capacity(used.len());
    for (i, sym) in symbols.into_iter().enumerate() {
        if used.binary_search(&i).is_ok() {
            kept.push(sym);
        }
    }
    (out, kept)
}

fn lang_passes(langs: &[String], lang: Option<&str>) -> bool {
    if langs.is_empty() {
        return true;
    }
    match lang {
        Some(lang) => {
            for wanted in langs {
                if wanted == lang {
                    return true;
                }
            }
            false
        }
        None => false,
    }
}

fn file_name(path: &str) -> &str {
    match path.rfind('/') {
        Some(slash) => path.get(slash + 1..).unwrap_or(path),
        None => path,
    }
}

/// Every verified match of `query` in the commit of `index`, unranked. `matcher` is
/// the query's pattern, compiled ([`Matcher::new`]).
pub fn collect<S: Source, B: BlobSource>(
    index: &mut CodeIndex<S>,
    source: &mut B,
    query: &CodeQuery,
    matcher: &Matcher,
) -> Result<Found, SearchError> {
    let requirement = plan(&query.pattern);
    let candidates = match index.text.candidates(&requirement) {
        Ok(candidates) => candidates,
        Err(error) => {
            return Err(SearchError::internal(format!(
                "the text index could not be read: {error:?}"
            )));
        }
    };
    let glob = match &query.path {
        Some(path) => Some(PathGlob::new(path)),
        None => None,
    };
    let mut stats = SearchStats {
        fallback: candidates.is_none(),
        ..SearchStats::default()
    };
    let inputs = &index.inputs;

    // One content may sit at several paths: it is read and checked once. `places`
    // holds, per content, the files in scope, in path order.
    let mut places: Vec<Vec<usize>> = vec![Vec::new(); inputs.oids.len()];
    for (i, file) in inputs.files.iter().enumerate() {
        if let Some(glob) = &glob {
            if !glob.matches(&file.path) {
                continue;
            }
        }
        if let Some(at) = inputs.blob_index(&file.oid) {
            if let Some(slot) = places.get_mut(at) {
                slot.push(i);
            }
        }
    }

    let mut matched: Vec<(FileMatch, Oid)> = Vec::new();
    for (at, oid) in inputs.oids.iter().enumerate() {
        let here = match places.get(at) {
            Some(here) => here,
            None => continue,
        };
        let first = match here.first() {
            Some(first) => *first,
            None => continue,
        };
        let meta = match inputs.metas.get(at) {
            Some(meta) => meta,
            None => continue,
        };
        let lang: Option<&str> = match meta.lang {
            Some(lang) => Some(lang.name()),
            None => None,
        };
        if meta.class != TextClass::Text || !lang_passes(&query.langs, lang) {
            continue;
        }
        if let Some(candidates) = &candidates {
            if candidates.binary_search(&blob_id(oid)).is_err() {
                continue;
            }
            stats.candidates += 1;
        }
        let bytes = match source.read(oid) {
            Ok(bytes) => bytes,
            Err(message) => {
                let path = match inputs.files.get(first) {
                    Some(file) => file.path.as_str(),
                    None => "",
                };
                return Err(SearchError::internal(format!(
                    "{path} could not be read: {message}"
                )));
            }
        };
        let text = match core::str::from_utf8(&bytes) {
            Ok(text) => text,
            Err(_) => {
                // The index says text and git disagrees: not searchable, and counted.
                stats.skipped_not_utf8 += 1;
                continue;
            }
        };
        stats.verified += 1;
        stats.verified_bytes += bytes.len() as u64;
        let found = match matcher.match_text(text) {
            Some(found) => found,
            None => continue,
        };
        let mut symbols: Vec<SymSpan> = Vec::new();
        if let Some(facts) = inputs.facts.get(at) {
            symbols.reserve(facts.syms.len());
            for sym in &facts.syms {
                symbols.push(span_of(sym));
            }
        }
        let (lines, symbols) = annotate(&found.lines, symbols, text, &query.kinds, matcher);
        if lines.is_empty() {
            continue;
        }
        for place in here {
            let file = match inputs.files.get(*place) {
                Some(file) => file,
                None => continue,
            };
            matched.push((
                FileMatch {
                    path: file.path.clone(),
                    lang: match lang {
                        Some(lang) => Some(String::from(lang)),
                        None => None,
                    },
                    total_lines: meta.lines,
                    term_lines: found.term_lines.clone(),
                    lines: lines.clone(),
                    symbols: symbols.clone(),
                    name_terms: matcher.terms_matching(file_name(&file.path)),
                    path_terms: matcher.terms_matching(&file.path),
                },
                *oid,
            ));
        }
    }
    matched.sort_by(|a, b| a.0.path.cmp(&b.0.path));
    let mut files: Vec<FileMatch> = Vec::with_capacity(matched.len());
    let mut blobs: Vec<Oid> = Vec::with_capacity(matched.len());
    for (file, oid) in matched {
        stats.matched_lines += file.lines.len() as u64;
        files.push(file);
        blobs.push(oid);
    }
    stats.matched_files = files.len() as u64;
    Ok(Found {
        search: CodeSearch {
            repo: index.repo.clone(),
            terms: matcher.terms(),
            files,
        },
        blobs,
        commit: index.commit,
        stats,
    })
}
