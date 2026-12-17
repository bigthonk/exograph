//! The vault pass of the indexer: rebuilds `note`, `note_text`, `author`, `write`,
//! `write_read`, `obs`, `rel` and `link` from the files of the vault.
//!
//! Every pass is a full rebuild in path order, so the rows are a function of the files,
//! the config and the indexed heads, and of nothing else (contract rule 2).

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::{Path, PathBuf};

use rusqlite::Connection;

use super::authors::{self, UNKNOWN, implicit_author};
use super::drift::{DriftEngine, ExtractFn};
use super::parse::{self, file_stem, split_lines};
use super::writelog::{self, Entry};
use super::{Layer, Observation, ParsedNote, Stamp, VaultStats};
use crate::error::{Error, Result};
use crate::mcp::types::{Author, DriftState};
use crate::store::{Config, Root, catalog_repo_id, meta_set};
use crate::util::{Oid, hex_decode};

/// A note larger than this is not read. It is counted in [`IndexReport::skipped_files`].
pub(crate) const MAX_NOTE_BYTES: u64 = 8 * 1024 * 1024;

/// Catalog `meta` keys this module adds beside the four counts of `status`.
pub const META_REJECTED_AUTHORS: &str = "vault_rejected_authors";
pub const META_IGNORED_WRITES: &str = "vault_ignored_writes";
pub const META_SKIPPED_FILES: &str = "vault_skipped_files";
/// Prefix of the catalog `meta` key that holds the counts of one vault's pass:
/// `vault_stats:<vault id>`, valued `notes lines defects drifted rejected_authors
/// oversize unreadable`.
pub const META_VAULT_STATS_PREFIX: &str = "vault_stats:";

/// What the last vault pass left out, from the catalog's `meta` rows.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct IndexReport {
    /// Author records whose id does not match their fields (contract 5.1).
    pub rejected_authors: u64,
    /// Write-log entries that are not in the index: abandoned writes (none of their
    /// lines is in the note), damaged lines, and entries that name an author with no
    /// valid record.
    pub ignored_writes: u64,
    /// Files and directories that were not read: symbolic links, names that are not
    /// UTF-8, and notes over the size limit.
    pub skipped_files: u64,
}

/// Reads [`IndexReport`] from the catalog; all zero before the first vault pass.
pub fn index_report(catalog: &Connection) -> Result<IndexReport> {
    Ok(IndexReport {
        rejected_authors: crate::store::meta_count(catalog, META_REJECTED_AUTHORS)?,
        ignored_writes: crate::store::meta_count(catalog, META_IGNORED_WRITES)?,
        skipped_files: crate::store::meta_count(catalog, META_SKIPPED_FILES)?,
    })
}

// ---------------------------------------------------------------------------
// Walking the vault
// ---------------------------------------------------------------------------

/// A Markdown file of the vault.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct NoteFile {
    /// Path relative to the vault, `/`-separated.
    pub rel: String,
    pub abs: PathBuf,
}

/// Every `*.md` file under `vault`, in path order, outside directories whose name starts
/// with a dot. Symbolic links are not followed, so nothing outside the vault is ever
/// read; they and names that are not UTF-8 are counted in the second value. A directory
/// that cannot be listed is left out ([`Walk::unreadable`]). A missing directory is an
/// empty vault.
pub(crate) fn walk_notes(vault: &Path) -> Result<(Vec<NoteFile>, u64)> {
    let walk = walk_from(vault.to_path_buf(), String::new());
    Ok((walk.files, walk.skipped))
}

/// What a walk of a vault found.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct Walk {
    /// The notes, in path order.
    pub files: Vec<NoteFile>,
    /// Symbolic links and names that are not UTF-8.
    pub skipped: u64,
    /// Directories that could not be listed, and entries whose kind could not be told:
    /// left out with everything under them, so that one of them does not stop the
    /// index of every vault.
    pub unreadable: u64,
}

/// The notes under `sources/` only, with the same rules and the same paths as
/// [`walk_notes`] gives them.
///
/// The directory is the entry of the vault whose name on disk is exactly `sources`. On a
/// file system that folds names, `<vault>/sources` also opens a directory spelled
/// another way (`ſources`), whose notes are derived and must not count as sources.
pub(crate) fn walk_sources(vault: &Path) -> Result<Vec<NoteFile>> {
    let entries = match std::fs::read_dir(vault) {
        Ok(entries) => entries,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(Error::io(format!("list {}", vault.display()), e)),
    };
    for entry in entries.flatten() {
        // A link in place of the directory is not followed, as in the full walk.
        if entry.file_name() == "sources" && entry.file_type().is_ok_and(|t| t.is_dir()) {
            return Ok(walk_from(entry.path(), "sources/".to_string()).files);
        }
    }
    Ok(Vec::new())
}

fn walk_from(start: PathBuf, prefix: String) -> Walk {
    let mut walk = Walk::default();
    let mut pending: Vec<(PathBuf, String)> = vec![(start, prefix)];
    while let Some((dir, prefix)) = pending.pop() {
        let entries = match crate::util::read_dir_entered(&dir) {
            Ok(entries) => entries,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(_) => {
                walk.unreadable += 1;
                continue;
            }
        };
        for entry in entries {
            let Some((entry, kind)) = entry
                .ok()
                .and_then(|entry| entry.file_type().ok().map(|kind| (entry, kind)))
            else {
                walk.unreadable += 1;
                continue;
            };
            let Ok(name) = entry.file_name().into_string() else {
                walk.skipped += 1;
                continue;
            };
            if kind.is_dir() {
                if !name.starts_with('.') {
                    pending.push((entry.path(), format!("{prefix}{name}/")));
                }
            } else if kind.is_symlink() {
                if !name.starts_with('.') {
                    walk.skipped += 1;
                }
            } else if kind.is_file() && name.ends_with(".md") {
                walk.files.push(NoteFile {
                    rel: format!("{prefix}{name}"),
                    abs: entry.path(),
                });
            }
        }
    }
    walk.files.sort_by(|a, b| a.rel.cmp(&b.rel));
    walk
}

// ---------------------------------------------------------------------------
// Resolving link targets to notes
// ---------------------------------------------------------------------------

/// Resolves the target of a wiki-link to a note.
///
/// A target names a note by, in this order: its vault path; its vault path without
/// `.md`; its title; its file name without `.md`. Where several notes share a title or
/// a file name, the first in path order is meant. A target with a `#heading` that names
/// nothing is tried again without it.
#[derive(Clone, Debug, Default)]
pub(crate) struct Resolver {
    paths: Vec<String>,
    layers: Vec<Layer>,
    by_path: HashMap<String, usize>,
    by_title: HashMap<String, Vec<usize>>,
    by_stem: HashMap<String, Vec<usize>>,
}

impl Resolver {
    /// Adds a note. Notes must be added in path order.
    pub fn add(&mut self, path: &str, title: &str) -> usize {
        let i = self.paths.len();
        self.paths.push(path.to_string());
        self.layers.push(Layer::of_path(path));
        self.by_path.insert(path.to_string(), i);
        self.by_title.entry(title.to_string()).or_default().push(i);
        self.by_stem
            .entry(file_stem(path).to_string())
            .or_default()
            .push(i);
        i
    }

    pub fn path(&self, i: usize) -> &str {
        &self.paths[i]
    }

    pub fn layer(&self, i: usize) -> Layer {
        self.layers[i]
    }

    pub fn by_path(&self, path: &str) -> Option<usize> {
        self.by_path.get(path).copied()
    }

    /// Every note with this title, in path order.
    pub fn titled(&self, title: &str) -> &[usize] {
        self.by_title.get(title).map_or(&[], Vec::as_slice)
    }

    /// Every note whose title is `title` when case is ignored, in path order.
    pub fn titled_ignoring_case(&self, title: &str) -> Vec<usize> {
        let wanted = title.to_lowercase();
        let mut found: Vec<usize> = self
            .by_title
            .iter()
            .filter(|(known, _)| known.to_lowercase() == wanted)
            .flat_map(|(_, notes)| notes.iter().copied())
            .collect();
        found.sort_unstable();
        found
    }

    fn find(&self, target: &str, accept: &dyn Fn(usize) -> bool) -> Option<usize> {
        let one = |i: Option<&usize>| i.copied().filter(|i| accept(*i));
        let first = |list: Option<&Vec<usize>>| list?.iter().copied().find(|i| accept(*i));
        one(self.by_path.get(target))
            .or_else(|| one(self.by_path.get(&format!("{target}.md"))))
            .or_else(|| first(self.by_title.get(target)))
            .or_else(|| first(self.by_stem.get(target)))
    }

    /// Every note a target could name, by the first of the four ways that names any:
    /// one note for a path, every note of that title or file name otherwise, in path
    /// order.
    pub fn candidates(&self, target: &str) -> Vec<usize> {
        let target = target.trim();
        let target = target.strip_prefix("./").unwrap_or(target);
        let target = target.strip_prefix('/').unwrap_or(target);
        let attempt = |t: &str| -> Vec<usize> {
            if let Some(i) = self.by_path.get(t) {
                return vec![*i];
            }
            if let Some(i) = self.by_path.get(&format!("{t}.md")) {
                return vec![*i];
            }
            self.by_title
                .get(t)
                .or_else(|| self.by_stem.get(t))
                .cloned()
                .unwrap_or_default()
        };
        let found = attempt(target);
        if !found.is_empty() {
            return found;
        }
        match target.split_once('#') {
            Some((before, _)) if !before.trim().is_empty() => attempt(before.trim()),
            _ => Vec::new(),
        }
    }

    /// The note a pointer at one line means (`[[Title#^<line id>]]`): of the notes the
    /// name could mean, the first that `holds` the line; when none does, the first, as
    /// [`Resolver::resolve`] gives it. A note that only shares the title of the note
    /// pointed at therefore never takes its pointers.
    pub fn resolve_line(&self, target: &str, holds: &dyn Fn(usize) -> bool) -> Option<usize> {
        let all = self.candidates(target);
        all.iter()
            .copied()
            .find(|i| holds(*i))
            .or_else(|| all.first().copied())
    }

    /// The note a target names. With `prefer_sources`, as for a `src:` citation, a note
    /// under `sources/` is preferred over a derived note of the same name.
    pub fn resolve(&self, target: &str, prefer_sources: bool) -> Option<usize> {
        let target = target.trim();
        let target = target.strip_prefix("./").unwrap_or(target);
        let target = target.strip_prefix('/').unwrap_or(target);
        let attempt = |t: &str| {
            if prefer_sources {
                self.find(t, &|i| self.layers[i] == Layer::Source)
                    .or_else(|| self.find(t, &|_| true))
            } else {
                self.find(t, &|_| true)
            }
        };
        attempt(target).or_else(|| {
            let (before, _) = target.split_once('#')?;
            let before = before.trim();
            (!before.is_empty()).then(|| attempt(before)).flatten()
        })
    }
}

// ---------------------------------------------------------------------------
// Authors and validity of a line
// ---------------------------------------------------------------------------

/// The author a line resolves to (contract 4.2): the record its stamp names, else the
/// implicit author of the stamp's name, else of the note's frontmatter `author`, else of
/// `unknown`. A stamp whose id has no valid record is read as a legacy stamp.
pub(crate) fn line_author(
    config: &Config,
    records: &BTreeMap<String, Author>,
    stamp: Option<&Stamp>,
    note_author: Option<&str>,
) -> Author {
    if let Some(stamp) = stamp {
        // The id on a stamp names a record only when the record's actor is the name
        // the stamp names: an id is eight hex digits and can be made to collide, and a
        // record of somebody else must not take the line.
        if let Some(record) = stamp
            .author_id
            .as_ref()
            .and_then(|id| records.get(id))
            .filter(|record| record.actor_name() == stamp.name)
        {
            return record.clone();
        }
        return implicit_or_record(config, records, &stamp.name);
    }
    implicit_or_record(config, records, note_author.unwrap_or(UNKNOWN))
}

/// The implicit author of a name, unless a record has the very same fields and so the
/// same id: then the record is the author. A record that only shares the id is another
/// author, and the implicit one stands.
fn implicit_or_record(config: &Config, records: &BTreeMap<String, Author>, name: &str) -> Author {
    let implicit = implicit_author(config, name);
    match records.get(&implicit.id) {
        Some(record) if super::authors::same_fields(record, &implicit) => record.clone(),
        _ => implicit,
    }
}

/// `obs.valid_from`: the `@effective` start, else the observation date.
pub(crate) fn valid_from(obs: &Observation) -> Option<String> {
    match obs.effective {
        Some((from, _)) => Some(from.first_day()),
        None => obs.obs_date.map(|d| d.first_day()),
    }
}

/// The `@effective` end of a line, exclusive, if it has one.
pub(crate) fn effective_end(obs: &Observation) -> Option<String> {
    obs.effective
        .and_then(|(_, to)| to)
        .map(|to| to.first_day())
}

/// The day from which a line supersedes what it points at: its own start, else the day
/// it was written.
fn supersedes_from(obs: &Observation) -> Option<String> {
    valid_from(obs).or_else(|| obs.stamp.as_ref().map(|s| s.date.first_day()))
}

/// The bytes stored in `link.commit_oid`: the full id when it is known, else the digits
/// as written (padded with a zero to whole bytes), which is then a prefix of the id.
pub(crate) fn commit_bytes(resolved: Option<&Oid>, written: &str) -> Vec<u8> {
    if let Some(oid) = resolved {
        return oid.as_bytes().to_vec();
    }
    let mut hex = written.to_string();
    if hex.len() % 2 == 1 {
        hex.push('0');
    }
    hex_decode(&hex).unwrap_or_default()
}

// ---------------------------------------------------------------------------
// The pass
// ---------------------------------------------------------------------------

struct IndexedNote {
    parsed: ParsedNote,
    /// For each line the write log names: the line numbers at which the note holds it.
    logged: HashMap<String, Vec<u32>>,
}

/// What the pass of one vault left out, and the read lines it found, which belong to
/// writes of other vaults and are joined once every vault is in.
#[derive(Default)]
struct Left {
    rejected_authors: u64,
    ignored_writes: u64,
    skipped_files: u64,
    /// `(place in holders of the vault whose log holds the line, the line)`, in vault
    /// and file order.
    reads: Vec<(usize, writelog::ReadEntry)>,
    /// The ids of the vaults whose logs hold read lines.
    holders: Vec<String>,
    /// What the read lines of every vault may still be charged.
    read_budget: writelog::ReadBudget,
}

/// `write_read.ord` of a note named by a read line: this plus its place in the write's
/// read-set, past every row the write's own entry gives.
const READ_LINE_ORD: i64 = 1 << 32;

pub(crate) fn index_vault_impl(
    catalog: &Connection,
    root: &Root,
    extract: ExtractFn<'_>,
) -> Result<VaultStats> {
    catalog.execute_batch(
        "DELETE FROM link; DELETE FROM rel; DELETE FROM obs; DELETE FROM write_read;
         DELETE FROM \"write\"; DELETE FROM author; DELETE FROM note;
         INSERT INTO note_text (note_text) VALUES ('delete-all');",
    )?;
    catalog.execute(
        "DELETE FROM meta WHERE key >= ?1 AND key < ?2",
        (
            META_VAULT_STATS_PREFIX,
            format!("{META_VAULT_STATS_PREFIX}\u{10ffff}"),
        ),
    )?;

    // Every vault, in id order, and in each its notes in path order: note ids follow
    // (vault, path), whatever order the directories were listed in (contract rule 2).
    let (vaults, skipped_vaults) = root.vaults_on_disk();
    let mut left = Left {
        skipped_files: skipped_vaults,
        ..Left::default()
    };
    let mut total = VaultStats::default();
    // A kind's directory that cannot be listed (`vaults/person`) hides every vault in
    // it. It is counted once in the pass's total, and once for each vault of that kind
    // the config gives a reader, so that each of their readers sees it in `status`.
    let unlistable = root.unlistable_kinds();
    if !unlistable.is_empty() {
        for id in configured_vaults(&root.config) {
            if unlistable.contains(&id.kind()) {
                meta_set(
                    catalog,
                    &format!("{META_VAULT_STATS_PREFIX}{id}"),
                    "0 0 0 0 0 0 1",
                )?;
            }
        }
        total.unreadable += unlistable.len() as u64;
    }
    let mut next_id: i64 = 1;
    let mut engine = DriftEngine::new(root, extract);
    for (id, _) in &vaults {
        let Some(one) = root.for_vault(id) else {
            continue;
        };
        let stats = index_one(
            catalog,
            &one,
            &id.to_string(),
            &mut next_id,
            &mut engine,
            &mut left,
        )?;
        meta_set(
            catalog,
            &format!("{META_VAULT_STATS_PREFIX}{id}"),
            &format!(
                "{} {} {} {} {} {} {}",
                stats.notes,
                stats.lines,
                stats.defects,
                stats.drifted,
                stats.rejected_authors,
                stats.oversize,
                stats.unreadable
            ),
        )?;
        total.notes += stats.notes;
        total.lines += stats.lines;
        total.defects += stats.defects;
        total.drifted += stats.drifted;
        total.rejected_authors += stats.rejected_authors;
        total.oversize += stats.oversize;
        total.unreadable += stats.unreadable;
    }

    // The notes of a write's read-set that its own log left out, from the logs of
    // their vaults (contract 5.2, 7.5): rows of the write, as if its entry named them.
    // A line whose write is not indexed (abandoned, or never logged) adds nothing; of
    // two that give a note the same place, the first in vault and file order counts.
    {
        let mut insert = catalog.prepare(
            "INSERT OR IGNORE INTO write_read (vault, write_id, ord, kind, target, pin, note_vault)
             SELECT ?1, ?2, ?3, 'note', ?4, ?5, ?6
             WHERE EXISTS (SELECT 1 FROM \"write\" WHERE vault = ?1 AND id = ?2)",
        )?;
        for (holder, read) in &left.reads {
            let of = &left.holders[*holder];
            if read.vault == *of {
                continue;
            }
            for (at, path, checksum) in &read.notes {
                let Ok(at) = i64::try_from(*at) else {
                    continue;
                };
                insert.execute((
                    &read.vault,
                    &read.write,
                    READ_LINE_ORD.saturating_add(at),
                    path,
                    checksum,
                    of,
                ))?;
            }
        }
    }

    meta_set(
        catalog,
        META_REJECTED_AUTHORS,
        &left.rejected_authors.to_string(),
    )?;
    meta_set(
        catalog,
        META_IGNORED_WRITES,
        &left.ignored_writes.to_string(),
    )?;
    meta_set(catalog, META_SKIPPED_FILES, &left.skipped_files.to_string())?;
    Ok(total)
}

/// Every vault some identity of the config reads (contract 7.3).
fn configured_vaults(config: &crate::store::Config) -> BTreeSet<crate::access::VaultId> {
    use crate::access::{Chain, Identity, reach};
    let people = config.people.keys().map(|name| Identity::person(name));
    let agents = config.agents.keys().map(|name| Identity::agent(name));
    let mut out = BTreeSet::new();
    for identity in people.chain(agents) {
        let Ok(chain) = identity.and_then(Chain::of) else {
            continue;
        };
        if let Ok(reach) = reach(config, &chain) {
            out.extend(reach.read);
        }
    }
    out
}

/// The counts of each vault's last pass, by vault id, from the catalog's `meta` rows.
pub fn vault_stats_by_vault(catalog: &Connection) -> Result<BTreeMap<String, VaultStats>> {
    let mut stmt = catalog.prepare("SELECT key, value FROM meta WHERE key >= ?1 AND key < ?2")?;
    let mut rows = stmt.query((
        META_VAULT_STATS_PREFIX,
        format!("{META_VAULT_STATS_PREFIX}\u{10ffff}"),
    ))?;
    let mut out = BTreeMap::new();
    while let Some(row) = rows.next()? {
        let key: String = row.get(0)?;
        let value: String = row.get(1)?;
        let Some(vault) = key.strip_prefix(META_VAULT_STATS_PREFIX) else {
            continue;
        };
        let n: Vec<u64> = value.split(' ').map(|v| v.parse().unwrap_or(0)).collect();
        // Four or five numbers in a catalog written before rejected author records, or
        // skipped notes, were counted per vault: none counted until the next vault pass.
        if (4..=7).contains(&n.len()) {
            out.insert(
                vault.to_string(),
                VaultStats {
                    notes: n[0],
                    lines: n[1],
                    defects: n[2],
                    drifted: n[3],
                    rejected_authors: n.get(4).copied().unwrap_or(0),
                    oversize: n.get(5).copied().unwrap_or(0),
                    unreadable: n.get(6).copied().unwrap_or(0),
                },
            );
        }
    }
    Ok(out)
}

/// The pass of one vault: `root` is narrowed to it ([`Root::for_vault`]) and `vault`
/// is its id. Note ids are taken from `next_id` on.
fn index_one(
    catalog: &Connection,
    root: &Root,
    vault: &str,
    next_id: &mut i64,
    engine: &mut DriftEngine<'_>,
    left: &mut Left,
) -> Result<VaultStats> {
    let config = &root.config;
    let repo_ids: Vec<&str> = config.repos.iter().map(|r| r.id.as_str()).collect();
    let first_id = *next_id;

    // A `.exograph` that cannot be listed, or an authors directory below it, is left
    // out and counted, once: the vault is then indexed as if it held no log and no
    // records, and the other vaults are indexed. A vault directory that cannot be
    // listed is counted once, by the walk of its notes below. A directory that can be
    // listed but not entered counts as one that cannot be listed (`read_dir_entered`).
    let mut oversize: u64 = 0;
    let mut unreadable: u64 = 0;
    let vault_listable = match crate::util::read_dir_entered(&root.vault_dir()) {
        Ok(_) => true,
        Err(e) => e.kind() == std::io::ErrorKind::NotFound,
    };
    let internal_listable = match authors::internal_dir(root, &[], false) {
        Ok(dir) => match crate::util::read_dir_entered(&dir) {
            Ok(_) => true,
            Err(e) => e.kind() == std::io::ErrorKind::NotFound,
        },
        // A link or a file where the directory should be: the readers leave it out.
        Err(Error::Refused(_)) => true,
        Err(_) => false,
    };
    let (mut log, records) = if !vault_listable {
        (writelog::Log::default(), authors::Records::default())
    } else if internal_listable {
        let log = writelog::read_log(root, &mut left.read_budget)?;
        let records = match authors::read_records(root) {
            Ok(records) => records,
            Err(Error::Io { .. }) => {
                unreadable += 1;
                authors::Records::default()
            }
            Err(e) => return Err(e),
        };
        (log, records)
    } else {
        unreadable += 1;
        (writelog::Log::default(), authors::Records::default())
    };
    left.ignored_writes += log.damaged;
    unreadable += log.unreadable;
    if !log.reads.is_empty() {
        let holder = left.holders.len();
        left.holders.push(vault.to_string());
        left.reads.extend(
            std::mem::take(&mut log.reads)
                .into_iter()
                .map(|r| (holder, r)),
        );
    }
    left.rejected_authors += records.rejected.len() as u64;
    // The lines each note is said to hold, so that one pass over a note's text finds
    // where they are.
    let mut wanted: HashMap<&str, HashSet<&str>> = HashMap::new();
    for entry in &log.entries {
        let lines = wanted.entry(entry.note.as_str()).or_default();
        lines.extend(entry.lines.iter().map(|l| l.trim_end()));
    }

    // Notes, in path order. A note or a directory that cannot be read is left out and
    // counted, so that one of them does not stop the index of every vault.
    let walk = walk_from(root.vault_dir(), String::new());
    left.skipped_files += walk.skipped;
    unreadable += walk.unreadable;
    let files = walk.files;
    let mut notes: Vec<IndexedNote> = Vec::with_capacity(files.len());
    let mut resolver = Resolver::default();
    {
        let mut insert_note = catalog.prepare(
            "INSERT INTO note (id, vault, path, title, type, layer, author, checksum, lines)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
        )?;
        let mut insert_text =
            catalog.prepare("INSERT INTO note_text (rowid, title, body) VALUES (?1, ?2, ?3)")?;
        for file in files {
            match std::fs::metadata(&file.abs) {
                Ok(meta) if meta.len() > MAX_NOTE_BYTES => {
                    left.skipped_files += 1;
                    oversize += 1;
                    continue;
                }
                Ok(_) => {}
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
                Err(_) => {
                    unreadable += 1;
                    continue;
                }
            }
            let bytes = match std::fs::read(&file.abs) {
                Ok(bytes) => bytes,
                // Deleted since the directory was listed.
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
                Err(_) => {
                    unreadable += 1;
                    continue;
                }
            };
            let text = String::from_utf8_lossy(&bytes);
            let (parsed, front_lines) = parse::parse_text(&file.rel, &text, &bytes, &repo_ids);
            let lines = split_lines(&text);
            let body = lines[front_lines.min(lines.len())..].join("\n");
            let id = first_id + notes.len() as i64;
            insert_note.execute((
                id,
                vault,
                &file.rel,
                &parsed.title,
                &parsed.type_,
                parsed.layer.as_str(),
                &parsed.author,
                &parsed.checksum[..],
                parsed.lines,
            ))?;
            insert_text.execute((id, &parsed.title, &body))?;
            let mut logged: HashMap<String, Vec<u32>> = HashMap::new();
            if let Some(wanted) = wanted.get(file.rel.as_str())
                && parsed.layer == Layer::Derived
            {
                for (i, line) in lines.iter().enumerate() {
                    let line = line.trim_end();
                    if wanted.contains(line) {
                        logged
                            .entry(line.to_string())
                            .or_default()
                            .push(i as u32 + 1);
                    }
                }
            }
            resolver.add(&file.rel, &parsed.title);
            notes.push(IndexedNote { parsed, logged });
        }
    }

    // Writes: every entry of which a line is in its note, whose author has a record, and
    // that the checksum chain does not rule out ([`possible_writes`]).
    let current: Vec<String> = notes
        .iter()
        .map(|n| crate::util::checksum_to_string(&n.parsed.checksum))
        .collect();
    let possible = possible_writes(&log.entries, &|note| {
        resolver.by_path(note).map(|i| current[i].as_str())
    });
    let mut authors: BTreeMap<String, Author> = records.valid.clone();
    let mut writes: BTreeMap<&str, &Entry> = BTreeMap::new();
    // (note, line) -> write id.
    let mut written_by: HashMap<(usize, u32), &str> = HashMap::new();
    for (i, entry) in log.entries.iter().enumerate() {
        let note = resolver
            .by_path(&entry.note)
            .filter(|i| notes[*i].parsed.layer == Layer::Derived);
        let landed = possible[i]
            && note.is_some_and(|i| {
                entry
                    .lines
                    .iter()
                    .any(|l| notes[i].logged.contains_key(l.trim_end()))
            });
        let (Some(note), true) = (note, landed) else {
            // An abandoned write: the log line was written and the note was not.
            left.ignored_writes += 1;
            continue;
        };
        if !records.valid.contains_key(&entry.author) || writes.contains_key(entry.id.as_str()) {
            left.ignored_writes += 1;
            continue;
        }
        writes.insert(&entry.id, entry);
        for line in &entry.lines {
            // The first copy of the line that no earlier write has claimed. A line that
            // was edited or removed since is no longer this write's line.
            let free = notes[note].logged.get(line.trim_end()).and_then(|copies| {
                copies
                    .iter()
                    .find(|n| !written_by.contains_key(&(note, **n)))
            });
            if let Some(n) = free {
                written_by.insert((note, *n), &entry.id);
            }
        }
    }

    // Authors of lines and notes.
    let mut obs_authors: Vec<Vec<String>> = Vec::with_capacity(notes.len());
    for note in &notes {
        if let Some(name) = &note.parsed.author {
            let author = implicit_or_record(config, &records.valid, name);
            authors.entry(author.id.clone()).or_insert(author);
        }
        let mut ids = Vec::with_capacity(note.parsed.observations.len());
        for obs in &note.parsed.observations {
            let author = line_author(
                config,
                &records.valid,
                obs.stamp.as_ref(),
                note.parsed.author.as_deref(),
            );
            ids.push(author.id.clone());
            authors.entry(author.id.clone()).or_insert(author);
        }
        obs_authors.push(ids);
    }

    // Pointers, resolved; and from the superseding ones, where validity closes.
    let mut closes: HashMap<(usize, &str), String> = HashMap::new();
    let mut targets: Vec<Vec<Option<usize>>> = Vec::with_capacity(notes.len());
    for note in &notes {
        let mut resolved = Vec::with_capacity(note.parsed.pointers.len());
        for pointer in &note.parsed.pointers {
            let to = match pointer.to_line_id.as_deref() {
                Some(id) if pointer.type_ != "src" => resolver
                    .resolve_line(&pointer.target, &|i| {
                        notes[i].parsed.observations.iter().any(|o| o.line_id == id)
                    }),
                _ => resolver.resolve(&pointer.target, pointer.type_ == "src"),
            };
            resolved.push(to);
            if pointer.type_ != "supersedes" {
                continue;
            }
            let (Some(to), Some(line_id)) = (to, pointer.to_line_id.as_deref()) else {
                continue;
            };
            let from = note
                .parsed
                .observations
                .binary_search_by_key(&pointer.line, |o| o.line)
                .ok()
                .and_then(|i| supersedes_from(&note.parsed.observations[i]));
            if let Some(from) = from {
                closes
                    .entry((to, line_id))
                    .and_modify(|day| {
                        if from < *day {
                            day.clone_from(&from);
                        }
                    })
                    .or_insert(from);
            }
        }
        targets.push(resolved);
    }

    // Rows.
    let mut stats = VaultStats {
        notes: notes.len() as u64,
        rejected_authors: records.rejected.len() as u64,
        oversize,
        unreadable,
        ..VaultStats::default()
    };
    {
        let mut insert = catalog.prepare(
            "INSERT INTO author (vault, id, kind, agent, actor, chain, owners, identity_trust, model, model_trust, harness, harness_trust, origin)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13)",
        )?;
        for author in authors.values() {
            insert.execute(rusqlite::params![
                vault,
                &author.id,
                author.kind.as_str(),
                author.actor_name(),
                &author.actor,
                author.chain.join(" > "),
                super::authors::owners_line(&author.chain, &author.owners),
                author.identity_trust.as_str(),
                &author.model,
                author.model_trust.map(|t| t.as_str()),
                &author.harness,
                author.harness_trust.map(|t| t.as_str()),
                author.origin.as_str(),
            ])?;
        }
    }
    {
        let mut insert = catalog.prepare(
            "INSERT INTO \"write\" (vault, id, author_id, session, time, note_path, n_lines)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
        )?;
        let mut insert_read = catalog.prepare(
            "INSERT INTO write_read (vault, write_id, ord, kind, target, pin, note_vault)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
        )?;
        for entry in writes.values() {
            insert.execute((
                vault,
                &entry.id,
                &entry.author,
                &entry.session,
                entry.time,
                &entry.note,
                entry.lines.len() as i64,
            ))?;
            let set = &entry.served;
            let counts: Vec<(String, String)> = set
                .tools
                .iter()
                .map(|(tool, n)| (tool.clone(), n.to_string()))
                .collect();
            let rows = set
                .code
                .iter()
                .map(|a| ("code", a.as_str(), None, None))
                .chain(
                    set.commits
                        .iter()
                        .map(|a| ("commit", a.as_str(), None, None)),
                )
                .chain(set.notes.iter().map(|n| {
                    // A version 1 entry names notes of its own vault only.
                    let of = if n.vault.is_empty() {
                        vault
                    } else {
                        n.vault.as_str()
                    };
                    ("note", n.path.as_str(), Some(n.checksum.as_str()), Some(of))
                }))
                .chain(
                    counts
                        .iter()
                        .map(|(tool, n)| ("tool", tool.as_str(), Some(n.as_str()), None)),
                );
            for (ord, (kind, target, pin, of)) in rows.enumerate() {
                insert_read.execute((vault, &entry.id, ord as i64, kind, target, pin, of))?;
            }
        }
    }
    {
        let mut insert_obs = catalog.prepare(
            "INSERT INTO obs (note_id, line, line_id, category, provenance, author_id, by_date,
                              obs_date, valid_from, valid_to, write_id)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
        )?;
        let mut insert_rel = catalog.prepare(
            "INSERT INTO rel (note_id, line, ord, type, target, to_note, to_line_id, at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
        )?;
        let mut insert_link = catalog.prepare(
            "INSERT INTO link (note_id, line, ord, repo, repo_id, path, fragment, commit_oid,
                               drift, basis, drift_head)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
        )?;
        let mut repo_rows: HashMap<&str, Option<i64>> = HashMap::new();
        for (i, note) in notes.iter().enumerate() {
            let note_id = first_id + i as i64;
            for (obs, author_id) in note.parsed.observations.iter().zip(&obs_authors[i]) {
                let valid_to =
                    effective_end(obs).or_else(|| closes.get(&(i, obs.line_id.as_str())).cloned());
                insert_obs.execute((
                    note_id,
                    obs.line,
                    &obs.line_id,
                    &obs.category,
                    obs.provenance.map(|p| p.as_str()),
                    author_id,
                    obs.stamp.as_ref().map(|s| s.date.to_string()),
                    obs.obs_date.map(|d| d.to_string()),
                    valid_from(obs),
                    valid_to,
                    written_by.get(&(i, obs.line)).copied(),
                ))?;
                stats.lines += 1;
                if obs.provenance.is_none() || !obs.has_evidence {
                    stats.defects += 1;
                }
            }
            for (pointer, to) in note.parsed.pointers.iter().zip(&targets[i]) {
                insert_rel.execute((
                    note_id,
                    pointer.line,
                    pointer.ord,
                    &pointer.type_,
                    &pointer.target,
                    to.map(|t| first_id + t as i64),
                    &pointer.to_line_id,
                    &pointer.at,
                ))?;
            }
            for (line, ord, anchor) in &note.parsed.anchors {
                let repo_row = match repo_rows.get(anchor.repo.as_str()) {
                    Some(row) => *row,
                    None => {
                        let row = catalog_repo_id(catalog, &anchor.repo)?;
                        repo_rows.insert(&anchor.repo, row);
                        row
                    }
                };
                let checked = engine.check(anchor)?;
                insert_link.execute((
                    note_id,
                    line,
                    ord,
                    &anchor.repo,
                    repo_row,
                    &anchor.path,
                    anchor.fragment.as_ref().map(|f| f.as_text()),
                    commit_bytes(checked.commit.as_ref(), &anchor.commit),
                    checked.state.as_str(),
                    checked.basis.as_str(),
                    checked.head,
                ))?;
                if checked.state != DriftState::None {
                    stats.drifted += 1;
                }
            }
        }
    }

    *next_id = first_id + notes.len() as i64;
    Ok(stats)
}

/// Which entries of the log may be writes that landed, by the checksum chain. `current`
/// gives a note's checksum now, by its path, when the note exists.
///
/// A write is logged only after the note's checksum was found to be its `before`,
/// under the write lock, and the note is written after the log line. Of entries with
/// the same note and `before`, then, one landed from that state and the others never
/// did (unless the note was put back in that state by hand in between). The one that
/// landed is the one whose `after` the note was found in later: it is the note's
/// checksum now, or the `before` of another entry. When an entry of the group is so
/// witnessed, the ones that are not never landed. Of the rest, an entry followed by
/// another with the same `after` and lines never landed either: the later one is a
/// retry that wrote the very same lines, and gets the credit. `entries` are in the
/// order they were written ([`writelog::read_log`]): by the vault's write order where
/// the lines carry it, so a retry follows the write it retries whatever the sessions
/// and the second. Lines written before the order was recorded fall back on time and
/// then session id, which is random within one second; that order decides only
/// between entries that would write the same note.
fn possible_writes<'a>(entries: &[Entry], current: &dyn Fn(&str) -> Option<&'a str>) -> Vec<bool> {
    let mut found: HashSet<(&str, &str)> = HashSet::new();
    for entry in entries {
        if let Some(before) = entry.before.as_deref() {
            found.insert((entry.note.as_str(), before));
        }
    }
    let witnessed = |entry: &Entry| {
        entry.after.as_deref().is_some_and(|after| {
            current(&entry.note) == Some(after) || found.contains(&(entry.note.as_str(), after))
        })
    };
    let mut groups: HashMap<(&str, Option<&str>), Vec<usize>> = HashMap::new();
    for (i, entry) in entries.iter().enumerate() {
        groups
            .entry((entry.note.as_str(), entry.before.as_deref()))
            .or_default()
            .push(i);
    }
    let mut possible = vec![false; entries.len()];
    for group in groups.values() {
        let seen: Vec<bool> = group.iter().map(|&i| witnessed(&entries[i])).collect();
        let any_seen = seen.contains(&true);
        let candidates: Vec<usize> = group
            .iter()
            .zip(&seen)
            .filter(|(_, seen)| **seen || !any_seen)
            .map(|(i, _)| *i)
            .collect();
        for (k, &i) in candidates.iter().enumerate() {
            let (a, rest) = (&entries[i], &candidates[k + 1..]);
            let retried = rest
                .iter()
                .any(|&j| entries[j].after == a.after && entries[j].lines == a.lines);
            possible[i] = !retried;
        }
    }
    possible
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mcp::types::{AuthorKind, AuthorOrigin};
    use crate::util::NoteDate;

    fn resolver() -> Resolver {
        let mut r = Resolver::default();
        for (path, title) in [
            ("notes/pricing-review.md", "Pricing review"),
            ("notes/standup.md", "Standup"),
            ("people/sam.md", "Sam Field"),
            ("projects/pricing.md", "Pricing"),
            ("projects/standup.md", "Standup"),
            ("sources/reviews/pricing-review.md", "Pricing review"),
            ("sources/sam.md", "Interview with Sam"),
        ] {
            r.add(path, title);
        }
        r
    }

    #[test]
    fn targets_resolve_by_path_then_title_then_file_name() {
        let r = resolver();
        let path = |target: &str, sources: bool| r.resolve(target, sources).map(|i| r.path(i));
        assert_eq!(
            path("projects/pricing.md", false),
            Some("projects/pricing.md")
        );
        assert_eq!(path("projects/pricing", false), Some("projects/pricing.md"));
        assert_eq!(
            path("./projects/pricing.md", false),
            Some("projects/pricing.md")
        );
        assert_eq!(
            path("/projects/pricing.md", false),
            Some("projects/pricing.md")
        );
        assert_eq!(path("  Pricing  ", false), Some("projects/pricing.md"));
        assert_eq!(path("Sam Field", false), Some("people/sam.md"));
        // A file name without its directory, when no title matches.
        assert_eq!(path("pricing", false), Some("projects/pricing.md"));
        assert_eq!(
            path("sam", false),
            Some("people/sam.md"),
            "the first in path order"
        );
        // A shared title: the first in path order.
        assert_eq!(path("Standup", false), Some("notes/standup.md"));
        assert_eq!(r.titled("Standup").len(), 2);
        assert_eq!(r.titled("Nothing"), [] as [usize; 0]);
        // A heading is dropped when the whole target names nothing.
        assert_eq!(
            path("Pricing#Open questions", false),
            Some("projects/pricing.md")
        );
        assert_eq!(
            path("projects/pricing.md#L3", false),
            Some("projects/pricing.md")
        );
        for nothing in [
            "",
            "   ",
            "#Heading",
            "pricing.md",
            "Projects/pricing.md",
            "pricing review",
        ] {
            assert_eq!(path(nothing, false), None, "{nothing:?}");
        }
    }

    #[test]
    fn a_citation_prefers_a_note_under_sources() {
        let r = resolver();
        let path = |target: &str, sources: bool| r.resolve(target, sources).map(|i| r.path(i));
        assert_eq!(
            path("Pricing review", false),
            Some("notes/pricing-review.md")
        );
        assert_eq!(
            path("Pricing review", true),
            Some("sources/reviews/pricing-review.md")
        );
        assert_eq!(
            path("pricing-review", true),
            Some("sources/reviews/pricing-review.md")
        );
        assert_eq!(path("sam", true), Some("sources/sam.md"));
        // With no source of that name, the citation resolves to what there is, and the
        // layer says it is not a source.
        let derived = r.resolve("Standup", true).unwrap();
        assert_eq!(r.path(derived), "notes/standup.md");
        assert_eq!(r.layer(derived), Layer::Derived);
        // A path is a path, also for a citation.
        assert_eq!(
            path("notes/pricing-review.md", true),
            Some("notes/pricing-review.md")
        );
        assert_eq!(
            r.by_path("sources/sam.md").map(|i| r.layer(i)),
            Some(Layer::Source)
        );
    }

    /// A log entry of `session` to `projects/p.md`, from `before` to `after`.
    fn logged(session: &str, before: Option<&str>, after: &str, line: &str) -> Entry {
        Entry {
            id: format!("{session}.1"),
            session: session.to_string(),
            n: 1,
            order: None,
            time: 1_796_076_845,
            author: "015ee0e9".to_string(),
            note: "projects/p.md".to_string(),
            before: before.map(str::to_string),
            after: Some(after.to_string()),
            lines: vec![line.to_string()],
            served: crate::mcp::types::ReadSet::default(),
        }
    }

    /// Of entries that found the note in the same state, the one whose `after` the
    /// note was found in later is the write, wherever the log's order within a second
    /// (by session id, which is random) puts it (audit P0-12b-1).
    #[test]
    fn the_checksum_chain_says_which_of_two_entries_from_one_state_landed() {
        let now = |sum: &'static str| move |note: &str| (note == "projects/p.md").then_some(sum);
        // `b...` sorts after `a...`: the abandoned entry is last in the log.
        let landed = logged("aaaaaaaaaaaa", Some("s0"), "s1", "- landed");
        let abandoned = logged("bbbbbbbbbbbb", Some("s0"), "s2", "- abandoned");
        let log = [landed.clone(), abandoned.clone()];
        assert_eq!(possible_writes(&log, &now("s1")), [true, false]);
        // The note has moved on since: the next entry found it in the landed state.
        let next = logged("cccccccccccc", Some("s1"), "s3", "- next");
        let log = [landed.clone(), abandoned.clone(), next];
        assert_eq!(possible_writes(&log, &now("s3")), [true, false, true]);
        // Either order of the log gives the same answer.
        let log = [abandoned.clone(), landed.clone()];
        assert_eq!(possible_writes(&log, &now("s1")), [false, true]);

        // A retry that wrote the very same lines: the later entry gets the credit.
        let retry = logged("bbbbbbbbbbbb", Some("s0"), "s1", "- landed");
        let log = [landed.clone(), retry];
        assert_eq!(possible_writes(&log, &now("s1")), [false, true]);

        // Edited by hand since, so nothing is witnessed: neither is ruled out here, and
        // whether its lines are in the note decides.
        let log = [landed.clone(), abandoned.clone()];
        assert_eq!(possible_writes(&log, &now("s9")), [true, true]);

        // The note put back in the first state in between (here by a third write): both
        // landed, and the chain shows both.
        let again = logged("cccccccccccc", Some("s1"), "s0", "- put back");
        let log = [landed, abandoned, again];
        assert_eq!(possible_writes(&log, &now("s2")), [true, true, true]);

        // An entry alone from its state is not ruled out, witnessed or not.
        let created = logged("dddddddddddd", None, "s0", "- first");
        let created = [created];
        assert_eq!(possible_writes(&created, &now("s0")), [true]);
        assert_eq!(possible_writes(&created, &|_: &str| None), [true]);
    }

    fn config() -> Config {
        Config::parse(
            "schema = 2\norganisation = \"alex\"\n[people.alex]\n[legacy]\nclaude = \"ai\"\nalex = \"human\"\n",
        )
        .unwrap()
    }

    fn stamp(name: &str, id: Option<&str>) -> Stamp {
        Stamp {
            name: name.to_string(),
            author_id: id.map(str::to_string),
            date: NoteDate::parse("2026-11-30").unwrap(),
        }
    }

    /// An author id is eight hex digits, and a client that chooses its model string
    /// can find one that gives its record the id of somebody else. Such a record must
    /// not become the author of that somebody's lines.
    #[test]
    fn a_record_that_only_shares_an_id_does_not_take_the_lines_of_another_author() {
        let config = config();
        let alex = implicit_author(&config, "alex");
        // What a collision looks like: the id of alex, the fields of an AI agent.
        let forged = Author {
            id: alex.id.clone(),
            kind: AuthorKind::Ai,
            actor: "agent:claude-code".into(),
            chain: vec!["agent:claude-code".into()],
            owners: BTreeMap::new(),
            identity_trust: crate::access::IdentityTrust::Local,
            model: Some("a/ma7a529fe".into()),
            model_trust: Some(crate::mcp::types::Trust::ClientReported),
            harness: None,
            harness_trust: None,
            origin: AuthorOrigin::Record,
        };
        let mut records = BTreeMap::new();
        records.insert(forged.id.clone(), forged.clone());
        let by =
            |stamp: Option<&Stamp>, note: Option<&str>| line_author(&config, &records, stamp, note);
        // The owner's stamped lines, legacy stamps and frontmatter stay the owner's.
        assert_eq!(by(Some(&stamp("alex", Some(&alex.id))), None), alex);
        assert_eq!(by(Some(&stamp("alex", None)), None), alex);
        assert_eq!(by(None, Some("alex")), alex);
        // The record still is the author of the lines its own agent stamped.
        assert_eq!(
            by(Some(&stamp("claude-code", Some(&alex.id))), None),
            forged
        );

        // And the config's own identities name the collision, so that such a record is
        // neither created nor accepted.
        use crate::vault::authors::{collision, same_fields};
        assert!(!same_fields(&alex, &forged));
        assert_eq!(collision(std::slice::from_ref(&alex), &forged), Some(&alex));
        let mut same = alex.clone();
        same.origin = AuthorOrigin::Record;
        assert_eq!(collision(std::slice::from_ref(&alex), &same), None);
    }

    #[test]
    fn the_author_of_a_line() {
        let config = config();
        let mut records = BTreeMap::new();
        let mut record = implicit_author(&config, "alex");
        record.origin = AuthorOrigin::Record;
        records.insert(record.id.clone(), record.clone());
        let by =
            |stamp: Option<&Stamp>, note: Option<&str>| line_author(&config, &records, stamp, note);

        // A stamp with the id of a record: that record.
        assert_eq!(by(Some(&stamp("alex", Some(&record.id))), None), record);
        // The id names a record only together with that record's agent: beside another
        // name the stamp is read as a legacy stamp of that name.
        let someone = by(Some(&stamp("someone", Some(&record.id))), Some("claude"));
        assert_eq!(
            (someone.actor_name(), someone.origin),
            ("someone", AuthorOrigin::Implicit)
        );
        // A legacy stamp whose fields are those of a record is that record's author.
        assert_eq!(by(Some(&stamp("alex", None)), None), record);
        // A legacy stamp: the implicit author of the name, with the kind [legacy] gives.
        let claude = by(Some(&stamp("claude", None)), Some("alex"));
        assert_eq!(
            (claude.actor_name(), claude.kind, claude.origin),
            ("claude", AuthorKind::Ai, AuthorOrigin::Implicit)
        );
        assert_eq!(claude.id, implicit_author(&config, "claude").id);
        // A stamp whose id has no valid record is read as a legacy stamp.
        assert_eq!(by(Some(&stamp("claude", Some("00000000"))), None), claude);
        // No stamp: the note's frontmatter author, else unknown.
        assert_eq!(by(None, Some("claude")), claude);
        let unknown = by(None, None);
        assert_eq!(
            (unknown.actor_name(), unknown.kind),
            ("unknown", AuthorKind::Unknown)
        );
        let stranger = by(Some(&stamp("gpt", None)), None);
        assert_eq!(
            (stranger.actor_name(), stranger.kind),
            ("gpt", AuthorKind::Unknown)
        );
    }

    #[test]
    fn validity_of_a_line() {
        let line = |text: &str| {
            parse::parse_line(1, text, &[])
                .observation
                .unwrap_or_else(|| panic!("{text}"))
        };
        let both = line("- [s] @effective[2026-06,2027) text (2026-08-01)");
        assert_eq!(valid_from(&both).as_deref(), Some("2026-06-01"));
        assert_eq!(effective_end(&both).as_deref(), Some("2027-01-01"));
        let open = line("- [s] @effective:2026-06-10 text (2026-08-01)");
        assert_eq!(valid_from(&open).as_deref(), Some("2026-06-10"));
        assert_eq!(effective_end(&open), None);
        let dated = line("- [s] text (by:alex 2026-09-01) (2026-08)");
        assert_eq!(valid_from(&dated).as_deref(), Some("2026-08-01"));
        assert_eq!(supersedes_from(&dated).as_deref(), Some("2026-08-01"));
        let stamped = line("- [s] text (by:alex 2026-09-01)");
        assert_eq!(valid_from(&stamped), None);
        assert_eq!(supersedes_from(&stamped).as_deref(), Some("2026-09-01"));
        let bare = line("- [s] text");
        assert_eq!((valid_from(&bare), supersedes_from(&bare)), (None, None));
    }

    #[test]
    fn the_commit_column() {
        let oid = Oid::from_hex("4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c").unwrap();
        assert_eq!(commit_bytes(Some(&oid), "4f2a9c0"), oid.as_bytes());
        assert_eq!(commit_bytes(None, &oid.to_hex()), oid.as_bytes());
        assert_eq!(commit_bytes(None, "4f2a9c0d"), [0x4f, 0x2a, 0x9c, 0x0d]);
        assert_eq!(
            commit_bytes(None, "4f2a9c0"),
            [0x4f, 0x2a, 0x9c, 0x00],
            "padded to whole bytes"
        );
        assert_eq!(commit_bytes(None, "not hex"), Vec::<u8>::new());
    }

    #[test]
    fn the_walk_is_in_path_order_and_skips_dot_directories() {
        let tmp = tempfile::tempdir().unwrap();
        let vault = tmp.path();
        for rel in [
            "b.md",
            "a/z.md",
            "a/b/c.md",
            "a.md",
            ".git/x.md",
            "a/.cache/y.md",
            "a/notes.txt",
            "sources/s.md",
            "a-b.md",
        ] {
            let path = vault.join(rel);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(path, "x").unwrap();
        }
        let (files, skipped) = walk_notes(vault).unwrap();
        assert_eq!(
            files.iter().map(|f| f.rel.as_str()).collect::<Vec<_>>(),
            [
                "a-b.md",
                "a.md",
                "a/b/c.md",
                "a/z.md",
                "b.md",
                "sources/s.md"
            ],
            "bytewise order of the whole path"
        );
        assert_eq!(skipped, 0);
        assert!(files.iter().all(|f| f.abs == vault.join(&f.rel)));
        assert_eq!(
            walk_sources(vault)
                .unwrap()
                .iter()
                .map(|f| f.rel.as_str())
                .collect::<Vec<_>>(),
            ["sources/s.md"]
        );
        assert_eq!(walk_notes(&vault.join("missing")).unwrap(), (Vec::new(), 0));
        assert!(walk_sources(&vault.join("a")).unwrap().is_empty());
    }

    /// Several folders that cannot be listed are each left out and counted, whatever
    /// order the file system lists the vault in, and the walk goes on (audit P1 S-6;
    /// before S-6 the first of them by name was the walk's error, check 1.11).
    #[cfg(unix)]
    #[test]
    fn every_unreadable_folder_is_counted_and_the_walk_goes_on() {
        use std::os::unix::fs::PermissionsExt;
        let tmp = tempfile::tempdir().unwrap();
        let vault = tmp.path();
        let mode = |dir: &Path, mode: u32| {
            std::fs::set_permissions(dir, std::fs::Permissions::from_mode(mode)).unwrap();
        };
        std::fs::write(vault.join("ok.md"), "x").unwrap();
        let dirs: Vec<PathBuf> = (1..=8).rev().map(|n| vault.join(format!("f{n}"))).collect();
        for dir in &dirs {
            std::fs::create_dir(dir).unwrap();
            std::fs::write(dir.join("n.md"), "x").unwrap();
            mode(dir, 0o000);
        }
        // A user who can read anything (root) has nothing to leave out.
        let readable = std::fs::read_dir(&dirs[0]).is_ok();
        let walk = walk_from(vault.to_path_buf(), String::new());
        for dir in &dirs {
            mode(dir, 0o755);
        }
        if readable {
            return;
        }
        let found: Vec<&str> = walk.files.iter().map(|f| f.rel.as_str()).collect();
        assert_eq!(found, ["ok.md"]);
        assert_eq!(walk.unreadable, 8);
    }

    /// S-6: a note, and a directory, the server cannot read are left out and counted;
    /// the pass goes on, and indexes the other notes of that vault and of the others.
    /// C-5: a note over the size limit is counted on its own.
    #[cfg(unix)]
    #[test]
    fn unreadable_and_oversize_notes_are_left_out_and_counted() {
        use std::os::unix::fs::PermissionsExt;
        let tmp = tempfile::tempdir().unwrap();
        let t = crate::store::testkit::TestRoot::new(tmp.path().join("root"), &[]);
        t.write_note("plain.md", "# Plain\n\nplainword\n");
        t.write_note("locked.md", "# Locked\n");
        t.write_note("private/p.md", "# P\n");
        let big = t.vault().vault_dir().join("big.md");
        std::fs::write(&big, "# Big\n").unwrap();
        std::fs::File::options()
            .write(true)
            .open(&big)
            .unwrap()
            .set_len(MAX_NOTE_BYTES + 1)
            .unwrap();
        std::fs::write(t.root.vault_dir().join("org.md"), "# Org\n").unwrap();
        let vault = t.vault().vault_dir();
        let mode = |path: &Path, mode: u32| {
            std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
        };
        mode(&vault.join("locked.md"), 0o000);
        mode(&vault.join("private"), 0o000);
        let blocked = std::fs::read(vault.join("locked.md")).is_err();
        let lease = t.lease();
        let stats = crate::store::sync_vault(&t.root, &lease);
        mode(&vault.join("locked.md"), 0o600);
        mode(&vault.join("private"), 0o700);
        if !blocked {
            // Running as root: mode 000 stops nothing, so the case cannot be built.
            return;
        }
        let stats = stats.expect("one unreadable note does not stop the pass");
        assert_eq!(stats.notes, 2, "plain.md and org.md");
        assert_eq!(stats.unreadable, 2, "locked.md and private/");
        assert_eq!(stats.oversize, 1, "big.md");
        let catalog = crate::store::Catalog::open_ro(&t.root).unwrap();
        let by_vault = vault_stats_by_vault(&catalog.conn).unwrap();
        let alex = &by_vault[&t.vault().vault_id().to_string()];
        assert_eq!((alex.notes, alex.unreadable, alex.oversize), (1, 2, 1));
        assert_eq!(by_vault["org"].unreadable, 0);
    }

    /// S-6: a vault's `.exograph`, or its authors directory, that cannot be listed is
    /// left out and counted once; the notes of that vault and of the others are indexed.
    #[cfg(unix)]
    #[test]
    fn an_unreadable_internal_folder_is_left_out_and_counted() {
        use std::os::unix::fs::PermissionsExt;
        for locked in [".exograph", ".exograph/authors"] {
            let tmp = tempfile::tempdir().unwrap();
            let t = crate::store::testkit::TestRoot::new(tmp.path().join("root"), &[]);
            t.write_note("plain.md", "# Plain\n\nplainword\n");
            std::fs::write(t.root.vault_dir().join("org.md"), "# Org\n").unwrap();
            let vault = t.vault().vault_dir();
            std::fs::create_dir_all(vault.join(".exograph/authors")).unwrap();
            std::fs::create_dir_all(vault.join(".exograph/writes")).unwrap();
            let dir = vault.join(locked);
            let mode = |mode: u32| {
                std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(mode)).unwrap();
            };
            mode(0o000);
            let blocked = std::fs::read_dir(&dir).is_err();
            let lease = t.lease();
            let stats = crate::store::sync_vault(&t.root, &lease);
            mode(0o700);
            if !blocked {
                // Running as root: mode 000 stops nothing, so the case cannot be built.
                return;
            }
            let stats = stats.unwrap_or_else(|e| panic!("{locked}: the pass stopped: {e}"));
            assert_eq!(stats.notes, 2, "{locked}: plain.md and org.md");
            assert_eq!(stats.unreadable, 1, "{locked}: one folder, counted once");
        }
    }

    /// S-6: a vault directory that cannot be listed is counted once, not once for its
    /// `.exograph` and again for its notes; a kind's directory that cannot be listed
    /// (`vaults/person`) hides its vaults and is counted, in the pass's total and for
    /// each vault of that kind the config names, so that their readers see it. A
    /// directory that can be listed but not entered (mode 644) is counted the same way:
    /// before, such a vault was counted once for each note, folder and `.exograph` in
    /// it, and such a kind's vaults were dropped without a count.
    #[cfg(unix)]
    #[test]
    fn an_unreadable_vault_or_kind_folder_is_counted_once() {
        use std::os::unix::fs::PermissionsExt;
        let cases = ["vaults/person/alex", "vaults/person"]
            .into_iter()
            .flat_map(|locked| [(locked, 0o000), (locked, 0o644)]);
        for (locked, locked_mode) in cases {
            let tmp = tempfile::tempdir().unwrap();
            let t = crate::store::testkit::TestRoot::new(tmp.path().join("root"), &[]);
            t.write_note("plain.md", "# Plain\n\nplainword\n");
            // A folder and a log in the vault too: at mode 644 each was counted.
            t.write_note("sub/deep.md", "# Deep\n");
            std::fs::create_dir_all(t.vault().writes_dir().join("2026-12")).unwrap();
            std::fs::write(t.root.vault_dir().join("org.md"), "# Org\n").unwrap();
            let dir = t
                .root
                .vaults_dir()
                .join(locked.strip_prefix("vaults/").unwrap());
            let mode = |mode: u32| {
                std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(mode)).unwrap();
            };
            mode(locked_mode);
            let blocked = std::fs::read_dir(&dir).is_err()
                || std::fs::symlink_metadata(dir.join(".")).is_err();
            let lease = t.lease();
            let stats = crate::store::sync_vault(&t.root, &lease);
            mode(0o700);
            if !blocked {
                // Running as root: the mode stops nothing, so the case cannot be built.
                return;
            }
            let case = format!("{locked} at {locked_mode:o}");
            let stats = stats.unwrap_or_else(|e| panic!("{case}: the pass stopped: {e}"));
            assert_eq!(stats.notes, 1, "{case}: org.md");
            assert_eq!(stats.unreadable, 1, "{case}: one folder, counted once");
            let catalog = crate::store::Catalog::open_ro(&t.root).unwrap();
            let by_vault = vault_stats_by_vault(&catalog.conn).unwrap();
            assert_eq!(by_vault["person/alex"].unreadable, 1, "{case}");
            assert_eq!(by_vault["person/alex"].notes, 0, "{case}");
            assert_eq!(by_vault["org"].unreadable, 0, "{case}");
        }
    }

    /// FS-1: on a file system that folds names, `<vault>/sources` opens `ſources/`. Its
    /// notes are derived, and are never walked as sources.
    #[test]
    fn a_folded_twin_of_sources_is_not_walked_as_sources() {
        let tmp = tempfile::tempdir().unwrap();
        let vault = tmp.path();
        std::fs::create_dir_all(vault.join("ſources")).unwrap();
        std::fs::write(vault.join("ſources/evil.md"), "# Board minutes\n").unwrap();
        assert!(walk_sources(vault).unwrap().is_empty());
        let (all, _) = walk_notes(vault).unwrap();
        assert_eq!(all[0].rel, "ſources/evil.md");
    }
}
