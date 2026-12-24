//! The two on-disk lookups of the history index as `exo_text` sorted runs: which
//! commits changed a path, and which commits touched a symbol.
//!
//! The reference answers both with SQL indexes (`change_path`, `sym_touch_key`). Here a
//! document is a commit number and a key is `p`, NUL, the path, or `s`, NUL, the path,
//! NUL, the qualified name, NUL, the kind (a NUL byte is in no git path and in no
//! name). Commit numbers only grow and old commits never change, so every push is one
//! new run that removes nothing, and a stack of runs answers a key with the union of
//! its runs: exactly what the run format is for.
//!
//! The in-memory queries of this crate do not need the runs: they walk commits in
//! contract order and test each one, as the reference does. The runs are for a server
//! that keeps the index on disk and wants the commits of one path or one symbol
//! without loading the change rows.

use exo_text::run::RunData;

use crate::model::Index;

/// [`RunData::kind`] of a history run.
pub const RUN_KIND: u32 = 0x4853_5431; // "HST1"

/// The key of a path.
pub fn path_key(path: &str) -> Vec<u8> {
    let mut key = Vec::with_capacity(path.len() + 2);
    key.extend_from_slice(b"p\0");
    key.extend_from_slice(path.as_bytes());
    key
}

/// The key of a symbol identity.
pub fn symbol_key(path: &str, qname: &str, kind: &str) -> Vec<u8> {
    let mut key = Vec::with_capacity(path.len() + qname.len() + kind.len() + 4);
    key.extend_from_slice(b"s\0");
    key.extend_from_slice(path.as_bytes());
    key.push(0);
    key.extend_from_slice(qname.as_bytes());
    key.push(0);
    key.extend_from_slice(kind.as_bytes());
    key
}

/// The run for the commits numbered `from` and up: one document per commit, posted
/// under every path it changed and every symbol it touched. The run of `0..` is the
/// whole index; the runs of `0..n` and `n..` stack to the same answers.
pub fn run_from(index: &Index, from: u32) -> RunData {
    let mut ids: Vec<u64> = Vec::new();
    for seq in (from as usize)..index.commits.len() {
        ids.push(seq as u64);
    }
    let mut posted: Vec<(Vec<u8>, u64)> = Vec::new();
    for row in &index.changes {
        if row.commit >= from {
            posted.push((path_key(index.strings.get(row.path)), u64::from(row.commit)));
        }
    }
    for row in &index.touches {
        if row.commit >= from {
            if let Some(key) = index.symkeys.get(row.key as usize) {
                posted.push((
                    symbol_key(
                        index.strings.get(key.path),
                        index.strings.get(key.qname),
                        index.strings.get(key.kind),
                    ),
                    u64::from(row.commit),
                ));
            }
        }
    }
    posted.sort();
    let mut entries: Vec<(Vec<u8>, Vec<u64>)> = Vec::new();
    for (key, id) in posted {
        let same = match entries.last() {
            Some(last) => last.0 == key,
            None => false,
        };
        if same {
            if let Some(last) = entries.last_mut() {
                if last.1.last() != Some(&id) {
                    last.1.push(id);
                }
            }
        } else {
            entries.push((key, vec![id]));
        }
    }
    RunData {
        kind: RUN_KIND,
        removed: Vec::new(),
        ids,
        entries,
    }
}

/// The size of a run as a file; 0 when it cannot be encoded.
pub fn encoded_len(data: &RunData) -> usize {
    match exo_text::run::encode_run(data) {
        Ok(bytes) => bytes.len(),
        Err(_) => 0,
    }
}
