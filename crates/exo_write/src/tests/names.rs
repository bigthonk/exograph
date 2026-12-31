//! The names a vault's files can have, on disk: what the walk takes, what the path rule
//! (`exo_vault::path`) takes, and what a write may make, held against each other so that
//! none can change alone.

use std::collections::BTreeSet;

use exo_vault::path::is_note_path;

use crate::fsio::walk_notes;
use crate::testkit::*;
use crate::validate::check_note_path;

const VAULT: &str = "person/alex";

/// What becomes of a file.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Is {
    /// A note: indexed, and found by its path.
    Note,
    /// Left out and counted: it would be a note but for its name or its folder's.
    Counted,
    /// Not a note: another ending, or under a dot-directory.
    Other,
}

/// Paths in a vault, no two with a refused folder in common.
const PATHS: &[(&str, Is)] = &[
    ("n.md", Is::Note),
    ("m\\copy.md", Is::Counted),
    ("\\lead.md", Is::Counted),
    ("trail\\.md", Is::Counted),
    ("..\\up.md", Is::Counted),
    ("back\\folder/n.md", Is::Counted),
    ("sub/back\\folder/deep/n.md", Is::Counted),
    ("sub/m\\copy.md", Is::Counted),
    ("sources/s\\copy.md", Is::Counted),
    (" lead.md", Is::Note),
    ("trail .md", Is::Note),
    (" ", Is::Other),
    (" .md", Is::Note),
    (" lead/n.md", Is::Note),
    ("trail /n.md", Is::Note),
    ("n.md ", Is::Other),
    ("\ttab.md", Is::Note),
    ("line\nfeed.md", Is::Note),
    ("bell\u{7}.md", Is::Note),
    ("del\u{7f}.md", Is::Note),
    ("\u{a0}nbsp.md", Is::Note),
    ("bidi\u{202E}.md", Is::Note),
    ("zero\u{200B}width.md", Is::Note),
    ("-dash.md", Is::Note),
    ("CON.md", Is::Note),
    ("nul", Is::Other),
    ("NUL.md", Is::Note),
    ("a:b.md", Is::Note),
    ("a*b?.md", Is::Note),
    ("\"quoted\".md", Is::Note),
    ("caf\u{e9}.md", Is::Note),
    ("cafe\u{301}.md", Is::Note),
    (".hidden.md", Is::Note),
    (".md", Is::Note),
    ("..md", Is::Note),
    ("...md", Is::Note),
    ("sub/.md", Is::Note),
    ("dots../n.md", Is::Note),
    ("folder.md/n.md", Is::Note),
    ("upper.MD", Is::Other),
    ("plain.txt", Is::Other),
    ("back\\slash.txt", Is::Other),
    (".git/n.md", Is::Other),
    (".back\\slash/n.md", Is::Other),
    ("sub/.cache/n.md", Is::Other),
];

/// Every path of the table, with the longest names a file system gives (255 bytes) and a
/// path longer than any a write may make.
fn paths() -> Vec<(String, Is)> {
    let mut all: Vec<(String, Is)> = PATHS
        .iter()
        .map(|(path, is)| (path.to_string(), *is))
        .collect();
    let long = "x".repeat(252);
    all.push((format!("{long}.md"), Is::Note));
    all.push((format!("{}\\.md", "y".repeat(251)), Is::Counted));
    let mut deep = String::new();
    for _ in 0..6 {
        deep.push_str(&format!("{long}/"));
    }
    all.push((format!("{deep}n.md"), Is::Note));
    all
}

fn check(kit: &Kit, all: &[(String, Is)]) {
    // The kit's vault has a note of its own.
    let before = walk_notes(&kit.vault_dir(VAULT));
    assert_eq!((before.unreadable, before.skipped), (0, 0));
    let named: BTreeSet<&str> = all.iter().map(|(path, _)| path.as_str()).collect();
    assert_eq!(named.len(), all.len(), "a path is in the table twice");
    for (path, _) in all {
        kit.write(VAULT, path, "# A note\n");
    }
    let walk = walk_notes(&kit.vault_dir(VAULT));
    let found: BTreeSet<&str> = walk.files.iter().map(|file| file.rel.as_str()).collect();
    assert_eq!(found.len(), walk.files.len());
    let mut counted = 0u64;
    for (path, is) in all {
        assert_eq!(
            found.contains(path.as_str()),
            *is == Is::Note,
            "the walk: {path:?}"
        );
        assert_eq!(is_note_path(path), *is == Is::Note, "the rule: {path:?}");
        if *is == Is::Counted {
            counted += 1;
        }
        if check_note_path(path).is_ok() {
            assert_eq!(
                *is,
                Is::Note,
                "a write could make {path:?}, which nothing would find"
            );
        }
    }
    let notes = all.iter().filter(|(_, is)| *is == Is::Note).count();
    assert_eq!(
        (found.len(), walk.unreadable, walk.skipped),
        (before.files.len() + notes, counted, 0)
    );
}

#[test]
fn the_walk_and_the_path_rule_take_the_same_names() {
    let kit = Kit::new();
    check(&kit, &paths());
}

/// Every ASCII character a name can hold, and a few beyond, at the start, inside and at
/// the end of a file's and of a folder's name.
#[test]
fn the_walk_and_the_path_rule_agree_on_every_character() {
    let mut all = Vec::new();
    let mut beyond = vec![
        '\u{80}',
        '\u{85}',
        '\u{ad}',
        '\u{2028}',
        '\u{2215}',
        '\u{29F5}',
        '\u{FE68}',
        '\u{FF3C}',
        '\u{FEFF}',
        '\u{10FFFF}',
    ];
    let mut chars: Vec<char> = (1u8..128).map(char::from).filter(|c| *c != '/').collect();
    chars.append(&mut beyond);
    for (i, c) in chars.iter().enumerate() {
        let is = if *c == '\\' { Is::Counted } else { Is::Note };
        // A number in every name, for a file system that folds case.
        all.push((format!("{c}{i}.md"), is));
        all.push((format!("in{c}{i}.md"), is));
        all.push((format!("end{i}x{c}.md"), is));
        all.push((
            format!("{c}d{i}/n.md"),
            if *c == '.' { Is::Other } else { is },
        ));
        all.push((format!("fin{c}{i}/n.md"), is));
        all.push((format!("fend{i}x{c}/n.md"), is));
    }
    check(&Kit::new(), &all);
}

/// A folder that is left out is counted once, whatever is in it, as one that cannot be
/// listed is.
#[test]
fn a_folder_with_a_backslash_is_counted_once() {
    let kit = Kit::new();
    let before = walk_notes(&kit.vault_dir(VAULT)).files.len();
    for path in [
        "n.md",
        "f\\g/a.md",
        "f\\g/b.md",
        "f\\g/h\\i/c.md",
        "f\\g/h/d.txt",
    ] {
        kit.write(VAULT, path, "# A note\n");
    }
    let walk = walk_notes(&kit.vault_dir(VAULT));
    assert_eq!(
        (walk.files.len(), walk.unreadable, walk.skipped),
        (before + 1, 1, 0)
    );
}

/// A source that is left out is not one a line can cite: `read` would not open it.
#[test]
fn a_source_with_a_backslash_in_its_name_is_not_cited() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let w = writer(who.as_ref(), 1);
    assert!(kit.append(&w, &create("cites.md", "T")).is_ok());
    let vault = kit.vault_dir(VAULT);
    std::fs::rename(vault.join(SOURCE), vault.join("sources/s\\copy.md")).unwrap();
    let e = kit.append(&w, &create("again.md", "U")).unwrap_err();
    assert!(
        e.to_string()
            .ends_with("does not name a note under sources/"),
        "{e}"
    );
}
