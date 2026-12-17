//! The writing side: `commits`, `commit_text`, `chain`, `change`, `symkey`, `sym_touch`,
//! `contrib` and `attr`.
//!
//! Three rules keep an index that followed many pushes equal to one built from nothing
//! (contract rule 2):
//!
//! - `commits` always holds a set that is closed under ancestry: a commit is inserted
//!   together with every ancestor the table lacks, so "is it there?" is a complete test
//!   for "is everything it reaches there?".
//! - every row of a commit is a function of that commit and the mirror alone, never of
//!   the push that brought it in;
//! - what a forced push or a dropped ref leaves unreachable is removed by [`sweep`].
//!
//! Row ids are not part of that promise (contract rule 3). They are still deterministic
//! for a given sequence of pushes: commits are inserted oldest first along the
//! first-parent chain, and the commits a merge brings in go in just before it, by
//! committer time and then object id.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use rusqlite::{Connection, OptionalExtension};

use super::delta::{Contents, Extractor, syntax_symbols};
use super::notes::{NOTE_MAX_BYTES, ParsedNote, parse_note, unread_note};
use super::trailers::{SIGNAL_GIT_AI_NOTE, Signal, parse_trailers};
use super::{AI_NOTES_REF, RefStats};
use crate::error::{Error, Result};
use crate::git::{CommitInfo, Mirror};
use crate::store::{meta_get, meta_set};
use crate::util::{Oid, join_oids};

/// Shard `meta` key: the commit of `refs/notes/ai` that the `git-ai-note` rows of
/// `contrib` and the rows of `attr` describe, as hex. The row exists exactly when the
/// mirror has that ref and `commits` is not empty.
pub const META_NOTES_HEAD: &str = "history_notes_head";

/// Shard `meta` key: the commits whose change was not indexed because their tree, or
/// the change from their first parent, expands past the tree budget of
/// [`Mirror::tree`] (a "git bomb", security review GC-1). Hex ids, sorted, one per
/// line; absent when there are none. Such a commit has its `commits`, `commit_text`
/// and `contrib` rows, but no `change` or `sym_touch` rows.
pub const META_SKIPPED_COMMITS: &str = "history_skipped_commits";

/// Shard `meta` key: the commit of `refs/notes/ai`, as hex, when its tree expands past
/// the tree budget and no note was read from it. Absent otherwise.
pub const META_NOTES_SKIPPED: &str = "history_notes_skipped";

/// How many commits [`META_SKIPPED_COMMITS`] and [`META_NOTES_SKIPPED`] name: the
/// `skipped.commits` count of `status`.
pub fn skipped_commits(conn: &Connection) -> Result<u64> {
    let history = meta_get(conn, META_SKIPPED_COMMITS)?
        .map(|list| list.lines().count() as u64)
        .unwrap_or(0);
    let notes = u64::from(meta_get(conn, META_NOTES_SKIPPED)?.is_some());
    Ok(history + notes)
}

fn read_skipped(conn: &Connection) -> Result<BTreeSet<Oid>> {
    Ok(meta_get(conn, META_SKIPPED_COMMITS)?
        .map(|list| list.lines().filter_map(Oid::from_hex).collect())
        .unwrap_or_default())
}

fn write_skipped(conn: &Connection, skipped: &BTreeSet<Oid>) -> Result<()> {
    if skipped.is_empty() {
        conn.execute("DELETE FROM meta WHERE key = ?1", [META_SKIPPED_COMMITS])?;
        return Ok(());
    }
    let list: Vec<String> = skipped.iter().map(Oid::to_hex).collect();
    meta_set(conn, META_SKIPPED_COMMITS, &list.join("\n"))
}

/// The extractor [`crate::history::index_ref`] uses: the syntax module's
/// ([`syntax_symbols`], which calls `syntax::extract`).
pub fn default_extractor() -> Extractor<'static> {
    &syntax_symbols
}

fn commit_row_id(conn: &Connection, oid: &Oid) -> Result<Option<i64>> {
    Ok(conn
        .prepare_cached("SELECT id FROM commits WHERE oid = ?1")?
        .query_row([oid], |r| r.get(0))
        .optional()?)
}

fn insert_contrib(conn: &Connection, commit_id: i64, ord: i64, signal: &Signal) -> Result<()> {
    conn.prepare_cached(
        "INSERT INTO contrib (commit_id, ord, kind, name, email, tool, model, signal, tier)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
    )?
    .execute((
        commit_id,
        ord,
        signal.kind.as_str(),
        &signal.name,
        &signal.email,
        &signal.tool,
        &signal.model,
        signal.signal,
        signal.tier,
    ))?;
    Ok(())
}

/// Inserts commits, each with everything that hangs off it.
struct Ingest<'a> {
    conn: &'a Connection,
    mirror: &'a Mirror,
    contents: Contents<'a>,
    extract: Option<Extractor<'a>>,
    /// Commits known to be in the table, by row id.
    known: HashMap<Oid, i64>,
    /// The table was empty when this run began, so `known` is all there is.
    table_was_empty: bool,
    /// Commits this run inserted, in insertion order.
    inserted: Vec<(i64, Oid)>,
    /// Commits this run inserted without their change: see [`META_SKIPPED_COMMITS`].
    skipped: Vec<Oid>,
}

impl<'a> Ingest<'a> {
    fn new(
        conn: &'a Connection,
        mirror: &'a Mirror,
        max_text_bytes: u64,
        extract: Option<Extractor<'a>>,
    ) -> Result<Ingest<'a>> {
        let table_was_empty: bool =
            conn.query_row("SELECT NOT EXISTS (SELECT 1 FROM commits)", [], |r| {
                r.get(0)
            })?;
        Ok(Ingest {
            conn,
            mirror,
            contents: Contents::new(mirror, max_text_bytes),
            extract,
            known: HashMap::new(),
            table_was_empty,
            inserted: Vec::new(),
            skipped: Vec::new(),
        })
    }

    fn lookup(&mut self, oid: &Oid) -> Result<Option<i64>> {
        if let Some(id) = self.known.get(oid) {
            return Ok(Some(*id));
        }
        if self.table_was_empty {
            return Ok(None);
        }
        let found = commit_row_id(self.conn, oid)?;
        if let Some(id) = found {
            self.known.insert(*oid, id);
        }
        Ok(found)
    }

    /// Makes sure `oid` and all its ancestors have rows, and returns its row id.
    ///
    /// The table is closed under ancestry, so the walk stops at the first commit it
    /// finds there. What is missing is inserted by committer time, then object id, and
    /// `oid` itself last.
    fn ensure(&mut self, oid: &Oid) -> Result<i64> {
        if let Some(id) = self.lookup(oid)? {
            return Ok(id);
        }
        let info = self.mirror.commit(oid)?;
        let mut missing: Vec<(i64, Oid)> = Vec::new();
        let mut seen: HashSet<Oid> = HashSet::from([*oid]);
        let mut stack: Vec<Oid> = info.parents.clone();
        while let Some(parent) = stack.pop() {
            if !seen.insert(parent) || self.lookup(&parent)?.is_some() {
                continue;
            }
            match self.mirror.commit(&parent) {
                Ok(parent_info) => {
                    stack.extend(parent_info.parents.iter().copied());
                    missing.push((parent_info.committer.time, parent));
                }
                // A parent the mirror does not hold (a shallow or damaged clone) is
                // where this history starts.
                Err(Error::NotFound(_)) => {}
                Err(e) => return Err(e),
            }
        }
        missing.sort_unstable();
        for (_, ancestor) in missing {
            let ancestor_info = self.mirror.commit(&ancestor)?;
            self.insert_commit(&ancestor_info)?;
        }
        self.insert_commit(&info)
    }

    fn symkey(&self, path: &str, qname: &str, kind: &str) -> Result<i64> {
        let found: Option<i64> = self
            .conn
            .prepare_cached("SELECT id FROM symkey WHERE path = ?1 AND qname = ?2 AND kind = ?3")?
            .query_row((path, qname, kind), |r| r.get(0))
            .optional()?;
        if let Some(id) = found {
            return Ok(id);
        }
        self.conn
            .prepare_cached("INSERT INTO symkey (path, qname, kind) VALUES (?1, ?2, ?3)")?
            .execute((path, qname, kind))?;
        Ok(self.conn.last_insert_rowid())
    }

    fn insert_commit(&mut self, info: &CommitInfo) -> Result<i64> {
        self.conn
            .prepare_cached(
                "INSERT INTO commits (oid, parents, author_name, author_email, author_time,
                                      committer_name, committer_email, commit_time, subject)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            )?
            .execute((
                &info.oid,
                join_oids(&info.parents),
                &info.author.name,
                &info.author.email,
                info.author.time,
                &info.committer.name,
                &info.committer.email,
                info.committer.time,
                info.subject(),
            ))?;
        let id = self.conn.last_insert_rowid();
        self.conn
            .prepare_cached("INSERT INTO commit_text (rowid, subject, body) VALUES (?1, ?2, ?3)")?
            .execute((id, info.subject(), info.body()))?;

        let changes = match self.mirror.changes(&info.oid) {
            Ok(changes) => changes,
            // The first parent, or a tree, is not in the mirror: nothing to compare with.
            Err(Error::NotFound(_)) => Vec::new(),
            // A tree, or the change, past the tree budget (a "git bomb"): the commit is
            // kept without its change, and counted, so the rest of the history is
            // indexed. Whether a commit is over the budget depends on it and the
            // mirror only, so a rebuild skips the same commits.
            Err(Error::NotIndexed(_)) => {
                self.skipped.push(info.oid);
                Vec::new()
            }
            Err(e) => return Err(e),
        };
        for change in &changes {
            let delta = self.contents.delta(change, self.extract)?;
            self.conn
                .prepare_cached(
                    "INSERT INTO change (commit_id, path, status, old_blob, new_blob, added, deleted)
                     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
                )?
                .execute((
                    id,
                    &change.path,
                    change.status.as_str(),
                    &change.old,
                    &change.new,
                    delta.added.map(|n| n as i64),
                    delta.deleted.map(|n| n as i64),
                ))?;
            for (qname, kind, touch) in &delta.touches {
                let key_id = self.symkey(&change.path, qname, kind)?;
                self.conn
                    .prepare_cached(
                        "INSERT INTO sym_touch (commit_id, key_id, touch) VALUES (?1, ?2, ?3)",
                    )?
                    .execute((id, key_id, touch.as_str()))?;
            }
        }
        for (ord, signal) in parse_trailers(&info.message).iter().enumerate() {
            insert_contrib(self.conn, id, ord as i64, signal)?;
        }
        self.known.insert(info.oid, id);
        self.inserted.push((id, info.oid));
        Ok(id)
    }
}

/// The newest `chain` row of a ref: its `ord` and its commit.
fn chain_tip(conn: &Connection, ref_id: i64) -> Result<Option<(i64, Oid)>> {
    Ok(conn
        .query_row(
            "SELECT ch.ord, c.oid FROM chain ch JOIN commits c ON c.id = ch.commit_id
             WHERE ch.ref_id = ?1 ORDER BY ch.ord DESC LIMIT 1",
            [ref_id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?)
}

fn chain_ord(conn: &Connection, ref_id: i64, oid: &Oid) -> Result<Option<i64>> {
    Ok(conn
        .prepare_cached(
            "SELECT ch.ord FROM chain ch JOIN commits c ON c.id = ch.commit_id
             WHERE ch.ref_id = ?1 AND c.oid = ?2",
        )?
        .query_row((ref_id, oid), |r| r.get(0))
        .optional()?)
}

/// See [`crate::history::index_ref_with`].
pub(crate) fn index_ref_with(
    conn: &Connection,
    mirror: &Mirror,
    ref_id: i64,
    new_head: &Oid,
    max_text_bytes: u64,
    extract: Option<Extractor<'_>>,
) -> Result<RefStats> {
    // The ref's own `chain` rows say where it stood, so a call that is repeated, or
    // that follows one the caller did not finish, still does the right thing.
    let mut rewritten = false;
    let (first_ord, new_chain): (i64, Vec<Oid>) = match chain_tip(conn, ref_id)? {
        None => {
            let walk = mirror.first_parent_chain(new_head, None)?;
            (0, walk.commits)
        }
        Some((tip_ord, tip)) => {
            let walk = mirror.first_parent_chain(new_head, Some(&tip))?;
            if walk.reached_stop {
                (tip_ord + 1, walk.commits)
            } else {
                // The old tip is not on the new chain: the ref was forced elsewhere. The
                // two chains agree from the root up to the newest commit they share.
                rewritten = true;
                let mut fork: Option<(usize, i64)> = None;
                for (index, oid) in walk.commits.iter().enumerate() {
                    if let Some(ord) = chain_ord(conn, ref_id, oid)? {
                        fork = Some((index, ord));
                        break;
                    }
                }
                let (keep_ord, fresh) = match fork {
                    Some((index, ord)) => (ord, walk.commits[..index].to_vec()),
                    None => (-1, walk.commits),
                };
                conn.execute(
                    "DELETE FROM chain WHERE ref_id = ?1 AND ord > ?2",
                    (ref_id, keep_ord),
                )?;
                (keep_ord + 1, fresh)
            }
        }
    };

    let mut ingest = Ingest::new(conn, mirror, max_text_bytes, extract)?;
    {
        let mut insert_chain =
            conn.prepare_cached("INSERT INTO chain (ref_id, ord, commit_id) VALUES (?1, ?2, ?3)")?;
        // `new_chain` is head first; `ord` rises towards the head.
        for (offset, oid) in new_chain.iter().rev().enumerate() {
            let commit_id = ingest.ensure(oid)?;
            insert_chain.execute((ref_id, first_ord + offset as i64, commit_id))?;
        }
    }
    if !ingest.skipped.is_empty() {
        let mut skipped = read_skipped(conn)?;
        skipped.extend(ingest.skipped.iter().copied());
        write_skipped(conn, &skipped)?;
    }
    sync_notes(conn, mirror, &ingest.inserted)?;
    Ok(RefStats {
        commits: ingest.inserted.len() as u64,
        rewritten,
        skipped: ingest.skipped.len() as u64,
    })
}

/// The commit a path of the notes tree annotates: its hex digits, with or without the
/// directory levels git fans notes out into.
fn annotated_commit(path: &str) -> Option<Oid> {
    let hex: String = path.chars().filter(|c| *c != '/').collect();
    Oid::from_hex(&hex)
}

fn read_note(mirror: &Mirror, blob: &Oid) -> Result<ParsedNote> {
    match mirror.blob_size(blob) {
        Ok(size) if size <= NOTE_MAX_BYTES => match mirror.blob(blob) {
            Ok(bytes) => Ok(parse_note(&bytes)),
            Err(Error::NotFound(_)) => Ok(unread_note()),
            Err(e) => Err(e),
        },
        Ok(_) | Err(Error::NotFound(_)) => Ok(unread_note()),
        Err(e) => Err(e),
    }
}

/// Brings the note rows (`contrib` rows with signal `git-ai-note`, and `attr`) in line
/// with `refs/notes/ai` as the mirror has it now. `new_commits` are commits inserted in
/// this transaction, which have no note rows yet. Returns how many commits had their
/// note rows written or removed.
///
/// A note is not part of the commit it annotates: it can arrive, change or go away
/// after the commit was indexed. The commit of the notes ref that the rows describe is
/// therefore kept in `meta` ([`META_NOTES_HEAD`]); when the ref has moved, the notes
/// that differ between the two are read again (all of them when the old commit is gone
/// from the mirror).
pub(crate) fn sync_notes(
    conn: &Connection,
    mirror: &Mirror,
    new_commits: &[(i64, Oid)],
) -> Result<u64> {
    let current: Option<Oid> = mirror.resolve_ref(AI_NOTES_REF).ok().map(|t| t.commit);
    let stored: Option<Oid> = meta_get(conn, META_NOTES_HEAD)?.and_then(|hex| Oid::from_hex(&hex));
    let Some(current) = current else {
        conn.execute("DELETE FROM meta WHERE key = ?1", [META_NOTES_SKIPPED])?;
        if stored.is_some() {
            return clear_note_rows(conn);
        }
        return Ok(0);
    };

    if stored == Some(current) && new_commits.is_empty() {
        return Ok(0);
    }

    let listing = match mirror.tree(&current) {
        Ok(listing) => listing,
        // The notes tree is past the tree budget (a "git bomb", GC-1): no note is read,
        // as if the ref were not there, and the notes commit is counted as skipped, so
        // the rest of the repository is still indexed.
        Err(Error::NotIndexed(_)) => {
            let cleared = clear_note_rows(conn)?;
            meta_set(conn, META_NOTES_SKIPPED, &current.to_hex())?;
            return Ok(cleared);
        }
        Err(e) => return Err(e),
    };
    conn.execute("DELETE FROM meta WHERE key = ?1", [META_NOTES_SKIPPED])?;
    let mut notes: BTreeMap<Oid, Oid> = BTreeMap::new();
    for entry in listing.entries {
        if let Some(commit) = annotated_commit(&entry.path) {
            notes.insert(commit, entry.oid);
        }
    }

    let fresh: HashSet<i64> = new_commits.iter().map(|(id, _)| *id).collect();
    let mut targets: BTreeMap<Oid, i64> = new_commits.iter().map(|(id, oid)| (*oid, *id)).collect();
    if stored != Some(current) {
        let changed: Option<Vec<Oid>> = match stored {
            Some(old) if mirror.has_commit(&old) => match mirror.diff_commits(Some(&old), &current)
            {
                Ok(changes) => Some(
                    changes
                        .iter()
                        .filter_map(|change| annotated_commit(&change.path))
                        .collect(),
                ),
                // Past the diff budget: every note is read again instead.
                Err(Error::NotIndexed(_)) => None,
                Err(e) => return Err(e),
            },
            _ => None,
        };
        match changed {
            Some(changed) => {
                for oid in changed {
                    if let Some(id) = commit_row_id(conn, &oid)? {
                        targets.insert(oid, id);
                    }
                }
            }
            None => {
                for oid in notes.keys() {
                    if let Some(id) = commit_row_id(conn, oid)? {
                        targets.insert(*oid, id);
                    }
                }
                let mut stmt = conn.prepare(
                    "SELECT DISTINCT c.oid, c.id FROM contrib k JOIN commits c ON c.id = k.commit_id
                     WHERE k.signal = ?1",
                )?;
                let annotated = stmt.query_map([SIGNAL_GIT_AI_NOTE], |r| {
                    Ok((r.get::<_, Oid>(0)?, r.get::<_, i64>(1)?))
                })?;
                for row in annotated {
                    let (oid, id) = row?;
                    targets.insert(oid, id);
                }
            }
        }
    }

    let mut touched = 0;
    for (oid, id) in &targets {
        let mut changed = false;
        if !fresh.contains(id) {
            changed |= conn
                .prepare_cached("DELETE FROM attr WHERE commit_id = ?1")?
                .execute([id])?
                > 0;
            changed |= conn
                .prepare_cached("DELETE FROM contrib WHERE commit_id = ?1 AND signal = ?2")?
                .execute((id, SIGNAL_GIT_AI_NOTE))?
                > 0;
        }
        if let Some(blob) = notes.get(oid) {
            let note = read_note(mirror, blob)?;
            // Note rows follow the commit's trailer rows.
            let base: i64 = conn
                .prepare_cached(
                    "SELECT coalesce(max(ord) + 1, 0) FROM contrib WHERE commit_id = ?1",
                )?
                .query_row([id], |r| r.get(0))?;
            for (offset, signal) in note.contribs.iter().enumerate() {
                insert_contrib(conn, *id, base + offset as i64, signal)?;
            }
            for range in &note.ranges {
                conn.prepare_cached(
                    "INSERT INTO attr (commit_id, path, start_line, end_line, contrib_ord)
                     VALUES (?1, ?2, ?3, ?4, ?5)",
                )?
                .execute((
                    id,
                    &range.path,
                    range.start_line,
                    range.end_line,
                    base + range.contrib as i64,
                ))?;
            }
            changed |= !note.contribs.is_empty();
        }
        touched += u64::from(changed);
    }

    let any_commit: bool =
        conn.query_row("SELECT EXISTS (SELECT 1 FROM commits)", [], |r| r.get(0))?;
    if any_commit {
        meta_set(conn, META_NOTES_HEAD, &current.to_hex())?;
    } else {
        conn.execute("DELETE FROM meta WHERE key = ?1", [META_NOTES_HEAD])?;
    }
    Ok(touched)
}

/// Removes every note row (`attr`, and `contrib` rows with signal `git-ai-note`) and
/// [`META_NOTES_HEAD`]. Returns how many commits had note rows.
fn clear_note_rows(conn: &Connection) -> Result<u64> {
    let cleared = conn.query_row(
        "SELECT count(DISTINCT commit_id) FROM contrib WHERE signal = ?1",
        [SIGNAL_GIT_AI_NOTE],
        |r| r.get::<_, i64>(0),
    )? as u64;
    conn.execute("DELETE FROM attr", [])?;
    conn.execute(
        "DELETE FROM contrib WHERE signal = ?1",
        [SIGNAL_GIT_AI_NOTE],
    )?;
    conn.execute("DELETE FROM meta WHERE key = ?1", [META_NOTES_HEAD])?;
    Ok(cleared)
}

/// See [`crate::history::sweep`].
pub(crate) fn sweep(conn: &Connection, mirror: &Mirror, heads: &[Oid]) -> Result<u64> {
    let reachable: HashSet<Oid> = if heads.is_empty() {
        HashSet::new()
    } else {
        mirror.reachable(heads, &[])?.into_iter().collect()
    };
    // A commit a `chain` row still names is never removed: the chains of the tracked
    // refs hold reachable commits only, so this changes nothing unless the caller passed
    // heads that do not match them, and then a wrong answer beats a broken index.
    let on_a_chain: HashSet<i64> = {
        let mut stmt = conn.prepare("SELECT commit_id FROM chain")?;
        stmt.query_map([], |r| r.get(0))?
            .collect::<rusqlite::Result<_>>()?
    };
    let mut skipped = read_skipped(conn)?;
    let skipped_before = skipped.len();
    let gone: Vec<i64> = {
        let mut stmt = conn.prepare("SELECT id, oid FROM commits ORDER BY id")?;
        let rows = stmt.query_map([], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, Oid>(1)?)))?;
        let mut gone = Vec::new();
        for row in rows {
            let (id, oid) = row?;
            if !reachable.contains(&oid) && !on_a_chain.contains(&id) {
                gone.push(id);
                skipped.remove(&oid);
            }
        }
        gone
    };
    if skipped.len() != skipped_before {
        write_skipped(conn, &skipped)?;
    }
    for id in &gone {
        for sql in [
            "DELETE FROM commit_text WHERE rowid = ?1",
            "DELETE FROM change WHERE commit_id = ?1",
            "DELETE FROM sym_touch WHERE commit_id = ?1",
            "DELETE FROM contrib WHERE commit_id = ?1",
            "DELETE FROM attr WHERE commit_id = ?1",
            "DELETE FROM lineage WHERE commit_id = ?1",
            "DELETE FROM commits WHERE id = ?1",
        ] {
            conn.prepare_cached(sql)?.execute([id])?;
        }
    }
    if !gone.is_empty() {
        conn.execute(
            "DELETE FROM symkey WHERE NOT EXISTS (SELECT 1 FROM sym_touch t WHERE t.key_id = symkey.id)
               AND NOT EXISTS (SELECT 1 FROM lineage l WHERE l.old_key = symkey.id OR l.new_key = symkey.id)
               AND NOT EXISTS (SELECT 1 FROM validity v WHERE v.key_id = symkey.id)",
            [],
        )?;
    }
    let any_commit: bool =
        conn.query_row("SELECT EXISTS (SELECT 1 FROM commits)", [], |r| r.get(0))?;
    if !any_commit {
        conn.execute("DELETE FROM meta WHERE key = ?1", [META_NOTES_HEAD])?;
    }
    Ok(gone.len() as u64)
}
