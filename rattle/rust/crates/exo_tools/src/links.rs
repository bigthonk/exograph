//! The `links` tool: edges that are not symbol references. The reference's
//! `src/mcp/tools/links.rs`.
//!
//! | Kind | From | To |
//! |---|---|---|
//! | `anchor` | the note line that holds a `code://` anchor | the code it pins |
//! | `relation` | a note line | a note, or one line of it (`name`: the relation type) |
//! | `evidence` | a note line written through `note_append` | what its author was served |
//! | `package`, `schema`, `route` | a repository | a repository |
//!
//! The first three come from `exo_notes::links::links`, one subject and one hop at a
//! time, through the caller's `Gate`; the walk over them is here, as in the reference.
//!
//! The repository kinds are the reference's `xedge` rows, derived by
//! `exo_code::derive_xedges` from the rows at the default head of every repository
//! with an indexed head. The reference writes them at the end of a sync; here they are
//! derived on the first call that needs them and kept in the session's `Views` until a
//! default head moves. A repository edge runs from the consumer's file and line to the
//! provider's, at the commits they were derived from, and is labelled with its resolver
//! and tier; at `detailed` its `text` is the consumer's line, read from the mirror.
//!
//! An anchor edge carries the `drift` of its anchor (`crate::drift`), checked for the
//! edges of the page served; `group_by: "drift"` checks every anchor edge found.
//!
//! # The walk
//!
//! `depth` hops, breadth first. Hop 1 is the subject's own edges; each later hop takes
//! the edges of every place the hop before reached and that was not expanded yet. An
//! edge is reported once, at the hop it was first found. `kind` narrows what is
//! reported and what is followed alike. A note reached is expanded whole; a line
//! reached through a pointer followed outwards is expanded alone; code is expanded
//! (into the lines that cite it) only when edges inwards are taken.
//!
//! Order: depth, the `from` end by repository, vault, path and line, kind, the `to`
//! end likewise, the name, and then what tells the remaining edges apart (the
//! reference orders those by the `Debug` text of its `Link`).
//!
//! A cursor expires when an indexed head moves, and when a note of a readable vault
//! changes.

use std::collections::{BTreeMap, BTreeSet};

use exo_access::VaultId;
use exo_code::XEdge;
use exo_git::Oid;
use exo_json::{ObjectBuilder, Value};
use exo_notes::gate::{Gate, NoteLoc};
use exo_notes::links::LinkSubject;

use crate::drift::{DriftEngine, drift_json};
use exo_notes::out::{CodeLoc, Link, LinkEnd, LinkKind};

use crate::Ctx;
use crate::call::Call;
use crate::cursor::{CursorScope, HeadKey, Position};
use crate::err::{self, Result, internal, invalid, not_found, not_indexed};
use crate::out;
use crate::store;
use crate::support;

const REPO_KINDS: [&str; 3] = ["package", "schema", "route"];
const VAULT_KINDS: [&str; 3] = ["anchor", "relation", "evidence"];

pub fn run(ctx: &mut Ctx<'_>, call: &Call<'_>) -> Result<Value> {
    let request = Request::read(call)?;
    if let Subject::Code { repo, .. } = &request.subject {
        if ctx.config.repo(repo).is_none() {
            return Err(not_found(&format!("no such repository: {repo}")));
        }
    }
    let readable = ctx.readable_vaults();

    ctx.notes.refresh(ctx.root_dir, ctx.config)?;
    let documents = ctx.notes.documents();
    let repo_ids = ctx.repo_ids();
    let snapshot = ctx.notes.snapshot(&documents, &repo_ids)?;
    let reach = ctx.reach();
    let gate = Gate::new(&snapshot, &reach);

    // The default indexed head of every repository: what the reference calls the
    // head its edges were derived from.
    let mut heads: Vec<HeadKey> = Vec::new();
    let mut subject_has_head = true;
    for repo in &ctx.config.repos {
        let state = store::read_state(ctx.root_dir, &repo.id);
        let mut derived = false;
        if let Some(state) = &state {
            for head in &state.heads {
                heads.push(HeadKey::new(&repo.id, &head.ref_name, head.commit));
            }
            if let Some(first) = state.heads.first() {
                heads.push(HeadKey::new(&repo.id, "", first.commit));
                derived = true;
            }
        }
        if let Subject::Code { repo: subject, .. } = &request.subject {
            if *subject == repo.id {
                subject_has_head = derived;
            }
        }
    }

    match &request.subject {
        Subject::Code { repo, .. } => {
            if request.wants_any(&REPO_KINDS) && !subject_has_head {
                return Err(not_indexed(&format!(
                    "repository {repo} has no indexed head yet, so its package, schema and route edges are not known; ask for kind anchor and evidence to get the links the vault holds"
                )));
            }
        }
        Subject::Note {
            vault,
            note,
            line_id,
        } => {
            // `not_found`, `ambiguous` and `not_indexed` for the note and its line,
            // whatever kinds and direction were asked for.
            let subject = LinkSubject::Note {
                vault: vault.clone(),
                note: note.clone(),
                line_id: line_id.clone(),
            };
            if let Err(e) = exo_notes::links::links(&gate, &subject, false, false, false) {
                return Err(err::notes(&e));
            }
        }
    }

    if let Some(digest) = vault_digest(&gate) {
        heads.push(HeadKey::new("", "vault", digest));
    }
    let scope = CursorScope::new(call.tool, call.args, &heads);
    let start = match call.cursor() {
        Some(text) => usize::try_from(scope.decode(text)?.offset).unwrap_or(usize::MAX),
        None => 0,
    };
    let limit = call.limit();

    let (xedges, derived) =
        if request.wants_any(&REPO_KINDS) && matches!(request.subject, Subject::Code { .. }) {
            repository_edges(ctx.root_dir, ctx.config, &mut *ctx.views)?
        } else {
            (Vec::new(), BTreeMap::new())
        };
    let mut engine = DriftEngine::new(ctx.root_dir, ctx.config, &mut *ctx.views, &mut *ctx.drift);
    let found = Walk::new(&gate, &request, &mut engine, &xedges, &derived).run()?;
    let mut result = ObjectBuilder::new();
    match request.group_by {
        Some(by) => {
            let groups = match by {
                "repo" => {
                    let mut counts: BTreeMap<String, u64> = BTreeMap::new();
                    for f in &found {
                        let count = counts.entry(f.far_repo.clone()).or_insert(0);
                        *count = count.saturating_add(1);
                    }
                    let mut groups: Vec<(String, u64)> = counts.into_iter().collect();
                    groups.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
                    groups
                }
                "drift" => {
                    // Only an anchor has a drift; every other edge counts under the
                    // empty key.
                    let mut links: Vec<Link> = Vec::with_capacity(found.len());
                    let mut states = Vec::with_capacity(found.len());
                    let mut repo_keys: Vec<String> = Vec::new();
                    for f in found {
                        match f.edge {
                            Edge::Vault(link) => {
                                states.push(match (&link.kind, &link.anchor) {
                                    (LinkKind::Anchor, Some(anchor)) => {
                                        Some(engine.of(anchor).state)
                                    }
                                    _ => None,
                                });
                                links.push(link);
                            }
                            Edge::Repo(_) => repo_keys.push(String::new()),
                        }
                    }
                    let mut out = Vec::new();
                    for group in exo_notes::links::link_groups_by_drift(&links, &states) {
                        out.push((group.key, group.count));
                    }
                    merge_groups(out, repo_keys)
                }
                other => {
                    let mut links: Vec<Link> = Vec::with_capacity(found.len());
                    let mut repo_keys: Vec<String> = Vec::new();
                    for f in found {
                        match f.edge {
                            Edge::Vault(link) => links.push(link),
                            // A repository edge has a kind and a tier, and no author.
                            Edge::Repo(link) => repo_keys.push(match other {
                                "kind" => link.kind.to_string(),
                                "tier" => link.tier.to_string(),
                                _ => String::new(),
                            }),
                        }
                    }
                    let mut out = Vec::new();
                    if !links.is_empty() || repo_keys.is_empty() {
                        let groups = match exo_notes::links::link_groups(&gate, &links, other) {
                            Ok(groups) => groups,
                            Err(e) => return Err(err::notes(&e)),
                        };
                        for group in groups {
                            out.push((group.key, group.count));
                        }
                    }
                    merge_groups(out, repo_keys)
                }
            };
            let (page, more) = support::page(groups, start, limit);
            result = result.field("more", more);
            if more {
                result = result.field(
                    "cursor",
                    scope.encode(&Position::at(start.saturating_add(page.len()) as u64)),
                );
            }
            let mut list = Vec::with_capacity(page.len());
            for (key, count) in page {
                list.push(
                    ObjectBuilder::new()
                        .field("key", key)
                        .field("count", count)
                        .build(),
                );
            }
            result = result.field("groups", Value::Array(list));
        }
        None => {
            let (page, more) = support::page(found, start, limit);
            result = result.field("more", more);
            if more {
                result = result.field(
                    "cursor",
                    scope.encode(&Position::at(start.saturating_add(page.len()) as u64)),
                );
            }
            // The line that states a vault edge is the line it starts at: read now,
            // for the edges of this page only.
            let mut vault_at: Vec<usize> = Vec::new();
            let texts: Vec<Option<String>> = if call.detailed() {
                let mut lines: Vec<NoteLoc> = Vec::with_capacity(page.len());
                for (i, f) in page.iter().enumerate() {
                    if let Edge::Vault(link) = &f.edge {
                        vault_at.push(i);
                        lines.push(link.from.clone());
                    }
                }
                exo_notes::links::line_texts(&gate, &lines)
            } else {
                Vec::new()
            };
            let mut vault_texts: Vec<Option<&str>> = Vec::with_capacity(page.len());
            for _ in 0..page.len() {
                vault_texts.push(None);
            }
            for (k, i) in vault_at.iter().enumerate() {
                if let (Some(Some(text)), Some(slot)) = (texts.get(k), vault_texts.get_mut(*i)) {
                    *slot = Some(text.as_str());
                }
            }
            // Vault edges first, while the drift engine holds the session's views.
            let mut shown: Vec<Option<Value>> = Vec::with_capacity(page.len());
            for (i, f) in page.iter().enumerate() {
                match &f.edge {
                    Edge::Vault(link) => {
                        let text = match vault_texts.get(i) {
                            Some(text) => *text,
                            None => None,
                        };
                        let drift = match (&link.kind, &link.anchor) {
                            (LinkKind::Anchor, Some(anchor)) => {
                                Some(drift_json(anchor, &engine.of(anchor)))
                            }
                            _ => None,
                        };
                        shown.push(Some(link_json(link, text, drift)));
                    }
                    Edge::Repo(_) => shown.push(None),
                }
            }
            drop(engine);
            // The line that states a repository edge is in the consumer's mirror, read
            // now, for the edges of this page only.
            let mut reader = SourceReader::default();
            let mut edges = Vec::with_capacity(page.len());
            for (f, done) in page.iter().zip(shown) {
                match (done, &f.edge) {
                    (Some(value), _) => edges.push(value),
                    (None, Edge::Repo(link)) => {
                        let text = match (&link.source, call.detailed()) {
                            (Some(source), true) => reader.line(ctx, source)?,
                            _ => None,
                        };
                        edges.push(repo_link_json(link, text.as_deref()));
                    }
                    (None, Edge::Vault(_)) => return Err(internal("a vault edge was not shown")),
                }
            }
            result = result.field("edges", Value::Array(edges));
        }
    }
    Ok(result.field("vaults", out::strings(&readable)).build())
}

// ---------------------------------------------------------------------------
// The request
// ---------------------------------------------------------------------------

#[derive(Clone, Debug, PartialEq, Eq)]
enum Subject {
    Code {
        repo: String,
        path: Option<String>,
        symbol: Option<String>,
    },
    Note {
        vault: Option<String>,
        note: String,
        line_id: Option<String>,
    },
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct Request {
    subject: Subject,
    outgoing: bool,
    incoming: bool,
    /// The kinds reported and followed, by name.
    kinds: BTreeSet<String>,
    depth: u32,
    group_by: Option<&'static str>,
}

const ALL_KINDS: [&str; 6] = [
    "package", "schema", "route", "anchor", "relation", "evidence",
];

impl Request {
    fn read(call: &Call<'_>) -> Result<Request> {
        let subject = match (call.str("repo"), call.str("note")) {
            (Some(repo), _) => {
                // "src/" and "/src" name the directory "src"; "/" is the repository.
                let path = match call.str("path") {
                    Some(path) => {
                        let trimmed = path.trim_matches('/');
                        if trimmed.is_empty() {
                            None
                        } else {
                            Some(trimmed.to_string())
                        }
                    }
                    None => None,
                };
                Subject::Code {
                    repo: repo.to_string(),
                    path,
                    symbol: match call.str("symbol") {
                        Some(s) => Some(s.to_string()),
                        None => None,
                    },
                }
            }
            (None, Some(note)) => {
                let vault = match call.str("vault") {
                    Some(text) => match VaultId::parse(text) {
                        Ok(id) => Some(id.to_string()),
                        Err(e) => return Err(err::access(&e)),
                    },
                    None => None,
                };
                Subject::Note {
                    vault,
                    note: note.to_string(),
                    line_id: match call.str("line_id") {
                        Some(s) => Some(s.to_string()),
                        None => None,
                    },
                }
            }
            // The rules refuse this before a tool runs.
            (None, None) => {
                return Err(invalid(
                    "repo|note",
                    "give exactly one subject: repo, or note",
                ));
            }
        };
        let (outgoing, incoming) = match call.str("direction") {
            Some("out") => (true, false),
            Some("in") => (false, true),
            _ => (true, true),
        };
        let named: Option<Vec<String>> = call.strings("kind");
        let mut kinds: BTreeSet<String> = BTreeSet::new();
        match &named {
            Some(list) => {
                for kind in list {
                    if ALL_KINDS.contains(&kind.as_str()) {
                        kinds.insert(kind.clone());
                    }
                }
            }
            None => {
                for kind in ALL_KINDS {
                    kinds.insert(kind.to_string());
                }
            }
        }
        // Where no walk from the subject can meet a repository edge, leaving `kind` out
        // means the kinds the subject can have, and naming one of the others is a
        // mistake to point out, not an empty list to return.
        let no_repo_edges = match &subject {
            Subject::Note { .. } => Some(
                "run between repositories, and the subject is a note: give repo, or ask for kind anchor, relation and evidence",
            ),
            Subject::Code {
                symbol: Some(_), ..
            } => Some(
                "are recorded for files, not symbols: leave symbol out, or ask for kind anchor and evidence",
            ),
            Subject::Code { symbol: None, .. } => None,
        };
        if let Some(why) = no_repo_edges {
            // The reference names the first such kind in its own order of kinds.
            for kind in REPO_KINDS {
                if named.is_some() && kinds.contains(kind) {
                    return Err(invalid("kind", &format!("{kind} edges {why}")));
                }
            }
            for kind in REPO_KINDS {
                kinds.remove(kind);
            }
        }
        let group_by = match call.str("group_by") {
            None => None,
            Some("repo") => Some("repo"),
            Some("kind") => Some("kind"),
            Some("tier") => Some("tier"),
            Some("drift") => Some("drift"),
            Some("author") => Some("author"),
            // The schema refuses this before a tool runs.
            Some(other) => {
                return Err(invalid(
                    "group_by",
                    &format!(
                        "links are grouped by kind, repo, tier, drift or author, not by {other:?}"
                    ),
                ));
            }
        };
        let depth = match call.u32("depth") {
            Some(depth) => depth.clamp(1, 5),
            None => 1,
        };
        Ok(Request {
            subject,
            outgoing,
            incoming,
            kinds,
            depth,
            group_by,
        })
    }

    fn wants_any(&self, kinds: &[&str]) -> bool {
        for kind in kinds {
            if self.kinds.contains(*kind) {
                return true;
            }
        }
        false
    }
}

/// A digest of every note the caller may read, by vault, path and checksum, as a
/// head that moves when any of them changes.
fn vault_digest(gate: &Gate<'_>) -> Option<Oid> {
    let mut rows: Vec<(&str, &str, [u8; 32])> = Vec::new();
    for vault in gate.vaults() {
        for note in vault.notes() {
            rows.push((vault.name(), note.path(), note.row().checksum));
        }
    }
    rows.sort();
    let mut text: Vec<u8> = Vec::new();
    for (vault, path, checksum) in rows {
        text.extend_from_slice(vault.as_bytes());
        text.push(0);
        text.extend_from_slice(path.as_bytes());
        text.push(0);
        text.extend_from_slice(&checksum);
        text.push(b'\n');
    }
    Oid::from_bytes(&exo_hash::sha256(&text))
}

// ---------------------------------------------------------------------------
// The walk
// ---------------------------------------------------------------------------

/// A place a walk can stand on and go on from.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
enum Node {
    /// A repository, or a directory or file of it.
    Repo {
        repo: String,
        path: Option<String>,
    },
    /// A file or a symbol, reached through an anchor or a read-set entry.
    Code {
        repo: String,
        path: Option<String>,
        symbol: Option<String>,
    },
    Note {
        vault: Option<String>,
        note: String,
    },
    Line {
        vault: Option<String>,
        note: String,
        line_id: String,
    },
}

impl Node {
    fn of_subject(subject: &Subject) -> Node {
        match subject {
            Subject::Code { repo, path, symbol } => match symbol {
                None => Node::Repo {
                    repo: repo.clone(),
                    path: path.clone(),
                },
                Some(_) => Node::Code {
                    repo: repo.clone(),
                    path: path.clone(),
                    symbol: symbol.clone(),
                },
            },
            Subject::Note {
                vault,
                note,
                line_id,
            } => match line_id {
                None => Node::Note {
                    vault: vault.clone(),
                    note: note.clone(),
                },
                Some(line_id) => Node::Line {
                    vault: vault.clone(),
                    note: note.clone(),
                    line_id: line_id.clone(),
                },
            },
        }
    }

    fn vault_subject(&self) -> LinkSubject {
        match self {
            Node::Repo { repo, path } => LinkSubject::Code {
                repo: repo.clone(),
                path: path.clone(),
                symbol: None,
            },
            Node::Code { repo, path, symbol } => LinkSubject::Code {
                repo: repo.clone(),
                path: path.clone(),
                symbol: symbol.clone(),
            },
            Node::Note { vault, note } => LinkSubject::Note {
                vault: vault.clone(),
                note: note.clone(),
                line_id: None,
            },
            Node::Line {
                vault,
                note,
                line_id,
            } => LinkSubject::Note {
                vault: vault.clone(),
                note: note.clone(),
                line_id: Some(line_id.clone()),
            },
        }
    }

    fn is_code(&self) -> bool {
        match self {
            Node::Repo { .. } | Node::Code { .. } => true,
            Node::Note { .. } | Node::Line { .. } => false,
        }
    }
}

type EndKey = (String, String, String, u32);

/// `(repository, vault, path, line)` of the far end, for ordering.
fn end_key(end: &LinkEnd) -> EndKey {
    match end {
        LinkEnd::Repo(repo) => (repo.clone(), String::new(), String::new(), 0),
        LinkEnd::Commit { repo, .. } => (repo.clone(), String::new(), String::new(), 0),
        LinkEnd::Code(c) => (
            c.repo.clone(),
            String::new(),
            c.path.clone(),
            match c.lines {
                Some(l) => l[0],
                None => 0,
            },
        ),
        LinkEnd::Note(n) => note_key(n),
    }
}

fn note_key(n: &NoteLoc) -> EndKey {
    (
        String::new(),
        n.vault().to_string(),
        n.note().to_string(),
        n.first_line(),
    )
}

fn debug_lines(lines: Option<[u32; 2]>) -> String {
    match lines {
        Some(l) => format!("Some([{}, {}])", l[0], l[1]),
        None => "None".to_string(),
    }
}

fn debug_opt(text: Option<&str>) -> String {
    match text {
        Some(text) => format!("Some({text:?})"),
        None => "None".to_string(),
    }
}

/// The far end as the `Debug` text of the reference's `LinkEnd` spells it: what the
/// reference's order falls back on, so that ties break the same way.
fn end_debug(end: &LinkEnd) -> String {
    match end {
        LinkEnd::Repo(repo) => format!("Repo(RepoRef {{ repo: {repo:?} }})"),
        LinkEnd::Commit { repo, commit } => {
            format!("Loc(Commit(CommitLoc {{ repo: {repo:?}, commit: Oid({commit}) }}))")
        }
        LinkEnd::Code(c) => format!(
            "Loc(Code(CodeLoc {{ repo: {:?}, path: {:?}, commit: Oid({}), lines: {}, symbol: {} }}))",
            c.repo,
            c.path,
            c.commit,
            debug_lines(c.lines),
            debug_opt(c.symbol.as_deref())
        ),
        LinkEnd::Note(n) => format!(
            "Loc(Note(NoteLoc {{ vault: {:?}, note: {:?}, checksum: {:?}, lines: {}, line_id: {} }}))",
            n.vault(),
            n.note(),
            n.checksum(),
            debug_lines(n.lines()),
            debug_opt(n.line_id())
        ),
    }
}

/// What tells two edges apart, whatever hop found them.
type Identity = (&'static str, EndKey, String, String, String, String);

fn identity(link: &Link) -> Identity {
    (
        link.kind.as_str(),
        note_key(&link.from),
        match link.from.line_id() {
            Some(id) => id.to_string(),
            None => String::new(),
        },
        end_debug(&link.to),
        match &link.name {
            Some(name) => name.clone(),
            None => String::new(),
        },
        match &link.anchor {
            Some(anchor) => anchor.anchor.clone(),
            None => String::new(),
        },
    )
}

/// A `package`, `schema` or `route` edge: one `xedge` row seen from the walk.
#[derive(Clone, Debug, PartialEq, Eq)]
struct RepoLink {
    kind: &'static str,
    /// The consumer's file and line, or the bare repository.
    from: LinkEnd,
    /// The provider's file and line, or the bare repository.
    to: LinkEnd,
    depth: u32,
    /// The package, service, rpc or route.
    name: String,
    resolver: &'static str,
    tier: u8,
    /// The line that states the edge: (repository, commit, path, line).
    source: Option<(String, Oid, String, u32)>,
}

fn repo_identity(link: &RepoLink) -> Identity {
    (
        link.kind,
        end_key(&link.from),
        end_debug(&link.from),
        end_debug(&link.to),
        link.name.clone(),
        String::new(),
    )
}

#[derive(Clone, Debug)]
enum Edge {
    Vault(Link),
    Repo(RepoLink),
}

struct Found {
    edge: Edge,
    /// The repository at the far end of the hop that found the edge; empty for an
    /// edge between notes.
    far_repo: String,
}

type SortKey = (u32, EndKey, &'static str, EndKey, String, String, String);

fn sort_key(edge: &Edge) -> SortKey {
    match edge {
        Edge::Vault(link) => (
            link.depth,
            note_key(&link.from),
            link.kind.as_str(),
            end_key(&link.to),
            match &link.name {
                Some(name) => name.clone(),
                None => String::new(),
            },
            end_debug(&link.to),
            match &link.anchor {
                Some(anchor) => anchor.anchor.clone(),
                None => String::new(),
            },
        ),
        Edge::Repo(link) => (
            link.depth,
            end_key(&link.from),
            link.kind,
            end_key(&link.to),
            link.name.clone(),
            end_debug(&link.to),
            String::new(),
        ),
    }
}

/// Group counts from the vault's grouping and the keys of the repository edges, in
/// contract order: count descending, then key ascending.
fn merge_groups(groups: Vec<(String, u64)>, keys: Vec<String>) -> Vec<(String, u64)> {
    let mut counts: BTreeMap<String, u64> = BTreeMap::new();
    for (key, count) in groups {
        let total = match counts.get(&key) {
            Some(known) => known.saturating_add(count),
            None => count,
        };
        counts.insert(key, total);
    }
    for key in keys {
        let total = match counts.get(&key) {
            Some(known) => known.saturating_add(1),
            None => 1,
        };
        counts.insert(key, total);
    }
    let mut out: Vec<(String, u64)> = counts.into_iter().collect();
    out.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    out
}

/// True when `path` is `at`, or lies under it.
fn at_or_below(path: &str, at: &str) -> bool {
    match path.strip_prefix(at) {
        Some(rest) => rest.is_empty() || rest.starts_with('/'),
        None => false,
    }
}

/// One end of a repository edge: the file and line the row names at the commit the row
/// was derived from, or the bare repository when it names no file or the commit is not
/// known.
fn xedge_end(repo: &str, head: Option<&Oid>, path: &str, line: u32) -> LinkEnd {
    if let Some(commit) = head {
        if !path.is_empty() {
            return LinkEnd::Code(CodeLoc {
                repo: repo.to_string(),
                path: path.to_string(),
                commit: commit.to_hex(),
                lines: if line > 0 { Some([line, line]) } else { None },
                symbol: None,
            });
        }
    }
    LinkEnd::Repo(repo.to_string())
}

/// The edges between repositories at their default heads, and those heads: derived on
/// the first call that needs them, and again when a default head moved.
fn repository_edges(
    root_dir: &std::path::Path,
    config: &exo_config::Config,
    views: &mut store::Views,
) -> Result<(Vec<XEdge>, BTreeMap<String, Oid>)> {
    let mut key: Vec<(String, Oid)> = Vec::new();
    for repo in &config.repos {
        if let Some(state) = store::read_state(root_dir, &repo.id) {
            if let Some(first) = state.heads.first() {
                key.push((repo.id.clone(), first.commit));
            }
        }
    }
    key.sort();
    let mut heads: BTreeMap<String, Oid> = BTreeMap::new();
    for (id, commit) in &key {
        heads.insert(id.clone(), *commit);
    }
    if let Some((known, edges)) = &views.xedges {
        if *known == key {
            return Ok((edges.clone(), heads));
        }
    }
    let mut facts: Vec<exo_code::RepoFacts> = Vec::with_capacity(key.len());
    for (id, _) in &key {
        // A repository whose mirror or index went away has no rows, as a shard the
        // reference cannot open.
        let view = match views.repo(root_dir, config, id) {
            Ok(view) => view,
            Err(e) => {
                if e.code == "not_indexed" {
                    continue;
                }
                return Err(e);
            }
        };
        match view.graph_parts(0) {
            Ok((_, inputs, _)) => facts.push(exo_code::RepoFacts::from_inputs(id, inputs)),
            Err(e) => {
                if e.code == "not_indexed" {
                    continue;
                }
                return Err(e);
            }
        }
    }
    let edges = exo_code::derive_xedges(&facts);
    views.xedges = Some((key, edges.clone()));
    Ok((edges, heads))
}

fn repo_of(end: &LinkEnd) -> Option<&str> {
    match end {
        LinkEnd::Repo(repo) => Some(repo.as_str()),
        LinkEnd::Code(c) => Some(c.repo.as_str()),
        LinkEnd::Commit { repo, .. } => Some(repo.as_str()),
        LinkEnd::Note(_) => None,
    }
}

struct Walk<'a, 'e> {
    gate: &'a Gate<'a>,
    request: &'a Request,
    /// The edges between repositories, in the reference's reading order.
    xedges: &'a [XEdge],
    /// The commit each repository's edges were derived from.
    derived: &'a BTreeMap<String, Oid>,
    /// Spells out the commits anchors abbreviate.
    engine: &'a mut DriftEngine<'e>,
    found: Vec<Found>,
    reported: BTreeSet<Identity>,
    visited: BTreeSet<Node>,
    next: BTreeSet<Node>,
}

impl<'a, 'e> Walk<'a, 'e> {
    fn new(
        gate: &'a Gate<'a>,
        request: &'a Request,
        engine: &'a mut DriftEngine<'e>,
        xedges: &'a [XEdge],
        derived: &'a BTreeMap<String, Oid>,
    ) -> Walk<'a, 'e> {
        Walk {
            gate,
            request,
            xedges,
            derived,
            engine,
            found: Vec::new(),
            reported: BTreeSet::new(),
            visited: BTreeSet::new(),
            next: BTreeSet::new(),
        }
    }

    fn run(mut self) -> Result<Vec<Found>> {
        let mut frontier = vec![Node::of_subject(&self.request.subject)];
        for node in &frontier {
            self.visited.insert(node.clone());
        }
        for hop in 1..=self.request.depth {
            if frontier.is_empty() {
                break;
            }
            if self.request.wants_any(&REPO_KINDS) {
                for node in &frontier {
                    if let Node::Repo { repo, path } = node {
                        self.repo_edges(repo, path.as_deref(), hop);
                    }
                }
            }
            if self.request.wants_any(&VAULT_KINDS) {
                if self.request.outgoing {
                    self.vault_edges(&frontier, true, hop)?;
                }
                if self.request.incoming {
                    self.vault_edges(&frontier, false, hop)?;
                }
            }
            let reached = core::mem::take(&mut self.next);
            let mut fresh: Vec<Node> = Vec::new();
            for node in &reached {
                if self.visited.contains(node) {
                    continue;
                }
                // A note that is expanded whole covers each of its lines.
                if let Node::Line { vault, note, .. } = node {
                    let whole = Node::Note {
                        vault: vault.clone(),
                        note: note.clone(),
                    };
                    if self.visited.contains(&whole) || reached.contains(&whole) {
                        continue;
                    }
                }
                fresh.push(node.clone());
            }
            for node in &fresh {
                self.visited.insert(node.clone());
            }
            frontier = fresh;
        }
        let mut keyed: Vec<(SortKey, Found)> = Vec::with_capacity(self.found.len());
        for found in self.found {
            keyed.push((sort_key(&found.edge), found));
        }
        keyed.sort_by(|a, b| a.0.cmp(&b.0));
        let mut out = Vec::with_capacity(keyed.len());
        for (_, found) in keyed {
            out.push(found);
        }
        Ok(out)
    }

    fn vault_edges(&mut self, frontier: &[Node], outgoing: bool, hop: u32) -> Result<()> {
        for node in frontier {
            // Nothing in the vault tables starts at code.
            if outgoing && node.is_code() {
                continue;
            }
            let links = match exo_notes::links::links(
                self.gate,
                &node.vault_subject(),
                outgoing,
                !outgoing,
                false,
            ) {
                Ok(links) => links,
                Err(e) => {
                    // A place an edge names and the index does not hold, such as a
                    // note a read-set lists that was deleted since, has no edges.
                    if hop > 1 {
                        match e {
                            exo_notes::error::Error::NotFound(_)
                            | exo_notes::error::Error::NotIndexed(_)
                            | exo_notes::error::Error::Ambiguous { .. } => continue,
                            exo_notes::error::Error::InvalidArgument { .. } => {}
                        }
                    }
                    return Err(err::notes(&e));
                }
            };
            for mut link in links {
                if !self.request.kinds.contains(link.kind.as_str()) {
                    continue;
                }
                // An anchor that abbreviates its commit ends at the commit the
                // repository says it is, as the reference stores it.
                let pinned = match exo_notes::links::abbreviated_anchor(&link) {
                    Some(anchor) => self.engine.of(anchor).commit,
                    None => None,
                };
                if let Some(commit) = pinned {
                    exo_notes::links::pin_anchor(&mut link, &commit);
                }
                if hop == 1 {
                    // Outwards the near end is the line the edge starts at; inwards
                    // it is the note the edge ends at.
                    let near = if outgoing {
                        Some(&link.from)
                    } else {
                        match &link.to {
                            LinkEnd::Note(n) => Some(n),
                            _ => None,
                        }
                    };
                    if let Some(near) = near {
                        self.name_the_subject(node, near);
                    }
                }
                let reached = if outgoing {
                    self.landing_end(&link.to)
                } else {
                    Some(Node::Note {
                        vault: Some(link.from.vault().to_string()),
                        note: link.from.note().to_string(),
                    })
                };
                if let Some(reached) = reached {
                    self.next.insert(reached);
                }
                // The repository of the far end, else of the near end.
                let far_repo = match repo_of(&link.to) {
                    Some(repo) => repo.to_string(),
                    None => String::new(),
                };
                link.depth = hop;
                link.text = None;
                let id = identity(&link);
                if self.reported.insert(id) {
                    self.found.push(Found {
                        edge: Edge::Vault(link),
                        far_repo,
                    });
                }
            }
        }
        Ok(())
    }

    /// The package, schema and route edges at a repository, narrowed to the consumer's
    /// files at or below `path` on the way out and to the provider's on the way in.
    fn repo_edges(&mut self, repo: &str, path: Option<&str>, hop: u32) {
        for outgoing in [true, false] {
            let wanted = if outgoing {
                self.request.outgoing
            } else {
                self.request.incoming
            };
            if !wanted {
                continue;
            }
            for x in self.xedges {
                let side = if outgoing { &x.src } else { &x.dst };
                if side != repo {
                    continue;
                }
                if !self.request.kinds.contains(x.kind) {
                    continue;
                }
                if let Some(at) = path {
                    let near = if outgoing {
                        x.src_path.as_str()
                    } else {
                        x.dst_path.as_str()
                    };
                    if !at_or_below(near, at) {
                        continue;
                    }
                }
                let from = xedge_end(&x.src, self.derived.get(&x.src), &x.src_path, x.src_line);
                let to = xedge_end(&x.dst, self.derived.get(&x.dst), &x.dst_path, x.dst_line);
                let source = match &from {
                    LinkEnd::Code(c) => match (c.lines, self.derived.get(&x.src)) {
                        (Some([line, _]), Some(commit)) => {
                            Some((c.repo.clone(), *commit, c.path.clone(), line))
                        }
                        _ => None,
                    },
                    _ => None,
                };
                let far = if outgoing {
                    x.dst.clone()
                } else {
                    x.src.clone()
                };
                self.next.insert(Node::Repo {
                    repo: far.clone(),
                    path: None,
                });
                let link = RepoLink {
                    kind: x.kind,
                    from,
                    to,
                    depth: hop,
                    name: x.name.clone(),
                    resolver: x.resolver,
                    tier: x.tier,
                    source,
                };
                if self.reported.insert(repo_identity(&link)) {
                    self.found.push(Found {
                        edge: Edge::Repo(link),
                        far_repo: far,
                    });
                }
            }
        }
    }

    /// The subject was given by title, or without its vault: the place it turned out
    /// to be is visited too, so that an edge back to it does not expand it again.
    fn name_the_subject(&mut self, subject: &Node, near: &NoteLoc) {
        match subject {
            Node::Note { .. } => {
                self.visited.insert(Node::Note {
                    vault: Some(near.vault().to_string()),
                    note: near.note().to_string(),
                });
            }
            Node::Line { line_id, .. } => {
                self.visited.insert(Node::Line {
                    vault: Some(near.vault().to_string()),
                    note: near.note().to_string(),
                    line_id: line_id.clone(),
                });
            }
            Node::Repo { .. } | Node::Code { .. } => {}
        }
    }

    /// Where an edge followed outwards lands.
    fn landing_end(&self, far: &LinkEnd) -> Option<Node> {
        match far {
            LinkEnd::Note(loc) => Some(match loc.line_id() {
                // A pointer names one line, and what that line rests on is the
                // line's own edges.
                Some(line_id) => Node::Line {
                    vault: Some(loc.vault().to_string()),
                    note: loc.note().to_string(),
                    line_id: line_id.to_string(),
                },
                None => Node::Note {
                    vault: Some(loc.vault().to_string()),
                    note: loc.note().to_string(),
                },
            }),
            // Code has no edges out, so it is a place to go on from only when edges
            // in are taken too.
            LinkEnd::Code(loc) => {
                if self.request.incoming {
                    Some(Node::Code {
                        repo: loc.repo.clone(),
                        path: Some(loc.path.clone()),
                        symbol: loc.symbol.clone(),
                    })
                } else {
                    None
                }
            }
            // A commit, or a repository an anchor names without a usable commit, is
            // not a place in a tree.
            LinkEnd::Commit { .. } | LinkEnd::Repo(_) => None,
        }
    }
}

// ---------------------------------------------------------------------------
// The answer
// ---------------------------------------------------------------------------

fn end_json(end: &LinkEnd) -> Value {
    match end {
        LinkEnd::Note(loc) => out::note_loc(loc),
        LinkEnd::Repo(repo) => ObjectBuilder::new().field("repo", repo.as_str()).build(),
        LinkEnd::Commit { repo, commit } => ObjectBuilder::new()
            .field("repo", repo.as_str())
            .field("commit", commit.as_str())
            .build(),
        LinkEnd::Code(c) => {
            let mut o = ObjectBuilder::new()
                .field("repo", c.repo.as_str())
                .field("path", c.path.as_str())
                .field("commit", c.commit.as_str());
            if let Some(lines) = c.lines {
                o = o.field("lines", out::lines(lines));
            }
            if let Some(symbol) = &c.symbol {
                o = o.field("symbol", symbol.as_str());
            }
            o.build()
        }
    }
}

/// A repository edge as the reference serialises its `Link`: with a `label` and, at
/// `detailed`, the consumer's line.
fn repo_link_json(link: &RepoLink, text: Option<&str>) -> Value {
    let label = ObjectBuilder::new()
        .field("provenance", "extracted")
        .field("resolver", link.resolver)
        .field("tier", u64::from(link.tier))
        .build();
    let mut o = ObjectBuilder::new()
        .field("kind", link.kind)
        .field("from", end_json(&link.from))
        .field("to", end_json(&link.to))
        .field("depth", link.depth)
        .field("name", link.name.as_str())
        .field("label", label);
    if let Some(text) = text {
        o = o.field("text", text);
    }
    o.build()
}

// ---------------------------------------------------------------------------
// The line that states a repository edge
// ---------------------------------------------------------------------------

/// Reads source lines from mirrors, each file once per call.
#[derive(Default)]
struct SourceReader {
    files: BTreeMap<(String, Oid, String), Option<Vec<u8>>>,
}

impl SourceReader {
    /// The line, without its line break. `None` when the repository, the commit, the
    /// file or the line is not there to read, or the file is over the text size limit.
    fn line(
        &mut self,
        ctx: &mut Ctx<'_>,
        source: &(String, Oid, String, u32),
    ) -> Result<Option<String>> {
        let (repo, commit, path, line) = source;
        let key = (repo.clone(), *commit, path.clone());
        if !self.files.contains_key(&key) {
            let bytes = match read_file(ctx, repo, commit, path) {
                Ok(bytes) => bytes,
                Err(e) => {
                    if e.code == "not_found" || e.code == "not_indexed" {
                        None
                    } else {
                        return Err(e);
                    }
                }
            };
            self.files.insert(key.clone(), bytes);
        }
        let Some(Some(bytes)) = self.files.get(&key) else {
            return Ok(None);
        };
        let Some(index) = line.checked_sub(1) else {
            return Ok(None);
        };
        let mut start = 0usize;
        let mut at = 0u32;
        let mut i = 0usize;
        while i <= bytes.len() {
            if i == bytes.len() || bytes[i] == b'\n' {
                if at == index {
                    let mut raw = &bytes[start..i];
                    if raw.last() == Some(&b'\r') {
                        raw = &raw[..raw.len() - 1];
                    }
                    return Ok(Some(String::from_utf8_lossy(raw).into_owned()));
                }
                at = at.saturating_add(1);
                start = i + 1;
            }
            i += 1;
        }
        Ok(None)
    }
}

/// The content at `path` in `commit` of a repository, unless it is larger than the
/// text size limit.
fn read_file(ctx: &mut Ctx<'_>, repo: &str, commit: &Oid, path: &str) -> Result<Option<Vec<u8>>> {
    let limit = ctx.config.max_text_bytes;
    let view = ctx.repo(repo)?;
    let entry = match view.git.repo.entry_at(commit, path.as_bytes()) {
        Ok(Some(entry)) => entry,
        Ok(None) => return Ok(None),
        Err(exo_git::Error::NotFound(_)) => return Ok(None),
        Err(e) => return Err(internal(&format!("git: {e}"))),
    };
    store::read_blob(&mut view.git, &entry.oid, limit)
}

fn link_json(link: &Link, text: Option<&str>, drift: Option<Value>) -> Value {
    let mut o = ObjectBuilder::new()
        .field("kind", link.kind.as_str())
        .field("from", out::note_loc(&link.from))
        .field("to", end_json(&link.to))
        .field("depth", link.depth);
    if let Some(name) = &link.name {
        o = o.field("name", name.as_str());
    }
    if let Some(drift) = drift {
        o = o.field("drift", drift);
    }
    if let Some(by) = &link.by {
        o = o.field(
            "by",
            ObjectBuilder::new()
                .field("actor", by.actor.as_str())
                .field("kind", by.kind.as_str())
                .build(),
        );
    }
    if let Some(text) = text {
        o = o.field("text", text);
    }
    o.build()
}

#[cfg(test)]
mod tests {
    use super::*;
    use exo_json::Map;
    use exo_notes::out::CodeLoc;

    fn args(text: &str) -> Map {
        match exo_json::parse(text) {
            Ok(Value::Object(map)) => map,
            _ => Map::new(),
        }
    }

    fn request(text: &str) -> Result<Request> {
        let map = args(text);
        Request::read(&Call {
            tool: "links",
            args: &map,
            given: &map,
        })
    }

    #[test]
    fn the_subject_and_its_kinds() {
        let r = request(r#"{"repo":"r/a","path":"/src/","direction":"in","depth":9}"#).unwrap();
        assert_eq!(
            r.subject,
            Subject::Code {
                repo: "r/a".to_string(),
                path: Some("src".to_string()),
                symbol: None
            }
        );
        assert_eq!((r.outgoing, r.incoming, r.depth), (false, true, 5));
        assert_eq!(r.kinds.len(), 6);
        assert!(r.wants_any(&REPO_KINDS));
        // "/" is the repository.
        let root = request(r#"{"repo":"r/a","path":"/"}"#).unwrap();
        assert_eq!(
            root.subject,
            Subject::Code {
                repo: "r/a".to_string(),
                path: None,
                symbol: None
            }
        );
        // A note, or a symbol, has no repository edges: left out when not named.
        let note = request(r#"{"note":"a.md","vault":"org"}"#).unwrap();
        assert!(!note.wants_any(&REPO_KINDS) && note.wants_any(&VAULT_KINDS));
        let symbol = request(r#"{"repo":"r/a","symbol":"f"}"#).unwrap();
        assert_eq!(symbol.kinds.len(), 3);
    }

    #[test]
    fn a_repository_kind_named_where_none_can_be_is_an_error_on_kind() {
        let e = request(r#"{"note":"a.md","kind":["anchor","route","package"]}"#).unwrap_err();
        assert_eq!(e.field(), Some("kind"));
        assert!(
            e.message
                .starts_with("kind: package edges run between repositories"),
            "{}",
            e.message
        );
        let e = request(r#"{"repo":"r/a","symbol":"f","kind":["schema"]}"#).unwrap_err();
        assert!(
            e.message
                .starts_with("kind: schema edges are recorded for files, not symbols"),
            "{}",
            e.message
        );
        assert_eq!(
            request(r#"{"note":"a.md","vault":"no such kind/x"}"#)
                .unwrap_err()
                .code,
            "invalid_argument"
        );
        assert_eq!(request("{}").unwrap_err().field(), Some("repo|note"));
    }

    #[test]
    fn the_far_end_reads_as_the_references_debug_text() {
        let commit = "3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d".to_string();
        assert_eq!(
            end_debug(&LinkEnd::Repo("r/a".to_string())),
            "Repo(RepoRef { repo: \"r/a\" })"
        );
        assert_eq!(
            end_debug(&LinkEnd::Commit {
                repo: "r".to_string(),
                commit: commit.clone()
            }),
            format!("Loc(Commit(CommitLoc {{ repo: \"r\", commit: Oid({commit}) }}))")
        );
        let code = LinkEnd::Code(CodeLoc {
            repo: "r".to_string(),
            path: "a \"b\".rs".to_string(),
            commit: commit.clone(),
            lines: Some([3, 9]),
            symbol: None,
        });
        assert_eq!(
            end_debug(&code),
            format!(
                "Loc(Code(CodeLoc {{ repo: \"r\", path: \"a \\\"b\\\".rs\", commit: Oid({commit}), lines: Some([3, 9]), symbol: None }}))"
            )
        );
        // A file sorts before the commit, the commit before the bare repository.
        let commit_end = end_debug(&LinkEnd::Commit {
            repo: "r".to_string(),
            commit,
        });
        assert!(end_debug(&code) < commit_end);
        assert!(commit_end < end_debug(&LinkEnd::Repo("r".to_string())));
    }

    #[test]
    fn nodes_of_subjects() {
        let line = Subject::Note {
            vault: None,
            note: "T".to_string(),
            line_id: Some("0123456789ab".to_string()),
        };
        let node = Node::of_subject(&line);
        assert!(!node.is_code());
        assert_eq!(
            node.vault_subject(),
            LinkSubject::Note {
                vault: None,
                note: "T".to_string(),
                line_id: Some("0123456789ab".to_string())
            }
        );
        let symbol = Subject::Code {
            repo: "r".to_string(),
            path: None,
            symbol: Some("f".to_string()),
        };
        assert!(matches!(Node::of_subject(&symbol), Node::Code { .. }));
        let repo = Subject::Code {
            repo: "r".to_string(),
            path: None,
            symbol: None,
        };
        assert!(matches!(Node::of_subject(&repo), Node::Repo { .. }));
    }
}
