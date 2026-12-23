//! The indexing pipeline: from mirrors and the vault to the index.
//!
//! This file is the only place that decides the order of work. It calls into `text`,
//! `syntax`, `history` and `vault` for the rows each of them owns, and writes the rows
//! the contract assigns to `git` and `store` itself (`head`, `tree`, `repo`,
//! `repo_ref`, `meta`).
//!
//! ```text
//! sync_all
//! ├── sync_repo, once per repository          one transaction in that repository's shard
//! │   ├── clone or fetch the mirror           system git
//! │   ├── resolve the tracked refs
//! │   └── for each ref whose head moved
//! │       ├── for each file content not in `blob` yet, in object-id order
//! │       │   ├── text::index_blob            blob, blob_text
//! │       │   └── syntax::index_blob          sym, ref, dep, api, blob.lang, blob.parse
//! │       ├── bring `tree` to the new head    (the ref's `edge` rows are deleted first)
//! │       ├── syntax::link                    edge
//! │       ├── history::index_ref              commits, commit_text, chain, change, ...
//! │       └── write the `head` row            last
//! │   ├── drop file contents no tracked tree holds any more
//! │   └── history::sweep                      only after a dropped ref or rewritten history
//! └── sync_catalog                            one transaction in the catalog
//!     ├── repo, repo_ref
//!     ├── syntax::derive_xedges               xedge
//!     ├── history::derive_identity_and_owners identity, owner
//!     ├── vault::index_vault                  note, note_text, author, write, obs, rel, link
//!     └── delete the shards of repositories the config no longer lists
//! ```
//!
//! Every stage always runs. The version constants of the modules (`text::TEXT_INDEX` and
//! the three `PARSER_SET`s) are recorded in each index file's `meta`, and a file built
//! under other values is rebuilt from nothing.
//!
//! Rebuild equality (contract rules 2 and 3): rows are inserted in a sorted order,
//! nothing but `head.indexed_at` and the `state` columns of `repo_ref` reads the clock,
//! and integer ids never leave the process. A shard holds a `blob` row for exactly the
//! file contents in the trees of its tracked heads: a content that leaves the last tree
//! leaves the shard in the same transaction, so an index that followed many pushes holds
//! the same contents as one built from nothing at the same heads.

use std::collections::{BTreeMap, HashMap};

use rusqlite::{Connection, OptionalExtension};

use crate::error::{Error, Result};
use crate::git::{Mirror, TreeListing};
use crate::store::config::RepoConfig;
use crate::store::db::{self, Catalog, Head, NewBlob, Shard};
use crate::store::{Lease, RepoView, Root};
use crate::text::TextSkip;
use crate::util::{Oid, now_unix};
use crate::vault::VaultStats;
use crate::{history, syntax, text, vault};

/// The value of the shard's `meta.parser_set`: every rule set that shapes shard rows.
pub fn shard_parser_set() -> String {
    format!(
        "syntax={};history={}",
        syntax::PARSER_SET,
        history::PARSER_SET
    )
}

/// The value of the catalog's `meta.parser_set`: every rule set that shapes catalog rows.
pub fn catalog_parser_set() -> String {
    format!(
        "syntax={};history={};vault={}",
        syntax::PARSER_SET,
        history::PARSER_SET,
        vault::PARSER_SET
    )
}

/// What [`sync_all`] should do.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SyncOptions {
    /// Clone missing mirrors and fetch existing ones. Without it only what is already
    /// in the mirrors is indexed.
    pub fetch: bool,
    /// Sync only this repository id.
    pub repo: Option<String>,
}

impl Default for SyncOptions {
    fn default() -> Self {
        SyncOptions {
            fetch: true,
            repo: None,
        }
    }
}

/// What happened to one tracked ref.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RefSync {
    /// Full name, such as `refs/heads/main`.
    pub ref_name: String,
    /// The head the index described before; `None` the first time.
    pub old_head: Option<Oid>,
    pub new_head: Oid,
    /// Files at the new head. 0 when the head did not move and nothing was listed.
    pub files: u64,
}

impl RefSync {
    pub fn moved(&self) -> bool {
        self.old_head != Some(self.new_head)
    }
}

/// What happened to one repository.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RepoSync {
    pub repo_id: String,
    /// The mirror was cloned in this run.
    pub cloned: bool,
    /// The remote was contacted in this run (a clone or a fetch).
    pub fetched: bool,
    /// Tracked refs that resolved, in config order.
    pub refs: Vec<RefSync>,
    /// Tracked refs, as the config writes them, that the mirror does not have.
    pub missing_refs: Vec<String>,
    /// File contents added to `blob` in this run.
    pub new_blobs: u64,
    /// File contents removed from `blob` in this run, because no tracked tree holds them
    /// any more.
    pub removed_blobs: u64,
    /// Of the added contents, how many were not text-indexed, by reason.
    pub skipped_binary: u64,
    pub skipped_oversize: u64,
    pub skipped_not_utf8: u64,
    /// The failure that stopped this repository; the others were still synced.
    pub error: Option<String>,
    /// When it first failed, in Unix seconds; `None` stands for the time of the pass that
    /// writes the failure down.
    pub failing_since: Option<i64>,
    /// It was synced in an earlier run, whose catalog could not be written: a failure
    /// recorded before that is over, even if it has failed again since. Says nothing of the
    /// remote as it is now.
    pub recovered: bool,
    /// When the remote last answered with what is indexed now, in Unix seconds: in this
    /// run, or in an earlier one whose catalog could not be written, even if it has failed
    /// since.
    pub asked_at: Option<i64>,
}

/// What a whole run did.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct SyncReport {
    pub repos: Vec<RepoSync>,
    /// The vault as the catalog now describes it.
    pub vault: VaultStats,
    /// The failure that kept the catalog, and with it the vault index, from being
    /// written. The repositories above were still synced.
    pub catalog_error: Option<String>,
}

impl SyncReport {
    /// True when no repository failed and the catalog was written.
    pub fn ok(&self) -> bool {
        self.catalog_error.is_none() && self.repos.iter().all(|r| r.error.is_none())
    }
}

/// Syncs every configured repository (or the one named in `options`), then the catalog
/// and the vault. A repository that fails is reported in its [`RepoSync::error`] and
/// does not stop the others.
///
/// The `Lease` is proof that this process is the root's one indexer.
pub fn sync_all(root: &Root, lease: &Lease, options: &SyncOptions) -> Result<SyncReport> {
    if let Some(wanted) = &options.repo
        && root.config.repo(wanted).is_none()
    {
        return Err(Error::not_found(format!("no such repository: {wanted}")));
    }
    let wanted = |repo: &RepoConfig| options.repo.as_ref().is_none_or(|id| id == &repo.id);
    let sync_one = |repo: &RepoConfig, fetch: bool| match sync_repo(root, lease, repo, fetch) {
        Ok(done) => done,
        Err(e) => RepoSync {
            repo_id: repo.id.clone(),
            error: Some(e.to_string()),
            ..Default::default()
        },
    };
    let mut repos: Vec<RepoSync> = Vec::new();
    for repo in root.config.repos.iter().filter(|r| wanted(r)) {
        repos.push(sync_one(repo, options.fetch));
    }
    let mut outcome = sync_catalog(root, lease, &repos);
    if outcome.as_ref().is_err_and(Error::is_damaged_index) {
        // A damaged file showed only now. Each damaged file is deleted; the shards
        // among them are built again here, from mirrors that were fetched above.
        let (removed, done) = db::remove_damaged(root, lease);
        for repo in &root.config.repos {
            if !removed.shards.contains(&repo.id) {
                continue;
            }
            let again = sync_one(repo, false);
            match repos.iter_mut().find(|r| r.repo_id == repo.id) {
                Some(done) => {
                    let before = std::mem::replace(done, again);
                    done.cloned = before.cloned;
                    done.fetched = before.fetched;
                    done.asked_at = before.asked_at;
                    // Built again from the mirror; the fetch had failed all the same.
                    done.error = before.error.or(done.error.take());
                }
                // Not one this run was asked for: indexed again all the same, since
                // the catalog needs it.
                None => drop(again),
            }
        }
        // What was deleted is built again even when another file could not be.
        outcome = done.and_then(|()| sync_catalog(root, lease, &repos));
    }
    Ok(match outcome {
        Ok(vault) => SyncReport {
            repos,
            vault,
            catalog_error: None,
        },
        // The repositories were synced; say so, and say what stopped the catalog.
        Err(e) => SyncReport {
            repos,
            vault: VaultStats::default(),
            catalog_error: Some(e.to_string()),
        },
    })
}

/// Brings one repository's mirror and shard up to date, in one shard transaction.
///
/// With `fetch`, a missing mirror is cloned and an existing one fetched. Without it, a
/// missing mirror is `not_indexed`. A tracked ref whose head did not move costs nothing.
/// The `head` row of each ref is written last, so a reader either sees a ref wholly at
/// its old head or wholly at its new one.
pub fn sync_repo(root: &Root, lease: &Lease, repo: &RepoConfig, fetch: bool) -> Result<RepoSync> {
    let mut asked_at = None;
    match sync_repo_once(root, lease, repo, fetch, &mut asked_at) {
        Err(e) if e.is_damaged_index() => {
            // The shard is damaged. It is derived: delete it and build it again from
            // the mirror, which the first attempt has already brought up to date.
            lease.check()?;
            db::remove_shard(root, &repo.id)?;
            let mut again = sync_repo_once(root, lease, repo, false, &mut None)?;
            again.fetched = fetch;
            again.asked_at = asked_at;
            Ok(again)
        }
        other => other,
    }
}

fn sync_repo_once(
    root: &Root,
    lease: &Lease,
    repo: &RepoConfig,
    fetch: bool,
    asked_at: &mut Option<i64>,
) -> Result<RepoSync> {
    // The mirror is outside `index/`, but it too is written by the holder only.
    lease.check()?;
    let url = repo.clone_url(root.dir());
    let mirror_path = root.mirror_path(&repo.id);
    let mut report = RepoSync {
        repo_id: repo.id.clone(),
        ..Default::default()
    };

    let mirror = if fetch {
        let (mut mirror, cloned) = Mirror::ensure(&mirror_path, &url)?;
        lease.check()?;
        // A clone takes branches, tags and notes; a tracked ref elsewhere is fetched on
        // its own.
        if !cloned || repo.refs.iter().any(|r| Mirror::needs_own_refspec(r)) {
            mirror.fetch_tracking(&url, &repo.refs)?;
        }
        report.cloned = cloned;
        report.fetched = true;
        *asked_at = Some(now_unix());
        report.asked_at = *asked_at;
        mirror
    } else if mirror_path.join("HEAD").exists() {
        Mirror::open(&mirror_path)?
    } else {
        return Err(Error::not_indexed(format!(
            "repository {} has no mirror yet; sync it with fetching enabled",
            repo.id
        )));
    };

    // Tracked refs, in config order, each resolved to a full name and a commit.
    let mut targets: Vec<crate::git::RefTarget> = Vec::new();
    for name in &repo.refs {
        match mirror.resolve_ref(name) {
            Ok(target) => {
                if !targets.iter().any(|t| t.name == target.name) {
                    targets.push(target);
                }
            }
            Err(Error::NotFound(_)) => report.missing_refs.push(name.clone()),
            Err(e) => return Err(e),
        }
    }

    // Opening replaces a shard that was made under other settings, so it too is not for
    // a pass that lost its lease or was given up.
    let mut shard = crate::git::keep(|| {
        lease.check()?;
        Shard::open_rw(root, &repo.id, mirror.object_format())
    })
    .ok_or_else(|| Error::internal("the sync was given up"))??;
    if shard.replaced {
        // The refs it held are gone. The index of the old entry is what is to be served
        // until the new one was synced, so it is made whole.
        crate::git::see_it_through();
    }
    let outcome = index_into(root, lease, &mirror, &targets, &mut shard.conn, &mut report);
    if outcome.is_err() {
        release_after_failure(shard, lease);
    }
    outcome?;
    Ok(report)
}

/// After a shard transaction failed: gives back the disk space it took.
///
/// The transaction was rolled back, but its pages are still in the write-ahead log,
/// which SQLite does not shrink by itself; on a full disk that log then kept every
/// other repository from being indexed. The log is truncated. A shard that describes
/// no ref yet (a first index that failed) is deleted with its log: it holds nothing. Not
/// when `index/` was deleted meanwhile: the file at that path is then the next holder's.
fn release_after_failure(shard: Shard, lease: &Lease) {
    let empty = db::heads(&shard.conn).is_ok_and(|heads| heads.is_empty());
    let _ = shard
        .conn
        .query_row("PRAGMA wal_checkpoint(TRUNCATE)", [], |_| Ok(()));
    let path = shard.path.clone();
    drop(shard);
    if empty && lease.still_held() {
        let _ = db::remove_index_files(&path);
    }
}

/// The one shard transaction of a sync: everything between opening the shard and the
/// commit.
fn index_into(
    root: &Root,
    lease: &Lease,
    mirror: &Mirror,
    targets: &[crate::git::RefTarget],
    conn: &mut Connection,
    report: &mut RepoSync,
) -> Result<()> {
    let tx = db::begin_write(conn)?;

    let existing: Vec<Head> = db::heads(&tx)?;
    // The default ref the shard described until now: the first line of `tracked_refs`.
    let previous_default: Option<String> = db::meta_get(&tx, db::META_TRACKED_REFS)?
        .and_then(|refs| refs.lines().next().map(str::to_string));
    // Whether any tree changed, and whether commits may have become unreachable.
    let mut trees_changed = false;
    let mut history_shrank = false;
    for head in &existing {
        if !targets.iter().any(|t| t.name == head.ref_name) {
            drop_ref(&tx, head.ref_id)?;
            trees_changed = true;
            history_shrank = true;
        }
    }
    // An id is never given out twice: a reader that picked a ref which was then dropped
    // finds nothing under its id, never the files of another ref. The last one is kept
    // in SQLite's own field for such a number, since it is not an answer to anything.
    let last_ref_id: i64 = tx.query_row("PRAGMA user_version", [], |r| r.get(0))?;
    let most = existing.iter().map(|h| h.ref_id).max().unwrap_or(0);
    let mut next_ref_id = last_ref_id.max(most) + 1;

    for (position, target) in targets.iter().enumerate() {
        let known = existing.iter().find(|h| h.ref_name == target.name);
        let old_head = known.map(|h| h.commit);
        if old_head == Some(target.commit) {
            // `skipped_paths` describes the default ref. When the config makes another
            // ref the default, the count is taken again even though no head moved.
            if position == 0 && previous_default.as_deref() != Some(target.name.as_str()) {
                let listing = mirror.tree(&target.commit)?;
                db::meta_set(
                    &tx,
                    db::META_SKIPPED_PATHS,
                    &listing.skipped_paths().to_string(),
                )?;
            }
            report.refs.push(RefSync {
                ref_name: target.name.clone(),
                old_head,
                new_head: target.commit,
                files: 0,
            });
            continue;
        }
        let ref_id = match known {
            Some(head) => head.ref_id,
            None => {
                next_ref_id += 1;
                next_ref_id - 1
            }
        };

        let listing = mirror.tree(&target.commit)?;
        index_new_blobs(&tx, mirror, &listing, root.config.max_text_bytes, report)?;

        // Edges point at tree rows, so they go first; syntax::link writes them again.
        tx.execute("DELETE FROM edge WHERE ref_id = ?1", [ref_id])?;
        update_tree(&tx, ref_id, &listing)?;
        syntax::link(&tx, ref_id)?;

        trees_changed = true;
        let stats = history::index_ref(
            &tx,
            mirror,
            ref_id,
            &target.name,
            old_head.as_ref(),
            &target.commit,
            root.config.max_text_bytes,
        )?;
        history_shrank |= stats.rewritten;

        if position == 0 {
            db::meta_set(
                &tx,
                db::META_SKIPPED_PATHS,
                &listing.skipped_paths().to_string(),
            )?;
        }

        // Last: the head row flips the ref to the new commit.
        tx.execute(
            "INSERT INTO head (ref_id, ref_name, commit_oid, indexed_at) VALUES (?1, ?2, ?3, ?4)
             ON CONFLICT (ref_id) DO UPDATE SET commit_oid = excluded.commit_oid,
                                                indexed_at = excluded.indexed_at",
            (ref_id, &target.name, &target.commit, now_unix()),
        )?;
        report.refs.push(RefSync {
            ref_name: target.name.clone(),
            old_head,
            new_head: target.commit,
            files: listing.entries.len() as u64,
        });
    }

    // A content that no tracked tree holds any more leaves the shard, so the shard is a
    // function of the tracked heads and not of the pushes it happened to see.
    let swept = if trees_changed {
        sweep_blobs(&tx, mirror, root.config.max_text_bytes)?
    } else {
        SweptBlobs::default()
    };
    report.removed_blobs = swept.removed;
    if history_shrank {
        let heads: Vec<Oid> = targets.iter().map(|t| t.commit).collect();
        history::sweep(&tx, mirror, &heads)?;
    }
    // Notes under refs/notes/ai can change while no tracked head moves.
    history::refresh_notes(&tx, mirror)?;

    tx.pragma_update(None, "user_version", next_ref_id - 1)?;
    let tracked: Vec<&str> = targets.iter().map(|t| t.name.as_str()).collect();
    db::meta_set(&tx, db::META_TRACKED_REFS, &tracked.join("\n"))?;
    if targets.is_empty() {
        // No default ref, so no paths were skipped at its head. The row is written all
        // the same, so that a shard always has it.
        db::meta_set(&tx, db::META_SKIPPED_PATHS, "0")?;
    }
    for (key, added, removed) in [
        (db::META_SKIPPED_BINARY, report.skipped_binary, swept.binary),
        (
            db::META_SKIPPED_OVERSIZE,
            report.skipped_oversize,
            swept.oversize,
        ),
        (
            db::META_SKIPPED_NOT_UTF8,
            report.skipped_not_utf8,
            swept.not_utf8,
        ),
    ] {
        let total = (db::meta_count(&tx, key)? + added).saturating_sub(removed);
        db::meta_set(&tx, key, &total.to_string())?;
    }
    // Not when the config dropped or replaced the repository meanwhile.
    crate::git::keep(|| {
        lease.check()?;
        Ok::<(), Error>(tx.commit()?)
    })
    .ok_or_else(|| Error::internal("the sync was given up"))??;
    Ok(())
}

/// What [`sweep_blobs`] removed: the number of contents, and how many of them had been
/// skipped by the text index, by reason.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
struct SweptBlobs {
    removed: u64,
    binary: u64,
    oversize: u64,
    not_utf8: u64,
}

/// Deletes every `blob` row that no `tree` row points at, with its `blob_text`, `sym`,
/// `ref`, `dep` and `api` rows.
///
/// `blob` has no column for why a content was not text-indexed, so the reason is worked
/// out again here to keep the skip counts in `meta` right: by size, else from the content
/// in the mirror. A content the mirror has already pruned is not subtracted from any count.
fn sweep_blobs(conn: &Connection, mirror: &Mirror, max_text_bytes: u64) -> Result<SweptBlobs> {
    let orphans: Vec<(i64, Oid, i64, bool)> = {
        let mut stmt = conn.prepare(
            "SELECT id, oid, bytes, text FROM blob
             WHERE NOT EXISTS (SELECT 1 FROM tree WHERE tree.blob_id = blob.id)
             ORDER BY id",
        )?;
        stmt.query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?
            .collect::<rusqlite::Result<_>>()?
    };
    let mut swept = SweptBlobs::default();
    for (id, oid, bytes, text) in orphans {
        if text {
            text::remove_blob_text(conn, id)?;
        } else {
            let reason = if bytes as u64 > max_text_bytes {
                Some(TextSkip::Oversize)
            } else {
                mirror
                    .blob(&oid)
                    .ok()
                    .and_then(|content| text::classify(&content, max_text_bytes))
            };
            match reason {
                Some(TextSkip::Binary) => swept.binary += 1,
                Some(TextSkip::Oversize) => swept.oversize += 1,
                Some(TextSkip::NotUtf8) => swept.not_utf8 += 1,
                None => {}
            }
        }
        for table in ["sym", "ref", "dep", "api"] {
            conn.execute(&format!("DELETE FROM {table} WHERE blob_id = ?1"), [id])?;
        }
        conn.execute("DELETE FROM blob WHERE id = ?1", [id])?;
        swept.removed += 1;
    }
    Ok(swept)
}

/// Removes every row that belongs to a ref the config no longer tracks.
fn drop_ref(conn: &Connection, ref_id: i64) -> Result<()> {
    for table in ["edge", "validity", "chain", "tree", "head"] {
        conn.execute(&format!("DELETE FROM {table} WHERE ref_id = ?1"), [ref_id])?;
    }
    Ok(())
}

/// Indexes every file content of `listing` that `blob` does not hold yet, in ascending
/// object-id order.
fn index_new_blobs(
    conn: &Connection,
    mirror: &Mirror,
    listing: &TreeListing,
    max_text_bytes: u64,
    report: &mut RepoSync,
) -> Result<()> {
    // Entries are sorted by path, so the first path seen for a content is its smallest.
    let mut new: BTreeMap<Oid, &str> = BTreeMap::new();
    let mut known: HashMap<Oid, bool> = HashMap::new();
    for entry in &listing.entries {
        let is_known = match known.get(&entry.oid) {
            Some(k) => *k,
            None => {
                let k = db::blob_id(conn, &entry.oid)?.is_some();
                known.insert(entry.oid, k);
                k
            }
        };
        if !is_known {
            new.entry(entry.oid).or_insert(entry.path.as_str());
        }
    }
    for (oid, path) in new {
        // The size comes from the object's header. A content over the limit is never
        // read into memory: it gets the row `text::index_blob` would give it.
        let size = mirror.blob_size(&oid)?;
        let skip = if size > max_text_bytes {
            db::insert_blob(
                conn,
                &NewBlob {
                    oid,
                    lang: None,
                    bytes: size,
                    lines: 0,
                    text: false,
                    parse: "none",
                },
            )?;
            Some(TextSkip::Oversize)
        } else {
            let bytes = mirror.blob(&oid)?;
            let indexed = text::index_blob(conn, &oid, &bytes, max_text_bytes)?;
            // Only a content that was text-indexed is parsed.
            if indexed.skip.is_none() {
                syntax::index_blob(conn, indexed.blob_id, path, &bytes)?;
            }
            indexed.skip
        };
        report.new_blobs += 1;
        match skip {
            Some(TextSkip::Binary) => report.skipped_binary += 1,
            Some(TextSkip::Oversize) => report.skipped_oversize += 1,
            Some(TextSkip::NotUtf8) => report.skipped_not_utf8 += 1,
            None => {}
        }
    }
    Ok(())
}

/// Makes the `tree` rows of `ref_id` describe `listing`: rows of unchanged files are
/// kept, changed ones updated, new ones inserted in path order, and gone ones deleted.
fn update_tree(conn: &Connection, ref_id: i64, listing: &TreeListing) -> Result<()> {
    let mut old: HashMap<String, (i64, i64, i64)> = HashMap::new();
    {
        let mut stmt =
            conn.prepare("SELECT id, path, blob_id, mode FROM tree WHERE ref_id = ?1")?;
        let rows = stmt.query_map([ref_id], |r| {
            Ok((
                r.get::<_, i64>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, i64>(2)?,
                r.get::<_, i64>(3)?,
            ))
        })?;
        for row in rows {
            let (id, path, blob_id, mode) = row?;
            old.insert(path, (id, blob_id, mode));
        }
    }
    let mut blob_ids: HashMap<Oid, i64> = HashMap::new();
    let mut insert =
        conn.prepare("INSERT INTO tree (ref_id, path, blob_id, mode) VALUES (?1, ?2, ?3, ?4)")?;
    let mut update = conn.prepare("UPDATE tree SET blob_id = ?2, mode = ?3 WHERE id = ?1")?;
    for entry in &listing.entries {
        let blob_id = match blob_ids.get(&entry.oid) {
            Some(id) => *id,
            None => {
                let id = db::blob_id(conn, &entry.oid)?.ok_or_else(|| {
                    Error::internal(format!("blob {} was listed and not indexed", entry.oid))
                })?;
                blob_ids.insert(entry.oid, id);
                id
            }
        };
        let mode = i64::from(entry.mode);
        match old.remove(&entry.path) {
            Some((_, old_blob, old_mode)) if old_blob == blob_id && old_mode == mode => {}
            Some((id, _, _)) => {
                update.execute((id, blob_id, mode))?;
            }
            None => {
                insert.execute((ref_id, &entry.path, blob_id, mode))?;
            }
        }
    }
    let mut gone: Vec<i64> = old.into_values().map(|(id, _, _)| id).collect();
    gone.sort_unstable();
    let mut delete = conn.prepare("DELETE FROM tree WHERE id = ?1")?;
    for id in gone {
        delete.execute([id])?;
    }
    Ok(())
}

/// Brings the catalog up to date after repositories were synced, in one catalog
/// transaction: `repo` and `repo_ref` rows, the cross-repository edges, each
/// repository's identities and owners, and the vault tables. A repository the config no
/// longer lists loses its catalog rows in that transaction and its shard file after it.
///
/// `synced` says which repositories talked to their remote in this run; for those the
/// poller columns of `repo_ref` are refreshed too. Returns the vault counts.
pub fn sync_catalog(root: &Root, lease: &Lease, synced: &[RepoSync]) -> Result<VaultStats> {
    match sync_catalog_once(root, lease, synced) {
        Err(e) if e.is_damaged_index() => {
            // The catalog, or a shard it reads, is damaged. If it is the catalog, it is
            // deleted and written again here. A damaged shard is the caller's to
            // delete and build again ([`db::remove_damaged`]): this function does not
            // index repositories.
            let catalog = root.catalog_path();
            if catalog.exists() && db::is_damaged(&catalog).unwrap_or(false) {
                lease.check()?;
                db::remove_index_files(&catalog)?;
                return sync_catalog_once(root, lease, synced);
            }
            Err(e)
        }
        other => other,
    }
}

fn sync_catalog_once(root: &Root, lease: &Lease, synced: &[RepoSync]) -> Result<VaultStats> {
    lease.check()?;
    let mut catalog = Catalog::open_rw(root)?;
    let tx = db::begin_write(&mut catalog.conn)?;
    let now = now_unix();

    // repo: one row per configured repository, new rows in id order.
    let mut configured: Vec<&RepoConfig> = root.config.repos.iter().collect();
    configured.sort_by(|a, b| a.id.cmp(&b.id));
    let stale: Vec<(i64, String)> = {
        let mut stmt = tx.prepare("SELECT id, name FROM repo ORDER BY name")?;
        stmt.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
            .collect::<rusqlite::Result<Vec<(i64, String)>>>()?
            .into_iter()
            .filter(|(_, name)| root.config.repo(name).is_none())
            .collect()
    };
    for (repo_row, _) in &stale {
        tx.execute(
            "UPDATE link SET repo_id = NULL WHERE repo_id = ?1",
            [repo_row],
        )?;
        for sql in [
            "DELETE FROM repo_ref WHERE repo_id = ?1",
            "DELETE FROM xedge WHERE src_repo = ?1 OR dst_repo = ?1",
            "DELETE FROM identity WHERE repo_id = ?1",
            "DELETE FROM owner WHERE repo_id = ?1",
            "DELETE FROM repo WHERE id = ?1",
        ] {
            tx.execute(sql, [repo_row])?;
        }
    }
    // What went wrong with each repository in this run, for `status`; a run that reached
    // the remote without an error clears what an earlier one recorded.
    for (repo_id, _) in db::sync_errors(&tx)? {
        if root.config.repo(&repo_id).is_none() {
            db::clear_sync_error(&tx, &repo_id)?;
        }
    }
    for done in synced {
        match &done.error {
            Some(message) => {
                if done.recovered {
                    // The failure that is recorded was over before this one.
                    db::clear_sync_error(&tx, &done.repo_id)?;
                }
                let since = done.failing_since.unwrap_or(now);
                db::record_sync_error(&tx, &done.repo_id, since, message)?;
            }
            None if done.fetched || done.recovered => db::clear_sync_error(&tx, &done.repo_id)?,
            None => {}
        }
    }
    let mut moved: Vec<(i64, &RepoConfig, Oid)> = Vec::new();
    // A repository that had a default head and has none any more.
    let mut lost_head = false;
    for repo in &configured {
        let before: Option<String> = tx
            .query_row("SELECT url FROM repo WHERE name = ?1", [&repo.id], |r| {
                r.get(0)
            })
            .optional()?;
        tx.execute(
            "INSERT INTO repo (name, url) VALUES (?1, ?2)
             ON CONFLICT (name) DO UPDATE SET url = excluded.url",
            (&repo.id, &repo.url),
        )?;
        let repo_row = db::catalog_repo_id(&tx, &repo.id)?
            .ok_or_else(|| Error::internal("a repo row vanished inside its transaction"))?;

        if before.is_some_and(|url| url != repo.url) {
            // These say what the remote before this one answered.
            tx.execute(
                "UPDATE repo_ref SET remote_head = NULL, checked_at = NULL, behind_since = NULL
                 WHERE repo_id = ?1",
                [repo_row],
            )?;
        }

        // repo_ref: a copy of the shard's head table.
        let heads = match Shard::open_ro(root, &repo.id) {
            Ok(shard) => db::heads(&shard.conn)?,
            Err(Error::NotIndexed(_)) => Vec::new(),
            Err(e) => return Err(e),
        };
        let done = synced.iter().find(|s| s.repo_id == repo.id);
        let asked_at = done.and_then(|s| s.asked_at);
        let kept: Vec<String> = {
            let mut stmt = tx.prepare("SELECT ref_name FROM repo_ref WHERE repo_id = ?1")?;
            stmt.query_map([repo_row], |r| r.get(0))?
                .collect::<rusqlite::Result<_>>()?
        };
        for name in kept {
            if !heads.iter().any(|h| h.ref_name == name) {
                tx.execute(
                    "DELETE FROM repo_ref WHERE repo_id = ?1 AND ref_name = ?2",
                    (repo_row, &name),
                )?;
            }
        }
        for head in &heads {
            tx.execute(
                "INSERT INTO repo_ref (repo_id, ref_name, indexed_head, indexed_at)
                 VALUES (?1, ?2, ?3, ?4)
                 ON CONFLICT (repo_id, ref_name) DO UPDATE SET
                     indexed_head = excluded.indexed_head, indexed_at = excluded.indexed_at",
                (repo_row, &head.ref_name, &head.commit, head.indexed_at),
            )?;
            if let Some(asked_at) = asked_at {
                // The mirror was fetched then, so the remote's head was the indexed one.
                // Nothing has asked since: a server polls only once the catalog has this.
                tx.execute(
                    "UPDATE repo_ref SET remote_head = indexed_head, checked_at = ?3, behind_since = NULL
                     WHERE repo_id = ?1 AND ref_name = ?2",
                    (repo_row, &head.ref_name, asked_at),
                )?;
            }
        }

        if let Some(default_head) = heads.first() {
            let derived: Option<Oid> = tx
                .query_row(
                    "SELECT derived_head FROM repo WHERE id = ?1",
                    [repo_row],
                    |r| r.get(0),
                )
                .optional()?
                .flatten();
            if derived != Some(default_head.commit) {
                moved.push((repo_row, repo, default_head.commit));
            }
        } else {
            // No tracked ref is indexed any more (the config tracks only refs the
            // remote dropped): nothing is derived from this repository, as in an index
            // built from scratch.
            let cleared = tx.execute(
                "UPDATE repo SET derived_head = NULL WHERE id = ?1 AND derived_head IS NOT NULL",
                [repo_row],
            )?;
            if cleared > 0 {
                lost_head = true;
                for sql in [
                    "DELETE FROM identity WHERE repo_id = ?1",
                    "DELETE FROM owner WHERE repo_id = ?1",
                ] {
                    tx.execute(sql, [repo_row])?;
                }
            }
        }
    }

    // Rows derived from the default head of each repository.
    if !moved.is_empty() || lost_head {
        syntax::derive_xedges(&tx, root)?;
        for (repo_row, repo, head) in &moved {
            match RepoView::open(root, &repo.id) {
                Ok(view) => history::derive_identity_and_owners(&tx, *repo_row, &view)?,
                // The mirror or the shard went away since the repository was synced:
                // leave derived_head as it is, so the next run tries again.
                Err(Error::NotIndexed(_)) => continue,
                Err(e) => return Err(e),
            }
            tx.execute(
                "UPDATE repo SET derived_head = ?2 WHERE id = ?1",
                (repo_row, head),
            )?;
        }
    }

    let stats = index_vault_in(&tx, root)?;
    lease.check()?;
    tx.commit()?;
    // After the catalog stopped listing a repository, its shard goes: the index holds
    // what the config lists and nothing else. Its mirror is truth and stays.
    db::remove_unlisted_shards(root, lease)?;
    Ok(stats)
}

/// Rebuilds only the vault tables of the catalog, in one catalog transaction. The
/// server's indexer runs this when files in the vault changed, for example after a
/// `note_append`.
pub fn sync_vault(root: &Root, lease: &Lease) -> Result<VaultStats> {
    let once = || -> Result<VaultStats> {
        lease.check()?;
        let mut catalog = Catalog::open_rw(root)?;
        let tx = db::begin_write(&mut catalog.conn)?;
        let stats = index_vault_in(&tx, root)?;
        lease.check()?;
        tx.commit()?;
        Ok(stats)
    };
    match once() {
        Err(e) if e.is_damaged_index() => {
            // A damaged catalog is deleted. The vault tables are written again here;
            // the repository rows come back with the next `sync_catalog`.
            let catalog = root.catalog_path();
            if catalog.exists() && db::is_damaged(&catalog).unwrap_or(false) {
                lease.check()?;
                db::remove_index_files(&catalog)?;
                return once();
            }
            Err(e)
        }
        other => other,
    }
}

fn index_vault_in(catalog: &Connection, root: &Root) -> Result<VaultStats> {
    // Taken before the files are read, and stored in the same transaction as the rows:
    // a file that changes during the pass makes the next summary differ, and a catalog
    // made again from nothing has no summary, so the vault pass runs again.
    let summary = vault::vaults_summary(root);
    let stats = vault::index_vault(catalog, root)?;
    // Kept in `meta` so that `status` can report them from any process.
    db::set_vault_stats(catalog, &stats)?;
    vault::store_summary(catalog, &summary)?;
    Ok(stats)
}

/// What one round of asking the remotes found.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Polled {
    /// Repositories that are behind and should be synced.
    pub behind: Vec<String>,
    /// Repositories whose remote could not be asked, with the reason and the time.
    pub failed: Vec<RepoSync>,
}

/// Asks every remote for the commits its tracked refs point at (`git ls-remote`) and
/// records the answers in the `state` columns of `repo_ref`: `remote_head`,
/// `checked_at`, and `behind_since`, which is set when a remote head first differs from
/// the indexed one and cleared when they are equal again.
///
/// Each tracked ref is asked for by the full name the mirror resolves it to, and only an
/// answer with exactly that name counts: `git ls-remote <url> main` also lists
/// `refs/remotes/origin/main` and a tag named `main`. `"HEAD"` is therefore the branch
/// the mirror's `HEAD` names, as everywhere else; when the remote says its `HEAD` is
/// another branch now, the repository is behind, and the fetch of its sync follows.
///
/// Returns the ids of the repositories that are behind and should be synced. A remote
/// that cannot be reached is skipped, and its rows keep what was last seen.
pub fn poll_remotes(root: &Root, lease: &Lease) -> Result<Vec<String>> {
    Ok(poll_remotes_except(root, lease, &[])?.behind)
}

/// [`poll_remotes`] without the repositories in `skip`, and with the remotes that could
/// not be asked. A failure is recorded for `status` and does not stop the others.
pub fn poll_remotes_except(root: &Root, lease: &Lease, skip: &[String]) -> Result<Polled> {
    match poll_once(root, lease, skip) {
        Err(e) if e.is_damaged_index() => {
            // A damaged catalog is deleted; with no catalog every repository counts as
            // behind, and the sync that follows writes it again.
            let catalog = root.catalog_path();
            if catalog.exists() && db::is_damaged(&catalog).unwrap_or(false) {
                lease.check()?;
                db::remove_index_files(&catalog)?;
                return poll_once(root, lease, skip);
            }
            Err(e)
        }
        other => other,
    }
}

fn poll_once(root: &Root, lease: &Lease, skip: &[String]) -> Result<Polled> {
    lease.check()?;
    let mut catalog = Catalog::open_rw(root)?;
    let mut polled = Polled::default();
    for repo in &root.config.repos {
        if skip.contains(&repo.id) {
            continue;
        }
        let now = now_unix();
        match poll_one(root, lease, &mut catalog.conn, repo, now) {
            Ok(true) => polled.behind.push(repo.id.clone()),
            Ok(false) => {}
            Err(e) => {
                let message = e.to_string();
                lease.check()?;
                db::record_sync_error(&catalog.conn, &repo.id, now, &message)?;
                polled.failed.push(RepoSync {
                    repo_id: repo.id.clone(),
                    error: Some(message),
                    failing_since: Some(now),
                    ..Default::default()
                });
            }
        }
    }
    Ok(polled)
}

/// Asks one remote. True when the repository is behind.
fn poll_one(
    root: &Root,
    lease: &Lease,
    catalog: &mut Connection,
    repo: &RepoConfig,
    now: i64,
) -> Result<bool> {
    let mirror_path = root.mirror_path(&repo.id);
    if !mirror_path.join("HEAD").exists() {
        return Ok(true);
    }
    let Some(repo_row) = db::catalog_repo_id(catalog, &repo.id)? else {
        return Ok(true);
    };
    // A shard deleted under a running server (the index is derived, and safe to
    // delete): behind, so the sync builds it again from the mirror.
    if !root.shard_path(&repo.id).is_file() {
        return Ok(true);
    }
    let mirror = Mirror::open(&mirror_path)?;
    // Full names of the tracked refs the mirror has, and the config's names of those
    // it does not have (a branch that did not exist at the last fetch).
    let mut tracked: Vec<String> = Vec::new();
    let mut absent: Vec<&str> = Vec::new();
    for name in &repo.refs {
        match mirror.resolve_ref(name) {
            Ok(target) => {
                if !tracked.contains(&target.name) {
                    tracked.push(target.name);
                }
            }
            Err(_) => absent.push(name),
        }
    }
    let follows_default = repo.refs.iter().any(|name| name == "HEAD");
    let mut patterns: Vec<&str> = tracked.iter().map(String::as_str).collect();
    patterns.extend(absent.iter().copied());
    if follows_default && !patterns.contains(&"HEAD") {
        patterns.push("HEAD");
    }
    let (remote, default_branch) =
        crate::git::ls_remote_with_default(&repo.clone_url(root.dir()), &patterns)?;
    let tx = db::begin_write(catalog)?;
    let mut repo_behind = false;
    for ref_name in &tracked {
        let seen = remote.iter().find(|r| &r.name == ref_name);
        let indexed: Option<Option<Oid>> = tx
            .query_row(
                "SELECT indexed_head FROM repo_ref WHERE repo_id = ?1 AND ref_name = ?2",
                (repo_row, ref_name),
                |r| r.get(0),
            )
            .optional()?;
        match (seen, indexed) {
            (Some(seen), Some(indexed)) => {
                let is_behind = indexed != Some(seen.commit);
                repo_behind |= is_behind;
                tx.execute(
                    "UPDATE repo_ref SET remote_head = ?3, checked_at = ?4,
                            behind_since = CASE WHEN ?5 THEN coalesce(behind_since, ?4) ELSE NULL END
                     WHERE repo_id = ?1 AND ref_name = ?2",
                    (repo_row, ref_name, &seen.commit, now, is_behind),
                )?;
            }
            // In the mirror and never indexed: a sync indexes it.
            (Some(_), None) => repo_behind = true,
            // The remote dropped a ref the index still describes: a sync prunes it.
            (None, Some(_)) => repo_behind = true,
            (None, None) => {}
        }
    }
    // A tracked ref the mirror does not have yet is worth a fetch once the remote
    // has it.
    for name in absent {
        repo_behind |= remote.iter().any(|r| names_ref(name, &r.name));
    }
    // The remote made another branch its default: the fetch of a sync follows it.
    if follows_default
        && let Some(branch) = &default_branch
        && mirror.head_branch().as_ref() != Some(branch)
    {
        repo_behind = true;
    }
    db::clear_sync_error(&tx, &repo.id)?;
    lease.check()?;
    tx.commit()?;
    Ok(repo_behind)
}

/// True when `short`, a ref as the config writes it, names the ref `full` by git's
/// lookup rules: the name itself, or the name under `refs/`, `refs/tags/`, `refs/heads/`
/// or `refs/remotes/`.
fn names_ref(short: &str, full: &str) -> bool {
    full == short
        || ["refs/", "refs/tags/", "refs/heads/", "refs/remotes/"]
            .iter()
            .any(|prefix| full.strip_prefix(prefix) == Some(short))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::testkit::TestRepo;
    use crate::store::testkit::TestRoot;

    fn count(conn: &Connection, sql: &str) -> i64 {
        conn.query_row(sql, [], |r| r.get(0)).unwrap()
    }

    fn tree_paths(conn: &Connection, ref_name: &str) -> Vec<(String, i64)> {
        let mut stmt = conn
            .prepare(
                "SELECT t.path, t.mode FROM tree t JOIN head h ON h.ref_id = t.ref_id
                 WHERE h.ref_name = ?1 ORDER BY t.path",
            )
            .unwrap();
        stmt.query_map([ref_name], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap()
    }

    fn fixture() -> (tempfile::TempDir, TestRepo, TestRoot) {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream/payments"));
        repo.write("README.md", "# Payments\n");
        repo.write("src/price.rs", "fn price() -> u32 { 1 }\n");
        repo.write("logo.png", b"\x89PNG\x00\x00binary");
        repo.commit("Add the price function");
        let root = TestRoot::new(
            tmp.path().join("root"),
            &[("example.test/acme/payments", &repo)],
        );
        (tmp, repo, root)
    }

    /// A reader that holds the head of a ref the config just dropped must not be given
    /// the files of the ref that came instead.
    #[test]
    fn a_ref_that_replaces_another_does_not_take_its_id() {
        let (_tmp, repo, t) = fixture();
        repo.git(&["branch", "dev"]);
        repo.git(&["branch", "topic"]);
        let id = "example.test/acme/payments";
        let lease = t.lease();
        let mut entry = t.root.config.repo(id).unwrap().clone();
        sync_repo(&t.root, &lease, &entry, true).unwrap();
        let head = || RepoView::open(&t.root, id).unwrap().default_head().clone();
        let before = head();
        entry.refs = vec!["dev".into()];
        sync_repo(&t.root, &lease, &entry, true).unwrap();
        let after = head();
        assert_eq!(after.ref_name, "refs/heads/dev");
        assert_ne!(after.ref_id, before.ref_id);
        // Nor when it comes after a sync in which neither was there.
        let mut ids = vec![before.ref_id, after.ref_id];
        for refs in [&["dev", "HEAD"][..], &["dev"], &["dev", "topic"]] {
            entry.refs = refs.iter().map(|name| name.to_string()).collect();
            sync_repo(&t.root, &lease, &entry, true).unwrap();
            let heads = RepoView::open(&t.root, id).unwrap().heads;
            if let Some(added) = heads.get(1) {
                assert!(!ids.contains(&added.ref_id), "{ids:?} {heads:?}");
                ids.push(added.ref_id);
            }
        }
        assert_eq!(ids.len(), 4);
    }

    /// A shard transaction that failed must not keep disk space: on a full disk the
    /// left-over log of one repository kept every other from being indexed.
    #[test]
    fn a_failed_first_index_leaves_no_shard_files_and_a_failed_later_one_keeps_the_shard() {
        let (_tmp, _repo, t) = fixture();
        let id = "example.test/acme/payments";
        let files = |root: &Root| -> Vec<String> {
            let dir = root.shard_path(id).parent().unwrap().to_path_buf();
            let mut names: Vec<String> = std::fs::read_dir(dir)
                .map(|entries| {
                    entries
                        .flatten()
                        .map(|e| e.file_name().to_string_lossy().into_owned())
                        .collect()
                })
                .unwrap_or_default();
            names.sort();
            names
        };
        let lease = t.lease();
        // A shard that describes no ref: what a first index that failed leaves.
        let shard = Shard::open_rw(&t.root, id, crate::git::ObjectFormat::Sha1).unwrap();
        assert!(!files(&t.root).is_empty());
        release_after_failure(shard, &lease);
        assert_eq!(files(&t.root), Vec::<String>::new());

        // A shard that describes a ref is kept, and its log is cut to nothing.
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let shard = Shard::open_rw(&t.root, id, crate::git::ObjectFormat::Sha1).unwrap();
        release_after_failure(shard, &lease);
        assert!(files(&t.root).contains(&"payments-v1.sqlite".to_string()));
        let mut wal = t.root.shard_path(id).into_os_string();
        wal.push("-wal");
        let wal_bytes = std::fs::metadata(std::path::PathBuf::from(wal)).map_or(0, |m| m.len());
        assert_eq!(wal_bytes, 0);
        assert_eq!(
            db::heads(&Shard::open_ro(&t.root, id).unwrap().conn)
                .unwrap()
                .len(),
            1
        );
    }

    /// After `index/` was deleted, what is there is another holder's: whoever had the lease
    /// before neither deletes it nor writes into it. On Unix, where a lease can tell.
    #[cfg(unix)]
    #[test]
    fn a_lost_lease_leaves_the_next_holders_index_alone() {
        let (_tmp, repo, t) = fixture();
        let id = "example.test/acme/payments";
        let lease = t.lease();
        let shard = Shard::open_rw(&t.root, id, crate::git::ObjectFormat::Sha1).unwrap();
        std::fs::remove_dir_all(t.root.index_dir()).unwrap();
        let theirs = t.lease();
        sync_all(&t.root, &theirs, &SyncOptions::default()).unwrap();
        release_after_failure(shard, &lease);
        assert!(t.root.shard_path(id).exists());

        // Nor does a pass that began under the lost lease write into those files.
        let old = t.root.config.repo(id).unwrap();
        let branch = RepoConfig {
            refs: vec!["late".into()],
            ..old.clone()
        };
        repo.git(&["branch", "late"]);
        let mirror = Mirror::open(&t.root.mirror_path(id)).unwrap();
        for pass in [
            poll_remotes(&t.root, &lease).map(|_| ()),
            sync_repo(&t.root, &lease, &branch, true).map(|_| ()),
            sync_catalog(&t.root, &lease, &[]).map(|_| ()),
            sync_vault(&t.root, &lease).map(|_| ()),
        ] {
            assert!(pass.unwrap_err().to_string().contains("the lease with it"));
        }
        assert!(mirror.resolve_ref("late").is_err(), "nothing was fetched");
        // Not even one with other settings, or whose config lists nothing, which would
        // delete the shard.
        let mut other = t.root.clone();
        other.config.max_text_bytes += 1;
        sync_repo(&other, &lease, old, true).unwrap_err();
        other.config.repos.clear();
        db::remove_unlisted_shards(&other, &lease).unwrap_err();
        let heads = RepoView::open(&t.root, id).unwrap().heads;
        assert!(heads.iter().all(|head| head.ref_name != "refs/heads/late"));

        // Nor does it repair what looks damaged, or clear away what looks left behind.
        let shard = t.root.shard_path(id);
        let mut making = shard.clone().into_os_string();
        making.push(".creating-0-3");
        std::fs::write(&making, "").unwrap();
        db::remove_unlisted_shards(&t.root, &lease).unwrap_err();
        assert!(std::path::Path::new(&making).exists());
        db::remove_index_files(&shard).unwrap();
        std::fs::write(&shard, "no database").unwrap();
        db::remove_damaged(&t.root, &lease).1.unwrap_err();
        assert!(shard.exists());
    }

    /// A sync of one repository meets damaged shards of others, one of which cannot be
    /// deleted: those that can are built again, and the report says what stopped the
    /// catalog.
    #[test]
    fn a_damaged_shard_that_cannot_be_deleted_does_not_cost_the_others_theirs() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        repo.commit("Add a");
        let head = repo.head();
        let ids = ["x/a", "x/b", "x/c", "x/d"];
        let t = TestRoot::new(tmp.path().join("root"), &ids.map(|id| (id, &repo)));
        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        for id in ["x/a", "x/c"] {
            // The page of its `head` table is garbled, which shows when that is read.
            let path = t.root.shard_path(id);
            let conn = Connection::open(&path).unwrap();
            let number = |sql: &str| conn.query_row(sql, [], |r| r.get::<_, u32>(0)).unwrap();
            number("PRAGMA wal_checkpoint(TRUNCATE)");
            let page = number("SELECT rootpage FROM sqlite_master WHERE name = 'head'") as usize;
            let size = number("PRAGMA page_size") as usize;
            drop(conn);
            let mut bytes = std::fs::read(&path).unwrap();
            bytes[(page - 1) * size..page * size].fill(0xff);
            std::fs::write(&path, bytes).unwrap();
        }
        let stuck = t.root.shard_path("x/b");
        db::remove_index_files(&stuck).unwrap();
        std::fs::create_dir(&stuck).unwrap();
        // The remote is away too: what was fetched before is indexed, and that said.
        std::fs::rename(repo.path(), tmp.path().join("gone")).unwrap();
        let options = SyncOptions {
            repo: Some("x/a".into()),
            ..Default::default()
        };
        let report = sync_all(&t.root, &lease, &options).unwrap();
        assert!(report.catalog_error.is_some());
        assert!(report.repos[0].error.is_some(), "{:?}", report.repos);
        for id in ["x/a", "x/c", "x/d"] {
            let view = RepoView::open(&t.root, id).unwrap();
            assert_eq!(view.default_head().commit, head, "{id}");
        }
    }

    /// A repair deletes what is damaged, and no file it could not look at.
    #[cfg(unix)]
    #[test]
    fn a_repair_leaves_a_shard_that_cannot_be_read_now() {
        use std::os::unix::fs::PermissionsExt;
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        repo.commit("Add a");
        let repos = [("x/a", &repo), ("x/b", &repo), ("x/c", &repo)];
        let t = TestRoot::new(tmp.path().join("root"), &repos);
        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let [a, b, c] = ["x/a", "x/b", "x/c"].map(|id| t.root.shard_path(id));
        for damaged in [&a, &c] {
            db::remove_index_files(damaged).unwrap();
            std::fs::write(damaged, "no database").unwrap();
        }
        let mode = |mode| std::fs::set_permissions(&b, std::fs::Permissions::from_mode(mode));
        mode(0o000).unwrap();
        // Run by a user no mode stops (root), the file is read, and found to be whole.
        let can_read = std::fs::read(&b).is_ok();
        let (removed, done) = db::remove_damaged(&t.root, &lease);
        mode(0o600).unwrap();
        assert_eq!(removed.shards, ["x/a", "x/c"]);
        assert_eq!(done.is_ok(), can_read);
        let kept = Shard::open_ro(&t.root, "x/b").unwrap();
        assert_eq!(db::heads(&kept.conn).unwrap().len(), 1);
    }

    /// Where there was no ref yet, opening the shard loses none, whether the file is whole,
    /// damaged or of other settings: the sync that would bring the first ref can be given
    /// up at every step.
    #[test]
    fn a_first_ref_is_given_up_like_any_other() {
        for before in ["whole", "damaged", "other settings"] {
            let (_tmp, repo, t) = fixture();
            let mut root = t.root.clone();
            root.config.repos[0].refs = vec!["release".into()];
            let mut other = root.clone();
            other.config.max_text_bytes += 1;
            let entry = &root.config.repos[0];
            let path = root.shard_path(&entry.id);
            let lease = t.lease();
            sync_repo(&root, &lease, entry, true).unwrap();
            let format = Shard::open_ro(&root, &entry.id)
                .unwrap()
                .object_format()
                .unwrap();
            repo.git(&["branch", "release"]);
            for nth in 1.. {
                match before {
                    "damaged" => {
                        db::remove_index_files(&path).unwrap();
                        std::fs::write(&path, "no database").unwrap();
                    }
                    "other settings" => {
                        Shard::open_rw(&other, &entry.id, format).unwrap();
                    }
                    _ => {}
                }
                let (done, reached) = std::thread::scope(|scope| {
                    let pass = scope.spawn(|| {
                        crate::git::give_up_at(nth);
                        let done = sync_repo(&root, &lease, entry, true);
                        (done, crate::git::was_given_up())
                    });
                    pass.join().unwrap()
                });
                let shard = Shard::open_ro(&root, &entry.id);
                let refs = shard.map_or(0, |shard| db::heads(&shard.conn).unwrap().len());
                assert_eq!(
                    (done.is_ok(), refs),
                    (!reached, usize::from(!reached)),
                    "{before}, step {nth}"
                );
                if !reached {
                    break;
                }
            }
        }
    }

    /// Work that is given up, at whichever of its steps, leaves the index as it was: before
    /// any git starts, before the shard is opened, and before the commit.
    #[test]
    fn a_sync_that_is_given_up_at_any_step_changes_nothing() {
        let (_tmp, mut repo, t) = fixture();
        let entry = &t.root.config.repos[0];
        let lease = t.lease();
        sync_repo(&t.root, &lease, entry, true).unwrap();
        let before = RepoView::open(&t.root, &entry.id).unwrap().heads;
        repo.write("src/later.rs", "fn later() {}\n");
        repo.commit("Later");
        let mut steps = 0;
        loop {
            let nth = steps + 1;
            // A thread of its own: what was given up stays given up.
            let done = std::thread::scope(|scope| {
                let pass = scope.spawn(|| {
                    crate::git::give_up_at(nth);
                    let done = sync_repo(&t.root, &lease, entry, true);
                    assert_eq!(done.is_err(), crate::git::was_given_up(), "{done:?}");
                    done
                });
                pass.join().unwrap()
            });
            let heads = RepoView::open(&t.root, &entry.id).unwrap().heads;
            if done.is_ok() {
                assert_eq!(heads[0].commit, repo.head());
                break;
            }
            assert_eq!(heads, before, "step {nth}");
            steps = nth;
        }
        assert!(
            steps >= 4,
            "a fetch, a look, the shard, the commit: {steps}"
        );

        // Under other settings the shard is replaced when it is opened. From there on the
        // sync is not given up, so the repository is never without an index.
        let mut seen_through = false;
        for nth in 1.. {
            let mut other = t.root.clone();
            other.config.max_text_bytes += u64::from(nth);
            let (done, reached) = std::thread::scope(|scope| {
                let pass = scope.spawn(|| {
                    crate::git::give_up_at(nth);
                    let done = sync_repo(&other, &lease, entry, true);
                    (done, crate::git::was_given_up())
                });
                pass.join().unwrap()
            });
            let heads = RepoView::open(&t.root, &entry.id).unwrap().heads;
            assert_eq!(heads[0].commit, repo.head(), "step {nth}");
            seen_through |= done.is_ok() && reached;
            if !reached {
                break;
            }
        }
        assert!(seen_through, "no step after the shard was opened");
    }

    /// Whenever a pass finds the lease lost, it stops, and what it was about to write or
    /// delete is as it was. Each pass is run once for each of its checks. On Unix, where a
    /// lease can tell that its lock file was replaced.
    #[cfg(unix)]
    #[test]
    fn a_pass_that_loses_its_lease_at_any_check_changes_nothing() {
        let (_tmp, mut repo, t) = fixture();
        let id = "example.test/acme/payments";
        sync_all(&t.root, &t.lease(), &SyncOptions::default()).unwrap();
        repo.write("src/later.rs", "fn later() {}\n");
        repo.commit("Later");
        let entry = t.root.config.repo(id).unwrap();
        let mut gone = t.root.clone();
        gone.config.repos[0].url = "/no/such/repository".into();
        let mut none = t.root.clone();
        none.config.repos.clear();

        let rows = |conn: &Connection, table: &str| -> Vec<Vec<rusqlite::types::Value>> {
            let mut stmt = conn.prepare(&format!("SELECT * FROM {table}")).unwrap();
            let columns = stmt.column_count();
            stmt.query_map([], |r| (0..columns).map(|i| r.get(i)).collect())
                .unwrap()
                .collect::<rusqlite::Result<_>>()
                .unwrap()
        };
        let index = || {
            let catalog = Catalog::open_ro(&t.root).unwrap().conn;
            let shard = Shard::open_ro(&t.root, id).unwrap().conn;
            let catalog = ["repo_ref", "meta", "note"].map(|table| rows(&catalog, table));
            (catalog, rows(&shard, "head"))
        };
        let mirrored = || {
            let mirror = Mirror::open(&t.root.mirror_path(id)).unwrap();
            mirror.resolve_ref("HEAD").unwrap().commit
        };
        type Pass<'a> = &'a dyn Fn(&Lease) -> Result<()>;
        let passes: [(&str, u32, Pass); 6] = [
            ("poll", 2, &|lease| poll_remotes(&t.root, lease).map(|_| ())),
            ("failed poll", 2, &|lease| {
                poll_remotes(&gone, lease).map(|_| ())
            }),
            ("sync", 4, &|lease| {
                sync_repo(&t.root, lease, entry, true).map(|_| ())
            }),
            ("catalog", 4, &|lease| {
                sync_catalog(&t.root, lease, &[]).map(|_| ())
            }),
            ("vault", 2, &|lease| sync_vault(&t.root, lease).map(|_| ())),
            // Last: it deletes the shard and its two directories.
            ("removal", 5, &|lease| {
                sync_catalog(&none, lease, &[]).map(|_| ())
            }),
        ];
        for (name, checks, pass) in passes {
            for nth in 1..=checks {
                if name == "removal" {
                    // What the last round deleted is there again.
                    sync_all(&t.root, &t.lease(), &SyncOptions::default()).unwrap();
                }
                // Every round has something new to say of the vault too.
                t.write_note(&format!("{name}-{nth}.md"), "# New\n\n- [fact] One line\n");
                let (before, mirror) = (index(), mirrored());
                let lease = t.lease();
                crate::store::testkit::lose_lease_at(nth);
                let result = pass(&lease);
                assert!(crate::store::testkit::lease_was_lost(), "{name} {nth}");
                let e = result.expect_err(name).to_string();
                assert!(e.contains("the lease with it"), "{name} {nth}: {e}");
                if ["catalog", "removal"].contains(&name) && nth > 2 {
                    // The catalog was committed while the lease was held. What is left
                    // is deleting the shard, its directory and the one above, in turn.
                    let shard = t.root.shard_path(id);
                    let kept = |path: &std::path::Path, check| {
                        assert_eq!(path.exists(), name == "catalog" || nth <= check);
                    };
                    kept(&shard, 3);
                    kept(shard.parent().unwrap(), 4);
                    kept(shard.parent().unwrap().parent().unwrap(), 5);
                    continue;
                }
                assert_eq!(index(), before, "{name} {nth}");
                if name != "sync" || nth <= 2 {
                    assert_eq!(mirrored(), mirror, "{name} {nth}");
                }
            }
            if name == "removal" {
                sync_all(&t.root, &t.lease(), &SyncOptions::default()).unwrap();
            }
            t.write_note(&format!("{name}-last.md"), "# New\n\n- [fact] One line\n");
            let before = index();
            let lease = t.lease();
            crate::store::testkit::lose_lease_at(checks + 1);
            pass(&lease).expect(name);
            if name != "removal" {
                assert_ne!(index(), before, "{name} does something here");
            }
            assert!(
                !crate::store::testkit::lease_was_lost(),
                "{name}: more checks"
            );
        }
    }

    /// GC-5: a pushed tree that names a file twice is indexed with the path once, and
    /// the rest of the repository is indexed as usual.
    #[test]
    fn a_tree_with_a_duplicate_name_does_not_stop_the_index() {
        let (_tmp, repo, t) = fixture();
        let hex = |s: String| s.trim().to_string();
        let blob = hex(repo.git_stdin(&["hash-object", "-w", "--stdin"], b"hello\n"));
        let mut raw = Vec::new();
        for _ in 0..2 {
            raw.extend_from_slice(b"100644 x.txt\0");
            raw.extend_from_slice(Oid::from_hex(&blob).unwrap().as_bytes());
        }
        let tree = hex(repo.git_stdin(
            &["hash-object", "-t", "tree", "-w", "--literally", "--stdin"],
            &raw,
        ));
        let head = repo.head().to_hex();
        let commit = hex(repo.git(&["commit-tree", &tree, "-p", &head, "-m", "dup"]));
        repo.git(&["update-ref", "refs/heads/main", &commit]);

        let lease = t.lease();
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(report.ok(), "{report:?}");
        assert_eq!(report.repos[0].refs[0].files, 1);
        let shard = Shard::open_ro(&t.root, "example.test/acme/payments").unwrap();
        assert_eq!(
            tree_paths(&shard.conn, "refs/heads/main"),
            [("x.txt".to_string(), 33188)]
        );
        assert_eq!(
            db::meta_count(&shard.conn, db::META_SKIPPED_PATHS).unwrap(),
            1
        );
    }

    /// GC-1: a pushed "git bomb" (ten million paths in a few hundred bytes) fails the
    /// sync of its repository at once, with the reason, and the index keeps serving the
    /// head it had.
    #[test]
    fn a_git_bomb_is_refused_and_the_old_head_kept() {
        let (_tmp, repo, t) = fixture();
        let lease = t.lease();
        assert!(
            sync_all(&t.root, &lease, &SyncOptions::default())
                .unwrap()
                .ok()
        );
        let old = repo.head();

        let bomb = crate::git::write_git_bomb(&repo, 10, 7, 2);
        let commit = repo.git(&[
            "commit-tree",
            &bomb.to_hex(),
            "-p",
            &old.to_hex(),
            "-m",
            "bomb",
        ]);
        repo.git(&["update-ref", "refs/heads/main", commit.trim()]);

        let started = std::time::Instant::now();
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        // The budget is shown by the report below ("expands to more than"); the time is
        // only a backstop against expanding the ten million paths first, which takes
        // minutes. Generous: the sync also runs `git fetch`, and a loaded machine must
        // not fail it (audit P1, T-2).
        assert!(
            started.elapsed() < std::time::Duration::from_secs(60),
            "{:?}",
            started.elapsed()
        );
        let error = report.repos[0].error.as_deref().unwrap_or_default();
        assert!(error.contains("expands to more than"), "{report:?}");
        let shard = Shard::open_ro(&t.root, "example.test/acme/payments").unwrap();
        assert_eq!(db::heads(&shard.conn).unwrap()[0].commit, old);
    }

    /// GC-1 residual: a "git bomb" in a past commit, and one as the tree of
    /// `refs/notes/ai`, no longer fail the repository's sync. The commits whose change
    /// expands past the budget are kept without it and counted, the notes are not read,
    /// and the rest of the history is indexed; a forced push that drops them clears
    /// the count.
    #[test]
    fn a_git_bomb_in_history_or_notes_is_skipped_and_counted() {
        let (_tmp, repo, t) = fixture();
        let lease = t.lease();
        let base = repo.head();
        let base_tree = repo.git(&["rev-parse", &format!("{}^{{tree}}", base.to_hex())]);
        let bomb = crate::git::write_git_bomb(&repo, 10, 7, 2);
        let commit_tree = |tree: &str, parent: Option<&str>, message: &str| -> String {
            let mut args = vec!["commit-tree", tree, "-m", message];
            if let Some(parent) = parent {
                args.extend(["-p", parent]);
            }
            repo.git(&args).trim().to_string()
        };
        let bombed = commit_tree(&bomb.to_hex(), Some(&base.to_hex()), "bomb");
        let cleaned = commit_tree(base_tree.trim(), Some(&bombed), "clean up");
        let blob = repo.git_stdin(&["hash-object", "-w", "--stdin"], b"later\n");
        let listing = format!(
            "{}100644 blob {}\tlater.txt\n",
            repo.git(&["ls-tree", base_tree.trim()]),
            blob.trim()
        );
        let later_tree = repo.git_stdin(&["mktree"], listing.as_bytes());
        let later = commit_tree(later_tree.trim(), Some(&cleaned), "later");
        repo.git(&["update-ref", "refs/heads/main", &later]);
        let notes = commit_tree(&bomb.to_hex(), None, "notes");
        repo.git(&["update-ref", "refs/notes/ai", &notes]);

        let started = std::time::Instant::now();
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        // The budget is shown by the report below ("expands to more than"); the time is
        // only a backstop against expanding the ten million paths first, which takes
        // minutes. Generous: the sync also runs `git fetch`, and a loaded machine must
        // not fail it (audit P1, T-2).
        assert!(
            started.elapsed() < std::time::Duration::from_secs(60),
            "{:?}",
            started.elapsed()
        );
        assert!(report.ok(), "{report:?}");
        let shard = Shard::open_ro(&t.root, "example.test/acme/payments").unwrap();
        assert_eq!(db::heads(&shard.conn).unwrap()[0].commit.to_hex(), later);
        let commits: i64 = shard
            .conn
            .query_row("SELECT count(*) FROM commits", [], |r| r.get(0))
            .unwrap();
        assert_eq!(commits, 4);
        let later_changes: Vec<String> = shard
            .conn
            .prepare(
                "SELECT ch.path FROM change ch JOIN commits c ON c.id = ch.commit_id
                 WHERE c.subject = 'later'",
            )
            .unwrap()
            .query_map([], |r| r.get(0))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        assert_eq!(later_changes, ["later.txt"]);
        let mut expected = [bombed.clone(), cleaned.clone()];
        expected.sort();
        assert_eq!(
            db::meta_get(&shard.conn, history::META_SKIPPED_COMMITS)
                .unwrap()
                .unwrap(),
            expected.join("\n")
        );
        assert_eq!(
            db::meta_get(&shard.conn, history::META_NOTES_SKIPPED).unwrap(),
            Some(notes.clone())
        );
        assert_eq!(history::skipped_commits(&shard.conn).unwrap(), 3);
        drop(shard);

        // Forced back past the bomb, with the notes ref gone: nothing is skipped.
        repo.git(&["update-ref", "refs/heads/main", &base.to_hex()]);
        repo.git(&["update-ref", "-d", "refs/notes/ai"]);
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(report.ok(), "{report:?}");
        let shard = Shard::open_ro(&t.root, "example.test/acme/payments").unwrap();
        assert_eq!(history::skipped_commits(&shard.conn).unwrap(), 0);
        assert_eq!(
            db::meta_get(&shard.conn, history::META_SKIPPED_COMMITS).unwrap(),
            None
        );
    }

    #[test]
    fn the_parser_sets_name_every_rule_set() {
        assert!(shard_parser_set().starts_with("syntax="));
        assert!(catalog_parser_set().contains(";vault="));
    }

    #[test]
    fn first_sync_builds_mirror_shard_and_catalog() {
        let (_tmp, repo, t) = fixture();
        let lease = t.lease();
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(report.ok(), "{report:?}");
        let r = &report.repos[0];
        assert_eq!(r.repo_id, "example.test/acme/payments");
        assert!(r.cloned && r.fetched);
        assert_eq!(r.refs.len(), 1);
        assert_eq!(r.refs[0].ref_name, "refs/heads/main");
        assert_eq!(r.refs[0].old_head, None);
        assert_eq!(r.refs[0].new_head, repo.head());
        assert!(r.refs[0].moved());
        assert_eq!(r.refs[0].files, 3);
        assert_eq!(r.new_blobs, 3);
        assert_eq!(r.skipped_binary, 1);
        assert!(r.missing_refs.is_empty());

        assert!(t.root.mirror_path(&r.repo_id).join("HEAD").exists());
        let shard = Shard::open_ro(&t.root, &r.repo_id).unwrap();
        let heads = db::heads(&shard.conn).unwrap();
        assert_eq!(heads.len(), 1);
        assert_eq!(heads[0].ref_name, "refs/heads/main");
        assert_eq!(heads[0].commit, repo.head());
        assert!(heads[0].indexed_at > 0);
        assert_eq!(
            tree_paths(&shard.conn, "refs/heads/main"),
            [
                ("README.md".to_string(), 33188),
                ("logo.png".to_string(), 33188),
                ("src/price.rs".to_string(), 33188),
            ]
        );
        assert_eq!(count(&shard.conn, "SELECT count(*) FROM blob"), 3);
        assert_eq!(
            db::meta_get(&shard.conn, db::META_TRACKED_REFS)
                .unwrap()
                .as_deref(),
            Some("refs/heads/main")
        );
        assert_eq!(
            db::meta_count(&shard.conn, db::META_SKIPPED_BINARY).unwrap(),
            1
        );
        assert_eq!(
            db::meta_count(&shard.conn, db::META_SKIPPED_PATHS).unwrap(),
            0
        );

        let catalog = Catalog::open_ro(&t.root).unwrap();
        let (name, url): (String, String) = catalog
            .conn
            .query_row("SELECT name, url FROM repo", [], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })
            .unwrap();
        assert_eq!(name, "example.test/acme/payments");
        assert_eq!(url, repo.url());
        let (ref_name, indexed, remote, behind): (String, Oid, Oid, Option<i64>) = catalog
            .conn
            .query_row(
                "SELECT ref_name, indexed_head, remote_head, behind_since FROM repo_ref",
                [],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .unwrap();
        assert_eq!(ref_name, "refs/heads/main");
        assert_eq!(indexed, repo.head());
        assert_eq!(remote, repo.head());
        assert_eq!(behind, None);

        let view = RepoView::open(&t.root, &r.repo_id).unwrap();
        assert_eq!(view.default_head().commit, repo.head());
        assert_eq!(view.head(Some("main")).unwrap().ref_name, "refs/heads/main");
        assert!(matches!(
            view.head(Some("release")),
            Err(Error::NotFound(_))
        ));
        assert!(matches!(
            RepoView::open(&t.root, "example.test/acme/absent"),
            Err(Error::NotFound(_))
        ));
    }

    #[test]
    fn a_push_updates_only_what_changed() {
        let (_tmp, mut repo, t) = fixture();
        let lease = t.lease();
        let id = "example.test/acme/payments";
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let first = repo.head();
        let ids_before: Vec<(String, i64)> = {
            let shard = Shard::open_ro(&t.root, id).unwrap();
            let mut stmt = shard
                .conn
                .prepare("SELECT path, id FROM tree ORDER BY path")
                .unwrap();
            stmt.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
                .unwrap()
                .collect::<rusqlite::Result<_>>()
                .unwrap()
        };

        // Nothing new: nothing is listed, nothing is written but the bookkeeping.
        let idle = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(!idle.repos[0].refs[0].moved());
        assert_eq!(idle.repos[0].new_blobs, 0);
        assert!(!idle.repos[0].cloned);

        repo.write("src/price.rs", "fn price() -> u32 { 2 }\n");
        repo.write("src/quote.rs", "struct Quote;\n");
        repo.remove("README.md");
        repo.commit("Raise the price");

        // Without fetching, the mirror and the index stay where they were.
        let offline = SyncOptions {
            fetch: false,
            repo: None,
        };
        let stale = sync_all(&t.root, &lease, &offline).unwrap();
        assert!(!stale.repos[0].fetched);
        assert_eq!(stale.repos[0].refs[0].new_head, first);

        let behind = poll_remotes(&t.root, &lease).unwrap();
        assert_eq!(behind, [id]);
        {
            let catalog = Catalog::open_ro(&t.root).unwrap();
            let (remote, since): (Oid, Option<i64>) = catalog
                .conn
                .query_row("SELECT remote_head, behind_since FROM repo_ref", [], |r| {
                    Ok((r.get(0)?, r.get(1)?))
                })
                .unwrap();
            assert_eq!(remote, repo.head());
            assert!(since.is_some());
        }

        let pushed = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let r = &pushed.repos[0];
        assert_eq!(r.refs[0].old_head, Some(first));
        assert_eq!(r.refs[0].new_head, repo.head());
        assert_eq!(r.new_blobs, 2, "only the two new contents were read");
        assert_eq!(
            r.removed_blobs, 2,
            "the readme and the old price function are in no tree any more"
        );
        let shard = Shard::open_ro(&t.root, id).unwrap();
        assert_eq!(
            tree_paths(&shard.conn, "refs/heads/main")
                .into_iter()
                .map(|(p, _)| p)
                .collect::<Vec<_>>(),
            ["logo.png", "src/price.rs", "src/quote.rs"]
        );
        let ids_after: HashMap<String, i64> = {
            let mut stmt = shard.conn.prepare("SELECT path, id FROM tree").unwrap();
            stmt.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
                .unwrap()
                .collect::<rusqlite::Result<_>>()
                .unwrap()
        };
        for (path, id_before) in &ids_before {
            if path != "README.md" {
                assert_eq!(ids_after[path], *id_before, "{path} kept its tree row");
            }
        }
        assert_eq!(
            count(&shard.conn, "SELECT count(*) FROM blob"),
            3,
            "one blob row per content in the tree"
        );
        assert_eq!(db::heads(&shard.conn).unwrap()[0].commit, repo.head());
        assert!(poll_remotes(&t.root, &lease).unwrap().is_empty());
        let catalog = Catalog::open_ro(&t.root).unwrap();
        assert_eq!(
            count(
                &catalog.conn,
                "SELECT count(*) FROM repo_ref WHERE behind_since IS NULL"
            ),
            1
        );
    }

    #[test]
    fn several_refs_and_dropped_refs() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        repo.commit("one");
        repo.branch("release");
        repo.write("b.txt", "b\n");
        let main_head = repo.commit("two");
        let release_head = repo.rev("release");
        let id = "example.test/x/y";
        let config = |refs: &str| {
            format!(
                "schema = 2\norganisation = \"alex\"\n[[repo]]\nurl = {:?}\nid = {id:?}\nrefs = {refs}\n",
                repo.url()
            )
        };
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            &config("[\"HEAD\", \"release\", \"main\", \"absent\"]"),
        );
        let lease = t.lease();
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let r = &report.repos[0];
        assert!(r.error.is_none(), "{r:?}");
        let names: Vec<&str> = r.refs.iter().map(|x| x.ref_name.as_str()).collect();
        assert_eq!(
            names,
            ["refs/heads/main", "refs/heads/release"],
            "HEAD and main are one ref"
        );
        assert_eq!(r.missing_refs, ["absent"]);
        assert_eq!(
            r.new_blobs, 2,
            "a content shared by two refs is indexed once"
        );
        {
            let shard = Shard::open_ro(&t.root, id).unwrap();
            let heads = db::heads(&shard.conn).unwrap();
            assert_eq!(heads[0].commit, main_head);
            assert_eq!(heads[1].commit, release_head);
            assert_eq!(tree_paths(&shard.conn, "refs/heads/main").len(), 2);
            assert_eq!(tree_paths(&shard.conn, "refs/heads/release").len(), 1);
        }

        // The config stops tracking main: its rows go, and release becomes the default.
        std::fs::write(t.root.config_path(), config("[\"release\"]")).unwrap();
        let root = Root::open(t.root.dir()).unwrap();
        sync_all(&root, &lease, &SyncOptions::default()).unwrap();
        let shard = Shard::open_ro(&root, id).unwrap();
        let heads = db::heads(&shard.conn).unwrap();
        assert_eq!(heads.len(), 1);
        assert_eq!(heads[0].ref_name, "refs/heads/release");
        assert_eq!(count(&shard.conn, "SELECT count(*) FROM tree"), 1);
        let catalog = Catalog::open_ro(&root).unwrap();
        assert_eq!(count(&catalog.conn, "SELECT count(*) FROM repo_ref"), 1);
    }

    #[test]
    fn one_failing_repository_does_not_stop_the_others() {
        let tmp = tempfile::tempdir().unwrap();
        let mut good = TestRepo::init(tmp.path().join("good"));
        good.write("a.txt", "a\n");
        good.commit("one");
        let missing = tmp.path().join("no-such-repo");
        let config = format!(
            "schema = 2\norganisation = \"alex\"\n\
             [[repo]]\nurl = {:?}\nid = \"example.test/x/missing\"\n\
             [[repo]]\nurl = {:?}\nid = \"example.test/x/good\"\n",
            missing.to_str().unwrap(),
            good.url()
        );
        let t = TestRoot::with_config(tmp.path().join("root"), &config);
        let lease = t.lease();
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(!report.ok());
        assert!(report.repos[0].error.as_deref().unwrap().contains("git"));
        assert!(report.repos[1].error.is_none());
        let catalog = Catalog::open_ro(&t.root).unwrap();
        assert_eq!(
            count(&catalog.conn, "SELECT count(*) FROM repo"),
            2,
            "both are listed"
        );
        assert_eq!(count(&catalog.conn, "SELECT count(*) FROM repo_ref"), 1);

        let only = SyncOptions {
            fetch: true,
            repo: Some("example.test/x/good".into()),
        };
        assert_eq!(sync_all(&t.root, &lease, &only).unwrap().repos.len(), 1);
        let unknown = SyncOptions {
            fetch: true,
            repo: Some("example.test/x/nope".into()),
        };
        assert!(matches!(
            sync_all(&t.root, &lease, &unknown),
            Err(Error::NotFound(_))
        ));
        let offline = SyncOptions {
            fetch: false,
            repo: Some("example.test/x/missing".into()),
        };
        let report = sync_all(&t.root, &lease, &offline).unwrap();
        assert!(
            report.repos[0]
                .error
                .as_deref()
                .unwrap()
                .contains("no mirror")
        );
    }

    #[test]
    fn a_content_leaves_the_shard_with_its_last_tree() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("shared.txt", "on both branches\n");
        repo.write("logo.png", b"\x89PNG\x00\x00binary");
        repo.write("latin1.txt", b"caf\xe9\n");
        repo.write("big.txt", "x".repeat(200));
        repo.commit("one");
        repo.branch("release");
        let id = "example.test/x/y";
        let config = format!(
            "schema = 2\norganisation = \"alex\"\n[index]\nmax_text_bytes = 100\n\
             [[repo]]\nurl = {:?}\nid = {id:?}\nrefs = [\"HEAD\", \"release\"]\n",
            repo.url()
        );
        let t = TestRoot::with_config(tmp.path().join("root"), &config);
        let lease = t.lease();
        let skips = |root: &Root| -> (u64, u64, u64, i64) {
            let shard = Shard::open_ro(root, id).unwrap();
            (
                db::meta_count(&shard.conn, db::META_SKIPPED_BINARY).unwrap(),
                db::meta_count(&shard.conn, db::META_SKIPPED_OVERSIZE).unwrap(),
                db::meta_count(&shard.conn, db::META_SKIPPED_NOT_UTF8).unwrap(),
                count(&shard.conn, "SELECT count(*) FROM blob"),
            )
        };

        let first = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert_eq!(first.repos[0].new_blobs, 4);
        assert_eq!(first.repos[0].removed_blobs, 0);
        assert_eq!(skips(&t.root), (1, 1, 1, 4));
        {
            // The oversize content has its row, with its size, without having been read.
            let shard = Shard::open_ro(&t.root, id).unwrap();
            let (bytes, lines, text): (i64, i64, i64) = shard
                .conn
                .query_row(
                    "SELECT b.bytes, b.lines, b.text FROM blob b JOIN tree t ON t.blob_id = b.id
                     WHERE t.path = 'big.txt' LIMIT 1",
                    [],
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
                )
                .unwrap();
            assert_eq!((bytes, lines, text), (200, 0, 0));
        }

        // main drops everything but one file; release still holds all four contents.
        for path in ["logo.png", "latin1.txt", "big.txt"] {
            repo.remove(path);
        }
        repo.commit("two");
        let second = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert_eq!(second.repos[0].removed_blobs, 0, "release still has them");
        assert_eq!(skips(&t.root), (1, 1, 1, 4));

        // release follows: now no tree holds them, and the counts follow.
        repo.git(&["branch", "--force", "release", "main"]);
        let third = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert_eq!(third.repos[0].removed_blobs, 3);
        assert_eq!(skips(&t.root), (0, 0, 0, 1));

        // A content that comes back is indexed again like a new one.
        repo.write("logo.png", b"\x89PNG\x00\x00binary");
        repo.commit("three");
        let fourth = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert_eq!(fourth.repos[0].new_blobs, 1);
        assert_eq!(skips(&t.root), (1, 0, 0, 2));

        // Dropping a tracked ref from the config releases what only it held.
        repo.checkout("release");
        repo.write("only-release.txt", "release\n");
        repo.commit("on release");
        repo.checkout("main");
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert_eq!(skips(&t.root).3, 3);
        std::fs::write(
            t.root.config_path(),
            config.replace("[\"HEAD\", \"release\"]", "[\"HEAD\"]"),
        )
        .unwrap();
        let root = Root::open(t.root.dir()).unwrap();
        let fifth = sync_all(&root, &lease, &SyncOptions::default()).unwrap();
        assert_eq!(fifth.repos[0].removed_blobs, 1);
        assert_eq!(skips(&root), (1, 0, 0, 2));
    }

    /// `git ls-remote <url> HEAD` also lists `refs/remotes/origin/HEAD` when the remote
    /// is itself a clone, and `main` also matches a tag of that name. Only the tracked
    /// refs themselves may decide whether a repository is behind.
    #[test]
    fn polling_looks_at_the_tracked_refs_and_nothing_else() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "1\n");
        let c1 = repo.commit("one");
        repo.git(&["update-ref", "refs/remotes/origin/main", &c1.to_hex()]);
        repo.git(&[
            "symbolic-ref",
            "refs/remotes/origin/HEAD",
            "refs/remotes/origin/main",
        ]);
        repo.git(&["update-ref", "refs/remotes/origin/release", &c1.to_hex()]);
        repo.write("a.txt", "2\n");
        repo.commit("two");
        let id = "example.test/x/y";
        let config = format!(
            "schema = 2\norganisation = \"alex\"\n\
             [[repo]]\nurl = {:?}\nid = {id:?}\nrefs = [\"HEAD\", \"refs/heads/release\"]\n",
            repo.url()
        );
        let t = TestRoot::with_config(tmp.path().join("root"), &config);
        let lease = t.lease();
        let synced = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert_eq!(synced.repos[0].missing_refs, ["refs/heads/release"]);
        assert!(
            poll_remotes(&t.root, &lease).unwrap().is_empty(),
            "remote-tracking refs with similar names do not count"
        );

        // The tracked branch that was missing appears on the remote.
        repo.branch("release");
        assert_eq!(poll_remotes(&t.root, &lease).unwrap(), [id]);
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(poll_remotes(&t.root, &lease).unwrap().is_empty());

        // A push to the default branch.
        repo.write("a.txt", "3\n");
        let c3 = repo.commit("three");
        assert_eq!(poll_remotes(&t.root, &lease).unwrap(), [id]);
        {
            let catalog = Catalog::open_ro(&t.root).unwrap();
            let behind: Vec<(String, Oid)> = {
                let mut stmt = catalog
                    .conn
                    .prepare(
                        "SELECT ref_name, remote_head FROM repo_ref
                         WHERE behind_since IS NOT NULL ORDER BY ref_name",
                    )
                    .unwrap();
                stmt.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
                    .unwrap()
                    .collect::<rusqlite::Result<_>>()
                    .unwrap()
            };
            assert_eq!(behind, [("refs/heads/main".to_string(), c3)]);
        }
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(poll_remotes(&t.root, &lease).unwrap().is_empty());

        // The remote deletes a tracked branch: one more sync, then quiet again.
        repo.git(&["branch", "-D", "release"]);
        assert_eq!(poll_remotes(&t.root, &lease).unwrap(), [id]);
        let pruned = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert_eq!(pruned.repos[0].refs.len(), 1);
        assert!(poll_remotes(&t.root, &lease).unwrap().is_empty());
    }

    /// C-6: a shard deleted while the server runs makes its repository behind, though
    /// the remote did not move, and the sync that follows builds it again.
    #[test]
    fn a_deleted_shard_is_behind_and_built_again() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.rs", "fn a() {}\n");
        let head = repo.commit("one");
        let id = "example.test/x/y";
        let t = TestRoot::new(tmp.path().join("root"), &[(id, &repo)]);
        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(poll_remotes(&t.root, &lease).unwrap().is_empty());

        db::remove_shard(&t.root, id).unwrap();
        assert_eq!(poll_remotes(&t.root, &lease).unwrap(), [id]);
        let synced = sync_repo(&t.root, &lease, t.root.config.repo(id).unwrap(), true).unwrap();
        assert!(synced.error.is_none());
        let shard = Shard::open_ro(&t.root, id).unwrap();
        assert_eq!(db::heads(&shard.conn).unwrap()[0].commit, head);
        assert!(poll_remotes(&t.root, &lease).unwrap().is_empty());
    }

    #[test]
    fn config_names_match_full_ref_names() {
        assert!(names_ref("HEAD", "HEAD"));
        assert!(names_ref("main", "refs/heads/main"));
        assert!(names_ref("v1", "refs/tags/v1"));
        assert!(names_ref("heads/main", "refs/heads/main"));
        assert!(names_ref("refs/heads/main", "refs/heads/main"));
        assert!(!names_ref("HEAD", "refs/remotes/origin/HEAD"));
        assert!(!names_ref("main", "refs/remotes/origin/main"));
        assert!(!names_ref("main", "refs/heads/maintenance"));
    }

    /// KICKOFF rule 8, for the part of the index that exists so far: delete the index,
    /// rebuild, and get the same rows, compared without integer ids or `state` columns.
    #[test]
    fn delete_and_rebuild_gives_the_same_rows() {
        let (_tmp, mut repo, t) = fixture();
        let lease = t.lease();
        let id = "example.test/acme/payments";
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        repo.write("src/price.rs", "fn price() -> u32 { 2 }\n");
        repo.write("src/quote.rs", "struct Quote;\n");
        repo.remove("logo.png");
        repo.commit("Raise the price");
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();

        let snapshot = |root: &Root| -> Vec<String> {
            let shard = Shard::open_ro(root, id).unwrap();
            let mut rows = Vec::new();
            let mut stmt = shard
                .conn
                .prepare(
                    "SELECT h.ref_name, hex(h.commit_oid), t.path, t.mode, hex(b.oid), b.bytes, b.text
                     FROM tree t JOIN head h ON h.ref_id = t.ref_id JOIN blob b ON b.id = t.blob_id
                     ORDER BY 1, 3",
                )
                .unwrap();
            let mut q = stmt.query([]).unwrap();
            while let Some(r) = q.next().unwrap() {
                rows.push(format!(
                    "{}|{}|{}|{}|{}|{}|{}",
                    r.get::<_, String>(0).unwrap(),
                    r.get::<_, String>(1).unwrap(),
                    r.get::<_, String>(2).unwrap(),
                    r.get::<_, i64>(3).unwrap(),
                    r.get::<_, String>(4).unwrap(),
                    r.get::<_, i64>(5).unwrap(),
                    r.get::<_, i64>(6).unwrap(),
                ));
            }
            // Every blob row, not only those a tree row leads to, and every meta row.
            let mut stmt = shard
                .conn
                .prepare("SELECT hex(oid), lang, bytes, lines, text, parse FROM blob ORDER BY oid")
                .unwrap();
            let mut q = stmt.query([]).unwrap();
            while let Some(r) = q.next().unwrap() {
                rows.push(format!(
                    "blob|{}|{:?}|{}|{}|{}|{}",
                    r.get::<_, String>(0).unwrap(),
                    r.get::<_, Option<String>>(1).unwrap(),
                    r.get::<_, i64>(2).unwrap(),
                    r.get::<_, i64>(3).unwrap(),
                    r.get::<_, i64>(4).unwrap(),
                    r.get::<_, String>(5).unwrap(),
                ));
            }
            let mut stmt = shard
                .conn
                .prepare("SELECT key, value FROM meta ORDER BY key")
                .unwrap();
            let mut q = stmt.query([]).unwrap();
            while let Some(r) = q.next().unwrap() {
                rows.push(format!(
                    "meta|{}|{}",
                    r.get::<_, String>(0).unwrap(),
                    r.get::<_, String>(1).unwrap(),
                ));
            }
            let catalog = Catalog::open_ro(root).unwrap();
            let mut stmt = catalog
                .conn
                .prepare(
                    "SELECT r.name, r.url, f.ref_name, hex(f.indexed_head)
                     FROM repo r JOIN repo_ref f ON f.repo_id = r.id ORDER BY 1, 3",
                )
                .unwrap();
            let mut q = stmt.query([]).unwrap();
            while let Some(r) = q.next().unwrap() {
                rows.push(format!(
                    "{}|{}|{}|{}",
                    r.get::<_, String>(0).unwrap(),
                    r.get::<_, String>(1).unwrap(),
                    r.get::<_, String>(2).unwrap(),
                    r.get::<_, String>(3).unwrap(),
                ));
            }
            rows
        };
        let incremental = snapshot(&t.root);
        assert_eq!(
            incremental
                .iter()
                .filter(|r| r.starts_with("blob|"))
                .count(),
            3,
            "the binary logo and the old price function left with their trees"
        );
        assert!(
            incremental.contains(&"meta|skipped_binary|0".to_string()),
            "{incremental:#?}"
        );

        drop(lease);
        std::fs::remove_dir_all(t.root.index_dir()).unwrap();
        let lease = t.lease();
        let offline = SyncOptions {
            fetch: false,
            repo: None,
        };
        let rebuilt = sync_all(&t.root, &lease, &offline).unwrap();
        assert!(rebuilt.ok());
        assert_eq!(snapshot(&t.root), incremental);
    }
}
