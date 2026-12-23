//! GET /api/activity. The same current snapshot as read gives both the
//! attribution of observation lines and their text. A keyset cursor stays
//! valid across edits and new writes.

use std::cmp::Reverse;
use std::collections::BTreeMap;

use exo_cli::fit::ANSWER_MAX_BYTES;
use exo_history::when::{WhenDate, format_rfc3339};
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::ToolResult;
use exo_notes::gate::Gate;
use exo_notes::out::AuthorOut;
use exo_notes::rows::{
    AuthorRow, ObsRow, identity_trust_of, kind_of, origin_of, provenance_of, trust_of,
};
use exo_notes::strings::Strings;
use exo_vault::Provenance;
use exo_write::{AuthorKind, AuthorOrigin};

use crate::Ctx;
use crate::call::Call;
use crate::cursor::{CursorScope, Position};
use crate::err::{self, Result, invalid};
use crate::graph::{check_vault, fit};
use crate::noteline::author_json;
use crate::support::json_len;

pub const DEFAULT_LIMIT: usize = 50;
pub const MAX_LIMIT: usize = 200;

const KEEP: [&str; 11] = [
    "writes",
    "t",
    "write_id",
    "author",
    "vault",
    "note",
    "lines",
    "line_id",
    "category",
    "provenance",
    "cursor",
];

/// Most recent first, then vault and write id in ascending order, including
/// when a number of sessions wrote during the same second.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
struct Place {
    time: Reverse<i64>,
    vault: String,
    id: String,
}

impl Place {
    fn decode(position: Position) -> Result<Place> {
        let bad = || invalid("cursor", "is not a cursor this server issued");
        let state = position.state.ok_or_else(bad)?;
        Ok(Place {
            time: Reverse(state.get("t").and_then(Value::as_i64).ok_or_else(bad)?),
            vault: state
                .get("v")
                .and_then(Value::as_str)
                .ok_or_else(bad)?
                .to_string(),
            id: state
                .get("w")
                .and_then(Value::as_str)
                .ok_or_else(bad)?
                .to_string(),
        })
    }

    fn position(&self) -> Position {
        let state = ObjectBuilder::new()
            .field("t", self.time.0)
            .field("v", &self.vault)
            .field("w", &self.id)
            .build();
        Position {
            offset: 0,
            state: Some(state),
        }
    }
}

fn bound(field: &str, text: &str) -> Result<i64> {
    let date = WhenDate::parse(text)
        .ok_or_else(|| invalid(field, "is a day (YYYY-MM-DD) or an RFC 3339 time"))?;
    Ok(if field == "until" {
        date.upper_unix()
    } else {
        date.lower_unix()
    })
}

struct Filter<'a> {
    vault: Option<&'a str>,
    agent: Option<&'a str>,
    provenance: Option<Provenance>,
    since: Option<i64>,
    until: Option<i64>,
    after: Option<Place>,
}

pub fn answer(ctx: &mut Ctx<'_>, args: &Map) -> ToolResult {
    let call = Call {
        tool: "activity",
        args,
        given: args,
    };
    let limit = match call.str("limit") {
        None => DEFAULT_LIMIT,
        Some(text) => match text.parse::<usize>() {
            Ok(n) if (1..=MAX_LIMIT).contains(&n) => n,
            _ => return Err(invalid("limit", "is a whole number from 1 to 200")),
        },
    };
    let provenance = match call.str("provenance") {
        None => None,
        Some(p) => Some(
            Provenance::parse(p)
                .ok_or_else(|| invalid("provenance", "is one of stated, inferred and hunch"))?,
        ),
    };
    let since = call.str("since").map(|s| bound("since", s)).transpose()?;
    let until = call.str("until").map(|s| bound("until", s)).transpose()?;
    let vault = call.str("vault");
    if let Some(name) = vault {
        check_vault(name, &ctx.readable_vaults())?;
    }
    let scope = CursorScope::new("activity", args, &[]);
    let after = match call.cursor() {
        Some(cursor) => Some(Place::decode(scope.decode(cursor)?)?),
        None => None,
    };
    let filter = Filter {
        vault,
        agent: call.str("agent"),
        provenance,
        since,
        until,
        after,
    };

    ctx.notes.refresh(ctx.root_dir, ctx.config)?;
    let snapshot = ctx
        .notes
        .snapshot(&ctx.notes.documents(), &ctx.repo_ids())?;
    let reach = ctx.reach();
    let gate = Gate::new(&snapshot, &reach);
    let strings = snapshot.index().strings();
    let mut found = writes(&gate, strings, &filter, limit + 1);
    let more = found.len() > limit;
    if more {
        found.pop_last();
    }
    let mut rows = Vec::new();
    let mut notes = BTreeMap::new();
    for (place, write) in found {
        let key = (place.vault.clone(), write.path);
        let texts = match notes.entry(key) {
            std::collections::btree_map::Entry::Occupied(entry) => entry.into_mut(),
            std::collections::btree_map::Entry::Vacant(entry) => {
                entry.insert(scan(&gate, &place.vault, write.path)?)
            }
        };
        let row = write.json(&place, strings, texts);
        rows.push((place, row));
    }
    page(rows, more, &scope)
}

struct Write<'a> {
    path: &'a str,
    author: &'a AuthorRow,
    lines: Vec<&'a ObsRow>,
}

/// Start with observations, so an abandoned or relations-only write cannot
/// enter the list. Keep only the first count places, with their lines in
/// note order. The join is on the write's author, even if a line was edited.
fn writes<'a>(
    gate: &'a Gate<'a>,
    strings: &Strings,
    filter: &Filter<'_>,
    count: usize,
) -> BTreeMap<Place, Write<'a>> {
    let mut found = BTreeMap::new();
    for vault in gate.vaults() {
        if filter.vault.is_some_and(|name| name != vault.name()) {
            continue;
        }
        let authors = vault.authors();
        for note in vault.notes() {
            for obs in note.obs() {
                let Some(write) = note.write(obs) else {
                    continue;
                };
                let row = write.row();
                if row.note_path != note.row().path
                    || filter.since.is_some_and(|t| row.time < t)
                    || filter.until.is_some_and(|t| row.time > t)
                    || (filter.provenance.is_some()
                        && filter.provenance != provenance_of(obs.provenance).flatten())
                {
                    continue;
                }
                let Ok(at) =
                    authors.binary_search_by_key(&(row.author_id, 0), |a| (a.id, a.shadow))
                else {
                    continue;
                };
                let author = &authors[at];
                if !matches!(
                    kind_of(author.kind),
                    Some(AuthorKind::Ai | AuthorKind::Mixed)
                ) {
                    continue;
                }
                if let Some(agent) = filter.agent {
                    let actor = strings.get(author.actor);
                    let name = match actor.split_once(':') {
                        Some((_, name)) => name,
                        None => actor,
                    };
                    if actor != agent && name != agent {
                        continue;
                    }
                }
                let place = Place {
                    time: Reverse(row.time),
                    vault: vault.name().to_string(),
                    id: write.id().to_string(),
                };
                if filter.after.as_ref().is_some_and(|after| place <= *after) {
                    continue;
                }
                let entry = found.entry(place).or_insert_with(|| Write {
                    path: note.path(),
                    author,
                    lines: Vec::new(),
                });
                entry.lines.push(obs);
                if found.len() > count {
                    found.pop_last();
                }
            }
        }
    }
    found
}

/// One detailed read per note per page, joined by line id.
fn scan(gate: &Gate<'_>, vault: &str, path: &str) -> Result<BTreeMap<String, String>> {
    let mut out = BTreeMap::new();
    let read = match exo_notes::read::read(gate, Some(vault), path, None, u32::MAX, true) {
        Ok(result) => result,
        Err(exo_notes::error::Error::NotFound(_)) => return Ok(out),
        Err(error) => return Err(err::notes(&error)),
    };
    let lines: Vec<&str> = read.text.split('\n').collect();
    for obs in read.lines.unwrap_or_default() {
        let Some(id) = obs.loc.line_id() else {
            continue;
        };
        let Some(at) = obs.loc.first_line().checked_sub(1) else {
            continue;
        };
        if let Some(text) = lines.get(at as usize) {
            out.insert(id.to_string(), text.trim_end_matches('\r').to_string());
        }
    }
    Ok(out)
}

impl Write<'_> {
    fn json(&self, place: &Place, strings: &Strings, texts: &BTreeMap<String, String>) -> Value {
        let mut lines = Vec::new();
        for obs in &self.lines {
            let id = strings.get(obs.line_id);
            if let Some(text) = texts.get(id) {
                let provenance = provenance_of(obs.provenance).flatten().map(|p| p.as_str());
                lines.push(
                    ObjectBuilder::new()
                        .field("line_id", id)
                        .field("category", strings.get(obs.category))
                        .field("provenance", provenance)
                        .field("text", text)
                        .build(),
                );
            }
        }
        ObjectBuilder::new()
            .field("t", format_rfc3339(place.time.0))
            .field("write_id", &place.id)
            .field("author", author_json(&author(strings, self.author)))
            .field("vault", &place.vault)
            .field("note", self.path)
            .field("lines", lines)
            .build()
    }
}

fn author(strings: &Strings, row: &AuthorRow) -> AuthorOut {
    let mut owners = Vec::new();
    for pair in strings.get(row.owners).split("; ") {
        if let Some((agent, owner)) = pair.split_once('=') {
            owners.push((agent.to_string(), owner.to_string()));
        }
    }
    AuthorOut {
        id: strings.get(row.id).to_string(),
        kind: kind_of(row.kind).unwrap_or(AuthorKind::Unknown),
        actor: strings.get(row.actor).to_string(),
        chain: strings
            .get(row.chain)
            .split(" > ")
            .map(str::to_string)
            .collect(),
        owners,
        identity_trust: identity_trust_of(row.identity_trust)
            .unwrap_or(exo_access::IdentityTrust::Local),
        model: strings.opt(row.model).map(str::to_string),
        model_trust: trust_of(row.model_trust).flatten(),
        harness: strings.opt(row.harness).map(str::to_string),
        harness_trust: trust_of(row.harness_trust).flatten(),
        origin: origin_of(row.origin).unwrap_or(AuthorOrigin::Implicit),
    }
}

/// Measure with the cursor of the last write actually sent. The UI halves
/// the page before shortening any line text.
fn page(mut rows: Vec<(Place, Value)>, mut more: bool, scope: &CursorScope) -> ToolResult {
    loop {
        let mut page = ObjectBuilder::new().field("more", more);
        if more {
            if let Some((last, _)) = rows.last() {
                page = page.field("cursor", scope.encode(&last.position()));
            }
        }
        let mut writes = Vec::new();
        for (_, row) in &rows {
            writes.push(row.clone());
        }
        let mut answer = page.field("writes", writes).build();
        if rows.len() <= 1 || json_len(&answer) <= ANSWER_MAX_BYTES {
            fit(&mut answer, &KEEP)?;
            return Ok(answer);
        }
        rows.truncate(rows.len() / 2);
        more = true;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Tools, testkit};
    use exo_access::caller_from_flags;

    #[test]
    fn activity_rejects_malformed_bounds_and_filters() {
        let day = exo_history::when::parse_rfc3339("2026-12-21T00:00:00Z").unwrap();
        assert_eq!(bound("since", "2026-12-21").unwrap(), day);
        assert_eq!(bound("until", "2026-12-21").unwrap(), day + 86_399);
        assert_eq!(
            bound("since", "2026-12-21T10:00:00+01:00").unwrap(),
            day + 9 * 3600
        );
        for bad in ["2026-12-32", "2026-13-01", "yesterday", "2026-12-2", "HEAD"] {
            assert_eq!(bound("since", bad).unwrap_err().field(), Some("since"));
        }
        let root = testkit::root("activity-filters");
        let config = exo_config::Config::load(&root.dir).unwrap();
        let caller = caller_from_flags(&config.org, "person:alex", None).unwrap();
        let mut tools = Tools::new();
        let mut ctx = crate::graph::test_ctx(&mut tools, &root, &config, &caller);
        for (key, bad) in [
            ("limit", "0"),
            ("limit", "201"),
            ("limit", "ten"),
            ("limit", "999999999999999999999999"),
            ("since", "2026-02-30"),
            ("until", "2026-1-1"),
            ("provenance", "Stated"),
            ("provenance", "stated,hunch"),
            ("cursor", "bad"),
        ] {
            let args = ObjectBuilder::new().field(key, bad).into_map();
            let err = answer(&mut ctx, &args).unwrap_err();
            assert_eq!(err.code, "invalid_argument");
            assert_eq!(err.field(), Some(key));
        }
        std::fs::remove_dir_all(&root.dir).unwrap();
    }

    fn rows(n: usize, len: usize) -> Vec<(Place, Value)> {
        let mut out = Vec::new();
        for i in 0..n {
            let place = Place {
                time: Reverse(100 - i as i64),
                vault: "org".to_string(),
                id: format!("s.{i}"),
            };
            let line = ObjectBuilder::new()
                .field("line_id", "0123456789ab")
                .field("text", "x".repeat(len))
                .build();
            let row = ObjectBuilder::new()
                .field("write_id", &place.id)
                .field("lines", vec![line])
                .build();
            out.push((place, row));
        }
        out
    }

    #[test]
    fn a_cursor_names_the_last_write_that_fit() {
        let scope = CursorScope::new("activity", &Map::new(), &[]);
        let small = rows(3, 10);
        let all = page(small.clone(), false, &scope).unwrap();
        assert_eq!(all.get("writes").unwrap().as_array().unwrap().len(), 3);
        assert_eq!(all.get("more"), Some(&Value::Bool(false)));
        assert!(all.get("cursor").is_none());
        let part = page(small.clone(), true, &scope).unwrap();
        let cursor = part.get("cursor").unwrap().as_str().unwrap();
        assert_eq!(
            Place::decode(scope.decode(cursor).unwrap()).unwrap(),
            small[2].0
        );
        let other = ObjectBuilder::new().field("agent", "x").into_map();
        assert!(
            CursorScope::new("activity", &other, &[])
                .decode(cursor)
                .is_err()
        );
        assert_eq!(
            Place::decode(Position::at(0)).unwrap_err().field(),
            Some("cursor")
        );
        let large = rows(4, ANSWER_MAX_BYTES / 3);
        let part = page(large.clone(), false, &scope).unwrap();
        let count = part.get("writes").unwrap().as_array().unwrap().len();
        assert!((1..4).contains(&count));
        let cursor = part.get("cursor").unwrap().as_str().unwrap();
        assert_eq!(
            Place::decode(scope.decode(cursor).unwrap()).unwrap(),
            large[count - 1].0
        );
        assert!(json_len(&part) <= ANSWER_MAX_BYTES);
        let cut = page(rows(1, ANSWER_MAX_BYTES * 2), false, &scope).unwrap();
        assert_eq!(cut.get("cut"), Some(&Value::Bool(true)));
        assert_eq!(cut.pointer("/writes/0/write_id"), Some(&Value::from("s.0")));
        assert!(json_len(&cut) <= ANSWER_MAX_BYTES);
    }

    fn list(value: &Value) -> &[Value] {
        value.get("writes").unwrap().as_array().unwrap()
    }

    #[test]
    fn actual_writes_are_filtered_by_caller_and_line_and_follow_edits() {
        let root = testkit::root("activity");
        let config = exo_config::Config::load(&root.dir).unwrap();
        let alex = caller_from_flags(&config.org, "person:alex", None).unwrap();
        let blake = caller_from_flags(&config.org, "person:blake", None).unwrap();
        let agent = caller_from_flags(&config.org, "agent:claude-code", None).unwrap();
        let delegated =
            caller_from_flags(&config.org, "agent:claude-code", Some("person:alex")).unwrap();
        let mut tools = Tools::new();
        crate::sync::sync_vault(&root.dir, &config).unwrap();
        for (caller, vault, note) in [
            (&agent, "org", "common.md"),
            (&delegated, "person/alex", "private.md"),
            (&alex, "org", "human.md"),
        ] {
            let args = ObjectBuilder::new().field("vault", vault).field("note", note)
                .field("title", note)
                .field("observations", exo_json::parse(r#"[
                    {"category":"fact","text":"First fact","provenance":"stated","unsourced":"test"},
                    {"category":"idea","text":"Second idea","provenance":"hunch","unsourced":"test"}
                ]"#).unwrap()).into_map();
            tools
                .run(
                    "note_append",
                    &args,
                    &args,
                    Some(caller),
                    None,
                    &root.dir,
                    &config,
                )
                .unwrap()
                .unwrap();
        }
        let links = ObjectBuilder::new()
            .field("vault", "org")
            .field("note", "links.md")
            .field("title", "Links")
            .field(
                "relations",
                exo_json::parse(r#"[{"type":"relates_to","target":"common"}]"#).unwrap(),
            )
            .into_map();
        tools
            .run(
                "note_append",
                &links,
                &links,
                Some(&agent),
                None,
                &root.dir,
                &config,
            )
            .unwrap()
            .unwrap();

        let mut ctx = crate::graph::test_ctx(&mut tools, &root, &config, &alex);
        let all = answer(&mut ctx, &Map::new()).unwrap();
        assert_eq!(list(&all).len(), 2);
        for row in list(&all) {
            assert_eq!(row.get("lines").unwrap().as_array().unwrap().len(), 2);
            let line = row.pointer("/lines/0/text").unwrap().as_str().unwrap();
            assert!(line.starts_with("- [fact] First fact"));
            assert_eq!(
                row.pointer("/lines/0/line_id"),
                Some(&Value::from(exo_hash::line_id(line)))
            );
            let args = ObjectBuilder::new()
                .field("note", row.get("note").unwrap().clone())
                .field("vault", row.get("vault").unwrap().clone())
                .field("verbosity", "detailed")
                .into_map();
            let call = Call {
                tool: "read",
                args: &args,
                given: &args,
            };
            let read = crate::read::run(&mut ctx, &call).unwrap();
            assert_eq!(row.get("author"), read.pointer("/lines/0/author"));
            assert_eq!(
                row.pointer("/lines/0/line_id"),
                read.pointer("/lines/0/loc/line_id")
            );
        }
        let range = ObjectBuilder::new()
            .field("since", all.pointer("/writes/1/t").unwrap().clone())
            .field("until", all.pointer("/writes/0/t").unwrap().clone())
            .into_map();
        assert_eq!(answer(&mut ctx, &range).unwrap(), all);
        let mut args = ObjectBuilder::new().field("limit", "1").into_map();
        let first = answer(&mut ctx, &args).unwrap();
        assert_eq!(list(&first), &list(&all)[..1]);
        args.insert("cursor", first.get("cursor").unwrap().clone());
        args.insert("limit", "10");
        let last = answer(&mut ctx, &args).unwrap();
        assert_eq!(list(&last), &list(&all)[1..]);
        assert!(last.get("cursor").is_none());
        args.insert("provenance", "hunch");
        assert_eq!(answer(&mut ctx, &args).unwrap_err().field(), Some("cursor"));

        for name in ["claude-code", "agent:claude-code"] {
            let args = ObjectBuilder::new()
                .field("agent", name)
                .field("vault", "person/alex")
                .field("provenance", "hunch")
                .into_map();
            let result = answer(&mut ctx, &args).unwrap();
            assert_eq!(list(&result).len(), 1);
            let row = &list(&result)[0];
            assert_eq!(row.pointer("/author/kind"), Some(&Value::from("ai")));
            assert_eq!(
                row.pointer("/author/chain"),
                Some(&Value::from(vec!["person:alex", "agent:claude-code"]))
            );
            assert_eq!(
                row.pointer("/author/actor"),
                Some(&Value::from("agent:claude-code"))
            );
            assert_eq!(row.pointer("/lines/0/category"), Some(&Value::from("idea")));
            assert_eq!(row.get("lines").unwrap().as_array().unwrap().len(), 1);
        }
        let mut ctx = crate::graph::test_ctx(&mut tools, &root, &config, &blake);
        let public = answer(&mut ctx, &Map::new()).unwrap();
        assert_eq!(list(&public).len(), 1);
        assert!(!public.to_string().contains("private.md"));
        for vault in ["person/alex", "person/noone", "x/y"] {
            let args = ObjectBuilder::new().field("vault", vault).into_map();
            assert_eq!(answer(&mut ctx, &args).unwrap_err().code, "not_found");
        }
        let file = root.dir.join("vaults/org/common.md");
        let text = std::fs::read_to_string(&file).unwrap();
        std::fs::write(&file, text.replace("Second idea", "Edited")).unwrap();
        let edited = answer(&mut ctx, &Map::new()).unwrap();
        assert_eq!(
            edited
                .pointer("/writes/0/lines")
                .unwrap()
                .as_array()
                .unwrap()
                .len(),
            1
        );
        std::fs::rename(&file, root.dir.join("vaults/org/moved.md")).unwrap();
        assert!(list(&answer(&mut ctx, &Map::new()).unwrap()).is_empty());
        std::fs::remove_dir_all(&root.dir).unwrap();
    }
}
