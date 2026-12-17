//! `syntax`: symbols, references, manifests and interfaces found in file contents; the
//! link step that resolves references to definitions; cross-repository edges.
//!
//! | File | Holds |
//! |---|---|
//! | `detect.rs` | which parser a path gets |
//! | `walk.rs` | parsing with a work budget, and the one tree walk every language shares |
//! | `lang_*.rs` | per-language rules: which nodes are symbols, calls, imports, types, routes |
//! | `manifest.rs` | package manifests, read by hand, into `dep` rows |
//! | `iface.rs` | OpenAPI and proto files into `api` rows; the route vocabulary |
//! | `index.rs` | [`index_blob`]: one file content into `sym`, `ref`, `dep` and `api` rows |
//! | `link.rs` | [`link`]: references resolved to definitions, with resolver and tier |
//! | `xedge.rs` | [`derive_xedges`]: package, schema and route edges between repositories |
//! | `query.rs` | what the `symbol` and `map` tools and search decoration read |
//! | `extract_tests.rs`, `fixtures/` | one invented source file per grammar, with its whole expected extraction |
//!
//! No language server and no build runs inside the binary (KICKOFF.md, "Not doing"), so
//! every edge states how it was resolved and how far to trust it (contract rule 6).
//! Guesses made where the contract is silent are in `docs/ASSUMPTIONS.md` (Syntax module).

mod detect;
mod iface;
mod index;
mod lang_c;
mod lang_csharp;
mod lang_go;
mod lang_java;
mod lang_js;
mod lang_python;
mod lang_ruby;
mod lang_rust;
mod link;
mod manifest;
mod query;
mod walk;
mod xedge;

use rusqlite::Connection;

pub use link::FUZZY_CAP;
pub use query::{
    EnclosingSymbol, MAX_DEPTH, MAX_FRONTIER, MIN_FAN_OUT, enclosing_symbol, entry_points,
    exhaustive, languages, manifests, routes, symbols_in_span, top_modules,
};
pub use xedge::ROUTE_PROVIDER_CAP;

use crate::error::Result;
use crate::mcp::types::{SymbolEdge, SymbolInfo};
use crate::store::{Head, RepoView, Root};

/// This module's part of `meta.parser_set`: which grammars and which extraction rules
/// this binary applies.
///
/// The part before the slash is the pinned tree-sitter runtime; the number after it is
/// the version of the rules in this module. **Raise the number whenever a rule changes
/// what is extracted or linked**, and change the first part when the runtime or a
/// grammar is upgraded: an index whose `meta` row differs is deleted and rebuilt on the
/// next sync.
pub const PARSER_SET: &str = "tree-sitter-0.27.2/3";

/// Parser names, as stored in `blob.lang`, for which a grammar is compiled in.
pub const GRAMMARS: &[&str] = &[
    "c",
    "c_sharp",
    "cpp",
    "go",
    "java",
    "javascript",
    "python",
    "ruby",
    "rust",
    "tsx",
    "typescript",
];

/// The tree-sitter grammar for a parser name in [`GRAMMARS`].
pub fn grammar(lang: &str) -> Option<tree_sitter::Language> {
    let language_fn = match lang {
        "c" => tree_sitter_c::LANGUAGE,
        "c_sharp" => tree_sitter_c_sharp::LANGUAGE,
        "cpp" => tree_sitter_cpp::LANGUAGE,
        "go" => tree_sitter_go::LANGUAGE,
        "java" => tree_sitter_java::LANGUAGE,
        "javascript" => tree_sitter_javascript::LANGUAGE,
        "python" => tree_sitter_python::LANGUAGE,
        "ruby" => tree_sitter_ruby::LANGUAGE,
        "rust" => tree_sitter_rust::LANGUAGE,
        "tsx" => tree_sitter_typescript::LANGUAGE_TSX,
        "typescript" => tree_sitter_typescript::LANGUAGE_TYPESCRIPT,
        _ => return None,
    };
    Some(language_fn.into())
}

/// The value of `blob.parse`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum ParseStatus {
    /// Parsed with no syntax error.
    Ok,
    /// Parsed with syntax errors; what could be read was extracted.
    Partial,
    /// A parser was chosen and produced nothing usable.
    Failed,
    /// No parser for this content.
    None,
}

impl ParseStatus {
    pub fn as_str(&self) -> &'static str {
        match self {
            ParseStatus::Ok => "ok",
            ParseStatus::Partial => "partial",
            ParseStatus::Failed => "failed",
            ParseStatus::None => "none",
        }
    }
}

/// A definition: one `sym` row. Its `local_id` is its position in [`Extracted::syms`].
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Sym {
    /// `local_id` of the enclosing symbol.
    pub parent: Option<u32>,
    /// function, method, class, struct, enum, interface, trait, module, type, const, var,
    /// field or macro.
    pub kind: String,
    pub name: String,
    /// Names of the enclosing symbols in this file, outermost first, joined with `.`.
    pub qname: String,
    /// 1-based, inclusive.
    pub start_line: u32,
    pub end_line: u32,
    /// Byte offsets into the file content; `end_byte` is exclusive.
    pub start_byte: u32,
    pub end_byte: u32,
    /// The declaration, whitespace collapsed.
    pub signature: Option<String>,
    /// Byte span of the doc comment.
    pub doc: Option<(u32, u32)>,
}

/// An unresolved reference: one `ref` row. Its `local_id` is its position in
/// [`Extracted::refs`].
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Ref {
    /// call, import, type, route or client_url.
    pub kind: String,
    /// The name or literal as written, without whitespace.
    ///
    /// - A call is the callee when it is a plain path (`round`, `util::round`,
    ///   `self.price`, `Client::new`), `.name` for a method of any other expression, and
    ///   `name!` for a Rust macro.
    /// - An import names one imported thing in the language's own spelling, with
    ///   ` as alias` when renamed: `a::b::c`, `a.b.c`, `./module#name`, `path/to/pkg`,
    ///   `fast.h`. Each `lang_*.rs` file states its forms.
    /// - A route is the path literal; a client URL is the literal with interpolations
    ///   written `{}`.
    pub name: String,
    /// `local_id` of the symbol that contains it.
    pub enclosing: Option<u32>,
    pub line: u32,
    pub start_byte: u32,
    pub end_byte: u32,
}

/// A package named by a manifest: one `dep` row.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Dep {
    /// cargo, npm, pypi, go, maven, nuget, gem, ...
    pub ecosystem: String,
    /// `provides` or `requires`.
    pub role: String,
    pub package: String,
    pub version: Option<String>,
    /// runtime, dev, build or optional.
    pub scope: Option<String>,
    pub line: Option<u32>,
}

/// A declared interface: one `api` row.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Api {
    /// route, rpc or topic.
    pub kind: String,
    /// `provides` or `consumes`.
    pub role: String,
    pub name: String,
    pub method: Option<String>,
    /// openapi, proto or annotation.
    pub source: String,
    /// `local_id` of the handler, when known.
    pub sym: Option<u32>,
    pub line: Option<u32>,
}

/// Everything found in one file content. Lists are in file order, which is the order of
/// their `local_id`s.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Extracted {
    /// Parser name, one of [`GRAMMARS`]; `None` when no grammar applies. A manifest, an
    /// OpenAPI document or a `.proto` file has `deps`, `apis` or `refs` and no language.
    pub lang: Option<&'static str>,
    pub parse: ParseStatus,
    pub syms: Vec<Sym>,
    pub refs: Vec<Ref>,
    pub deps: Vec<Dep>,
    pub apis: Vec<Api>,
}

/// The parser name for a file, from its path first and its first bytes second (a
/// shebang, for example). `None` when no language is recognised.
///
/// Pure: the same path and bytes always give the same answer.
pub fn detect_lang(path: &str, bytes: &[u8]) -> Option<&'static str> {
    detect::detect_lang(path, bytes)
}

/// The extraction rules of a parser name.
fn rules(lang: &str) -> Option<&'static walk::Rules> {
    match lang {
        "rust" => Some(&lang_rust::RULES),
        "python" => Some(&lang_python::RULES),
        "javascript" | "typescript" | "tsx" => Some(&lang_js::RULES),
        "go" => Some(&lang_go::RULES),
        "java" => Some(&lang_java::RULES),
        "c" | "cpp" => Some(&lang_c::RULES),
        "c_sharp" => Some(&lang_csharp::RULES),
        "ruby" => Some(&lang_ruby::RULES),
        _ => None,
    }
}

/// Parses one file content and extracts its definitions, references, manifest packages
/// and declared interfaces.
///
/// Pure and deterministic: no database, no clock, and the same arguments always give
/// the same value. The history module calls it on old versions of a file to find which
/// symbols a commit touched, and the vault module on pinned versions to compute drift,
/// so it must be cheap to call on a single blob and must never panic on odd input.
pub fn extract(path: &str, bytes: &[u8]) -> Extracted {
    let lang = detect_lang(path, bytes);
    let mut out = Extracted {
        lang,
        parse: ParseStatus::None,
        syms: Vec::new(),
        refs: Vec::new(),
        deps: Vec::new(),
        apis: Vec::new(),
    };
    // Everything below reads text. Content that is not UTF-8 has no rows; with a parser
    // chosen, that is a failed parse.
    let Ok(text) = std::str::from_utf8(bytes) else {
        if lang.is_some() {
            out.parse = ParseStatus::Failed;
        }
        return out;
    };
    if let Some(lang) = lang {
        out.parse = ParseStatus::Failed;
        if let Some(rules) = rules(lang)
            && let Some(tree) = walk::parse(lang, bytes)
        {
            let walked = walk::Walker::new(bytes, lang).run(&tree, rules);
            out.parse = walked.parse;
            out.syms = walked.syms;
            out.refs = walked.refs;
            out.apis = walked.apis;
        }
    }
    if bytes.len() <= walk::MAX_PARSE_BYTES {
        manifest::extract(path, text, &mut out.deps);
        iface::extract(path, text, &mut out.apis, &mut out.refs);
    }
    out
}

/// Extracts one new text blob and stores the result. Called once per new blob whose
/// content was text-indexed, inside the repository's ingest transaction, right after
/// `text::index_blob`.
///
/// Must run [`extract`], insert its `sym`, `ref`, `dep` and `api` rows for `blob_id`
/// with `local_id`s in list order, and set `blob.lang` and `blob.parse`.
///
/// `path` is the smallest path, bytewise, at which this content appears in the trees
/// being indexed. Content is stored once per object id, so when one content sits at two
/// paths that imply different languages, that path decides.
///
/// The indexer deletes the `sym`, `ref`, `dep` and `api` rows of a blob itself, by
/// `blob_id`, when no tracked tree holds the content any more.
pub fn index_blob(
    conn: &Connection,
    blob_id: i64,
    path: &str,
    bytes: &[u8],
) -> Result<ParseStatus> {
    index::index_blob(conn, blob_id, path, bytes)
}

/// Counts from one run of [`link`].
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct LinkStats {
    pub edges: u64,
}

/// Rebuilds the `edge` rows of one tracked ref from the `ref` and `sym` rows of the
/// blobs in its tree. Called inside the ingest transaction after the `tree` rows of
/// `ref_id` were brought up to the new head.
///
/// On entry the ref has no `edge` rows: the indexer deletes them before it changes
/// `tree`. Rows are inserted in primary-key order and carry `resolver` and `tier` from
/// the table in contract 2.1. The result depends only on the rows of this shard
/// (contract rule 2). The relink is full: every edge of the ref is worked out again.
pub fn link(conn: &Connection, ref_id: i64) -> Result<LinkStats> {
    link::link(conn, ref_id)
}

/// Rebuilds every `xedge` row of the catalog from the `dep`, `api` and `ref` rows at the
/// default head of every indexed repository. Called inside the catalog transaction when
/// any repository's default head moved.
///
/// Deletes all `xedge` rows first. `catalog` already holds a `repo` row for every
/// configured repository ([`crate::store::catalog_repo_id`]); open each shard with
/// [`RepoView::open`] and skip repositories that are not indexed yet. Returns the number
/// of rows written.
pub fn derive_xedges(catalog: &Connection, root: &Root) -> Result<u64> {
    xedge::derive_xedges(catalog, root)
}

/// A `symbol` call for one repository at one tracked ref.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct SymbolQuery {
    /// A name or a qualified name such as `PricingClient.price`.
    pub name: String,
    /// `PathGlob` on the repository path.
    pub path: Option<String>,
    /// Symbol kinds; empty means every kind.
    pub kinds: Vec<String>,
    /// callers and callees: how many hops to follow, 1 to 5.
    pub depth: u32,
    /// Return at most this many items, the first ones in contract order (depth, then
    /// path and line ascending). The caller merges across repositories and pages.
    pub limit: usize,
    /// `verbosity: detailed`: fill `signature`, `parent` and `refs` of a symbol, and
    /// `text` of an edge.
    pub detailed: bool,
}

/// Definitions named `query.name` at `head`.
pub fn definitions(view: &RepoView, head: &Head, query: &SymbolQuery) -> Result<Vec<SymbolInfo>> {
    query::At::of(view, head).definitions(query)
}

/// Resolved references to the symbols named `query.name`: edges whose `to` is such a
/// symbol, each with its resolver and tier.
pub fn references(view: &RepoView, head: &Head, query: &SymbolQuery) -> Result<Vec<SymbolEdge>> {
    query::At::of(view, head).references(query)
}

/// Call edges into the symbols named `query.name`, followed `query.depth` hops by
/// bounded breadth-first search in application code, not recursive SQL.
pub fn callers(view: &RepoView, head: &Head, query: &SymbolQuery) -> Result<Vec<SymbolEdge>> {
    query::At::of(view, head).callers(query)
}

/// Call edges out of the symbols named `query.name`, followed `query.depth` hops.
pub fn callees(view: &RepoView, head: &Head, query: &SymbolQuery) -> Result<Vec<SymbolEdge>> {
    query::At::of(view, head).callees(query)
}

/// The symbols of one file at `head`, in file order. `not_found` when the path is not
/// in the tree.
pub fn outline(
    view: &RepoView,
    head: &Head,
    path: &str,
    detailed: bool,
) -> Result<Vec<SymbolInfo>> {
    query::At::of(view, head).outline(path, detailed)
}

#[cfg(test)]
mod extract_tests;

#[cfg(test)]
mod tests {
    use super::*;

    /// The runtime and every grammar are pinned together in Cargo.toml. This is the
    /// check that the pins agree: each grammar loads, and parses a trivial file.
    #[test]
    fn every_grammar_loads_into_the_runtime() {
        let samples: &[(&str, &str)] = &[
            ("c", "int main(void) { return 0; }\n"),
            ("c_sharp", "class A { void M() {} }\n"),
            ("cpp", "class A { public: int m(); };\n"),
            ("go", "package main\nfunc main() {}\n"),
            ("java", "class A { void m() {} }\n"),
            ("javascript", "function f() { return 1; }\n"),
            ("python", "def f():\n    return 1\n"),
            ("ruby", "def f\n  1\nend\n"),
            ("rust", "fn main() {}\n"),
            ("tsx", "const a = <div>{1}</div>;\n"),
            (
                "typescript",
                "function f(a: number): number { return a; }\n",
            ),
        ];
        let names: Vec<&str> = samples.iter().map(|(name, _)| *name).collect();
        assert_eq!(names, GRAMMARS, "one sample per grammar, in the same order");
        for (name, source) in samples {
            let language = grammar(name).unwrap();
            let abi = language.abi_version();
            assert!(
                (tree_sitter::MIN_COMPATIBLE_LANGUAGE_VERSION..=tree_sitter::LANGUAGE_VERSION)
                    .contains(&abi),
                "{name}: grammar ABI {abi} is outside what the runtime accepts"
            );
            let mut parser = tree_sitter::Parser::new();
            parser
                .set_language(&language)
                .unwrap_or_else(|e| panic!("{name}: {e}"));
            let tree = parser.parse(source, None).unwrap();
            assert!(
                !tree.root_node().has_error(),
                "{name}: the sample did not parse cleanly"
            );
            assert!(tree.root_node().named_child_count() > 0, "{name}");
        }
        assert!(grammar("cobol").is_none());
    }

    #[test]
    fn parse_status_strings() {
        assert_eq!(ParseStatus::Ok.as_str(), "ok");
        assert_eq!(ParseStatus::Partial.as_str(), "partial");
        assert_eq!(ParseStatus::Failed.as_str(), "failed");
        assert_eq!(ParseStatus::None.as_str(), "none");
    }
}
