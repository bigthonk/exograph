//! `GET /api/activity`: Agent Activity, the AI writes of the vaults the caller reads,
//! newest first (design spec, sections 8.5 and 16).
//!
//! | Query | Answer |
//! |---|---|
//! | none | every AI write, newest first, a page at a time |
//! | `agent` | the writes of one agent: its actor (`agent:juno`) or its name (`juno`) |
//! | `vault` | the writes to one vault the caller reads; any other is `not_found` |
//! | `provenance` | the writes with a line of that provenance (`stated`, `inferred`, `hunch`), with only those lines |
//! | `since`, `until` | the writes at or after, at or before: a day (`YYYY-MM-DD`, UTC, the whole day) or an RFC 3339 time |
//! | `limit` | at most that many writes to a page (1 to [`MAX_LIMIT`], default [`DEFAULT_LIMIT`]) |
//! | `cursor` | the next page |
//!
//! **What a write is.** A row of the catalog's `write` table: one `note_append` that
//! the write log recorded and the index read, so a log entry whose write never
//! completed is not one. The index keeps a write while one of its lines is still in its
//! note at the path it wrote (`vault::index`): once every line is edited or removed, or
//! the note moves, the write leaves the list. A write is an AI write when its author's kind is `ai` or
//! `mixed` (an agent, or an agent acting for a person). The writes of a vault the
//! caller does not read are never counted, named or paged over.
//!
//! **Its lines.** The observation lines the index attributes to the write
//! (`obs.write_id`), in note order, each with the text the note has for it now, read
//! through [`vault::read_in`] as the `read` tool reads it for the same caller. A line
//! the note no longer holds is left out. A write the index attributes no observation
//! line to (one that added only relations, or whose observation lines are all gone
//! while a relation line stays) is not listed, since a row shows lines. A write is
//! listed with no lines only when its note changed on disk after the index last read it.
//!
//! **Pages.** Newest first: by time, then vault and write id. The cursor is the tools'
//! ([`crate::mcp::cursor`]), bound to the filters (a page may ask for another `limit`),
//! and holds the place of the last write served, so writes made while a person pages
//! back do not shift the pages: they are newer than every page after the first. (Write
//! times are whole seconds, so a write made in the very second of that place may sort
//! after it.) It does not expire. The UI's live view fetches what is new with `since`. A page holds fewer
//! than `limit` writes when the answer would pass [`super::READ_ANSWER_LIMIT`] bytes; a
//! single write too long alone is sent with its lines' text cut, and `cut: true`.

use std::collections::{BTreeMap, HashMap};

use rusqlite::{Connection, OptionalExtension};
use serde_json::{Map, Value, json};

use super::READ_ANSWER_LIMIT;
use super::review::{Scanned, scan};
use crate::access::VaultId;
use crate::error::{Error, Result};
use crate::mcp::Ctx;
use crate::mcp::cursor::{CursorScope, Position};
use crate::mcp::types::{Author, AuthorKind, AuthorOrigin, IdentityTrust, Trust};
use crate::store::Root;
use crate::util::{format_rfc3339, parse_rfc3339};
use crate::vault::Vaults;

/// Writes on a page when the query gives no `limit`.
pub const DEFAULT_LIMIT: usize = 50;
/// The most writes a query may ask for on one page.
pub const MAX_LIMIT: usize = 200;
/// Seconds in a day.
const DAY: i64 = 24 * 60 * 60;

/// The query of `GET /api/activity`, as sent.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ActivityQuery {
    pub agent: Option<String>,
    pub vault: Option<String>,
    pub provenance: Option<String>,
    pub since: Option<String>,
    pub until: Option<String>,
    pub cursor: Option<String>,
    pub limit: Option<String>,
}

impl ActivityQuery {
    /// The parameters it takes, as `GET` sends them.
    pub const PARAMETERS: [&'static str; 7] = [
        "agent",
        "vault",
        "provenance",
        "since",
        "until",
        "cursor",
        "limit",
    ];

    /// The query from its parameters, already split ([`super::query_args`]).
    pub fn from_args(args: &BTreeMap<String, String>) -> ActivityQuery {
        let get = |name: &str| args.get(name).cloned();
        ActivityQuery {
            agent: get("agent"),
            vault: get("vault"),
            provenance: get("provenance"),
            since: get("since"),
            until: get("until"),
            cursor: get("cursor"),
            limit: get("limit"),
        }
    }
}

/// `GET /api/activity?<query>` for the session's caller.
pub(super) fn route(ctx: &mut Ctx, query: Option<&str>) -> Result<Value> {
    let args = super::query_args(query, &ActivityQuery::PARAMETERS)?;
    answer(ctx, &ActivityQuery::from_args(&args))
}

/// The place of a write in the list: its time, vault and id.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Place {
    time: i64,
    vault: String,
    id: String,
}

/// A time bound of the query, in unix seconds: a day's first second (`since`) or its
/// last (`until`), or the time given.
fn bound(field: &str, text: &str, end_of_day: bool) -> Result<i64> {
    if let Some(time) = parse_rfc3339(text) {
        return Ok(time);
    }
    let day = (text.len() == 10)
        .then(|| parse_rfc3339(&format!("{text}T00:00:00Z")))
        .flatten()
        .filter(|start| format_rfc3339(*start).starts_with(text));
    match day {
        Some(start) if end_of_day => Ok(start + DAY - 1),
        Some(start) => Ok(start),
        None => Err(Error::invalid(
            field,
            "is a day (YYYY-MM-DD) or an RFC 3339 time",
        )),
    }
}

/// The answer to `query` for the session's caller.
pub fn answer(ctx: &mut Ctx, query: &ActivityQuery) -> Result<Value> {
    let limit = match query.limit.as_deref() {
        None => DEFAULT_LIMIT,
        Some(text) => match text.parse::<usize>() {
            Ok(n) if (1..=MAX_LIMIT).contains(&n) => n,
            _ => {
                return Err(Error::invalid(
                    "limit",
                    format!("is a whole number from 1 to {MAX_LIMIT}"),
                ));
            }
        },
    };
    let provenance = match query.provenance.as_deref() {
        None => None,
        Some(p @ ("stated" | "inferred" | "hunch")) => Some(p),
        Some(_) => {
            return Err(Error::invalid(
                "provenance",
                "is one of stated, inferred and hunch",
            ));
        }
    };
    let since = query
        .since
        .as_deref()
        .map(|t| bound("since", t, false))
        .transpose()?;
    let until = query
        .until
        .as_deref()
        .map(|t| bound("until", t, true))
        .transpose()?;
    let readable = ctx.vaults();
    let names: Vec<String> = readable.iter().map(ToString::to_string).collect();
    let vaults: Vec<String> = match &query.vault {
        None => names.clone(),
        Some(text) => {
            // An id that is not one, and one outside reach, read alike: the answer never
            // says whether a vault the caller cannot read exists.
            let known = VaultId::parse(text)
                .ok()
                .map(|id| id.to_string())
                .filter(|id| names.contains(id));
            match known {
                Some(id) => vec![id],
                None => {
                    return Err(Error::not_found(format!(
                        "no vault {text:?} that you can read; GET /api/session lists yours"
                    )));
                }
            }
        }
    };

    let mut args = Map::new();
    for (name, value) in [
        ("agent", &query.agent),
        ("vault", &query.vault),
        ("provenance", &query.provenance),
        ("since", &query.since),
        ("until", &query.until),
    ] {
        if let Some(value) = value {
            args.insert(name.into(), json!(value));
        }
    }
    let scope = CursorScope::new("activity", &args, &[]);
    let after = match &query.cursor {
        None => None,
        Some(text) => Some(place_of(scope.decode(text)?.state)?),
    };

    let catalog = ctx.views.catalog(&ctx.root)?;
    let filter = Filter {
        vaults: &vaults,
        agent: query.agent.as_deref(),
        provenance,
        since,
        until,
        after: after.as_ref(),
    };
    // One more than a page, to know whether there is more.
    let places = writes(catalog, &filter, limit + 1)?;
    let more = places.len() > limit;
    let shown = &places[..places.len().min(limit)];

    let all = Vaults::Only(readable.clone());
    let mut notes: HashMap<(String, String), HashMap<String, String>> = HashMap::new();
    let mut rows = Vec::with_capacity(shown.len());
    for place in shown {
        rows.push(write_json(
            catalog, &ctx.root, &all, &readable, place, provenance, &mut notes,
        )?);
    }
    page(rows, shown, more, &scope)
}

/// What the list is filtered by.
struct Filter<'a> {
    vaults: &'a [String],
    agent: Option<&'a str>,
    provenance: Option<&'a str>,
    since: Option<i64>,
    until: Option<i64>,
    after: Option<&'a Place>,
}

/// The AI writes `filter` keeps, newest first, at most `count`.
fn writes(catalog: &Connection, filter: &Filter<'_>, count: usize) -> Result<Vec<Place>> {
    let (t, v, w) = filter
        .after
        .map(|p| (Some(p.time), Some(p.vault.as_str()), Some(p.id.as_str())))
        .unwrap_or_default();
    let mut stmt = catalog.prepare_cached(
        "SELECT w.time, w.vault, w.id FROM \"write\" w
         JOIN author a ON a.vault = w.vault AND a.id = w.author_id
         WHERE a.kind IN ('ai', 'mixed')
           AND w.vault IN (SELECT value FROM json_each(?1))
           AND (?2 IS NULL OR a.actor = ?2 OR a.agent = ?2)
           AND (?3 IS NULL OR w.time >= ?3)
           AND (?4 IS NULL OR w.time <= ?4)
           AND (?5 IS NULL OR w.time < ?5
                OR (w.time = ?5 AND (w.vault > ?6 OR (w.vault = ?6 AND w.id > ?7))))
           AND EXISTS (
                 SELECT 1 FROM note n JOIN obs o ON o.note_id = n.id
                 WHERE n.vault = w.vault AND n.path = w.note_path
                   AND o.write_id = w.id AND (?8 IS NULL OR o.provenance = ?8))
         ORDER BY w.time DESC, w.vault, w.id
         LIMIT ?9",
    )?;
    let vaults = serde_json::to_string(filter.vaults).unwrap_or_default();
    let count = i64::try_from(count).unwrap_or(i64::MAX);
    let rows = stmt.query_map(
        rusqlite::params![
            vaults,
            filter.agent,
            filter.since,
            filter.until,
            t,
            v,
            w,
            filter.provenance,
            count
        ],
        |r| {
            Ok(Place {
                time: r.get(0)?,
                vault: r.get(1)?,
                id: r.get(2)?,
            })
        },
    )?;
    Ok(rows.collect::<rusqlite::Result<_>>()?)
}

/// One write as the answer gives it. `notes` keeps the text of each note's lines by
/// line id, read once per page.
fn write_json(
    catalog: &Connection,
    root: &Root,
    all: &Vaults,
    readable: &[VaultId],
    place: &Place,
    provenance: Option<&str>,
    notes: &mut HashMap<(String, String), HashMap<String, String>>,
) -> Result<Value> {
    let (author_id, path): (String, String) = catalog.query_row(
        "SELECT author_id, note_path FROM \"write\" WHERE vault = ?1 AND id = ?2",
        [&place.vault, &place.id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let author = author(catalog, &place.vault, &author_id)?;
    let key = (place.vault.clone(), path.clone());
    if !notes.contains_key(&key) {
        let texts = match readable.iter().find(|v| v.to_string() == place.vault) {
            Some(vault) => match scan(catalog, root, all, vault, &path)? {
                Some((_, lines)) => texts_by_id(lines),
                None => HashMap::new(),
            },
            None => HashMap::new(),
        };
        notes.insert(key.clone(), texts);
    }
    let texts = &notes[&key];
    let mut stmt = catalog.prepare_cached(
        "SELECT o.line_id, o.category, o.provenance FROM note n
         JOIN obs o ON o.note_id = n.id
         WHERE n.vault = ?1 AND n.path = ?2 AND o.write_id = ?3
           AND (?4 IS NULL OR o.provenance = ?4)
         ORDER BY o.line",
    )?;
    let mut lines = Vec::new();
    let mut rows = stmt.query(rusqlite::params![
        &place.vault,
        &path,
        &place.id,
        provenance
    ])?;
    while let Some(row) = rows.next()? {
        let line_id: String = row.get(0)?;
        let Some(text) = texts.get(&line_id) else {
            continue;
        };
        let category: String = row.get(1)?;
        let provenance: Option<String> = row.get(2)?;
        lines.push(json!({
            "line_id": line_id,
            "category": category,
            "provenance": provenance,
            "text": text,
        }));
    }
    Ok(json!({
        "t": format_rfc3339(place.time),
        "write_id": place.id,
        "author": serde_json::to_value(&author).map_err(|e| Error::internal(e.to_string()))?,
        "vault": place.vault,
        "note": path,
        "lines": lines,
    }))
}

/// The text of each observation line of a note, by line id.
fn texts_by_id(lines: Vec<Scanned>) -> HashMap<String, String> {
    lines
        .into_iter()
        .filter_map(|(obs, text)| Some((obs.loc.line_id?, text)))
        .collect()
}

/// The author record of a write, as the catalog holds it.
fn author(catalog: &Connection, vault: &str, id: &str) -> Result<Author> {
    let row = catalog
        .query_row(
            "SELECT kind, actor, chain, owners, identity_trust, model, model_trust, harness,
                    harness_trust, origin
             FROM author WHERE vault = ?1 AND id = ?2",
            [vault, id],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, String>(4)?,
                    r.get::<_, Option<String>>(5)?,
                    r.get::<_, Option<String>>(6)?,
                    r.get::<_, Option<String>>(7)?,
                    r.get::<_, Option<String>>(8)?,
                    r.get::<_, String>(9)?,
                ))
            },
        )
        .optional()?;
    let Some((
        kind,
        actor,
        chain,
        owners,
        trust,
        model,
        model_trust,
        harness,
        harness_trust,
        origin,
    )) = row
    else {
        return Err(Error::internal(format!(
            "the index has a write by author {id} of {vault} and no such author"
        )));
    };
    Ok(Author {
        id: id.to_string(),
        kind: AuthorKind::parse(&kind).unwrap_or(AuthorKind::Unknown),
        actor,
        chain: chain.split(" > ").map(str::to_string).collect(),
        owners: owners
            .split("; ")
            .filter_map(|pair| pair.split_once('='))
            .map(|(agent, owner)| (agent.to_string(), owner.to_string()))
            .collect(),
        identity_trust: IdentityTrust::parse(&trust).unwrap_or(IdentityTrust::Local),
        model,
        model_trust: model_trust.as_deref().and_then(Trust::parse),
        harness,
        harness_trust: harness_trust.as_deref().and_then(Trust::parse),
        origin: AuthorOrigin::parse(&origin).unwrap_or(AuthorOrigin::Implicit),
    })
}

/// The place a cursor holds.
fn place_of(state: Option<Value>) -> Result<Place> {
    let unreadable = || Error::invalid("cursor", "is not a cursor this server issued");
    let state = state.ok_or_else(unreadable)?;
    Ok(Place {
        time: state["t"].as_i64().ok_or_else(unreadable)?,
        vault: state["v"].as_str().ok_or_else(unreadable)?.to_string(),
        id: state["w"].as_str().ok_or_else(unreadable)?.to_string(),
    })
}

/// What [`super::fit`] never shortens in an answer: the page of writes, what names a
/// write, a line or the next page, and the authors.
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

/// The answer for `rows`, the writes at `places`: as many as fit in
/// [`READ_ANSWER_LIMIT`] bytes, the cursor after the last one sent.
fn page(rows: Vec<Value>, places: &[Place], more: bool, scope: &CursorScope) -> Result<Value> {
    let mut take = rows.len();
    loop {
        let sent_all = take == rows.len();
        let mut answer = json!({
            "writes": rows[..take],
            "more": more || !sent_all,
        });
        if (more || !sent_all)
            && let Some(last) = take.checked_sub(1).map(|i| &places[i])
        {
            let state = json!({ "t": last.time, "v": last.vault, "w": last.id });
            answer["cursor"] = json!(scope.encode(&Position {
                offset: 0,
                state: Some(state),
            }));
        }
        if answer.to_string().len() <= READ_ANSWER_LIMIT {
            return Ok(answer);
        }
        if take > 1 {
            take = (take / 2).max(1);
            continue;
        }
        // One write too long alone: its lines' text is cut to what fits.
        super::fit(&mut answer, &KEEP)?;
        return Ok(answer);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_bound_is_a_day_or_a_time() {
        let day = parse_rfc3339("2026-12-21T00:00:00Z").unwrap();
        assert_eq!(bound("since", "2026-12-21", false).unwrap(), day);
        assert_eq!(bound("until", "2026-12-21", true).unwrap(), day + DAY - 1);
        assert_eq!(
            bound("since", "2026-12-21T10:00:00+01:00", false).unwrap(),
            day + 9 * 3600
        );
        for bad in ["2026-12-32", "2026-13-01", "yesterday", "2026-12-2", "HEAD"] {
            let error = bound("since", bad, false).unwrap_err();
            assert_eq!(error.to_json()["error"]["field"], "since", "{bad}");
        }
    }

    fn write(n: usize, text: usize) -> Value {
        json!({"t": "2026-12-21T10:00:00Z", "write_id": format!("s.{n}"), "author": {},
               "vault": "org", "note": "a.md",
               "lines": [{"line_id": "0123456789ab", "category": "fact", "provenance": "stated",
                          "text": "x".repeat(text)}]})
    }

    fn places(n: usize) -> Vec<Place> {
        (0..n)
            .map(|i| Place {
                time: 100 - i as i64,
                vault: "org".into(),
                id: format!("s.{i}"),
            })
            .collect()
    }

    #[test]
    fn a_page_holds_what_fits_and_its_cursor_follows_the_last_write_sent() {
        let scope = CursorScope::new("activity", &Map::new(), &[]);
        // Small writes: all of them, and no cursor when there is no more.
        let rows: Vec<Value> = (0..3).map(|n| write(n, 10)).collect();
        let answer = page(rows.clone(), &places(3), false, &scope).unwrap();
        assert_eq!(answer["writes"].as_array().unwrap().len(), 3);
        assert_eq!(answer["more"], false);
        assert!(answer.get("cursor").is_none());
        let answer = page(rows, &places(3), true, &scope).unwrap();
        let cursor = answer["cursor"].as_str().unwrap();
        let place = place_of(scope.decode(cursor).unwrap().state).unwrap();
        assert_eq!(place, places(3)[2]);
        // Large writes: fewer on the page, and the cursor after the last one sent.
        let big = READ_ANSWER_LIMIT / 3;
        let rows: Vec<Value> = (0..4).map(|n| write(n, big)).collect();
        let answer = page(rows, &places(4), false, &scope).unwrap();
        let sent = answer["writes"].as_array().unwrap().len();
        assert!((1..4).contains(&sent), "{sent}");
        assert_eq!(answer["more"], true);
        let cursor = answer["cursor"].as_str().unwrap();
        let place = place_of(scope.decode(cursor).unwrap().state).unwrap();
        assert_eq!(place, places(4)[sent - 1]);
        assert!(answer.to_string().len() <= READ_ANSWER_LIMIT);
        // One write too long alone: its text is cut.
        let answer = page(
            vec![write(0, READ_ANSWER_LIMIT * 2)],
            &places(1),
            false,
            &scope,
        )
        .unwrap();
        assert_eq!(answer["cut"], true);
        assert_eq!(answer["writes"][0]["write_id"], "s.0");
        assert!(answer.to_string().len() <= READ_ANSWER_LIMIT);
        // A cursor of another scope is not one of this.
        let other = CursorScope::new(
            "activity",
            &json!({"agent": "x"}).as_object().unwrap().clone(),
            &[],
        );
        assert_eq!(other.decode(cursor).unwrap_err().code(), "invalid_argument");
        assert_eq!(place_of(None).unwrap_err().code(), "invalid_argument");
    }
}
