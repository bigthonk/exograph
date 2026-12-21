//! `GET /api/review`: the review inbox (design spec, sections 8.5 and 16), filtered to
//! the vaults the caller reads.
//!
//! | Query | Answer |
//! |---|---|
//! | none | the whole queue, defects first, then drift, then inferences; each by vault, note and line |
//! | `kind` | the items of one group: `defect`, `drift` or `inference` |
//! | `limit` | at most that many items to a page (1 to [`MAX_LIMIT`], default [`DEFAULT_LIMIT`]) |
//! | `cursor` | the next page |
//!
//! `total` is the length of the queue the query names (all of it, or one group), not
//! of the page: the sidebar badge shows it.
//!
//! **The queue rule (section 8.5).** For each observation line of a derived note of a
//! readable vault:
//!
//! - *defect*: the line has no provenance tag, or no evidence (no `src:` citation, no
//!   `code://` anchor and no unsourced marker), the rule the index counts
//!   `status.vault.defects` by;
//! - *drift*: an anchor of the line is `changed`, `gone` or `unresolved`;
//! - *inference*: the line is `#inferred` or `#hunch`.
//!
//! A line is reviewed when a readable `[endorsed]` or `[supersedes]` line points at it.
//! A reviewed line is never a defect or an inference. A drifted line leaves only when a
//! `[supersedes]` line replaces it, or when every drifted anchor has a reviewing line
//! carrying a `code://` anchor to the same target (repository, path and fragment) whose
//! drift is `none`. A line in an unreadable vault reviews nothing, as in `read`.
//!
//! **Read from the vault and the index.** The per-line facts (tag, citations, unsourced
//! marker, anchors with their drift, the lines that supersede it, the line text) come
//! from [`vault::read_in`] at `detailed`, exactly as the `read` tool gives them to the
//! same caller. The `[endorsed]` pointers and the anchors of reviewing lines come from
//! the catalog's `rel` and `link` tables. Only notes the index holds something to
//! review in are read. With no catalog yet the answer is `not_indexed`.
//!
//! **After a write.** The UI only appends lines (an `[endorsed]` or `[supersedes]` line,
//! a new observation), and the pointers that take a line out of the queue are read from
//! the index. So an item stays until the index holds the line that reviews it, as
//! section 8.4 says, while its own facts are those of its line as the file has it now.
//!
//! **Seam.** [`queue`] is the only function that decides what is in the inbox. The M3
//! curation backend replaces its body; paging, the size cap and the JSON stay.
//!
//! **Pages.** The cursor is the tools' ([`crate::mcp::cursor`]): it belongs to one
//! `kind` (a page may ask for another `limit`, as with the tools). It expires
//! (`cursor_expired`) when a note of a readable vault changed in the index, a sync moved
//! a repository's indexed head ([`super::index_heads`]), or a file read for the queue
//! changed on disk ([`Queue::heads`]). A page holds fewer than `limit` items when the
//! answer would pass [`super::READ_ANSWER_LIMIT`] bytes; a single item too long alone is
//! sent with its text and reason cut, and `cut: true`.

use std::collections::{BTreeMap, HashMap};

use rusqlite::Connection;
use serde_json::{Map, Value, json};

use super::READ_ANSWER_LIMIT;
use crate::access::VaultId;
use crate::error::{Error, Result};
use crate::mcp::Ctx;
use crate::mcp::cursor::{CursorScope, HeadKey, Position};
use crate::mcp::types::{DriftState, Loc, ObsLine, Provenance};
use crate::store::Root;
use crate::util::{Oid, sha256};
use crate::vault::{self, Vaults};

/// Items on a page when the query gives no `limit`.
pub const DEFAULT_LIMIT: usize = 50;
/// The most items a query may ask for on one page.
pub const MAX_LIMIT: usize = 200;
/// Lines asked of [`vault::read_in`] at a time while a note is scanned.
const SCAN_LINES: u32 = 2000;

/// The three groups of the inbox, in the order the queue lists them.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Kind {
    Defect,
    Drift,
    Inference,
}

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Kind::Defect => "defect",
            Kind::Drift => "drift",
            Kind::Inference => "inference",
        }
    }

    pub fn parse(text: &str) -> Option<Kind> {
        match text {
            "defect" => Some(Kind::Defect),
            "drift" => Some(Kind::Drift),
            "inference" => Some(Kind::Inference),
            _ => None,
        }
    }
}

/// One item of the inbox.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Item {
    pub kind: Kind,
    pub vault: String,
    pub note: String,
    /// 1-based line of the note, which orders items within a note.
    pub line: u32,
    pub line_id: String,
    pub reason: String,
    /// The line exactly as the note has it.
    pub text: String,
    pub provenance: Option<Provenance>,
}

/// The query of `GET /api/review`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ReviewQuery {
    pub kind: Option<String>,
    pub cursor: Option<String>,
    pub limit: Option<String>,
}

impl ReviewQuery {
    /// The parameters it takes, as `GET` sends them.
    pub const PARAMETERS: [&'static str; 3] = ["kind", "cursor", "limit"];

    /// The query from its parameters, already split ([`super::query_args`]).
    pub fn from_args(args: &BTreeMap<String, String>) -> ReviewQuery {
        ReviewQuery {
            kind: args.get("kind").cloned(),
            cursor: args.get("cursor").cloned(),
            limit: args.get("limit").cloned(),
        }
    }
}

/// `GET /api/review?<query>` for the session's caller.
pub(super) fn route(ctx: &mut Ctx, query: Option<&str>) -> Result<Value> {
    let args = super::query_args(query, &ReviewQuery::PARAMETERS)?;
    answer(ctx, &ReviewQuery::from_args(&args))
}

/// The answer to `query` for the session's caller.
pub fn answer(ctx: &mut Ctx, query: &ReviewQuery) -> Result<Value> {
    let kind = match query.kind.as_deref() {
        None => None,
        Some(text) => Some(
            Kind::parse(text)
                .ok_or_else(|| Error::invalid("kind", "is one of defect, drift and inference"))?,
        ),
    };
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
    let readable = ctx.vaults();
    let names: Vec<String> = readable.iter().map(ToString::to_string).collect();
    let catalog = ctx.views.catalog(&ctx.root)?;
    let queue = queue(catalog, &ctx.root, &readable)?;
    let mut args = Map::new();
    if let Some(kind) = kind {
        args.insert("kind".into(), json!(kind.as_str()));
    }
    let mut heads = super::index_heads(catalog, &names)?;
    heads.extend(queue.heads);
    let scope = CursorScope::new("review", &args, &heads);
    let start = match &query.cursor {
        None => 0,
        Some(text) => usize::try_from(scope.decode(text)?.offset).unwrap_or(usize::MAX),
    };
    let mut items = queue.items;
    if let Some(kind) = kind {
        items.retain(|item| item.kind == kind);
    }
    page(&items, start, limit, &scope)
}

/// What [`super::fit`] never shortens in an answer: the page of items and what names an
/// item or the next page.
const KEEP: [&str; 7] = [
    "items",
    "kind",
    "vault",
    "note",
    "line_id",
    "provenance",
    "cursor",
];

/// One page of `items` from `start`: at most `limit` items, fewer when the answer would
/// pass [`READ_ANSWER_LIMIT`]. A start past the end is `invalid_argument`, as in
/// `/api/graph`.
fn page(items: &[Item], start: usize, limit: usize, scope: &CursorScope) -> Result<Value> {
    if start > items.len() {
        return Err(Error::invalid("cursor", "is past the end of the inbox"));
    }
    let mut take = limit.min(items.len() - start);
    loop {
        let end = start + take;
        let mut answer = json!({
            "total": items.len(),
            "items": items[start..end].iter().map(item_json).collect::<Vec<_>>(),
            "more": end < items.len(),
        });
        if end < items.len() {
            answer["cursor"] = json!(scope.encode(&Position::at(end as u64)));
        }
        if answer.to_string().len() <= READ_ANSWER_LIMIT {
            return Ok(answer);
        }
        if take > 1 {
            take = (take / 2).max(1);
            continue;
        }
        // One item too long alone: its text and reason are cut to what fits.
        super::fit(&mut answer, &KEEP)?;
        return Ok(answer);
    }
}

fn item_json(item: &Item) -> Value {
    json!({
        "kind": item.kind.as_str(),
        "vault": item.vault,
        "note": item.note,
        "line_id": item.line_id,
        "reason": item.reason,
        "text": item.text,
        "provenance": item.provenance.map(|p| p.as_str()),
    })
}

/// A line that points at another to review it.
struct Reviewer {
    supersedes: bool,
    note_id: i64,
    line: u32,
}

/// What a `code://` anchor names, for telling whether two anchors point at the same
/// code: repository, path and fragment as text.
type Target = (String, String, String);

/// The review queue, and what it was computed from beyond the index.
pub struct Queue {
    /// Every item, in queue order.
    pub items: Vec<Item>,
    /// Heads a cursor over `items` must also be checked against: the files read, as
    /// they were, so that a note changed on disk since the index saw it expires the
    /// cursor rather than shifting the list under it.
    pub heads: Vec<HeadKey>,
}

/// The whole review queue of the readable vaults, in queue order (the seam the M3
/// curation backend fills).
pub fn queue(catalog: &Connection, root: &Root, readable: &[VaultId]) -> Result<Queue> {
    let names: Vec<String> = readable.iter().map(ToString::to_string).collect();
    let vaults = Vaults::Only(readable.to_vec());
    let repo_ids: Vec<&str> = root.config.repos.iter().map(|r| r.id.as_str()).collect();

    // Lines of readable notes that endorse or supersede a line, by the line they name.
    let mut reviews: HashMap<(i64, String), Vec<Reviewer>> = HashMap::new();
    {
        let mut stmt = catalog.prepare(
            "SELECT r.to_note, r.to_line_id, r.type, r.note_id, r.line, n.vault
             FROM rel r
             JOIN note n ON n.id = r.note_id
             JOIN obs o ON o.note_id = r.note_id AND o.line = r.line
             WHERE r.type IN ('endorses', 'supersedes')
               AND r.to_note IS NOT NULL AND r.to_line_id IS NOT NULL",
        )?;
        let mut rows = stmt.query([])?;
        while let Some(row) = rows.next()? {
            let vault: String = row.get(5)?;
            if !names.contains(&vault) {
                continue;
            }
            let rel_type: String = row.get(2)?;
            reviews
                .entry((row.get(0)?, row.get(1)?))
                .or_default()
                .push(Reviewer {
                    supersedes: rel_type == "supersedes",
                    note_id: row.get(3)?,
                    line: row.get(4)?,
                });
        }
    }
    // The anchors that do not drift, by the line that carries them.
    let mut sound: HashMap<(i64, u32), Vec<Target>> = HashMap::new();
    {
        let mut stmt = catalog.prepare(
            "SELECT note_id, line, repo, path, COALESCE(fragment, '') FROM link
             WHERE drift = 'none'",
        )?;
        let mut rows = stmt.query([])?;
        while let Some(row) = rows.next()? {
            sound.entry((row.get(0)?, row.get(1)?)).or_default().push((
                row.get(2)?,
                row.get(3)?,
                row.get(4)?,
            ));
        }
    }

    // Notes the index holds something to review in: a line with no tag, an inference,
    // a line with no citation (it may have no evidence), or a drifted anchor.
    let mut stmt = catalog.prepare(
        "SELECT n.id, n.vault, n.path FROM note n
         WHERE n.layer = 'derived' AND (
           EXISTS (SELECT 1 FROM obs o WHERE o.note_id = n.id AND (
             o.provenance IS NULL OR o.provenance IN ('inferred', 'hunch')
             OR NOT EXISTS (SELECT 1 FROM rel r
                            WHERE r.note_id = o.note_id AND r.line = o.line AND r.type = 'src')))
           OR EXISTS (SELECT 1 FROM link l WHERE l.note_id = n.id AND l.drift <> 'none'))
         ORDER BY n.vault, n.path",
    )?;
    let notes: Vec<(i64, String, String)> = stmt
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
        .collect::<rusqlite::Result<_>>()?;

    let mut items = Vec::new();
    let mut files = Vec::new();
    for (note_id, vault_name, path) in notes {
        let Some(vault) = readable.iter().find(|v| v.to_string() == vault_name) else {
            continue;
        };
        files.extend_from_slice(vault_name.as_bytes());
        files.push(0);
        files.extend_from_slice(path.as_bytes());
        files.push(0);
        let Some((checksum, lines)) = scan(catalog, root, &vaults, vault, &path)? else {
            files.push(b'\n');
            continue;
        };
        files.extend_from_slice(checksum.as_bytes());
        files.push(b'\n');
        for (obs, text) in lines {
            let loc = &obs.loc;
            let Some(line_id) = loc.line_id.clone() else {
                continue;
            };
            let line = loc.lines.map_or(0, |[from, _]| from);
            let by = reviews
                .get(&(note_id, line_id.clone()))
                .map(Vec::as_slice)
                .unwrap_or(&[]);
            let superseded = !obs.superseded_by.is_empty() || by.iter().any(|r| r.supersedes);
            let reviewed = superseded || !by.is_empty();
            let item = |kind: Kind, reason: String| Item {
                kind,
                vault: vault_name.clone(),
                note: path.clone(),
                line,
                line_id: line_id.clone(),
                reason,
                text: text.clone(),
                provenance: obs.provenance,
            };

            let evidence =
                !obs.sources.is_empty() || !obs.anchors.is_empty() || obs.unsourced.is_some();
            if !reviewed && (obs.provenance.is_none() || !evidence) {
                let reason = if obs.provenance.is_none() {
                    "no provenance tag"
                } else {
                    "no evidence: no src: citation, code:// anchor or unsourced marker"
                };
                items.push(item(Kind::Defect, reason.to_string()));
            }

            let drifted: Vec<_> = obs
                .anchors
                .iter()
                .filter(|a| a.drift != DriftState::None)
                .collect();
            let cleared = superseded
                || drifted.iter().all(|anchor| {
                    let Some(target) = target_of(&anchor.anchor, &repo_ids) else {
                        return false;
                    };
                    by.iter().any(|r| {
                        sound
                            .get(&(r.note_id, r.line))
                            .is_some_and(|targets| targets.contains(&target))
                    })
                });
            if !drifted.is_empty() && !cleared {
                let reason = drifted
                    .iter()
                    .map(|a| format!("{} {}", a.drift.as_str(), a.anchor))
                    .collect::<Vec<_>>()
                    .join("; ");
                items.push(item(Kind::Drift, reason));
            }

            if let Some(p @ (Provenance::Inferred | Provenance::Hunch)) = obs.provenance
                && !reviewed
            {
                items.push(item(Kind::Inference, format!("unreviewed #{}", p.as_str())));
            }
        }
    }
    items.sort_by(|a, b| {
        (a.kind, &a.vault, &a.note, a.line).cmp(&(b.kind, &b.vault, &b.note, b.line))
    });
    // A repository id cannot be empty, nor can a ref name: this is no tracked ref.
    let heads = Oid::from_bytes(&sha256(&files))
        .map(|digest| HeadKey::new("", "files", digest))
        .into_iter()
        .collect();
    Ok(Queue { items, heads })
}

/// The repository, path and fragment a `code://` anchor names, as the index stores
/// them in `link`.
fn target_of(raw: &str, repo_ids: &[&str]) -> Option<Target> {
    let anchor = vault::anchor::parse(raw, repo_ids)?;
    let fragment = anchor
        .fragment
        .as_ref()
        .map(|f| f.as_text())
        .unwrap_or_default();
    Some((anchor.repo, anchor.path, fragment))
}

/// An observation line as `read` gives it, with its text.
pub(super) type Scanned = (ObsLine, String);

/// The checksum of a note's file as it was read, and every observation line of the note
/// with its text, as `read` gives them at `detailed`. `None` when the note is gone since
/// the index saw it.
pub(super) fn scan(
    catalog: &Connection,
    root: &Root,
    vaults: &Vaults,
    vault: &VaultId,
    path: &str,
) -> Result<Option<(String, Vec<Scanned>)>> {
    let mut out = Vec::new();
    let mut checksum = String::new();
    let mut span = None;
    loop {
        let result = match vault::read_in(
            catalog,
            root,
            vaults,
            Some(vault),
            path,
            span,
            SCAN_LINES,
            true,
        ) {
            Ok(result) => result,
            Err(Error::NotFound(_)) => return Ok(None),
            Err(e) => return Err(e),
        };
        let first = match &result.loc {
            Loc::Note(loc) => {
                // Each span is read from the file as it is then: a note that changed
                // between two spans reads as changed.
                if checksum.is_empty() || checksum == loc.checksum {
                    checksum.clone_from(&loc.checksum);
                } else {
                    checksum = "changed while read".into();
                }
                loc.lines.map_or(1, |[from, _]| from)
            }
            _ => 1,
        };
        let texts: Vec<&str> = result.text.split('\n').collect();
        for obs in result.lines.unwrap_or_default() {
            let loc = &obs.loc;
            let line = loc.lines.map_or(0, |[from, _]| from);
            let text = line
                .checked_sub(first)
                .and_then(|i| texts.get(i as usize))
                .map(|t| t.trim_end_matches('\r').to_string())
                .unwrap_or_default();
            out.push((obs, text));
        }
        match (result.truncated, result.next) {
            (true, Some(next)) => span = Some(next),
            _ => return Ok(Some((checksum, out))),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(kind: Kind, text: &str) -> Item {
        Item {
            kind,
            vault: "org".into(),
            note: "a.md".into(),
            line: 1,
            line_id: "0123456789ab".into(),
            reason: "no provenance tag".into(),
            text: text.into(),
            provenance: None,
        }
    }

    #[test]
    fn a_kind_is_one_of_three() {
        for kind in [Kind::Defect, Kind::Drift, Kind::Inference] {
            assert_eq!(Kind::parse(kind.as_str()), Some(kind));
        }
        assert_eq!(Kind::parse("Defect"), None);
        assert!(Kind::Defect < Kind::Drift && Kind::Drift < Kind::Inference);
    }

    #[test]
    fn a_page_stays_under_the_limit() {
        let scope = CursorScope::new("review", &Map::new(), &[]);
        let long = "x".repeat(READ_ANSWER_LIMIT / 3);
        let items: Vec<Item> = (0..5).map(|_| item(Kind::Defect, &long)).collect();
        let answer = page(&items, 0, 5, &scope).unwrap();
        assert!(answer.to_string().len() <= READ_ANSWER_LIMIT);
        assert_eq!(answer["total"], 5);
        assert_eq!(answer["more"], true);
        let shown = answer["items"].as_array().unwrap().len();
        assert!((1..5).contains(&shown), "{shown}");
        let next = scope
            .decode(answer["cursor"].as_str().unwrap())
            .unwrap()
            .offset;
        assert_eq!(next, shown as u64);
        assert!(answer.get("cut").is_none());

        // One item too long alone: its text and its reason are both cut.
        let mut huge = item(Kind::Drift, &"é".repeat(READ_ANSWER_LIMIT));
        huge.reason = "changed code://x ".repeat(READ_ANSWER_LIMIT / 8);
        let answer = page(&[huge], 0, 5, &scope).unwrap();
        assert!(answer.to_string().len() <= READ_ANSWER_LIMIT);
        assert_eq!(answer["cut"], true);
        assert_eq!(answer["more"], false);
        assert!(answer.get("cursor").is_none());
        assert_eq!(answer["items"][0]["line_id"], "0123456789ab");
        assert!(
            answer["items"][0]["text"]
                .as_str()
                .unwrap()
                .starts_with('é')
        );

        assert_eq!(
            page(&items, 5, 5, &scope).unwrap()["items"],
            json!([]),
            "the end of the inbox is an empty page"
        );
        assert_eq!(
            page(&items, 6, 5, &scope).unwrap_err().code(),
            "invalid_argument"
        );
    }
}
