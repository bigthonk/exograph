//! `links`: edges that are not symbol references: between repositories, from notes to
//! code, between notes, and from a note line to what its author was served. Both directions.
//!
//! # What `run` returns
//!
//! [`LinksResult`]: `more`, `cursor`, and `edges` ([`Link`]) or, when `group_by` is
//! given, `groups` ([`Group`]) in their place. `resolved` is always absent: the tool
//! takes no `When` argument. Every commit it names stands on the location that carries
//! it.
//!
//! | Kind | From | To | Also carries |
//! |---|---|---|---|
//! | `package`, `schema`, `route` | the consumer: its manifest or call site | the provider: the declaring file | `name`, `label` (resolver and tier) |
//! | `anchor` | the note line that holds a `code://` anchor | the code it pins | `drift` |
//! | `relation` | a note line | a note, or one line of it | `name`: the relation type, `src`, `mentions`, `endorses`, `supersedes` or `contradicts` |
//! | `evidence` | a note line written through `note_append` | a note, a place in code or a commit its author was served before writing it | |
//!
//! The ends of a repository-to-repository edge are locations at the commit the edge was
//! derived from (`repo.derived_head`): `{repo, path, commit, lines}`, without `lines`
//! when the row names no line, and the bare `{repo}` only when the row names no file.
//! The first three kinds are read from `xedge` in the catalog; the other three come
//! from [`crate::vault::links_each`]. `text`, at `detailed` only, is the source line
//! that states the link: the note line, or the line of the manifest or call site.
//!
//! # The walk
//!
//! `depth` hops, breadth first. Hop 1 is the subject's own edges. Each later hop takes
//! the edges of every place the hop before it reached and that was not expanded yet.
//! An edge is reported once, with the hop it was first found at as its `depth`. `kind`
//! narrows what is reported and what is followed alike. `direction` chooses the edges
//! taken at every place: `out` those that start there, `in` those that end there,
//! `both` either.
//!
//! | Reached | Through | Expanded as |
//! |---|---|---|
//! | a repository | a package, schema or route edge, or as the subject | its repository edges, and the note lines that cite code in it or whose author was served code in it |
//! | a note | an edge that names the note: a relation line, a `src`, a mention, a read-set entry | every line of the note |
//! | a note line | a pointer `[[Note#^line-id]]`, followed outwards | that line only |
//! | a note line | any edge followed inwards (the edge starts at the line) | the whole note that holds the line |
//! | a file or symbol | an anchor or a read-set entry, with `direction: both` | the note lines that cite it or whose author was served it |
//! | a commit, or a repository named by an anchor | an anchor or a read-set entry | not expanded |
//!
//! Order (contract 3.2): depth, then the `from` end by repository, vault, path and line
//! (a note has no repository and sorts first), then kind, the `to` end and the name.
//!
//! # Vaults (contract 7.3)
//!
//! The walk stays in the vaults the caller reads ([`Ctx::vaults`]): a note subject in
//! another is `not_found`, as one that does not exist is, and an edge that would lead
//! into one is left out, so that the vault is never named. A note subject without
//! `vault` is looked for in each readable vault; found in several, it is `ambiguous`.
//! The response lists the vaults walked under `vaults`.
//! Groups: count descending, then key ascending. Both lists are paged by `limit` and
//! `cursor`. A cursor expires when an indexed head moves, and also when the indexed
//! vault changes, because the list it counts into is then another list.
//!
//! # Already checked before `run`
//!
//! By the schema: `repo`, `path`, `symbol`, `note` and `cursor` are non-empty strings
//! (`repo` is one id here, not a list); `line_id` is 12 hex digits; `direction` is
//! `out`, `in` or `both` (default `both`); `kind` is a non-empty list without repeats of
//! `package`, `schema`, `route`, `anchor`, `relation`, `evidence` (absent means every
//! kind); `depth` is 1 to 5 (default 1); `group_by` is `kind`, `repo`, `tier`, `drift`
//! or `author`; `limit` is 1 to 200 (default 20); `verbosity` is set.
//!
//! By the rules ([`crate::mcp::rules`]): exactly one subject is given, `repo` or `note`;
//! `path` and `symbol` are given only with `repo`; `line_id` only with `note`.
//!
//! # Errors of `run`
//!
//! | Code | When |
//! |---|---|
//! | `not_found` | `repo` is not configured; `note` names no note; the note has no line with `line_id` |
//! | `ambiguous` | `note` is a title several notes have (`candidates` lists them) |
//! | `not_indexed` | there is no catalog yet; the note's file exists and is not indexed yet; repository edges are asked for (also by leaving `kind` out) and the repository has no indexed head |
//! | `invalid_argument` | `kind` names `package`, `schema` or `route` and the subject is a note or has a `symbol`; a `cursor` that is not one, or that belongs to another call |
//! | `cursor_expired` | an indexed head moved, or the indexed vault changed, since the cursor was issued |
//!
//! The choices made where the contract is silent are in `docs/ASSUMPTIONS.md`, under
//! "The `links` tool".

use std::collections::{BTreeMap, BTreeSet};

use rusqlite::{Connection, OptionalExtension};

use crate::access::VaultId;
use crate::error::{Error, Result};
use crate::mcp::cursor::{CursorScope, HeadKey, Position};
use crate::mcp::support::{self, Call};
use crate::mcp::types::{
    CodeLoc, Group, Label, Link, LinkEnd, LinkKind, LinksResult, Loc, NoteLoc, RepoRef,
};
use crate::mcp::{Ctx, ToolName};
use crate::store::Root;
use crate::util::{Oid, sha256};
use crate::vault::{self, LinkSubject, Vaults};

/// The kinds read from `xedge`.
const REPO_KINDS: [LinkKind; 3] = [LinkKind::Package, LinkKind::Schema, LinkKind::Route];
/// The kinds read from the vault tables.
const VAULT_KINDS: [LinkKind; 3] = [LinkKind::Anchor, LinkKind::Relation, LinkKind::Evidence];

pub(crate) fn run(ctx: &mut Ctx, call: &Call<'_>) -> Result<LinksResult> {
    debug_assert_eq!(call.tool, ToolName::Links);
    let request = Request::read(call)?;
    if let Subject::Code { repo, .. } = &request.subject
        && ctx.root.config.repo(repo).is_none()
    {
        return Err(Error::not_found(format!("no such repository: {repo}")));
    }
    let readable = ctx.vaults();
    let vaults = Vaults::Only(readable.clone());
    let answer = {
        let catalog = ctx.views.catalog(&ctx.root)?;
        answer(catalog, &ctx.root, &vaults, call, &request)?
    };
    let Answer {
        mut result,
        sources,
    } = answer;
    result.vaults = Some(readable.iter().map(ToString::to_string).collect());
    // The line that states a repository edge is in the consumer's mirror, which is
    // opened only now that the catalog is no longer borrowed, and only for the page.
    if let Some(edges) = result.edges.as_mut() {
        let mut reader = SourceReader::default();
        for (edge, source) in edges.iter_mut().zip(&sources) {
            if let Some(source) = source {
                edge.text = reader.line(ctx, source)?;
            }
        }
    }
    Ok(result)
}

// ---------------------------------------------------------------------------
// The request
// ---------------------------------------------------------------------------

/// What the walk starts from.
#[derive(Clone, Debug, PartialEq, Eq)]
enum Subject {
    /// A repository, optionally a file or directory of it, optionally a symbol.
    Code {
        repo: String,
        path: Option<String>,
        symbol: Option<String>,
    },
    /// A note by path or title, optionally one observation line of it, in `vault`
    /// when it is given.
    Note {
        vault: Option<String>,
        note: String,
        line_id: Option<String>,
    },
}

/// What `group_by` counts by.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum GroupBy {
    /// The repository at the far end of each edge: counted here, from the walk.
    Repo,
    /// `kind`, `tier`, `drift` or `author`: counted by [`vault::link_groups`].
    Other(&'static str),
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct Request {
    subject: Subject,
    outgoing: bool,
    incoming: bool,
    /// The kinds to report and to follow.
    kinds: BTreeSet<LinkKind>,
    depth: u32,
    group_by: Option<GroupBy>,
}

impl Request {
    fn read(call: &Call<'_>) -> Result<Request> {
        let subject = match (call.str("repo"), call.str("note")) {
            (Some(repo), _) => Subject::Code {
                repo: repo.to_string(),
                // "src/" and "/src" name the directory "src"; "/" is the repository.
                path: call
                    .str("path")
                    .map(|path| path.trim_matches('/').to_string())
                    .filter(|path| !path.is_empty()),
                symbol: call.string("symbol"),
            },
            (None, Some(note)) => Subject::Note {
                vault: call
                    .str("vault")
                    .map(|text| VaultId::parse(text).map(|v| v.to_string()))
                    .transpose()?,
                note: note.to_string(),
                line_id: call.string("line_id"),
            },
            // The rules refuse this before a tool runs.
            (None, None) => {
                return Err(Error::invalid(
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
        let named: Option<BTreeSet<LinkKind>> = call.strings("kind").map(|kinds| {
            kinds
                .iter()
                .filter_map(|kind| LinkKind::parse(kind))
                .collect()
        });
        let mut kinds = named
            .clone()
            .unwrap_or_else(|| LinkKind::ALL.iter().copied().collect());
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
            if let Some(kind) = named
                .iter()
                .flatten()
                .find(|kind| REPO_KINDS.contains(kind))
            {
                return Err(Error::invalid("kind", format!("{kind} edges {why}")));
            }
            kinds.retain(|kind| !REPO_KINDS.contains(kind));
        }
        let group_by = match call.str("group_by") {
            None => None,
            Some("repo") => Some(GroupBy::Repo),
            Some("kind") => Some(GroupBy::Other("kind")),
            Some("tier") => Some(GroupBy::Other("tier")),
            Some("drift") => Some(GroupBy::Other("drift")),
            Some("author") => Some(GroupBy::Other("author")),
            // The schema refuses this before a tool runs.
            Some(other) => {
                return Err(Error::invalid(
                    "group_by",
                    format!(
                        "links are grouped by kind, repo, tier, drift or author, not by {other:?}"
                    ),
                ));
            }
        };
        Ok(Request {
            subject,
            outgoing,
            incoming,
            kinds,
            depth: call.u32("depth").unwrap_or(1).clamp(1, 5),
            group_by,
        })
    }

    fn wants_any(&self, kinds: &[LinkKind]) -> bool {
        kinds.iter().any(|kind| self.kinds.contains(kind))
    }
}

// ---------------------------------------------------------------------------
// The answer
// ---------------------------------------------------------------------------

/// The response, and for each edge on the page the line that states it when that line
/// is in a repository and still has to be read.
struct Answer {
    result: LinksResult,
    sources: Vec<Option<SourceLine>>,
}

/// One line of one file at one commit.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
struct SourceLine {
    repo: String,
    commit: Oid,
    path: String,
    line: u32,
}

fn answer(
    catalog: &Connection,
    root: &Root,
    vaults: &Vaults,
    call: &Call<'_>,
    request: &Request,
) -> Result<Answer> {
    match &request.subject {
        Subject::Code { repo, .. } => {
            if request.wants_any(&REPO_KINDS) && derived_head(catalog, repo)?.is_none() {
                return Err(Error::not_indexed(format!(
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
            vault::links_each_in(catalog, root, vaults, &[subject], false, false, false)
                .remove(0)?;
        }
    }

    let scope = CursorScope::new(call.tool.name(), call.args, &index_state(catalog, vaults)?);
    let start = match call.cursor() {
        Some(text) => usize::try_from(scope.decode(text)?.offset).unwrap_or(usize::MAX),
        None => 0,
    };
    let limit = call.limit();
    let next = |served: usize, more: bool| {
        more.then(|| scope.encode(&Position::at(start.saturating_add(served) as u64)))
    };

    // The walk never carries text. A line of a note can hold thousands of anchors, and
    // its text on every edge of the whole walk, before the page is cut, cost gigabytes.
    let found = Walk::new(catalog, root, vaults, request).run()?;
    let mut result = LinksResult::default();
    let mut sources = Vec::new();
    match request.group_by {
        Some(by) => {
            let groups = match by {
                GroupBy::Repo => groups_of(found.iter().map(|f| f.far_repo.clone())),
                GroupBy::Other(by) => {
                    let links: Vec<Link> = found.into_iter().map(|f| f.link).collect();
                    vault::link_groups(catalog, &links, by)?
                }
            };
            let (page, more) = support::page(groups, start, limit);
            result.cursor = next(page.len(), more);
            result.more = more;
            result.groups = Some(page);
        }
        None => {
            let (page, more) = support::page(found, start, limit);
            result.cursor = next(page.len(), more);
            result.more = more;
            let mut edges = Vec::with_capacity(page.len());
            for found in page {
                sources.push(found.source.filter(|_| call.detailed()));
                edges.push(found.link);
            }
            if call.detailed() {
                // The line that states a vault edge is the line it starts at: read
                // now, for the edges of this page only.
                let stated: Vec<(usize, NoteLoc)> = edges
                    .iter()
                    .enumerate()
                    .filter(|(_, edge)| {
                        matches!(
                            edge.kind,
                            LinkKind::Anchor | LinkKind::Relation | LinkKind::Evidence
                        )
                    })
                    .filter_map(|(i, edge)| match &edge.from {
                        LinkEnd::Loc(Loc::Note(from)) => Some((i, from.clone())),
                        _ => None,
                    })
                    .collect();
                let lines: Vec<NoteLoc> = stated.iter().map(|(_, loc)| loc.clone()).collect();
                let texts = vault::line_texts_in(catalog, root, vaults, &lines)?;
                for ((i, _), text) in stated.into_iter().zip(texts) {
                    edges[i].text = text;
                }
            }
            result.edges = Some(edges);
        }
    }
    Ok(Answer { result, sources })
}

/// Groups in contract order: count descending, then key ascending.
fn groups_of(keys: impl Iterator<Item = String>) -> Vec<Group> {
    let mut counts: BTreeMap<String, u64> = BTreeMap::new();
    for key in keys {
        *counts.entry(key).or_default() += 1;
    }
    let mut groups: Vec<Group> = counts
        .into_iter()
        .map(|(key, count)| Group { key, count })
        .collect();
    groups.sort_by(|a, b| b.count.cmp(&a.count).then_with(|| a.key.cmp(&b.key)));
    groups
}

/// The commit a repository's `xedge` rows were derived from. `None` for a repository
/// the catalog does not list, or one with no indexed head.
fn derived_head(catalog: &Connection, repo: &str) -> Result<Option<Oid>> {
    Ok(catalog
        .query_row(
            "SELECT derived_head FROM repo WHERE name = ?1",
            [repo],
            |r| r.get::<_, Option<Oid>>(0),
        )
        .optional()?
        .flatten())
}

/// Everything in the catalog that a `links` answer is a function of, as the heads of a
/// cursor: the indexed head of every tracked ref, the commit each repository's edges
/// were derived from, and one entry that stands for the indexed notes of the vaults
/// the caller reads.
fn index_state(catalog: &Connection, vaults: &Vaults) -> Result<Vec<HeadKey>> {
    let mut heads = Vec::new();
    let mut stmt = catalog.prepare(
        "SELECT r.name, f.ref_name, f.indexed_head FROM repo_ref f
         JOIN repo r ON r.id = f.repo_id WHERE f.indexed_head IS NOT NULL",
    )?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        heads.push(HeadKey::new(
            row.get::<_, String>(0)?,
            row.get::<_, String>(1)?,
            row.get::<_, Oid>(2)?,
        ));
    }
    // A ref name cannot be empty, so these cannot be taken for a tracked ref.
    let mut stmt =
        catalog.prepare("SELECT name, derived_head FROM repo WHERE derived_head IS NOT NULL")?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        heads.push(HeadKey::new(
            row.get::<_, String>(0)?,
            "",
            row.get::<_, Oid>(1)?,
        ));
    }
    // The vault: every indexed note by path and checksum. A write through
    // `note_append` changes its note, so the write log needs no entry of its own.
    let mut text = Vec::new();
    let mut stmt =
        catalog.prepare("SELECT vault, path, checksum FROM note ORDER BY vault, path")?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        let vault: String = row.get(0)?;
        if !vaults.allows(&vault) {
            continue;
        }
        text.extend_from_slice(vault.as_bytes());
        text.push(0);
        text.extend_from_slice(row.get::<_, String>(1)?.as_bytes());
        text.push(0);
        text.extend_from_slice(&row.get::<_, Vec<u8>>(2)?);
        text.push(b'\n');
    }
    // A repository id cannot be empty either.
    if let Some(digest) = Oid::from_bytes(&sha256(&text)) {
        heads.push(HeadKey::new("", "vault", digest));
    }
    Ok(heads)
}

// ---------------------------------------------------------------------------
// The walk
// ---------------------------------------------------------------------------

/// A place the walk can stand at and take edges from.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
enum Node {
    /// A repository as such, or a file or directory of it as the subject: its
    /// repository edges and the note lines that cite it.
    Repo { repo: String, path: Option<String> },
    /// A place in a repository that an anchor or a read-set entry names, or a subject
    /// with a symbol: only the note lines that cite it.
    Code {
        repo: String,
        path: Option<String>,
        symbol: Option<String>,
    },
    /// Every line of a note. Holds the vault and the vault path, or for the subject the
    /// name as the caller gave it, with the vault when the caller gave one.
    Note { vault: Option<String>, note: String },
    /// One observation line of a note.
    Line {
        vault: Option<String>,
        note: String,
        line_id: String,
    },
}

impl Node {
    fn of_subject(subject: &Subject) -> Node {
        match subject {
            Subject::Code {
                repo,
                path,
                symbol: None,
            } => Node::Repo {
                repo: repo.clone(),
                path: path.clone(),
            },
            Subject::Code { repo, path, symbol } => Node::Code {
                repo: repo.clone(),
                path: path.clone(),
                symbol: symbol.clone(),
            },
            Subject::Note {
                vault,
                note,
                line_id: None,
            } => Node::Note {
                vault: vault.clone(),
                note: note.clone(),
            },
            Subject::Note {
                vault,
                note,
                line_id: Some(line_id),
            } => Node::Line {
                vault: vault.clone(),
                note: note.clone(),
                line_id: line_id.clone(),
            },
        }
    }

    /// The node as the vault module is asked about it.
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
        matches!(self, Node::Repo { .. } | Node::Code { .. })
    }
}

/// An edge the walk found.
struct Found {
    link: Link,
    /// [`identity`] of the link: the last key of the order.
    identity: String,
    /// The key of `group_by: repo`: the repository at the end away from the place the
    /// walk stood at, else the one at the near end, else empty.
    far_repo: String,
    /// The line that states a repository edge.
    source: Option<SourceLine>,
}

fn repo_of(end: &LinkEnd) -> Option<&str> {
    match end {
        LinkEnd::Repo(r) => Some(&r.repo),
        LinkEnd::Loc(Loc::Code(c)) => Some(&c.repo),
        LinkEnd::Loc(Loc::Commit(c)) => Some(&c.repo),
        LinkEnd::Loc(Loc::Note(_)) => None,
    }
}

/// `(repository, vault, path, line)` of one end, for ordering. A note has no
/// repository, and code no vault.
fn end_key(end: &LinkEnd) -> (String, String, String, u32) {
    match end {
        LinkEnd::Repo(r) => (r.repo.clone(), String::new(), String::new(), 0),
        LinkEnd::Loc(Loc::Commit(c)) => (c.repo.clone(), String::new(), String::new(), 0),
        LinkEnd::Loc(Loc::Code(c)) => (
            c.repo.clone(),
            String::new(),
            c.path.clone(),
            c.lines.map_or(0, |l| l[0]),
        ),
        LinkEnd::Loc(Loc::Note(n)) => (
            String::new(),
            n.vault.clone(),
            n.note.clone(),
            n.lines.map_or(0, |l| l[0]),
        ),
    }
}

/// What makes an edge the same edge wherever the walk meets it: everything but the hop
/// it was found at and the text that `detailed` adds.
fn identity(link: &Link) -> String {
    let bare = Link {
        depth: 0,
        text: None,
        ..link.clone()
    };
    format!("{bare:?}")
}

/// True when `path` is `at`, or lies under it.
fn at_or_below(path: &str, at: &str) -> bool {
    path == at
        || path
            .strip_prefix(at)
            .is_some_and(|rest| rest.starts_with('/'))
}

/// One end of a repository edge: the file and line the row names at the commit the row
/// was derived from, or the bare repository when it names no file or the commit is not
/// known.
fn xedge_end(repo: &str, head: Option<Oid>, path: Option<&str>, line: Option<i64>) -> LinkEnd {
    match (head, path.filter(|path| !path.is_empty())) {
        (Some(commit), Some(path)) => LinkEnd::Loc(Loc::Code(CodeLoc {
            repo: repo.to_string(),
            path: path.to_string(),
            commit,
            lines: line
                .and_then(|line| u32::try_from(line).ok())
                .filter(|line| *line > 0)
                .map(|line| [line, line]),
            symbol: None,
        })),
        _ => LinkEnd::Repo(RepoRef {
            repo: repo.to_string(),
        }),
    }
}

struct Walk<'a> {
    catalog: &'a Connection,
    root: &'a Root,
    vaults: &'a Vaults,
    request: &'a Request,
    found: Vec<Found>,
    reported: BTreeSet<String>,
    visited: BTreeSet<Node>,
    /// What the edges of this hop reached.
    next: BTreeSet<Node>,
}

impl<'a> Walk<'a> {
    fn new(
        catalog: &'a Connection,
        root: &'a Root,
        vaults: &'a Vaults,
        request: &'a Request,
    ) -> Self {
        Walk {
            catalog,
            root,
            vaults,
            request,
            found: Vec::new(),
            reported: BTreeSet::new(),
            visited: BTreeSet::new(),
            next: BTreeSet::new(),
        }
    }

    /// Every edge within `depth` hops of the subject, in contract order.
    fn run(mut self) -> Result<Vec<Found>> {
        let mut frontier = vec![Node::of_subject(&self.request.subject)];
        self.visited.extend(frontier.iter().cloned());
        for hop in 1..=self.request.depth {
            if frontier.is_empty() {
                break;
            }
            if self.request.wants_any(&REPO_KINDS) {
                for node in &frontier {
                    if let Node::Repo { repo, path } = node {
                        self.repo_edges(repo, path.as_deref(), hop)?;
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
            let reached = std::mem::take(&mut self.next);
            frontier = reached
                .iter()
                .filter(|node| !self.visited.contains(*node))
                // A note that is expanded whole covers each of its lines.
                .filter(|node| match node {
                    Node::Line { vault, note, .. } => {
                        let whole = Node::Note {
                            vault: vault.clone(),
                            note: note.clone(),
                        };
                        !self.visited.contains(&whole) && !reached.contains(&whole)
                    }
                    _ => true,
                })
                .cloned()
                .collect();
            self.visited.extend(frontier.iter().cloned());
        }
        let mut found = self.found;
        found.sort_by_cached_key(|f| {
            (
                f.link.depth,
                end_key(&f.link.from),
                f.link.kind.as_str(),
                end_key(&f.link.to),
                f.link.name.clone().unwrap_or_default(),
                f.identity.clone(),
            )
        });
        Ok(found)
    }

    /// Records an edge found at `hop`, unless an earlier hop or another node of this
    /// hop already found it.
    fn report(&mut self, mut link: Link, hop: u32, far_repo: String, source: Option<SourceLine>) {
        link.depth = hop;
        let identity = identity(&link);
        if self.reported.insert(identity.clone()) {
            self.found.push(Found {
                link,
                identity,
                far_repo,
                source,
            });
        }
    }

    /// The package, schema and route edges at a repository, narrowed to the consumer's
    /// files at or below `path` on the way out and to the provider's on the way in.
    fn repo_edges(&mut self, repo: &str, path: Option<&str>, hop: u32) -> Result<()> {
        for outgoing in [true, false] {
            let wanted = if outgoing {
                self.request.outgoing
            } else {
                self.request.incoming
            };
            if !wanted {
                continue;
            }
            let side = if outgoing { "s.name" } else { "d.name" };
            let mut stmt = self.catalog.prepare(&format!(
                "SELECT s.name, s.derived_head, d.name, d.derived_head, x.kind, x.name,
                        x.src_path, x.src_line, x.dst_path, x.dst_line, x.resolver, x.tier
                 FROM xedge x JOIN repo s ON s.id = x.src_repo JOIN repo d ON d.id = x.dst_repo
                 WHERE {side} = ?1
                 ORDER BY s.name, d.name, x.kind, x.name, x.src_path, x.src_line"
            ))?;
            let mut rows = stmt.query([repo])?;
            while let Some(row) = rows.next()? {
                let src: String = row.get(0)?;
                let src_head: Option<Oid> = row.get(1)?;
                let dst: String = row.get(2)?;
                let dst_head: Option<Oid> = row.get(3)?;
                let kind: String = row.get(4)?;
                let name: String = row.get(5)?;
                let src_path: String = row.get(6)?;
                let src_line: i64 = row.get(7)?;
                let dst_path: Option<String> = row.get(8)?;
                let dst_line: Option<i64> = row.get(9)?;
                let resolver: String = row.get(10)?;
                let tier: i64 = row.get(11)?;

                let Some(kind) = LinkKind::parse(&kind).filter(|kind| REPO_KINDS.contains(kind))
                else {
                    continue;
                };
                if !self.request.kinds.contains(&kind) {
                    continue;
                }
                if let Some(at) = path {
                    let near = if outgoing {
                        Some(src_path.as_str())
                    } else {
                        dst_path.as_deref()
                    };
                    if !near.is_some_and(|near| at_or_below(near, at)) {
                        continue;
                    }
                }
                let from = xedge_end(&src, src_head, Some(&src_path), Some(src_line));
                let to = xedge_end(&dst, dst_head, dst_path.as_deref(), dst_line);
                let source = match &from {
                    LinkEnd::Loc(Loc::Code(CodeLoc {
                        repo,
                        path,
                        commit,
                        lines: Some([line, _]),
                        ..
                    })) => Some(SourceLine {
                        repo: repo.clone(),
                        commit: *commit,
                        path: path.clone(),
                        line: *line,
                    }),
                    _ => None,
                };
                let far = if outgoing { dst } else { src };
                self.next.insert(Node::Repo {
                    repo: far.clone(),
                    path: None,
                });
                let link = Link {
                    kind,
                    from,
                    to,
                    depth: hop,
                    name: Some(name),
                    label: Some(Label::new(resolver, u8::try_from(tier).unwrap_or(u8::MAX))),
                    drift: None,
                    by: None,
                    text: None,
                    cut: None,
                };
                self.report(link, hop, far, source);
            }
        }
        Ok(())
    }

    /// The anchor, relation and evidence edges that start (`outgoing`) or end at each
    /// node of the frontier.
    fn vault_edges(&mut self, frontier: &[Node], outgoing: bool, hop: u32) -> Result<()> {
        // Nothing in the vault tables starts at code.
        let nodes: Vec<&Node> = frontier
            .iter()
            .filter(|node| !(outgoing && node.is_code()))
            .collect();
        if nodes.is_empty() {
            return Ok(());
        }
        let subjects: Vec<LinkSubject> = nodes.iter().map(|node| node.vault_subject()).collect();
        let answers = vault::links_each_in(
            self.catalog,
            self.root,
            self.vaults,
            &subjects,
            outgoing,
            !outgoing,
            false,
        );
        for (node, answer) in nodes.into_iter().zip(answers) {
            let links = match answer {
                Ok(links) => links,
                // A place an edge names and the index does not hold, such as a note a
                // read-set lists that was deleted since, has no edges of its own.
                Err(Error::NotFound(_) | Error::NotIndexed(_) | Error::Ambiguous { .. })
                    if hop > 1 =>
                {
                    continue;
                }
                Err(e) => return Err(e),
            };
            for link in links {
                if !self.request.kinds.contains(&link.kind) {
                    continue;
                }
                let (near, far) = if outgoing {
                    (&link.from, &link.to)
                } else {
                    (&link.to, &link.from)
                };
                if hop == 1 {
                    self.name_the_subject(node, near);
                }
                if let Some(reached) = self.landing(far, outgoing) {
                    self.next.insert(reached);
                }
                let far_repo = repo_of(far)
                    .or_else(|| repo_of(near))
                    .unwrap_or_default()
                    .to_string();
                self.report(link, hop, far_repo, None);
            }
        }
        Ok(())
    }

    /// A note subject is given by path or by title. Its edges say which note it is, and
    /// the walk must know so as not to expand it a second time.
    fn name_the_subject(&mut self, subject: &Node, near: &LinkEnd) {
        let LinkEnd::Loc(Loc::Note(loc)) = near else {
            return;
        };
        match subject {
            Node::Note { .. } => {
                self.visited.insert(Node::Note {
                    vault: Some(loc.vault.clone()),
                    note: loc.note.clone(),
                });
            }
            Node::Line { line_id, .. } => {
                self.visited.insert(Node::Line {
                    vault: Some(loc.vault.clone()),
                    note: loc.note.clone(),
                    line_id: line_id.clone(),
                });
            }
            _ => {}
        }
    }

    /// The place an edge leads to, when the walk goes on from there.
    fn landing(&self, far: &LinkEnd, outgoing: bool) -> Option<Node> {
        match far {
            LinkEnd::Loc(Loc::Note(loc)) => Some(match (&loc.line_id, outgoing) {
                // A pointer names one line, and what that line rests on is the line's
                // own edges.
                (Some(line_id), true) => Node::Line {
                    vault: Some(loc.vault.clone()),
                    note: loc.note.clone(),
                    line_id: line_id.clone(),
                },
                // An edge followed inwards starts at a line, but what points at a
                // line's claim mostly names its note: a mention, a citation, a
                // read-set entry.
                _ => Node::Note {
                    vault: Some(loc.vault.clone()),
                    note: loc.note.clone(),
                },
            }),
            // Code has no edges out, so it is a place to go on from only when edges in
            // are taken too.
            LinkEnd::Loc(Loc::Code(loc)) if self.request.incoming => Some(Node::Code {
                repo: loc.repo.clone(),
                path: Some(loc.path.clone()),
                symbol: loc.symbol.clone(),
            }),
            // A commit, or a repository an anchor names without a usable commit, is
            // not a place in a tree.
            _ => None,
        }
    }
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
    fn line(&mut self, ctx: &mut Ctx, source: &SourceLine) -> Result<Option<String>> {
        let key = (source.repo.clone(), source.commit, source.path.clone());
        if !self.files.contains_key(&key) {
            let bytes = match read_file(ctx, source) {
                Ok(bytes) => bytes,
                Err(Error::NotFound(_) | Error::NotIndexed(_)) => None,
                Err(e) => return Err(e),
            };
            self.files.insert(key.clone(), bytes);
        }
        let Some(Some(bytes)) = self.files.get(&key) else {
            return Ok(None);
        };
        let Some(index) = source.line.checked_sub(1) else {
            return Ok(None);
        };
        Ok(bytes.split(|b| *b == b'\n').nth(index as usize).map(|raw| {
            let raw = raw.strip_suffix(b"\r").unwrap_or(raw);
            String::from_utf8_lossy(raw).into_owned()
        }))
    }
}

fn read_file(ctx: &mut Ctx, source: &SourceLine) -> Result<Option<Vec<u8>>> {
    let limit = ctx.root.config.max_text_bytes;
    let view = ctx.views.repo(&ctx.root, &source.repo)?;
    let Some(entry) = view.mirror.entry_at(&source.commit, &source.path)? else {
        return Ok(None);
    };
    if view.mirror.blob_size(&entry.oid)? > limit {
        return Ok(None);
    }
    Ok(Some(view.mirror.blob(&entry.oid)?))
}
