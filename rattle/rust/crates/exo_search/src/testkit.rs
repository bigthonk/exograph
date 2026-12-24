//! What the tests share: a generator, contents held in memory, and a commit made of
//! them.

use std::collections::BTreeMap;

use exo_code::{BlobSource, Inputs, Listed, NoCache, Options, update};
use exo_git::{Kind, Oid, hash_object};
use exo_text::plan::{Pattern, SearchMode};
use exo_text::store::MemSource;

use crate::index::{CodeIndex, memory_index};

/// A small deterministic generator (xorshift64*), the reference's.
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

pub(crate) fn pattern(query: &str, mode: SearchMode, case_sensitive: bool) -> Pattern {
    Pattern {
        query: query.to_string(),
        mode,
        case_sensitive,
    }
}

/// File contents by id, counting the reads.
#[derive(Default)]
pub(crate) struct MemBlobs {
    pub blobs: BTreeMap<Oid, Vec<u8>>,
    pub reads: u64,
}

impl BlobSource for MemBlobs {
    fn size(&mut self, oid: &Oid) -> Result<u64, String> {
        match self.blobs.get(oid) {
            Some(bytes) => Ok(bytes.len() as u64),
            None => Err(format!("no object {oid}")),
        }
    }

    fn read(&mut self, oid: &Oid) -> Result<Vec<u8>, String> {
        self.reads += 1;
        match self.blobs.get(oid) {
            Some(bytes) => Ok(bytes.clone()),
            None => Err(format!("no object {oid}")),
        }
    }
}

/// A commit made of `files` (path to content): the contents, and `exo_code`'s inputs.
pub(crate) fn commit_of(
    files: &BTreeMap<String, Vec<u8>>,
    max_text_bytes: u64,
) -> (MemBlobs, Inputs) {
    let mut blobs = MemBlobs::default();
    let mut listed: Vec<Listed> = Vec::new();
    for (path, bytes) in files {
        let oid = hash_object(Kind::Blob, bytes);
        blobs.blobs.insert(oid, bytes.clone());
        listed.push(Listed {
            path: path.clone(),
            oid,
        });
    }
    let indexed = update(
        Inputs::default(),
        &listed,
        &mut blobs,
        &mut NoCache,
        &Options { max_text_bytes },
    );
    assert!(indexed.run.errors.is_empty());
    (blobs, indexed.inputs)
}

pub(crate) const REPO: &str = "example.test/acme/shop";

/// The commit opened for search, with its graph and a trigram index in memory.
pub(crate) fn opened(files: &BTreeMap<String, Vec<u8>>) -> (MemBlobs, CodeIndex<MemSource>) {
    opened_with(files, exo_code::DEFAULT_MAX_TEXT_BYTES)
}

pub(crate) fn opened_with(
    files: &BTreeMap<String, Vec<u8>>,
    max_text_bytes: u64,
) -> (MemBlobs, CodeIndex<MemSource>) {
    let (mut blobs, inputs) = commit_of(files, max_text_bytes);
    let (text, stats) = memory_index(&inputs, &mut blobs).unwrap();
    assert!(stats.failed.is_empty());
    let graph = exo_code::build(&inputs).unwrap();
    let commit = Oid::from_hex("0123456789abcdef0123456789abcdef01234567").unwrap();
    (
        blobs,
        CodeIndex {
            repo: REPO.to_string(),
            commit,
            inputs,
            graph: Some(graph),
            text,
        },
    )
}

pub(crate) fn files_of(entries: &[(&str, &str)]) -> BTreeMap<String, Vec<u8>> {
    entries
        .iter()
        .map(|(path, text)| (path.to_string(), text.as_bytes().to_vec()))
        .collect()
}
