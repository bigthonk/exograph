//! Code search in one repository: candidates from the trigram index, every one of them
//! verified against the text in git.
//!
//! [`collect`] returns every verified match, unranked. [`crate::text::rank()`] orders the
//! matches of one or several repositories, and [`crate::text::hits`] turns a page of
//! that order into the contract's `Hit`s. [`crate::text::search()`] does the three steps
//! for one repository.
//!
//! Which files are searched:
//!
//! - **At an indexed head** (no `as_of`, or an `as_of` that is the head of a tracked
//!   ref): the files in `tree` for that ref. The index nominates contents, and only
//!   those are read.
//! - **At any other commit** (`as_of`): the commit's tree is listed from git. A content
//!   that is in the index (many files do not change between commits) goes through the
//!   index like any other; a content that is not is read from git and searched
//!   directly. Nothing is answered with `not_indexed`, and the matches are the same
//!   whichever contents the index happens to hold, except a tree too large to list
//!   ([`crate::git::MAX_TREE_ENTRIES`]; a "git bomb"), which is `not_indexed` at once.
//!
//! When the pattern requires no trigram (a query shorter than three characters, or a
//! regular expression with no literal run), every text file of the tree is read and
//! checked. [`SearchStats::fallback`] says so.

use std::collections::{BTreeMap, BTreeSet};

use rusqlite::Connection;

use crate::error::Result;
use crate::store::db::{META_MAX_TEXT_BYTES, meta_get};
use crate::store::{Head, RepoView};
use crate::text::plan::plan;
use crate::text::trigram::{Fts5Trigram, TrigramIndex, TrigramQuery};
use crate::text::verify::{LineMatch, Matcher};
use crate::text::{CodeQuery, TextSkip, classify, count_lines};
use crate::util::{Oid, PathGlob};

/// `[index] max_text_bytes` of the contract's example config, used for contents read
/// straight from git when a shard does not record its own value.
const DEFAULT_MAX_TEXT_BYTES: u64 = 2_097_152;

/// Above this many candidates the tree is listed once and filtered, instead of being
/// asked about each candidate. Both ways give the same files.
const LOOKUP_LIMIT: usize = 4096;

/// How many lines from the start of a symbol are looked at for its name, to find the
/// line that defines it (a decorator or an attribute may come first).
const DEFINITION_SCAN_LINES: u32 = 6;

/// A definition in a file, as much of a `sym` row as search needs.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SymSpan {
    /// Position among the file's definitions in file order (`sym.local_id`). It is a
    /// property of the content, not a database id.
    pub local_id: u32,
    pub kind: String,
    pub name: String,
    pub qname: String,
    /// 1-based, inclusive.
    pub start_line: u32,
    pub end_line: u32,
    pub signature: Option<String>,
}

/// The file a [`SyntaxHook`] is asked about.
#[derive(Clone, Copy, Debug)]
pub struct HookFile<'a> {
    /// The smallest path the content sits at in the searched tree.
    pub path: &'a str,
    pub blob: &'a Oid,
    /// Whether the shard holds this content (and so may hold its `sym` rows).
    pub indexed: bool,
    pub text: &'a str,
}

/// What search asks of the syntax side: the definitions in a file (for the definition
/// boost, the enclosing symbol of a hit and the `kind` filter) and the language of a
/// content the index does not hold.
///
/// The default, [`IndexSyntax`], reads the shard and falls back on the syntax module.
/// Tests and callers with other sources pass their own to [`collect_with`].
pub trait SyntaxHook {
    /// The definitions in the file, in file order.
    fn symbols(&self, file: &HookFile<'_>) -> Result<Vec<SymSpan>>;

    /// The parser name for a content that is not in the index, as `blob.lang` would
    /// hold it.
    fn lang(&self, path: &str, text: &str) -> Option<String>;
}

/// A hook that knows no symbols and no languages.
#[derive(Clone, Copy, Debug, Default)]
pub struct NoSyntax;

impl SyntaxHook for NoSyntax {
    fn symbols(&self, _file: &HookFile<'_>) -> Result<Vec<SymSpan>> {
        Ok(Vec::new())
    }

    fn lang(&self, _path: &str, _text: &str) -> Option<String> {
        None
    }
}

/// The default hook: `sym` rows for a content the shard holds, and the syntax module's
/// own extraction for one it does not (a content of an `as_of` tree).
pub struct IndexSyntax<'c> {
    conn: &'c Connection,
}

impl<'c> IndexSyntax<'c> {
    pub fn new(conn: &'c Connection) -> IndexSyntax<'c> {
        IndexSyntax { conn }
    }
}

/// The definitions of an extraction, in the form search uses.
pub fn spans_of(extracted: &crate::syntax::Extracted) -> Vec<SymSpan> {
    extracted
        .syms
        .iter()
        .enumerate()
        .map(|(i, sym)| SymSpan {
            local_id: u32::try_from(i).unwrap_or(u32::MAX),
            kind: sym.kind.clone(),
            name: sym.name.clone(),
            qname: sym.qname.clone(),
            start_line: sym.start_line,
            end_line: sym.end_line,
            signature: sym.signature.clone(),
        })
        .collect()
}

impl SyntaxHook for IndexSyntax<'_> {
    fn symbols(&self, file: &HookFile<'_>) -> Result<Vec<SymSpan>> {
        if file.indexed {
            let mut stmt = self.conn.prepare_cached(
                "SELECT s.local_id, s.kind, s.name, s.qname, s.start_line, s.end_line, s.signature
                 FROM sym s JOIN blob b ON b.id = s.blob_id
                 WHERE b.oid = ?1 ORDER BY s.local_id",
            )?;
            let rows = stmt.query_map([file.blob], |r| {
                Ok(SymSpan {
                    local_id: r.get(0)?,
                    kind: r.get(1)?,
                    name: r.get(2)?,
                    qname: r.get(3)?,
                    start_line: r.get(4)?,
                    end_line: r.get(5)?,
                    signature: r.get(6)?,
                })
            })?;
            Ok(rows.collect::<rusqlite::Result<_>>()?)
        } else {
            Ok(spans_of(&crate::syntax::extract(
                file.path,
                file.text.as_bytes(),
            )))
        }
    }

    fn lang(&self, path: &str, text: &str) -> Option<String> {
        crate::syntax::detect_lang(path, text.as_bytes()).map(str::to_string)
    }
}

/// One matching line of a file.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FileLine {
    /// 1-based.
    pub line: u32,
    /// Which expressions of the pattern match the line ([`LineMatch::terms`]).
    pub terms: u32,
    /// Index into [`FileMatch::symbols`] of the symbol this line defines.
    pub def: Option<u32>,
    /// True when the line defines a symbol and the pattern matches that symbol's name:
    /// the line is the definition of what was searched for, and ranking boosts it.
    pub named: bool,
    /// Index into [`FileMatch::symbols`] of the innermost symbol around the line; for a
    /// defining line, the symbol it defines.
    pub symbol: Option<u32>,
}

impl FileLine {
    pub fn distinct_terms(&self) -> u32 {
        self.terms.count_ones()
    }
}

/// A file with at least one verified matching line.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FileMatch {
    pub path: String,
    pub blob: Oid,
    /// `blob.lang`, or what the hook says for a content outside the index.
    pub lang: Option<String>,
    pub bytes: u64,
    /// Lines in the whole file.
    pub total_lines: u64,
    /// Per expression of the pattern, the number of lines of the file it matches.
    pub term_lines: Vec<u32>,
    /// The matching lines, in line order. Never empty.
    pub lines: Vec<FileLine>,
    /// The symbols the lines refer to, in file order.
    pub symbols: Vec<SymSpan>,
    /// How many expressions match the file's name (the last path segment).
    pub name_terms: u32,
    /// How many expressions match the path.
    pub path_terms: u32,
    /// Whether the content came through the index (false: read from git for `as_of`).
    pub indexed: bool,
    /// `tree.id` when the search ran at an indexed head. Never leaves the process.
    pub(crate) tree_id: Option<i64>,
}

/// What a search did, for `status`-like reporting and for the measurements.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct SearchStats {
    /// The pattern required no trigram, so every text file in scope was read.
    pub fallback: bool,
    /// Distinct contents the index nominated (0 on a fallback).
    pub candidates: u64,
    /// Distinct contents read from git and checked with the regex engine.
    pub verified: u64,
    /// Of those, contents the index does not hold (an `as_of` tree).
    pub unindexed: u64,
    /// Contents outside the index that were not searched, by reason.
    pub skipped_binary: u64,
    pub skipped_oversize: u64,
    pub skipped_not_utf8: u64,
    pub matched_files: u64,
    pub matched_lines: u64,
}

/// Every verified match of one query in one repository at one commit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CodeSearch {
    pub repo: String,
    /// The commit whose tree was searched: the head, or `as_of`.
    pub commit: Oid,
    /// The number of expressions in the pattern.
    pub terms: usize,
    /// Matching files, by path.
    pub files: Vec<FileMatch>,
    pub stats: SearchStats,
    /// `head.ref_id` when the tree searched is that of an indexed head.
    pub(crate) ref_id: Option<i64>,
}

/// A file of the searched tree, before verification.
#[derive(Clone, Debug)]
struct TreeFile {
    path: String,
    oid: Oid,
    tree_id: Option<i64>,
    row: Option<BlobRow>,
}

/// The `blob` row of a content the index holds.
#[derive(Clone, Debug)]
struct BlobRow {
    id: i64,
    lang: Option<String>,
    bytes: u64,
    lines: u64,
    text: bool,
}

/// Every verified match of `query` in the repository, with the shard as symbol source.
pub fn collect(view: &RepoView, head: &Head, query: &CodeQuery) -> Result<CodeSearch> {
    collect_with(view, head, query, &IndexSyntax::new(&view.conn))
}

/// [`collect`] with the caller's own source of symbols and languages.
pub fn collect_with(
    view: &RepoView,
    head: &Head,
    query: &CodeQuery,
    hook: &dyn SyntaxHook,
) -> Result<CodeSearch> {
    collect_in(view, head, query, hook, &Fts5Trigram::new(&view.conn))
}

/// [`collect_with`] over any trigram index.
pub fn collect_in(
    view: &RepoView,
    head: &Head,
    query: &CodeQuery,
    hook: &dyn SyntaxHook,
    index: &dyn TrigramIndex,
) -> Result<CodeSearch> {
    let matcher = Matcher::new(&query.pattern)?;
    let requirement = plan(&query.pattern);
    collect_planned(view, head, query, hook, index, &matcher, &requirement)
}

fn collect_planned(
    view: &RepoView,
    head: &Head,
    query: &CodeQuery,
    hook: &dyn SyntaxHook,
    index: &dyn TrigramIndex,
    matcher: &Matcher,
    requirement: &TrigramQuery,
) -> Result<CodeSearch> {
    let conn = &view.conn;
    let commit = query.as_of.unwrap_or(head.commit);
    // The tree is in `tree` when the commit is the head of a tracked ref.
    let ref_id = if commit == head.commit {
        Some(head.ref_id)
    } else {
        view.heads
            .iter()
            .find(|h| h.commit == commit)
            .map(|h| h.ref_id)
    };

    let candidates = index.candidates(requirement)?;
    let glob = query.path.as_deref().map(PathGlob::new);
    let mut stats = SearchStats {
        fallback: candidates.is_none(),
        ..SearchStats::default()
    };

    let mut files = match ref_id {
        Some(ref_id) => indexed_files(conn, ref_id, candidates.as_deref(), LOOKUP_LIMIT)?,
        None => {
            let listing = view.mirror.tree(&commit)?;
            let mut files = Vec::with_capacity(listing.entries.len());
            for entry in listing.entries {
                if !path_passes(glob.as_ref(), &entry.path) {
                    continue;
                }
                let row = blob_row(conn, &entry.oid)?;
                files.push(TreeFile {
                    path: entry.path,
                    oid: entry.oid,
                    tree_id: None,
                    row,
                });
            }
            files
        }
    };
    files.retain(|f| path_passes(glob.as_ref(), &f.path));
    files.sort_by(|a, b| a.path.cmp(&b.path));

    // One content may sit at several paths: it is read and checked once.
    let mut by_blob: BTreeMap<Oid, Vec<usize>> = BTreeMap::new();
    for (i, file) in files.iter().enumerate() {
        by_blob.entry(file.oid).or_default().push(i);
    }
    let max_text_bytes = meta_get(conn, META_MAX_TEXT_BYTES)?
        .and_then(|v| v.parse::<u64>().ok())
        .unwrap_or(DEFAULT_MAX_TEXT_BYTES);

    let mut matched: Vec<FileMatch> = Vec::new();
    for (oid, places) in &by_blob {
        let first = &files[places[0]];
        let bytes: Vec<u8>;
        let (lang, size, total_lines) = match &first.row {
            Some(row) => {
                if !row.text || !lang_passes(query, row.lang.as_deref()) {
                    continue;
                }
                if let Some(candidates) = &candidates {
                    if candidates.binary_search(&row.id).is_err() {
                        continue;
                    }
                    stats.candidates += 1;
                }
                bytes = view.mirror.blob(oid)?;
                (row.lang.clone(), row.bytes, row.lines)
            }
            None => {
                // Not in the index: decide from git what the indexer would have decided.
                if view.mirror.blob_size(oid)? > max_text_bytes {
                    stats.skipped_oversize += 1;
                    continue;
                }
                bytes = view.mirror.blob(oid)?;
                match classify(&bytes, max_text_bytes) {
                    Some(TextSkip::Oversize) => {
                        stats.skipped_oversize += 1;
                        continue;
                    }
                    Some(TextSkip::Binary) => {
                        stats.skipped_binary += 1;
                        continue;
                    }
                    Some(TextSkip::NotUtf8) => {
                        stats.skipped_not_utf8 += 1;
                        continue;
                    }
                    None => {}
                }
                (None, bytes.len() as u64, count_lines(&bytes))
            }
        };
        let Ok(text) = std::str::from_utf8(&bytes) else {
            // The index says text and git disagrees: not searchable, and counted.
            stats.skipped_not_utf8 += 1;
            continue;
        };
        let indexed = first.row.is_some();
        let lang = if indexed {
            lang
        } else {
            let lang = hook.lang(&first.path, text);
            if !lang_passes(query, lang.as_deref()) {
                continue;
            }
            stats.unindexed += 1;
            lang
        };
        stats.verified += 1;
        let Some(found) = matcher.match_text(text) else {
            continue;
        };

        let symbols = hook.symbols(&HookFile {
            path: &first.path,
            blob: oid,
            indexed,
            text,
        })?;
        let (lines, symbols) = annotate(&found.lines, symbols, text, &query.kinds, matcher);
        if lines.is_empty() {
            continue;
        }
        for place in places {
            let file = &files[*place];
            let name = file.path.rsplit('/').next().unwrap_or(&file.path);
            matched.push(FileMatch {
                path: file.path.clone(),
                blob: *oid,
                lang: lang.clone(),
                bytes: size,
                total_lines,
                term_lines: found.term_lines.clone(),
                lines: lines.clone(),
                symbols: symbols.clone(),
                name_terms: matcher.terms_matching(name),
                path_terms: matcher.terms_matching(&file.path),
                indexed,
                tree_id: file.tree_id,
            });
        }
    }
    matched.sort_by(|a, b| a.path.cmp(&b.path));
    stats.matched_files = matched.len() as u64;
    stats.matched_lines = matched.iter().map(|f| f.lines.len() as u64).sum();
    Ok(CodeSearch {
        repo: view.repo_id.clone(),
        commit,
        terms: matcher.terms(),
        files: matched,
        stats,
        ref_id,
    })
}

fn path_passes(glob: Option<&PathGlob>, path: &str) -> bool {
    glob.is_none_or(|glob| glob.matches(path))
}

fn lang_passes(query: &CodeQuery, lang: Option<&str>) -> bool {
    query.langs.is_empty() || lang.is_some_and(|lang| query.langs.iter().any(|l| l == lang))
}

fn blob_row(conn: &Connection, oid: &Oid) -> Result<Option<BlobRow>> {
    use rusqlite::OptionalExtension;
    Ok(conn
        .prepare_cached("SELECT id, lang, bytes, lines, text FROM blob WHERE oid = ?1")?
        .query_row([oid], |r| {
            Ok(BlobRow {
                id: r.get(0)?,
                lang: r.get(1)?,
                bytes: r.get::<_, i64>(2)?.max(0) as u64,
                lines: r.get::<_, i64>(3)?.max(0) as u64,
                text: r.get(4)?,
            })
        })
        .optional()?)
}

/// The text files of an indexed ref: all of them, or only those whose content is among
/// `candidates` (ascending blob ids). Up to `lookup_limit` candidates are looked up one
/// by one through the index on `tree.blob_id`; more than that, and the ref's tree is
/// read once and filtered. The files are the same, in no particular order.
fn indexed_files(
    conn: &Connection,
    ref_id: i64,
    candidates: Option<&[i64]>,
    lookup_limit: usize,
) -> Result<Vec<TreeFile>> {
    const COLUMNS: &str = "t.id, t.path, b.id, b.oid, b.lang, b.bytes, b.lines";
    fn file(r: &rusqlite::Row<'_>) -> rusqlite::Result<TreeFile> {
        Ok(TreeFile {
            tree_id: Some(r.get(0)?),
            path: r.get(1)?,
            oid: r.get(3)?,
            row: Some(BlobRow {
                id: r.get(2)?,
                lang: r.get(4)?,
                bytes: r.get::<_, i64>(5)?.max(0) as u64,
                lines: r.get::<_, i64>(6)?.max(0) as u64,
                text: true,
            }),
        })
    }
    let mut files = Vec::new();
    match candidates {
        Some(ids) if ids.len() <= lookup_limit => {
            let mut stmt = conn.prepare_cached(&format!(
                "SELECT {COLUMNS} FROM tree t JOIN blob b ON b.id = t.blob_id
                 WHERE t.blob_id = ?1 AND t.ref_id = ?2 AND b.text = 1"
            ))?;
            for id in ids {
                for row in stmt.query_map((id, ref_id), file)? {
                    files.push(row?);
                }
            }
        }
        _ => {
            let mut stmt = conn.prepare_cached(&format!(
                "SELECT {COLUMNS} FROM tree t JOIN blob b ON b.id = t.blob_id
                 WHERE t.ref_id = ?1 AND b.text = 1"
            ))?;
            for row in stmt.query_map([ref_id], file)? {
                let row = row?;
                let wanted = match (candidates, &row.row) {
                    (Some(ids), Some(blob)) => ids.binary_search(&blob.id).is_ok(),
                    _ => true,
                };
                if wanted {
                    files.push(row);
                }
            }
        }
    }
    Ok(files)
}

/// The line of a symbol that defines it: the first of its opening lines that holds its
/// name, else its first line.
fn definition_line(sym: &SymSpan, lines: &[&str]) -> u32 {
    let last = sym
        .end_line
        .min(sym.start_line.saturating_add(DEFINITION_SCAN_LINES - 1));
    (sym.start_line..=last)
        .find(|n| {
            n.checked_sub(1)
                .and_then(|i| lines.get(i as usize))
                .is_some_and(|line| !sym.name.is_empty() && line.contains(sym.name.as_str()))
        })
        .unwrap_or(sym.start_line)
}

/// Ties each matching line to the symbol it defines and the symbol around it, applies
/// the `kind` filter, and keeps only the symbols still referred to.
fn annotate(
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
        let lines = found
            .iter()
            .map(|m| FileLine {
                line: m.line,
                terms: m.terms,
                def: None,
                named: false,
                symbol: None,
            })
            .collect();
        return (lines, Vec::new());
    }
    let text_lines: Vec<&str> = text.lines().collect();
    // The first symbol in file order wins a line that defines several.
    let mut defined_at: BTreeMap<u32, usize> = BTreeMap::new();
    for (i, sym) in symbols.iter().enumerate() {
        defined_at
            .entry(definition_line(sym, &text_lines))
            .or_insert(i);
    }
    let mut lines: Vec<(FileLine, Option<usize>, Option<usize>)> = Vec::new();
    for m in found {
        let def = defined_at.get(&m.line).copied();
        if !kinds.is_empty() && !def.is_some_and(|i| kinds.iter().any(|k| *k == symbols[i].kind)) {
            continue;
        }
        // The innermost symbol around the line: the one that starts last.
        let around = symbols
            .iter()
            .enumerate()
            .filter(|(_, s)| s.start_line <= m.line && m.line <= s.end_line)
            .max_by_key(|(i, s)| (s.start_line, *i))
            .map(|(i, _)| i);
        lines.push((
            FileLine {
                line: m.line,
                terms: m.terms,
                def: None,
                named: def.is_some_and(|i| matcher.terms_matching(&symbols[i].name) > 0),
                symbol: None,
            },
            def,
            def.or(around),
        ));
    }
    let used: BTreeSet<usize> = lines
        .iter()
        .flat_map(|(_, def, symbol)| [*def, *symbol])
        .flatten()
        .collect();
    let position = |i: usize| -> Option<u32> {
        used.iter()
            .position(|u| *u == i)
            .and_then(|p| u32::try_from(p).ok())
    };
    let lines = lines
        .into_iter()
        .map(|(line, def, symbol)| FileLine {
            def: def.and_then(position),
            symbol: symbol.and_then(position),
            ..line
        })
        .collect();
    let kept = symbols
        .into_iter()
        .enumerate()
        .filter(|(i, _)| used.contains(i))
        .map(|(_, s)| s)
        .collect();
    (lines, kept)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sym(local_id: u32, kind: &str, name: &str, qname: &str, lines: (u32, u32)) -> SymSpan {
        SymSpan {
            local_id,
            kind: kind.to_string(),
            name: name.to_string(),
            qname: qname.to_string(),
            start_line: lines.0,
            end_line: lines.1,
            signature: Some(format!("sig {qname}")),
        }
    }

    fn found(lines: &[u32]) -> Vec<LineMatch> {
        lines
            .iter()
            .map(|line| LineMatch {
                line: *line,
                terms: 1,
            })
            .collect()
    }

    /// The pattern the lines below were "found" with.
    fn price() -> Matcher {
        Matcher::new(&crate::text::Pattern {
            query: "price".to_string(),
            mode: crate::text::SearchMode::Literal,
            case_sensitive: true,
        })
        .unwrap()
    }

    const SOURCE: &str = "\
use price;
#[derive(Debug)]
pub struct Quote {
    price: u32,
}
impl Quote {
    fn price(&self) -> u32 {
        self.price
    }
}
// price
";

    fn symbols() -> Vec<SymSpan> {
        vec![
            sym(0, "struct", "Quote", "Quote", (2, 5)),
            sym(1, "field", "price", "Quote.price", (4, 4)),
            sym(2, "method", "price", "Quote.price", (7, 9)),
        ]
    }

    #[test]
    fn the_defining_line_holds_the_name() {
        let lines: Vec<&str> = SOURCE.lines().collect();
        let syms = symbols();
        assert_eq!(
            definition_line(&syms[0], &lines),
            3,
            "past the attribute on the symbol's first line"
        );
        assert_eq!(definition_line(&syms[1], &lines), 4);
        assert_eq!(definition_line(&syms[2], &lines), 7);
        let absent = sym(0, "function", "nowhere", "nowhere", (2, 5));
        assert_eq!(
            definition_line(&absent, &lines),
            2,
            "the first line when the name is not found"
        );
        let far = sym(0, "function", "price", "price", (1, 400));
        assert_eq!(definition_line(&far, &lines), 1);
        let out_of_range = sym(0, "function", "x", "x", (900, 901));
        assert_eq!(definition_line(&out_of_range, &lines), 900);
        let zero = sym(0, "function", "x", "x", (0, 0));
        assert_eq!(definition_line(&zero, &lines), 0);
        let unnamed = sym(0, "function", "", "", (3, 4));
        assert_eq!(definition_line(&unnamed, &lines), 3);
    }

    #[test]
    fn lines_are_tied_to_definitions_and_enclosing_symbols() {
        let (lines, kept) = annotate(
            &found(&[1, 3, 4, 7, 8, 11]),
            symbols(),
            SOURCE,
            &[],
            &price(),
        );
        let view: Vec<(u32, Option<&str>, Option<&str>)> = lines
            .iter()
            .map(|l| {
                (
                    l.line,
                    l.def.map(|i| kept[i as usize].kind.as_str()),
                    l.symbol.map(|i| kept[i as usize].qname.as_str()),
                )
            })
            .collect();
        assert_eq!(
            view,
            [
                (1, None, None),
                (3, Some("struct"), Some("Quote")),
                (4, Some("field"), Some("Quote.price")),
                (7, Some("method"), Some("Quote.price")),
                (8, None, Some("Quote.price")),
                (11, None, None),
            ]
        );
        assert_eq!(kept.len(), 3);
        assert_eq!(kept[2].local_id, 2);
        assert_eq!(
            lines.iter().map(|l| l.named).collect::<Vec<_>>(),
            [false, false, true, true, false, false],
            "the struct is defined on a matching line, and is not what was searched for"
        );
    }

    #[test]
    fn unused_symbols_are_dropped_and_indices_follow() {
        let (lines, kept) = annotate(&found(&[8]), symbols(), SOURCE, &[], &price());
        assert_eq!(kept.len(), 1);
        assert_eq!(kept[0].kind, "method");
        assert_eq!(kept[0].local_id, 2, "the position in the file is kept");
        assert_eq!(lines[0].symbol, Some(0));
        assert_eq!(lines[0].def, None);
    }

    #[test]
    fn the_kind_filter_keeps_only_definitions_of_those_kinds() {
        let kinds = vec!["method".to_string(), "field".to_string()];
        let (lines, kept) = annotate(
            &found(&[1, 3, 4, 7, 8, 11]),
            symbols(),
            SOURCE,
            &kinds,
            &price(),
        );
        assert_eq!(lines.iter().map(|l| l.line).collect::<Vec<_>>(), [4, 7]);
        assert_eq!(kept.len(), 2);
        let (lines, _) = annotate(&found(&[1, 8]), symbols(), SOURCE, &kinds, &price());
        assert!(lines.is_empty());
        let (lines, _) = annotate(&found(&[1, 8]), Vec::new(), SOURCE, &kinds, &price());
        assert!(lines.is_empty(), "no symbols, so no definitions");
        let (lines, _) = annotate(&found(&[1, 8]), Vec::new(), SOURCE, &[], &price());
        assert_eq!(lines.len(), 2);
    }

    #[test]
    fn candidate_lookup_and_tree_filter_list_the_same_files() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(crate::store::db::SHARD_SQL).unwrap();
        let oid = |n: u8| Oid::from_bytes(&[n; 20]).unwrap();
        let mut ids = Vec::new();
        for n in 0..6u8 {
            let content: &[u8] = if n == 5 {
                b"\x00binary"
            } else {
                b"some text\n"
            };
            let mut bytes = content.to_vec();
            bytes.push(b'0' + n);
            ids.push(
                crate::text::index_blob(&conn, &oid(n), &bytes, 100)
                    .unwrap()
                    .blob_id,
            );
        }
        conn.execute_batch(
            "INSERT INTO head (ref_id, ref_name, commit_oid, indexed_at) VALUES
               (1, 'refs/heads/main', x'01', 0), (2, 'refs/heads/dev', x'02', 0);",
        )
        .unwrap();
        // Blob 0 at two paths, blob 3 only on the other ref, blob 4 nowhere, blob 5 binary.
        for (ref_id, path, blob) in [
            (1, "a", 0),
            (1, "dir/a-again", 0),
            (1, "b", 1),
            (1, "c", 2),
            (1, "bin", 5),
            (2, "a", 0),
            (2, "d", 3),
        ] {
            conn.execute(
                "INSERT INTO tree (ref_id, path, blob_id, mode) VALUES (?1, ?2, ?3, 33188)",
                (ref_id, path, ids[blob]),
            )
            .unwrap();
        }
        let list = |ref_id: i64, candidates: Option<&[i64]>, limit: usize| -> Vec<(String, Oid)> {
            let mut files = indexed_files(&conn, ref_id, candidates, limit).unwrap();
            files.sort_by(|a, b| a.path.cmp(&b.path));
            assert!(files.iter().all(|f| f.tree_id.is_some()));
            assert!(files.iter().all(|f| f.row.as_ref().is_some_and(|r| r.text)));
            files.into_iter().map(|f| (f.path, f.oid)).collect()
        };
        let all = list(1, None, 0);
        assert_eq!(
            all.iter().map(|(p, _)| p.as_str()).collect::<Vec<_>>(),
            ["a", "b", "c", "dir/a-again"],
            "text files of the ref; the binary one is not listed"
        );
        let mut wanted = vec![ids[0], ids[2], ids[3], ids[4], ids[5]];
        wanted.sort_unstable();
        for limit in [0, 1, 4, 5, 100] {
            assert_eq!(
                list(1, Some(&wanted), limit)
                    .iter()
                    .map(|(p, _)| p.as_str())
                    .collect::<Vec<_>>(),
                ["a", "c", "dir/a-again"],
                "limit {limit}"
            );
            assert_eq!(list(2, Some(&wanted), limit).len(), 2, "limit {limit}");
            assert!(list(1, Some(&[]), limit).is_empty());
            assert!(list(9, Some(&wanted), limit).is_empty(), "no such ref");
        }
        assert_eq!(list(2, None, 0).len(), 2);
    }

    #[test]
    fn an_extraction_maps_to_spans() {
        let extracted = crate::syntax::Extracted {
            lang: Some("rust"),
            parse: crate::syntax::ParseStatus::Ok,
            syms: vec![
                crate::syntax::Sym {
                    parent: None,
                    kind: "struct".into(),
                    name: "Quote".into(),
                    qname: "Quote".into(),
                    start_line: 2,
                    end_line: 5,
                    start_byte: 11,
                    end_byte: 60,
                    signature: Some("pub struct Quote".into()),
                    doc: None,
                },
                crate::syntax::Sym {
                    parent: Some(0),
                    kind: "field".into(),
                    name: "price".into(),
                    qname: "Quote.price".into(),
                    start_line: 4,
                    end_line: 4,
                    start_byte: 40,
                    end_byte: 50,
                    signature: None,
                    doc: None,
                },
            ],
            refs: Vec::new(),
            deps: Vec::new(),
            apis: Vec::new(),
        };
        let spans = spans_of(&extracted);
        assert_eq!(spans.len(), 2);
        assert_eq!(spans[1].local_id, 1);
        assert_eq!(spans[1].qname, "Quote.price");
        assert_eq!(spans[0].signature.as_deref(), Some("pub struct Quote"));
    }

    /// GC-1: `as_of` at a commit whose tree is a "git bomb" (here outside every tracked
    /// ref, as a pull request's head would be) is `not_indexed` at once; the tree is
    /// never expanded.
    #[test]
    fn as_of_a_git_bomb_is_refused_without_expanding_it() {
        use crate::git::testkit::TestRepo;
        use crate::store::testkit::TestRoot;
        use crate::store::{SyncOptions, sync_all};

        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.rs", "fn price() {}\n");
        let head = repo.commit("base");
        let bomb = crate::git::write_git_bomb(&repo, 10, 7, 2);
        let commit = repo.git(&[
            "commit-tree",
            &bomb.to_hex(),
            "-p",
            &head.to_hex(),
            "-m",
            "x",
        ]);
        repo.git(&["update-ref", "refs/heads/bomb", commit.trim()]);
        let t = TestRoot::new(tmp.path().join("root"), &[("example.test/x/y", &repo)]);
        let lease = t.lease();
        assert!(
            sync_all(&t.root, &lease, &SyncOptions::default())
                .unwrap()
                .ok()
        );

        let view = RepoView::open(&t.root, "example.test/x/y").unwrap();
        let query = CodeQuery {
            pattern: crate::text::Pattern {
                query: "price".to_string(),
                mode: crate::text::SearchMode::Literal,
                case_sensitive: true,
            },
            path: None,
            langs: Vec::new(),
            kinds: Vec::new(),
            as_of: Some(Oid::from_hex(commit.trim()).unwrap()),
            limit: 10,
            detailed: false,
        };
        let started = std::time::Instant::now();
        let err = collect(&view, &view.heads[0], &query).unwrap_err();
        assert_eq!(err.code(), "not_indexed", "{err}");
        assert!(err.to_string().contains("expands to more than"), "{err}");
        // The refusal above is the budget at work; the time is only a backstop against
        // expanding the tree first. Generous, so that a loaded machine cannot fail it
        // (audit P1, T-2).
        assert!(started.elapsed() < std::time::Duration::from_secs(60));

        // The same call at the head still answers.
        let at_head = CodeQuery {
            as_of: Some(head),
            ..query
        };
        assert_eq!(
            collect(&view, &view.heads[0], &at_head)
                .unwrap()
                .files
                .len(),
            1
        );
    }
}
