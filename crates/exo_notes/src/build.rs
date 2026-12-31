//! The index as a function of the vault files, the write logs and the author records:
//! the reference's vault pass (`src/vault/index.rs`, `index_one` and what follows it),
//! without SQLite and without files.
//!
//! [`World`] holds what the pass reads, one vault at a time, and keeps the rows each
//! vault's pass gave. Changing a note parses that note again and runs the pass of its
//! vault again from the parsed notes it kept; [`World::index`] then puts the vaults
//! together. Nothing is carried from the index before, so the result is the result of
//! building everything anew ([`build`]), byte for byte.

use std::collections::{BTreeMap, BTreeSet};

use exo_access::VaultId;
use exo_hash::checksum_to_string;
use exo_vault::parse::parse_text;
use exo_vault::text::split_lines;
use exo_vault::{Layer, Observation, ParsedNote, Stamp};
use exo_write::authors::{UNKNOWN, implicit_author, owners_line, same_fields};
use exo_write::logline::{Entry, ReadEntry, in_write_order};
use exo_write::{Author, Config};

use crate::resolve::Resolver;
use crate::rows::{
    Index, ReadKind, TAuthor, TLink, TNote, TObs, TRead, TRel, TVault, TWrite, Tables,
};

/// A note larger than this is not indexed: it is listed as oversize instead.
pub const MAX_NOTE_BYTES: u64 = 8 * 1024 * 1024;

/// `write_read.ord` of a note named by a read line: this plus its place in the write's
/// read-set, past every row the write's own entry gives.
pub const READ_LINE_ORD: u64 = 1 << 32;

/// Why an index cannot be built from what was given.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum BuildError {
    /// The text is not the canonical id of a vault.
    BadVault(String),
    /// A note path that is empty or holds a NUL.
    BadPath(String),
    /// The same vault, or the same note of a vault, given twice.
    Duplicate(String),
    /// More distinct authors share one id in one vault than a row can number (255).
    TooManyShadows(String),
    /// The rows break a rule of the index; a defect of this crate.
    Rows(String),
}

impl BuildError {
    pub fn message(&self) -> String {
        match self {
            BuildError::BadVault(v) => format!("{v:?} is not a vault id"),
            BuildError::BadPath(p) => format!("{p:?} is not a note path"),
            BuildError::Duplicate(what) => format!("{what} is given twice"),
            BuildError::TooManyShadows(id) => {
                format!("more than 255 different authors share the id {id}")
            }
            BuildError::Rows(why) => format!("the rows are not an index: {why}"),
        }
    }
}

/// What the pass reads of one vault besides its notes: the write log as
/// `exo_write::writelog::read_log` gives it, and the author records as
/// `exo_write::authors::read_records` gives them.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct VaultLog {
    /// The entries, as the log has them. They are put in write order
    /// (`exo_write::logline::in_write_order`) when the log is set.
    pub entries: Vec<Entry>,
    /// The read lines, in file order.
    pub reads: Vec<ReadEntry>,
    /// The valid author records, by id.
    pub records: BTreeMap<String, Author>,
    /// Author records whose id does not match their fields.
    pub rejected_authors: u64,
    /// Log lines that are neither an entry nor a read line.
    pub damaged: u64,
    /// Files and directories that could not be read.
    pub unreadable: u64,
    /// Links and names that are not UTF-8.
    pub skipped: u64,
}

/// One vault, as [`build`] takes it.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct VaultInput {
    /// The vault's id: `org`, `team/<name>`, `person/<name>` or `agent/<name>`.
    pub vault: String,
    /// `(path relative to the vault, bytes)`, in any order.
    pub notes: Vec<(String, Vec<u8>)>,
    pub log: VaultLog,
}

/// A note as the pass keeps it between changes.
#[derive(Clone, Debug)]
struct NoteDoc {
    bytes: Vec<u8>,
    parsed: ParsedNote,
    front: usize,
}

#[derive(Clone, Debug, Default)]
struct VaultState {
    notes: BTreeMap<String, NoteDoc>,
    oversize: BTreeSet<String>,
    log: VaultLog,
    /// The rows of the last pass over this vault; `None` after a change.
    rows: Option<VaultRows>,
}

/// The rows of one vault. Notes are numbered within the vault.
#[derive(Clone, Debug, Default)]
struct VaultRows {
    tables: Tables,
    ignored_writes: u64,
}

/// Everything the index is derived from.
#[derive(Clone, Debug)]
pub struct World<'c> {
    config: &'c Config,
    vaults: BTreeMap<String, VaultState>,
}

// ---------------------------------------------------------------------------
// Authors and validity of a line
// ---------------------------------------------------------------------------

/// The implicit author of a name, unless a record has the very same fields and so the
/// same id: then the record is the author.
fn implicit_or_record(config: &Config, records: &BTreeMap<String, Author>, name: &str) -> Author {
    let implicit = implicit_author(config, name);
    match records.get(&implicit.id) {
        Some(record) => {
            if same_fields(record, &implicit) {
                record.clone()
            } else {
                implicit
            }
        }
        None => implicit,
    }
}

/// The author a line resolves to (contract 4.2): the record its stamp names, else the
/// implicit author of the stamp's name, else of the note's frontmatter `author`, else of
/// `unknown`. The id on a stamp names a record only when the record's actor is the name
/// the stamp names.
pub fn line_author(
    config: &Config,
    records: &BTreeMap<String, Author>,
    stamp: Option<&Stamp>,
    note_author: Option<&str>,
) -> Author {
    match stamp {
        Some(stamp) => {
            if let Some(id) = &stamp.author_id {
                if let Some(record) = records.get(id) {
                    if record.actor_name() == stamp.name {
                        return record.clone();
                    }
                }
            }
            implicit_or_record(config, records, &stamp.name)
        }
        None => {
            let name = match note_author {
                Some(name) => name,
                None => UNKNOWN,
            };
            implicit_or_record(config, records, name)
        }
    }
}

/// `obs.valid_from`: the `@effective` start, else the observation date.
pub fn valid_from(obs: &Observation) -> Option<String> {
    match obs.effective {
        Some((from, _)) => Some(from.first_day()),
        None => match obs.obs_date {
            Some(d) => Some(d.first_day()),
            None => None,
        },
    }
}

/// The `@effective` end of a line, exclusive, if it has one.
pub fn effective_end(obs: &Observation) -> Option<String> {
    match obs.effective {
        Some((_, Some(to))) => Some(to.first_day()),
        _ => None,
    }
}

/// The day from which a line supersedes what it points at: its own start, else the day
/// it was written.
pub fn supersedes_from(obs: &Observation) -> Option<String> {
    match valid_from(obs) {
        Some(day) => Some(day),
        None => match &obs.stamp {
            Some(s) => Some(s.date.first_day()),
            None => None,
        },
    }
}

/// Which entries of the log may be writes that landed, by the checksum chain
/// (the reference's `possible_writes`). `current` gives a note's checksum now.
///
/// Of entries with the same note and `before`, one landed from that state. The one
/// that landed is the one whose `after` the note was found in later: it is the note's
/// checksum now, or the `before` of another entry. When an entry of the group is so
/// witnessed, the ones that are not never landed. Of the rest, an entry followed by
/// another with the same `after` and lines is a write that was retried, and the retry
/// gets the credit.
pub fn possible_writes(entries: &[Entry], current: &BTreeMap<&str, &str>) -> Vec<bool> {
    let mut found: BTreeSet<(&str, &str)> = BTreeSet::new();
    for entry in entries {
        if let Some(before) = &entry.before {
            found.insert((entry.note.as_str(), before.as_str()));
        }
    }
    let mut groups: BTreeMap<(&str, Option<&str>), Vec<usize>> = BTreeMap::new();
    for (i, entry) in entries.iter().enumerate() {
        let key = (entry.note.as_str(), entry.before.as_deref());
        match groups.get_mut(&key) {
            Some(list) => list.push(i),
            None => {
                groups.insert(key, vec![i]);
            }
        }
    }
    let mut possible = vec![false; entries.len()];
    for group in groups.values() {
        let mut seen: Vec<bool> = Vec::with_capacity(group.len());
        let mut any_seen = false;
        for i in group {
            let entry = &entries[*i];
            let witnessed = match &entry.after {
                Some(after) => {
                    current.get(entry.note.as_str()).copied() == Some(after.as_str())
                        || found.contains(&(entry.note.as_str(), after.as_str()))
                }
                None => false,
            };
            if witnessed {
                any_seen = true;
            }
            seen.push(witnessed);
        }
        let mut candidates: Vec<usize> = Vec::new();
        for k in 0..group.len() {
            if seen[k] || !any_seen {
                candidates.push(group[k]);
            }
        }
        for k in 0..candidates.len() {
            let a = &entries[candidates[k]];
            let mut retried = false;
            for j in (k + 1)..candidates.len() {
                let b = &entries[candidates[j]];
                if b.after == a.after && b.lines == a.lines {
                    retried = true;
                }
            }
            possible[candidates[k]] = !retried;
        }
    }
    possible
}

fn author_row(vault: &str, author: &Author, shadow: u8) -> TAuthor {
    TAuthor {
        vault: vault.to_string(),
        id: author.id.clone(),
        shadow,
        kind: author.kind,
        actor: author.actor.clone(),
        chain: author.chain.join(" > "),
        owners: owners_line(&author.chain, &author.owners),
        identity_trust: author.identity_trust,
        model: author.model.clone(),
        model_trust: author.model_trust,
        harness: author.harness.clone(),
        harness_trust: author.harness_trust,
        origin: author.origin,
    }
}

/// The authors of one vault as the pass collects them: the row of each id, and the
/// other authors that share an id with a row.
struct Authors {
    rows: BTreeMap<String, Author>,
    shadows: BTreeMap<String, Vec<Author>>,
}

impl Authors {
    /// Records the author of a line or a note, and says which row of its id it is.
    fn place(&mut self, author: Author) -> Result<u8, BuildError> {
        match self.rows.get(&author.id) {
            None => {
                self.rows.insert(author.id.clone(), author);
                Ok(0)
            }
            Some(row) => {
                if *row == author {
                    return Ok(0);
                }
                let id = author.id.clone();
                if self.shadows.get(&id).is_none() {
                    self.shadows.insert(id.clone(), Vec::new());
                }
                match self.shadows.get_mut(&id) {
                    Some(list) => {
                        for (i, known) in list.iter().enumerate() {
                            if *known == author {
                                return Ok(i as u8 + 1);
                            }
                        }
                        if list.len() >= 255 {
                            return Err(BuildError::TooManyShadows(id));
                        }
                        list.push(author);
                        Ok(list.len() as u8)
                    }
                    None => Ok(0),
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// The pass of one vault
// ---------------------------------------------------------------------------

fn opt_text<T: ToString>(value: Option<T>) -> Option<String> {
    match value {
        Some(v) => Some(v.to_string()),
        None => None,
    }
}

fn link_vault(config: &Config, vault: &str, state: &VaultState) -> Result<VaultRows, BuildError> {
    let log = &state.log;
    let mut paths: Vec<&str> = Vec::with_capacity(state.notes.len());
    let mut docs: Vec<&NoteDoc> = Vec::with_capacity(state.notes.len());
    for (path, doc) in &state.notes {
        paths.push(path.as_str());
        docs.push(doc);
    }

    // The lines each note is said to hold.
    let mut wanted: BTreeMap<&str, BTreeSet<&str>> = BTreeMap::new();
    for entry in &log.entries {
        if wanted.get(entry.note.as_str()).is_none() {
            wanted.insert(entry.note.as_str(), BTreeSet::new());
        }
        if let Some(lines) = wanted.get_mut(entry.note.as_str()) {
            for line in &entry.lines {
                lines.insert(line.trim_end());
            }
        }
    }

    // Notes, in path order; and where each holds the lines the log names.
    let mut resolver = Resolver::new();
    let mut logged: Vec<BTreeMap<String, Vec<u32>>> = Vec::with_capacity(docs.len());
    let mut current: BTreeMap<&str, &str> = BTreeMap::new();
    let mut sums: Vec<String> = Vec::with_capacity(docs.len());
    for doc in &docs {
        sums.push(checksum_to_string(&doc.parsed.checksum));
    }
    for i in 0..docs.len() {
        let doc = docs[i];
        resolver.add(paths[i], &doc.parsed.title);
        current.insert(paths[i], sums[i].as_str());
        let mut held: BTreeMap<String, Vec<u32>> = BTreeMap::new();
        if doc.parsed.layer == Layer::Derived {
            if let Some(wanted) = wanted.get(paths[i]) {
                let text = String::from_utf8_lossy(&doc.bytes);
                let lines = split_lines(&text);
                for (k, line) in lines.iter().enumerate() {
                    let line = line.trim_end();
                    if wanted.contains(line) {
                        match held.get_mut(line) {
                            Some(list) => list.push(k as u32 + 1),
                            None => {
                                held.insert(line.to_string(), vec![k as u32 + 1]);
                            }
                        }
                    }
                }
            }
        }
        logged.push(held);
    }

    // Writes: every entry of which a line is in its note, whose author has a record,
    // and that the checksum chain does not rule out.
    let possible = possible_writes(&log.entries, &current);
    let mut ignored_writes = log.damaged;
    let mut writes: BTreeMap<&str, &Entry> = BTreeMap::new();
    let mut written_by: BTreeMap<(usize, u32), &str> = BTreeMap::new();
    for (i, entry) in log.entries.iter().enumerate() {
        let note = match resolver.by_path(&entry.note) {
            Some(n) => {
                if docs[n].parsed.layer == Layer::Derived {
                    Some(n)
                } else {
                    None
                }
            }
            None => None,
        };
        let mut landed = false;
        if let Some(n) = note {
            if possible[i] {
                for line in &entry.lines {
                    if logged[n].contains_key(line.trim_end()) {
                        landed = true;
                    }
                }
            }
        }
        let note = match note {
            Some(n) => n,
            None => {
                ignored_writes += 1;
                continue;
            }
        };
        if !landed {
            // An abandoned write: the log line was written and the note was not.
            ignored_writes += 1;
            continue;
        }
        if !log.records.contains_key(&entry.author) || writes.contains_key(entry.id.as_str()) {
            ignored_writes += 1;
            continue;
        }
        writes.insert(entry.id.as_str(), entry);
        for line in &entry.lines {
            // The first copy of the line that no earlier write has claimed.
            if let Some(copies) = logged[note].get(line.trim_end()) {
                for n in copies {
                    if !written_by.contains_key(&(note, *n)) {
                        written_by.insert((note, *n), entry.id.as_str());
                        break;
                    }
                }
            }
        }
    }

    // Authors of notes and lines.
    let mut authors = Authors {
        rows: log.records.clone(),
        shadows: BTreeMap::new(),
    };
    let mut obs_authors: Vec<Vec<(String, u8)>> = Vec::with_capacity(docs.len());
    for doc in &docs {
        if let Some(name) = &doc.parsed.author {
            let author = implicit_or_record(config, &log.records, name);
            // The note's author is a row only when its id is free, as in the
            // reference: no line is attributed through it.
            if !authors.rows.contains_key(&author.id) {
                authors.rows.insert(author.id.clone(), author);
            }
        }
        let mut ids = Vec::with_capacity(doc.parsed.observations.len());
        for obs in &doc.parsed.observations {
            let author = line_author(
                config,
                &log.records,
                obs.stamp.as_ref(),
                doc.parsed.author.as_deref(),
            );
            let id = author.id.clone();
            let shadow = authors.place(author)?;
            ids.push((id, shadow));
        }
        obs_authors.push(ids);
    }

    // The line ids each note holds.
    let mut line_ids: Vec<BTreeSet<&str>> = Vec::with_capacity(docs.len());
    for doc in &docs {
        let mut ids = BTreeSet::new();
        for obs in &doc.parsed.observations {
            ids.insert(obs.line_id.as_str());
        }
        line_ids.push(ids);
    }

    // Pointers, resolved; and from the superseding ones, where validity closes.
    let mut closes: BTreeMap<(usize, &str), String> = BTreeMap::new();
    let mut targets: Vec<Vec<(Option<usize>, bool)>> = Vec::with_capacity(docs.len());
    for doc in &docs {
        let mut resolved = Vec::with_capacity(doc.parsed.pointers.len());
        for pointer in &doc.parsed.pointers {
            let is_src = pointer.type_ == "src";
            let mut line_found = false;
            let to = match &pointer.to_line_id {
                Some(id) => {
                    if is_src {
                        resolver.resolve(&pointer.target, true)
                    } else {
                        // Of the notes the name could mean, the first that holds
                        // the line; when none does, the first.
                        let all = resolver.candidates(&pointer.target);
                        let mut holder: Option<usize> = None;
                        for i in &all {
                            if line_ids[*i].contains(id.as_str()) {
                                holder = Some(*i);
                                break;
                            }
                        }
                        line_found = holder.is_some();
                        match holder {
                            Some(i) => Some(i),
                            None => all.first().copied(),
                        }
                    }
                }
                None => resolver.resolve(&pointer.target, is_src),
            };
            resolved.push((to, line_found));
            if pointer.type_ != "supersedes" {
                continue;
            }
            let (to, line_id) = match (to, &pointer.to_line_id) {
                (Some(to), Some(id)) => (to, id.as_str()),
                _ => continue,
            };
            let mut from: Option<String> = None;
            for obs in &doc.parsed.observations {
                if obs.line == pointer.line {
                    from = supersedes_from(obs);
                    break;
                }
            }
            if let Some(from) = from {
                let earlier = match closes.get(&(to, line_id)) {
                    Some(day) => from < *day,
                    None => true,
                };
                if earlier {
                    closes.insert((to, line_id), from);
                }
            }
        }
        targets.push(resolved);
    }

    // Rows.
    let mut t = Tables::default();
    for i in 0..docs.len() {
        let p = &docs[i].parsed;
        let front = if docs[i].front as u64 > p.lines as u64 {
            p.lines
        } else {
            docs[i].front as u32
        };
        t.notes.push(TNote {
            vault: vault.to_string(),
            path: paths[i].to_string(),
            title: p.title.clone(),
            type_: p.type_.clone(),
            layer: p.layer,
            author: p.author.clone(),
            checksum: p.checksum,
            lines: p.lines,
            front,
        });
    }
    for (id, author) in &authors.rows {
        t.authors.push(author_row(vault, author, 0));
        if let Some(list) = authors.shadows.get(id) {
            for (k, shadow) in list.iter().enumerate() {
                t.authors.push(author_row(vault, shadow, k as u8 + 1));
            }
        }
    }
    for entry in writes.values() {
        t.writes.push(TWrite {
            vault: vault.to_string(),
            id: entry.id.clone(),
            author_id: entry.author.clone(),
            session: entry.session.clone(),
            time: entry.time,
            note_path: entry.note.clone(),
            n_lines: if entry.lines.len() > u32::MAX as usize {
                u32::MAX
            } else {
                entry.lines.len() as u32
            },
        });
        let set = &entry.served;
        let mut ord: u64 = 0;
        for anchor in &set.code {
            t.reads.push(read_row(
                vault,
                entry,
                ord,
                ReadKind::Code,
                anchor,
                None,
                None,
            ));
            ord += 1;
        }
        for anchor in &set.commits {
            t.reads.push(read_row(
                vault,
                entry,
                ord,
                ReadKind::Commit,
                anchor,
                None,
                None,
            ));
            ord += 1;
        }
        for note in &set.notes {
            // A version 1 entry names notes of its own vault only.
            let of = if note.vault.is_empty() {
                vault
            } else {
                note.vault.as_str()
            };
            t.reads.push(read_row(
                vault,
                entry,
                ord,
                ReadKind::Note,
                &note.path,
                Some(note.checksum.clone()),
                Some(of.to_string()),
            ));
            ord += 1;
        }
        for (tool, n) in &set.tools {
            t.reads.push(read_row(
                vault,
                entry,
                ord,
                ReadKind::Tool,
                tool,
                Some(n.to_string()),
                None,
            ));
            ord += 1;
        }
    }
    for i in 0..docs.len() {
        let p = &docs[i].parsed;
        for (k, obs) in p.observations.iter().enumerate() {
            let valid_to = match effective_end(obs) {
                Some(day) => Some(day),
                None => closes.get(&(i, obs.line_id.as_str())).cloned(),
            };
            let (author_id, author_shadow) = obs_authors[i][k].clone();
            t.obs.push(TObs {
                note: i as u32,
                line: obs.line,
                line_id: obs.line_id.clone(),
                category: obs.category.clone(),
                provenance: obs.provenance,
                author_id,
                author_shadow,
                by_date: match &obs.stamp {
                    Some(s) => Some(s.date.to_string()),
                    None => None,
                },
                obs_date: opt_text(obs.obs_date),
                valid_from: valid_from(obs),
                valid_to,
                write_id: match written_by.get(&(i, obs.line)) {
                    Some(id) => Some(id.to_string()),
                    None => None,
                },
                unsourced: obs.unsourced.clone(),
                has_evidence: obs.has_evidence,
            });
        }
        for (k, pointer) in p.pointers.iter().enumerate() {
            let (to, line_found) = targets[i][k];
            t.rels.push(TRel {
                note: i as u32,
                line: pointer.line,
                ord: pointer.ord,
                type_: pointer.type_.clone(),
                target: pointer.target.clone(),
                to_note: match to {
                    Some(n) => Some(n as u32),
                    None => None,
                },
                to_line_id: pointer.to_line_id.clone(),
                at: pointer.at.clone(),
                line_found,
            });
        }
        for (line, ord, anchor) in &p.anchors {
            t.links.push(TLink {
                note: i as u32,
                line: *line,
                ord: *ord,
                repo: anchor.repo.clone(),
                repo_known: anchor.repo_known,
                path: anchor.path.clone(),
                fragment: match &anchor.fragment {
                    Some(f) => Some(f.as_text()),
                    None => None,
                },
                commit: anchor.commit.clone(),
                raw: anchor.raw.clone(),
            });
        }
    }
    for path in &state.oversize {
        t.oversize.push((vault.to_string(), path.clone()));
    }
    Ok(VaultRows {
        tables: t,
        ignored_writes,
    })
}

fn read_row(
    vault: &str,
    entry: &Entry,
    ord: u64,
    kind: ReadKind,
    target: &str,
    pin: Option<String>,
    note_vault: Option<String>,
) -> TRead {
    TRead {
        vault: vault.to_string(),
        write_id: entry.id.clone(),
        ord,
        kind,
        target: target.to_string(),
        pin,
        note_vault,
    }
}

// ---------------------------------------------------------------------------
// The world
// ---------------------------------------------------------------------------

fn check_vault(vault: &str) -> Result<(), BuildError> {
    match VaultId::parse(vault) {
        Ok(id) => {
            if id.to_string() == vault {
                Ok(())
            } else {
                Err(BuildError::BadVault(vault.to_string()))
            }
        }
        Err(_) => Err(BuildError::BadVault(vault.to_string())),
    }
}

/// The order of read-set rows: (vault, write, ord), then the vault of the note, with
/// the rows that name no vault last.
fn read_order(a: &TRead, b: &TRead) -> std::cmp::Ordering {
    let ka = (
        &a.vault,
        &a.write_id,
        a.ord,
        a.note_vault.is_none(),
        &a.note_vault,
    );
    let kb = (
        &b.vault,
        &b.write_id,
        b.ord,
        b.note_vault.is_none(),
        &b.note_vault,
    );
    ka.cmp(&kb)
}

impl<'c> World<'c> {
    /// An empty world. `config` gives the repository ids that split anchors, and the
    /// kinds of implicit authors.
    pub fn new(config: &'c Config) -> World<'c> {
        World {
            config,
            vaults: BTreeMap::new(),
        }
    }

    pub fn config(&self) -> &'c Config {
        self.config
    }

    /// Makes a vault known, with no notes and no log, unless it already is.
    pub fn add_vault(&mut self, vault: &str) -> Result<(), BuildError> {
        check_vault(vault)?;
        if !self.vaults.contains_key(vault) {
            self.vaults.insert(vault.to_string(), VaultState::default());
        }
        Ok(())
    }

    /// Forgets a vault and everything in it.
    pub fn remove_vault(&mut self, vault: &str) {
        self.vaults.remove(vault);
    }

    pub fn has_vault(&self, vault: &str) -> bool {
        self.vaults.contains_key(vault)
    }

    /// The vaults known, in id order.
    pub fn vault_names(&self) -> Vec<String> {
        let mut out = Vec::with_capacity(self.vaults.len());
        for name in self.vaults.keys() {
            out.push(name.clone());
        }
        out
    }

    /// Sets a note to these bytes, replacing what the world held at that path. A note
    /// over [`MAX_NOTE_BYTES`] is listed as oversize and has no rows.
    pub fn set_note(&mut self, vault: &str, path: &str, bytes: Vec<u8>) -> Result<(), BuildError> {
        if path.is_empty() || path.contains('\0') {
            return Err(BuildError::BadPath(path.to_string()));
        }
        self.add_vault(vault)?;
        let repo_ids = self.config.repo_id_refs();
        let state = match self.vaults.get_mut(vault) {
            Some(state) => state,
            None => return Ok(()),
        };
        state.rows = None;
        if bytes.len() as u64 > MAX_NOTE_BYTES {
            state.notes.remove(path);
            state.oversize.insert(path.to_string());
            return Ok(());
        }
        state.oversize.remove(path);
        let text = String::from_utf8_lossy(&bytes);
        let (parsed, front) = parse_text(path, &text, &bytes, &repo_ids);
        state.notes.insert(
            path.to_string(),
            NoteDoc {
                bytes,
                parsed,
                front,
            },
        );
        Ok(())
    }

    /// Lists a note as over the size limit without holding its bytes.
    pub fn set_oversize(&mut self, vault: &str, path: &str) -> Result<(), BuildError> {
        if path.is_empty() || path.contains('\0') {
            return Err(BuildError::BadPath(path.to_string()));
        }
        self.add_vault(vault)?;
        if let Some(state) = self.vaults.get_mut(vault) {
            state.rows = None;
            state.notes.remove(path);
            state.oversize.insert(path.to_string());
        }
        Ok(())
    }

    /// Forgets a note. True when the world held it.
    pub fn remove_note(&mut self, vault: &str, path: &str) -> bool {
        match self.vaults.get_mut(vault) {
            Some(state) => {
                let was = state.notes.remove(path).is_some();
                let big = state.oversize.remove(path);
                if was || big {
                    state.rows = None;
                }
                was || big
            }
            None => false,
        }
    }

    /// Sets the log and the author records of a vault.
    pub fn set_log(&mut self, vault: &str, mut log: VaultLog) -> Result<(), BuildError> {
        self.add_vault(vault)?;
        log.entries = in_write_order(log.entries);
        if let Some(state) = self.vaults.get_mut(vault) {
            state.log = log;
            state.rows = None;
        }
        Ok(())
    }

    /// The bytes of a note, as the world holds them.
    pub fn note_bytes(&self, vault: &str, path: &str) -> Option<&[u8]> {
        match self.vaults.get(vault) {
            Some(state) => match state.notes.get(path) {
                Some(doc) => Some(&doc.bytes),
                None => None,
            },
            None => None,
        }
    }

    /// `(vault, path, bytes)` of every indexed note, in the order of their ids.
    pub fn documents(&self) -> Vec<(&str, &str, &[u8])> {
        let mut out = Vec::new();
        for (vault, state) in &self.vaults {
            for (path, doc) in &state.notes {
                out.push((vault.as_str(), path.as_str(), doc.bytes.as_slice()));
            }
        }
        out
    }

    /// The title and the lines of frontmatter of every indexed note, in the order of
    /// their ids: with [`World::documents`], what the word index is made from.
    pub fn titles(&self) -> Vec<(&str, usize)> {
        let mut out = Vec::new();
        for state in self.vaults.values() {
            for doc in state.notes.values() {
                out.push((doc.parsed.title.as_str(), doc.front));
            }
        }
        out
    }

    /// The rows of everything the world holds. Runs the pass of each vault that
    /// changed since the last call, and puts the vaults together.
    pub fn tables(&mut self) -> Result<Tables, BuildError> {
        let config = self.config;
        for (name, state) in self.vaults.iter_mut() {
            if state.rows.is_none() {
                let rows = link_vault(config, name, state)?;
                state.rows = Some(rows);
            }
        }
        let mut t = Tables::default();
        let mut known_writes: BTreeSet<(&str, &str)> = BTreeSet::new();
        for (name, state) in &self.vaults {
            let rows = match &state.rows {
                Some(rows) => rows,
                None => continue,
            };
            let first = t.notes.len() as u32;
            t.vaults.push(TVault {
                name: name.clone(),
                rejected_authors: state.log.rejected_authors,
                ignored_writes: rows.ignored_writes,
                unreadable: state.log.unreadable,
                skipped: state.log.skipped,
            });
            let v = &rows.tables;
            for n in &v.notes {
                t.notes.push(n.clone());
            }
            for o in &v.obs {
                let mut o = o.clone();
                o.note += first;
                t.obs.push(o);
            }
            for r in &v.rels {
                let mut r = r.clone();
                r.note += first;
                r.to_note = match r.to_note {
                    Some(n) => Some(n + first),
                    None => None,
                };
                t.rels.push(r);
            }
            for l in &v.links {
                let mut l = l.clone();
                l.note += first;
                t.links.push(l);
            }
            for a in &v.authors {
                t.authors.push(a.clone());
            }
            for w in &v.writes {
                known_writes.insert((name.as_str(), w.id.as_str()));
                t.writes.push(w.clone());
            }
            for r in &v.reads {
                t.reads.push(r.clone());
            }
            for o in &v.oversize {
                t.oversize.push(o.clone());
            }
        }

        // The notes of a write's read-set that its own log left out, from the logs of
        // their vaults (contract 5.2, 7.5): rows of the write, as if its entry named
        // them. A line whose write is not indexed adds nothing. Of two lines of one
        // vault that give a note the same place, the first in file order counts.
        let mut seen: BTreeSet<(String, String, u64, String)> = BTreeSet::new();
        for (holder, state) in &self.vaults {
            for read in &state.log.reads {
                if read.vault == *holder {
                    continue;
                }
                if !known_writes.contains(&(read.vault.as_str(), read.write.as_str())) {
                    continue;
                }
                for (at, path, checksum) in &read.notes {
                    if *at > i64::MAX as u64 {
                        continue;
                    }
                    let ord = match READ_LINE_ORD.checked_add(*at) {
                        Some(ord) => {
                            if ord > i64::MAX as u64 {
                                i64::MAX as u64
                            } else {
                                ord
                            }
                        }
                        None => i64::MAX as u64,
                    };
                    let key = (read.vault.clone(), read.write.clone(), ord, holder.clone());
                    if seen.contains(&key) {
                        continue;
                    }
                    seen.insert(key);
                    t.reads.push(TRead {
                        vault: read.vault.clone(),
                        write_id: read.write.clone(),
                        ord,
                        kind: ReadKind::Note,
                        target: path.clone(),
                        pin: Some(checksum.clone()),
                        note_vault: Some(holder.clone()),
                    });
                }
            }
        }
        t.reads.sort_by(read_order);
        // An entry's own row and a read line of the same vault may name one place.
        let mut reads: Vec<TRead> = Vec::with_capacity(t.reads.len());
        for row in t.reads {
            let same = match reads.last() {
                Some(last) => {
                    last.vault == row.vault
                        && last.write_id == row.write_id
                        && last.ord == row.ord
                        && last.note_vault == row.note_vault
                }
                None => false,
            };
            if !same {
                reads.push(row);
            }
        }
        t.reads = reads;
        Ok(t)
    }

    /// The index of everything the world holds.
    pub fn index(&mut self) -> Result<Index, BuildError> {
        let tables = self.tables()?;
        match tables.seal() {
            Ok(index) => Ok(index),
            Err(why) => Err(BuildError::Rows(why)),
        }
    }
}

/// The index of `vaults`, given in any order with their notes in any order.
pub fn build(config: &Config, vaults: &[VaultInput]) -> Result<Index, BuildError> {
    let mut world = World::new(config);
    load(&mut world, vaults)?;
    world.index()
}

/// Puts `vaults` into an empty world; an error when a vault or a note is given twice.
pub fn load(world: &mut World<'_>, vaults: &[VaultInput]) -> Result<(), BuildError> {
    for input in vaults {
        if world.has_vault(&input.vault) {
            return Err(BuildError::Duplicate(format!("vault {}", input.vault)));
        }
        world.add_vault(&input.vault)?;
        world.set_log(&input.vault, input.log.clone())?;
        let mut seen: BTreeSet<&str> = BTreeSet::new();
        for (path, bytes) in &input.notes {
            if seen.contains(path.as_str()) {
                return Err(BuildError::Duplicate(format!(
                    "note {path:?} of vault {}",
                    input.vault
                )));
            }
            seen.insert(path.as_str());
            world.set_note(&input.vault, path, bytes.clone())?;
        }
    }
    Ok(())
}
