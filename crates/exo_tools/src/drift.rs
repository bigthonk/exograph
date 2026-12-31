//! Drift of `code://` anchors (contract 4.3): the target at the pinned commit against
//! the same path at the indexed head of the repository's first tracked ref. A port of
//! the reference's `src/vault/drift.rs` over [`RepoView`]; the note side (what an
//! anchor's parts are, the states, the comparisons of bytes) is `exo_notes::drift`.
//!
//! The reference checks every anchor when it indexes the vaults and stores the
//! answer; a session reads the stored answer for a note that did not change and checks
//! a changed note's anchors on the spot. Here nothing is stored: a session checks an
//! anchor when a tool first serves it and keeps the answer for as long as the
//! repository's indexed head stays the one it was checked against. After a sync the
//! two give the same answers; they part only where the reference's stored answers are
//! older than its repository index, which its own next sync mends.
//!
//! A target that is missing is never an error: that is `unresolved` or `gone`. Neither
//! is a mirror that cannot be read.

use std::collections::BTreeMap;
use std::path::Path;

use exo_code::BlobSource;
use exo_config::Config;
use exo_git::Oid;
use exo_notes::drift::{Drift, DriftBasis, DriftState, Spans, Target, line_span, symbol_bytes};
use exo_notes::out::AnchorAt;
use exo_vault::Fragment;

use crate::store::{RepoView, Views};

/// Answers a session keeps before the cache is emptied.
const CACHE_ENTRIES: usize = 200_000;
/// Symbol tables a call keeps before they are emptied.
const SPAN_ENTRIES: usize = 512;

/// The checks of a session: per anchor target, the default head of its repository
/// when it was checked (`None`: the repository could not be opened) and the answer.
#[derive(Default)]
pub struct DriftCache {
    checked: BTreeMap<Target, (Option<Oid>, Drift)>,
}

impl DriftCache {
    pub fn new() -> DriftCache {
        DriftCache::default()
    }
}

/// Something of the repository could not be read: the anchor is `unresolved`.
struct Unreadable;

type Check<T> = core::result::Result<T, Unreadable>;

fn git<T>(result: core::result::Result<T, exo_git::Error>) -> Check<T> {
    match result {
        Ok(value) => Ok(value),
        Err(_) => Err(Unreadable),
    }
}

fn blob<T>(result: core::result::Result<T, String>) -> Check<T> {
    match result {
        Ok(value) => Ok(value),
        Err(_) => Err(Unreadable),
    }
}

/// The full id of a pinned commit, if the mirror holds that commit.
fn resolve_commit(view: &mut RepoView, written: &str) -> Option<Oid> {
    match Oid::from_hex(written) {
        Some(oid) => {
            if view.git.repo.has_commit(&oid) {
                Some(oid)
            } else {
                None
            }
        }
        // An abbreviation of 7 or more digits, accepted when reading.
        None => view.git.repo.resolve_rev(written).ok(),
    }
}

/// The file at `path` in a commit's tree, as the reference's `entry_at` finds it:
/// `None` when the path is absent, or names a directory or a submodule. Empty
/// segments of the path are passed over.
fn file_at(view: &mut RepoView, commit: &Oid, path: &str) -> Check<Option<exo_git::TreeEntry>> {
    let mut clean = String::with_capacity(path.len());
    for segment in path.split('/') {
        if segment.is_empty() {
            continue;
        }
        if !clean.is_empty() {
            clean.push('/');
        }
        clean.push_str(segment);
    }
    if clean.is_empty() {
        return Ok(None);
    }
    match git(view.git.repo.entry_at(commit, clean.as_bytes()))? {
        Some(entry) => {
            if entry.is_tree() || entry.is_gitlink() {
                Ok(None)
            } else {
                Ok(Some(entry))
            }
        }
        None => Ok(None),
    }
}

fn same(unchanged: bool) -> DriftState {
    if unchanged {
        DriftState::None
    } else {
        DriftState::Changed
    }
}

/// Checks anchors against the repositories of a root.
pub struct DriftEngine<'a> {
    root_dir: &'a Path,
    config: &'a Config,
    views: &'a mut Views,
    cache: &'a mut DriftCache,
    /// The symbols of contents parsed in this call, by (repository, content, path);
    /// `None` for a content that cannot be parsed.
    spans: BTreeMap<(String, Oid, String), Option<Spans>>,
}

impl<'a> DriftEngine<'a> {
    pub fn new(
        root_dir: &'a Path,
        config: &'a Config,
        views: &'a mut Views,
        cache: &'a mut DriftCache,
    ) -> DriftEngine<'a> {
        DriftEngine {
            root_dir,
            config,
            views,
            cache,
            spans: BTreeMap::new(),
        }
    }

    /// The drift of an anchor a note query returned.
    pub fn of(&mut self, anchor: &AnchorAt) -> Drift {
        self.check(&Target::of_anchor(anchor))
    }

    /// Checks one anchor.
    pub fn check(&mut self, target: &Target) -> Drift {
        if !target.repo_known {
            return target.unresolved(None);
        }
        // Not configured, not fetched, not indexed yet, or not readable: no view.
        let head = match self.views.repo(self.root_dir, self.config, &target.repo) {
            Ok(view) => match view.heads.first() {
                Some(head) => Some(head.commit),
                None => None,
            },
            Err(_) => None,
        };
        if let Some((seen, drift)) = self.cache.checked.get(target) {
            if *seen == head {
                return drift.clone();
            }
        }
        let drift = match head {
            Some(head) => match self.compare(target, head) {
                Ok(drift) => drift,
                Err(Unreadable) => target.unresolved(None),
            },
            None => target.unresolved(None),
        };
        if self.cache.checked.len() >= CACHE_ENTRIES {
            self.cache.checked.clear();
        }
        self.cache
            .checked
            .insert(target.clone(), (head, drift.clone()));
        drift
    }

    /// The symbols of a file content, or `None` when it cannot be parsed: no parser, a
    /// failed parse, or a content over `max_bytes`.
    fn spans(
        &mut self,
        repo_id: &str,
        oid: &Oid,
        path: &str,
        max_bytes: u64,
    ) -> Check<Option<Spans>> {
        let key = (repo_id.to_string(), *oid, path.to_string());
        if let Some(spans) = self.spans.get(&key) {
            return Ok(spans.clone());
        }
        let view = match self.views.repo(self.root_dir, self.config, repo_id) {
            Ok(view) => view,
            Err(_) => return Err(Unreadable),
        };
        let spans = if blob(view.git.size(oid))? > max_bytes {
            None
        } else {
            let bytes = blob(view.git.read(oid))?;
            match exo_code::detect_lang(path, &bytes) {
                Some(lang) => match exo_syntax::extract(lang.name(), &bytes) {
                    Ok(extracted) => {
                        let mut spans: Spans = Vec::with_capacity(extracted.syms.len());
                        for sym in extracted.syms {
                            spans.push((sym.qname, sym.start_byte, sym.end_byte));
                        }
                        Some(spans)
                    }
                    Err(_) => None,
                },
                None => None,
            }
        };
        if self.spans.len() >= SPAN_ENTRIES {
            self.spans.clear();
        }
        self.spans.insert(key, spans.clone());
        Ok(spans)
    }

    fn compare(&mut self, target: &Target, head: Oid) -> Check<Drift> {
        let basis = target.natural_basis();
        let head_hex = head.to_hex();
        let max_bytes = self.config.max_text_bytes;
        let view = match self.views.repo(self.root_dir, self.config, &target.repo) {
            Ok(view) => view,
            Err(_) => return Err(Unreadable),
        };
        let pinned = match resolve_commit(view, &target.commit) {
            Some(pinned) => pinned,
            None => return Ok(target.unresolved(Some(head_hex))),
        };
        let pinned_hex = pinned.to_hex();
        let done = |state: DriftState, basis: DriftBasis| Drift {
            state,
            basis,
            head: Some(head_hex.clone()),
            commit: Some(pinned_hex.clone()),
        };

        if target.path.is_empty() {
            // A whole commit: the tree it names against the tree at the head.
            let unchanged = if pinned == head {
                true
            } else {
                git(view.git.repo.commit(&pinned))?.tree == git(view.git.repo.commit(&head))?.tree
            };
            return Ok(done(same(unchanged), DriftBasis::Blob));
        }
        let old = file_at(view, &pinned, &target.path)?;
        let new = match file_at(view, &head, &target.path)? {
            Some(new) => new,
            None => return Ok(done(DriftState::Gone, basis)),
        };
        let whole_file = same(match &old {
            Some(old) => old.oid == new.oid,
            None => false,
        });
        match target.parsed_fragment() {
            None => Ok(done(whole_file, DriftBasis::Blob)),
            Some(Fragment::Lines(first, last)) => {
                let old = match old {
                    Some(old) => old,
                    None => return Ok(done(DriftState::Changed, DriftBasis::Lines)),
                };
                if old.oid == new.oid {
                    return Ok(done(DriftState::None, DriftBasis::Lines));
                }
                // A content too large to index is not read for a comparison either.
                if blob(view.git.size(&old.oid))? > max_bytes
                    || blob(view.git.size(&new.oid))? > max_bytes
                {
                    return Ok(done(DriftState::Changed, DriftBasis::Blob));
                }
                let old_bytes = blob(view.git.read(&old.oid))?;
                let new_bytes = blob(view.git.read(&new.oid))?;
                let unchanged =
                    line_span(&old_bytes, first, last) == line_span(&new_bytes, first, last);
                Ok(done(same(unchanged), DriftBasis::Lines))
            }
            Some(Fragment::Symbol(qname)) => {
                let repo_id = target.repo.as_str();
                let new_spans = self.spans(repo_id, &new.oid, &target.path, max_bytes)?;
                let old_spans = match &old {
                    Some(old) => self.spans(repo_id, &old.oid, &target.path, max_bytes)?,
                    None => None,
                };
                let new_spans = match new_spans {
                    Some(spans) => spans,
                    None => return Ok(done(whole_file, DriftBasis::Blob)),
                };
                if old.is_some() && old_spans.is_none() {
                    return Ok(done(whole_file, DriftBasis::Blob));
                }
                let view = match self.views.repo(self.root_dir, self.config, repo_id) {
                    Ok(view) => view,
                    Err(_) => return Err(Unreadable),
                };
                let new_bytes = blob(view.git.read(&new.oid))?;
                let new_symbol = match symbol_bytes(&new_bytes, &new_spans, &qname) {
                    Some(bytes) => bytes,
                    None => return Ok(done(DriftState::Gone, DriftBasis::Symbol)),
                };
                let (old, old_spans) = match (old, old_spans) {
                    (Some(old), Some(old_spans)) => (old, old_spans),
                    // The path did not exist at the pinned commit.
                    _ => return Ok(done(DriftState::Changed, DriftBasis::Symbol)),
                };
                let old_bytes = blob(view.git.read(&old.oid))?;
                let unchanged = symbol_bytes(&old_bytes, &old_spans, &qname) == Some(new_symbol);
                Ok(done(same(unchanged), DriftBasis::Symbol))
            }
        }
    }
}

/// How many of these anchors have drifted: every state but `none`.
pub fn drifted(engine: &mut DriftEngine<'_>, targets: &[Target]) -> u64 {
    let mut count = 0u64;
    for target in targets {
        if engine.check(target).state != DriftState::None {
            count = count.saturating_add(1);
        }
    }
    count
}

/// `Drift` of the contract: the anchor as written, the line of the note that holds
/// it, the state, the basis, and the head it was checked against when there is one.
pub fn drift_json(anchor: &AnchorAt, drift: &Drift) -> exo_json::Value {
    let mut out = exo_json::ObjectBuilder::new()
        .field("anchor", anchor.anchor.as_str())
        .field("line", anchor.line)
        .field("drift", drift.state.as_str())
        .field("basis", drift.basis.as_str());
    if let Some(head) = &drift.head {
        out = out.field("head", head.as_str());
    }
    out.build()
}
