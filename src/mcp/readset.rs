//! The read-set: what the server served to a session, recorded from its own responses
//! (contract 5.2).
//!
//! After every tool call that succeeds, the session walks the response as JSON
//! ([`collect`]) and picks out every location in it, wherever it sits: a hit's `loc`,
//! both ends of an edge, the commit of a blame span, the notes that cite a span. A
//! location is recognised by its shape, the same rule that tells the three kinds of
//! `Loc` apart in [`super::types::Loc`]:
//!
//! | Object with exactly these keys | Recorded as |
//! |---|---|
//! | `repo`, `path`, `commit`, and optionally `lines`, `symbol` | a `code://` anchor at the granularity served: the symbol, else the line span, else the file |
//! | `repo`, `commit` | a whole-commit anchor, `code://<repo>@<commit>` |
//! | `note`, `checksum`, and optionally `vault`, `lines`, `line_id` | the note by vault, path and checksum |
//!
//! Nothing else matches: a `resolved` entry, a repository status and a write's own
//! result have other keys. A client cannot add to the read-set: only responses are
//! read, never arguments, and the one place where a response repeats what a client
//! wrote is left out, the `to` end of an `anchor` or `evidence` edge of `links`
//! ([`restates_its_far_end`]). The `from` end of such an edge, a line of a note the
//! server did read, is recorded.
//!
//! Order: entries are kept in the order they were first served, call by call; the new
//! entries of one call are added in sorted order, so the result does not depend on how
//! a response happens to lay out its fields. Nothing is recorded twice.

use std::collections::BTreeSet;

use serde_json::{Map, Value};

use super::anchor;
use super::types::{CodeLoc, NoteRead, ReadSet};
use crate::util::Oid;

/// The locations found in one response.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Served {
    /// `code://` anchors of files, symbols and line spans.
    pub code: BTreeSet<String>,
    /// Whole-commit anchors.
    pub commits: BTreeSet<String>,
    /// `(vault, path, checksum)` of notes. The vault is empty for a location that
    /// names none.
    pub notes: BTreeSet<(String, String, String)>,
}

/// What a session has been served so far, for telling a new entry from a repeated one.
/// It mirrors the three lists of the session's [`ReadSet`].
#[derive(Clone, Debug, Default)]
pub(crate) struct Seen {
    code: BTreeSet<String>,
    commits: BTreeSet<String>,
    notes: BTreeSet<(String, String, String)>,
}

impl Seen {
    /// Brings the sets in line with `read_set` when something else changed it.
    fn sync(&mut self, read_set: &ReadSet) {
        if self.code.len() != read_set.code.len() {
            self.code = read_set.code.iter().cloned().collect();
        }
        if self.commits.len() != read_set.commits.len() {
            self.commits = read_set.commits.iter().cloned().collect();
        }
        if self.notes.len() != read_set.notes.len() {
            self.notes = read_set
                .notes
                .iter()
                .map(|n| (n.vault.clone(), n.path.clone(), n.checksum.clone()))
                .collect();
        }
    }
}

/// Every location in `response`.
pub fn collect(response: &Value) -> Served {
    let mut served = Served::default();
    walk(response, &mut served);
    served
}

fn walk(value: &Value, served: &mut Served) {
    match value {
        Value::Object(map) => {
            if !take_loc(map, served) {
                let restated = restates_its_far_end(map);
                for (key, child) in map {
                    if restated && key == "to" {
                        continue;
                    }
                    walk(child, served);
                }
            }
        }
        Value::Array(items) => {
            for item in items {
                walk(item, served);
            }
        }
        _ => {}
    }
}

/// True for an edge of `links` whose far end the server did not serve from truth: an
/// `anchor` edge points where the text of a note says, and an `evidence` edge where
/// the log of an earlier write says. Both repeat what a client once wrote, the
/// repository and the commit included, whether or not they exist. Recording such an
/// end would let a client put any location into its own read-set by writing it into a
/// note and asking for the note's links.
fn restates_its_far_end(map: &Map<String, Value>) -> bool {
    map.contains_key("from")
        && map.contains_key("to")
        && matches!(
            map.get("kind").and_then(Value::as_str),
            Some("anchor" | "evidence")
        )
}

fn only_keys(map: &Map<String, Value>, allowed: &[&str]) -> bool {
    map.keys().all(|key| allowed.contains(&key.as_str()))
}

fn line_pair(value: Option<&Value>) -> Option<[u32; 2]> {
    let items = value?.as_array()?;
    if items.len() != 2 {
        return None;
    }
    let first = u32::try_from(items[0].as_u64()?).ok()?;
    let last = u32::try_from(items[1].as_u64()?).ok()?;
    (first >= 1 && first <= last).then_some([first, last])
}

/// Records `map` when it is a location. Returns whether it was one.
fn take_loc(map: &Map<String, Value>, served: &mut Served) -> bool {
    let text = |key: &str| map.get(key).and_then(Value::as_str);
    if let (Some(note), Some(checksum)) = (text("note"), text("checksum")) {
        if !only_keys(map, &["vault", "note", "checksum", "lines", "line_id"]) {
            return false;
        }
        served.notes.insert((
            text("vault").unwrap_or_default().to_string(),
            note.to_string(),
            checksum.to_string(),
        ));
        return true;
    }
    let (Some(repo), Some(commit)) = (text("repo"), text("commit").and_then(Oid::from_hex)) else {
        return false;
    };
    match text("path") {
        Some(path) => {
            if !only_keys(map, &["repo", "path", "commit", "lines", "symbol"]) {
                return false;
            }
            let loc = CodeLoc {
                repo: repo.to_string(),
                path: path.to_string(),
                commit,
                lines: line_pair(map.get("lines")),
                symbol: text("symbol").map(str::to_string),
            };
            served.code.insert(anchor::format_loc(&loc));
            true
        }
        None => {
            if map.len() != 2 {
                return false;
            }
            served.commits.insert(anchor::format_commit(repo, &commit));
            true
        }
    }
}

/// Adds what `response` served to `read_set`, and counts the call under `tool`.
pub(crate) fn record(read_set: &mut ReadSet, seen: &mut Seen, tool: &str, response: &Value) {
    seen.sync(read_set);
    let served = collect(response);
    for anchor in served.code {
        if seen.code.insert(anchor.clone()) {
            read_set.code.push(anchor);
        }
    }
    for anchor in served.commits {
        if seen.commits.insert(anchor.clone()) {
            read_set.commits.push(anchor);
        }
    }
    for (vault, path, checksum) in served.notes {
        if seen
            .notes
            .insert((vault.clone(), path.clone(), checksum.clone()))
        {
            read_set.notes.push(NoteRead {
                vault,
                path,
                checksum,
            });
        }
    }
    *read_set.tools.entry(tool.to_string()).or_insert(0) += 1;
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mcp::types::{
        Commit, CommitLoc, Hit, Link, LinkEnd, LinkKind, LinksResult, Loc, NoteLoc, ReadResult,
        RepoRef, Resolved, ResolvedAs, Scope, SearchResult, SymbolEdge, SymbolInfo, SymbolResult,
    };
    use serde_json::json;

    const C1: &str = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";
    const C2: &str = "9b1c0d2e3f4a5b6c7d8e9f0a1b2c3d4e5f6a7b8c";
    const SUM: &str = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

    fn oid(hex: &str) -> Oid {
        Oid::from_hex(hex).unwrap()
    }

    fn code(path: &str, lines: Option<[u32; 2]>, symbol: Option<&str>) -> CodeLoc {
        CodeLoc {
            repo: "github.com/acme/payments".into(),
            path: path.into(),
            commit: oid(C1),
            lines,
            symbol: symbol.map(str::to_string),
        }
    }

    fn hit(loc: Loc, scope: Scope) -> Hit {
        Hit {
            by: None,
            loc,
            scope,
            score: 1.0,
            refs: None,
            tier: None,
            text: None,
            signature: None,
            line: None,
            commit: None,
            matched: None,
            cut: None,
            superseded_by: Vec::new(),
        }
    }

    #[test]
    fn locations_are_found_by_shape_at_the_granularity_served() {
        let served = collect(&json!({
            "a": {"repo": "github.com/acme/payments", "path": "src/price.rs", "commit": C1},
            "b": {"repo": "github.com/acme/payments", "path": "src/price.rs", "commit": C1, "lines": [10, 42]},
            "c": {"repo": "github.com/acme/payments", "path": "src/price.rs", "commit": C1,
                  "lines": [10, 42], "symbol": "PricingClient.price"},
            "d": {"repo": "github.com/acme/payments", "commit": C2},
            "e": {"note": "projects/pricing.md", "checksum": SUM, "lines": [3, 3], "line_id": "7eb7bae91f7a"},
            "f": {"note": "sources/reviews/r.md", "checksum": SUM},
        }));
        let code: Vec<&str> = served.code.iter().map(String::as_str).collect();
        assert_eq!(
            code,
            [
                format!("code://github.com/acme/payments/src/price.rs#L10-L42@{C1}"),
                format!("code://github.com/acme/payments/src/price.rs#PricingClient.price@{C1}"),
                format!("code://github.com/acme/payments/src/price.rs@{C1}"),
            ]
        );
        assert_eq!(
            served.commits.iter().collect::<Vec<_>>(),
            [&format!("code://github.com/acme/payments@{C2}")]
        );
        assert_eq!(
            served.notes.iter().cloned().collect::<Vec<_>>(),
            [
                (
                    String::new(),
                    "projects/pricing.md".to_string(),
                    SUM.to_string()
                ),
                (
                    String::new(),
                    "sources/reviews/r.md".to_string(),
                    SUM.to_string()
                )
            ]
        );
    }

    #[test]
    fn what_is_not_a_location_is_not_recorded() {
        let resolved = Resolved {
            input: "2026-09-30".into(),
            as_: ResolvedAs::Date,
            repo: "github.com/acme/payments".into(),
            ref_: "refs/heads/main".into(),
            commit: oid(C1),
            commit_time: "2026-09-29T10:00:00Z".into(),
        };
        let served = collect(&json!({
            // What a When argument resolved to names a commit and serves nothing.
            "resolved": [resolved],
            // A status entry, a write's own result, an error's candidates-free body.
            "repos": [{"repo": "github.com/acme/payments", "ref": "refs/heads/main", "indexed": C1, "lag_seconds": 0}],
            "note": "projects/pricing.md", "checksum": SUM, "write_id": "8c41d2e09a7b.3",
            "served": {"code": [format!("code://x/y/z/a.rs@{C1}")], "commits": [],
                         "notes": [{"path": "sources/a.md", "checksum": SUM}], "tools": {"read": 1}},
            // Almost a location.
            "short_commit": {"repo": "r", "commit": "4f2a9c0"},
            "upper_commit": {"repo": "r", "commit": C1.to_uppercase()},
            "extra_key": {"repo": "r", "path": "p", "commit": C1, "score": 1},
            "extra_key_commit": {"repo": "r", "commit": C1, "time": "t"},
            "not_strings": {"repo": 1, "path": 2, "commit": 3},
            "note_without_checksum": {"note": "a.md"},
            "note_with_more": {"note": "a.md", "checksum": SUM, "category": "decision"},
            "drift": {"anchor": format!("code://r/p@{C1}"), "line": 3, "drift": "changed", "basis": "blob"},
            "plain": ["code://not/an/object@4f2a9c0d", 3, null, true],
        }));
        assert_eq!(served, Served::default());
    }

    #[test]
    fn lines_that_are_not_a_span_fall_back_to_the_file() {
        for lines in [
            json!([0, 3]),
            json!([5, 3]),
            json!([1]),
            json!("1-3"),
            json!([1, 2, 3]),
        ] {
            let served =
                collect(&json!({"repo": "r/r/r", "path": "a", "commit": C1, "lines": lines}));
            assert_eq!(
                served.code.iter().collect::<Vec<_>>(),
                [&format!("code://r/r/r/a@{C1}")]
            );
        }
    }

    #[test]
    fn real_response_types_are_walked_everywhere() {
        let commit = Commit {
            loc: CommitLoc {
                repo: "github.com/acme/payments".into(),
                commit: oid(C2),
            },
            time: "2026-11-30T22:14:05Z".into(),
            subject: "Fix".into(),
            author: None,
            parents: Some(vec![oid(C1)]),
            body: None,
            files: None,
            symbols: None,
            contrib: None,
            cut: None,
        };
        let search = SearchResult {
            hits: Some(vec![
                hit(
                    Loc::Code(code("src/price.rs", Some([3, 3]), None)),
                    Scope::Code,
                ),
                hit(
                    Loc::Note(NoteLoc {
                        vault: String::new(),
                        note: "projects/pricing.md".into(),
                        checksum: SUM.into(),
                        lines: Some([12, 12]),
                        line_id: Some("7eb7bae91f7a".into()),
                    }),
                    Scope::Notes,
                ),
                Hit {
                    commit: Some(commit.clone()),
                    ..hit(Loc::Commit(commit.loc.clone()), Scope::Commits)
                },
            ]),
            ..Default::default()
        };
        let served = collect(&serde_json::to_value(&search).unwrap());
        assert_eq!(served.code.len(), 1);
        assert_eq!(
            served.commits.len(),
            1,
            "the hit and its commit are one commit"
        );
        assert_eq!(served.notes.len(), 1);

        let edge = SymbolEdge {
            provenance: crate::mcp::types::Extracted::Extracted,
            resolver: "unique-name".into(),
            tier: 3,
            from: code("src/main.rs", Some([7, 7]), Some("main")),
            to: code("src/price.rs", Some([1, 9]), Some("PricingClient.price")),
            kind: crate::mcp::types::EdgeKind::Call,
            depth: 1,
            text: None,
            cut: None,
        };
        let symbols = SymbolResult {
            symbols: Some(vec![SymbolInfo {
                loc: code("src/price.rs", Some([1, 9]), Some("PricingClient")),
                kind: "struct".into(),
                name: "PricingClient".into(),
                signature: None,
                parent: None,
                refs: None,
            }]),
            edges: Some(vec![edge]),
            ..Default::default()
        };
        let served = collect(&serde_json::to_value(&symbols).unwrap());
        assert_eq!(
            served.code.iter().map(String::as_str).collect::<Vec<_>>(),
            [
                format!("code://github.com/acme/payments/src/main.rs#main@{C1}"),
                format!("code://github.com/acme/payments/src/price.rs#PricingClient.price@{C1}"),
                format!("code://github.com/acme/payments/src/price.rs#PricingClient@{C1}"),
            ]
        );

        let read = ReadResult {
            vaults: None,
            resolved: vec![],
            loc: Loc::Code(code("src/price.rs", Some([1, 40]), None)),
            text: "fn price() {}\n".into(),
            truncated: false,
            next: None,
            drift: None,
            outline: None,
            cited_by: Some(vec![NoteLoc {
                vault: String::new(),
                note: "projects/pricing.md".into(),
                checksum: SUM.into(),
                lines: Some([12, 12]),
                line_id: None,
            }]),
            lines: None,
            commit: None,
            cut: None,
            superseded: Vec::new(),
        };
        let served = collect(&serde_json::to_value(&read).unwrap());
        assert_eq!(served.code.len(), 1);
        assert_eq!(served.notes.len(), 1);

        let links = LinksResult {
            edges: Some(vec![Link {
                kind: LinkKind::Package,
                from: LinkEnd::Repo(RepoRef {
                    repo: "a/b/c".into(),
                }),
                to: LinkEnd::Loc(Loc::Code(code("Cargo.toml", Some([4, 4]), None))),
                depth: 1,
                name: Some("serde".into()),
                label: None,
                drift: None,
                by: None,
                text: None,
                cut: None,
            }]),
            ..Default::default()
        };
        let served = collect(&serde_json::to_value(&links).unwrap());
        assert_eq!(
            served.code.len(),
            1,
            "a bare repository end is not a location"
        );
        assert!(served.commits.is_empty());
    }

    #[test]
    fn recording_keeps_first_serve_order_and_counts_calls() {
        let mut read_set = ReadSet::default();
        let mut seen = Seen::default();
        let loc = |path: &str| json!({"repo": "r/r/r", "path": path, "commit": C1});

        record(
            &mut read_set,
            &mut seen,
            "search",
            &json!({"hits": [{"loc": loc("z.rs")}, {"loc": loc("b.rs")}]}),
        );
        record(
            &mut read_set,
            &mut seen,
            "read",
            &json!({"loc": loc("a.rs"), "cited_by": [{"note": "n.md", "checksum": SUM}],
                    "commit": {"loc": {"repo": "r/r/r", "commit": C2}}}),
        );
        // Served again, with one new file: only the new one is added.
        record(
            &mut read_set,
            &mut seen,
            "search",
            &json!({"hits": [{"loc": loc("b.rs")}, {"loc": loc("c.rs")}, {"loc": loc("a.rs")}]}),
        );
        record(
            &mut read_set,
            &mut seen,
            "status",
            &json!({"server": {}, "repos": []}),
        );

        let names: Vec<&str> = read_set
            .code
            .iter()
            .map(|a| {
                a.trim_start_matches("code://r/r/r/")
                    .split('@')
                    .next()
                    .unwrap()
            })
            .collect();
        // Sorted within a call, calls in order.
        assert_eq!(names, ["b.rs", "z.rs", "a.rs", "c.rs"]);
        assert_eq!(read_set.commits, [format!("code://r/r/r@{C2}")]);
        assert_eq!(
            read_set.notes,
            [NoteRead {
                vault: String::new(),
                path: "n.md".into(),
                checksum: SUM.into()
            }]
        );
        // The same note at another checksum is another entry.
        record(
            &mut read_set,
            &mut seen,
            "read",
            &json!({"loc": {"note": "n.md", "checksum": SUM.replace('a', "b")}}),
        );
        assert_eq!(read_set.notes.len(), 2);
        let counts: Vec<(&str, u64)> = read_set
            .tools
            .iter()
            .map(|(k, v)| (k.as_str(), *v))
            .collect();
        assert_eq!(counts, [("read", 2), ("search", 2), ("status", 1)]);
    }

    #[test]
    fn recording_does_not_depend_on_field_layout() {
        let a: Value = serde_json::from_str(&format!(
            r#"{{"hits":[{{"loc":{{"repo":"r/r/r","path":"b","commit":"{C1}"}}}},{{"loc":{{"commit":"{C1}","path":"a","repo":"r/r/r"}}}}]}}"#
        ))
        .unwrap();
        let b: Value = serde_json::from_str(&format!(
            r#"{{"hits":[{{"loc":{{"path":"a","repo":"r/r/r","commit":"{C1}"}}}},{{"loc":{{"repo":"r/r/r","commit":"{C1}","path":"b"}}}}]}}"#
        ))
        .unwrap();
        let run = |response: &Value| {
            let mut read_set = ReadSet::default();
            record(&mut read_set, &mut Seen::default(), "search", response);
            read_set
        };
        assert_eq!(run(&a), run(&b));
    }

    #[test]
    fn a_read_set_changed_from_outside_is_picked_up() {
        let mut read_set = ReadSet::default();
        let mut seen = Seen::default();
        let anchor = format!("code://r/r/r/a@{C1}");
        read_set.code.push(anchor.clone());
        record(
            &mut read_set,
            &mut seen,
            "read",
            &json!({"loc": {"repo": "r/r/r", "path": "a", "commit": C1}}),
        );
        assert_eq!(read_set.code, [anchor]);
    }
}
