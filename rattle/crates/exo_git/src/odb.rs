//! The object database: loose objects and packs of one repository and its alternates.
//!
//! This is the IO layer. It reads whole small files (loose objects, pack indexes) and
//! ranges of packs by seek and read, and hands the bytes to the pure parsers. Delta
//! chains are followed in a loop, never by recursion, to a depth limit.

use std::fs::File;
use std::path::{Path, PathBuf};

use exo_inflate::{decompress_prefix_to_vec, decompress_to_vec};

use crate::error::{Error, Limits, Result, corrupt};
use crate::id::{HashKind, Kind, Oid, Prefix};
use crate::index::Index;
use crate::io::{io_error, read_file, read_range};
use crate::loose::{loose_path, parse_loose};
use crate::pack::{
    EntryHeader, EntryKind, MAX_ENTRY_HEADER, apply_delta, delta_sizes, parse_entry_header,
    parse_pack_header,
};

/// How many candidates an abbreviation lookup gathers: two already mean "ambiguous".
const PREFIX_CANDIDATES: usize = 8;

struct PackFile {
    /// Which object directory it is in.
    dir: usize,
    /// The file name without `.idx` or `.pack`.
    stem: String,
    path: PathBuf,
    index: Index,
    /// Opened, measured and checked on first use.
    file: Option<File>,
    /// Where the entries end: the file's length less the trailing checksum.
    data_end: u64,
    /// Every entry's offset, ascending; filled with `file`.
    offsets: Vec<u64>,
}

/// Where an object is.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Loc {
    Pack { pack: usize, offset: u64 },
    Loose { dir: usize },
}

struct CacheEntry {
    pack: usize,
    offset: u64,
    kind: Kind,
    data: Vec<u8>,
}

/// Delta bases kept between reads, oldest dropped first.
struct BaseCache {
    entries: Vec<CacheEntry>,
    bytes: usize,
    max_bytes: usize,
    max_entries: usize,
}

impl BaseCache {
    fn find(&self, pack: usize, offset: u64) -> Option<&CacheEntry> {
        self.entries
            .iter()
            .find(|e| e.pack == pack && e.offset == offset)
    }

    fn put(&mut self, pack: usize, offset: u64, kind: Kind, data: Vec<u8>) {
        if self.max_entries == 0 || data.len() > self.max_bytes / 4 {
            return;
        }
        if self.find(pack, offset).is_some() {
            return;
        }
        while !self.entries.is_empty()
            && (self.entries.len() >= self.max_entries
                || self.bytes.saturating_add(data.len()) > self.max_bytes)
        {
            let old = self.entries.remove(0);
            self.bytes = self.bytes.saturating_sub(old.data.len());
        }
        self.bytes = self.bytes.saturating_add(data.len());
        self.entries.push(CacheEntry {
            pack,
            offset,
            kind,
            data,
        });
    }

    fn clear(&mut self) {
        self.entries.clear();
        self.bytes = 0;
    }
}

/// The objects of one repository.
pub struct Odb {
    /// `objects` directories: the repository's own first, then its alternates.
    dirs: Vec<PathBuf>,
    packs: Vec<PackFile>,
    hash: HashKind,
    limits: Limits,
    cache: BaseCache,
}

/// The lines of an `info/alternates` file: one directory each, `#` for comments.
/// Quoted paths (git's C-style quoting) are not read.
fn alternates_lines(data: &[u8]) -> Vec<String> {
    let mut out = Vec::new();
    for line in data.split(|b| *b == b'\n') {
        let Ok(text) = std::str::from_utf8(line) else {
            continue;
        };
        let text = text.trim_end_matches('\r');
        if text.is_empty() || text.starts_with('#') || text.starts_with('"') {
            continue;
        }
        out.push(text.to_string());
    }
    out
}

/// `path` without `.` and `..` parts and doubled slashes, worked out on the text alone:
/// two spellings of one directory compare equal, which is what ends alternates that
/// name one another. (No symbolic link is resolved; a loop through links ends at the
/// limit on alternates instead.)
fn normalize(path: &str) -> String {
    let absolute = path.starts_with('/');
    let mut parts: Vec<&str> = Vec::new();
    for part in path.split('/') {
        if part.is_empty() || part == "." {
            continue;
        }
        if part == ".." {
            let climbs = match parts.last() {
                Some(last) => *last != "..",
                None => false,
            };
            if climbs {
                parts.pop();
            } else if !absolute {
                parts.push(part);
            }
            continue;
        }
        parts.push(part);
    }
    let joined = parts.join("/");
    if absolute {
        format!("/{joined}")
    } else if joined.is_empty() {
        ".".to_string()
    } else {
        joined
    }
}

/// `objects` and every directory its `info/alternates` files lead to, breadth first.
fn object_dirs(objects: &Path, limits: &Limits) -> Result<Vec<PathBuf>> {
    let mut dirs: Vec<PathBuf> = vec![objects.to_path_buf()];
    // The same directories as normalized text, to know one that was already taken.
    let mut seen: Vec<String> = Vec::new();
    if let Some(text) = objects.to_str() {
        seen.push(normalize(text));
    }
    let mut next = 0usize;
    while let Some(dir) = dirs.get(next).cloned() {
        next += 1;
        let Some(data) = read_file(&dir.join("info").join("alternates"), 1 << 20)? else {
            continue;
        };
        for line in alternates_lines(&data) {
            // A relative path is relative to the objects directory that names it.
            let path = dir.join(line);
            if let Some(text) = path.to_str() {
                let key = normalize(text);
                if seen.contains(&key) {
                    continue;
                }
                seen.push(key);
            }
            if dirs.len() > limits.max_alternates {
                return Err(Error::Limit(format!(
                    "{}: more than {} alternates",
                    objects.display(),
                    limits.max_alternates
                )));
            }
            dirs.push(path);
        }
    }
    Ok(dirs)
}

/// The stems (`pack-<hex>`) of the indexes in `dir/pack` that have a pack beside them,
/// sorted.
fn pack_stems(dir: &Path) -> Result<Vec<String>> {
    let pack_dir = dir.join("pack");
    let listing = match std::fs::read_dir(&pack_dir) {
        Ok(l) => l,
        // No `pack` directory: no packs.
        Err(_) => return Ok(Vec::new()),
    };
    let mut names: Vec<String> = Vec::new();
    for entry in listing {
        let entry = entry.map_err(|e| io_error("list", &pack_dir, &e))?;
        let name = entry.file_name();
        if let Some(name) = name.to_str() {
            names.push(name.to_string());
        }
    }
    let mut stems: Vec<String> = Vec::new();
    for name in &names {
        if let Some(stem) = name.strip_suffix(".idx") {
            let pack = format!("{stem}.pack");
            if names.contains(&pack) {
                stems.push(stem.to_string());
            }
        }
    }
    stems.sort();
    Ok(stems)
}

impl Odb {
    /// Opens the object database at `objects`, a repository's `objects` directory.
    pub fn open(objects: &Path, hash: HashKind, limits: Limits) -> Result<Odb> {
        let dirs = object_dirs(objects, &limits)?;
        let mut odb = Odb {
            dirs,
            packs: Vec::new(),
            hash,
            limits,
            cache: BaseCache {
                entries: Vec::new(),
                bytes: 0,
                max_bytes: limits.cache_bytes,
                max_entries: limits.cache_entries,
            },
        };
        odb.refresh()?;
        Ok(odb)
    }

    pub fn hash(&self) -> HashKind {
        self.hash
    }

    /// How many packs are open.
    pub fn pack_count(&self) -> usize {
        self.packs.len()
    }

    /// Lists the pack directories again and loads the packs that are new. True when
    /// the set of packs changed. A reader calls this when an object is missing: a fetch
    /// or a `gc` by another process may have written a pack since.
    pub fn refresh(&mut self) -> Result<bool> {
        let mut wanted: Vec<(usize, String)> = Vec::new();
        for (d, dir) in self.dirs.iter().enumerate() {
            for stem in pack_stems(dir)? {
                wanted.push((d, stem));
            }
        }
        if wanted.len() > self.limits.max_packs {
            return Err(Error::Limit(format!(
                "{} packs, more than the {} allowed",
                wanted.len(),
                self.limits.max_packs
            )));
        }
        let mut same = wanted.len() == self.packs.len();
        if same {
            for (have, want) in self.packs.iter().zip(wanted.iter()) {
                if have.dir != want.0 || have.stem != want.1 {
                    same = false;
                }
            }
        }
        if same {
            return Ok(false);
        }
        let mut old: Vec<PackFile> = Vec::new();
        std::mem::swap(&mut old, &mut self.packs);
        // Cached bases are keyed by a pack's position, which is about to change.
        self.cache.clear();
        for (d, stem) in wanted {
            if let Some(at) = old.iter().position(|p| p.dir == d && p.stem == stem) {
                self.packs.push(old.swap_remove(at));
                continue;
            }
            let Some(dir) = self.dirs.get(d) else {
                continue;
            };
            let pack_dir = dir.join("pack");
            let idx_path = pack_dir.join(format!("{stem}.idx"));
            // Removed since it was listed: not a pack any more.
            let Some(bytes) = read_file(&idx_path, self.limits.max_index_bytes)? else {
                continue;
            };
            let index = Index::parse(bytes, self.hash).map_err(|e| in_file(&idx_path, e))?;
            self.packs.push(PackFile {
                dir: d,
                path: pack_dir.join(format!("{stem}.pack")),
                stem,
                index,
                file: None,
                data_end: 0,
                offsets: Vec::new(),
            });
        }
        Ok(true)
    }

    fn loose_file(&self, dir: usize, id: &Oid) -> Option<PathBuf> {
        let (sub, file) = loose_path(id);
        Some(self.dirs.get(dir)?.join(sub).join(file))
    }

    /// Where `id` is: packs first, then loose, as git looks.
    fn locate(&self, id: &Oid) -> Result<Option<Loc>> {
        for (p, pack) in self.packs.iter().enumerate() {
            if let Some(i) = pack.index.find(id) {
                let offset = pack
                    .index
                    .offset_at(i)
                    .map_err(|e| in_file(&pack.path, e))?;
                return Ok(Some(Loc::Pack { pack: p, offset }));
            }
        }
        for d in 0..self.dirs.len() {
            let Some(path) = self.loose_file(d, id) else {
                continue;
            };
            if let Ok(meta) = std::fs::metadata(&path) {
                if meta.is_file() {
                    return Ok(Some(Loc::Loose { dir: d }));
                }
            }
        }
        Ok(None)
    }

    /// [`Odb::locate`], looking for new packs once when the object is not found.
    fn locate_fresh(&mut self, id: &Oid) -> Result<Option<Loc>> {
        if id.kind() != self.hash {
            return Ok(None);
        }
        if let Some(loc) = self.locate(id)? {
            return Ok(Some(loc));
        }
        if self.refresh()? {
            return self.locate(id);
        }
        Ok(None)
    }

    pub fn contains(&mut self, id: &Oid) -> Result<bool> {
        Ok(self.locate_fresh(id)?.is_some())
    }

    fn read_loose(&self, dir: usize, id: &Oid) -> Result<(Kind, Vec<u8>)> {
        let Some(path) = self.loose_file(dir, id) else {
            return Err(Error::NotFound(format!("no object {id}")));
        };
        let max = self.limits.max_object_bytes;
        // Deflate never grows data by more than a small fraction.
        let max_file = max.saturating_add(max / 8).saturating_add(1024);
        let Some(raw) = read_file(&path, max_file)? else {
            return Err(Error::NotFound(format!("no object {id}")));
        };
        let limit = usize::try_from(max.saturating_add(64)).unwrap_or(usize::MAX);
        let inflated = match decompress_to_vec(&raw, limit) {
            Ok(v) => v,
            Err(exo_inflate::Error::TooSmall) => {
                return Err(Error::TooLarge(format!(
                    "{}: more than {max} bytes",
                    path.display()
                )));
            }
            Err(exo_inflate::Error::Invalid) => {
                return Err(Error::Corrupt(format!(
                    "{}: not a zlib stream",
                    path.display()
                )));
            }
        };
        let (kind, body) = parse_loose(&inflated).map_err(|e| in_file(&path, e))?;
        Ok((kind, body.to_vec()))
    }

    /// Opens pack `p` if it is not open yet: checks its header against the index and
    /// sorts the index's offsets.
    fn prepare(&mut self, p: usize) -> Result<()> {
        let hash_len = self.hash.byte_len() as u64;
        let Some(pack) = self.packs.get_mut(p) else {
            return Err(corrupt("pack: no such pack"));
        };
        if pack.file.is_some() {
            return Ok(());
        }
        let mut file = File::open(&pack.path).map_err(|e| io_error("open", &pack.path, &e))?;
        let len = file
            .metadata()
            .map_err(|e| io_error("inspect", &pack.path, &e))?
            .len();
        if len < 12 + hash_len {
            return Err(Error::Corrupt(format!(
                "{}: shorter than a pack's header and checksum",
                pack.path.display()
            )));
        }
        let header = read_range(&mut file, &pack.path, 0, 12)?;
        let count = parse_pack_header(&header).map_err(|e| in_file(&pack.path, e))?;
        if u64::from(count) != pack.index.count() {
            return Err(Error::Corrupt(format!(
                "{}: holds {count} objects, its index {}",
                pack.path.display(),
                pack.index.count()
            )));
        }
        let data_end = len - hash_len;
        pack.offsets = pack
            .index
            .sorted_offsets(data_end)
            .map_err(|e| in_file(&pack.path, e))?;
        pack.data_end = data_end;
        pack.file = Some(file);
        Ok(())
    }

    /// The bytes of the entry of pack `p` at `offset`: at most `want` of them when
    /// given, else all, up to where the next entry starts.
    fn entry_bytes(&mut self, p: usize, offset: u64, want: Option<usize>) -> Result<Vec<u8>> {
        self.prepare(p)?;
        let max = self.limits.max_object_bytes;
        let Some(pack) = self.packs.get_mut(p) else {
            return Err(corrupt("pack: no such pack"));
        };
        let Ok(at) = pack.offsets.binary_search(&offset) else {
            return Err(Error::Corrupt(format!(
                "{}: no entry starts at offset {offset}",
                pack.path.display()
            )));
        };
        let end = match pack.offsets.get(at + 1) {
            Some(next) => *next,
            None => pack.data_end,
        };
        // `sorted_offsets` checked that offsets ascend and end before `data_end`.
        let len = end.saturating_sub(offset);
        let allowed = max
            .saturating_add(max / 8)
            .saturating_add(1024 + MAX_ENTRY_HEADER as u64);
        if want.is_none() && len > allowed {
            return Err(Error::TooLarge(format!(
                "{}: the entry at offset {offset} takes {len} bytes",
                pack.path.display()
            )));
        }
        let mut n = usize::try_from(len).unwrap_or(usize::MAX);
        if let Some(want) = want {
            n = n.min(want);
        }
        let Some(file) = pack.file.as_mut() else {
            return Err(corrupt("pack: not open"));
        };
        read_range(file, &pack.path, offset, n)
    }

    /// Reads and inflates the entry of pack `p` at `offset`: its header and the object
    /// or delta it holds, whose length is checked against the header.
    fn read_entry(&mut self, p: usize, offset: u64) -> Result<(EntryHeader, Vec<u8>)> {
        let bytes = self.entry_bytes(p, offset, None)?;
        let header = parse_entry_header(&bytes, self.hash).map_err(|e| self.in_pack(p, e))?;
        if header.size > self.limits.max_object_bytes {
            return Err(Error::TooLarge(format!(
                "pack entry at offset {offset} declares {} bytes, more than the {} allowed",
                header.size, self.limits.max_object_bytes
            )));
        }
        let size = usize::try_from(header.size).unwrap_or(usize::MAX);
        let stream = bytes.get(header.header_len..).unwrap_or(&[]);
        let data = match decompress_prefix_to_vec(stream, size) {
            Ok((data, _)) => data,
            Err(_) => {
                return Err(self.in_pack(
                    p,
                    corrupt("pack entry: its data is cut short, damaged or longer than declared"),
                ));
            }
        };
        if data.len() != size {
            return Err(self.in_pack(p, corrupt("pack entry: shorter than its header says")));
        }
        Ok((header, data))
    }

    fn in_pack(&self, p: usize, e: Error) -> Error {
        match self.packs.get(p) {
            Some(pack) => in_file(&pack.path, e),
            None => e,
        }
    }

    /// The location of the base of a delta entry at `offset` of pack `p`.
    fn base_of(&mut self, p: usize, offset: u64, kind: EntryKind) -> Result<(Loc, Option<Oid>)> {
        match kind {
            EntryKind::OfsDelta { distance } => match offset.checked_sub(distance) {
                Some(base) => Ok((
                    Loc::Pack {
                        pack: p,
                        offset: base,
                    },
                    None,
                )),
                None => Err(self.in_pack(p, corrupt("pack entry: its base lies before the pack"))),
            },
            EntryKind::RefDelta { base } => match self.locate_fresh(&base)? {
                Some(loc) => Ok((loc, Some(base))),
                None => Err(Error::Corrupt(format!("delta base {base} is missing"))),
            },
            EntryKind::Base(_) => Err(corrupt("pack entry: not a delta")),
        }
    }

    /// Reads the object at `loc`, following its delta chain to a base and applying the
    /// deltas from the base up.
    fn read_at(&mut self, loc: Loc, id: &Oid) -> Result<(Kind, Vec<u8>)> {
        // The deltas met on the way down, outermost first, with where each one's
        // result lives.
        let mut deltas: Vec<Vec<u8>> = Vec::new();
        let mut results: Vec<Loc> = Vec::new();
        let mut held: u64 = 0;
        let mut cur = loc;
        let mut cur_id = *id;
        let (kind, mut data) = loop {
            let (p, offset) = match cur {
                Loc::Loose { dir } => break self.read_loose(dir, &cur_id)?,
                Loc::Pack { pack, offset } => (pack, offset),
            };
            if let Some(hit) = self.cache.find(p, offset) {
                break (hit.kind, hit.data.clone());
            }
            let (header, payload) = self.read_entry(p, offset)?;
            if let EntryKind::Base(kind) = header.kind {
                break (kind, payload);
            }
            if deltas.len() >= self.limits.max_delta_depth {
                return Err(Error::Limit(format!(
                    "object {id}: a delta chain deeper than {}",
                    self.limits.max_delta_depth
                )));
            }
            held = held.saturating_add(payload.len() as u64);
            if held > self.limits.max_chain_bytes {
                return Err(Error::TooLarge(format!(
                    "object {id}: its delta chain holds more than {} bytes",
                    self.limits.max_chain_bytes
                )));
            }
            let (base, base_id) = self.base_of(p, offset, header.kind)?;
            deltas.push(payload);
            results.push(cur);
            cur = base;
            if let Some(base_id) = base_id {
                cur_id = base_id;
            }
        };
        // `cur` is where `data` lives.
        while let (Some(delta), Some(result)) = (deltas.pop(), results.pop()) {
            let out = apply_delta(&data, &delta, self.limits.max_object_bytes)?;
            if let Loc::Pack { pack, offset } = cur {
                self.cache.put(pack, offset, kind, data);
            }
            data = out;
            cur = result;
        }
        Ok((kind, data))
    }

    /// The kind and size of the object at `loc`, without rebuilding it when it is
    /// packed: the size comes from the entry's header, or from the head of its delta,
    /// and the kind from the base of its chain.
    fn header_at(&mut self, loc: Loc, id: &Oid) -> Result<(Kind, u64)> {
        let mut size: Option<u64> = None;
        let mut depth = 0usize;
        let mut cur = loc;
        let mut cur_id = *id;
        loop {
            let (p, offset) = match cur {
                Loc::Loose { dir } => {
                    let (kind, data) = self.read_loose(dir, &cur_id)?;
                    return Ok((kind, size.unwrap_or(data.len() as u64)));
                }
                Loc::Pack { pack, offset } => (pack, offset),
            };
            if let Some(hit) = self.cache.find(p, offset) {
                return Ok((hit.kind, size.unwrap_or(hit.data.len() as u64)));
            }
            let head = self.entry_bytes(p, offset, Some(MAX_ENTRY_HEADER))?;
            let header = parse_entry_header(&head, self.hash).map_err(|e| self.in_pack(p, e))?;
            if let EntryKind::Base(kind) = header.kind {
                return Ok((kind, size.unwrap_or(header.size)));
            }
            if size.is_none() {
                // The size of the object is at the head of the outermost delta.
                let (_, delta) = self.read_entry(p, offset)?;
                size = Some(delta_sizes(&delta)?.result);
            }
            depth += 1;
            if depth > self.limits.max_delta_depth {
                return Err(Error::Limit(format!(
                    "object {id}: a delta chain deeper than {}",
                    self.limits.max_delta_depth
                )));
            }
            let (base, base_id) = self.base_of(p, offset, header.kind)?;
            cur = base;
            if let Some(base_id) = base_id {
                cur_id = base_id;
            }
        }
    }

    /// The kind and content of `id`; `None` when the repository has no such object.
    ///
    /// When the read fails on a file (a `gc` by another process removed the pack this
    /// reader knew, before the reader opened it), the packs are listed again and the
    /// read is tried once more.
    pub fn read(&mut self, id: &Oid) -> Result<Option<(Kind, Vec<u8>)>> {
        let Some(loc) = self.locate_fresh(id)? else {
            return Ok(None);
        };
        match self.read_at(loc, id) {
            Ok(found) => Ok(Some(found)),
            Err(Error::Io(m)) => {
                if !self.refresh()? {
                    return Err(Error::Io(m));
                }
                match self.locate(id)? {
                    Some(loc) => Ok(Some(self.read_at(loc, id)?)),
                    None => Ok(None),
                }
            }
            Err(e) => Err(e),
        }
    }

    /// [`Odb::read`], then a check that the content hashes to `id`.
    pub fn read_verified(&mut self, id: &Oid) -> Result<Option<(Kind, Vec<u8>)>> {
        let Some((kind, data)) = self.read(id)? else {
            return Ok(None);
        };
        if crate::loose::hash_object(kind, &data) != *id {
            return Err(Error::Corrupt(format!(
                "object {id}: its content hashes to another id"
            )));
        }
        Ok(Some((kind, data)))
    }

    /// The kind and size of `id` without its content, where the storage allows: a
    /// packed object costs its entry headers (and one delta when it is deltified); a
    /// loose one is inflated whole, since `exo_inflate` cannot stop early.
    pub fn header(&mut self, id: &Oid) -> Result<Option<(Kind, u64)>> {
        let Some(loc) = self.locate_fresh(id)? else {
            return Ok(None);
        };
        match self.header_at(loc, id) {
            Ok(found) => Ok(Some(found)),
            Err(Error::Io(m)) => {
                if !self.refresh()? {
                    return Err(Error::Io(m));
                }
                match self.locate(id)? {
                    Some(loc) => Ok(Some(self.header_at(loc, id)?)),
                    None => Ok(None),
                }
            }
            Err(e) => Err(e),
        }
    }

    /// Appends the loose objects of `dir` that start with `prefix`.
    fn loose_prefix(&self, dir: &Path, prefix: &Prefix, out: &mut Vec<Oid>) -> Result<()> {
        let hex = prefix.to_hex();
        let (Some(sub), Some(rest)) = (hex.get(..2), hex.get(2..)) else {
            return Ok(());
        };
        let sub_dir = dir.join(sub);
        let listing = match std::fs::read_dir(&sub_dir) {
            Ok(l) => l,
            Err(_) => return Ok(()),
        };
        for entry in listing {
            if out.len() >= PREFIX_CANDIDATES {
                return Ok(());
            }
            let entry = entry.map_err(|e| io_error("list", &sub_dir, &e))?;
            let name = entry.file_name();
            let Some(name) = name.to_str() else {
                continue;
            };
            if !name.starts_with(rest) {
                continue;
            }
            let Some(id) = Oid::from_hex(&format!("{sub}{name}")) else {
                continue;
            };
            if id.kind() == self.hash && !out.contains(&id) {
                out.push(id);
            }
        }
        Ok(())
    }

    /// The objects whose id starts with `prefix`: none, one, or several (at most a
    /// handful are gathered, since two already make the abbreviation ambiguous).
    pub fn find_prefix(&mut self, prefix: &Prefix) -> Result<Vec<Oid>> {
        let mut out: Vec<Oid> = Vec::new();
        let mut round = 0;
        while round < 2 {
            for pack in &self.packs {
                pack.index.find_prefix(prefix, &mut out, PREFIX_CANDIDATES);
            }
            for dir in &self.dirs {
                self.loose_prefix(dir, prefix, &mut out)?;
            }
            if !out.is_empty() || !self.refresh()? {
                break;
            }
            round += 1;
        }
        out.sort();
        Ok(out)
    }
}

/// Puts the file's name in front of an error's text.
fn in_file(path: &Path, e: Error) -> Error {
    let at = path.display();
    match e {
        Error::Io(m) => Error::Io(format!("{at}: {m}")),
        Error::NotFound(m) => Error::NotFound(format!("{at}: {m}")),
        Error::Ambiguous(m) => Error::Ambiguous(format!("{at}: {m}")),
        Error::Corrupt(m) => Error::Corrupt(format!("{at}: {m}")),
        Error::TooLarge(m) => Error::TooLarge(format!("{at}: {m}")),
        Error::Limit(m) => Error::Limit(format!("{at}: {m}")),
        Error::Unsupported(m) => Error::Unsupported(format!("{at}: {m}")),
    }
}
