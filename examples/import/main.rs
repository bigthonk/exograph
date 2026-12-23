//! Read-only inventory for one collection and one vault. No index, config or git needed.
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use exograph::util::{hex_encode, read_dir_entered, unsafe_in_a_path};
use exograph::vault::parse_note;
use serde::Serialize;
use unicode_normalization::UnicodeNormalization;

// src/vault/index.rs (private). eval/import_plan.py checks both sides against sync.
const MAX_NOTE_BYTES: u64 = 8 * 1024 * 1024;

struct Note {
    size: usize,
    sha256: String,
    title: String,
}

enum Entry {
    Directory,
    Note(Note),
    Skipped(&'static str),
}

#[derive(Serialize)]
struct Ignored {
    source: String,
    reason: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    source_hex: Option<String>,
}

#[derive(Serialize)]
struct File {
    source: String,
    destination: String,
    size: usize,
    sha256: String,
    #[serde(flatten)]
    decision: Decision,
}

#[derive(Serialize)]
struct Decision {
    status: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    reason: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    existing: Option<&'static str>,
}

#[derive(Serialize)]
struct Plan {
    version: u8,
    subtree: String,
    files: Vec<File>,
    ignored: Vec<Ignored>,
    ambiguous_titles: Vec<Vec<String>>,
}

type Tree = BTreeMap<String, Entry>;

fn inspect(path: &Path, rel: &str) -> io::Result<Entry> {
    let meta = path.symlink_metadata()?;
    let name = rel.rsplit('/').next().unwrap_or(rel);
    let reason = if meta.is_symlink() {
        "symlink"
    } else if meta.is_dir() {
        if !name.starts_with('.') {
            return Ok(Entry::Directory);
        }
        "hidden_directory"
    } else if !meta.is_file() {
        "not_regular"
    } else if !name.ends_with(".md") {
        "not_markdown"
    } else if meta.len() > MAX_NOTE_BYTES {
        "oversize"
    } else {
        let bytes = fs::read(path)?;
        // Title selection is identical for both layers. Parse as source to avoid
        // collecting observations and links for the vault's derived notes.
        let parsed = parse_note(&format!("sources/{rel}"), &bytes, &[]);
        return Ok(Entry::Note(Note {
            size: bytes.len(),
            sha256: hex_encode(&parsed.checksum),
            title: parsed.title,
        }));
    };
    Ok(Entry::Skipped(reason))
}

/// Mirror vault::index::walk_from, retaining non-notes for exclusions and conflicts.
fn scan(root: &Path) -> io::Result<(Tree, Vec<Ignored>)> {
    scan_with(root, read_dir_entered)
}

fn scan_with<I: Iterator<Item = io::Result<fs::DirEntry>>>(
    root: &Path,
    list: impl Fn(&Path) -> io::Result<I>,
) -> io::Result<(Tree, Vec<Ignored>)> {
    let mut tree = Tree::new();
    let mut ignored = Vec::new();
    let mut pending = vec![PathBuf::new()];
    while let Some(dir) = pending.pop() {
        let entries = match list(&root.join(&dir)) {
            Ok(entries) => entries,
            Err(e) if dir.as_os_str().is_empty() => return Err(e),
            Err(_) => {
                tree.insert(
                    dir.to_string_lossy().into_owned(),
                    Entry::Skipped("unreadable"),
                );
                continue;
            }
        };
        let mut listed = false;
        for entry in entries {
            let Ok(entry) = entry else {
                // No name is available. Keep readable siblings but mark the
                // parent incomplete so we cannot infer a free destination.
                let parent = if dir.as_os_str().is_empty() {
                    ".".to_owned()
                } else {
                    dir.to_string_lossy().into_owned()
                };
                tree.insert(parent, Entry::Skipped("unreadable_entry"));
                continue;
            };
            listed = true;
            let path = dir.join(entry.file_name());
            let Some(rel) = path.to_str() else {
                ignored.push(Ignored {
                    source: path.to_string_lossy().into_owned(),
                    reason: "non_utf8_name",
                    source_hex: Some(hex_encode(path.as_os_str().as_encoded_bytes())),
                });
                continue;
            };
            let item = inspect(&entry.path(), rel).unwrap_or(Entry::Skipped("unreadable"));
            let descend = matches!(item, Entry::Directory);
            tree.insert(rel.to_owned(), item);
            if descend {
                pending.push(path);
            }
        }
        if dir.as_os_str().is_empty() && !listed && tree.contains_key(".") {
            return Err(io::Error::other(
                "cannot list any entries of the supplied root",
            ));
        }
    }
    Ok((tree, ignored))
}

// Compare the spellings of every component, including directories that would
// otherwise merge on another filesystem. Keep the original paths for the report.
fn fold(path: &str) -> String {
    path.nfd()
        .flat_map(char::to_lowercase)
        .flat_map(char::to_uppercase)
        .flat_map(char::to_lowercase)
        .nfd()
        .collect()
}

type Spellings = BTreeMap<String, BTreeSet<String>>;

fn prefixes(path: &str) -> impl Iterator<Item = &str> {
    path.match_indices('/')
        .map(|(i, _)| &path[..i])
        .chain([path])
}

fn compare(entry: &Entry, note: &Note) -> &'static str {
    match entry {
        Entry::Note(existing) if note.sha256 == existing.sha256 => "identical",
        Entry::Note(_) | Entry::Skipped("oversize") => "changed",
        _ => "blocked",
    }
}

fn destination_status(
    path: &str,
    note: &Note,
    root: &Path,
    vault: &Tree,
) -> (&'static str, Option<String>) {
    // A partial listing cannot prove absence. Keep walking known entries so
    // that it doesn't hide the kind and path of a more specific obstruction.
    let mut incomplete = vault.contains_key(".");
    for prefix in prefixes(path) {
        match vault.get(prefix) {
            None if incomplete => break,
            // An absent spelling may still resolve on the destination filesystem.
            // Check one component at a time, never descending through an alias.
            None => match root.join(prefix).symlink_metadata() {
                Err(e) if e.kind() == io::ErrorKind::NotFound => {}
                Ok(_) => {
                    return (
                        "case_collision",
                        Some(format!("{prefix} resolves to another spelling")),
                    );
                }
                Err(_) => return ("blocked", Some(format!("cannot check {prefix}"))),
            },
            Some(Entry::Directory) if prefix != path => {}
            Some(Entry::Skipped("unreadable_entry")) if prefix != path => incomplete = true,
            Some(item @ (Entry::Note(_) | Entry::Skipped("oversize"))) if prefix == path => {
                if incomplete {
                    break;
                }
                return (compare(item, note), None);
            }
            Some(item) => {
                let kind = match item {
                    Entry::Directory => "directory",
                    Entry::Note(_) => "note",
                    Entry::Skipped("unreadable_entry") => "directory with incomplete listing",
                    Entry::Skipped(reason) => reason,
                };
                let mut why = format!("incompatible entry at {prefix} ({kind})");
                if incomplete {
                    why.push_str(" in an incomplete vault listing");
                }
                return ("blocked", Some(why));
            }
        }
    }
    if incomplete {
        ("blocked", Some("incomplete vault listing".into()))
    } else {
        ("copy", None)
    }
}

fn classify(path: &str, note: &Note, root: &Path, vault: &Tree, spellings: &Spellings) -> Decision {
    // Obstructions can stop the filesystem walk early. Check every proposed
    // prefix independently, and keep any known comparison at the exact path.
    let (mut status, mut reason) = destination_status(path, note, root, vault);
    for prefix in prefixes(path) {
        if let Some(names) = spellings.get(&fold(prefix))
            && let Some(other) = names.iter().find(|s| *s != prefix)
        {
            let collision = format!("{prefix} conflicts with {other}");
            reason = Some(match (status, reason) {
                ("blocked", Some(why)) => format!("{collision} ({why})"),
                _ => collision,
            });
            status = "case_collision";
            break;
        }
    }
    let existing = match status {
        "blocked" | "case_collision" => vault.get(path).map(|entry| compare(entry, note)),
        _ => None,
    };
    Decision {
        status,
        reason,
        existing,
    }
}

fn inventory(collection: &Path, root: &Path, name: &str) -> io::Result<Plan> {
    let subtree = format!("sources/{name}");
    let (source, mut ignored) = scan(collection)?;
    let (vault, _) = scan(root)?;
    let mut spellings = Spellings::new();
    let mut titles = BTreeMap::<String, BTreeSet<String>>::new();
    for (path, item) in &vault {
        spellings
            .entry(fold(path))
            .or_default()
            .insert(path.clone());
        if let Entry::Note(note) = item {
            titles
                .entry(note.title.to_lowercase())
                .or_default()
                .insert(path.clone());
        }
    }

    let mut candidates = Vec::new();
    let mut incoming_titles = BTreeSet::new();
    for (path, item) in source {
        match item {
            Entry::Directory => {}
            Entry::Skipped(reason) => ignored.push(Ignored {
                source: path,
                reason,
                source_hex: None,
            }),
            Entry::Note(note) => {
                let destination = format!("{subtree}/{path}");
                for prefix in prefixes(&destination) {
                    spellings
                        .entry(fold(prefix))
                        .or_default()
                        .insert(prefix.to_owned());
                }
                let key = note.title.to_lowercase();
                incoming_titles.insert(key.clone());
                titles.entry(key).or_default().insert(destination.clone());
                candidates.push((path, destination, note));
            }
        }
    }
    let mut files = Vec::new();
    for (source, destination, note) in candidates {
        let decision = classify(&destination, &note, root, &vault, &spellings);
        files.push(File {
            source,
            destination,
            size: note.size,
            sha256: note.sha256,
            decision,
        });
    }
    ignored.sort_by(|a, b| (&a.source, &a.source_hex).cmp(&(&b.source, &b.source_hex)));
    // Warn about the case-insensitive fallback too. Report paths only, never
    // headings or frontmatter. Re-planning an identical file adds no duplicate.
    let mut ambiguous_titles: Vec<Vec<String>> = titles
        .into_iter()
        .filter(|(key, paths)| paths.len() > 1 && incoming_titles.contains(key))
        .map(|(_, paths)| paths.into_iter().collect())
        .collect();
    ambiguous_titles.sort();
    Ok(Plan {
        version: 1,
        subtree,
        files,
        ignored,
        ambiguous_titles,
    })
}

fn directory(path: &Path) -> io::Result<PathBuf> {
    // Check each component before descending, even for a root spelled "link/".
    let mut dir = PathBuf::new();
    for part in path.components() {
        dir.push(part);
        if !dir.symlink_metadata()?.is_dir() {
            return Err(io::Error::other(
                "expected a plain directory, without symlinks",
            ));
        }
    }
    dir.canonicalize()
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    let [collection, vault, name] = args.as_slice() else {
        return Err("usage: examples/import/plan COLLECTION VAULT NAME".into());
    };
    let name = name.to_str().ok_or("NAME must be UTF-8")?;
    if name.trim().is_empty()
        || name.len() > 255
        || name.starts_with('.')
        || name.contains(['/', '\\'])
        || name.chars().any(unsafe_in_a_path)
    {
        return Err("NAME must be one visible directory name of at most 255 UTF-8 bytes".into());
    }
    let collection = directory(Path::new(collection))?;
    let vault = directory(Path::new(vault))?;
    if vault.starts_with(&collection) || collection.starts_with(&vault) {
        return Err("use separate, non-overlapping collection and vault directories".into());
    }
    let plan = inventory(&collection, &vault, name)?;
    serde_json::to_writer_pretty(io::stdout().lock(), &plan)?;
    println!();
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn empty_root_differs_from_all_listing_entries_failing() {
        let dir = tempfile::tempdir().unwrap();
        assert!(scan(dir.path()).unwrap().0.is_empty());
        let result = scan_with(dir.path(), |_| {
            Ok(std::iter::once(Err(io::Error::other(
                "no entries readable",
            ))))
        });
        assert!(result.is_err());
    }

    #[test]
    fn unreadable_entry_keeps_siblings_and_blocks_a_partial_vault() {
        let dir = tempfile::tempdir().unwrap();
        fs::create_dir_all(dir.path().join("sources/notes")).unwrap();
        let path = "sources/notes/ok.md";
        fs::write(dir.path().join(path), b"").unwrap();
        fs::create_dir(dir.path().join("sources/notes/folder.md")).unwrap();
        #[cfg(unix)]
        std::os::unix::fs::symlink("ok.md", dir.path().join("sources/notes/link.md")).unwrap();
        let (tree, _) = scan_with(dir.path(), |path| {
            Ok(
                std::iter::once(Err(io::Error::other("listing interrupted")))
                    .chain(read_dir_entered(path)?),
            )
        })
        .unwrap();
        assert!(matches!(tree["."], Entry::Skipped("unreadable_entry")));
        let Entry::Note(note) = &tree[path] else {
            panic!("missing sibling")
        };
        let decision = classify(path, note, dir.path(), &tree, &Spellings::new());
        assert_eq!(decision.status, "blocked");
        assert_eq!(decision.existing, Some("identical"));
        let changed = Note {
            size: 1,
            sha256: exograph::util::sha256_hex(b"x"),
            title: note.title.clone(),
        };
        let decision = classify(path, &changed, dir.path(), &tree, &Spellings::new());
        assert_eq!(decision.status, "blocked");
        assert_eq!(decision.existing, Some("changed"));
        for (leaf, kind) in [
            ("folder.md", "directory"),
            #[cfg(unix)]
            ("link.md", "symlink"),
        ] {
            let path = format!("sources/notes/{leaf}");
            let decision = classify(&path, note, dir.path(), &tree, &Spellings::new());
            assert_eq!(decision.status, "blocked");
            assert_eq!(decision.existing, Some("blocked"));
            let reason = decision.reason.unwrap();
            assert!(
                reason.contains(kind) && reason.contains(&path) && reason.contains("incomplete")
            );
        }
    }

    #[test]
    fn absent_spelling_that_resolves_on_disk_is_a_collision() {
        let dir = tempfile::tempdir().unwrap();
        fs::create_dir(dir.path().join("sources")).unwrap();
        // Model an alias: lookup succeeds although the listing lacks this spelling.
        let spellings = Spellings::from([("sources".into(), BTreeSet::from(["sources".into()]))]);
        let note = Note {
            size: 0,
            sha256: String::new(),
            title: String::new(),
        };
        let status = classify(
            "sources/notes/a.md",
            &note,
            dir.path(),
            &Tree::new(),
            &spellings,
        );
        assert_eq!(status.status, "case_collision");
    }
}
