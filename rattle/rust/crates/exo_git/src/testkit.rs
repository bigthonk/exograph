//! Test support that needs no git: temporary directories, and a builder of packs,
//! indexes and whole repositories from parts, so that tests can write repositories git
//! itself would never write.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};

use exo_hash::sha1;
use exo_inflate::{compress_to_vec, crc32};

use crate::{Kind, Oid};

static NEXT: AtomicU32 = AtomicU32::new(0);

/// A directory under the system's temporary directory, removed when dropped.
pub(crate) struct TempDir(pub(crate) PathBuf);

impl TempDir {
    pub(crate) fn new(tag: &str) -> TempDir {
        let n = NEXT.fetch_add(1, Ordering::SeqCst);
        let dir = std::env::temp_dir().join(format!("exo_git-{}-{tag}-{n}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        TempDir(dir)
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// One entry of a pack under construction.
pub(crate) enum Entry {
    Whole(Kind, Vec<u8>),
    /// A delta against the entry at this position of the same list.
    Ofs {
        base: usize,
        delta: Vec<u8>,
    },
    Ref {
        base: Oid,
        delta: Vec<u8>,
    },
    /// Anything: a type code, a declared size, bytes after the size (a distance or an
    /// id) and the bytes that stand where the zlib stream should.
    Raw {
        code: u8,
        size: u64,
        extra: Vec<u8>,
        stream: Vec<u8>,
    },
}

/// The type-and-size bytes that start a pack entry.
pub(crate) fn entry_header(code: u8, size: u64) -> Vec<u8> {
    let mut out = Vec::new();
    let mut first = (code << 4) | (size & 15) as u8;
    let mut rest = size >> 4;
    if rest != 0 {
        first |= 0x80;
    }
    out.push(first);
    while rest != 0 {
        let mut b = (rest & 0x7f) as u8;
        rest >>= 7;
        if rest != 0 {
            b |= 0x80;
        }
        out.push(b);
    }
    out
}

/// The distance of an OFS_DELTA, in git's encoding.
pub(crate) fn ofs_bytes(distance: u64) -> Vec<u8> {
    let mut out = vec![(distance & 0x7f) as u8];
    let mut d = distance >> 7;
    while d != 0 {
        d -= 1;
        out.push(0x80 | (d & 0x7f) as u8);
        d >>= 7;
    }
    out.reverse();
    out
}

pub(crate) enum Op<'a> {
    Copy(u64, u64),
    Insert(&'a [u8]),
}

fn varint(mut v: u64, out: &mut Vec<u8>) {
    loop {
        let b = (v & 0x7f) as u8;
        v >>= 7;
        if v == 0 {
            out.push(b);
            return;
        }
        out.push(b | 0x80);
    }
}

/// A delta that claims a base of `base_len` and a result of `result_len`.
pub(crate) fn delta(base_len: u64, result_len: u64, ops: &[Op<'_>]) -> Vec<u8> {
    let mut out = Vec::new();
    varint(base_len, &mut out);
    varint(result_len, &mut out);
    for op in ops {
        match op {
            Op::Insert(bytes) => {
                assert!(!bytes.is_empty() && bytes.len() < 128);
                out.push(bytes.len() as u8);
                out.extend_from_slice(bytes);
            }
            Op::Copy(offset, size) => {
                let at = out.len();
                out.push(0x80);
                for i in 0..4 {
                    let b = (offset >> (8 * i)) as u8;
                    if b != 0 {
                        out[at] |= 1 << i;
                        out.push(b);
                    }
                }
                if *size != 0x10000 {
                    for i in 0..3 {
                        let b = (size >> (8 * i)) as u8;
                        if b != 0 {
                            out[at] |= 0x10 << i;
                            out.push(b);
                        }
                    }
                }
            }
        }
    }
    out
}

/// Builds a pack and its index. `wide` stores every offset in the 64-bit table.
pub(crate) fn build_pack(entries: &[(Oid, Entry)], wide: bool) -> (Vec<u8>, Vec<u8>) {
    let mut pack = b"PACK".to_vec();
    pack.extend_from_slice(&2u32.to_be_bytes());
    pack.extend_from_slice(&(entries.len() as u32).to_be_bytes());
    let mut offsets: Vec<u64> = Vec::new();
    let mut crcs: Vec<u32> = Vec::new();
    for (_, entry) in entries {
        let start = pack.len();
        offsets.push(start as u64);
        match entry {
            Entry::Whole(kind, body) => {
                let code = match kind {
                    Kind::Commit => 1,
                    Kind::Tree => 2,
                    Kind::Blob => 3,
                    Kind::Tag => 4,
                };
                pack.extend_from_slice(&entry_header(code, body.len() as u64));
                pack.extend_from_slice(&compress_to_vec(body, 6));
            }
            Entry::Ofs { base, delta } => {
                pack.extend_from_slice(&entry_header(6, delta.len() as u64));
                pack.extend_from_slice(&ofs_bytes(start as u64 - offsets[*base]));
                pack.extend_from_slice(&compress_to_vec(delta, 6));
            }
            Entry::Ref { base, delta } => {
                pack.extend_from_slice(&entry_header(7, delta.len() as u64));
                pack.extend_from_slice(base.as_bytes());
                pack.extend_from_slice(&compress_to_vec(delta, 6));
            }
            Entry::Raw {
                code,
                size,
                extra,
                stream,
            } => {
                pack.extend_from_slice(&entry_header(*code, *size));
                pack.extend_from_slice(extra);
                pack.extend_from_slice(stream);
            }
        }
        crcs.push(crc32(&pack[start..]));
    }
    let sum = sha1(&pack);
    pack.extend_from_slice(&sum);
    let ids: Vec<Oid> = entries.iter().map(|e| e.0).collect();
    let idx = build_index(&ids, &offsets, &crcs, &sum, wide);
    (pack, idx)
}

/// Builds a version 2 index for the given ids, offsets and CRCs.
fn build_index(ids: &[Oid], offsets: &[u64], crcs: &[u32], pack_sum: &[u8], wide: bool) -> Vec<u8> {
    let mut order: Vec<usize> = (0..ids.len()).collect();
    order.sort_by_key(|i| ids[*i]);
    let mut idx = vec![0xff, b't', b'O', b'c', 0, 0, 0, 2];
    for b in 0..256usize {
        let n = ids
            .iter()
            .filter(|id| usize::from(id.first_byte()) <= b)
            .count();
        idx.extend_from_slice(&(n as u32).to_be_bytes());
    }
    for i in &order {
        idx.extend_from_slice(ids[*i].as_bytes());
    }
    for i in &order {
        idx.extend_from_slice(&crcs[*i].to_be_bytes());
    }
    let mut table64: Vec<u8> = Vec::new();
    for i in &order {
        if wide || offsets[*i] >= 0x8000_0000 {
            idx.extend_from_slice(&(0x8000_0000u32 | (table64.len() / 8) as u32).to_be_bytes());
            table64.extend_from_slice(&offsets[*i].to_be_bytes());
        } else {
            idx.extend_from_slice(&(offsets[*i] as u32).to_be_bytes());
        }
    }
    idx.extend_from_slice(&table64);
    idx.extend_from_slice(pack_sum);
    let sum = sha1(&idx);
    idx.extend_from_slice(&sum);
    idx
}

/// The bytes of a loose object file.
pub(crate) fn loose_file(kind: Kind, body: &[u8]) -> Vec<u8> {
    let mut raw = format!("{} {}\0", kind.name(), body.len()).into_bytes();
    raw.extend_from_slice(body);
    compress_to_vec(&raw, 6)
}

/// Writes a bare repository at `dir`: the packs, the loose object files, and `HEAD`
/// naming `refs/heads/main`, which points at `head` when given.
pub(crate) fn write_repo(
    dir: &Path,
    packs: &[(Vec<u8>, Vec<u8>)],
    loose: &[(Oid, Vec<u8>)],
    head: Option<Oid>,
) {
    std::fs::create_dir_all(dir.join("objects/pack")).unwrap();
    std::fs::create_dir_all(dir.join("refs/heads")).unwrap();
    std::fs::write(dir.join("HEAD"), "ref: refs/heads/main\n").unwrap();
    if let Some(head) = head {
        std::fs::write(dir.join("refs/heads/main"), format!("{head}\n")).unwrap();
    }
    for (n, (pack, idx)) in packs.iter().enumerate() {
        std::fs::write(dir.join(format!("objects/pack/pack-{n:040}.pack")), pack).unwrap();
        std::fs::write(dir.join(format!("objects/pack/pack-{n:040}.idx")), idx).unwrap();
    }
    for (id, bytes) in loose {
        let (sub, file) = crate::loose_path(id);
        std::fs::create_dir_all(dir.join("objects").join(&sub)).unwrap();
        std::fs::write(dir.join("objects").join(sub).join(file), bytes).unwrap();
    }
}

/// A tree object's bytes from (mode, name, id) rows, in the order given.
pub(crate) fn tree_bytes(rows: &[(&str, &[u8], Oid)]) -> Vec<u8> {
    let mut out = Vec::new();
    for (mode, name, id) in rows {
        out.extend_from_slice(mode.as_bytes());
        out.push(b' ');
        out.extend_from_slice(name);
        out.push(0);
        out.extend_from_slice(id.as_bytes());
    }
    out
}

/// A commit object's bytes.
pub(crate) fn commit_bytes(tree: &Oid, parents: &[Oid], time: i64, message: &str) -> Vec<u8> {
    let mut s = format!("tree {tree}\n");
    for p in parents {
        s.push_str(&format!("parent {p}\n"));
    }
    s.push_str(&format!("author A <a@example.com> {time} +0000\n"));
    s.push_str(&format!(
        "committer C <c@example.com> {time} +0000\n\n{message}\n"
    ));
    s.into_bytes()
}
