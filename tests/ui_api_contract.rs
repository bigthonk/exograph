//! The web UI's API contract, `docs/contract/api-v1.json`, against the server.
//!
//! - The file's tool routes are the eight tools, beside `session`, the write-session
//!   routes and the read routes;
//!   each tool route's request is that tool's input schema in `tools-v2.json`, every
//!   `$ref` resolves, and the HTTP status of each error code is the one the server gives.
//! - Real answers of every tool, at both verbosities, over a root with a repository of
//!   two commits and notes with anchors, sources, a superseding line and relations, are
//!   each a value of the response type the file names, checked strictly: a field the
//!   contract does not name fails. Failed calls are checked against `ErrorBody`, and the
//!   answer of `GET /api/session` against `Session`.
//! - The checks must go through the response types the UI is built on, so a change to
//!   `src/mcp/types.rs` that the contract does not follow fails here.
//!
//! The API answers what the tool answers (`tests/ui_api.rs` checks that over HTTP), so
//! the answers are taken from `exograph::mcp::call_tool`.

mod ui_api_schema;

mod ui_binary;

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

use exograph::git::testkit::TestRepo;
use exograph::mcp::api::status_of;
use exograph::mcp::{Ctx, TOOL_NAMES, call_tool};
use exograph::store::testkit::{self, TestRoot};
use exograph::store::{SyncOptions, sync_all};
use exograph::util::line_id;
use serde_json::{Value, json};
use ui_api_schema::{Contract, refs};

const REPO: &str = "example.test/acme/payments";
/// A second repository, which depends on the first through its manifest.
const WEB: &str = "example.test/acme/web";

struct Fixture {
    _tmp: tempfile::TempDir,
    t: TestRoot,
    first: String,
    second: String,
}

/// A repository of two commits, the second with an attribution trailer, and notes that
/// anchor into it, cite a source, supersede a line and relate to another note.
fn fixture() -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write(
        "Cargo.toml",
        "[package]\nname = \"payments\"\nversion = \"0.1.0\"\nedition = \"2024\"\n",
    );
    repo.write("README.md", "# Payments\n\nCharges and prices.\n");
    repo.write(
        "src/price.rs",
        "/// The price of one unit.\npub fn price() -> u32 {\n    1\n}\n",
    );
    repo.write(
        "src/lib.rs",
        "mod price;\n\n/// The total of n units.\npub fn total(n: u32) -> u32 {\n    n * price::price()\n}\n",
    );
    let first = repo
        .commit_as(
            "Add the price and the total",
            "Ana Example",
            "ana@example.test",
        )
        .to_hex();
    repo.write(
        "src/price.rs",
        "/// The price of one unit.\npub fn price() -> u32 {\n    2\n}\n",
    );
    let second = repo
        .commit_as(
            "Double the price\n\nThe unit price is two now.\n\nCo-authored-by: Claude <noreply@anthropic.com>",
            "Ana Example",
            "ana@example.test",
        )
        .to_hex();
    let mut web = TestRepo::init(tmp.path().join("upstream-web"));
    web.write(
        "Cargo.toml",
        "[package]\nname = \"web\"\nversion = \"0.1.0\"\nedition = \"2024\"\n\n[dependencies]\npayments = \"0.1\"\n",
    );
    web.write(
        "src/main.rs",
        "fn main() {\n    println!(\"{}\", payments::total(2));\n}\n",
    );
    web.commit("Add the page");
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo), (WEB, &web)]);
    let fact = format!(
        "[fact] Prices come from code://{REPO}/src/price.rs#price@{first} #inferred (by:test-agent 2026-12-01) (2026-12-01)"
    );
    let pricing = format!(
        "---\ntitle: Pricing\n---\n# Pricing\n\nHow a price is made. See [[Ledger]].\n\n## Observations\n\n\
         - {fact}\n\
         - [rule] Totals multiply the unit price #stated (by:alex 2026-12-01) src:[[Pricing sync]] @m2 (2026-12-01)\n\
         - [supersedes] The unit price doubled [[Pricing#^{}]] code://{REPO}/src/price.rs#L2-L4@{second} #stated (by:alex 2026-12-02) (2026-12-02)\n\
         - [idea] Prices may move to config #hunch (by:test-agent 2026-12-03) (unsourced - owner fiat, chat 2026-12-03) (2026-12-03)\n\n\
         ## Relations\n\n- depends_on [[Ledger]]\n",
        line_id(&format!("- {fact}"))
    );
    t.write_note("pricing.md", &pricing);
    t.write_note(
        "ledger.md",
        "---\ntitle: Ledger\n---\n# Ledger\n\n## Observations\n\n\
         - [fact] The ledger records every total #stated (by:alex 2026-12-01) (unsourced - owner fiat, walkthrough) (2026-12-01)\n",
    );
    t.write_note(
        "sources/pricing-sync.md",
        "---\ntitle: Pricing sync\n---\n# Pricing sync\n\nm1: hello\nm2: totals multiply the unit price\n",
    );
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
    drop(lease);
    Fixture {
        _tmp: tmp,
        t,
        first,
        second,
    }
}

fn person(t: &TestRoot) -> Ctx {
    testkit::open(t.root.clone(), Some(testkit::PRINCIPAL.to_string()), false).unwrap()
}

#[test]
fn the_routes_are_the_eight_tools_the_session_and_the_trace() {
    let contract = Contract::load();
    let tools_v2: Value = serde_json::from_str(exograph::mcp::TOOLS_V2_JSON).unwrap();
    let routes = contract.doc["routes"].as_object().unwrap();
    // The tool routes are exactly the tools; every other route (the session and the
    // read routes of the views, design spec section 16) is served under /api/ and
    // answers a type of the file.
    let (mut names, others): (Vec<&str>, Vec<&str>) = routes
        .keys()
        .map(String::as_str)
        .partition(|n| routes[*n].get("tool").is_some());
    names.sort_unstable();
    let mut tools = TOOL_NAMES.to_vec();
    tools.sort_unstable();
    assert_eq!(names, tools, "one route per tool");
    assert!(others.contains(&"session"), "{others:?}");
    for name in others {
        let route = &routes[name];
        assert!(TOOL_NAMES.iter().all(|t| *t != name), "{name}");
        assert!(
            route["path"]
                .as_str()
                .is_some_and(|p| p.starts_with("/api/") && p.len() > "/api/".len()),
            "{name}"
        );
        // A body other than a tool's arguments is a type of this file, sent with POST.
        if let Some(request) = route.get("request") {
            assert_eq!(route["method"], "POST", "{name}: only a POST takes a body");
            let reference = request["$ref"].as_str().unwrap();
            contract.def(reference.strip_prefix("#/$defs/").unwrap());
        } else if route["method"] == "POST" {
            panic!("{name}: a POST route names its request");
        }
        contract.def(&contract.response_of(name));
        if let Some(query) = route.get("query") {
            let reference = query["$ref"].as_str().unwrap();
            contract.def(reference.strip_prefix("#/$defs/").unwrap());
        }
    }
    for tool in TOOL_NAMES {
        let route = &routes[tool];
        assert_eq!(route["method"], "POST", "{tool}");
        assert_eq!(route["path"], format!("/api/{tool}"), "{tool}");
        assert_eq!(route["tool"], tool);
        let request = route["request"]["$ref"].as_str().unwrap();
        assert_eq!(request, format!("tools-v2.json#/tools/{tool}/inputSchema"));
        assert!(
            tools_v2["tools"][tool]["inputSchema"].is_object(),
            "{request} names no schema"
        );
        contract.def(&contract.response_of(tool));
    }
    assert_eq!(routes["session"]["method"], "GET");
    assert_eq!(routes["session"]["path"], "/api/session");
    assert_eq!(contract.response_of("session"), "Session");
    assert_eq!(routes["trace"]["method"], "GET");
    assert_eq!(routes["trace"]["path"], "/api/trace");
    assert_eq!(contract.response_of("trace"), "TracePage");
    assert_eq!(contract.doc["streams"]["events"]["path"], "/api/events");
    // The write sessions of a composer (design spec 8.4).
    assert_eq!(routes["session_new"]["method"], "POST");
    assert_eq!(routes["session_new"]["path"], "/api/session/new");
    assert_eq!(routes["session_new"]["request"]["$ref"], "#/$defs/Empty");
    assert_eq!(contract.response_of("session_new"), "WriteSession");
    assert_eq!(routes["session_close"]["method"], "DELETE");
    assert_eq!(routes["session_close"]["path"], "/api/session/{id}");
    assert_eq!(contract.response_of("session_close"), "Empty");
    assert_eq!(contract.doc["version"], 1);
    assert_eq!(exograph::mcp::api::API_VERSION, 1);
    assert_eq!(contract.def("Session")["properties"]["api"]["const"], 1);
}

#[test]
fn every_reference_resolves_and_every_error_code_has_its_status() {
    let contract = Contract::load();
    let mut all = Vec::new();
    refs(&contract.doc, &mut all);
    assert!(all.len() > 50, "{} references", all.len());
    for reference in &all {
        if let Some(name) = reference.strip_prefix("#/$defs/") {
            contract.def(name);
        } else {
            assert!(
                reference.starts_with("tools-v2.json#/tools/"),
                "{reference} is neither local nor a tool's input schema"
            );
        }
    }
    let codes = contract.def("ErrorCode")["enum"]
        .as_array()
        .unwrap()
        .clone();
    let statuses = contract.doc["errors"]["status"].as_object().unwrap();
    assert_eq!(codes.len(), statuses.len());
    for code in codes {
        let code = code.as_str().unwrap();
        assert_eq!(
            statuses[code].as_u64(),
            Some(u64::from(status_of(code).as_u16())),
            "the status of {code}"
        );
    }
}

/// Every call of the check, at both verbosities: the tool and its arguments.
fn calls(f: &Fixture) -> Vec<(&'static str, Value)> {
    let base = vec![
        ("search", json!({"query": "price"})),
        ("search", json!({"query": "Prices", "scope": ["notes"]})),
        (
            "search",
            json!({"query": "price", "scope": ["commits", "diffs"]}),
        ),
        ("search", json!({"query": "price", "group_by": "repo"})),
        (
            "search",
            json!({"query": "unit price", "mode": "words", "scope": ["notes"], "as_of": "2026-12-01"}),
        ),
        ("read", json!({"repo": REPO, "path": "src/price.rs"})),
        (
            "read",
            json!({"repo": REPO, "path": "src/lib.rs", "lines": [3, 5]}),
        ),
        ("read", json!({"note": "pricing.md"})),
        ("read", json!({"repo": REPO, "commit": f.second})),
        (
            "read",
            json!({"anchor": format!("code://{REPO}/src/price.rs#price@{}", f.first)}),
        ),
        ("symbol", json!({"op": "definitions", "name": "price"})),
        ("symbol", json!({"op": "callers", "name": "price"})),
        ("symbol", json!({"op": "callees", "name": "total"})),
        (
            "symbol",
            json!({"op": "outline", "repo": [REPO], "path": "src/lib.rs"}),
        ),
        ("map", json!({})),
        ("map", json!({"node": REPO})),
        ("history", json!({"op": "log", "repo": [REPO]})),
        (
            "history",
            json!({"op": "blame", "repo": [REPO], "path": "src/price.rs"}),
        ),
        (
            "history",
            json!({"op": "pickaxe", "repo": [REPO], "query": "price"}),
        ),
        (
            "history",
            json!({"op": "activity", "repo": [REPO], "group_by": "author"}),
        ),
        (
            "history",
            json!({"op": "log", "repo": [REPO], "author": {"kind": "ai"}}),
        ),
        ("links", json!({"note": "pricing.md"})),
        (
            "links",
            json!({"note": "pricing.md", "direction": "both", "group_by": "kind"}),
        ),
        (
            "links",
            json!({"repo": REPO, "path": "src/price.rs", "direction": "in"}),
        ),
        ("links", json!({"repo": WEB, "direction": "both"})),
        ("status", json!({})),
        ("status", json!({"repo": [REPO]})),
    ];
    let mut out = Vec::new();
    for (tool, args) in base {
        for verbosity in ["concise", "detailed"] {
            let mut args = args.clone();
            args["verbosity"] = json!(verbosity);
            out.push((tool, args));
        }
    }
    out
}

#[test]
fn every_answer_of_every_tool_is_a_value_of_its_contract_type() {
    let f = fixture();
    let mut contract = Contract::load();
    let mut ctx = person(&f.t);
    for (tool, args) in calls(&f) {
        let answer = call_tool(&mut ctx, tool, &args)
            .unwrap_or_else(|e| panic!("{tool} {args}: {}", e.to_json()));
        let response = contract.response_of(tool);
        contract.assert_valid(&response, &answer, &format!("{tool} {args}"));
    }
    // A write, at both verbosities, after the reads: `served` is their read-set.
    for (i, verbosity) in ["concise", "detailed"].iter().enumerate() {
        let args = json!({
            "note": format!("inbox-{i}.md"),
            "title": format!("Inbox {i}"),
            "observations": [{
                "category": "fact",
                "text": format!("The ledger holds totals, checked {verbosity}"),
                "provenance": "stated",
                "sources": [{"title": "Pricing sync", "at": "m2"}],
            }],
            "relations": [{"type": "relates_to", "target": "Ledger"}],
            "verbosity": verbosity,
        });
        let answer = call_tool(&mut ctx, "note_append", &args)
            .unwrap_or_else(|e| panic!("note_append {args}: {}", e.to_json()));
        contract.assert_valid("AppendResult", &answer, &format!("note_append {args}"));
    }
    // The types an answer of this root must have gone through: a gap means the root
    // no longer exercises part of the contract, or the contract stopped naming it.
    // Not listed: the shapes only a cut answer, a scan past its limit or a repository
    // without an index has (Unindexed, PartialScan), and RepoRef, a link end of a
    // repository as a whole.
    for name in [
        "Author",
        "By",
        "Commit",
        "CodeLoc",
        "CommitLoc",
        "Contrib",
        "Drift",
        "FileChange",
        "Group",
        "Hit",
        "Label",
        "Link",
        "MapChild",
        "NoteLoc",
        "ObsLine",
        "Person",
        "Pointer",
        "ReadSet",
        "RepoStatus",
        "Resolved",
        "SourceRef",
        "Superseded",
        "SymbolEdge",
        "SymbolInfo",
        "SymbolTouch",
        "Validity",
        "ActivityGroup",
        "BlameSpan",
    ] {
        assert!(
            contract.visited.contains(name),
            "no answer went through $defs/{name}; visited: {:?}",
            contract.visited
        );
    }
}

#[test]
fn a_failed_call_answers_the_error_body() {
    let f = fixture();
    let mut contract = Contract::load();
    let mut ctx = person(&f.t);
    for (tool, args, code) in [
        ("read", json!({"note": "nowhere.md"}), "not_found"),
        (
            "search",
            json!({"query": "x", "limit": 0}),
            "invalid_argument",
        ),
        (
            "search",
            json!({"query": "x", "verbosity": "loud"}),
            "invalid_argument",
        ),
        (
            "read",
            json!({"repo": "example.test/none/here", "path": "x"}),
            "not_found",
        ),
        (
            "note_append",
            json!({"note": "sources/x.md", "observations": [{"category": "fact", "text": "t",
                    "provenance": "stated", "unsourced": "here"}]}),
            "refused",
        ),
    ] {
        let error = call_tool(&mut ctx, tool, &args).expect_err(&format!("{tool} {args}"));
        assert_eq!(error.code(), code, "{tool} {args}: {error}");
        contract.assert_valid("ErrorBody", &error.to_json(), &format!("{tool} {args}"));
    }
    // The errors that carry fields of their own: each field is checked by the contract.
    let line = |category: &str| {
        json!([{"category": category, "text": "a line", "provenance": "stated",
                "unsourced": "the contract test"}])
    };
    f.t.write_note("twin-a.md", "---\ntitle: Twin\n---\n# Twin\n");
    f.t.write_note("twin-b.md", "---\ntitle: Twin\n---\n# Twin\n");
    let lease = f.t.lease();
    assert!(
        sync_all(&f.t.root, &lease, &SyncOptions::default())
            .unwrap()
            .ok()
    );
    drop(lease);
    let mut ctx = person(&f.t);
    for (tool, args, code, field) in [
        (
            "note_append",
            json!({"note": "fresh.md", "title": "Fresh", "observations": line("x")}),
            "invalid_line",
            "reason",
        ),
        (
            "note_append",
            json!({"note": "pricing.md", "expected_checksum": format!("sha256:{}", "0".repeat(64)),
                    "observations": line("fact")}),
            "stale_checksum",
            "checksum",
        ),
        ("read", json!({"note": "Twin"}), "ambiguous", "candidates"),
    ] {
        let error = call_tool(&mut ctx, tool, &args).expect_err(&format!("{tool} {args}"));
        assert_eq!(error.code(), code, "{tool} {args}: {error}");
        let body = error.to_json();
        assert!(
            body["error"].get(field).is_some(),
            "{code} has no {field}: {body}"
        );
        contract.assert_valid("ErrorBody", &body, &format!("{tool} {args}"));
    }
}

/// `exograph ui` on a root, and the link it prints.
struct UiServer {
    child: Child,
    addr: String,
    token: String,
}

impl UiServer {
    fn start(
        binary: impl AsRef<std::ffi::OsStr>,
        root: &std::path::Path,
        person: &str,
    ) -> UiServer {
        let mut child = Command::new(binary)
            .args(["ui", "--root"])
            .arg(root)
            .args(["--as", person, "--port", "0"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph ui");
        let (tx, rx) = std::sync::mpsc::channel();
        let err = child.stderr.take().unwrap();
        std::thread::spawn(move || {
            for line in BufReader::new(err).lines() {
                let Ok(line) = line else { break };
                let _ = tx.send(line);
            }
        });
        // Held from here on, so that a panic below still stops the server.
        let mut server = UiServer {
            child,
            addr: String::new(),
            token: String::new(),
        };
        let deadline = Instant::now() + Duration::from_secs(60);
        loop {
            let line = rx
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .expect("exograph ui prints its link");
            if let Some(link) = line.split("open this link to use the UI: ").nth(1) {
                let (base, token) = link.trim().split_once("/#token=").unwrap();
                server.addr = base.trim_start_matches("http://").to_string();
                server.token = token.to_string();
                return server;
            }
        }
    }

    fn get(&self, path: &str) -> (u16, String) {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream
            .set_read_timeout(Some(Duration::from_secs(60)))
            .unwrap();
        write!(
            stream,
            "GET {path} HTTP/1.1\r\nHost: {}\r\nAuthorization: Bearer {}\r\nConnection: close\r\n\r\n",
            self.addr, self.token
        )
        .unwrap();
        let mut answer = String::new();
        stream.read_to_string(&mut answer).unwrap();
        let status = answer.split(' ').nth(1).unwrap().parse().unwrap();
        let body = answer.split_once("\r\n\r\n").unwrap().1.to_string();
        (status, body)
    }
}

impl Drop for UiServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[test]
fn the_session_answer_is_a_session() {
    let f = fixture();
    let mut contract = Contract::load();
    let server = UiServer::start(ui_binary::binary(), f.t.root.dir(), "person:alex");
    let (status, body) = server.get("/api/session");
    assert_eq!(status, 200, "{body}");
    let session: Value = serde_json::from_str(&body).unwrap();
    contract.assert_valid("Session", &session, "GET /api/session");
    assert_eq!(session["mode"], "local");
    assert_eq!(session["caller"]["actor"], "person:alex");
    assert_eq!(session["caller"]["identity_trust"], "local");
    assert_eq!(session["tools"], json!(TOOL_NAMES));
}

/// The checker is not vacuous: it refuses a field the contract does not name, a missing
/// required field, a wrong type, a value outside an enum, and `cut` other than true.
#[test]
fn the_checker_refuses_what_the_contract_does_not_say() {
    let mut contract = Contract::load();
    let oid = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";
    let good = json!({"loc": {"repo": REPO, "commit": oid}, "time": "2026-12-01T00:00:00Z",
                      "subject": "Add", "cut": true});
    assert!(contract.check("Commit", &good).is_empty());
    let bad = [
        json!({"loc": {"repo": REPO, "commit": oid}, "time": "t", "subject": "s", "extra": 1}),
        json!({"loc": {"repo": REPO, "commit": oid}, "time": "t"}),
        json!({"loc": {"repo": REPO, "commit": "XYZ"}, "time": "t", "subject": "s"}),
        json!({"loc": {"repo": REPO, "commit": oid}, "time": "t", "subject": 7}),
        json!({"loc": {"repo": REPO, "commit": oid}, "time": "t", "subject": "s", "cut": false}),
        json!({"loc": {"repo": REPO, "commit": oid}, "time": "t", "subject": "s",
               "files": [{"path": "a", "status": "X"}]}),
    ];
    for value in bad {
        assert!(!contract.check("Commit", &value).is_empty(), "{value}");
    }
    // A Loc must be exactly one of its shapes.
    assert!(
        contract
            .check("Loc", &json!({"repo": REPO, "commit": oid}))
            .is_empty()
    );
    assert!(
        !contract
            .check("Loc", &json!({"repo": REPO, "commit": oid, "note": "x"}))
            .is_empty()
    );
}

/// `GET /api/events` frames carry `$defs/Event`: real calls of every tool, a write and
/// a failure, recorded as the server records them and read back for the caller, are
/// each checked strictly against it, and for what that tool's answer gives.
#[test]
fn live_events_are_values_of_the_event_type() {
    use exograph::access::Chain;
    use exograph::mcp::events::{Call, EventHub, Item, Transport, Viewer, record};

    let f = fixture();
    let mut ctx = person(&f.t);
    let calls = [
        ("search", json!({"query": "price", "verbosity": "detailed"})),
        (
            "read",
            json!({"note": "pricing.md", "verbosity": "detailed"}),
        ),
        ("read", json!({"repo": REPO, "path": "src/price.rs"})),
        ("links", json!({"note": "pricing.md", "direction": "both"})),
        ("symbol", json!({"op": "definitions", "name": "price"})),
        ("history", json!({"op": "log", "repo": [REPO]})),
        ("map", json!({"verbosity": "detailed"})),
        ("status", json!({})),
        (
            "note_append",
            json!({"note": "cents.md", "title": "Cents", "observations": [
                {"category": "fact", "text": "Prices are in cents", "provenance": "stated",
                 "unsourced": "the owner said so"}]}),
        ),
        ("read", json!({"note": "nowhere.md"})),
    ];
    let caller = ctx.caller.clone();
    let mut answered = Vec::new();
    for (tool, args) in &calls {
        let outcome = call_tool(&mut ctx, tool, args);
        answered.push(outcome.is_ok());
        record(
            &f.t.root,
            &Call {
                tool,
                args,
                outcome: outcome.as_ref(),
                caller: caller.as_ref(),
                session: &ctx.session,
                client: Some("contract-test 1"),
                transport: Transport::Stdio,
                via_ui: false,
                elapsed: Duration::from_millis(3),
                finished: std::time::SystemTime::now(),
            },
        );
    }
    let hub = EventHub::open(&f.t.root);
    let chain = Chain::parse(&format!("person:{}", testkit::PRINCIPAL)).unwrap();
    let viewer = Viewer::new(&f.t.root.config, &chain).unwrap();
    let deadline = Instant::now() + Duration::from_secs(30);
    let events = loop {
        let page = hub.replay(&viewer, None, 100).unwrap();
        if page.items.len() == calls.len() {
            break page.items;
        }
        assert!(Instant::now() < deadline, "the events were not recorded");
        std::thread::sleep(Duration::from_millis(10));
    };
    let mut contract = Contract::load();
    let me = format!("person:{}", testkit::PRINCIPAL);
    for (n, (item, (tool, _))) in events.iter().zip(&calls).enumerate() {
        let Item::Event { event, .. } = item else {
            panic!("{item:?}");
        };
        assert_eq!(event.tool, *tool);
        let value = serde_json::to_value(event).unwrap();
        contract.assert_valid("Event", &value, tool);
        // What each tool's event says, beyond its shape: who, the outcome, the timing,
        // and the places, counts and subject that tool's answer gives.
        assert_eq!(
            event.chain.as_deref(),
            Some(std::slice::from_ref(&me)),
            "{value}"
        );
        assert_eq!((event.ok, event.ms), (answered[n], 3), "{value}");
        let kinds = |kind: &str| {
            event
                .touched
                .iter()
                .filter(|p| serde_json::to_value(p).unwrap()["kind"] == kind)
                .count()
        };
        let counts = event.counts.unwrap_or_default();
        let subject = event
            .subject
            .as_ref()
            .map(|p| serde_json::to_value(p).unwrap());
        match n {
            0 => {
                assert!(counts.hits.is_some_and(|h| h > 0), "{value}");
                assert!(kinds("note") > 0 && kinds("code") > 0, "{value}");
                let ranks: Vec<u32> = event.touched.iter().filter_map(|p| p.rank).collect();
                let expected: Vec<u32> = (1..=u32::try_from(ranks.len()).unwrap()).collect();
                assert_eq!(ranks, expected, "{value}");
            }
            1 => {
                let subject = subject.expect("a read names its note");
                assert_eq!(
                    (&subject["kind"], &subject["note"]),
                    (&json!("note"), &json!("pricing.md"))
                );
                assert!(
                    counts.lines.is_some_and(|l| l > 0) && kinds("note") > 0,
                    "{value}"
                );
            }
            2 => {
                let subject = subject.expect("a read names its file");
                assert_eq!(
                    (&subject["kind"], &subject["repo"], &subject["path"]),
                    (&json!("code"), &json!(REPO), &json!("src/price.rs"))
                );
            }
            3 => assert!(
                counts.edges.is_some_and(|e| e > 0) && !event.touched.is_empty(),
                "{value}"
            ),
            4 => {
                assert!(counts.hits.is_some_and(|h| h > 0), "{value}");
                assert!(
                    kinds("code") > 0 && kinds("code") == event.touched.len(),
                    "{value}"
                );
            }
            5 => {
                assert!(kinds("commit") > 0, "{value}");
                assert_eq!(
                    counts.hits,
                    Some(u32::try_from(kinds("commit")).unwrap()),
                    "{value}"
                );
            }
            6 => assert!(kinds("note") > 0 && kinds("code") > 0, "{value}"),
            7 => assert!(
                event.touched.is_empty() && event.counts.is_none(),
                "{value}"
            ),
            8 => {
                let write = event.write.as_ref().expect("a write is recorded");
                assert_eq!((write.note.as_str(), write.line_ids.len()), ("cents.md", 1));
                assert_eq!(counts.lines, Some(1));
                assert!(
                    !value.to_string().contains("in cents"),
                    "the text is never kept"
                );
            }
            9 => {
                let error = event.error.as_ref().expect("a failure is recorded");
                assert_eq!(error.code, "not_found");
            }
            _ => unreachable!(),
        }
    }

    // The same events as `GET /api/trace` pages them for the same person: newest
    // first, each page a `TracePage`, the next page from the last one's `older`.
    // These events were deliberately seeded through the in-process SQLite
    // recorder. Always check its reader, even in a differential run.
    let server = UiServer::start(env!("CARGO_BIN_EXE_exograph"), f.t.root.dir(), &me);
    let (status, body) = server.get("/api/trace?limit=4");
    assert_eq!(status, 200, "{body}");
    let page: Value = serde_json::from_str(&body).unwrap();
    contract.assert_valid("TracePage", &page, "GET /api/trace");
    let tools_of = |page: &Value| -> Vec<String> {
        page["events"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["tool"].as_str().unwrap().to_string())
            .collect()
    };
    let newest_first: Vec<String> = calls.iter().rev().map(|(t, _)| t.to_string()).collect();
    assert_eq!(tools_of(&page), newest_first[..4]);
    let replayed: Vec<Value> = events
        .iter()
        .rev()
        .map(|item| match item {
            Item::Event { event, .. } => serde_json::to_value(event).unwrap(),
            other => panic!("{other:?}"),
        })
        .collect();
    assert_eq!(page["events"].as_array().unwrap()[..], replayed[..4]);
    let older = page["older"].as_str().expect("older calls are kept");
    let (status, body) = server.get(&format!("/api/trace?before={older}"));
    assert_eq!(status, 200, "{body}");
    let rest: Value = serde_json::from_str(&body).unwrap();
    contract.assert_valid("TracePage", &rest, "GET /api/trace?before=");
    assert_eq!(tools_of(&rest), newest_first[4..]);
    assert!(rest.get("older").is_none(), "{rest}");
    assert_eq!(page["newest"], rest["newest"]);
    if let Some(binary) = std::env::var_os("EXOGRAPH_UI_TEST_BIN") {
        compare_stdio_trace(&binary, &me, &calls, &replayed, &mut contract);
    }
    for name in ["Event", "EventCounts", "Place", "TracePage"] {
        assert!(
            contract.visited.contains(name),
            "no answer went through $defs/{name}"
        );
    }
}

/// The rewrite has its own disposable event log. Seed it via real stdio calls
/// on a second copy of the fixture and compare the HTTP pages to the oracle.
fn compare_stdio_trace(
    binary: &std::ffi::OsStr,
    me: &str,
    calls: &[(&str, Value)],
    expected: &[Value],
    contract: &mut Contract,
) {
    let f = fixture();
    let root = f.t.root.dir();
    ui_binary::sync_candidate(root);
    let start = std::time::SystemTime::now();
    let mut child = Command::new(binary)
        .args(["serve", "--root"])
        .arg(root)
        .args(["--as", me])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = child.stdin.take().unwrap();
    let init = json!({"jsonrpc":"2.0","id":1,"method":"initialize","params":{
        "protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"contract-test","version":"1"}
    }});
    let ready = json!({"jsonrpc":"2.0","method":"notifications/initialized"});
    writeln!(input, "{init}\n{ready}").unwrap();
    for (n, (name, args)) in calls.iter().enumerate() {
        let request = json!({"jsonrpc":"2.0","id":n+2,"method":"tools/call","params":{"name":name,"arguments":args}});
        writeln!(input, "{request}").unwrap();
    }
    drop(input);
    let done = child.wait_with_output().unwrap();
    assert!(done.status.success(), "{done:?}");
    let end = std::time::SystemTime::now();
    let seconds = |time: std::time::SystemTime| {
        time.duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64
    };
    let elapsed_ms = end.duration_since(start).unwrap().as_millis() as u64;
    let server = UiServer::start(binary, root, me);
    let get = |path: &str| {
        let (status, body) = server.get(path);
        assert_eq!(status, 200, "{body}");
        serde_json::from_str::<Value>(&body).unwrap()
    };
    let page = get("/api/trace?limit=4");
    contract.assert_valid("TracePage", &page, "first page");
    let older = page["older"].as_str().expect("older calls are kept");
    let rest = get(&format!("/api/trace?before={older}"));
    contract.assert_valid("TracePage", &rest, "older page");
    assert_eq!(page["newest"], rest["newest"]);
    let newest = page["newest"].as_str().expect("newest cursor");
    let (epoch, seq) = newest.split_once('-').expect("epoch and sequence");
    assert_eq!(epoch.len(), 16);
    assert!(epoch.bytes().all(|byte| byte.is_ascii_hexdigit()));
    assert_eq!(seq.parse::<usize>().unwrap(), calls.len());
    assert_eq!(page["events"][0]["seq"], calls.len());
    assert!(rest.get("older").is_none());
    let mut events = page["events"].as_array().unwrap().clone();
    assert_eq!(events.len(), 4);
    events.extend_from_slice(rest["events"].as_array().unwrap());
    assert_eq!(events.len(), expected.len());
    let replies = String::from_utf8(done.stdout).unwrap();
    let replies: Vec<Value> = replies
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    assert_eq!(replies.len(), calls.len() + 1);
    // Check generated line IDs against this session's own write result. The
    // sessions and clocks are independent. Everything else must match.
    let session = events[0]["session"].as_str().unwrap().to_owned();
    for (mut got, want) in events.into_iter().zip(expected) {
        assert_eq!(got["session"], session);
        let at = exograph::util::parse_rfc3339(got["t"].as_str().unwrap()).unwrap();
        assert!((seconds(start)..=seconds(end)).contains(&at));
        assert!(got["ms"].as_u64().unwrap() <= elapsed_ms);
        if let Some(write) = want.get("write") {
            let reply = &replies[got["seq"].as_u64().unwrap() as usize];
            let write_id = reply["result"]["structuredContent"]["write_id"]
                .as_str()
                .unwrap();
            assert_eq!(write_id.split_once('.').unwrap().0, session);
            let written = reply["result"]["structuredContent"]["written"]
                .as_array()
                .unwrap();
            let ids: Vec<_> = written
                .iter()
                .map(|line| line["line_id"].as_str().unwrap())
                .collect();
            assert_eq!(ids.len(), write["line_ids"].as_array().unwrap().len());
            assert_eq!(got["write"]["line_ids"], json!(ids));
            got["write"]["line_ids"] = write["line_ids"].clone();
        }
        for key in ["t", "ms", "session"] {
            got[key] = want[key].clone();
        }
        assert_eq!(got, *want);
    }

    // Trigger a pre-dispatch error in a fresh session. Neither a made-up
    // session identifier nor recording only successful calls can pass.
    let mut second = Command::new(binary)
        .args(["serve", "--root"])
        .arg(root)
        .args(["--as", me])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let bad = json!({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"missing_tool","arguments":{}}});
    writeln!(second.stdin.take().unwrap(), "{init}\n{ready}\n{bad}").unwrap();
    let finished = second.wait_with_output().unwrap();
    assert!(finished.status.success(), "{finished:?}");
    let page = get("/api/trace?limit=1");
    contract.assert_valid("TracePage", &page, "unknown tool");
    let event = &page["events"][0];
    assert_eq!(event["tool"], "missing_tool");
    assert_eq!(event["ok"], false);
    assert_eq!(event["error"]["code"], "invalid_argument");
    assert_ne!(event["session"], session);
}
