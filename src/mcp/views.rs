//! Open index files, kept between tool calls and reopened when the files change.
//!
//! Every server process reads the index through its own read-only connections, whether
//! or not it is the indexer: the indexer's writes go through other connections, on its
//! own thread. An index file can change under an open connection in two ways, and a
//! session must follow both without being restarted:
//!
//! - **New rows.** The files are in WAL mode, so an open connection sees a committed
//!   transaction on its next statement. Only the list of indexed heads, which a
//!   [`RepoView`] holds in memory, has to be read again.
//! - **A new file.** `rm -rf index/` is always safe, and the indexer deletes and builds
//!   a file again when its parser set changes. An open connection would go on reading
//!   the deleted file for ever.
//!
//! So before a view is handed out it is checked: the file's identity (size, modification
//! time and, on Unix, device and inode) and the head table. If either differs from what
//! the view was opened with, it is opened again. The check is two `stat` calls and one
//! small query.
//!
//! At most [`MAX_OPEN`] repositories stay open, the most recently used ones, because
//! each holds file descriptors and a process may have as few as 256.

use std::collections::BTreeMap;
use std::path::Path;
use std::time::SystemTime;

use rusqlite::Connection;

use crate::error::Result;
use crate::store::{Catalog, RepoView, Root, heads};

/// The most repositories kept open at once.
pub const MAX_OPEN: usize = 32;

/// What tells one version of a file from the next. `None` for a file that is not there.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Stamp {
    len: u64,
    modified: Option<SystemTime>,
    /// Device and inode on Unix; zero elsewhere.
    identity: (u64, u64),
}

fn stamp(path: &Path) -> Option<Stamp> {
    let meta = std::fs::metadata(path).ok()?;
    #[cfg(unix)]
    let identity = {
        use std::os::unix::fs::MetadataExt;
        (meta.dev(), meta.ino())
    };
    #[cfg(not(unix))]
    let identity = (0, 0);
    Some(Stamp {
        len: meta.len(),
        modified: meta.modified().ok(),
        identity,
    })
}

struct OpenRepo {
    view: RepoView,
    /// The shard file and the mirror's `HEAD` file, as they were when the view was opened.
    files: (Option<Stamp>, Option<Stamp>),
    /// When the view was last handed out, on the cache's own clock.
    used: u64,
}

/// The index files a session has open. One per [`super::Ctx`].
#[derive(Default)]
pub struct Views {
    repos: BTreeMap<String, OpenRepo>,
    catalog: Option<(Option<Stamp>, Connection)>,
    clock: u64,
    opened: u64,
}

impl Views {
    pub fn new() -> Views {
        Views::default()
    }

    /// The shard and mirror of one repository, at its current indexed heads.
    ///
    /// Errors are those of [`RepoView::open`]: `not_found` for a repository the config
    /// does not list, `not_indexed` when it has no mirror, no shard or no indexed ref
    /// yet. A view that failed to open is not remembered, so the next call tries again.
    ///
    /// The view is borrowed from the cache: use it, then ask for the next one. A tool
    /// that needs two repositories open at the same moment opens the second one with
    /// [`RepoView::open`] itself.
    pub fn repo(&mut self, root: &Root, repo_id: &str) -> Result<&RepoView> {
        self.clock += 1;
        let files = (
            stamp(&root.shard_path(repo_id)),
            stamp(&root.mirror_path(repo_id).join("HEAD")),
        );
        let listed = root.config.repo(repo_id).is_some();
        let current = self.repos.get(repo_id).is_some_and(|open| {
            listed
                && open.files == files
                && heads(&open.view.conn).is_ok_and(|now| now == open.view.heads)
        });
        if !current {
            self.repos.remove(repo_id);
            let view = RepoView::open(root, repo_id)?;
            self.opened += 1;
            if self.repos.len() >= MAX_OPEN
                && let Some(oldest) = self
                    .repos
                    .iter()
                    .min_by_key(|(_, open)| open.used)
                    .map(|(id, _)| id.clone())
            {
                self.repos.remove(&oldest);
            }
            self.repos.insert(
                repo_id.to_string(),
                OpenRepo {
                    view,
                    files,
                    used: self.clock,
                },
            );
        }
        let clock = self.clock;
        let open = self
            .repos
            .get_mut(repo_id)
            .ok_or_else(|| crate::error::Error::internal("an open repository left the cache"))?;
        open.used = clock;
        Ok(&open.view)
    }

    /// The catalog, read-only. `not_indexed` before the first sync has written it, or
    /// while a catalog built by another version waits to be rebuilt.
    pub fn catalog(&mut self, root: &Root) -> Result<&Connection> {
        let file = stamp(&root.catalog_path());
        let current =
            matches!((&self.catalog, &file), (Some((Some(opened), _)), Some(now)) if opened == now);
        if !current {
            self.catalog = None;
            let catalog = Catalog::open_ro(root)?;
            self.opened += 1;
            self.catalog = Some((file, catalog.conn));
        }
        match &self.catalog {
            Some((_, conn)) => Ok(conn),
            None => Err(crate::error::Error::internal("the catalog left the cache")),
        }
    }

    /// The catalog, read-only, or `None` when the file does not exist yet.
    ///
    /// Absence is decided by the open itself rather than by a second existence check
    /// afterwards, so a catalog created in between cannot turn "does not exist yet"
    /// into a `not_indexed` error.
    pub fn catalog_if_present(&mut self, root: &Root) -> Result<Option<&Connection>> {
        let file = stamp(&root.catalog_path());
        let current =
            matches!((&self.catalog, &file), (Some((Some(opened), _)), Some(now)) if opened == now);
        if !current {
            self.catalog = None;
            let Some(catalog) = Catalog::open_ro_if_present(root)? else {
                return Ok(None);
            };
            self.opened += 1;
            self.catalog = Some((file, catalog.conn));
        }
        match &self.catalog {
            Some((_, conn)) => Ok(Some(conn)),
            None => Err(crate::error::Error::internal("the catalog left the cache")),
        }
    }

    /// Closes everything. The next call opens what it needs again.
    pub fn clear(&mut self) {
        self.repos.clear();
        self.catalog = None;
    }

    /// Closes the repositories that `root` does not list.
    pub(crate) fn keep_listed(&mut self, root: &Root) {
        self.repos.retain(|id, _| root.config.repo(id).is_some());
    }

    /// How many repositories are open now.
    pub fn open_repos(&self) -> usize {
        self.repos.len()
    }

    /// How many times a file was opened since the session started: a measure of how
    /// often the cache had to follow a change.
    pub fn times_opened(&self) -> u64 {
        self.opened
    }
}

impl std::fmt::Debug for Views {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Views")
            .field("repos", &self.repos.keys().collect::<Vec<_>>())
            .field("catalog", &self.catalog.is_some())
            .field("opened", &self.opened)
            .finish()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::testkit::TestRepo;
    use crate::store::testkit::TestRoot;
    use crate::store::{SyncOptions, sync_all};

    const ID: &str = "example.test/acme/payments";

    fn fixture() -> (tempfile::TempDir, TestRepo, TestRoot) {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("src/a.rs", "fn a() {}\n");
        repo.commit("Add a");
        let root = TestRoot::new(tmp.path().join("root"), &[(ID, &repo)]);
        (tmp, repo, root)
    }

    #[test]
    fn a_view_is_kept_until_its_head_moves() {
        let (_tmp, mut repo, t) = fixture();
        let mut views = Views::new();
        // Nothing is indexed yet, and the failure is not remembered.
        assert_eq!(views.repo(&t.root, ID).err().unwrap().code(), "not_indexed");
        assert_eq!(views.catalog(&t.root).err().unwrap().code(), "not_indexed");
        assert_eq!(
            views
                .repo(&t.root, "example.test/no/such")
                .err()
                .unwrap()
                .code(),
            "not_found"
        );
        assert_eq!(views.open_repos(), 0);

        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let first = repo.head();
        assert_eq!(
            views.repo(&t.root, ID).unwrap().default_head().commit,
            first
        );
        // The config stops listing the only one: nothing stays open.
        let mut none = t.root.clone();
        none.config.repos.clear();
        views.keep_listed(&none);
        assert_eq!(views.open_repos(), 0);
        views.repo(&t.root, ID).unwrap();

        let opened = views.times_opened();
        // Asked again with nothing changed: the same open view.
        for _ in 0..3 {
            assert_eq!(views.repo(&t.root, ID).unwrap().heads.len(), 1);
        }
        assert_eq!(views.times_opened(), opened);
        assert_eq!(views.open_repos(), 1);

        // The catalog is kept the same way.
        let repos: i64 = views
            .catalog(&t.root)
            .unwrap()
            .query_row("SELECT count(*) FROM repo", [], |r| r.get(0))
            .unwrap();
        assert_eq!(repos, 1);
        let opened = views.times_opened();
        views.catalog(&t.root).unwrap();
        assert_eq!(views.times_opened(), opened);

        // A push is indexed by other connections; the session follows it.
        repo.write("src/b.rs", "fn b() {}\n");
        let second = repo.commit("Add b");
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let view = views.repo(&t.root, ID).unwrap();
        assert_eq!(view.default_head().commit, second);
        assert!(view.mirror.has_commit(&second));
        let files: i64 = view
            .conn
            .query_row("SELECT count(*) FROM tree", [], |r| r.get(0))
            .unwrap();
        assert_eq!(files, 2);
        assert!(views.times_opened() > opened);
    }

    #[test]
    fn a_rebuilt_index_is_reopened() {
        let (_tmp, repo, t) = fixture();
        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let mut views = Views::new();
        views.repo(&t.root, ID).unwrap();
        views.catalog(&t.root).unwrap();

        // `rm -rf index/` is always safe, also under an open session.
        drop(lease);
        std::fs::remove_dir_all(t.root.index_dir()).unwrap();
        assert_eq!(views.repo(&t.root, ID).err().unwrap().code(), "not_indexed");
        assert_eq!(views.catalog(&t.root).err().unwrap().code(), "not_indexed");
        assert_eq!(views.open_repos(), 0);

        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let view = views.repo(&t.root, ID).unwrap();
        assert_eq!(view.default_head().commit, repo.head());
        // The connection reads the new file, not the deleted one.
        let files: i64 = view
            .conn
            .query_row("SELECT count(*) FROM tree", [], |r| r.get(0))
            .unwrap();
        assert_eq!(files, 1);
        let repos: i64 = views
            .catalog(&t.root)
            .unwrap()
            .query_row("SELECT count(*) FROM repo", [], |r| r.get(0))
            .unwrap();
        assert_eq!(repos, 1);

        views.clear();
        assert_eq!(views.open_repos(), 0);
        assert!(views.repo(&t.root, ID).is_ok());
    }

    #[test]
    fn catalog_if_present_distinguishes_missing_from_damaged() {
        let (_tmp, _repo, t) = fixture();
        let mut views = Views::new();
        assert!(views.catalog_if_present(&t.root).unwrap().is_none());

        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(views.catalog_if_present(&t.root).unwrap().is_some());

        // Deleting the index makes it absent again instead of serving the unlinked file.
        drop(lease);
        std::fs::remove_dir_all(t.root.index_dir()).unwrap();
        assert!(views.catalog_if_present(&t.root).unwrap().is_none());

        // A damaged file that exists is `not_indexed`, not absent.
        std::fs::create_dir_all(t.root.index_dir()).unwrap();
        std::fs::write(t.root.catalog_path(), vec![0x5a; 8192]).unwrap();
        assert_eq!(
            views.catalog_if_present(&t.root).unwrap_err().code(),
            "not_indexed"
        );
    }

    #[test]
    fn a_catalog_cached_without_a_stamp_is_never_treated_as_current_when_deleted() {
        let (_tmp, _repo, t) = fixture();
        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let first = Catalog::open_ro(&t.root).unwrap();
        let second = Catalog::open_ro(&t.root).unwrap();
        drop(lease);

        // Simulate a catalog that appeared between `stamp()` returning `None` and
        // `open_ro()` succeeding, then was deleted before the next lookup, using
        // independent caches so both methods are verified on their own.
        let mut views_optional = Views::new();
        views_optional.catalog = Some((None, first.conn));
        let mut views_required = Views::new();
        views_required.catalog = Some((None, second.conn));
        std::fs::remove_dir_all(t.root.index_dir()).unwrap();

        assert!(
            views_optional
                .catalog_if_present(&t.root)
                .unwrap()
                .is_none()
        );
        assert_eq!(
            views_required.catalog(&t.root).unwrap_err().code(),
            "not_indexed"
        );
    }

    #[test]
    fn only_the_most_recently_used_repositories_stay_open() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        repo.commit("Add a");
        let ids: Vec<String> = (0..MAX_OPEN + 3)
            .map(|i| format!("example.test/acme/r{i:02}"))
            .collect();
        let pairs: Vec<(&str, &TestRepo)> = ids.iter().map(|id| (id.as_str(), &repo)).collect();
        let t = TestRoot::new(tmp.path().join("root"), &pairs);
        let lease = t.lease();
        assert!(
            sync_all(&t.root, &lease, &SyncOptions::default())
                .unwrap()
                .ok()
        );

        let mut views = Views::new();
        for id in &ids {
            views.repo(&t.root, id).unwrap();
            assert!(views.open_repos() <= MAX_OPEN);
        }
        assert_eq!(views.open_repos(), MAX_OPEN);
        let opened = views.times_opened();
        // The last one used is still open; the first one was closed and opens again.
        views.repo(&t.root, ids.last().unwrap()).unwrap();
        assert_eq!(views.times_opened(), opened);
        views.repo(&t.root, &ids[0]).unwrap();
        assert_eq!(views.times_opened(), opened + 1);
        assert_eq!(views.open_repos(), MAX_OPEN);
    }
}
