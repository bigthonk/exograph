//! Blame: for each line of a file at a commit, the commit that last changed it.
//!
//! The index holds none of it. The walk is `exo_diff::blame`; this module gives it a
//! [`Source`] to walk ([`exo_diff::History`]), turns its errors into the reference's,
//! and dresses the commits.

use std::collections::HashMap;

use exo_diff::{BlameError, BlameHunk, BlameLimits, History};
use exo_git::Oid;

use crate::query::{Commit, HistoryQuery, View, commit};
use crate::source::{Error, Result, Source};

/// One file's history, as `exo_diff` walks it.
pub struct FileHistory<'a, S: Source> {
    pub source: &'a mut S,
    pub path: &'a str,
}

impl<S: Source> History for FileHistory<'_, S> {
    type Commit = Oid;
    type Blob = Oid;
    type Error = Error;

    fn commit_time(&mut self, commit: Oid) -> Result<i64> {
        Ok(self.source.commit(&commit)?.committer.time)
    }

    fn parents(&mut self, commit: Oid) -> Result<Vec<Oid>> {
        let info = self.source.commit(&commit)?;
        let mut out = Vec::with_capacity(info.parents.len());
        for parent in info.parents {
            // A parent the repository does not hold (a shallow clone) is where the
            // file's history starts.
            if self.source.has_commit(&parent) {
                out.push(parent);
            }
        }
        Ok(out)
    }

    fn blob_at(&mut self, commit: Oid) -> Result<Option<Oid>> {
        match self.source.file_at(&commit, self.path)? {
            Some(file) => Ok(Some(file.oid)),
            None => Ok(None),
        }
    }

    fn content(&mut self, blob: Oid) -> Result<Vec<u8>> {
        self.source.blob(&blob)
    }
}

/// One run of lines of a blame, with the commit that last changed them.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct BlameSpan {
    /// `[first, last]`, 1-based, inclusive.
    pub lines: [u32; 2],
    pub commit: Commit,
    /// The blame reached its limit on work before it found where these lines came
    /// from: they are unchanged since `commit`, which may not be where they were
    /// written.
    pub cut: bool,
}

/// The runs of `path` as of `revision`, in line order (the reference's
/// `Mirror::blame`), with its errors: `not_found` when the path is not a file there,
/// `invalid_argument` on `lines` for a span that is not one or starts past the end.
pub fn blame_hunks<S: Source>(
    source: &mut S,
    revision: &Oid,
    path: &str,
    lines: Option<[u32; 2]>,
    limits: BlameLimits,
) -> Result<Vec<BlameHunk<Oid>>> {
    let mut history = FileHistory { source, path };
    match exo_diff::blame(&mut history, *revision, lines, limits) {
        Ok(hunks) => Ok(hunks),
        Err(BlameError::NotFound) => Err(Error::NotFound(format!(
            "no file {path} at commit {revision}"
        ))),
        Err(BlameError::BadSpan) => {
            let [first, last] = lines.unwrap_or([0, 0]);
            Err(Error::invalid(
                "lines",
                format!(
                    "[{first}, {last}] is not a span: lines count from 1 and first must not be after last"
                ),
            ))
        }
        Err(BlameError::PastEnd { total }) => {
            let first = match lines {
                Some([first, _]) => first,
                None => 0,
            };
            Err(Error::invalid(
                "lines",
                format!("line {first} is past the end of {path}, which has {total} lines"),
            ))
        }
        Err(BlameError::Binary) => Err(Error::Internal(format!(
            "blame {path} at {revision}: a version of the file is binary"
        ))),
        Err(BlameError::Internal) => Err(Error::Internal(format!(
            "blame {path} at {revision}: the walk failed"
        ))),
        Err(BlameError::History(e)) => Err(e),
    }
}

/// For each line of the file `query.path` as of `query.until` (default: the indexed
/// head), the commit that last changed it, in line order; at most `query.limit` runs.
/// `query.lines` limits the answer to a span. No rename following.
pub fn blame<S: Source>(view: &mut View<'_, S>, query: &HistoryQuery) -> Result<Vec<BlameSpan>> {
    let path = match query.path.as_deref() {
        Some(path) => path,
        None => {
            return Err(Error::invalid(
                "path",
                String::from("blame needs the path of one file"),
            ));
        }
    };
    let revision = match query.until {
        Some(until) => until,
        None => match view.index.head() {
            Some(head) => head,
            None => {
                return Err(Error::NotIndexed(format!(
                    "{} has no indexed commit",
                    view.repo_id
                )));
            }
        },
    };
    let hunks = blame_hunks(
        view.source,
        &revision,
        path,
        query.lines,
        BlameLimits::DEFAULT,
    )?;
    let mut commits: HashMap<Oid, Commit> = HashMap::new();
    let mut out = Vec::new();
    for hunk in &hunks {
        if out.len() >= query.limit {
            break;
        }
        let found = match commits.get(&hunk.commit) {
            Some(found) => found.clone(),
            None => {
                let found = commit(view, &hunk.commit, query.detailed)?;
                commits.insert(hunk.commit, found.clone());
                found
            }
        };
        out.push(BlameSpan {
            lines: hunk.lines,
            commit: found,
            cut: hunk.cut,
        });
    }
    Ok(out)
}
