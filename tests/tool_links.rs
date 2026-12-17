//! The `links` tool through `mcp::call_tool`, on two roots:
//!
//! - three repositories that depend on each other (a package, a schema and a route
//!   edge), with a small vault whose anchors pin real commits;
//! - the fixture vault under `fixtures/vault/`, with its chain of notes three hops deep.

mod vault_fixture;

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

use exograph::Error;
use exograph::git::testkit::TestRepo;
use exograph::mcp::types::{Link, LinkEnd, LinkKind, LinksResult, Loc};
use exograph::mcp::{Ctx, call_tool, readset};
use exograph::store::testkit::{self, AGENT, CONFIG_HEAD, PRINCIPAL, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all, sync_vault};
use exograph::util::{NoteDate, Oid};
use exograph::vault::{self, AppendRequest};
use serde_json::{Value, json};
use vault_fixture::fixture_root;

// ---------------------------------------------------------------------------
// Calling the tool
// ---------------------------------------------------------------------------

/// A session that holds the indexer lease, for the caller `who` names
/// (`testkit::open`): the person `alex`, or an agent acting for alex. The lease of a
/// root another test thread has just let go of can take a moment to come free
/// (`wait_for_lease` says why).
fn session(t: &TestRoot, who: Option<&str>) -> Ctx {
    drop(wait_for_lease(&t.root));
    for _ in 0..500 {
        let ctx = testkit::open(t.root.clone(), who.map(str::to_string), true).unwrap();
        if ctx.is_indexer() {
            return ctx;
        }
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    panic!("the lease of a test root stayed held");
}

/// Calls `links`, and checks what holds for every answer: it is a `LinksResult`, it has
/// `edges` or `groups` and never both, it has no `resolved`, and a cursor comes with
/// `more` and only with it.
fn links(ctx: &mut Ctx, args: Value) -> Value {
    let answer = match call_tool(ctx, "links", &args) {
        Ok(answer) => answer,
        Err(e) => panic!("links {args}: {e}"),
    };
    let typed: LinksResult = serde_json::from_value(answer.clone())
        .unwrap_or_else(|e| panic!("links {args}: not a LinksResult: {e}\n{answer:#}"));
    assert_eq!(
        serde_json::to_value(&typed).unwrap(),
        answer,
        "links {args}: the answer round-trips through the response type"
    );
    assert!(typed.resolved.is_empty() && answer.get("resolved").is_none());
    assert_eq!(typed.more, typed.cursor.is_some(), "links {args}");
    let grouped = args.get("group_by").is_some();
    assert_eq!(typed.groups.is_some(), grouped, "links {args}");
    assert_eq!(typed.edges.is_some(), !grouped, "links {args}");
    let detailed = args.get("verbosity").and_then(Value::as_str) == Some("detailed");
    for edge in typed.edges.iter().flatten() {
        assert!((1..=5).contains(&edge.depth), "links {args}");
        if !detailed {
            assert!(edge.text.is_none(), "links {args}: text is detailed only");
        }
        let repo_kind = matches!(
            edge.kind,
            LinkKind::Package | LinkKind::Schema | LinkKind::Route
        );
        assert_eq!(edge.label.is_some(), repo_kind, "links {args}: {edge:?}");
        assert_eq!(
            edge.drift.is_some(),
            edge.kind == LinkKind::Anchor,
            "links {args}: {edge:?}"
        );
        assert_eq!(
            edge.name.is_some(),
            repo_kind || edge.kind == LinkKind::Relation,
            "links {args}: {edge:?}"
        );
        if repo_kind {
            assert!(edge.by.is_none(), "links {args}: {edge:?}");
        }
    }
    answer
}

fn fails(ctx: &mut Ctx, args: Value) -> Error {
    match call_tool(ctx, "links", &args) {
        Ok(answer) => panic!("links {args} was answered: {answer}"),
        Err(e) => e,
    }
}

fn typed(answer: &Value) -> Vec<Link> {
    serde_json::from_value::<LinksResult>(answer.clone())
        .unwrap()
        .edges
        .unwrap_or_default()
}

/// The last segment of a repository id.
fn short(repo: &str) -> &str {
    repo.rsplit('/').next().unwrap()
}

fn end(end: &LinkEnd) -> String {
    match end {
        LinkEnd::Repo(r) => short(&r.repo).to_string(),
        LinkEnd::Loc(Loc::Commit(c)) => format!("{}@", short(&c.repo)),
        LinkEnd::Loc(Loc::Code(c)) => {
            let mut out = format!("{}/{}", short(&c.repo), c.path);
            if let Some(symbol) = &c.symbol {
                out.push_str(&format!("#{symbol}"));
            }
            if let Some([first, last]) = c.lines {
                out.push_str(&format!(":{first}"));
                if last != first {
                    out.push_str(&format!("-{last}"));
                }
            }
            out
        }
        LinkEnd::Loc(Loc::Note(n)) => match (n.lines, &n.line_id) {
            (Some([line, _]), _) => format!("{}:{line}", n.note),
            (None, Some(id)) => format!("{}#^{id}", n.note),
            (None, None) => n.note.clone(),
        },
    }
}

/// One line per edge: `depth kind from -> to`, then the name, the label and the drift
/// where the edge has them.
fn show(answer: &Value) -> Vec<String> {
    typed(answer)
        .iter()
        .map(|link| {
            let mut out = format!(
                "{} {} {} -> {}",
                link.depth,
                link.kind,
                end(&link.from),
                end(&link.to)
            );
            if let Some(name) = &link.name {
                out.push_str(&format!(" {name}"));
            }
            if let Some(label) = &link.label {
                out.push_str(&format!(" [{} {}]", label.resolver, label.tier));
            }
            if let Some(drift) = &link.drift {
                out.push_str(&format!(" ({} by {})", drift.drift, drift.basis));
            }
            out
        })
        .collect()
}

fn groups(answer: &Value) -> Vec<(String, u64)> {
    answer["groups"]
        .as_array()
        .unwrap()
        .iter()
        .map(|g| {
            (
                g["key"].as_str().unwrap().to_string(),
                g["count"].as_u64().unwrap(),
            )
        })
        .collect()
}

fn texts(answer: &Value) -> Vec<Option<String>> {
    typed(answer).into_iter().map(|link| link.text).collect()
}

/// Every page of a call, `limit` items at a time, until `more` is false.
fn all_pages(ctx: &mut Ctx, args: &Value, limit: u64, list: &str) -> Vec<Value> {
    let mut out = Vec::new();
    let mut cursor: Option<String> = None;
    for _ in 0..10_000 {
        let mut page_args = args.clone();
        page_args["limit"] = json!(limit);
        if let Some(cursor) = &cursor {
            page_args["cursor"] = json!(cursor);
        }
        let page = links(ctx, page_args);
        let items = page[list].as_array().unwrap();
        assert!(items.len() as u64 <= limit);
        out.extend(items.iter().cloned());
        if page["more"] == false {
            return out;
        }
        assert!(!items.is_empty(), "a page that says more holds something");
        cursor = Some(page["cursor"].as_str().unwrap().to_string());
    }
    panic!("paging did not end");
}

// ---------------------------------------------------------------------------
// The root with three repositories
// ---------------------------------------------------------------------------

const CORE: &str = "example.test/acme/pricing-core";
const PAYMENTS: &str = "example.test/acme/payments";
const WEB: &str = "example.test/acme/web";

const ARCH: &str = "notes/architecture.md";
const RUNBOOK: &str = "notes/runbook.md";
const STANDUP: &str = "sources/standup.md";

const PROTO: &str = r#"syntax = "proto3";

package pricing;

service Pricing {
  rpc Quote (QuoteRequest) returns (QuoteReply);
}

message QuoteRequest { string sku = 1; }
message QuoteReply { uint32 cents = 1; }
"#;

const PAYMENTS_MAIN_V1: &str = r#"use pricing_core::PricingClient;

fn total(client: &PricingClient, units: u32) -> u32 {
    client.price() * units
}

fn main() {
    let client = PricingClient::new(105);
    println!("{}", total(&client, 3));
}
"#;

const PAYMENTS_MAIN_V2: &str = r#"use pricing_core::PricingClient;

fn total(client: &PricingClient, units: u32) -> u32 {
    client.discounted(10) * units
}

fn main() {
    let client = PricingClient::new(105);
    println!("{}", total(&client, 3));
}
"#;

const OPENAPI: &str = r#"openapi: 3.0.3
info:
  title: Payments
  version: 0.3.0
paths:
  /v1/payments:
    post:
      operationId: createPayment
  /v1/payments/{id}:
    get:
      operationId: getPayment
"#;

const APP_JS: &str = r#"const { quote } = require("@acme/pricing-client");

async function main(id) {
  await fetch(`/v1/payments/${id}`);
  return quote("sku-1");
}

module.exports = { main };
"#;

struct Repos {
    _tmp: tempfile::TempDir,
    core: TestRepo,
    payments: TestRepo,
    web: TestRepo,
    /// The heads the vault's anchors pin: those of the first push.
    core_first: Oid,
    payments_first: Oid,
    web_first: Oid,
    t: TestRoot,
}

/// `payments` requires the cargo package `pricing-core` provides and imports its proto
/// file; `web` requires its npm package and calls a route `payments` describes.
///
/// The vault is written against the first push. The second push then edits the function
/// one anchor names, removes the file another names, and leaves the rest alone.
fn repos() -> Repos {
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path();
    let mut core = TestRepo::init(dir.join("pricing-core"));
    core.write(
        "Cargo.toml",
        "[package]\nname = \"pricing-core\"\nversion = \"0.1.0\"\nedition = \"2021\"\n",
    );
    core.write(
        "src/lib.rs",
        "/// Rounds down to a multiple of ten.\npub fn round(value: u32) -> u32 {\n    value / 10 * 10\n}\n",
    );
    core.write("proto/pricing.proto", PROTO);
    core.write(
        "clients/ts/package.json",
        "{\n  \"name\": \"@acme/pricing-client\",\n  \"version\": \"0.1.0\"\n}\n",
    );
    let core_first = core.commit("Add the pricing client");

    let mut payments = TestRepo::init(dir.join("payments"));
    payments.write(
        "Cargo.toml",
        "[package]\nname = \"payments\"\nversion = \"0.3.0\"\n\n[dependencies]\npricing-core = \"0.1\"\n",
    );
    payments.write("src/main.rs", PAYMENTS_MAIN_V1);
    payments.write("openapi.yaml", OPENAPI);
    payments.write(
        "api/gateway.proto",
        "syntax = \"proto3\";\n\nimport \"proto/pricing.proto\";\n",
    );
    let payments_first = payments.commit("Start the payments service");

    let mut web = TestRepo::init(dir.join("web"));
    web.write(
        "package.json",
        "{\n  \"name\": \"@acme/web\",\n  \"main\": \"src/app.js\",\n  \"dependencies\": {\n    \"@acme/pricing-client\": \"^0.1.0\"\n  }\n}\n",
    );
    web.write("src/app.js", APP_JS);
    web.write("src/old.js", "module.exports = {};\n");
    let web_first = web.commit("Start the web front end");

    let t = TestRoot::new(
        dir.join("root"),
        &[(CORE, &core), (PAYMENTS, &payments), (WEB, &web)],
    );
    t.write_note(
        STANDUP,
        "# Standup\n\nm1 Sam: totals are computed in the payments service.\n",
    );
    t.write_note(
        ARCH,
        &format!(
            "---
title: Architecture
type: note
author: claude
---
# Architecture

## Observations

- [fact] Totals are computed in code://{PAYMENTS}/src/main.rs#total@{payments_first} #inferred (by:claude 2026-11-01) src:[[Standup]] @m1 (2026-11-01)
- [fact] The gateway imports the pricing schema at code://{PAYMENTS}/api/gateway.proto#L3@{payments_first} #stated (by:claude 2026-11-01) (2026-11-01)
- [fact] An old module sat at code://{WEB}/src/old.js@{web_first} #stated (by:alex 2026-11-02) (2026-11-02)
- [fact] Rounding lives in code://{CORE}/src/lib.rs#round@{core_first} and is used through code://{PAYMENTS}/src/main.rs#total@{payments_first} #stated (by:alex 2026-11-02) (2026-11-02)
- [note] The service was read whole at code://{PAYMENTS}@{payments_first} #stated (by:alex 2026-11-02) (2026-11-02)

## Relations

- explains [[Runbook]]
"
        ),
    );
    t.write_note(
        RUNBOOK,
        "# Runbook\n\n- [step] Read [[Architecture]] first #stated (by:alex 2026-11-03) (unsourced - owner fiat, onboarding) (2026-11-03)\n",
    );

    payments.write("src/main.rs", PAYMENTS_MAIN_V2);
    payments.commit("Charge the discounted price");
    web.remove("src/old.js");
    web.commit("Drop the old module");

    Repos {
        _tmp: tmp,
        core,
        payments,
        web,
        core_first,
        payments_first,
        web_first,
        t,
    }
}

fn sync(ctx: &Ctx) {
    let report = sync_all(&ctx.root, ctx.lease().unwrap(), &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
}

/// The three repositories, indexed, and a session on them.
fn indexed_repos() -> (Repos, Ctx) {
    let r = repos();
    let ctx = session(&r.t, Some(AGENT));
    sync(&ctx);
    (r, ctx)
}

// ---------------------------------------------------------------------------
// The fixture vault
// ---------------------------------------------------------------------------

const F_PAYMENTS: &str = vault_fixture::PAYMENTS;
const WINDOW: &str = "decisions/refund-window.md";
const RETRY: &str = "decisions/retry-policy.md";
const MIGRATION: &str = "projects/ledger-migration.md";
const PLATFORM: &str = "projects/payments-platform.md";
const PLAN: &str = "projects/q1-plan.md";
const REVIEW: &str = "reviews/2026-12-review.md";
const THREAD: &str = "sources/chats/ledger-thread-2026-10-02.md";
const HANDBOOK: &str = "sources/docs/refund-policy.md";
const SYNC: &str = "sources/meetings/payments-sync-2026-09-14.md";
const PRICING: &str = "sources/meetings/pricing-review-2026-11-28.md";

/// The fixture vault, indexed, and a session of its owner on it: the fixture is the
/// private vault of `alex`, and a session without a caller reads no notes. Its one
/// repository is configured and never fetched.
fn indexed_vault(dir: &Path) -> (TestRoot, Ctx) {
    let t = fixture_root(dir);
    let ctx = session(&t, Some(PRINCIPAL));
    sync_vault(&ctx.root, ctx.lease().unwrap()).unwrap();
    (t, ctx)
}

/// One line through `vault::append`, as `note_append` writes it, logged with everything
/// this session was served so far. Returns the note's path and the line's id.
fn write_session_note(ctx: &mut Ctx, text: &str) -> (String, String) {
    let request: AppendRequest = serde_json::from_value(json!({
        "note": SESSION,
        "title": "Session",
        "observations": [{"category": "fact", "text": text, "provenance": "inferred",
                          "unsourced": "a test session"}],
    }))
    .unwrap();
    let writer = ctx.writer(1_796_076_845, NoteDate::parse("2026-11-30").unwrap());
    let written = vault::append_and_index(
        &ctx.root,
        ctx.lease(),
        &writer,
        &request,
        &ctx.read_set,
        false,
    )
    .unwrap();
    ctx.writes += 1;
    (written.note, written.written[0].line_id.clone())
}

const SESSION: &str = "notes/session.md";

// ---------------------------------------------------------------------------
// Repository to repository
// ---------------------------------------------------------------------------

#[test]
fn repository_edges_carry_name_label_and_both_locations() {
    let (r, mut ctx) = indexed_repos();
    let kinds = json!(["package", "schema", "route"]);
    let both = links(&mut ctx, json!({"repo": PAYMENTS, "kind": kinds}));
    assert_eq!(
        show(&both),
        [
            "1 package payments/Cargo.toml:6 -> pricing-core/Cargo.toml:2 pricing-core [manifest 1]",
            "1 schema payments/api/gateway.proto:3 -> pricing-core/proto/pricing.proto:6 pricing.Pricing [proto 2]",
            "1 route web/src/app.js:4 -> payments/openapi.yaml:10 /v1/payments/{} [route-literal 4]",
        ]
    );
    // The whole of one edge: both ends are locations at the commit the edge was
    // derived from, and nothing else is in it.
    assert_eq!(
        both["edges"][0],
        json!({
            "kind": "package",
            "from": {"repo": PAYMENTS, "path": "Cargo.toml", "commit": r.payments.head().to_hex(), "lines": [6, 6]},
            "to": {"repo": CORE, "path": "Cargo.toml", "commit": r.core.head().to_hex(), "lines": [2, 2]},
            "depth": 1,
            "name": "pricing-core",
            "label": {"provenance": "extracted", "resolver": "manifest", "tier": 1},
        })
    );
    assert_eq!(both["more"], false);
    assert!(both.get("cursor").is_none() && both.get("groups").is_none());

    // direction
    let out = links(
        &mut ctx,
        json!({"repo": PAYMENTS, "kind": kinds, "direction": "out"}),
    );
    assert_eq!(show(&out), show(&both)[..2]);
    let into = links(
        &mut ctx,
        json!({"repo": PAYMENTS, "kind": kinds, "direction": "in"}),
    );
    assert_eq!(show(&into), show(&both)[2..]);
    // Nothing starts at the provider of everything; the list is empty, not absent.
    let none = links(
        &mut ctx,
        json!({"repo": CORE, "kind": kinds, "direction": "out"}),
    );
    assert_eq!(none["edges"], json!([]));

    // kind
    for (kind, at) in [("package", 0), ("schema", 1), ("route", 2)] {
        let one = links(&mut ctx, json!({"repo": PAYMENTS, "kind": [kind]}));
        assert_eq!(show(&one), [show(&both)[at].clone()], "{kind}");
    }

    // path: the consumer's file on the way out, the provider's on the way in.
    let at = |ctx: &mut Ctx, path: &str, direction: &str| {
        show(&links(
            ctx,
            json!({"repo": PAYMENTS, "kind": kinds, "path": path, "direction": direction}),
        ))
    };
    assert_eq!(at(&mut ctx, "api", "both"), [show(&both)[1].clone()]);
    assert_eq!(at(&mut ctx, "api/", "out"), [show(&both)[1].clone()]);
    assert_eq!(
        at(&mut ctx, "api/gateway.proto", "out"),
        [show(&both)[1].clone()]
    );
    assert_eq!(at(&mut ctx, "Cargo.toml", "both"), [show(&both)[0].clone()]);
    assert_eq!(
        at(&mut ctx, "openapi.yaml", "both"),
        [show(&both)[2].clone()]
    );
    assert!(at(&mut ctx, "openapi.yaml", "out").is_empty());
    assert!(at(&mut ctx, "src", "both").is_empty());
    assert!(
        at(&mut ctx, "ap", "both").is_empty(),
        "a path is whole segments"
    );
    assert_eq!(at(&mut ctx, "/", "both"), show(&both));

    // detailed: the line of the manifest or the call site that states the edge.
    let detailed = links(
        &mut ctx,
        json!({"repo": PAYMENTS, "kind": kinds, "verbosity": "detailed"}),
    );
    assert_eq!(
        texts(&detailed),
        [
            Some("pricing-core = \"0.1\"".to_string()),
            Some("import \"proto/pricing.proto\";".to_string()),
            Some("  await fetch(`/v1/payments/${id}`);".to_string()),
        ]
    );
    assert_eq!(show(&detailed), show(&both));
}

#[test]
fn repository_edges_are_walked_hop_by_hop_and_reported_once() {
    let (_r, mut ctx) = indexed_repos();
    let kinds = json!(["package", "schema", "route"]);
    let walk = |ctx: &mut Ctx, repo: &str, direction: &str, depth: u32| {
        show(&links(
            ctx,
            json!({"repo": repo, "kind": kinds, "direction": direction, "depth": depth}),
        ))
    };
    let two = walk(&mut ctx, WEB, "out", 2);
    assert_eq!(
        two,
        [
            "1 package web/package.json:5 -> pricing-core/clients/ts/package.json:2 @acme/pricing-client [manifest 1]",
            "1 route web/src/app.js:4 -> payments/openapi.yaml:10 /v1/payments/{} [route-literal 4]",
            "2 package payments/Cargo.toml:6 -> pricing-core/Cargo.toml:2 pricing-core [manifest 1]",
            "2 schema payments/api/gateway.proto:3 -> pricing-core/proto/pricing.proto:6 pricing.Pricing [proto 2]",
        ]
    );
    assert_eq!(walk(&mut ctx, WEB, "out", 1), two[..2]);
    assert_eq!(walk(&mut ctx, WEB, "out", 5), two, "nothing lies further");
    // Inwards from the provider: who depends on it, then who depends on them.
    assert_eq!(
        walk(&mut ctx, CORE, "in", 5),
        [
            "1 package payments/Cargo.toml:6 -> pricing-core/Cargo.toml:2 pricing-core [manifest 1]",
            "1 schema payments/api/gateway.proto:3 -> pricing-core/proto/pricing.proto:6 pricing.Pricing [proto 2]",
            "1 package web/package.json:5 -> pricing-core/clients/ts/package.json:2 @acme/pricing-client [manifest 1]",
            "2 route web/src/app.js:4 -> payments/openapi.yaml:10 /v1/payments/{} [route-literal 4]",
        ]
    );
    // Both ways the three repositories are one hop apart, so every edge is at depth 1
    // from the one in the middle and none comes back at depth 2.
    let all = walk(&mut ctx, PAYMENTS, "both", 5);
    assert_eq!(all.len(), 4);
    assert_eq!(all.iter().filter(|e| e.starts_with("1 ")).count(), 3);
    assert_eq!(
        all[3],
        "2 package web/package.json:5 -> pricing-core/clients/ts/package.json:2 @acme/pricing-client [manifest 1]"
    );

    // Counted instead of listed. `repo` is the repository at the far end.
    let count = |ctx: &mut Ctx, repo: &str, direction: &str, by: &str| {
        groups(&links(
            ctx,
            json!({"repo": repo, "kind": kinds, "direction": direction, "group_by": by}),
        ))
    };
    assert_eq!(
        count(&mut ctx, PAYMENTS, "both", "repo"),
        [(CORE.to_string(), 2), (WEB.to_string(), 1)]
    );
    assert_eq!(
        count(&mut ctx, CORE, "in", "repo"),
        [(PAYMENTS.to_string(), 2), (WEB.to_string(), 1)],
        "who depends on it, by repository"
    );
    assert_eq!(
        count(&mut ctx, PAYMENTS, "both", "kind"),
        [
            ("package".to_string(), 1),
            ("route".to_string(), 1),
            ("schema".to_string(), 1)
        ]
    );
    assert_eq!(
        count(&mut ctx, PAYMENTS, "both", "tier"),
        [
            ("1".to_string(), 1),
            ("2".to_string(), 1),
            ("4".to_string(), 1)
        ]
    );
    // An edge between repositories has no drift and no author: the empty key.
    assert_eq!(
        count(&mut ctx, PAYMENTS, "both", "drift"),
        [(String::new(), 3)]
    );
    assert_eq!(
        count(&mut ctx, PAYMENTS, "both", "author"),
        [(String::new(), 3)]
    );
}

// ---------------------------------------------------------------------------
// Notes and code
// ---------------------------------------------------------------------------

#[test]
fn anchors_run_from_note_lines_to_code_and_back_with_their_drift() {
    let (r, mut ctx) = indexed_repos();
    let first = r.payments_first.to_hex();
    // From the note: every anchor it holds, in line order.
    let out = links(
        &mut ctx,
        json!({"note": ARCH, "kind": ["anchor"], "direction": "out"}),
    );
    assert_eq!(
        show(&out),
        [
            "1 anchor notes/architecture.md:10 -> payments/src/main.rs#total (changed by symbol)",
            "1 anchor notes/architecture.md:11 -> payments/api/gateway.proto:3 (none by lines)",
            "1 anchor notes/architecture.md:12 -> web/src/old.js (gone by blob)",
            "1 anchor notes/architecture.md:13 -> payments/src/main.rs#total (changed by symbol)",
            "1 anchor notes/architecture.md:13 -> pricing-core/src/lib.rs#round (none by symbol)",
            "1 anchor notes/architecture.md:14 -> payments@ (changed by blob)",
        ]
    );
    let edge = &out["edges"][0];
    assert_eq!(edge["from"]["note"], ARCH);
    assert_eq!(edge["from"]["lines"], json!([10, 10]));
    assert_eq!(edge["from"]["line_id"].as_str().unwrap().len(), 12);
    assert!(
        edge["from"]["checksum"]
            .as_str()
            .unwrap()
            .starts_with("sha256:")
    );
    assert_eq!(
        edge["to"],
        json!({"repo": PAYMENTS, "path": "src/main.rs", "commit": first, "symbol": "total"}),
        "the code as pinned, not as it is now"
    );
    assert_eq!(
        edge["drift"],
        json!({
            "anchor": format!("code://{PAYMENTS}/src/main.rs#total@{first}"),
            "line": 10,
            "drift": "changed",
            "basis": "symbol",
            "head": r.payments.head().to_hex(),
        })
    );
    // A whole-commit anchor ends at a commit.
    assert_eq!(
        out["edges"][5]["to"],
        json!({"repo": PAYMENTS, "commit": first})
    );
    // The other pins: a file that has since gone, and a repository that did not move.
    assert_eq!(
        out["edges"][2]["to"],
        json!({"repo": WEB, "path": "src/old.js", "commit": r.web_first.to_hex()})
    );
    assert_eq!(out["edges"][2]["drift"]["head"], r.web.head().to_hex());
    assert_eq!(out["edges"][4]["to"]["commit"], r.core_first.to_hex());
    assert_eq!(out["edges"][4]["drift"]["head"], r.core_first.to_hex());
    // Nothing points at the note with an anchor.
    let none = links(
        &mut ctx,
        json!({"note": ARCH, "kind": ["anchor"], "direction": "in"}),
    );
    assert_eq!(none["edges"], json!([]));

    // By title, and one line of it.
    let by_title = links(
        &mut ctx,
        json!({"note": "Architecture", "kind": ["anchor"], "direction": "out"}),
    );
    assert_eq!(by_title["edges"], out["edges"]);
    let line_id = out["edges"][3]["from"]["line_id"].as_str().unwrap();
    let one_line = links(
        &mut ctx,
        json!({"note": ARCH, "line_id": line_id, "kind": ["anchor"]}),
    );
    assert_eq!(show(&one_line), show(&out)[3..5]);

    // The reverse: the note lines that cite a repository, a directory, a file, a symbol.
    let citing = |ctx: &mut Ctx, args: Value| {
        let mut args = args;
        args["kind"] = json!(["anchor"]);
        show(&links(ctx, args))
    };
    let payments = citing(&mut ctx, json!({"repo": PAYMENTS}));
    assert_eq!(
        payments,
        [
            show(&out)[0].clone(),
            show(&out)[1].clone(),
            show(&out)[3].clone(),
            show(&out)[5].clone()
        ]
    );
    assert_eq!(
        citing(&mut ctx, json!({"repo": PAYMENTS, "direction": "in"})),
        payments
    );
    assert!(
        citing(&mut ctx, json!({"repo": PAYMENTS, "direction": "out"})).is_empty(),
        "no anchor starts at code"
    );
    assert_eq!(
        citing(&mut ctx, json!({"repo": PAYMENTS, "path": "src"})),
        [show(&out)[0].clone(), show(&out)[3].clone()]
    );
    assert_eq!(
        citing(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "api/gateway.proto"})
        ),
        [show(&out)[1].clone()]
    );
    assert_eq!(
        citing(
            &mut ctx,
            json!({"repo": PAYMENTS, "path": "src/main.rs", "symbol": "total"})
        ),
        [show(&out)[0].clone(), show(&out)[3].clone()]
    );
    assert_eq!(
        citing(&mut ctx, json!({"repo": PAYMENTS, "symbol": "total"})),
        [show(&out)[0].clone(), show(&out)[3].clone()],
        "a symbol without a path"
    );
    assert!(citing(&mut ctx, json!({"repo": PAYMENTS, "symbol": "main"})).is_empty());
    assert_eq!(
        citing(&mut ctx, json!({"repo": WEB})),
        [show(&out)[2].clone()],
        "a file that is gone is still cited"
    );
    // With a symbol and no kind, the kinds that have no symbol are left out and the
    // call is answered.
    let defaulted = links(&mut ctx, json!({"repo": PAYMENTS, "symbol": "total"}));
    assert_eq!(
        show(&defaulted),
        [show(&out)[0].clone(), show(&out)[3].clone()]
    );

    // Counted.
    let count = |ctx: &mut Ctx, by: &str| {
        groups(&links(
            ctx,
            json!({"note": ARCH, "kind": ["anchor"], "direction": "out", "group_by": by}),
        ))
    };
    assert_eq!(
        count(&mut ctx, "drift"),
        [
            ("changed".to_string(), 3),
            ("none".to_string(), 2),
            ("gone".to_string(), 1)
        ]
    );
    assert_eq!(
        count(&mut ctx, "repo"),
        [
            (PAYMENTS.to_string(), 4),
            (CORE.to_string(), 1),
            (WEB.to_string(), 1)
        ]
    );
    assert_eq!(count(&mut ctx, "kind"), [("anchor".to_string(), 6)]);
    assert_eq!(count(&mut ctx, "tier"), [(String::new(), 6)]);
    // The author of the line each anchor is on: two legacy names, as a stamp writes
    // them with the id of their implicit record.
    let authors = count(&mut ctx, "author");
    assert_eq!(authors.len(), 2);
    assert!(authors[0].0.starts_with("alex@") && authors[0].1 == 4);
    assert!(authors[1].0.starts_with("claude@") && authors[1].1 == 2);
    assert!(
        authors
            .iter()
            .all(|(key, _)| key.split('@').nth(1).unwrap().len() == 8)
    );
}

#[test]
fn a_walk_from_a_repository_reaches_the_notes_that_cite_it_and_goes_on_from_them() {
    let (_r, mut ctx) = indexed_repos();
    let answer = links(
        &mut ctx,
        json!({"repo": CORE, "direction": "in", "depth": 3}),
    );
    assert_eq!(
        show(&answer),
        [
            // Hop 1: the line that cites it, and the repositories that depend on it.
            "1 anchor notes/architecture.md:13 -> pricing-core/src/lib.rs#round (none by symbol)",
            "1 package payments/Cargo.toml:6 -> pricing-core/Cargo.toml:2 pricing-core [manifest 1]",
            "1 schema payments/api/gateway.proto:3 -> pricing-core/proto/pricing.proto:6 pricing.Pricing [proto 2]",
            "1 package web/package.json:5 -> pricing-core/clients/ts/package.json:2 @acme/pricing-client [manifest 1]",
            // Hop 2: what points at the note, at payments and at web.
            "2 anchor notes/architecture.md:10 -> payments/src/main.rs#total (changed by symbol)",
            "2 anchor notes/architecture.md:11 -> payments/api/gateway.proto:3 (none by lines)",
            "2 anchor notes/architecture.md:12 -> web/src/old.js (gone by blob)",
            "2 anchor notes/architecture.md:13 -> payments/src/main.rs#total (changed by symbol)",
            "2 anchor notes/architecture.md:14 -> payments@ (changed by blob)",
            "2 relation notes/runbook.md:3 -> notes/architecture.md mentions",
            "2 route web/src/app.js:4 -> payments/openapi.yaml:10 /v1/payments/{} [route-literal 4]",
            // Hop 3: what points at the runbook.
            "3 relation notes/architecture.md:18 -> notes/runbook.md explains",
        ]
    );
    // From a note with both directions, a hop goes through the code it cites to the
    // other lines that cite the same code; here they are all its own, so nothing new.
    let one = links(&mut ctx, json!({"note": ARCH}));
    let two = links(&mut ctx, json!({"note": ARCH, "depth": 2}));
    assert_eq!(one["edges"], two["edges"]);
    assert_eq!(
        show(&one)[7..],
        [
            "1 relation notes/architecture.md:18 -> notes/runbook.md explains",
            "1 relation notes/runbook.md:3 -> notes/architecture.md mentions",
        ]
    );
    // From the runbook, both ways: its own mention, then the note's anchors, then
    // nothing more, and no edge twice.
    let walk = links(&mut ctx, json!({"note": "Runbook", "depth": 5}));
    let lines = show(&walk);
    assert_eq!(lines.len(), 9);
    assert_eq!(
        lines[..2],
        [
            "1 relation notes/architecture.md:18 -> notes/runbook.md explains",
            "1 relation notes/runbook.md:3 -> notes/architecture.md mentions",
        ]
    );
    assert!(lines[2..].iter().all(|line| line.starts_with("2 ")));
    // A repository reached through an anchor is not walked along its package edges.
    assert!(!lines.iter().any(|line| line.contains(" package ")));
}

#[test]
fn evidence_runs_from_a_written_line_to_what_its_author_was_served() {
    let (r, mut ctx) = indexed_repos();
    // What this session is served: two repository edges and a note's links.
    let served_edges = links(
        &mut ctx,
        json!({"repo": PAYMENTS, "kind": ["package", "schema"], "direction": "out"}),
    );
    let served_note = links(&mut ctx, json!({"note": RUNBOOK}));
    // The collector finds every location in the answers, and the session holds them.
    let mut expected = readset::collect(&served_edges);
    let from_note = readset::collect(&served_note);
    expected.notes.extend(from_note.notes);
    assert_eq!(
        expected.code.iter().cloned().collect::<Vec<_>>(),
        [
            format!("code://{PAYMENTS}/Cargo.toml#L6@{}", r.payments.head()),
            format!(
                "code://{PAYMENTS}/api/gateway.proto#L3@{}",
                r.payments.head()
            ),
            format!("code://{CORE}/Cargo.toml#L2@{}", r.core.head()),
            format!("code://{CORE}/proto/pricing.proto#L6@{}", r.core.head()),
        ]
    );
    assert_eq!(
        expected
            .notes
            .iter()
            .map(|(_, path, _)| path.as_str())
            .collect::<Vec<_>>(),
        [ARCH, RUNBOOK]
    );
    assert_eq!(
        ctx.read_set.code.iter().cloned().collect::<BTreeSet<_>>(),
        expected.code
    );
    assert_eq!(
        ctx.read_set
            .notes
            .iter()
            .map(|n| (n.vault.clone(), n.path.clone(), n.checksum.clone()))
            .collect::<BTreeSet<_>>(),
        expected.notes
    );
    assert!(ctx.read_set.commits.is_empty());
    assert_eq!(
        ctx.read_set.tools,
        BTreeMap::from([("links".to_string(), 2)])
    );

    // The session writes a line. The write log records what it was served.
    let (note, line_id) = write_session_note(&mut ctx, "Payments depends on pricing-core");
    assert_eq!(note, SESSION);

    // From the line: one evidence edge per entry of the read-set.
    let out = links(
        &mut ctx,
        json!({"note": SESSION, "line_id": line_id, "kind": ["evidence"], "direction": "out"}),
    );
    assert_eq!(
        show(&out),
        [
            "1 evidence notes/session.md:12 -> notes/architecture.md",
            "1 evidence notes/session.md:12 -> notes/runbook.md",
            "1 evidence notes/session.md:12 -> payments/Cargo.toml:6",
            "1 evidence notes/session.md:12 -> payments/api/gateway.proto:3",
            "1 evidence notes/session.md:12 -> pricing-core/Cargo.toml:2",
            "1 evidence notes/session.md:12 -> pricing-core/proto/pricing.proto:6",
        ]
    );
    // The ends are the very locations that were served, the notes with the checksum
    // they had then.
    let again = readset::collect(&json!(
        out["edges"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["to"].clone())
            .collect::<Vec<_>>()
    ));
    assert_eq!(again.code, expected.code);
    assert_eq!(again.notes, expected.notes);
    assert_eq!(out["edges"][0]["from"]["line_id"], line_id.as_str());

    // The reverse, from code and from a note: the line whose author was served it.
    let line = "1 evidence notes/session.md:12 -> ";
    let into = |ctx: &mut Ctx, args: Value| {
        let mut args = args;
        args["kind"] = json!(["evidence"]);
        show(&links(ctx, args))
    };
    assert_eq!(
        into(&mut ctx, json!({"repo": CORE})),
        [
            format!("{line}pricing-core/Cargo.toml:2"),
            format!("{line}pricing-core/proto/pricing.proto:6")
        ]
    );
    assert_eq!(
        into(
            &mut ctx,
            json!({"repo": CORE, "path": "proto", "direction": "in"})
        ),
        [format!("{line}pricing-core/proto/pricing.proto:6")]
    );
    assert!(into(&mut ctx, json!({"repo": CORE, "direction": "out"})).is_empty());
    assert!(into(&mut ctx, json!({"repo": WEB})).is_empty());
    assert_eq!(
        into(&mut ctx, json!({"note": RUNBOOK, "direction": "in"})),
        [format!("{line}notes/runbook.md")]
    );
    // Detailed: the line that was written.
    let detailed = links(
        &mut ctx,
        json!({"repo": CORE, "kind": ["evidence"], "verbosity": "detailed"}),
    );
    let text = texts(&detailed).remove(0).unwrap();
    assert!(
        text.starts_with("- [fact] Payments depends on pricing-core #inferred (by:test-agent@"),
        "{text}"
    );
    // Whose line it is.
    let authors = groups(&links(
        &mut ctx,
        json!({"note": SESSION, "kind": ["evidence"], "group_by": "author"}),
    ));
    assert_eq!(authors.len(), 1);
    assert!(authors[0].0.starts_with("test-agent@") && authors[0].1 == 6);

    // All six kinds in one answer, at both levels: detailed adds the text and changes
    // nothing else.
    let args = json!({"repo": PAYMENTS, "depth": 2, "limit": 200});
    let concise = links(&mut ctx, args.clone());
    let mut detailed_args = args.clone();
    detailed_args["verbosity"] = json!("detailed");
    let detailed = links(&mut ctx, detailed_args);
    let kinds: BTreeSet<String> = typed(&concise)
        .iter()
        .map(|link| link.kind.to_string())
        .collect();
    assert_eq!(
        kinds.into_iter().collect::<Vec<_>>(),
        [
            "anchor", "evidence", "package", "relation", "route", "schema"
        ]
    );
    assert!(texts(&concise).iter().all(Option::is_none));
    assert!(texts(&detailed).iter().all(Option::is_some));
    let mut stripped = detailed["edges"].clone();
    for edge in stripped.as_array_mut().unwrap() {
        edge.as_object_mut().unwrap().remove("text");
    }
    assert_eq!(stripped, concise["edges"]);
}

// ---------------------------------------------------------------------------
// Paging and cursors
// ---------------------------------------------------------------------------

#[test]
fn every_list_pages_to_its_end_and_a_cursor_belongs_to_one_call() {
    let (mut r, mut ctx) = indexed_repos();
    for args in [
        json!({"repo": CORE, "direction": "in", "depth": 3}),
        json!({"repo": PAYMENTS, "depth": 2, "verbosity": "detailed"}),
        json!({"note": ARCH}),
        json!({"note": "Runbook", "depth": 5, "kind": ["relation", "anchor"]}),
    ] {
        let mut whole_args = args.clone();
        whole_args["limit"] = json!(200);
        let whole = links(&mut ctx, whole_args);
        assert_eq!(whole["more"], false);
        let whole = whole["edges"].as_array().unwrap().clone();
        assert!(whole.len() >= 9, "{args}");
        for limit in [1, 2, 5, whole.len() as u64, 200] {
            assert_eq!(
                all_pages(&mut ctx, &args, limit, "edges"),
                whole,
                "{args} by {limit}"
            );
        }
        // Exactly as many as there are: no more, and no cursor.
        let mut exact = args.clone();
        exact["limit"] = json!(whole.len());
        assert_eq!(links(&mut ctx, exact)["more"], false);
    }
    // Groups page too.
    let by = json!({"repo": CORE, "direction": "in", "depth": 3, "group_by": "kind"});
    let whole = links(&mut ctx, by.clone());
    assert_eq!(
        groups(&whole),
        [
            ("anchor".to_string(), 6),
            ("package".to_string(), 2),
            ("relation".to_string(), 2),
            ("route".to_string(), 1),
            ("schema".to_string(), 1)
        ]
    );
    assert_eq!(
        all_pages(&mut ctx, &by, 2, "groups"),
        *whole["groups"].as_array().unwrap()
    );

    // The default limit is 20, and a page says when it is not the end.
    let args = json!({"repo": CORE, "direction": "in", "depth": 3});
    let first = links(
        &mut ctx,
        json!({"repo": CORE, "direction": "in", "depth": 3, "limit": 5}),
    );
    assert_eq!(first["edges"].as_array().unwrap().len(), 5);
    assert_eq!(first["more"], true);
    let cursor = first["cursor"].as_str().unwrap().to_string();
    let with = |extra: Value| {
        let mut call = args.clone();
        for (key, value) in extra.as_object().unwrap() {
            call[key] = value.clone();
        }
        call["cursor"] = json!(cursor);
        call
    };
    // The next page may ask for another size and another level of detail.
    let second = links(&mut ctx, with(json!({"limit": 3, "verbosity": "detailed"})));
    assert_eq!(second["edges"].as_array().unwrap().len(), 3);
    assert!(second["edges"][0].get("text").is_some());
    let unpaged = links(&mut ctx, with(json!({})));
    assert_eq!(unpaged["edges"].as_array().unwrap().len(), 7);
    assert_eq!(unpaged["more"], false);

    // Any other argument makes it another call.
    for other in [
        json!({"depth": 2}),
        json!({"direction": "both"}),
        json!({"kind": ["anchor"]}),
        json!({"group_by": "kind"}),
        json!({"path": "src"}),
        json!({"repo": PAYMENTS}),
    ] {
        let e = fails(&mut ctx, with(other.clone()));
        assert_eq!(e.code(), "invalid_argument", "{other}: {e}");
        assert_eq!(e.to_json()["error"]["field"], "cursor", "{other}");
    }
    let e = fails(&mut ctx, json!({"note": ARCH, "cursor": cursor}));
    assert_eq!(e.code(), "invalid_argument");
    for text in ["next", "5", "Zm9v"] {
        let e = fails(&mut ctx, json!({"repo": CORE, "cursor": text}));
        assert_eq!(e.code(), "invalid_argument", "{text}");
        assert_eq!(e.to_json()["error"]["field"], "cursor");
    }

    // The indexed vault changes: the list the cursor counts into is another list.
    r.t.write_note(
        "notes/later.md",
        "# Later\n\n- [fact] See [[Architecture]] #hunch\n",
    );
    sync_vault(&ctx.root, ctx.lease().unwrap()).unwrap();
    let e = fails(&mut ctx, with(json!({})));
    assert_eq!(e.code(), "cursor_expired", "{e}");
    assert_eq!(e.to_json()["error"]["code"], "cursor_expired");

    // An indexed head moves.
    let first = links(
        &mut ctx,
        json!({"repo": CORE, "direction": "in", "depth": 3, "limit": 5}),
    );
    let cursor = first["cursor"].as_str().unwrap().to_string();
    let again = json!({"repo": CORE, "direction": "in", "depth": 3, "cursor": cursor});
    assert_eq!(links(&mut ctx, again.clone())["more"], false);
    r.web.write("README.md", "# web\n");
    r.web.commit("Add a readme");
    sync(&ctx);
    let e = fails(&mut ctx, again.clone());
    assert_eq!(e.code(), "cursor_expired", "{e}");
    // The call made again without the cursor answers at the new head.
    let fresh = links(&mut ctx, json!({"repo": WEB, "kind": ["route"]}));
    assert_eq!(
        fresh["edges"][0]["from"]["commit"],
        r.web.head().to_hex(),
        "the edge is located at the commit it was derived from"
    );
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

#[test]
fn each_error_has_its_code() {
    let (r, mut ctx) = indexed_repos();
    let code = |ctx: &mut Ctx, args: Value| fails(ctx, args).code();

    // not_found
    assert_eq!(
        code(&mut ctx, json!({"repo": "example.test/acme/none"})),
        "not_found"
    );
    assert_eq!(
        code(&mut ctx, json!({"repo": "example.test/acme/*"})),
        "not_found",
        "one repository id, not a pattern"
    );
    assert_eq!(code(&mut ctx, json!({"note": "No such note"})), "not_found");
    assert_eq!(
        code(&mut ctx, json!({"note": "notes/none.md"})),
        "not_found"
    );
    assert_eq!(
        code(&mut ctx, json!({"note": ARCH, "line_id": "000000000000"})),
        "not_found"
    );
    // Whatever kind and direction are asked for, a subject that is not there is not an
    // empty list.
    assert_eq!(
        code(
            &mut ctx,
            json!({"note": "No such note", "kind": ["anchor"], "direction": "in"})
        ),
        "not_found"
    );

    // invalid_argument: a kind that no walk from the subject can meet. Edges between
    // repositories are recorded for files, so a symbol has none, and a note has none.
    for kind in ["package", "schema", "route"] {
        for subject in [
            json!({"repo": PAYMENTS, "symbol": "total"}),
            json!({"repo": PAYMENTS, "path": "src/main.rs", "symbol": "total"}),
            json!({"note": ARCH}),
            json!({"note": ARCH, "depth": 5}),
            json!({"note": "No such note"}),
        ] {
            let mut args = subject.clone();
            args["kind"] = json!(["anchor", kind]);
            let e = fails(&mut ctx, args.clone());
            assert_eq!(e.code(), "invalid_argument", "{args}");
            assert_eq!(e.to_json()["error"]["field"], "kind", "{args}");
            assert!(e.to_string().contains(kind), "{e}");
        }
    }
    // What the server checks before the tool runs still holds.
    for (args, field) in [
        (json!({}), "repo|note"),
        (json!({"repo": PAYMENTS, "note": ARCH}), "note"),
        (
            json!({"repo": PAYMENTS, "line_id": "0123456789ab"}),
            "line_id",
        ),
        (json!({"note": ARCH, "path": "src"}), "path"),
        (json!({"note": ARCH, "symbol": "total"}), "symbol"),
        (json!({"note": ARCH, "line_id": "xyz"}), "line_id"),
        (json!({"repo": PAYMENTS, "depth": 6}), "depth"),
        (json!({"repo": PAYMENTS, "depth": 0}), "depth"),
        (json!({"repo": PAYMENTS, "direction": "up"}), "direction"),
        (json!({"repo": PAYMENTS, "kind": ["call"]}), "kind[0]"),
        (
            json!({"repo": PAYMENTS, "kind": ["anchor", "anchor"]}),
            "kind",
        ),
        (json!({"repo": PAYMENTS, "group_by": "path"}), "group_by"),
        (json!({"repo": PAYMENTS, "limit": 201}), "limit"),
        (json!({"repo": PAYMENTS, "since": "2026-01-01"}), "since"),
    ] {
        let e = fails(&mut ctx, args.clone());
        assert_eq!(e.code(), "invalid_argument", "{args}: {e}");
        assert_eq!(e.to_json()["error"]["field"], field, "{args}");
    }

    // ambiguous: a title two notes have. The candidates are the notes.
    r.t.write_note("a/twin.md", "---\ntitle: Twin\n---\n# Twin\n");
    r.t.write_note("b/twin.md", "---\ntitle: Twin\n---\n# Twin\n");
    // not_indexed: the file is there and the index has not read it yet.
    assert_eq!(code(&mut ctx, json!({"note": "a/twin.md"})), "not_indexed");
    sync_vault(&ctx.root, ctx.lease().unwrap()).unwrap();
    let e = fails(&mut ctx, json!({"note": "Twin"}));
    assert_eq!(e.code(), "ambiguous");
    let body = e.to_json();
    let candidates: Vec<&str> = body["error"]["candidates"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c["note"].as_str().unwrap())
        .collect();
    assert_eq!(candidates, ["a/twin.md", "b/twin.md"]);
    // By path there is no doubt, and a note without links has an empty list.
    assert_eq!(
        links(&mut ctx, json!({"note": "a/twin.md"}))["edges"],
        json!([])
    );

    // A failed call serves nothing and is not counted.
    assert_eq!(
        ctx.read_set.tools,
        BTreeMap::from([("links".to_string(), 1)])
    );
    assert!(ctx.read_set.code.is_empty());
}

#[test]
fn what_is_not_indexed_is_said_to_be_so() {
    // No index at all.
    let fresh = repos();
    let mut ctx = testkit::open(fresh.t.root.clone(), Some(AGENT.to_string()), false).unwrap();
    for args in [json!({"repo": PAYMENTS}), json!({"note": ARCH})] {
        assert_eq!(fails(&mut ctx, args).code(), "not_indexed");
    }
    // A session without a caller reads code all the same, and is told the same.
    let mut ctx = testkit::open(fresh.t.root.clone(), None, false).unwrap();
    assert_eq!(
        fails(&mut ctx, json!({"repo": PAYMENTS})).code(),
        "not_indexed"
    );
    // The fixture vault's repository is configured and was never fetched. Its
    // repository edges are not known, and leaving `kind` out asks for them.
    let tmp = tempfile::tempdir().unwrap();
    let (_t, mut ctx) = indexed_vault(&tmp.path().join("root"));
    for args in [
        json!({"repo": F_PAYMENTS}),
        json!({"repo": F_PAYMENTS, "kind": ["package"]}),
        json!({"repo": F_PAYMENTS, "kind": ["anchor", "route"], "direction": "in"}),
        json!({"repo": F_PAYMENTS, "path": "src", "group_by": "kind"}),
    ] {
        let e = fails(&mut ctx, args.clone());
        assert_eq!(e.code(), "not_indexed", "{args}: {e}");
        assert!(e.to_string().contains("anchor and evidence"), "{e}");
    }
    // What the vault holds about it is answered when that is what is asked.
    let cited = links(
        &mut ctx,
        json!({"repo": F_PAYMENTS, "kind": ["anchor", "evidence"]}),
    );
    assert_eq!(cited["edges"].as_array().unwrap().len(), 12);
    // So is a symbol, which no repository edge has.
    let symbol = links(
        &mut ctx,
        json!({"repo": F_PAYMENTS, "symbol": "RefundService.issue"}),
    );
    assert_eq!(
        show(&symbol),
        [
            "1 evidence projects/ledger-migration.md:12 -> payments/src/refund.rs#RefundService.issue",
            "1 evidence projects/ledger-migration.md:13 -> payments/src/refund.rs#RefundService.issue",
            "1 evidence projects/ledger-migration.md:14 -> payments/src/refund.rs#RefundService.issue",
            "1 anchor projects/payments-platform.md:18 -> payments/src/refund.rs#RefundService.issue (unresolved by symbol)",
        ]
    );
    // An anchor whose commit is not known in full ends at the bare repository, and
    // one into a repository that is not configured still has its location.
    assert_eq!(
        cited["edges"][11]["to"],
        json!({"repo": F_PAYMENTS}),
        "{}",
        cited["edges"][11]
    );
    let platform = links(
        &mut ctx,
        json!({"note": PLATFORM, "kind": ["anchor"], "limit": 200}),
    );
    assert!(
        show(&platform).contains(
            &"1 anchor projects/payments-platform.md:26 -> fraud/src/retry.rs (unresolved by blob)"
                .to_string()
        ),
        "{:#?}",
        show(&platform)
    );
}

#[test]
fn odd_input_is_answered_or_refused_and_is_never_the_servers_fault() {
    let (_r, mut ctx) = indexed_repos();
    let long = "x".repeat(100_000);
    let calls = [
        json!({"note": "../../etc/passwd"}),
        json!({"note": "notes/../notes/architecture.md"}),
        json!({"note": "/notes/architecture.md"}),
        json!({"note": "notes/architecture.md/"}),
        json!({"note": "a\u{0}b"}),
        json!({"note": "\\\\server\\share\\note.md"}),
        json!({"note": "  "}),
        json!({"note": "\u{1f600}.md"}),
        json!({"note": ".exograph/authors/015ee0e9.md"}),
        json!({"note": "[[Architecture]]"}),
        json!({"note": "Architecture#^000000000000"}),
        json!({"note": long}),
        json!({"note": ARCH, "line_id": "ffffffffffff", "depth": 5}),
        json!({"repo": PAYMENTS, "path": "../.."}),
        json!({"repo": PAYMENTS, "path": "//"}),
        json!({"repo": PAYMENTS, "path": "."}),
        json!({"repo": PAYMENTS, "path": "src/main.rs/"}),
        json!({"repo": PAYMENTS, "path": "a\u{0}b", "symbol": "%"}),
        json!({"repo": PAYMENTS, "path": "src/ma%n.rs", "symbol": "L10"}),
        json!({"repo": PAYMENTS, "path": long, "depth": 5}),
        json!({"repo": PAYMENTS, "symbol": long}),
        json!({"repo": PAYMENTS, "symbol": "tot'al\"; DROP TABLE xedge; --"}),
        json!({"repo": "'; DROP TABLE xedge; --"}),
        json!({"repo": " "}),
        json!({"repo": long}),
        json!({"repo": PAYMENTS, "cursor": long}),
        json!({"repo": PAYMENTS, "cursor": "\u{0}"}),
        json!({"repo": PAYMENTS, "limit": 1.0, "depth": 5.0}),
    ];
    let mut answered = 0;
    for args in &calls {
        match call_tool(&mut ctx, "links", args) {
            Ok(answer) => {
                answered += 1;
                serde_json::from_value::<LinksResult>(answer).unwrap();
            }
            Err(e) => {
                assert!(e.is_contract_code(), "{e}");
                assert!(
                    ["not_found", "invalid_argument"].contains(&e.code()),
                    "{}: {e}",
                    e.code()
                );
            }
        }
    }
    assert!(answered >= 8, "{answered} of {} were answered", calls.len());
    // The index is as it was.
    assert_eq!(
        links(&mut ctx, json!({"repo": PAYMENTS, "kind": ["package"]}))["edges"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
}

// ---------------------------------------------------------------------------
// The fixture vault: relations, and the chain three hops deep
// ---------------------------------------------------------------------------

/// One line of a note can hold thousands of anchors (an index note). At `detailed`
/// every edge carries that line as `text`, but only the edges of the page: the walk
/// itself carries none, or the answer for 3 edges would cost the line times every edge.
#[test]
fn a_line_with_thousands_of_anchors_costs_its_text_once_per_served_edge() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n",
    )
    .in_vault("person/alex");
    let commit = "ab".repeat(20);
    let anchors: Vec<String> = (0..4000)
        .map(|i| format!("code://example.test/acme/odd/src/f{i:04}.py@{commit}"))
        .collect();
    let line = format!(
        "- [fact] Everything {} #inferred (by:alex 2026-11-01) (2026-11-01)",
        anchors.join(" ")
    );
    t.write_note(
        "index.md",
        &format!("# Index\n\n## Observations\n\n{line}\n"),
    );
    let mut ctx = session(&t, Some(PRINCIPAL));
    sync(&ctx);

    let started = std::time::Instant::now();
    let answer = links(
        &mut ctx,
        json!({"note": "index.md", "limit": 3, "verbosity": "detailed"}),
    );
    assert!(started.elapsed() < std::time::Duration::from_secs(60));
    assert_eq!(answer["more"], true);
    let got = texts(&answer);
    assert_eq!(got.len(), 3);
    // Three copies of a 300 KB line are over the byte cap of an answer: each is
    // shortened alike, from its start, and its edge says so (decision D2).
    assert!(serde_json::to_vec(&answer).unwrap().len() <= exograph::mcp::support::ANSWER_MAX_BYTES);
    assert!(got.iter().all(|text| {
        let text = text.as_deref().unwrap();
        text.len() < line.len() && line.starts_with(text) && text.len() > 50_000
    }));
    assert!(
        answer["edges"]
            .as_array()
            .unwrap()
            .iter()
            .all(|e| e["cut"] == true)
    );
    // The count sees every edge; the concise page carries no text.
    let grouped = links(&mut ctx, json!({"note": "index.md", "group_by": "kind"}));
    assert_eq!(groups(&grouped), [("anchor".to_string(), 4000)]);
    let concise = links(&mut ctx, json!({"note": "index.md", "limit": 3}));
    assert!(texts(&concise).iter().all(Option::is_none));
}

#[test]
fn an_edge_from_an_observation_line_says_who_wrote_the_line() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, mut ctx) = indexed_vault(&tmp.path().join("root"));
    let mut checked = 0;
    for note in [REVIEW, PLAN, WINDOW, MIGRATION] {
        // Who wrote each observation line, as `read` says it.
        let read = call_tool(
            &mut ctx,
            "read",
            &json!({"note": note, "verbosity": "detailed"}),
        )
        .unwrap();
        let mut authors = BTreeMap::new();
        for line in read["lines"].as_array().unwrap() {
            authors.insert(
                line["loc"]["lines"][0].as_u64().unwrap(),
                json!({"actor": line["author"]["actor"], "kind": line["author"]["kind"]}),
            );
        }
        let answer = links(
            &mut ctx,
            json!({"note": note, "direction": "out", "limit": 200}),
        );
        for edge in answer["edges"].as_array().unwrap() {
            let line = edge["from"]["lines"][0].as_u64().unwrap();
            // At concise too, as on a search hit; and nothing on a line that is not an
            // observation line, such as a relation line.
            assert_eq!(edge.get("by"), authors.get(&line), "{note}:{line} {edge}");
            checked += usize::from(edge.get("by").is_some());
        }
    }
    assert!(checked >= 5, "{checked}");
}

#[test]
fn relations_run_between_notes_with_their_type() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, mut ctx) = indexed_vault(&tmp.path().join("root"));
    let relations = |ctx: &mut Ctx, args: Value| {
        let mut args = args;
        args["kind"] = json!(["relation"]);
        show(&links(ctx, args))
    };
    // Out of the review: an endorsement, a contradiction with its citation, an
    // endorsement. A pointer ends at the line it names.
    assert_eq!(
        relations(&mut ctx, json!({"note": REVIEW, "direction": "out"})),
        [
            format!("1 relation {REVIEW}:12 -> {WINDOW}:13 endorses"),
            format!("1 relation {REVIEW}:13 -> {MIGRATION}:13 contradicts"),
            format!("1 relation {REVIEW}:13 -> {THREAD} src"),
            format!("1 relation {REVIEW}:14 -> {PLAN}:12 endorses"),
        ]
    );
    // Into the decision note: relation lines, mentions, pointers, and its own
    // superseding line.
    let into = relations(
        &mut ctx,
        json!({"note": "Refund window", "direction": "in"}),
    );
    assert_eq!(
        into,
        [
            format!("1 relation {WINDOW}:14 -> {WINDOW}:12 supersedes"),
            format!("1 relation {MIGRATION}:14 -> {WINDOW} mentions"),
            format!("1 relation {MIGRATION}:18 -> {WINDOW} depends_on"),
            format!("1 relation {REVIEW}:12 -> {WINDOW}:13 endorses"),
        ]
    );
    // Into one line of it: the pointers that name the line.
    let answer = links(
        &mut ctx,
        json!({"note": WINDOW, "kind": ["relation"], "direction": "in", "limit": 200}),
    );
    let endorsed = answer["edges"][3]["to"]["line_id"].as_str().unwrap();
    assert_eq!(
        relations(
            &mut ctx,
            json!({"note": WINDOW, "line_id": endorsed, "direction": "in"})
        ),
        [format!("1 relation {REVIEW}:12 -> {WINDOW}:13 endorses")]
    );
    // Into a source: every line that cites it.
    assert_eq!(
        relations(&mut ctx, json!({"note": THREAD})),
        [
            format!("1 relation {MIGRATION}:13 -> {THREAD} src"),
            format!("1 relation {REVIEW}:13 -> {THREAD} src"),
        ]
    );
    // A supersession inside one note, from either side, is one edge.
    assert_eq!(
        relations(&mut ctx, json!({"note": RETRY})),
        [
            format!("1 relation {RETRY}:11 -> {RETRY}:10 supersedes"),
            format!("1 relation {RETRY}:11 -> {SYNC} src"),
            format!("1 relation {RETRY}:15 -> {PLATFORM} applies_to"),
        ]
    );
    // Detailed: the line that states the relation, a relation line included.
    let detailed = links(
        &mut ctx,
        json!({"note": PLAN, "kind": ["relation"], "direction": "out", "verbosity": "detailed"}),
    );
    assert_eq!(
        texts(&detailed)[2].as_deref(),
        Some("- follows [[Ledger Migration]]")
    );
    assert!(
        texts(&detailed)[0]
            .as_deref()
            .unwrap()
            .starts_with("- [plan] Finish the migration")
    );
}

#[test]
fn a_pointer_is_followed_to_its_line_and_a_mention_to_the_whole_note() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, mut ctx) = indexed_vault(&tmp.path().join("root"));
    let answer = links(
        &mut ctx,
        json!({"note": REVIEW, "direction": "out", "kind": ["relation", "anchor"], "depth": 2}),
    );
    assert_eq!(
        show(&answer),
        [
            format!("1 relation {REVIEW}:12 -> {WINDOW}:13 endorses"),
            format!("1 relation {REVIEW}:13 -> {MIGRATION}:13 contradicts"),
            format!("1 relation {REVIEW}:13 -> {THREAD} src"),
            format!("1 relation {REVIEW}:14 -> {PLAN}:12 endorses"),
            // Hop 2 is what each line pointed at rests on, and not the rest of its
            // note: line 12 of the decision note cites the sync and is not here.
            format!(
                "2 anchor {WINDOW}:13 -> payments/src/refund.rs#RefundService.check_window (unresolved by symbol)"
            ),
            format!("2 relation {WINDOW}:13 -> {HANDBOOK} src"),
            format!("2 relation {MIGRATION}:13 -> {THREAD} src"),
            format!("2 relation {PLAN}:12 -> {MIGRATION} mentions"),
            format!("2 relation {PLAN}:12 -> {PRICING} src"),
        ]
    );
    // Hop 3 goes through the mention to every line of the migration note.
    let deeper = links(
        &mut ctx,
        json!({"note": REVIEW, "direction": "out", "kind": ["relation", "anchor"], "depth": 3, "limit": 200}),
    );
    let third: Vec<String> = show(&deeper)
        .into_iter()
        .filter(|line| line.starts_with("3 "))
        .collect();
    assert_eq!(
        third,
        [
            format!("3 relation {MIGRATION}:12 -> {SYNC} src"),
            format!("3 relation {MIGRATION}:14 -> {WINDOW} mentions"),
            format!("3 relation {MIGRATION}:14 -> {SYNC} src"),
            format!("3 relation {MIGRATION}:18 -> {WINDOW} depends_on"),
            format!("3 relation {MIGRATION}:19 -> {PLATFORM} part_of"),
        ]
    );
}

/// The planted chain: a plan written after reading a project note, written after
/// reading a decision note, written after reading two sources.
#[test]
fn a_chain_of_ai_written_notes_three_hops_deep_is_walked() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, mut ctx) = indexed_vault(&tmp.path().join("root"));
    let walk = |ctx: &mut Ctx, depth: u32| {
        show(&links(
            ctx,
            json!({"note": PLAN, "kind": ["evidence"], "direction": "out", "depth": depth, "limit": 200}),
        ))
    };
    let chain = walk(&mut ctx, 3);
    assert_eq!(
        chain,
        [
            // Hop 1: the plan's author was served the migration note.
            format!("1 evidence {PLAN}:12 -> {MIGRATION}"),
            // Hop 2: its author was served the decision note, a commit and a symbol.
            format!("2 evidence {MIGRATION}:12 -> {WINDOW}"),
            format!("2 evidence {MIGRATION}:12 -> payments@"),
            format!("2 evidence {MIGRATION}:12 -> payments/src/refund.rs#RefundService.issue"),
            format!("2 evidence {MIGRATION}:13 -> {WINDOW}"),
            format!("2 evidence {MIGRATION}:13 -> payments@"),
            format!("2 evidence {MIGRATION}:13 -> payments/src/refund.rs#RefundService.issue"),
            format!("2 evidence {MIGRATION}:14 -> {WINDOW}"),
            format!("2 evidence {MIGRATION}:14 -> payments@"),
            format!("2 evidence {MIGRATION}:14 -> payments/src/refund.rs#RefundService.issue"),
            // Hop 3: the authors of the decision note were served the two sources,
            // and for the later line the two notes above.
            format!("3 evidence {WINDOW}:12 -> {HANDBOOK}"),
            format!("3 evidence {WINDOW}:12 -> {SYNC}"),
            format!("3 evidence {WINDOW}:13 -> {HANDBOOK}"),
            format!("3 evidence {WINDOW}:13 -> {SYNC}"),
            format!("3 evidence {WINDOW}:14 -> {WINDOW}"),
            format!("3 evidence {WINDOW}:14 -> {MIGRATION}"),
        ]
    );
    assert_eq!(walk(&mut ctx, 1), chain[..1]);
    assert_eq!(walk(&mut ctx, 2), chain[..10]);
    assert_eq!(walk(&mut ctx, 5), chain, "the sources were served nothing");
    // The same chain read from its far end: who was served the handbook, then who
    // was served what they wrote.
    let back = show(&links(
        &mut ctx,
        json!({"note": HANDBOOK, "kind": ["evidence"], "direction": "in", "depth": 3, "limit": 200}),
    ));
    assert_eq!(
        back[..2],
        [
            format!("1 evidence {WINDOW}:12 -> {HANDBOOK}"),
            format!("1 evidence {WINDOW}:13 -> {HANDBOOK}"),
        ]
    );
    assert!(back.contains(&format!("2 evidence {MIGRATION}:12 -> {WINDOW}")));
    assert!(back.contains(&format!("3 evidence {PLAN}:12 -> {MIGRATION}")));

    // Whose lines the chain is made of: three authors, by agent and record id.
    let authors = groups(&links(
        &mut ctx,
        json!({"note": PLAN, "kind": ["evidence"], "direction": "out", "depth": 3, "group_by": "author"}),
    ));
    assert_eq!(
        authors,
        [
            ("research-bot@565b99a4".to_string(), 9),
            ("claude-code@5d4553b9".to_string(), 4),
            ("claude-code@d27ebabf".to_string(), 3),
        ]
    );
    let repos = groups(&links(
        &mut ctx,
        json!({"note": PLAN, "kind": ["evidence"], "direction": "out", "depth": 3, "group_by": "repo"}),
    ));
    assert_eq!(repos, [(String::new(), 10), (F_PAYMENTS.to_string(), 6)]);
}

/// How far a line is from code and from a source, counted in evidence hops.
#[derive(Debug, PartialEq, Eq)]
struct Rests {
    /// The first hop at which the walk reaches a note under `sources/`.
    source: Option<u32>,
    /// The first hop at which it reaches code or a commit.
    code: Option<u32>,
}

/// "Which claims rest only on other AI notes", as far as `links` can answer it.
///
/// What it can answer, for a line written through `note_append`: what its author was
/// served before writing it (hop 1), what the authors of those notes were served (hop
/// 2), and so on, so the number of hops from the line back to code or to a note under
/// `sources/`, which holds the words people said. A line whose first hop reaches
/// neither was written from other derived notes alone.
///
/// What it cannot answer is said in the assertions at the end.
#[test]
fn which_claims_rest_only_on_other_notes() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, mut ctx) = indexed_vault(&tmp.path().join("root"));
    // Every line written through `note_append`, by note and line: each has evidence
    // edges, and nothing else does.
    let mut written: BTreeMap<(String, u64), String> = BTreeMap::new();
    for note in [WINDOW, RETRY, MIGRATION, PLATFORM, PLAN, REVIEW] {
        let answer = links(
            &mut ctx,
            json!({"note": note, "kind": ["evidence"], "direction": "out", "limit": 200}),
        );
        for edge in answer["edges"].as_array().unwrap() {
            let from = &edge["from"];
            written.insert(
                (note.to_string(), from["lines"][0].as_u64().unwrap()),
                from["line_id"].as_str().unwrap().to_string(),
            );
        }
    }
    let mut rests: BTreeMap<String, Rests> = BTreeMap::new();
    for ((note, line), line_id) in &written {
        let walk = links(
            &mut ctx,
            json!({"note": note, "line_id": line_id, "kind": ["evidence"],
                   "direction": "out", "depth": 5, "limit": 200}),
        );
        assert_eq!(walk["more"], false);
        let mut found = Rests {
            source: None,
            code: None,
        };
        for edge in typed(&walk) {
            match &edge.to {
                LinkEnd::Loc(Loc::Note(n)) if n.note.starts_with("sources/") => {
                    found.source.get_or_insert(edge.depth);
                }
                LinkEnd::Loc(Loc::Note(_)) => {}
                _ => {
                    found.code.get_or_insert(edge.depth);
                }
            }
        }
        rests.insert(format!("{note}:{line}"), found);
    }
    let hops = |source: Option<u32>, code: Option<u32>| Rests { source, code };
    let expected: BTreeMap<String, Rests> = [
        // Written from two sources.
        (format!("{WINDOW}:12"), hops(Some(1), None)),
        (format!("{WINDOW}:13"), hops(Some(1), None)),
        // Written from the decision note and the migration note alone.
        (format!("{WINDOW}:14"), hops(Some(2), Some(2))),
        // Written from the decision note and from code.
        (format!("{MIGRATION}:12"), hops(Some(2), Some(1))),
        (format!("{MIGRATION}:13"), hops(Some(2), Some(1))),
        (format!("{MIGRATION}:14"), hops(Some(2), Some(1))),
        // The end of the chain: three hops from anyone's words, two from code.
        (format!("{PLAN}:12"), hops(Some(3), Some(2))),
        // Written from three derived notes.
        (format!("{REVIEW}:12"), hops(Some(2), Some(2))),
        (format!("{REVIEW}:13"), hops(Some(2), Some(2))),
        (format!("{REVIEW}:14"), hops(Some(2), Some(2))),
    ]
    .into_iter()
    .collect();
    assert_eq!(rests, expected);
    let only_notes: Vec<&str> = rests
        .iter()
        .filter(|(_, r)| r.source != Some(1) && r.code != Some(1))
        .map(|(line, _)| line.as_str())
        .collect();
    assert_eq!(
        only_notes,
        [
            "decisions/refund-window.md:14",
            "projects/q1-plan.md:12",
            "reviews/2026-12-review.md:12",
            "reviews/2026-12-review.md:13",
            "reviews/2026-12-review.md:14",
        ]
    );

    // A citation is not evidence of reading. The plan's line cites the pricing review,
    // and its author was never served it: the relation edge is there, and no evidence
    // edge at any depth ends at that source.
    let plan_line = &written[&(PLAN.to_string(), 12)];
    let cited = show(&links(
        &mut ctx,
        json!({"note": PLAN, "line_id": plan_line, "kind": ["relation"], "direction": "out"}),
    ));
    assert!(cited.contains(&format!("1 relation {PLAN}:12 -> {PRICING} src")));
    let served = show(&links(
        &mut ctx,
        json!({"note": PLAN, "line_id": plan_line, "kind": ["evidence"],
               "direction": "out", "depth": 5, "limit": 200}),
    ));
    assert!(!served.iter().any(|edge| edge.ends_with(PRICING)));

    // What the tool cannot say.
    //
    // 1. Whether a line was written by a person or a model. An edge from an
    //    observation line says who wrote it (`by`: actor and kind), so one call tells
    //    the owner's own review from a model's plan; `group_by: author` gives
    //    `agent@id`.
    let authors = |ctx: &mut Ctx, note: &str| {
        groups(&links(
            ctx,
            json!({"note": note, "kind": ["evidence"], "direction": "out", "group_by": "author"}),
        ))
        .into_iter()
        .map(|(key, _)| key)
        .collect::<Vec<_>>()
    };
    assert_eq!(authors(&mut ctx, REVIEW), ["alex@21087dc5"]);
    assert_eq!(authors(&mut ctx, PLAN), ["claude-code@d27ebabf"]);
    let kinds = |ctx: &mut Ctx, note: &str| {
        links(
            ctx,
            json!({"note": note, "kind": ["evidence"], "direction": "out", "limit": 200}),
        )["edges"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["by"]["kind"].as_str().unwrap().to_string())
            .collect::<BTreeSet<_>>()
    };
    assert_eq!(
        kinds(&mut ctx, REVIEW),
        BTreeSet::from(["human".to_string()])
    );
    assert_eq!(kinds(&mut ctx, PLAN), BTreeSet::from(["ai".to_string()]));
    // 2. A line the owner stated outright (`unsourced - owner fiat`) rests on a
    //    person's word and has no edge that says so: two lines of the review have no
    //    relation and no anchor out besides the pointer they are about.
    let review_out = show(&links(
        &mut ctx,
        json!({"note": REVIEW, "kind": ["relation", "anchor"], "direction": "out"}),
    ));
    assert_eq!(
        review_out
            .iter()
            .filter(|edge| edge.contains(&format!("{REVIEW}:12"))
                || edge.contains(&format!("{REVIEW}:14")))
            .count(),
        2
    );
    // 3. A line that was not written through `note_append` has no evidence edges at
    //    all, which is not the same as resting on nothing.
    assert!(
        !written
            .keys()
            .any(|(note, _)| note == RETRY || note == PLATFORM)
    );
}

#[test]
fn a_walk_reports_each_edge_once_in_one_order() {
    let tmp = tempfile::tempdir().unwrap();
    let (_t, mut ctx) = indexed_vault(&tmp.path().join("root"));
    let all = links(&mut ctx, json!({"note": PLAN, "depth": 5, "limit": 200}));
    assert_eq!(all["more"], false);
    let edges = typed(&all);
    assert!(edges.len() > 60, "{}", edges.len());
    // No edge twice, whatever depth it was met at.
    let mut seen = BTreeSet::new();
    for link in &edges {
        let mut same = link.clone();
        same.depth = 0;
        assert!(seen.insert(format!("{same:?}")), "twice: {link:?}");
    }
    // Depth first, then the from end by repository (a note has none), path and line.
    let key = |link: &Link| {
        let from = match &link.from {
            LinkEnd::Loc(Loc::Note(n)) => (String::new(), n.note.clone(), n.lines.unwrap()[0]),
            other => panic!("an edge of the vault starts at a note: {other:?}"),
        };
        (link.depth, from)
    };
    assert!(edges.windows(2).all(|w| key(&w[0]) <= key(&w[1])));
    // A shallower walk is the deeper one cut at its depth.
    for depth in 1..=4u32 {
        let cut = links(
            &mut ctx,
            json!({"note": PLAN, "depth": depth, "limit": 200}),
        );
        let expected: Vec<Link> = edges.iter().filter(|l| l.depth <= depth).cloned().collect();
        assert_eq!(typed(&cut), expected, "depth {depth}");
    }
    // The whole vault hangs together: every note is reached.
    let reached: BTreeSet<String> = edges
        .iter()
        .flat_map(|l| [&l.from, &l.to])
        .filter_map(|end| match end {
            LinkEnd::Loc(Loc::Note(n)) => Some(n.note.clone()),
            _ => None,
        })
        .collect();
    assert_eq!(reached.len(), 12);
    // `kind` narrows what is reported and what is followed.
    for kinds in [
        vec!["relation"],
        vec!["evidence"],
        vec!["anchor"],
        vec!["anchor", "evidence"],
    ] {
        let some = typed(&links(
            &mut ctx,
            json!({"note": PLAN, "depth": 5, "limit": 200, "kind": kinds}),
        ));
        assert!(some.iter().all(|l| kinds.contains(&l.kind.as_str())));
        assert!(
            some.iter().all(|l| {
                let mut same = l.clone();
                same.depth = 0;
                seen.contains(&format!("{same:?}"))
            }),
            "{kinds:?}"
        );
    }
    // An anchor alone leads nowhere from the plan, which has none.
    assert_eq!(
        links(
            &mut ctx,
            json!({"note": PLAN, "depth": 5, "kind": ["anchor"]})
        )["edges"],
        json!([])
    );
    // A note has no repository edges at any depth, so with no `kind` the walk is over
    // the three kinds a note has.
    assert!(edges.iter().all(|l| l.label.is_none()));
    // Counted over the whole walk, not over a page of it.
    let by_kind = groups(&links(
        &mut ctx,
        json!({"note": PLAN, "depth": 5, "limit": 1, "group_by": "kind"}),
    ));
    assert_eq!(by_kind.len(), 1);
    let by_kind = groups(&links(
        &mut ctx,
        json!({"note": PLAN, "depth": 5, "group_by": "kind"}),
    ));
    assert_eq!(
        by_kind.iter().map(|(_, n)| *n).sum::<u64>(),
        edges.len() as u64
    );
    assert_eq!(
        by_kind
            .iter()
            .map(|(k, _)| k.as_str())
            .collect::<BTreeSet<_>>(),
        BTreeSet::from(["anchor", "evidence", "relation"])
    );
}

// ---------------------------------------------------------------------------
// Delete the index, rebuild, and get identical answers
// ---------------------------------------------------------------------------

/// Every answer as the text a client receives, errors included.
fn answers(ctx: &mut Ctx, calls: &[Value]) -> Vec<String> {
    calls
        .iter()
        .map(|args| {
            let answer = match call_tool(ctx, "links", args) {
                Ok(answer) => answer,
                Err(e) => e.to_json(),
            };
            format!("{args} => {}", serde_json::to_string(&answer).unwrap())
        })
        .collect()
}

#[test]
fn a_rebuilt_index_gives_the_same_bytes() {
    // Three repositories, a vault, and a line written by a session.
    let (r, mut ctx) = indexed_repos();
    links(&mut ctx, json!({"repo": PAYMENTS, "depth": 2}));
    write_session_note(&mut ctx, "Payments depends on pricing-core");
    let calls = [
        json!({"repo": PAYMENTS, "verbosity": "detailed", "limit": 200}),
        json!({"repo": PAYMENTS, "depth": 5, "limit": 200}),
        json!({"repo": WEB, "direction": "out", "depth": 3}),
        json!({"repo": CORE, "direction": "in", "depth": 5, "limit": 3}),
        json!({"repo": CORE, "path": "proto", "kind": ["schema", "evidence"]}),
        json!({"repo": PAYMENTS, "path": "src/main.rs", "symbol": "total", "verbosity": "detailed"}),
        json!({"note": ARCH, "verbosity": "detailed", "depth": 2}),
        json!({"note": "Architecture", "group_by": "drift"}),
        json!({"note": SESSION, "kind": ["evidence"], "verbosity": "detailed"}),
        json!({"repo": PAYMENTS, "depth": 3, "group_by": "repo"}),
        json!({"repo": PAYMENTS, "depth": 3, "group_by": "author"}),
        json!({"repo": PAYMENTS, "depth": 3, "group_by": "tier", "limit": 1}),
        json!({"repo": "example.test/acme/none"}),
    ];
    let before = answers(&mut ctx, &calls);
    assert!(before[3].contains("\"cursor\""), "a cursor is compared too");
    assert!(before[0].contains("\"text\""));
    let root = ctx.root.clone();
    drop(ctx);
    std::fs::remove_dir_all(root.index_dir()).unwrap();
    let mut ctx = session(&r.t, Some(AGENT));
    assert_eq!(
        fails(&mut ctx, json!({"repo": PAYMENTS})).code(),
        "not_indexed"
    );
    sync(&ctx);
    let after = answers(&mut ctx, &calls);
    for (before, after) in before.iter().zip(&after) {
        assert_eq!(before, after);
    }

    // The fixture vault.
    let tmp = tempfile::tempdir().unwrap();
    let (t, mut ctx) = indexed_vault(&tmp.path().join("root"));
    let calls = [
        json!({"note": PLAN, "depth": 5, "limit": 200, "verbosity": "detailed"}),
        json!({"note": PLAN, "kind": ["evidence"], "direction": "out", "depth": 3}),
        json!({"note": "Refund window", "direction": "in", "depth": 2, "limit": 7}),
        json!({"note": REVIEW, "direction": "out", "kind": ["relation", "anchor"], "depth": 3}),
        json!({"repo": F_PAYMENTS, "kind": ["anchor", "evidence"], "verbosity": "detailed"}),
        json!({"repo": F_PAYMENTS, "kind": ["anchor", "evidence"], "depth": 4, "group_by": "author"}),
        json!({"note": PLATFORM, "group_by": "drift"}),
        json!({"repo": F_PAYMENTS}),
    ];
    let before = answers(&mut ctx, &calls);
    assert!(before[2].contains("\"cursor\""));
    drop(ctx);
    std::fs::remove_dir_all(t.root.index_dir()).unwrap();
    let mut ctx = session(&t, Some(PRINCIPAL));
    sync_vault(&ctx.root, ctx.lease().unwrap()).unwrap();
    let after = answers(&mut ctx, &calls);
    for (before, after) in before.iter().zip(&after) {
        assert_eq!(before, after);
    }
}

// ---------------------------------------------------------------------------
// A measurement
// ---------------------------------------------------------------------------

/// Not run by default:
/// `cargo test --release --test tool_links measure -- --ignored --nocapture`
///
/// A synthetic vault of 2,000 derived notes and 20 sources. Each note has a line with
/// an anchor into one of 50 files of a repository that is configured and not fetched
/// and a citation of a source, a line that mentions two other notes, and a relation
/// line. 200 of the notes then get one line through `vault::append`, each logged with
/// a read-set of five notes and three anchors. The numbers are for this machine and
/// this shape of vault.
#[test]
#[ignore = "a measurement, not a check"]
fn measure_links_on_a_synthetic_vault() {
    use std::time::Instant;
    const NOTES: usize = 2_000;
    const WRITTEN: usize = 200;
    const BIG: &str = "example.test/acme/big";
    let commit = "3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d";
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        &format!("{CONFIG_HEAD}\n[[repo]]\nurl = \"https://{BIG}.git\"\nid = \"{BIG}\"\n"),
    )
    .in_vault("person/alex");
    for i in 0..20 {
        t.write_note(
            &format!("sources/s{i:02}.md"),
            &format!("# Source {i}\n\nm1 Someone: statement {i}.\n"),
        );
    }
    for i in 0..NOTES {
        let (before, half, far) = (i.saturating_sub(1), i / 2, (i * 7 + 3) % NOTES);
        t.write_note(
            &format!("notes/n{i:04}.md"),
            &format!(
                "# Note {i}\n\n## Observations\n\n- [fact] Claim {i} rests on code://{BIG}/src/f{}.rs#sym{}@{commit} #inferred (by:claude 2026-01-01) src:[[Source {}]] @m1 (2026-01-01)\n- [fact] It follows [[Note {before}]] and [[Note {half}]] #inferred (by:claude 2026-01-01) (2026-01-01)\n\n## Relations\n\n- depends_on [[Note {far}]]\n",
                i % 50,
                i % 200,
                i % 20
            ),
        );
    }
    let mut ctx = session(&t, Some(AGENT));
    let vault_dir = t.vault().vault_dir();
    let started = Instant::now();
    for i in 0..WRITTEN {
        let note = format!("notes/n{i:04}.md");
        let checksum =
            exograph::util::note_checksum(&std::fs::read(vault_dir.join(&note)).unwrap());
        let mut read_set = exograph::mcp::types::ReadSet::default();
        for k in 1..=5 {
            let path = format!("notes/n{:04}.md", (i + k * 37) % NOTES);
            read_set.notes.push(exograph::mcp::types::NoteRead {
                vault: String::new(),
                checksum: exograph::util::note_checksum(
                    &std::fs::read(vault_dir.join(&path)).unwrap(),
                ),
                path,
            });
        }
        for k in 0..3 {
            read_set.code.push(format!(
                "code://{BIG}/src/f{}.rs#sym{}@{commit}",
                (i + k) % 50,
                (i + k) % 200
            ));
        }
        let request: AppendRequest = serde_json::from_value(json!({
            "note": note,
            "expected_checksum": checksum,
            "observations": [{"category": "fact", "text": format!("Written claim {i}"),
                              "provenance": "inferred", "unsourced": "a measurement"}],
        }))
        .unwrap();
        let writer = ctx.writer(1_796_076_845, NoteDate::parse("2026-11-30").unwrap());
        vault::append(&ctx.root, &writer, &request, &read_set, false).unwrap();
        ctx.writes += 1;
    }
    println!("{WRITTEN} appends: {:?}", started.elapsed());
    let started = Instant::now();
    sync_vault(&ctx.root, ctx.lease().unwrap()).unwrap();
    println!("vault pass over {NOTES} notes: {:?}", started.elapsed());

    let mut time = |what: &str, args: Value| {
        let started = Instant::now();
        let answer = call_tool(&mut ctx, "links", &args).unwrap();
        let elapsed = started.elapsed();
        let listed = answer
            .get("edges")
            .or_else(|| answer.get("groups"))
            .and_then(Value::as_array)
            .map_or(0, Vec::len);
        let total: u64 = answer
            .get("groups")
            .and_then(Value::as_array)
            .map_or(0, |g| g.iter().map(|g| g["count"].as_u64().unwrap()).sum());
        println!(
            "{what}: {elapsed:?} ({listed} listed, more: {}{})",
            answer["more"],
            if total > 0 {
                format!(", {total} edges counted")
            } else {
                String::new()
            }
        );
    };
    let note = "notes/n0100.md";
    time("one note, depth 1, both", json!({"note": note}));
    time(
        "one note, depth 1, detailed",
        json!({"note": note, "verbosity": "detailed"}),
    );
    for depth in [2, 3, 5] {
        time(
            &format!("one note, out, depth {depth}, counted by kind"),
            json!({"note": note, "direction": "out", "depth": depth, "group_by": "kind"}),
        );
    }
    for depth in [2, 3, 5] {
        time(
            &format!("one note, in, depth {depth}, counted by kind"),
            json!({"note": note, "direction": "in", "depth": depth, "group_by": "kind"}),
        );
    }
    for depth in [2, 3, 5] {
        time(
            &format!("one note, both, depth {depth}, counted by kind"),
            json!({"note": note, "depth": depth, "group_by": "kind"}),
        );
    }
    time(
        "one note, both, depth 5, first page of 20",
        json!({"note": note, "depth": 5}),
    );
    time(
        "one note, both, depth 5, first page of 20, detailed",
        json!({"note": note, "depth": 5, "verbosity": "detailed"}),
    );
    time(
        "one note, both, depth 5, counted by author",
        json!({"note": note, "depth": 5, "group_by": "author"}),
    );
    time(
        "the repository, anchors and evidence, depth 1, page of 200",
        json!({"repo": BIG, "kind": ["anchor", "evidence"], "limit": 200}),
    );
    time(
        "one file of it, anchors and evidence, depth 1",
        json!({"repo": BIG, "path": "src/f7.rs", "kind": ["anchor", "evidence"], "limit": 200}),
    );
}
