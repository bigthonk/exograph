//! The pure core of a write: from the note as it is (or no note), a checked request,
//! the author and the date, to the note as it will be and what the log says of it. No
//! file, no clock, no randomness; the one question asked of the vault, which note a
//! title names, goes through [`Titles`]. From `src/vault/append.rs`, "Placing lines in
//! a note" and steps 2 to 4 of `append_impl`.
//!
//! The functions at the end state the properties of a plan as plain predicates, for
//! tests now and for proofs later.

use exo_hash::{line_id, note_checksum};
use exo_vault::NoteDate;
use exo_vault::frontmatter::write_scalar;
use exo_vault::parse::{LineKind, classify, heading_of, parse_text};
use exo_vault::text::count_lines;

use crate::error::{Error, Result};
use crate::logline::{Entry, LogLine, LoggedReadSet};
use crate::resolver::Titles;
use crate::types::{AppendRequest, Author, WrittenLine};
use crate::validate::{Checked, MAX_NOTE_BYTES, observation_line, relation_line, shown};

// ---------------------------------------------------------------------------
// Placing lines in a note
// ---------------------------------------------------------------------------

/// A note with lines inserted.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Inserted {
    pub bytes: Vec<u8>,
    /// 1-based line number of the first inserted line that came from the caller.
    pub first: u32,
    /// Number of lines of the original before the insertion point.
    pub before: u32,
    /// Lines added in all: the caller's, and any heading or blank line.
    pub added: u32,
    /// Where in the original the run of new bytes starts.
    pub offset: usize,
    /// How many bytes were inserted there.
    pub len: usize,
}

fn to_u32(n: usize) -> u32 {
    u32::try_from(n).unwrap_or(u32::MAX)
}

fn blank(line: &str) -> bool {
    line.trim().is_empty()
}

/// The level and text of line `i` when it is a heading outside frontmatter and code.
fn level_of<'a>(refs: &[&'a str], kinds: &[LineKind], i: usize) -> Option<(usize, &'a str)> {
    if kinds.get(i) != Some(&LineKind::Text) {
        return None;
    }
    match refs.get(i) {
        Some(line) => heading_of(line),
        None => None,
    }
}

/// Inserts `lines` at the end of the section headed `## <heading>`, or creates that
/// section at the end of the file. No existing byte changes: the result is the original
/// with one run of bytes inserted.
pub fn insert_block(original: &[u8], heading: &str, lines: &[String]) -> Inserted {
    // Byte ranges of the lines: (start, end without the line end, start of the next).
    let mut ranges: Vec<(usize, usize, usize)> = Vec::new();
    let mut start = 0usize;
    while start < original.len() {
        let mut end = start;
        while end < original.len() && original.get(end) != Some(&b'\n') {
            end += 1;
        }
        ranges.push((start, end, (end + 1).min(original.len())));
        start = end + 1;
    }
    let eol = match ranges.first() {
        Some((_, end, _)) => {
            if *end > 0 && original.get(*end - 1) == Some(&b'\r') {
                "\r\n"
            } else {
                "\n"
            }
        }
        None => "\n",
    };
    let mut texts: Vec<String> = Vec::with_capacity(ranges.len());
    for (s, e, _) in &ranges {
        let slice = match original.get(*s..*e) {
            Some(slice) => slice,
            None => &[],
        };
        let line = String::from_utf8_lossy(slice);
        let line = match line.strip_suffix('\r') {
            Some(stripped) => stripped.to_string(),
            None => line.into_owned(),
        };
        texts.push(line);
    }
    let mut refs: Vec<&str> = Vec::with_capacity(texts.len());
    for text in &texts {
        refs.push(text.as_str());
    }
    let (_, kinds) = classify(&refs);
    let mut section: Option<usize> = None;
    for i in 0..refs.len() {
        if level_of(&refs, &kinds, i) == Some((2, heading)) {
            section = Some(i);
            break;
        }
    }

    let mut insert = String::new();
    let offset;
    let before;
    let first;
    match section {
        Some(head) => {
            let mut end = refs.len();
            for i in head + 1..refs.len() {
                if let Some((level, _)) = level_of(&refs, &kinds, i) {
                    if level <= 2 {
                        end = i;
                        break;
                    }
                }
            }
            let mut last = head;
            let mut i = end;
            while i > head {
                i -= 1;
                let is_blank = match refs.get(i) {
                    Some(line) => blank(line),
                    None => true,
                };
                if !is_blank {
                    last = i;
                    break;
                }
            }
            let (line_end, next) = match ranges.get(last) {
                Some((_, line_end, next)) => (*line_end, *next),
                None => (original.len(), original.len()),
            };
            offset = next;
            before = to_u32(last).saturating_add(1);
            if next == line_end {
                // The last line of the file has no line end yet.
                insert.push_str(eol);
            }
            let mut at = before.saturating_add(1);
            if last == head {
                insert.push_str(eol);
                at = at.saturating_add(1);
            }
            first = at;
            for line in lines {
                insert.push_str(line);
                insert.push_str(eol);
            }
            let text_follows = match refs.get(last + 1) {
                Some(line) => !blank(line),
                None => false,
            };
            if text_follows {
                insert.push_str(eol);
            }
        }
        None => {
            offset = original.len();
            before = to_u32(refs.len());
            if !original.is_empty() && original.last() != Some(&b'\n') {
                insert.push_str(eol);
            }
            let mut at = before.saturating_add(1);
            let text_last = match refs.last() {
                Some(line) => !blank(line),
                None => false,
            };
            if text_last {
                insert.push_str(eol);
                at = at.saturating_add(1);
            }
            insert.push_str("## ");
            insert.push_str(heading);
            insert.push_str(eol);
            insert.push_str(eol);
            first = at.saturating_add(2);
            for line in lines {
                insert.push_str(line);
                insert.push_str(eol);
            }
        }
    }
    let offset = offset.min(original.len());
    let (head, tail) = original.split_at(offset);
    let mut bytes = Vec::with_capacity(original.len() + insert.len());
    bytes.extend_from_slice(head);
    bytes.extend_from_slice(insert.as_bytes());
    bytes.extend_from_slice(tail);
    let added = count_lines(&bytes).saturating_sub(count_lines(original));
    Inserted {
        bytes,
        first,
        before,
        added: u32::try_from(added).unwrap_or(u32::MAX),
        offset,
        len: insert.len(),
    }
}

/// The frontmatter and heading of a note `note_append` creates (contract 4.1).
pub fn new_note_head(title: &str, type_: &str, agent: &str, today: NoteDate) -> String {
    format!(
        "---\ntitle: {}\ntype: {}\nderived: true\nauthor: {}\ncreated: {today}\n---\n# {title}\n",
        write_scalar(title),
        write_scalar(type_),
        write_scalar(agent),
    )
}

// ---------------------------------------------------------------------------
// The plan of a write
// ---------------------------------------------------------------------------

/// One run of bytes a write inserts.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Insertion {
    /// Where the run starts, in the note as it was before this run went in.
    pub offset: usize,
    pub len: usize,
}

/// What a write will do to one note: everything but the write id, the time and the
/// order, which the edge adds under the lock.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Plan {
    /// The note the runs go into: the note as it was, or the head of a new note.
    pub base: Vec<u8>,
    /// True when the note did not exist.
    pub created: bool,
    /// The note as it will be.
    pub content: Vec<u8>,
    /// The checksum the write found; `None` when it creates the note.
    pub before: Option<String>,
    /// The checksum of `content`.
    pub after: String,
    /// The lines exactly as written: observations, then relations.
    pub lines: Vec<String>,
    /// How many of `lines` are observations.
    pub observations: usize,
    /// Where each line landed, in the order of `lines`.
    pub written: Vec<WrittenLine>,
    /// The runs inserted, in the order they were made: at most one for the
    /// observations, then at most one for the relations.
    pub insertions: Vec<Insertion>,
}

/// Plans a write: checks what depends on the note (steps 2 to 4 of the reference after
/// the note is read), renders every line, and builds the note as it will be.
///
/// `existing` is the note's bytes, or `None` when there is no file. `checked` is what
/// [`crate::validate::check_request`] returned for `request`. Errors come in the
/// reference's order: `title` and `type` against whether the note exists, the title of
/// a new note against the titles of the vault, each line (observations first), the
/// checksum guard, the size of the result, and whether every new line is read where it
/// was put.
pub fn plan<T: Titles>(
    request: &AppendRequest,
    checked: &Checked,
    existing: Option<&[u8]>,
    author: &Author,
    today: NoteDate,
    repo_ids: &[&str],
    titles: &mut T,
) -> Result<Plan> {
    let note = request.note.as_str();
    match (existing, &checked.title) {
        (Some(_), Some(_)) => {
            return Err(Error::invalid(
                "title",
                format!("note {note:?} exists; title is only for creating a note"),
            ));
        }
        (None, None) => {
            return Err(Error::invalid(
                "title",
                format!("note {note:?} does not exist; give a title to create it"),
            ));
        }
        (None, Some(title)) => {
            // A new note must not take a name that links already resolve by: a note of
            // the same title at an earlier path would become what every `[[Title]]`
            // means.
            if let Some(taken) = titles.note_named(title)? {
                if taken != note {
                    return Err(Error::invalid(
                        "title",
                        format!(
                            "title {:?} already names the note {:?}; links to it would become ambiguous, so choose another title or append to that note",
                            shown(title),
                            taken
                        ),
                    ));
                }
            }
        }
        (Some(_), None) => {}
    }
    if existing.is_some() && checked.type_.is_some() {
        return Err(Error::invalid(
            "type",
            format!("note {note:?} exists; type is only for creating a note"),
        ));
    }

    // Every line, observations first.
    let mut observations: Vec<String> = Vec::with_capacity(request.observations.len());
    for (i, o) in request.observations.iter().enumerate() {
        observations.push(observation_line(i, o, author, today, repo_ids, titles)?);
    }
    let mut relations: Vec<String> = Vec::with_capacity(request.relations.len());
    for (i, r) in request.relations.iter().enumerate() {
        relations.push(relation_line(request.observations.len() + i, r)?);
    }

    // The checksum guard.
    let before = match existing {
        Some(bytes) => Some(note_checksum(bytes)),
        None => None,
    };
    match (&before, &request.expected_checksum) {
        (Some(current), Some(expected)) => {
            if current != expected {
                return Err(Error::StaleChecksum {
                    checksum: current.clone(),
                    message: format!(
                        "note {note:?} changed since it was read; read it again and retry"
                    ),
                });
            }
        }
        (Some(current), None) => {
            return Err(Error::StaleChecksum {
                checksum: current.clone(),
                message: format!("note {note:?} exists; pass its checksum as expected_checksum"),
            });
        }
        (None, Some(_)) => {
            return Err(Error::not_found(format!(
                "note {note:?} does not exist; omit expected_checksum and give a title to create it"
            )));
        }
        (None, None) => {}
    }

    // The note as it will be.
    let base: Vec<u8> = match (existing, &checked.title) {
        (Some(bytes), _) => bytes.to_vec(),
        (None, Some(title)) => {
            let type_ = match &checked.type_ {
                Some(type_) => type_.as_str(),
                None => "note",
            };
            new_note_head(title, type_, author.actor_name(), today).into_bytes()
        }
        (None, None) => {
            return Err(Error::internal(
                "a note that does not exist was given no title".to_string(),
            ));
        }
    };
    let mut content = base.clone();
    let mut insertions = Vec::new();
    let mut first_observation = 0u32;
    if !observations.is_empty() {
        let inserted = insert_block(&content, "Observations", &observations);
        first_observation = inserted.first;
        insertions.push(Insertion {
            offset: inserted.offset,
            len: inserted.len,
        });
        content = inserted.bytes;
    }
    let mut first_relation = 0u32;
    if !relations.is_empty() {
        let inserted = insert_block(&content, "Relations", &relations);
        first_relation = inserted.first;
        if !observations.is_empty() && inserted.before < first_observation {
            first_observation = first_observation.saturating_add(inserted.added);
        }
        insertions.push(Insertion {
            offset: inserted.offset,
            len: inserted.len,
        });
        content = inserted.bytes;
    }
    let after = note_checksum(&content);
    let observation_count = observations.len();
    let mut lines = observations;
    lines.extend(relations);
    let mut written: Vec<WrittenLine> = Vec::with_capacity(lines.len());
    for (i, text) in lines.iter().enumerate() {
        let line = if i < observation_count {
            first_observation.saturating_add(to_u32(i))
        } else {
            first_relation.saturating_add(to_u32(i - observation_count))
        };
        written.push(WrittenLine {
            line,
            line_id: line_id(text),
        });
    }

    // The note as it will be must still be a note the reader takes: not too large, and
    // with every new line read where it was put.
    if content.len() as u64 > MAX_NOTE_BYTES {
        return Err(Error::refused(format!(
            "note {note:?} would grow past {MAX_NOTE_BYTES} bytes, which is the largest note that is read; nothing was written"
        )));
    }
    {
        let text = String::from_utf8_lossy(&content);
        let (parsed, _) = parse_text(note, &text, &content, repo_ids);
        for (index, entry) in written.iter().enumerate() {
            let mut read = false;
            if index < observation_count {
                for o in &parsed.observations {
                    if o.line == entry.line && o.line_id == entry.line_id {
                        read = true;
                        break;
                    }
                }
            } else {
                for p in &parsed.pointers {
                    if p.line == entry.line {
                        read = true;
                        break;
                    }
                }
            }
            if !read {
                return Err(Error::invalid_line(
                    index,
                    format!(
                        "at line {} of note {note:?} the line would not be read, because the section it goes to ends inside a code block that is never closed; close the block in the note first. Nothing was written",
                        entry.line
                    ),
                ));
            }
        }
    }

    Ok(Plan {
        base,
        created: existing.is_none(),
        content,
        before,
        after,
        lines,
        observations: observation_count,
        written,
        insertions,
    })
}

/// What identifies one write in the log, beside its plan.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Stamp<'a> {
    /// `<session>.<n>`.
    pub write_id: &'a str,
    /// The write's place in its vault's write order.
    pub order: u64,
    /// The time of the write, RFC 3339.
    pub time: &'a str,
    pub session: &'a str,
    /// The id of the credential the caller presented, if any.
    pub credential: Option<&'a str>,
    /// The vault written, as text.
    pub vault: &'a str,
}

/// The log entry of a planned write (contract 5.2).
pub fn log_line<'a>(
    plan: &'a Plan,
    stamp: &Stamp<'a>,
    note: &'a str,
    author_id: &'a str,
    served: LoggedReadSet<'a>,
) -> LogLine<'a> {
    LogLine {
        v: 1,
        id: stamp.write_id,
        order: stamp.order,
        time: stamp.time,
        session: stamp.session,
        author: author_id,
        credential: stamp.credential,
        vault: stamp.vault,
        note,
        before: plan.before.as_deref(),
        after: &plan.after,
        lines: &plan.lines,
        served,
    }
}

// ---------------------------------------------------------------------------
// Properties
// ---------------------------------------------------------------------------

/// P1. `new` is `old` with `runs` inserted in order and nothing else changed: taking
/// the runs out again, last first, gives `old` byte for byte.
pub fn is_old_with_runs_inserted(old: &[u8], new: &[u8], runs: &[Insertion]) -> bool {
    let mut current: Vec<u8> = new.to_vec();
    let mut i = runs.len();
    while i > 0 {
        i -= 1;
        let run = match runs.get(i) {
            Some(run) => *run,
            None => return false,
        };
        let end = match run.offset.checked_add(run.len) {
            Some(end) => end,
            None => return false,
        };
        if end > current.len() {
            return false;
        }
        let mut without: Vec<u8> = Vec::with_capacity(current.len() - run.len);
        match (current.get(..run.offset), current.get(end..)) {
            (Some(head), Some(tail)) => {
                without.extend_from_slice(head);
                without.extend_from_slice(tail);
            }
            _ => return false,
        }
        current = without;
    }
    current == old
}

/// P1 for a plan: its content is its base with its runs inserted, and it has at most
/// two runs.
pub fn plan_only_inserts(plan: &Plan) -> bool {
    plan.insertions.len() <= 2
        && is_old_with_runs_inserted(&plan.base, &plan.content, &plan.insertions)
}

/// P2. `old` is a prefix of `new`.
pub fn is_prefix(old: &[u8], new: &[u8]) -> bool {
    match new.get(..old.len()) {
        Some(head) => head == old,
        None => false,
    }
}

/// True when no run of `plan` went in before the end of the base: the condition under
/// which the base is a prefix of the content (P2). A run's offset is in the note as it
/// was before that run, and a second run may go in before the first (relations at the
/// end of a `## Relations` section that ended the note, before a new
/// `## Observations` section), so the test is each offset against the length of the
/// base, not of the note so far. It holds when each section written to is new, or is
/// the last thing in the note with no blank line after its last line.
pub fn appends_at_end(plan: &Plan) -> bool {
    for run in &plan.insertions {
        if run.offset < plan.base.len() {
            return false;
        }
    }
    true
}

/// P3. Every observation `old` holds is in `new` with the same line id and in the same
/// order, and `new` holds no other observation but those at the line numbers
/// `written`.
pub fn line_ids_kept(
    note: &str,
    old: &[u8],
    new: &[u8],
    written: &[u32],
    repo_ids: &[&str],
) -> bool {
    let old_text = String::from_utf8_lossy(old);
    let new_text = String::from_utf8_lossy(new);
    let (old_note, _) = parse_text(note, &old_text, old, repo_ids);
    let (new_note, _) = parse_text(note, &new_text, new, repo_ids);
    let mut kept: Vec<&str> = Vec::new();
    for o in &new_note.observations {
        if !written.contains(&o.line) {
            kept.push(o.line_id.as_str());
        }
    }
    if kept.len() != old_note.observations.len() {
        return false;
    }
    for (i, o) in old_note.observations.iter().enumerate() {
        if kept.get(i).copied() != Some(o.line_id.as_str()) {
            return false;
        }
    }
    true
}

/// The line numbers a plan wrote its observations at.
pub fn observation_lines(plan: &Plan) -> Vec<u32> {
    let mut out = Vec::new();
    for (i, w) in plan.written.iter().enumerate() {
        if i < plan.observations {
            out.push(w.line);
        }
    }
    out
}

/// The text of line `number` (1-based) of `content`, without its line end.
pub fn line_at(content: &[u8], number: u32) -> Option<String> {
    let mut current = 1u32;
    let mut start = 0usize;
    for (i, b) in content.iter().enumerate() {
        if *b == b'\n' {
            if current == number {
                let slice = content.get(start..i)?;
                let text = String::from_utf8_lossy(slice);
                return Some(match text.strip_suffix('\r') {
                    Some(stripped) => stripped.to_string(),
                    None => text.into_owned(),
                });
            }
            current = current.saturating_add(1);
            start = i + 1;
        }
    }
    None
}

/// P4. Every line of the plan is in its content at the line number it reports, byte
/// for byte, with the line id it reports; every observation reads back there as an
/// observation with that id, and every relation as a pointer.
pub fn lines_read_back(note: &str, plan: &Plan, repo_ids: &[&str]) -> bool {
    if plan.lines.len() != plan.written.len() || plan.observations > plan.lines.len() {
        return false;
    }
    let text = String::from_utf8_lossy(&plan.content);
    let (parsed, _) = parse_text(note, &text, &plan.content, repo_ids);
    for (i, line) in plan.lines.iter().enumerate() {
        let entry = match plan.written.get(i) {
            Some(entry) => entry,
            None => return false,
        };
        if line_at(&plan.content, entry.line).as_deref() != Some(line.as_str()) {
            return false;
        }
        if entry.line_id != line_id(line) {
            return false;
        }
        let mut read = false;
        if i < plan.observations {
            for o in &parsed.observations {
                if o.line == entry.line && o.line_id == entry.line_id {
                    read = true;
                }
            }
        } else {
            for p in &parsed.pointers {
                if p.line == entry.line {
                    read = true;
                }
            }
        }
        if !read {
            return false;
        }
    }
    true
}

/// P5. The log entry `entry` says of the plan what is true of it: `before` is the
/// checksum of the base of a note that existed and absent for a new one, `after` is
/// the checksum of the content, and `lines` are the plan's lines.
pub fn entry_matches_plan(entry: &Entry, plan: &Plan) -> bool {
    let before = if plan.created {
        None
    } else {
        Some(note_checksum(&plan.base))
    };
    entry.before == before
        && entry.after.as_deref() == Some(note_checksum(&plan.content).as_str())
        && entry.lines == plan.lines
        && plan.before == before
        && plan.after == note_checksum(&plan.content)
}
