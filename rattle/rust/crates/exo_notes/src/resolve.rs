//! Resolving the target of a wiki-link to a note of one vault: the reference's
//! `Resolver` (`src/vault/index.rs`).
//!
//! A target names a note by, in this order: its vault path; its vault path without
//! `.md`; its title; its file name without `.md`. Where several notes share a title or
//! a file name, the first in path order is meant. A target with a `#heading` that names
//! nothing is tried again without it.

use std::collections::BTreeMap;

use exo_vault::Layer;
use exo_vault::parse::file_stem;

/// The notes of one vault by path, title and file name. Notes are numbered in the
/// order they are added, which must be path order.
#[derive(Clone, Debug, Default)]
pub struct Resolver {
    paths: Vec<String>,
    layers: Vec<Layer>,
    by_path: BTreeMap<String, usize>,
    by_title: BTreeMap<String, Vec<usize>>,
    by_stem: BTreeMap<String, Vec<usize>>,
}

fn strip_lead(target: &str) -> &str {
    let target = target.trim();
    let target = match target.strip_prefix("./") {
        Some(rest) => rest,
        None => target,
    };
    match target.strip_prefix('/') {
        Some(rest) => rest,
        None => target,
    }
}

/// The part of a target before its first `#`, trimmed, when there is a `#` and
/// something before it.
fn before_heading(target: &str) -> Option<&str> {
    match target.split_once('#') {
        Some((before, _)) => {
            let before = before.trim();
            if before.is_empty() {
                None
            } else {
                Some(before)
            }
        }
        None => None,
    }
}

impl Resolver {
    pub fn new() -> Resolver {
        Resolver::default()
    }

    /// Adds a note. Notes must be added in path order.
    pub fn add(&mut self, path: &str, title: &str) -> usize {
        let i = self.paths.len();
        self.paths.push(path.to_string());
        self.layers.push(Layer::of_path(path));
        self.by_path.insert(path.to_string(), i);
        match self.by_title.get_mut(title) {
            Some(list) => list.push(i),
            None => {
                self.by_title.insert(title.to_string(), vec![i]);
            }
        }
        let stem = file_stem(path);
        match self.by_stem.get_mut(stem) {
            Some(list) => list.push(i),
            None => {
                self.by_stem.insert(stem.to_string(), vec![i]);
            }
        }
        i
    }

    pub fn len(&self) -> usize {
        self.paths.len()
    }

    pub fn is_empty(&self) -> bool {
        self.paths.is_empty()
    }

    pub fn path(&self, i: usize) -> &str {
        match self.paths.get(i) {
            Some(p) => p,
            None => "",
        }
    }

    pub fn layer(&self, i: usize) -> Layer {
        match self.layers.get(i) {
            Some(l) => *l,
            None => Layer::Derived,
        }
    }

    pub fn by_path(&self, path: &str) -> Option<usize> {
        self.by_path.get(path).copied()
    }

    /// Every note with this title, in path order.
    pub fn titled(&self, title: &str) -> &[usize] {
        match self.by_title.get(title) {
            Some(list) => list,
            None => &[],
        }
    }

    /// Every note whose title is `title` when case is ignored, in path order.
    pub fn titled_ignoring_case(&self, title: &str) -> Vec<usize> {
        let wanted = title.to_lowercase();
        let mut found: Vec<usize> = Vec::new();
        for (known, notes) in &self.by_title {
            if known.to_lowercase() == wanted {
                for i in notes {
                    found.push(*i);
                }
            }
        }
        found.sort();
        found
    }

    fn accepts(&self, i: usize, sources_only: bool) -> bool {
        !sources_only || self.layer(i) == Layer::Source
    }

    fn first(&self, list: Option<&Vec<usize>>, sources_only: bool) -> Option<usize> {
        match list {
            Some(list) => {
                for i in list {
                    if self.accepts(*i, sources_only) {
                        return Some(*i);
                    }
                }
                None
            }
            None => None,
        }
    }

    fn find(&self, target: &str, sources_only: bool) -> Option<usize> {
        if let Some(i) = self.by_path.get(target) {
            if self.accepts(*i, sources_only) {
                return Some(*i);
            }
        }
        let with_md = format!("{target}.md");
        if let Some(i) = self.by_path.get(with_md.as_str()) {
            if self.accepts(*i, sources_only) {
                return Some(*i);
            }
        }
        if let Some(i) = self.first(self.by_title.get(target), sources_only) {
            return Some(i);
        }
        self.first(self.by_stem.get(target), sources_only)
    }

    fn attempt_all(&self, t: &str) -> Vec<usize> {
        if let Some(i) = self.by_path.get(t) {
            return vec![*i];
        }
        let with_md = format!("{t}.md");
        if let Some(i) = self.by_path.get(with_md.as_str()) {
            return vec![*i];
        }
        match self.by_title.get(t) {
            Some(list) => list.clone(),
            None => match self.by_stem.get(t) {
                Some(list) => list.clone(),
                None => Vec::new(),
            },
        }
    }

    /// Every note a target could name, by the first of the four ways that names any:
    /// one note for a path, every note of that title or file name otherwise, in path
    /// order.
    pub fn candidates(&self, target: &str) -> Vec<usize> {
        let target = strip_lead(target);
        let found = self.attempt_all(target);
        if !found.is_empty() {
            return found;
        }
        match before_heading(target) {
            Some(before) => self.attempt_all(before),
            None => Vec::new(),
        }
    }

    fn attempt(&self, t: &str, prefer_sources: bool) -> Option<usize> {
        if prefer_sources {
            if let Some(i) = self.find(t, true) {
                return Some(i);
            }
        }
        self.find(t, false)
    }

    /// The note a target names. With `prefer_sources`, as for a `src:` citation, a note
    /// under `sources/` is preferred over a derived note of the same name.
    pub fn resolve(&self, target: &str, prefer_sources: bool) -> Option<usize> {
        let target = strip_lead(target);
        if let Some(i) = self.attempt(target, prefer_sources) {
            return Some(i);
        }
        match before_heading(target) {
            Some(before) => self.attempt(before, prefer_sources),
            None => None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn resolver() -> Resolver {
        let mut r = Resolver::new();
        for (path, title) in [
            ("notes/pricing-review.md", "Pricing review"),
            ("notes/standup.md", "Standup"),
            ("people/sam.md", "Sam Field"),
            ("projects/pricing.md", "Pricing"),
            ("projects/standup.md", "Standup"),
            ("sources/reviews/pricing-review.md", "Pricing review"),
            ("sources/sam.md", "Interview with Sam"),
        ] {
            r.add(path, title);
        }
        r
    }

    // Ported: `targets_resolve_by_path_then_title_then_file_name`.
    #[test]
    fn targets_resolve_by_path_then_title_then_file_name() {
        let r = resolver();
        let path = |target: &str, sources: bool| r.resolve(target, sources).map(|i| r.path(i));
        assert_eq!(
            path("projects/pricing.md", false),
            Some("projects/pricing.md")
        );
        assert_eq!(path("projects/pricing", false), Some("projects/pricing.md"));
        assert_eq!(
            path("./projects/pricing.md", false),
            Some("projects/pricing.md")
        );
        assert_eq!(
            path("/projects/pricing.md", false),
            Some("projects/pricing.md")
        );
        assert_eq!(path("  Pricing  ", false), Some("projects/pricing.md"));
        assert_eq!(path("Sam Field", false), Some("people/sam.md"));
        assert_eq!(path("pricing", false), Some("projects/pricing.md"));
        assert_eq!(
            path("sam", false),
            Some("people/sam.md"),
            "the first in path order"
        );
        assert_eq!(path("Standup", false), Some("notes/standup.md"));
        assert_eq!(r.titled("Standup").len(), 2);
        assert_eq!(r.titled("Nothing"), [] as [usize; 0]);
        assert_eq!(
            path("Pricing#Open questions", false),
            Some("projects/pricing.md")
        );
        assert_eq!(
            path("projects/pricing.md#L3", false),
            Some("projects/pricing.md")
        );
        for nothing in [
            "",
            "   ",
            "#Heading",
            "pricing.md",
            "Projects/pricing.md",
            "pricing review",
        ] {
            assert_eq!(path(nothing, false), None, "{nothing:?}");
        }
    }

    // Ported: `a_citation_prefers_a_note_under_sources`.
    #[test]
    fn a_citation_prefers_a_note_under_sources() {
        let r = resolver();
        let path = |target: &str, sources: bool| r.resolve(target, sources).map(|i| r.path(i));
        assert_eq!(
            path("Pricing review", false),
            Some("notes/pricing-review.md")
        );
        assert_eq!(
            path("Pricing review", true),
            Some("sources/reviews/pricing-review.md")
        );
        assert_eq!(
            path("pricing-review", true),
            Some("sources/reviews/pricing-review.md")
        );
        assert_eq!(path("sam", true), Some("sources/sam.md"));
        let derived = r.resolve("Standup", true).unwrap();
        assert_eq!(r.path(derived), "notes/standup.md");
        assert_eq!(r.layer(derived), Layer::Derived);
        assert_eq!(
            path("notes/pricing-review.md", true),
            Some("notes/pricing-review.md")
        );
        assert_eq!(
            r.by_path("sources/sam.md").map(|i| r.layer(i)),
            Some(Layer::Source)
        );
    }

    #[test]
    fn candidates_are_every_note_a_name_could_mean() {
        let r = resolver();
        assert_eq!(r.candidates("Standup"), [1, 4]);
        assert_eq!(r.candidates("notes/standup"), [1]);
        assert_eq!(r.candidates("sam"), [2, 6]);
        assert_eq!(r.candidates("Standup#^abc"), [1, 4]);
        assert_eq!(r.candidates("#x"), [] as [usize; 0]);
        assert_eq!(r.titled_ignoring_case("standup"), [1, 4]);
        assert_eq!(r.titled_ignoring_case("PRICING"), [3]);
    }
}
