//! Optional correction cases. The observer runs under the root write lock, before
//! the write log and after the durable note replacement. Only head.json publishes
//! pins. next.json is a prospective head, never an answer to a reader.
mod graph;

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::time::Duration;

use exo_access::{Chain, OsRandom, VaultId};
use exo_hash::{Sha256, hex_encode, is_lower_hex, note_checksum, sha256_hex};
use exo_json::{ObjectBuilder, Value, parse_bytes, to_vec};
use exo_write::append::Observer;
use exo_write::core::Plan;
use exo_write::fsio::{
    create_private_dir, is_temp_name_of, sync_dir, walk_notes_within, write_atomically,
};
use exo_write::{AppendRequest, Clock, Root, RootState, UtcClock, WriteLock};

use crate::indexer::log_stderr;

type Result<T> = std::result::Result<T, &'static str>;
const POLICY: &str = "revision-cases.json";
pub(crate) const STORE: &str = ".revision-cases";
pub(crate) const FORMAT: &str = "EXOCASE1";
pub(crate) const GAP: &str = "gap";
pub(crate) const HEAD: &str = "head.json";
const NEXT: &str = "next.json";
const IO: &str = "revision case gap: private storage unavailable";
const VAULT: &str = "revision case gap: vault scan failed";
const INVALID: &str = "revision case gap: invalid project policy";
const MISSING: &str = "revision case gap: missing or damaged boundary";
const EXTERNAL: &str = "revision case gap: external change or missed write";
const LIMIT: &str = "revision case gap: capture limit exceeded";
const INTERRUPTED: &str = "revision case gap: interrupted or abandoned write";
const NO_TARGET: &str = "revision case gap: supersession without a line target";
const PENDING_PUB: &str = "revision case gap: publication pending recovery";
const LOCK_SKIPPED: &str = "revision case gap: maintenance skipped, write lock unavailable";
pub(super) const UNRESOLVED: &str = "revision case gap: unresolved supersession";

pub(crate) const KNOWN_GAPS: &[&str] = &[
    IO,
    VAULT,
    INVALID,
    MISSING,
    EXTERNAL,
    LIMIT,
    INTERRUPTED,
    NO_TARGET,
    PENDING_PUB,
    LOCK_SKIPPED,
    UNRESOLVED,
];
pub(crate) const MAX_BYTES: u64 = 8 << 20;
pub(crate) const MAX_PINS: usize = 128;
pub(crate) const MAX_RETAINED: u64 = 32 << 20;

pub(crate) fn read_private(path: &Path, limit: u64) -> Result<Option<Vec<u8>>> {
    match fs::symlink_metadata(path) {
        Ok(m) if m.is_file() && m.len() > limit => Err(LIMIT),
        Ok(m) if m.is_file() => fs::read(path).map(Some).map_err(|_| IO),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        _ => Err(IO),
    }
}

fn read(path: &Path, limit: u64) -> Result<Option<Vec<u8>>> {
    read_private(path, limit)
}

pub(crate) fn save(path: &Path, bytes: &[u8]) -> Result<()> {
    write_atomically(path, bytes, "author", &mut OsRandom).map_err(|_| IO)
}

pub(crate) struct Policy {
    pub(crate) scope: VaultId,
    pub(crate) seconds: i64,
    pub(crate) readers: Vec<Chain>,
    pub(crate) reviewers: Vec<Chain>,
}

impl Policy {
    pub(crate) fn allows_read(&self, chain: &Chain) -> bool {
        for granted in &self.readers {
            if granted == chain {
                return true;
            }
        }
        false
    }
}

pub(crate) fn read_policy(root_dir: &Path, principal: &str) -> Result<Option<Policy>> {
    let Some(bytes) = read(&root_dir.join(POLICY), 4096).map_err(|_| INVALID)? else {
        return Ok(None);
    };
    let v = parse_bytes(&bytes).map_err(|_| INVALID)?;
    let obj = v.as_object().ok_or(INVALID)?;
    let expected_len =
        3 + usize::from(obj.get("readers").is_some()) + usize::from(obj.get("reviewers").is_some());
    if obj.len() != expected_len || v["project"].as_str() != Some(principal) {
        return Err(INVALID);
    }
    let scope = VaultId::parse(v["scope"].as_str().ok_or(INVALID)?).map_err(|_| INVALID)?;
    let seconds = v["retention_seconds"].as_i64().ok_or(INVALID)?;
    if !(1..=31_536_000).contains(&seconds) {
        return Err(INVALID);
    }
    Ok(Some(Policy {
        scope,
        seconds,
        readers: grants(obj, "readers")?,
        reviewers: grants(obj, "reviewers")?,
    }))
}

fn grants(obj: &exo_json::Map, key: &str) -> Result<Vec<Chain>> {
    let mut chains = Vec::new();
    if let Some(raw) = obj.get(key) {
        let list = raw.as_array().ok_or(INVALID)?;
        for entry in list {
            let text = entry.as_str().ok_or(INVALID)?;
            let chain = Chain::parse(text).map_err(|_| INVALID)?;
            if chain.to_string() != text || chains.contains(&chain) {
                return Err(INVALID);
            }
            chains.push(chain);
        }
    }
    Ok(chains)
}

fn policy(root: &Root<'_>) -> Result<Option<Policy>> {
    read_policy(root.dir(), root.config.principal.as_str())
}

fn private_dir(root: &Root<'_>, create: bool) -> Result<Option<PathBuf>> {
    let dir = root.dir().join(STORE);
    match fs::symlink_metadata(&dir) {
        Ok(m) if m.is_dir() && m.permissions().mode() & 0o077 == 0 => {
            // A coincidentally named private directory belongs to its owner.
            // Never sweep it, even on opt-out, without our format marker.
            if read(&dir.join("format"), 16)?.as_deref() == Some(FORMAT.as_bytes()) {
                return Ok(Some(dir));
            }
            // A crash during initialization can leave only a marker temp.
            if !create
                || !fs::read_dir(&dir).map_err(|_| IO)?.all(|entry| {
                    entry.is_ok_and(|e| is_temp_name_of(&e.file_name().to_string_lossy(), "format"))
                })
            {
                return Err(IO);
            }
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            if !create {
                return Ok(None);
            }
            create_private_dir(&dir).map_err(|_| IO)?;
        }
        _ => return Err(IO),
    }
    save(&dir.join("format"), FORMAT.as_bytes())?;
    sync_dir(root.dir()).map_err(|_| IO)?;
    Ok(Some(dir))
}

// Sticky until purge. Even the loss of a whole boundary must not look
// like a complete, empty result. Keep only a fixed diagnostic, no user data.
fn mark(root: &Root<'_>, reason: &'static str) -> Result<()> {
    if let Some(dir) = private_dir(root, false)? {
        let path = dir.join(GAP);
        if read(&path, 256)?.as_deref() != Some(reason.as_bytes()) {
            save(&path, reason.as_bytes())?;
        }
    }
    Ok(())
}

fn gap(root: &Root<'_>, reason: &'static str) {
    log_stderr(reason);
    if mark(root, reason).is_err() {
        log_stderr(IO);
    }
}

type Notes = BTreeMap<String, Vec<u8>>;

fn notes(root: &Root<'_>) -> Result<Notes> {
    let walk = walk_notes_within(&root.vault_dir(), 4096);
    if walk.truncated {
        return Err(LIMIT);
    }
    if walk.unreadable != walk.invalid_names || walk.internal_link {
        return Err(VAULT);
    }
    let mut notes = Notes::new();
    let mut left = MAX_BYTES;
    for file in walk.files {
        let bytes = read(&file.abs, left)
            .map_err(|reason| if reason == LIMIT { LIMIT } else { VAULT })?
            .ok_or(VAULT)?;
        left = left.checked_sub(bytes.len() as u64).ok_or(LIMIT)?;
        notes.insert(file.rel, bytes);
    }
    Ok(notes)
}

// Review access checks the same bounded version chain as maintenance, even on
// a server without the indexer lease. Keep current checksums separate for writes.
pub(crate) fn review_versions(
    root: &Root<'_>,
) -> Result<(BTreeMap<String, String>, graph::Versions)> {
    let files = notes(root)?;
    let versions = graph::versions(root, &files)?;
    let mut current = BTreeMap::new();
    for (path, bytes) in files {
        current.insert(path, note_checksum(&bytes));
    }
    Ok((current, versions))
}

// Detect a missing commit or unsupported edit, including deletion of a note
// other than the one being corrected. Never use this digest to rebuild a case.
fn fingerprint(notes: &Notes) -> String {
    let mut hash = Sha256::new();
    for (path, bytes) in notes {
        hash.update(path.as_bytes());
        hash.update(&[0]);
        hash.update(&exo_hash::sha256(bytes));
    }
    hex_encode(&hash.finalize())
}

fn publish(dir: &Path) -> Result<()> {
    fs::rename(dir.join(NEXT), dir.join(HEAD)).map_err(|_| IO)?;
    sync_dir(dir).map_err(|_| IO)
}

pub(crate) fn pin_name(name: &str) -> bool {
    name.len() == 64 && is_lower_hex(name)
}

pub(crate) const REVIEW_PREFIX: &str = "reviews-";

fn review_pin(name: &str) -> Option<&str> {
    name.strip_prefix(REVIEW_PREFIX).filter(|id| pin_name(id))
}

// Sweep only files owned by this format, including a crash before next.json.
// No path from a manifest is used as a file name without validation.
fn sweep(dir: &Path, keep: &BTreeSet<String>) -> Result<()> {
    let mut changed = false;
    for entry in fs::read_dir(dir).map_err(|_| IO)? {
        let entry = entry.map_err(|_| IO)?;
        let name = entry.file_name().into_string().map_err(|_| IO)?;
        let stem = name
            .strip_prefix('.')
            .and_then(|s| s.split_once('.'))
            .map(|p| p.0);
        let temp = stem
            .is_some_and(|s| (pin_name(s) || review_pin(s).is_some()) && is_temp_name_of(&name, s))
            || is_temp_name_of(&name, HEAD)
            || is_temp_name_of(&name, NEXT)
            || is_temp_name_of(&name, "format")
            || is_temp_name_of(&name, GAP);
        if temp
            || (name == NEXT && !keep.contains(NEXT))
            || (pin_name(&name) && !keep.contains(&name))
            || review_pin(&name).is_some_and(|id| !keep.contains(id))
        {
            fs::remove_file(entry.path()).map_err(|_| IO)?;
            changed = true;
        }
    }
    if changed {
        sync_dir(dir).map_err(|_| IO)?;
    }
    Ok(())
}

fn purge(dir: &Path) -> Result<()> {
    for file in [HEAD, GAP] {
        match fs::remove_file(dir.join(file)) {
            Ok(()) => sync_dir(dir).map_err(|_| IO)?,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(_) => return Err(IO),
        }
    }
    sweep(dir, &BTreeSet::new())
}

fn manifest(root: &Root<'_>, hash: &str, order: u64, pins: Vec<Value>) -> Value {
    ObjectBuilder::new()
        .field("version", 1)
        .field("project", &root.config.principal)
        .field("scope", root.vault_id().to_string())
        .field("head", hash)
        .field("order", order)
        .field("pins", pins)
        .build()
}

fn load(root: &Root<'_>, path: &Path) -> Result<Option<Value>> {
    let Some(bytes) = read(path, 65536)? else {
        return Ok(None);
    };
    let v = parse_bytes(&bytes).map_err(|_| MISSING)?;
    if v["version"].as_u64() != Some(1)
        || v["project"].as_str() != Some(&root.config.principal)
        || v["scope"].as_str() != Some(&root.vault_id().to_string())
        || v["order"].as_u64().is_none()
        || v["pins"].as_array().ok_or(MISSING)?.len() > MAX_PINS
    {
        return Err(MISSING);
    }
    Ok(Some(v))
}

// Scans or policy parsing can fail independently of the private store.
// Still enforce stored expiry, including on an unpublished batch. Leave
// identity and the pending write intact for a later successful recovery.
fn expire(dir: &Path, now: i64, seconds: Option<i64>) -> Result<()> {
    expire_saving(dir, now, seconds, &mut save)
}

/// [`expire`], writing each manifest with `save`. The pending manifest comes first, as
/// in [`clamp_expiries_saving`] and for its reason: recovery may publish it over the
/// committed one, so it is never the one left with the longer lifetime.
fn expire_saving(
    dir: &Path,
    now: i64,
    seconds: Option<i64>,
    save: &mut dyn FnMut(&Path, &[u8]) -> Result<()>,
) -> Result<()> {
    let mut keep = BTreeSet::new();
    for file in [NEXT, HEAD] {
        let path = dir.join(file);
        let Some(bytes) = read(&path, 65536)? else {
            continue;
        };
        let mut v = parse_bytes(&bytes).ok();
        let Some(pins) = v
            .as_mut()
            .and_then(|v| v.get_mut("pins"))
            .and_then(Value::as_array_mut)
        else {
            // Without references or expiry, nothing unique to this broken
            // manifest can safely be kept. Preserve the other manifest.
            fs::remove_file(path).map_err(|_| IO)?;
            sync_dir(dir).map_err(|_| IO)?;
            continue;
        };
        let mut retained = Vec::new();
        for pin in pins.iter() {
            let (Some(id), Ok((at, expires, size))) = (pin["id"].as_str(), lifetime(pin, seconds))
            else {
                continue;
            };
            if pin_name(id) && now < expires {
                keep.insert(id.to_string());
                retained.push(pin_ref(id, at, expires, size));
            }
        }
        if file == NEXT && retained.is_empty() {
            // No unexpired case depends on the unverified write any more.
            // Let sweep remove it even if the journal stays over budget.
            continue;
        }
        if *pins != retained {
            *pins = retained;
            save(&path, &to_vec(v.as_ref().ok_or(MISSING)?))?;
        }
        keep.insert(file.to_string());
    }
    sweep(dir, &keep)
}

pub(crate) fn lifetime(pin: &Value, seconds: Option<i64>) -> Result<(i64, i64, u64)> {
    let at = pin["at"].as_i64().ok_or(MISSING)?;
    let mut expires = pin["expires"].as_i64().ok_or(MISSING)?;
    if expires <= at {
        return Err(MISSING);
    }
    if let Some(seconds) = seconds {
        expires = expires.min(at.saturating_add(seconds));
    }
    Ok((at, expires, pin["bytes"].as_u64().ok_or(MISSING)?))
}

// Reconcile before every subsequent scoped append, even an ordinary one.
// A spent log order alone does not establish that the note landed.
fn recover(
    root: &Root<'_>,
    dir: &Path,
    files: &Notes,
    seconds: i64,
    now: i64,
    verify: bool,
) -> Result<Vec<Value>> {
    let current = fingerprint(files);
    let head = dir.join(HEAD);
    if let Some(next) = load(root, &dir.join(NEXT))? {
        if next["head"].as_str() == Some(&current)
            && graph::logged(
                root,
                next["order"].as_u64().ok_or(MISSING)?,
                next["write"].as_str().ok_or(MISSING)?,
            )?
        {
            publish(dir)?;
        } else {
            gap(root, INTERRUPTED);
        }
    }
    let mut pins = Vec::new();
    let mut keep = BTreeSet::new();
    let mut remaining = MAX_RETAINED;
    let mut order = 0;
    let old = load(root, &head)?;
    if let Some(v) = &old {
        let previous = v["pins"].as_array().ok_or(MISSING)?;
        let versions = if v["head"].as_str() == Some(&current) {
            order = v["order"].as_u64().ok_or(MISSING)?;
            None
        } else {
            let versions = if previous.is_empty() {
                None
            } else {
                Some(graph::versions(root, files)?)
            };
            gap(root, EXTERNAL);
            versions
        };
        for pin in previous {
            let id = pin["id"].as_str().filter(|s| pin_name(s)).ok_or(MISSING)?;
            let (at, expires, size) = lifetime(pin, Some(seconds))?;
            if now >= expires {
                continue;
            }
            let path = dir.join(id);
            remaining = remaining.checked_sub(size).ok_or(LIMIT)?;
            if verify || versions.is_some() {
                let Some(bytes) = read(&path, MAX_BYTES)?
                    .filter(|b| b.len() as u64 == size && sha256_hex(b) == id)
                else {
                    gap(root, MISSING);
                    continue;
                };
                if let Some(versions) = &versions {
                    if !graph::present(&parse_bytes(&bytes).map_err(|_| MISSING)?, versions)? {
                        continue;
                    }
                }
            } else {
                match fs::symlink_metadata(path) {
                    Ok(m) if m.is_file() && m.len() == size => {}
                    Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(IO),
                    _ => {
                        gap(root, MISSING);
                        continue;
                    }
                }
            }
            keep.insert(id.to_string());
            pins.push(pin_ref(id, at, expires, size));
        }
    } else if fs::read_dir(dir)
        .map_err(|_| IO)?
        .any(|e| e.is_ok_and(|entry| entry.file_name() != "format"))
    {
        gap(root, MISSING);
    }
    let clean = manifest(root, &current, order, pins.clone());
    if !old.as_ref().is_some_and(|v| {
        v["head"] == clean["head"]
            && v["pins"] == clean["pins"]
            && !(v.get("write").is_some() && pins.is_empty())
    }) {
        save(&head, &to_vec(&clean))?;
    }
    sweep(dir, &keep)?;
    Ok(pins)
}

fn pin_ref(id: &str, at: i64, expires: i64, size: u64) -> Value {
    ObjectBuilder::new()
        .field("id", id)
        .field("at", at)
        .field("expires", expires)
        .field("bytes", size)
        .build()
}

fn prepare(
    root: &Root<'_>,
    request: &AppendRequest,
    plan: &Plan,
    write: &str,
    order: u64,
) -> Result<bool> {
    let Some(policy) = policy(root)? else {
        if let Some(dir) = private_dir(root, false)? {
            purge(&dir)?;
        }
        return Ok(false);
    };
    if policy.scope != root.vault_id() {
        return Ok(false);
    }
    let dir = private_dir(root, true)?.ok_or(IO)?;
    let mut files = notes(root)?;
    if files.get(&request.note).map(|b| note_checksum(b)) != plan.before {
        return Err(EXTERNAL);
    }
    let now = UtcClock.now_unix();
    let mut pins = recover(root, &dir, &files, policy.seconds, now, false)?;
    let correction = request
        .observations
        .iter()
        .any(|o| exo_vault::parse::canonical_category(&o.category) == "supersedes");
    if request.relations.iter().any(|r| r.type_ == "supersedes") {
        gap(root, NO_TARGET);
    }
    if correction {
        let mut left = MAX_RETAINED;
        for pin in &pins {
            left = left.saturating_sub(pin["bytes"].as_u64().ok_or(MISSING)?);
        }
        match graph::batch(root, &files, &request.note, plan, write, order, now) {
            Ok(Some(bytes))
                if pins.len() < MAX_PINS && bytes.len() as u64 <= left.min(MAX_BYTES) =>
            {
                let id = sha256_hex(&bytes);
                save(&dir.join(&id), &bytes)?;
                pins.push(pin_ref(
                    &id,
                    now,
                    now.saturating_add(policy.seconds),
                    bytes.len() as u64,
                ));
            }
            Ok(Some(_)) => gap(root, LIMIT),
            Ok(None) => {}
            Err(reason) => gap(root, reason),
        }
    }
    files.insert(request.note.clone(), plan.content.clone());
    let mut next = manifest(root, &fingerprint(&files), order, pins);
    next.as_object_mut().ok_or(MISSING)?.insert("write", write);
    save(&dir.join(NEXT), &to_vec(&next))?;
    Ok(true)
}

#[derive(Default)]
pub(super) struct Capture {
    staged: bool,
}

impl Observer for Capture {
    fn prepare(
        &mut self,
        root: &Root<'_>,
        request: &AppendRequest,
        plan: &Plan,
        write: &str,
        order: u64,
    ) {
        self.staged = match prepare(root, request, plan, write, order) {
            Ok(staged) => staged,
            Err(reason) => {
                log_stderr(&format!("write capture failed: {reason}"));
                if let Ok(Some(dir)) = private_dir(root, false) {
                    let seconds = policy(root).ok().flatten().map(|p| p.seconds);
                    let marked = mark(root, reason);
                    if expire(&dir, UtcClock.now_unix(), seconds).is_err() || marked.is_err() {
                        log_stderr(IO);
                    }
                }
                false
            }
        };
    }

    fn committed(&mut self, root: &Root<'_>) {
        if self.staged && publish(&root.dir().join(STORE)).is_err() {
            gap(root, PENDING_PUB);
        }
    }
}

/// Acquires the root write lock, re-reads `revision-cases.json` under the lock, and
/// durably clamps any pin's stored `expires` in `next.json` and `head.json` down to
/// `at + current_policy.seconds` so effective expiration is irreversible without a
/// stale pre-lock retention policy ever shortening a newly committed pin.
pub(crate) fn clamp_expiries_with_wait(
    root_dir: &Path,
    config: &exo_config::Config,
    wait: Duration,
) -> Result<()> {
    clamp_expiries_saving(root_dir, config, wait, &mut save)
}

/// [`clamp_expiries_with_wait`], writing each manifest with `save`.
///
/// The pending manifest is reconciled before the committed one. A reader acknowledges
/// an expiry from `head.json` alone, and recovery of a logged write publishes
/// `next.json` over it. Were `head.json` shortened first and the write of `next.json`
/// then to fail, the next reader would find nothing left to clamp and say `expired`,
/// and a later recovery would bring the pin back with its old lifetime. In this order a
/// failure leaves `head.json` as it was, and the next call clamps both again.
pub(crate) fn clamp_expiries_saving(
    root_dir: &Path,
    config: &exo_config::Config,
    wait: Duration,
    save: &mut dyn FnMut(&Path, &[u8]) -> Result<()>,
) -> Result<()> {
    let state = RootState::new();
    let wcfg = config.write_config();
    let root = Root::open(root_dir, &wcfg, &state).map_err(|_| IO)?;
    let _lock = WriteLock::acquire_within(&root, wait).map_err(|_| IO)?;
    let Some(current) = read_policy(root_dir, config.principal.as_str())? else {
        return Ok(());
    };
    clamp_locked(root_dir, current.seconds, save)
}

pub(crate) fn clamp_locked(
    root_dir: &Path,
    seconds: i64,
    save: &mut dyn FnMut(&Path, &[u8]) -> Result<()>,
) -> Result<()> {
    let dir = root_dir.join(STORE);
    for file in [NEXT, HEAD] {
        let path = dir.join(file);
        let Some(bytes) = read(&path, 65536)? else {
            continue;
        };
        let Ok(mut v) = parse_bytes(&bytes) else {
            continue;
        };
        let Some(pins) = v.get_mut("pins").and_then(Value::as_array_mut) else {
            continue;
        };
        let mut changed = false;
        let mut updated = Vec::with_capacity(pins.len());
        for pin in pins.iter() {
            let (Some(id), Ok((at, stored_expires, size))) =
                (pin["id"].as_str(), lifetime(pin, None))
            else {
                updated.push(pin.clone());
                continue;
            };
            let clamped = stored_expires.min(at.saturating_add(seconds));
            if clamped < stored_expires {
                changed = true;
            }
            updated.push(pin_ref(id, at, clamped, size));
        }
        if changed {
            *pins = updated;
            save(&path, &to_vec(&v))?;
        }
    }
    Ok(())
}

// Maintenance cannot race a writer or block the indexer waiting on one.
// It never creates an event from today's files.
pub(super) fn maintain(dir: &Path, config: &exo_config::Config, foreground: bool) -> Result<()> {
    if fs::symlink_metadata(dir.join(POLICY))
        .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound)
    {
        let store = dir.join(STORE);
        match fs::symlink_metadata(&store) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
            Ok(m)
                if m.is_dir()
                    && fs::read_dir(store).is_ok_and(|mut entries| {
                        entries.all(|e| e.is_ok_and(|e| e.file_name() == "format"))
                    }) =>
            {
                return Ok(());
            }
            _ => {}
        }
    }
    let state = RootState::new();
    let config = config.write_config();
    let root = Root::open(dir, &config, &state).map_err(|_| IO)?;
    let Ok(_lock) = WriteLock::acquire_within(&root, Duration::ZERO) else {
        if foreground {
            return Err(LOCK_SKIPPED);
        }
        return Ok(());
    };
    let policy = policy(&root);
    let Some(dir) = private_dir(&root, matches!(policy, Ok(Some(_))))? else {
        return policy.map(|_| ());
    };
    let now = UtcClock.now_unix();
    let seconds = policy
        .as_ref()
        .ok()
        .and_then(|p| p.as_ref())
        .map(|p| p.seconds);
    let result = (|| {
        let Some(policy) = policy? else {
            return purge(&dir);
        };
        let scoped = root.for_vault(&policy.scope).ok_or(EXTERNAL)?;
        recover(&scoped, &dir, &notes(&scoped)?, policy.seconds, now, true)?;
        Ok(())
    })();
    if let Err(reason) = result {
        let marked = mark(&root, reason);
        expire(&dir, now, seconds)?;
        marked?;
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    fn manifest_of(expires: &[i64]) -> Vec<u8> {
        let mut pins = Vec::new();
        for (n, expires) in expires.iter().enumerate() {
            pins.push(pin_ref(
                &sha256_hex(format!("pin {n}").as_bytes()),
                1_000_000,
                *expires,
                7,
            ));
        }
        to_vec(&ObjectBuilder::new().field("pins", pins).build())
    }

    fn expiries(path: &Path) -> Vec<i64> {
        let manifest = parse_bytes(&fs::read(path).unwrap()).unwrap();
        manifest["pins"]
            .as_array()
            .unwrap()
            .iter()
            .map(|pin| pin["expires"].as_i64().unwrap())
            .collect()
    }

    /// `expire` shortens what both manifests store. When the pending one cannot be
    /// written, the committed one keeps its lifetimes: a reader would take a shortened
    /// `head.json` as final, and recovery could still publish the longer `next.json`.
    #[test]
    fn expire_leaves_the_committed_manifest_alone_when_the_pending_one_cannot_be_written() {
        let dir = crate::testkit::temp_dir("capture-expire-order");
        let long = manifest_of(&[1_003_600, 1_003_600]);
        for file in [HEAD, NEXT] {
            fs::write(dir.join(file), &long).unwrap();
        }
        let mut tried = Vec::new();
        let refused = expire_saving(&dir, 1_000_030, Some(60), &mut |path, bytes| {
            tried.push(path.file_name().unwrap().to_string_lossy().into_owned());
            if path.ends_with(NEXT) {
                return Err(IO);
            }
            fs::write(path, bytes).map_err(|_| IO)
        });
        assert_eq!(refused, Err(IO));
        assert_eq!(tried, vec![NEXT.to_string()]);
        assert_eq!(expiries(&dir.join(HEAD)), vec![1_003_600, 1_003_600]);
        assert_eq!(expiries(&dir.join(NEXT)), vec![1_003_600, 1_003_600]);

        // With both writable, both are shortened, the pending one first.
        let mut written = Vec::new();
        expire_saving(&dir, 1_000_030, Some(60), &mut |path, bytes| {
            written.push(path.file_name().unwrap().to_string_lossy().into_owned());
            fs::write(path, bytes).map_err(|_| IO)
        })
        .unwrap();
        assert_eq!(written, vec![NEXT.to_string(), HEAD.to_string()]);
        assert_eq!(expiries(&dir.join(HEAD)), vec![1_000_060, 1_000_060]);
        assert_eq!(expiries(&dir.join(NEXT)), vec![1_000_060, 1_000_060]);
    }
}
