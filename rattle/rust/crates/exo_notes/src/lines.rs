//! One observation line in full, what replaces it, and lists of lines by what they
//! say about themselves: the reference's `Env::obs_line` and `Env::superseded`, and
//! the line filters of its search.

use std::collections::BTreeMap;

use exo_vault::parse::{REVIEW_CATEGORIES, canonical_category};
use exo_vault::{NoteDate, Provenance};
use exo_write::AuthorKind;

use crate::error::{Error, Result};
use crate::gate::{Gate, NoteLoc, VNote};
use crate::glob::PathGlob;
use crate::out::{
    AnchorAt, AuthorOut, By, ObsLine, PointerOut, PointerType, SourceRef, Validity, name_of,
};
use crate::rows::{
    AuthorRow, LinkRow, ObsRow, identity_trust_of, kind_of, origin_of, provenance_of, trust_of,
};
use crate::strings::NONE;

/// The lines that supersede lines of one note, by the line id of the line replaced.
pub(crate) type Superseders = BTreeMap<String, Vec<NoteLoc>>;

fn owned(s: Option<&str>) -> Option<String> {
    match s {
        Some(s) => Some(s.to_string()),
        None => None,
    }
}

/// An author row as an answer gives it: the chain and the owners split as the
/// reference splits the catalog's columns.
pub(crate) fn author_out(gate: &Gate<'_>, row: &AuthorRow) -> AuthorOut {
    let mut chain = Vec::new();
    for part in gate.str(row.chain).split(" > ") {
        chain.push(part.to_string());
    }
    let mut owners: Vec<(String, String)> = Vec::new();
    for pair in gate.str(row.owners).split("; ") {
        if let Some((agent, owner)) = pair.split_once('=') {
            owners.push((agent.to_string(), owner.to_string()));
        }
    }
    owners.sort();
    // A map in the reference: a later pair for the same agent replaces the earlier.
    let mut unique: Vec<(String, String)> = Vec::with_capacity(owners.len());
    for pair in owners {
        match unique.last_mut() {
            Some(last) => {
                if last.0 == pair.0 {
                    *last = pair;
                } else {
                    unique.push(pair);
                }
            }
            None => unique.push(pair),
        }
    }
    AuthorOut {
        id: gate.str(row.id).to_string(),
        kind: kind_of(row.kind).unwrap_or(AuthorKind::Unknown),
        actor: gate.str(row.actor).to_string(),
        chain,
        owners: unique,
        identity_trust: identity_trust_of(row.identity_trust)
            .unwrap_or(exo_access::IdentityTrust::Local),
        model: owned(gate.opt(row.model)),
        model_trust: trust_of(row.model_trust).unwrap_or(None),
        harness: owned(gate.opt(row.harness)),
        harness_trust: trust_of(row.harness_trust).unwrap_or(None),
        origin: origin_of(row.origin).unwrap_or(exo_write::AuthorOrigin::Implicit),
    }
}

/// Who wrote a line, as the catalog joins it: the author row with the line's author id.
pub(crate) fn line_by(gate: &Gate<'_>, note: &VNote<'_>, obs: &ObsRow) -> Option<By> {
    let row = note.author_by_id(obs)?;
    Some(By {
        actor: gate.str(row.actor).to_string(),
        kind: kind_of(row.kind).unwrap_or(AuthorKind::Unknown),
    })
}

pub(crate) fn anchor_at(gate: &Gate<'_>, link: &LinkRow) -> AnchorAt {
    AnchorAt {
        anchor: gate.str(link.raw).to_string(),
        line: link.line,
        repo: gate.str(link.repo).to_string(),
        repo_known: link.repo_known,
        path: gate.str(link.path).to_string(),
        fragment: owned(gate.opt(link.fragment)),
        commit: gate.str(link.commit).to_string(),
    }
}

/// The lines that supersede lines of a note: each an observation line of a note the
/// caller may read with a `supersedes` pointer at a line id of this note, in (vault,
/// path, line) order.
pub(crate) fn superseders(gate: &Gate<'_>, note: &VNote<'_>) -> Superseders {
    let mut out = Superseders::new();
    let supersedes = match gate.find("supersedes") {
        Some(id) => id,
        None => return out,
    };
    for (from, rel) in note.incoming() {
        if rel.type_ != supersedes || rel.to_line_id == NONE {
            continue;
        }
        let obs = match from.obs_at(rel.line) {
            Some(obs) => obs,
            None => continue,
        };
        let loc = from.line_loc(rel.line, Some(gate.str(obs.line_id)));
        let key = gate.str(rel.to_line_id);
        if out.get(key).is_none() {
            out.insert(key.to_string(), Vec::new());
        }
        if let Some(list) = out.get_mut(key) {
            if !list.contains(&loc) {
                list.push(loc);
            }
        }
    }
    out
}

fn is_review(category: &str) -> bool {
    for (name, _) in REVIEW_CATEGORIES {
        if name == category {
            return true;
        }
    }
    false
}

/// One observation line, in full.
pub(crate) fn obs_line(
    gate: &Gate<'_>,
    note: &VNote<'_>,
    obs: &ObsRow,
    superseded: &Superseders,
) -> Result<ObsLine> {
    let author = match note.author(obs) {
        Some(row) => author_out(gate, row),
        None => return Err(Error::NotIndexed("a line has no author row".to_string())),
    };
    let category = gate.str(obs.category);
    let valid = match gate.opt(obs.valid_from) {
        Some(from) => Some(Validity {
            from: from.to_string(),
            to: owned(gate.opt(obs.valid_to)),
        }),
        None => None,
    };
    let mut sources = Vec::new();
    let mut pointers = Vec::new();
    for rel in note.rels() {
        if rel.line != obs.line {
            continue;
        }
        let type_ = gate.str(rel.type_);
        if type_ == "src" {
            sources.push(SourceRef {
                target: gate.str(rel.target).to_string(),
                at: owned(gate.opt(rel.at)),
                resolved: rel.to_note != NONE,
            });
            continue;
        }
        let kind = match PointerType::parse(type_) {
            Some(kind) => kind,
            None => continue,
        };
        let line_id = match gate.opt(rel.to_line_id) {
            Some(id) => id,
            None => continue,
        };
        if !is_review(category) {
            continue;
        }
        pointers.push(PointerOut {
            type_: kind,
            target: gate.str(rel.target).to_string(),
            line_id: line_id.to_string(),
            resolved: rel.line_found,
        });
    }
    let mut anchors = Vec::new();
    for link in note.links() {
        if link.line == obs.line {
            anchors.push(anchor_at(gate, link));
        }
    }
    let line_id = gate.str(obs.line_id);
    Ok(ObsLine {
        loc: note.line_loc(obs.line, Some(line_id)),
        category: canonical_category(category).to_string(),
        provenance: provenance_of(obs.provenance).unwrap_or(None),
        author,
        written: owned(gate.opt(obs.by_date)),
        date: owned(gate.opt(obs.obs_date)),
        valid,
        sources,
        unsourced: owned(gate.opt(obs.unsourced)),
        pointers,
        anchors,
        write_id: match note.write(obs) {
            Some(write) => Some(write.id().to_string()),
            None => None,
        },
        superseded_by: match superseded.get(line_id) {
            Some(list) => list.clone(),
            None => Vec::new(),
        },
    })
}

// ---------------------------------------------------------------------------
// Filters on a line
// ---------------------------------------------------------------------------

/// The `author` filter of a search (contract 7.6).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct AuthorFilter {
    pub id: Option<String>,
    pub kind: Option<AuthorKind>,
    /// The identity the work is for, or the owner of an agent in the chain.
    pub principal: Option<String>,
    /// An agent anywhere in the chain.
    pub agent: Option<String>,
    /// A model, or a prefix of one ending in `*`.
    pub model: Option<String>,
    /// A commit's author after mailmap: no note line has one, so nothing matches.
    pub person: Option<String>,
}

pub(crate) fn author_matches(filter: &AuthorFilter, author: &AuthorOut) -> bool {
    if filter.person.is_some() {
        return false;
    }
    let model_ok = match (&filter.model, &author.model) {
        (None, _) => true,
        (Some(_), None) => false,
        (Some(wanted), Some(model)) => match wanted.strip_suffix('*') {
            Some(prefix) => model.starts_with(prefix),
            None => wanted == model,
        },
    };
    if !model_ok {
        return false;
    }
    if let Some(id) = &filter.id {
        if *id != author.id {
            return false;
        }
    }
    if let Some(kind) = filter.kind {
        if kind != author.kind {
            return false;
        }
    }
    if let Some(principal) = &filter.principal {
        let mut answers = author.for_whom_name() == principal;
        for (_, owner) in &author.owners {
            if let Some((_, name)) = owner.split_once(':') {
                if name == principal {
                    answers = true;
                }
            }
        }
        if !answers {
            return false;
        }
    }
    if let Some(agent) = &filter.agent {
        let mut acted = author.actor_name() == agent;
        for identity in &author.chain {
            if identity.strip_prefix("agent:") == Some(agent.as_str()) {
                acted = true;
            }
        }
        if !acted {
            return false;
        }
    }
    true
}

/// `agent@id`, the way a stamp names an author: the key of an author group.
pub(crate) fn author_key(author: &AuthorOut) -> String {
    format!("{}@{}", name_of(&author.actor), author.id)
}

/// What a line must say about itself to be listed.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct LineFilter {
    /// Observation categories; empty means every category.
    pub kinds: Vec<String>,
    /// Epistemic tags; empty means every line, tagged or not.
    pub provenance: Vec<Provenance>,
    pub author: Option<AuthorFilter>,
    /// Bounds on the line's own date (the observation date, else the stamp's),
    /// inclusive.
    pub since: Option<NoteDate>,
    pub until: Option<NoteDate>,
    /// Only lines valid on this date.
    pub as_of: Option<NoteDate>,
}

impl LineFilter {
    pub fn is_empty(&self) -> bool {
        self.kinds.is_empty()
            && self.provenance.is_empty()
            && self.author.is_none()
            && self.since.is_none()
            && self.until.is_none()
            && self.as_of.is_none()
    }
}

/// The date a line's own date covers: the observation date, else the stamp date.
fn own_date(gate: &Gate<'_>, obs: &ObsRow) -> Option<NoteDate> {
    let text = match gate.opt(obs.obs_date) {
        Some(text) => text,
        None => gate.opt(obs.by_date)?,
    };
    NoteDate::parse(text)
}

/// True when a line passes every part of the filter but the author's.
pub(crate) fn line_passes(gate: &Gate<'_>, obs: &ObsRow, filter: &LineFilter) -> bool {
    if !filter.kinds.is_empty() {
        let category = canonical_category(gate.str(obs.category));
        let mut any = false;
        for k in &filter.kinds {
            if canonical_category(k) == category {
                any = true;
            }
        }
        if !any {
            return false;
        }
    }
    if !filter.provenance.is_empty() {
        let tag = provenance_of(obs.provenance).unwrap_or(None);
        let mut any = false;
        for p in &filter.provenance {
            if Some(*p) == tag {
                any = true;
            }
        }
        if !any {
            return false;
        }
    }
    if filter.since.is_some() || filter.until.is_some() {
        let date = match own_date(gate, obs) {
            Some(date) => date,
            None => return false,
        };
        if let Some(since) = filter.since {
            if date.end_unix() <= since.start_unix() {
                return false;
            }
        }
        if let Some(until) = filter.until {
            if date.start_unix() >= until.end_unix() {
                return false;
            }
        }
    }
    true
}

/// True when the line is valid on `as_of`: it has a start, on or before that day, and
/// no end on or before it. A superseding line closes the validity of the line it
/// replaces from its own start (`obs.valid_to`).
pub(crate) fn valid_on(gate: &Gate<'_>, obs: &ObsRow, as_of: NoteDate) -> bool {
    let day = as_of.first_day();
    let from = match gate.opt(obs.valid_from) {
        Some(from) => from,
        None => return false,
    };
    if from > day.as_str() {
        return false;
    }
    match gate.opt(obs.valid_to) {
        Some(to) => day.as_str() < to,
        None => true,
    }
}

/// True when the line passes the whole filter.
pub(crate) fn line_matches(
    gate: &Gate<'_>,
    note: &VNote<'_>,
    obs: &ObsRow,
    filter: &LineFilter,
) -> bool {
    if !line_passes(gate, obs, filter) {
        return false;
    }
    if let Some(wanted) = &filter.author {
        match note.author(obs) {
            Some(row) => {
                if !author_matches(wanted, &author_out(gate, row)) {
                    return false;
                }
            }
            None => return false,
        }
    }
    match filter.as_of {
        Some(as_of) => valid_on(gate, obs, as_of),
        None => true,
    }
}

/// The most lines one call lists.
pub const MAX_LISTED: usize = 1000;

/// A page of observation lines.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LinePage {
    pub lines: Vec<ObsLine>,
    /// True when lines the caller may read follow the page.
    pub more: bool,
}

/// The observation lines that pass `filter`, in the notes of `vault` (every vault the
/// caller may read when `None`) whose path matches `path`, in (vault, path, line)
/// order: lines `offset..offset + limit` of them, `limit` at most [`MAX_LISTED`].
/// This is the reference's search filters without a text to search for: by author, by
/// epistemic tag, by category, by date, and what held on a day.
pub fn observations(
    gate: &Gate<'_>,
    vault: Option<&str>,
    path: Option<&str>,
    filter: &LineFilter,
    offset: usize,
    limit: usize,
) -> Result<LinePage> {
    let limit = if limit > MAX_LISTED {
        MAX_LISTED
    } else {
        limit
    };
    let glob = match path {
        Some(p) => Some(PathGlob::new(p)),
        None => None,
    };
    let vaults = match vault {
        Some(name) => match gate.vault(name) {
            Some(v) => vec![v],
            None => Vec::new(),
        },
        None => gate.vaults(),
    };
    let mut lines = Vec::new();
    let mut met: usize = 0;
    for v in vaults {
        for note in v.notes() {
            if let Some(glob) = &glob {
                if !glob.matches(note.path()) {
                    continue;
                }
            }
            let mut superseded: Option<Superseders> = None;
            for obs in note.obs() {
                if !line_matches(gate, &note, obs, filter) {
                    continue;
                }
                if met >= offset {
                    if lines.len() == limit {
                        return Ok(LinePage { lines, more: true });
                    }
                    if superseded.is_none() {
                        superseded = Some(superseders(gate, &note));
                    }
                    if let Some(sup) = &superseded {
                        lines.push(obs_line(gate, &note, obs, sup)?);
                    }
                }
                met += 1;
            }
        }
    }
    Ok(LinePage { lines, more: false })
}

// ---------------------------------------------------------------------------
// The supersession chain of a line
// ---------------------------------------------------------------------------

/// How far a chain is followed in each direction.
pub const MAX_CHAIN_DEPTH: u32 = 32;
/// The most lines a chain lists in each direction.
pub const MAX_CHAIN_LINES: usize = 1000;

/// A line of a chain, and how many steps it is from the line asked about.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ChainStep {
    pub depth: u32,
    pub line: NoteLoc,
}

/// The lines that replace a line, and the lines it replaces.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Chain {
    /// The line asked about: the first with that id in its note.
    pub line: NoteLoc,
    /// The lines that supersede it, then the lines that supersede those, and so on:
    /// each once, at the depth it is first reached.
    pub newer: Vec<ChainStep>,
    /// The lines it supersedes, and so on.
    pub older: Vec<ChainStep>,
    /// True when a bound stopped the walk before it ran out of lines.
    pub cut: bool,
}

/// The supersession chain of the line `line_id` of a note (named as `read` names
/// one), both ways, breadth first.
pub fn supersession_chain(
    gate: &Gate<'_>,
    vault: Option<&str>,
    name: &str,
    line_id: &str,
) -> Result<Chain> {
    let note = crate::names::named(gate, vault, name)?;
    let wanted = gate.find(line_id);
    let mut start: Option<&ObsRow> = None;
    for obs in note.obs() {
        if Some(obs.line_id) == wanted {
            start = Some(obs);
            break;
        }
    }
    let start = match start {
        Some(obs) => obs,
        None => {
            return Err(Error::NotFound(format!(
                "note {:?} has no observation line with id {line_id}",
                note.path()
            )));
        }
    };
    let supersedes = gate.find("supersedes");
    let mut cut = false;
    let mut newer = Vec::new();
    let mut older = Vec::new();
    for forward in [true, false] {
        let out = if forward { &mut newer } else { &mut older };
        // (note id, line) of every line reached; ids are not part of the answer.
        let mut seen: Vec<(u32, u32)> = vec![(note.id(), start.line)];
        let mut frontier: Vec<(VNote<'_>, &ObsRow)> = vec![(note, start)];
        let mut depth = 0u32;
        while !frontier.is_empty() {
            if depth == MAX_CHAIN_DEPTH {
                cut = true;
                break;
            }
            depth += 1;
            let mut next: Vec<(VNote<'_>, &ObsRow)> = Vec::new();
            for (at, obs) in &frontier {
                let mut reached: Vec<(VNote<'_>, &ObsRow)> = Vec::new();
                if forward {
                    for (from, rel) in at.incoming() {
                        if Some(rel.type_) != supersedes || rel.to_line_id != obs.line_id {
                            continue;
                        }
                        if let Some(by) = from.obs_at(rel.line) {
                            reached.push((from, by));
                        }
                    }
                } else {
                    for rel in at.rels() {
                        if rel.line != obs.line
                            || Some(rel.type_) != supersedes
                            || rel.to_line_id == NONE
                        {
                            continue;
                        }
                        let to = match at.target(rel) {
                            Some(to) => to,
                            None => continue,
                        };
                        for old in to.obs() {
                            if old.line_id == rel.to_line_id {
                                reached.push((to, old));
                                break;
                            }
                        }
                    }
                }
                for (n, o) in reached {
                    if seen.contains(&(n.id(), o.line)) {
                        continue;
                    }
                    if out.len() == MAX_CHAIN_LINES {
                        cut = true;
                        continue;
                    }
                    seen.push((n.id(), o.line));
                    out.push(ChainStep {
                        depth,
                        line: n.line_loc(o.line, Some(gate.str(o.line_id))),
                    });
                    next.push((n, o));
                }
            }
            frontier = next;
        }
    }
    Ok(Chain {
        line: note.line_loc(start.line, Some(gate.str(start.line_id))),
        newer,
        older,
        cut,
    })
}
