//! Authorized paginated reader for captured revision cases (`GET /api/cases`).
//! Reads only committed pins listed in `.revision-cases/head.json` after verifying
//! current policy, caller grants, vault reach, and pin digests. Never reads current
//! vault files or `next.json`, and never leaks hidden state to unauthorized callers.

mod graph;

use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

use exo_access::{Caller, Reach, format_rfc3339};
use exo_hash::{is_lower_hex, sha256_hex, sha256_hex_prefix};
use exo_json::{Map, ObjectBuilder, Value, parse_bytes};
use exo_mcp::{ToolError, ToolResult, error::ANSWER_MAX_BYTES};
use exo_write::{Clock, UtcClock};

use crate::Ctx;
use crate::capture::{
    FORMAT, GAP, HEAD, MAX_BYTES, MAX_PINS, Policy, STORE, lifetime, pin_name, read_policy,
    read_private,
};
use crate::cursor::{base64url_decode, base64url_encode};
use crate::err::{Result, cursor_expired, internal, invalid, not_found};
use crate::support::json_len;

use self::graph::{
    Batch, BatchEvent, CandidateItem, PathHop, Target, event_line_json, line_rev_json,
    note_rev_json, parse_batch, project_case, valid_interval_json,
};

const DEFAULT_LIMIT: usize = 50;
const MAX_LIMIT: usize = 200;
const CURSOR_VERSION: u64 = 1;
const ABSENT_MESSAGE: &str = "no revision case found";

fn case_expired(message: &str) -> ToolError {
    ToolError::new("case_expired", message)
}

fn case_unavailable(reason: &str) -> ToolError {
    ToolError::new(
        "case_unavailable",
        &format!("revision case state is unavailable: {reason}"),
    )
}

fn absent() -> ToolError {
    not_found(ABSENT_MESSAGE)
}

struct PinMeta {
    id: String,
    expires: i64,
}

enum LoadedPin {
    Active { meta: PinMeta, batch: Box<Batch> },
    Expired { events: Vec<String> },
    Damaged,
}

struct StoreState {
    pins: Vec<LoadedPin>,
    gap: Option<String>,
}

fn open_store_dir(root_dir: &Path) -> std::result::Result<PathBuf, &'static str> {
    let dir = root_dir.join(STORE);
    let meta = match fs::symlink_metadata(&dir) {
        Ok(m) => m,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            return Err("case store is not initialized");
        }
        Err(_) => return Err("private storage unavailable"),
    };
    if !meta.is_dir() || (meta.permissions().mode() & 0o077 != 0) {
        return Err("private storage unavailable");
    }
    match read_private(&dir.join("format"), 16) {
        Ok(Some(bytes)) if bytes.as_slice() == FORMAT.as_bytes() => Ok(dir),
        _ => Err("missing or damaged boundary"),
    }
}

fn read_gap(dir: &Path) -> Option<String> {
    let Ok(Some(bytes)) = read_private(&dir.join(GAP), 256) else {
        return None;
    };
    let text = String::from_utf8(bytes).ok()?;
    let trimmed = text.trim();
    if trimmed.is_empty() || !trimmed.starts_with("revision case gap:") {
        return None;
    }
    Some(trimmed.to_string())
}

fn load_store(
    root_dir: &Path,
    project: &str,
    policy: &Policy,
    now: i64,
) -> std::result::Result<StoreState, &'static str> {
    let dir = open_store_dir(root_dir)?;
    let gap = read_gap(&dir);
    let head_bytes = match read_private(&dir.join(HEAD), 65536) {
        Ok(Some(bytes)) => bytes,
        Ok(None) => return Err("missing or damaged boundary"),
        Err(_) => return Err("private storage unavailable"),
    };
    let head = parse_bytes(&head_bytes).map_err(|_| "missing or damaged boundary")?;
    let scope_text = policy.scope.to_string();
    if head["version"].as_u64() != Some(1)
        || head["project"].as_str() != Some(project)
        || head["scope"].as_str() != Some(scope_text.as_str())
        || head["order"].as_u64().is_none()
    {
        return Err("missing or damaged boundary");
    }
    let raw_pins = head["pins"]
        .as_array()
        .ok_or("missing or damaged boundary")?;
    if raw_pins.len() > MAX_PINS {
        return Err("missing or damaged boundary");
    }

    let mut pins = Vec::with_capacity(raw_pins.len());
    for pin in raw_pins {
        let Some(id) = pin["id"].as_str().filter(|s| pin_name(s)) else {
            pins.push(LoadedPin::Damaged);
            continue;
        };
        let Ok((_, expires, size)) = lifetime(pin, Some(policy.seconds)) else {
            pins.push(LoadedPin::Damaged);
            continue;
        };
        if size > MAX_BYTES {
            pins.push(LoadedPin::Damaged);
            continue;
        }
        let meta = PinMeta {
            id: id.to_string(),
            expires,
        };
        let bytes = match read_private(&dir.join(id), MAX_BYTES) {
            Ok(Some(b)) if (b.len() as u64) == size && sha256_hex(&b) == id => b,
            _ => {
                if now >= expires {
                    pins.push(LoadedPin::Expired { events: Vec::new() });
                } else {
                    pins.push(LoadedPin::Damaged);
                }
                continue;
            }
        };
        if now >= expires {
            let events = match parse_batch(&bytes, project, &scope_text) {
                Ok(batch) => batch.events.into_iter().map(|e| e.event).collect(),
                Err(()) => Vec::new(),
            };
            pins.push(LoadedPin::Expired { events });
            continue;
        }
        match parse_batch(&bytes, project, &scope_text) {
            Ok(batch) => pins.push(LoadedPin::Active {
                meta,
                batch: Box::new(batch),
            }),
            Err(()) => pins.push(LoadedPin::Damaged),
        }
    }
    Ok(StoreState { pins, gap })
}

struct CaseCursor {
    binding: String,
    state: String,
    offset: usize,
    expires: Option<i64>,
}

fn cursor_binding(route: &str, project: &str, scope: &str, event: &str, caller: &Caller) -> String {
    let mut buf = Vec::new();
    buf.extend_from_slice(b"exograph-case-cursor/1\0binding\0");
    buf.extend_from_slice(route.as_bytes());
    buf.push(0);
    buf.extend_from_slice(project.as_bytes());
    buf.push(0);
    buf.extend_from_slice(scope.as_bytes());
    buf.push(0);
    buf.extend_from_slice(event.as_bytes());
    buf.push(0);
    buf.extend_from_slice(caller.chain.to_string().as_bytes());
    sha256_hex_prefix(&buf, 32)
}

fn perms_digest(policy: &Policy, reach: &Reach) -> String {
    let mut buf = Vec::new();
    buf.extend_from_slice(b"exograph-case-perms/1\0");
    buf.extend_from_slice(policy.scope.to_string().as_bytes());
    buf.push(0);
    for v in reach.read() {
        buf.extend_from_slice(v.to_string().as_bytes());
        buf.push(b'\n');
    }
    buf.push(0);
    for v in reach.write() {
        buf.extend_from_slice(v.to_string().as_bytes());
        buf.push(b'\n');
    }
    sha256_hex_prefix(&buf, 32)
}

fn cursor_state(snapshot_digest: &str, perms: &str) -> String {
    let mut buf = Vec::new();
    buf.extend_from_slice(b"exograph-case-cursor/1\0state\0");
    buf.extend_from_slice(snapshot_digest.as_bytes());
    buf.push(0);
    buf.extend_from_slice(perms.as_bytes());
    sha256_hex_prefix(&buf, 32)
}

fn encode_cursor(binding: &str, state: &str, offset: usize, expires: Option<i64>) -> String {
    let mut builder = ObjectBuilder::new()
        .field("v", CURSOR_VERSION)
        .field("b", binding)
        .field("s", state)
        .field("o", offset as u64);
    if let Some(exp) = expires {
        builder = builder.field("e", exp);
    }
    let text = exo_json::to_string(&builder.build());
    base64url_encode(text.as_bytes())
}

fn decode_cursor(raw: &str) -> Result<CaseCursor> {
    let invalid_cursor = || invalid("cursor", "is not a valid cursor");
    let bytes = base64url_decode(raw).ok_or_else(invalid_cursor)?;
    let value = parse_bytes(&bytes).map_err(|_| invalid_cursor())?;
    let map = value.as_object().ok_or_else(invalid_cursor)?;
    let has_exp = map.get("e").is_some();
    if map.len() != (if has_exp { 5 } else { 4 }) {
        return Err(invalid_cursor());
    }
    if map.get("v").and_then(Value::as_u64) != Some(CURSOR_VERSION) {
        return Err(invalid_cursor());
    }
    let binding = map
        .get("b")
        .and_then(Value::as_str)
        .filter(|s| s.len() == 32 && is_lower_hex(s))
        .ok_or_else(invalid_cursor)?;
    let state = map
        .get("s")
        .and_then(Value::as_str)
        .filter(|s| s.len() == 32 && is_lower_hex(s))
        .ok_or_else(invalid_cursor)?;
    let offset_u64 = map
        .get("o")
        .and_then(Value::as_u64)
        .ok_or_else(invalid_cursor)?;
    let offset = usize::try_from(offset_u64).map_err(|_| invalid_cursor())?;
    if offset == 0 {
        return Err(invalid_cursor());
    }
    let expires = match map.get("e") {
        None => None,
        Some(v) => Some(v.as_i64().ok_or_else(invalid_cursor)?),
    };
    Ok(CaseCursor {
        binding: binding.to_string(),
        state: state.to_string(),
        offset,
        expires,
    })
}

fn parse_limit(args: &Map) -> Result<usize> {
    match args.get("limit").and_then(Value::as_str) {
        None => Ok(DEFAULT_LIMIT),
        Some(text) => match text.parse::<usize>() {
            Ok(n) if (1..=MAX_LIMIT).contains(&n) => Ok(n),
            _ => Err(invalid("limit", "is a whole number from 1 to 200")),
        },
    }
}

/// Entry point for `GET /api/cases` (list or read a single case by `event`).
pub fn answer(ctx: &mut Ctx<'_>, args: &Map) -> ToolResult {
    answer_at(ctx, args, UtcClock.now_unix())
}

pub(crate) fn answer_at(ctx: &mut Ctx<'_>, args: &Map, now: i64) -> ToolResult {
    // Authorization FIRST, before validating query arguments or touching `.revision-cases/`.
    // Unauthorized callers always receive the same generic `not_found`.
    let Some(caller) = ctx.caller else {
        return Err(absent());
    };
    let project = ctx.config.principal.as_str();
    let policy = match read_policy(ctx.root_dir, project) {
        Ok(Some(policy)) => policy,
        Ok(None) | Err(_) => return Err(absent()),
    };
    let reach = ctx.reach();
    if !policy.allows_read(&caller.chain) || !reach.can_read(&policy.scope) {
        return Err(absent());
    }

    let limit = parse_limit(args)?;
    let event = args.get("event").and_then(Value::as_str);
    let cursor = match args.get("cursor").and_then(Value::as_str) {
        Some(raw) => Some(decode_cursor(raw)?),
        None => None,
    };

    let store = match load_store(ctx.root_dir, project, &policy, now) {
        Ok(store) => store,
        Err(reason) => return Err(case_unavailable(reason)),
    };

    let perms = perms_digest(&policy, &reach);
    match event {
        Some(event_id) => read_case(
            project, &policy, &reach, caller, &perms, &store, event_id, cursor, limit, now,
        ),
        None => list_cases(project, &policy, caller, &perms, &store, cursor, limit),
    }
}

struct ListedCase<'a> {
    pin_id: &'a str,
    expires: i64,
    batch: &'a Batch,
    event: &'a BatchEvent,
}

fn list_cases(
    project: &str,
    policy: &Policy,
    caller: &Caller,
    perms: &str,
    store: &StoreState,
    cursor: Option<CaseCursor>,
    limit: usize,
) -> ToolResult {
    let scope_text = policy.scope.to_string();
    let mut items: Vec<ListedCase<'_>> = Vec::new();
    let mut damaged_pins = 0usize;
    let mut active_pins = 0usize;
    for pin in &store.pins {
        match pin {
            LoadedPin::Active { meta, batch } => {
                active_pins += 1;
                for event in &batch.events {
                    items.push(ListedCase {
                        pin_id: meta.id.as_str(),
                        expires: meta.expires,
                        batch,
                        event,
                    });
                }
            }
            LoadedPin::Expired { .. } => {}
            LoadedPin::Damaged => {
                damaged_pins += 1;
            }
        }
    }
    if damaged_pins > 0 && active_pins == 0 {
        return Err(case_unavailable("missing or damaged boundary"));
    }

    items.sort_by(|a, b| {
        a.batch
            .commit
            .cmp(&b.batch.commit)
            .then_with(|| a.event.event.cmp(&b.event.event))
    });

    let mut snap_buf = Vec::new();
    snap_buf.extend_from_slice(b"list\0");
    if let Some(gap) = &store.gap {
        snap_buf.extend_from_slice(gap.as_bytes());
    }
    snap_buf.push(0);
    snap_buf.extend_from_slice(damaged_pins.to_string().as_bytes());
    snap_buf.push(0);
    for item in &items {
        snap_buf.extend_from_slice(item.pin_id.as_bytes());
        snap_buf.push(0);
        snap_buf.extend_from_slice(item.event.event.as_bytes());
        snap_buf.push(b'\n');
    }
    let snapshot_digest = sha256_hex_prefix(&snap_buf, 32);
    let binding = cursor_binding("cases-list", project, &scope_text, "", caller);
    let state = cursor_state(&snapshot_digest, perms);

    let start = match cursor {
        None => 0,
        Some(c) => {
            if c.binding != binding || c.expires.is_some() {
                return Err(invalid("cursor", "does not match this request or caller"));
            }
            if c.state != state {
                return Err(cursor_expired(
                    "the case list or caller permissions changed since this cursor was issued; start again without cursor",
                ));
            }
            if c.offset >= items.len() {
                return Err(invalid("cursor", "is not a valid cursor"));
            }
            c.offset
        }
    };

    let mut reasons: Vec<&'static str> = Vec::new();
    if store.gap.is_some() {
        reasons.push("store_gap");
    }
    if damaged_pins > 0 {
        reasons.push("missing_or_damaged_boundary");
    }
    let complete = reasons.is_empty();

    let rest = &items[start..];
    let mut take = limit.min(rest.len());
    loop {
        let end = start.saturating_add(take);
        let mut list = Vec::with_capacity(take);
        for entry in rest.iter().take(take) {
            let correction = ObjectBuilder::new()
                .field(
                    "revision",
                    event_line_json(project, &scope_text, &entry.event.revision),
                )
                .field("observed", entry.event.revision.observed.as_deref())
                .field(
                    "valid",
                    valid_interval_json(
                        entry.event.revision.from.as_deref(),
                        entry.event.revision.to.as_deref(),
                    ),
                )
                .build();
            list.push(
                ObjectBuilder::new()
                    .field("event", &entry.event.event)
                    .field("commit", entry.batch.commit)
                    .field("through", entry.batch.before.through)
                    .field("recorded_at", &entry.batch.recorded_at)
                    .field("expires_at", format_rfc3339(entry.expires))
                    .field("complete", entry.batch.before.complete)
                    .field(
                        "prior",
                        event_line_json(project, &scope_text, &entry.event.prior),
                    )
                    .field("correction", correction)
                    .build(),
            );
        }
        let more = end < items.len();
        let mut out = ObjectBuilder::new()
            .field("version", 1u64)
            .field("status", if complete { "complete" } else { "incomplete" })
            .field("complete", complete)
            .field("project", project)
            .field("scope", &scope_text)
            .field("reader", caller.chain.to_string())
            .field("cases", list)
            .field("more", more);
        if !reasons.is_empty() {
            out = out.field(
                "incomplete_reasons",
                Value::Array(reasons.iter().map(|r| Value::from(*r)).collect()),
            );
        }
        if let Some(gap) = &store.gap {
            out = out.field("gap", gap.as_str());
        }
        if more {
            out = out.field("cursor", encode_cursor(&binding, &state, end, None));
        }
        let mut answer = out.build();
        answer.sort_all_keys();
        if json_len(&answer) <= ANSWER_MAX_BYTES {
            return Ok(answer);
        }
        if take > 1 {
            take /= 2;
            continue;
        }
        return Err(internal(
            "the revision case list exceeds the response size limit",
        ));
    }
}

fn read_case(
    project: &str,
    policy: &Policy,
    reach: &Reach,
    caller: &Caller,
    perms: &str,
    store: &StoreState,
    event_id: &str,
    cursor: Option<CaseCursor>,
    limit: usize,
    now: i64,
) -> ToolResult {
    let scope_text = policy.scope.to_string();
    let binding = cursor_binding("cases-read", project, &scope_text, event_id, caller);

    // Reject a cursor belonging to another caller or event before inspecting pins.
    if let Some(c) = &cursor {
        if c.binding != binding || c.expires.is_none() {
            return Err(invalid("cursor", "does not match this request or caller"));
        }
    }

    if !(event_id.len() == 64 && is_lower_hex(event_id)) {
        return Err(absent());
    }

    let mut found: Option<(&PinMeta, &Batch, &BatchEvent)> = None;
    let mut expired_match = false;
    let mut any_damaged = false;

    for pin in &store.pins {
        match pin {
            LoadedPin::Active { meta, batch } => {
                for ev in &batch.events {
                    if ev.event == event_id {
                        found = Some((meta, batch, ev));
                        break;
                    }
                }
            }
            LoadedPin::Expired { events } => {
                if events.iter().any(|e| e == event_id) {
                    expired_match = true;
                }
            }
            LoadedPin::Damaged => {
                any_damaged = true;
            }
        }
        if found.is_some() {
            break;
        }
    }

    let (meta, batch, event) = match found {
        Some(hit) => hit,
        None => {
            if expired_match {
                return Err(case_expired(
                    "this revision case has expired and is no longer available",
                ));
            }
            if let Some(c) = &cursor {
                if let Some(exp) = c.expires {
                    if now >= exp {
                        return Err(case_expired(
                            "this revision case has expired and is no longer available",
                        ));
                    }
                }
                return Err(case_unavailable(
                    "the revision case snapshot is no longer available",
                ));
            }
            if any_damaged {
                return Err(case_unavailable("missing or damaged boundary"));
            }
            return Err(absent());
        }
    };

    let projected = project_case(batch, event, &policy.scope, reach);
    let mut snap_buf = Vec::new();
    snap_buf.extend_from_slice(b"case\0");
    snap_buf.extend_from_slice(meta.id.as_bytes());
    snap_buf.push(0);
    snap_buf.extend_from_slice(batch.commit.to_string().as_bytes());
    snap_buf.push(0);
    snap_buf.extend_from_slice(batch.before.through.to_string().as_bytes());
    snap_buf.push(0);
    snap_buf.push(if batch.before.complete { 1 } else { 0 });
    snap_buf.push(0);
    snap_buf.extend_from_slice(meta.expires.to_string().as_bytes());
    let snapshot_digest = sha256_hex_prefix(&snap_buf, 32);
    let state = cursor_state(&snapshot_digest, perms);

    let start = match cursor {
        None => 0,
        Some(c) => {
            if c.state != state || c.expires != Some(meta.expires) {
                return Err(cursor_expired(
                    "the case snapshot or caller permissions changed since this cursor was issued; start again without cursor",
                ));
            }
            if c.offset >= projected.candidates.len() {
                return Err(invalid("cursor", "is not a valid cursor"));
            }
            c.offset
        }
    };

    let mut base_reasons: Vec<&'static str> = Vec::new();
    if !batch.before.complete {
        base_reasons.push("incomplete_capture");
    }
    if projected.any_paths_truncated {
        base_reasons.push("path_limit");
    }

    let rest = &projected.candidates[start..];
    let mut take = limit.min(rest.len());
    loop {
        let end = start.saturating_add(take);
        let mut items = Vec::with_capacity(take);
        for cand in rest.iter().take(take) {
            items.push(candidate_json(
                project,
                &scope_text,
                batch,
                cand,
                cand.paths.len(),
                cand.paths_truncated,
            ));
        }
        let more = end < projected.candidates.len();
        let answer = build_case_page(
            project,
            &scope_text,
            caller,
            meta,
            batch,
            event,
            items,
            more,
            if more {
                Some(encode_cursor(&binding, &state, end, Some(meta.expires)))
            } else {
                None
            },
            &base_reasons,
            false,
        );
        if json_len(&answer) <= ANSWER_MAX_BYTES {
            return Ok(answer);
        }
        if take > 1 {
            take /= 2;
            continue;
        }
        // Single item still exceeds 256 KiB: trim paths on this item and mark cut/incomplete.
        if let Some(cand) = rest.first() {
            let mut keep_paths = cand.paths.len();
            while keep_paths > 0 {
                keep_paths /= 2;
                let item = candidate_json(project, &scope_text, batch, cand, keep_paths, true);
                let mut reasons = base_reasons.clone();
                if !reasons.contains(&"response_cut") {
                    reasons.push("response_cut");
                }
                let answer = build_case_page(
                    project,
                    &scope_text,
                    caller,
                    meta,
                    batch,
                    event,
                    vec![item],
                    more,
                    if more {
                        Some(encode_cursor(&binding, &state, end, Some(meta.expires)))
                    } else {
                        None
                    },
                    &reasons,
                    true,
                );
                if json_len(&answer) <= ANSWER_MAX_BYTES {
                    return Ok(answer);
                }
            }
        }
        return Err(internal(
            "the revision case page exceeds the response size limit",
        ));
    }
}

fn build_case_page(
    project: &str,
    scope: &str,
    caller: &Caller,
    meta: &PinMeta,
    batch: &Batch,
    event: &BatchEvent,
    items: Vec<Value>,
    more: bool,
    next_cursor: Option<String>,
    reasons: &[&'static str],
    cut: bool,
) -> Value {
    let complete = reasons.is_empty() && !cut;
    let case_meta = ObjectBuilder::new()
        .field("project", project)
        .field("scope", scope)
        .field("event", &event.event)
        .field("reader", caller.chain.to_string())
        .field("expires_at", format_rfc3339(meta.expires))
        .build();
    let before = ObjectBuilder::new()
        .field("through", batch.before.through)
        .field("prior", event_line_json(project, scope, &event.prior))
        .field("complete", complete)
        .build();
    let correction = ObjectBuilder::new()
        .field("commit", batch.commit)
        .field("revision", event_line_json(project, scope, &event.revision))
        .field("recorded_at", &batch.recorded_at)
        .field("observed", event.revision.observed.as_deref())
        .field(
            "valid",
            valid_interval_json(event.revision.from.as_deref(), event.revision.to.as_deref()),
        )
        .build();
    let mut out = ObjectBuilder::new()
        .field("version", 1u64)
        .field("status", if complete { "complete" } else { "incomplete" })
        .field("case", case_meta)
        .field("before", before)
        .field("correction", correction)
        .field("items", items)
        .field("more", more);
    if cut {
        out = out.field("cut", true);
    }
    if !reasons.is_empty() {
        out = out.field(
            "incomplete_reasons",
            Value::Array(reasons.iter().map(|r| Value::from(*r)).collect()),
        );
    }
    if let Some(cursor) = next_cursor {
        out = out.field("cursor", cursor);
    }
    let mut value = out.build();
    value.sort_all_keys();
    value
}

fn candidate_json(
    project: &str,
    scope: &str,
    batch: &Batch,
    cand: &CandidateItem,
    max_paths: usize,
    paths_truncated: bool,
) -> Value {
    let note = &batch.before.notes[cand.note as usize];
    let candidate = ObjectBuilder::new()
        .field(
            "revision",
            line_rev_json(
                project,
                scope,
                &note.path,
                &note.checksum,
                cand.line,
                Some(&cand.line_id),
            ),
        )
        .field("reason", cand.reason)
        .field("observed", cand.observed.as_deref())
        .field(
            "valid",
            valid_interval_json(cand.from.as_deref(), cand.to.as_deref()),
        )
        .build();
    let mut paths = Vec::with_capacity(max_paths.min(cand.paths.len()));
    for path in cand.paths.iter().take(max_paths) {
        let mut hops = Vec::with_capacity(path.len());
        for hop in path {
            hops.push(hop_json(project, scope, batch, hop));
        }
        paths.push(Value::Array(hops));
    }
    ObjectBuilder::new()
        .field("candidate", candidate)
        .field("paths", paths)
        .field("paths_truncated", paths_truncated)
        .build()
}

fn hop_json(project: &str, scope: &str, batch: &Batch, hop: &PathHop) -> Value {
    let from_note = &batch.before.notes[hop.from_note as usize];
    let from = line_rev_json(
        project,
        scope,
        &from_note.path,
        &from_note.checksum,
        hop.from_line,
        hop.from_line_id.as_deref(),
    );
    let to = match hop.target {
        Target::Note(n) => note_rev_json(project, scope, &batch.before.notes[n as usize]),
        Target::Line(n, l) => {
            let note = &batch.before.notes[n as usize];
            line_rev_json(
                project,
                scope,
                &note.path,
                &note.checksum,
                l,
                hop.to_line_id.as_deref(),
            )
        }
    };
    ObjectBuilder::new()
        .field("from", from)
        .field("kind", &hop.kind)
        .field("to", to)
        .build()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::graph::test_ctx;
    use crate::testkit;
    use exo_json::to_vec;
    use std::os::unix::fs::PermissionsExt;

    fn hash(seed: &str) -> String {
        sha256_hex(seed.as_bytes())
    }

    fn write_private_file(path: &Path, bytes: &[u8]) {
        fs::write(path, bytes).unwrap();
        fs::set_permissions(path, fs::Permissions::from_mode(0o600)).unwrap();
    }

    fn setup_store(
        root: &Path,
        project: &str,
        scope: &str,
        readers: &[&str],
        expires: i64,
    ) -> String {
        let policy = ObjectBuilder::new()
            .field("project", project)
            .field("scope", scope)
            .field("retention_seconds", 3600)
            .field(
                "readers",
                Value::Array(readers.iter().map(|r| Value::from(*r)).collect()),
            )
            .build();
        fs::write(root.join("revision-cases.json"), to_vec(&policy)).unwrap();

        let store = root.join(STORE);
        fs::create_dir_all(&store).unwrap();
        fs::set_permissions(&store, fs::Permissions::from_mode(0o700)).unwrap();
        write_private_file(&store.join("format"), FORMAT.as_bytes());

        let event_id = hash("event-1");
        let cap_hash = format!("sha256:{}", hash("cap-1"));
        let cap2_hash = format!("sha256:{}", hash("cap-2"));
        let seat_hash = format!("sha256:{}", hash("seat-1"));
        let ctrl_hash = format!("sha256:{}", hash("ctrl-1"));

        let batch = ObjectBuilder::new()
            .field("version", 1)
            .field("project", project)
            .field("scope", scope)
            .field("write", "w4")
            .field("commit", 4)
            .field("recorded_at", "2026-06-04T09:00:00Z")
            .field(
                "before",
                ObjectBuilder::new()
                    .field("complete", true)
                    .field("through", 3)
                    .field(
                        "notes",
                        vec![
                            ObjectBuilder::new()
                                .field("path", "capacity.md")
                                .field("checksum", &cap_hash)
                                .build(),
                            ObjectBuilder::new()
                                .field("path", "seating.md")
                                .field("checksum", &seat_hash)
                                .build(),
                            ObjectBuilder::new()
                                .field("path", "music.md")
                                .field("checksum", &ctrl_hash)
                                .build(),
                        ],
                    )
                    .field(
                        "lines",
                        vec![
                            ObjectBuilder::new()
                                .field("note", 0)
                                .field("line", 5)
                                .field("line_id", "aaaaaaaaaaaa")
                                .field("category", "fact")
                                .field("observed", "2026-06-01")
                                .field("from", "2026-06-01")
                                .field("to", Value::Null)
                                .field("write", "w1")
                                .build(),
                            ObjectBuilder::new()
                                .field("note", 1)
                                .field("line", 5)
                                .field("line_id", "bbbbbbbbbbbb")
                                .field("category", "decision")
                                .field("observed", "2026-06-01")
                                .field("from", "2026-06-01")
                                .field("to", Value::Null)
                                .field("write", "w2")
                                .build(),
                            ObjectBuilder::new()
                                .field("note", 2)
                                .field("line", 5)
                                .field("line_id", "cccccccccccc")
                                .field("category", "decision")
                                .field("observed", "2026-06-01")
                                .field("from", "2026-06-01")
                                .field("to", Value::Null)
                                .field("write", "w3")
                                .build(),
                        ],
                    )
                    .field(
                        "relations",
                        vec![
                            ObjectBuilder::new()
                                .field("note", 1)
                                .field("line", 5)
                                .field("ord", 0)
                                .field("kind", "mentions")
                                .field("to_note", 0)
                                .field("to_line_id", Value::Null)
                                .field("line_found", false)
                                .build(),
                        ],
                    )
                    .field("served", Value::Array(Vec::new()))
                    .field(
                        "writes",
                        vec![
                            ObjectBuilder::new()
                                .field("write", "w1")
                                .field("order", 1)
                                .field("log_time", "2026-06-01T00:00:00Z")
                                .build(),
                            ObjectBuilder::new()
                                .field("write", "w2")
                                .field("order", 2)
                                .field("log_time", "2026-06-01T00:00:01Z")
                                .build(),
                            ObjectBuilder::new()
                                .field("write", "w3")
                                .field("order", 3)
                                .field("log_time", "2026-06-01T00:00:02Z")
                                .build(),
                        ],
                    )
                    .build(),
            )
            .field(
                "events",
                vec![
                    ObjectBuilder::new()
                        .field("event", &event_id)
                        .field(
                            "prior",
                            ObjectBuilder::new()
                                .field("path", "capacity.md")
                                .field("checksum", &cap_hash)
                                .field("line", 5)
                                .field("line_id", "aaaaaaaaaaaa")
                                .field("category", "fact")
                                .field("observed", "2026-06-01")
                                .field("from", "2026-06-01")
                                .field("to", Value::Null)
                                .build(),
                        )
                        .field(
                            "revision",
                            ObjectBuilder::new()
                                .field("path", "capacity.md")
                                .field("checksum", &cap2_hash)
                                .field("line", 6)
                                .field("line_id", "dddddddddddd")
                                .field("category", "supersedes")
                                .field("observed", "2026-06-03")
                                .field("from", "2026-06-02")
                                .field("to", Value::Null)
                                .build(),
                        )
                        .build(),
                ],
            )
            .build();

        let batch_bytes = to_vec(&batch);
        let pin_id = sha256_hex(&batch_bytes);
        write_private_file(&store.join(&pin_id), &batch_bytes);

        let head = ObjectBuilder::new()
            .field("version", 1)
            .field("project", project)
            .field("scope", scope)
            .field("head", hash("vault-head"))
            .field("order", 4)
            .field(
                "pins",
                vec![
                    ObjectBuilder::new()
                        .field("id", &pin_id)
                        .field("at", 1_000_000i64)
                        .field("expires", expires)
                        .field("bytes", batch_bytes.len() as u64)
                        .build(),
                ],
            )
            .build();
        write_private_file(&store.join(HEAD), &to_vec(&head));
        event_id
    }

    #[test]
    fn unauthorized_denied_expired_unavailable_and_cursor_replay_checks() {
        let root = testkit::root("cases-reader");
        let config = exo_config::Config::load(&root.dir).unwrap();
        let alex = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let blake = exo_access::caller_from_flags(&config.org, "person:blake", None).unwrap();
        let event_id = setup_store(
            &root.dir,
            &config.principal,
            "org",
            &["person:alex"],
            1_003_600,
        );

        let mut tools = crate::Tools::new();
        // Unauthorized blake sees generic not_found on list, read, and bogus event.
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &blake);
            for args in [
                Map::new(),
                ObjectBuilder::new().field("event", &event_id).into_map(),
                ObjectBuilder::new().field("event", "bad").into_map(),
            ] {
                let err = answer_at(&mut ctx, &args, 1_000_100).unwrap_err();
                assert_eq!(err.code, "not_found");
                assert_eq!(err.message, ABSENT_MESSAGE);
            }
        }

        // Authorized alex paginates with limit=1.
        let cursor = {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let listed = answer_at(&mut ctx, &Map::new(), 1_000_100).unwrap();
            assert_eq!(listed["status"].as_str(), Some("complete"));
            assert_eq!(listed["cases"].as_array().unwrap().len(), 1);

            let args = ObjectBuilder::new()
                .field("event", &event_id)
                .field("limit", "1")
                .into_map();
            let p1 = answer_at(&mut ctx, &args, 1_000_100).unwrap();
            assert_eq!(p1["status"].as_str(), Some("complete"));
            assert_eq!(p1["more"].as_bool(), Some(true));
            let c1 = p1["cursor"].as_str().unwrap().to_string();
            // Cursor contains no note paths, event ids, or caller names.
            let decoded = String::from_utf8(base64url_decode(&c1).unwrap()).unwrap();
            assert!(
                !decoded.contains("seating")
                    && !decoded.contains("alex")
                    && !decoded.contains(&event_id)
            );

            let p2_args = ObjectBuilder::new()
                .field("event", &event_id)
                .field("limit", "1")
                .field("cursor", &c1)
                .into_map();
            let p2 = answer_at(&mut ctx, &p2_args, 1_000_100).unwrap();
            assert_eq!(p2["more"].as_bool(), Some(false));
            assert!(p2.get("cursor").is_none());
            assert_eq!(
                p2["items"][0]["candidate"]["revision"]["note"].as_str(),
                Some("music.md")
            );
            assert!(p2["items"][0]["paths"].as_array().unwrap().is_empty());
            c1
        };

        // Grant blake read access too, then try replaying alex's cursor as blake -> rejected.
        let policy = ObjectBuilder::new()
            .field("project", &config.principal)
            .field("scope", "org")
            .field("retention_seconds", 3600)
            .field("readers", vec!["person:alex", "person:blake"])
            .build();
        fs::write(root.dir.join("revision-cases.json"), to_vec(&policy)).unwrap();
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &blake);
            let replay = ObjectBuilder::new()
                .field("event", &event_id)
                .field("cursor", &cursor)
                .into_map();
            let err = answer_at(&mut ctx, &replay, 1_000_100).unwrap_err();
            assert_eq!(err.code, "invalid_argument");
            assert_eq!(err.field(), Some("cursor"));
        }

        // At expiry (even before physical cleanup), alex receives explicit case_expired.
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let args = ObjectBuilder::new().field("event", &event_id).into_map();
            let err = answer_at(&mut ctx, &args, 1_003_600).unwrap_err();
            assert_eq!(err.code, "case_expired");
        }

        // Corrupt head.json -> explicit case_unavailable (never falls back to current files).
        write_private_file(&root.dir.join(STORE).join(HEAD), b"not json");
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let args = ObjectBuilder::new().field("event", &event_id).into_map();
            let err = answer_at(&mut ctx, &args, 1_000_100).unwrap_err();
            assert_eq!(err.code, "case_unavailable");
        }
    }

    #[test]
    fn reports_incomplete_gap_partial_damage_and_permission_change_cursor_expiry() {
        let root = testkit::root("cases-states");
        let config = exo_config::Config::load(&root.dir).unwrap();
        let alex = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let event_id = setup_store(
            &root.dir,
            &config.principal,
            "org",
            &["person:alex"],
            1_003_600,
        );
        let mut tools = crate::Tools::new();

        // Store gap makes list incomplete while leaving the healthy case complete.
        let store = root.dir.join(STORE);
        write_private_file(
            &store.join(GAP),
            b"revision case gap: unresolved supersession",
        );
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let listed = answer_at(&mut ctx, &Map::new(), 1_000_100).unwrap();
            assert_eq!(listed["status"].as_str(), Some("incomplete"));
            assert_eq!(listed["complete"].as_bool(), Some(false));
            assert_eq!(
                listed["gap"].as_str(),
                Some("revision case gap: unresolved supersession")
            );
            let read = answer_at(
                &mut ctx,
                &ObjectBuilder::new().field("event", &event_id).into_map(),
                1_000_100,
            )
            .unwrap();
            assert_eq!(read["status"].as_str(), Some("complete"));
        }

        // Add a missing pin alongside the healthy pin: list stays partial/incomplete,
        // healthy event stays readable, unknown event reports case_unavailable.
        let head_bytes = fs::read(store.join(HEAD)).unwrap();
        let mut head = parse_bytes(&head_bytes).unwrap();
        head.get_mut("pins").unwrap().as_array_mut().unwrap().push(
            ObjectBuilder::new()
                .field("id", hash("missing-pin"))
                .field("at", 1_000_000i64)
                .field("expires", 1_003_600i64)
                .field("bytes", 10u64)
                .build(),
        );
        write_private_file(&store.join(HEAD), &to_vec(&head));
        let cursor = {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let listed = answer_at(&mut ctx, &Map::new(), 1_000_100).unwrap();
            assert_eq!(listed["status"].as_str(), Some("incomplete"));
            assert_eq!(listed["cases"].as_array().unwrap().len(), 1);
            let other_err = answer_at(
                &mut ctx,
                &ObjectBuilder::new()
                    .field("event", hash("event-in-missing-pin"))
                    .into_map(),
                1_000_100,
            )
            .unwrap_err();
            assert_eq!(other_err.code, "case_unavailable");
            let p1 = answer_at(
                &mut ctx,
                &ObjectBuilder::new()
                    .field("event", &event_id)
                    .field("limit", "1")
                    .into_map(),
                1_000_100,
            )
            .unwrap();
            p1["cursor"].as_str().unwrap().to_string()
        };

        // Changing caller's reach (adding alex to a new team) invalidates cursor.
        let mut expanded = config.clone();
        let mut builder = exo_access::OrgBuilder::new();
        builder.person("alex", &["ops"]).unwrap();
        builder.person("blake", &[]).unwrap();
        expanded.org = builder.finish().unwrap();
        {
            let mut ctx = test_ctx(&mut tools, &root, &expanded, &alex);
            let err = answer_at(
                &mut ctx,
                &ObjectBuilder::new()
                    .field("event", &event_id)
                    .field("cursor", &cursor)
                    .into_map(),
                1_000_100,
            )
            .unwrap_err();
            assert_eq!(err.code, "cursor_expired");
        }

        // Uninitialized store reports case_unavailable for authorized caller.
        fs::remove_dir_all(&store).unwrap();
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let err = answer_at(&mut ctx, &Map::new(), 1_000_100).unwrap_err();
            assert_eq!(err.code, "case_unavailable");
        }
    }
}
