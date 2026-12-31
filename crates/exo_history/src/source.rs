//! What the history model reads from git, as a trait, and the walks built on it.
//!
//! The index build and the queries take a [`Source`], not a repository, so that they
//! run over an in-memory history in tests ([`crate::testkit::MemRepo`]) and over
//! `exo_git` in the server ([`crate::gitsource::RepoSource`]). The trait is the
//! reference's `Mirror` as far as `src/history` uses it, with the same conventions:
//! paths and messages are lossy UTF-8 text, a path that is not UTF-8 is left out, and
//! submodule entries are not files.

use std::collections::HashSet;

use exo_git::{ChangeStatus, Oid};

use crate::mailmap::Mailmap;
use crate::owners::{CODEOWNERS_PATHS, OwnerLine, parse_codeowners};

/// Why a call failed, with the reference's error codes (contract 3.3).
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Error {
    /// No such commit, ref, path or date.
    NotFound(String),
    /// It exists, but the index cannot answer for it; or a tree past the tree budget.
    NotIndexed(String),
    /// An argument that does not apply or does not parse.
    Invalid { field: String, message: String },
    /// A cursor's commit is not in the range any more.
    CursorExpired(String),
    /// Git, a disk or an index that contradicts itself.
    Internal(String),
}

impl Error {
    pub fn invalid(field: &str, message: String) -> Error {
        Error::Invalid {
            field: String::from(field),
            message,
        }
    }

    /// The contract's error code.
    pub fn code(&self) -> &'static str {
        match self {
            Error::NotFound(_) => "not_found",
            Error::NotIndexed(_) => "not_indexed",
            Error::Invalid { .. } => "invalid_argument",
            Error::CursorExpired(_) => "cursor_expired",
            Error::Internal(_) => "internal",
        }
    }

    pub fn message(&self) -> &str {
        match self {
            Error::NotFound(m) => m,
            Error::NotIndexed(m) => m,
            Error::Invalid { message, .. } => message,
            Error::CursorExpired(m) => m,
            Error::Internal(m) => m,
        }
    }
}

pub type Result<T> = core::result::Result<T, Error>;

/// An author or committer.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Person {
    pub name: String,
    pub email: String,
    /// Unix seconds; 0 when the header cannot be read.
    pub time: i64,
}

/// A commit as the history model reads it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CommitInfo {
    pub oid: Oid,
    /// First parent first.
    pub parents: Vec<Oid>,
    pub author: Person,
    pub committer: Person,
    pub message: String,
}

/// The first line of a message: the `commits.subject` column.
pub fn subject_of(message: &str) -> &str {
    match message.lines().next() {
        Some(line) => line.trim_end(),
        None => "",
    }
}

/// Everything after the subject line, without the blank lines that separate them and
/// without trailing whitespace. Trailers are part of it.
pub fn body_of(message: &str) -> &str {
    match message.split_once('\n') {
        Some((_, rest)) => rest.trim_start_matches(['\n', '\r']).trim_end(),
        None => "",
    }
}

impl CommitInfo {
    pub fn subject(&self) -> &str {
        subject_of(&self.message)
    }

    pub fn body(&self) -> &str {
        body_of(&self.message)
    }
}

/// One changed file between two trees. No rename detection.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Change {
    pub path: String,
    pub status: ChangeStatus,
    /// `None` when added.
    pub old: Option<Oid>,
    /// `None` when deleted.
    pub new: Option<Oid>,
    pub old_mode: Option<u32>,
    pub new_mode: Option<u32>,
}

/// A file of a tree: not a directory and not a submodule.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FileRef {
    pub mode: u32,
    pub oid: Oid,
}

/// Read access to one repository's git data.
///
/// Errors: `NotFound` for an object, ref or revision the repository does not hold,
/// `NotIndexed` for a tree or a change past the tree budget (a "git bomb"), `Internal`
/// for everything else.
pub trait Source {
    fn commit(&mut self, id: &Oid) -> Result<CommitInfo>;
    fn has_commit(&mut self, id: &Oid) -> bool;
    /// What changed between the trees of two commits, in any order; `old == None`
    /// compares with the empty tree. Submodule entries and paths that are not UTF-8
    /// are left out; a file that became a symbolic link (or back) is `TypeChanged`.
    fn diff_commits(&mut self, old: Option<&Oid>, new: &Oid) -> Result<Vec<Change>>;
    /// The size of a blob without its content.
    fn blob_size(&mut self, id: &Oid) -> Result<u64>;
    fn blob(&mut self, id: &Oid) -> Result<Vec<u8>>;
    /// The file at `path` in a commit's tree; `None` when the path is absent, a
    /// directory or a submodule.
    fn file_at(&mut self, commit: &Oid, path: &str) -> Result<Option<FileRef>>;
    /// Every file of a commit's tree as `(path, blob)`, sorted by path.
    fn list_files(&mut self, commit: &Oid) -> Result<Vec<(String, Oid)>>;
    /// The commit a ref leads to (`refs/notes/ai`), `None` when there is no such ref.
    fn resolve_ref(&mut self, name: &str) -> Option<Oid>;
    /// What a caller typed (an id, an abbreviation, a ref name) to a commit.
    fn resolve_rev(&mut self, text: &str) -> Result<Oid>;
}

/// What a commit changed against its first parent; a root commit against the empty
/// tree.
pub fn changes_of_commit<S: Source>(source: &mut S, info: &CommitInfo) -> Result<Vec<Change>> {
    source.diff_commits(info.parents.first(), &info.oid)
}

/// The first-parent history of `head`, head first, back to the root or to `stop` (left
/// out). The flag says whether `stop` was reached.
pub fn first_parent_chain<S: Source>(
    source: &mut S,
    head: &Oid,
    stop: Option<&Oid>,
) -> Result<(Vec<Oid>, bool)> {
    let mut commits = Vec::new();
    let mut seen: HashSet<Oid> = HashSet::new();
    let mut next = Some(*head);
    while let Some(oid) = next {
        if stop == Some(&oid) {
            return Ok((commits, true));
        }
        // Git cannot write a cycle; bytes that claim one end the walk.
        if !seen.insert(oid) {
            return Err(Error::Internal(format!("commit {oid} is its own ancestor")));
        }
        let info = match source.commit(&oid) {
            Ok(info) => info,
            // A first parent the repository does not hold (a shallow clone) is where
            // the chain starts; the head itself must be there.
            Err(Error::NotFound(m)) => {
                if commits.is_empty() {
                    return Err(Error::NotFound(m));
                }
                break;
            }
            Err(e) => return Err(e),
        };
        commits.push(oid);
        next = info.parents.first().copied();
    }
    Ok((commits, false))
}

/// Every commit `tip` reaches, itself included. A parent the repository does not hold
/// is where its history starts.
pub fn ancestors<S: Source>(source: &mut S, tip: &Oid) -> Result<HashSet<Oid>> {
    let mut seen: HashSet<Oid> = HashSet::new();
    let mut stack: Vec<Oid> = vec![*tip];
    let mut first = true;
    while let Some(oid) = stack.pop() {
        if seen.contains(&oid) {
            continue;
        }
        match source.commit(&oid) {
            Ok(info) => {
                seen.insert(oid);
                for parent in &info.parents {
                    if !seen.contains(parent) {
                        stack.push(*parent);
                    }
                }
            }
            Err(Error::NotFound(m)) => {
                if first {
                    return Err(Error::NotFound(m));
                }
            }
            Err(e) => return Err(e),
        }
        first = false;
    }
    Ok(seen)
}

/// The commits `tip` reaches and `hidden` does not (the reference's `reachable` with
/// one tip, as a set). A hidden commit the repository does not hold hides nothing.
pub fn reachable<S: Source>(
    source: &mut S,
    tip: &Oid,
    hidden: Option<&Oid>,
) -> Result<HashSet<Oid>> {
    let mut wanted = ancestors(source, tip)?;
    if let Some(hidden) = hidden {
        if source.has_commit(hidden) {
            for oid in ancestors(source, hidden)? {
                wanted.remove(&oid);
            }
        }
    }
    Ok(wanted)
}

/// A `.mailmap` or `CODEOWNERS` file larger than this is not read.
pub const SMALL_FILE_MAX_BYTES: u64 = 4 * 1024 * 1024;

/// The text of a small regular file at `commit`, or `None` when it is absent, a
/// symbolic link, too large or unreadable.
pub fn small_file<S: Source>(source: &mut S, commit: &Oid, path: &str) -> Result<Option<String>> {
    let entry = match source.file_at(commit, path)? {
        Some(entry) => entry,
        None => return Ok(None),
    };
    // 0120000: the blob of a symbolic link holds its target, not a file.
    if entry.mode & 0o170000 == 0o120000 {
        return Ok(None);
    }
    match source.blob_size(&entry.oid) {
        Ok(size) => {
            if size > SMALL_FILE_MAX_BYTES {
                return Ok(None);
            }
        }
        Err(_) => return Ok(None),
    }
    match source.blob(&entry.oid) {
        Ok(bytes) => Ok(Some(String::from_utf8_lossy(&bytes).into_owned())),
        Err(_) => Ok(None),
    }
}

/// The `.mailmap` at the root of `commit`'s tree; empty when there is none.
pub fn load_mailmap<S: Source>(source: &mut S, commit: &Oid) -> Result<Mailmap> {
    match small_file(source, commit, ".mailmap")? {
        Some(text) => Ok(Mailmap::parse(&text)),
        None => Ok(Mailmap::default()),
    }
}

/// The rule lines of the repository's `CODEOWNERS` at `commit` (`.github/`, then the
/// root, then `docs/`; the first found wins); empty when there is none.
pub fn load_codeowners<S: Source>(source: &mut S, commit: &Oid) -> Result<Vec<OwnerLine>> {
    for path in CODEOWNERS_PATHS {
        if let Some(text) = small_file(source, commit, path)? {
            return Ok(parse_codeowners(&text));
        }
    }
    Ok(Vec::new())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn subject_and_body() {
        assert_eq!(subject_of("Fix the cache  \n\nBody\n"), "Fix the cache");
        assert_eq!(
            body_of("Fix the cache  \n\nBody\n\nTrailer: x\n\n"),
            "Body\n\nTrailer: x"
        );
        assert_eq!(subject_of(""), "");
        assert_eq!(body_of(""), "");
        assert_eq!(body_of("one line"), "");
        assert_eq!(subject_of("a\r\nb"), "a");
        assert_eq!(body_of("a\r\n\r\nb\r\n"), "b");
        assert_eq!(subject_of("\nsecond"), "");
        assert_eq!(body_of("\nsecond"), "second");
    }

    #[test]
    fn error_codes_are_the_contracts() {
        assert_eq!(Error::NotFound(String::new()).code(), "not_found");
        assert_eq!(Error::NotIndexed(String::new()).code(), "not_indexed");
        assert_eq!(
            Error::invalid("lines", String::from("m")).code(),
            "invalid_argument"
        );
        assert_eq!(Error::invalid("lines", String::from("m")).message(), "m");
        assert_eq!(Error::CursorExpired(String::new()).code(), "cursor_expired");
        assert_eq!(Error::Internal(String::new()).code(), "internal");
    }
}
