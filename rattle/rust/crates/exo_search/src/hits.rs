//! From verified matches to the answer of a `search` call over code: the order, the
//! page, the hits (the reference's `rank::hits`) and the group counts, as the
//! reference's tool layer (`src/mcp/tools/search.rs`) makes them.
//!
//! The score of a hit is its raw score ([`exo_text::rank::rank`]) divided by the best
//! raw score of the call, rounded to four decimals. The list is ordered by that share,
//! descending, then repository, path and line: two hits whose shares round to the same
//! number are in path order even when their raw scores differ.

use std::collections::BTreeMap;

use exo_code::BlobSource;
use exo_git::Oid;
use exo_text::plan::Pattern;
use exo_text::rank::{CodeSearch, Group, GroupBy, NO_GROUP, Ranked, groups, rank, total_cmp};
use exo_text::store::Source;
use exo_text::verify::lines_at;

use crate::collect::{CodeQuery, Found, SearchStats, collect};
use crate::glob::{PATH_GLOB_MAX_CHARS, PATH_GLOB_MAX_SEGMENTS, path_glob_segments};
use crate::index::CodeIndex;
use crate::matcher::{Matcher, SearchError};

/// `limit` when a call gives none.
pub const DEFAULT_LIMIT: usize = 20;
/// The largest `limit` (tools-v2.json, `Limit`).
pub const MAX_LIMIT: usize = 200;

/// One hit of scope `code`: a matching line.
#[derive(Clone, Debug, PartialEq)]
pub struct Hit {
    pub repo: String,
    pub path: String,
    pub commit: Oid,
    /// 1-based; the reference serves it as `lines: [line, line]`.
    pub line: u32,
    /// The qualified name of the symbol the line defines, else of the innermost symbol
    /// around it.
    pub symbol: Option<String>,
    /// The share of the best score of the call, four decimals.
    pub score: f64,
    /// Resolved references to `symbol`, when there are any.
    pub refs: Option<u64>,
    /// The strongest tier among them.
    pub tier: Option<u8>,
    /// The line, verbatim. Only when detailed.
    pub text: Option<String>,
    /// The signature of `symbol`. Only when detailed.
    pub signature: Option<String>,
}

/// A `search` call over the code of one indexed commit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Request {
    pub query: CodeQuery,
    /// Counts per group instead of hits.
    pub group_by: Option<GroupBy>,
    /// 1 to [`MAX_LIMIT`].
    pub limit: usize,
    /// Hits (or groups) to skip: what the reference's cursor carries.
    pub offset: usize,
    /// `verbosity: detailed`: fill `Hit::text` and `Hit::signature`.
    pub detailed: bool,
    /// False sends every expression through the regex VM (for measurements).
    pub literal_fast_path: bool,
}

impl Request {
    /// A call with the contract's defaults: every file, hits, the first page of 20.
    pub fn new(pattern: Pattern) -> Request {
        Request {
            query: CodeQuery {
                pattern,
                path: None,
                langs: Vec::new(),
                kinds: Vec::new(),
            },
            group_by: None,
            limit: DEFAULT_LIMIT,
            offset: 0,
            detailed: false,
            literal_fast_path: true,
        }
    }
}

/// The answer: `hits`, or `groups` when the call has `group_by`.
#[derive(Clone, Debug, PartialEq)]
pub struct SearchResult {
    pub hits: Option<Vec<Hit>>,
    pub groups: Option<Vec<Group>>,
    /// Whether more hits or groups follow this page.
    pub more: bool,
    /// The offset of the next page, when `more`.
    pub next_offset: Option<usize>,
    /// Hits (or groups) in all pages.
    pub total: usize,
    pub stats: SearchStats,
}

/// A score as a share of the best score, rounded to four decimals. A best score that
/// is not positive puts every hit at 1; a share that is not finite is 0.
pub fn score_share(score: f64, best: f64) -> f64 {
    if best > 0.0 {
        let mut share = score / best;
        // `clamp(0, 1)`, which keeps a NaN.
        share = share.clamp(0.0, 1.0);
        if share.is_finite() {
            (share * 1e4).round() / 1e4
        } else {
            0.0
        }
    } else {
        1.0
    }
}

/// The schema's rules for the arguments a code search reads, with the reference's
/// messages: `query` not empty, `limit` within 1 to 200, `path` at most 1024
/// characters and 64 segments.
pub fn validate(request: &Request) -> Result<(), SearchError> {
    if request.query.pattern.query.is_empty() {
        return Err(SearchError::invalid(
            "query",
            String::from("must not be empty"),
        ));
    }
    if request.limit < 1 {
        return Err(SearchError::invalid(
            "limit",
            String::from("must be at least 1"),
        ));
    }
    if request.limit > MAX_LIMIT {
        return Err(SearchError::invalid(
            "limit",
            format!("must be at most {MAX_LIMIT}"),
        ));
    }
    if let Some(path) = &request.query.path {
        if path.is_empty() {
            return Err(SearchError::invalid(
                "path",
                String::from("must not be empty"),
            ));
        }
        let chars = path.chars().count();
        if chars > PATH_GLOB_MAX_CHARS {
            return Err(SearchError::invalid(
                "path",
                format!("must be at most {PATH_GLOB_MAX_CHARS} characters long, and is {chars}"),
            ));
        }
        let segments = path_glob_segments(path);
        if segments > PATH_GLOB_MAX_SEGMENTS {
            return Err(SearchError::invalid(
                "path",
                format!(
                    "a path glob has at most {PATH_GLOB_MAX_SEGMENTS} segments, and this one has {segments}"
                ),
            ));
        }
    }
    Ok(())
}

/// Every matching line of the searches in the order of the answer, each with the
/// score the answer serves: the share of the best raw score, descending, then
/// repository, path and line, then the raw order.
pub fn order(searches: &[CodeSearch]) -> Vec<Ranked> {
    let mut ranked = rank(searches);
    let mut best: f64 = 0.0;
    for r in &ranked {
        if r.score.is_finite() && r.score > best {
            best = r.score;
        }
    }
    for r in ranked.iter_mut() {
        r.score = score_share(r.score, best);
    }
    // The sort is stable, so hits equal in all of these stay in the raw order.
    ranked.sort_by(|a, b| {
        let by_score = total_cmp(b.score, a.score);
        if by_score != core::cmp::Ordering::Equal {
            return by_score;
        }
        let place_a = place(searches, a);
        let place_b = place(searches, b);
        place_a.cmp(&place_b)
    });
    ranked
}

fn place<'a>(searches: &'a [CodeSearch], r: &Ranked) -> (&'a str, &'a str, u32) {
    match searches.get(r.search) {
        Some(search) => match search.files.get(r.file) {
            Some(file) => match file.lines.get(r.line) {
                Some(line) => (search.repo.as_str(), file.path.as_str(), line.line),
                None => (search.repo.as_str(), file.path.as_str(), 0),
            },
            None => (search.repo.as_str(), "", 0),
        },
        None => ("", "", 0),
    }
}

/// The slice of `items` that starts at `offset` and holds at most `limit`, and whether
/// more follow it.
pub fn page<T>(items: &[T], offset: usize, limit: usize) -> (&[T], bool) {
    let start = if offset < items.len() {
        offset
    } else {
        items.len()
    };
    let end = match start.checked_add(limit) {
        Some(end) => {
            if end < items.len() {
                end
            } else {
                items.len()
            }
        }
        None => items.len(),
    };
    (items.get(start..end).unwrap_or(&[]), end < items.len())
}

/// The hits of a page of [`order`] over one search (`Ranked::search` is not read).
///
/// With `detailed`, each hit carries its line verbatim (read again from `source`,
/// once per file) and the signature of its symbol. `refs` and `tier` are set when the
/// line has a symbol, the index has a graph, and resolved references to that symbol
/// exist.
pub fn hits<S: Source, B: BlobSource>(
    found: &Found,
    index: &CodeIndex<S>,
    source: &mut B,
    page: &[Ranked],
    detailed: bool,
) -> Result<Vec<Hit>, SearchError> {
    let stale =
        || SearchError::internal(String::from("a ranked hit does not belong to this search"));
    // The lines to read, per file.
    let mut texts: BTreeMap<(usize, u32), String> = BTreeMap::new();
    if detailed {
        let mut wanted: BTreeMap<usize, Vec<u32>> = BTreeMap::new();
        for r in page {
            let file = found.search.files.get(r.file).ok_or_else(stale)?;
            let line = file.lines.get(r.line).ok_or_else(stale)?;
            match wanted.get_mut(&r.file) {
                Some(numbers) => numbers.push(line.line),
                None => {
                    wanted.insert(r.file, vec![line.line]);
                }
            }
        }
        for (f, numbers) in &wanted {
            let oid = found.blobs.get(*f).ok_or_else(stale)?;
            let bytes = match source.read(oid) {
                Ok(bytes) => bytes,
                Err(message) => {
                    return Err(SearchError::internal(format!(
                        "a hit's file could not be read: {message}"
                    )));
                }
            };
            let text = core::str::from_utf8(&bytes).unwrap_or("");
            let lines = lines_at(text, numbers);
            for (number, line) in numbers.iter().zip(lines) {
                texts.insert((*f, *number), line);
            }
        }
    }

    let mut refs: BTreeMap<(usize, u32), (u64, Option<u8>)> = BTreeMap::new();
    let mut out: Vec<Hit> = Vec::with_capacity(page.len());
    for r in page {
        let file = found.search.files.get(r.file).ok_or_else(stale)?;
        let line = file.lines.get(r.line).ok_or_else(stale)?;
        let symbol = match line.symbol {
            Some(i) => file.symbols.get(i as usize),
            None => None,
        };
        let mut hit = Hit {
            repo: found.search.repo.clone(),
            path: file.path.clone(),
            commit: found.commit,
            line: line.line,
            symbol: symbol.map(|s| s.qname.clone()),
            score: r.score,
            refs: None,
            tier: None,
            text: None,
            signature: None,
        };
        if let (Some(symbol), Some(graph)) = (symbol, &index.graph) {
            let key = (r.file, symbol.local_id);
            let known = refs.get(&key).copied();
            let (count, tier) = match known {
                Some(known) => known,
                None => {
                    let mut counted: (u64, Option<u8>) = (0, None);
                    if let Some(graph_file) = graph.file_by_path(&file.path) {
                        let (start, end) = graph.file_symbols(graph_file);
                        if let Some(node) = start.checked_add(symbol.local_id) {
                            if node < end {
                                counted = graph.ref_count(node);
                            }
                        }
                    }
                    refs.insert(key, counted);
                    counted
                }
            };
            if count > 0 {
                hit.refs = Some(count);
                hit.tier = tier;
            }
        }
        if detailed {
            hit.text = Some(texts.get(&(r.file, line.line)).cloned().unwrap_or_default());
            hit.signature = match symbol {
                Some(symbol) => symbol.signature.clone(),
                None => None,
            };
        }
        out.push(hit);
    }
    Ok(out)
}

/// The group counts of a search as the tool serves them: the key of a file without a
/// language and of a line that defines nothing is empty, and the order is count
/// descending, then key ascending.
pub fn group_counts(searches: &[CodeSearch], by: GroupBy) -> Vec<Group> {
    let mut counts: BTreeMap<String, u64> = BTreeMap::new();
    for group in groups(searches, by) {
        if group.count == 0 {
            continue;
        }
        let absent = (by == GroupBy::Lang || by == GroupBy::Kind) && group.key == NO_GROUP;
        let key = if absent { String::new() } else { group.key };
        let slot = counts.entry(key).or_insert(0);
        *slot += group.count;
    }
    let mut all: Vec<Group> = Vec::with_capacity(counts.len());
    for (key, count) in counts {
        all.push(Group { key, count });
    }
    all.sort_by(|a, b| {
        let by_count = b.count.cmp(&a.count);
        if by_count != core::cmp::Ordering::Equal {
            return by_count;
        }
        a.key.cmp(&b.key)
    });
    all
}

/// One `search` call over the code of one commit: validate, compile, collect, order,
/// page, and build the page's hits.
pub fn search<S: Source, B: BlobSource>(
    index: &mut CodeIndex<S>,
    source: &mut B,
    request: &Request,
) -> Result<SearchResult, SearchError> {
    validate(request)?;
    // Whether the query can be run at all is known before anything is read.
    let matcher = Matcher::with_options(&request.query.pattern, request.literal_fast_path)?;
    let found = collect(index, source, &request.query, &matcher)?;
    let searches = core::slice::from_ref(&found.search);
    if let Some(by) = request.group_by {
        let all = group_counts(searches, by);
        let (served, more) = page(&all, request.offset, request.limit);
        return Ok(SearchResult {
            hits: None,
            groups: Some(served.to_vec()),
            more,
            next_offset: if more {
                Some(request.offset.saturating_add(served.len()))
            } else {
                None
            },
            total: all.len(),
            stats: found.stats,
        });
    }
    let ordered = order(searches);
    let (served, more) = page(&ordered, request.offset, request.limit);
    let built = hits(&found, index, source, served, request.detailed)?;
    Ok(SearchResult {
        more,
        next_offset: if more {
            Some(request.offset.saturating_add(built.len()))
        } else {
            None
        },
        hits: Some(built),
        groups: None,
        total: ordered.len(),
        stats: found.stats,
    })
}
