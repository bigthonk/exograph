//! Ranking, paging and grouping of verified matches.
//!
//! A hit is one matching line. Its score is computed here from the verified matches
//! alone, so it is a function of the searched trees and the query and of nothing the
//! index happens to hold:
//!
//! ```text
//! tf(t, f)   lines of file f that expression t matches
//! dl(f)      lines in file f;  avgdl = mean dl over the matched files
//! L          lines in all matched files;  l(t) = sum of tf(t, f) over them
//!
//! idf(t)     = ln(1 + (L - l(t) + 0.5) / (l(t) + 0.5))
//! bm25(f)    = sum over t of idf(t) * tf * (K1 + 1) / (tf + K1 * (1 - B + B * dl / avgdl))
//! file(f)    = bm25(f) * (1 + NAME_BOOST * name/k + PATH_BOOST * dir/k)
//!              k expressions; `name` of them match the file name, `dir` the path only
//! line(f, i) = (1 + distinct/k) / 2 * (DEFINITION_BOOST if the line defines a symbol
//!              whose name the pattern matches)
//! score      = file(f) * line(f, i) / (1 + LINE_DECAY * r)
//!              r = the line's place among the file's lines, best `line` first, then line number
//! ```
//!
//! Scores are rounded to four decimals, and the order is the contract's (3.2): score
//! descending, then repository, path and line.
//!
//! [`rank`] takes the matches of one repository or of several. Given several, the
//! statistics (`avgdl`, `L`, `l(t)`) cover all of them, so their scores are comparable.

use std::cmp::Ordering;
use std::collections::BTreeMap;

/// BM25 term-frequency saturation.
pub const K1: f64 = 1.2;
/// BM25 length normalisation.
pub const B: f64 = 0.5;
/// Added to a file's weight when every expression matches its name.
pub const NAME_BOOST: f64 = 0.5;
/// Added when every expression matches its path and none its name.
pub const PATH_BOOST: f64 = 0.2;
/// Multiplies the weight of a line that defines a symbol whose name the pattern matches.
pub const DEFINITION_BOOST: f64 = 5.0;
/// How fast the further lines of one file lose weight.
pub const LINE_DECAY: f64 = 0.5;

/// A definition in a file, as much as ranking and grouping need.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SymSpan {
    /// Position among the file's definitions in file order.
    pub local_id: u32,
    pub kind: String,
    pub name: String,
    pub qname: String,
    /// 1-based, inclusive.
    pub start_line: u32,
    pub end_line: u32,
    pub signature: Option<String>,
}

/// One matching line of a file.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FileLine {
    /// 1-based.
    pub line: u32,
    /// Which expressions of the pattern match the line.
    pub terms: u32,
    /// Index into [`FileMatch::symbols`] of the symbol this line defines.
    pub def: Option<u32>,
    /// True when the line defines a symbol and the pattern matches that symbol's name.
    pub named: bool,
    /// Index into [`FileMatch::symbols`] of the innermost symbol around the line.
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
    pub lang: Option<String>,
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
}

/// Every verified match of one query in one repository at one commit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CodeSearch {
    pub repo: String,
    /// The number of expressions in the pattern.
    pub terms: usize,
    /// Matching files, by path.
    pub files: Vec<FileMatch>,
}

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

/// `x` to four decimals; 0 for a value that is not finite.
pub fn round4(x: f64) -> f64 {
    if x.is_finite() {
        (x * 1e4).round() / 1e4
    } else {
        0.0
    }
}

/// The IEEE 754 total order (`f64::total_cmp`, which Rattle's library lacks).
pub fn total_cmp(a: f64, b: f64) -> Ordering {
    let mut left = a.to_bits() as i64;
    let mut right = b.to_bits() as i64;
    left ^= (((left >> 63) as u64) >> 1) as i64;
    right ^= (((right >> 63) as u64) >> 1) as i64;
    left.cmp(&right)
}

/// The statistics the scores are computed from.
struct Corpus {
    terms: usize,
    avgdl: f64,
    idf: Vec<f64>,
}

fn corpus_of(searches: &[CodeSearch]) -> Corpus {
    let mut terms: usize = 0;
    for search in searches {
        terms = terms.max(search.terms);
    }
    terms = terms.max(1);
    let mut files: u64 = 0;
    let mut total_lines: u64 = 0;
    let mut term_lines: Vec<u64> = vec![0; terms];
    for search in searches {
        for file in &search.files {
            files = files.saturating_add(1);
            total_lines = total_lines.saturating_add(file.total_lines.max(1));
            let mut t = 0;
            while t < terms && t < file.term_lines.len() {
                term_lines[t] = term_lines[t].saturating_add(file.term_lines[t] as u64);
                t += 1;
            }
        }
    }
    let l = total_lines as f64;
    let mut idf: Vec<f64> = Vec::with_capacity(terms);
    for n in &term_lines {
        let n = (*n as f64).min(l);
        idf.push((1.0 + (l - n + 0.5) / (n + 0.5)).ln());
    }
    Corpus {
        terms,
        avgdl: if files == 0 { 1.0 } else { l / files as f64 },
        idf,
    }
}

fn file_weight(corpus: &Corpus, file: &FileMatch) -> f64 {
    let dl = file.total_lines.max(1) as f64;
    let norm = K1 * (1.0 - B + B * dl / corpus.avgdl);
    let mut bm25 = 0.0;
    let mut t = 0;
    while t < file.term_lines.len() && t < corpus.idf.len() {
        let tf = file.term_lines[t] as f64;
        bm25 += corpus.idf[t] * tf * (K1 + 1.0) / (tf + norm);
        t += 1;
    }
    let k = corpus.terms as f64;
    let name = (file.name_terms as f64).min(k);
    let dir = (file.path_terms as f64 - name).max(0.0).min(k);
    bm25 * (1.0 + NAME_BOOST * name / k + PATH_BOOST * dir / k)
}

fn line_weight(corpus: &Corpus, line: &FileLine) -> f64 {
    let k = corpus.terms.min(32) as f64;
    let coverage = (1.0 + (line.distinct_terms() as f64).min(k) / k) / 2.0;
    if line.named {
        coverage * DEFINITION_BOOST
    } else {
        coverage
    }
}

/// The contract's order of two ranked lines of `searches`. Entries that do not
/// belong to `searches` compare by their indices alone.
fn contract_order(searches: &[CodeSearch], a: &Ranked, b: &Ranked) -> Ordering {
    let by_score = total_cmp(b.score, a.score);
    if by_score != Ordering::Equal {
        return by_score;
    }
    let (sa, sb) = match (searches.get(a.search), searches.get(b.search)) {
        (Some(sa), Some(sb)) => (sa, sb),
        _ => return a.search.cmp(&b.search),
    };
    let by_repo = sa.repo.cmp(&sb.repo);
    if by_repo != Ordering::Equal {
        return by_repo;
    }
    if let (Some(fa), Some(fb)) = (sa.files.get(a.file), sb.files.get(b.file)) {
        let by_path = fa.path.cmp(&fb.path);
        if by_path != Ordering::Equal {
            return by_path;
        }
        if let (Some(la), Some(lb)) = (fa.lines.get(a.line), fb.lines.get(b.line)) {
            let by_line = la.line.cmp(&lb.line);
            if by_line != Ordering::Equal {
                return by_line;
            }
        }
    }
    a.search.cmp(&b.search)
}

/// Every matching line of the given searches in the contract's order: score
/// descending, then repository, path and line ascending. Offsets into the result are
/// stable for as long as the searched commits and the query are the same, which is
/// what a paging cursor needs.
pub fn rank(searches: &[CodeSearch]) -> Vec<Ranked> {
    let corpus = corpus_of(searches);
    let mut ranked: Vec<Ranked> = Vec::new();
    let mut s = 0;
    while s < searches.len() {
        let search = &searches[s];
        let mut f = 0;
        while f < search.files.len() {
            let file = &search.files[f];
            let weight = file_weight(&corpus, file);
            let mut order: Vec<(usize, f64)> = Vec::with_capacity(file.lines.len());
            let mut i = 0;
            while i < file.lines.len() {
                order.push((i, line_weight(&corpus, &file.lines[i])));
                i += 1;
            }
            // Best line first; lines are already in line order, and the sort is stable.
            order.sort_by(|a, b| total_cmp(b.1, a.1));
            for (place, (line, line_weight)) in order.into_iter().enumerate() {
                ranked.push(Ranked {
                    search: s,
                    file: f,
                    line,
                    score: round4(weight * line_weight / (1.0 + LINE_DECAY * place as f64)),
                });
            }
            f += 1;
        }
        s += 1;
    }
    ranked.sort_by(|a, b| contract_order(searches, a, b));
    ranked
}

/// The slice of `ranked` that starts at `offset` and holds at most `limit` hits, and
/// whether more follow it.
pub fn page(ranked: &[Ranked], offset: usize, limit: usize) -> (&[Ranked], bool) {
    let start = offset.min(ranked.len());
    let end = start.saturating_add(limit).min(ranked.len());
    match ranked.get(start..end) {
        Some(part) => (part, end < ranked.len()),
        None => (&[], false),
    }
}

/// What `search` can count code hits by.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum GroupBy {
    /// The repository id.
    Repo,
    /// The path inside the repository.
    Path,
    /// The file's language; `none` for a file with no recognised language.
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

/// One group of hits and how many it has.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Group {
    pub key: String,
    pub count: u64,
}

fn count_into(counts: &mut BTreeMap<String, u64>, key: &str, n: u64) {
    match counts.get_mut(key) {
        Some(count) => *count = count.saturating_add(n),
        None => {
            counts.insert(String::from(key), n);
        }
    }
}

/// The kind of the symbol a line defines, or [`NO_GROUP`].
fn kind_of<'a>(file: &'a FileMatch, line: &FileLine) -> &'a str {
    match line.def {
        Some(index) => match file.symbols.get(index as usize) {
            Some(symbol) => symbol.kind.as_str(),
            None => NO_GROUP,
        },
        None => NO_GROUP,
    }
}

/// The number of hits (matching lines) per group, over everything the searches found,
/// in the contract's order: count descending, then key ascending.
pub fn groups(searches: &[CodeSearch], by: GroupBy) -> Vec<Group> {
    let mut counts: BTreeMap<String, u64> = BTreeMap::new();
    for search in searches {
        for file in &search.files {
            let lines = file.lines.len() as u64;
            match by {
                GroupBy::Kind => {
                    for line in &file.lines {
                        count_into(&mut counts, kind_of(file, line), 1);
                    }
                }
                GroupBy::Repo => count_into(&mut counts, &search.repo, lines),
                GroupBy::Path => count_into(&mut counts, &file.path, lines),
                GroupBy::Lang => {
                    let lang = match &file.lang {
                        Some(lang) => lang.as_str(),
                        None => NO_GROUP,
                    };
                    count_into(&mut counts, lang, lines);
                }
            }
        }
    }
    let mut groups: Vec<Group> = Vec::with_capacity(counts.len());
    for (key, count) in counts {
        groups.push(Group { key, count });
    }
    // Keys are ascending already, and the sort is stable.
    groups.sort_by_key(|a| std::cmp::Reverse(a.count));
    groups
}

#[cfg(test)]
mod tests {
    use super::*;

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
            lang: None,
            total_lines,
            term_lines: term_lines.to_vec(),
            lines,
            symbols: Vec::new(),
            name_terms: 0,
            path_terms: 0,
        }
    }

    fn search(repo: &str, terms: usize, files: Vec<FileMatch>) -> CodeSearch {
        CodeSearch {
            repo: repo.to_string(),
            terms,
            files,
        }
    }

    fn sym(kind: &str, name: &str, start_line: u32, end_line: u32) -> SymSpan {
        SymSpan {
            local_id: 0,
            kind: kind.into(),
            name: name.into(),
            qname: name.into(),
            start_line,
            end_line,
            signature: None,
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
        assert_eq!(ranked[0].score, 2.0372, "ln(4.4) * 4.4 / 3.2");
    }

    #[test]
    fn a_definition_line_leads_its_file() {
        let mut f = file("a.rs", 50, &[3], vec![line(4, 1), line(20, 1), line(30, 1)]);
        f.symbols.push(sym("function", "price", 20, 25));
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
                file(
                    "huge.rs",
                    u64::MAX,
                    &[u32::MAX, u32::MAX],
                    vec![line(1, u32::MAX)],
                ),
            ],
        );
        let ranked = rank(&[s]);
        assert_eq!(ranked.len(), 3);
        assert!(ranked.iter().all(|r| r.score.is_finite() && r.score >= 0.0));
        assert_eq!(round4(f64::NAN), 0.0);
        assert_eq!(round4(f64::INFINITY), 0.0);
    }

    #[test]
    fn the_total_order_is_the_standard_one() {
        let values = [
            f64::NEG_INFINITY,
            -1.5,
            -0.0,
            0.0,
            1e-300,
            0.5,
            1.0,
            f64::MAX,
            f64::INFINITY,
            f64::NAN,
            -f64::NAN,
        ];
        for a in values {
            for b in values {
                assert_eq!(total_cmp(a, b), a.total_cmp(&b), "{a} {b}");
            }
        }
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
        rs.symbols.push(sym("function", "a", 1, 2));
        rs.lines[0].def = Some(0);
        let mut py = file(
            "src/b.py",
            10,
            &[3],
            vec![line(1, 1), line(2, 1), line(3, 1)],
        );
        py.lang = Some("python".into());
        py.lines[0].def = Some(9);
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
