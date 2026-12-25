//! The single gate between the index and a caller.
//!
//! Every query takes a [`Gate`] and nothing else of the index. The gate is made from
//! the caller's read reach (`exo_access::Reach`) and hands out rows only as views:
//! [`VVault`], [`VNote`], [`VWrite`], and the location [`NoteLoc`]. Each of those can
//! be made in this module only, and only from a [`Pass`], which only [`Gate::admit`]
//! and its cached form [`Gate::admit_at`] make, both by asking [`decide`]. So:
//!
//! > a row, a line of text or a location leaves the crate only for a vault `v` with
//! > `decide(reach, v)`, that is `reach.can_read(v)`.
//!
//! The query modules name neither `Index` nor `Snapshot` (a test reads their sources),
//! so they have no other way to the rows. What a view gives is rows of its own vault:
//! where a row points at another row (`obs.author`, `obs.write`, `rel.to_note`), the
//! accessor checks the vault of what it returns again instead of trusting the index.
//!
//! The string table is shared by every vault. A query reads a string only through an
//! id it took from a visible row ([`Gate::str`] is `pub(crate)`); nothing here stops a
//! query from inventing an id, and the non-interference test is what covers that.

use exo_access::{Reach, VaultId};
use exo_hash::{checksum_to_string, sha256};

use crate::rows::{
    AuthorRow, Index, LinkRow, NoteRow, ObsRow, ReadKind, ReadRow, RelRow, WriteRow,
};
use crate::strings::{NONE, StrId};
use crate::text::{WordIndex, documents_key};

/// The decision: may a caller with this reach see rows of the vault with this id.
/// Text that is not a vault id names no vault, and nothing of it is seen.
pub fn decide(reach: &Reach, vault: &str) -> bool {
    match VaultId::parse(vault) {
        Ok(id) => reach.can_read(&id),
        Err(_) => false,
    }
}

/// An index with the bytes of the notes it was built from.
#[derive(Clone, Debug)]
pub struct Snapshot<'a> {
    index: Index,
    /// By note id: the note's bytes, when they are the bytes the index was built from.
    texts: Vec<Option<&'a [u8]>>,
    /// The repository ids that split a `code://` anchor into repository and path.
    repo_ids: Vec<String>,
    /// The word index over the bound notes, when one was made or given.
    words: Option<WordIndex>,
}

impl<'a> Snapshot<'a> {
    /// Binds an index to note contents, given as `(vault, path, bytes)` in any order.
    /// A note is bound only to bytes whose SHA-256 is the checksum the index holds;
    /// the others have no text (a query then treats their file as missing).
    /// `repo_ids` are the configured repository ids (`Config::repo_id_refs`): they
    /// split the anchors of a read-set into repository and path.
    pub fn bind(
        index: Index,
        documents: &[(&str, &str, &'a [u8])],
        repo_ids: &[&str],
    ) -> Snapshot<'a> {
        let mut texts: Vec<Option<&'a [u8]>> = vec![None; index.notes().len()];
        for (vault, path, bytes) in documents {
            let v = match index.vault_named(vault) {
                Some(v) => v,
                None => continue,
            };
            let id = match index.note_at(v, path) {
                Some(id) => id,
                None => continue,
            };
            let row = match index.notes().get(id as usize) {
                Some(row) => row,
                None => continue,
            };
            if sha256(bytes) == row.checksum {
                if let Some(slot) = texts.get_mut(id as usize) {
                    *slot = Some(*bytes);
                }
            }
        }
        let mut ids = Vec::with_capacity(repo_ids.len());
        for id in repo_ids {
            ids.push(id.to_string());
        }
        Snapshot {
            index,
            texts,
            repo_ids: ids,
            words: None,
        }
    }

    /// The key a word index over this snapshot has: of the checksums of the notes
    /// whose text is bound, with nothing for the others.
    pub fn words_key(&self) -> u64 {
        let mut sums: Vec<[u8; 32]> = Vec::with_capacity(self.texts.len());
        for (id, row) in self.index.notes().iter().enumerate() {
            match self.texts.get(id) {
                Some(Some(_)) => sums.push(row.checksum),
                _ => sums.push([0u8; 32]),
            }
        }
        documents_key(&sums)
    }

    /// Makes the word index of the bound notes: a document is a note id.
    pub fn build_words(&self) -> WordIndex {
        let mut texts: Vec<(u64, std::borrow::Cow<'a, str>)> = Vec::new();
        for (id, bytes) in self.texts.iter().enumerate() {
            if let Some(bytes) = bytes {
                texts.push((id as u64, String::from_utf8_lossy(bytes)));
            }
        }
        let mut docs: Vec<(u64, &str, &str, usize)> = Vec::with_capacity(texts.len());
        for (id, text) in &texts {
            if let Some(row) = self.index.notes().get(*id as usize) {
                docs.push((*id, self.index.str(row.title), text, row.front as usize));
            }
        }
        WordIndex::build(self.words_key(), &docs)
    }

    /// Gives the snapshot a word index. It is taken only when it was built over these
    /// very notes ([`Snapshot::words_key`]); false when it was not, and then searches
    /// read every note, with the same answers.
    pub fn set_words(&mut self, words: WordIndex) -> bool {
        if words.key() != self.words_key() {
            return false;
        }
        self.words = Some(words);
        true
    }

    pub fn has_words(&self) -> bool {
        self.words.is_some()
    }

    /// The index, for the side that builds and stores it. Queries never see it.
    pub fn index(&self) -> &Index {
        &self.index
    }

    /// How many notes have their text bound.
    pub fn bound(&self) -> usize {
        let mut n = 0;
        for t in &self.texts {
            if t.is_some() {
                n += 1;
            }
        }
        n
    }
}

/// Proof that [`decide`] said yes for a vault. Private: only this module makes one.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
struct Pass;

/// What one caller may see of a snapshot.
#[derive(Clone, Debug)]
pub struct Gate<'a> {
    index: &'a Index,
    texts: &'a [Option<&'a [u8]>],
    repo_ids: &'a [String],
    words: Option<&'a WordIndex>,
    reach: &'a Reach,
    /// [`decide`] of each vault of the index, by its place.
    open: Vec<bool>,
}

/// A vault the caller may read.
#[derive(Clone, Copy, Debug)]
pub struct VVault<'g> {
    gate: &'g Gate<'g>,
    v: u32,
    pass: Pass,
}

/// A note of a vault the caller may read.
#[derive(Clone, Copy, Debug)]
pub struct VNote<'g> {
    gate: &'g Gate<'g>,
    id: u32,
    pass: Pass,
}

/// A write of a vault the caller may read.
#[derive(Clone, Copy, Debug)]
pub struct VWrite<'g> {
    gate: &'g Gate<'g>,
    w: u32,
    pass: Pass,
}

/// Where a note, or a line of one, is: the only form in which a vault and a path leave
/// the crate. Made by this module only.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct NoteLoc {
    vault: String,
    note: String,
    checksum: String,
    lines: Option<[u32; 2]>,
    line_id: Option<String>,
    pass: Pass,
}

impl NoteLoc {
    /// The vault that holds the note.
    pub fn vault(&self) -> &str {
        &self.vault
    }

    /// The path relative to the vault.
    pub fn note(&self) -> &str {
        &self.note
    }

    /// `sha256:` and 64 hex digits; for a note a read-set names, the checksum it was
    /// served with.
    pub fn checksum(&self) -> &str {
        &self.checksum
    }

    pub fn lines(&self) -> Option<[u32; 2]> {
        self.lines
    }

    pub fn line_id(&self) -> Option<&str> {
        self.line_id.as_deref()
    }

    /// The same place with other lines: no new vault or note can be named this way.
    pub fn with_lines(mut self, lines: Option<[u32; 2]>) -> NoteLoc {
        self.lines = lines;
        self
    }

    /// The first line, or 0 for a note as a whole.
    pub fn first_line(&self) -> u32 {
        match self.lines {
            Some(l) => l[0],
            None => 0,
        }
    }
}

/// The counts of the vaults a caller reads: the vault part of `status`.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct VaultCounts {
    pub notes: u64,
    /// Observation lines.
    pub lines: u64,
    /// Observation lines with no provenance tag or no evidence.
    pub defects: u64,
    /// `code://` anchors. Their drift needs git and is not counted here.
    pub anchors: u64,
    pub rejected_authors: u64,
    pub oversize: u64,
    pub unreadable: u64,
}

impl<'a> Gate<'a> {
    /// The gate of a caller whose chain reaches `reach`.
    pub fn new(snapshot: &'a Snapshot<'a>, reach: &'a Reach) -> Gate<'a> {
        let index = &snapshot.index;
        let mut open = Vec::with_capacity(index.vaults().len());
        for v in index.vaults() {
            open.push(decide(reach, index.str(v.name)));
        }
        Gate {
            index,
            texts: &snapshot.texts,
            repo_ids: &snapshot.repo_ids,
            words: snapshot.words.as_ref(),
            reach,
            open,
        }
    }

    /// The one decision, by name: for a vault a caller or a row names as text.
    fn admit(&self, vault: &str) -> Option<Pass> {
        if decide(self.reach, vault) {
            Some(Pass)
        } else {
            None
        }
    }

    /// The same decision for a vault of the index, as [`Gate::new`] took it.
    fn admit_at(&self, v: u32) -> Option<Pass> {
        match self.open.get(v as usize) {
            Some(true) => Some(Pass),
            _ => None,
        }
    }

    /// The configured repository ids. They are configuration, not rows of a vault.
    pub fn repo_ids(&self) -> Vec<&str> {
        let mut out = Vec::with_capacity(self.repo_ids.len());
        for id in self.repo_ids {
            out.push(id.as_str());
        }
        out
    }

    /// The notes the word index says may hold a prefix phrase, among the notes the
    /// caller may read, in id order: `None` when the snapshot has no word index. What
    /// the index says of other vaults is dropped here, before anything is counted.
    pub fn word_candidates(&self, phrase: &[String]) -> Option<Vec<VNote<'_>>> {
        let words = self.words?;
        let mut out = Vec::new();
        for id in words.candidates(phrase) {
            if id > u32::MAX as u64 {
                continue;
            }
            if let Some(note) = self.note(id as u32) {
                out.push(note);
            }
        }
        Some(out)
    }

    /// A string of the table. Only for ids taken from rows of visible vaults.
    pub(crate) fn str(&self, id: StrId) -> &str {
        self.index.str(id)
    }

    pub(crate) fn opt(&self, id: StrId) -> Option<&str> {
        self.index.strings().opt(id)
    }

    /// The id of a string, for comparing with the columns of visible rows.
    pub(crate) fn find(&self, s: &str) -> Option<StrId> {
        self.index.strings().find(s)
    }

    fn vault_at(&self, v: u32) -> Option<VVault<'_>> {
        let pass = self.admit_at(v)?;
        Some(VVault {
            gate: self,
            v,
            pass,
        })
    }

    /// The vaults of the index the caller may read, in id order.
    pub fn vaults(&self) -> Vec<VVault<'_>> {
        let mut out = Vec::new();
        for v in 0..self.open.len() {
            if let Some(vault) = self.vault_at(v as u32) {
                out.push(vault);
            }
        }
        out
    }

    /// The vault with this id, when the caller may read it and the index holds it. A
    /// vault outside the reach is a vault that does not exist.
    pub fn vault(&self, name: &str) -> Option<VVault<'_>> {
        self.admit(name)?;
        let v = self.index.vault_named(name)?;
        self.vault_at(v)
    }

    /// The note with this id, when the caller may read its vault.
    pub(crate) fn note(&self, id: u32) -> Option<VNote<'_>> {
        let row = self.index.notes().get(id as usize)?;
        let pass = self.admit_at(row.vault)?;
        Some(VNote {
            gate: self,
            id,
            pass,
        })
    }

    /// The note a read-set row names, as a place: `None` unless the row names a note
    /// of a vault the caller may read. The vault need not be in the index.
    pub fn served(&self, read: &ReadRow) -> Option<NoteLoc> {
        if ReadKind::from_code(read.kind) != Some(ReadKind::Note) {
            return None;
        }
        let vault = self.index.strings().opt(read.note_vault)?;
        let pass = self.admit(vault)?;
        Some(NoteLoc {
            vault: vault.to_string(),
            note: self.index.str(read.target).to_string(),
            checksum: match self.index.strings().opt(read.pin) {
                Some(pin) => pin.to_string(),
                None => String::new(),
            },
            lines: None,
            line_id: None,
            pass,
        })
    }

    /// Every anchor into a repository in notes the caller may read, in (vault, path,
    /// line, position) order.
    pub fn links_into(&self, repo: &str) -> Vec<(VNote<'_>, &LinkRow)> {
        let mut out = Vec::new();
        for i in self.index.links_into(repo) {
            let row = match self.index.links().get(*i as usize) {
                Some(row) => row,
                None => continue,
            };
            if let Some(note) = self.note(row.note) {
                out.push((note, row));
            }
        }
        out
    }

    /// The notes that hold an observation line with this line id, among those the caller
    /// may read, each at its first such line: the first `limit` of them, in (vault, path)
    /// order.
    pub fn holders_of(&self, line_id: &str, limit: usize) -> Vec<NoteLoc> {
        let mut out: Vec<NoteLoc> = Vec::new();
        let wanted = match self.find(line_id) {
            Some(id) => id,
            None => return out,
        };
        // The rows of a note follow one another.
        let mut last: Option<u32> = None;
        for obs in self.index.obs() {
            if out.len() >= limit {
                break;
            }
            if obs.line_id != wanted || last == Some(obs.note) {
                continue;
            }
            if let Some(note) = self.note(obs.note) {
                last = Some(obs.note);
                out.push(note.line_loc(obs.line, Some(line_id)));
            }
        }
        out
    }

    /// The lines whose writer had been served code of a repository: every read-set
    /// row of kind `code` or `commit` whose target starts with `code://<repo>`, with
    /// each line its write wrote, for writes of vaults the caller may read. In (note,
    /// line, place in the read-set) order.
    pub fn code_reads(&self, repo: &str) -> Vec<(VNote<'_>, &ObsRow, &ReadRow)> {
        let lower = format!("code://{repo}");
        let upper = format!("code://{repo}\u{10ffff}");
        let from = self.index.strings().lower_bound(&lower);
        let to = self.index.strings().lower_bound(&upper);
        let mut found: Vec<(u32, u32, u64, u32)> = Vec::new();
        for kind in [ReadKind::Code, ReadKind::Commit] {
            for r in self.index.reads_with_target(kind, from, to) {
                let read = match self.index.reads().get(*r as usize) {
                    Some(read) => read,
                    None => continue,
                };
                for o in self.index.obs_of_write(read.write) {
                    if let Some(obs) = self.index.obs().get(*o as usize) {
                        found.push((obs.note, obs.line, read.ord, *r));
                    }
                }
            }
        }
        found.sort();
        let mut out = Vec::new();
        for (note, line, _, r) in found {
            let note = match self.note(note) {
                Some(note) => note,
                None => continue,
            };
            let obs = match note.obs_at(line) {
                Some(obs) => obs,
                None => continue,
            };
            // The write is one of the note's vault: `Index::seal` says so, and it is
            // checked here again.
            if note.write(obs).is_none() {
                continue;
            }
            if let Some(read) = self.index.reads().get(r as usize) {
                out.push((note, obs, read));
            }
        }
        out
    }

    /// The counts of the vaults the caller may read.
    pub fn counts(&self) -> VaultCounts {
        let mut sum = VaultCounts::default();
        for vault in self.vaults() {
            let row = match self.index.vaults().get(vault.v as usize) {
                Some(row) => row,
                None => continue,
            };
            sum.rejected_authors += row.rejected_authors;
            sum.unreadable = sum
                .unreadable
                .saturating_add(row.unreadable)
                .saturating_add(row.skipped);
            sum.oversize += self.index.oversize_of_vault(vault.v).len() as u64;
            for note in vault.notes() {
                sum.notes += 1;
                sum.anchors += note.links().len() as u64;
                for obs in note.obs() {
                    sum.lines += 1;
                    if obs.provenance == 0 || !obs.has_evidence {
                        sum.defects += 1;
                    }
                }
            }
        }
        sum
    }
}

impl<'g> VVault<'g> {
    /// The vault's id.
    pub fn name(&self) -> &'g str {
        match self.gate.index.vaults().get(self.v as usize) {
            Some(row) => self.gate.index.str(row.name),
            None => "",
        }
    }

    /// The notes of the vault, in path order.
    pub fn notes(&self) -> Vec<VNote<'g>> {
        let (first, end) = self.gate.index.notes_of_vault(self.v);
        let mut out = Vec::with_capacity((end - first) as usize);
        for id in first..end {
            out.push(VNote {
                gate: self.gate,
                id,
                pass: self.pass,
            });
        }
        out
    }

    /// The note at a path.
    pub fn note_at(&self, path: &str) -> Option<VNote<'g>> {
        let id = self.gate.index.note_at(self.v, path)?;
        Some(VNote {
            gate: self.gate,
            id,
            pass: self.pass,
        })
    }

    /// True when the vault holds a note at this path that is over the size limit, and
    /// so is not indexed.
    pub fn is_oversize(&self, path: &str) -> bool {
        let id = match self.gate.index.strings().find(path) {
            Some(id) => id,
            None => return false,
        };
        for row in self.gate.index.oversize_of_vault(self.v) {
            if row.path == id {
                return true;
            }
        }
        false
    }

    /// The author rows of the vault, in (id, shadow) order.
    pub fn authors(&self) -> &'g [AuthorRow] {
        self.gate.index.authors_of_vault(self.v)
    }

    /// The write of this vault with an id.
    pub fn write(&self, id: &str) -> Option<VWrite<'g>> {
        let w = self.gate.index.write_at(self.v, id)?;
        Some(VWrite {
            gate: self.gate,
            w,
            pass: self.pass,
        })
    }
}

impl<'g> VNote<'g> {
    /// The note's place in the index. Never part of an answer: ids depend on the
    /// notes of every vault, also of those the caller cannot see.
    pub(crate) fn id(&self) -> u32 {
        self.id
    }

    pub fn row(&self) -> &'g NoteRow {
        // A view is made for an id that names a row only.
        &self.gate.index.notes()[self.id as usize]
    }

    pub fn vault(&self) -> VVault<'g> {
        VVault {
            gate: self.gate,
            v: self.row().vault,
            pass: self.pass,
        }
    }

    pub fn vault_name(&self) -> &'g str {
        self.vault().name()
    }

    pub fn path(&self) -> &'g str {
        self.gate.index.str(self.row().path)
    }

    pub fn title(&self) -> &'g str {
        self.gate.index.str(self.row().title)
    }

    /// `sha256:` and 64 hex digits.
    pub fn checksum(&self) -> String {
        checksum_to_string(&self.row().checksum)
    }

    /// The note's bytes, when the snapshot holds the bytes the index was built from.
    pub fn bytes(&self) -> Option<&'g [u8]> {
        match self.gate.texts.get(self.id as usize) {
            Some(bytes) => *bytes,
            None => None,
        }
    }

    pub fn obs(&self) -> &'g [ObsRow] {
        self.gate.index.obs_of_note(self.id)
    }

    /// The observation at a line.
    pub fn obs_at(&self, line: u32) -> Option<&'g ObsRow> {
        for obs in self.obs() {
            if obs.line == line {
                return Some(obs);
            }
        }
        None
    }

    pub fn rels(&self) -> &'g [RelRow] {
        self.gate.index.rels_of_note(self.id)
    }

    pub fn links(&self) -> &'g [LinkRow] {
        self.gate.index.links_of_note(self.id)
    }

    /// The author of a line of this note.
    pub fn author(&self, obs: &ObsRow) -> Option<&'g AuthorRow> {
        let row = self.gate.index.authors().get(obs.author as usize)?;
        if row.vault == self.row().vault {
            Some(row)
        } else {
            None
        }
    }

    /// The author row with the id of a line's author: the row the reference's catalog
    /// joins a line to. It is the line's author unless another author shares the id.
    pub fn author_by_id(&self, obs: &ObsRow) -> Option<&'g AuthorRow> {
        let own = self.author(obs)?;
        if own.shadow == 0 {
            return Some(own);
        }
        for row in self.vault().authors() {
            if row.id == own.id && row.shadow == 0 {
                return Some(row);
            }
        }
        None
    }

    /// The write a line came from.
    pub fn write(&self, obs: &ObsRow) -> Option<VWrite<'g>> {
        if obs.write == NONE {
            return None;
        }
        let row = self.gate.index.writes().get(obs.write as usize)?;
        if row.vault != self.row().vault {
            return None;
        }
        Some(VWrite {
            gate: self.gate,
            w: obs.write,
            pass: self.pass,
        })
    }

    /// The note a relation of this note resolves to. It is a note of the same vault.
    pub fn target(&self, rel: &RelRow) -> Option<VNote<'g>> {
        if rel.to_note == NONE {
            return None;
        }
        let to = self.gate.note(rel.to_note)?;
        if to.row().vault != self.row().vault {
            return None;
        }
        Some(VNote {
            gate: self.gate,
            id: to.id,
            pass: to.pass,
        })
    }

    /// The relations that point at this note, with the notes they are in, in
    /// (pointing note, line, position) order.
    pub fn incoming(&self) -> Vec<(VNote<'g>, &'g RelRow)> {
        let mut out = Vec::new();
        for i in self.gate.index.rels_to(self.id) {
            let rel = match self.gate.index.rels().get(*i as usize) {
                Some(rel) => rel,
                None => continue,
            };
            if let Some(from) = self.gate.note(rel.note) {
                out.push((
                    VNote {
                        gate: self.gate,
                        id: from.id,
                        pass: from.pass,
                    },
                    rel,
                ));
            }
        }
        out
    }

    /// The lines whose writer had been served this note before writing them, in any
    /// vault the caller may read, with the read-set row that says so. In (note, line)
    /// order.
    pub fn served_to(&self) -> Vec<(VNote<'g>, &'g ObsRow, &'g ReadRow)> {
        let index = self.gate.index;
        let path = self.row().path;
        let vault_name = match index.vaults().get(self.row().vault as usize) {
            Some(v) => v.name,
            None => return Vec::new(),
        };
        let mut found: Vec<(u32, u32, u32)> = Vec::new();
        let to = match path.checked_add(1) {
            Some(to) => to,
            None => return Vec::new(),
        };
        for r in index.reads_with_target(ReadKind::Note, path, to) {
            let read = match index.reads().get(*r as usize) {
                Some(read) => read,
                None => continue,
            };
            if read.note_vault != vault_name {
                continue;
            }
            for o in index.obs_of_write(read.write) {
                if let Some(obs) = index.obs().get(*o as usize) {
                    found.push((obs.note, obs.line, *r));
                }
            }
        }
        found.sort();
        let mut out = Vec::new();
        for (note, line, r) in found {
            let from = match self.gate.note(note) {
                Some(from) => from,
                None => continue,
            };
            let from = VNote {
                gate: self.gate,
                id: from.id,
                pass: from.pass,
            };
            let obs = match from.obs_at(line) {
                Some(obs) => obs,
                None => continue,
            };
            if from.write(obs).is_none() {
                continue;
            }
            if let Some(read) = index.reads().get(r as usize) {
                out.push((from, obs, read));
            }
        }
        out
    }

    /// The note as a place.
    pub fn loc(&self) -> NoteLoc {
        NoteLoc {
            vault: self.vault_name().to_string(),
            note: self.path().to_string(),
            checksum: self.checksum(),
            lines: None,
            line_id: None,
            pass: self.pass,
        }
    }

    /// A line of the note as a place.
    pub fn line_loc(&self, line: u32, line_id: Option<&str>) -> NoteLoc {
        self.loc_with(Some([line, line]), line_id)
    }

    /// The note as a place, with these lines and this line id.
    pub fn loc_with(&self, lines: Option<[u32; 2]>, line_id: Option<&str>) -> NoteLoc {
        let mut loc = self.loc();
        loc.lines = lines;
        loc.line_id = match line_id {
            Some(id) => Some(id.to_string()),
            None => None,
        };
        loc
    }
}

impl<'g> VWrite<'g> {
    pub fn row(&self) -> &'g WriteRow {
        // A view is made for a row that exists only.
        &self.gate.index.writes()[self.w as usize]
    }

    pub fn id(&self) -> &'g str {
        self.gate.index.str(self.row().id)
    }

    /// The read-set of the write, in order. A row that names a note names it by text:
    /// [`Gate::served`] makes it a place, for a vault the caller may read.
    pub fn reads(&self) -> &'g [ReadRow] {
        // The pass is the write's vault's: its rows are the write's own.
        let _: Pass = self.pass;
        self.gate.index.reads_of_write(self.w)
    }
}
