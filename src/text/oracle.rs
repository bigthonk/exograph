//! The brute-force oracle: what code search must find, computed without the index.
//!
//! It lists a commit's tree from git, reads every file content, and tries the pattern
//! on every line. Nothing here touches a shard, the trigram planner or the fast paths
//! of the verifier, so agreeing with it is evidence and not a tautology. The tests use
//! it, and so will the evaluation harness (KICKOFF.md, session 2, tier 1).

use crate::error::Result;
use crate::git::Mirror;
use crate::text::{Pattern, classify};
use crate::util::{Oid, PathGlob};

/// Every `(path, line)` at which `pattern` matches in the tree of `commit`, sorted by
/// path and then line. Lines are 1-based.
///
/// A file is searched when it is text as the indexer defines it ([`classify`] with
/// `max_text_bytes`). It matches when every expression of the pattern matches one of
/// its lines; its matching lines are those on which any expression matches. `path`
/// limits the search as the `path` filter of `search` does.
pub fn oracle(
    mirror: &Mirror,
    commit: &Oid,
    pattern: &Pattern,
    path: Option<&str>,
    max_text_bytes: u64,
) -> Result<Vec<(String, u32)>> {
    let regexes = pattern.regexes()?;
    let glob = path.map(PathGlob::new);
    let mut out = Vec::new();
    for entry in mirror.tree(commit)?.entries {
        if glob.as_ref().is_some_and(|glob| !glob.matches(&entry.path)) {
            continue;
        }
        if mirror.blob_size(&entry.oid)? > max_text_bytes {
            continue;
        }
        let bytes = mirror.blob(&entry.oid)?;
        if classify(&bytes, max_text_bytes).is_some() {
            continue;
        }
        let Ok(text) = std::str::from_utf8(&bytes) else {
            continue;
        };
        let mut seen = vec![false; regexes.len()];
        let mut lines = Vec::new();
        for (index, line) in text.lines().enumerate() {
            let mut any = false;
            for (i, re) in regexes.iter().enumerate() {
                if re.is_match(line) {
                    seen[i] = true;
                    any = true;
                }
            }
            if any {
                lines.push(u32::try_from(index + 1).unwrap_or(u32::MAX));
            }
        }
        if seen.iter().all(|s| *s) {
            out.extend(lines.into_iter().map(|line| (entry.path.clone(), line)));
        }
    }
    out.sort();
    Ok(out)
}
