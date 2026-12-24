//! The `symbol` tool: definitions, references, callers, callees, or the outline of a
//! file. The reference's `src/mcp/tools/symbol.rs`, with the shaping of its
//! `src/syntax/query.rs` (`find`, `info`, the edges of a walk and their `text`) over
//! `exo_graph`.
//!
//! | `op` | Answers | From |
//! |---|---|---|
//! | `definitions` | the definitions `name` names | `Graph::definitions` |
//! | `references` | every resolved reference to them | `Graph::references` |
//! | `callers` | call edges into them, `depth` hops | `Graph::callers` |
//! | `callees` | call edges out of them, `depth` hops | `Graph::callees` |
//! | `outline` | the symbols of one file, in file order | `Graph::outline` |
//!
//! Order: depth, then repository, then the graph's own order (path and line). The
//! cursor is an offset into the merged list. Every repository is asked for its first
//! `offset + limit + 1` items in concise form; the page is cut from the merge, and only
//! the repositories with an item on the page are asked again for detail.
//!
//! `exo_graph::Graph::definitions` takes no path: with a `path` argument the
//! definitions are asked for without a limit and filtered here, as its notes say.

use exo_git::Oid;
use exo_graph::{Graph, NONE, WalkEdge};
use exo_json::{ObjectBuilder, Value};
use exo_search::PathGlob;

use crate::Ctx;
use crate::call::Call;
use crate::cursor::{CursorScope, HeadKey, Position};
use crate::err::{self, Result, invalid, not_found, not_indexed};
use crate::out;
use crate::store::{Head, RepoView};
use crate::support::{expand_repos, found_nothing_yet, page, resolved_ref};

/// Every kind a symbol can have (`sym.kind`).
pub const KINDS: [&str; 13] = [
    "function",
    "method",
    "class",
    "struct",
    "enum",
    "interface",
    "trait",
    "module",
    "type",
    "const",
    "var",
    "field",
    "macro",
];

/// How many definitions an `ambiguous` error lists.
pub const CANDIDATES: usize = 20;

/// How often a call starts over when the index moved under it.
const ATTEMPTS: usize = 3;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Op {
    Definitions,
    References,
    Callers,
    Callees,
    Outline,
}

fn parse_op(op: &str) -> Option<Op> {
    match op {
        "definitions" => Some(Op::Definitions),
        "references" => Some(Op::References),
        "callers" => Some(Op::Callers),
        "callees" => Some(Op::Callees),
        "outline" => Some(Op::Outline),
        _ => None,
    }
}

struct Request<'a> {
    op: Op,
    name: &'a str,
    path: Option<&'a str>,
    kinds: Vec<String>,
    depth: u32,
    limit: usize,
    wanted_ref: Option<&'a str>,
    detailed: bool,
}

fn read_request<'a>(call: &Call<'a>) -> Result<Request<'a>> {
    let op = match call.str("op") {
        Some(text) => parse_op(text),
        None => None,
    };
    let op = match op {
        Some(op) => op,
        None => return Err(invalid("op", "is not an op of symbol")),
    };
    let kinds = call.strings("kind").unwrap_or_default();
    for kind in &kinds {
        if !KINDS.contains(&kind.as_str()) {
            return Err(invalid(
                "kind",
                &format!(
                    "{kind:?} is not a symbol kind; the kinds are {}",
                    KINDS.join(", ")
                ),
            ));
        }
    }
    Ok(Request {
        op,
        name: call.str("name").unwrap_or(""),
        path: call.str("path"),
        kinds,
        depth: call.u32("depth").unwrap_or(1),
        limit: call.limit(),
        wanted_ref: call.str("ref"),
        detailed: call.detailed(),
    })
}

impl Request<'_> {
    fn is_filtered(&self) -> bool {
        self.path.is_some() || !self.kinds.is_empty()
    }
}

/// A repository that answers, at the head it is read at.
struct Target {
    repo: String,
    head: Head,
}

impl Target {
    fn key(&self) -> HeadKey {
        HeadKey::new(&self.repo, &self.head.ref_name, self.head.commit)
    }
}

/// The place of the target's head in the view now, when it is still that head.
fn still_at(view: &RepoView, target: &Target, wanted_ref: Option<&str>) -> Option<usize> {
    let at = match view.head(wanted_ref) {
        Ok(at) => at,
        Err(_) => return None,
    };
    match view.heads.get(at) {
        Some(head) => {
            if head.commit == target.head.commit && head.ref_name == target.head.ref_name {
                Some(at)
            } else {
                None
            }
        }
        None => None,
    }
}

/// One item of an answer: a symbol or an edge, in concise form.
struct Item {
    depth: u32,
    /// `None` for a symbol.
    tier: Option<u8>,
    concise: Value,
}

/// What one repository gave: its items, and whether the name is defined there at all
/// (under the filters asked for).
struct Found {
    items: Vec<Item>,
    defined: bool,
}

// ---------------------------------------------------------------------------
// One repository: the graph's rows as the reference shapes them
// ---------------------------------------------------------------------------

fn opt_string(graph: &Graph, id: u32) -> Option<&str> {
    if id == NONE {
        None
    } else {
        graph.string_opt(id)
    }
}

/// The definitions `name` means under the request's `kind` and `path`, at most
/// `limit`: the reference's `find` and its `take(limit)`. `filtered` false asks for
/// the name alone.
fn find(graph: &Graph, request: &Request<'_>, filtered: bool, limit: usize) -> Result<Vec<u32>> {
    let mut kinds: Vec<&str> = Vec::new();
    let mut path: Option<&str> = None;
    if filtered {
        for kind in &request.kinds {
            kinds.push(kind.as_str());
        }
        path = request.path;
    }
    let glob = match path {
        Some(pattern) => Some(PathGlob::new(pattern)),
        None => None,
    };
    let ask = if glob.is_some() { usize::MAX } else { limit };
    let nodes = match graph.definitions(request.name, &kinds, ask) {
        Some(nodes) => nodes,
        None => return Err(invalid("name", "a symbol name is needed")),
    };
    let glob = match glob {
        Some(glob) => glob,
        None => return Ok(nodes),
    };
    let mut kept = Vec::new();
    for node in nodes {
        if kept.len() >= limit {
            break;
        }
        let file = match graph.symbol(node) {
            Some(sym) => sym.file,
            None => continue,
        };
        if glob.matches(graph.path(file)) {
            kept.push(node);
        }
    }
    Ok(kept)
}

/// A symbol's location: its file, its span and its qualified name.
fn symbol_loc(graph: &Graph, repo: &str, commit: &Oid, node: u32) -> Value {
    match graph.symbol(node) {
        Some(sym) => out::code_loc(
            repo,
            graph.path(sym.file),
            commit,
            Some([sym.start_line, sym.end_line]),
            Some(graph.string(sym.qname)),
        ),
        None => Value::Null,
    }
}

/// `SymbolInfo`: (concise, detailed).
fn info(graph: &Graph, repo: &str, commit: &Oid, node: u32) -> (Value, Value) {
    let sym = match graph.symbol(node) {
        Some(sym) => sym,
        None => return (Value::Null, Value::Null),
    };
    let base = ObjectBuilder::new()
        .field("loc", symbol_loc(graph, repo, commit, node))
        .field("kind", graph.string(sym.kind))
        .field("name", graph.string(sym.name));
    let concise = base.clone().build();
    let mut detailed = base;
    if let Some(signature) = opt_string(graph, sym.signature) {
        detailed = detailed.field("signature", signature);
    }
    if sym.parent != NONE {
        if let Some(parent) = graph.symbol(sym.parent) {
            detailed = detailed.field("parent", graph.string(parent.qname));
        }
    }
    detailed = detailed.field("refs", graph.ref_count(node).0);
    (concise, detailed.build())
}

fn edge_kind(kind: &str) -> &'static str {
    match kind {
        "import" => "import",
        "type" => "type",
        _ => "call",
    }
}

/// `SymbolEdge` without `text`, and the file and line the reference is written at.
fn edge(
    graph: &Graph,
    repo: &str,
    commit: &Oid,
    found: &WalkEdge,
) -> Option<(ObjectBuilder, u32, u32)> {
    let site = graph.site(found.site)?;
    let symbol = match found.from {
        Some(from) => match graph.symbol(from) {
            Some(sym) => Some(graph.string(sym.qname)),
            None => None,
        },
        None => None,
    };
    let from = out::code_loc(
        repo,
        graph.path(site.file),
        commit,
        Some([site.line, site.line]),
        symbol,
    );
    let built = ObjectBuilder::new()
        .field("provenance", "extracted")
        .field("resolver", found.resolver.label())
        .field("tier", u32::from(found.resolver.tier()))
        .field("from", from)
        .field("to", symbol_loc(graph, repo, commit, found.to))
        .field("kind", edge_kind(graph.string(site.kind)))
        .field("depth", found.depth);
    Some((built, site.file, site.line))
}

/// The byte offsets at which the lines of a file start.
fn line_starts(bytes: &[u8]) -> Vec<usize> {
    let mut starts = vec![0usize];
    for (at, b) in bytes.iter().enumerate() {
        if *b == b'\n' {
            starts.push(at.saturating_add(1));
        }
    }
    starts
}

/// Line `line` (from 1) without its line ending.
fn line_text(bytes: &[u8], starts: &[usize], line: u32) -> Option<String> {
    let index = usize::try_from(line.checked_sub(1)?).ok()?;
    let start = *starts.get(index)?;
    let end = match starts.get(index.saturating_add(1)) {
        Some(next) => next.saturating_sub(1),
        None => bytes.len(),
    };
    let raw = bytes.get(start..end)?;
    let raw = match raw.strip_suffix(b"\r") {
        Some(stripped) => stripped,
        None => raw,
    };
    Some(String::from_utf8_lossy(raw).into_owned())
}

fn walk(graph: &Graph, request: &Request<'_>, limit: usize) -> Result<Vec<WalkEdge>> {
    let mut start = find(graph, request, true, exo_graph::queries::MAX_FRONTIER)?;
    start.truncate(exo_graph::queries::MAX_FRONTIER);
    Ok(match request.op {
        Op::References => graph.references(&start, limit),
        Op::Callers => graph.callers(&start, request.depth, limit),
        Op::Callees => graph.callees(&start, request.depth, limit),
        Op::Definitions | Op::Outline => return Err(err::internal("this op has no edges")),
    })
}

/// The first `limit` items of one repository, concise.
fn find_items(
    view: &mut RepoView,
    head: usize,
    request: &Request<'_>,
    limit: usize,
) -> Result<Found> {
    let repo = view.repo_id.clone();
    let commit = match view.heads.get(head) {
        Some(h) => h.commit,
        None => return Err(err::internal("no such head")),
    };
    let (graph, _, _) = view.graph_parts(head)?;
    let mut items = Vec::new();
    if request.op == Op::Definitions {
        for node in find(graph, request, true, limit)? {
            items.push(Item {
                depth: 0,
                tier: None,
                concise: info(graph, &repo, &commit, node).0,
            });
        }
        return Ok(Found {
            defined: !items.is_empty(),
            items,
        });
    }
    // The walk starts from at most MAX_FRONTIER definitions and would leave the rest
    // out without a word. A name that broad is refused instead.
    let max = exo_graph::queries::MAX_FRONTIER;
    let definitions = find(graph, request, true, max.saturating_add(1))?;
    if definitions.len() > max {
        let mut candidates = Vec::new();
        for node in definitions.iter().take(CANDIDATES) {
            candidates.push(symbol_loc(graph, &repo, &commit, *node));
        }
        return Err(err::ambiguous(
            &format!(
                "{:?} names more than {max} definitions in {repo}, which is more than one call walks; the first {CANDIDATES} are listed; narrow it with a qualified name, path or kind",
                request.name
            ),
            candidates,
        ));
    }
    if definitions.is_empty() {
        return Ok(Found {
            items,
            defined: false,
        });
    }
    for found in walk(graph, request, limit)? {
        if let Some((built, _, _)) = edge(graph, &repo, &commit, &found) {
            items.push(Item {
                depth: found.depth,
                tier: Some(found.resolver.tier()),
                concise: built.build(),
            });
        }
    }
    Ok(Found {
        items,
        defined: true,
    })
}

/// The first `limit` items of one repository as (concise, detailed).
fn detail_items(
    view: &mut RepoView,
    head: usize,
    request: &Request<'_>,
    limit: usize,
) -> Result<Vec<(Value, Value)>> {
    let repo = view.repo_id.clone();
    let commit = match view.heads.get(head) {
        Some(h) => h.commit,
        None => return Err(err::internal("no such head")),
    };
    let (graph, inputs, source) = view.graph_parts(head)?;
    let mut out_items = Vec::new();
    if request.op == Op::Definitions {
        for node in find(graph, request, true, limit)? {
            out_items.push(info(graph, &repo, &commit, node));
        }
        return Ok(out_items);
    }
    // Each file is read once and its line starts found once.
    type SourceText = (Vec<u8>, Vec<usize>);
    let mut texts: Vec<(u32, Option<SourceText>)> = Vec::new();
    for found in walk(graph, request, limit)? {
        let (built, file, line) = match edge(graph, &repo, &commit, &found) {
            Some(parts) => parts,
            None => continue,
        };
        let mut at = None;
        for (i, (known, _)) in texts.iter().enumerate() {
            if *known == file {
                at = Some(i);
            }
        }
        let at = match at {
            Some(at) => at,
            None => {
                let path = graph.path(file);
                let oid = match inputs
                    .files
                    .binary_search_by(|listed| listed.path.as_str().cmp(path))
                {
                    Ok(i) => inputs.files.get(i).map(|listed| listed.oid),
                    Err(_) => None,
                };
                let bytes = match oid {
                    Some(oid) => exo_code::BlobSource::read(source, &oid).ok(),
                    None => None,
                };
                let entry = match bytes {
                    Some(bytes) => {
                        let starts = line_starts(&bytes);
                        Some((bytes, starts))
                    }
                    None => None,
                };
                texts.push((file, entry));
                texts.len() - 1
            }
        };
        let text = match texts.get(at) {
            Some((_, Some((bytes, starts)))) => line_text(bytes, starts, line),
            _ => None,
        };
        let concise = built.clone().build();
        let detailed = match text {
            Some(text) => built.field("text", text).build(),
            None => built.build(),
        };
        out_items.push((concise, detailed));
    }
    Ok(out_items)
}

// ---------------------------------------------------------------------------
// The call
// ---------------------------------------------------------------------------

pub fn run(ctx: &mut Ctx<'_>, call: &Call<'_>) -> Result<Value> {
    let request = read_request(call)?;
    let patterns = call.strings("repo");
    let selected = expand_repos(ctx.config, patterns.as_deref())?;
    if request.op == Op::Outline {
        return outline(ctx, call, &request, &selected);
    }
    // A repository the caller named outright must answer; one that a glob or the
    // default brought in may be left out.
    let mut named: Vec<bool> = Vec::with_capacity(selected.len());
    for id in &selected {
        let mut outright = false;
        if let Some(patterns) = &patterns {
            for pattern in patterns {
                if !pattern.contains('*') && exo_cli::status::repo_glob_match(pattern, id) {
                    outright = true;
                }
            }
        }
        named.push(outright);
    }
    for _ in 0..ATTEMPTS {
        if let Some(result) = by_name(ctx, call, &request, &selected, &named)? {
            return Ok(result);
        }
    }
    Err(not_indexed(
        "the index changed under this call several times in a row; make the call again",
    ))
}

/// The error when no selected repository can answer.
fn nothing_answers(
    request: &Request<'_>,
    selected: usize,
    not_indexed_count: usize,
    untracked: usize,
) -> exo_mcp::ToolError {
    if selected == 0 {
        return not_found(&format!(
            "no configured repository matches repo, so {:?} was looked for nowhere",
            request.name
        ));
    }
    if not_indexed_count == 0 {
        return not_found(&format!(
            "none of the {untracked} selected repositories tracks ref {}",
            request.wanted_ref.unwrap_or("HEAD")
        ));
    }
    not_indexed(&format!(
        "none of the {selected} selected repositories can answer yet: {not_indexed_count} not indexed, {untracked} without the ref asked for"
    ))
}

/// The view of a target, when its head has not moved since the call first saw it.
fn revisit<'c>(
    ctx: &'c mut Ctx<'_>,
    target: &Target,
    wanted_ref: Option<&str>,
) -> Option<(&'c mut RepoView, usize)> {
    let view = match ctx.repo(&target.repo) {
        Ok(view) => view,
        Err(_) => return None,
    };
    match still_at(view, target, wanted_ref) {
        Some(head) => Some((view, head)),
        None => None,
    }
}

/// `Ok(None)` when the index moved under the call: the caller starts over.
fn by_name(
    ctx: &mut Ctx<'_>,
    call: &Call<'_>,
    request: &Request<'_>,
    selected: &[String],
    named: &[bool],
) -> Result<Option<Value>> {
    // Without a cursor the first visit of a repository can already ask it for the
    // first page. With one, every head must be known before the cursor can be read.
    let first_page = call.cursor().is_none();
    let first_want = request.limit.saturating_add(1);

    let mut targets: Vec<Target> = Vec::new();
    let mut resolved: Vec<Value> = Vec::new();
    let mut found: Vec<Found> = Vec::new();
    let mut not_indexed_count = 0usize;
    let mut untracked = 0usize;
    let mut unindexed: Vec<String> = Vec::new();
    for (at, id) in selected.iter().enumerate() {
        let outright = named.get(at).copied().unwrap_or(false);
        let view = match ctx.repo(id) {
            Ok(view) => view,
            Err(e) => {
                if err::is(&e, "not_indexed") && !outright {
                    not_indexed_count = not_indexed_count.saturating_add(1);
                    unindexed.push(id.clone());
                    continue;
                }
                return Err(e);
            }
        };
        let head = match view.head(request.wanted_ref) {
            Ok(head) => head,
            Err(e) => {
                if err::is(&e, "not_found") && !outright {
                    untracked = untracked.saturating_add(1);
                    continue;
                }
                return Err(e);
            }
        };
        if let Some(input) = request.wanted_ref {
            resolved.push(resolved_ref(view, head, input)?.to_json());
        }
        if first_page {
            found.push(find_items(view, head, request, first_want)?);
        }
        match view.heads.get(head) {
            Some(h) => targets.push(Target {
                repo: id.clone(),
                head: h.clone(),
            }),
            None => return Err(err::internal("no such head")),
        }
    }
    if targets.is_empty() {
        return Err(nothing_answers(
            request,
            selected.len(),
            not_indexed_count,
            untracked,
        ));
    }

    let mut heads: Vec<HeadKey> = Vec::with_capacity(targets.len());
    for target in &targets {
        heads.push(target.key());
    }
    let scope = CursorScope::new(call.tool, call.args, &heads);
    let offset = match call.cursor() {
        Some(text) => usize::try_from(scope.decode(text)?.offset).unwrap_or(usize::MAX),
        None => 0,
    };
    if !first_page {
        let want = offset.saturating_add(request.limit).saturating_add(1);
        for target in &targets {
            let (view, head) = match revisit(ctx, target, request.wanted_ref) {
                Some(parts) => parts,
                None => return Ok(None),
            };
            found.push(find_items(view, head, request, want)?);
        }
    }

    let mut any_defined = false;
    for f in &found {
        if f.defined {
            any_defined = true;
        }
    }
    if !any_defined {
        // Nothing matched. A name that is defined, only not under `path` or with
        // `kind`, is an empty answer; a name nobody defines is `not_found`.
        let mut defined = false;
        if request.is_filtered() {
            for target in &targets {
                let (view, head) = match revisit(ctx, target, request.wanted_ref) {
                    Some(parts) => parts,
                    None => return Ok(None),
                };
                let (graph, _, _) = view.graph_parts(head)?;
                if !find(graph, request, false, 1)?.is_empty() {
                    defined = true;
                    break;
                }
            }
        }
        // "Nobody defines it" cannot be said while some repositories were left out.
        if !defined && !unindexed.is_empty() {
            return Err(found_nothing_yet(
                &format!("no symbol named {:?}", request.name),
                &unindexed,
                false,
            ));
        }
        if !defined {
            return Err(not_found(&format!(
                "no symbol named {:?} in the {} selected {}",
                request.name,
                targets.len(),
                if targets.len() == 1 {
                    "repository"
                } else {
                    "repositories"
                }
            )));
        }
    }

    // The merge. Repositories were visited in id order and each list is in its own
    // contract order, so a stable sort by depth alone gives depth, repository, path,
    // line. Each item remembers where it came from, for the detail pass.
    let mut merged: Vec<(usize, usize, Item)> = Vec::new();
    for (target, f) in found.into_iter().enumerate() {
        for (position, item) in f.items.into_iter().enumerate() {
            merged.push((target, position, item));
        }
    }
    merged.sort_by_key(|a| a.2.depth);
    let mut all_tier_one = !merged.is_empty();
    for (_, _, item) in &merged {
        if item.tier != Some(1) {
            all_tier_one = false;
        }
    }
    let (on_page, more) = page(merged, offset, request.limit);

    let mut values: Vec<Value> = Vec::with_capacity(on_page.len());
    if request.detailed {
        // How far into each repository's list the page reaches.
        let mut reach = vec![0usize; targets.len()];
        for (target, position, _) in &on_page {
            if let Some(needed) = reach.get_mut(*target) {
                let wanted = position.saturating_add(1);
                if wanted > *needed {
                    *needed = wanted;
                }
            }
        }
        let mut details: Vec<Vec<(Value, Value)>> = Vec::with_capacity(targets.len());
        for (index, target) in targets.iter().enumerate() {
            let needed = reach.get(index).copied().unwrap_or(0);
            if needed == 0 {
                details.push(Vec::new());
                continue;
            }
            let (view, head) = match revisit(ctx, target, request.wanted_ref) {
                Some(parts) => parts,
                None => return Ok(None),
            };
            details.push(detail_items(view, head, request, needed)?);
        }
        for (target, position, item) in &on_page {
            let detailed = match details.get(*target) {
                Some(list) => list.get(*position),
                None => None,
            };
            match detailed {
                Some((concise, detailed)) => {
                    // The second look found another list: the index moved in between.
                    if *concise != item.concise {
                        return Ok(None);
                    }
                    values.push(detailed.clone());
                }
                None => return Ok(None),
            }
        }
    } else {
        for (_, _, item) in on_page {
            values.push(item.concise);
        }
    }

    let served = values.len();
    let mut result = ObjectBuilder::new();
    if !resolved.is_empty() {
        result = result.field("resolved", Value::Array(resolved));
    }
    result = result.field("more", more);
    if more {
        let next = u64::try_from(offset.saturating_add(served)).unwrap_or(u64::MAX);
        result = result.field("cursor", scope.encode(&Position::at(next)));
    }
    let list = if request.op == Op::Definitions {
        "symbols"
    } else {
        "edges"
    };
    result = result.field(list, Value::Array(values)).field(
        "exhaustive",
        all_tier_one && !more && not_indexed_count == 0,
    );
    Ok(Some(result.build()))
}

/// The one file an outline reads: the path without empty and `.` segments.
/// `invalid_argument` for a glob and for a path that names a directory.
fn one_file(path: &str) -> Result<String> {
    if path.contains('*') {
        return Err(invalid(
            "path",
            "op outline reads one file: give its path, not a glob",
        ));
    }
    let mut segments: Vec<&str> = Vec::new();
    for segment in path.split('/') {
        if !segment.is_empty() && segment != "." {
            segments.push(segment);
        }
    }
    if segments.is_empty() || path.ends_with('/') {
        return Err(invalid(
            "path",
            &format!("op outline reads one file: {path:?} names a directory"),
        ));
    }
    Ok(segments.join("/"))
}

/// True when some file of the tree is under `path/`.
fn is_directory(inputs: &exo_code::Inputs, path: &str) -> bool {
    let prefix = format!("{path}/");
    // `files` is in path order: the first path not below the prefix decides.
    let at = inputs
        .files
        .partition_point(|listed| listed.path.as_str() < prefix.as_str());
    match inputs.files.get(at) {
        Some(listed) => listed.path.starts_with(&prefix),
        None => false,
    }
}

fn outline(
    ctx: &mut Ctx<'_>,
    call: &Call<'_>,
    request: &Request<'_>,
    selected: &[String],
) -> Result<Value> {
    let path = one_file(request.path.unwrap_or(""))?;
    let repo = match selected {
        [repo] => repo,
        _ => {
            return Err(invalid(
                "repo",
                "op outline reads one file: give exactly one repository id, without '*'",
            ));
        }
    };
    let view = ctx.repo(repo)?;
    let head = view.head(request.wanted_ref)?;
    let target = match view.heads.get(head) {
        Some(h) => Target {
            repo: repo.clone(),
            head: h.clone(),
        },
        None => return Err(err::internal("no such head")),
    };
    let commit = target.head.commit;
    let mut symbols: Vec<Value> = Vec::new();
    {
        let (graph, inputs, _) = view.graph_parts(head)?;
        let file = match graph.file_by_path(&path) {
            Some(file) => file,
            None => {
                if is_directory(inputs, &path) {
                    return Err(invalid(
                        "path",
                        &format!("op outline reads one file: {path:?} is a directory of {repo}"),
                    ));
                }
                return Err(not_found(&format!(
                    "{repo} has no file {path} at {}",
                    target.head.ref_name
                )));
            }
        };
        for node in graph.outline(file, usize::MAX) {
            let kind = match graph.symbol(node) {
                Some(sym) => graph.string(sym.kind),
                None => continue,
            };
            if !request.kinds.is_empty() && !request.kinds.iter().any(|k| k == kind) {
                continue;
            }
            let (concise, detailed) = info(graph, repo, &commit, node);
            symbols.push(if request.detailed { detailed } else { concise });
        }
    }
    let mut resolved: Vec<Value> = Vec::new();
    if let Some(input) = request.wanted_ref {
        resolved.push(resolved_ref(view, head, input)?.to_json());
    }

    let scope = CursorScope::new(call.tool, call.args, &[target.key()]);
    let offset = match call.cursor() {
        Some(text) => usize::try_from(scope.decode(text)?.offset).unwrap_or(usize::MAX),
        None => 0,
    };
    let (symbols, more) = page(symbols, offset, request.limit);
    let mut result = ObjectBuilder::new();
    if !resolved.is_empty() {
        result = result.field("resolved", Value::Array(resolved));
    }
    result = result.field("more", more);
    if more {
        let next = u64::try_from(offset.saturating_add(symbols.len())).unwrap_or(u64::MAX);
        result = result.field("cursor", scope.encode(&Position::at(next)));
    }
    Ok(result
        .field("symbols", Value::Array(symbols))
        .field("exhaustive", false)
        .build())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_outline_reads_one_file() {
        assert_eq!(one_file("src/./a.rs").unwrap(), "src/a.rs");
        assert_eq!(one_file("/src//a.rs").unwrap(), "src/a.rs");
        for (path, says) in [
            (
                "src/*.rs",
                "path: op outline reads one file: give its path, not a glob",
            ),
            (
                "src/",
                "path: op outline reads one file: \"src/\" names a directory",
            ),
            (
                "./",
                "path: op outline reads one file: \"./\" names a directory",
            ),
            (
                "",
                "path: op outline reads one file: \"\" names a directory",
            ),
        ] {
            let e = one_file(path).unwrap_err();
            assert_eq!(e.code, "invalid_argument");
            assert_eq!(e.field(), Some("path"));
            assert_eq!(e.message, says);
        }
    }

    #[test]
    fn lines_are_cut_at_their_endings() {
        let bytes = b"one\r\ntwo\n\nlast";
        let starts = line_starts(bytes);
        assert_eq!(starts, [0, 5, 9, 10]);
        assert_eq!(line_text(bytes, &starts, 1).as_deref(), Some("one"));
        assert_eq!(line_text(bytes, &starts, 2).as_deref(), Some("two"));
        assert_eq!(line_text(bytes, &starts, 3).as_deref(), Some(""));
        assert_eq!(line_text(bytes, &starts, 4).as_deref(), Some("last"));
        assert_eq!(line_text(bytes, &starts, 5), None);
        assert_eq!(line_text(bytes, &starts, 0), None);
        let ended = b"a\n";
        let starts = line_starts(ended);
        assert_eq!(line_text(ended, &starts, 2).as_deref(), Some(""));
        assert_eq!(
            line_text(b"\xff\n", &[0, 2], 1).as_deref(),
            Some("\u{fffd}")
        );
    }

    #[test]
    fn nothing_answers_says_why() {
        let request = Request {
            op: Op::Definitions,
            name: "f",
            path: None,
            kinds: Vec::new(),
            depth: 1,
            limit: 20,
            wanted_ref: Some("v9"),
            detailed: false,
        };
        let e = nothing_answers(&request, 0, 0, 0);
        assert_eq!(
            (e.code.as_str(), e.message.as_str()),
            (
                "not_found",
                "no configured repository matches repo, so \"f\" was looked for nowhere"
            )
        );
        let e = nothing_answers(&request, 2, 0, 2);
        assert_eq!(
            e.message,
            "none of the 2 selected repositories tracks ref v9"
        );
        let e = nothing_answers(&request, 3, 2, 1);
        assert_eq!(e.code, "not_indexed");
        assert_eq!(
            e.message,
            "none of the 3 selected repositories can answer yet: 2 not indexed, 1 without the ref asked for"
        );
    }

    #[test]
    fn the_directory_test_reads_the_sorted_paths() {
        let oid = Oid::from_hex("a70eb0895e30dc63b738ec01d29e48dbf32fcd96").unwrap();
        let mut inputs = exo_code::Inputs::default();
        for path in ["a.rs", "src-old/x.rs", "src/a.rs", "src/b/c.rs", "srcs.rs"] {
            inputs.files.push(exo_code::Listed {
                path: path.to_string(),
                oid,
            });
        }
        inputs.files.sort();
        assert!(is_directory(&inputs, "src"));
        assert!(is_directory(&inputs, "src/b"));
        assert!(is_directory(&inputs, "src-old"));
        assert!(!is_directory(&inputs, "sr"));
        assert!(!is_directory(&inputs, "src/a.rs"));
        assert!(!is_directory(&inputs, "zzz"));
    }

    #[test]
    fn every_kind_is_known_and_an_unknown_one_is_named() {
        assert_eq!(KINDS.len(), 13);
        assert_eq!(edge_kind("type"), "type");
        assert_eq!(edge_kind("import"), "import");
        assert_eq!(edge_kind("route"), "call");
        assert_eq!(parse_op("outline"), Some(Op::Outline));
        assert_eq!(parse_op("map"), None);
    }
}
