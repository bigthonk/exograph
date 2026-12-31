//! A scoped projection of the same vault pass as read and links. No note body,
//! title, source quote, credential, other vault's reads or session transcript.
use std::collections::{BTreeMap, BTreeSet};
use std::fs;

use exo_access::format_rfc3339;
use exo_hash::{checksum_to_string, note_checksum, sha256_hex};
use exo_json::{ObjectBuilder, Value, to_vec};
use exo_notes::build::{VaultLog, World};
use exo_notes::rows::{TObs, Tables};
use exo_write::Root;
use exo_write::authors::read_records;
use exo_write::core::Plan;
use exo_write::fsio::internal_dir;
use exo_write::writelog::{Log, MAX_LOG_READ_CHARGE, ReadBudget, read_log};

use super::{LIMIT, MISSING, Notes, Result, UNRESOLVED, gap};

// Bound traversal as well as retained data. The regular log reader charges
// parsed entries but will otherwise keep walking even after its budget runs out.
fn check_size(root: &Root<'_>) -> Result<()> {
    let mut left = 16_u64 << 20;
    let mut count = 8192_usize;
    let mut dirs = Vec::new();
    for name in ["writes", "authors"] {
        dirs.push(internal_dir(root, &[name], false).map_err(|_| MISSING)?);
    }
    while let Some(dir) = dirs.pop() {
        let entries = match fs::read_dir(dir) {
            Ok(entries) => entries,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(_) => return Err(MISSING),
        };
        for entry in entries {
            count = count.checked_sub(1).ok_or(LIMIT)?;
            let entry = entry.map_err(|_| MISSING)?;
            let m = fs::symlink_metadata(entry.path()).map_err(|_| MISSING)?;
            if m.is_dir() {
                dirs.push(entry.path());
            } else if m.is_file() {
                left = left.checked_sub(m.len()).ok_or(LIMIT)?;
            }
        }
    }
    Ok(())
}

fn scoped_log(root: &Root<'_>) -> Result<Log> {
    check_size(root)?;
    let mut budget = ReadBudget {
        left: MAX_LOG_READ_CHARGE,
    };
    let log = read_log(root, &mut budget).map_err(|_| MISSING)?;
    if log.unreadable != 0 {
        return Err(MISSING);
    }
    Ok(log)
}

// On an unobserved change keep a pin only if all its versions are still
// present, possibly as predecessors of service appends. Never fill in a
// missing graph from this chain.
pub(super) type Versions = BTreeSet<(String, String)>;

pub(super) fn versions(root: &Root<'_>, files: &Notes) -> Result<Versions> {
    let mut versions = Versions::new();
    for (path, bytes) in files {
        versions.insert((path.clone(), note_checksum(bytes)));
    }
    for entry in scoped_log(root)?.entries.into_iter().rev() {
        if let (Some(before), Some(after)) = (entry.before, entry.after) {
            if versions.contains(&(entry.note.clone(), after)) {
                versions.insert((entry.note, before));
            }
        }
    }
    Ok(versions)
}

pub(super) fn present(batch: &Value, versions: &Versions) -> Result<bool> {
    let notes = batch["before"]["notes"].as_array().ok_or(MISSING)?;
    let events = batch["events"].as_array().ok_or(MISSING)?;
    for v in notes.iter().chain(events.iter().map(|e| &e["revision"])) {
        let path = v["path"].as_str().ok_or(MISSING)?;
        let checksum = v["checksum"].as_str().ok_or(MISSING)?;
        if !versions.contains(&(path.to_string(), checksum.to_string())) {
            return Ok(false);
        }
    }
    Ok(true)
}

// A retry can produce identical bytes. Require the exact journaled write,
// with no competing or later entry, before publishing after a crash.
pub(super) fn logged(root: &Root<'_>, order: u64, write: &str) -> Result<bool> {
    let mut found = false;
    for entry in scoped_log(root)?.entries {
        if entry.order >= Some(order) {
            if found || entry.order != Some(order) || entry.id != write {
                return Ok(false);
            }
            found = true;
        }
    }
    Ok(found)
}

fn line(obs: &TObs) -> ObjectBuilder {
    // Hand-edited brackets can contain arbitrary prose. Only a category
    // accepted by the writer belongs in the retained graph.
    let category = (obs.category.len() <= exo_write::validate::MAX_LINE_BYTES
        && exo_write::validate::is_word(&obs.category, &['_', '-'])
        && obs.category != "x")
        .then_some(obs.category.as_str());
    ObjectBuilder::new()
        .field("line", obs.line)
        .field("line_id", &obs.line_id)
        .field("category", category)
        .field("observed", obs.obs_date.as_deref())
        .field("from", obs.valid_from.as_deref())
        .field("to", obs.valid_to.as_deref())
}

fn before(
    t: &Tables,
    scope: &str,
    orders: &BTreeMap<String, Option<u64>>,
    complete: bool,
) -> Value {
    let mut notes = Vec::new();
    for n in &t.notes {
        notes.push(
            ObjectBuilder::new()
                .field("path", &n.path)
                .field("checksum", checksum_to_string(&n.checksum))
                .build(),
        );
    }
    let mut lines = Vec::new();
    for o in &t.obs {
        lines.push(
            line(o)
                .field("note", o.note)
                .field("write", o.write_id.as_deref())
                .build(),
        );
    }
    let mut relations = Vec::new();
    for r in &t.rels {
        relations.push(
            ObjectBuilder::new()
                .field("note", r.note)
                .field("line", r.line)
                .field("ord", r.ord)
                .field("kind", &r.type_)
                .field("to_note", r.to_note)
                .field("to_line_id", r.to_line_id.as_deref())
                .field("line_found", r.line_found)
                .build(),
        );
    }
    let mut served = Vec::new();
    for r in &t.reads {
        if r.note_vault.as_deref() == Some(scope) {
            served.push(
                ObjectBuilder::new()
                    .field("write", &r.write_id)
                    .field("path", &r.target)
                    .field("checksum", r.pin.as_deref())
                    .build(),
            );
        }
    }
    let mut writes = Vec::new();
    let mut through = 0;
    for w in &t.writes {
        let order = orders.get(&w.id).copied().flatten();
        through = through.max(order.unwrap_or(0));
        writes.push(
            ObjectBuilder::new()
                .field("write", &w.id)
                .field("order", order)
                .field("log_time", format_rfc3339(w.time))
                .build(),
        );
    }
    ObjectBuilder::new()
        .field("complete", complete)
        .field("through", through)
        .field("notes", notes)
        .field("lines", lines)
        .field("relations", relations)
        .field("served", served)
        .field("writes", writes)
        .build()
}

// Use the planned version only to locate the new occurrences and resolve
// their pointers. A target occurrence must exist in the pre-write tables.
// Note numbers can change when a write creates a new note.
fn events(
    old: &Tables,
    new: &Tables,
    note: &str,
    plan: &Plan,
    write: &str,
    order: u64,
    root: &Root<'_>,
) -> Result<Vec<Value>> {
    let index = new
        .notes
        .iter()
        .position(|n| n.path == note)
        .ok_or(MISSING)? as u32;
    let mut targets = BTreeMap::new();
    for o in &old.obs {
        let path = &old.notes.get(o.note as usize).ok_or(MISSING)?.path;
        targets
            .entry((path.as_str(), o.line_id.as_str()))
            .or_insert_with(Vec::new)
            .push(o);
    }
    let mut added = BTreeSet::new();
    for w in plan.written.iter().take(plan.observations) {
        added.insert(w.line);
    }
    let mut corrections = BTreeMap::new();
    for o in &new.obs {
        if o.note == index && added.contains(&o.line) && o.category == "supersedes" {
            corrections.insert(o.line, o);
        }
    }
    let mut pointed = BTreeSet::new();
    let mut out = Vec::new();
    let mut unresolved = false;
    let mut missing = false;
    let mut pointers = BTreeSet::new();
    for r in &new.rels {
        if r.note != index || r.type_ != "supersedes" {
            continue;
        }
        let Some(o) = corrections.get(&r.line) else {
            continue;
        };
        pointed.insert(r.line);
        if !r.line_found {
            unresolved = true;
            continue;
        }
        let path = &new
            .notes
            .get(r.to_note.ok_or(MISSING)? as usize)
            .ok_or(MISSING)?
            .path;
        let id = r.to_line_id.as_deref().ok_or(MISSING)?;
        if !pointers.insert((o.line, path.as_str(), id)) {
            continue;
        }
        let Some(priors) = targets.get(&(path.as_str(), id)) else {
            missing = true;
            continue;
        };
        for prior in priors {
            if out.len() >= 4096 {
                return Err(LIMIT);
            }
            let target = old.notes.get(prior.note as usize).ok_or(MISSING)?;
            let prior = line(prior)
                .field("path", path)
                .field("checksum", checksum_to_string(&target.checksum))
                .build();
            let revision = line(o)
                .field("path", note)
                .field("checksum", &plan.after)
                .build();
            let key = ObjectBuilder::new()
                .field("project", &root.config.principal)
                .field("scope", root.vault_id().to_string())
                .field("write", write)
                .field("commit", order)
                .field("prior", prior.clone())
                .field("revision", revision.clone())
                .build();
            out.push(
                ObjectBuilder::new()
                    .field("event", sha256_hex(&to_vec(&key)))
                    .field("prior", prior)
                    .field("revision", revision)
                    .build(),
            );
        }
    }
    if missing {
        gap(root, MISSING);
    }
    if unresolved || pointed.len() != corrections.len() {
        gap(root, UNRESOLVED);
    }
    Ok(out)
}

const MAX_ROWS: usize = 100_000;

// Check one captured occurrence under the write lock. Resolve pointers across
// the entire scoped vault: another note can replace this decision without
// changing its bytes. The current graph never supplies evidence or handles.
pub(crate) fn current_decision(
    root: &Root<'_>,
    files: Notes,
    path: &str,
    line: u32,
    id: &str,
) -> Result<bool> {
    let mut world = World::new(root.config);
    let scope = root.vault_id().to_string();
    let mut left = MAX_ROWS;
    for (name, bytes) in files {
        left = left.checked_sub(rows(&bytes)).ok_or(LIMIT)?;
        world.set_note(&scope, &name, bytes).map_err(|_| MISSING)?;
    }
    let t = world.tables().map_err(|_| MISSING)?;
    let Some(note) = t.notes.iter().position(|n| n.path == path) else {
        return Ok(false);
    };
    let note = note as u32;
    let present = t
        .obs
        .iter()
        .any(|o| o.note == note && o.line == line && o.line_id == id && o.category == "decision");
    // As in detailed read, only supersedes pointers from observations count.
    let mut sources = BTreeSet::new();
    for r in &t.rels {
        if r.type_ == "supersedes" && r.to_note == Some(note) && r.to_line_id.as_deref() == Some(id)
        {
            sources.insert((r.note, r.line));
        }
    }
    Ok(present && !t.obs.iter().any(|o| sources.contains(&(o.note, o.line))))
}

// Dense input can expand far beyond the file size when parsed into two
// graphs. Charge each line and potential link before constructing either.
fn check_rows(files: &Notes, note: &str, plan: &Plan) -> Result<()> {
    let mut left = MAX_ROWS;
    for (path, bytes) in files {
        if path != note {
            left = left.checked_sub(rows(bytes)).ok_or(LIMIT)?;
        }
    }
    let existing = files.get(note).map_or(0, |bytes| rows(bytes));
    if existing.max(rows(&plan.content)) > left {
        return Err(LIMIT);
    }
    Ok(())
}

fn rows(bytes: &[u8]) -> usize {
    1 + bytes.iter().filter(|b| **b == b'\n').count()
        + bytes.windows(2).filter(|w| *w == b"[[").count()
}

pub(super) fn batch(
    root: &Root<'_>,
    files: &Notes,
    note: &str,
    plan: &Plan,
    write: &str,
    order: u64,
    now: i64,
) -> Result<Option<Vec<u8>>> {
    check_rows(files, note, plan)?;
    let mut log = scoped_log(root)?;
    let records = read_records(root).map_err(|_| MISSING)?;
    // A refusal after logging can leave an abandoned entry whose session
    // number was reused. Do not attribute evidence through an ambiguous id.
    let mut orders = BTreeMap::new();
    let mut ambiguous = BTreeSet::new();
    for entry in &log.entries {
        if entry.id == write || orders.insert(entry.id.clone(), entry.order).is_some() {
            ambiguous.insert(entry.id.clone());
        }
    }
    let complete = log.damaged == 0
        && records.rejected.is_empty()
        && ambiguous.is_empty()
        && log
            .entries
            .iter()
            .all(|e| records.valid.contains_key(&e.author));
    if !complete {
        gap(root, MISSING);
        log.entries.retain(|e| !ambiguous.contains(&e.id));
    }
    let scope = root.vault_id().to_string();
    let mut world = World::new(root.config);
    world
        .set_log(
            &scope,
            VaultLog {
                entries: log.entries,
                records: records.valid,
                ..VaultLog::default()
            },
        )
        .map_err(|_| MISSING)?;
    for (path, bytes) in files {
        world
            .set_note(&scope, path, bytes.clone())
            .map_err(|_| MISSING)?;
    }
    let old = world.tables().map_err(|_| MISSING)?;
    world
        .set_note(&scope, note, plan.content.clone())
        .map_err(|_| MISSING)?;
    let new = world.tables().map_err(|_| MISSING)?;
    let events = events(&old, &new, note, plan, write, order, root)?;
    if events.is_empty() {
        return Ok(None);
    }
    let batch = ObjectBuilder::new()
        .field("version", 1)
        .field("project", &root.config.principal)
        .field("scope", &scope)
        .field("write", write)
        .field("commit", order)
        .field("recorded_at", format_rfc3339(now))
        .field("before", before(&old, &scope, &orders, complete))
        .field("events", events)
        .build();
    Ok(Some(to_vec(&batch)))
}
