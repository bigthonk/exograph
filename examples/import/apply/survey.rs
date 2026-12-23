//! What the copied notes say that Exograph will not do for them: links that lead to no
//! note, and constructs only Obsidian acts on. The notes themselves are copied as they are.
//!
//! This is a line scanner for a report, not a Markdown parser. It skips fenced and
//! inline code, and knows wiki-links, inline links and link definitions.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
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
    Regex::new(r#"^\s*\[[^\[\]^][^\[\]]*\]:\s*(?:<([^<>]*)>|(\S+))\s*(?:["'(].*)?$"#)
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
    /// The link leads nowhere or to another note, and the note it meant is found by path.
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
    pub fn push(&mut self, limit: usize, entry: impl FnOnce() -> String) {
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
    // An entry about a link names a few notes, or all when all entries are asked for.
    let few = if limit == usize::MAX { limit } else { 5 };
    let mut names = Names::default();
    for (file, outcome) in plan.files.iter().zip(&work.outcomes) {
        if matches!(outcome, Outcome::Refused(_)) {
            names.collection.add(&file.source, None);
            // The vault may hold an older version of it at this path.
            names
                .refused
                .insert(file.destination.clone(), [file.source.clone()].into());
        } else if let Ok(bytes) = read_source(file, collection) {
            names.add(&file.destination, &bytes);
            names.add_imported(&file.destination, &file.source);
        } else {
            survey.unread.push(limit, || shown(&file.source));
        }
    }
    names.add_vault(vault);
    for ignored in &plan.ignored {
        // An entry that could not be read, or a symbolic link, can be a file or a directory.
        let (file, directory) = match ignored.reason.as_str() {
            "hidden_directory" | "unreadable_entry" => (false, true),
            "symlink" | "unreadable" => (true, true),
            _ => (true, false),
        };
        if file {
            names.collection.add(&ignored.source, None);
        }
        if directory {
            names.collection.add_directory(&ignored.source);
        }
    }
    for paths in names.folded_titles.values() {
        if paths.len() > 1 && paths.iter().any(|path| names.imported.contains(path)) {
            survey.titles.push(limit, || list_of(paths, limit));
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
        scan(&String::from_utf8_lossy(&bytes), &mut |line, found| {
            let (link, lead) = match found {
                Found::Construct(construct) => {
                    let listed = survey.constructs.entry(construct).or_default();
                    listed.push(limit, || at(line));
                    return;
                }
                Found::Wiki(target) => (found, names.wiki(target, &file.source, &plan.subtree)),
                Found::Path(target) => (found, names.path(target, &file.source, &plan.subtree)),
            };
            let trouble = match &lead {
                Lead::Note => return,
                Lead::Nothing => Trouble::Nothing,
                Lead::LeftOut(_) => Trouble::LeftOut,
                Lead::OtherName(_) => Trouble::OtherName,
                Lead::Several { .. } => Trouble::Several,
            };
            survey.links.entry(trouble).or_default().push(limit, || {
                let place = match &lead {
                    Lead::Note | Lead::Nothing => String::new(),
                    Lead::LeftOut(sources) => format!(" -> {}", list_of(sources, few)),
                    Lead::OtherName(path) => format!(" -> {}", shown(path)),
                    Lead::Several { copied, left_out } => {
                        let left_out = left_out.iter().map(|path| shown(path) + " (not copied)");
                        let all = copied.iter().map(|path| shown(path)).chain(left_out);
                        format!(" -> {}", first_of(all, few))
                    }
                };
                format!("{} {}{place}", at(line), shown(&link.text()))
            });
        });
    }
    survey
}

fn list_of(paths: &BTreeSet<String>, most: usize) -> String {
    first_of(paths.iter().map(|path| shown(path)), most)
}

fn first_of(mut all: impl Iterator<Item = String>, most: usize) -> String {
    let some: Vec<String> = all.by_ref().take(most).collect();
    let rest = match all.count() {
        0 => String::new(),
        more => format!(" and {more} more"),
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
    /// The source of each refused file, alone in a set, by the path it would have had.
    refused: HashMap<String, BTreeSet<String>>,
    collection: Obsidian,
}

/// The files of the collection by the names Obsidian finds them by, in lower case: the
/// path, which goes first, and every end of it that starts after a `/`.
#[derive(Default)]
struct Obsidian {
    whole: Files,
    ends: Files,
}

/// Notes are here with and without their `.md`.
#[derive(Default)]
struct Files {
    /// The values are paths in the vault.
    copied: HashMap<String, BTreeSet<String>>,
    /// Notes that are not copied. The values are paths in the collection.
    left_out: HashMap<String, BTreeSet<String>>,
    /// All else that is not copied, such as pictures.
    others: HashMap<String, BTreeSet<String>>,
    /// Directories that are not copied.
    directories: HashMap<String, BTreeSet<String>>,
}

impl Obsidian {
    /// `copied` is the path in the vault, for a note that has one.
    fn add(&mut self, source: &str, copied: Option<&str>) {
        self.each_end(source, |files, end| {
            let stem = end.strip_suffix(".md");
            let names = match (copied, stem) {
                (Some(_), _) => &mut files.copied,
                (None, Some(_)) => &mut files.left_out,
                (None, None) => &mut files.others,
            };
            for name in [Some(end), stem].into_iter().flatten() {
                let paths = names.entry(name.to_string()).or_default();
                paths.insert(copied.unwrap_or(source).to_string());
            }
        });
    }

    fn add_directory(&mut self, source: &str) {
        self.each_end(source, |files, end| {
            let paths = files.directories.entry(end.to_string()).or_default();
            paths.insert(source.to_string());
        });
    }

    fn each_end(&mut self, source: &str, mut add: impl FnMut(&mut Files, &str)) {
        let folded = source.to_lowercase();
        add(&mut self.whole, &folded);
        for (i, _) in folded.match_indices('/') {
            add(&mut self.ends, &folded[i + 1..]);
        }
    }

    /// What Obsidian finds by `name`, which is in lower case. Notes that match equally
    /// well are all given, copied or not. A picture or the like has the name only when no
    /// note has.
    fn find(&self, name: &str) -> Option<Lead<'_>> {
        let [whole, ends] = [&self.whole, &self.ends];
        None.or_else(|| whole.note(name))
            .or_else(|| whole.directory_of(name))
            .or_else(|| ends.note(name))
            .or_else(|| ends.directory_of(name))
            .or_else(|| whole.other(name))
            .or_else(|| ends.other(name))
    }
}

static NONE: BTreeSet<String> = BTreeSet::new();

impl Files {
    fn note(&self, name: &str) -> Option<Lead<'_>> {
        let copied = self.copied.get(name).unwrap_or(&NONE);
        let left_out = self.left_out.get(name).unwrap_or(&NONE);
        match (copied.first(), left_out.first()) {
            (None, None) => None,
            (None, Some(_)) => Some(Lead::LeftOut(left_out)),
            (Some(only), None) if copied.len() == 1 => Some(Lead::OtherName(only)),
            _ => Some(Lead::Several { copied, left_out }),
        }
    }

    fn other(&self, name: &str) -> Option<Lead<'_>> {
        let other = self.others.get(name);
        other
            .or_else(|| self.directories.get(name))
            .map(Lead::LeftOut)
    }

    /// A directory that is not copied, with the file in it.
    fn directory_of(&self, name: &str) -> Option<Lead<'_>> {
        let mut dirs = name.match_indices('/').rev().map(|(i, _)| &name[..i]);
        dirs.find_map(|dir| self.directories.get(dir))
            .map(Lead::LeftOut)
    }
}

/// Notes that share a name, or the only one that has it.
#[derive(Clone, Copy)]
enum Notes<'a> {
    One(&'a String),
    Many(&'a BTreeSet<String>),
}

impl<'a> Notes<'a> {
    fn of(notes: &'a BTreeSet<String>) -> Notes<'a> {
        match notes.first() {
            Some(only) if notes.len() == 1 => Notes::One(only),
            _ => Notes::Many(notes),
        }
    }
}

/// Where a link leads.
enum Lead<'a> {
    Note,
    Nothing,
    /// The files it may mean, none of them copied.
    LeftOut(&'a BTreeSet<String>),
    OtherName(&'a String),
    Several {
        copied: &'a BTreeSet<String>,
        left_out: &'a BTreeSet<String>,
    },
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
        self.collection.add(source, Some(path));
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

    fn at_path(&self, path: &str) -> Option<&String> {
        self.paths
            .get(path)
            .or_else(|| self.paths.get(&format!("{path}.md")))
    }

    fn wiki(&self, target: &str, source: &str, subtree: &str) -> Lead<'_> {
        // The server knows no directory of the note a link is in.
        let bare = target.strip_prefix("./").unwrap_or(target);
        let bare = bare.strip_prefix('/').unwrap_or(bare);
        let relative = target.starts_with("./") || target.starts_with("../");
        let named = |name: &str| {
            if !relative {
                return Some(name.to_string());
            }
            // Joined below the subtree, so that it cannot leave the collection unseen.
            let dir = source.rsplit_once('/').map_or("", |(dir, _)| dir);
            let path = joined(&format!("{subtree}/{dir}"), name)?;
            Some(path.strip_prefix(&format!("{subtree}/"))?.to_string())
        };
        // A title may hold a '#', so the whole target is tried before the part ahead of it.
        let before = bare.split_once('#').map(|(before, _)| before.trim());
        let targets = || [Some(bare), before].into_iter().flatten();
        let server = targets().find_map(|name| {
            let notes = self.titles.get(name).or_else(|| self.stems.get(name));
            self.at_path(name)
                .map(Notes::One)
                .or_else(|| notes.map(Notes::of))
        });
        // What the link names in the collection goes before all that the server finds. In
        // Obsidian a '#' always starts a heading.
        let meant = [before, Some(bare)]
            .into_iter()
            .flatten()
            .filter_map(named)
            .find_map(|name| self.collection.find(&name.to_lowercase()));
        match (meant, server) {
            (Some(Lead::OtherName(meant)), Some(Notes::One(only))) if meant == only => {
                self.found(only)
            }
            (Some(meant), _) => meant,
            (None, Some(notes)) => self.lead(notes),
            (None, None) => targets()
                .filter_map(named)
                .find_map(|name| self.folded_title(&name.to_lowercase()))
                .unwrap_or(Lead::Nothing),
        }
    }

    fn lead<'a>(&'a self, notes: Notes<'a>) -> Lead<'a> {
        match notes {
            Notes::One(only) => self.found(only),
            Notes::Many(copied) => Lead::Several {
                copied,
                left_out: &NONE,
            },
        }
    }

    /// The `read` tool finds a note by its title in any case; a link does not.
    fn folded_title(&self, name: &str) -> Option<Lead<'_>> {
        let notes = Notes::of(self.folded_titles.get(name)?);
        Some(match (self.lead(notes), notes) {
            (Lead::Note, Notes::One(only)) => Lead::OtherName(only),
            (lead, _) => lead,
        })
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
        if let Some(path) = self.at_path(&path) {
            return self.found(path);
        }
        let inside = path.strip_prefix(&format!("{subtree}/"));
        // Obsidian also takes such a link for a path from the top of the collection.
        [inside, Some(target.trim_end_matches('/'))]
            .into_iter()
            .flatten()
            .map(str::to_lowercase)
            .find_map(|name| {
                let meant = self.collection.find(&name);
                meant.or_else(|| self.folded_title(&name))
            })
            .unwrap_or(Lead::Nothing)
    }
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

/// Something the scanner met on a line.
#[derive(Clone, Copy)]
enum Found<'a> {
    Construct(Construct),
    /// The target of a wiki-link, without its shown text: that is the note's own words.
    Wiki(&'a str),
    /// The target of a Markdown link that is not a URL.
    Path(&'a str),
}

impl Found<'_> {
    fn text(&self) -> String {
        match self {
            Found::Construct(_) => String::new(),
            Found::Wiki(target) => format!("[[{target}]]"),
            Found::Path(target) => (*target).to_string(),
        }
    }
}

/// Calls `met` with each thing in `text` and its line number, and keeps none of them.
fn scan(text: &str, met: &mut dyn FnMut(usize, Found)) {
    let front = front_matter(text);
    let mut fence: Option<(char, usize)> = None;
    let mut in_comment = false;
    for (i, line) in text.lines().enumerate() {
        let number = i + 1;
        if i < front {
            // Obsidian's properties hold names and links, and no other Markdown.
            if line.starts_with("aliases:") || line.starts_with("alias:") {
                met(number, Found::Construct(Construct::Alias));
            }
            wiki_links(line, number, met);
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
                met(number, Found::Construct(Construct::Query));
            }
            continue;
        }
        if INLINE_QUERY.is_match(line) {
            met(number, Found::Construct(Construct::Query));
        }
        let line = &without_code(line);
        for _ in line.matches("%%") {
            in_comment = !in_comment;
            if in_comment {
                met(number, Found::Construct(Construct::Comment));
            }
        }
        for (is_there, construct) in [
            (line.contains("<%"), Construct::Template),
            (FIELD.is_match(line), Construct::Field),
            (CALLOUT.is_match(line), Construct::Callout),
        ] {
            if is_there {
                met(number, Found::Construct(construct));
            }
        }
        wiki_links(line, number, met);
        markdown_links(line, number, met);
    }
}

fn markdown_links(line: &str, number: usize, met: &mut dyn FnMut(usize, Found)) {
    if !line.contains(']') {
        return;
    }
    // Where a `]` closes a `[`. Without one, what follows it is the note's own words.
    let mut open = 0usize;
    let mut closes = HashSet::new();
    let mut escaped = false;
    for (i, b) in line.bytes().enumerate() {
        match b {
            _ if escaped => {}
            b'[' => open += 1,
            b']' if open > 0 => {
                open -= 1;
                closes.insert(i);
            }
            _ => {}
        }
        escaped = b == b'\\' && !escaped;
    }
    let inline = INLINE
        .captures_iter(line)
        .filter(|caps| caps.get(0).is_some_and(|m| closes.contains(&m.start())));
    for caps in inline.chain(DEFINITION.captures_iter(line)) {
        let target = caps.get(1).or(caps.get(2)).map_or("", |m| m.as_str());
        if !SCHEME.is_match(target) {
            met(number, Found::Path(target));
        }
    }
}

/// How many lines the frontmatter takes: from a `---` on the first line to the next one.
fn front_matter(text: &str) -> usize {
    let mut lines = text.lines().map(str::trim_end);
    if lines.next() != Some("---") {
        return 0;
    }
    lines
        .position(|line| matches!(line, "---" | "..."))
        .map_or(0, |end| end + 2)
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

fn wiki_links(line: &str, number: usize, met: &mut dyn FnMut(usize, Found)) {
    for caps in WIKI.captures_iter(line) {
        let (_, [bang, inner]) = caps.extract();
        let before = &line[..caps.get(0).map_or(0, |all| all.start())];
        let slashes = before.len() - before.trim_end_matches('\\').len();
        if slashes % 2 == 1 {
            continue; // `\[[` is not a link.
        }
        // `[[target|shown text]]`; in a table the bar is written `\|`.
        let target = inner.split('|').next().unwrap_or_default();
        let target = target.trim_end_matches('\\').trim();
        if !bang.is_empty() {
            met(number, Found::Construct(Construct::Embed));
        }
        if let Some((_, part)) = target.split_once('#') {
            let construct = if part.trim_start().starts_with('^') {
                Construct::BlockLink
            } else {
                Construct::HeadingLink
            };
            met(number, Found::Construct(construct));
        }
        // `[[#Heading]]` stays in its own note.
        if !target.is_empty() && !target.starts_with('#') {
            met(number, Found::Wiki(target));
        }
    }
}
