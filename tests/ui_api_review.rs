//! `GET /api/review` (design spec, sections 8.5 and 16) enforces vault access exactly
//! as the tools do, over the organisation of `tests/ui_api.rs` (`tests/ui_routes`).
//!
//! - In process, for each of six callers: every item is a line of a vault the caller
//!   reads, which `read` serves that caller with the same tag and text; each readable
//!   vault's defect is there, and nothing of a vault the caller does not read (its id,
//!   a note's path, a word only it holds) is in any answer.
//! - The queue rule over `org` and `team/platform`: defects (no tag, no evidence),
//!   drift (`gone`, `changed`, `unresolved`), unreviewed inferences. Not in it: an
//!   endorsed `#hunch`, a drifted line a `[supersedes]` line replaces, and a drifted line
//!   an `[endorsed]` line with a sound anchor to the same code reviews (one anchored to
//!   other code does not clear it). An `[endorsed]` line
//!   written later takes its line out once the index holds it; one in another vault
//!   does not (contract row 39).
//! - `kind`, `limit` and the cursor: bound to its `kind` (a page may change `limit`, as
//!   with the tools), expired by a change to a readable vault and only by one, also by
//!   a file of the queue edited on disk before the index saw it.
//! - Over HTTP, hosted (each caller's own credential) and `exograph ui`: the route
//!   answers what the in-process answer is, each answer is a `Review` of
//!   `docs/contract/api-v1.json`, an error has the status of its code, and the route
//!   wants a good token, `GET`, and only its own parameters.

mod ui_api_schema;
mod ui_binary;
mod ui_routes;

use exograph::error::Error;
use exograph::mcp::api::review::{MAX_LIMIT, ReviewQuery, answer};
use exograph::mcp::api::status_of;
use exograph::mcp::{Ctx, call_tool};
use serde_json::{Value, json};
use ui_api_schema::{Contract, refs};
use ui_routes::{CALLERS, ELSEWHERE, NOTES, Org, REPO, Server, Who, encode, issue, org};

fn all(kind: Option<&str>) -> ReviewQuery {
    ReviewQuery {
        kind: kind.map(String::from),
        limit: Some(MAX_LIMIT.to_string()),
        ..ReviewQuery::default()
    }
}

fn items(answer: &Value) -> Vec<Value> {
    answer["items"].as_array().unwrap().clone()
}

fn code(result: Result<Value, Error>) -> String {
    match result {
        Ok(value) => panic!("answered {value}"),
        Err(e) => e.code().to_string(),
    }
}

/// (kind, vault, note, the start of the line's text) of each item.
fn summary(items: &[Value]) -> Vec<(String, String, String, String)> {
    items
        .iter()
        .map(|i| {
            let text = i["text"].as_str().unwrap();
            (
                i["kind"].as_str().unwrap().to_string(),
                i["vault"].as_str().unwrap().to_string(),
                i["note"].as_str().unwrap().to_string(),
                text.chars().take(30).collect(),
            )
        })
        .collect()
}

#[test]
fn every_caller_reviews_exactly_the_lines_the_tools_serve_it() {
    let o = org();
    for who in &CALLERS {
        let mut ctx = who.ctx(&o);
        let page = answer(&mut ctx, &all(None)).unwrap();
        who.assert_nothing_unreadable(&page, "review");
        let items = items(&page);
        assert_eq!(page["total"], items.len(), "{}", who.chain);
        assert_eq!(page["more"], false);
        assert!(page.get("cursor").is_none());
        for item in &items {
            let what = format!("{} {item}", who.chain);
            let vault = item["vault"].as_str().unwrap();
            assert!(who.reads.contains(&vault), "{what}");
            assert!(!who.unreadable().contains(&vault), "{what}");
            let read = call_tool(
                &mut ctx,
                "read",
                &json!({"vault": vault, "note": item["note"], "verbosity": "detailed"}),
            )
            .unwrap_or_else(|e| panic!("{what}: read {e}"));
            let line = read["lines"]
                .as_array()
                .unwrap()
                .iter()
                .find(|l| l["loc"]["line_id"] == item["line_id"])
                .unwrap_or_else(|| panic!("{what}: read has no such line"));
            assert_eq!(line["provenance"], item["provenance"], "{what}");
            let number = line["loc"]["lines"][0].as_u64().unwrap() as usize;
            let text = read["text"].as_str().unwrap().lines().nth(number - 1);
            assert_eq!(text, item["text"].as_str(), "{what}");
        }
        // Every readable vault's line with no tag is a defect.
        for (vault, path, word) in NOTES {
            let found = items.iter().any(|i| {
                i["kind"] == "defect"
                    && i["vault"] == vault
                    && i["note"] == path
                    && i["reason"] == "no provenance tag"
                    && i["text"] == format!("- [fact] The {word} gap")
            });
            assert_eq!(found, who.reads.contains(&vault), "{} {vault}", who.chain);
        }
        // Each kind is its own queue, in order.
        let mut joined = Vec::new();
        for kind in ["defect", "drift", "inference"] {
            let one = answer(&mut ctx, &all(Some(kind))).unwrap();
            assert!(items_of_kind(&one, kind), "{} {kind}", who.chain);
            joined.extend(self::items(&one));
        }
        assert_eq!(joined, items, "{}", who.chain);
    }
}

fn items_of_kind(page: &Value, kind: &str) -> bool {
    page["total"] == page["items"].as_array().unwrap().len()
        && page["items"]
            .as_array()
            .unwrap()
            .iter()
            .all(|i| i["kind"] == kind)
}

#[test]
fn the_queue_follows_the_rule_of_section_8_5() {
    let o = org();
    // juno reads agent/juno, org and team/platform.
    let juno = &CALLERS[3];
    let mut ctx = juno.ctx(&o);
    let got = items(&answer(&mut ctx, &all(None)).unwrap());
    let s = |kind: &str, vault: &str, note: &str, text: &str| {
        (
            kind.to_string(),
            vault.to_string(),
            note.to_string(),
            text.chars().take(30).collect::<String>(),
        )
    };
    assert_eq!(
        summary(&got),
        vec![
            s(
                "defect",
                "agent/juno",
                "plan.md",
                "- [fact] The junoword gap"
            ),
            s(
                "defect",
                "org",
                "guides/policies.md",
                "- [fact] Nothing stands behind this #stated"
            ),
            s("defect", "org", "handbook.md", "- [fact] The orgword gap"),
            s(
                "defect",
                "team/platform",
                "oncall.md",
                "- [fact] The teamword gap"
            ),
            s(
                "defect",
                "team/platform",
                "runbook.md",
                "- [idea] Pages could be batched #hunch"
            ),
            s(
                "drift",
                "org",
                "code.md",
                "- [fact] The old module is code://"
            ),
            s(
                "drift",
                "org",
                "code.md",
                "- [fact] The rate is code://example"
            ),
            s(
                "drift",
                "org",
                "drift.md",
                "- [fact] The legacy path is code://"
            ),
            s(
                "inference",
                "org",
                "guides/policies.md",
                "- [fact] @effective[2025-01-01,2025-06-01)"
            ),
            s(
                "inference",
                "team/platform",
                "runbook.md",
                "- [idea] Pages could be batched #hunch"
            ),
        ]
    );
    let reasons: Vec<&str> = got.iter().map(|i| i["reason"].as_str().unwrap()).collect();
    assert!(reasons[1].starts_with("no evidence"), "{reasons:?}");
    assert!(
        reasons[5].starts_with(&format!("gone code://{REPO}/src/old.rs#L1@")),
        "{reasons:?}"
    );
    // Endorsed with an anchor to other code: the drift stays.
    assert!(
        reasons[6].starts_with(&format!("changed code://{REPO}/src/moving.rs#L2@")),
        "{reasons:?}"
    );
    assert!(
        reasons[7].starts_with(&format!("unresolved code://{ELSEWHERE}/src/a.rs#L1@")),
        "{reasons:?}"
    );
    assert_eq!(reasons[8], "unreviewed #inferred");
    assert_eq!(reasons[9], "unreviewed #hunch");
    assert_eq!(got[0]["provenance"], Value::Null);
    assert_eq!(got[8]["provenance"], "inferred");
    // Cleared, so absent: the endorsed #hunch, the line a [supersedes] line replaces, and
    // the changed line an [endorsed] line with a sound anchor to the same code reviews.
    for cleared in [
        "The refund window may grow",
        "The older path is",
        "The helper is",
    ] {
        assert!(
            got.iter()
                .all(|i| !i["text"].as_str().unwrap().contains(cleared)),
            "{cleared}"
        );
    }

    // An [endorsed] line takes the inference out. A pointer resolves in its own vault
    // only (contract row 39), so a line of another vault, even one juno reads, cannot
    // review a line of org.
    let inferred = got[8]["line_id"].as_str().unwrap().to_string();
    let endorse = format!(
        "# Seen\n\n## Observations\n\n- [endorsed] Checked [[Policies#^{inferred}]] #stated (unsourced - owner fiat, review)\n"
    );
    o.write("team/platform", "seen.md", &endorse);
    o.sync();
    let mut ctx = juno.ctx(&o);
    let now = items(&answer(&mut ctx, &all(None)).unwrap());
    assert_eq!(now, got, "a pointer of team/platform does not reach org");
    // Written but not yet indexed: the item stays until the index holds the pointer
    // (design spec 8.4, 8.5).
    o.write("org", "seen.md", &endorse);
    let mut ctx = juno.ctx(&o);
    let now = items(&answer(&mut ctx, &all(None)).unwrap());
    assert_eq!(now, got, "the index has not seen the endorsement yet");
    o.sync();
    let mut ctx = juno.ctx(&o);
    let now = items(&answer(&mut ctx, &all(Some("inference"))).unwrap());
    assert_eq!(summary(&now), vec![summary(&got)[9].clone()]);
}

#[test]
fn a_page_keeps_to_its_kind_and_limit_and_expires_with_the_vault() {
    let o = org();
    let alice = &CALLERS[2];
    let mut ctx = alice.ctx(&o);
    let whole = items(&answer(&mut ctx, &all(None)).unwrap());
    assert!(whole.len() > 3);
    let mut walked = Vec::new();
    let mut q = ReviewQuery {
        limit: Some("2".into()),
        ..ReviewQuery::default()
    };
    let mut last = None;
    loop {
        let page = answer(&mut ctx, &q).unwrap();
        assert_eq!(page["total"], whole.len());
        let shown = items(&page);
        assert!(shown.len() <= 2 && !shown.is_empty());
        walked.extend(shown);
        match page["cursor"].as_str() {
            Some(cursor) => {
                assert_eq!(page["more"], true);
                last = Some(cursor.to_string());
                q.cursor = last.clone();
            }
            None => {
                assert_eq!(page["more"], false);
                break;
            }
        }
    }
    assert_eq!(walked, whole);
    let cursor = last.unwrap();

    for bad in [
        ReviewQuery {
            kind: Some("defect".into()),
            limit: Some("2".into()),
            cursor: Some(cursor.clone()),
        },
        ReviewQuery {
            cursor: Some("garbage".into()),
            ..ReviewQuery::default()
        },
        ReviewQuery {
            kind: Some("Defect".into()),
            ..ReviewQuery::default()
        },
        ReviewQuery {
            limit: Some("0".into()),
            ..ReviewQuery::default()
        },
        ReviewQuery {
            limit: Some((MAX_LIMIT + 1).to_string()),
            ..ReviewQuery::default()
        },
        ReviewQuery {
            limit: Some("ten".into()),
            ..ReviewQuery::default()
        },
    ] {
        assert_eq!(code(answer(&mut ctx, &bad)), "invalid_argument", "{bad:?}");
    }
    // As with the tools' cursors, a page may ask for another limit.
    let wider = ReviewQuery {
        limit: Some("3".into()),
        cursor: Some(cursor.clone()),
        ..ReviewQuery::default()
    };
    let rest = answer(&mut ctx, &wider).unwrap();
    assert_eq!(items(&rest), whole[whole.len() - items(&rest).len()..]);
    let good = ReviewQuery {
        limit: Some("2".into()),
        cursor: Some(cursor),
        ..ReviewQuery::default()
    };
    let before = answer(&mut ctx, &good).unwrap();
    // A note of the queue edited on disk, not yet indexed: the queue is read from it, so
    // the cursor expires, and holds again once the file is as it was.
    let file = o.root().join("vaults/person/alice/vendor.md");
    let original = std::fs::read_to_string(&file).unwrap();
    std::fs::write(&file, format!("{original}- [fact] One more line\n")).unwrap();
    assert_eq!(code(answer(&mut ctx, &good)), "cursor_expired");
    std::fs::write(&file, &original).unwrap();
    assert_eq!(answer(&mut ctx, &good).unwrap(), before);
    // A change alice cannot see keeps her cursor; one she can expires it.
    o.write("person/bob", "more.md", "# More\n\n- [fact] x #stated\n");
    o.sync();
    let mut ctx = alice.ctx(&o);
    assert_eq!(answer(&mut ctx, &good).unwrap(), before);
    o.write("person/alice", "more.md", "# More\n\n- [fact] x #stated\n");
    o.sync();
    let mut ctx = alice.ctx(&o);
    assert_eq!(code(answer(&mut ctx, &good)), "cursor_expired");
}

fn compare_over_http(o: &Org, server: &Server, token: &str, who: &Who, contract: &mut Contract) {
    let mut ctx: Ctx = who.ctx(o);
    let mut queries = vec![
        (String::new(), ReviewQuery::default()),
        ("?limit=200".to_string(), all(None)),
        (
            "?limit=1".to_string(),
            ReviewQuery {
                limit: Some("1".into()),
                ..ReviewQuery::default()
            },
        ),
        (
            "?kind=bogus".to_string(),
            ReviewQuery {
                kind: Some("bogus".into()),
                ..ReviewQuery::default()
            },
        ),
    ];
    for kind in ["defect", "drift", "inference"] {
        queries.push((format!("?kind={}&limit=200", encode(kind)), all(Some(kind))));
    }
    for (search, q) in queries {
        let what = format!("{} GET /api/review{search}", who.chain);
        let got = server.get(&format!("/api/review{search}"), token);
        let body = got.json();
        match answer(&mut ctx, &q) {
            Ok(direct) => {
                assert_eq!(got.status, 200, "{what}: {}", got.body);
                assert_eq!(body, direct, "{what}");
                contract.assert_valid("Review", &body, &what);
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
fn over_http_the_review_answers_as_in_process_for_every_caller() {
    let o = org();
    let server = Server::hosted(o.root());
    let mut contract = Contract::load();
    assert_eq!(contract.response_of("review"), "Review");
    let mut names = Vec::new();
    refs(contract.def("Review"), &mut names);
    assert!(names.iter().any(|n| n == "#/$defs/ReviewItem"), "{names:?}");
    for who in &CALLERS {
        let token = issue(o.root(), who.chain);
        compare_over_http(&o, &server, &token, who, &mut contract);
    }
}

#[test]
fn over_http_the_review_wants_a_token_get_and_its_own_parameters() {
    let o = org();
    let server = Server::hosted(o.root());
    let token = issue(o.root(), "person:bob");
    for method in ["GET", "POST", "HEAD"] {
        let got = server.send(method, "/api/review", None);
        assert_eq!(got.status, 401, "{method}");
        assert_eq!(got.header("www-authenticate"), Some("Bearer"));
    }
    for method in ["POST", "PUT", "PATCH", "HEAD"] {
        let got = server.send(method, "/api/review", Some(&token));
        assert_eq!(got.status, 405, "{method}");
        assert_eq!(got.header("allow"), Some("GET"), "{method}");
    }
    for (search, field) in [
        ("?vault=org", "vault"),
        ("?kind=", "kind"),
        ("?kind=drift&kind=drift", "kind"),
        ("?limit=0", "limit"),
        ("?limit=1e3", "limit"),
        ("?cursor=%E0%A4", "cursor"),
    ] {
        let got = server.get(&format!("/api/review{search}"), &token);
        assert_eq!(got.status, 400, "{search}: {}", got.body);
        let body = got.json();
        assert_eq!(body["error"]["code"], "invalid_argument", "{search}");
        assert_eq!(body["error"]["field"], field, "{search}");
    }
    let got = server.get("/api/review?kind=defect&limit=1", &token);
    assert_eq!(got.status, 200, "{}", got.body);
    let body = got.json();
    assert_eq!(body["items"].as_array().unwrap().len(), 1);
    assert_eq!(body["more"], true);
    let next = format!(
        "/api/review?kind=defect&limit=1&cursor={}",
        encode(body["cursor"].as_str().unwrap())
    );
    let got = server.get(&next, &token);
    assert_eq!(got.status, 200, "{}", got.body);
    assert_ne!(got.json()["items"], body["items"]);
}

#[test]
fn exograph_ui_serves_the_review_of_its_person() {
    let o = org();
    let mut contract = Contract::load();
    for who in &CALLERS[..3] {
        let server = Server::local(o.root(), who.chain);
        let token = server.token.clone().unwrap();
        compare_over_http(&o, &server, &token, who, &mut contract);
    }
}
