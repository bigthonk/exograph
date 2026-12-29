//! Pre-change graph validation and path projection for captured revision cases.
//! Reads only immutable captured batch bytes; never reads current vault files.

use std::collections::btree_map::Entry;
use std::collections::{BTreeMap, BTreeSet, VecDeque};

use exo_access::{Reach, VaultId};
use exo_hash::{is_lower_hex, parse_checksum, sha256_hex};
use exo_json::{ObjectBuilder, Value, parse_bytes};

pub(super) const MAX_PATH_DEPTH: usize = 8;
pub(super) const MAX_PATHS_PER_CANDIDATE: usize = 64;
const MAX_PATH_WORK: usize = 8192;
const MAX_REQUEST_WORK: usize = 32_768;
const MAX_GRAPH_EDGES: usize = 65_536;

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct NoteVersion {
    pub(super) path: String,
    pub(super) checksum: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct LineObs {
    pub(super) note: u32,
    pub(super) line: u32,
    pub(super) line_id: String,
    pub(super) category: Option<String>,
    pub(super) observed: Option<String>,
    pub(super) from: Option<String>,
    pub(super) to: Option<String>,
    pub(super) write: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct RelRow {
    pub(super) note: u32,
    pub(super) line: u32,
    pub(super) kind: String,
    pub(super) to_note: Option<u32>,
    pub(super) to_line_id: Option<String>,
    pub(super) line_found: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct ServedRow {
    pub(super) write: String,
    pub(super) path: String,
    pub(super) checksum: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct EventLine {
    pub(super) path: String,
    pub(super) checksum: String,
    pub(super) line: u32,
    pub(super) line_id: String,
    pub(super) observed: Option<String>,
    pub(super) from: Option<String>,
    pub(super) to: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct BatchEvent {
    pub(super) event: String,
    pub(super) prior: EventLine,
    pub(super) prior_note: u32,
    pub(super) revision: EventLine,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct BeforeGraph {
    pub(super) complete: bool,
    pub(super) through: u64,
    pub(super) notes: Vec<NoteVersion>,
    pub(super) lines: Vec<LineObs>,
    pub(super) relations: Vec<RelRow>,
    pub(super) served: Vec<ServedRow>,
    pub(super) write_orders: BTreeMap<String, Option<u64>>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct Batch {
    pub(super) project: String,
    pub(super) scope: String,
    pub(super) commit: u64,
    pub(super) recorded_at: String,
    pub(super) before: BeforeGraph,
    pub(super) events: Vec<BatchEvent>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub(super) enum Target {
    Note(u32),
    Line(u32, u32),
}

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
struct OutHop {
    kind: String,
    target: Target,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct PathHop {
    pub(super) from_note: u32,
    pub(super) from_line: u32,
    pub(super) from_line_id: Option<String>,
    pub(super) kind: String,
    pub(super) target: Target,
    pub(super) to_line_id: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct CandidateItem {
    pub(super) note: u32,
    pub(super) line: u32,
    pub(super) line_id: String,
    pub(super) reason: &'static str,
    pub(super) observed: Option<String>,
    pub(super) from: Option<String>,
    pub(super) to: Option<String>,
    pub(super) paths: Vec<Vec<PathHop>>,
    pub(super) paths_truncated: bool,
}

/// Prepared pre-change graph for one event. Graph construction and reverse BFS
/// run once in bounded work; paths are projected lazily per requested page slice.
pub(super) struct CaseGraph<'a> {
    batch: &'a Batch,
    prior_note: u32,
    prior_line: u32,
    eligible_indices: Vec<usize>,
    line_id_by_key: BTreeMap<(u32, u32), &'a str>,
    outgoing: BTreeMap<(u32, u32), Vec<OutHop>>,
    lines_with_edges: Vec<Vec<u32>>,
    line_dist: BTreeMap<(u32, u32), usize>,
    note_dist: Vec<Option<usize>>,
    pub(super) graph_truncated: bool,
    pub(super) any_min_dist_truncated: bool,
}

pub(super) struct ProjectedPage {
    pub(super) items: Vec<CandidateItem>,
    pub(super) any_truncated: bool,
}

fn valid_hex_64(text: &str) -> bool {
    text.len() == 64 && is_lower_hex(text)
}

fn valid_checksum(text: &str) -> bool {
    parse_checksum(text).is_some()
}

fn valid_note_path(path: &str) -> bool {
    if path.is_empty() || path.starts_with('/') || path.contains('\\') || path.contains('\0') {
        return false;
    }
    for segment in path.split('/') {
        if segment.is_empty() || segment == "." || segment == ".." {
            return false;
        }
    }
    true
}

fn opt_str(v: &Value, key: &str) -> Result<Option<String>, ()> {
    match v.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) => Ok(Some(s.clone())),
        _ => Err(()),
    }
}

fn req_str<'a>(v: &'a Value, key: &str) -> Result<&'a str, ()> {
    match v.get(key) {
        Some(Value::String(s)) => Ok(s.as_str()),
        _ => Err(()),
    }
}

fn req_u32(v: &Value, key: &str) -> Result<u32, ()> {
    let n = v.get(key).and_then(Value::as_u64).ok_or(())?;
    u32::try_from(n).map_err(|_| ())
}

fn parse_event_line(v: &Value) -> Result<EventLine, ()> {
    let path = req_str(v, "path")?;
    if !valid_note_path(path) {
        return Err(());
    }
    let checksum = req_str(v, "checksum")?;
    if !valid_checksum(checksum) {
        return Err(());
    }
    let line = req_u32(v, "line")?;
    if line == 0 {
        return Err(());
    }
    let line_id = req_str(v, "line_id")?;
    if line_id.is_empty() {
        return Err(());
    }
    let _category = opt_str(v, "category")?;
    Ok(EventLine {
        path: path.to_string(),
        checksum: checksum.to_string(),
        line,
        line_id: line_id.to_string(),
        observed: opt_str(v, "observed")?,
        from: opt_str(v, "from")?,
        to: opt_str(v, "to")?,
    })
}

/// Parses and validates an immutable batch JSON blob against the expected project,
/// scope, and pre-change commit-ordering invariants (`before.through < commit`).
pub(super) fn parse_batch(
    bytes: &[u8],
    expected_project: &str,
    expected_scope: &str,
) -> Result<Batch, ()> {
    let v = parse_bytes(bytes).map_err(|_| ())?;
    if v.get("version").and_then(Value::as_u64) != Some(1) {
        return Err(());
    }
    let project = req_str(&v, "project")?;
    let scope = req_str(&v, "scope")?;
    if project != expected_project || scope != expected_scope {
        return Err(());
    }
    if req_str(&v, "write")?.is_empty() {
        return Err(());
    }
    let commit = v.get("commit").and_then(Value::as_u64).ok_or(())?;
    if commit == 0 {
        return Err(());
    }
    let recorded_at = req_str(&v, "recorded_at")?;
    if recorded_at.is_empty() {
        return Err(());
    }

    let before_val = v.get("before").ok_or(())?;
    let complete = before_val
        .get("complete")
        .and_then(Value::as_bool)
        .ok_or(())?;
    let through = before_val
        .get("through")
        .and_then(Value::as_u64)
        .ok_or(())?;
    // Pre-change boundary must strictly precede the correction commit.
    if through >= commit {
        return Err(());
    }

    let raw_notes = before_val
        .get("notes")
        .and_then(Value::as_array)
        .ok_or(())?;
    let mut notes = Vec::with_capacity(raw_notes.len());
    let mut note_index: BTreeMap<(String, String), u32> = BTreeMap::new();
    for item in raw_notes {
        let path = req_str(item, "path")?;
        let checksum = req_str(item, "checksum")?;
        if !valid_note_path(path) || !valid_checksum(checksum) {
            return Err(());
        }
        let idx = u32::try_from(notes.len()).map_err(|_| ())?;
        note_index.insert((path.to_string(), checksum.to_string()), idx);
        notes.push(NoteVersion {
            path: path.to_string(),
            checksum: checksum.to_string(),
        });
    }

    let raw_lines = before_val
        .get("lines")
        .and_then(Value::as_array)
        .ok_or(())?;
    let mut lines = Vec::with_capacity(raw_lines.len());
    let mut seen_lines: BTreeSet<(u32, u32)> = BTreeSet::new();
    let mut obs_lookup: BTreeMap<(u32, u32), String> = BTreeMap::new();
    for item in raw_lines {
        let note = req_u32(item, "note")?;
        if (note as usize) >= notes.len() {
            return Err(());
        }
        let line = req_u32(item, "line")?;
        if line == 0 || !seen_lines.insert((note, line)) {
            return Err(());
        }
        let line_id = req_str(item, "line_id")?;
        if line_id.is_empty() {
            return Err(());
        }
        obs_lookup.insert((note, line), line_id.to_string());
        lines.push(LineObs {
            note,
            line,
            line_id: line_id.to_string(),
            category: opt_str(item, "category")?,
            observed: opt_str(item, "observed")?,
            from: opt_str(item, "from")?,
            to: opt_str(item, "to")?,
            write: opt_str(item, "write")?,
        });
    }

    let raw_rels = before_val
        .get("relations")
        .and_then(Value::as_array)
        .ok_or(())?;
    let mut relations = Vec::with_capacity(raw_rels.len());
    for item in raw_rels {
        let note = req_u32(item, "note")?;
        if (note as usize) >= notes.len() {
            return Err(());
        }
        let line = req_u32(item, "line")?;
        if line == 0 {
            return Err(());
        }
        let kind = req_str(item, "kind")?;
        if kind.is_empty() {
            return Err(());
        }
        let to_note = match item.get("to_note") {
            None | Some(Value::Null) => None,
            Some(val) => {
                let n = val.as_u64().ok_or(())?;
                let idx = u32::try_from(n).map_err(|_| ())?;
                if (idx as usize) >= notes.len() {
                    return Err(());
                }
                Some(idx)
            }
        };
        let to_line_id = opt_str(item, "to_line_id")?;
        let line_found = item.get("line_found").and_then(Value::as_bool).ok_or(())?;
        relations.push(RelRow {
            note,
            line,
            kind: kind.to_string(),
            to_note,
            to_line_id,
            line_found,
        });
    }

    let raw_served = before_val
        .get("served")
        .and_then(Value::as_array)
        .ok_or(())?;
    let mut served = Vec::with_capacity(raw_served.len());
    for item in raw_served {
        let write = req_str(item, "write")?;
        let path = req_str(item, "path")?;
        if write.is_empty() || !valid_note_path(path) {
            return Err(());
        }
        let checksum = opt_str(item, "checksum")?;
        if let Some(c) = &checksum {
            if !valid_checksum(c) {
                return Err(());
            }
        }
        served.push(ServedRow {
            write: write.to_string(),
            path: path.to_string(),
            checksum,
        });
    }

    let raw_writes = before_val
        .get("writes")
        .and_then(Value::as_array)
        .ok_or(())?;
    let mut write_orders = BTreeMap::new();
    for item in raw_writes {
        let write = req_str(item, "write")?;
        if write.is_empty() {
            return Err(());
        }
        let order = match item.get("order") {
            None | Some(Value::Null) => None,
            Some(val) => {
                let ord = val.as_u64().ok_or(())?;
                // Every logged pre-change write must lie within [1, through].
                if ord == 0 || ord > through {
                    return Err(());
                }
                Some(ord)
            }
        };
        write_orders.insert(write.to_string(), order);
    }

    let raw_events = v.get("events").and_then(Value::as_array).ok_or(())?;
    if raw_events.is_empty() {
        return Err(());
    }
    let mut events = Vec::with_capacity(raw_events.len());
    let mut seen_events: BTreeSet<String> = BTreeSet::new();
    for item in raw_events {
        let event = req_str(item, "event")?;
        if !valid_hex_64(event) || !seen_events.insert(event.to_string()) {
            return Err(());
        }
        let prior = parse_event_line(item.get("prior").ok_or(())?)?;
        let revision = parse_event_line(item.get("revision").ok_or(())?)?;
        let prior_note = *note_index
            .get(&(prior.path.clone(), prior.checksum.clone()))
            .ok_or(())?;
        if obs_lookup.get(&(prior_note, prior.line)) != Some(&prior.line_id) {
            return Err(());
        }
        events.push(BatchEvent {
            event: event.to_string(),
            prior,
            prior_note,
            revision,
        });
    }

    Ok(Batch {
        project: project.to_string(),
        scope: scope.to_string(),
        commit,
        recorded_at: recorded_at.to_string(),
        before: BeforeGraph {
            complete,
            through,
            notes,
            lines,
            relations,
            served,
            write_orders,
        },
        events,
    })
}

/// Scoped opaque handle for an immutable whole-note version.
pub(super) fn note_handle(project: &str, scope: &str, path: &str, checksum: &str) -> String {
    let mut buf = Vec::new();
    buf.extend_from_slice(b"exograph-revision-note/1\0");
    buf.extend_from_slice(project.as_bytes());
    buf.push(0);
    buf.extend_from_slice(scope.as_bytes());
    buf.push(0);
    buf.extend_from_slice(path.as_bytes());
    buf.push(0);
    buf.extend_from_slice(checksum.as_bytes());
    sha256_hex(&buf)
}

/// Scoped opaque handle for an immutable line occurrence.
pub(super) fn line_handle(
    project: &str,
    scope: &str,
    path: &str,
    checksum: &str,
    line: u32,
    line_id: Option<&str>,
) -> String {
    let mut buf = Vec::new();
    buf.extend_from_slice(b"exograph-revision-line/1\0");
    buf.extend_from_slice(project.as_bytes());
    buf.push(0);
    buf.extend_from_slice(scope.as_bytes());
    buf.push(0);
    buf.extend_from_slice(path.as_bytes());
    buf.push(0);
    buf.extend_from_slice(checksum.as_bytes());
    buf.push(0);
    buf.extend_from_slice(line.to_string().as_bytes());
    buf.push(0);
    if let Some(id) = line_id {
        buf.extend_from_slice(id.as_bytes());
    }
    sha256_hex(&buf)
}

pub(super) fn note_rev_json(project: &str, scope: &str, note: &NoteVersion) -> Value {
    ObjectBuilder::new()
        .field("kind", "note")
        .field(
            "handle",
            note_handle(project, scope, &note.path, &note.checksum),
        )
        .field("vault", scope)
        .field("note", &note.path)
        .field("checksum", &note.checksum)
        .build()
}

pub(super) fn line_rev_json(
    project: &str,
    scope: &str,
    path: &str,
    checksum: &str,
    line: u32,
    line_id: Option<&str>,
) -> Value {
    ObjectBuilder::new()
        .field("kind", "line")
        .field(
            "handle",
            line_handle(project, scope, path, checksum, line, line_id),
        )
        .field("vault", scope)
        .field("note", path)
        .field("checksum", checksum)
        .field("line", u64::from(line))
        .field("line_id", line_id)
        .build()
}

pub(super) fn event_line_json(project: &str, scope: &str, line: &EventLine) -> Value {
    line_rev_json(
        project,
        scope,
        &line.path,
        &line.checksum,
        line.line,
        Some(&line.line_id),
    )
}

pub(super) fn valid_interval_json(from: Option<&str>, to: Option<&str>) -> Value {
    Value::Array(vec![
        match from {
            Some(s) => Value::String(s.to_string()),
            None => Value::Null,
        },
        match to {
            Some(s) => Value::String(s.to_string()),
            None => Value::Null,
        },
    ])
}

impl<'a> CaseGraph<'a> {
    /// Builds the bounded pre-change graph, computes reverse-BFS distances to `event`'s
    /// corrected source, and freezes the ordered list of eligible decision candidates.
    pub(super) fn build(
        batch: &'a Batch,
        event: &'a BatchEvent,
        scope: &VaultId,
        reach: &Reach,
    ) -> Self {
        let before = &batch.before;
        let prior_note = event.prior_note;
        let prior_line = event.prior.line;
        let prior_key = (prior_note, prior_line);

        if !reach.can_read(scope) {
            return Self {
                batch,
                prior_note,
                prior_line,
                eligible_indices: Vec::new(),
                line_id_by_key: BTreeMap::new(),
                outgoing: BTreeMap::new(),
                lines_with_edges: Vec::new(),
                line_dist: BTreeMap::new(),
                note_dist: Vec::new(),
                graph_truncated: false,
                any_min_dist_truncated: false,
            };
        }

        let mut note_by_ver: BTreeMap<(&str, &str), u32> = BTreeMap::new();
        for (idx, note) in before.notes.iter().enumerate() {
            note_by_ver.insert((note.path.as_str(), note.checksum.as_str()), idx as u32);
        }

        let mut line_id_by_key: BTreeMap<(u32, u32), &str> = BTreeMap::new();
        let mut lines_by_note_id: BTreeMap<(u32, &str), Vec<u32>> = BTreeMap::new();
        for obs in &before.lines {
            line_id_by_key.insert((obs.note, obs.line), obs.line_id.as_str());
            lines_by_note_id
                .entry((obs.note, obs.line_id.as_str()))
                .or_default()
                .push(obs.line);
        }
        for list in lines_by_note_id.values_mut() {
            list.sort();
            list.dedup();
        }

        let mut served_by_write: BTreeMap<&str, Vec<u32>> = BTreeMap::new();
        for row in &before.served {
            if let Some(checksum) = &row.checksum {
                if let Some(&to_note) = note_by_ver.get(&(row.path.as_str(), checksum.as_str())) {
                    served_by_write
                        .entry(row.write.as_str())
                        .or_default()
                        .push(to_note);
                }
            }
        }
        for list in served_by_write.values_mut() {
            list.sort();
            list.dedup();
        }

        let mut outgoing: BTreeMap<(u32, u32), Vec<OutHop>> = BTreeMap::new();
        let mut edge_budget = MAX_GRAPH_EDGES;
        let mut graph_truncated = false;

        for rel in &before.relations {
            let Some(to_note) = rel.to_note else {
                continue;
            };
            let origin = (rel.note, rel.line);
            match &rel.to_line_id {
                None => {
                    if edge_budget == 0 {
                        graph_truncated = true;
                        break;
                    }
                    edge_budget -= 1;
                    outgoing.entry(origin).or_default().push(OutHop {
                        kind: rel.kind.clone(),
                        target: Target::Note(to_note),
                    });
                }
                Some(target_id) => {
                    if !rel.line_found {
                        continue;
                    }
                    if let Some(target_lines) = lines_by_note_id.get(&(to_note, target_id.as_str()))
                    {
                        let entry = outgoing.entry(origin).or_default();
                        for &tl in target_lines {
                            if edge_budget == 0 {
                                graph_truncated = true;
                                break;
                            }
                            edge_budget -= 1;
                            entry.push(OutHop {
                                kind: rel.kind.clone(),
                                target: Target::Line(to_note, tl),
                            });
                        }
                        if graph_truncated {
                            break;
                        }
                    }
                }
            }
        }
        if !graph_truncated {
            for obs in &before.lines {
                if let Some(write_id) = &obs.write {
                    if let Some(targets) = served_by_write.get(write_id.as_str()) {
                        let entry = outgoing.entry((obs.note, obs.line)).or_default();
                        for &to_note in targets {
                            if edge_budget == 0 {
                                graph_truncated = true;
                                break;
                            }
                            edge_budget -= 1;
                            entry.push(OutHop {
                                kind: "served".to_string(),
                                target: Target::Note(to_note),
                            });
                        }
                        if graph_truncated {
                            break;
                        }
                    }
                }
            }
        }

        let mut lines_with_edges: Vec<Vec<u32>> = vec![Vec::new(); before.notes.len()];
        let mut rev_from_note: Vec<Vec<(u32, u32)>> = vec![Vec::new(); before.notes.len()];
        let mut rev_from_line: BTreeMap<(u32, u32), Vec<(u32, u32)>> = BTreeMap::new();
        for (&origin, hops) in outgoing.iter_mut() {
            hops.sort();
            hops.dedup();
            if !hops.is_empty() {
                lines_with_edges[origin.0 as usize].push(origin.1);
                for hop in hops.iter() {
                    match hop.target {
                        Target::Note(tn) => rev_from_note[tn as usize].push(origin),
                        Target::Line(tn, tl) => {
                            rev_from_line.entry((tn, tl)).or_default().push(origin);
                        }
                    }
                }
            }
        }
        for list in &mut lines_with_edges {
            list.sort();
            list.dedup();
        }
        for list in &mut rev_from_note {
            list.sort();
            list.dedup();
        }
        for list in rev_from_line.values_mut() {
            list.sort();
            list.dedup();
        }

        // Reverse BFS from source (exact prior line and its containing pre-change note version).
        let mut line_dist: BTreeMap<(u32, u32), usize> = BTreeMap::new();
        let mut note_dist: Vec<Option<usize>> = vec![None; before.notes.len()];
        note_dist[prior_note as usize] = Some(0);
        let mut queue: VecDeque<(u32, u32)> = VecDeque::new();

        for &origin in &rev_from_note[prior_note as usize] {
            if let Entry::Vacant(e) = line_dist.entry(origin) {
                e.insert(1);
                queue.push_back(origin);
            }
        }
        if let Some(origins) = rev_from_line.get(&prior_key) {
            for &origin in origins {
                if let Entry::Vacant(e) = line_dist.entry(origin) {
                    e.insert(1);
                    queue.push_back(origin);
                }
            }
        }

        while let Some(cur) = queue.pop_front() {
            let d = match line_dist.get(&cur) {
                Some(&d) => d,
                None => continue,
            };
            if let Some(origins) = rev_from_line.get(&cur) {
                for &origin in origins {
                    if let Entry::Vacant(e) = line_dist.entry(origin) {
                        e.insert(d.saturating_add(1));
                        queue.push_back(origin);
                    }
                }
            }
            if cur.0 != prior_note && note_dist[cur.0 as usize].is_none() {
                note_dist[cur.0 as usize] = Some(d);
                for &origin in &rev_from_note[cur.0 as usize] {
                    if let Entry::Vacant(e) = line_dist.entry(origin) {
                        e.insert(d.saturating_add(1));
                        queue.push_back(origin);
                    }
                }
            }
        }

        // Eligible candidates: every visible decision line at the boundary except the corrected source.
        let mut eligible: Vec<(bool, u64, &str, u32, &str, usize)> = Vec::new();
        for (idx, obs) in before.lines.iter().enumerate() {
            if obs.category.as_deref() != Some("decision") {
                continue;
            }
            if (obs.note, obs.line) == prior_key {
                continue;
            }
            let order = match &obs.write {
                Some(w) => before.write_orders.get(w).copied().flatten(),
                None => None,
            };
            eligible.push((
                order.is_none(),
                order.unwrap_or(u64::MAX),
                before.notes[obs.note as usize].path.as_str(),
                obs.line,
                obs.line_id.as_str(),
                idx,
            ));
        }
        eligible.sort();

        let mut eligible_indices = Vec::with_capacity(eligible.len());
        let mut any_min_dist_truncated = false;
        for (_, _, _, _, _, idx) in eligible {
            let obs = &before.lines[idx];
            if let Some(&d) = line_dist.get(&(obs.note, obs.line)) {
                if d > MAX_PATH_DEPTH {
                    any_min_dist_truncated = true;
                }
            }
            eligible_indices.push(idx);
        }

        Self {
            batch,
            prior_note,
            prior_line,
            eligible_indices,
            line_id_by_key,
            outgoing,
            lines_with_edges,
            line_dist,
            note_dist,
            graph_truncated,
            any_min_dist_truncated,
        }
    }

    pub(super) fn candidate_count(&self) -> usize {
        self.eligible_indices.len()
    }

    /// Projects only the requested slice `start..end` under a bounded per-request work budget.
    pub(super) fn project_slice(&self, start: usize, count: usize) -> ProjectedPage {
        let end = start.saturating_add(count).min(self.eligible_indices.len());
        let slice = &self.eligible_indices[start..end];
        let mut items = Vec::with_capacity(slice.len());
        let mut any_truncated = self.graph_truncated || self.any_min_dist_truncated;
        let mut request_budget = MAX_REQUEST_WORK;

        for &idx in slice {
            let obs = &self.batch.before.lines[idx];
            let origin = (obs.note, obs.line);
            let per_cand_budget = request_budget.min(MAX_PATH_WORK);
            let (paths, truncated, used) = enumerate_paths(
                origin,
                self.prior_note,
                self.prior_line,
                &self.outgoing,
                &self.lines_with_edges,
                &self.line_dist,
                &self.note_dist,
                &self.line_id_by_key,
                &self.batch.before.notes,
                per_cand_budget,
            );
            request_budget = request_budget.saturating_sub(used);
            let item_truncated = truncated || self.graph_truncated;
            if item_truncated {
                any_truncated = true;
            }
            items.push(CandidateItem {
                note: obs.note,
                line: obs.line,
                line_id: obs.line_id.clone(),
                reason: "decision",
                observed: obs.observed.clone(),
                from: obs.from.clone(),
                to: obs.to.clone(),
                paths,
                paths_truncated: item_truncated,
            });
        }

        ProjectedPage {
            items,
            any_truncated,
        }
    }
}

struct SearchFrame {
    origin: (u32, u32),
    hop_idx: usize,
    // True when this frame was pushed by a Target::Line hop (owns one entry in `current`).
    // False for the root frame and for frames pushed while iterating a whole-note target.
    owns_hop: bool,
    // When iterating lines of a whole-note target at `hop_idx`.
    note_target: Option<u32>,
    note_line_idx: usize,
}

fn is_source_target(target: Target, prior_note: u32, prior_line: u32) -> bool {
    match target {
        Target::Note(n) => n == prior_note,
        Target::Line(n, l) => n == prior_note && l == prior_line,
    }
}

fn enumerate_paths(
    start: (u32, u32),
    prior_note: u32,
    prior_line: u32,
    outgoing: &BTreeMap<(u32, u32), Vec<OutHop>>,
    lines_with_edges: &[Vec<u32>],
    line_dist: &BTreeMap<(u32, u32), usize>,
    note_dist: &[Option<usize>],
    line_id_by_key: &BTreeMap<(u32, u32), &str>,
    notes: &[NoteVersion],
    max_work: usize,
) -> (Vec<Vec<PathHop>>, bool, usize) {
    let Some(&min_dist) = line_dist.get(&start) else {
        return (Vec::new(), false, 0);
    };
    if min_dist > MAX_PATH_DEPTH {
        return (Vec::new(), true, 0);
    }
    if max_work == 0 {
        return (Vec::new(), true, 0);
    }

    let mut found: Vec<Vec<PathHop>> = Vec::new();
    let mut truncated = false;
    let mut work: usize = 0;

    for target_depth in min_dist..=MAX_PATH_DEPTH {
        if work >= max_work || (truncated && found.len() >= MAX_PATHS_PER_CANDIDATE) {
            break;
        }
        let mut stack: Vec<SearchFrame> = vec![SearchFrame {
            origin: start,
            hop_idx: 0,
            owns_hop: false,
            note_target: None,
            note_line_idx: 0,
        }];
        let mut current: Vec<PathHop> = Vec::new();
        let mut visited_lines: Vec<(u32, u32)> = vec![start];
        let mut visited_notes: Vec<u32> = Vec::new();

        while let Some(frame) = stack.last_mut() {
            if work >= max_work {
                truncated = true;
                break;
            }
            work += 1;

            let origin = frame.origin;
            let Some(hops) = outgoing.get(&origin) else {
                let owns_hop = frame.owns_hop;
                stack.pop();
                if !stack.is_empty() {
                    visited_lines.pop();
                }
                if owns_hop {
                    current.pop();
                }
                continue;
            };

            if let Some(tn) = frame.note_target {
                let candidates = &lines_with_edges[tn as usize];
                let mut next_frame: Option<(u32, u32)> = None;
                let rem = target_depth.saturating_sub(current.len());
                while frame.note_line_idx < candidates.len() {
                    if work >= max_work {
                        truncated = true;
                        break;
                    }
                    work += 1;
                    let tl = candidates[frame.note_line_idx];
                    frame.note_line_idx += 1;
                    let next_line = (tn, tl);
                    if visited_lines.contains(&next_line) {
                        continue;
                    }
                    match line_dist.get(&next_line) {
                        Some(&d) if d <= rem => {
                            next_frame = Some(next_line);
                            break;
                        }
                        Some(_) if target_depth == MAX_PATH_DEPTH => {
                            truncated = true;
                        }
                        _ => {}
                    }
                }
                if work >= max_work {
                    break;
                }
                if let Some(next_line) = next_frame {
                    visited_lines.push(next_line);
                    stack.push(SearchFrame {
                        origin: next_line,
                        hop_idx: 0,
                        owns_hop: false,
                        note_target: None,
                        note_line_idx: 0,
                    });
                } else {
                    // Done exploring continuations from `tn`; pop the whole-note hop.
                    frame.note_target = None;
                    frame.note_line_idx = 0;
                    current.pop();
                    visited_notes.pop();
                }
                continue;
            }

            if frame.hop_idx >= hops.len() {
                let owns_hop = frame.owns_hop;
                stack.pop();
                if !stack.is_empty() {
                    visited_lines.pop();
                }
                if owns_hop {
                    current.pop();
                }
                continue;
            }

            let hop = &hops[frame.hop_idx];
            frame.hop_idx += 1;
            let depth_after = current.len() + 1;
            let rem = target_depth.saturating_sub(depth_after);

            let to_line_id = match hop.target {
                Target::Note(_) => None,
                Target::Line(tn, tl) => line_id_by_key.get(&(tn, tl)).map(|s| s.to_string()),
            };
            let path_hop = PathHop {
                from_note: origin.0,
                from_line: origin.1,
                from_line_id: line_id_by_key.get(&origin).map(|s| s.to_string()),
                kind: hop.kind.clone(),
                target: hop.target,
                to_line_id,
            };

            if is_source_target(hop.target, prior_note, prior_line) {
                if rem == 0 {
                    if found.len() >= MAX_PATHS_PER_CANDIDATE {
                        truncated = true;
                        break;
                    }
                    let mut complete_path = current.clone();
                    complete_path.push(path_hop);
                    found.push(complete_path);
                }
                continue;
            }

            match hop.target {
                Target::Line(tn, tl) => {
                    let next_line = (tn, tl);
                    if visited_lines.contains(&next_line) {
                        continue;
                    }
                    let Some(&d) = line_dist.get(&next_line) else {
                        continue;
                    };
                    if d > rem {
                        if target_depth == MAX_PATH_DEPTH {
                            truncated = true;
                        }
                        continue;
                    }
                    current.push(path_hop);
                    visited_lines.push(next_line);
                    stack.push(SearchFrame {
                        origin: next_line,
                        hop_idx: 0,
                        owns_hop: true,
                        note_target: None,
                        note_line_idx: 0,
                    });
                }
                Target::Note(tn) => {
                    if visited_notes.contains(&tn) {
                        continue;
                    }
                    let Some(d) = note_dist[tn as usize] else {
                        continue;
                    };
                    if d > rem {
                        if target_depth == MAX_PATH_DEPTH
                            && has_unvisited_reachable_line(
                                &lines_with_edges[tn as usize],
                                tn,
                                &visited_lines,
                                line_dist,
                                &mut work,
                                max_work,
                            )
                        {
                            truncated = true;
                        }
                        continue;
                    }
                    current.push(path_hop);
                    visited_notes.push(tn);
                    frame.note_target = Some(tn);
                    frame.note_line_idx = 0;
                }
            }
        }
    }

    found.sort_by(|a, b| compare_paths(a, b, notes));
    found.dedup();
    (found, truncated, work)
}

fn has_unvisited_reachable_line(
    lines: &[u32],
    note: u32,
    visited_lines: &[(u32, u32)],
    line_dist: &BTreeMap<(u32, u32), usize>,
    work: &mut usize,
    max_work: usize,
) -> bool {
    for &tl in lines {
        if *work >= max_work {
            return true;
        }
        *work += 1;
        let key = (note, tl);
        if !visited_lines.contains(&key) && line_dist.contains_key(&key) {
            return true;
        }
    }
    false
}

fn compare_paths(a: &[PathHop], b: &[PathHop], notes: &[NoteVersion]) -> std::cmp::Ordering {
    a.len().cmp(&b.len()).then_with(|| {
        for (ha, hb) in a.iter().zip(b.iter()) {
            let ord = compare_hop(ha, hb, notes);
            if ord != std::cmp::Ordering::Equal {
                return ord;
            }
        }
        std::cmp::Ordering::Equal
    })
}

fn hop_key<'a>(
    h: &'a PathHop,
    notes: &'a [NoteVersion],
) -> (&'a str, u32, &'a str, &'a str, bool, &'a str, u32, &'a str) {
    let from_path = notes[h.from_note as usize].path.as_str();
    let (to_is_line, to_path, to_line) = match h.target {
        Target::Note(n) => (false, notes[n as usize].path.as_str(), 0u32),
        Target::Line(n, l) => (true, notes[n as usize].path.as_str(), l),
    };
    (
        from_path,
        h.from_line,
        h.from_line_id.as_deref().unwrap_or(""),
        h.kind.as_str(),
        to_is_line,
        to_path,
        to_line,
        h.to_line_id.as_deref().unwrap_or(""),
    )
}

fn compare_hop(a: &PathHop, b: &PathHop, notes: &[NoteVersion]) -> std::cmp::Ordering {
    hop_key(a, notes).cmp(&hop_key(b, notes))
}

#[cfg(test)]
mod tests {
    use super::*;
    use exo_access::{Chain, OrgBuilder};
    use exo_json::to_vec;

    fn hash(seed: &str) -> String {
        sha256_hex(seed.as_bytes())
    }

    fn csum(seed: &str) -> String {
        format!("sha256:{}", hash(seed))
    }

    fn org_reach() -> (VaultId, Reach) {
        let mut b = OrgBuilder::new();
        b.person("bea", &[]).unwrap();
        let org = b.finish().unwrap();
        let chain = Chain::parse("person:bea").unwrap();
        (VaultId::org(), exo_access::reach(&org, &chain).unwrap())
    }

    fn sample_batch_at(commit: u64, before: Value, events: Value) -> Vec<u8> {
        to_vec(
            &ObjectBuilder::new()
                .field("version", 1)
                .field("project", "fair")
                .field("scope", "org")
                .field("write", "w_corr")
                .field("commit", commit)
                .field("recorded_at", "2026-06-04T09:00:00Z")
                .field("before", before)
                .field("events", events)
                .build(),
        )
    }

    fn note_val(path: &str, seed: &str) -> Value {
        ObjectBuilder::new()
            .field("path", path)
            .field("checksum", csum(seed))
            .build()
    }

    fn line_val(note: u32, line: u32, id: &str, category: &str, write: Option<&str>) -> Value {
        ObjectBuilder::new()
            .field("note", note)
            .field("line", line)
            .field("line_id", id)
            .field("category", category)
            .field("observed", "2026-06-01")
            .field("from", "2026-06-01")
            .field("to", Value::Null)
            .field("write", write)
            .build()
    }

    fn rel_val(
        note: u32,
        line: u32,
        kind: &str,
        to_note: u32,
        to_line_id: Option<&str>,
        line_found: bool,
    ) -> Value {
        ObjectBuilder::new()
            .field("note", note)
            .field("line", line)
            .field("ord", 0)
            .field("kind", kind)
            .field("to_note", to_note)
            .field("to_line_id", to_line_id)
            .field("line_found", line_found)
            .build()
    }

    fn event_line_val(path: &str, seed: &str, line: u32, id: &str, category: &str) -> Value {
        ObjectBuilder::new()
            .field("path", path)
            .field("checksum", csum(seed))
            .field("line", line)
            .field("line_id", id)
            .field("category", category)
            .field("observed", "2026-06-01")
            .field("from", "2026-06-01")
            .field("to", Value::Null)
            .build()
    }

    fn write_val(id: &str, order: u64) -> Value {
        ObjectBuilder::new()
            .field("write", id)
            .field("order", order)
            .field("log_time", "2026-06-01T00:00:00Z")
            .build()
    }

    #[test]
    fn projects_cycles_duplicates_multiple_paths_distinct_kinds_and_controls() {
        let (scope, reach) = org_reach();
        let before = ObjectBuilder::new()
            .field("complete", true)
            .field("through", 6)
            .field(
                "notes",
                vec![
                    note_val("capacity.md", "cap1"),
                    note_val("dup.md", "dup1"),
                    note_val("cycle_a.md", "ca1"),
                    note_val("cycle_b.md", "cb1"),
                    note_val("diamond.md", "dia1"),
                    note_val("control.md", "ctl1"),
                ],
            )
            .field(
                "lines",
                vec![
                    line_val(0, 5, "src111111111", "decision", Some("w1")),
                    line_val(0, 6, "oth222222222", "fact", Some("w1")),
                    line_val(1, 5, "dup333333333", "decision", Some("w2")),
                    line_val(1, 6, "dup333333333", "decision", Some("w2")),
                    line_val(2, 5, "cya444444444", "decision", Some("w3")),
                    line_val(3, 5, "cyb555555555", "decision", Some("w4")),
                    line_val(4, 5, "dia666666666", "decision", Some("w5")),
                    line_val(5, 5, "ctl777777777", "decision", Some("w6")),
                ],
            )
            .field(
                "relations",
                vec![
                    rel_val(1, 5, "mentions", 0, None, false),
                    rel_val(1, 6, "src", 0, Some("src111111111"), true),
                    rel_val(2, 5, "mentions", 3, None, false),
                    rel_val(3, 5, "mentions", 2, None, false),
                    rel_val(3, 5, "mentions", 0, None, false),
                    rel_val(4, 5, "mentions", 1, Some("dup333333333"), true),
                    rel_val(4, 5, "mentions", 0, None, false),
                    rel_val(4, 5, "src", 0, None, false),
                    rel_val(5, 5, "mentions", 0, Some("oth222222222"), true),
                ],
            )
            .field(
                "served",
                vec![
                    ObjectBuilder::new()
                        .field("write", "w5")
                        .field("path", "capacity.md")
                        .field("checksum", csum("cap1"))
                        .build(),
                ],
            )
            .field(
                "writes",
                vec![
                    write_val("w1", 1),
                    write_val("w2", 2),
                    write_val("w3", 3),
                    write_val("w4", 4),
                    write_val("w5", 5),
                    write_val("w6", 6),
                ],
            )
            .build();
        let events = Value::Array(vec![
            ObjectBuilder::new()
                .field("event", hash("e1"))
                .field(
                    "prior",
                    event_line_val("capacity.md", "cap1", 5, "src111111111", "decision"),
                )
                .field(
                    "revision",
                    event_line_val("capacity.md", "cap2", 7, "new999999999", "supersedes"),
                )
                .build(),
        ]);

        let raw = sample_batch_at(7, before, events);
        let batch = parse_batch(&raw, "fair", "org").unwrap();
        let graph = CaseGraph::build(&batch, &batch.events[0], &scope, &reach);
        let projected = graph.project_slice(0, graph.candidate_count());
        assert!(!projected.any_truncated);
        let ids: Vec<(&str, u32)> = projected
            .items
            .iter()
            .map(|c| (batch.before.notes[c.note as usize].path.as_str(), c.line))
            .collect();
        assert_eq!(
            ids,
            vec![
                ("dup.md", 5),
                ("dup.md", 6),
                ("cycle_a.md", 5),
                ("cycle_b.md", 5),
                ("diamond.md", 5),
                ("control.md", 5),
            ]
        );
        assert_eq!(projected.items[0].paths.len(), 1);
        assert_eq!(projected.items[0].paths[0][0].kind, "mentions");
        assert_eq!(projected.items[0].paths[0][0].target, Target::Note(0));
        assert_eq!(projected.items[1].paths.len(), 1);
        assert_eq!(projected.items[1].paths[0][0].kind, "src");
        assert_eq!(projected.items[1].paths[0][0].target, Target::Line(0, 5));
        assert_eq!(projected.items[2].paths.len(), 1);
        assert_eq!(projected.items[2].paths[0].len(), 2);
        assert_eq!(projected.items[4].paths.len(), 5);
        let direct_kinds: Vec<&str> = projected.items[4]
            .paths
            .iter()
            .filter(|p| p.len() == 1)
            .map(|p| p[0].kind.as_str())
            .collect();
        assert_eq!(direct_kinds, vec!["mentions", "served", "src"]);
        let indirect_origins: Vec<u32> = projected.items[4]
            .paths
            .iter()
            .filter(|p| p.len() == 2)
            .map(|p| p[1].from_line)
            .collect();
        assert_eq!(indirect_origins, vec![5, 6]);
        assert!(projected.items[5].paths.is_empty());
    }

    #[test]
    fn whole_note_continuation_preserves_multiple_origins_and_respects_served_checksum() {
        let (scope, reach) = org_reach();
        let before = ObjectBuilder::new()
            .field("complete", true)
            .field("through", 4)
            .field(
                "notes",
                vec![
                    note_val("capacity.md", "cap1"),
                    note_val("mid.md", "mid1"),
                    note_val("leaf.md", "leaf1"),
                    note_val("stale.md", "stale1"),
                ],
            )
            .field(
                "lines",
                vec![
                    line_val(0, 5, "src111111111", "fact", Some("w1")),
                    line_val(1, 5, "mid111111111", "decision", Some("w2")),
                    line_val(1, 6, "mid111111111", "decision", Some("w2")),
                    line_val(2, 5, "lef111111111", "decision", Some("w3")),
                    line_val(3, 5, "stl111111111", "decision", Some("w4")),
                ],
            )
            .field(
                "relations",
                vec![
                    rel_val(1, 5, "mentions", 0, None, false),
                    rel_val(1, 6, "src", 0, None, false),
                    rel_val(2, 5, "mentions", 1, None, false),
                ],
            )
            .field(
                "served",
                vec![
                    ObjectBuilder::new()
                        .field("write", "w4")
                        .field("path", "capacity.md")
                        .field("checksum", csum("older-cap"))
                        .build(),
                ],
            )
            .field(
                "writes",
                vec![
                    write_val("w1", 1),
                    write_val("w2", 2),
                    write_val("w3", 3),
                    write_val("w4", 4),
                ],
            )
            .build();
        let events = Value::Array(vec![
            ObjectBuilder::new()
                .field("event", hash("e-whole"))
                .field(
                    "prior",
                    event_line_val("capacity.md", "cap1", 5, "src111111111", "fact"),
                )
                .field(
                    "revision",
                    event_line_val("capacity.md", "cap2", 6, "new222222222", "supersedes"),
                )
                .build(),
        ]);
        let batch = parse_batch(&sample_batch_at(5, before, events), "fair", "org").unwrap();
        let graph = CaseGraph::build(&batch, &batch.events[0], &scope, &reach);
        let projected = graph.project_slice(0, graph.candidate_count());
        assert!(!projected.any_truncated);
        let leaf = &projected.items[2];
        assert_eq!(leaf.paths.len(), 2);
        assert_eq!(leaf.paths[0][1].from_line, 5);
        assert_eq!(leaf.paths[0][1].kind, "mentions");
        assert_eq!(leaf.paths[1][1].from_line, 6);
        assert_eq!(leaf.paths[1][1].kind, "src");
        assert!(projected.items[3].paths.is_empty());
    }

    #[test]
    fn reports_truncation_for_deep_and_mixed_length_paths_and_rejects_bad_boundaries() {
        let (scope, reach) = org_reach();
        // Build a 10-hop chain (n10 -> ... -> n1 -> n0) PLUS a mixed-length decision
        // with BOTH a direct 1-hop mention to n0 AND a 9-hop path via n8.
        let mut notes = vec![note_val("n0.md", "n0")];
        let mut lines = vec![line_val(0, 5, "l00000000000", "fact", Some("w0"))];
        let mut rels = Vec::new();
        let mut writes = vec![write_val("w0", 1)];
        for i in 1..=10u32 {
            let name = format!("n{i}.md");
            notes.push(note_val(&name, &name));
            let w = format!("w{i}");
            lines.push(line_val(i, 5, &format!("l{i:011}"), "decision", Some(&w)));
            rels.push(rel_val(i, 5, "mentions", i - 1, None, false));
            writes.push(write_val(&w, u64::from(i) + 1));
        }
        // Mixed-length candidate (note 11): 1-hop to n0 AND 9-hop via n8 (1 + 8 = 9 hops).
        notes.push(note_val("mixed.md", "mixed"));
        lines.push(line_val(11, 5, "lmixed000000", "decision", Some("w11")));
        rels.push(rel_val(11, 5, "mentions", 0, None, false));
        rels.push(rel_val(11, 5, "mentions", 8, None, false));
        writes.push(write_val("w11", 12));

        let make_before = |through: u64, extra_writes: Vec<Value>| {
            let mut all_writes = writes.clone();
            all_writes.extend(extra_writes);
            ObjectBuilder::new()
                .field("complete", true)
                .field("through", through)
                .field("notes", notes.clone())
                .field("lines", lines.clone())
                .field("relations", rels.clone())
                .field("served", Value::Array(Vec::new()))
                .field("writes", all_writes)
                .build()
        };
        let events = Value::Array(vec![
            ObjectBuilder::new()
                .field("event", hash("e-deep"))
                .field(
                    "prior",
                    event_line_val("n0.md", "n0", 5, "l00000000000", "fact"),
                )
                .field(
                    "revision",
                    event_line_val("n0.md", "n0-new", 6, "l99999999999", "supersedes"),
                )
                .build(),
        ]);

        // Reject impossible pre-change boundaries: through == commit, through > commit, write order > through.
        assert!(
            parse_batch(
                &sample_batch_at(12, make_before(12, vec![]), events.clone()),
                "fair",
                "org"
            )
            .is_err()
        );
        assert!(
            parse_batch(
                &sample_batch_at(10, make_before(12, vec![]), events.clone()),
                "fair",
                "org"
            )
            .is_err()
        );
        assert!(
            parse_batch(
                &sample_batch_at(
                    14,
                    make_before(12, vec![write_val("w_late", 13)]),
                    events.clone()
                ),
                "fair",
                "org",
            )
            .is_err()
        );

        let raw = sample_batch_at(13, make_before(12, vec![]), events);
        let batch = parse_batch(&raw, "fair", "org").unwrap();
        let graph = CaseGraph::build(&batch, &batch.events[0], &scope, &reach);
        let projected = graph.project_slice(0, graph.candidate_count());
        assert!(projected.any_truncated);
        // Hop 8 (index 7) fits completely, hop 9 (index 8) is truncated.
        assert!(!projected.items[7].paths_truncated);
        assert_eq!(projected.items[7].paths[0].len(), MAX_PATH_DEPTH);
        assert!(projected.items[8].paths_truncated);
        assert!(projected.items[8].paths.is_empty());
        // Mixed-length candidate (index 10) keeps its 1-hop path AND flags paths_truncated = true
        // because its 9-hop path via n8 was omitted at MAX_PATH_DEPTH.
        let mixed = &projected.items[10];
        assert_eq!(mixed.paths.len(), 1);
        assert_eq!(mixed.paths[0].len(), 1);
        assert!(mixed.paths_truncated);

        // Mismatched project/scope is rejected.
        assert!(parse_batch(&raw, "other", "org").is_err());
        assert!(parse_batch(&raw, "fair", "team/ops").is_err());
    }

    #[test]
    fn large_graph_slice_pagination_and_edge_budget_stay_bounded() {
        let (scope, reach) = org_reach();
        let mut notes = vec![note_val("source.md", "src")];
        let mut lines = vec![line_val(0, 5, "src000000000", "fact", Some("w0"))];
        let mut rels = Vec::new();
        let mut writes = vec![write_val("w0", 1)];
        for i in 1..=250u32 {
            let name = format!("d{i:03}.md");
            notes.push(note_val(&name, &name));
            let w = format!("w{i}");
            lines.push(line_val(i, 5, &format!("dec{i:09}"), "decision", Some(&w)));
            rels.push(rel_val(i, 5, "mentions", 0, None, false));
            writes.push(write_val(&w, u64::from(i) + 1));
        }
        let before = ObjectBuilder::new()
            .field("complete", true)
            .field("through", 251)
            .field("notes", notes)
            .field("lines", lines)
            .field("relations", rels)
            .field("served", Value::Array(Vec::new()))
            .field("writes", writes)
            .build();
        let events = Value::Array(vec![
            ObjectBuilder::new()
                .field("event", hash("e-large"))
                .field(
                    "prior",
                    event_line_val("source.md", "src", 5, "src000000000", "fact"),
                )
                .field(
                    "revision",
                    event_line_val("source.md", "src2", 6, "new000000000", "supersedes"),
                )
                .build(),
        ]);
        let batch = parse_batch(&sample_batch_at(252, before, events), "fair", "org").unwrap();
        let graph = CaseGraph::build(&batch, &batch.events[0], &scope, &reach);
        assert_eq!(graph.candidate_count(), 250);
        assert!(!graph.graph_truncated);
        // Project only a single-item slice at offset 120.
        let slice = graph.project_slice(120, 1);
        assert_eq!(slice.items.len(), 1);
        assert!(!slice.any_truncated);
        assert_eq!(
            batch.before.notes[slice.items[0].note as usize].path,
            "d121.md"
        );
        assert_eq!(slice.items[0].paths.len(), 1);
    }
}
