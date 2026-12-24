//! The core of the pipeline: a file list and the records already known, to the inputs
//! of the graph. Contents and cached records are reached through two small traits, so
//! everything here runs without a repository and without a file.
//!
//! One function serves a first index and an incremental one: [`update`] takes the
//! inputs of an earlier commit (empty for a first index) and the file list of the new
//! one, and reads only the contents it has no usable record for. Its result is a
//! function of the file list and the contents alone, so indexing commit B on top of
//! commit A gives the same inputs, and the same graph bytes, as indexing B from nothing.

use exo_git::Oid;
use exo_graph::{BlobFacts, BlobId, Graph, InputError, Snapshot, TreeEntry};

use crate::codec::{decode_record, encode_record};
use crate::detect::recipe;
use crate::record::{BlobMeta, Options, Record, TextClass, analyze};

/// One file of a commit.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Listed {
    pub path: String,
    pub oid: Oid,
}

/// Where contents come from. The errors are texts for the report.
pub trait BlobSource {
    /// The size of a content in bytes, without reading it when that is possible.
    fn size(&mut self, oid: &Oid) -> Result<u64, String>;
    fn read(&mut self, oid: &Oid) -> Result<Vec<u8>, String>;
}

/// Where records are kept between runs. A cache may lose anything: a record it does
/// not give back is made again from the content.
pub trait RecordCache {
    fn load(&mut self, oid: &Oid) -> Option<Record>;
    fn save(&mut self, oid: &Oid, record: &Record);
}

/// A cache that keeps nothing.
#[derive(Clone, Copy, Debug, Default)]
pub struct NoCache;

impl RecordCache for NoCache {
    fn load(&mut self, _oid: &Oid) -> Option<Record> {
        None
    }

    fn save(&mut self, _oid: &Oid, _record: &Record) {}
}

/// A cache in memory, holding the encoded bytes of each record, in id order.
#[derive(Clone, Debug, Default)]
pub struct MemCache {
    pub entries: Vec<(Oid, Vec<u8>)>,
}

impl MemCache {
    /// Bytes held, over all records.
    pub fn bytes(&self) -> u64 {
        let mut total: u64 = 0;
        for entry in &self.entries {
            total += entry.1.len() as u64;
        }
        total
    }

    fn find(&self, oid: &Oid) -> Result<usize, usize> {
        let mut low = 0;
        let mut high = self.entries.len();
        while low < high {
            let mid = low + (high - low) / 2;
            if self.entries[mid].0 < *oid {
                low = mid + 1;
            } else {
                high = mid;
            }
        }
        if low < self.entries.len() && self.entries[low].0 == *oid {
            Ok(low)
        } else {
            Err(low)
        }
    }
}

impl RecordCache for MemCache {
    fn load(&mut self, oid: &Oid) -> Option<Record> {
        let at = match self.find(oid) {
            Ok(at) => at,
            Err(_) => return None,
        };
        match decode_record(&self.entries[at].1) {
            Ok((key, record)) => {
                if key == oid.to_hex() {
                    Some(record)
                } else {
                    None
                }
            }
            Err(_) => None,
        }
    }

    fn save(&mut self, oid: &Oid, record: &Record) {
        let bytes = encode_record(&oid.to_hex(), record);
        match self.find(oid) {
            Ok(at) => self.entries[at].1 = bytes,
            Err(at) => self.entries.insert(at, (*oid, bytes)),
        }
    }
}

/// The number `exo_graph` knows a content by: the first eight bytes of its id. Two
/// contents of one file list that share it cannot both be in the graph; [`update`]
/// keeps the one with the smaller id and reports the other.
pub fn blob_id(oid: &Oid) -> BlobId {
    let bytes = oid.as_bytes();
    let mut id: u64 = 0;
    let mut i = 0;
    while i < 8 {
        let byte = match bytes.get(i) {
            Some(byte) => *byte,
            None => 0,
        };
        id = (id << 8) | byte as u64;
        i += 1;
    }
    id
}

/// What the graph of one commit is built from. `oids`, `metas` and `facts` are
/// parallel: the distinct contents of `files`, ascending by id.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Inputs {
    /// Ascending by path, each path once.
    pub files: Vec<Listed>,
    pub oids: Vec<Oid>,
    pub metas: Vec<BlobMeta>,
    /// `facts[i].blob == blob_id(&oids[i])`.
    pub facts: Vec<BlobFacts>,
}

impl Inputs {
    /// The place of a content in `oids`.
    pub fn blob_index(&self, oid: &Oid) -> Option<usize> {
        match self.oids.binary_search(oid) {
            Ok(at) => Some(at),
            Err(_) => None,
        }
    }
}

/// A file or a content that a run could not use.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RunError {
    /// The smallest path of the content.
    pub path: String,
    pub oid: Oid,
    pub message: String,
}

/// What one run of [`update`] did. Unlike [`crate::Summary`] this depends on what was
/// known before, not only on the commit.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RunStats {
    /// Contents read and extracted in this run.
    pub extracted: u64,
    /// Contents whose record came from the earlier inputs.
    pub reused_previous: u64,
    /// Contents whose record came from the cache.
    pub reused_cache: u64,
    /// Bytes of content read.
    pub bytes_read: u64,
    /// Files left out because an earlier file has their path.
    pub duplicate_paths: u64,
    /// Files left out because another content of the list has their 64-bit id.
    pub id_collisions: u64,
    /// Contents that could not be read (listed without rows), and files left out.
    pub errors: Vec<RunError>,
}

/// The inputs of a commit and what making them took.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Indexed {
    pub inputs: Inputs,
    pub run: RunStats,
}

/// True when a record made earlier is what [`analyze`] would make now for the content
/// at `path`, as far as that can be told without the content.
fn fits(meta: &BlobMeta, path: &str, options: &Options) -> bool {
    match meta.class {
        TextClass::Unreadable => false,
        TextClass::Oversize => meta.size > options.max_text_bytes,
        // Not text whatever the path, as long as the size limit still lets it be read.
        TextClass::Binary | TextClass::NotUtf8 => meta.size <= options.max_text_bytes,
        TextClass::Text => {
            let how = recipe(path, meta.shebang);
            meta.size <= options.max_text_bytes
                && how.lang == meta.lang
                && how.manifest == meta.manifest
                && how.reading == meta.reading
        }
    }
}

/// The files in path order, each path once (the smaller id is kept, as in the
/// reference's listing). Returns how many were dropped.
fn unique_paths(files: &[Listed]) -> (Vec<Listed>, u64) {
    let mut sorted: Vec<Listed> = Vec::with_capacity(files.len());
    for file in files {
        sorted.push(file.clone());
    }
    sorted.sort_unstable();
    let mut unique: Vec<Listed> = Vec::with_capacity(sorted.len());
    let mut dropped: u64 = 0;
    for file in sorted {
        let same = match unique.last() {
            Some(last) => last.path == file.path,
            None => false,
        };
        if same {
            dropped += 1;
        } else {
            unique.push(file);
        }
    }
    (unique, dropped)
}

/// The distinct contents of `files` (in path order), each with the index of the first
/// file that holds it, ascending by id.
fn distinct_contents(files: &[Listed]) -> Vec<(Oid, usize)> {
    let mut all: Vec<(Oid, usize)> = Vec::with_capacity(files.len());
    let mut i = 0;
    while i < files.len() {
        all.push((files[i].oid, i));
        i += 1;
    }
    all.sort_unstable();
    let mut distinct: Vec<(Oid, usize)> = Vec::with_capacity(all.len());
    for entry in all {
        let same = match distinct.last() {
            Some(last) => last.0 == entry.0,
            None => false,
        };
        if !same {
            distinct.push(entry);
        }
    }
    distinct
}

/// The contents that lose their 64-bit id to a smaller content with the same one,
/// ascending.
fn colliding(distinct: &[(Oid, usize)]) -> Vec<Oid> {
    let mut by_id: Vec<(BlobId, Oid)> = Vec::with_capacity(distinct.len());
    for entry in distinct {
        by_id.push((blob_id(&entry.0), entry.0));
    }
    by_id.sort_unstable();
    let mut losers: Vec<Oid> = Vec::new();
    let mut i = 1;
    while i < by_id.len() {
        if by_id[i].0 == by_id[i - 1].0 {
            losers.push(by_id[i].1);
        }
        i += 1;
    }
    losers.sort_unstable();
    losers
}

fn facts_of(oid: &Oid, record_syms: Record) -> (BlobMeta, BlobFacts) {
    let Record {
        meta,
        syms,
        refs,
        deps,
        apis,
    } = record_syms;
    (
        meta,
        BlobFacts {
            blob: blob_id(oid),
            syms,
            refs,
            deps,
            apis,
        },
    )
}

/// Reads and extracts one content. `Err` is why it could not be read.
fn extract<S: BlobSource>(
    oid: &Oid,
    path: &str,
    source: &mut S,
    options: &Options,
    run: &mut RunStats,
) -> Result<Record, String> {
    // The size comes first, so that a content over the limit is never loaded.
    let size = source.size(oid)?;
    if size > options.max_text_bytes {
        return Ok(Record::not_text(size, TextClass::Oversize));
    }
    let bytes = source.read(oid)?;
    run.bytes_read += bytes.len() as u64;
    Ok(analyze(path, &bytes, options))
}

/// The inputs for the commit whose files are `files`, reusing what `previous` (the
/// inputs of any other commit, or `Inputs::default()`) and `cache` already hold.
///
/// For each distinct content, in id order: the record of `previous`, else the cache's,
/// when it was made the way this file list asks (the content's smallest path decides
/// its parser, as in the reference); else the content is read and extracted, and the
/// record saved. Nothing fails the run: a content that cannot be read is listed without
/// rows and reported in [`RunStats::errors`].
pub fn update<S: BlobSource, C: RecordCache>(
    previous: Inputs,
    files: &[Listed],
    source: &mut S,
    cache: &mut C,
    options: &Options,
) -> Indexed {
    let mut previous = previous;
    let mut run = RunStats::default();
    let (mut files, duplicate_paths) = unique_paths(files);
    run.duplicate_paths = duplicate_paths;

    let mut distinct = distinct_contents(&files);
    let losers = colliding(&distinct);
    if !losers.is_empty() {
        let mut kept: Vec<Listed> = Vec::with_capacity(files.len());
        for file in files {
            if losers.binary_search(&file.oid).is_ok() {
                run.id_collisions += 1;
                run.errors.push(RunError {
                    path: file.path,
                    oid: file.oid,
                    message: String::from("another content has the same 64-bit id; left out"),
                });
            } else {
                kept.push(file);
            }
        }
        files = kept;
        distinct = distinct_contents(&files);
    }

    let mut inputs = Inputs {
        files: Vec::new(),
        oids: Vec::with_capacity(distinct.len()),
        metas: Vec::with_capacity(distinct.len()),
        facts: Vec::with_capacity(distinct.len()),
    };
    for entry in &distinct {
        let oid = entry.0;
        let path: &str = match files.get(entry.1) {
            Some(file) => &file.path,
            None => "",
        };
        let mut found: Option<(BlobMeta, BlobFacts)> = None;
        if let Some(at) = previous.blob_index(&oid) {
            if let (Some(meta), Some(facts)) = (previous.metas.get(at), previous.facts.get_mut(at))
            {
                if fits(meta, path, options) {
                    run.reused_previous += 1;
                    found = Some((*meta, core::mem::take(facts)));
                }
            }
        }
        if found.is_none() {
            if let Some(record) = cache.load(&oid) {
                if fits(&record.meta, path, options) {
                    run.reused_cache += 1;
                    found = Some(facts_of(&oid, record));
                }
            }
        }
        let (meta, facts) = match found {
            Some(found) => found,
            None => match extract(&oid, path, source, options, &mut run) {
                Ok(record) => {
                    run.extracted += 1;
                    cache.save(&oid, &record);
                    facts_of(&oid, record)
                }
                Err(message) => {
                    run.errors.push(RunError {
                        path: String::from(path),
                        oid,
                        message,
                    });
                    facts_of(&oid, Record::not_text(0, TextClass::Unreadable))
                }
            },
        };
        inputs.oids.push(oid);
        inputs.metas.push(meta);
        inputs.facts.push(facts);
    }
    inputs.files = files;
    Indexed { inputs, run }
}

/// The snapshot `exo_graph` links: every file with its content's number and parser.
pub fn snapshot(inputs: &Inputs) -> Snapshot {
    let mut entries: Vec<TreeEntry> = Vec::with_capacity(inputs.files.len());
    for file in &inputs.files {
        let mut lang: Option<String> = None;
        if let Some(at) = inputs.blob_index(&file.oid) {
            if let Some(meta) = inputs.metas.get(at) {
                if let Some(found) = meta.lang {
                    lang = Some(String::from(found.name()));
                }
            }
        }
        entries.push(TreeEntry {
            path: file.path.clone(),
            blob: blob_id(&file.oid),
            lang,
        });
    }
    Snapshot { entries }
}

/// The linked graph of the inputs.
pub fn build(inputs: &Inputs) -> Result<Graph, InputError> {
    Graph::build(&snapshot(inputs), &inputs.facts)
}
