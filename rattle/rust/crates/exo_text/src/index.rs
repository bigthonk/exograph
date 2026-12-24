//! The trigram index: which documents may contain what a query asks for.
//!
//! This is one user of the sorted run ([`crate::run`], [`crate::store`]). A document is
//! posted under the key of each of its folded trigrams
//! ([`crate::trigram::text_keys`], filed as [`crate::trigram::key_bytes`]); a
//! [`TrigramQuery`] is answered by intersecting and uniting postings lists. Nothing of
//! the text is kept, so every candidate still has to be verified ([`crate::verify`]).
//!
//! Documents are named by an id the caller chooses. For code it is the id of a file
//! *content*, so that identical files are indexed once.
//!
//! The two properties the design rests on are functions here, so that tests (and later
//! proofs) can state them: [`index_equals_scan`] and [`history_merges_to_canonical`].

use std::collections::BTreeMap;
use std::path::Path;

use crate::fold::FOLD_VERSION;
use crate::run::{self, RunBuilder, RunData, intersect, union};
use crate::store::{FileSource, MemSource, RunDir, Source, Stack, StoreError, mem_stack};
use crate::trigram::{MAX_QUERY_DEPTH, TrigramQuery, key_bytes, key_of_str, text_keys};

/// The `kind` of a trigram run: `TR` and the version of the fold. A run written under
/// another fold is refused, since its keys would not be the keys queries ask for.
pub const TRIGRAM_KIND: u32 = 0x5452_0000 | FOLD_VERSION;

/// Why the index could not be written or asked.
#[derive(Debug)]
pub enum IndexError {
    /// The content of this document is not UTF-8. Such a content is not text and is
    /// not indexed (the reference skips it the same way).
    NotUtf8(u64),
    Store(StoreError),
}

impl From<StoreError> for IndexError {
    fn from(error: StoreError) -> IndexError {
        IndexError::Store(error)
    }
}

impl From<run::RunError> for IndexError {
    fn from(error: run::RunError) -> IndexError {
        IndexError::Store(StoreError::Run(error))
    }
}

/// One batch of changes to the index: documents added, replaced and removed. The run
/// it gives depends only on the final state of each document, not on the order of
/// the calls.
#[derive(Clone, Debug)]
pub struct Batch {
    builder: RunBuilder,
}

impl Default for Batch {
    fn default() -> Batch {
        Batch::new()
    }
}

impl Batch {
    pub fn new() -> Batch {
        Batch {
            builder: RunBuilder::new(TRIGRAM_KIND),
        }
    }

    pub fn is_empty(&self) -> bool {
        self.builder.is_empty()
    }

    /// Adds document `doc` with this content, in place of whatever the index holds
    /// under that id. On an error nothing changes.
    pub fn add(&mut self, doc: u64, content: &[u8]) -> Result<(), IndexError> {
        let text = match std::str::from_utf8(content) {
            Ok(text) => text,
            Err(_) => return Err(IndexError::NotUtf8(doc)),
        };
        self.builder.put(doc);
        for key in text_keys(text) {
            self.builder.post(&key_bytes(key), doc);
        }
        Ok(())
    }

    /// Removes document `doc` by id alone; the index does not need its text back.
    /// Removing a document that is not there is allowed.
    pub fn remove(&mut self, doc: u64) {
        self.builder.remove(doc);
    }

    /// The batch as a run.
    pub fn data(&self) -> RunData {
        self.builder.data()
    }

    /// The batch as the bytes of a run file.
    pub fn encode(&self) -> Result<Vec<u8>, IndexError> {
        Ok(self.builder.encode()?)
    }
}

/// What part of a query evaluates to.
enum Found {
    /// The part cannot narrow anything.
    Everything,
    /// Exactly these documents, ascending.
    Ids(Vec<u64>),
}

/// An open trigram index: a stack of runs, oldest first.
#[derive(Debug)]
pub struct TrigramIndex<S: Source> {
    stack: Stack<S>,
}

impl TrigramIndex<MemSource> {
    /// An index over run files held in memory, oldest first.
    pub fn from_files(files: &[Vec<u8>]) -> Result<TrigramIndex<MemSource>, IndexError> {
        Ok(TrigramIndex {
            stack: mem_stack(files, TRIGRAM_KIND)?,
        })
    }
}

impl<S: Source> TrigramIndex<S> {
    /// An index over an open stack of trigram runs.
    pub fn new(stack: Stack<S>) -> TrigramIndex<S> {
        TrigramIndex { stack }
    }

    /// Every document of the index, ascending.
    pub fn docs(&self) -> &[u64] {
        self.stack.ids()
    }

    /// The candidate ids in ascending order, or `None` when the query is
    /// [`TrigramQuery::All`] and every document is a candidate.
    ///
    /// For a well-formed query ([`TrigramQuery::is_well_formed`]) the result is exactly
    /// the documents whose text [`TrigramQuery::accepts`]. A trigram that is not three
    /// characters, or a part nested past [`MAX_QUERY_DEPTH`], cannot be looked up and
    /// counts as satisfied by every document.
    pub fn candidates(&mut self, query: &TrigramQuery) -> Result<Option<Vec<u64>>, IndexError> {
        if query.is_all() {
            return Ok(None);
        }
        match self.eval(query, 0)? {
            Found::Everything => Ok(Some(self.stack.ids().to_vec())),
            Found::Ids(ids) => Ok(Some(ids)),
        }
    }

    fn eval(&mut self, query: &TrigramQuery, depth: usize) -> Result<Found, IndexError> {
        match query {
            TrigramQuery::All => Ok(Found::Everything),
            TrigramQuery::Tri(text) => match key_of_str(text) {
                Some(key) => Ok(Found::Ids(self.stack.lookup(&key_bytes(key))?)),
                None => Ok(Found::Everything),
            },
            TrigramQuery::And(parts) => {
                if depth >= MAX_QUERY_DEPTH {
                    return Ok(Found::Everything);
                }
                let mut result = Found::Everything;
                for part in parts {
                    let found = self.eval(part, depth + 1)?;
                    result = match (result, found) {
                        (Found::Everything, other) => other,
                        (known, Found::Everything) => known,
                        (Found::Ids(a), Found::Ids(b)) => Found::Ids(intersect(&a, &b)),
                    };
                    if let Found::Ids(ids) = &result
                        && ids.is_empty()
                    {
                        // No further list can bring a document back.
                        break;
                    }
                }
                Ok(result)
            }
            TrigramQuery::Or(parts) => {
                if depth >= MAX_QUERY_DEPTH {
                    return Ok(Found::Everything);
                }
                let mut all: Vec<u64> = Vec::new();
                for part in parts {
                    match self.eval(part, depth + 1)? {
                        Found::Everything => return Ok(Found::Everything),
                        Found::Ids(ids) => all = union(&all, &ids),
                    }
                }
                Ok(Found::Ids(all))
            }
        }
    }

    /// The whole index as one run file with no tombstones: the canonical file of the
    /// documents the index holds.
    pub fn merged(&mut self) -> Result<Vec<u8>, IndexError> {
        Ok(run::encode_run(&self.stack.merged()?)?)
    }
}

/// A trigram index in a directory ([`RunDir`]).
#[derive(Clone, Debug)]
pub struct TrigramDir {
    runs: RunDir,
}

impl TrigramDir {
    /// Opens the index in `dir`, which must exist; an empty directory is an empty
    /// index.
    pub fn open(dir: &Path) -> Result<TrigramDir, IndexError> {
        Ok(TrigramDir {
            runs: RunDir::open(dir, TRIGRAM_KIND)?,
        })
    }

    /// The number of run files that make up the index now.
    pub fn run_count(&self) -> u64 {
        self.runs.run_count()
    }

    /// Writes a batch as a new run. An empty batch writes nothing.
    pub fn commit(&mut self, batch: &Batch) -> Result<(), IndexError> {
        if batch.is_empty() {
            return Ok(());
        }
        Ok(self.runs.push(&batch.data())?)
    }

    /// Folds all runs into one.
    pub fn merge(&mut self) -> Result<(), IndexError> {
        Ok(self.runs.merge()?)
    }

    /// The index as it is now, opened for queries.
    pub fn index(&self) -> Result<TrigramIndex<FileSource>, IndexError> {
        Ok(TrigramIndex::new(self.runs.stack()?))
    }
}

/// One change to a document set.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Change<'a> {
    /// The document with this id now has this content.
    Add(u64, &'a [u8]),
    /// The document with this id is gone.
    Remove(u64),
}

/// The document set that a list of documents stands for: by id, a later entry in
/// place of an earlier one.
fn document_set<'a>(docs: &[(u64, &'a [u8])]) -> Result<BTreeMap<u64, &'a str>, IndexError> {
    let mut set: BTreeMap<u64, &str> = BTreeMap::new();
    for (doc, content) in docs {
        match std::str::from_utf8(content) {
            Ok(text) => {
                set.insert(*doc, text);
            }
            Err(_) => return Err(IndexError::NotUtf8(*doc)),
        }
    }
    Ok(set)
}

/// The specification of a query: every document read and asked
/// [`TrigramQuery::accepts`]. `None` for [`TrigramQuery::All`], as the index answers.
pub fn scan(docs: &[(u64, &[u8])], query: &TrigramQuery) -> Result<Option<Vec<u64>>, IndexError> {
    let set = document_set(docs)?;
    if query.is_all() {
        return Ok(None);
    }
    let mut found: Vec<u64> = Vec::new();
    for (doc, text) in &set {
        if query.accepts(text) {
            found.push(*doc);
        }
    }
    Ok(Some(found))
}

/// The one index file of a document set: all of it in a single run. It is a function
/// of the set; the order of `docs` does not matter (but for an id given twice, where
/// the later content counts).
pub fn canonical_index(docs: &[(u64, &[u8])]) -> Result<Vec<u8>, IndexError> {
    let mut batch = Batch::new();
    for (doc, content) in docs {
        batch.add(*doc, content)?;
    }
    batch.encode()
}

/// **Property 1.** The index of `docs` answers `query` as a scan of the documents
/// does: exactly so for a well-formed query, and with no document missing for any
/// other. True for every input; an `Err` only for a content that is not UTF-8.
pub fn index_equals_scan(docs: &[(u64, &[u8])], query: &TrigramQuery) -> Result<bool, IndexError> {
    let mut index = TrigramIndex::from_files(&[canonical_index(docs)?])?;
    let found = index.candidates(query)?;
    let wanted = scan(docs, query)?;
    match (found, wanted) {
        (None, None) => Ok(true),
        (Some(found), Some(wanted)) => {
            if query.is_well_formed() {
                Ok(found == wanted)
            } else {
                Ok(run::is_subset(&wanted, &found))
            }
        }
        _ => Ok(false),
    }
}

/// The documents left after `batches` are applied in order, ascending by id.
pub fn final_documents<'a>(batches: &[Vec<Change<'a>>]) -> Vec<(u64, &'a [u8])> {
    let mut set: BTreeMap<u64, &[u8]> = BTreeMap::new();
    for batch in batches {
        for change in batch {
            match change {
                Change::Add(doc, content) => {
                    set.insert(*doc, *content);
                }
                Change::Remove(doc) => {
                    set.remove(doc);
                }
            }
        }
    }
    let mut docs: Vec<(u64, &[u8])> = Vec::with_capacity(set.len());
    for (doc, content) in set {
        docs.push((doc, content));
    }
    docs
}

/// The run files that `batches` give, one per batch, oldest first.
pub fn history_runs(batches: &[Vec<Change<'_>>]) -> Result<Vec<Vec<u8>>, IndexError> {
    let mut files: Vec<Vec<u8>> = Vec::with_capacity(batches.len());
    for changes in batches {
        let mut batch = Batch::new();
        for change in changes {
            match change {
                Change::Add(doc, content) => batch.add(*doc, content)?,
                Change::Remove(doc) => batch.remove(*doc),
            }
        }
        files.push(batch.encode()?);
    }
    Ok(files)
}

/// **Property 2.** The index is a function of the document set: however the documents
/// came to be there (in any order, over any number of batches, with replacements and
/// removals on the way), the merged index is byte for byte [`canonical_index`] of the
/// documents that are left. True for every input; an `Err` only for a content that is
/// not UTF-8.
pub fn history_merges_to_canonical(batches: &[Vec<Change<'_>>]) -> Result<bool, IndexError> {
    let mut index = TrigramIndex::from_files(&history_runs(batches)?)?;
    let merged = index.merged()?;
    Ok(merged == canonical_index(&final_documents(batches))?)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::plan::{Pattern, SearchMode, plan, regex_query};
    use crate::run::tests::resum;
    use crate::store::tests::temp_dir;
    use crate::trigram::tests::{Rng, tri};
    use crate::verify::tests::Words;
    use crate::verify::{Texts, verify};

    fn index_of(docs: &[(u64, &str)]) -> TrigramIndex<MemSource> {
        let pairs: Vec<(u64, &[u8])> = docs.iter().map(|(d, t)| (*d, t.as_bytes())).collect();
        TrigramIndex::from_files(&[canonical_index(&pairs).unwrap()]).unwrap()
    }

    fn lit(s: &str) -> TrigramQuery {
        TrigramQuery::literal(s)
    }

    /// The reference's `fts5_add_candidates_remove`, on this index.
    #[test]
    fn add_candidates_remove() {
        let mut batch = Batch::new();
        batch.add(1, b"fn price_lookup() {}\n").unwrap();
        batch.add(2, b"struct Quote;\n").unwrap();
        batch.add(3, b"").unwrap();
        batch.add(4, b"ab").unwrap();
        let first = batch.encode().unwrap();
        let mut index = TrigramIndex::from_files(std::slice::from_ref(&first)).unwrap();
        assert_eq!(index.docs(), [1, 2, 3, 4]);
        let mut cand = |q: &TrigramQuery| index.candidates(q).unwrap();

        assert_eq!(cand(&TrigramQuery::All), None);
        assert_eq!(cand(&lit("ice_look")), Some(vec![1]));
        assert_eq!(cand(&lit("PRICE")), Some(vec![1]));
        assert_eq!(cand(&lit("absent")), Some(vec![]));
        assert_eq!(
            cand(&TrigramQuery::or(vec![lit("quote"), lit("lookup")])),
            Some(vec![1, 2])
        );
        assert_eq!(
            cand(&lit("() {}\n")),
            Some(vec![1]),
            "punctuation, spaces and the line feed are indexed"
        );

        let mut second = Batch::new();
        second.remove(1);
        let second = second.encode().unwrap();
        let mut index = TrigramIndex::from_files(&[first.clone(), second.clone()]).unwrap();
        assert_eq!(index.docs(), [2, 3, 4]);
        assert_eq!(index.candidates(&lit("price")).unwrap(), Some(vec![]));
        assert_eq!(index.candidates(&lit("Quote")).unwrap(), Some(vec![2]));
        // The id is free again.
        let mut third = Batch::new();
        third.add(1, b"price again").unwrap();
        let third = third.encode().unwrap();
        let mut index = TrigramIndex::from_files(&[first, second, third]).unwrap();
        assert_eq!(index.candidates(&lit("price")).unwrap(), Some(vec![1]));
        assert_eq!(index.candidates(&lit("lookup")).unwrap(), Some(vec![]));
    }

    /// The reference's `fts5_agrees_with_the_regex_engine_on_case`.
    #[test]
    fn the_index_is_folded_as_queries_are() {
        let mut index = index_of(&[
            (1, "die ſtraſſe"),
            (2, "300 \u{212A}elvin"),
            (3, "ΟΔΟΣ ὁδός"),
            (4, "nul\0in the middle"),
            (5, "İstanbul ıi"),
            (6, "日本語のテキスト 🙂🙃🙂"),
            (7, "\u{1c80}\u{43e}\u{434}\u{430}"),
            (8, "\u{1c90}\u{1c91}\u{1c92}\u{1c93}"),
            (9, "\u{13a0}\u{13a1}\u{13a2}\u{13a3}"),
        ]);
        let mut cand = |s: &str| index.candidates(&lit(s)).unwrap().unwrap();
        assert_eq!(cand("STRASSE"), [1]);
        assert_eq!(cand("kelvin"), [2]);
        assert_eq!(cand("οδοσ"), [3]);
        assert_eq!(cand("δός"), [3]);
        assert_eq!(cand("nul\0in"), [4]);
        assert_eq!(cand("l in"), [4], "NUL is indexed as a space");
        assert_eq!(cand("İst"), [5]);
        assert_eq!(cand("本語の"), [6]);
        assert_eq!(cand("🙂🙃🙂"), [6]);
        assert_eq!(cand("\u{412}\u{41e}\u{414}\u{410}"), [7], "a rounded ve");
        assert_eq!(cand("\u{10d0}\u{10d1}\u{10d2}\u{10d3}"), [8], "Georgian");
        assert_eq!(cand("\u{ab70}\u{ab71}\u{ab72}\u{ab73}"), [9], "Cherokee");
    }

    #[test]
    fn content_that_is_not_text_is_refused_and_changes_nothing() {
        let mut batch = Batch::new();
        batch.add(1, b"price").unwrap();
        assert!(matches!(
            batch.add(1, b"caf\xe9"),
            Err(IndexError::NotUtf8(1))
        ));
        assert!(matches!(
            batch.add(2, b"\xff\xfe"),
            Err(IndexError::NotUtf8(2))
        ));
        let mut clean = Batch::new();
        clean.add(1, b"price").unwrap();
        assert_eq!(batch.encode().unwrap(), clean.encode().unwrap());
        assert!(matches!(
            scan(&[(3, b"\x80")], &lit("abc")),
            Err(IndexError::NotUtf8(3))
        ));
        assert!(index_equals_scan(&[(3, b"\x80")], &lit("abc")).is_err());
        assert!(history_merges_to_canonical(&[vec![Change::Add(4, b"\xc0")]]).is_err());
    }

    const ALPHABET: &str = "abAB_ \n\t\"'()*éÉßſkK\u{212A}σςΣ語🙂\0\u{301}ıİ";

    fn random_text(rng: &mut Rng, alphabet: &[char], max: usize) -> String {
        (0..rng.below(max)).map(|_| *rng.pick(alphabet)).collect()
    }

    /// A query cut out of a document, sometimes with the case changed, sometimes not
    /// from any document at all.
    fn random_piece(rng: &mut Rng, alphabet: &[char], docs: &[String]) -> String {
        let source = &docs[rng.below(docs.len())];
        let chars: Vec<char> = source.chars().collect();
        let piece: String = if chars.len() >= 3 && rng.below(4) > 0 {
            let start = rng.below(chars.len() - 2);
            let len = 3 + rng.below((chars.len() - start - 2).min(6));
            chars[start..start + len].iter().collect()
        } else {
            (0..3 + rng.below(3)).map(|_| *rng.pick(alphabet)).collect()
        };
        match rng.below(3) {
            0 => piece.to_uppercase(),
            1 => piece.to_lowercase(),
            _ => piece,
        }
    }

    fn random_query(
        rng: &mut Rng,
        alphabet: &[char],
        docs: &[String],
        depth: usize,
    ) -> TrigramQuery {
        match rng.below(if depth >= 3 { 2 } else { 6 }) {
            0 | 1 => lit(&random_piece(rng, alphabet, docs)),
            2 | 3 => TrigramQuery::and(
                (0..1 + rng.below(3))
                    .map(|_| random_query(rng, alphabet, docs, depth + 1))
                    .collect(),
            ),
            4 => TrigramQuery::or(
                (0..1 + rng.below(3))
                    .map(|_| random_query(rng, alphabet, docs, depth + 1))
                    .collect(),
            ),
            _ => {
                let piece = random_piece(rng, alphabet, docs);
                plan(&Pattern {
                    query: format!("{piece} {}", random_piece(rng, alphabet, docs)),
                    mode: SearchMode::Words,
                    case_sensitive: false,
                })
            }
        }
    }

    /// Property 1 on random text over an alphabet chosen to be awkward, with literal,
    /// AND, OR and nested queries.
    #[test]
    fn queries_equal_a_brute_force_scan() {
        let alphabet: Vec<char> = ALPHABET.chars().collect();
        let mut rng = Rng(0x9E37_79B9_7F4A_7C15);
        let (mut accepted, mut selective) = (0, 0);
        for _ in 0..40 {
            let docs: Vec<String> = (0..1 + rng.below(40))
                .map(|_| random_text(&mut rng, &alphabet, 40))
                .collect();
            let pairs: Vec<(u64, &[u8])> = docs
                .iter()
                .enumerate()
                .map(|(i, t)| (i as u64 * 3 + 1, t.as_bytes()))
                .collect();
            let mut index = TrigramIndex::from_files(&[canonical_index(&pairs).unwrap()]).unwrap();
            for _ in 0..60 {
                let query = random_query(&mut rng, &alphabet, &docs, 0);
                assert!(query.is_well_formed());
                assert!(index_equals_scan(&pairs, &query).unwrap(), "{query:?}");
                let found = index.candidates(&query).unwrap();
                assert_eq!(found, scan(&pairs, &query).unwrap(), "{query:?}");
                if let Some(found) = found {
                    accepted += found.len();
                    selective += usize::from(found.len() < docs.len());
                }
            }
        }
        assert!(accepted > 1000, "the property was exercised ({accepted})");
        assert!(selective > 1000, "{selective}");
    }

    #[test]
    fn queries_the_index_cannot_look_up_only_widen() {
        let docs: [(u64, &[u8]); 3] = [(1, b"abcd"), (2, b"xyz"), (3, b"")];
        let mut index = TrigramIndex::from_files(&[canonical_index(&docs).unwrap()]).unwrap();
        let mut cand = |q: &TrigramQuery| index.candidates(q).unwrap().unwrap();
        let odd = [
            tri("ab"),
            tri("abcd"),
            tri(""),
            TrigramQuery::And(vec![]),
            TrigramQuery::Or(vec![TrigramQuery::All, tri("xyz")]),
            TrigramQuery::And(vec![TrigramQuery::All, tri("ab")]),
        ];
        for q in &odd {
            assert_eq!(cand(q), [1, 2, 3], "{q:?}");
            assert!(index_equals_scan(&docs, q).unwrap(), "{q:?}");
        }
        assert_eq!(cand(&TrigramQuery::Or(vec![])), [0u64; 0]);
        assert_eq!(
            cand(&TrigramQuery::And(vec![tri("ab"), tri("xyz")])),
            [2],
            "the part that can be looked up still narrows"
        );
        assert_eq!(
            cand(&tri("ABC")),
            [0u64; 0],
            "an unfolded trigram is in no text"
        );
        assert!(index_equals_scan(&docs, &tri("ABC")).unwrap());
        // Nested past the limit, by hand.
        let mut deep = tri("abc");
        for _ in 0..(MAX_QUERY_DEPTH * 2) {
            deep = TrigramQuery::And(vec![TrigramQuery::Or(vec![deep])]);
        }
        assert_eq!(cand(&deep), [1, 2, 3]);
        assert!(index_equals_scan(&docs, &deep).unwrap());
    }

    /// Property 2: random histories of adds, replacements and removals over several
    /// batches, in shuffled order. Also: the unmerged stack answers as the merged
    /// index and as a scan of the final documents.
    #[test]
    fn the_merged_index_is_a_function_of_the_document_set() {
        let alphabet: Vec<char> = "abcAB \n_é語".chars().collect();
        let mut rng = Rng(0xC0FF_EE00_1234_5678);
        let mut checked = 0;
        for _ in 0..150 {
            let texts: Vec<String> = (0..30)
                .map(|_| random_text(&mut rng, &alphabet, 25))
                .collect();
            let mut batches: Vec<Vec<Change>> = Vec::new();
            for _ in 0..rng.below(6) {
                let mut batch = Vec::new();
                for _ in 0..rng.below(8) {
                    let doc = rng.below(12) as u64;
                    if rng.below(4) == 0 {
                        batch.push(Change::Remove(doc));
                    } else {
                        batch.push(Change::Add(doc, texts[rng.below(texts.len())].as_bytes()));
                    }
                }
                batches.push(batch);
            }
            assert!(history_merges_to_canonical(&batches).unwrap());

            let docs = final_documents(&batches);
            let canonical = canonical_index(&docs).unwrap();
            // Any insertion order of the same documents gives the same bytes.
            let mut shuffled = docs.clone();
            for i in (1..shuffled.len()).rev() {
                shuffled.swap(i, rng.below(i + 1));
            }
            assert_eq!(canonical_index(&shuffled).unwrap(), canonical);
            // One document per batch, in the shuffled order, merges to the same bytes.
            let one_by_one: Vec<Vec<Change>> = shuffled
                .iter()
                .map(|(d, t)| vec![Change::Add(*d, t)])
                .collect();
            let mut spread = TrigramIndex::from_files(&history_runs(&one_by_one).unwrap()).unwrap();
            if !docs.is_empty() {
                assert_eq!(spread.merged().unwrap(), canonical);
            }

            let mut stack = TrigramIndex::from_files(&history_runs(&batches).unwrap()).unwrap();
            let ids: Vec<u64> = docs.iter().map(|(d, _)| *d).collect();
            assert_eq!(stack.docs(), ids);
            for _ in 0..20 {
                let query = random_query(&mut rng, &alphabet, &texts, 0);
                assert_eq!(
                    stack.candidates(&query).unwrap(),
                    scan(&docs, &query).unwrap(),
                    "{query:?} over {batches:?}"
                );
                checked += 1;
            }
        }
        assert!(checked > 2000);
        assert!(history_merges_to_canonical(&[]).unwrap());
        assert_eq!(
            canonical_index(&[]).unwrap().len(),
            run::HEADER_LEN,
            "an empty index is a header"
        );
    }

    #[test]
    fn a_run_of_another_kind_or_fold_is_refused() {
        let mut other = RunBuilder::new(TRIGRAM_KIND + 1);
        other.post(&key_bytes(key_of_str("abc").unwrap()), 1);
        assert!(matches!(
            TrigramIndex::from_files(&[other.encode().unwrap()]),
            Err(IndexError::Store(StoreError::Run(
                run::RunError::KindMismatch
            )))
        ));
    }

    /// Damage anywhere in an index file, with and without repaired checksums: a query
    /// gives an error or an answer made of the file's own documents, never a panic.
    #[test]
    fn damaged_index_files_give_errors_not_panics() {
        let alphabet: Vec<char> = "abc \n".chars().collect();
        let mut rng = Rng(0xBAD_F11E);
        let texts: Vec<String> = (0..30)
            .map(|_| random_text(&mut rng, &alphabet, 30))
            .collect();
        let pairs: Vec<(u64, &[u8])> = texts
            .iter()
            .enumerate()
            .map(|(i, t)| (i as u64, t.as_bytes()))
            .collect();
        let good = canonical_index(&pairs).unwrap();
        let queries: Vec<TrigramQuery> = (0..12)
            .map(|_| random_query(&mut rng, &alphabet, &texts, 0))
            .collect();
        let (mut errors, mut answers) = (0, 0);
        for round in 0..4000 {
            let mut bad = good.clone();
            match rng.below(5) {
                0 => bad.truncate(rng.below(bad.len())),
                1 => bad.extend_from_slice(&[0; 3]),
                _ => {
                    for _ in 0..1 + rng.below(3) {
                        let at = rng.below(bad.len());
                        bad[at] = rng.next() as u8;
                    }
                }
            }
            if round % 2 == 0 && bad.len() >= run::HEADER_LEN {
                resum(&mut bad);
            }
            let mut index = match TrigramIndex::from_files(&[bad]) {
                Ok(index) => index,
                Err(_) => {
                    errors += 1;
                    continue;
                }
            };
            let docs = index.docs().to_vec();
            for query in &queries {
                match index.candidates(query) {
                    Ok(Some(found)) => {
                        answers += 1;
                        assert!(run::is_subset(&found, &docs));
                    }
                    Ok(None) => {}
                    Err(_) => errors += 1,
                }
            }
            let _ = index.merged();
        }
        assert!(errors > 1000, "{errors}");
        assert!(answers > 1000, "{answers}");
    }

    struct Shelf<'a>(&'a [(u64, &'a str)]);

    impl Texts for Shelf<'_> {
        fn text(&mut self, doc: u64) -> Option<String> {
            for (id, text) in self.0 {
                if *id == doc {
                    return Some(text.to_string());
                }
            }
            None
        }
    }

    /// The whole path in a directory on disk: plan, candidates, verification; batches,
    /// a replacement, a removal, a merge, and the same answers before and after.
    #[test]
    fn search_end_to_end_on_disk() {
        let dir = temp_dir("trigram");
        let mut store = TrigramDir::open(&dir).unwrap();
        assert_eq!(store.run_count(), 0);
        assert_eq!(store.index().unwrap().docs(), [0u64; 0]);
        store.commit(&Batch::new()).unwrap();
        assert_eq!(store.run_count(), 0, "an empty batch writes nothing");

        let v1: [(u64, &str); 4] = [
            (10, "fn price_lookup(q: Quote) {}\n"),
            (11, "struct Quote;\nimpl Quote {}\n"),
            (12, "no match here\n"),
            (13, "PRICE and quote\nprice\n"),
        ];
        let mut batch = Batch::new();
        for (doc, text) in v1 {
            batch.add(doc, text.as_bytes()).unwrap();
        }
        store.commit(&batch).unwrap();
        // Document 12 gets new content, 13 goes away, 14 is new.
        let mut batch = Batch::new();
        batch.add(12, b"a price for a quote\n").unwrap();
        batch.remove(13);
        batch.add(14, b"quote\n").unwrap();
        store.commit(&batch).unwrap();
        assert_eq!(store.run_count(), 2);
        let now: [(u64, &str); 4] = [v1[0], v1[1], (12, "a price for a quote\n"), (14, "quote\n")];
        let pairs: Vec<(u64, &[u8])> = now.iter().map(|(d, t)| (*d, t.as_bytes())).collect();

        let search = |store: &TrigramDir, pattern: &Pattern, words: &[&str]| -> Vec<u64> {
            let mut index = store.index().unwrap();
            let query = plan(pattern);
            let candidates = index.candidates(&query).unwrap();
            assert_eq!(candidates, scan(&pairs, &query).unwrap());
            let candidates = candidates.unwrap_or_else(|| index.docs().to_vec());
            let matcher = Words::new(words, pattern.case_sensitive);
            verify(&candidates, &mut Shelf(&now), &matcher)
                .iter()
                .map(|(doc, _)| *doc)
                .collect()
        };
        let pattern = |query: &str, mode| Pattern {
            query: query.to_string(),
            mode,
            case_sensitive: false,
        };
        let check = |store: &TrigramDir| {
            assert_eq!(
                search(store, &pattern("price", SearchMode::Literal), &["price"]),
                [10, 12]
            );
            assert_eq!(
                search(
                    store,
                    &pattern("quote PRICE", SearchMode::Words),
                    &["quote", "PRICE"]
                ),
                [10, 12]
            );
            assert_eq!(
                search(store, &pattern("q:", SearchMode::Literal), &["q:"]),
                [10],
                "too short for the index: every document is read"
            );
            assert_eq!(
                search(
                    store,
                    &pattern("no match", SearchMode::Literal),
                    &["no match"]
                ),
                [0u64; 0],
                "the old content of document 12 is gone"
            );
            let mut index = store.index().unwrap();
            assert_eq!(
                index
                    .candidates(&regex_query("(struct|impl) Quote"))
                    .unwrap(),
                Some(vec![11])
            );
        };
        check(&store);
        store.merge().unwrap();
        assert_eq!(store.run_count(), 1);
        check(&store);
        let reopened = TrigramDir::open(&dir).unwrap();
        check(&reopened);
        assert_eq!(
            reopened.index().unwrap().merged().unwrap(),
            canonical_index(&pairs).unwrap(),
            "the file on disk is the canonical index of the documents"
        );
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
