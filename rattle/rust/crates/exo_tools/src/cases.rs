//! Authorized paginated reader for captured revision cases (`GET /api/cases`).
//! Serves only committed pins listed in `.revision-cases/head.json` after verifying
//! current policy, caller grants, vault reach, and pin digests. Prospective pins in
//! `next.json` are never served as committed data (shortened-retention clamping may
//! update stored expiry metadata in `head.json` and `next.json` under the write lock).
//! Never reads current vault files and never leaks hidden state to unauthorized callers.

mod graph;

use std::collections::BTreeSet;
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::time::Duration;

use exo_access::{Caller, Reach, format_rfc3339};
use exo_hash::{is_lower_hex, sha256_hex, sha256_hex_prefix};
use exo_json::{Map, ObjectBuilder, Value, parse_bytes};
use exo_mcp::{ToolError, ToolResult, error::ANSWER_MAX_BYTES};
use exo_write::{Clock, UtcClock};

use crate::Ctx;
use crate::capture::{
    FORMAT, GAP, HEAD, KNOWN_GAPS, MAX_BYTES, MAX_PINS, MAX_RETAINED, Policy, STORE,
    clamp_expiries_with_wait, lifetime, pin_name, read_policy, read_private,
};
use crate::cursor::{base64url_decode, base64url_encode};
use crate::err::{Result, cursor_expired, internal, invalid, not_found};
use crate::support::json_len;

use self::graph::{
    Batch, BatchEvent, CandidateItem, CaseGraph, PathHop, Target, event_line_json, line_rev_json,
    note_rev_json, parse_batch, valid_interval_json,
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

#[derive(Clone, Debug, PartialEq, Eq)]
enum GapState {
    None,
    Present(String),
    Damaged,
}

struct StoreState {
    pins: Vec<LoadedPin>,
    gap: GapState,
    needs_clamp: bool,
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

fn parse_gap_bytes(bytes: Vec<u8>) -> GapState {
    let Ok(text) = String::from_utf8(bytes) else {
        return GapState::Damaged;
    };
    let text = text.strip_suffix('\n').unwrap_or(&text);
    if KNOWN_GAPS.contains(&text) {
        GapState::Present(text.to_string())
    } else {
        GapState::Damaged
    }
}

fn read_gap(dir: &Path) -> GapState {
    match read_private(&dir.join(GAP), 256) {
        Ok(None) => GapState::None,
        Ok(Some(bytes)) => parse_gap_bytes(bytes),
        Err(_) => GapState::Damaged,
    }
}

fn load_store(
    root_dir: &Path,
    project: &str,
    policy: &Policy,
    now: i64,
) -> std::result::Result<StoreState, &'static str> {
    let dir = open_store_dir(root_dir)?;
    load_store_with(
        project,
        policy,
        now,
        || match read_private(&dir.join(HEAD), 65536) {
            Ok(Some(bytes)) => Ok(bytes),
            Ok(None) => Err("missing or damaged boundary"),
            Err(_) => Err("private storage unavailable"),
        },
        || read_gap(&dir),
        |id| read_private(&dir.join(id), MAX_BYTES).ok().flatten(),
    )
}

fn load_store_with<FH, FG, FP>(
    project: &str,
    policy: &Policy,
    now: i64,
    mut read_head: FH,
    mut read_gap_fn: FG,
    mut read_pin: FP,
) -> std::result::Result<StoreState, &'static str>
where
    FH: FnMut() -> std::result::Result<Vec<u8>, &'static str>,
    FG: FnMut() -> GapState,
    FP: FnMut(&str) -> Option<Vec<u8>>,
{
    const MAX_SNAPSHOT_RETRIES: usize = 4;
    let scope_text = policy.scope.to_string();

    for _ in 0..MAX_SNAPSHOT_RETRIES {
        let head_bytes = read_head()?;
        let gap = read_gap_fn();

        let head = parse_bytes(&head_bytes).map_err(|_| "missing or damaged boundary")?;
        let head_obj = head.as_object().ok_or("missing or damaged boundary")?;
        let has_write = head_obj.get("write").is_some();
        if head_obj.len() != 6 + usize::from(has_write) {
            return Err("missing or damaged boundary");
        }
        if has_write && head["write"].as_str().is_none_or(|w| w.is_empty()) {
            return Err("missing or damaged boundary");
        }
        let vault_head = head["head"].as_str().ok_or("missing or damaged boundary")?;
        if head["version"].as_u64() != Some(1)
            || head["project"].as_str() != Some(project)
            || head["scope"].as_str() != Some(scope_text.as_str())
            || !(vault_head.len() == 64 && is_lower_hex(vault_head))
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

        let mut seen_ids: BTreeSet<&str> = BTreeSet::new();
        let mut seen_events: BTreeSet<String> = BTreeSet::new();
        let mut total_retained: u64 = 0;
        let mut needs_clamp = false;
        let mut pins = Vec::with_capacity(raw_pins.len());

        for pin in raw_pins {
            let Some(id) = pin["id"].as_str().filter(|s| pin_name(s)) else {
                pins.push(LoadedPin::Damaged);
                continue;
            };
            if !seen_ids.insert(id) {
                return Err("missing or damaged boundary");
            }
            let Ok((_, stored_expires, size)) = lifetime(pin, None) else {
                pins.push(LoadedPin::Damaged);
                continue;
            };
            let Ok((_, expires, _)) = lifetime(pin, Some(policy.seconds)) else {
                pins.push(LoadedPin::Damaged);
                continue;
            };
            if expires < stored_expires {
                needs_clamp = true;
            }
            total_retained = total_retained
                .checked_add(size)
                .filter(|&sum| sum <= MAX_RETAINED)
                .ok_or("missing or damaged boundary")?;
            if size > MAX_BYTES {
                pins.push(LoadedPin::Damaged);
                continue;
            }
            let meta = PinMeta {
                id: id.to_string(),
                expires,
            };
            let bytes = match read_pin(id) {
                Some(b) if (b.len() as u64) == size && sha256_hex(&b) == id => b,
                _ => {
                    pins.push(LoadedPin::Damaged);
                    continue;
                }
            };
            let batch = match parse_batch(&bytes, project, &scope_text) {
                Ok(batch) => batch,
                Err(()) => {
                    pins.push(LoadedPin::Damaged);
                    continue;
                }
            };
            for ev in &batch.events {
                if !seen_events.insert(ev.event.clone()) {
                    return Err("missing or damaged boundary");
                }
            }
            if now >= expires {
                let events = batch.events.into_iter().map(|e| e.event).collect();
                pins.push(LoadedPin::Expired { events });
            } else {
                pins.push(LoadedPin::Active {
                    meta,
                    batch: Box::new(batch),
                });
            }
        }

        // Confirm head.json and gap remained unchanged across the read so we never
        // pair an old gap absence with a freshly cleaned manifest.
        let head_after = read_head()?;
        let gap_after = read_gap_fn();
        if head_after == head_bytes && gap_after == gap {
            return Ok(StoreState {
                pins,
                gap,
                needs_clamp,
            });
        }
    }

    Err("case store changed concurrently; retry")
}

struct CaseCursor {
    binding: String,
    state: String,
    offset: usize,
    expires: Option<i64>,
    prior_cut: bool,
    prior_truncated: bool,
}

fn cursor_binding(
    route: &str,
    project: &str,
    scope: &str,
    event: &str,
    limit: usize,
    caller: &Caller,
) -> String {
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
    buf.extend_from_slice(limit.to_string().as_bytes());
    buf.push(0);
    buf.extend_from_slice(caller.chain.to_string().as_bytes());
    sha256_hex_prefix(&buf, 32)
}

fn perms_digest(policy: &Policy, reach: &Reach) -> String {
    let mut buf = Vec::new();
    buf.extend_from_slice(b"exograph-case-perms/1\0");
    buf.extend_from_slice(policy.scope.to_string().as_bytes());
    buf.push(0);
    buf.extend_from_slice(policy.seconds.to_string().as_bytes());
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

fn cursor_state(snapshot_digest: &str, perms: &str, offset: usize) -> String {
    let mut buf = Vec::new();
    buf.extend_from_slice(b"exograph-case-cursor/1\0state\0");
    buf.extend_from_slice(snapshot_digest.as_bytes());
    buf.push(0);
    buf.extend_from_slice(perms.as_bytes());
    buf.push(0);
    buf.extend_from_slice(offset.to_string().as_bytes());
    sha256_hex_prefix(&buf, 32)
}

fn cursor_chain_state(
    snapshot_digest: &str,
    perms: &str,
    offset: usize,
    prior_cut: bool,
    prior_truncated: bool,
) -> String {
    let mut buf = Vec::new();
    buf.extend_from_slice(b"exograph-case-cursor/1\0chain\0");
    buf.extend_from_slice(snapshot_digest.as_bytes());
    buf.push(0);
    buf.extend_from_slice(perms.as_bytes());
    buf.push(0);
    buf.extend_from_slice(offset.to_string().as_bytes());
    buf.push(0);
    buf.push(if prior_cut { 1 } else { 0 });
    buf.push(if prior_truncated { 1 } else { 0 });
    sha256_hex_prefix(&buf, 32)
}

fn encode_cursor(
    binding: &str,
    state: &str,
    offset: usize,
    expires: Option<i64>,
    prior_cut: bool,
    prior_truncated: bool,
) -> String {
    let mut builder = ObjectBuilder::new()
        .field("v", CURSOR_VERSION)
        .field("b", binding)
        .field("s", state)
        .field("o", offset as u64);
    if let Some(exp) = expires {
        builder = builder.field("e", exp);
    }
    if prior_cut {
        builder = builder.field("c", true);
    }
    if prior_truncated {
        builder = builder.field("t", true);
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
    let has_cut = map.get("c").is_some();
    let has_trunc = map.get("t").is_some();
    let expected_len = 4 + usize::from(has_exp) + usize::from(has_cut) + usize::from(has_trunc);
    if map.len() != expected_len {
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
    let prior_cut = match map.get("c") {
        None => false,
        Some(Value::Bool(true)) => true,
        _ => return Err(invalid_cursor()),
    };
    let prior_truncated = match map.get("t") {
        None => false,
        Some(Value::Bool(true)) => true,
        _ => return Err(invalid_cursor()),
    };
    Ok(CaseCursor {
        binding: binding.to_string(),
        state: state.to_string(),
        offset,
        expires,
        prior_cut,
        prior_truncated,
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
    answer_with_clamp_wait(ctx, args, now, Duration::from_secs(2))
}

fn answer_with_clamp_wait(
    ctx: &mut Ctx<'_>,
    args: &Map,
    now: i64,
    clamp_wait: Duration,
) -> ToolResult {
    // Authorization FIRST, before reporting query errors or touching `.revision-cases/`.
    // Unauthorized callers always receive the same generic `not_found`.
    let Some(caller) = ctx.caller else {
        return Err(absent());
    };
    let project = ctx.config.principal.as_str();
    let mut policy = match read_policy(ctx.root_dir, project) {
        Ok(Some(policy)) => policy,
        Ok(None) | Err(_) => return Err(absent()),
    };
    let reach = ctx.reach();
    if !policy.allows_read(&caller.chain) || !reach.can_read(&policy.scope) {
        return Err(absent());
    }

    // Surface deferred HTTP query syntax errors only to authorized callers.
    if let Some(msg) = args.get("_query_error_message").and_then(Value::as_str) {
        let field = args
            .get("_query_error_field")
            .and_then(Value::as_str)
            .unwrap_or("query");
        let bare = msg
            .strip_prefix(field)
            .and_then(|rest| rest.strip_prefix(": "))
            .unwrap_or(msg);
        return Err(invalid(field, bare));
    }

    let limit = parse_limit(args)?;
    let event = args.get("event").and_then(Value::as_str);
    let cursor = match args.get("cursor").and_then(Value::as_str) {
        Some(raw) => Some(decode_cursor(raw)?),
        None => None,
    };

    let mut store = match load_store(ctx.root_dir, project, &policy, now) {
        Ok(store) => store,
        Err(reason) => return Err(case_unavailable(reason)),
    };
    if store.needs_clamp {
        // Persist shortened expiries durably under the write lock using the current
        // policy re-read under the lock, then reload both policy and store so we never
        // acknowledge an unpersisted expiration or apply a stale retention policy.
        if clamp_expiries_with_wait(ctx.root_dir, ctx.config, clamp_wait).is_err() {
            return Err(case_unavailable("could not persist retention clamp; retry"));
        }
        policy = match read_policy(ctx.root_dir, project) {
            Ok(Some(p)) if p.allows_read(&caller.chain) && reach.can_read(&p.scope) => p,
            _ => return Err(absent()),
        };
        store = match load_store(ctx.root_dir, project, &policy, now) {
            Ok(store) => store,
            Err(reason) => return Err(case_unavailable(reason)),
        };
        if store.needs_clamp {
            return Err(case_unavailable(
                "retention policy changed concurrently; retry",
            ));
        }
    }

    let perms = perms_digest(&policy, &reach);
    match event {
        Some(event_id) => read_case(
            project,
            &policy,
            &reach,
            caller,
            &perms,
            &store,
            event_id,
            cursor,
            limit,
            now,
            ANSWER_MAX_BYTES,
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
    if store.gap == GapState::Damaged {
        return Err(case_unavailable("damaged gap marker"));
    }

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
    if active_pins == 0 && damaged_pins > 0 {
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
    match &store.gap {
        GapState::None => snap_buf.push(0),
        GapState::Present(g) => {
            snap_buf.push(1);
            snap_buf.extend_from_slice(g.as_bytes());
        }
        GapState::Damaged => snap_buf.push(2),
    }
    snap_buf.push(0);
    snap_buf.extend_from_slice(damaged_pins.to_string().as_bytes());
    snap_buf.push(0);
    for item in &items {
        snap_buf.extend_from_slice(item.pin_id.as_bytes());
        snap_buf.push(0);
        snap_buf.extend_from_slice(item.event.event.as_bytes());
        snap_buf.push(0);
        snap_buf.extend_from_slice(item.expires.to_string().as_bytes());
        snap_buf.push(b'\n');
    }
    let snapshot_digest = sha256_hex_prefix(&snap_buf, 32);
    let binding = cursor_binding("cases-list", project, &scope_text, "", limit, caller);

    let start = match cursor {
        None => 0,
        Some(c) => {
            if c.binding != binding || c.expires.is_some() || c.prior_cut || c.prior_truncated {
                return Err(invalid("cursor", "does not match this request or caller"));
            }
            let expected_state = cursor_state(&snapshot_digest, perms, c.offset);
            if c.state != expected_state {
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
    if let GapState::Present(_) = &store.gap {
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
        let status = if !complete {
            "incomplete"
        } else if more {
            "partial"
        } else {
            "complete"
        };
        let mut out = ObjectBuilder::new()
            .field("version", 1u64)
            .field("status", status)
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
        if let GapState::Present(gap) = &store.gap {
            out = out.field("gap", gap.as_str());
        }
        if more {
            let next_state = cursor_state(&snapshot_digest, perms, end);
            out = out.field(
                "cursor",
                encode_cursor(&binding, &next_state, end, None, false, false),
            );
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

#[expect(
    clippy::too_many_arguments,
    reason = "internal case reader helper takes explicit caller, policy, snapshot and byte cap"
)]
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
    max_bytes: usize,
) -> ToolResult {
    let scope_text = policy.scope.to_string();
    let binding = cursor_binding("cases-read", project, &scope_text, event_id, limit, caller);

    // Reject a cursor belonging to another caller, event, or page size before inspecting pins.
    if let Some(c) = &cursor {
        if c.binding != binding || c.expires.is_none() {
            return Err(invalid("cursor", "does not match this request or caller"));
        }
    }

    if !(event_id.len() == 64 && is_lower_hex(event_id)) {
        return Err(absent());
    }

    if store.gap == GapState::Damaged {
        return Err(case_unavailable("damaged gap marker"));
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
            if any_damaged || store.gap != GapState::None {
                return Err(case_unavailable(
                    "revision case history is incomplete or unavailable",
                ));
            }
            return Err(absent());
        }
    };

    let graph = CaseGraph::build(batch, event, &policy.scope, reach);
    let total_candidates = graph.candidate_count();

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

    let (start, prior_cut, prior_truncated) = match cursor {
        None => (0usize, false, false),
        Some(c) => {
            let expected_state = cursor_chain_state(
                &snapshot_digest,
                perms,
                c.offset,
                c.prior_cut,
                c.prior_truncated,
            );
            if c.state != expected_state || c.expires != Some(meta.expires) {
                return Err(cursor_expired(
                    "the case snapshot or caller permissions changed since this cursor was issued; start again without cursor",
                ));
            }
            if c.offset >= total_candidates {
                return Err(invalid("cursor", "is not a valid cursor"));
            }
            (c.offset, c.prior_cut, c.prior_truncated)
        }
    };

    let remaining = total_candidates.saturating_sub(start);
    let page_proj = graph.project_slice(start, limit.min(remaining));
    format_case_page(
        project,
        &scope_text,
        caller,
        perms,
        &binding,
        &snapshot_digest,
        meta,
        batch,
        event,
        &page_proj.items,
        graph.edge_limit_hit(),
        start,
        total_candidates,
        prior_cut,
        prior_truncated,
        max_bytes,
    )
}

#[expect(
    clippy::too_many_arguments,
    reason = "incremental response formatter takes explicit snapshot, cursor and cap inputs"
)]
fn format_case_page(
    project: &str,
    scope_text: &str,
    caller: &Caller,
    perms: &str,
    binding: &str,
    snapshot_digest: &str,
    meta: &PinMeta,
    batch: &Batch,
    event: &BatchEvent,
    projected_items: &[CandidateItem],
    edge_limit_hit: bool,
    start: usize,
    total_candidates: usize,
    prior_cut: bool,
    prior_truncated: bool,
    max_bytes: usize,
) -> ToolResult {
    // Measure exact empty-items envelope sizes for both terminal (`more = false`, no cursor)
    // and paged (`more = true`, with cursor) responses so we never reserve speculative cursor
    // bytes on a terminal page while stopping formatting immediately at `max_bytes`.
    let probe_reasons = collect_reasons(
        batch.before.complete,
        edge_limit_hit,
        prior_truncated,
        prior_cut,
    );
    let terminal_envelope = json_len(&build_case_page(
        project,
        scope_text,
        caller,
        meta,
        batch,
        event,
        Vec::new(),
        false,
        None,
        &probe_reasons,
        false,
    ));
    let probe_cursor = {
        let probe_state = cursor_chain_state(
            snapshot_digest,
            perms,
            total_candidates.max(1),
            prior_cut,
            prior_truncated,
        );
        encode_cursor(
            binding,
            &probe_state,
            total_candidates.max(1),
            Some(meta.expires),
            prior_cut,
            prior_truncated,
        )
    };
    let paged_envelope = json_len(&build_case_page(
        project,
        scope_text,
        caller,
        meta,
        batch,
        event,
        Vec::new(),
        true,
        Some(probe_cursor),
        &probe_reasons,
        false,
    ));
    let mut items_bytes = 0usize;
    let mut items: Vec<Value> = Vec::new();
    let mut first_item_cut: Option<(CandidateParts, Vec<Value>)> = None;

    for (idx, cand) in projected_items.iter().enumerate() {
        let end_if_included = start.saturating_add(idx + 1);
        let env_bytes = if end_if_included == total_candidates {
            terminal_envelope
        } else {
            paged_envelope
        };
        let parts = candidate_header(project, scope_text, batch, cand);
        let header_bytes = parts.overhead_bytes;
        let sep = usize::from(!items.is_empty());
        if items.is_empty() {
            let mut formatted_paths: Vec<Value> = Vec::new();
            let mut paths_bytes = 0usize;
            let mut hit_cap = false;
            for path in &cand.paths {
                let pval = path_json(project, scope_text, batch, path);
                let plen = json_len(&pval) + usize::from(!formatted_paths.is_empty());
                if env_bytes.saturating_add(header_bytes + paths_bytes + plen) > max_bytes {
                    hit_cap = true;
                    break;
                }
                paths_bytes += plen;
                formatted_paths.push(pval);
            }
            if hit_cap {
                first_item_cut = Some((parts, formatted_paths));
                break;
            }
            let item = parts.into_value(formatted_paths, cand.paths_truncated);
            items_bytes = items_bytes.saturating_add(json_len(&item));
            items.push(item);
        } else {
            let mut formatted_paths: Vec<Value> = Vec::new();
            let mut paths_bytes = 0usize;
            let mut fits = env_bytes.saturating_add(items_bytes + sep + header_bytes) <= max_bytes;
            if fits {
                for path in &cand.paths {
                    let pval = path_json(project, scope_text, batch, path);
                    let plen = json_len(&pval) + usize::from(!formatted_paths.is_empty());
                    if env_bytes
                        .saturating_add(items_bytes + sep + header_bytes + paths_bytes + plen)
                        > max_bytes
                    {
                        fits = false;
                        break;
                    }
                    paths_bytes += plen;
                    formatted_paths.push(pval);
                }
            }
            if !fits {
                break;
            }
            let item = parts.into_value(formatted_paths, cand.paths_truncated);
            let item_len = json_len(&item);
            if env_bytes.saturating_add(items_bytes + sep + item_len) > max_bytes {
                break;
            }
            items_bytes += sep + item_len;
            items.push(item);
        }
    }

    if let Some((parts, mut kept_paths)) = first_item_cut {
        let cand = &projected_items[0];
        let delivered_path_truncated = prior_truncated || cand.path_limit_hit;
        let end = start.saturating_add(1);
        let more = end < total_candidates;
        let mut cut_reasons = collect_reasons(
            batch.before.complete,
            edge_limit_hit,
            delivered_path_truncated,
            true,
        );
        if !cut_reasons.contains(&"response_cut") {
            cut_reasons.push("response_cut");
        }
        let next_cursor = more.then(|| {
            let next_state =
                cursor_chain_state(snapshot_digest, perms, end, true, delivered_path_truncated);
            encode_cursor(
                binding,
                &next_state,
                end,
                Some(meta.expires),
                true,
                delivered_path_truncated,
            )
        });
        loop {
            let item = parts.clone().into_value(kept_paths.clone(), true);
            let answer = build_case_page(
                project,
                scope_text,
                caller,
                meta,
                batch,
                event,
                vec![item],
                more,
                next_cursor.clone(),
                &cut_reasons,
                true,
            );
            if json_len(&answer) <= max_bytes {
                return Ok(answer);
            }
            if kept_paths.is_empty() {
                return Err(internal(
                    "the revision case page exceeds the response size limit",
                ));
            }
            kept_paths.pop();
        }
    }

    let mut take = items.len();
    loop {
        let end = start.saturating_add(take);
        let delivered_path_truncated =
            prior_truncated || projected_items.iter().take(take).any(|c| c.path_limit_hit);
        let reasons = collect_reasons(
            batch.before.complete,
            edge_limit_hit,
            delivered_path_truncated,
            prior_cut,
        );
        let more = end < total_candidates;
        let next_cursor = more.then(|| {
            let next_state = cursor_chain_state(
                snapshot_digest,
                perms,
                end,
                prior_cut,
                delivered_path_truncated,
            );
            encode_cursor(
                binding,
                &next_state,
                end,
                Some(meta.expires),
                prior_cut,
                delivered_path_truncated,
            )
        });
        let answer = build_case_page(
            project,
            scope_text,
            caller,
            meta,
            batch,
            event,
            items.iter().take(take).cloned().collect(),
            more,
            next_cursor,
            &reasons,
            false,
        );
        if json_len(&answer) <= max_bytes {
            return Ok(answer);
        }
        if take > 1 {
            take -= 1;
            continue;
        }
        // Single item slightly exceeded cap due to envelope margin: trim paths incrementally.
        if let Some(cand) = projected_items.first() {
            let parts = candidate_header(project, scope_text, batch, cand);
            let mut kept_paths: Vec<Value> = cand
                .paths
                .iter()
                .map(|p| path_json(project, scope_text, batch, p))
                .collect();
            let mut cut_reasons = reasons;
            if !cut_reasons.contains(&"response_cut") {
                cut_reasons.push("response_cut");
            }
            let cut_cursor = more.then(|| {
                let next_state =
                    cursor_chain_state(snapshot_digest, perms, end, true, delivered_path_truncated);
                encode_cursor(
                    binding,
                    &next_state,
                    end,
                    Some(meta.expires),
                    true,
                    delivered_path_truncated,
                )
            });
            while !kept_paths.is_empty() {
                kept_paths.pop();
                let item = parts.clone().into_value(kept_paths.clone(), true);
                let answer = build_case_page(
                    project,
                    scope_text,
                    caller,
                    meta,
                    batch,
                    event,
                    vec![item],
                    more,
                    cut_cursor.clone(),
                    &cut_reasons,
                    true,
                );
                if json_len(&answer) <= max_bytes {
                    return Ok(answer);
                }
            }
        }
        return Err(internal(
            "the revision case page exceeds the response size limit",
        ));
    }
}

fn collect_reasons(
    before_complete: bool,
    edge_limit_hit: bool,
    path_limit_hit: bool,
    response_cut: bool,
) -> Vec<&'static str> {
    let mut reasons = Vec::new();
    if !before_complete {
        reasons.push("incomplete_capture");
    }
    if edge_limit_hit {
        reasons.push("graph_limit");
    }
    if path_limit_hit {
        reasons.push("path_limit");
    }
    if response_cut {
        reasons.push("response_cut");
    }
    reasons
}

#[derive(Clone)]
struct CandidateParts {
    candidate: Value,
    overhead_bytes: usize,
}

impl CandidateParts {
    fn into_value(self, paths: Vec<Value>, paths_truncated: bool) -> Value {
        ObjectBuilder::new()
            .field("candidate", self.candidate)
            .field("paths", paths)
            .field("paths_truncated", paths_truncated)
            .build()
    }
}

fn candidate_header(
    project: &str,
    scope: &str,
    batch: &Batch,
    cand: &CandidateItem,
) -> CandidateParts {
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
    let probe = ObjectBuilder::new()
        .field("candidate", candidate.clone())
        .field("paths", Value::Array(Vec::new()))
        .field("paths_truncated", cand.paths_truncated)
        .build();
    let overhead_bytes = json_len(&probe);
    CandidateParts {
        candidate,
        overhead_bytes,
    }
}

fn path_json(project: &str, scope: &str, batch: &Batch, path: &[PathHop]) -> Value {
    let mut hops = Vec::with_capacity(path.len());
    for hop in path {
        hops.push(hop_json(project, scope, batch, hop));
    }
    Value::Array(hops)
}

#[expect(
    clippy::too_many_arguments,
    reason = "page envelope builder takes explicit page fields"
)]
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
    let status = if !reasons.is_empty() || cut {
        "incomplete"
    } else if more {
        "partial"
    } else {
        "complete"
    };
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
        .field("complete", batch.before.complete)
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
        .field("status", status)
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
        // Unauthorized blake sees generic not_found on list, read, bogus event, and malformed query.
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &blake);
            for args in [
                Map::new(),
                ObjectBuilder::new().field("event", &event_id).into_map(),
                ObjectBuilder::new().field("event", "bad").into_map(),
                ObjectBuilder::new()
                    .field("_query_error_field", "event")
                    .field(
                        "_query_error_message",
                        "event: is empty; leave it out instead",
                    )
                    .into_map(),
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
            assert!(listed.get("delivery_complete").is_none());
            assert_eq!(listed["cases"].as_array().unwrap().len(), 1);

            let args = ObjectBuilder::new()
                .field("event", &event_id)
                .field("limit", "1")
                .into_map();
            let p1 = answer_at(&mut ctx, &args, 1_000_100).unwrap();
            assert_eq!(p1["status"].as_str(), Some("partial"));
            assert_eq!(p1["before"]["complete"].as_bool(), Some(true));
            assert!(p1.get("delivery_complete").is_none());
            assert_eq!(p1["more"].as_bool(), Some(true));
            let c1 = p1["cursor"].as_str().unwrap().to_string();
            let parsed = parse_bytes(&base64url_decode(&c1).unwrap()).unwrap();
            let obj = parsed.as_object().unwrap();
            assert_eq!(obj.len(), 5);
            assert_eq!(obj.get("v").and_then(Value::as_u64), Some(1));
            assert_eq!(obj.get("b").and_then(Value::as_str).unwrap().len(), 32);
            assert_eq!(obj.get("s").and_then(Value::as_str).unwrap().len(), 32);
            assert_eq!(obj.get("o").and_then(Value::as_u64), Some(1));
            assert_eq!(obj.get("e").and_then(Value::as_i64), Some(1_003_600));

            // Changing limit mid-page is rejected because cursors bind query parameters.
            let changed_limit = ObjectBuilder::new()
                .field("event", &event_id)
                .field("limit", "2")
                .field("cursor", &c1)
                .into_map();
            assert_eq!(
                answer_at(&mut ctx, &changed_limit, 1_000_100)
                    .unwrap_err()
                    .field(),
                Some("cursor")
            );

            // Tampering with cursor offset `o` breaks state digest -> cursor_expired.
            let mut tampered_obj = obj.clone();
            tampered_obj.insert("o", 2u64);
            let tampered_cur =
                base64url_encode(exo_json::to_string(&Value::Object(tampered_obj)).as_bytes());
            let bad_off = ObjectBuilder::new()
                .field("event", &event_id)
                .field("limit", "1")
                .field("cursor", tampered_cur)
                .into_map();
            assert_eq!(
                answer_at(&mut ctx, &bad_off, 1_000_100).unwrap_err().code,
                "cursor_expired"
            );

            let p2_args = ObjectBuilder::new()
                .field("event", &event_id)
                .field("limit", "1")
                .field("cursor", &c1)
                .into_map();
            let p2 = answer_at(&mut ctx, &p2_args, 1_000_100).unwrap();
            assert_eq!(p2["more"].as_bool(), Some(false));
            assert_eq!(p2["status"].as_str(), Some("complete"));
            assert_eq!(p2["before"]["complete"].as_bool(), Some(true));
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
                .field("limit", "1")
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
    fn reports_damaged_gap_marker_cut_propagation_and_list_retention_change() {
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
        let store = root.dir.join(STORE);

        // Damaged gap markers (truncated, bare prefix, tab/control, partial known phrase)
        // make BOTH list and detail unavailable even when an active pin exists.
        for bad_gap in [
            b"revision case".as_slice(),
            b"revision case gap:".as_slice(),
            b"revision case gap:\tcapture limit exceeded".as_slice(),
            b"revision case gap: capture lim".as_slice(),
        ] {
            write_private_file(&store.join(GAP), bad_gap);
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            assert_eq!(
                answer_at(&mut ctx, &Map::new(), 1_000_100)
                    .unwrap_err()
                    .code,
                "case_unavailable"
            );
            assert_eq!(
                answer_at(
                    &mut ctx,
                    &ObjectBuilder::new().field("event", &event_id).into_map(),
                    1_000_100
                )
                .unwrap_err()
                .code,
                "case_unavailable"
            );
            assert_eq!(
                answer_at(
                    &mut ctx,
                    &ObjectBuilder::new()
                        .field("event", hash("absent-event"))
                        .into_map(),
                    1_000_100,
                )
                .unwrap_err()
                .code,
                "case_unavailable"
            );
        }

        // Valid store gap (e.g. capture limit exceeded): list returns incomplete with gap,
        // active digest-verified pin remains readable, and any absent valid event ID returns 503.
        write_private_file(
            &store.join(GAP),
            b"revision case gap: capture limit exceeded",
        );
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let listed = answer_at(&mut ctx, &Map::new(), 1_000_100).unwrap();
            assert_eq!(listed["status"].as_str(), Some("incomplete"));
            assert_eq!(listed["complete"].as_bool(), Some(false));
            assert_eq!(listed["incomplete_reasons"][0].as_str(), Some("store_gap"));
            assert_eq!(
                listed["gap"].as_str(),
                Some("revision case gap: capture limit exceeded")
            );
            let active = answer_at(
                &mut ctx,
                &ObjectBuilder::new().field("event", &event_id).into_map(),
                1_000_100,
            )
            .unwrap();
            assert_eq!(active["status"].as_str(), Some("complete"));
            assert_eq!(
                answer_at(
                    &mut ctx,
                    &ObjectBuilder::new()
                        .field("event", hash("absent-event"))
                        .into_map(),
                    1_000_100,
                )
                .unwrap_err()
                .code,
                "case_unavailable"
            );
        }
        let saved_head = fs::read(store.join(HEAD)).unwrap();
        fs::remove_file(store.join(GAP)).unwrap();

        // Cut propagation: when page 1 cuts Candidate A's paths under a tight byte cap,
        // before.complete stays true (capture snapshot is complete), and page 2 (healthy control
        // Candidate B) propagates ONLY response_cut (NOT path_limit).
        {
            let policy = read_policy(&root.dir, &config.principal).unwrap().unwrap();
            let reach = exo_access::reach(&config.org, &alex.chain).unwrap();
            let loaded = load_store(&root.dir, &config.principal, &policy, 1_000_100).unwrap();
            let perms = perms_digest(&policy, &reach);
            let full_p1 = read_case(
                &config.principal,
                &policy,
                &reach,
                &alex,
                &perms,
                &loaded,
                &event_id,
                None,
                1,
                1_000_100,
                ANSWER_MAX_BYTES,
            )
            .unwrap();
            let full_size = json_len(&full_p1);
            // Pick a cap smaller than full page 1 (with 1 path) so path trimming triggers cut=true.
            let tight_cap = full_size - 40;
            let cut_p1 = read_case(
                &config.principal,
                &policy,
                &reach,
                &alex,
                &perms,
                &loaded,
                &event_id,
                None,
                1,
                1_000_100,
                tight_cap,
            )
            .unwrap();
            assert_eq!(cut_p1["cut"].as_bool(), Some(true));
            assert_eq!(cut_p1["status"].as_str(), Some("incomplete"));
            assert_eq!(cut_p1["before"]["complete"].as_bool(), Some(true));
            let r1: Vec<&str> = cut_p1["incomplete_reasons"]
                .as_array()
                .unwrap()
                .iter()
                .filter_map(Value::as_str)
                .collect();
            assert_eq!(r1, vec!["response_cut"]);
            let c1 = cut_p1["cursor"].as_str().unwrap().to_string();

            // Page 2 contains healthy unlinked control music.md: snapshot is still complete,
            // status is incomplete with ONLY response_cut (no spurious path_limit, no cut on p2).
            let p2 = read_case(
                &config.principal,
                &policy,
                &reach,
                &alex,
                &perms,
                &loaded,
                &event_id,
                Some(decode_cursor(&c1).unwrap()),
                1,
                1_000_100,
                ANSWER_MAX_BYTES,
            )
            .unwrap();
            assert_eq!(p2["more"].as_bool(), Some(false));
            assert_eq!(p2["status"].as_str(), Some("incomplete"));
            assert_eq!(p2["before"]["complete"].as_bool(), Some(true));
            assert!(p2.get("cut").is_none());
            let reasons: Vec<&str> = p2["incomplete_reasons"]
                .as_array()
                .unwrap()
                .iter()
                .filter_map(Value::as_str)
                .collect();
            assert_eq!(reasons, vec!["response_cut"]);

            // Stripping the `c` flag from the cursor breaks state hash -> cursor_expired!
            let mut tampered = decode_cursor(&c1).unwrap();
            tampered.prior_cut = false;
            let err = read_case(
                &config.principal,
                &policy,
                &reach,
                &alex,
                &perms,
                &loaded,
                &event_id,
                Some(tampered),
                1,
                1_000_100,
                ANSWER_MAX_BYTES,
            )
            .unwrap_err();
            assert_eq!(err.code, "cursor_expired");

            // Discarded projection truncation: if a 2-item speculative slice has item 1 healthy
            // and item 2 truncated, and max_bytes reduces take to 1, page 1 MUST NOT report
            // path_limit or propagate prior_truncated in its cursor.
            let (meta, batch, ev) = match &loaded.pins[0] {
                LoadedPin::Active { meta, batch } => (meta, batch.as_ref(), &batch.events[0]),
                _ => panic!("expected active pin"),
            };
            let graph = CaseGraph::build(batch, ev, &policy.scope, &reach);
            let mut two_items = graph.project_slice(0, 2).items;
            assert_eq!(two_items.len(), 2);
            two_items[1].paths_truncated = true;
            two_items[1].path_limit_hit = true;
            let binding =
                cursor_binding("cases-read", &config.principal, "org", &event_id, 2, &alex);
            let snap = sha256_hex_prefix(b"test-snap", 32);
            let one_item_page = format_case_page(
                &config.principal,
                "org",
                &alex,
                &perms,
                &binding,
                &snap,
                meta,
                batch,
                ev,
                &two_items,
                false,
                0,
                2,
                false,
                false,
                full_size + 16,
            )
            .unwrap();
            assert_eq!(one_item_page["items"].as_array().unwrap().len(), 1);
            assert_eq!(one_item_page["status"].as_str(), Some("partial"));
            assert!(one_item_page.get("incomplete_reasons").is_none());
            let next_cur = decode_cursor(one_item_page["cursor"].as_str().unwrap()).unwrap();
            assert!(!next_cur.prior_truncated);
            assert!(!next_cur.prior_cut);
        }

        // Duplicate manifest pins, missing/invalid head fingerprint, aggregate retained bytes > 32 MiB,
        // and duplicate event IDs across distinct pins are all rejected as unavailable.
        {
            let policy = read_policy(&root.dir, &config.principal).unwrap().unwrap();
            let mut dup_head = parse_bytes(&saved_head).unwrap();
            let first_pin = dup_head["pins"][0].clone();
            dup_head
                .get_mut("pins")
                .unwrap()
                .as_array_mut()
                .unwrap()
                .push(first_pin);
            write_private_file(&store.join(HEAD), &to_vec(&dup_head));
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            assert_eq!(
                answer_at(&mut ctx, &Map::new(), 1_000_100)
                    .unwrap_err()
                    .code,
                "case_unavailable"
            );

            // Structurally incomplete manifest missing `head` vault fingerprint -> case_unavailable.
            let no_fp = ObjectBuilder::new()
                .field("version", 1)
                .field("project", &config.principal)
                .field("scope", "org")
                .field("order", 6)
                .field("pins", Value::Array(Vec::new()))
                .build();
            write_private_file(&store.join(HEAD), &to_vec(&no_fp));
            assert_eq!(
                answer_at(&mut ctx, &Map::new(), 1_000_100)
                    .unwrap_err()
                    .code,
                "case_unavailable"
            );
            let mut bad_fp = parse_bytes(&saved_head).unwrap();
            bad_fp.as_object_mut().unwrap().insert("head", "not-hex");
            write_private_file(&store.join(HEAD), &to_vec(&bad_fp));
            assert_eq!(
                answer_at(&mut ctx, &Map::new(), 1_000_100)
                    .unwrap_err()
                    .code,
                "case_unavailable"
            );

            // Aggregate retained-byte bound (> MAX_RETAINED): retain a real healthy active pin
            // PLUS 4 pins claiming MAX_BYTES (32 MiB + active pin > 32 MiB) and test load_store_with
            // directly so the `active_pins == 0 && damaged_pins > 0` fallback cannot mask it.
            let mut over_head = parse_bytes(&saved_head).unwrap();
            let pin0_id = over_head["pins"][0]["id"].as_str().unwrap().to_string();
            let pin0_bytes = fs::read(store.join(&pin0_id)).unwrap();
            let pins_arr = over_head.get_mut("pins").unwrap().as_array_mut().unwrap();
            for i in 0..4 {
                pins_arr.push(
                    ObjectBuilder::new()
                        .field("id", hash(&format!("big-pin-{i}")))
                        .field("at", 1_000_000i64)
                        .field("expires", 1_003_600i64)
                        .field("bytes", MAX_BYTES)
                        .build(),
                );
            }
            let over_bytes = to_vec(&over_head);
            let res = load_store_with(
                &config.principal,
                &policy,
                1_000_100,
                || Ok(over_bytes.clone()),
                || GapState::None,
                |id| (id == pin0_id).then(|| pin0_bytes.clone()),
            );
            assert_eq!(res.err(), Some("missing or damaged boundary"));

            // Single oversized pin (33 MiB > MAX_RETAINED) alongside a healthy active pin MUST
            // trigger the aggregate retained-byte rejection -> 503 case_unavailable (not 200 incomplete).
            let mut single_over = parse_bytes(&saved_head).unwrap();
            single_over
                .get_mut("pins")
                .unwrap()
                .as_array_mut()
                .unwrap()
                .push(
                    ObjectBuilder::new()
                        .field("id", hash("oversized-33m"))
                        .field("at", 1_000_000i64)
                        .field("expires", 1_003_600i64)
                        .field("bytes", 33u64 << 20)
                        .build(),
                );
            write_private_file(&store.join(HEAD), &to_vec(&single_over));
            assert_eq!(
                answer_at(&mut ctx, &Map::new(), 1_000_100)
                    .unwrap_err()
                    .code,
                "case_unavailable"
            );

            // Impossible pin lifetime (expires < at) MUST be classified as Damaged -> 503,
            // never an apparently complete empty list!
            let mut bad_life = parse_bytes(&saved_head).unwrap();
            let p0_life = bad_life.get_mut("pins").unwrap().as_array_mut().unwrap()[0]
                .as_object_mut()
                .unwrap();
            p0_life.insert("at", 1_000_000i64);
            p0_life.insert("expires", 999_999i64);
            write_private_file(&store.join(HEAD), &to_vec(&bad_life));
            assert_eq!(
                answer_at(&mut ctx, &Map::new(), 1_000_100)
                    .unwrap_err()
                    .code,
                "case_unavailable"
            );
            write_private_file(&store.join(HEAD), &saved_head);

            // Duplicate event ID across two distinct valid pins -> rejected as damaged boundary.
            let mut dup_ev_batch = parse_bytes(&pin0_bytes).unwrap();
            dup_ev_batch.as_object_mut().unwrap().insert("commit", 9u64);
            let dup_ev_bytes = to_vec(&dup_ev_batch);
            let dup_ev_id = sha256_hex(&dup_ev_bytes);
            assert_ne!(dup_ev_id, pin0_id);
            let mut dup_ev_head = parse_bytes(&saved_head).unwrap();
            dup_ev_head
                .get_mut("pins")
                .unwrap()
                .as_array_mut()
                .unwrap()
                .push(
                    ObjectBuilder::new()
                        .field("id", &dup_ev_id)
                        .field("at", 1_000_000i64)
                        .field("expires", 1_003_600i64)
                        .field("bytes", dup_ev_bytes.len() as u64)
                        .build(),
                );
            let dup_ev_head_bytes = to_vec(&dup_ev_head);
            let res_dup_ev = load_store_with(
                &config.principal,
                &policy,
                1_000_100,
                || Ok(dup_ev_head_bytes.clone()),
                || GapState::None,
                |id| {
                    if id == pin0_id {
                        Some(pin0_bytes.clone())
                    } else if id == dup_ev_id {
                        Some(dup_ev_bytes.clone())
                    } else {
                        None
                    }
                },
            );
            assert_eq!(res_dup_ev.err(), Some("missing or damaged boundary"));

            // Damaged expired pins (missing, digest-invalid, or unparsable after expiry) MUST be
            // classified as Damaged -> case_unavailable, NEVER an apparently complete empty list!
            for mode in ["missing", "bad_digest", "unparsable"] {
                let mut exp_head = parse_bytes(&saved_head).unwrap();
                let (exp_id, exp_len, file_bytes) = match mode {
                    "missing" => (pin0_id.clone(), pin0_bytes.len() as u64, None),
                    "bad_digest" => (
                        pin0_id.clone(),
                        pin0_bytes.len() as u64,
                        Some(vec![b'x'; pin0_bytes.len()]),
                    ),
                    _ => {
                        let bad = b"not valid json batch".to_vec();
                        (sha256_hex(&bad), bad.len() as u64, Some(bad))
                    }
                };
                let p0 = exp_head.get_mut("pins").unwrap().as_array_mut().unwrap()[0]
                    .as_object_mut()
                    .unwrap();
                p0.insert("id", &exp_id);
                p0.insert("bytes", exp_len);
                let exp_head_bytes = to_vec(&exp_head);
                let loaded_exp = load_store_with(
                    &config.principal,
                    &policy,
                    1_005_000, // past expires (1_003_600)
                    || Ok(exp_head_bytes.clone()),
                    || GapState::None,
                    |id| (id == exp_id).then(|| file_bytes.clone()).flatten(),
                )
                .unwrap();
                assert!(matches!(loaded_exp.pins.as_slice(), [LoadedPin::Damaged]));
                let reach = exo_access::reach(&config.org, &alex.chain).unwrap();
                let perms = perms_digest(&policy, &reach);
                assert_eq!(
                    list_cases(
                        &config.principal,
                        &policy,
                        &alex,
                        &perms,
                        &loaded_exp,
                        None,
                        10,
                    )
                    .unwrap_err()
                    .code,
                    "case_unavailable",
                    "expired damaged pin ({mode}) must not return empty complete list"
                );
            }

            write_private_file(&store.join(HEAD), &saved_head);
        }

        // Exact-fit terminal page: when max_bytes equals the exact length of a single-candidate
        // terminal page (more = false, no cursor), formatter MUST NOT drop paths due to
        // speculative cursor bytes.
        {
            let policy = read_policy(&root.dir, &config.principal).unwrap().unwrap();
            let reach = exo_access::reach(&config.org, &alex.chain).unwrap();
            let loaded = load_store(&root.dir, &config.principal, &policy, 1_000_100).unwrap();
            let perms = perms_digest(&policy, &reach);
            let (meta, batch, ev) = match &loaded.pins[0] {
                LoadedPin::Active { meta, batch } => (meta, batch.as_ref(), &batch.events[0]),
                _ => panic!("expected active pin"),
            };
            let graph = CaseGraph::build(batch, ev, &policy.scope, &reach);
            let one_item = graph.project_slice(0, 1).items;
            let binding =
                cursor_binding("cases-read", &config.principal, "org", &event_id, 1, &alex);
            let snap = sha256_hex_prefix(b"term-fit", 32);
            let exact_term = format_case_page(
                &config.principal,
                "org",
                &alex,
                &perms,
                &binding,
                &snap,
                meta,
                batch,
                ev,
                &one_item,
                false,
                0,
                1,
                false,
                false,
                ANSWER_MAX_BYTES,
            )
            .unwrap();
            let exact_len = json_len(&exact_term);
            let tight_term = format_case_page(
                &config.principal,
                "org",
                &alex,
                &perms,
                &binding,
                &snap,
                meta,
                batch,
                ev,
                &one_item,
                false,
                0,
                1,
                false,
                false,
                exact_len,
            )
            .unwrap();
            assert_eq!(tight_term["status"].as_str(), Some("complete"));
            assert!(tight_term.get("cut").is_none());
            assert_eq!(tight_term["items"][0]["paths"].as_array().unwrap().len(), 1);
        }

        // Irreversible expiration + lock-contention fail-closed + stale-policy non-clamping:
        // 1. Under write-lock contention, reader returns 503 case_unavailable instead of
        //    acknowledging an unpersisted 410 expiration.
        // 2. Once lock is free, shortening retention to 60s clamps head.json durably so raising
        //    retention back to 3600s still returns 410 case_expired.
        // 3. Re-reading policy under the lock guarantees a stale 60s policy cannot shorten a
        //    newly committed pin created after retention was raised to 3600s.
        {
            let short_pol = ObjectBuilder::new()
                .field("project", &config.principal)
                .field("scope", "org")
                .field("retention_seconds", 60)
                .field("readers", vec!["person:alex"])
                .build();
            fs::write(root.dir.join("revision-cases.json"), to_vec(&short_pol)).unwrap();
            // Hold the root write lock -> clamp fails -> reader MUST return 503 case_unavailable!
            {
                let wstate = exo_write::RootState::new();
                let wcfg = config.write_config();
                let wroot = exo_write::Root::open(&root.dir, &wcfg, &wstate).unwrap();
                let _held = exo_write::WriteLock::acquire_within(&wroot, Duration::ZERO).unwrap();
                let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
                let err = answer_with_clamp_wait(
                    &mut ctx,
                    &ObjectBuilder::new().field("event", &event_id).into_map(),
                    1_000_100,
                    Duration::ZERO,
                )
                .unwrap_err();
                assert_eq!(
                    err.code, "case_unavailable",
                    "failed clamp persistence must not acknowledge durable 410"
                );
            }
            // Now lock is released -> clamp persists durably -> 410 case_expired.
            {
                let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
                let err = answer_at(
                    &mut ctx,
                    &ObjectBuilder::new().field("event", &event_id).into_map(),
                    1_000_100,
                )
                .unwrap_err();
                assert_eq!(err.code, "case_expired");
            }
            let restored_pol = ObjectBuilder::new()
                .field("project", &config.principal)
                .field("scope", "org")
                .field("retention_seconds", 3600)
                .field("readers", vec!["person:alex"])
                .build();
            fs::write(root.dir.join("revision-cases.json"), to_vec(&restored_pol)).unwrap();
            {
                let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
                let err = answer_at(
                    &mut ctx,
                    &ObjectBuilder::new().field("event", &event_id).into_map(),
                    1_000_101,
                )
                .unwrap_err();
                assert_eq!(
                    err.code, "case_expired",
                    "effective expiration must be irreversible after raising retention"
                );
            }
            // Stale policy interleaving: restore original 3600s head.json (with a newly committed pin
            // at t=1_000_100, expires=1_003_700) and run clamp_expiries_with_wait while policy on disk
            // is 3600s -> the new pin's expiry MUST stay 1_003_700 (never clamped by a stale 60s policy).
            let mut new_head = parse_bytes(&saved_head).unwrap();
            {
                let p0 = new_head.get_mut("pins").unwrap().as_array_mut().unwrap()[0]
                    .as_object_mut()
                    .unwrap();
                p0.insert("at", 1_000_100i64);
                p0.insert("expires", 1_003_700i64);
            }
            write_private_file(&store.join(HEAD), &to_vec(&new_head));
            clamp_expiries_with_wait(&root.dir, &config, Duration::ZERO).unwrap();
            let after_clamp = parse_bytes(&fs::read(store.join(HEAD)).unwrap()).unwrap();
            assert_eq!(
                after_clamp["pins"][0]["expires"].as_i64(),
                Some(1_003_700),
                "under-lock policy re-read must preserve newly committed 3600s pin"
            );
            // Restore original head.json for subsequent cursor tests.
            write_private_file(&store.join(HEAD), &saved_head);
        }

        // Incremental formatting under 256 KiB cap: 200 candidates each with 64 8-hop paths
        // (102,400 total hops) formats incrementally and returns a bounded prefix cleanly.
        {
            let policy = read_policy(&root.dir, &config.principal).unwrap().unwrap();
            let reach = exo_access::reach(&config.org, &alex.chain).unwrap();
            let loaded = load_store(&root.dir, &config.principal, &policy, 1_000_100).unwrap();
            let perms = perms_digest(&policy, &reach);
            let (meta, batch, ev) = match &loaded.pins[0] {
                LoadedPin::Active { meta, batch } => (meta, batch.as_ref(), &batch.events[0]),
                _ => panic!("expected active pin"),
            };
            let single_hop = PathHop {
                from_note: 1,
                from_line: 5,
                from_line_id: Some("bbbbbbbbbbbb".to_string()),
                kind: "mentions".to_string(),
                target: Target::Line(0, 5),
                to_line_id: Some("aaaaaaaaaaaa".to_string()),
            };
            let eight_hop_path = vec![single_hop; 8];
            let heavy_paths = vec![eight_hop_path; 64];
            let heavy_items: Vec<CandidateItem> = (0..200)
                .map(|_| CandidateItem {
                    note: 1,
                    line: 5,
                    line_id: "bbbbbbbbbbbb".to_string(),
                    reason: "decision",
                    observed: Some("2026-06-01".to_string()),
                    from: Some("2026-06-01".to_string()),
                    to: None,
                    paths: heavy_paths.clone(),
                    paths_truncated: false,
                    path_limit_hit: false,
                })
                .collect();
            let binding = cursor_binding(
                "cases-read",
                &config.principal,
                "org",
                &event_id,
                200,
                &alex,
            );
            let snap = sha256_hex_prefix(b"heavy-snap", 32);
            let page = format_case_page(
                &config.principal,
                "org",
                &alex,
                &perms,
                &binding,
                &snap,
                meta,
                batch,
                ev,
                &heavy_items,
                false,
                0,
                200,
                false,
                false,
                ANSWER_MAX_BYTES,
            )
            .unwrap();
            assert!(json_len(&page) <= ANSWER_MAX_BYTES);
            let returned = page["items"].as_array().unwrap().len();
            assert!((1..200).contains(&returned));
            assert_eq!(page["more"].as_bool(), Some(true));
        }

        // Deterministic interleaving: maintenance writes gap and clears head.json between reads.
        // load_store_with MUST retry and observe (empty, Present(gap)), NEVER (empty, None).
        {
            let policy = read_policy(&root.dir, &config.principal).unwrap().unwrap();
            let mut empty_head = parse_bytes(&saved_head).unwrap();
            empty_head
                .get_mut("pins")
                .unwrap()
                .as_array_mut()
                .unwrap()
                .clear();
            let empty_head_bytes = to_vec(&empty_head);
            let mut head_calls = 0usize;
            let mut gap_calls = 0usize;
            let loaded = load_store_with(
                &config.principal,
                &policy,
                1_000_100,
                || {
                    head_calls += 1;
                    // First read sees old manifest; maintenance publishes empty head before verify.
                    if head_calls == 1 {
                        Ok(saved_head.clone())
                    } else {
                        Ok(empty_head_bytes.clone())
                    }
                },
                || {
                    gap_calls += 1;
                    // First gap read saw None before maintenance wrote the gap marker.
                    if gap_calls == 1 {
                        GapState::None
                    } else {
                        GapState::Present(
                            "revision case gap: missing or damaged boundary".to_string(),
                        )
                    }
                },
                |_| None,
            )
            .unwrap();
            assert!(loaded.pins.is_empty());
            assert_eq!(
                loaded.gap,
                GapState::Present("revision case gap: missing or damaged boundary".to_string())
            );
            assert!(head_calls >= 4);
        }

        // List cursor binds effective expiry and offset: shortening retention invalidates cursor.
        // Add a second pin so list has 2 items and limit=1 yields a cursor.
        let mut head = parse_bytes(&saved_head).unwrap();
        let pin1_id = head["pins"][0]["id"].as_str().unwrap().to_string();
        let pin1_bytes = fs::read(store.join(&pin1_id)).unwrap();
        let mut batch2 = parse_bytes(&pin1_bytes).unwrap();
        batch2.as_object_mut().unwrap().insert("commit", 5u64);
        batch2.get_mut("events").unwrap().as_array_mut().unwrap()[0]
            .as_object_mut()
            .unwrap()
            .insert("event", hash("event-2"));
        let pin2_bytes = to_vec(&batch2);
        let pin2_id = sha256_hex(&pin2_bytes);
        write_private_file(&store.join(&pin2_id), &pin2_bytes);
        head.get_mut("pins").unwrap().as_array_mut().unwrap().push(
            ObjectBuilder::new()
                .field("id", &pin2_id)
                .field("at", 1_000_000i64)
                .field("expires", 1_003_600i64)
                .field("bytes", pin2_bytes.len() as u64)
                .build(),
        );
        write_private_file(&store.join(HEAD), &to_vec(&head));

        let list_cursor = {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let p1 = answer_at(
                &mut ctx,
                &ObjectBuilder::new().field("limit", "1").into_map(),
                1_000_100,
            )
            .unwrap();
            assert_eq!(p1["more"].as_bool(), Some(true));
            assert_eq!(p1["status"].as_str(), Some("partial"));
            assert_eq!(p1["complete"].as_bool(), Some(true));
            let c = p1["cursor"].as_str().unwrap().to_string();

            // Tampering with list cursor offset fails state digest -> cursor_expired.
            let mut obj = parse_bytes(&base64url_decode(&c).unwrap())
                .unwrap()
                .as_object()
                .unwrap()
                .clone();
            obj.insert("o", 2u64);
            let bad = base64url_encode(exo_json::to_string(&Value::Object(obj)).as_bytes());
            assert_eq!(
                answer_at(
                    &mut ctx,
                    &ObjectBuilder::new()
                        .field("limit", "1")
                        .field("cursor", bad)
                        .into_map(),
                    1_000_100,
                )
                .unwrap_err()
                .code,
                "cursor_expired"
            );
            c
        };

        // Raising retention from 3600s to 7200s ALSO invalidates the cursor (policy change).
        let longer = ObjectBuilder::new()
            .field("project", &config.principal)
            .field("scope", "org")
            .field("retention_seconds", 7200)
            .field("readers", vec!["person:alex"])
            .build();
        fs::write(root.dir.join("revision-cases.json"), to_vec(&longer)).unwrap();
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let err = answer_at(
                &mut ctx,
                &ObjectBuilder::new()
                    .field("limit", "1")
                    .field("cursor", &list_cursor)
                    .into_map(),
                1_000_100,
            )
            .unwrap_err();
            assert_eq!(err.code, "cursor_expired");
        }

        // Shorten retention from 3600s to 1800s while both cases remain active -> cursor_expired.
        let shorter = ObjectBuilder::new()
            .field("project", &config.principal)
            .field("scope", "org")
            .field("retention_seconds", 1800)
            .field("readers", vec!["person:alex"])
            .build();
        fs::write(root.dir.join("revision-cases.json"), to_vec(&shorter)).unwrap();
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let err = answer_at(
                &mut ctx,
                &ObjectBuilder::new()
                    .field("limit", "1")
                    .field("cursor", &list_cursor)
                    .into_map(),
                1_000_100,
            )
            .unwrap_err();
            assert_eq!(err.code, "cursor_expired");
        }
    }
}
