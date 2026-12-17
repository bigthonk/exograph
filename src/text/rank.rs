//! Ranking, paging and grouping of verified matches.
//!
//! A hit is one matching line. Its score is computed here, in application code, from
//! the verified matches alone, so it is a function of the searched trees and the query
//! and of nothing the index happens to hold:
//!
//! ```text
//! tf(t, f)   lines of file f that expression t matches
//! dl(f)      lines in file f;  avgdl = mean dl over the matched files
//! L          lines in all matched files;  l(t) = sum of tf(t, f) over them
//!
//! idf(t)     = ln(1 + (L - l(t) + 0.5) / (l(t) + 0.5))           rarity of t among the lines of the matched files
//! bm25(f)    = sum over t of idf(t) * tf * (K1 + 1) / (tf + K1 * (1 - B + B * dl / avgdl))
//! file(f)    = bm25(f) * (1 + NAME_BOOST * name/k + PATH_BOOST * dir/k)
//!              k expressions; `name` of them match the file name, `dir` the path only
//! line(f, i) = (1 + distinct/k) / 2 * (DEFINITION_BOOST if the line defines a symbol
//!              whose name the pattern matches)
//! score      = file(f) * line(f, i) / (1 + LINE_DECAY * r)
//!              r = the line's place among the file's lines, best `line` first, then line number
//! ```
//!
//! The decay spreads the first page over files: the best line of each file competes at
//! full weight and its further lines at less. Scores are rounded to four decimals, and
//! the order is the contract's (3.2): score descending, then repository, path and line.
//!
//! [`rank`] takes the matches of one repository or of several. Given several, the
//! statistics (`avgdl`, `L`, `l(t)`) cover all of them, so their scores are comparable.

use std::collections::BTreeMap;

use crate::error::{Error, Result};
use crate::mcp::types::{CodeLoc, Group, Hit, Loc, Scope};
use crate::store::RepoView;
use crate::text::search::{CodeSearch, FileMatch};
use crate::text::verify::lines_at;

/// BM25 term-frequency saturation.
pub const K1: f64 = 1.2;
/// BM25 length normalisation. Milder than the usual 0.75: a hit is a line, and the
/// definitions people look for sit in long files.
pub const B: f64 = 0.5;
/// Added to a file's weight when every expression matches its name.
pub const NAME_BOOST: f64 = 0.5;
/// Added when every expression matches its path and none its name.
pub const PATH_BOOST: f64 = 0.2;
/// Multiplies the weight of a line that defines a symbol whose name the pattern matches.
pub const DEFINITION_BOOST: f64 = 5.0;
/// How fast the further lines of one file lose weight.
pub const LINE_DECAY: f64 = 0.5;

/// One hit in the ranked order: a line of a file of one of the searches.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Ranked {
    /// Index into the slice given to [`rank`].
    pub search: usize,
    /// Index into that search's `files`.
    pub file: usize,
    /// Index into that file's `lines`.
    pub line: usize,
    pub score: f64,
}

fn round4(x: f64) -> f64 {
    if x.is_finite() {
        (x * 1e4).round() / 1e4
    } else {
        0.0
    }
}

/// The statistics the scores are computed from.
struct Corpus {
    terms: usize,
    avgdl: f64,
    idf: Vec<f64>,
}

impl Corpus {
    fn of(searches: &[CodeSearch]) -> Corpus {
        let terms = searches.iter().map(|s| s.terms).max().unwrap_or(0).max(1);
        let mut files = 0u64;
        let mut total_lines = 0u64;
        let mut term_lines = vec![0u64; terms];
        for file in searches.iter().flat_map(|s| &s.files) {
            files += 1;
            total_lines += file.total_lines.max(1);
            for (t, n) in file.term_lines.iter().enumerate().take(terms) {
                term_lines[t] += u64::from(*n);
            }
        }
        let l = total_lines as f64;
        Corpus {
            terms,
            avgdl: if files == 0 { 1.0 } else { l / files as f64 },
            idf: term_lines
                .iter()
                .map(|n| {
                    let n = (*n as f64).min(l);
                    (1.0 + (l - n + 0.5) / (n + 0.5)).ln()
                })
                .collect(),
        }
    }

    fn file_weight(&self, file: &FileMatch) -> f64 {
        let dl = file.total_lines.max(1) as f64;
        let norm = K1 * (1.0 - B + B * dl / self.avgdl);
        let bm25: f64 = file
            .term_lines
            .iter()
            .zip(&self.idf)
            .map(|(tf, idf)| {
                let tf = f64::from(*tf);
                idf * tf * (K1 + 1.0) / (tf + norm)
            })
            .sum();
        let k = self.terms as f64;
        let name = f64::from(file.name_terms).min(k);
        let dir = (f64::from(file.path_terms) - name).clamp(0.0, k);
        bm25 * (1.0 + NAME_BOOST * name / k + PATH_BOOST * dir / k)
    }

    fn line_weight(&self, file: &FileMatch, line: usize) -> f64 {
        let line = &file.lines[line];
        let k = self.terms.min(32) as f64;
        let coverage = (1.0 + f64::from(line.distinct_terms()).min(k) / k) / 2.0;
        if line.named {
            coverage * DEFINITION_BOOST
        } else {
            coverage
        }
    }
}

/// Every matching line of the given searches in the contract's order: score
/// descending, then repository, path and line ascending. Offsets into the result are
/// stable for as long as the searched commits and the query are the same, which is
/// what a paging cursor needs.
pub fn rank(searches: &[CodeSearch]) -> Vec<Ranked> {
    let corpus = Corpus::of(searches);
    let mut ranked = Vec::new();
    for (s, search) in searches.iter().enumerate() {
        for (f, file) in search.files.iter().enumerate() {
            let file_weight = corpus.file_weight(file);
            let mut order: Vec<(usize, f64)> = (0..file.lines.len())
                .map(|i| (i, corpus.line_weight(file, i)))
                .collect();
            // Best line first; lines are already in line order, and the sort is stable.
            order.sort_by(|a, b| b.1.total_cmp(&a.1));
            for (place, (line, weight)) in order.into_iter().enumerate() {
                ranked.push(Ranked {
                    search: s,
                    file: f,
                    line,
                    score: round4(file_weight * weight / (1.0 + LINE_DECAY * place as f64)),
                });
            }
        }
    }
    ranked.sort_by(|a, b| {
        let (sa, sb) = (&searches[a.search], &searches[b.search]);
        let (fa, fb) = (&sa.files[a.file], &sb.files[b.file]);
        b.score
            .total_cmp(&a.score)
            .then_with(|| sa.repo.cmp(&sb.repo))
            .then_with(|| fa.path.cmp(&fb.path))
            .then_with(|| fa.lines[a.line].line.cmp(&fb.lines[b.line].line))
            .then_with(|| a.search.cmp(&b.search))
    });
    ranked
}

/// The slice of `ranked` that starts at `offset` and holds at most `limit` hits, and
/// whether more follow it.
pub fn page(ranked: &[Ranked], offset: usize, limit: usize) -> (&[Ranked], bool) {
    let start = offset.min(ranked.len());
    let end = start.saturating_add(limit).min(ranked.len());
    (&ranked[start..end], end < ranked.len())
}

/// What `search` can count code hits by.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum GroupBy {
    /// The repository id.
    Repo,
    /// The path inside the repository.
    Path,
    /// `blob.lang`; `none` for a file with no recognised language.
    Lang,
    /// The kind of the symbol the line defines; `none` for a line that defines nothing.
    Kind,
}

impl GroupBy {
    /// The `group_by` values of tools-v2.json that apply to code.
    pub fn parse(s: &str) -> Option<GroupBy> {
        match s {
            "repo" => Some(GroupBy::Repo),
            "path" => Some(GroupBy::Path),
            "lang" => Some(GroupBy::Lang),
            "kind" => Some(GroupBy::Kind),
            _ => None,
        }
    }
}

/// The key of a group whose attribute is absent.
pub const NO_GROUP: &str = "none";

/// The number of hits (matching lines) per group, over everything the searches found,
/// in the contract's order: count descending, then key ascending.
pub fn groups(searches: &[CodeSearch], by: GroupBy) -> Vec<Group> {
    let mut counts: BTreeMap<&str, u64> = BTreeMap::new();
    for search in searches {
        for file in &search.files {
            match by {
                GroupBy::Kind => {
                    for line in &file.lines {
                        let kind = line
                            .def
                            .and_then(|i| file.symbols.get(i as usize))
                            .map_or(NO_GROUP, |s| s.kind.as_str());
                        *counts.entry(kind).or_default() += 1;
                    }
                }
                _ => {
                    let key = match by {
                        GroupBy::Repo => search.repo.as_str(),
                        GroupBy::Path => file.path.as_str(),
                        _ => file.lang.as_deref().unwrap_or(NO_GROUP),
                    };
                    *counts.entry(key).or_default() += file.lines.len() as u64;
                }
            }
        }
    }
    let mut groups: Vec<Group> = counts
        .into_iter()
        .map(|(key, count)| Group {
            key: key.to_string(),
            count,
        })
        .collect();
    groups.sort_by(|a, b| b.count.cmp(&a.count).then_with(|| a.key.cmp(&b.key)));
    groups
}

/// The contract's `Hit` for each entry of a page, in the page's order.
///
/// `views[i]` must be the view `searches[i]` was collected from. With `detailed`, each
/// hit carries its line verbatim (read again from git, once per file) and the
/// signature of its symbol. `refs` and `tier` are set when the line has a symbol, the
/// search ran at an indexed head, and resolved references to that symbol exist.
pub fn hits(
    searches: &[CodeSearch],
    views: &[&RepoView],
    page: &[Ranked],
    detailed: bool,
) -> Result<Vec<Hit>> {
    let stale = || Error::internal("a ranked hit does not belong to these searches");
    // The lines to read, per file.
    let mut wanted: BTreeMap<(usize, usize), Vec<u32>> = BTreeMap::new();
    for r in page {
        let file = searches
            .get(r.search)
            .and_then(|s| s.files.get(r.file))
            .ok_or_else(stale)?;
        let line = file.lines.get(r.line).ok_or_else(stale)?;
        if detailed {
            wanted
                .entry((r.search, r.file))
                .or_default()
                .push(line.line);
        }
    }
    let mut texts: BTreeMap<(usize, usize, u32), String> = BTreeMap::new();
    for ((s, f), numbers) in wanted {
        let view = views.get(s).ok_or_else(stale)?;
        let bytes = view.mirror.blob(&searches[s].files[f].blob)?;
        let text = String::from_utf8_lossy(&bytes);
        for (number, line) in numbers.iter().zip(lines_at(&text, &numbers)) {
            texts.insert((s, f, *number), line);
        }
    }

    let mut refs: BTreeMap<(usize, usize, u32), (u64, Option<u8>)> = BTreeMap::new();
    let mut out = Vec::with_capacity(page.len());
    for r in page {
        let search = &searches[r.search];
        let file = &search.files[r.file];
        let line = &file.lines[r.line];
        let symbol = line.symbol.and_then(|i| file.symbols.get(i as usize));
        let mut hit = Hit {
            loc: Loc::Code(CodeLoc {
                repo: search.repo.clone(),
                path: file.path.clone(),
                commit: search.commit,
                lines: Some([line.line, line.line]),
                symbol: symbol.map(|s| s.qname.clone()),
            }),
            scope: Scope::Code,
            score: r.score,
            refs: None,
            tier: None,
            by: None,
            text: None,
            signature: None,
            line: None,
            commit: None,
            matched: None,
            cut: None,
            superseded_by: Vec::new(),
        };
        if let (Some(symbol), Some(ref_id), Some(tree_id)) = (symbol, search.ref_id, file.tree_id) {
            let key = (r.search, r.file, symbol.local_id);
            let (count, tier) = match refs.get(&key) {
                Some(known) => *known,
                None => {
                    let view = views.get(r.search).ok_or_else(stale)?;
                    let found: (i64, Option<i64>) = view
                        .conn
                        .prepare_cached(
                            // Without the hint the planner walks every edge of the
                            // ref through the primary key.
                            "SELECT count(*), min(tier) FROM edge INDEXED BY edge_dst
                             WHERE ref_id = ?1 AND dst_tree = ?2 AND dst_sym = ?3",
                        )?
                        .query_row((ref_id, tree_id, symbol.local_id), |row| {
                            Ok((row.get(0)?, row.get(1)?))
                        })?;
                    let found = (
                        found.0.max(0) as u64,
                        found.1.and_then(|t| u8::try_from(t).ok()),
                    );
                    refs.insert(key, found);
                    found
                }
            };
            if count > 0 {
                hit.refs = Some(count);
                hit.tier = tier;
            }
        }
        if detailed {
            hit.text = Some(vec![
                texts
                    .get(&(r.search, r.file, line.line))
                    .cloned()
                    .unwrap_or_default(),
            ]);
            hit.signature = symbol.and_then(|s| s.signature.clone());
        }
        out.push(hit);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::text::search::{FileLine, SearchStats, SymSpan};
    use crate::util::Oid;

    fn oid(n: u8) -> Oid {
        Oid::from_bytes(&[n; 20]).unwrap()
    }

    fn line(n: u32, terms: u32) -> FileLine {
        FileLine {
            line: n,
            terms,
            def: None,
            named: false,
            symbol: None,
        }
    }

    fn file(path: &str, total_lines: u64, term_lines: &[u32], lines: Vec<FileLine>) -> FileMatch {
        FileMatch {
            path: path.to_string(),
            blob: oid(1),
            lang: None,
            bytes: total_lines * 20,
            total_lines,
            term_lines: term_lines.to_vec(),
            lines,
            symbols: Vec::new(),
            name_terms: 0,
            path_terms: 0,
            indexed: true,
            tree_id: None,
        }
    }

    fn search(repo: &str, terms: usize, files: Vec<FileMatch>) -> CodeSearch {
        CodeSearch {
            repo: repo.to_string(),
            commit: oid(9),
            terms,
            files,
            stats: SearchStats::default(),
            ref_id: None,
        }
    }

    fn order(searches: &[CodeSearch]) -> Vec<(String, String, u32)> {
        rank(searches)
            .iter()
            .map(|r| {
                let s = &searches[r.search];
                let f = &s.files[r.file];
                (s.repo.clone(), f.path.clone(), f.lines[r.line].line)
            })
            .collect()
    }

    /// Equal up to the rounding of the two scores compared.
    fn close(a: f64, b: f64) -> bool {
        (a - b).abs() < 5e-4
    }

    fn row(repo: &str, path: &str, line: u32) -> (String, String, u32) {
        (repo.to_string(), path.to_string(), line)
    }

    #[test]
    fn denser_files_rank_higher_and_ties_follow_path_and_line() {
        let s = search(
            "r",
            1,
            vec![
                file("b.rs", 100, &[1], vec![line(7, 1)]),
                file("a.rs", 100, &[1], vec![line(9, 1)]),
                file(
                    "dense.rs",
                    100,
                    &[3],
                    vec![line(1, 1), line(2, 1), line(3, 1)],
                ),
                file("long.rs", 1000, &[1], vec![line(5, 1)]),
            ],
        );
        let ranked = rank(std::slice::from_ref(&s));
        assert_eq!(ranked.len(), 6);
        assert_eq!(
            order(std::slice::from_ref(&s)),
            [
                row("r", "dense.rs", 1),
                row("r", "a.rs", 9),
                row("r", "b.rs", 7),
                row("r", "dense.rs", 2),
                row("r", "dense.rs", 3),
                row("r", "long.rs", 5),
            ],
            "more matching lines first; equal files by path; a file's further lines \
             decay; a long file with one match last"
        );
        assert!(ranked.windows(2).all(|w| w[0].score >= w[1].score));
        assert_eq!(ranked[1].score, ranked[2].score);
        assert!(ranked.iter().all(|r| r.score > 0.0));
        assert!(
            ranked
                .iter()
                .all(|r| (r.score * 1e4 - (r.score * 1e4).round()).abs() < 1e-6),
            "four decimals"
        );
    }

    #[test]
    fn the_formula_by_hand() {
        // One file, one expression: L = 10, l = 2, avgdl = dl = 10.
        let s = search(
            "r",
            1,
            vec![file("a", 10, &[2], vec![line(1, 1), line(2, 1)])],
        );
        let idf = (1.0 + (10.0 - 2.0 + 0.5) / (2.0 + 0.5f64)).ln();
        let bm25 = idf * 2.0 * (K1 + 1.0) / (2.0 + K1);
        let ranked = rank(&[s]);
        assert_eq!(ranked[0].score, round4(bm25));
        assert_eq!(ranked[1].score, round4(bm25 / (1.0 + LINE_DECAY)));
    }

    #[test]
    fn a_definition_line_leads_its_file() {
        let mut f = file("a.rs", 50, &[3], vec![line(4, 1), line(20, 1), line(30, 1)]);
        f.symbols.push(SymSpan {
            local_id: 0,
            kind: "function".into(),
            name: "price".into(),
            qname: "price".into(),
            start_line: 20,
            end_line: 25,
            signature: None,
        });
        f.lines[1].def = Some(0);
        f.lines[1].named = true;
        f.lines[1].symbol = Some(0);
        // A line that defines something else is not boosted.
        f.lines[2].def = Some(0);
        let other = file("b.rs", 50, &[3], vec![line(1, 1), line(2, 1), line(3, 1)]);
        let s = search("r", 1, vec![f, other]);
        assert_eq!(
            order(std::slice::from_ref(&s)),
            [
                row("r", "a.rs", 20),
                row("r", "b.rs", 1),
                row("r", "a.rs", 4),
                row("r", "b.rs", 2),
                row("r", "a.rs", 30),
                row("r", "b.rs", 3),
            ]
        );
        let ranked = rank(&[s]);
        assert!(close(ranked[0].score, ranked[1].score * DEFINITION_BOOST));
    }

    #[test]
    fn a_name_match_beats_a_path_match_beats_none() {
        let mut named = file("src/price.rs", 10, &[1], vec![line(1, 1)]);
        named.name_terms = 1;
        named.path_terms = 1;
        let mut in_dir = file("price/mod.rs", 10, &[1], vec![line(1, 1)]);
        in_dir.path_terms = 1;
        let plain = file("lib.rs", 10, &[1], vec![line(1, 1)]);
        let s = search("r", 1, vec![plain, in_dir, named]);
        assert_eq!(
            order(std::slice::from_ref(&s)),
            [
                row("r", "src/price.rs", 1),
                row("r", "price/mod.rs", 1),
                row("r", "lib.rs", 1),
            ]
        );
        let ranked = rank(&[s]);
        assert!(close(ranked[0].score, ranked[2].score * (1.0 + NAME_BOOST)));
        assert!(close(ranked[1].score, ranked[2].score * (1.0 + PATH_BOOST)));
    }

    #[test]
    fn words_weigh_rare_words_and_lines_with_more_words() {
        // "common" is on many lines, "rare" on few. Two files of equal length: one has
        // the rare word twice, the other the common word twice.
        let rare_heavy = file(
            "rare.rs",
            100,
            &[1, 2],
            vec![line(1, 0b01), line(2, 0b10), line(3, 0b10)],
        );
        let common_heavy = file(
            "common.rs",
            100,
            &[2, 1],
            vec![line(1, 0b01), line(2, 0b01), line(3, 0b10)],
        );
        let filler = file(
            "filler.rs",
            100,
            &[40, 1],
            (1..=41)
                .map(|n| line(n, if n == 41 { 0b10 } else { 0b01 }))
                .collect(),
        );
        let s = search("r", 2, vec![rare_heavy, common_heavy, filler]);
        let ranked = rank(std::slice::from_ref(&s));
        let best_of = |path: &str| {
            ranked
                .iter()
                .find(|r| s.files[r.file].path == path)
                .unwrap()
                .score
        };
        assert!(
            best_of("rare.rs") > best_of("common.rs"),
            "the rare word counts for more"
        );

        let both = file("a.rs", 10, &[2, 1], vec![line(3, 0b01), line(7, 0b11)]);
        let s = search("r", 2, vec![both]);
        assert_eq!(
            order(&[s]),
            [row("r", "a.rs", 7), row("r", "a.rs", 3)],
            "the line with both words first"
        );
    }

    #[test]
    fn several_repositories_share_statistics_and_order_by_repository_on_ties() {
        let a = search(
            "example.test/b",
            1,
            vec![file("x.rs", 10, &[1], vec![line(1, 1)])],
        );
        let b = search(
            "example.test/a",
            1,
            vec![file("x.rs", 10, &[1], vec![line(1, 1)])],
        );
        let searches = [a, b];
        let ranked = rank(&searches);
        assert_eq!(ranked[0].score, ranked[1].score);
        assert_eq!(
            order(&searches),
            [
                row("example.test/a", "x.rs", 1),
                row("example.test/b", "x.rs", 1)
            ]
        );
        assert!(rank(&[]).is_empty());
        assert!(rank(&[search("r", 1, Vec::new())]).is_empty());
    }

    #[test]
    fn odd_numbers_do_not_break_the_arithmetic() {
        // A file that claims no lines, more matching lines than lines, no expressions.
        let s = search(
            "r",
            0,
            vec![
                file("zero.rs", 0, &[5], vec![line(1, 1)]),
                file("none.rs", 3, &[], vec![line(1, 0)]),
            ],
        );
        let ranked = rank(&[s]);
        assert_eq!(ranked.len(), 2);
        assert!(ranked.iter().all(|r| r.score.is_finite() && r.score >= 0.0));
        assert_eq!(round4(f64::NAN), 0.0);
        assert_eq!(round4(f64::INFINITY), 0.0);
    }

    #[test]
    fn pages_are_stable_slices() {
        let s = search(
            "r",
            1,
            vec![file("a", 10, &[5], (1..=5).map(|n| line(n, 1)).collect())],
        );
        let ranked = rank(&[s]);
        let (first, more) = page(&ranked, 0, 2);
        assert_eq!((first.len(), more), (2, true));
        let (second, more) = page(&ranked, 2, 2);
        assert_eq!((second.len(), more), (2, true));
        let (third, more) = page(&ranked, 4, 2);
        assert_eq!((third.len(), more), (1, false));
        let (none, more) = page(&ranked, 9, 2);
        assert_eq!((none.len(), more), (0, false));
        let (all, more) = page(&ranked, 0, usize::MAX);
        assert_eq!((all.len(), more), (5, false));
        let (zero, more) = page(&ranked, 0, 0);
        assert_eq!((zero.len(), more), (0, true));
        let rejoined: Vec<Ranked> = [first, second, third].concat();
        assert_eq!(rejoined, ranked);
    }

    #[test]
    fn group_counts() {
        let mut rs = file("src/a.rs", 10, &[2], vec![line(1, 1), line(2, 1)]);
        rs.lang = Some("rust".into());
        rs.symbols.push(SymSpan {
            local_id: 0,
            kind: "function".into(),
            name: "a".into(),
            qname: "a".into(),
            start_line: 1,
            end_line: 2,
            signature: None,
        });
        rs.lines[0].def = Some(0);
        let mut py = file(
            "src/b.py",
            10,
            &[3],
            vec![line(1, 1), line(2, 1), line(3, 1)],
        );
        py.lang = Some("python".into());
        let txt = file("notes.txt", 10, &[1], vec![line(1, 1)]);
        let mut other = file("src/a.rs", 10, &[2], vec![line(4, 1), line(5, 1)]);
        other.lang = Some("rust".into());
        let searches = [
            search("example.test/one", 1, vec![rs, py, txt]),
            search("example.test/two", 1, vec![other]),
        ];
        let got = |by| -> Vec<(String, u64)> {
            groups(&searches, by)
                .into_iter()
                .map(|g| (g.key, g.count))
                .collect()
        };
        let want = |rows: &[(&str, u64)]| -> Vec<(String, u64)> {
            rows.iter().map(|(k, c)| (k.to_string(), *c)).collect()
        };
        assert_eq!(
            got(GroupBy::Repo),
            want(&[("example.test/one", 6), ("example.test/two", 2)])
        );
        assert_eq!(
            got(GroupBy::Path),
            want(&[("src/a.rs", 4), ("src/b.py", 3), ("notes.txt", 1)])
        );
        assert_eq!(
            got(GroupBy::Lang),
            want(&[("rust", 4), ("python", 3), ("none", 1)])
        );
        assert_eq!(got(GroupBy::Kind), want(&[("none", 7), ("function", 1)]));
        assert_eq!(GroupBy::parse("lang"), Some(GroupBy::Lang));
        assert_eq!(GroupBy::parse("author"), None);
        assert!(groups(&[], GroupBy::Repo).is_empty());
    }
}
