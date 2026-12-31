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
    pub(super) path_limit_hit: bool,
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
}

pub(super) struct ProjectedPage {
    pub(super) items: Vec<CandidateItem>,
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
        if note_index
            .insert((path.to_string(), checksum.to_string()), idx)
            .is_some()
        {
            return Err(());
        }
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
    let mut max_order: u64 = 0;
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
                max_order = max_order.max(ord);
                Some(ord)
            }
        };
        // One write has one place in the order. A second entry for the same id would
        // replace the first here, and candidates would be ordered by whichever came last.
        if write_orders.insert(write.to_string(), order).is_some() {
            return Err(());
        }
    }
    // Capture computes `through` as the maximum represented write order (0 if none).
    if max_order != through {
        return Err(());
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

impl BatchEvent {
    pub(super) fn eligible(&self, obs: &LineObs) -> bool {
        obs.category.as_deref() == Some("decision")
            && (obs.note, obs.line) != (self.prior_note, self.prior.line)
    }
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
            if !event.eligible(obs) {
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
        for (_, _, _, _, _, idx) in eligible {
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
        }
    }

    pub(super) fn candidate_count(&self) -> usize {
        self.eligible_indices.len()
    }

    pub(super) fn edge_limit_hit(&self) -> bool {
        self.graph_truncated
    }

    /// Projects only the requested slice `start..end` under a bounded per-request work budget.
    pub(super) fn project_slice(&self, start: usize, count: usize) -> ProjectedPage {
        self.project_slice_with_budget(start, count, MAX_PATH_WORK, MAX_REQUEST_WORK)
    }

    pub(super) fn project_slice_with_budget(
        &self,
        start: usize,
        count: usize,
        per_candidate_cap: usize,
        request_cap: usize,
    ) -> ProjectedPage {
        let end = start.saturating_add(count).min(self.eligible_indices.len());
        let slice = &self.eligible_indices[start..end];
        let mut items = Vec::with_capacity(slice.len());
        let mut request_budget = request_cap;

        for &idx in slice {
            let obs = &self.batch.before.lines[idx];
            let origin = (obs.note, obs.line);
            let per_cand_budget = request_budget.min(per_candidate_cap);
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
            items.push(CandidateItem {
                note: obs.note,
                line: obs.line,
                line_id: obs.line_id.clone(),
                reason: "decision",
                observed: obs.observed.clone(),
                from: obs.from.clone(),
                to: obs.to.clone(),
                paths,
                paths_truncated: truncated || self.graph_truncated,
                path_limit_hit: truncated,
            });
        }

        ProjectedPage { items }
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
        if truncated && found.len() >= MAX_PATHS_PER_CANDIDATE {
            break;
        }
        if work >= max_work {
            truncated = true;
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
                let mut budget_hit = false;
                let rem = target_depth.saturating_sub(current.len());
                while frame.note_line_idx < candidates.len() {
                    if work >= max_work {
                        truncated = true;
                        budget_hit = true;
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
                        Some(_)
                            if target_depth == MAX_PATH_DEPTH
                                && !truncated
                                && can_reach_avoiding_visited(
                                    &[next_line],
                                    prior_note,
                                    prior_line,
                                    outgoing,
                                    lines_with_edges,
                                    &visited_lines,
                                    &visited_notes,
                                    None,
                                    &mut work,
                                    max_work,
                                ) =>
                        {
                            truncated = true;
                        }
                        _ => {}
                    }
                }
                if let Some(next_line) = next_frame {
                    if work >= max_work {
                        truncated = true;
                        break;
                    }
                    visited_lines.push(next_line);
                    stack.push(SearchFrame {
                        origin: next_line,
                        hop_idx: 0,
                        owns_hop: false,
                        note_target: None,
                        note_line_idx: 0,
                    });
                } else if budget_hit {
                    break;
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

            if work >= max_work {
                truncated = true;
                break;
            }
            work += 1;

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
                        if target_depth == MAX_PATH_DEPTH
                            && !truncated
                            && can_reach_avoiding_visited(
                                &[next_line],
                                prior_note,
                                prior_line,
                                outgoing,
                                lines_with_edges,
                                &visited_lines,
                                &visited_notes,
                                None,
                                &mut work,
                                max_work,
                            )
                        {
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
                        if target_depth == MAX_PATH_DEPTH && !truncated {
                            let mut starts = Vec::new();
                            let mut note_budget_hit = false;
                            for &tl in &lines_with_edges[tn as usize] {
                                if work >= max_work {
                                    note_budget_hit = true;
                                    break;
                                }
                                work += 1;
                                let key = (tn, tl);
                                if !visited_lines.contains(&key) && line_dist.contains_key(&key) {
                                    starts.push(key);
                                }
                            }
                            if note_budget_hit
                                || (!starts.is_empty()
                                    && can_reach_avoiding_visited(
                                        &starts,
                                        prior_note,
                                        prior_line,
                                        outgoing,
                                        lines_with_edges,
                                        &visited_lines,
                                        &visited_notes,
                                        Some(tn),
                                        &mut work,
                                        max_work,
                                    ))
                            {
                                truncated = true;
                            }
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

/// Checks whether a simple continuation from any line in `starts` can reach
/// `(prior_note, prior_line)` without revisiting `visited_lines` or `visited_notes`.
/// Conservatively returns `true` if `work` reaches `max_work` before ruling it out.
#[expect(
    clippy::too_many_arguments,
    reason = "bounded residual reachability helper avoids an extra state struct"
)]
fn can_reach_avoiding_visited(
    starts: &[(u32, u32)],
    prior_note: u32,
    prior_line: u32,
    outgoing: &BTreeMap<(u32, u32), Vec<OutHop>>,
    lines_with_edges: &[Vec<u32>],
    visited_lines: &[(u32, u32)],
    visited_notes: &[u32],
    extra_visited_note: Option<u32>,
    work: &mut usize,
    max_work: usize,
) -> bool {
    let mut queue: VecDeque<(u32, u32)> = VecDeque::new();
    let mut seen_lines: BTreeSet<(u32, u32)> = BTreeSet::new();
    let mut seen_notes: BTreeSet<u32> = BTreeSet::new();
    if let Some(n) = extra_visited_note {
        seen_notes.insert(n);
    }
    for &start in starts {
        if !visited_lines.contains(&start) && seen_lines.insert(start) {
            queue.push_back(start);
        }
    }
    while let Some(curr) = queue.pop_front() {
        if *work >= max_work {
            return true;
        }
        *work += 1;
        let Some(hops) = outgoing.get(&curr) else {
            continue;
        };
        for hop in hops {
            if *work >= max_work {
                return true;
            }
            *work += 1;
            if is_source_target(hop.target, prior_note, prior_line) {
                return true;
            }
            match hop.target {
                Target::Line(tn, tl) => {
                    let next = (tn, tl);
                    if !visited_lines.contains(&next) && seen_lines.insert(next) {
                        queue.push_back(next);
                    }
                }
                Target::Note(tn) => {
                    if visited_notes.contains(&tn) || !seen_notes.insert(tn) {
                        continue;
                    }
                    for &tl in &lines_with_edges[tn as usize] {
                        if *work >= max_work {
                            return true;
                        }
                        *work += 1;
                        let next = (tn, tl);
                        if !visited_lines.contains(&next) && seen_lines.insert(next) {
                            queue.push_back(next);
                        }
                    }
                }
            }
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
        assert!(projected.items.iter().all(|c| !c.paths_truncated));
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
        assert!(projected.items.iter().all(|c| !c.paths_truncated));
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

        // Reject impossible pre-change boundaries: through == commit, through > commit,
        // write order > through, and through exceeding max represented write order (or non-zero
        // through when no writes are represented).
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
        assert!(
            parse_batch(
                &sample_batch_at(20, make_before(19, vec![]), events.clone()),
                "fair",
                "org",
            )
            .is_err()
        );
        let zero_writes_bad = ObjectBuilder::new()
            .field("complete", true)
            .field("through", 1)
            .field("notes", vec![note_val("n0.md", "n0")])
            .field("lines", vec![line_val(0, 5, "l00000000000", "fact", None)])
            .field("relations", Value::Array(Vec::new()))
            .field("served", Value::Array(Vec::new()))
            .field("writes", Value::Array(Vec::new()))
            .build();
        assert!(
            parse_batch(
                &sample_batch_at(2, zero_writes_bad, events.clone()),
                "fair",
                "org"
            )
            .is_err()
        );
        let zero_writes_ok = ObjectBuilder::new()
            .field("complete", true)
            .field("through", 0)
            .field("notes", vec![note_val("n0.md", "n0")])
            .field("lines", vec![line_val(0, 5, "l00000000000", "fact", None)])
            .field("relations", Value::Array(Vec::new()))
            .field("served", Value::Array(Vec::new()))
            .field("writes", Value::Array(Vec::new()))
            .build();
        assert!(
            parse_batch(
                &sample_batch_at(1, zero_writes_ok, events.clone()),
                "fair",
                "org"
            )
            .is_ok()
        );

        // Reject duplicate (path, checksum) note-version entries that could defeat source exclusion.
        let dup_notes_before = ObjectBuilder::new()
            .field("complete", true)
            .field("through", 1)
            .field(
                "notes",
                vec![note_val("n0.md", "n0"), note_val("n0.md", "n0")],
            )
            .field(
                "lines",
                vec![
                    line_val(0, 5, "l00000000000", "decision", Some("w0")),
                    line_val(1, 5, "l00000000000", "decision", Some("w0")),
                ],
            )
            .field("relations", Value::Array(Vec::new()))
            .field("served", Value::Array(Vec::new()))
            .field("writes", vec![write_val("w0", 1)])
            .build();
        assert!(
            parse_batch(
                &sample_batch_at(2, dup_notes_before, events.clone()),
                "fair",
                "org",
            )
            .is_err()
        );

        let raw = sample_batch_at(13, make_before(12, vec![]), events);
        let batch = parse_batch(&raw, "fair", "org").unwrap();
        let graph = CaseGraph::build(&batch, &batch.events[0], &scope, &reach);
        let projected = graph.project_slice(0, graph.candidate_count());
        assert!(projected.items.iter().any(|c| c.paths_truncated));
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
    fn exact_work_budget_long_cycle_boundaries_and_scoped_handles() {
        let (scope, reach) = org_reach();

        // 1. Exact-budget whole-note continuation: D -> whole note N (8 lines, only line 8 reaches S).
        //    Hop D->N consumes 1 unit, scanning 8 lines consumes 8 units (total 9);
        //    with max_work = 9 the continuation is discovered right at the budget boundary
        //    and MUST report paths_truncated = true (never paths=[] with truncated=false).
        {
            let mut lines = vec![
                line_val(0, 5, "src000000000", "fact", Some("w0")),
                line_val(2, 5, "dec000000000", "decision", Some("w1")),
            ];
            let mut rels = vec![rel_val(2, 5, "mentions", 1, None, false)];
            for i in 1..=8u32 {
                lines.push(line_val(1, i, &format!("mid{i:09}"), "fact", Some("w0")));
                if i < 8 {
                    // Self-loop keeps lines 1..7 in lines_with_edges without reaching S.
                    rels.push(rel_val(
                        1,
                        i,
                        "mentions",
                        1,
                        Some(&format!("mid{i:09}")),
                        true,
                    ));
                } else {
                    rels.push(rel_val(1, i, "mentions", 0, None, false));
                }
            }
            let before = ObjectBuilder::new()
                .field("complete", true)
                .field("through", 2)
                .field(
                    "notes",
                    vec![
                        note_val("s.md", "s"),
                        note_val("mid.md", "m"),
                        note_val("d.md", "d"),
                    ],
                )
                .field("lines", lines)
                .field("relations", rels)
                .field("served", Value::Array(Vec::new()))
                .field("writes", vec![write_val("w0", 1), write_val("w1", 2)])
                .build();
            let events = Value::Array(vec![
                ObjectBuilder::new()
                    .field("event", hash("e-budget-note"))
                    .field(
                        "prior",
                        event_line_val("s.md", "s", 5, "src000000000", "fact"),
                    )
                    .field(
                        "revision",
                        event_line_val("s.md", "s2", 6, "new000000000", "supersedes"),
                    )
                    .build(),
            ]);
            let batch = parse_batch(&sample_batch_at(3, before, events), "fair", "org").unwrap();
            let graph = CaseGraph::build(&batch, &batch.events[0], &scope, &reach);
            // At exact budget 9, the continuation at line 8 is found on unit 9 and cannot be explored.
            let tight = graph.project_slice_with_budget(0, 1, 9, 9);
            assert!(tight.items[0].paths.is_empty());
            assert!(tight.items[0].paths_truncated);
            assert!(tight.items[0].path_limit_hit);
            // With generous budget, the single 2-hop path is returned untruncated.
            let full = graph.project_slice(0, 1);
            assert_eq!(full.items[0].paths.len(), 1);
            assert_eq!(full.items[0].paths[0].len(), 2);
            assert!(!full.items[0].paths_truncated);
        }

        // 2. Exact-budget 2-hop graph (D -> M -> S) with max_work = 1, 2, 3.
        {
            let before = ObjectBuilder::new()
                .field("complete", true)
                .field("through", 2)
                .field(
                    "notes",
                    vec![
                        note_val("s.md", "s"),
                        note_val("m.md", "m"),
                        note_val("d.md", "d"),
                    ],
                )
                .field(
                    "lines",
                    vec![
                        line_val(0, 5, "src000000000", "fact", Some("w0")),
                        line_val(1, 5, "mid000000000", "fact", Some("w0")),
                        line_val(2, 5, "dec000000000", "decision", Some("w1")),
                    ],
                )
                .field(
                    "relations",
                    vec![
                        rel_val(2, 5, "mentions", 1, Some("mid000000000"), true),
                        rel_val(1, 5, "mentions", 0, Some("src000000000"), true),
                    ],
                )
                .field("served", Value::Array(Vec::new()))
                .field("writes", vec![write_val("w0", 1), write_val("w1", 2)])
                .build();
            let events = Value::Array(vec![
                ObjectBuilder::new()
                    .field("event", hash("e-2hop"))
                    .field(
                        "prior",
                        event_line_val("s.md", "s", 5, "src000000000", "fact"),
                    )
                    .field(
                        "revision",
                        event_line_val("s.md", "s2", 6, "new000000000", "supersedes"),
                    )
                    .build(),
            ]);
            let batch = parse_batch(&sample_batch_at(3, before, events), "fair", "org").unwrap();
            let graph = CaseGraph::build(&batch, &batch.events[0], &scope, &reach);
            for cap in [1usize, 2, 3] {
                let p = graph.project_slice_with_budget(0, 1, cap, cap);
                assert!(
                    !p.items[0].paths.is_empty() || p.items[0].paths_truncated,
                    "budget {cap} silently dropped path"
                );
                assert!(
                    p.items[0].paths_truncated,
                    "budget {cap} did not finish depth 8"
                );
            }
            let full = graph.project_slice(0, 1);
            assert_eq!(full.items[0].paths.len(), 1);
            assert!(!full.items[0].paths_truncated);
        }

        // 3. Long 8-edge cycle (D -> A -> B -> C -> E -> F -> G -> H -> D, plus D -> S):
        //    must return the sole simple path [D -> S] with paths_truncated = false!
        {
            let names = ["s", "d", "a", "b", "c", "e", "f", "g", "h"];
            let notes: Vec<Value> = names
                .iter()
                .map(|n| note_val(&format!("{n}.md"), n))
                .collect();
            let mut lines = vec![
                line_val(0, 5, "src000000000", "fact", Some("w0")),
                line_val(1, 5, "dec000000000", "decision", Some("w1")),
            ];
            for (idx, n) in names.iter().enumerate().skip(2) {
                lines.push(line_val(
                    idx as u32,
                    5,
                    &format!("cyc{n}00000000"),
                    "fact",
                    Some("w0"),
                ));
            }
            let rels = vec![
                rel_val(1, 5, "mentions", 0, Some("src000000000"), true), // D -> S
                rel_val(1, 5, "mentions", 2, Some("cyca00000000"), true), // D -> A
                rel_val(2, 5, "mentions", 3, Some("cycb00000000"), true), // A -> B
                rel_val(3, 5, "mentions", 4, Some("cycc00000000"), true), // B -> C
                rel_val(4, 5, "mentions", 5, Some("cyce00000000"), true), // C -> E
                rel_val(5, 5, "mentions", 6, Some("cycf00000000"), true), // E -> F
                rel_val(6, 5, "mentions", 7, Some("cycg00000000"), true), // F -> G
                rel_val(7, 5, "mentions", 8, Some("cych00000000"), true), // G -> H
                rel_val(8, 5, "mentions", 1, Some("dec000000000"), true), // H -> D
            ];
            let before = ObjectBuilder::new()
                .field("complete", true)
                .field("through", 2)
                .field("notes", notes)
                .field("lines", lines)
                .field("relations", rels)
                .field("served", Value::Array(Vec::new()))
                .field("writes", vec![write_val("w0", 1), write_val("w1", 2)])
                .build();
            let events = Value::Array(vec![
                ObjectBuilder::new()
                    .field("event", hash("e-long-cycle"))
                    .field(
                        "prior",
                        event_line_val("s.md", "s", 5, "src000000000", "fact"),
                    )
                    .field(
                        "revision",
                        event_line_val("s.md", "s2", 6, "new000000000", "supersedes"),
                    )
                    .build(),
            ]);
            let batch = parse_batch(&sample_batch_at(3, before, events), "fair", "org").unwrap();
            let graph = CaseGraph::build(&batch, &batch.events[0], &scope, &reach);
            let projected = graph.project_slice(0, 1);
            assert_eq!(projected.items[0].paths.len(), 1);
            assert_eq!(projected.items[0].paths[0].len(), 1);
            assert!(
                !projected.items[0].paths_truncated,
                "8-edge cycle back through D must not trigger false depth truncation"
            );
        }

        // 4. Scoped handle separation across project and scope for otherwise identical revisions.
        let h_a = line_handle("fair", "org", "a.md", &csum("v1"), 5, Some("abc123456789"));
        let h_proj = line_handle("other", "org", "a.md", &csum("v1"), 5, Some("abc123456789"));
        let h_scope = line_handle(
            "fair",
            "team/ops",
            "a.md",
            &csum("v1"),
            5,
            Some("abc123456789"),
        );
        assert_ne!(h_a, h_proj);
        assert_ne!(h_a, h_scope);
        assert_ne!(h_proj, h_scope);
        let n_a = note_handle("fair", "org", "a.md", &csum("v1"));
        let n_proj = note_handle("other", "org", "a.md", &csum("v1"));
        let n_scope = note_handle("fair", "team/ops", "a.md", &csum("v1"));
        assert_ne!(n_a, n_proj);
        assert_ne!(n_a, n_scope);
        assert_ne!(n_proj, n_scope);
    }

    #[test]
    fn large_graph_crosses_edge_and_request_work_boundaries() {
        let (scope, reach) = org_reach();

        // Part A: Cross the real MAX_GRAPH_EDGES (65,536) limit via duplicate target expansion
        // (260 source lines referencing a line_id that occurs 260 times in a note = 67,600 edges).
        {
            let mut lines = vec![line_val(0, 1, "src000000000", "fact", Some("w0"))];
            let mut rels = Vec::new();
            for i in 1..=260u32 {
                lines.push(line_val(1, i, "dup000000000", "fact", Some("w0")));
                lines.push(line_val(
                    2,
                    i,
                    &format!("dec{i:09}"),
                    "decision",
                    Some("w1"),
                ));
                rels.push(rel_val(2, i, "mentions", 1, Some("dup000000000"), true));
            }
            rels.push(rel_val(1, 1, "mentions", 0, Some("src000000000"), true));
            let before = ObjectBuilder::new()
                .field("complete", true)
                .field("through", 2)
                .field(
                    "notes",
                    vec![
                        note_val("s.md", "s"),
                        note_val("dup.md", "dup"),
                        note_val("d.md", "d"),
                    ],
                )
                .field("lines", lines)
                .field("relations", rels)
                .field("served", Value::Array(Vec::new()))
                .field("writes", vec![write_val("w0", 1), write_val("w1", 2)])
                .build();
            let events = Value::Array(vec![
                ObjectBuilder::new()
                    .field("event", hash("e-edge-cap"))
                    .field(
                        "prior",
                        event_line_val("s.md", "s", 1, "src000000000", "fact"),
                    )
                    .field(
                        "revision",
                        event_line_val("s.md", "s2", 2, "new000000000", "supersedes"),
                    )
                    .build(),
            ]);
            let batch = parse_batch(&sample_batch_at(3, before, events), "fair", "org").unwrap();
            let graph = CaseGraph::build(&batch, &batch.events[0], &scope, &reach);
            assert!(
                graph.edge_limit_hit(),
                "expected MAX_GRAPH_EDGES to trigger"
            );
            let slice = graph.project_slice(0, 1);
            assert!(slice.items[0].paths_truncated);
        }

        // Part B: Cross the real MAX_REQUEST_WORK (32,768) limit across a multi-candidate page
        // while keeping a single-candidate page (limit=1) untruncated!
        // Build one intermediate note containing 800 lines (799 dead-end lines + 1 line reaching S)
        // and 8 decisions pointing to that whole note. Each candidate scans 800 lines across 7 depths
        // (~5,600 work < MAX_PATH_WORK 8,192), so 1 candidate completes untruncated while all 8 in
        // one page exhaust MAX_REQUEST_WORK (32,768) and truncate the 8th candidate.
        {
            let mut lines = vec![line_val(0, 1, "src000000000", "fact", Some("w0"))];
            let mut rels = Vec::new();
            for i in 1..=800u32 {
                lines.push(line_val(1, i, &format!("mid{i:09}"), "fact", Some("w0")));
                if i < 800 {
                    rels.push(rel_val(
                        1,
                        i,
                        "mentions",
                        1,
                        Some(&format!("mid{i:09}")),
                        true,
                    ));
                } else {
                    rels.push(rel_val(1, i, "mentions", 0, Some("src000000000"), true));
                }
            }
            for c in 1..=8u32 {
                lines.push(line_val(
                    2,
                    c,
                    &format!("dec{c:09}"),
                    "decision",
                    Some("w1"),
                ));
                rels.push(rel_val(2, c, "mentions", 1, None, false));
            }
            let before = ObjectBuilder::new()
                .field("complete", true)
                .field("through", 2)
                .field(
                    "notes",
                    vec![
                        note_val("s.md", "s"),
                        note_val("mid.md", "mid"),
                        note_val("d.md", "d"),
                    ],
                )
                .field("lines", lines)
                .field("relations", rels)
                .field("served", Value::Array(Vec::new()))
                .field("writes", vec![write_val("w0", 1), write_val("w1", 2)])
                .build();
            let events = Value::Array(vec![
                ObjectBuilder::new()
                    .field("event", hash("e-req-budget"))
                    .field(
                        "prior",
                        event_line_val("s.md", "s", 1, "src000000000", "fact"),
                    )
                    .field(
                        "revision",
                        event_line_val("s.md", "s2", 2, "new000000000", "supersedes"),
                    )
                    .build(),
            ]);
            let batch = parse_batch(&sample_batch_at(3, before, events), "fair", "org").unwrap();
            let graph = CaseGraph::build(&batch, &batch.events[0], &scope, &reach);
            assert!(!graph.edge_limit_hit());
            // Single-item page fits inside both MAX_PATH_WORK (8192) and MAX_REQUEST_WORK (32768).
            let one = graph.project_slice(7, 1);
            assert_eq!(one.items[0].paths.len(), 1);
            assert!(!one.items[0].paths_truncated);
            // All 8 items in one page exhaust MAX_REQUEST_WORK (32768): early items succeed,
            // later item(s) hit request budget and report paths_truncated = true.
            let all = graph.project_slice(0, 8);
            assert!(!all.items[0].paths_truncated);
            assert!(
                all.items[7].paths_truncated && all.items[7].path_limit_hit,
                "expected 8th candidate to hit MAX_REQUEST_WORK"
            );
        }
    }

    /// One write id with two places in the order: `through` is still the highest order
    /// and every order lies within it, so nothing else refuses the batch. Read as it
    /// stands, the later entry would move the first decision behind the second.
    #[test]
    fn a_write_listed_twice_is_refused_whatever_its_orders() {
        let (scope, reach) = org_reach();
        let before = |writes: Vec<Value>| {
            ObjectBuilder::new()
                .field("complete", true)
                .field("through", 4)
                .field(
                    "notes",
                    vec![
                        note_val("fact.md", "fact"),
                        note_val("first.md", "first"),
                        note_val("second.md", "second"),
                    ],
                )
                .field(
                    "lines",
                    vec![
                        line_val(0, 5, "f00000000000", "fact", Some("w1")),
                        line_val(1, 5, "a00000000000", "decision", Some("w2")),
                        line_val(2, 5, "b00000000000", "decision", Some("w3")),
                    ],
                )
                .field("relations", Value::Array(Vec::new()))
                .field("served", Value::Array(Vec::new()))
                .field("writes", writes)
                .build()
        };
        let events = Value::Array(vec![
            ObjectBuilder::new()
                .field("event", hash("e-twice"))
                .field(
                    "prior",
                    event_line_val("fact.md", "fact", 5, "f00000000000", "fact"),
                )
                .field(
                    "revision",
                    event_line_val("fact.md", "fact-new", 6, "f99999999999", "supersedes"),
                )
                .build(),
        ]);
        let unique = vec![
            write_val("w1", 1),
            write_val("w2", 2),
            write_val("w3", 3),
            write_val("w4", 4),
        ];
        let batch = parse_batch(
            &sample_batch_at(5, before(unique.clone()), events.clone()),
            "fair",
            "org",
        )
        .unwrap();
        let graph = CaseGraph::build(&batch, &batch.events[0], &scope, &reach);
        let order: Vec<u32> = graph
            .project_slice(0, 10)
            .items
            .iter()
            .map(|item| item.note)
            .collect();
        assert_eq!(order, vec![1, 2], "the control orders by write order");

        // The same batch, but its last entry names `w2` again, at the order 4.
        let mut twice = unique.clone();
        twice[3] = write_val("w2", 4);
        assert!(
            parse_batch(
                &sample_batch_at(5, before(twice), events.clone()),
                "fair",
                "org"
            )
            .is_err()
        );
        // Also when the two entries agree, and when the second has no order.
        for second in [
            write_val("w2", 2),
            ObjectBuilder::new()
                .field("write", "w2")
                .field("order", Value::Null)
                .field("log_time", "2026-06-01T00:00:00Z")
                .build(),
        ] {
            let mut again = unique.clone();
            again.push(second);
            assert!(
                parse_batch(
                    &sample_batch_at(5, before(again), events.clone()),
                    "fair",
                    "org"
                )
                .is_err()
            );
        }
    }
}
