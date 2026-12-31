//! The dispatcher over the fixture host: which requests reach a handler, as whom and
//! in which session. What the handlers answer is tested where they are.

use exo_json::Value;

use super::fixture::{Fixture, Seen, TAB};

/// Every route of `docs/contract/api-v1.json` (except `DELETE /api/session/{id}`)
/// plus opt-in case and review routes: a method it takes, one it does not, and a body.
const ROUTES: [(&str, &str, &str, &str); 23] = [
    ("GET", "/api/session", "POST", ""),
    ("HEAD", "/api/session", "DELETE", ""),
    ("POST", "/api/session/new", "GET", "{}"),
    ("GET", "/api/graph", "POST", ""),
    ("GET", "/api/review", "HEAD", ""),
    ("GET", "/api/cases", "POST", ""),
    ("GET", "/api/cases/reviews", "POST", ""),
    ("POST", "/api/cases/review", "GET", "{}"),
    ("GET", "/api/activity", "PUT", ""),
    ("GET", "/api/trace", "POST", ""),
    ("GET", "/api/events", "POST", ""),
    ("POST", "/api/review/draft", "GET", LINE),
    ("POST", "/api/review/accept", "GET", TRIAGE),
    ("POST", "/api/review/correct", "GET", TRIAGE),
    ("POST", "/api/review/dismiss", "GET", TRIAGE),
    ("POST", "/api/status", "GET", "{}"),
    ("POST", "/api/search", "GET", r#"{"query":"x"}"#),
    ("POST", "/api/read", "GET", r#"{"note":"x.md"}"#),
    (
        "POST",
        "/api/symbol",
        "GET",
        r#"{"op":"definitions","name":"x"}"#,
    ),
    ("POST", "/api/map", "GET", "{}"),
    ("POST", "/api/history", "GET", r#"{"op":"log"}"#),
    ("POST", "/api/links", "GET", r#"{"note":"x.md"}"#),
    ("POST", "/api/note_append", "GET", NOTE),
];

const LINE: &str = r#"{"vault":"org","note":"x.md","line_id":"0123456789ab"}"#;
const TRIAGE: &str =
    r#"{"vault":"org","note":"x.md","line_id":"0123456789ab","expected_checksum":"c","text":"y"}"#;
const NOTE: &str = r#"{"note":"t.md","title":"T","observations":[{"category":"fact","text":"x","provenance":"stated"}]}"#;

/// The routes the dispatcher answers itself; every other one asks the tools.
const OWN: [&str; 4] = [
    "/api/session",
    "/api/session/new",
    "/api/trace",
    "/api/events",
];

/// The arguments that `docs/contract/tools-v2.json` gives a tool when they are left
/// out, but for those that the body in [`ROUTES`] holds.
fn defaults(tool: &str) -> &'static str {
    match tool {
        "status" | "note_append" => r#"{"verbosity":"concise"}"#,
        "search" => {
            r#"{"case_sensitive":false,"limit":20,"mode":"words","scope":["code","notes"],"verbosity":"concise"}"#
        }
        "read" => r#"{"max_lines":400,"verbosity":"concise"}"#,
        "symbol" => r#"{"depth":1,"limit":20,"verbosity":"concise"}"#,
        "map" => r#"{"budget_tokens":2000,"node":"","verbosity":"concise"}"#,
        "history" => r#"{"limit":20,"mode":"literal","verbosity":"concise"}"#,
        "links" => r#"{"depth":1,"direction":"both","limit":20,"verbosity":"concise"}"#,
        _ => "{}",
    }
}

/// The tool got the arguments of `parts`, unchanged and in any order, and no other.
fn has_exactly(path: &str, answer: &Value, parts: &[&str]) {
    let args = answer.get("args").and_then(Value::as_object).unwrap();
    let mut wanted = 0;
    for part in parts {
        let part = exo_json::parse(part).unwrap();
        for (key, value) in part.as_object().unwrap().iter() {
            assert_eq!(args.get(key), Some(value), "{path}: {key}");
            wanted += 1;
        }
    }
    assert_eq!(args.iter().count(), wanted, "{path}: {answer}");
}

#[test]
fn every_route_answers_its_method_alone() {
    let f = Fixture::local();
    for (method, path, other, body) in ROUTES {
        let refused = f.send(other, path, TAB, &[], "");
        assert_eq!(refused.status, 405, "{other} {path}");
        let allow = refused.header("allow").unwrap();
        assert!(allow.contains(method), "{other} {path}: {allow}");

        let before = f.seen().len();
        let json = [("content-type", "application/json")];
        let answered = f.send(method, path, TAB, &json, body);
        assert_eq!(answered.status, 200, "{method} {path}: {}", answered.body);
        let calls = f.seen();
        if OWN.contains(&path) {
            assert_eq!(calls.len(), before, "{path}");
        } else {
            assert_eq!(calls.len(), before + 1, "{path}");
            let tool = path.strip_prefix("/api/").unwrap();
            assert_eq!(calls[before].name, tool);
            let given = if body.is_empty() { "{}" } else { body };
            has_exactly(path, &answered.json(), &[given, defaults(tool)]);
            assert_eq!(
                answered.json().get("ran").and_then(Value::as_str),
                Some(tool)
            );
        }
    }

    // The query of an aggregate reaches it as its arguments.
    for (path, args) in [
        (
            "/api/graph?vault=org&folder=a+b",
            r#"{"vault":"org","folder":"a b"}"#,
        ),
        ("/api/cases/reviews?event=e1", r#"{"event":"e1"}"#),
        ("/api/review?kind=inference", r#"{"kind":"inference"}"#),
        (
            "/api/cases?event=e1&limit=1",
            r#"{"event":"e1","limit":"1"}"#,
        ),
        (
            "/api/activity?agent=juno&limit=5",
            r#"{"agent":"juno","limit":"5"}"#,
        ),
    ] {
        let answer = f.send("GET", path, TAB, &[], "").json();
        assert_eq!(
            answer.get("args"),
            Some(&exo_json::parse(args).unwrap()),
            "{path}"
        );
    }

    // A trace holds the person's own calls when asked for them.
    crate::events::flush();
    let trace = f.send("GET", "/api/trace?own=1", TAB, &[], "").json();
    let mut tools = Vec::new();
    for event in trace.get("events").and_then(Value::as_array).unwrap() {
        tools.push(event.get("tool").and_then(Value::as_str).unwrap());
    }
    assert!(
        tools.contains(&"search") && tools.contains(&"note_append"),
        "{tools:?}"
    );
    let events = f.send("GET", "/api/events", TAB, &[], "");
    assert!(events.stream);
    assert!(
        events
            .header("content-type")
            .unwrap()
            .starts_with("text/event-stream")
    );

    let id = open(&f, TAB);
    let path = format!("/api/session/{id}");
    let refused = f.send("GET", &path, TAB, &[], "");
    assert_eq!(
        (refused.status, refused.header("allow")),
        (405, Some("DELETE"))
    );
    assert_eq!(f.send("DELETE", &path, TAB, &[], "").status, 200);
    assert_eq!(f.send("DELETE", &path, TAB, &[], "").status, 404);

    let missing = f.send("GET", "/api/nothing", TAB, &[], "");
    assert_eq!(
        (missing.status, missing.code().as_str()),
        (404, "not_found")
    );
}

/// Opens a write session: its id.
fn open(f: &Fixture, token: &str) -> String {
    let opened = f.post("/api/session/new", token, &[], "{}");
    assert_eq!(opened.status, 200, "{}", opened.body);
    let body = opened.json();
    body.get("session")
        .and_then(Value::as_str)
        .unwrap()
        .to_string()
}

#[test]
fn nothing_under_api_is_answered_without_the_token_and_the_own_origin() {
    let local = Fixture::local();
    let hosted = Fixture::hosted();
    let issued = hosted.token("person:alice");
    // A credential of the local root itself is no token of its tab.
    let unused = local.token("person:alice");
    // Each server knows its own token and not the other's.
    for (f, good, bad) in [
        (&local, TAB, unused.as_str()),
        (&hosted, issued.as_str(), TAB),
    ] {
        let id = open(f, good);
        let close = format!("/api/session/{id}");
        let mut routes = vec![("DELETE", close.as_str())];
        for (method, path, _, _) in ROUTES {
            routes.push((method, path));
        }
        for (method, path) in routes {
            for token in ["", bad] {
                let refused = f.send(method, path, token, &[], "");
                assert_eq!(refused.status, 401, "{method} {path}");
            }
            let foreign = f.send(method, path, good, &[("origin", "http://evil.example")], "");
            assert_eq!(foreign.status, 403, "{method} {path}");
        }
        assert!(f.seen().is_empty());
        // No refused request closed the session.
        assert_eq!(f.send("DELETE", &close, good, &[], "").status, 200);
        let own = f.send(
            "GET",
            "/api/session",
            good,
            &[("origin", "http://127.0.0.1")],
            "",
        );
        assert_eq!(own.status, 200);
        let same = [("origin", "http://127.0.0.1")];
        for path in ["/api/status", "/api/session/new"] {
            assert_eq!(f.post(path, good, &same, "{}").status, 200, "{path}");
        }
        assert_eq!(f.post("/api/note_append", good, &same, NOTE).status, 200);
    }
}

#[test]
fn each_credential_calls_as_itself_in_a_session_of_its_own() {
    let f = Fixture::hosted();
    let alice = f.token("person:alice");
    // A second credential of the same person is another caller's all the same.
    let again = f.token("person:alice");
    let bob = f.token("person:bob");
    let juno = f.token("agent:juno");
    for token in [&alice, &again, &bob, &juno, &alice] {
        let answer = f.post("/api/status", token, &[], "{}");
        assert_eq!(answer.status, 200, "{}", answer.body);
    }
    let seen = f.seen();
    let callers: Vec<&str> = seen.iter().map(|one| one.caller.as_str()).collect();
    assert_eq!(
        callers,
        [
            "person:alice",
            "person:alice",
            "person:bob",
            "agent:juno",
            "person:alice"
        ]
    );
    assert_eq!(seen[0].session, seen[4].session);
    for one in 0..4 {
        for other in 0..one {
            assert!(
                seen[one].session != seen[other].session,
                "{other} and {one}"
            );
        }
    }
}

#[test]
fn a_write_session_is_its_owners_and_ends_with_its_write() {
    let f = Fixture::hosted();
    let alice = f.token("person:alice");
    let again = f.token("person:alice");
    let bob = f.token("person:bob");
    let id = open(&f, &alice);
    let named = [("exograph-session", id.as_str())];
    let path = format!("/api/session/{id}");
    assert_eq!(f.post("/api/status", &alice, &[], "{}").status, 200);
    assert_eq!(f.post("/api/status", &alice, &named, "{}").status, 200);
    for other in [&again, &bob] {
        assert_eq!(f.post("/api/status", other, &named, "{}").status, 404);
        assert_eq!(f.post("/api/note_append", other, &named, NOTE).status, 404);
        assert_eq!(f.send("DELETE", &path, other, &[], "").status, 404);
    }
    let seen = f.seen();
    assert_eq!(seen.len(), 2);
    assert!(seen[0].session != seen[1].session);

    let inferred = f.post(
        "/api/note_append",
        &alice,
        &named,
        &NOTE.replace("stated", "inferred"),
    );
    assert_eq!(inferred.status, 400, "{}", inferred.body);
    assert_eq!(f.seen().len(), 2, "a refused write reaches no tool");
    let written = f.post("/api/note_append", &alice, &named, NOTE);
    assert_eq!(written.status, 200, "{}", written.body);
    let after = f.seen();
    assert_eq!(after.len(), 3);
    let write = Seen {
        name: "note_append".to_string(),
        session: seen[1].session,
        caller: "person:alice".to_string(),
    };
    assert_eq!(after[2], write);
    assert_eq!(f.post("/api/status", &alice, &named, "{}").status, 404);
}

#[test]
fn a_named_session_is_the_one_asked_for() {
    let f = Fixture::hosted();
    let alice = f.token("person:alice");
    let first = open(&f, &alice);
    let second = open(&f, &alice);
    let to_first = [("exograph-session", first.as_str())];
    let to_second = [("exograph-session", second.as_str())];
    for named in [&to_first, &to_second] {
        assert_eq!(f.post("/api/status", &alice, named, "{}").status, 200);
    }
    assert_eq!(
        f.post("/api/note_append", &alice, &to_second, NOTE).status,
        200
    );
    assert_eq!(f.post("/api/status", &alice, &to_second, "{}").status, 404);
    assert_eq!(f.post("/api/status", &alice, &to_first, "{}").status, 200);
    let used: Vec<u32> = f.seen().iter().map(|one| one.session).collect();
    assert!(used[0] != used[1]);
    assert_eq!(used, [used[0], used[1], used[1], used[0]]);
}

#[test]
fn a_draft_keeps_its_write_session_and_a_triage_ends_it() {
    let f = Fixture::hosted();
    let alice = f.token("person:alice");
    // Another write session of the credential, opened first and in use throughout.
    let other = open(&f, &alice);
    let to_other = [("exograph-session", other.as_str())];
    for action in ["accept", "correct", "dismiss"] {
        let id = open(&f, &alice);
        let named = [("exograph-session", id.as_str())];
        for headers in [&[][..], &to_other[..], &named[..]] {
            assert_eq!(f.post("/api/status", &alice, headers, "{}").status, 200);
        }
        for _ in 0..2 {
            let draft = f.post("/api/review/draft", &alice, &named, LINE);
            assert_eq!(draft.status, 200, "{}", draft.body);
        }
        let path = format!("/api/review/{action}");
        assert_eq!(
            f.post(&path, &alice, &named, TRIAGE).status,
            200,
            "{action}"
        );
        assert_eq!(
            f.post("/api/status", &alice, &named, "{}").status,
            404,
            "{action}"
        );
        assert_eq!(f.post("/api/status", &alice, &to_other, "{}").status, 200);
        let seen = f.seen();
        let [browsing, older, own, first, second, triage, still] = &seen[seen.len() - 7..] else {
            panic!("{seen:?}")
        };
        assert_eq!(
            [first.name.as_str(), second.name.as_str()],
            ["review/draft"; 2]
        );
        assert_eq!(triage.name, format!("review/{action}"));
        let used = [first.session, second.session, triage.session];
        assert_eq!(used, [own.session; 3], "{action}");
        assert!(own.session != older.session && own.session != browsing.session);
        assert_eq!(still.session, older.session);
    }
}

#[test]
fn only_a_person_writes_and_never_names_a_model() {
    let f = Fixture::hosted();
    let named = NOTE.replace(r#""title""#, r#""model":"m","title""#);
    let written = f.post("/api/note_append", &f.token("person:alice"), &[], &named);
    assert_eq!(written.status, 200, "{}", written.body);
    let body = written.json();
    assert!(body.pointer("/args/note").is_some() && body.pointer("/args/model").is_none());

    let calls = f.seen().len();
    let refused = f.post("/api/note_append", &f.token("agent:juno"), &[], NOTE);
    assert_eq!((refused.status, refused.code().as_str()), (403, "refused"));
    assert_eq!(f.seen().len(), calls);
}

#[test]
fn mcp_and_credential_routes_are_the_hosted_servers_alone() {
    let local = Fixture::local();
    let hosted = Fixture::hosted();
    let token = hosted.token("person:alice");
    for path in ["/mcp", "/credential/exchange"] {
        assert_eq!(local.post(path, TAB, &[], "{}").status, 404, "{path}");
        assert_eq!(hosted.post(path, "", &[], "{}").status, 401, "{path}");
        // The same-origin exception is the UI's: these refuse every Origin.
        let own = [("origin", "http://127.0.0.1")];
        assert_eq!(hosted.post(path, &token, &own, "{}").status, 403, "{path}");
    }
}

/// The message of an error body.
fn message(answer: &super::fixture::Answer) -> String {
    let body = answer.json();
    body.pointer("/error/message")
        .and_then(Value::as_str)
        .unwrap()
        .to_string()
}

#[test]
fn a_config_that_cannot_be_read_is_explained_to_the_local_person_alone() {
    const HEAD: &str = "schema = 2\norganisation = \"fixture\"\n\n[people.alice]\n";
    const REFUSAL: &str = "internal: the server's config cannot be read";
    let local = Fixture::local();
    let hosted = Fixture::hosted();
    let issued = hosted.token("person:alice");
    let cases = [
        // What the web UI used to tell people to add.
        (
            format!("{HEAD}\n[[repo]]\n"),
            "exograph.toml: TOML parse error at line 6, column 1: missing field `url`",
        ),
        // The line itself is not repeated: it can hold a password.
        (
            format!("{HEAD}\n[[repo]]\nurl = \"https://me:s3cret@example.test/a\n"),
            "exograph.toml: TOML parse error at line 7, column 40: ",
        ),
        // An error past the parser names the table.
        (
            format!("{HEAD}\n[[repo]]\nurl = \"\"\n"),
            "[[repo]] table 1 of the file: cannot derive a repository id from its url",
        ),
    ];
    for (config, why) in &cases {
        local.write_config(Some(config));
        hosted.write_config(Some(config));
        for (method, path, _, body) in ROUTES {
            let json = [("content-type", "application/json")];
            let told = local.send(method, path, TAB, &json, body);
            assert_eq!((told.status, told.code().as_str()), (503, "internal"));
            let said = message(&told);
            assert!(
                said.starts_with(&format!("{REFUSAL}: {why}")),
                "{path}: {said}"
            );
            assert!(!said.contains("s3cret") && !said.contains('\n'), "{said}");
            // Whoever holds a credential of a hosted server may not be who runs it.
            let kept = hosted.send(method, path, &issued, &json, body);
            assert_eq!((kept.status, message(&kept).as_str()), (503, REFUSAL));
        }
        // Nobody else is told that there is anything to read.
        assert_eq!(local.send("GET", "/api/session", "", &[], "").status, 401);
    }
    assert!(local.seen().is_empty() && hosted.seen().is_empty());

    // A file that is not there is named without its place on this machine.
    local.remove_config();
    let gone = message(&local.send("GET", "/api/session", TAB, &[], ""));
    assert!(gone.contains("<root>/exograph.toml"), "{gone}");
    assert!(!gone.contains(local.root().to_str().unwrap()), "{gone}");

    // Once the file is good the same server answers.
    local.write_config(None);
    assert_eq!(local.send("GET", "/api/session", TAB, &[], "").status, 200);
}

#[test]
fn only_a_signed_in_session_identifies_its_root() {
    let local = Fixture::local();
    let hosted = Fixture::hosted();
    let issued = hosted.token("person:alice");
    let mut ids = Vec::new();
    for (f, token) in [(&local, TAB), (&hosted, issued.as_str())] {
        let header = "exograph-root-id";
        let session = |token| f.send("GET", "/api/session", token, &[(header, "request")], "");
        assert_eq!(
            f.send("GET", "/api/session", token, &[], "").header(header),
            None
        );
        assert_eq!(session("").header(header), None);
        let first = session(token);
        let id = first.header(header).unwrap();
        assert_eq!(id.len(), 32);
        assert!(exo_hash::is_lower_hex(id));
        assert_eq!(session(token).header(header), Some(id));
        assert_eq!(session("").header(header), None);
        ids.push(id.to_string());

        // An invalid marker must not be served or silently replaced.
        let marker = f.root().join(".exograph-root-id");
        std::fs::write(&marker, "unrelated contents").unwrap();
        assert_eq!(session(token).header(header), None);
        assert_eq!(
            std::fs::read_to_string(marker).unwrap(),
            "unrelated contents"
        );
    }
    assert_ne!(ids[0], ids[1]);
}
