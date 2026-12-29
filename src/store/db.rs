//! Opening and creating the two kinds of index file, and the row helpers every module
//! shares.
//!
//! The schema is the two contract SQL files, compiled into the binary and executed as
//! they are. Nothing in this file states a table's shape a second time.

use std::path::{Path, PathBuf};

use rusqlite::{Connection, OpenFlags, OptionalExtension, Transaction, TransactionBehavior};

use crate::error::{Error, Result};
use crate::git::ObjectFormat;
use crate::store::config::SCHEMA_VERSION;
use crate::store::{Lease, Root};
use crate::util::Oid;
use crate::vault::VaultStats;

/// `docs/contract/shard-v1.sql`, as it is.
pub const SHARD_SQL: &str = include_str!("../../docs/contract/shard-v1.sql");

/// `docs/contract/catalog-v1.sql`, as it is.
pub const CATALOG_SQL: &str = include_str!("../../docs/contract/catalog-v1.sql");

/// Shard `meta` keys the contract names.
pub const META_REPO_ID: &str = "repo_id";
pub const META_OBJECT_FORMAT: &str = "object_format";
/// In both files: the rule sets of the binary that wrote the file
/// ([`crate::store::indexer::shard_parser_set`] and `catalog_parser_set`).
pub const META_PARSER_SET: &str = "parser_set";
pub const META_TEXT_INDEX: &str = "text_index";
/// Catalog `meta` key: the schema version, `"1"`.
pub const META_SCHEMA: &str = "schema";
/// Shard `meta` key added by the indexer: the full names of the tracked refs in config
/// order, one per line. The first is the repository's default ref.
pub const META_TRACKED_REFS: &str = "tracked_refs";
/// Shard `meta` keys added by the indexer: how many file contents were not text-indexed,
/// by reason, and how many paths at the first tracked head were skipped as not UTF-8.
pub const META_SKIPPED_BINARY: &str = "skipped_binary";
pub const META_SKIPPED_OVERSIZE: &str = "skipped_oversize";
pub const META_SKIPPED_NOT_UTF8: &str = "skipped_not_utf8";
pub const META_SKIPPED_PATHS: &str = "skipped_paths";
/// Shard `meta` key added by the indexer: the `[index] max_text_bytes` the shard was
/// built with. It decides which contents are in `blob_text`, so a shard built with
/// another value is rebuilt.
pub const META_MAX_TEXT_BYTES: &str = "max_text_bytes";
/// Catalog `meta` keys added by the indexer: the counts of the last vault pass, which is
/// what `status` reports under `vault`. They cannot all be counted from the tables (an
/// unsourced marker is evidence and has no column), so the indexer stores them.
pub const META_VAULT_NOTES: &str = "vault_notes";
pub const META_VAULT_LINES: &str = "vault_lines";
pub const META_VAULT_DEFECTS: &str = "vault_defects";
pub const META_VAULT_DRIFTED: &str = "vault_drifted";
pub const META_VAULT_OVERSIZE: &str = "vault_oversize";
pub const META_VAULT_UNREADABLE: &str = "vault_unreadable";

/// How long a connection waits for a lock held by another process.
const BUSY_TIMEOUT_MS: u64 = 5_000;

/// An open shard: the index of one repository.
pub struct Shard {
    pub conn: Connection,
    pub repo_id: String,
    pub path: PathBuf,
    /// True when opening it for writing deleted an index with refs in it and made this
    /// one, which is empty, in its place.
    pub replaced: bool,
}

/// An open catalog: the index of the root.
pub struct Catalog {
    pub conn: Connection,
    pub path: PathBuf,
}

impl Shard {
    /// Opens the shard of `repo_id` for writing, creating it when it is missing.
    ///
    /// A file left by an interrupted creation, or one whose `meta` rows name another
    /// repository, object format, parser set, text index or `max_text_bytes` than this
    /// binary and this config would write, is deleted and created again: an index is
    /// always safe to rebuild. Only the process that holds the [`crate::store::Lease`]
    /// may call this.
    pub fn open_rw(root: &Root, repo_id: &str, object_format: ObjectFormat) -> Result<Shard> {
        let path = root.shard_path(repo_id);
        let expected = [
            (META_REPO_ID, repo_id.to_string()),
            (META_OBJECT_FORMAT, object_format.as_str().to_string()),
            (META_PARSER_SET, crate::store::indexer::shard_parser_set()),
            (META_TEXT_INDEX, crate::text::TEXT_INDEX.to_string()),
            (META_MAX_TEXT_BYTES, root.config.max_text_bytes.to_string()),
        ];
        let (conn, replaced) = open_or_replace(&path, SHARD_SQL, &expected)?;
        Ok(Shard {
            conn,
            repo_id: repo_id.to_string(),
            path,
            replaced,
        })
    }

    /// Opens the shard of `repo_id` read-only. `not_indexed` when it does not exist yet
    /// or was built by a binary with other parsers.
    pub fn open_ro(root: &Root, repo_id: &str) -> Result<Shard> {
        let path = root.shard_path(repo_id);
        let conn = open_read_only(&path).map_err(|e| match e {
            Error::NotIndexed(_) => {
                Error::not_indexed(format!("repository {repo_id} has not been indexed yet"))
            }
            other => other,
        })?;
        let parser_set = meta_get(&conn, META_PARSER_SET)?;
        let text_index = meta_get(&conn, META_TEXT_INDEX)?;
        if parser_set.as_deref() != Some(crate::store::indexer::shard_parser_set().as_str())
            || text_index.as_deref() != Some(crate::text::TEXT_INDEX)
        {
            return Err(Error::not_indexed(format!(
                "the index of repository {repo_id} was built by another version and is waiting to be rebuilt"
            )));
        }
        Ok(Shard {
            conn,
            repo_id: repo_id.to_string(),
            path,
            replaced: false,
        })
    }

    /// The repository's object format, from `meta`.
    pub fn object_format(&self) -> Result<ObjectFormat> {
        let value = meta_get(&self.conn, META_OBJECT_FORMAT)?.unwrap_or_default();
        ObjectFormat::parse(&value)
            .ok_or_else(|| Error::internal(format!("shard meta object_format is {value:?}")))
    }
}

impl Catalog {
    /// Opens the catalog for writing, creating it when it is missing or unfinished. Only
    /// the process that holds the [`crate::store::Lease`] may call this.
    pub fn open_rw(root: &Root) -> Result<Catalog> {
        let path = root.catalog_path();
        let expected = [
            (META_SCHEMA, SCHEMA_VERSION.to_string()),
            (META_PARSER_SET, crate::store::indexer::catalog_parser_set()),
        ];
        let conn = open_or_create(&path, CATALOG_SQL, &expected)?;
        Ok(Catalog { conn, path })
    }

    /// Opens the catalog read-only. `not_indexed` when it does not exist yet or was
    /// built by a binary with other parsers.
    pub fn open_ro(root: &Root) -> Result<Catalog> {
        let path = root.catalog_path();
        let conn = open_read_only(&path)?;
        let parser_set = meta_get(&conn, META_PARSER_SET)?;
        if parser_set.as_deref() != Some(crate::store::indexer::catalog_parser_set().as_str()) {
            return Err(Error::not_indexed(
                "the catalog was built by another version and is waiting to be rebuilt",
            ));
        }
        Ok(Catalog { conn, path })
    }

    /// Opens the catalog read-only, or returns `Ok(None)` when the file does not exist
    /// yet or is an empty database whose schema has not been written yet. A file that
    /// exists and is damaged or built by another version is `not_indexed`, and one that
    /// cannot be read or lacks `meta` despite holding other tables is an error.
    pub fn open_ro_if_present(root: &Root) -> Result<Option<Catalog>> {
        let path = root.catalog_path();
        let Some(conn) = open_read_only_if_present(&path)? else {
            return Ok(None);
        };
        let parser_set = meta_get(&conn, META_PARSER_SET)?;
        if parser_set.as_deref() != Some(crate::store::indexer::catalog_parser_set().as_str()) {
            return Err(Error::not_indexed(
                "the catalog was built by another version and is waiting to be rebuilt",
            ));
        }
        Ok(Some(Catalog { conn, path }))
    }
}

fn open_or_create(path: &Path, ddl: &str, expected_meta: &[(&str, String)]) -> Result<Connection> {
    Ok(open_or_replace(path, ddl, expected_meta)?.0)
}

/// Opens the index file at `path` for writing, or makes it. True when a shard with refs
/// in it had to go for it.
fn open_or_replace(
    path: &Path,
    ddl: &str,
    expected_meta: &[(&str, String)],
) -> Result<(Connection, bool)> {
    if let Some(dir) = path.parent() {
        crate::util::create_private_dir_all(dir)
            .map_err(|e| Error::io(format!("create {}", dir.display()), e))?;
    }
    let mut replaced = false;
    if path.exists() {
        match open_writable(path) {
            Ok(conn) => {
                if meta_matches(&conn, expected_meta) {
                    return Ok((conn, false));
                }
                replaced = has_heads(&conn)?;
            }
            // Damaged, or not a database at all: treated like a missing file.
            Err(e) if e.is_damaged_index() => {}
            Err(e) => return Err(e),
        }
        remove_index_file(path)?;
    }
    // The file is made whole under a name of its own and only then linked into place,
    // so that a reader in another process never opens a file without its tables ("no
    // such table: meta"): it finds no file, or a finished one. The name is this
    // creation's alone, and the link never replaces a file, because two threads of the
    // lease holder (the indexer and a write's own pass) may create the file at once:
    // the first to link it wins, and the other opens that one.
    remove_stale_creations(path);
    let creating = creating_path(path);
    let made = make_whole(&creating, ddl, expected_meta).and_then(|()| {
        match std::fs::hard_link(&creating, path) {
            Ok(()) => Ok(()),
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => Ok(()),
            // A file system without hard links: a rename, which may replace a file that
            // another thread made in the instant since the check above.
            Err(_) => std::fs::rename(&creating, path).map_err(|e| {
                Error::io(
                    format!("rename {} to {}", creating.display(), path.display()),
                    e,
                )
            }),
        }
    });
    let _ = remove_index_file(&creating);
    made?;
    Ok((open_writable(path)?, replaced))
}

/// Makes the database at `path`, a name nothing else uses, with its tables and its
/// `meta` rows, in one transaction.
fn make_whole(path: &Path, ddl: &str, expected_meta: &[(&str, String)]) -> Result<()> {
    // An empty file is an empty database. Made here, it is readable by its owner only,
    // and SQLite gives its journal files the same mode: the catalog holds all note text.
    crate::util::new_private_file(path)
        .map_err(|e| Error::io(format!("create {}", path.display()), e))?;
    // A rollback journal, which is gone once the transaction commits: nothing of the
    // new file is left beside its temporary name when it is linked into place.
    let mut conn = Connection::open(path)?;
    conn.busy_timeout(std::time::Duration::from_millis(BUSY_TIMEOUT_MS))?;
    let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
    tx.execute_batch(ddl)?;
    for (key, value) in expected_meta {
        meta_set(&tx, key, value)?;
    }
    tx.commit()?;
    // In WAL mode before it is linked into place, as the file a writer opens is: a
    // reader that opens it first, and holds a read for long, would otherwise make the
    // writer's switch to WAL fail with "database is locked". The last connection to
    // close takes the `-wal` and `-shm` files with it; the header keeps the mode.
    let mode: String = conn.query_row("PRAGMA journal_mode = WAL", [], |r| r.get(0))?;
    if !mode.eq_ignore_ascii_case("wal") {
        return Err(Error::internal(format!(
            "{} is in journal mode {mode}, not WAL",
            path.display()
        )));
    }
    conn.close().map_err(|(_, e)| e)?;
    Ok(())
}

/// The name an index file is made under before it is linked into place:
/// `<name>.creating-<process id>-<token>-<n>`, beside it, with `n` counted in this
/// process and `token` random digits drawn once per process ([`creation_owner`]). The
/// token keeps the name unique across process lifetimes: a process id comes back after
/// a restart (always 1 as the first process of a container), and a name made of the
/// process id and a counter alone would then meet the file a killed predecessor left,
/// and fail to be made on every start.
fn creating_path(path: &Path) -> PathBuf {
    static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let n = NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let mut name = path.as_os_str().to_owned();
    name.push(format!(".creating-{}{n}", creation_owner()));
    PathBuf::from(name)
}

/// `<process id>-<token>-`: what every [`creating_path`] of this process carries after
/// `.creating-`, and no file another process made, or a predecessor with the same
/// process id left, carries.
fn creation_owner() -> &'static str {
    static OWNER: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    OWNER.get_or_init(|| {
        // Sixteen digits from the operating system; should it fail, twelve from the
        // standard library's per-process seed, which only has to differ too.
        let token = crate::util::random_hex(8).unwrap_or_else(|_| crate::util::random_session_id());
        format!("{}-{token}-", std::process::id())
    })
}

/// Deletes what interrupted creations of `path` left behind: every creation that is
/// not this process's own. Only the holder of the [`crate::store::Lease`] creates index
/// files, and this process holds it, so the maker of such a file is dead, or never held
/// the lease: an earlier process, whatever its process id, even this one's. A creation
/// of this process may be running on another thread, and is left alone.
fn remove_stale_creations(path: &Path) {
    let (Some(dir), Some(name)) = (path.parent(), path.file_name()) else {
        return;
    };
    let prefix = format!("{}.creating-", name.to_string_lossy());
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let entry_name = entry.file_name();
        let entry_name = entry_name.to_string_lossy();
        if entry_name.starts_with(&prefix)
            && stale_creation(&entry_name)
            && !entry_name.ends_with("-journal")
        {
            let _ = remove_index_file(&entry.path());
            let mut journal = entry.path().into_os_string();
            journal.push("-journal");
            let _ = std::fs::remove_file(PathBuf::from(journal));
        }
    }
}

/// Whether the file `name` is, or belongs to, a creation ([`creating_path`]) that is
/// not this process's own: one an interrupted process left.
fn stale_creation(name: &str) -> bool {
    name.rsplit_once(".creating-")
        .is_some_and(|(_, rest)| !rest.starts_with(creation_owner()))
}

/// The largest write-ahead log SQLite leaves on disk after a checkpoint.
const JOURNAL_LIMIT_BYTES: u64 = 16 * 1024 * 1024;

/// Whether the index file is a shard that describes a ref. One that is damaged, or has no
/// such table, does not; when it cannot be told, that is an error.
fn has_heads(conn: &Connection) -> Result<bool> {
    let found = conn.query_row("SELECT EXISTS (SELECT 1 FROM head)", [], |r| r.get(0));
    match found.map_err(Error::from) {
        Ok(found) => Ok(found),
        Err(e) if is_no_index(&e) => Ok(false),
        Err(e) => Err(e),
    }
}

fn open_writable(path: &Path) -> Result<Connection> {
    let conn = Connection::open(path)?;
    conn.busy_timeout(std::time::Duration::from_millis(BUSY_TIMEOUT_MS))?;
    // WAL lets reader processes keep reading while the indexer writes.
    let mode: String = conn.query_row("PRAGMA journal_mode = WAL", [], |r| r.get(0))?;
    if !mode.eq_ignore_ascii_case("wal") {
        return Err(Error::internal(format!(
            "{} is in journal mode {mode}, not WAL",
            path.display()
        )));
    }
    // Temporary tables and sort runs stay in memory: with the default they are files
    // in the system's temporary directory, outside the root, and an index pass failed
    // with "disk I/O error" where that directory could not be written.
    conn.execute_batch(&format!(
        "PRAGMA synchronous = NORMAL; PRAGMA foreign_keys = ON; PRAGMA temp_store = MEMORY;
         PRAGMA journal_size_limit = {JOURNAL_LIMIT_BYTES};"
    ))?;
    Ok(conn)
}

fn open_read_only(path: &Path) -> Result<Connection> {
    if !path.exists() {
        return Err(Error::not_indexed(format!(
            "{} does not exist yet",
            file_name(path)
        )));
    }
    let open = || -> Result<Connection> {
        let conn = Connection::open_with_flags(
            path,
            OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )?;
        conn.busy_timeout(std::time::Duration::from_millis(BUSY_TIMEOUT_MS))?;
        conn.execute_batch("PRAGMA query_only = ON; PRAGMA temp_store = MEMORY;")?;
        // Reads the first page and the schema, which is where a file that is not a
        // database, or a truncated one, shows.
        conn.query_row("SELECT count(*) FROM meta", [], |r| r.get::<_, i64>(0))?;
        Ok(conn)
    };
    open().map_err(|e| {
        if e.is_damaged_index() {
            Error::not_indexed(format!(
                "{} is damaged and is waiting to be rebuilt",
                file_name(path)
            ))
        } else {
            e
        }
    })
}

fn open_read_only_if_present(path: &Path) -> Result<Option<Connection>> {
    let open = || -> Result<Option<Connection>> {
        let conn = Connection::open_with_flags(
            path,
            OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )?;
        conn.busy_timeout(std::time::Duration::from_millis(BUSY_TIMEOUT_MS))?;
        conn.execute_batch("PRAGMA query_only = ON; PRAGMA temp_store = MEMORY;")?;
        // Reads the first page and the schema, which is where a file that is not a
        // database, or a truncated one, shows.
        match conn.query_row("SELECT count(*) FROM meta", [], |r| r.get::<_, i64>(0)) {
            Ok(_) => Ok(Some(conn)),
            Err(rusqlite::Error::SqliteFailure(failure, _))
                if failure.code == rusqlite::ErrorCode::Unknown
                    && conn
                        .query_row("SELECT count(*) FROM sqlite_schema", [], |r| {
                            r.get::<_, i64>(0)
                        })
                        .is_ok_and(|tables| tables == 0) =>
            {
                // Empty database with no tables whose schema has not been written yet.
                Ok(None)
            }
            Err(e) => Err(Error::from(e)),
        }
    };
    let mut retried = false;
    loop {
        if !path
            .try_exists()
            .map_err(|e| Error::io(format!("look for {}", path.display()), e))?
        {
            return Ok(None);
        }
        match open() {
            Ok(conn) => return Ok(conn),
            Err(e) if e.is_damaged_index() => {
                return Err(Error::not_indexed(format!(
                    "{} is damaged and is waiting to be rebuilt",
                    file_name(path)
                )));
            }
            // The file disappeared between `try_exists` and `open_with_flags` (for
            // example `rm -rf index/` or the indexer rebuilding a catalog). Probe with
            // `metadata` only (never open/close a raw descriptor on a SQLite file, which
            // would release POSIX record locks held by SQLite in the same process): if
            // gone, report absence; if a replacement is present, let SQLite retry once.
            // An unreadable file (`0o000`) fails the retry with the same SQLite error.
            Err(e @ Error::Sqlite(rusqlite::Error::SqliteFailure(failure, _)))
                if failure.code == rusqlite::ErrorCode::CannotOpen =>
            {
                match std::fs::metadata(path) {
                    Err(io) if io.kind() == std::io::ErrorKind::NotFound => return Ok(None),
                    Ok(_) if !retried => {
                        retried = true;
                        continue;
                    }
                    _ => return Err(e),
                }
            }
            Err(e) => return Err(e),
        }
    }
}

/// The last part of an index file's path, for a message.
fn file_name(path: &Path) -> String {
    path.file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default()
}

/// Whether SQLite finds the file at `path` damaged: `PRAGMA quick_check`. An error when it
/// could not look, which says nothing of the file. It reads the whole file, so it is run
/// only after a damaged file was reported.
pub fn is_damaged(path: &Path) -> Result<bool> {
    let check = || -> Result<bool> {
        let conn = Connection::open_with_flags(
            path,
            OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
        )?;
        conn.busy_timeout(std::time::Duration::from_millis(BUSY_TIMEOUT_MS))?;
        let verdict: String = conn.query_row("PRAGMA quick_check(1)", [], |r| r.get(0))?;
        Ok(verdict != "ok")
    };
    check().or_else(|e| if is_no_index(&e) { Ok(true) } else { Err(e) })
}

/// Whether the error is about what the file holds, and not about reading it now.
fn is_no_index(e: &Error) -> bool {
    e.is_damaged_index()
        || matches!(e, Error::Sqlite(rusqlite::Error::SqliteFailure(e, _))
            if e.extended_code == rusqlite::ffi::SQLITE_ERROR)
}

/// What [`remove_damaged`] deleted.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Removed {
    pub catalog: bool,
    /// Ids of the repositories whose shard was deleted.
    pub shards: Vec<String>,
}

impl Removed {
    pub fn is_empty(&self) -> bool {
        !self.catalog && self.shards.is_empty()
    }
}

/// Checks the catalog and the shard of every configured repository and deletes each
/// file that SQLite finds damaged, with its `-wal` and `-shm` files: the index is
/// derived, and a deleted file is built again by the next sync. Only the process that
/// holds the [`crate::store::Lease`] may call this.
///
/// A file that cannot be looked at stays. Neither it nor one that cannot be deleted keeps
/// the others: what went is returned with the last failure.
pub fn remove_damaged(root: &Root, lease: &Lease) -> (Removed, Result<()>) {
    let mut removed = Removed::default();
    let catalog = root.catalog_path();
    let mut done = Ok(());
    let mut remove = |path: &Path| {
        let there = || {
            path.try_exists()
                .map_err(|e| Error::io(format!("look for {}", path.display()), e))
        };
        let (mut found, mut deleted) = (false, false);
        let mut look = || {
            found = there()?;
            if found && is_damaged(path)? {
                lease.check()?;
                remove_index_file(path)?;
                deleted = true;
            }
            Ok(())
        };
        if let Err(e) = look() {
            done = Err(e);
        }
        // It may be gone even so, and only a file beside it is left.
        deleted || (found && !there().unwrap_or(true))
    };
    removed.catalog = remove(&catalog);
    for repo in &root.config.repos {
        if remove(&root.shard_path(&repo.id)) {
            removed.shards.push(repo.id.clone());
        }
    }
    (removed, done)
}

/// Deletes the shard of one repository with its `-wal` and `-shm` files.
pub fn remove_shard(root: &Root, repo_id: &str) -> Result<()> {
    remove_index_file(&root.shard_path(repo_id))
}

/// Deletes an index file with its `-wal` and `-shm` files.
pub fn remove_index_files(path: &Path) -> Result<()> {
    remove_index_file(path)
}

fn meta_matches(conn: &Connection, expected: &[(&str, String)]) -> bool {
    expected
        .iter()
        .all(|(key, value)| matches!(meta_get(conn, key), Ok(Some(v)) if &v == value))
}

fn remove_index_file(path: &Path) -> Result<()> {
    for suffix in ["", "-wal", "-shm"] {
        let mut name = path.as_os_str().to_owned();
        name.push(suffix);
        let p = PathBuf::from(name);
        match std::fs::remove_file(&p) {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(Error::io(format!("remove {}", p.display()), e)),
        }
    }
    Ok(())
}

/// Deletes the shard of every repository the config does not list, with its `-wal` and
/// `-shm` files, and returns how many shards it deleted. Directories left empty under
/// `index/shards` go too, and so do the files an interrupted creation left
/// ([`creating_path`], [`stale_creation`]), whether or not the config still lists the
/// repository.
///
/// Only files named for this binary's schema version are looked at: a shard built for
/// another version belongs to another binary (contract section 1). The mirror of an
/// unlisted repository is truth and is not touched. Only the process that holds the
/// `lease` may call this, and each file is deleted only while it still does.
pub fn remove_unlisted_shards(root: &Root, lease: &Lease) -> Result<u64> {
    let suffix = format!("-v{SCHEMA_VERSION}.sqlite");
    let base = root.shards_dir();
    let mut removed = 0;
    let mut pending = vec![base.clone()];
    let mut subdirs: Vec<PathBuf> = Vec::new();
    while let Some(dir) = pending.pop() {
        let listing = |e| Error::io(format!("list {}", dir.display()), e);
        let entries = match std::fs::read_dir(&dir) {
            Ok(entries) => entries,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(listing(e)),
        };
        for entry in entries {
            let entry = entry.map_err(listing)?;
            let path = entry.path();
            // A symbolic link is not followed: nothing outside `index/` is ever listed.
            if entry.file_type().map_err(listing)?.is_dir() {
                pending.push(path.clone());
                subdirs.push(path);
                continue;
            }
            let name = entry.file_name();
            let name = name.to_string_lossy();
            if name.contains(&format!("{suffix}.creating-")) && stale_creation(&name) {
                lease.check()?;
                let _ = std::fs::remove_file(&path);
                continue;
            }
            let repo_id = path
                .strip_prefix(&base)
                .ok()
                .and_then(Path::to_str)
                .and_then(|rel| rel.strip_suffix(&suffix))
                .map(|id| id.replace(std::path::MAIN_SEPARATOR, "/"));
            if let Some(repo_id) = repo_id
                && root.config.repo(&repo_id).is_none()
            {
                lease.check()?;
                remove_index_file(&path)?;
                removed += 1;
            }
        }
    }
    // Deepest first. Removing a directory that still holds something fails, and that
    // failure is the check: such a directory stays.
    subdirs.sort();
    for dir in subdirs.iter().rev() {
        lease.check()?;
        let _ = std::fs::remove_dir(dir);
    }
    Ok(removed)
}

/// Starts the one write transaction of an ingest step.
///
/// Foreign keys are checked when the transaction commits, not row by row, so rows may be
/// written in pipeline order (for example `tree` rows before the `head` row they point
/// at, which the contract wants written last).
pub fn begin_write(conn: &mut Connection) -> Result<Transaction<'_>> {
    let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
    tx.execute_batch("PRAGMA defer_foreign_keys = ON;")?;
    Ok(tx)
}

/// The value of a `meta` row.
pub fn meta_get(conn: &Connection, key: &str) -> Result<Option<String>> {
    Ok(conn
        .query_row("SELECT value FROM meta WHERE key = ?1", [key], |r| r.get(0))
        .optional()?)
}

/// Inserts or replaces a `meta` row.
pub fn meta_set(conn: &Connection, key: &str, value: &str) -> Result<()> {
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?1, ?2)
         ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )?;
    Ok(())
}

/// A `meta` row read as a count; 0 when the row is missing.
pub fn meta_count(conn: &Connection, key: &str) -> Result<u64> {
    Ok(meta_get(conn, key)?
        .and_then(|v| v.parse().ok())
        .unwrap_or(0))
}

/// The counts of the last vault pass, from the catalog's `meta` rows; all zero before
/// the first one. This is the `vault` part of `status`.
pub fn vault_stats(catalog: &Connection) -> Result<VaultStats> {
    Ok(VaultStats {
        notes: meta_count(catalog, META_VAULT_NOTES)?,
        lines: meta_count(catalog, META_VAULT_LINES)?,
        defects: meta_count(catalog, META_VAULT_DEFECTS)?,
        drifted: meta_count(catalog, META_VAULT_DRIFTED)?,
        rejected_authors: meta_count(catalog, crate::vault::META_REJECTED_AUTHORS)?,
        oversize: meta_count(catalog, META_VAULT_OVERSIZE)?,
        unreadable: meta_count(catalog, META_VAULT_UNREADABLE)?,
    })
}

/// Stores the counts of a vault pass in the catalog's `meta` rows.
pub fn set_vault_stats(catalog: &Connection, stats: &VaultStats) -> Result<()> {
    for (key, value) in [
        (META_VAULT_NOTES, stats.notes),
        (META_VAULT_LINES, stats.lines),
        (META_VAULT_DEFECTS, stats.defects),
        (META_VAULT_DRIFTED, stats.drifted),
        (crate::vault::META_REJECTED_AUTHORS, stats.rejected_authors),
        (META_VAULT_OVERSIZE, stats.oversize),
        (META_VAULT_UNREADABLE, stats.unreadable),
    ] {
        meta_set(catalog, key, &value.to_string())?;
    }
    Ok(())
}

/// Prefix of the catalog `meta` keys added by the indexer for a repository whose last
/// clone, fetch, remote check or index pass failed: `sync_error:<repository id>`. The
/// value is the time the failure was first seen, a newline, and the message. The row
/// goes when the repository next syncs without an error. `state`: not part of the
/// rebuild-equality rule.
pub const META_SYNC_ERROR_PREFIX: &str = "sync_error:";

/// Records that `repo_id` could not be synced. The time of the first failure in a run
/// of failures is kept; the message is the latest.
pub fn record_sync_error(
    catalog: &Connection,
    repo_id: &str,
    now: i64,
    message: &str,
) -> Result<()> {
    let key = format!("{META_SYNC_ERROR_PREFIX}{repo_id}");
    let since = meta_get(catalog, &key)?
        .and_then(|old| old.lines().next().and_then(|t| t.parse::<i64>().ok()))
        .unwrap_or(now);
    let line = message.lines().next().unwrap_or_default();
    meta_set(catalog, &key, &format!("{since}\n{line}"))
}

/// Forgets a recorded failure of `repo_id`.
pub fn clear_sync_error(catalog: &Connection, repo_id: &str) -> Result<()> {
    catalog.execute(
        "DELETE FROM meta WHERE key = ?1",
        [format!("{META_SYNC_ERROR_PREFIX}{repo_id}")],
    )?;
    Ok(())
}

/// The repositories whose last sync failed: when that was first seen, and the message.
pub fn sync_errors(
    catalog: &Connection,
) -> Result<std::collections::BTreeMap<String, (i64, String)>> {
    let mut stmt = catalog.prepare("SELECT key, value FROM meta WHERE key >= ?1 AND key < ?2")?;
    // `;` is the character after `:`.
    let rows = stmt.query_map((META_SYNC_ERROR_PREFIX, "sync_error;"), |r| {
        Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
    })?;
    let mut found = std::collections::BTreeMap::new();
    for row in rows {
        let (key, value) = row?;
        let Some(repo_id) = key.strip_prefix(META_SYNC_ERROR_PREFIX) else {
            continue;
        };
        let (since, message) = value.split_once('\n').unwrap_or((value.as_str(), ""));
        found.insert(
            repo_id.to_string(),
            (since.parse().unwrap_or(0), message.to_string()),
        );
    }
    Ok(found)
}

/// A row of the shard's `head` table.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Head {
    /// Local to the shard file; never leaves the process.
    pub ref_id: i64,
    /// Full ref name, such as `refs/heads/main`.
    pub ref_name: String,
    /// The commit that the `tree`, `edge` and `chain` rows of this ref describe.
    pub commit: Oid,
    /// `state`: when the head row was last written.
    pub indexed_at: i64,
}

/// Every `head` row, in tracked order: the order of `refs` in the config, with the
/// repository's default ref first. Rows the config no longer lists come last, by name.
pub fn heads(conn: &Connection) -> Result<Vec<Head>> {
    // One statement, so that the order is that of these rows and not of a commit that
    // landed between two reads.
    let mut stmt = conn.prepare(
        "SELECT ref_id, ref_name, commit_oid, indexed_at,
                (SELECT value FROM meta WHERE key = ?1)
         FROM head ORDER BY ref_name",
    )?;
    // The same in every row, and not short: taken from the first.
    let mut tracked: Option<Option<String>> = None;
    let mut rows: Vec<Head> = stmt
        .query_map([META_TRACKED_REFS], |r| {
            if tracked.is_none() {
                tracked = Some(r.get(4)?);
            }
            Ok(Head {
                ref_id: r.get(0)?,
                ref_name: r.get(1)?,
                commit: r.get(2)?,
                indexed_at: r.get(3)?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?;
    let tracked = tracked.flatten().unwrap_or_default();
    let order: Vec<&str> = tracked.lines().collect();
    rows.sort_by_key(|h| {
        order
            .iter()
            .position(|name| *name == h.ref_name)
            .unwrap_or(usize::MAX)
    });
    Ok(rows)
}

/// Picks the head a `Ref` argument names (tools-v2.json): `None` is the first tracked
/// ref; otherwise a full name, or a short one such as `main` or `v3.2`.
pub fn find_head<'a>(heads: &'a [Head], wanted: Option<&str>) -> Option<&'a Head> {
    match wanted {
        None | Some("HEAD") => heads.first(),
        Some(name) => heads.iter().find(|h| h.ref_name == name).or_else(|| {
            heads.iter().find(|h| {
                ["refs/heads/", "refs/tags/", "refs/remotes/", "refs/"]
                    .iter()
                    .any(|prefix| h.ref_name.strip_prefix(prefix) == Some(name))
            })
        }),
    }
}

/// A new `blob` row. `id` is assigned by SQLite and is also the rowid in `blob_text`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct NewBlob<'a> {
    pub oid: Oid,
    /// Parser name such as `rust`; `None` when no language was recognised.
    pub lang: Option<&'a str>,
    pub bytes: u64,
    pub lines: u64,
    /// True when the content is in `blob_text`.
    pub text: bool,
    /// `ok`, `partial`, `failed` or `none`.
    pub parse: &'a str,
}

/// The local id of a file content already in `blob`.
pub fn blob_id(conn: &Connection, oid: &Oid) -> Result<Option<i64>> {
    Ok(conn
        .prepare_cached("SELECT id FROM blob WHERE oid = ?1")?
        .query_row([oid], |r| r.get(0))
        .optional()?)
}

/// The object id of a local blob id.
pub fn blob_oid(conn: &Connection, id: i64) -> Result<Oid> {
    Ok(conn
        .prepare_cached("SELECT oid FROM blob WHERE id = ?1")?
        .query_row([id], |r| r.get(0))?)
}

/// Inserts a `blob` row and returns its local id.
pub fn insert_blob(conn: &Connection, blob: &NewBlob<'_>) -> Result<i64> {
    conn.prepare_cached(
        "INSERT INTO blob (oid, lang, bytes, lines, text, parse) VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
    )?
    .execute((
        &blob.oid,
        blob.lang,
        blob.bytes as i64,
        blob.lines as i64,
        blob.text as i64,
        blob.parse,
    ))?;
    Ok(conn.last_insert_rowid())
}

/// The local id of a repository in the catalog's `repo` table.
pub fn catalog_repo_id(catalog: &Connection, repo_id: &str) -> Result<Option<i64>> {
    Ok(catalog
        .prepare_cached("SELECT id FROM repo WHERE name = ?1")?
        .query_row([repo_id], |r| r.get(0))
        .optional()?)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// P0 H-20: a file is made under a name of its own and linked into place whole.
    /// What an interrupted creation of another process left beside it is never opened
    /// by a reader, and goes when the file is next made.
    #[test]
    fn an_index_file_is_linked_into_place_whole() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("catalog-v1.sqlite");
        // An interrupted creation of another process: a file with no tables.
        let creating = tmp.path().join("catalog-v1.sqlite.creating-0-7");
        std::fs::write(&creating, b"").unwrap();
        assert_eq!(
            open_read_only(&path).err().map(|e| e.code()),
            Some("not_indexed"),
            "no file is there yet"
        );
        let expected = [(META_SCHEMA, "1".to_string())];
        let conn = open_or_create(&path, CATALOG_SQL, &expected).unwrap();
        assert!(!creating.exists(), "the leftover went");
        let left: Vec<_> = std::fs::read_dir(tmp.path())
            .unwrap()
            .flatten()
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .filter(|name| name.contains(".creating"))
            .collect();
        assert!(left.is_empty(), "{left:?}");
        drop(conn);
        let reader = open_read_only(&path).unwrap();
        assert_eq!(
            meta_get(&reader, META_SCHEMA).unwrap().as_deref(),
            Some("1")
        );
        let mode: String = reader
            .query_row("PRAGMA journal_mode", [], |r| r.get(0))
            .unwrap();
        assert_eq!(mode, "wal");
    }

    /// What a killed predecessor with this process's id left (a server that is the
    /// first process of its container always has id 1) does not stop the next
    /// creation, and goes; a creation this process is making is left alone.
    #[test]
    fn a_leftover_creation_with_this_process_id_does_not_stop_the_next() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("catalog-v1.sqlite");
        let pid = std::process::id();
        // Each name the first creation of a process with this id may have used: the
        // form before the random digits, and the form with another process's digits.
        let leftovers: Vec<PathBuf> = [
            format!("catalog-v1.sqlite.creating-{pid}-0"),
            format!("catalog-v1.sqlite.creating-{pid}-0-journal"),
            format!("catalog-v1.sqlite.creating-{pid}-00112233aabbccdd-0"),
            format!("catalog-v1.sqlite.creating-{pid}-00112233aabbccdd-0-journal"),
        ]
        .iter()
        .map(|name| tmp.path().join(name))
        .collect();
        for leftover in &leftovers {
            std::fs::write(leftover, b"").unwrap();
        }
        // A creation of this process, under way on another thread.
        let own = creating_path(&path);
        assert!(!stale_creation(&own.to_string_lossy()));
        std::fs::write(&own, b"").unwrap();

        let expected = [(META_SCHEMA, "1".to_string())];
        let conn = open_or_create(&path, CATALOG_SQL, &expected).unwrap();
        assert_eq!(meta_get(&conn, META_SCHEMA).unwrap().as_deref(), Some("1"));
        for leftover in &leftovers {
            assert!(!leftover.exists(), "{}", leftover.display());
        }
        assert!(own.exists(), "this process's own creation is not touched");
        // Two names of this process never meet, and each carries random digits.
        let next = creating_path(&path);
        assert_ne!(own, next);
        let digits = creation_owner()
            .strip_prefix(&format!("{pid}-"))
            .and_then(|rest| rest.strip_suffix('-'))
            .unwrap();
        assert!(
            digits.len() >= 12 && crate::util::is_lower_hex(digits),
            "{digits}"
        );
    }

    /// The file made under its own name is in WAL mode before it is linked into place,
    /// and leaves no journal of any kind beside that name.
    #[test]
    fn an_index_file_is_in_wal_mode_before_it_is_linked() {
        let tmp = tempfile::tempdir().unwrap();
        let creating = tmp.path().join("catalog-v1.sqlite.creating-0-9");
        let expected = [(META_SCHEMA, "1".to_string())];
        make_whole(&creating, CATALOG_SQL, &expected).unwrap();
        let header = std::fs::read(&creating).unwrap();
        // Bytes 18 and 19 of the header: 2 and 2 in WAL mode, 1 and 1 with a rollback
        // journal.
        assert_eq!(&header[18..20], &[2, 2]);
        let names: Vec<_> = std::fs::read_dir(tmp.path())
            .unwrap()
            .flatten()
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .collect();
        assert_eq!(names, ["catalog-v1.sqlite.creating-0-9"]);
    }

    /// SQLite's temporary files would otherwise be made in the system's temporary
    /// directory, outside the root.
    #[test]
    fn a_writable_connection_keeps_temporary_data_in_memory() {
        let tmp = tempfile::tempdir().unwrap();
        let conn = open_writable(&tmp.path().join("x.sqlite")).unwrap();
        let store: i64 = conn
            .query_row("PRAGMA temp_store", [], |r| r.get(0))
            .unwrap();
        assert_eq!(store, 2, "2 is MEMORY");
        let limit: i64 = conn
            .query_row("PRAGMA journal_size_limit", [], |r| r.get(0))
            .unwrap();
        assert_eq!(limit, JOURNAL_LIMIT_BYTES as i64);
    }

    #[test]
    fn a_file_that_is_not_a_database_is_replaced_when_opened_for_writing() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("catalog-v1.sqlite");
        std::fs::write(&path, "not a database at all\n".repeat(100)).unwrap();
        assert!(is_damaged(&path).unwrap());
        let read = open_read_only(&path).unwrap_err();
        assert_eq!(read.code(), "not_indexed", "{read}");
        assert!(
            !read.to_string().contains(tmp.path().to_str().unwrap()),
            "{read}"
        );
        let expected = [(META_SCHEMA, "1".to_string())];
        let conn = open_or_create(&path, CATALOG_SQL, &expected).unwrap();
        assert_eq!(meta_get(&conn, META_SCHEMA).unwrap().as_deref(), Some("1"));
        drop(conn);
        assert!(!is_damaged(&path).unwrap());
    }

    #[test]
    fn open_read_only_if_present_distinguishes_missing_damaged_and_unreadable() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("catalog-v1.sqlite");
        assert!(open_read_only_if_present(&path).unwrap().is_none());

        let expected = [(META_SCHEMA, "1".to_string())];
        let conn = open_or_create(&path, CATALOG_SQL, &expected).unwrap();
        drop(conn);
        assert!(open_read_only_if_present(&path).unwrap().is_some());

        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o000)).unwrap();
            let denied = std::fs::File::open(&path).is_err();
            let outcome = open_read_only_if_present(&path);
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
            if denied {
                let err = outcome.unwrap_err();
                assert_eq!(err.code(), "internal", "{err}");
            }
        }

        // An empty file with no tables is treated as not built yet.
        remove_index_file(&path).unwrap();
        std::fs::write(&path, b"").unwrap();
        assert!(open_read_only_if_present(&path).unwrap().is_none());

        // A non-empty SQLite database missing `meta` is an error, not an empty catalog.
        {
            let conn = Connection::open(&path).unwrap();
            conn.execute("CREATE TABLE note (id INTEGER)", []).unwrap();
        }
        let err = open_read_only_if_present(&path).unwrap_err();
        assert_eq!(err.code(), "internal", "{err}");

        remove_index_file(&path).unwrap();
        std::fs::write(&path, vec![0x5a; 8192]).unwrap();
        let err = open_read_only_if_present(&path).unwrap_err();
        assert_eq!(err.code(), "not_indexed", "{err}");
    }

    fn table_names(conn: &Connection) -> Vec<String> {
        let mut stmt = conn
            .prepare(
                "SELECT name FROM sqlite_schema
                 WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                   AND name NOT LIKE 'blob_text_%' AND name NOT LIKE 'commit_text_%'
                   AND name NOT LIKE 'note_text_%'
                 ORDER BY name",
            )
            .unwrap();
        stmt.query_map([], |r| r.get(0))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap()
    }

    /// The contract DDL needs FTS5 with the trigram tokenizer and contentless-delete
    /// tables. This runs both files against the SQLite that is compiled in.
    #[test]
    fn contract_sql_executes_on_the_bundled_sqlite() {
        let conn = Connection::open_in_memory().unwrap();
        let version: String = conn
            .query_row("SELECT sqlite_version()", [], |r| r.get(0))
            .unwrap();
        let parts: Vec<u32> = version.split('.').map(|p| p.parse().unwrap()).collect();
        assert!(
            (parts[0], parts[1]) >= (3, 43),
            "the contract needs SQLite 3.43 or newer, found {version}"
        );
        conn.execute_batch(SHARD_SQL).unwrap();
        assert_eq!(
            table_names(&conn),
            [
                "api",
                "attr",
                "blob",
                "blob_text",
                "chain",
                "change",
                "commit_text",
                "commits",
                "contrib",
                "dep",
                "edge",
                "head",
                "lineage",
                "meta",
                "ref",
                "sym",
                "sym_touch",
                "symkey",
                "tree",
                "validity",
            ],
            "the twenty tables of contract 2.1"
        );

        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(CATALOG_SQL).unwrap();
        assert_eq!(
            table_names(&conn),
            [
                "author",
                "identity",
                "link",
                "meta",
                "note",
                "note_text",
                "obs",
                "owner",
                "rel",
                "repo",
                "repo_ref",
                "vec",
                "write",
                "write_read",
                "xedge",
            ],
            "the fifteen tables of contract 2.2"
        );
    }

    /// A substring as an FTS5 query over a `detail=none` trigram index: the AND of its
    /// three-character windows. A longer token would be a phrase query, which an index
    /// without positions refuses.
    fn trigram_query(literal: &str) -> String {
        let chars: Vec<char> = literal.chars().collect();
        chars
            .windows(3)
            .map(|w| format!("\"{}\"", w.iter().collect::<String>().replace('"', "\"\"")))
            .collect::<Vec<_>>()
            .join(" AND ")
    }

    /// The trigram index yields candidates for a substring, and a contentless-delete
    /// table lets a row be removed by rowid alone: the two FTS5 features the text
    /// module relies on (contract section 6, choice 3).
    #[test]
    fn trigram_postings_and_contentless_delete_work() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(SHARD_SQL).unwrap();
        conn.execute(
            "INSERT INTO blob_text (rowid, body) VALUES (1, 'fn price_lookup() {}'), (2, 'struct Quote;')",
            [],
        )
        .unwrap();
        let candidates = |literal: &str| -> rusqlite::Result<Vec<i64>> {
            let mut stmt = conn
                .prepare("SELECT rowid FROM blob_text WHERE blob_text MATCH ?1 ORDER BY rowid")?;
            stmt.query_map([trigram_query(literal)], |r| r.get(0))?
                .collect()
        };
        assert_eq!(trigram_query("ice_"), "\"ice\" AND \"ce_\"");
        assert_eq!(candidates("ice_look").unwrap(), [1]);
        assert_eq!(
            candidates("PRICE").unwrap(),
            [1],
            "postings are case-folded"
        );
        assert_eq!(candidates("Quote").unwrap(), [2]);
        assert!(candidates("absent").unwrap().is_empty());
        // Candidates are a superset of the matches: row 3 holds every trigram of
        // "abcde" and not the string itself. That is why each candidate is verified
        // against the text in git.
        conn.execute(
            "INSERT INTO blob_text (rowid, body) VALUES (3, 'abcd bcde')",
            [],
        )
        .unwrap();
        assert_eq!(candidates("abcde").unwrap(), [3]);
        assert!(candidates("price_fn").unwrap().is_empty());

        // Without positions the index cannot answer a phrase, which a token longer
        // than three characters is.
        let phrase: rusqlite::Result<i64> = conn.query_row(
            "SELECT count(*) FROM blob_text WHERE blob_text MATCH '\"ice_look\"'",
            [],
            |r| r.get(0),
        );
        assert!(phrase.is_err());

        conn.execute("DELETE FROM blob_text WHERE rowid = 1", [])
            .unwrap();
        assert!(candidates("ice_look").unwrap().is_empty());
        assert_eq!(candidates("Quote").unwrap(), [2]);

        conn.execute(
            "INSERT INTO commit_text (rowid, subject, body) VALUES (7, 'Fix the quote cache', 'It went stale.')",
            [],
        )
        .unwrap();
        let n: i64 = conn
            .query_row(
                "SELECT count(*) FROM commit_text WHERE commit_text MATCH 'stale'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(n, 1);
    }

    /// A reader holds a consistent view while the indexer is in the middle of a write
    /// transaction on the same file, and sees the new rows once it commits. This is what
    /// lets reader processes answer during a sync.
    #[test]
    fn a_reader_reads_while_a_writer_holds_the_file() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("shards/example.test/a/b-v1.sqlite");
        let expected = [("k", "v".to_string())];
        let mut writer = open_or_create(&path, SHARD_SQL, &expected).unwrap();
        assert!(path.is_file(), "the directories of the id were created");
        let journal: String = writer
            .query_row("PRAGMA journal_mode", [], |r| r.get(0))
            .unwrap();
        assert_eq!(journal, "wal");

        let oid = |n: u8| Oid::from_bytes(&[n; 20]).unwrap();
        let blob = |n: u8| NewBlob {
            oid: oid(n),
            lang: None,
            bytes: 1,
            lines: 1,
            text: false,
            parse: "none",
        };
        insert_blob(&writer, &blob(1)).unwrap();

        let tx = begin_write(&mut writer).unwrap();
        insert_blob(&tx, &blob(2)).unwrap();
        tx.execute(
            "INSERT INTO blob_text (rowid, body) VALUES (2, 'uncommitted text')",
            [],
        )
        .unwrap();

        // Opened while the write transaction is open: only committed rows are visible.
        let reader = open_read_only(&path).unwrap();
        let count = |conn: &Connection| -> i64 {
            conn.query_row("SELECT count(*) FROM blob", [], |r| r.get(0))
                .unwrap()
        };
        assert_eq!(count(&reader), 1);
        assert_eq!(blob_id(&reader, &oid(2)).unwrap(), None);
        assert_eq!(meta_get(&reader, "k").unwrap().as_deref(), Some("v"));
        let hits: i64 = reader
            .query_row(
                "SELECT count(*) FROM blob_text WHERE blob_text MATCH '\"unc\"'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(hits, 0);
        assert!(
            insert_blob(&reader, &blob(3)).is_err(),
            "a reader cannot write"
        );
        // A second writer is turned away while the first holds the write lock.
        let second = Connection::open(&path).unwrap();
        second.busy_timeout(std::time::Duration::ZERO).unwrap();
        assert!(second.execute("DELETE FROM blob", []).is_err());

        tx.commit().unwrap();
        assert_eq!(count(&reader), 2, "the same connection sees the commit");
        assert!(blob_id(&reader, &oid(2)).unwrap().is_some());

        // A reader opened after the writer has gone still works.
        drop(writer);
        drop(reader);
        drop(second);
        let late = open_read_only(&path).unwrap();
        assert_eq!(count(&late), 2);
    }

    /// A repository that leaves the config takes its shard with it, and nothing else in
    /// `index/shards` is touched.
    #[test]
    fn shards_of_unlisted_repositories_are_removed() {
        let tmp = tempfile::tempdir().unwrap();
        std::fs::write(
            tmp.path().join("exograph.toml"),
            "schema = 2\norganisation = \"alex\"\n\
             [[repo]]\nurl = \"/nowhere/kept\"\nid = \"example.test/acme/kept\"\n",
        )
        .unwrap();
        let root = Root::open(tmp.path()).unwrap();
        let lease = crate::store::testkit::wait_for_lease(&root);
        assert_eq!(
            remove_unlisted_shards(&root, &lease).unwrap(),
            0,
            "no index yet"
        );

        let shards = root.shards_dir();
        let touch = |rel: &str| {
            let path = shards.join(rel);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(&path, b"x").unwrap();
            path
        };
        let kept = touch("example.test/acme/kept-v1.sqlite");
        let kept_wal = touch("example.test/acme/kept-v1.sqlite-wal");
        let gone = [
            touch("example.test/acme/dropped-v1.sqlite"),
            touch("example.test/acme/dropped-v1.sqlite-wal"),
            touch("example.test/acme/dropped-v1.sqlite-shm"),
            touch("example.test/other/deep/dropped-v1.sqlite"),
        ];
        // What interrupted creations of another process left, for a repository the
        // config lists and for one it no longer does.
        let leftovers = [
            touch("example.test/acme/kept-v1.sqlite.creating-0-3"),
            touch("example.test/acme/kept-v1.sqlite.creating-0-3-journal"),
            touch("example.test/gone/dropped-v1.sqlite.creating-0-4"),
        ];
        let other_version = touch("example.test/old/dropped-v2.sqlite");
        let not_a_shard = touch("example.test/acme/notes.txt");

        assert_eq!(remove_unlisted_shards(&root, &lease).unwrap(), 2);
        for path in &gone {
            assert!(!path.exists(), "{}", path.display());
        }
        for path in &leftovers {
            assert!(!path.exists(), "{}", path.display());
        }
        assert!(!shards.join("example.test/gone").exists());
        for path in [&kept, &kept_wal, &other_version, &not_a_shard] {
            assert!(path.exists(), "{}", path.display());
        }
        assert!(
            !shards.join("example.test/other").exists(),
            "a directory left empty is removed with its parents"
        );
        assert!(shards.join("example.test/old").is_dir());
        assert_eq!(remove_unlisted_shards(&root, &lease).unwrap(), 0);
    }

    #[test]
    fn vault_counts_round_trip_through_meta() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(CATALOG_SQL).unwrap();
        assert_eq!(vault_stats(&conn).unwrap(), VaultStats::default());
        let stats = VaultStats {
            notes: 12,
            lines: 340,
            defects: 5,
            drifted: 2,
            rejected_authors: 1,
            oversize: 3,
            unreadable: 4,
        };
        set_vault_stats(&conn, &stats).unwrap();
        assert_eq!(vault_stats(&conn).unwrap(), stats);
    }

    #[test]
    fn meta_rows() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(SHARD_SQL).unwrap();
        assert_eq!(meta_get(&conn, "k").unwrap(), None);
        assert_eq!(meta_count(&conn, "k").unwrap(), 0);
        meta_set(&conn, "k", "1").unwrap();
        meta_set(&conn, "k", "41").unwrap();
        assert_eq!(meta_get(&conn, "k").unwrap().as_deref(), Some("41"));
        assert_eq!(meta_count(&conn, "k").unwrap(), 41);
    }

    #[test]
    fn blob_rows() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(SHARD_SQL).unwrap();
        let oid = Oid::from_bytes(&[7u8; 20]).unwrap();
        assert_eq!(blob_id(&conn, &oid).unwrap(), None);
        let id = insert_blob(
            &conn,
            &NewBlob {
                oid,
                lang: Some("rust"),
                bytes: 12,
                lines: 2,
                text: true,
                parse: "ok",
            },
        )
        .unwrap();
        assert_eq!(blob_id(&conn, &oid).unwrap(), Some(id));
        assert_eq!(blob_oid(&conn, id).unwrap(), oid);
        let dup = insert_blob(
            &conn,
            &NewBlob {
                oid,
                lang: None,
                bytes: 0,
                lines: 0,
                text: false,
                parse: "none",
            },
        );
        assert!(dup.is_err(), "blob.oid is unique");
    }

    #[test]
    fn heads_follow_tracked_order() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(SHARD_SQL).unwrap();
        let oid = Oid::from_bytes(&[1u8; 20]).unwrap();
        for name in [
            "refs/heads/main",
            "refs/heads/release",
            "refs/tags/v3.2",
            "refs/heads/old",
        ] {
            conn.execute(
                "INSERT INTO head (ref_name, commit_oid, indexed_at) VALUES (?1, ?2, 0)",
                (name, &oid),
            )
            .unwrap();
        }
        meta_set(
            &conn,
            META_TRACKED_REFS,
            "refs/heads/release\nrefs/tags/v3.2\nrefs/heads/main",
        )
        .unwrap();
        let hs = heads(&conn).unwrap();
        let names: Vec<&str> = hs.iter().map(|h| h.ref_name.as_str()).collect();
        assert_eq!(
            names,
            [
                "refs/heads/release",
                "refs/tags/v3.2",
                "refs/heads/main",
                "refs/heads/old"
            ]
        );
        assert_eq!(find_head(&hs, None).unwrap().ref_name, "refs/heads/release");
        assert_eq!(
            find_head(&hs, Some("HEAD")).unwrap().ref_name,
            "refs/heads/release"
        );
        assert_eq!(
            find_head(&hs, Some("main")).unwrap().ref_name,
            "refs/heads/main"
        );
        assert_eq!(
            find_head(&hs, Some("v3.2")).unwrap().ref_name,
            "refs/tags/v3.2"
        );
        assert_eq!(
            find_head(&hs, Some("tags/v3.2")).unwrap().ref_name,
            "refs/tags/v3.2"
        );
        assert_eq!(
            find_head(&hs, Some("refs/heads/main")).unwrap().ref_name,
            "refs/heads/main"
        );
        assert!(find_head(&hs, Some("develop")).is_none());
        assert!(find_head(&[], None).is_none());
    }
}
