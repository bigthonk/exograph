//! `text`: the text index over file contents, and code search.
//!
//! Design (contract 2.1 and section 6, choice 3): `blob_text` holds trigram postings per
//! blob with no positions and no text. A query becomes a requirement on trigrams, which
//! gives candidate blobs; each candidate's text is then read from git and checked with a
//! real regex engine. The index never decides a match on its own.
//!
//! | File | Holds |
//! |---|---|
//! | `mod.rs` | [`index_blob`], the query types, [`search()`] |
//! | `fold.rs` | The case fold the index and the queries share |
//! | `trigram.rs` | [`TrigramQuery`], the [`TrigramIndex`] trait and its FTS5 implementation |
//! | `plan.rs` | From a pattern to the trigrams a match must contain |
//! | `verify.rs` | Which lines of a text match: the definition of a hit |
//! | `search.rs` | [`collect`]: candidates, verification, `as_of`, the syntax hook |
//! | `rank.rs` | [`rank()`], [`page`], [`groups`], [`hits`]: scores, order, paging, counts |
//! | `oracle.rs` | [`oracle()`]: the same answer by brute force, for tests and the evaluation |
//!
//! The tool layer has two ways in. [`search()`] answers for one repository. For several
//! repositories, paging or `group_by`, call [`collect`] per repository and then [`rank()`],
//! [`page`], [`hits`] or [`groups`] over all of the results; the scores are then computed
//! from shared statistics and are comparable across repositories.

pub mod fold;
pub mod oracle;
pub mod plan;
pub mod rank;
pub mod search;
pub mod trigram;
pub mod verify;

use rusqlite::Connection;

use crate::error::{Error, Result};
use crate::mcp::types::Hit;
use crate::store::{Head, NewBlob, RepoView, insert_blob};
use crate::util::Oid;

pub use oracle::oracle;
pub use rank::{GroupBy, Ranked, groups, hits, page, rank};
pub use search::{
    CodeSearch, FileLine, FileMatch, HookFile, IndexSyntax, NoSyntax, SearchStats, SymSpan,
    SyntaxHook, collect, collect_in, collect_with,
};
pub use trigram::{Fts5Trigram, TrigramIndex, TrigramQuery};
pub use verify::{LineMatch, Matcher, TextMatch};

/// The value of the shard's `meta.text_index`: the kind and version of the text index
/// this binary writes.
///
/// It names the index (`fts5-trigram`) and the version of what [`index_blob`] writes
/// into it: which contents count as text, how lines are counted and how the text is
/// folded ([`fold`]). Change the number whenever any of that changes. A shard whose
/// `meta` row differs is deleted and rebuilt on the next sync.
pub const TEXT_INDEX: &str = "fts5-trigram/1";

/// Why a file content is not in `blob_text`. When several apply, the first in this order
/// is the one reported.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum TextSkip {
    /// Larger than `[index] max_text_bytes`.
    Oversize,
    /// [`crate::git::is_binary`] says so: a NUL byte in the first 8000 bytes.
    Binary,
    /// Not valid UTF-8.
    NotUtf8,
}

/// What [`index_blob`] did with one file content.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct IndexedBlob {
    /// `blob.id` of the row just inserted; also the rowid in `blob_text`.
    pub blob_id: i64,
    /// `None` when the content went into `blob_text`.
    pub skip: Option<TextSkip>,
}

/// The number of lines in a file content, as `blob.lines` counts them: the number of
/// `\n` bytes, plus one when the content does not end with one. Empty content has 0.
pub fn count_lines(bytes: &[u8]) -> u64 {
    let newlines = bytes.iter().filter(|b| **b == b'\n').count() as u64;
    match bytes.last() {
        None => 0,
        Some(b'\n') => newlines,
        Some(_) => newlines + 1,
    }
}

/// Classifies a file content the way [`index_blob`] must: `None` when it is text to be
/// indexed, otherwise the reason it is skipped.
pub fn classify(bytes: &[u8], max_text_bytes: u64) -> Option<TextSkip> {
    if bytes.len() as u64 > max_text_bytes {
        Some(TextSkip::Oversize)
    } else if crate::git::is_binary(bytes) {
        Some(TextSkip::Binary)
    } else if std::str::from_utf8(bytes).is_err() {
        Some(TextSkip::NotUtf8)
    } else {
        None
    }
}

/// Indexes one file content that is not in `blob` yet. Called once per new blob, inside
/// the repository's ingest transaction, in ascending object-id order.
///
/// The indexer does not call this for a content larger than `max_text_bytes`: it reads
/// the size from the object's header and writes that `blob` row itself (`text = 0`,
/// `lines = 0`), so a huge file is never loaded. [`classify`] checks the size all the
/// same.
///
/// Must:
/// - insert exactly one `blob` row with [`crate::store::insert_blob`]: `oid`, `bytes`
///   (the length), `lines` ([`count_lines`]; 0 when skipped), `lang = NULL` and
///   `parse = 'none'` (the syntax module fills those two afterwards);
/// - when [`classify`] returns `None`, set `text = 1` and insert the content into
///   `blob_text` with `rowid` equal to the new `blob.id`;
/// - otherwise set `text = 0`, insert nothing into `blob_text`, and report the reason.
///
/// Must not read the clock or anything but its arguments (contract rule 2). The
/// indexer removes the rows again (`DELETE FROM blob_text WHERE rowid = <blob.id>`, then
/// the `blob` row) when no tracked tree holds the content any more.
pub fn index_blob(
    conn: &Connection,
    oid: &Oid,
    bytes: &[u8],
    max_text_bytes: u64,
) -> Result<IndexedBlob> {
    // The same decisions as `classify`, in the same order, keeping the checked text.
    let text: std::result::Result<&str, TextSkip> = if bytes.len() as u64 > max_text_bytes {
        Err(TextSkip::Oversize)
    } else if crate::git::is_binary(bytes) {
        Err(TextSkip::Binary)
    } else {
        std::str::from_utf8(bytes).map_err(|_| TextSkip::NotUtf8)
    };
    let blob_id = insert_blob(
        conn,
        &NewBlob {
            oid: *oid,
            lang: None,
            bytes: bytes.len() as u64,
            lines: if text.is_ok() { count_lines(bytes) } else { 0 },
            text: text.is_ok(),
            parse: "none",
        },
    )?;
    match text {
        Ok(text) => {
            Fts5Trigram::new(conn).add(blob_id, text)?;
            Ok(IndexedBlob {
                blob_id,
                skip: None,
            })
        }
        Err(skip) => Ok(IndexedBlob {
            blob_id,
            skip: Some(skip),
        }),
    }
}

/// Removes a content's postings from `blob_text`: the counterpart of [`index_blob`] for
/// the sweep. Equal to the statement the indexer runs itself
/// (`DELETE FROM blob_text WHERE rowid = <blob.id>`); the `blob` row is the caller's to
/// delete. Call it only for a content that was text-indexed.
pub fn remove_blob_text(conn: &Connection, blob_id: i64) -> Result<()> {
    Fts5Trigram::new(conn).remove(blob_id)
}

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

/// The longest `query` a search takes, in bytes. A megabyte of literal was handed to
/// the regular expression compiler, which refused it only after allocating for it.
pub const MAX_QUERY_BYTES: usize = 4096;
/// The most different words of a `words` query. Each word that the index cannot
/// narrow costs a scan of every file: 2,000 one-letter words took 38 s and 3 GB.
pub const MAX_QUERY_WORDS: usize = 64;

/// The words of a `words` query: the runs of text between whitespace and control
/// characters. A NUL or any other control character separates words as a space does:
/// no note, file or message line holds one inside a word, and SQLite's full-text query
/// parser stops reading a phrase at a NUL.
pub fn query_words(query: &str) -> impl Iterator<Item = &str> {
    query
        .split(|c: char| c.is_whitespace() || c.is_control())
        .filter(|word| !word.is_empty())
}

impl Pattern {
    /// The pattern as regular expressions over single lines.
    ///
    /// - `Literal`: one expression, the query escaped.
    /// - `Regex`: one expression, the query as written; `^` and `$` match at line ends.
    /// - `Words`: one expression per different word ([`query_words`]), each escaped.
    ///   A word that repeats an earlier one (in another case too, unless the search is
    ///   case-sensitive) adds nothing and is left out.
    ///
    /// A text matches when every expression matches somewhere in it, and a line is a
    /// matching line when any expression matches it. `invalid_argument` on `query` when
    /// the query is empty or is not a valid regular expression.
    pub fn regexes(&self) -> Result<Vec<regex::Regex>> {
        if self.query.len() > MAX_QUERY_BYTES {
            return Err(Error::invalid(
                "query",
                format!(
                    "the query is {} bytes long; at most {MAX_QUERY_BYTES} are searched for (a query is matched within single lines)",
                    self.query.len()
                ),
            ));
        }
        let sources: Vec<String> = match self.mode {
            SearchMode::Literal => vec![regex::escape(&self.query)],
            SearchMode::Regex => vec![self.query.clone()],
            SearchMode::Words => {
                // A word given twice asks for nothing the first did not: each word
                // costs a scan of its own where the index cannot narrow it.
                let mut seen: std::collections::BTreeSet<String> =
                    std::collections::BTreeSet::new();
                let mut words: Vec<String> = Vec::new();
                for word in query_words(&self.query) {
                    let key = if self.case_sensitive {
                        word.to_string()
                    } else {
                        word.to_lowercase()
                    };
                    if seen.insert(key) {
                        words.push(regex::escape(word));
                    }
                }
                if words.len() > MAX_QUERY_WORDS {
                    return Err(Error::invalid(
                        "query",
                        format!(
                            "the query has {} different words; at most {MAX_QUERY_WORDS} are searched for in one call",
                            words.len()
                        ),
                    ));
                }
                words
            }
        };
        if self.query.is_empty() || sources.is_empty() {
            return Err(Error::invalid("query", "the query is empty"));
        }
        sources
            .iter()
            .map(|source| {
                regex::RegexBuilder::new(source)
                    .case_insensitive(!self.case_sensitive)
                    .multi_line(true)
                    .build()
                    .map_err(|e| {
                        Error::invalid("query", format!("not a valid regular expression: {e}"))
                    })
            })
            .collect()
    }
}

/// A `search` call narrowed to scope `code` in one repository at one tracked ref.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct CodeQuery {
    pub pattern: Pattern,
    /// `PathGlob` on the repository path ([`crate::util::path_glob_match`]).
    pub path: Option<String>,
    /// Parser names (`blob.lang`); empty means every language.
    pub langs: Vec<String>,
    /// Symbol kinds; when not empty, only lines that define a symbol of one of these
    /// kinds are hits.
    pub kinds: Vec<String>,
    /// `as_of`, already resolved: search the tree at this commit instead of the indexed
    /// head. The shard holds postings only for the contents in the trees of its tracked
    /// heads (the indexer removes a content when its last tree lets go of it), so the
    /// contents of an older tree that are not in `blob` are read from `view.mirror` and
    /// searched directly. The matches do not depend on which pushes the shard happened
    /// to see (contract rule 3).
    pub as_of: Option<Oid>,
    /// Used by [`search()`] only: return at most this many hits, the best ones in
    /// contract order (score descending, then path and line ascending). [`collect`]
    /// ignores it and returns every match; the caller pages with [`page`].
    pub limit: usize,
    /// `verbosity: detailed`: fill `Hit.text` and `Hit.signature`.
    pub detailed: bool,
}

/// Searches the code of one repository.
///
/// Candidates come from `blob_text` (the trigrams the pattern requires, joined to the
/// `tree` rows of `head`); every candidate is verified against the blob's text read from
/// `view.mirror`, and a hit is a matching line. Each [`Hit`] has `scope: code`, a
/// [`crate::mcp::types::CodeLoc`] with `repo`, `path`, `commit` (the head, or `as_of`),
/// `lines` and, when a symbol encloses the line, `symbol`; plus `refs` and `tier` for
/// that symbol when edges exist. Ranking is BM25-like with a boost for definitions and
/// for a match in the file's name ([`rank()`]).
///
/// The result is the first `query.limit` hits in contract order. It is
/// [`collect`], [`rank()`], [`page`] and [`hits`] in a row; a caller that merges
/// repositories, pages or counts groups calls those itself.
///
/// A pattern that requires no trigram (shorter than three characters, or a regular
/// expression without a literal run) falls back to reading every text file of the tree,
/// and is still right. `as_of` at a commit that is not an indexed head searches that
/// commit's tree from git; it never answers `not_indexed`.
pub fn search(view: &RepoView, head: &Head, query: &CodeQuery) -> Result<Vec<Hit>> {
    let found = collect(view, head, query)?;
    let searches = std::slice::from_ref(&found);
    let ranked = rank(searches);
    let (first, _more) = page(&ranked, 0, query.limit);
    hits(searches, &[view], first, query.detailed)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn control_characters_separate_the_words_of_a_query() {
        fn words(q: &str) -> Vec<&str> {
            query_words(q).collect()
        }
        assert_eq!(words("wid\u{0}get"), ["wid", "get"]);
        assert_eq!(
            words(" cents\u{1}\u{7f}pr\tice \u{0}"),
            ["cents", "pr", "ice"]
        );
        assert!(words("\u{0}\u{1b}").is_empty());
        let pattern = |q: &str| Pattern {
            query: q.to_string(),
            mode: SearchMode::Words,
            case_sensitive: false,
        };
        let sources = |q: &str| -> Vec<String> {
            pattern(q)
                .regexes()
                .unwrap()
                .iter()
                .map(|r| r.as_str().to_string())
                .collect()
        };
        assert_eq!(sources("wid\u{0}get"), sources("wid get"));
        let empty = pattern("\u{0}").regexes().unwrap_err();
        assert_eq!(empty.code(), "invalid_argument");
    }

    #[test]
    fn line_counts() {
        assert_eq!(count_lines(b""), 0);
        assert_eq!(count_lines(b"a"), 1);
        assert_eq!(count_lines(b"a\n"), 1);
        assert_eq!(count_lines(b"a\nb"), 2);
        assert_eq!(count_lines(b"a\nb\n"), 2);
        assert_eq!(count_lines(b"\n\n"), 2);
    }

    #[test]
    fn classification_order() {
        assert_eq!(classify(b"fn main() {}\n", 100), None);
        assert_eq!(classify(b"", 0), None);
        assert_eq!(classify(b"0123456789", 9), Some(TextSkip::Oversize));
        assert_eq!(classify(b"0123456789", 10), None);
        assert_eq!(classify(b"\x00\x01\x02", 100), Some(TextSkip::Binary));
        assert_eq!(classify(b"caf\xe9\n", 100), Some(TextSkip::NotUtf8));
        assert_eq!(
            classify(b"\x00\xff", 1),
            Some(TextSkip::Oversize),
            "the size is checked before the content is looked at"
        );
        assert_eq!(classify("caf\u{e9}\n".as_bytes(), 100), None);
    }

    fn shard() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(crate::store::db::SHARD_SQL).unwrap();
        conn
    }

    fn oid(n: u8) -> Oid {
        Oid::from_bytes(&[n; 20]).unwrap()
    }

    type BlobRow = (i64, Option<String>, i64, i64, bool, String);

    fn blob_rows(conn: &Connection) -> Vec<BlobRow> {
        conn.prepare("SELECT id, lang, bytes, lines, text, parse FROM blob ORDER BY id")
            .unwrap()
            .query_map([], |r| {
                Ok((
                    r.get(0)?,
                    r.get(1)?,
                    r.get(2)?,
                    r.get(3)?,
                    r.get(4)?,
                    r.get(5)?,
                ))
            })
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap()
    }

    fn docs(conn: &Connection) -> i64 {
        conn.query_row("SELECT count(*) FROM blob_text_docsize", [], |r| r.get(0))
            .unwrap()
    }

    #[test]
    fn index_blob_writes_the_row_and_the_postings() {
        let conn = shard();
        let text = index_blob(&conn, &oid(1), b"fn Price() {}\nlet q = 1;", 100).unwrap();
        assert_eq!(text.skip, None);
        let empty = index_blob(&conn, &oid(2), b"", 100).unwrap();
        assert_eq!(empty.skip, None, "an empty file is text");
        let binary = index_blob(&conn, &oid(3), b"\x7fELF\x00\x01", 100).unwrap();
        assert_eq!(binary.skip, Some(TextSkip::Binary));
        let latin1 = index_blob(&conn, &oid(4), b"caf\xe9\n", 100).unwrap();
        assert_eq!(latin1.skip, Some(TextSkip::NotUtf8));
        let big = index_blob(&conn, &oid(5), b"0123456789\n", 10).unwrap();
        assert_eq!(big.skip, Some(TextSkip::Oversize));
        let unicode =
            index_blob(&conn, &oid(6), "Gr\u{f6}\u{df}e \u{17f}\n".as_bytes(), 100).unwrap();
        assert_eq!(unicode.skip, None);

        assert_eq!(
            blob_rows(&conn),
            [
                (text.blob_id, None, 24, 2, true, "none".to_string()),
                (empty.blob_id, None, 0, 0, true, "none".to_string()),
                (binary.blob_id, None, 6, 0, false, "none".to_string()),
                (latin1.blob_id, None, 5, 0, false, "none".to_string()),
                (big.blob_id, None, 11, 0, false, "none".to_string()),
                (unicode.blob_id, None, 11, 1, true, "none".to_string()),
            ]
        );
        assert_eq!(docs(&conn), 3, "one blob_text row per text content");

        let index = Fts5Trigram::new(&conn);
        let candidates = |s: &str| {
            index
                .candidates(&TrigramQuery::literal(s))
                .unwrap()
                .unwrap()
        };
        assert_eq!(candidates("price"), [text.blob_id], "the rowid is blob.id");
        assert_eq!(candidates("{}\nlet"), [text.blob_id]);
        assert_eq!(candidates("GR\u{d6}\u{1e9e}E S"), [unicode.blob_id]);
        assert!(
            candidates("ELF").is_empty(),
            "skipped contents have no postings"
        );
        assert!(candidates("0123").is_empty());

        // A second row for the same content is refused by the table, not papered over.
        assert!(index_blob(&conn, &oid(1), b"other", 100).is_err());
    }

    #[test]
    fn index_blob_decides_as_classify_does() {
        let cases: [&[u8]; 9] = [
            b"",
            b"plain\n",
            b"\x00",
            b"\xff\xfe",
            b"ok \xc3\xa9\n",
            b"truncated \xc3",
            b"0123456789",
            b"01234567890",
            &[b'a'; 9000],
        ];
        let mut late_nul = vec![b'a'; 9000];
        late_nul[8500] = 0;
        let conn = shard();
        for (i, bytes) in cases
            .iter()
            .copied()
            .chain([late_nul.as_slice()])
            .enumerate()
        {
            for (j, max) in [0u64, 10, 100_000].into_iter().enumerate() {
                let got = index_blob(&conn, &oid((i * 3 + j) as u8), bytes, max).unwrap();
                assert_eq!(got.skip, classify(bytes, max), "{bytes:?} with {max}");
            }
        }
        // A NUL after the first 8000 bytes does not make a content binary. It is indexed
        // as a space, so the text around it is still found.
        let conn = shard();
        let mut text = vec![b'a'; 8500];
        text.extend_from_slice(b"xy\0zw tail");
        let got = index_blob(&conn, &oid(1), &text, 100_000).unwrap();
        assert_eq!(got.skip, None);
        let index = Fts5Trigram::new(&conn);
        for needle in ["zw tail", "xy\0zw", "axy"] {
            assert_eq!(
                index.candidates(&TrigramQuery::literal(needle)).unwrap(),
                Some(vec![got.blob_id]),
                "{needle:?}"
            );
        }
    }

    #[test]
    fn removing_a_content_leaves_no_postings() {
        let conn = shard();
        let a = index_blob(&conn, &oid(1), b"shared words here\n", 100).unwrap();
        let b = index_blob(&conn, &oid(2), b"shared words there\n", 100).unwrap();
        remove_blob_text(&conn, a.blob_id).unwrap();
        conn.execute("DELETE FROM blob WHERE id = ?1", [a.blob_id])
            .unwrap();
        let index = Fts5Trigram::new(&conn);
        assert_eq!(
            index.candidates(&TrigramQuery::literal("shared")).unwrap(),
            Some(vec![b.blob_id])
        );
        assert_eq!(
            index.candidates(&TrigramQuery::literal("here\n")).unwrap(),
            Some(vec![b.blob_id]),
            "\"there\" holds it too"
        );
        assert_eq!(
            index.candidates(&TrigramQuery::literal("s here")).unwrap(),
            Some(vec![])
        );
        assert_eq!(docs(&conn), 1);
        // The statement the indexer runs itself does the same.
        conn.execute("DELETE FROM blob_text WHERE rowid = ?1", [b.blob_id])
            .unwrap();
        assert_eq!(docs(&conn), 0);
        assert_eq!(
            index.candidates(&TrigramQuery::literal("shared")).unwrap(),
            Some(vec![])
        );
    }

    #[test]
    fn modes() {
        assert_eq!(SearchMode::default(), SearchMode::Words);
        assert_eq!(SearchMode::parse("regex"), Some(SearchMode::Regex));
        assert_eq!(SearchMode::parse("fuzzy"), None);
    }

    #[test]
    fn patterns_compile_per_mode() {
        let p = |query: &str, mode, case_sensitive| Pattern {
            query: query.to_string(),
            mode,
            case_sensitive,
        };
        let text = "struct Quote;\nFn Price(a.b) {}\n";

        let lit = p("price(a.b)", SearchMode::Literal, false)
            .regexes()
            .unwrap();
        assert_eq!(lit.len(), 1);
        assert!(
            lit[0].is_match(text),
            "the dot and the brackets are literal, the case is folded"
        );
        assert!(!lit[0].is_match("price(aXb)"));
        assert!(
            !p("price(a.b)", SearchMode::Literal, true)
                .regexes()
                .unwrap()[0]
                .is_match(text)
        );

        let re = p("^fn price", SearchMode::Regex, false).regexes().unwrap();
        assert_eq!(
            re[0].find(text).unwrap().start(),
            14,
            "^ matches at a line start"
        );
        let err = p("(unclosed", SearchMode::Regex, false)
            .regexes()
            .unwrap_err();
        assert_eq!(err.code(), "invalid_argument");
        assert_eq!(err.to_json()["error"]["field"], "query");

        let words = p("quote  price", SearchMode::Words, false)
            .regexes()
            .unwrap();
        assert_eq!(words.len(), 2);
        assert!(words.iter().all(|w| w.is_match(text)));
        // A repeated word is one expression; more words or bytes than the limits are
        // refused before anything is compiled or scanned.
        let repeated = p("price Price  price total", SearchMode::Words, false);
        assert_eq!(repeated.regexes().unwrap().len(), 2);
        let cased = p("price Price", SearchMode::Words, true);
        assert_eq!(cased.regexes().unwrap().len(), 2);
        let many: String = (0..=MAX_QUERY_WORDS).map(|i| format!("w{i} ")).collect();
        let err = p(&many, SearchMode::Words, false).regexes().unwrap_err();
        assert_eq!(err.code(), "invalid_argument");
        assert!(err.to_string().contains("different words"), "{err}");
        let same: String = "e ".repeat(2000);
        assert_eq!(
            p(&same, SearchMode::Words, false).regexes().unwrap().len(),
            1
        );
        let long = "a".repeat(MAX_QUERY_BYTES + 1);
        for mode in [SearchMode::Literal, SearchMode::Regex, SearchMode::Words] {
            let err = p(&long, mode, false).regexes().unwrap_err();
            assert_eq!(err.code(), "invalid_argument", "{mode:?}");
            assert!(err.to_string().len() < 300, "the query is not repeated");
        }
        assert!(p("", SearchMode::Words, false).regexes().is_err());
        assert!(p("   ", SearchMode::Words, false).regexes().is_err());
    }
}
