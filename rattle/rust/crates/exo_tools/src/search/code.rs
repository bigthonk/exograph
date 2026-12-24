//! Scope `code`: the matching lines of one repository at one commit, through
//! `exo_search`.
//!
//! At the head of a tracked ref the index `sync` wrote answers. At any other commit
//! (`as_of`) the commit's tree is indexed in memory for the call, on top of the index of
//! the head: records and trigrams of contents the head has are taken from it, the rest
//! is read from git (records through the facts cache), and there is no graph, so hits
//! carry no `refs` and no `tier`, as in the reference.

use std::path::Path;

use exo_code::Options;
use exo_git::Oid;
use exo_json::{ObjectBuilder, Value};
use exo_search::{CodeIndex, CodeQuery, Found, Matcher, SearchStats};
use exo_text::index::TrigramIndex;
use exo_text::rank::{CodeSearch, Ranked};
use exo_text::store::MemSource;

use super::Plan;
use crate::err::{self, Result};
use crate::store::{self, ReadOnlyCache, RepoView};

/// Where a search read its files from.
enum At {
    /// The index of this tracked head, which had this commit when it was searched.
    Head(usize, Oid),
    /// An index made for the call.
    Memory(Box<CodeIndex<MemSource>>),
}

/// What a search keeps, besides its matches, to build the hits of a page later.
pub(crate) struct Run {
    at: At,
    blobs: Vec<Oid>,
    commit: Oid,
    stats: SearchStats,
}

fn git_error(error: &exo_git::Error) -> exo_mcp::ToolError {
    match error {
        // A tree too large to list (a "git bomb") is not searched, and says so.
        exo_git::Error::TooLarge(m) => err::not_indexed(m),
        exo_git::Error::Limit(m) => err::not_indexed(m),
        other => err::git(other),
    }
}

/// The index of a commit that is the head of no tracked ref, made on top of the index
/// of `head`: most contents of two commits of one repository are the same, and a
/// content is a function of its id, so only what `head` lacks is read from git.
fn commit_index(
    root_dir: &Path,
    view: &mut RepoView,
    head: usize,
    commit: Oid,
) -> Result<CodeIndex<MemSource>> {
    let (previous, known, present) = {
        let (index, _) = view.code_parts(head)?;
        let known = match index.text.merged() {
            Ok(bytes) => bytes,
            Err(e) => {
                return Err(err::internal(&format!(
                    "the text index could not be read: {e:?}"
                )));
            }
        };
        (index.inputs.clone(), known, index.text.docs().to_vec())
    };
    let dir = store::repo_dir(root_dir, &view.repo_id);
    let mut cache = ReadOnlyCache {
        inner: exo_code::CacheDir::new(&store::facts_dir(&dir)),
    };
    let options = Options {
        max_text_bytes: view.max_text_bytes,
    };
    let indexed =
        match exo_code::index_commit(&mut view.git.repo, &commit, previous, &mut cache, &options) {
            Ok(indexed) => indexed,
            Err(exo_code::Error::Git(e)) => return Err(git_error(&e)),
        };
    let inputs = indexed.indexed.inputs;
    let (batch, _) = exo_search::text_batch(&present, &inputs, &mut view.git);
    let mut files = vec![known];
    if !batch.is_empty() {
        match batch.encode() {
            Ok(bytes) => files.push(bytes),
            Err(e) => {
                return Err(err::internal(&format!(
                    "the text of {commit} could not be indexed: {e:?}"
                )));
            }
        }
    }
    let text = match TrigramIndex::from_files(&files) {
        Ok(text) => text,
        Err(e) => {
            return Err(err::internal(&format!(
                "the text of {commit} could not be indexed: {e:?}"
            )));
        }
    };
    Ok(CodeIndex {
        repo: view.repo_id.clone(),
        commit,
        inputs,
        graph: None,
        text,
    })
}

/// Every verified match of the call's pattern in `view` at `as_of`, or at the head.
pub(crate) fn collect(
    root_dir: &Path,
    view: &mut RepoView,
    head: usize,
    plan: &Plan,
    matcher: &Matcher,
    as_of: Option<Oid>,
) -> Result<(Run, CodeSearch)> {
    let head_commit = match view.heads.get(head) {
        Some(h) => h.commit,
        None => return Err(err::internal("no such head")),
    };
    let commit = match as_of {
        Some(commit) => commit,
        None => head_commit,
    };
    // The tree is indexed when the commit is the head of a tracked ref.
    let mut tracked: Option<usize> = None;
    if commit == head_commit {
        tracked = Some(head);
    } else {
        for (i, h) in view.heads.iter().enumerate() {
            if h.commit == commit {
                tracked = Some(i);
                break;
            }
        }
    }
    let query = CodeQuery {
        pattern: plan.pattern.clone(),
        path: plan.path.clone(),
        langs: plan.langs.clone(),
        kinds: plan.kinds.clone(),
    };
    let (found, at) = match tracked {
        Some(h) => {
            let (index, git) = view.code_parts(h)?;
            match exo_search::collect(index, git, &query, matcher) {
                Ok(found) => (found, At::Head(h, commit)),
                Err(e) => return Err(err::search(&e)),
            }
        }
        None => {
            let mut index = commit_index(root_dir, view, head, commit)?;
            match exo_search::collect(&mut index, &mut view.git, &query, matcher) {
                Ok(found) => (found, At::Memory(Box::new(index))),
                Err(e) => return Err(err::search(&e)),
            }
        }
    };
    let Found {
        search,
        blobs,
        commit,
        stats,
    } = found;
    Ok((
        Run {
            at,
            blobs,
            commit,
            stats,
        },
        search,
    ))
}

/// The hits of `page`, which is in the order of the answer, of one search.
pub(crate) fn hits(
    view: &mut RepoView,
    run: Run,
    search: CodeSearch,
    page: &[Ranked],
    detailed: bool,
) -> Result<Vec<exo_search::Hit>> {
    let Run {
        at,
        blobs,
        commit,
        stats,
    } = run;
    let found = Found {
        search,
        blobs,
        commit,
        stats,
    };
    let built = match at {
        At::Head(head, searched) => {
            // The index the search read must still be the one that is open.
            let same = match view.heads.get(head) {
                Some(h) => h.commit == searched,
                None => false,
            };
            if !same {
                return Err(err::not_indexed(
                    "the index changed under this search; make the call again",
                ));
            }
            let (index, git) = view.code_parts(head)?;
            exo_search::hits(&found, index, git, page, detailed)
        }
        At::Memory(index) => exo_search::hits(&found, &index, &mut view.git, page, detailed),
    };
    match built {
        Ok(hits) => Ok(hits),
        Err(e) => Err(err::search(&e)),
    }
}

/// One hit as the answer holds it, with `score` its place in the merged list.
pub(crate) fn hit_json(hit: &exo_search::Hit, score: f64, detailed: bool) -> Value {
    let loc = crate::out::code_loc(
        &hit.repo,
        &hit.path,
        &hit.commit,
        Some([hit.line, hit.line]),
        hit.symbol.as_deref(),
    );
    let mut out = ObjectBuilder::new()
        .field("loc", loc)
        .field("scope", "code")
        .field("score", score);
    if let Some(refs) = hit.refs {
        out = out.field("refs", refs);
    }
    if let Some(tier) = hit.tier {
        out = out.field("tier", u64::from(tier));
    }
    if detailed {
        let text = match &hit.text {
            Some(text) => text.as_str(),
            None => "",
        };
        out = out.field("text", Value::Array(vec![Value::from(text)]));
        if let Some(signature) = &hit.signature {
            out = out.field("signature", signature.as_str());
        }
    }
    out.build()
}
