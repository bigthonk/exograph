//! What the `symbol` and `map` tools, and the decoration of search hits, read from a
//! shard. Every function answers for one repository at one tracked head and returns
//! contract types in contract order (section 3.2): depth, then path and line ascending,
//! with further keys so the order is total. No integer id leaves this file.
//!
//! Callers and callees are followed breadth-first in application code, one indexed
//! lookup per node, with these bounds:
//!
//! - at most [`MAX_DEPTH`] hops (the tool's own maximum);
//! - at most `max(limit, MIN_FAN_OUT)` edges read per node, the first in contract order;
//! - at most [`MAX_FRONTIER`] definitions walked from at the first hop;
//! - at a later hop, every symbol the hop before reached: there are fewer of them than
//!   `limit`, or the walk would have stopped, so [`MAX_FRONTIER`] only bounds a walk
//!   whose `limit` is smaller than it, which it cannot cut;
//! - the walk stops after the hop that fills `limit`, since deeper edges sort later.

use std::collections::{BTreeSet, HashMap};

use rusqlite::{Connection, OptionalExtension};

use super::SymbolQuery;
use super::detect::{basename, dirname};
use crate::error::{Error, Result};
use crate::mcp::types::{
    CodeLoc, EdgeKind, Extracted, LangBytes, Lines, ModuleDegree, Route, SymbolEdge, SymbolInfo,
};
use crate::store::{Head, RepoView};
use crate::util::PathGlob;

/// The deepest walk `callers` and `callees` make.
pub const MAX_DEPTH: u32 = 5;
/// Edges read per node are never fewer than this, whatever the limit.
pub const MIN_FAN_OUT: usize = 64;
/// Definitions a walk starts from. A later hop goes on from `max(limit, MAX_FRONTIER)`
/// symbols at most.
pub const MAX_FRONTIER: usize = 1024;
/// Prototypes or definitions a walk steps to from the other half of one C or C++
/// function ([`At::counterparts`]).
pub const MAX_COUNTERPARTS: usize = 16;

/// Where file contents come from, for the `text` of a detailed edge and for manifests
/// that name entry points. A `RepoView` reads them from its mirror.
pub(crate) trait Blobs {
    fn bytes(&self, blob_id: i64) -> Option<Vec<u8>>;
}

impl Blobs for RepoView {
    fn bytes(&self, blob_id: i64) -> Option<Vec<u8>> {
        let oid = crate::store::blob_oid(&self.conn, blob_id).ok()?;
        self.mirror.blob(&oid).ok()
    }
}

/// One repository at one head.
pub(crate) struct At<'a> {
    pub conn: &'a Connection,
    pub repo: &'a str,
    pub head: &'a Head,
    pub blobs: &'a dyn Blobs,
}

impl<'a> At<'a> {
    pub(crate) fn of(view: &'a RepoView, head: &'a Head) -> At<'a> {
        At {
            conn: &view.conn,
            repo: &view.repo_id,
            head,
            blobs: view,
        }
    }

    fn loc(&self, path: &str, lines: Option<Lines>, symbol: Option<String>) -> CodeLoc {
        CodeLoc {
            repo: self.repo.to_string(),
            path: path.to_string(),
            commit: self.head.commit,
            lines,
            symbol,
        }
    }
}

/// A definition at a path of the head's tree.
#[derive(Clone, Debug)]
struct Def {
    tree_id: i64,
    blob_id: i64,
    local_id: u32,
    path: String,
    parent: Option<u32>,
    kind: String,
    name: String,
    qname: String,
    lines: Lines,
    signature: Option<String>,
}

const DEF_COLUMNS: &str = "t.id, t.blob_id, s.local_id, t.path, s.parent, s.kind, s.name, s.qname,
                           s.start_line, s.end_line, s.signature";

fn def_row(r: &rusqlite::Row<'_>) -> rusqlite::Result<Def> {
    Ok(Def {
        tree_id: r.get(0)?,
        blob_id: r.get(1)?,
        local_id: r.get(2)?,
        path: r.get(3)?,
        parent: r.get(4)?,
        kind: r.get(5)?,
        name: r.get(6)?,
        qname: r.get(7)?,
        lines: [r.get(8)?, r.get(9)?],
        signature: r.get(10)?,
    })
}

/// A name as a caller may write it, in the form `sym.qname` has: `A::b` and `A.b` are
/// both `A.b`.
fn normal_name(name: &str) -> String {
    name.trim()
        .replace("::", ".")
        .replace("->", ".")
        .trim_matches('.')
        .to_string()
}

fn in_dir(path: &str, dir: Option<&str>) -> bool {
    match dir.map(|d| d.trim_matches('/')) {
        None | Some("") => true,
        Some(dir) => {
            path == dir
                || path
                    .strip_prefix(dir)
                    .is_some_and(|rest| rest.starts_with('/'))
        }
    }
}

impl At<'_> {
    /// The definitions a query names, in path and line order, before any limit.
    fn find(&self, query: &SymbolQuery) -> Result<Vec<Def>> {
        let wanted = normal_name(&query.name);
        if wanted.is_empty() {
            return Err(Error::invalid("name", "a symbol name is needed"));
        }
        let last = wanted.rsplit('.').next().unwrap_or(&wanted);
        let mut stmt = self.conn.prepare_cached(&format!(
            "SELECT {DEF_COLUMNS} FROM sym s JOIN tree t ON t.blob_id = s.blob_id
             WHERE s.name = ?1 AND t.ref_id = ?2
             ORDER BY t.path, s.start_line, s.local_id"
        ))?;
        let rows = stmt.query_map((last, self.head.ref_id), def_row)?;
        let glob = query.path.as_deref().map(PathGlob::new);
        let mut found = Vec::new();
        for row in rows {
            let def = row?;
            // A qualified name matches the whole qualified name or its tail.
            let named = wanted == def.name
                || def.qname == wanted
                || def.qname.ends_with(&format!(".{wanted}"));
            let kind_ok = query.kinds.is_empty() || query.kinds.contains(&def.kind);
            let path_ok = glob.as_ref().is_none_or(|glob| glob.matches(&def.path));
            if named && kind_ok && path_ok {
                found.push(def);
            }
        }
        Ok(found)
    }

    /// The other half of a C or C++ function that is declared in one place and defined
    /// in another: for a prototype, the definitions with a body; for a definition, its
    /// prototypes. They have the same qualified name and kind at this head.
    ///
    /// A call is bound to the prototype in the included header, which calls nothing,
    /// while the definition is another symbol. A walk that did not step from one to the
    /// other ended at every public function of a C project.
    ///
    /// A prototype is told from a definition by its signature, which keeps the `;`.
    /// When a prototype has a definition in its own file, that one is meant; otherwise
    /// every definition of the name in the repository, since nothing says which
    /// translation unit is linked.
    fn counterparts(&self, def: &Def) -> Result<Vec<Def>> {
        if !matches!(def.kind.as_str(), "function" | "method") {
            return Ok(Vec::new());
        }
        let is_prototype = |d: &Def| d.signature.as_deref().is_some_and(|s| s.ends_with(';'));
        let mut stmt = self.conn.prepare_cached(&format!(
            "SELECT {DEF_COLUMNS} FROM sym s
             JOIN tree t ON t.blob_id = s.blob_id
             JOIN blob b ON b.id = s.blob_id
             WHERE s.name = ?1 AND s.kind = ?2 AND s.qname = ?3 AND t.ref_id = ?4
               AND b.lang IN ('c', 'cpp')
               AND EXISTS (SELECT 1 FROM blob own WHERE own.id = ?5 AND own.lang IN ('c', 'cpp'))
             ORDER BY t.path, s.start_line, s.local_id
             LIMIT ?6"
        ))?;
        let rows = stmt.query_map(
            (
                &def.name,
                &def.kind,
                &def.qname,
                self.head.ref_id,
                def.blob_id,
                MAX_COUNTERPARTS as i64 + 1,
            ),
            def_row,
        )?;
        let wanted_prototype = !is_prototype(def);
        let mut found: Vec<Def> = Vec::new();
        for row in rows {
            let other = row?;
            if (other.tree_id, other.local_id) != (def.tree_id, def.local_id)
                && is_prototype(&other) == wanted_prototype
            {
                found.push(other);
            }
        }
        if !wanted_prototype && found.iter().any(|d| d.path == def.path) {
            found.retain(|d| d.path == def.path);
        }
        found.truncate(MAX_COUNTERPARTS);
        Ok(found)
    }

    fn def(&self, tree_id: i64, local_id: u32) -> Result<Option<Def>> {
        Ok(self
            .conn
            .prepare_cached(&format!(
                "SELECT {DEF_COLUMNS} FROM tree t JOIN sym s ON s.blob_id = t.blob_id
                 WHERE t.id = ?1 AND s.local_id = ?2"
            ))?
            .query_row((tree_id, local_id), def_row)
            .optional()?)
    }

    fn qname_of(&self, blob_id: i64, local_id: u32) -> Result<Option<String>> {
        Ok(self
            .conn
            .prepare_cached("SELECT qname FROM sym WHERE blob_id = ?1 AND local_id = ?2")?
            .query_row((blob_id, local_id), |r| r.get(0))
            .optional()?)
    }

    /// Resolved references to a definition, and the strongest tier among them.
    fn ref_count(&self, tree_id: i64, local_id: u32) -> Result<(u64, Option<u8>)> {
        Ok(self
            .conn
            .prepare_cached(
                // Without the hint the planner walks every edge of the ref through the
                // primary key; `edge_dst` is in the contract DDL.
                "SELECT count(*), min(tier) FROM edge INDEXED BY edge_dst
                 WHERE ref_id = ?1 AND dst_tree = ?2 AND dst_sym = ?3",
            )?
            .query_row((self.head.ref_id, tree_id, local_id), |r| {
                Ok((r.get::<_, i64>(0)? as u64, r.get(1)?))
            })?)
    }

    fn info(&self, def: &Def, detailed: bool) -> Result<SymbolInfo> {
        let mut info = SymbolInfo {
            loc: self.loc(&def.path, Some(def.lines), Some(def.qname.clone())),
            kind: def.kind.clone(),
            name: def.name.clone(),
            signature: None,
            parent: None,
            refs: None,
        };
        if detailed {
            info.signature = def.signature.clone();
            info.parent = match def.parent {
                Some(parent) => self.qname_of(def.blob_id, parent)?,
                None => None,
            };
            info.refs = Some(self.ref_count(def.tree_id, def.local_id)?.0);
        }
        Ok(info)
    }

    pub(crate) fn definitions(&self, query: &SymbolQuery) -> Result<Vec<SymbolInfo>> {
        self.find(query)?
            .iter()
            .take(query.limit)
            .map(|def| self.info(def, query.detailed))
            .collect()
    }

    fn file(&self, path: &str) -> Result<(i64, i64)> {
        self.conn
            .prepare_cached("SELECT id, blob_id FROM tree WHERE ref_id = ?1 AND path = ?2")?
            .query_row((self.head.ref_id, path), |r| Ok((r.get(0)?, r.get(1)?)))
            .optional()?
            .ok_or_else(|| {
                Error::not_found(format!(
                    "{} has no file {path} at {}",
                    self.repo, self.head.ref_name
                ))
            })
    }

    /// The symbols of one file whose spans touch `lines` (all of them without), in file
    /// order.
    fn file_symbols(&self, path: &str, lines: Option<Lines>) -> Result<Vec<Def>> {
        let (tree_id, _) = self.file(path)?;
        let [first, last] = lines.unwrap_or([0, u32::MAX]);
        let mut stmt = self.conn.prepare_cached(&format!(
            "SELECT {DEF_COLUMNS} FROM tree t JOIN sym s ON s.blob_id = t.blob_id
             WHERE t.id = ?1 AND s.start_line <= ?3 AND s.end_line >= ?2
             ORDER BY s.local_id"
        ))?;
        let rows = stmt.query_map((tree_id, first, last), def_row)?;
        Ok(rows.collect::<rusqlite::Result<_>>()?)
    }

    pub(crate) fn outline(&self, path: &str, detailed: bool) -> Result<Vec<SymbolInfo>> {
        self.file_symbols(path, None)?
            .iter()
            .map(|def| self.info(def, detailed))
            .collect()
    }

    pub(crate) fn symbols_in_span(
        &self,
        path: &str,
        lines: Lines,
        detailed: bool,
    ) -> Result<Vec<SymbolInfo>> {
        if lines[0] == 0 || lines[0] > lines[1] {
            return Err(Error::invalid("lines", "lines are [first, last], from 1"));
        }
        self.file_symbols(path, Some(lines))?
            .iter()
            .map(|def| self.info(def, detailed))
            .collect()
    }

    pub(crate) fn enclosing_symbol(
        &self,
        path: &str,
        line: u32,
    ) -> Result<Option<EnclosingSymbol>> {
        // The innermost: the shortest span that holds the line, the later one on a tie.
        let innermost = self
            .file_symbols(path, Some([line, line]))?
            .into_iter()
            .min_by_key(|def| (def.lines[1] - def.lines[0], std::cmp::Reverse(def.local_id)));
        let Some(def) = innermost else {
            return Ok(None);
        };
        let (refs, tier) = self.ref_count(def.tree_id, def.local_id)?;
        Ok(Some(EnclosingSymbol {
            symbol: def.qname,
            kind: def.kind,
            lines: def.lines,
            signature: def.signature,
            refs,
            tier,
        }))
    }
}

/// The symbol around a line, with what search needs to decorate a hit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct EnclosingSymbol {
    /// Its qualified name, as in `CodeLoc.symbol`.
    pub symbol: String,
    pub kind: String,
    pub lines: Lines,
    pub signature: Option<String>,
    /// Resolved references to it at this head.
    pub refs: u64,
    /// The strongest (lowest) tier among those references; `None` when there are none.
    pub tier: Option<u8>,
}

// ---------------------------------------------------------------------------
// Edges
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Direction {
    /// Edges into a definition: who refers to it.
    In,
    /// Call edges out of a definition: what it calls.
    Out,
}

/// One edge with what orders it and what the walk continues from.
struct Found {
    edge: SymbolEdge,
    /// Byte offset of the reference: the order of two references on one line.
    start_byte: u32,
    /// The blob that holds the reference, for its text.
    src_blob: i64,
    /// The definition on the far side: the caller, or the callee.
    next: Option<(i64, u32)>,
}

impl Found {
    /// What a caller can tell two edges apart by, the depth aside.
    fn identity(&self) -> String {
        let e = &self.edge;
        format!(
            "{}\0{:?}\0{:?}\0{}\0{:?}\0{:?}\0{:?}\0{}\0{}",
            e.from.path,
            e.from.lines,
            e.from.symbol,
            e.to.path,
            e.to.lines,
            e.to.symbol,
            e.kind,
            e.resolver,
            e.tier
        )
    }

    fn order(&self) -> (u32, &str, u32, u32, &str, u32, Option<&str>) {
        let e = &self.edge;
        (
            e.depth,
            e.from.path.as_str(),
            e.from.lines.map(|l| l[0]).unwrap_or(0),
            self.start_byte,
            e.to.path.as_str(),
            e.to.lines.map(|l| l[0]).unwrap_or(0),
            e.to.symbol.as_deref(),
        )
    }
}

/// The query for the edges out of one definition: the references whose enclosing symbol
/// it is, each joined to the edges resolved from it.
///
/// Parameters: the ref id, the definition's tree id, its blob id, its local id, the cap.
///
/// `CROSS JOIN` fixes the order of the first two tables: the references inside the
/// symbol first, found through `ref_enclosing` (an index the link step adds), then one
/// primary-key lookup in `edge` per reference. Left to itself the planner starts from
/// `edge` with only `(ref_id, src_tree)` bound, which reads every edge of the symbol's
/// file for every symbol walked: 35,853 edges per symbol in one file of the first real
/// repository measured. Without the index (a shard linked by an older build) the same
/// statement reads the file's references through the primary key instead, and gives the
/// same rows.
fn out_edges_sql(kind_filter: &str) -> String {
    format!(
        "SELECT e.kind, e.resolver, e.tier, dt.id, dt.path, s.local_id, s.qname,
                s.start_line, s.end_line, r.line, r.start_byte
         FROM ref r
         CROSS JOIN edge e ON e.ref_id = ?1 AND e.src_tree = ?2 AND e.src_ref = r.local_id
         JOIN tree dt ON dt.id = e.dst_tree
         JOIN sym s ON s.blob_id = dt.blob_id AND s.local_id = e.dst_sym
         WHERE r.blob_id = ?3 AND r.enclosing = ?4 {kind_filter}
         ORDER BY r.line, r.start_byte, dt.path, s.start_line, s.local_id
         LIMIT ?5"
    )
}

impl At<'_> {
    /// The edges at one definition, at most `cap`, the first in contract order.
    fn edges_at(
        &self,
        def: &Def,
        direction: Direction,
        calls_only: bool,
        depth: u32,
        cap: usize,
    ) -> Result<Vec<Found>> {
        let kind_filter = if calls_only {
            "AND e.kind = 'call'"
        } else {
            ""
        };
        let mut found = Vec::new();
        match direction {
            Direction::In => {
                let mut stmt = self.conn.prepare_cached(&format!(
                    "SELECT e.kind, e.resolver, e.tier, st.id, st.path, st.blob_id,
                            r.line, r.start_byte, r.enclosing
                     FROM edge e INDEXED BY edge_dst
                     JOIN tree st ON st.id = e.src_tree
                     JOIN ref r ON r.blob_id = st.blob_id AND r.local_id = e.src_ref
                     WHERE e.ref_id = ?1 AND e.dst_tree = ?2 AND e.dst_sym = ?3 {kind_filter}
                     ORDER BY st.path, r.line, r.start_byte
                     LIMIT ?4"
                ))?;
                let mut rows =
                    stmt.query((self.head.ref_id, def.tree_id, def.local_id, cap as i64))?;
                while let Some(r) = rows.next()? {
                    let kind: String = r.get(0)?;
                    let src_tree: i64 = r.get(3)?;
                    let src_path: String = r.get(4)?;
                    let src_blob: i64 = r.get(5)?;
                    let line: u32 = r.get(6)?;
                    let enclosing: Option<u32> = r.get(8)?;
                    let symbol = match enclosing {
                        Some(local) => self.qname_of(src_blob, local)?,
                        None => None,
                    };
                    found.push(Found {
                        edge: SymbolEdge {
                            provenance: Extracted::Extracted,
                            resolver: r.get(1)?,
                            tier: r.get(2)?,
                            from: self.loc(&src_path, Some([line, line]), symbol),
                            to: self.loc(&def.path, Some(def.lines), Some(def.qname.clone())),
                            kind: EdgeKind::parse(&kind).unwrap_or(EdgeKind::Call),
                            depth,
                            text: None,
                            cut: None,
                        },
                        start_byte: r.get(7)?,
                        src_blob,
                        next: enclosing.map(|local| (src_tree, local)),
                    });
                }
            }
            Direction::Out => {
                let mut stmt = self.conn.prepare_cached(&out_edges_sql(kind_filter))?;
                let mut rows = stmt.query((
                    self.head.ref_id,
                    def.tree_id,
                    def.blob_id,
                    def.local_id,
                    cap as i64,
                ))?;
                while let Some(r) = rows.next()? {
                    let kind: String = r.get(0)?;
                    let dst_tree: i64 = r.get(3)?;
                    let dst_path: String = r.get(4)?;
                    let dst_local: u32 = r.get(5)?;
                    let line: u32 = r.get(9)?;
                    found.push(Found {
                        edge: SymbolEdge {
                            provenance: Extracted::Extracted,
                            resolver: r.get(1)?,
                            tier: r.get(2)?,
                            from: self.loc(&def.path, Some([line, line]), Some(def.qname.clone())),
                            to: self.loc(&dst_path, Some([r.get(7)?, r.get(8)?]), Some(r.get(6)?)),
                            kind: EdgeKind::parse(&kind).unwrap_or(EdgeKind::Call),
                            depth,
                            text: None,
                            cut: None,
                        },
                        start_byte: r.get(10)?,
                        src_blob: def.blob_id,
                        next: Some((dst_tree, dst_local)),
                    });
                }
            }
        }
        Ok(found)
    }

    /// Breadth-first from the definitions `query` names.
    fn walk(
        &self,
        query: &SymbolQuery,
        direction: Direction,
        calls_only: bool,
    ) -> Result<Vec<SymbolEdge>> {
        let max_depth = if calls_only {
            query.depth.clamp(1, MAX_DEPTH)
        } else {
            1
        };
        let fan_out = query.limit.max(MIN_FAN_OUT);
        // A hop is followed only while fewer than `limit` edges were found, so it
        // reached fewer than `limit` symbols. Capping the next hop at MAX_FRONTIER
        // alone left out symbols of a walk asked for more than MAX_FRONTIER edges: a
        // caller that pages deep into a list would lose edges with no sign of it.
        let hop_cap = query.limit.max(MAX_FRONTIER);
        let mut frontier = self.find(query)?;
        frontier.truncate(MAX_FRONTIER);
        let mut seen: BTreeSet<(i64, u32)> =
            frontier.iter().map(|d| (d.tree_id, d.local_id)).collect();
        if calls_only {
            // A function named with a `path` is one half of a declared and defined
            // pair; the calls are bound to the other half.
            for def in frontier.clone() {
                for other in self.counterparts(&def)? {
                    if frontier.len() < MAX_FRONTIER && seen.insert((other.tree_id, other.local_id))
                    {
                        frontier.push(other);
                    }
                }
            }
        }
        let mut all: Vec<Found> = Vec::new();
        let mut listed: BTreeSet<String> = BTreeSet::new();
        for depth in 1..=max_depth {
            let mut level: Vec<Found> = Vec::new();
            for def in &frontier {
                level.extend(self.edges_at(def, direction, calls_only, depth, fan_out)?);
            }
            level.sort_by(|a, b| a.order().cmp(&b.order()));
            // Two references to one definition on one line (`one() + one()`) would be
            // two edges alike in every field: the first stands for both.
            level.retain(|found| listed.insert(found.identity()));
            // The next hop starts from what this one reached, in the order it was reached.
            let mut next: Vec<Def> = Vec::new();
            if depth < max_depth && all.len() + level.len() < query.limit {
                for found in &level {
                    if next.len() >= hop_cap {
                        break;
                    }
                    if let Some(key) = found.next
                        && seen.insert(key)
                        && let Some(def) = self.def(key.0, key.1)?
                    {
                        for other in self.counterparts(&def)? {
                            if seen.insert((other.tree_id, other.local_id)) {
                                next.push(other);
                            }
                        }
                        next.push(def);
                    }
                }
            }
            all.extend(level);
            if next.is_empty() {
                break;
            }
            frontier = next;
        }
        all.truncate(query.limit);
        if query.detailed {
            // Each file is read once and its line starts found once: many edges start
            // in one file, and finding a line by counting from the top for each of
            // them was most of the time of a detailed call on a large file.
            let mut texts: HashMap<i64, Option<FileLines>> = HashMap::new();
            for found in &mut all {
                let file = texts
                    .entry(found.src_blob)
                    .or_insert_with(|| self.blobs.bytes(found.src_blob).map(FileLines::new));
                let line = found.edge.from.lines.map(|l| l[0]).unwrap_or(0);
                found.edge.text = file.as_ref().and_then(|f| f.line(line));
            }
        }
        Ok(all.into_iter().map(|f| f.edge).collect())
    }

    pub(crate) fn references(&self, query: &SymbolQuery) -> Result<Vec<SymbolEdge>> {
        self.walk(query, Direction::In, false)
    }

    pub(crate) fn callers(&self, query: &SymbolQuery) -> Result<Vec<SymbolEdge>> {
        self.walk(query, Direction::In, true)
    }

    pub(crate) fn callees(&self, query: &SymbolQuery) -> Result<Vec<SymbolEdge>> {
        self.walk(query, Direction::Out, true)
    }
}

/// Line `line` (from 1) of a file content, without its line break, found by counting
/// from the top: the plain reading that [`FileLines`] is tested against.
#[cfg(test)]
fn line_text(bytes: &[u8], line: u32) -> Option<String> {
    let raw = bytes
        .split(|b| *b == b'\n')
        .nth(line.checked_sub(1)? as usize)?;
    let raw = raw.strip_suffix(b"\r").unwrap_or(raw);
    Some(String::from_utf8_lossy(raw).into_owned())
}

/// A file content with the offset at which each of its lines starts, so that any number
/// of lines can be taken from it at the cost of one pass.
struct FileLines {
    bytes: Vec<u8>,
    /// Offset of the first byte of each line; the first is 0. A content that ends in a
    /// line break has one more, empty, line after it, as `split` has.
    starts: Vec<usize>,
}

impl FileLines {
    fn new(bytes: Vec<u8>) -> FileLines {
        let mut starts = vec![0];
        starts.extend(
            bytes
                .iter()
                .enumerate()
                .filter(|(_, b)| **b == b'\n')
                .map(|(at, _)| at + 1),
        );
        FileLines { bytes, starts }
    }

    /// Line `line` (from 1), without its line break.
    fn line(&self, line: u32) -> Option<String> {
        let index = line.checked_sub(1)? as usize;
        let start = *self.starts.get(index)?;
        let end = match self.starts.get(index + 1) {
            Some(next) => next - 1,
            None => self.bytes.len(),
        };
        let raw = self.bytes.get(start..end)?;
        let raw = raw.strip_suffix(b"\r").unwrap_or(raw);
        Some(String::from_utf8_lossy(raw).into_owned())
    }
}

/// The value of `SymbolResult.exhaustive` for a list of edges: true only if every edge
/// is tier 1. No resolver in this build is tier 1, and an empty list proves nothing, so
/// it is false for both.
pub fn exhaustive(edges: &[SymbolEdge]) -> bool {
    !edges.is_empty() && edges.iter().all(|edge| edge.tier == 1)
}

// ---------------------------------------------------------------------------
// The map tool
// ---------------------------------------------------------------------------

impl At<'_> {
    /// Files by the number of other files with a resolved reference into them.
    pub(crate) fn top_modules(&self, dir: Option<&str>, limit: usize) -> Result<Vec<ModuleDegree>> {
        let mut stmt = self.conn.prepare_cached(
            "SELECT dt.path, count(DISTINCT e.src_tree) AS n
             FROM edge e JOIN tree dt ON dt.id = e.dst_tree
             WHERE e.ref_id = ?1 AND e.src_tree <> e.dst_tree
             GROUP BY e.dst_tree ORDER BY n DESC, dt.path ASC",
        )?;
        let rows = stmt.query_map([self.head.ref_id], |r| {
            Ok(ModuleDegree {
                path: r.get(0)?,
                in_degree: r.get::<_, i64>(1)? as u64,
            })
        })?;
        let mut found = Vec::new();
        for row in rows {
            if found.len() >= limit {
                break;
            }
            let row = row?;
            if in_dir(&row.path, dir) {
                found.push(row);
            }
        }
        Ok(found)
    }

    /// Bytes per language, largest first. Files with no recognised language are left out.
    pub(crate) fn languages(&self, dir: Option<&str>) -> Result<Vec<LangBytes>> {
        let mut stmt = self.conn.prepare_cached(
            "SELECT t.path, b.lang, b.bytes FROM tree t JOIN blob b ON b.id = t.blob_id
             WHERE t.ref_id = ?1 AND b.lang IS NOT NULL",
        )?;
        let rows = stmt.query_map([self.head.ref_id], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, i64>(2)? as u64,
            ))
        })?;
        let mut totals: HashMap<String, u64> = HashMap::new();
        for row in rows {
            let (path, lang, bytes) = row?;
            if in_dir(&path, dir) {
                *totals.entry(lang).or_default() += bytes;
            }
        }
        let mut found: Vec<LangBytes> = totals
            .into_iter()
            .map(|(lang, bytes)| LangBytes { lang, bytes })
            .collect();
        found.sort_by(|a, b| b.bytes.cmp(&a.bytes).then_with(|| a.lang.cmp(&b.lang)));
        Ok(found)
    }

    /// Files that a manifest parser found packages in, in path order.
    pub(crate) fn manifests(&self, dir: Option<&str>) -> Result<Vec<CodeLoc>> {
        let mut stmt = self.conn.prepare_cached(
            "SELECT t.path FROM tree t
             WHERE t.ref_id = ?1 AND EXISTS (SELECT 1 FROM dep d WHERE d.blob_id = t.blob_id)
             ORDER BY t.path",
        )?;
        let rows = stmt.query_map([self.head.ref_id], |r| r.get::<_, String>(0))?;
        let mut found = Vec::new();
        for path in rows {
            let path = path?;
            if in_dir(&path, dir) {
                found.push(self.loc(&path, None, None));
            }
        }
        Ok(found)
    }

    /// Provided routes and rpcs, in path and file order.
    pub(crate) fn routes(&self, dir: Option<&str>) -> Result<Vec<Route>> {
        let mut stmt = self.conn.prepare_cached(
            "SELECT t.path, a.name, a.method, a.line, s.qname
             FROM tree t JOIN api a ON a.blob_id = t.blob_id
             LEFT JOIN sym s ON s.blob_id = a.blob_id AND s.local_id = a.sym
             WHERE t.ref_id = ?1 AND a.role = 'provides'
             ORDER BY t.path, a.local_id",
        )?;
        let mut rows = stmt.query([self.head.ref_id])?;
        let mut found = Vec::new();
        while let Some(r) = rows.next()? {
            let path: String = r.get(0)?;
            if !in_dir(&path, dir) {
                continue;
            }
            let line: Option<u32> = r.get(3)?;
            found.push(Route {
                name: r.get(1)?,
                method: r.get(2)?,
                loc: self.loc(&path, line.map(|l| [l, l]), r.get(4)?),
            });
        }
        Ok(found)
    }

    /// Where execution starts: `main` functions, `__main__.py` files, and the `bin` and
    /// `main` files a `package.json` names. In path and line order.
    pub(crate) fn entry_points(&self, dir: Option<&str>) -> Result<Vec<CodeLoc>> {
        let mut found: BTreeSet<(String, u32, u32, String)> = BTreeSet::new();
        {
            let mut stmt = self.conn.prepare_cached(
                "SELECT t.path, b.lang, s.kind, s.qname, s.start_line, s.end_line, s.signature
                 FROM sym s JOIN tree t ON t.blob_id = s.blob_id JOIN blob b ON b.id = t.blob_id
                 WHERE s.name IN ('main', 'Main') AND t.ref_id = ?1",
            )?;
            let mut rows = stmt.query([self.head.ref_id])?;
            while let Some(r) = rows.next()? {
                let path: String = r.get(0)?;
                let lang: Option<String> = r.get(1)?;
                let kind: String = r.get(2)?;
                let qname: String = r.get(3)?;
                let signature: Option<String> = r.get(6)?;
                let is_static = signature.as_deref().is_some_and(|s| s.contains("static"));
                let is_entry = match lang.as_deref() {
                    Some("java") => kind == "method" && qname.ends_with(".main") && is_static,
                    Some("c_sharp") => kind == "method" && qname.ends_with(".Main") && is_static,
                    Some(_) => kind == "function" && qname == "main",
                    None => false,
                };
                if is_entry && in_dir(&path, dir) {
                    found.insert((path, r.get(4)?, r.get(5)?, qname));
                }
            }
        }
        {
            let mut stmt = self.conn.prepare_cached(
                "SELECT t.path, t.blob_id FROM tree t WHERE t.ref_id = ?1
                 AND (t.path = '__main__.py' OR t.path LIKE '%/__main__.py'
                      OR t.path = 'package.json' OR t.path LIKE '%/package.json')
                 ORDER BY t.path",
            )?;
            let rows = stmt.query_map([self.head.ref_id], |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?))
            })?;
            for row in rows {
                let (path, blob_id) = row?;
                if basename(&path) == "__main__.py" {
                    if in_dir(&path, dir) {
                        found.insert((path, 0, 0, String::new()));
                    }
                    continue;
                }
                let Some(bytes) = self.blobs.bytes(blob_id) else {
                    continue;
                };
                for target in package_json_entries(&bytes) {
                    let Some(target) = join_path(dirname(&path), &target) else {
                        continue;
                    };
                    if in_dir(&target, dir) && self.file(&target).is_ok() {
                        found.insert((target, 0, 0, String::new()));
                    }
                }
            }
        }
        Ok(found
            .into_iter()
            .map(|(path, first, last, qname)| {
                if first == 0 {
                    self.loc(&path, None, None)
                } else {
                    self.loc(&path, Some([first, last]), Some(qname))
                }
            })
            .collect())
    }
}

/// The files a `package.json` starts from: `main`, and `bin` as a string or a map.
fn package_json_entries(bytes: &[u8]) -> Vec<String> {
    let Ok(serde_json::Value::Object(doc)) = serde_json::from_slice::<serde_json::Value>(bytes)
    else {
        return Vec::new();
    };
    let mut found = Vec::new();
    if let Some(main) = doc.get("main").and_then(|v| v.as_str()) {
        found.push(main.to_string());
    }
    match doc.get("bin") {
        Some(serde_json::Value::String(bin)) => found.push(bin.clone()),
        Some(serde_json::Value::Object(bins)) => {
            found.extend(bins.values().filter_map(|v| v.as_str()).map(str::to_string));
        }
        _ => {}
    }
    found
}

fn join_path(dir: &str, rel: &str) -> Option<String> {
    let mut parts: Vec<&str> = dir.split('/').filter(|s| !s.is_empty()).collect();
    for part in rel.split('/') {
        match part {
            "" | "." => {}
            ".." => {
                parts.pop()?;
            }
            _ => parts.push(part),
        }
    }
    Some(parts.join("/"))
}

// ---------------------------------------------------------------------------
// Public entry points
// ---------------------------------------------------------------------------

/// The symbols of one file whose spans overlap `lines`, in file order: the outline of a
/// `read` span. `not_found` when the path is not in the tree.
pub fn symbols_in_span(
    view: &RepoView,
    head: &Head,
    path: &str,
    lines: Lines,
    detailed: bool,
) -> Result<Vec<SymbolInfo>> {
    At::of(view, head).symbols_in_span(path, lines, detailed)
}

/// The innermost symbol whose span holds `line` of `path`, with the number of resolved
/// references to it and their best tier: what a code search hit is decorated with.
/// `None` when the line is in no symbol; `not_found` when the path is not in the tree.
pub fn enclosing_symbol(
    view: &RepoView,
    head: &Head,
    path: &str,
    line: u32,
) -> Result<Option<EnclosingSymbol>> {
    At::of(view, head).enclosing_symbol(path, line)
}

/// Files at or under `dir` (`None` for the whole repository) by in-degree: the number
/// of other files with a resolved reference into them. Highest first, then by path.
pub fn top_modules(
    view: &RepoView,
    head: &Head,
    dir: Option<&str>,
    limit: usize,
) -> Result<Vec<ModuleDegree>> {
    At::of(view, head).top_modules(dir, limit)
}

/// Bytes per recognised language at or under `dir`, largest first, then by name.
pub fn languages(view: &RepoView, head: &Head, dir: Option<&str>) -> Result<Vec<LangBytes>> {
    At::of(view, head).languages(dir)
}

/// The package manifests at or under `dir`, in path order.
pub fn manifests(view: &RepoView, head: &Head, dir: Option<&str>) -> Result<Vec<CodeLoc>> {
    At::of(view, head).manifests(dir)
}

/// Entry points at or under `dir`, in path and line order: `main` functions, and the
/// files a `package.json` or a `__main__.py` makes runnable.
pub fn entry_points(view: &RepoView, head: &Head, dir: Option<&str>) -> Result<Vec<CodeLoc>> {
    At::of(view, head).entry_points(dir)
}

/// Routes and rpcs provided at or under `dir`, in path and file order.
pub fn routes(view: &RepoView, head: &Head, dir: Option<&str>) -> Result<Vec<Route>> {
    At::of(view, head).routes(dir)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::syntax::link::tests::shard;
    use crate::util::Oid;

    /// File contents by path, standing in for a mirror.
    struct Files<'a> {
        conn: &'a Connection,
        files: &'a [(&'a str, &'a str)],
    }

    impl Blobs for Files<'_> {
        fn bytes(&self, blob_id: i64) -> Option<Vec<u8>> {
            let path: String = self
                .conn
                .query_row(
                    "SELECT path FROM tree WHERE blob_id = ?1 ORDER BY path",
                    [blob_id],
                    |r| r.get(0),
                )
                .ok()?;
            self.files
                .iter()
                .find(|(p, _)| *p == path)
                .map(|(_, content)| content.as_bytes().to_vec())
        }
    }

    fn head() -> Head {
        Head {
            ref_id: 1,
            ref_name: "refs/heads/main".to_string(),
            commit: Oid::from_bytes(&[0xaa; 20]).unwrap(),
            indexed_at: 0,
        }
    }

    fn query(name: &str) -> SymbolQuery {
        SymbolQuery {
            name: name.to_string(),
            path: None,
            kinds: Vec::new(),
            depth: 1,
            limit: 100,
            detailed: false,
        }
    }

    /// `from-path:line (symbol) -> to-path symbol [kind resolver tier dN]`.
    fn show(edges: &[SymbolEdge]) -> Vec<String> {
        edges
            .iter()
            .map(|e| {
                format!(
                    "{}:{} ({}) -> {} {} [{} {} {} d{}]",
                    e.from.path,
                    e.from.lines.unwrap()[0],
                    e.from.symbol.as_deref().unwrap_or("-"),
                    e.to.path,
                    e.to.symbol.as_deref().unwrap_or("-"),
                    e.kind,
                    e.resolver,
                    e.tier,
                    e.depth
                )
            })
            .collect()
    }

    const FILES: &[(&str, &str)] = &[
        (
            "Cargo.toml",
            "[package]\nname = \"app\"\nversion = \"0.1.0\"\n",
        ),
        (
            "src/main.rs",
            "mod price;\nuse price::Client;\n\nfn main() {\n    let c = Client::new();\n    report(&c);\n}\n\nfn report(c: &Client) {\n    println!(\"{}\", c.price());\n    audit();\n}\n\nfn audit() {}\n",
        ),
        (
            "src/price.rs",
            "/// A client.\npub struct Client {\n    base: u32,\n}\n\nimpl Client {\n    pub fn new() -> Self {\n        Client { base: 1 }\n    }\n\n    /// The price.\n    pub fn price(&self) -> u32 {\n        self.round()\n    }\n\n    fn round(&self) -> u32 {\n        self.base\n    }\n}\n",
        ),
        (
            "web/package.json",
            "{ \"name\": \"web\", \"main\": \"./src/index.js\", \"bin\": { \"web\": \"bin/cli.js\", \"gone\": \"bin/gone.js\" } }\n",
        ),
        (
            "web/src/index.js",
            "const express = require(\"express\");\nconst app = express();\napp.get(\"/v1/quotes/:id\", show);\nfunction show(req, res) {}\n",
        ),
        (
            "web/bin/cli.js",
            "#!/usr/bin/env node\nfunction main() {}\nmain();\n",
        ),
        ("tools/__main__.py", "def run():\n    pass\n"),
        (
            "api/pricing.proto",
            "package pricing;\nservice Pricing { rpc Quote (A) returns (B); }\n",
        ),
        ("README.md", "# App\n"),
    ];

    #[test]
    fn definitions_by_name_and_by_qualified_name() {
        let conn = shard(FILES);
        let head = head();
        let at = At {
            conn: &conn,
            repo: "example.test/acme/app",
            head: &head,
            blobs: &Files {
                conn: &conn,
                files: FILES,
            },
        };
        let found = at.definitions(&query("Client")).unwrap();
        assert_eq!(found.len(), 1);
        let client = &found[0];
        assert_eq!(client.kind, "struct");
        assert_eq!(client.name, "Client");
        assert_eq!(client.loc.repo, "example.test/acme/app");
        assert_eq!(client.loc.path, "src/price.rs");
        assert_eq!(client.loc.commit, head.commit);
        assert_eq!(client.loc.lines, Some([2, 4]));
        assert_eq!(client.loc.symbol.as_deref(), Some("Client"));
        // Concise: no detail.
        assert_eq!(
            (&client.signature, &client.parent, client.refs),
            (&None, &None, None)
        );

        // A qualified name, in either spelling.
        for name in ["Client.price", "Client::price"] {
            let found = at
                .definitions(&SymbolQuery {
                    detailed: true,
                    ..query(name)
                })
                .unwrap();
            assert_eq!(found.len(), 1, "{name}");
            assert_eq!(found[0].loc.symbol.as_deref(), Some("Client.price"));
            assert_eq!(found[0].kind, "method");
            assert_eq!(
                found[0].signature.as_deref(),
                Some("pub fn price(&self) -> u32")
            );
            assert_eq!(found[0].parent.as_deref(), Some("Client"));
            assert_eq!(found[0].refs, Some(1));
        }
        // A bare name finds every symbol of that name: here also the module.
        let both = at.definitions(&query("price")).unwrap();
        let kinds: Vec<(&str, &str)> = both
            .iter()
            .map(|s| (s.loc.path.as_str(), s.kind.as_str()))
            .collect();
        assert_eq!(
            kinds,
            [("src/main.rs", "module"), ("src/price.rs", "method")]
        );
        assert!(at.definitions(&query("Other.price")).unwrap().is_empty());
        assert!(at.definitions(&query("nothing")).unwrap().is_empty());
        assert_eq!(
            at.definitions(&query(" ")).unwrap_err().code(),
            "invalid_argument"
        );
    }

    #[test]
    fn definitions_honour_kind_path_and_limit_in_path_order() {
        let conn = shard(FILES);
        let head = head();
        let at = At {
            conn: &conn,
            repo: "r",
            head: &head,
            blobs: &Files {
                conn: &conn,
                files: FILES,
            },
        };
        // `main` is a function in two files.
        let all = at.definitions(&query("main")).unwrap();
        let paths: Vec<&str> = all.iter().map(|s| s.loc.path.as_str()).collect();
        assert_eq!(paths, ["src/main.rs", "web/bin/cli.js"]);
        let one = at
            .definitions(&SymbolQuery {
                limit: 1,
                ..query("main")
            })
            .unwrap();
        assert_eq!(one.len(), 1);
        assert_eq!(one[0].loc.path, "src/main.rs");
        let web = at
            .definitions(&SymbolQuery {
                path: Some("web".to_string()),
                ..query("main")
            })
            .unwrap();
        assert_eq!(web.len(), 1);
        assert_eq!(web[0].loc.path, "web/bin/cli.js");
        let glob = at
            .definitions(&SymbolQuery {
                path: Some("**/*.rs".to_string()),
                ..query("main")
            })
            .unwrap();
        assert_eq!(glob.len(), 1);
        let none = at
            .definitions(&SymbolQuery {
                kinds: vec!["struct".to_string()],
                ..query("main")
            })
            .unwrap();
        assert!(none.is_empty());
    }

    #[test]
    fn references_callers_and_callees() {
        let conn = shard(FILES);
        let head = head();
        let at = At {
            conn: &conn,
            repo: "r",
            head: &head,
            blobs: &Files {
                conn: &conn,
                files: FILES,
            },
        };
        assert_eq!(
            show(&at.references(&query("Client")).unwrap()),
            [
                "src/main.rs:2 (-) -> src/price.rs Client [import import 2 d1]",
                "src/main.rs:9 (report) -> src/price.rs Client [type import 2 d1]",
                "src/price.rs:6 (-) -> src/price.rs Client [type unique-name 3 d1]",
                "src/price.rs:8 (Client.new) -> src/price.rs Client [type unique-name 3 d1]",
            ]
        );
        assert_eq!(
            show(&at.callers(&query("Client.round")).unwrap()),
            ["src/price.rs:13 (Client.price) -> src/price.rs Client.round [call unique-name 3 d1]"]
        );
        // Three hops: round <- price <- report <- main.
        let deep = at
            .callers(&SymbolQuery {
                depth: 5,
                ..query("Client.round")
            })
            .unwrap();
        assert_eq!(
            show(&deep),
            [
                "src/price.rs:13 (Client.price) -> src/price.rs Client.round [call unique-name 3 d1]",
                "src/main.rs:10 (report) -> src/price.rs Client.price [call unique-name 3 d2]",
                "src/main.rs:6 (main) -> src/main.rs report [call unique-name 3 d3]",
            ]
        );
        // The limit keeps the first in contract order and stops the walk.
        let limited = at
            .callers(&SymbolQuery {
                depth: 5,
                limit: 2,
                ..query("Client.round")
            })
            .unwrap();
        assert_eq!(show(&limited), show(&deep)[..2]);

        assert_eq!(
            show(
                &at.callees(&SymbolQuery {
                    depth: 2,
                    ..query("report")
                })
                .unwrap()
            ),
            [
                "src/main.rs:10 (report) -> src/price.rs Client.price [call unique-name 3 d1]",
                "src/main.rs:11 (report) -> src/main.rs audit [call unique-name 3 d1]",
                "src/price.rs:13 (Client.price) -> src/price.rs Client.round [call unique-name 3 d2]",
            ]
        );
        assert!(at.callers(&query("nothing")).unwrap().is_empty());
        assert!(!exhaustive(&deep));
        assert!(!exhaustive(&[]));
        let mut tier_one = deep.clone();
        tier_one.iter_mut().for_each(|e| e.tier = 1);
        assert!(exhaustive(&tier_one));
    }

    #[test]
    fn a_detailed_edge_carries_the_line_it_starts_at() {
        let conn = shard(FILES);
        let head = head();
        let at = At {
            conn: &conn,
            repo: "r",
            head: &head,
            blobs: &Files {
                conn: &conn,
                files: FILES,
            },
        };
        let edges = at
            .callers(&SymbolQuery {
                detailed: true,
                ..query("audit")
            })
            .unwrap();
        assert_eq!(edges.len(), 1);
        assert_eq!(edges[0].text.as_deref(), Some("    audit();"));
        let concise = at.callers(&query("audit")).unwrap();
        assert_eq!(concise[0].text, None);
        assert_eq!(line_text(b"a\r\nb\n", 1).as_deref(), Some("a"));
        assert_eq!(line_text(b"a\r\nb\n", 2).as_deref(), Some("b"));
        assert_eq!(line_text(b"a\n", 0), None);
        assert_eq!(line_text(b"a\n", 9), None);
    }

    /// The steps of the plan SQLite chooses for the edges out of one definition.
    fn out_edges_plan(conn: &Connection) -> Vec<String> {
        let sql = format!(
            "EXPLAIN QUERY PLAN {}",
            out_edges_sql("AND e.kind = 'call'")
        );
        conn.prepare(&sql)
            .unwrap()
            .query_map((1, 1, 1, 1, 10), |r| r.get::<_, String>(3))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap()
    }

    #[test]
    fn callees_read_only_the_references_inside_the_symbol() {
        let conn = shard(FILES);
        let head = head();
        let at = At {
            conn: &conn,
            repo: "r",
            head: &head,
            blobs: &Files {
                conn: &conn,
                files: FILES,
            },
        };
        // The link step made the index, and the planner starts from it: the references
        // whose enclosing symbol this is, then the edge of each by its whole key.
        let plan = out_edges_plan(&conn);
        assert!(
            plan[0].contains(
                "SEARCH r USING COVERING INDEX ref_enclosing (blob_id=? AND enclosing=?)"
            ),
            "{plan:?}"
        );
        assert!(
            plan[1].contains("SEARCH e USING PRIMARY KEY (ref_id=? AND src_tree=? AND src_ref=?)"),
            "{plan:?}"
        );

        let answers = |at: &At<'_>| -> Vec<Vec<String>> {
            [
                "main",
                "report",
                "Client.price",
                "Client.new",
                "audit",
                "show",
            ]
            .iter()
            .flat_map(|name| {
                [1, 2, 5].map(|depth| {
                    show(
                        &at.callees(&SymbolQuery {
                            depth,
                            detailed: true,
                            ..query(name)
                        })
                        .unwrap(),
                    )
                })
            })
            .collect()
        };
        let with_index = answers(&at);
        assert_eq!(
            with_index[1],
            [
                "src/main.rs:5 (main) -> src/price.rs Client.new [call import 2 d1]",
                "src/main.rs:6 (main) -> src/main.rs report [call unique-name 3 d1]",
                "src/main.rs:10 (report) -> src/price.rs Client.price [call unique-name 3 d2]",
                "src/main.rs:11 (report) -> src/main.rs audit [call unique-name 3 d2]",
            ]
        );

        // A shard linked before the index existed gives the same answers. It reads the
        // references of the file through the primary key, and still never every edge
        // of the file.
        conn.execute_batch("DROP INDEX ref_enclosing").unwrap();
        let plan = out_edges_plan(&conn);
        assert!(
            plan[0].contains("SEARCH r USING PRIMARY KEY (blob_id=?)"),
            "{plan:?}"
        );
        assert!(plan[1].contains("src_ref=?"), "{plan:?}");
        assert_eq!(answers(&at), with_index);
    }

    #[test]
    fn lines_taken_through_their_starts_are_the_lines_counted_from_the_top() {
        for content in [
            &b""[..],
            b"a",
            b"a\n",
            b"a\nb",
            b"a\r\nb\r\n",
            b"\n\n\n",
            b"one\n\ntwo\r\n\r\nthree",
            b"caf\xc3\xa9\nbad \xff byte\n",
            b"\r",
        ] {
            let file = FileLines::new(content.to_vec());
            for line in 0..8 {
                assert_eq!(
                    file.line(line),
                    line_text(content, line),
                    "line {line} of {content:?}"
                );
            }
            assert_eq!(file.line(u32::MAX), None);
        }
        let file = FileLines::new(b"a\r\nb\n".to_vec());
        assert_eq!(file.line(1).as_deref(), Some("a"));
        assert_eq!(file.line(2).as_deref(), Some("b"));
        assert_eq!(file.line(3).as_deref(), Some(""));
        assert_eq!(file.line(4), None);
    }

    /// A hop that reaches more symbols than [`MAX_FRONTIER`] is followed from all of
    /// them when the caller asked for that many edges.
    #[test]
    fn a_wide_hop_is_followed_from_every_symbol_it_reached() {
        let count = MAX_FRONTIER + 6;
        let mut wide = String::from("def leaf():\n    pass\n\n");
        for i in 0..count {
            wide.push_str(&format!("def f{i:04}():\n    leaf()\n\n"));
        }
        wide.push_str("def first_user():\n    f0000()\n\n");
        wide.push_str(&format!("def last_user():\n    f{:04}()\n", count - 1));
        let files: &[(&str, &str)] = &[("wide.py", &wide)];
        let conn = shard(files);
        let head = head();
        let at = At {
            conn: &conn,
            repo: "r",
            head: &head,
            blobs: &Files { conn: &conn, files },
        };
        let walk = |limit: usize| {
            at.callers(&SymbolQuery {
                depth: 2,
                limit,
                ..query("leaf")
            })
            .unwrap()
        };
        // Asked for more edges than the first hop has, the walk goes on from every
        // caller: the last one's own caller is found as well as the first one's.
        let all = walk(count + 100);
        assert_eq!(all.len(), count + 2);
        assert!(all[..count].iter().all(|e| e.depth == 1));
        assert_eq!(
            show(&all[count..]),
            [
                format!(
                    "wide.py:{} (first_user) -> wide.py f0000 [call unique-name 3 d2]",
                    5 + 3 * count
                ),
                format!(
                    "wide.py:{} (last_user) -> wide.py f{:04} [call unique-name 3 d2]",
                    8 + 3 * count,
                    count - 1
                ),
            ]
        );
        // A smaller limit gives the first edges of the same list, and stops at the hop
        // that fills it.
        for limit in [1, 64, 200, MAX_FRONTIER, count, count + 1] {
            let some = walk(limit);
            assert_eq!(some.len(), limit.min(all.len()), "limit {limit}");
            assert_eq!(some[..], all[..some.len()], "limit {limit}");
        }
        assert_eq!(walk(count + 2), all);
    }

    #[test]
    fn a_call_cycle_ends() {
        let files: &[(&str, &str)] = &[(
            "a.py",
            "def ping():\n    pong()\n\ndef pong():\n    ping()\n",
        )];
        let conn = shard(files);
        let head = head();
        let at = At {
            conn: &conn,
            repo: "r",
            head: &head,
            blobs: &Files { conn: &conn, files },
        };
        let edges = at
            .callers(&SymbolQuery {
                depth: 5,
                ..query("ping")
            })
            .unwrap();
        assert_eq!(
            show(&edges),
            [
                "a.py:5 (pong) -> a.py ping [call unique-name 3 d1]",
                "a.py:2 (ping) -> a.py pong [call unique-name 3 d2]",
            ]
        );
        let edges = at
            .callees(&SymbolQuery {
                depth: 5,
                ..query("ping")
            })
            .unwrap();
        assert_eq!(edges.len(), 2);
    }

    #[test]
    fn outline_span_and_enclosing_symbol() {
        let conn = shard(FILES);
        let head = head();
        let at = At {
            conn: &conn,
            repo: "r",
            head: &head,
            blobs: &Files {
                conn: &conn,
                files: FILES,
            },
        };
        let outline = at.outline("src/price.rs", true).unwrap();
        let names: Vec<(&str, &str, Option<&str>)> = outline
            .iter()
            .map(|s| {
                (
                    s.kind.as_str(),
                    s.loc.symbol.as_deref().unwrap(),
                    s.parent.as_deref(),
                )
            })
            .collect();
        assert_eq!(
            names,
            [
                ("struct", "Client", None),
                ("field", "Client.base", Some("Client")),
                ("method", "Client.new", Some("Client")),
                ("method", "Client.price", Some("Client")),
                ("method", "Client.round", Some("Client")),
            ]
        );
        assert_eq!(
            at.outline("nope.rs", false).unwrap_err().code(),
            "not_found"
        );
        assert!(at.outline("README.md", false).unwrap().is_empty());

        let span = at.symbols_in_span("src/price.rs", [12, 16], false).unwrap();
        let names: Vec<&str> = span
            .iter()
            .map(|s| s.loc.symbol.as_deref().unwrap())
            .collect();
        assert_eq!(names, ["Client.price", "Client.round"]);
        assert_eq!(
            at.symbols_in_span("src/price.rs", [5, 5], false)
                .unwrap()
                .len(),
            0
        );
        assert_eq!(
            at.symbols_in_span("src/price.rs", [0, 5], false)
                .unwrap_err()
                .code(),
            "invalid_argument"
        );
        assert_eq!(
            at.symbols_in_span("src/price.rs", [9, 5], false)
                .unwrap_err()
                .code(),
            "invalid_argument"
        );

        let inside = at.enclosing_symbol("src/price.rs", 13).unwrap().unwrap();
        assert_eq!(inside.symbol, "Client.price");
        assert_eq!(inside.kind, "method");
        assert_eq!(inside.lines, [12, 14]);
        assert_eq!(
            inside.signature.as_deref(),
            Some("pub fn price(&self) -> u32")
        );
        assert_eq!((inside.refs, inside.tier), (1, Some(3)));
        // The field is the innermost symbol on its line, inside the struct.
        assert_eq!(
            at.enclosing_symbol("src/price.rs", 3)
                .unwrap()
                .unwrap()
                .symbol,
            "Client.base"
        );
        // The struct has an import edge, which is the best tier it has.
        let client = at.enclosing_symbol("src/price.rs", 2).unwrap().unwrap();
        assert_eq!((client.refs, client.tier), (4, Some(2)));
        assert_eq!(at.enclosing_symbol("src/price.rs", 5).unwrap(), None);
        assert_eq!(
            at.enclosing_symbol("nope.rs", 1).unwrap_err().code(),
            "not_found"
        );
    }

    #[test]
    fn what_the_map_tool_reads() {
        let conn = shard(FILES);
        let head = head();
        let at = At {
            conn: &conn,
            repo: "r",
            head: &head,
            blobs: &Files {
                conn: &conn,
                files: FILES,
            },
        };

        let top = at.top_modules(None, 10).unwrap();
        assert_eq!(
            top,
            vec![ModuleDegree {
                path: "src/price.rs".to_string(),
                in_degree: 1
            }]
        );
        assert!(at.top_modules(Some("web"), 10).unwrap().is_empty());
        assert!(at.top_modules(None, 0).unwrap().is_empty());

        let languages = at.languages(None).unwrap();
        let names: Vec<&str> = languages.iter().map(|l| l.lang.as_str()).collect();
        assert_eq!(names, ["rust", "javascript", "python"]);
        assert_eq!(
            languages[0].bytes as usize,
            FILES[1].1.len() + FILES[2].1.len()
        );
        let web = at.languages(Some("web/")).unwrap();
        assert_eq!(web.len(), 1);
        assert_eq!(web[0].lang, "javascript");

        let manifests: Vec<String> = at
            .manifests(None)
            .unwrap()
            .into_iter()
            .map(|l| l.path)
            .collect();
        assert_eq!(manifests, ["Cargo.toml", "web/package.json"]);
        assert_eq!(at.manifests(Some("web")).unwrap().len(), 1);
        // `we` is not a directory prefix of `web`.
        assert!(at.manifests(Some("we")).unwrap().is_empty());

        let routes = at.routes(None).unwrap();
        type Shown<'a> = (
            &'a str,
            Option<&'a str>,
            &'a str,
            Option<Lines>,
            Option<&'a str>,
        );
        let shown: Vec<Shown<'_>> = routes
            .iter()
            .map(|r| {
                (
                    r.name.as_str(),
                    r.method.as_deref(),
                    r.loc.path.as_str(),
                    r.loc.lines,
                    r.loc.symbol.as_deref(),
                )
            })
            .collect();
        assert_eq!(
            shown,
            [
                (
                    "pricing.Pricing/Quote",
                    None,
                    "api/pricing.proto",
                    Some([2, 2]),
                    None
                ),
                (
                    "/v1/quotes/{}",
                    Some("GET"),
                    "web/src/index.js",
                    Some([3, 3]),
                    Some("show")
                ),
            ]
        );
        assert_eq!(at.routes(Some("api")).unwrap().len(), 1);

        let entries: Vec<(String, Option<Lines>, Option<String>)> = at
            .entry_points(None)
            .unwrap()
            .into_iter()
            .map(|l| (l.path, l.lines, l.symbol))
            .collect();
        assert_eq!(
            entries,
            [
                (
                    "src/main.rs".to_string(),
                    Some([4, 7]),
                    Some("main".to_string())
                ),
                ("tools/__main__.py".to_string(), None, None),
                ("web/bin/cli.js".to_string(), None, None),
                (
                    "web/bin/cli.js".to_string(),
                    Some([2, 2]),
                    Some("main".to_string())
                ),
                ("web/src/index.js".to_string(), None, None),
            ]
        );
        assert_eq!(at.entry_points(Some("src")).unwrap().len(), 1);
    }

    #[test]
    fn java_and_csharp_entry_points_are_static_main_methods() {
        let files: &[(&str, &str)] = &[
            (
                "App.java",
                "public class App {\n  public static void main(String[] args) {}\n  void main(int x) {}\n}\n",
            ),
            (
                "Program.cs",
                "class Program {\n  static void Main(string[] args) {}\n}\n",
            ),
            (
                "lib.go",
                "package lib\n\ntype T struct{}\n\nfunc (t T) main() {}\n",
            ),
        ];
        let conn = shard(files);
        let head = head();
        let at = At {
            conn: &conn,
            repo: "r",
            head: &head,
            blobs: &Files { conn: &conn, files },
        };
        let entries: Vec<(String, Option<String>)> = at
            .entry_points(None)
            .unwrap()
            .into_iter()
            .map(|l| (l.path, l.symbol))
            .collect();
        assert_eq!(
            entries,
            [
                ("App.java".to_string(), Some("App.main".to_string())),
                ("Program.cs".to_string(), Some("Program.Main".to_string())),
            ]
        );
    }

    #[test]
    fn path_helpers() {
        assert!(in_dir("a/b.rs", None));
        assert!(in_dir("a/b.rs", Some("")));
        assert!(in_dir("a/b.rs", Some("a")));
        assert!(in_dir("a/b.rs", Some("a/")));
        assert!(in_dir("a/b.rs", Some("a/b.rs")));
        assert!(!in_dir("ab/c.rs", Some("a")));
        assert_eq!(normal_name(" A::b "), "A.b");
        assert_eq!(normal_name("p->q"), "p.q");
        assert_eq!(
            join_path("web", "./src/index.js").as_deref(),
            Some("web/src/index.js")
        );
        assert_eq!(join_path("web", "../../x"), None);
        assert!(package_json_entries(b"not json").is_empty());
        assert_eq!(package_json_entries(b"{\"bin\": \"cli.js\"}"), ["cli.js"]);
    }
}
