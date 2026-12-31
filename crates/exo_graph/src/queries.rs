//! What the `symbol` and `map` tools read, as walks over the arrays: a port of the
//! reference's `src/syntax/query.rs` without its SQL. Answers are node ids, in contract
//! order (depth, then path and line ascending, with further keys so the order is
//! total); the caller turns them into paths, lines and names with the graph's readers.
//!
//! Every walk is bounded: it takes a limit, marks what it has reached in a bit set, and
//! steps to a symbol at most once, so a cycle ends it. Callers and callees keep the
//! reference's bounds:
//!
//! - at most [`MAX_DEPTH`] hops;
//! - at most `max(limit, MIN_FAN_OUT)` edges read per node, the first in contract order;
//! - at most [`MAX_FRONTIER`] definitions walked from at the first hop, and
//!   `max(limit, MAX_FRONTIER)` at a later one;
//! - the walk stops after the hop that fills `limit`, since deeper edges sort later.

use crate::csr::{Graph, NONE, dir_of, row};
use crate::linker::Resolver;

/// The deepest walk `callers` and `callees` make.
pub const MAX_DEPTH: u32 = 5;
/// Edges read per node are never fewer than this, whatever the limit.
pub const MIN_FAN_OUT: usize = 64;
/// Definitions a walk starts from. A later hop goes on from `max(limit, MAX_FRONTIER)`
/// symbols at most.
pub const MAX_FRONTIER: usize = 1024;
/// Prototypes or definitions a walk steps to from the other half of one C or C++
/// function.
pub const MAX_COUNTERPARTS: usize = 16;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Direction {
    /// Edges into a definition: who refers to it.
    In,
    /// Edges out of a definition: what the references inside it resolve to.
    Out,
}

/// One edge of a walk.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct WalkEdge {
    /// Where the reference is written.
    pub site: u32,
    /// The symbol the reference is inside, when it is inside one.
    pub from: Option<u32>,
    /// The definition it resolved to.
    pub to: u32,
    pub resolver: Resolver,
    /// Hops from the symbols the walk started at, from 1.
    pub depth: u32,
}

/// A symbol near another, and how many hops away.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Neighbour {
    pub symbol: u32,
    pub depth: u32,
}

/// A file and the number of other files with a resolved reference into it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FileDegree {
    pub file: u32,
    pub in_degree: u32,
}

/// A directory that depends on another: `files` pairs of files, one in each, have an
/// edge between them.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DirEdge {
    pub from_dir: u32,
    pub to_dir: u32,
    pub files: u32,
}

/// A set of node ids below a fixed count.
struct Bits {
    words: Vec<u64>,
    count: usize,
}

impl Bits {
    fn new(count: usize) -> Bits {
        let mut words = Vec::with_capacity(count / 64 + 1);
        let mut k = 0;
        while k < count / 64 + 1 {
            words.push(0);
            k += 1;
        }
        Bits { words, count }
    }

    /// Adds a node. False when it was there, or is not below the count.
    fn insert(&mut self, node: u32) -> bool {
        let node = node as usize;
        if node >= self.count {
            return false;
        }
        let mask = 1u64 << (node % 64);
        let word = self.words[node / 64];
        if word & mask != 0 {
            return false;
        }
        self.words[node / 64] = word | mask;
        true
    }
}

/// Nodes that are grouped by file, read in line order within each file: one file's run
/// is sorted at a time, so reading the first few of a long list costs only their files.
struct ByLine<'g> {
    graph: &'g Graph,
    nodes: &'g [u32],
    /// The nodes are sites, ordered by line, byte and id; else symbols, ordered by
    /// first line and id.
    sites: bool,
    at: usize,
    run: Vec<(u32, u32, u32)>,
    run_at: usize,
}

impl<'g> ByLine<'g> {
    fn symbols(graph: &'g Graph, nodes: &'g [u32]) -> ByLine<'g> {
        ByLine {
            graph,
            nodes,
            sites: false,
            at: 0,
            run: Vec::new(),
            run_at: 0,
        }
    }

    fn sites(graph: &'g Graph, nodes: &'g [u32]) -> ByLine<'g> {
        ByLine {
            graph,
            nodes,
            sites: true,
            at: 0,
            run: Vec::new(),
            run_at: 0,
        }
    }

    /// The file of a node and its place in that file.
    fn key(&self, node: u32) -> (u32, (u32, u32, u32)) {
        if self.sites {
            match self.graph.sites.get(node as usize) {
                Some(site) => (site.file, (site.line, site.start_byte, node)),
                None => (NONE, (0, 0, node)),
            }
        } else {
            match self.graph.syms.get(node as usize) {
                Some(sym) => (sym.file, (sym.start_line, 0, node)),
                None => (NONE, (0, 0, node)),
            }
        }
    }

    fn next(&mut self) -> Option<u32> {
        if self.run_at >= self.run.len() {
            self.run.clear();
            self.run_at = 0;
            let first = *self.nodes.get(self.at)?;
            let file = self.key(first).0;
            while self.at < self.nodes.len() {
                let (its_file, place) = self.key(self.nodes[self.at]);
                if its_file != file {
                    break;
                }
                self.run.push(place);
                self.at += 1;
            }
            self.run.sort_unstable();
        }
        let node = self.run.get(self.run_at)?.2;
        self.run_at += 1;
        Some(node)
    }
}

/// A name as a caller may write it, in the form a qualified name has: `A::b` and `A.b`
/// are both `A.b`.
pub fn normal_name(name: &str) -> String {
    let trimmed = crate::text::trim(name.as_bytes());
    let mut out: Vec<u8> = Vec::with_capacity(trimmed.len());
    let mut i = 0;
    while i < trimmed.len() {
        // `::` and `->` are both a `.`.
        let pair = if i + 1 < trimmed.len() {
            (trimmed[i], trimmed[i + 1])
        } else {
            (trimmed[i], 0)
        };
        if pair == (b':', b':') || pair == (b'-', b'>') {
            out.push(b'.');
            i += 2;
        } else {
            out.push(trimmed[i]);
            i += 1;
        }
    }
    let inner = crate::text::trim_end_byte(crate::text::trim_start_byte(&out, b'.'), b'.');
    match core::str::from_utf8(inner) {
        Ok(s) => String::from(s),
        Err(_) => String::new(),
    }
}

/// True when `path` is `dir` or under it. No directory, or an empty one, holds
/// everything.
pub fn in_dir(path: &str, dir: Option<&str>) -> bool {
    let dir = match dir {
        Some(dir) => {
            let bytes = dir.as_bytes();
            crate::text::trim_end_byte(crate::text::trim_start_byte(bytes, b'/'), b'/')
        }
        None => return true,
    };
    if dir.is_empty() {
        return true;
    }
    let path = path.as_bytes();
    path == dir || (path.len() > dir.len() && path.starts_with(dir) && path[dir.len()] == b'/')
}

impl Graph {
    /// The symbols with one name, by node id.
    fn name_group(&self, name: u32) -> &[u32] {
        let syms = &self.syms;
        let mut low = 0;
        let mut high = self.by_name.len();
        while low < high {
            let mid = low + (high - low) / 2;
            if syms[self.by_name[mid] as usize].name < name {
                low = mid + 1;
            } else {
                high = mid;
            }
        }
        let mut end = low;
        while end < self.by_name.len() && syms[self.by_name[end] as usize].name == name {
            end += 1;
        }
        match self.by_name.get(low..end) {
            Some(group) => group,
            None => &[],
        }
    }

    /// The definitions a name means, in path and line order, at most `limit`.
    ///
    /// `name` may be qualified (`Client.price`, `Client::price`): it matches a symbol
    /// whose qualified name is it or ends with it after a `.`. `kinds`, when not empty,
    /// lists the kinds wanted. `None` when the name is empty.
    pub fn definitions(&self, name: &str, kinds: &[&str], limit: usize) -> Option<Vec<u32>> {
        let wanted = normal_name(name);
        if wanted.is_empty() {
            return None;
        }
        let wanted = wanted.as_bytes();
        let (last, qualified) = match crate::text::rfind_byte(wanted, b'.') {
            Some(dot) => (crate::text::sub(wanted, dot + 1, wanted.len()), true),
            None => (wanted, false),
        };
        let mut found = Vec::new();
        let last = match core::str::from_utf8(last) {
            Ok(last) => last,
            Err(_) => return Some(found),
        };
        let name_id = match self.string_id(last) {
            Some(id) => id,
            None => return Some(found),
        };
        let mut ordered = ByLine::symbols(self, self.name_group(name_id));
        while found.len() < limit {
            let node = match ordered.next() {
                Some(node) => node,
                None => break,
            };
            let sym = match self.syms.get(node as usize) {
                Some(sym) => sym,
                None => continue,
            };
            if qualified {
                let qname = self.string(sym.qname).as_bytes();
                if qname != wanted && !crate::text::ends_with_dotted(qname, wanted) {
                    continue;
                }
            }
            if !kinds.is_empty() {
                let kind = self.string(sym.kind);
                let mut listed = false;
                for wanted_kind in kinds {
                    if *wanted_kind == kind {
                        listed = true;
                    }
                }
                if !listed {
                    continue;
                }
            }
            found.push(node);
        }
        Some(found)
    }

    fn is_c(&self, file: u32) -> bool {
        match self.files.get(file as usize) {
            Some(rec) => {
                let lang = self.string(rec.lang);
                rec.lang != NONE && (lang == "c" || lang == "cpp")
            }
            None => false,
        }
    }

    fn is_prototype(&self, symbol: u32) -> bool {
        match self.syms.get(symbol as usize) {
            Some(sym) => sym.signature != NONE && self.string(sym.signature).ends_with(';'),
            None => false,
        }
    }

    /// The other half of a C or C++ function that is declared in one place and defined
    /// in another: for a prototype, the definitions with a body; for a definition, its
    /// prototypes. They have the same qualified name and kind.
    ///
    /// A call is bound to the prototype in the included header, which calls nothing,
    /// while the definition is another symbol; a walk steps from one to the other. A
    /// prototype is told from a definition by its signature, which keeps the `;`. When
    /// a prototype has a definition in its own file, that one is meant.
    pub fn counterparts(&self, symbol: u32) -> Vec<u32> {
        let mut found: Vec<u32> = Vec::new();
        let def = match self.syms.get(symbol as usize) {
            Some(def) => def,
            None => return found,
        };
        let kind = self.string(def.kind);
        if (kind != "function" && kind != "method") || !self.is_c(def.file) {
            return found;
        }
        let wanted_prototype = !self.is_prototype(symbol);
        let mut ordered = ByLine::symbols(self, self.name_group(def.name));
        let mut read = 0;
        let mut same_file = false;
        while read <= MAX_COUNTERPARTS {
            let node = match ordered.next() {
                Some(node) => node,
                None => break,
            };
            let other = match self.syms.get(node as usize) {
                Some(other) => other,
                None => continue,
            };
            if other.kind != def.kind || other.qname != def.qname || !self.is_c(other.file) {
                continue;
            }
            read += 1;
            if node != symbol && self.is_prototype(node) == wanted_prototype {
                found.push(node);
                if other.file == def.file {
                    same_file = true;
                }
            }
        }
        if !wanted_prototype && same_file {
            let mut kept = Vec::new();
            for node in found {
                if self.syms[node as usize].file == def.file {
                    kept.push(node);
                }
            }
            found = kept;
        }
        found.truncate(MAX_COUNTERPARTS);
        found
    }

    fn is_call(&self, site: u32) -> bool {
        match self.sites.get(site as usize) {
            Some(rec) => self.string(rec.kind) == "call",
            None => false,
        }
    }

    /// The edges at one definition, at most `cap`, the first in contract order: as
    /// (site, definition) pairs.
    fn edges_at(
        &self,
        def: u32,
        direction: Direction,
        calls_only: bool,
        cap: usize,
    ) -> Vec<(u32, u32)> {
        let mut found: Vec<(u32, u32)> = Vec::new();
        match direction {
            Direction::In => {
                // By path, line and byte of the reference.
                let mut ordered = ByLine::sites(self, self.sites_to(def));
                while found.len() < cap {
                    let site = match ordered.next() {
                        Some(site) => site,
                        None => break,
                    };
                    if !calls_only || self.is_call(site) {
                        found.push((site, def));
                    }
                }
            }
            Direction::Out => {
                // By line and byte of the reference, then by path, line and place of
                // the definition. The sites inside one symbol are all in its file.
                let mut keyed: Vec<(u32, u32, u32, u32, u32, u32)> = Vec::new();
                for site in self.sites_in(def) {
                    if calls_only && !self.is_call(*site) {
                        continue;
                    }
                    let rec = match self.sites.get(*site as usize) {
                        Some(rec) => rec,
                        None => continue,
                    };
                    for dst in row(&self.fwd_off, &self.fwd_dst, *site) {
                        let to = match self.syms.get(*dst as usize) {
                            Some(to) => to,
                            None => continue,
                        };
                        keyed.push((
                            rec.line,
                            rec.start_byte,
                            *site,
                            to.file,
                            to.start_line,
                            *dst,
                        ));
                    }
                }
                keyed.sort_unstable();
                for key in keyed {
                    if found.len() >= cap {
                        break;
                    }
                    found.push((key.2, key.5));
                }
            }
        }
        found
    }

    /// Breadth-first from `start`, in contract order: depth, then the path, line and
    /// byte of the reference, then the path, line and name of the definition.
    ///
    /// With `calls_only`, only `call` edges are read, the walk goes `depth` hops
    /// (between 1 and [`MAX_DEPTH`]) and steps between the two halves of a C function;
    /// without it, it reads every kind of edge for one hop. Two edges alike in file,
    /// line, both symbols, kind and resolver are listed once.
    pub fn walk(
        &self,
        start: &[u32],
        direction: Direction,
        calls_only: bool,
        depth: u32,
        limit: usize,
    ) -> Vec<WalkEdge> {
        let max_depth = if !calls_only || depth < 1 {
            1
        } else if depth > MAX_DEPTH {
            MAX_DEPTH
        } else {
            depth
        };
        let fan_out = if limit > MIN_FAN_OUT {
            limit
        } else {
            MIN_FAN_OUT
        };
        let hop_cap = if limit > MAX_FRONTIER {
            limit
        } else {
            MAX_FRONTIER
        };
        let mut seen = Bits::new(self.syms.len());
        let mut frontier: Vec<u32> = Vec::new();
        for node in start {
            if frontier.len() >= MAX_FRONTIER {
                break;
            }
            if seen.insert(*node) {
                frontier.push(*node);
            }
        }
        if calls_only {
            // A function named on its own is one half of a declared and defined pair;
            // the calls are bound to the other half.
            let named = frontier.len();
            let mut k = 0;
            while k < named {
                for other in self.counterparts(frontier[k]) {
                    if frontier.len() < MAX_FRONTIER && seen.insert(other) {
                        frontier.push(other);
                    }
                }
                k += 1;
            }
        }
        let mut all: Vec<WalkEdge> = Vec::new();
        let mut listed: Vec<[u32; 9]> = Vec::new();
        let mut hop = 1;
        while hop <= max_depth {
            let mut level: Vec<([u32; 8], WalkEdge)> = Vec::new();
            for def in &frontier {
                for (site, to) in self.edges_at(*def, direction, calls_only, fan_out) {
                    if let Some(found) = self.walk_edge(site, to, hop) {
                        level.push((self.order_of(&found), found));
                    }
                }
            }
            // The key ends with the site and the definition, so it alone decides.
            level.sort_unstable();
            let level = self.unlisted(level, &mut listed);
            // The next hop starts from what this one reached, in the order it was
            // reached.
            let mut next: Vec<u32> = Vec::new();
            if hop < max_depth && all.len().saturating_add(level.len()) < limit {
                for found in &level {
                    if next.len() >= hop_cap {
                        break;
                    }
                    let reached = match direction {
                        Direction::In => found.from,
                        Direction::Out => Some(found.to),
                    };
                    let reached = match reached {
                        Some(reached) => reached,
                        None => continue,
                    };
                    if seen.insert(reached) {
                        for other in self.counterparts(reached) {
                            if seen.insert(other) {
                                next.push(other);
                            }
                        }
                        next.push(reached);
                    }
                }
            }
            for found in level {
                all.push(found);
            }
            if next.is_empty() {
                break;
            }
            frontier = next;
            hop += 1;
        }
        all.truncate(limit);
        all
    }

    fn walk_edge(&self, site: u32, to: u32, depth: u32) -> Option<WalkEdge> {
        let rec = self.sites.get(site as usize)?;
        let resolver = self.resolver(site, to)?;
        let from = if rec.enclosing == NONE {
            None
        } else {
            Some(rec.enclosing)
        };
        Some(WalkEdge {
            site,
            from,
            to,
            resolver,
            depth,
        })
    }

    /// What orders two edges of one depth.
    fn order_of(&self, edge: &WalkEdge) -> [u32; 8] {
        let (file, line, byte) = match self.sites.get(edge.site as usize) {
            Some(site) => (site.file, site.line, site.start_byte),
            None => (NONE, 0, 0),
        };
        let (to_file, to_line, to_qname) = match self.syms.get(edge.to as usize) {
            Some(to) => (to.file, to.start_line, to.qname),
            None => (NONE, 0, NONE),
        };
        [
            file, line, byte, to_file, to_line, to_qname, edge.site, edge.to,
        ]
    }

    /// What a caller can tell two edges apart by, the depth aside.
    fn identity_of(&self, edge: &WalkEdge) -> [u32; 9] {
        let (file, line, kind) = match self.sites.get(edge.site as usize) {
            Some(site) => (site.file, site.line, site.kind),
            None => (NONE, 0, NONE),
        };
        let from = match edge.from {
            Some(from) => match self.syms.get(from as usize) {
                Some(sym) => sym.qname,
                None => NONE,
            },
            None => NONE,
        };
        let (to_file, to_first, to_last, to_qname) = match self.syms.get(edge.to as usize) {
            Some(to) => (to.file, to.start_line, to.end_line, to.qname),
            None => (NONE, 0, 0, NONE),
        };
        [
            file,
            line,
            from,
            to_file,
            to_first,
            to_last,
            to_qname,
            kind,
            edge.resolver.tier() as u32,
        ]
    }

    /// The edges of a level that no earlier edge is alike, in the order given; `listed`
    /// (sorted) gains their identities. Two references to one definition on one line
    /// (`one() + one()`) are alike in every field: the first stands for both.
    fn unlisted(
        &self,
        level: Vec<([u32; 8], WalkEdge)>,
        listed: &mut Vec<[u32; 9]>,
    ) -> Vec<WalkEdge> {
        let mut tagged: Vec<([u32; 9], usize)> = Vec::with_capacity(level.len());
        let mut k = 0;
        while k < level.len() {
            tagged.push((self.identity_of(&level[k].1), k));
            k += 1;
        }
        tagged.sort_unstable();
        let mut keep: Vec<bool> = Vec::with_capacity(level.len());
        for _ in &level {
            keep.push(false);
        }
        let mut fresh: Vec<[u32; 9]> = Vec::new();
        let mut k = 0;
        while k < tagged.len() {
            let first_of_its_kind = k == 0 || tagged[k - 1].0 != tagged[k].0;
            if first_of_its_kind && !contains_sorted(listed, &tagged[k].0) {
                keep[tagged[k].1] = true;
                fresh.push(tagged[k].0);
            }
            k += 1;
        }
        // Both lists are sorted and share nothing: merge them.
        let mut merged: Vec<[u32; 9]> = Vec::with_capacity(listed.len() + fresh.len());
        let (mut a, mut b) = (0, 0);
        while a < listed.len() || b < fresh.len() {
            let take_listed = if a >= listed.len() {
                false
            } else if b >= fresh.len() {
                true
            } else {
                listed[a] < fresh[b]
            };
            if take_listed {
                merged.push(listed[a]);
                a += 1;
            } else {
                merged.push(fresh[b]);
                b += 1;
            }
        }
        *listed = merged;
        let mut kept = Vec::new();
        let mut k = 0;
        while k < level.len() {
            if keep[k] {
                kept.push(level[k].1);
            }
            k += 1;
        }
        kept
    }

    /// Every resolved reference to the symbols, of any kind, one hop.
    pub fn references(&self, start: &[u32], limit: usize) -> Vec<WalkEdge> {
        self.walk(start, Direction::In, false, 1, limit)
    }

    /// Who calls the symbols, and who calls those, up to `depth` hops.
    pub fn callers(&self, start: &[u32], depth: u32, limit: usize) -> Vec<WalkEdge> {
        self.walk(start, Direction::In, true, depth, limit)
    }

    /// What the symbols call, and what those call, up to `depth` hops.
    pub fn callees(&self, start: &[u32], depth: u32, limit: usize) -> Vec<WalkEdge> {
        self.walk(start, Direction::Out, true, depth, limit)
    }

    /// Resolved references to a definition, and the strongest (lowest) tier among them.
    pub fn ref_count(&self, symbol: u32) -> (u64, Option<u8>) {
        let mut best: Option<u8> = None;
        let sites = self.sites_to(symbol);
        for site in sites {
            let tier = match self.resolver(*site, symbol) {
                Some(resolver) => resolver.tier(),
                None => continue,
            };
            best = match best {
                Some(known) => Some(if tier < known { tier } else { known }),
                None => Some(tier),
            };
        }
        (sites.len() as u64, best)
    }

    /// The symbols of a file in file order, at most `limit`.
    pub fn outline(&self, file: u32, limit: usize) -> Vec<u32> {
        self.symbols_touching(file, 0, u32::MAX, limit)
    }

    /// The symbols of a file whose spans touch the lines `first..=last` (from 1), in
    /// file order. `None` when the lines are not a range.
    pub fn symbols_in_span(
        &self,
        file: u32,
        first: u32,
        last: u32,
        limit: usize,
    ) -> Option<Vec<u32>> {
        if first == 0 || first > last {
            return None;
        }
        Some(self.symbols_touching(file, first, last, limit))
    }

    fn symbols_touching(&self, file: u32, first: u32, last: u32, limit: usize) -> Vec<u32> {
        let mut found = Vec::new();
        let (start, end) = self.file_symbols(file);
        let mut node = start;
        while node < end && found.len() < limit {
            if let Some(sym) = self.syms.get(node as usize) {
                if sym.start_line <= last && sym.end_line >= first {
                    found.push(node);
                }
            }
            node += 1;
        }
        found
    }

    /// The innermost symbol around a line: the shortest span that holds the line, the
    /// later one on a tie.
    pub fn enclosing_symbol(&self, file: u32, line: u32) -> Option<u32> {
        let (start, end) = self.file_symbols(file);
        let mut best: Option<(u32, u32)> = None;
        let mut node = start;
        while node < end {
            if let Some(sym) = self.syms.get(node as usize) {
                if sym.start_line <= line && sym.end_line >= line {
                    let span = sym.end_line.saturating_sub(sym.start_line);
                    let better = match best {
                        Some((known, _)) => span <= known,
                        None => true,
                    };
                    if better {
                        best = Some((span, node));
                    }
                }
            }
            node += 1;
        }
        match best {
            Some((_, node)) => Some(node),
            None => None,
        }
    }

    /// The symbols within `hops` edges of one, in either direction and of any kind,
    /// nearest first, at most `cap`. A symbol is next to the definitions the references
    /// inside it resolve to, and to the symbols that hold a reference to it.
    pub fn neighbours(&self, symbol: u32, hops: u32, cap: usize) -> Vec<Neighbour> {
        let mut found: Vec<Neighbour> = Vec::new();
        let mut seen = Bits::new(self.syms.len());
        if cap == 0 || !seen.insert(symbol) {
            return found;
        }
        let mut frontier: Vec<u32> = Vec::new();
        frontier.push(symbol);
        let mut depth = 1;
        while depth <= hops {
            let mut next: Vec<u32> = Vec::new();
            for node in &frontier {
                for site in self.sites_in(*node) {
                    for dst in row(&self.fwd_off, &self.fwd_dst, *site) {
                        if seen.insert(*dst) {
                            found.push(Neighbour {
                                symbol: *dst,
                                depth,
                            });
                            next.push(*dst);
                            if found.len() >= cap {
                                return found;
                            }
                        }
                    }
                }
                for site in self.sites_to(*node) {
                    let holder = match self.sites.get(*site as usize) {
                        Some(rec) => rec.enclosing,
                        None => NONE,
                    };
                    if holder != NONE && seen.insert(holder) {
                        found.push(Neighbour {
                            symbol: holder,
                            depth,
                        });
                        next.push(holder);
                        if found.len() >= cap {
                            return found;
                        }
                    }
                }
            }
            // Each hop reaches symbols not seen before, so this ends within as many
            // hops as there are symbols.
            if next.is_empty() || depth == u32::MAX {
                break;
            }
            frontier = next;
            depth += 1;
        }
        found
    }

    // ---- The map tool ----

    /// The other files a file has a resolved reference into, in path order.
    pub fn file_dependencies(&self, file: u32, limit: usize) -> &[u32] {
        first(row(&self.dep_off, &self.dep_dst, file), limit)
    }

    /// The other files with a resolved reference into a file, in path order.
    pub fn file_dependents(&self, file: u32, limit: usize) -> &[u32] {
        first(row(&self.use_off, &self.use_src, file), limit)
    }

    /// Files by the number of other files with a resolved reference into them, most
    /// first and then in path order; only those in `dir` when one is given.
    pub fn top_files(&self, dir: Option<&str>, limit: usize) -> Vec<FileDegree> {
        // The most depended on first: ordered by what the degree lacks, then by path.
        let mut ranked: Vec<(u32, u32)> = Vec::new();
        let mut file: u32 = 0;
        while (file as usize) < self.files.len() {
            let degree = row(&self.use_off, &self.use_src, file).len() as u32;
            if degree > 0 {
                ranked.push((u32::MAX - degree, file));
            }
            file += 1;
        }
        ranked.sort_unstable();
        let mut found = Vec::new();
        for (lacking, file) in ranked {
            if found.len() >= limit {
                break;
            }
            if in_dir(self.path(file), dir) {
                found.push(FileDegree {
                    file,
                    in_degree: u32::MAX - lacking,
                });
            }
        }
        found
    }

    /// How many directories there are. They are numbered in name order.
    pub fn dir_count(&self) -> u32 {
        self.dir_file.len() as u32
    }

    /// The directory a file is directly in.
    pub fn dir_of_file(&self, file: u32) -> Option<u32> {
        match self.file_dir.get(file as usize) {
            Some(dir) => Some(*dir),
            None => None,
        }
    }

    /// The name of a directory, without a trailing slash; empty for the top.
    pub fn dir_name(&self, dir: u32) -> &str {
        match self.dir_file.get(dir as usize) {
            Some(file) => dir_of(self.path(*file)),
            None => "",
        }
    }

    /// Which directories depend on which: for each pair of different directories with
    /// an edge between their files, how many pairs of files have one. In order of the
    /// two directories' names, at most `limit`.
    pub fn dir_dependencies(&self, limit: usize) -> Vec<DirEdge> {
        let mut pairs: Vec<(u32, u32)> = Vec::new();
        let mut file: u32 = 0;
        while (file as usize) < self.files.len() {
            let from = self.file_dir[file as usize];
            for other in row(&self.dep_off, &self.dep_dst, file) {
                let to = match self.file_dir.get(*other as usize) {
                    Some(to) => *to,
                    None => continue,
                };
                if to != from {
                    pairs.push((from, to));
                }
            }
            file += 1;
        }
        pairs.sort_unstable();
        let mut found: Vec<DirEdge> = Vec::new();
        for (from_dir, to_dir) in pairs {
            let same = match found.last() {
                Some(last) => last.from_dir == from_dir && last.to_dir == to_dir,
                None => false,
            };
            if same {
                let at = found.len() - 1;
                found[at].files += 1;
            } else {
                if found.len() >= limit {
                    break;
                }
                found.push(DirEdge {
                    from_dir,
                    to_dir,
                    files: 1,
                });
            }
        }
        found
    }
}

fn first<T>(list: &[T], limit: usize) -> &[T] {
    match list.get(..limit) {
        Some(part) => part,
        None => list,
    }
}

fn contains_sorted(sorted: &[[u32; 9]], wanted: &[u32; 9]) -> bool {
    let mut low = 0;
    let mut high = sorted.len();
    while low < high {
        let mid = low + (high - low) / 2;
        if sorted[mid] < *wanted {
            low = mid + 1;
        } else {
            high = mid;
        }
    }
    low < sorted.len() && sorted[low] == *wanted
}
