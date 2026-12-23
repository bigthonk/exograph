//! `GET /api/activity` (design spec, sections 8.5 and 16) enforces vault access exactly
//! as the tools do, over the organisation of `tests/ui_api.rs` (`tests/ui_routes`), with
//! writes made through `note_append` by three agents, one acting alone and two for a
//! person, and one by a person.
//!
//! - In process, for each of six callers: the list is the AI writes to the vaults the
//!   caller reads, and only those, newest first. Each line is one `read` serves that
//!   caller, with the same line id, tag and text. Nothing of a vault the caller does not
//!   read (its id, a note's path, a word only it holds) is in any answer, whatever the
//!   filter.
//! - The filters: `agent` (actor or name), `vault` (a vault outside reach is
//!   `not_found`, worded as one that does not exist), `provenance` (only those lines),
//!   `since` and `until` (a day or a time). A line edited out of its note is left out;
//!   a write with none left, or whose note moved, leaves the list, and a write of
//!   relations only is never in it.
//! - Pages: every write once, in order; the cursor is bound to the filters, and writes
//!   made while paging do not shift the pages after the first.
//! - Over HTTP, hosted (each caller's own credential) and `exograph ui`: the route
//!   answers what the in-process answer is, each answer is an `Activity` of
//!   `docs/contract/api-v1.json`, an error has the status of its code, and the route
//!   wants a good token, `GET`, and only its own parameters.

mod ui_api_schema;
mod ui_binary;
mod ui_routes;

use std::collections::BTreeSet;

use exograph::error::Error;
use exograph::mcp::api::activity::{ActivityQuery, MAX_LIMIT, answer};
use exograph::mcp::api::status_of;
use exograph::mcp::{Ctx, call_tool};
use serde_json::{Value, json};
use ui_api_schema::{Contract, refs};
use ui_routes::{CALLERS, NOTES, Org, Server, Who, encode, issue, org};

/// One `note_append` of the fixture: who, where, and its lines (category, text, tag).
struct Append {
    chain: &'static str,
    vault: &'static str,
    note: &'static str,
    lines: &'static [(&'static str, &'static str, &'static str)],
}

/// The writes of the fixture, in the order they are made. Each line's text is unique
/// and holds the word of its vault, so a vault's writes leak only by naming it.
const APPENDS: [Append; 8] = [
    Append {
        chain: "agent:juno",
        vault: "org",
        note: "agents/juno.md",
        lines: &[
            ("fact", "Juno saw the orgword cache warm", "stated"),
            ("fact", "Juno thinks orgword retries are capped", "inferred"),
            ("idea", "Juno guesses the orgword queue drains", "hunch"),
        ],
    },
    Append {
        chain: "agent:juno",
        vault: "team/platform",
        note: "pages.md",
        lines: &[("fact", "Juno thinks teamword pages batch", "inferred")],
    },
    Append {
        chain: "agent:juno",
        vault: "agent/juno",
        note: "own.md",
        lines: &[
            ("fact", "Juno keeps junoword plans", "stated"),
            ("fact", "Juno keeps junoword lists too", "stated"),
        ],
    },
    Append {
        chain: "person:alice > agent:narrow",
        vault: "person/alice",
        note: "narrow.md",
        lines: &[("fact", "Narrow filed aliceword receipts", "stated")],
    },
    Append {
        chain: "person:bob > agent:ledger-bot",
        vault: "team/finance",
        note: "totals.md",
        lines: &[
            ("fact", "Ledger summed financeword totals", "stated"),
            ("idea", "Ledger guesses financeword growth", "hunch"),
        ],
    },
    Append {
        chain: "person:bob > agent:ledger-bot",
        vault: "org",
        note: "spend.md",
        lines: &[("fact", "Ledger thinks orgword spend rose", "inferred")],
    },
    Append {
        chain: "person:carol",
        vault: "org",
        note: "carol.md",
        lines: &[("fact", "Carol herself wrote orgword minutes", "stated")],
    },
    Append {
        chain: "agent:juno",
        vault: "org",
        note: "agents/juno.md",
        lines: &[("fact", "Juno saw the orgword cache cool", "stated")],
    },
];

impl Append {
    fn is_ai(&self) -> bool {
        self.chain.contains("agent:")
    }

    fn actor(&self) -> &'static str {
        self.chain.rsplit(" > ").next().unwrap()
    }
}

fn caller(chain: &str) -> &'static Who {
    CALLERS.iter().find(|w| w.chain == chain).unwrap()
}

/// Makes one append of the fixture, through the tool.
fn append(o: &Org, a: &Append) {
    let mut ctx = caller(a.chain).ctx(o);
    let observations: Vec<Value> = a
        .lines
        .iter()
        .map(|(category, text, tag)| {
            json!({"category": category, "text": text, "provenance": tag, "unsourced": "test"})
        })
        .collect();
    let mut args = json!({"vault": a.vault, "note": a.note, "observations": observations});
    // A title only creates a note; a note there is appended to after reading it.
    if o.root().join("vaults").join(a.vault).join(a.note).exists() {
        let read = call_tool(&mut ctx, "read", &json!({"vault": a.vault, "note": a.note})).unwrap();
        args["expected_checksum"] = read["loc"]["checksum"].clone();
    } else {
        args["title"] = json!(format!("Activity {}", a.note));
    }
    call_tool(&mut ctx, "note_append", &args).unwrap_or_else(|e| panic!("{args}: {e}"));
}

/// The organisation, with the fixture's writes made and indexed.
fn activity_org() -> Org {
    let o = org();
    for a in &APPENDS {
        append(&o, a);
    }
    // A write of relations only: no observation line, so no row (it is in no
    // `expected` list, and every test that lists writes would see it).
    let mut juno = caller("agent:juno").ctx(&o);
    let args = json!({"vault": "org", "note": RELATIONS_ONLY, "title": "Activity links",
                      "relations": [{"type": "relates_to", "target": "Title orgword"}]});
    call_tool(&mut juno, "note_append", &args).unwrap_or_else(|e| panic!("{args}: {e}"));
    o.sync();
    o
}

/// The note of the fixture's write of relations only.
const RELATIONS_ONLY: &str = "agents/links.md";

fn everything() -> ActivityQuery {
    ActivityQuery {
        limit: Some(MAX_LIMIT.to_string()),
        ..ActivityQuery::default()
    }
}

fn writes(answer: &Value) -> Vec<Value> {
    answer["writes"].as_array().unwrap().clone()
}

fn code(result: Result<Value, Error>) -> String {
    match result {
        Ok(value) => panic!("answered {value}"),
        Err(e) => e.code().to_string(),
    }
}

/// Each write as (actor, vault, note, the texts its lines hold), sorted.
fn shape(writes: &[Value]) -> BTreeSet<(String, String, String, Vec<String>)> {
    writes
        .iter()
        .map(|w| {
            let texts = w["lines"]
                .as_array()
                .unwrap()
                .iter()
                .map(|l| {
                    let text = l["text"].as_str().unwrap();
                    let known = APPENDS
                        .iter()
                        .flat_map(|a| a.lines.iter())
                        .find(|(_, t, _)| text.contains(t))
                        .unwrap_or_else(|| panic!("a line nobody wrote: {text}"));
                    known.1.to_string()
                })
                .collect();
            (
                w["author"]["actor"].as_str().unwrap().to_string(),
                w["vault"].as_str().unwrap().to_string(),
                w["note"].as_str().unwrap().to_string(),
                texts,
            )
        })
        .collect()
}

/// What the fixture says the list holds for a caller who reads `reads`, among the
/// appends `keep` keeps, with only the lines `line` keeps.
fn expected(
    reads: &[&str],
    keep: impl Fn(&Append) -> bool,
    line: impl Fn(&str) -> bool,
) -> BTreeSet<(String, String, String, Vec<String>)> {
    APPENDS
        .iter()
        .filter(|a| a.is_ai() && reads.contains(&a.vault) && keep(a))
        .filter_map(|a| {
            let texts: Vec<String> = a
                .lines
                .iter()
                .filter(|(_, _, tag)| line(tag))
                .map(|(_, t, _)| t.to_string())
                .collect();
            (!texts.is_empty()).then(|| {
                (
                    a.actor().to_string(),
                    a.vault.to_string(),
                    a.note.to_string(),
                    texts,
                )
            })
        })
        .collect()
}

/// Fails unless the writes are newest first: by time, then vault and write id.
fn assert_ordered(writes: &[Value], what: &str) {
    let keys: Vec<(String, String, String)> = writes
        .iter()
        .map(|w| {
            (
                w["t"].as_str().unwrap().to_string(),
                w["vault"].as_str().unwrap().to_string(),
                w["write_id"].as_str().unwrap().to_string(),
            )
        })
        .collect();
    for pair in keys.windows(2) {
        let (a, b) = (&pair[0], &pair[1]);
        assert!(
            a.0 > b.0 || (a.0 == b.0 && (&a.1, &a.2) < (&b.1, &b.2)),
            "{what}: {a:?} before {b:?}"
        );
    }
}

#[test]
fn every_caller_sees_exactly_the_ai_writes_of_the_vaults_it_reads() {
    let o = activity_org();
    for who in &CALLERS {
        let mut ctx = who.ctx(&o);
        let page = answer(&mut ctx, &everything()).unwrap();
        who.assert_nothing_unreadable(&page, "activity");
        assert_eq!(page["more"], false, "{}", who.chain);
        assert!(page.get("cursor").is_none());
        let listed = writes(&page);
        assert_ordered(&listed, who.chain);
        assert_eq!(
            shape(&listed),
            expected(who.reads, |_| true, |_| true),
            "{}",
            who.chain
        );
        let ids: BTreeSet<&str> = listed
            .iter()
            .map(|w| w["write_id"].as_str().unwrap())
            .collect();
        assert_eq!(ids.len(), listed.len(), "{}: a write twice", who.chain);
        for w in &listed {
            // The author is the write's, an agent's, as the index holds it.
            assert!(
                ["ai", "mixed"].contains(&w["author"]["kind"].as_str().unwrap()),
                "{w}"
            );
            assert!(w["t"].as_str().unwrap().ends_with('Z'), "{w}");
            // Each line is one `read` serves this caller, with the same tag and text.
            let read = call_tool(
                &mut ctx,
                "read",
                &json!({"vault": w["vault"], "note": w["note"], "verbosity": "detailed"}),
            )
            .unwrap();
            let served = read["text"].as_str().unwrap();
            for line in w["lines"].as_array().unwrap() {
                let line_id = line["line_id"].as_str().unwrap();
                let obs = read["lines"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .find(|l| l["loc"]["line_id"] == line_id)
                    .unwrap_or_else(|| panic!("{}: read lacks {line}", who.chain));
                assert_eq!(obs["provenance"], line["provenance"], "{line}");
                assert_eq!(obs["category"], line["category"], "{line}");
                assert_eq!(obs["author"], w["author"], "{line}");
                let text = line["text"].as_str().unwrap();
                assert!(text.starts_with("- ["), "{text}");
                assert!(served.lines().any(|l| l == text), "{text} in {served}");
            }
        }
        // A write of relations only is not listed.
        assert!(!page.to_string().contains(RELATIONS_ONLY), "{}", who.chain);
        // A person's own write is never an agent's.
        assert!(!page.to_string().contains("Carol herself"), "{}", who.chain);
    }
}

#[test]
fn the_filters_narrow_the_list_and_keep_to_the_callers_reach() {
    let o = activity_org();
    let query = |f: &dyn Fn(&mut ActivityQuery)| {
        let mut q = everything();
        f(&mut q);
        q
    };
    for who in &CALLERS {
        let mut ctx = who.ctx(&o);
        let what = who.chain;
        // agent: the actor or the name, alike; one nobody is, or a person, is no write.
        for (agent, actor) in [
            ("juno", "agent:juno"),
            ("agent:juno", "agent:juno"),
            ("ledger-bot", "agent:ledger-bot"),
            ("agent:narrow", "agent:narrow"),
        ] {
            let page = answer(&mut ctx, &query(&|q| q.agent = Some(agent.to_string()))).unwrap();
            who.assert_nothing_unreadable(&page, "agent");
            assert_eq!(
                shape(&writes(&page)),
                expected(who.reads, |a| a.actor() == actor, |_| true),
                "{what} agent={agent}"
            );
        }
        for nobody in ["nobody", "carol", "person:carol", "agent:", "Juno"] {
            let page = answer(&mut ctx, &query(&|q| q.agent = Some(nobody.into()))).unwrap();
            assert_eq!(writes(&page), Vec::<Value>::new(), "{what} {nobody}");
        }
        // vault: a readable one; one outside reach reads as one that does not exist.
        for vault in who.reads {
            let page = answer(&mut ctx, &query(&|q| q.vault = Some(vault.to_string()))).unwrap();
            assert_eq!(
                shape(&writes(&page)),
                expected(who.reads, |a| a.vault == *vault, |_| true),
                "{what} vault={vault}"
            );
        }
        let mut wordings = BTreeSet::new();
        for vault in who.unreadable().into_iter().chain(["team/nothere", "x/y"]) {
            let refused = answer(&mut ctx, &query(&|q| q.vault = Some(vault.to_string())));
            let error = refused.expect_err(vault);
            assert_eq!(error.code(), "not_found", "{what} {vault}");
            wordings.insert(error.to_string().replace(vault, "<vault>"));
        }
        assert_eq!(wordings.len(), 1, "{what}: {wordings:?}");
        // provenance: the writes with such a line, and only those lines.
        for tag in ["stated", "inferred", "hunch"] {
            let page = answer(&mut ctx, &query(&|q| q.provenance = Some(tag.into()))).unwrap();
            assert_eq!(
                shape(&writes(&page)),
                expected(who.reads, |_| true, |t| t == tag),
                "{what} provenance={tag}"
            );
        }
        // Filters together.
        if !who.reads.contains(&"org") {
            continue;
        }
        let page = answer(
            &mut ctx,
            &query(&|q| {
                q.agent = Some("juno".into());
                q.vault = Some("org".into());
                q.provenance = Some("hunch".into());
            }),
        )
        .unwrap();
        assert_eq!(
            shape(&writes(&page)),
            expected(
                who.reads,
                |a| a.actor() == "agent:juno" && a.vault == "org",
                |t| t == "hunch"
            ),
            "{what} together"
        );
    }

    // since and until: a day or a time, both ends included.
    let juno = caller("agent:juno");
    let mut ctx = juno.ctx(&o);
    let all = writes(&answer(&mut ctx, &everything()).unwrap());
    assert!(all.len() >= 4, "{all:?}");
    let newest = all[0]["t"].as_str().unwrap().to_string();
    let oldest = all[all.len() - 1]["t"].as_str().unwrap().to_string();
    let day = |t: &str| t[..10].to_string();
    for (since, until, all_of_them) in [
        (Some(oldest.clone()), Some(newest.clone()), true),
        (Some(day(&oldest)), Some(day(&newest)), true),
        (Some(day(&oldest)), None, true),
        (None, Some(day(&newest)), true),
        (Some("2000-01-01".into()), Some("2000-01-01".into()), false),
        (Some("2999-01-01".into()), None, false),
        (None, Some("2000-01-01T00:00:00Z".into()), false),
    ] {
        let page = answer(
            &mut ctx,
            &query(&|q| {
                q.since.clone_from(&since);
                q.until.clone_from(&until);
            }),
        )
        .unwrap();
        let want = if all_of_them { all.clone() } else { Vec::new() };
        assert_eq!(writes(&page), want, "since {since:?} until {until:?}");
    }
    // A time past the newest write leaves it out; the second it was made keeps it.
    let page = answer(&mut ctx, &query(&|q| q.since = Some(newest.clone()))).unwrap();
    assert!(writes(&page).contains(&all[0]));
    let after = exograph::util::format_rfc3339(exograph::util::parse_rfc3339(&newest).unwrap() + 1);
    let page = answer(&mut ctx, &query(&|q| q.since = Some(after.clone()))).unwrap();
    assert!(!writes(&page).contains(&all[0]), "since {after}");

    // Arguments that are not values of the filter.
    for (field, bad) in [
        ("provenance", "stated,hunch"),
        ("provenance", "Stated"),
        ("since", "yesterday"),
        ("since", "2026-02-30"),
        ("until", "2026-1-1"),
        ("limit", "0"),
        ("limit", "201"),
        ("limit", "ten"),
        ("cursor", "nonsense"),
    ] {
        let q = query(&|q| match field {
            "provenance" => q.provenance = Some(bad.into()),
            "since" => q.since = Some(bad.into()),
            "until" => q.until = Some(bad.into()),
            "limit" => q.limit = Some(bad.into()),
            _ => q.cursor = Some(bad.into()),
        });
        let error = answer(&mut ctx, &q).expect_err(bad);
        assert_eq!(error.code(), "invalid_argument", "{field}={bad}");
        assert_eq!(error.to_json()["error"]["field"], field, "{field}={bad}");
    }
}

#[test]
fn a_line_edited_out_is_left_out_and_a_write_with_none_left_leaves_the_list() {
    let o = activity_org();
    let juno = caller("agent:juno");
    let mut ctx = juno.ctx(&o);
    let file = o.root().join("vaults/agent/juno/own.md");
    let body = std::fs::read_to_string(&file).unwrap();
    let kept: String = body
        .lines()
        .filter(|l| !l.contains("junoword lists"))
        .map(|l| format!("{l}\n"))
        .collect();
    assert_ne!(kept, body);
    o.write("agent/juno", "own.md", &kept);
    o.sync();
    let page = answer(
        &mut ctx,
        &ActivityQuery {
            vault: Some("agent/juno".into()),
            ..everything()
        },
    )
    .unwrap();
    let listed = writes(&page);
    assert_eq!(listed.len(), 1, "{page}");
    let texts: Vec<&str> = listed[0]["lines"]
        .as_array()
        .unwrap()
        .iter()
        .map(|l| l["text"].as_str().unwrap())
        .collect();
    assert_eq!(texts.len(), 1, "{texts:?}");
    assert!(texts[0].contains("junoword plans"), "{texts:?}");

    // With none of its lines left, or its note moved, the index no longer holds the
    // write, and the list leaves it out.
    let none: String = kept
        .lines()
        .filter(|l| !l.contains("junoword plans"))
        .map(|l| format!("{l}\n"))
        .collect();
    o.write("agent/juno", "own.md", &none);
    let platform = o.root().join("vaults/team/platform");
    std::fs::rename(platform.join("pages.md"), platform.join("moved.md")).unwrap();
    o.sync();
    let page = answer(&mut ctx, &everything()).unwrap();
    let vaults: Vec<String> = writes(&page)
        .iter()
        .map(|w| w["vault"].as_str().unwrap().to_string())
        .collect();
    assert_eq!(vaults, ["org", "org", "org"], "{page}");
}

#[test]
fn pages_give_every_write_once_and_hold_their_place() {
    let o = activity_org();
    let juno = caller("agent:juno");
    let mut ctx = juno.ctx(&o);
    let all = writes(&answer(&mut ctx, &everything()).unwrap());
    assert_eq!(all.len(), 5, "{all:?}");
    for limit in [1, 2, 3] {
        let mut seen = Vec::new();
        let mut cursor = None;
        loop {
            let page = answer(
                &mut ctx,
                &ActivityQuery {
                    limit: Some(limit.to_string()),
                    cursor: cursor.clone(),
                    ..ActivityQuery::default()
                },
            )
            .unwrap();
            let got = writes(&page);
            assert!(got.len() <= limit);
            seen.extend(got);
            if page["more"] == false {
                assert!(page.get("cursor").is_none());
                break;
            }
            cursor = Some(page["cursor"].as_str().unwrap().to_string());
        }
        assert_eq!(seen, all, "limit {limit}");
    }
    let first = answer(
        &mut ctx,
        &ActivityQuery {
            limit: Some("2".into()),
            ..ActivityQuery::default()
        },
    )
    .unwrap();
    let cursor = first["cursor"].as_str().unwrap().to_string();
    // A new write, made while a person pages back, does not shift the next page. Write
    // times are whole seconds, so it is made in a later second than the writes listed.
    let newest = all[0]["t"].as_str().unwrap().to_string();
    while exograph::util::format_rfc3339(exograph::util::now_unix()) <= newest {
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
    append(
        &o,
        &Append {
            chain: "agent:juno",
            vault: "org",
            note: "agents/later.md",
            lines: &[("fact", "Juno wrote orgword later", "stated")],
        },
    );
    o.sync();
    let next = answer(
        &mut ctx,
        &ActivityQuery {
            limit: Some("3".into()),
            cursor: Some(cursor.clone()),
            ..ActivityQuery::default()
        },
    )
    .unwrap();
    assert_eq!(writes(&next), all[2..].to_vec());
    let now = writes(&answer(&mut ctx, &everything()).unwrap());
    assert_eq!(now.len(), 6);
    assert!(
        now[0]["lines"][0]["text"]
            .as_str()
            .unwrap()
            .contains("later")
    );
    // The cursor is bound to the filters, not to the limit.
    for other in [
        ActivityQuery {
            agent: Some("juno".into()),
            ..ActivityQuery::default()
        },
        ActivityQuery {
            vault: Some("org".into()),
            ..ActivityQuery::default()
        },
        ActivityQuery {
            provenance: Some("stated".into()),
            ..ActivityQuery::default()
        },
        ActivityQuery {
            since: Some("2000-01-01".into()),
            ..ActivityQuery::default()
        },
    ] {
        let q = ActivityQuery {
            cursor: Some(cursor.clone()),
            ..other
        };
        assert_eq!(code(answer(&mut ctx, &q)), "invalid_argument", "{q:?}");
    }
}

fn compare_over_http(o: &Org, server: &Server, token: &str, who: &Who, contract: &mut Contract) {
    let mut ctx: Ctx = who.ctx(o);
    let mut queries = vec![
        (String::new(), ActivityQuery::default()),
        ("?limit=200".to_string(), everything()),
        (
            "?limit=1".to_string(),
            ActivityQuery {
                limit: Some("1".into()),
                ..ActivityQuery::default()
            },
        ),
        (
            "?provenance=bogus".to_string(),
            ActivityQuery {
                provenance: Some("bogus".into()),
                ..ActivityQuery::default()
            },
        ),
    ];
    for (vault, _, _) in NOTES {
        queries.push((
            format!("?vault={}&limit=200", encode(vault)),
            ActivityQuery {
                vault: Some(vault.into()),
                ..everything()
            },
        ));
    }
    for agent in ["agent:juno", "ledger-bot"] {
        queries.push((
            format!("?agent={}&provenance=stated", encode(agent)),
            ActivityQuery {
                agent: Some(agent.into()),
                provenance: Some("stated".into()),
                ..ActivityQuery::default()
            },
        ));
    }
    for (search, q) in queries {
        let what = format!("{} GET /api/activity{search}", who.chain);
        let got = server.get(&format!("/api/activity{search}"), token);
        let body = got.json();
        match answer(&mut ctx, &q) {
            Ok(direct) => {
                assert_eq!(got.status, 200, "{what}: {}", got.body);
                assert_eq!(body, direct, "{what}");
                contract.assert_valid("Activity", &body, &what);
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
fn over_http_the_activity_answers_as_in_process_for_every_caller() {
    let o = activity_org();
    let server = Server::hosted(o.root());
    let mut contract = Contract::load();
    assert_eq!(contract.response_of("activity"), "Activity");
    let mut names = Vec::new();
    refs(contract.def("Activity"), &mut names);
    assert!(
        names.iter().any(|n| n == "#/$defs/ActivityWrite"),
        "{names:?}"
    );
    // The schema refuses what the route never answers.
    let wrong = json!({"writes": [{"t": "x", "write_id": "s.1", "vault": "org", "note": "a.md",
                                   "lines": []}], "more": false});
    assert!(!contract.check("Activity", &wrong).is_empty());
    for who in &CALLERS {
        let token = issue(o.root(), who.chain);
        compare_over_http(&o, &server, &token, who, &mut contract);
    }
}

#[test]
fn over_http_the_activity_wants_a_token_get_and_its_own_parameters() {
    let o = activity_org();
    let server = Server::hosted(o.root());
    let token = issue(o.root(), "person:bob");
    for method in ["GET", "POST", "HEAD"] {
        let got = server.send(method, "/api/activity", None);
        assert_eq!(got.status, 401, "{method}");
        assert_eq!(got.header("www-authenticate"), Some("Bearer"));
    }
    for method in ["POST", "PUT", "PATCH", "DELETE", "HEAD"] {
        let got = server.send(method, "/api/activity", Some(&token));
        assert_eq!(got.status, 405, "{method}");
        assert_eq!(got.header("allow"), Some("GET"), "{method}");
    }
    for (search, field) in [
        ("?kind=defect", "kind"),
        ("?agent=", "agent"),
        ("?vault=org&vault=org", "vault"),
        ("?limit=0", "limit"),
        ("?since=today", "since"),
        ("?cursor=%E0%A4", "cursor"),
    ] {
        let got = server.get(&format!("/api/activity{search}"), &token);
        assert_eq!(got.status, 400, "{search}: {}", got.body);
        let body = got.json();
        assert_eq!(body["error"]["code"], "invalid_argument", "{search}");
        assert_eq!(body["error"]["field"], field, "{search}");
    }
    let got = server.get("/api/activity?vault=team%2Fplatform", &token);
    assert_eq!(got.status, 404, "{}", got.body);
    let got = server.get("/api/activity?limit=1", &token);
    assert_eq!(got.status, 200, "{}", got.body);
    let body = got.json();
    assert_eq!(body["writes"].as_array().unwrap().len(), 1);
    assert_eq!(body["more"], true);
    let next = format!(
        "/api/activity?limit=1&cursor={}",
        encode(body["cursor"].as_str().unwrap())
    );
    let got = server.get(&next, &token);
    assert_eq!(got.status, 200, "{}", got.body);
    assert_ne!(got.json()["writes"], body["writes"]);
}

#[test]
fn exograph_ui_serves_the_activity_of_its_person() {
    let o = activity_org();
    let mut contract = Contract::load();
    for who in &CALLERS[..3] {
        let server = Server::local(o.root(), who.chain);
        let token = server.token.clone().unwrap();
        compare_over_http(&o, &server, &token, who, &mut contract);
    }
}
