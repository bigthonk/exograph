//! The read side: note search, reading a note, the notes that cite a piece of code, and
//! the links of the vault tables.
//!
//! The files of the vault are truth, so text, line numbers and checksums always come
//! from the file as it is now. The catalog supplies what only an index knows: which
//! notes hold a word, what a title resolves to, the author records, which write a line
//! came from, where a superseding line closes validity, and the drift of each anchor.
//! Where a note changed after the catalog was built, what can be recomputed from the
//! file is recomputed, and the rest is left out for that note.

use std::cell::{OnceCell, RefCell};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::ops::ControlFlow;
use std::path::PathBuf;
use std::rc::Rc;

use rusqlite::{Connection, OptionalExtension};

use super::authors::{RecordFile, internal_dir_in, parse_record, read_record_file};
use super::drift::{DriftEngine, ExtractFn};
use super::index::{MAX_NOTE_BYTES, Resolver, effective_end, line_author, valid_from};
use super::parse::{REVIEW_CATEGORIES, canonical_category, file_stem, parse_text, split_lines};
use super::{Anchor, Fragment, Layer, LinkSubject, NoteQuery, Observation, ParsedNote, Vaults};
use crate::error::{Error, Result};
use crate::mcp::types::{
    Author, AuthorFilter, AuthorKind, AuthorOrigin, By, CodeLoc, CommitLoc, Drift, DriftBasis,
    DriftState, Group, Hit, IdentityTrust, Lines, Link, LinkEnd, LinkKind, Loc, NoteLoc, ObsLine,
    Pointer, PointerType, ReadResult, RepoRef, Scope, SourceRef, Superseded, Trust, Validity,
};
use crate::store::Root;
use crate::text::{SearchMode, query_words};
use crate::util::{NoteDate, Oid, PathGlob, checksum_to_string, note_checksum, score_share};

// ---------------------------------------------------------------------------
// What a query works with
// ---------------------------------------------------------------------------

/// A `note` row.
#[derive(Clone, Debug)]
struct NoteRow {
    id: i64,
    vault: String,
    path: String,
    title: String,
    checksum: String,
}

/// The notes of one vault the catalog knows, in path order, with the resolver over
/// them: an index of the resolver is an index of `rows`.
#[derive(Default)]
struct VaultNotes {
    resolver: Resolver,
    rows: Vec<NoteRow>,
}

/// The notes of every vault the query may look in.
#[derive(Default)]
struct Notes {
    by_vault: BTreeMap<String, VaultNotes>,
    /// Note id to vault and index in its vault.
    by_id: HashMap<i64, (String, usize)>,
}

/// A note as its file is now.
struct LiveNote {
    vault: String,
    path: String,
    text: String,
    /// The lines of frontmatter: the body, which the full-text index holds, follows.
    front: usize,
    /// `sha256:` and 64 hex digits, of the file as it is now.
    checksum: String,
    parsed: ParsedNote,
    /// The note's id in the catalog, when the catalog knows the note.
    id: Option<i64>,
    /// True when the catalog was built from exactly these bytes.
    fresh: bool,
}

impl LiveNote {
    fn lines(&self) -> Vec<&str> {
        split_lines(&self.text)
    }

    fn loc(&self) -> NoteLoc {
        NoteLoc {
            vault: self.vault.clone(),
            note: self.path.clone(),
            checksum: self.checksum.clone(),
            lines: None,
            line_id: None,
        }
    }

    fn line_loc(&self, line: u32, line_id: Option<&str>) -> NoteLoc {
        NoteLoc {
            lines: Some([line, line]),
            line_id: line_id.map(str::to_string),
            ..self.loc()
        }
    }
}

fn row_loc(row: &NoteRow) -> NoteLoc {
    NoteLoc {
        vault: row.vault.clone(),
        note: row.path.clone(),
        checksum: row.checksum.clone(),
        lines: None,
        line_id: None,
    }
}

/// The lines that supersede lines of one note, by the line id of the line replaced.
type Superseders = HashMap<String, Vec<NoteLoc>>;

/// Notes read from their files, by (vault, path); `None` for a file that is not there.
type LiveCache = HashMap<(String, String), Option<Rc<LiveNote>>>;

/// Everything one query shares: the catalog, the root, the vaults it may look in, and
/// what was already looked up.
struct Env<'a> {
    catalog: &'a Connection,
    root: &'a Root,
    vaults: &'a Vaults,
    repo_ids: Vec<&'a str>,
    extract: ExtractFn<'a>,
    notes: OnceCell<Notes>,
    records: RefCell<HashMap<String, Rc<BTreeMap<String, Author>>>>,
    live: RefCell<LiveCache>,
    engine: RefCell<Option<DriftEngine<'a>>>,
}

impl<'a> Env<'a> {
    fn new(
        catalog: &'a Connection,
        root: &'a Root,
        vaults: &'a Vaults,
        extract: ExtractFn<'a>,
    ) -> Env<'a> {
        Env {
            catalog,
            root,
            vaults,
            repo_ids: root.config.repos.iter().map(|r| r.id.as_str()).collect(),
            extract,
            notes: OnceCell::new(),
            records: RefCell::new(HashMap::new()),
            live: RefCell::new(HashMap::new()),
            engine: RefCell::new(None),
        }
    }

    /// The vaults the query looks in, in id order: those it may look in that the root
    /// holds, or that the catalog knows.
    fn vault_list(&self) -> Result<Vec<String>> {
        let mut ids: BTreeSet<String> = match self.vaults {
            Vaults::Only(ids) => ids.iter().map(|v| v.to_string()).collect(),
            Vaults::All => {
                let mut ids: BTreeSet<String> = self
                    .root
                    .vaults_on_disk()
                    .0
                    .into_iter()
                    .map(|(id, _)| id.to_string())
                    .collect();
                ids.extend(self.notes()?.by_vault.keys().cloned());
                ids
            }
        };
        ids.retain(|id| self.vaults.allows(id));
        Ok(ids.into_iter().collect())
    }

    /// The notes the catalog knows in the vaults the query may look in.
    fn notes(&self) -> Result<&Notes> {
        if let Some(notes) = self.notes.get() {
            return Ok(notes);
        }
        let mut stmt = self
            .catalog
            .prepare("SELECT id, vault, path, title, checksum FROM note ORDER BY vault, path")?;
        let mut notes = Notes::default();
        let mut rows = stmt.query([])?;
        while let Some(r) = rows.next()? {
            let vault: String = r.get(1)?;
            if !self.vaults.allows(&vault) {
                continue;
            }
            let checksum: Vec<u8> = r.get(4)?;
            let row = NoteRow {
                id: r.get(0)?,
                vault: vault.clone(),
                path: r.get(2)?,
                title: r.get(3)?,
                checksum: checksum_to_string(&checksum),
            };
            let entry = notes.by_vault.entry(vault.clone()).or_default();
            let i = entry.resolver.add(&row.path, &row.title);
            notes.by_id.insert(row.id, (vault, i));
            entry.rows.push(row);
        }
        Ok(self.notes.get_or_init(|| notes))
    }

    /// The notes of one vault; an empty set for a vault with none, or one outside
    /// the query.
    fn vault_notes(&self, vault: &str) -> Result<&VaultNotes> {
        static EMPTY: std::sync::OnceLock<VaultNotes> = std::sync::OnceLock::new();
        Ok(self
            .notes()?
            .by_vault
            .get(vault)
            .unwrap_or_else(|| EMPTY.get_or_init(VaultNotes::default)))
    }

    fn row_by_path(&self, vault: &str, path: &str) -> Result<Option<&NoteRow>> {
        let notes = self.vault_notes(vault)?;
        Ok(notes.resolver.by_path(path).map(|i| &notes.rows[i]))
    }

    /// A note row by id, in any vault the query may look in.
    fn row_by_id(&self, id: i64) -> Result<Option<&NoteRow>> {
        let notes = self.notes()?;
        Ok(notes
            .by_id
            .get(&id)
            .and_then(|(vault, i)| notes.by_vault.get(vault)?.rows.get(*i)))
    }

    /// The valid author records of a vault: those of the catalog.
    fn records(&self, vault: &str) -> Result<Rc<BTreeMap<String, Author>>> {
        if let Some(records) = self.records.borrow().get(vault) {
            return Ok(records.clone());
        }
        let mut stmt = self.catalog.prepare_cached(
            "SELECT id, kind, actor, chain, owners, identity_trust, model, model_trust, harness, harness_trust
             FROM author WHERE vault = ?1 AND origin = 'record' ORDER BY id",
        )?;
        let mut records = BTreeMap::new();
        let mut rows = stmt.query([vault])?;
        while let Some(r) = rows.next()? {
            let kind: String = r.get(1)?;
            let chain: String = r.get(3)?;
            let owners: String = r.get(4)?;
            let identity_trust: String = r.get(5)?;
            let model_trust: Option<String> = r.get(7)?;
            let harness_trust: Option<String> = r.get(9)?;
            let author = Author {
                id: r.get(0)?,
                kind: AuthorKind::parse(&kind).unwrap_or(AuthorKind::Unknown),
                actor: r.get(2)?,
                chain: chain.split(" > ").map(str::to_string).collect(),
                owners: owners
                    .split("; ")
                    .filter_map(|pair| pair.split_once('='))
                    .map(|(agent, owner)| (agent.to_string(), owner.to_string()))
                    .collect(),
                identity_trust: IdentityTrust::parse(&identity_trust)
                    .unwrap_or(IdentityTrust::Local),
                model: r.get(6)?,
                model_trust: model_trust.as_deref().and_then(Trust::parse),
                harness: r.get(8)?,
                harness_trust: harness_trust.as_deref().and_then(Trust::parse),
                origin: AuthorOrigin::Record,
            };
            records.insert(author.id.clone(), author);
        }
        let records = Rc::new(records);
        self.records
            .borrow_mut()
            .insert(vault.to_string(), records.clone());
        Ok(records)
    }

    /// The author of a line of a note in `vault`, by the rule the indexer uses. A
    /// record written after the catalog was built is read from its file, which no
    /// symbolic link below the vault leads to ([`read_record_file`]).
    fn author(&self, vault: &str, obs: &Observation, note: &ParsedNote) -> Result<Author> {
        let records = self.records(vault)?;
        if let Some(id) = obs.stamp.as_ref().and_then(|s| s.author_id.as_ref())
            && !records.contains_key(id)
            && let Some(dir) = self.root.vault_dir_named(vault)
            && let Ok(dir) = internal_dir_in(dir, &["authors"], false)
            && let Ok(RecordFile::Bytes(bytes)) = read_record_file(&dir.join(format!("{id}.md")))
            && let Ok(record) = parse_record(id, &bytes)
        {
            return Ok(record);
        }
        Ok(line_author(
            &self.root.config,
            &records,
            obs.stamp.as_ref(),
            note.author.as_deref(),
        ))
    }

    /// The file of a note, if `vault` is one the query may look in and `path` is a
    /// clean vault path to a regular `.md` file that no symbolic link leads to, that
    /// is outside every dot-directory, and that is no larger than [`MAX_NOTE_BYTES`].
    fn note_file(&self, vault: &str, path: &str) -> Option<PathBuf> {
        self.note_file_of_any_size(vault, path)
            .filter(|(_, len)| *len <= MAX_NOTE_BYTES)
            .map(|(file, _)| file)
    }

    /// True when `path` in `vault` would be a note's file ([`Env::note_file`]) but for
    /// its size: it is over [`MAX_NOTE_BYTES`], and neither indexed nor served.
    fn is_oversize_note(&self, vault: &str, path: &str) -> bool {
        self.note_file_of_any_size(vault, path)
            .is_some_and(|(_, len)| len > MAX_NOTE_BYTES)
    }

    /// [`Env::note_file`] whatever its size, with its size.
    fn note_file_of_any_size(&self, vault: &str, path: &str) -> Option<(PathBuf, u64)> {
        if !self.vaults.allows(vault) {
            return None;
        }
        if path.is_empty() || !path.ends_with(".md") || path.contains(['\\', '\0']) {
            return None;
        }
        let segments: Vec<&str> = path.split('/').collect();
        let (_, dirs) = segments.split_last()?;
        if segments
            .iter()
            .any(|s| s.is_empty() || matches!(*s, "." | ".."))
            || dirs.iter().any(|d| d.starts_with('.'))
        {
            return None;
        }
        let mut current = self.root.vault_dir_named(vault)?;
        let mut len = 0;
        for (i, segment) in segments.iter().enumerate() {
            current.push(segment);
            let meta = std::fs::symlink_metadata(&current).ok()?;
            let last = i + 1 == segments.len();
            if meta.file_type().is_symlink()
                || (last && !meta.is_file())
                || (!last && !meta.is_dir())
            {
                return None;
            }
            len = meta.len();
        }
        Some((current, len))
    }

    /// The bytes of a note as its file is now. `None` when there is no such file, and
    /// also when the file is there and cannot be read: a note met on the way to another
    /// answer (a backlink, a search hit) is then left out. [`Env::read_error`] tells
    /// the two apart for the note a call names.
    fn bytes(&self, vault: &str, path: &str) -> Option<Vec<u8>> {
        self.read_file(vault, path).ok().flatten()
    }

    /// The bytes of a note as its file is now. `Ok(None)` when there is no such file;
    /// `internal` when there is one and reading it fails.
    fn read_file(&self, vault: &str, path: &str) -> Result<Option<Vec<u8>>> {
        let Some(file) = self.note_file(vault, path) else {
            return Ok(None);
        };
        match std::fs::read(file) {
            Ok(bytes) => Ok(Some(bytes)),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(e) => Err(Error::io(format!("read note {path:?}"), e)),
        }
    }

    /// The error of reading a note that [`Env::live`] found absent: `internal` when the
    /// file is there and cannot be read, `Ok` when there is no such file.
    fn read_error(&self, vault: &str, path: &str) -> Result<()> {
        self.read_file(vault, path).map(drop)
    }

    /// Reads and parses a note as its file is now. `None` when there is no such file.
    fn live(&self, vault: &str, path: &str) -> Result<Option<Rc<LiveNote>>> {
        let key = (vault.to_string(), path.to_string());
        if let Some(known) = self.live.borrow().get(&key) {
            return Ok(known.clone());
        }
        self.live_of(vault, path, self.bytes(vault, path))
    }

    /// Parses a note from bytes just read with [`Env::bytes`], and remembers it.
    fn live_of(
        &self,
        vault: &str,
        path: &str,
        bytes: Option<Vec<u8>>,
    ) -> Result<Option<Rc<LiveNote>>> {
        let note = self.parse_live(vault, path, bytes)?;
        self.live
            .borrow_mut()
            .insert((vault.to_string(), path.to_string()), note.clone());
        Ok(note)
    }

    /// Parses a note from bytes just read with [`Env::bytes`], without remembering it:
    /// a search looks through every note once and keeps none.
    fn parse_live(
        &self,
        vault: &str,
        path: &str,
        bytes: Option<Vec<u8>>,
    ) -> Result<Option<Rc<LiveNote>>> {
        Ok(match bytes {
            Some(bytes) => {
                let text = String::from_utf8_lossy(&bytes).into_owned();
                let (parsed, front) = parse_text(path, &text, &bytes, &self.repo_ids);
                let checksum = note_checksum(&bytes);
                let row = self.row_by_path(vault, path)?;
                Some(Rc::new(LiveNote {
                    vault: vault.to_string(),
                    path: path.to_string(),
                    text,
                    front,
                    fresh: row.is_some_and(|r| r.checksum == checksum),
                    id: row.map(|r| r.id),
                    checksum,
                    parsed,
                }))
            }
            None => None,
        })
    }

    /// The drift of one anchor, computed now.
    fn check(&self, anchor: &Anchor, line: u32) -> Result<Drift> {
        let mut engine = self.engine.borrow_mut();
        let engine = engine.get_or_insert_with(|| DriftEngine::new(self.root, self.extract));
        let checked = engine.check(anchor)?;
        Ok(Drift {
            anchor: anchor.raw.clone(),
            line,
            drift: checked.state,
            basis: checked.basis,
            head: checked.head,
        })
    }

    /// The drift of every anchor of a note, in file order: from the catalog when it was
    /// built from this very file, else computed now.
    fn drifts(&self, note: &LiveNote) -> Result<Vec<Drift>> {
        let mut stored: HashMap<(u32, u32), (String, String, Option<Oid>)> = HashMap::new();
        if let (true, Some(id)) = (note.fresh, note.id) {
            let mut stmt = self.catalog.prepare(
                "SELECT line, ord, drift, basis, drift_head FROM link WHERE note_id = ?1",
            )?;
            let mut rows = stmt.query([id])?;
            while let Some(r) = rows.next()? {
                stored.insert((r.get(0)?, r.get(1)?), (r.get(2)?, r.get(3)?, r.get(4)?));
            }
        }
        let mut out = Vec::with_capacity(note.parsed.anchors.len());
        for (line, ord, anchor) in &note.parsed.anchors {
            let from_row = stored.get(&(*line, *ord)).and_then(|(drift, basis, head)| {
                Some(Drift {
                    anchor: anchor.raw.clone(),
                    line: *line,
                    drift: DriftState::parse(drift)?,
                    basis: DriftBasis::parse(basis)?,
                    head: *head,
                })
            });
            out.push(match from_row {
                Some(drift) => drift,
                None => self.check(anchor, *line)?,
            });
        }
        Ok(out)
    }

    /// The lines that supersede lines of a note, by the line id of the line they
    /// replace: each a line of a note the query may look in that the catalog holds a
    /// `supersedes` pointer from, and that the file still has as it was indexed.
    fn superseded(&self, note: &LiveNote) -> Result<Superseders> {
        let mut out = Superseders::new();
        let Some(id) = note.id else {
            return Ok(out);
        };
        let mut stmt = self.catalog.prepare(
            "SELECT r.to_line_id, n.vault, n.path, r.line, o.line_id
             FROM rel r
             JOIN note n ON n.id = r.note_id
             JOIN obs o ON o.note_id = r.note_id AND o.line = r.line
             WHERE r.to_note = ?1 AND r.type = 'supersedes' AND r.to_line_id IS NOT NULL
             ORDER BY n.vault, n.path, r.line",
        )?;
        let rows: Vec<(String, String, String, u32, String)> = stmt
            .query_map([id], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
            })?
            .collect::<rusqlite::Result<_>>()?;
        for (to_line_id, vault, path, line, line_id) in rows {
            if !self.vaults.allows(&vault) {
                continue;
            }
            let Some(by) = self.live(&vault, &path)? else {
                continue;
            };
            let still = by
                .parsed
                .observations
                .iter()
                .any(|o| o.line == line && o.line_id == line_id);
            if !still {
                continue;
            }
            let loc = by.line_loc(line, Some(&line_id));
            let list = out.entry(to_line_id).or_default();
            if !list.contains(&loc) {
                list.push(loc);
            }
        }
        Ok(out)
    }

    /// One observation line, in full.
    fn obs_line(
        &self,
        note: &LiveNote,
        obs: &Observation,
        drifts: &[Drift],
        superseded: &Superseders,
    ) -> Result<ObsLine> {
        let resolver = &self.vault_notes(&note.vault)?.resolver;
        // What only the index knows about this line: which write it came from, and
        // where a line that supersedes it closes its validity.
        let row: Option<(String, Option<String>, Option<String>)> = match note.id {
            Some(id) => self
                .catalog
                .query_row(
                    "SELECT line_id, valid_to, write_id FROM obs WHERE note_id = ?1 AND line = ?2",
                    (id, obs.line),
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
                )
                .optional()?
                .filter(|(line_id, _, _): &(String, _, _)| *line_id == obs.line_id),
            None => None,
        };
        let (indexed_to, write_id) = match row {
            Some((_, valid_to, write_id)) => (valid_to, write_id),
            None => (None, None),
        };
        let valid = valid_from(obs).map(|from| Validity {
            from,
            to: effective_end(obs).or(indexed_to),
        });
        let on_line = note.parsed.pointers.iter().filter(|p| p.line == obs.line);
        let mut sources = Vec::new();
        let mut pointers = Vec::new();
        for pointer in on_line {
            if pointer.type_ == "src" {
                sources.push(SourceRef {
                    target: pointer.target.clone(),
                    at: pointer.at.clone(),
                    resolved: resolver.resolve(&pointer.target, true).is_some(),
                });
            } else if let (Some(type_), Some(line_id)) =
                (PointerType::parse(&pointer.type_), &pointer.to_line_id)
                && REVIEW_CATEGORIES.iter().any(|(c, _)| *c == obs.category)
            {
                // Of the notes the name could mean, any that holds the line.
                let mut resolved = false;
                for i in resolver.candidates(&pointer.target) {
                    if self.line_exists(&note.vault, resolver.path(i), line_id)? {
                        resolved = true;
                        break;
                    }
                }
                pointers.push(Pointer {
                    type_,
                    target: pointer.target.clone(),
                    line_id: line_id.clone(),
                    resolved,
                });
            }
        }
        Ok(ObsLine {
            loc: note.line_loc(obs.line, Some(&obs.line_id)),
            category: canonical_category(&obs.category).to_string(),
            provenance: obs.provenance,
            author: self.author(&note.vault, obs, &note.parsed)?,
            written: obs.stamp.as_ref().map(|s| s.date.to_string()),
            date: obs.obs_date.map(|d| d.to_string()),
            valid,
            sources,
            unsourced: obs.unsourced.clone(),
            pointers,
            anchors: drifts
                .iter()
                .filter(|d| d.line == obs.line)
                .cloned()
                .collect(),
            write_id,
            superseded_by: superseded.get(&obs.line_id).cloned().unwrap_or_default(),
        })
    }

    /// True when the note at `path` holds an observation line with this id, as its
    /// file is now.
    fn line_exists(&self, vault: &str, path: &str, line_id: &str) -> Result<bool> {
        Ok(self.live(vault, path)?.is_some_and(|note| {
            note.parsed
                .observations
                .iter()
                .any(|o| o.line_id == line_id)
        }))
    }

    /// The note a name means in one vault: a vault path, with or without `.md`, or a
    /// title; when no title matches exactly, a title that differs only in case.
    /// `Ok(None)` when it means none; `ambiguous` when a title names several notes.
    fn named_in(&self, vault: &str, name: &str) -> Result<Option<String>> {
        // A path names its file even when the catalog has not seen the file yet.
        for path in [name.to_string(), format!("{name}.md")] {
            if let Some(file) = self.note_file(vault, &path) {
                // On a file system that ignores case the caller may have spelled the
                // path another way than the vault does; the vault's spelling is the
                // note's path.
                let dir = self
                    .root
                    .vault_dir_named(vault)
                    .and_then(|dir| std::fs::canonicalize(dir).ok());
                let spelled = std::fs::canonicalize(&file).ok().and_then(|real| {
                    let rel = real.strip_prefix(dir?).ok()?.to_str()?.to_string();
                    Some(rel.replace(std::path::MAIN_SEPARATOR, "/"))
                });
                return Ok(Some(spelled.unwrap_or(path)));
            }
        }
        let VaultNotes { resolver, rows } = self.vault_notes(vault)?;
        // The title as written; when no note has it, the title with case ignored. A
        // caller that types "pricing" for the note titled "Pricing" means that note.
        let exact = resolver.titled(name);
        let loose;
        let titled: &[usize] = if exact.is_empty() {
            loose = resolver.titled_ignoring_case(name);
            &loose
        } else {
            exact
        };
        match titled {
            [] => Ok(None),
            [one] => Ok(Some(rows[*one].path.clone())),
            many => Err(Error::Ambiguous {
                message: format!("{} notes have the title {name:?}", many.len()),
                candidates: many.iter().map(|i| Loc::Note(row_loc(&rows[*i]))).collect(),
            }),
        }
    }

    /// The note a `read` or `links` call names (contract 7.6): in `vault` when it is
    /// given, else in every vault the query may look in. A name that means a note in
    /// exactly one vault resolves there; in several it is `ambiguous`. A vault outside
    /// the query is one that holds nothing, so the answer is `not_found`, and its
    /// existence does not show.
    fn named(&self, vault: Option<&str>, name: &str) -> Result<(String, String)> {
        let name = name.trim();
        let vaults = match vault {
            Some(vault) => vec![vault.to_string()],
            None => self.vault_list()?,
        };
        let mut found: Vec<(String, String)> = Vec::new();
        for vault in &vaults {
            if let Some(path) = self.named_in(vault, name)? {
                found.push((vault.clone(), path));
            }
        }
        if found.is_empty() {
            // A note over the size limit is not served: it is `not_found` (contract
            // 3.3), and the answer says why, as `note_append` does.
            if let Some(vault) = vaults.iter().find(|vault| {
                self.is_oversize_note(vault, name)
                    || self.is_oversize_note(vault, &format!("{name}.md"))
            }) {
                return Err(Error::not_found(format!(
                    "the note {name:?} in vault {vault} is larger than {} MiB, the most the server reads: it is not indexed or served (status counts it under vault.skipped.oversize)",
                    MAX_NOTE_BYTES / (1024 * 1024)
                )));
            }
        }
        match found.len() {
            0 => Err(Error::not_found(match vault {
                Some(vault) => format!(
                    "no note in vault {vault} has the path or the title {name:?} (a title is matched whole, with case ignored only when no title matches exactly; frontmatter aliases are not looked at)"
                ),
                None => format!(
                    "no note has the path or the title {name:?} (a title is matched whole, with case ignored only when no title matches exactly; frontmatter aliases are not looked at)"
                ),
            })),
            1 => Ok(found.remove(0)),
            n => {
                let mut candidates = Vec::with_capacity(n);
                for (vault, path) in &found {
                    let checksum = match self.row_by_path(vault, path)? {
                        Some(row) => row.checksum.clone(),
                        None => self
                            .live(vault, path)?
                            .map(|note| note.checksum.clone())
                            .unwrap_or_default(),
                    };
                    candidates.push(Loc::Note(NoteLoc {
                        vault: vault.clone(),
                        note: path.clone(),
                        checksum,
                        lines: None,
                        line_id: None,
                    }));
                }
                Err(Error::Ambiguous {
                    message: format!(
                        "{n} vaults hold a note named {name:?}: give vault to choose one"
                    ),
                    candidates,
                })
            }
        }
    }
}

fn author_matches(filter: &AuthorFilter, author: &Author) -> bool {
    // A note line has no person: that is a commit's author after mailmap.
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
    filter.id.as_ref().is_none_or(|id| *id == author.id)
        && filter.kind.is_none_or(|kind| kind == author.kind)
        && filter
            .principal
            .as_ref()
            .is_none_or(|p| answers_for(author, p))
        && filter.agent.as_ref().is_none_or(|a| acted(author, a))
        && model_ok
}

/// The `principal` of an author filter, read in version 2 terms: version 1's principal
/// split into the identity the work is for and the owner of each agent (contract 7.5).
/// True when `name` is the chain's first name or the name of an owner.
fn answers_for(author: &Author, name: &str) -> bool {
    author.for_whom_name() == name
        || author
            .owners
            .values()
            .any(|owner| owner.split_once(':').is_some_and(|(_, n)| n == name))
}

/// The `agent` of an author filter (contract 7.6): true when `name` is the name of an
/// agent anywhere in the chain, the actor or one it acted for. A version 1 author is a
/// chain with one agent, its actor.
fn acted(author: &Author, name: &str) -> bool {
    author.actor_name() == name
        || author
            .chain
            .iter()
            .any(|identity| identity.strip_prefix("agent:") == Some(name))
}

/// `agent@id`, the way a stamp names an author: the key of an author group.
fn author_key(author: &Author) -> String {
    format!("{}@{}", author.actor_name(), author.id)
}

fn groups_of(keys: impl Iterator<Item = String>) -> Vec<Group> {
    let mut counts: BTreeMap<String, u64> = BTreeMap::new();
    for key in keys {
        *counts.entry(key).or_default() += 1;
    }
    groups_from(counts)
}

/// Groups from their counts, in contract order: count descending, then key.
fn groups_from(counts: BTreeMap<String, u64>) -> Vec<Group> {
    let mut groups: Vec<Group> = counts
        .into_iter()
        .map(|(key, count)| Group { key, count })
        .collect();
    groups.sort_by(|a, b| b.count.cmp(&a.count).then_with(|| a.key.cmp(&b.key)));
    groups
}

// ---------------------------------------------------------------------------
// search
// ---------------------------------------------------------------------------

/// The most hits one note search ranks. A hit is kept in compact form ([`Ranked`]) until
/// the order is known, and only the hits a caller asks for are built in full; past this
/// many the scan stops, and [`Ranking::stopped`] says in which note.
pub(crate) const MAX_RANKED_HITS: usize = 100_000;

/// A note the scan looked in: where it is, and the checksum of the bytes it read, so
/// that the hits built later come from the same bytes.
struct ScanNote {
    vault: String,
    path: String,
    checksum: String,
}

/// A hit as the ranking keeps it until the page is known.
#[derive(Clone, Copy, Debug)]
struct Ranked {
    score: f64,
    /// Index into [`Ranking::notes`], which is the order of vault and path.
    note: u32,
    /// 0 for a hit on the note as a whole.
    line: u32,
    /// How many of the query's words the line (or the title) holds.
    words: u32,
}

/// One hit as the scan meets it, for a sink to keep or count.
struct Met<'a> {
    note: &'a LiveNote,
    /// The note's place among the notes of [`Scan::notes`].
    note_at: usize,
    /// 0 for a hit on the note as a whole.
    line: u32,
    words: usize,
    /// The score before the note's rank multiplies it.
    score: f64,
    category: Option<&'a str>,
    /// Only when the scan was asked for authors.
    author: Option<&'a Author>,
}

/// What a scan leaves besides the hits it handed to its sink.
struct Scan {
    /// Every note that holds the query, in the order of vault and path.
    notes: Vec<ScanNote>,
    /// f(t) and D of each of `notes`, when the full-text index ranks them.
    note_terms: Option<Vec<NoteTerms>>,
    /// The full-text terms of a `words` query.
    terms: Vec<(String, Vec<String>)>,
}

/// The hits of a search in compact form, scored.
struct Ranking {
    notes: Vec<ScanNote>,
    hits: Vec<Ranked>,
    /// The scan stopped at [`MAX_RANKED_HITS`] inside this note of [`Ranking::notes`]:
    /// the hits rank the notes before it and the lines of it read so far.
    stopped: Option<usize>,
}

/// The words of a `words` search that the full-text index can look for: each word of
/// [`query_words`] that holds a letter or a digit, as the FTS5 prefix phrase `"word"*`
/// and as its tokens (see [`tokens`]), once each. A control character never reaches a
/// phrase: it separates words.
fn fts_terms(query: &str) -> Vec<(String, Vec<String>)> {
    let mut terms: Vec<(String, Vec<String>)> = Vec::new();
    for word in query_words(query).filter(|w| w.chars().any(char::is_alphanumeric)) {
        let phrase: Vec<String> = tokens(word).collect();
        if !terms.iter().any(|(_, p)| *p == phrase) {
            terms.push((format!("\"{}\"*", word.replace('"', "\"\"")), phrase));
        }
    }
    terms
}

/// The FTS5 query for the words of a search: every term of [`fts_terms`], joined by
/// AND, or by OR for a search on any word. `None` when there is none.
fn fts_query(terms: &[(String, Vec<String>)], any: bool) -> Option<String> {
    let terms: Vec<&str> = terms.iter().map(|(fts, _)| fts.as_str()).collect();
    (!terms.is_empty()).then(|| terms.join(if any { " OR " } else { " AND " }))
}

// The note ranking: FTS5's own bm25 (k1, b, and the column weights `search` always
// used: 4 for the title, 1 for the body), computed here instead of by SQLite. SQLite's
// bm25() takes its statistics from the whole `note_text` table, which holds every
// vault; the score of a readable note then told a caller how often a word occurs in
// vaults it cannot read (finding A1). Here every statistic comes from the notes the
// query may look in:
//
//   N      notes the query may look in
//   n(t)   those of them the index says hold term t
//   f(t)   4 * (title tokens t matches) + (body tokens t matches), of the note as it is
//   D      tokens of title and body;  avgdl = mean D over the notes ranked
//   idf(t) = ln((N - n(t) + 0.5) / (n(t) + 0.5)), or 1e-6 when that is not positive
//   score  = sum over t of idf(t) * f(t) * (K1 + 1) / (f(t) + K1 * (1 - B + B * D / avgdl))
//
// FTS5 takes avgdl over every row; here it is over the notes that hold the query, so
// that no note needs reading only for its length.
const NOTE_K1: f64 = 1.2;
const NOTE_B: f64 = 0.75;
const NOTE_TITLE_WEIGHT: f64 = 4.0;

/// The tokens of a text as FTS5's `unicode61` tokenizer sees them, near enough: runs of
/// letters and digits, in lower case. (unicode61 also folds diacritics; a word that
/// differs only in those is still a candidate, it only adds nothing to the score.)
fn tokens(text: &str) -> impl Iterator<Item = String> + '_ {
    text.split(|c: char| !c.is_alphanumeric())
        .filter(|t| !t.is_empty())
        .map(str::to_lowercase)
}

/// How often the prefix phrase `phrase` occurs in `toks`: the tokens in order, the last
/// one as a prefix.
fn phrase_count(toks: &[String], phrase: &[String]) -> usize {
    let Some((last, head)) = phrase.split_last() else {
        return 0;
    };
    if toks.len() < phrase.len() {
        return 0;
    }
    toks.windows(phrase.len())
        .filter(|w| w[..head.len()] == *head && w[head.len()].starts_with(last.as_str()))
        .count()
}

/// What the score of one note is computed from: `f(t)` per term, and `D`.
struct NoteTerms {
    freq: Vec<f64>,
    len: f64,
}

impl NoteTerms {
    fn of(note: &LiveNote, terms: &[(String, Vec<String>)]) -> NoteTerms {
        let title: Vec<String> = tokens(&note.parsed.title).collect();
        let lines = note.lines();
        let body: Vec<String> = lines[note.front.min(lines.len())..]
            .iter()
            .flat_map(|l| tokens(l))
            .collect();
        NoteTerms {
            freq: terms
                .iter()
                .map(|(_, phrase)| {
                    NOTE_TITLE_WEIGHT * phrase_count(&title, phrase) as f64
                        + phrase_count(&body, phrase) as f64
                })
                .collect(),
            len: (title.len() + body.len()) as f64,
        }
    }
}

/// The bm25 of each note of `notes`, from the statistics above. `held[t]` is n(t),
/// `total` is N.
fn note_scores(notes: &[NoteTerms], held: &[usize], total: usize) -> Vec<f64> {
    let n = total as f64;
    let idf: Vec<f64> = held
        .iter()
        .map(|&h| {
            let h = h as f64;
            let idf = ((n - h + 0.5) / (h + 0.5)).ln();
            if idf > 0.0 { idf } else { 1e-6 }
        })
        .collect();
    let avgdl = if notes.is_empty() {
        1.0
    } else {
        (notes.iter().map(|t| t.len).sum::<f64>() / notes.len() as f64).max(1.0)
    };
    notes
        .iter()
        .map(|t| {
            let norm = NOTE_K1 * (1.0 - NOTE_B + NOTE_B * t.len / avgdl);
            let score: f64 = t
                .freq
                .iter()
                .zip(&idf)
                .map(|(&f, &idf)| idf * f * (NOTE_K1 + 1.0) / (f + norm))
                .sum();
            // A note the index matched on a form the tokens above do not see (a
            // diacritic) still ranks, below every other.
            score.max(1e-9)
        })
        .collect()
}

/// The ids of the notes the full-text index says match `fts`, among `notes`: the rows
/// of other vaults are dropped before anything is counted.
fn fts_ids(catalog: &Connection, notes: &Notes, fts: &str) -> Result<HashSet<i64>> {
    let mut stmt =
        catalog.prepare_cached("SELECT rowid FROM note_text WHERE note_text MATCH ?1")?;
    let mut ids = HashSet::new();
    let mut rows = stmt.query([fts])?;
    while let Some(r) = rows.next()? {
        let id: i64 = r.get(0)?;
        if notes.by_id.contains_key(&id) {
            ids.insert(id);
        }
    }
    Ok(ids)
}

/// The fewest words of a query of `words` different words that a partial match holds:
/// half of them, rounded up.
pub(crate) fn partial_floor(words: usize) -> usize {
    words.div_ceil(2).max(1)
}

/// The dates a line's own date covers: the observation date, else the stamp date.
fn own_date(obs: &Observation) -> Option<NoteDate> {
    obs.obs_date.or(obs.stamp.as_ref().map(|s| s.date))
}

/// Looks for the query in every note it may look in and hands each hit to `sink`, which
/// may stop the scan. With `any`, a `words` search for partial matches: a line (or a
/// title) is a hit when it holds at least [`partial_floor`] of the query's words, the
/// note need not hold the others. `authors` computes the author of every observation
/// hit, which a filter on the author computes anyway.
///
/// Nothing a hit needs only for its answer is computed here, and no note is kept: a
/// note is parsed, looked through and let go.
fn scan(
    env: &Env<'_>,
    query: &NoteQuery,
    any: bool,
    authors: bool,
    sink: &mut dyn FnMut(Met<'_>) -> ControlFlow<()>,
) -> Result<Scan> {
    let regexes = query.pattern.regexes()?;
    let floor = if any { partial_floor(regexes.len()) } else { 1 };
    let notes = env.notes()?;
    let rows = notes.by_vault.values().flat_map(|v| v.rows.iter());
    let line_filters = !query.kinds.is_empty()
        || query.author.is_some()
        || query.since.is_some()
        || query.until.is_some()
        || query.as_of.is_some();

    // Candidates. In words mode the full-text table names the notes that hold every
    // word, and they are ranked from the notes the query may look in only; a literal or
    // a regular expression is looked for in every note.
    let terms = if query.pattern.mode == SearchMode::Words {
        fts_terms(&query.pattern.query)
    } else {
        Vec::new()
    };
    let candidates: Option<HashSet<i64>> = match fts_query(&terms, any) {
        Some(fts) => Some(fts_ids(env.catalog, notes, &fts)?),
        None => None,
    };
    let mut out = Scan {
        notes: Vec::new(),
        note_terms: candidates.is_some().then(Vec::new),
        terms,
    };

    // An expression matched against a whole text finds at least what it finds line by
    // line, unless it anchors to the start or end of the text or sets its own flags.
    let whole_text_check = query.pattern.mode != SearchMode::Regex
        || !["\\A", "\\z", "(?"]
            .iter()
            .any(|special| query.pattern.query.contains(special));

    // Compiled once for the call, not once per note.
    let glob = query.path.as_deref().map(PathGlob::new);
    for row in rows {
        if glob.as_ref().is_some_and(|glob| !glob.matches(&row.path)) {
            continue;
        }
        if candidates
            .as_ref()
            .is_some_and(|ids| !ids.contains(&row.id))
        {
            continue;
        }
        let key = (row.vault.clone(), row.path.clone());
        let known = env.live.borrow().get(&key).cloned();
        let note = match known {
            Some(note) => note,
            None => {
                let Some(bytes) = env.bytes(&row.vault, &row.path) else {
                    continue;
                };
                // Most notes hold nothing of the query, and reading that off the raw
                // text is far cheaper than parsing the note first.
                if whole_text_check
                    && !bytes.contains(&b'\r')
                    && let Ok(text) = std::str::from_utf8(&bytes)
                {
                    let stem = file_stem(&row.path);
                    let held = regexes
                        .iter()
                        .filter(|re| {
                            re.is_match(text) || re.is_match(&row.title) || re.is_match(stem)
                        })
                        .count();
                    let possible = if any {
                        held >= floor
                    } else {
                        held == regexes.len()
                    };
                    if !possible {
                        continue;
                    }
                }
                // Parsed for this scan only: a search over many notes keeps none.
                env.parse_live(&row.vault, &row.path, Some(bytes))?
            }
        };
        let Some(note) = note else {
            continue;
        };
        let lines = note.lines();
        let title = &note.parsed.title;
        // Every expression matches somewhere in the note, as for any other text.
        // For partial matches a line must hold enough words by itself.
        let everywhere = any
            || regexes
                .iter()
                .all(|re| re.is_match(title) || lines.iter().any(|l| re.is_match(l)));
        if !everywhere {
            continue;
        }
        let note_at = out.notes.len();
        out.notes.push(ScanNote {
            vault: note.vault.clone(),
            path: note.path.clone(),
            checksum: note.checksum.clone(),
        });
        if let Some(note_terms) = &mut out.note_terms {
            note_terms.push(NoteTerms::of(&note, &out.terms));
        }
        // The words a text holds; with `any`, 0 when that is fewer than the floor.
        let matched = |text: &str| {
            let n = regexes.iter().filter(|re| re.is_match(text)).count();
            if n < floor { 0 } else { n }
        };
        // The note's rank multiplies these once every note is known.
        let line_score = |n: usize| 0.5 + 0.5 * n as f64 / regexes.len().max(1) as f64;
        let met = |line: u32, words: usize, score: f64| Met {
            note: &note,
            note_at,
            line,
            words,
            score,
            category: None,
            author: None,
        };

        let title_words = matched(title);
        if !line_filters
            && (title_words == regexes.len() || (any && title_words > 0))
            && sink(met(0, title_words, 2.0)).is_break()
        {
            return Ok(out);
        }
        if note.parsed.layer == Layer::Source {
            if line_filters {
                continue;
            }
            for (i, line) in lines.iter().enumerate() {
                let n = matched(line);
                if n == 0 {
                    continue;
                }
                if sink(met(i as u32 + 1, n, line_score(n))).is_break() {
                    return Ok(out);
                }
            }
            continue;
        }
        let mut superseded: Option<Superseders> = None;
        for obs in &note.parsed.observations {
            let Some(line) = (obs.line as usize)
                .checked_sub(1)
                .and_then(|i| lines.get(i))
            else {
                continue;
            };
            let n = matched(line);
            if n == 0 {
                continue;
            }
            let category = canonical_category(&obs.category);
            if !query.kinds.is_empty()
                && !query
                    .kinds
                    .iter()
                    .any(|k| canonical_category(k) == category)
            {
                continue;
            }
            if query.since.is_some() || query.until.is_some() {
                let Some(date) = own_date(obs) else {
                    continue;
                };
                if query
                    .since
                    .is_some_and(|since| date.end_unix() <= since.start_unix())
                    || query
                        .until
                        .is_some_and(|until| date.start_unix() >= until.end_unix())
                {
                    continue;
                }
            }
            let author = if authors || query.author.is_some() {
                Some(env.author(&note.vault, obs, &note.parsed)?)
            } else {
                None
            };
            if let (Some(filter), Some(author)) = (&query.author, &author)
                && !author_matches(filter, author)
            {
                continue;
            }
            if let Some(as_of) = query.as_of {
                // A superseding line may have closed the validity.
                if superseded.is_none() {
                    superseded = Some(env.superseded(&note)?);
                }
                let superseded = superseded.as_ref().expect("just set");
                let full = env.obs_line(&note, obs, &[], superseded)?;
                let day = as_of.first_day();
                let on_that_day = full
                    .valid
                    .as_ref()
                    .is_some_and(|v| v.from <= day && v.to.as_ref().is_none_or(|to| day < *to));
                if !on_that_day {
                    continue;
                }
            }
            let hit = Met {
                category: Some(category),
                author: author.as_ref(),
                ..met(obs.line, n, line_score(n))
            };
            if sink(hit).is_break() {
                return Ok(out);
            }
        }
    }
    Ok(out)
}

/// The hits of a search in compact form, with their scores, in no particular order. The
/// score of a hit is its line's score times its note's full-text rank; with `any`, the
/// number of words it holds plus its share of the best of those as a fraction below
/// one, so that more words always rank first. At most `max_hits` are kept
/// ([`MAX_RANKED_HITS`]); the scan stops at the first hit past them.
fn rank(env: &Env<'_>, query: &NoteQuery, any: bool, max_hits: usize) -> Result<Ranking> {
    let mut hits: Vec<Ranked> = Vec::new();
    let mut stopped = None;
    let scan = scan(env, query, any, false, &mut |met| {
        if hits.len() == max_hits {
            stopped = Some(met.note_at);
            return ControlFlow::Break(());
        }
        hits.push(Ranked {
            score: met.score,
            note: met.note_at as u32,
            line: met.line,
            words: met.words as u32,
        });
        ControlFlow::Continue(())
    })?;
    if let Some(note_terms) = &scan.note_terms {
        let notes = env.notes()?;
        let mut held = Vec::with_capacity(scan.terms.len());
        for (fts, _) in &scan.terms {
            held.push(fts_ids(env.catalog, notes, fts)?.len());
        }
        let scores = note_scores(note_terms, &held, notes.by_id.len());
        for hit in &mut hits {
            hit.score *= scores[hit.note as usize];
        }
    }
    if any {
        let best = best_score(hits.iter().map(|h| h.score));
        for hit in &mut hits {
            let share = if best > 0.0 {
                (hit.score / best).clamp(0.0, 1.0)
            } else {
                1.0
            };
            hit.score = hit.words as f64 + 0.5 * share;
        }
    }
    Ok(Ranking {
        notes: scan.notes,
        hits,
        stopped,
    })
}

/// The best finite score of a list, or 0.
fn best_score(scores: impl Iterator<Item = f64>) -> f64 {
    scores.filter(|s| s.is_finite()).fold(0.0_f64, f64::max)
}

impl Ranking {
    /// Vault, path and line: the order of hits of equal score (contract 3.2).
    fn place(&self, hit: &Ranked) -> (&str, &str, u32) {
        let note = &self.notes[hit.note as usize];
        (&note.vault, &note.path, hit.line)
    }

    /// Contract 3.2: score descending, then vault, path and line ascending.
    fn sort(&mut self) {
        let mut hits = std::mem::take(&mut self.hits);
        hits.sort_by(|a, b| {
            b.score
                .total_cmp(&a.score)
                .then_with(|| self.place(a).cmp(&self.place(b)))
        });
        self.hits = hits;
    }

    /// Each score replaced by its share of the best ([`score_share`]), and the hits in
    /// the order of that share, then vault, path and line: the order a search answer
    /// that merges scopes gives them.
    fn sort_by_share(&mut self) {
        let best = best_score(self.hits.iter().map(|h| h.score));
        for hit in &mut self.hits {
            hit.score = score_share(hit.score, best);
        }
        self.sort();
    }
}

/// The hits of `picked`, built in full from the notes the scan read: `None` when a note
/// changed since, so that its lines may not be the ones ranked.
fn build(
    env: &Env<'_>,
    query: &NoteQuery,
    any: bool,
    notes: &[ScanNote],
    picked: &[Ranked],
) -> Result<Option<Vec<Hit>>> {
    // What a note's hits share, worked out once per note.
    struct Shared {
        note: Rc<LiveNote>,
        drifts: Option<Vec<Drift>>,
        superseded: Option<Superseders>,
    }
    let mut shared: HashMap<u32, Shared> = HashMap::new();
    let mut out = Vec::with_capacity(picked.len());
    for ranked in picked {
        let entry = match shared.entry(ranked.note) {
            std::collections::hash_map::Entry::Occupied(known) => known.into_mut(),
            std::collections::hash_map::Entry::Vacant(slot) => {
                let scanned = &notes[ranked.note as usize];
                let note = match env.live(&scanned.vault, &scanned.path)? {
                    Some(note) if note.checksum == scanned.checksum => note,
                    _ => return Ok(None),
                };
                slot.insert(Shared {
                    note,
                    drifts: None,
                    superseded: None,
                })
            }
        };
        let note = entry.note.clone();
        let lines = note.lines();
        let mut hit = if ranked.line == 0 {
            note_hit(
                query,
                note.loc(),
                ranked.score,
                None,
                None,
                None,
                Vec::new(),
            )
        } else if note.parsed.layer == Layer::Source {
            let text = lines.get(ranked.line as usize - 1).copied();
            note_hit(
                query,
                note.line_loc(ranked.line, None),
                ranked.score,
                text,
                None,
                None,
                Vec::new(),
            )
        } else {
            let Some(obs) = note
                .parsed
                .observations
                .iter()
                .find(|o| o.line == ranked.line)
            else {
                return Ok(None);
            };
            let author = env.author(&note.vault, obs, &note.parsed)?;
            if entry.superseded.is_none() {
                entry.superseded = Some(env.superseded(&note)?);
            }
            if query.detailed && entry.drifts.is_none() {
                entry.drifts = Some(env.drifts(&note)?);
            }
            let superseded = entry.superseded.as_ref().expect("just set");
            let full = if query.detailed {
                Some(env.obs_line(
                    &note,
                    obs,
                    entry.drifts.as_deref().unwrap_or(&[]),
                    superseded,
                )?)
            } else {
                None
            };
            note_hit(
                query,
                note.line_loc(obs.line, Some(&obs.line_id)),
                ranked.score,
                lines.get(obs.line as usize - 1).copied(),
                full,
                Some(&author),
                superseded.get(&obs.line_id).cloned().unwrap_or_default(),
            )
        };
        if any {
            hit.matched = Some(ranked.words);
        }
        out.push(hit);
    }
    Ok(Some(out))
}

/// A notes hit as an answer gives it.
fn note_hit(
    query: &NoteQuery,
    loc: NoteLoc,
    score: f64,
    text: Option<&str>,
    line: Option<ObsLine>,
    by: Option<&Author>,
    superseded_by: Vec<NoteLoc>,
) -> Hit {
    Hit {
        loc: Loc::Note(loc),
        scope: Scope::Notes,
        score,
        refs: None,
        tier: None,
        by: by.map(|author| By {
            actor: author.actor.clone(),
            kind: author.kind,
        }),
        text: (query.detailed)
            .then(|| text.map(|t| vec![t.to_string()]))
            .flatten(),
        signature: None,
        line: if query.detailed { line } else { None },
        commit: None,
        matched: None,
        cut: None,
        superseded_by,
    }
}

/// How often a note search starts over when a note changes between its ranking and
/// the building of its hits.
const ATTEMPTS: usize = 3;

pub(crate) fn search_impl(
    catalog: &Connection,
    root: &Root,
    query: &NoteQuery,
    extract: ExtractFn<'_>,
) -> Result<Vec<Hit>> {
    search_list(catalog, root, query, extract, false)
}

/// [`search_impl`] for the best partial matches of a `words` query: the lines that hold
/// at least half its words, most words first (see [`scan`]).
pub(crate) fn search_partial_impl(
    catalog: &Connection,
    root: &Root,
    query: &NoteQuery,
    extract: ExtractFn<'_>,
) -> Result<Vec<Hit>> {
    search_list(catalog, root, query, extract, true)
}

fn search_list(
    catalog: &Connection,
    root: &Root,
    query: &NoteQuery,
    extract: ExtractFn<'_>,
    any: bool,
) -> Result<Vec<Hit>> {
    for _ in 0..ATTEMPTS {
        let env = Env::new(catalog, root, &query.vaults, extract);
        let mut ranking = rank(&env, query, any, MAX_RANKED_HITS)?;
        ranking.sort();
        if query.limit > 0 {
            ranking.hits.truncate(query.limit);
        }
        if let Some(hits) = build(&env, query, any, &ranking.notes, &ranking.hits)? {
            return Ok(hits);
        }
    }
    Err(changed_under())
}

fn changed_under() -> Error {
    Error::not_indexed(
        "the notes changed under this search several times in a row; make the call again",
    )
}

/// A note search in compact form: every hit it ranked, a few bytes each, with its score
/// as a share of the best ([`score_share`]), in the order a search answer that merges
/// scopes gives them (the share descending, then vault, path and line). No hit is built
/// until [`search_build_impl`] is asked for it, so a page of any depth builds only the
/// hits it shows.
pub struct NoteRanking {
    ranking: Ranking,
    /// A ranking of partial matches: each hit built carries how many words it holds.
    any: bool,
}

impl NoteRanking {
    /// How many hits were ranked.
    pub fn len(&self) -> usize {
        self.ranking.hits.len()
    }

    pub fn is_empty(&self) -> bool {
        self.ranking.hits.is_empty()
    }

    /// The score of hit `i`: its share of the best score of the search, rounded as
    /// [`score_share`] rounds it.
    pub fn score(&self, i: usize) -> f64 {
        self.ranking.hits[i].score
    }

    /// Vault, path and line of hit `i`; line 0 for a hit on the note as a whole.
    pub fn place(&self, i: usize) -> (&str, &str, u32) {
        self.ranking.place(&self.ranking.hits[i])
    }

    /// The search met more than [`MAX_RANKED_HITS`] hits and stopped inside this note,
    /// as (vault, path).
    pub fn stopped(&self) -> Option<(&str, &str)> {
        self.ranking.stopped.map(|i| {
            let note = &self.ranking.notes[i];
            (note.vault.as_str(), note.path.as_str())
        })
    }
}

/// Ranks a search ([`NoteRanking`]), keeping at most [`MAX_RANKED_HITS`] hits.
pub(crate) fn search_ranking_impl(
    catalog: &Connection,
    root: &Root,
    query: &NoteQuery,
    extract: ExtractFn<'_>,
    any: bool,
) -> Result<NoteRanking> {
    let env = Env::new(catalog, root, &query.vaults, extract);
    ranking_in(&env, query, any, MAX_RANKED_HITS)
}

/// [`search_ranking_impl`] in one environment, ranking at most `max_hits` hits.
fn ranking_in(env: &Env<'_>, query: &NoteQuery, any: bool, max_hits: usize) -> Result<NoteRanking> {
    let mut ranking = rank(env, query, any, max_hits)?;
    ranking.sort_by_share();
    Ok(NoteRanking { ranking, any })
}

/// Builds hits `picked` of `ranking` in full, in the order given, from the notes as
/// they are now: `None` when one of their notes changed since it was ranked, so that
/// its lines may not be the ones ranked; the caller starts over. Only the notes those
/// hits fall in are read.
pub(crate) fn search_build_impl(
    catalog: &Connection,
    root: &Root,
    query: &NoteQuery,
    ranking: &NoteRanking,
    picked: &[usize],
    extract: ExtractFn<'_>,
) -> Result<Option<Vec<Hit>>> {
    let env = Env::new(catalog, root, &query.vaults, extract);
    build_in(&env, query, ranking, picked)
}

/// [`search_build_impl`] in one environment.
fn build_in(
    env: &Env<'_>,
    query: &NoteQuery,
    ranking: &NoteRanking,
    picked: &[usize],
) -> Result<Option<Vec<Hit>>> {
    let hits: Vec<Ranked> = picked.iter().map(|&i| ranking.ranking.hits[i]).collect();
    build(env, query, ranking.any, &ranking.ranking.notes, &hits)
}

pub(crate) fn search_groups_impl(
    catalog: &Connection,
    root: &Root,
    query: &NoteQuery,
    group_by: &str,
    extract: ExtractFn<'_>,
) -> Result<Vec<Group>> {
    if !matches!(group_by, "path" | "kind" | "author") {
        return Err(Error::invalid(
            "group_by",
            format!("notes are grouped by path, kind or author, not by {group_by:?}"),
        ));
    }
    let env = Env::new(catalog, root, &query.vaults, extract);
    // Counted as the scan meets them: a group per key, not a record per hit.
    let mut counts: BTreeMap<String, u64> = BTreeMap::new();
    scan(&env, query, false, group_by == "author", &mut |met| {
        // A root has several vaults, and a path is one note only with its vault.
        let key = match group_by {
            "path" => format!("{}:{}", met.note.vault, met.note.path),
            "kind" => met.category.unwrap_or_default().to_string(),
            _ => met.author.map(author_key).unwrap_or_default(),
        };
        *counts.entry(key).or_default() += 1;
        ControlFlow::Continue(())
    })?;
    Ok(groups_from(counts))
}

// ---------------------------------------------------------------------------
// read
// ---------------------------------------------------------------------------

#[expect(clippy::too_many_arguments, reason = "one per read tool parameter")]
pub(crate) fn read_impl(
    catalog: &Connection,
    root: &Root,
    vaults: &Vaults,
    vault: Option<&str>,
    name: &str,
    span: Option<Lines>,
    max_lines: u32,
    detailed: bool,
    extract: ExtractFn<'_>,
) -> Result<ReadResult> {
    let env = Env::new(catalog, root, vaults, extract);
    let (vault, path) = env.named(vault, name)?;
    let Some(note) = env.live(&vault, &path)? else {
        // A note that is there and cannot be read is a failure of the server, not a
        // note that does not exist (contract 3.3).
        env.read_error(&vault, &path)?;
        return Err(Error::not_found(format!("note {path:?} cannot be read")));
    };
    let lines = note.lines();
    let total = lines.len() as u32;
    let (first, wanted_last) = match span {
        Some([first, last]) => {
            if first == 0 || first > last {
                return Err(Error::invalid(
                    "lines",
                    "lines is [first, last], 1-based, with first no later than last",
                ));
            }
            if first > total {
                return Err(Error::invalid(
                    "lines",
                    format!("note {path:?} has {total} lines; line {first} is past its end"),
                ));
            }
            (first, last.min(total))
        }
        None => (1, total),
    };
    let max_lines = max_lines.max(1);
    let last = wanted_last.min(first.saturating_add(max_lines - 1));
    let truncated = last < wanted_last;

    // The text of the span, byte for byte as the file has it.
    let mut offsets = vec![0usize];
    offsets.extend(note.text.match_indices('\n').map(|(i, _)| i + 1));
    let start = offsets
        .get(first as usize - 1)
        .copied()
        .unwrap_or(note.text.len());
    let end = offsets
        .get(last as usize)
        .copied()
        .unwrap_or(note.text.len());
    let text = if total == 0 {
        String::new()
    } else {
        note.text[start.min(end)..end].to_string()
    };

    let in_span = |line: u32| total > 0 && line >= first && line <= last;
    let derived = note.parsed.layer == Layer::Derived;
    let drifts = if derived {
        env.drifts(&note)?
    } else {
        Vec::new()
    };
    let superseders = if derived {
        env.superseded(&note)?
    } else {
        Superseders::new()
    };
    let mut superseded = Vec::new();
    for obs in note.parsed.observations.iter().filter(|o| in_span(o.line)) {
        if let Some(by) = superseders.get(&obs.line_id) {
            superseded.push(Superseded {
                line: obs.line,
                by: by.clone(),
            });
        }
    }
    let mut obs_lines = None;
    if derived && detailed {
        let mut list = Vec::new();
        for obs in note.parsed.observations.iter().filter(|o| in_span(o.line)) {
            list.push(env.obs_line(&note, obs, &drifts, &superseders)?);
        }
        obs_lines = Some(list);
    }
    Ok(ReadResult {
        resolved: Vec::new(),
        loc: Loc::Note(NoteLoc {
            lines: (total > 0).then_some([first, last]),
            ..note.loc()
        }),
        text,
        truncated,
        next: truncated.then_some([last + 1, wanted_last]),
        drift: derived.then(|| {
            drifts
                .iter()
                .filter(|d| in_span(d.line) && d.drift != DriftState::None)
                .cloned()
                .collect()
        }),
        outline: None,
        cited_by: None,
        superseded,
        lines: obs_lines,
        commit: None,
        vaults: None,
        cut: None,
    })
}

// ---------------------------------------------------------------------------
// Notes that cite code
// ---------------------------------------------------------------------------

/// True when `path` is `at`, or lies under it; an empty `at` is the whole repository.
fn at_or_below(path: &str, at: &str) -> bool {
    let at = at.trim_matches('/');
    at.is_empty()
        || path == at
        || path
            .strip_prefix(at)
            .is_some_and(|rest| rest.starts_with('/'))
}

pub(crate) fn notes_citing_impl(
    catalog: &Connection,
    vaults: &Vaults,
    repo: &str,
    path: &str,
    lines: Option<Lines>,
) -> Result<Vec<NoteLoc>> {
    let mut stmt = catalog.prepare(
        "SELECT n.path, n.checksum, o.line, o.line_id, l.path, l.fragment, n.vault
         FROM link l
         JOIN note n ON n.id = l.note_id
         JOIN obs o ON o.note_id = l.note_id AND o.line = l.line
         WHERE l.repo = ?1
         ORDER BY n.vault, n.path, o.line, l.ord",
    )?;
    let mut rows = stmt.query([repo])?;
    let mut out: Vec<NoteLoc> = Vec::new();
    while let Some(r) = rows.next()? {
        let vault: String = r.get(6)?;
        if !vaults.allows(&vault) {
            continue;
        }
        let anchored: String = r.get(4)?;
        let fragment: Option<String> = r.get(5)?;
        if !at_or_below(&anchored, path) {
            continue;
        }
        if let Some([first, last]) = lines {
            // A span of one file: a line-span anchor must overlap it. A symbol anchor's
            // lines are not in the catalog, so it counts for the whole file, as an
            // anchor to the file itself does.
            if anchored != path.trim_matches('/') {
                continue;
            }
            if let Some(Fragment::Lines(a, b)) = fragment.as_deref().map(Fragment::from_text)
                && (b < first || a > last)
            {
                continue;
            }
        }
        let checksum: Vec<u8> = r.get(1)?;
        let line: u32 = r.get(2)?;
        let loc = NoteLoc {
            vault,
            note: r.get(0)?,
            checksum: checksum_to_string(&checksum),
            lines: Some([line, line]),
            line_id: Some(r.get(3)?),
        };
        if out.last() != Some(&loc) {
            out.push(loc);
        }
    }
    Ok(out)
}

/// See [`crate::vault::notes_citing_repos`].
pub(crate) fn notes_citing_repos_impl(
    catalog: &Connection,
    vaults: &Vaults,
    repos: &[String],
) -> Result<Vec<NoteLoc>> {
    let wanted: BTreeSet<&str> = repos.iter().map(String::as_str).collect();
    if wanted.is_empty() {
        return Ok(Vec::new());
    }
    let mut stmt = catalog.prepare(
        "SELECT n.path, n.checksum, o.line, o.line_id, l.repo, n.vault
         FROM link l
         JOIN note n ON n.id = l.note_id
         JOIN obs o ON o.note_id = l.note_id AND o.line = l.line
         ORDER BY n.vault, n.path, o.line, l.ord",
    )?;
    let mut rows = stmt.query([])?;
    let mut out: Vec<NoteLoc> = Vec::new();
    while let Some(r) = rows.next()? {
        let repo: String = r.get(4)?;
        let vault: String = r.get(5)?;
        if !wanted.contains(repo.as_str()) || !vaults.allows(&vault) {
            continue;
        }
        let checksum: Vec<u8> = r.get(1)?;
        let line: u32 = r.get(2)?;
        let loc = NoteLoc {
            vault,
            note: r.get(0)?,
            checksum: checksum_to_string(&checksum),
            lines: Some([line, line]),
            line_id: Some(r.get(3)?),
        };
        // A line with two anchors into the selection is one line.
        if out.last() != Some(&loc) {
            out.push(loc);
        }
    }
    Ok(out)
}

// ---------------------------------------------------------------------------
// links
// ---------------------------------------------------------------------------

/// The location an anchor names, as one end of a link. An anchor whose commit is not
/// known in full has no location, only its repository.
fn anchor_end(repo: &str, path: &str, fragment: Option<&Fragment>, commit: Option<Oid>) -> LinkEnd {
    let Some(commit) = commit else {
        return LinkEnd::Repo(RepoRef {
            repo: repo.to_string(),
        });
    };
    if path.is_empty() {
        return LinkEnd::Loc(Loc::Commit(CommitLoc {
            repo: repo.to_string(),
            commit,
        }));
    }
    let (lines, symbol) = match fragment {
        Some(Fragment::Lines(first, last)) => (Some([*first, *last]), None),
        Some(Fragment::Symbol(name)) => (None, Some(name.clone())),
        None => (None, None),
    };
    LinkEnd::Loc(Loc::Code(CodeLoc {
        repo: repo.to_string(),
        path: path.to_string(),
        commit,
        lines,
        symbol,
    }))
}

/// `(repository, vault, path, line)` of one end, for ordering. A note has no
/// repository, and code no vault.
fn end_key(end: &LinkEnd) -> EndKey {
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

type EndKey = (String, String, String, u32);

type LinkKey = (u32, EndKey, &'static str, EndKey, String, String);

/// Contract 3.2: depth, then repository, path and line ascending. The rest of the key
/// makes the order total.
fn link_key(link: &Link) -> LinkKey {
    (
        link.depth,
        end_key(&link.from),
        link.kind.as_str(),
        end_key(&link.to),
        link.name.clone().unwrap_or_default(),
        link.drift
            .as_ref()
            .map(|d| d.anchor.clone())
            .unwrap_or_else(|| serde_json::to_string(&link.to).unwrap_or_default()),
    )
}

fn sort_links(links: &mut Vec<Link>) {
    links.sort_by_cached_key(link_key);
    links.dedup();
}

/// A `link` row.
struct LinkRow {
    note_id: i64,
    line: u32,
    ord: u32,
    repo: String,
    path: String,
    fragment: Option<String>,
    commit: Vec<u8>,
    drift: String,
    basis: String,
    head: Option<Oid>,
}

const LINK_COLUMNS: &str = "l.note_id, l.line, l.ord, l.repo, l.path, l.fragment, l.commit_oid, l.drift, l.basis, l.drift_head";

fn link_row(r: &rusqlite::Row<'_>) -> rusqlite::Result<LinkRow> {
    Ok(LinkRow {
        note_id: r.get(0)?,
        line: r.get(1)?,
        ord: r.get(2)?,
        repo: r.get(3)?,
        path: r.get(4)?,
        fragment: r.get(5)?,
        commit: r.get(6)?,
        drift: r.get(7)?,
        basis: r.get(8)?,
        head: r.get(9)?,
    })
}

impl Env<'_> {
    /// One end of a link: a line of a note the catalog knows, as the catalog knows it.
    fn indexed_line(&self, note_id: i64, line: u32) -> Result<Option<NoteLoc>> {
        let Some(row) = self.row_by_id(note_id)? else {
            return Ok(None);
        };
        let line_id: Option<String> = self
            .catalog
            .query_row(
                "SELECT line_id FROM obs WHERE note_id = ?1 AND line = ?2",
                (note_id, line),
                |r| r.get(0),
            )
            .optional()?;
        Ok(Some(NoteLoc {
            lines: Some([line, line]),
            line_id,
            ..row_loc(row)
        }))
    }

    /// The text of a line of a note, when the file is still the one the catalog read.
    fn indexed_text(&self, loc: &NoteLoc) -> Result<Option<String>> {
        let (Some(note), Some([line, _])) = (self.live(&loc.vault, &loc.note)?, loc.lines) else {
            return Ok(None);
        };
        if !note.fresh {
            return Ok(None);
        }
        let index = (line as usize).checked_sub(1);
        Ok(index.and_then(|i| note.lines().get(i).map(|l| l.to_string())))
    }

    fn link(
        &self,
        kind: LinkKind,
        from: NoteLoc,
        to: LinkEnd,
        name: Option<String>,
        drift: Option<Drift>,
        detailed: bool,
    ) -> Result<Link> {
        let text = if detailed {
            self.indexed_text(&from)?
        } else {
            None
        };
        let by = self.line_by(&from)?;
        Ok(Link {
            kind,
            from: LinkEnd::Loc(Loc::Note(from)),
            to,
            depth: 1,
            name,
            label: None,
            drift,
            by,
            text,
            cut: None,
        })
    }

    /// Who wrote the observation line at `at`, as the catalog has it; `None` for a line
    /// that is not an observation line.
    fn line_by(&self, at: &NoteLoc) -> Result<Option<By>> {
        let (Some([line, _]), Some(row)) = (at.lines, self.row_by_path(&at.vault, &at.note)?)
        else {
            return Ok(None);
        };
        let mut stmt = self.catalog.prepare_cached(
            "SELECT a.actor, a.kind FROM obs o
             JOIN author a ON a.vault = ?3 AND a.id = o.author_id
             WHERE o.note_id = ?1 AND o.line = ?2",
        )?;
        let found = stmt
            .query_row((row.id, line, &at.vault), |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
            })
            .optional()?;
        Ok(found.map(|(actor, kind)| By {
            actor,
            kind: AuthorKind::parse(&kind).unwrap_or(AuthorKind::Unknown),
        }))
    }

    fn anchor_link(&self, row: &LinkRow, detailed: bool) -> Result<Option<Link>> {
        let Some(from) = self.indexed_line(row.note_id, row.line)? else {
            return Ok(None);
        };
        let fragment = row.fragment.as_deref().map(Fragment::from_text);
        let commit = Oid::from_bytes(&row.commit);
        // The anchor as written, when the file is still the one the catalog read; else
        // as its parts spell it.
        let written = self
            .live(&from.vault, &from.note)?
            .filter(|n| n.fresh)
            .and_then(|n| {
                n.parsed
                    .anchors
                    .iter()
                    .find(|(line, ord, _)| *line == row.line && *ord == row.ord)
                    .map(|(_, _, a)| a.raw.clone())
            });
        let anchor = written.unwrap_or_else(|| {
            super::anchor::format_parts(
                &row.repo,
                &row.path,
                fragment.as_ref(),
                &crate::util::hex_encode(&row.commit),
            )
        });
        let drift = Drift {
            anchor,
            line: row.line,
            drift: DriftState::parse(&row.drift).unwrap_or(DriftState::Unresolved),
            basis: DriftBasis::parse(&row.basis).unwrap_or(DriftBasis::Blob),
            head: row.head,
        };
        let to = anchor_end(&row.repo, &row.path, fragment.as_ref(), commit);
        Ok(Some(self.link(
            LinkKind::Anchor,
            from,
            to,
            None,
            Some(drift),
            detailed,
        )?))
    }

    /// The end a read-set entry names. A note in a vault outside the query is no end
    /// at all: the edge is left out, so that the vault does not show.
    fn evidence_end(
        &self,
        kind: &str,
        target: &str,
        pin: Option<&str>,
        note_vault: Option<&str>,
    ) -> Option<LinkEnd> {
        match kind {
            "note" => {
                let vault = note_vault?;
                if !self.vaults.allows(vault) {
                    return None;
                }
                Some(LinkEnd::Loc(Loc::Note(NoteLoc {
                    vault: vault.to_string(),
                    note: target.to_string(),
                    checksum: pin.unwrap_or_default().to_string(),
                    lines: None,
                    line_id: None,
                })))
            }
            "code" | "commit" => {
                let anchor = super::anchor::parse(target, &self.repo_ids)?;
                Some(anchor_end(
                    &anchor.repo,
                    &anchor.path,
                    anchor.fragment.as_ref(),
                    Oid::from_hex(&anchor.commit),
                ))
            }
            _ => None,
        }
    }

    fn note_links(
        &self,
        vault: Option<&str>,
        name: &str,
        line_id: Option<&str>,
        outgoing: bool,
        incoming: bool,
        detailed: bool,
    ) -> Result<Vec<Link>> {
        let (vault, path) = self.named(vault, name)?;
        let Some(note) = self.row_by_path(&vault, &path)? else {
            // The file exists and the catalog has not read it yet.
            return Err(Error::not_indexed(format!(
                "note {path:?} is not in the index yet"
            )));
        };
        let note_id = note.id;
        // The lines a line id names; `None` means every line of the note.
        let only: Option<BTreeSet<u32>> = match line_id {
            None => None,
            Some(id) => {
                let mut stmt = self
                    .catalog
                    .prepare("SELECT line FROM obs WHERE note_id = ?1 AND line_id = ?2")?;
                let lines: BTreeSet<u32> = stmt
                    .query_map((note_id, id), |r| r.get(0))?
                    .collect::<rusqlite::Result<_>>()?;
                if lines.is_empty() {
                    return Err(Error::not_found(format!(
                        "note {path:?} has no observation line with id {id}"
                    )));
                }
                Some(lines)
            }
        };
        let wanted = |line: u32| only.as_ref().is_none_or(|set| set.contains(&line));
        let mut links = Vec::new();

        if outgoing {
            let mut stmt = self.catalog.prepare(&format!(
                "SELECT {LINK_COLUMNS} FROM link l WHERE l.note_id = ?1 ORDER BY l.line, l.ord"
            ))?;
            let rows: Vec<LinkRow> = stmt
                .query_map([note_id], link_row)?
                .collect::<rusqlite::Result<_>>()?;
            for row in rows.iter().filter(|r| wanted(r.line)) {
                links.extend(self.anchor_link(row, detailed)?);
            }

            let mut stmt = self.catalog.prepare(
                "SELECT line, type, to_note, to_line_id FROM rel
                 WHERE note_id = ?1 AND to_note IS NOT NULL ORDER BY line, ord",
            )?;
            let rows: Vec<(u32, String, i64, Option<String>)> = stmt
                .query_map([note_id], |r| {
                    Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
                })?
                .collect::<rusqlite::Result<_>>()?;
            for (line, type_, to_note, to_line_id) in rows {
                if !wanted(line) {
                    continue;
                }
                let (Some(from), Some(target)) =
                    (self.indexed_line(note_id, line)?, self.row_by_id(to_note)?)
                else {
                    continue;
                };
                let to = self.pointed_at(target, to_line_id.as_deref())?;
                if to_line_id.is_some() && to.lines.is_none() {
                    // A pointer at a line the note no longer holds: it does not
                    // resolve, and `read` says so on the pointing line.
                    continue;
                }
                links.push(self.link(
                    LinkKind::Relation,
                    from,
                    LinkEnd::Loc(Loc::Note(to)),
                    Some(type_),
                    None,
                    detailed,
                )?);
            }

            let mut stmt = self.catalog.prepare(
                "SELECT o.line, w.kind, w.target, w.pin, w.note_vault FROM obs o
                 JOIN write_read w ON w.write_id = o.write_id AND w.vault = ?2
                 WHERE o.note_id = ?1 AND w.kind <> 'tool' ORDER BY o.line, w.ord",
            )?;
            type Row = (u32, String, String, Option<String>, Option<String>);
            let rows: Vec<Row> = stmt
                .query_map((note_id, &vault), |r| {
                    Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?))
                })?
                .collect::<rusqlite::Result<_>>()?;
            for (line, kind, target, pin, note_vault) in rows {
                if !wanted(line) {
                    continue;
                }
                let (Some(from), Some(to)) = (
                    self.indexed_line(note_id, line)?,
                    self.evidence_end(&kind, &target, pin.as_deref(), note_vault.as_deref()),
                ) else {
                    continue;
                };
                links.push(self.link(LinkKind::Evidence, from, to, None, None, detailed)?);
            }
        }

        if incoming {
            let mut stmt = self.catalog.prepare(
                "SELECT note_id, line, type, to_line_id FROM rel
                 WHERE to_note = ?1 ORDER BY note_id, line, ord",
            )?;
            let rows: Vec<(i64, u32, String, Option<String>)> = stmt
                .query_map([note_id], |r| {
                    Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
                })?
                .collect::<rusqlite::Result<_>>()?;
            for (from_note, line, type_, to_line_id) in rows {
                if line_id.is_some() && to_line_id.as_deref() != line_id {
                    continue;
                }
                let Some(from) = self.indexed_line(from_note, line)? else {
                    continue;
                };
                let to = self.pointed_at(note, to_line_id.as_deref())?;
                if to_line_id.is_some() && to.lines.is_none() {
                    continue;
                }
                links.push(self.link(
                    LinkKind::Relation,
                    from,
                    LinkEnd::Loc(Loc::Note(to)),
                    Some(type_),
                    None,
                    detailed,
                )?);
            }
            // Lines whose author was served this note before writing them. That is
            // about the note as a whole, so it is left out when one line is asked for.
            if line_id.is_none() {
                // The write may be in any vault: a line written in one vault can rest
                // on a note of another. It is the same write when the line's note is in
                // the vault whose log holds it.
                let mut stmt = self.catalog.prepare(
                    "SELECT o.note_id, o.line, w.pin FROM write_read w
                     JOIN obs o ON o.write_id = w.write_id
                     JOIN note n ON n.id = o.note_id AND n.vault = w.vault
                     WHERE w.kind = 'note' AND w.target = ?1 AND w.note_vault = ?2
                     ORDER BY o.note_id, o.line",
                )?;
                let rows: Vec<(i64, u32, Option<String>)> = stmt
                    .query_map((&path, &vault), |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
                    .collect::<rusqlite::Result<_>>()?;
                for (from_note, line, pin) in rows {
                    let (Some(from), Some(to)) = (
                        self.indexed_line(from_note, line)?,
                        self.evidence_end("note", &path, pin.as_deref(), Some(&vault)),
                    ) else {
                        continue;
                    };
                    links.push(self.link(LinkKind::Evidence, from, to, None, None, detailed)?);
                }
            }
        }
        sort_links(&mut links);
        Ok(links)
    }

    /// A note, or one of its lines, as the far end of a relation.
    fn pointed_at(&self, note: &NoteRow, line_id: Option<&str>) -> Result<NoteLoc> {
        let line: Option<u32> = match line_id {
            Some(id) => self
                .catalog
                .query_row(
                    "SELECT min(line) FROM obs WHERE note_id = ?1 AND line_id = ?2",
                    (note.id, id),
                    |r| r.get(0),
                )
                .optional()?
                .flatten(),
            None => None,
        };
        Ok(NoteLoc {
            lines: line.map(|l| [l, l]),
            line_id: line_id.map(str::to_string),
            ..row_loc(note)
        })
    }

    fn code_links(
        &self,
        repo: &str,
        path: Option<&str>,
        symbol: Option<&str>,
        incoming: bool,
        detailed: bool,
    ) -> Result<Vec<Link>> {
        // Nothing in the vault tables points from code to a note.
        if !incoming {
            return Ok(Vec::new());
        }
        let cites = |anchored: &str, fragment: Option<&Fragment>| {
            path.is_none_or(|p| at_or_below(anchored, p))
                && symbol
                    .is_none_or(|s| matches!(fragment, Some(Fragment::Symbol(name)) if name == s))
        };
        let mut links = Vec::new();
        let mut stmt = self.catalog.prepare(&format!(
            "SELECT {LINK_COLUMNS} FROM link l WHERE l.repo = ?1 ORDER BY l.note_id, l.line, l.ord"
        ))?;
        let rows: Vec<LinkRow> = stmt
            .query_map([repo], link_row)?
            .collect::<rusqlite::Result<_>>()?;
        for row in &rows {
            let fragment = row.fragment.as_deref().map(Fragment::from_text);
            if cites(&row.path, fragment.as_ref()) {
                links.extend(self.anchor_link(row, detailed)?);
            }
        }

        // Lines whose author was served this code before writing them.
        let lower = format!("code://{repo}");
        let upper = format!("code://{repo}\u{10ffff}");
        let mut stmt = self.catalog.prepare(
            "SELECT o.note_id, o.line, w.kind, w.target FROM write_read w
             JOIN obs o ON o.write_id = w.write_id
             JOIN note n ON n.id = o.note_id AND n.vault = w.vault
             WHERE w.kind IN ('code', 'commit') AND w.target >= ?1 AND w.target < ?2
             ORDER BY o.note_id, o.line, w.ord",
        )?;
        let rows: Vec<(i64, u32, String, String)> = stmt
            .query_map((&lower, &upper), |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
            })?
            .collect::<rusqlite::Result<_>>()?;
        for (from_note, line, kind, target) in rows {
            let Some(anchor) = super::anchor::parse(&target, &self.repo_ids) else {
                continue;
            };
            if anchor.repo != repo || !cites(&anchor.path, anchor.fragment.as_ref()) {
                continue;
            }
            let (Some(from), Some(to)) = (
                self.indexed_line(from_note, line)?,
                self.evidence_end(&kind, &target, None, None),
            ) else {
                continue;
            };
            links.push(self.link(LinkKind::Evidence, from, to, None, None, detailed)?);
        }
        sort_links(&mut links);
        Ok(links)
    }

    fn links(
        &self,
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
            } => self.note_links(
                vault.as_deref(),
                note,
                line_id.as_deref(),
                outgoing,
                incoming,
                detailed,
            ),
            LinkSubject::Code { repo, path, symbol } => {
                self.code_links(repo, path.as_deref(), symbol.as_deref(), incoming, detailed)
            }
        }
    }
}

#[expect(clippy::too_many_arguments, reason = "one per links tool parameter")]
pub(crate) fn links_impl(
    catalog: &Connection,
    root: &Root,
    vaults: &Vaults,
    subject: &LinkSubject,
    outgoing: bool,
    incoming: bool,
    detailed: bool,
    extract: ExtractFn<'_>,
) -> Result<Vec<Link>> {
    Env::new(catalog, root, vaults, extract).links(subject, outgoing, incoming, detailed)
}

/// [`links_impl`] for each of several subjects, with one read of the catalog's notes
/// shared between them.
#[expect(clippy::too_many_arguments, reason = "one per links tool parameter")]
pub(crate) fn links_each_impl(
    catalog: &Connection,
    root: &Root,
    vaults: &Vaults,
    subjects: &[LinkSubject],
    outgoing: bool,
    incoming: bool,
    detailed: bool,
    extract: ExtractFn<'_>,
) -> Vec<Result<Vec<Link>>> {
    let env = Env::new(catalog, root, vaults, extract);
    subjects
        .iter()
        .map(|subject| env.links(subject, outgoing, incoming, detailed))
        .collect()
}

/// The text of each given line of a note, as [`links`] gives it at `detailed`: `None`
/// when the file is gone or is no longer the one the catalog read. Each note is read
/// once.
pub(crate) fn line_texts_impl(
    catalog: &Connection,
    root: &Root,
    vaults: &Vaults,
    lines: &[NoteLoc],
    extract: ExtractFn<'_>,
) -> Result<Vec<Option<String>>> {
    let env = Env::new(catalog, root, vaults, extract);
    lines.iter().map(|loc| env.indexed_text(loc)).collect()
}

/// The notes at the ends of a link, as (vault, path).
fn notes_of(link: &Link) -> impl Iterator<Item = (String, String)> + '_ {
    [&link.from, &link.to]
        .into_iter()
        .filter_map(|end| match end {
            LinkEnd::Loc(Loc::Note(n)) => Some((n.vault.clone(), n.note.clone())),
            _ => None,
        })
}

#[expect(clippy::too_many_arguments, reason = "one per links tool parameter")]
pub(crate) fn links_walk_impl(
    catalog: &Connection,
    root: &Root,
    vaults: &Vaults,
    subject: &LinkSubject,
    outgoing: bool,
    incoming: bool,
    kinds: &[LinkKind],
    depth: u32,
    detailed: bool,
    extract: ExtractFn<'_>,
) -> Result<Vec<Link>> {
    let env = Env::new(catalog, root, vaults, extract);
    let keep = |link: &Link| kinds.is_empty() || kinds.contains(&link.kind);
    let mut all: Vec<Link> = env
        .links(subject, outgoing, incoming, detailed)?
        .into_iter()
        .filter(keep)
        .collect();
    let mut seen: BTreeSet<(String, String)> = BTreeSet::new();
    if let LinkSubject::Note { vault, note, .. } = subject {
        seen.insert(env.named(vault.as_deref(), note)?);
    }
    // Each link is reported once, at the depth it was first reached.
    let identity = |link: &Link| {
        let mut key = link_key(link);
        key.0 = 0;
        key
    };
    let mut reported: BTreeSet<LinkKey> = all.iter().map(identity).collect();
    let mut frontier: BTreeSet<(String, String)> = all
        .iter()
        .flat_map(notes_of)
        .filter(|n| !seen.contains(n))
        .collect();
    for level in 2..=depth.clamp(1, 5) {
        if frontier.is_empty() {
            break;
        }
        seen.extend(frontier.iter().cloned());
        let mut next: BTreeSet<(String, String)> = BTreeSet::new();
        for (vault, note) in &frontier {
            // A note that is an end of a link but not in the catalog, such as one a
            // read-set names and that was since deleted, has no links of its own.
            if env.row_by_path(vault, note)?.is_none() {
                continue;
            }
            let hop = env.note_links(Some(vault), note, None, outgoing, incoming, detailed)?;
            for mut link in hop.into_iter().filter(keep) {
                if !reported.insert(identity(&link)) {
                    continue;
                }
                link.depth = level;
                next.extend(notes_of(&link).filter(|n| !seen.contains(n)));
                all.push(link);
            }
        }
        frontier = next;
    }
    sort_links(&mut all);
    Ok(all)
}

pub(crate) fn link_groups_impl(
    catalog: &Connection,
    links: &[Link],
    group_by: &str,
) -> Result<Vec<Group>> {
    if !matches!(group_by, "kind" | "repo" | "tier" | "drift" | "author") {
        return Err(Error::invalid(
            "group_by",
            format!("links are grouped by kind, repo, tier, drift or author, not by {group_by:?}"),
        ));
    }
    let repo_of = |end: &LinkEnd| match end {
        LinkEnd::Repo(r) => Some(r.repo.clone()),
        LinkEnd::Loc(Loc::Code(c)) => Some(c.repo.clone()),
        LinkEnd::Loc(Loc::Commit(c)) => Some(c.repo.clone()),
        LinkEnd::Loc(Loc::Note(_)) => None,
    };
    let mut keys = Vec::with_capacity(links.len());
    for link in links {
        keys.push(match group_by {
            "kind" => link.kind.as_str().to_string(),
            "repo" => repo_of(&link.to)
                .or_else(|| repo_of(&link.from))
                .unwrap_or_default(),
            "tier" => link
                .label
                .as_ref()
                .map(|l| l.tier.to_string())
                .unwrap_or_default(),
            "drift" => link
                .drift
                .as_ref()
                .map(|d| d.drift.as_str().to_string())
                .unwrap_or_default(),
            _ => {
                // The author of the note line the link starts at.
                let from = match &link.from {
                    LinkEnd::Loc(Loc::Note(n)) => {
                        n.lines.map(|l| (n.vault.as_str(), n.note.as_str(), l[0]))
                    }
                    _ => None,
                };
                match from {
                    Some((vault, note, line)) => catalog
                        .query_row(
                            "SELECT a.agent || '@' || a.id FROM obs o
                             JOIN note n ON n.id = o.note_id
                             JOIN author a ON a.vault = n.vault AND a.id = o.author_id
                             WHERE n.vault = ?1 AND n.path = ?2 AND o.line = ?3",
                            (vault, note, line),
                            |r| r.get::<_, String>(0),
                        )
                        .optional()?
                        .unwrap_or_default(),
                    None => String::new(),
                }
            }
        });
    }
    Ok(groups_of(keys.into_iter()))
}

#[cfg(test)]
mod notes_citing_repos_tests {
    use super::*;
    use crate::store::testkit::TestRoot;
    use crate::store::{Catalog, sync_vault};

    const PAYMENTS: &str = "example.test/acme/payments";
    const WEB: &str = "example.test/acme/web";
    const TOOL: &str = "example.test/other/tool";
    const COMMIT: &str = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";

    #[test]
    fn lines_citing_any_of_several_repositories_come_once_and_in_order() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"alex\"\n",
        );
        t.write_note(
            "b/second.md",
            &format!(
                "# Second\n\n## Observations\n\n\
                 - [fact] The page code://{WEB}/index.html@{COMMIT} #stated (by:alex 2026-12-01)\n\
                 - [fact] No anchor on this line #stated (by:alex 2026-12-01)\n\
                 - [fact] The tool code://{TOOL}/src/main.rs#main@{COMMIT} #stated (by:alex 2026-12-01)\n"
            ),
        );
        t.write_note(
            "a/first.md",
            &format!(
                "# First\n\nSee code://{PAYMENTS}/README.md@{COMMIT} outside an observation.\n\n\
                 ## Observations\n\n\
                 - [fact] Both code://{PAYMENTS}/src/price.rs#L1-L2@{COMMIT} and code://{WEB}/index.html@{COMMIT} #stated (by:alex 2026-12-01)\n\
                 - [fact] The whole commit code://{PAYMENTS}@{COMMIT} #stated (by:alex 2026-12-01)\n"
            ),
        );
        let lease = t.lease();
        sync_vault(&t.root, &lease).unwrap();
        let catalog = Catalog::open_ro(&t.root).unwrap();
        let citing = |repos: &[&str]| -> Vec<(String, u32)> {
            let repos: Vec<String> = repos.iter().map(|r| r.to_string()).collect();
            notes_citing_repos_impl(&catalog.conn, &Vaults::All, &repos)
                .unwrap()
                .into_iter()
                .map(|loc| {
                    assert!(loc.checksum.starts_with("sha256:"));
                    assert_eq!(loc.line_id.as_deref().map(str::len), Some(12));
                    let [first, last] = loc.lines.unwrap();
                    assert_eq!(first, last);
                    (loc.note, first)
                })
                .collect()
        };
        let at = |note: &str, line: u32| (note.to_string(), line);
        // Note path order, then line order; the line with two anchors is listed once,
        // and an anchor outside an observation line is not listed.
        assert_eq!(
            citing(&[PAYMENTS, WEB]),
            [
                at("a/first.md", 7),
                at("a/first.md", 8),
                at("b/second.md", 5)
            ]
        );
        assert_eq!(citing(&[WEB, PAYMENTS]), citing(&[PAYMENTS, WEB]));
        assert_eq!(citing(&[WEB]), [at("a/first.md", 7), at("b/second.md", 5)]);
        assert_eq!(citing(&[TOOL]), [at("b/second.md", 7)]);
        assert_eq!(citing(&[PAYMENTS, WEB, TOOL]).len(), 4);
        // Ids are whole: a prefix of one selects nothing, and neither does no id.
        assert!(citing(&["example.test/acme"]).is_empty());
        assert!(citing(&[]).is_empty());
        // The same lines as one call per repository gives.
        let single: Vec<(String, u32)> =
            notes_citing_impl(&catalog.conn, &Vaults::All, PAYMENTS, "", None)
                .unwrap()
                .into_iter()
                .map(|loc| (loc.note, loc.lines.unwrap()[0]))
                .collect();
        assert_eq!(single, citing(&[PAYMENTS]));
    }
}

#[cfg(test)]
mod read_tests {
    use super::*;
    use crate::store::testkit::TestRoot;
    use crate::store::{Catalog, sync_vault};
    use crate::vault::drift::default_extract;

    fn read(t: &TestRoot, note: &str) -> Result<ReadResult> {
        let catalog = Catalog::open_ro(&t.root).unwrap();
        read_impl(
            &catalog.conn,
            &t.root,
            &Vaults::All,
            None,
            note,
            None,
            100,
            false,
            &default_extract,
        )
    }

    /// An indexed note whose file is gone is `not_found`; one whose file is there and
    /// cannot be read is `internal`, a failure of the server (contract 3.3).
    #[cfg(unix)]
    #[test]
    fn a_note_that_cannot_be_read_is_internal_and_a_missing_one_not_found() {
        use std::os::unix::fs::PermissionsExt;
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"alex\"\n",
        );
        t.write_note("p/kept.md", "# Kept\n\nText.\n");
        t.write_note("p/gone.md", "# Gone\n\nText.\n");
        let lease = t.lease();
        sync_vault(&t.root, &lease).unwrap();
        assert!(read(&t, "p/kept.md").is_ok());

        let dir = t.vault().vault_dir().join("p");
        std::fs::remove_file(dir.join("gone.md")).unwrap();
        assert_eq!(read(&t, "p/gone.md").unwrap_err().code(), "not_found");

        let kept = dir.join("kept.md");
        std::fs::set_permissions(&kept, std::fs::Permissions::from_mode(0o000)).unwrap();
        let unreadable = read(&t, "p/kept.md");
        std::fs::set_permissions(&kept, std::fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(unreadable.unwrap_err().code(), "internal");
    }
}

#[cfg(test)]
mod search_ranking_tests {
    use super::*;
    use crate::store::testkit::TestRoot;
    use crate::store::{Catalog, sync_vault};
    use crate::text::Pattern;
    use crate::vault::drift::default_extract;

    const NOTES: usize = 10;
    /// Hits per note: its title and three lines.
    const PER_NOTE: usize = 4;

    /// Ten notes in `org`, each titled "Service <i>", with three lines that hold
    /// "service" and, more or fewer times, "answers", so that the full-text rank tells
    /// the notes apart.
    fn fixture(dir: &std::path::Path) -> TestRoot {
        let t = TestRoot::with_config(dir.join("root"), "schema = 2\norganisation = \"alex\"\n");
        for i in 0..NOTES {
            let lines: String = (0..3)
                .map(|j| {
                    format!(
                        "- [fact] the service {i} {} line {j} (unsourced - owner fiat, review) (2026-01-01)\n",
                        "answers ".repeat(1 + (i * 7 + j) % 4)
                    )
                })
                .collect();
            t.write_note(
                &format!("p/n{i:02}.md"),
                &format!("# Service {i}\n\n## Observations\n\n{lines}"),
            );
        }
        let lease = t.lease();
        sync_vault(&t.root, &lease).unwrap();
        t
    }

    fn query(words: &str) -> NoteQuery {
        NoteQuery {
            pattern: Pattern {
                query: words.to_string(),
                mode: SearchMode::Words,
                case_sensitive: false,
            },
            vaults: Vaults::All,
            ..NoteQuery::default()
        }
    }

    /// A page as the search tool cuts it: hits `offset..offset + limit` of the ranking,
    /// built, the number ranked after them, and where the ranking stopped.
    struct Page {
        hits: Vec<Hit>,
        more: usize,
        stopped: Option<(String, String)>,
    }

    fn page_at(t: &TestRoot, q: &NoteQuery, offset: usize, limit: usize, max_hits: usize) -> Page {
        let catalog = Catalog::open_ro(&t.root).unwrap();
        let env = Env::new(&catalog.conn, &t.root, &q.vaults, &default_extract);
        let ranking = ranking_in(&env, q, false, max_hits).unwrap();
        let end = offset.saturating_add(limit).min(ranking.len());
        let picked: Vec<usize> = (offset.min(end)..end).collect();
        let hits = build_in(&env, q, &ranking, &picked).unwrap().unwrap();
        for (hit, &i) in hits.iter().zip(&picked) {
            assert_eq!(hit.score, ranking.score(i));
        }
        Page {
            hits,
            more: ranking.len() - end,
            stopped: ranking
                .stopped()
                .map(|(v, p)| (v.to_string(), p.to_string())),
        }
    }

    fn page_of(t: &TestRoot, q: &NoteQuery, take: usize, max_hits: usize) -> Page {
        page_at(t, q, 0, take, max_hits)
    }

    fn places(hits: &[Hit]) -> Vec<(String, u32, String)> {
        hits.iter()
            .map(|h| match &h.loc {
                Loc::Note(loc) => (
                    loc.note.clone(),
                    loc.lines.map_or(0, |l| l[0]),
                    format!("{:.4}", h.score),
                ),
                other => panic!("{other:?}"),
            })
            .collect()
    }

    /// A page is the head of the whole list, in the order a merged answer gives it
    /// (the share of the best, then vault, path and line), and counts the rest: the
    /// order and paging do not depend on how many hits are built.
    #[test]
    fn a_page_is_the_head_of_the_whole_list() {
        let tmp = tempfile::tempdir().unwrap();
        let t = fixture(tmp.path());
        let q = query("service answers");
        let all = page_of(&t, &q, usize::MAX, MAX_RANKED_HITS);
        // The titles do not hold "answers": three lines a note.
        let total = NOTES * (PER_NOTE - 1);
        assert_eq!(all.hits.len(), total);
        assert_eq!((all.more, all.stopped.clone()), (0, None));
        assert_eq!(all.hits[0].score, 1.0);
        for take in [1, 3, 7, total - 1] {
            let page = page_of(&t, &q, take, MAX_RANKED_HITS);
            assert_eq!(places(&page.hits), places(&all.hits[..take]), "take {take}");
            assert_eq!(page.more, all.hits.len() - take);
        }
        // A page deeper in the list is the same slice of it.
        for (offset, limit) in [(1, 2), (5, 10), (total - 1, 5), (total, 3)] {
            let page = page_at(&t, &q, offset, limit, MAX_RANKED_HITS);
            let end = (offset + limit).min(total);
            assert_eq!(
                places(&page.hits),
                places(&all.hits[offset..end]),
                "offset {offset}"
            );
        }
        // The same order as the whole list in raw scores, each made a share of the
        // best and sorted by that, which is what the search tool did before.
        let catalog = Catalog::open_ro(&t.root).unwrap();
        let mut raw = search_impl(&catalog.conn, &t.root, &q, &default_extract).unwrap();
        let best = best_score(raw.iter().map(|h| h.score));
        for hit in &mut raw {
            hit.score = score_share(hit.score, best);
        }
        let key = |h: &Hit| match &h.loc {
            Loc::Note(loc) => (
                loc.vault.clone(),
                loc.note.clone(),
                loc.lines.map_or(0, |l| l[0]),
            ),
            _ => unreachable!(),
        };
        raw.sort_by(|a, b| {
            b.score
                .total_cmp(&a.score)
                .then_with(|| key(a).cmp(&key(b)))
        });
        assert_eq!(places(&raw), places(&all.hits));
    }

    /// Past its budget the ranking stops, and says in which note: under the budget the
    /// answer is the whole answer.
    #[test]
    fn the_ranking_stops_at_its_budget_and_says_in_which_note() {
        let tmp = tempfile::tempdir().unwrap();
        let t = fixture(tmp.path());
        let q = query("service");
        let total = NOTES * PER_NOTE;
        let whole = page_of(&t, &q, usize::MAX, MAX_RANKED_HITS);
        let exact = page_of(&t, &q, usize::MAX, total);
        assert_eq!(exact.stopped, None);
        assert_eq!(places(&exact.hits), places(&whole.hits));
        let short = page_of(&t, &q, usize::MAX, total - 1);
        assert_eq!(short.stopped, Some(("org".into(), "p/n09.md".into())));
        assert_eq!(short.hits.len(), total - 1);
        // The sixth hit met is the second line of the second note.
        let five = page_of(&t, &q, 2, 5);
        assert_eq!(five.stopped, Some(("org".into(), "p/n01.md".into())));
        assert_eq!((five.hits.len(), five.more), (2, 3));
    }

    /// A search keeps no note it does not answer with: ranking parses no note for
    /// keeps, and a page of one hit, at the head of the list or deep in it, builds that
    /// hit alone and leaves one note parsed, where every note up to the page used to be.
    #[test]
    fn a_search_keeps_no_note_it_does_not_answer_with() {
        let tmp = tempfile::tempdir().unwrap();
        let t = fixture(tmp.path());
        let q = query("service");
        let catalog = Catalog::open_ro(&t.root).unwrap();
        let total = NOTES * PER_NOTE;
        for at in [0, total / 2, total - 1] {
            let env = Env::new(&catalog.conn, &t.root, &q.vaults, &default_extract);
            let ranking = ranking_in(&env, &q, false, MAX_RANKED_HITS).unwrap();
            assert_eq!(ranking.len(), total);
            assert_eq!(env.live.borrow().len(), 0);
            let hits = build_in(&env, &q, &ranking, &[at]).unwrap().unwrap();
            assert_eq!(hits.len(), 1, "at {at}");
            assert_eq!(env.live.borrow().len(), 1, "at {at}");
        }
        assert!(std::mem::size_of::<Ranked>() <= 24);
    }

    /// A note that changes between the ranking and the building of its hits makes the
    /// page start over, so that no hit is built from lines that were not ranked.
    #[test]
    fn a_note_changed_after_ranking_starts_the_page_over() {
        let tmp = tempfile::tempdir().unwrap();
        let t = fixture(tmp.path());
        let q = query("service");
        let catalog = Catalog::open_ro(&t.root).unwrap();
        let env = Env::new(&catalog.conn, &t.root, &q.vaults, &default_extract);
        let ranking = ranking_in(&env, &q, false, MAX_RANKED_HITS).unwrap();
        let (_, path, _) = ranking.place(0);
        t.write_note(
            path,
            "# Service\n\n## Observations\n\n- [fact] changed (2026-01-01)\n",
        );
        assert!(build_in(&env, &q, &ranking, &[0]).unwrap().is_none());
    }
}

#[cfg(test)]
mod note_rank_tests {
    use super::*;

    /// A control character in a `words` query separates words: no full-text phrase
    /// holds one, and the query FTS5 is given is one it accepts.
    #[test]
    fn a_control_character_never_reaches_a_full_text_phrase() {
        let terms = fts_terms("wid\u{0}get cents\u{1}");
        let phrases: Vec<&str> = terms.iter().map(|(fts, _)| fts.as_str()).collect();
        assert_eq!(phrases, ["\"wid\"*", "\"get\"*", "\"cents\"*"]);
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch("CREATE VIRTUAL TABLE t USING fts5(body);")
            .unwrap();
        let query = fts_query(&terms, false).unwrap();
        let mut stmt = conn
            .prepare("SELECT rowid FROM t WHERE t MATCH ?1")
            .unwrap();
        let rows: rusqlite::Result<Vec<i64>> =
            stmt.query_map([&query], |r| r.get(0)).unwrap().collect();
        assert_eq!(rows.unwrap(), Vec::<i64>::new(), "{query:?}");
    }

    /// With the statistics SQLite would use (every row a candidate, so the same `N`,
    /// `n(t)` and `avgdl`), the ranking computed here gives SQLite's own bm25 scores.
    #[test]
    fn note_scores_are_fts5_bm25_over_the_notes_given() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE VIRTUAL TABLE t USING fts5(title, body, content='', contentless_delete=1, tokenize='unicode61');",
        )
        .unwrap();
        let docs = [
            (
                "Refund window",
                "The refund window is 30 days. Refunds-window too.",
            ),
            (
                "Pricing",
                "Prices change monthly; the refund policy is separate.",
            ),
            ("Window cleaning", "window window window"),
            (
                "Other",
                "nothing of interest here, but a much longer body than the rest of them",
            ),
        ];
        for (i, (title, body)) in docs.iter().enumerate() {
            conn.execute(
                "INSERT INTO t (rowid, title, body) VALUES (?1, ?2, ?3)",
                (i as i64 + 1, title, body),
            )
            .unwrap();
        }
        let terms = fts_terms("refund window other");
        let query = fts_query(&terms, true).unwrap();
        let mut stmt = conn
            .prepare("SELECT rowid, bm25(t, 4.0, 1.0) FROM t WHERE t MATCH ?1 ORDER BY rowid")
            .unwrap();
        let sqlite: Vec<f64> = stmt
            .query_map([&query], |r| r.get::<_, f64>(1))
            .unwrap()
            .map(|s| -s.unwrap())
            .collect();
        assert_eq!(sqlite.len(), docs.len());
        let held: Vec<usize> = terms
            .iter()
            .map(|(fts, _)| {
                conn.query_row("SELECT count(*) FROM t WHERE t MATCH ?1", [fts], |r| {
                    r.get::<_, i64>(0)
                })
                .unwrap() as usize
            })
            .collect();
        let notes: Vec<NoteTerms> = docs
            .iter()
            .map(|(title, body)| {
                let title: Vec<String> = tokens(title).collect();
                let body: Vec<String> = tokens(body).collect();
                NoteTerms {
                    freq: terms
                        .iter()
                        .map(|(_, p)| {
                            NOTE_TITLE_WEIGHT * phrase_count(&title, p) as f64
                                + phrase_count(&body, p) as f64
                        })
                        .collect(),
                    len: (title.len() + body.len()) as f64,
                }
            })
            .collect();
        let ours = note_scores(&notes, &held, docs.len());
        for (a, b) in ours.iter().zip(&sqlite) {
            assert!(
                (a - b).abs() < 1e-9 * b.abs().max(1.0),
                "{ours:?} {sqlite:?}"
            );
        }
    }

    #[test]
    fn prefix_phrases_are_counted_on_tokens() {
        let toks: Vec<String> = tokens("Refunds-window, refund WINDOWS; refund").collect();
        assert_eq!(phrase_count(&toks, &["refund".into()]), 3);
        // Only the last token of a phrase is a prefix: "refunds" is not "refund".
        assert_eq!(phrase_count(&toks, &["refund".into(), "window".into()]), 1);
        assert_eq!(phrase_count(&toks, &["window".into(), "refund".into()]), 1);
        assert_eq!(phrase_count(&toks, &[]), 0);
    }
}
