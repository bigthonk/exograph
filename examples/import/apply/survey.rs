//! What the copied notes say that Exograph will not do for them: links that lead to no
//! note, and constructs only Obsidian acts on. The notes themselves are copied as they are.
//!
//! This is a line scanner for a report, not a Markdown parser. It skips fenced and
//! inline code, and knows wiki-links, inline links and link definitions.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::path::Path;
use std::sync::LazyLock;

use exograph::util::read_dir_entered;
use exograph::vault::parse_note;
use regex::Regex;

use super::copy::{MAX_NOTE_BYTES, Outcome, Work, read_source};
use super::plan::Plan;
use super::report::shown;

static WIKI: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(!?)\[\[([^\[\]]+)\]\]").expect("the wiki-link pattern"));
static INLINE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"\]\(\s*(?:<([^<>]*)>|((?:[^()\s]|\([^()\s]*\))+))(?:\s+["'(][^)]*)?\s*\)"#)
        .expect("the inline link pattern")
});
static DEFINITION: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^\s*\[[^\[\]^][^\[\]]*\]:\s*(?:<([^<>]*)>|(\S+))")
        .expect("the link definition pattern")
});
static SCHEME: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)").expect("the scheme pattern"));
static CALLOUT: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^\s*(?:>\s*)+\[![^\]]+\]").expect("the callout pattern"));
static FIELD: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?:^\s*(?:[-*+]\s+)?|[\[(])[\p{L}][\p{L}\p{N} _-]*::(?:\s|$)")
        .expect("the inline field pattern")
});
static INLINE_QUERY: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"`\$?= [^`]+`").expect("the inline query pattern"));

/// A construct that Obsidian acts on and Exograph keeps as plain text.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Construct {
    Embed,
    BlockLink,
    HeadingLink,
    Alias,
    Comment,
    Query,
    Template,
    Field,
    Callout,
}

/// Why a link leads to no note, or not to the one it did.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Trouble {
    /// Nothing in the vault or the collection has the name.
    Nothing,
    /// It names a file of the collection that is not copied.
    LeftOut,
    /// Exograph finds the note only by its path.
    OtherName,
    /// Several notes have the name.
    Several,
}

/// How many there are of something, and the first of them, as the report lists them: a
/// large collection can have more than are worth keeping in memory.
#[derive(Default)]
pub struct Listed {
    pub total: usize,
    pub first: Vec<String>,
}

impl Listed {
    fn push(&mut self, limit: usize, entry: impl FnOnce() -> String) {
        self.total += 1;
        if self.first.len() < limit {
            self.first.push(entry());
        }
    }
}

/// Entries read `file:line`, and for a link its target and where that leads now.
#[derive(Default)]
pub struct Survey {
    pub links: BTreeMap<Trouble, Listed>,
    pub constructs: BTreeMap<Construct, Listed>,
    /// Vault paths of notes that share a title, one of them imported.
    pub titles: Listed,
    /// Files that could not be read again, so their links are not in the lists.
    pub unread: Listed,
}

/// Reads the notes the plan puts, or finds, in the vault, one at a time. At most `limit`
/// entries of a kind are kept.
pub fn survey(plan: &Plan, work: &Work, collection: &Path, vault: &Path, limit: usize) -> Survey {
    let mut survey = Survey::default();
    let mut names = Names::default();
    for (file, outcome) in plan.files.iter().zip(&work.outcomes) {
        if matches!(outcome, Outcome::Refused(_)) {
            names.leave_out(&file.source);
            // The vault may hold an older version of it at this path.
            names
                .refused
                .insert(file.destination.clone(), file.source.clone());
        } else if let Ok(bytes) = read_source(file, collection) {
            names.add(&file.destination, &bytes);
            names.add_imported(&file.destination, &file.source);
        } else {
            survey.unread.push(limit, || shown(&file.source));
        }
    }
    names.add_vault(vault);
    for ignored in &plan.ignored {
        names.leave_out(&ignored.source);
    }
    for paths in names.folded_titles.values() {
        if paths.len() > 1 && paths.iter().any(|path| names.imported.contains(path)) {
            survey.titles.push(limit, || list_of(paths, usize::MAX));
        }
    }
    for file in &plan.files {
        if !names.imported.contains(&file.destination) {
            continue;
        }
        let Ok(bytes) = read_source(file, collection) else {
            survey.unread.push(limit, || shown(&file.source));
            continue;
        };
        let at = |line: usize| format!("{}:{line}", shown(&file.source));
        let found = scan(&String::from_utf8_lossy(&bytes));
        for (line, construct) in found.constructs {
            let listed = survey.constructs.entry(construct).or_default();
            listed.push(limit, || at(line));
        }
        for link in found.links {
            let lead = match &link.target {
                Target::Wiki(target) => names.wiki(target),
                Target::Path(target) => names.path(target, &file.source, &plan.subtree),
            };
            let (trouble, paths): (_, Vec<&String>) = match lead {
                Lead::Note => continue,
                Lead::Nothing => (Trouble::Nothing, Vec::new()),
                Lead::LeftOut(source) => (Trouble::LeftOut, vec![source]),
                Lead::OtherName(path) => (Trouble::OtherName, vec![path]),
                Lead::Several(paths) => {
                    // One entry of the report names a few of them.
                    survey
                        .links
                        .entry(Trouble::Several)
                        .or_default()
                        .push(limit, || {
                            format!(
                                "{} {} -> {}",
                                at(link.line),
                                shown(&link.text),
                                list_of(paths, 5)
                            )
                        });
                    continue;
                }
            };
            survey.links.entry(trouble).or_default().push(limit, || {
                let mut entry = format!("{} {}", at(link.line), shown(&link.text));
                for path in paths {
                    entry += &format!(" -> {}", shown(path));
                }
                entry
            });
        }
    }
    survey
}

fn list_of(paths: &BTreeSet<String>, most: usize) -> String {
    let some: Vec<String> = paths.iter().take(most).map(|path| shown(path)).collect();
    let more = paths.len() - some.len();
    let rest = if more > 0 {
        format!(" and {more} more")
    } else {
        String::new()
    };
    some.join(", ") + &rest
}

// ---------------------------------------------------------------------------
// Names
// ---------------------------------------------------------------------------

/// The names notes can be reached by, as the server's link rules have them (`Resolver`
/// of src/vault/index.rs): the path, the path without `.md`, the title, the file name.
#[derive(Default)]
struct Names {
    paths: BTreeSet<String>,
    titles: HashMap<String, BTreeSet<String>>,
    stems: HashMap<String, BTreeSet<String>>,
    /// Titles in lower case. The `read` tool ignores case when no title matches exactly.
    folded_titles: BTreeMap<String, BTreeSet<String>>,
    /// The notes of `paths` that this import puts, or finds, in the vault.
    imported: BTreeSet<String>,
    /// The source of each refused file, by the path it would have had.
    refused: HashMap<String, String>,
    /// What Obsidian finds an imported note by: its path in the collection or the end of
    /// one, with or without `.md`, in lower case. The value is its path in the vault.
    by_obsidian: HashMap<String, String>,
    /// The same for what is not copied; the value is the path in the collection.
    left_out: HashMap<String, String>,
}

/// Where a link leads.
enum Lead<'a> {
    Note,
    Nothing,
    LeftOut(&'a String),
    OtherName(&'a String),
    Several(&'a BTreeSet<String>),
}

impl Names {
    fn add(&mut self, path: &str, bytes: &[u8]) {
        // The title rule is the same for both layers; as a source, no lines are parsed.
        let title = parse_note(&format!("sources/{path}"), bytes, &[]).title;
        let stem = without_md(path.rsplit('/').next().unwrap_or(path));
        let path = path.to_string();
        let folded = self.folded_titles.entry(title.to_lowercase()).or_default();
        folded.insert(path.clone());
        self.titles.entry(title).or_default().insert(path.clone());
        let stems = self.stems.entry(stem.to_string()).or_default();
        stems.insert(path.clone());
        self.paths.insert(path);
    }

    fn add_imported(&mut self, path: &str, source: &str) {
        self.imported.insert(path.to_string());
        for name in obsidian_names(source) {
            self.by_obsidian
                .entry(name)
                .or_insert_with(|| path.to_string());
        }
    }

    fn leave_out(&mut self, source: &str) {
        for name in obsidian_names(source) {
            self.left_out
                .entry(name)
                .or_insert_with(|| source.to_string());
        }
    }

    /// The notes already in the vault, by the server's file rules. What cannot be read
    /// is passed over: at worst a link is listed that does lead somewhere.
    fn add_vault(&mut self, vault: &Path) {
        let mut pending = vec![(vault.to_path_buf(), String::new())];
        while let Some((dir, prefix)) = pending.pop() {
            for entry in read_dir_entered(&dir).into_iter().flatten().flatten() {
                let (Ok(kind), Ok(name)) = (entry.file_type(), entry.file_name().into_string())
                else {
                    continue;
                };
                let rel = format!("{prefix}{name}");
                if kind.is_dir() && !name.starts_with('.') {
                    pending.push((entry.path(), format!("{rel}/")));
                } else if kind.is_file()
                    && name.ends_with(".md")
                    && !self.paths.contains(&rel)
                    && entry.metadata().is_ok_and(|m| m.len() <= MAX_NOTE_BYTES)
                    && let Ok(bytes) = std::fs::read(entry.path())
                {
                    self.add(&rel, &bytes);
                }
            }
        }
    }

    /// A note found by a name: the version the collection has, or an older one in the
    /// place of a refused file?
    fn found(&self, path: &str) -> Lead<'_> {
        self.refused.get(path).map_or(Lead::Note, Lead::LeftOut)
    }

    fn by_path(&self, path: &str) -> Option<Lead<'_>> {
        let with_md = format!("{path}.md");
        [path, &with_md]
            .into_iter()
            .find(|path| self.paths.contains(*path))
            .map(|path| self.found(path))
    }

    fn wiki(&self, target: &str) -> Lead<'_> {
        let target = target.strip_prefix("./").unwrap_or(target);
        let target = target.strip_prefix('/').unwrap_or(target);
        // A title may hold a '#', so the whole target is tried before the part ahead of it.
        let before = target.split_once('#').map(|(before, _)| before.trim());
        let targets = || [Some(target), before].into_iter().flatten();
        for name in targets() {
            if let Some(lead) = self.by_path(name) {
                return lead;
            }
            if let Some(notes) = self.titles.get(name).or_else(|| self.stems.get(name)) {
                return match notes.first() {
                    Some(only) if notes.len() == 1 => self.found(only),
                    _ => Lead::Several(notes),
                };
            }
        }
        targets()
            .find_map(|name| self.other_name(name))
            .unwrap_or(Lead::Nothing)
    }

    /// Where a link led in Obsidian, or leads when the case of its letters is ignored.
    fn other_name(&self, name: &str) -> Option<Lead<'_>> {
        let name = name.to_lowercase();
        if let Some(path) = self.by_obsidian.get(&name) {
            return Some(Lead::OtherName(path));
        }
        if let Some(notes) = self.folded_titles.get(&name) {
            return match notes.first() {
                Some(only) if notes.len() == 1 => Some(match self.found(only) {
                    Lead::Note => Lead::OtherName(only),
                    lead => lead,
                }),
                _ => Some(Lead::Several(notes)),
            };
        }
        // Itself, or a directory it is in.
        let ends = name.match_indices('/').map(|(i, _)| i).chain([name.len()]);
        ends.rev()
            .find_map(|end| self.left_out.get(&name[..end]))
            .map(Lead::LeftOut)
    }

    /// A link by path, from the directory of the note that holds it.
    fn path(&self, target: &str, source: &str, subtree: &str) -> Lead<'_> {
        let target = percent_decoded(target.split(['#', '?']).next().unwrap_or(target));
        if target.is_empty() {
            return Lead::Note;
        }
        let (dir, target) = match target.strip_prefix('/') {
            Some(target) => ("", target),
            None => (source.rsplit_once('/').map_or("", |(dir, _)| dir), &*target),
        };
        let Some(path) = joined(&format!("{subtree}/{dir}"), target) else {
            return Lead::Nothing;
        };
        if let Some(lead) = self.by_path(&path) {
            return lead;
        }
        let inside = path.strip_prefix(&format!("{subtree}/"));
        // Obsidian also takes such a link for a path from the top of the collection.
        [inside, Some(target.trim_end_matches('/'))]
            .into_iter()
            .flatten()
            .find_map(|name| self.other_name(name))
            .unwrap_or(Lead::Nothing)
    }
}

/// The path, and every end of it that starts after a `/`, with and without `.md`.
fn obsidian_names(source: &str) -> Vec<String> {
    let source = source.to_lowercase();
    let starts = source.match_indices('/').map(|(i, _)| i + 1);
    let mut names = Vec::new();
    for end in [0].into_iter().chain(starts).map(|start| &source[start..]) {
        names.push(end.to_string());
        if let Some(name) = end.strip_suffix(".md") {
            names.push(name.to_string());
        }
    }
    names
}

fn without_md(path: &str) -> &str {
    path.strip_suffix(".md").unwrap_or(path)
}

/// `target` followed from `dir`; `None` when it leaves the vault.
fn joined(dir: &str, target: &str) -> Option<String> {
    let mut parts: Vec<&str> = dir.split('/').filter(|part| !part.is_empty()).collect();
    for part in target.split('/') {
        match part {
            "" | "." => {}
            ".." => {
                parts.pop()?;
            }
            _ => parts.push(part),
        }
    }
    Some(parts.join("/"))
}

fn percent_decoded(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        let escape = bytes.get(i + 1..i + 3).filter(|_| bytes[i] == b'%');
        let decoded = escape
            .and_then(|hex| std::str::from_utf8(hex).ok())
            .filter(|hex| hex.bytes().all(|b| b.is_ascii_hexdigit()))
            .and_then(|hex| u8::from_str_radix(hex, 16).ok());
        out.push(decoded.unwrap_or(bytes[i]));
        i += if decoded.is_some() { 3 } else { 1 };
    }
    String::from_utf8_lossy(&out).into_owned()
}

// ---------------------------------------------------------------------------
// Scanning one note
// ---------------------------------------------------------------------------

#[derive(Default)]
struct Found {
    links: Vec<RawLink>,
    constructs: Vec<(usize, Construct)>,
}

struct RawLink {
    line: usize,
    text: String,
    target: Target,
}

enum Target {
    Wiki(String),
    Path(String),
}

fn scan(text: &str) -> Found {
    let mut found = Found::default();
    let lines: Vec<&str> = text.lines().collect();
    let front = front_matter(&lines);
    let mut fence: Option<(char, usize)> = None;
    let mut in_comment = false;
    for (i, line) in lines.iter().enumerate() {
        let number = i + 1;
        if i < front {
            // Obsidian's properties hold names and links, and no other Markdown.
            if line.starts_with("aliases:") || line.starts_with("alias:") {
                found.constructs.push((number, Construct::Alias));
            }
            wiki_links(line, number, &mut found);
            continue;
        }
        // A fence may stand in a quotation or a list.
        let inner = line.trim_start_matches([' ', '\t', '>']);
        let mark = inner.chars().next().filter(|c| matches!(c, '`' | '~'));
        let run = mark.map_or(0, |mark| inner.chars().take_while(|c| *c == mark).count());
        let info = inner[run..].trim();
        if let Some((open, length)) = fence {
            if mark == Some(open) && run >= length && info.is_empty() {
                fence = None;
            }
            continue;
        }
        if run >= 3 && !(mark == Some('`') && info.contains('`')) {
            fence = mark.map(|mark| (mark, run));
            let language = info.split_whitespace().next().unwrap_or_default();
            if ["dataview", "dataviewjs", "tasks", "query", "base"].contains(&language) {
                found.constructs.push((number, Construct::Query));
            }
            continue;
        }
        if INLINE_QUERY.is_match(line) {
            found.constructs.push((number, Construct::Query));
        }
        let line = &without_code(line);
        for _ in line.matches("%%") {
            in_comment = !in_comment;
            if in_comment {
                found.constructs.push((number, Construct::Comment));
            }
        }
        for (is_there, construct) in [
            (line.contains("<%"), Construct::Template),
            (FIELD.is_match(line), Construct::Field),
            (CALLOUT.is_match(line), Construct::Callout),
        ] {
            if is_there {
                found.constructs.push((number, construct));
            }
        }
        wiki_links(line, number, &mut found);
        for caps in INLINE
            .captures_iter(line)
            .chain(DEFINITION.captures_iter(line))
        {
            let target = caps.get(1).or(caps.get(2)).map_or("", |m| m.as_str());
            if !SCHEME.is_match(target) {
                found.links.push(RawLink {
                    line: number,
                    text: target.to_string(),
                    target: Target::Path(target.to_string()),
                });
            }
        }
    }
    found
}

/// How many lines the frontmatter takes: from a `---` on the first line to the next one.
fn front_matter(lines: &[&str]) -> usize {
    if lines.first().map(|line| line.trim_end()) != Some("---") {
        return 0;
    }
    let end = lines
        .iter()
        .skip(1)
        .position(|line| matches!(line.trim_end(), "---" | "..."));
    end.map_or(0, |end| end + 2)
}

/// The line with its inline code blanked: a run of backticks up to the next run of the
/// same length.
fn without_code(line: &str) -> String {
    let mut out = String::with_capacity(line.len());
    let mut rest = line;
    while let Some(start) = rest.find('`') {
        out.push_str(&rest[..start]);
        rest = &rest[start..];
        let run = rest.len() - rest.trim_start_matches('`').len();
        let (ticks, after) = rest.split_at(run);
        let end = after.match_indices('`').map(|(i, _)| i).find(|i| {
            let from = &after[*i..];
            !after[..*i].ends_with('`') && from.len() - from.trim_start_matches('`').len() == run
        });
        match end {
            Some(end) => {
                out.push(' ');
                rest = &after[end + run..];
            }
            None => {
                out.push_str(ticks);
                rest = after;
            }
        }
    }
    out + rest
}

fn wiki_links(line: &str, number: usize, found: &mut Found) {
    for caps in WIKI.captures_iter(line) {
        // `[[target|shown text]]`; in a table the bar is written `\|`.
        let target = caps[2].split('|').next().unwrap_or_default();
        let target = target.trim_end_matches('\\').trim();
        if !caps[1].is_empty() {
            found.constructs.push((number, Construct::Embed));
        }
        if let Some((_, part)) = target.split_once('#') {
            let construct = if part.trim_start().starts_with('^') {
                Construct::BlockLink
            } else {
                Construct::HeadingLink
            };
            found.constructs.push((number, construct));
        }
        // `[[#Heading]]` stays in its own note.
        if !target.is_empty() && !target.starts_with('#') {
            found.links.push(RawLink {
                line: number,
                // Without the shown text, which is the note's own and not a target.
                text: format!("{}[[{target}]]", &caps[1]),
                target: Target::Wiki(target.to_string()),
            });
        }
    }
}
