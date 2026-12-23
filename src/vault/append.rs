//! The one write: the core of `note_append` (contract 3.1, 4.1, 4.2 and 5.2).
//!
//! A call validates everything first, then writes in this order: the author record if
//! the author is new, one line of the session's write log, and the note, through a
//! temporary file renamed over it, so the note lands whole or not at all. One lock file
//! serialises the writers of a root, so of two calls that expect the same checksum
//! exactly one succeeds. Nothing here runs git or touches the index.

use std::fs::File;
use std::io::Write;
use std::path::{Path, PathBuf};

use super::authors::{ensure_record, no_caller, session_author_impl, settle_id};
use super::frontmatter::write_scalar;
use super::index::{MAX_NOTE_BYTES, NoteFile, Resolver, walk_notes, walk_sources};
use super::parse::{
    LineKind, RenderObservation, canonical_category, classify, heading_of, parse_line,
    render_observation, render_relation, split_lines, title_of,
};
use super::writelog::{LogLine, LoggedReadSet, ReadLine, append_line, append_read_line, left_out};
use super::{AppendRequest, Layer, NewObservation, NewRelation, Stamp, Writer};
use crate::access::{Caller, VaultId, default_write_vault, reach};
use crate::error::{Error, Result};
use crate::mcp::types::{AppendResult, Author, ReadSet, WrittenLine};
use crate::store::Root;
use crate::util::{
    NoteDate, create_private_dir, create_private_dir_all, format_rfc3339, is_lower_hex, line_id,
    new_private_file, note_checksum, parse_checksum, path_skeleton, random_hex, sha256_hex,
    unsafe_in_a_line, unsafe_in_a_path,
};

/// The most observations, and the most relations, one call may carry (tools-v2.json).
const MAX_LINES: usize = 50;
/// The longest text of one observation, in characters (tools-v2.json).
const MAX_TEXT_CHARS: usize = 2000;
/// The longest title, type, relation target, source title or unsourced marker of one
/// call, in characters. The schema bounds only the text of an observation; without a
/// bound here one argument could make a note too large for the reader.
const MAX_FIELD_CHARS: usize = 500;
/// The longest note path of a write, in bytes.
const MAX_PATH_BYTES: usize = 1024;
/// The most sources one observation cites (tools-v2.json), each at most once.
const MAX_SOURCES: usize = 20;
/// The longest line a write makes, in bytes. The caps on each field already bound a
/// line to about 50 KiB; this bounds what they leave open (a category or relation type
/// of any length, a long `at`), so that one call writes a bounded number of bytes.
const MAX_LINE_BYTES: usize = 64 * 1024;
/// How long a write waits for another writer of the same root.
const LOCK_WAIT: std::time::Duration = std::time::Duration::from_secs(30);

// ---------------------------------------------------------------------------
// Files
// ---------------------------------------------------------------------------

/// The longest file name the server makes, in bytes: the limit of the file systems it
/// runs on.
const MAX_FILE_NAME_BYTES: usize = 255;
/// How many random hex digits end a temporary name.
const TEMP_RANDOM_HEX: usize = 16;
/// What a temporary name adds to its stem at most: `.`, `.`, a 12-digit session,
/// `-`, the random digits and `.tmp`.
const TEMP_NAME_EXTRA: usize = 1 + 1 + 12 + 1 + TEMP_RANDOM_HEX + 4;
/// What the stem of a temporary name starts with when the file's own name is too long
/// to be part of it.
const LONG_NAME_MARKER: &str = "exograph-";

/// True when `tag` may be the tag of a temporary name: a session (12 lowercase hex
/// digits) or `author`.
fn is_temp_tag(tag: &str) -> bool {
    tag == "author" || (tag.len() == 12 && is_lower_hex(tag))
}

/// The stem of the temporary names of a file called `name`: `name` itself, or, when
/// that would make a temporary name longer than a file name may be, the marker and 16
/// hex digits of the name's SHA-256. Every file the server writes is called `*.md`, so
/// a stem of the second kind is never the name of a file.
fn temp_stem(name: &str) -> String {
    if name.len() + TEMP_NAME_EXTRA <= MAX_FILE_NAME_BYTES {
        name.to_string()
    } else {
        format!("{LONG_NAME_MARKER}{}", &sha256_hex(name.as_bytes())[..16])
    }
}

/// True when `candidate` is a temporary name the server gives a write of a file whose
/// [`temp_stem`] is `stem`: exactly `.<stem>.<tag>-<16 lowercase hex digits>.tmp`, the
/// tag a session or `author` ([`is_temp_tag`]).
fn is_temp_name_of(candidate: &str, stem: &str) -> bool {
    candidate
        .strip_prefix('.')
        .and_then(|rest| rest.strip_prefix(stem))
        .and_then(|rest| rest.strip_prefix('.'))
        .and_then(|rest| rest.strip_suffix(".tmp"))
        .and_then(|rest| rest.split_once('-'))
        .is_some_and(|(tag, random)| {
            is_temp_tag(tag) && random.len() == TEMP_RANDOM_HEX && is_lower_hex(random)
        })
}

/// Git pathspecs that leave out every name of the shape [`write_atomically`] gives a
/// temporary file, in any directory of a vault, whatever file it was for. A hosted
/// commit stages the vault with these, so a file a killed writer left behind never
/// enters the vault's history.
pub(crate) fn temp_name_excludes() -> [String; 2] {
    let hex = |n: usize| "[0-9a-f]".repeat(n);
    let random = hex(TEMP_RANDOM_HEX);
    [
        format!(":(exclude,glob)**/.*.{}-{random}.tmp", hex(12)),
        format!(":(exclude,glob)**/.*.author-{random}.tmp"),
    ]
}

/// Writes `bytes` to `path` through a temporary file in the same directory that is
/// flushed and then renamed over it: a reader sees the old content or the new, never a
/// part. The temporary name starts with a dot and does not end in `.md`, so the indexer
/// never takes it for a note.
///
/// The temporary name is `.<stem>.<tag>-<16 random hex digits>.tmp`, the stem the
/// file's name or, for a long name, a fixed-length hash of it ([`temp_stem`]), so the
/// temporary name is never longer than a file name may be. `tag` is the writer's
/// session or `author`. The file is created only if no entry of that name exists
/// (`O_EXCL`), which also refuses a symbolic link planted there: a vault pulled from
/// elsewhere can hold links, and a write must never follow one out of the vault. It is
/// created readable by its owner only (contract 1).
pub(crate) fn write_atomically(path: &Path, bytes: &[u8], tag: &str) -> Result<()> {
    if !is_temp_tag(tag) {
        return Err(Error::internal(format!(
            "{tag:?} is not a session or `author`, so it cannot tag a temporary name"
        )));
    }
    let dir = path
        .parent()
        .ok_or_else(|| Error::internal(format!("{} has no directory", path.display())))?;
    let name = path
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    let stem = temp_stem(&name);
    // A writer that was killed between creating its temporary file and renaming it left
    // that file behind. Writers of a root take turns, so any such file here is stale,
    // and so is a link at such a name, which no writer makes. Only names of the exact
    // shape this function gives are taken: any other file is not the server's.
    if let Ok(entries) = std::fs::read_dir(dir) {
        for entry in entries.flatten() {
            let other = entry.file_name();
            if other.to_str().is_some_and(|o| is_temp_name_of(o, &stem))
                && entry
                    .file_type()
                    .is_ok_and(|t| t.is_file() || t.is_symlink())
            {
                let _ = std::fs::remove_file(entry.path());
            }
        }
    }
    let mut made = None;
    for _ in 0..8 {
        let suffix = random_hex(TEMP_RANDOM_HEX / 2)
            .map_err(|e| Error::internal(format!("the system's random source failed: {e}")))?;
        let temp = dir.join(format!(".{stem}.{tag}-{suffix}.tmp"));
        match new_private_file(&temp) {
            Ok(file) => {
                made = Some((temp, file));
                break;
            }
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(Error::io(format!("create {}", temp.display()), e)),
        }
    }
    let Some((temp, mut file)) = made else {
        return Err(Error::internal(format!(
            "no free temporary name was found in {}",
            dir.display()
        )));
    };
    let io = |what: &str, e| Error::io(format!("{what} {}", temp.display()), e);
    let result = (|| {
        file.write_all(bytes).map_err(|e| io("write", e))?;
        file.sync_all().map_err(|e| io("flush", e))?;
        drop(file);
        std::fs::rename(&temp, path)
            .map_err(|e| Error::io(format!("rename onto {}", path.display()), e))
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(&temp);
        return result;
    }
    // The rename is an entry in the directory: until the directory is flushed a crash
    // can bring back the old note, or no note, though the call reported success.
    sync_dir(dir)
}

/// Flushes the entries of `dir` to disk. On systems where a directory cannot be opened
/// as a file (Windows) the rename is already durable when it returns, and this does
/// nothing.
pub(crate) fn sync_dir(dir: &Path) -> Result<()> {
    #[cfg(test)]
    DIR_SYNCS.with(|d| d.borrow_mut().push(dir.to_path_buf()));
    #[cfg(unix)]
    {
        File::open(dir)
            .and_then(|d| d.sync_all())
            .map_err(|e| Error::io(format!("flush {}", dir.display()), e))?;
    }
    Ok(())
}

#[cfg(test)]
thread_local! {
    /// The directories [`sync_dir`] flushed on this thread, in order.
    static DIR_SYNCS: std::cell::RefCell<Vec<PathBuf>> = const { std::cell::RefCell::new(Vec::new()) };
}

/// The lock every write of a root holds from before it reads the note until after the
/// note is renamed into place: `<root>/.lock`, locked the way the indexer lease is. It
/// is not in `index/`, which may be deleted at any time: a lock on a deleted file
/// excludes nobody. The operating system releases it when the process ends, however it
/// ends.
pub(crate) struct WriteLock {
    _file: File,
}

/// Takes the root's write lock (`<root>/.lock`) as a write does, waiting as long as a
/// write waits for it: held until the value is dropped. For work that must not run
/// beside a write, such as removing a stale git lock in a vault.
pub(crate) fn hold_write_lock(root: &Root) -> Result<WriteLock> {
    WriteLock::acquire(root)
}

impl WriteLock {
    fn acquire(root: &Root) -> Result<WriteLock> {
        WriteLock::acquire_within(root, LOCK_WAIT)
    }

    fn acquire_within(root: &Root, wait: std::time::Duration) -> Result<WriteLock> {
        let path = root.write_lock_path();
        let file = std::fs::OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .open(&path)
            .map_err(|e| Error::io(format!("open {}", path.display()), e))?;
        let started = std::time::Instant::now();
        loop {
            match file.try_lock() {
                Ok(()) => return Ok(WriteLock { _file: file }),
                Err(std::fs::TryLockError::WouldBlock) if started.elapsed() < wait => {
                    std::thread::sleep(std::time::Duration::from_millis(2));
                }
                Err(std::fs::TryLockError::WouldBlock) => {
                    return Err(Error::internal(format!(
                        "another write has held {} for {} seconds",
                        path.display(),
                        wait.as_secs()
                    )));
                }
                Err(std::fs::TryLockError::Error(e)) => {
                    return Err(Error::io(format!("lock {}", path.display()), e));
                }
            }
        }
    }

    /// The next number of the write order of the vault `root` is narrowed to
    /// (contract 5.2): one more than the highest in the vault's log. Only the holder of
    /// this lock takes one, and it is in the log before the lock is let go, so the
    /// numbers order the writes of a vault as they were made, whatever their sessions
    /// and seconds, and no two log lines of a vault get the same number. Only an entry
    /// planted at [`MAX_ORDER`](super::writelog::MAX_ORDER) can leave no number to take.
    fn next_order(&self, root: &Root) -> Result<u64> {
        let last = super::writelog::last_order(root)?;
        if last >= super::writelog::MAX_ORDER {
            return Err(Error::internal(
                "the write order of the vault is at its largest number",
            ));
        }
        Ok(last + 1)
    }
}

// ---------------------------------------------------------------------------
// The target
// ---------------------------------------------------------------------------

/// Checks the note path of a write as text: a clean relative path to a `.md` file that
/// is not under `sources/`, not under a directory whose name starts with a dot, and
/// with no segment that starts with `-`.
pub(crate) fn check_note_path(note: &str) -> Result<()> {
    let refuse = |why: &str| Err(Error::refused(format!("note {note:?}: {why}")));
    if note.is_empty()
        || note.len() > MAX_PATH_BYTES
        || note.chars().any(|c| unsafe_in_a_path(c) || c == '\\')
    {
        return refuse(
            "not a path inside the vault (empty, too long, or with a control or invisible character)",
        );
    }
    if note.starts_with('/') {
        return refuse("the path must be relative to the vault");
    }
    let segments: Vec<&str> = note.split('/').collect();
    if segments
        .iter()
        .any(|s| s.is_empty() || *s == "." || *s == "..")
    {
        return refuse("the path leaves the vault or is not clean ('..', '.' or an empty segment)");
    }
    // A name that starts with `-` is read as an option by a command a person later
    // runs over the vault's files (`rm *`, `git add *` in that directory), at any
    // depth: the glob of a directory puts its own entries first. Repository ids are
    // held to the same rule (`config::validate_repo_id`).
    if segments.iter().any(|s| s.starts_with('-')) {
        return refuse("a file or directory name of the path starts with '-'");
    }
    let (file, dirs) = segments.split_last().expect("a path has a last segment");
    if !file.ends_with(".md") || *file == ".md" {
        return refuse("a note is a file whose name ends in .md");
    }
    if dirs.iter().any(|d| looks_hidden(d)) {
        return refuse(
            "it is under a directory whose name starts with a dot, or with a character that looks like one",
        );
    }
    if dirs.first().is_some_and(|d| looks_like_sources(d)) {
        return refuse(
            "notes under sources/ are immutable, and a directory whose name folds to or looks like sources is refused",
        );
    }
    Ok(())
}

/// True for a directory name that is `sources` or passes for it: in another case, in
/// a form a case-insensitive file system folds to it (`ſources`), or spelled with
/// look-alike characters (`ѕources`). Notes under it would be taken for, or shown as,
/// immutable sources (contract 4.1).
pub(crate) fn looks_like_sources(segment: &str) -> bool {
    path_skeleton(segment) == "sources"
}

/// True for a directory name that starts with a dot or with a character that passes
/// for one.
fn looks_hidden(segment: &str) -> bool {
    path_skeleton(segment).starts_with('.')
}

/// True when `<vault>/<first>` is, on disk, the directory `<vault>/sources` under
/// another spelling: a file system that folds names may take a name the text checks
/// do not know for `sources`.
fn same_dir_as_sources(vault: &Path, first: &str) -> bool {
    if first == "sources" {
        return false;
    }
    match (
        std::fs::canonicalize(vault.join(first)),
        std::fs::canonicalize(vault.join("sources")),
    ) {
        (Ok(a), Ok(b)) => a == b,
        _ => false,
    }
}

/// The file a checked note path names, after making sure that no part of it is a
/// symbolic link and that the directories that exist are inside the vault.
fn locate(root: &Root, note: &str) -> Result<PathBuf> {
    let vault = root.vault_dir();
    // A vault under `vaults/` is a directory of its own, never a link to one: the
    // indexer does not follow links, so what was written there would not show.
    match std::fs::symlink_metadata(&vault) {
        Ok(meta) if !meta.is_dir() => {
            return Err(Error::refused(format!(
                "vault {} is not a directory",
                root.vault_id()
            )));
        }
        Ok(_) => {}
        // A vault that does not exist yet holds nothing on the way to the note. It
        // is created, with git init, only once the write is known to land
        // ([`create_vault`]).
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(vault.join(note)),
        Err(e) => return Err(Error::io(format!("look at {}", vault.display()), e)),
    }
    create_private_dir_all(&vault)
        .map_err(|e| Error::io(format!("create {}", vault.display()), e))?;
    let vault = std::fs::canonicalize(&vault)
        .map_err(|e| Error::io(format!("resolve {}", vault.display()), e))?;
    let refuse = |why: String| Err(Error::refused(format!("note {note:?}: {why}")));
    let mut current = vault.clone();
    let segments: Vec<&str> = note.split('/').collect();
    for (i, segment) in segments.iter().enumerate() {
        current.push(segment);
        let last = i + 1 == segments.len();
        match std::fs::symlink_metadata(&current) {
            Ok(meta) if meta.file_type().is_symlink() => {
                return refuse(format!(
                    "{} is a symbolic link, and a write never follows one",
                    segments[..=i].join("/")
                ));
            }
            Ok(meta) if last && !meta.is_file() => {
                return refuse("it is not a file".to_string());
            }
            Ok(_) if last => {
                // On a file system that ignores case the file may be spelled another
                // way than the caller wrote it. The log and the index name a note by
                // its one true path.
                let real = std::fs::canonicalize(&current)
                    .map_err(|e| Error::io(format!("resolve {}", current.display()), e))?;
                let spelled = real
                    .strip_prefix(&vault)
                    .ok()
                    .map(|p| p.to_string_lossy().replace(std::path::MAIN_SEPARATOR, "/"));
                if spelled.as_deref() != Some(note) {
                    return Err(Error::invalid(
                        "note",
                        format!(
                            "note {note:?} is spelled {:?} in the vault",
                            spelled.unwrap_or_default()
                        ),
                    ));
                }
            }
            Ok(meta) if !last && !meta.is_dir() => {
                return refuse(format!("{} is not a directory", segments[..=i].join("/")));
            }
            Ok(_) => {
                // The directory as the file system spells it, which on a file system
                // that ignores case may differ from what the caller wrote.
                let real = std::fs::canonicalize(&current)
                    .map_err(|e| Error::io(format!("resolve {}", current.display()), e))?;
                let Ok(inside) = real.strip_prefix(&vault) else {
                    return refuse("it is outside the vault".to_string());
                };
                let spelled: Vec<String> = inside
                    .components()
                    .map(|c| c.as_os_str().to_string_lossy().into_owned())
                    .collect();
                if spelled.iter().any(|s| looks_hidden(s)) {
                    return refuse("it is under a directory whose name starts with a dot".into());
                }
                if spelled.first().is_some_and(|s| looks_like_sources(s))
                    || (i == 0 && same_dir_as_sources(&vault, segment))
                {
                    return refuse("notes under sources/ are immutable".to_string());
                }
                if spelled
                    .iter()
                    .map(String::as_str)
                    .ne(segments[..=i].iter().copied())
                {
                    return Err(Error::invalid(
                        "note",
                        format!(
                            "directory {:?} is spelled {:?} in the vault",
                            segments[..=i].join("/"),
                            spelled.join("/")
                        ),
                    ));
                }
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => break,
            Err(e) => return Err(Error::io(format!("look at {}", current.display()), e)),
        }
    }
    Ok(vault.join(note))
}

// ---------------------------------------------------------------------------
// Lines
// ---------------------------------------------------------------------------

/// The start of a value, for an error message: a refused megabyte is not repeated.
fn shown(value: &str) -> String {
    const SHOWN_CHARS: usize = 80;
    if value.chars().count() <= SHOWN_CHARS {
        return value.to_string();
    }
    let mut start: String = value.chars().take(SHOWN_CHARS).collect();
    start.push_str("...");
    start
}

fn invalid_line(index: usize, reason: impl Into<String>) -> Error {
    Error::InvalidLine {
        index,
        reason: reason.into(),
    }
}

fn is_word(s: &str, extra: &[char]) -> bool {
    let mut chars = s.chars();
    chars.next().is_some_and(|c| c.is_ascii_lowercase())
        && chars.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || extra.contains(&c))
}

fn valid_at(at: &str) -> bool {
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    if let Some(rest) = at.strip_prefix('m') {
        return digits(rest);
    }
    if let Some(rest) = at.strip_prefix("p.") {
        return digits(rest);
    }
    at.len() == 10 && NoteDate::parse(at).is_some()
}

/// Finds which notes a `src:` title names, reading titles from the vault once per call
/// and only when a line cites a source: first those of the notes under `sources/`,
/// which is all a valid citation needs, and the rest only to say why one is refused.
struct Sources<'a> {
    root: &'a Root,
    sources: Option<Resolver>,
    all: Option<Resolver>,
}

impl<'a> Sources<'a> {
    fn new(root: &'a Root) -> Sources<'a> {
        Sources {
            root,
            sources: None,
            all: None,
        }
    }

    fn titles(files: Vec<NoteFile>) -> Resolver {
        let mut resolver = Resolver::default();
        for file in files {
            if std::fs::metadata(&file.abs).is_ok_and(|m| m.len() > MAX_NOTE_BYTES) {
                continue;
            }
            let Ok(bytes) = std::fs::read(&file.abs) else {
                continue;
            };
            let text = String::from_utf8_lossy(&bytes);
            let lines = split_lines(&text);
            let (front, kinds) = classify(&lines);
            resolver.add(&file.rel, &title_of(&file.rel, &front, &lines, &kinds));
        }
        resolver
    }

    /// The layer of the note a source title resolves to, by the rule the indexer uses
    /// for `src:` citations (a note under `sources/` first), with the note's number
    /// among the notes under `sources/` when it is one of them; `None` when it names no
    /// note.
    fn layer_of(&mut self, title: &str) -> Result<Option<(Layer, Option<usize>)>> {
        if self.sources.is_none() {
            let files = walk_sources(&self.root.vault_dir())?;
            self.sources = Some(Sources::titles(files));
        }
        let sources = self.sources.as_ref().expect("just built");
        if let Some(i) = sources.resolve(title, true) {
            return Ok(Some((Layer::Source, Some(i))));
        }
        if self.all.is_none() {
            let (files, _) = walk_notes(&self.root.vault_dir())?;
            self.all = Some(Sources::titles(files));
        }
        let all = self.all.as_ref().expect("just built");
        Ok(all.resolve(title, true).map(|i| (all.layer(i), None)))
    }
}

/// Validates one observation and renders its canonical line.
fn observation_line(
    index: usize,
    o: &NewObservation,
    author: &Author,
    today: NoteDate,
    repo_ids: &[&str],
    sources: &mut Sources<'_>,
) -> Result<String> {
    let bad = |reason: String| Err(invalid_line(index, reason));
    if !is_word(&o.category, &['_', '-']) {
        return bad(format!(
            "category {:?}: a lowercase letter, then lowercase letters, digits, '_' or '-'",
            shown(&o.category)
        ));
    }
    if o.category == "x" {
        return bad("category \"x\" would be read as a checkbox".into());
    }
    if o.text.chars().any(unsafe_in_a_line) {
        return bad(
            "the text holds a line break, a control character or an invisible or text-direction character"
                .into(),
        );
    }
    let text = o.text.trim();
    if text.is_empty() {
        return bad("the text is empty".into());
    }
    if text.chars().count() > MAX_TEXT_CHARS {
        return bad(format!(
            "the text is longer than {MAX_TEXT_CHARS} characters"
        ));
    }
    let parse_date = |field: &str, value: &Option<String>| -> Result<Option<NoteDate>> {
        match value {
            None => Ok(None),
            Some(v) => NoteDate::parse(v).map(Some).ok_or_else(|| {
                invalid_line(
                    index,
                    format!("{field} {v:?} is not YYYY, YYYY-MM or YYYY-MM-DD"),
                )
            }),
        }
    };
    let date = parse_date("date", &o.date)?.unwrap_or(today);
    let effective = match (
        parse_date("effective_from", &o.effective_from)?,
        parse_date("effective_to", &o.effective_to)?,
    ) {
        (None, None) => None,
        (None, Some(_)) => return bad("effective_to needs effective_from".into()),
        (Some(from), Some(to)) if to.first_day() <= from.first_day() => {
            return bad(format!(
                "effective_to {to} is exclusive and must be later than effective_from {from}"
            ));
        }
        (Some(from), to) => Some((from, to)),
    };
    let unsourced = match &o.unsourced {
        None => None,
        Some(place) => {
            let place = place.trim();
            if place.is_empty()
                || place.chars().count() > MAX_FIELD_CHARS
                || place
                    .chars()
                    .any(|c| unsafe_in_a_line(c) || matches!(c, '(' | ')' | '[' | ']'))
            {
                return bad(format!(
                    "unsourced: say where it was said, on one line of at most {MAX_FIELD_CHARS} characters, without brackets"
                ));
            }
            Some(place)
        }
    };
    if unsourced.is_some() && !o.sources.is_empty() {
        return bad(
            "give sources or the unsourced marker, not both: the marker stands in for a source"
                .into(),
        );
    }

    // The text may hold anchors and links, and nothing the server writes itself.
    let probe = parse_line(1, &format!("- [probe] {text}"), repo_ids);
    let Some(read) = &probe.observation else {
        return bad("the text does not read as an observation".into());
    };
    let wrote_itself = [
        (read.provenance.is_some(), "a provenance tag"),
        (
            read.stamp.is_some() || text.contains("(by:"),
            "a (by:...) stamp",
        ),
        (
            probe.pointers.iter().any(|p| p.type_ == "src") || text.contains("src:[["),
            "a src: citation",
        ),
        (read.obs_date.is_some(), "a closing (date)"),
        (read.unsourced.is_some(), "an unsourced marker"),
        (
            read.effective.is_some() || text.contains("@effective"),
            "an @effective qualifier",
        ),
    ];
    if let Some((_, what)) = wrote_itself.iter().find(|(found, _)| *found) {
        return bad(format!(
            "the text holds {what}; the server writes that from the call's own fields"
        ));
    }
    if text.matches("code://").count() != probe.anchors.len() {
        return bad(
            "the text holds a code:// anchor that is not well formed (contract 4.3)".into(),
        );
    }
    if let Some(anchor) = probe
        .anchors
        .iter()
        .find(|a| !matches!(a.commit.len(), 40 | 64))
    {
        return bad(format!(
            "anchor {} must pin a full commit id of 40 or 64 hex digits",
            anchor.raw
        ));
    }

    if o.sources.len() > MAX_SOURCES {
        return bad(format!(
            "{} sources: an observation cites at most {MAX_SOURCES}",
            o.sources.len()
        ));
    }
    let mut cited: Vec<(&str, Option<&str>)> = Vec::with_capacity(o.sources.len());
    // The source notes cited, by number, with the place in each: one note named by its
    // title and by its path is the same source.
    let mut cited_notes: Vec<(usize, Option<&str>)> = Vec::with_capacity(o.sources.len());
    for source in &o.sources {
        let title = source.title.trim();
        if title.is_empty()
            || title.chars().count() > MAX_FIELD_CHARS
            || title
                .chars()
                .any(|c| unsafe_in_a_line(c) || matches!(c, '[' | ']' | '|'))
        {
            return bad(format!(
                "source {:?}: a title or path on one line of at most {MAX_FIELD_CHARS} characters, without brackets or '|'",
                shown(&source.title)
            ));
        }
        if let Some(at) = &source.at
            && !valid_at(at)
        {
            return bad(format!(
                "source {title:?}: at {:?} is not m<number>, YYYY-MM-DD or p.<number>",
                shown(at)
            ));
        }
        let note = match sources.layer_of(title)? {
            Some((Layer::Source, note)) => note,
            Some((Layer::Derived, _)) => {
                return bad(format!(
                    "source {title:?} is a derived note; a source must be a note under sources/"
                ));
            }
            None => {
                return bad(format!(
                    "source {title:?} does not name a note under sources/"
                ));
            }
        };
        let place = source.at.as_deref();
        if cited.contains(&(title, place))
            || note.is_some_and(|note| cited_notes.contains(&(note, place)))
        {
            return bad(format!(
                "source {title:?} is cited twice at the same place; cite each source once"
            ));
        }
        if let Some(note) = note {
            cited_notes.push((note, place));
        }
        cited.push((title, place));
    }
    if cited.is_empty() && probe.anchors.is_empty() && unsourced.is_none() {
        return bad(
            "no evidence: give a source under sources/, a code:// anchor in the text, or unsourced"
                .into(),
        );
    }

    // A line that replaces another is written `supersedes`, also when it was asked for
    // by the older name `superseded` (contract 4.4).
    let category = canonical_category(&o.category);
    let line = render_observation(&RenderObservation {
        category,
        effective,
        text,
        provenance: o.provenance,
        agent: author.actor_name(),
        author_id: &author.id,
        today,
        sources: cited.clone(),
        unsourced,
        date,
    });
    if line.len() > MAX_LINE_BYTES {
        return bad(format!(
            "the line would be {} bytes long; a line is at most {MAX_LINE_BYTES}",
            line.len()
        ));
    }
    // The line must read back as exactly what was asked for.
    let back = parse_line(1, &line, repo_ids);
    let stamp = Stamp {
        name: author.actor_name().to_string(),
        author_id: Some(author.id.clone()),
        date: today,
    };
    let reads_back = back.observation.as_ref().is_some_and(|b| {
        b.category == category
            && b.provenance == Some(o.provenance)
            && b.stamp.as_ref() == Some(&stamp)
            && b.obs_date == Some(date)
            && b.effective == effective
            && b.unsourced.as_deref() == unsourced
            && b.has_evidence
    }) && back.anchors == probe.anchors
        && back
            .pointers
            .iter()
            .filter(|p| p.type_ == "src")
            .map(|p| (p.target.as_str(), p.at.as_deref()))
            .eq(cited.iter().copied());
    if !reads_back {
        return bad("the line would not read back as it was given".into());
    }
    Ok(line)
}

/// Validates one relation and renders its line.
fn relation_line(index: usize, r: &NewRelation) -> Result<String> {
    let bad = |reason: String| Err(invalid_line(index, reason));
    if !is_word(&r.type_, &['_']) {
        return bad(format!(
            "relation type {:?}: a lowercase letter, then lowercase letters, digits or '_'",
            shown(&r.type_)
        ));
    }
    let target = r.target.trim();
    if target.is_empty()
        || target.chars().count() > MAX_FIELD_CHARS
        || target
            .chars()
            .any(|c| unsafe_in_a_line(c) || matches!(c, '[' | ']' | '|'))
    {
        return bad(format!(
            "relation target {:?}: a note title on one line of at most {MAX_FIELD_CHARS} characters, without brackets or '|'",
            shown(&r.target)
        ));
    }
    let line = render_relation(&r.type_, target);
    if line.len() > MAX_LINE_BYTES {
        return bad(format!(
            "the line would be {} bytes long; a line is at most {MAX_LINE_BYTES}",
            line.len()
        ));
    }
    let back = parse_line(1, &line, &[]);
    let reads_back = back.observation.is_none()
        && back.pointers.len() == 1
        && back.pointers[0].type_ == r.type_
        && back.pointers[0].target == target
        && back.pointers[0].to_line_id.is_none();
    if !reads_back {
        return bad("the relation would not read back as it was given".into());
    }
    Ok(line)
}

// ---------------------------------------------------------------------------
// Placing lines in a note
// ---------------------------------------------------------------------------

/// A note with lines inserted.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Inserted {
    bytes: Vec<u8>,
    /// 1-based line number of the first inserted line that came from the caller.
    first: u32,
    /// Number of lines of the original before the insertion point.
    before: u32,
    /// Lines added in all: the caller's, and any heading or blank line.
    added: u32,
}

/// Inserts `lines` at the end of the section headed `## <heading>`, or creates that
/// section at the end of the file. No existing byte changes: the result is the original
/// with one run of bytes inserted.
fn insert_block(original: &[u8], heading: &str, lines: &[String]) -> Inserted {
    // Byte ranges of the lines: (start, end without the line end, start of the next).
    let mut ranges: Vec<(usize, usize, usize)> = Vec::new();
    let mut start = 0;
    while start < original.len() {
        let end = original[start..]
            .iter()
            .position(|b| *b == b'\n')
            .map_or(original.len(), |p| start + p);
        ranges.push((start, end, (end + 1).min(original.len())));
        start = end + 1;
    }
    let eol = match ranges.first() {
        Some((_, end, _)) if *end > 0 && original.get(*end - 1) == Some(&b'\r') => "\r\n",
        _ => "\n",
    };
    let texts: Vec<String> = ranges
        .iter()
        .map(|(s, e, _)| {
            let line = String::from_utf8_lossy(&original[*s..*e]);
            line.strip_suffix('\r').unwrap_or(&line).to_string()
        })
        .collect();
    let refs: Vec<&str> = texts.iter().map(String::as_str).collect();
    let (_, kinds) = classify(&refs);
    let level_of = |i: usize| -> Option<(usize, &str)> {
        (kinds[i] == LineKind::Text)
            .then(|| heading_of(refs[i]))
            .flatten()
    };
    let section = (0..refs.len()).find(|i| level_of(*i) == Some((2, heading)));

    let mut insert = String::new();
    let (offset, before, first);
    match section {
        Some(head) => {
            let end = (head + 1..refs.len())
                .find(|i| level_of(*i).is_some_and(|(level, _)| level <= 2))
                .unwrap_or(refs.len());
            let last = (head..end)
                .rev()
                .find(|i| !refs[*i].trim().is_empty())
                .unwrap_or(head);
            let (_, line_end, next) = ranges[last];
            offset = next;
            before = last as u32 + 1;
            if next == line_end {
                // The last line of the file has no line end yet.
                insert.push_str(eol);
            }
            let mut at = before + 1;
            if last == head {
                insert.push_str(eol);
                at += 1;
            }
            first = at;
            for line in lines {
                insert.push_str(line);
                insert.push_str(eol);
            }
            if refs.get(last + 1).is_some_and(|l| !l.trim().is_empty()) {
                insert.push_str(eol);
            }
        }
        None => {
            offset = original.len();
            before = refs.len() as u32;
            if !original.is_empty() && !original.ends_with(b"\n") {
                insert.push_str(eol);
            }
            let mut at = before + 1;
            if refs.last().is_some_and(|l| !l.trim().is_empty()) {
                insert.push_str(eol);
                at += 1;
            }
            insert.push_str(&format!("## {heading}{eol}{eol}"));
            first = at + 2;
            for line in lines {
                insert.push_str(line);
                insert.push_str(eol);
            }
        }
    }
    let mut bytes = Vec::with_capacity(original.len() + insert.len());
    bytes.extend_from_slice(&original[..offset]);
    bytes.extend_from_slice(insert.as_bytes());
    bytes.extend_from_slice(&original[offset..]);
    let added = (crate::text::count_lines(&bytes) - crate::text::count_lines(original)) as u32;
    Inserted {
        bytes,
        first,
        before,
        added,
    }
}

/// The frontmatter and heading of a note `note_append` creates (contract 4.1).
fn new_note_head(title: &str, type_: &str, agent: &str, today: NoteDate) -> String {
    format!(
        "---\ntitle: {}\ntype: {}\nderived: true\nauthor: {}\ncreated: {today}\n---\n# {title}\n",
        write_scalar(title),
        write_scalar(type_),
        write_scalar(agent),
    )
}

// ---------------------------------------------------------------------------
// The call
// ---------------------------------------------------------------------------

fn one_line_argument(field: &str, value: &Option<String>) -> Result<Option<String>> {
    match value {
        None => Ok(None),
        Some(v)
            if v.trim().is_empty()
                || v.chars().count() > MAX_FIELD_CHARS
                || v.chars().any(unsafe_in_a_line) =>
        {
            Err(Error::invalid(
                field,
                format!(
                    "{field} must be one line of text of at most {MAX_FIELD_CHARS} characters, not empty, without control, invisible or text-direction characters"
                ),
            ))
        }
        Some(v) => Ok(Some(v.trim().to_string())),
    }
}

/// The longest `model` argument, in bytes. The model is hashed into the author id, so
/// an unbounded one is an unbounded search space and an unbounded record.
const MAX_MODEL_BYTES: usize = 200;

fn valid_model(model: &str) -> bool {
    if model.len() > MAX_MODEL_BYTES {
        return false;
    }
    let Some((provider, name)) = model.split_once('/') else {
        return false;
    };
    let provider_ok = !provider.is_empty()
        && provider
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || matches!(c, '.' | '_' | '-'));
    let name_ok = !name.is_empty()
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | ':' | '-'));
    provider_ok && name_ok
}

/// Creates the vault that does not exist yet, as a git working tree of its own
/// (contract 7.2). A vault that exists is left as it is, unless it is what a writer of
/// an older version killed before its `git init` finished left
/// ([`left_by_a_killed_creation`]): then `git init` is run in it, in place. Nothing
/// was ever written to such a vault, and `git init` only adds what is missing.
///
/// The vault is built whole under a temporary name beside it, the directory and its
/// `.git`, and then renamed into place, so a writer killed at any moment leaves either
/// no vault or a vault that is a repository; never a vault without one. What such a
/// kill leaves under a temporary name is removed by the next creation of a vault in the
/// same directory.
fn create_vault(root: &Root) -> Result<()> {
    let dir = root.vault_dir();
    match std::fs::symlink_metadata(&dir) {
        Ok(meta) if left_by_a_killed_creation(&meta, &dir) => {
            return crate::git::init_working_tree(&dir);
        }
        Ok(_) => return Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(Error::io(format!("look at {}", dir.display()), e)),
    }
    let Some(parent) = dir.parent() else {
        return Err(Error::internal(format!(
            "vault directory {} has no parent",
            dir.display()
        )));
    };
    create_private_dir_all(parent)
        .map_err(|e| Error::io(format!("create {}", parent.display()), e))?;
    remove_unfinished_vaults(parent);
    let suffix = random_hex(6)
        .map_err(|e| Error::internal(format!("the system's random source failed: {e}")))?;
    // The vault's name is not in the temporary name, so a vault whose name is as long
    // as a file name may be can still be built.
    let temp = parent.join(format!("{NEW_VAULT_PREFIX}{suffix}"));
    // Made private before `git init` fills it, so nothing in it is ever open to others.
    let made = create_private_dir(&temp)
        .map_err(|e| Error::io(format!("create {}", temp.display()), e))
        .and_then(|()| crate::git::init_working_tree(&temp))
        .and_then(|()| {
            std::fs::rename(&temp, &dir).map_err(|e| {
                Error::io(format!("rename {} to {}", temp.display(), dir.display()), e)
            })
        });
    if let Err(e) = made {
        // Nothing half-made is left for the next write to take for a vault.
        let _ = std::fs::remove_dir_all(&temp);
        return Err(e);
    }
    Ok(())
}

/// True when `dir`, whose metadata is `meta`, is what an older version's writer killed
/// before its `git init` finished left: a directory (not a link), private (mode 0700
/// on Unix, as the server makes its directories) and holding nothing, or nothing but a
/// `.git` directory (not a link) that has no `HEAD` yet. Any other vault, such as one
/// that holds notes, or an empty directory made by hand with the usual mode, is not.
fn left_by_a_killed_creation(meta: &std::fs::Metadata, dir: &Path) -> bool {
    #[cfg(unix)]
    let private = std::os::unix::fs::PermissionsExt::mode(&meta.permissions()) & 0o777 == 0o700;
    #[cfg(not(unix))]
    let private = true;
    if !meta.is_dir() || !private {
        return false;
    }
    let Ok(entries) = std::fs::read_dir(dir) else {
        return false;
    };
    let mut names = Vec::new();
    for entry in entries {
        let Ok(entry) = entry else {
            return false;
        };
        names.push(entry.file_name());
        if names.len() > 1 {
            return false;
        }
    }
    match names.first() {
        None => true,
        Some(name) if name == ".git" => {
            let git = dir.join(".git");
            std::fs::symlink_metadata(&git).is_ok_and(|m| m.is_dir())
                && std::fs::symlink_metadata(git.join("HEAD"))
                    .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound)
        }
        Some(_) => false,
    }
}

/// The start of the temporary name a vault is built under ([`create_vault`]):
/// `.new-vault.<12 hex digits>`, in the directory the vault goes to. A name that
/// begins with a dot is never taken for a vault (`Root::vaults_on_disk`).
const NEW_VAULT_PREFIX: &str = ".new-vault.";

/// Removes, from `parent`, what a creation killed before its rename left: a directory
/// (not a link) named exactly as [`create_vault`] names its temporary directory,
/// holding nothing but a `.git`, or nothing. Anything else is left alone, and a failure
/// is ignored: the leftover is never read.
///
/// Every creation holds the root's write lock (`<root>/.lock`), so no other writer is
/// building a vault under such a name meanwhile.
fn remove_unfinished_vaults(parent: &Path) {
    let Ok(entries) = std::fs::read_dir(parent) else {
        return;
    };
    for entry in entries.flatten() {
        let file_name = entry.file_name();
        let Some(hex) = file_name
            .to_str()
            .and_then(|n| n.strip_prefix(NEW_VAULT_PREFIX))
        else {
            continue;
        };
        if hex.len() != 12 || !is_lower_hex(hex) {
            continue;
        }
        let path = entry.path();
        if !std::fs::symlink_metadata(&path).is_ok_and(|m| m.is_dir()) {
            continue;
        }
        let only_git = std::fs::read_dir(&path)
            .is_ok_and(|inner| inner.flatten().all(|e| e.file_name() == ".git"));
        if only_git {
            let _ = std::fs::remove_dir_all(&path);
        }
    }
}

/// The vault a write goes to (contract 7.3): the one `vault` names, else the chain's
/// own private vault. `invalid_argument` on field `vault` for text that is no vault
/// id; `refused` when there is no caller to take a default from.
pub(crate) fn target_vault(caller: Option<&Caller>, vault: Option<&str>) -> Result<VaultId> {
    match vault {
        Some(text) => VaultId::parse(text),
        None => match caller {
            Some(caller) => Ok(default_write_vault(&caller.chain)),
            None => Err(no_caller()),
        },
    }
}

/// `Ok` when `caller` may write to `vault`; else `refused`, with the reason. The check
/// `note_append` makes before it looks at anything else.
pub(crate) fn may_write(root: &Root, caller: Option<&Caller>, vault: &VaultId) -> Result<()> {
    let Some(caller) = caller else {
        return Err(no_caller());
    };
    let reach = reach(&root.config, &caller.chain)?;
    if !reach.can_write(vault) {
        return Err(Error::refused(format!(
            "{} may not write to vault {vault}",
            caller.chain
        )));
    }
    Ok(())
}

pub(crate) fn append_impl(
    root: &Root,
    writer: &Writer<'_>,
    request: &AppendRequest,
    read_set: &ReadSet,
    detailed: bool,
) -> Result<AppendResult> {
    // 1. Who may write, and where (contract 7.3). A vault outside the caller's write
    // reach is `refused` whether or not it exists, so the answer says nothing about
    // which vaults there are.
    let vault_id = target_vault(writer.caller, request.vault.as_deref())?;
    may_write(root, writer.caller, &vault_id)?;
    // A directory of the vault spelled otherwise on disk is another name's (A2).
    root.checked_vault_dir(&vault_id)?;
    let Some(narrowed) = root.for_vault(&vault_id) else {
        // The check above passed, so the directory changed between the two looks.
        return Err(Error::refused(format!(
            "the directory of vault {vault_id} changed on disk during the write, so nothing was written"
        )));
    };
    let root = &narrowed;
    check_note_path(&request.note)?;

    // 2. The rules of the schema that need no file.
    if request.observations.is_empty() && request.relations.is_empty() {
        return Err(Error::invalid(
            "observations",
            "give at least one observation or relation",
        ));
    }
    if request.observations.len() > MAX_LINES {
        return Err(Error::invalid(
            "observations",
            format!("at most {MAX_LINES} observations in one call"),
        ));
    }
    if request.relations.len() > MAX_LINES {
        return Err(Error::invalid(
            "relations",
            format!("at most {MAX_LINES} relations in one call"),
        ));
    }
    if let Some(expected) = &request.expected_checksum
        && parse_checksum(expected).is_none()
    {
        return Err(Error::invalid(
            "expected_checksum",
            "expected_checksum is sha256: and 64 lowercase hex digits",
        ));
    }
    let title = one_line_argument("title", &request.title)?;
    let type_ = one_line_argument("type", &request.type_)?;
    if let Some(model) = &request.model
        && !valid_model(model)
    {
        return Err(Error::invalid(
            "model",
            format!(
                "model is provider/model of at most {MAX_MODEL_BYTES} characters, such as anthropic/claude-fable-5-2"
            ),
        ));
    }
    let author = session_author_impl(root, writer.caller, request.model.as_deref(), writer.client)?;

    // From here on one writer at a time.
    let lock = WriteLock::acquire(root)?;
    // A server that stopped waiting for its calls makes no write it might not finish
    // before it exits; one under way when it closes is waited for.
    let Some(_turn) = root.writes().enter() else {
        return Err(Error::internal(
            "the server is closing, so the write was not made; nothing was written",
        ));
    };
    let (author, salt) = settle_id(root, author)?;
    let path = locate(root, &request.note)?;
    let existing = match std::fs::metadata(&path) {
        Ok(meta) if meta.len() > MAX_NOTE_BYTES => {
            return Err(Error::refused(format!(
                "note {:?} is larger than {MAX_NOTE_BYTES} bytes and is not written to",
                request.note
            )));
        }
        Ok(_) => Some(
            std::fs::read(&path).map_err(|e| Error::io(format!("read {}", path.display()), e))?,
        ),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => None,
        Err(e) => return Err(Error::io(format!("look at {}", path.display()), e)),
    };
    match (&existing, &title) {
        (Some(_), Some(_)) => {
            return Err(Error::invalid(
                "title",
                format!(
                    "note {:?} exists; title is only for creating a note",
                    request.note
                ),
            ));
        }
        (None, None) => {
            return Err(Error::invalid(
                "title",
                format!(
                    "note {:?} does not exist; give a title to create it",
                    request.note
                ),
            ));
        }
        _ => {}
    }
    if let (None, Some(title)) = (&existing, &title) {
        // A new note must not take a name that links already resolve by: a note of the
        // same title at an earlier path would become what every `[[Title]]` means.
        let (files, _) = walk_notes(&root.vault_dir())?;
        let known = Sources::titles(files);
        if let Some(taken) = known.resolve(title, false)
            && known.path(taken) != request.note
        {
            return Err(Error::invalid(
                "title",
                format!(
                    "title {:?} already names the note {:?}; links to it would become ambiguous, so choose another title or append to that note",
                    shown(title),
                    known.path(taken)
                ),
            ));
        }
    }
    if existing.is_some() && type_.is_some() {
        return Err(Error::invalid(
            "type",
            format!(
                "note {:?} exists; type is only for creating a note",
                request.note
            ),
        ));
    }

    // 3. Every line, observations first.
    let repo_ids: Vec<&str> = root.config.repos.iter().map(|r| r.id.as_str()).collect();
    let mut sources = Sources::new(root);
    let mut observations = Vec::with_capacity(request.observations.len());
    for (i, o) in request.observations.iter().enumerate() {
        observations.push(observation_line(
            i,
            o,
            &author,
            writer.today,
            &repo_ids,
            &mut sources,
        )?);
    }
    let mut relations = Vec::with_capacity(request.relations.len());
    for (i, r) in request.relations.iter().enumerate() {
        relations.push(relation_line(request.observations.len() + i, r)?);
    }

    // 4. The checksum guard.
    let before = existing.as_deref().map(note_checksum);
    match (&before, &request.expected_checksum) {
        (Some(current), Some(expected)) if current == expected => {}
        (Some(current), Some(_)) => {
            return Err(Error::StaleChecksum {
                checksum: current.clone(),
                message: format!(
                    "note {:?} changed since it was read; read it again and retry",
                    request.note
                ),
            });
        }
        (Some(current), None) => {
            return Err(Error::StaleChecksum {
                checksum: current.clone(),
                message: format!(
                    "note {:?} exists; pass its checksum as expected_checksum",
                    request.note
                ),
            });
        }
        (None, Some(_)) => {
            return Err(Error::not_found(format!(
                "note {:?} does not exist; omit expected_checksum and give a title to create it",
                request.note
            )));
        }
        (None, None) => {}
    }

    // The note as it will be.
    let base = match (&existing, &title) {
        (Some(bytes), _) => bytes.clone(),
        (None, Some(title)) => new_note_head(
            title,
            type_.as_deref().unwrap_or("note"),
            author.actor_name(),
            writer.today,
        )
        .into_bytes(),
        (None, None) => {
            return Err(Error::internal(
                "a note that does not exist was given no title",
            ));
        }
    };
    let mut content = base;
    let mut first_observation = 0;
    if !observations.is_empty() {
        let inserted = insert_block(&content, "Observations", &observations);
        first_observation = inserted.first;
        content = inserted.bytes;
    }
    let mut first_relation = 0;
    if !relations.is_empty() {
        let inserted = insert_block(&content, "Relations", &relations);
        first_relation = inserted.first;
        if !observations.is_empty() && inserted.before < first_observation {
            first_observation += inserted.added;
        }
        content = inserted.bytes;
    }
    let after = note_checksum(&content);
    let lines: Vec<String> = observations.iter().chain(&relations).cloned().collect();
    let written: Vec<WrittenLine> = (0..observations.len() as u32)
        .map(|i| first_observation + i)
        .chain((0..relations.len() as u32).map(|i| first_relation + i))
        .zip(&lines)
        .map(|(line, text)| WrittenLine {
            line,
            line_id: line_id(text),
        })
        .collect();

    // The note as it will be must still be a note the reader takes: not too large, and
    // with every new line read where it was put.
    if content.len() as u64 > MAX_NOTE_BYTES {
        return Err(Error::refused(format!(
            "note {:?} would grow past {MAX_NOTE_BYTES} bytes, which is the largest note that is read; nothing was written",
            request.note
        )));
    }
    {
        let text = String::from_utf8_lossy(&content);
        let (parsed, _) = super::parse::parse_text(&request.note, &text, &content, &repo_ids);
        for (index, entry) in written.iter().enumerate() {
            let read = if index < observations.len() {
                parsed
                    .observations
                    .iter()
                    .any(|o| o.line == entry.line && o.line_id == entry.line_id)
            } else {
                parsed.pointers.iter().any(|p| p.line == entry.line)
            };
            if !read {
                return Err(invalid_line(
                    index,
                    format!(
                        "at line {} of note {:?} the line would not be read, because the section it goes to ends inside a code block that is never closed; close the block in the note first. Nothing was written",
                        entry.line, request.note
                    ),
                ));
            }
        }
    }

    // 5. The vault, the first time anything is written to it; then the author record,
    // the first time this author writes to it.
    create_vault(root)?;
    ensure_record(root, &author, salt.as_deref(), writer.today)?;

    // 6. The log line first, then the note.
    let write_id = format!("{}.{}", writer.session, writer.seq);
    let time = format_rfc3339(writer.now);
    let order = lock.next_order(root)?;
    append_line(
        root,
        writer.session_started,
        &LogLine {
            v: 1,
            id: &write_id,
            order,
            time: &time,
            session: writer.session,
            author: &author.id,
            credential: writer.caller.and_then(|c| c.credential.as_deref()),
            vault: &vault_id.to_string(),
            note: &request.note,
            before: before.as_deref(),
            after: &after,
            lines: &lines,
            served: LoggedReadSet::for_vault(&root.config, &vault_id.to_string(), read_set),
        },
    )?;
    // The notes that log leaves out, each in the log of its own vault, which is open
    // to exactly those who may know it (contract 5.2, 7.5). After the entry, so that a
    // failure here leaves an abandoned write whose number is spent.
    let written_vault = vault_id.to_string();
    for (of, notes) in left_out(&root.config, &written_vault, read_set) {
        let Some(other) = root.for_vault(&of) else {
            continue;
        };
        if !other.vault_dir().is_dir() {
            continue;
        }
        append_read_line(
            &other,
            writer.session,
            writer.session_started,
            &ReadLine {
                v: 1,
                write: &write_id,
                time: &time,
                vault: &written_vault,
                notes,
            },
        )?;
    }
    if let Some(dir) = path.parent() {
        create_private_dir_all(dir)
            .map_err(|e| Error::io(format!("create {}", dir.display()), e))?;
        // The text checks know the folds and look-alikes of `sources` they list; the
        // file system may fold others. A first directory that turns out to be
        // `sources` on disk is refused, and the log line just written is an abandoned
        // write (contract 5.2).
        let vault = root.vault_dir();
        if let Some(first) = request.note.split('/').next()
            && request.note.contains('/')
            && same_dir_as_sources(&vault, first)
        {
            return Err(Error::refused(format!(
                "note {:?}: notes under sources/ are immutable, and {first:?} is sources/ on this file system",
                request.note
            )));
        }
    }
    write_atomically(&path, &content, writer.session)?;

    Ok(AppendResult {
        vault: vault_id.to_string(),
        note: request.note.clone(),
        checksum: after,
        write_id,
        author,
        written,
        text: detailed.then_some(lines),
        served: detailed.then(|| read_set.clone()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::testkit::TestRoot;

    #[test]
    fn deleting_the_index_during_a_write_does_not_admit_a_second_writer() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        std::fs::create_dir_all(t.root.index_dir()).unwrap();
        let first = WriteLock::acquire(&t.root).unwrap();
        // The owner runs `rm -rf index/` while the first write is in flight.
        std::fs::remove_dir_all(t.root.index_dir()).unwrap();
        let wait = std::time::Duration::from_millis(50);
        assert!(
            WriteLock::acquire_within(&t.root, wait).is_err(),
            "a second writer got the lock while the first held it"
        );
        assert!(t.root.write_lock_path().is_file());
        assert!(!t.root.write_lock_path().starts_with(t.root.index_dir()));
        drop(first);
        WriteLock::acquire_within(&t.root, wait).unwrap();
    }

    /// D-2: a vault is renamed into place with its `.git` already in it, and what a
    /// creation killed before its rename left in the same directory, with or without
    /// its `.git`, is removed by the next creation there; anything else is left alone.
    #[test]
    fn a_vault_is_created_whole_and_a_killed_creation_is_swept() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let root = t
            .root
            .for_vault(&VaultId::parse("person/kim").unwrap())
            .unwrap();
        let dir = root.vault_dir();
        let parent = dir.parent().unwrap().to_path_buf();
        std::fs::create_dir_all(&parent).unwrap();
        // What creations killed after and before `git init` leave.
        let after_init = parent.join(".new-vault.0123456789ab");
        std::fs::create_dir_all(after_init.join(".git")).unwrap();
        let before_init = parent.join(".new-vault.ba9876543210");
        std::fs::create_dir_all(&before_init).unwrap();
        // Not of that shape, or holding more than a `.git`: never touched.
        let kept = [
            parent.join(".new-vault.0123456789ab.x"),
            parent.join(".new-vault.0123456789ag"),
            parent.join(".new-vault.0123456789a"),
            parent.join(".kim.0123456789ab.new-vault"),
        ];
        for k in &kept {
            std::fs::create_dir_all(k.join(".git")).unwrap();
        }
        let busy = parent.join(".new-vault.fedcba987654");
        std::fs::create_dir_all(busy.join(".git")).unwrap();
        std::fs::write(busy.join("note.md"), "# Note\n").unwrap();
        // A link at such a name is neither removed nor followed.
        #[cfg(unix)]
        let outside = {
            let outside = tmp.path().join("outside");
            std::fs::create_dir_all(outside.join(".git")).unwrap();
            std::os::unix::fs::symlink(&outside, parent.join(".new-vault.aaaaaaaaaaaa")).unwrap();
            outside
        };

        create_vault(&root).unwrap();
        assert!(
            dir.join(".git").join("HEAD").is_file(),
            "the vault is not a repository"
        );
        for leftover in [&after_init, &before_init] {
            assert!(!leftover.exists(), "{} is still there", leftover.display());
        }
        for k in kept.iter().chain([&busy]) {
            assert!(k.exists(), "{} was removed", k.display());
        }
        #[cfg(unix)]
        assert!(outside.join(".git").is_dir(), "the link was followed");
        // And the creation left no temporary directory of its own.
        let mut names: Vec<String> = std::fs::read_dir(&parent)
            .unwrap()
            .flatten()
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .filter(|n| n != ".new-vault.aaaaaaaaaaaa")
            .collect();
        names.sort();
        assert_eq!(
            names,
            [
                ".kim.0123456789ab.new-vault",
                ".new-vault.0123456789a",
                ".new-vault.0123456789ab.x",
                ".new-vault.0123456789ag",
                ".new-vault.fedcba987654",
                "alex",
                "kim"
            ]
        );
    }

    /// D-2: the temporary name a vault is built under does not grow with the vault's
    /// name, so a vault whose name is as long as a file name may be is still created.
    #[test]
    fn a_vault_with_a_name_of_255_bytes_is_created() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let name = "a".repeat(255);
        let root = t
            .root
            .for_vault(&VaultId::parse(&format!("person/{name}")).unwrap())
            .unwrap();
        create_vault(&root).unwrap();
        assert!(root.vault_dir().join(".git").join("HEAD").is_file());
    }

    /// D-2: a private vault directory that a writer of an older version killed before
    /// its `git init` finished left, empty or holding only a `.git` with no `HEAD`,
    /// becomes a repository. A vault that holds anything else, even without `.git`, is
    /// left as it is, and so is an empty directory made by hand with the usual mode and
    /// a `.git` that is a link.
    #[cfg(unix)]
    #[test]
    fn a_vault_left_by_a_killed_creation_becomes_a_repository_and_others_are_left_alone() {
        use std::os::unix::fs::PermissionsExt;
        let private = || std::fs::Permissions::from_mode(0o700);
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let vault = |id: &str| {
            let root = t.root.for_vault(&VaultId::parse(id).unwrap()).unwrap();
            std::fs::create_dir_all(root.vault_dir()).unwrap();
            root
        };

        let empty = vault("person/alex");
        std::fs::set_permissions(empty.vault_dir(), private()).unwrap();
        create_vault(&empty).unwrap();
        assert!(empty.vault_dir().join(".git").join("HEAD").is_file());

        let partial = vault("person/kim");
        std::fs::set_permissions(partial.vault_dir(), private()).unwrap();
        std::fs::create_dir_all(partial.vault_dir().join(".git/objects")).unwrap();
        create_vault(&partial).unwrap();
        assert!(partial.vault_dir().join(".git").join("HEAD").is_file());

        let filled = vault("org");
        std::fs::set_permissions(filled.vault_dir(), private()).unwrap();
        let note = filled.vault_dir().join("a.md");
        std::fs::write(&note, "# A\n").unwrap();
        create_vault(&filled).unwrap();
        assert!(!filled.vault_dir().join(".git").exists());
        assert_eq!(std::fs::read(&note).unwrap(), b"# A\n");

        let by_hand = vault("team/t");
        std::fs::set_permissions(by_hand.vault_dir(), std::fs::Permissions::from_mode(0o755))
            .unwrap();
        create_vault(&by_hand).unwrap();
        assert!(!by_hand.vault_dir().join(".git").exists());

        let linked = vault("person/lee");
        std::fs::set_permissions(linked.vault_dir(), private()).unwrap();
        let outside = tmp.path().join("outside");
        std::fs::create_dir_all(&outside).unwrap();
        std::os::unix::fs::symlink(&outside, linked.vault_dir().join(".git")).unwrap();
        create_vault(&linked).unwrap();
        assert_eq!(std::fs::read_dir(&outside).unwrap().count(), 0);
    }

    #[test]
    fn a_note_written_atomically_has_its_directory_flushed_after_the_rename() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("notes");
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("a.md");
        DIR_SYNCS.with(|d| d.borrow_mut().clear());
        write_atomically(&path, b"# A\n", SESSION).unwrap();
        assert_eq!(std::fs::read(&path).unwrap(), b"# A\n");
        let synced = DIR_SYNCS.with(|d| d.borrow().clone());
        assert_eq!(synced, vec![dir.clone()]);
        // A failed write flushes nothing and leaves no temporary file.
        DIR_SYNCS.with(|d| d.borrow_mut().clear());
        assert!(write_atomically(&tmp.path().join("missing/b.md"), b"x", SESSION).is_err());
        assert!(DIR_SYNCS.with(|d| d.borrow().is_empty()));
    }

    /// FS-3: a temporary file is created with `O_EXCL` under a random name; a link at
    /// a stale temporary name is swept, and nothing is ever written through one.
    #[cfg(unix)]
    #[test]
    fn a_temporary_file_never_follows_a_link() {
        use std::os::unix::fs::PermissionsExt;
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("notes");
        std::fs::create_dir_all(&dir).unwrap();
        let outside = tmp.path().join("outside.txt");
        std::fs::write(&outside, "keep").unwrap();
        let planted = dir.join(".a.md.0123456789ab-0123456789abcdef.tmp");
        std::os::unix::fs::symlink(&outside, &planted).unwrap();
        assert_eq!(
            new_private_file(&planted).unwrap_err().kind(),
            std::io::ErrorKind::AlreadyExists
        );
        let path = dir.join("a.md");
        write_atomically(&path, b"# A\n", SESSION).unwrap();
        assert_eq!(std::fs::read(&path).unwrap(), b"# A\n");
        assert_eq!(std::fs::read_to_string(&outside).unwrap(), "keep");
        assert!(std::fs::symlink_metadata(&planted).is_err(), "swept");
        let mode = std::fs::metadata(&path).unwrap().permissions().mode();
        assert_eq!(mode & 0o777, 0o600);
        let names: Vec<_> = std::fs::read_dir(&dir)
            .unwrap()
            .map(|e| e.unwrap().file_name())
            .collect();
        assert_eq!(names, ["a.md"]);
    }

    /// A session, the tag of the temporary names of a note's writes.
    const SESSION: &str = "8c41d2e09a7b";

    fn names_in(dir: &Path) -> Vec<String> {
        let mut names: Vec<String> = std::fs::read_dir(dir)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        names.sort();
        names
    }

    /// The temporary names are exact: `.<name>.<session or author>-<16 hex>.tmp`.
    /// Before a write only names of that shape for the same file are removed; files of
    /// any other name, the owner's own included, are kept.
    #[test]
    fn a_write_removes_only_the_exact_temporary_names_of_its_own_file() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("notes");
        std::fs::create_dir_all(&dir).unwrap();
        let stale = [
            ".a.md.0123456789ab-0123456789abcdef.tmp",
            ".a.md.author-0123456789abcdef.tmp",
        ];
        let kept = [
            ".a.md.tmp",
            ".a.md.draft.tmp",
            ".a.md.draft of the owner.tmp",
            ".a.md.t-0-0.tmp",
            ".a.md.0123456789ab-0123456789abcde.tmp",
            ".a.md.0123456789ab-0123456789abcdef0.tmp",
            ".a.md.0123456789ab-0123456789abcdef.tmp~",
            ".a.md.x.0123456789ab-0123456789abcdef.tmp",
            ".b.md.0123456789ab-0123456789abcdef.tmp",
            ".xa.md.0123456789ab-0123456789abcdef.tmp",
        ];
        for name in stale.iter().chain(&kept) {
            std::fs::write(dir.join(name), "text").unwrap();
        }
        write_atomically(&dir.join("a.md"), b"# A\n", SESSION).unwrap();
        let mut expected: Vec<String> = kept.iter().map(|n| n.to_string()).collect();
        expected.push("a.md".to_string());
        expected.sort();
        assert_eq!(names_in(&dir), expected);
        // Upper-case digits are not the server's either (a test of its own: on a file
        // system that ignores case it would be the same file as a lower-case one).
        assert!(!is_temp_name_of(
            ".a.md.0123456789AB-0123456789abcdef.tmp",
            "a.md"
        ));
        assert!(!is_temp_name_of(
            ".a.md.Author-0123456789abcdef.tmp",
            "a.md"
        ));
    }

    #[test]
    fn a_temporary_name_is_tagged_by_a_session_or_author_only() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("a.md");
        write_atomically(&path, b"# A\n", "author").unwrap();
        for tag in [
            "",
            "t",
            "8C41D2E09A7B",
            "8c41d2e09a7",
            "8c41d2e09a7b0",
            "a-b",
            "../x",
        ] {
            let refused = write_atomically(&path, b"# B\n", tag);
            assert!(refused.is_err(), "{tag:?}");
        }
        assert_eq!(std::fs::read(&path).unwrap(), b"# A\n");
        assert_eq!(names_in(tmp.path()), ["a.md"]);
    }

    /// A file whose name is as long as a file name may be (255 bytes) can be written:
    /// its temporary name has a stem of fixed length, and the leftovers of an earlier
    /// write of it are found by that stem.
    #[test]
    fn a_file_with_the_longest_name_is_written_and_its_leftovers_found() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("notes");
        std::fs::create_dir_all(&dir).unwrap();
        let short = MAX_FILE_NAME_BYTES - TEMP_NAME_EXTRA;
        for len in [short, short + 1, MAX_FILE_NAME_BYTES] {
            let name = format!("{}.md", "n".repeat(len - 3));
            let stem = temp_stem(&name);
            let temp = format!(".{stem}.{SESSION}-0123456789abcdef.tmp");
            assert!(temp.len() <= MAX_FILE_NAME_BYTES, "{len}: {temp}");
            std::fs::write(dir.join(&temp), "half a note").unwrap();
            write_atomically(&dir.join(&name), b"# N\n", SESSION).unwrap();
            assert_eq!(std::fs::read(dir.join(&name)).unwrap(), b"# N\n");
            assert_eq!(names_in(&dir), std::slice::from_ref(&name), "{len}");
            std::fs::remove_file(dir.join(&name)).unwrap();
        }
        // The stem of a long name is the marker and 16 hex digits, whatever the length.
        let long = temp_stem(&format!("{}.md", "n".repeat(250)));
        let longer = temp_stem(&format!("{}.md", "m".repeat(252)));
        assert_eq!(long.len(), LONG_NAME_MARKER.len() + 16);
        assert_eq!(longer.len(), long.len());
        assert_ne!(long, longer);
        assert!(!is_temp_name_of(
            &format!(".{longer}.{SESSION}-0123456789abcdef.tmp"),
            &long
        ));
    }

    fn lines(items: &[&str]) -> Vec<String> {
        items.iter().map(|s| s.to_string()).collect()
    }

    /// The result is the original with one run of bytes inserted.
    fn assert_only_inserted(original: &[u8], result: &[u8]) {
        let prefix = original
            .iter()
            .zip(result)
            .take_while(|(a, b)| a == b)
            .count();
        let suffix = original.len() - prefix;
        assert!(
            result.ends_with(&original[prefix..]) && result.len() >= prefix + suffix,
            "an existing byte changed:\n{:?}\n{:?}",
            String::from_utf8_lossy(original),
            String::from_utf8_lossy(result)
        );
    }

    fn insert(original: &str, heading: &str, items: &[&str]) -> (String, u32) {
        let inserted = insert_block(original.as_bytes(), heading, &lines(items));
        assert_only_inserted(original.as_bytes(), &inserted.bytes);
        let text = String::from_utf8(inserted.bytes).unwrap();
        // The reported line number is where the first line landed.
        let landed = split_lines(&text)[inserted.first as usize - 1];
        assert_eq!(landed, items[0], "line {} of {text:?}", inserted.first);
        assert_eq!(
            inserted.added as usize,
            split_lines(&text).len() - split_lines(original).len()
        );
        (text, inserted.first)
    }

    #[test]
    fn lines_go_to_the_end_of_their_section() {
        let note = "# T\n\n## Observations\n\n- [a] one\n\n## Relations\n\n- r [[X]]\n";
        let (text, first) = insert(note, "Observations", &["- [a] two", "- [a] three"]);
        assert_eq!(
            text,
            "# T\n\n## Observations\n\n- [a] one\n- [a] two\n- [a] three\n\n## Relations\n\n- r [[X]]\n"
        );
        assert_eq!(first, 6);
        let (text, first) = insert(note, "Relations", &["- s [[Y]]"]);
        assert!(text.ends_with("- r [[X]]\n- s [[Y]]\n"));
        assert_eq!(first, 10);
    }

    #[test]
    fn an_empty_section_gets_a_blank_line_first() {
        let (text, first) = insert(
            "# T\n\n## Observations\n\n## Relations\n",
            "Observations",
            &["- [a] x"],
        );
        assert_eq!(text, "# T\n\n## Observations\n\n- [a] x\n\n## Relations\n");
        assert_eq!(first, 5);
        let (text, _) = insert(
            "## Observations\n## Relations\n",
            "Observations",
            &["- [a] x"],
        );
        assert_eq!(text, "## Observations\n\n- [a] x\n\n## Relations\n");
        let (text, first) = insert("## Observations", "Observations", &["- [a] x"]);
        assert_eq!(text, "## Observations\n\n- [a] x\n");
        assert_eq!(first, 3);
    }

    #[test]
    fn a_missing_section_is_created_at_the_end() {
        let (text, first) = insert("# T\n\ntext\n", "Observations", &["- [a] x"]);
        assert_eq!(text, "# T\n\ntext\n\n## Observations\n\n- [a] x\n");
        assert_eq!(first, 7);
        let (text, first) = insert("# T\n\ntext", "Relations", &["- r [[X]]"]);
        assert_eq!(text, "# T\n\ntext\n\n## Relations\n\n- r [[X]]\n");
        assert_eq!(first, 7);
        let (text, first) = insert("# T\n\n", "Observations", &["- [a] x"]);
        assert_eq!(text, "# T\n\n## Observations\n\n- [a] x\n");
        assert_eq!(first, 5);
        let (text, first) = insert("", "Observations", &["- [a] x"]);
        assert_eq!(text, "## Observations\n\n- [a] x\n");
        assert_eq!(first, 3);
        // Observations are created after an existing Relations section: at the end.
        let (text, _) = insert("## Relations\n\n- r [[X]]\n", "Observations", &["- [a] x"]);
        assert_eq!(
            text,
            "## Relations\n\n- r [[X]]\n\n## Observations\n\n- [a] x\n"
        );
    }

    #[test]
    fn a_section_ends_at_the_next_heading_of_its_level_or_above() {
        let note = "## Observations\n\n- [a] one\n\n### Detail\n\n- [a] deep\n\n# Next\n\ntext\n";
        let (text, first) = insert(note, "Observations", &["- [a] x"]);
        assert_eq!(
            text,
            "## Observations\n\n- [a] one\n\n### Detail\n\n- [a] deep\n- [a] x\n\n# Next\n\ntext\n"
        );
        assert_eq!(first, 8);
        // Content that runs straight into the next heading gets a blank line after it.
        let (text, _) = insert(
            "## Observations\n- [a] one\n## Relations\n",
            "Observations",
            &["- [a] x"],
        );
        assert_eq!(
            text,
            "## Observations\n- [a] one\n- [a] x\n\n## Relations\n"
        );
    }

    #[test]
    fn headings_in_frontmatter_and_fences_are_not_sections() {
        let note = "---\ntitle: T\nnote: |\n  ## Observations\n---\n```\n## Observations\n```\n\n## Observations\n\n- [a] one\n";
        let (text, first) = insert(note, "Observations", &["- [a] x"]);
        assert!(text.ends_with("- [a] one\n- [a] x\n"));
        assert_eq!(first, 13);
        // Only the exact heading counts.
        for other in [
            "## Observations 2\n",
            "### Observations\n",
            "# Observations\n",
            "## observations\n",
            "##Observations\n",
        ] {
            let (text, _) = insert(other, "Observations", &["- [a] x"]);
            assert!(
                text.contains("\n## Observations\n\n- [a] x\n"),
                "{other:?}: {text:?}"
            );
        }
        let (text, _) = insert("## Observations ##  \n", "Observations", &["- [a] x"]);
        assert_eq!(text, "## Observations ##  \n\n- [a] x\n");
    }

    #[test]
    fn windows_line_ends_are_kept() {
        let note = "# T\r\n\r\n## Observations\r\n\r\n- [a] one\r\n";
        let inserted = insert_block(note.as_bytes(), "Observations", &lines(&["- [a] x"]));
        assert_only_inserted(note.as_bytes(), &inserted.bytes);
        assert_eq!(
            String::from_utf8(inserted.bytes).unwrap(),
            "# T\r\n\r\n## Observations\r\n\r\n- [a] one\r\n- [a] x\r\n"
        );
        assert_eq!(inserted.first, 6);
    }

    #[test]
    fn bytes_that_are_not_utf8_are_left_alone() {
        let mut note = b"# T \xff\xfe\n\n## Observations\n\n- [a] \xc3\x28 odd\n".to_vec();
        let inserted = insert_block(&note, "Observations", &lines(&["- [a] x"]));
        assert_only_inserted(&note, &inserted.bytes);
        note.extend_from_slice(b"- [a] x\n");
        assert_eq!(inserted.bytes, note);
        assert_eq!(inserted.first, 6);
    }

    #[test]
    fn note_paths() {
        for ok in [
            "a.md",
            "projects/pricing.md",
            "a/b/c/d.md",
            "sources.md",
            "sources-old/a.md",
            "my sources/a.md",
            ".hidden.md",
            "people/Å.md",
            "a-b.md",
            "x/a-.md",
            "\u{2010}a.md",
        ] {
            assert!(check_note_path(ok).is_ok(), "{ok}");
        }
        for refused in [
            "",
            "a",
            "a.txt",
            "a.md/",
            "/a.md",
            "/etc/passwd.md",
            "../a.md",
            "a/../b.md",
            "a/./b.md",
            "a//b.md",
            "./a.md",
            "sources/a.md",
            "sources/deep/a.md",
            "Sources/a.md",
            "SOURCES/a.md",
            ".exograph/authors/00000000.md",
            ".git/a.md",
            "a/.obsidian/b.md",
            "a\\b.md",
            "a\n.md",
            "a\0.md",
            ".md",
            "a/.md",
            "..",
            "a.MD",
            "-x.md",
            "--output=x.md",
            "-rf/x.md",
            "a/-x.md",
            "a/--b/c.md",
        ] {
            let err = check_note_path(refused).unwrap_err();
            assert_eq!(err.code(), "refused", "{refused:?}");
        }
    }

    /// The bound on the length of a note path, written through the tool call path.
    #[cfg(unix)]
    mod path_length {
        use std::path::Path;

        use serde_json::{Value, json};

        use crate::mcp::{Ctx, call_tool};
        use crate::store::testkit::{self, TestRoot, wait_for_lease};

        const CONFIG: &str = "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n";

        /// A root whose person is alex; a write by alex's agent goes to `person/alex`.
        fn root_of(dir: &Path) -> TestRoot {
            TestRoot::with_config(dir.join("root"), CONFIG).in_vault("person/alex")
        }

        /// A session of `agent:claude-code` acting for `person:alex` that holds the
        /// indexer lease.
        fn holder(t: &TestRoot) -> Ctx {
            drop(wait_for_lease(&t.root));
            testkit::open(t.root.clone(), Some("claude-code".to_string()), true).unwrap()
        }

        fn create(ctx: &mut Ctx, note: &str) -> crate::error::Result<Value> {
            let observation = json!({"category": "fact", "text": "hello", "provenance": "stated", "unsourced": "agent"});
            call_tool(
                ctx,
                "note_append",
                &json!({"note": note, "title": "Long", "observations": [observation]}),
            )
        }

        /// Every file and directory under `dir`, as paths relative to it, sorted.
        fn tree(dir: &Path) -> Vec<String> {
            let mut out = Vec::new();
            let mut pending = vec![dir.to_path_buf()];
            while let Some(d) = pending.pop() {
                let Ok(entries) = std::fs::read_dir(&d) else {
                    continue;
                };
                for e in entries.flatten() {
                    let path = e.path();
                    out.push(
                        path.strip_prefix(dir)
                            .unwrap()
                            .to_string_lossy()
                            .into_owned(),
                    );
                    if e.file_type().is_ok_and(|t| t.is_dir()) {
                        pending.push(path);
                    }
                }
            }
            out.sort();
            out
        }

        /// A note path of exactly `len` bytes: directories of 200 bytes and a file name
        /// that makes up the rest, every name shorter than the 255 bytes a file name may
        /// have.
        fn path_of_len(len: usize) -> String {
            let mut path = String::new();
            while len - path.len() > 200 + 1 + 100 {
                path.push_str(&"d".repeat(200));
                path.push('/');
            }
            let file = len - path.len();
            path.push_str(&"f".repeat(file - 3));
            path.push_str(".md");
            assert_eq!(path.len(), len);
            path
        }

        /// Audit P1, T-4: a path one byte over `MAX_PATH_BYTES` (1024 bytes) is
        /// `refused` by the path check and nothing is written: no note, no directory, no
        /// log line. Without the bound the write fails as an input/output error on macOS
        /// and lands on Linux.
        #[test]
        fn a_note_path_one_byte_over_the_bound_is_refused_and_nothing_is_written() {
            assert_eq!(super::super::MAX_PATH_BYTES, 1024);
            let tmp = tempfile::tempdir().unwrap();
            let t = root_of(tmp.path());
            let vault = t.vault().vault_dir();
            let mut ctx = holder(&t);
            let before = tree(&vault);
            let long = path_of_len(1025);
            let err = create(&mut ctx, &long).unwrap_err();
            assert_eq!(err.code(), "refused", "{err}");
            assert!(err.to_string().contains("too long"), "{err}");
            assert_eq!(tree(&vault), before);
        }

        /// The other side of the bound: a path of exactly 1024 bytes passes the path
        /// check. Where the whole path on disk is longer than the operating system takes
        /// (macOS takes 1024 bytes), the write then fails with an input/output error; on
        /// Linux it lands. Either way it is not `refused` by the path check.
        #[test]
        fn a_note_path_of_exactly_the_bound_passes_the_path_check() {
            let tmp = tempfile::tempdir().unwrap();
            let t = root_of(tmp.path());
            let mut ctx = holder(&t);
            let path = path_of_len(1024);
            match create(&mut ctx, &path) {
                Ok(done) => assert_eq!(done["note"], path.as_str()),
                Err(err) => assert_ne!(err.code(), "refused", "{err}"),
            }
        }
    }

    #[test]
    fn models() {
        for ok in ["anthropic/claude-fable-5-2", "openai/gpt-5.1", "x/y:z_A"] {
            assert!(valid_model(ok), "{ok}");
        }
        for bad in [
            "",
            "claude",
            "/x",
            "x/",
            "Anthropic/claude",
            "a/b/c",
            "a/b c",
            "a/b\n",
        ] {
            assert!(!valid_model(bad), "{bad}");
        }
        let longest = format!("a/{}", "b".repeat(MAX_MODEL_BYTES - 2));
        assert!(valid_model(&longest));
        assert!(!valid_model(&format!("{longest}b")));
    }

    #[test]
    fn citation_positions() {
        for ok in ["m1", "m120", "p.41", "2026-11-28"] {
            assert!(valid_at(ok), "{ok}");
        }
        for bad in [
            "",
            "m",
            "mx",
            "p.",
            "p41",
            "2026-11",
            "2026",
            "2026-13-01",
            "@m4",
            "m4 ",
            "page 4",
        ] {
            assert!(!valid_at(bad), "{bad}");
        }
    }

    #[test]
    fn a_new_note_starts_as_the_contract_shows() {
        let today = NoteDate::parse("2026-11-30").unwrap();
        assert_eq!(
            new_note_head("Pricing", "project", "claude-code", today),
            "---\ntitle: Pricing\ntype: project\nderived: true\nauthor: claude-code\ncreated: 2026-11-30\n---\n# Pricing\n"
        );
        // A title a YAML reader would misread is quoted in the frontmatter only.
        assert_eq!(
            new_note_head("Q3: plans #1", "note", "a", today),
            "---\ntitle: \"Q3: plans #1\"\ntype: note\nderived: true\nauthor: a\ncreated: 2026-11-30\n---\n# Q3: plans #1\n"
        );
    }

    /// One line of a session's write log in the vault `root` is narrowed to, carrying
    /// `order`.
    fn log_with_order(root: &Root, session: &str, order: u64) {
        let after = format!("sha256:{}", "cd".repeat(32));
        let lines = vec!["- [fact] One (2026-11-30)".to_string()];
        let set = ReadSet::default();
        append_line(
            root,
            crate::util::parse_rfc3339("2026-11-30T21:00:00Z").unwrap(),
            &LogLine {
                v: 1,
                id: &format!("{session}.1"),
                order,
                time: "2026-11-30T22:14:05Z",
                session,
                author: "015ee0e9",
                credential: None,
                vault: &root.vault_id().to_string(),
                note: "a.md",
                before: None,
                after: &after,
                lines: &lines,
                served: LoggedReadSet::all(&set),
            },
        )
        .unwrap();
    }

    /// C-3: each vault has its own write order, one more than the highest number in
    /// its log, which this process reads only as far as it has not read it yet.
    #[test]
    fn the_write_order_of_a_vault_goes_on_from_its_log() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let org = t.root.for_vault(&VaultId::org()).unwrap();
        let alex = t.vault();
        let lock = WriteLock::acquire(&t.root).unwrap();
        let next = |root: &Root| lock.next_order(root).unwrap();
        // An empty log starts at 1, and taking a number writes nothing.
        assert_eq!((next(&alex), next(&alex), next(&org)), (1, 1, 1));
        log_with_order(&alex, "aaaaaaaaaaaa", 1);
        assert_eq!((next(&alex), next(&org)), (2, 1));
        // Each vault counts its own; another session's file counts the same.
        log_with_order(&org, "bbbbbbbbbbbb", 7);
        log_with_order(&alex, "cccccccccccc", 2);
        assert_eq!((next(&alex), next(&org)), (3, 8));
        // A damaged line cannot use the order up; an entry at the largest number can,
        // and then the write fails rather than repeat a number.
        let file = crate::vault::writelog::session_file(
            &alex,
            "dddddddddddd",
            crate::util::parse_rfc3339("2026-11-30T21:00:00Z").unwrap(),
        )
        .unwrap();
        std::fs::write(&file, format!("{{\"v\": 1, \"order\": {}}}\n", u64::MAX)).unwrap();
        assert_eq!(next(&alex), 3);
        log_with_order(&alex, "eeeeeeeeeeee", crate::vault::writelog::MAX_ORDER);
        assert!(lock.next_order(&alex).is_err());
        // Nothing but the vault's log is read or written for it.
        let mut names: Vec<String> = std::fs::read_dir(t.root.dir())
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        names.sort();
        assert_eq!(names, [".lock", "exograph.toml", "vaults"]);
    }
}
