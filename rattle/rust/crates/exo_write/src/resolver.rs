//! Which note a title names (`Resolver` of `src/vault/index.rs`), and the two questions
//! a write asks about the titles of a vault ([`Titles`]).

use std::collections::BTreeMap;

use exo_vault::Layer;
use exo_vault::parse::file_stem;

use crate::error::Result;

/// Resolves the target of a wiki-link to a note.
///
/// A target names a note by, in this order: its vault path; its vault path without
/// `.md`; its title; its file name without `.md`. Where several notes share a title or
/// a file name, the first in path order is meant. A target with a `#heading` that names
/// nothing is tried again without it.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Resolver {
    paths: Vec<String>,
    layers: Vec<Layer>,
    by_path: BTreeMap<String, usize>,
    by_title: BTreeMap<String, Vec<usize>>,
    by_stem: BTreeMap<String, Vec<usize>>,
}

fn push_at(map: &mut BTreeMap<String, Vec<usize>>, key: &str, i: usize) {
    match map.get_mut(key) {
        Some(list) => list.push(i),
        None => {
            map.insert(key.to_string(), vec![i]);
        }
    }
}

impl Resolver {
    /// Adds a note. Notes must be added in path order.
    pub fn add(&mut self, path: &str, title: &str) -> usize {
        let i = self.paths.len();
        self.paths.push(path.to_string());
        self.layers.push(Layer::of_path(path));
        self.by_path.insert(path.to_string(), i);
        push_at(&mut self.by_title, title, i);
        push_at(&mut self.by_stem, file_stem(path), i);
        i
    }

    /// The number of notes added.
    pub fn len(&self) -> usize {
        self.paths.len()
    }

    pub fn is_empty(&self) -> bool {
        self.paths.is_empty()
    }

    /// The path of note `i`, or the empty text for a number that is no note.
    pub fn path(&self, i: usize) -> &str {
        match self.paths.get(i) {
            Some(path) => path.as_str(),
            None => "",
        }
    }

    /// The layer of note `i`; `Derived` for a number that is no note.
    pub fn layer(&self, i: usize) -> Layer {
        match self.layers.get(i) {
            Some(layer) => *layer,
            None => Layer::Derived,
        }
    }

    fn accepted(&self, i: usize, sources_only: bool) -> bool {
        !sources_only || self.layer(i) == Layer::Source
    }

    fn first_of(&self, list: Option<&Vec<usize>>, sources_only: bool) -> Option<usize> {
        let list = list?;
        for i in list {
            if self.accepted(*i, sources_only) {
                return Some(*i);
            }
        }
        None
    }

    fn one_of(&self, found: Option<&usize>, sources_only: bool) -> Option<usize> {
        let i = *found?;
        if self.accepted(i, sources_only) {
            Some(i)
        } else {
            None
        }
    }

    fn find(&self, target: &str, sources_only: bool) -> Option<usize> {
        if let Some(i) = self.one_of(self.by_path.get(target), sources_only) {
            return Some(i);
        }
        let with_md = format!("{target}.md");
        if let Some(i) = self.one_of(self.by_path.get(with_md.as_str()), sources_only) {
            return Some(i);
        }
        if let Some(i) = self.first_of(self.by_title.get(target), sources_only) {
            return Some(i);
        }
        self.first_of(self.by_stem.get(target), sources_only)
    }

    fn attempt(&self, target: &str, prefer_sources: bool) -> Option<usize> {
        if prefer_sources {
            if let Some(i) = self.find(target, true) {
                return Some(i);
            }
        }
        self.find(target, false)
    }

    /// The note a target names. With `prefer_sources`, as for a `src:` citation, a note
    /// under `sources/` is preferred over a derived note of the same name.
    pub fn resolve(&self, target: &str, prefer_sources: bool) -> Option<usize> {
        let target = target.trim();
        let target = target.strip_prefix("./").unwrap_or(target);
        let target = target.strip_prefix('/').unwrap_or(target);
        if let Some(i) = self.attempt(target, prefer_sources) {
            return Some(i);
        }
        let (before, _) = target.split_once('#')?;
        let before = before.trim();
        if before.is_empty() {
            return None;
        }
        self.attempt(before, prefer_sources)
    }
}

/// What a write asks about the titles of the vault it writes to. The file system
/// answers through [`crate::fsio::FsTitles`]; [`MemTitles`] answers from a list.
pub trait Titles {
    /// The layer of the note a source title resolves to, by the rule the indexer uses
    /// for `src:` citations (a note under `sources/` first), with the note's number
    /// among the notes under `sources/` when it is one of them; `None` when it names no
    /// note.
    fn source_of(&mut self, title: &str) -> Result<Option<(Layer, Option<usize>)>>;

    /// The path of the note that links to `title` resolve to today, if any: a new note
    /// must not take that title.
    fn note_named(&mut self, title: &str) -> Result<Option<String>>;
}

/// The titles of a vault held in memory: every note as `(vault path, title)`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct MemTitles {
    sources: Resolver,
    all: Resolver,
}

impl MemTitles {
    /// The titles of `notes`, each a vault path and a title. They are sorted here, so
    /// any order is taken. A note is a source when its path is under `sources/`.
    pub fn new(notes: &[(&str, &str)]) -> MemTitles {
        let mut sorted: Vec<(&str, &str)> = notes.to_vec();
        sorted.sort();
        let mut out = MemTitles::default();
        for (path, title) in sorted {
            out.all.add(path, title);
            if path.starts_with("sources/") {
                out.sources.add(path, title);
            }
        }
        out
    }

    /// The same from two resolvers already built, the notes under `sources/` and all.
    pub fn from_resolvers(sources: Resolver, all: Resolver) -> MemTitles {
        MemTitles { sources, all }
    }
}

/// The answer of [`Titles::source_of`] from the two resolvers of a vault.
pub fn source_in(sources: &Resolver, title: &str) -> Option<(Layer, Option<usize>)> {
    match sources.resolve(title, true) {
        Some(i) => Some((Layer::Source, Some(i))),
        None => None,
    }
}

/// The answer of [`Titles::source_of`] when no note under `sources/` has the title.
pub fn other_in(all: &Resolver, title: &str) -> Option<(Layer, Option<usize>)> {
    match all.resolve(title, true) {
        Some(i) => Some((all.layer(i), None)),
        None => None,
    }
}

impl Titles for MemTitles {
    fn source_of(&mut self, title: &str) -> Result<Option<(Layer, Option<usize>)>> {
        match source_in(&self.sources, title) {
            Some(found) => Ok(Some(found)),
            None => Ok(other_in(&self.all, title)),
        }
    }

    fn note_named(&mut self, title: &str) -> Result<Option<String>> {
        match self.all.resolve(title, false) {
            Some(i) => Ok(Some(self.all.path(i).to_string())),
            None => Ok(None),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn vault() -> MemTitles {
        MemTitles::new(&[
            ("sources/reviews/pricing.md", "Pricing review"),
            ("notes/pricing-review.md", "Pricing review"),
            ("projects/derived.md", "Derived note"),
            ("a.md", "A"),
        ])
    }

    #[test]
    fn a_source_is_preferred_and_named_four_ways() {
        let mut t = vault();
        for name in [
            "Pricing review",
            "sources/reviews/pricing.md",
            "sources/reviews/pricing",
            "pricing",
            " ./sources/reviews/pricing.md ",
            "/sources/reviews/pricing",
            "Pricing review#Heading",
        ] {
            assert_eq!(
                t.source_of(name).unwrap(),
                Some((Layer::Source, Some(0))),
                "{name}"
            );
        }
        assert_eq!(
            t.source_of("Derived note").unwrap(),
            Some((Layer::Derived, None))
        );
        assert_eq!(
            t.source_of("projects/derived.md").unwrap(),
            Some((Layer::Derived, None))
        );
        assert_eq!(t.source_of("No such note").unwrap(), None);
        assert_eq!(t.source_of("#x").unwrap(), None);
    }

    #[test]
    fn a_title_names_the_first_note_in_path_order() {
        let mut t = vault();
        // Without the preference for sources, the first in path order.
        assert_eq!(
            t.note_named("Pricing review").unwrap().as_deref(),
            Some("notes/pricing-review.md")
        );
        assert_eq!(t.note_named("A").unwrap().as_deref(), Some("a.md"));
        assert_eq!(t.note_named("a").unwrap().as_deref(), Some("a.md"));
        assert_eq!(t.note_named("Nothing").unwrap(), None);
    }

    #[test]
    fn numbers_out_of_range_are_harmless() {
        let r = Resolver::default();
        assert_eq!(r.path(3), "");
        assert_eq!(r.layer(3), Layer::Derived);
        assert!(r.is_empty());
    }
}
