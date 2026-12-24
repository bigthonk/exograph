//! The rows of the index, in two forms.
//!
//! [`Tables`] is the loose form: rows with their strings, as the reference's catalog
//! holds them. The pass that derives rows from files writes it, and a comparison with
//! the catalog reads it.
//!
//! [`Index`] is the sealed form: flat arrays sorted by key, rows named by their place
//! (dense ids), every text an id into one [`Strings`] table. [`Index::seal`] is the one
//! way to make it and checks every rule written at the row types, so an `Index` that
//! exists keeps them, whether it came from [`Tables`] or from bytes.

use exo_access::{IdentityTrust, VaultId};
use exo_vault::{Layer, Provenance};
use exo_write::{AuthorKind, AuthorOrigin, Trust};

use crate::strings::{NONE, StrId, Strings};

// ---------------------------------------------------------------------------
// Small enums as numbers
// ---------------------------------------------------------------------------

/// `write_read.kind`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum ReadKind {
    Code,
    Commit,
    Note,
    Tool,
}

impl ReadKind {
    pub fn as_str(&self) -> &'static str {
        match self {
            ReadKind::Code => "code",
            ReadKind::Commit => "commit",
            ReadKind::Note => "note",
            ReadKind::Tool => "tool",
        }
    }

    pub fn code(&self) -> u8 {
        match self {
            ReadKind::Code => 0,
            ReadKind::Commit => 1,
            ReadKind::Note => 2,
            ReadKind::Tool => 3,
        }
    }

    pub fn from_code(code: u8) -> Option<ReadKind> {
        match code {
            0 => Some(ReadKind::Code),
            1 => Some(ReadKind::Commit),
            2 => Some(ReadKind::Note),
            3 => Some(ReadKind::Tool),
            _ => None,
        }
    }
}

pub fn layer_code(layer: Layer) -> u8 {
    match layer {
        Layer::Source => 0,
        Layer::Derived => 1,
    }
}

pub fn layer_of(code: u8) -> Option<Layer> {
    match code {
        0 => Some(Layer::Source),
        1 => Some(Layer::Derived),
        _ => None,
    }
}

pub fn provenance_code(p: Option<Provenance>) -> u8 {
    match p {
        None => 0,
        Some(Provenance::Stated) => 1,
        Some(Provenance::Inferred) => 2,
        Some(Provenance::Hunch) => 3,
    }
}

/// `Some(None)` for a line without a tag; `None` for a number that is no code.
pub fn provenance_of(code: u8) -> Option<Option<Provenance>> {
    match code {
        0 => Some(None),
        1 => Some(Some(Provenance::Stated)),
        2 => Some(Some(Provenance::Inferred)),
        3 => Some(Some(Provenance::Hunch)),
        _ => None,
    }
}

pub fn kind_code(kind: AuthorKind) -> u8 {
    match kind {
        AuthorKind::Human => 0,
        AuthorKind::Ai => 1,
        AuthorKind::Mixed => 2,
        AuthorKind::Unknown => 3,
    }
}

pub fn kind_of(code: u8) -> Option<AuthorKind> {
    match code {
        0 => Some(AuthorKind::Human),
        1 => Some(AuthorKind::Ai),
        2 => Some(AuthorKind::Mixed),
        3 => Some(AuthorKind::Unknown),
        _ => None,
    }
}

pub fn trust_code(trust: Option<Trust>) -> u8 {
    match trust {
        None => 0,
        Some(Trust::Configured) => 1,
        Some(Trust::ClientReported) => 2,
    }
}

pub fn trust_of(code: u8) -> Option<Option<Trust>> {
    match code {
        0 => Some(None),
        1 => Some(Some(Trust::Configured)),
        2 => Some(Some(Trust::ClientReported)),
        _ => None,
    }
}

pub fn identity_trust_code(trust: IdentityTrust) -> u8 {
    match trust {
        IdentityTrust::Credential => 0,
        IdentityTrust::Local => 1,
    }
}

pub fn identity_trust_of(code: u8) -> Option<IdentityTrust> {
    match code {
        0 => Some(IdentityTrust::Credential),
        1 => Some(IdentityTrust::Local),
        _ => None,
    }
}

pub fn origin_code(origin: AuthorOrigin) -> u8 {
    match origin {
        AuthorOrigin::Record => 0,
        AuthorOrigin::Implicit => 1,
    }
}

pub fn origin_of(code: u8) -> Option<AuthorOrigin> {
    match code {
        0 => Some(AuthorOrigin::Record),
        1 => Some(AuthorOrigin::Implicit),
        _ => None,
    }
}

// ---------------------------------------------------------------------------
// The loose form
// ---------------------------------------------------------------------------

/// A vault of the index, and what its pass left out.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct TVault {
    pub name: String,
    /// Author records whose id does not match their fields.
    pub rejected_authors: u64,
    /// Log entries that are not in `write`: abandoned, damaged, or without an author.
    pub ignored_writes: u64,
    /// Files and directories that could not be read.
    pub unreadable: u64,
    /// Links and names that are not UTF-8.
    pub skipped: u64,
}

/// `note`: one Markdown file. Its id is its place in (vault, path) order.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TNote {
    pub vault: String,
    pub path: String,
    pub title: String,
    pub type_: Option<String>,
    pub layer: Layer,
    pub author: Option<String>,
    pub checksum: [u8; 32],
    pub lines: u32,
    /// The lines of frontmatter: the body, which `note_text` holds, follows them.
    pub front: u32,
}

/// `obs`: one observation line of a derived note.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TObs {
    pub note: u32,
    pub line: u32,
    pub line_id: String,
    pub category: String,
    pub provenance: Option<Provenance>,
    pub author_id: String,
    /// 0 when the author is the `author` row with this id. Above 0 when that row is
    /// another author with the same id (a record that collides with an implicit
    /// author): the line's own author is then the row with this number.
    pub author_shadow: u8,
    pub by_date: Option<String>,
    pub obs_date: Option<String>,
    pub valid_from: Option<String>,
    pub valid_to: Option<String>,
    pub write_id: Option<String>,
    /// The `where` of an `(unsourced - owner fiat, where)` marker.
    pub unsourced: Option<String>,
    /// False is a defect, as a missing provenance is.
    pub has_evidence: bool,
}

/// `rel`: one pointer from a note to a note.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TRel {
    pub note: u32,
    pub line: u32,
    pub ord: u32,
    pub type_: String,
    pub target: String,
    pub to_note: Option<u32>,
    pub to_line_id: Option<String>,
    pub at: Option<String>,
    /// For a pointer at a line that is not a citation: true when one of the notes the
    /// target could name holds an observation line with that id.
    pub line_found: bool,
}

/// `link`: one `code://` anchor in a note. Drift needs git and is not here.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TLink {
    pub note: u32,
    pub line: u32,
    pub ord: u32,
    pub repo: String,
    /// False when `repo` is not a configured repository.
    pub repo_known: bool,
    pub path: String,
    pub fragment: Option<String>,
    /// The commit as written: 7 to 64 lowercase hex digits.
    pub commit: String,
    /// The anchor exactly as written.
    pub raw: String,
}

/// `author`: a record, or an implicit author some line or note names.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct TAuthor {
    pub vault: String,
    pub id: String,
    /// 0 for the row the reference's table holds; see [`TObs::author_shadow`].
    pub shadow: u8,
    pub kind: AuthorKind,
    pub actor: String,
    /// `person:alice > agent:alice-assistant`.
    pub chain: String,
    /// `agent:alice-assistant=person:alice; ...`, empty when none.
    pub owners: String,
    pub identity_trust: IdentityTrust,
    pub model: Option<String>,
    pub model_trust: Option<Trust>,
    pub harness: Option<String>,
    pub harness_trust: Option<Trust>,
    pub origin: AuthorOrigin,
}

/// `write`: one `note_append` call that landed.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TWrite {
    pub vault: String,
    pub id: String,
    pub author_id: String,
    pub session: String,
    pub time: i64,
    pub note_path: String,
    pub n_lines: u32,
}

/// `write_read`: one thing a writer had been served before a write.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TRead {
    pub vault: String,
    pub write_id: String,
    pub ord: u64,
    pub kind: ReadKind,
    pub target: String,
    pub pin: Option<String>,
    /// For a note: the vault of the note served.
    pub note_vault: Option<String>,
}

/// Every row of an index, with its strings.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Tables {
    pub vaults: Vec<TVault>,
    pub notes: Vec<TNote>,
    pub obs: Vec<TObs>,
    pub rels: Vec<TRel>,
    pub links: Vec<TLink>,
    pub authors: Vec<TAuthor>,
    pub writes: Vec<TWrite>,
    pub reads: Vec<TRead>,
    /// `(vault, path)` of notes over the size limit, which are not indexed.
    pub oversize: Vec<(String, String)>,
}

// ---------------------------------------------------------------------------
// The sealed form
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct VaultRow {
    pub name: StrId,
    pub rejected_authors: u64,
    pub ignored_writes: u64,
    pub unreadable: u64,
    pub skipped: u64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct NoteRow {
    pub vault: u32,
    pub path: StrId,
    pub title: StrId,
    pub type_: StrId,
    pub layer: u8,
    pub author: StrId,
    pub checksum: [u8; 32],
    pub lines: u32,
    pub front: u32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ObsRow {
    pub note: u32,
    pub line: u32,
    pub line_id: StrId,
    pub category: StrId,
    pub provenance: u8,
    /// The line's author: a row of `authors`, in the note's vault.
    pub author: u32,
    pub by_date: StrId,
    pub obs_date: StrId,
    pub valid_from: StrId,
    pub valid_to: StrId,
    /// A row of `writes` in the note's vault, or [`NONE`].
    pub write: u32,
    pub unsourced: StrId,
    pub has_evidence: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct RelRow {
    pub note: u32,
    pub line: u32,
    pub ord: u32,
    pub type_: StrId,
    pub target: StrId,
    /// A note of the same vault, or [`NONE`].
    pub to_note: u32,
    pub to_line_id: StrId,
    pub at: StrId,
    pub line_found: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LinkRow {
    pub note: u32,
    pub line: u32,
    pub ord: u32,
    pub repo: StrId,
    pub repo_known: bool,
    pub path: StrId,
    pub fragment: StrId,
    pub commit: StrId,
    pub raw: StrId,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AuthorRow {
    pub vault: u32,
    pub id: StrId,
    pub shadow: u8,
    pub kind: u8,
    pub actor: StrId,
    pub chain: StrId,
    pub owners: StrId,
    pub identity_trust: u8,
    pub model: StrId,
    pub model_trust: u8,
    pub harness: StrId,
    pub harness_trust: u8,
    pub origin: u8,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct WriteRow {
    pub vault: u32,
    pub id: StrId,
    pub author_id: StrId,
    pub session: StrId,
    pub time: i64,
    pub note_path: StrId,
    pub n_lines: u32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ReadRow {
    /// A row of `writes`.
    pub write: u32,
    pub ord: u64,
    pub kind: u8,
    pub target: StrId,
    pub pin: StrId,
    /// The id of a vault as text; it need not be a vault of this index.
    pub note_vault: StrId,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct OversizeRow {
    pub vault: u32,
    pub path: StrId,
}

/// The arrays an index is made of, before [`Index::seal`] has checked them.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Parts {
    pub strings: Strings,
    pub vaults: Vec<VaultRow>,
    pub notes: Vec<NoteRow>,
    pub obs: Vec<ObsRow>,
    pub rels: Vec<RelRow>,
    pub links: Vec<LinkRow>,
    pub authors: Vec<AuthorRow>,
    pub writes: Vec<WriteRow>,
    pub reads: Vec<ReadRow>,
    pub oversize: Vec<OversizeRow>,
}

/// The index: [`Parts`] that keep every rule, with the offsets and orders derived
/// from them. Two indexes with equal parts are equal.
#[derive(Clone, Debug, Default)]
pub struct Index {
    parts: Parts,
    // Derived, never stored: where the rows of each owner start.
    vault_notes: Vec<u32>,
    vault_authors: Vec<u32>,
    vault_writes: Vec<u32>,
    vault_oversize: Vec<u32>,
    note_obs: Vec<u32>,
    note_rels: Vec<u32>,
    note_links: Vec<u32>,
    write_reads: Vec<u32>,
    /// Rows of `rels` with a `to_note`, by (to_note, row).
    rels_in: Vec<u32>,
    /// Rows of `obs` with a write, by (write, row).
    obs_by_write: Vec<u32>,
    /// Rows of `reads`, by (kind, target, row).
    reads_by_target: Vec<u32>,
    /// Rows of `links`, by (repo, row).
    links_by_repo: Vec<u32>,
}

impl PartialEq for Index {
    fn eq(&self, other: &Index) -> bool {
        self.parts == other.parts
    }
}

impl Eq for Index {}

/// The first place in `0..len` at which `below` is false, when it is true on a prefix.
pub(crate) fn lower_bound_by<F: Fn(usize) -> bool>(len: usize, below: F) -> usize {
    let mut lo = 0usize;
    let mut hi = len;
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        if below(mid) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    lo
}

/// For rows sorted by owner: `out[o]..out[o + 1]` are the rows of owner `o`.
/// `owner_of` gives the owner of each row.
fn offsets(owners: usize, owner_of: &[u32]) -> Vec<u32> {
    let mut out = vec![0u32; owners + 1];
    let mut row = 0usize;
    for owner in 0..owners {
        out[owner] = row as u32;
        while row < owner_of.len() && owner_of[row] as usize == owner {
            row += 1;
        }
    }
    out[owners] = row as u32;
    out
}

fn owners_of<T, F: Fn(&T) -> u32>(rows: &[T], owner: F) -> Vec<u32> {
    let mut out = Vec::with_capacity(rows.len());
    for row in rows {
        out.push(owner(row));
    }
    out
}

fn bad<T>(what: &str) -> Result<T, String> {
    Err(what.to_string())
}

/// Marks a string as used; an error for an id that names none.
fn mark(used: &mut [bool], id: StrId, what: &str) -> Result<(), String> {
    match used.get_mut(id as usize) {
        Some(slot) => {
            *slot = true;
            Ok(())
        }
        None => Err(format!("{what} names no string")),
    }
}

fn mark_opt(used: &mut [bool], id: StrId, what: &str) -> Result<(), String> {
    if id == NONE {
        Ok(())
    } else {
        mark(used, id, what)
    }
}

impl Index {
    /// Checks every rule of the row types and derives the offsets. The error says
    /// which rule is broken.
    pub fn seal(parts: Parts) -> Result<Index, String> {
        let s = &parts.strings;
        let mut used = vec![false; s.len()];
        if parts.vaults.len() >= NONE as usize
            || parts.notes.len() >= NONE as usize
            || parts.obs.len() >= NONE as usize
            || parts.rels.len() >= NONE as usize
            || parts.links.len() >= NONE as usize
            || parts.authors.len() >= NONE as usize
            || parts.writes.len() >= NONE as usize
            || parts.reads.len() >= NONE as usize
            || parts.oversize.len() >= NONE as usize
        {
            return bad("a table has too many rows");
        }

        // Vaults: ids in order, each the canonical text of a vault id.
        for i in 0..parts.vaults.len() {
            let v = &parts.vaults[i];
            mark(&mut used, v.name, "vault.name")?;
            if i > 0 && parts.vaults[i - 1].name >= v.name {
                return bad("vaults are not in id order");
            }
            let name = s.get(v.name);
            match VaultId::parse(name) {
                Ok(id) => {
                    if id.to_string() != name {
                        return bad("a vault id is not in its canonical form");
                    }
                }
                Err(_) => return bad("a vault id is not one"),
            }
        }

        // Notes: in (vault, path) order.
        for i in 0..parts.notes.len() {
            let n = &parts.notes[i];
            if n.vault as usize >= parts.vaults.len() {
                return bad("note.vault names no vault");
            }
            mark(&mut used, n.path, "note.path")?;
            mark(&mut used, n.title, "note.title")?;
            mark_opt(&mut used, n.type_, "note.type")?;
            mark_opt(&mut used, n.author, "note.author")?;
            if i > 0 {
                let p = &parts.notes[i - 1];
                if (p.vault, p.path) >= (n.vault, n.path) {
                    return bad("notes are not in (vault, path) order");
                }
            }
            match layer_of(n.layer) {
                Some(layer) => {
                    if layer != Layer::of_path(s.get(n.path)) {
                        return bad("note.layer is not the layer of its path");
                    }
                }
                None => return bad("note.layer is no layer"),
            }
            if n.front > n.lines {
                return bad("note.front is past the note's last line");
            }
        }

        // Authors: in (vault, id, shadow) order; a shadow follows the row it shadows.
        for i in 0..parts.authors.len() {
            let a = &parts.authors[i];
            if a.vault as usize >= parts.vaults.len() {
                return bad("author.vault names no vault");
            }
            mark(&mut used, a.id, "author.id")?;
            mark(&mut used, a.actor, "author.actor")?;
            mark(&mut used, a.chain, "author.chain")?;
            mark(&mut used, a.owners, "author.owners")?;
            mark_opt(&mut used, a.model, "author.model")?;
            mark_opt(&mut used, a.harness, "author.harness")?;
            if kind_of(a.kind).is_none()
                || identity_trust_of(a.identity_trust).is_none()
                || trust_of(a.model_trust).is_none()
                || trust_of(a.harness_trust).is_none()
                || origin_of(a.origin).is_none()
            {
                return bad("an author has a code that names nothing");
            }
            let follows = if i > 0 {
                let p = &parts.authors[i - 1];
                if (p.vault, p.id, p.shadow) >= (a.vault, a.id, a.shadow) {
                    return bad("authors are not in (vault, id, shadow) order");
                }
                p.vault == a.vault && p.id == a.id && p.shadow.checked_add(1) == Some(a.shadow)
            } else {
                false
            };
            if a.shadow != 0 && !follows {
                return bad("an author shadows no row");
            }
        }

        // Writes: in (vault, id) order.
        for i in 0..parts.writes.len() {
            let w = &parts.writes[i];
            if w.vault as usize >= parts.vaults.len() {
                return bad("write.vault names no vault");
            }
            mark(&mut used, w.id, "write.id")?;
            mark(&mut used, w.author_id, "write.author_id")?;
            mark(&mut used, w.session, "write.session")?;
            mark(&mut used, w.note_path, "write.note_path")?;
            if i > 0 {
                let p = &parts.writes[i - 1];
                if (p.vault, p.id) >= (w.vault, w.id) {
                    return bad("writes are not in (vault, id) order");
                }
            }
        }

        // Read-sets: in (write, ord, note_vault) order.
        for i in 0..parts.reads.len() {
            let r = &parts.reads[i];
            if r.write as usize >= parts.writes.len() {
                return bad("write_read.write names no write");
            }
            mark(&mut used, r.target, "write_read.target")?;
            mark_opt(&mut used, r.pin, "write_read.pin")?;
            mark_opt(&mut used, r.note_vault, "write_read.note_vault")?;
            let kind = match ReadKind::from_code(r.kind) {
                Some(kind) => kind,
                None => return bad("write_read.kind is no kind"),
            };
            let is_note = kind == ReadKind::Note;
            if is_note != (r.note_vault != NONE) {
                return bad("write_read.note_vault is given for notes, and only for them");
            }
            if (kind == ReadKind::Code || kind == ReadKind::Commit) && r.pin != NONE {
                return bad("write_read.pin is given for code");
            }
            if i > 0 {
                let p = &parts.reads[i - 1];
                // NONE sorts last, and a write has at most one row without a vault at
                // one place.
                if (p.write, p.ord, p.note_vault) >= (r.write, r.ord, r.note_vault) {
                    return bad("read-sets are not in (write, ord, note_vault) order");
                }
            }
        }

        // Observations: in (note, line) order, in derived notes, with an author and a
        // write of the note's vault.
        for i in 0..parts.obs.len() {
            let o = &parts.obs[i];
            let note = match parts.notes.get(o.note as usize) {
                Some(note) => note,
                None => return bad("obs.note names no note"),
            };
            if layer_of(note.layer) != Some(Layer::Derived) {
                return bad("an observation is in a source note");
            }
            if o.line == 0 || o.line > note.lines {
                return bad("obs.line is not a line of its note");
            }
            mark(&mut used, o.line_id, "obs.line_id")?;
            mark(&mut used, o.category, "obs.category")?;
            mark_opt(&mut used, o.by_date, "obs.by_date")?;
            mark_opt(&mut used, o.obs_date, "obs.obs_date")?;
            mark_opt(&mut used, o.valid_from, "obs.valid_from")?;
            mark_opt(&mut used, o.valid_to, "obs.valid_to")?;
            mark_opt(&mut used, o.unsourced, "obs.unsourced")?;
            let id = s.get(o.line_id);
            if id.len() != 12 || !exo_hash::is_lower_hex(id) {
                return bad("obs.line_id is not twelve hex digits");
            }
            if provenance_of(o.provenance).is_none() {
                return bad("obs.provenance is no provenance");
            }
            match parts.authors.get(o.author as usize) {
                Some(author) => {
                    if author.vault != note.vault {
                        return bad("obs.author is an author of another vault");
                    }
                }
                None => return bad("obs.author names no author"),
            }
            if o.write != NONE {
                match parts.writes.get(o.write as usize) {
                    Some(write) => {
                        if write.vault != note.vault {
                            return bad("obs.write is a write of another vault");
                        }
                    }
                    None => return bad("obs.write names no write"),
                }
            }
            if i > 0 {
                let p = &parts.obs[i - 1];
                if (p.note, p.line) >= (o.note, o.line) {
                    return bad("observations are not in (note, line) order");
                }
            }
        }

        // Relations: in (note, line, ord) order, to a note of the same vault.
        for i in 0..parts.rels.len() {
            let r = &parts.rels[i];
            let note = match parts.notes.get(r.note as usize) {
                Some(note) => note,
                None => return bad("rel.note names no note"),
            };
            if r.line == 0 || r.line > note.lines {
                return bad("rel.line is not a line of its note");
            }
            mark(&mut used, r.type_, "rel.type")?;
            mark(&mut used, r.target, "rel.target")?;
            mark_opt(&mut used, r.to_line_id, "rel.to_line_id")?;
            mark_opt(&mut used, r.at, "rel.at")?;
            if r.to_note != NONE {
                match parts.notes.get(r.to_note as usize) {
                    Some(to) => {
                        if to.vault != note.vault {
                            return bad("rel.to_note is a note of another vault");
                        }
                    }
                    None => return bad("rel.to_note names no note"),
                }
            }
            if i > 0 {
                let p = &parts.rels[i - 1];
                if (p.note, p.line, p.ord) >= (r.note, r.line, r.ord) {
                    return bad("relations are not in (note, line, ord) order");
                }
            }
        }

        // Links: in (note, line, ord) order.
        for i in 0..parts.links.len() {
            let l = &parts.links[i];
            let note = match parts.notes.get(l.note as usize) {
                Some(note) => note,
                None => return bad("link.note names no note"),
            };
            if l.line == 0 || l.line > note.lines {
                return bad("link.line is not a line of its note");
            }
            mark(&mut used, l.repo, "link.repo")?;
            mark(&mut used, l.path, "link.path")?;
            mark_opt(&mut used, l.fragment, "link.fragment")?;
            mark(&mut used, l.commit, "link.commit")?;
            mark(&mut used, l.raw, "link.raw")?;
            if i > 0 {
                let p = &parts.links[i - 1];
                if (p.note, p.line, p.ord) >= (l.note, l.line, l.ord) {
                    return bad("links are not in (note, line, ord) order");
                }
            }
        }

        // Oversize notes: in (vault, path) order.
        for i in 0..parts.oversize.len() {
            let o = &parts.oversize[i];
            if o.vault as usize >= parts.vaults.len() {
                return bad("oversize.vault names no vault");
            }
            mark(&mut used, o.path, "oversize.path")?;
            if i > 0 {
                let p = &parts.oversize[i - 1];
                if (p.vault, p.path) >= (o.vault, o.path) {
                    return bad("oversize notes are not in (vault, path) order");
                }
            }
        }

        // One file for one index: no string that no row uses.
        for slot in &used {
            if !*slot {
                return bad("the string table holds a string no row uses");
            }
        }

        let vaults = parts.vaults.len();
        let notes = parts.notes.len();
        let vault_notes = offsets(vaults, &owners_of(&parts.notes, |r| r.vault));
        let vault_authors = offsets(vaults, &owners_of(&parts.authors, |r| r.vault));
        let vault_writes = offsets(vaults, &owners_of(&parts.writes, |r| r.vault));
        let vault_oversize = offsets(vaults, &owners_of(&parts.oversize, |r| r.vault));
        let note_obs = offsets(notes, &owners_of(&parts.obs, |r| r.note));
        let note_rels = offsets(notes, &owners_of(&parts.rels, |r| r.note));
        let note_links = offsets(notes, &owners_of(&parts.links, |r| r.note));
        let write_reads = offsets(parts.writes.len(), &owners_of(&parts.reads, |r| r.write));

        let mut rels_in: Vec<u32> = Vec::new();
        for i in 0..parts.rels.len() {
            if parts.rels[i].to_note != NONE {
                rels_in.push(i as u32);
            }
        }
        rels_in.sort_by(|a, b| {
            let ka = (parts.rels[*a as usize].to_note, *a);
            let kb = (parts.rels[*b as usize].to_note, *b);
            ka.cmp(&kb)
        });
        let mut obs_by_write: Vec<u32> = Vec::new();
        for i in 0..parts.obs.len() {
            if parts.obs[i].write != NONE {
                obs_by_write.push(i as u32);
            }
        }
        obs_by_write.sort_by(|a, b| {
            let ka = (parts.obs[*a as usize].write, *a);
            let kb = (parts.obs[*b as usize].write, *b);
            ka.cmp(&kb)
        });
        let mut reads_by_target: Vec<u32> = Vec::with_capacity(parts.reads.len());
        for i in 0..parts.reads.len() {
            reads_by_target.push(i as u32);
        }
        reads_by_target.sort_by(|a, b| {
            let ra = &parts.reads[*a as usize];
            let rb = &parts.reads[*b as usize];
            (ra.kind, ra.target, *a).cmp(&(rb.kind, rb.target, *b))
        });
        let mut links_by_repo: Vec<u32> = Vec::with_capacity(parts.links.len());
        for i in 0..parts.links.len() {
            links_by_repo.push(i as u32);
        }
        links_by_repo.sort_by(|a, b| {
            let ka = (parts.links[*a as usize].repo, *a);
            let kb = (parts.links[*b as usize].repo, *b);
            ka.cmp(&kb)
        });

        Ok(Index {
            parts,
            vault_notes,
            vault_authors,
            vault_writes,
            vault_oversize,
            note_obs,
            note_rels,
            note_links,
            write_reads,
            rels_in,
            obs_by_write,
            reads_by_target,
            links_by_repo,
        })
    }

    pub fn parts(&self) -> &Parts {
        &self.parts
    }

    pub fn strings(&self) -> &Strings {
        &self.parts.strings
    }

    pub fn str(&self, id: StrId) -> &str {
        self.parts.strings.get(id)
    }

    pub fn vaults(&self) -> &[VaultRow] {
        &self.parts.vaults
    }

    pub fn notes(&self) -> &[NoteRow] {
        &self.parts.notes
    }

    pub fn obs(&self) -> &[ObsRow] {
        &self.parts.obs
    }

    pub fn rels(&self) -> &[RelRow] {
        &self.parts.rels
    }

    pub fn links(&self) -> &[LinkRow] {
        &self.parts.links
    }

    pub fn authors(&self) -> &[AuthorRow] {
        &self.parts.authors
    }

    pub fn writes(&self) -> &[WriteRow] {
        &self.parts.writes
    }

    pub fn reads(&self) -> &[ReadRow] {
        &self.parts.reads
    }

    pub fn oversize(&self) -> &[OversizeRow] {
        &self.parts.oversize
    }

    fn span(offsets: &[u32], owner: u32) -> (usize, usize) {
        let i = owner as usize;
        match (offsets.get(i), offsets.get(i + 1)) {
            (Some(a), Some(b)) => (*a as usize, *b as usize),
            _ => (0, 0),
        }
    }

    fn slice<'a, T>(rows: &'a [T], offsets: &[u32], owner: u32) -> &'a [T] {
        let (a, b) = Index::span(offsets, owner);
        match rows.get(a..b) {
            Some(rows) => rows,
            None => &[],
        }
    }

    /// The vault with this id, by its place.
    pub fn vault_named(&self, name: &str) -> Option<u32> {
        let id = self.parts.strings.find(name)?;
        let at = lower_bound_by(self.parts.vaults.len(), |i| self.parts.vaults[i].name < id);
        match self.parts.vaults.get(at) {
            Some(v) => {
                if v.name == id {
                    Some(at as u32)
                } else {
                    None
                }
            }
            None => None,
        }
    }

    /// The ids of the notes of a vault: `first..end`.
    pub fn notes_of_vault(&self, vault: u32) -> (u32, u32) {
        let (a, b) = Index::span(&self.vault_notes, vault);
        (a as u32, b as u32)
    }

    pub fn authors_of_vault(&self, vault: u32) -> &[AuthorRow] {
        Index::slice(&self.parts.authors, &self.vault_authors, vault)
    }

    /// The rows of `writes` of a vault: `first..end`.
    pub fn writes_of_vault(&self, vault: u32) -> (u32, u32) {
        let (a, b) = Index::span(&self.vault_writes, vault);
        (a as u32, b as u32)
    }

    pub fn oversize_of_vault(&self, vault: u32) -> &[OversizeRow] {
        Index::slice(&self.parts.oversize, &self.vault_oversize, vault)
    }

    pub fn obs_of_note(&self, note: u32) -> &[ObsRow] {
        Index::slice(&self.parts.obs, &self.note_obs, note)
    }

    pub fn rels_of_note(&self, note: u32) -> &[RelRow] {
        Index::slice(&self.parts.rels, &self.note_rels, note)
    }

    pub fn links_of_note(&self, note: u32) -> &[LinkRow] {
        Index::slice(&self.parts.links, &self.note_links, note)
    }

    pub fn reads_of_write(&self, write: u32) -> &[ReadRow] {
        Index::slice(&self.parts.reads, &self.write_reads, write)
    }

    /// The note of a vault at a path.
    pub fn note_at(&self, vault: u32, path: &str) -> Option<u32> {
        let id = self.parts.strings.find(path)?;
        let (a, b) = Index::span(&self.vault_notes, vault);
        let at = a + lower_bound_by(b - a, |i| self.parts.notes[a + i].path < id);
        if at < b && self.parts.notes[at].path == id {
            Some(at as u32)
        } else {
            None
        }
    }

    /// The write of a vault with an id.
    pub fn write_at(&self, vault: u32, id: &str) -> Option<u32> {
        let id = self.parts.strings.find(id)?;
        let (a, b) = Index::span(&self.vault_writes, vault);
        let at = a + lower_bound_by(b - a, |i| self.parts.writes[a + i].id < id);
        if at < b && self.parts.writes[at].id == id {
            Some(at as u32)
        } else {
            None
        }
    }

    /// The rows of `rels` that point at a note, in (pointing note, line, ord) order.
    pub fn rels_to(&self, note: u32) -> &[u32] {
        let list = &self.rels_in;
        let a = lower_bound_by(list.len(), |i| {
            self.parts.rels[list[i] as usize].to_note < note
        });
        let b = lower_bound_by(list.len(), |i| {
            self.parts.rels[list[i] as usize].to_note <= note
        });
        match list.get(a..b) {
            Some(rows) => rows,
            None => &[],
        }
    }

    /// The rows of `obs` a write wrote, in (note, line) order.
    pub fn obs_of_write(&self, write: u32) -> &[u32] {
        let list = &self.obs_by_write;
        let a = lower_bound_by(list.len(), |i| {
            self.parts.obs[list[i] as usize].write < write
        });
        let b = lower_bound_by(list.len(), |i| {
            self.parts.obs[list[i] as usize].write <= write
        });
        match list.get(a..b) {
            Some(rows) => rows,
            None => &[],
        }
    }

    /// The rows of `reads` of one kind whose target is a string in `from..to` (ids,
    /// which are in string order), in (target, row) order.
    pub fn reads_with_target(&self, kind: ReadKind, from: StrId, to: StrId) -> &[u32] {
        let list = &self.reads_by_target;
        let k = kind.code();
        let a = lower_bound_by(list.len(), |i| {
            let r = &self.parts.reads[list[i] as usize];
            (r.kind, r.target) < (k, from)
        });
        let b = lower_bound_by(list.len(), |i| {
            let r = &self.parts.reads[list[i] as usize];
            (r.kind, r.target) < (k, to)
        });
        if a >= b {
            return &[];
        }
        match list.get(a..b) {
            Some(rows) => rows,
            None => &[],
        }
    }

    /// The rows of `links` into a repository, in (note, line, ord) order.
    pub fn links_into(&self, repo: &str) -> &[u32] {
        let id = match self.parts.strings.find(repo) {
            Some(id) => id,
            None => return &[],
        };
        let list = &self.links_by_repo;
        let a = lower_bound_by(list.len(), |i| self.parts.links[list[i] as usize].repo < id);
        let b = lower_bound_by(list.len(), |i| {
            self.parts.links[list[i] as usize].repo <= id
        });
        match list.get(a..b) {
            Some(rows) => rows,
            None => &[],
        }
    }
}

// ---------------------------------------------------------------------------
// From one form to the other
// ---------------------------------------------------------------------------

/// The strings of the tables, collected and then looked up.
struct Interner {
    seen: std::collections::BTreeSet<String>,
    table: Strings,
}

impl Interner {
    fn add(&mut self, s: &str) {
        if !self.seen.contains(s) {
            self.seen.insert(s.to_string());
        }
    }

    fn add_opt(&mut self, s: &Option<String>) {
        if let Some(s) = s {
            self.add(s);
        }
    }

    fn finish(&mut self) -> Result<(), String> {
        let mut sorted: Vec<String> = Vec::with_capacity(self.seen.len());
        for s in &self.seen {
            sorted.push(s.clone());
        }
        match Strings::from_sorted(&sorted) {
            Some(table) => {
                self.table = table;
                Ok(())
            }
            None => bad("the strings do not fit one table"),
        }
    }

    fn id(&self, s: &str) -> Result<StrId, String> {
        match self.table.find(s) {
            Some(id) => Ok(id),
            None => bad("a string was not collected"),
        }
    }

    fn id_opt(&self, s: &Option<String>) -> Result<StrId, String> {
        match s {
            Some(s) => self.id(s),
            None => Ok(NONE),
        }
    }
}

impl Tables {
    fn collect(&self, names: &mut Interner) {
        for v in &self.vaults {
            names.add(&v.name);
        }
        for n in &self.notes {
            names.add(&n.path);
            names.add(&n.title);
            names.add_opt(&n.type_);
            names.add_opt(&n.author);
        }
        for o in &self.obs {
            names.add(&o.line_id);
            names.add(&o.category);
            names.add_opt(&o.by_date);
            names.add_opt(&o.obs_date);
            names.add_opt(&o.valid_from);
            names.add_opt(&o.valid_to);
            names.add_opt(&o.unsourced);
        }
        for r in &self.rels {
            names.add(&r.type_);
            names.add(&r.target);
            names.add_opt(&r.to_line_id);
            names.add_opt(&r.at);
        }
        for l in &self.links {
            names.add(&l.repo);
            names.add(&l.path);
            names.add_opt(&l.fragment);
            names.add(&l.commit);
            names.add(&l.raw);
        }
        for a in &self.authors {
            names.add(&a.id);
            names.add(&a.actor);
            names.add(&a.chain);
            names.add(&a.owners);
            names.add_opt(&a.model);
            names.add_opt(&a.harness);
        }
        for w in &self.writes {
            names.add(&w.id);
            names.add(&w.author_id);
            names.add(&w.session);
            names.add(&w.note_path);
        }
        for r in &self.reads {
            names.add(&r.target);
            names.add_opt(&r.pin);
            names.add_opt(&r.note_vault);
        }
        for (_, path) in &self.oversize {
            names.add(path);
        }
    }

    /// The sealed form of these rows. The rows must already be in key order and name
    /// each other consistently ([`Index::seal`] says what is wrong otherwise); nothing
    /// is sorted here, so that the order of the rows is the caller's statement.
    pub fn seal(&self) -> Result<Index, String> {
        let mut names = Interner {
            seen: std::collections::BTreeSet::new(),
            table: Strings::default(),
        };
        self.collect(&mut names);
        names.finish()?;

        let mut vault_at: std::collections::BTreeMap<&str, u32> = std::collections::BTreeMap::new();
        let mut vaults = Vec::with_capacity(self.vaults.len());
        for (i, v) in self.vaults.iter().enumerate() {
            vault_at.insert(v.name.as_str(), i as u32);
            vaults.push(VaultRow {
                name: names.id(&v.name)?,
                rejected_authors: v.rejected_authors,
                ignored_writes: v.ignored_writes,
                unreadable: v.unreadable,
                skipped: v.skipped,
            });
        }
        let vault_of = |name: &str| -> Result<u32, String> {
            match vault_at.get(name) {
                Some(i) => Ok(*i),
                None => Err(format!(
                    "a row names the vault {name:?}, which is not listed"
                )),
            }
        };

        let mut notes = Vec::with_capacity(self.notes.len());
        for n in &self.notes {
            notes.push(NoteRow {
                vault: vault_of(&n.vault)?,
                path: names.id(&n.path)?,
                title: names.id(&n.title)?,
                type_: names.id_opt(&n.type_)?,
                layer: layer_code(n.layer),
                author: names.id_opt(&n.author)?,
                checksum: n.checksum,
                lines: n.lines,
                front: n.front,
            });
        }

        let mut authors = Vec::with_capacity(self.authors.len());
        let mut author_at: std::collections::BTreeMap<(u32, &str, u8), u32> =
            std::collections::BTreeMap::new();
        for (i, a) in self.authors.iter().enumerate() {
            let vault = vault_of(&a.vault)?;
            author_at.insert((vault, a.id.as_str(), a.shadow), i as u32);
            authors.push(AuthorRow {
                vault,
                id: names.id(&a.id)?,
                shadow: a.shadow,
                kind: kind_code(a.kind),
                actor: names.id(&a.actor)?,
                chain: names.id(&a.chain)?,
                owners: names.id(&a.owners)?,
                identity_trust: identity_trust_code(a.identity_trust),
                model: names.id_opt(&a.model)?,
                model_trust: trust_code(a.model_trust),
                harness: names.id_opt(&a.harness)?,
                harness_trust: trust_code(a.harness_trust),
                origin: origin_code(a.origin),
            });
        }

        let mut writes = Vec::with_capacity(self.writes.len());
        let mut write_at: std::collections::BTreeMap<(u32, &str), u32> =
            std::collections::BTreeMap::new();
        for (i, w) in self.writes.iter().enumerate() {
            let vault = vault_of(&w.vault)?;
            write_at.insert((vault, w.id.as_str()), i as u32);
            writes.push(WriteRow {
                vault,
                id: names.id(&w.id)?,
                author_id: names.id(&w.author_id)?,
                session: names.id(&w.session)?,
                time: w.time,
                note_path: names.id(&w.note_path)?,
                n_lines: w.n_lines,
            });
        }

        let mut reads = Vec::with_capacity(self.reads.len());
        for r in &self.reads {
            let vault = vault_of(&r.vault)?;
            let write = match write_at.get(&(vault, r.write_id.as_str())) {
                Some(i) => *i,
                None => return bad("a read-set row names a write that is not listed"),
            };
            reads.push(ReadRow {
                write,
                ord: r.ord,
                kind: r.kind.code(),
                target: names.id(&r.target)?,
                pin: names.id_opt(&r.pin)?,
                note_vault: names.id_opt(&r.note_vault)?,
            });
        }

        let mut obs = Vec::with_capacity(self.obs.len());
        for o in &self.obs {
            let vault = match self.notes.get(o.note as usize) {
                Some(n) => vault_of(&n.vault)?,
                None => return bad("obs.note names no note"),
            };
            let author = match author_at.get(&(vault, o.author_id.as_str(), o.author_shadow)) {
                Some(i) => *i,
                None => return bad("an observation names an author that is not listed"),
            };
            let write = match &o.write_id {
                Some(id) => match write_at.get(&(vault, id.as_str())) {
                    Some(i) => *i,
                    None => return bad("an observation names a write that is not listed"),
                },
                None => NONE,
            };
            obs.push(ObsRow {
                note: o.note,
                line: o.line,
                line_id: names.id(&o.line_id)?,
                category: names.id(&o.category)?,
                provenance: provenance_code(o.provenance),
                author,
                by_date: names.id_opt(&o.by_date)?,
                obs_date: names.id_opt(&o.obs_date)?,
                valid_from: names.id_opt(&o.valid_from)?,
                valid_to: names.id_opt(&o.valid_to)?,
                write,
                unsourced: names.id_opt(&o.unsourced)?,
                has_evidence: o.has_evidence,
            });
        }

        let mut rels = Vec::with_capacity(self.rels.len());
        for r in &self.rels {
            rels.push(RelRow {
                note: r.note,
                line: r.line,
                ord: r.ord,
                type_: names.id(&r.type_)?,
                target: names.id(&r.target)?,
                to_note: match r.to_note {
                    Some(n) => n,
                    None => NONE,
                },
                to_line_id: names.id_opt(&r.to_line_id)?,
                at: names.id_opt(&r.at)?,
                line_found: r.line_found,
            });
        }

        let mut links = Vec::with_capacity(self.links.len());
        for l in &self.links {
            links.push(LinkRow {
                note: l.note,
                line: l.line,
                ord: l.ord,
                repo: names.id(&l.repo)?,
                repo_known: l.repo_known,
                path: names.id(&l.path)?,
                fragment: names.id_opt(&l.fragment)?,
                commit: names.id(&l.commit)?,
                raw: names.id(&l.raw)?,
            });
        }

        let mut oversize = Vec::with_capacity(self.oversize.len());
        for (vault, path) in &self.oversize {
            oversize.push(OversizeRow {
                vault: vault_of(vault)?,
                path: names.id(path)?,
            });
        }

        Index::seal(Parts {
            strings: names.table,
            vaults,
            notes,
            obs,
            rels,
            links,
            authors,
            writes,
            reads,
            oversize,
        })
    }
}

impl Index {
    fn opt(&self, id: StrId) -> Option<String> {
        self.parts.strings.opt(id).map(|s| s.to_string())
    }

    fn vault_name(&self, vault: u32) -> String {
        match self.parts.vaults.get(vault as usize) {
            Some(v) => self.str(v.name).to_string(),
            None => String::new(),
        }
    }

    /// The rows with their strings: the inverse of [`Tables::seal`].
    pub fn tables(&self) -> Tables {
        let p = &self.parts;
        let mut t = Tables::default();
        for v in &p.vaults {
            t.vaults.push(TVault {
                name: self.str(v.name).to_string(),
                rejected_authors: v.rejected_authors,
                ignored_writes: v.ignored_writes,
                unreadable: v.unreadable,
                skipped: v.skipped,
            });
        }
        for n in &p.notes {
            t.notes.push(TNote {
                vault: self.vault_name(n.vault),
                path: self.str(n.path).to_string(),
                title: self.str(n.title).to_string(),
                type_: self.opt(n.type_),
                layer: layer_of(n.layer).unwrap_or(Layer::Derived),
                author: self.opt(n.author),
                checksum: n.checksum,
                lines: n.lines,
                front: n.front,
            });
        }
        for o in &p.obs {
            let (author_id, author_shadow) = match p.authors.get(o.author as usize) {
                Some(a) => (self.str(a.id).to_string(), a.shadow),
                None => (String::new(), 0),
            };
            let write_id = match p.writes.get(o.write as usize) {
                Some(w) => Some(self.str(w.id).to_string()),
                None => None,
            };
            t.obs.push(TObs {
                note: o.note,
                line: o.line,
                line_id: self.str(o.line_id).to_string(),
                category: self.str(o.category).to_string(),
                provenance: provenance_of(o.provenance).unwrap_or(None),
                author_id,
                author_shadow,
                by_date: self.opt(o.by_date),
                obs_date: self.opt(o.obs_date),
                valid_from: self.opt(o.valid_from),
                valid_to: self.opt(o.valid_to),
                write_id,
                unsourced: self.opt(o.unsourced),
                has_evidence: o.has_evidence,
            });
        }
        for r in &p.rels {
            t.rels.push(TRel {
                note: r.note,
                line: r.line,
                ord: r.ord,
                type_: self.str(r.type_).to_string(),
                target: self.str(r.target).to_string(),
                to_note: if r.to_note == NONE {
                    None
                } else {
                    Some(r.to_note)
                },
                to_line_id: self.opt(r.to_line_id),
                at: self.opt(r.at),
                line_found: r.line_found,
            });
        }
        for l in &p.links {
            t.links.push(TLink {
                note: l.note,
                line: l.line,
                ord: l.ord,
                repo: self.str(l.repo).to_string(),
                repo_known: l.repo_known,
                path: self.str(l.path).to_string(),
                fragment: self.opt(l.fragment),
                commit: self.str(l.commit).to_string(),
                raw: self.str(l.raw).to_string(),
            });
        }
        for a in &p.authors {
            t.authors.push(TAuthor {
                vault: self.vault_name(a.vault),
                id: self.str(a.id).to_string(),
                shadow: a.shadow,
                kind: kind_of(a.kind).unwrap_or(AuthorKind::Unknown),
                actor: self.str(a.actor).to_string(),
                chain: self.str(a.chain).to_string(),
                owners: self.str(a.owners).to_string(),
                identity_trust: identity_trust_of(a.identity_trust).unwrap_or(IdentityTrust::Local),
                model: self.opt(a.model),
                model_trust: trust_of(a.model_trust).unwrap_or(None),
                harness: self.opt(a.harness),
                harness_trust: trust_of(a.harness_trust).unwrap_or(None),
                origin: origin_of(a.origin).unwrap_or(AuthorOrigin::Implicit),
            });
        }
        for w in &p.writes {
            t.writes.push(TWrite {
                vault: self.vault_name(w.vault),
                id: self.str(w.id).to_string(),
                author_id: self.str(w.author_id).to_string(),
                session: self.str(w.session).to_string(),
                time: w.time,
                note_path: self.str(w.note_path).to_string(),
                n_lines: w.n_lines,
            });
        }
        for r in &p.reads {
            let (vault, write_id) = match p.writes.get(r.write as usize) {
                Some(w) => (self.vault_name(w.vault), self.str(w.id).to_string()),
                None => (String::new(), String::new()),
            };
            t.reads.push(TRead {
                vault,
                write_id,
                ord: r.ord,
                kind: ReadKind::from_code(r.kind).unwrap_or(ReadKind::Tool),
                target: self.str(r.target).to_string(),
                pin: self.opt(r.pin),
                note_vault: self.opt(r.note_vault),
            });
        }
        for o in &p.oversize {
            t.oversize
                .push((self.vault_name(o.vault), self.str(o.path).to_string()));
        }
        t
    }
}
