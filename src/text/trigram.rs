//! The trigram index behind a narrow trait.
//!
//! An index answers one question: which documents *may* contain what a
//! [`TrigramQuery`] asks for. It never decides a match; every candidate is verified
//! against the text. [`Fts5Trigram`] is the implementation the contract's DDL gives
//! (`blob_text`, an FTS5 table with the trigram tokenizer, no positions and no stored
//! text). An owned postings file can replace it by implementing [`TrigramIndex`]: the
//! query planner, the verifier and the ranking do not know which one they talk to.

use std::collections::BTreeSet;

use rusqlite::Connection;

use crate::error::Result;
use crate::text::fold::{fold_char, fold_for_ascii_folding_index, fold_str};

/// The most trigrams one query sends to the index. A required trigram may always be
/// left out (the candidates only grow), so longer queries are thinned to this many.
pub const MAX_TERMS: usize = 48;

/// What a document must contain to be a candidate, in terms of folded trigrams
/// ([`fold_char`]). Built by [`mod@crate::text::plan`]; the constructors keep it in one
/// normal form, so equal requirements are equal values.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum TrigramQuery {
    /// Nothing can be required: every document is a candidate.
    All,
    /// The document holds this folded three-character string.
    Tri(String),
    /// Every part holds. Never empty, never nested, never holds `All`.
    And(Vec<TrigramQuery>),
    /// At least one part holds. Never empty, never nested, never holds `All`.
    Or(Vec<TrigramQuery>),
}

impl TrigramQuery {
    /// The requirement for a text that contains `literal`, compared case-insensitively:
    /// each of its three-character windows. Shorter than three characters gives `All`.
    pub fn literal(literal: &str) -> TrigramQuery {
        let folded: Vec<char> = literal.chars().map(fold_char).collect();
        TrigramQuery::and(
            folded
                .windows(3)
                .map(|w| TrigramQuery::Tri(w.iter().collect()))
                .collect(),
        )
    }

    /// All of `parts`.
    pub fn and(parts: Vec<TrigramQuery>) -> TrigramQuery {
        let mut flat = BTreeSet::new();
        for part in parts {
            match part {
                TrigramQuery::All => {}
                TrigramQuery::And(inner) => flat.extend(inner),
                other => {
                    flat.insert(other);
                }
            }
        }
        match flat.len() {
            0 => TrigramQuery::All,
            1 => flat.into_iter().next().unwrap_or(TrigramQuery::All),
            _ => TrigramQuery::And(flat.into_iter().collect()),
        }
    }

    /// Any of `parts`. No parts at all gives `All`, the safe answer.
    pub fn or(parts: Vec<TrigramQuery>) -> TrigramQuery {
        let mut flat = BTreeSet::new();
        for part in parts {
            match part {
                TrigramQuery::All => return TrigramQuery::All,
                TrigramQuery::Or(inner) => flat.extend(inner),
                other => {
                    flat.insert(other);
                }
            }
        }
        match flat.len() {
            0 => TrigramQuery::All,
            1 => flat.into_iter().next().unwrap_or(TrigramQuery::All),
            _ => TrigramQuery::Or(flat.into_iter().collect()),
        }
    }

    pub fn is_all(&self) -> bool {
        matches!(self, TrigramQuery::All)
    }

    /// The number of trigrams in the query, counting repeats in different branches.
    pub fn terms(&self) -> usize {
        match self {
            TrigramQuery::All => 0,
            TrigramQuery::Tri(_) => 1,
            TrigramQuery::And(parts) | TrigramQuery::Or(parts) => {
                parts.iter().map(TrigramQuery::terms).sum()
            }
        }
    }

    /// The same requirement or a weaker one, with at most `max` trigrams. Parts of an
    /// `And` are dropped, evenly, until it fits; an `Or` cannot lose a branch, so one
    /// that does not fit becomes `All`.
    pub fn limited(self, max: usize) -> TrigramQuery {
        if self.terms() <= max {
            return self;
        }
        match self {
            TrigramQuery::And(parts) => {
                let (tris, rest): (Vec<_>, Vec<_>) = parts
                    .into_iter()
                    .partition(|p| matches!(p, TrigramQuery::Tri(_)));
                let mut kept = Vec::new();
                let mut budget = max;
                let take = tris.len().min(budget);
                if take > 0 {
                    // `take` trigrams spread over the sorted list, ends included.
                    let n = tris.len();
                    let picks: BTreeSet<usize> = (0..take)
                        .map(|i| {
                            if take == 1 {
                                0
                            } else {
                                i * (n - 1) / (take - 1)
                            }
                        })
                        .collect();
                    budget -= picks.len();
                    kept.extend(
                        tris.into_iter()
                            .enumerate()
                            .filter(|(i, _)| picks.contains(i))
                            .map(|(_, t)| t),
                    );
                }
                let mut rest = rest;
                rest.sort_by_key(TrigramQuery::terms);
                for part in rest {
                    let cost = part.terms();
                    if cost <= budget {
                        budget -= cost;
                        kept.push(part);
                    }
                }
                TrigramQuery::and(kept)
            }
            _ => TrigramQuery::All,
        }
    }

    /// Whether a text that is already folded ([`fold_str`]) satisfies the query. This is
    /// the definition every index implementation has to be a superset of.
    pub fn accepts_folded(&self, folded: &str) -> bool {
        match self {
            TrigramQuery::All => true,
            TrigramQuery::Tri(t) => folded.contains(t.as_str()),
            TrigramQuery::And(parts) => parts.iter().all(|p| p.accepts_folded(folded)),
            TrigramQuery::Or(parts) => parts.iter().any(|p| p.accepts_folded(folded)),
        }
    }

    /// [`TrigramQuery::accepts_folded`] for a text as it is in a file.
    pub fn accepts(&self, text: &str) -> bool {
        self.is_all() || self.accepts_folded(&fold_str(text))
    }

    /// The query in FTS5's syntax, each trigram a quoted string. `None` for `All`.
    fn to_fts5(&self) -> Option<String> {
        fn write(q: &TrigramQuery, nested: bool, out: &mut String) {
            match q {
                TrigramQuery::All => {}
                TrigramQuery::Tri(t) => {
                    out.push('"');
                    for c in t.chars() {
                        if c == '"' {
                            out.push('"');
                        }
                        out.push(c);
                    }
                    out.push('"');
                }
                TrigramQuery::And(parts) | TrigramQuery::Or(parts) => {
                    let joiner = if matches!(q, TrigramQuery::And(_)) {
                        " AND "
                    } else {
                        " OR "
                    };
                    if nested {
                        out.push('(');
                    }
                    for (i, part) in parts.iter().enumerate() {
                        if i > 0 {
                            out.push_str(joiner);
                        }
                        write(part, true, out);
                    }
                    if nested {
                        out.push(')');
                    }
                }
            }
        }
        if self.is_all() {
            return None;
        }
        let mut out = String::new();
        write(self, false, &mut out);
        Some(out)
    }
}

/// A document-level trigram index: documents go in under an integer id, and a query
/// gives back the ids that may match.
///
/// The one rule an implementation must keep: for a document added with text `t`,
/// [`TrigramIndex::candidates`] returns its id for every query `q` with
/// `q.accepts(t)`. Extra ids are allowed and expected.
pub trait TrigramIndex {
    /// Adds a document. `doc` must not be in the index.
    fn add(&self, doc: i64, text: &str) -> Result<()>;

    /// Removes a document by id alone; the index does not need its text back.
    fn remove(&self, doc: i64) -> Result<()>;

    /// The candidate ids in ascending order, or `None` when the query cannot narrow
    /// anything ([`TrigramQuery::All`]) and every document is a candidate.
    fn candidates(&self, query: &TrigramQuery) -> Result<Option<Vec<i64>>>;
}

/// The shard's `blob_text` table (contract 2.1) as a [`TrigramIndex`]. The document id
/// is `blob.id`.
///
/// The table is declared with `detail=none`, which keeps a posting per trigram and
/// document and nothing else. It therefore refuses phrase queries, and a quoted string
/// longer than three characters is one: a substring is sent as the AND of its windows.
pub struct Fts5Trigram<'c> {
    conn: &'c Connection,
}

impl<'c> Fts5Trigram<'c> {
    pub fn new(conn: &'c Connection) -> Fts5Trigram<'c> {
        Fts5Trigram { conn }
    }
}

impl TrigramIndex for Fts5Trigram<'_> {
    fn add(&self, doc: i64, text: &str) -> Result<()> {
        // SQLite lowercases ASCII itself; everything else is folded here, so that the
        // postings agree with the regex engine on what a case-insensitive match is.
        let body = fold_for_ascii_folding_index(text);
        self.conn
            .prepare_cached("INSERT INTO blob_text (rowid, body) VALUES (?1, ?2)")?
            .execute((doc, body.as_ref()))?;
        Ok(())
    }

    fn remove(&self, doc: i64) -> Result<()> {
        self.conn
            .prepare_cached("DELETE FROM blob_text WHERE rowid = ?1")?
            .execute([doc])?;
        Ok(())
    }

    fn candidates(&self, query: &TrigramQuery) -> Result<Option<Vec<i64>>> {
        let Some(expr) = query.to_fts5() else {
            return Ok(None);
        };
        let mut stmt = self.conn.prepare_cached(
            "SELECT rowid FROM blob_text WHERE blob_text MATCH ?1 ORDER BY rowid",
        )?;
        let ids = stmt
            .query_map([expr], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<i64>>>()?;
        Ok(Some(ids))
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::store::db::SHARD_SQL;

    pub(crate) fn tri(s: &str) -> TrigramQuery {
        TrigramQuery::Tri(s.to_string())
    }

    /// A small deterministic generator for the property tests (xorshift64*).
    pub(crate) struct Rng(pub u64);

    impl Rng {
        pub(crate) fn next(&mut self) -> u64 {
            self.0 ^= self.0 >> 12;
            self.0 ^= self.0 << 25;
            self.0 ^= self.0 >> 27;
            self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
        }

        pub(crate) fn below(&mut self, n: usize) -> usize {
            (self.next() % n.max(1) as u64) as usize
        }

        pub(crate) fn pick<'a, T>(&mut self, items: &'a [T]) -> &'a T {
            &items[self.below(items.len())]
        }
    }

    fn shard() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(SHARD_SQL).unwrap();
        conn
    }

    #[test]
    fn literals_become_folded_windows() {
        assert_eq!(TrigramQuery::literal(""), TrigramQuery::All);
        assert_eq!(TrigramQuery::literal("ab"), TrigramQuery::All);
        assert_eq!(TrigramQuery::literal("aBc"), tri("abc"));
        assert_eq!(
            TrigramQuery::literal("Ice_"),
            TrigramQuery::And(vec![tri("ce_"), tri("ice")]),
            "sorted, folded"
        );
        assert_eq!(
            TrigramQuery::literal("aaaa"),
            tri("aaa"),
            "repeats collapse"
        );
        assert_eq!(TrigramQuery::literal("ΣΟΣ"), tri("σοσ"));
        assert_eq!(TrigramQuery::literal("a\0b"), tri("a b"));
    }

    #[test]
    fn and_or_normal_form() {
        let a = tri("aaa");
        let b = tri("bbb");
        assert_eq!(TrigramQuery::and(vec![]), TrigramQuery::All);
        assert_eq!(TrigramQuery::or(vec![]), TrigramQuery::All);
        assert_eq!(
            TrigramQuery::and(vec![TrigramQuery::All, a.clone()]),
            a.clone()
        );
        assert_eq!(
            TrigramQuery::or(vec![TrigramQuery::All, a.clone()]),
            TrigramQuery::All
        );
        assert_eq!(
            TrigramQuery::and(vec![
                b.clone(),
                TrigramQuery::and(vec![a.clone(), b.clone()])
            ]),
            TrigramQuery::And(vec![a.clone(), b.clone()])
        );
        assert_eq!(
            TrigramQuery::or(vec![
                b.clone(),
                TrigramQuery::or(vec![a.clone(), b.clone()])
            ]),
            TrigramQuery::Or(vec![a.clone(), b.clone()])
        );
        let mixed = TrigramQuery::and(vec![
            TrigramQuery::or(vec![a.clone(), b.clone()]),
            tri("ccc"),
        ]);
        assert_eq!(mixed.terms(), 3);
        assert_eq!(mixed.to_fts5().unwrap(), "\"ccc\" AND (\"aaa\" OR \"bbb\")");
        assert_eq!(tri("a\"b").to_fts5().unwrap(), "\"a\"\"b\"");
        assert_eq!(TrigramQuery::All.to_fts5(), None);
    }

    #[test]
    fn accepts_is_the_reference_semantics() {
        let q = TrigramQuery::and(vec![
            TrigramQuery::literal("price"),
            TrigramQuery::or(vec![
                TrigramQuery::literal("quote"),
                TrigramQuery::literal("claim"),
            ]),
        ]);
        assert!(q.accepts("fn PRICE(q: Quote)"));
        assert!(q.accepts("claim price"));
        assert!(!q.accepts("price only"));
        assert!(!q.accepts("quote only"));
        assert!(TrigramQuery::All.accepts(""));
        assert!(TrigramQuery::literal("STRASSE").accepts("ſtraſſe"));
    }

    #[test]
    fn limiting_only_weakens() {
        let long: String = ('a'..='z').chain('0'..='9').collect();
        let q = TrigramQuery::literal(&long);
        assert_eq!(q.terms(), 34);
        let small = q.clone().limited(5);
        assert_eq!(small.terms(), 5);
        if let (TrigramQuery::And(all), TrigramQuery::And(kept)) = (&q, &small) {
            assert!(kept.iter().all(|k| all.contains(k)));
            assert_eq!(kept.first(), all.first());
            assert_eq!(kept.last(), all.last());
        } else {
            panic!("both are conjunctions");
        }
        assert_eq!(q.clone().limited(34), q);
        assert_eq!(q.clone().limited(0), TrigramQuery::All);
        assert_eq!(q.clone().limited(1).terms(), 1);

        let either = TrigramQuery::or(vec![
            TrigramQuery::literal("abcd"),
            TrigramQuery::literal("wxyz"),
        ]);
        assert_eq!(
            either.clone().limited(3),
            TrigramQuery::All,
            "a branch cannot be dropped"
        );
        let both = TrigramQuery::and(vec![either.clone(), TrigramQuery::literal("mnopq")]);
        assert_eq!(both.terms(), 7);
        let cut = both.limited(4);
        assert_eq!(
            cut,
            TrigramQuery::literal("mnopq"),
            "the disjunction is dropped whole when it does not fit"
        );
    }

    #[test]
    fn fts5_add_candidates_remove() {
        let conn = shard();
        let index = Fts5Trigram::new(&conn);
        index.add(1, "fn price_lookup() {}\n").unwrap();
        index.add(2, "struct Quote;\n").unwrap();
        index.add(3, "").unwrap();
        index.add(4, "ab").unwrap();
        let cand = |q: &TrigramQuery| index.candidates(q).unwrap();

        assert_eq!(cand(&TrigramQuery::All), None);
        assert_eq!(cand(&TrigramQuery::literal("ice_look")), Some(vec![1]));
        assert_eq!(cand(&TrigramQuery::literal("PRICE")), Some(vec![1]));
        assert_eq!(cand(&TrigramQuery::literal("absent")), Some(vec![]));
        assert_eq!(
            cand(&TrigramQuery::or(vec![
                TrigramQuery::literal("quote"),
                TrigramQuery::literal("lookup"),
            ])),
            Some(vec![1, 2])
        );
        assert_eq!(
            cand(&TrigramQuery::literal("() {}\n")),
            Some(vec![1]),
            "punctuation, spaces and the line feed are indexed"
        );

        index.remove(1).unwrap();
        assert_eq!(cand(&TrigramQuery::literal("price")), Some(vec![]));
        assert_eq!(cand(&TrigramQuery::literal("Quote")), Some(vec![2]));
        // The id is free again.
        index.add(1, "price again").unwrap();
        assert_eq!(cand(&TrigramQuery::literal("price")), Some(vec![1]));
    }

    #[test]
    fn fts5_agrees_with_the_regex_engine_on_case() {
        let conn = shard();
        let index = Fts5Trigram::new(&conn);
        index.add(1, "die ſtraſſe").unwrap();
        index.add(2, "300 \u{212A}elvin").unwrap();
        index.add(3, "ΟΔΟΣ ὁδός").unwrap();
        index.add(4, "nul\0in the middle").unwrap();
        index.add(5, "İstanbul ıi").unwrap();
        index.add(6, "日本語のテキスト 🙂🙃🙂").unwrap();
        let cand = |s: &str| {
            index
                .candidates(&TrigramQuery::literal(s))
                .unwrap()
                .unwrap()
        };
        assert_eq!(cand("STRASSE"), [1]);
        assert_eq!(cand("kelvin"), [2]);
        assert_eq!(cand("οδοσ"), [3]);
        assert_eq!(cand("δός"), [3]);
        assert_eq!(cand("nul\0in"), [4]);
        assert_eq!(cand("l in"), [4], "NUL is indexed as a space");
        assert_eq!(cand("İst"), [5]);
        assert_eq!(cand("本語の"), [6]);
        assert_eq!(cand("🙂🙃🙂"), [6]);
        // Letters that got their case after the fold table inside SQLite was made.
        // Without the fold in `add` these three are not found.
        index.add(7, "\u{1c80}\u{43e}\u{434}\u{430}").unwrap();
        index.add(8, "\u{1c90}\u{1c91}\u{1c92}\u{1c93}").unwrap();
        index.add(9, "\u{13a0}\u{13a1}\u{13a2}\u{13a3}").unwrap();
        assert_eq!(cand("\u{412}\u{41e}\u{414}\u{410}"), [7], "a rounded ve");
        assert_eq!(cand("\u{10d0}\u{10d1}\u{10d2}\u{10d3}"), [8], "Georgian");
        assert_eq!(cand("\u{ab70}\u{ab71}\u{ab72}\u{ab73}"), [9], "Cherokee");
    }

    /// The trait's rule, on random text over an alphabet chosen to be awkward: every
    /// query that accepts a document gets that document back from FTS5.
    #[test]
    fn fts5_returns_every_document_the_query_accepts() {
        let alphabet: Vec<char> = "abAB_ \n\t\"'()*éÉßſkK\u{212A}σςΣ語🙂\0\u{301}ıİ"
            .chars()
            .collect();
        let mut rng = Rng(0x9E37_79B9_7F4A_7C15);
        let conn = shard();
        let index = Fts5Trigram::new(&conn);
        let mut docs: Vec<String> = Vec::new();
        for id in 0..60 {
            let len = rng.below(40);
            let text: String = (0..len).map(|_| *rng.pick(&alphabet)).collect();
            index.add(id, &text).unwrap();
            docs.push(text);
        }
        let mut accepted = 0;
        for _ in 0..600 {
            // A query cut out of a document, sometimes with the case changed, sometimes
            // not from any document at all.
            let source = &docs[rng.below(docs.len())];
            let chars: Vec<char> = source.chars().collect();
            let piece: String = if chars.len() >= 3 && rng.below(4) > 0 {
                let start = rng.below(chars.len() - 2);
                let len = 3 + rng.below((chars.len() - start - 2).min(6));
                chars[start..start + len].iter().collect()
            } else {
                (0..3 + rng.below(3))
                    .map(|_| *rng.pick(&alphabet))
                    .collect()
            };
            let piece = match rng.below(3) {
                0 => piece.to_uppercase(),
                1 => piece.to_lowercase(),
                _ => piece,
            };
            let query = TrigramQuery::literal(&piece);
            let Some(found) = index.candidates(&query).unwrap() else {
                continue;
            };
            for (id, text) in docs.iter().enumerate() {
                if query.accepts(text) {
                    accepted += 1;
                    assert!(
                        found.contains(&(id as i64)),
                        "document {id} {text:?} is accepted by {piece:?} and FTS5 did not return it"
                    );
                }
            }
        }
        assert!(accepted > 300, "the property was exercised ({accepted})");
    }
}
