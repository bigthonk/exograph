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
    status: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    reason: Option<String>,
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
    let mut tree = Tree::new();
    let mut ignored = Vec::new();
    let mut pending = vec![PathBuf::new()];
    while let Some(dir) = pending.pop() {
        let entries = match read_dir_entered(&root.join(&dir)) {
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
        for entry in entries {
            let entry = entry?;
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

fn classify(
    path: &str,
    note: &Note,
    vault: &Tree,
    spellings: &Spellings,
) -> (&'static str, Option<String>) {
    for prefix in prefixes(path) {
        if let Some(other) = spellings[&fold(prefix)].iter().find(|s| *s != prefix) {
            return (
                "case_collision",
                Some(format!("{prefix} conflicts with {other}")),
            );
        }
        match vault.get(prefix) {
            None => {}
            Some(Entry::Directory) if prefix != path => {}
            Some(Entry::Note(existing)) if prefix == path => {
                return if note.sha256 == existing.sha256 {
                    ("identical", None)
                } else {
                    ("changed", None)
                };
            }
            Some(Entry::Skipped("oversize")) if prefix == path => return ("changed", None),
            Some(_) => return ("blocked", Some(format!("incompatible entry at {prefix}"))),
        }
    }
    ("copy", None)
}

fn inventory(collection: &Path, vault: &Path, name: &str) -> io::Result<Plan> {
    let subtree = format!("sources/{name}");
    let (source, mut ignored) = scan(collection)?;
    let (vault, _) = scan(vault)?;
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
        let (status, reason) = classify(&destination, &note, &vault, &spellings);
        files.push(File {
            source,
            destination,
            size: note.size,
            sha256: note.sha256,
            status,
            reason,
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
        || name.starts_with('.')
        || name.contains(['/', '\\'])
        || name.chars().any(unsafe_in_a_path)
    {
        return Err("NAME must be one visible directory name".into());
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
