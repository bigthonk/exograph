//! Brain Inspector review inbox. Both GET and triage use the caller's
//! current gated snapshot, just like read, status and search. This keeps
//! reviews visible across a lagging, deleted or rebuilt on-disk index.

use std::collections::{BTreeMap, BTreeSet};

use exo_git::Oid;
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::{ToolResult, error::ANSWER_MAX_BYTES};
use exo_notes::drift::{DriftState, Target};
use exo_notes::gate::{Gate, VNote};
use exo_notes::rows::{LinkRow, layer_of, provenance_of};
use exo_notes::strings::Strings;
use exo_vault::{Layer, Provenance};

use crate::Ctx;
use crate::cursor::{CursorScope, HeadKey, Position};
use crate::drift::DriftEngine;
use crate::err::{Result, invalid};
use crate::store;

const DEFAULT_LIMIT: usize = 50;
const MAX_LIMIT: usize = 200;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
enum Kind {
    Defect,
    Drift,
    Inference,
}

impl Kind {
    fn name(self) -> &'static str {
        match self {
            Kind::Defect => "defect",
            Kind::Drift => "drift",
            Kind::Inference => "inference",
        }
    }

    fn parse(text: &str) -> Result<Kind> {
        match text {
            "defect" => Ok(Kind::Defect),
            "drift" => Ok(Kind::Drift),
            "inference" => Ok(Kind::Inference),
            _ => Err(invalid("kind", "is one of defect, drift and inference")),
        }
    }
}

#[derive(Clone)]
struct Item {
    kind: Kind,
    vault: String,
    note: String,
    line_id: String,
    reason: String,
    text: String,
    provenance: Option<Provenance>,
}

impl Item {
    fn json(&self) -> Value {
        ObjectBuilder::new()
            .field("kind", self.kind.name())
            .field("vault", &self.vault)
            .field("note", &self.note)
            .field("line_id", &self.line_id)
            .field("reason", &self.reason)
            .field("text", &self.text)
            .field("provenance", self.provenance.map(|p| p.as_str()))
            .build()
    }
}

pub fn answer(ctx: &mut Ctx<'_>, args: &Map) -> ToolResult {
    let kind = match args.get("kind").and_then(Value::as_str) {
        Some(text) => Some(Kind::parse(text)?),
        None => None,
    };
    let limit = match args.get("limit").and_then(Value::as_str) {
        None => DEFAULT_LIMIT,
        Some(text) => match text.parse::<usize>() {
            Ok(n) if (1..=MAX_LIMIT).contains(&n) => n,
            _ => return Err(invalid("limit", "is a whole number from 1 to 200")),
        },
    };
    let mut heads = repository_heads(ctx);
    ctx.notes.refresh(ctx.root_dir, ctx.config)?;
    let repo_ids = ctx.repo_ids();
    let current = ctx.notes.snapshot(&ctx.notes.documents(), &repo_ids)?;
    let reach = ctx.reach();
    let gate = Gate::new(&current, &reach);
    let mut engine = DriftEngine::new(ctx.root_dir, ctx.config, ctx.views, ctx.drift);
    let mut items = Vec::new();
    let mut vaults = Vec::new();
    let mut files = Vec::new();
    let strings = current.index().strings();
    for vault in gate.vaults() {
        for note in vault.notes() {
            digest_note(&mut vaults, &note, &note.row().checksum);
            if !candidate(&note, strings, &mut engine) {
                continue;
            }
            let Some(bytes) = note.bytes() else {
                digest_note(&mut files, &note, &[]);
                continue;
            };
            digest_note(&mut files, &note, note.checksum().as_bytes());
            let by = reviewers(&note, strings, &mut engine);
            scan(&note, bytes, strings, &by, &mut engine, &mut items);
        }
    }
    // Gate visits vaults and paths in order, and observation rows are in
    // line order. A stable sort retains that order within each kind.
    if let Some(filter) = kind {
        items.retain(|i| i.kind == filter);
    } else {
        items.sort_by_key(|i| i.kind);
    }

    if heads != repository_heads(ctx) {
        return Err(exo_mcp::ToolError::new(
            "cursor_expired",
            "the repository index changed while reading review items; start again",
        ));
    }
    for (name, data) in [("vault", vaults), ("files", files)] {
        if let Some(digest) = Oid::from_bytes(&exo_hash::sha256(&data)) {
            heads.push(HeadKey::new("", name, digest));
        }
    }
    let scope = CursorScope::new("review", args, &heads);
    let start = match args.get("cursor").and_then(Value::as_str) {
        Some(text) => usize::try_from(scope.decode(text)?.offset).unwrap_or(usize::MAX),
        None => 0,
    };
    page(&items, start, limit, &scope)
}

fn repository_heads(ctx: &Ctx<'_>) -> Vec<HeadKey> {
    let mut heads = Vec::new();
    for repo in &ctx.config.repos {
        if let Some(state) = store::read_state(ctx.root_dir, &repo.id) {
            for head in &state.heads {
                heads.push(HeadKey::new(&repo.id, &head.ref_name, head.commit));
            }
            if let Some(first) = state.heads.first() {
                heads.push(HeadKey::new(&repo.id, "", first.commit));
            }
        }
    }
    heads
}

fn digest_note(out: &mut Vec<u8>, note: &VNote<'_>, checksum: &[u8]) {
    out.extend_from_slice(note.vault_name().as_bytes());
    out.push(0);
    out.extend_from_slice(note.path().as_bytes());
    out.push(0);
    out.extend_from_slice(checksum);
    out.push(b'\n');
}

fn target(strings: &Strings, row: &LinkRow) -> Target {
    Target {
        repo: strings.get(row.repo).to_string(),
        repo_known: row.repo_known,
        path: strings.get(row.path).to_string(),
        fragment: strings.opt(row.fragment).map(str::to_string),
        commit: strings.get(row.commit).to_string(),
    }
}

fn candidate(note: &VNote<'_>, strings: &Strings, engine: &mut DriftEngine<'_>) -> bool {
    if layer_of(note.row().layer) != Some(Layer::Derived) {
        return false;
    }
    let mut cited = BTreeSet::new();
    for row in note.rels() {
        if strings.get(row.type_) == "src" {
            cited.insert(row.line);
        }
    }
    for row in note.obs() {
        if provenance_of(row.provenance) != Some(Some(Provenance::Stated))
            || !cited.contains(&row.line)
        {
            return true;
        }
    }
    for row in note.links() {
        if engine.check(&target(strings, row)).state != DriftState::None {
            return true;
        }
    }
    false
}

/// An endorsement clears drift for the same repository, path and fragment
/// only. The pins themselves can be different.
pub(super) type Place = (String, String, Option<String>);

pub(super) fn place(t: Target) -> Place {
    (t.repo, t.path, t.fragment)
}

#[derive(Default)]
struct Review {
    superseded: bool,
    current: BTreeSet<Place>,
}

fn reviewers(
    note: &VNote<'_>,
    strings: &Strings,
    engine: &mut DriftEngine<'_>,
) -> BTreeMap<String, Review> {
    let mut by: BTreeMap<String, Review> = BTreeMap::new();
    for (from, rel) in note.incoming() {
        let Some(id) = strings.opt(rel.to_line_id) else {
            continue;
        };
        let kind = strings.get(rel.type_);
        if !matches!(kind, "endorses" | "supersedes") || from.obs_at(rel.line).is_none() {
            continue;
        }
        let review = by.entry(id.to_string()).or_default();
        if kind == "supersedes" {
            review.superseded = true;
        } else {
            for link in line_links(from.links(), rel.line) {
                let t = target(strings, link);
                if engine.check(&t).state == DriftState::None {
                    review.current.insert(place(t));
                }
            }
        }
    }
    by
}

fn line_links(links: &[LinkRow], line: u32) -> &[LinkRow] {
    let start = links.partition_point(|l| l.line < line);
    let end = links.partition_point(|l| l.line <= line);
    links.get(start..end).unwrap_or(&[])
}

fn scan(
    note: &VNote<'_>,
    bytes: &[u8],
    strings: &Strings,
    by: &BTreeMap<String, Review>,
    engine: &mut DriftEngine<'_>,
    items: &mut Vec<Item>,
) {
    let text = String::from_utf8_lossy(bytes);
    let lines = exo_vault::text::split_lines(&text);
    for obs in note.obs() {
        let id = strings.get(obs.line_id);
        let reviewed = by.get(id);
        if reviewed.is_some_and(|r| r.superseded) {
            continue;
        }
        let provenance = provenance_of(obs.provenance).flatten();
        let raw = lines
            .get(obs.line.saturating_sub(1) as usize)
            .copied()
            .unwrap_or("");
        let item = |kind: Kind, reason: String| Item {
            kind,
            vault: note.vault_name().to_string(),
            note: note.path().to_string(),
            line_id: id.to_string(),
            reason,
            text: raw.to_string(),
            provenance,
        };
        if reviewed.is_none() {
            if provenance.is_none() {
                items.push(item(Kind::Defect, "no provenance tag".to_string()));
            } else if !obs.has_evidence {
                items.push(item(
                    Kind::Defect,
                    "no evidence: no src: citation, code:// anchor or unsourced marker".to_string(),
                ));
            }
            if let Some(p @ (Provenance::Inferred | Provenance::Hunch)) = provenance {
                items.push(item(Kind::Inference, format!("unreviewed #{}", p.as_str())));
            }
        }
        let mut reasons = Vec::new();
        let mut open = false;
        for link in line_links(note.links(), obs.line) {
            let t = target(strings, link);
            let drift = engine.check(&t).state;
            if drift != DriftState::None {
                reasons.push(format!("{} {}", drift.as_str(), strings.get(link.raw)));
                if !reviewed.is_some_and(|r| r.current.contains(&place(t))) {
                    open = true;
                }
            }
        }
        if open {
            items.push(item(Kind::Drift, reasons.join("; ")));
        }
    }
}

/// A write must not review a healthy line or review an item twice. Check
/// incoming pointers from the current snapshot, even before sync catches up.
pub(super) fn require_item(ctx: &mut Ctx<'_>, vault: &str, path: &str, id: &str) -> Result<()> {
    ctx.notes.refresh(ctx.root_dir, ctx.config)?;
    let snapshot = ctx
        .notes
        .snapshot(&ctx.notes.documents(), &ctx.repo_ids())?;
    let reach = ctx.reach();
    let gate = Gate::new(&snapshot, &reach);
    if let Some(note) = gate.vault(vault).and_then(|v| v.note_at(path)) {
        if let Some(bytes) = note.bytes() {
            let mut engine = DriftEngine::new(ctx.root_dir, ctx.config, ctx.views, ctx.drift);
            let strings = snapshot.index().strings();
            let by = reviewers(&note, strings, &mut engine);
            let mut items = Vec::new();
            scan(&note, bytes, strings, &by, &mut engine, &mut items);
            if items.iter().any(|item| item.line_id == id) {
                return Ok(());
            }
        }
    }
    Err(invalid("line", "this line is not in the review inbox"))
}

fn page(items: &[Item], start: usize, limit: usize, scope: &CursorScope) -> ToolResult {
    let rest = items
        .get(start..)
        .ok_or_else(|| invalid("cursor", "is past the end of the inbox"))?;
    let mut take = limit.min(rest.len());
    loop {
        let end = start.saturating_add(take);
        let mut list = Vec::new();
        for item in rest.iter().take(take) {
            list.push(item.json());
        }
        let mut page = ObjectBuilder::new()
            .field("total", items.len())
            .field("items", list)
            .field("more", end < items.len());
        if end < items.len() {
            page = page.field("cursor", scope.encode(&Position::at(end as u64)));
        }
        let mut answer = page.build();
        if take > 1 && crate::support::json_len(&answer) > ANSWER_MAX_BYTES {
            take /= 2;
            continue;
        }
        crate::graph::fit(
            &mut answer,
            &[
                "items",
                "kind",
                "vault",
                "note",
                "line_id",
                "provenance",
                "cursor",
            ],
        )?;
        return Ok(answer);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::graph::test_ctx;
    use crate::testkit;
    use std::fs;

    #[test]
    fn kind_limit_and_cursor_are_checked() {
        for k in [Kind::Defect, Kind::Drift, Kind::Inference] {
            assert_eq!(Kind::parse(k.name()).unwrap(), k);
        }
        assert!(Kind::Defect < Kind::Drift && Kind::Drift < Kind::Inference);
        let root = testkit::root("review-query");
        let config = exo_config::Config::load(&root.dir).unwrap();
        let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let mut tools = crate::Tools::new();
        let mut ctx = test_ctx(&mut tools, &root, &config, &caller);
        let initial = answer(&mut ctx, &Map::new()).unwrap();
        assert_eq!(initial["total"].as_u64(), Some(1));
        crate::sync::sync_vault(&root.dir, &config).unwrap();
        for (field, value) in [
            ("kind", "Defect"),
            ("limit", "0"),
            ("limit", "201"),
            ("limit", "1e3"),
            ("cursor", "bad"),
        ] {
            let args = ObjectBuilder::new().field(field, value).into_map();
            let err = answer(&mut ctx, &args).unwrap_err();
            assert_eq!(err.field(), Some(field));
        }
    }

    #[test]
    fn a_page_keeps_its_identity_and_its_cursor_when_cut() {
        let scope = CursorScope::new("review", &Map::new(), &[]);
        let mut item = Item {
            kind: Kind::Defect,
            vault: "org".to_string(),
            note: "a.md".to_string(),
            line_id: "0123456789ab".to_string(),
            text: "x".repeat(ANSWER_MAX_BYTES / 3),
            reason: "no provenance tag".to_string(),
            provenance: None,
        };
        let items = vec![item.clone(); 5];
        let result = page(&items, 0, 5, &scope).unwrap();
        assert!(exo_json::to_string(&result).len() <= ANSWER_MAX_BYTES);
        assert_eq!(result["total"].as_u64(), Some(5));
        assert_eq!(result["more"].as_bool(), Some(true));
        let n = result["items"].as_array().unwrap().len();
        assert!((1..5).contains(&n));
        assert_eq!(
            scope
                .decode(result["cursor"].as_str().unwrap())
                .unwrap()
                .offset,
            n as u64
        );
        assert!(result.get("cut").is_none());
        assert!(
            page(&items, 5, 5, &scope).unwrap()["items"]
                .as_array()
                .unwrap()
                .is_empty()
        );
        assert_eq!(
            page(&items, 6, 5, &scope).unwrap_err().field(),
            Some("cursor")
        );
        item.text = "é".repeat(ANSWER_MAX_BYTES);
        item.reason = "changed code://x ".repeat(ANSWER_MAX_BYTES / 8);
        let cut = page(&[item], 0, 5, &scope).unwrap();
        assert!(exo_json::to_string(&cut).len() <= ANSWER_MAX_BYTES);
        assert_eq!(cut["cut"].as_bool(), Some(true));
        assert!(cut.get("cursor").is_none());
        assert_eq!(cut["items"][0]["line_id"].as_str(), Some("0123456789ab"));
        assert!(cut["items"][0]["text"].as_str().unwrap().starts_with('é'));
    }

    #[test]
    fn inbox_tracks_current_reviews_and_lines_of_readable_notes_only() {
        let root = testkit::root("review-indexed");
        let config = exo_config::Config::load(&root.dir).unwrap();
        let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let mut tools = crate::Tools::new();
        let mut ctx = test_ctx(&mut tools, &root, &config, &caller);
        let vault = root.dir.join("vaults/person/alex");
        let hidden = root.dir.join("vaults/person/blake");
        fs::create_dir_all(&hidden).unwrap();
        let claim = "- [idea] A guess #hunch";
        let id = exo_hash::line_id(claim);
        let note = format!("# Example\n\n{claim}\n");
        let endorsement = format!(
            "# Checked\n\n- [endorsed] Checked [[Example#^{id}]] #stated (unsourced - owner fiat, review)\n"
        );
        fs::write(vault.join("example.md"), &note).unwrap();
        fs::write(hidden.join("checked.md"), &endorsement).unwrap();
        crate::sync::sync_vault(&root.dir, &config).unwrap();
        let listed = answer(&mut ctx, &Map::new()).unwrap();
        assert_eq!(listed["total"].as_u64(), Some(3));
        assert_eq!(listed["items"][1]["text"].as_str(), Some(claim));
        assert_eq!(
            listed["items"][2]["reason"].as_str(),
            Some("unreviewed #hunch")
        );
        let mut args = ObjectBuilder::new().field("limit", "1").into_map();
        let first = answer(&mut ctx, &args).unwrap();
        args.insert("cursor", first["cursor"].clone());
        args.insert("limit", "5");
        let rest = answer(&mut ctx, &args).unwrap();
        assert_eq!(rest["items"].as_array().unwrap().len(), 2);
        args.insert("kind", "defect");
        assert_eq!(answer(&mut ctx, &args).unwrap_err().field(), Some("cursor"));
        args.remove("kind");
        fs::write(hidden.join("private.md"), "# Secret\n\n- [fact] hidden\n").unwrap();
        crate::sync::sync_vault(&root.dir, &config).unwrap();
        assert_eq!(answer(&mut ctx, &args).unwrap(), rest);
        fs::write(
            vault.join("example.md"),
            format!("{note}- [fact] new gap\n"),
        )
        .unwrap();
        assert_eq!(answer(&mut ctx, &args).unwrap_err().code, "cursor_expired");
        fs::write(vault.join("example.md"), &note).unwrap();
        assert_eq!(answer(&mut ctx, &args).unwrap(), rest);
        fs::write(vault.join("checked.md"), &endorsement).unwrap();
        let reviewed = answer(&mut ctx, &Map::new()).unwrap();
        assert_eq!(reviewed["total"].as_u64(), Some(1));
        fs::remove_file(store::vault_index_path(&root.dir)).unwrap();
        let mut second = crate::Tools::new();
        let mut fresh = test_ctx(&mut second, &root, &config, &caller);
        assert_eq!(answer(&mut fresh, &Map::new()).unwrap(), reviewed);
        assert!(require_item(&mut ctx, "person/alex", "example.md", &id).is_err());
        crate::sync::sync_vault(&root.dir, &config).unwrap();
        assert_eq!(answer(&mut ctx, &args).unwrap_err().code, "cursor_expired");
        assert_eq!(
            answer(&mut ctx, &Map::new()).unwrap()["total"].as_u64(),
            Some(1)
        );
    }
}
