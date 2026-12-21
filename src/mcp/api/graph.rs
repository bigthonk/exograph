//! `GET /api/graph`: what the Brain Atlas draws (design spec, sections 8.1 and 16),
//! filtered to the vaults the caller reads.
//!
//! | Query | Answer |
//! |---|---|
//! | none | every readable vault with its count of derived notes, the reefs, `ticks`; no notes, no edges |
//! | `vault` | that vault: its folders and notes (paged by `cursor`), its sources, and the relation, citation and anchor edges of the notes on the page |
//! | `folder` (with `vault`) | the notes at or below that folder of the vault |
//! | `as_of` | lines valid on that day: `valid_lines`, the provenance, author and category counts, the edges and `ticks` follow it; `resolved` names the day |
//!
//! **Read from the catalog.** The atlas needs every note of a vault at once, with
//! counts no tool returns (`search` needs a query and returns lines; `status` counts
//! across vaults), so the answer is read from the index's `note`, `obs`, `rel`, `link`
//! and `author` tables. It is as current as the index: a note written a moment ago
//! shows once the indexer has seen it, as in `search`. With no catalog yet the answer
//! is `not_indexed`.
//!
//! **Vault reach (contract 7.3).** Only the vaults [`Ctx::vaults`] lists are counted or
//! named. A `vault` outside them is `not_found`, worded as for a vault that does not
//! exist. An edge whose far end is a note in an unreadable vault, or a target that does
//! not resolve, is left out. A note superseded only by lines in an unreadable vault
//! does not count as superseded. A reef is a repository id as the anchors of readable
//! notes write it.
//!
//! **Fields.** A note's `lines` counts its observation lines. `valid_lines` counts the
//! lines valid on the `as_of` day: `valid_from` on or before it, and `valid_to` absent
//! or after it, as `search` reads `as_of`. Without `as_of` it counts the lines valid
//! today, where a line with no date counts as valid. `prov` and `kinds` count the lines
//! shown (every line, or the lines valid on the `as_of` day): `kinds.human` the lines of
//! human authors, `kinds.ai` those of AI authors, also when acting for a person
//! (`mixed`); a line whose author is unknown counts in neither. `drifted` counts the
//! note's anchors whose drift is not `none`, and `superseded` its lines that a readable
//! `[supersedes]` pointer names; both are current, whatever `as_of` says. A relation
//! edge is any note-to-note pointer except `src` (a citation), `supersedes` and
//! `endorses` (which the inspector loads from `links`). With `as_of`, a citation or
//! anchor edge is kept when the observation line that carries it is valid on that day,
//! and a relation edge when both notes have a line valid on that day. `ticks` are the
//! distinct `valid_from` and `valid_to` dates of the lines in scope, oldest first.
//!
//! **Pages.** Notes are in path order, at most [`PAGE_NOTES`] to a page, and fewer when
//! the answer would pass [`super::READ_ANSWER_LIMIT`] bytes. Sources come with the first
//! page, and so does `folder_index`: every top folder of the whole vault (whatever
//! `folder` says) with its count of derived notes, `""` for the vault's top, in path
//! order, so a client that holds only part of a vault can still name all its folders.
//! It is small beside a page's notes and edges; like them, it is shortened only in an
//! answer marked `cut: true`.
//! The cursor is the tools' ([`crate::mcp::cursor`]): it belongs to one `vault`,
//! `folder` and `as_of`, and expires (`cursor_expired`) when a note of a readable vault
//! changed in the index or a sync moved a repository's indexed head
//! ([`super::index_heads`]). A single note too large for a page is sent with its edges
//! cut, then its title, the sources and the ticks as needed, and `cut: true`.
//!
//! `cites` is true when a `src:` citation of the note resolves (to a note of its own
//! vault, contract row 39), as its citation edges do. `categories` read `[superseded]` as
//! `supersedes`, as `read` does.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use rusqlite::Connection;
use serde_json::{Map, Value, json};

use super::READ_ANSWER_LIMIT;
use crate::access::VaultId;
use crate::error::{Error, Result};
use crate::mcp::Ctx;
use crate::mcp::cursor::{CursorScope, Position};
use crate::util::{NoteDate, WhenDate, today_local};

/// The most notes on one page of a vault.
pub const PAGE_NOTES: usize = 200;

/// What [`super::fit`] never shortens in an answer: the page of notes and what names a
/// note, a vault, an edge's ends or the next page.
const KEEP: [&str; 12] = [
    "vaults", "folders", "notes", "id", "path", "vault", "note", "kind", "repo", "cursor", "input",
    "date",
];

/// The query of `GET /api/graph`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct GraphQuery {
    pub as_of: Option<String>,
    pub vault: Option<String>,
    pub folder: Option<String>,
    pub cursor: Option<String>,
}

impl GraphQuery {
    /// The parameters it takes, as `GET` sends them.
    pub const PARAMETERS: [&'static str; 4] = ["as_of", "vault", "folder", "cursor"];

    /// The query from its parameters, already split ([`super::query_args`]).
    pub fn from_args(args: &BTreeMap<String, String>) -> GraphQuery {
        GraphQuery {
            as_of: args.get("as_of").cloned(),
            vault: args.get("vault").cloned(),
            folder: args.get("folder").cloned(),
            cursor: args.get("cursor").cloned(),
        }
    }
}

/// `GET /api/graph?<query>` for the session's caller.
pub(super) fn route(ctx: &mut Ctx, query: Option<&str>) -> Result<Value> {
    let args = super::query_args(query, &GraphQuery::PARAMETERS)?;
    answer(ctx, &GraphQuery::from_args(&args))
}

/// The answer to `query` for the session's caller.
pub fn answer(ctx: &mut Ctx, query: &GraphQuery) -> Result<Value> {
    let day = as_of_day(query.as_of.as_deref())?;
    if query.folder.is_some() && query.vault.is_none() {
        return Err(Error::invalid(
            "folder",
            "names a folder of one vault: give vault as well",
        ));
    }
    if query.cursor.is_some() && query.vault.is_none() {
        return Err(Error::invalid(
            "cursor",
            "only a vault's note list is paged: give the vault the cursor came with",
        ));
    }
    let readable: Vec<String> = ctx.vaults().iter().map(ToString::to_string).collect();
    let vault = match &query.vault {
        None => None,
        Some(text) => {
            // An id that is not one, and one outside reach, read alike: the answer never
            // says whether a vault the caller cannot read exists.
            let known = VaultId::parse(text)
                .ok()
                .map(|id| id.to_string())
                .filter(|id| readable.contains(id));
            match known {
                Some(id) => Some(id),
                None => {
                    return Err(Error::not_found(format!(
                        "no vault {text:?} that you can read; GET /api/session lists yours"
                    )));
                }
            }
        }
    };
    let folder = query.folder.as_deref().map(folder_prefix).transpose()?;
    let resolved = day
        .as_ref()
        .zip(query.as_of.as_ref())
        .map(|(day, input)| json!({ "input": input, "date": day.first_day() }));
    let catalog = ctx.views.catalog(&ctx.root)?;
    let mut answer = match vault {
        None => overview(catalog, &readable, day.as_ref())?,
        Some(vault) => {
            let scope = cursor_scope(catalog, query, &readable)?;
            let start = match &query.cursor {
                Some(text) => usize::try_from(scope.decode(text)?.offset).unwrap_or(usize::MAX),
                None => 0,
            };
            let page = Page {
                start,
                scope: &scope,
                resolved: resolved.clone(),
            };
            one_vault(
                catalog,
                &readable,
                &vault,
                folder.as_deref(),
                day.as_ref(),
                &page,
            )?
        }
    };
    if let Some(resolved) = resolved {
        answer["resolved"] = resolved;
    }
    // The overview is never paged; a vault page was measured with `resolved` in it, so
    // this only ever shortens the overview.
    super::fit(&mut answer, &KEEP)?;
    Ok(answer)
}

/// The day an `as_of` names: a date, or the UTC day of an RFC 3339 time. A ref or a
/// commit names code, not a day of notes, and is `invalid_argument` here.
fn as_of_day(input: Option<&str>) -> Result<Option<NoteDate>> {
    let Some(input) = input else {
        return Ok(None);
    };
    match WhenDate::parse(input.trim()) {
        Some(WhenDate::Date(day)) => Ok(Some(day)),
        Some(WhenDate::Time(unix)) => Ok(Some(NoteDate::from_unix(unix))),
        None => Err(Error::invalid(
            "as_of",
            format!(
                "{input:?} is not a date: the atlas takes YYYY-MM-DD or an RFC 3339 time; \
                 a ref or a commit names code, not a day of notes"
            ),
        )),
    }
}

/// A folder as the prefix its notes' paths start with: `decisions/` for `decisions`,
/// `decisions/2026/` for `/decisions/2026/`.
fn folder_prefix(folder: &str) -> Result<String> {
    let trimmed = folder.trim_matches('/');
    let bad = trimmed.is_empty()
        || trimmed
            .split('/')
            .any(|part| part.is_empty() || part == "." || part == "..");
    if bad {
        return Err(Error::invalid(
            "folder",
            format!("{folder:?} is not a folder path: segments separated by '/', no '.' or '..'"),
        ));
    }
    Ok(format!("{trimmed}/"))
}

/// The top-level folder of a note path, `""` for a note at the top of its vault.
fn top_folder(path: &str) -> &str {
    match path.split_once('/') {
        Some((top, _)) => top,
        None => "",
    }
}

/// True when a line with this validity is valid on `day` (`YYYY-MM-DD`). With
/// `undated_holds`, a line with no `valid_from` counts as valid (today's count);
/// otherwise it does not (`as_of`, as `search` reads it).
fn valid_on(from: Option<&str>, to: Option<&str>, day: &str, undated_holds: bool) -> bool {
    let started = match from {
        Some(from) => from <= day,
        None => undated_holds,
    };
    started && to.is_none_or(|to| day < to)
}

/// One observation line, as the atlas counts it.
struct Line {
    note: i64,
    line: i64,
    category: String,
    provenance: Option<String>,
    kind: Option<String>,
    valid_from: Option<String>,
    valid_to: Option<String>,
}

impl Line {
    fn valid_on(&self, day: &str, undated_holds: bool) -> bool {
        valid_on(
            self.valid_from.as_deref(),
            self.valid_to.as_deref(),
            day,
            undated_holds,
        )
    }
}

/// The observation lines of the notes of `vaults`, by note.
fn lines_of(catalog: &Connection, vaults: &[&str]) -> Result<HashMap<i64, Vec<Line>>> {
    let mut stmt = catalog.prepare(
        "SELECT n.vault, o.note_id, o.line, o.category, o.provenance, a.kind,
                o.valid_from, o.valid_to
         FROM obs o JOIN note n ON n.id = o.note_id
         LEFT JOIN author a ON a.vault = n.vault AND a.id = o.author_id
         ORDER BY o.note_id, o.line",
    )?;
    let mut rows = stmt.query([])?;
    let mut out: HashMap<i64, Vec<Line>> = HashMap::new();
    while let Some(row) = rows.next()? {
        let vault: String = row.get(0)?;
        if !vaults.contains(&vault.as_str()) {
            continue;
        }
        let line = Line {
            note: row.get(1)?,
            line: row.get(2)?,
            category: row.get(3)?,
            provenance: row.get(4)?,
            kind: row.get(5)?,
            valid_from: row.get(6)?,
            valid_to: row.get(7)?,
        };
        out.entry(line.note).or_default().push(line);
    }
    Ok(out)
}

/// The distinct `valid_from` and `valid_to` dates of `lines`, oldest first.
fn ticks<'a>(lines: impl Iterator<Item = &'a Line>) -> Vec<String> {
    let mut out = BTreeSet::new();
    for line in lines {
        out.extend(line.valid_from.iter().cloned());
        out.extend(line.valid_to.iter().cloned());
    }
    out.into_iter().collect()
}

/// The repository ids the anchors of notes in `vaults` name, sorted.
fn reefs(catalog: &Connection, vaults: &[&str]) -> Result<Vec<Value>> {
    let mut stmt = catalog
        .prepare("SELECT DISTINCT n.vault, l.repo FROM link l JOIN note n ON n.id = l.note_id")?;
    let mut rows = stmt.query([])?;
    let mut repos = BTreeSet::new();
    while let Some(row) = rows.next()? {
        let vault: String = row.get(0)?;
        if vaults.contains(&vault.as_str()) {
            repos.insert(row.get::<_, String>(1)?);
        }
    }
    Ok(repos
        .into_iter()
        .map(|repo| json!({ "repo": repo }))
        .collect())
}

/// Without `vault`: each readable vault with its count of derived notes.
fn overview(catalog: &Connection, readable: &[String], day: Option<&NoteDate>) -> Result<Value> {
    let mut counts: HashMap<String, u64> = HashMap::new();
    let mut stmt = catalog
        .prepare("SELECT vault, COUNT(*) FROM note WHERE layer = 'derived' GROUP BY vault")?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        counts.insert(row.get(0)?, row.get::<_, i64>(1)?.unsigned_abs());
    }
    let vaults: Vec<&str> = readable.iter().map(String::as_str).collect();
    let lines = lines_of(catalog, &vaults)?;
    let shown = lines.values().flatten().filter(|line| match day {
        Some(day) => line.valid_on(&day.first_day(), false),
        None => true,
    });
    Ok(json!({
        "vaults": readable
            .iter()
            .map(|id| json!({ "id": id, "notes": counts.get(id).copied().unwrap_or(0) }))
            .collect::<Vec<_>>(),
        "reefs": reefs(catalog, &vaults)?,
        "edges": [],
        "ticks": ticks(shown),
        "more": false,
    }))
}

/// A `note` row.
struct NoteRow {
    id: i64,
    path: String,
    title: String,
}

/// A note-to-note pointer or an anchor of a note of the vault.
struct EdgeRow {
    note: i64,
    line: i64,
    kind: &'static str,
    name: Option<String>,
    to: Value,
    /// The note a relation points at, for the `as_of` rule.
    to_note: Option<i64>,
}

/// One vault, one page of its notes.
fn one_vault(
    catalog: &Connection,
    readable: &[String],
    vault: &str,
    folder: Option<&str>,
    day: Option<&NoteDate>,
    page: &Page<'_>,
) -> Result<Value> {
    let (start, scope) = (page.start, page.scope);
    let mut notes = Vec::new();
    let mut sources = Vec::new();
    let mut paths: HashMap<i64, (String, String)> = HashMap::new();
    // Every top folder of the vault with its count of derived notes, before `folder`.
    let mut folder_index: BTreeMap<String, u64> = BTreeMap::new();
    {
        let mut stmt = catalog
            .prepare("SELECT id, vault, path, title, layer FROM note ORDER BY vault, path")?;
        let mut rows = stmt.query([])?;
        while let Some(row) = rows.next()? {
            let note_vault: String = row.get(1)?;
            if !readable.contains(&note_vault) {
                continue;
            }
            let id: i64 = row.get(0)?;
            let path: String = row.get(2)?;
            paths.insert(id, (note_vault.clone(), path.clone()));
            if note_vault != vault {
                continue;
            }
            let title: String = row.get(3)?;
            let layer: String = row.get(4)?;
            if layer == "source" {
                sources.push(json!({ "path": path, "title": title }));
                continue;
            }
            *folder_index
                .entry(top_folder(&path).to_string())
                .or_default() += 1;
            if folder.is_none_or(|prefix| path.starts_with(prefix)) {
                notes.push(NoteRow { id, path, title });
            }
        }
    }
    if start > notes.len() {
        return Err(Error::invalid("cursor", "is past the end of the note list"));
    }
    let today = today_local().first_day();
    let day_text = day.map(NoteDate::first_day);
    let readable_refs: Vec<&str> = readable.iter().map(String::as_str).collect();
    // Lines of every readable vault: a relation's far end may be in another.
    let lines = lines_of(catalog, &readable_refs)?;
    let has_valid_line = |note: i64, day: &str| {
        lines
            .get(&note)
            .is_some_and(|lines| lines.iter().any(|line| line.valid_on(day, false)))
    };
    let line_valid: HashMap<(i64, i64), bool> = match &day_text {
        Some(day) => lines
            .values()
            .flatten()
            .map(|line| ((line.note, line.line), line.valid_on(day, false)))
            .collect(),
        None => HashMap::new(),
    };
    let in_vault: HashSet<i64> = notes.iter().map(|n| n.id).collect();

    // Pointers and anchors of the vault's notes.
    let mut cites: HashSet<i64> = HashSet::new();
    let mut anchored: HashSet<i64> = HashSet::new();
    let mut drifted: HashMap<i64, u64> = HashMap::new();
    let mut edges: Vec<EdgeRow> = Vec::new();
    {
        let mut stmt = catalog
            .prepare("SELECT note_id, line, type, to_note FROM rel ORDER BY note_id, line, ord")?;
        let mut rows = stmt.query([])?;
        while let Some(row) = rows.next()? {
            let note: i64 = row.get(0)?;
            if !in_vault.contains(&note) {
                continue;
            }
            let kind: String = row.get(2)?;
            if kind == "supersedes" || kind == "endorses" {
                continue;
            }
            let Some(to_note) = row.get::<_, Option<i64>>(3)? else {
                continue;
            };
            // A far end in a vault the caller cannot read is left out with its vault.
            let Some((to_vault, to_path)) = paths.get(&to_note) else {
                continue;
            };
            let citation = kind == "src";
            if citation {
                cites.insert(note);
            }
            edges.push(EdgeRow {
                note,
                line: row.get(1)?,
                kind: if citation { "citation" } else { "relation" },
                name: (!citation).then_some(kind),
                to: json!({ "vault": to_vault, "note": to_path }),
                to_note: Some(to_note),
            });
        }
        let mut stmt = catalog
            .prepare("SELECT note_id, line, repo, drift FROM link ORDER BY note_id, line, ord")?;
        let mut rows = stmt.query([])?;
        while let Some(row) = rows.next()? {
            let note: i64 = row.get(0)?;
            if !in_vault.contains(&note) {
                continue;
            }
            anchored.insert(note);
            let drift: String = row.get(3)?;
            if drift != "none" {
                *drifted.entry(note).or_default() += 1;
            }
            edges.push(EdgeRow {
                note,
                line: row.get(1)?,
                kind: "anchor",
                name: None,
                to: json!({ "repo": row.get::<_, String>(2)? }),
                to_note: None,
            });
        }
    }
    let superseded = superseded_lines(catalog, &in_vault, &paths)?;

    // With as_of, the edges valid on that day.
    if let Some(day) = &day_text {
        edges.retain(|edge| match edge.kind {
            "relation" => {
                has_valid_line(edge.note, day)
                    && edge.to_note.is_some_and(|to| has_valid_line(to, day))
            }
            // A pointer outside the observation lines (a relations section) is kept.
            _ => line_valid
                .get(&(edge.note, edge.line))
                .copied()
                .unwrap_or(true),
        });
    }

    let note_json = |note: &NoteRow| -> Value {
        let empty = Vec::new();
        let all = lines.get(&note.id).unwrap_or(&empty);
        let valid_lines = match &day_text {
            Some(day) => all.iter().filter(|l| l.valid_on(day, false)).count(),
            None => all.iter().filter(|l| l.valid_on(&today, true)).count(),
        };
        let shown: Vec<&Line> = match &day_text {
            Some(day) => all.iter().filter(|l| l.valid_on(day, false)).collect(),
            None => all.iter().collect(),
        };
        let count = |p: Option<&str>| {
            shown
                .iter()
                .filter(|l| l.provenance.as_deref() == p)
                .count()
        };
        let kind = |k: &[&str]| {
            shown
                .iter()
                .filter(|l| l.kind.as_deref().is_some_and(|kind| k.contains(&kind)))
                .count()
        };
        // `[superseded]` is read as `supersedes`, as `read` answers it (contract row 70).
        let categories: BTreeSet<&str> = shown
            .iter()
            .map(|l| match l.category.as_str() {
                "superseded" => "supersedes",
                other => other,
            })
            .collect();
        json!({
            "vault": vault,
            "path": note.path,
            "title": note.title,
            "lines": all.len(),
            "valid_lines": valid_lines,
            "cites": cites.contains(&note.id),
            "anchored": anchored.contains(&note.id),
            "prov": {
                "stated": count(Some("stated")),
                "inferred": count(Some("inferred")),
                "hunch": count(Some("hunch")),
                "none": count(None),
            },
            "kinds": { "human": kind(&["human"]), "ai": kind(&["ai", "mixed"]) },
            "categories": categories,
            "drifted": drifted.get(&note.id).copied().unwrap_or(0),
            "superseded": superseded.get(&note.id).copied().unwrap_or(0),
        })
    };
    let edge_json = |edge: &EdgeRow, from: &str| -> Value {
        let mut out = json!({
            "kind": edge.kind,
            "from": { "vault": vault, "note": from },
            "to": edge.to,
        });
        if let Some(name) = &edge.name {
            out["name"] = json!(name);
        }
        out
    };
    let vault_lines = notes
        .iter()
        .filter_map(|n| lines.get(&n.id))
        .flatten()
        .filter(|line| {
            day_text
                .as_deref()
                .is_none_or(|day| line.valid_on(day, false))
        });
    let ticks = ticks(vault_lines);
    let reefs = reefs(catalog, &[vault])?;
    let first_page = start == 0;

    // The page: as many notes as fit, at most PAGE_NOTES.
    let mut take = PAGE_NOTES.min(notes.len() - start);
    loop {
        let shown = &notes[start..start + take];
        let on_page: HashMap<i64, &str> = shown.iter().map(|n| (n.id, n.path.as_str())).collect();
        let mut folders: BTreeMap<&str, Vec<Value>> = BTreeMap::new();
        for note in shown {
            folders
                .entry(top_folder(&note.path))
                .or_default()
                .push(note_json(note));
        }
        let mut page_edges: Vec<Value> = Vec::new();
        let mut seen = HashSet::new();
        for edge in &edges {
            let Some(from) = on_page.get(&edge.note) else {
                continue;
            };
            let value = edge_json(edge, from);
            if seen.insert(value.to_string()) {
                page_edges.push(value);
            }
        }
        let end = start + take;
        let more = end < notes.len();
        let mut answer = json!({
            "vaults": [{
                "id": vault,
                "notes": notes.len(),
                "folders": folders
                    .into_iter()
                    .map(|(path, notes)| json!({ "path": path, "notes": notes }))
                    .collect::<Vec<_>>(),
                "sources": if first_page { sources.clone() } else { Vec::new() },
            }],
            "reefs": reefs,
            "edges": page_edges,
            "ticks": ticks,
            "more": more,
        });
        if first_page {
            answer["vaults"][0]["folder_index"] = folder_index
                .iter()
                .map(|(path, notes)| json!({ "path": path, "notes": notes }))
                .collect::<Value>();
        }
        if more {
            answer["cursor"] = json!(scope.encode(&Position::at(end as u64)));
        }
        if let Some(resolved) = &page.resolved {
            answer["resolved"] = resolved.clone();
        }
        let size = answer.to_string().len();
        if size <= READ_ANSWER_LIMIT {
            return Ok(answer);
        }
        if take > 1 {
            take = take.div_ceil(2);
            continue;
        }
        // One note whose edges alone pass the limit: its edges are cut, then anything
        // else too long (a title, the sources, the ticks).
        let mut answer = cut_edges(answer);
        super::fit(&mut answer, &KEEP)?;
        return Ok(answer);
    }
}

/// `answer` with as many of its edges as fit [`READ_ANSWER_LIMIT`], and `cut: true`.
fn cut_edges(mut answer: Value) -> Value {
    answer["cut"] = json!(true);
    let edges = answer["edges"].as_array().cloned().unwrap_or_default();
    let (mut lo, mut hi) = (0, edges.len());
    while lo < hi {
        let mid = (lo + hi).div_ceil(2);
        answer["edges"] = json!(edges[..mid]);
        if answer.to_string().len() <= READ_ANSWER_LIMIT {
            lo = mid;
        } else {
            hi = mid - 1;
        }
    }
    answer["edges"] = json!(edges[..lo]);
    answer
}

/// For each note of the vault, the number of its lines a `[supersedes]` pointer in a
/// readable note names.
fn superseded_lines(
    catalog: &Connection,
    in_vault: &HashSet<i64>,
    readable_notes: &HashMap<i64, (String, String)>,
) -> Result<HashMap<i64, u64>> {
    let mut line_ids: HashMap<i64, HashSet<String>> = HashMap::new();
    {
        let mut stmt = catalog.prepare("SELECT note_id, line_id FROM obs")?;
        let mut rows = stmt.query([])?;
        while let Some(row) = rows.next()? {
            let note: i64 = row.get(0)?;
            if in_vault.contains(&note) {
                line_ids.entry(note).or_default().insert(row.get(1)?);
            }
        }
    }
    let mut named: HashMap<i64, HashSet<String>> = HashMap::new();
    let mut stmt = catalog.prepare(
        "SELECT note_id, to_note, to_line_id FROM rel
         WHERE type = 'supersedes' AND to_note IS NOT NULL AND to_line_id IS NOT NULL",
    )?;
    let mut rows = stmt.query([])?;
    while let Some(row) = rows.next()? {
        let from: i64 = row.get(0)?;
        let to: i64 = row.get(1)?;
        let line_id: String = row.get(2)?;
        if !in_vault.contains(&to) || !readable_notes.contains_key(&from) {
            continue;
        }
        if line_ids.get(&to).is_some_and(|ids| ids.contains(&line_id)) {
            named.entry(to).or_default().insert(line_id);
        }
    }
    Ok(named
        .into_iter()
        .map(|(note, ids)| (note, ids.len() as u64))
        .collect())
}

/// Where a vault page starts, the scope of its cursor, and the `resolved` it carries,
/// which is measured with the page so that a note is dropped before anything is cut.
struct Page<'a> {
    start: usize,
    scope: &'a CursorScope,
    resolved: Option<Value>,
}

/// The scope of a vault page's cursor: the call's `vault`, `folder` and `as_of`, and the
/// heads `links` checks its cursor against ([`super::index_heads`]): every tracked ref's
/// indexed head, each repository's derived head, and the indexed notes of the readable
/// vaults by path and checksum.
fn cursor_scope(
    catalog: &Connection,
    query: &GraphQuery,
    readable: &[String],
) -> Result<CursorScope> {
    let mut args = Map::new();
    for (key, value) in [
        ("vault", &query.vault),
        ("folder", &query.folder),
        ("as_of", &query.as_of),
    ] {
        if let Some(value) = value {
            args.insert(key.to_string(), json!(value));
        }
    }
    let heads = super::index_heads(catalog, readable)?;
    Ok(CursorScope::new("graph", &args, &heads))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn as_of_is_a_day_or_refused() {
        assert_eq!(as_of_day(None).unwrap(), None);
        assert_eq!(
            as_of_day(Some("2026-03-01")).unwrap().unwrap().first_day(),
            "2026-03-01"
        );
        assert_eq!(
            as_of_day(Some("2026-03-01T23:30:00-02:00"))
                .unwrap()
                .unwrap()
                .first_day(),
            "2026-03-02"
        );
        for not_a_day in ["main", "HEAD", "3c9d0e1f2a", "2026", "2026-03"] {
            let error = as_of_day(Some(not_a_day)).unwrap_err();
            assert_eq!(error.code(), "invalid_argument", "{not_a_day}");
        }
    }

    #[test]
    fn a_folder_is_a_clean_path_prefix() {
        assert_eq!(folder_prefix("decisions").unwrap(), "decisions/");
        assert_eq!(folder_prefix("/a/b/").unwrap(), "a/b/");
        for bad in ["", "/", "a//b", "../x", "a/./b"] {
            assert!(folder_prefix(bad).is_err(), "{bad:?}");
        }
        assert_eq!(top_folder("a/b/c.md"), "a");
        assert_eq!(top_folder("c.md"), "");
    }

    #[test]
    fn a_line_is_valid_inside_its_range() {
        assert!(valid_on(Some("2026-01-01"), None, "2026-01-01", false));
        assert!(!valid_on(Some("2026-01-02"), None, "2026-01-01", false));
        assert!(valid_on(
            Some("2026-01-01"),
            Some("2026-02-01"),
            "2026-01-31",
            false
        ));
        assert!(!valid_on(
            Some("2026-01-01"),
            Some("2026-02-01"),
            "2026-02-01",
            false
        ));
        assert!(!valid_on(None, None, "2026-01-01", false));
        assert!(valid_on(None, None, "2026-01-01", true));
        assert!(!valid_on(None, Some("2025-01-01"), "2026-01-01", true));
    }

    #[test]
    fn cut_edges_keeps_what_fits() {
        let edge = json!({ "kind": "anchor", "from": { "vault": "org", "note": "a.md" },
                           "to": { "repo": "x".repeat(1000) } });
        let answer = json!({ "edges": vec![edge; 400], "more": false });
        let cut = cut_edges(answer);
        assert_eq!(cut["cut"], json!(true));
        let kept = cut["edges"].as_array().unwrap().len();
        assert!(kept > 0 && kept < 400, "{kept}");
        assert!(cut.to_string().len() <= READ_ANSWER_LIMIT);
    }
}
