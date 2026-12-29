//! The `note_append` tool: the one write. The reference's
//! `src/mcp/tools/note_append.rs` around `exo_write::append::append_observed`, which does the write
//! itself (who may write where, the checks of every line, the note, the write log).
//!
//! What this module adds, as the reference does: the request read from the validated
//! arguments, the number of the write within the session (`writes + 1`, kept only
//! when the write landed or may have reached the log), and one error rewritten for
//! the caller ([`for_the_caller`]). On a server that commits hosted writes, a call
//! holds `Pending::writing` and marks the vaults it wrote to (`crate::commits`).
//!
//! The date of a line's stamp is the server's local date (`crate::localtime::LocalClock`,
//! from `TZ` and the system's TZif file), as the reference stamps it.
//!
//! This process is a reader of the index: nothing is indexed after a write. The
//! session's notes are read again on the next call, because the vault files changed. A
//! call that wrote a line which reviews another (`supersedes`, `endorsed`,
//! `contradiction`) reads them again itself, and says which of those lines point at no
//! line ([`unresolved`]).

use std::collections::BTreeMap;
use std::path::Path;

use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::ToolError;
use exo_notes::gate::Gate;
use exo_notes::out::{ObsLine, PointerType};
use exo_vault::model::Provenance;
use exo_vault::parse::REVIEW_CATEGORIES;
use exo_write::store::Root;
use exo_write::{
    AppendRequest, AppendResult, Author, Clock, NewObservation, NewRelation, NewSource, ReadSet,
    Writer,
};

use crate::Ctx;
use crate::call::Call;
use crate::err::{Result, invalid, not_found};

pub fn run(ctx: &mut Ctx<'_>, call: &Call<'_>) -> Result<Value> {
    let request = read_request(call.args)?;
    let result = write(ctx, call, &request)?;
    // The write is done, and no longer holds up another.
    let unresolved = unresolved(ctx, &request, &result);
    Ok(result_json(&result, unresolved))
}

fn write(ctx: &mut Ctx<'_>, call: &Call<'_>, request: &AppendRequest) -> Result<AppendResult> {
    // Hosted writes run one at a time, and none while a commit looks at the vault.
    let _writing = match ctx.pending {
        Some(pending) => Some(pending.writing()),
        None => None,
    };
    let clock = crate::localtime::LocalClock;
    let write_config = ctx.config.write_config();
    let root = match Root::open(ctx.root_dir, &write_config, ctx.root_state) {
        Ok(root) => root,
        Err(e) => return Err(write_error(&e)),
    };
    let seq = ctx.writes.saturating_add(1);
    let writer = Writer {
        caller: ctx.caller,
        session: ctx.session,
        session_started: ctx.session_started,
        seq,
        client: ctx.client.as_deref(),
        now: clock.now_unix(),
        today: clock.today(),
    };
    let mut git = exo_write::GitSkeleton;
    let mut random = exo_access::OsRandom;
    let mut capture = crate::capture::Capture::default();
    let outcome = exo_write::append::append_observed(
        &root,
        &writer,
        request,
        &ctx.reads.read_set,
        call.detailed(),
        &mut git,
        &mut random,
        exo_write::fsio::LOCK_WAIT,
        Some(&mut capture),
    );
    match outcome {
        Ok(result) => {
            *ctx.writes = seq;
            if let Some(pending) = ctx.pending {
                pending.mark_text(&result.vault);
                // The write may also have added read lines to the logs of the vaults of
                // the notes the session was served (contract 5.2).
                for note in &ctx.reads.read_set.notes {
                    pending.mark_text(&note.vault);
                }
            }
            Ok(result)
        }
        Err(error) => {
            // Every error with a contract code is raised before anything is written.
            // Any other may have come after the log line.
            if error.code() == "internal" && !number_is_free(&root, ctx.session, seq) {
                *ctx.writes = seq;
            }
            Err(for_the_caller(&error, request))
        }
    }
}

// ---------------------------------------------------------------------------
// Lines that point at no line
// ---------------------------------------------------------------------------

/// The most notes named for one pointer as holding the line it names.
const MAX_ELSEWHERE: usize = 5;

/// The relation of a line of `category` to the line it points at, when the category is
/// one that reviews another line (contract 4.4).
fn review_type(category: &str) -> Option<PointerType> {
    for (name, type_) in REVIEW_CATEGORIES {
        if name == category {
            return PointerType::parse(type_);
        }
    }
    None
}

fn points_nowhere(written: &exo_write::WrittenLine, type_: PointerType) -> ObjectBuilder {
    ObjectBuilder::new()
        .field("line", written.line)
        .field("type", type_.as_str())
}

/// The lines of the write that should point at another line and do not: one entry for
/// each pointer of such a line that finds no line, as `read` says it (`resolved:
/// false`), and one for a line with no pointer at a line at all. Empty as well when the
/// notes cannot be read back: the write has landed, and is not failed for that.
fn unresolved(ctx: &mut Ctx<'_>, request: &AppendRequest, result: &AppendResult) -> Vec<Value> {
    let mut wanted: Vec<(PointerType, &exo_write::WrittenLine)> = Vec::new();
    // The observations come first in `written`, in the order of the request.
    for (i, observation) in request.observations.iter().enumerate() {
        if let (Some(type_), Some(line)) =
            (review_type(&observation.category), result.written.get(i))
        {
            wanted.push((type_, line));
        }
    }
    if wanted.is_empty() || ctx.notes.refresh(ctx.root_dir, ctx.config).is_err() {
        return Vec::new();
    }
    let documents = ctx.notes.documents();
    let snapshot = match ctx.notes.snapshot(&documents, &ctx.repo_ids()) {
        Ok(snapshot) => snapshot,
        Err(_) => return Vec::new(),
    };
    let reach = ctx.reach();
    let gate = Gate::new(&snapshot, &reach);
    // Only the lines of this write: a note can hold very many others.
    let (mut first, mut last) = (u32::MAX, 0);
    for (_, line) in &wanted {
        first = first.min(line.line);
        last = last.max(line.line);
    }
    let read = exo_notes::read::read(
        &gate,
        Some(&result.vault),
        &result.note,
        Some([first, last]),
        u32::MAX,
        true,
    );
    match read {
        Ok(read) => match read.lines {
            Some(lines) => entries(&gate, &lines, &wanted),
            None => Vec::new(),
        },
        Err(_) => Vec::new(),
    }
}

/// The entries of the lines `wanted`, as `lines` of the note now have them.
fn entries(
    gate: &Gate<'_>,
    lines: &[ObsLine],
    wanted: &[(PointerType, &exo_write::WrittenLine)],
) -> Vec<Value> {
    let mut out = Vec::new();
    // What was found for each line id: a call can name one many times.
    let mut found: BTreeMap<String, Vec<Value>> = BTreeMap::new();
    for (type_, written) in wanted {
        // By its id: somebody else can have changed the note since.
        let mut line = None;
        for one in lines {
            if one.loc.line_id() == Some(written.line_id.as_str()) {
                line = Some(one);
                break;
            }
        }
        let line = match line {
            Some(line) => line,
            None => continue,
        };
        if line.pointers.is_empty() {
            out.push(points_nowhere(written, *type_).build());
        }
        for pointer in &line.pointers {
            if pointer.resolved {
                continue;
            }
            let elsewhere = match found.get(&pointer.line_id) {
                Some(places) => places.clone(),
                None => {
                    let places = places_of(gate, &pointer.line_id);
                    found.insert(pointer.line_id.clone(), places.clone());
                    places
                }
            };
            let mut one = points_nowhere(written, *type_)
                .field("target", pointer.target.as_str())
                .field("line_id", pointer.line_id.as_str());
            if !elsewhere.is_empty() {
                one = one.field("elsewhere", Value::Array(elsewhere));
            }
            out.push(one.build());
        }
    }
    out
}

/// The notes that hold a line with this id, the first [`MAX_ELSEWHERE`] the caller reads.
fn places_of(gate: &Gate<'_>, line_id: &str) -> Vec<Value> {
    let mut places = Vec::new();
    for loc in gate.holders_of(line_id, MAX_ELSEWHERE) {
        places.push(
            ObjectBuilder::new()
                .field("vault", loc.vault())
                .field("note", loc.note())
                .build(),
        );
    }
    places
}

// ---------------------------------------------------------------------------
// The request
// ---------------------------------------------------------------------------

fn text_of(map: &Map, key: &str) -> Option<String> {
    match map.get(key) {
        Some(Value::String(text)) => Some(text.clone()),
        _ => None,
    }
}

/// A member that must be a string. The schema has already said so; if the two ever
/// disagree the caller is told, and nothing is written.
fn required(map: &Map, key: &str, at: &str) -> Result<String> {
    match text_of(map, key) {
        Some(text) => Ok(text),
        None => Err(invalid(
            "arguments",
            &format!("{at} needs a string `{key}`"),
        )),
    }
}

fn items<'a>(map: &'a Map, key: &str) -> &'a [Value] {
    match map.get(key) {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

/// The arguments of the call, without `verbosity`, as `exo_write` takes them.
pub fn read_request(args: &Map) -> Result<AppendRequest> {
    let mut observations = Vec::new();
    for item in items(args, "observations") {
        let map = match item {
            Value::Object(map) => map,
            _ => return Err(invalid("arguments", "an observation is not an object")),
        };
        let provenance = match Provenance::parse(&required(map, "provenance", "an observation")?) {
            Some(provenance) => provenance,
            None => {
                return Err(invalid(
                    "arguments",
                    "provenance is stated, inferred or hunch",
                ));
            }
        };
        let mut sources = Vec::new();
        for source in items(map, "sources") {
            let source = match source {
                Value::Object(source) => source,
                _ => return Err(invalid("arguments", "a source is not an object")),
            };
            sources.push(NewSource {
                title: required(source, "title", "a source")?,
                at: text_of(source, "at"),
            });
        }
        observations.push(NewObservation {
            category: required(map, "category", "an observation")?,
            text: required(map, "text", "an observation")?,
            provenance,
            sources,
            unsourced: text_of(map, "unsourced"),
            date: text_of(map, "date"),
            effective_from: text_of(map, "effective_from"),
            effective_to: text_of(map, "effective_to"),
        });
    }
    let mut relations = Vec::new();
    for item in items(args, "relations") {
        let map = match item {
            Value::Object(map) => map,
            _ => return Err(invalid("arguments", "a relation is not an object")),
        };
        relations.push(NewRelation {
            type_: required(map, "type", "a relation")?,
            target: required(map, "target", "a relation")?,
        });
    }
    Ok(AppendRequest {
        vault: text_of(args, "vault"),
        note: required(args, "note", "note_append")?,
        expected_checksum: text_of(args, "expected_checksum"),
        title: text_of(args, "title"),
        type_: text_of(args, "type"),
        observations,
        relations,
        model: text_of(args, "model"),
    })
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

/// A failure of the write path with the reference's code, message and members.
pub fn write_error(error: &exo_write::Error) -> ToolError {
    match error {
        exo_write::Error::InvalidArgument { field, message } => invalid(field, message),
        exo_write::Error::StaleChecksum { checksum, .. } => {
            ToolError::new("stale_checksum", &error.to_string())
                .with("checksum", Value::from(checksum.as_str()))
        }
        exo_write::Error::InvalidLine { index, reason } => {
            ToolError::new("invalid_line", &error.to_string())
                .with("index", Value::from(*index as u64))
                .with("reason", Value::from(reason.as_str()))
        }
        // `Display` of the rest is the whole message, `internal: ` and the like
        // included.
        other => ToolError::new(other.code(), &other.to_string()),
    }
}

/// The one error of the write path that would send a caller in a circle.
///
/// A call with `expected_checksum` and no `title` says "this note exists". When it
/// does not, the write path answers `invalid_argument` on `title` ("give a title to
/// create it"), and a caller who then adds one is told by the rules that `title` does
/// not go with `expected_checksum`. What is wrong is that there is no such note.
fn for_the_caller(error: &exo_write::Error, request: &AppendRequest) -> ToolError {
    if let exo_write::Error::InvalidArgument { field, .. } = error {
        if field == "title" && request.title.is_none() && request.expected_checksum.is_some() {
            return not_found(&format!(
                "note {:?} does not exist; to create it, leave out expected_checksum and give a title",
                request.note
            ));
        }
    }
    write_error(error)
}

// ---------------------------------------------------------------------------
// The number of a write
// ---------------------------------------------------------------------------

/// True when it is certain that no write log holds an entry `<session>.<seq>`, so the
/// number can be given to the next write. A session may write to several vaults, each
/// with a log of its own; the number is the session's, so it must be free in all.
/// When a log cannot be read the answer is false: a skipped number is harmless, a
/// repeated id is not.
fn number_is_free(root: &Root<'_>, session: &str, seq: u32) -> bool {
    let (vaults, _, _) = exo_notes::load::vaults_on_disk(root);
    for (id, _) in vaults {
        match root.for_vault(&id) {
            Some(vault) => {
                if !number_is_free_in(&vault.writes_dir(), session, seq) {
                    return false;
                }
            }
            None => return false,
        }
    }
    true
}

fn number_is_free_in(writes_dir: &Path, session: &str, seq: u32) -> bool {
    let months = match std::fs::read_dir(writes_dir) {
        Ok(months) => months,
        Err(e) => return e.kind() == std::io::ErrorKind::NotFound,
    };
    let id = format!("{session}.{seq}");
    for month in months {
        let month = match month {
            Ok(month) => month,
            Err(_) => return false,
        };
        let text = match std::fs::read(month.path().join(format!("{session}.jsonl"))) {
            Ok(bytes) => bytes,
            Err(e) => {
                // No file of this session in that month, or an entry that is not a
                // directory at all.
                if e.kind() == std::io::ErrorKind::NotFound
                    || e.kind() == std::io::ErrorKind::NotADirectory
                {
                    continue;
                }
                return false;
            }
        };
        if logs_id(&String::from_utf8_lossy(&text), &id) {
            return false;
        }
    }
    true
}

/// True when a line of a log file is a JSON object whose `id` is `id`.
fn logs_id(text: &str, id: &str) -> bool {
    for line in text.lines() {
        if let Ok(Value::Object(entry)) = exo_json::parse(line) {
            if let Some(Value::String(found)) = entry.get("id") {
                if found == id {
                    return true;
                }
            }
        }
    }
    false
}

// ---------------------------------------------------------------------------
// The answer
// ---------------------------------------------------------------------------

fn strings(items: &[String]) -> Value {
    let mut out = Vec::with_capacity(items.len());
    for item in items {
        out.push(Value::from(item.as_str()));
    }
    Value::Array(out)
}

/// An author as contract 7.6 prints one.
pub fn author_json(author: &Author) -> Value {
    let mut owners = Map::new();
    for (agent, owner) in &author.owners {
        owners.insert(agent.clone(), Value::from(owner.as_str()));
    }
    let mut out = ObjectBuilder::new()
        .field("id", author.id.as_str())
        .field("kind", author.kind.as_str())
        .field("actor", author.actor.as_str())
        .field("chain", strings(&author.chain))
        .field("owners", Value::Object(owners))
        .field("identity_trust", author.identity_trust.as_str());
    if let Some(model) = &author.model {
        out = out.field("model", model.as_str());
    }
    if let Some(trust) = &author.model_trust {
        out = out.field("model_trust", trust.as_str());
    }
    if let Some(harness) = &author.harness {
        out = out.field("harness", harness.as_str());
    }
    if let Some(trust) = &author.harness_trust {
        out = out.field("harness_trust", trust.as_str());
    }
    out.field("origin", author.origin.as_str()).build()
}

/// A read set as the write log and a detailed answer spell it. A note of a version 1
/// entry has no vault, and then no `vault` member.
pub fn read_set_json(read_set: &ReadSet) -> Value {
    let mut notes = Vec::with_capacity(read_set.notes.len());
    for note in &read_set.notes {
        let mut one = ObjectBuilder::new();
        if !note.vault.is_empty() {
            one = one.field("vault", note.vault.as_str());
        }
        notes.push(
            one.field("path", note.path.as_str())
                .field("checksum", note.checksum.as_str())
                .build(),
        );
    }
    let mut tools = Map::new();
    for (tool, count) in &read_set.tools {
        tools.insert(tool.clone(), Value::from(*count));
    }
    ObjectBuilder::new()
        .field("code", strings(&read_set.code))
        .field("commits", strings(&read_set.commits))
        .field("notes", Value::Array(notes))
        .field("tools", Value::Object(tools))
        .build()
}

/// The answer. `unresolved` is left out when it is empty.
pub fn result_json(result: &AppendResult, unresolved: Vec<Value>) -> Value {
    let mut written = Vec::with_capacity(result.written.len());
    for line in &result.written {
        written.push(
            ObjectBuilder::new()
                .field("line", line.line)
                .field("line_id", line.line_id.as_str())
                .build(),
        );
    }
    let mut out = ObjectBuilder::new()
        .field("vault", result.vault.as_str())
        .field("note", result.note.as_str())
        .field("checksum", result.checksum.as_str())
        .field("write_id", result.write_id.as_str())
        .field("author", author_json(&result.author))
        .field("written", Value::Array(written));
    if !unresolved.is_empty() {
        out = out.field("unresolved", Value::Array(unresolved));
    }
    if let Some(text) = &result.text {
        out = out.field("text", strings(text));
    }
    if let Some(served) = &result.served {
        out = out.field("served", read_set_json(served));
    }
    out.build()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(text: &str) -> Map {
        match exo_json::parse(text) {
            Ok(Value::Object(map)) => map,
            _ => Map::new(),
        }
    }

    #[test]
    fn a_request_is_read_from_validated_arguments() {
        let request = read_request(&args(
            r#"{"note":"notes/a.md","vault":"org","title":"A","type":"decision","model":"x/y",
                "observations":[{"category":"fact","text":"t","provenance":"inferred",
                  "sources":[{"title":"S","at":"m3"},{"title":"T"}],"unsourced":"said","date":"2026",
                  "effective_from":"2026-01","effective_to":"2026-02"}],
                "relations":[{"type":"relates_to","target":"B"}],"verbosity":"detailed"}"#,
        ))
        .unwrap();
        assert_eq!(request.vault.as_deref(), Some("org"));
        assert_eq!(request.type_.as_deref(), Some("decision"));
        assert_eq!(request.observations.len(), 1);
        let obs = &request.observations[0];
        assert_eq!(obs.provenance, Provenance::Inferred);
        assert_eq!(obs.sources[0].at.as_deref(), Some("m3"));
        assert_eq!(obs.sources[1].at, None);
        assert_eq!(obs.effective_to.as_deref(), Some("2026-02"));
        assert_eq!(request.relations[0].target, "B");
        assert_eq!(
            read_request(&args(r#"{"observations":[]}"#))
                .unwrap_err()
                .field(),
            Some("arguments")
        );
    }

    #[test]
    fn errors_keep_their_members() {
        let stale = exo_write::Error::StaleChecksum {
            checksum: "sha256:ab".to_string(),
            message: "moved".to_string(),
        };
        let e = write_error(&stale);
        assert_eq!(e.code, "stale_checksum");
        assert_eq!(e.message, "moved");
        assert_eq!(
            e.extra.get("checksum").and_then(Value::as_str),
            Some("sha256:ab")
        );
        let line = write_error(&exo_write::Error::invalid_line(2, "too long".to_string()));
        assert_eq!(line.code, "invalid_line");
        assert_eq!(line.message, "line 2: too long");
        assert_eq!(line.extra.get("index").and_then(Value::as_u64), Some(2));
        assert_eq!(
            write_error(&exo_write::Error::internal("x".to_string())).message,
            "internal: x"
        );
    }

    #[test]
    fn a_missing_note_is_not_found_not_a_missing_title() {
        let mut request = AppendRequest {
            note: "n.md".to_string(),
            ..AppendRequest::default()
        };
        let error = exo_write::Error::invalid("title", "give a title to create it".to_string());
        assert_eq!(for_the_caller(&error, &request).code, "invalid_argument");
        request.expected_checksum = Some("sha256:00".to_string());
        let e = for_the_caller(&error, &request);
        assert_eq!(e.code, "not_found");
        assert!(e.message.starts_with("note \"n.md\" does not exist"));
        request.title = Some("T".to_string());
        assert_eq!(for_the_caller(&error, &request).code, "invalid_argument");
    }

    #[test]
    fn a_logged_id_is_found_among_damaged_lines() {
        let text = "not json\n{\"id\":\"abc.1\"}\n[1]\n{\"id\":7}\n";
        assert!(logs_id(text, "abc.1"));
        assert!(!logs_id(text, "abc.2"));
        assert!(!logs_id("", "abc.1"));
    }
}
