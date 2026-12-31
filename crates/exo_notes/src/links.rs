//! The edges of the vault tables: kinds `anchor`, `relation` and `evidence`, at a
//! note, a line or a piece of code. The reference's `note_links`, `code_links`,
//! `links_walk_impl`, `link_groups_impl` and `line_texts_impl`.
//!
//! An edge that would end at a note of a vault the caller cannot read is left out, so
//! that the vault does not show.

use std::collections::{BTreeMap, BTreeSet};

use exo_vault::text::split_lines;
use exo_vault::{Fragment, Oid, parse_anchor};

use crate::citing::at_or_below;
use crate::error::{Error, Result};
use crate::gate::{Gate, NoteLoc, VNote};
use crate::lines::{anchor_at, line_by};
use crate::names::named;
use crate::out::{AnchorAt, CodeLoc, Group, Link, LinkEnd, LinkKind};
use crate::rows::{LinkRow, ReadKind, ReadRow};
use crate::strings::NONE;

/// The subject of a `links` call that the vault tables can answer.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum LinkSubject {
    /// A note by path or title, optionally one observation line of it; in `vault`
    /// when it is given, else in the one vault that holds a note of that name.
    Note {
        vault: Option<String>,
        note: String,
        line_id: Option<String>,
    },
    /// Code: a repository, optionally a path and a symbol in it.
    Code {
        repo: String,
        path: Option<String>,
        symbol: Option<String>,
    },
}

/// The location an anchor names, as one end of a link. An anchor whose commit is not
/// known in full has no location, only its repository.
fn anchor_end(
    repo: &str,
    path: &str,
    fragment: Option<&Fragment>,
    commit: Option<String>,
) -> LinkEnd {
    let commit = match commit {
        Some(commit) => commit,
        None => return LinkEnd::Repo(repo.to_string()),
    };
    if path.is_empty() {
        return LinkEnd::Commit {
            repo: repo.to_string(),
            commit,
        };
    }
    let (lines, symbol) = match fragment {
        Some(Fragment::Lines(first, last)) => (Some([*first, *last]), None),
        Some(Fragment::Symbol(name)) => (None, Some(name.clone())),
        None => (None, None),
    };
    LinkEnd::Code(CodeLoc {
        repo: repo.to_string(),
        path: path.to_string(),
        commit,
        lines,
        symbol,
    })
}

/// The commit of a `link` row in full, when the digits written are a whole id. The
/// reference stores the digits padded with a zero to whole bytes and takes 20 or 32
/// bytes for an id, so 39 and 63 digits count too.
fn full_commit(written: &str) -> Option<String> {
    let mut hex = written.to_string();
    if hex.len() % 2 == 1 {
        hex.push('0');
    }
    if hex.len() == 40 || hex.len() == 64 {
        Some(hex)
    } else {
        None
    }
}

type EndKey = (String, String, String, u32);

/// `(repository, vault, path, line)` of one end, for ordering.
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

fn json_string(out: &mut String, s: &str) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            _ => {
                if (c as u32) < 0x20 {
                    out.push_str(&format!("\\u{:04x}", c as u32));
                } else {
                    out.push(c);
                }
            }
        }
    }
    out.push('"');
}

fn json_lines(out: &mut String, lines: Option<[u32; 2]>) {
    if let Some(l) = lines {
        out.push_str(&format!(",\"lines\":[{},{}]", l[0], l[1]));
    }
}

/// One end as the reference's JSON spells it: the last part of the order of links,
/// which makes it total.
fn end_json(end: &LinkEnd) -> String {
    let mut out = String::new();
    match end {
        LinkEnd::Repo(repo) => {
            out.push_str("{\"repo\":");
            json_string(&mut out, repo);
        }
        LinkEnd::Commit { repo, commit } => {
            out.push_str("{\"repo\":");
            json_string(&mut out, repo);
            out.push_str(",\"commit\":");
            json_string(&mut out, commit);
        }
        LinkEnd::Code(c) => {
            out.push_str("{\"repo\":");
            json_string(&mut out, &c.repo);
            out.push_str(",\"path\":");
            json_string(&mut out, &c.path);
            out.push_str(",\"commit\":");
            json_string(&mut out, &c.commit);
            json_lines(&mut out, c.lines);
            if let Some(symbol) = &c.symbol {
                out.push_str(",\"symbol\":");
                json_string(&mut out, symbol);
            }
        }
        LinkEnd::Note(n) => {
            out.push_str("{\"vault\":");
            json_string(&mut out, n.vault());
            out.push_str(",\"note\":");
            json_string(&mut out, n.note());
            out.push_str(",\"checksum\":");
            json_string(&mut out, n.checksum());
            json_lines(&mut out, n.lines());
            if let Some(id) = n.line_id() {
                out.push_str(",\"line_id\":");
                json_string(&mut out, id);
            }
        }
    }
    out.push('}');
    out
}

type LinkKey = (u32, EndKey, &'static str, EndKey, String, String);

/// Contract 3.2: depth, then repository, path and line ascending. The rest of the key
/// makes the order total.
fn link_key(link: &Link) -> LinkKey {
    (
        link.depth,
        note_key(&link.from),
        link.kind.as_str(),
        end_key(&link.to),
        match &link.name {
            Some(name) => name.clone(),
            None => String::new(),
        },
        match &link.anchor {
            Some(a) => a.anchor.clone(),
            None => end_json(&link.to),
        },
    )
}

fn sort_links(links: Vec<Link>) -> Vec<Link> {
    let mut keyed: Vec<(LinkKey, Link)> = Vec::with_capacity(links.len());
    for link in links {
        keyed.push((link_key(&link), link));
    }
    keyed.sort_by(|a, b| a.0.cmp(&b.0));
    let mut out: Vec<Link> = Vec::with_capacity(keyed.len());
    for (_, link) in keyed {
        if out.last() != Some(&link) {
            out.push(link);
        }
    }
    out
}

/// A line of a note as one end of a link, as the index has it.
fn indexed_line(gate: &Gate<'_>, note: &VNote<'_>, line: u32) -> NoteLoc {
    match note.obs_at(line) {
        Some(obs) => note.line_loc(line, Some(gate.str(obs.line_id))),
        None => note.line_loc(line, None),
    }
}

/// The text of a line of a note.
fn line_text(note: &VNote<'_>, line: u32) -> Option<String> {
    let bytes = note.bytes()?;
    let text = String::from_utf8_lossy(bytes);
    let lines = split_lines(&text);
    let index = (line as usize).checked_sub(1)?;
    match lines.get(index) {
        Some(l) => Some(l.to_string()),
        None => None,
    }
}

fn link(
    gate: &Gate<'_>,
    kind: LinkKind,
    from_note: &VNote<'_>,
    line: u32,
    to: LinkEnd,
    name: Option<String>,
    anchor: Option<&LinkRow>,
    detailed: bool,
) -> Link {
    Link {
        kind,
        from: indexed_line(gate, from_note, line),
        to,
        depth: 1,
        name,
        anchor: match anchor {
            Some(row) => Some(anchor_at(gate, row)),
            None => None,
        },
        by: match from_note.obs_at(line) {
            Some(obs) => line_by(gate, from_note, obs),
            None => None,
        },
        text: if detailed {
            line_text(from_note, line)
        } else {
            None
        },
    }
}

fn anchor_link(gate: &Gate<'_>, note: &VNote<'_>, row: &LinkRow, detailed: bool) -> Link {
    let fragment = match gate.opt(row.fragment) {
        Some(text) => Some(Fragment::from_text(text)),
        None => None,
    };
    let to = anchor_end(
        gate.str(row.repo),
        gate.str(row.path),
        fragment.as_ref(),
        full_commit(gate.str(row.commit)),
    );
    link(
        gate,
        LinkKind::Anchor,
        note,
        row.line,
        to,
        None,
        Some(row),
        detailed,
    )
}

/// The anchor of an anchor edge whose commit is not written in full: an abbreviation,
/// which only the repository can spell out. The reference stores the full id of such
/// a commit when its mirror has it, and the edge then ends at that commit; a caller
/// that has the repository resolves the abbreviation and calls [`pin_anchor`].
pub fn abbreviated_anchor(link: &Link) -> Option<&AnchorAt> {
    if link.kind != LinkKind::Anchor {
        return None;
    }
    let anchor = match &link.anchor {
        Some(anchor) => anchor,
        None => return None,
    };
    if anchor.commit.len() == 40 || anchor.commit.len() == 64 {
        return None;
    }
    Some(anchor)
}

/// Ends an anchor edge at `commit`, the full id of the commit its anchor abbreviates:
/// the code location, or the whole commit, at that id. Any other link is left alone.
pub fn pin_anchor(link: &mut Link, commit: &str) {
    if link.kind != LinkKind::Anchor {
        return;
    }
    let to = match &link.anchor {
        Some(anchor) => {
            let fragment = match &anchor.fragment {
                Some(text) => Some(Fragment::from_text(text)),
                None => None,
            };
            anchor_end(
                &anchor.repo,
                &anchor.path,
                fragment.as_ref(),
                Some(commit.to_string()),
            )
        }
        None => return,
    };
    link.to = to;
}

/// The end a read-set entry names. A note in a vault the caller cannot read is no end
/// at all: the edge is left out, so that the vault does not show.
fn evidence_end(gate: &Gate<'_>, read: &ReadRow) -> Option<LinkEnd> {
    match ReadKind::from_code(read.kind) {
        Some(ReadKind::Note) => match gate.served(read) {
            Some(loc) => Some(LinkEnd::Note(loc)),
            None => None,
        },
        Some(ReadKind::Code) | Some(ReadKind::Commit) => {
            let repo_ids = gate.repo_ids();
            let anchor = parse_anchor(gate.str(read.target), &repo_ids)?;
            let commit = match Oid::from_hex(&anchor.commit) {
                Some(_) => Some(anchor.commit.clone()),
                None => None,
            };
            Some(anchor_end(
                &anchor.repo,
                &anchor.path,
                anchor.fragment.as_ref(),
                commit,
            ))
        }
        _ => None,
    }
}

/// A note, or one of its lines, as the far end of a relation.
fn pointed_at(gate: &Gate<'_>, note: &VNote<'_>, line_id: Option<&str>) -> NoteLoc {
    let mut line: Option<u32> = None;
    if let Some(id) = line_id {
        for obs in note.obs() {
            if gate.str(obs.line_id) == id {
                line = Some(obs.line);
                break;
            }
        }
    }
    note.loc_with(
        match line {
            Some(l) => Some([l, l]),
            None => None,
        },
        line_id,
    )
}

fn links_of_note(
    gate: &Gate<'_>,
    note: &VNote<'_>,
    line_id: Option<&str>,
    outgoing: bool,
    incoming: bool,
    detailed: bool,
) -> Result<Vec<Link>> {
    // The lines a line id names; `None` means every line of the note.
    let only: Option<BTreeSet<u32>> = match line_id {
        None => None,
        Some(id) => {
            let mut lines = BTreeSet::new();
            for obs in note.obs() {
                if gate.str(obs.line_id) == id {
                    lines.insert(obs.line);
                }
            }
            if lines.is_empty() {
                return Err(Error::NotFound(format!(
                    "note {:?} has no observation line with id {id}",
                    note.path()
                )));
            }
            Some(lines)
        }
    };
    let wanted = |line: u32| match &only {
        Some(set) => set.contains(&line),
        None => true,
    };
    let mut links = Vec::new();

    if outgoing {
        for row in note.links() {
            if wanted(row.line) {
                links.push(anchor_link(gate, note, row, detailed));
            }
        }
        for rel in note.rels() {
            if rel.to_note == NONE || !wanted(rel.line) {
                continue;
            }
            let target = match note.target(rel) {
                Some(target) => target,
                None => continue,
            };
            let to_line_id = gate.opt(rel.to_line_id);
            let to = pointed_at(gate, &target, to_line_id);
            if to_line_id.is_some() && to.lines().is_none() {
                // A pointer at a line the note no longer holds does not resolve.
                continue;
            }
            links.push(link(
                gate,
                LinkKind::Relation,
                note,
                rel.line,
                LinkEnd::Note(to),
                Some(gate.str(rel.type_).to_string()),
                None,
                detailed,
            ));
        }
        for obs in note.obs() {
            if !wanted(obs.line) {
                continue;
            }
            let write = match note.write(obs) {
                Some(write) => write,
                None => continue,
            };
            for read in write.reads() {
                if let Some(to) = evidence_end(gate, read) {
                    links.push(link(
                        gate,
                        LinkKind::Evidence,
                        note,
                        obs.line,
                        to,
                        None,
                        None,
                        detailed,
                    ));
                }
            }
        }
    }

    if incoming {
        for (from, rel) in note.incoming() {
            let to_line_id = gate.opt(rel.to_line_id);
            if line_id.is_some() && to_line_id != line_id {
                continue;
            }
            let to = pointed_at(gate, note, to_line_id);
            if to_line_id.is_some() && to.lines().is_none() {
                continue;
            }
            links.push(link(
                gate,
                LinkKind::Relation,
                &from,
                rel.line,
                LinkEnd::Note(to),
                Some(gate.str(rel.type_).to_string()),
                None,
                detailed,
            ));
        }
        // Lines whose author was served this note before writing them. That is about
        // the note as a whole, so it is left out when one line is asked for.
        if line_id.is_none() {
            for (from, obs, read) in note.served_to() {
                if let Some(to) = evidence_end(gate, read) {
                    links.push(link(
                        gate,
                        LinkKind::Evidence,
                        &from,
                        obs.line,
                        to,
                        None,
                        None,
                        detailed,
                    ));
                }
            }
        }
    }
    Ok(sort_links(links))
}

fn code_links(
    gate: &Gate<'_>,
    repo: &str,
    path: Option<&str>,
    symbol: Option<&str>,
    incoming: bool,
    detailed: bool,
) -> Vec<Link> {
    // Nothing in the vault tables points from code to a note.
    if !incoming {
        return Vec::new();
    }
    let cites = |anchored: &str, fragment: Option<&Fragment>| {
        let path_ok = match path {
            Some(p) => at_or_below(anchored, p),
            None => true,
        };
        let symbol_ok = match symbol {
            Some(s) => match fragment {
                Some(Fragment::Symbol(name)) => name == s,
                _ => false,
            },
            None => true,
        };
        path_ok && symbol_ok
    };
    let mut links = Vec::new();
    for (note, row) in gate.links_into(repo) {
        let fragment = match gate.opt(row.fragment) {
            Some(text) => Some(Fragment::from_text(text)),
            None => None,
        };
        if cites(gate.str(row.path), fragment.as_ref()) {
            links.push(anchor_link(gate, &note, row, detailed));
        }
    }
    // Lines whose author was served this code before writing them.
    let repo_ids = gate.repo_ids();
    for (note, obs, read) in gate.code_reads(repo) {
        let anchor = match parse_anchor(gate.str(read.target), &repo_ids) {
            Some(anchor) => anchor,
            None => continue,
        };
        if anchor.repo != repo || !cites(&anchor.path, anchor.fragment.as_ref()) {
            continue;
        }
        if let Some(to) = evidence_end(gate, read) {
            links.push(link(
                gate,
                LinkKind::Evidence,
                &note,
                obs.line,
                to,
                None,
                None,
                detailed,
            ));
        }
    }
    sort_links(links)
}

/// Edges of kind `anchor`, `relation` and `evidence` at one subject, one hop, in
/// contract order. `outgoing` and `incoming` choose directions.
pub fn links(
    gate: &Gate<'_>,
    subject: &LinkSubject,
    outgoing: bool,
    incoming: bool,
    detailed: bool,
) -> Result<Vec<Link>> {
    match subject {
        LinkSubject::Note {
            vault,
            note,
            line_id,
        } => {
            let note = named(gate, vault.as_deref(), note)?;
            links_of_note(
                gate,
                &note,
                line_id.as_deref(),
                outgoing,
                incoming,
                detailed,
            )
        }
        LinkSubject::Code { repo, path, symbol } => Ok(code_links(
            gate,
            repo,
            path.as_deref(),
            symbol.as_deref(),
            incoming,
            detailed,
        )),
    }
}

/// The notes at the ends of a link, as (vault, path).
fn notes_of(link: &Link) -> Vec<(String, String)> {
    let mut out = vec![(link.from.vault().to_string(), link.from.note().to_string())];
    if let LinkEnd::Note(n) = &link.to {
        out.push((n.vault().to_string(), n.note().to_string()));
    }
    out
}

fn identity(link: &Link) -> LinkKey {
    let mut key = link_key(link);
    key.0 = 0;
    key
}

/// The deepest walk [`links_walk`] makes.
pub const MAX_DEPTH: u32 = 5;

/// [`links`] followed for up to `depth` hops (1 to [`MAX_DEPTH`]), breadth first: the
/// links of the subject at depth 1, then the links of every note at their far ends at
/// depth 2, and so on. Each link is reported once, at the depth it was first reached,
/// and a note is expanded once. `kinds` keeps only links of those kinds, and only they
/// are followed; empty means every kind.
pub fn links_walk(
    gate: &Gate<'_>,
    subject: &LinkSubject,
    outgoing: bool,
    incoming: bool,
    kinds: &[LinkKind],
    depth: u32,
    detailed: bool,
) -> Result<Vec<Link>> {
    let keep = |link: &Link| kinds.is_empty() || kinds.contains(&link.kind);
    let mut all: Vec<Link> = Vec::new();
    for link in links(gate, subject, outgoing, incoming, detailed)? {
        if keep(&link) {
            all.push(link);
        }
    }
    let mut seen: BTreeSet<(String, String)> = BTreeSet::new();
    if let LinkSubject::Note { vault, note, .. } = subject {
        let start = named(gate, vault.as_deref(), note)?;
        seen.insert((start.vault_name().to_string(), start.path().to_string()));
    }
    let mut reported: BTreeSet<LinkKey> = BTreeSet::new();
    let mut frontier: BTreeSet<(String, String)> = BTreeSet::new();
    for link in &all {
        reported.insert(identity(link));
        for n in notes_of(link) {
            if !seen.contains(&n) {
                frontier.insert(n);
            }
        }
    }
    let depth = if depth < 1 {
        1
    } else if depth > MAX_DEPTH {
        MAX_DEPTH
    } else {
        depth
    };
    for level in 2..=depth {
        if frontier.is_empty() {
            break;
        }
        for n in &frontier {
            seen.insert(n.clone());
        }
        let mut next: BTreeSet<(String, String)> = BTreeSet::new();
        for (vault, path) in &frontier {
            // A note that is an end of a link but not in the index, such as one a
            // read-set names and that was since deleted, has no links of its own.
            let note = match gate.vault(vault) {
                Some(v) => match v.note_at(path) {
                    Some(note) => note,
                    None => continue,
                },
                None => continue,
            };
            let hop = links_of_note(gate, &note, None, outgoing, incoming, detailed)?;
            for mut link in hop {
                if !keep(&link) {
                    continue;
                }
                let id = identity(&link);
                if reported.contains(&id) {
                    continue;
                }
                reported.insert(id);
                link.depth = level;
                for n in notes_of(&link) {
                    if !seen.contains(&n) {
                        next.insert(n);
                    }
                }
                all.push(link);
            }
        }
        frontier = next;
    }
    Ok(sort_links(all))
}

/// Groups from their counts, in contract order: count descending, then key.
pub(crate) fn groups_from(counts: BTreeMap<String, u64>) -> Vec<Group> {
    let mut groups: Vec<Group> = Vec::with_capacity(counts.len());
    for (key, count) in counts {
        groups.push(Group { key, count });
    }
    groups.sort_by(|a, b| (b.count, &a.key).cmp(&(a.count, &b.key)));
    groups
}

/// Counts links per group: `"kind"`, `"repo"` (the repository of the code end),
/// `"tier"` (no vault link has one) or `"author"` (the author of the note line a link
/// starts at, keyed `agent@id`). A link without the attribute is counted under the
/// empty key. `"drift"` needs the repositories: the caller that has them checks each
/// anchor and calls [`link_groups_by_drift`]; asked here it is `not_indexed`.
pub fn link_groups(gate: &Gate<'_>, links: &[Link], group_by: &str) -> Result<Vec<Group>> {
    if group_by == "drift" {
        return Err(Error::NotIndexed(
            "the drift of an anchor is computed from the repository, not from the note index"
                .to_string(),
        ));
    }
    if group_by != "kind" && group_by != "repo" && group_by != "tier" && group_by != "author" {
        return Err(Error::invalid(
            "group_by",
            format!("links are grouped by kind, repo, tier, drift or author, not by {group_by:?}"),
        ));
    }
    let mut counts: BTreeMap<String, u64> = BTreeMap::new();
    for link in links {
        let key = match group_by {
            "kind" => link.kind.as_str().to_string(),
            "repo" => match &link.to {
                LinkEnd::Repo(repo) => repo.clone(),
                LinkEnd::Code(c) => c.repo.clone(),
                LinkEnd::Commit { repo, .. } => repo.clone(),
                LinkEnd::Note(_) => String::new(),
            },
            "tier" => String::new(),
            _ => author_of_line(gate, &link.from),
        };
        match counts.get_mut(&key) {
            Some(n) => *n += 1,
            None => {
                counts.insert(key, 1);
            }
        }
    }
    Ok(groups_from(counts))
}

/// [`link_groups`] by `"drift"`: `states[i]` is the drift of the anchor of
/// `links[i]`, `None` for a link that is no anchor. Keys are the contract's names
/// (`none`, `changed`, `gone`, `unresolved`) and the empty key for the rest.
pub fn link_groups_by_drift(
    links: &[Link],
    states: &[Option<crate::drift::DriftState>],
) -> Vec<Group> {
    crate::drift::groups_by_drift(links, states)
}

fn author_of_line(gate: &Gate<'_>, at: &NoteLoc) -> String {
    let line = match at.lines() {
        Some(l) => l[0],
        None => return String::new(),
    };
    let note = match gate.vault(at.vault()) {
        Some(v) => match v.note_at(at.note()) {
            Some(note) => note,
            None => return String::new(),
        },
        None => return String::new(),
    };
    match note.obs_at(line) {
        Some(obs) => match note.author_by_id(obs) {
            Some(row) => format!(
                "{}@{}",
                crate::out::name_of(gate.str(row.actor)),
                gate.str(row.id)
            ),
            None => String::new(),
        },
        None => String::new(),
    }
}

/// The text of each given line of a note, exactly what [`links`] puts into
/// `Link.text` at `detailed`: `None` for a place that is not a line of a note the
/// caller may read.
pub fn line_texts(gate: &Gate<'_>, lines: &[NoteLoc]) -> Vec<Option<String>> {
    let mut out = Vec::with_capacity(lines.len());
    for loc in lines {
        let text = match (gate.vault(loc.vault()), loc.lines()) {
            (Some(v), Some(l)) => match v.note_at(loc.note()) {
                Some(note) => line_text(&note, l[0]),
                None => None,
            },
            _ => None,
        };
        out.push(text);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn commits_in_full() {
        let full = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";
        assert_eq!(full_commit(full).as_deref(), Some(full));
        assert_eq!(full_commit("4f2a9c0"), None);
        assert_eq!(
            full_commit(&full[..39]).as_deref(),
            Some("4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b00")
        );
    }

    #[test]
    fn json_strings() {
        let mut out = String::new();
        json_string(&mut out, "a\"b\\c\n\u{1}é");
        assert_eq!(out, "\"a\\\"b\\\\c\\n\\u0001é\"");
    }
}
