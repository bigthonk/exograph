//! The children of a repository or a directory, and the size of a whole repository,
//! from the `tree` and `blob` rows of one indexed head.
//!
//! A directory is not a row: it exists when a file lies under it.

use std::collections::BTreeMap;

use rusqlite::Connection;

use super::node::{join, shown};
use crate::error::{Error, Result};
use crate::mcp::types::{MapChild, NodeKind};
use crate::store::{Root, Shard, heads};

fn count(n: i64) -> u64 {
    n.max(0) as u64
}

/// The entries directly inside `dir` of `repo` (the top level when `dir` is empty) at
/// the head `ref_id`, in name order: each directory with the number and the bytes of
/// the files anywhere below it, each file with its own bytes.
///
/// A symbolic link is a file whose bytes are its target. Submodules and paths that are
/// not UTF-8 have no `tree` row and are not listed (`status` counts the paths).
///
/// `invalid_argument` on `node` when `dir` is a file, `not_found` when nothing is
/// there. A repository with no file at all is an empty list.
pub(super) fn children(
    conn: &Connection,
    ref_id: i64,
    repo: &str,
    dir: &str,
) -> Result<Vec<MapChild>> {
    let mut found: BTreeMap<String, MapChild> = BTreeMap::new();
    let base = join(repo, dir);
    let mut add = |path: &str, bytes: i64| {
        // Every row of the range starts with `dir/`.
        let rest = if dir.is_empty() {
            path
        } else {
            path.get(dir.len() + 1..).unwrap_or_default()
        };
        let (name, kind) = match rest.split_once('/') {
            Some((name, _)) => (name, NodeKind::Dir),
            None => (rest, NodeKind::File),
        };
        if name.is_empty() {
            return;
        }
        let child = found.entry(name.to_string()).or_insert_with(|| MapChild {
            node: join(&base, name),
            kind,
            files: 0,
            bytes: 0,
        });
        child.files += 1;
        child.bytes += count(bytes);
    };

    const COLUMNS: &str = "SELECT t.path, b.bytes FROM tree t JOIN blob b ON b.id = t.blob_id";
    if dir.is_empty() {
        let mut stmt = conn.prepare_cached(&format!("{COLUMNS} WHERE t.ref_id = ?1"))?;
        let mut rows = stmt.query([ref_id])?;
        while let Some(r) = rows.next()? {
            let path: String = r.get(0)?;
            add(&path, r.get(1)?);
        }
    } else {
        // Everything under `dir/`: the character after `/` is `0`, and paths compare
        // by their bytes.
        let mut stmt = conn.prepare_cached(&format!(
            "{COLUMNS} WHERE t.ref_id = ?1 AND t.path >= ?2 AND t.path < ?3"
        ))?;
        let mut rows = stmt.query((ref_id, format!("{dir}/"), format!("{dir}0")))?;
        while let Some(r) = rows.next()? {
            let path: String = r.get(0)?;
            add(&path, r.get(1)?);
        }
        if found.is_empty() {
            let is_file: bool = conn.query_row(
                "SELECT EXISTS (SELECT 1 FROM tree WHERE ref_id = ?1 AND path = ?2)",
                (ref_id, dir),
                |r| r.get(0),
            )?;
            return Err(if is_file {
                Error::invalid(
                    "node",
                    format!(
                        "{} is a file; map describes a repository or a directory \
                         (read returns a file's text, symbol its outline)",
                        shown(&base)
                    ),
                )
            } else {
                Error::not_found(format!("no such path in {repo}: {}", shown(dir)))
            });
        }
    }
    Ok(found.into_values().collect())
}

/// The number of files and their bytes at the default head of one repository, read
/// from its shard alone. `(0, 0)` for a repository that is not indexed yet: its shard
/// is missing, waits to be rebuilt, or has no head.
pub(super) fn repo_totals(root: &Root, repo: &str) -> Result<(u64, u64)> {
    let Ok(shard) = Shard::open_ro(root, repo) else {
        return Ok((0, 0));
    };
    let Some(head) = heads(&shard.conn).ok().and_then(|h| h.into_iter().next()) else {
        return Ok((0, 0));
    };
    let (files, bytes): (i64, i64) = shard.conn.query_row(
        "SELECT count(*), coalesce(sum(b.bytes), 0)
         FROM tree t JOIN blob b ON b.id = t.blob_id WHERE t.ref_id = ?1",
        [head.ref_id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    Ok((count(files), count(bytes)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::testkit::TestRepo;
    use crate::store::testkit::TestRoot;
    use crate::store::{RepoView, SyncOptions, sync_all};

    const ID: &str = "example.test/acme/payments";

    #[test]
    fn children_and_totals_of_one_head() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("README.md", "0123456789");
        repo.write("src/a.rs", "abc");
        repo.write("src/net/b.rs", "abcde");
        repo.write("src/net/deep/c.rs", "abcdefg");
        // Names that sort around `/`, and one that only shares a prefix with `src`.
        repo.write("src-old/x.rs", "x");
        repo.write("src.txt", "xy");
        repo.write("src0", "xyz");
        repo.symlink("link", "README.md");
        repo.commit("Add the files");
        let empty = TestRepo::init(tmp.path().join("empty"));
        let t = TestRoot::new(
            tmp.path().join("root"),
            &[(ID, &repo), ("example.test/acme/unfetched", &empty)],
        );
        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let view = RepoView::open(&t.root, ID).unwrap();
        let head = view.default_head();
        let list = |dir: &str| -> Vec<(String, &'static str, u64, u64)> {
            children(&view.conn, head.ref_id, ID, dir)
                .unwrap()
                .into_iter()
                .map(|c| {
                    let name = c
                        .node
                        .strip_prefix(&format!("{}/", join(ID, dir)))
                        .unwrap()
                        .to_string();
                    (name, c.kind.as_str(), c.files, c.bytes)
                })
                .collect()
        };
        let at = |name: &str, kind: &'static str, files: u64, bytes: u64| {
            (name.to_string(), kind, files, bytes)
        };
        assert_eq!(
            list(""),
            [
                at("README.md", "file", 1, 10),
                at("link", "file", 1, 9),
                at("src", "dir", 3, 15),
                at("src-old", "dir", 1, 1),
                at("src.txt", "file", 1, 2),
                at("src0", "file", 1, 3),
            ]
        );
        assert_eq!(
            list("src"),
            [at("a.rs", "file", 1, 3), at("net", "dir", 2, 12)]
        );
        assert_eq!(
            list("src/net"),
            [at("b.rs", "file", 1, 5), at("deep", "dir", 1, 7)]
        );
        assert_eq!(list("src/net/deep"), [at("c.rs", "file", 1, 7)]);

        let err = |dir: &str| children(&view.conn, head.ref_id, ID, dir).unwrap_err();
        for missing in [
            "sr",
            "src/ne",
            "docs",
            "src/net/deep/c.rs/x",
            "src//net",
            ".",
        ] {
            assert_eq!(err(missing).code(), "not_found", "{missing:?}");
        }
        for file in ["README.md", "src/a.rs", "link", "src0"] {
            let e = err(file);
            assert_eq!(e.code(), "invalid_argument", "{file:?}");
            assert_eq!(e.to_json()["error"]["field"], "node");
        }

        assert_eq!(repo_totals(&t.root, ID).unwrap(), (8, 40));
        // Configured, with nothing to index, or not configured at all: nothing counted.
        assert_eq!(
            repo_totals(&t.root, "example.test/acme/unfetched").unwrap(),
            (0, 0)
        );
        assert_eq!(
            repo_totals(&t.root, "example.test/no/such").unwrap(),
            (0, 0)
        );
    }
}
