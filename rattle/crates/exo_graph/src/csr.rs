//! The graph as flat arrays, built once by sorting and never changed.
//!
//! Nodes have dense `u32` ids in three spaces:
//!
//! - **files**, in path order;
//! - **symbols**, file by file, in `local_id` order: the symbol `local_id` of file `f` is
//!   node `file_sym[f] + local_id`. One content at two paths gives two runs of symbols;
//! - **sites** (references as written), file by file, in `local_id` order.
//!
//! Every string (path, language, kind, name, qualified name, signature) is stored once
//! in one table, in byte order, so comparing two string ids compares the strings.
//!
//! Edges go from a site to the definitions it resolved to, in compressed sparse rows:
//! `fwd_off[s]..fwd_off[s + 1]` are the places in `fwd_dst` (symbols, ascending) and
//! `fwd_res` (the tier of each) of the edges out of site `s`. Everything else is derived
//! from those arrays by [`finish`], and is derived again when a graph is decoded:
//! the reverse rows (`rev_off`, `rev_src`: the sites that resolved to a symbol), the
//! sites inside each symbol (`enc_off`, `enc_site`), the symbols by name (`by_name`),
//! and the file-to-file rows in both directions.

use crate::facts::{BlobFacts, BlobId, InputError, Normal, Snapshot, normalise};
use crate::linker::{Edge, Resolver, link_normal};

/// "No value" in a field that holds a string id, a node id, a line or a byte offset.
pub const NONE: u32 = u32::MAX;

/// One file of the snapshot.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FileRec {
    /// String id of the path.
    pub path: u32,
    /// String id of the language, or [`NONE`].
    pub lang: u32,
    /// The content, as the caller named it.
    pub blob: BlobId,
}

/// One definition at one path: a `sym` row.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SymRec {
    pub file: u32,
    /// The enclosing symbol's node id, or [`NONE`].
    pub parent: u32,
    pub kind: u32,
    pub name: u32,
    pub qname: u32,
    /// String id of the signature, or [`NONE`].
    pub signature: u32,
    pub start_line: u32,
    pub end_line: u32,
    pub start_byte: u32,
    pub end_byte: u32,
    /// Byte span of the doc comment, or [`NONE`] twice.
    pub doc_start: u32,
    pub doc_end: u32,
}

/// One reference at one path: a `ref` row, of any kind.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SiteRec {
    pub file: u32,
    /// `ref.local_id`; ascending within a file, with gaps allowed.
    pub local_id: u32,
    pub kind: u32,
    pub name: u32,
    /// The node id of the symbol that contains it, or [`NONE`].
    pub enclosing: u32,
    pub line: u32,
    pub start_byte: u32,
    pub end_byte: u32,
}

/// The arrays a graph is defined by. The rest of a [`Graph`] is computed from them.
pub(crate) struct Primary {
    pub(crate) str_off: Vec<u32>,
    pub(crate) str_text: String,
    pub(crate) files: Vec<FileRec>,
    pub(crate) file_sym: Vec<u32>,
    pub(crate) file_site: Vec<u32>,
    pub(crate) syms: Vec<SymRec>,
    pub(crate) sites: Vec<SiteRec>,
    pub(crate) fwd_off: Vec<u32>,
    pub(crate) fwd_dst: Vec<u32>,
    pub(crate) fwd_res: Vec<u8>,
}

/// The code graph of one snapshot. Immutable; two graphs built from the same facts in
/// any order are equal, array for array.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Graph {
    /// String `i` is `str_text[str_off[i]..str_off[i + 1]]`. Strings ascend strictly.
    pub(crate) str_off: Vec<u32>,
    pub(crate) str_text: String,
    pub(crate) files: Vec<FileRec>,
    /// The symbols of file `f` are nodes `file_sym[f]..file_sym[f + 1]`.
    pub(crate) file_sym: Vec<u32>,
    /// The sites of file `f` are `file_site[f]..file_site[f + 1]`.
    pub(crate) file_site: Vec<u32>,
    pub(crate) syms: Vec<SymRec>,
    pub(crate) sites: Vec<SiteRec>,
    pub(crate) fwd_off: Vec<u32>,
    pub(crate) fwd_dst: Vec<u32>,
    pub(crate) fwd_res: Vec<u8>,
    // Derived.
    /// The sites that resolved to symbol `d` are `rev_src[rev_off[d]..rev_off[d + 1]]`,
    /// ascending.
    pub(crate) rev_off: Vec<u32>,
    pub(crate) rev_src: Vec<u32>,
    /// The sites whose enclosing symbol is `d`, ascending.
    pub(crate) enc_off: Vec<u32>,
    pub(crate) enc_site: Vec<u32>,
    /// Every symbol, by name id and then by node id.
    pub(crate) by_name: Vec<u32>,
    /// The other files that file `f` has an edge into, ascending.
    pub(crate) dep_off: Vec<u32>,
    pub(crate) dep_dst: Vec<u32>,
    /// The other files with an edge into file `f`, ascending.
    pub(crate) use_off: Vec<u32>,
    pub(crate) use_src: Vec<u32>,
    /// The directory number of each file: directories are numbered in name order.
    pub(crate) file_dir: Vec<u32>,
    /// One file of each directory: the first in path order.
    pub(crate) dir_file: Vec<u32>,
}

/// The place of `wanted` in a sorted list of distinct strings.
fn id_of(sorted: &[&str], wanted: &str) -> u32 {
    let mut low = 0;
    let mut high = sorted.len();
    while low < high {
        let mid = low + (high - low) / 2;
        if sorted[mid] < wanted {
            low = mid + 1;
        } else {
            high = mid;
        }
    }
    low as u32
}

fn id_of_option(sorted: &[&str], wanted: Option<&str>) -> u32 {
    match wanted {
        Some(wanted) => id_of(sorted, wanted),
        None => NONE,
    }
}

fn or_none(value: Option<u32>) -> u32 {
    match value {
        Some(value) => value,
        None => NONE,
    }
}

/// `start + local` when that is a node below `end`.
fn node_in(start: u32, end: u32, local: Option<u32>) -> u32 {
    match local {
        Some(local) => match start.checked_add(local) {
            Some(node) => {
                if node < end {
                    node
                } else {
                    NONE
                }
            }
            None => NONE,
        },
        None => NONE,
    }
}

/// Rows from keys: `rows[k]..rows[k + 1]` are the places, in a list sorted by key, of
/// the entries whose key is `k`. `keys` holds each entry's key, all below `count`.
fn offsets(keys: &[u32], count: usize) -> Vec<u32> {
    let mut rows: Vec<u32> = Vec::with_capacity(count + 1);
    let mut k = 0;
    while k <= count {
        rows.push(0);
        k += 1;
    }
    for key in keys {
        let at = *key as usize + 1;
        if at < rows.len() {
            rows[at] += 1;
        }
    }
    let mut k = 1;
    while k < rows.len() {
        rows[k] += rows[k - 1];
        k += 1;
    }
    rows
}

/// A list of pairs sorted by their first part, as rows: for each first part below
/// `count`, the second parts in order.
fn rows_of(pairs: &[(u32, u32)], count: usize) -> (Vec<u32>, Vec<u32>) {
    let mut keys = Vec::with_capacity(pairs.len());
    let mut values = Vec::with_capacity(pairs.len());
    for pair in pairs {
        keys.push(pair.0);
        values.push(pair.1);
    }
    (offsets(&keys, count), values)
}

impl Graph {
    /// Links a snapshot and builds its graph. A pure function of the facts: the order
    /// of the snapshot's entries, of the facts and of the lists inside them changes
    /// nothing.
    pub fn build(snapshot: &Snapshot, facts: &[BlobFacts]) -> Result<Graph, InputError> {
        let normal = normalise(snapshot, facts)?;
        let edges = link_normal(&normal);
        let primary = assemble(&normal, &edges)?;
        Ok(finish(primary))
    }
}

/// Every string of the input, in order, each once.
fn all_strings<'a>(normal: &Normal<'a>) -> Vec<&'a str> {
    let mut all: Vec<&'a str> = Vec::new();
    for file in &normal.files {
        all.push(file.path);
        if let Some(lang) = file.lang {
            all.push(lang);
        }
    }
    // Facts no file of the snapshot uses add no strings: slot by slot, used ones only.
    let mut used: Vec<bool> = Vec::with_capacity(normal.blobs.len());
    for _ in &normal.blobs {
        used.push(false);
    }
    for file in &normal.files {
        if file.slot < used.len() {
            used[file.slot] = true;
        }
    }
    let mut slot = 0;
    while slot < normal.blobs.len() {
        if used[slot] {
            let blob = &normal.blobs[slot];
            for sym in &blob.syms {
                all.push(sym.kind.as_str());
                all.push(sym.name.as_str());
                all.push(sym.qname.as_str());
                if let Some(signature) = &sym.signature {
                    all.push(signature.as_str());
                }
            }
            for reference in &blob.refs {
                all.push(reference.kind.as_str());
                all.push(reference.name.as_str());
            }
        }
        slot += 1;
    }
    all.sort_unstable();
    all.dedup();
    all
}

fn assemble(normal: &Normal<'_>, edges: &[Edge]) -> Result<Primary, InputError> {
    let strings = all_strings(normal);
    if strings.len() > (u32::MAX - 1) as usize {
        return Err(InputError::TooLarge);
    }
    let mut str_off: Vec<u32> = Vec::with_capacity(strings.len() + 1);
    let mut str_text = String::new();
    str_off.push(0);
    for s in &strings {
        str_text.push_str(s);
        if str_text.len() > u32::MAX as usize {
            return Err(InputError::TooLarge);
        }
        str_off.push(str_text.len() as u32);
    }

    let mut files: Vec<FileRec> = Vec::with_capacity(normal.files.len());
    let mut file_sym: Vec<u32> = Vec::with_capacity(normal.files.len() + 1);
    let mut file_site: Vec<u32> = Vec::with_capacity(normal.files.len() + 1);
    let mut syms: Vec<SymRec> = Vec::new();
    let mut sites: Vec<SiteRec> = Vec::new();
    file_sym.push(0);
    file_site.push(0);
    let mut index = 0;
    while index < normal.files.len() {
        let file = &normal.files[index];
        files.push(FileRec {
            path: id_of(&strings, file.path),
            lang: id_of_option(&strings, file.lang),
            blob: file.blob,
        });
        let blob = match normal.blobs.get(file.slot) {
            Some(blob) => blob,
            None => return Err(InputError::TooLarge),
        };
        // `normalise` checked that the totals fit in a `u32`.
        let sym_start = syms.len() as u32;
        let sym_end = (syms.len() + blob.syms.len()) as u32;
        for sym in &blob.syms {
            let signature = match &sym.signature {
                Some(signature) => Some(signature.as_str()),
                None => None,
            };
            syms.push(SymRec {
                file: index as u32,
                parent: node_in(sym_start, sym_end, sym.parent),
                kind: id_of(&strings, &sym.kind),
                name: id_of(&strings, &sym.name),
                qname: id_of(&strings, &sym.qname),
                signature: id_of_option(&strings, signature),
                start_line: sym.start_line,
                end_line: sym.end_line,
                start_byte: sym.start_byte,
                end_byte: sym.end_byte,
                doc_start: or_none(sym.doc_start),
                doc_end: or_none(sym.doc_end),
            });
        }
        for reference in &blob.refs {
            sites.push(SiteRec {
                file: index as u32,
                local_id: reference.local_id,
                kind: id_of(&strings, &reference.kind),
                name: id_of(&strings, &reference.name),
                enclosing: node_in(sym_start, sym_end, reference.enclosing),
                line: reference.line,
                start_byte: reference.start_byte,
                end_byte: reference.end_byte,
            });
        }
        file_sym.push(syms.len() as u32);
        file_site.push(sites.len() as u32);
        index += 1;
    }

    // Sites and edges are both in (file, local_id) order: one pass over each.
    if edges.len() > u32::MAX as usize {
        return Err(InputError::TooLarge);
    }
    let mut fwd_off: Vec<u32> = Vec::with_capacity(sites.len() + 1);
    let mut fwd_dst: Vec<u32> = Vec::with_capacity(edges.len());
    let mut fwd_res: Vec<u8> = Vec::with_capacity(edges.len());
    fwd_off.push(0);
    let mut next = 0;
    for site in &sites {
        let here = (site.file, site.local_id);
        while next < edges.len() && (edges[next].src_file, edges[next].src_ref) < here {
            next += 1;
        }
        while next < edges.len() && (edges[next].src_file, edges[next].src_ref) == here {
            let edge = &edges[next];
            let start = match file_sym.get(edge.dst_file as usize) {
                Some(start) => *start,
                None => NONE,
            };
            let end = match file_sym.get(edge.dst_file as usize + 1) {
                Some(end) => *end,
                None => 0,
            };
            let dst = node_in(start, end, Some(edge.dst_sym));
            if dst != NONE {
                fwd_dst.push(dst);
                fwd_res.push(edge.resolver.tier());
            }
            next += 1;
        }
        fwd_off.push(fwd_dst.len() as u32);
    }
    Ok(Primary {
        str_off,
        str_text,
        files,
        file_sym,
        file_site,
        syms,
        sites,
        fwd_off,
        fwd_dst,
        fwd_res,
    })
}

/// Derives the rest of a graph from the arrays that define it. Those arrays are well
/// formed (the builder made them, or the decoder checked them): every id is in range,
/// every offsets array starts at 0, ascends and ends at its targets' length.
pub(crate) fn finish(p: Primary) -> Graph {
    let sym_count = p.syms.len();
    let file_count = p.files.len();

    // Reverse rows: edges are read in site order, so each row comes out ascending.
    let rev_off = offsets(&p.fwd_dst, sym_count);
    let mut fill: Vec<u32> = Vec::with_capacity(sym_count);
    let mut k = 0;
    while k < sym_count {
        fill.push(rev_off[k]);
        k += 1;
    }
    let mut rev_src: Vec<u32> = Vec::with_capacity(p.fwd_dst.len());
    for _ in &p.fwd_dst {
        rev_src.push(0);
    }
    let mut file_pairs: Vec<(u32, u32)> = Vec::new();
    let mut site = 0;
    while site < p.sites.len() {
        let src_file = p.sites[site].file;
        let mut at = p.fwd_off[site] as usize;
        let end = p.fwd_off[site + 1] as usize;
        while at < end {
            let dst = p.fwd_dst[at] as usize;
            rev_src[fill[dst] as usize] = site as u32;
            fill[dst] += 1;
            let dst_file = p.syms[dst].file;
            if dst_file != src_file {
                file_pairs.push((src_file, dst_file));
            }
            at += 1;
        }
        site += 1;
    }

    // The sites inside each symbol.
    let mut enclosed: Vec<(u32, u32)> = Vec::new();
    let mut site = 0;
    while site < p.sites.len() {
        let enclosing = p.sites[site].enclosing;
        if enclosing != NONE {
            enclosed.push((enclosing, site as u32));
        }
        site += 1;
    }
    enclosed.sort_unstable();
    let (enc_off, enc_site) = rows_of(&enclosed, sym_count);

    let mut named: Vec<(u32, u32)> = Vec::with_capacity(sym_count);
    let mut node = 0;
    while node < sym_count {
        named.push((p.syms[node].name, node as u32));
        node += 1;
    }
    named.sort_unstable();
    let mut by_name: Vec<u32> = Vec::with_capacity(sym_count);
    for pair in &named {
        by_name.push(pair.1);
    }

    // Which files depend on which: one entry per pair of different files.
    file_pairs.sort_unstable();
    file_pairs.dedup();
    let (dep_off, dep_dst) = rows_of(&file_pairs, file_count);
    let mut turned: Vec<(u32, u32)> = Vec::with_capacity(file_pairs.len());
    for pair in &file_pairs {
        turned.push((pair.1, pair.0));
    }
    turned.sort_unstable();
    let (use_off, use_src) = rows_of(&turned, file_count);

    // Directories, numbered in name order.
    let mut in_dirs: Vec<(&str, u32)> = Vec::with_capacity(file_count);
    let mut file = 0;
    while file < file_count {
        let path = string_at(&p.str_off, &p.str_text, p.files[file].path);
        in_dirs.push((dir_of(path), file as u32));
        file += 1;
    }
    in_dirs.sort_unstable();
    let mut file_dir: Vec<u32> = Vec::with_capacity(file_count);
    for _ in &p.files {
        file_dir.push(0);
    }
    let mut dir_file: Vec<u32> = Vec::new();
    let mut k = 0;
    while k < in_dirs.len() {
        if k == 0 || in_dirs[k - 1].0 != in_dirs[k].0 {
            dir_file.push(in_dirs[k].1);
        }
        file_dir[in_dirs[k].1 as usize] = (dir_file.len() - 1) as u32;
        k += 1;
    }

    Graph {
        str_off: p.str_off,
        str_text: p.str_text,
        files: p.files,
        file_sym: p.file_sym,
        file_site: p.file_site,
        syms: p.syms,
        sites: p.sites,
        fwd_off: p.fwd_off,
        fwd_dst: p.fwd_dst,
        fwd_res: p.fwd_res,
        rev_off,
        rev_src,
        enc_off,
        enc_site,
        by_name,
        dep_off,
        dep_dst,
        use_off,
        use_src,
        file_dir,
        dir_file,
    }
}

/// String `id` of a table, or the empty string when there is none.
pub(crate) fn string_at<'a>(offsets: &[u32], text: &'a str, id: u32) -> &'a str {
    let start = match offsets.get(id as usize) {
        Some(start) => *start as usize,
        None => return "",
    };
    let end = match offsets.get(id as usize + 1) {
        Some(end) => *end as usize,
        None => return "",
    };
    match text.get(start..end) {
        Some(s) => s,
        None => "",
    }
}

/// The directory of a path, without a trailing slash; empty for a top-level file.
pub(crate) fn dir_of(path: &str) -> &str {
    let bytes = path.as_bytes();
    let mut at = bytes.len();
    while at > 0 {
        at -= 1;
        if bytes[at] == b'/' {
            return match path.get(..at) {
                Some(dir) => dir,
                None => "",
            };
        }
    }
    ""
}

/// The part `rows[key]..rows[key + 1]` of `values`; empty for a key that has no row.
pub(crate) fn row<'a, T>(offsets: &[u32], values: &'a [T], key: u32) -> &'a [T] {
    let start = match offsets.get(key as usize) {
        Some(start) => *start as usize,
        None => return &[],
    };
    let end = match offsets.get(key as usize + 1) {
        Some(end) => *end as usize,
        None => return &[],
    };
    match values.get(start..end) {
        Some(part) => part,
        None => &[],
    }
}

// ---- Reading a graph ----

impl Graph {
    pub fn file_count(&self) -> u32 {
        self.files.len() as u32
    }

    pub fn symbol_count(&self) -> u32 {
        self.syms.len() as u32
    }

    pub fn site_count(&self) -> u32 {
        self.sites.len() as u32
    }

    pub fn edge_count(&self) -> u32 {
        self.fwd_dst.len() as u32
    }

    pub fn string_count(&self) -> u32 {
        self.str_off.len().saturating_sub(1) as u32
    }

    /// String `id`; empty for [`NONE`] or an id that is not in the table.
    pub fn string(&self, id: u32) -> &str {
        string_at(&self.str_off, &self.str_text, id)
    }

    /// String `id`, or `None` for [`NONE`] and ids not in the table.
    pub fn string_opt(&self, id: u32) -> Option<&str> {
        if id < self.string_count() {
            Some(self.string(id))
        } else {
            None
        }
    }

    /// The id of a string that is in the table.
    pub fn string_id(&self, wanted: &str) -> Option<u32> {
        let mut low: u32 = 0;
        let mut high: u32 = self.string_count();
        while low < high {
            let mid = low + (high - low) / 2;
            if self.string(mid) < wanted {
                low = mid + 1;
            } else {
                high = mid;
            }
        }
        if low < self.string_count() && self.string(low) == wanted {
            Some(low)
        } else {
            None
        }
    }

    pub fn file(&self, file: u32) -> Option<&FileRec> {
        self.files.get(file as usize)
    }

    pub fn symbol(&self, symbol: u32) -> Option<&SymRec> {
        self.syms.get(symbol as usize)
    }

    pub fn site(&self, site: u32) -> Option<&SiteRec> {
        self.sites.get(site as usize)
    }

    /// The path of a file; empty when there is no such file.
    pub fn path(&self, file: u32) -> &str {
        match self.files.get(file as usize) {
            Some(rec) => self.string(rec.path),
            None => "",
        }
    }

    /// The file at a path. Files are in path order and so are their path ids.
    pub fn file_by_path(&self, path: &str) -> Option<u32> {
        let wanted = self.string_id(path)?;
        let mut low = 0;
        let mut high = self.files.len();
        while low < high {
            let mid = low + (high - low) / 2;
            if self.files[mid].path < wanted {
                low = mid + 1;
            } else {
                high = mid;
            }
        }
        match self.files.get(low) {
            Some(rec) => {
                if rec.path == wanted {
                    Some(low as u32)
                } else {
                    None
                }
            }
            None => None,
        }
    }

    /// The symbols of a file: node ids from the first to before the second.
    pub fn file_symbols(&self, file: u32) -> (u32, u32) {
        bounds(&self.file_sym, file)
    }

    /// The sites of a file: ids from the first to before the second.
    pub fn file_sites(&self, file: u32) -> (u32, u32) {
        bounds(&self.file_site, file)
    }

    /// The `local_id` a symbol has in its file's content.
    pub fn symbol_local_id(&self, symbol: u32) -> Option<u32> {
        let rec = self.syms.get(symbol as usize)?;
        let start = *self.file_sym.get(rec.file as usize)?;
        symbol.checked_sub(start)
    }

    /// The edges out of a site: the definitions it resolved to, ascending, and for each
    /// how it was found.
    pub fn site_edges(&self, site: u32) -> (&[u32], &[u8]) {
        (
            row(&self.fwd_off, &self.fwd_dst, site),
            row(&self.fwd_off, &self.fwd_res, site),
        )
    }

    /// The sites that resolved to a symbol, ascending.
    pub fn sites_to(&self, symbol: u32) -> &[u32] {
        row(&self.rev_off, &self.rev_src, symbol)
    }

    /// The sites directly inside a symbol, ascending.
    pub fn sites_in(&self, symbol: u32) -> &[u32] {
        row(&self.enc_off, &self.enc_site, symbol)
    }

    /// How the edge from a site to a symbol was found, when there is one.
    pub fn resolver(&self, site: u32, symbol: u32) -> Option<Resolver> {
        let (targets, tiers) = self.site_edges(site);
        let mut k = 0;
        while k < targets.len() {
            if targets[k] == symbol {
                return match tiers.get(k) {
                    Some(tier) => Resolver::from_tier(*tier),
                    None => None,
                };
            }
            k += 1;
        }
        None
    }
}

fn bounds(offsets: &[u32], key: u32) -> (u32, u32) {
    let start = match offsets.get(key as usize) {
        Some(start) => *start,
        None => return (0, 0),
    };
    match offsets.get(key as usize + 1) {
        Some(end) => (start, *end),
        None => (0, 0),
    }
}
