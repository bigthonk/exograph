//! Trigrams and the requirement a query puts on them.
//!
//! A trigram is three consecutive characters of a text after folding
//! ([`crate::fold::fold_char`]). A [`TrigramQuery`] says which trigrams a document must
//! hold to be a *candidate*; it never decides a match, every candidate is verified
//! against the text.
//!
//! In an index a trigram is a [`TriKey`]: its three code points packed into a `u64`,
//! 21 bits each. The order of keys is the order of the three-character strings.

use std::collections::BTreeSet;

use crate::fold::{fold_char, fold_str};

/// The most trigrams one query sends to the index. A required trigram may always be
/// left out (the candidates only grow), so longer queries are thinned to this many.
pub const MAX_TERMS: usize = 48;

/// Queries nested deeper than this are not walked: every recursive reading of a
/// [`TrigramQuery`] stops here and gives its weakest answer.
pub const MAX_QUERY_DEPTH: usize = 80;

/// A trigram as an index key: `c0 << 42 | c1 << 21 | c2`.
pub type TriKey = u64;

/// The key of three characters, taken as they are (fold them first).
pub fn tri_key(a: char, b: char, c: char) -> TriKey {
    ((a as u64) << 42) | ((b as u64) << 21) | (c as u64)
}

/// A key as the eight bytes an index files it under: big-endian, so that the order of
/// the byte strings is the order of the keys.
pub fn key_bytes(key: TriKey) -> [u8; 8] {
    key.to_be_bytes()
}

/// The key of a string of exactly three characters; `None` for any other length.
pub fn key_of_str(text: &str) -> Option<TriKey> {
    let mut chars = text.chars();
    let a = chars.next()?;
    let b = chars.next()?;
    let c = chars.next()?;
    match chars.next() {
        None => Some(tri_key(a, b, c)),
        Some(_) => None,
    }
}

/// The three characters of a key, or `None` when it does not hold three characters.
pub fn key_chars(key: TriKey) -> Option<[char; 3]> {
    if key >> 63 != 0 {
        return None;
    }
    let mask = (1u64 << 21) - 1;
    let a = char::from_u32(((key >> 42) & mask) as u32)?;
    let b = char::from_u32(((key >> 21) & mask) as u32)?;
    let c = char::from_u32((key & mask) as u32)?;
    Some([a, b, c])
}

/// The keys of every folded three-character window of `text`, ascending, each once.
/// This is all an index keeps of a document.
pub fn text_keys(text: &str) -> Vec<TriKey> {
    let mut keys: Vec<TriKey> = Vec::new();
    let mut chars = text.chars();
    let mut a = match chars.next() {
        Some(c) => fold_char(c),
        None => return keys,
    };
    let mut b = match chars.next() {
        Some(c) => fold_char(c),
        None => return keys,
    };
    for c in chars {
        let c = fold_char(c);
        keys.push(tri_key(a, b, c));
        a = b;
        b = c;
    }
    keys.sort_unstable();
    keys.dedup();
    keys
}

/// What a document must contain to be a candidate, in terms of folded trigrams. The
/// constructors keep it in one normal form, so equal requirements are equal values.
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

/// The only member of a set, the members in order, or `All` for none.
fn from_set(flat: BTreeSet<TrigramQuery>, and: bool) -> TrigramQuery {
    let mut parts: Vec<TrigramQuery> = Vec::with_capacity(flat.len());
    for part in flat {
        parts.push(part);
    }
    if parts.len() == 1 {
        return match parts.pop() {
            Some(only) => only,
            None => TrigramQuery::All,
        };
    }
    if parts.is_empty() {
        TrigramQuery::All
    } else if and {
        TrigramQuery::And(parts)
    } else {
        TrigramQuery::Or(parts)
    }
}

impl TrigramQuery {
    /// The requirement for a text that contains `literal`, compared case-insensitively:
    /// each of its three-character windows. Shorter than three characters gives `All`.
    pub fn literal(literal: &str) -> TrigramQuery {
        let mut folded: Vec<char> = Vec::new();
        for c in literal.chars() {
            folded.push(fold_char(c));
        }
        let mut parts: Vec<TrigramQuery> = Vec::new();
        let mut i = 0;
        while i + 3 <= folded.len() {
            let mut tri = String::new();
            tri.push(folded[i]);
            tri.push(folded[i + 1]);
            tri.push(folded[i + 2]);
            parts.push(TrigramQuery::Tri(tri));
            i += 1;
        }
        TrigramQuery::and(parts)
    }

    /// All of `parts`.
    pub fn and(parts: Vec<TrigramQuery>) -> TrigramQuery {
        let mut flat: BTreeSet<TrigramQuery> = BTreeSet::new();
        for part in parts {
            match part {
                TrigramQuery::All => {}
                TrigramQuery::And(inner) => {
                    for p in inner {
                        flat.insert(p);
                    }
                }
                other => {
                    flat.insert(other);
                }
            }
        }
        from_set(flat, true)
    }

    /// Any of `parts`. No parts at all gives `All`, the safe answer.
    pub fn or(parts: Vec<TrigramQuery>) -> TrigramQuery {
        let mut flat: BTreeSet<TrigramQuery> = BTreeSet::new();
        for part in parts {
            match part {
                TrigramQuery::All => return TrigramQuery::All,
                TrigramQuery::Or(inner) => {
                    for p in inner {
                        flat.insert(p);
                    }
                }
                other => {
                    flat.insert(other);
                }
            }
        }
        from_set(flat, false)
    }

    pub fn is_all(&self) -> bool {
        matches!(self, TrigramQuery::All)
    }

    /// The number of trigrams in the query, counting repeats in different branches.
    /// A query nested past [`MAX_QUERY_DEPTH`] counts as `usize::MAX`.
    pub fn terms(&self) -> usize {
        self.terms_at(0)
    }

    fn terms_at(&self, depth: usize) -> usize {
        match self {
            TrigramQuery::All => 0,
            TrigramQuery::Tri(_) => 1,
            TrigramQuery::And(parts) | TrigramQuery::Or(parts) => {
                if depth >= MAX_QUERY_DEPTH {
                    return usize::MAX;
                }
                let mut sum: usize = 0;
                for part in parts {
                    sum = sum.saturating_add(part.terms_at(depth + 1));
                }
                sum
            }
        }
    }

    /// True when every trigram is exactly three characters and the nesting is within
    /// [`MAX_QUERY_DEPTH`]. Everything [`TrigramQuery::literal`] and the planner build
    /// is well formed; for such a query an index answers exactly what
    /// [`TrigramQuery::accepts`] says.
    pub fn is_well_formed(&self) -> bool {
        self.well_formed_at(0)
    }

    fn well_formed_at(&self, depth: usize) -> bool {
        match self {
            TrigramQuery::All => true,
            TrigramQuery::Tri(t) => key_of_str(t).is_some(),
            TrigramQuery::And(parts) | TrigramQuery::Or(parts) => {
                if depth >= MAX_QUERY_DEPTH {
                    return false;
                }
                for part in parts {
                    if !part.well_formed_at(depth + 1) {
                        return false;
                    }
                }
                true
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
        let parts = match self {
            TrigramQuery::And(parts) => parts,
            _ => return TrigramQuery::All,
        };
        let mut tris: Vec<TrigramQuery> = Vec::new();
        let mut rest: Vec<TrigramQuery> = Vec::new();
        for part in parts {
            match part {
                TrigramQuery::Tri(t) => tris.push(TrigramQuery::Tri(t)),
                other => rest.push(other),
            }
        }
        let mut kept: Vec<TrigramQuery> = Vec::new();
        let mut budget = max;
        let n = tris.len();
        let take = n.min(budget);
        if take > 0 {
            // `take` trigrams spread over the sorted list, ends included.
            let mut picked: Vec<bool> = vec![false; n];
            let mut count = 0;
            for i in 0..take {
                let at = if take == 1 {
                    0
                } else {
                    (i as u128 * (n - 1) as u128 / (take - 1) as u128) as usize
                };
                if at < n && !picked[at] {
                    picked[at] = true;
                    count += 1;
                }
            }
            budget -= count;
            let mut i = 0;
            for tri in tris {
                if picked[i] {
                    kept.push(tri);
                }
                i += 1;
            }
        }
        rest.sort_by(|a, b| a.terms().cmp(&b.terms()));
        for part in rest {
            let cost = part.terms();
            if cost <= budget {
                budget -= cost;
                kept.push(part);
            }
        }
        TrigramQuery::and(kept)
    }

    /// Whether a text that is already folded ([`fold_str`]) satisfies the query. This is
    /// the definition an index answers: for a well-formed query it returns exactly the
    /// documents this accepts. Past [`MAX_QUERY_DEPTH`] a part counts as satisfied.
    pub fn accepts_folded(&self, folded: &str) -> bool {
        self.accepts_at(folded, 0)
    }

    fn accepts_at(&self, folded: &str, depth: usize) -> bool {
        match self {
            TrigramQuery::All => true,
            TrigramQuery::Tri(t) => folded.contains(t.as_str()),
            TrigramQuery::And(parts) => {
                if depth >= MAX_QUERY_DEPTH {
                    return true;
                }
                for part in parts {
                    if !part.accepts_at(folded, depth + 1) {
                        return false;
                    }
                }
                true
            }
            TrigramQuery::Or(parts) => {
                if depth >= MAX_QUERY_DEPTH {
                    return true;
                }
                for part in parts {
                    if part.accepts_at(folded, depth + 1) {
                        return true;
                    }
                }
                false
            }
        }
    }

    /// [`TrigramQuery::accepts_folded`] for a text as it is in a file.
    pub fn accepts(&self, text: &str) -> bool {
        self.is_all() || self.accepts_folded(&fold_str(text))
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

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
        assert_eq!(
            mixed,
            TrigramQuery::And(vec![tri("ccc"), TrigramQuery::Or(vec![a, b])]),
            "a trigram sorts before a disjunction"
        );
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
    fn keys_pack_three_characters_in_string_order() {
        assert_eq!(key_of_str("abc"), Some(tri_key('a', 'b', 'c')));
        assert_eq!(key_of_str("ab"), None);
        assert_eq!(key_of_str("abcd"), None);
        assert_eq!(key_of_str(""), None);
        let top = char::MAX;
        assert_eq!(key_chars(tri_key(top, top, top)), Some([top, top, top]));
        assert_eq!(key_chars(tri_key('a', '語', '🙂')), Some(['a', '語', '🙂']));
        assert_eq!(key_chars(u64::MAX), None);
        assert_eq!(key_chars(0xD800), None, "a surrogate is not a character");
        let mut rng = Rng(7);
        let alphabet: Vec<char> = "aZ_\n é語🙂\u{10FFFF}\0".chars().collect();
        for _ in 0..2000 {
            let s: String = (0..3).map(|_| *rng.pick(&alphabet)).collect();
            let t: String = (0..3).map(|_| *rng.pick(&alphabet)).collect();
            let (ks, kt) = (key_of_str(&s).unwrap(), key_of_str(&t).unwrap());
            assert_eq!(s.cmp(&t), ks.cmp(&kt), "{s:?} {t:?}");
        }
    }

    #[test]
    fn text_keys_are_the_windows_a_literal_asks_for() {
        assert!(text_keys("").is_empty());
        assert!(text_keys("ab").is_empty());
        assert_eq!(text_keys("ABC"), [key_of_str("abc").unwrap()]);
        assert_eq!(text_keys("aaaaa").len(), 1);
        let keys = text_keys("Ice_");
        assert_eq!(
            keys,
            [key_of_str("ce_").unwrap(), key_of_str("ice").unwrap()]
        );
        // A document holds a query's trigram exactly when its keys hold the key.
        let mut rng = Rng(99);
        let alphabet: Vec<char> = "abAB \n\0éÉſsK\u{212A}σς語".chars().collect();
        for _ in 0..500 {
            let text: String = (0..rng.below(20)).map(|_| *rng.pick(&alphabet)).collect();
            let probe: String = (0..3).map(|_| fold_char(*rng.pick(&alphabet))).collect();
            let held = text_keys(&text).contains(&key_of_str(&probe).unwrap());
            assert_eq!(held, tri(&probe).accepts(&text), "{text:?} {probe:?}");
        }
    }

    #[test]
    fn deep_queries_are_read_with_a_bound() {
        let mut q = tri("abc");
        for i in 0..(MAX_QUERY_DEPTH * 3) {
            // Built by hand: the constructors would flatten nothing here anyway.
            q = if i % 2 == 0 {
                TrigramQuery::Or(vec![q, tri("xyz")])
            } else {
                TrigramQuery::And(vec![q, tri("xyz")])
            };
        }
        assert!(!q.is_well_formed());
        assert_eq!(q.terms(), usize::MAX);
        assert!(q.clone().limited(MAX_TERMS).terms() <= 1, "only what is in reach");
        assert_eq!(
            TrigramQuery::Or(vec![q.clone(), tri("xyz")]).limited(MAX_TERMS),
            TrigramQuery::All
        );
        let _ = q.accepts("abc");
        assert!(!tri("ab").is_well_formed());
        assert!(TrigramQuery::literal("abcdef").is_well_formed());
    }
}
