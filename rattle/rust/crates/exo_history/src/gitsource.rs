//! [`Source`] over a repository on disk, read with `exo_git`.
//!
//! This is the only module that touches `exo_git::Repo`. It applies the conventions of
//! the reference's `Mirror`: names, emails, messages and paths are lossy UTF-8 text
//! except that a path that is not UTF-8 is left out, submodule entries are not files,
//! and a tree past the tree budget is `not_indexed`.

use exo_git::{Oid, Repo};

use crate::source::{Change, CommitInfo, Error, FileRef, Person, Result, Source};

const MODE_TYPE_MASK: u32 = 0o170000;
const MODE_TREE: u32 = 0o040000;
const MODE_GITLINK: u32 = 0o160000;

/// A repository as the history model reads it.
pub struct RepoSource<'a> {
    pub repo: &'a mut Repo,
}

fn lossy(bytes: &[u8]) -> String {
    String::from_utf8_lossy(bytes).into_owned()
}

fn map_err(e: exo_git::Error) -> Error {
    match e {
        exo_git::Error::NotFound(m) => Error::NotFound(m),
        // The tree budget: the object is there and this crate will not expand it.
        exo_git::Error::TooLarge(m) => Error::NotIndexed(m),
        exo_git::Error::Limit(m) => Error::NotIndexed(m),
        other => Error::Internal(format!("{other}")),
    }
}

fn person(signature: Option<exo_git::Signature>) -> Person {
    match signature {
        Some(s) => Person {
            name: lossy(&s.name),
            email: lossy(&s.email),
            time: s.time,
        },
        None => Person::default(),
    }
}

impl<'a> RepoSource<'a> {
    pub fn new(repo: &'a mut Repo) -> RepoSource<'a> {
        RepoSource { repo }
    }
}

impl Source for RepoSource<'_> {
    fn commit(&mut self, id: &Oid) -> Result<CommitInfo> {
        let commit = match self.repo.commit(id) {
            Ok(commit) => commit,
            Err(e) => return Err(map_err(e)),
        };
        Ok(CommitInfo {
            oid: *id,
            author: person(commit.author()),
            committer: person(commit.committer()),
            message: lossy(&commit.message),
            parents: commit.parents,
        })
    }

    fn has_commit(&mut self, id: &Oid) -> bool {
        self.repo.has_commit(id)
    }

    fn diff_commits(&mut self, old: Option<&Oid>, new: &Oid) -> Result<Vec<Change>> {
        let changes = match self.repo.diff_commits(old, new, true) {
            Ok(changes) => changes,
            Err(e) => return Err(map_err(e)),
        };
        let mut out = Vec::with_capacity(changes.len());
        for change in changes {
            let path = match String::from_utf8(change.path) {
                Ok(path) => path,
                Err(_) => continue,
            };
            out.push(Change {
                path,
                status: change.status,
                old: change.old,
                new: change.new,
                old_mode: change.old_mode,
                new_mode: change.new_mode,
            });
        }
        Ok(out)
    }

    fn blob_size(&mut self, id: &Oid) -> Result<u64> {
        self.repo.blob_size(id).map_err(map_err)
    }

    fn blob(&mut self, id: &Oid) -> Result<Vec<u8>> {
        self.repo.blob(id).map_err(map_err)
    }

    fn file_at(&mut self, commit: &Oid, path: &str) -> Result<Option<FileRef>> {
        match self.repo.entry_at(commit, path.as_bytes()) {
            Ok(Some(entry)) => {
                let kind = entry.mode & MODE_TYPE_MASK;
                if kind == MODE_TREE || kind == MODE_GITLINK {
                    Ok(None)
                } else {
                    Ok(Some(FileRef {
                        mode: entry.mode,
                        oid: entry.oid,
                    }))
                }
            }
            Ok(None) => Ok(None),
            Err(e) => Err(map_err(e)),
        }
    }

    fn list_files(&mut self, commit: &Oid) -> Result<Vec<(String, Oid)>> {
        let listing = match self.repo.list_files(commit) {
            Ok(listing) => listing,
            Err(e) => return Err(map_err(e)),
        };
        let mut out = Vec::with_capacity(listing.entries.len());
        for entry in listing.entries {
            if entry.mode & MODE_TYPE_MASK == MODE_GITLINK {
                continue;
            }
            if let Ok(path) = String::from_utf8(entry.path) {
                out.push((path, entry.oid));
            }
        }
        Ok(out)
    }

    fn resolve_ref(&mut self, name: &str) -> Option<Oid> {
        match self.repo.resolve_ref(name) {
            Ok((_, oid)) => Some(oid),
            Err(_) => None,
        }
    }

    fn resolve_rev(&mut self, text: &str) -> Result<Oid> {
        match self.repo.resolve_rev(text) {
            Ok(oid) => Ok(oid),
            // An abbreviation that names several objects names no commit.
            Err(exo_git::Error::Ambiguous(m)) => Err(Error::NotFound(m)),
            Err(exo_git::Error::Unsupported(m)) => Err(Error::NotFound(m)),
            Err(e) => Err(map_err(e)),
        }
    }
}
