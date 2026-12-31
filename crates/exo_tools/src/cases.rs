//! Authorized paginated reader for captured revision cases (`GET /api/cases`).
//! Serves only committed pins listed in `.revision-cases/head.json` after verifying
//! current policy, caller grants, vault reach, and pin digests. Prospective pins in
//! `next.json` are never served as committed data (shortened-retention clamping may
//! update stored expiry metadata in `head.json` and `next.json` under the write lock).
//! Never reads current vault files and never leaks hidden state to unauthorized callers.

mod graph;
pub(crate) mod reviews;

use std::collections::BTreeSet;
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::time::Duration;

use exo_access::{Caller, Reach, format_rfc3339};
use exo_config::Config;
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
            // What a pin declares counts toward the retained bound before anything can
            // set the pin aside: a manifest over the bound is damaged as a whole, however
            // its other fields read.
            if let Some(declared) = pin["bytes"].as_u64() {
                total_retained = total_retained
                    .checked_add(declared)
                    .filter(|&sum| sum <= MAX_RETAINED)
                    .ok_or("missing or damaged boundary")?;
            }
            let Some(id) = pin["id"].as_str().filter(|s| pin_name(s)) else {
                pins.push(LoadedPin::Damaged);
                continue;
            };
            if !seen_ids.insert(id) {
                return Err("missing or damaged boundary");
            }
            let Ok((at, stored_expires, size)) = lifetime(pin, None) else {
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
            // The manifest is not covered by a digest, the batch is. Capture writes one
            // instant into both, and the expiry counts from the manifest's `at`: a pin
            // whose `at` is not the batch's `recorded_at` has no lifetime to trust.
            let batch = match parse_batch(&bytes, project, &scope_text) {
                Ok(batch) if batch.recorded_at == format_rfc3339(at) => batch,
                _ => {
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

/// How long a call waits for the root write lock to persist a shortened expiry.
const CLAMP_WAIT: Duration = Duration::from_secs(2);

/// What a call takes from outside the store: the clock, and the step that persists
/// shortened expiries under the root write lock. That step is the one place where the
/// reader itself waits. Tests pass their own, to act while a call waits.
struct Outside<'o> {
    now: &'o dyn Fn() -> i64,
    clamp: &'o dyn Fn(&Path, &Config) -> std::result::Result<(), &'static str>,
}

/// A caller's standing as the files say at the time of the call: the project's
/// configuration, the policy that grants the caller the reading, and the caller's reach,
/// which holds the policy's scope.
struct Standing {
    config: Config,
    policy: Policy,
    reach: Reach,
}

/// Reads `exograph.toml` and `revision-cases.json` anew. Every caller who is not shown
/// to hold both the grant and the vault gets the same generic `not_found`, whatever the
/// reason: a file that cannot be read shows nothing.
fn standing_now(root_dir: &Path, caller: &Caller) -> std::result::Result<Standing, ToolError> {
    let Ok(config) = Config::load(root_dir) else {
        return Err(absent());
    };
    let policy = match read_policy(root_dir, config.principal.as_str()) {
        Ok(Some(policy)) => policy,
        Ok(None) | Err(_) => return Err(absent()),
    };
    let reach = exo_access::reach(&config.org, &caller.chain).unwrap_or_default();
    if !policy.allows_read(&caller.chain) || !reach.can_read(&policy.scope) {
        return Err(absent());
    }
    Ok(Standing {
        config,
        policy,
        reach,
    })
}

/// Entry point for `GET /api/cases` (list or read a single case by `event`).
pub fn answer(ctx: &mut Ctx<'_>, args: &Map) -> ToolResult {
    answer_with(
        ctx,
        args,
        &Outside {
            now: &|| UtcClock.now_unix(),
            clamp: &|root_dir, config| clamp_expiries_with_wait(root_dir, config, CLAMP_WAIT),
        },
    )
}

fn check_query(args: &Map) -> Result<()> {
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

    Ok(())
}

fn answer_with(ctx: &mut Ctx<'_>, args: &Map, outside: &Outside<'_>) -> ToolResult {
    // Authorization FIRST, before reporting query errors or touching `.revision-cases/`.
    // Unauthorized callers always receive the same generic `not_found`.
    let Some(caller) = ctx.caller else {
        return Err(absent());
    };
    // The request has waited before it got here: for its upload, for one of the read
    // slots of `/api`, and for the pause in which a changed `exograph.toml` settles.
    // `ctx.config` was read before those, so the standing comes from the files as they
    // are now.
    let mut standing = standing_now(ctx.root_dir, caller)?;

    check_query(args)?;

    let limit = parse_limit(args)?;
    let event = args.get("event").and_then(Value::as_str);
    let cursor = match args.get("cursor").and_then(Value::as_str) {
        Some(raw) => Some(decode_cursor(raw)?),
        None => None,
    };

    let mut now = (outside.now)();
    let mut store = match load_store(
        ctx.root_dir,
        standing.config.principal.as_str(),
        &standing.policy,
        now,
    ) {
        Ok(store) => store,
        Err(reason) => return Err(case_unavailable(reason)),
    };
    if store.needs_clamp {
        // Persist shortened expiries durably under the write lock, with the policy read
        // again under the lock, so we never acknowledge an unpersisted expiration or
        // apply a stale retention policy.
        let clamped = (outside.clamp)(ctx.root_dir, &standing.config);
        // That may have waited for a writer, and the caller's grant, the caller's vault
        // access, the policy, the time and the store may all have changed meanwhile.
        // Nothing read before the wait is used after it: the standing first, so that a
        // caller who lost it learns no more than any other, then the time, and only
        // then the store.
        standing = standing_now(ctx.root_dir, caller)?;
        if clamped.is_err() {
            return Err(case_unavailable("could not persist retention clamp; retry"));
        }
        now = (outside.now)();
        store = match load_store(
            ctx.root_dir,
            standing.config.principal.as_str(),
            &standing.policy,
            now,
        ) {
            Ok(store) => store,
            Err(reason) => return Err(case_unavailable(reason)),
        };
        if store.needs_clamp {
            return Err(case_unavailable(
                "retention policy changed concurrently; retry",
            ));
        }
    }

    let project = standing.config.principal.as_str();
    let perms = perms_digest(&standing.policy, &standing.reach);
    match event {
        Some(event_id) => read_case(
            project,
            &standing.policy,
            &standing.reach,
            caller,
            &perms,
            &store,
            event_id,
            cursor,
            limit,
            now,
            ANSWER_MAX_BYTES,
        ),
        None => list_cases(
            project,
            &standing.policy,
            caller,
            &perms,
            &store,
            cursor,
            limit,
        ),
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

fn lookup<'a>(
    store: &'a StoreState,
    event_id: &str,
    cursor: Option<&CaseCursor>,
    now: i64,
) -> Result<(&'a PinMeta, &'a Batch, &'a BatchEvent)> {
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

    match found {
        Some(hit) => Ok(hit),
        None => {
            if expired_match {
                return Err(case_expired(
                    "this revision case has expired and is no longer available",
                ));
            }
            if let Some(c) = cursor {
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
            Err(absent())
        }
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

    let (meta, batch, event) = lookup(store, event_id, cursor.as_ref(), now)?;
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
    // Measure the exact empty-items envelope of the page that ends at `end`: terminal
    // (`more = false`, no cursor) or with the cursor that page would really carry. A
    // cursor's length follows its offset and its flags, so one sized for another offset
    // reserves bytes the page does not use, and drops a path that fits.
    let envelope_at = |end: usize, path_truncated: bool| -> usize {
        let reasons = collect_reasons(
            batch.before.complete,
            edge_limit_hit,
            path_truncated,
            prior_cut,
        );
        let more = end < total_candidates;
        let cursor = more.then(|| {
            let state = cursor_chain_state(snapshot_digest, perms, end, prior_cut, path_truncated);
            encode_cursor(
                binding,
                &state,
                end,
                Some(meta.expires),
                prior_cut,
                path_truncated,
            )
        });
        json_len(&build_case_page(
            project,
            scope_text,
            caller,
            meta,
            batch,
            event,
            Vec::new(),
            more,
            cursor,
            &reasons,
            false,
        ))
    };
    let mut path_truncated = prior_truncated;
    let mut items_bytes = 0usize;
    let mut items: Vec<Value> = Vec::new();
    let mut first_item_cut: Option<(CandidateParts, Vec<Value>)> = None;

    for (idx, cand) in projected_items.iter().enumerate() {
        path_truncated = path_truncated || cand.path_limit_hit;
        let env_bytes = envelope_at(start.saturating_add(idx + 1), path_truncated);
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

    /// A call at a fixed time, with the wait for the write lock that the route has.
    fn answer_at(ctx: &mut Ctx<'_>, args: &Map, now: i64) -> ToolResult {
        answer_with_clamp_wait(ctx, args, now, CLAMP_WAIT)
    }

    fn answer_with_clamp_wait(
        ctx: &mut Ctx<'_>,
        args: &Map,
        now: i64,
        clamp_wait: Duration,
    ) -> ToolResult {
        answer_with(
            ctx,
            args,
            &Outside {
                now: &|| now,
                clamp: &|root_dir, config| clamp_expiries_with_wait(root_dir, config, clamp_wait),
            },
        )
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
            // The instant of the pin's `at` below: capture writes one clock reading into both.
            .field("recorded_at", format_rfc3339(1_000_000))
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

    // ----- What changes while a call waits ------------------------------------------

    use std::sync::atomic::{AtomicI64, Ordering};
    use std::sync::mpsc;

    const OPS: &str = "team/ops";

    /// Replaces a file in one step, as an editor of the root would.
    fn replace_file(path: &Path, bytes: &[u8]) {
        let beside = path.with_extension("new");
        write_private_file(&beside, bytes);
        fs::rename(&beside, path).unwrap();
    }

    /// `exograph.toml` of the test root, with Alex in the team `ops` or out of it.
    fn write_config(root: &Path, alex_in_ops: bool) {
        let text = if alex_in_ops {
            let with =
                testkit::CONFIG.replace("[people.alex]\n", "[people.alex]\nteams = [\"ops\"]\n");
            assert_ne!(with, testkit::CONFIG);
            with
        } else {
            testkit::CONFIG.to_string()
        };
        replace_file(&root.join("exograph.toml"), text.as_bytes());
    }

    fn write_policy(root: &Path, project: &str, scope: &str, seconds: i64, readers: &[&str]) {
        let policy = ObjectBuilder::new()
            .field("project", project)
            .field("scope", scope)
            .field("retention_seconds", seconds)
            .field(
                "readers",
                Value::Array(readers.iter().map(|r| Value::from(*r)).collect()),
            )
            .build();
        replace_file(&root.join("revision-cases.json"), &to_vec(&policy));
    }

    /// A second pin made from the first: another event, a later commit, recorded at `at`.
    /// Writes the pin file and says the line of the manifest for it.
    fn second_pin(store: &Path, first_pin: &[u8], at: i64, expires: i64) -> (String, Value) {
        let mut batch = parse_bytes(first_pin).unwrap();
        let fields = batch.as_object_mut().unwrap();
        fields.insert("commit", 5u64);
        fields.insert("recorded_at", format_rfc3339(at));
        batch.get_mut("events").unwrap().as_array_mut().unwrap()[0]
            .as_object_mut()
            .unwrap()
            .insert("event", hash("event-2"));
        let bytes = to_vec(&batch);
        let id = sha256_hex(&bytes);
        write_private_file(&store.join(&id), &bytes);
        let line = ObjectBuilder::new()
            .field("id", &id)
            .field("at", at)
            .field("expires", expires)
            .field("bytes", bytes.len() as u64)
            .build();
        (hash("event-2"), line)
    }

    /// The manifest of `setup_store` with these pins in place of its own.
    fn head_with(head: &[u8], pins: Vec<Value>) -> Vec<u8> {
        let mut head = parse_bytes(head).unwrap();
        *head.get_mut("pins").unwrap().as_array_mut().unwrap() = pins;
        to_vec(&head)
    }

    /// Runs one call while another thread holds the root write lock, and `during` in
    /// that thread once the call has read the store and turns to the lock. The lock is
    /// let go only when `during` is done, so all of it falls into the call's wait.
    /// Fails when the call did not wait: such a run would show nothing.
    fn answer_across_a_wait(
        ctx: &mut Ctx<'_>,
        args: &Map,
        clock: &AtomicI64,
        during: impl FnOnce() + Send,
    ) -> ToolResult {
        let dir = ctx.root_dir.to_path_buf();
        let (held_tx, held_rx) = mpsc::channel::<()>();
        let (waiting_tx, waiting_rx) = mpsc::channel::<()>();
        let limit = Duration::from_secs(60);
        std::thread::scope(|scope| {
            let holder = scope.spawn(move || {
                let config = Config::load(&dir).unwrap();
                let wstate = exo_write::RootState::new();
                let wcfg = config.write_config();
                let wroot = exo_write::Root::open(&dir, &wcfg, &wstate).unwrap();
                let held = exo_write::WriteLock::acquire_within(&wroot, Duration::ZERO).unwrap();
                held_tx.send(()).unwrap();
                let waited = waiting_rx.recv_timeout(limit).is_ok();
                if waited {
                    during();
                }
                drop(held);
                waited
            });
            held_rx.recv_timeout(limit).unwrap();
            let result = answer_with(
                ctx,
                args,
                &Outside {
                    now: &|| clock.load(Ordering::SeqCst),
                    clamp: &|root_dir, config| {
                        waiting_tx.send(()).unwrap();
                        clamp_expiries_with_wait(root_dir, config, limit)
                    },
                },
            );
            // A call that never turned to the lock leaves the holder waiting for this.
            drop(waiting_tx);
            assert!(
                holder.join().unwrap(),
                "the call did not wait for the write lock"
            );
            result
        })
    }

    fn told(result: ToolResult) -> String {
        match result {
            Ok(answer) => format!("answered {}", exo_json::to_string(&answer)),
            Err(error) => exo_json::to_string(&error.to_json()),
        }
    }

    /// A retention of 60 s is in force when the call starts, so the call must persist the
    /// shorter expiry and waits for a writer. While it waits, the long retention comes
    /// back, a second pin is published, and the caller's grant or team is withdrawn, or
    /// neither. Whoever lost either gets the answer of somebody who never had them; who
    /// kept both gets both cases, with the lifetimes of the retention now in force.
    #[test]
    fn a_grant_or_a_team_withdrawn_during_the_wait_ends_in_the_generic_absence() {
        let root = testkit::root("cases-wait-access");
        write_config(&root.dir, true);
        let config = Config::load(&root.dir).unwrap();
        let project = config.principal.clone();
        let alex = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let blake = exo_access::caller_from_flags(&config.org, "person:blake", None).unwrap();
        let event_1 = setup_store(&root.dir, &project, OPS, &["person:alex"], 1_003_600);
        let store = root.dir.join(STORE);
        let one_pin = fs::read(store.join(HEAD)).unwrap();
        let pin_1 = parse_bytes(&one_pin).unwrap()["pins"][0].clone();
        let pin_1_bytes = fs::read(store.join(pin_1["id"].as_str().unwrap())).unwrap();
        let (event_2, pin_2) = second_pin(&store, &pin_1_bytes, 1_000_020, 1_003_620);
        let two_pins = head_with(&one_pin, vec![pin_1.clone(), pin_2]);
        let mut tools = crate::Tools::new();

        // What somebody without grant and team is told, for each kind of request.
        let outsider = {
            let mut ctx = test_ctx(&mut tools, &root, &config, &blake);
            told(answer_at(&mut ctx, &Map::new(), 1_000_010))
        };
        assert!(outsider.contains("not_found") && outsider.contains(ABSENT_MESSAGE));

        // Cursors of the first pages, issued while all was in order.
        let (case_cursor, list_cursor) = {
            replace_file(&store.join(HEAD), &two_pins);
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let case = ObjectBuilder::new()
                .field("event", &event_1)
                .field("limit", "1")
                .into_map();
            let case_page = answer_at(&mut ctx, &case, 1_000_010).unwrap();
            let list = ObjectBuilder::new().field("limit", "1").into_map();
            let list_page = answer_at(&mut ctx, &list, 1_000_010).unwrap();
            (
                case_page["cursor"].as_str().unwrap().to_string(),
                list_page["cursor"].as_str().unwrap().to_string(),
            )
        };
        let requests = [
            ("list", Map::new()),
            (
                "case",
                ObjectBuilder::new().field("event", &event_1).into_map(),
            ),
            (
                "case page 2",
                ObjectBuilder::new()
                    .field("event", &event_1)
                    .field("limit", "1")
                    .field("cursor", &case_cursor)
                    .into_map(),
            ),
            (
                "list page 2",
                ObjectBuilder::new()
                    .field("limit", "1")
                    .field("cursor", &list_cursor)
                    .into_map(),
            ),
        ];

        for withdrawn in ["nothing", "grant", "team"] {
            for (what, args) in &requests {
                // Before the wait: one pin, Alex with grant and team, retention cut to 60 s.
                write_config(&root.dir, true);
                replace_file(&store.join(HEAD), &one_pin);
                write_policy(&root.dir, &project, OPS, 60, &["person:alex"]);
                let clock = AtomicI64::new(1_000_010);
                let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
                let result = answer_across_a_wait(&mut ctx, args, &clock, || {
                    let readers: &[&str] = if withdrawn == "grant" {
                        &["person:blake"]
                    } else {
                        &["person:alex"]
                    };
                    write_policy(&root.dir, &project, OPS, 3600, readers);
                    replace_file(&store.join(HEAD), &two_pins);
                    if withdrawn == "team" {
                        write_config(&root.dir, false);
                    }
                    clock.store(1_000_030, Ordering::SeqCst);
                });
                let case = format!("{withdrawn} withdrawn, {what}");
                if withdrawn != "nothing" {
                    assert_eq!(told(result), outsider, "{case}");
                    continue;
                }
                // The policy read under the lock is the long one again: nothing was cut.
                assert_eq!(fs::read(store.join(HEAD)).unwrap(), two_pins, "{case}");
                match *what {
                    "list" => {
                        let page = result.unwrap();
                        let listed: Vec<(&str, &str)> = page["cases"]
                            .as_array()
                            .unwrap()
                            .iter()
                            .map(|c| {
                                (
                                    c["event"].as_str().unwrap(),
                                    c["expires_at"].as_str().unwrap(),
                                )
                            })
                            .collect();
                        assert_eq!(
                            listed,
                            vec![
                                (event_1.as_str(), format_rfc3339(1_003_600).as_str()),
                                (event_2.as_str(), format_rfc3339(1_003_620).as_str()),
                            ],
                            "{case}"
                        );
                    }
                    "case" => {
                        let page = result.unwrap();
                        assert_eq!(
                            page["case"]["expires_at"].as_str(),
                            Some(format_rfc3339(1_003_600).as_str()),
                            "{case}"
                        );
                    }
                    // The cursors were issued for this very state, so they still hold.
                    "case page 2" => {
                        let page = result.unwrap();
                        assert_eq!(page["more"].as_bool(), Some(false), "{case}");
                        assert_eq!(
                            page["items"][0]["candidate"]["revision"]["note"].as_str(),
                            Some("music.md"),
                            "{case}"
                        );
                    }
                    _ => {
                        let page = result.unwrap();
                        assert_eq!(page["cases"][0]["event"].as_str(), Some(event_2.as_str()));
                        assert_eq!(page["more"].as_bool(), Some(false), "{case}");
                    }
                }
            }
        }
    }

    /// The route's earlier waits (the upload, a read slot of `/api`, the settling of a
    /// changed `exograph.toml`) end before the reader starts, and the configuration it
    /// is handed was read before them. So is a wait for the lock that ends without it.
    #[test]
    fn access_withdrawn_before_the_reader_starts_or_while_the_lock_stays_taken_is_absent() {
        let root = testkit::root("cases-stale-config");
        write_config(&root.dir, true);
        let handed = Config::load(&root.dir).unwrap();
        let project = handed.principal.clone();
        let alex = exo_access::caller_from_flags(&handed.org, "person:alex", None).unwrap();
        let blake = exo_access::caller_from_flags(&handed.org, "person:blake", None).unwrap();
        let event_1 = setup_store(&root.dir, &project, OPS, &["person:alex"], 1_003_600);
        let mut tools = crate::Tools::new();
        let outsider = {
            let mut ctx = test_ctx(&mut tools, &root, &handed, &blake);
            told(answer_at(&mut ctx, &Map::new(), 1_000_010))
        };
        let requests = [
            Map::new(),
            ObjectBuilder::new().field("event", &event_1).into_map(),
        ];

        // With the team, the configuration handed over and the file agree.
        for args in &requests {
            let mut ctx = test_ctx(&mut tools, &root, &handed, &alex);
            answer_at(&mut ctx, args, 1_000_010).unwrap();
        }
        // The team goes while the request waits for its turn: `handed` still has it.
        write_config(&root.dir, false);
        for args in &requests {
            let mut ctx = test_ctx(&mut tools, &root, &handed, &alex);
            assert_eq!(told(answer_at(&mut ctx, args, 1_000_010)), outsider);
        }
        // A file that cannot be read shows no access either.
        replace_file(&root.dir.join("exograph.toml"), b"schema = ");
        for args in &requests {
            let mut ctx = test_ctx(&mut tools, &root, &handed, &alex);
            assert_eq!(told(answer_at(&mut ctx, args, 1_000_010)), outsider);
        }

        // The wait for the lock ends without the lock. Who kept access is told to try
        // again; who lost it during the wait is not told even that.
        for withdrawn in ["nothing", "grant", "team"] {
            write_config(&root.dir, true);
            write_policy(&root.dir, &project, OPS, 60, &["person:alex"]);
            let waited = std::cell::Cell::new(false);
            let mut ctx = test_ctx(&mut tools, &root, &handed, &alex);
            let result = answer_with(
                &mut ctx,
                &requests[1],
                &Outside {
                    now: &|| 1_000_010,
                    clamp: &|_, _| {
                        waited.set(true);
                        match withdrawn {
                            "grant" => {
                                write_policy(&root.dir, &project, OPS, 60, &["person:blake"])
                            }
                            "team" => write_config(&root.dir, false),
                            _ => {}
                        }
                        Err("another write holds the lock")
                    },
                },
            );
            assert!(waited.get());
            if withdrawn == "nothing" {
                assert_eq!(result.unwrap_err().code, "case_unavailable");
            } else {
                assert_eq!(told(result), outsider, "{withdrawn} withdrawn");
            }
        }
    }

    /// The lock is held across the moment a case expires. The call that waited says
    /// `expired` itself, with a cursor or without, and does not leave it to the next.
    #[test]
    fn an_expiry_that_falls_into_the_wait_is_told_by_the_call_that_waited() {
        let root = testkit::root("cases-wait-expiry");
        let config = Config::load(&root.dir).unwrap();
        let project = config.principal.clone();
        let alex = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let event_1 = setup_store(&root.dir, &project, "org", &["person:alex"], 1_003_600);
        let store = root.dir.join(STORE);
        let long_head = fs::read(store.join(HEAD)).unwrap();
        let mut tools = crate::Tools::new();
        let case = ObjectBuilder::new().field("event", &event_1).into_map();
        let first_page = ObjectBuilder::new()
            .field("event", &event_1)
            .field("limit", "1")
            .into_map();
        let next_page = |cursor: &str| {
            ObjectBuilder::new()
                .field("event", &event_1)
                .field("limit", "1")
                .field("cursor", cursor)
                .into_map()
        };

        // 1. Without a cursor. Retention is cut to 60 s: the case ends at 1_000_060.
        //    The call starts at 1_000_050, and the lock is let go at 1_000_070.
        let long_cursor = {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let page = answer_at(&mut ctx, &first_page, 1_000_050).unwrap();
            page["cursor"].as_str().unwrap().to_string()
        };
        write_policy(&root.dir, &project, "org", 60, &["person:alex"]);
        {
            let clock = AtomicI64::new(1_000_050);
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let result = answer_across_a_wait(&mut ctx, &case, &clock, || {
                clock.store(1_000_070, Ordering::SeqCst);
            });
            assert_eq!(result.unwrap_err().code, "case_expired");
        }
        // The control: no expiry falls into the wait, and the same call answers.
        replace_file(&store.join(HEAD), &long_head);
        {
            let clock = AtomicI64::new(1_000_050);
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let result = answer_across_a_wait(&mut ctx, &case, &clock, || {
                clock.store(1_000_055, Ordering::SeqCst);
            });
            assert_eq!(
                result.unwrap()["case"]["expires_at"].as_str(),
                Some(format_rfc3339(1_000_060).as_str())
            );
        }

        // 2. With the cursor of a page read under the long retention.
        replace_file(&store.join(HEAD), &long_head);
        {
            let clock = AtomicI64::new(1_000_050);
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let result = answer_across_a_wait(&mut ctx, &next_page(&long_cursor), &clock, || {
                clock.store(1_000_070, Ordering::SeqCst);
            });
            assert_eq!(result.unwrap_err().code, "case_expired");
        }

        // 3. With a cursor whose case is gone from the store when the wait ends: only the
        //    cursor's own expiry and the time are left to tell `expired` from `unavailable`.
        //    The first pin is stored with its short lifetime, so its cursor says 1_000_060.
        let mut short_pin = parse_bytes(&long_head).unwrap()["pins"][0].clone();
        short_pin
            .as_object_mut()
            .unwrap()
            .insert("expires", 1_000_060i64);
        let pin_1_bytes = fs::read(store.join(short_pin["id"].as_str().unwrap())).unwrap();
        replace_file(
            &store.join(HEAD),
            &head_with(&long_head, vec![short_pin.clone()]),
        );
        let short_cursor = {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let page = answer_at(&mut ctx, &first_page, 1_000_050).unwrap();
            page["cursor"].as_str().unwrap().to_string()
        };
        // A second pin that still has the long lifetime makes the next call wait.
        let (_, pin_2) = second_pin(&store, &pin_1_bytes, 1_000_020, 1_003_620);
        let waiting_head = head_with(&long_head, vec![short_pin, pin_2]);
        for (released_at, code) in [(1_000_070, "case_expired"), (1_000_055, "case_unavailable")] {
            replace_file(&store.join(HEAD), &waiting_head);
            let clock = AtomicI64::new(1_000_050);
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let result = answer_across_a_wait(&mut ctx, &next_page(&short_cursor), &clock, || {
                // Maintenance removed every pin meanwhile.
                replace_file(&store.join(HEAD), &head_with(&long_head, Vec::new()));
                clock.store(released_at, Ordering::SeqCst);
            });
            assert_eq!(result.unwrap_err().code, code, "released at {released_at}");
        }
    }

    // ----- What a manifest may claim -------------------------------------------------

    /// A manifest line is not covered by the pin's digest. Its declared size counts
    /// whatever else is wrong with it, and its `at` must be the instant the batch itself
    /// was recorded at, or the pin has no lifetime to go by.
    #[test]
    fn a_manifest_line_cannot_hide_its_bytes_or_move_its_time() {
        let root = testkit::root("cases-manifest-claims");
        let config = Config::load(&root.dir).unwrap();
        let project = config.principal.clone();
        let alex = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let event_1 = setup_store(&root.dir, &project, "org", &["person:alex"], 1_003_600);
        let store = root.dir.join(STORE);
        let good_head = fs::read(store.join(HEAD)).unwrap();
        let pin_1 = parse_bytes(&good_head).unwrap()["pins"][0].clone();
        let mut tools = crate::Tools::new();
        let case = ObjectBuilder::new().field("event", &event_1).into_map();
        let mut codes = |head: &[u8], now: i64| -> (String, String) {
            replace_file(&store.join(HEAD), head);
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let code = |result: ToolResult| match result {
                Ok(answer) => answer["status"].as_str().unwrap().to_string(),
                Err(error) => error.code.to_string(),
            };
            (
                code(answer_at(&mut ctx, &Map::new(), now)),
                code(answer_at(&mut ctx, &case, now)),
            )
        };
        let complete = ("complete".to_string(), "complete".to_string());
        let unavailable = (
            "case_unavailable".to_string(),
            "case_unavailable".to_string(),
        );
        assert_eq!(codes(&good_head, 1_000_100), complete);

        // The healthy pin beside a line that declares 33 MiB. The line is set aside for
        // its id or its lifetime, and its bytes count all the same.
        let line = |id: Value, at: i64, expires: i64, bytes: u64| {
            ObjectBuilder::new()
                .field("id", id)
                .field("at", at)
                .field("expires", expires)
                .field("bytes", bytes)
                .build()
        };
        let big = 33u64 << 20;
        for (what, extra) in [
            ("no id", line(Value::Null, 1_000_000, 1_003_600, big)),
            (
                "an id that is no digest",
                line(Value::from("../head.json"), 1_000_000, 1_003_600, big),
            ),
            (
                "ends before it starts",
                line(Value::from(hash("big")), 1_000_000, 999_999, big),
            ),
            (
                "ends as it starts",
                line(Value::from(hash("big")), 1_000_000, 1_000_000, big),
            ),
            (
                "no times",
                ObjectBuilder::new()
                    .field("id", hash("big"))
                    .field("bytes", big)
                    .build(),
            ),
        ] {
            let head = head_with(&good_head, vec![pin_1.clone(), extra.clone()]);
            assert_eq!(codes(&head, 1_000_100), unavailable, "{what}");
            // The control: the same line within the bound is one damaged pin beside a
            // healthy one, which the list says and the healthy case does not suffer from.
            let mut small = extra;
            small.as_object_mut().unwrap().insert("bytes", 16u64);
            let head = head_with(&good_head, vec![pin_1.clone(), small]);
            assert_eq!(
                codes(&head, 1_000_100),
                ("incomplete".to_string(), "complete".to_string()),
                "{what}"
            );
        }

        // The pin was recorded at 1_000_000 and ends at 1_003_600. A manifest that moves
        // `at` (and with it the end) is refused at every time, before and after the true
        // end, and so is one that moves `at` back.
        for (at, expires) in [
            (1_003_000i64, 1_006_600i64),
            (1_000_001, 1_003_601),
            (999_000, 1_002_600),
        ] {
            let mut moved = pin_1.clone();
            let fields = moved.as_object_mut().unwrap();
            fields.insert("at", at);
            fields.insert("expires", expires);
            let head = head_with(&good_head, vec![moved]);
            for now in [1_000_100, 1_004_000, 1_007_000] {
                assert_eq!(codes(&head, now), unavailable, "at {at}, now {now}");
            }
        }
        // The end alone cannot be moved past the retention either: it counts from `at`.
        let mut longer = pin_1.clone();
        longer
            .as_object_mut()
            .unwrap()
            .insert("expires", 1_009_000i64);
        let head = head_with(&good_head, vec![longer]);
        replace_file(&store.join(HEAD), &head);
        let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
        assert_eq!(
            answer_at(&mut ctx, &case, 1_004_000).unwrap_err().code,
            "case_expired"
        );
    }

    /// A batch that lists one write twice is no evidence of an order: its case is
    /// unavailable, not served in whichever order the last entry gives.
    #[test]
    fn a_pin_whose_batch_lists_a_write_twice_is_unavailable() {
        let root = testkit::root("cases-write-twice");
        let config = Config::load(&root.dir).unwrap();
        let project = config.principal.clone();
        let alex = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let event_1 = setup_store(&root.dir, &project, "org", &["person:alex"], 1_003_600);
        let store = root.dir.join(STORE);
        let good_head = fs::read(store.join(HEAD)).unwrap();
        let pin_1 = parse_bytes(&good_head).unwrap()["pins"][0].clone();
        let pin_1_bytes = fs::read(store.join(pin_1["id"].as_str().unwrap())).unwrap();
        let mut tools = crate::Tools::new();
        let case = ObjectBuilder::new().field("event", &event_1).into_map();

        // The decisions were written by `w2` (seating) and `w3` (music), in that order.
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let page = answer_at(&mut ctx, &case, 1_000_100).unwrap();
            let notes: Vec<&str> = page["items"]
                .as_array()
                .unwrap()
                .iter()
                .map(|item| item["candidate"]["revision"]["note"].as_str().unwrap())
                .collect();
            assert_eq!(notes, vec!["seating.md", "music.md"]);
        }
        // The same batch, with `w2` once more at the order 4: every order is distinct,
        // and `through` is the highest of them.
        let mut batch = parse_bytes(&pin_1_bytes).unwrap();
        batch.as_object_mut().unwrap().insert("commit", 5u64);
        let before = batch.get_mut("before").unwrap().as_object_mut().unwrap();
        before.insert("through", 4u64);
        let mut writes = before.get("writes").unwrap().as_array().unwrap().to_vec();
        writes.push(
            ObjectBuilder::new()
                .field("write", "w2")
                .field("order", 4)
                .field("log_time", "2026-06-01T00:00:03Z")
                .build(),
        );
        before.insert("writes", Value::Array(writes));
        let bytes = to_vec(&batch);
        let id = sha256_hex(&bytes);
        write_private_file(&store.join(&id), &bytes);
        let mut twice = pin_1.clone();
        let fields = twice.as_object_mut().unwrap();
        fields.insert("id", &id);
        fields.insert("bytes", bytes.len() as u64);
        replace_file(&store.join(HEAD), &head_with(&good_head, vec![twice]));
        let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
        for args in [&Map::new(), &case] {
            assert_eq!(
                answer_at(&mut ctx, args, 1_000_100).unwrap_err().code,
                "case_unavailable"
            );
        }
    }

    // ----- A page of exactly the answer limit ----------------------------------------

    /// One candidate whose page, with the cursor it really carries, is exactly
    /// `ANSWER_MAX_BYTES` long. It is served whole, with every path, whether the case has
    /// 9 candidates or 10 or 100: the cursor of the next page says 1, not their number.
    #[test]
    fn a_page_of_exactly_the_limit_keeps_every_path_whatever_the_candidate_count() {
        let root = testkit::root("cases-exact-page");
        let config = Config::load(&root.dir).unwrap();
        let project = config.principal.clone();
        let alex = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let event_1 = setup_store(&root.dir, &project, "org", &["person:alex"], 1_003_600);
        let policy = read_policy(&root.dir, &project).unwrap().unwrap();
        let reach = exo_access::reach(&config.org, &alex.chain).unwrap();
        let loaded = load_store(&root.dir, &project, &policy, 1_000_100).unwrap();
        let perms = perms_digest(&policy, &reach);
        let (meta, batch, ev) = match &loaded.pins[0] {
            LoadedPin::Active { meta, batch } => (meta, batch.as_ref(), &batch.events[0]),
            _ => panic!("expected active pin"),
        };
        let binding = cursor_binding("cases-read", &project, "org", &event_1, 1, &alex);
        let snap = sha256_hex_prefix(b"exact-page", 32);
        let hop = |kind: String| PathHop {
            from_note: 1,
            from_line: 5,
            from_line_id: Some("bbbbbbbbbbbb".to_string()),
            kind,
            target: Target::Line(0, 5),
            to_line_id: Some("aaaaaaaaaaaa".to_string()),
        };
        let candidate = |paths: Vec<Vec<PathHop>>| CandidateItem {
            note: 1,
            line: 5,
            line_id: "bbbbbbbbbbbb".to_string(),
            reason: "decision",
            observed: Some("2026-06-01".to_string()),
            from: Some("2026-06-01".to_string()),
            to: None,
            paths,
            paths_truncated: false,
            path_limit_hit: false,
        };
        let page = |item: &CandidateItem, total: usize, max_bytes: usize| {
            format_case_page(
                &project,
                "org",
                &alex,
                &perms,
                &binding,
                &snap,
                meta,
                batch,
                ev,
                std::slice::from_ref(item),
                false,
                0,
                total,
                false,
                false,
                max_bytes,
            )
            .unwrap()
        };

        for total in [2usize, 9, 10, 11, 99, 100, 101] {
            // 51 paths of 8 hops; then the last path's last kind is made as long as it
            // takes for the whole page to be exactly the limit.
            let mut paths = vec![vec![hop("mentions".to_string()); 8]; 51];
            let unpadded = json_len(&page(&candidate(paths.clone()), total, usize::MAX));
            assert!(unpadded < ANSWER_MAX_BYTES, "{unpadded}");
            let pad = ANSWER_MAX_BYTES - unpadded;
            paths[50][7] = hop(format!("mentions{}", "s".repeat(pad)));
            let item = candidate(paths);
            let roomy = page(&item, total, usize::MAX);
            assert_eq!(json_len(&roomy), ANSWER_MAX_BYTES, "{total} candidates");

            let exact = page(&item, total, ANSWER_MAX_BYTES);
            assert_eq!(exact, roomy, "{total} candidates");
            assert_eq!(exact["items"][0]["paths"].as_array().unwrap().len(), 51);
            assert_eq!(exact["status"].as_str(), Some("partial"));
            assert!(exact.get("cut").is_none() && exact.get("incomplete_reasons").is_none());
            let next = decode_cursor(exact["cursor"].as_str().unwrap()).unwrap();
            assert_eq!(next.offset, 1);

            // One byte less, and the last path no longer fits: the page says so.
            let short = page(&item, total, ANSWER_MAX_BYTES - 1);
            assert_eq!(short["cut"].as_bool(), Some(true), "{total} candidates");
            assert!(json_len(&short) < ANSWER_MAX_BYTES);
            assert_eq!(short["items"][0]["paths"].as_array().unwrap().len(), 50);
        }

        // The same at an offset whose cursor is longer than the first page's, and for a
        // candidate whose own path limit puts a flag into that cursor.
        for (start, limit_hit) in [(9usize, false), (99, false), (0, true), (99, true)] {
            let total = 200;
            let sized = |item: &CandidateItem, max_bytes: usize| {
                format_case_page(
                    &project,
                    "org",
                    &alex,
                    &perms,
                    &binding,
                    &snap,
                    meta,
                    batch,
                    ev,
                    std::slice::from_ref(item),
                    false,
                    start,
                    total,
                    false,
                    false,
                    max_bytes,
                )
                .unwrap()
            };
            let with_flag = |paths: Vec<Vec<PathHop>>| {
                let mut item = candidate(paths);
                item.paths_truncated = limit_hit;
                item.path_limit_hit = limit_hit;
                item
            };
            let mut paths = vec![vec![hop("mentions".to_string()); 8]; 51];
            let unpadded = json_len(&sized(&with_flag(paths.clone()), usize::MAX));
            let pad = ANSWER_MAX_BYTES - unpadded;
            paths[50][7] = hop(format!("mentions{}", "s".repeat(pad)));
            let item = with_flag(paths);
            let roomy = sized(&item, usize::MAX);
            assert_eq!(json_len(&roomy), ANSWER_MAX_BYTES);
            let exact = sized(&item, ANSWER_MAX_BYTES);
            assert_eq!(exact, roomy, "from {start}, path limit {limit_hit}");
            assert!(exact.get("cut").is_none());
            assert_eq!(exact["items"][0]["paths"].as_array().unwrap().len(), 51);
            let next = decode_cursor(exact["cursor"].as_str().unwrap()).unwrap();
            assert_eq!((next.offset, next.prior_truncated), (start + 1, limit_hit));
        }
    }

    // ----- An expiry that was told stays told ----------------------------------------

    fn append(
        tools: &mut crate::Tools,
        root: &testkit::TestRoot,
        config: &Config,
        caller: &Caller,
        args: Map,
    ) -> Value {
        tools
            .run(
                "note_append",
                &args,
                &args,
                Some(caller),
                None,
                &root.dir,
                config,
            )
            .unwrap()
            .unwrap()
    }

    fn observation(category: &str, text: &str) -> Value {
        Value::Array(vec![
            ObjectBuilder::new()
                .field("category", category)
                .field("text", text)
                .field("provenance", "stated")
                .field("unsourced", "test")
                .build(),
        ])
    }

    /// Real writes leave a case and, as after a publication that did not get through, a
    /// logged write whose manifest is still pending. Retention is cut, and the first
    /// attempt to persist the shorter expiry cannot write the pending manifest. The
    /// reader says `unavailable`, then `expired` once both manifests are written, and
    /// `expired` again after retention is raised and maintenance has published the
    /// pending manifest: the pin does not come back with its old lifetime.
    #[test]
    fn an_expiry_told_once_outlasts_the_recovery_of_a_pending_write() {
        let root = testkit::root("cases-pending-expiry");
        let config = Config::load(&root.dir).unwrap();
        let project = config.principal.clone();
        let alex = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        write_policy(&root.dir, &project, "org", 3600, &["person:alex"]);
        crate::sync::sync_vault(&root.dir, &config).unwrap();
        let mut tools = crate::Tools::new();

        let fact = append(
            &mut tools,
            &root,
            &config,
            &alex,
            ObjectBuilder::new()
                .field("vault", "org")
                .field("note", "capacity.md")
                .field("title", "Capacity")
                .field("observations", observation("fact", "The hall seats 80."))
                .into_map(),
        );
        let line_id = fact["written"][0]["line_id"].as_str().unwrap();
        append(
            &mut tools,
            &root,
            &config,
            &alex,
            ObjectBuilder::new()
                .field("vault", "org")
                .field("note", "capacity.md")
                .field("expected_checksum", fact["checksum"].as_str().unwrap())
                .field(
                    "observations",
                    observation(
                        "supersedes",
                        &format!("The hall seats 60. Replaces [[Capacity#^{line_id}]]"),
                    ),
                )
                .into_map(),
        );
        let store = root.dir.join(STORE);
        let committed = fs::read(store.join(HEAD)).unwrap();
        let pin = parse_bytes(&committed).unwrap()["pins"][0].clone();
        let at = pin["at"].as_i64().unwrap();
        assert_eq!(pin["expires"].as_i64(), Some(at + 3600));
        // One more write. Its manifest is put back to pending, with the one before it
        // committed: the state in which the rename of `next.json` did not happen.
        append(
            &mut tools,
            &root,
            &config,
            &alex,
            ObjectBuilder::new()
                .field("vault", "org")
                .field("note", "music.md")
                .field("title", "Music")
                .field("observations", observation("decision", "Book a quartet."))
                .into_map(),
        );
        let pending = fs::read(store.join(HEAD)).unwrap();
        assert_ne!(pending, committed);
        assert_eq!(parse_bytes(&pending).unwrap()["pins"][0], pin);
        assert!(!store.join("next.json").exists());
        write_private_file(&store.join("next.json"), &pending);
        replace_file(&store.join(HEAD), &committed);

        let event = {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let listed = answer_at(&mut ctx, &Map::new(), at + 61).unwrap();
            assert_eq!(listed["cases"].as_array().unwrap().len(), 1);
            listed["cases"][0]["event"].as_str().unwrap().to_string()
        };
        let case = ObjectBuilder::new().field("event", &event).into_map();
        let expiry_in = |file: &str| {
            parse_bytes(&fs::read(store.join(file)).unwrap()).unwrap()["pins"][0]["expires"]
                .as_i64()
        };

        // Retention is cut to 60 s, and the case is looked up 61 s after it was recorded.
        write_policy(&root.dir, &project, "org", 60, &["person:alex"]);
        let failed = std::cell::Cell::new(0);
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            let result = answer_with(
                &mut ctx,
                &case,
                &Outside {
                    now: &|| at + 61,
                    clamp: &|root_dir, config| {
                        crate::capture::clamp_expiries_saving(
                            root_dir,
                            config,
                            CLAMP_WAIT,
                            &mut |path, bytes| {
                                if path.ends_with("next.json") {
                                    failed.set(failed.get() + 1);
                                    return Err("the pending manifest cannot be written");
                                }
                                replace_file(path, bytes);
                                Ok(())
                            },
                        )
                    },
                },
            );
            assert_eq!(result.unwrap_err().code, "case_unavailable");
        }
        assert_eq!(failed.get(), 1);
        // Nothing was told, and nothing may be half done that a later call would not redo.
        assert_eq!(expiry_in("next.json"), Some(at + 3600));
        assert_eq!(expiry_in(HEAD), Some(at + 3600));
        {
            let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
            assert_eq!(
                answer_at(&mut ctx, &case, at + 61).unwrap_err().code,
                "case_expired"
            );
        }
        assert_eq!(expiry_in("next.json"), Some(at + 60));
        assert_eq!(expiry_in(HEAD), Some(at + 60));

        // Retention is raised again, and maintenance recovers the logged write.
        write_policy(&root.dir, &project, "org", 3600, &["person:alex"]);
        crate::capture::maintain(&root.dir, &config, true).unwrap();
        assert!(
            !store.join("next.json").exists(),
            "the write was not recovered"
        );
        let recovered = parse_bytes(&fs::read(store.join(HEAD)).unwrap()).unwrap();
        assert_eq!(recovered["write"], parse_bytes(&pending).unwrap()["write"]);
        assert_eq!(expiry_in(HEAD), Some(at + 60));
        let mut ctx = test_ctx(&mut tools, &root, &config, &alex);
        assert_eq!(
            answer_at(&mut ctx, &case, at + 61).unwrap_err().code,
            "case_expired"
        );
        assert!(
            store.join(GAP).symlink_metadata().is_err(),
            "a gap was marked"
        );
    }
}
