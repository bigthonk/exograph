//! The checks of a `note_append` call that need no file, and the lines it writes
//! (`src/vault/append.rs`, "The target", "Lines" and the first half of "The call").
//!
//! Everything here is a function of its arguments. The one question a line asks of the
//! vault, which note a `src:` title names, goes through [`Titles`].

use exo_hash::parse_checksum;
use exo_vault::parse::{RenderObservation, canonical_category, parse_line};
use exo_vault::{Layer, NoteDate, Stamp, render_observation, render_relation};

use crate::chars::{any_unsafe_in_a_line, char_count, unsafe_in_a_line, unsafe_in_a_path};
use crate::error::{Error, Result};
use crate::resolver::Titles;
use crate::skeleton::{looks_hidden, looks_like_sources};
use crate::types::{AppendRequest, Author, NewObservation, NewRelation};

/// The most observations, and the most relations, one call may carry (tools-v2.json).
pub const MAX_LINES: usize = 50;
/// The longest text of one observation, in characters (tools-v2.json).
pub const MAX_TEXT_CHARS: usize = 2000;
/// The longest title, type, relation target, source title or unsourced marker of one
/// call, in characters.
pub const MAX_FIELD_CHARS: usize = 500;
/// The longest note path of a write, in bytes.
pub const MAX_PATH_BYTES: usize = 1024;
/// The most sources one observation cites (tools-v2.json), each at most once.
pub const MAX_SOURCES: usize = 20;
/// The longest line a write makes, in bytes.
pub const MAX_LINE_BYTES: usize = 64 * 1024;
/// The longest `model` argument, in bytes.
pub const MAX_MODEL_BYTES: usize = 200;
/// A note larger than this is not read, and not written to (`src/vault/index.rs`).
pub const MAX_NOTE_BYTES: u64 = 8 * 1024 * 1024;

// ---------------------------------------------------------------------------
// The target
// ---------------------------------------------------------------------------

fn refuse_note(note: &str, why: &str) -> Error {
    Error::refused(format!("note {note:?}: {why}"))
}

/// Checks the note path of a write as text: a clean relative path to a `.md` file that
/// is not under `sources/`, not under a directory whose name starts with a dot, and
/// with no segment that starts with `-`.
pub fn check_note_path(note: &str) -> Result<()> {
    let mut unsafe_char = false;
    for c in note.chars() {
        if unsafe_in_a_path(c) || c == '\\' {
            unsafe_char = true;
        }
    }
    if note.is_empty() || note.len() > MAX_PATH_BYTES || unsafe_char {
        return Err(refuse_note(
            note,
            "not a path inside the vault (empty, too long, or with a control or invisible character)",
        ));
    }
    if note.starts_with('/') {
        return Err(refuse_note(note, "the path must be relative to the vault"));
    }
    let segments: Vec<&str> = note.split('/').collect();
    for s in &segments {
        if s.is_empty() || *s == "." || *s == ".." {
            return Err(refuse_note(
                note,
                "the path leaves the vault or is not clean ('..', '.' or an empty segment)",
            ));
        }
    }
    // A name that starts with `-` is read as an option by a command a person later
    // runs over the vault's files, at any depth.
    for s in &segments {
        if s.starts_with('-') {
            return Err(refuse_note(
                note,
                "a file or directory name of the path starts with '-'",
            ));
        }
    }
    let (file, dirs) = match segments.split_last() {
        Some(split) => split,
        None => return Err(refuse_note(note, "a note is a file whose name ends in .md")),
    };
    if !file.ends_with(".md") || *file == ".md" {
        return Err(refuse_note(note, "a note is a file whose name ends in .md"));
    }
    for d in dirs {
        if looks_hidden(d) {
            return Err(refuse_note(
                note,
                "it is under a directory whose name starts with a dot, or with a character that looks like one",
            ));
        }
    }
    if let Some(first) = dirs.first() {
        if looks_like_sources(first) {
            return Err(refuse_note(
                note,
                "notes under sources/ are immutable, and a directory whose name folds to or looks like sources is refused",
            ));
        }
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// Small rules
// ---------------------------------------------------------------------------

/// The start of a value, for an error message: a refused megabyte is not repeated.
pub fn shown(value: &str) -> String {
    const SHOWN_CHARS: usize = 80;
    if char_count(value) <= SHOWN_CHARS {
        return value.to_string();
    }
    let mut start = String::new();
    let mut taken = 0usize;
    for c in value.chars() {
        if taken == SHOWN_CHARS {
            break;
        }
        start.push(c);
        taken += 1;
    }
    start.push_str("...");
    start
}

/// A lowercase letter, then lowercase letters, digits or one of `extra`.
pub fn is_word(s: &str, extra: &[char]) -> bool {
    let mut first = true;
    for c in s.chars() {
        if first {
            if !c.is_ascii_lowercase() {
                return false;
            }
            first = false;
        } else if !(c.is_ascii_lowercase() || c.is_ascii_digit() || extra.contains(&c)) {
            return false;
        }
    }
    !first
}

fn all_digits(s: &str) -> bool {
    if s.is_empty() {
        return false;
    }
    for b in s.as_bytes() {
        if !b.is_ascii_digit() {
            return false;
        }
    }
    true
}

/// `m<number>`, `p.<number>` or `YYYY-MM-DD`: the place of a citation.
pub fn valid_at(at: &str) -> bool {
    if let Some(rest) = at.strip_prefix('m') {
        return all_digits(rest);
    }
    if let Some(rest) = at.strip_prefix("p.") {
        return all_digits(rest);
    }
    at.len() == 10 && NoteDate::parse(at).is_some()
}

/// `provider/model` of at most [`MAX_MODEL_BYTES`].
pub fn valid_model(model: &str) -> bool {
    if model.len() > MAX_MODEL_BYTES {
        return false;
    }
    let (provider, name) = match model.split_once('/') {
        Some(parts) => parts,
        None => return false,
    };
    if provider.is_empty() || name.is_empty() {
        return false;
    }
    for c in provider.chars() {
        if !(c.is_ascii_lowercase() || c.is_ascii_digit() || matches!(c, '.' | '_' | '-')) {
            return false;
        }
    }
    for c in name.chars() {
        if !(c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | ':' | '-')) {
            return false;
        }
    }
    true
}

/// A `title` or `type` argument: one line, trimmed.
pub fn one_line_argument(field: &str, value: &Option<String>) -> Result<Option<String>> {
    let v = match value {
        None => return Ok(None),
        Some(v) => v,
    };
    if v.trim().is_empty() || char_count(v) > MAX_FIELD_CHARS || any_unsafe_in_a_line(v) {
        return Err(Error::invalid(
            field,
            format!(
                "{field} must be one line of text of at most {MAX_FIELD_CHARS} characters, not empty, without control, invisible or text-direction characters"
            ),
        ));
    }
    Ok(Some(v.trim().to_string()))
}

/// The `title` and `type` of a call, as they will be written.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Checked {
    pub title: Option<String>,
    pub type_: Option<String>,
}

/// The rules of the schema that need no file (step 2 of the reference's `append_impl`,
/// up to the author): at least one line, at most [`MAX_LINES`] of each kind, a
/// well-formed `expected_checksum`, one-line `title` and `type`, a well-formed `model`.
pub fn check_request(request: &AppendRequest) -> Result<Checked> {
    if request.observations.is_empty() && request.relations.is_empty() {
        return Err(Error::invalid(
            "observations",
            "give at least one observation or relation".to_string(),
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
    if let Some(expected) = &request.expected_checksum {
        if parse_checksum(expected).is_none() {
            return Err(Error::invalid(
                "expected_checksum",
                "expected_checksum is sha256: and 64 lowercase hex digits".to_string(),
            ));
        }
    }
    let title = one_line_argument("title", &request.title)?;
    let type_ = one_line_argument("type", &request.type_)?;
    if let Some(model) = &request.model {
        if !valid_model(model) {
            return Err(Error::invalid(
                "model",
                format!(
                    "model is provider/model of at most {MAX_MODEL_BYTES} characters, such as anthropic/claude-fable-5-2"
                ),
            ));
        }
    }
    Ok(Checked { title, type_ })
}

// ---------------------------------------------------------------------------
// Lines
// ---------------------------------------------------------------------------

fn bad(index: usize, reason: String) -> Error {
    Error::invalid_line(index, reason)
}

fn parse_date(index: usize, field: &str, value: &Option<String>) -> Result<Option<NoteDate>> {
    match value {
        None => Ok(None),
        Some(v) => match NoteDate::parse(v) {
            Some(date) => Ok(Some(date)),
            None => Err(bad(
                index,
                format!("{field} {v:?} is not YYYY, YYYY-MM or YYYY-MM-DD"),
            )),
        },
    }
}

/// How many times `needle` occurs in `text`, counting from the left without overlap.
pub fn count_matches(text: &str, needle: &str) -> usize {
    let hay = text.as_bytes();
    let pin = needle.as_bytes();
    if pin.is_empty() || pin.len() > hay.len() {
        return 0;
    }
    let mut count = 0usize;
    let mut at = 0usize;
    while at + pin.len() <= hay.len() {
        if hay.get(at..at + pin.len()) == Some(pin) {
            count += 1;
            at += pin.len();
        } else {
            at += 1;
        }
    }
    count
}

fn has_any(text: &str, chars: &[char]) -> bool {
    for c in text.chars() {
        if unsafe_in_a_line(c) || chars.contains(&c) {
            return true;
        }
    }
    false
}

fn pair_in(list: &[(&str, Option<&str>)], title: &str, place: Option<&str>) -> bool {
    for (t, p) in list {
        if *t == title && *p == place {
            return true;
        }
    }
    false
}

fn note_in(list: &[(usize, Option<&str>)], note: usize, place: Option<&str>) -> bool {
    for (n, p) in list {
        if *n == note && *p == place {
            return true;
        }
    }
    false
}

/// Validates one observation and renders its canonical line.
pub fn observation_line<T: Titles>(
    index: usize,
    o: &NewObservation,
    author: &Author,
    today: NoteDate,
    repo_ids: &[&str],
    titles: &mut T,
) -> Result<String> {
    if !is_word(&o.category, &['_', '-']) {
        return Err(bad(
            index,
            format!(
                "category {:?}: a lowercase letter, then lowercase letters, digits, '_' or '-'",
                shown(&o.category)
            ),
        ));
    }
    if o.category == "x" {
        return Err(bad(
            index,
            "category \"x\" would be read as a checkbox".to_string(),
        ));
    }
    if any_unsafe_in_a_line(&o.text) {
        return Err(bad(
            index,
            "the text holds a line break, a control character or an invisible or text-direction character"
                .to_string(),
        ));
    }
    let text = o.text.trim();
    if text.is_empty() {
        return Err(bad(index, "the text is empty".to_string()));
    }
    if char_count(text) > MAX_TEXT_CHARS {
        return Err(bad(
            index,
            format!("the text is longer than {MAX_TEXT_CHARS} characters"),
        ));
    }
    let date = match parse_date(index, "date", &o.date)? {
        Some(date) => date,
        None => today,
    };
    let from = parse_date(index, "effective_from", &o.effective_from)?;
    let to = parse_date(index, "effective_to", &o.effective_to)?;
    let effective = match (from, to) {
        (None, None) => None,
        (None, Some(_)) => {
            return Err(bad(index, "effective_to needs effective_from".to_string()));
        }
        (Some(from), Some(to)) => {
            if to.first_day() <= from.first_day() {
                return Err(bad(
                    index,
                    format!(
                        "effective_to {to} is exclusive and must be later than effective_from {from}"
                    ),
                ));
            }
            Some((from, Some(to)))
        }
        (Some(from), None) => Some((from, None)),
    };
    let unsourced = match &o.unsourced {
        None => None,
        Some(place) => {
            let place = place.trim();
            if place.is_empty()
                || char_count(place) > MAX_FIELD_CHARS
                || has_any(place, &['(', ')', '[', ']'])
            {
                return Err(bad(
                    index,
                    format!(
                        "unsourced: say where it was said, on one line of at most {MAX_FIELD_CHARS} characters, without brackets"
                    ),
                ));
            }
            Some(place)
        }
    };
    if unsourced.is_some() && !o.sources.is_empty() {
        return Err(bad(
            index,
            "give sources or the unsourced marker, not both: the marker stands in for a source"
                .to_string(),
        ));
    }

    // The text may hold anchors and links, and nothing the server writes itself.
    let probe = parse_line(1, &format!("- [probe] {text}"), repo_ids);
    let read = match &probe.observation {
        Some(read) => read,
        None => {
            return Err(bad(
                index,
                "the text does not read as an observation".to_string(),
            ));
        }
    };
    let mut src_pointer = false;
    for p in &probe.pointers {
        if p.type_ == "src" {
            src_pointer = true;
        }
    }
    let wrote_itself = [
        (read.provenance.is_some(), "a provenance tag"),
        (
            read.stamp.is_some() || text.contains("(by:"),
            "a (by:...) stamp",
        ),
        (src_pointer || text.contains("src:[["), "a src: citation"),
        (read.obs_date.is_some(), "a closing (date)"),
        (read.unsourced.is_some(), "an unsourced marker"),
        (
            read.effective.is_some() || text.contains("@effective"),
            "an @effective qualifier",
        ),
    ];
    for (found, what) in wrote_itself {
        if found {
            return Err(bad(
                index,
                format!("the text holds {what}; the server writes that from the call's own fields"),
            ));
        }
    }
    if count_matches(text, "code://") != probe.anchors.len() {
        return Err(bad(
            index,
            "the text holds a code:// anchor that is not well formed (contract 4.3)".to_string(),
        ));
    }
    for anchor in &probe.anchors {
        if !matches!(anchor.commit.len(), 40 | 64) {
            return Err(bad(
                index,
                format!(
                    "anchor {} must pin a full commit id of 40 or 64 hex digits",
                    anchor.raw
                ),
            ));
        }
    }

    if o.sources.len() > MAX_SOURCES {
        return Err(bad(
            index,
            format!(
                "{} sources: an observation cites at most {MAX_SOURCES}",
                o.sources.len()
            ),
        ));
    }
    let mut cited: Vec<(&str, Option<&str>)> = Vec::with_capacity(o.sources.len());
    // The source notes cited, by number, with the place in each: one note named by its
    // title and by its path is the same source.
    let mut cited_notes: Vec<(usize, Option<&str>)> = Vec::with_capacity(o.sources.len());
    for source in &o.sources {
        let title = source.title.trim();
        if title.is_empty()
            || char_count(title) > MAX_FIELD_CHARS
            || has_any(title, &['[', ']', '|'])
        {
            return Err(bad(
                index,
                format!(
                    "source {:?}: a title or path on one line of at most {MAX_FIELD_CHARS} characters, without brackets or '|'",
                    shown(&source.title)
                ),
            ));
        }
        if let Some(at) = &source.at {
            if !valid_at(at) {
                return Err(bad(
                    index,
                    format!(
                        "source {title:?}: at {:?} is not m<number>, YYYY-MM-DD or p.<number>",
                        shown(at)
                    ),
                ));
            }
        }
        let note = match titles.source_of(title)? {
            Some((Layer::Source, note)) => note,
            Some((Layer::Derived, _)) => {
                return Err(bad(
                    index,
                    format!(
                        "source {title:?} is a derived note; a source must be a note under sources/"
                    ),
                ));
            }
            None => {
                return Err(bad(
                    index,
                    format!("source {title:?} does not name a note under sources/"),
                ));
            }
        };
        let place = source.at.as_deref();
        let mut twice = pair_in(&cited, title, place);
        if let Some(note) = note {
            if note_in(&cited_notes, note, place) {
                twice = true;
            }
        }
        if twice {
            return Err(bad(
                index,
                format!("source {title:?} is cited twice at the same place; cite each source once"),
            ));
        }
        if let Some(note) = note {
            cited_notes.push((note, place));
        }
        cited.push((title, place));
    }
    if cited.is_empty() && probe.anchors.is_empty() && unsourced.is_none() {
        return Err(bad(
            index,
            "no evidence: give a source under sources/, a code:// anchor in the text, or unsourced"
                .to_string(),
        ));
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
        return Err(bad(
            index,
            format!(
                "the line would be {} bytes long; a line is at most {MAX_LINE_BYTES}",
                line.len()
            ),
        ));
    }
    // The line must read back as exactly what was asked for.
    let back = parse_line(1, &line, repo_ids);
    let stamp = Stamp {
        name: author.actor_name().to_string(),
        author_id: Some(author.id.clone()),
        date: today,
    };
    let mut reads_back = match &back.observation {
        None => false,
        Some(b) => {
            b.category == category
                && b.provenance == Some(o.provenance)
                && b.stamp.as_ref() == Some(&stamp)
                && b.obs_date == Some(date)
                && b.effective == effective
                && b.unsourced.as_deref() == unsourced
                && b.has_evidence
        }
    };
    if back.anchors != probe.anchors {
        reads_back = false;
    }
    let mut src_back: Vec<(&str, Option<&str>)> = Vec::new();
    for p in &back.pointers {
        if p.type_ == "src" {
            src_back.push((p.target.as_str(), p.at.as_deref()));
        }
    }
    if src_back != cited {
        reads_back = false;
    }
    if !reads_back {
        return Err(bad(
            index,
            "the line would not read back as it was given".to_string(),
        ));
    }
    Ok(line)
}

/// Validates one relation and renders its line.
pub fn relation_line(index: usize, r: &NewRelation) -> Result<String> {
    if !is_word(&r.type_, &['_']) {
        return Err(bad(
            index,
            format!(
                "relation type {:?}: a lowercase letter, then lowercase letters, digits or '_'",
                shown(&r.type_)
            ),
        ));
    }
    let target = r.target.trim();
    if target.is_empty()
        || char_count(target) > MAX_FIELD_CHARS
        || has_any(target, &['[', ']', '|'])
    {
        return Err(bad(
            index,
            format!(
                "relation target {:?}: a note title on one line of at most {MAX_FIELD_CHARS} characters, without brackets or '|'",
                shown(&r.target)
            ),
        ));
    }
    let line = render_relation(&r.type_, target);
    if line.len() > MAX_LINE_BYTES {
        return Err(bad(
            index,
            format!(
                "the line would be {} bytes long; a line is at most {MAX_LINE_BYTES}",
                line.len()
            ),
        ));
    }
    let back = parse_line(1, &line, &[]);
    let reads_back = match (back.observation.is_none(), back.pointers.first()) {
        (true, Some(pointer)) => {
            back.pointers.len() == 1
                && pointer.type_ == r.type_
                && pointer.target == target
                && pointer.to_line_id.is_none()
        }
        _ => false,
    };
    if !reads_back {
        return Err(bad(
            index,
            "the relation would not read back as it was given".to_string(),
        ));
    }
    Ok(line)
}
