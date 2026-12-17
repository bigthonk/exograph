//! The tool surface as a caller of the library sees it: `mcp::Ctx` and `mcp::call_tool`
//! over a real root with a real repository, with no transport in between. This is the
//! entry the command line, the evaluation harness and the tool files of the next stage
//! use.

use exograph::Error;
use exograph::git::testkit::TestRepo;
use exograph::mcp::cursor::{CursorScope, HeadKey, Position};
use exograph::mcp::support::expand_repos;
use exograph::mcp::types::Role;
use exograph::mcp::{Ctx, TOOL_NAMES, call_tool};
use exograph::store::testkit::{self, AGENT, PRINCIPAL, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use serde_json::{Value, json};

const PAYMENTS: &str = "example.test/acme/payments";
const WEB: &str = "example.test/acme/web";

struct Fixture {
    _tmp: tempfile::TempDir,
    payments: TestRepo,
    t: TestRoot,
}

fn fixture() -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut payments = TestRepo::init(tmp.path().join("upstream/payments"));
    payments.write("src/price.rs", "fn price() -> u32 { 1 }\n");
    payments.commit("Add the price function");
    let mut web = TestRepo::init(tmp.path().join("upstream/web"));
    web.write("index.html", "<p>hello</p>\n");
    web.commit("Add the page");
    let t = TestRoot::new(
        tmp.path().join("root"),
        &[(PAYMENTS, &payments), (WEB, &web)],
    );
    Fixture {
        _tmp: tmp,
        payments,
        t,
    }
}

/// A session that holds the indexer lease, for the named agent acting for the person
/// of the root, or for no caller. The lease of a root another test thread has just let
/// go of can take a moment to come free (`wait_for_lease` says why).
fn indexer_session(t: &TestRoot, agent: Option<&str>) -> Ctx {
    drop(wait_for_lease(&t.root));
    for _ in 0..500 {
        let ctx = testkit::open(t.root.clone(), agent.map(str::to_string), true).unwrap();
        if ctx.is_indexer() {
            return ctx;
        }
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    panic!("the lease of a test root stayed held");
}

fn field_of(e: &Error) -> String {
    assert_eq!(e.code(), "invalid_argument", "{e}");
    e.to_json()["error"]["field"].as_str().unwrap().to_string()
}

#[test]
fn status_follows_the_index_through_a_session() {
    let mut f = fixture();
    let mut ctx = indexer_session(&f.t, Some(AGENT));
    assert_eq!(ctx.role, Role::Indexer);

    // Before anything is indexed, status says so and does not fail.
    let status = call_tool(&mut ctx, "status", &json!({})).unwrap();
    assert_eq!(status["server"]["role"], "indexer");
    assert_eq!(status["server"]["principal"], PRINCIPAL);
    assert_eq!(status["server"]["agent"], AGENT);
    assert_eq!(
        status["totals"],
        json!({"repos": 2, "behind": 2, "max_lag_seconds": 0})
    );
    assert_eq!(status["repos"].as_array().unwrap().len(), 2);
    assert!(status["repos"][0]["lag_seconds"].is_null());

    let report = sync_all(&f.t.root, ctx.lease().unwrap(), &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
    let first = f.payments.head();

    // Up to date: concise lists nothing, a named repository is listed all the same.
    let status = call_tool(&mut ctx, "status", &json!({})).unwrap();
    assert_eq!(
        status["totals"],
        json!({"repos": 2, "behind": 0, "max_lag_seconds": 0})
    );
    assert_eq!(status["repos"], json!([]));
    let status = call_tool(&mut ctx, "status", &json!({"repo": [PAYMENTS]})).unwrap();
    assert_eq!(
        status["repos"],
        json!([{"repo": PAYMENTS, "ref": "refs/heads/main", "indexed": first.to_hex(), "lag_seconds": 0}])
    );
    // The session's open view of the repository is at the same head.
    assert_eq!(
        ctx.views
            .repo(&ctx.root, PAYMENTS)
            .unwrap()
            .default_head()
            .commit,
        first
    );

    // A push, indexed by the same process through other connections.
    f.payments
        .write("src/price.rs", "fn price() -> u32 { 2 }\n");
    let second = f.payments.commit("Raise the price");
    sync_all(&f.t.root, ctx.lease().unwrap(), &SyncOptions::default()).unwrap();
    let status = call_tool(
        &mut ctx,
        "status",
        &json!({"repo": ["example.test/acme/*"], "verbosity": "detailed"}),
    )
    .unwrap();
    let repos = status["repos"].as_array().unwrap();
    assert_eq!(repos.len(), 2);
    assert_eq!(repos[0]["repo"], PAYMENTS);
    assert_eq!(repos[0]["indexed"], second.to_hex());
    assert_eq!(repos[0]["remote"], second.to_hex());
    assert_eq!(repos[0]["blobs"], 1, "the replaced content left the shard");
    assert_eq!(repos[1]["repo"], WEB);
    assert_eq!(
        ctx.views
            .repo(&ctx.root, PAYMENTS)
            .unwrap()
            .default_head()
            .commit,
        second,
        "the open view followed the push"
    );

    // Every call that succeeded was counted; status serves no location.
    assert_eq!(ctx.read_set.tools.get("status"), Some(&4));
    assert!(ctx.read_set.code.is_empty() && ctx.read_set.commits.is_empty());
}

/// What a paged tool does with the helpers: a cursor issued against the indexed heads
/// continues the call while they stand, and expires when one of them moves.
#[test]
fn a_cursor_expires_when_a_push_is_indexed() {
    let mut f = fixture();
    let mut ctx = indexer_session(&f.t, None);
    sync_all(&f.t.root, ctx.lease().unwrap(), &SyncOptions::default()).unwrap();

    let heads_now = |ctx: &mut Ctx| -> Vec<HeadKey> {
        let repos = expand_repos(&ctx.root.config, None).unwrap();
        assert_eq!(repos, [PAYMENTS, WEB]);
        repos
            .iter()
            .map(|id| {
                let view = ctx.views.repo(&ctx.root, id).unwrap();
                let head = view.default_head();
                HeadKey::new(id.as_str(), head.ref_name.as_str(), head.commit)
            })
            .collect()
    };
    let args = json!({"query": "price", "limit": 20});
    let args = args.as_object().unwrap();

    let before = heads_now(&mut ctx);
    let cursor = CursorScope::new("search", args, &before).encode(&Position::at(20));
    // The next page of the same call, while nothing moved.
    let again = heads_now(&mut ctx);
    assert_eq!(
        CursorScope::new("search", args, &again)
            .decode(&cursor)
            .unwrap(),
        Position::at(20)
    );

    f.payments.write("src/tax.rs", "fn tax() {}\n");
    f.payments.commit("Add tax");
    sync_all(&f.t.root, ctx.lease().unwrap(), &SyncOptions::default()).unwrap();
    let after = heads_now(&mut ctx);
    assert_ne!(before, after);
    let err = CursorScope::new("search", args, &after)
        .decode(&cursor)
        .unwrap_err();
    assert_eq!(err.code(), "cursor_expired");
    assert_eq!(err.to_json()["error"]["code"], "cursor_expired");
}

/// One malformed call per rule the server enforces before a tool runs, through the
/// public entry point.
#[test]
fn every_tool_refuses_a_malformed_call_before_it_runs() {
    let f = fixture();
    let mut ctx = testkit::open(f.t.root.clone(), None, false).unwrap();
    let cases: Vec<(&str, Value, &str)> = vec![
        ("search", json!({}), "query"),
        ("search", json!({"query": "x", "mode": "fuzzy"}), "mode"),
        ("search", json!({"query": "x", "limit": 1000}), "limit"),
        ("search", json!({"query": "x", "author": {}}), "author"),
        ("read", json!({}), "anchor|repo|note"),
        ("read", json!({"repo": PAYMENTS}), "path|commit"),
        (
            "read",
            json!({"repo": PAYMENTS, "path": "a", "note": "n"}),
            "note",
        ),
        ("read", json!({"note": "n", "symbol": "S"}), "symbol"),
        ("read", json!({"anchor": "not-an-anchor"}), "anchor"),
        ("symbol", json!({"name": "x"}), "op"),
        ("symbol", json!({"op": "callers"}), "name"),
        (
            "symbol",
            json!({"op": "outline", "repo": [PAYMENTS]}),
            "path",
        ),
        ("symbol", json!({"op": "outline", "path": "a.rs"}), "repo"),
        ("map", json!({"budget_tokens": 50_000}), "budget_tokens"),
        ("map", json!({"depth": 2}), "depth"),
        ("history", json!({"op": "activity"}), "group_by"),
        (
            "history",
            json!({"op": "log", "group_by": "month"}),
            "group_by",
        ),
        ("history", json!({"op": "pickaxe"}), "query"),
        ("history", json!({"op": "blame", "path": "a.rs"}), "repo"),
        ("history", json!({"op": "log", "symbol": "S"}), "path"),
        ("links", json!({}), "repo|note"),
        ("links", json!({"repo": PAYMENTS, "note": "n"}), "note"),
        ("links", json!({"repo": [PAYMENTS]}), "repo"),
        ("links", json!({"note": "n", "kind": []}), "kind"),
        ("note_append", json!({"title": "A"}), "note"),
        (
            "note_append",
            json!({"note": "a.md"}),
            "observations|relations",
        ),
        (
            "note_append",
            json!({"note": "a.md", "agent": "someone-else",
                   "relations": [{"type": "depends_on", "target": "B"}]}),
            "agent",
        ),
        (
            "note_append",
            json!({"note": "a.md", "observations": [{"category": "c", "text": "", "provenance": "stated"}]}),
            "observations[0].text",
        ),
        ("status", json!({"repo": []}), "repo"),
        ("status", json!({"verbosity": "loud"}), "verbosity"),
    ];
    for (tool, args, field) in cases {
        let err = match call_tool(&mut ctx, tool, &args) {
            Ok(value) => panic!("{tool} {args} was accepted: {value}"),
            Err(e) => e,
        };
        assert_eq!(field_of(&err), field, "{tool} {args}");
        let body = err.to_json();
        assert_eq!(body["error"]["code"], "invalid_argument");
        assert!(
            body["error"]["message"]
                .as_str()
                .unwrap()
                .starts_with(field)
        );
    }
    for name in ["", "Status", "note-append", "sql", "tools/list"] {
        let err = call_tool(&mut ctx, name, &json!({})).unwrap_err();
        assert_eq!(field_of(&err), "tool", "{name:?}");
    }
    for name in TOOL_NAMES {
        let err = call_tool(&mut ctx, name, &json!(null)).unwrap_err();
        assert_eq!(field_of(&err), "arguments", "{name}");
    }
    // No agent can be named by a call, and nothing was served by any of this.
    assert!(ctx.read_set.tools.is_empty());
    assert!(!ctx.may_write());
}
