//! Tests of the whole crate: the linker against the reference's own edges, the linking
//! rules one by one, determinism, the invariants of the arrays, the queries against the
//! reference's expectations, and the bytes.

use crate::codec::{DecodeError, decode, encode, fnv1a};
use crate::csr::{Graph, NONE};
use crate::facts::{BlobFacts, DepFact, InputError, RefFact, Snapshot, SymFact, TreeEntry};
use crate::reference_rows::{self, Fx};
use crate::linker::{Edge, FUZZY_CAP, Resolver, link};
use crate::queries::{
    Direction, FileDegree, MAX_COUNTERPARTS, MAX_FRONTIER, Neighbour, WalkEdge, in_dir, normal_name,
};

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/// An edge as text, with what orders it: the reference's file, line and byte, then the
/// definition's file and place.
type Shown = ((u32, u32, u32, u32, u32), String);

/// A fixture as the input of this crate: one `BlobFacts` per distinct content.
fn input(fx: &Fx) -> (Snapshot, Vec<BlobFacts>) {
    let mut snapshot = Snapshot::default();
    let mut facts: Vec<BlobFacts> = Vec::new();
    for file in fx.files {
        snapshot.entries.push(TreeEntry {
            path: file.path.to_string(),
            blob: file.blob,
            lang: file.lang.map(str::to_string),
        });
        if facts.iter().any(|f| f.blob == file.blob) {
            continue;
        }
        let mut blob = BlobFacts {
            blob: file.blob,
            ..BlobFacts::default()
        };
        for s in file.syms {
            blob.syms.push(SymFact {
                local_id: s.0,
                parent: s.1,
                kind: s.2.to_string(),
                name: s.3.to_string(),
                qname: s.4.to_string(),
                start_line: s.5,
                end_line: s.6,
                start_byte: s.7,
                end_byte: s.8,
                signature: s.9.map(str::to_string),
                doc_start: s.10,
                doc_end: s.11,
            });
        }
        for r in file.refs {
            blob.refs.push(RefFact {
                local_id: r.0,
                kind: r.1.to_string(),
                name: r.2.to_string(),
                enclosing: r.3,
                line: r.4,
                start_byte: r.5,
                end_byte: r.6,
            });
        }
        for d in file.deps {
            blob.deps.push(DepFact {
                local_id: d.0,
                ecosystem: d.1.to_string(),
                role: d.2.to_string(),
                package: d.3.to_string(),
                version: d.4.map(str::to_string),
                scope: d.5.map(str::to_string),
                line: d.6,
            });
        }
        facts.push(blob);
    }
    (snapshot, facts)
}

fn graph_of(fx: &Fx) -> Graph {
    let (snapshot, facts) = input(fx);
    Graph::build(&snapshot, &facts).unwrap()
}

/// Edges as the reference's tests show them:
/// `from-path:line name -> to-path qname [kind resolver tier]`, in the order
/// `st.path, r.line, r.start_byte, dt.path, s.local_id`.
fn show_edges(snapshot: &Snapshot, facts: &[BlobFacts], edges: &[Edge]) -> Vec<String> {
    let mut entries: Vec<&TreeEntry> = snapshot.entries.iter().collect();
    entries.sort_by(|a, b| a.path.cmp(&b.path));
    let blob = |file: u32| {
        let entry = entries[file as usize];
        facts.iter().find(|f| f.blob == entry.blob).unwrap()
    };
    let mut rows: Vec<Shown> = Vec::new();
    for edge in edges {
        let r = blob(edge.src_file)
            .refs
            .iter()
            .find(|r| r.local_id == edge.src_ref)
            .unwrap();
        let s = blob(edge.dst_file)
            .syms
            .iter()
            .find(|s| s.local_id == edge.dst_sym)
            .unwrap();
        rows.push((
            (
                edge.src_file,
                r.line,
                r.start_byte,
                edge.dst_file,
                edge.dst_sym,
            ),
            format!(
                "{}:{} {} -> {} {} [{} {} {}]",
                entries[edge.src_file as usize].path,
                r.line,
                r.name,
                entries[edge.dst_file as usize].path,
                s.qname,
                r.kind,
                edge.resolver.label(),
                edge.resolver.tier()
            ),
        ));
    }
    rows.sort();
    rows.into_iter().map(|row| row.1).collect()
}

fn linked(fx: &Fx) -> Vec<String> {
    let (snapshot, facts) = input(fx);
    let edges = link(&snapshot, &facts).unwrap();
    show_edges(&snapshot, &facts, &edges)
}

/// The same lines, read back out of a graph's arrays.
fn show_graph(g: &Graph) -> Vec<String> {
    let mut rows: Vec<Shown> = Vec::new();
    for site in 0..g.site_count() {
        let rec = g.site(site).unwrap();
        let (targets, tiers) = g.site_edges(site);
        for (dst, tier) in targets.iter().zip(tiers) {
            let to = g.symbol(*dst).unwrap();
            let resolver = Resolver::from_tier(*tier).unwrap();
            rows.push((
                (rec.file, rec.line, rec.start_byte, to.file, *dst),
                format!(
                    "{}:{} {} -> {} {} [{} {} {}]",
                    g.path(rec.file),
                    rec.line,
                    g.string(rec.name),
                    g.path(to.file),
                    g.string(to.qname),
                    g.string(rec.kind),
                    resolver.label(),
                    resolver.tier()
                ),
            ));
        }
    }
    rows.sort();
    rows.into_iter().map(|row| row.1).collect()
}

/// `from-path:line (symbol) -> to-path symbol [kind resolver tier dN]`, as the
/// reference's query tests show a walk.
fn show_walk(g: &Graph, edges: &[WalkEdge]) -> Vec<String> {
    edges
        .iter()
        .map(|e| {
            let site = g.site(e.site).unwrap();
            let to = g.symbol(e.to).unwrap();
            let from = match e.from {
                Some(from) => g.string(g.symbol(from).unwrap().qname),
                None => "-",
            };
            format!(
                "{}:{} ({}) -> {} {} [{} {} {} d{}]",
                g.path(site.file),
                site.line,
                from,
                g.path(to.file),
                g.string(to.qname),
                g.string(site.kind),
                e.resolver.label(),
                e.resolver.tier(),
                e.depth
            )
        })
        .collect()
}

/// A file written by hand: its symbols and references in file order. Lines are the
/// position in each list, from 1.
struct Hand {
    path: &'static str,
    lang: Option<&'static str>,
    /// (kind, qualified name); the name is its last part.
    syms: Vec<(&'static str, &'static str)>,
    /// (kind, name as written, enclosing symbol).
    refs: Vec<(&'static str, &'static str, Option<u32>)>,
    /// (ecosystem, package) the file provides.
    provides: Vec<(&'static str, &'static str)>,
}

fn hand(
    path: &'static str,
    lang: &'static str,
    syms: &[(&'static str, &'static str)],
    refs: &[(&'static str, &'static str, Option<u32>)],
) -> Hand {
    Hand {
        path,
        lang: if lang.is_empty() { None } else { Some(lang) },
        syms: syms.to_vec(),
        refs: refs.to_vec(),
        provides: Vec::new(),
    }
}

fn manifest(path: &'static str, ecosystem: &'static str, package: &'static str) -> Hand {
    Hand {
        path,
        lang: None,
        syms: Vec::new(),
        refs: Vec::new(),
        provides: vec![(ecosystem, package)],
    }
}

fn by_hand(files: &[Hand]) -> (Snapshot, Vec<BlobFacts>) {
    let mut snapshot = Snapshot::default();
    let mut facts = Vec::new();
    for (index, file) in files.iter().enumerate() {
        let blob = 100 + index as u64;
        snapshot.entries.push(TreeEntry {
            path: file.path.to_string(),
            blob,
            lang: file.lang.map(str::to_string),
        });
        let mut out = BlobFacts {
            blob,
            ..BlobFacts::default()
        };
        for (local, (kind, qname)) in file.syms.iter().enumerate() {
            out.syms.push(SymFact {
                local_id: local as u32,
                kind: kind.to_string(),
                name: qname.rsplit('.').next().unwrap().to_string(),
                qname: qname.to_string(),
                start_line: local as u32 + 1,
                end_line: local as u32 + 1,
                ..SymFact::default()
            });
        }
        for (local, (kind, name, enclosing)) in file.refs.iter().enumerate() {
            out.refs.push(RefFact {
                local_id: local as u32,
                kind: kind.to_string(),
                name: name.to_string(),
                enclosing: *enclosing,
                line: local as u32 + 1,
                start_byte: local as u32,
                end_byte: local as u32 + 1,
            });
        }
        for (local, (ecosystem, package)) in file.provides.iter().enumerate() {
            out.deps.push(DepFact {
                local_id: local as u32,
                ecosystem: ecosystem.to_string(),
                role: "provides".to_string(),
                package: package.to_string(),
                ..DepFact::default()
            });
        }
        facts.push(out);
    }
    (snapshot, facts)
}

fn linked_by_hand(files: &[Hand]) -> Vec<String> {
    let (snapshot, facts) = by_hand(files);
    let edges = link(&snapshot, &facts).unwrap();
    show_edges(&snapshot, &facts, &edges)
}

/// A small generator (xorshift64*), so that shuffles are the same on every run.
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_f491_4f6c_dd1d)
    }

    fn below(&mut self, bound: usize) -> usize {
        (self.next() % bound as u64) as usize
    }

    fn shuffle<T>(&mut self, list: &mut [T]) {
        let mut i = list.len();
        while i > 1 {
            let j = self.below(i);
            i -= 1;
            list.swap(i, j);
        }
    }
}

fn shuffled(snapshot: &Snapshot, facts: &[BlobFacts], rng: &mut Rng) -> (Snapshot, Vec<BlobFacts>) {
    let mut snapshot = snapshot.clone();
    let mut facts = facts.to_vec();
    rng.shuffle(&mut snapshot.entries);
    rng.shuffle(&mut facts);
    for blob in &mut facts {
        rng.shuffle(&mut blob.syms);
        rng.shuffle(&mut blob.refs);
        rng.shuffle(&mut blob.deps);
    }
    (snapshot, facts)
}

/// Every invariant of a graph's arrays.
fn check(g: &Graph) {
    let (files, syms, sites, edges) = (
        g.file_count() as usize,
        g.symbol_count() as usize,
        g.site_count() as usize,
        g.edge_count() as usize,
    );
    let ascends = |offsets: &[u32], count: usize, total: usize| {
        assert_eq!(offsets.len(), count + 1);
        assert_eq!(offsets[0], 0);
        assert_eq!(offsets[count] as usize, total);
        assert!(offsets.windows(2).all(|w| w[0] <= w[1]));
    };
    // Strings: distinct and in order.
    ascends(&g.str_off, g.string_count() as usize, g.str_text.len());
    for id in 1..g.string_count() {
        assert!(g.string(id - 1) < g.string(id));
    }
    // Files in path order, each with its run of symbols and sites.
    ascends(&g.file_sym, files, syms);
    ascends(&g.file_site, files, sites);
    for file in 0..files as u32 {
        let rec = g.file(file).unwrap();
        assert!(rec.path < g.string_count());
        assert!(rec.lang == NONE || rec.lang < g.string_count());
        if file > 0 {
            assert!(g.path(file - 1) < g.path(file));
        }
        assert_eq!(g.file_by_path(g.path(file)), Some(file));
        let (start, end) = g.file_symbols(file);
        for node in start..end {
            let sym = g.symbol(node).unwrap();
            assert_eq!(sym.file, file);
            assert!(sym.parent == NONE || (start..end).contains(&sym.parent));
            assert_eq!(g.symbol_local_id(node), Some(node - start));
            for id in [sym.kind, sym.name, sym.qname] {
                assert!(id < g.string_count());
            }
            assert!(sym.signature == NONE || sym.signature < g.string_count());
        }
        let (first, last) = g.file_sites(file);
        for site in first..last {
            let rec = g.site(site).unwrap();
            assert_eq!(rec.file, file);
            assert!(rec.enclosing == NONE || (start..end).contains(&rec.enclosing));
            if site > first {
                assert!(g.site(site - 1).unwrap().local_id < rec.local_id);
            }
        }
    }
    // Forward rows: targets are symbols, ascending; tiers are 2, 3 or 4.
    ascends(&g.fwd_off, sites, edges);
    assert_eq!(g.fwd_dst.len(), edges);
    assert_eq!(g.fwd_res.len(), edges);
    let mut forward: Vec<(u32, u32)> = Vec::new();
    for site in 0..sites as u32 {
        let (targets, tiers) = g.site_edges(site);
        assert_eq!(targets.len(), tiers.len());
        assert!(targets.len() <= FUZZY_CAP);
        assert!(targets.windows(2).all(|w| w[0] < w[1]));
        for (dst, tier) in targets.iter().zip(tiers) {
            assert!((*dst as usize) < syms);
            assert!(Resolver::from_tier(*tier).is_some());
            assert_eq!(g.resolver(site, *dst), Resolver::from_tier(*tier));
            forward.push((site, *dst));
        }
    }
    // Reverse rows: every forward edge exactly once, and nothing else.
    ascends(&g.rev_off, syms, edges);
    let mut reverse: Vec<(u32, u32)> = Vec::new();
    for dst in 0..syms as u32 {
        let row = g.sites_to(dst);
        assert!(row.windows(2).all(|w| w[0] < w[1]));
        for site in row {
            reverse.push((*site, dst));
        }
    }
    for edge in &forward {
        assert_eq!(reverse.iter().filter(|e| *e == edge).count(), 1);
    }
    reverse.sort();
    assert_eq!(forward, reverse);
    // The sites inside each symbol.
    let inside = g.sites.iter().filter(|s| s.enclosing != NONE).count();
    ascends(&g.enc_off, syms, inside);
    for node in 0..syms as u32 {
        let row = g.sites_in(node);
        assert!(row.windows(2).all(|w| w[0] < w[1]));
        for site in row {
            assert_eq!(g.site(*site).unwrap().enclosing, node);
        }
    }
    // Symbols by name.
    let mut all: Vec<u32> = g.by_name.clone();
    assert!(
        g.by_name
            .windows(2)
            .all(|w| (g.syms[w[0] as usize].name, w[0]) < (g.syms[w[1] as usize].name, w[1]))
    );
    all.sort();
    assert_eq!(all, (0..syms as u32).collect::<Vec<u32>>());
    // File rows: the distinct pairs of different files with an edge, both ways.
    let mut pairs: Vec<(u32, u32)> = forward
        .iter()
        .map(|(site, dst)| (g.sites[*site as usize].file, g.syms[*dst as usize].file))
        .filter(|(a, b)| a != b)
        .collect();
    pairs.sort();
    pairs.dedup();
    ascends(&g.dep_off, files, pairs.len());
    ascends(&g.use_off, files, pairs.len());
    let mut out: Vec<(u32, u32)> = Vec::new();
    let mut back: Vec<(u32, u32)> = Vec::new();
    for file in 0..files as u32 {
        for other in g.file_dependencies(file, usize::MAX) {
            out.push((file, *other));
        }
        for other in g.file_dependents(file, usize::MAX) {
            back.push((*other, file));
        }
    }
    back.sort();
    assert_eq!(out, pairs);
    assert_eq!(back, pairs);
    // Directories in name order.
    assert_eq!(g.file_dir.len(), files);
    for dir in 0..g.dir_count() {
        if dir > 0 {
            assert!(g.dir_name(dir - 1) < g.dir_name(dir));
        }
    }
    for file in 0..files as u32 {
        let dir = g.dir_of_file(file).unwrap();
        let path = g.path(file);
        let want = path.rfind('/').map(|at| &path[..at]).unwrap_or("");
        assert_eq!(g.dir_name(dir), want);
    }
}

/// Every query, with ids in and out of range. The answers are not looked at: this is
/// for graphs decoded from damaged bytes, which must be safe to walk.
fn exercise(g: &Graph) {
    let syms = g.symbol_count();
    let ids = [0, 1, syms / 2, syms.saturating_sub(1), syms, NONE];
    for id in ids {
        g.counterparts(id);
        g.ref_count(id);
        g.neighbours(id, 3, 50);
        g.references(&[id], 50);
        g.callers(&[id, id], 5, 50);
        g.callees(&[id], 5, 50);
        g.outline(id, 50);
        g.symbols_in_span(id, 1, 9, 50);
        g.enclosing_symbol(id, 3);
        g.file_dependencies(id, 3);
        g.file_dependents(id, 3);
        g.dir_name(id);
        g.dir_of_file(id);
        g.path(id);
        g.string(id);
        g.site_edges(id);
        g.sites_in(id);
        g.sites_to(id);
        g.symbol_local_id(id);
    }
    let all: Vec<u32> = (0..syms).collect();
    g.callers(&all, 5, 1000);
    g.callees(&all, 5, 1000);
    for id in 0..g.string_count().min(40) {
        g.definitions(g.string(id), &[], 10);
        g.file_by_path(g.string(id));
    }
    g.top_files(None, 10);
    g.top_files(Some("src"), 10);
    g.dir_dependencies(10);
}

// ---------------------------------------------------------------------------
// The linker against the reference
// ---------------------------------------------------------------------------

/// The linker and the graph give the edges the reference's linker made of the same rows.
fn same_as_reference(fx: &Fx) {
    assert_eq!(linked(fx), fx.edges);
    let g = graph_of(fx);
    assert_eq!(show_graph(&g), fx.edges);
    check(&g);
}

#[test]
fn rust_use_paths_are_followed_to_files() {
    same_as_reference(&reference_rows::RUST_USE_PATHS_ARE_FOLLOWED_TO_FILES);
    let found = linked(&reference_rows::RUST_USE_PATHS_ARE_FOLLOWED_TO_FILES);
    // The reference's own assertions, a few of them: an alias, a path written out in
    // full, and a name that came from outside the tree.
    assert!(found.contains(&"src/main.rs:10 r -> src/util.rs round [call import 2]".to_string()));
    assert!(
        found.contains(
            &"src/main.rs:12 crate::store::db::open -> src/store/db.rs open [call import 2]"
                .to_string()
        )
    );
    assert!(found.contains(
        &"src/store/db.rs:1 super::Shard -> src/store/mod.rs Shard [type import 2]".to_string()
    ));
    assert!(!found.iter().any(|e| e.starts_with("src/main.rs:13")));
    assert!(!found.iter().any(|e| e.starts_with("src/main.rs:6")));
}

#[test]
fn rust_methods_resolve_through_self_and_type_names() {
    same_as_reference(&reference_rows::RUST_METHODS_RESOLVE_THROUGH_SELF_AND_TYPE_NAMES);
}

#[test]
fn several_candidates_are_fuzzy_and_capped() {
    same_as_reference(&reference_rows::SEVERAL_CANDIDATES_ARE_FUZZY_AND_CAPPED);
    let found = linked(&reference_rows::SEVERAL_CANDIDATES_ARE_FUZZY_AND_CAPPED);
    assert_eq!(found.len(), FUZZY_CAP);
    for (i, edge) in found.iter().enumerate() {
        assert_eq!(
            *edge,
            format!("app/main.py:2 handle -> pkg{i:02}/a.py handle [call fuzzy 4]")
        );
    }
}

#[test]
fn the_same_file_and_the_same_directory_decide_between_candidates() {
    same_as_reference(&reference_rows::THE_SAME_FILE_AND_THE_SAME_DIRECTORY_DECIDE_BETWEEN_CANDIDATES);
}

#[test]
fn python_imports() {
    same_as_reference(&reference_rows::PYTHON_IMPORTS);
}

#[test]
fn javascript_and_typescript_imports() {
    same_as_reference(&reference_rows::JAVASCRIPT_AND_TYPESCRIPT_IMPORTS);
}

#[test]
fn go_packages() {
    same_as_reference(&reference_rows::GO_PACKAGES);
}

#[test]
fn java_imports_and_implicit_this() {
    same_as_reference(&reference_rows::JAVA_IMPORTS_AND_IMPLICIT_THIS);
}

#[test]
fn c_includes_lead_to_the_header() {
    same_as_reference(&reference_rows::C_INCLUDES_LEAD_TO_THE_HEADER);
}

#[test]
fn csharp_namespaces_and_ruby_requires() {
    same_as_reference(&reference_rows::CSHARP_NAMESPACES_AND_RUBY_REQUIRES);
}

#[test]
fn languages_do_not_link_to_each_other() {
    same_as_reference(&reference_rows::LANGUAGES_DO_NOT_LINK_TO_EACH_OTHER);
    assert!(linked(&reference_rows::LANGUAGES_DO_NOT_LINK_TO_EACH_OTHER).is_empty());
}

#[test]
fn one_content_at_two_paths_gives_edges_from_both() {
    same_as_reference(&reference_rows::ONE_CONTENT_AT_TWO_PATHS_GIVES_EDGES_FROM_BOTH);
    assert_eq!(
        linked(&reference_rows::ONE_CONTENT_AT_TWO_PATHS_GIVES_EDGES_FROM_BOTH),
        [
            "a/x.py:2 g -> a/x.py g [call unique-name 3]",
            "b/x.py:2 g -> b/x.py g [call unique-name 3]",
        ]
    );
}

#[test]
fn a_relink_gives_the_same_rows_whatever_the_ids() {
    let fx = &reference_rows::A_RELINK_GIVES_THE_SAME_ROWS_WHATEVER_THE_IDS;
    same_as_reference(fx);
    // The same tree with other content ids, given in another order.
    let (mut snapshot, mut facts) = input(fx);
    for entry in &mut snapshot.entries {
        entry.blob = 9000 - entry.blob * 7;
    }
    for blob in &mut facts {
        blob.blob = 9000 - blob.blob * 7;
    }
    snapshot.entries.reverse();
    facts.reverse();
    let edges = link(&snapshot, &facts).unwrap();
    assert!(!edges.is_empty());
    assert_eq!(show_edges(&snapshot, &facts, &edges), fx.edges);
    let (first, first_facts) = input(fx);
    assert_eq!(link(&first, &first_facts).unwrap(), edges);
}

#[test]
fn imports_that_lead_nowhere_resolve_to_nothing() {
    same_as_reference(&reference_rows::IMPORTS_THAT_LEAD_NOWHERE_RESOLVE_TO_NOTHING);
}

#[test]
fn an_empty_tree_and_a_tree_without_symbols_link_to_nothing() {
    assert_eq!(link(&Snapshot::default(), &[]).unwrap(), []);
    let empty = Graph::build(&Snapshot::default(), &[]).unwrap();
    check(&empty);
    exercise(&empty);
    assert_eq!((empty.file_count(), empty.edge_count()), (0, 0));
    same_as_reference(&reference_rows::AN_EMPTY_TREE_AND_A_TREE_WITHOUT_SYMBOLS_LINK_TO_NOTHING);
    let g = graph_of(&reference_rows::AN_EMPTY_TREE_AND_A_TREE_WITHOUT_SYMBOLS_LINK_TO_NOTHING);
    // The import of the `.proto` file is a site all the same.
    assert_eq!((g.site_count(), g.edge_count()), (1, 0));
}

#[test]
fn the_other_fixtures_link_as_the_reference_does() {
    for (name, fx) in reference_rows::ALL {
        assert_eq!(linked(fx), fx.edges, "{name}");
    }
}

// ---------------------------------------------------------------------------
// The linking rules, one by one
// ---------------------------------------------------------------------------

#[test]
fn a_reference_only_means_a_definition_of_a_kind_it_can() {
    let found = linked_by_hand(&[hand(
        "a.rs",
        "rust",
        &[
            ("function", "run"),
            ("struct", "Client"),
            ("method", "Client.price"),
            ("const", "LIMIT"),
            ("macro", "twice"),
            ("function", "twice"),
            ("var", "state"),
            ("trait", "Shape"),
        ],
        &[
            // An unqualified call is not a method in Rust, nor a constant, nor a variable.
            ("call", "price", Some(0)),
            ("call", "LIMIT", Some(0)),
            ("call", "state", Some(0)),
            // A macro call means a macro; a plain call of the same name, the function
            // or the macro.
            ("call", "twice!", Some(0)),
            ("call", "twice", Some(0)),
            // A type position means a type.
            ("type", "Client", Some(0)),
            ("type", "run", Some(0)),
            ("type", "Shape", Some(0)),
            // A call of a struct's name is its constructor.
            ("call", "Client", Some(0)),
            ("call", "Shape", Some(0)),
        ],
    )]);
    assert_eq!(
        found,
        [
            "a.rs:4 twice! -> a.rs twice [call unique-name 3]",
            "a.rs:5 twice -> a.rs twice [call fuzzy 4]",
            "a.rs:5 twice -> a.rs twice [call fuzzy 4]",
            "a.rs:6 Client -> a.rs Client [type unique-name 3]",
            "a.rs:8 Shape -> a.rs Shape [type unique-name 3]",
            "a.rs:9 Client -> a.rs Client [call unique-name 3]",
        ]
    );
}

#[test]
fn a_qualified_name_is_matched_by_its_last_two_parts() {
    let found = linked_by_hand(&[hand(
        "a.rs",
        "rust",
        &[
            ("function", "run"),
            ("struct", "Client"),
            ("method", "Client.price"),
            ("struct", "Other"),
            ("method", "Other.price"),
            ("struct", "Widget"),
            ("const", "Client.LIMIT"),
            ("method", "Deep.render"),
        ],
        &[
            ("call", "Client::price", Some(0)),
            ("call", "Other.price", Some(0)),
            // A constant can be called for when it is qualified.
            ("call", "Client::LIMIT", Some(0)),
            // `Type::new` where no `new` is written out is the type.
            ("call", "Widget::new", Some(0)),
            // A receiver that reads like a variable: a method, whichever type has it.
            ("call", "client.price", Some(0)),
            ("call", "view.render", Some(0)),
            // A capitalised receiver or a path that matched nothing is not ours.
            ("call", "Math.render", Some(0)),
            ("call", "view::render", Some(0)),
            // An expression's method.
            ("call", ".render", Some(0)),
            // A type qualified by a namespace this tree does not define.
            ("type", "std::Widget", Some(0)),
        ],
    )]);
    assert_eq!(
        found,
        [
            "a.rs:1 Client::price -> a.rs Client.price [call unique-name 3]",
            "a.rs:2 Other.price -> a.rs Other.price [call unique-name 3]",
            "a.rs:3 Client::LIMIT -> a.rs Client.LIMIT [call unique-name 3]",
            "a.rs:4 Widget::new -> a.rs Widget [call unique-name 3]",
            "a.rs:5 client.price -> a.rs Client.price [call fuzzy 4]",
            "a.rs:5 client.price -> a.rs Other.price [call fuzzy 4]",
            "a.rs:6 view.render -> a.rs Deep.render [call unique-name 3]",
            "a.rs:9 .render -> a.rs Deep.render [call unique-name 3]",
        ]
    );
}

#[test]
fn self_calls_look_in_the_enclosing_type_first() {
    let found = linked_by_hand(&[
        hand(
            "a.py",
            "python",
            &[
                ("class", "A"),
                ("method", "A.run"),
                ("method", "A.step"),
                ("class", "B"),
                ("method", "B.step"),
                ("method", "B.only"),
                ("function", "A.run.inner"),
            ],
            &[
                ("call", "self.step", Some(1)),
                // Not in its own type: a method, whichever type has it.
                ("call", "self.only", Some(1)),
                // From a function nested in a method, the owner is two parts up.
                ("call", "self.step", Some(6)),
                // Without `self.`, Python has no implicit receiver: no method is meant.
                ("call", "step", Some(1)),
                // Not inside any symbol: both methods are candidates.
                ("call", "self.step", None),
                // An enclosing symbol that is not there is no enclosing symbol.
                ("call", "self.step", Some(99)),
            ],
        ),
        hand(
            "B.java",
            "java",
            &[("class", "B"), ("method", "B.run"), ("method", "B.step")],
            // Java calls its own methods without `this.`.
            &[("call", "step", Some(1)), ("call", "this.step", Some(1))],
        ),
    ]);
    assert_eq!(
        found,
        [
            "B.java:1 step -> B.java B.step [call unique-name 3]",
            "B.java:2 this.step -> B.java B.step [call unique-name 3]",
            "a.py:1 self.step -> a.py A.step [call unique-name 3]",
            "a.py:2 self.only -> a.py B.only [call unique-name 3]",
            "a.py:3 self.step -> a.py A.step [call unique-name 3]",
            "a.py:5 self.step -> a.py A.step [call fuzzy 4]",
            "a.py:5 self.step -> a.py B.step [call fuzzy 4]",
            "a.py:6 self.step -> a.py A.step [call fuzzy 4]",
            "a.py:6 self.step -> a.py B.step [call fuzzy 4]",
        ]
    );
}

#[test]
fn a_crate_of_the_same_tree_is_found_by_its_package_name() {
    let found = linked_by_hand(&[
        manifest("Cargo.toml", "cargo", "app"),
        manifest("crates/my-util/Cargo.toml", "cargo", "my-util"),
        hand(
            "crates/my-util/src/lib.rs",
            "rust",
            &[("function", "round")],
            &[],
        ),
        hand("other/lib.rs", "rust", &[("function", "round")], &[]),
        hand(
            "src/main.rs",
            "rust",
            &[("function", "main")],
            &[
                ("import", "my_util::round", None),
                ("call", "round", Some(0)),
                ("call", "my_util::round", Some(0)),
                // A crate that is not in the tree: its names are not ours.
                ("import", "serde::round as other_round", None),
                ("call", "other_round", Some(0)),
                ("call", "serde::round", Some(0)),
            ],
        ),
    ]);
    assert_eq!(
        found,
        [
            "src/main.rs:1 my_util::round -> crates/my-util/src/lib.rs round [import import 2]",
            "src/main.rs:2 round -> crates/my-util/src/lib.rs round [call import 2]",
            "src/main.rs:3 my_util::round -> crates/my-util/src/lib.rs round [call import 2]",
        ]
    );
}

#[test]
fn a_go_import_without_a_module_file_is_found_by_the_tail_of_its_path() {
    let found = linked_by_hand(&[
        hand(
            "main.go",
            "go",
            &[("module", "main"), ("function", "main")],
            &[
                ("import", "example.test/acme/x/store", None),
                ("import", "fmt", None),
                ("call", "store.Open", Some(1)),
                ("call", "fmt.Println", Some(1)),
            ],
        ),
        hand(
            "x/store/store.go",
            "go",
            &[("module", "store"), ("function", "Open")],
            &[],
        ),
        // A directory named like a standard package is never a match: one part only.
        hand(
            "fmt/print.go",
            "go",
            &[("module", "fmt"), ("function", "Println")],
            &[],
        ),
    ]);
    assert_eq!(
        found,
        [
            "main.go:1 example.test/acme/x/store -> x/store/store.go store [import import 2]",
            "main.go:3 store.Open -> x/store/store.go Open [call import 2]",
        ]
    );
}

/// `export * from` is followed three files on from the imported one, and no further.
#[test]
fn re_exports_are_followed_a_few_files_and_no_further() {
    let chain = |defined_in: &'static str| {
        let mut files = vec![hand(
            "a.ts",
            "typescript",
            &[("function", "run")],
            &[("import", "./b#f", None), ("call", "f", Some(0))],
        )];
        for (path, next) in [
            ("b.ts", "./c#*"),
            ("c.ts", "./d#*"),
            ("d.ts", "./e#*"),
            ("e.ts", "./g#*"),
            ("g.ts", ""),
        ] {
            let syms: &[(&str, &str)] = if path == defined_in {
                &[("function", "f")]
            } else {
                &[]
            };
            let refs: &[(&str, &str, Option<u32>)] = if next.is_empty() {
                &[]
            } else {
                &[("import", next, None)]
            };
            files.push(hand(path, "typescript", syms, refs));
        }
        linked_by_hand(&files)
    };
    assert_eq!(
        chain("e.ts"),
        [
            "a.ts:1 ./b#f -> e.ts f [import import 2]",
            "a.ts:2 f -> e.ts f [call import 2]",
        ]
    );
    // One file further the import finds nothing; the call is left to the name alone.
    assert_eq!(chain("g.ts"), ["a.ts:2 f -> g.ts f [call unique-name 3]"]);
}

#[test]
fn files_without_a_language_and_references_of_other_kinds_get_no_edges() {
    let (snapshot, facts) = by_hand(&[
        hand(
            "notes.txt",
            "",
            &[("function", "f")],
            &[("call", "f", None), ("import", "f", None)],
        ),
        hand(
            "a.py",
            "python",
            &[("function", "f")],
            &[
                ("route", "f", Some(0)),
                ("client_url", "f", Some(0)),
                ("call", "f", Some(0)),
            ],
        ),
    ]);
    let edges = link(&snapshot, &facts).unwrap();
    assert_eq!(
        show_edges(&snapshot, &facts, &edges),
        ["a.py:3 f -> a.py f [call unique-name 3]"]
    );
    // Every reference is a site of the graph, linked or not.
    let g = Graph::build(&snapshot, &facts).unwrap();
    assert_eq!((g.site_count(), g.edge_count()), (5, 1));
    check(&g);
}

#[test]
fn symbols_after_a_gap_in_the_ids_are_not_there() {
    let (snapshot, mut facts) = by_hand(&[hand(
        "a.py",
        "python",
        &[("function", "f"), ("function", "g"), ("function", "h")],
        &[
            ("call", "f", None),
            ("call", "g", None),
            ("call", "h", None),
        ],
    )]);
    facts[0].syms[1].local_id = 7;
    let edges = link(&snapshot, &facts).unwrap();
    assert_eq!(
        show_edges(&snapshot, &facts, &edges),
        ["a.py:1 f -> a.py f [call unique-name 3]"]
    );
    let g = Graph::build(&snapshot, &facts).unwrap();
    assert_eq!(g.symbol_count(), 1);
    check(&g);
}

#[test]
fn input_that_a_key_forbids_is_an_error_not_a_graph() {
    let (mut snapshot, mut facts) = by_hand(&[hand("a.py", "python", &[("function", "f")], &[])]);
    snapshot.entries.push(snapshot.entries[0].clone());
    assert_eq!(
        Graph::build(&snapshot, &facts).err(),
        Some(InputError::DuplicatePath("a.py".to_string()))
    );
    snapshot.entries.pop();
    facts.push(facts[0].clone());
    assert_eq!(
        link(&snapshot, &facts).err(),
        Some(InputError::DuplicateBlob(100))
    );
    facts.pop();
    let twin = facts[0].syms[0].clone();
    facts[0].syms.push(twin);
    assert_eq!(
        Graph::build(&snapshot, &facts).err(),
        Some(InputError::DuplicateLocalId(100))
    );
}

/// Names no extractor writes: empty, only separators, not ASCII, very long. Nothing
/// panics, and what links is the same in any order.
#[test]
fn hostile_names_and_paths_do_not_panic() {
    let names: Vec<String> = vec![
        "",
        ".",
        "..",
        "::",
        "!",
        "a!",
        "!!",
        " as ",
        "a as ",
        " as b",
        "#",
        "a#",
        "#b",
        "./#*",
        "../../..",
        "/",
        "//",
        "a//b",
        "<>",
        "<",
        ">",
        "-",
        "->",
        "?.",
        "é",
        "é.ü",
        "中::文",
        "\u{a0}",
        "a\u{2003}as\u{2003}b",
        "self",
        "self.",
        "this.x",
        ".x",
        "x.",
        "*",
        "a.*",
        "a::*",
        "crate",
        "crate::",
        "super::super::super",
        "self::self",
        "new",
        "A::new",
        "\0",
        "a\0b",
        "😀.😀",
        "𝒶.b",
    ]
    .into_iter()
    .map(str::to_string)
    .chain([".".repeat(2000), "a::".repeat(700), "../".repeat(900)])
    .collect();
    let langs = [
        "rust",
        "python",
        "typescript",
        "javascript",
        "go",
        "java",
        "c",
        "cpp",
        "c_sharp",
        "ruby",
        "",
        "cobol",
    ];
    let paths = [
        "",
        "/",
        "a",
        "a/",
        "/a",
        "a//b",
        "src/lib.rs",
        "src/a/mod.rs",
        "é/ü.py",
        "lib/x.rb",
        "x/__init__.py",
        "Cargo.toml",
    ];
    let mut snapshot = Snapshot::default();
    let mut facts = Vec::new();
    let mut rng = Rng(0x9e37_79b9_7f4a_7c15);
    for (index, path) in paths.iter().enumerate() {
        let blob = index as u64;
        snapshot.entries.push(TreeEntry {
            path: path.to_string(),
            blob,
            lang: Some(langs[index % langs.len()].to_string()).filter(|l| !l.is_empty()),
        });
        let mut out = BlobFacts {
            blob,
            ..BlobFacts::default()
        };
        for (local, name) in names.iter().enumerate() {
            let kinds = [
                "function", "method", "module", "class", "macro", "nonsense", "",
            ];
            out.syms.push(SymFact {
                local_id: local as u32,
                parent: Some(rng.next() as u32),
                kind: kinds[rng.below(kinds.len())].to_string(),
                name: name.clone(),
                qname: names[rng.below(names.len())].clone() + "." + name,
                start_line: rng.next() as u32,
                end_line: rng.next() as u32,
                ..SymFact::default()
            });
            let kinds = ["call", "import", "type", "route", ""];
            out.refs.push(RefFact {
                local_id: rng.next() as u32 | (1 << (local % 31)),
                kind: kinds[rng.below(kinds.len())].to_string(),
                name: names[rng.below(names.len())].clone(),
                enclosing: Some(rng.next() as u32 % 60),
                line: rng.next() as u32,
                ..RefFact::default()
            });
        }
        for (local, eco) in ["cargo", "go", "npm", "gem"].iter().enumerate() {
            out.deps.push(DepFact {
                local_id: local as u32,
                ecosystem: eco.to_string(),
                role: "provides".to_string(),
                package: names[rng.below(names.len())].clone(),
                ..DepFact::default()
            });
        }
        // Reference ids are random: keep the first of any two that are equal.
        out.refs.sort_by_key(|r| r.local_id);
        out.refs.dedup_by_key(|r| r.local_id);
        facts.push(out);
    }
    let g = Graph::build(&snapshot, &facts).unwrap();
    check(&g);
    exercise(&g);
    let (other, other_facts) = shuffled(&snapshot, &facts, &mut rng);
    assert_eq!(
        encode(&Graph::build(&other, &other_facts).unwrap()),
        encode(&g)
    );
    assert_eq!(decode(&encode(&g)).unwrap(), g);
}

// ---------------------------------------------------------------------------
// Determinism
// ---------------------------------------------------------------------------

#[test]
fn the_same_input_in_any_order_builds_the_same_bytes() {
    let mut rng = Rng(0x0123_4567_89ab_cdef);
    for (name, fx) in reference_rows::ALL {
        let (snapshot, facts) = input(fx);
        let graph = Graph::build(&snapshot, &facts).unwrap();
        let bytes = encode(&graph);
        let edges = link(&snapshot, &facts).unwrap();
        for _ in 0..8 {
            let (other, other_facts) = shuffled(&snapshot, &facts, &mut rng);
            assert_eq!(link(&other, &other_facts).unwrap(), edges, "{name}");
            let again = Graph::build(&other, &other_facts).unwrap();
            assert_eq!(again, graph, "{name}");
            assert_eq!(encode(&again), bytes, "{name}");
        }
    }
}

#[test]
fn content_ids_and_unused_facts_change_nothing_but_the_ids_stored() {
    let (snapshot, facts) = input(&reference_rows::JAVASCRIPT_AND_TYPESCRIPT_IMPORTS);
    let graph = Graph::build(&snapshot, &facts).unwrap();
    let mut renamed = snapshot.clone();
    let mut renamed_facts = facts.clone();
    for entry in &mut renamed.entries {
        entry.blob = u64::MAX - entry.blob * 31;
    }
    for blob in &mut renamed_facts {
        blob.blob = u64::MAX - blob.blob * 31;
    }
    // Facts of a content no file has.
    renamed_facts.push(BlobFacts {
        blob: 5,
        syms: vec![SymFact {
            kind: "function".to_string(),
            name: "quote".to_string(),
            qname: "quote".to_string(),
            ..SymFact::default()
        }],
        ..BlobFacts::default()
    });
    let mut other = Graph::build(&renamed, &renamed_facts).unwrap();
    assert_ne!(other, graph);
    for (rec, was) in other.files.iter_mut().zip(&graph.files) {
        assert_eq!(rec.blob, u64::MAX - was.blob * 31);
        rec.blob = was.blob;
    }
    assert_eq!(other, graph);
}

// ---------------------------------------------------------------------------
// The arrays
// ---------------------------------------------------------------------------

#[test]
fn every_fixture_builds_arrays_that_keep_the_invariants() {
    for (name, fx) in reference_rows::ALL {
        let g = graph_of(fx);
        check(&g);
        exercise(&g);
        assert_eq!(show_graph(&g), fx.edges, "{name}");
        assert_eq!(g.edge_count() as usize, fx.edges.len(), "{name}");
        assert_eq!(g.file_count() as usize, fx.files.len(), "{name}");
    }
}

#[test]
fn nodes_strings_and_rows_are_where_the_layout_says() {
    let g = graph_of(&reference_rows::QUERY_FILES);
    let price = g.file_by_path("src/price.rs").unwrap();
    assert_eq!(g.path(price), "src/price.rs");
    assert_eq!(g.string(g.file(price).unwrap().lang), "rust");
    assert_eq!(
        g.file(g.file_by_path("README.md").unwrap()).unwrap().lang,
        NONE
    );
    assert_eq!(g.file_by_path("src/price"), None);
    assert_eq!(g.file_by_path("rust"), None);
    // A symbol is its file's first node plus its `local_id`.
    let (start, end) = g.file_symbols(price);
    assert_eq!(end - start, 5);
    let method = g.symbol(start + 3).unwrap();
    assert_eq!(g.string(method.qname), "Client.price");
    assert_eq!(g.string(method.kind), "method");
    assert_eq!(method.parent, start);
    assert_eq!(
        g.string_opt(method.signature),
        Some("pub fn price(&self) -> u32")
    );
    assert_eq!(g.symbol_local_id(start + 3), Some(3));
    assert!(method.doc_start != NONE && method.doc_end != NONE);
    assert_eq!(g.symbol(start + 4).unwrap().doc_start, NONE);
    // Each string is stored once.
    assert_eq!(g.string_id("Client.price"), Some(method.qname));
    assert_eq!(g.string_id("no such string"), None);
    assert_eq!(g.string(NONE), "");
    assert_eq!(g.string_opt(NONE), None);
    // The site of `self.round()` resolves to `Client.round`, which knows it.
    let round = start + 4;
    let sites = g.sites_to(round);
    assert_eq!(sites.len(), 1);
    let site = g.site(sites[0]).unwrap();
    assert_eq!(
        (g.string(site.name), site.line, site.enclosing),
        ("self.round", 13, start + 3)
    );
    assert_eq!(g.site_edges(sites[0]), (&[round][..], &[3u8][..]));
    assert_eq!(g.sites_in(start + 3), sites);
    assert_eq!(g.resolver(sites[0], round), Some(Resolver::UniqueName));
    assert_eq!(g.resolver(sites[0], start), None);
    // Out of range is empty, not a panic.
    assert_eq!(g.sites_to(NONE), &[] as &[u32]);
    assert_eq!(g.file_symbols(NONE), (0, 0));
    assert!(g.symbol(g.symbol_count()).is_none());
}

// ---------------------------------------------------------------------------
// Queries, against the reference's `query.rs` tests
// ---------------------------------------------------------------------------

fn defs(g: &Graph, name: &str) -> Vec<u32> {
    g.definitions(name, &[], 100).unwrap()
}

fn qnames(g: &Graph, nodes: &[u32]) -> Vec<String> {
    nodes
        .iter()
        .map(|n| g.string(g.symbol(*n).unwrap().qname).to_string())
        .collect()
}

#[test]
fn definitions_by_name_and_by_qualified_name() {
    let g = graph_of(&reference_rows::QUERY_FILES);
    let found = defs(&g, "Client");
    assert_eq!(found.len(), 1);
    let client = g.symbol(found[0]).unwrap();
    assert_eq!(g.string(client.kind), "struct");
    assert_eq!(g.path(client.file), "src/price.rs");
    assert_eq!((client.start_line, client.end_line), (2, 4));
    assert_eq!(g.string(client.qname), "Client");
    // A qualified name, in either spelling.
    for name in [
        "Client.price",
        "Client::price",
        " Client->price ",
        ".Client.price.",
    ] {
        let found = defs(&g, name);
        assert_eq!(found.len(), 1, "{name}");
        let price = g.symbol(found[0]).unwrap();
        assert_eq!(g.string(price.qname), "Client.price");
        assert_eq!(g.string(price.kind), "method");
        assert_eq!(g.string(price.signature), "pub fn price(&self) -> u32");
        assert_eq!(g.string(g.symbol(price.parent).unwrap().qname), "Client");
        assert_eq!(g.ref_count(found[0]).0, 1);
    }
    // A bare name finds every symbol of that name: here also the module.
    let both: Vec<(&str, &str)> = defs(&g, "price")
        .iter()
        .map(|n| {
            let sym = g.symbol(*n).unwrap();
            (g.path(sym.file), g.string(sym.kind))
        })
        .collect();
    assert_eq!(
        both,
        [("src/main.rs", "module"), ("src/price.rs", "method")]
    );
    assert!(defs(&g, "Other.price").is_empty());
    assert!(defs(&g, "nothing").is_empty());
    assert_eq!(g.definitions(" ", &[], 100), None);
    assert_eq!(g.definitions("::", &[], 100), None);
}

#[test]
fn definitions_honour_kind_and_limit_in_path_order() {
    let g = graph_of(&reference_rows::QUERY_FILES);
    // `main` is a function in two files.
    let all = defs(&g, "main");
    let paths: Vec<&str> = all
        .iter()
        .map(|n| g.path(g.symbol(*n).unwrap().file))
        .collect();
    assert_eq!(paths, ["src/main.rs", "web/bin/cli.js"]);
    assert_eq!(g.definitions("main", &[], 1).unwrap(), all[..1]);
    assert!(g.definitions("main", &[], 0).unwrap().is_empty());
    assert!(g.definitions("main", &["struct"], 100).unwrap().is_empty());
    assert_eq!(
        g.definitions("main", &["struct", "function"], 100).unwrap(),
        all
    );
    assert_eq!(
        g.definitions("price", &["method"], 100).unwrap(),
        defs(&g, "Client.price")
    );
}

#[test]
fn definitions_in_one_file_come_in_line_order() {
    // The second symbol in file order starts on an earlier line.
    let (snapshot, mut facts) = by_hand(&[
        hand(
            "b.py",
            "python",
            &[("function", "f"), ("function", "A.f")],
            &[],
        ),
        hand("a.py", "python", &[("function", "f")], &[]),
    ]);
    facts[0].syms[0].start_line = 9;
    facts[0].syms[1].start_line = 2;
    let g = Graph::build(&snapshot, &facts).unwrap();
    let found = defs(&g, "f");
    let shown: Vec<(&str, u32)> = found
        .iter()
        .map(|n| {
            let sym = g.symbol(*n).unwrap();
            (g.path(sym.file), sym.start_line)
        })
        .collect();
    assert_eq!(shown, [("a.py", 1), ("b.py", 2), ("b.py", 9)]);
    assert_eq!(g.definitions("f", &[], 2).unwrap(), found[..2]);
}

#[test]
fn references_callers_and_callees() {
    let g = graph_of(&reference_rows::QUERY_FILES);
    assert_eq!(
        show_walk(&g, &g.references(&defs(&g, "Client"), 100)),
        [
            "src/main.rs:2 (-) -> src/price.rs Client [import import 2 d1]",
            "src/main.rs:9 (report) -> src/price.rs Client [type import 2 d1]",
            "src/price.rs:6 (-) -> src/price.rs Client [type unique-name 3 d1]",
            "src/price.rs:8 (Client.new) -> src/price.rs Client [type unique-name 3 d1]",
        ]
    );
    let round = defs(&g, "Client.round");
    assert_eq!(
        show_walk(&g, &g.callers(&round, 1, 100)),
        ["src/price.rs:13 (Client.price) -> src/price.rs Client.round [call unique-name 3 d1]"]
    );
    // Three hops: round <- price <- report <- main.
    let deep = g.callers(&round, 5, 100);
    assert_eq!(
        show_walk(&g, &deep),
        [
            "src/price.rs:13 (Client.price) -> src/price.rs Client.round [call unique-name 3 d1]",
            "src/main.rs:10 (report) -> src/price.rs Client.price [call unique-name 3 d2]",
            "src/main.rs:6 (main) -> src/main.rs report [call unique-name 3 d3]",
        ]
    );
    // A depth of 0 is 1, and one past the deepest is the deepest.
    assert_eq!(g.callers(&round, 0, 100), g.callers(&round, 1, 100));
    assert_eq!(g.callers(&round, 99, 100), deep);
    assert_eq!(g.walk(&round, Direction::In, true, 5, 100), deep);
    // Without `calls_only` a walk is one hop of every kind of edge.
    assert_eq!(g.walk(&round, Direction::In, false, 5, 100), deep[..1]);
    // The limit keeps the first in contract order and stops the walk.
    assert_eq!(g.callers(&round, 5, 2), deep[..2]);
    assert!(g.callers(&round, 5, 0).is_empty());
    assert_eq!(
        show_walk(&g, &g.callees(&defs(&g, "report"), 2, 100)),
        [
            "src/main.rs:10 (report) -> src/price.rs Client.price [call unique-name 3 d1]",
            "src/main.rs:11 (report) -> src/main.rs audit [call unique-name 3 d1]",
            "src/price.rs:13 (Client.price) -> src/price.rs Client.round [call unique-name 3 d2]",
        ]
    );
    // `callees_read_only_the_references_inside_the_symbol`, the answer it spells out.
    assert_eq!(
        show_walk(&g, &g.callees(&defs(&g, "main"), 2, 100)),
        [
            "src/main.rs:5 (main) -> src/price.rs Client.new [call import 2 d1]",
            "src/main.rs:6 (main) -> src/main.rs report [call unique-name 3 d1]",
            "src/main.rs:10 (report) -> src/price.rs Client.price [call unique-name 3 d2]",
            "src/main.rs:11 (report) -> src/main.rs audit [call unique-name 3 d2]",
        ]
    );
    assert!(g.callers(&[], 5, 100).is_empty());
    assert!(g.callers(&[NONE, g.symbol_count()], 5, 100).is_empty());
}

#[test]
fn a_call_cycle_ends() {
    let g = graph_of(&reference_rows::QUERY_CALL_CYCLE);
    let ping = defs(&g, "ping");
    assert_eq!(
        show_walk(&g, &g.callers(&ping, 5, 100)),
        [
            "a.py:5 (pong) -> a.py ping [call unique-name 3 d1]",
            "a.py:2 (ping) -> a.py pong [call unique-name 3 d2]",
        ]
    );
    assert_eq!(g.callees(&ping, 5, 100).len(), 2);
    // Both are each other's only neighbour, however far the walk is allowed to go.
    let pong = defs(&g, "pong")[0];
    assert_eq!(
        g.neighbours(ping[0], u32::MAX, 100),
        [Neighbour {
            symbol: pong,
            depth: 1
        }]
    );
}

#[test]
fn a_symbol_that_calls_itself_is_walked_once() {
    let (snapshot, facts) = by_hand(&[hand(
        "a.py",
        "python",
        &[("function", "again")],
        &[("call", "again", Some(0))],
    )]);
    let g = Graph::build(&snapshot, &facts).unwrap();
    let again = defs(&g, "again");
    assert_eq!(
        show_walk(&g, &g.callers(&again, 5, 100)),
        ["a.py:1 (again) -> a.py again [call unique-name 3 d1]"]
    );
    assert_eq!(g.callees(&again, 5, 100).len(), 1);
    assert!(g.neighbours(again[0], 9, 100).is_empty());
}

/// The reference's `a_wide_hop_is_followed_from_every_symbol_it_reached`, on the rows
/// its extractor writes for that file.
#[test]
fn a_wide_hop_is_followed_from_every_symbol_it_reached() {
    let count = MAX_FRONTIER + 6;
    let function = |local: usize, name: String, line: u32| SymFact {
        local_id: local as u32,
        kind: "function".to_string(),
        qname: name.clone(),
        name,
        start_line: line,
        end_line: line + 1,
        ..SymFact::default()
    };
    let call = |local: usize, name: String, enclosing: usize, line: u32| RefFact {
        local_id: local as u32,
        kind: "call".to_string(),
        name,
        enclosing: Some(enclosing as u32),
        line,
        ..RefFact::default()
    };
    let mut blob = BlobFacts {
        blob: 1,
        ..BlobFacts::default()
    };
    blob.syms.push(function(0, "leaf".to_string(), 1));
    for i in 0..count {
        let line = 4 + 3 * i as u32;
        blob.syms.push(function(i + 1, format!("f{i:04}"), line));
        blob.refs.push(call(i, "leaf".to_string(), i + 1, line + 1));
    }
    let line = 4 + 3 * count as u32;
    blob.syms
        .push(function(count + 1, "first_user".to_string(), line));
    blob.refs
        .push(call(count, "f0000".to_string(), count + 1, line + 1));
    blob.syms
        .push(function(count + 2, "last_user".to_string(), line + 3));
    blob.refs.push(call(
        count + 1,
        format!("f{:04}", count - 1),
        count + 2,
        line + 4,
    ));
    let snapshot = Snapshot {
        entries: vec![TreeEntry {
            path: "wide.py".to_string(),
            blob: 1,
            lang: Some("python".to_string()),
        }],
    };
    let g = Graph::build(&snapshot, &[blob]).unwrap();
    check(&g);
    let leaf = defs(&g, "leaf");
    let walk = |limit: usize| g.callers(&leaf, 2, limit);
    // Asked for more edges than the first hop has, the walk goes on from every caller:
    // the last one's own caller is found as well as the first one's.
    let all = walk(count + 100);
    assert_eq!(all.len(), count + 2);
    assert!(all[..count].iter().all(|e| e.depth == 1));
    assert_eq!(
        show_walk(&g, &all[count..]),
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
    // Neighbours stop at their cap, nearest first.
    let near = g.neighbours(leaf[0], 2, count + 1);
    assert_eq!(near.len(), count + 1);
    assert!(near[..count].iter().all(|n| n.depth == 1));
    assert_eq!(near[count].depth, 2);
    assert_eq!(g.neighbours(leaf[0], 1, usize::MAX).len(), count);
    assert_eq!(g.neighbours(leaf[0], 2, 7).len(), 7);
    assert!(g.neighbours(leaf[0], 0, 7).is_empty());
    assert!(g.neighbours(leaf[0], 2, 0).is_empty());
}

/// The reference's `a_call_tree_in_c_does_not_end_at_a_header_prototype`
/// (`tests/tool_symbol.rs`).
#[test]
fn a_call_tree_in_c_does_not_end_at_a_header_prototype() {
    let g = graph_of(&reference_rows::EXTRA_C_CALL_TREE);
    let in_file = |name: &str, path: &str| -> u32 {
        let file = g.file_by_path(path).unwrap();
        *defs(&g, name)
            .iter()
            .find(|n| g.symbol(**n).unwrap().file == file)
            .unwrap()
    };
    let body = in_file("parse", "parse.c");
    let prototype = in_file("parse", "parse.h");
    assert_eq!(g.counterparts(body), [prototype]);
    assert_eq!(g.counterparts(prototype), [body]);
    assert!(g.counterparts(in_file("new_item", "parse.c")).is_empty());
    assert!(g.counterparts(NONE).is_empty());

    let down = g.callees(&[body], 3, 100);
    let reached: Vec<(&str, u32)> = down
        .iter()
        .map(|e| (g.string(g.symbol(e.to).unwrap().qname), e.depth))
        .collect();
    assert_eq!(
        reached,
        [
            ("parse_with_opts", 1),
            ("parse_with_length", 2),
            ("new_item", 3)
        ]
    );
    let up = g.callers(&defs(&g, "new_item"), 3, 100);
    let callers: Vec<(&str, &str, u32)> = up
        .iter()
        .map(|e| {
            (
                g.string(g.symbol(e.from.unwrap()).unwrap().qname),
                g.string(g.symbol(e.to).unwrap().qname),
                e.depth,
            )
        })
        .collect();
    assert_eq!(
        callers,
        [
            ("parse_with_length", "new_item", 1),
            ("parse_with_opts", "parse_with_length", 2),
            ("parse", "parse_with_opts", 3),
        ]
    );
}

#[test]
fn counterparts_are_capped_and_only_for_c() {
    let mut files = vec![hand("api.h", "c", &[("function", "f")], &[])];
    let paths: Vec<String> = (0..MAX_COUNTERPARTS + 9)
        .map(|i| format!("impl{i:02}.c"))
        .collect();
    for path in &paths {
        files.push(hand(
            path.clone().leak(),
            "c",
            &[("function", "f")],
            &[],
        ));
    }
    files.push(hand("f.py", "python", &[("function", "f")], &[]));
    let (snapshot, mut facts) = by_hand(&files);
    facts[0].syms[0].signature = Some("int f(void);".to_string());
    let g = Graph::build(&snapshot, &facts).unwrap();
    let header = g.file_symbols(g.file_by_path("api.h").unwrap()).0;
    let found = g.counterparts(header);
    assert_eq!(found.len(), MAX_COUNTERPARTS);
    assert!(
        found
            .iter()
            .all(|n| g.path(g.symbol(*n).unwrap().file).ends_with(".c"))
    );
    let python = g.file_symbols(g.file_by_path("f.py").unwrap()).0;
    assert!(g.counterparts(python).is_empty());
}

/// The reference's `two_calls_on_one_line_are_one_edge` (`tests/tool_symbol.rs`).
#[test]
fn two_calls_on_one_line_are_one_edge() {
    let g = graph_of(&reference_rows::EXTRA_TWO_CALLS_ON_ONE_LINE);
    assert_eq!(g.edge_count(), 3);
    assert_eq!(
        show_walk(&g, &g.callees(&defs(&g, "twice"), 1, 100)),
        [
            "src/lib.rs:10 (twice) -> src/lib.rs one [call unique-name 3 d1]",
            "src/lib.rs:10 (twice) -> src/lib.rs other [call unique-name 3 d1]",
        ]
    );
    assert_eq!(g.callers(&defs(&g, "one"), 1, 100).len(), 1);
    // The count is of references, as in the reference.
    assert_eq!(g.ref_count(defs(&g, "one")[0]), (2, Some(3)));
}

#[test]
fn outline_span_and_enclosing_symbol() {
    let g = graph_of(&reference_rows::QUERY_FILES);
    let price = g.file_by_path("src/price.rs").unwrap();
    let outline = g.outline(price, 100);
    let names: Vec<(&str, &str, Option<&str>)> = outline
        .iter()
        .map(|n| {
            let sym = g.symbol(*n).unwrap();
            let parent = g.symbol(sym.parent).map(|p| g.string(p.qname));
            (g.string(sym.kind), g.string(sym.qname), parent)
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
    assert_eq!(g.outline(price, 2), outline[..2]);
    assert_eq!(g.file_by_path("nope.rs"), None);
    assert!(
        g.outline(g.file_by_path("README.md").unwrap(), 100)
            .is_empty()
    );
    assert!(g.outline(NONE, 100).is_empty());

    let span = g.symbols_in_span(price, 12, 16, 100).unwrap();
    assert_eq!(qnames(&g, &span), ["Client.price", "Client.round"]);
    assert_eq!(g.symbols_in_span(price, 5, 5, 100).unwrap().len(), 0);
    assert_eq!(g.symbols_in_span(price, 0, 5, 100), None);
    assert_eq!(g.symbols_in_span(price, 9, 5, 100), None);

    let inside = g.enclosing_symbol(price, 13).unwrap();
    let sym = g.symbol(inside).unwrap();
    assert_eq!(g.string(sym.qname), "Client.price");
    assert_eq!(g.string(sym.kind), "method");
    assert_eq!((sym.start_line, sym.end_line), (12, 14));
    assert_eq!(g.ref_count(inside), (1, Some(3)));
    // The field is the innermost symbol on its line, inside the struct.
    let field = g.enclosing_symbol(price, 3).unwrap();
    assert_eq!(g.string(g.symbol(field).unwrap().qname), "Client.base");
    // The struct has an import edge, which is the best tier it has.
    let client = g.enclosing_symbol(price, 2).unwrap();
    assert_eq!(g.ref_count(client), (4, Some(2)));
    assert_eq!(g.enclosing_symbol(price, 5), None);
    assert_eq!(g.enclosing_symbol(NONE, 1), None);
    assert_eq!(g.ref_count(NONE), (0, None));
}

#[test]
fn what_the_map_tool_reads() {
    let g = graph_of(&reference_rows::QUERY_FILES);
    let price = g.file_by_path("src/price.rs").unwrap();
    let main = g.file_by_path("src/main.rs").unwrap();
    assert_eq!(
        g.top_files(None, 10),
        [FileDegree {
            file: price,
            in_degree: 1
        }]
    );
    assert!(g.top_files(Some("web"), 10).is_empty());
    assert_eq!(g.top_files(Some("src/"), 10).len(), 1);
    assert!(g.top_files(None, 0).is_empty());
    assert_eq!(g.file_dependencies(main, 10), [price]);
    assert_eq!(g.file_dependents(price, 10), [main]);
    assert!(g.file_dependencies(price, 10).is_empty());
    assert!(g.file_dependencies(main, 0).is_empty());
    // Both files are in `src`: no directory depends on another.
    assert!(g.dir_dependencies(10).is_empty());
}

#[test]
fn files_and_directories_that_depend_on_each_other() {
    let g = graph_of(&reference_rows::JAVASCRIPT_AND_TYPESCRIPT_IMPORTS);
    let file = |path: &str| g.file_by_path(path).unwrap();
    let paths = |files: &[u32]| -> Vec<&str> { files.iter().map(|f| g.path(*f)).collect() };
    assert_eq!(
        paths(g.file_dependencies(file("src/quote.ts"), 10)),
        ["packages/client/src/index.ts", "src/util/fmt.ts"]
    );
    assert_eq!(
        paths(g.file_dependencies(file("src/quote.ts"), 1)),
        ["packages/client/src/index.ts"]
    );
    assert_eq!(
        paths(g.file_dependents(file("src/quote.ts"), 10)),
        ["src/app.js"]
    );
    let top: Vec<(&str, u32)> = g
        .top_files(None, 10)
        .iter()
        .map(|d| (g.path(d.file), d.in_degree))
        .collect();
    assert_eq!(
        top,
        [
            ("src/util/http.ts", 2),
            ("packages/client/src/index.ts", 1),
            ("src/quote.ts", 1),
            ("src/util/fmt.ts", 1),
        ]
    );
    assert_eq!(g.top_files(Some("src/util"), 10).len(), 2);
    assert_eq!(g.top_files(None, 3).len(), 3);
    let dirs: Vec<(&str, &str, u32)> = g
        .dir_dependencies(10)
        .iter()
        .map(|d| (g.dir_name(d.from_dir), g.dir_name(d.to_dir), d.files))
        .collect();
    assert_eq!(
        dirs,
        [("src", "packages/client/src", 1), ("src", "src/util", 2),]
    );
    assert_eq!(g.dir_dependencies(1).len(), 1);
    assert!(g.dir_dependencies(0).is_empty());
    assert_eq!(g.dir_name(g.dir_of_file(file("package.json")).unwrap()), "");
}

#[test]
fn a_file_with_more_dependents_comes_first() {
    let (snapshot, facts) = by_hand(&[
        hand(
            "a.py",
            "python",
            &[("function", "a")],
            &[("call", "z", Some(0)), ("call", "y", Some(0))],
        ),
        hand(
            "b.py",
            "python",
            &[("function", "b")],
            &[("call", "z", Some(0))],
        ),
        hand("y.py", "python", &[("function", "y")], &[]),
        hand(
            "z.py",
            "python",
            &[("function", "z")],
            &[("call", "z", Some(0))],
        ),
    ]);
    let g = Graph::build(&snapshot, &facts).unwrap();
    let top: Vec<(&str, u32)> = g
        .top_files(None, 10)
        .iter()
        .map(|d| (g.path(d.file), d.in_degree))
        .collect();
    // A file's references to itself do not count.
    assert_eq!(top, [("z.py", 2), ("y.py", 1)]);
}

#[test]
fn neighbours_go_both_ways_and_stop_at_the_cap() {
    let g = graph_of(&reference_rows::QUERY_FILES);
    let one = |name: &str| defs(&g, name)[0];
    let near = |name: &str, hops: u32, cap: usize| -> Vec<(String, u32)> {
        g.neighbours(one(name), hops, cap)
            .iter()
            .map(|n| {
                (
                    g.string(g.symbol(n.symbol).unwrap().qname).to_string(),
                    n.depth,
                )
            })
            .collect()
    };
    let pair = |name: &str, depth: u32| (name.to_string(), depth);
    // What `report` refers to (in file order of its references), then who refers to it.
    assert_eq!(
        near("report", 1, 100),
        [
            pair("Client", 1),
            pair("Client.price", 1),
            pair("audit", 1),
            pair("main", 1)
        ]
    );
    assert_eq!(
        near("report", 2, 100),
        [
            pair("Client", 1),
            pair("Client.price", 1),
            pair("audit", 1),
            pair("main", 1),
            pair("Client.new", 2),
            pair("Client.round", 2),
        ]
    );
    assert_eq!(near("report", 9, 100), near("report", 2, 100));
    assert_eq!(near("report", 9, 5), near("report", 2, 100)[..5]);
    assert!(near("show", 9, 100).is_empty());
    assert!(g.neighbours(NONE, 9, 100).is_empty());
}

#[test]
fn name_and_directory_helpers() {
    // The reference's `path_helpers`, the two that are here.
    assert!(in_dir("a/b.rs", None));
    assert!(in_dir("a/b.rs", Some("")));
    assert!(in_dir("a/b.rs", Some("a")));
    assert!(in_dir("a/b.rs", Some("a/")));
    assert!(in_dir("a/b.rs", Some("a/b.rs")));
    assert!(!in_dir("ab/c.rs", Some("a")));
    assert!(in_dir("a/b.rs", Some("/a/")));
    assert!(!in_dir("a", Some("a/b")));
    assert_eq!(normal_name(" A::b "), "A.b");
    assert_eq!(normal_name("p->q"), "p.q");
    assert_eq!(normal_name("..a.b."), "a.b");
    assert_eq!(normal_name("a:b-c>d"), "a:b-c>d");
    assert_eq!(normal_name(" \t"), "");
    for name in ["", "é::ü", "a:::b", "->", "a->", "::a::b::", " . "] {
        let want = name
            .trim()
            .replace("::", ".")
            .replace("->", ".")
            .trim_matches('.')
            .to_string();
        assert_eq!(normal_name(name), want, "{name:?}");
    }
}

// ---------------------------------------------------------------------------
// Bytes
// ---------------------------------------------------------------------------

/// The bytes with their checksum made right again, so that what is tested is the
/// checking of the body and not of the checksum.
fn resealed(mut bytes: Vec<u8>) -> Vec<u8> {
    let body = bytes.len() - 8;
    let sum = fnv1a(&bytes[..body]).to_le_bytes();
    bytes[body..].copy_from_slice(&sum);
    bytes
}

#[test]
fn a_graph_survives_encoding_and_decoding() {
    for (name, fx) in reference_rows::ALL {
        let g = graph_of(fx);
        let bytes = encode(&g);
        let back = decode(&bytes).unwrap();
        assert_eq!(back, g, "{name}");
        assert_eq!(encode(&back), bytes, "{name}");
        check(&back);
    }
    let empty = Graph::build(&Snapshot::default(), &[]).unwrap();
    let bytes = encode(&empty);
    assert_eq!(bytes.len(), 36 + 4 + 4 + 4 + 4 + 8);
    assert_eq!(decode(&bytes).unwrap(), empty);
}

#[test]
fn the_layout_of_the_bytes_is_fixed() {
    let (snapshot, facts) = by_hand(&[hand(
        "a.py",
        "python",
        &[("function", "f")],
        &[("call", "f", Some(0))],
    )]);
    let g = Graph::build(&snapshot, &facts).unwrap();
    let bytes = encode(&g);
    assert_eq!(&bytes[..8], b"EXOGRAPH");
    // Version 1; five strings in 23 bytes; one file, one symbol, one site, one edge.
    let words: Vec<u32> = bytes[8..36]
        .chunks(4)
        .map(|c| u32::from_le_bytes([c[0], c[1], c[2], c[3]]))
        .collect();
    assert_eq!(words, [1, 5, 23, 1, 1, 1, 1]);
    assert_eq!(&bytes[36 + 24..36 + 24 + 23], b"a.pycallffunctionpython");
    assert_eq!(
        bytes.len(),
        36 + 24 + 23 + 16 + 8 + 8 + 48 + 32 + 8 + 4 + 1 + 8
    );
    // The last byte before the checksum is the edge's tier.
    assert_eq!(bytes[bytes.len() - 9], 3);
}

#[test]
fn bytes_cut_short_or_changed_anywhere_are_refused() {
    let g = graph_of(&reference_rows::C_INCLUDES_LEAD_TO_THE_HEADER);
    let bytes = encode(&g);
    for len in 0..bytes.len() {
        assert!(decode(&bytes[..len]).is_err(), "cut at {len}");
    }
    let mut longer = bytes.clone();
    longer.push(0);
    assert_eq!(decode(&longer), Err(DecodeError::Length));
    // Any one byte changed: the checksum, if nothing earlier, notices.
    for at in 0..bytes.len() {
        for flip in [0x01, 0x80, 0xff] {
            let mut bad = bytes.clone();
            bad[at] ^= flip;
            assert!(decode(&bad).is_err(), "byte {at} ^ {flip:#x}");
        }
    }
    assert_eq!(decode(b""), Err(DecodeError::Length));
    assert_eq!(decode(&[0u8; 43]), Err(DecodeError::Length));
    assert_eq!(decode(&[0u8; 44]), Err(DecodeError::Magic));
    let mut bad = bytes.clone();
    bad[8] = 2;
    assert_eq!(decode(&bad), Err(DecodeError::Version));
    let mut bad = bytes.clone();
    let last = bad.len() - 1;
    bad[last] ^= 1;
    assert_eq!(decode(&bad), Err(DecodeError::Checksum));
}

/// Counts that promise more than the bytes hold are refused before anything is
/// allocated for them.
#[test]
fn counts_that_do_not_fit_the_length_are_refused() {
    let bytes = encode(&graph_of(&reference_rows::QUERY_CALL_CYCLE));
    for field in 0..6 {
        for value in [0u32, 1, 0x7fff_ffff, u32::MAX - 1, u32::MAX] {
            let mut bad = bytes.clone();
            let at = 12 + 4 * field;
            if bad[at..at + 4] == value.to_le_bytes() {
                continue;
            }
            bad[at..at + 4].copy_from_slice(&value.to_le_bytes());
            assert_eq!(
                decode(&resealed(bad)),
                Err(DecodeError::Length),
                "{field} {value}"
            );
        }
    }
}

/// Every byte of a well-formed body set to other values, with the checksum made right:
/// either the bytes are refused, or the graph they give keeps every invariant and can be
/// walked.
#[test]
fn a_damaged_body_with_a_good_checksum_is_refused_or_is_still_a_graph() {
    let mut accepted = 0;
    let mut refused = 0;
    for fx in [
        &reference_rows::C_INCLUDES_LEAD_TO_THE_HEADER,
        &reference_rows::QUERY_CALL_CYCLE,
        &reference_rows::THE_SAME_FILE_AND_THE_SAME_DIRECTORY_DECIDE_BETWEEN_CANDIDATES,
    ] {
        let bytes = encode(&graph_of(fx));
        for at in 0..bytes.len() - 8 {
            for value in [
                0x00,
                0x01,
                0x02,
                0x7f,
                0xff,
                bytes[at] ^ 0x01,
                bytes[at].wrapping_add(1),
            ] {
                if bytes[at] == value {
                    continue;
                }
                let mut bad = bytes.clone();
                bad[at] = value;
                match decode(&resealed(bad)) {
                    Ok(g) => {
                        accepted += 1;
                        check(&g);
                        exercise(&g);
                    }
                    Err(_) => refused += 1,
                }
            }
        }
    }
    // Lines, byte offsets, content ids and text that stays in order may change freely;
    // every id and offset may not.
    assert!(
        accepted > 0 && refused > accepted,
        "{accepted} accepted, {refused} refused"
    );
}

#[test]
fn each_table_names_what_is_wrong_with_it() {
    let (snapshot, facts) = by_hand(&[
        hand(
            "a.py",
            "python",
            &[("function", "f"), ("function", "g")],
            &[("call", "f", Some(0)), ("call", "g", Some(1))],
        ),
        hand(
            "b.py",
            "python",
            &[("function", "h")],
            &[("call", "f", Some(0))],
        ),
    ]);
    let g = Graph::build(&snapshot, &facts).unwrap();
    let bytes = encode(&g);
    assert_eq!(decode(&bytes).unwrap(), g);
    // Where each table starts.
    let strings = g.string_count() as usize;
    let offsets = 36;
    let text = offsets + 4 * (strings + 1);
    let files = text + g.str_text.len();
    let file_sym = files + 16 * 2;
    let file_site = file_sym + 4 * 3;
    let syms = file_site + 4 * 3;
    let sites = syms + 48 * 3;
    let fwd_off = sites + 32 * 3;
    let fwd_dst = fwd_off + 4 * 4;
    let fwd_res = fwd_dst + 4 * 3;
    assert_eq!(fwd_res + 3 + 8, bytes.len());
    let with = |at: usize, value: u32| -> Result<Graph, DecodeError> {
        let mut bad = bytes.clone();
        bad[at..at + 4].copy_from_slice(&value.to_le_bytes());
        decode(&resealed(bad))
    };
    let word =
        |at: usize| u32::from_le_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]]);

    // Strings: a first offset that is not 0, offsets that descend, text that is not
    // UTF-8, two strings out of order.
    assert_eq!(with(offsets, 1), Err(DecodeError::Strings));
    assert_eq!(
        with(offsets + 4, word(offsets + 8) + 1),
        Err(DecodeError::Strings)
    );
    let mut bad = bytes.clone();
    bad[text] = 0xff;
    assert_eq!(decode(&resealed(bad)), Err(DecodeError::Strings));
    let mut bad = bytes.clone();
    bad[text] = b'z';
    assert_eq!(decode(&resealed(bad)), Err(DecodeError::Strings));
    // Files: a path that is not a string, a language that is not one, paths out of
    // order, symbol ranges that descend or overshoot.
    assert_eq!(with(files, strings as u32), Err(DecodeError::Files));
    assert_eq!(with(files + 4, strings as u32), Err(DecodeError::Files));
    assert!(with(files + 4, NONE).is_ok());
    assert_eq!(with(files + 16, word(files)), Err(DecodeError::Files));
    assert_eq!(with(file_sym, 1), Err(DecodeError::Files));
    assert_eq!(with(file_sym + 4, 4), Err(DecodeError::Files));
    assert_eq!(with(file_site + 8, 2), Err(DecodeError::Files));
    // Symbols: the wrong file, a parent in another file, a name that is not a string.
    assert_eq!(with(syms, 1), Err(DecodeError::Symbols));
    assert_eq!(with(syms + 4, 2), Err(DecodeError::Symbols));
    assert!(with(syms + 4, 1).is_ok());
    assert_eq!(with(syms + 12, strings as u32), Err(DecodeError::Symbols));
    assert_eq!(with(syms + 12, NONE), Err(DecodeError::Symbols));
    assert_eq!(with(syms + 20, strings as u32), Err(DecodeError::Symbols));
    // Sites: the wrong file, ids that do not ascend, an enclosing symbol of another
    // file, a kind that is not a string.
    assert_eq!(with(sites, 1), Err(DecodeError::Sites));
    assert_eq!(with(sites + 32 + 4, 0), Err(DecodeError::Sites));
    assert_eq!(with(sites + 16, 2), Err(DecodeError::Sites));
    assert_eq!(with(sites + 8, NONE), Err(DecodeError::Sites));
    // Edges: offsets that descend, a target that is not a symbol, a tier of 1.
    assert_eq!(with(fwd_off + 4, 3), Err(DecodeError::Edges));
    assert_eq!(with(fwd_off + 12, 2), Err(DecodeError::Edges));
    assert_eq!(with(fwd_dst, 3), Err(DecodeError::Edges));
    let mut bad = bytes.clone();
    bad[fwd_res] = 1;
    assert_eq!(decode(&resealed(bad)), Err(DecodeError::Edges));
    let mut bad = bytes.clone();
    bad[fwd_res] = 5;
    assert_eq!(decode(&resealed(bad)), Err(DecodeError::Edges));
    // Two edges of one site to one symbol: move the second edge into the first row.
    let mut bad = bytes.clone();
    bad[fwd_off + 4..fwd_off + 8].copy_from_slice(&2u32.to_le_bytes());
    bad[fwd_dst + 4..fwd_dst + 8].copy_from_slice(&0u32.to_le_bytes());
    assert_eq!(decode(&resealed(bad)), Err(DecodeError::Edges));
    // An edge moved to another symbol is another graph, and a good one.
    let moved = with(fwd_dst, 2).unwrap();
    assert_ne!(moved, g);
    check(&moved);
}
