//! The text index of one commit: the text contents `exo_code` lists, each distinct
//! content once in an `exo_text` trigram index under `exo_code::blob_id`.
//!
//! `exo_code::update` has already read every content once to extract its rows. It has
//! no hook for a second consumer yet, so the contents are read again here, from the
//! same [`BlobSource`]: one more read per text content (see NOTES.md, "Next").

use exo_code::{BlobSource, Inputs, TextClass, blob_id};
use exo_git::Oid;
use exo_graph::Graph;
use exo_text::index::{Batch, IndexError, TrigramIndex};
use exo_text::store::{MemSource, Source};

/// What a batch was made of.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct BuildStats {
    /// Contents added to the batch.
    pub added: u64,
    /// Bytes of those contents.
    pub bytes: u64,
    /// Contents removed by the batch.
    pub removed: u64,
    /// Contents left out because they are not text (oversize, binary, not UTF-8,
    /// unreadable when the commit was indexed).
    pub not_text: u64,
    /// Text contents that could not be read now, or turned out not to be UTF-8:
    /// content id and reason. They are not in the index.
    pub failed: Vec<(Oid, String)>,
}

/// Whether content `at` of `inputs` is text.
fn is_text(inputs: &Inputs, at: usize) -> bool {
    match inputs.metas.get(at) {
        Some(meta) => meta.class == TextClass::Text,
        None => false,
    }
}

/// Whether the ascending list `ids` holds `id`.
fn holds(ids: &[u64], id: u64) -> bool {
    ids.binary_search(&id).is_ok()
}

/// The batch that brings an index holding the documents `present` (ascending, as
/// `TrigramIndex::docs` gives them) to the text contents of `inputs`: every text
/// content that is not there is read and added, every document that is no text content
/// of `inputs` is removed. With nothing present it is the first index of a commit.
///
/// A content is a function of its id, so a document that is present is never read
/// again.
pub fn text_batch<B: BlobSource>(
    present: &[u64],
    inputs: &Inputs,
    source: &mut B,
) -> (Batch, BuildStats) {
    let mut batch = Batch::new();
    let mut stats = BuildStats::default();
    let mut wanted: Vec<u64> = Vec::with_capacity(inputs.oids.len());
    for (at, oid) in inputs.oids.iter().enumerate() {
        if !is_text(inputs, at) {
            stats.not_text += 1;
            continue;
        }
        let id = blob_id(oid);
        wanted.push(id);
        if holds(present, id) {
            continue;
        }
        let bytes = match source.read(oid) {
            Ok(bytes) => bytes,
            Err(message) => {
                stats.failed.push((*oid, message));
                continue;
            }
        };
        match batch.add(id, &bytes) {
            Ok(()) => {
                stats.added += 1;
                stats.bytes += bytes.len() as u64;
            }
            Err(_) => stats
                .failed
                .push((*oid, String::from("the content is not UTF-8"))),
        }
    }
    // `oids` ascend and `blob_id` is their first eight bytes, so `wanted` ascends too;
    // sorted all the same, because the search below depends on it.
    wanted.sort_unstable();
    for id in present {
        if !holds(&wanted, *id) {
            batch.remove(*id);
            stats.removed += 1;
        }
    }
    (batch, stats)
}

/// The trigram index of the text contents of `inputs`, held in memory.
pub fn memory_index<B: BlobSource>(
    inputs: &Inputs,
    source: &mut B,
) -> Result<(TrigramIndex<MemSource>, BuildStats), IndexError> {
    let (batch, stats) = text_batch(&[], inputs, source);
    let index = if batch.is_empty() {
        TrigramIndex::from_files(&[])?
    } else {
        TrigramIndex::from_files(&[batch.encode()?])?
    };
    Ok((index, stats))
}

/// Everything a code search of one commit reads, apart from the contents themselves.
#[derive(Debug)]
pub struct CodeIndex<S: Source> {
    /// The repository id hits are reported under.
    pub repo: String,
    pub commit: Oid,
    /// Files, contents, languages, line counts and definitions (`exo_code`).
    pub inputs: Inputs,
    /// The linked graph, for the reference counts of a hit's symbol. Without it hits
    /// carry no `refs` and no `tier`.
    pub graph: Option<Graph>,
    /// The trigram index over the text contents of `inputs`.
    pub text: TrigramIndex<S>,
}
