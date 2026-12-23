//! GET /api/graph. The overview covers every vault in the caller's reach,
//! including empty ones. A vault page groups derived notes by top folder.
//! Only rows obtained through the caller's Gate supply string ids.

use std::collections::{BTreeMap, BTreeSet};

use exo_cli::fit::ANSWER_MAX_BYTES;
use exo_history::when::WhenDate;
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::ToolResult;
use exo_notes::drift::{DriftState, Target};
use exo_notes::gate::{Gate, VNote};
use exo_notes::rows::{ObsRow, kind_of, layer_of, provenance_of};
use exo_notes::strings::Strings;
use exo_vault::{Layer, NoteDate, Provenance};
use exo_write::{AuthorKind, Clock};

use crate::Ctx;
use crate::call::Call;
use crate::cursor::{CursorScope, HeadKey, Position};
use crate::drift::DriftEngine;
use crate::err::{Result, internal, invalid, not_found};
use crate::localtime::LocalClock;
use crate::store;
use crate::support::json_len;

pub const PAGE_NOTES: usize = 200;

const KEEP: [&str; 12] = [
    "vaults", "folders", "notes", "id", "path", "vault", "note", "kind", "repo", "cursor", "input",
    "date",
];

/// A malformed id and a vault outside the caller's reach read alike. The list
/// comes from the config, so a vault with no directory yet is still readable.
pub(crate) fn check_vault(vault: &str, readable: &[String]) -> Result<()> {
    if readable.iter().any(|id| id == vault) {
        return Ok(());
    }
    Err(not_found(&format!(
        "no vault {vault:?} that you can read; GET /api/session lists yours"
    )))
}

pub fn answer(ctx: &mut Ctx<'_>, args: &Map) -> ToolResult {
    let call = Call {
        tool: "graph",
        args,
        given: args,
    };
    let input = call.str("as_of");
    let day = input.map(as_of_day).transpose()?;
    let vault = call.str("vault");
    if vault.is_none() {
        if call.has("folder") {
            return Err(invalid(
                "folder",
                "names a folder of one vault: give vault as well",
            ));
        }
        if call.has("cursor") {
            return Err(invalid(
                "cursor",
                "only a vault's note list is paged: give the vault the cursor came with",
            ));
        }
    }
    let readable = ctx.readable_vaults();
    if let Some(name) = vault {
        check_vault(name, &readable)?;
    }
    let folder = call.str("folder").map(folder_prefix).transpose()?;
    let resolved = match (input, &day) {
        (Some(input), Some(day)) => Some(
            ObjectBuilder::new()
                .field("input", input)
                .field("date", day)
                .build(),
        ),
        _ => None,
    };

    // Match search and status even before the background indexer catches up.
    ctx.notes.refresh(ctx.root_dir, ctx.config)?;
    let snapshot = ctx
        .notes
        .snapshot(&ctx.notes.documents(), &ctx.repo_ids())?;
    let reach = ctx.reach();
    let gate = Gate::new(&snapshot, &reach);
    let atlas = Atlas {
        strings: snapshot.index().strings(),
        day: day.as_deref(),
        today: LocalClock.today().first_day(),
        resolved,
    };
    let mut answer = match vault {
        None => atlas.overview(&gate, &readable),
        Some(name) => {
            let scope = CursorScope::new("graph", args, &index_heads(ctx, &gate));
            let start = match call.cursor() {
                Some(cursor) => usize::try_from(scope.decode(cursor)?.offset).unwrap_or(usize::MAX),
                None => 0,
            };
            let mut engine = DriftEngine::new(ctx.root_dir, ctx.config, ctx.views, ctx.drift);
            atlas.vault(&gate, name, folder.as_deref(), start, &scope, &mut engine)?
        }
    };
    fit(&mut answer, &KEEP)?;
    Ok(answer)
}

fn as_of_day(input: &str) -> Result<String> {
    match WhenDate::parse(input.trim()) {
        Some(when) => Ok(NoteDate::from_unix(when.lower_unix()).first_day()),
        None => Err(invalid(
            "as_of",
            &format!(
                "{input:?} is not a date: the atlas takes YYYY-MM-DD or an RFC 3339 time; \
             a ref or a commit names code, not a day of notes"
            ),
        )),
    }
}

fn folder_prefix(folder: &str) -> Result<String> {
    let trimmed = folder.trim_matches('/');
    for part in trimmed.split('/') {
        if matches!(part, "" | "." | "..") {
            return Err(invalid(
                "folder",
                &format!(
                    "{folder:?} is not a folder path: segments separated by '/', no '.' or '..'"
                ),
            ));
        }
    }
    Ok(format!("{trimmed}/"))
}

fn top_folder(path: &str) -> &str {
    match path.split_once('/') {
        Some((top, _)) => top,
        None => "",
    }
}

/// The heads used by links. The digest includes every readable note, in
/// (vault, path) order, even for a page of a single folder.
fn index_heads(ctx: &Ctx<'_>, gate: &Gate<'_>) -> Vec<HeadKey> {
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
    let mut bytes = Vec::new();
    for vault in gate.vaults() {
        for note in vault.notes() {
            bytes.extend_from_slice(vault.name().as_bytes());
            bytes.push(0);
            bytes.extend_from_slice(note.path().as_bytes());
            bytes.push(0);
            bytes.extend_from_slice(&note.row().checksum);
            bytes.push(b'\n');
        }
    }
    if let Some(digest) = exo_git::Oid::from_bytes(&exo_hash::sha256(&bytes)) {
        heads.push(HeadKey::new("", "vault", digest));
    }
    heads
}

fn valid_on(from: Option<&str>, to: Option<&str>, day: &str, undated_holds: bool) -> bool {
    let started = match from {
        Some(from) => from <= day,
        None => undated_holds,
    };
    started && to.is_none_or(|end| day < end)
}

struct Atlas<'a> {
    strings: &'a Strings,
    day: Option<&'a str>,
    today: String,
    resolved: Option<Value>,
}

impl Atlas<'_> {
    fn valid(&self, obs: &ObsRow) -> bool {
        valid_on(
            self.strings.opt(obs.valid_from),
            self.strings.opt(obs.valid_to),
            self.day.unwrap_or(&self.today),
            self.day.is_none(),
        )
    }

    fn ticks(&self, note: VNote<'_>, ticks: &mut BTreeSet<String>) {
        for obs in note.obs() {
            if self.day.is_some() && !self.valid(obs) {
                continue;
            }
            for id in [obs.valid_from, obs.valid_to] {
                if let Some(date) = self.strings.opt(id) {
                    ticks.insert(date.to_string());
                }
            }
        }
    }

    fn reefs(&self, note: VNote<'_>, repos: &mut BTreeSet<String>) {
        for link in note.links() {
            repos.insert(self.strings.get(link.repo).to_string());
        }
    }

    fn overview(&self, gate: &Gate<'_>, readable: &[String]) -> Value {
        let mut vaults = Vec::new();
        let mut repos = BTreeSet::new();
        let mut ticks = BTreeSet::new();
        for id in readable {
            let mut count = 0usize;
            if let Some(vault) = gate.vault(id) {
                for note in vault.notes() {
                    if layer_of(note.row().layer) == Some(Layer::Derived) {
                        count += 1;
                    }
                    self.reefs(note, &mut repos);
                    self.ticks(note, &mut ticks);
                }
            }
            vaults.push(
                ObjectBuilder::new()
                    .field("id", id)
                    .field("notes", count)
                    .build(),
            );
        }
        ObjectBuilder::new()
            .field("vaults", vaults)
            .field("reefs", reefs_json(repos))
            .field("edges", Value::Array(Vec::new()))
            .field("ticks", ticks.into_iter().collect::<Vec<_>>())
            .field("more", false)
            .field_opt("resolved", self.resolved.clone())
            .build()
    }

    fn vault(
        &self,
        gate: &Gate<'_>,
        name: &str,
        folder: Option<&str>,
        start: usize,
        scope: &CursorScope,
        engine: &mut DriftEngine<'_>,
    ) -> ToolResult {
        let mut notes = Vec::new();
        let mut sources = Vec::new();
        let mut counts = BTreeMap::<&str, usize>::new();
        let mut repos = BTreeSet::new();
        let mut ticks = BTreeSet::new();
        // A relation can point outside the selected folder or page.
        let mut valid_notes = BTreeSet::new();
        if self.day.is_some() {
            for readable in gate.vaults() {
                for note in readable.notes() {
                    if note.obs().iter().any(|obs| self.valid(obs)) {
                        valid_notes.insert((note.vault_name(), note.path()));
                    }
                }
            }
        }
        if let Some(vault) = gate.vault(name) {
            for note in vault.notes() {
                self.reefs(note, &mut repos);
                if layer_of(note.row().layer) == Some(Layer::Source) {
                    if start == 0 {
                        sources.push(
                            ObjectBuilder::new()
                                .field("path", note.path())
                                .field("title", note.title())
                                .build(),
                        );
                    }
                    continue;
                }
                if start == 0 {
                    *counts.entry(top_folder(note.path())).or_default() += 1;
                }
                if folder.is_none_or(|prefix| note.path().starts_with(prefix)) {
                    self.ticks(note, &mut ticks);
                    notes.push(note);
                }
            }
        }
        let remaining = notes
            .get(start..)
            .ok_or_else(|| invalid("cursor", "is past the end of the note list"))?;
        let mut index = Vec::new();
        for (path, n) in counts {
            index.push(
                ObjectBuilder::new()
                    .field("path", path)
                    .field("notes", n)
                    .build(),
            );
        }
        let vault = ObjectBuilder::new()
            .field("id", name)
            .field("notes", notes.len())
            .field("sources", sources)
            .field_if(start == 0, "folder_index", index);
        let base = ObjectBuilder::new()
            .field("reefs", reefs_json(repos))
            .field("ticks", ticks.into_iter().collect::<Vec<_>>())
            .field_opt("resolved", self.resolved.clone());

        let mut take = PAGE_NOTES.min(remaining.len());
        loop {
            let shown = &remaining[..take];
            let mut folders = BTreeMap::<&str, Vec<Value>>::new();
            for &note in shown {
                folders
                    .entry(top_folder(note.path()))
                    .or_default()
                    .push(self.summary(note, engine));
            }
            let mut groups = Vec::new();
            for (path, list) in folders {
                groups.push(
                    ObjectBuilder::new()
                        .field("path", path)
                        .field("notes", list)
                        .build(),
                );
            }
            let end = start + take;
            let more = end < notes.len();
            let mut page = base
                .clone()
                .field(
                    "vaults",
                    vec![vault.clone().field("folders", groups).build()],
                )
                .field("more", more);
            if more {
                page = page.field("cursor", scope.encode(&Position::at(end as u64)));
            }
            let edges = self.edges(shown, &valid_notes);
            let mut answer = page.field("edges", edges).build();
            if json_len(&answer) <= ANSWER_MAX_BYTES {
                return Ok(answer);
            }
            if take <= 1 {
                cut_edges(&mut answer);
                return Ok(answer);
            }
            take = take.div_ceil(2);
        }
    }

    fn summary(&self, note: VNote<'_>, engine: &mut DriftEngine<'_>) -> Value {
        let mut valid_lines = 0usize;
        let mut categories = BTreeSet::new();
        let (mut stated, mut inferred, mut hunch, mut none) = (0usize, 0usize, 0usize, 0usize);
        let (mut human, mut ai) = (0usize, 0usize);
        let mut ids = BTreeSet::new();
        for obs in note.obs() {
            ids.insert(obs.line_id);
            if self.valid(obs) {
                valid_lines += 1;
            } else if self.day.is_some() {
                continue;
            }
            categories.insert(exo_vault::parse::canonical_category(
                self.strings.get(obs.category),
            ));
            match provenance_of(obs.provenance).flatten() {
                Some(Provenance::Stated) => stated += 1,
                Some(Provenance::Inferred) => inferred += 1,
                Some(Provenance::Hunch) => hunch += 1,
                None => none += 1,
            }
            match note
                .author_by_id(obs)
                .and_then(|author| kind_of(author.kind))
            {
                Some(AuthorKind::Human) => human += 1,
                Some(AuthorKind::Ai | AuthorKind::Mixed) => ai += 1,
                _ => {}
            }
        }
        // Supersession, drift and the presence of citations are current even
        // while the atlas is displaying the lines valid on a past day.
        let mut superseded = 0usize;
        for (_, rel) in note.incoming() {
            if self.strings.get(rel.type_) == "supersedes" && ids.remove(&rel.to_line_id) {
                superseded += 1;
            }
        }
        let mut drifted = 0usize;
        for link in note.links() {
            let target = Target {
                repo: self.strings.get(link.repo).to_string(),
                repo_known: link.repo_known,
                path: self.strings.get(link.path).to_string(),
                fragment: self.strings.opt(link.fragment).map(str::to_string),
                commit: self.strings.get(link.commit).to_string(),
            };
            if engine.check(&target).state != DriftState::None {
                drifted += 1;
            }
        }
        let cites = note
            .rels()
            .iter()
            .any(|rel| self.strings.get(rel.type_) == "src" && note.target(rel).is_some());
        let prov = ObjectBuilder::new()
            .field("stated", stated)
            .field("inferred", inferred)
            .field("hunch", hunch)
            .field("none", none)
            .build();
        let kinds = ObjectBuilder::new()
            .field("human", human)
            .field("ai", ai)
            .build();
        ObjectBuilder::new()
            .field("vault", note.vault_name())
            .field("path", note.path())
            .field("title", note.title())
            .field("lines", note.obs().len())
            .field("valid_lines", valid_lines)
            .field("cites", cites)
            .field("anchored", !note.links().is_empty())
            .field("prov", prov)
            .field("kinds", kinds)
            .field("categories", categories.into_iter().collect::<Vec<_>>())
            .field("drifted", drifted)
            .field("superseded", superseded)
            .build()
    }

    /// Pointers in the relations section have no observation to date.
    fn shown(&self, note: VNote<'_>, line: u32) -> bool {
        if self.day.is_none() {
            return true;
        }
        let obs = note.obs();
        match obs.binary_search_by_key(&line, |row| row.line) {
            Ok(at) => self.valid(&obs[at]),
            Err(_) => true,
        }
    }

    /// Relation and citation edges precede anchors, each in note and line
    /// order. Collapse duplicates after the date filter, keeping the first.
    fn edges(&self, notes: &[VNote<'_>], valid_notes: &BTreeSet<(&str, &str)>) -> Vec<Value> {
        let mut edges = Vec::new();
        let mut bytes = 0usize;
        for &note in notes {
            let mut seen = BTreeSet::new();
            for rel in note.rels() {
                let kind = self.strings.get(rel.type_);
                if matches!(kind, "supersedes" | "endorses") {
                    continue;
                }
                let Some(to) = note.target(rel) else { continue };
                let citation = kind == "src";
                if citation {
                    if !self.shown(note, rel.line) {
                        continue;
                    }
                } else if self.day.is_some()
                    && !(valid_notes.contains(&(note.vault_name(), note.path()))
                        && valid_notes.contains(&(to.vault_name(), to.path())))
                {
                    continue;
                }
                if !seen.insert((kind, to.vault_name(), to.path())) {
                    continue;
                }
                let edge = ObjectBuilder::new()
                    .field("kind", if citation { "citation" } else { "relation" })
                    .field("from", endpoint(note))
                    .field("to", endpoint(to))
                    .field_if(!citation, "name", kind)
                    .build();
                bytes = bytes.saturating_add(json_len(&edge));
                edges.push(edge);
                // One edge beyond the budget suffices to force a smaller page.
                if bytes > ANSWER_MAX_BYTES {
                    return edges;
                }
            }
        }
        for &note in notes {
            let mut seen = BTreeSet::new();
            for link in note.links() {
                if !self.shown(note, link.line) || !seen.insert(link.repo) {
                    continue;
                }
                let edge = ObjectBuilder::new()
                    .field("kind", "anchor")
                    .field("from", endpoint(note))
                    .field(
                        "to",
                        ObjectBuilder::new()
                            .field("repo", self.strings.get(link.repo))
                            .build(),
                    )
                    .build();
                bytes = bytes.saturating_add(json_len(&edge));
                edges.push(edge);
                if bytes > ANSWER_MAX_BYTES {
                    return edges;
                }
            }
        }
        edges
    }
}

fn endpoint(note: VNote<'_>) -> Value {
    ObjectBuilder::new()
        .field("vault", note.vault_name())
        .field("note", note.path())
        .build()
}

fn reefs_json(repos: BTreeSet<String>) -> Value {
    let mut out = Vec::new();
    for repo in repos {
        out.push(ObjectBuilder::new().field("repo", repo).build());
    }
    Value::Array(out)
}

/// Keep the longest prefix of edges that fits, including the cut marker and
/// cursor in the measurement. The empty array already accounts for both brackets.
fn cut_edges(answer: &mut Value) {
    let Some(map) = answer.as_object_mut() else {
        return;
    };
    map.insert("cut", true);
    let Some(Value::Array(edges)) = map.insert("edges", Value::Array(Vec::new())) else {
        return;
    };
    let mut size = json_len(answer);
    if let Some(kept) = answer.get_mut("edges").and_then(Value::as_array_mut) {
        for edge in edges {
            size = size
                .saturating_add(json_len(&edge))
                .saturating_add(usize::from(!kept.is_empty()));
            if size > ANSWER_MAX_BYTES {
                break;
            }
            kept.push(edge);
        }
    }
}

/// The UI read routes keep page members and their identifiers intact. Halve
/// the largest other string or list, in JSON key order on ties.
pub(crate) fn fit(answer: &mut Value, keep: &[&str]) -> Result<()> {
    answer.sort_all_keys();
    while json_len(answer) > ANSWER_MAX_BYTES {
        if let Some(map) = answer.as_object_mut() {
            map.insert("cut", true);
            map.sort_keys();
        }
        let mut best = (0, String::new());
        largest(answer, keep, "", 0, &mut best);
        if best.0 == 0 {
            return Err(internal(&format!(
                "the answer does not fit {ANSWER_MAX_BYTES} bytes"
            )));
        }
        match answer.pointer_mut(&best.1) {
            Some(Value::String(text)) => {
                let mut end = text.len() / 2;
                while !text.is_char_boundary(end) {
                    end -= 1;
                }
                text.truncate(end);
            }
            Some(Value::Array(items)) => items.truncate(items.len() / 2),
            _ => return Err(internal("the answer could not be shortened")),
        }
    }
    Ok(())
}

fn largest(value: &Value, keep: &[&str], path: &str, depth: usize, best: &mut (usize, String)) {
    if depth >= exo_cli::fit::MAX_DEPTH {
        return;
    }
    match value {
        Value::Object(map) => {
            for (key, child) in map {
                let next = format!("{path}/{}", key.replace('~', "~0").replace('/', "~1"));
                if !keep.contains(&key) {
                    let size = match child {
                        Value::String(text) => text.len(),
                        Value::Array(items) if !items.is_empty() => json_len(child),
                        _ => 0,
                    };
                    if size > best.0 {
                        *best = (size, next.clone());
                    }
                }
                largest(child, keep, &next, depth + 1, best);
            }
        }
        Value::Array(items) => {
            for (i, child) in items.iter().enumerate() {
                largest(child, keep, &format!("{path}/{i}"), depth + 1, best);
            }
        }
        _ => {}
    }
}

#[cfg(test)]
pub(crate) fn test_ctx<'a>(
    tools: &'a mut crate::Tools,
    root: &'a crate::testkit::TestRoot,
    config: &'a exo_config::Config,
    caller: &'a exo_access::Caller,
) -> Ctx<'a> {
    Ctx {
        root_dir: &root.dir,
        config,
        caller: Some(caller),
        client: None,
        role: "reader",
        views: &mut tools.views,
        notes: &mut tools.notes,
        drift: &mut tools.drift,
        reads: &mut tools.reads,
        session: &tools.session,
        session_started: tools.session_started,
        writes: &mut tools.writes,
        root_state: &tools.root_state,
        pending: tools.pending.as_deref(),
        config_error: None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Tools, sync::sync_vault, testkit};
    use std::fs;

    #[test]
    fn dates_folders_and_validity() {
        assert_eq!(as_of_day("2026-03-01").unwrap(), "2026-03-01");
        assert_eq!(
            as_of_day(" 2026-03-01T23:30:00-02:00 ").unwrap(),
            "2026-03-02"
        );
        for bad in [
            "main",
            "HEAD",
            "3c9d0e1f2a",
            "2026",
            "2026-03",
            "2026-02-30",
        ] {
            assert_eq!(as_of_day(bad).unwrap_err().field(), Some("as_of"));
        }
        assert_eq!(folder_prefix("decisions").unwrap(), "decisions/");
        assert_eq!(folder_prefix("/a/b/").unwrap(), "a/b/");
        for bad in ["", "/", "a//b", "../x", "a/./b"] {
            assert!(folder_prefix(bad).is_err());
        }
        assert_eq!(top_folder("a/b/c.md"), "a");
        assert_eq!(top_folder("c.md"), "");
        assert!(valid_on(Some("2026-01-01"), None, "2026-01-01", false));
        assert!(!valid_on(Some("2026-01-02"), None, "2026-01-01", false));
        assert!(valid_on(
            Some("2026-01-01"),
            Some("2026-02-01"),
            "2026-01-31",
            false
        ));
        assert!(!valid_on(
            Some("2026-01-01"),
            Some("2026-02-01"),
            "2026-02-01",
            false
        ));
        assert!(!valid_on(None, None, "2026-01-01", false));
        assert!(valid_on(None, None, "2026-01-01", true));
        assert!(!valid_on(None, Some("2025-01-01"), "2026-01-01", true));
    }

    #[test]
    fn shortening_keeps_endpoints_and_never_splits_a_character() {
        let edge = ObjectBuilder::new()
            .field("kind", "anchor")
            .field(
                "to",
                ObjectBuilder::new().field("repo", "x".repeat(1000)).build(),
            )
            .build();
        let mut page = ObjectBuilder::new()
            .field("edges", vec![edge; 400])
            .field("more", false)
            .build();
        cut_edges(&mut page);
        assert_eq!(page.get("cut"), Some(&Value::Bool(true)));
        let kept = page.get("edges").unwrap().as_array().unwrap().len();
        assert!((1..400).contains(&kept));
        assert!(json_len(&page) <= ANSWER_MAX_BYTES);
        let mut big = ObjectBuilder::new()
            .field("title", "€".repeat(ANSWER_MAX_BYTES + 1))
            .field("path", "a.md")
            .build();
        fit(&mut big, &KEEP).unwrap();
        assert!(json_len(&big) <= ANSWER_MAX_BYTES);
        assert_eq!(big.get("path").and_then(Value::as_str), Some("a.md"));
        let mut fixed = ObjectBuilder::new()
            .field("cursor", "c".repeat(ANSWER_MAX_BYTES))
            .build();
        assert_eq!(fit(&mut fixed, &KEEP).unwrap_err().code, "internal");
    }

    #[test]
    fn atlas_uses_readable_notes_and_dates_edges_by_their_lines() {
        let root = testkit::root("atlas");
        let config = exo_config::Config::load(&root.dir).unwrap();
        let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let mut tools = Tools::new();
        let mut ctx = test_ctx(&mut tools, &root, &config, &caller);
        let initial = answer(&mut ctx, &Map::new()).unwrap();
        assert_eq!(initial.pointer("/vaults/2/notes"), Some(&Value::from(1)));
        let dir = root.dir.join("vaults/person/alex");
        fs::create_dir_all(dir.join("sources")).unwrap();
        fs::write(
            dir.join("sources/interview.md"),
            "---\ntitle: Interview\n---\n# Interview\n",
        )
        .unwrap();
        let old = "- [fact] @effective[2025-01-01,2025-06-01) Old #inferred src:[[Interview]]";
        fs::write(
            dir.join("policies.md"),
            format!(
                "# Policies\n\n## Observations\n\n{old}\n\
             - [fact] New #stated src:[[Interview]] (by:alex 2026-01-01)\n\
             - [idea] code://example.test/acme/absent/x.rs#L1@1234567 #hunch\n\
             - [superseded] Later [[Policies#^{}]] #stated\n\
             \n## Relations\n\n- depends_on [[Ledger]]\n",
                exo_hash::line_id(old)
            ),
        )
        .unwrap();
        let hidden = root.dir.join("vaults/person/blake");
        fs::create_dir_all(&hidden).unwrap();
        fs::write(
            hidden.join("secret.md"),
            "# Hidden\n- [fact] code://hidden.test/z/a@1234567\n",
        )
        .unwrap();
        let overview = answer(&mut ctx, &Map::new()).unwrap();
        assert_eq!(overview.pointer("/vaults/2/notes"), Some(&Value::from(2)));
        assert_eq!(overview.pointer("/vaults/1/notes"), Some(&Value::from(0)));
        assert!(overview.pointer("/vaults/0/folders").is_none());
        assert!(!overview.to_string().contains("hidden"));
        for bad in ["person/blake", "person/noone", "bad"] {
            let args = ObjectBuilder::new().field("vault", bad).into_map();
            assert_eq!(answer(&mut ctx, &args).unwrap_err().code, "not_found");
        }
        let mut args = ObjectBuilder::new()
            .field("vault", "person/alex")
            .into_map();
        let page = answer(&mut ctx, &args).unwrap();
        let summary = page.pointer("/vaults/0/folders/0/notes/0").unwrap();
        assert_eq!(summary.get("lines"), Some(&Value::from(4)));
        assert_eq!(summary.get("superseded"), Some(&Value::from(1)));
        assert_eq!(summary.get("drifted"), Some(&Value::from(1)));
        assert_eq!(
            summary.get("categories"),
            Some(&Value::from(vec!["fact", "idea", "supersedes"]))
        );
        assert_eq!(
            page.pointer("/vaults/0/sources/0/title")
                .and_then(Value::as_str),
            Some("Interview")
        );
        assert_eq!(page.get("edges").unwrap().as_array().unwrap().len(), 3);
        args.insert("as_of", "2025-03-01");
        let past = answer(&mut ctx, &args).unwrap();
        assert_eq!(
            past.pointer("/resolved/date"),
            Some(&Value::from("2025-03-01"))
        );
        assert_eq!(
            past.get("ticks"),
            Some(&Value::from(vec!["2025-01-01", "2025-06-01"]))
        );
        assert_eq!(past.get("edges").unwrap().as_array().unwrap().len(), 1);
        assert_eq!(
            past.pointer("/edges/0/kind"),
            Some(&Value::from("citation"))
        );
        let note = past.pointer("/vaults/0/folders/0/notes/0").unwrap();
        assert_eq!(note.get("valid_lines"), Some(&Value::from(1)));
        assert_eq!(note.pointer("/prov/inferred"), Some(&Value::from(1)));
        assert_eq!(note.get("drifted"), Some(&Value::from(1)));
        fs::remove_dir_all(&root.dir).unwrap();
    }

    #[test]
    fn folder_index_and_cursor_scope_cover_more_than_the_page() {
        let root = testkit::root("atlas-pages");
        let config = exo_config::Config::load(&root.dir).unwrap();
        let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let mut tools = Tools::new();
        let mut ctx = test_ctx(&mut tools, &root, &config, &caller);
        let dir = root.dir.join("vaults/person/alex/many");
        fs::create_dir_all(&dir).unwrap();
        for i in 0..=PAGE_NOTES {
            fs::write(dir.join(format!("{i:03}.md")), "# Item\n- [fact] item\n").unwrap();
        }
        sync_vault(&root.dir, &config).unwrap();
        for field in ["folder", "cursor"] {
            let args = ObjectBuilder::new().field(field, "many").into_map();
            assert_eq!(answer(&mut ctx, &args).unwrap_err().field(), Some(field));
        }
        let mut args = ObjectBuilder::new()
            .field("vault", "person/alex")
            .field("folder", "many")
            .into_map();
        let first = answer(&mut ctx, &args).unwrap();
        assert_eq!(
            first.pointer("/vaults/0/folder_index/0/path"),
            Some(&Value::from("decisions"))
        );
        assert_eq!(
            first
                .pointer("/vaults/0/folders/0/notes")
                .unwrap()
                .as_array()
                .unwrap()
                .len(),
            PAGE_NOTES
        );
        args.insert("cursor", first.get("cursor").unwrap().clone());
        let last = answer(&mut ctx, &args).unwrap();
        assert!(last.pointer("/vaults/0/folder_index").is_none());
        assert_eq!(last.get("more"), Some(&Value::Bool(false)));
        assert_eq!(
            last.pointer("/vaults/0/folders/0/notes/0/path"),
            Some(&Value::from("many/200.md"))
        );
        let mut other = args.clone();
        other.insert("as_of", "2025-01-01");
        assert_eq!(
            answer(&mut ctx, &other).unwrap_err().field(),
            Some("cursor")
        );
        let hidden = root.dir.join("vaults/person/blake");
        fs::create_dir_all(&hidden).unwrap();
        fs::write(hidden.join("private.md"), "# Private\n").unwrap();
        sync_vault(&root.dir, &config).unwrap();
        assert_eq!(answer(&mut ctx, &args).unwrap(), last);
        fs::write(root.dir.join("vaults/person/alex/another.md"), "# Extra\n").unwrap();
        assert_eq!(answer(&mut ctx, &args).unwrap_err().code, "cursor_expired");
        fs::remove_dir_all(&root.dir).unwrap();
    }
}
