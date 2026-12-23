//! The review inbox's triage routes enforce vault access and human provenance.
//!
//! Over the organisation of `tests/ui_routes`:
//!
//! - A person drafts, accepts, corrects and dismisses a line of a vault they write.
//!   The appended line is `#stated`, stamped by that person, and the write is the
//!   note file `note_append` produces.
//! - A caller whose chain is not one person is `refused` on a write, and the note
//!   is unchanged. A vault the caller cannot read is `not_found`.
//! - Over HTTP, hosted, each of the six callers drafts a line of every vault it
//!   reads, and the answer is the in-process draft. A vault it does not read is
//!   `not_found`, and the answer names nothing of that vault.
//! - `Exograph-Session` names a write session, as on a tool call. A missing header
//!   still runs in the credential session. `GET` is 405. The answers match
//!   `docs/contract/api-v1.json`.
//! - A triage write in a write session records what that session served, not what
//!   the credential's API session browsed. Of two writes sent together in one
//!   session, one runs and the other is `refused`: the session writes once.

mod ui_api_schema;
mod ui_binary;
mod ui_routes;

use exograph::mcp::api::status_of;
use exograph::mcp::api::triage::{Route, answer};
use std::collections::BTreeSet;
use std::sync::Barrier;

use serde_json::{Value, json};
use ui_api_schema::{Contract, refs};
use ui_routes::{CALLERS, NOTES, Org, Server, Who, encode, issue, org};

fn defect(server: &Server, token: &str, vault: &str, note: &str) -> Value {
    let got = server.get(
        &format!("/api/review?kind={}&limit=200", encode("defect")),
        token,
    );
    assert_eq!(got.status, 200, "{}", got.body);
    got.json()["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|item| item["vault"] == vault && item["note"] == note)
        .cloned()
        .unwrap_or_else(|| panic!("no defect in {vault} {note}: {}", got.body))
}

fn note_text(o: &Org, vault: &str, path: &str) -> String {
    std::fs::read_to_string(o.root().join("vaults").join(vault).join(path)).unwrap()
}

fn post_json(
    server: &Server,
    path: &str,
    token: &str,
    body: &Value,
    extra: &[(&str, &str)],
) -> ui_routes::Answer {
    server.send_body("POST", path, Some(token), Some(&body.to_string()), extra)
}

fn draft_body(item: &Value) -> Value {
    json!({
        "vault": item["vault"],
        "note": item["note"],
        "line_id": item["line_id"],
    })
}

fn open_write(server: &Server, token: &str) -> String {
    let opened = post_json(server, "/api/session/new", token, &json!({}), &[]);
    assert_eq!(opened.status, 200, "{}", opened.body);
    opened.json()["session"].as_str().unwrap().to_string()
}

#[test]
fn a_person_drafts_and_accepts_with_human_provenance() {
    let o = org();
    let server = Server::hosted(o.root());
    let token = issue(o.root(), "person:carol");
    let item = defect(&server, &token, "org", "handbook.md");
    let before = note_text(&o, "org", "handbook.md");

    let session = open_write(&server, &token);
    let header = [("Exograph-Session", session.as_str())];
    let drafted = post_json(
        &server,
        "/api/review/draft",
        &token,
        &draft_body(&item),
        &header,
    );
    assert_eq!(drafted.status, 200, "{}", drafted.body);
    let draft = drafted.json();
    let mut contract = Contract::load();
    contract.assert_valid("CorrectionDraft", &draft, "POST /api/review/draft");
    assert_eq!(draft["category"], "supersedes");
    assert_eq!(draft["label"], "correct");
    assert!(
        draft["text"]
            .as_str()
            .unwrap()
            .contains(&format!("#^{}", item["line_id"].as_str().unwrap()))
    );
    assert_eq!(
        note_text(&o, "org", "handbook.md"),
        before,
        "draft writes nothing"
    );

    let accepted = post_json(
        &server,
        "/api/review/accept",
        &token,
        &json!({
            "vault": item["vault"],
            "note": item["note"],
            "line_id": item["line_id"],
            "expected_checksum": draft["expected_checksum"],
            "unsourced": "review inbox",
        }),
        &header,
    );
    assert_eq!(accepted.status, 200, "{}", accepted.body);
    let answer = accepted.json();
    contract.assert_valid("AppendResult", &answer, "POST /api/review/accept");
    assert_eq!(answer["author"]["kind"], "human");
    assert_eq!(answer["author"]["actor"], "person:carol");
    let text = answer["text"].as_array().expect("detailed text");
    let written = text[0].as_str().unwrap();
    assert!(written.contains("#stated"), "{written}");
    assert!(written.contains("by:carol@"), "{written}");
    assert!(written.contains("[endorsed]"), "{written}");
    let after = note_text(&o, "org", "handbook.md");
    assert!(after.contains(written), "{after}");
    for line in before.lines().filter(|line| !line.is_empty()) {
        assert!(
            after.contains(line),
            "the original line stayed: {line}\n{after}"
        );
    }
    let ended = post_json(
        &server,
        "/api/review/draft",
        &token,
        &draft_body(&item),
        &header,
    );
    assert_eq!(ended.status, 404, "{}", ended.body);
    assert_eq!(ended.json()["error"]["code"], "not_found");
}

#[test]
fn correct_and_dismiss_append_stated_lines() {
    let o = org();
    let server = Server::local(o.root(), "person:carol");
    let token = server.token.clone().unwrap();

    let item = defect(&server, &token, "org", "handbook.md");
    let draft = post_json(
        &server,
        "/api/review/draft",
        &token,
        &draft_body(&item),
        &[],
    )
    .json();
    let corrected = post_json(
        &server,
        "/api/review/correct",
        &token,
        &json!({
            "vault": item["vault"],
            "note": item["note"],
            "line_id": item["line_id"],
            "expected_checksum": draft["expected_checksum"],
            "text": draft["text"],
            "unsourced": "corrected in review",
        }),
        &[],
    );
    assert_eq!(corrected.status, 200, "{}", corrected.body);
    let line = corrected.json()["text"][0].as_str().unwrap().to_string();
    assert!(line.contains("[supersedes]"), "{line}");
    assert!(line.contains("#stated"), "{line}");
    assert!(line.contains("by:carol@"), "{line}");

    let other = defect(&server, &token, "person/carol", "carol.md");
    let draft = post_json(
        &server,
        "/api/review/draft",
        &token,
        &draft_body(&other),
        &[],
    )
    .json();
    let dismissed = post_json(
        &server,
        "/api/review/dismiss",
        &token,
        &json!({
            "vault": other["vault"],
            "note": other["note"],
            "line_id": other["line_id"],
            "expected_checksum": draft["expected_checksum"],
            "unsourced": "set aside",
        }),
        &[],
    );
    assert_eq!(dismissed.status, 200, "{}", dismissed.body);
    let line = dismissed.json()["text"][0].as_str().unwrap().to_string();
    assert!(line.contains("[endorsed]"), "{line}");
    assert!(line.contains("Dismissed"), "{line}");
    assert!(line.contains("#stated"), "{line}");
}

#[test]
fn an_agent_is_refused_and_an_unreadable_vault_is_not_found() {
    let o = org();
    let server = Server::hosted(o.root());
    let carol = issue(o.root(), "person:carol");
    let item = defect(&server, &carol, "org", "handbook.md");
    let draft = post_json(
        &server,
        "/api/review/draft",
        &carol,
        &draft_body(&item),
        &[],
    )
    .json();
    let before = note_text(&o, "org", "handbook.md");

    let agent = issue(o.root(), "agent:juno");
    let refused = post_json(
        &server,
        "/api/review/accept",
        &agent,
        &json!({
            "vault": item["vault"],
            "note": item["note"],
            "line_id": item["line_id"],
            "expected_checksum": draft["expected_checksum"],
            "unsourced": "agent write",
        }),
        &[],
    );
    assert_eq!(refused.status, 403, "{}", refused.body);
    assert_eq!(refused.json()["error"]["code"], "refused");
    assert_eq!(note_text(&o, "org", "handbook.md"), before);

    // Refused in a write session, the write leaves that session open.
    let session = open_write(&server, &agent);
    let header = [("Exograph-Session", session.as_str())];
    let in_session = post_json(
        &server,
        "/api/review/dismiss",
        &agent,
        &json!({
            "vault": item["vault"],
            "note": item["note"],
            "line_id": item["line_id"],
            "expected_checksum": draft["expected_checksum"],
            "unsourced": "agent write",
        }),
        &header,
    );
    assert_eq!(in_session.status, 403, "{}", in_session.body);
    assert_eq!(in_session.json()["error"]["code"], "refused");
    assert_eq!(note_text(&o, "org", "handbook.md"), before);
    let still_open = post_json(
        &server,
        "/api/review/draft",
        &agent,
        &draft_body(&item),
        &header,
    );
    assert_eq!(still_open.status, 200, "{}", still_open.body);

    let hidden = post_json(
        &server,
        "/api/review/draft",
        &carol,
        &json!({
            "vault": "person/bob",
            "note": "diary.md",
            "line_id": item["line_id"],
        }),
        &[],
    );
    assert_eq!(hidden.status, 404, "{}", hidden.body);
    assert_eq!(hidden.json()["error"]["code"], "not_found");
    assert!(!hidden.body.contains("bobword"), "{}", hidden.body);

    let who = CALLERS
        .iter()
        .find(|who| who.chain == "person:carol")
        .unwrap();
    assert!(!who.reads.contains(&"person/bob"));
    assert!(who.unreadable().contains(&"person/bob"));
}

fn compare_draft(o: &Org, server: &Server, token: &str, who: &Who, contract: &mut Contract) {
    let listed = server.get(
        &format!("/api/review?kind={}&limit=200", encode("defect")),
        token,
    );
    assert_eq!(listed.status, 200, "{}: {}", who.chain, listed.body);
    who.assert_nothing_unreadable(&listed.json(), "review");
    let items = listed.json()["items"].as_array().unwrap().clone();
    for (vault, note, word) in NOTES {
        if !who.reads.contains(&vault) {
            let hidden = post_json(
                server,
                "/api/review/draft",
                token,
                &json!({
                    "vault": vault,
                    "note": note,
                    "line_id": "0123456789ab",
                }),
                &[],
            );
            let what = format!("{} POST /api/review/draft {vault}", who.chain);
            assert_eq!(hidden.status, 404, "{what}: {}", hidden.body);
            assert_eq!(hidden.json()["error"]["code"], "not_found", "{what}");
            contract.assert_valid("ErrorBody", &hidden.json(), &what);
            // The request named this vault and note, so the error may repeat those.
            // It must not hold a word only that vault has.
            assert!(!hidden.body.contains(word), "{what}: {}", hidden.body);
            continue;
        }
        let item = items
            .iter()
            .find(|item| item["vault"] == vault && item["note"] == note)
            .unwrap_or_else(|| panic!("{}: no defect in {vault} {note}", who.chain));
        let body = draft_body(item);
        let got = post_json(server, "/api/review/draft", token, &body, &[]);
        let mut ctx = who.ctx(o);
        let what = format!("{} POST /api/review/draft {vault}", who.chain);
        match answer(&mut ctx, Route::Draft, &body) {
            Ok(direct) => {
                assert_eq!(got.status, 200, "{what}: {}", got.body);
                assert_eq!(got.json(), direct, "{what}");
                contract.assert_valid("CorrectionDraft", &got.json(), &what);
            }
            Err(error) => {
                assert_eq!(got.status, status_of(error.code()).as_u16(), "{what}");
                assert_eq!(got.json(), error.to_json(), "{what}");
                contract.assert_valid("ErrorBody", &got.json(), &what);
            }
        }
        who.assert_nothing_unreadable(&got.json(), &what);
    }
}

#[test]
fn over_http_a_draft_answers_as_in_process_for_every_caller() {
    let o = org();
    let server = Server::hosted(o.root());
    let mut contract = Contract::load();
    assert_eq!(contract.response_of("review_draft"), "CorrectionDraft");
    assert_eq!(contract.response_of("review_accept"), "AppendResult");
    assert_eq!(contract.response_of("review_correct"), "AppendResult");
    assert_eq!(contract.response_of("review_dismiss"), "AppendResult");
    let mut names = Vec::new();
    refs(contract.def("CorrectionDraft"), &mut names);
    refs(contract.def("ReviewDraftRequest"), &mut names);
    refs(contract.def("ReviewTriageRequest"), &mut names);
    assert!(
        names.iter().any(|name| name == "#/$defs/ReviewSource"),
        "{names:?}"
    );
    for who in &CALLERS {
        let token = issue(o.root(), who.chain);
        compare_draft(&o, &server, &token, who, &mut contract);
    }
}

#[test]
fn the_triage_routes_want_post_json_and_a_token() {
    let o = org();
    let server = Server::hosted(o.root());
    let token = issue(o.root(), "person:bob");
    for path in [
        "/api/review/draft",
        "/api/review/accept",
        "/api/review/correct",
        "/api/review/dismiss",
    ] {
        let missing = server.send("POST", path, None);
        assert_eq!(missing.status, 401, "{path}");
        let got = server.send("GET", path, Some(&token));
        assert_eq!(got.status, 405, "{path}: {}", got.body);
        assert_eq!(got.header("allow"), Some("POST"), "{path}");
    }
    let item = defect(&server, &token, "org", "handbook.md");
    let draft = post_json(
        &server,
        "/api/review/draft",
        &token,
        &draft_body(&item),
        &[],
    )
    .json();
    let stale = post_json(
        &server,
        "/api/review/accept",
        &token,
        &json!({
            "vault": item["vault"],
            "note": item["note"],
            "line_id": item["line_id"],
            "expected_checksum": "sha256:0000000000000000000000000000000000000000000000000000000000000000",
            "unsourced": "review",
        }),
        &[],
    );
    assert_eq!(stale.status, 409, "{}", stale.body);
    assert_eq!(stale.json()["error"]["code"], "stale_checksum");
    assert_eq!(draft["line_id"], item["line_id"]);

    // A POST with no body has no Content-Type, so the route answers 415.
    let bare = server.send("POST", "/api/review/draft", Some(&token));
    assert_eq!(bare.status, 415, "{}", bare.body);

    let unknown = post_json(
        &server,
        "/api/review/draft",
        &token,
        &json!({
            "vault": item["vault"],
            "note": item["note"],
            "line_id": item["line_id"],
            "extra": true,
        }),
        &[],
    );
    assert_eq!(unknown.status, 400, "{}", unknown.body);
    assert_eq!(unknown.json()["error"]["code"], "invalid_argument");

    let missing_text = post_json(
        &server,
        "/api/review/correct",
        &token,
        &json!({
            "vault": item["vault"],
            "note": item["note"],
            "line_id": item["line_id"],
            "expected_checksum": draft["expected_checksum"],
            "unsourced": "review",
        }),
        &[],
    );
    assert_eq!(missing_text.status, 400, "{}", missing_text.body);
    assert_eq!(missing_text.json()["error"]["code"], "invalid_argument");
}

#[test]
fn endorsing_a_drifted_line_needs_a_current_anchor() {
    let o = org();
    let server = Server::hosted(o.root());
    let token = issue(o.root(), "person:carol");
    let listed = server.get(
        &format!("/api/review?kind={}&limit=200", encode("drift")),
        &token,
    );
    assert_eq!(listed.status, 200, "{}", listed.body);
    let item = listed.json()["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|item| item["vault"] == "org")
        .cloned()
        .expect("org has a drift item");
    let draft = post_json(
        &server,
        "/api/review/draft",
        &token,
        &draft_body(&item),
        &[],
    )
    .json();
    let old = draft["anchors"]
        .as_array()
        .and_then(|anchors| anchors.first())
        .and_then(Value::as_str)
        .expect("the drifted line carries an anchor");
    let refused = post_json(
        &server,
        "/api/review/accept",
        &token,
        &json!({
            "vault": item["vault"],
            "note": item["note"],
            "line_id": item["line_id"],
            "expected_checksum": draft["expected_checksum"],
            "text": format!(
                "Accepted [[{}#^{}]] {old}",
                draft["title"].as_str().unwrap(),
                item["line_id"].as_str().unwrap()
            ),
            "unsourced": "review",
        }),
        &[],
    );
    assert_eq!(refused.status, 400, "{}", refused.body);
    assert_eq!(refused.json()["error"]["code"], "invalid_argument");
}

#[test]
fn a_write_session_is_this_credential_s_and_a_failed_write_leaves_it_open() {
    let o = org();
    let server = Server::hosted(o.root());
    let token = issue(o.root(), "person:carol");
    let other = issue(o.root(), "person:bob");
    let item = defect(&server, &token, "org", "handbook.md");

    let unknown = post_json(
        &server,
        "/api/review/draft",
        &token,
        &draft_body(&item),
        &[("Exograph-Session", "0123456789abcdef0123456789abcdef")],
    );
    assert_eq!(unknown.status, 404, "{}", unknown.body);
    assert_eq!(unknown.json()["error"]["code"], "not_found");

    let session = open_write(&server, &token);
    let header = [("Exograph-Session", session.as_str())];
    let stolen = post_json(
        &server,
        "/api/review/draft",
        &other,
        &draft_body(&item),
        &header,
    );
    assert_eq!(stolen.status, 404, "{}", stolen.body);
    assert_eq!(stolen.json()["error"]["code"], "not_found");

    let drafted = post_json(
        &server,
        "/api/review/draft",
        &token,
        &draft_body(&item),
        &header,
    );
    assert_eq!(drafted.status, 200, "{}", drafted.body);
    let draft = drafted.json();
    let stale = post_json(
        &server,
        "/api/review/accept",
        &token,
        &json!({
            "vault": item["vault"],
            "note": item["note"],
            "line_id": item["line_id"],
            "expected_checksum": "sha256:0000000000000000000000000000000000000000000000000000000000000000",
            "unsourced": "review",
        }),
        &header,
    );
    assert_eq!(stale.status, 409, "{}", stale.body);
    assert_eq!(stale.json()["error"]["code"], "stale_checksum");

    let accepted = post_json(
        &server,
        "/api/review/accept",
        &token,
        &json!({
            "vault": item["vault"],
            "note": item["note"],
            "line_id": item["line_id"],
            "expected_checksum": draft["expected_checksum"],
            "unsourced": "review inbox",
        }),
        &header,
    );
    assert_eq!(accepted.status, 200, "{}", accepted.body);
}

/// The notes in a detailed write's `served`, as `vault/path`.
fn served_notes(answer: &Value) -> BTreeSet<String> {
    answer["served"]["notes"]
        .as_array()
        .unwrap_or_else(|| panic!("no served notes: {answer}"))
        .iter()
        .map(|n| {
            format!(
                "{}/{}",
                n["vault"].as_str().unwrap(),
                n["path"].as_str().unwrap()
            )
        })
        .collect()
}

#[test]
fn a_triage_write_records_what_its_write_session_served() {
    let o = org();
    let server = Server::hosted(o.root());
    let token = issue(o.root(), "person:carol");
    let item = defect(&server, &token, "org", "handbook.md");
    // The tab browses a note in the credential's API session.
    let browsed = post_json(
        &server,
        "/api/read",
        &token,
        &json!({"vault": "org", "note": "sources/interview.md"}),
        &[],
    );
    assert_eq!(browsed.status, 200, "{}", browsed.body);

    // The inbox drafts and writes in a write session of its own: the write records
    // the note it was served there, and nothing the tab browsed.
    let session = open_write(&server, &token);
    let header = [("Exograph-Session", session.as_str())];
    let drafted = post_json(
        &server,
        "/api/review/draft",
        &token,
        &draft_body(&item),
        &header,
    );
    assert_eq!(drafted.status, 200, "{}", drafted.body);
    let accepted = post_json(
        &server,
        "/api/review/accept",
        &token,
        &json!({
            "vault": item["vault"],
            "note": item["note"],
            "line_id": item["line_id"],
            "expected_checksum": drafted.json()["expected_checksum"],
            "unsourced": "review inbox",
        }),
        &header,
    );
    assert_eq!(accepted.status, 200, "{}", accepted.body);
    let answer = accepted.json();
    assert_eq!(
        served_notes(&answer),
        BTreeSet::from(["org/handbook.md".to_string()]),
        "{answer}"
    );
    let in_session_reads = answer["served"]["tools"]["read"].as_u64().unwrap();

    // Without the header, a triage write is the API session's, which served the
    // browsed note as well as the line it reviews.
    let own = defect(&server, &token, "person/carol", "carol.md");
    let drafted = post_json(&server, "/api/review/draft", &token, &draft_body(&own), &[]);
    assert_eq!(drafted.status, 200, "{}", drafted.body);
    let dismissed = post_json(
        &server,
        "/api/review/dismiss",
        &token,
        &json!({
            "vault": own["vault"],
            "note": own["note"],
            "line_id": own["line_id"],
            "expected_checksum": drafted.json()["expected_checksum"],
            "unsourced": "review inbox",
        }),
        &[],
    );
    assert_eq!(dismissed.status, 200, "{}", dismissed.body);
    // Accept and dismiss run the same reads. Before its write, the write session read
    // once (the draft) and the API session twice (the browse and the draft), so the
    // draft counted in the write's read-set: draft and write share one session.
    let api_reads = dismissed.json()["served"]["tools"]["read"]
        .as_u64()
        .unwrap();
    assert_eq!(
        in_session_reads + 1,
        api_reads,
        "{answer}\n{}",
        dismissed.body
    );
    assert_eq!(
        served_notes(&dismissed.json()),
        BTreeSet::from([
            "org/sources/interview.md".to_string(),
            "person/carol/carol.md".to_string(),
        ]),
        "{}",
        dismissed.body
    );
}

#[test]
fn a_write_session_runs_one_triage_write_at_a_time_and_writes_once() {
    let o = org();
    // Many notes make the inbox check of a write slow: it runs after the write has
    // taken the session (`Sessions::begin`) and reads every vault the caller reads.
    // Two writes sent together then meet inside that window, which is far longer
    // than the gap between their arrivals. They go in `person/carol`, which sorts
    // after `org`, so once indexed they do not push `handbook.md` off the inbox page.
    for i in 0..300 {
        o.write(
            "person/carol",
            &format!("bulk/n{i}.md"),
            &format!(
                "---\ntitle: Bulk {i}\n---\n# Bulk {i}\n\n## Observations\n\n- [fact] Bulk gap {i}\n"
            ),
        );
    }
    let server = Server::hosted(o.root());
    let token = issue(o.root(), "person:carol");
    let item = defect(&server, &token, "org", "handbook.md");
    let before = note_text(&o, "org", "handbook.md");
    let session = open_write(&server, &token);
    let header = [("Exograph-Session", session.as_str())];
    let drafted = post_json(
        &server,
        "/api/review/draft",
        &token,
        &draft_body(&item),
        &header,
    );
    assert_eq!(drafted.status, 200, "{}", drafted.body);
    let checksum = drafted.json()["expected_checksum"].clone();

    let barrier = Barrier::new(2);
    let answers: Vec<_> = std::thread::scope(|scope| {
        let sent: Vec<_> = ["first", "second"]
            .into_iter()
            .map(|marker| {
                let (server, token, header, item, checksum, barrier) =
                    (&server, &token, &header, &item, &checksum, &barrier);
                scope.spawn(move || {
                    let body = json!({
                        "vault": item["vault"],
                        "note": item["note"],
                        "line_id": item["line_id"],
                        "expected_checksum": checksum,
                        "unsourced": marker,
                    });
                    barrier.wait();
                    post_json(server, "/api/review/accept", token, &body, header)
                })
            })
            .collect();
        sent.into_iter().map(|h| h.join().unwrap()).collect()
    });
    let mut statuses: Vec<u16> = answers.iter().map(|a| a.status).collect();
    statuses.sort_unstable();
    let bodies: Vec<&str> = answers.iter().map(|a| a.body.as_str()).collect();
    assert_ne!(
        statuses,
        [200, 404],
        "the second write arrived after the first had ended, outside the window this \
         test relies on: {bodies:?}"
    );
    assert_eq!(statuses, [200, 403], "{bodies:?}");
    let refused = answers.iter().find(|a| a.status == 403).unwrap().json();
    assert_eq!(refused["error"]["code"], "refused", "{refused}");
    assert!(
        refused["error"]["message"]
            .as_str()
            .unwrap()
            .contains("already running in this write session"),
        "{refused}"
    );

    // One line was written, the answered write's, and the session ended with it.
    let after = note_text(&o, "org", "handbook.md");
    assert_eq!(
        after.matches("[endorsed]").count(),
        before.matches("[endorsed]").count() + 1,
        "{after}"
    );
    let written = answers.iter().find(|a| a.status == 200).unwrap().json();
    let line = written["text"][0].as_str().unwrap();
    assert!(after.contains(line), "{after}");
    let ended = post_json(
        &server,
        "/api/review/draft",
        &token,
        &draft_body(&item),
        &header,
    );
    assert_eq!(ended.status, 404, "{}", ended.body);
}
