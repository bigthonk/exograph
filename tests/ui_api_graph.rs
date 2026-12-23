//! `GET /api/graph` (design spec, sections 8.1 and 16) enforces vault access exactly as
//! the tools do, over the organisation of `tests/ui_api.rs` (`tests/ui_routes`).
//!
//! - In process, for each of six callers: the overview names exactly the vaults
//!   contract 7.3 gives the caller, with their counts of notes. Each readable vault,
//!   paged to its end, lists exactly its derived notes; each note is one `read` serves
//!   that caller, with the counts `read` gives (lines, provenance, author kinds,
//!   categories, lines valid today, drift, superseded lines, citations, anchors), and its
//!   edges are the relation, citation and anchor edges `links` gives. The first page's
//!   `folder_index` counts exactly those notes by top folder, whatever `folder` says. A
//!   vault the caller does not read is `not_found`, worded as for one that does not
//!   exist, and nothing of it (its id, a note's path, a word only it holds) is in any
//!   answer.
//! - `folder`, `as_of` (counts, edges and ticks follow the day), the pages of a vault
//!   of more than one page, and the cursor: bound to its query, and expired by a change
//!   to a readable vault but not by one to a vault the caller does not read.
//! - Over HTTP, hosted (each caller's own credential) and `exograph ui`: the route
//!   answers what the in-process answer is, each answer is a `Graph` of
//!   `docs/contract/api-v1.json`, an error has the status of its code, and the route
//!   wants a good token, `GET`, and only its own parameters.

mod ui_api_schema;
mod ui_binary;
mod ui_routes;

use std::collections::{BTreeMap, BTreeSet};

use exograph::error::Error;
use exograph::mcp::api::graph::{GraphQuery, PAGE_NOTES, answer};
use exograph::mcp::api::status_of;
use exograph::mcp::{Ctx, call_tool};
use exograph::util::today_local;
use serde_json::{Value, json};
use ui_api_schema::{Contract, refs};
use ui_routes::{CALLERS, ELSEWHERE, MANY, NOTES, Org, REPO, Server, Who, encode, issue, org};

/// The derived notes the fixture puts in `vault`, in path order.
fn derived(vault: &str) -> Vec<String> {
    let mut out: Vec<String> = NOTES
        .iter()
        .filter(|(v, _, _)| *v == vault)
        .map(|(_, path, _)| path.to_string())
        .collect();
    match vault {
        "org" => out.extend(
            [
                "code.md",
                "drift.md",
                "guides/checks.md",
                "guides/policies.md",
            ]
            .map(String::from),
        ),
        "team/platform" => out.push("runbook.md".into()),
        "person/carol" => out.extend((0..MANY).map(|i| format!("many/n{i:03}.md"))),
        _ => {}
    }
    out.sort();
    out
}

/// The `folder_index` of `vault`: its derived notes counted by top folder, in path order.
fn folder_index(vault: &str) -> Value {
    let mut counts: BTreeMap<String, u64> = BTreeMap::new();
    for path in derived(vault) {
        let top = path.split_once('/').map_or("", |(top, _)| top).to_string();
        *counts.entry(top).or_default() += 1;
    }
    counts
        .into_iter()
        .map(|(path, notes)| json!({"path": path, "notes": notes}))
        .collect()
}

fn query(vault: Option<&str>) -> GraphQuery {
    GraphQuery {
        vault: vault.map(String::from),
        ..GraphQuery::default()
    }
}

/// Every page of `query`, from its first.
fn pages(ctx: &mut Ctx, query: &GraphQuery) -> Vec<Value> {
    let mut query = query.clone();
    let mut out = Vec::new();
    loop {
        let page = answer(ctx, &query).unwrap_or_else(|e| panic!("{query:?}: {e}"));
        let next = page["cursor"].as_str().map(String::from);
        assert_eq!(page["more"], next.is_some(), "{page}");
        out.push(page);
        match next {
            Some(cursor) => query.cursor = Some(cursor),
            None => return out,
        }
    }
}

/// The notes of a page, folder by folder.
fn notes_of(page: &Value) -> Vec<Value> {
    page["vaults"][0]["folders"]
        .as_array()
        .unwrap()
        .iter()
        .flat_map(|f| f["notes"].as_array().unwrap().clone())
        .collect()
}

fn paths(notes: &[Value]) -> Vec<String> {
    notes
        .iter()
        .map(|n| n["path"].as_str().unwrap().to_string())
        .collect()
}

fn code(result: Result<Value, Error>) -> String {
    match result {
        Ok(value) => panic!("answered {value}"),
        Err(e) => e.code().to_string(),
    }
}

/// The edges `links` gives out of a note, as the graph writes them: a note-to-note
/// pointer other than `supersedes` and `endorses` to a readable note (a citation when
/// it is `src`), and an anchor to its repository.
fn edges_by_links(ctx: &mut Ctx, who: &Who, vault: &str, note: &str) -> BTreeSet<String> {
    let args = json!({"vault": vault, "note": note, "direction": "out",
                      "kind": ["relation", "anchor"], "limit": 200});
    let links = call_tool(ctx, "links", &args).unwrap_or_else(|e| panic!("links {args}: {e}"));
    assert_eq!(links["more"], false, "{links}");
    let mut out = BTreeSet::new();
    for edge in links["edges"].as_array().unwrap() {
        let to = &edge["to"];
        let value = match edge["kind"].as_str().unwrap() {
            "anchor" => json!({"kind": "anchor", "from": {"vault": vault, "note": note},
                               "to": {"repo": to["repo"]}}),
            "relation" => {
                let name = edge["name"].as_str().unwrap_or_default();
                let to_vault = to["vault"].as_str().unwrap_or_default();
                if matches!(name, "supersedes" | "endorses")
                    || to["note"].is_null()
                    || !who.reads.contains(&to_vault)
                {
                    continue;
                }
                let target = json!({"vault": to_vault, "note": to["note"]});
                if name == "src" {
                    json!({"kind": "citation", "from": {"vault": vault, "note": note}, "to": target})
                } else {
                    json!({"kind": "relation", "name": name,
                           "from": {"vault": vault, "note": note}, "to": target})
                }
            }
            other => panic!("links gave a {other} edge: {edge}"),
        };
        out.insert(value.to_string());
    }
    out
}

#[test]
fn every_caller_sees_exactly_its_vaults_and_what_the_tools_serve_it() {
    let o = org();
    for who in &CALLERS {
        let mut ctx = who.ctx(&o);
        let overview = answer(&mut ctx, &GraphQuery::default()).unwrap();
        who.assert_nothing_unreadable(&overview, "overview");
        let ids: Vec<&str> = overview["vaults"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v["id"].as_str().unwrap())
            .collect();
        assert_eq!(ids, who.reads, "{}", who.chain);
        for vault in overview["vaults"].as_array().unwrap() {
            let id = vault["id"].as_str().unwrap();
            assert_eq!(vault["notes"], derived(id).len(), "{} {id}", who.chain);
            assert!(vault.get("folders").is_none());
        }
        assert_eq!(overview["edges"], json!([]));
        assert_eq!(overview["more"], false);
        let reefs: BTreeSet<&str> = overview["reefs"]
            .as_array()
            .unwrap()
            .iter()
            .map(|r| r["repo"].as_str().unwrap())
            .collect();
        let mut expected = BTreeSet::from([REPO]);
        if who.reads.contains(&"org") {
            expected.insert(ELSEWHERE);
        }
        assert_eq!(reefs, expected, "{}", who.chain);

        for vault in who.reads {
            let all = pages(&mut ctx, &query(Some(vault)));
            let mut notes = Vec::new();
            let mut edges = BTreeSet::new();
            // The first page indexes every top folder of the vault, counting only the
            // notes it lists; the pages after it do not repeat the index.
            assert_eq!(
                all[0]["vaults"][0]["folder_index"],
                folder_index(vault),
                "{} {vault}",
                who.chain
            );
            let indexed: u64 = all[0]["vaults"][0]["folder_index"]
                .as_array()
                .unwrap()
                .iter()
                .map(|f| f["notes"].as_u64().unwrap())
                .sum();
            assert_eq!(
                indexed,
                derived(vault).len() as u64,
                "{} {vault}",
                who.chain
            );
            for page in &all[1..] {
                assert!(page["vaults"][0].get("folder_index").is_none(), "{page}");
            }
            for page in &all {
                who.assert_nothing_unreadable(page, vault);
                assert_eq!(page["vaults"].as_array().unwrap().len(), 1);
                assert_eq!(page["vaults"][0]["id"], *vault);
                notes.extend(notes_of(page));
                for edge in page["edges"].as_array().unwrap() {
                    assert_eq!(edge["from"]["vault"], *vault, "{edge}");
                    edges.insert(edge.to_string());
                }
            }
            // Each page groups its notes by folder; the pages run in path order.
            let mut listed = paths(&notes);
            listed.sort();
            assert_eq!(listed, derived(vault), "{} {vault}", who.chain);
            for note in &notes {
                let path = note["path"].as_str().unwrap();
                if path.starts_with("many/") && path != "many/n000.md" {
                    continue;
                }
                let what = format!("{} {vault} {path}", who.chain);
                assert_eq!(note["vault"], *vault, "{what}");
                let read = call_tool(
                    &mut ctx,
                    "read",
                    &json!({"vault": vault, "note": path, "verbosity": "detailed"}),
                )
                .unwrap_or_else(|e| panic!("{what}: read {e}"));
                let lines = read["lines"].as_array().unwrap();
                assert_eq!(note["lines"], lines.len(), "{what}");
                for (tag, key) in [
                    (json!("stated"), "stated"),
                    (json!("inferred"), "inferred"),
                    (json!("hunch"), "hunch"),
                    (Value::Null, "none"),
                ] {
                    let n = lines.iter().filter(|l| l["provenance"] == tag).count();
                    assert_eq!(note["prov"][key], n, "{what} {key}");
                }
                let drifted = lines
                    .iter()
                    .flat_map(|l| l["anchors"].as_array().unwrap())
                    .filter(|a| a["drift"] != "none")
                    .count();
                assert_eq!(note["drifted"], drifted, "{what}");
                let superseded = lines
                    .iter()
                    .filter(|l| l.get("superseded_by").is_some())
                    .count();
                assert_eq!(note["superseded"], superseded, "{what}");
                let anchored = lines
                    .iter()
                    .any(|l| !l["anchors"].as_array().unwrap().is_empty());
                assert_eq!(note["anchored"], anchored, "{what}");
                let kind = |kinds: &[&str]| {
                    lines
                        .iter()
                        .filter(|l| kinds.iter().any(|k| l["author"]["kind"] == *k))
                        .count()
                };
                assert_eq!(note["kinds"]["human"], kind(&["human"]), "{what}");
                assert_eq!(note["kinds"]["ai"], kind(&["ai", "mixed"]), "{what}");
                let mut categories: Vec<&str> = lines
                    .iter()
                    .map(|l| l["category"].as_str().unwrap())
                    .collect();
                categories.sort_unstable();
                categories.dedup();
                assert_eq!(note["categories"], json!(categories), "{what}");
                // Valid today: undated, or today inside [from, to).
                let today = today_local().to_string();
                let valid = lines
                    .iter()
                    .filter(|l| {
                        let from = l["valid"]["from"].as_str();
                        let to = l["valid"]["to"].as_str();
                        from.is_none_or(|f| f <= today.as_str())
                            && to.is_none_or(|t| today.as_str() < t)
                    })
                    .count();
                assert_eq!(note["valid_lines"], valid, "{what}");
                let cites = lines.iter().any(|l| {
                    l["sources"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .any(|s| s["resolved"] == true)
                });
                assert_eq!(note["cites"], cites, "{what}");

                let mine: BTreeSet<String> = edges
                    .iter()
                    .filter(|e| {
                        let e: Value = serde_json::from_str(e).unwrap();
                        e["from"]["note"] == path
                    })
                    .cloned()
                    .collect();
                assert_eq!(
                    mine,
                    edges_by_links(&mut ctx, who, vault, path),
                    "{what}: edges"
                );
            }
        }

        // A vault outside reach reads as one that does not exist.
        let missing = answer(&mut ctx, &query(Some("team/nobody"))).unwrap_err();
        assert_eq!(missing.code(), "not_found");
        for vault in who.unreadable() {
            let refused = answer(&mut ctx, &query(Some(vault))).unwrap_err();
            assert_eq!(refused.code(), "not_found", "{} {vault}", who.chain);
            assert_eq!(
                refused.to_string().replace(vault, "team/nobody"),
                missing.to_string(),
                "{} {vault}",
                who.chain
            );
        }
        let bad = answer(&mut ctx, &query(Some("not a vault"))).unwrap_err();
        assert_eq!(bad.code(), "not_found");
    }
}

#[test]
fn the_graph_shows_what_the_org_vault_holds() {
    let o = org();
    let mut ctx = CALLERS[0].ctx(&o);
    let page = answer(&mut ctx, &query(Some("org"))).unwrap();
    let notes = notes_of(&page);
    let note = |path: &str| {
        notes
            .iter()
            .find(|n| n["path"] == path)
            .unwrap_or_else(|| panic!("no {path}"))
            .clone()
    };
    let folders: Vec<&str> = page["vaults"][0]["folders"]
        .as_array()
        .unwrap()
        .iter()
        .map(|f| f["path"].as_str().unwrap())
        .collect();
    assert_eq!(folders, ["", "guides"]);
    assert_eq!(
        page["vaults"][0]["sources"],
        json!([{"path": "sources/interview.md", "title": "Interview"}])
    );

    let policies = note("guides/policies.md");
    assert_eq!(policies["title"], "Policies");
    assert_eq!(policies["lines"], 4);
    assert_eq!(
        policies["prov"],
        json!({"stated": 2, "inferred": 1, "hunch": 1, "none": 0})
    );
    assert_eq!(policies["cites"], true);
    assert_eq!(policies["anchored"], false);
    assert_eq!(policies["categories"], json!(["decision", "fact", "idea"]));
    // Today: the line valid until 2025-06-01 is not; the undated lines are.
    assert_eq!(policies["valid_lines"], 3);
    // alex is in no config and has no record: a line of an unknown author counts in
    // neither kind.
    let handbook = note("handbook.md");
    assert_eq!(handbook["prov"]["none"], 1);
    assert_eq!(handbook["cites"], false);
    assert_eq!(handbook["anchored"], true);
    let drift = note("drift.md");
    assert_eq!(drift["drifted"], 2);
    assert_eq!(drift["superseded"], 1);
    // alice is a person of the config, juno an agent: one line each.
    let code_md = note("code.md");
    assert_eq!(code_md["kinds"], json!({"human": 1, "ai": 1}));
    assert_eq!(code_md["drifted"], 3, "gone, and changed twice");
    assert_eq!(code_md["categories"], json!(["endorsed", "fact"]));

    let edges: BTreeSet<String> = page["edges"]
        .as_array()
        .unwrap()
        .iter()
        .map(Value::to_string)
        .collect();
    for edge in [
        json!({"kind": "citation", "from": {"vault": "org", "note": "guides/policies.md"},
               "to": {"vault": "org", "note": "sources/interview.md"}}),
        json!({"kind": "relation", "name": "depends_on",
               "from": {"vault": "org", "note": "guides/policies.md"},
               "to": {"vault": "org", "note": "handbook.md"}}),
        json!({"kind": "anchor", "from": {"vault": "org", "note": "drift.md"},
               "to": {"repo": ELSEWHERE}}),
        json!({"kind": "anchor", "from": {"vault": "org", "note": "drift.md"},
               "to": {"repo": REPO}}),
    ] {
        assert!(edges.contains(&edge.to_string()), "{edge} not in {edges:?}");
    }
    // The [endorsed] and [supersedes] pointers are the inspector's, not edges.
    for e in &edges {
        assert!(
            !e.contains("\"supersedes\"") && !e.contains("\"endorses\""),
            "{e}"
        );
    }
    assert!(page.get("resolved").is_none());

    // folder: the notes at or below it.
    let mut folder = query(Some("org"));
    folder.folder = Some("guides".into());
    let page = answer(&mut ctx, &folder).unwrap();
    assert_eq!(
        paths(&notes_of(&page)),
        ["guides/checks.md", "guides/policies.md"]
    );
    assert_eq!(page["vaults"][0]["notes"], 2);
    for bad in ["", ".", "..", "guides//x", "../guides"] {
        let mut q = query(Some("org"));
        q.folder = Some(bad.into());
        assert_eq!(code(answer(&mut ctx, &q)), "invalid_argument", "{bad:?}");
    }
    let q = GraphQuery {
        folder: Some("guides".into()),
        ..GraphQuery::default()
    };
    assert_eq!(code(answer(&mut ctx, &q)), "invalid_argument");

    // as_of: the lines valid on the day.
    let mut dated = query(Some("org"));
    dated.as_of = Some("2025-03-01".into());
    let page = answer(&mut ctx, &dated).unwrap();
    assert_eq!(
        page["resolved"],
        json!({"input": "2025-03-01", "date": "2025-03-01"})
    );
    let policies = notes_of(&page)
        .into_iter()
        .find(|n| n["path"] == "guides/policies.md")
        .unwrap();
    assert_eq!(policies["lines"], 4);
    assert_eq!(policies["valid_lines"], 1);
    assert_eq!(
        policies["prov"],
        json!({"stated": 0, "inferred": 1, "hunch": 0, "none": 0})
    );
    assert_eq!(policies["categories"], json!(["fact"]));
    // Only the dated line's citation holds on the day: undated notes have no line valid
    // then, so neither their anchors nor a relation to them is drawn.
    assert_eq!(
        page["edges"],
        json!([{"kind": "citation", "from": {"vault": "org", "note": "guides/policies.md"},
                "to": {"vault": "org", "note": "sources/interview.md"}}])
    );
    assert_eq!(page["ticks"], json!(["2025-01-01", "2025-06-01"]));
    let overview = answer(
        &mut ctx,
        &GraphQuery {
            as_of: Some("2026-02-01T10:00:00Z".into()),
            ..GraphQuery::default()
        },
    )
    .unwrap();
    assert_eq!(overview["resolved"]["date"], "2026-02-01");
    let ticks = overview["ticks"].as_array().unwrap();
    assert!(ticks.contains(&json!("2026-01-10")), "{overview}");
    for bad in ["2026-02", "2026", "HEAD", "yesterday"] {
        let mut q = query(Some("org"));
        q.as_of = Some(bad.into());
        assert_eq!(code(answer(&mut ctx, &q)), "invalid_argument", "{bad}");
    }
}

#[test]
fn a_vault_of_many_notes_comes_in_pages_whose_cursor_keeps_to_its_query() {
    let o = org();
    let carol = &CALLERS[0];
    let mut ctx = carol.ctx(&o);
    let all = pages(&mut ctx, &query(Some("person/carol")));
    assert_eq!(all.len(), 2);
    assert_eq!(notes_of(&all[0]).len(), PAGE_NOTES);
    let listed: Vec<String> = all.iter().flat_map(|p| paths(&notes_of(p))).collect();
    assert_eq!(listed, derived("person/carol"));
    for page in &all {
        assert_eq!(page["vaults"][0]["notes"], MANY + 1);
    }
    let cursor = all[0]["cursor"].as_str().unwrap().to_string();

    // A folder's first page still indexes the whole vault, so a client holding one
    // folder (or a capped part of the vault) can name the others.
    assert_eq!(
        all[0]["vaults"][0]["folder_index"],
        folder_index("person/carol")
    );
    assert!(all[1]["vaults"][0].get("folder_index").is_none());
    for folder in ["many", "nowhere"] {
        let scoped = answer(
            &mut ctx,
            &GraphQuery {
                vault: Some("person/carol".into()),
                folder: Some(folder.into()),
                ..GraphQuery::default()
            },
        )
        .unwrap();
        assert_eq!(
            scoped["vaults"][0]["folder_index"],
            folder_index("person/carol"),
            "{folder}"
        );
    }

    // A cursor belongs to its vault, folder and day, and wants its vault.
    for other in [
        GraphQuery {
            vault: Some("org".into()),
            cursor: Some(cursor.clone()),
            ..GraphQuery::default()
        },
        GraphQuery {
            vault: Some("person/carol".into()),
            folder: Some("many".into()),
            cursor: Some(cursor.clone()),
            ..GraphQuery::default()
        },
        GraphQuery {
            vault: Some("person/carol".into()),
            as_of: Some("2026-01-01".into()),
            cursor: Some(cursor.clone()),
            ..GraphQuery::default()
        },
        GraphQuery {
            cursor: Some(cursor.clone()),
            ..GraphQuery::default()
        },
        GraphQuery {
            vault: Some("person/carol".into()),
            cursor: Some("not-a-cursor".into()),
            ..GraphQuery::default()
        },
    ] {
        assert_eq!(
            code(answer(&mut ctx, &other)),
            "invalid_argument",
            "{other:?}"
        );
    }
    let next = GraphQuery {
        vault: Some("person/carol".into()),
        cursor: Some(cursor),
        ..GraphQuery::default()
    };
    assert_eq!(answer(&mut ctx, &next).unwrap(), all[1]);

    // A change to a vault carol does not read leaves her cursor good: it says nothing
    // of that vault. A change to one she reads expires it.
    o.write("team/finance", "more.md", "# More\n\n- [fact] x #stated\n");
    o.sync();
    let mut ctx = carol.ctx(&o);
    assert_eq!(answer(&mut ctx, &next).unwrap(), all[1]);
    o.write("org", "more.md", "# More\n\n- [fact] x #stated\n");
    o.sync();
    let mut ctx = carol.ctx(&o);
    assert_eq!(code(answer(&mut ctx, &next)), "cursor_expired");
}

/// The in-process answer and the HTTP answer of one caller for a set of queries.
fn compare_over_http(o: &Org, server: &Server, token: &str, who: &Who, contract: &mut Contract) {
    let mut ctx = who.ctx(o);
    let mut queries = vec![(String::new(), GraphQuery::default())];
    for vault in who.reads.iter().chain(&who.unreadable()) {
        queries.push((format!("?vault={}", encode(vault)), query(Some(vault))));
    }
    queries.push((
        "?as_of=2025-03-01&vault=org".into(),
        GraphQuery {
            as_of: Some("2025-03-01".into()),
            vault: Some("org".into()),
            ..GraphQuery::default()
        },
    ));
    queries.push((
        "?vault=org&folder=guides".into(),
        GraphQuery {
            vault: Some("org".into()),
            folder: Some("guides".into()),
            ..GraphQuery::default()
        },
    ));
    for (search, q) in queries {
        let what = format!("{} GET /api/graph{search}", who.chain);
        let got = server.get(&format!("/api/graph{search}"), token);
        let body = got.json();
        match answer(&mut ctx, &q) {
            Ok(direct) => {
                assert_eq!(got.status, 200, "{what}: {}", got.body);
                assert_eq!(body, direct, "{what}");
                contract.assert_valid("Graph", &body, &what);
            }
            Err(e) => {
                assert_eq!(got.status, status_of(e.code()).as_u16(), "{what}");
                assert_eq!(body, e.to_json(), "{what}");
                contract.assert_valid("ErrorBody", &body, &what);
            }
        }
        who.assert_nothing_unreadable(&body, &what);
    }
}

#[test]
fn over_http_the_graph_answers_as_in_process_for_every_caller() {
    let o = org();
    let server = Server::hosted(o.root());
    let mut contract = Contract::load();
    assert_eq!(contract.response_of("graph"), "Graph");
    let mut names = Vec::new();
    refs(contract.def("Graph"), &mut names);
    assert!(names.iter().any(|n| n == "#/$defs/GraphNote"), "{names:?}");
    for who in &CALLERS {
        let token = issue(o.root(), who.chain);
        compare_over_http(&o, &server, &token, who, &mut contract);
    }
}

#[test]
fn over_http_the_graph_wants_a_token_get_and_its_own_parameters() {
    let o = org();
    let server = Server::hosted(o.root());
    let token = issue(o.root(), "person:alice");
    for method in ["GET", "POST", "HEAD"] {
        let got = server.send(method, "/api/graph", None);
        assert_eq!(got.status, 401, "{method}");
        assert_eq!(got.header("www-authenticate"), Some("Bearer"));
    }
    for method in ["POST", "PUT", "DELETE", "HEAD"] {
        let got = server.send(method, "/api/graph", Some(&token));
        assert_eq!(got.status, 405, "{method}");
        assert_eq!(got.header("allow"), Some("GET"), "{method}");
    }
    for (search, field) in [
        ("?bogus=1", "bogus"),
        ("?vault=", "vault"),
        ("?vault=org&vault=org", "vault"),
        ("?vault=%ZZ", "vault"),
        ("?vault=%FF", "vault"),
        ("?as_of=HEAD", "as_of"),
        ("?folder=guides", "folder"),
    ] {
        let got = server.get(&format!("/api/graph{search}"), &token);
        assert_eq!(got.status, 400, "{search}: {}", got.body);
        let body = got.json();
        assert_eq!(body["error"]["code"], "invalid_argument", "{search}");
        assert_eq!(body["error"]["field"], field, "{search}");
    }
    let got = server.get("/api/graph?vault=team%2Ffinance", &token);
    assert_eq!(got.status, 404);
    let got = server.get("/api/graph?vault=team%2Fplatform", &token);
    assert_eq!(got.status, 200, "{}", got.body);
    assert_eq!(got.json()["vaults"][0]["id"], "team/platform");
}

#[test]
fn exograph_ui_serves_the_graph_of_its_person() {
    let o = org();
    let mut contract = Contract::load();
    for who in &CALLERS[..3] {
        let server = Server::local(o.root(), who.chain);
        let token = server.token.clone().unwrap();
        compare_over_http(&o, &server, &token, who, &mut contract);
    }
}
