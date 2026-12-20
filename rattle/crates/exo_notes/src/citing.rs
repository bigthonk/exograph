//! The notes that cite a piece of code: the reference's `notes_citing_impl` and
//! `notes_citing_repos_impl`.

use std::collections::BTreeSet;

use exo_vault::Fragment;

use crate::gate::{Gate, NoteLoc};

/// True when `path` is `at`, or lies under it; an empty `at` is the whole repository.
pub(crate) fn at_or_below(path: &str, at: &str) -> bool {
    let at = at.trim_matches('/');
    if at.is_empty() || path == at {
        return true;
    }
    match path.strip_prefix(at) {
        Some(rest) => rest.starts_with('/'),
        None => false,
    }
}

/// Observation lines whose anchors point at `repo`, at or below `path` (a file or a
/// directory; empty for the whole repository), optionally only those that overlap
/// `lines` of that file. In (vault, path, line) order, each line once.
pub fn notes_citing(
    gate: &Gate<'_>,
    repo: &str,
    path: &str,
    lines: Option<[u32; 2]>,
) -> Vec<NoteLoc> {
    let mut out: Vec<NoteLoc> = Vec::new();
    for (note, link) in gate.links_into(repo) {
        let obs = match note.obs_at(link.line) {
            Some(obs) => obs,
            None => continue,
        };
        let anchored = gate.str(link.path);
        if !at_or_below(anchored, path) {
            continue;
        }
        if let Some([first, last]) = lines {
            // A span of one file: a line-span anchor must overlap it. A symbol anchor
            // counts for the whole file, as an anchor to the file itself does.
            if anchored != path.trim_matches('/') {
                continue;
            }
            if let Some(fragment) = gate.opt(link.fragment) {
                if let Fragment::Lines(a, b) = Fragment::from_text(fragment) {
                    if b < first || a > last {
                        continue;
                    }
                }
            }
        }
        let loc = note.line_loc(obs.line, Some(gate.str(obs.line_id)));
        if out.last() != Some(&loc) {
            out.push(loc);
        }
    }
    out
}

/// Observation lines with an anchor into any of `repos` (repository ids as anchors
/// write them), each line once, in (vault, path, line) order.
pub fn notes_citing_repos(gate: &Gate<'_>, repos: &[String]) -> Vec<NoteLoc> {
    let mut wanted: BTreeSet<&str> = BTreeSet::new();
    for repo in repos {
        wanted.insert(repo.as_str());
    }
    let mut out: Vec<NoteLoc> = Vec::new();
    if wanted.is_empty() {
        return out;
    }
    for vault in gate.vaults() {
        for note in vault.notes() {
            for link in note.links() {
                if !wanted.contains(gate.str(link.repo)) {
                    continue;
                }
                let obs = match note.obs_at(link.line) {
                    Some(obs) => obs,
                    None => continue,
                };
                let loc = note.line_loc(obs.line, Some(gate.str(obs.line_id)));
                // A line with two anchors into the selection is one line.
                if out.last() != Some(&loc) {
                    out.push(loc);
                }
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paths_at_or_below() {
        assert!(at_or_below("src/a.rs", ""));
        assert!(at_or_below("src/a.rs", "/"));
        assert!(at_or_below("src/a.rs", "src"));
        assert!(at_or_below("src/a.rs", "src/"));
        assert!(at_or_below("src/a.rs", "src/a.rs"));
        assert!(!at_or_below("src/a.rs", "sr"));
        assert!(!at_or_below("src/a.rs", "src/a"));
        assert!(!at_or_below("", "src"));
    }
}
