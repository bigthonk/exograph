//! The vault summary: a cheap fingerprint of the files the vault pass reads, which the
//! indexer compares with the one stored in the catalog by the last vault pass to tell
//! whether the vault tables are out of date.
//!
//! The summary of the last pass lives in the catalog (`meta` key
//! [`META_VAULT_SUMMARY`]), not in the memory of a process: a catalog deleted or
//! rebuilt under a running server has none, so the next tick refills it.

use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

use rusqlite::Connection;

use crate::error::Result;
use crate::store::{Root, meta_get, meta_set};
use crate::util::sha256_hex;

/// Catalog `meta` key: the [`vaults_summary`] the last vault pass took before it read
/// the files. `state`: it holds modification times, so it is not part of the
/// rebuild-equality rule.
pub const META_VAULT_SUMMARY: &str = "indexed_vault_summary";

/// [`vault_summary`] of every vault of the root (contract 7.2), each under its id.
pub fn vaults_summary(root: &Root) -> String {
    let (vaults, skipped) = root.vaults_on_disk();
    let mut out = format!("skipped {skipped}\n");
    for (id, dir) in vaults {
        out.push_str(&format!("{id}\n{}\n", vault_summary(&dir)));
    }
    out
}

/// A cheap summary of one vault's files: the path, size, modification time, change
/// time and inode number of every Markdown file outside directories whose name starts
/// with a dot, and of everything under `.exograph/` (author records and the write log).
/// Two different summaries mean the vault index is out of date; the files themselves
/// are not read. The change time and the inode catch a rewrite that keeps the size and
/// puts the old modification time back (`cp -p`, `tar -x`, a restore), and a note made
/// readable again.
pub(crate) fn vault_summary(vault: &Path) -> String {
    let mut entries: Vec<String> = Vec::new();
    // (directory, whether it lies under `.exograph`)
    let mut pending: Vec<(PathBuf, bool)> = vec![(vault.to_path_buf(), false)];
    while let Some((dir, internal)) = pending.pop() {
        let Ok(listing) = std::fs::read_dir(&dir) else {
            continue;
        };
        for entry in listing.flatten() {
            let path = entry.path();
            let name = entry.file_name();
            let name = name.to_string_lossy();
            let Ok(kind) = entry.file_type() else {
                continue;
            };
            if kind.is_dir() {
                if internal || !name.starts_with('.') {
                    pending.push((path, internal));
                } else if name == ".exograph" && dir == vault {
                    pending.push((path, true));
                }
                continue;
            }
            if !internal && !name.ends_with(".md") {
                continue;
            }
            // A link to a file counts as the file; a link to a directory is not followed.
            let Ok(meta) = std::fs::metadata(&path) else {
                continue;
            };
            if !meta.is_file() {
                continue;
            }
            let modified = meta
                .modified()
                .ok()
                .and_then(|time| time.duration_since(UNIX_EPOCH).ok())
                .map_or(0, |since| since.as_nanos());
            let relative = path.strip_prefix(vault).unwrap_or(&path).to_string_lossy();
            entries.push(format!(
                "{relative}\0{}\0{modified}\0{}\n",
                meta.len(),
                identity(&meta)
            ));
        }
    }
    entries.sort_unstable();
    sha256_hex(entries.concat().as_bytes())
}

/// The change time and the inode number of a file, where the system has them.
#[cfg(unix)]
fn identity(meta: &std::fs::Metadata) -> String {
    use std::os::unix::fs::MetadataExt;
    format!("{}.{:09}\0{}", meta.ctime(), meta.ctime_nsec(), meta.ino())
}

#[cfg(not(unix))]
fn identity(_meta: &std::fs::Metadata) -> String {
    String::new()
}

/// The summary the last vault pass stored in `catalog`, if any.
pub fn indexed_summary(catalog: &Connection) -> Result<Option<String>> {
    meta_get(catalog, META_VAULT_SUMMARY)
}

/// Stores `summary` as the one the vault pass in this transaction started from.
pub(crate) fn store_summary(catalog: &Connection, summary: &str) -> Result<()> {
    meta_set(catalog, META_VAULT_SUMMARY, summary)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::testkit::TestRoot;

    fn bare_root() -> (tempfile::TempDir, TestRoot) {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        (tmp, t)
    }

    #[test]
    fn the_vault_summary_follows_notes_and_the_write_log() {
        let (_tmp, t) = bare_root();
        let vault = t.vault().vault_dir();
        let empty = vault_summary(&vault);
        assert_eq!(empty, vault_summary(&vault), "stable while nothing changes");
        assert_eq!(
            vault_summary(&vault.join("no-such-directory")),
            empty,
            "a missing vault is an empty vault"
        );

        t.write_note("projects/pricing.md", "# Pricing\n");
        let one = vault_summary(&vault);
        assert_ne!(one, empty);
        // An append changes the size, whatever the clock's resolution.
        t.write_note(
            "projects/pricing.md",
            "# Pricing\n\n- [status] ok #stated\n",
        );
        let appended = vault_summary(&vault);
        assert_ne!(appended, one);
        t.write_note("sources/reviews/r.md", "Review\n");
        let two = vault_summary(&vault);
        assert_ne!(two, appended);

        // Files the vault index does not read change nothing.
        t.write_note("projects/diagram.png", "not markdown");
        t.write_note(".obsidian/workspace.md", "editor state");
        t.write_note(".git/HEAD", "ref: refs/heads/main\n");
        t.write_note("projects/.trash/old.md", "gone");
        assert_eq!(vault_summary(&vault), two);

        // Author records and the write log do.
        t.write_note(".exograph/authors/015ee0e9.md", "---\ntype: author\n---\n");
        let with_author = vault_summary(&vault);
        assert_ne!(with_author, two);
        t.write_note(".exograph/writes/2026-11/8c41d2e09a7b.jsonl", "{}\n");
        let with_log = vault_summary(&vault);
        assert_ne!(with_log, with_author);
        // Only the vault's own `.exograph` counts, not a directory of that name deeper.
        t.write_note("projects/.exograph/x.jsonl", "{}\n");
        assert_eq!(vault_summary(&vault), with_log);

        std::fs::remove_file(vault.join("sources/reviews/r.md")).unwrap();
        assert_ne!(vault_summary(&vault), with_log);
    }

    /// C-8: a note rewritten with the same number of bytes and its old modification
    /// time put back, as `cp -p` or a restore leave it, changes the summary.
    #[test]
    fn a_same_size_rewrite_that_keeps_the_mtime_changes_the_summary() {
        let (_tmp, t) = bare_root();
        let vault = t.vault().vault_dir();
        t.write_note("one.md", "# One\n\nzebrafish\n");
        let path = vault.join("one.md");
        let mtime = std::fs::metadata(&path).unwrap().modified().unwrap();
        let before = vault_summary(&vault);
        // Written beside it and renamed over it, as an editor or a restore does.
        let beside = vault.join("one.md.new");
        std::fs::write(&beside, "# One\n\nquokkafin\n").unwrap();
        std::fs::File::options()
            .write(true)
            .open(&beside)
            .unwrap()
            .set_modified(mtime)
            .unwrap();
        std::fs::rename(&beside, &path).unwrap();
        assert_eq!(std::fs::metadata(&path).unwrap().modified().unwrap(), mtime);
        assert_ne!(vault_summary(&vault), before);
    }

    /// C-8, in place: the same bytes count written into the same file, then its
    /// modification time put back. Only the change time tells.
    #[cfg(unix)]
    #[test]
    fn an_in_place_rewrite_that_keeps_the_mtime_changes_the_summary() {
        let (_tmp, t) = bare_root();
        let vault = t.vault().vault_dir();
        t.write_note("one.md", "# One\n\nzebrafish\n");
        let path = vault.join("one.md");
        let mtime = std::fs::metadata(&path).unwrap().modified().unwrap();
        let before = vault_summary(&vault);
        // The change time has to move past the one recorded, on a coarse clock too.
        std::thread::sleep(std::time::Duration::from_millis(20));
        std::fs::write(&path, "# One\n\nquokkafin\n").unwrap();
        std::fs::File::options()
            .write(true)
            .open(&path)
            .unwrap()
            .set_modified(mtime)
            .unwrap();
        assert_eq!(std::fs::metadata(&path).unwrap().modified().unwrap(), mtime);
        assert_ne!(vault_summary(&vault), before);
    }
}
