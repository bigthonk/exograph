//! Explicit verdicts only. One atomic history per immutable batch, serialized
//! with capture and expiry under the root write lock. No session or graph writes.
use std::path::Path;

use exo_access::{Caller, Chain, IdentityKind, IdentityTrust, Org, format_rfc3339, may_act_for};
use exo_hash::{is_lower_hex, sha256_hex};
use exo_json::{Map, ObjectBuilder, Value, parse_bytes, to_vec};
use exo_mcp::{ToolError, ToolResult, error::ANSWER_MAX_BYTES};
use exo_write::{Clock, Root, UtcClock, WriteLock};

use super::graph::{Batch, BatchEvent, LineObs, line_handle, note_handle};
use super::{
    CLAMP_WAIT, Standing, absent, case_expired, case_unavailable, event_line_json, line_rev_json,
    load_store, lookup, note_rev_json, open_store_dir, standing_now,
};
use crate::Ctx;
use crate::capture::{
    REVIEW_PREFIX, clamp_locked, current_decision, pin_name, read_private, review_versions, save,
};
use crate::err::{Result, invalid};

// Leave room for the response envelope. Never truncate an amendment chain.
const MAX_HISTORY: usize = ANSWER_MAX_BYTES - 1024;

fn unavailable() -> ToolError {
    case_unavailable("could not verify or persist review history")
}

fn conflict() -> ToolError {
    ToolError::new(
        "review_conflict",
        "check the revision, request ID and latest reviews",
    )
}

fn authorize(root: &Path, caller: &Caller, write: bool) -> Result<Standing> {
    let standing = standing_now(root, caller)?;
    if write && !standing.policy.reviewers.contains(&caller.chain) {
        return Err(absent());
    }
    Ok(standing)
}

pub(crate) fn answer(ctx: &Ctx<'_>, args: &Map, write: bool) -> ToolResult {
    let caller = ctx.caller.ok_or_else(absent)?;
    let dir = ctx.root_dir;
    authorize(dir, caller, write)?;
    if !write {
        super::check_query(args)?;
    }
    let config = ctx.config.write_config();
    let root = Root::open(dir, &config, ctx.root_state).map_err(|_| unavailable())?;
    let lock = WriteLock::acquire_within(&root, CLAMP_WAIT);
    let standing = authorize(dir, caller, write)?;
    let _lock = lock.map_err(|_| unavailable())?;
    let _turn = root.writes().enter().ok_or_else(unavailable)?;
    let project = standing.config.principal.as_str();
    let policy = &standing.policy;
    let event_id = args
        .get("event")
        .and_then(Value::as_str)
        .ok_or_else(|| invalid("event", "expected a case event"))?;
    let store_dir = open_store_dir(dir).map_err(case_unavailable)?;
    let now = UtcClock.now_unix();
    let store = load_store(dir, project, policy, now).map_err(case_unavailable)?;
    if store.needs_clamp {
        clamp_locked(dir, policy.seconds, &mut save).map_err(|_| unavailable())?;
    }
    let (pin, batch, event) = lookup(&store, event_id, None, now)?;
    // The entire capture, including evidence, has one visibility boundary.
    // Never serve even a partial history if a referenced version has gone.
    let scoped = root.for_vault(&policy.scope).ok_or_else(absent)?;
    let (current, versions) = review_versions(&scoped).map_err(|_| unavailable())?;
    for note in &batch.before.notes {
        if !versions.contains(&(note.path.clone(), note.checksum.clone())) {
            return Err(absent());
        }
    }
    for ev in &batch.events {
        if !versions.contains(&(ev.revision.path.clone(), ev.revision.checksum.clone())) {
            return Err(absent());
        }
    }
    let path = store_dir.join(format!("{REVIEW_PREFIX}{}", pin.id));
    let mut history = load(&path, &pin.id)?;
    let pending = if write {
        let (input, line) = Submission::resolve(args, batch, event, &pin.id, caller)?;
        let note = &batch.before.notes[line.note as usize];
        // A known request can only acknowledge an exact retry or conflict.
        let fresh = !history.iter().any(|r| r["id"].as_str() == Some(&input.id))
            && current_decision(&scoped, current, &note.path, line.line, &line.line_id)
                .map_err(|_| unavailable())?;
        Some((input, fresh))
    } else {
        None
    };

    // A large store or vault scan can outlast a grant or the pin itself.
    let latest = authorize(dir, caller, write)?;
    if latest.config.principal != standing.config.principal || latest.policy.scope != policy.scope {
        return Err(absent());
    }
    if latest.policy.seconds != policy.seconds {
        return Err(case_unavailable("retention changed; retry"));
    }
    let pending = match pending {
        Some((input, fresh)) => Some(input.record(caller, &latest.config.org, &history, fresh)?),
        None => None,
    };
    let now = UtcClock.now_unix();
    if now >= pin.expires {
        return Err(case_expired("this revision case has expired"));
    }
    match pending {
        None => {
            history.retain(|r| r["event"].as_str() == Some(event_id));
            Ok(ObjectBuilder::new()
                .field("event", event_id)
                .field("reviews", Value::Array(history))
                .build())
        }
        Some(Record::Retry(original)) => Ok(original),
        Some(Record::New(mut record)) => {
            record.insert("recorded_at", format_rfc3339(now));
            let value = Value::Object(record);
            history.push(value.clone());
            let bytes = encode(&pin.id, Value::Array(history))?;
            save(&path, &bytes).map_err(|_| unavailable())?;
            Ok(value)
        }
    }
}

// Bind the checksum to the pin as well as the bytes. A damaged or misplaced
// file must never look like an empty log that can be overwritten.
fn encode(pin: &str, reviews: Value) -> Result<Vec<u8>> {
    let payload = ObjectBuilder::new()
        .field("version", 1)
        .field("pin", pin)
        .field("reviews", reviews)
        .build();
    let bytes = to_vec(
        &ObjectBuilder::new()
            .field("digest", sha256_hex(&to_vec(&payload)))
            .field("data", payload)
            .build(),
    );
    if bytes.len() > MAX_HISTORY {
        return Err(case_unavailable("review history is full"));
    }
    Ok(bytes)
}

fn load(path: &Path, pin: &str) -> Result<Vec<Value>> {
    let Some(bytes) = read_private(path, MAX_HISTORY as u64).map_err(|_| unavailable())? else {
        return Ok(Vec::new());
    };
    let doc = parse_bytes(&bytes).map_err(|_| unavailable())?;
    let records = &doc["data"]["reviews"];
    if encode(pin, records.clone())? != bytes {
        return Err(unavailable());
    }
    Ok(records.as_array().ok_or_else(unavailable)?.to_vec())
}

fn handle(batch: &Batch, line: &LineObs) -> String {
    let note = &batch.before.notes[line.note as usize];
    line_handle(
        &batch.project,
        &batch.scope,
        &note.path,
        &note.checksum,
        line.line,
        Some(&line.line_id),
    )
}

// Resolve only against this event's frozen projection. A whole-note reference
// from /api/read also works for an unlinked source absent from all paths.
fn evidence(batch: &Batch, event: &BatchEvent, value: &Value) -> ToolResult {
    let project = &batch.project;
    let scope = &batch.scope;
    if let Some(obj) = value.as_object() {
        if obj.len() != 4
            || value["project"].as_str() != Some(project)
            || value["vault"].as_str() != Some(scope)
        {
            return Err(absent());
        }
        for note in &batch.before.notes {
            if value["note"].as_str() == Some(&note.path)
                && value["checksum"].as_str() == Some(&note.checksum)
            {
                return Ok(note_rev_json(project, scope, note));
            }
        }
        return Err(absent());
    }
    let id = value.as_str().filter(|s| pin_name(s)).ok_or_else(absent)?;
    let correction = event_line_json(project, scope, &event.revision);
    if correction["handle"].as_str() == Some(id) {
        return Ok(correction);
    }
    for note in &batch.before.notes {
        if note_handle(project, scope, &note.path, &note.checksum) == id {
            return Ok(note_rev_json(project, scope, note));
        }
    }
    for line in &batch.before.lines {
        if handle(batch, line) == id {
            let note = &batch.before.notes[line.note as usize];
            return Ok(line_rev_json(
                project,
                scope,
                &note.path,
                &note.checksum,
                line.line,
                Some(&line.line_id),
            ));
        }
    }
    Err(absent())
}

enum Record {
    New(Map),
    Retry(Value),
}

struct Submission<'a> {
    id: String,
    event: &'a str,
    candidate: &'a str,
    evidence: Value,
    verdict: &'a str,
    amends: Option<&'a str>,
    verifies: Option<&'a str>,
}

fn link<'a>(args: &'a Map, field: &str) -> Result<Option<&'a str>> {
    match args.get(field) {
        None => Ok(None),
        Some(v) => v
            .as_str()
            .filter(|s| pin_name(s))
            .map(Some)
            .ok_or_else(|| invalid(field, "expected a review ID")),
    }
}

impl<'a> Submission<'a> {
    fn resolve(
        args: &'a Map,
        batch: &'a Batch,
        event: &'a BatchEvent,
        pin: &str,
        caller: &Caller,
    ) -> Result<(Self, &'a LineObs)> {
        for key in args.keys() {
            if !matches!(
                key,
                "event"
                    | "candidate"
                    | "verdict"
                    | "evidence"
                    | "request_id"
                    | "amends"
                    | "verifies"
            ) {
                return Err(invalid("arguments", "unexpected review field"));
            }
        }
        let verdict = args
            .get("verdict")
            .and_then(Value::as_str)
            .filter(|s| matches!(*s, "revise" | "retain" | "uncertain"))
            .ok_or_else(|| invalid("verdict", "expected revise, retain or uncertain"))?;
        let request = args
            .get("request_id")
            .and_then(Value::as_str)
            .filter(|s| s.len() == 32 && is_lower_hex(s))
            .ok_or_else(|| invalid("request_id", "expected 32 lowercase hex digits"))?;
        let candidate = args
            .get("candidate")
            .and_then(Value::as_str)
            .filter(|s| pin_name(s))
            .ok_or_else(absent)?;
        let line = batch
            .before
            .lines
            .iter()
            .find(|line| event.eligible(line) && handle(batch, line) == candidate)
            .ok_or_else(absent)?;
        let reference = args
            .get("evidence")
            .ok_or_else(|| invalid("evidence", "required"))?;
        let reviewer = &caller.chain;
        let trust = caller.trust;
        let input = Self {
            id: sha256_hex(
                format!("case-review/1\0{pin}\0{reviewer}\0{trust}\0{request}").as_bytes(),
            ),
            event: &event.event,
            candidate,
            evidence: evidence(batch, event, reference)?,
            verdict,
            amends: link(args, "amends")?,
            verifies: link(args, "verifies")?,
        };
        Ok((input, line))
    }

    fn same_target(&self, record: &Value) -> bool {
        record["event"].as_str() == Some(self.event)
            && record["candidate"].as_str() == Some(self.candidate)
    }

    fn record(&self, caller: &Caller, org: &Org, history: &[Value], fresh: bool) -> Result<Record> {
        let reviewer = caller.chain.to_string();
        let trust = caller.trust.as_str();
        // An exact retry acknowledges the original commit even after another
        // amendment or a later edit. It cannot create or reactivate a verdict.
        if let Some(old) = history.iter().find(|r| r["id"].as_str() == Some(&self.id)) {
            if self.same_target(old)
                && old["verdict"].as_str() == Some(self.verdict)
                && old["evidence"] == self.evidence
                && old["amends"].as_str() == self.amends
                && old["verifies"].as_str() == self.verifies
            {
                return Ok(Record::Retry(old.clone()));
            }
            return Err(conflict());
        }
        let prior = history.iter().rev().find(|r| {
            self.same_target(r)
                && r["reviewer"].as_str() == Some(&reviewer)
                && r["identity_trust"].as_str() == Some(trust)
        });
        if !fresh || self.amends != prior.and_then(|r| r["id"].as_str()) {
            return Err(conflict());
        }
        let provenance = if let Some(id) = self.verifies {
            self.check_proof(caller, org, history, id)?;
            "independently_verified"
        } else if caller.actor().kind() == IdentityKind::Person {
            "human"
        } else {
            "agent_reported"
        };
        Ok(Record::New(
            ObjectBuilder::new()
                .field("id", &self.id)
                .field("event", self.event)
                .field("candidate", self.candidate)
                .field("verdict", self.verdict)
                .field("evidence", self.evidence.clone())
                .field("reviewer", reviewer)
                .field("identity_trust", trust)
                .field("provenance", provenance)
                .field_opt("amends", self.amends)
                .field_opt("verifies", self.verifies)
                .into_map(),
        ))
    }

    // Verification is an explicit second attestation to another chain's
    // still-current judgment. Neither a flag nor coincidental agreement suffices.
    fn check_proof(&self, caller: &Caller, org: &Org, history: &[Value], id: &str) -> Result<()> {
        let proof = history
            .iter()
            .find(|r| r["id"].as_str() == Some(id))
            .ok_or_else(conflict)?;
        if caller.trust != IdentityTrust::Credential
            || caller.actor().kind() != IdentityKind::Person
            || proof["identity_trust"].as_str() != Some("credential")
            || !self.same_target(proof)
            || proof["verdict"].as_str() != Some(self.verdict)
            || proof["evidence"] != self.evidence
            || history.iter().any(|r| r["amends"].as_str() == Some(id))
        {
            return Err(conflict());
        }
        let chain = Chain::parse(proof["reviewer"].as_str().ok_or_else(unavailable)?)
            .map_err(|_| unavailable())?;
        if chain.identities().iter().any(|i| {
            caller.chain.identities().contains(i)
                || (i.is_agent() && may_act_for(org, i.name(), caller.actor()).unwrap_or(true))
        }) {
            return Err(conflict());
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use exo_access::OrgBuilder;

    #[test]
    fn local_attestation_cannot_verify_or_replace_a_stale_target() {
        let org = OrgBuilder::new().finish().unwrap();
        let caller = Caller::local(Chain::parse("person:bea").unwrap());
        let mut input = Submission {
            id: "one".to_string(),
            event: "hall",
            candidate: "seats",
            evidence: Value::from("plan"),
            verdict: "retain",
            amends: None,
            verifies: None,
        };
        assert!(
            matches!(input.record(&caller, &org, &[], false), Err(e) if e.code == "review_conflict")
        );
        let Record::New(record) = input.record(&caller, &org, &[], true).unwrap() else {
            panic!("expected a new attestation");
        };
        assert_eq!(
            record.get("identity_trust").and_then(Value::as_str),
            Some("local")
        );
        let other = ObjectBuilder::new()
            .field("event", "hall")
            .field("candidate", "seats")
            .field("id", "two")
            .field("verdict", "retain")
            .field("evidence", "plan")
            .field("reviewer", "person:alex")
            .field("identity_trust", "credential")
            .build();
        input.verifies = Some("two");
        assert!(
            matches!(input.record(&caller, &org, &[other], true), Err(e) if e.code == "review_conflict")
        );
    }

    #[test]
    fn a_full_history_is_refused_before_replacement() {
        let records = Value::Array(vec![Value::String("x".repeat(MAX_HISTORY))]);
        assert_eq!(encode("pin", records).unwrap_err().code, "case_unavailable");
    }
}
