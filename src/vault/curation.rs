//! Human editing and curation for the Brain Inspector (issue 34, milestone M3).
//!
//! The inspector writes only as the signed-in person. Every observation it sends is
//! `#stated`. The only write is [`crate::mcp::call_tool`] of `note_append`: this
//! module never opens a note for writing, never stamps a line, and never records a
//! second log. Reads of a target note go through `read`, so the session's read-set
//! matches an MCP composer that loaded the note first.
//!
//! | Function | Does |
//! |---|---|
//! | [`append_stated`] | Append `#stated` observations, or create a note, as a person |
//! | [`draft_correction`] | Draft a `[supersedes]` line for one existing observation |
//! | [`apply_correction`] | Validate that draft and append it |
//! | [`endorse`] | Append an `[endorsed]` line that points at one observation |
//! | [`collect_inbox`] | The whole review queue, in queue order, for a handler that pages it |
//! | [`review_inbox`] | Defects, drifted anchors and unreviewed inferences the caller may read |
//! | [`triage`] | Accept, correct or dismiss one inbox item, with human provenance |
//!
//! A caller whose chain is not a single `person:<name>` may still [`review_inbox`].
//! Every write here refuses that caller with `refused`. Vault reach is whatever
//! `note_append` and `read` already enforce.

use std::collections::{BTreeSet, HashMap};

use serde_json::{Value, json};

use super::anchor::format_anchor;
use super::drift::DriftEngine;
use super::index::{MAX_NOTE_BYTES, Resolver, walk_notes};
use super::parse::{REVIEW_CATEGORIES, canonical_category, parse_line, split_lines};
use super::{Layer, NewRelation, NewSource, default_extract, parse_note};
use crate::access::VaultId;
use crate::error::{Error, Result};
use crate::mcp::types::{AppendResult, DriftState, Loc, Provenance, ReadResult};
use crate::mcp::{Ctx, call_tool, readable_vaults};
use crate::util::checksum_to_string;

/// Longest observation text `note_append` accepts (tools-v2.json).
const MAX_TEXT_CHARS: usize = 2000;
/// Default page of [`review_inbox`].
const DEFAULT_LIMIT: usize = 50;
/// Largest page of [`review_inbox`].
const MAX_LIMIT: usize = 200;
/// `read` refuses a larger `max_lines` (tools-v2.json).
const READ_PAGE: u32 = 2000;

// ---------------------------------------------------------------------------
// Public types
// ---------------------------------------------------------------------------

/// One observation a person appends. Provenance is not a field: every line this
/// module writes is `#stated`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StatedObservation {
    pub category: String,
    pub text: String,
    pub sources: Vec<NewSource>,
    pub unsourced: Option<String>,
    pub date: Option<String>,
    pub effective_from: Option<String>,
    pub effective_to: Option<String>,
}

/// A human `note_append`: stated observations, optional relations, and the note
/// they land in. `model` is absent: a person's write carries none.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StatedAppend {
    pub vault: Option<String>,
    pub note: String,
    pub expected_checksum: Option<String>,
    pub title: Option<String>,
    pub type_: Option<String>,
    pub observations: Vec<StatedObservation>,
    pub relations: Vec<NewRelation>,
}

/// One observation line, named as the inspector names it.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct LineRef {
    pub vault: String,
    pub note: String,
    pub line_id: String,
}

/// Evidence the person confirms for a write. At least one of `sources`, a
/// `code://` anchor in the line text, or `unsourced` is required, as `note_append`
/// already requires.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Evidence {
    pub sources: Vec<NewSource>,
    pub unsourced: Option<String>,
}

/// Whether the replacement action is labelled Correct or Supersede.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReplaceLabel {
    /// The line is `#stated`, or it has no provenance tag.
    Correct,
    /// The line is `#inferred` or `#hunch`.
    Supersede,
}

impl ReplaceLabel {
    pub fn as_str(self) -> &'static str {
        match self {
            ReplaceLabel::Correct => "correct",
            ReplaceLabel::Supersede => "supersede",
        }
    }

    /// The label of the replacement action on a line of this provenance
    /// (design spec 8.3).
    pub fn of(provenance: Option<Provenance>) -> Self {
        match provenance {
            Some(Provenance::Inferred | Provenance::Hunch) => ReplaceLabel::Supersede,
            _ => ReplaceLabel::Correct,
        }
    }
}

/// A drafted `[supersedes]` line, before the person confirms evidence and appends.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CorrectionDraft {
    pub line: LineRef,
    pub title: String,
    pub expected_checksum: String,
    pub original_category: String,
    pub original_text: String,
    pub provenance: Option<Provenance>,
    pub label: ReplaceLabel,
    /// Category of the line that will be written.
    pub category: &'static str,
    /// Draft body: original claim, with stamp tokens removed, plus the pointer.
    pub text: String,
    /// Sources the original line cited, offered for the person to confirm.
    pub offered_sources: Vec<NewSource>,
    /// Unsourced marker of the original line, if it had one.
    pub offered_unsourced: Option<String>,
    /// `code://` anchors kept from the original line.
    pub anchors: Vec<String>,
}

/// The write that lands a correction or supersession.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Correction {
    pub line: LineRef,
    /// The body to append. Must contain `[[Title#^line_id]]`.
    pub text: String,
    pub evidence: Evidence,
    /// The checksum the person was shown. A note that changed since then is
    /// `stale_checksum`; the library does not fill this in from a fresh read.
    pub expected_checksum: String,
    pub date: Option<String>,
    pub effective_from: Option<String>,
    pub effective_to: Option<String>,
}

/// Why a line is in the review inbox.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum ReviewKind {
    Defect,
    Drift,
    Inference,
}

impl ReviewKind {
    pub fn as_str(self) -> &'static str {
        match self {
            ReviewKind::Defect => "defect",
            ReviewKind::Drift => "drift",
            ReviewKind::Inference => "inference",
        }
    }

    pub fn parse(s: &str) -> Option<Self> {
        match s {
            "defect" => Some(ReviewKind::Defect),
            "drift" => Some(ReviewKind::Drift),
            "inference" => Some(ReviewKind::Inference),
            _ => None,
        }
    }
}

/// One inbox row.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ReviewItem {
    pub kind: ReviewKind,
    pub vault: String,
    pub note: String,
    pub title: String,
    pub line_id: String,
    pub line: u32,
    pub category: String,
    pub reason: String,
    pub text: String,
    pub provenance: Option<Provenance>,
    pub writable: bool,
    pub label: ReplaceLabel,
}

/// Filters of [`review_inbox`].
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ReviewQuery {
    pub kind: Option<ReviewKind>,
    pub cursor: Option<String>,
    pub limit: Option<usize>,
}

/// A page of the review inbox. `total` is the length of the queue the query
/// names (the whole queue, or one kind), which the sidebar badge uses.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ReviewInbox {
    pub total: usize,
    pub items: Vec<ReviewItem>,
    pub more: bool,
    pub cursor: Option<String>,
}

/// A triage action on one inbox item.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TriageAction {
    /// Record that the person accepts the line: an `[endorsed]` pointer.
    Accept,
    /// Replace the line with a `[supersedes]` line.
    Correct,
    /// Record that the person sets the item aside. The line is endorsed and the
    /// text says so. A drifted line is dismissed only when the endorsement text
    /// carries a current anchor for every drifted target; otherwise dismiss is
    /// refused and the line is corrected instead.
    Dismiss,
}

/// One triage write.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Triage {
    pub line: LineRef,
    pub action: TriageAction,
    /// Body of the new line. When absent, a default that names the pointer is used.
    /// [`TriageAction::Correct`] uses [`draft_correction`] when the body is absent.
    /// A default accept or dismiss is refused when the line has a drifted anchor:
    /// the person confirms the current anchors in the text.
    pub text: Option<String>,
    pub evidence: Evidence,
    /// The checksum the person was shown. See [`Correction::expected_checksum`].
    pub expected_checksum: String,
}

// ---------------------------------------------------------------------------
// Who may write
// ---------------------------------------------------------------------------

/// The signed-in person, when the session's chain is a single `person:<name>`.
/// `refused` otherwise: UI writes are a person's, never an agent's.
pub fn require_person(ctx: &Ctx) -> Result<&crate::access::Caller> {
    let Some(caller) = ctx.caller.as_ref() else {
        return Err(Error::refused(
            "this session has no caller; human curation writes as a person",
        ));
    };
    let identities = caller.chain.identities();
    if identities.len() != 1 || !identities[0].is_person() {
        return Err(Error::refused(format!(
            "human curation writes only as a person chain of one, not {}",
            caller.chain
        )));
    }
    Ok(caller)
}

// ---------------------------------------------------------------------------
// Writes, through note_append only
// ---------------------------------------------------------------------------

/// Appends `#stated` observations, and creates the note when `title` is given
/// and `expected_checksum` is not. The write is `note_append` of this session.
/// Review categories are refused: an endorsement goes through [`endorse`], and
/// a correction goes through [`apply_correction`].
pub fn append_stated(ctx: &mut Ctx, request: &StatedAppend) -> Result<AppendResult> {
    require_person(ctx)?;
    if request.observations.is_empty() && request.relations.is_empty() {
        return Err(Error::invalid(
            "observations",
            "give at least one observation or relation",
        ));
    }
    for obs in &request.observations {
        let category = canonical_category(&obs.category);
        if category == "endorsed" || category == "supersedes" {
            return Err(Error::invalid(
                "category",
                "an endorsement is written through endorse, and a correction through apply_correction",
            ));
        }
    }
    write_stated(ctx, request)
}

/// The one write. Callers have already applied the checks of their own path.
fn write_stated(ctx: &mut Ctx, request: &StatedAppend) -> Result<AppendResult> {
    require_person(ctx)?;
    let args = stated_args(request)?;
    note_append(ctx, args)
}

/// Drafts a `[supersedes]` line for `line`. Reads the note through `read`, so a
/// vault the caller cannot read is `not_found` and the read-set records the note.
pub fn draft_correction(ctx: &mut Ctx, line: &LineRef) -> Result<CorrectionDraft> {
    let loaded = load_line(ctx, line)?;
    let repo_ids = repo_ids(&ctx.root);
    let text = replacement_text(&loaded.raw, &loaded.title, &line.line_id, &repo_ids)?;
    Ok(CorrectionDraft {
        line: line.clone(),
        title: loaded.title,
        expected_checksum: loaded.checksum,
        original_category: loaded.category,
        original_text: loaded.raw,
        provenance: loaded.provenance,
        label: ReplaceLabel::of(loaded.provenance),
        category: "supersedes",
        text,
        offered_sources: loaded.sources,
        offered_unsourced: loaded.unsourced,
        anchors: loaded.anchors,
    })
}

/// Validates a correction and appends it through `note_append`. The original
/// line is not edited.
pub fn apply_correction(ctx: &mut Ctx, correction: &Correction) -> Result<AppendResult> {
    require_person(ctx)?;
    let loaded = load_line(ctx, &correction.line)?;
    require_review_line(
        ctx,
        "supersedes",
        &correction.text,
        &loaded,
        &correction.line.line_id,
    )?;
    let request = StatedAppend {
        vault: Some(correction.line.vault.clone()),
        note: loaded.path,
        expected_checksum: Some(correction.expected_checksum.clone()),
        title: None,
        type_: None,
        observations: vec![StatedObservation {
            category: "supersedes".into(),
            text: correction.text.clone(),
            sources: correction.evidence.sources.clone(),
            unsourced: correction.evidence.unsourced.clone(),
            date: correction.date.clone(),
            effective_from: correction.effective_from.clone(),
            effective_to: correction.effective_to.clone(),
        }],
        relations: Vec::new(),
    };
    write_stated(ctx, &request)
}

/// Appends an `[endorsed]` line that points at `line`. `expected_checksum` is
/// the checksum the person was shown; a note that changed since then is
/// `stale_checksum`. A drifted line is endorsed only when `text` carries a
/// current anchor for every drifted target.
pub fn endorse(
    ctx: &mut Ctx,
    line: &LineRef,
    text: &str,
    evidence: &Evidence,
    expected_checksum: &str,
) -> Result<AppendResult> {
    require_person(ctx)?;
    let loaded = load_line(ctx, line)?;
    require_review_line(ctx, "endorsed", text, &loaded, &line.line_id)?;
    require_current_drift_anchors(ctx, &loaded, text)?;
    let request = StatedAppend {
        vault: Some(line.vault.clone()),
        note: loaded.path,
        expected_checksum: Some(expected_checksum.to_string()),
        title: None,
        type_: None,
        observations: vec![StatedObservation {
            category: "endorsed".into(),
            text: text.to_string(),
            sources: evidence.sources.clone(),
            unsourced: evidence.unsourced.clone(),
            date: None,
            effective_from: None,
            effective_to: None,
        }],
        relations: Vec::new(),
    };
    write_stated(ctx, &request)
}

/// Accepts, corrects or dismisses one inbox item. Every action is a human
/// `note_append`.
pub fn triage(ctx: &mut Ctx, triage: &Triage) -> Result<AppendResult> {
    require_person(ctx)?;
    // `read` first, so a vault the caller cannot read is `not_found`, as MCP answers.
    let loaded = load_line(ctx, &triage.line)?;
    require_inbox_item(ctx, &triage.line.vault, &loaded.path, &triage.line.line_id)?;
    match triage.action {
        TriageAction::Accept => {
            let text = match &triage.text {
                Some(text) => text.clone(),
                None => default_review_text(ctx, "Accepted", &loaded)?,
            };
            endorse(
                ctx,
                &triage.line,
                &text,
                &triage.evidence,
                &triage.expected_checksum,
            )
        }
        TriageAction::Dismiss => {
            let mut text = match &triage.text {
                Some(text) => text.clone(),
                None => default_review_text(ctx, "Dismissed", &loaded)?,
            };
            // Dismiss and accept both write `[endorsed]`. The text is what records the action.
            if !text.starts_with("Dismissed") {
                text = format!("Dismissed {text}");
            }
            endorse(
                ctx,
                &triage.line,
                &text,
                &triage.evidence,
                &triage.expected_checksum,
            )
        }
        TriageAction::Correct => {
            let text = match &triage.text {
                Some(text) => text.clone(),
                None => draft_correction(ctx, &triage.line)?.text,
            };
            apply_correction(
                ctx,
                &Correction {
                    line: triage.line.clone(),
                    text,
                    evidence: triage.evidence.clone(),
                    expected_checksum: triage.expected_checksum.clone(),
                    date: None,
                    effective_from: None,
                    effective_to: None,
                },
            )
        }
    }
}

// ---------------------------------------------------------------------------
// Review inbox
// ---------------------------------------------------------------------------

/// Defects, drifted anchors and unreviewed inferences in vaults the caller
/// reads. A vault outside reach is absent: no name, no count, no item.
///
/// Queue rules (design spec 8.5), read from the vault files so a rebuilt index
/// cannot revive a cleared item:
///
/// - A defect is an observation with no provenance tag, or with no evidence.
/// - A drift item is a line with an anchor whose drift is `changed`, `gone` or
///   `unresolved`.
/// - An inference is an `#inferred` or `#hunch` line.
/// - A defect or inference leaves when a readable `[endorsed]` or `[supersedes]`
///   line points at it.
/// - A drift item leaves when such a line carries a `code://` anchor to the same
///   target whose drift is `none`, or when a replacement supersedes it.
pub fn review_inbox(ctx: &mut Ctx, query: &ReviewQuery) -> Result<ReviewInbox> {
    let limit = match query.limit {
        None => DEFAULT_LIMIT,
        Some(0) => {
            return Err(Error::invalid("limit", "must be at least 1"));
        }
        Some(n) if n > MAX_LIMIT => {
            return Err(Error::invalid(
                "limit",
                format!("must be at most {MAX_LIMIT}"),
            ));
        }
        Some(n) => n,
    };
    let offset = parse_cursor(query.cursor.as_deref())?;
    let items = collect_inbox(ctx)?;
    let filtered: Vec<ReviewItem> = match query.kind {
        Some(kind) => items.into_iter().filter(|item| item.kind == kind).collect(),
        None => items,
    };
    let total = filtered.len();
    if offset > total {
        return Err(Error::invalid(
            "cursor",
            "this cursor is past the end of the inbox",
        ));
    }
    let end = (offset + limit).min(total);
    let page = filtered[offset..end].to_vec();
    let more = end < total;
    Ok(ReviewInbox {
        total,
        items: page,
        more,
        cursor: more.then(|| end.to_string()),
    })
}

// ---------------------------------------------------------------------------
// note_append and read
// ---------------------------------------------------------------------------

fn stated_args(request: &StatedAppend) -> Result<Value> {
    let mut observations = Vec::with_capacity(request.observations.len());
    for obs in &request.observations {
        let mut item = json!({
            "category": obs.category,
            "text": obs.text,
            "provenance": "stated",
        });
        if !obs.sources.is_empty() {
            let sources: Vec<Value> = obs
                .sources
                .iter()
                .map(|source| {
                    let mut value = json!({ "title": source.title });
                    if let Some(at) = &source.at {
                        value["at"] = json!(at);
                    }
                    value
                })
                .collect();
            item["sources"] = json!(sources);
        }
        if let Some(unsourced) = &obs.unsourced {
            item["unsourced"] = json!(unsourced);
        }
        if let Some(date) = &obs.date {
            item["date"] = json!(date);
        }
        if let Some(from) = &obs.effective_from {
            item["effective_from"] = json!(from);
        }
        if let Some(to) = &obs.effective_to {
            item["effective_to"] = json!(to);
        }
        observations.push(item);
    }
    let mut args = json!({
        "note": request.note,
        "observations": observations,
        "verbosity": "detailed",
    });
    if let Some(vault) = &request.vault {
        args["vault"] = json!(vault);
    }
    if let Some(checksum) = &request.expected_checksum {
        args["expected_checksum"] = json!(checksum);
    }
    if let Some(title) = &request.title {
        args["title"] = json!(title);
    }
    if let Some(type_) = &request.type_ {
        args["type"] = json!(type_);
    }
    if !request.relations.is_empty() {
        let relations: Vec<Value> = request
            .relations
            .iter()
            .map(|rel| json!({ "type": rel.type_, "target": rel.target }))
            .collect();
        args["relations"] = json!(relations);
    }
    Ok(args)
}

fn note_append(ctx: &mut Ctx, args: Value) -> Result<AppendResult> {
    // Hosted, writes run one at a time and never while a vault is committed. The lock
    // is held for the write only, not for the checks before it, which may read every
    // vault the caller reads.
    let pending = ctx.commits.clone();
    let _writing = pending.as_ref().map(|pending| pending.writing());
    let value = call_tool(ctx, "note_append", &args)?;
    serde_json::from_value(value).map_err(|e| {
        Error::internal(format!(
            "note_append returned a body curation could not read: {e}"
        ))
    })
}

fn read_note(ctx: &mut Ctx, vault: &str, note: &str) -> Result<ReadResult> {
    let mut merged: Option<ReadResult> = None;
    let mut span: Option<[u32; 2]> = None;
    loop {
        let mut args = json!({
            "note": note,
            "vault": vault,
            "verbosity": "detailed",
            "max_lines": READ_PAGE,
        });
        if let Some(lines) = span {
            args["lines"] = json!(lines);
        }
        let value = call_tool(ctx, "read", &args)?;
        let page: ReadResult = serde_json::from_value(value).map_err(|e| {
            Error::internal(format!("read returned a body curation could not read: {e}"))
        })?;
        match &mut merged {
            None => merged = Some(page.clone()),
            Some(into) => {
                into.text.push_str(&page.text);
                if let (Some(dst), Some(src)) = (&mut into.lines, &page.lines) {
                    dst.extend(src.iter().cloned());
                }
                into.truncated = page.truncated;
                into.next = page.next;
                if let Some(drift) = &page.drift {
                    into.drift
                        .get_or_insert_with(Vec::new)
                        .extend(drift.iter().cloned());
                }
                into.superseded.extend(page.superseded.iter().cloned());
            }
        }
        if !page.truncated {
            break;
        }
        span = page.next;
        if span.is_none() {
            break;
        }
    }
    merged.ok_or_else(|| Error::internal("read returned no page"))
}

// ---------------------------------------------------------------------------
// Loading one line
// ---------------------------------------------------------------------------

struct LoadedLine {
    path: String,
    title: String,
    checksum: String,
    raw: String,
    category: String,
    provenance: Option<Provenance>,
    sources: Vec<NewSource>,
    unsourced: Option<String>,
    anchors: Vec<String>,
    line: u32,
}

fn load_line(ctx: &mut Ctx, line: &LineRef) -> Result<LoadedLine> {
    if line.line_id.len() != 12
        || !line
            .line_id
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
    {
        return Err(Error::invalid(
            "line_id",
            "a line id is 12 lowercase hex digits",
        ));
    }
    let read = read_note(ctx, &line.vault, &line.note)?;
    let loc = match &read.loc {
        Loc::Note(note) => note,
        _ => {
            return Err(Error::internal(
                "read of a note returned a location that is not a note",
            ));
        }
    };
    let vault = VaultId::parse(&line.vault)?;
    let vault_root = ctx
        .root
        .for_vault(&vault)
        .ok_or_else(|| Error::not_found(format!("vault {:?} is not readable", line.vault)))?;
    let path = vault_root.vault_dir().join(&loc.note);
    let bytes = std::fs::read(&path).map_err(|e| Error::io(format!("read {}", loc.note), e))?;
    if bytes.len() as u64 > MAX_NOTE_BYTES {
        return Err(Error::not_found(format!(
            "note {:?} is larger than the reader accepts",
            loc.note
        )));
    }
    let repo_ids = repo_ids(&ctx.root);
    let parsed = parse_note(&loc.note, &bytes, &repo_ids);
    let text = String::from_utf8_lossy(&bytes);
    let lines = split_lines(&text);
    let Some(obs) = parsed
        .observations
        .iter()
        .find(|obs| obs.line_id == line.line_id)
    else {
        return Err(Error::not_found(format!(
            "line {} is not in {}",
            line.line_id, loc.note
        )));
    };
    let raw = lines
        .get(obs.line.saturating_sub(1) as usize)
        .copied()
        .unwrap_or("")
        .to_string();
    let parsed_line = parse_line(obs.line, &raw, &repo_ids);
    let mut sources = Vec::new();
    for pointer in &parsed_line.pointers {
        if pointer.type_ == "src" {
            sources.push(NewSource {
                title: pointer.target.clone(),
                at: pointer.at.clone(),
            });
        }
    }
    let anchors = parsed_line
        .anchors
        .iter()
        .map(|anchor| anchor.raw.clone())
        .collect();
    Ok(LoadedLine {
        path: loc.note.clone(),
        title: parsed.title,
        checksum: checksum_to_string(&parsed.checksum),
        raw,
        category: canonical_category(&obs.category).to_string(),
        provenance: obs.provenance,
        sources,
        unsourced: obs.unsourced.clone(),
        anchors,
        line: obs.line,
    })
}

fn require_review_line(
    ctx: &Ctx,
    category: &str,
    text: &str,
    loaded: &LoadedLine,
    line_id: &str,
) -> Result<()> {
    let repo_ids = repo_ids(&ctx.root);
    let parsed = parse_line(1, &format!("- [{category}] {text}"), &repo_ids);
    let expected = if category == "endorsed" {
        "endorses"
    } else {
        "supersedes"
    };
    let mut found = false;
    for pointer in &parsed.pointers {
        let Some(id) = &pointer.to_line_id else {
            continue;
        };
        let names_target = pointer.target == loaded.title || pointer.target == loaded.path;
        if pointer.type_ != expected || !names_target || id != line_id {
            return Err(Error::InvalidLine {
                index: 0,
                reason: format!(
                    "a {category} line may point only at [[{}#^{line_id}]]",
                    loaded.title
                ),
            });
        }
        found = true;
    }
    if found {
        Ok(())
    } else {
        Err(Error::InvalidLine {
            index: 0,
            reason: format!("the text must include [[{}#^{line_id}]]", loaded.title),
        })
    }
}

fn default_review_text(ctx: &Ctx, verb: &str, loaded: &LoadedLine) -> Result<String> {
    if line_has_open_drift(ctx, loaded)? {
        return Err(Error::invalid(
            "text",
            "this line has a drifted anchor; confirm the current anchors in the text",
        ));
    }
    let mut text = format!("{verb} [[{}#^{}]]", loaded.title, line_id_of(loaded));
    // Anchors already at drift `none` stay. A drifted anchor is never re-pinned
    // here: that would assert the claim at a commit the person has not confirmed.
    for anchor in current_anchors(ctx, loaded)? {
        text.push(' ');
        text.push_str(&anchor);
    }
    Ok(text)
}

fn current_anchors(ctx: &Ctx, loaded: &LoadedLine) -> Result<Vec<String>> {
    let repo_ids = repo_ids(&ctx.root);
    let parsed = parse_line(loaded.line, &loaded.raw, &repo_ids);
    let mut engine = DriftEngine::new(&ctx.root, &default_extract);
    let mut out = Vec::new();
    for anchor in &parsed.anchors {
        let checked = engine.check(anchor)?;
        if checked.state == DriftState::None {
            out.push(anchor.raw.clone());
            continue;
        }
        let Some(head) = checked.head else {
            continue;
        };
        let mut pinned = anchor.clone();
        pinned.commit = head.to_hex();
        if engine.check(&pinned)?.state == DriftState::None {
            out.push(format_anchor(&pinned));
        }
    }
    Ok(out)
}

fn line_id_of(loaded: &LoadedLine) -> String {
    crate::util::line_id(&loaded.raw)
}

fn line_has_open_drift(ctx: &Ctx, loaded: &LoadedLine) -> Result<bool> {
    let repo_ids = repo_ids(&ctx.root);
    let parsed = parse_line(loaded.line, &loaded.raw, &repo_ids);
    let mut engine = DriftEngine::new(&ctx.root, &default_extract);
    for anchor in &parsed.anchors {
        let checked = engine.check(anchor)?;
        if checked.state != DriftState::None {
            return Ok(true);
        }
    }
    Ok(false)
}

/// An endorsement of a drifted line must carry a current anchor for every
/// drifted target. Otherwise the write would clear a defect or an inference
/// while asserting the claim at a commit the person has not confirmed, and
/// the drift item would stay.
fn require_current_drift_anchors(ctx: &Ctx, loaded: &LoadedLine, text: &str) -> Result<()> {
    if line_has_open_drift(ctx, loaded)? && !text_clears_drift(ctx, loaded, text)? {
        return Err(Error::invalid(
            "line",
            "a drifted line is endorsed only when the text carries a current anchor for every drifted target; otherwise correct it",
        ));
    }
    Ok(())
}

/// True when `text` carries a current anchor for every drifted target of `loaded`,
/// which is the rule that takes a drift item out of the queue (design spec 8.5).
fn text_clears_drift(ctx: &Ctx, loaded: &LoadedLine, text: &str) -> Result<bool> {
    let repo_ids = repo_ids(&ctx.root);
    let parsed = parse_line(loaded.line, &loaded.raw, &repo_ids);
    let written = parse_line(1, &format!("- [endorsed] {text}"), &repo_ids);
    let mut engine = DriftEngine::new(&ctx.root, &default_extract);
    let mut current_keys = Vec::new();
    for anchor in &written.anchors {
        if engine.check(anchor)?.state == DriftState::None {
            current_keys.push((
                anchor.repo.clone(),
                anchor.path.clone(),
                fragment_key(anchor),
            ));
        }
    }
    for anchor in &parsed.anchors {
        if engine.check(anchor)?.state == DriftState::None {
            continue;
        }
        let key = (
            anchor.repo.clone(),
            anchor.path.clone(),
            fragment_key(anchor),
        );
        if !current_keys.contains(&key) {
            return Ok(false);
        }
    }
    Ok(true)
}

// ---------------------------------------------------------------------------
// Drafting a replacement body
// ---------------------------------------------------------------------------

/// The body of a `[supersedes]` line: the original claim with the tokens the
/// server writes itself removed, `code://` anchors and wiki links kept, and
/// `[[Title#^line_id]]` present (design spec 8.4).
pub fn replacement_text(
    line: &str,
    title: &str,
    line_id: &str,
    repo_ids: &[&str],
) -> Result<String> {
    let body = observation_body(line).ok_or_else(|| Error::InvalidLine {
        index: 0,
        reason: "the line is not an observation".into(),
    })?;
    let stripped = demote_other_line_pointers(&strip_server_tokens(body, repo_ids), title, line_id);
    let pointer = format!("[[{title}#^{line_id}]]");
    let mut text = stripped;
    if !text.contains(&pointer) {
        if !text.is_empty() {
            text.push_str(", replaces ");
        }
        text.push_str(&pointer);
    }
    if text.chars().count() > MAX_TEXT_CHARS {
        return Err(Error::InvalidLine {
            index: 0,
            reason: format!("the draft is longer than {MAX_TEXT_CHARS} characters"),
        });
    }
    if text.trim().is_empty() {
        return Err(Error::InvalidLine {
            index: 0,
            reason: "the draft text is empty".into(),
        });
    }
    Ok(text)
}

/// A `[supersedes]` line treats every `[[X#^id]]` as a supersession. Wiki links
/// stay, but a line pointer to anything other than the line being replaced is
/// written as a link to the note alone.
fn demote_other_line_pointers(text: &str, title: &str, line_id: &str) -> String {
    let keep = format!("[[{title}#^{line_id}]]");
    let mut out = String::new();
    let mut rest = text;
    while let Some(start) = rest.find("[[") {
        out.push_str(&rest[..start]);
        let after = &rest[start..];
        let Some(end) = after.find("]]") else {
            out.push_str(after);
            return out;
        };
        let link = &after[..end + 2];
        if link == keep {
            out.push_str(link);
        } else if let Some(inner) = link.strip_prefix("[[").and_then(|s| s.strip_suffix("]]"))
            && let Some((target, _)) = inner.split_once("#^")
        {
            out.push_str("[[");
            out.push_str(target);
            out.push_str("]]");
        } else {
            out.push_str(link);
        }
        rest = &after[end + 2..];
    }
    out.push_str(rest);
    out
}

fn observation_body(line: &str) -> Option<&str> {
    let indent = line.len() - line.trim_start().len();
    let rest = line[indent..].strip_prefix("- [")?;
    let close = rest.find(']')?;
    let after = &rest[close + 1..];
    let after = after.strip_prefix(' ')?;
    Some(after)
}

fn strip_server_tokens(body: &str, repo_ids: &[&str]) -> String {
    let masked = mask_kept(body, repo_ids);
    let mut drop = vec![false; body.len()];
    mark_effective(&masked, &mut drop);
    mark_provenance(&masked, &mut drop);
    mark_regex(&masked, &mut drop, &STAMP_RE);
    mark_sources(body, &masked, &mut drop);
    mark_regex(&masked, &mut drop, &UNSOURCED_RE);
    mark_trailing_date(&masked, &mut drop);
    let mut out = String::new();
    let mut skipping_space = false;
    for (i, ch) in body.char_indices() {
        if drop.get(i).copied().unwrap_or(false) {
            skipping_space = true;
            continue;
        }
        if ch.is_whitespace() {
            if !out.is_empty() {
                skipping_space = true;
            }
            continue;
        }
        if skipping_space && !out.is_empty() {
            out.push(' ');
        }
        skipping_space = false;
        out.push(ch);
    }
    out
}

fn mask_kept(body: &str, repo_ids: &[&str]) -> String {
    let parsed = parse_line(1, &format!("- [probe] {body}"), repo_ids);
    let mut masked = body.as_bytes().to_vec();
    for anchor in &parsed.anchors {
        if let Some(at) = body.find(&anchor.raw) {
            let end = (at + anchor.raw.len()).min(masked.len());
            masked[at..end].fill(b' ');
        }
    }
    for pointer in &parsed.pointers {
        let needle = format!("[[{}]]", pointer.target);
        let mut from = 0;
        while let Some(rel) = body[from..].find(&needle) {
            let at = from + rel;
            let end = (at + needle.len()).min(masked.len());
            masked[at..end].fill(b' ');
            from = end;
        }
        if let Some(id) = &pointer.to_line_id {
            let needle = format!("[[{}#^{}]]", pointer.target, id);
            let mut from = 0;
            while let Some(rel) = body[from..].find(&needle) {
                let at = from + rel;
                let end = (at + needle.len()).min(masked.len());
                masked[at..end].fill(b' ');
                from = end;
            }
        }
    }
    String::from_utf8_lossy(&masked).into_owned()
}

fn mark_effective(masked: &str, drop: &mut [bool]) {
    if let Some(caps) = EFFECTIVE_RE.captures(masked)
        && let Some(m) = caps.get(0)
    {
        mark_span(drop, m.start(), m.end());
    }
}

fn mark_provenance(masked: &str, drop: &mut [bool]) {
    let bytes = masked.as_bytes();
    for (pos, _) in masked.match_indices('#') {
        if pos > 0 && !bytes[pos - 1].is_ascii_whitespace() {
            continue;
        }
        let rest = &masked[pos + 1..];
        for tag in ["stated", "inferred", "hunch"] {
            if let Some(tail) = rest.strip_prefix(tag) {
                let boundary = tail
                    .chars()
                    .next()
                    .is_none_or(|c| !(c.is_alphanumeric() || c == '_' || c == '-'));
                if boundary {
                    mark_span(drop, pos, pos + 1 + tag.len());
                }
            }
        }
    }
}

fn mark_sources(body: &str, masked: &str, drop: &mut [bool]) {
    let mut from = 0;
    while let Some(rel) = body[from..].find("src:[[") {
        let start = from + rel;
        // A citation inside a kept span (an anchor or a wiki link) is not a token.
        if masked.as_bytes().get(start).copied() == Some(b' ')
            && body.as_bytes().get(start).copied() != Some(b' ')
        {
            from = start + 4;
            continue;
        }
        let Some(close) = body[start..].find("]]") else {
            break;
        };
        let mut end = start + close + 2;
        if let Some(caps) = SOURCE_AT_RE.captures(&body[end..])
            && let Some(m) = caps.get(0)
            && m.start() == 0
        {
            end += m.end();
        }
        mark_span(drop, start, end);
        from = end;
    }
}

fn mark_trailing_date(masked: &str, drop: &mut [bool]) {
    let trimmed = masked.trim_end();
    if let Some(caps) = OBS_DATE_RE.captures(trimmed)
        && let Some(m) = caps.get(0)
    {
        mark_span(drop, m.start(), m.end());
    }
}

fn mark_regex(masked: &str, drop: &mut [bool], re: &regex::Regex) {
    for caps in re.captures_iter(masked) {
        if let Some(m) = caps.get(0) {
            mark_span(drop, m.start(), m.end());
        }
    }
}

fn mark_span(drop: &mut [bool], start: usize, end: usize) {
    let end = end.min(drop.len());
    for slot in drop.iter_mut().take(end).skip(start) {
        *slot = true;
    }
}

static STAMP_RE: std::sync::LazyLock<regex::Regex> = std::sync::LazyLock::new(|| {
    regex::Regex::new(
        r"\(by:[a-z0-9][A-Za-z0-9-]*(?:@[0-9a-f]{8})? [0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\)",
    )
    .expect("the stamp pattern")
});
static UNSOURCED_RE: std::sync::LazyLock<regex::Regex> = std::sync::LazyLock::new(|| {
    regex::Regex::new(r"\(unsourced - owner fiat, [^)]*\)").expect("the unsourced pattern")
});
static EFFECTIVE_RE: std::sync::LazyLock<regex::Regex> = std::sync::LazyLock::new(|| {
    regex::Regex::new(
        r"@effective(?::[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\b|\[[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?,[ \t]*[0-9]{0,4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\))",
    )
    .expect("the effective pattern")
});
static OBS_DATE_RE: std::sync::LazyLock<regex::Regex> = std::sync::LazyLock::new(|| {
    regex::Regex::new(r"\([0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\)$").expect("the date pattern")
});
static SOURCE_AT_RE: std::sync::LazyLock<regex::Regex> = std::sync::LazyLock::new(|| {
    regex::Regex::new(
        r"^(?: @(m[0-9]+)\b| @([0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?)\b| (p\.[0-9]+)\b)",
    )
    .expect("the citation locator pattern")
});

// ---------------------------------------------------------------------------
// Inbox scan
// ---------------------------------------------------------------------------

struct ScannedNote {
    vault: String,
    path: String,
    title: String,
    observations: Vec<ScannedObs>,
    reviews: Vec<ReviewPointer>,
}

struct ScannedObs {
    line: u32,
    line_id: String,
    category: String,
    provenance: Option<Provenance>,
    has_evidence: bool,
    raw: String,
    anchors: Vec<AnchorKey>,
}

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
struct AnchorKey {
    raw: String,
    repo: String,
    path: String,
    fragment: String,
    drift: DriftState,
}

struct ReviewPointer {
    kind: ReviewKindOfPointer,
    target_title: String,
    target_line_id: String,
    anchors: Vec<AnchorKey>,
}

#[derive(Clone, Copy)]
enum ReviewKindOfPointer {
    Endorses,
    Supersedes,
}

/// The whole review queue of the vaults the caller reads, in queue order:
/// defects, then drift, then inferences, each by vault, note and line.
/// [`review_inbox`] pages this list. `GET /api/review` can page the same list
/// once that route clears an item from the vault file, as this queue does.
pub fn collect_inbox(ctx: &Ctx) -> Result<Vec<ReviewItem>> {
    let readable = readable_vaults(&ctx.root, ctx.caller.as_ref());
    let writable: BTreeSet<String> = crate::mcp::writable_vaults(&ctx.root, ctx.caller.as_ref())
        .into_iter()
        .map(|id| id.to_string())
        .collect();
    let repo_id_owned: Vec<String> = ctx
        .root
        .config
        .repos
        .iter()
        .map(|repo| repo.id.clone())
        .collect();
    let repo_ids: Vec<&str> = repo_id_owned.iter().map(String::as_str).collect();
    let mut engine = DriftEngine::new(&ctx.root, &default_extract);
    let mut notes = Vec::new();
    for vault in &readable {
        notes.extend(scan_vault(ctx, vault, &repo_ids, &mut engine)?);
    }

    // Pointers that review a line, resolved as the index resolves them: path, path
    // without `.md`, title, then file stem, and of those the first note that holds
    // the line id.
    let mut by_vault: HashMap<String, Vec<usize>> = HashMap::new();
    for (i, note) in notes.iter().enumerate() {
        by_vault.entry(note.vault.clone()).or_default().push(i);
    }
    let mut resolvers: HashMap<String, (Resolver, Vec<usize>)> = HashMap::new();
    for (vault, ids) in &by_vault {
        let mut order = ids.clone();
        order.sort_by(|a, b| notes[*a].path.cmp(&notes[*b].path));
        let mut resolver = Resolver::default();
        for &i in &order {
            resolver.add(&notes[i].path, &notes[i].title);
        }
        resolvers.insert(vault.clone(), (resolver, order));
    }

    let mut reviews_of: HashMap<(String, String), Vec<&ReviewPointer>> = HashMap::new();
    for note in &notes {
        let Some((resolver, order)) = resolvers.get(&note.vault) else {
            continue;
        };
        for review in &note.reviews {
            let Some(to) = resolver.resolve_line(&review.target_title, &|i| {
                notes[order[i]]
                    .observations
                    .iter()
                    .any(|obs| obs.line_id == review.target_line_id)
            }) else {
                continue;
            };
            reviews_of
                .entry((
                    note.vault.clone(),
                    format!("{}#{}", resolver.path(to), review.target_line_id),
                ))
                .or_default()
                .push(review);
        }
    }

    let mut items = Vec::new();
    for note in &notes {
        for obs in &note.observations {
            let key = (note.vault.clone(), format!("{}#{}", note.path, obs.line_id));
            let reviews = reviews_of.get(&key).map(Vec::as_slice).unwrap_or(&[]);
            let endorsed_or_superseded = reviews.iter().any(|review| {
                matches!(
                    review.kind,
                    ReviewKindOfPointer::Endorses | ReviewKindOfPointer::Supersedes
                )
            });
            let superseded = reviews
                .iter()
                .any(|review| matches!(review.kind, ReviewKindOfPointer::Supersedes));
            let writable = writable.contains(&note.vault);
            let label = ReplaceLabel::of(obs.provenance);

            if (obs.provenance.is_none() || !obs.has_evidence) && !endorsed_or_superseded {
                let reason = if obs.provenance.is_none() {
                    "no provenance tag".to_string()
                } else {
                    "no evidence".to_string()
                };
                items.push(item(ReviewKind::Defect, note, obs, reason, writable, label));
            }

            let drifted: Vec<&AnchorKey> = obs
                .anchors
                .iter()
                .filter(|anchor| anchor.drift != DriftState::None)
                .collect();
            if !drifted.is_empty() && !drift_cleared(&drifted, reviews, superseded) {
                let reason = drifted
                    .iter()
                    .map(|anchor| format!("{} {}", anchor.drift.as_str(), anchor.raw))
                    .collect::<Vec<_>>()
                    .join("; ");
                items.push(item(ReviewKind::Drift, note, obs, reason, writable, label));
            }

            if matches!(
                obs.provenance,
                Some(Provenance::Inferred | Provenance::Hunch)
            ) && !endorsed_or_superseded
            {
                items.push(item(
                    ReviewKind::Inference,
                    note,
                    obs,
                    format!(
                        "unreviewed {}",
                        obs.provenance.map(|p| p.as_str()).unwrap_or("inference")
                    ),
                    writable,
                    label,
                ));
            }
        }
    }
    items.sort_by(|a, b| {
        a.kind
            .cmp(&b.kind)
            .then(a.vault.cmp(&b.vault))
            .then(a.note.cmp(&b.note))
            .then(a.line.cmp(&b.line))
            .then(a.line_id.cmp(&b.line_id))
    });
    Ok(items)
}

fn item(
    kind: ReviewKind,
    note: &ScannedNote,
    obs: &ScannedObs,
    reason: String,
    writable: bool,
    label: ReplaceLabel,
) -> ReviewItem {
    ReviewItem {
        kind,
        vault: note.vault.clone(),
        note: note.path.clone(),
        title: note.title.clone(),
        line_id: obs.line_id.clone(),
        line: obs.line,
        category: obs.category.clone(),
        reason,
        text: obs.raw.clone(),
        provenance: obs.provenance,
        writable,
        label,
    }
}

fn drift_cleared(drifted: &[&AnchorKey], reviews: &[&ReviewPointer], superseded: bool) -> bool {
    if superseded {
        return true;
    }
    drifted.iter().all(|need| {
        reviews.iter().any(|review| {
            review
                .anchors
                .iter()
                .any(|anchor| anchor.drift == DriftState::None && same_target(need, anchor))
        })
    })
}

fn same_target(a: &AnchorKey, b: &AnchorKey) -> bool {
    a.repo == b.repo && a.path == b.path && a.fragment == b.fragment
}

fn scan_vault(
    ctx: &Ctx,
    vault: &VaultId,
    repo_ids: &[&str],
    engine: &mut DriftEngine<'_>,
) -> Result<Vec<ScannedNote>> {
    let Some(root) = ctx.root.for_vault(vault) else {
        return Ok(Vec::new());
    };
    let (files, _) = walk_notes(&root.vault_dir())?;
    let mut notes = Vec::new();
    for file in files {
        if Layer::of_path(&file.rel) != Layer::Derived {
            continue;
        }
        let bytes = match std::fs::read(&file.abs) {
            Ok(bytes) => bytes,
            Err(_) => continue,
        };
        if bytes.len() as u64 > MAX_NOTE_BYTES {
            continue;
        }
        let parsed = parse_note(&file.rel, &bytes, repo_ids);
        let text = String::from_utf8_lossy(&bytes);
        let lines = split_lines(&text);
        let mut observations = Vec::new();
        let mut reviews = Vec::new();
        for obs in &parsed.observations {
            let raw = lines
                .get(obs.line.saturating_sub(1) as usize)
                .copied()
                .unwrap_or("")
                .to_string();
            let parsed_line = parse_line(obs.line, &raw, repo_ids);
            let mut anchors = Vec::new();
            for anchor in &parsed_line.anchors {
                let checked = engine.check(anchor)?;
                anchors.push(AnchorKey {
                    raw: anchor.raw.clone(),
                    repo: anchor.repo.clone(),
                    path: anchor.path.clone(),
                    fragment: fragment_key(anchor),
                    drift: checked.state,
                });
            }
            observations.push(ScannedObs {
                line: obs.line,
                line_id: obs.line_id.clone(),
                category: canonical_category(&obs.category).to_string(),
                provenance: obs.provenance,
                has_evidence: obs.has_evidence,
                raw: raw.clone(),
                anchors: anchors.clone(),
            });
            let category = canonical_category(&obs.category);
            let kind = REVIEW_CATEGORIES
                .iter()
                .find(|(c, _)| *c == obs.category || *c == category);
            if let Some((_, rel)) = kind {
                let pointer_kind = match *rel {
                    "endorses" => Some(ReviewKindOfPointer::Endorses),
                    "supersedes" => Some(ReviewKindOfPointer::Supersedes),
                    _ => None,
                };
                if let Some(pointer_kind) = pointer_kind {
                    for pointer in &parsed_line.pointers {
                        if pointer.type_ == *rel
                            && let Some(id) = &pointer.to_line_id
                        {
                            reviews.push(ReviewPointer {
                                kind: pointer_kind,
                                target_title: pointer.target.clone(),
                                target_line_id: id.clone(),
                                anchors: anchors.clone(),
                            });
                        }
                    }
                }
            }
        }
        notes.push(ScannedNote {
            vault: vault.to_string(),
            path: file.rel,
            title: parsed.title,
            observations,
            reviews,
        });
    }
    Ok(notes)
}

fn fragment_key(anchor: &super::Anchor) -> String {
    anchor
        .fragment
        .as_ref()
        .map(super::Fragment::as_text)
        .unwrap_or_default()
}

/// Triage acts only on a line the inbox currently lists. A healthy line is
/// endorsed or replaced through [`endorse`] and [`apply_correction`].
/// `note` is the path `read` resolved, so a title or a path without `.md`
/// names the same inbox item.
fn require_inbox_item(ctx: &Ctx, vault: &str, note: &str, line_id: &str) -> Result<()> {
    let vault = VaultId::parse(vault)
        .map(|id| id.to_string())
        .unwrap_or_else(|_| vault.to_string());
    let listed = collect_inbox(ctx)?
        .into_iter()
        .any(|item| item.vault == vault && item.note == note && item.line_id == line_id);
    if listed {
        Ok(())
    } else {
        Err(Error::invalid(
            "line",
            "this line is not in the review inbox",
        ))
    }
}

fn repo_ids(root: &crate::store::Root) -> Vec<&str> {
    root.config
        .repos
        .iter()
        .map(|repo| repo.id.as_str())
        .collect()
}

fn parse_cursor(cursor: Option<&str>) -> Result<usize> {
    match cursor {
        None => Ok(0),
        Some(text) => text.parse::<usize>().map_err(|_| {
            Error::invalid("cursor", "a review cursor is the offset of the next page")
        }),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const REPOS: [&str; 1] = ["github.com/acme/payments"];
    const LINE: &str = "- [decision] Price lookups go through code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c #inferred (by:claude-code@015ee0e9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)";

    #[test]
    fn replacement_draft_keeps_anchors_and_adds_the_pointer() {
        let text = replacement_text(LINE, "Pricing", "7eb7bae91f7a", &REPOS).unwrap();
        assert!(
            text.contains("code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c"),
            "{text}"
        );
        assert!(text.contains("[[Pricing#^7eb7bae91f7a]]"), "{text}");
        assert!(!text.contains("#inferred"), "{text}");
        assert!(!text.contains("(by:"), "{text}");
        assert!(!text.contains("src:"), "{text}");
        assert!(!text.contains("(2026-11-28)"), "{text}");
        assert!(!text.starts_with("- ["), "{text}");
    }

    #[test]
    fn replacement_draft_strips_effective_and_unsourced() {
        let line = "- [status] @effective[2026-06-10,2026-07-27) Quotes were served from the legacy cache #stated (by:claude-code@015ee0e9 2026-11-30) (unsourced - owner fiat, chat) (2026-07-27)";
        let text = replacement_text(line, "Pricing", "aaaaaaaaaaaa", &REPOS).unwrap();
        assert!(
            text.starts_with("Quotes were served from the legacy cache"),
            "{text}"
        );
        assert!(!text.contains("@effective"), "{text}");
        assert!(!text.contains("unsourced"), "{text}");
        assert!(text.contains("[[Pricing#^aaaaaaaaaaaa]]"), "{text}");
    }

    #[test]
    fn replace_label_follows_provenance() {
        assert_eq!(
            ReplaceLabel::of(Some(Provenance::Stated)),
            ReplaceLabel::Correct
        );
        assert_eq!(ReplaceLabel::of(None), ReplaceLabel::Correct);
        assert_eq!(
            ReplaceLabel::of(Some(Provenance::Inferred)),
            ReplaceLabel::Supersede
        );
        assert_eq!(
            ReplaceLabel::of(Some(Provenance::Hunch)),
            ReplaceLabel::Supersede
        );
    }
}
