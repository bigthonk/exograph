//! What the copied notes say that Exograph will not do for them: links that lead to no
//! note, and constructs only Obsidian acts on. The notes themselves are copied as they are.
//!
//! This is a line scanner for a report, not a Markdown parser. It skips fenced and
//! inline code, and knows wiki-links, inline links and link definitions.

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;
use std::sync::LazyLock;

use exograph::util::read_dir_entered;
use exograph::vault::parse_note;
use regex::Regex;

use super::copy::{MAX_NOTE_BYTES, Outcome, Work, read_source};
use super::plan::Plan;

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
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Trouble {
    /// Nothing in the vault or the collection has the name.
    Nothing,
    /// It names a file of the collection that is not copied.
    LeftOut(String),
    /// Exograph finds the note only by this path.
    OtherName(String),
    /// Several notes have the name.
    Several(Vec<String>),
}

/// A line of a note of the collection.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Place {
    pub source: String,
    pub line: usize,
}

pub struct Link {
    pub place: Place,
    /// As the note writes it.
    pub text: String,
    pub trouble: Trouble,
}

#[derive(Default)]
pub struct Survey {
    pub links: Vec<Link>,
    pub constructs: BTreeMap<Construct, Vec<Place>>,
    /// Files that could not be read again, so their links are not in the lists.
    pub unread: Vec<String>,
}

/// Reads the notes the plan puts, or finds, in the vault.
pub fn survey(plan: &Plan, work: &Work, collection: &Path, vault: &Path) -> Survey {
    let mut survey = Survey::default();
    let mut names = Names::default();
    names.add_vault(vault);
    let mut notes = Vec::new();
    for (file, outcome) in plan.files.iter().zip(&work.outcomes) {
        if matches!(outcome, Outcome::Refused(_)) {
            names.left_out.push(file.source.clone());
            continue;
        }
        match read_source(file, collection) {
            Ok(bytes) => {
                names.add(&file.destination, &bytes);
                notes.push((file, String::from_utf8_lossy(&bytes).into_owned()));
            }
            Err(_) => survey.unread.push(file.source.clone()),
        }
    }
    names
        .left_out
        .extend(plan.ignored.iter().map(|i| i.source.clone()));
    for (file, text) in &notes {
        let found = scan(text);
        for (line, construct) in found.constructs {
            survey.constructs.entry(construct).or_default().push(Place {
                source: file.source.clone(),
                line,
            });
        }
        for link in found.links {
            let trouble = match &link.target {
                Target::Wiki(target) => names.wiki(target, &plan.subtree),
                Target::Path(target) => names.path(target, &file.source, &plan.subtree),
            };
            if let Some(trouble) = trouble {
                survey.links.push(Link {
                    place: Place {
                        source: file.source.clone(),
                        line: link.line,
                    },
                    text: link.text,
                    trouble,
                });
            }
        }
    }
    survey
}

// ---------------------------------------------------------------------------
// Names
// ---------------------------------------------------------------------------

/// The names notes can be reached by, as the server's link rules have them (`Resolver`
/// of src/vault/index.rs): the path, the path without `.md`, the title, the file name.
#[derive(Default)]
struct Names {
    paths: BTreeSet<String>,
    titles: BTreeMap<String, BTreeSet<String>>,
    stems: BTreeMap<String, BTreeSet<String>>,
    /// Paths in the collection of what is not copied. A directory stands for all in it.
    left_out: Vec<String>,
}

impl Names {
    fn add(&mut self, path: &str, bytes: &[u8]) {
        // The title rule is the same for both layers; as a source, no lines are parsed.
        let title = parse_note(&format!("sources/{path}"), bytes, &[]).title;
        self.titles
            .entry(title)
            .or_default()
            .insert(path.to_string());
        let stem = without_md(path.rsplit('/').next().unwrap_or(path));
        self.stems
            .entry(stem.to_string())
            .or_default()
            .insert(path.to_string());
        self.paths.insert(path.to_string());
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
                    && entry.metadata().is_ok_and(|m| m.len() <= MAX_NOTE_BYTES)
                    && let Ok(bytes) = std::fs::read(entry.path())
                {
                    self.add(&rel, &bytes);
                }
            }
        }
    }

    fn wiki(&self, target: &str, subtree: &str) -> Option<Trouble> {
        let target = target.strip_prefix("./").unwrap_or(target);
        let target = target.strip_prefix('/').unwrap_or(target);
        // A title may hold a '#', so the whole target is tried before the part ahead of it.
        let before = target.split_once('#').map(|(before, _)| before.trim());
        let targets = || [Some(target), before].into_iter().flatten();
        for name in targets() {
            if self.paths.contains(name) || self.paths.contains(&format!("{name}.md")) {
                return None;
            }
            if let Some(notes) = self.titles.get(name).or_else(|| self.stems.get(name)) {
                return (notes.len() > 1)
                    .then(|| Trouble::Several(notes.iter().cloned().collect()));
            }
        }
        targets()
            .find_map(|name| self.by_obsidian(name, subtree))
            .or(Some(Trouble::Nothing))
    }

    /// Where a link of Obsidian led: to a path from the top of the collection or the end
    /// of one, whatever the case of its letters.
    fn by_obsidian(&self, name: &str, subtree: &str) -> Option<Trouble> {
        let wanted = name.to_lowercase();
        let is_it = |path: &str| {
            let path = path.to_lowercase();
            [path.as_str(), without_md(&path)].iter().any(|path| {
                path.strip_suffix(&wanted)
                    .is_some_and(|rest| rest.is_empty() || rest.ends_with('/'))
            })
        };
        let prefix = format!("{subtree}/");
        let copied = |path: &&String| path.strip_prefix(&prefix).is_some_and(is_it);
        if let Some(path) = self.paths.iter().find(copied) {
            return Some(Trouble::OtherName(path.clone()));
        }
        self.left_out(|path| is_it(path) || inside(&wanted, &path.to_lowercase()))
    }

    fn left_out(&self, is_it: impl Fn(&str) -> bool) -> Option<Trouble> {
        let path = self.left_out.iter().find(|path| is_it(path))?;
        Some(Trouble::LeftOut(path.clone()))
    }

    /// A link by path, from the directory of the note that holds it.
    fn path(&self, target: &str, source: &str, subtree: &str) -> Option<Trouble> {
        let target = percent_decoded(target.split(['#', '?']).next().unwrap_or(target));
        if target.is_empty() {
            return None;
        }
        let (dir, target) = match target.strip_prefix('/') {
            Some(target) => ("", target),
            None => (source.rsplit_once('/').map_or("", |(dir, _)| dir), &*target),
        };
        let Some(path) = joined(&format!("{subtree}/{dir}"), target) else {
            return Some(Trouble::Nothing);
        };
        if self.paths.contains(&path) || self.paths.contains(&format!("{path}.md")) {
            return None;
        }
        if let Some(path) = path.strip_prefix(&format!("{subtree}/"))
            && let Some(trouble) =
                self.left_out(|p| p == path || without_md(p) == path || inside(path, p))
        {
            return Some(trouble);
        }
        // Obsidian also takes such a link for a path from the top of the collection.
        self.by_obsidian(target.trim_end_matches('/'), subtree)
            .or(Some(Trouble::Nothing))
    }
}

fn without_md(path: &str) -> &str {
    path.strip_suffix(".md").unwrap_or(path)
}

fn inside(path: &str, dir: &str) -> bool {
    path.strip_prefix(dir)
        .is_some_and(|rest| rest.starts_with('/'))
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
                text: caps[0].to_string(),
                target: Target::Wiki(target.to_string()),
            });
        }
    }
}
