//! The note a call names (contract 7.6): the reference's `Env::named` and
//! `Env::named_in`, over a snapshot.
//!
//! A name is a vault path, with or without `.md`, or a title; when no title matches
//! exactly, a title that differs only in case. Only vaults the caller may read are
//! looked in, so a vault outside the reach holds nothing: the answer is `not_found`
//! with the words a vault that does not exist gets, and an ambiguity counts and lists
//! only what the caller may read.

use crate::build::MAX_NOTE_BYTES;
use crate::error::{Error, Result};
use crate::gate::{Gate, VNote, VVault};
use crate::resolve::Resolver;

/// The notes of one visible vault with the resolver over them: an index of the
/// resolver is an index of `notes`.
pub(crate) struct Book<'g> {
    pub resolver: Resolver,
    pub notes: Vec<VNote<'g>>,
}

pub(crate) fn book<'g>(vault: &VVault<'g>) -> Book<'g> {
    let notes = vault.notes();
    let mut resolver = Resolver::new();
    for note in &notes {
        resolver.add(note.path(), note.title());
    }
    Book { resolver, notes }
}

/// True for a clean vault path to a `.md` file outside every dot-directory: what the
/// reference's `note_file` takes before it looks at the file system.
pub fn is_note_path(path: &str) -> bool {
    if path.is_empty() || !path.ends_with(".md") || path.contains('\\') || path.contains('\0') {
        return false;
    }
    let mut segments: Vec<&str> = Vec::new();
    for segment in path.split('/') {
        segments.push(segment);
    }
    for (i, segment) in segments.iter().enumerate() {
        if segment.is_empty() || *segment == "." || *segment == ".." {
            return false;
        }
        if i + 1 < segments.len() && segment.starts_with('.') {
            return false;
        }
    }
    true
}

/// The note a name means in one vault. `Ok(None)` when it means none; `ambiguous`
/// when a title names several notes.
fn named_in<'g>(vault: &VVault<'g>, name: &str) -> Result<Option<VNote<'g>>> {
    if is_note_path(name) {
        if let Some(note) = vault.note_at(name) {
            return Ok(Some(note));
        }
    }
    let with_md = format!("{name}.md");
    if is_note_path(&with_md) {
        if let Some(note) = vault.note_at(&with_md) {
            return Ok(Some(note));
        }
    }
    let book = book(vault);
    let exact = book.resolver.titled(name);
    let loose;
    let titled: &[usize] = if exact.is_empty() {
        loose = book.resolver.titled_ignoring_case(name);
        &loose
    } else {
        exact
    };
    if titled.is_empty() {
        return Ok(None);
    }
    if titled.len() == 1 {
        return Ok(book.notes.get(titled[0]).copied());
    }
    let mut candidates = Vec::with_capacity(titled.len());
    for i in titled {
        if let Some(note) = book.notes.get(*i) {
            candidates.push(note.loc());
        }
    }
    Err(Error::Ambiguous {
        message: format!("{} notes have the title {name:?}", titled.len()),
        candidates,
    })
}

/// The note a `read` or `links` call names: in `vault` when it is given, else in
/// every vault the caller may read. A name that means a note in exactly one vault
/// resolves there; in several it is `ambiguous`.
pub fn named<'g>(gate: &'g Gate<'g>, vault: Option<&str>, name: &str) -> Result<VNote<'g>> {
    let name = name.trim();
    let vaults: Vec<VVault<'g>> = match vault {
        Some(vault) => match gate.vault(vault) {
            Some(v) => vec![v],
            None => Vec::new(),
        },
        None => gate.vaults(),
    };
    let mut found: Vec<VNote<'g>> = Vec::new();
    for v in &vaults {
        if let Some(note) = named_in(v, name)? {
            found.push(note);
        }
    }
    if found.is_empty() {
        // A note over the size limit is not served, and the answer says why.
        let with_md = format!("{name}.md");
        for v in &vaults {
            let big = (is_note_path(name) && v.is_oversize(name))
                || (is_note_path(&with_md) && v.is_oversize(&with_md));
            if big {
                return Err(Error::NotFound(format!(
                    "the note {name:?} in vault {} is larger than {} MiB, the most the server reads: it is not indexed or served (status counts it under vault.skipped.oversize)",
                    v.name(),
                    MAX_NOTE_BYTES / (1024 * 1024)
                )));
            }
        }
        return Err(Error::NotFound(match vault {
            Some(vault) => format!(
                "no note in vault {vault} has the path or the title {name:?} (a title is matched whole, with case ignored only when no title matches exactly; frontmatter aliases are not looked at)"
            ),
            None => format!(
                "no note has the path or the title {name:?} (a title is matched whole, with case ignored only when no title matches exactly; frontmatter aliases are not looked at)"
            ),
        }));
    }
    if found.len() == 1 {
        return Ok(found[0]);
    }
    let mut candidates = Vec::with_capacity(found.len());
    for note in &found {
        candidates.push(note.loc());
    }
    Err(Error::Ambiguous {
        message: format!(
            "{} vaults hold a note named {name:?}: give vault to choose one",
            found.len()
        ),
        candidates,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn note_paths() {
        for ok in ["a.md", "a/b.md", "a/.b.md", "sources/x y.md", "ä/ö.md"] {
            assert!(is_note_path(ok), "{ok:?}");
        }
        for no in [
            "", "a", "a.txt", "/a.md", "a//b.md", "./a.md", "a/../b.md", ".git/a.md",
            "a/.cache/b.md", "a\\b.md", "a\0.md", "a/",
        ] {
            assert!(!is_note_path(no), "{no:?}");
        }
    }
}
